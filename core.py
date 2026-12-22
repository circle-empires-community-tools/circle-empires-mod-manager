"""Package, profile and Windows Steam launch operations."""
from __future__ import annotations
from i18n import display_mod, get_language, tr

import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
import uuid
import zipfile
from contextlib import contextmanager
from zip_budget import preflight_zip

from package_format import (CAPACITY, EXPERIENCE, GAME_BUILD as CE2_BUILD, GAME_HASH as CE2_HASH,
                            LOADER_DEP, MAX_PACKAGE, OFFICIAL_MODS, ONLINE, digest, members, package_meta,
                            safe_id, version, game_id as validate_game_id)
from load_scope import scoped_metadata
from dependency_rules import version_satisfies
from library_ops import LibraryOperations
from path_compat import PathCompatibilityError, loader_session_path, cleanup_alias
from game_definition import GAMES, pe_machine
from game_context import select_game, game_root, check_library_path, route_for_game
from legacy_rivals import import_legacy_rivals

RESOURCE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources"
BOOTSTRAP_ROOT = Path(os.environ["LOCALAPPDATA"]) / "ZiqiCE2"


def atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, pending = tempfile.mkstemp(prefix=".ce2-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


def put_json(path: Path, data: object) -> None:
    atomic(path, json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8"))


def read_json(path: Path) -> object:
    return json.loads(path.read_text("utf-8-sig"))



def profile_root():
    preview = BOOTSTRAP_ROOT / "ui-preview"
    if (RESOURCE / "ui-preview").is_file():
        return preview
    for flag, filename in (("--updated-ack", "ack.json"), ("--apply-app-update", "plan.json")):
        if flag not in sys.argv:
            continue
        args = sys.argv[sys.argv.index(flag) + 1:]
        if not args:
            continue
        path = Path(args[0]).resolve()
        token = path.parent.name
        if not re.fullmatch("[0-9a-f]{32}", token):
            continue
        if flag == "--updated-ack" and (len(args) < 2 or args[1] != token):
            continue
        for root in (BOOTSTRAP_ROOT, preview):
            if path == (root / "updates" / token / filename).resolve():
                return root
    try:
        choice = read_json(BOOTSTRAP_ROOT / "profile-location.json")
        preferred = {".": BOOTSTRAP_ROOT, "ui-preview": preview}.get(choice.get("root"))
        if preferred is not None and (preferred / "profiles.json").is_file():
            return preferred
    except (AttributeError, OSError, ValueError, TypeError):
        pass
    dates = {}
    for root in (BOOTSTRAP_ROOT, preview):
        try:
            dates[root] = (root / "profiles.json").stat().st_mtime_ns
        except OSError:
            continue
    return max(dates, key=dates.get, default=BOOTSTRAP_ROOT)


GLOBAL_ROOT = profile_root()
ACTIVE_GAME = select_game(GLOBAL_ROOT, sys.argv)
GAME = GAMES[ACTIVE_GAME]
ROOT = game_root(GLOBAL_ROOT, ACTIVE_GAME)
APP_ID = GAME.steam_app_id
GAME_EXE = GAME.executable
ASSEMBLY = Path(GAME.runtime_assembly)
GAME_BUILD_FILE = Path(GAME.native_build_file) if GAME.native_build_file else None
GAME_BUILD, GAME_HASH = (CE2_BUILD, CE2_HASH) if ACTIVE_GAME == "ce2" else ("", "")


def remember_profile_root():
    if (GLOBAL_ROOT / "profiles.json").is_file():
        try:
            put_json(BOOTSTRAP_ROOT / "profile-location.json",
                     {"root": "ui-preview" if GLOBAL_ROOT.name == "ui-preview" else "."})
        except OSError:
            pass


@contextmanager
def bounded_zip(path, expected_sha=None):
    """Apply budgets before opening ZIP metadata and reuse the verified handle."""
    with path.open("rb") as stream:
        preflight_zip(stream)
        if expected_sha is not None:
            stream.seek(0)
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha:
                raise ValueError(tr("配置档锁定的 Mod 包已经变化"))
        with zipfile.ZipFile(stream) as archive:
            yield archive


class Store(LibraryOperations):
    def __init__(self, root: Path = ROOT, *, game_id=ACTIVE_GAME, global_root=GLOBAL_ROOT):
        root.mkdir(parents=True, exist_ok=True)
        self.root = root
        self.game_id = validate_game_id(game_id)
        self.global_root = Path(global_root)
        self.file = root / "profiles.json"
        self.state = read_json(self.file) if self.file.is_file() else {
            "selected": tr("默认"), "profiles": {tr("默认"): {}}, "steam_override": ""
        }
        if self.state.get("game_id", self.game_id) != self.game_id:
            raise ValueError(tr("配置档所属游戏不一致"))
        if self.game_id == "rivals":
            self.state["game_id"] = self.game_id
        self.packages = {}
        self.removed = set(self.state.get("removed_mods", ()))
        self.state.setdefault("steam_override", "")
        self.state.setdefault("members", {})
        self.state.setdefault("profile_order", {})
        self.state.setdefault("dependency_exclusions", {})
        for name, enabled in self.state["profiles"].items():
            self.state["members"].setdefault(name, dict(enabled))
        prior = self.state.get("mod_order", [])
        if isinstance(prior, list):
            for name in self.state["profiles"]:
                self.state["profile_order"].setdefault(name, [item.split("|")[0] for item in prior
                                                               if isinstance(item, str)])
        self.recover_library_operations()
        self._reload_packages()

    def _commit_state(self, pending):
        put_json(self.file, pending)
        self.state = pending

    def _reload_packages(self):
        self.removed = set(self.state.get("removed_mods", ()))
        self.packages = {}
        for path in sorted(self.package_directory.glob("*/*.zip")):
            try:
                meta = scoped_metadata(self.read_package(path))
                key = meta["id"], meta["version"]
                if "|".join(key) not in self.removed:
                    self.packages[key] = meta, path
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile):
                continue

    def read_package(self, path, *, allow_legacy=True):
        try:
            return package_meta(path, expected_game_id=self.game_id)
        except ValueError:
            if self.game_id != "rivals" or not allow_legacy:
                raise
            with bounded_zip(path) as archive:
                if "mod.json" not in members(archive):
                    raise
            return import_legacy_rivals(path)

    def check_package_directory(self, path):
        return check_library_path(path, self.global_root, self.game_id)

    def set_game_directory(self, path):
        value = str(Path(path).expanduser().absolute()) if path else ""
        if value and not valid_game_directory(Path(value)):
            raise ValueError(tr('此目录缺少游戏程序或游戏程序集：{value0}', value0=value))
        self._commit_state({**self.state, "game_directory": value})

    @property
    def current_members(self):
        return self.state["members"].get(self.state["selected"], self.selected)

    def latest(self):
        result = {}
        for (ident, number), (meta, _) in self.packages.items():
            if ident not in result or version(number) > version(result[ident]["version"]):
                result[ident] = meta
        return result

    def change_members(self, name, members, enabled):
        if any(members.get(ident) != number for ident, number in enabled.items()):
            raise ValueError(tr('启用的 Mod 必须在当前配置档中'))
        self.resolve(enabled, profile=name, inspect_only=True)
        prior_members = self.state["members"].get(name, {})
        exclusions = set(self.state["dependency_exclusions"].get(name, ()))
        exclusions.update(set(prior_members) - set(members))
        exclusions.difference_update(members)
        pending = {**self.state, "profiles": {**self.state["profiles"], name: enabled},
                   "members": {**self.state["members"], name: members},
                   "dependency_exclusions": {**self.state["dependency_exclusions"], name: sorted(exclusions)}}
        put_json(self.file, pending)
        self.state = pending

    def add(self, name, keys, *, allow_older=False):
        members = dict(self.state["members"].get(name, self.state["profiles"][name]))
        enabled = dict(self.state["profiles"][name])
        replaced = []
        for ident, number in keys:
            current = members.get(ident)
            if current == number:
                continue
            if current is not None and not allow_older and version(current) > version(number):
                continue
            if (ident, number) not in self.packages:
                raise ValueError(tr('缺少选中的 Mod 版本'))
            if current is not None and version(number) > version(current):
                replaced.append((ident, current))
            members[ident] = number
            if ident in enabled:
                enabled[ident] = number
        self.change_members(name, members, enabled)
        self.prune_replaced(replaced)

    @property
    def selected(self):
        return self.state["profiles"][self.state["selected"]]

    def save(self):
        put_json(self.file, self.state)

    def install(self, source: Path, *, bundled=False, expected=None):
        meta = scoped_metadata(self.read_package(source, allow_legacy=expected is None))
        key = meta["id"], meta["version"]
        existing = self.packages.get(key)
        if any(ident.casefold() == key[0].casefold() and ident != key[0]
               for ident, _ in self.packages):
            raise ValueError(tr('Mod ID 与已安装的 ID 仅大小写不同'))
        if meta["author"] and meta["name"] and any(ident != key[0] and number == key[1] and
               (other["author"], other["name"]) == (meta["author"], meta["name"])
               for (ident, number), (other, _) in self.packages.items()):
            raise ValueError(tr('此作者、包名和版本已由其他 Mod ID 使用'))
        if expected is not None and (meta["game_id"] != expected.get("game_id", "ce2")
                or any(meta[field] != expected[field] for field in ("id", "version", "sha256"))):
            raise ValueError(tr('下载包与发布清单不一致'))
        if self.game_id == "ce2" and meta["id"] in OFFICIAL_MODS and not bundled and expected is None:
            if existing is None or existing[0]["sha256"] != meta["sha256"]:
                raise ValueError(tr('梓奇的官方 Mod 请从 Mod 商店安装'))
        if existing:
            if existing[0]["sha256"] != meta["sha256"]:
                raise ValueError(tr('同一 Mod 版本已有不同内容'))
            return meta
        self.check_package_directory(self.package_directory)
        target = self._package_path(key)
        payload = source.read_bytes()
        if hashlib.sha256(payload).hexdigest() != meta["sha256"]:
            raise ValueError(tr("读取期间 Mod 包发生变化"))
        if target.exists():
            if not target.is_file() or digest(target) != meta["sha256"]:
                raise ValueError(tr("同一 Mod 版本已有不同内容"))
        else:
            atomic(target, payload)
        marker = "|".join(key)
        if marker in self.removed:
            remaining = self.removed - {marker}
            pending = {**self.state, "removed_mods": sorted(remaining)}
            put_json(self.file, pending)
            self.state, self.removed = pending, remaining
        self.packages[key] = meta, target
        return meta

    def remove(self, ident, selected_version):
        if self.current_members.get(ident) != selected_version:
            return
        name = self.state["selected"]
        members = dict(self.current_members)
        enabled = dict(self.selected)
        del members[ident]
        enabled.pop(ident, None)
        self.change_members(name, members, enabled)

    def prune_replaced(self, replaced):
        if not replaced:
            return
        pinned = {(ident, number) for group in ("profiles", "members")
                  for items in self.state[group].values() for ident, number in items.items()}
        dependencies = {dependency for meta, _ in self.packages.values() for dependency in meta["dependencies"]}
        ranges = {}
        for meta, _ in self.packages.values():
            for rule in meta.get("dependency_rules", ()):
                if rule["required"]:
                    ranges.setdefault(rule["id"], set()).add(rule["version_range"])
        for key in replaced:
            package = self.packages.get(key)
            if package is None or key in pinned:
                continue
            meta, path = package
            reference = f'{meta["author"]}-{meta["name"]}-{meta["version"]}'
            if reference in dependencies or any(version_satisfies(meta["version"], rule_range)
                                               for rule_range in ranges.get(meta["id"], ())):
                continue
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue
            del self.packages[key]

    def resolve(self, enabled=None, *, profile=None, warnings=None, inspect_only=False, multiplayer=False):
        selection = self.selected if enabled is None else enabled
        profile_name = profile or self.state["selected"]
        members_in_profile = self.state["members"].get(profile_name, {})
        exclusions = set(self.state["dependency_exclusions"].get(profile_name, ()))
        by_ref = {}
        by_family = {}
        by_id = {}
        for meta, path in self.packages.values():
            if meta.get("author") and meta.get("name"):
                by_ref[f'{meta["author"]}-{meta["name"]}-{meta["version"]}'] = meta, path
                by_family.setdefault((meta["author"], meta["name"]), []).append((meta, path))
            by_id.setdefault(meta["id"], []).append((meta, path))
        for choices in [*by_family.values(), *by_id.values()]:
            choices.sort(key=lambda item: version(item[0]["version"]), reverse=True)

        picked = {}
        visiting = set()
        completed = set()
        traversed = set()
        ordered = []
        emitted = set()

        def title(meta):
            return display_mod(meta)["label"]

        def report(owner, root, message):
            key = owner, root, message
            if warnings is not None and key not in emitted:
                warnings.append({"affected_id": owner, "root_id": root, "message": message})
                emitted.add(key)

        # Explicit enabled versions are selected before traversing any dependencies.
        for ident, number in selection.items():
            if not safe_id(ident):
                raise ValueError(tr("Mod ID 或作者无效"))
            version(number)
            package = self.packages.get((ident, number))
            if package is None:
                file = self.package_directory / ident / (number + ".zip")
                if not inspect_only and file.exists():
                    # A corrupt or misidentified local file remains a file error,
                    # rather than being mistaken for an absent dependency.
                    meta = self.read_package(file)
                    if (meta["id"], meta["version"]) != (ident, number):
                        raise ValueError(tr("本地包身份与所选版本不一致"))
                report(ident, ident, tr("选定的 {value0} v{value1} 本地不可用，将跳过；启动时仍会校验文件。",
                                       value0=ident, value1=number))
            else:
                picked[ident] = package

        def dependency(parent, reference, root):
            if self.game_id == "ce2" and reference == LOADER_DEP:
                return None
            parts = reference.rsplit("-", 2)
            if len(parts) != 3:
                raise ValueError(tr("依赖清单无效"))
            author, name, required_version = parts
            version(required_version)
            exact = by_ref.get(reference)
            family = by_family.get((author, name), [])
            if exact is None and not family:
                report(parent["id"], root, tr("{value0} v{value1} 要求 {value2}，本地未安装，将跳过该前置。",
                       value0=title(parent), value1=parent["version"], value2=reference))
                return None
            candidate = exact or family[0]
            required, _ = candidate
            ident = required["id"]
            if self.game_id == "ce2" and ident == ONLINE and ident not in selection:
                report(parent["id"], root, tr("{value0} v{value1} 要求 {value2} v{value3}，联机服务未启用。",
                       value0=title(parent), value1=parent["version"],
                       value2=title(required), value3=required_version))
                return None
            if ident in exclusions and ident not in selection:
                report(parent["id"], root, tr("{value0} v{value1} 要求 {value2} v{value3}，该前置已移出当前配置档。",
                       value0=title(parent), value1=parent["version"],
                       value2=title(required), value3=required_version))
                return None
            if ident in members_in_profile and ident not in selection:
                report(parent["id"], root, tr("{value0} v{value1} 要求 {value2} v{value3}，该前置已停用。",
                       value0=title(parent), value1=parent["version"],
                       value2=title(required), value3=required_version))
                return None
            if ident in selection and ident not in picked:
                report(parent["id"], root, tr("{value0} v{value1} 要求 {value2} v{value3}，选定版本本地缺失。",
                       value0=title(parent), value1=parent["version"],
                       value2=title(required), value3=required_version))
                return None
            chosen = picked.setdefault(ident, candidate)
            actual = chosen[0]
            if actual["version"] != required_version:
                report(parent["id"], root, tr("{value0} v{value1} 要求 {value2} v{value3}，当前选用 v{value4}。",
                       value0=title(parent), value1=parent["version"], value2=title(required),
                       value3=required_version, value4=actual["version"]))
            return chosen

        def typed_dependency(parent, rule, root):
            ident, wanted = rule["id"], rule["version_range"]
            chosen = picked.get(ident)
            if rule["when"] == "multiplayer" and not multiplayer:
                # The profile preview reports a mismatch without adding a dependency edge.
                owner = parent["id"]
                if (inspect_only and warnings is not None and owner in selection and ident in selection
                        and chosen is not None and not version_satisfies(chosen[0]["version"], wanted)):
                    actual = chosen[0]
                    message = (
                        f'Multiplayer only · {title(parent)} v{parent["version"]} lists '
                        f'{title(actual)} ({wanted}) as compatible. The selected version is v{actual["version"]}.'
                        if get_language() == "en" else
                        f'仅联机 · {title(parent)} v{parent["version"]} 声明兼容 '
                        f'{title(actual)}（{wanted}），当前选用 v{actual["version"]}。'
                    )
                    report(owner, owner, message)
                return None
            if chosen is None and not rule["required"]:
                return None
            if chosen is None:
                choices = by_id.get(ident, ())
                if ident in selection:
                    reason = ("选定版本本地缺失", "the selected version is missing locally")
                elif self.game_id == "ce2" and ident.casefold() == ONLINE:
                    reason = ("联机服务未启用", "the multiplayer service is not enabled")
                elif ident in exclusions:
                    reason = ("该前置已移出当前配置档", "the dependency was removed from this profile")
                elif ident in members_in_profile:
                    reason = ("该前置已停用", "the dependency is disabled")
                elif not choices:
                    reason = ("本地未安装该前置", "the dependency is not installed")
                else:
                    reason = None
                if reason:
                    message = (f'{title(parent)} v{parent["version"]} requires {ident} ({wanted}); {reason[1]}.'
                               if get_language() == "en" else
                               f'{title(parent)} v{parent["version"]} 要求 {ident}（{wanted}）；{reason[0]}。')
                    report(parent["id"], root, message)
                    return None
                chosen = next((item for item in choices if version_satisfies(item[0]["version"], wanted)), choices[0])
                picked[ident] = chosen
            actual = chosen[0]
            if not version_satisfies(actual["version"], wanted):
                message = (f'{title(parent)} v{parent["version"]} expects {title(actual)} ({wanted}); using v{actual["version"]}.'
                           if get_language() == "en" else
                           f'{title(parent)} v{parent["version"]} 要求 {title(actual)}（{wanted}）；当前选用 v{actual["version"]}。')
                report(parent["id"], root, message)
            return chosen

        def visit(package, root):
            meta, path = package
            ident = meta["id"]
            if (ident, root) in traversed:
                return
            traversed.add((ident, root))
            visiting.add(ident)
            if meta.get("dependencies") is None:
                report(ident, root, f"{title(meta)}: " + tr("前置元数据尚未核实。"))
            legacy = (dependency(meta, reference, root) for reference in (meta.get("dependencies") or ()))
            typed = (typed_dependency(meta, rule, root) for rule in meta.get("dependency_rules", ()))
            for chosen in itertools.chain(legacy, typed):
                if chosen is None:
                    continue
                target = chosen[0]
                if target["id"] in visiting:
                    report(ident, root, tr("{value0} v{value1} 与 {value2} v{value3} 存在循环依赖，将继续加载可用部分。",
                           value0=title(meta), value1=meta["version"],
                           value2=title(target), value3=target["version"]))
                    continue
                visit(chosen, root)
            visiting.remove(ident)
            if ident not in completed:
                completed.add(ident)
                ordered.append((meta, path))

        order = self.state["profile_order"].get(profile_name, [])
        for ident in dict.fromkeys([*order, *sorted(selection)]):
            if ident in selection and ident in picked:
                visit(picked[ident], ident)
        return ordered

    def export_profile(self, target: Path):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            pending = Path(tmp) / "profile.zip"
            resolved = self.resolve()
            payloads = {(meta["id"], meta["version"]): (meta, path) for meta, path in resolved}
            for key in self.current_members.items():
                if key not in self.packages:
                    raise ValueError(tr('缺少配置档中的 Mod {value0} {value1}', value0=key[0], value1=key[1]))
                payloads.setdefault(key, self.packages[key])
            name = self.state["selected"]
            with zipfile.ZipFile(pending, "w", compression=zipfile.ZIP_STORED) as archive:
                archive.writestr("profile.json", json.dumps({
                    "schema": 1, **({"game_id": self.game_id} if self.game_id != "ce2" else {}),
                    "name": name, "enabled": self.selected, "members": self.current_members,
                    "order": self.state["profile_order"].get(name, []),
                    "dependency_exclusions": self.state["dependency_exclusions"].get(name, []),
                    "packages": [meta for meta, _ in payloads.values()]
                }, ensure_ascii=False))
                for meta, path in payloads.values():
                    archive.write(path, f'packages/{meta["id"]}/{meta["version"]}.zip')
            if pending.stat().st_size > MAX_PACKAGE:
                raise ValueError(tr('配置档超过整包大小限制'))
            atomic(target, pending.read_bytes())

    def import_profile(self, path: Path):
        if path.stat().st_size > MAX_PACKAGE:
            raise ValueError(tr('配置档超过整包大小限制'))
        with bounded_zip(path) as archive, tempfile.TemporaryDirectory(dir=self.root) as tmp:
            files = members(archive)
            if "profile.json" not in files:
                raise ValueError(tr('配置整包缺少配置档'))
            config = json.loads(archive.read(files["profile.json"]).decode("utf-8-sig"))
            if not isinstance(config, dict) or config.get("schema") != 1:
                raise ValueError(tr('配置档格式无效'))
            if validate_game_id(config.get("game_id", "ce2")) != self.game_id:
                raise ValueError(tr("配置档所属游戏不一致"))
            enabled = config.get("enabled")
            included = config.get("members", enabled)
            order = config.get("order", [])
            entries = config.get("packages")
            exclusions = config.get("dependency_exclusions", [])
            if (not isinstance(enabled, dict) or not isinstance(included, dict) or
                    not isinstance(order, list) or not all(isinstance(i, str) and safe_id(i) for i in order) or
                    not isinstance(entries, list) or
                    any(included.get(ident) != number for ident, number in enabled.items())):
                raise ValueError(tr('配置档清单无效'))
            if (not isinstance(exclusions, list) or
                    any(not isinstance(ident, str) or not safe_id(ident) or ident in included
                        for ident in exclusions)):
                raise ValueError(tr('配置档清单无效'))
            for ident, number in included.items():
                if not safe_id(ident):
                    raise ValueError(tr('配置档中的 Mod ID 无效'))
                version(number)
            validated = {}
            for meta in entries:
                if not isinstance(meta, dict) or not isinstance(meta.get("id"), str) or not safe_id(meta["id"]):
                    raise ValueError(tr('配置档中的 Mod ID 无效'))
                number = meta.get("version")
                version(number)
                key = meta["id"], number
                if key in validated:
                    raise ValueError(tr('配置整包包含重复的 Mod 版本'))
                filename = f"packages/{key[0]}/{key[1]}.zip"
                if filename not in files:
                    raise ValueError(tr('配置整包缺少清单中的 Mod'))
                source = Path(tmp) / (uuid.uuid4().hex + ".zip")
                source.write_bytes(archive.read(files[filename]))
                actual = self.read_package(source)
                if any(actual[field] != meta.get(field) for field in ("id", "version", "sha256")):
                    raise ValueError(tr('配置档中的包校验失败'))
                if self.game_id == "ce2" and actual["id"] in OFFICIAL_MODS:
                    existing = self.packages.get(key)
                    if existing is None or existing[0]["sha256"] != actual["sha256"]:
                        raise ValueError(tr('请先从 Mod 商店安装对应的梓奇 Mod 版本'))
                validated[key] = source
            if any(key not in validated for key in included.items()):
                raise ValueError(tr('配置整包缺少配置档中的 Mod'))
            for source in validated.values():
                self.install(source)
            self.resolve(enabled)
            base = str(config.get("name", "导入"))[:40].strip() or "导入"
            name, index = base, 2
            while name in self.state["profiles"]:
                name, index = f"{base} ({index})", index + 1
            pending = {**self.state, "selected": name,
                       "profiles": {**self.state["profiles"], name: enabled},
                       "members": {**self.state["members"], name: included},
                       "profile_order": {**self.state["profile_order"], name: list(dict.fromkeys(order))},
                       "dependency_exclusions": {**self.state["dependency_exclusions"], name: sorted(set(exclusions))}}
            put_json(self.file, pending)
            self.state = pending


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ServerOperationError(RuntimeError):
    def __init__(self, message, status, *, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


def maintenance_error_code(status, body):
    """Decode stable account errors and older shop compare-and-set responses."""
    if len(body) <= 8192:
        try:
            payload = json.loads(body.decode("utf-8"))
            code = payload.get("error") if isinstance(payload, dict) else None
            if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,47}", code):
                return code
        except (UnicodeError, ValueError, RecursionError):
            pass
    return {401: "invalid_session", 403: "permission_denied", 409: "revision_conflict"}.get(
        status, "request_failed")


class Service:
    def __init__(self, base: str, *, game_id=ACTIVE_GAME):
        parsed = urlsplit(base)
        local = parsed.hostname in {"127.0.0.1", "localhost"}
        if base and (parsed.scheme != "https" and not (local and parsed.scheme == "http") or
                     not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError(tr('服务地址需要 HTTPS'))
        self.base = base.rstrip("/")
        self.game_id = validate_game_id(game_id)
        certificate = RESOURCE / "server-cert.pem"
        self.explicit_ca = certificate.is_file()
        self.ssl = ssl.create_default_context(cafile=str(certificate) if self.explicit_ca else None)
        self.opener = build_opener(NoRedirect(), HTTPSHandler(context=self.ssl))

    def game_route(self, route):
        return route_for_game(self.game_id, route)

    def request(self, route, *, data=None, limit=256 * 1024):
        if not self.base:
            raise RuntimeError(tr('服务地址尚未配置'))
        route = self.game_route(route)
        headers = {"Accept": "application/json"}
        raw = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        try:
            with self.opener.open(Request(self.base + route, data=raw, headers=headers), timeout=9) as response:
                content = response.read(limit + 1)
        except HTTPError as error:
            raise RuntimeError(tr('服务返回 HTTP {value0}', value0=error.code)) from None
        if len(content) > limit:
            raise ValueError(tr('服务数据超过大小限制'))
        return content

    def json(self, route, **kwargs):
        result = json.loads(self.request(route, **kwargs))
        if isinstance(result, dict) and route.startswith(("/ce2/v1/shop/", "/ce2/v1/mods/",
                                                         "/ce2/v1/games/")):
            packages = result.get("packages")
            if isinstance(packages, list):
                for item in packages:
                    if isinstance(item, dict) and item.get("game_id", "ce2") != self.game_id:
                        raise ValueError(tr("服务返回了另一款游戏的 Mod"))
        return result

    def download(self, route, destination, entry, limit=MAX_PACKAGE):
        size = entry.get("size")
        sha = entry.get("sha256")
        if type(size) is not int or not 1 <= size <= limit or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
            raise ValueError(tr('发布文件校验信息无效'))
        if not self.base:
            raise ValueError(tr('下载接口无效'))
        request = Request(self.base + self.game_route(route))
        destination.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                pending = Path(stream.name)
                hasher = hashlib.sha256()
                length = 0
                with self.opener.open(request, timeout=30) as response:
                    while block := response.read(64 * 1024):
                        length += len(block)
                        if length > size:
                            raise ValueError(tr('下载文件超过发布大小'))
                        hasher.update(block)
                        stream.write(block)
                if length != size or hasher.hexdigest() != sha:
                    raise ValueError(tr('下载文件大小或哈希不匹配'))
            os.replace(pending, destination)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)

    @staticmethod
    def _publisher_headers(token, auth):
        if auth is None:
            if isinstance(token, str) and re.fullmatch("[0-9a-f]{64}", token):
                return {"X-CE2-Publisher": token}
        elif isinstance(auth, dict) and set(auth) == {"Authorization"}:
            bearer = auth["Authorization"]
            if isinstance(bearer, str) and re.fullmatch(r"Bearer [0-9a-f]{64}", bearer):
                return {"Authorization": bearer}
        raise ValueError(tr('作者身份或本机发布凭据无效'))

    def author_mod(self, ident, author, token=None, changes=None, *, auth=None):
        if (not isinstance(ident, str) or not safe_id(ident) or not isinstance(author, str) or
                not safe_id(author)):
            raise ValueError(tr('作者身份或本机发布凭据无效'))
        credential_headers = self._publisher_headers(token, auth)
        if not self.base:
            raise RuntimeError(tr('商店服务地址尚未配置。'))
        if changes is not None:
            allowed = {"expected_revision", "expected_metadata_revision", "expected_sha256", "listed",
                       "description", "long_description", "tags"}
            valid = isinstance(changes, dict) and bool(set(changes) & {"listed", "description", "long_description", "tags"})
            valid = valid and not set(changes) - allowed and isinstance(changes.get("expected_sha256"), str)
            valid = valid and re.fullmatch("[0-9a-f]{64}", changes.get("expected_sha256", "")) is not None
            if valid and "listed" in changes:
                valid = (type(changes.get("listed")) is bool and type(changes.get("expected_revision")) is int
                         and changes["expected_revision"] >= 0)
            if valid and set(changes) & {"description", "long_description", "tags"}:
                valid = (type(changes.get("expected_metadata_revision")) is int
                         and changes["expected_metadata_revision"] >= 0)
            for field, maximum in (("description", 300), ("long_description", 65536)):
                if valid and field in changes and changes[field] is not None:
                    value = changes[field]
                    valid = isinstance(value, str) and (len(value.encode("utf-8")) if field == "long_description" else len(value)) <= maximum
            if valid and "tags" in changes and changes["tags"] is not None:
                values = changes["tags"]
                valid = (isinstance(values, list) and 1 <= len(values) <= 5 and
                         all(isinstance(value, str) and re.fullmatch("[a-z][a-z0-9_]{0,31}", value) for value in values)
                         and len(values) == len(set(values)))
            if not valid:
                raise ValueError(tr('作者管理请求无效'))
        data = None if changes is None else json.dumps(changes, ensure_ascii=False, separators=(",", ":")).encode()
        if data is not None and len(data) > 320 * 1024:
            raise ValueError(tr('作者管理请求无效'))
        headers = {"Accept": "application/json", "X-CE2-Author": author, **credential_headers}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self.base + self.game_route("/ce2/v1/shop/author/mods/" + ident),
                          data=data, headers=headers, method="GET" if changes is None else "PATCH")
        try:
            with self.opener.open(request, timeout=12) as response:
                raw = response.read(1024 * 1024 + 1)
        except HTTPError as error:
            raise ServerOperationError(tr('商店作者接口返回 HTTP {value0}', value0=error.code), error.code) from None
        if len(raw) > 1024 * 1024:
            raise ValueError(tr('服务数据超过大小限制'))
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError(tr('作者管理响应无效'))
        package = result.get("package")
        if isinstance(package, dict) and package.get("game_id", "ce2") != self.game_id:
            raise ValueError(tr("服务返回了另一款游戏的 Mod"))
        return result

    def upload_mod(self, source, token, sha, *, tags=None, auth=None, maintenance=None):
        if not self.base:
            raise RuntimeError(tr('商店服务地址尚未配置'))
        fields = self._publisher_headers(token, auth)
        if maintenance is not None:
            if (auth is None or not isinstance(maintenance, dict)
                    or set(maintenance) != {"X-CE2-Expected-SHA256", "X-CE2-Expected-Metadata-Revision", "X-CE2-Grant-Revision"}
                    or not re.fullmatch(r"[a-f0-9]{64}", maintenance.get("X-CE2-Expected-SHA256", ""))
                    or any(not isinstance(maintenance[key], str) or not re.fullmatch(r"[0-9]+", maintenance[key])
                           for key in ("X-CE2-Expected-Metadata-Revision", "X-CE2-Grant-Revision"))):
                raise ValueError(tr('作者管理请求无效'))
            fields.update(maintenance)
        if tags is not None:
            if (not isinstance(tags, (list, tuple)) or not 1 <= len(tags) <= 5 or
                    not all(isinstance(tag, str) and re.fullmatch("[a-z][a-z0-9_]{0,31}", tag) for tag in tags)
                    or len(set(tags)) != len(tags)):
                raise ValueError(tr('作者管理请求无效'))
            fields["X-CE2-Tags"] = ",".join(tags)
        with source.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise ValueError(tr('ZIP 内容已经变化，请重新选择'))
            stream.seek(0)
            route = "/ce2/v1/shop/upload" if maintenance is not None else self.game_route("/ce2/v1/shop/upload")
            request = Request(self.base + route, data=stream, method="POST", headers={
                "Content-Type": "application/zip", "Content-Length": str(os.fstat(stream.fileno()).st_size),
                **fields,
            })
            try:
                with self.opener.open(request, timeout=45) as response:
                    return json.loads(response.read(16 * 1024))
            except HTTPError as error:
                if maintenance is not None:
                    try:
                        with error:
                            body = error.read(8193)
                    except OSError:
                        body = b""
                    code = maintenance_error_code(error.code, body)
                    raise ServerOperationError(tr('上传失败，服务返回 HTTP {value0}', value0=error.code),
                                               error.code, code=code) from None
                if error.code in {400, 401, 403, 409, 429, 507}:
                    message = error.read(1024).decode("utf-8", "replace")
                    translated = tr(message)
                    if (get_language() == "en" and translated == message and
                            any("\u4e00" <= c <= "\u9fff" for c in message)):
                        translated = tr("上传失败，服务返回 HTTP {value0}", value0=error.code)
                    raise ServerOperationError(translated or tr('上传失败，服务返回 HTTP {value0}', value0=error.code),
                                               error.code) from None
                raise ServerOperationError(tr('上传失败，服务返回 HTTP {value0}', value0=error.code), error.code) from None


