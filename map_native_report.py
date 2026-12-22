"""Strict projection of the fixed service's private native upload diagnostics."""
import json
import re

from dependency_rules import validate_range


NATIVE_ERROR = "invalid_map_native"
MAX_COUNT = 2**31 - 1
SHA = re.compile(r"[a-f0-9]{64}\Z")
STABLE_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}\Z")
INDEX = r"\[(?:0|[1-9][0-9]{0,9})\]"
AREA = r"geometry\.area_id"
CIRCLE = r"geometry\.circle_size_id"
MODE = rf"scenario\.mode_ids{INDEX}"
BIOME = rf"geometry\.holders{INDEX}\.biome_id"
TERRAIN = rf"geometry\.terrain_palette{INDEX}\.terrain_id"
OBJECT_TYPE = rf"objects{INDEX}\.type_id"
RESOURCE = rf"scenario\.starting_resources\.base_amounts{INDEX}\.resource_id"
FIELD_PATTERNS = {
    "unknown_native_id": (AREA, CIRCLE, MODE, BIOME, TERRAIN, OBJECT_TYPE, RESOURCE),
    "native_id_key_mismatch": (BIOME, TERRAIN, OBJECT_TYPE),
    "native_circle_size_mismatch": (CIRCLE,),
    "monster_hunt_biome_conflicts_with_full_conquest": (BIOME,),
    "native_kind_mismatch": (rf"objects{INDEX}\.kind",),
    "native_forced_faction_mismatch": (rf"objects{INDEX}\.owner",),
    "native_resource_sentinel": (RESOURCE,),
}
COUNTERS = frozenset({"extension_prototypes", "extension_enum_ids", "object_classifications", "preset_keys",
                      "other_native_modes", "parameters"})
STATUSES = frozenset({"published_version_capability_unverified", "no_matching_published_version",
                      "not_available_in_catalog"})
REQUIREMENT_FIELDS = frozenset({"mod_id", "version_range", "capability", "capability_version"})


def _stable(value, limit):
    return (isinstance(value, str) and len(value) <= limit and bool(STABLE_ID.fullmatch(value))
            and not value.endswith(".") and ".." not in value)


def project_native_error(value, *, random_template=False):
    reason, field = value.get("reason"), value.get("field")
    if not isinstance(field, str):
        raise ValueError("Invalid native map error")
    if random_template and not field.startswith("base."):
        raise ValueError("Invalid embedded fixed map field")
    document_field = field[len("base."):] if random_template else field
    if (set(value) != {"error", "field", "reason"} or value.get("error") != NATIVE_ERROR
            or not isinstance(reason, str) or reason not in FIELD_PATTERNS
            or len(field) > 128
            or not any(re.fullmatch(pattern, document_field) for pattern in FIELD_PATTERNS[reason])):
        raise ValueError("Invalid native map error")
    index = re.search(r"\[([0-9]+)\]", field)
    if index and int(index.group(1)) > MAX_COUNT:
        raise ValueError("Invalid native map field index")
    return {"error": NATIVE_ERROR, "field": field, "reason": reason}


def project_native_check(value, record_requirements, *, random_template=False):
    if not isinstance(value, dict) or value.get("runtime_validation_required") is not True:
        raise ValueError("Invalid native map report")
    scope = value.get("scope")
    keys = {"scope", "runtime_validation_required", "requirements"}
    projected = {"scope": scope, "runtime_validation_required": True}
    if random_template:
        keys.add("checked_document")
        if value.get("checked_document") != "embedded_fixed_base":
            raise ValueError("Invalid random template native validation scope")
        projected["checked_document"] = "embedded_fixed_base"
    if scope == "matching_static_catalog":
        keys.update(("catalog_sha256", "unverified"))
        digest, counters = value.get("catalog_sha256"), value.get("unverified")
        if (not isinstance(digest, str) or not SHA.fullmatch(digest) or not isinstance(counters, dict)
                or counters.keys() - COUNTERS or any(type(count) is not int or not 1 <= count <= MAX_COUNT
                                                    for count in counters.values())):
            raise ValueError("Invalid native static catalog report")
        projected.update(catalog_sha256=digest, unverified=dict(counters))
    elif scope != "unknown_runtime_catalog":
        raise ValueError("Invalid native map report scope")
    if set(value) != keys:
        raise ValueError("Invalid native map report fields")
    requirements = value["requirements"]
    if not isinstance(requirements, list) or len(requirements) > 128:
        raise ValueError("Invalid native map requirements")
    projected_requirements, originals = [], []
    previous = None
    for requirement in requirements:
        if not isinstance(requirement, dict) or set(requirement) != REQUIREMENT_FIELDS | {"status"}:
            raise ValueError("Invalid native map requirement fields")
        mod, capability = requirement["mod_id"], requirement["capability"]
        number, status = requirement["capability_version"], requirement["status"]
        if (not _stable(mod, 100) or not _stable(capability, 64) or type(number) is not int
                or not 1 <= number <= 65535 or not isinstance(status, str) or status not in STATUSES):
            raise ValueError("Invalid native map requirement")
        validate_range(requirement["version_range"])
        key = (mod, capability)
        if previous is not None and key <= previous:
            raise ValueError("Duplicate or unsorted native map requirement")
        previous = key
        original = {field: requirement[field] for field in REQUIREMENT_FIELDS}
        originals.append(original)
        projected_requirements.append({**original, "status": status})
    canonical = json.dumps(originals, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(canonical.encode("utf-8")) > 16 * 1024 or originals != record_requirements:
        raise ValueError("Native map requirements differ from the published record")
    projected["requirements"] = projected_requirements
    return projected
