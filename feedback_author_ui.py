"""Explicit manual-feedback recipients and authenticated in-app inbox."""
import io
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from PIL import Image, ImageTk

from manager_feedback import MAX_IMAGE_BYTES, feedback_request
from manager_ui import BG, BORDER, MUTED, PANEL, ModList, label
from shop_client import identity_current, identity_request, local_time, message_id, message_identities, t


class RecipientSelector:
    def __init__(self, app, owner, report):
        self.app, self.report = app, report
        self.frame = tk.Frame(owner, bg=PANEL)
        self.frame.columnconfigure(0, weight=1)
        self.selected, self.available, self.mod_choices = {}, {}, {}
        self.serial, self.pending = 0, None
        label(self.frame, t("提醒作者（可搜索、多选）", "Notify authors (search and select)"),
              background=PANEL, bold=True).grid(row=0, column=0, columnspan=2, sticky="w")
        self.query = tk.StringVar(self.frame)
        self.combo = ttk.Combobox(self.frame, textvariable=self.query)
        self.combo.grid(row=1, column=0, sticky="ew", pady=5)
        self.add = ttk.Button(self.frame, text=t("添加", "Add"), command=self.choose)
        self.add.grid(row=1, column=1, padx=(6, 0))
        self.picks = tk.Frame(self.frame, bg=PANEL)
        self.picks.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.mods = tk.Frame(self.frame, bg=PANEL)
        self.mods.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.notice = tk.StringVar(self.frame)
        self.hint = label(self.frame, textvariable=self.notice, background=PANEL, color=MUTED, justify="left")
        self.hint.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(2, 7))
        self.hint.bind("<Configure>", lambda event: self.hint.configure(wraplength=max(100, event.width - 4)))
        self.combo.bind("<KeyRelease>", self.queue_search)
        self.combo.bind("<<ComboboxSelected>>", lambda event: self.choose())
        self.redraw()
        if not getattr(app, "probe", False):
            self.search()

    def queue_search(self, _event=None):
        if self.pending is not None:
            self.frame.after_cancel(self.pending)
        self.pending = self.frame.after(300, self.search)

    def search(self):
        self.pending = None
        self.serial += 1
        serial = self.serial
        term = self.query.get().strip()[:100]

        def done(payload):
            if not self.frame.winfo_exists() or serial != self.serial:
                return
            authors = payload.get("authors", []) if isinstance(payload, dict) else []
            self.available = {}
            for item in authors[:100]:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("name"), str):
                    continue
                self.available[item["name"]] = item
            self.combo.configure(values=tuple(self.available))

        def failed(_message):
            if self.frame.winfo_exists() and serial == self.serial:
                self.notice.set(t("作者目录暂不可用；仍可提交给维护者。", "The author directory is unavailable; you can still send feedback to the maintainer."))

        self.app.later(lambda: self.app.service.json("/ce2/v1/shop/authors?" + urlencode({"q": term})), done, failed)

    def choose(self):
        item = self.available.get(self.query.get())
        if item is None:
            self.notice.set(t("请从搜索结果中选择作者。", "Choose an author from the search results."))
            return
        if item["id"] not in self.selected and len(self.selected) >= 8:
            self.notice.set(t("最多选择 8 位作者。", "Select up to 8 authors."))
            return
        self.selected[item["id"]] = item
        self.query.set("")
        self.redraw()

    def redraw(self):
        for child in self.picks.winfo_children():
            child.destroy()
        for ident, item in self.selected.items():
            short = item["name"] if len(item["name"]) <= 28 else item["name"][:27] + "…"
            ttk.Button(self.picks, text=short + " ×", command=lambda key=ident: self.remove(key)).pack(anchor="w", pady=2)
        allowed = {ident for item in self.selected.values() for ident in (item.get("mod_ids") or []) if isinstance(ident, str)}
        present = {item["id"]: item for item in self.report.get("mod_state", [])
                   if isinstance(item, dict) and item.get("id") in allowed}
        self.mod_choices = {ident: self.mod_choices.get(ident, tk.BooleanVar(self.frame, value=False)) for ident in present}
        for child in self.mods.winfo_children():
            child.destroy()
        if present:
            label(self.mods, t("相关 Mod（可选）", "Related Mods (optional)"), background=PANEL).pack(anchor="w", pady=(5, 2))
        for ident, item in present.items():
            package = self.app.store.packages.get((ident, item.get("version")))
            name = package[0].get("label", ident) if package else ident
            short = name if len(name) <= 24 else name[:23] + "…"
            ttk.Checkbutton(self.mods, text=short, variable=self.mod_choices[ident]).pack(anchor="w")
        names = "、".join(item["name"] for item in self.selected.values())
        self.notice.set(t("维护者可查看完整反馈。", "The maintainer can view the complete feedback.") + (
            t("所选作者仅能查看描述、其相关 Mod 状态及你附加的图片：", "Selected authors can view the description, their related Mod status, and your attached images: ") + names
            if names else t("未选作者时仅由维护者处理。", "Without a selected author, only the maintainer receives it.")))

    def remove(self, ident):
        self.selected.pop(ident, None)
        self.redraw()

    def values(self):
        return {"recipient_ids": sorted(self.selected),
                "related_mod_ids": sorted(ident for ident, variable in self.mod_choices.items() if variable.get())}

    def enabled(self, active):
        self.combo.configure(state="normal" if active else "disabled")
        self.add.state(["!disabled" if active else "disabled"])
        for child in self.picks.winfo_children():
            child.state(["!disabled" if active else "disabled"])
        for child in self.mods.winfo_children():
            if isinstance(child, ttk.Checkbutton):
                child.state(["!disabled" if active else "disabled"])


