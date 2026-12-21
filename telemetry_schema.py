"""Closed v1 wire schema for CE2 multiplayer telemetry by ZiQi_Star."""
from __future__ import annotations

from hashlib import sha256
import json
import math
import re


MAX_INT = (1 << 53) - 1
MAX_EPOCH_MS = 86_400_000
MAX_WINDOW_MS = 60_000
MAX_BODY_BYTES = 65_536
MAX_ROWS = MAX_STREAMS = 64
MAX_MODS = 256
MAX_CAPABILITIES = 64

CLIENT_SOURCES = frozenset({"game", "agent"})
RTT_BUCKETS = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, math.inf)
TIMING_BUCKETS = (1, 2, 4, 8, 16, 33, 66, 125, 250, 500, 1000, 5000, math.inf)
MISSING_REASONS = frozenset({"not_applicable", "unsupported", "no_peer", "baseline_missing",
                             "stale", "collector_gap", "capacity"})
SCHEDULER_KINDS = frozenset({"dsp_relay", "ce2_relay", "control", "dsp_bulk", "ce2_bulk"})

# Each plane has one permitted source and a fixed set of scopes and groups.
PLANES = {
    "game_transport": ("game", {"link"}, {"traffic"}),
    "game_kcp": ("game", {"link"}, {"retransmit", "queue"}),
    "game_rtt": ("game", {"link"}, {"rtt"}),
    "game_runtime": ("game", {"endpoint"}, {"process", "simulation"}),
    "agent_game_socket": ("agent", {"link"}, {"traffic", "loss", "queue"}),
    "relay_tunnel": ("agent", {"link"}, {"traffic", "loss", "queue"}),
    "p2p_channel": ("agent", {"link"}, {"traffic", "loss", "queue"}),
    "p2p_dtls_transport": ("agent", {"link"}, {"traffic", "loss", "queue"}),
    "manager_runtime": ("agent", {"endpoint"}, {"process"}),
    "collector": ("agent", {"endpoint"}, {"collector"}),
    "relay_forward": ("relay", {"link"}, {"relay_forward", "loss", "queue"}),
    "relay_rooms": ("relay", {"room", "node"}, {"concurrency"}),
    "relay_rejections": ("relay", {"node"}, {"loss"}),
    "scheduler": ("scheduler", {"node"}, {"scheduler", "queue"}),
    "http_payload": ("scheduler", {"node"}, {"traffic"}),
    "node_host": ("node", {"node"}, {"node"}),
    "node_external_nic": ("node", {"node"}, {"traffic", "nic_errors"}),
    "shared_service": ("node", {"node"}, {"process"}),
}
_GROUPS = frozenset().union(*(plane[2] for plane in PLANES.values()))
_ID = re.compile(r"[0-9a-f]{32}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\Z")
_MOD_ID = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")


class TelemetryValidationError(ValueError):
    """The payload violates the telemetry schema; never contains submitted values."""


def _require(condition):
    if not condition:
        raise TelemetryValidationError("invalid_payload")


def _object(value, required=(), optional=()):
    _require(type(value) is dict)
    keys = value.keys()
    _require(keys >= set(required) and keys <= set(required).union(optional))
    return value


def _array(value, maximum, minimum=0):
    _require(type(value) is list and minimum <= len(value) <= maximum)
    return value


def _integer(value, maximum=MAX_INT, minimum=0):
    _require(type(value) is int and minimum <= value <= maximum)
    return value


def _number(value, maximum=MAX_INT):
    _require(type(value) in (int, float) and 0 <= value <= maximum)
    if type(value) is float and value.is_integer():
        return int(value)
    return value


def _enum(value, allowed):
    _require(type(value) is str and value in allowed)
    return value


def _label(value, pattern=_LABEL):
    _require(type(value) is str and pattern.fullmatch(value) is not None)
    return value


def validate_id(value, *, digest=False):
    """Validate a lowercase 128-bit identifier or 256-bit SHA-256 digest."""
    return _label(value, _DIGEST if digest else _ID)


