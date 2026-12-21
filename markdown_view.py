"""Selectable, offline Markdown reading widgets. Author: ZiQi_Star."""
from __future__ import annotations

import re
import os
import tkinter as tk
from tkinter import font as tkfont, ttk
from urllib.parse import unquote, urlsplit
import webbrowser

import mistune

from i18n import get_language
from manager_ui import BORDER, FONT, MINT, MUTED, PANEL, TEXT


MAX_RENDER_BYTES = 128 * 1024
MAX_NODES = 12000
MAX_DEPTH = 40


def _t(zh, en):
    return en if get_language() == "en" else zh


def copy_text(widget, content):
    """Keep long Chinese text intact across Windows' native clipboard."""
    if os.name != "nt":
        widget.clipboard_clear()
        widget.clipboard_append(content)
        return
    import ctypes
    from ctypes import wintypes
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user.OpenClipboard.argtypes = [wintypes.HWND]
    user.OpenClipboard.restype = wintypes.BOOL
    user.EmptyClipboard.restype = wintypes.BOOL
    user.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user.SetClipboardData.restype = wintypes.HANDLE
    kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
    raw = content.encode("utf-16le", "replace") + b"\0\0"
    handle = kernel.GlobalAlloc(2, len(raw))
    if not handle:
        raise OSError("Clipboard allocation failed")
    opened = False
    try:
        pointer = kernel.GlobalLock(handle)
        if not pointer:
            raise OSError("Clipboard memory unavailable")
        ctypes.memmove(pointer, raw, len(raw))
        kernel.GlobalUnlock(handle)
        opened = bool(user.OpenClipboard(widget.winfo_id()))
        if not opened or not user.EmptyClipboard() or not user.SetClipboardData(13, handle):
            raise OSError("Clipboard is currently unavailable")
        handle = None  # Clipboard owns this allocation.
    finally:
        if opened:
            user.CloseClipboard()
        if handle:
            kernel.GlobalFree(handle)


def safe_external_url(value):
    """External navigation is a user's click, never a document-load side effect."""
    if not isinstance(value, str) or len(value) > 8192 or "\\" in value:
        return None
    decoded = unquote(value)
    if any(ord(char) < 32 or ord(char) == 127 for char in decoded):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return None
        parts.port  # Reject malformed port syntax before handing off to the OS.
    except ValueError:
        return None
    return value


def _slug(text):
    return re.sub(r"[^\w\- ]", "", text.casefold()).replace(" ", "-")


def _plain(nodes):
    return "".join(node.get("raw", "") if "raw" in node else _plain(node.get("children", [])) for node in nodes)


