"""Validate game-selected map requirements and resolve exact public shop packages."""
import json
import re
from urllib.parse import urlencode

from package_format import safe_id, version


MAP_MOD = "cn.ziqi.ce2.maps"
SHA = re.compile(r"[a-f0-9]{64}\Z")


def _sha(value):
    return isinstance(value, str) and bool(SHA.fullmatch(value))


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate map requirement field")
        result[key] = value
    return result


def parse_requirements(raw):
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    fields = {"action", "proposal_sha256", "map_sha256", "mods"}
    if (not isinstance(value, dict) or set(value) != fields or value["action"] != "map_required_mods"
            or not _sha(value["proposal_sha256"]) or not _sha(value["map_sha256"])
            or not isinstance(value["mods"], list) or not 1 <= len(value["mods"]) <= 128):
        raise ValueError("Invalid map requirements")
    seen = set()
    for mod in value["mods"]:
        if not isinstance(mod, dict) or not {"id", "version"} <= set(mod) <= {"id", "version", "package_sha256"}:
            raise ValueError("Invalid map requirement")
        ident = mod["id"]
        if (not isinstance(ident, str) or not safe_id(ident) or ident in (".", "..")
                or ".." in ident or ident.casefold() in seen
                or ident.casefold() == MAP_MOD and ident != MAP_MOD):
            raise ValueError("Invalid map requirement ID")
        seen.add(ident.casefold())
        version(mod["version"])
        if ("package_sha256" in mod and not _sha(mod["package_sha256"])
                or ident == MAP_MOD and "package_sha256" not in mod):
            raise ValueError("Invalid map requirement hash")
    return value


def exact_packages(service, requirements, *, current=lambda: True):
    """No game-supplied content, URL, metadata, or version fallback reaches downloads."""
    if service.game_id != "ce2":
        raise ValueError("CE2 map requirements require the CE2 catalog")
    result = []
    for requested in requirements["mods"]:
        if not current():
            raise ValueError("Map proposal no longer belongs to the current run")
        query = urlencode({"id": requested["id"], "version": requested["version"]})
        payload = service.json("/ce2/v1/shop/packages?" + query, limit=1024 * 1024)
        rows = payload.get("packages") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ValueError("Invalid public package catalog")
        matches = [row for row in rows if isinstance(row, dict)
                   and row.get("id") == requested["id"]
                   and row.get("version") == requested["version"]
                   and row.get("game_id", "ce2") == "ce2"
                   and _sha(row.get("sha256")) and isinstance(row.get("name"), str)
                   and isinstance(row.get("author"), str)
                   and ("package_sha256" not in requested or row["sha256"] == requested["package_sha256"])]
        if len(matches) != 1:
            raise ValueError(f'{requested["id"]} {requested["version"]}: exact package unavailable')
        result.append(matches[0])
    if not current():
        raise ValueError("Map proposal no longer belongs to the current run")
    return result