def canonical(value):
    """Serialize normalized JSON deterministically for storage and deduplication."""
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                          separators=(",", ":")).encode("ascii")
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise TelemetryValidationError("invalid_payload") from exc


def _bounded_document(document):
    _require(len(canonical(document)) <= MAX_BODY_BYTES)
    return document


def _nullable(value, validator, *args):
    return None if value is None else validator(value, *args)


def _inventory(value):
    mods = []
    for item in _array(value, MAX_MODS):
        _object(item, {"id", "version", "load_scope"}, {"package_sha256", "dll_sha256"})
        mod = {"id": _label(item["id"], _MOD_ID), "version": _nullable(item["version"], _label),
               "load_scope": _enum(item["load_scope"], {"local", "synchronized", "unknown"})}
        for key in ("package_sha256", "dll_sha256"):
            mod[key] = _nullable(item.get(key), _label, _DIGEST)
        mods.append(mod)
    _require(len({mod["id"] for mod in mods}) == len(mods))
    return sorted(mods, key=lambda mod: mod["id"])


def environment_id(context):
    """Return the validated reference or hash the normalized loaded-Mod inventory."""
    if "mods" not in context:
        return context.get("environment_id")
    inventory = {key: context[key] for key in ("mods", "inventory_truncated", "inventory_total")}
    return sha256(canonical(inventory)).hexdigest()


def _capabilities(value):
    capabilities = []
    for item in _array(value, MAX_CAPABILITIES):
        _object(item, {"id", "version", "state"})
        capabilities.append({"id": _label(item["id"], _MOD_ID),
                             "version": _nullable(item["version"], _label),
                             "state": _enum(item["state"], {"active", "inactive", "supported", "unsupported",
                                                            "negotiated", "degraded", "unknown"})})
    _require(len({capability["id"] for capability in capabilities}) == len(capabilities))
    return sorted(capabilities, key=lambda capability: capability["id"])


_CONTEXT_ENUMS = {
    "game_mode": {"coop", "pvp", "unknown"},
    "phase": {"lobby", "loading", "running", "paused", "ending", "unknown"},
    "role": {"host_player", "client_player", "observer", "unknown"},
    "requested_mode": {"lan", "p2p", "relay", "none"},
    "observed_transport": {"native_kcp", "webrtc_datachannel", "udp_relay", "unknown"},
}
_CONTEXT_COUNTS = {"player_count": 256, "observer_count": 256, "total_count": 256}
_CONTEXT_OPTIONAL_COUNTS = {"map_rings": MAX_INT, "map_size": MAX_INT, "world_population": MAX_INT,
                            "simulating_endpoint_count": 256}
_CONTEXT_VERSIONS = {"game_version", "manager_version", "probe_version"}
_CONTEXT_SERVER_COUNTS = {"relay_room_bytes_per_sec", "relay_global_bytes_per_sec", "external_nic_count"}


def _path_summary(value):
    required = {"local_candidate_type", "remote_candidate_type", "address_family", "switch_count", "status"}
    _object(value, required)
    types = {"host", "srflx", "prflx", "relay"}
    result = {key: _nullable(value[key], _enum, types) for key in ("local_candidate_type", "remote_candidate_type")}
    result["address_family"] = _nullable(value["address_family"], _enum, {"ipv4", "ipv6"})
    result["switch_count"] = _integer(value["switch_count"])
    result["status"] = _enum(value["status"], {"observed", "unknown"})
    has_details = [result[key] is not None for key in ("local_candidate_type", "remote_candidate_type", "address_family")]
    _require(all(has_details) if result["status"] == "observed" else not any(has_details))
    return result


