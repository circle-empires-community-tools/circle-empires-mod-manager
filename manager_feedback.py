"""Manual, structured diagnostics collected from configuration and runtime receipts."""
from dataclasses import dataclass
from i18n import tr
import io
import json
import os
import re
import stat
from urllib.error import HTTPError
from urllib.request import Request
from uuid import uuid4

from PIL import Image, ImageOps

from diagnostics import EVENTS, HEX, SEMVER, project
from package_format import safe_id


def mod_key(ident, number):
    if not isinstance(ident, str) or not safe_id(ident):
        return None
    if not isinstance(number, str) or not SEMVER.fullmatch(number):
        return None
    return ident, number


def identity(key):
    return key[0].casefold(), key[1]


def runtime_snapshot(session):
    receipt = session["receipt"]
    expected = {key for ident, number in session["expected"].items()
                if (key := mod_key(ident, number))}
    loaded = {}
    if receipt:
        for item in session["loaded"].values():
            key = mod_key(item.get("id"), item.get("version"))
            if key and type(item.get("ready")) is bool:
                loaded[identity(key)] = key, "loaded" if item["ready"] else "not_loaded"
        for key in expected:
            loaded.setdefault(identity(key), (key, "not_loaded"))
    return [{"id": ident, "version": number, "loaded": status}
            for (ident, number), status in loaded.values()]


def feedback_report(manager, game, members, enabled, packages, runtime, recent, exception=None, *, logs=(), truncated=False, network_summary=()):
    selected = {identity(key) for key in members.items() if mod_key(*key)}
    active = {identity(key) for key in enabled.items() if mod_key(*key)}
    states = {}
    observed = []
    for row in runtime:
        if isinstance(row, dict) and row.get("loaded") in ("loaded", "not_loaded"):
            key = mod_key(row.get("id"), row.get("version"))
            if key:
                observed.append(key)
                states[identity(key)] = row["loaded"]
    rows = []
    seen = set()
    for key in [*enabled.items(), *members.items(), *observed, *packages]:
        if not mod_key(*key) or (index := identity(key)) in seen:
            continue
        seen.add(index)
        ident, number = key
        rows.append({"id": ident, "version": number, "selected": index in selected,
                     "enabled": index in active, "loaded": states.get(index, "unknown")})
    events = list(recent.get("events", []))
    events.append({"code": "manual", "exception": exception})
    report = {
        "schema": 2, "session": recent.get("session") or uuid4().hex, "manager": manager, "game": game,
        "mods": recent.get("mods", []), "events": events, "mod_state": rows[:256], "logs": list(logs),
        "network_summary": list(network_summary),
    }
    if truncated:
        report["logs_truncated"] = True
    if len(rows) > 256:
        report["mod_state_truncated"] = True
    return project(report)


def report_id(reply):
    ident = reply.get("report") if isinstance(reply, dict) else None
    if not isinstance(ident, str) or not HEX.fullmatch(ident):
        raise ValueError(tr('诊断接收回执无效'))
    return ident


LOG_LIMIT = 256 * 1024
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
LEVEL = re.compile(r"^\[\s*(Error|Fatal|Warning)\s*:[^\]]*\]", re.IGNORECASE)
LOAD_FAILURE = re.compile(r"\bCE2_LOAD_FAILED [A-Za-z0-9_.-]{1,100} ([A-Za-z_][A-Za-z0-9_.+]{0,119})\b")
CODE = re.compile(r"\bCE2_EVENT ([a-z_]+)\b")
EXCEPTION = re.compile(r"(?:^|^\[\s*(?:Error|Fatal|Warning)\s*:[^\]]*\]\s*)"
                       r"([A-Za-z_][A-Za-z0-9_.+]{0,110}(?:Exception|Error))\s*:")
STACK = re.compile(r"^\s*at\s+([A-Za-z_][A-Za-z0-9_.+/<>`]{1,120})\s*\(")


def fixed_log_tail(root, session_id):
    if not isinstance(session_id, str) or not HEX.fullmatch(session_id):
        return "", False
    parts = (root, root / "runs", root / "runs" / session_id,
             root / "runs" / session_id / "BepInEx")
    path = parts[-1] / "LogOutput.log"
    try:
        for directory in parts:
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
                return "", False
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE or
                info.st_nlink != 1):
            return "", False
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                return "", False
            offset = max(0, opened.st_size - LOG_LIMIT)
            stream.seek(offset)
            content = stream.read(LOG_LIMIT)
        if offset:
            content = content.partition(b"\n")[2]
        return content.decode("utf-8", errors="replace"), bool(offset)
    except OSError:
        return "", False


def loader_log(root, session_id):
    text, truncated = fixed_log_tail(root, session_id)
    entries = []
    active = None
    for line in text.splitlines():
        level = LEVEL.match(line)
        code = CODE.search(line)
        exception = EXCEPTION.match(line)
        failed = LOAD_FAILURE.search(line)
        if active and line.strip() == "Stack trace:":
            continue
        if level or code or exception or failed:
            active = {"level": "warning" if level and level[1].lower() == "warning" else "error",
                      "source": "loader"}
            if code and code[1] in EVENTS:
                active["code"] = code[1]
            if failed:
                active["code"] = "load_failed"
                active["exception"] = failed[1]
            elif exception:
                active["exception"] = exception[1]
            entries.append(active)
        elif active and (frame := STACK.match(line)):
            frames = active.setdefault("stack", [])
            if len(frames) < 16:
                frames.append(frame[1])
        elif line.strip():
            active = None
    # Ignore unrelated warning headers when there is no structured detail to send.
    entries = [entry for entry in entries if any(k in entry for k in ("code", "exception", "stack"))]
    return entries[-200:], truncated or len(entries) > 200


