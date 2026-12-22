"""HTTPS account transport and Windows current-user session storage. ZiQi_Star."""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import math
import msvcrt
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request

from core import RESOURCE, atomic, put_json, read_json, ServerOperationError
from i18n import get_language


PREFIX = "/ce2/v1/accounts/"
DEVICE_KEY_FILE = "device-ed25519-v1.dpapi"
DEVICE_LOGIN_DOMAIN = "CE2-OWNER-DEVICE-LOGIN-V1"
ACCOUNT_LIMIT = 256 * 1024
CONFIG_LIMIT = 8 * 1024 * 1024  # Server storage is capped at 4 MiB before response serialization.
CONFIG_BODY_LIMIT = 256 * 1024
SESSION_FILE_LIMIT = 512 * 1024
HEX_TOKEN = re.compile(r"[a-f0-9]{64}\Z")
ACCOUNT_ID = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")
AUTHOR = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
PASSWORD_CHANGE_OPERATIONS = frozenset({"me", "password", "logout"})


def _text(zh, en):
    return en if get_language() == "en" else zh


class AccountError(ServerOperationError):
    def __init__(self, status, code, details=None):
        messages = {
            "invalid_session": ("会话已失效，请重新登录。", "Your session has expired. Sign in again."),
            "password_required": ("此账号需要密码。", "This account requires a password."),
            "password_already_set": ("此账号已有密码，请刷新账号状态。", "This account already has a password. Refresh the account status."),
            "map_author_required": ("请先启用地图作者身份。", "Activate map author access first."),
            "map_author_unavailable": ("当前服务尚未提供地图作者功能。", "Map author access is unavailable on this service."),
            "password_change_required": ("请先更改临时密码。", "Change your temporary password first."),
            "password_reuse": ("新密码须与临时密码不同。", "Choose a password different from the temporary password."),
            "developer_not_found": ("此开发者账号已不可用，请刷新清单。", "The developer account is unavailable. Refresh the list."),
            "invalid_account_id": ("开发者账号 ID 无效。", "The developer account ID is invalid."),
            "account_conflict": ("账号状态已发生变化，请刷新后重试。", "The account changed. Refresh and try again."),
            "invalid_credentials": ("登录凭据无效。", "Invalid sign-in credentials."),
            "device_not_configured": ("此 Windows 用户的管理员设备登录尚未配置。", "Device administrator sign-in is not configured for this Windows user."),
            "device_auth_failed": ("设备验证失败。请重新登录，或联系服务端管理员确认设备登记。", "Device verification failed. Try signing in again, or ask the service administrator to verify enrollment."),
            "invalid_device_proof": ("设备验证数据无效。", "The device proof is invalid."),
            "device_password_unavailable": ("绑定设备的管理员使用免密登录。", "Device administrators sign in without a password."),
            "device_auth_required": ("请在账号区使用本机管理员免密登录。", "Use device administrator sign-in from Account."),
            "rate_limited": ("操作过于频繁，请稍后重试。", "Too many requests. Try again later."),
            "invalid_name": ("账号名称无效。", "Invalid account name."),
            "invalid_developer_name": ("开发者名必须是合法的包作者署名。", "Use a valid package author name."),
            "invalid_password": ("密码须为 8–128 个字符且不超过 512 字节。", "Use a password of 8–128 characters and at most 512 bytes."),
            "invalid_publisher_proof": ("原发布凭据未获验证。", "The original publisher credential could not be verified."),
            "name_conflict": ("账号名称已被占用。", "That account name is already taken."),
            "author_claimed": ("此署名已绑定其他账号。", "This author is already linked to another account."),
            "revision_conflict": ("云端配置已变化。", "The cloud configuration has changed."),
            "session_changed": ("当前账号已切换，请重新操作。", "The active account changed. Try again."),
            "migration_wait_required": ("请等待提示窗口计时结束。", "Wait for the migration prompt timer."),
            "session_storage_failed": ("会话已更新，但无法保存到本机。", "Your session changed, but could not be saved on this device."),
            "unavailable": ("账号服务暂不可用。", "The account service is temporarily unavailable."),
            "response_invalid": ("账号服务响应无效。", "The account service returned an invalid response."),
            "request_too_large": ("账号请求超过大小限制。", "The account request exceeds the size limit."),
        }
        fallback = (f"账号请求失败（HTTP {status}）。", f"The account request failed (HTTP {status}).")
        super().__init__(_text(*messages.get(code, fallback)), status)
        self.code = code
        self.details = details or {}


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def normalize_name(value, *, developer=False):
    if not isinstance(value, str):
        raise AccountError(400, "invalid_name")
    # Validate a developer's real author spelling before any Unicode normalization.
    if developer and not _matches(AUTHOR, value):
        raise AccountError(400, "invalid_developer_name")
    name = unicodedata.normalize("NFKC", value).strip()
    if (not 1 <= len(name) <= 64
            or any(unicodedata.category(char).startswith("C") or char in '/\\:*?"<>|' for char in name)
            or len(name.encode("utf-8")) > 192):
        raise AccountError(400, "invalid_name")
    return name