def _validate_context_values(value, server):
    required = set(_CONTEXT_ENUMS) | _CONTEXT_COUNTS.keys() | {"simulates", "observed_at_ms"}
    optional = set(_CONTEXT_VERSIONS) | _CONTEXT_OPTIONAL_COUNTS.keys() | {
        "source", "provenance", "path_summary", "mods", "inventory_truncated", "inventory_total",
        "environment_id", "capabilities",
    }
    if server:
        optional |= _CONTEXT_SERVER_COUNTS | {"external_nic_config_digest"}
    _object(value, required, optional)
    result = {field: _enum(value[field], allowed) for field, allowed in _CONTEXT_ENUMS.items()}
    for field, maximum in (_CONTEXT_COUNTS | _CONTEXT_OPTIONAL_COUNTS).items():
        if field in value:
            result[field] = _nullable(value[field], _integer, maximum)
    players, observers, total = result["player_count"], result["observer_count"], result["total_count"]
    if total is not None:
        _require((players or 0) + (observers or 0) <= total)
        _require(players is None or observers is None or players + observers == total)
        _require((result.get("simulating_endpoint_count") or 0) <= total)
    for field in _CONTEXT_VERSIONS:
        if field in value:
            result[field] = _nullable(value[field], _label)
    _require(value["simulates"] is None or type(value["simulates"]) is bool)
    result["simulates"] = value["simulates"]
    result["observed_at_ms"] = _integer(value["observed_at_ms"])
    source = "server_observed" if server else "client_reported"
    result["source"] = _enum(value.get("source", source), {source})
    if "path_summary" in value:
        result["path_summary"] = _nullable(value["path_summary"], _path_summary)
        _require(result["path_summary"] is None or result["observed_transport"] == "webrtc_datachannel")
    if "capabilities" in value:
        result["capabilities"] = _capabilities(value["capabilities"])
    if "mods" in value:
        mods = _inventory(value["mods"])
        inventory_total = _integer(value.get("inventory_total", len(mods)), 65_535, len(mods))
        truncated = value.get("inventory_truncated", False)
        _require(type(truncated) is bool and truncated == (inventory_total > len(mods)))
        result.update(mods=mods, inventory_truncated=truncated, inventory_total=inventory_total)
        if "environment_id" in value:
            _require(validate_id(value["environment_id"], digest=True) == environment_id(result))
    else:
        _require(value.keys().isdisjoint({"inventory_truncated", "inventory_total"}))
        _require(server or "environment_id" in value)
        if "environment_id" in value:
            result["environment_id"] = validate_id(value["environment_id"], digest=True)
    for field in _CONTEXT_SERVER_COUNTS & value.keys():
        result[field] = _integer(value[field])
    if "external_nic_config_digest" in value:
        result["external_nic_config_digest"] = validate_id(value["external_nic_config_digest"], digest=True)
    # The context stamp applies to every field without an explicit override.
    if "provenance" in value:
        fields = result.keys() - {"source", "observed_at_ms"}
        result["provenance"] = {}
        for name, observation in _object(value["provenance"], optional=fields).items():
            _object(observation, {"source", "observed_at_ms"})
            result["provenance"][name] = {"source": _enum(observation["source"], {source}),
                                           "observed_at_ms": _integer(observation["observed_at_ms"])}
    return result


def _plane_definition(source, plane):
    _require(type(plane) is str and plane in PLANES)
    if plane == "collector" and source == "node":
        return "node", {"node"}, {"collector"}
    return PLANES[plane]