def service_base():
    override = os.environ.get("CE2_SERVICE_URL")
    path = RESOURCE / "service.json"
    return override if override is not None else read_json(path).get("base", "") if path.is_file() else ""


def valid_game_directory(path):
    return GAME.valid_install(path)


def game_identity(path):
    """Return the Runtime SHA and the game's declared native build number."""
    runtime_hash = digest(path / ASSEMBLY)
    if GAME_BUILD_FILE is None:
        return runtime_hash, ""
    try:
        with (path / GAME_BUILD_FILE).open(encoding="utf-8-sig") as stream:
            line = stream.readline(65)
    except (OSError, UnicodeError):
        line = ""
    build = line.strip()
    if len(line) < 65 and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,2}", build):
        return runtime_hash, build
    return runtime_hash, GAME_BUILD if runtime_hash == GAME_HASH else ""


class SteamLocationError(RuntimeError):
    pass


def steam_game(override="", *, game_override=""):
    import winreg

    paths = [Path(override)] if override else []
    for hive, key, field in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                             (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        try:
            with winreg.OpenKey(hive, key) as handle:
                paths.append(Path(winreg.QueryValueEx(handle, field)[0]))
        except OSError:
            continue
    found_steam = False
    for root in dict.fromkeys(paths):
        steam = root / "steam.exe"
        if not steam.is_file():
            continue
        found_steam = True
        preferred = Path(game_override).expanduser() if game_override else None
        if preferred is not None and valid_game_directory(preferred):
            return steam, preferred.absolute()
        libraries = [root]
        vdf = root / "steamapps/libraryfolders.vdf"
        if vdf.is_file():
            libraries += [Path(x.replace("\\\\", "\\")) for x in re.findall(
                r'"path"\s*"([^"]+)"', vdf.read_text("utf-8-sig"))]
        for library in libraries:
            manifest = library / f"steamapps/appmanifest_{APP_ID}.acf"
            if not manifest.is_file():
                continue
            match = re.search(r'"installdir"\s*"([^"\\/]+)"', manifest.read_text("utf-8-sig"))
            if match:
                game = library / "steamapps/common" / match.group(1)
                if valid_game_directory(game):
                    return steam, game
    if not found_steam:
        raise SteamLocationError(tr('未找到可用的 Steam 安装目录，请先安装或启动 Steam。'))
    raise RuntimeError(tr("未找到 Steam 中已安装的当前游戏"))


def game_pids(*, all_games=False):
    import ctypes
    from ctypes import wintypes

    # A process-only snapshot includes names without opening every process handle.
    class ProcessEntry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent_pid", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                    ("exe", wintypes.WCHAR * 260)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes, snapshot.restype = (wintypes.DWORD, wintypes.DWORD), wintypes.HANDLE
    first, next_entry = kernel.Process32FirstW, kernel.Process32NextW
    for step in (first, next_entry):
        step.argtypes, step.restype = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry)), wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes, close.restype = (wintypes.HANDLE,), wintypes.BOOL

    executables = {definition.executable.casefold() for definition in GAMES.values()} if all_games else {GAME_EXE.casefold()}
    try:
        handle = snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = ProcessEntry()
            entry.size = ctypes.sizeof(entry)
            pids = set()
            found = first(handle, ctypes.byref(entry))
            while found:
                if entry.exe.casefold() in executables:
                    pids.add(entry.pid)
                found = next_entry(handle, ctypes.byref(entry))
            error = ctypes.get_last_error()
            if error != 18:  # ERROR_NO_MORE_FILES
                raise ctypes.WinError(error)
            return pids
        finally:
            close(handle)
    except OSError as error:
        raise RuntimeError(tr("暂时无法确认游戏进程，请稍后重试。")) from error


