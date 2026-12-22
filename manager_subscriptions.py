"""Tk subscription controller and bilingual UI. Developer: ZiQi_Star."""
from __future__ import annotations

from copy import deepcopy
import time
from urllib.parse import urlencode
import tkinter as tk
from tkinter import ttk, messagebox

from i18n import get_language
from dependency_rules import version_satisfies
from manager_ui import BG, PANEL, BORDER, TEXT, FONT, Switch, label
from package_format import version
from subscriptions import SubscriptionState, plan_subscription, profile_snapshot, apply_plan


def t(zh, en):
    return en if get_language() == "en" else zh


class Catalog:
    """One operation's cache; public package identity fields only."""
    def __init__(self, service, local=()):
        self.service, self.local = service, list(local)
        self.exact, self.latest_cache = {}, {}
        self.rule_pages = {}
        self.warnings = []

    def latest(self, ident):
        if ident not in self.latest_cache:
            rows = self.service.json("/ce2/v1/shop/mods?" + urlencode({"id": ident})).get("packages", [])
            matches = [row for row in rows if row.get("id") == ident]
            self.latest_cache[ident] = max(matches, key=lambda m: version(m["version"])) if matches else None
        return self.latest_cache[ident]

    def dependency(self, ref):
        if ref not in self.exact:
            rows = self.service.json("/ce2/v1/shop/packages?" + urlencode({"reference": ref})).get("packages", [])
            # An unavailable old exact version should not hide an available new
            # package of the same stable author/package identity.
            matches = rows
            if not matches:
                author, name, _ = ref.rsplit("-", 2)
                matches = [m for m in self.local if m.get("author") == author and
                           (m.get("package_name") or m.get("name")) == name]
            self.exact[ref] = matches[0] if matches else None
        exact = self.exact[ref]
        if not exact:
            return None
        latest = self.latest(exact["id"])
        return latest if latest and version(latest["version"]) >= version(exact["version"]) else exact

    def dependency_rule(self, rule):
        ident, wanted = rule["id"], rule["version_range"]
        local = sorted((row for row in self.local if row.get("id") == ident),
                       key=lambda row: version(row["version"]), reverse=True)
        local_match = next((row for row in local if version_satisfies(row["version"], wanted)), None)
        if local_match is not None:
            return local_match
        fallback = local[0] if local else None
        offset = 0
        for _ in range(100):
            key = ident, offset
            try:
                if key not in self.rule_pages:
                    query = urlencode({"id": ident, "offset": offset, "limit": 8})
                    self.rule_pages[key] = self.service.json("/ce2/v1/shop/packages?" + query, limit=1024 * 1024)
                page = self.rule_pages[key]
                rows = [row for row in page["packages"] if row.get("id") == ident]
                for row in sorted(rows, key=lambda item: version(item["version"]), reverse=True):
                    if fallback is None or version(row["version"]) > version(fallback["version"]):
                        fallback = row
                    if version_satisfies(row["version"], wanted):
                        return row
                next_offset = page.get("next_offset")
                if next_offset is None:
                    return fallback
                if type(next_offset) is not int or not offset < next_offset <= 99999:
                    raise ValueError("Invalid package pagination")
            except (OSError, RuntimeError, TypeError, ValueError, KeyError, AttributeError):
                self.warnings.append(t(f"{ident}：暂时无法查询前置版本。", f"{ident}: dependency versions are temporarily unavailable."))
                return fallback
            offset = next_offset
        self.warnings.append(t(f"{ident}：前置版本查询达到分页上限。", f"{ident}: dependency version lookup reached the page limit."))
        return fallback


