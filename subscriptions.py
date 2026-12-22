"""Local subscription intent and dependency planning. Developer: ZiQi_Star.

No network, Tk, game or library mutations live in this module.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from dependency_rules import version_satisfies
from i18n import get_language, tr
from library_ops import _atomic_json
from package_format import LOADER_DEP, ONLINE, version


class SubscriptionState:
    def __init__(self, root):
        self.path = Path(root) / "subscriptions.json"
        self.data = {"schema": 1, "auto_update": True, "mods": {}}
        if self.path.exists():
            data = json.loads(self.path.read_text("utf-8"))
            if (not isinstance(data, dict) or data.get("schema") != 1 or
                    type(data.get("auto_update")) is not bool or not isinstance(data.get("mods"), dict)):
                raise ValueError("Invalid subscriptions.json")
            for ident, row in data["mods"].items():
                if (not isinstance(ident, str) or not isinstance(row, dict) or
                        type(row.get("direct")) is not bool or type(row.get("auto_update")) is not bool or
                        not isinstance(row.get("required_by"), list) or
                        not all(isinstance(value, str) for value in row["required_by"])):
                    raise ValueError("Invalid subscription entry")
            self.data = data
        self.revision = 0

    @property
    def mods(self):
        return self.data["mods"]

    def commit(self, data):
        _atomic_json(self.path, data)
        self.data = data
        self.revision += 1

    def enabled(self, ident):
        return self.data["auto_update"] and self.mods.get(ident, {}).get("auto_update", True)

    def set_auto(self, enabled, ident=None):
        if type(enabled) is not bool:
            raise TypeError("enabled must be bool")
        data = deepcopy(self.data)
        if ident is None:
            data["auto_update"] = enabled
        else:
            data["mods"][ident]["auto_update"] = enabled
        self.commit(data)

    def accept(self, plan, profile=None):
        data = deepcopy(self.data)
        roots = set(plan["roots"]) - set(plan.get("preserve_sources", ()))
        refresh = plan.get("refresh_only", False)
        for row in data["mods"].values():
            row["required_by"] = sorted(set(row["required_by"]) - roots)
        for ident, meta in plan["packages"].items():
            row = data["mods"].setdefault(ident, {"direct": False, "auto_update": True, "required_by": []})
            if ident in plan["roots"] and not refresh:
                row["direct"] = True
                if profile is not None:
                    row["target_profiles"] = sorted(set(row.get("target_profiles", [])) | {profile})
            row["required_by"] = sorted(set(row["required_by"]) | set(plan["required_by"].get(ident, [])))
            row["metadata"] = deepcopy(meta)
            row.update(version=meta["version"], sha256=meta.get("sha256"))
            if row["required_by"]:
                row.pop("_awaiting_topology", None)
                row.pop("subscribed", None)
        data["mods"] = {key: row for key, row in data["mods"].items()
                        if row["direct"] or row["required_by"] or row.get("_awaiting_topology")}
        self.commit(data)

    def cancel(self, ident):
        data = deepcopy(self.data)
        if ident in data["mods"]:
            data["mods"][ident]["direct"] = False
            data["mods"][ident].pop("target_profiles", None)
            data["mods"][ident].pop("target_profile_ids", None)
            data["mods"][ident]["subscribed"] = False
            data["mods"][ident].pop("_awaiting_topology", None)
        for row in data["mods"].values():
            row["required_by"] = [root for root in row["required_by"] if root != ident]
        data["mods"] = {key: row for key, row in data["mods"].items()
                        if row["direct"] or row["required_by"] or row.get("_awaiting_topology")}
        self.commit(data)

    def preserve_failed_sources(self, plan, failed_ids):
        """Retain active dependency sources when their candidate failed to arrive."""
        roots = set(plan["roots"])
        affected = roots & set(failed_ids)
        for ident in failed_ids:
            affected.update(roots & set(plan["required_by"].get(ident, [])))
        if not affected:
            return affected
        data = deepcopy(self.data)
        for ident, prior in plan.get("prior_subscriptions", {}).items():
            sources = affected & set(prior["required_by"])
            if not sources:
                continue
            row = data["mods"].setdefault(ident, deepcopy(prior))
            row["required_by"] = sorted(set(row["required_by"]) | sources)
        if data != self.data:
            self.commit(data)
        return affected


def reference(meta):
    if not meta.get("author") or not (meta.get("package_name") or meta.get("name")):
        return None
    return f'{meta["author"]}-{meta.get("package_name") or meta["name"]}-{meta["version"]}'


def plan_subscription(roots, lookup, *, preferred=None, lookup_rule=None, typed_preferred=None,
                      multiplayer=False, game_id="ce2"):
    """lookup(reference) returns the chosen available metadata, or None.

    lookup_rule(rule) can provide available packages by stable Mod ID and range.
    Preferred packages represent explicit selections; never replace them with an
    older exact dependency. Warnings never prevent other packages being planned.
    required_by contains direct roots, so releasing one root preserves all others.
    """
    roots = list(roots)
    chosen = {meta["id"]: deepcopy(meta) for meta in roots}
    root_ids = set(chosen)
    preferred = preferred or {}
    typed_preferred = preferred if typed_preferred is None else typed_preferred
    english = get_language() == "en"
    warnings, edges, unresolved = [], {}, {}
    typed_dependencies = set()
    queue = list(chosen)
    while queue:
        ident = queue.pop(0)
        meta = chosen[ident]
        edges[ident] = []
        if meta.get("dependencies") is None:
            warnings.append(f'{ident}: dependency metadata unknown')
        for ref in meta.get("dependencies") or []:
            if game_id == "ce2" and ref == LOADER_DEP:
                continue
            candidate = lookup(ref)
            if candidate is None:
                warnings.append(f'{ident}: missing dependency {ref}')
                unresolved.setdefault(ident, []).append(ref)
                continue
            dep = candidate["id"]
            candidate = preferred.get(dep, candidate)
            if dep not in chosen:
                chosen[dep] = deepcopy(candidate)
                queue.append(dep)
            elif version(candidate["version"]) > version(chosen[dep]["version"]) and dep not in root_ids and dep not in typed_dependencies:
                chosen[dep] = deepcopy(candidate)
                if dep not in queue:
                    queue.append(dep)
            edges[ident].append((dep, ref, None))
        for rule in meta.get("dependency_rules") or []:
            if not rule["required"] or (rule["when"] == "multiplayer" and not multiplayer):
                continue
            dep, wanted = rule["id"], rule["version_range"]
            ref = f"{dep} ({wanted})"
            candidate = chosen.get(dep) or typed_preferred.get(dep)
            # Installing an explicitly subscribed Online Mod is fine; following
            # a dependency declaration must never add it as a new dependency.
            if candidate is None and lookup_rule is not None and (game_id != "ce2" or dep.casefold() != ONLINE):
                candidate = lookup_rule(rule)
            if candidate is None or candidate.get("id") != dep:
                warnings.append(f"{ident}: missing dependency {ref}" if english else f"{ident}：缺少前置 {ref}")
                unresolved.setdefault(ident, []).append(ref)
                continue
            typed_dependencies.add(dep)
            if dep not in chosen:
                chosen[dep] = deepcopy(candidate)
                queue.append(dep)
            edges[ident].append((dep, ref, wanted))
    required_by = {ident: set() for ident in chosen}
    for root in roots:
        seen = set()
        def visit(ident, chain):
            if ident in chain:
                warnings.append("dependency cycle: " + " → ".join([*chain, ident]))
                return
            if ident in seen:
                return
            seen.add(ident)
            for rule in chosen[ident].get("dependency_rules") or []:
                if rule["required"] or (rule["when"] == "multiplayer" and not multiplayer):
                    continue
                dep, wanted = rule["id"], rule["version_range"]
                candidate = chosen.get(dep) or typed_preferred.get(dep)
                if candidate and not version_satisfies(candidate["version"], wanted):
                    warnings.append(f'{ident}: optional {dep} expects {wanted}; selected {reference(candidate)}' if english else
                                    f'{ident}：可选前置 {dep} 要求 {wanted}；当前选用 {reference(candidate)}')
            for dep, ref, wanted in edges.get(ident, []):
                if dep != root["id"]:
                    required_by[dep].add(root["id"])
                actual = reference(chosen[dep])
                if wanted is None and actual != ref:
                    warnings.append(f'{ident}: requires {ref}; selected {actual}')
                elif wanted is not None and not version_satisfies(chosen[dep]["version"], wanted):
                    warnings.append(f'{ident}: requires {ref}; selected {actual}' if english else
                                    f'{ident}：要求 {ref}；当前选用 {actual}')
                visit(dep, [*chain, ident])
        visit(root["id"], [])
    return {"roots": [m["id"] for m in roots], "packages": chosen,
            "required_by": {key: sorted(value) for key, value in required_by.items()},
            "warnings": list(dict.fromkeys(warnings)), "unresolved": unresolved,
            "typed_dependencies": sorted(typed_dependencies)}


def profile_snapshot(state):
    return deepcopy({key: state.get(key) for key in
                     ("profiles", "members", "dependency_exclusions", "removed_mods", "profile_order")})


def apply_plan(store, plan, expected, *, initial_profile=None, allowed_ids=None, targets=None, protected=()):
    """One CAS-like main-thread reference commit; never prunes ZIPs or enables items."""
    if profile_snapshot(store.state) != expected:
        return False
    pending = deepcopy(store.state)
    protected = set(protected)
    dependency_only = (set(plan.get("typed_dependencies", ())) - set(plan["roots"])
                       - set(plan.get("checked_subscriptions", ())))
    for name, enabled in pending["profiles"].items():
        if initial_profile is not None and name != initial_profile:
            continue
        members = pending.setdefault("members", {}).setdefault(name, dict(enabled))
        excluded = set(pending.get("dependency_exclusions", {}).get(name, []))
        if name == initial_profile:
            # Explicitly subscribing this root is an explicit re-add. Never
            # clear exclusions for dependencies merely discovered in its tree.
            excluded.difference_update(plan["roots"])
            pending.setdefault("dependency_exclusions", {})[name] = sorted(excluded)
        relevant_roots = set(plan["roots"]) & set(members)
        requested_roots = {ident for ident in plan["roots"] if name in (targets or {}).get(ident, []) and ident not in excluded}
        relevant_roots.update(requested_roots)
        if name == initial_profile:
            relevant_roots.update(plan["roots"])
        for ident, meta in plan["packages"].items():
            if meta.get("game_id", "ce2") != getattr(store, "game_id", "ce2"):
                raise ValueError(tr("服务返回了另一款游戏的 Mod"))
            if (name, ident) in protected and name != initial_profile:
                continue
            if allowed_ids is not None and ident not in allowed_ids:
                continue
            number = meta["version"]
            if ident in excluded:
                continue
            related = set(plan["required_by"].get(ident, [])) & relevant_roots
            if ident not in members and not related and ident not in requested_roots and not (name == initial_profile and ident in plan["roots"]):
                continue
            current = members.get(ident)
            if current is not None and current != number and (ident, current) not in store.packages and name != initial_profile:
                # Missing pinned versions remain exact until restored or the
                # player explicitly chooses another version.
                continue
            if current is not None and ident in dependency_only:
                # A prerequisite discovery does not override any profile's
                # explicit selection, even when that version is outside range.
                continue
            if current is not None and version(current) > version(number):
                continue
            key = ident, number
            installed = store.packages.get(key)
            if not installed or installed[0]["sha256"] != meta["sha256"]:
                raise ValueError("Candidate missing or changed: " + ident)
            members[ident] = number
            if ident in enabled:
                enabled[ident] = number
    if pending != store.state:
        store._commit_state(pending)
    return True
