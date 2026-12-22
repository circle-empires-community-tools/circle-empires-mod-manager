"""Verified, opt-in GitHub recovery channel for the existing application updater."""
from __future__ import annotations

import hashlib
import json
import msvcrt
from pathlib import Path
import re
import tempfile
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import app_update
from core import RESOURCE, put_json, read_json
from package_format import version

FIELDS = {"schema", "channel", "repository", "revision", "version", "sha256", "size",
          "notes", "tag", "asset"}
SIGNATURE_NAME = "manager-release.json"
ASSET_NAME = "manager.exe"
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
HEX = re.compile(r"[a-f0-9]{64}\Z")
MAX_MANIFEST = 128 * 1024
MAX_RELEASE = 1024 * 1024


def strict_json(raw):
    def unique(items):
        result = {}
        for name, value in items:
            if name in result:
                raise ValueError("Duplicate JSON key")
            result[name] = value
        return result

    def reject_constant(value):
        raise ValueError("Invalid JSON constant")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant)


def canonical(manifest):
    return json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def trust_config(value):
    if not isinstance(value, dict) or set(value) != {"repository", "public_key"}:
        raise ValueError("Invalid release trust configuration")
    repo, key = value["repository"], value["public_key"]
    if repo == "" and key == "":
        return None
    if (not isinstance(repo, str) or not REPOSITORY.fullmatch(repo)
            or any(part in (".", "..") for part in repo.split("/"))
            or not isinstance(key, str) or not HEX.fullmatch(key)):
        raise ValueError("Invalid release trust identity")
    return repo, key


def verify_signed(envelope, repository, public_key, *, primary=None):
    if not isinstance(envelope, dict) or set(envelope) != {"manifest", "signature"}:
        raise ValueError("Invalid signed release envelope")
    manifest, signature = envelope["manifest"], envelope["signature"]
    if not isinstance(manifest, dict) or set(manifest) != FIELDS:
        raise ValueError("Invalid signed release fields")
    number = manifest["version"]
    version(number)
    if (type(manifest["schema"]) is not int or manifest["schema"] != 1
            or manifest["channel"] != "stable" or manifest["repository"] != repository
            or type(manifest["revision"]) is not int or manifest["revision"] < 0
            or not isinstance(manifest["sha256"], str) or not HEX.fullmatch(manifest["sha256"])
            or type(manifest["size"]) is not int or not 1024 <= manifest["size"] <= app_update.MAX_BYTES
            or not isinstance(manifest["notes"], str) or len(manifest["notes"]) > 2000
            or manifest["tag"] != "manager-v" + number or manifest["asset"] != ASSET_NAME
            or not isinstance(signature, str) or not re.fullmatch(r"[a-f0-9]{128}", signature)):
        raise ValueError("Invalid signed release metadata")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key)).verify(
            bytes.fromhex(signature), canonical(manifest))
    except (InvalidSignature, ValueError):
        raise ValueError("Release signature verification failed") from None
    if primary is not None and (not primary.get("available") or any(
            primary.get(field) != manifest[field] for field in ("version", "sha256", "size"))):
        raise ValueError("GitHub release differs from the primary release")
    return dict(manifest)


def asset_url(repository, tag, name):
    return f"https://github.com/{repository}/releases/download/{tag}/{name}"


def validate_release_assets(data, repository, tag):
    if (not isinstance(data, dict) or data.get("tag_name") != tag
            or data.get("draft") is not False or data.get("prerelease") is not False
            or not isinstance(data.get("assets"), list)):
        raise ValueError("Invalid mirror release metadata")
    result = {}
    for name in (SIGNATURE_NAME, ASSET_NAME):
        entries = [row for row in data["assets"] if isinstance(row, dict) and row.get("name") == name]
        if len(entries) != 1:
            raise ValueError("Required mirror asset missing or duplicated")
        row = entries[0]
        expected = asset_url(repository, tag, name)
        if row.get("browser_download_url") != expected or type(row.get("size")) is not int:
            raise ValueError("Unexpected mirror asset URL or size")
        result[name] = row["size"]
    if not 1 <= result[SIGNATURE_NAME] <= MAX_MANIFEST or not 1024 <= result[ASSET_NAME] <= app_update.MAX_BYTES:
        raise ValueError("Mirror asset size out of bounds")
    return result