def submit_manual_feedback(service, report, images=()):
    if not service.base:
        raise RuntimeError(t("反馈服务地址尚未配置。", "The feedback service is not configured."))
    route = service.game_route("/ce2/v1/feedback")
    if images:
        media_type, body = feedback_request(report, images)
        operation = Request(service.base + route, data=body, method="POST", headers={
            "Content-Type": media_type, "Content-Length": str(len(body)), "Accept": "application/json"})
        try:
            with service.opener.open(operation, timeout=45) as response:
                raw = response.read(16 * 1024 + 1)
        except HTTPError as exc:
            raise RuntimeError(t("反馈服务返回 HTTP {code}，附件未确认接收。", "Feedback returned HTTP {code}; attachments were not confirmed.").format(code=exc.code)) from None
        if len(raw) > 16 * 1024:
            raise ValueError(t("反馈回执超过大小限制。", "The feedback receipt is too large."))
        reply = json.loads(raw)
    else:
        reply = service.json(route, data=report)
    ident = message_id(reply.get("id") if isinstance(reply, dict) else None)
    if (type(reply.get("attachment_count")) is not int or type(reply.get("recipient_count")) is not int or
            reply["attachment_count"] != len(images) or reply["recipient_count"] != len(report.get("recipient_ids", []))):
        raise ValueError(t("反馈回执未确认全部接收者及附件。", "The receipt did not confirm all recipients and attachments."))
    return ident


def detail_text(app, payload):
    lines = [str(payload.get("description", "")), "",
             t("管理器版本：", "Manager version: ") + str(payload.get("manager", "—")),
             t("游戏版本：", "Game version: ") + str(payload.get("game", "—"))]
    mods = payload.get("mod_state")
    if isinstance(mods, list) and mods:
        lines.extend(("", t("相关 Mod 状态", "Related Mod status")))
        packages = getattr(getattr(app, "store", None), "packages", {})
        for row in mods[:256]:
            if not isinstance(row, dict):
                continue
            ident, number = row.get("id", ""), row.get("version", "")
            local = packages.get((ident, number))
            name = local[0].get("label", ident) if local else ident
            loaded = {"loaded": t("已加载", "Loaded"), "not_loaded": t("未加载", "Not loaded")}.get(
                row.get("loaded"), t("加载状态未知", "Load state unknown"))
            lines.append(f"{name}  v{number} · {loaded}")
    events = payload.get("events")
    if isinstance(events, list):
        for row in events[-32:]:
            if isinstance(row, dict) and isinstance(row.get("stage_code"), str):
                message = t("启动失败阶段：", "Startup failure stage: ") + row["stage_code"]
                if type(row.get("winerror")) is int:
                    message += " · WinError " + str(row["winerror"])
                lines.extend(("", message))
    return "\n".join(lines)