def _password(value):
    try:
        if isinstance(value, str) and 8 <= len(value) <= 128 and len(value.encode("utf-8")) <= 512:
            return value
    except UnicodeError:
        pass
    raise AccountError(400, "invalid_password")


def _origin(service):
    parsed = urlsplit(service.base)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        return ""
    return f"https://{parsed.netloc.lower()}"


def _configured_admin_origin():
    """Enable device-admin and legacy migration only for an explicitly bundled service."""
    try:
        value = read_json(RESOURCE / "service.json")["legacy_admin_origin"]
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.hostname and parsed.username is None
                and parsed.password is None and parsed.path in ("", "/")
                and not parsed.query and not parsed.fragment):
            return f"https://{parsed.netloc.lower()}"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return ""


LEGACY_ADMIN_ORIGIN = _configured_admin_origin()


def _account(value):
    if not isinstance(value, dict):
        raise AccountError(0, "response_invalid")
    ident, name, role, authors = (value.get(key) for key in ("account_id", "name", "role", "authors"))
    if (not _matches(ACCOUNT_ID, ident) or not isinstance(name, str) or not 1 <= len(name) <= 64
            or role not in ("ordinary", "developer", "admin") or not isinstance(authors, list)
            or not all(_matches(AUTHOR, author) for author in authors)):
        raise AccountError(0, "response_invalid")
    account = {"account_id": ident, "name": name, "role": role, "authors": authors.copy()}
    if "password_change_required" in value:
        required = value["password_change_required"]
        if type(required) is not bool or required and role != "developer":
            raise AccountError(0, "response_invalid")
        account["password_change_required"] = required
    if "auth_method" in value:
        if value["auth_method"] != "device" or role != "admin":
            raise AccountError(0, "response_invalid")
        account["auth_method"] = "device"
    if "map_author" in value:
        if type(value["map_author"]) is not bool:
            raise AccountError(0, "response_invalid")
        account["map_author"] = value["map_author"]
    return account


def _number(value):
    return type(value) in (float, int) and 0 <= value <= 2**53 and math.isfinite(value)


