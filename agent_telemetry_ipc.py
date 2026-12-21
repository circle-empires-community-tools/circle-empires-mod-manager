"""Bounded local game probe messages for the CE2 Online agent."""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from hashlib import sha256
import json

from telemetry_schema import (
    MAX_INT,
    MAX_ROWS,
    MAX_STREAMS,
    TelemetryValidationError,
    validate_context,
    validate_id,
    validate_record_stream,
)


MAX_IPC_BYTES = 8192
FRAGMENT_BYTES = 4096
MAX_FRAGMENTS = 16
FRAGMENT_TIMEOUT_MS = 10_000
GAME_PLANES = frozenset({"game_runtime", "game_transport", "game_kcp", "game_rtt"})


def _require(condition):
    if not condition:
        raise TelemetryValidationError("invalid_payload")


def _object(value, required, optional=()):
    _require(type(value) is dict and set(required) <= value.keys() <= set(required).union(optional))


def _integer(value, minimum, maximum):
    _require(type(value) is int and minimum <= value <= maximum)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _invalid_constant(_):
    raise TelemetryValidationError("invalid_payload")


def _decode_json(body):
    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise TelemetryValidationError("invalid_payload") from None


def _descriptor(stream):
    linked = stream["plane"] != "game_runtime"
    return {
        "stream_id": stream["stream_id"],
        "source": "game",
        "plane": stream["plane"],
        "scope": "link" if linked else "endpoint",
        "room_run_id": "0" * 32 if linked else None,
        "link_id": stream["link_id"],
        "adapter_version": stream["adapter_version"],
        "timebase": "source_local",
        "counter_epoch": stream["counter_epoch"],
        "anchor": {"start_ms": stream["start_ms"], "utc_ms": None, "clock_uncertainty_ms": None},
    }


def _validated(context, descriptors):
    return validate_context({"schema": 1, "context": context, "streams": descriptors})


# The shared schema validates contexts together with stream descriptors. These local
# placeholders supply the other required half when the probe submits one half at a time.
_DUMMY_CONTEXT = {
    "game_mode": "unknown",
    "phase": "unknown",
    "role": "unknown",
    "requested_mode": "none",
    "observed_transport": "unknown",
    "player_count": None,
    "observer_count": None,
    "total_count": None,
    "simulates": None,
    "observed_at_ms": 0,
    "mods": [],
}
_DUMMY_STREAM = _descriptor({
    "stream_id": "0" * 32,
    "plane": "game_runtime",
    "link_id": None,
    "adapter_version": "1",
    "counter_epoch": "0" * 32,
    "start_ms": 0,
})


@dataclass
class _Fragments:
    context_id: str
    count: int
    digest: str
    expires_ms: int
    parts: dict[int, bytes] = field(default_factory=dict)


class IpcDecoder:
    """Validate IPC messages and retain at most one unfinished 64 KiB context."""

    def __init__(self):
        self._fragments: _Fragments | None = None

    def decode(self, body: bytes, now_ms: int) -> dict:
        _require(type(body) is bytes and 0 < len(body) <= MAX_IPC_BYTES)
        value = _decode_json(body)
        _require(type(value) is dict and type(value.get("schema")) is int and value["schema"] == 1)
        if self._fragments is not None and now_ms >= self._fragments.expires_ms:
            self._fragments = None
        op = value.get("op")
        if op == "sync":
            _object(value, {"schema", "op"})
            return {"op": op}
        context_id = validate_id(value.get("context_id"))
        if op == "context_part":
            return self._context_part(value, context_id, now_ms)
        if op == "windows":
            return self._windows(value, context_id)
        _require(op == "leave")
        _object(value, {"schema", "op", "context_id"})
        if self._fragments is not None and self._fragments.context_id == context_id:
            self._fragments = None
        return {"op": op, "context_id": context_id}

    def _context_part(self, value, context_id, now_ms):
        _object(value, {"schema", "op", "context_id", "part_index", "part_count", "sha256", "data"})
        index, count = value["part_index"], value["part_count"]
        _integer(count, 1, MAX_FRAGMENTS)
        _integer(index, 0, count - 1)
        digest = validate_id(value["sha256"], digest=True)
        encoded = value["data"]
        _require(type(encoded) is str and 0 < len(encoded) <= 4 * ((FRAGMENT_BYTES + 2) // 3))
        try:
            part = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise TelemetryValidationError("invalid_payload") from None
        _require(0 < len(part) <= FRAGMENT_BYTES)

        active = self._fragments
        if active is None or active.context_id != context_id:
            _require(active is None or index == 0)
            active = self._fragments = _Fragments(context_id, count, digest, now_ms + FRAGMENT_TIMEOUT_MS)
        _require(active.count == count and active.digest == digest)
        _require(index not in active.parts or active.parts[index] == part)
        active.parts[index] = part
        result = {"op": "context_part", "context_id": context_id}
        if len(active.parts) != count:
            return result

        self._fragments = None
        raw = b"".join(active.parts[i] for i in range(count))
        _require(sha256(raw).hexdigest() == digest)
        document = _decode_json(raw)
        _object(document, {"context"}, {"lan_room_id"})
        result["context"] = _validated(document["context"], [_DUMMY_STREAM])["context"]
        if "lan_room_id" in document:
            result["lan_room_id"] = validate_id(document["lan_room_id"])
        return result

    def _windows(self, value, context_id):
        _object(value, {"schema", "op", "context_id", "streams", "records"})
        streams, rows = value["streams"], value["records"]
        _require(type(streams) is list and 0 < len(streams) <= MAX_STREAMS)
        _require(type(rows) is list and 0 < len(rows) <= MAX_ROWS)
        stream_fields = {"stream_id", "counter_epoch", "plane", "link_id", "start_ms", "adapter_version"}
        for stream in streams:
            _object(stream, stream_fields, {"proxy_port"})
            _require(type(stream["plane"]) is str and stream["plane"] in GAME_PLANES)
            if "proxy_port" in stream:
                _require(stream["plane"] != "game_runtime")
                _integer(stream["proxy_port"], 1, 65535)
        descriptors = _validated(_DUMMY_CONTEXT, [_descriptor(stream) for stream in streams])["streams"]
        by_id = {stream["stream_id"]: stream for stream in descriptors}
        records = []
        for row in rows:
            _require(type(row) is dict and row.get("context_id") == context_id)
            stream = by_id.get(validate_id(row.get("stream_id")))
            _require(stream is not None)
            normalized = validate_record_stream(row, stream)
            _require(stream["anchor"]["start_ms"] <= normalized["start_ms"] <= MAX_INT)
            records.append(normalized)
        return {"op": "windows", "context_id": context_id, "streams": streams, "records": records}
