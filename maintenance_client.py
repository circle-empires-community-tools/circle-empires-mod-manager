"""Same-origin, authorized maintenance API for the application and two shared Mods."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import Request

from account_client import AccountError, ACCOUNT_ID
from app_update import MAX_BYTES, release_info, verify_package, sha
from core import ServerOperationError, maintenance_error_code, package_meta
from package_format import version
from shop_client import identity_current, t

FRAMEWORK = "cn.ziqi.ce2.framework"
ONLINE = "cn.ziqi.ce2.online"
PERMISSIONS = ("manager_release", "mod:" + FRAMEWORK, "mod:" + ONLINE)
MODS = (FRAMEWORK, ONLINE)
BASE = "/ce2/v1/app/maintainer"
HEX = re.compile(r"[a-f0-9]{64}\Z")
UPLOAD = re.compile(r"[a-f0-9]{32}\Z")
COMMIT = re.compile(r"[a-f0-9]{40}\Z")
MIRROR_STATUS = {"pending", "ready", "failed", "unconfigured"}
LIMIT = 2 * 1024 * 1024


class MaintenanceError(AccountError):
    def __init__(self, status, code):
        super().__init__(status, code)
        messages = {
            "permission_denied": ("当前账号未获此项发布权限。", "This account has no permission for this publication."),
            "author_not_owned": ("当前账号无权维护该作品。", "This account is not authorized to maintain this work."),
            "revision_conflict": ("正式发布记录或授权已变化，请刷新。", "The release or grant changed. Refresh first."),
            "version_conflict": ("版本号需高于历史最高版本。", "The version must exceed the historical highest release."),
            "upload_conflict": ("暂存记录发生变化，请按编号重新读取。", "The upload changed. Read its status by ID."),
            "upload_incomplete": ("上传尚未完整结束。", "The upload is incomplete."),
            "invalid_artifact": ("服务端未通过固定 EXE 校验。", "The server rejected the fixed executable."),
            "invalid_source_commit": ("公开源码提交 SHA 无效或缺失。", "The public source commit is invalid or missing."),
            "staging_capacity": ("暂存空间暂时不足。", "Staging capacity is temporarily exhausted."),
            "upload_busy": ("上传正在占用，请稍后查询状态。", "An upload is busy. Check its status later."),
        }
        if code in messages:
            self.args = (t(*messages[code]),)


def revision(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid revision")
    return value


def permissions(payload):
    if not isinstance(payload, dict) or set(payload) != {"permissions", "grant_revisions", "owner"}:
        raise ValueError("Invalid maintenance capabilities")
    names, grants = payload["permissions"], payload["grant_revisions"]
    if (not isinstance(names, list) or not all(name in PERMISSIONS for name in names)
            or len(set(names)) != len(names) or not isinstance(grants, dict)
            or set(grants) != set(names) or type(payload["owner"]) is not bool):
        raise ValueError("Invalid maintenance capabilities")
    for value in grants.values():
        revision(value)
    return payload


def grant_snapshot(payload):
    if not isinstance(payload, dict) or set(payload) != {"revision", "grants"}:
        raise ValueError("Invalid grant snapshot")
    revision(payload["revision"])
    grants = payload["grants"]
    if not isinstance(grants, list):
        raise ValueError("Invalid grant snapshot")
    seen = set()
    for item in grants:
        if (not isinstance(item, dict) or set(item) != {"account_id", "permission"}
                or not isinstance(item["account_id"], str) or not ACCOUNT_ID.fullmatch(item["account_id"])
                or item["permission"] not in PERMISSIONS):
            raise ValueError("Invalid grant entry")
        key = item["account_id"], item["permission"]
        if key in seen:
            raise ValueError("Duplicate grant entry")
        seen.add(key)
    return payload


def manager_metadata(source, number, notes, expected_revision, source_commit=None):
    source = Path(source)
    version(number)
    if not isinstance(notes, str) or len(notes) > 2000:
        raise ValueError(t("更新说明最多 2000 字符。", "Release notes may contain at most 2000 characters."))
    size = source.stat().st_size
    if not 1024 <= size <= MAX_BYTES:
        raise ValueError("Application package size is invalid")
    result = {"version": number, "sha256": sha(source), "size": size, "notes": notes,
              "expected_revision": revision(expected_revision)}
    verify_package(source, result)
    if source_commit:
        if not COMMIT.fullmatch(source_commit):
            raise ValueError("Source commit must be a 40-character lowercase Git SHA")
        result["source_commit"] = source_commit
    return result


def release_record(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid release record")
    revision(value.get("revision"))
    version(value.get("version"))
    release_info({"available": True, **value}, "0.0.0")
    if value.get("mirror_status") not in MIRROR_STATUS:
        raise ValueError("Invalid mirror status")
    return value


def confirmed(value, expected):
    record = release_record(value)
    if record.get("committed") is not True or any(record.get(k) != expected[k] for k in ("version", "sha256", "size", "notes")):
        raise ValueError("The publication response does not confirm the requested release")
    return record


class MaintenanceClient:
    def __init__(self, identity):
        if identity is None or not identity_current(identity):
            raise AccountError(401, "invalid_session")
        self.identity = identity
        self.account = identity["account"]
        self.client = identity["client"]
        self.service = identity["service"]

    def _ensure(self):
        if not identity_current(self.identity):
            raise AccountError(0, "session_changed")

    def _business_error(self, status, code):
        if status == 401:
            self.client.reject_headers(self.service, self.identity["headers"])
        elif status == 403 and code == "password_change_required":
            self.client.require_password_change_for(self.service, self.identity["headers"])
        return MaintenanceError(status, code)

    def capabilities(self):
        self._ensure()
        data, _ = self.client._request("maintenance", auth=True, account_id=self.account["account_id"])
        return permissions(data)

    def developer_grants(self):
        self._ensure()
        data, _ = self.client._request("admin/maintenance", auth=True, device_admin=True,
                                       account_id=self.account["account_id"])
        return grant_snapshot(data)

    def set_grant(self, account_id, permission, enabled, expected_revision):
        self._ensure()
        if (not isinstance(account_id, str) or not ACCOUNT_ID.fullmatch(account_id)
                or permission not in PERMISSIONS or type(enabled) is not bool):
            raise ValueError("Invalid grant request")
        data, _ = self.client._request("admin/maintenance", auth=True, device_admin=True,
                                       account_id=self.account["account_id"],
                                       data={"account_id": account_id, "permission": permission, "enabled": enabled,
                                             "expected_revision": revision(expected_revision)})
        return grant_snapshot(data)

    def request(self, route, *, data=None, stream=None, size=None, method=None, extra=None):
        self._ensure()
        if not route.startswith("/ce2/v1/") or ".." in route or "#" in route or "?" in route:
            raise ValueError("Invalid maintenance route")
        headers = {"Accept": "application/json", **self.identity["headers"], **(extra or {})}
        body = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if stream is not None:
            body = stream
            headers["Content-Type"] = "application/octet-stream"
            headers["Content-Length"] = str(size)
        request = Request(self.service.base + route, data=body, headers=headers,
                          method=method or ("POST" if data is not None else "GET"))
        try:
            with self.service.opener.open(request, timeout=90 if stream is not None else 20) as response:
                result = self.client._json(response, LIMIT)
        except HTTPError as error:
            try:
                with error:
                    body = error.read(8193)
            except OSError:
                body = b""
            raise self._business_error(error.code, maintenance_error_code(error.code, body)) from None
        self._ensure()
        return result

    def manager_state(self):
        state = self.request(BASE + "/state")
        revision(state.get("revision"))
        version(state.get("max_version"))
        release_info(state.get("current"), "0.0.0")
        if not isinstance(state.get("releases"), list):
            raise ValueError("Invalid release history")
        for item in state["releases"]:
            release_record(item)
        return state

    def create_release(self, metadata):
        draft = self.request(BASE + "/releases", data=metadata)
        self._draft(draft, metadata)
        return draft

    @staticmethod
    def _release_route(upload_id):
        if not isinstance(upload_id, str) or not UPLOAD.fullmatch(upload_id):
            raise ValueError("Invalid release upload ID")
        return BASE + "/releases/" + upload_id

    def _draft(self, draft, metadata=None):
        self._release_route(draft.get("upload_id"))
        if draft.get("status") not in {"pending", "uploaded", "published"}:
            raise ValueError("Invalid upload status")
        if metadata is not None and any(draft.get(k) != metadata[k] for k in ("version", "sha256", "size")):
            raise ValueError("Upload status differs from selected artifact")
        if metadata is not None and draft["status"] != "published" and draft.get("expected_revision") != metadata["expected_revision"]:
            raise ValueError("Upload was prepared for a different release revision")
        return draft

    def release_status(self, upload_id):
        result = self._draft(self.request(self._release_route(upload_id)))
        if result["upload_id"] != upload_id:
            raise ValueError("Upload status identifies a different upload")
        return result

    def upload_release(self, upload_id, source, metadata):
        with Path(source).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != metadata["sha256"]:
                raise ValueError("Application package changed since selection")
            stream.seek(0)
            response = self.request(self._release_route(upload_id) + "/artifact", stream=stream,
                                    size=metadata["size"], method="PUT")
        result = self._draft(response, metadata)
        if result["upload_id"] != upload_id:
            raise ValueError("Upload reply identifies a different upload")
        return result

    def publish_release(self, upload_id, metadata):
        try:
            response = self.request(self._release_route(upload_id) + "/publish", data={})
        except (OSError, TimeoutError, AccountError) as error:
            if isinstance(error, AccountError) and error.status < 500:
                raise
            # Read back a possibly committed request before any retry.
            try:
                response = self.release_status(upload_id)
            except (OSError, RuntimeError, ValueError):
                raise RuntimeError(f"Publication is unconfirmed; retain upload ID {upload_id}") from None
            if response.get("status") != "published":
                raise RuntimeError(f"Publication is unconfirmed; retain upload ID {upload_id}") from None
        return confirmed(response, metadata)

    def complete_release(self, source, metadata, upload_id=None, on_draft=None):
        draft = self.release_status(upload_id) if upload_id else self.create_release(metadata)
        self._draft(draft, metadata)
        upload_id = draft["upload_id"]
        if on_draft:
            on_draft(upload_id)
        if draft["status"] == "published":
            return confirmed(draft, metadata)
        if draft["status"] == "pending":
            try:
                draft = self.upload_release(upload_id, source, metadata)
            except (OSError, TimeoutError):
                draft = self.release_status(upload_id)
                self._draft(draft, metadata)
        if draft["status"] == "published":
            return confirmed(draft, metadata)
        if draft["status"] != "uploaded":
            raise RuntimeError(f"Artifact upload is incomplete; retain upload ID {upload_id}")
        return self.publish_release(upload_id, metadata)

    def rollback(self, target, expected_revision):
        response = self.request(BASE + "/rollback", data={"target_revision": revision(target["revision"]),
                                                          "expected_revision": revision(expected_revision)})
        return confirmed(response, target)

    def retry_mirror(self):
        result = self.request(BASE + "/mirror/retry", data={})
        return release_record(result)

    def mod_state(self, mod_id):
        if mod_id not in MODS:
            raise ValueError("Invalid shared Mod ID")
        return self.request("/ce2/v1/shop/author/mods/" + mod_id)

    def publish_mod(self, path, metadata, baseline, grant_revision, tags):
        if metadata.get("id") not in MODS or not isinstance(baseline.get("package"), dict):
            raise ValueError("Invalid shared Mod release")
        package = baseline["package"]
        if (any(package.get(key) != metadata[key] for key in ("id", "author"))
                or package.get("package_name") != metadata["name"]
                or version(metadata["version"]) <= version(package["version"])):
            raise ValueError("Shared Mods must preserve existing author, ID, package name, and increase version")
        if package_meta(path, expected_game_id="ce2")["sha256"] != metadata["sha256"]:
            raise ValueError("Mod ZIP changed")
        if not HEX.fullmatch(package.get("sha256", "")):
            raise ValueError("Invalid current Mod hash")
        self._ensure()
        extra = {"X-CE2-Expected-SHA256": package["sha256"],
                 "X-CE2-Expected-Metadata-Revision": str(revision(baseline["metadata_revision"])),
                 "X-CE2-Grant-Revision": str(revision(grant_revision))}
        try:
            result = self.service.upload_mod(Path(path), None, metadata["sha256"], tags=tags,
                                             auth=self.identity["headers"], maintenance=extra)
        except ServerOperationError as error:
            code = error.code or maintenance_error_code(error.status, b"")
            raise self._business_error(error.status, code) from None
        if not isinstance(result, dict) or result.get("sha256") != metadata["sha256"]:
            raise ValueError("Shared Mod publication is unconfirmed")
        return result

    def update_mod_metadata(self, mod_id, baseline, grant_revision, edits):
        if mod_id not in MODS or not edits or not set(edits) <= {"description", "long_description", "tags", "listed"}:
            raise ValueError("Invalid shared Mod metadata edits")
        current = baseline["package"]
        changes = {**edits, "expected_sha256": current["sha256"],
                   "expected_metadata_revision": revision(baseline["metadata_revision"])}
        if "listed" in edits:
            changes["expected_revision"] = revision(baseline["revision"])
        return self.request("/ce2/v1/shop/author/mods/" + mod_id, data=changes, method="PATCH",
                            extra={"X-CE2-Grant-Revision": str(revision(grant_revision))})
