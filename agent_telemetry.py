"""Associate CE2 multiplayer measurements with anonymous room observations."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from hashlib import sha256
import logging
import os
import time
from uuid import uuid4

import psutil

from agent_telemetry_delivery import MAX_QUEUE, TelemetryDelivery
from agent_telemetry_ipc import IpcDecoder
from agent_telemetry_windows import CounterWindow
from telemetry_schema import (PLANES, TelemetryValidationError, canonical,
                              validate_context, validate_id, validate_record_stream)


SAMPLE_MS = 1000
WINDOW_MS = 10_000
SUBMIT_MS = 60_000
PENDING_LIMIT = 128 * 1024
MAX_TRACKS = 64
ACTIVE_PHASES = {"lobby", "loading", "running", "paused", "ending"}


@dataclass
class RoomObservation:
    scope: object
    mode: str
    local_room_id: str
    next_submit: int
    tracks: dict = field(default_factory=dict)
    pending: list = field(default_factory=list)
    pending_contexts: dict = field(default_factory=dict)
    probe_contexts: dict = field(default_factory=dict)
    probe_links: dict = field(default_factory=dict)
    last_game_windows: dict = field(default_factory=dict)
    stream_anchors: dict = field(default_factory=dict)
    probe_context: str | None = None
    context: dict | None = None
    context_key: bytes | None = None
    pending_size: int = 0
    generation: int = 0
    mapped_peers: frozenset = frozenset()


@dataclass
class CounterTrack:
    plane: str
    link_id: str | None
    window: CounterWindow


def inventory_projection(receipt, lock):
    """Join staged ZIP identity and scope to the runtime-reported entry DLL."""
    locked = {item["id"]: item for item in lock["mods"]}
    mods = []
    for item in receipt["mods"]:
        if item.get("ready") is not True:
            continue
        ident, version = item["id"], item["version"]
        library_hash = validate_id(item["hash"], digest=True)
        match = locked.get(ident)
        actual = {"id": ident, "version": version, "dll_sha256": library_hash, "load_scope": "unknown"}
        if match and (match.get("version"), match.get("sha256")) == (version, library_hash):
            if "package_sha256" in match:
                actual["package_sha256"] = validate_id(match["package_sha256"], digest=True)
                scope = match.get("load_scope")
                if scope in {"local", "synchronized"}:
                    actual["load_scope"] = scope
        mods.append(actual)
    mods.sort(key=lambda item: item["id"])
    return {"mods": mods[:256], "inventory_total": len(mods), "inventory_truncated": len(mods) > 256}


def _merge_adjacent(left, right, plane):
    """Merge two contiguous rows before any upload, preserving histogram totals."""
    if left["start_ms"] + left["duration_ms"] != right["start_ms"]:
        return None
    duration = left["duration_ms"] + right["duration_ms"]
    if duration > 60_000:
        return None
    merged = {**left, "duration_ms": duration, "window_seq": right["window_seq"]}
    merged["coverage"] = {key: value + right["coverage"][key] for key, value in left["coverage"].items()}
    merged["missing"] = {}
    for group in PLANES[plane][2]:
        a, b = left[group], right[group]
        if a is None or b is None:
            merged[group] = None
            old = left["missing"].get(group)
            new = right["missing"].get(group)
            merged["missing"][group] = old if old == new else "collector_gap"
            continue
        if a.keys() != b.keys():
            return None
        values = {}
        for key, value in a.items():
            other = b[key]
            if isinstance(value, str):
                if value != other:
                    return None
                values[key] = value
            elif isinstance(value, list):
                values[key] = [x + y for x, y in zip(value, other, strict=True)]
            elif key.endswith(("_max", "_max_ms")):
                values[key] = max(item for item in (value, other) if item is not None) if (
                    value is not None or other is not None) else None
            elif value is None or other is None:
                values[key] = value if other is None else other
            else:
                values[key] = value + other
        merged[group] = values
    return merged


class AgentTelemetry:
    def __init__(self, agent, version, inventory):
        self.agent = agent
        self.version = version
        self.inventory = inventory
        self.client_run_id = uuid4().hex
        self.decoder = IpcDecoder()
        self.loop = asyncio.get_running_loop()
        self.origin = self.loop.time()
        self.delivery = TelemetryDelivery(agent.client, agent.base, agent.ssl, self.client_run_id, version,
                                          max_queue=MAX_QUEUE - PENDING_LIMIT)
        self.observation = None
        self.process_instance_id = uuid4().hex
        self.process = psutil.Process(os.getpid())
        self.dropped_windows = 0
        self.task = self.loop.create_task(self.run())

    def now(self):
        return max(0, round((self.loop.time() - self.origin) * 1000))

    def open_room(self, room):
        self.end()
        if self.delivery.disabled:
            return
        scope = self.delivery.open(room["id"], room["token"], room.get("peer"))
        self.observation = RoomObservation(scope, room["mode"], uuid4().hex, self.now() + SUBMIT_MS)

    def _open_lan(self, local_room_id):
        self.end()
        scope = self.delivery.open()
        self.observation = RoomObservation(scope, "lan", local_room_id, self.now() + SUBMIT_MS)
        return self.observation

    def _cohort(self, observation, observed, now):
        probe = observation.probe_contexts.get(observation.probe_context)
        if probe is not None:
            result = dict(probe)
        else:
            inventory = self.inventory()
            if inventory is None:
                return None
            result = dict(inventory)
            result.update(game_mode="unknown", phase="unknown", role="unknown", simulates=None,
                          player_count=None, observer_count=None, total_count=None)
        result.update(requested_mode=observation.mode, observed_transport=observed,
                      manager_version=self.version, observed_at_ms=now)
        if observed != "webrtc_datachannel":
            result.pop("path_summary", None)
        return result

    def _peers(self, observation):
        if observation.mode == "lan":
            return {}
        if self.agent.role == "host":
            return dict(self.agent.host_links)
        if self.agent.link is not None and self.agent.room is not None:
            return {self.agent.room.get("peer"): self.agent.link}
        return {}

    def _control(self, observation, peers):
        scope = observation.scope
        if observation.mode != "lan":
            peer_set = frozenset(peer for peer in peers if peer is not None)
            if peer_set != observation.mapped_peers:
                observation.mapped_peers = peer_set
                if peer_set.difference(scope.links):
                    scope.refresh_links()
        if scope.generation != observation.generation:
            observation.generation = scope.generation
            observation.tracks.clear()
            observation.pending.clear()
            observation.pending_contexts.clear()
            observation.pending_size = 0
            observation.stream_anchors.clear()
            observation.last_game_windows.clear()
            observation.probe_links.clear()

    def _stream(self, observation, row, plane, link_id, version, start_ms, source):
        key = (row["stream_id"], row["counter_epoch"])
        if key not in observation.stream_anchors:
            if len(observation.stream_anchors) >= 256:
                raise TelemetryValidationError("capacity")
            anchor = {"start_ms": start_ms, "utc_ms": None, "clock_uncertainty_ms": None}
            if source == "agent":
                anchor = observation.scope.clock_anchor(start_ms, self.now())
            observation.stream_anchors[key] = anchor
        anchor = observation.stream_anchors[key]
        return {
            "stream_id": row["stream_id"], "counter_epoch": row["counter_epoch"],
            "source": source, "plane": plane, "scope": "link" if link_id is not None else "endpoint",
            "room_run_id": (observation.local_room_id if observation.mode == "lan" else
                            observation.scope.room_run_id) if link_id is not None else None,
            "link_id": link_id, "adapter_version": version, "anchor": anchor,
            "timebase": "source_local" if anchor["utc_ms"] is None else "agent_mono",
        }

    def _enqueue(self, observation, cohort, row, stream):
        row = validate_record_stream(row, stream)
        size = len(canonical(row)) + len(canonical(stream)) + 32
        raw_context = canonical(cohort)
        key = sha256(raw_context).digest()
        charge = len(raw_context)
        contexts = observation.pending_contexts
        if len(observation.pending) >= 64 and key in contexts:
            # Coarsen adjacent unsent windows for one stream before evicting records.
            for index in range(len(observation.pending) - 1, -1, -1):
                old_size, old_key, old_row, old_stream = observation.pending[index]
                if old_key != key or old_stream != stream:
                    continue
                merged = _merge_adjacent(old_row, row, stream["plane"])
                if merged is not None:
                    merged = validate_record_stream(merged, stream)
                    merged_size = old_size + len(canonical(merged)) - len(canonical(old_row))
                    if observation.pending_size - old_size + merged_size <= PENDING_LIMIT:
                        observation.pending[index] = (merged_size, key, merged, stream)
                        observation.pending_size += merged_size - old_size
                        return
                break
        if size + charge > PENDING_LIMIT:
            self.dropped_windows += 1
            return
        while observation.pending_size + size + (0 if key in contexts else charge) > PENDING_LIMIT:
            old_size, old_key, _, _ = observation.pending.pop(0)
            context, count, context_size = contexts[old_key]
            if count == 1:
                del contexts[old_key]
                old_size += context_size
            else:
                contexts[old_key] = (context, count - 1, context_size)
            observation.pending_size -= old_size
            self.dropped_windows += 1
        if key in contexts:
            context, count, stored_size = contexts[key]
            contexts[key] = (context, count + 1, stored_size)
        else:
            contexts[key] = (cohort, 1, charge)
            observation.pending_size += charge
        observation.pending.append((size, key, row, stream))
        observation.pending_size += size

    def _agent_rows(self, observation, track, rows):
        if observation.context is None:
            return
        for row in rows:
            try:
                stream = self._stream(observation, row, track.plane, track.link_id, self.version,
                                      row["start_ms"], "agent")
                self._enqueue(observation, observation.context, row, stream)
            except TelemetryValidationError:
                self.dropped_windows += 1

    def _track(self, observation, key, plane, link_id, now, metrics):
        track = observation.tracks.get(key)
        if track is None:
            if len(observation.tracks) >= MAX_TRACKS:
                return
            window = CounterWindow(uuid4().hex, uuid4().hex, observation.local_room_id,
                                   sorted(PLANES[plane][2]), window_ms=WINDOW_MS, sample_ms=SAMPLE_MS,
                                   process_instance_id=self.process_instance_id if plane == "manager_runtime" else None)
            track = observation.tracks[key] = CounterTrack(plane, link_id, window)
        self._agent_rows(observation, track, track.window.sample(now, metrics))

    def _process_sample(self):
        try:
            elapsed = time.process_time_ns() // 1_000_000
            return {"process": {"cpu_time_ms": elapsed, "rss_bytes": self.process.memory_info().rss}}
        except (OSError, psutil.Error):
            return {}

    async def sample(self):
        observation = self.observation
        if observation is None:
            return
        now = self.now()
        peers = self._peers(observation)
        self._control(observation, peers)
        scope = observation.scope
        if not scope.session_id:
            return
        active = {peer: link for peer, link in peers.items() if link.observed_transport}
        observed = "native_kcp" if observation.mode == "lan" else next(
            (link.observed_transport for link in active.values()), "unknown")
        cohort = self._cohort(observation, observed, now)
        if cohort is None:
            return
        key = canonical({k: v for k, v in cohort.items() if k != "observed_at_ms"})
        if observation.context_key != key:
            for track in observation.tracks.values():
                self._agent_rows(observation, track, track.window.change(now, observation.local_room_id))
            observation.context, observation.context_key = cohort, key
        live_keys = set()
        links = scope.links
        for peer, link in peers.items():
            link_id = links.get(peer)
            if link_id is None:
                continue
            snapshot = await link.traffic_snapshot()
            if self.observation is not observation:
                return
            for plane, metrics in snapshot.items():
                item = (link_id, plane)
                live_keys.add(item)
                self._track(observation, item, plane, link_id, now, metrics)
        # A dedicated endpoint row starts after there's evidence of multiplayer.
        if observation.mode == "lan" or live_keys:
            live_keys.add((None, "manager_runtime"))
            self._track(observation, (None, "manager_runtime"), "manager_runtime", None, now, self._process_sample())
        for item in observation.tracks.keys() - live_keys:
            track = observation.tracks.pop(item)
            self._agent_rows(observation, track, track.window.finish(now))
        if now >= observation.next_submit and observation.pending:
            self._flush(observation)
            observation.next_submit = now + max(SUBMIT_MS, scope.min_interval_s * 1000)

    def _flush(self, observation):
        pending = observation.pending
        contexts = observation.pending_contexts
        observation.pending, observation.pending_size = [], 0
        observation.pending_contexts = {}
        clusters = []
        for _, key, row, stream in pending:
            cohort = contexts[key][0]
            for context, definitions, rows in reversed(clusters):
                previous = definitions.get(row["stream_id"])
                if context == cohort and (previous is None or previous == stream):
                    break
            else:
                context, definitions, rows = cohort, {}, []
                clusters.append((context, definitions, rows))
            definitions[row["stream_id"]] = stream
            rows.append(dict(row))
        for context, definitions, rows in clusters:
            if len(rows) > 64:
                grouped = {}
                for row in rows:
                    stream_id = row["stream_id"]
                    place = grouped.setdefault(stream_id, [])
                    merged = _merge_adjacent(place[-1], row, definitions[stream_id]["plane"]) if place else None
                    if merged is None:
                        place.append(row)
                    else:
                        place[-1] = merged
                rows = [row for seq in grouped.values() for row in seq]
            try:
                envelope = validate_context({"schema": 1, "context": context, "streams": list(definitions.values())})
                context_id = sha256(canonical(envelope)).hexdigest()[:32]
                for row in rows:
                    row["context_id"] = context_id
                observation.scope.submit(context_id, envelope, rows, session_id=observation.scope.session_id)
            except TelemetryValidationError:
                self.dropped_windows += len(rows)

    def _probe_registration(self, message):
        context = message["context"]
        mode = context["requested_mode"]
        cid = message["context_id"]
        observation = self.observation
        if mode == "lan":
            total = context["total_count"]
            if (context["phase"] not in ACTIVE_PHASES or context["observed_transport"] != "native_kcp"
                    or total is None or total < 2 or self.agent.room is not None):
                raise TelemetryValidationError("invalid_payload")
            lan_id = message.get("lan_room_id")
            if observation is None or observation.mode != "lan" or (
                lan_id is not None and lan_id != observation.local_room_id
            ):
                observation = self._open_lan(lan_id or uuid4().hex)
        if observation is None or mode != observation.mode:
            raise TelemetryValidationError("scope_mismatch")
        known = observation.probe_contexts.get(cid)
        if known is not None:
            if known != context:
                raise TelemetryValidationError("sequence_conflict")
            return
        observation.probe_contexts[cid] = context
        active = observation.probe_contexts.get(observation.probe_context)
        if active is None or context["observed_at_ms"] >= active["observed_at_ms"]:
            observation.probe_context = cid
        while len(observation.probe_contexts) > 4:
            del observation.probe_contexts[next(iter(observation.probe_contexts))]

    def _probe_windows(self, message):
        observation = self.observation
        if observation is None:
            raise TelemetryValidationError("scope_mismatch")
        cohort = observation.probe_contexts.get(message["context_id"])
        if cohort is None:
            raise TelemetryValidationError("context_dependency_missing")
        if not observation.scope.session_id:
            return False
        peers = self._peers(observation)
        self._control(observation, peers)
        links = observation.scope.links
        observed = "native_kcp" if observation.mode == "lan" else next(
            (link.observed_transport for link in peers.values() if link.observed_transport), "unknown")
        cohort = {**cohort, "manager_version": self.version, "observed_transport": observed}
        if observed != "webrtc_datachannel":
            cohort.pop("path_summary", None)
        definitions = {stream["stream_id"]: stream for stream in message["streams"]}
        complete = True
        for row in message["records"]:
            definition = definitions[row["stream_id"]]
            link_id = definition["link_id"]
            if link_id is not None and observation.mode != "lan":
                port = definition.get("proxy_port")
                current = next((links.get(key) for key, link in peers.items() if link.port == port), None)
                remembered = observation.probe_links.get(link_id)
                if ((current is None and remembered is None) or
                        (current is not None and remembered is not None and current != remembered)):
                    complete = False
                    continue
                if remembered is None:
                    if len(observation.probe_links) >= MAX_TRACKS:
                        complete = False
                        continue
                    observation.probe_links[link_id] = current
                link_id = remembered or current
            order = (row["stream_id"], row["counter_epoch"])
            last_seq, last_end = observation.last_game_windows.get(order, (-1, -1))
            if row["window_seq"] <= last_seq:
                continue
            if row["start_ms"] < last_end or (order not in observation.last_game_windows
                                              and len(observation.last_game_windows) >= 256):
                raise TelemetryValidationError("sequence_conflict")
            stream = self._stream(observation, row, definition["plane"], link_id, definition["adapter_version"],
                                  definition["start_ms"], "game")
            self._enqueue(observation, cohort, row, stream)
            observation.last_game_windows[order] = (row["window_seq"], row["start_ms"] + row["duration_ms"])
        return complete

    def receive(self, body):
        message = self.decoder.decode(body, self.now())
        if self.delivery.disabled:
            return {"ok": False}
        operation = message["op"]
        if operation == "context_part" and "context" in message:
            self._probe_registration(message)
        elif operation == "windows":
            return {"ok": self._probe_windows(message)}
        elif operation == "leave" and self.observation is not None:
            observation = self.observation
            if message["context_id"] == observation.probe_context:
                if observation.mode == "lan":
                    self.end()
                else:
                    observation.probe_context = None
        return {"ok": True, "client_run_id": self.client_run_id, "agent_mono_ms": self.now()}

    async def run(self):
        while True:
            try:
                await self.sample()
            except (ValueError, OSError, RuntimeError) as exc:
                self.dropped_windows += 1
                logging.getLogger(__name__).debug("CE2 telemetry sample skipped (%s)", type(exc).__name__)
            await asyncio.sleep(SAMPLE_MS / 1000)

    def end(self, *, service_only=False):
        observation = self.observation
        if observation is None or service_only and observation.mode == "lan":
            return
        self.observation = None
        now = self.now()
        try:
            for track in observation.tracks.values():
                self._agent_rows(observation, track, track.window.finish(now))
            self._flush(observation)
        except (ValueError, OSError, RuntimeError):
            self.dropped_windows += 1
        finally:
            observation.scope.finish()

    async def close(self):
        self.end()
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await self.delivery.close()