def open_messages(app):
    existing = getattr(app, "messages_window", None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        return existing
    window = app.messages_window = tk.Toplevel(app.root)
    window.title(t("消息与反馈", "Messages and feedback"))
    window.configure(bg=BG)
    window.geometry("920x630")
    window.minsize(580, 380)
    identities = message_identities(app)
    top = tk.Frame(window, bg=BG)
    top.pack(fill="x", padx=14, pady=12)
    identity = tk.StringVar(window, value=identities[0]["label"] if identities else "")
    choice = ttk.Combobox(top, textvariable=identity, values=[item["label"] for item in identities], state="readonly", width=32)
    choice.pack(side="left")
    status = tk.StringVar(window, value="" if identities else t("请登录有反馈权限的账号。", "Sign in to an account with feedback access."))
    records, generation, offset, total = {}, 0, 0, 0
    image_windows, active_identity = [], None
    rows = app.list_table(window, (("date", t("收到时间", "Received"), 170),
                                   ("state", t("状态", "Status"), 70),
                                   ("description", t("问题描述", "Description"), 480)))
    text = tk.Text(window, height=9, wrap="word", bg=PANEL, fg="#edf4f2", state="disabled", relief="flat", padx=10, pady=8)
    text.pack(fill="both", expand=True, padx=14, pady=(8, 0))
    attachments = tk.Frame(window, bg=BG)
    attachments.pack(fill="x", padx=14, pady=7)
    note = label(window, textvariable=status, color=MUTED, justify="left")
    note.pack(fill="x", padx=14, pady=(0, 12))
    note.bind("<Configure>", lambda event: note.configure(wraplength=max(100, event.width - 4)))

    def selected_identity():
        return next((item for item in identities if item["label"] == identity.get() and identity_current(item)), None)

    def failed(message):
        if window.winfo_exists():
            status.set(message)

    def clear_detail():
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.configure(state="disabled")
        for child in attachments.winfo_children():
            child.destroy()

    def load(start=0):
        nonlocal generation, active_identity
        start = start if type(start) is int and start >= 0 else 0
        auth = selected_identity()
        if auth is None:
            return
        generation += 1
        serial = generation
        if active_identity is not auth:
            for popup in image_windows:
                if popup.winfo_exists():
                    popup.destroy()
            image_windows.clear()
        active_identity = auth
        rows.delete(*rows.get_children())
        records.clear()
        clear_detail()
        previous.state(["disabled"])
        following.state(["disabled"])
        status.set(t("正在读取消息…", "Loading messages…"))

        def done(payload):
            nonlocal offset, total
            if not window.winfo_exists() or serial != generation or auth is not selected_identity():
                return
            if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
                failed(t("消息响应无效。", "Invalid inbox response."))
                return
            rows.delete(*rows.get_children())
            records.clear()
            offset = start
            total = payload.get("total", 0)
            total = total if type(total) is int and total >= 0 else 0
            for item in payload["messages"][:100]:
                try:
                    ident = message_id(item["id"])
                except (KeyError, TypeError, ValueError):
                    continue
                records[ident] = item
                rows.insert("", "end", iid=ident, values=(local_time(item.get("created_at")),
                    t("未读", "Unread") if item.get("unread") else t("已读", "Read"), item.get("description_preview", "")))
            count = payload.get("unread", 0)
            app.message_unread = count if type(count) is int and count >= 0 else 0
            if hasattr(app, "update_message_button"):
                app.update_message_button()
            status.set(t("共 {total} 条，未读 {unread} 条。", "{total} messages, {unread} unread.").format(total=payload.get("total", len(records)), unread=app.message_unread))
            previous.state(["!disabled" if offset else "disabled"])
            following.state(["!disabled" if offset + 20 < total else "disabled"])
        app.later(lambda: identity_request(auth, "/ce2/v1/feedback/messages?" + urlencode({"offset": start, "limit": 20})), done, failed)

    def show_attachment(auth, ident, entry):
        index = entry.get("index")
        if (type(index) is not int or not 1 <= index <= 4 or auth is not selected_identity()
                or rows.selection() != (ident,)):
            return
        serial = generation
        route = f"/ce2/v1/feedback/messages/{ident}/attachments/{index}"

        def display(raw):
            if (not window.winfo_exists() or serial != generation or auth is not selected_identity()
                    or rows.selection() != (ident,)):
                return
            with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG")) as source:
                if source.width > 8192 or source.height > 8192 or source.width * source.height > 32_000_000:
                    raise ValueError(t("图片尺寸超过显示限制。", "The image dimensions exceed the display limit."))
                source.load()
                image = source.copy()
            popup = tk.Toplevel(window)
            image_windows.append(popup)
            popup.title(t("反馈图片", "Feedback image"))
            popup.configure(bg=BG)
            image.thumbnail((1000, 720))
            photo = ImageTk.PhotoImage(image, master=popup)
            view = tk.Label(popup, image=photo, bg=BG)
            view.image = photo
            view.pack(padx=10, pady=10)
            def save():
                extension = ".png" if raw.startswith(b"\x89PNG") else ".jpg"
                target = filedialog.asksaveasfilename(parent=popup, initialfile="feedback-image" + extension,
                    defaultextension=extension, filetypes=(("PNG / JPEG", "*.png *.jpg *.jpeg"),))
                if target:
                    from core import atomic
                    atomic(Path(target), raw)
            ttk.Button(popup, text=t("另存为…", "Save as…"), command=app.guard(save)).pack(pady=(0, 10))
        def attachment_failed(message):
            if window.winfo_exists() and serial == generation and auth is selected_identity():
                failed(message)
        app.later(lambda: identity_request(auth, route, limit=MAX_IMAGE_BYTES, binary=True), display, attachment_failed)

    def select(_event=None):
        nonlocal generation
        picked = rows.selection()
        auth = selected_identity()
        if not picked or auth is None:
            return
        generation += 1
        clear_detail()
        ident, serial = picked[0], generation
        def done(payload):
            if (not window.winfo_exists() or serial != generation or rows.selection() != (ident,)
                    or auth is not selected_identity()):
                return
            if not isinstance(payload, dict):
                return
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("1.0", detail_text(app, payload))
            text.configure(state="disabled")
            for child in attachments.winfo_children():
                child.destroy()
            for entry in payload.get("attachments", [])[:4]:
                if isinstance(entry, dict) and type(entry.get("index")) is int and 1 <= entry["index"] <= 4:
                    ttk.Button(attachments, text=t("查看图片 {n}", "View image {n}").format(n=entry["index"]),
                        command=lambda item=entry: show_attachment(auth, ident, item)).pack(side="left", padx=(0, 6))
            def read_done(_payload):
                if window.winfo_exists() and serial == generation and auth is selected_identity() and rows.exists(ident):
                    if records[ident].get("unread"):
                        records[ident]["unread"] = False
                        app.message_unread = max(0, getattr(app, "message_unread", 0) - 1)
                        if hasattr(app, "update_message_button"):
                            app.update_message_button()
                    rows.set(ident, "state", t("已读", "Read"))
            app.later(lambda: identity_request(auth, f"/ce2/v1/feedback/messages/{ident}/read", data={"read": True}), read_done, failed)
        app.later(lambda: identity_request(auth, f"/ce2/v1/feedback/messages/{ident}", limit=512 * 1024), done, failed)
    ttk.Button(top, text=t("刷新", "Refresh"), command=load).pack(side="left", padx=7)
    previous = ttk.Button(top, text=t("上一页", "Previous"), command=lambda: load(max(0, offset - 20)))
    following = ttk.Button(top, text=t("下一页", "Next"), command=lambda: load(offset + 20))
    previous.pack(side="left", padx=(0, 5))
    following.pack(side="left")
    previous.state(["disabled"])
    following.state(["disabled"])
    choice.bind("<<ComboboxSelected>>", load)
    rows.bind("<<TreeviewSelect>>", select)
    if identities:
        load()
    return window
