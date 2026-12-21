"""Visual components for the Windows Mod manager."""
import ctypes
from ctypes import wintypes
import tkinter as tk
from i18n import tr
from tkinter import ttk
from tkinter import font as tkfont

BG = "#101820"
PANEL = "#18242e"
HERO = "#14232b"
ROW = "#1c2b36"
BORDER = "#2c3f4b"
TEXT = "#edf4f2"
MUTED = "#a6b8bd"
MINT = "#91e3c5"
AMBER = "#f0c38b"
DANGER = "#ffaaa2"
FONT = "Microsoft YaHei UI"


def install_style(root):
    root.configure(background=BG)
    root.option_add("*Font", (FONT, 10))
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=(FONT, 10), background=BG, foreground=TEXT)
    style.configure("TButton", width=0, background=ROW, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=ROW, darkcolor=ROW, focuscolor=MINT, padding=(12, 7))
    style.map("TButton", background=[("pressed", BORDER), ("active", "#263c48")],
              foreground=[("disabled", MUTED)])
    style.configure("Primary.TButton", background=MINT, foreground="#102721",
                    bordercolor=MINT, lightcolor=MINT, darkcolor=MINT,
                    focuscolor="#102721", font=(FONT, 10, "bold"), padding=(22, 8))
    style.map("Primary.TButton", background=[("pressed", "#72cbaa"), ("active", "#b2eed9")])
    style.configure("Row.TButton", padding=(8, 5), font=(FONT, 9))
    for entry_style in ("TEntry", "Path.TEntry"):
        style.configure(entry_style, foreground="#172d38", fieldbackground="#f2f6f8",
                        background="#f2f6f8", insertcolor="#172d38", bordercolor=BORDER,
                        lightcolor="#f2f6f8", darkcolor="#f2f6f8", padding=(8, 5),
                        selectforeground="#172d38", selectbackground="#b8ded0")
        style.map(entry_style,
                  foreground=[("disabled", "#3a4c57"), ("readonly", "#172d38"), ("!disabled", "#172d38")],
                  fieldbackground=[("disabled", "#e2e9ed"), ("readonly", "#f2f6f8"), ("!disabled", "#f2f6f8")],
                  background=[("disabled", "#e2e9ed"), ("readonly", "#f2f6f8"), ("!disabled", "#f2f6f8")],
                  selectforeground=[("!disabled", "#172d38")],
                  selectbackground=[("!disabled", "#b8ded0")])
    style.configure("TCombobox", background=ROW, fieldbackground=ROW, bordercolor=BORDER,
                    lightcolor=ROW, darkcolor=ROW, arrowcolor=MINT, padding=(8, 5))
    style.map("TCombobox", fieldbackground=[("readonly", ROW)], foreground=[("readonly", TEXT)],
              selectbackground=[("readonly", ROW)], selectforeground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.background", PANEL)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", BORDER)
    style.configure("Vertical.TScrollbar", background=BORDER, troughcolor=PANEL,
                    bordercolor=PANEL, lightcolor=BORDER, darkcolor=BORDER, arrowcolor=MUTED)
    style.configure("Treeview", background=ROW, fieldbackground=ROW, foreground=TEXT,
                    bordercolor=BORDER, rowheight=33)
    style.configure("Treeview.Heading", background=PANEL, foreground=TEXT, relief="flat")
    style.map("Treeview", background=[("selected", BORDER)], foreground=[("selected", TEXT)])
    style.map("Treeview.Heading", background=[("active", ROW)])


def dark_titlebar(root):
    hwnd = int(root.wm_frame(), 0)
    enabled = ctypes.c_int(1)
    for attribute in (20, 19):
        if ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), attribute, ctypes.byref(enabled), ctypes.sizeof(enabled)
        ) == 0:
            break


def label(parent, text="", *, color=TEXT, background=BG, size=10, bold=False, **kwargs):
    kwargs.setdefault("anchor", "w")
    return tk.Label(parent, text=text, fg=color, bg=background,
                    font=(FONT, size, "bold" if bold else "normal"), **kwargs)


