"""Shared validation for local imports and server uploads."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import zipfile

from dependency_rules import validate_rules
from zip_budget import preflight_zip

GAME_BUILD = "1.280"
GAME_HASH = "8845d4bcef475cfd1c346db27ce330a2a28ab035861bed4b7ec8eecba6317f7e"
GAME_IDS = frozenset(("ce2", "rivals"))
ONLINE = "cn.ziqi.ce2.online"
CAPACITY = "cn.ziqi.ce2.capacity"
EXPERIENCE = "cn.ziqi.ce2.experience"
OFFICIAL_MODS = frozenset((EXPERIENCE, ONLINE, CAPACITY))
LOADER_DEP = "BepInEx-BepInExPack-5.4.2305"
MOD_ID = re.compile(r"[a-zA-Z0-9_.-]{1,100}\Z")
VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\Z")
PACKAGE_NAME = re.compile(r"[a-zA-Z0-9_]{1,80}\Z")
MAX_PACKAGE = 128 * 1024 * 1024
ALLOWED_SUFFIXES = {".dll", ".json", ".cfg", ".txt", ".md", ".png", ".pdb", ".xml", ".assetbundle", ".bundle"}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def version(value: str) -> tuple[int, ...]:
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError("需要三段数字版本号")
    return tuple(map(int, value.split(".")))


DEPENDENCY = re.compile(r"[a-zA-Z0-9_.-]{1,100}-[a-zA-Z0-9_]{1,80}-" + VERSION.pattern)


WINDOWS_DEVICE = re.compile(r"(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CONIN\$|CONOUT\$)")
WINDOWS_INVALID = frozenset('<>:"\\\\|?*')
ZIP_METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}


def safe_id(value: str) -> bool:
    return (bool(MOD_ID.fullmatch(value)) and not value.endswith(".") and
            not WINDOWS_DEVICE.fullmatch(value.split(".")[0]))


def members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    entries = {}
    total = 0
    infos = archive.infolist()
    if len(infos) > 2000:
        raise ValueError("压缩包条目数超过限制")
    for info in infos:
        name = info.filename.rstrip("/")
        path = PurePosixPath(name)
        if (not name or path.is_absolute() or WINDOWS_INVALID.intersection(name) or
                any(part in {"", ".", ".."} or part != part.rstrip(". ") or
                    WINDOWS_DEVICE.fullmatch(part.split(".")[0].rstrip(" "))
                    for part in name.split("/")) or info.external_attr >> 28 == 0xA or info.flag_bits & 1 or
                info.compress_type not in ZIP_METHODS or info.orig_filename != info.filename or
                any(ord(c) < 32 for c in name)):
            raise ValueError("压缩包包含不安全路径")
        if info.is_dir():
            continue
        total += info.file_size
        if name.casefold() in entries or total > MAX_PACKAGE:
            raise ValueError("压缩包包含重名文件或超过大小限制")
        entries[name.casefold()] = info
    for name in entries:
        if any(parent.as_posix() in entries for parent in PurePosixPath(name).parents):
            raise ValueError("压缩包中文件和目录重名")
    return {entry.filename: entry for entry in entries.values()}


def game_id(value):
    if not isinstance(value, str) or value not in GAME_IDS:
        raise ValueError("未知的游戏 ID")
    return value


def unique_json(raw):
    def unique(items):
        result = {}
        for name, value in items:
            if name in result:
                raise ValueError("Mod 清单含重复 JSON 字段")
            result[name] = value
        return result

    def invalid_constant(value):
        raise ValueError("Mod 清单含无效 JSON 常量")

    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid_constant)


def package_meta(path: Path, *, expected_game_id: str | None = None) -> dict:
    if expected_game_id is not None:
        game_id(expected_game_id)
    with path.open("rb") as package:
        initial = os.fstat(package.fileno())
        preflight_zip(package, max_package=MAX_PACKAGE, max_uncompressed=MAX_PACKAGE)
        return _read_package(package, initial, expected_game_id=expected_game_id)


def _read_package(package, initial, *, expected_game_id=None) -> dict:
    with zipfile.ZipFile(package) as archive:
        files = members(archive)
        for filename in ("manifest.json", "ce2mod.json", "README.md", "icon.png"):
            if filename not in files:
                raise ValueError(f"Mod 包缺少 {filename}")
        if any(files[name].file_size > 65536 for name in ("manifest.json", "ce2mod.json")):
            raise ValueError("Mod 清单过大")
        ts = unique_json(archive.read("manifest.json"))
        ce = unique_json(archive.read("ce2mod.json"))
        if not isinstance(ts, dict) or not isinstance(ce, dict):
            raise ValueError("Mod 清单格式无效")
        if "game_id" in ts or "gameId" in ts or "gameId" in ce:
            raise ValueError("游戏 ID 只能在 ce2mod.json 的 game_id 字段声明")
        declared_game = game_id(ce.get("game_id", "ce2"))
        if expected_game_id is not None and declared_game != expected_game_id:
            raise ValueError("Mod 包声明的游戏与所选游戏不一致")
        if not all(isinstance(ce.get(field), str) and MOD_ID.fullmatch(ce[field]) for field in ("id", "author")):
            raise ValueError("Mod ID 或作者无效")
        if not safe_id(ce["id"]):
            raise ValueError("Mod ID 或作者无效")
        if not isinstance(ts.get("name"), str) or not PACKAGE_NAME.fullmatch(ts["name"]):
            raise ValueError("Thunderstore 包名无效")
        version(ts.get("version_number"))
        if type(ce.get("schema")) is not int or ce["schema"] != 1:
            raise ValueError("Mod 清单版本无效")
        game_build, game_hash = ce.get("game_build"), ce.get("game_sha256")
        if not isinstance(game_build, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,39}", game_build):
            raise ValueError("Mod 的目标游戏版本格式无效")
        if not isinstance(game_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", game_hash):
            raise ValueError("Mod 的目标游戏 SHA-256 格式无效")
        deps = ts.get("dependencies")
        if not isinstance(deps, list) or any(not isinstance(x, str) or len(x) > 180 or not DEPENDENCY.fullmatch(x) for x in deps):
            raise ValueError("依赖清单无效")
        dependencies = validate_rules(ce.get("dependency_rules", []), id_validator=safe_id)
        rules = ce.get("sync_config", [])
        if not isinstance(rules, list) or any(not isinstance(n, str) or n not in files or
                                              not n.startswith("config/") for n in rules):
            raise ValueError("同步配置必须位于包内 config/ 目录")
        if (not isinstance(ce.get("entry"), str) or ce["entry"] not in files or
                not ce["entry"].startswith("plugins/") or not ce["entry"].endswith(".dll")):
            raise ValueError("Mod 包缺少有效入口 DLL")
        if any(PurePosixPath(n).suffix.lower() not in ALLOWED_SUFFIXES for n in files):
            raise ValueError("Mod 包含不支持的文件类型")
        if any("/" in n and not n.startswith(("plugins/", "config/")) for n in files):
            raise ValueError("Mod 内容应放在 plugins/ 或 config/ 下")
        for value in (ts.get("description", ""), ce.get("title", "")):
            if not isinstance(value, str):
                raise ValueError("Mod 名称或简介无效")
            value.encode("utf-8")
        if "load_scope" in ce and (not isinstance(ce["load_scope"], str) or
                                   ce["load_scope"] not in {"local", "synchronized"}):
            raise ValueError("load_scope 必须为 local 或 synchronized")
        # Verify local entry headers and CRCs without interpreting plugin data.
        for info in files.values():
            with archive.open(info) as stream:
                while stream.read(64 * 1024):
                    pass
    package.seek(0)
    sha256 = hashlib.file_digest(package, "sha256").hexdigest()
    current = os.fstat(package.fileno())
    if (initial.st_size, initial.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
        raise ValueError("读取期间 Mod 包发生变化")
    meta = {"game_id": declared_game, "id": ce["id"], "author": ce["author"], "name": ts["name"], "version": ts["version_number"],
            "label": str(ce.get("title", ts["name"]))[:80],
            "description": str(ts.get("description") or "")[:300],
            "dependencies": deps, "rules": rules,
            "entry": ce["entry"], "protocol": ce.get("protocol"), "game_build": game_build,
            "game_sha256": game_hash.lower(), "sha256": sha256}
    if "dependency_rules" in ce:
        meta["dependency_rules"] = dependencies
    if "load_scope" in ce:
        meta["load_scope"] = ce["load_scope"]
    return meta
