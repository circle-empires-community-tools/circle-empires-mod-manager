"""Public HTTPS map trust and the lifecycle of a single managed CE2 run."""
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import ssl
import stat
import time
from urllib.parse import urlsplit

import psutil
from package_format import unique_json


DESCRIPTOR_NAME = "map-public-trust.json"
OWNER_NAME = "map-public-trust-owner.json"
TRUST_ARGUMENT = "--ce2-map-public-trust"
RUN_ID = re.compile(r"[a-f0-9]{32}\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
MAX_DESCRIPTOR = 64 * 1024
MAX_CA_SIZE = 16 * 1024
MAX_CAS = 8
MAX_OWNER = 4096
REPARSE = 0x400


def _origin(base):
    if (not isinstance(base, str) or not base or len(base) > 2048 or any(char in base for char in "\\?#")
            or any(ord(char) < 33 or ord(char) > 126 for char in base)):
        return None
    try:
        parsed = urlsplit(base)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment or "%" in parsed.netloc
                or parsed.netloc.endswith(":") or parsed.port == 0):
            return None
        authority = r"\[[0-9A-Fa-f:.]+\](?::[0-9]+)?" if ":" in parsed.hostname else r"[A-Za-z0-9.-]+(?::[0-9]+)?"
        if not re.fullmatch(authority, parsed.netloc):
            return None
        try:
            ipaddress.ip_address(parsed.hostname)
        except ValueError:
            host = parsed.hostname.rstrip(".")
            if len(host) > 253 or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                                         for label in host.split(".")):
                return None
    except ValueError:
        return None
    return "https://" + parsed.netloc


def descriptor_bytes(service):
    """Only the already configured product Service supplies origin and trust roots."""
    origin = _origin(service.base)
    if service.game_id != "ce2" or origin is None:
        return None
    if not service.ssl.check_hostname or service.ssl.verify_mode != ssl.CERT_REQUIRED:
        return None
    anchors = []
    if service.explicit_ca:
        # The context was constructed with the configured CA file instead of
        # system defaults. Export only the trust anchors it actually loaded.
        certificates = service.ssl.get_ca_certs(binary_form=True)
        if not certificates or len(certificates) > MAX_CAS:
            return None
        for der in certificates:
            if not isinstance(der, bytes) or not 0 < len(der) <= MAX_CA_SIZE:
                return None
            anchors.append(b64encode(der).decode("ascii"))
    value = {"schema": 1, "game_id": "ce2", "origin": origin, "trusted_ca_der": anchors}
    raw = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return raw if len(raw) <= MAX_DESCRIPTOR else None


def _safe_kind(path, *, directory=False):
    try:
        info = path.lstat()
        mode = stat.S_ISDIR if directory else stat.S_ISREG
        return mode(info.st_mode) and not getattr(info, "st_file_attributes", 0) & REPARSE
    except OSError:
        return False


def _safe_run(run):
    return (run.parent.name == "runs" and bool(RUN_ID.fullmatch(run.name))
            and _safe_kind(run.parent, directory=True) and _safe_kind(run, directory=True))


def argument_path(run, loader_directory):
    actual = run / DESCRIPTOR_NAME
    supplied = loader_directory / DESCRIPTOR_NAME
    if (not _safe_run(run) or not supplied.is_absolute() or not _safe_kind(actual)
            or not _safe_kind(supplied) or not supplied.samefile(actual)):
        raise ValueError("Invalid public map trust descriptor")
    return supplied


def _bounded(path, limit):
    if not _safe_kind(path):
        raise ValueError("Invalid map trust path")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError("Invalid map trust file size")
    return raw


def _identity(process):
    return {"pid": process.pid, "created_at": process.create_time()}


def _valid_identity(value):
    return (isinstance(value, dict) and set(value) == {"pid", "created_at"}
            and type(value["pid"]) is int and 0 < value["pid"] < 2**32
            and type(value["created_at"]) in (float, int) and 0 < value["created_at"] < 2**53
            and math.isfinite(value["created_at"]))


def _alive(identity):
    """True/False from a process birth identity; None means preserve the run."""
    try:
        return psutil.Process(identity["pid"]).create_time() == identity["created_at"]
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError):
        return None


