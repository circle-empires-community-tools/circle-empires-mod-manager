"""ASCII aliases for the Windows Mono loader, with process-owned junction cleanup.

The logical session stays in place. An ASCII alias only changes the path passed
to Doorstop. Creating an alias does not establish that Mono loaded successfully.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import struct
import threading
from uuid import uuid4
from diagnostics import PATH_STAGES


class PathCompatibilityError(RuntimeError):
    def __init__(self, message, *, stage_code=None, winerror=None):
        super().__init__(message)
        self.stage_code = stage_code if stage_code in PATH_STAGES else None
        self.winerror = winerror if type(winerror) is int and 0 <= winerror <= 65535 else None


@dataclass(frozen=True)
class _Alias:
    path: Path
    parent: Path
    target: Path
    parent_identity: tuple
    link_identity: tuple
    target_identity: tuple
    sid: str


_owned: dict[str, _Alias] = {}
_lock = threading.RLock()
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_MOUNT_POINT = 0xA0000003


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", wintypes.BOOL)]


class _AclSize(ctypes.Structure):
    _fields_ = [("AceCount", wintypes.DWORD), ("AclBytesInUse", wintypes.DWORD),
                ("AclBytesFree", wintypes.DWORD)]


class _WinAPI:
    def __init__(self):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.shell = ctypes.WinDLL("shell32", use_last_error=True)
        self._bind(self.kernel, "GetCurrentProcess", [], wintypes.HANDLE)
        self._bind(self.kernel, "CloseHandle", [wintypes.HANDLE], wintypes.BOOL)
        self._bind(self.kernel, "LocalFree", [ctypes.c_void_p], ctypes.c_void_p)
        self._bind(self.kernel, "GetShortPathNameW",
                   [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD], wintypes.DWORD)
        self._bind(self.kernel, "CreateDirectoryW",
                   [wintypes.LPCWSTR, ctypes.POINTER(_SecurityAttributes)], wintypes.BOOL)
        self._bind(self.kernel, "RemoveDirectoryW", [wintypes.LPCWSTR], wintypes.BOOL)
        self._bind(self.kernel, "CreateFileW",
                   [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE], wintypes.HANDLE)
        self._bind(self.kernel, "DeviceIoControl",
                   [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                    ctypes.c_void_p], wintypes.BOOL)
        self._bind(self.advapi, "OpenProcessToken",
                   [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)], wintypes.BOOL)
        self._bind(self.advapi, "GetTokenInformation",
                   [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                    ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL)
        self._bind(self.advapi, "ConvertSidToStringSidW",
                   [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)], wintypes.BOOL)
        self._bind(self.advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                   [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                    ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL)
        self._bind(self.advapi, "GetSecurityInfo",
                   [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                    ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p)], wintypes.DWORD)
        self._bind(self.advapi, "GetSecurityDescriptorControl",
                   [ctypes.c_void_p, ctypes.POINTER(wintypes.WORD),
                    ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL)
        self._bind(self.advapi, "GetAclInformation",
                   [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int], wintypes.BOOL)
        self._bind(self.advapi, "GetAce",
                   [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)], wintypes.BOOL)
        self._bind(self.shell, "SHGetFolderPathW",
                   [wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD,
                    wintypes.LPWSTR], ctypes.c_long)

    @staticmethod
    def _bind(library, name, arguments, result):
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = result

    def check(self, result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())

    def sid_string(self, pointer):
        value = wintypes.LPWSTR()
        self.check(self.advapi.ConvertSidToStringSidW(pointer, ctypes.byref(value)))
        try:
            return value.value
        finally:
            self.kernel.LocalFree(ctypes.cast(value, ctypes.c_void_p))

    def current_sid(self):
        token = wintypes.HANDLE()
        self.check(self.advapi.OpenProcessToken(self.kernel.GetCurrentProcess(), 0x0008,
                                               ctypes.byref(token)))
        try:
            needed = wintypes.DWORD()
            self.advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
            if not needed.value:
                raise ctypes.WinError(ctypes.get_last_error())
            data = ctypes.create_string_buffer(needed.value)
            self.check(self.advapi.GetTokenInformation(token, 1, data, needed.value,
                                                     ctypes.byref(needed)))
            sid = ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0]
            return self.sid_string(sid)
        finally:
            self.kernel.CloseHandle(token)

    def open_directory(self, path, access):
        handle = self.kernel.CreateFileW(str(path), access, 7, None, 3, 0x02200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    def verify_acl(self, path, sid):
        handle = self.open_directory(path, 0x00020000)  # READ_CONTROL, open the link itself.
        descriptor, dacl = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            error = self.advapi.GetSecurityInfo(handle, 1, 4, None, None,
                                                ctypes.byref(dacl), None, ctypes.byref(descriptor))
            if error:
                raise ctypes.WinError(error)
            control, revision = wintypes.WORD(), wintypes.DWORD()
            self.check(self.advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control),
                                                              ctypes.byref(revision)))
            if not control.value & 0x1000 or not dacl.value:
                raise OSError("Alias DACL must be protected and explicit")
            info = _AclSize()
            self.check(self.advapi.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2))
            allowed = {sid, "S-1-5-18", "S-1-5-32-544"}
            actual = set()
            if info.AceCount != 3:
                raise OSError("Unexpected alias permissions")
            for index in range(info.AceCount):
                ace = ctypes.c_void_p()
                self.check(self.advapi.GetAce(dacl, index, ctypes.byref(ace)))
                header = ctypes.string_at(ace, 8)
                kind, flags, _, mask = struct.unpack("<BBHI", header)
                if kind != 0 or flags != 3 or mask != 0x001F01FF:
                    raise OSError("Unexpected alias access entry")
                actual.add(self.sid_string(ace.value + 8))
            if actual != allowed:
                raise OSError("Unexpected alias trustees")
        finally:
            if descriptor.value:
                self.kernel.LocalFree(descriptor)
            self.kernel.CloseHandle(handle)


def _identity(path, *, follow=True):
    info = path.stat() if follow else path.lstat()
    return info.st_dev, info.st_ino


def _safe_directory(path):
    for entry in (path, *path.parents):
        info = entry.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
            raise OSError("Session and alias ancestors must be ordinary directories")


def _mark_failure(error, stage):
    if getattr(error, "stage_code", None) not in PATH_STAGES:
        error.stage_code = stage
    return error


def _session_target(path):
    """Resolve ordinary NTFS junctions, then validate the final target strictly.

    This permits redirected profile ancestors without relaxing the constraints on
    the private alias parent. Other reparse types are deliberately not accepted.
    """
    stage = "session_inspection"
    try:
        for entry in (path, *path.parents):
            info = entry.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise OSError("Session ancestors must be directories")
            if (getattr(info, "st_file_attributes", 0) & _REPARSE and
                    getattr(info, "st_reparse_tag", 0) != _MOUNT_POINT):
                raise OSError("Unsupported session reparse point")
        stage = "session_resolution"
        target = path.resolve(strict=True)
        stage = "session_target"
        _safe_directory(target)
        if not target.samefile(path):
            raise OSError("Resolved session is not the same directory")
        return target
    except (OSError, ValueError, ctypes.ArgumentError) as error:
        raise _mark_failure(error, stage)


def _short_path(api, session):
    needed = api.kernel.GetShortPathNameW(str(session), None, 0)
    if not needed:
        return None
    buffer = ctypes.create_unicode_buffer(needed + 1)
    count = api.kernel.GetShortPathNameW(str(session), buffer, len(buffer))
    if not count or count >= len(buffer) or not buffer.value.isascii():
        return None
    candidate = Path(buffer.value)
    if not candidate.is_absolute() or not candidate.samefile(session):
        return None
    _safe_directory(candidate)
    return candidate


def _program_data(api):
    buffer = ctypes.create_unicode_buffer(32768)
    error = api.shell.SHGetFolderPathW(None, 0x23, None, 0, buffer)
    if error != 0 or not buffer.value:
        raise OSError("ProgramData directory is unavailable")
    path = Path(buffer.value)
    if not path.is_absolute() or not str(path).isascii():
        raise OSError("ProgramData path is not ASCII")
    _safe_directory(path)
    return path


def _make_junction(api, path, target):
    text = str(target)
    if text.startswith("\\\\?\\"):
        text = text[4:]
    if text.startswith("\\\\"):
        raise OSError("Directory junctions require a local target")
    substitute = ("\\??\\" + text).encode("utf-16-le")
    printable = text.encode("utf-16-le")
    names = substitute + b"\0\0" + printable + b"\0\0"
    payload = struct.pack("<HHHH", 0, len(substitute), len(substitute) + 2, len(printable)) + names
    if len(payload) > 16376:
        raise OSError("Session path is too long for a directory junction")
    raw = struct.pack("<IHH", _MOUNT_POINT, len(payload), 0) + payload
    data = ctypes.create_string_buffer(raw)
    written = wintypes.DWORD()
    handle = api.open_directory(path, 0x40000000)
    try:
        api.check(api.kernel.DeviceIoControl(handle, 0x000900A4, data, len(raw), None, 0,
                                            ctypes.byref(written), None))
    finally:
        api.kernel.CloseHandle(handle)


def _create_alias(api, session):
    descriptor = ctypes.c_void_p()
    parent, alias = None, None
    parent_created = alias_created = False
    stage = "alias_root"
    try:
        base = _program_data(api)
        stage = "current_user"
        sid = api.current_sid()
        stage = "acl_descriptor"
        dacl = f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
        api.check(api.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            dacl, 1, ctypes.byref(descriptor), None))
        attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
        stage = "alias_parent_create"
        for _ in range(4):
            candidate = base / ("CE2Loader-" + uuid4().hex)
            if api.kernel.CreateDirectoryW(str(candidate), ctypes.byref(attrs)):
                parent, parent_created = candidate, True
                break
            if ctypes.get_last_error() != 183:
                raise ctypes.WinError(ctypes.get_last_error())
        if not parent_created:
            raise OSError("Could not allocate a private alias directory")
        parent_identity = _identity(parent)
        stage = "alias_acl"
        api.verify_acl(parent, sid)
        alias = parent / "session"
        api.check(api.kernel.CreateDirectoryW(str(alias), ctypes.byref(attrs)))
        alias_created = True
        api.verify_acl(alias, sid)
        stage = "alias_junction"
        _make_junction(api, alias, session)
        stage = "alias_verification"
        api.verify_acl(alias, sid)
        if (not str(alias).isascii() or not alias.samefile(session) or
                not getattr(alias.lstat(), "st_reparse_tag", 0) == _MOUNT_POINT):
            raise OSError("Alias target verification failed")
        _safe_directory(parent)
        record = _Alias(alias, parent, session, parent_identity,
                        _identity(alias, follow=False), _identity(session), sid)
        _owned[os.path.normcase(str(alias))] = record
        return alias
    except BaseException as error:
        # RemoveDirectoryW unlinks a junction itself and never walks its target.
        if alias_created:
            api.kernel.RemoveDirectoryW(str(alias))
        if parent_created:
            api.kernel.RemoveDirectoryW(str(parent))
        if isinstance(error, (OSError, ValueError, ctypes.ArgumentError)):
            _mark_failure(error, stage)
        raise
    finally:
        api.kernel.LocalFree(descriptor)


def loader_session_path(session: Path) -> Path:
    original = Path(session)
    stage = "session_inspection"
    try:
        if os.name != "nt":
            raise OSError("The Windows loader alias API is unavailable on this platform")
        absolute = Path(os.path.abspath(original))
        target = _session_target(absolute)
        if str(target).isascii():
            return target
        stage = "current_user"
        api = _WinAPI()
        stage = "short_path"
        short = _short_path(api, target)
        if short is not None:
            return short
        with _lock:
            for record in list(_owned.values()):
                if record.target == target and _valid_alias(api, record, target):
                    return record.path
            return _create_alias(api, target)
    except (OSError, ValueError, ctypes.ArgumentError) as error:
        failed_stage = getattr(error, "stage_code", stage)
        raise PathCompatibilityError(
            f"Cannot prepare an ASCII loader path for session {original} [{failed_stage}]: {error}",
            stage_code=failed_stage, winerror=getattr(error, "winerror", None)) from error


def _valid_alias(api, record, session):
    try:
        if (_identity(record.parent) != record.parent_identity or
                _identity(record.path, follow=False) != record.link_identity or
                _identity(session) != record.target_identity or
                getattr(record.path.lstat(), "st_reparse_tag", 0) != _MOUNT_POINT or
                not record.path.samefile(session)):
            return False
        _safe_directory(record.parent)
        _safe_directory(session)
        api.verify_acl(record.parent, record.sid)
        api.verify_acl(record.path, record.sid)
        return True
    except OSError:
        return False


def cleanup_alias(path: Path, session: Path) -> bool:
    """Remove only this process's verified alias; leave short/direct paths alone."""
    if os.name != "nt":
        return False
    key = os.path.normcase(os.path.abspath(path))
    try:
        absolute = _session_target(Path(os.path.abspath(session)))
    except (OSError, ValueError):
        return False
    with _lock:
        record = _owned.get(key)
        if record is None or record.target != absolute:
            return False
        api = _WinAPI()
        if not _valid_alias(api, record, absolute):
            return False
        api.check(api.kernel.RemoveDirectoryW(str(record.path)))
        del _owned[key]
        # An unexpected extra file leaves the private parent intact.
        if _identity(record.parent) == record.parent_identity:
            api.kernel.RemoveDirectoryW(str(record.parent))
        return True