def _validate_stream(value):
    required = {"stream_id", "source", "plane", "scope", "room_run_id", "link_id", "adapter_version",
                "timebase", "counter_epoch", "anchor"}
    _object(value, required, {"direction", "kind"})
    source = _enum(value["source"], CLIENT_SOURCES | {"relay", "scheduler", "node"})
    allowed_source, scopes, _ = _plane_definition(source, value["plane"])
    _require(source == allowed_source)
    scope = _enum(value["scope"], scopes)
    _require((value["room_run_id"] is not None) == (scope in {"link", "room"}))
    _require((value["link_id"] is not None) == (scope == "link"))
    result = {"stream_id": validate_id(value["stream_id"]), "source": source, "plane": value["plane"],
              "scope": scope, "room_run_id": _nullable(value["room_run_id"], _label, _ID),
              "link_id": _nullable(value["link_id"], _label, _ID), "adapter_version": _label(value["adapter_version"]),
              "counter_epoch": validate_id(value["counter_epoch"])}
    timebase = _enum(value["timebase"], {"agent_mono", "source_local"} if source in CLIENT_SOURCES else {"server_boot"})
    anchor = _object(value["anchor"], {"start_ms", "utc_ms", "clock_uncertainty_ms"})
    _require((anchor["utc_ms"] is None) == (timebase == "source_local"))
    _require((anchor["clock_uncertainty_ms"] is None) == (timebase == "source_local"))
    result["timebase"] = timebase
    result["anchor"] = {"start_ms": _integer(anchor["start_ms"]),
                        "utc_ms": _nullable(anchor["utc_ms"], _integer),
                        "clock_uncertainty_ms": _nullable(anchor["clock_uncertainty_ms"], _integer, MAX_EPOCH_MS)}
    if value["plane"] == "relay_forward":
        result["direction"] = _enum(value.get("direction"), {"host_to_guest", "guest_to_host"})
    else:
        _require("direction" not in value)
    if "kind" in value:
        _require(value["plane"] == "http_payload")
        result["kind"] = _enum(value["kind"], {"download", "control", "telemetry"})
    return result


def validate_context(document):
    """Validate and normalize one immutable context and its stream/epoch registrations."""
    _object(document, {"schema", "context", "streams"})
    _integer(document["schema"], 1, 1)
    streams = [_validate_stream(stream) for stream in _array(document["streams"], MAX_STREAMS, 1)]
    _require(len({stream["stream_id"] for stream in streams}) == len(streams))
    sides = {stream["source"] in CLIENT_SOURCES for stream in streams}
    _require(len(sides) == 1)
    context = _validate_context_values(document["context"], server=sides == {False})
    return _bounded_document({"schema": 1, "context": context,
                              "streams": sorted(streams, key=lambda stream: stream["stream_id"])})


_ROW_FIELDS = {"stream_id", "counter_epoch", "window_seq", "context_id", "start_ms", "duration_ms",
               "coverage", "missing"}
_COVERAGE_FIELDS = {"sample_count", "observed_ms", "expected_samples", "late_sample_count"}


def _validate_row(value):
    _object(value, _ROW_FIELDS, _GROUPS)
    result = {field: validate_id(value[field]) for field in ("stream_id", "counter_epoch", "context_id")}
    result["window_seq"] = _integer(value["window_seq"])
    result["duration_ms"] = _integer(value["duration_ms"], MAX_WINDOW_MS, 1)
    result["start_ms"] = _integer(value["start_ms"], MAX_INT - result["duration_ms"])
    coverage = _object(value["coverage"], _COVERAGE_FIELDS)
    result["coverage"] = {field: _integer(coverage[field]) for field in _COVERAGE_FIELDS}
    _require(coverage["observed_ms"] <= result["duration_ms"] and coverage["late_sample_count"] <= coverage["sample_count"])
    missing = _object(value["missing"], optional=_GROUPS)
    result["missing"] = {name: _enum(reason, MISSING_REASONS) for name, reason in missing.items()}
    for name in value.keys() & _GROUPS:
        _require((value[name] is None) == (name in missing))
        if value[name] is not None:
            _require(type(value[name]) is dict and coverage["observed_ms"] > 0)
        result[name] = value[name]
    for name in missing:
        result[name] = None
    return result


def validate_batch(document):
    """Validate row envelopes and metric syntax before consulting registered streams."""
    _object(document, {"schema", "batch_id", "records"})
    _integer(document["schema"], 1, 1)
    records = [_validate_row(row) for row in _array(document["records"], MAX_ROWS, 1)]
    for row in records:
        for group in row.keys() & _GROUPS:
            if row[group] is not None:
                row[group] = _metric(group, row[group], row["duration_ms"])
    return _bounded_document({"schema": 1, "batch_id": validate_id(document["batch_id"]), "records": records})