def bootstrap(game, root, *, restore=False):
    """Replace only managed Doorstop files. Restore reports whether files were rolled back."""
    if game_pids():
        raise RuntimeError(tr('请先退出游戏'))
    directory = root / "bootstrap" / hashlib.sha256(str(game.resolve()).encode()).hexdigest()[:16]
    manifest = directory / "ownership.json"
    if restore and not manifest.exists():
        return False
    override = "CE2_DOORSTOP_LIBRARY" if ACTIVE_GAME == "ce2" else "RIVALS_DOORSTOP_LIBRARY"
    doorstop = Path(os.environ[override]) if os.environ.get(override) else RESOURCE / GAME.loader_resource / "winhttp.dll"
    if ACTIVE_GAME == "rivals" and pe_machine(doorstop) != GAME.native_machine:
        raise ValueError(tr("引导器与游戏架构不匹配"))
    sources = {
        "winhttp.dll": doorstop.read_bytes(),
        "doorstop_config.ini": b"[General]\nenabled=false\ntarget_assembly=\nignore_disable_switch=false\n"
    }
    expected = {name: hashlib.sha256(data).hexdigest() for name, data in sources.items()}
    previous = read_json(manifest) if manifest.is_file() else {}
    current = {}
    for name in sources:
        path = game / name
        if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_file()):
            raise RuntimeError(tr('游戏引导路径有冲突'))
        current[name] = digest(path) if path.is_file() else None
    if previous:
        if current != previous["installed"]:
            raise RuntimeError(tr('游戏引导文件与管理器记录不一致，请先核对现有引导'))
    elif any(current.values()):
        raise RuntimeError(tr('游戏目录已有引导文件，管理器没有对应记录，请先核对现有引导'))
    if restore:
        originals = {name: (game / name).read_bytes() for name in sources}
        removed = []
        try:
            for name in sources:
                (game / name).unlink()
                removed.append(name)
            manifest.unlink()
        except Exception:
            for name in removed:
                atomic(game / name, originals[name])
            raise
        return True
    if current == expected:
        return
    if game_pids():
        raise RuntimeError(tr('游戏刚启动，请退出后再部署引导'))
    originals = {name: (game / name).read_bytes() if current[name] else None for name in sources}
    written = []
    try:
        for name, data in sources.items():
            atomic(game / name, data)
            written.append(name)
        put_json(manifest, {"installed": expected})
    except Exception:
        for name in reversed(written):
            path = game / name
            if originals[name] is None:
                path.unlink(missing_ok=True)
            else:
                atomic(path, originals[name])
        raise


