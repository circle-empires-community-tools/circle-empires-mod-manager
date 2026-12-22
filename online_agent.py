"""One loopback agent per launched game. Public transports never replace KCP."""
from __future__ import annotations
from i18n import tr

import asyncio
from collections import deque
from dataclasses import dataclass, field
from ipaddress import ip_address
import json
import re
from concurrent.futures import Future
import hmac
import secrets
import threading

from aiohttp import (ClientError, ClientPayloadError, ClientSession, ClientSSLError, ClientTimeout,
                     ServerDisconnectedError, web)
from ce2_webrtc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from ce2_webrtc.exceptions import InvalidStateError, OperationError

from core import Service
from map_requirements import parse_requirements
from wire import MAX_DATA, TunnelCipher

API = "/ce2/v1"


@dataclass(slots=True)
class DatagramCounters:
    """Cumulative counters owned by a single link on the agent loop."""

    rx_bytes: int = 0
    tx_bytes: int = 0
    rx_datagrams: int = 0
    tx_datagrams: int = 0

    def received(self, size):
        self.rx_bytes += size
        self.rx_datagrams += 1

    def sent(self, size):
        self.tx_bytes += size
        self.tx_datagrams += 1

    def snapshot(self):
        return dict(rx_bytes=self.rx_bytes, tx_bytes=self.tx_bytes,
                    rx_datagrams=self.rx_datagrams, tx_datagrams=self.tx_datagrams)


class GameSocket(asyncio.DatagramProtocol):
    def __init__(self, game_port=None):
        self.peer = ("127.0.0.1", game_port) if game_port else None
        self.transport = None
        self.outbound = None
        self.traffic = DatagramCounters()

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, sender):
        if sender[0] != "127.0.0.1" or not 0 < len(data) <= MAX_DATA:
            return
        if self.peer is None:
            self.peer = sender
        if sender != self.peer:
            return
        self.traffic.received(len(data))
        if self.outbound:
            self.outbound(data)

    def deliver(self, data):
        if isinstance(data, bytes) and 0 < len(data) <= MAX_DATA and self.peer and self.transport:
            self.transport.sendto(data, self.peer)
            self.traffic.sent(len(data))


class RelaySocket(asyncio.DatagramProtocol):
    def __init__(self, key, deliver):
        self.cipher = TunnelCipher(**key)
        self.deliver = deliver
        self.transport = None
        self.traffic = DatagramCounters()
        self.payload = DatagramCounters()
        self.keepalive_bytes = 0
        self.keepalive_datagrams = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, _):
        payload = self.cipher.open(data)
        if payload is None:
            return
        self.traffic.received(len(data))
        if payload:
            self.payload.received(len(payload))
            self.deliver(payload)
        else:
            self.keepalive_bytes += len(data)
            self.keepalive_datagrams += 1

    def send(self, payload):
        if self.transport and not self.transport.is_closing():
            wire = self.cipher.seal(payload)
            self.transport.sendto(wire)
            self.traffic.sent(len(wire))
            if payload:
                self.payload.sent(len(payload))
            else:
                self.keepalive_bytes += len(wire)
                self.keepalive_datagrams += 1

    def traffic_snapshot(self):
        return dict(self.traffic.snapshot(), keepalive_bytes=self.keepalive_bytes,
                    keepalive_datagrams=self.keepalive_datagrams)


