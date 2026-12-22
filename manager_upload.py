"""Upload metadata review; authentication and submission stay with the application."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import zipfile

from i18n import get_language
from core import bounded_zip
from manager_ui import BG, PANEL, TEXT, MUTED, label
from package_format import DEPENDENCY, LOADER_DEP

MAX_README = 128 * 1024
MAX_DESCRIPTION = 300
MAX_LONG_DESCRIPTION = 65536


def t(zh, en):
    return en if get_language() == "en" else zh


def readme_text(source):
    """Read a bounded plain-text README without extracting or following paths."""
    if not source:
        return ""
    try:
        with bounded_zip(Path(source)) as archive:
            candidates = [i for i in archive.infolist() if not i.is_dir()
                          and Path(i.filename).name.casefold() in
                          {"readme", "readme.md", "readme.txt", "readme_en.md", "readme_zh.md"}
                          and i.file_size <= MAX_README]
            candidates.sort(key=lambda i: (i.filename.count("/"), len(i.filename), i.filename))
            if candidates:
                with archive.open(candidates[0]) as stream:
                    data = stream.read(MAX_README + 1)
                if len(data) <= MAX_README:
                    return data.decode("utf-8-sig", "replace").replace("\x00", "")
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile):
        pass
    return ""


def fetch_tags(app, done, failed):
    def work():
        payload = app.service.json("/ce2/v1/shop/tags")
        tags = payload.get("tags") if isinstance(payload, dict) else None
        if not isinstance(tags, list) or len(tags) > 100:
            raise ValueError(t("标签词表无效", "Invalid tag vocabulary"))
        if any(not isinstance(tag, dict) or not all(isinstance(tag.get(k), str) and tag[k]
                   for k in ("id", "zh", "en")) for tag in tags):
            raise ValueError(t("标签词表无效", "Invalid tag vocabulary"))
        if len({tag["id"] for tag in tags}) != len(tags):
            raise ValueError(t("标签词表重复", "Duplicate tags"))
        return tags
    app.later(work, done, failed)


class MetadataFields:
    def __init__(self, parent, meta):
        self.description = tk.StringVar(parent, value=meta.get("description", ""))
        label(parent, t("短简介（最多300字符）", "Short description (300 characters maximum)")).pack(anchor="w")
        ttk.Entry(parent, textvariable=self.description).pack(fill="x", pady=(3, 8))
        label(parent, t("功能标签（选择1至5项）", "Feature tags (choose 1–5)")).pack(anchor="w")
        self.tags = tk.Listbox(parent, selectmode="multiple", exportselection=False, height=5,
                               bg=PANEL, fg=TEXT, selectbackground="#2c3f4b")
        self.tags.pack(fill="x", pady=(3, 8))
        self.vocabulary = []
        self.initial_tags = set(meta.get("tags") or [])
        label(parent, t("长说明（Markdown，UTF-8最多65536字节）", "Full description (Markdown, 65536 UTF-8 bytes maximum)")).pack(anchor="w")
        panel = tk.Frame(parent, bg=BG)
        panel.pack(fill="both", expand=True, pady=(3, 8))
        self.body = tk.Text(panel, wrap="word", height=12, bg=PANEL, fg=TEXT, insertbackground=TEXT)
        bar = ttk.Scrollbar(panel, command=self.body.yview)
        self.body.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.body.pack(fill="both", expand=True)
        self.body.insert("1.0", meta.get("long_description") or "")

    def set_tags(self, tags):
        self.vocabulary = tags
        self.tags.delete(0, "end")
        field = "en" if get_language() == "en" else "zh"
        for index, item in enumerate(tags):
            self.tags.insert("end", item[field])
            if item["id"] in self.initial_tags:
                self.tags.selection_set(index)

    def value(self):
        tags = [self.vocabulary[i]["id"] for i in self.tags.curselection()]
        description = self.description.get().strip()
        body = self.body.get("1.0", "end-1c").strip()
        if not 1 <= len(tags) <= 5:
            raise ValueError(t("请选择1至5个功能标签。", "Choose 1–5 feature tags."))
        if len(description) > MAX_DESCRIPTION or len(body.encode("utf-8")) > MAX_LONG_DESCRIPTION:
            raise ValueError(t("简介或长说明超过长度限制（长说明按UTF-8字节）。", "Description exceeds its limit (full text is measured in UTF-8 bytes)."))
        return {"description": description, "long_description": body, "tags": tags}


def review_upload(app, owner, meta, source, on_submit):
    """Call on_submit(metadata) once after explicit review; never upload by itself."""
    window = tk.Toplevel(owner)
    window.title(t("上传 Mod · 填写资料", "Upload Mod · Review metadata"))
    window.configure(bg=BG)
    window.geometry("780x880")
    window.minsize(620, 680)
    panel = tk.Frame(window, bg=BG, padx=16, pady=12)
    panel.pack(fill="both", expand=True)
    label(panel, f'{meta.get("label", meta.get("name", meta["id"]))}  v{meta["version"]}', bold=True).pack(anchor="w")
    label(panel, t("包内前置：", "Package dependencies: ") + ", ".join(meta.get("dependencies") or []) if meta.get("dependencies")
          else t("包内前置：无", "Package dependencies: none"), wraplength=680, color=MUTED).pack(anchor="w", pady=5)
    label(panel, t("指定前置将写入新上传版本；原始ZIP及已发布版本保持原件。", "Selected dependencies will be declared in this new upload; original ZIPs and published versions are preserved."),
          color=MUTED, wraplength=680).pack(anchor="w", pady=(0, 8))
    dependencies = tk.Text(panel, height=3, wrap="word", bg=PANEL, fg=TEXT, insertbackground=TEXT)
    loader = [LOADER_DEP] if meta.get("game_id", "ce2") == "ce2" else []
    dependencies.insert("1.0", "\n".join(dict.fromkeys(loader + list(meta.get("dependencies") or []))))
    label(panel, t("新版本前置（每行Author-Package-x.y.z，保留加载器）", "New version dependencies (Author-Package-x.y.z per line; loader is retained)")).pack(anchor="w")
    dependencies.pack(fill="x", pady=(3, 6))
    lookup = tk.Frame(panel, bg=BG)
    lookup.pack(fill="x", pady=(0, 8))
    dependency_query = tk.StringVar(window)
    ttk.Entry(lookup, textvariable=dependency_query, width=18).pack(side="left")
    dependency_choice = tk.StringVar(window)
    chooser = ttk.Combobox(lookup, textvariable=dependency_choice, state="readonly", width=32)
    chooser.pack(side="left", padx=6, fill="x", expand=True)
    dependency_candidates = {}
    dependency_generation = 0

    def lookup_dependencies():
        nonlocal dependency_generation
        dependency_generation += 1
        serial = dependency_generation
        term = dependency_query.get().strip()[:100]
        find.state(["disabled"])

        def ready(result):
            if not window.winfo_exists() or serial != dependency_generation:
                return
            dependency_candidates.clear()
            for item in result[0]:
                # package_name is the manifest name; do not infer it from localized titles.
                if not item.get("package_name"):
                    continue
                declaration = f'{item["author"]}-{item["package_name"]}-{item["version"]}'
                if DEPENDENCY.fullmatch(declaration):
                    dependency_candidates[f'{item.get("name", item["id"])} · {declaration}'] = declaration
            chooser.configure(values=tuple(dependency_candidates))
            dependency_choice.set(next(iter(dependency_candidates), ""))
            find.state(["!disabled"])
            status.set(t("选择前置并点添加；也可直接逐行填写。", "Choose a dependency and click Add, or type declarations above."))

        def failed(message):
            if window.winfo_exists() and serial == dependency_generation:
                find.state(["!disabled"])
                status.set(str(message))

        app.later(lambda: app.catalog_entries(term, 0), ready, failed)

    def add_dependency():
        declaration = dependency_candidates.get(dependency_choice.get())
        if declaration:
            current = dependencies.get("1.0", "end-1c").splitlines()
            if declaration not in current:
                dependencies.insert("end", "\n" + declaration)

    find = ttk.Button(lookup, text=t("搜索前置", "Find"), command=lookup_dependencies)
    find.pack(side="left")
    ttk.Button(lookup, text=t("添加", "Add"), command=add_dependency).pack(side="left", padx=(6, 0))
    fields = MetadataFields(panel, meta)
    if not meta.get("long_description"):
        fields.body.insert("1.0", readme_text(source)[:MAX_LONG_DESCRIPTION])
    status = tk.StringVar(window, value=t("正在读取标签…", "Loading tags…"))
    label(panel, textvariable=status, color=MUTED, wraplength=680).pack(fill="x")
    submitted = False

    def submit():
        nonlocal submitted
        if submitted:
            return
        try:
            value = fields.value()
            declarations = list(dict.fromkeys(loader + [line.strip() for line in dependencies.get("1.0", "end-1c").splitlines() if line.strip()]))
            if len(declarations) > 100 or any(len(d) > 180 or not DEPENDENCY.fullmatch(d) for d in declarations):
                raise ValueError(t("前置格式无效，请使用Author-Package-x.y.z。", "Invalid dependency; use Author-Package-x.y.z."))
            value["dependencies"] = declarations
        except ValueError as exc:
            status.set(str(exc))
            return
        submitted = True
        send.state(["disabled"])
        try:
            on_submit(value)
        except Exception:
            submitted = False
            send.state(["!disabled"])
            raise
        window.destroy()

    send = ttk.Button(panel, text=t("继续 · 校验上传内容", "Continue · Validate upload"), command=app.guard(submit))
    send.pack(anchor="e", pady=(8, 0))
    send.state(["disabled"])

    def ready(tags):
        if window.winfo_exists():
            fields.set_tags(tags)
            status.set(t("上传将公开ZIP与以上资料。", "The ZIP and metadata above will become public."))
            send.state(["!disabled"])

    def failed(message):
        if window.winfo_exists():
            status.set(t("标签读取失败：", "Could not load tags: ") + str(message))

    ttk.Button(panel, text=t("重试标签", "Retry tags"), command=lambda: fetch_tags(app, ready, failed)).pack(anchor="w")
    fetch_tags(app, ready, failed)
    window.metadata_fields = fields
    window.upload_controls = {"dependencies": dependencies, "submit": submit, "status": status,
                              "dependency_query": dependency_query, "lookup": lookup_dependencies}
    return window
