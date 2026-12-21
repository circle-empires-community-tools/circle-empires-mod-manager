"""Versioned offline help catalog and explicit-allowlist developer export.

Maintained by ZiQi_Star. No network, user configuration or game assembly access.
UI callbacks run on Tk's thread; this window owns no global bindings or focus grab.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from posixpath import normpath
import re
import zipfile


class CatalogError(ValueError):
    pass


STATUSES = {"published", "internal", "unreleased"}
_LINK = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_REFERENCE = re.compile(r"(?m)^\s*\[[^\]]+\]:\s*(\S+)")
_SDK_REFERENCE = "sdk/CE2.Framework.Api.dll"


def _relative(value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise CatalogError("Invalid relative path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(p in {"", ".", ".."} for p in value.split("/")):
        raise CatalogError("Path traversal is not allowed")
    if any(any(c in p for c in '<>"|?*') or p.endswith((".", " ")) for p in path.parts):
        raise CatalogError("Unsafe path")
    if any(p.split('.')[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]} for p in path.parts):
        raise CatalogError("Reserved path")
    return path


def _checked(root, name):
    relative = _relative(name)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise CatalogError("Symlink or junction inputs are not allowed")
        if current.exists() and getattr(current.stat(), "st_file_attributes", 0) & 0x400:
            raise CatalogError("Reparse points are not allowed")
    if not current.is_file() or not current.resolve().is_relative_to(root.resolve()):
        raise CatalogError(f"Missing catalog file: {name}")
    return current


def _document_link(document, target):
    # Resolve relative parent links inside the bundle, then enforce the same
    # portable-path rules as the manifest itself.
    if target.startswith("/") or "\\" in target or ":" in target:
        raise CatalogError("Document links must stay inside the bundle")
    full = normpath(str(PurePosixPath(document).parent) + "/" + target)
    _relative(full)
    return full


class HelpCatalog:
    """resources accepts the resources directory or its help_center child.

    validate snapshots all listed bytes before display/export. A fixed catalog
    cannot silently export later modified input. Status does not grant an API.
    """
    def __init__(self, resources):
        supplied = Path(resources)
        self.root = supplied if supplied.name == "help_center" or (supplied / "index.json").is_file() else supplied / "help_center"
        for ancestor in [self.root, *self.root.parents]:
            if ancestor.is_symlink() or (hasattr(ancestor, "is_junction") and ancestor.is_junction()):
                raise CatalogError("Catalog root cannot use linked directories")
        self.manifest = json.loads(_checked(self.root, "index.json").read_text(encoding="utf-8"))
        self.files = {}
        self.documents = self.manifest.get("documents", [])
        self.validate()

    def validate(self):
        if self.manifest.get("schema_version") != 1 or not self.manifest.get("catalog_version"):
            raise CatalogError("Unsupported or unversioned catalog")
        if not isinstance(self.documents, list) or len(self.documents) > 256:
            raise CatalogError("Invalid document inventory or inventory budget exceeded")
        ids, paths = set(), set()
        self.files = {}
        for doc in self.documents:
            if doc.get("id") in ids or not doc.get("id"):
                raise CatalogError("Duplicate or missing document id")
            ids.add(doc["id"])
            if doc.get("status") not in STATUSES or doc.get("language") not in {"zh", "en", "neutral"}:
                raise CatalogError("Invalid document status or language")
            if doc.get("section") not in {"player", "developer", "asset"}:
                raise CatalogError("Invalid section")
            provider = doc.get("provider", {})
            if not all(provider.get(k) for k in ("id", "package_versions", "api_version")):
                raise CatalogError("Provider, package and API versions are required")
            if not isinstance(doc.get("export"), bool):
                raise CatalogError("Explicit boolean export permission is required")
            name = doc.get("path")
            _relative(name)
            if name.casefold() in paths or name.casefold() == "index.json":
                raise CatalogError("Duplicate or reserved document path")
            paths.add(name.casefold())
            if doc.get("export") and doc["status"] == "internal":
                raise CatalogError("Internal references cannot be exported")
            sdk_reference = (name == _SDK_REFERENCE and doc["section"] == "asset"
                             and doc["language"] == "neutral"
                             and provider["id"] == "cn.ziqi.ce2.framework"
                             and doc.get("asset_type") == "public_sdk_reference")
            if not sdk_reference and name != "sdk/LICENSE" and Path(name).suffix.lower() not in {".md", ".txt", ".json", ".cs", ".csproj"}:
                raise CatalogError("Only public text documents and example sources are supported")
            payload = _checked(self.root, name).read_bytes()
            if len(payload) > 2 * 1024 * 1024:
                raise CatalogError("Catalog file exceeds text budget")
            if hashlib.sha256(payload).hexdigest() != doc.get("sha256"):
                raise CatalogError(f"Catalog digest mismatch: {name}")
            if not sdk_reference:
                payload.decode("utf-8")
            self.files[name] = payload
        if sum(map(len, self.files.values())) > 16 * 1024 * 1024:
            raise CatalogError("Catalog exceeds text budget")
        by_path = {d["path"]: d for d in self.documents}
        for doc in self.documents:
            for ref in doc.get("references", []):
                _relative(ref)
                if ref not in by_path or (doc.get("export") and not by_path[ref].get("export")):
                    raise CatalogError(f"Unresolved reference in {doc['path']}: {ref}")
            if doc["path"].endswith(".md"):
                content = self.read(doc)
                for raw in _LINK.findall(content) + _REFERENCE.findall(content):
                    target = raw.strip().split(" ", 1)[0].strip("<>")
                    if target.startswith("#"):
                        continue
                    target = target.split("#", 1)[0]
                    full = _document_link(doc["path"], target)
                    if full not in doc.get("references", []) or full not in by_path:
                        raise CatalogError(f"Undeclared document link: {full}")
        for capability in self.manifest.get("capabilities", []):
            if capability.get("status") not in STATUSES:
                raise CatalogError("Invalid capability state")
            provider = capability.get("provider", {})
            if not all(provider.get(k) for k in ("id", "package_versions", "api_version")):
                raise CatalogError("Unbound capability provider")
            references = capability.get("documents", [])
            if any(ref not in by_path for ref in references):
                raise CatalogError("Missing capability contract")
            if capability["status"] == "published" and (
                not references or any(by_path[ref]["status"] != "published" for ref in references)
            ):
                raise CatalogError("Published capabilities need published contract documents")
        return self

    def read(self, document):
        return self.files[document["path"]].decode("utf-8")

    def search(self, query="", language="zh", section=None):
        words = query.casefold().split()
        return [d for d in self.documents if d["language"] in {language, "neutral"}
                and d["section"] != "asset" and (section is None or d["section"] == section)
                and all(w in (d["title"] + " " + self.read(d)).casefold() for w in words)]

    def developer_entry(self, language="zh"):
        entry = next(d for d in self.documents if d["id"] == f"developer-{language}")
        manifest = self._public_manifest()
        index = {key: manifest[key] for key in ("schema_version", "catalog_version", "capabilities")}
        # Relative bundle addresses are portable and disclose no installation paths.
        return self.read(entry) + "\n\nindex.json\n\n" + json.dumps(index, ensure_ascii=False, indent=2)

    def _public_manifest(self):
        docs = [d for d in self.documents if d.get("export") and d["status"] != "internal"]
        names = {d["path"] for d in docs}
        return {**self.manifest, "documents": docs,
                "capabilities": [c for c in self.manifest.get("capabilities", [])
                                 if c["status"] != "internal" and set(c.get("documents", [])) <= names]}

    def export_files(self):
        manifest = self._public_manifest()
        return {"index.json": (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                **{d["path"]: self.files[d["path"]] for d in manifest["documents"]}}

    def export(self, destination, *, zipped=True):
        """Creates a new ZIP/directory only; never merges or overwrites user files."""
        target = Path(destination)
        if target.exists() or target.is_symlink():
            raise CatalogError("Choose a new export destination")
        # Refuse symlink/reparse output ancestors as well as linked inputs.
        for ancestor in [target.parent, *target.parent.parents]:
            if ancestor.is_symlink() or (hasattr(ancestor, "is_junction") and ancestor.is_junction()):
                raise CatalogError("Export destination cannot use a linked directory")
        payloads = self.export_files()
        if zipped:
            # Exclusive creation preserves an existing file even if it appears late.
            with target.open("xb") as stream:
                with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as bundle:
                    for name, payload in payloads.items():
                        bundle.writestr(name, payload)
        else:
            target.mkdir()
            for name, payload in payloads.items():
                output = target.joinpath(*PurePosixPath(name).parts)
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(payload)
        return target


class HelpWindow:
    def __init__(self, owner, resources, section="player", language="zh"):
        import tkinter as tk
        from tkinter import ttk
        from manager_ui import BG, PANEL, TEXT, MINT, FONT
        from markdown_view import MarkdownView
        self.catalog = HelpCatalog(resources)
        self.language = "en" if language == "en" else "zh"
        self.section = section if section in {"player", "developer"} else "player"
        self.window = tk.Toplevel(owner)
        self.window.configure(bg=BG)
        self.window.geometry("1040x700")
        self.window.minsize(780, 500)
        self.query = tk.StringVar()
        self.status = tk.StringVar()
        self.toolbar = ttk.Frame(self.window, padding=12)
        self.toolbar.pack(fill="x")
        self.language_button = ttk.Button(self.toolbar, command=self.switch_language)
        self.language_button.pack(side="right")
        self.section_button = ttk.Button(self.toolbar, command=self.switch_section)
        self.section_button.pack(side="right", padx=6)
        self.search_entry = ttk.Entry(self.toolbar, textvariable=self.query)
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 12))
        body = ttk.Panedwindow(self.window, orient="horizontal")
        body.pack(fill="both", expand=True, padx=12)
        self.tree = ttk.Treeview(body, show="tree", selectmode="browse")
        body.add(self.tree, weight=1)
        reader = ttk.Frame(body)
        body.add(reader, weight=4)
        self.document_header = ttk.Label(reader, wraplength=500, padding=(12, 8), justify="left")
        self.document_header.pack(fill="x")
        self.document_header.bind("<Configure>", lambda event: self.document_header.configure(
            wraplength=max(180, event.width - 24)))
        self.viewer = MarkdownView(reader, link_handler=self.follow_link)
        self.viewer.pack(fill="both", expand=True)
        self.text = self.viewer.text
        self.current_document = None
        buttons = ttk.Frame(self.window, padding=12)
        buttons.pack(fill="x")
        self.copy_button = ttk.Button(buttons, command=self.copy_text)
        self.copy_button.pack(side="left")
        self.entry_button = ttk.Button(buttons, command=self.copy_entry)
        self.entry_button.pack(side="left", padx=6)
        self.zip_button = ttk.Button(buttons, command=lambda: self.export_dialog(True))
        self.zip_button.pack(side="right")
        self.dir_button = ttk.Button(buttons, command=lambda: self.export_dialog(False))
        self.dir_button.pack(side="right", padx=6)
        ttk.Label(self.window, textvariable=self.status, padding=(12, 0, 12, 10)).pack(fill="x")
        self.tree.bind("<<TreeviewSelect>>", self.show_selected)
        self.query.trace_add("write", lambda *_: self.refresh())
        self.refresh()

    def localized(self, zh, en):
        return en if self.language == "en" else zh

    def refresh(self):
        self.window.title(self.localized("教程与开发资料", "Guides and developer resources"))
        self.language_button.configure(text=self.localized("English", "中文"))
        self.section_button.configure(text=self.localized("开发资料" if self.section == "player" else "玩家教程",
                                                       "Developer resources" if self.section == "player" else "Player guide"))
        for button, zh, en in [(self.copy_button, "复制选中/全文", "Copy selection / document"),
                               (self.entry_button, "复制开发入口", "Copy developer entry"),
                               (self.zip_button, "导出 ZIP", "Export ZIP"), (self.dir_button, "导出目录", "Export folder")]:
            button.configure(text=self.localized(zh, en))
        self.rows = self.catalog.search(self.query.get(), self.language, self.section)
        self.tree.delete(*self.tree.get_children())
        for i, doc in enumerate(self.rows):
            self.tree.insert("", "end", iid=str(i), text=doc["title"])
        self.viewer.set_plaintext("")
        self.document_header.configure(text="")
        self.current_document = None
        if self.rows:
            self.tree.selection_set("0")
            self.show_selected()
        self.status.set(self.localized("搜索标题与正文；导出资料包含中英版本。", "Search titles and text; exports include both languages."))

    def show_selected(self, _event=None):
        selected = self.tree.selection()
        if not selected:
            return
        doc = self.rows[int(selected[0])]
        self.current_document = doc
        provider = doc["provider"]
        header = f"{doc['title']}\n[{doc['status']}] {provider['id']} | {provider['package_versions']} | API {provider['api_version']}"
        self.document_header.configure(text=header)
        content = self.catalog.read(doc)
        if doc["path"].endswith(".md"):
            self.viewer.set_markdown(content)
        else:
            self.viewer.set_code(content, Path(doc["path"]).suffix.lstrip("."))

    def follow_link(self, target):
        from urllib.parse import unquote
        if self.current_document is None:
            return False
        path, _, fragment = target.partition("#")
        try:
            name = _document_link(self.current_document["path"], unquote(path))
        except ValueError:
            return False
        doc = next((entry for entry in self.catalog.documents if entry["path"] == name), None)
        if doc is None or Path(name).suffix == ".dll":
            return False
        # Relative catalog links remain in this offline reader, including assets.
        index = next((i for i, row in enumerate(self.rows) if row["id"] == doc["id"]), None)
        if index is None:
            self.rows.append(doc)
            index = len(self.rows) - 1
            self.tree.insert("", "end", iid=str(index), text=doc["title"])
        key = str(index)
        self.tree.selection_set(key)
        self.tree.see(key)
        self.show_selected()
        if fragment:
            self.viewer.see_anchor(unquote(fragment))
        return True

    def switch_language(self):
        self.language = "en" if self.language == "zh" else "zh"
        self.refresh()

    def switch_section(self):
        self.section = "developer" if self.section == "player" else "player"
        self.refresh()

    def copy_text(self):
        content = self.viewer.selected_text() or self.viewer.source
        self._copy(content)

    def copy_entry(self):
        self._copy(self.catalog.developer_entry(self.language))

    def _copy(self, text):
        from markdown_view import copy_text
        copy_text(self.window, text)
        self.status.set(self.localized("已复制", "Copied"))

    def export_dialog(self, zipped):
        from tkinter import filedialog
        title = self.localized("导出开发资料到新位置", "Export developer resources to a new location")
        if zipped:
            path = filedialog.asksaveasfilename(parent=self.window, title=title, defaultextension=".zip",
                                               initialfile=f"CE2-developer-{self.catalog.manifest['catalog_version']}.zip",
                                               confirmoverwrite=False, filetypes=[("ZIP", "*.zip")])
        else:
            parent = filedialog.askdirectory(parent=self.window, title=title)
            path = str(Path(parent) / f"CE2-developer-{self.catalog.manifest['catalog_version']}") if parent else ""
        if path:
            try:
                self.catalog.export(path, zipped=zipped)
                self.status.set(self.localized("已导出：", "Exported: ") + path)
            except (ValueError, OSError) as error:
                self.status.set(self.localized("导出失败：", "Export failed: ") + str(error))


def open_help(owner, resources, section="player", language="zh"):
    """Return the nonmodal HelpWindow; caller retains normal focus and lifecycle."""
    return HelpWindow(owner, resources, section, language)
