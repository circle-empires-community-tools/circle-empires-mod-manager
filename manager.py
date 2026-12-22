"""Chinese Windows manager for Circle Empires 2."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import secrets
import subprocess
import sys
import threading
import time
import zipfile
import tkinter as tk
from i18n import tr, get_language, set_language, default_language, display_mod
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.parse import urlencode
from uuid import uuid4

from PIL import Image, ImageTk

from app_version import ADMIN_BUILD, DEVELOPER, VERSION
from account_client import AccountClient
from manager_accounts import AccountsUI
from map_bridge import MAP_MOD, MapBridge
from map_public_trust import MapPublicTrust, reap_stale_public_trust
from manager_sync import ManagerSync
from help_center import HelpCatalog, open_help
import app_update
import signed_release
from core import (ACTIVE_GAME, GLOBAL_ROOT, CAPACITY, EXPERIENCE, GAME_BUILD, GAME_HASH, ONLINE, ROOT, RESOURCE, BOOTSTRAP_ROOT, Service, Store, atomic,
                  bootstrap, game_identity, game_pids, launch_game, package_meta, put_json, read_json, service_base, stage,
                  steam_game, version)
from diagnostics import HEX, Journal, project, path_failure_fields
from manager_errors import clear_failure, failure_recent, restore_failure, save_failure, show_details
from manager_feedback import (MAX_ATTACHMENTS, MAX_ATTACHMENT_BYTES, MAX_REPORT_BYTES, clipboard_feedback_image,
                              feedback_report, loader_log, read_feedback_image, runtime_snapshot, submit_feedback)
from package_format import OFFICIAL_MODS
from load_scope import scoped_metadata
from path_compat import cleanup_alias
from shop_client import t as shop_t
from core import SteamLocationError
from manager_ui import (BG, HERO, PANEL, BORDER, MUTED, MINT, ModList, WindowLayout, dark_titlebar, fit_window,
                        install_style, label, place_window, work_areas)

STEAM_START_TIMEOUT = 90
RUNTIME_RECEIPT_TIMEOUT = 45
EXIT_CODE_GRACE = 1.5


def author_label(mod_id, author):
    if ACTIVE_GAME == "ce2" and mod_id in OFFICIAL_MODS and author == "Ziqi":
        return DEVELOPER
    return author or shop_t("待核实", "Unverified")


def game_labels():
    return {"ce2": shop_t("环形帝国2", "Circle Empires 2"),
            "rivals": shop_t("环形帝国：竞争者", "Circle Empires Rivals")}


class Manager:
    def __init__(self, root, *, probe=False):
        self.root = root
        self._closing = False
        self._poll_after = None
        self._account_epoch = 0
        self._account_identity = None
        self._download_waiters = {}
        self.probe = probe
        self.settings_path = GLOBAL_ROOT / "application-settings.json"
        try:
            saved = read_json(self.settings_path)
        except (OSError, ValueError):
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        self.preferences = {
            "language": saved.get("language") if saved.get("language") in ("zh", "en") else default_language(),
            "automatic_diagnostics": saved.get("automatic_diagnostics", True) is not False,
        }
        set_language(self.preferences["language"])
        self.store = Store()
        self.service = Service("" if probe else service_base())
        self.release_mirror = None
        self.release_mirror_error = None
        if not probe:
            try:
                self.release_mirror = signed_release.MirrorChannel.configured(GLOBAL_ROOT)
            except (OSError, ValueError) as error:
                self.release_mirror_error = str(error)
        self.shop_admin = None
        if ADMIN_BUILD:
            from shop_admin import ShopAdmin
            self.shop_admin = ShopAdmin.local()
        else:
            try:
                del os.environ["CE2_SHOP_ADMIN_TOKEN"]
            except KeyError:
                pass
        self.accounts = AccountClient(self.service, GLOBAL_ROOT)
        self.account_ui = AccountsUI(self)
        self.sync = None
        self.events = Queue()
        self.session = None
        self.journal = None
        self.agent = None
        self.map_bridge = None
        self.map_requirement_pending = None
        if not probe and ACTIVE_GAME == "ce2":
            reap_stale_public_trust(ROOT, game_pids, pending_timeout=STEAM_START_TIMEOUT)
        self.report_busy = False
        self.feedback_error = None
        self.feedback_path_failure = restore_failure(ROOT)
        self.feedback_path_detail = None
        self._feedback_path_error_id = None
        self.feedback_window = None
        self.update_busy = False
        self.catalog_window = None
        self.messages_window = None
        self.message_unread = 0
        self.message_count_busy = False
        self.message_count_checked = 0.0
        self.publisher_keys_path = GLOBAL_ROOT / "publisher-keys.json"
        self.mod_update_busy = set()
        self.mod_downloads = set()
        self.library_epochs = {}
        self.active_library_downloads = set()
        self.latest_remote = {}
        self.version_requests = set()
        self.installed_game_hash = None
        self.installed_game_build = ""
        self.game_probe = None
        self.last_notice = None
        self.state = tk.StringVar(value=tr("选择配置档，或直接启动原版游戏。"))
        self.update = tk.StringVar(value=self.game_version_text())
        self.profile = tk.StringVar(value=self.store.state["selected"])
        self.root.title(shop_t("环形帝国 Mod 管理器", "Circle Empires Mod Manager"))
        self.root.iconbitmap(str(RESOURCE / "game.ico"))
        self.window_layout_path = GLOBAL_ROOT / ("admin-window-layout.json" if ADMIN_BUILD else "window-layout.json")
        self.keep_window_layout = not probe and os.environ.get("CE2_TEST_HIDDEN") != "1"
        try:
            saved_layout = read_json(self.window_layout_path) if self.keep_window_layout else None
        except (OSError, ValueError):
            saved_layout = None
        install_style(self.root)
        self.root.bind("<Map>", lambda event: dark_titlebar(self.root) if event.widget is self.root else None)
        self.window_layout = WindowLayout(self.root, saved_layout)
        self.root.protocol("WM_DELETE_WINDOW", self.guard(self.close))
        self.root.bind("<Destroy>", self._destroyed, add="+")
        self.build_ui()
        self.sync = ManagerSync(self)
        self.update_account_button()
        self.refresh()
        if not probe:
            self.root.after(250, self.poll)
            if not ADMIN_BUILD:
                self.root.after(900, lambda: self.check_update(quiet=True))
            self.detect_game_identity()
            self.root.after(1200, self.account_ui.check_migration)

    def build_ui(self):
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True, padx=25, pady=(15, 12))
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(2, weight=1)

        masthead = tk.Frame(shell, bg=HERO, highlightbackground=BORDER, highlightthickness=1)
        masthead.grid(row=0, column=0, sticky="ew", pady=(0, 13))
        masthead.columnconfigure(0, weight=1)
        heading = label(masthead, shop_t("环形帝国 Mod 管理器", "Circle Empires Mod Manager"), background=HERO, size=18, bold=True)
        heading.grid(row=0, column=0, sticky="w", padx=15, pady=(10, 0))
        self.launch_summary = tk.StringVar()
        subtitle = label(masthead, textvariable=self.launch_summary, color=MUTED, background=HERO,
                         size=9, justify="left")
        subtitle.grid(row=1, column=0, sticky="ew", padx=15, pady=(3, 10))
        subtitle.bind("<Configure>", lambda event: subtitle.configure(wraplength=max(100, event.width - 4)))
        selector = tk.Frame(masthead, bg=HERO)
        selector.grid(row=1, column=1, sticky="e", padx=12, pady=(3, 10))
        label(selector, shop_t("当前游戏", "Game"), background=HERO, color=MUTED).pack(side="left", padx=(0, 6))
        self.game_choice = tk.StringVar(value=game_labels()[ACTIVE_GAME])
        picker = ttk.Combobox(selector, textvariable=self.game_choice, values=tuple(game_labels().values()),
                              state="readonly", width=23)
        picker.pack(side="left")
        picker.bind("<<ComboboxSelected>>", lambda _: self.guard(self.switch_game)())
        tools = tk.Frame(masthead, bg=HERO)
        tools.grid(row=0, column=1, sticky="e", padx=12, pady=(10, 0))

        def fit_header(event):
            needed = heading.winfo_reqwidth() + tools.winfo_reqwidth() + 54
            tools.grid_configure(row=2 if event.width < needed else 0,
                                 column=0 if event.width < needed else 1,
                                 columnspan=2 if event.width < needed else 1,
                                 pady=(0, 10) if event.width < needed else (10, 0))

        masthead.bind("<Configure>", fit_header)
        ttk.Button(tools, text=tr("设置"), command=self.guard(self.open_settings)).pack(side="right", padx=(6, 0))
        ttk.Button(tools, text=tr("关于"), command=self.open_about).pack(side="right", padx=(6, 0))
        ttk.Button(tools, text=tr("使用教程"), command=self.guard(self.open_guide)).pack(side="right")
        self.message_button = ttk.Button(tools, text=shop_t("消息", "Messages"), command=self.guard(self.open_messages))
        self.message_button.pack(side="right", padx=(6, 6))
        self.account_button = ttk.Button(tools, text=shop_t("账号", "Account"),
                                         command=self.guard(self.account_ui.open))
        self.account_button.pack(side="right")
        if not ADMIN_BUILD:
            ttk.Button(tools, text=tr("检查应用更新"), command=self.guard(self.check_update)).pack(side="right", padx=(0, 6))
        label(tools, textvariable=self.update, color=MUTED, background=HERO, size=9).pack(side="right", padx=(0, 8))

        profile = tk.Frame(shell, bg=BG)
        profile.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        label(profile, tr("配置档"), bold=True).pack(side="left", padx=(0, 10))
        self.profiles = ttk.Combobox(profile, textvariable=self.profile, state="readonly", width=14)
        self.profiles.pack(side="left", padx=(0, 7))
        self.profiles.bind("<<ComboboxSelected>>", lambda _: self.change_profile())
        for title, action in ((tr("新建"), self.new_profile), (tr("导入整包"), self.import_profile), (tr("导出整包"), self.export_profile)):
            ttk.Button(profile, text=title, command=self.guard(action)).pack(side="left", padx=3)
        ttk.Button(profile, text=tr("Mod 商店"), command=self.guard(self.open_catalog)).pack(side="right")
        ttk.Button(profile, text=shop_t("订阅", "Subscriptions"), command=self.guard(self.open_subscriptions)).pack(side="right", padx=(0, 7))
        ttk.Button(profile, text=tr("添加"), command=self.guard(self.open_add)).pack(side="right", padx=(0, 7))
        ttk.Button(profile, text=shop_t("一键更新", "Update all"),
                   command=self.guard(self.update_subscribed)).pack(side="right", padx=(0, 7))

        panel = tk.Frame(shell, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        panel.grid(row=2, column=0, sticky="nsew")
        header = tk.Frame(panel, bg=PANEL)
        header.pack(fill="x", padx=15, pady=(11, 9))
        label(header, tr("当前配置档的 Mod"), background=PANEL, size=12, bold=True).pack(side="left")
        label(header, tr("按住左侧手柄拖动排序 · 启停自动保存"), background=PANEL, color=MUTED, size=9).pack(side="right")
        self.mods = ModList(panel)
        self.mods.pack(fill="both", expand=True, padx=13, pady=(0, 4))

        state = label(shell, textvariable=self.state, color=MUTED, justify="left")
        state.grid(row=3, column=0, sticky="ew", pady=(9, 7))
        state.bind("<Configure>", lambda event: state.configure(wraplength=max(100, event.width - 4)))
        actions = tk.Frame(shell, bg=BG)
        actions.grid(row=4, column=0, sticky="ew")
        for title, action in ((tr("反馈问题"), self.upload),):
            ttk.Button(actions, text=title, command=self.guard(action)).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text=tr("启动游戏"), style="Primary.TButton",
                   command=self.guard(self.launch)).pack(side="right")
        ttk.Button(actions, text=tr("启动原版"), command=self.guard(lambda: self.launch(vanilla=True))).pack(
            side="right", padx=(0, 8))

    def open_about(self):
        messagebox.showinfo(tr("关于"), shop_t("环形帝国 Mod 管理器", "Circle Empires Mod Manager") + f" v{VERSION}\n" +
                            shop_t("开发者 ", "Developer ") + DEVELOPER
                            + "\n\n" + tr("备用支持邮箱：colsuaustyn099@gmail.com"), parent=self.root)

    def open_settings(self):
        window = tk.Toplevel(self.root)
        window.title(tr("设置"))
        window.configure(bg=BG)
        window.geometry("640x470")
        window.minsize(460, 360)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1)
        body = ModList(window)
        body.grid(row=0, column=0, sticky="nsew", padx=16, pady=14)
        content = body.content
        content.columnconfigure(0, weight=1)
        label(content, tr("界面语言"), background=PANEL, bold=True).grid(row=0, column=0, sticky="w", padx=12, pady=(12, 4))
        language = tk.StringVar(master=window, value="English" if get_language() == "en" else "简体中文")
        choices = ttk.Combobox(content, textvariable=language, state="readonly", values=("简体中文", "English"), width=20)
        choices.grid(row=1, column=0, sticky="w", padx=12, pady=(0, 16))
        auto = tk.BooleanVar(master=window, value=self.preferences["automatic_diagnostics"])
        auto_check = ttk.Checkbutton(content, text=tr("自动上传诊断（默认开启）"), variable=auto)
        if ACTIVE_GAME != "ce2":
            auto_check.configure(text=shop_t("Rivals 仅使用手动诊断", "Rivals uses manual diagnostics only"), state="disabled")
        auto_check.grid(row=2, column=0, sticky="w", padx=12, pady=(0, 8))
        text = tr("诊断用于排查加载和联机故障，由 ZiQi_Star 的社区支持服务接收。"
                  "自动上传仅在启用联机服务的启动中发送版本、随机会话标识和白名单故障事件。"
                  "关闭后停止排队和重试，不影响联机；已经发出的请求可能完成。"
                  "手动反馈仍可发送你确认的问题描述、Mod 状态、脱敏日志片段和所附图片。"
                  "脱敏不能保证完全匿名，提交前请检查描述及图片。")
        info = label(content, text, background=PANEL, color=MUTED, justify="left")
        info.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 12))
        info.bind("<Configure>", lambda event: info.configure(wraplength=max(100, event.width - 6)))
        support = label(content, tr("备用支持邮箱：colsuaustyn099@gmail.com"), background=PANEL, justify="left")
        support.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 12))
        support.bind("<Configure>", lambda event: support.configure(wraplength=max(100, event.width - 6)))

        try:
            _, detected_game = steam_game(self.store.state.get("steam_override", ""),
                                          game_override=self.store.state.get("game_directory", ""))
            current_game = str(detected_game)
        except (OSError, RuntimeError, ValueError):
            current_game = self.store.state.get("game_directory", "") or tr("未检测到游戏，可选择游戏目录。")
        game_path = tk.StringVar(master=window, value=current_game)
        package_path = tk.StringVar(master=window, value=str(self.store.package_directory))
        chosen_paths = {}
        path_notice = tk.StringVar(master=window)
        for index, (kind, title, variable) in enumerate((
                ("game", "游戏目录", game_path), ("packages", "Mod 下载包目录", package_path))):
            section = tk.Frame(content, bg=PANEL)
            section.grid(row=5 + index, column=0, sticky="ew", padx=12, pady=(0, 12))
            section.columnconfigure(0, weight=1)
            label(section, tr(title), background=PANEL, bold=True).grid(row=0, column=0, sticky="w")
            ttk.Entry(section, textvariable=variable, state="readonly", style="Path.TEntry").grid(
                row=1, column=0, sticky="ew", pady=(4, 0))

            def choose_directory(selected_kind=kind, target=variable):
                folder = filedialog.askdirectory(parent=window, title=tr(
                    "选择游戏目录" if selected_kind == "game" else "选择 Mod 下载包目录"))
                if folder:
                    chosen_paths[selected_kind] = folder
                    target.set(folder)
                    path_notice.set("")

            ttk.Button(section, text=tr("选择…"), command=choose_directory).grid(
                row=1, column=1, padx=(8, 0), pady=(4, 0))
        label(content, tr("默认路径可直接使用。更改下载目录会复制 ZIP 并切换，原文件保留；配置和存档不移动。"),
              background=PANEL, color=MUTED, wraplength=500, justify="left").grid(
                  row=7, column=0, sticky="ew", padx=12, pady=(0, 6))
        label(content, textvariable=path_notice, background=PANEL, color=MUTED,
              wraplength=500, justify="left").grid(row=8, column=0, sticky="ew", padx=12, pady=(0, 12))
        ttk.Button(content, text=shop_t("Mod 订阅与自动更新设置", "Mod subscriptions and automatic updates"),
                   command=lambda: self.open_subscriptions(window)).grid(row=9, column=0, sticky="w", padx=12, pady=(0, 12))

        def save():
            try:
                if "game" in chosen_paths:
                    self.store.set_game_directory(chosen_paths["game"])
                    chosen_paths.pop("game")
                    self.set_game_identity((None, ""))
                    self.detect_game_identity()
                if "packages" in chosen_paths:
                    if self.mod_downloads or self.active_library_downloads:
                        raise RuntimeError(tr("请等待当前 Mod 下载完成后再更改目录。"))
                    self.store.set_package_directory(chosen_paths["packages"])
                    chosen_paths.pop("packages")
                    package_path.set(str(self.store.package_directory))
            except (OSError, RuntimeError, ValueError) as exc:
                attempted = "\n".join(str(value) for value in chosen_paths.values())
                path_notice.set(tr("目录设置未完成：{reason}", reason=str(exc)) +
                                ("\n" + attempted if attempted else ""))
                return
            settings = {"language": "en" if language.get() == "English" else "zh",
                        "automatic_diagnostics": bool(auto.get())}
            put_json(self.settings_path, settings)
            self.preferences = settings
            if self.journal:
                online = ACTIVE_GAME == "ce2" and self.session is not None and ONLINE in self.session["expected"]
                self.journal.set_automatic(online and settings["automatic_diagnostics"])
            changed = get_language() != settings["language"]
            set_language(settings["language"])
            window.destroy()
            if changed:
                for child in self.root.winfo_children():
                    if not isinstance(child, tk.Toplevel):
                        child.destroy()
                self.root.title(shop_t("环形帝国 Mod 管理器", "Circle Empires Mod Manager"))
                self.update.set(self.game_version_text())
                self.build_ui()
                self.update_account_button()
                self.update_message_button()
                self.refresh()
            self.state.set(tr("设置已保存。"))

        footer = tk.Frame(window, bg=BG)
        footer.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))
        ttk.Button(footer, text=tr("第三方许可证"), command=self.guard(self.open_licenses)).pack(side="left")
        ttk.Button(footer, text=tr("保存设置"), style="Primary.TButton", command=self.guard(save)).pack(side="right")
        ttk.Button(footer, text=tr("取消"), command=window.destroy).pack(side="right", padx=8)

    def open_licenses(self):
        os.startfile(str(RESOURCE / "third_party_licenses"))

    def open_guide(self):
        window = open_help(self.root, RESOURCE, "player", get_language())
        if ACTIVE_GAME == "rivals":
            self.select_help_document(window, f"player-rivals-{get_language()}")
        return window

    @staticmethod
    def select_help_document(window, ident):
        for index, document in enumerate(window.rows):
            if document["id"] == ident:
                window.tree.selection_set(str(index))
                window.show_selected()
                break

    @staticmethod
    def account_display_identity(account):
        if account:
            return (account["account_id"], account["role"], account["name"], tuple(account["authors"]),
                    account.get("auth_method"), bool(account.get("password_change_required")),
                    bool(account.get("map_author")))
        return None

    def update_account_button(self):
        account = self.accounts.current_account
        restricted = account and account.get("password_change_required")
        account_id = account["account_id"] if account and not restricted else None
        if self._account_identity != account_id:
            self._account_identity = account_id
            self._account_epoch += 1
            if hasattr(self, "subscriptions"):
                self.subscriptions._invalidate()
        identity = self.account_display_identity(account)
        if identity != getattr(self, "_displayed_account", None):
            if self.messages_window is not None and self.messages_window.winfo_exists():
                self.messages_window.destroy()
            self.message_unread = 0
            self.update_message_button()
            self.account_ui.account_changed(account)
        self._displayed_account = identity
        title = shop_t("账号", "Account")
        if account:
            title += " · " + account["name"][:14]
        if restricted:
            title += " · " + shop_t("待改密", "Change password")
        self.account_button.configure(text=title)
        if not ADMIN_BUILD:
            from shop_admin import ShopAdmin
            self.shop_admin = ShopAdmin.for_account(self.service, self.accounts)
        self.message_count_checked = 0

    def guard(self, command):
        def safe(*args):
            try:
                command(*args)
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                self.feedback_error = type(exc).__name__
                self.capture_path_failure(exc)
                self.state.set(tr(str(exc)))
        return safe

    def capture_path_failure(self, error):
        fields = path_failure_fields(error)
        if not fields or self._feedback_path_error_id == id(error):
            return
        session = self.journal.metadata.get("session") if self.journal else None
        if not session:
            try:
                recent = read_json(ROOT / "recent-runtime.json")
                session = recent.get("session") if isinstance(recent, dict) else None
            except (OSError, ValueError):
                pass
        metadata, detail = save_failure(ROOT, session, error)
        if metadata:
            self.feedback_path_failure = metadata
            self.feedback_path_detail = detail
            self._feedback_path_error_id = id(error)

    def local_error_details(self):
        if self.feedback_path_detail is not None:
            try:
                show_details(self.root, self.feedback_path_detail)
            except OSError:
                self.state.set(tr("本机错误详情不可用。"))

    def later(self, work, success=lambda result: None, failure=None):
        if self._closing:
            return
        def run():
            try:
                result = work()
                if not self._closing:
                    self.events.put((success, result))
            except Exception as exc:
                if not self._closing:
                    self.events.put((failure or (lambda message: self.state.set(tr(message))), tr(str(exc))))
        threading.Thread(target=run, daemon=True).start()

    def poll(self):
        self._poll_after = None
        if self._closing:
            return
        try:
            while True:
                callback, result = self.events.get_nowait()
                self.guard(callback)(result)
        except Empty:
            pass
        self.guard(self.monitor)()
        if self.map_bridge:
            self.map_bridge.cancel_stale_transfers()
        if not self.probe:
            from manager_subscriptions import controller
            identity = self.account_display_identity(self.accounts.current_account)
            if identity != self._displayed_account:
                self.update_account_button()
            if self.sync is not None:
                self.guard(self.sync.poll)()
            self.guard(controller(self).poll)()
            self.guard(controller(self).auto_check)()
            self.poll_message_count()
        self._poll_after = self.root.after(750, self.poll)

    def game_version_text(self):
        build = self.installed_game_build
        if ACTIVE_GAME == "rivals" and not build:
            build = shop_t("版本待核实", "Build unverified") if self.installed_game_hash else shop_t("未检测到游戏", "Game unavailable")
        return tr('管理器 {value0}   ·   游戏 {value1}', value0=VERSION, value1=build or tr("其他版本"))

    def detect_game_identity(self):
        probe = self.game_probe = object()
        steam_override = self.store.state.get("steam_override", "")
        game_override = self.store.state.get("game_directory", "")

        def inspect_game():
            _, game = steam_game(steam_override, game_override=game_override)
            return game_identity(game)

        def result(identity):
            if self.game_probe is probe:
                self.set_game_identity(identity)
                self.refresh()

        self.later(inspect_game, result, lambda _: result((None, "")))

    def set_game_identity(self, identity):
        self.game_probe = None
        self.installed_game_hash, self.installed_game_build = identity
        self.update.set(self.game_version_text())

    def fetch_latest(self, keys):
        if self.probe or not self.service.base:
            return
        missing = sorted(set(keys) - self.version_requests)
        if not missing:
            return
        self.version_requests.update(missing)

        def lookup():
            result = {}
            for start in range(0, len(missing), 40):
                items, _ = self.catalog_entries(ids=missing[start:start + 40])
                result.update((item["id"].casefold(), item["version"]) for item in items)
            return result

        def ready(result):
            self.latest_remote.update(result)
            self.refresh()

        self.later(lookup, ready, lambda _: None)

    def warnings(self, meta, local):
        ident = meta["id"]
        warnings = list(getattr(self, "dependency_warnings", {}).get(ident, ()))
        number = meta["version"]
        newest = self.latest_remote.get(ident.casefold(), number)
        if ident in local and version(local[ident]["version"]) > version(newest):
            newest = local[ident]["version"]
        if version(newest) > version(number):
            warnings.append(tr('当前使用 v{value0}，可用新版为 v{value1}。', value0=number, value1=newest))
        target = meta.get("game_sha256", GAME_HASH)
        declared = meta.get("game_build", GAME_BUILD)
        running = getattr(self, "installed_game_build", "")
        if ACTIVE_GAME == "ce2" and not running and self.installed_game_hash == GAME_HASH:
            running = GAME_BUILD
        if ACTIVE_GAME == "rivals" and meta.get("source_format") == "rivals_mod_json":
            warnings.append(shop_t("历史包使用组合指纹，原生构建与单个程序集 SHA 尚未核实。",
                                   "Legacy package uses a composite fingerprint; native build and assembly SHA are unverified."))
            warnings.append(tr("管理器允许继续启动。"))
            return "\n".join(warnings)
        known_version_differs = bool(running and declared != running)
        if self.installed_game_hash and target != self.installed_game_hash and running == declared:
            warnings.append(tr('此 Mod 与本机都显示版本 {value0}。目标游戏文件的校验值与本机不同。', value0=running))
        elif self.installed_game_hash and (target != self.installed_game_hash or known_version_differs):
            warnings.append(tr('此 Mod 声明支持游戏 {value0}，与本机的游戏构建（{value1}）不同。',
                               value0=declared, value1=running or tr("当前安装版本")))
        if warnings:
            warnings.append(tr("管理器允许继续启动。"))
        return "\n".join(warnings)

    def refresh(self):
        self.profiles.configure(values=tuple(self.store.state["profiles"]))
        self.profile.set(self.store.state["selected"])
        chosen = self.store.selected
        descriptions = {
            EXPERIENCE: (tr("清理候选预设，自动排序单位建造栏"),
                         tr("在单位列表编辑器中，右键可删除符合条件的自定义候选预设。"
                         "「自动排序」只重排当前角色建造栏中的激活预设。")),
            ONLINE: (tr("打洞和中继联机，房内核对双方 Mod"),
                     tr("在多人房间列表选择打洞或中继，队友通过橙色房间加入。"
                     "开局前会核对双方的 Mod 版本和规则配置。自动诊断可在设置中独立关闭。")),
            CAPACITY: (tr("自建普通联机房间最多 8 人"),
                       tr("适用于局域网以及联机服务的打洞和中继房间，含房主最多 8 人。"
                       "房主和客机均需启用本 Mod，地图也须容纳相应人数。")),
        }
        if ACTIVE_GAME != "ce2":
            descriptions = {}
        loaded = self.session["loaded"] if self.session else {}
        expected = self.session["expected"] if self.session else {}
        models = []
        scopes = {}
        saved = self.store.state["profile_order"].get(self.profile.get(), [])
        keys = dict.fromkeys([*saved, *self.store.current_members])
        local = self.store.latest()
        issues = []
        resolved = self.store.resolve(warnings=issues, inspect_only=True)
        self.dependency_warnings = {}
        for issue in issues:
            for ident in {issue["affected_id"], issue["root_id"]}:
                messages = self.dependency_warnings.setdefault(ident, [])
                if issue["message"] not in messages:
                    messages.append(issue["message"])
        enabled_ids = {meta["id"] for meta, _ in resolved}
        territory_id = "cn.ziqi.ce2.territory"
        enabled_nana = enabled_ids & {"nana.ce2.bigmap", "nana.ce2.bigmap.beta"}
        if ACTIVE_GAME == "ce2" and territory_id in enabled_ids and enabled_nana:
            warning = shop_t(
                "当前配置同时启用了「梓奇的领地拓展」和 Nana 的大领地 Mod，地图生成规则可能冲突。"
                "建议同一局只启用一套地图规则。",
                "ZiQi's Territory Expansion and Nana's Big Map are both enabled in this profile. "
                "Their map generation rules may conflict. Enable only one set of map rules per match.",
            )
            for ident in {territory_id, *enabled_nana}:
                self.dependency_warnings.setdefault(ident, []).append(warning)
        self.fetch_latest(self.store.current_members)
        for mod_id in keys:
            ver = self.store.current_members.get(mod_id)
            package = self.store.packages.get((mod_id, ver))
            if package is None:
                if ver is not None:
                    models.append(((mod_id, ver), mod_id, tr('v{value0} · 本地包缺失', value0=ver),
                                   tr("从商店或本地 ZIP 重新安装该版本。"), mod_id in chosen, tr("未加载"),
                                   "\n".join(self.dependency_warnings.get(mod_id, ()))))
                continue
            meta = display_mod(package[0])
            scopes[(mod_id, ver)] = scoped_metadata(package[0]).get("load_scope")
            receipt = loaded.get(mod_id)
            status = tr("尚未加载") if self.session else tr("未运行")
            if receipt and receipt.get("version") == ver:
                status = tr("已加载") if receipt.get("ready") else tr("加载失败")
            elif expected.get(mod_id) == ver:
                if ACTIVE_GAME == "rivals" and self.session.get("loader_seen"):
                    status = shop_t("加载待核实", "Load unverified")
                else:
                    status = tr("未加载") if self.session["receipt"] else tr("等待回执")
            summary, details = descriptions.get(
                mod_id, (meta["description"] or tr("作者未提供功能简介。"), meta["description"] or tr("作者未提供功能简介。")))
            author = author_label(mod_id, meta["author"])
            details += tr('\n作者 {value0}  ·  目标游戏 {value1}  ·  Mod ID {value2}', value0=author,
                          value1=meta.get("game_build") or shop_t("待核实", "Unverified"), value2=mod_id)
            models.append(((mod_id, ver), meta["label"] if len(meta["label"]) <= 27 else meta["label"][:26] + "…", tr('v{value0} · 作者 {value1} · {value2}', value0=ver, value1=author[:24], value2=summary[:28]), details,
                           chosen.get(mod_id) == ver, status, self.warnings(meta, local)))
        self.mods.update_rows(models, self.guard(self.set_version), self.guard(self.check_mod_update),
                              self.guard(self.save_mod_order), self.guard(self.remove_mod), scopes=scopes,
                              open_details=self.guard(self.open_installed_details))
        count = len(chosen)
        launch_text = tr('当前配置将启用 {value0} 个 Mod', value0=count) if count else tr("当前配置将以 Steam 原版启动")
        self.launch_summary.set(tr('{value0}  ·  开发者 {value1}  ·  环二QQ群交流：952233958', value0=launch_text, value1=DEVELOPER))
        self.refresh_mod_views()

    def refresh_mod_views(self):
        for name, controls_name in (("catalog_window", "catalog_controls"),
                                    ("subscription_window", "subscription_controls")):
            window = getattr(self, name, None)
            controls = getattr(window, controls_name, None)
            if controls and window.winfo_exists():
                controls["refresh_status"]()

    def save_mod_order(self, keys):
        orders = self.store.state["profile_order"]
        name = self.store.state["selected"]
        previous = orders.get(name, [])
        visible = [key[0] for key in keys]
        account = self.accounts.account
        ident = self.sync.model.profile_ids(account["account_id"]).get(name) if self.sync and account else None
        pending = {item["id"] for item in self.sync.pending if item["profile_id"] == ident and item["version"] is None} if self.sync else set()
        visible_iter = iter(visible)
        known = set(visible)
        combined = [next(visible_iter) if mod in known else mod for mod in dict.fromkeys(previous)
                    if mod in known or mod in pending]
        orders[name] = list(dict.fromkeys([*combined, *visible_iter]))
        try:
            self.store.save()
        except OSError:
            orders[name] = previous
            self.refresh()
            raise
        self.refresh()

    def change_profile(self):
        self.store.state["selected"] = self.profile.get()
        self.store.save()
        self.refresh()
        if not self.probe:
            from manager_subscriptions import controller
            controller(self).check_all(manual=False)

    def update_subscribed(self):
        from manager_subscriptions import controller
        controller(self).check_all(manual=True)

    def set_updating_mods(self, identifiers):
        if not self._closing:
            self.mods.set_updating(identifiers)

    def new_profile(self):
        name = simpledialog.askstring(tr("新建配置档"), tr("配置档名称"), parent=self.root)
        if not name:
            return
        name = name.strip()[:40]
        if not name or name in self.store.state["profiles"]:
            raise ValueError(tr("配置档名称为空或重复"))
        self.store.state["profiles"][name] = {}
        self.store.state["members"][name] = {}
        self.store.state["selected"] = name
        self.store.save()
        self.refresh()

    def import_profile(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[(tr("配置整包"), "*.zip")])
        if path and messagebox.askokcancel(tr("导入配置"), tr("只导入你信任的配置包。导入后请检查启用项。"), parent=self.root):
            self.store.import_profile(Path(path))
            self.refresh()

    def export_profile(self):
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".zip",
                                            filetypes=[(tr("配置整包"), "*.zip")])
        if path:
            self.store.export_profile(Path(path))
            self.state.set(tr("配置整包已导出"))

    def open_add(self):
        profile = self.store.state["selected"]
        workspace = self.workspace_identity()
        window = tk.Toplevel(self.root)
        window.title(tr("添加 Mod"))
        window.geometry("650x390")
        window.minsize(490, 260)
        window.configure(background=BG)
        label(window, tr('选择要添加到「{value0}」的 Mod，可多选。', value0=profile)).pack(anchor="w", padx=14, pady=12)
        rows = self.list_table(window, (("name", tr("名称"), 230), ("author", tr("作者"), 140), ("version", tr("版本"), 80)),
                               select="extended")
        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=14, pady=12)
        notice = tk.StringVar(value=tr("添加后可在配置档中启用。"))
        label(actions, textvariable=notice, color=MUTED).pack(side="left")
        choices = {}
        show_all = tk.BooleanVar(value=False)

        def populate(select_key=None):
            selected = set(rows.selection())
            rows.delete(*rows.get_children())
            choices.clear()
            all_packages = (meta for meta, _ in self.store.packages.values())
            packages = all_packages if show_all.get() else self.store.latest().values()
            ordered = sorted(packages, key=lambda item: (item["label"].casefold(),
                             tuple(-part for part in version(item["version"]))))
            for meta in ordered:
                ident, number = meta["id"], meta["version"]
                current = self.store.state["members"][profile].get(ident)
                if current == number or not show_all.get() and current and version(current) > version(number):
                    continue
                iid = f"{ident}|{number}"
                choices[iid] = ident, number
                rows.insert("", "end", iid=iid, values=(meta["label"], author_label(ident, meta["author"]), number))
                if (ident, number) == select_key or iid in selected:
                    rows.selection_add(iid)
            if select_key:
                if select_key not in choices.values():
                    notice.set(tr("这个版本已在当前配置档。"))
            elif not choices:
                notice.set(tr("没有待添加的 Mod，可导入 ZIP 或从商店下载。"))

        def add():
            keys = [choices[iid] for iid in rows.selection()]
            if not keys:
                notice.set(tr("请先选择至少一个 Mod。"))
                return
            if len({ident for ident, _ in keys}) != len(keys):
                notice.set(tr("同一个 Mod 请只选一个版本。"))
                return
            try:
                if workspace != self.workspace_identity() or profile not in self.store.state["profiles"]:
                    raise ValueError(shop_t("配置空间已变化，请关闭后重新添加。", "The profile workspace changed. Close and reopen Add Mods."))
                self.store.add(profile, keys, allow_older=show_all.get())
            except (OSError, ValueError) as exc:
                notice.set(str(exc))
                return
            self.refresh()
            self.state.set(tr('已向「{value0}」添加或切换 {value1} 个 Mod。', value0=profile, value1=len(keys)))
            window.destroy()

        def import_zip():
            path = filedialog.askopenfilename(parent=window, filetypes=[(tr("Mod 包"), "*.zip")])
            if not path:
                return
            try:
                meta = self.store.install(Path(path))
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
                notice.set(str(exc))
                return
            notice.set(tr('已导入 {value0} v{value1}。', value0=meta['label'], value1=meta['version']))
            if self.store.latest()[meta["id"]]["version"] != meta["version"]:
                show_all.set(True)
            for iid in rows.selection():
                if choices[iid][0] == meta["id"]:
                    rows.selection_remove(iid)
            populate((meta["id"], meta["version"]))

        ttk.Button(actions, text=tr("添加所选"), style="Primary.TButton", command=add).pack(side="right")
        ttk.Button(actions, text=tr("导入 Mod"), command=import_zip).pack(side="right", padx=8)
        ttk.Checkbutton(window, text=tr("显示本地其他版本"), variable=show_all, command=populate).pack(
            side="left", padx=14, pady=(0, 9))
        populate()

    def remove_mod(self, ident, selected_version):
        self.store.remove(ident, selected_version)
        self.refresh()
        self.state.set(tr("已从当前配置档移出。可通过「添加」重新选用。"))

    def set_version(self, mod_id, ver):
        chosen = dict(self.store.selected)
        if chosen.get(mod_id) == ver:
            chosen.pop(mod_id)
        else:
            chosen[mod_id] = ver
        self.store.resolve(chosen, inspect_only=True)
        self.save_enabled(self.store.state["selected"], chosen)
        self.state.set(tr("启停设置已保存，下一次及后续启动均使用此设置。"))
        self.refresh()

    def save_enabled(self, profile, chosen):
        self.store.change_members(profile, dict(self.store.state["members"][profile]), chosen)

    def workspace_identity(self):
        account = self.accounts.account
        return (self.sync.model.data.get("bound") if self.sync else None,
                account["account_id"] if account else None, self._account_epoch, ACTIVE_GAME)

    def switch_game(self):
        selected = next((ident for ident, title in game_labels().items() if title == self.game_choice.get()), ACTIVE_GAME)
        if selected == ACTIVE_GAME:
            return
        try:
            activity = self.game_activity(game_pids(), time.monotonic())
            if activity != "idle" or self.agent or game_pids(all_games=True):
                raise RuntimeError(shop_t("请先退出正在运行的游戏，再切换游戏。", "Close the running game before switching."))
            workflow = getattr(self.catalog_window, "_upload_workflow", None)
            maintenance = getattr(self, "maintenance_window", None)
            if (self.update_busy or self.mod_downloads or self.active_library_downloads or self.mod_update_busy
                    or self.report_busy or self.account_ui.busy or self.subscriptions.busy
                    or self.sync is not None and self.sync.busy
                    or workflow is not None and not workflow.finished
                    or maintenance is not None and maintenance.busy):
                raise RuntimeError(shop_t("当前操作尚在处理，请稍后切换游戏。", "Wait for the current operation before switching games."))
            if self.sync is not None:
                self.sync.capture()
            self.save_window_layout()
            path = GLOBAL_ROOT / "game-selection.json"
            previous = path.read_bytes() if path.is_file() else None
            put_json(path, {"game_id": selected})
            command = [sys.executable]
            if not getattr(sys, "frozen", False):
                command.append(str(Path(__file__).resolve()))
            command += ["--game-id", selected]
            try:
                subprocess.Popen(command, env=app_update.spawn_env())
            except OSError:
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic(path, previous)
                raise
            self.root.destroy()
        except (RuntimeError, OSError, ValueError):
            self.game_choice.set(game_labels()[ACTIVE_GAME])
            raise

    def locate_game(self):
        override = self.store.state.get("steam_override", "")
        try:
            return steam_game(override, game_override=self.store.state.get("game_directory", ""))
        except SteamLocationError as error:
            game_path = self.store.state.get("game_directory", "")
            raise RuntimeError(str(error) + ("\n" + game_path if game_path else "")) from error
        except RuntimeError:
            folder = filedialog.askdirectory(title=tr("选择游戏目录"), parent=self.root)
            if not folder:
                raise RuntimeError(tr("未找到游戏，请在设置中选择包含游戏 EXE 的目录。"))
            try:
                result = steam_game(override, game_override=folder)
                self.store.set_game_directory(folder)
            except (OSError, RuntimeError, ValueError) as exc:
                raise RuntimeError(tr("游戏目录不可用：{path}\n{reason}", path=folder, reason=str(exc))) from exc
            return result

    def launch(self, vanilla=False):
        activity = self.game_activity(game_pids(), time.monotonic())
        if activity == "running":
            raise RuntimeError(tr("请先退出正在运行的游戏"))
        if activity == "starting":
            raise RuntimeError(tr("正在等待 Steam 启动游戏，请勿重复启动。"))
        if activity == "finishing":
            raise RuntimeError(tr("正在收尾上一次游戏，请稍后重试。"))
        self.feedback_error = None
        self.feedback_path_failure = {}
        self.feedback_path_detail = None
        self._feedback_path_error_id = None
        clear_failure(ROOT)
        steam, game = self.locate_game()
        managed = not vanilla
        chosen = [] if vanilla else self.store.resolve()
        online = ACTIVE_GAME == "ce2" and any(meta["id"] == ONLINE for meta, _ in chosen)
        maps = managed and ACTIVE_GAME == "ce2" and any(meta["id"] == MAP_MOD for meta, _ in chosen)
        directory = ROOT / "runs" / uuid4().hex
        directory.mkdir(parents=True)
        expected = {meta["id"]: meta["version"] for meta, _ in chosen}
        try:
            identity = game_identity(game)
        except OSError:
            identity = None, ""
        self.set_game_identity(identity)
        self.journal = Journal(directory.name, VERSION, self.installed_game_build,
                               ({"id": k, "version": v} for k, v in expected.items()), automatic=online and self.preferences["automatic_diagnostics"])
        self.journal.record("launch")
        put_json(ROOT / "recent-runtime.json", {"session": directory.name, "mods": []})
        endpoint = None
        map_bridge_failed = False
        public_trust = None
        try:
            if managed:
                stage(self.store, chosen, directory, game_hash=self.installed_game_hash)
                bootstrap(game, BOOTSTRAP_ROOT)
            if maps:
                try:
                    public_trust = MapPublicTrust.create(self.service, directory)
                except (OSError, ValueError, RuntimeError):
                    public_trust = None
                try:
                    bridge = MapBridge(self.service, self.accounts, directory,
                                       lambda: self.events.put((self.focus_map_account, bridge)))
                    self.map_bridge = bridge
                    bridge.start()
                except (OSError, ValueError, RuntimeError):
                    self.stop_map_bridge()
                    map_bridge_failed = True
            if online:
                from online_agent import Agent
                from agent_telemetry import inventory_projection
                try:
                    telemetry_lock = read_json(directory / "profile.lock.json")
                except (OSError, ValueError):
                    telemetry_lock = {"mods": []}

                def telemetry_inventory():
                    session = self.session
                    if not session or session["directory"] != directory or not session["receipt"]:
                        return None
                    return inventory_projection({"mods": list(session["loaded"].values())}, telemetry_lock)

                agent = Agent(self.service.base, self.journal,
                    lambda: self.events.put((self.focus_diagnostics, None)),
                    on_network_summary=lambda records: put_json(directory / "network-summary.json", records),
                    telemetry_version=VERSION, telemetry_inventory=telemetry_inventory,
                    on_map_requirements=lambda request: self.events.put(
                        (self.offer_map_requirements, (agent, directory, request))))
                self.agent = agent
                endpoint = agent.start()
            process = launch_game(steam, game, directory, managed=managed, endpoint=endpoint,
                                  map_public_trust=public_trust is not None)
        except Exception as exc:
            if public_trust:
                public_trust.discard()
            self.stop_agent()
            self.stop_map_bridge()
            self.journal.record("launch_failed", exception=type(exc).__name__, **path_failure_fields(exc))
            self.capture_path_failure(exc)
            self.flush_auto()
            raise
        self.session = {"directory": directory, "start": time.monotonic(), "game_started": None, "managed": managed,
                        "expected": expected, "loaded": {}, "receipt": False, "reported": False, "loader_seen": False,
                        "watch_pid": None, "watching_exit": False, "exit_code": None,
                        "absent_since": None, "waiting_notice": False, "log_offset": 0,
                        "loader_directory": getattr(process, "ce2_loader_session", directory),
                        "map_public_trust": public_trust}
        self.state.set(tr("正在启动游戏并等待运行回执…") if managed else tr("正在启动 Steam 原版…"))
        if map_bridge_failed:
            self.state.set(shop_t("正在启动游戏；地图账号代理不可用。",
                                  "Starting game; map account bridge unavailable."))
        elif maps and public_trust is None:
            self.state.set(shop_t("正在启动游戏；地图匿名直连尚未配置。",
                                  "Starting game; anonymous map fallback is not configured."))
        self.refresh()

    def focus_diagnostics(self, _):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.state.set(tr("可点击底部「反馈问题」查看并提交脱敏诊断。"))

    def stop_agent(self):
        if self.agent:
            agent, self.agent = self.agent, None
            threading.Thread(target=agent.close, daemon=True).start()

    def focus_map_account(self, bridge):
        if bridge is not self.map_bridge or self._closing:
            return
        self.root.deiconify()
        self.root.lift()
        self.account_ui.map_account()

    def offer_map_requirements(self, event):
        from map_requirements import exact_packages
        from manager_subscriptions import controller

        agent, directory, request = event

        def current():
            session = self.session
            return (not self._closing and self.agent is agent and session is not None
                    and session["directory"] == directory and ACTIVE_GAME == "ce2")

        if not current():
            return
        subscriptions = controller(self)
        if self.map_requirement_pending is not None or subscriptions.busy:
            self.state.set(shop_t("订阅任务正在进行，请完成后重试。", "A subscription is in progress. Try again afterward."))
            return
        marker = object()
        self.map_requirement_pending = marker
        self.state.set(shop_t("正在核对地图所需 Mod 的确切版本…", "Checking exact map-required Mod versions…"))

        def ready(items):
            if self.map_requirement_pending is not marker:
                return
            self.map_requirement_pending = None
            if not current():
                return

            def completed():
                self.state.set(shop_t(
                    "地图所需 Mod 已处理。请选用并启用要求的版本，重新启动游戏后进入房间。",
                    "Map-required Mods processed. Select and enable the required versions, then restart and rejoin."))

            subscriptions.subscribe_map_requirements(items, self.root, completed)

        def failed(message):
            if self.map_requirement_pending is marker:
                self.map_requirement_pending = None
                if current():
                    self.state.set(shop_t("地图所需 Mod 取得失败：", "Map-required Mods unavailable: ") + message)

        self.later(lambda: exact_packages(self.service, request, current=current), ready, failed)

    def stop_map_bridge(self):
        if self.map_bridge:
            bridge, self.map_bridge = self.map_bridge, None
            try:
                bridge.close()
            except OSError:
                pass

    def game_activity(self, pids, now):
        """Release a stale session only after a successful process snapshot."""
        if pids:
            return "running"
        session = self.session
        if session is None:
            return "idle"
        if session["game_started"] is None:
            if now - session["start"] < STEAM_START_TIMEOUT:
                return "starting"
            self.game_exited(session, None)
            return "idle"
        if session["watching_exit"]:
            if session["absent_since"] is None:
                session["absent_since"] = now
            if now - session["absent_since"] < EXIT_CODE_GRACE:
                return "finishing"
        self.game_exited(session, session["exit_code"])
        return "idle"

    def watch_game(self, session, pids, now):
        import psutil

        if session["game_started"] is None:
            session["game_started"] = now
            if not session["managed"]:
                self.state.set(tr("游戏正在运行。"))
        session["absent_since"] = None
        if session.get("map_public_trust"):
            session["map_public_trust"].note_game(pids)
        if session["watch_pid"] in pids:
            return
        pid = min(pids)
        session["watch_pid"], session["watching_exit"], session["exit_code"] = pid, False, None
        try:
            process = psutil.Process(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return
        session["watching_exit"] = True

        def finished(code):
            if self.session is session and session["watch_pid"] == pid:
                session["watching_exit"] = False
                session["exit_code"] = code

        self.later(process.wait, finished, lambda _: finished(None))

    def monitor(self):
        if self.session:
            session = self.session
            now, pids = time.monotonic(), game_pids()
            activity = self.game_activity(pids, now)
            if activity == "running":
                self.watch_game(session, pids, now)
                self.monitor_runtime(session, now)
            elif (activity == "starting" and not session["waiting_notice"]
                  and now - session["start"] >= RUNTIME_RECEIPT_TIMEOUT):
                session["waiting_notice"] = True
                self.state.set(tr("仍在等待 Steam 启动游戏。可关闭管理器结束等待。"))
        self.flush_auto()

    def monitor_runtime(self, session, now):
        try:
            runtime = session["directory"] / "runtime.json"
            if ACTIVE_GAME == "ce2" and session["managed"] and not session["receipt"] and runtime.is_file():
                mods = read_json(runtime)["mods"]
                if not isinstance(mods, list) or any(not isinstance(mod, dict) or
                        not isinstance(mod.get("id"), str) or not isinstance(mod.get("version"), str)
                        or type(mod.get("ready")) is not bool for mod in mods):
                    raise ValueError("Invalid runtime receipt")
                session["loaded"] = {mod["id"]: mod for mod in mods}
                session["receipt"] = True
                missing = {k for k, v in session["expected"].items()
                           if not session["loaded"].get(k, {}).get("ready") or
                           session["loaded"][k]["version"] != v}
                if missing:
                    self.journal.record("load_failed")
                else:
                    self.journal.record("ready")
                if missing:
                    self.state.set(tr("部分 Mod 加载失败"))
                elif session["expected"]:
                    self.state.set(tr("Mod 实际加载回执已收到"))
                else:
                    self.state.set(tr("游戏运行回执已收到"))
                self.refresh()
                put_json(ROOT / "recent-runtime.json", {"session": session["directory"].name,
                                                        "mods": runtime_snapshot(session)})
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.feedback_error = type(error).__name__
        try:
            log = session["directory"] / "BepInEx/LogOutput.log"
            if log.is_file():
                with log.open("rb") as stream:
                    stream.seek(session["log_offset"])
                    chunk = stream.read(128 * 1024)
                    boundary = chunk.rfind(b"\n")
                    if boundary >= 0:
                        session["log_offset"] += boundary + 1
                for line in chunk[:boundary + 1].decode("utf-8", "replace").splitlines():
                    if ACTIVE_GAME == "rivals":
                        if "Chainloader startup complete" in line and not session.get("loader_seen"):
                            session["loader_seen"] = True
                            session["reported"] = True
                            self.state.set(shop_t("Rivals 加载器报告启动完成，单个 Mod 状态待核实。",
                                                  "Rivals loader reports startup complete; individual Mod states are unverified."))
                            self.refresh()
                        continue
                    event = re.search(r"CE2_EVENT ([a-z_]+)(?: ([A-Za-z]+Exception))?", line)
                    if event:
                        self.journal.record(event[1], exception=event[2])
                    elif "CE2_LOAD_FAILED " in line:
                        self.journal.record("load_failed")
        except OSError as error:
            self.feedback_error = type(error).__name__
        if (session["managed"] and not session["receipt"] and not session["reported"]
                and now - session["game_started"] >= RUNTIME_RECEIPT_TIMEOUT):
            session["reported"] = True
            if ACTIVE_GAME == "ce2":
                self.journal.record("load_failed")
                self.state.set(tr("游戏正在运行，但未收到运行回执。"))
            else:
                self.state.set(shop_t("Rivals 正在运行，未收到加载器完成日志，加载情况待核实。",
                                      "Rivals is running; no loader completion log has been observed."))

    def save_recent_diagnostics(self):
        if self.journal:
            try:
                put_json(ROOT / "recent-diagnostics.json", self.journal.payload())
            except (OSError, ValueError) as error:
                self.feedback_error = type(error).__name__

    def game_exited(self, session, code, *, cancelled=False):
        if self.session is not session:
            return
        self.session = None
        self.map_requirement_pending = None
        self.stop_agent()
        self.stop_map_bridge()
        public_trust = session.get("map_public_trust")
        # A Steam timeout without an observed game is still a pending launch.
        # Keep the public descriptor and its launch alias for a delayed start.
        pending_public_start = public_trust is not None and session.get("game_started") is None
        if not cancelled and public_trust and not pending_public_start:
            public_trust.discard()
        if cancelled:
            status = "已结束等待 Steam 启动。"
        elif session["game_started"] is None:
            self.journal.record("launch_failed")
            status = "等待 Steam 启动超时，未检测到游戏进程。可以重试。"
        elif code not in (None, 0):
            self.journal.record("game_crash")
            status = "游戏异常退出，可通过「反馈问题」提交最近一次诊断。"
        else:
            if session["managed"] and not session["receipt"]:
                self.journal.record("load_failed")
            status = "游戏已退出，可通过「反馈问题」提交最近一次诊断。"
        self.save_recent_diagnostics()
        if not cancelled and not pending_public_start:
            try:
                cleanup_alias(session.get("loader_directory", session["directory"]), session["directory"])
            except OSError:
                pass
        # Steam can still use the staged path after the user stops waiting.
        self.state.set(tr(status))
        self.refresh()

    def flush_auto(self):
        if ACTIVE_GAME != "ce2" or not self.journal:
            return
        journal = self.journal
        if journal.automatic and journal.pending and not self.report_busy and self.service.base:
            self.save_recent_diagnostics()
            self.report_busy = True
            def done(report):
                self.report_busy = False
                if report:
                    self.state.set(tr("已自动提交诊断 ") + report)
            self.later(lambda: journal.submit(self.service), done, lambda _: done(None))

    def upload(self):
        if self.report_busy:
            raise RuntimeError(tr("已有诊断正在上传"))
        if not self.service.base:
            raise RuntimeError(tr("诊断服务器尚未配置"))
        current = self.journal
        recent_file = ROOT / "recent-diagnostics.json"
        recent = current.payload() if current else read_json(recent_file) if recent_file.is_file() else {}
        recent = failure_recent(recent, self.feedback_path_failure)
        runtime_file = ROOT / "recent-runtime.json"
        saved = read_json(runtime_file) if runtime_file.is_file() else {}
        runtime = runtime_snapshot(self.session) if self.session else (
            saved.get("mods", []) if isinstance(saved, dict) and saved.get("session") == recent.get("session") else []
        )
        game = self.installed_game_build if self.installed_game_hash else recent.get("game", "")
        recent_id = recent.get("session")
        logs, truncated = loader_log(ROOT, recent_id)
        network = []
        if isinstance(recent_id, str) and HEX.fullmatch(recent_id):
            try:
                network = read_json(ROOT / "runs" / recent_id / "network-summary.json")
            except (OSError, ValueError):
                pass
        if not isinstance(network, list):
            network = []
        if self.feedback_error:
            logs.append({"level": "error", "source": "manager", "exception": self.feedback_error})
        report = feedback_report(VERSION, game, self.store.current_members, self.store.selected,
                                 self.store.packages, runtime, recent, self.feedback_error,
                                 logs=logs, truncated=truncated, network_summary=network)
        if report["schema"] != 2:
            raise RuntimeError(tr("当前构建未接入手动反馈格式"))
        self.feedback_form(report)

    def feedback_form(self, report):
        if self.feedback_window is not None and self.feedback_window.winfo_exists():
            self.feedback_window.deiconify()
            self.feedback_window.lift()
            return
        window = self.feedback_window = tk.Toplevel(self.root)
        window.title(tr("反馈问题"))
        window.configure(bg=BG)
        window.transient(self.root)
        bounds = {"width": 640, "height": 490, "x": self.root.winfo_x() + 24, "y": self.root.winfo_y() + 24}
        rect, minimum = fit_window(bounds, work_areas(window), minimum=(360, 270))
        window.minsize(*minimum)
        place_window(window, rect)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1)
        body = ModList(window)
        body.grid(row=0, column=0, sticky="nsew", padx=12, pady=(12, 4))
        content = body.content
        content.columnconfigure(0, weight=1)
        heading = label(content, tr("问题描述（可选，最多 2,000 字符）"), background=PANEL, bold=True)
        heading.grid(row=0, column=0, sticky="w", padx=10, pady=(10, 4))
        description = tk.Text(content, height=5, width=1, wrap="word", undo=True,
                              bg=BG, fg="#edf4f2", insertbackground="#edf4f2", relief="flat",
                              highlightbackground=BORDER, highlightcolor=MINT, highlightthickness=1,
                              padx=6, pady=5)
        description.grid(row=1, column=0, sticky="ew", padx=10)
        summary = label(content, background=PANEL, color=MUTED, justify="left")
        summary.grid(row=2, column=0, sticky="ew", padx=10, pady=(8, 9))
        support = label(content, tr("备用支持邮箱：colsuaustyn099@gmail.com"),
                        background=PANEL, color=MUTED, justify="left")
        support.grid(row=6, column=0, sticky="ew", padx=10, pady=(4, 10))
        support.bind("<Configure>", lambda event: support.configure(wraplength=max(80, event.width - 4)))
        if self.feedback_path_detail is not None:
            ttk.Button(content, text=tr("查看本机错误详情"), command=self.local_error_details).grid(
                row=7, column=0, sticky="w", padx=10, pady=(0, 10))
        summary.bind("<Configure>", lambda event: summary.configure(wraplength=max(80, event.width - 4)))
        from feedback_author_ui import RecipientSelector, submit_manual_feedback
        recipients = RecipientSelector(self, content, report)
        recipients.frame.grid(row=8, column=0, sticky="ew", padx=10, pady=(4, 10))

        attach_header = tk.Frame(content, bg=PANEL)
        attach_header.grid(row=3, column=0, sticky="ew", padx=10)
        attach_title = label(attach_header, tr("图片附件"), background=PANEL, bold=True)
        attach_title.pack(side="left")
        count = label(attach_header, background=PANEL, color=MUTED)
        count.pack(side="left", padx=7)
        help_text = label(content, tr("Ctrl+V 粘贴截图，或点击 + 选择图片。截图请先遮盖私人信息。"),
                          background=PANEL, color=MUTED, justify="left")
        help_text.grid(row=4, column=0, sticky="ew", padx=10, pady=(4, 6))
        help_text.bind("<Configure>", lambda event: help_text.configure(wraplength=max(80, event.width - 4)))
        attachment_list = tk.Frame(content, bg=PANEL)
        attachment_list.grid(row=5, column=0, sticky="ew", padx=10, pady=(0, 8))
        images = []
        remove_buttons = []
        sending = False
        notice = tk.StringVar(master=window)

        actions = tk.Frame(window, bg=BG)
        actions.grid(row=1, column=0, sticky="ew", padx=12, pady=(4, 10))
        actions.columnconfigure(0, weight=1)
        status = label(actions, textvariable=notice, color=MUTED, justify="left")
        status.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        status.bind("<Configure>", lambda event: status.configure(wraplength=max(70, event.width - 4)))

        def data_for(source):
            data = project({**report, "description": source})
            data.update(recipients.values())
            data["share_images"] = bool(images)
            while len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_REPORT_BYTES:
                if not data["logs"]:
                    raise ValueError(tr("反馈超过服务允许的大小。"))
                data["logs"].pop(0)
                data["logs_truncated"] = True
            return data

        def refresh_summary(data):
            mods = data["mod_state"]
            summary.configure(text=(
                tr('一并发送：配置 {value0} 项，启用 {value1} 项，加载 {value2} 项，脱敏日志 {value3} 条。', value0=sum((row['selected'] for row in mods)), value1=sum((row['enabled'] for row in mods)), value2=sum((row['loaded'] == 'loaded' for row in mods)), value3=len(data['logs']))
            ))

        def controls():
            description.configure(state="disabled" if sending else "normal")
            recipients.enabled(not sending)
            send.state(["disabled" if sending else "!disabled"])
            full = len(images) >= MAX_ATTACHMENTS or sum(len(item.data) for item in images) >= MAX_ATTACHMENT_BYTES
            add.state(["disabled" if sending or full else "!disabled"])
            for button in remove_buttons:
                button.state(["disabled" if sending else "!disabled"])

        def wheel_on(widget):
            widget.bind("<MouseWheel>", body.wheel)

        def redraw_images():
            for child in attachment_list.winfo_children():
                child.destroy()
            remove_buttons.clear()
            count.configure(text=f"{len(images)} / {MAX_ATTACHMENTS}")
            for index, item in enumerate(images):
                row = tk.Frame(attachment_list, bg=BG)
                row.pack(fill="x", pady=(0, 4))
                with Image.open(io.BytesIO(item.data)) as picture:
                    picture.thumbnail((100, 58))
                    thumb = ImageTk.PhotoImage(picture, master=window)
                photo = tk.Label(row, image=thumb, bg=BG, bd=0)
                photo.image = thumb
                photo.pack(side="left", padx=7, pady=4)
                meta = label(row, tr('图片 {value0} · {value1:.0f} KB', value0=index + 1, value1=len(item.data) / 1024), color=MUTED)
                meta.pack(side="left", padx=5)
                button = ttk.Button(row, text=tr("移除"), command=lambda i=index: remove(i))
                button.pack(side="right", padx=6)
                remove_buttons.append(button)
                for widget in (row, photo, meta, button):
                    wheel_on(widget)
            controls()

        def remove(index):
            if not sending:
                del images[index]
                notice.set("")
                redraw_images()

        def attach(item):
            if len(images) >= MAX_ATTACHMENTS:
                raise ValueError(tr('最多添加 {value0} 张图片。', value0=MAX_ATTACHMENTS))
            if sum(len(image.data) for image in images) + len(item.data) > MAX_ATTACHMENT_BYTES:
                raise ValueError(tr("附件合计不得超过 6 MiB。"))
            images.append(item)

        def choose():
            paths = filedialog.askopenfilenames(parent=window, title=tr("选择反馈图片"),
                                               filetypes=((tr("PNG、JPEG 图片"), "*.png *.jpg *.jpeg"),))
            if not paths:
                return
            added, failures = 0, 0
            last_error = ""
            for path in paths:
                if len(images) >= MAX_ATTACHMENTS:
                    last_error = tr('最多添加 {value0} 张图片。', value0=MAX_ATTACHMENTS)
                    failures += 1
                    break
                try:
                    attach(read_feedback_image(Path(path)))
                except (OSError, ValueError) as exc:
                    failures += 1
                    last_error = str(exc)
                else:
                    added += 1
            redraw_images()
            notice.set((tr("部分图片未添加：") if added else tr("未添加图片：")) + last_error if failures
                       else tr('已添加 {value0} 张图片。', value0=added))

        def paste(_event):
            if sending:
                return "break"
            try:
                item = clipboard_feedback_image()
                if item is None:
                    return None
                attach(item)
            except (OSError, ValueError) as exc:
                notice.set(tr("无法粘贴图片：") + str(exc))
            else:
                redraw_images()
                notice.set(tr("已粘贴截图。"))
            return "break"

        def submit():
            nonlocal sending
            if self.report_busy:
                notice.set(tr("已有诊断正在上传。"))
                return
            source = description.get("1.0", "end-1c")
            if len(source) > 2000:
                notice.set(tr("请将问题描述缩短至 2,000 字符。"))
                return
            try:
                data = data_for(source)
            except ValueError as exc:
                notice.set(str(exc))
                return
            refresh_summary(data)
            safe_description = data.get("description", "")
            if safe_description != source.strip():
                description.replace("1.0", "end", safe_description)
                notice.set(tr("描述中的可识别信息已隐藏，请核对后再次提交。"))
                return
            sending = self.report_busy = True
            submitted_images = tuple(images)
            controls()
            notice.set(tr("正在提交反馈…"))

            def done(ident):
                self.report_busy = False
                self.state.set(tr("反馈报告编号 ") + ident)
                if window.winfo_exists():
                    window.destroy()

            def failed(message):
                nonlocal sending
                sending = self.report_busy = False
                self.state.set(tr("上传失败：") + message)
                if window.winfo_exists():
                    notice.set(tr("上传失败：") + message)
                    controls()

            self.later(lambda: submit_manual_feedback(self.service, data, submitted_images), done, failed)

        send = ttk.Button(actions, text=tr("提交反馈"), style="Primary.TButton", command=submit)
        send.grid(row=0, column=1, sticky="e")
        add = ttk.Button(attach_header, text="+", width=4, command=choose)
        add.pack(side="right")
        # Widget-level binding runs before the Text class; normal text paste keeps its default.
        description.bind("<<Paste>>", paste)
        window.bind("<Control-v>", lambda event: None if event.widget is description else paste(event))
        for widget in (body.canvas, content, heading, summary, help_text, attach_header,
                       attach_title, count, add, attachment_list):
            wheel_on(widget)
        refresh_summary(data_for(""))
        redraw_images()
        description.focus_set()

    def check_update(self, quiet=False):
        if self.update_busy:
            return
        if not self.service.base and self.release_mirror is None:
            if not quiet:
                self.state.set(self.release_mirror_error or tr("更新服务器尚未配置"))
            return
        self.update_busy = True
        if not quiet:
            self.state.set(tr("正在检查应用更新…"))

        def result(release):
            self.update_busy = False
            if not release["newer"]:
                if not quiet:
                    self.state.set(tr("当前管理器已是最新版") if release["available"] else tr("当前渠道尚未发布应用更新"))
                return
            if quiet and self.last_notice == release["version"]:
                return
            self.last_notice = release["version"]
            self.update.set(tr('应用 {value0} → {value1}', value0=VERSION, value1=release['version']))
            if messagebox.askyesno(tr("应用更新"), f'{VERSION} → {release["version"]}\n\n'
                                  + release["notes"] + tr("\n\n现在下载并安装？"), parent=self.root):
                self.guard(self.install_update)(release)

        def failure(message):
            self.update_busy = False
            if not quiet:
                self.state.set(tr("检查应用更新失败：") + message)

        self.later(lambda: signed_release.check_release(self.service, self.release_mirror), result, failure)

    def check_mod_update(self, ident, installed_version):
        if ident in self.mod_update_busy:
            return
        package = self.store.packages.get((ident, installed_version))
        if package and package[0].get("source_format") == "rivals_mod_json":
            self.state.set(shop_t("历史包缺少可靠作者信息。请通过合法新包手动升级。",
                                  "Legacy package authorship is unverified. Import an authorized new release manually."))
            return
        name = package[0]["label"] if package else ident
        profile = self.store.state["selected"]
        workspace = self.workspace_identity()
        self.mod_update_busy.add(ident)
        self.state.set(tr('正在检查 {value0} 的更新…', value0=name))

        def finished(message):
            self.mod_update_busy.discard(ident)
            self.state.set(message)

        def result(payload):
            items, _ = payload
            if workspace != self.workspace_identity() or profile not in self.store.state["profiles"]:
                finished(shop_t("配置空间已变化，请重新检查更新。", "The profile workspace changed. Check for updates again."))
                return
            if not items:
                finished(tr('商店尚无 {value0} 的版本。', value0=name))
                return
            newest = items[0]
            target = newest["version"]
            self.latest_remote[ident.casefold()] = target
            self.refresh()
            if package and version(target) <= version(installed_version):
                finished(tr('{value0} 已是最新版本。', value0=name))
                return
            if not messagebox.askyesno(tr("Mod 更新"), tr('{value0}\n{value1} → {value2}\n\n下载并应用到当前配置档？', value0=name, value1=installed_version, value2=target),
                                       parent=self.root):
                finished(tr("已取消更新。"))
                return

            def installed():
                applied = False
                if (workspace == self.workspace_identity()
                        and self.store.state["members"].get(profile, {}).get(ident) == installed_version):
                    try:
                        self.store.add(profile, [(ident, target)])
                        applied = True
                    except (OSError, ValueError) as exc:
                        finished(tr('已下载 {value0}。应用到配置档失败：{value1}', value0=target, value1=exc))
                        return
                self.refresh()
                finished(tr("{value0} 已更新至 {value1}。", value0=name, value1=target) if applied
                         else tr('{value0} {value1} 已下载。', value0=name, value1=target))

            self.download_mod(newest, installed, lambda message: finished(tr("更新失败：") + message))

        self.later(lambda: self.catalog_entries(ident=ident), result, lambda message: finished(tr("检查更新失败：") + message))

    def catalog_entries(self, query="", offset=0, ident="", ids=(), tags=(), scope="", sort="updated_at", order="desc"):
        params = {"q": query, "offset": offset, "sort": sort, "order": order}
        if tags:
            params["tags"] = ",".join(tags)
        if scope:
            params["scope"] = scope
        if ids or ident:
            params["id"] = list(ids) or [ident]
        route = "/ce2/v1/shop/mods?" + urlencode(params, doseq=True)
        result = self.service.json(route)
        items, total = result.get("packages"), result.get("total")
        if not isinstance(items, list) or type(total) is not int or len(items) > 40 or total < len(items):
            raise ValueError(tr("商店清单格式无效"))
        valid = []
        for item in items:
            if not isinstance(item, dict) or not all(
                isinstance(item.get(field), str) for field in ("id", "name", "author", "sha256")
            ) or not re.fullmatch(r"[a-f0-9]{64}", item["sha256"]):
                continue
            try:
                version(item.get("version"))
            except ValueError:
                continue
            valid.append(display_mod(item))
        return valid, total

    def invalidate_mod_downloads(self, keys):
        for key in keys:
            marker = tuple(key)
            self.library_epochs[marker] = self.library_epochs.get(marker, 0) + 1

    def download_mod(self, item, done, failure):
        if self._closing:
            return
        if item.get("game_id", "ce2") != self.store.game_id:
            failure(tr("服务返回了另一款游戏的 Mod"))
            return
        sha = item["sha256"]
        existing = self.store.packages.get((item["id"], item["version"]))
        if existing and existing[0]["sha256"] == sha:
            done()
            return
        key = item["id"], item["version"]
        generation = self.library_epochs.get(key, 0)
        request_key = (*key, sha, generation)
        shared = self._download_waiters.get(request_key)
        if shared is not None:
            shared["listeners"].append((done, failure))
            return
        operation = uuid4().hex
        shared = {"listeners": [(done, failure)], "path": None}
        self._download_waiters[request_key] = shared
        self.active_library_downloads.add(operation)

        def finish(message=None):
            self.active_library_downloads.discard(operation)
            self._download_waiters.pop(request_key, None)
            listeners, shared["listeners"] = shared["listeners"], []
            if not self._closing:
                for success, failed in listeners:
                    self.guard(failed)(message) if message is not None else self.guard(success)()
                self.refresh_mod_views()

        def download():
            path = ROOT / "downloads" / (sha + "-" + uuid4().hex + ".zip")
            shared["path"] = path
            self.service.download("/ce2/v1/mods/package/" + sha, path, item)
            if self._closing:
                path.unlink(missing_ok=True)
            return path

        def install(path):
            try:
                if self.library_epochs.get(key, 0) != generation:
                    finish(tr("该版本已卸载，已取消此前的下载应用。"))
                    return
                self.store.install(path, expected=item)
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
                finish(tr(str(exc)))
                return
            finally:
                self.active_library_downloads.discard(operation)
                path.unlink(missing_ok=True)
            finish()

        def failed(message):
            finish(message)

        self.refresh_mod_views()
        self.later(download, install, failed)

    def install_update(self, release):
        def check_idle():
            if game_pids(all_games=True):
                raise RuntimeError(tr("请先退出游戏和房间，再安装程序更新"))
            activity = self.game_activity(game_pids(), time.monotonic())
            if activity == "starting":
                raise RuntimeError(tr("正在等待 Steam 启动游戏，程序更新已延后。"))
            if activity != "idle" or self.agent:
                raise RuntimeError(tr("请先退出游戏和房间，再安装程序更新"))

        check_idle()
        self.update_busy = True
        self.state.set(tr("正在下载并校验程序更新…"))
        dest = GLOBAL_ROOT / "downloads" / (release["sha256"] + ".exe")
        def ready(_):
            self.update_busy = False
            check_idle()
            self.save_window_layout()
            self.state.set(app_update.prepare(dest, release, GLOBAL_ROOT))
            self.root.destroy()
        def failed(message):
            self.update_busy = False
            self.state.set(tr("更新失败：") + message)
        self.later(lambda: signed_release.download_release(self.service, self.release_mirror, release, dest), ready, failed)

    @staticmethod
    def list_table(window, columns, *, select="browse"):
        panel = tk.Frame(window, bg=BG)
        panel.pack(fill="both", expand=True, padx=14)
        rows = ttk.Treeview(panel, columns=[key for key, _, _ in columns], show="headings", selectmode=select)
        for key, title, width in columns:
            rows.heading(key, text=title)
            rows.column(key, width=width, stretch=key == "name")
        bar = ttk.Scrollbar(panel, orient="vertical", command=rows.yview)
        rows.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        horizontal = ttk.Scrollbar(panel, orient="horizontal", command=rows.xview)
        rows.configure(xscrollcommand=horizontal.set)
        horizontal.pack(side="bottom", fill="x")
        rows.pack(fill="both", expand=True)
        return rows

    @staticmethod
    def standard_path():
        filename = "Mod包格式_en.md" if get_language() == "en" else "Mod包格式.md"
        bundled = RESOURCE / filename
        if bundled.is_file():
            return bundled
        return Path(__file__).with_name(bundled.name)

    def open_standard(self):
        window = open_help(self.root, RESOURCE, "developer", get_language())
        if ACTIVE_GAME == "rivals":
            self.select_help_document(window, f"developer-rivals-{get_language()}")
        return window

    def upload_mod(self, window, notice, busy, completed):
        from manager_publishing import upload_mod
        return upload_mod(self, window, notice, busy, completed)

    def uninstall_local_mod(self, owner, ident="", refreshed=lambda: None):
        window = tk.Toplevel(owner)
        window.title(tr("卸载本地 Mod"))
        window.configure(bg=BG)
        window.geometry("680x490")
        window.minsize(500, 360)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(3, weight=1)
        identifiers = sorted({key[0] for key in self.store.packages})
        selected_id = tk.StringVar(window, value=ident if ident in identifiers else next(iter(identifiers), ""))
        selector = ttk.Combobox(window, textvariable=selected_id, values=identifiers, state="readonly")
        selector.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        label(window, tr("选择要卸载的已安装版本。"), color=MUTED).grid(row=1, column=0, sticky="w", padx=14)
        versions = ttk.Treeview(window, columns=("version", "name"), show="headings", selectmode="extended", height=5)
        versions.heading("version", text=tr("版本"))
        versions.heading("name", text=tr("名称"))
        versions.column("version", width=100, stretch=False)
        versions.column("name", width=400)
        versions.grid(row=2, column=0, sticky="ew", padx=14, pady=7)
        preview = tk.Text(window, height=7, wrap="word", bg=PANEL, fg="#edf4f2", state="disabled")
        preview.grid(row=3, column=0, sticky="nsew", padx=14)
        status = tk.StringVar(window)
        status_label = label(window, textvariable=status, color=MUTED, wraplength=620, justify="left")
        status_label.grid(row=4, column=0, sticky="ew", padx=14, pady=6)
        status_label.bind("<Configure>", lambda event: status_label.configure(wraplength=max(100, event.width - 4)))
        available = {}

        def selection():
            return [available[key] for key in versions.selection() if key in available]

        def show_plan(_event=None):
            keys = selection()
            execute.state(["!disabled" if keys else "disabled"])
            lines = []
            if keys:
                try:
                    plan = self.store.uninstall_plan(keys)
                except (OSError, RuntimeError, ValueError) as exc:
                    status.set(str(exc))
                    execute.state(["disabled"])
                    return
                for item in plan["packages"]:
                    lines.append(f'{item["label"]} v{item["version"]}\n{item["path"]}')
                    if item["references"]:
                        lines.append(tr("这些配置档正在引用所选版本："))
                    for reference in item["references"]:
                        states = [tr(text) for field, text in (("member", "当前组成员"), ("enabled", "已启用"),
                                  ("implicit", "隐式依赖")) if reference[field]]
                        lines.append(f'  {reference["profile"]} · ' + " / ".join(states))
                    if not item["references"]:
                        lines.append(tr("无配置档引用。"))
                    lines.append("")
                status.set(tr("将删除 {count} 个 ZIP，共 {size:.2f} MiB。", count=len(plan["packages"]),
                              size=plan["total_bytes"] / 1024**2))
            preview.configure(state="normal")
            preview.delete("1.0", "end")
            preview.insert("1.0", "\n".join(lines))
            preview.configure(state="disabled")

        def populate(_event=None):
            versions.delete(*versions.get_children())
            available.clear()
            keys = sorted((key for key in self.store.packages if key[0] == selected_id.get()),
                          key=lambda key: version(key[1]), reverse=True)
            for index, key in enumerate(keys):
                row = str(index)
                available[row] = key
                versions.insert("", "end", iid=row, values=(key[1], self.store.packages[key][0]["label"]))
            show_plan()
            if not keys:
                status.set(tr("没有可卸载的本地版本。"))

        def uninstall():
            keys = selection()
            if not keys:
                return
            show_plan()
            if "disabled" in execute.state():
                return
            if not messagebox.askyesno(tr("卸载本地 Mod"),
                    tr("确认删除所选本地 ZIP，并移除列出的配置档引用？"), parent=window):
                return
            try:
                self.invalidate_mod_downloads(keys)
                result = self.store.uninstall_packages(keys, remove_references=True)
            except (OSError, RuntimeError, ValueError) as exc:
                status.set(str(exc))
                return
            self.refresh()
            refreshed()
            populate()
            status.set(tr("已卸载所选本地版本。") + (" " + tr("仍有待清理文件，请稍后重试。")
                       if result.get("cleanup_pending") else ""))

        execute = ttk.Button(window, text=tr("卸载本地 Mod"), command=uninstall)
        execute.grid(row=5, column=0, sticky="e", padx=14, pady=(0, 12))
        versions.bind("<<TreeviewSelect>>", show_plan)
        selector.bind("<<ComboboxSelected>>", populate)
        populate()
        return window

    def open_catalog(self):
        from manager_catalog import open_catalog
        return open_catalog(self)

    def subscribe_mod(self, item, owner=None, completed=None):
        from manager_subscriptions import controller
        return controller(self).subscribe_mod(item, owner, completed)

    def subscription_status(self, ident):
        from manager_subscriptions import controller
        return ident in controller(self).state.mods

    def open_subscriptions(self, owner=None, ident=""):
        from manager_subscriptions import open_subscriptions
        return open_subscriptions(self, owner, ident)

    def open_installed_details(self, key):
        package = self.store.packages.get(tuple(key))
        if package is not None:
            from manager_catalog import open_details
            return open_details(self, self.root, package[0])

    def open_messages(self):
        from feedback_author_ui import open_messages
        return open_messages(self)

    def update_message_button(self):
        text = shop_t("消息", "Messages")
        self.message_button.configure(text=text + (f" ({self.message_unread})" if self.message_unread else ""))

    def poll_message_count(self):
        if self.message_count_busy or time.monotonic() - self.message_count_checked < 120:
            return
        self.message_count_checked = time.monotonic()
        from shop_client import identity_current, identity_request, message_identities
        identities = message_identities(self)
        if not identities:
            return
        auth = identities[0]
        self.message_count_busy = True
        def done(payload):
            self.message_count_busy = False
            if not identity_current(auth):
                return
            count = payload.get("unread") if isinstance(payload, dict) else None
            if type(count) is int and count >= 0:
                self.message_unread = count
                self.update_message_button()
        def failed(_message):
            self.message_count_busy = False
        self.later(lambda: identity_request(auth, "/ce2/v1/feedback/messages?limit=1"), done, failed)

    def save_window_layout(self):
        if self.keep_window_layout:
            try:
                put_json(self.window_layout_path, self.window_layout.snapshot())
            except OSError:
                pass

    def close(self):
        if self.session or self.agent:
            pids = game_pids()
            activity = self.game_activity(pids, time.monotonic())
            if activity == "starting":
                message = tr("Steam 可能稍后打开游戏。仍要结束等待并关闭管理器吗？")
                if self.agent:
                    message += "\n\n" + tr("关闭管理器会停止本次联机服务。")
                if not messagebox.askyesno(tr("结束启动等待"), message, parent=self.root, default="no"):
                    return
                activity = self.game_activity(game_pids(), time.monotonic())
                if activity == "running":
                    self.state.set(tr("游戏已启动，请先退出游戏再结束等待。"))
                    return
                if activity == "starting":
                    self.game_exited(self.session, None, cancelled=True)
            elif activity == "running" and self.agent:
                self.state.set(tr("联机服务正在运行。请先退出游戏，再关闭管理器。"))
                return
            elif activity == "running" and self.session and self.session.get("map_public_trust"):
                self.session["map_public_trust"].note_game(pids)
            if activity == "finishing":
                self.game_exited(self.session, self.session["exit_code"])
        self.save_recent_diagnostics()
        if self.sync is not None:
            self.guard(self.sync.capture)()
        self.stop_agent()
        self.stop_map_bridge()
        self.save_window_layout()
        self.root.destroy()

    def _destroyed(self, event):
        if event.widget is not self.root or self._closing:
            return
        self._closing = True
        self.stop_map_bridge()
        if self._poll_after is not None:
            self.root.after_cancel(self._poll_after)
            self._poll_after = None
        if hasattr(self, "subscriptions"):
            self.subscriptions.close()
        for record in self._download_waiters.values():
            record["listeners"].clear()
            path = record["path"]
            if path is not None:
                path.unlink(missing_ok=True)


def main():
    if sys.argv[1:2] == ["--export-admin-device-public"]:
        if len(sys.argv) != 3:
            return 2
        try:
            destination = Path(sys.argv[2])
            if destination.suffix.casefold() != ".json":
                return 2
            public = AccountClient(Service(service_base()), GLOBAL_ROOT).admin_device_public()
            payload = {key: public[key] for key in ("public_key", "device_id")}
            with destination.open("x", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, indent=2) + "\n")
        except (OSError, RuntimeError, ValueError):
            return 2
        return 0
    if "--self-test-datachannel" in sys.argv:
        import asyncio
        from ce2_webrtc.verify_datachannel import main as verify_datachannel
        asyncio.run(verify_datachannel())
        return 0
    if "--apply-app-update" in sys.argv:
        try:
            set_language(read_json(GLOBAL_ROOT / "application-settings.json").get("language", default_language()))
        except (OSError, ValueError, AttributeError):
            pass
        if ADMIN_BUILD:
            return 2
        index = sys.argv.index("--apply-app-update")
        return app_update.run_worker(sys.argv[index + 1])
    probe_admin = "--self-test-shop-admin" in sys.argv
    if probe_admin and not ADMIN_BUILD:
        return 2
    probe = "--self-test-ui" in sys.argv or probe_admin
    root = tk.Tk()
    update_probe = os.environ.get("CE2_TEST_HIDDEN") == "1"
    if probe or update_probe:
        root.withdraw()
    app = Manager(root, probe=probe)
    root.update_idletasks()
    if probe:
        assert not app.store.selected and not app.store.current_members
        assert app.standard_path().is_file()
        assert HelpCatalog(RESOURCE).export_files()
        app.open_add()
        app.open_catalog()
        if probe_admin:
            assert app.shop_admin is not None
            assert "CE2_SHOP_ADMIN_TOKEN" not in os.environ
            assert any(widget.cget("text") == tr("本机商店管理")
                       for frame in app.catalog_window.winfo_children()
                       for widget in frame.winfo_children() if widget.winfo_class() == "TButton")
        else:
            assert app.shop_admin is None
        app.open_standard()
        app.open_guide()
        from markdown_view import MarkdownView
        markdown_probe = MarkdownView(root)
        markdown_probe.set_markdown("# Heading\n\n~~Removed~~ and **bold**\n\n|Key|Value|\n|---|---|\n|中文|value|\n\n```python\nprint('text')\n```")
        assert "style:strikethrough" in markdown_probe.text.tag_names()
        assert len(markdown_probe._block_content) == 2
        assert "中文" in markdown_probe.get_rendered_text()
        markdown_probe.destroy()
        app.feedback_form(feedback_report(VERSION, GAME_BUILD, {}, {}, [], [], {}))
        root.update_idletasks()
        root.destroy()
        return 0
    root.after(50, app_update.acknowledge)
    if update_probe:
        root.after(400, root.destroy)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
