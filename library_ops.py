"""Reversible package-library migration and exact-version uninstallation."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import zipfile
from uuid import uuid4

from i18n import tr
from package_format import digest, safe_id, version


def _state_digest(state):
    raw = json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _plain_file(path):
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise ValueError(tr("Mod 库中的目标不是普通 ZIP 文件。"))


def _atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    pending = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


class LibraryOperations:
    """Requires root/state/packages, resolve(), _commit_state(), _reload_packages()."""

    @property
    def package_directory(self):
        configured = self.state.get("package_directory")
        return Path(configured) if configured else self.root / "packages"

    @property
    def _library_lock(self):
        return self.__dict__.setdefault("_library_operations_lock", threading.RLock())

    def _package_path(self, key):
        ident, number = key
        if not isinstance(ident, str) or not safe_id(ident):
            raise ValueError(tr("Mod ID 或作者无效"))
        version(number)
        base = self.package_directory.resolve()
        parent = base / ident
        path = parent / (number + ".zip")
        if parent.is_symlink() or parent.is_junction() or path.is_symlink() or path.is_junction():
            raise ValueError(tr("Mod 库中的目标不是普通 ZIP 文件。"))
        return path

    def set_package_directory(self, path):
        with self._library_lock:
            self.recover_library_operations()
            target = self.check_package_directory(Path(path).expanduser().absolute().resolve())
            source = self.package_directory.absolute().resolve()
            if target == source:
                return
            if target.is_relative_to(source) or source.is_relative_to(target):
                raise ValueError(tr("新旧 Mod 库不能互相包含。"))
            target.mkdir(parents=True, exist_ok=True)
            if not target.is_dir():
                raise ValueError(tr("Mod 库目标必须是目录。"))
            migrating = {key: meta["sha256"] for key, (meta, _) in self.packages.items()}
            for candidate in target.glob("*/*.zip"):
                _plain_file(candidate)
                if candidate.parent.is_symlink() or candidate.parent.is_junction():
                    raise ValueError(tr("Mod 库中的目标不是普通 ZIP 文件。"))
                try:
                    meta = self.read_package(candidate)
                except (OSError, ValueError, TypeError, KeyError, RuntimeError, zipfile.BadZipFile):
                    continue
                key = meta["id"], meta["version"]
                if key in migrating:
                    expected = target / key[0] / (key[1] + ".zip")
                    if meta["sha256"] != migrating[key] or candidate != expected:
                        raise ValueError(tr("Mod 库目标已有不同内容：{value0}", value0=str(candidate.relative_to(target))))
            entries = []
            for item in sorted(source.glob("*/*.zip")):
                _plain_file(item)
                if item.parent.is_symlink() or item.parent.is_junction():
                    raise ValueError(tr("Mod 库中的目标不是普通 ZIP 文件。"))
                relative = item.relative_to(source)
                destination = target / relative
                if destination.parent.is_symlink() or destination.parent.is_junction():
                    raise ValueError(tr("Mod 库中的目标不是普通 ZIP 文件。"))
                fingerprint = digest(item)
                if destination.exists():
                    _plain_file(destination)
                    if digest(destination) != fingerprint:
                        raise ValueError(tr("Mod 库目标已有不同内容：{value0}", value0=str(relative)))
                entries.append((item, destination, fingerprint))
            inventory = {item: fingerprint for item, _, fingerprint in entries}
            for meta, indexed in self.packages.values():
                if indexed.resolve() not in inventory or inventory[indexed.resolve()] != meta["sha256"]:
                    raise ValueError(tr("本地 Mod ZIP 已变化，请刷新后重试。"))
            created = []
            try:
                for item, destination, fingerprint in entries:
                    if destination.exists():
                        continue
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    # The final ZIP name becomes visible only after a complete
                    # copy. Windows rename fails if a racing destination exists.
                    handle, name = tempfile.mkstemp(prefix=".library-copy-", dir=destination.parent)
                    staging = Path(name)
                    try:
                        with os.fdopen(handle, "wb") as outgoing, item.open("rb") as incoming:
                            shutil.copyfileobj(incoming, outgoing)
                            outgoing.flush()
                            os.fsync(outgoing.fileno())
                        if digest(staging) != fingerprint or digest(item) != fingerprint:
                            raise ValueError(tr("迁移时 Mod ZIP 已变化，请重试。"))
                        if os.name == "nt":
                            os.rename(staging, destination)
                        else:
                            os.link(staging, destination)
                        created.append(destination)
                    finally:
                        staging.unlink(missing_ok=True)
                if set(source.glob("*/*.zip")) != {row[0] for row in entries}:
                    raise ValueError(tr("迁移时 Mod ZIP 已变化，请重试。"))
                for item, destination, fingerprint in entries:
                    if digest(item) != fingerprint or digest(destination) != fingerprint:
                        raise ValueError(tr("迁移时 Mod ZIP 已变化，请重试。"))
                pending = deepcopy(self.state)
                pending["package_directory"] = str(target)
                self._commit_state(pending)
            except Exception:
                # Only files exclusively created by this operation are removed.
                for item in reversed(created):
                    item.unlink(missing_ok=True)
                raise
            self._reload_packages()

    def uninstall_plan(self, keys):
        selected = list(dict.fromkeys(tuple(key) for key in keys))
        rows = []
        for key in selected:
            if len(key) != 2 or key not in self.packages:
                raise ValueError(tr("缺少选中的 Mod 版本"))
            path = self._package_path(key)
            meta, indexed_path = self.packages[key]
            _plain_file(path)
            if path.resolve() != indexed_path.resolve() or digest(path) != meta["sha256"]:
                raise ValueError(tr("本地 Mod ZIP 已变化，请刷新后重试。"))
            references = []
            for name, enabled in self.state["profiles"].items():
                members = self.state.get("members", {}).get(name, enabled)
                member = members.get(key[0]) == key[1]
                active = enabled.get(key[0]) == key[1]
                resolved = self.resolve(enabled, profile=name, inspect_only=True)
                implicit = any((item["id"], item["version"]) == key for item, _ in resolved) and not active
                if member or active or implicit:
                    references.append({"profile": name, "member": member, "enabled": active, "implicit": implicit})
            rows.append({"id": key[0], "version": key[1], "label": meta.get("label", key[0]),
                         "path": str(path), "bytes": path.stat().st_size, "sha256": meta["sha256"],
                         "references": references})
        return {"packages": rows, "total_bytes": sum(row["bytes"] for row in rows),
                "referenced": any(row["references"] for row in rows)}

    def _uninstall_state(self, plan, token):
        pending = deepcopy(self.state)
        pending.setdefault("members", {})
        pending.setdefault("dependency_exclusions", {})
        pending.setdefault("profile_order", {})
        markers = set(pending.get("removed_mods", []))
        for row in plan["packages"]:
            ident, number = row["id"], row["version"]
            markers.add(ident + "|" + number)
            referenced = {entry["profile"] for entry in row["references"]}
            for name, enabled in pending["profiles"].items():
                members = pending["members"].setdefault(name, dict(enabled))
                for mapping in (members, enabled):
                    if mapping.get(ident) == number:
                        del mapping[ident]
                if name in referenced and ident not in members and ident not in enabled:
                    exclusions = set(pending["dependency_exclusions"].get(name, []))
                    exclusions.add(ident)
                    pending["dependency_exclusions"][name] = sorted(exclusions)
                    pending["profile_order"][name] = [
                        item for item in pending["profile_order"].get(name, []) if item != ident]
            pending["mod_order"] = [item for item in pending.get("mod_order", []) if item != ident + "|" + number]
        pending["removed_mods"] = sorted(markers)
        pending["_last_library_transaction"] = token
        return pending

    def uninstall_packages(self, keys, *, remove_references):
        if type(remove_references) is not bool:
            raise TypeError("remove_references must be a boolean")
        with self._library_lock:
            self.recover_library_operations()
            plan = self.uninstall_plan(keys)
            if plan["referenced"] and not remove_references:
                raise ValueError(tr("这些 Mod 仍被配置档使用，请先确认移除引用。"))
            if not plan["packages"]:
                return {**plan, "deleted_bytes": 0, "cleanup_pending": False}
            token = uuid4().hex
            base = self.package_directory.resolve()
            quarantine = base / (".uninstall-" + token)
            quarantine.mkdir(mode=0o700)
            journal_path = self.root / "library-transactions" / (token + ".json")
            pending = self._uninstall_state(plan, token)
            record = {"schema": 1, "token": token, "base": str(base), "committed": False,
                      "before_state_sha256": digest(self.file) if self.file.exists() else None,
                      "after_state_sha256": _state_digest(pending),
                      "packages": [{"id": row["id"], "version": row["version"], "sha256": row["sha256"],
                                    "source": row["path"]}
                                   for row in plan["packages"]]}
            try:
                _atomic_json(journal_path, record)
            except Exception:
                quarantine.rmdir()
                raise
            moved = []
            try:
                for index, row in enumerate(plan["packages"]):
                    source = Path(row["path"])
                    _plain_file(source)
                    if digest(source) != row["sha256"]:
                        raise ValueError(tr("本地 Mod ZIP 已变化，请刷新后重试。"))
                    parked = quarantine / (str(index) + ".zip")
                    os.rename(source, parked)
                    moved.append((source, parked))
                self._commit_state(pending)
            except Exception:
                for source, parked in reversed(moved):
                    if source.exists():
                        raise RuntimeError(tr("卸载恢复遇到目标冲突，暂存文件已保留。"))
                    os.rename(parked, source)
                quarantine.rmdir()
                journal_path.unlink()
                raise
            for row in plan["packages"]:
                self.packages.pop((row["id"], row["version"]), None)
            self.removed = set(self.state.get("removed_mods", []))
            record["committed"] = True
            try:
                _atomic_json(journal_path, record)
            except OSError:
                # Recovery recognizes the committed state by its exact hash.
                return {**plan, "deleted_bytes": 0, "cleanup_pending": True}
            cleanup_pending = not self._finish_uninstall(journal_path, record)
            deleted_bytes = sum(row["bytes"] for index, row in enumerate(plan["packages"])
                                if not (quarantine / (str(index) + ".zip")).exists())
            return {**plan, "deleted_bytes": deleted_bytes, "cleanup_pending": cleanup_pending}

    def _finish_uninstall(self, journal_path, record):
        base = Path(record["base"])
        quarantine = base / (".uninstall-" + record["token"])
        try:
            for index in range(len(record["packages"])):
                (quarantine / (str(index) + ".zip")).unlink(missing_ok=True)
            if quarantine.exists():
                quarantine.rmdir()
            journal_path.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def recover_library_operations(self):
        """Call after reading state and before scanning the package library."""
        with self._library_lock:
            for journal in sorted((self.root / "library-transactions").glob("*.json")):
                record = json.loads(journal.read_text("utf-8"))
                token = record.get("token")
                if (record.get("schema") != 1 or not isinstance(token, str) or len(token) != 32 or
                        any(c not in "0123456789abcdef" for c in token) or journal.stem != token):
                    raise ValueError(tr("Mod 库恢复记录无效。"))
                base = Path(record["base"])
                if not base.is_absolute() or base != base.resolve():
                    raise ValueError(tr("Mod 库恢复记录无效。"))
                quarantine = base / (".uninstall-" + token)
                if quarantine.is_symlink() or quarantine.is_junction():
                    raise ValueError(tr("Mod 库恢复记录无效。"))
                current_hash = digest(self.file) if self.file.exists() else None
                if record.get("committed") is True or current_hash == record["after_state_sha256"]:
                    # Persist recognition before a subsequent operation replaces
                    # the state marker, even if cleanup remains temporarily busy.
                    record["committed"] = True
                    _atomic_json(journal, record)
                    self._finish_uninstall(journal, record)
                    continue
                if current_hash != record["before_state_sha256"]:
                    raise RuntimeError(tr("Mod 库恢复时配置已变化，暂存文件已保留。"))
                for index, row in enumerate(record["packages"]):
                    ident, number = row["id"], row["version"]
                    if not safe_id(ident):
                        raise ValueError(tr("Mod 库恢复记录无效。"))
                    version(number)
                    source = base / ident / (number + ".zip")
                    parked = quarantine / (str(index) + ".zip")
                    if str(source) != row["source"]:
                        raise ValueError(tr("Mod 库恢复记录无效。"))
                    if not source.exists() and not parked.exists():
                        raise RuntimeError(tr("Mod 库恢复文件缺失，恢复记录已保留。"))
                    if source.exists() and not parked.exists():
                        _plain_file(source)
                        if digest(source) != row["sha256"]:
                            raise RuntimeError(tr("卸载恢复遇到目标冲突，暂存文件已保留。"))
                    if parked.exists():
                        _plain_file(parked)
                        if source.exists() or digest(parked) != row["sha256"]:
                            raise RuntimeError(tr("卸载恢复遇到目标冲突，暂存文件已保留。"))
                        if source.parent.is_symlink() or source.parent.is_junction():
                            raise ValueError(tr("Mod 库恢复记录无效。"))
                        source.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(parked, source)
                if quarantine.exists():
                    quarantine.rmdir()
                journal.unlink()