class VersionWarning(tk.Label):
    def __init__(self, parent):
        super().__init__(parent, text="⚠", fg="#f4bb45", bg=ROW, cursor="question_arrow",
                         font=(FONT, 11, "bold"), takefocus=True)
        self.message = ""
        self.tip = None
        for event in ("<Enter>", "<FocusIn>"):
            self.bind(event, self.show)
        for event in ("<Leave>", "<FocusOut>", "<Destroy>"):
            self.bind(event, self.hide)

    def set(self, message):
        if message == self.message:
            return
        self.hide()
        self.message = message
        if message:
            self.pack(side="left", padx=(6, 0))
        else:
            self.pack_forget()

    def show(self, _event):
        if not self.message or self.tip:
            return
        self.tip = tk.Toplevel(self)
        self.tip.overrideredirect(True)
        self.tip.configure(bg=BORDER, padx=1, pady=1)
        label(self.tip, self.message, background=PANEL, padx=9, pady=7, justify="left",
              wraplength=360, size=9).pack()
        self.tip.geometry(f"+{self.winfo_rootx() + 14}+{self.winfo_rooty() + self.winfo_height() + 4}")

    def hide(self, _event=None):
        if self.tip:
            tip, self.tip = self.tip, None
            tip.destroy()


class Switch(tk.Canvas):
    def __init__(self, parent, enabled, command):
        super().__init__(parent, width=54, height=30, bg=ROW, highlightthickness=1,
                         highlightbackground=ROW, highlightcolor=MINT, takefocus=True, cursor="hand2")
        self.enabled = enabled
        self.command = command
        self.bind("<Button-1>", self.activate)
        self.bind("<space>", self.activate)
        self.bind("<Return>", self.activate)
        self.render()

    def activate(self, _event):
        self.focus_set()
        self.command()
        return "break"

    def set(self, enabled):
        if enabled != self.enabled:
            self.enabled = enabled
            self.render()

    def render(self):
        self.delete("all")
        track = "#397f69" if self.enabled else "#3c5260"
        self.create_oval(4, 6, 22, 24, fill=track, outline="")
        self.create_rectangle(13, 6, 41, 24, fill=track, outline="")
        self.create_oval(32, 6, 50, 24, fill=track, outline="")
        x = 39 if self.enabled else 15
        self.create_oval(x-7, 8, x+7, 22, fill=MINT if self.enabled else "#d1dce0", outline="")


