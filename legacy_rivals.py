"""Client-side intake of the observed CircleHub Rivals mod.json layout."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import zipfile

from package_format import ALLOWED_SUFFIXES, MAX_PACKAGE, members, safe_id, unique_json, version
from zip_budget import preflight_zip

HEX = re.compile(r"[a-fA-F0-9]{64}\Z")
LOADER = re.compile(r"BepInEx-x86-\d{1,4}\.\d{1,4}\.\d{1,4}\.\d{1,4}\Z")


def import_legacy_rivals(path: Path) -> dict:
    """Validate the original ZIP without rewriting it or inventing missing metadata."""
    with path.open("rb") as stream:
        initial = os.fstat(stream.fileno())
        preflight_zip(stream, max_package=MAX_PACKAGE, max_uncompressed=MAX_PACKAGE)
        with zipfile.ZipFile(stream) as archive:
            files = members(archive)
            if "mod.json" not in files or files["mod.json"].file_size > 65536:
                raise ValueError("Legacy Rivals archive has no bounded mod.json")
            if "ce2mod.json" in files or "manifest.json" in files:
                raise ValueError("Mixed canonical and legacy package identities")
            doc = unique_json(archive.read("mod.json"))
            if (not isinstance(doc, dict) or type(doc.get("schemaVersion")) is not int
                    or doc["schemaVersion"] != 1 or doc.get("gameId") != "circle-empires-rivals"
                    or doc.get("kind") != "plugin"):
                raise ValueError("Unsupported legacy Rivals manifest")
            ident, label, number = doc.get("id"), doc.get("name"), doc.get("version")
            if not isinstance(ident, str) or not safe_id(ident) or not isinstance(label, str) or not label.strip():
                raise ValueError("Invalid legacy Rivals identity")
            version(number)
            fingerprints = doc.get("targetCoreFingerprints")
            loader = doc.get("loaderRequirement")
            if (not isinstance(fingerprints, list) or not fingerprints
                    or not all(isinstance(item, str) and HEX.fullmatch(item) for item in fingerprints)
                    or len(set(item.lower() for item in fingerprints)) != len(fingerprints)
                    or not isinstance(loader, str) or not LOADER.fullmatch(loader)):
                raise ValueError("Invalid legacy Rivals target or loader")
            dependencies, conflicts = doc.get("dependencies"), doc.get("conflicts")
            if not isinstance(dependencies, list) or not isinstance(conflicts, list):
                raise ValueError("Invalid legacy dependencies or conflicts")
            mapping = doc.get("files")
            if not isinstance(mapping, list) or not mapping:
                raise ValueError("Legacy archive has no file mapping")
            mapped, targets, entries = set(), set(), []
            for item in mapping:
                if not isinstance(item, dict):
                    raise ValueError("Invalid legacy file mapping")
                source, target, size, checksum = (item.get(key) for key in (
                    "sourceRelativePath", "targetRelativePath", "size", "sha256"))
                if (not isinstance(source, str) or not isinstance(target, str) or source != "files/" + target
                        or source not in files or source in mapped or target.casefold() in targets
                        or not target.startswith(("BepInEx/plugins/", "BepInEx/config/"))
                        or PurePosixPath(target).suffix.lower() not in ALLOWED_SUFFIXES
                        or type(size) is not int or files[source].file_size != size
                        or not isinstance(checksum, str) or not HEX.fullmatch(checksum)):
                    raise ValueError("Unsafe or invalid legacy file mapping")
                with archive.open(files[source]) as payload:
                    if hashlib.file_digest(payload, "sha256").hexdigest() != checksum.lower():
                        raise ValueError("Legacy mapped file hash mismatch")
                mapped.add(source)
                targets.add(target.casefold())
                if target.startswith("BepInEx/plugins/") and target.lower().endswith(".dll"):
                    entries.append((source, target.removeprefix("BepInEx/")))
            if set(files) != mapped | {"mod.json"} or not entries:
                raise ValueError("Unlisted files or no plugin entry in legacy archive")
        stream.seek(0)
        package_sha = hashlib.file_digest(stream, "sha256").hexdigest()
        current = os.fstat(stream.fileno())
        if (initial.st_size, initial.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
            raise ValueError("Legacy archive changed while validating")

    # The observed manifest contains neither an author nor a native build.
    # Its targetCoreFingerprints are composite baseline fingerprints and must
    # never be substituted for the canonical individual runtime-assembly SHA.
    unresolved = ["author", "name", "game_build", "game_sha256"]
    if len(entries) != 1:
        unresolved.append("entry")
    if dependencies:
        unresolved.append("dependencies")
    if conflicts:
        unresolved.append("conflicts")
    return {
        "game_id": "rivals", "source_format": "rivals_mod_json", "sha256": package_sha,
        "id": ident, "label": label, "name": None, "author": None, "version": number, "description": "",
        "game_build": None, "game_sha256": None, "target_core_fingerprints": [item.lower() for item in fingerprints],
        "entry": entries[0][1] if len(entries) == 1 else None,
        "entry_source": entries[0][0] if len(entries) == 1 else None,
        "entry_candidates": [target for _, target in entries],
        "loader_requirement": loader, "legacy_dependencies": dependencies, "legacy_conflicts": conflicts,
        "dependencies": [] if not dependencies else None, "rules": [], "protocol": None,
        "file_mapping": mapping, "requires_confirmation": unresolved,
    }
