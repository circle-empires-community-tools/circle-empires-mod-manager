"""Minimal portable path-failure metadata; raw details stay private on this PC."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import traceback
from uuid import uuid4

from diagnostics import HEX, path_failure_fields


METADATA = "path-failure.json"
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _read_object(path, limit=4096):
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_size > limit or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & REPARSE):
            return {}
        with path.open("rb") as stream:
            value = json.loads(stream.read(limit + 1))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def restore_failure(root):
    """Only the fixed recent runtime's exact random session can restore metadata."""
    root = Path(root)
    saved = _read_object(root / METADATA)
    session = saved.get("session")
    recent = _read_object(root / "recent-runtime.json", 512 * 1024)
    fields = path_failure_fields(saved)
    if (not isinstance(session, str) or not HEX.fullmatch(session)
            or recent.get("session") != session or not fields):
        return {}
    return {"session": session, **fields}


def clear_failure(root):
    """Start a new launch without attaching an old failure to the new session."""
    try:
        (Path(root) / METADATA).unlink(missing_ok=True)
    except OSError:
        pass


def save_failure(root, session, error):
    """Best effort: return metadata even if either local write is unavailable."""
    fields = path_failure_fields(error)
    if not fields or not isinstance(session, str) or not HEX.fullmatch(session):
        return {}, None
    root = Path(root)
    metadata = {"session": session, **fields}
    # The metadata contains no exception text, actual path or user identifiers.
    temporary = root / (".path-failure-" + uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(metadata, stream, separators=(",", ":"))
        os.replace(temporary, root / METADATA)
    except (OSError, ValueError):
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    # Python 3.13 applies a private DACL atomically on Windows for mode 0o700.
    # Never reuse an existing directory or fall back to inherited permissions.
    if os.name == "nt" and sys.version_info < (3, 13):
        return metadata, None
    directory = root / ("private-error-" + uuid4().hex)
    try:
        os.mkdir(directory, 0o700)
        target = directory / "details.txt"
        text = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        with target.open("x", encoding="utf-8", errors="replace") as stream:
            stream.write(text)
        return metadata, target
    except Exception:
        # Detail persistence must never hide or replace the original error.
        return metadata, None


def failure_recent(recent, metadata):
    """Attach one allowlisted event; never borrow events from another session."""
    if not metadata:
        return recent
    fields = path_failure_fields(metadata)
    session = metadata.get("session")
    if not fields or not isinstance(session, str) or not HEX.fullmatch(session):
        return recent
    result = dict(recent) if recent.get("session") == session else {"session": session}
    events = list(result.get("events", []))
    if not any(isinstance(event, dict) and event.get("code") == "launch_failed"
               and path_failure_fields(event) == fields for event in events):
        events.append({"code": "launch_failed", "transport": "none", **fields})
    result["events"] = events
    return result


def show_details(owner, path):
    """View the locally created file; no upload/export path is involved."""
    import tkinter as tk
    from tkinter import ttk
    from i18n import tr
    target = Path(path)
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
        raise OSError(tr("本机错误详情不可用。"))
    content = target.read_text(encoding="utf-8", errors="replace")
    window = tk.Toplevel(owner)
    window.title(tr("本机错误详情"))
    window.geometry("760x480")
    window.minsize(360, 240)
    window.columnconfigure(0, weight=1)
    window.rowconfigure(1, weight=1)
    ttk.Label(window, text=tr("这些完整错误仅保存在本机，不会随反馈上传。"), wraplength=700).grid(
        row=0, column=0, sticky="w", padx=12, pady=10)
    text = tk.Text(window, wrap="word", bg="#f2f6f8", fg="#172d38", padx=10, pady=8)
    scroll = ttk.Scrollbar(window, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    text.grid(row=1, column=0, sticky="nsew", padx=(12, 0), pady=(0, 12))
    scroll.grid(row=1, column=1, sticky="ns", padx=(0, 12), pady=(0, 12))
    text.insert("1.0", content)
    text.configure(state="disabled")
    return window
