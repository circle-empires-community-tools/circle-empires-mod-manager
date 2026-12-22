"""Publisher workflow. Original ZIPs are immutable; uploads use owned temp copies."""
from pathlib import Path
import json
import shutil
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox
import zipfile

from core import package_meta
from manager_upload import review_upload, readme_text, MAX_LONG_DESCRIPTION, t
from package_format import DEPENDENCY, LOADER_DEP
from shop_client import author_request, can_upload_as, identity_current, shop_identity, upload_request


def prepare_upload(source, meta, dependencies, destination):
    """Copy or rewrite only manifest.dependencies, then validate the final ZIP."""
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError(t("临时上传路径不能是原始文件。", "The upload copy must differ from the source."))
    game_id = meta.get("game_id", "ce2")
    dependencies = list(dict.fromkeys(([LOADER_DEP] if game_id == "ce2" else []) + list(dependencies)))
    if len(dependencies) > 100 or any(not isinstance(d, str) or len(d) > 180 or not DEPENDENCY.fullmatch(d) for d in dependencies):
        raise ValueError(t("前置声明无效。", "Invalid dependency declarations."))
    # Copy first: validation and rewriting operate on one stable private snapshot.
    shutil.copyfile(source, destination)
    copied = package_meta(destination, expected_game_id=game_id)
    if copied["sha256"] != meta["sha256"]:
        raise ValueError(t("原始ZIP已变化，请重新选择。", "The source ZIP changed. Select it again."))
    if copied["dependencies"] != dependencies:
        staged = destination.with_suffix(".rewrite.zip")
        try:
            with zipfile.ZipFile(destination) as original, zipfile.ZipFile(staged, "w") as result:
                result.comment = original.comment
                for info in original.infolist():
                    data = original.read(info)
                    if info.filename == "manifest.json":
                        manifest = json.loads(data.decode("utf-8-sig"))
                        manifest["dependencies"] = dependencies
                        data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
                    result.writestr(info, data)
            staged.replace(destination)
        finally:
            staged.unlink(missing_ok=True)
    final = package_meta(destination, expected_game_id=game_id)
    if any(final[k] != meta[k] for k in ("id", "version", "author", "name")) or final["dependencies"] != dependencies:
        raise ValueError(t("上传副本身份或前置不一致。", "Upload copy identity or dependencies do not match."))
    return final