class Link:
    def __init__(self):
        self.game = None
        self.wire = None
        self.pc = None
        self.keepalive = None
        self.ready = asyncio.Event()
        self.channel_closed = False
        self.channel = None
        self.channel_traffic = DatagramCounters()
        self.channel_loss = {
            "local_channel_closed": 0, "local_channel_closed_bytes": 0,
            "local_buffer_full": 0, "local_buffer_full_bytes": 0,
        }

    @classmethod
    async def create(cls, game_port=None):
        link = cls()
        loop = asyncio.get_running_loop()
        _, link.game = await loop.create_datagram_endpoint(
            lambda: GameSocket(game_port), local_addr=("127.0.0.1", 0), family=2)
        return link

    @property
    def port(self):
        return self.game.transport.get_extra_info("sockname")[1]

    async def relay(self, host, port, key):
        loop = asyncio.get_running_loop()
        _, self.wire = await loop.create_datagram_endpoint(
            lambda: RelaySocket(key, self.game.deliver), remote_addr=(host, port), family=2)
        self.game.outbound = self.wire.send
        self.wire.send(b"")
        self.keepalive = asyncio.create_task(self.pulse())

    async def pulse(self):
        while True:
            await asyncio.sleep(2)
            self.wire.send(b"")

    def rtc(self, stun, *, offer):
        config = RTCConfiguration([RTCIceServer(stun)] if stun else [])
        self.pc = RTCPeerConnection(config)
        if offer:
            self.bind_channel(self.pc.createDataChannel("ce2-kcp", ordered=False, maxRetransmits=0))
        else:
            self.pc.on("datachannel", self.bind_channel)
        return self.pc

    def bind_channel(self, channel):
        if channel.label != "ce2-kcp" or channel.ordered or channel.maxRetransmits != 0:
            channel.close()
            return
        self.channel = channel

        def received(data):
            if isinstance(data, bytes):
                self.channel_traffic.received(len(data))
            self.game.deliver(data)

        channel.on("message", received)
        channel.on("open", self.ready.set)
        def closed():
            self.channel_closed = True
            self.ready.clear()

        channel.on("close", closed)
        if channel.readyState == "open":
            self.ready.set()

        def send(data):
            if channel.readyState != "open":
                reason = "local_channel_closed"
            elif channel.bufferedAmount >= 128 * 1024:
                reason = "local_buffer_full"
            else:
                channel.send(data)
                self.channel_traffic.sent(len(data))
                return
            self.channel_loss[reason] += 1
            self.channel_loss[reason + "_bytes"] += len(data)

        self.game.outbound = send

    @property
    def observed_transport(self):
        if self.channel and self.ready.is_set() and self.channel.readyState == "open":
            return "webrtc_datachannel"
        if self.wire and self.wire.transport and not self.wire.transport.is_closing():
            if self.wire.payload.rx_datagrams or self.wire.payload.tx_datagrams:
                return "udp_relay"
        return None

    def relay_payload_snapshot(self):
        """Local-only plaintext payload counters, excluding empty keepalives."""
        return self.wire.payload.snapshot() if self.wire else None

    async def traffic_snapshot(self):
        """Counter copies and a queue gauge. Tx/rx are relative to the agent."""
        snapshot = {}
        if self.game:
            snapshot["agent_game_socket"] = {"traffic": self.game.traffic.snapshot()}
        if self.wire:
            snapshot["relay_tunnel"] = {"traffic": self.wire.traffic_snapshot()}
        if self.channel:
            snapshot["p2p_channel"] = {
                "traffic": self.channel_traffic.snapshot(),
                "loss": self.channel_loss.copy(),
                "queue": {"queue_bytes": self.channel.bufferedAmount},
            }
        if self.pc:
            report = await self.pc.getStats()
            transports = [result for result in report.values() if result.type == "transport"]
            if len(transports) == 1:
                current = transports[0]
                snapshot["p2p_dtls_transport"] = {"traffic": {
                    "rx_bytes": current.bytesReceived, "tx_bytes": current.bytesSent,
                    "rx_datagrams": current.packetsReceived, "tx_datagrams": current.packetsSent,
                }}
        return snapshot

    async def close(self):
        if self.keepalive:
            self.keepalive.cancel()
        if self.wire and self.wire.transport:
            self.wire.transport.close()
        if self.game and self.game.transport:
            self.game.transport.close()
        self.ready.clear()
        if self.keepalive:
            await asyncio.gather(self.keepalive, return_exceptions=True)
        if self.pc:
            await self.pc.close()


def description(desc):
    return {"type": desc.type, "sdp": desc.sdp}



ATTEMPT_TIMEOUT = 40
JOIN_TIMEOUT = 85
ACCEPT_TIMEOUT = 10
GATHER_TIMEOUT = 8
ANSWER_TIMEOUT = 15
DIRECT_TIMEOUT = 20
LEASE_INTERVAL = 2
CLOSE_TIMEOUT = 2
CLEANUP_RESERVE = 4
ID = re.compile(r"[a-f0-9]{32}\Z")


class ConnectionIssue(RuntimeError):
    def __init__(self, result, *, status=None, temporary=False, reason="unknown"):
        super().__init__(result)
        self.result = result
        self.status = status
        if status is not None:
            if 400 <= status < 500:
                reason = "http_4xx"
            elif 500 <= status < 600:
                reason = "http_5xx"
            temporary = status == 429 or 500 <= status < 600
        self.temporary = temporary
        self.reason = reason


EXPECTED_ERRORS = (ClientError, InvalidStateError, OperationError, OSError, RuntimeError,
                   ValueError, KeyError, TypeError, AssertionError)


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def elapsed(start):
    return max(0, min(85_000, int((asyncio.get_running_loop().time() - start) * 1000)))


def phase_deadline(deadline, limit):
    return min(deadline, asyncio.get_running_loop().time() + limit)