def stage(store: Store, chosen, session: Path, *, game_hash=None):
    definition = GAMES[store.game_id]
    loader = RESOURCE / definition.loader_resource
    shutil.copytree(loader / "core", session / "BepInEx/core")
    plugins = session / "BepInEx/plugins"
    plugins.mkdir()
    if store.game_id == "ce2":
        shutil.copy2(loader / "CE2.Observer.dll", plugins / "CE2.Observer.dll")
    mods, locked_mods, rules = [], [], []
    for index, (meta, path) in enumerate(chosen):
        with bounded_zip(path, meta["sha256"]) as archive:
            contents = members(archive)
            if meta.get("source_format") == "rivals_mod_json":
                file_mapping = [(item["sourceRelativePath"], item["targetRelativePath"].removeprefix("BepInEx/"))
                                for item in meta["file_mapping"]]
            else:
                file_mapping = [(name, name) for name in contents]
            for source_name, name in file_mapping:
                if name.startswith("plugins/"):
                    relative = f'plugins/{index:03d}-{meta["id"]}/{name[8:]}'
                elif name.startswith("config/"):
                    relative = name
                else:
                    continue
                destination = session / "BepInEx" / relative
                if destination.exists():
                    raise ValueError(tr('配置档文件冲突：{value0}', value0=relative))
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(contents[source_name]))
                if name in meta["rules"]:
                    rules.append({"id": meta["id"], "path": relative, "sha256": digest(destination)})
        declared_entry = meta.get("entry")
        if declared_entry is None:
            # Legacy archives can contain several plugin DLLs. The complete
            # mapped archive was staged, but none is an authoritative entry.
            mods.append({"id": meta["id"], "version": meta["version"], "entry_unverified": True})
            locked_mods.append({"id": meta["id"], "version": meta["version"], "package_sha256": meta["sha256"],
                                "entry_unverified": True})
            continue
        entry = plugins / f'{index:03d}-{meta["id"]}' / declared_entry[8:]
        mod = {"id": meta["id"], "version": meta["version"], "sha256": digest(entry)}
        scope = scoped_metadata(meta).get("load_scope")
        if scope is not None:
            mod["load_scope"] = scope
        mods.append(mod)
        label = meta.get("label")
        locked = {**mod, "package_sha256": meta["sha256"]}
        if isinstance(label, str) and label.strip():
            locked["label"] = label
        if meta.get("dependency_rules"):
            locked["dependency_rules"] = meta["dependency_rules"]
        locked_mods.append(locked)
    put_json(session / "profile.lock.json", {"schema": 1, "game": game_hash, "mods": locked_mods, "rules": rules,
             **({"game_id": store.game_id} if store.game_id != "ce2" else {})})
    return mods


