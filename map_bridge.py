"""Per-run, loopback-only CE2 map service. No official credentials cross this boundary."""
from dataclasses import dataclass, replace
from contextlib import contextmanager
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import socket
import threading
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request

from account_client import AccountError
from core import put_json
from map_requirements import MAP_MOD
from map_native_report import NATIVE_ERROR, project_native_check, project_native_error


LOCAL_PREFIX = "/maps/v1"
REMOTE_PREFIX = "/ce2/v1/games/ce2/maps"
RANDOM_NAMESPACE = "/random-templates"
RANDOM_KIND = "random_template"
RANDOM_FORMAT = "ce2.random.template.1"
BINDING_HEADER = "X-CE2-Map-Binding-Generation"
BINDING_GENERATION = re.compile(r"[0-9a-f]{32}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
MAP_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}\Z")
VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\Z")
UTC_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z")
MAP_ERRORS = frozenset({
    "account_required", "session_required", "invalid_session", "password_change_required",
    "map_author_required", "permission_denied", "rate_limited", "request_too_large",
    "invalid_fields", "invalid_json", "invalid_kind", "invalid_listed", "invalid_map_data",
    "invalid_map_format", "invalid_map_id", "invalid_map_query", "invalid_map_sha256",
    "invalid_metadata_patch", "invalid_page", "invalid_report_reason", "invalid_requirements",
    "invalid_revision", "invalid_sha256", "invalid_size", "invalid_subscription",
    "invalid_subscription_reference", "invalid_version", "invalid_format_version", "invalid_game_build",
    "invalid_name", "invalid_description", "fixed_version_required", "game_id_mismatch",
    "map_budget_unconfigured", "map_data_changed", "map_format_unavailable", "map_not_found",
    "map_not_owned", "map_owner_required", "map_schema_mismatch", "map_sha256_mismatch",
    "map_storage_full", "map_version_mismatch", "maps_not_enabled", "report_capacity",
    "revision_conflict", "sha_conflict", "subscription_capacity", "unknown_game_id", "upload_busy",
    "version_conflict", "version_not_increasing",
})
JSON_LIMIT = 4 * 1024 * 1024  # Backend pages contain up to 100 bounded map records.
BODY_LIMIT = 8192
CHUNK = 64 * 1024
TRANSFER_LIMIT = 2**31 - 1  # Transport bound, not a service storage or upload quota.
TRANSFER_SECONDS = 900
# Current fixed-map format and its base64-embedded random-template envelope.
# These bounds apply only to discarded bytes after an early upload rejection.
FIXED_UPLOAD_DRAIN_LIMIT = 4 * 1024 * 1024
RANDOM_UPLOAD_DRAIN_LIMIT = 8192 + 4 * ((FIXED_UPLOAD_DRAIN_LIMIT + 2) // 3)
UPLOAD_DRAIN_SECONDS = 2
PRIVATE_FIELDS = {"account", "account_id", "owner_account_id", "actor_account_id", "actor_name",
                  "reporter_account_id", "session_token", "authorization", "bearer", "token",
                  "password", "device", "device_proof", "device_key", "private_key", "expires_at", "native_check"}
RECORD_FIELDS = {"game_id", "map_id", "version", "format_version", "kind", "game_build", "requirements",
                 "sha256", "size", "published_at", "author", "name", "description", "listed",
                 "metadata_revision", "created_at", "updated_at", "latest_version", "revision",
                 "subscribed", "auto_update", "reason", "created"}


class MapError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def _map_id(value):
    return isinstance(value, str) and bool(MAP_ID.fullmatch(value)) and ".." not in value and not value.endswith(".")


def _matches(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() or value.keys() - set(required) - set(optional):
        raise MapError(400, "invalid_map_request")


def _pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


def _json(raw):
    def reject_constant(_):
        raise ValueError("invalid JSON number")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                      parse_constant=reject_constant)


def _text(value, limit, *, empty=False, multiline=False):
    return (isinstance(value, str) and (empty or bool(value.strip()))
            and len(value.encode("utf-8")) <= limit
            and all(ord(c) >= 32 and ord(c) != 127 or multiline and c in "\n\r\t" for c in value))


def _revision(value):
    return type(value) is int and 0 <= value < 2**63 - 1


def _timestamp(value):
    # MapService emits UTC ISO 8601 (microseconds and Z). Keep the exact
    # representation, including the previously accepted bounded numeric form.
    if type(value) in (int, float):
        return 0 <= value < 2**53
    if not _matches(UTC_TIMESTAMP, value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class Route:
    suffix: str
    kind: str = "json"
    access: str = "public"
    query: tuple = ()
    body: str = ""
    random_template: bool = False

    @property
    def remote_suffix(self):
        return RANDOM_NAMESPACE + self.suffix if self.random_template else self.suffix


def route_for(method, target):
    """Resolve only the exact map methods, paths and allowed query keys."""
    if (len(target) > 4096 or not target.startswith(LOCAL_PREFIX) or "#" in target
            or any(ord(char) < 33 or ord(char) > 126 for char in target)):
        raise MapError(404, "map_route_not_found")
    parsed = urlsplit(target)
    path = parsed.path
    if parsed.scheme or parsed.netloc or "%" in path or "\\" in path:
        raise MapError(404, "map_route_not_found")
    if path != LOCAL_PREFIX and not path.startswith(LOCAL_PREFIX + "/"):
        raise MapError(404, "map_route_not_found")
    suffix = path[len(LOCAL_PREFIX):]
    random_template = suffix == RANDOM_NAMESPACE or suffix.startswith(RANDOM_NAMESPACE + "/")
    if random_template:
        suffix = suffix[len(RANDOM_NAMESPACE):]
    parts = suffix.split("/")[1:]
    if suffix == "" and method == "GET":
        result = Route(suffix, query=("q", "offset", "limit"))
    elif suffix == "/status" and method == "GET":
        result = Route(suffix, kind="random_status" if random_template else "status")
    elif suffix == "/account/open" and method == "POST" and not random_template:
        result = Route(suffix, kind="open", body="open")
    elif suffix == "/subscriptions" and method in ("GET", "POST"):
        result = Route(suffix, access="account", body="subscription" if method == "POST" else "")
    elif suffix == "/upload" and method == "POST":
        result = Route(suffix, access="author", body="upload")
    elif len(parts) == 2 and parts[0] == "version" and method == "GET" and _matches(SHA, parts[1]):
        result = Route(suffix)
    else:
        author = bool(parts and parts[0] == "author")
        if author:
            parts = parts[1:]
        access = "author" if author else "public"
        if len(parts) == 2 and parts[0] == "package" and _matches(SHA, parts[1]) and method in ("GET", "HEAD"):
            result = Route(suffix, kind="package", access=access)
        elif len(parts) in (2, 3) and parts[0] == "works" and _map_id(parts[1]):
            if len(parts) == 2 and method == "GET":
                result = Route(suffix, access=access)
            elif len(parts) == 2 and method == "PATCH" and author:
                result = Route(suffix, access="author", body="metadata")
            elif len(parts) == 3 and parts[2] == "versions" and method == "GET":
                result = Route(suffix, access=access, query=("offset", "limit"))
            elif len(parts) == 3 and parts[2] == "report" and method == "POST" and not author:
                result = Route(suffix, access="account", body="report")
            else:
                raise MapError(404, "map_route_not_found")
        else:
            raise MapError(404, "map_route_not_found")
    try:
        query = _pairs(parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True,
                                 encoding="utf-8", errors="strict", max_num_fields=3))
        if query.keys() - set(result.query):
            raise ValueError("unknown query")
        for key, value in query.items():
            if key == "q":
                if not _text(value, 300, empty=True):
                    raise ValueError("invalid search")
            elif not re.fullmatch(r"[0-9]{1,19}", value) or not (
                1 <= int(value) <= 100 if key == "limit" else 0 <= int(value) < 2**63
            ):
                raise ValueError("invalid page")
    except (ValueError, UnicodeError):
        raise MapError(400, "invalid_map_query") from None
    return replace(result, random_template=random_template), urlencode(query)


def validate_body(kind, raw):
    try:
        value = _json(raw)
        if kind == "open":
            _fields(value, ())
        elif kind == "subscription":
            _fields(value, ("map_id", "expected_revision", "subscribed"), ("auto_update", "version", "sha256"))
            if (not _map_id(value["map_id"]) or not _revision(value["expected_revision"])
                    or type(value["subscribed"]) is not bool
                    or ("auto_update" in value and type(value["auto_update"]) is not bool)
                    or (value.get("version") is not None and not _matches(VERSION, value["version"]))
                    or (value.get("sha256") is not None and not _matches(SHA, value["sha256"]))
                    or (value.get("version") is None) != (value.get("sha256") is None)):
                raise ValueError("invalid subscription")
        elif kind == "report":
            _fields(value, ("reason",))
            if value["reason"] not in ("technical", "abuse", "other"):
                raise ValueError("invalid report")
        elif kind == "metadata":
            _fields(value, ("expected_revision",), ("name", "description", "listed"))
            if (not _revision(value["expected_revision"])
                    or ("name" in value and not _text(value["name"], 300))
                    or ("description" in value and not _text(value["description"], 4096, empty=True, multiline=True))
                    or ("listed" in value and type(value["listed"]) is not bool)):
                raise ValueError("invalid metadata")
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise MapError(400, "invalid_map_request") from None


def _strip_private(value):
    if isinstance(value, dict):
        return {key: _strip_private(item) for key, item in value.items() if key.lower() not in PRIVATE_FIELDS}
    if isinstance(value, list):
        return [_strip_private(item) for item in value]
    return value


def _project(value, *, random_template=False):
    if not isinstance(value, dict):
        raise MapError(502, "map_response_invalid")
    result = {}
    booleans = {"listed", "subscribed", "auto_update", "created"}
    integers = {"size", "metadata_revision", "revision"}
    times = {"published_at", "created_at", "updated_at"}
    for key in RECORD_FIELDS.intersection(value):
        item = value[key]
        if key == "requirements":
            valid = isinstance(item, list)
        elif key in booleans:
            valid = type(item) is bool
        elif key in integers:
            valid = type(item) is int and 0 <= item < 2**63
        elif key in times:
            valid = _timestamp(item)
        elif key in ("sha256", "version") and item is None:
            valid = True  # Auto-update subscriptions need not store an exact revision.
        else:
            valid = isinstance(item, str)
        if not valid:
            raise MapError(502, "map_response_invalid")
        result[key] = _strip_private(item)
    for key in ("maps", "versions", "subscriptions"):
        if key in value:
            if not isinstance(value[key], list):
                raise MapError(502, "map_response_invalid")
            result[key] = [_project(item, random_template=random_template) for item in value[key]]
    for key in ("total", "offset", "limit"):
        if key in value:
            if type(value[key]) is not int or not 0 <= value[key] < 2**63:
                raise MapError(502, "map_response_invalid")
            result[key] = value[key]
    if "game_id" in result and result["game_id"] != "ce2":
        raise MapError(502, "map_response_invalid")
    if random_template:
        if ("kind" in result or "format_version" in result) and (
            result.get("kind") != RANDOM_KIND or result.get("format_version") != RANDOM_FORMAT
        ):
            raise MapError(502, "map_response_invalid")
    elif result.get("kind") == RANDOM_KIND or result.get("format_version") == RANDOM_FORMAT:
        raise MapError(502, "map_response_invalid")
    return result


def _check_random_result(route, value, *, conflict=False, requested=None):
    """Require random-template identity and the declared CE2 response shape."""
    suffix = route.suffix
    parts = suffix.split("/")[1:]
    expected_id = parts[parts.index("works") + 1] if "works" in parts else None
    if route.body == "subscription" and requested is not None:
        expected_id = requested["map_id"]

    def identity(row):
        if (row.get("game_id") != "ce2" or not _map_id(row.get("map_id"))
                or (expected_id is not None and row["map_id"] != expected_id)):
            raise MapError(502, "map_response_invalid")

    def record(row):
        identity(row)
        if (row.get("kind") != RANDOM_KIND or row.get("format_version") != RANDOM_FORMAT
                or not _matches(VERSION, row.get("version")) or not _matches(VERSION, row.get("latest_version"))
                or not _matches(SHA, row.get("sha256")) or type(row.get("size")) is not int
                or not 0 < row["size"] <= TRANSFER_LIMIT or not isinstance(row.get("requirements"), list)
                or (suffix.startswith("/version/") and row["sha256"] != parts[-1])):
            raise MapError(502, "map_response_invalid")

    def subscription(row):
        identity(row)
        version, digest = row.get("version"), row.get("sha256")
        if (type(row.get("subscribed")) is not bool or type(row.get("auto_update")) is not bool
                or not _revision(row.get("revision")) or (version is None) != (digest is None)
                or (version is not None and not (_matches(VERSION, version) and _matches(SHA, digest)))):
            raise MapError(502, "map_response_invalid")

    if suffix == "/subscriptions":
        if route.body == "subscription" or conflict:
            subscription(value)
        else:
            rows = value.get("subscriptions")
            if not isinstance(rows, list):
                raise MapError(502, "map_response_invalid")
            for row in rows:
                subscription(row)
    elif route.body == "report":
        identity(value)
        if type(value.get("created")) is not bool or value.get("reason") not in ("technical", "abuse", "other"):
            raise MapError(502, "map_response_invalid")
    elif suffix == "" or suffix.endswith("/versions"):
        field = "maps" if suffix == "" else "versions"
        rows = value.get(field)
        if (not isinstance(rows, list) or not all(type(value.get(key)) is int for key in ("total", "offset", "limit"))
                or not 1 <= value["limit"] <= 100 or len(rows) > value["limit"] or value["total"] < len(rows)):
            raise MapError(502, "map_response_invalid")
        for row in rows:
            record(row)
    else:
        record(value)


@dataclass(frozen=True)
class Binding:
    account_id: str
    headers: dict
    generation: str


class Transfer:
    def __init__(self, connection, binding):
        self.connection, self.binding = connection, binding
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.response = None
        self.deadline = time.monotonic() + TRANSFER_SECONDS
        self.timer = threading.Timer(TRANSFER_SECONDS, self.interrupt)
        self.timer.daemon = True

    @staticmethod
    def _shutdown(connection):
        if connection is not None:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def attach(self, response):
        with self.lock:
            if self.cancelled.is_set():
                raise MapError(401, "invalid_session")
            self.response = response

    def interrupt(self):
        with self.lock:
            self.cancelled.set()
            self._shutdown(self.connection)
            # urllib's HTTPResponse owns a buffered stream on the HTTPS socket.
            # Interrupt an active blocked read without waiting for its buffer lock.
            stream = getattr(self.response, "fp", None)
            upstream = getattr(getattr(stream, "raw", None), "_sock", None)
            if isinstance(upstream, socket.socket):
                self._shutdown(upstream)
                # A socket makefile keeps an IO reference after close(). Detach
                # and dispose this request-owned handle to wake a blocked TLS
                # read on Windows even when that reference is still alive.
                try:
                    handle = upstream.detach()
                    if handle != -1:
                        socket.close(handle)
                except OSError:
                    pass

    def finish(self):
        self.timer.cancel()
        with self.lock:
            self.response = None


class _FixedBody:
    """urllib reads fixed-size blocks; check the same authorization for each block."""
    def __init__(self, stream, length, check):
        self.stream, self.remaining, self.check = stream, length, check

    def read(self, size=CHUNK):
        self.check()
        if not self.remaining:
            return b""
        amount = min(CHUNK, self.remaining, size if size > 0 else CHUNK)
        block = self.stream.read(amount)
        if len(block) != amount:
            raise MapError(400, "map_body_incomplete")
        self.remaining -= amount
        self.check()
        return block


class _LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, bridge):
        self.bridge = bridge
        self.slots = threading.BoundedSemaphore(8)
        self.sockets = set()
        self.socket_lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(20)
        with self.socket_lock:
            self.sockets.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release(request)
            raise

    def _release(self, request):
        with self.socket_lock:
            self.sockets.discard(request)
        self.slots.release()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release(request)

    def interrupt_connections(self):
        with self.socket_lock:
            for connection in tuple(self.sockets):
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def handle_error(self, request, client_address):
        # Request lines and headers can contain the per-run token. Do not log them.
        pass