def issue_from(exc, *, stage=None, request=False):
    if isinstance(exc, ConnectionIssue):
        return exc
    if isinstance(exc, ClientSSLError):
        return ConnectionIssue("signaling_error", reason="tls_error")
    if isinstance(exc, ServerDisconnectedError):
        return ConnectionIssue("signaling_error", temporary=True, reason="server_disconnect")
    if isinstance(exc, ClientPayloadError):
        return ConnectionIssue("signaling_error", temporary=True, reason="payload_truncated")
    if isinstance(exc, TimeoutError):
        reason = ("request_timeout" if request else "channel_timeout" if stage == "channel"
                  else "ice_check_failed" if stage == "ice" else "unknown")
        return ConnectionIssue("signaling_error" if request else "timeout", temporary=request, reason=reason)
    if isinstance(exc, (ClientError, OSError)):
        return ConnectionIssue("signaling_error", temporary=True) if request or isinstance(exc, ClientError) else ConnectionIssue("unknown")
    if isinstance(exc, (KeyError, TypeError, ValueError, AssertionError)):
        return ConnectionIssue("invalid_response", reason="invalid_response")
    return ConnectionIssue("unknown")


def message_for(issue, stage):
    if issue.status == 404:
        return tr('联机房间已过期或关闭，请刷新列表')
    if issue.status in (401, 403):
        return tr('联机服务拒绝了房间凭据，请重新加入')
    if issue.status == 429:
        return tr('联机服务当前请求过多或房间已满，请稍后重试')
    if issue.result in ("signaling_error", "http_error"):
        return tr('联机信令服务暂不可用，请稍后重试')
    if issue.result == "invalid_response":
        return tr('联机服务返回的连接信息无效')
    if stage in ("ice", "channel") and issue.result in ("timeout", "ice_failed", "channel_failed"):
        return tr('直连通道未建立，可以请房主改开中继')
    if stage == "gather":
        return tr('未能收集直连候选，请重新加入')
    if stage == "answer":
        return tr('等待房主确认连接超时，请重新加入')
    return tr('联机服务暂时无法完成操作，请查看管理器诊断')


def parse_description(value, kind):
    if (not isinstance(value, dict) or value.get("type") != kind or
            not isinstance(value.get("sdp"), str) or not 0 < len(value["sdp"]) <= 28_000):
        raise ConnectionIssue("invalid_response", reason="invalid_response")
    return RTCSessionDescription(sdp=value["sdp"], type=kind)


def candidate_counts(sdp):
    counts = dict.fromkeys(("host", "srflx", "prflx", "relay", "ipv4", "ipv6"), 0)
    for line in sdp.splitlines():
        if not line.startswith("a=candidate:"):
            continue
        parts = line.split()
        if len(parts) < 8 or parts[6] != "typ":
            continue
        if parts[7] in ("host", "srflx", "prflx", "relay"):
            counts[parts[7]] += 1
        try:
            counts[f"ipv{ip_address(parts[4]).version}"] += 1
        except ValueError:
            pass
    return {key: min(count, 128) for key, count in counts.items()}


async def close_link(link):
    if link:
        try:
            async with asyncio.timeout(1.5):
                await link.close()
        except EXPECTED_ERRORS:
            pass


@dataclass
class JoinOperation:
    ident: str | None
    started: float
    stage_started: float
    stage: str = "prepare"
    result: str = "pending"
    attempt: int = 1
    handed_off: bool = False
    counts: dict = field(default_factory=dict)
    channel_state: str = "unknown"

    @property
    def cancelable(self):
        return self.result == "pending" or self.result == "ok" and not self.handed_off

    def fields(self):
        return {"operation_id": self.ident, "stage": self.stage, "result": self.result,
                "attempt": self.attempt, "elapsed_ms": elapsed(self.started),
                "cancelable": self.cancelable, "handed_off": self.handed_off}


@dataclass
class PeerLease:
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    answer: dict | None = None
    error: ConnectionIssue | None = None