class MarkdownView(tk.Frame):
    """Tk-only Markdown reader with independent horizontal code/table viewports."""
    def __init__(self, parent, **kwargs):
        self.link_handler = kwargs.pop("link_handler", None)
        kwargs.setdefault("background", PANEL)
        super().__init__(parent, **kwargs)
        self.text = tk.Text(self, wrap="word", bg=PANEL, fg=TEXT, insertbackground=MINT,
                            selectbackground=BORDER, relief="flat", padx=16, pady=14,
                            font=(FONT, 11), spacing1=2, spacing3=3, cursor="xterm")
        bar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self.source = ""
        self._parts = []
        self._frames = []
        self._block_content = {}
        self._fonts = {}
        self._links = 0
        self.link_targets = {}
        self._anchors = {}
        self._press = None
        self._parser = mistune.create_markdown(renderer="ast", plugins=["table", "strikethrough"])
        self.text.bind("<Configure>", self._resize)
        self._selection_keys(self.text)
        self._configure_text(self.text)
        self.text.configure(state="disabled")

    def _selection_keys(self, widget):
        def select(_event):
            widget.tag_add("sel", "1.0", "end-1c")
            return "break"
        def copy(_event=None):
            ranges = widget.tag_ranges("sel")
            if ranges:
                copy_text(widget, self._selection(widget))
            return "break"
        widget.bind("<Control-a>", select)
        widget.bind("<Control-A>", select)
        widget.bind("<Control-c>", copy)
        widget.bind("<Control-C>", copy)
        widget.bind("<<Copy>>", copy)

    def _configure_text(self, text):
        text.tag_configure("quote", foreground=MUTED)
        text.tag_configure("inline-code", background="#24343f")
        text.tag_configure("rule", foreground=BORDER, spacing1=9, spacing3=9)
        text.tag_configure("gap", spacing1=0, spacing3=2)

    def _style(self, widget, styles):
        styles = tuple(sorted(set(styles)))
        if not styles:
            return ()
        tag = "style:" + ":".join(styles)
        if tag not in widget.tag_names():
            level = next((int(s[1:]) for s in styles if re.fullmatch("h[1-6]", s)), None)
            size = {1: 22, 2: 18, 3: 15, 4: 13, 5: 12, 6: 11}.get(level, 11)
            key = styles
            if key not in self._fonts:
                self._fonts[key] = tkfont.Font(self, family="Consolas" if "code" in styles else FONT,
                    size=size, weight="bold" if "strong" in styles or level else "normal",
                    slant="italic" if "emphasis" in styles else "roman",
                    overstrike="strikethrough" in styles)
            widget.tag_configure(tag, font=self._fonts[key])
        return (tag,)

    def _insert(self, text, styles=(), tags=(), widget=None):
        target = widget or self.text
        target.insert("end", text, (*self._style(target, styles), *tags))
        if target is self.text:
            self._parts.append(text)

    def _start(self, source):
        self.source = source if isinstance(source, str) else str(source)
        self.text.configure(state="normal")
        for frame in self._frames:
            frame.destroy()
        self._frames.clear()
        self._block_content.clear()
        self.text.delete("1.0", "end")
        for tag in self.text.tag_names():
            if tag.startswith("link:"):
                self.text.tag_delete(tag)
        self._parts, self._anchors = [], {}
        self._links = 0
        self._press = None
        self.link_targets.clear()

    def set_markdown(self, source):
        self._start(source)
        rendered = self.source.encode("utf-8", "replace")[:MAX_RENDER_BYTES].decode("utf-8", "ignore")
        try:
            nodes = self._parser(rendered)
            remaining, stack = MAX_NODES, [(nodes, 0)]
            while stack:
                current, depth = stack.pop()
                remaining -= len(current)
                if remaining < 0 or depth > MAX_DEPTH:
                    raise ValueError("Markdown render budget exceeded")
                stack.extend((node.get("children", []), depth + 1) for node in current if node.get("children"))
            self._blocks(nodes)
        except (ValueError, RecursionError):
            self._start(source)
            self._insert(rendered)
        if len(self.source.encode("utf-8", "replace")) > MAX_RENDER_BYTES:
            self._insert("\n" + _t("后续内容可通过原文查看。", "View the source for the remaining content."))
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)
        self._resize()

    def set_plaintext(self, source):
        self._start(source)
        self._insert(self.source[:MAX_RENDER_BYTES])
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)

    def set_code(self, source, language=""):
        self._start(source)
        self._block_view(self.source[:MAX_RENDER_BYTES], code=True)
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)
        self._resize()

    def _inline(self, nodes, styles=(), tags=(), widget=None):
        for node in nodes:
            kind = node["type"]
            children = node.get("children", [])
            if kind in {"strong", "emphasis", "strikethrough"}:
                self._inline(children, (*styles, kind), tags, widget)
            elif kind == "codespan":
                self._insert(node["raw"], (*styles, "code"), (*tags, "inline-code"), widget)
            elif kind == "link":
                target = node.get("attrs", {}).get("url", "")
                link = self._link_tag(widget or self.text, target)
                self._inline(children, styles, (*tags, link) if link else tags, widget)
            elif kind == "image":
                self._insert("[" + (_plain(children) or _t("图片", "Image")) + "]", styles, tags, widget)
            elif kind in {"softbreak", "linebreak"}:
                self._insert("\n", styles, tags, widget)
            elif children:
                self._inline(children, styles, tags, widget)
            else:
                self._insert(node.get("raw", ""), styles, tags, widget)

    def _link_tag(self, text, target):
        relative = (not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target) and not target.startswith(("/", "\\"))
                    and not any(ord(char) < 32 for char in target))
        if not target.startswith("#") and safe_external_url(target) is None and not (relative and self.link_handler):
            return None
        tag = "link:" + str(self._links)
        self._links += 1
        self.link_targets[(str(text), tag)] = target
        text.tag_configure(tag, foreground=MINT, underline=True)
        text.tag_bind(tag, "<Enter>", lambda _e: text.configure(cursor="hand2"))
        text.tag_bind(tag, "<Leave>", lambda _e: text.configure(cursor="xterm"))
        def press(event):
            self._press = (text, event.x, event.y)
        def release(event):
            before, self._press = self._press, None
            if before is None or before[0] is not text or abs(event.x - before[1]) + abs(event.y - before[2]) > 4:
                return
            if text.tag_ranges("sel"):
                return
            if target.startswith("#"):
                self.see_anchor(unquote(target[1:]))
            elif relative:
                self.link_handler(target)
            else:
                webbrowser.open(safe_external_url(target), new=2)
        text.tag_bind(tag, "<ButtonPress-1>", press)
        text.tag_bind(tag, "<ButtonRelease-1>", release)
        return tag

    def _blocks(self, nodes, depth=0, quoted=False):
        indent = "indent:" + str(depth) + (":quote" if quoted else "")
        self.text.tag_configure(indent, lmargin1=depth * 22, lmargin2=depth * 22 + (18 if depth else 0))
        tags = (indent, "quote") if quoted else (indent,)
        for node in nodes:
            kind, children = node["type"], node.get("children", [])
            if kind == "heading":
                title = _plain(children)
                slug = _slug(title)
                unique, suffix = slug, 1
                while unique in self._anchors:
                    unique, suffix = slug + "-" + str(suffix), suffix + 1
                self._anchors[unique] = self.text.index("end-1c")
                self._inline(children, ("h" + str(node["attrs"]["level"]),), tags)
                self._insert("\n\n", tags=tags)
            elif kind in {"paragraph", "block_text"}:
                self._inline(children, tags=tags)
                self._insert("\n\n" if kind == "paragraph" else "\n", tags=tags)
            elif kind == "list":
                attrs = node.get("attrs", {})
                number = attrs.get("start", 1)
                for item in children:
                    bullet = str(number) + ". " if attrs.get("ordered") else "• "
                    self._insert(bullet, tags=tags)
                    self._blocks(item.get("children", []), depth + 1, quoted)
                    number += 1
                self._insert("\n")
            elif kind == "block_quote":
                self._blocks(children, depth + 1, True)
            elif kind == "block_code":
                self._block_view(node.get("raw", ""), code=True)
            elif kind == "table":
                self._table(node)
            elif kind == "thematic_break":
                self._insert("────────────────────────────────\n", tags=("rule",))
            elif kind == "blank_line":
                pass
            elif children:
                self._blocks(children, depth, quoted)
            else:
                self._insert(node.get("raw", "") + "\n", tags=tags)

    def _table(self, node):
        rows = []
        for group in node["children"]:
            if group["type"] == "table_head":
                rows.append(group["children"])
            else:
                rows.extend(row["children"] for row in group["children"])
        content = "\n".join("\t".join(_plain(cell.get("children", [])) for cell in row) for row in rows)
        block = self._block_view(content, code=False)
        measure = tkfont.Font(font=block.cget("font"))
        widths = [max(measure.measure(_plain(row[col].get("children", []))) for row in rows if col < len(row)) + 32
                  for col in range(max((len(row) for row in rows), default=0))]
        stops, distance = [], 0
        for width in widths:
            distance += max(80, width)
            stops.append(distance)
        block.configure(tabs=tuple(stops))
        block.configure(state="normal")
        block.delete("1.0", "end")
        for index, row in enumerate(rows):
            for col, cell in enumerate(row):
                self._inline(cell.get("children", []), ("strong",) if index == 0 else (), widget=block)
                if col < len(row) - 1:
                    self._insert("\t", widget=block)
            if index < len(rows) - 1:
                self._insert("\n", widget=block)
        block.configure(state="disabled")

    def _block_view(self, content, code=False):
        frame = tk.Frame(self.text, bg=BORDER, padx=1, pady=1)
        block = tk.Text(frame, height=max(1, min(16, len(content.rstrip("\n").split("\n")))), width=1,
                        wrap="none", bg="#142029", fg=TEXT, selectbackground=BORDER,
                        padx=10, pady=8, relief="flat", font=("Consolas" if code else FONT, 10))
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=block.xview)
        ybar = ttk.Scrollbar(frame, orient="vertical", command=block.yview)
        block.configure(xscrollcommand=xbar.set, yscrollcommand=ybar.set)
        frame.columnconfigure(0, weight=1)
        block.grid(row=0, column=0, sticky="nsew")
        if len(content.splitlines()) > 16:
            ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        self._configure_text(block)
        self._selection_keys(block)
        block.bind("<MouseWheel>", lambda event: self._scroll_block(event, block))
        block.bind("<Button-4>", lambda event: self._scroll_block(event, block, -1))
        block.bind("<Button-5>", lambda event: self._scroll_block(event, block, 1))
        block.insert("1.0", content)
        block.configure(state="disabled")
        self.text.window_create("end", window=frame, padx=2, pady=7)
        self._frames.append(frame)
        self._block_content[str(frame)] = block
        self._parts.append(content)
        self._insert("\n\n")
        return block

    def _scroll_block(self, event, block, step=None):
        if step is None:
            if not event.delta:
                return "break"
            step = -max(1, abs(int(event.delta / 120))) if event.delta > 0 else max(1, abs(int(event.delta / 120)))
        if event.state & 1:
            block.xview_scroll(step, "units")
        else:
            first, last = block.yview()
            if (step < 0 and first <= 0) or (step > 0 and last >= 0.999):
                self.text.yview_scroll(step * 3, "units")
            else:
                block.yview_scroll(step * 3, "units")
        return "break"

    def see_anchor(self, anchor):
        index = self._anchors.get(anchor)
        if index:
            self.text.see(index)
        return index is not None

    def _resize(self, _event=None):
        width = max(80, self.text.winfo_width() - 42)
        for frame in self._frames:
            frame.configure(width=width)
            frame.grid_propagate(False)
            block, xbar, ybar = frame.winfo_children()
            line_height = tkfont.Font(font=block.cget("font")).metrics("linespace")
            available = max(1, self.text.winfo_height() - 60)
            total = int(block.index("end-1c").split(".")[0])
            rows = max(1, min(16, total, available // max(1, line_height)))
            block.configure(height=rows)
            if total > rows:
                ybar.grid(row=0, column=1, sticky="ns")
            else:
                ybar.grid_remove()
            frame.configure(height=block.winfo_reqheight() + xbar.winfo_reqheight() + 2)

    def get_rendered_text(self):
        return "".join(self._parts)

    def _selection(self, widget):
        ranges = widget.tag_ranges("sel")
        if not ranges:
            return ""
        if widget is not self.text:
            return widget.get(ranges[0], ranges[1])
        pieces = []
        for kind, value, _index in widget.dump(ranges[0], ranges[1], text=True, window=True):
            if kind == "text":
                pieces.append(value)
            elif kind == "window" and value in self._block_content:
                pieces.append(self._block_content[value].get("1.0", "end-1c"))
        return "".join(pieces)

    def selected_text(self):
        focus = self.focus_get()
        widgets = [self.text, *self._block_content.values()]
        if focus in widgets:
            return self._selection(focus)
        return next((self._selection(widget) for widget in widgets if widget.tag_ranges("sel")), "")

    def copy_source(self):
        copy_text(self, self.source)

    def open_source(self):
        window = tk.Toplevel(self)
        window.title(_t("Markdown 原文", "Markdown source"))
        window.geometry("800x600")
        view = MarkdownView(window)
        view.pack(fill="both", expand=True)
        view.set_code(self.source)
        ttk.Button(window, text=_t("复制原文", "Copy source"), command=view.copy_source).pack(pady=8)
        return window