def _session(response):
    if not isinstance(response, dict):
        raise AccountError(0, "response_invalid")
    token, expires = response.get("session_token"), response.get("expires_at")
    if not _matches(HEX_TOKEN, token) or not _number(expires) or expires <= time.time():
        raise AccountError(0, "response_invalid")
    return {"account": _account(response.get("account")), "session_token": token, "expires_at": expires}


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data, *, protect):
    if os.name != "nt":
        raise OSError("Windows current-user protection is unavailable")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    func = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    func.argtypes = (ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob))
    func.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = _Blob(len(data), buffer)
    output = _Blob()
    try:
        if not func(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        ctypes.memset(buffer, 0, len(data))
        if output.pbData:
            ctypes.memset(output.pbData, 0, output.cbData)
            kernel.LocalFree(output.pbData)


def _bounded_file(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Local account state exceeds its size limit")
    return raw


def read_legacy_admin_token(service):
    """Load the previous launcher credential only from an explicit migration action."""
    if not LEGACY_ADMIN_ORIGIN or _origin(service) != LEGACY_ADMIN_ORIGIN:
        return None
    path = Path(os.environ["LOCALAPPDATA"]) / "ZiqiCE2" / "admin" / "shop-token.dpapi"
    try:
        if path.lstat().st_file_attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
            return None
        token = _dpapi(_bounded_file(path, 4096), protect=False).decode("ascii")
    except (OSError, ValueError, AttributeError):
        return None
    return token if _matches(HEX_TOKEN, token) else None


def _read_admin_device_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    try:
        profile = Path(os.environ["LOCALAPPDATA"])
        if not profile.is_absolute():
            raise ValueError("Missing Windows account profile")
        root = profile / "ZiqiCE2"
        directory = root / "admin"
        path = directory / DEVICE_KEY_FILE
        for item in (root, directory, path):
            info = item.lstat()
            if info.st_file_attributes & 0x400:
                raise ValueError("Linked credential path")
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Invalid credential file")
        seed = _dpapi(_bounded_file(path, 4096), protect=False)
        if len(seed) != 32:
            raise ValueError("Invalid device credential")
        return Ed25519PrivateKey.from_private_bytes(seed)
    except (AttributeError, KeyError, OSError, ValueError):
        raise AccountError(0, "device_not_configured") from None


class AccountClient:
    """Synchronous transport for the manager's existing background worker.

    UI readers receive snapshots without waiting for HTTP. Session changes are
    serialized, and a late response from a previous account is discarded.
    """

    def __init__(self, service, root):
        self.service = service
        self.origin = _origin(service)
        self.session_file = Path(root) / "account-session.dpapi"
        self.session_lock = Path(root) / "account-session.lock"
        self.session_operation = Path(root) / "account-session-operation"
        self.migration_file = Path(root) / "account-migration.json"
        self._state_lock = threading.RLock()
        self._changes = threading.Lock()
        self._shown_monotonic = None
        self._current = None
        self._persisted = None
        self._seen_disk = None
        if self.origin:
            try:
                encrypted = _bounded_file(self.session_file, SESSION_FILE_LIMIT)
                self._seen_disk = encrypted
                stored = json.loads(_dpapi(encrypted, protect=False))
                if isinstance(stored, dict) and stored.get("origin") == self.origin:
                    self._current = _session(stored)
                    self._persisted = encrypted
            except (OSError, ValueError, AccountError, RecursionError):
                pass

    def _disk_session(self):
        try:
            return _bounded_file(self.session_file, SESSION_FILE_LIMIT)
        except FileNotFoundError:
            return None

    def _refresh_shared(self):
        """Re-read an atomic cross-instance session change without adopting stale UI state."""
        try:
            encrypted = self._disk_session()
            if encrypted == self._seen_disk:
                return
            self._seen_disk = encrypted
            self._current = self._persisted = None
            if encrypted is not None and self.origin:
                stored = json.loads(_dpapi(encrypted, protect=False))
                if isinstance(stored, dict) and stored.get("origin") == self.origin:
                    self._current = _session(stored)
                    self._persisted = encrypted
        except (OSError, ValueError, AccountError, RecursionError):
            # Unknown or unreadable shared state is not an authorization.
            self._current = self._persisted = None
            self._seen_disk = object()

    @contextmanager
    def _shared_session_lock(self):
        """Serialize the shared generation check and atomic file write across managers."""
        self.session_lock.parent.mkdir(parents=True, exist_ok=True)
        with self.session_lock.open("a+b") as stream:
            deadline = time.monotonic() + 5
            while True:
                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise AccountError(0, "session_storage_failed") from None
                    time.sleep(0.025)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    def _reserve_operation(self, *, require_current=False):
        """The newest explicit account operation owns the next session replacement."""
        with self._shared_session_lock():
            previous = self._current
            self._refresh_shared()
            if require_current and self._current is not previous:
                raise AccountError(0, "session_changed")
            marker = secrets.token_hex(16).encode("ascii")
            atomic(self.session_operation, marker)
            return marker

    def _operation_current(self, marker):
        return _bounded_file(self.session_operation, 32) == marker

    def _active(self):
        self._refresh_shared()
        if self._current and self._current["expires_at"] > time.time():
            return self._current
        return None

    @property
    def current_account(self):
        with self._state_lock:
            active = self._active()
            return deepcopy(active["account"]) if active else None

    @property
    def account(self):
        """Identity available to cloud sync and other signed-in features."""
        account = self.current_account
        return account if account and not account.get("password_change_required") else None

    def headers(self):
        return self.headers_for(self.service)

    def headers_for(self, service):
        return self.authorization_for(service)[1]

    def authorization_for(self, service, *, role=None, account_id=None):
        """Snapshot UI identity and its bearer together for same-origin use."""
        with self._state_lock:
            active = self._active()
            if not active or not self.origin or _origin(service) != self.origin:
                return None, {}
            identity = active["account"]
            if (identity.get("password_change_required")
                    or (role is not None and identity["role"] != role)
                    or (account_id is not None and identity["account_id"] != account_id)):
                return None, {}
            return deepcopy(identity), {"Authorization": "Bearer " + active["session_token"]}

    def reject_headers(self, service, headers):
        """Invalidate the exact bearer used by a shop operation that received 401."""
        with self._state_lock:
            active = self._active()
            if (active and self.origin and _origin(service) == self.origin
                    and headers.get("Authorization") == "Bearer " + active["session_token"]):
                self._invalidate(active)

    def require_password_change_for(self, service, headers):
        """Restrict the exact current session implicated by a business response."""
        with self._state_lock:
            active = self._active()
            if (active and self.origin and _origin(service) == self.origin
                    and headers.get("Authorization") == "Bearer " + active["session_token"]):
                self._require_password_change(active)

    def _remove_persisted_locked(self):
        if self._persisted is not None:
            try:
                # Keep a newer session written by another manager instance.
                if self._disk_session() == self._persisted:
                    self.session_file.unlink(missing_ok=True)
                    self._seen_disk = None
            except (OSError, ValueError):
                pass
            self._persisted = None

    def _invalidate(self, session):
        with self._state_lock:
            if self._current is session:
                self._current = None
                try:
                    with self._shared_session_lock():
                        self._remove_persisted_locked()
                except (OSError, AccountError):
                    self._persisted = None

    def forget(self):
        """Forget a local session without replaying any pending operation."""
        with self._changes, self._state_lock:
            self._reserve_operation(require_current=True)
            self._invalidate(self._current)

    def _write_session_locked(self, session):
        try:
            encrypted = _dpapi(json.dumps({**session, "origin": self.origin}, ensure_ascii=False,
                                          allow_nan=False).encode("utf-8"), protect=True)
            if len(encrypted) > SESSION_FILE_LIMIT:
                raise ValueError("Protected session exceeds its size limit")
            atomic(self.session_file, encrypted)
        except (OSError, ValueError):
            self._remove_persisted_locked()
            self._current = session  # The server may already have revoked the prior session.
            raise AccountError(0, "session_storage_failed") from None
        self._persisted = encrypted
        self._seen_disk = encrypted
        self._current = session

    def _save_session(self, session, marker=None):
        with self._state_lock:
            if marker is None:
                marker = self._reserve_operation()
            with self._shared_session_lock():
                if not self._operation_current(marker):
                    self._refresh_shared()
                    raise AccountError(0, "session_changed")
                self._write_session_locked(session)

    def _require_password_change(self, session):
        with self._state_lock:
            if (self._current is not session or session["account"]["role"] != "developer"
                    or session["account"].get("password_change_required")):
                return
            session["account"]["password_change_required"] = True
            if self._persisted is not None:
                try:
                    with self._shared_session_lock():
                        if self._disk_session() == self._persisted:
                            self._write_session_locked(session)
                except (OSError, ValueError, AccountError):
                    pass

    def _request(self, operation, *, data=None, post=False, auth=False, account_id=None,
                 session=None, config=False, extra_headers=None, empty=False, rotating=False, device_admin=False):
        if not self.origin or _origin(self.service) != self.origin:
            raise AccountError(0, "unavailable")
        with self._state_lock:
            if auth and session is None:
                session = self._active()
            if auth and session is None:
                raise AccountError(401, "invalid_session")
            if account_id is not None and (session is None or session["account"]["account_id"] != account_id):
                raise AccountError(0, "session_changed")
            if (session is not None and session["account"].get("password_change_required")
                    and operation not in PASSWORD_CHANGE_OPERATIONS):
                raise AccountError(403, "password_change_required")
            if device_admin and (session is None or session["account"]["role"] != "admin"
                                 or session["account"].get("auth_method") != "device"):
                raise AccountError(403, "device_auth_required")
        headers = {"Accept": "application/json", "Cache-Control": "no-store", **(extra_headers or {})}
        if session is not None:
            headers["Authorization"] = "Bearer " + session["session_token"]
        raw = None
        if data is not None:
            raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            if len(raw) > (CONFIG_BODY_LIMIT if config else 8192):
                raise AccountError(413, "request_too_large")
            headers["Content-Type"] = "application/json"
        route = PREFIX + operation
        if operation == "config":
            route = self.service.game_route(route)
        request = Request(self.origin + route, headers=headers, data=raw,
                          method="POST" if post or data is not None else "GET")
        limit = CONFIG_LIMIT if config else ACCOUNT_LIMIT
        try:
            with self.service.opener.open(request, timeout=15) as response:
                if empty:
                    if response.status != 204:
                        raise AccountError(0, "response_invalid")
                    payload = None
                else:
                    payload = self._json(response, limit)
        except HTTPError as exc:
            if exc.code == 401 and session is not None:
                self._invalidate(session)
            try:
                with exc:
                    error = self._json(exc, limit if config and exc.code == 409 else ACCOUNT_LIMIT)
            except (AccountError, OSError):
                error = {}
            code = error.get("error")
            if not _matches(ERROR_CODE, code):
                code = "invalid_session" if exc.code == 401 and session is not None else "request_failed"
            if exc.code == 403 and code == "password_change_required" and session is not None:
                self._require_password_change(session)
            details = None
            if config and exc.code == 409:
                with self._state_lock:
                    if self._current is not session:
                        raise AccountError(0, "session_changed") from None
                details = {key: error[key] for key in ("revision", "conflicts") if key in error}
            raise AccountError(exc.code, code, details) from None
        except OSError:
            raise AccountError(0, "unavailable") from None
        with self._state_lock:
            # A concurrent request can observe the old token's revocation
            # before the rotation response with the new token arrives.
            self._refresh_shared()
            if session is not None and self._current is not session and not (rotating and self._current is None):
                raise AccountError(0, "session_changed")
        return payload, session

    @staticmethod
    def _json(response, limit):
        body = response.read(limit + 1)
        if len(body) > limit:
            raise AccountError(0, "response_invalid")
        try:
            value = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise AccountError(0, "response_invalid") from None
        if not isinstance(value, dict):
            raise AccountError(0, "response_invalid")
        return value

    def _replace(self, operation, *, data=None, auth=False, optional_auth=False, extra_headers=None,
                 expected_headers=None, expected_account_id=None):
        with self._changes:
            with self._state_lock:
                if expected_headers is not None:
                    prior = self._current
                    if (prior is None or expected_account_id != prior["account"]["account_id"]
                            or expected_headers.get("Authorization") != "Bearer " + prior["session_token"]):
                        raise AccountError(401, "session_changed")
                marker = self._reserve_operation(require_current=auth or optional_auth)
                previous = self._current if auth or optional_auth else None
                if previous is not None and previous["expires_at"] <= time.time():
                    previous = None
                if auth and previous is None:
                    raise AccountError(401, "invalid_session")
            device_account = previous is not None and previous["account"].get("auth_method") == "device"
            if device_account and operation == "password":
                raise AccountError(403, "device_password_unavailable")
            payload, previous = self._request(operation, data=data, post=True, auth=auth,
                                              session=previous, extra_headers=extra_headers, rotating=True)
            session = _session(payload)
            if previous is not None and session["account"]["account_id"] != previous["account"]["account_id"]:
                raise AccountError(0, "response_invalid")
            if device_account and session["account"].get("auth_method") != "device":
                raise AccountError(0, "response_invalid")
            with self._state_lock:
                self._save_session(session, marker)
            return deepcopy(session["account"])

    def open(self, name):
        return self._replace("open", data={"name": normalize_name(name)})

    def login(self, name, password):
        return self._replace("login", data={"name": normalize_name(name), "password": _password(password)})

    def _admin_device_key(self):
        if not LEGACY_ADMIN_ORIGIN or self.origin != LEGACY_ADMIN_ORIGIN or _origin(self.service) != self.origin:
            raise AccountError(0, "unavailable")
        return _read_admin_device_key()

    def admin_device_configured(self):
        try:
            self._admin_device_key()
        except AccountError:
            return False
        return True

    def admin_device_public(self):
        """Return registration material without exposing the signing seed."""
        public = self._admin_device_key().public_key().public_bytes_raw()
        return {"public_key": public.hex(), "device_id": hashlib.sha256(public).hexdigest()}

    def login_admin_device(self):
        with self._changes:
            key = self._admin_device_key()
            with self._state_lock:
                marker = self._reserve_operation()
            public = key.public_key().public_bytes_raw().hex()
            request = {"public_key": public}
            challenge, _ = self._request("admin/device/challenge", data=request)
            nonce = challenge.get("challenge")
            expires_in = challenge.get("expires_in")
            if not _matches(HEX_TOKEN, nonce) or type(expires_in) is not int or expires_in != 90:
                raise AccountError(0, "response_invalid")
            message = f"{DEVICE_LOGIN_DOMAIN}\n{public}\n{nonce}".encode("ascii")
            payload, _ = self._request("admin/device/login", data={
                **request, "challenge": nonce, "signature": key.sign(message).hex(),
            })
            session = _session(payload)
            if session["account"].get("auth_method") != "device":
                raise AccountError(0, "response_invalid")
            with self._state_lock:
                self._save_session(session, marker)
            return deepcopy(session["account"])

    def upgrade(self, name, password, *, author=None, publisher_token=None):
        data = {"name": normalize_name(name, developer=True), "password": _password(password)}
        if author is not None or publisher_token is not None:
            data.update(self._proof(author, publisher_token))
        return self._replace("upgrade", data=data, auth=True)

    def change_password(self, password):
        return self._replace("password", data={"password": _password(password)}, auth=True)

    def map_author_status(self, *, expected_headers=None, account_id=None):
        with self._state_lock:
            session = self._active()
            if not session:
                raise AccountError(401, "invalid_session")
            if expected_headers is not None and (
                expected_headers.get("Authorization") != "Bearer " + session["session_token"]
                or account_id != session["account"]["account_id"]
            ):
                raise AccountError(401, "session_changed")
        try:
            payload, _ = self._request("map-author", auth=True, session=session)
        except AccountError as error:
            if error.status == 404:
                raise AccountError(503, "map_author_unavailable") from None
            raise
        if any(type(payload.get(key)) is not bool for key in ("map_author", "password_set")):
            raise AccountError(0, "response_invalid")
        with self._state_lock:
            if self._active() is not session:
                raise AccountError(401, "session_changed")
            session["account"]["map_author"] = payload["map_author"]
        return {key: payload[key] for key in ("map_author", "password_set")}

    def enroll_map_author(self, password=None, *, expected_headers=None, account_id=None):
        data = {} if password is None else {"password": _password(password)}
        return self._replace("map-author", data=data, auth=True, expected_headers=expected_headers,
                             expected_account_id=account_id)

    def list_developers(self, *, admin_id=None):
        payload, _ = self._request("admin/developers", auth=True, device_admin=True, account_id=admin_id)
        rows = payload.get("developers")
        if not isinstance(rows, list):
            raise AccountError(0, "response_invalid")
        accounts = [_account(row) for row in rows]
        if (any(account["role"] != "developer" or "password_change_required" not in account for account in accounts)
                or len({account["account_id"] for account in accounts}) != len(accounts)):
            raise AccountError(0, "response_invalid")
        return accounts

    def reset_password(self, account_id, password, *, admin_id=None):
        if not _matches(ACCOUNT_ID, account_id):
            raise AccountError(400, "invalid_account_id")
        with self._changes:
            payload, _ = self._request("admin/reset-password", auth=True, device_admin=True, account_id=admin_id,
                                       data={"account_id": account_id, "password": _password(password)})
        account = _account(payload.get("account"))
        if (account["account_id"] != account_id or account["role"] != "developer"
                or not account.get("password_change_required")):
            raise AccountError(0, "response_invalid")
        return account

    def revoke(self):
        return self._replace("revoke", auth=True)

    def bootstrap(self, name, password, legacy_admin_token):
        if not LEGACY_ADMIN_ORIGIN or self.origin != LEGACY_ADMIN_ORIGIN:
            raise AccountError(0, "unavailable")
        if not _matches(HEX_TOKEN, legacy_admin_token):
            raise AccountError(400, "invalid_publisher_proof")
        return self._replace("admin/bootstrap", optional_auth=True,
                             data={"name": normalize_name(name), "password": _password(password)},
                             extra_headers={"X-CE2-Shop-Admin": legacy_admin_token})

    def logout(self):
        with self._changes:
            with self._state_lock:
                self._reserve_operation(require_current=True)
                session = self._current
                if session is None or session["expires_at"] <= time.time():
                    raise AccountError(401, "invalid_session")
            _, session = self._request("logout", post=True, auth=True, empty=True, session=session)
            self._invalidate(session)

    def _identity_response(self, payload, session):
        account = _account(payload.get("account"))
        with self._state_lock:
            if self._current is not session:
                raise AccountError(0, "session_changed")
            if session["account"]["account_id"] != account["account_id"]:
                raise AccountError(0, "response_invalid")
            if session["account"].get("auth_method") == "device" and account.get("auth_method") != "device":
                raise AccountError(0, "response_invalid")
            if account.get("password_change_required"):
                self._require_password_change(session)
            if session["account"].get("password_change_required"):
                account["password_change_required"] = True
            session["account"] = account
        return {**payload, "account": deepcopy(account)}

    def me(self):
        payload, session = self._request("me", auth=True)
        return self._identity_response(payload, session)

    def migration_status(self):
        payload, _ = self._request("migration-status")
        complete = payload.get("legacy_migration_complete")
        if type(complete) is not bool:
            raise AccountError(0, "response_invalid")
        return {"legacy_migration_complete": complete}

    def migration_event(self, event, answer=None):
        data = {"event": event}
        if event == "answer" and answer in ("yes", "no"):
            data["answer"] = answer
        elif event != "shown" or answer is not None:
            raise ValueError("Invalid migration event")
        return self._request("migration", data=data, auth=True)[0]

    @staticmethod
    def _proof(author, token):
        if not _matches(AUTHOR, author) or not _matches(HEX_TOKEN, token):
            raise AccountError(400, "invalid_publisher_proof")
        return {"author": author, "publisher_token": token}

    def claim_author(self, author, publisher_token):
        payload, session = self._request("claim-author", data=self._proof(author, publisher_token), auth=True)
        return self._identity_response(payload, session)

    def recover_author(self, account_id, author):
        if not _matches(ACCOUNT_ID, account_id) or not _matches(AUTHOR, author):
            raise AccountError(400, "invalid_publisher_proof")
        payload, _ = self._request("admin/claim-author", data={"account_id": account_id, "author": author}, auth=True)
        account = _account(payload.get("account"))
        if account["account_id"] != account_id:
            raise AccountError(0, "response_invalid")
        return {"account": account}

    def get_config(self, account_id=None):
        return self._request("config", auth=True, account_id=account_id, config=True)[0]

    def post_config(self, changes_document, account_id=None):
        if not isinstance(changes_document, dict):
            raise ValueError("Invalid config update")
        return self._request("config", data=changes_document, auth=True, account_id=account_id, config=True)[0]

    def migration_state(self):
        with self._state_lock:
            try:
                value = json.loads(_bounded_file(self.migration_file, 4096))
            except (OSError, ValueError, RecursionError):
                value = {}
            if not isinstance(value, dict):
                value = {}
            shown = value.get("shown_at")
            answer = value.get("answer")
            return {"shown_at": shown if _number(shown) else None,
                    "answer": answer if answer in ("yes", "no") else None,
                    "claimed": value.get("claimed") is True}

    def mark_migration_shown(self):
        with self._state_lock:
            state = self.migration_state()
            if state["shown_at"] is None:
                state["shown_at"] = time.time()
                put_json(self.migration_file, state)
                self._shown_monotonic = time.monotonic()
            return state

    def migration_no_delay(self):
        with self._state_lock:
            if self._shown_monotonic is not None:
                return max(0., 5 - (time.monotonic() - self._shown_monotonic))
            shown = self.migration_state()["shown_at"]
            return 5. if shown is None else max(0., 5 - max(0., time.time() - shown))

    def answer_migration(self, answer):
        if answer not in ("yes", "no"):
            raise ValueError("Invalid migration answer")
        with self._state_lock:
            state = self.migration_state()
            if state["shown_at"] is None or (answer == "no" and self.migration_no_delay() > 0):
                raise AccountError(409, "migration_wait_required")
            state["answer"] = answer
            put_json(self.migration_file, state)
            return state

    def mark_migration_claimed(self):
        with self._state_lock:
            state = self.migration_state()
            state["claimed"] = True
            put_json(self.migration_file, state)
            return state