class Publishing:
    def __init__(self, app, window, notice, busy, completed, source):
        self.app, self.window, self.notice, self.busy, self.completed = app, window, notice, busy, completed
        self.source = Path(source)
        self.temporary = None
        self.dialog = None
        self.finished = False
        self.continuing = False
        self.edits = {}

    def exists(self):
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def finish(self, message):
        if self.finished:
            return
        self.finished = True
        if self.temporary is not None:
            self.temporary.cleanup()
            self.temporary = None
        self.app.state.set(message)
        if self.exists() and self.window._upload_workflow is self:
            self.busy.state(["!disabled"])
            self.notice.set(message)

    def failure(self, message):
        self.finish(t("上传失败：", "Upload failed: ") + str(message))

    def start(self):
        self.busy.state(["disabled"])
        self.notice.set(t("正在校验ZIP…", "Validating ZIP…"))
        self.app.later(lambda: package_meta(self.source, expected_game_id=self.app.store.game_id), self.authorize, self.failure)

    def authorize(self, meta):
        if not self.exists():
            self.finish(t("已取消上传。", "Upload cancelled."))
            return

        def authenticated(_account=None):
            if not self.exists() or self.window._upload_workflow is not self:
                return
            identity = shop_identity(self.app)
            if not can_upload_as(identity, meta["author"]):
                self.failure(t("当前账号没有此作者的发布权限。", "The account cannot publish as this author."))
                return
            self.busy.state(["disabled"])
            self.review(meta, identity)

        identity = shop_identity(self.app)
        if can_upload_as(identity, meta["author"]):
            authenticated()
        else:
            self.busy.state(["!disabled"])
            self.notice.set(t("请使用与 ZIP 作者对应的开发者账号。", "Use a developer account that owns the ZIP author."))
            try:
                self.app.account_ui.developer(meta["author"], authenticated)
            except ValueError as error:
                self.failure(error)

    def review(self, meta, identity):
        if not self.exists():
            self.finish(t("已取消上传。", "Upload cancelled."))
            return
        baseline = {"description": (meta.get("description") or "").strip(),
                    "long_description": (meta.get("long_description") or readme_text(self.source)[:MAX_LONG_DESCRIPTION]).strip()}

        def submitted(values):
            self.continuing = True
            self.edits = {field: values[field] for field in baseline if values[field] != baseline[field]}
            self.notice.set(t("正在准备并校验上传副本…", "Preparing and validating upload copy…"))

            def prepare():
                self.temporary = tempfile.TemporaryDirectory(prefix="ce2-publish-")
                path = Path(self.temporary.name) / "upload.zip"
                final = prepare_upload(self.source, meta, values["dependencies"], path)
                return path, final, values

            self.app.later(prepare, lambda prepared: self.confirm(prepared, identity), self.failure)

        self.dialog = review_upload(self.app, self.window, meta, self.source, submitted)

        def closed(event):
            if event.widget is self.dialog and not self.continuing:
                self.finish(t("已取消上传。", "Upload cancelled."))

        self.dialog.bind("<Destroy>", closed, add="+")

    def confirm(self, prepared, identity):
        path, meta, values = prepared
        if not self.exists():
            self.finish(t("已取消上传。", "Upload cancelled."))
            return
        if not identity_current(identity) or self.app.service is not identity["service"]:
            self.failure(t("账号会话已变化，请重新选择 ZIP。", "The account session changed. Select the ZIP again."))
            return
        ranges = [f'{rule["id"]} ({rule["version_range"]}, '
                  + (t("仅联机", "multiplayer only") if rule["when"] == "multiplayer" else t("始终", "always")) + ", "
                  + (t("必需", "required") if rule["required"] else t("可选", "optional")) + ")"
                  for rule in meta.get("dependency_rules", ())]
        description = (f'{meta["label"]}  v{meta["version"]}\n'
                       + t("作者：", "Author: ") + meta["author"] + "\nSHA-256 " + meta["sha256"]
                       + "\n" + t("功能标签：", "Feature tags: ") + ", ".join(values["tags"])
                       + "\n" + t("实际前置：", "Actual dependencies: ") + ", ".join([*meta["dependencies"], *ranges])
                       + "\n\n" + t("本次所选标签将与作者资料比对；不同时在发布后独立保存。同SHA重传也只修改你明确选择的不同标签，不重置其它维护资料。", "Selected tags will be compared with author metadata and saved separately after publication only if different. A same-SHA resubmission changes only explicitly selected different tags, without resetting other maintained metadata.")
                       + "\n\n" + t("确定公开上传此ZIP与已修改的展示资料？", "Publish this ZIP and the display metadata you changed?"))
        if not messagebox.askyesno(t("确认公开上传", "Confirm public upload"), description, parent=self.window):
            self.finish(t("已取消上传。", "Upload cancelled."))
            return
        self.notice.set(t("正在上传，完成后自动上架…", "Uploading; the version will be listed on success…"))

        def publish():
            try:
                receipt = upload_request(identity, path, meta["sha256"], values["tags"])
            except RuntimeError as exc:
                if getattr(exc, "status", None) == 409:
                    raise RuntimeError(t("同ID/版本已有不同内容，请提高版本号后上传；旧包未覆盖。", "This ID/version already has different content. Increase the version number; the existing package was preserved.")) from None
                raise
            if not isinstance(receipt, dict) or receipt.get("sha256") != meta["sha256"]:
                raise ValueError(t("服务回执SHA与上传包不一致，发布状态未确认。", "Receipt SHA differs from the uploaded package; publication is unconfirmed."))
            warning = ""
            try:
                snapshot = author_request(identity, meta["id"], meta["author"])
                package = snapshot.get("package") if isinstance(snapshot, dict) else None
                if not isinstance(package, dict) or package.get("sha256") != meta["sha256"] or type(snapshot.get("metadata_revision")) is not int:
                    raise ValueError(t("作品已变化，请在作者资料中重新编辑。", "The work changed. Edit its metadata again from Author metadata."))
                authored = snapshot.get("author_metadata") or {}

                def current(field):
                    value = authored.get(field) if isinstance(authored, dict) else None
                    return package.get(field) if value is None else value

                changes = {field: value for field, value in self.edits.items() if value != current(field)}
                existing_tags = current("tags")
                if not isinstance(existing_tags, list) or set(existing_tags) != set(values["tags"]):
                    changes["tags"] = list(values["tags"])
                if changes:
                    changes.update(expected_sha256=meta["sha256"], expected_metadata_revision=snapshot["metadata_revision"])
                    saved = author_request(identity, meta["id"], meta["author"], changes)
                    if not isinstance(saved, dict) or saved.get("package", {}).get("sha256") != meta["sha256"]:
                        raise ValueError(t("资料保存回执不一致，请稍后重读核对。", "Metadata receipt mismatch. Read it again later to verify."))
            except Exception as exc:
                warning = t("已发布，资料未保存，可稍后编辑：", "Published; metadata was not saved and can be edited later: ") + str(exc)
            if (identity["account"]["role"] == "developer" and
                    meta["author"].casefold() not in {author.casefold() for author in identity["account"]["authors"]} and
                    identity_current(identity)):
                try:
                    identity["client"].me()
                except (OSError, RuntimeError, ValueError):
                    if not warning:
                        warning = t("已发布。作者账号资料可重新登录后刷新。", "Published. Sign in again to refresh author access.")
            return meta, warning

        def published(result):
            meta, warning = result
            message = warning or t("{name} v{version} 已上架。", "{name} v{version} published.").format(name=meta["label"], version=meta["version"])
            try:
                self.app.update_account_button()
                if self.exists():
                    self.completed(meta["id"])
            finally:
                self.finish(message)

        self.app.later(publish, published, self.failure)


def upload_mod(app, window, notice, busy, completed):
    """Select a ZIP and run the asynchronous review/confirm/publish workflow."""
    if not app.service.base:
        notice.set(t("商店服务地址尚未配置。", "The shop service URL is not configured."))
        return None
    source = filedialog.askopenfilename(parent=window, filetypes=[(t("Mod 包", "Mod package"), "*.zip")])
    if not source:
        return None
    workflow = Publishing(app, window, notice, busy, completed, source)
    window._upload_workflow = workflow
    workflow.start()
    return workflow