class MapBridge:
    def __init__(self, service, accounts, directory, open_account):
        if service.game_id != "ce2":
            raise ValueError("Map bridge requires CE2")
        self.service, self.accounts = service, accounts
        self.descriptor = directory / "map-bridge.json"
        self.open_account = open_account
        self.token = secrets.token_hex(32)
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._binding = None
        self._transfers = set()
        self.server = None
        self.thread = None
        self.bind()

    def start(self):
        self.server = _LocalServer(self)
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
        try:
            self.thread.start()
            put_json(self.descriptor, {"schema": 1, "game_id": "ce2", "url": "http://" + self.host,
                                       "token": self.token})
        except Exception:
            self.close()
            raise

    def close(self):
        with self._lock:
            if self._closed.is_set():
                return
            self._closed.set()
            self._binding = None
            server = self.server
            transfers = tuple(self._transfers)
        for transfer in transfers:
            transfer.interrupt()
        try:
            self.descriptor.unlink(missing_ok=True)
        finally:
            if server is not None:
                server.interrupt_connections()
                if self.thread and self.thread.is_alive():
                    server.shutdown()
                server.server_close()

    def bind(self, *, expected_headers=None, account_id=None):
        with self._lock:
            if self._closed.is_set():
                return False
            account, headers = self.accounts.authorization_for(self.service, account_id=account_id)
            if expected_headers is not None and headers != expected_headers:
                return False
            self._binding = Binding(account["account_id"], headers, secrets.token_hex(16)) if account else None
            bound = bool(self._binding)
        self.cancel_stale_transfers()
        return bound

    def cancel_stale_transfers(self):
        with self._lock:
            transfers = tuple(self._transfers)
        for transfer in transfers:
            if transfer.binding is not None:
                try:
                    self._identity(transfer.binding)
                except MapError:
                    transfer.interrupt()

    @contextmanager
    def transfer(self, connection, binding, *, write=False):
        active = Transfer(connection, binding)
        with self._lock:
            try:
                self.assert_active(binding, active.deadline)
            except MapError as error:
                if write and error.status in (401, 403):
                    raise MapError(401, "session_changed") from None
                raise
            self._transfers.add(active)
        active.timer.start()
        try:
            yield active
        finally:
            active.finish()
            with self._lock:
                self._transfers.discard(active)

    def _identity(self, binding):
        if self._closed.is_set():
            raise MapError(401, "invalid_session")
        with self._lock:
            if binding is not self._binding:
                raise MapError(401, "invalid_session")
            account, headers = self.accounts.authorization_for(self.service, account_id=binding.account_id)
            if not account or headers != binding.headers:
                current = self.accounts.current_account
                if current and current["account_id"] == binding.account_id and current.get("password_change_required"):
                    raise MapError(403, "password_change_required")
                raise MapError(401, "invalid_session")
            return account

    def _author(self, binding):
        self._identity(binding)
        try:
            status = self.accounts.map_author_status(expected_headers=binding.headers, account_id=binding.account_id)
        except AccountError as error:
            if error.code == "password_change_required":
                raise MapError(403, error.code) from None
            if error.status == 401 or error.code == "session_changed":
                raise MapError(401, "invalid_session") from None
            if error.status == 404:
                raise MapError(503, "map_author_unavailable") from None
            raise MapError(503, "map_author_unavailable") from None
        account = self._identity(binding)
        return status, account

    def status(self):
        result = {"game_id": "ce2", "signed_in": False, "map_author": False,
                  "password_set": False, "password_change_required": False,
                  "upload_expect_continue": True}
        with self._lock:
            binding = self._binding
        if not binding:
            current = self.accounts.current_account
            result["password_change_required"] = bool(current and current.get("password_change_required"))
            return result
        try:
            status, account = self._author(binding)
            result.update(password_set=status["password_set"],
                          map_author=bool(status["map_author"] and account.get("map_author")))
        except MapError as error:
            if error.status in (401, 403):
                result["password_change_required"] = error.code == "password_change_required"
                return result
        try:
            with self._lock:
                account = self._identity(binding)
                result.update(signed_in=True, account_name=account["name"],
                              binding_generation=binding.generation)
        except MapError as error:
            result.update(map_author=False, password_set=False,
                          password_change_required=error.code == "password_change_required")
        return result

    def authorization(self, access, *, write=False, generation=None):
        if access == "public":
            return None
        with self._lock:
            binding = self._binding
            if write:
                if (not binding or not _matches(BINDING_GENERATION, generation)
                        or generation != binding.generation):
                    raise MapError(401, "session_changed")
            if not binding:
                current = self.accounts.current_account
                if current and current.get("password_change_required"):
                    raise MapError(403, "password_change_required")
                raise MapError(401, "session_required")
            try:
                self._identity(binding)
            except MapError as error:
                if write and error.status in (401, 403):
                    raise MapError(401, "session_changed") from None
                raise
            return binding

    def require_author(self, binding):
        status, account = self._author(binding)
        if not status["map_author"] or not account.get("map_author"):
            raise MapError(403, "map_author_required")

    def assert_active(self, binding, deadline):
        if self._closed.is_set():
            raise MapError(401, "invalid_session")
        if time.monotonic() > deadline:
            raise MapError(504, "map_transfer_timeout")
        if binding is not None:
            self._identity(binding)

    def random_status(self, active):
        result = {"game_id": "ce2", "kind": RANDOM_KIND, "format_version": RANDOM_FORMAT,
                  "available": False, "reason": "map_service_unavailable"}
        if not self.service.base:
            return result
        request = Request(self.service.base + REMOTE_PREFIX + RANDOM_NAMESPACE + "?limit=1",
                          headers={"Accept": "application/json", "Cache-Control": "no-store"}, method="GET")
        try:
            self.assert_active(None, active.deadline)
            with self.service.opener.open(request, timeout=15) as response:
                active.attach(response)
                value = _project(self._response_json(response), random_template=True)
                _check_random_result(Route("", random_template=True), value)
                self.assert_active(None, active.deadline)
                if response.status == 200:
                    result["available"] = True
                    result.pop("reason")
        except HTTPError as error:
            with error:
                if error.code == 404:
                    result["reason"] = "random_templates_unavailable"
        except (OSError, MapError):
            pass
        return result

    def upstream(self, handler, route, query, active, data, headers):
        if not self.service.base:
            raise MapError(503, "map_service_unavailable")
        binding = active.binding

        def check():
            if active.cancelled.is_set():
                raise MapError(401, "invalid_session")
            self.assert_active(binding, active.deadline)

        requested = _json(data) if route.body == "subscription" else None
        if route.body == "upload":
            data = _FixedBody(handler.rfile, int(headers["Content-Length"]), check)
        if binding:
            headers.update(binding.headers)
        headers["Accept"] = "application/octet-stream" if route.kind == "package" else "application/json"
        headers["Cache-Control"] = "no-store"
        url = self.service.base + REMOTE_PREFIX + route.remote_suffix
        if query:
            url += "?" + query
        request = Request(url, data=data, headers=headers, method=handler.command)
        try:
            check()
            with self.service.opener.open(request, timeout=25) as response:
                active.attach(response)
                check()
                if route.kind == "package":
                    self._package(handler, route, response, check)
                else:
                    raw = self._response_json(response)
                    value = _project(raw, random_template=route.random_template)
                    if route.random_template:
                        _check_random_result(route, value, requested=requested)
                        if route.body == "upload":
                            if response.status not in (200, 201) or (
                                "X-CE2-Map-SHA256" in headers and value["sha256"] != headers["X-CE2-Map-SHA256"]
                            ):
                                raise MapError(502, "map_response_invalid")
                    if (route.body == "upload" and response.status in (200, 201)
                            and ("native_check" in raw or route.random_template)):
                        try:
                            value["native_check"] = project_native_check(raw.get("native_check"), raw.get("requirements"),
                                                                        random_template=route.random_template)
                        except ValueError:
                            raise MapError(502, "map_response_invalid") from None
                    check()
                    self._check_projection(value, binding)
                    handler.send_json(response.status, value)
        except HTTPError as error:
            with error:
                active.attach(error)
                check()
                try:
                    value = self._response_json(error)
                except MapError:
                    value = {}
                code = value.get("error")
                native_error = route.body == "upload" and error.code == 400 and code == NATIVE_ERROR
                if not native_error and (not isinstance(code, str) or code not in MAP_ERRORS):
                    code = "invalid_session" if binding and error.code == 401 else "map_request_failed"
                if binding:
                    with self._lock:
                        self._identity(binding)
                        if error.code == 401:
                            self.accounts.reject_headers(self.service, binding.headers)
                        elif error.code == 403 and code == "password_change_required":
                            self.accounts.require_password_change_for(self.service, binding.headers)
                if not 400 <= error.code <= 599:
                    raise MapError(502, "map_response_invalid") from None
                if binding and not (error.code == 401 or error.code == 403 and code == "password_change_required"):
                    check()
                if native_error:
                    try:
                        payload = project_native_error(value, random_template=route.random_template)
                    except ValueError:
                        raise MapError(502, "map_response_invalid") from None
                else:
                    payload = {"error": code}
                if code == "revision_conflict" and "current" in value:
                    current = (_project(value["current"], random_template=route.random_template)
                               if value["current"] is not None else None)
                    if route.random_template and current is not None:
                        if route.body not in ("subscription", "metadata"):
                            raise MapError(502, "map_response_invalid")
                        _check_random_result(route, current, conflict=True, requested=requested)
                    payload["current"] = current
                self._check_projection(payload, binding)
                handler.send_json(error.code, payload)
        except OSError:
            if not handler.responded:
                check()
                raise MapError(503, "map_service_unavailable") from None
            raise

    @staticmethod
    def _check_projection(value, binding):
        if binding is not None:
            serialized = json.dumps(value, ensure_ascii=False, allow_nan=False)
            if binding.headers["Authorization"][7:] in serialized:
                raise MapError(502, "map_response_invalid")

    @staticmethod
    def _response_json(response):
        try:
            data = response.read(JSON_LIMIT + 1)
            if len(data) > JSON_LIMIT:
                raise ValueError("large response")
            value = _json(data)
            if not isinstance(value, dict):
                raise ValueError("invalid response")
            return value
        except (ValueError, UnicodeError, RecursionError):
            raise MapError(502, "map_response_invalid") from None

    @staticmethod
    def _package(handler, route, response, check):
        length = response.headers.get("Content-Length", "")
        if (response.status != 200 or not re.fullmatch(r"[1-9][0-9]{0,9}", length)
                or int(length) > TRANSFER_LIMIT or response.headers.get("Content-Encoding", "identity") != "identity"
                or response.headers.get_content_type() != "application/octet-stream"):
            raise MapError(502, "map_response_invalid")
        remaining = int(length)
        handler.send_headers(200, "application/octet-stream", remaining)
        if handler.command == "HEAD":
            return
        digest = hashlib.sha256()
        while remaining:
            check()
            block = response.read(min(CHUNK, remaining))
            if not block:
                raise MapError(502, "map_body_incomplete")
            digest.update(block)
            remaining -= len(block)
            check()
            # Do not complete an invalid download even if the game neglects its own SHA check.
            if not remaining and digest.hexdigest() != route.suffix.rsplit("/", 1)[-1]:
                raise MapError(502, "map_sha256_mismatch")
            handler.wfile.write(block)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CE2Maps"
    sys_version = ""

    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.responded = False
        self._expect_upload = False

    def send_error(self, code, message=None, explain=None):
        if not self.responded:
            self.send_json(405 if code == 501 else code, {"error": "map_request_invalid"})

    def send_headers(self, code, content_type, size):
        self.responded = True
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

    def send_json(self, code, value):
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self.send_headers(code, "application/json", len(raw))
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _reject(self, code, error, drain_length):
        if self.responded:
            return
        self.send_json(code, {"error": error})
        if not drain_length:
            return
        # A client may start sending an Expect upload while waiting for 100.
        # Finish the error response first, then consume only bounded late bytes
        # so closing a socket with unread data does not reset that response.
        deadline = time.monotonic() + UPLOAD_DRAIN_SECONDS
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            while drain_length:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    break
                self.connection.settimeout(timeout)
                block = self.rfile.read1(min(CHUNK, drain_length))
                if not block:
                    break
                drain_length -= len(block)
        except (OSError, ValueError):
            pass

    def handle_expect_100(self):
        # Only the two upload routes may defer the body. The normal dispatch
        # must authorize the request before sending the interim response.
        expect = self.headers.get_all("Expect", [])
        if (self.request_version == "HTTP/1.1" and self.command == "POST"
                and self.path in (LOCAL_PREFIX + "/upload", LOCAL_PREFIX + RANDOM_NAMESPACE + "/upload")
                and len(expect) == 1 and expect[0].lower() == "100-continue"):
            self._expect_upload = True
            return True
        self.send_json(417, {"error": "map_request_invalid"})
        return False

    def _single(self, name, default=None):
        values = self.headers.get_all(name, [])
        if len(values) > 1:
            raise MapError(400, "map_request_invalid")
        return values[0] if values else default

    def _dispatch(self):
        bridge = self.server.bridge
        self.close_connection = True
        drain_length = 0
        try:
            if self.headers.get_all("Expect") and not self._expect_upload:
                raise MapError(417, "map_request_invalid")
            if bridge._closed.is_set() or self._single("Host") != bridge.host or self.headers.get_all("Origin") or self.headers.get_all("Cookie"):
                raise MapError(403, "map_token_invalid")
            token = self.headers.get_all("Authorization", [])
            if len(token) != 1 or not secrets.compare_digest(token[0].encode("utf-8"), ("Bearer " + bridge.token).encode("ascii")):
                raise MapError(403, "map_token_invalid")
            if (self.headers.get_all("Transfer-Encoding") or self._single("Content-Encoding", "identity").lower() != "identity"
                    or self.headers.get_all("Proxy-Authorization") or self.headers.get_all("Range")):
                raise MapError(400, "map_request_invalid")
            target = self.requestline.split()[1]
            if target != self.path:
                raise MapError(404, "map_route_not_found")
            route, query = route_for(self.command, target)
            content_length = self._single("Content-Length", "0")
            if not re.fullmatch(r"[0-9]{1,10}", content_length):
                raise MapError(400, "map_request_invalid")
            length = int(content_length)
            content_type = self._single("Content-Type", "").split(";", 1)[0].strip().lower()
            sha = self._single("X-CE2-Map-SHA256")
            headers, data = {}, None
            if route.body == "upload":
                if content_type not in ("application/json", "application/octet-stream"):
                    raise MapError(415, "map_request_invalid")
                if not length:
                    raise MapError(411, "map_request_invalid")
                if length > TRANSFER_LIMIT:
                    raise MapError(413, "map_request_too_large")
                if sha is not None and not _matches(SHA, sha):
                    raise MapError(400, "invalid_map_sha256")
                headers = {"Content-Type": content_type, "Content-Length": str(length), "Content-Encoding": "identity"}
                if sha is not None:
                    headers["X-CE2-Map-SHA256"] = sha
                drain_limit = RANDOM_UPLOAD_DRAIN_LIMIT if route.random_template else FIXED_UPLOAD_DRAIN_LIMIT
                if self._expect_upload and length <= drain_limit:
                    drain_length = length
            elif sha is not None or (not route.body and length):
                raise MapError(400, "map_request_invalid")
            elif route.body:
                if content_type != "application/json":
                    raise MapError(415, "map_request_invalid")
                if not 0 < length <= BODY_LIMIT:
                    raise MapError(413 if length > BODY_LIMIT else 400, "map_request_invalid")
            write = route.body in ("upload", "metadata", "subscription", "report")
            generations = self.headers.get_all(BINDING_HEADER, [])
            generation = generations[0] if len(generations) == 1 else None
            binding = bridge.authorization(route.access, write=write, generation=generation)
            with bridge.transfer(self.connection, binding, write=write) as active:
                if route.body and route.body != "upload":
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise MapError(400, "map_body_incomplete")
                    data = validate_body(route.body, raw)
                    headers["Content-Type"] = "application/json"
                if route.kind == "status":
                    self.send_json(200, bridge.status())
                elif route.kind == "random_status":
                    self.send_json(200, bridge.random_status(active))
                elif route.kind == "open":
                    bridge.open_account()
                    self.send_json(202, {"opened": True})
                else:
                    if route.access == "author":
                        bridge.require_author(binding)
                    if self._expect_upload:
                        bridge.assert_active(binding, active.deadline)
                        drain_length = 0  # Subsequent failures use the normal in-flight transfer rules.
                        self.send_response_only(100)
                        self.end_headers()
                    bridge.upstream(self, route, query, active, data, headers)
        except MapError as error:
            self._reject(error.status, error.code, drain_length)
        except (OSError, ValueError, UnicodeError, RecursionError):
            self._reject(503, "map_service_unavailable", drain_length)

    do_GET = do_HEAD = do_POST = do_PATCH = _dispatch