_COUNTERS = {
    "traffic": {"rx_bytes", "tx_bytes", "rx_datagrams", "tx_datagrams", "keepalive_bytes", "keepalive_datagrams"},
    "relay_forward": {"authenticated_rx_bytes", "authenticated_rx_datagrams", "empty_keepalive_rx_bytes",
                      "empty_keepalive_rx_datagrams", "egress_granted_bytes", "egress_granted_datagrams",
                      "sendto_called_bytes", "sendto_called_datagrams"},
    "retransmit": {"kcp_retransmitted_segments", "kcp_fast_retransmitted_segments",
                   "kcp_timeout_retransmitted_segments", "lockstep_resend_requests"},
    "nic_errors": {"rx_errors", "tx_errors", "rx_dropped", "tx_dropped"},
    "concurrency": {"ce2_relay_rooms", "ce2_p2p_rooms", "ce2_announced_rooms", "ce2_peer_leases", "dsp_room_leases",
                    "active_downloads", "active_uploads", "telemetry_sessions"},
    "collector": {"windows_dropped", "records_rejected", "batches_retried", "buffer_overflow_bytes",
                  "upload_payload_bytes", "spool_bytes_max"},
}
_REJECTIONS = {"relay_format_rejected", "relay_auth_failed", "relay_replay_or_old"}
_CHANNEL_LOSS = {"local_channel_closed", "local_buffer_full"}
_FORWARD_LOSS = {"relay_target_missing", "room_budget_denied", "global_budget_denied", "egress_rejected",
                 "egress_expired", "egress_cancelled", "stale_callback_skipped", "send_callback_error"}
_LOSS_BY_PLANE = {
    "relay_rejections": _REJECTIONS,
    "relay_forward": _FORWARD_LOSS,
    "relay_tunnel": _REJECTIONS | {"relay_target_missing", "send_callback_error"},
    "p2p_channel": _CHANNEL_LOSS,
    "agent_game_socket": {"send_callback_error"},
    "p2p_dtls_transport": set(),
}
_SCHEDULER_DELTAS = {"granted_bytes", "grants", "waited", "cancelled", "expired", "rejected", "preempted", "callback_errors"}
_PROCESS_KINDS = {"game_runtime": "game", "manager_runtime": "manager", "shared_service": "shared_service"}


def _check_subset(result, subset, total):
    if subset in result and total in result:
        _require(result[subset] <= result[total])


def _counts(value, fields):
    _require(bool(_object(value, optional=fields)))
    return {name: _integer(count) for name, count in value.items()}


def _histogram_fields(count, prefix):
    return {count, f"{prefix}_sum_ms", f"{prefix}_max_ms", f"{prefix}_buckets"}


def _histogram(value, result, count_key, prefix, bounds):
    fields = _histogram_fields(count_key, prefix)
    if value.keys().isdisjoint(fields):
        return
    _require(value.keys() >= fields)
    count = _integer(value[count_key])
    bucket_key = f"{prefix}_buckets"
    sum_key, max_key = f"{prefix}_sum_ms", f"{prefix}_max_ms"
    buckets = [_integer(n) for n in _array(value[bucket_key], len(bounds), len(bounds))]
    _require(count == sum(buckets))
    result[count_key], result[bucket_key] = count, buckets
    total = _nullable(value[sum_key], _number, MAX_EPOCH_MS)
    maximum = _nullable(value[max_key], _number, MAX_EPOCH_MS)
    if not count:
        _require(total is None and maximum is None)
    else:
        _require(total is not None and maximum is not None)
        _require((maximum <= total or math.isclose(maximum, total)) and
                 (total <= count * maximum or math.isclose(total, count * maximum)))
        last = max(index for index, bucket in enumerate(buckets) if bucket)
        _require(maximum <= bounds[last] and (last == 0 or maximum > bounds[last - 1]))
        # One observation is the reported maximum. Remaining values must fit their bucket bounds.
        minimum_total = maximum
        maximum_total = maximum
        for index in range(last + 1):
            observations = buckets[index] - int(index == last)
            minimum_total += observations * (bounds[index - 1] if index else 0)
            maximum_total += observations * min(bounds[index], maximum)
        _require((minimum_total <= total or math.isclose(minimum_total, total)) and
                 (total <= maximum_total or math.isclose(total, maximum_total)))
    result[sum_key], result[max_key] = total, maximum