class MirrorRedirect(HTTPRedirectHandler):
    """GitHub file downloads may redirect only to GitHub's asset delivery hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if (urlsplit(req.full_url).hostname != "github.com"
                or parsed.scheme != "https" or parsed.hostname not in {
                    "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)):
            raise HTTPError(req.full_url, code, "Unexpected GitHub redirect", headers, fp)
        return Request(newurl, headers={"User-Agent": "CE2Manager", "Accept": "application/octet-stream"})


class MirrorChannel:
    def __init__(self, repository, public_key, state_path, opener=None):
        trust_config({"repository": repository, "public_key": public_key})
        self.repository, self.public_key = repository, public_key
        self.state_path = Path(state_path)
        self.opener = opener or build_opener(MirrorRedirect())
        self.lock = threading.Lock()

    @classmethod
    def configured(cls, root):
        path = RESOURCE / "release-trust.json"
        if not path.is_file():
            return None
        identity = trust_config(read_json(path))
        return cls(*identity, Path(root) / "signed-release-state.json") if identity else None

    def observe(self, manifest):
        record = {"repository": self.repository, "public_key": self.public_key,
                  "revision": manifest["revision"],
                  "manifest_sha256": hashlib.sha256(canonical(manifest)).hexdigest()}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock, self.state_path.with_suffix(".lock").open("a+b") as lock:
            lock.seek(0)
            if not lock.read(1):
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                self._write_observation(record)
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        return manifest

    def _write_observation(self, record):
        if self.state_path.exists():
            before = read_json(self.state_path)
            if (not isinstance(before, dict) or set(before) != set(record)
                    or before["repository"] != self.repository or before["public_key"] != self.public_key
                    or type(before["revision"]) is not int or before["revision"] < 0
                    or not isinstance(before["manifest_sha256"], str)
                    or not HEX.fullmatch(before["manifest_sha256"])):
                raise ValueError("Invalid saved release revision")
            if (record["revision"] < before["revision"]
                    or record["revision"] == before["revision"]
                    and record["manifest_sha256"] != before["manifest_sha256"]):
                raise ValueError("Signed release revision rollback")
        put_json(self.state_path, record)

    def _get(self, url, maximum, *, json_body=False):
        request = Request(url, headers={"User-Agent": "CE2Manager",
                                       "Accept": "application/json" if json_body else "application/octet-stream"})
        with self.opener.open(request, timeout=15) as response:
            raw = response.read(maximum + 1)
        if len(raw) > maximum:
            raise ValueError("Mirror response exceeds size limit")
        return strict_json(raw) if json_body else raw

    def fetch(self, *, primary=None, current=app_update.VERSION):
        suffix = "/latest" if primary is None else "/tags/" + quote("manager-v" + primary["version"], safe="")
        data = self._get(f"https://api.github.com/repos/{self.repository}/releases" + suffix,
                         MAX_RELEASE, json_body=True)
        tag = data.get("tag_name") if isinstance(data, dict) else None
        if not isinstance(tag, str) or not tag.startswith("manager-v"):
            raise ValueError("Invalid mirror tag")
        version(tag.removeprefix("manager-v"))
        sizes = validate_release_assets(data, self.repository, tag)
        envelope = strict_json(self._get(asset_url(self.repository, tag, SIGNATURE_NAME), sizes[SIGNATURE_NAME]))
        signed = verify_signed(envelope, self.repository, self.public_key, primary=primary)
        if signed["tag"] != tag or signed["size"] != sizes[ASSET_NAME]:
            raise ValueError("Mirror tag or artifact size differs from signed release")
        self.observe(signed)
        release = app_update.release_info({"available": True, **signed}, current)
        return {**release, "mirror": True}

    def download(self, release, destination):
        # Fetch and verify against the exact release again before requesting the EXE.
        verified = self.fetch(primary=release)
        url = asset_url(self.repository, "manager-v" + verified["version"], ASSET_NAME)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                pending = Path(stream.name)
                request = Request(url, headers={"User-Agent": "CE2Manager", "Accept": "application/octet-stream"})
                with self.opener.open(request, timeout=30) as response:
                    total = 0
                    while block := response.read(64 * 1024):
                        total += len(block)
                        if total > verified["size"]:
                            raise ValueError("Mirror artifact exceeds the signed size")
                        stream.write(block)
            app_update.verify_package(pending, verified)
            pending.replace(destination)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)


def check_release(service, mirror, current=app_update.VERSION):
    try:
        if not service.base:
            raise URLError("Primary release channel is not configured")
        with service.opener.open(Request(service.base + "/ce2/v1/app/release",
                                        headers={"Accept": "application/json"}), timeout=9) as response:
            raw = response.read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            raise ValueError("Primary release response exceeds size limit")
        primary = app_update.release_info(strict_json(raw), current)
    except HTTPError as error:
        if mirror is None or error.code not in {404, 408, 429, 500, 502, 503, 504}:
            raise
        return mirror.fetch(current=current)
    except (URLError, TimeoutError, ConnectionError):
        if mirror is None:
            raise
        return mirror.fetch(current=current)
    if mirror is not None and primary["available"]:
        try:
            envelope = service.json("/ce2/v1/app/release/signed", limit=MAX_MANIFEST)
            manifest = verify_signed(envelope, mirror.repository, mirror.public_key, primary=primary)
            mirror.observe(manifest)
        except (OSError, RuntimeError, ValueError):
            # Primary authenticated metadata remains available even if signed publication is not yet enabled.
            pass
    return primary


def download_release(service, mirror, release, destination):
    if release.get("mirror"):
        if mirror is None:
            raise ValueError("No trusted mirror is configured")
        return mirror.download(release, destination)
    try:
        service.download("/ce2/v1/app/package/" + release["sha256"], destination, release, app_update.MAX_BYTES)
    except (OSError, RuntimeError, ValueError):
        if mirror is None:
            raise
        mirror.download(release, destination)
