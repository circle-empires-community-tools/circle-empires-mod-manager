"""Diagnostic events are projected to an allowlist before they leave the machine."""
from collections import deque
import json
import re
import threading
import time
import unicodedata

EVENTS = frozenset({
    "launch", "launch_failed", "game_crash", "load_failed", "mod_mismatch",
    "handshake_timeout", "online_hook_failed", "p2p_failed", "relay_failed",
    "host_failed", "join_failed", "disconnect", "desync", "ready", "manual",
    "room_list_failed", "http_timeout", "server_unavailable"
})
ERRORS = EVENTS - {"launch", "ready", "manual"}
HEX = re.compile(r"[a-f0-9]{32}\Z")
SEMVER = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}\Z")
MOD_ID = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
MAX_MANUAL_MODS = 256
MAX_MANUAL_LOGS = 200
MAX_LOG_BYTES = 64 * 1024
MAX_NETWORK_RECORDS = 8
PATH_STAGES = frozenset({
    "session_inspection", "session_resolution", "session_target", "short_path",
    "alias_root", "current_user", "acl_descriptor", "alias_parent_create",
    "alias_acl", "alias_junction", "alias_verification", "alias_cleanup",
})
NETWORK_STAGES = frozenset({"prepare", "signaling", "gather", "answer", "ice", "channel", "retry", "ready"})
NETWORK_RESULTS = frozenset({"pending", "ok", "cancelled", "signaling_error", "http_error",
                             "invalid_response", "timeout", "ice_failed", "channel_failed"})
NETWORK_REASONS = frozenset({"server_disconnect", "payload_truncated", "request_timeout", "tls_error",
                             "http_4xx", "http_5xx", "invalid_response", "ice_check_failed",
                             "channel_timeout", "cancelled", "unknown"})
CHANNEL_STATES = frozenset({"connecting", "open", "closing", "closed", "failed"})
CANDIDATE_COUNTS = ("host", "srflx", "prflx", "relay", "ipv4", "ipv6")
SYMBOL = re.compile(r"[A-Za-z_<][A-Za-z0-9_.+<>`]{0,159}\Z")
LONG_HEX = re.compile(r"(?i)[a-f0-9]{32,}")
PRIVATE_TEXT = (
    re.compile(r"(?i)\b(?:authorization|proxy-authorization|cookie|set-cookie|x-ce2-shop-admin|"
               r"x-ce2-publisher)\s*[:=][^\n]*"),
    re.compile(r"(?i)(?:(?<![\w-])(?:[a-z0-9]+[_-])*"
               r"(?:token|password|passwd|secret|(?:api|access|private)[_ -]?key|credential)(?![\w-])"
               r"|令牌|密码|密钥|凭据)[ \t]*[:=：][ \t]*"
               r"""(?:"(?:\\[^\n]|[^"\\\n])*"|'(?:\\[^\n]|[^'\\\n])*'|["'][^\n]*|[^\s，；]*)"""),
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9_.+/=-]+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s<>]+"),
    re.compile(r"(?i)\b[\w.+%-]+@[\w.-]+\.[a-z]{2,}\b"),
    re.compile(r"(?i)(?<![\w.-])(?:(?:[a-z0-9-]+\.)+[a-z0-9-]+|localhost|"
               r"\[[a-f0-9:%._-]+\]):[0-9]{1,5}(?![\w.-])"),
    re.compile(r"(?i)(?<![\w-])(?:[a-z0-9]+[_-])*(?:server|host|hostname|endpoint|address|addr)"
               r"[ \t]*[:=：][ \t]*[a-z0-9-]+:[0-9]{1,5}(?![\w.-])"),
    re.compile(r"(?i)(?:\b[a-z]:[\\/]|\\\\|(?<![\w:])/[^\s/]+/)[^\n]*"),
    re.compile(r"(?i)(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![\w.])"),
    re.compile(r"(?i)(?<![\w:])(?:[a-f0-9]{0,4}:){2,}[a-f0-9]{0,4}(?:%[\w-]+)?(?![\w:])"),
    LONG_HEX,
)
BUILT_INS = {"cn.ziqi.ce2.experience", "cn.ziqi.ce2.online"}
TRANSPORTS = {"none", "lan", "p2p", "relay"}


