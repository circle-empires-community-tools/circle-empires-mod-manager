"""Bounded in-memory delivery for multiplayer performance counters. ZiQi_Star."""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import random
import re
from urllib.parse import urlsplit
from uuid import uuid4

from aiohttp import ClientError, ClientTimeout


API = "/ce2/v1/telemetry/sessions"
MAX_BODY = 64 * 1024
MAX_REPLY = 4096
MAX_QUEUE = 2 * 1024 * 1024
MAX_AGE = 600
MAX_SCOPES = 4
MAX_BATCHES = 128
RETRIES = (30, 60, 120, 300)
EMPTY = b"{}"
ID = re.compile(r"[0-9a-f]{32}")
TOKEN = re.compile(r"[0-9a-f]{64}")
VERSION = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}")


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


def _valid(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _utc(value):
    if not isinstance(value, str) or not 20 <= len(value) <= 40:
        raise ValueError("invalid timestamp")
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("invalid timestamp")
    return timestamp.timestamp()


def _retry_after(value):
    if not value or len(value) > 96:
        return 0
    try:
        if value.isascii() and value.isdecimal():
            return min(300, int(value))
        due = parsedate_to_datetime(value)
        return max(0, min(300, (due - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, OverflowError, TypeError):
        return 0


def _delay(attempt, hint=0):
    seconds = RETRIES[min(attempt - 1, len(RETRIES) - 1)]
    return min(300, max(hint, seconds + random.uniform(0, 0.1 * seconds)))


def _decode_links(value):
    if type(value) is not list or len(value) > 64:
        raise ValueError("invalid links")
    peers, links = {}, set()
    for entry in value:
        if type(entry) is not dict or set(entry) != {"peer", "link_id"}:
            raise ValueError("invalid link")
        peer, link = entry["peer"], entry["link_id"]
        if not _valid(ID, peer) or not _valid(ID, link) or peer in peers or link in links:
            raise ValueError("invalid link")
        peers[peer] = link
        links.add(link)
    return peers


class _Retry(Exception):
    def __init__(self, hint=0):
        self.hint = hint


class _Rejected(Exception):
    def __init__(self, status):
        self.status = status


@dataclass
class _Batch:
    context_id: str
    context_digest: bytes
    context: bytes
    body: bytes
    rows: int
    created: float
    due: float
    attempts: int = 0

    @property
    def size(self):
        return len(self.context) + len(self.body)


class _Quota:
    """Per-ticket request and burst limits, including retries and context writes."""
    def __init__(self, now):
        self.requests = deque()
        self.balance, self.at = MAX_BODY, now

    def wait(self, now, kind, size):
        while self.requests and self.requests[0][0] <= now - 60:
            self.requests.popleft()
        self.balance = min(MAX_BODY, self.balance + (now - self.at) * 2 * MAX_BODY / 60)
        self.at = now
        delay = max(0, (size - self.balance) * 60 / (2 * MAX_BODY))
        for relevant, limit in ((list(self.requests), 12),
                                ([x for x in self.requests if x[1] == kind],
                                 {"batch": 4, "context": 6}.get(kind, 12))):
            if len(relevant) >= limit:
                delay = max(delay, relevant[0][0] + 60 - now)
        if delay:
            return delay
        self.balance -= size
        self.requests.append((now, kind))
        return 0


class TelemetryDelivery:
    """One asynchronous delivery budget for the Agent's game launch."""

    def __init__(self, http, base, ssl, client_run_id, collector_version, *, max_queue=MAX_QUEUE):
        if not _valid(ID, client_run_id) or not _valid(VERSION, collector_version):
            raise ValueError("invalid telemetry client identity")
        if type(max_queue) is not int or not 0 < max_queue <= MAX_QUEUE:
            raise ValueError("invalid telemetry queue size")
        self.max_queue = max_queue
        self.http, self.ssl = http, ssl
        self.base = (base or "").rstrip("/")
        origin = urlsplit(self.base)
        self.disabled = (origin.scheme != "https" or not origin.hostname or
                         origin.username is not None or origin.password is not None or
                         bool(origin.query or origin.fragment))
        self.client_run_id, self.collector_version = client_run_id, collector_version
        self.loop = asyncio.get_running_loop()
        self._closing = False
        self._scopes = deque()
        self._registrations = deque()
        self.queued_bytes = 0
        self.queued_batches = 0
        self.dropped_windows = 0
        self.dropped_bytes = 0

    def open(self, room_id=None, room_token=None, peer=None):
        """Begin recording one service room or one observed native LAN room."""
        if self._closing:
            raise RuntimeError("telemetry delivery closed")
        payload = {"schema": 1, "client_run_id": self.client_run_id,
                   "collector_version": self.collector_version}
        if room_id is None:
            if room_token is not None or peer is not None:
                raise ValueError("invalid LAN telemetry scope")
            route = API
            payload["observed_mode"] = "native_kcp"
        else:
            if (not _valid(ID, room_id) or not isinstance(room_token, str) or
                    not 1 <= len(room_token) <= 128 or not room_token.isascii() or
                    peer is not None and not _valid(ID, peer)):
                raise ValueError("invalid room telemetry scope")
            route = f"/ce2/v1/rooms/{room_id}/telemetry/session"
            payload["token"] = room_token
            if peer is not None:
                payload["peer"] = peer
        self._scopes = deque(scope for scope in self._scopes if not scope.task.done())
        for scope in self._scopes:
            scope.finish()
        if len(self._scopes) >= MAX_SCOPES:
            self._scopes.popleft().abort()
        scope = TelemetryScope(self, route, _encode(payload), room_id is not None)
        self._scopes.append(scope)
        return scope

    def _disable(self):
        self.disabled = True
        for scope in self._scopes:
            scope.finish()

    def _reserve(self, batch):
        if batch.size > self.max_queue:
            return False
        while (self.queued_bytes + batch.size > self.max_queue or self.queued_batches >= MAX_BATCHES):
            oldest_scope, oldest = None, None
            for scope in self._scopes:
                candidate = next((x for x in scope._queue if x is not scope._inflight), None)
                if candidate is not None and (oldest is None or candidate.created < oldest.created):
                    oldest_scope, oldest = scope, candidate
            if oldest is None:
                return False
            oldest_scope._release(oldest, dropped=True)
        self.queued_bytes += batch.size
        self.queued_batches += 1
        return True

    def _registration_wait(self):
        now = self.loop.time()
        while self._registrations and self._registrations[0] <= now - 60:
            self._registrations.popleft()
        if len(self._registrations) >= 4:
            return self._registrations[0] + 60 - now
        self._registrations.append(now)
        return 0

    async def _request(self, method, route, body, token=None):
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "Accept-Encoding": "identity", "Cache-Control": "no-store"}
        if token is not None:
            headers["Authorization"] = "Telemetry " + token
        start = self.loop.time()
        try:
            async with self.http.request(
                method, self.base + route, data=body, headers=headers, ssl=self.ssl,
                allow_redirects=False, auto_decompress=False,
                timeout=ClientTimeout(total=8, ceil_threshold=9),
            ) as response:
                status = response.status
                if status in {408, 429} or 500 <= status <= 599 and status != 501:
                    raise _Retry(_retry_after(response.headers.get("Retry-After")))
                if not 200 <= status <= 299:
                    raise _Rejected(status)
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise _Retry()
                data = bytearray()
                async for chunk in response.content.iter_chunked(MAX_REPLY + 1):
                    data.extend(chunk)
                    if len(data) > MAX_REPLY:
                        raise _Retry()
        except (ClientError, TimeoutError, OSError):
            raise _Retry() from None
        end = self.loop.time()
        if status == 204:
            return {}, start, end
        try:
            result = json.loads(data)
        except (ValueError, RecursionError):
            raise _Retry() from None
        if type(result) is not dict:
            raise _Retry()
        return result, start, end

    async def close(self, timeout=1.0):
        """Graceful best-effort flush, then discard any remaining in-memory data."""
        self._closing = True
        tasks = []
        for scope in self._scopes:
            scope.finish()
            if not scope.task.done():
                tasks.append(scope.task)
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=max(0, min(8, timeout)))
            for scope in self._scopes:
                if scope.task in pending:
                    scope.abort()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        self._scopes.clear()


class TelemetryScope:
    def __init__(self, owner, route, registration, bound):
        self.owner = owner
        self._route, self._registration, self._bound = route, registration, bound
        self._wake = asyncio.Event()
        self._first = asyncio.Event()
        self._queue = deque()
        self._inflight = None
        self._contexts = {}
        self._links = {}
        self._quota = None
        self._token = None
        self._clock = None
        self._renew_at = float("inf")
        self._register_at = 0
        self._link_at = 0
        self._link_pending = False
        self.min_interval_s = 60
        self._register_attempts = 0
        self._link_attempts = 0
        self._renew_attempts = 0
        self._has_samples = False
        self._finish_at = None
        self.session_id = None
        self.room_run_id = None
        self.generation = 0
        self.stale = False
        self.closed = False
        self.dropped_windows = 0
        self.dropped_bytes = 0
        self.task = owner.loop.create_task(self._run())

    @property
    def links(self):
        return dict(self._links)

    async def ready(self):
        """Wait for the first registration result, never for all retries."""
        await self._first.wait()
        return self.session_id is not None

    def clock_anchor(self, start_ms, now_ms):
        result = {"start_ms": start_ms, "utc_ms": None, "clock_uncertainty_ms": None}
        if self._clock is not None:
            received_ms, midpoint, half_rtt = self._clock
            elapsed = max(0, self.owner.loop.time() - midpoint)
            result["utc_ms"] = round(received_ms + 1000 * elapsed + start_ms - now_ms)
            result["clock_uncertainty_ms"] = min(60000, round(half_rtt + 1 + elapsed))
        return result

    def refresh_links(self):
        if self._bound and self._finish_at is None and not self.closed:
            self._link_pending = True
            self._wake.set()

    def _drop(self, rows, size):
        self.dropped_windows += rows
        self.dropped_bytes += size
        self.owner.dropped_windows += rows
        self.owner.dropped_bytes += size

    def submit(self, context_id, context_payload, records, *, session_id=None):
        """Queue already projected data and freeze the batch identity and bytes."""
        if not records:
            return False
        if (self.closed or self._finish_at is not None or not self.session_id or
                session_id is not None and session_id != self.session_id):
            self._drop(len(records), 0)
            return False
        if not _valid(ID, context_id) or not isinstance(context_payload, dict):
            self._drop(len(records), 0)
            return False
        try:
            context = _encode(context_payload)
        except (TypeError, ValueError, RecursionError):
            self._drop(len(records), 0)
            return False
        if len(context) > MAX_BODY:
            self._drop(len(records), len(context))
            return False
        digest = hashlib.sha256(context).digest()
        batch_id = uuid4().hex
        base = b'{"schema":1,"batch_id":"' + batch_id.encode("ascii") + b'","records":['
        suffix = b"]}"
        parts = []
        size = len(base) + len(suffix)
        accepted = True

        def flush():
            nonlocal base, parts, size
            body = base + b",".join(parts) + suffix
            now = self.owner.loop.time()
            batch = _Batch(context_id, digest, context, body, len(parts), now, now)
            reserved = self.owner._reserve(batch)
            if reserved:
                self._queue.append(batch)
            else:
                self._drop(batch.rows, batch.size)
            base = b'{"schema":1,"batch_id":"' + uuid4().hex.encode("ascii") + b'","records":['
            parts, size = [], len(base) + len(suffix)
            return reserved

        for row in records:
            if not isinstance(row, dict) or row.get("context_id") != context_id:
                self._drop(1, 0)
                accepted = False
                continue
            try:
                raw = _encode(row)
            except (TypeError, ValueError, RecursionError):
                self._drop(1, 0)
                accepted = False
                continue
            if len(raw) + len(base) + len(suffix) > MAX_BODY:
                self._drop(1, len(raw))
                accepted = False
                continue
            if len(parts) >= 64 or size + len(raw) + bool(parts) > MAX_BODY:
                accepted = flush() and accepted
            size += len(raw) + bool(parts)
            parts.append(raw)
        if parts:
            accepted = flush() and accepted
        self._wake.set()
        return accepted

    def finish(self):
        if self._finish_at is None:
            self._finish_at = self.owner.loop.time() + 8
            self._wake.set()

    def abort(self):
        self.finish()
        self.closed = True
        self._discard()
        self._registration = None
        self._token = None
        self._first.set()
        self.task.cancel()

    def _discard(self):
        while self._queue:
            self._release(self._queue[0], dropped=True)

    def _release(self, batch, *, dropped):
        self._queue.remove(batch)
        self.owner.queued_bytes -= batch.size
        self.owner.queued_batches -= 1
        if dropped:
            self._drop(batch.rows, batch.size)

    def _note_clock(self, result, start, end):
        try:
            received = _utc(result.get("received_at_utc"))
        except (ValueError, OverflowError, OSError):
            return
        self._clock = (1000 * received, (start + end) / 2, 500 * (end - start))

    def _lease(self, result):
        try:
            remaining = _utc(result.get("expires_at_utc")) - _utc(result.get("received_at_utc"))
        except (ValueError, OverflowError, OSError):
            raise _Retry() from None
        if not 0 < remaining <= 25 * 60 * 60:
            raise _Retry()
        self._renew_at = self.owner.loop.time() + max(10, remaining - 120)

    def _set_interval(self, value):
        if type(value) is int and 1 <= value <= 300:
            self.min_interval_s = value

    async def _register(self):
        wait = self.owner._registration_wait()
        if wait:
            self._register_at = self.owner.loop.time() + wait
            return
        try:
            reply, start, end = await self.owner._request("POST", self._route, self._registration)
            sid, token, room = (reply.get(key) for key in ("session_id", "telemetry_token", "room_run_id"))
            binding = "server_bound" if self._bound else "unbound_client_reported"
            if (type(reply.get("schema")) is not int or reply["schema"] != 1 or
                    reply.get("binding") != binding or not _valid(ID, sid) or not _valid(TOKEN, token) or
                    (not _valid(ID, room) if self._bound else room is not None)):
                raise _Retry()
            try:
                links = _decode_links(reply.get("links"))
            except ValueError:
                raise _Retry() from None
            if not self._bound and links:
                raise _Retry()
            self._lease(reply)
            self._note_clock(reply, start, end)
            self._set_interval(reply.get("min_interval_s"))
            self.session_id, self.room_run_id, self._token = sid, room, token
            self._links = links
            self._quota = _Quota(end)
            self._register_attempts = 0
            self._link_attempts = 0
            self._renew_attempts = 0
            self._link_at = 0
            self.stale = False
        except _Retry as exc:
            self._register_attempts += 1
            self._register_at = self.owner.loop.time() + _delay(self._register_attempts, exc.hint)
        except _Rejected as exc:
            if exc.status in {404, 405, 501}:
                self.owner._disable()
            self.finish()
        finally:
            self._first.set()

    def _invalidate(self):
        self._discard()
        self._contexts.clear()
        self._links = {}
        self.session_id = self.room_run_id = self._token = None
        self._clock = None
        self._has_samples = False
        self.stale = True
        self.generation += 1
        self._register_at = self.owner.loop.time() + 30

    async def _call(self, method, path, body):
        timeout = None if self._finish_at is None else max(0, self._finish_at - self.owner.loop.time())
        try:
            async with asyncio.timeout(timeout):
                result, start, end = await self.owner._request(
                    method, f"{API}/{self.session_id}/{path}", body, self._token)
        except TimeoutError:
            raise _Retry() from None
        self._note_clock(result, start, end)
        return result

    async def _maintenance(self, kind):
        try:
            reply = await self._call("POST", kind, EMPTY)
            if type(reply.get("schema")) is not int or reply["schema"] != 1:
                raise _Retry()
            try:
                links = _decode_links(reply.get("links"))
            except ValueError:
                raise _Retry() from None
            if not self._bound and links:
                raise _Retry()
            if kind == "renew":
                self._lease(reply)
                self._set_interval(reply.get("min_interval_s"))
                self._renew_attempts = 0
            self._links = links
            self._link_attempts = 0
            self._link_at = self.owner.loop.time() + 5
        except _Retry as exc:
            if kind == "renew":
                self._renew_attempts += 1
                self._renew_at = self.owner.loop.time() + _delay(self._renew_attempts, exc.hint)
            else:
                self._link_attempts += 1
                self._link_pending = True
                self._link_at = self.owner.loop.time() + _delay(self._link_attempts, exc.hint)
        except _Rejected as exc:
            if exc.status == 401:
                self._invalidate()
            elif kind == "renew":
                self._renew_at = self.owner.loop.time() + 300
            else:
                self._link_at = self.owner.loop.time() + 60

    async def _send(self, batch, kind):
        self._inflight = batch
        try:
            if kind == "context":
                if len(self._contexts) >= 256 or batch.context_id in self._contexts:
                    raise _Rejected(409)
                result = await self._call("PUT", f"contexts/{batch.context_id}", batch.context)
                if result.get("context_id") != batch.context_id:
                    raise _Retry()
                self._contexts[batch.context_id] = batch.context_digest
            else:
                reply = await self._call("POST", "batches", batch.body)
                accepted, duplicate = reply.get("accepted"), reply.get("duplicate")
                if (type(accepted) is not int or type(duplicate) is not int or
                        accepted < 0 or duplicate < 0 or accepted + duplicate != batch.rows):
                    raise _Retry()
                if "expires_at_utc" in reply:
                    self._lease(reply)
                self._has_samples = True
                self._set_interval(reply.get("min_interval_s"))
                self._release(batch, dropped=False)
        except _Retry as exc:
            batch.attempts += 1
            if batch.attempts > len(RETRIES):
                self._release(batch, dropped=True)
            else:
                batch.due = self.owner.loop.time() + _delay(batch.attempts, exc.hint)
        except _Rejected as exc:
            if exc.status == 401:
                self._invalidate()
            else:
                self._release(batch, dropped=True)
        finally:
            self._inflight = None

    async def _run(self):
        try:
            while not self.owner.disabled and not self.closed:
                self._wake.clear()
                now = self.owner.loop.time()
                if self._finish_at is not None and now >= self._finish_at:
                    break
                while self._queue and now - self._queue[0].created >= MAX_AGE:
                    self._release(self._queue[0], dropped=True)
                deadlines = [now + 60]
                if self._finish_at is not None:
                    deadlines.append(self._finish_at)
                if self.session_id is None:
                    if self._finish_at is not None:
                        break
                    if now >= self._register_at:
                        await self._register()
                        continue
                    deadlines.append(self._register_at)
                else:
                    if self._finish_at is not None and not self._queue:
                        if self._quota.wait(now, "close", len(EMPTY)) <= 0:
                            try:
                                await self._call("POST", "close", EMPTY)
                            except (_Retry, _Rejected):
                                pass
                        break
                    if self._finish_at is None and self._link_pending:
                        if now >= self._link_at:
                            wait = self._quota.wait(now, "links", len(EMPTY))
                            if not wait:
                                self._link_pending = False
                                await self._maintenance("links")
                                continue
                            self._link_at = now + wait
                        deadlines.append(self._link_at)
                    if self._finish_at is None and self._has_samples:
                        if now >= self._renew_at:
                            wait = self._quota.wait(now, "renew", len(EMPTY))
                            if not wait:
                                await self._maintenance("renew")
                                continue
                            self._renew_at = now + wait
                        deadlines.append(self._renew_at)
                    if self._queue:
                        batch = self._queue[0]
                        have_context = self._contexts.get(batch.context_id) == batch.context_digest
                        kind = "batch" if have_context else "context"
                        # A sampling deadline can generate several context-specific batches.
                        # The advertised interval applies at the caller's sampling boundary.
                        due = batch.due
                        if now >= due:
                            size = len(batch.body) if have_context else len(batch.context)
                            wait = self._quota.wait(now, kind, size)
                            if not wait:
                                await self._send(batch, kind)
                                continue
                            due = now + wait
                        deadlines.extend((due, batch.created + MAX_AGE))
                try:
                    async with asyncio.timeout(max(0, min(deadlines) - self.owner.loop.time())):
                        await self._wake.wait()
                except TimeoutError:
                    pass
        finally:
            self.closed = True
            self._discard()
            self._registration = self._token = None
            self.session_id = self.room_run_id = None
            self._links = {}
            self._first.set()