def launch_game(steam, game, session, *, managed, endpoint=None, map_public_trust=False):
    if game_pids():
        raise RuntimeError(tr('游戏已在运行'))
    if endpoint and ACTIVE_GAME != "ce2":
        raise ValueError(tr("Rivals 仅使用原生联机"))
    if map_public_trust and (not managed or ACTIVE_GAME != "ce2"):
        raise ValueError("Public map trust requires a managed CE2 launch")
    args = [str(steam), "-applaunch", APP_ID]
    loader_directory = session
    if managed:
        try:
            loader_directory = loader_session_path(session)
        except PathCompatibilityError as error:
            raise RuntimeError(tr('Mod 运行目录兼容处理失败：{value0}\n{value1}',
                                  value0=session, value1=error)) from error
        args += ["--doorstop-enabled", "true", "--doorstop-target-assembly",
                 str(loader_directory / "BepInEx/core/BepInEx.Preloader.dll")]
        if ACTIVE_GAME == "ce2":
            args += ["--ce2-run", str(loader_directory), "--ce2-launch-mode", "managed"]
        if map_public_trust:
            from map_public_trust import TRUST_ARGUMENT, argument_path
            try:
                trust_path = argument_path(session, loader_directory)
            except (OSError, ValueError):
                try:
                    cleanup_alias(loader_directory, session)
                except OSError:
                    pass
                raise
            args += [TRUST_ARGUMENT, str(trust_path)]
        if endpoint:
            put_json(session / "agent.json", endpoint)
            args += ["--ce2-session", str(loader_directory / "agent.json")]
    try:
        process = subprocess.Popen(args, cwd=game, creationflags=0x08000000)
    except Exception:
        try:
            cleanup_alias(loader_directory, session)
        except OSError:
            pass
        raise
    process.ce2_loader_session = loader_directory
    return process