class ScopeBadge(tk.Canvas):
    """Decorative scope metadata, separate from a Mod's name and identity."""

    def __init__(self, parent):
        super().__init__(parent, bg=ROW, highlightthickness=0, borderwidth=0, takefocus=False)
        self.font = tkfont.Font(self, family=FONT, size=9)
        self.appearance = None
        self.set(None)

    def set(self, scope):
        scope = scope if scope in ("local", "synchronized") else None
        text, color = {
            "local": (tr("本地加载"), "#2f704d"),
            "synchronized": (tr("联机同步"), "#a4511c"),
        }.get(scope, (tr("范围待核实"), "#50616d"))
        appearance = text, color, self.font.actual("size")
        if appearance == self.appearance:
            return
        self.appearance = appearance
        self.scope = scope if scope in ("local", "synchronized") else None
        self.text = text
        padding = max(6, round(self.font.metrics("linespace") * 0.4))
        height = self.font.metrics("linespace") + padding
        width = self.font.measure(text) + 2 * padding
        radius = max(3, height // 5)
        self.configure(width=width, height=height)
        self.delete("all")
        self.create_rectangle(radius, 0, width - radius, height, fill=color, outline="")
        self.create_rectangle(0, radius, width, height - radius, fill=color, outline="")
        for x in (0, width - 2 * radius):
            for y in (0, height - 2 * radius):
                self.create_oval(x, y, x + 2 * radius, y + 2 * radius, fill=color, outline="")
        self.create_text(width / 2, height / 2, text=text, font=self.font, fill="#ffffff")


class ModList(tk.Frame):
    def __init__(self, parent):
        super().__init__(parent, bg=PANEL)
        self.canvas = tk.Canvas(self, bg=PANEL, borderwidth=0, highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar)
        self.content = tk.Frame(self.canvas, bg=PANEL)
        self.window = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.canvas.bind("<Configure>", self.resize)
        self.content.bind("<Configure>", lambda _: self.update_region())
        self.items = {}
        self.expanded = set()
        self.drag = None
        self.updating_ids = set()
        self._spin_after = None
        self._spin_angle = 0
        self.bind("<Destroy>", self._stop_spinner, add="+")

    def _stop_spinner(self, event=None):
        if event is not None and event.widget is not self:
            return
        if self._spin_after is not None:
            self.after_cancel(self._spin_after)
            self._spin_after = None

    def set_updating(self, identifiers):
        self.updating_ids = set(identifiers)
        for key, controls in self.items.items():
            indicator = controls[0].update_spinner
            if key[0] in self.updating_ids:
                indicator.pack(side="left", padx=(6, 0))
            else:
                indicator.pack_forget()
        self._stop_spinner()
        self._animate_spinner()

    def _animate_spinner(self):
        self._spin_after = None
        active = [controls[0].update_spinner for key, controls in self.items.items()
                  if key[0] in self.updating_ids]
        for indicator in active:
            indicator.delete("all")
            indicator.create_arc(3, 3, 17, 17, start=self._spin_angle, extent=260, width=2,
                                 outline=MINT, style="arc")
        if active:
            self._spin_angle = (self._spin_angle + 30) % 360
            self._spin_after = self.after(90, self._animate_spinner)

    def resize(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        self.update_region()

    def update_region(self):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def scrollbar(self, first, last):
        self.bar.set(first, last)
        if float(first) == 0 and float(last) == 1:
            self.bar.pack_forget()
        elif not self.bar.winfo_manager():
            self.bar.pack(side="right", fill="y")

    def wheel(self, event):
        if self.bar.winfo_manager() and event.delta:
            self.canvas.yview_scroll(-int(event.delta / 120), "units")

    def update_rows(self, models, toggle, check_update, save_order, remove, *, scopes=None, open_details=None):
        scopes = scopes or {}
        self.detail_opener = open_details
        keys = [model[0] for model in models]
        if set(keys) != set(self.items) or not keys:
            self.drag = None
            for row in self.content.winfo_children():
                row.destroy()
            self.items.clear()
            self.expanded.intersection_update(keys)
            for key, title, summary, description, _, _, message in models:
                row = tk.Frame(self.content, bg=ROW, padx=9, pady=7)
                row.columnconfigure(1, weight=1)
                handle = label(row, "⠿", color=MUTED, background=ROW, size=17,
                               cursor="fleur", takefocus=True)
                handle.grid(row=0, column=0, rowspan=2, padx=(0, 10))
                handle.bind("<ButtonPress-1>", lambda event, item=key: self.start_drag(event, item))
                handle.bind("<B1-Motion>", self.move_drag)
                handle.bind("<ButtonRelease-1>", lambda event: self.end_drag(save_order))
                handle.bind("<Alt-Up>", lambda event, item=key: self.move_with_key(item, -1, save_order))
                handle.bind("<Alt-Down>", lambda event, item=key: self.move_with_key(item, 1, save_order))

                heading = tk.Frame(row, bg=ROW)
                heading.grid(row=0, column=1, sticky="ew")
                heading.columnconfigure(0, weight=1)
                title_label = label(heading, title, background=ROW, bold=True, width=1)
                title_label.grid(row=0, column=0, sticky="ew")
                row.title_text = title
                row.title_label = title_label
                row.title_font = tkfont.Font(font=title_label.cget("font"))
                row.scope_badge = ScopeBadge(heading)
                row.scope_badge.grid(row=0, column=1, padx=(6, 0))
                warning_group = tk.Frame(heading, bg=ROW)
                warning_group.grid(row=0, column=2)
                row.update_spinner = tk.Canvas(warning_group, width=20, height=20, bg=ROW,
                                               highlightthickness=0)
                warning = VersionWarning(warning_group)
                warning.set(message)
                row.warning = warning
                summary_label = label(row, summary, color=MUTED, background=ROW, size=9, justify="left")
                summary_label.grid(row=1, column=1, sticky="ew")
                summary_label.bind("<Configure>", lambda event: event.widget.configure(
                    wraplength=max(90, event.width - 3)))
                actions = tk.Frame(row, bg=ROW)
                actions.grid(row=0, column=2, rowspan=2, sticky="e")
                ttk.Button(actions, text=tr("检查更新"), style="Row.TButton",
                           command=lambda item=key: check_update(*item)).pack(side="left", padx=(5, 4))
                disclosure = ttk.Button(actions, style="Row.TButton",
                                        command=lambda item=key: self.activate_details(item))
                disclosure.pack(side="left", padx=(0, 4))
                ttk.Button(actions, text=tr("移出"), style="Row.TButton",
                           command=lambda item=key: remove(*item)).pack(side="left")
                status = label(row, background=ROW, size=9, justify="right", width=13, anchor="e")
                status.grid(row=0, column=3, rowspan=2, sticky="e", padx=(3, 1))
                switch = Switch(row, False, lambda item=key: toggle(*item))
                switch.grid(row=0, column=4, rowspan=2)
                row.layout_controls = handle, status, switch
                detail = label(row, description, color=MUTED, background=ROW, size=9, justify="left")
                row.bind("<Configure>", lambda event, current=row:
                         self.fit_row(current, event.width))
                title_label.bind("<Configure>", lambda event, current=row: self.fit_title(current))
                row.heading = heading
                row.actions = actions
                row.summary_label = summary_label
                row.detail_label = detail
                row.compact = None
                self.items[key] = row, handle, status, switch, detail, disclosure
                self.show_details(key)
                for widget in (row, *row.winfo_children(), *actions.winfo_children(),
                               *heading.winfo_children(), warning):
                    widget.bind("<MouseWheel>", self.wheel)
            if not models:
                label(self.content, tr("当前配置档还没有 Mod"), color=MUTED, background=PANEL).pack(anchor="w")
        if self.drag is None:
            self.place_rows(keys)
        for key, title, _, _, enabled, loaded, message in models:
            row, _, status, switch, _, _ = self.items[key]
            row.title_text = title
            row.warning.set(message)
            row.scope_badge.set(scopes.get(key))
            self.fit_row(row, row.winfo_width())
            switch.set(enabled)
            color = {tr("已加载"): MINT, tr("等待回执"): AMBER, tr("加载失败"): DANGER, tr("未加载"): DANGER}.get(loaded, MUTED)
            status.configure(text=f'{tr("已启用") if enabled else tr("已停用")}\n{loaded}', fg=color)
        self.set_updating(self.updating_ids)

    def fit_title(self, row):
        available = max(0, row.title_label.winfo_width() - 4)
        text = row.title_text
        if row.title_font.measure(text) > available:
            left, right = 0, len(text)
            while left < right:
                middle = (left + right + 1) // 2
                if row.title_font.measure(text[:middle] + "…") <= available:
                    left = middle
                else:
                    right = middle - 1
            text = text[:left] + "…" if row.title_font.measure("…") <= available else ""
        row.title_label.configure(text=text)

    def fit_row(self, row, width):
        row.detail_label.configure(wraplength=max(100, width - 55))
        handle, status, switch = row.layout_controls
        title_room = row.title_font.measure("MMMM")
        required = (handle.winfo_reqwidth() + status.winfo_reqwidth() + switch.winfo_reqwidth()
                    + row.actions.winfo_reqwidth() + row.scope_badge.winfo_reqwidth()
                    + row.warning.master.winfo_reqwidth() + title_room + 45)
        compact = width < required
        if compact != row.compact:
            row.compact = compact
            row.heading.grid_configure(columnspan=2 if compact else 1)
            row.summary_label.grid_configure(columnspan=2 if compact else 1)
            row.actions.grid_configure(row=2 if compact else 0, column=1 if compact else 2,
                                       columnspan=4 if compact else 1, rowspan=1 if compact else 2,
                                       pady=(6, 0) if compact else 0)
        self.fit_title(row)

    def place_rows(self, keys):
        current = list(self.items)
        if keys == current and all(self.items[key][0].winfo_manager() for key in keys):
            return
        following = None
        for key in reversed(keys):
            row = self.items[key][0]
            placement = {"before": following} if following else {}
            row.pack(fill="x", pady=(0, 6), **placement)
            following = row
        self.items = {key: self.items[key] for key in keys}

    def show_details(self, key):
        _, _, _, _, detail, disclosure = self.items[key]
        if key in self.expanded:
            disclosure.configure(text=tr("收起"))
            detail.grid(row=3, column=1, columnspan=4, sticky="w", pady=(7, 2))
        else:
            disclosure.configure(text=tr("详情"))
            detail.grid_remove()

    def activate_details(self, key):
        if getattr(self, "detail_opener", None) is not None:
            self.detail_opener(key)
        else:
            self.toggle_details(key)

    def toggle_details(self, key):
        self.expanded.symmetric_difference_update({key})
        self.show_details(key)

    def start_drag(self, event, key):
        self.items[key][1].focus_set()
        self.drag = key, event.y_root, list(self.items)

    def move_drag(self, event):
        if self.drag is None:
            return
        key, start, _ = self.drag
        if abs(event.y_root - start) < 5:
            return
        edge = event.y_root - self.canvas.winfo_rooty()
        if edge < 12:
            self.canvas.yview_scroll(-1, "units")
        elif edge > self.canvas.winfo_height() - 12:
            self.canvas.yview_scroll(1, "units")
        others = [item for item in self.items if item != key]
        index = len(others)
        for i, item in enumerate(others):
            row = self.items[item][0]
            if event.y_root < row.winfo_rooty() + row.winfo_height() / 2:
                index = i
                break
        self.place_rows(others[:index] + [key] + others[index:])

    def end_drag(self, save_order):
        if self.drag is None:
            return
        _, _, original = self.drag
        self.drag = None
        current = list(self.items)
        if current != original:
            save_order(current)

    def move_with_key(self, key, step, save_order):
        keys = list(self.items)
        index = keys.index(key)
        target = index + step
        if 0 <= target < len(keys):
            keys[index], keys[target] = keys[target], keys[index]
            save_order(keys)
            self.items[key][1].focus_set()
        return "break"


def work_areas(window):
    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                    ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

    monitors = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    @callback_type
    def monitor_callback(handle, _dc, _rect, _data):
        info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
        if ctypes.windll.user32.GetMonitorInfoW(ctypes.c_void_p(handle), ctypes.byref(info)):
            work = info.work
            monitors.append((bool(info.flags & 1), (work.left, work.top, work.right, work.bottom)))
        return True

    ctypes.windll.user32.EnumDisplayMonitors(None, None, monitor_callback, 0)
    return [area for _, area in sorted(monitors, key=lambda item: not item[0])] or [
        (0, 0, window.winfo_screenwidth(), window.winfo_screenheight())
    ]


def fit_window(saved, areas, default=(960, 510), minimum=(800, 420)):
    keys = ("width", "height", "x", "y")
    valid = isinstance(saved, dict) and all(type(saved.get(k)) is int for k in keys)
    valid = valid and saved["width"] > 0 and saved["height"] > 0
    if valid:
        width, height, x, y = (saved[k] for k in keys)
    else:
        width, height = default
        x = y = 0

    def overlap(area):
        left, top, right, bottom = area
        return (max(0, min(x + width, right) - max(x, left)) *
                max(0, min(y + height, bottom) - max(y, top)))

    area = max(areas, key=overlap) if valid else areas[0]
    was_visible = valid and overlap(area) > 0
    left, top, right, bottom = area
    max_width, max_height = max(1, right - left - 20), max(1, bottom - top - 52)
    min_width, min_height = min(minimum[0], max_width), min(minimum[1], max_height)
    width, height = min(max(width, min_width), max_width), min(max(height, min_height), max_height)
    if not was_visible:
        x, y = left + (max_width - width) // 2, top + (max_height - height) // 2
    x = min(max(x, left), left + max_width - width)
    y = min(max(y, top), top + max_height - height)
    return dict(zip(keys, (width, height, x, y))), (min_width, min_height)


def place_window(window, rect):
    width, height, x, y = (rect[k] for k in ("width", "height", "x", "y"))
    window.geometry(f"{width}x{height}")
    window.update_idletasks()
    if x >= 0 and y >= 0:
        window.geometry(f"+{x}+{y}")
        window.update_idletasks()
    else:
        # In Tk geometry a minus offset is relative to the opposite screen edge.
        hwnd = ctypes.c_void_p(int(window.wm_frame(), 0))
        ctypes.windll.user32.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)


class WindowLayout:
    def __init__(self, root, saved):
        self.root = root
        self.rect, minimum = fit_window(saved, work_areas(root))
        root.minsize(*minimum)
        place_window(root, self.rect)
        self.maximized = isinstance(saved, dict) and saved.get("maximized") is True
        if self.maximized:
            root.state("zoomed")
        root.bind("<Configure>", self.capture, add="+")

    def capture(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        state = self.root.state()
        if state in ("normal", "zoomed"):
            self.maximized = state == "zoomed"
        if state == "normal":
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if w > 1 and h > 1:
                self.rect = {"width": w, "height": h, "x": self.root.winfo_x(), "y": self.root.winfo_y()}

    def snapshot(self):
        self.capture()
        rect, _ = fit_window(self.rect, work_areas(self.root))
        return {**rect, "maximized": self.maximized}