class SubscriptionController:
    """Construct and call on Tk thread. later/download_mod marshal completion to Tk.

    root is the data directory, never the Tk root. poll() is cheap and performs no
    network request. auto_check() should be called at startup and every 5 minutes.
    """
    def __init__(self, app, root=None, *, running=None):
        self.app = app
        self.state = SubscriptionState(root if root is not None else app.store.root)
        self.running = running or self._running
        self.busy = False
        self.generation = 0
        self.pending = None
        self.last_message = ""
        self.last_warnings = []
        self.last_check = 0
        self.inflight_keys = set()
        self.updating_ids = set()
        self.queued_check = None
        self.closed = False
        self.active_check = False
        self.active_manual = False

    def _show_updates(self, identifiers=()):
        self.updating_ids = set(identifiers)
        callback = getattr(self.app, "set_updating_mods", None)
        if callback:
            callback(set(self.updating_ids))
        self._refresh_views()

    def _refresh_views(self):
        refresh = getattr(self.app, "refresh_mod_views", None)
        if refresh:
            refresh()

    def _finish(self):
        self.busy = False
        self.active_check = False
        self._show_updates()
        queued, self.queued_check = self.queued_check, None
        if queued is not None and not self.closed:
            self.check_all(manual=queued)

    def close(self):
        self.closed = True
        self._invalidate()

    def _running(self):
        from core import game_pids
        return bool(self.app.session or self.app.agent or game_pids())

    def _workspace(self):
        identity = getattr(self.app, "workspace_identity", None)
        return identity() if identity else None

    def _valid(self, token, workspace):
        if self.closed or token != self.generation:
            return False
        if workspace != self._workspace():
            self._invalidate()
            return False
        return True

    def notify(self, message):
        self.last_message = message
        if hasattr(self.app, "state"):
            self.app.state.set(message)
        self._refresh_views()

    def subscription_status(self, ident):
        row = self.state.mods.get(ident)
        if row is None:
            return t("未订阅", "Not subscribed")
        source = t("直接订阅", "Direct subscription") if row["direct"] else t("前置订阅", "Required subscription")
        return source + " · " + (t("自动更新", "Auto update") if self.state.enabled(ident) else t("自动更新已关", "Auto update off"))

    def cancel(self, ident):
        self.state.cancel(ident)
        self._invalidate()
        if ident in self.state.mods:
            self.notify(t("已取消直接订阅。其它 Mod 仍将此项作为前置跟踪。",
                          "Direct subscription cancelled. Other mods still track this dependency."))
        else:
            self.notify(t("已取消直接订阅。本地包与配置保留。",
                          "Direct subscription cancelled. Installed packages and profiles are retained."))

    def set_auto(self, enabled, ident=None):
        self.state.set_auto(enabled, ident)
        self._invalidate()

    def _invalidate(self, preserve_check=False):
        # Reuse the manager's pre-install generation check, so a cancelled
        # network response cannot reinstall a subsequently removed ZIP.
        if self.inflight_keys and hasattr(self.app, "invalidate_mod_downloads"):
            self.app.invalidate_mod_downloads(self.inflight_keys)
        retain_active = self.busy and self.active_check
        self.inflight_keys.clear()
        self.generation += 1
        self.pending = None
        self.busy = False
        retained = self.queued_check
        # A cloud projection in the same workspace replans an active check from
        # the new snapshot. Explicit manual intent survives automatic-off flags.
        if preserve_check:
            if retain_active:
                retained = bool(retained or self.active_manual)
        self.queued_check = retained if preserve_check else None
        self.active_check = False
        self._show_updates()

    def _preferred(self, state, packages):
        # A higher explicitly selected local version wins dependency resolution.
        preferred = {}
        for members in state.get("members", {}).values():
            for ident, number in members.items():
                entry = packages.get((ident, number))
                if entry and (ident not in preferred or version(number) > version(preferred[ident]["version"])):
                    preferred[ident] = entry[0]
        return preferred

    def _plan(self, requested=None, *, manual=False, multiplayer=False):
        # Capture all mutable local inputs before background planning.
        snapshot = deepcopy(self.app.store.state)
        packages = deepcopy(self.app.store.packages)
        intents = deepcopy(self.state.data)
        preferred = self._preferred(snapshot, packages)
        def work():
            catalog = Catalog(self.app.service, [m for m, _ in packages.values()])
            roots = []
            scan_warnings = []
            candidates = {}
            if requested is not None:
                roots = list(requested) if isinstance(requested, (list, tuple)) else [requested]
                candidates.update((item["id"], item) for item in roots)
            else:
                for ident, row in intents["mods"].items():
                    if not (row["direct"] or row["required_by"] or row.get("subscribed") or row.get("_awaiting_topology")):
                        continue
                    if not manual and not (intents["auto_update"] and row["auto_update"]):
                        continue
                    desired = row.get("version")
                    pinned = packages.get((ident, desired))
                    pending_exact = bool(desired and (not pinned or row.get("sha256") and pinned[0]["sha256"] != row["sha256"])
                                         and row.get("target_profile_ids"))
                    current = preferred.get(ident, row.get("metadata"))
                    try:
                        latest = catalog.latest(ident)
                    except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
                        scan_warnings.append(t(f"{ident}：检查更新失败，已保留原引用。", f"{ident}: update check failed; original reference retained.") + " " + str(exc))
                        latest = None
                    if pending_exact:
                        continue
                    if latest and (not current or version(latest["version"]) >= version(current["version"])):
                        current = latest
                    if current:
                        candidates[ident] = current
                        if row["direct"] and latest:
                            roots.append(current)
            # Auto-disabled or explicitly higher selected versions take priority.
            def lookup(ref):
                try:
                    candidate = catalog.dependency(ref)
                except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                    scan_warnings.append(t(f"{ref}：前置检查失败。", f"{ref}: dependency check failed."))
                    return None
                if candidate is None:
                    return None
                ident = candidate["id"]
                if ident in candidates:
                    return candidates[ident]
                current = preferred.get(ident)
                if not manual and intents["mods"].get(ident, {}).get("auto_update") is False:
                    return current or intents["mods"][ident].get("metadata") or candidate
                if current and version(current["version"]) > version(candidate["version"]):
                    return current
                return candidate
            def lookup_rule(rule):
                ident = rule["id"]
                if ident in candidates:
                    return candidates[ident]
                if not manual and intents["mods"].get(ident, {}).get("auto_update") is False:
                    cached = intents["mods"][ident].get("metadata")
                    if cached:
                        return cached
                return catalog.dependency_rule(rule)
            # A preferred version is authoritative for typed prerequisites.
            # Keep the existing exact-reference subscription lookup behavior.
            plan = plan_subscription(roots, lookup, preferred={**preferred, **candidates},
                                     lookup_rule=lookup_rule, typed_preferred={**preferred, **candidates},
                                     game_id=self.app.store.game_id, multiplayer=multiplayer)
            plan["refresh_only"] = requested is None
            if requested is None:
                for ident, candidate in candidates.items():
                    plan["packages"].setdefault(ident, candidate)
                plan["checked_subscriptions"] = list(candidates)
                incomplete = set(plan["unresolved"])
                plan["preserve_sources"] = list(incomplete | {
                    source for ident in incomplete for source in plan["required_by"].get(ident, [])
                })
            plan["scan_failures"] = scan_warnings
            plan["prior_subscriptions"] = intents["mods"]
            plan["warnings"] = list(dict.fromkeys([*plan["warnings"], *catalog.warnings, *scan_warnings]))
            return plan
        return work, profile_snapshot(snapshot)

    def subscribe_mod(self, item, owner=None, completed=None):
        return self._subscribe([item], owner, completed)

    def subscribe_map_requirements(self, items, owner=None, completed=None):
        return self._subscribe(items, owner, completed, multiplayer=True)

    def _subscribe(self, items, owner, completed, *, multiplayer=False):
        if self.busy:
            self.notify(t("订阅任务进行中", "Subscription operation in progress"))
            return
        self.busy = True
        self.active_check = False
        self.generation += 1
        token = self.generation
        workspace = self._workspace()
        profile = self.app.store.state["selected"]
        self.notify(t("正在检查订阅前置…", "Checking subscription dependencies…"))
        try:
            work, expected = self._plan(deepcopy(items), multiplayer=multiplayer)
        except Exception as exc:
            self._failed(str(exc), token)
            return

        def ready(plan):
            if not self._valid(token, workspace):
                return
            try:
                roots = set(plan["roots"])
                new_dependencies = [ident for ident in plan["packages"]
                                    if ident not in roots and roots.intersection(plan["required_by"].get(ident, ()))
                                    and ident not in self.state.mods]
                if new_dependencies:
                    rows = [f'{plan["packages"][ident].get("name", ident)}  {plan["packages"][ident]["version"]}'
                            for ident in new_dependencies]
                    detail = t("同时订阅以下所需前置？", "Also subscribe to these required dependencies?")
                    detail += "\n\n" + "\n".join(rows)
                    if plan["warnings"]:
                        detail += "\n\n" + t("兼容提示", "Compatibility warnings") + "\n" + "\n".join(plan["warnings"])
                    detail += "\n\n" + t(
                        "新配置成员保持未启用，可在订阅管理关闭自动更新。",
                        "New profile members stay disabled. You can turn off auto updates in Subscriptions.",
                    )
                    parent = owner if owner is not None and owner.winfo_exists() else self.app.root
                    confirmed = messagebox.askokcancel(t("确认订阅前置", "Confirm required subscriptions"), detail, parent=parent)
                    if not self._valid(token, workspace):
                        return
                    if not confirmed:
                        self.notify(t("已取消本次订阅", "Subscription cancelled"))
                        self._finish()
                        return
                self.state.accept(plan, profile)
                self.last_warnings = plan["warnings"]
                self.notify(t("正在准备已订阅 Mod…", "Preparing subscribed mods…"))
                self._download(plan, expected, profile, completed, token, workspace=workspace)
            except Exception as exc:
                self._failed(str(exc), token)
        self.app.later(work, ready, lambda message: self._failed(message, token)
                       if self._valid(token, workspace) else None)

    def auto_check(self, *, force=False):
        now = time.monotonic()
        if self.closed or self.busy or self.pending:
            return
        if not force and self.last_check and now - self.last_check < 300:
            return
        self.check_all()

    def check_all(self, manual=False):
        if self.closed:
            return
        if self.busy or self.pending:
            self.queued_check = bool(manual or self.queued_check)
            return
        if not self.state.mods or (not manual and not self.state.data["auto_update"]):
            if manual:
                self.notify(t("暂无已订阅 Mod", "No subscribed Mods"))
            self.last_check = time.monotonic()
            return
        self.last_check = time.monotonic()
        self.busy = True
        self.active_check = True
        self.active_manual = manual
        self.generation += 1
        token = self.generation
        workspace = self._workspace()
        work, expected = self._plan(manual=manual)
        self.notify(t("正在检查全部订阅…", "Checking all subscriptions…"))
        def ready(plan):
            if not self._valid(token, workspace):
                return
            try:
                self.state.accept(plan)
                allowed = {ident for ident in plan["packages"] if manual or self.state.enabled(ident)}
                self._download(plan, expected, None, None, token, allowed, workspace=workspace)
            except Exception as exc:
                self._failed(str(exc), token)
        self.app.later(work, ready, lambda message: self._failed(message, token)
                       if self._valid(token, workspace) else None)

    def _failed(self, message, token):
        if token != self.generation:
            return
        self.busy = False
        self.pending = None
        self._show_updates()
        self.notify(t("订阅更新失败，原配置保留：", "Subscription update failed; original profiles retained: ") + str(message))
        self._finish()

    def _download(self, plan, expected, profile, completed, token, allowed=None, *, workspace=None):
        if workspace is None:
            workspace = self._workspace()
        self.last_warnings = plan["warnings"]
        successful, failures, failed_ids = set(), [], set()
        rows = iter([meta for ident, meta in plan["packages"].items() if allowed is None or ident in allowed])
        def advance():
            if not self._valid(token, workspace):
                return
            meta = next(rows, None)
            while meta is not None:
                installed = self.app.store.packages.get((meta["id"], meta["version"]))
                if not installed or installed[0].get("sha256") != meta["sha256"]:
                    break
                successful.add(meta["id"])
                meta = next(rows, None)
            if meta is not None:
                key = meta["id"], meta["version"]
                self._show_updates(self.updating_ids | {meta["id"]})
                self.inflight_keys.add(key)
                def done():
                    if not self._valid(token, workspace):
                        return
                    installed = self.app.store.packages.get(key)
                    if not installed or any(installed[0].get(field) != meta.get(field)
                                            for field in ("id", "version", "sha256")):
                        failed(t("已下载候选身份不匹配", "Downloaded candidate identity mismatch"))
                        return
                    self.inflight_keys.discard(key)
                    successful.add(meta["id"])
                    advance()
                def failed(message):
                    if not self._valid(token, workspace):
                        return
                    self.inflight_keys.discard(key)
                    self._show_updates(self.updating_ids - {meta["id"]})
                    warning = f'{meta["id"]} {meta["version"]}: ' + t("下载失败，保留原引用：", "Download failed; original reference retained: ") + str(message)
                    failures.append(warning)
                    failed_ids.add(meta["id"])
                    plan["warnings"].append(warning)
                    advance()
                try:
                    self.app.download_mod(meta, done, failed)
                except Exception as exc:
                    failed(str(exc))
                return
            if failed_ids:
                try:
                    affected = self.state.preserve_failed_sources(plan, failed_ids)
                    successful.difference_update(affected)
                except Exception as exc:
                    self._failed(str(exc), token)
                    return
            if failures and not successful:
                self._failed("\n".join(failures), token)
                return
            plan["download_failures"] = failures
            # Failed IDs never reach apply_plan; download_mod still owns all
            # byte/hash/identity checks. Successful IDs are validated again by
            # apply_plan against the installed candidate metadata.
            self.pending = (plan, expected, profile, completed, token, successful, workspace)
            self.poll()
        advance()

    def poll(self):
        if not self.pending:
            if not self.busy and self.queued_check is not None:
                manual, self.queued_check = self.queued_check, None
                self.check_all(manual=manual)
            return
        if self.running():
            self._show_updates()
            self.notify(t("更新候选已准备；退出游戏和房间后应用", "Update candidates ready; waiting for game and room to exit"))
            return
        plan, expected, profile, completed, token, allowed, workspace = self.pending
        self.pending = None
        if not self._valid(token, workspace):
            return
        try:
            targets = {ident: row.get("target_profiles", []) for ident, row in self.state.mods.items()}
            sync = getattr(self.app, "sync", None)
            protected = sync.protected_members() if sync is not None else ()
            applied = apply_plan(self.app.store, plan, expected, initial_profile=profile, allowed_ids=allowed,
                                 targets=targets, protected=protected)
        except Exception as exc:
            self._failed(str(exc), token)
            return
        if not applied:
            self.notify(t("配置已更改，本次候选未应用；下次检查重新计划", "Profiles changed; candidates not applied. Next check will replan"))
            self._finish()
            return
        self.app.refresh()
        outcome = (t("订阅更新部分完成；失败项保留原引用并将在下次重试", "Subscriptions partly updated; failed references retained and will retry next check")
                   if plan.get("download_failures") else t("订阅更新完成；旧版本已保留", "Subscriptions updated; previous versions retained"))
        self.notify(outcome +
                    (t(" · 检查失败：", " · Check failed: ") + "\n".join(plan["scan_failures"])
                     if plan.get("scan_failures") else
                     t(" · 有兼容提示，请查看订阅管理", " · Compatibility warnings in Subscriptions") if plan["warnings"] else ""))
        if completed:
            try:
                completed()
            finally:
                self._finish()
        else:
            self._finish()