def project(report):
    """Both client and server use the same closed report shape."""
    if not isinstance(report, dict) or not isinstance(report.get("session"), str) or not HEX.fullmatch(report["session"]):
        raise ValueError("无效诊断会话")
    manual = type(report.get("schema")) is int and report["schema"] == 2
    result = {"schema": 2 if manual else 1, "session": report["session"], "events": [], "mods": []}
    for field in ("manager", "game"):
        value = report.get(field, "")
        if isinstance(value, str) and SEMVER.fullmatch(value):
            result[field] = value
    mods = report.get("mods", [])
    events = report.get("events", [])
    if not isinstance(mods, list) or not isinstance(events, list):
        raise ValueError("诊断列表格式无效")
    for mod in mods[:2]:
        if (isinstance(mod, dict) and isinstance(mod.get("id"), str) and mod["id"] in BUILT_INS
                and isinstance(mod.get("version"), str) and SEMVER.fullmatch(mod["version"])):
            result["mods"].append({"id": mod["id"], "version": mod["version"]})
    limit = 96 if manual else 48
    for event in events[-limit:]:
        if not isinstance(event, dict) or not isinstance(event.get("code"), str) or event["code"] not in EVENTS:
            continue
        transport = event.get("transport")
        item = {"code": event["code"], "transport": transport if
                isinstance(transport, str) and transport in TRANSPORTS else "none"}
        if type(event.get("elapsed")) is int and 0 <= event["elapsed"] <= 604800:
            item["elapsed"] = event["elapsed"]
        exception = event.get("exception")
        if isinstance(exception, str) and exception in {
                "TimeoutError", "ConnectionError", "IOException", "HarmonyException",
                "ValueError", "RuntimeError", "OSError", "MissingMethodException"}:
            item["exception"] = exception
        item.update(path_failure_fields(event))
        result["events"].append(item)
    if manual:
        project_mod_state(report, result)
        description = report.get("description", "")
        if not isinstance(description, str):
            raise ValueError("手动诊断的问题描述格式无效")
        description = redact_description(description)
        if description:
            result["description"] = description
        project_logs(report, result)
        summary = project_network_summary(report.get("network_summary"))
        if summary:
            result["network_summary"] = summary
    return result


def project_network_summary(records):
    if not isinstance(records, list):
        return []

    def option(value, allowed):
        return value if isinstance(value, str) and value in allowed else "unknown"

    def bounded_int(value, minimum, maximum):
        return value if type(value) is int and minimum <= value <= maximum else "unknown"

    summary = []
    for record in records[-MAX_NETWORK_RECORDS:]:
        if not isinstance(record, dict):
            continue
        counts = record.get("candidate_counts")
        if not isinstance(counts, dict):
            counts = {}
        row = {
            "stage": option(record.get("stage"), NETWORK_STAGES),
            "result": option(record.get("result"), NETWORK_RESULTS),
            "attempt": bounded_int(record.get("attempt"), 1, 2),
            "elapsed_ms": bounded_int(record.get("elapsed_ms"), 0, 85_000),
            "candidate_counts": {key: bounded_int(counts.get(key), 0, 128) for key in CANDIDATE_COUNTS},
            "channel_state": option(record.get("channel_state"), CHANNEL_STATES),
            "http_status": bounded_int(record.get("http_status"), 100, 599),
        }
        if "reason" in record:
            row["reason"] = option(record["reason"], NETWORK_REASONS)
        summary.append(row)
    return summary


def project_mod_state(report, result):
    mods = report.get("mod_state", [])
    if not isinstance(mods, list):
        raise ValueError("手动诊断的 Mod 状态格式无效")
    result["mod_state"] = []
    if len(mods) > MAX_MANUAL_MODS or report.get("mod_state_truncated") is True:
        result["mod_state_truncated"] = True
    seen = set()
    for mod in mods[:MAX_MANUAL_MODS]:
        if not isinstance(mod, dict):
            continue
        ident, version = mod.get("id"), mod.get("version")
        selected, enabled, loaded = mod.get("selected"), mod.get("enabled"), mod.get("loaded")
        if (not isinstance(ident, str) or not MOD_ID.fullmatch(ident) or ident.endswith(".") or
                not isinstance(version, str) or not SEMVER.fullmatch(version) or
                type(selected) is not bool or type(enabled) is not bool or (enabled and not selected) or
                loaded not in ("loaded", "not_loaded", "unknown")):
            continue
        key = ident.casefold(), version
        if key not in seen:
            seen.add(key)
            result["mod_state"].append({"id": ident, "version": version, "selected": selected,
                                        "enabled": enabled, "loaded": loaded})


def redact_description(value):
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(char for char in value
                    if char in "\n\t" or not unicodedata.category(char).startswith("C"))
    for pattern in PRIVATE_TEXT:
        value = pattern.sub("[已隐去]", value)
    return value.strip()[:2000]


def safe_symbol(value):
    return isinstance(value, str) and SYMBOL.fullmatch(value) and not LONG_HEX.search(value)



def _exception_attribute(error, name):
    try:
        return getattr(error, name, None)
    except Exception:
        return None


