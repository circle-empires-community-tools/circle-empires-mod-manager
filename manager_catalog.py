"""Shop UI independent of manager.py; all service work uses the app's scheduler."""
from urllib.parse import urlencode
import tkinter as tk
from tkinter import ttk

from app_version import DEVELOPER
from package_format import OFFICIAL_MODS
from i18n import display_mod
from load_scope import scoped_metadata
from manager_ui import BG, PANEL, TEXT, MUTED, ScopeBadge, label
from manager_upload import t, fetch_tags, readme_text, MAX_LONG_DESCRIPTION
from shop_client import author_choices, local_time, shop_identity
from markdown_view import MarkdownView


def scope_text(item):
    return {"local": t("本地加载", "Local"), "synchronized": t("联机同步", "Synchronized")}.get(
        item.get("load_scope"), t("范围待核实", "Scope unverified"))


def author_text(item):
    if item.get("game_id", "ce2") == "ce2" and item["id"] in OFFICIAL_MODS and item.get("author") == "Ziqi":
        return DEVELOPER
    return item.get("author") or t("待核实", "Unverified")


def open_details(app, owner, item):
    item = dict(item)
    window = tk.Toplevel(owner)
    window.title(t("Mod 详情", "Mod details"))
    window.configure(bg=BG)
    window.geometry("760x650")
    window.minsize(400, 350)
    head = tk.Frame(window, bg=BG)
    head.pack(fill="x", padx=14, pady=12)
    title = label(head, "", bold=True, size=13)
    title.pack(side="left")
    badge = ScopeBadge(head)
    badge.configure(bg=BG)
    badge.pack(side="left", padx=8)
    metadata = label(window, "", color=MUTED, justify="left", wraplength=710)
    metadata.pack(fill="x", padx=14)
    metadata.bind("<Configure>", lambda event: metadata.configure(wraplength=max(180, event.width - 4)))
    actions = tk.Frame(window, bg=BG)
    actions.pack(fill="x", padx=14, pady=(8, 0))
    view = MarkdownView(window)
    view.pack(fill="both", expand=True, padx=14, pady=12)
    ttk.Button(actions, text=t("复制原文", "Copy source"), command=view.copy_source).pack(side="right")
    ttk.Button(actions, text=t("查看原文", "View source"), command=view.open_source).pack(side="right", padx=6)
    local = app.store.packages.get((item["id"], item["version"]))
    fallback = readme_text(local[1] if local else None)

    def render(details, *, remote=False):
        details = display_mod(scoped_metadata(details))
        title.configure(text=(details.get("name") if remote else details.get("label")) or details.get("name", details["id"]))
        badge.set(details.get("load_scope"))
        dependencies = details.get("dependencies")
        dependency_text = (t("未知（尚无可靠前置资料）", "Unknown (no reliable dependency metadata)") if dependencies is None
                           else ", ".join(dependencies) if dependencies else t("无", "None"))
        lines = [f'{details["id"]}  v{details["version"]}  ·  {author_text(details)}',
                 t("简介：", "Summary: ") + (details.get("description") or "—"),
                 t("前置：", "Dependencies: ") + dependency_text,
                 t("发布时间（本地）：", "Published (local): ") + local_time(details.get("published_at")),
                 t("最后更新（本地）：", "Last updated (local): ") + local_time(details.get("updated_at")),
                 t("资料修改（本地）：", "Metadata updated (local): ") + local_time(details.get("metadata_updated_at")),
                 t("功能标签：", "Feature tags: ") + (", ".join(details.get("tags") or []) or "—")]
        if details.get("source_format") == "rivals_mod_json":
            lines.extend([t("原历史包 SHA-256：", "Original legacy ZIP SHA-256: ") + details["sha256"],
                          t("组合目标指纹：", "Composite target fingerprint: ") + ", ".join(details["target_core_fingerprints"]),
                          t("未核实的项目：", "Unverified fields: ") + ", ".join(details["requires_confirmation"])])
        metadata.configure(text="\n".join(lines))
        content = details.get("long_description") or fallback
        if content:
            view.set_markdown(content)
        else:
            view.set_plaintext(details.get("description") or t("暂无详细说明。", "No full description available."))

    render(item)
    route = "/ce2/v1/shop/packages?" + urlencode({"id": item["id"], "version": item["version"]})

    def loaded(payload):
        if not window.winfo_exists():
            return
        candidates = payload.get("packages") if isinstance(payload, dict) else None
        if not isinstance(candidates, list):
            return
        exact = next((entry for entry in candidates if isinstance(entry, dict) and
                      entry.get("id") == item["id"] and entry.get("version") == item["version"]
                      and entry.get("sha256") == item["sha256"]), None)
        if exact:
            render({**item, **exact}, remote=True)

    app.later(lambda: app.service.json(route), loaded, lambda _message: None)
    window.details_controls = {"title": title, "metadata": metadata, "body": view.text, "view": view}
    return window