def controller(app):
    if not hasattr(app, "subscriptions"):
        app.subscriptions = SubscriptionController(app)
    return app.subscriptions


def open_subscriptions(app, owner=None, ident=""):
    ctl = controller(app)
    existing = getattr(app, "subscription_window", None)
    if existing and existing.winfo_exists():
        existing.subscription_controls["refresh_status"](ident)
        existing.lift()
        return existing
    window = app.subscription_window = tk.Toplevel(owner or app.root)
    window.title(t("订阅管理", "Subscriptions"))
    window.geometry("860x540")
    window.minsize(640, 380)
    window.configure(bg=BG)
    heading = ttk.Frame(window)
    heading.pack(fill="x", padx=12, pady=10)
    global_auto = Switch(heading, ctl.state.data["auto_update"], lambda: ctl.set_auto(not ctl.state.data["auto_update"]))
    global_auto.pack(side="left")
    label(heading, t("自动更新所有订阅", "Automatically update subscriptions")).pack(side="left", padx=8)
    columns = ("name", "version", "source", "auto")
    table = ttk.Frame(window)
    table.pack(fill="both", expand=True, padx=12)
    tree = ttk.Treeview(table, columns=columns, show="headings", selectmode="browse")
    scroll = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    for key, zh, en in (("name", "Mod", "Mod"), ("version", "已跟踪版本", "Tracked version"),
                        ("source", "订阅来源", "Required by"), ("auto", "自动更新", "Auto update")):
        tree.heading(key, text=t(zh, en))
        tree.column(key, width=180)
    scroll.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)
    notes = tk.Text(window, height=6, wrap="word", bg=PANEL, fg=TEXT, font=(FONT, 10),
                    selectbackground=BORDER, selectforeground=TEXT, relief="flat", highlightthickness=1,
                    highlightbackground=BORDER, highlightcolor=BORDER, padx=8, pady=6, state="disabled")
    notes.pack(fill="x", padx=12, pady=8)
    displayed_notes = None
    displayed_rows = {}

    def selected_key():
        selection = tree.selection()
        return selection[0] if selection else ""

    def update_actions(_event=None):
        row = ctl.state.mods.get(selected_key())
        toggle_button.state(["!disabled" if row else "disabled"])
        cancel_button.state(["!disabled" if row and row["direct"] else "disabled"])

    def refresh(target=""):
        nonlocal displayed_notes
        if not window.winfo_exists():
            return
        for key in displayed_rows.keys() - ctl.state.mods.keys():
            tree.delete(key)
            del displayed_rows[key]
        for key, row in ctl.state.mods.items():
            meta = row.get("metadata", {})
            sources = ([t("直接", "Direct")] if row["direct"] else []) + row["required_by"]
            values = (meta.get("name", key), meta.get("version", "—"), ", ".join(sources),
                      t("开", "On") if row["auto_update"] else t("关", "Off"))
            if key not in displayed_rows:
                tree.insert("", "end", iid=key, values=values)
            elif displayed_rows[key] != values:
                tree.item(key, values=values)
            displayed_rows[key] = values
        if target:
            if target in displayed_rows:
                tree.selection_set(target)
                tree.see(target)
            elif tree.selection():
                tree.selection_remove(*tree.selection())
        global_auto.set(ctl.state.data["auto_update"])
        current_notes = "\n".join([ctl.last_message, *ctl.last_warnings])
        if current_notes != displayed_notes:
            notes.configure(state="normal")
            notes.delete("1.0", "end")
            notes.insert("1.0", current_notes)
            notes.configure(state="disabled")
            displayed_notes = current_notes
        update_actions()

    def toggle():
        key = selected_key()
        row = ctl.state.mods.get(key)
        if row:
            ctl.set_auto(not row["auto_update"], key)

    def cancel():
        key = selected_key()
        row = ctl.state.mods.get(key)
        if row and row["direct"]:
            ctl.cancel(key)

    panel = ttk.Frame(window)
    panel.pack(fill="x", padx=12, pady=10)
    toggle_button = ttk.Button(panel, text=t("开关此项自动更新", "Toggle auto update"), command=app.guard(toggle))
    cancel_button = ttk.Button(panel, text=t("取消直接订阅", "Cancel direct subscription"), command=app.guard(cancel))
    for button in (toggle_button, cancel_button):
        button.pack(side="left", padx=4)
    for text, command in ((t("立即检查", "Check now"), lambda: ctl.check_all(manual=True)),
                          (t("刷新状态", "Refresh status"), refresh)):
        ttk.Button(panel, text=text, command=command).pack(side="left", padx=4)
    tree.bind("<<TreeviewSelect>>", update_actions)
    window.subscription_controls = {"refresh_status": refresh}
    refresh(ident)
    return window