def path_failure_fields(value):
    """Extract only an approved path stage and its numeric Windows error code."""
    if isinstance(value, dict):
        stage = value.get("stage_code")
        if type(stage) is not str or stage not in PATH_STAGES:
            return {}
        result = {"stage_code": stage}
        code = value.get("winerror")
        if type(code) is int and 0 <= code <= 65535:
            result["winerror"] = code
        return result

    result = {}
    seen = set()
    for _ in range(16):
        if not isinstance(value, BaseException) or id(value) in seen:
            break
        seen.add(id(value))
        stage = _exception_attribute(value, "stage_code")
        if not result and type(stage) is str and stage in PATH_STAGES:
            result["stage_code"] = stage
        code = _exception_attribute(value, "winerror") if result else None
        if type(code) is int and 0 <= code <= 65535:
            result["winerror"] = code
            break
        cause = _exception_attribute(value, "__cause__")
        value = cause if isinstance(cause, BaseException) else _exception_attribute(value, "__context__")
    return result

def project_logs(report, result):
    logs = report.get("logs", [])
    if not isinstance(logs, list):
        raise ValueError("手动诊断的日志格式无效")
    kept = []
    size = 2  # JSON array brackets
    truncated = len(logs) > MAX_MANUAL_LOGS or report.get("logs_truncated") is True
    for raw in reversed(logs[-MAX_MANUAL_LOGS:]):
        if not isinstance(raw, dict) or raw.get("level") not in ("debug", "info", "warning", "error"):
            continue
        row = {"level": raw["level"]}
        source, code, elapsed = raw.get("source"), raw.get("code"), raw.get("elapsed")
        if source in ("manager", "game", "loader", "online"):
            row["source"] = source
        if isinstance(code, str) and code in EVENTS:
            row["code"] = code
        if type(elapsed) is int and 0 <= elapsed <= 604800:
            row["elapsed"] = elapsed
        if safe_symbol(raw.get("exception")):
            row["exception"] = raw["exception"]
        stack = raw.get("stack")
        if isinstance(stack, list):
            methods = [name for name in stack[:16] if safe_symbol(name)]
            if methods:
                row["stack"] = methods
        row_size = len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        size += row_size + bool(kept)
        if size > MAX_LOG_BYTES:
            truncated = True
            break
        kept.append(row)
    result["logs"] = list(reversed(kept))
    if truncated:
        result["logs_truncated"] = True


class Journal:
    def __init__(self, session, manager, game, mods=(), *, automatic=False):
        self.started = time.monotonic()
        self.metadata = {"session": session, "manager": manager, "game": game, "mods": list(mods)}
        self.events = deque(maxlen=48)
        self.automatic = automatic
        self.automatic_generation = 0
        self.sent = set()
        self.pending = set()
        self.attempts = 0
        self.lock = threading.Lock()

    def set_automatic(self, enabled):
        """Stop queued automatic submissions. An admitted request may finish."""
        if type(enabled) is not bool:
            raise ValueError("Automatic diagnostics setting must be a boolean")
        with self.lock:
            if self.automatic != enabled:
                self.automatic_generation += 1
                self.automatic = enabled
            if not enabled:
                self.pending.clear()

    def record(self, code, transport="none", exception=None, *, stage_code=None, winerror=None):
        if code not in EVENTS:
            return
        with self.lock:
            event = {"code": code, "transport": transport, "exception": exception,
                     "elapsed": int(time.monotonic() - self.started)}
            event.update(path_failure_fields({"stage_code": stage_code, "winerror": winerror}))
            self.events.append(event)
            key = (code, transport)
            if self.automatic and code in ERRORS and key not in self.sent:
                self.pending.add(key)

    def payload(self):
        with self.lock:
            return project({**self.metadata, "events": list(self.events)})

    def submit(self, service, *, manual=False):
        with self.lock:
            if not manual and (not self.automatic or not self.pending or self.attempts >= 8):
                return None
            covered = set(self.pending)
            generation = self.automatic_generation
            if not manual:
                self.attempts += 1
        if manual:
            self.record("manual")
        last = None
        for attempt in range(1 if manual else 2):
            with self.lock:
                if not manual and (not self.automatic or generation != self.automatic_generation):
                    return None
                payload = project({**self.metadata, "events": list(self.events)})
            try:
                reply = service.json("/ce2/v1/diagnostics", data=payload)
                if (not isinstance(reply, dict) or not isinstance(reply.get("report"), str)
                        or not HEX.fullmatch(reply["report"])):
                    raise ValueError("诊断接收回执无效")
                with self.lock:
                    if manual or generation == self.automatic_generation:
                        self.sent.update(covered)
                        self.pending.difference_update(covered)
                return reply["report"]
            except (OSError, RuntimeError, ValueError) as exc:
                last = exc
                if not manual and attempt == 0:
                    time.sleep(2)
        if manual:
            raise last
        with self.lock:
            if generation == self.automatic_generation:
                self.pending.difference_update(covered)
        return None