def open_catalog(app):
    from manager_subscriptions import controller

    existing = getattr(app, "catalog_window", None)
    if existing and existing.winfo_exists():
        existing.catalog_controls["refresh_status"]()
        existing.lift()
        return existing
    ctl = controller(app)
    window = app.catalog_window = tk.Toplevel(app.root)
    window.title(t("Mod 商店", "Mod shop"))
    window.configure(bg=BG)
    window.geometry("1120x690")
    window.minsize(850, 520)
    toolbar = tk.Frame(window, bg=BG)
    toolbar.pack(fill="x", padx=14, pady=12)
    query = tk.StringVar(window)
    search = ttk.Entry(toolbar, textvariable=query)
    search.pack(side="left", fill="x", expand=True)
    filters = tk.Frame(window, bg=BG)
    filters.pack(fill="x", padx=14, pady=(0, 8))
    scope = tk.StringVar(window, value=t("全部范围", "All scopes"))
    scope_options = (t("全部范围", "All scopes"), t("本地加载", "Local"), t("联机同步", "Synchronized"), t("范围待核实", "Unverified"))
    scope_box = ttk.Combobox(filters, textvariable=scope, values=scope_options, state="readonly", width=16)
    scope_box.pack(side="left", padx=(0, 8))
    tag_caption = tk.StringVar(window, value=t("功能标签：全部", "Feature tags: all"))
    tag_button = ttk.Menubutton(filters, textvariable=tag_caption)
    tag_button.pack(side="left")
    tag_menu = tk.Menu(tag_button, tearoff=False)
    tag_button.configure(menu=tag_menu)
    tag_vars = {}
    management = tk.Frame(window, bg=BG)
    management.pack(fill="x", padx=14, pady=(0, 8))
    columns = (("name", t("名称", "Name"), 220), ("author", t("作者", "Author"), 125),
               ("version", t("版本", "Version"), 75), ("scope", t("运行范围", "Scope"), 105),
               ("published_at", t("发布时间", "Published"), 145), ("updated_at", t("最后更新", "Last updated"), 145),
               ("status", t("订阅 / 安装", "Subscription / install"), 140))
    rows = app.list_table(window, columns)
    selected_heading = tk.Frame(window, bg=BG)
    selected_heading.pack(fill="x", padx=14, pady=(8, 0))
    selected_name = label(selected_heading, "", bold=True)
    selected_name.pack(side="left")
    badge = ScopeBadge(selected_heading)
    badge.configure(bg=BG)
    badge.pack(side="left", padx=8)
    source_hint = label(selected_heading, "", color=MUTED, wraplength=560, justify="left")
    source_hint.pack(side="left", fill="x", expand=True)
    actions = tk.Frame(window, bg=BG)
    actions.pack(fill="x", padx=14, pady=8)
    notice = tk.StringVar(window)
    label(window, textvariable=notice, color=MUTED, wraplength=1000, justify="left").pack(fill="x", padx=14, pady=(0, 12))
    records = {}
    offset = total = generation = 0
    sorting, order = "updated_at", "desc"
    requested = False

    def selected():
        return records.get(rows.selection()[0]) if rows.selection() else None

    def installed(item):
        package = app.store.packages.get((item["id"], item["version"]))
        return package is not None and package[0]["sha256"] == item["sha256"]

    def status(item):
        subscription = ctl.state.mods.get(item["id"])
        if subscription is None:
            followed = t("未订阅", "Not subscribed")
        elif subscription["direct"]:
            followed = t("已订阅", "Subscribed")
        elif subscription["required_by"]:
            followed = t("前置订阅", "Required dependency")
        else:
            followed = t("同步订阅中", "Syncing subscription")
        return followed + " / " + (t("已安装", "Installed") if installed(item) else t("未安装", "Not installed"))

    def select(_event=None):
        item = selected()
        available = bool(item and installed(item))
        subscription = ctl.state.mods.get(item["id"]) if item else None
        direct = bool(subscription and subscription["direct"])
        can_subscribe = item is not None and (direct or (subscription is None and not ctl.busy))
        add.state(["!disabled" if available else "disabled"])
        subscribe.state(["!disabled" if can_subscribe else "disabled"])
        details.state(["!disabled" if item else "disabled"])
        options.state(["!disabled" if item else "disabled"])
        if direct:
            action = t("取消订阅", "Unsubscribe")
        elif subscription is not None:
            action = t("前置订阅", "Required dependency") if subscription["required_by"] else t("同步订阅中", "Syncing subscription")
        else:
            action = t("订阅", "Subscribe")
        subscribe.configure(text=action)
        required_by = subscription["required_by"] if subscription else []
        sources = [ctl.state.mods.get(ident, {}).get("metadata", {}).get("name") or ident for ident in required_by]
        source_hint.configure(text=t("由 {mods} 作为前置订阅", "Required by {mods}").format(mods=", ".join(sources)) if sources else "")
        selected_name.configure(text=item.get("name", "") if item else "")
        badge.set(item.get("load_scope") if item else None)
        if item:
            badge.pack(side="left", padx=8)
        else:
            badge.pack_forget()

    def mark_busy(active):
        nonlocal requested
        requested = active
        for button in (search_button, refresh_button):
            button.state(["disabled" if active else "!disabled"])
        previous.state(["disabled" if active or offset == 0 else "!disabled"])
        following.state(["disabled" if active or offset + 40 >= total else "!disabled"])

    def load(start=0):
        nonlocal generation
        generation += 1
        serial = generation
        update_rows()
        term = query.get().strip()[:100]
        tags = tuple(key for key, variable in tag_vars.items() if variable.get())
        selected_scope = ("", "local", "synchronized", "unverified")[scope_options.index(scope.get())]
        sort_key, direction = sorting, order
        mark_busy(True)
        notice.set(t("正在查询商店…", "Loading shop…"))

        def show(payload):
            nonlocal offset, total
            if not window.winfo_exists() or serial != generation:
                return
            items, count = payload
            selection = selected()
            keep = selection["id"] if selection else ""
            offset, total = start, count
            records.clear()
            rows.delete(*rows.get_children())
            for source in items:
                item = display_mod(scoped_metadata(source))
                ident = item["id"]
                records[ident] = item
                app.latest_remote[ident.casefold()] = item["version"]
                rows.insert("", "end", iid=ident, values=(item.get("name", ident), author_text(item),
                    item["version"], scope_text(item), local_time(item.get("published_at")), local_time(item.get("updated_at")), status(item)))
            if keep in records:
                rows.selection_set(keep)
                rows.see(keep)
            mark_busy(False)
            notice.set(t("共 {n} 个 Mod", "{n} Mods").format(n=total))
            select()

        def failed(message):
            if window.winfo_exists() and serial == generation:
                mark_busy(False)
                notice.set(t("刷新失败，已保留原结果：", "Refresh failed; previous results retained: ") + str(message))

        app.later(lambda: app.catalog_entries(term, start, tags=tags, scope=selected_scope,
                                             sort=sort_key, order=direction), show, failed)

    def explicit_search():
        if not requested:
            load()

    def headings():
        for key, title, _ in columns:
            rows.heading(key, text=title + ((" ↑" if order == "asc" else " ↓") if key == sorting else ""),
                         command=(lambda key=key: sort_by(key)) if key in {"name", "author", "version", "scope", "published_at", "updated_at"} else "")

    def sort_by(key):
        nonlocal sorting, order
        order = "asc" if sorting == key and order == "desc" else "desc" if sorting == key else "asc"
        sorting = key
        headings()
        load()

    def update_rows(*_args):
        if not window.winfo_exists():
            return
        for ident, item in records.items():
            rows.set(ident, "status", status(item))
        select()

    def subscribe_selected():
        item = selected()
        if item:
            subscription = ctl.state.mods.get(item["id"])
            if subscription and subscription["direct"]:
                ctl.cancel(item["id"])
            elif subscription is None and not ctl.busy:
                app.subscribe_mod(item, window, update_rows)

    def add_selected():
        item = selected()
        if item and installed(item):
            profile = app.store.state["selected"]
            app.store.add(profile, [(item["id"], item["version"])])
            app.refresh()
            notice.set(t("已加入当前配置：", "Added to profile: ") + profile)

    def managed_item():
        item = selected() or {}
        author = item.get("author") or ""
        if author.casefold() in {value.casefold() for value in author_choices(shop_identity(app), author)}:
            return item
        return {}

    def author_visibility():
        from author_mod import open_author_mod
        item = managed_item()
        open_author_mod(app, window, lambda: load(offset), ident=item.get("id", ""), author=item.get("author", ""))

    def author_details():
        from author_details import open_author_details
        item = managed_item()
        open_author_details(app, window, ident=item.get("id", ""), author=item.get("author", ""), refreshed=lambda: load(offset))

    search_button = ttk.Button(toolbar, text=t("搜索", "Search"), command=explicit_search)
    search_button.pack(side="left", padx=6)
    refresh_button = ttk.Button(toolbar, text=t("刷新", "Refresh"), command=lambda: load(offset) if not requested else None)
    refresh_button.pack(side="left")
    ttk.Button(toolbar, text=t("开发标准", "Development guide"), command=app.guard(app.open_standard)).pack(side="right")
    upload = ttk.Button(toolbar, text=t("上传 Mod", "Upload Mod"),
                        command=lambda: app.upload_mod(window, notice, upload, lambda ident: (query.set(ident), load())))
    upload.pack(side="right", padx=6)
    ttk.Button(management, text=t("卸载本地 Mod", "Uninstall local Mod"), command=app.guard(lambda: app.uninstall_local_mod(
        window, (selected() or {}).get("id", ""), update_rows))).pack(side="left")
    ttk.Button(management, text=t("订阅设置", "Subscriptions"), command=app.guard(lambda: app.open_subscriptions(window))).pack(side="left", padx=6)
    author_button = ttk.Button(management, text=t("作者上下架", "Author visibility"), command=app.guard(author_visibility))
    metadata_button = ttk.Button(management, text=t("维护作品资料", "Edit metadata"), command=app.guard(author_details))
    def open_admin():
        admin = app.shop_admin
        if admin and admin.available:
            admin.open(window, (selected() or {}).get("id", ""), app.later, lambda: load(offset))
    admin_button = ttk.Button(management, text=t("商店管理", "Shop administration"), command=app.guard(open_admin))

    def refresh_permissions(_event=None):
        session = shop_identity(app)
        admin = app.shop_admin
        access = bool(author_choices(session))
        for button, visible in ((author_button, access), (metadata_button, access),
                                (admin_button, bool(admin and admin.available))):
            if visible and not button.winfo_manager():
                button.pack(side="right", padx=4)
            elif not visible:
                button.pack_forget()
    window.bind("<FocusIn>", refresh_permissions, add="+")
    refresh_permissions()
    previous = ttk.Button(actions, text=t("上一页", "Previous"), command=lambda: load(max(0, offset - 40)))
    following = ttk.Button(actions, text=t("下一页", "Next"), command=lambda: load(offset + 40))
    previous.pack(side="left")
    following.pack(side="left", padx=6)
    add = ttk.Button(actions, text=t("添加到当前配置", "Add to profile"), command=app.guard(add_selected))
    add.pack(side="right")
    subscribe = ttk.Button(actions, text=t("订阅", "Subscribe"), style="Primary.TButton", command=app.guard(subscribe_selected))
    subscribe.pack(side="right", padx=6)
    details = ttk.Button(actions, text=t("详情", "Details"), command=app.guard(lambda: open_details(app, window, selected())))
    details.pack(side="right")
    options = ttk.Button(actions, text=t("更新选项", "Update options"), command=app.guard(lambda: app.open_subscriptions(window, selected()["id"])))
    options.pack(side="right", padx=6)
    rows.bind("<<TreeviewSelect>>", select)
    rows.bind("<Double-1>", lambda event: open_details(app, window, selected()) if selected() and rows.identify_region(event.x, event.y) == "cell" else None)
    search.bind("<Return>", lambda _: explicit_search())
    scope_box.bind("<<ComboboxSelected>>", lambda _: load())

    def tags_ready(tags):
        if not window.winfo_exists():
            return
        for item in tags:
            variable = tag_vars[item["id"]] = tk.BooleanVar(window)
            def changed():
                count = sum(v.get() for v in tag_vars.values())
                tag_caption.set(t("功能标签：", "Feature tags: ") + (str(count) if count else t("全部", "all")))
                load()
            tag_menu.add_checkbutton(label=item["en"] if t("zh", "en") == "en" else item["zh"], variable=variable, command=changed)

    fetch_tags(app, tags_ready, lambda message: notice.set(t("标签暂不可用：", "Tags unavailable: ") + str(message)) if window.winfo_exists() else None)
    headings()
    select()
    load()
    # Small inspection surface for isolated Tk integration checks, without real accounts.
    window.catalog_controls = {"rows": rows, "query": query, "scope": scope, "tags": tag_vars,
                               "load": load, "sort": sort_by, "notice": notice, "records": records,
                               "refresh_status": update_rows}
    return window
