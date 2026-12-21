"""Author visibility controls authenticated by a developer account."""
import re
import tkinter as tk
from tkinter import ttk

from i18n import tr
from manager_ui import BG, MUTED, label
from package_format import safe_id
from shop_client import author_choices, author_request, identity_current, shop_identity, t


def open_author_mod(app, owner, refreshed, *, ident="", author=""):
    session = shop_identity(app)
    authors = author_choices(session, author)
    if not authors:
        raise ValueError(t("需要有作者权限的开发者账号。", "Sign in to a developer account with author access."))
    window = tk.Toplevel(owner)
    window.bind("<FocusIn>", lambda _event: window.destroy() if not identity_current(session) else None, add="+")
    window.title(tr("作者作品管理"))
    window.configure(bg=BG)
    window.geometry("600x360")
    window.minsize(460, 300)
    selected_id = tk.StringVar(window, value=ident)
    selected_author = tk.StringVar(window, value=next((a for a in authors if a.casefold() == author.casefold()), authors[0]))
    status = tk.StringVar(window, value=t("先读取作品，再更改作者状态。", "Read the work before changing author visibility."))
    state = None
    label(window, tr("Mod ID（可查询自己的已下架作品）"), bold=True).pack(anchor="w", padx=16, pady=(14, 4))
    ttk.Entry(window, textvariable=selected_id).pack(fill="x", padx=16)
    label(window, t("账号的作者身份", "Account author identity")).pack(anchor="w", padx=16, pady=(10, 3))
    ttk.Combobox(window, textvariable=selected_author, values=authors,
                 state="readonly").pack(fill="x", padx=16)
    notice = label(window, textvariable=status, color=MUTED, wraplength=550, justify="left")
    notice.pack(fill="both", expand=True, padx=16, pady=12)
    notice.bind("<Configure>", lambda event: notice.configure(wraplength=max(100, event.width - 4)))
    actions = tk.Frame(window, bg=BG)
    actions.pack(fill="x", padx=16, pady=(0, 14))

    def busy(active):
        read.state(["disabled" if active else "!disabled"])
        change.state(["disabled" if active or state is None else "!disabled"])

    def show(item, message, identity, publisher):
        nonlocal state
        if not window.winfo_exists():
            return
        if not identity_current(session):
            window.destroy()
            return
        package = item.get("package") if isinstance(item, dict) else None
        if (not isinstance(item, dict) or any(type(item.get(field)) is not bool for field in
                ("listed", "admin_listed", "effective_listed")) or type(item.get("revision")) is not int
                or not isinstance(package, dict) or str(package.get("id", "")).casefold() != identity.casefold()
                or not isinstance(package.get("sha256"), str) or not re.fullmatch("[a-f0-9]{64}", package["sha256"])):
            state = None
            status.set(tr("作者管理响应无效。"))
            busy(False)
            return
        state = {**item, "queried_id": identity, "queried_author": publisher}
        status.set(tr("{message}\n作者状态：{author}\n管理员状态：{admin}\n商店有效状态：{effective}",
                      message=message, author=tr("已上架") if item["listed"] else tr("已下架"),
                      admin=tr("已上架") if item["admin_listed"] else tr("已下架"),
                      effective=tr("可见并可下载") if item["effective_listed"] else tr("已隐藏")))
        change.configure(text=tr("作者下架") if item["listed"] else tr("作者恢复"))
        busy(False)

    def failed(message):
        if window.winfo_exists():
            status.set(message)
            busy(False)

    def request(identity, publisher, changes=None):
        try:
            return author_request(session, identity, publisher, changes)
        except RuntimeError as exc:
            if getattr(exc, "status", None) == 404:
                raise RuntimeError(tr("当前服务不支持作者管理，或作品不存在。")) from None
            raise

    def query():
        nonlocal state
        state = None
        identity = selected_id.get().strip()
        publisher = selected_author.get()
        if not safe_id(identity):
            status.set(tr("Mod ID 无效"))
            change.state(["disabled"])
            return
        if publisher not in authors:
            status.set(t("当前账号没有此作者的作品权限。", "This account does not own the package author."))
            change.state(["disabled"])
            return
        busy(True)
        status.set(tr("正在验证作者身份…"))
        app.later(lambda: request(identity, publisher),
                  lambda item: show(item, t("已读取作品。", "Work loaded."), identity, publisher), failed)

    def save():
        if state is None:
            return
        identity, publisher = state["queried_id"], state["queried_author"]
        if identity != selected_id.get().strip() or publisher != selected_author.get():
            query()
            return
        changes = {"expected_revision": state["revision"],
                   "expected_sha256": state["package"]["sha256"], "listed": not state["listed"]}
        busy(True)

        def update():
            try:
                return request(identity, publisher, changes), tr("作者状态已保存。")
            except RuntimeError as exc:
                if getattr(exc, "status", None) != 409:
                    raise
                return request(identity, publisher), tr("作品已变化，已重新读取。请核对后再提交。")

        def done(result):
            show(result[0], result[1], identity, publisher)
            if identity_current(session):
                refreshed()

        app.later(update, done, failed)

    read = ttk.Button(actions, text=tr("读取作品"), command=query)
    read.pack(side="left")
    change = ttk.Button(actions, text=tr("作者下架"), command=save)
    change.pack(side="right")
    change.state(["disabled"])
    return window
