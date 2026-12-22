"""Unified account entry, developer onboarding and cloud conflict controls."""
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from account_client import AccountError, normalize_name
from manager_ui import BG, MUTED, label
from shop_client import publisher_keys, t


def _password(owner, confirm=False, *, prompt=None):
    title = t("账号密码", "Account password")
    value = simpledialog.askstring(
        title, prompt or t("输入密码（8–128 个字符）", "Password (8–128 characters)"), show="*", parent=owner)
    if value is None:
        return None
    if confirm:
        repeated = simpledialog.askstring(title, t("再输入一次密码", "Confirm the password"),
                                          show="*", parent=owner)
        if repeated is None:
            return None
        if value != repeated:
            raise ValueError(t("两次输入的密码不一致。", "Passwords do not match."))
    return value


class AccountsUI:
    def __init__(self, app):
        self.app = app
        self.client = app.accounts
        self.dialog = None
        self.migration = None
        self.developer_dialog = None
        self.map_dialog = None
        self.busy = False

    def _run(self, work, done=None, *, sync=True):
        if self.busy:
            return
        self.busy = True
        self.app.state.set(t("正在连接账号服务…", "Contacting the account service…"))

        def succeeded(value):
            self.busy = False
            self.app.update_account_button()
            current = self.client.current_account
            required = current and current.get("password_change_required")
            self.app.state.set(t("请先更改临时密码。", "Change your temporary password first.") if required
                               else t("账号状态已更新。", "Account status updated."))
            if required:
                return
            if done:
                done(value)
            if sync and self.app.sync is not None:
                self.app.sync.poll(force=True)

        def failed(message):
            self.busy = False
            self.app.update_account_button()
            self.app.state.set(message)
            messagebox.showerror(t("账号操作未完成", "Account action incomplete"), message, parent=self.app.root)

        self.app.later(work, succeeded, failed)

    def account_changed(self, account):
        for window in (self.dialog, self.developer_dialog, self.map_dialog):
            if window and window.winfo_exists():
                window.destroy()
        if not account or not account.get("password_change_required"):
            return
        if self.migration and self.migration.winfo_exists():
            self.migration.destroy()

        def prompt():
            if self.client.current_account == account:
                self.change_password()

        self.app.root.after_idle(self.app.guard(prompt))

    def change_password(self):
        if self.busy:
            return
        account = self.client.current_account
        if (not account or account.get("auth_method") == "device"
                or account["role"] == "ordinary" and not account.get("map_author")):
            return
        password = _password(self.app.root, confirm=True, prompt=t(
            "请输入新密码（8–128 个字符）", "Enter your new password (8–128 characters)"))
        if password is not None and self.client.current_account == account:
            self._run(lambda: self.client.change_password(password))

    def _login_password(self, name):
        password = _password(self.app.root)
        if password is None:
            return

        def work():
            try:
                return self.client.login(name, password)
            except AccountError as error:
                if error.code == "invalid_credentials":
                    return error
                raise

        def done(result):
            if isinstance(result, AccountError):
                self.app.state.set(str(result))
                if messagebox.askretrycancel(t("登录失败", "Sign-in failed"), str(result), parent=self.app.root):
                    self.app.root.after_idle(self.app.guard(lambda: self._login_password(name)))
            elif self.app.sync is not None:
                self.app.sync.poll(force=True)

        self._run(work, done, sync=False)

    def login(self):
        current = self.client.current_account
        if current and current.get("password_change_required"):
            self.open()
            return
        title = t("登录账号", "Sign in")
        name = simpledialog.askstring(title, t(
            "输入名字。未设置密码的普通账号可免密登录，同名用户共享其配置；请勿填写私人信息。",
            "Enter a name. Ordinary accounts without a password share profiles with anyone using that name. Avoid private information."),
            parent=self.app.root)
        if name is None:
            return
        normalize_name(name)

        def work():
            try:
                return self.client.open(name)
            except AccountError as exc:
                if exc.code == "password_required":
                    return None
                raise

        def done(account):
            if account is None:
                self._login_password(name)
            elif self.app.sync is not None:
                self.app.sync.poll(force=True)

        self._run(work, done, sync=False)

    def developer(self, author="", done=None, *, claim=False):
        if self.busy:
            return
        current = self.client.current_account
        if current and current.get("password_change_required"):
            self.open()
            return
        keys = publisher_keys(self.app.publisher_keys_path)
        if not author:
            author = simpledialog.askstring(t("开发者账号", "Developer account"),
                t("输入包中的真实作者署名（英文、数字、点、下划线或连字符）。",
                  "Enter the exact package author (ASCII letters, digits, dots, underscores or hyphens)."),
                initialvalue=next(iter(keys), ""), parent=self.app.root)
        if author is None:
            return
        normalize_name(author, developer=True)
        token = next((value for key, value in keys.items() if key.casefold() == author.casefold()), None)
        if claim and not token:
            raise ValueError(t("本机没有这个署名的旧投稿凭据。请联系管理员恢复归属。",
                               "No legacy credential for this author is on this device. Contact an administrator to recover ownership."))
        account = self.client.account
        if account and account["role"] != "ordinary":
            if account["role"] == "admin" and not claim or any(x.casefold() == author.casefold() for x in account["authors"]):
                if done:
                    done(account)
                return
            if not token:
                raise ValueError(t("当前账号没有该作者的作品权限。", "This account does not own the package author."))
            def link():
                self.client.claim_author(author, token)
                return self.client.account
            def linked(result):
                self.client.mark_migration_claimed()
                if done:
                    done(result)
            self._run(link, linked)
            return

        password = _password(self.app.root, confirm=True)
        if password is None:
            return

        def upgrade():
            if not account:
                try:
                    self.client.open(author)
                except AccountError as exc:
                    if exc.code == "password_required" and not claim:
                        try:
                            return self.client.login(author, password)
                        except AccountError as error:
                            if error.code == "invalid_credentials":
                                return error
                            raise
                    raise
            proof = {"author": author, "publisher_token": token} if token else {}
            return self.client.upgrade(author, password, **proof)

        def upgraded(result):
            if isinstance(result, AccountError):
                self.app.state.set(str(result))
                if messagebox.askretrycancel(t("登录失败", "Sign-in failed"), str(result), parent=self.app.root):
                    self.app.root.after_idle(self.app.guard(lambda: self._login_password(author)))
                return
            if token:
                self.client.mark_migration_claimed()
            if done:
                done(result)

        self._run(upgrade, upgraded)

    def check_migration(self):
        account = self.client.current_account
        if (not self.app.service.base or account and account.get("password_change_required")
                or self.client.migration_state().get("shown_at") is not None):
            return
        self.app.later(self.client.migration_status,
            lambda payload: self.show_migration() if not payload.get("legacy_migration_complete") else None,
            lambda _: None)

    def show_migration(self):
        account = self.client.current_account
        if (account and account.get("password_change_required")
                or self.client.migration_state().get("shown_at") is not None):
            return
        self.client.mark_migration_shown()
        w = self.migration = tk.Toplevel(self.app.root)
        w.title(t("旧作者迁移", "Legacy author migration"))
        w.transient(self.app.root)
        w.configure(bg=BG, padx=18, pady=15)
        label(w, t("你以前通过本管理器上传过 Mod 吗？", "Have you previously uploaded a Mod with this manager?"),
              size=13, bold=True).pack(anchor="w")
        label(w, t("旧作者可把作品关联到新账号。关闭后也能从账号入口继续。",
                   "Link existing works to an account. You can close this prompt and continue from Account."),
              color=MUTED, justify="left", wraplength=430).pack(fill="x", pady=12)
        actions = ttk.Frame(w)
        actions.pack(fill="x")

        def answer(value):
            if value == "no" and self.client.migration_no_delay() > 0:
                return
            self.client.answer_migration(value)
            w.destroy()
            if value == "yes":
                self.app.guard(lambda: self.developer(claim=True))()

        yes = ttk.Button(actions, text=t("是，继续迁移", "Yes, continue"), command=lambda: answer("yes"), takefocus=False)
        no = ttk.Button(actions, text=t("否", "No"), command=lambda: answer("no"), takefocus=False)
        yes.pack(side="left")
        no.pack(side="right")
        no.state(["disabled"])
        w.bind("<KeyPress>", lambda _: "break")
        w.bind("<KeyRelease>", lambda _: "break")
        for button in (yes, no):
            button.bind("<KeyPress>", lambda _: "break")
            button.bind("<KeyRelease>", lambda _: "break")

        def tick():
            remaining = self.client.migration_no_delay()
            if remaining <= 0:
                no.configure(text=t("否", "No"))
                no.state(["!disabled"])
                return
            seconds = max(1, int(remaining + 0.99))
            no.configure(text=t(f"否（{seconds} 秒）", f"No ({seconds}s)"))
            w.after(150, tick)
        tick()

    def open(self):
        if not self.app.service.base:
            raise ValueError(t("账号服务未配置。", "The account service is not configured."))
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        account = self.client.current_account
        w = self.dialog = tk.Toplevel(self.app.root)
        w.title(t("账号与配置同步", "Account and profile sync"))
        w.configure(bg=BG, padx=18, pady=14)
        w.minsize(530, 200)

        def button(zh, en, action):
            def invoke():
                w.destroy()
                action()
            ttk.Button(w, text=t(zh, en), command=self.app.guard(invoke)).pack(fill="x", pady=3)

        roles = {"ordinary": t("普通账号", "Ordinary"), "developer": t("开发者", "Developer"),
                 "admin": t("管理员", "Administrator")}
        label(w, f'{account["name"]} · {roles[account["role"]]}' if account else t("尚未登录", "Signed out"),
              size=14, bold=True).pack(anchor="w", pady=(0, 6))
        if account:
            if account.get("password_change_required"):
                label(w, t("此账号正在使用临时密码。更改密码后可使用配置同步及作者功能。",
                           "You are signed in with a temporary password. Change it to use sync and author features."),
                      color=MUTED, wraplength=500).pack(anchor="w", pady=4)
                button("更改密码", "Change password", self.change_password)
                button("退出登录", "Sign out", lambda: self._run(self.client.logout))
                button("仅清除此设备的登录", "Forget sign-in on this device", self.forget)
                return
            sync = self.app.sync
            if sync:
                label(w, sync.notice or t("登录后自动同步配置与订阅。", "Profiles and subscriptions sync while signed in."),
                      color=MUTED, wraplength=500).pack(anchor="w", pady=4)
                button("立即同步", "Sync now", lambda: sync.poll(force=True))
                if sync.pending or sync.model.held_conflicts(account["account_id"]):
                    button("查看待取得配方和同步冲突", "Review pending packages and conflicts", self.review_sync)
            button("退出登录", "Sign out", lambda: self._run(self.client.logout))
            button("仅清除此设备的登录", "Forget sign-in on this device", self.forget)
            button("撤销其它会话", "Revoke other sessions", lambda: self._run(self.client.revoke))
            if (account["role"] != "ordinary" or account.get("map_author")) and account.get("auth_method") != "device":
                button("更改密码", "Change password", self.change_password)
            if account["role"] == "ordinary":
                button("升级为开发者", "Become a developer", self.developer)
            if self.app.service.game_id == "ce2":
                button("地图账号与作者授权", "Map account and author access", self.map_account)
            if account["role"] == "admin":
                button("为账号恢复旧作者署名", "Recover an author's ownership", self.recover_author)
                if account.get("auth_method") == "device":
                    button("开发者账号", "Developer accounts", self.developer_accounts)
            if account["role"] in ("developer", "admin"):
                from manager_maintenance import open_maintenance
                button("共同维护", "Shared maintenance", lambda: open_maintenance(self.app))
        else:
            if self.client.admin_device_configured():
                button("本机管理员免密登录", "Sign in as administrator on this device",
                       lambda: self._run(self.client.login_admin_device))
            button("登录或注册", "Sign in or register", self.login)
            button("创建开发者账号", "Create a developer account", self.developer)
        if not self.client.migration_state().get("claimed"):
            button("继续旧作者迁移", "Continue legacy author migration", lambda: self.developer(claim=True))

    def map_account(self):
        if self.busy:
            return
        account, headers = self.client.authorization_for(self.app.service)
        if not account:
            self.open()
            return
        bridge = self.app.map_bridge
        account_id = account["account_id"]

        def done(status):
            current, current_headers = self.client.authorization_for(self.app.service, account_id=account_id)
            if current and current_headers == headers:
                self._map_dialog(current, headers, status, bridge)

        self._run(lambda: self.client.map_author_status(expected_headers=headers, account_id=account_id),
                  done, sync=False)

    def _map_dialog(self, account, headers, status, bridge):
        if self.map_dialog and self.map_dialog.winfo_exists():
            self.map_dialog.destroy()
        w = self.map_dialog = tk.Toplevel(self.app.root)
        w.title(t("地图账号与作者授权", "Map account and author access"))
        w.configure(bg=BG, padx=18, pady=14)
        w.minsize(430, 180)
        label(w, account["name"], size=14, bold=True).pack(anchor="w")
        label(w, t("已启用地图作者", "Map author enabled") if status["map_author"] else
              t("普通地图账号，可订阅和举报", "Map account: subscriptions and reports"),
              color=MUTED, wraplength=420).pack(anchor="w", pady=6)
        label(w, t("游戏若需要发布、修改或读取私有地图，请将当前有效账号绑定到本次运行。",
                   "Bind the current account to this game session to access private map operations."),
              color=MUTED, wraplength=420).pack(anchor="w", pady=4)
        can_bind = bridge is not None and bridge is self.app.map_bridge

        def bind(identity, authorization):
            if bridge is not self.app.map_bridge or not bridge.bind(
                expected_headers=authorization, account_id=identity["account_id"]
            ):
                raise AccountError(401, "session_changed")
            self.app.state.set(t("本局地图账号已绑定。", "Map account bound to this game session."))

        def bind_current():
            bind(account, headers)
            w.destroy()

        def enroll():
            password = None
            if not status["password_set"] and account["role"] == "ordinary":
                password = _password(w, confirm=True, prompt=t(
                    "启用作者身份需要为当前账号设置密码（8–128 个字符）。",
                    "Set a password (8–128 characters) to enable map author access for this account."))
                if password is None:
                    return
            else:
                if not messagebox.askyesno(t("地图作者", "Map author"), t(
                    "为当前账号启用地图作者权限？", "Enable map author access for this account?"), parent=w):
                    return
            w.destroy()

            def activated(result):
                if not result.get("map_author"):
                    raise AccountError(0, "response_invalid")
                self.map_account()

            self._run(lambda: self.client.enroll_map_author(password, expected_headers=headers,
                                                           account_id=account["account_id"]), activated)

        if can_bind:
            ttk.Button(w, text=t("绑定当前账号至本局", "Bind this account to the game"),
                       command=self.app.guard(bind_current)).pack(fill="x", pady=3)
        if not status["map_author"]:
            ttk.Button(w, text=t("启用地图作者", "Enable map author access"),
                       command=self.app.guard(enroll)).pack(fill="x", pady=3)
        ttk.Button(w, text=t("账号管理", "Manage account"),
                   command=self.app.guard(lambda: (w.destroy(), self.open()))).pack(fill="x", pady=3)

    def forget(self):
        if not self.busy:
            self.client.forget()
            self.app.update_account_button()

    def recover_author(self):
        title = t("恢复旧作者归属", "Recover legacy ownership")
        ident = simpledialog.askstring(title, t("开发者账号 ID", "Developer account ID"), parent=self.app.root)
        if ident:
            author = simpledialog.askstring(title, t("旧包的原作者署名", "Original author of the legacy package"),
                                            parent=self.app.root)
            if author and messagebox.askyesno(title, f"{author} → {ident}", parent=self.app.root):
                self._run(lambda: self.client.recover_author(ident.strip(), author.strip()))

    def developer_accounts(self):
        admin = self.client.account
        if not admin or admin["role"] != "admin" or admin.get("auth_method") != "device":
            raise AccountError(403, "device_auth_required")
        if self.developer_dialog and self.developer_dialog.winfo_exists():
            self.developer_dialog.lift()
            return
        self._run(lambda: self.client.list_developers(admin_id=admin["account_id"]),
                  lambda accounts: self._developer_list(admin, accounts), sync=False)

    @staticmethod
    def _developer_authors(account):
        return ", ".join(account["authors"]) or "—"

    def _developer_list(self, admin, accounts):
        if self.client.account != admin:
            return
        w = self.developer_dialog = tk.Toplevel(self.app.root)
        w.title(t("开发者账号", "Developer accounts"))
        w.configure(bg=BG, padx=18, pady=14)
        w.minsize(610, 310)
        rows = ttk.Treeview(w, columns=("name", "authors", "pending"), show="headings",
                            selectmode="browse", height=9)
        for key, heading, width in (
            ("name", t("登录名", "Sign-in name"), 150),
            ("authors", t("绑定作者署名", "Linked author names"), 260),
            ("pending", t("密码状态", "Password status"), 155),
        ):
            rows.heading(key, text=heading)
            rows.column(key, width=width)
        scroll = ttk.Scrollbar(w, orient="vertical", command=rows.yview)
        rows.configure(yscrollcommand=scroll.set)
        rows.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        w.grid_columnconfigure(0, weight=1)
        w.grid_rowconfigure(0, weight=1)
        by_id = {account["account_id"]: account for account in accounts}

        def values(account):
            pending = account["password_change_required"]
            return (account["name"], self._developer_authors(account),
                    t("待首次改密", "Password change required") if pending else t("正常", "Active"))

        for ident, account in by_id.items():
            rows.insert("", "end", iid=ident, values=values(account))

        def reset():
            selection = rows.selection()
            if not selection or self.busy:
                return
            account = by_id[selection[0]]

            def updated(result):
                by_id[result["account_id"]] = result
                if w.winfo_exists():
                    rows.item(result["account_id"], values=values(result))

            self._reset_developer_password(w, admin, account, updated)

        def refresh():
            if not self.busy:
                w.destroy()
                self.developer_accounts()

        controls = ttk.Frame(w)
        controls.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(controls, text=t("刷新清单", "Refresh"), command=self.app.guard(refresh)).pack(side="left")
        reset_button = ttk.Button(controls, text=t("重设为默认密码", "Reset to default password"),
                                  command=self.app.guard(reset))
        reset_button.pack(side="right")
        reset_button.state(["disabled"])
        rows.bind("<<TreeviewSelect>>", lambda _: reset_button.state(["!disabled"] if rows.selection() else ["disabled"]))

    def _reset_developer_password(self, window, admin, account, done):
        if self.client.account != admin:
            raise AccountError(0, "session_changed")
        message = t("登录名  {name}\n绑定作者  {authors}\n\n重设将退出此账号的已有会话，下次登录须更改临时密码。",
                    "Sign-in name  {name}\nLinked authors  {authors}\n\nResetting signs out existing sessions and requires a password change on next sign-in.")
        if not messagebox.askyesno(t("重设为默认密码", "Reset to default password"),
                                  message.format(name=account["name"], authors=self._developer_authors(account)),
                                  parent=window, default="no"):
            return
        password = _password(window, confirm=True, prompt=t(
            "输入本次使用的默认临时密码。此密码仅用于这次重设。",
            "Enter the temporary default password for this reset. It will only be used for this action."))
        if password is not None and self.client.account == admin and window.winfo_exists():
            self._run(lambda: self.client.reset_password(account["account_id"], password,
                                                         admin_id=admin["account_id"]), done, sync=False)

    def review_sync(self):
        account = self.client.account
        if not account:
            return
        sync = self.app.sync
        w = tk.Toplevel(self.app.root)
        w.title(t("配置同步详情", "Profile sync details"))
        w.configure(bg=BG, padx=16, pady=12)
        w.geometry("690x420")
        body = tk.Text(w, height=12, wrap="word")
        body.pack(fill="both", expand=True, pady=(0, 8))
        for row in sync.pending:
            body.insert("end", f'{row["id"]} · {row["version"] or t("版本未知", "Unknown version")}\n')
        body.configure(state="disabled")
        for key, conflict in sync.model.held_conflicts(account["account_id"]):
            line = ttk.Frame(w)
            line.pack(fill="x", pady=3)
            ttk.Label(line, text=f'{conflict["kind"]} · {conflict["id"]}').pack(side="left")
            def resolve(keep, key=key):
                sync.resolve(key, keep)
                w.destroy()
                self.review_sync()
            ttk.Button(line, text=t("用云端", "Use cloud"), command=self.app.guard(lambda r=resolve: r(False))).pack(side="right")
            ttk.Button(line, text=t("保留本机并同步", "Keep local and sync"), command=self.app.guard(lambda r=resolve: r(True))).pack(side="right")