MAX_ATTACHMENTS = 4
MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 6 * 1024 * 1024
MAX_REPORT_BYTES = 128 * 1024
DIAGNOSTICS_ROUTE = "/ce2/v1/diagnostics"


@dataclass(frozen=True)
class FeedbackImage:
    mime: str
    data: bytes


def encode_feedback_image(image, format_name="PNG"):
    if not (1 <= image.width <= 8192 and 1 <= image.height <= 8192) or image.width * image.height > 20_000_000:
        raise ValueError(tr('图片每边最多 8192 像素，面积最多 2000 万像素。'))
    if getattr(image, "n_frames", 1) != 1:
        raise ValueError(tr('附件仅支持静态 PNG 或 JPEG 图片。'))
    image = ImageOps.exif_transpose(image)
    if format_name == "JPEG":
        clean = image.convert("RGB")
        mime = "image/jpeg"
    else:
        alpha = "A" in image.getbands() or "transparency" in image.info
        clean = image.convert("RGBA" if alpha else "RGB")
        mime = "image/png"
    clean.info.clear()
    with io.BytesIO() as stream:
        clean.save(stream, format=format_name, **({"quality": 92} if format_name == "JPEG" else {}))
        encoded = stream.getvalue()
    if len(encoded) > MAX_IMAGE_BYTES:
        raise ValueError(tr('单张图片最多 3 MiB。'))
    return FeedbackImage(mime, encoded)


def read_feedback_image(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError(tr('单张图片最多 3 MiB。'))
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG")) as image:
            return encode_feedback_image(image, image.format)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError(tr('无法读取此 PNG 或 JPEG 图片。')) from exc


def clipboard_feedback_image():
    from PIL import ImageGrab

    image = ImageGrab.grabclipboard()
    # Copying a path or file in Explorer must not cause the client to read it.
    if not isinstance(image, Image.Image):
        return None
    with image:
        return encode_feedback_image(image)


def feedback_request(report, images):
    raw = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError(tr('反馈摘要超过服务允许的大小。'))
    if report.get("schema") != 2 or not 1 <= len(images) <= MAX_ATTACHMENTS:
        raise ValueError(tr('反馈最多可附 4 张图片。'))
    if sum(len(image.data) for image in images) > MAX_ATTACHMENT_BYTES:
        raise ValueError(tr('图片附件合计最多 6 MiB。'))
    boundary = "ce2-" + uuid4().hex
    delimiter = ("--" + boundary + "\r\n").encode("ascii")
    parts = [delimiter, b'Content-Disposition: form-data; name="report"\r\n'
                        b"Content-Type: application/json; charset=utf-8\r\n\r\n", raw, b"\r\n"]
    for index, image in enumerate(images, 1):
        extension = {"image/png": "png", "image/jpeg": "jpg"}.get(image.mime)
        if extension is None or not 0 < len(image.data) <= MAX_IMAGE_BYTES:
            raise ValueError(tr('附件须为 3 MiB 以内的 PNG 或 JPEG。'))
        parts.extend((delimiter,
                      f'Content-Disposition: form-data; name="image"; filename="image-{index}.{extension}"\r\n'
                      f"Content-Type: {image.mime}\r\n\r\n".encode("ascii"), image.data, b"\r\n"))
    parts.append(("--" + boundary + "--\r\n").encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


def submit_feedback(service, report, images=()):
    if not images:
        # Older servers do not include an attachment count on JSON replies.
        return report_id(service.json(DIAGNOSTICS_ROUTE, data=report))
    if not service.base:
        raise RuntimeError(tr('诊断服务器尚未配置。'))
    media_type, body = feedback_request(report, images)
    request = Request(service.base + service.game_route(DIAGNOSTICS_ROUTE), data=body, method="POST", headers={
        "Content-Type": media_type, "Content-Length": str(len(body)), "Accept": "application/json",
    })
    try:
        with service.opener.open(request, timeout=45) as response:
            if response.status != 201:
                raise RuntimeError(tr('服务器未确认接收图片附件。'))
            reply = json.loads(response.read(16 * 1024 + 1))
    except HTTPError as exc:
        if exc.code in (400, 404, 411, 415):
            raise RuntimeError(tr('服务端未接收图片。可保留图片稍后重试，或移除后提交文字反馈。')) from None
        if exc.code == 413:
            raise RuntimeError(tr('服务端拒绝了图片大小或尺寸。')) from None
        if exc.code == 429:
            raise RuntimeError(tr('反馈提交过于频繁，请稍后重试。')) from None
        raise RuntimeError(tr('反馈服务返回 HTTP {value0}。', value0=exc.code)) from None
    ident = report_id(reply)
    if type(reply.get("attachment_count")) is not int or reply["attachment_count"] != len(images):
        raise RuntimeError(tr('服务器未确认接收全部图片，不能确认附件已送达。'))
    return ident
