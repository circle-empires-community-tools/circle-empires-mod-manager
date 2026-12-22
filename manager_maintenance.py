"""Account-scoped application and shared-Mod release console."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from core import package_meta
from maintenance_client import MaintenanceClient, MODS, PERMISSIONS, manager_metadata
from manager_ui import BG, MUTED, label
from shop_client import shop_identity, t


class MaintenanceWindow:
    def __init__(self, app, client, capabilities):
        self.app, self.client, self.capabilities = app, client, capabilities
        self.state = None
        self.busy = False
        self.window = tk.Toplevel(app.root)
        app.maintenance_window = self
        self.window.title(t("共同维护", "Shared maintenance"))
        self.window.configure(bg=BG, padx=16, pady=12)
        self.window.minsize(670, 400)
        self.actions = []
        self.notice = tk.StringVar(self.window, value="")
        label(self.window, t("共同维护发布", "Shared releases"), size=15, bold=True).pack(anchor="w")
        label(self.window, client.account["name"], color=MUTED).pack(anchor="w")
        if "manager_release" in capabilities["permissions"]:
            self._manager_panel()
        allowed = [mod for mod in MODS if "mod:" + mod in capabilities["permissions"]]
        if allowed:
            row = tk.Frame(self.window, bg=BG)
            row.pack(fill="x", pady=6)
            label(row, t("共同维护 Mod", "Shared Mod")).pack(side="left")
            self.mod = tk.StringVar(row, value=allowed[0])
            ttk.Combobox(row, textvariable=self.mod, values=allowed, state="readonly", width=27).pack(side="left", padx=5)
            self._button(row, t("发布 ZIP", "Publish ZIP"), self.publish_mod).pack(side="left")
            self._button(row, t("编辑资料", "Edit metadata"), self.edit_mod).pack(side="left", padx=5)
        if capabilities["owner"]:
            self._button(self.window, t("管理维护权限", "Manage permissions"), self.grants).pack(anchor="w", pady=5)
        if not capabilities["permissions"]:
            label(self.window, t("当前账号暂无共同维护权限。", "This account currently has no maintenance grants."),
                  color=MUTED).pack(anchor="w", pady=12)
        ttk.Label(self.window, textvariable=self.notice, wraplength=630).pack(fill="x", pady=6)
        if "manager_release" in capabilities["permissions"]:
            self.refresh()

    def exists(self):
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def _button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=self.app.guard(command))
        self.actions.append(button)
        return button

    def _run(self, work, done, failure=None):
        if self.busy:
            return
        self.busy = True
        if self.exists():
            self.notice.set(t("正在处理…", "Working…"))
            for button in self.actions:
                button.state(["disabled"])

        def finished(callback, value):
            self.busy = False
            if self.exists():
                for button in self.actions:
                    button.state(["!disabled"])
                callback(value)

        def failed(value):
            if failure:
                failure(value)
            else:
                self.notice.set(str(value))

        self.app.later(work, lambda value: finished(done, value), lambda value: finished(failed, value))

    def _manager_panel(self):
        self.current = tk.StringVar(self.window)
        ttk.Label(self.window, textvariable=self.current).pack(fill="x", pady=(8, 3))
        self.history = ttk.Treeview(self.window, columns=("revision", "version", "sha", "mirror"),
                                    show="headings", height=5, selectmode="browse")
        for key, title, width in (("revision", "Revision", 85), ("version", t("版本", "Version"), 85),
                                  ("sha", "SHA-256", 280), ("mirror", t("镜像", "Mirror"), 135)):
            self.history.heading(key, text=title)
            self.history.column(key, width=width, stretch=key == "sha")
        self.history.pack(fill="both", expand=True)
        row = tk.Frame(self.window, bg=BG)
        row.pack(fill="x", pady=5)
        self._button(row, t("刷新", "Refresh"), self.refresh).pack(side="left")
        self._button(row, t("发布管理器", "Publish manager"), self.publish_manager).pack(side="left", padx=4)
        self._button(row, t("重试镜像", "Retry mirror"), self.retry_mirror).pack(side="left", padx=4)
        if self.capabilities["owner"]:
            self._button(row, t("回退选中版本", "Roll back selected"), self.rollback).pack(side="left", padx=4)

    def refresh(self):
        def loaded(state):
            self.state = state
            self.history.delete(*self.history.get_children())
            current = state["current"]
            self.current.set(t("当前正式版本 ", "Current release ") + str(current.get("version", "—"))
                             + "  ·  revision " + str(state["revision"]) + "  ·  "
                             + t("历史最高版本 ", "Highest version ") + state["max_version"])
            for item in state["releases"]:
                self.history.insert("", "end", iid=str(item["revision"]), values=(
                    item["revision"], item["version"], item["sha256"][:24] + "…", item["mirror_status"]))
            self.notice.set(t("发布记录已刷新。", "Release history refreshed."))
        self._run(self.client.manager_state, loaded)

    def publish_manager(self):
        if self.state is None:
            return
        path = filedialog.askopenfilename(parent=self.window, filetypes=[("Windows EXE", "*.exe")])
        if not path:
            return
        dialog = tk.Toplevel(self.window)
        dialog.title(t("正式管理器发布", "Publish manager"))
        dialog.configure(bg=BG, padx=14, pady=12)
        version = tk.StringVar(dialog)
        commit = tk.StringVar(dialog)
        upload = tk.StringVar(dialog)
        for variable, text in ((version, t("版本号", "Version")),
                               (commit, t("公开源码 Git commit（镜像启用时必填）", "Public source commit (required for mirror)")),
                               (upload, t("暂存编号（继续上一次发布时填写）", "Upload ID (resume a previous publication)"))):
            label(dialog, text).pack(anchor="w", pady=(6, 1))
            ttk.Entry(dialog, textvariable=variable, width=64).pack(fill="x")
        label(dialog, t("更新说明（中英，最多 2000 字符）", "Release notes (Chinese and English, up to 2000 characters)")).pack(anchor="w")
        notes = tk.Text(dialog, height=8, width=60, wrap="word")
        notes.pack(fill="both", expand=True)

        def prepare():
            values = version.get().strip(), notes.get("1.0", "end-1c"), commit.get().strip(), upload.get().strip()
            dialog.destroy()
            def reviewed(metadata):
                description = (metadata["version"] + "\nSHA-256 " + metadata["sha256"] + "\n"
                               + str(metadata["size"]) + " bytes\n" + metadata["notes"])
                if not messagebox.askyesno(t("确认正式发布", "Confirm stable release"), description, parent=self.window):
                    self.notice.set(t("已取消。", "Cancelled."))
                    return
                active = {"upload_id": values[3]}
                def release():
                    return self.client.complete_release(Path(path), metadata, values[3] or None,
                                                       lambda ident: active.update(upload_id=ident))
                def failed(message):
                    self.notice.set(str(message) + "  " + active["upload_id"])
                self._run(release, self._released, failed)
            self._run(lambda: manager_metadata(path, values[0], values[1], self.state["revision"], values[2] or None), reviewed)

        ttk.Button(dialog, text=t("校验固定 EXE", "Validate fixed EXE"),
                   command=self.app.guard(prepare)).pack(anchor="e", pady=8)

    def _released(self, receipt):
        message = f'{receipt["version"]} · revision {receipt["revision"]}\nSHA-256 {receipt["sha256"]}\n{receipt["mirror_status"]}'
        messagebox.showinfo(t("正式发布回执", "Stable release receipt"), message, parent=self.window)
        self.refresh()

    def rollback(self):
        selected = self.history.selection()
        if not selected or self.state is None:
            return
        item = next((item for item in self.state["releases"] if str(item["revision"]) == selected[0]), None)
        if item is None:
            return
        if messagebox.askyesno(t("确认正式回退", "Confirm stable rollback"),
                               f'{item["version"]} · {item["sha256"]}', parent=self.window):
            self._run(lambda: self.client.rollback(item, self.state["revision"]), self._released)

    def retry_mirror(self):
        self._run(self.client.retry_mirror, self._released)

    def publish_mod(self):
        ident = self.mod.get()
        path = filedialog.askopenfilename(parent=self.window, filetypes=[("Mod ZIP", "*.zip")])
        if not path:
            return

        def checked(result):
            meta, current, capabilities = result
            if meta["id"] != ident or "mod:" + ident not in capabilities["permissions"]:
                self.notice.set(t("所选配方或权限不符。", "The selected ZIP or grant does not match."))
                return
            package = current["package"]
            tags = simpledialog.askstring(t("功能标签", "Feature tags"),
                                          t("逗号分隔的原标签 ID，可修改。", "Comma-separated tag IDs; edit if needed."),
                                          initialvalue=",".join(package.get("tags") or ()), parent=self.window)
            if tags is None:
                return
            tags = [item.strip() for item in tags.split(",") if item.strip()]
            description = (f'{ident}\n{package["version"]} → {meta["version"]}\n{meta["author"]}\n'
                           f'SHA-256 {meta["sha256"]}')
            if not messagebox.askyesno(t("发布共同维护 Mod", "Publish shared Mod"), description, parent=self.window):
                return
            self._run(lambda: self.client.publish_mod(Path(path), meta, current,
                      capabilities["grant_revisions"]["mod:" + ident], tags or None),
                      lambda receipt: self.notice.set(t("已正式发布 ", "Published ") + receipt["sha256"]))
        self._run(lambda: (package_meta(Path(path), expected_game_id="ce2"), self.client.mod_state(ident), self.client.capabilities()), checked)

    def edit_mod(self):
        ident = self.mod.get()

        def opened(result):
            state, caps = result
            grant = caps["grant_revisions"].get("mod:" + ident)
            if grant is None:
                self.notice.set(t("权限已变化。", "The maintenance grant changed."))
                return
            package = state["package"]
            dialog = tk.Toplevel(self.window)
            dialog.title(t("共同维护 Mod 资料", "Shared Mod metadata"))
            dialog.configure(bg=BG, padx=12, pady=10)
            description = tk.StringVar(dialog, value=package.get("description") or "")
            tag_list = tk.StringVar(dialog, value=",".join(package.get("tags") or ()))
            listed = tk.BooleanVar(dialog, value=state.get("listed", True))
            for text, variable in ((t("简介", "Description"), description), (t("标签 ID", "Tag IDs"), tag_list)):
                label(dialog, text).pack(anchor="w")
                ttk.Entry(dialog, width=64, textvariable=variable).pack(fill="x")
            label(dialog, t("详细介绍", "Long description")).pack(anchor="w")
            long_description = tk.Text(dialog, width=64, height=12)
            long_description.insert("1.0", package.get("long_description") or "")
            long_description.pack(fill="both", expand=True)
            ttk.Checkbutton(dialog, text=t("公开上架", "Listed"), variable=listed).pack(anchor="w")

            def submit():
                edits = {"description": description.get(), "long_description": long_description.get("1.0", "end-1c"),
                         "tags": [tag.strip() for tag in tag_list.get().split(",") if tag.strip()], "listed": listed.get()}
                baseline = {"description": package.get("description") or "", "long_description": package.get("long_description") or "",
                            "tags": package.get("tags") or [], "listed": state.get("listed", True)}
                changes = {key: val for key, val in edits.items() if val != baseline[key]}
                dialog.destroy()
                if changes:
                    self._run(lambda: self.client.update_mod_metadata(ident, state, grant, changes),
                              lambda _: self.notice.set(t("资料已保存。", "Metadata saved.")))
            ttk.Button(dialog, text=t("保存修改", "Save changes"), command=self.app.guard(submit)).pack(anchor="e", pady=5)
        self._run(lambda: (self.client.mod_state(ident), self.client.capabilities()), opened)

    def grants(self):
        def opened(result):
            accounts, snapshot = result
            if not accounts:
                self.notice.set(t("暂无开发者账号。", "No developer accounts."))
                return
            dialog = tk.Toplevel(self.window)
            dialog.title(t("共同维护权限", "Maintenance grants"))
            dialog.configure(bg=BG, padx=14, pady=10)
            names = {f'{item["name"]} ({item["account_id"]})': item["account_id"] for item in accounts}
            selected = tk.StringVar(dialog, value=next(iter(names)))
            states = {key: tk.BooleanVar(dialog) for key in PERMISSIONS}
            ttk.Combobox(dialog, textvariable=selected, values=list(names), state="readonly", width=60).pack(fill="x")
            for key, variable in states.items():
                ttk.Checkbutton(dialog, text=key, variable=variable).pack(anchor="w", pady=3)

            def render(*_):
                current = {item["permission"] for item in snapshot["grants"] if item["account_id"] == names[selected.get()]}
                for key in PERMISSIONS:
                    states[key].set(key in current)
            selected.trace_add("write", render)
            render()

            def save():
                account_id = names[selected.get()]
                previous = {item["permission"] for item in snapshot["grants"] if item["account_id"] == account_id}
                changes = [(key, variable.get()) for key, variable in states.items() if variable.get() != (key in previous)]
                if not changes:
                    return
                if not messagebox.askyesno(t("确认授权变更", "Confirm grants"), selected.get() + "\n" + "\n".join(
                        f"{key}: {enabled}" for key, enabled in changes), parent=dialog):
                    return
                dialog.destroy()
                def apply():
                    current = snapshot
                    for key, enabled in changes:
                        current = self.client.set_grant(account_id, key, enabled, current["revision"])
                    return current
                self._run(apply, lambda _: self.grants())
            ttk.Button(dialog, text=t("应用权限", "Apply grants"), command=self.app.guard(save)).pack(anchor="e")
        self._run(lambda: (self.client.client.list_developers(admin_id=self.client.account["account_id"]),
                           self.client.developer_grants()), opened)


def open_maintenance(app):
    client = MaintenanceClient(shop_identity(app))
    app.later(client.capabilities, lambda value: MaintenanceWindow(app, client, value),
              lambda message: messagebox.showerror(t("共同维护", "Shared maintenance"), message, parent=app.root))