def _gauge(value, result, count_key, sum_key, max_key):
    fields = {count_key, sum_key, max_key}
    if value.keys().isdisjoint(fields):
        return
    _require(value.keys() >= fields)
    count = _integer(value[count_key])
    total = _nullable(value[sum_key], _integer)
    maximum = _nullable(value[max_key], _integer)
    if count:
        _require(total is not None and maximum is not None and maximum <= total <= count * maximum)
    else:
        _require(total is None and maximum is None)
    result.update({count_key: count, sum_key: total, max_key: maximum})


def _rtt(value):
    _object(value, {"kind", "count", "sum_ms", "max_ms", "buckets"})
    result = {"kind": _enum(value["kind"], {"mirror_rtt_ema", "mirror_pong_sample"})}
    histogram = {"count": value["count"], **{f"rtt_{field}": value[field] for field in ("sum_ms", "max_ms", "buckets")}}
    normalized = {}
    _histogram(histogram, normalized, "count", "rtt", RTT_BUCKETS)
    result.update({field.removeprefix("rtt_"): data for field, data in normalized.items()})
    return result


def _queue(value):
    gauges = {"queue_samples", "queue_bytes_sum", "queue_bytes_max", "queue_items_sum", "queue_items_max"}
    _require(bool(_object(value, optional=gauges | _histogram_fields("wait_count", "wait"))))
    result = {}
    for stem in ("queue_bytes", "queue_items"):
        if f"{stem}_sum" in value or f"{stem}_max" in value:
            _gauge(value, result, "queue_samples", f"{stem}_sum", f"{stem}_max")
    _require("queue_samples" not in value or "queue_samples" in result)
    _histogram(value, result, "wait_count", "wait", RTT_BUCKETS)
    return result


def _process(value, plane):
    fields = {"cpu_time_ms", "rss_samples", "rss_bytes_sum", "rss_bytes_max", "kind"}
    _object(value, {"process_instance_id"}, fields)
    _require(not value.keys().isdisjoint(fields - {"kind"}))
    kinds = {_PROCESS_KINDS[plane]} if plane else set(_PROCESS_KINDS.values())
    result = {"process_instance_id": validate_id(value["process_instance_id"])}
    if "kind" in value or plane:
        result["kind"] = _enum(value.get("kind", _PROCESS_KINDS[plane] if plane else None), kinds)
    if "cpu_time_ms" in value:
        result["cpu_time_ms"] = _number(value["cpu_time_ms"], MAX_EPOCH_MS)
    _gauge(value, result, "rss_samples", "rss_bytes_sum", "rss_bytes_max")
    return result


def _simulation(value, duration_ms):
    fields = {"simulation_no_progress_ms", "gs_delta", "ls_delta", "world_population_max", "simulation_failed_calls"}
    _require(bool(_object(value, optional=fields | _histogram_fields("frame_count", "frame_interval") |
                          _histogram_fields("simulation_step_count", "simulation_duration"))))
    result = {field: _integer(value[field]) for field in value.keys() & fields - {"simulation_no_progress_ms"}}
    if "simulation_no_progress_ms" in value:
        result["simulation_no_progress_ms"] = _number(value["simulation_no_progress_ms"], duration_ms)
    _histogram(value, result, "frame_count", "frame_interval", TIMING_BUCKETS)
    _histogram(value, result, "simulation_step_count", "simulation_duration", TIMING_BUCKETS)
    return result


