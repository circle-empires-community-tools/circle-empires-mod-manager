"""Display metadata maintenance using a developer account and CAS."""
import re
import tkinter as tk
from tkinter import ttk

from manager_ui import BG, MUTED, label
from manager_upload import MetadataFields, fetch_tags, t
from package_format import safe_id
from shop_client import author_choices, author_request, identity_current, shop_identity


def open_author_details(app, owner, *, ident="", author="", refreshed=lambda: None):
    session = shop_identity(app)
    authors = author_choices(session, author)
    if not authors:
        raise ValueError(t("需要有作者权限的开发者账号。", "Sign in to a developer account with author access."))
    window = tk.Toplevel(owner)
    window.bind("<FocusIn>", lambda _event: window.destroy() if not identity_current(session) else None, add="+")
    window.title(t("作者作品资料", "Author metadata"))
    window.configure(bg=BG)
    window.geometry("740x740")
    window.minsize(540, 560)
    panel = tk.Frame(window, bg=BG, padx=16, pady=12)
    panel.pack(fill="both", expand=True)
    identity = tk.StringVar(window, value=ident)
    publisher = tk.StringVar(window, value=next((a for a in authors if a.casefold() == author.casefold()), authors[0]))
    label(panel, t("Mod ID", "Mod ID")).pack(anchor="w")
    ttk.Entry(panel, textvariable=identity).pack(fill="x")
    label(panel, t("账号的作者身份", "Account author identity")).pack(anchor="w", pady=(8, 0))
    ttk.Combobox(panel, textvariable=publisher, values=authors, state="readonly").pack(fill="x", pady=(3, 8))
    fields = MetadataFields(panel, {})
    status = tk.StringVar(window, value=t("先读取作品，再编辑展示资料。", "Read the work before editing its display metadata."))
    label(panel, textvariable=status, color=MUTED, wraplength=680).pack(fill="x")
    state = None
    generation = 0
    vocabulary = None

    def busy(active):
        read.state(["disabled" if active else "!disabled"])
        save.state(["disabled" if active or state is None or vocabulary is None else "!disabled"])

    def show(payload, queried_id, queried_publisher):
        nonlocal state
        package = payload.get("package") if isinstance(payload, dict) else None
        revision = payload.get("metadata_revision") if isinstance(payload, dict) else None
        if (not isinstance(package, dict) or package.get("id", "").casefold() != queried_id.casefold()
                or not isinstance(package.get("sha256"), str) or not re.fullmatch("[a-f0-9]{64}", package["sha256"])
                or type(revision) is not int):
            raise ValueError(t("作者资料响应无效", "Invalid author metadata response"))
        state = {"id": queried_id, "publisher": queried_publisher, "revision": revision, "sha256": package["sha256"]}
        authored = payload.get("author_metadata") or {}
        def original(field):
            value = authored.get(field) if isinstance(authored, dict) else None
            return package.get(field) if value is None else value
        fields.description.set(original("description") or "")
        fields.body.delete("1.0", "end")
        fields.body.insert("1.0", original("long_description") or "")
        fields.initial_tags = set(original("tags") or [])
        if vocabulary is not None:
            fields.set_tags(vocabulary)

    def query():
        nonlocal state, generation
        state = None
        generation += 1
        serial = generation
        ident, author = identity.get().strip(), publisher.get()
        if not safe_id(ident) or author not in authors:
            status.set(t("请填写有效的 Mod ID 并选择作者身份。", "Enter a valid Mod ID and select an author identity."))
            busy(False)
            return
        busy(True)
        status.set(t("正在验证发布身份…", "Verifying publisher…"))

        def done(payload):
            if not window.winfo_exists() or serial != generation:
                return
            if not identity_current(session):
                window.destroy()
                return
            try:
                show(payload, ident, author)
                status.set(t("发布身份已验证，可修改展示资料。", "Publisher verified. Display metadata can be edited."))
            except ValueError as exc:
                status.set(str(exc))
            busy(False)

        def failed(message):
            if window.winfo_exists() and serial == generation:
                status.set(str(message))
                busy(False)

        app.later(lambda: author_request(session, ident, author), done, failed)

    def submit():
        if state is None:
            return
        if state["id"] != identity.get().strip() or state["publisher"] != publisher.get():
            query()
            return
        try:
            changes = fields.value()
        except ValueError as exc:
            status.set(str(exc))
            return
        snapshot = dict(state)
        changes.update(expected_metadata_revision=snapshot["revision"], expected_sha256=snapshot["sha256"])
        busy(True)

        def work():
            try:
                return author_request(session, snapshot["id"], snapshot["publisher"], changes), False
            except RuntimeError as exc:
                if getattr(exc, "status", None) != 409:
                    raise
                return author_request(session, snapshot["id"], snapshot["publisher"]), True

        def done(result):
            if not window.winfo_exists():
                return
            if not identity_current(session):
                window.destroy()
                return
            try:
                show(result[0], snapshot["id"], snapshot["publisher"])
                status.set(t("作品已变化，已重读，请核对后重新保存。", "The work changed. Reloaded; review before saving again.") if result[1]
                           else t("作品展示资料已保存。", "Display metadata saved."))
                refreshed()
            except ValueError as exc:
                status.set(str(exc))
            busy(False)

        def failed(message):
            if window.winfo_exists():
                status.set(str(message))
                busy(False)

        app.later(work, done, failed)

    actions = tk.Frame(panel, bg=BG)
    actions.pack(fill="x", pady=(8, 0))
    read = ttk.Button(actions, text=t("读取作品", "Read work"), command=query)
    read.pack(side="left")
    save = ttk.Button(actions, text=t("保存展示资料", "Save metadata"), command=app.guard(submit))
    save.pack(side="right")
    busy(False)

    def ready(tags):
        nonlocal vocabulary
        if window.winfo_exists():
            vocabulary = tags
            fields.set_tags(tags)
            busy(False)

    def failed(message):
        if window.winfo_exists():
            status.set(t("标签读取失败：", "Could not load tags: ") + str(message))

    ttk.Button(actions, text=t("重试标签", "Retry tags"), command=lambda: fetch_tags(app, ready, failed)).pack(side="left", padx=8)
    fetch_tags(app, ready, failed)
    window.metadata_controls = {"fields": fields, "identity": identity, "publisher": publisher,
                                "query": query, "submit": submit, "status": status}
    return window