class Agent:
    def __init__(self, base, journal, on_diagnostics=lambda: None, on_network_summary=lambda _: None,
                 *, telemetry_version=None, telemetry_inventory=lambda: None, on_map_requirements=None):
        service = Service(base)
        self.base, self.ssl = service.base, service.ssl
        self.journal = journal
        self.on_diagnostics = on_diagnostics
        self.on_network_summary = on_network_summary
        self.on_map_requirements = on_map_requirements
        self.map_request_at = None
        self.local_host = None
        self.token = secrets.token_hex(32)
        self.thread = None
        self.loop = None
        self.local_runner = None
        self.client = None
        self.room = None
        self.role = None
        self.link = None
        self.peers = {}
        self.host_seen = set()
        self.host_links = {}
        self.room_error = None
        self.host_workers = set()
        self.poller = None
        self.game_port = None
        self.action_lock = None
        self.join_task = None
        self.operation = None
        self.accept_timer = None
        self.stopping = False
        self.closing = False
        self.network = deque(maxlen=8)
        self.telemetry_version = telemetry_version
        self.telemetry_inventory = telemetry_inventory
        self.telemetry = None

    def start(self):
        complete = Future()

        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            try:
                complete.set_result(self.loop.run_until_complete(self.start_local()))
                self.loop.run_forever()
            except Exception as exc:
                if not complete.done():
                    complete.set_exception(exc)
            finally:
                try:
                    self.loop.run_until_complete(self.close_local())
                finally:
                    pending = asyncio.all_tasks(self.loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    self.loop.close()

        self.thread = threading.Thread(target=run, name="ce2-online", daemon=True)
        self.thread.start()
        return complete.result(timeout=6)

    def close(self):
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self.thread:
            self.thread.join(timeout=6)

    async def start_local(self):
        self.action_lock = asyncio.Lock()
        self.client = ClientSession(timeout=ClientTimeout(total=5))
        app = web.Application(client_max_size=8192)
        app.add_routes([web.get("/state", self.state), web.post("/action", self.action)])
        if self.base and self.telemetry_version:
            from agent_telemetry import AgentTelemetry
            try:
                self.telemetry = AgentTelemetry(self, self.telemetry_version, self.telemetry_inventory)
            except (OSError, ValueError, RuntimeError):
                self.telemetry = None
            if self.telemetry is not None:
                app.router.add_post("/telemetry", self.telemetry_ipc)
        self.local_runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
        await self.local_runner.setup()
        site = web.TCPSite(self.local_runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.local_host = f"127.0.0.1:{port}"
        return {"url": f"http://127.0.0.1:{port}", "token": self.token}

    async def close_local(self):
        self.closing = True
        try:
            await self.stop()
        finally:
            try:
                if self.telemetry is not None:
                    await self.telemetry.close()
            finally:
                await self.close_http()

    async def close_http(self):
        try:
            if self.client:
                await self.client.close()
        finally:
            if self.local_runner:
                await self.local_runner.cleanup()

    def auth(self, request):
        if not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + self.token):
            raise web.HTTPForbidden()

    async def telemetry_ipc(self, request):
        self.auth(request)
        try:
            result = self.telemetry.receive(await request.read())
        except ValueError:
            return web.json_response({"ok": False}, status=400)
        return web.json_response(result)

    async def request(self, route, data=None):
        if not self.base:
            raise ConnectionIssue("signaling_error")
        method = "GET" if data is None else "POST"
        try:
            async with self.client.request(method, self.base + API + route, json=data,
                                           allow_redirects=False, ssl=self.ssl) as response:
                if not 200 <= response.status < 300:
                    raise ConnectionIssue("http_error", status=response.status)
                result = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    result.extend(chunk)
                    if len(result) > 256 * 1024:
                        raise ConnectionIssue("invalid_response", reason="invalid_response")
                try:
                    value = json.loads(result)
                except (UnicodeError, ValueError) as exc:
                    raise ConnectionIssue("invalid_response", reason="invalid_response") from exc
                if not isinstance(value, dict):
                    raise ConnectionIssue("invalid_response", reason="invalid_response")
                return value
        except (ClientError, TimeoutError, OSError) as exc:
            raise issue_from(exc, request=True) from exc

    @staticmethod
    def reply(ok=True, **fields):
        return web.json_response({"ok": ok, **fields})

    async def state(self, request):
        self.auth(request)
        if "operation_id" in request.query:
            operation = self.operation
            ident = request.query.get("operation_id")
            return self.reply(operation=operation.fields() if operation and operation.ident == ident else None)
        if not self.base:
            return self.reply(rooms=[])
        try:
            result = await self.request("/rooms")
            rooms = result.get("rooms")
            if not isinstance(rooms, list):
                raise ConnectionIssue("invalid_response", reason="invalid_response")
            return self.reply(rooms=rooms, room_error=self.room_error)
        except EXPECTED_ERRORS:
            self.journal.record("room_list_failed")
            return self.reply(rooms=[], room_error=self.room_error)

    async def action(self, request):
        self.auth(request)
        try:
            # One explicit map subscription may contain the full 128-entry map
            # requirement set. The prior limit still applies to all other actions.
            raw = await request.clone(client_max_size=48 * 1024).read()
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, TypeError, UnicodeError, RecursionError):
            return self.reply(False, message=tr('联机操作无效'))
        if not isinstance(data, dict):
            return self.reply(False, message=tr('联机操作无效'))
        action = data.get("action")
        if action == "map_required_mods":
            return await self.map_requirements(request, raw)
        if len(raw) > 8192:
            raise web.HTTPRequestEntityTooLarge(max_size=8192, actual_size=len(raw))
        if action == "event":
            if isinstance(data.get("code"), str):
                self.journal.record(data["code"], self.room.get("mode") if self.room else "lan")
            return self.reply()
        if action == "diagnostics":
            self.on_diagnostics()
            return self.reply(message=tr('已打开管理器诊断入口'))
        if action == "cancel_join":
            return await self.cancel_join(data.get("operation_id"))
        if action == "accept_join":
            return await self.accept_join(data.get("operation_id"))
        if action == "stop":
            if data.get("operation_id") is not None:
                operation = self.matching_operation(data["operation_id"])
                if operation is None or operation.result not in ("ok", "pending"):
                    return self.reply(False, **(operation.fields() if operation else {}))
                await self.stop()
                return self.reply(**operation.fields())
            await self.stop()
            return self.reply()
        if action == "join":
            return await self.action_join(data.get("room"), data.get("operation_id"))
        if action not in ("host_p2p", "host_relay"):
            return self.reply(False, message=tr('联机操作无效'))
        port = data.get("port")
        if type(port) is not int or not 1024 <= port <= 65535:
            return self.reply(False, message=tr('本地游戏端口无效'))
        async with self.action_lock:
            if self.busy():
                return self.reply(False, message=tr('请先关闭当前联机房间'))
            mode = action.removeprefix("host_")
            self.operation = None
            self.room_error = None
            try:
                await self.host(mode, port, data.get("name"))
            except asyncio.CancelledError:
                await self.stop_room()
                raise
            except EXPECTED_ERRORS as exc:
                self.journal.record("host_failed", mode, type(exc).__name__)
                await self.stop_room()
                return self.reply(False, message=message_for(issue_from(exc), "signaling"))
            return self.reply(message=tr('联机房间已创建'))

    async def map_requirements(self, request, raw):
        if (self.closing or self.on_map_requirements is None
                or request.headers.getall("Authorization", []) != ["Bearer " + self.token]
                or request.headers.getall("Host", []) != [self.local_host]
                or request.headers.getall("Origin", []) or request.headers.getall("Cookie", [])):
            raise web.HTTPForbidden()
        try:
            requirements = parse_requirements(raw)
        except (ValueError, TypeError, UnicodeError, RecursionError):
            return self.reply(False, error="invalid_map_requirements")
        now = asyncio.get_running_loop().time()
        if self.map_request_at is not None and now - self.map_request_at < 2:
            return self.reply(False, error="map_requirements_busy")
        self.map_request_at = now
        self.on_map_requirements(requirements)
        return web.json_response({"ok": True, "queued": True}, status=202)

    def busy(self):
        return self.closing or self.stopping or self.room is not None or self.join_task is not None

    async def action_join(self, room_id, ident):
        if not valid_id(room_id) or ident is not None and not valid_id(ident):
            return self.reply(False, message=tr('房间编号或连接编号无效'))
        if self.busy() or self.action_lock.locked():
            return self.reply(False, message=tr('已有联机房间或连接操作'), **(
                {"operation_id": ident} if ident is not None else {}))
        now = asyncio.get_running_loop().time()
        operation = self.operation = JoinOperation(ident, now, now)
        task = self.join_task = asyncio.create_task(self.run_join(room_id, operation))
        try:
            try:
                port, message = await task
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling() or operation.result != "cancelled":
                    raise
                port, message = None, tr('已取消连接')
            if operation.result != "ok":
                port = None
            return self.reply(port is not None, message=message if port is None else "",
                              **({"port": port} if port is not None else {}),
                              **(operation.fields() if ident is not None else {}))
        finally:
            if self.join_task is task:
                self.join_task = None

    def matching_operation(self, ident):
        if valid_id(ident) and self.operation and self.operation.ident == ident:
            return self.operation
        return None

    async def cancel_join(self, ident):
        operation = self.matching_operation(ident)
        if operation is None:
            return self.reply(False)
        if operation.result == "cancelled" and not self.busy():
            return self.reply(**operation.fields())
        if not operation.cancelable:
            return self.reply(False, **operation.fields())
        self.finish(operation, "cancelled")
        task = self.join_task
        if task and not task.done():
            if not task.cancelling():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.join_task is task:
                self.join_task = None
        elif self.room:
            self.stopping = True
            try:
                await self.stop_room()
            finally:
                self.stopping = False
        return self.reply(**operation.fields())

    async def accept_join(self, ident):
        operation = self.matching_operation(ident)
        if (operation is None or operation.result != "ok" or
                self.stopping or self.closing or self.role != "guest" or not self.room or not self.link):
            return self.reply(False, **(operation.fields() if operation else {}))
        if self.room["mode"] == "p2p" and not self.link.ready.is_set():
            operation.channel_state = "closed"
            self.finish(operation, "channel_failed")
            await self.stop_room()
            return self.reply(False, message=tr('直连通道已关闭，请重新加入'), **operation.fields())
        operation.handed_off = True
        if self.accept_timer:
            self.accept_timer.cancel()
            self.accept_timer = None
        return self.reply(port=self.link.port, **operation.fields())

    async def expire_join(self, operation):
        await asyncio.sleep(ACCEPT_TIMEOUT)
        if self.operation is operation and operation.result == "ok" and operation.cancelable:
            self.finish(operation, "cancelled")
            await self.stop_room()

    def record_stage(self, operation, result, issue=None):
        row = {"stage": operation.stage, "result": result, "attempt": operation.attempt,
               "elapsed_ms": elapsed(operation.stage_started), "channel_state": operation.channel_state}
        if issue:
            row["reason"] = issue.reason
            if issue.status is not None:
                row["http_status"] = issue.status
        elif result == "cancelled":
            row["reason"] = "cancelled"
        if operation.counts:
            row["candidate_counts"] = dict(operation.counts)
        self.network.append(row)

    def change_stage(self, operation, stage):
        if stage != operation.stage:
            self.record_stage(operation, "ok")
            operation.stage = stage
            operation.stage_started = asyncio.get_running_loop().time()

    def finish(self, operation, result, issue=None):
        operation.result = result
        self.record_stage(operation, result, issue)
        try:
            self.on_network_summary(list(self.network))
        except OSError:
            pass

    async def run_join(self, room_id, operation):
        loop = asyncio.get_running_loop()
        overall = operation.started + JOIN_TIMEOUT
        try:
            for attempt in (1, 2):
                operation.attempt = attempt
                operation.counts = {}
                operation.channel_state = "unknown"
                deadline = min(loop.time() + ATTEMPT_TIMEOUT, overall - CLEANUP_RESERVE)
                mode = "none"
                try:
                    if deadline <= loop.time():
                        raise TimeoutError()
                    async with asyncio.timeout_at(deadline):
                        await self.join_attempt(room_id, operation, deadline)
                        port = self.link.port
                except EXPECTED_ERRORS as exc:
                    failure = issue_from(exc, stage=operation.stage)
                    mode = self.room.get("mode", "none") if self.room else mode
                    can_retry = (attempt == 1 and mode == "p2p" and failure.result in
                                 {"ice_failed", "channel_failed", "timeout"} and operation.stage in
                                 {"gather", "answer", "ice", "channel"} and loop.time() + 1 < overall - CLEANUP_RESERVE)
                    if not can_retry:
                        if failure.result in {"ice_failed", "channel_failed"}:
                            operation.channel_state = "failed"
                        self.finish(operation, failure.result, failure)
                        self.journal.record("join_failed", mode)
                        return None, message_for(failure, operation.stage)
                    if failure.result in {"ice_failed", "channel_failed"}:
                        operation.channel_state = "failed"
                    self.record_stage(operation, failure.result, failure)
                    operation.stage = "retry"
                    operation.stage_started = loop.time()
                    await self.stop_room()
                    await asyncio.sleep(0.25)
                    continue
                self.change_stage(operation, "ready")
                operation.handed_off = operation.ident is None
                self.finish(operation, "ok")
                if not operation.handed_off:
                    self.accept_timer = asyncio.create_task(self.expire_join(operation))
                return port, ""
        except asyncio.CancelledError:
            if operation.result != "cancelled":
                self.finish(operation, "cancelled")
            raise
        finally:
            if operation.result != "ok":
                await self.stop_room()

    async def join_attempt(self, room_id, operation, deadline):
        self.change_stage(operation, "signaling")
        # Allocation is not idempotent; a lost response may already have allocated a peer.
        raw = await self.request(f"/rooms/{room_id}/join", {})
        room = {**raw, "id": room_id}
        self.attach_room(room, "guest")
        link = self.link = await Link.create()
        lease = PeerLease()
        self.poller = asyncio.create_task(self.guest_loop(room, link, lease))
        if room["mode"] == "relay":
            await link.relay(room["host"], room["port"], room["key"])
        else:
            self.change_stage(operation, "gather")
            async with asyncio.timeout_at(phase_deadline(deadline, GATHER_TIMEOUT)):
                pc = link.rtc(room["stun"], offer=True)
                await pc.setLocalDescription(await pc.createOffer())
            operation.counts = candidate_counts(pc.localDescription.sdp)
            operation.channel_state = "connecting"
            self.change_stage(operation, "signaling")
            await self.send_signal(room, description=description(pc.localDescription))
        self.change_stage(operation, "answer")
        async with asyncio.timeout_at(phase_deadline(deadline, ANSWER_TIMEOUT)):
            await lease.changed.wait()
            if lease.error:
                raise lease.error
            if room["mode"] == "p2p":
                answer = parse_description(lease.answer, "answer")
                try:
                    await pc.setRemoteDescription(answer)
                except (ValueError, TypeError, AssertionError, OperationError) as exc:
                    raise ConnectionIssue("invalid_response", reason="invalid_response") from exc
        if room["mode"] == "p2p":
            direct = phase_deadline(deadline, DIRECT_TIMEOUT)
            self.change_stage(operation, "ice")
            async with asyncio.timeout_at(direct):
                await self.wait_link(link, lease, ice=True)
                self.change_stage(operation, "channel")
                await self.wait_link(link, lease)
            operation.channel_state = "open"

    async def wait_link(self, link, lease=None, *, ice=False):
        pc = link.pc
        while True:
            if link.ready.is_set():
                return
            if lease and lease.error:
                raise lease.error
            if pc.iceConnectionState in ("failed", "closed"):
                raise ConnectionIssue("ice_failed", reason="ice_check_failed")
            if ice and pc.iceConnectionState in ("connected", "completed"):
                return
            if pc.connectionState in ("failed", "closed") or link.channel_closed:
                raise (ConnectionIssue("ice_failed", reason="ice_check_failed") if ice else ConnectionIssue("channel_failed"))
            await asyncio.sleep(0.1)

    def attach_room(self, room, role, mode=None):
        if not isinstance(room, dict) or not valid_id(room.get("id")) or not isinstance(room.get("token"), str):
            raise ConnectionIssue("invalid_response", reason="invalid_response")
        # Keep a known capability for cleanup even if the rest of the response is malformed.
        if role == "guest" and not valid_id(room.get("peer")):
            raise ConnectionIssue("invalid_response", reason="invalid_response")
        self.room, self.role = room, role
        if (room.get("mode") not in ("p2p", "relay") or mode and room.get("mode") != mode or
                room["mode"] == "p2p" and not isinstance(room.get("stun"), str)):
            raise ConnectionIssue("invalid_response", reason="invalid_response")
        if room["mode"] == "relay":
            if not isinstance(room.get("host"), str) or type(room.get("port")) is not int or not 0 < room["port"] < 65536:
                raise ConnectionIssue("invalid_response", reason="invalid_response")
            if role == "guest" and not isinstance(room.get("key"), dict):
                raise ConnectionIssue("invalid_response", reason="invalid_response")
        if self.telemetry is not None:
            try:
                self.telemetry.open_room(room)
            except (OSError, ValueError, RuntimeError):
                pass

    async def host(self, mode, port, name=None):
        room = await self.request("/rooms", {"mode": mode, "name": name})
        self.attach_room(room, "host", mode)
        self.game_port = port
        self.poller = asyncio.create_task(self.host_loop())

    async def room_request(self, verb, *, room=None, **data):
        room = room if room is not None else self.room
        return await self.request(f"/rooms/{room['id']}/{verb}",
                                  {"token": room["token"], "peer": room.get("peer"), **data})

    async def send_signal(self, room, **data):
        for attempt in (1, 2):
            try:
                reply = await self.room_request("signal", room=room, **data)
                if reply.get("ok") is not True:
                    raise ConnectionIssue("invalid_response", reason="invalid_response")
                return
            except EXPECTED_ERRORS as exc:
                if attempt == 2 or not issue_from(exc).temporary:
                    raise
                await asyncio.sleep(0.35)

    async def host_loop(self):
        room = self.room
        delay = 0.5
        while True:
            try:
                result = await self.room_request("poll", room=room)
                peers = result.get("peers")
                if not isinstance(peers, list) or any(not isinstance(p, dict) or not valid_id(p.get("peer")) for p in peers):
                    raise ConnectionIssue("invalid_response", reason="invalid_response")
                present = {peer["peer"] for peer in peers}
                live = self.live_host_peers()
                self.host_seen.intersection_update(present | live)
                for peer_id in self.peers.keys() - present - live:
                    self.peers.pop(peer_id).cancel()
                for peer in peers:
                    peer_id = peer["peer"]
                    if peer_id in self.host_seen or room["mode"] == "p2p" and peer.get("offer") is None:
                        continue
                    self.host_seen.add(peer_id)
                    task = asyncio.create_task(self.host_link(peer, room))
                    self.peers[peer_id] = task
                    self.host_workers.add(task)
                    task.add_done_callback(self.host_workers.discard)
                delay = 0.5
            except EXPECTED_ERRORS as exc:
                failure = issue_from(exc)
                self.journal.record("server_unavailable", room["mode"])
                if not failure.temporary:
                    self.room_error = message_for(failure, "signaling")
                    live = self.live_host_peers()
                    if live:
                        for peer_id in self.peers.keys() - live:
                            self.peers.pop(peer_id).cancel()
                    else:
                        await self.stop_room(close_remote=False)
                    return
                delay = min(2, delay * 2)
            await asyncio.sleep(delay)

    def live_host_peers(self):
        return {peer_id for peer_id, link in self.host_links.items() if link.ready.is_set()}

    async def host_link(self, peer, room):
        link = None
        mode = room["mode"]
        try:
            async with asyncio.timeout(ATTEMPT_TIMEOUT):
                link = await Link.create(self.game_port)
                self.host_links[peer["peer"]] = link
                if mode == "relay":
                    await link.relay(room["host"], room["port"], peer["key"])
                    await self.send_signal(room, peer=peer["peer"])
                else:
                    pc = link.rtc(room["stun"], offer=False)
                    await pc.setRemoteDescription(parse_description(peer["offer"], "offer"))
                    async with asyncio.timeout(GATHER_TIMEOUT):
                        await pc.setLocalDescription(await pc.createAnswer())
                    await self.send_signal(room, peer=peer["peer"], description=description(pc.localDescription))
                    await self.wait_link(link)
            # A live direct channel no longer relies on the directory lease.
            while mode == "relay" or link.ready.is_set():
                await asyncio.sleep(0.2 if mode == "p2p" else 1)
        except EXPECTED_ERRORS as exc:
            self.journal.record(mode + "_failed", mode, type(exc).__name__)
        finally:
            if self.peers.get(peer["peer"]) is asyncio.current_task():
                del self.peers[peer["peer"]]
            if self.host_links.get(peer["peer"]) is link:
                self.host_links.pop(peer["peer"], None)
            await close_link(link)

    async def guest_loop(self, room, link, lease):
        delay = 0
        while True:
            await asyncio.sleep(delay)
            try:
                result = await self.room_request("poll", room=room)
                if type(result.get("ready")) is not bool:
                    raise ConnectionIssue("invalid_response", reason="invalid_response")
                if result["ready"] and not lease.changed.is_set():
                    lease.answer = result.get("answer")
                    lease.changed.set()
                delay = LEASE_INTERVAL
            except EXPECTED_ERRORS as exc:
                failure = issue_from(exc)
                self.journal.record("server_unavailable", room["mode"])
                if not failure.temporary:
                    lease.error = failure
                    lease.changed.set()
                    return
                delay = min(2, max(0.5, delay * 2))
            if link.pc and link.pc.connectionState in ("failed", "closed"):
                if lease.changed.is_set():
                    self.journal.record("disconnect", "p2p")
                return

    async def stop(self):
        if self.stopping:
            return
        self.stopping = True
        try:
            self.room_error = None
            operation, task = self.operation, self.join_task
            if operation and operation.result in ("ok", "pending"):
                self.finish(operation, "cancelled")
            if task and not task.done():
                if not task.cancelling():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if self.action_lock is not None:
                async with self.action_lock:
                    await self.stop_room()
            else:
                await self.stop_room()
        finally:
            self.stopping = False

    async def stop_room(self, *, close_remote=True):
        if self.telemetry is not None:
            self.telemetry.end(service_only=True)
        room, self.room = self.room, None
        link, self.link = self.link, None
        self.role = self.game_port = None
        tasks = {self.poller, self.accept_timer, *self.host_workers}
        tasks.discard(None)
        tasks.discard(asyncio.current_task())
        self.poller = self.accept_timer = None
        self.peers.clear()
        self.host_seen.clear()
        self.host_links.clear()
        self.host_workers.clear()
        for task in tasks:
            task.cancel()
        try:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            try:
                await close_link(link)
            finally:
                if room and close_remote:
                    try:
                        async with asyncio.timeout(CLOSE_TIMEOUT):
                            await self.room_request("close", room=room)
                    except EXPECTED_ERRORS:
                        pass