def _read_owner(run):
    if not _safe_run(run):
        raise ValueError("Invalid map trust run")
    owner = unique_json(_bounded(run / OWNER_NAME, MAX_OWNER))
    if (not isinstance(owner, dict) or set(owner) != {"schema", "sha256", "manager", "game", "started_at"}
            or type(owner["schema"]) is not int or owner["schema"] != 1
            or not isinstance(owner["sha256"], str) or not SHA.fullmatch(owner["sha256"])
            or not _valid_identity(owner["manager"])
            or not (owner["game"] is None or _valid_identity(owner["game"]))
            or type(owner["started_at"]) not in (int, float)
            or not 0 < owner["started_at"] < 2**53 or not math.isfinite(owner["started_at"])):
        raise ValueError("Invalid map trust owner")
    return owner


def _remove_owned(run, owner):
    """Only remove the exact descriptor and its own marker, never whole runs."""
    try:
        if _read_owner(run) != owner:
            return False
        descriptor = run / DESCRIPTOR_NAME
        try:
            descriptor.lstat()
        except FileNotFoundError:
            pass  # The game may have removed its public descriptor at shutdown.
        else:
            if sha256(_bounded(descriptor, MAX_DESCRIPTOR)).hexdigest() != owner["sha256"]:
                return False
            descriptor.unlink()
        (run / OWNER_NAME).unlink()
        return True
    except (OSError, ValueError, TypeError, RecursionError):
        return False


@dataclass
class MapPublicTrust:
    run: Path
    owner: dict

    @classmethod
    def create(cls, service, run):
        from core import atomic, put_json

        raw = descriptor_bytes(service)
        if raw is None:
            return None
        run = Path(run)
        if not _safe_run(run):
            raise ValueError("Invalid map trust run")
        for path in (run / DESCRIPTOR_NAME, run / OWNER_NAME):
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            raise ValueError("Map trust file already exists")
        try:
            manager = _identity(psutil.Process(os.getpid()))
        except psutil.Error:
            raise ValueError("Unable to identify the current manager") from None
        owner = {"schema": 1, "sha256": sha256(raw).hexdigest(), "manager": manager,
                 "game": None, "started_at": time.time()}
        put_json(run / OWNER_NAME, owner)
        try:
            atomic(run / DESCRIPTOR_NAME, raw)
        except BaseException:
            _remove_owned(run, owner)
            raise
        return cls(run, owner)

    def note_game(self, pids):
        """Record only a live process actually launched with this run descriptor."""
        from core import put_json

        if self.owner["game"] is not None:
            return
        try:
            if _read_owner(self.run) != self.owner:
                return
            for pid in pids:
                try:
                    process = psutil.Process(pid)
                    arguments = process.cmdline()
                    indices = [i for i, arg in enumerate(arguments) if arg == TRUST_ARGUMENT]
                    if len(indices) != 1 or indices[0] + 1 >= len(arguments):
                        continue
                    supplied = Path(arguments[indices[0] + 1])
                    if not supplied.is_absolute() or not supplied.samefile(self.run / DESCRIPTOR_NAME):
                        continue
                    owner = {**self.owner, "game": _identity(process)}
                    put_json(self.run / OWNER_NAME, owner)
                    self.owner = owner
                    return
                except (psutil.Error, OSError, ValueError):
                    continue
        except (OSError, ValueError, TypeError, RecursionError):
            pass

    def discard(self):
        return _remove_owned(self.run, self.owner)


def reap_stale_public_trust(root, game_pids, *, pending_timeout, now=None):
    """Reap abandoned public descriptors only after a successful empty game snapshot."""
    runs = Path(root) / "runs"
    if not _safe_kind(runs, directory=True):
        return 0
    try:
        candidates = [run for run in runs.iterdir() if _safe_run(run) and _safe_kind(run / OWNER_NAME)]
        if not candidates or game_pids():
            return 0
    except (OSError, RuntimeError):
        return 0
    now = time.time() if now is None else now
    removed = 0
    for run in candidates:
        try:
            owner = _read_owner(run)
            if _alive(owner["manager"]) is not False:
                continue
            if owner["game"] is not None:
                if _alive(owner["game"]) is not False:
                    continue
            elif now - owner["started_at"] < pending_timeout:
                # Steam can start later after a user cancels the manager wait.
                continue
            if game_pids():
                break
            removed += int(_remove_owned(run, owner))
        except (OSError, RuntimeError, ValueError, TypeError, RecursionError):
            continue
    return removed