def _node(value):
    ticks = {f"cpu_{name}_ticks" for name in ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")}
    memory = {"mem_samples", "mem_total_bytes", "mem_available_bytes_sum", "mem_available_bytes_min"}
    fields = ticks | {"ticks_per_second", "logical_cpus"}
    _require(bool(_object(value, optional=fields | memory | _histogram_fields("loop_lag_count", "loop_lag"))))
    result = {field: _integer(value[field]) for field in value.keys() & fields}
    for field in {"ticks_per_second", "logical_cpus"} & result.keys():
        _require(result[field] > 0)
    if not value.keys().isdisjoint(memory):
        _require(value.keys() >= memory)
        count = _integer(value["mem_samples"])
        available = _nullable(value["mem_available_bytes_sum"], _integer)
        minimum = _nullable(value["mem_available_bytes_min"], _integer)
        total = _nullable(value["mem_total_bytes"], _integer)
        if count:
            _require(available is not None and minimum is not None and total is not None)
            _require(count * minimum <= available <= count * total)
        else:
            _require(available is None and minimum is None)
        result.update(mem_samples=count, mem_total_bytes=total, mem_available_bytes_sum=available,
                      mem_available_bytes_min=minimum)
    _histogram(value, result, "loop_lag_count", "loop_lag", TIMING_BUCKETS)
    return result


def _scheduler(value):
    limits = {"max_chunk", "max_pending", "max_datagrams", "max_datagram_bytes"}
    _object(value, limits | {"rates", "kinds"})
    rates = _object(value["rates"], {"total", "low", "ce2", "dsp"})
    result = {field: _integer(value[field], minimum=1) for field in limits}
    result["rates"] = {kind: _number(rate) for kind, rate in rates.items()}
    _require(all(result["rates"].values()))
    result["kinds"] = {}
    pending = {"pending_samples", "pending_sum", "pending_max"}
    for kind, stats in _object(value["kinds"], optional=SCHEDULER_KINDS).items():
        _require(bool(_object(stats, optional=_SCHEDULER_DELTAS | pending)))
        normalized = {field: _integer(stats[field]) for field in stats.keys() & _SCHEDULER_DELTAS}
        _gauge(stats, normalized, "pending_samples", "pending_sum", "pending_max")
        result["kinds"][kind] = normalized
    _require(bool(result["kinds"]))
    return result


def _metric(name, value, duration_ms, plane=None):
    if name == "loss":
        fields = _LOSS_BY_PLANE[plane] if plane else set().union(*_LOSS_BY_PLANE.values())
        return _counts(value, fields | {f"{field}_bytes" for field in fields})
    if name == "rtt":
        return _rtt(value)
    if name == "queue":
        return _queue(value)
    if name == "process":
        return _process(value, plane)
    if name == "simulation":
        return _simulation(value, duration_ms)
    if name == "scheduler":
        return _scheduler(value)
    if name == "node":
        return _node(value)
    fields = _COUNTERS[name]
    if name == "traffic" and plane and plane != "relay_tunnel":
        fields = fields - {"keepalive_bytes", "keepalive_datagrams"}
    if name == "traffic" and plane == "http_payload":
        fields = fields & {"rx_bytes", "tx_bytes"}
    result = _counts(value, fields)
    if name == "relay_forward":
        for unit in ("bytes", "datagrams"):
            _check_subset(result, f"empty_keepalive_rx_{unit}", f"authenticated_rx_{unit}")
    if name == "retransmit" and "kcp_retransmitted_segments" in result:
        subtotals = sum(result.get(field, 0) for field in ("kcp_fast_retransmitted_segments",
                                                          "kcp_timeout_retransmitted_segments"))
        _require(subtotals <= result["kcp_retransmitted_segments"])
    return result


def validate_record_stream(row, stream):
    """Check a window against its immutable, previously registered stream and epoch."""
    result = _validate_row(row)
    for field in ("stream_id", "counter_epoch"):
        _require(result[field] == stream[field])
    plane = stream["plane"]
    _, _, groups = _plane_definition(stream["source"], plane)
    _require(result.keys() & _GROUPS <= groups)
    for group in groups:
        _require(group in result)
        if result[group] is not None:
            result[group] = _metric(group, result[group], result["duration_ms"], plane)
    simulation = result.get("simulation") or {}
    _require(simulation.get("simulation_no_progress_ms", 0) <= result["coverage"]["observed_ms"])
    return result
