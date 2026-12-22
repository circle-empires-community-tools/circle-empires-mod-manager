"""Shop maintenance UI for server-authorized administrators."""
import json
import os
import re
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from urllib.error import HTTPError
from urllib.request import Request

from account_client import AccountError, LEGACY_ADMIN_ORIGIN
from core import RESOURCE, ServerOperationError, Service, read_json
from manager_ui import BG, MUTED, label
from package_format import safe_id
from i18n import get_language, tr


ADMIN_ORIGIN = LEGACY_ADMIN_ORIGIN
TOKEN_ENV = "CE2_SHOP_ADMIN_TOKEN"
MAX_ADMIN_RESPONSE = 1024 * 1024


class Conflict(RuntimeError):
    pass


def _text(zh, en):
    return en if get_language() == "en" else zh


class ShopAdmin:
    def __init__(self, service, token=None, *, account_client=None, account_id=None):
        self.service = service
        self.token = token
        self.account_client = account_client
        self.account_id = account_id

    @classmethod
    def for_account(cls, service, account_client):
        identity, _ = account_client.authorization_for(service, role="admin")
        if identity is None:
            return None
        return cls(service, account_client=account_client, account_id=identity["account_id"])

    def authorization(self):
        if self.account_client is not None:
            _, headers = self.account_client.authorization_for(self.service, role="admin", account_id=self.account_id)
            return headers
        return {"X-CE2-Shop-Admin": self.token} if self.token else {}

    @property
    def available(self):
        return bool(self.authorization())

    @classmethod
    def local(cls):
        path = RESOURCE / "service.json"
        base = read_json(path).get("base", "") if path.is_file() else ""
        if not ADMIN_ORIGIN or base not in (ADMIN_ORIGIN, ADMIN_ORIGIN + "/"):
            # Avoid propagating a local administrator secret to any game process.
            try:
                del os.environ[TOKEN_ENV]
            except KeyError:
                pass
            return None
        token = os.environ.pop(TOKEN_ENV, "")
        if not re.fullmatch(r"[0-9a-f]{64}", token):
            return None
        return cls(Service(ADMIN_ORIGIN), token)

    def request(self, ident, changes=None):
        if not isinstance(ident, str) or not safe_id(ident):
            raise ValueError(_text("Mod ID 无效。", "Invalid Mod ID."))
        authorization = self.authorization()
        if not authorization:
            raise AccountError(401, "invalid_session")
        headers = {"Accept": "application/json", "Cache-Control": "no-store", **authorization}
        raw = None
        if changes is not None:
            headers["Content-Type"] = "application/json"
            raw = json.dumps(changes, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        request = Request(self.service.base + self.service.game_route("/ce2/v1/shop/admin/mods/" + ident),
                          headers=headers, data=raw, method="GET" if raw is None else "PATCH")
        try:
            with self.service.opener.open(request, timeout=9) as response:
                payload = response.read(MAX_ADMIN_RESPONSE + 1)
        except HTTPError as exc:
            exc.close()
            if exc.code == 401 and self.account_client is not None:
                self.account_client.reject_headers(self.service, authorization)
                raise AccountError(401, "invalid_session") from None
            if exc.code == 409:
                raise Conflict(_text("条目已变化，请重新检查内容后提交。", "The listing changed. Review it before submitting.")) from None
            raise ServerOperationError(_text(f"商店管理请求失败（HTTP {exc.code}）。",
                                             f"Shop administration failed (HTTP {exc.code})."), exc.code) from None
        if self.authorization() != authorization:
            raise AccountError(0, "session_changed")
        if len(payload) > MAX_ADMIN_RESPONSE:
            raise ValueError(_text("商店管理响应过大。", "The shop response exceeds the size limit."))
        item = json.loads(payload)
        if (type(item["revision"]) is not int or type(item["listed"]) is not bool or
                not re.fullmatch("[0-9a-f]{64}", item["package"]["sha256"])):
            raise ValueError(_text("商店管理响应无效。", "Invalid shop response."))
        if (any(field in item and type(item[field]) is not bool for field in
                ("author_listed", "effective_listed")) or
                "author_revision" in item and type(item["author_revision"]) is not int):
            raise ValueError(_text("商店管理响应无效。", "Invalid shop response."))
        return item

    def open(self, owner, selected_id, later, refreshed):
        if not self.available:
            raise AccountError(401, "invalid_session")
        ident = simpledialog.askstring(_text("商店管理", "Shop administration"),
                                       _text("输入 Mod ID。也可查询已下架的 Mod。", "Enter a Mod ID, including delisted Mods."),
                                       initialvalue=selected_id, parent=owner)
        if not ident:
            return
        ident = ident.strip()
        if not safe_id(ident):
            raise ValueError(_text("Mod ID 无效。", "Invalid Mod ID."))
        window = tk.Toplevel(owner)
        window.title(_text("管理商店条目", "Manage a shop listing"))
        window.configure(bg=BG)
        window.geometry("580x490")
        status = tk.StringVar(value=_text("正在读取…", "Loading…"))
        name = tk.StringVar()
        listed = tk.BooleanVar()
        author_listed = tk.BooleanVar()
        keep_name = tk.BooleanVar()
        keep_description = tk.BooleanVar()
        state = None
        label(window, ident, bold=True).pack(anchor="w", padx=16, pady=(14, 5))
        label(window, text=_text("展示名称", "Display name")).pack(anchor="w", padx=16)
        ttk.Entry(window, textvariable=name).pack(fill="x", padx=16, pady=(3, 2))
        ttk.Checkbutton(window, text=_text("使用发布时的名称", "Use the published name"), variable=keep_name).pack(anchor="w", padx=16)
        label(window, text=_text("展示简介", "Display description")).pack(anchor="w", padx=16, pady=(8, 2))
        description = tk.Text(window, height=5, wrap="word")
        description.pack(fill="both", expand=True, padx=16)
        ttk.Checkbutton(window, text=_text("使用发布时的简介", "Use the published description"), variable=keep_description).pack(anchor="w", padx=16)
        ttk.Checkbutton(window, text=tr("管理员上架"), variable=listed).pack(anchor="w", padx=16, pady=5)
        author_switch = ttk.Checkbutton(window, text=tr("作者上架（独立状态）"), variable=author_listed)
        author_switch.pack(anchor="w", padx=16, pady=(0, 5))
        effective = tk.StringVar()
        label(window, textvariable=effective, color=MUTED).pack(anchor="w", padx=16, pady=(0, 4))
        label(window, textvariable=status, color=MUTED, wraplength=520).pack(anchor="w", padx=16)

        def show(item, notice):
            nonlocal state
            if not window.winfo_exists():
                return
            state = item
            package = item["package"]
            name.set(package["name"])
            description.delete("1.0", "end")
            description.insert("1.0", package.get("description", ""))
            listed.set(item["listed"])
            supports_author = "author_listed" in item and "author_revision" in item
            author_listed.set(item.get("author_listed", True))
            author_switch.state(["!disabled" if supports_author else "disabled"])
            effective.set(tr("商店有效状态：{state}", state=(tr("可见并可下载") if item["effective_listed"] else tr("已隐藏")))
                          if "effective_listed" in item else tr("旧服务未提供作者状态。"))
            keep_name.set(item["overrides"]["name"] is None)
            keep_description.set(item["overrides"]["description"] is None)
            status.set(_text(f"修订 {item['revision']} · {notice}", f"Revision {item['revision']} · {notice}"))
            button.state(["!disabled"])

        def failed(message):
            if window.winfo_exists():
                status.set(message)
                if state is not None and self.available:
                    button.state(["!disabled"])

        def save():
            if state is None:
                return
            proposed_name = name.get().strip()
            proposed_description = description.get("1.0", "end-1c")
            if (not keep_name.get() and not 1 <= len(proposed_name) <= 80 or
                    not keep_description.get() and len(proposed_description) > 300):
                status.set(_text("名称须为 1–80 字符，简介最多 300 字符。",
                                 "Use 1–80 characters for the name and at most 300 for the description."))
                return
            if state["listed"] and not listed.get() and not messagebox.askyesno(
                _text("下架 Mod", "Delist Mod"),
                _text("下架后商店将隐藏此条目并停止提供新下载。确认下架？",
                      "Delisting hides this Mod and stops new downloads. Delist it?"), parent=window
            ):
                return
            changes = {
                "expected_revision": state["revision"], "expected_sha256": state["package"]["sha256"],
                "listed": listed.get(), "name": None if keep_name.get() else proposed_name,
                "description": None if keep_description.get() else proposed_description,
            }
            if "author_listed" in state and author_listed.get() != state["author_listed"]:
                changes.update(author_listed=author_listed.get(), expected_author_revision=state["author_revision"])
            prior = state
            button.state(["disabled"])

            def update():
                try:
                    return self.request(ident, changes), _text("已保存", "Saved")
                except Conflict:
                    latest = self.request(ident)
                    changed = [
                        label for label, changed in (
                            (_text("发布版本", "release"), latest["package"]["sha256"] != prior["package"]["sha256"]),
                            (_text("名称", "name"), latest["overrides"]["name"] != prior["overrides"]["name"]),
                            (_text("简介", "description"), latest["overrides"]["description"] != prior["overrides"]["description"]),
                            (_text("上架状态", "listing status"), latest["listed"] != prior["listed"]),
                            (tr("作者状态"), latest.get("author_listed") != prior.get("author_listed")),
                        ) if changed
                    ]
                    fields = _text("、", ", ").join(changed) or _text("修订号", "revision")
                    return latest, _text(f"已重新读取。请核对已变化的{fields}后再提交。",
                                         f"Reloaded after a change to {fields}. Review before submitting again.")


            def done(result):
                show(*result)
                refreshed()

            later(update, done, failed)

        button = ttk.Button(window, text=_text("保存修改", "Save changes"), command=save)
        button.pack(anchor="e", padx=16, pady=9)
        button.state(["disabled"])
        later(lambda: self.request(ident), lambda item: show(item, _text("已读取", "Loaded")), failed)
