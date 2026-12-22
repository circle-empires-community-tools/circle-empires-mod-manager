"""Version-specific load scope; never infer it from a Mod's name or tags."""
from functools import lru_cache
import json
from pathlib import Path
import re
import sys

from package_format import safe_id, version

SCOPES = frozenset(("local", "synchronized"))
RESOURCE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "resources"


def read_overrides(path):
    """An invalid approved table has no effect, including partial valid records."""
    try:
        path = Path(path)
        if path.stat().st_size > 64 * 1024:
            return {}
        document = json.loads(path.read_text("utf-8-sig"))
        if (not isinstance(document, dict) or type(document.get("schema")) is not int or
                document["schema"] != 1 or not isinstance(document.get("items"), list)):
            return {}
        result = {}
        for item in document["items"]:
            if not isinstance(item, dict) or set(item) != {"id", "version", "sha256", "load_scope"}:
                return {}
            ident, number, sha, scope = (item[field] for field in ("id", "version", "sha256", "load_scope"))
            if (not isinstance(ident, str) or not safe_id(ident) or
                    not isinstance(sha, str) or re.fullmatch("[0-9a-f]{64}", sha) is None or
                    not isinstance(scope, str) or scope not in SCOPES):
                return {}
            version(number)
            key = ident, number, sha
            if key in result:
                return {}
            result[key] = scope
        return result
    except (OSError, ValueError, TypeError, KeyError):
        return {}


@lru_cache(maxsize=1)
def approved_overrides():
    return read_overrides(RESOURCE / "load_scope_overrides.json")


def scoped_metadata(meta, *, overrides=None):
    """Return a copy; an approved exact ZIP identity takes precedence over a declaration."""
    known = (approved_overrides() if meta.get("game_id", "ce2") == "ce2" else {}) if overrides is None else overrides
    scope = known.get((meta.get("id"), meta.get("version"), meta.get("sha256")))
    if scope is None:
        declared = meta.get("load_scope")
        scope = declared if isinstance(declared, str) and declared in SCOPES else None
    result = dict(meta)
    result.pop("load_scope", None)
    if scope is not None:
        result["load_scope"] = scope
    return result
