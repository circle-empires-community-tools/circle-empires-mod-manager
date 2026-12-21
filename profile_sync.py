"""Pure configuration synchronisation model. Developer: ZiQi_Star.

No network, Tk, Store imports, package IO or real user configuration discovery.
The caller supplies snapshots and owns the Store/subscriptions transaction on its
UI thread. Only this class's sidecar is atomically persisted. Use one instance / one
writer per root; HTTP callbacks must return to that owner before calling methods.
Cloud documents are reconstructed from explicit allowlists, never raw local dicts.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import uuid


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", value):
        raise ValueError("invalid sync ID")
    return value


def _optional(value, label):
    if value is not None and (not isinstance(value, str) or not value or len(value) > 256):
        raise ValueError("invalid " + label)
    if label == "sha256" and value is not None and not re.fullmatch("[0-9a-fA-F]{64}", value):
        raise ValueError("invalid sha256")
    if label == "version" and value is not None and not re.fullmatch(r"(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})", value):
        raise ValueError("invalid version")
    return value.lower() if label == "sha256" and value else value


def _boolean(value):
    if type(value) is not bool:
        raise ValueError("expected boolean")
    return value


def _ids(values, maximum=500):
    if not isinstance(values, list) or len(values) > maximum:
        raise ValueError("invalid ID list")
    return list(dict.fromkeys(_id(item) for item in values))


def clean_value(kind, value):
    """Validate and project an external value; unknown fields never leave here."""
    if not isinstance(value, dict):
        raise ValueError("invalid sync value")
    if kind == "profile":
        name, mods = value.get("name"), value.get("mods")
        if (not isinstance(name, str) or not name.strip() or len(name) > 100 or
                any(ord(c) < 32 or c in "/\\" for c in name)):
            raise ValueError("invalid profile name")
        if not isinstance(mods, list) or len(mods) > 500:
            raise ValueError("invalid mods")
        result, seen = [], set()
        for row in mods:
            ident = _id(row["id"])
            if ident.casefold() in seen:
                raise ValueError("duplicate mod")
            seen.add(ident.casefold())
            result.append({"id": ident, "version": _optional(row.get("version"), "version"),
                           "sha256": _optional(row.get("sha256"), "sha256"),
                           "enabled": _boolean(row["enabled"])})
        return {"name": name, "mods": result, "excluded_mods": _ids(value.get("excluded_mods", []))}
    if kind == "subscription":
        return {"mod_id": _id(value["mod_id"]), "subscribed": _boolean(value["subscribed"]),
                "auto_update": _boolean(value["auto_update"]),
                "version": _optional(value.get("version"), "version"),
                "sha256": _optional(value.get("sha256"), "sha256"),
                "target_profile_ids": _ids(value.get("target_profile_ids", []), 100),
                "direct": _boolean(value["direct"])}
    if kind == "settings":
        return {"auto_update": _boolean(value["auto_update"])}
    raise ValueError("invalid record kind")


def _record(kind, row):
    ident = _id(row["id"])
    if kind == "settings" and ident != "global":
        raise ValueError("invalid settings ID")
    revision = row.get("revision", 0)
    if type(revision) is not int or revision < 0:
        raise ValueError("invalid revision")
    deleted = _boolean(row.get("deleted", False))
    return {"id": ident, "revision": revision, "deleted": deleted,
            "value": None if deleted else clean_value(kind, row["value"])}


def _content(row):
    return None if row is None else {"deleted": row["deleted"], "value": row["value"]}


class SyncState:
    """Durable account-isolated base/local/remote state and coalesced offline queue.

    Call capture before merge, materialize after merge, and apply its returned local
    snapshots transactionally before another capture. batch() freezes the sent
    content. accept() acknowledges exactly that content so edits made in flight
    remain queued. A 409 means NONE of that batch committed: call conflict with
    the response then batch again. Successful POST response must contain the full
    GET-shaped snapshot (or caller performs GET once before accept).
    """
    def __init__(self, root):
        self.path = Path(root) / "profile-sync.json"
        self.defer_writes = False
        self.data = {"schema": 1, "accounts": {}}
        if self.path.is_file():
            self.data = json.loads(self.path.read_text("utf-8"))
            if self.data.get("schema") != 1 or not isinstance(self.data.get("accounts"), dict):
                raise ValueError("invalid profile sync sidecar")

    def _save(self, *, force=False):
        if self.defer_writes and not force:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = self.path.with_name(self.path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with pending.open("w", encoding="utf-8") as stream:
                json.dump(self.data, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending, self.path)
        finally:
            pending.unlink(missing_ok=True)

    def _account(self, account_id):
        _id(account_id)
        return self.data["accounts"].setdefault(account_id, {
            "revision": 0, "names": {}, "base": {}, "local": {}, "forks": {},
            "conflicts": {}, "pending": [], "sent": {}, "applied": {}, "refs": {}})

    def profile_ids(self, account_id):
        return deepcopy(self._account(account_id)["names"])

    def rename_profile(self, account_id, old, new):
        """Call alongside explicit local rename to retain UUID without guessing."""
        account = self._account(account_id)
        if old in account["names"]:
            if new in account["names"] and old != new:
                raise ValueError("profile name occupied")
            account["names"][new] = account["names"].pop(old)
            self._save()

    def capture(self, account_id, store_state, subscriptions, installed=None, *, include_settings=True):
        """Migrate supplied legacy snapshots; coalesce changes, never read files."""
        account = self._account(account_id)
        local, names = account["local"], account["names"]
        seen = set()
        for name, enabled in store_state.get("profiles", {}).items():
            ident = names.setdefault(name, str(uuid.uuid4()))
            key = "profile:" + ident
            seen.add(key)
            members = dict(store_state.get("members", {}).get(name, enabled))
            members.update(enabled)
            prior = (local.get(key) or {}).get("value") or {}
            prior_mods = {m["id"]: m for m in prior.get("mods", [])}
            # Pending enablement is intent, not a runnable Store entry. Compare
            # each member against its last projection: editing an unrelated mod
            # must not erase a pending reference. Null references survive while
            # their ID remains in the projected order (removing that ID is an
            # explicit removal). Non-null explicit member removals always win.
            applied = account.get("applied", {}).get(ident)
            local_order = store_state.get("profile_order", {}).get(name, [])
            if applied is not None:
                for old in prior_mods.values():
                    if old["version"] is None and old["id"] in local_order:
                        members.setdefault(old["id"], None)
            order = list(dict.fromkeys([*store_state.get("profile_order", {}).get(name, []), *members]))
            mods = []
            for mod in order:
                if mod not in members:
                    continue
                version = members[mod]
                old = prior_mods.get(mod, {})
                preserve = (applied is not None and
                            applied["members"].get(mod) == members.get(mod) and
                            applied["enabled"].get(mod) == enabled.get(mod) and
                            old.get("version") == version)
                recorded = old.get("sha256") if old.get("version") == version else None
                mods.append({"id": mod, "version": version,
                             "sha256": recorded or (installed or {}).get((mod, version)),
                             "enabled": old.get("enabled", False) if preserve else mod in enabled})
            display_name = (prior.get("name") if applied and applied.get("name") == name else None) or name
            value = clean_value("profile", {"name": display_name, "mods": mods,
                                "excluded_mods": store_state.get("dependency_exclusions", {}).get(name, [])})
            local[key] = {"id": ident, "revision": (account["base"].get(key) or {}).get("revision", 0),
                          "deleted": False, "value": value}
        for key, row in list(local.items()):
            if key.startswith("profile:") and key not in seen and row["id"] in names.values():
                local[key] = {**row, "deleted": True, "value": None}
        sub_seen = set()
        for mod, row in subscriptions.get("mods", {}).items():
            key = "subscription:" + _id(mod)
            sub_seen.add(key)
            meta = row.get("metadata") or {}
            targets = list(dict.fromkeys([*row.get("target_profile_ids", []),
                                          *[names[n] for n in row.get("target_profiles", []) if n in names]]))
            value = clean_value("subscription", {"mod_id": mod,
                "subscribed": bool(row.get("subscribed") or row.get("direct") or row.get("required_by")),
                "direct": bool(row.get("direct")), "auto_update": bool(row.get("auto_update", True)),
                "version": row.get("version", meta.get("version")),
                "sha256": row.get("sha256", meta.get("sha256")), "target_profile_ids": targets})
            local[key] = {"id": mod, "revision": (account["base"].get(key) or {}).get("revision", 0),
                          "deleted": False, "value": value}
        for key, row in list(local.items()):
            if key.startswith("subscription:") and key not in sub_seen:
                local[key] = {**row, "deleted": True, "value": None}
        if include_settings:
            key = "settings:global"
            current = bool(subscriptions.get("auto_update", True))
            if not ((local.get(key) or {}).get("deleted") and account.get("applied_settings") is current):
                local[key] = {"id": "global", "revision": (account["base"].get(key) or {}).get("revision", 0),
                              "deleted": False, "value": {"auto_update": current}}
        self._save()
        return self.document(account_id)

    def _remote(self, document):
        if document.get("schema", 1) != 1:
            raise ValueError("invalid sync schema")
        records = {}
        for kind, rows in (("profile", document.get("profiles", [])),
                           ("subscription", document.get("subscriptions", [])),
                           ("settings", [document["settings"]] if document.get("settings") else [])):
            for row in rows:
                item = _record(kind, row)
                key = kind + ":" + item["id"]
                if key in records:
                    raise ValueError("duplicate remote record")
                records[key] = item
        return records

    def merge(self, account_id, document):
        account = self._account(account_id)
        remote = self._remote(document)
        # A lost POST receipt is not a conflict when the next GET confirms the
        # frozen sent value. A newer local edit is still pending on that base.
        for key, sent in list(account["sent"].items()):
            item = remote.get(key)
            if item and _content(item) == _content(sent) and item["revision"] >= (account["base"].get(key) or {}).get("revision", 0):
                account["base"][key] = deepcopy(item)
                if _content(account["local"].get(key)) == _content(sent):
                    account["local"][key] = deepcopy(item)
                del account["sent"][key]
        self._merge_records(account, remote)
        account["revision"] = max(account["revision"], document.get("revision", 0))
        self._save()
        return self.document(account_id)

    def _merge_records(self, account, remote):
        local, base = account["local"], account["base"]
        # First login: collapse exact content only, never merge by name alone.
        remaps = {}
        for key, row in list(local.items()):
            if not key.startswith("profile:") or key in base or key in remote or row["deleted"]:
                continue
            match = next((r for k, r in remote.items() if k.startswith("profile:") and
                          not r["deleted"] and r["value"] == row["value"]), None)
            if match:
                remaps[row["id"]] = match["id"]
                del local[key]
                for name, ident in account["names"].items():
                    if ident == row["id"]:
                        account["names"][name] = match["id"]
        if remaps:
            for row in local.values():
                if row.get("value") and "target_profile_ids" in row["value"]:
                    row["value"]["target_profile_ids"] = list(dict.fromkeys(remaps.get(i, i) for i in row["value"]["target_profile_ids"]))
        for key, other in remote.items():
            before, ours = base.get(key), local.get(key)
            if before and other["revision"] < before["revision"]:
                continue  # stale poll cannot rewind a CAS base
            if ours is None or _content(ours) == _content(before) or _content(ours) == _content(other):
                local[key] = deepcopy(other)
            elif _content(other) != _content(before):
                kind = key.split(":", 1)[0]
                conflict_key = key + ":" + _fingerprint(_content(ours))
                account["conflicts"].setdefault(conflict_key, {"kind": kind, "id": ours["id"],
                    "local": deepcopy(ours), "remote": deepcopy(other)})
                if kind == "profile" and not ours["deleted"]:
                    fork = account["forks"].setdefault(conflict_key, str(uuid.uuid4()))
                    value = deepcopy(ours["value"])
                    value["name"] = value["name"][:76] + " (conflict " + fork[:8] + ")"
                    fork_key = "profile:" + fork
                    if fork_key not in local:
                        local[fork_key] = {"id": fork, "revision": 0, "deleted": False, "value": value}
                    # Subscription references follow the preserved local edit.
                    for sub in local.values():
                        if sub.get("value") and "target_profile_ids" in sub["value"]:
                            sub["value"]["target_profile_ids"] = [fork if i == ours["id"] else i for i in sub["value"]["target_profile_ids"]]
                    local[key] = deepcopy(other)
                else:
                    # A singleton (or a deletion) cannot become a second cloud
                    # record. Keep both versions locally and hold it for review.
                    account.setdefault("held", {})[key] = conflict_key
            base[key] = deepcopy(other)

    def document(self, account_id):
        account = self._account(account_id)
        result = {"schema": 1, "revision": account["revision"], "profiles": [], "subscriptions": [], "settings": None}
        for key, row in sorted(account["local"].items()):
            kind = key.split(":", 1)[0]
            item = _record(kind, row)
            if kind == "settings":
                result["settings"] = item
            else:
                result["profiles" if kind == "profile" else "subscriptions"].append(item)
        return result

    def batch(self, account_id, limit=100):
        if not 1 <= limit <= 100:
            raise ValueError("invalid batch limit")
        account = self._account(account_id)
        changes, sent = [], {}
        for key, row in sorted(account["local"].items()):
            base = account["base"].get(key)
            if _content(row) == _content(base) or key in account.get("held", {}):
                continue
            kind = key.split(":", 1)[0]
            item = _record(kind, row)
            change = {"kind": kind, "id": item["id"], "expected_revision": (base or {}).get("revision", 0),
                      "deleted": item["deleted"], "value": item["value"]}
            candidate = {"schema": 1, "changes": [*changes, change]}
            if len(json.dumps(candidate, ensure_ascii=False).encode("utf-8")) > 256 * 1024:
                if not changes:
                    raise ValueError("single sync record exceeds request budget")
                break
            changes.append(change)
            sent[key] = deepcopy(row)
            if len(changes) == limit:
                break
        account["sent"] = sent
        self._save()
        return {"schema": 1, "changes": changes}

    def accept(self, account_id, document):
        """Acknowledge frozen sent values, retaining any newer in-flight edits."""
        account = self._account(account_id)
        remote = self._remote(document)
        for key, sent in account["sent"].items():
            if key in remote and _content(remote[key]) == _content(sent):
                account["base"][key] = deepcopy(remote[key])
                if _content(account["local"].get(key)) == _content(sent):
                    account["local"][key] = deepcopy(remote[key])
        account["sent"] = {}
        return self.merge(account_id, document)

    def conflict(self, account_id, response):
        """Consume GET-shaped document or {conflicts:[{kind,...record}]} 409."""
        account = self._account(account_id)
        account["sent"] = {}  # entire transaction rejected, no partial ack
        if "conflicts" in response:
            records = {}
            for row in response["conflicts"]:
                kind = row["kind"]
                if "current" in row and row["current"] is None:
                    # A missing server record has CAS revision zero, rather
                    # than a tombstone to project into Store. Keep local intent.
                    account["base"].pop(kind + ":" + _id(row["id"]), None)
                    continue
                item = _record(kind, row.get("current") or row)
                records[kind + ":" + item["id"]] = item
            self._merge_records(account, records)
            account["revision"] = max(account["revision"], response.get("revision", 0))
            self._save()
            return self.document(account_id)
        return self.merge(account_id, response)

    def conflicts(self, account_id):
        return deepcopy(list(self._account(account_id)["conflicts"].values()))

    def held_conflicts(self, account_id):
        account = self._account(account_id)
        return [(key, deepcopy(account["conflicts"][saved])) for key, saved in account.get("held", {}).items()]

    def resolve_conflict(self, account_id, key, *, keep_local):
        account = self._account(account_id)
        if key not in account.get("held", {}):
            raise ValueError("sync conflict no longer pending")
        if not keep_local:
            account["local"][key] = deepcopy(account["base"][key])
        del account["held"][key]
        self._save()

    def materialize(self, account_id, store_state, subscriptions, installed=None):
        """Return (state, subscriptions, pending), never commit either source.

        installed maps (mod_id,version) to SHA256 or None. Without that inventory
        only original nonempty enabled versions are trusted locally. A missing or
        hash-mismatched package retains exact desired intent in sidecar/pending;
        it never enters the runnable enabled mapping. No automatic version choice.
        """
        account = self._account(account_id)
        state, subs, pending = deepcopy(store_state), deepcopy(subscriptions), []
        previous = account["names"]
        id_names = {ident: name for name, ident in previous.items()}
        used = set()
        projected_names = {}
        for field in ("profiles", "members", "profile_order", "dependency_exclusions"):
            state.setdefault(field, {})
        live = [r for k, r in sorted(account["local"].items()) if k.startswith("profile:") and not r["deleted"]]
        # Reuse known names first so new same-name cloud records cannot steal one.
        live.sort(key=lambda r: r["id"] not in id_names)
        for row in live:
            ident, value = row["id"], row["value"]
            name = value["name"]
            if name in used:
                name = name[:76] + " (" + ident[:8] + ")"
            attempt = 0
            while name in used:
                attempt += 1
                name = value["name"][:76] + " (" + _fingerprint([ident, attempt])[:16] + ")"
            used.add(name)
            projected_names[name] = ident
            old_name = id_names.get(ident, name)
            old_enabled = store_state.get("profiles", {}).get(old_name, {})
            members, enabled, order = {}, {}, []
            for mod in value["mods"]:
                mid, version, sha = mod["id"], mod["version"], mod["sha256"]
                order.append(mid)
                available = bool(version) and ((mid, version) in installed if installed is not None else old_enabled.get(mid) == version)
                if available and sha and installed is not None:
                    available = installed[(mid, version)] == sha
                if version:
                    members[mid] = version
                if available and mod["enabled"]:
                    enabled[mid] = version
                if not available:
                    pending.append({"profile_id": ident, **deepcopy(mod), "reason": "version_unknown" if not version else "package_missing_or_hash"})
            state["profiles"][name] = enabled
            state["members"][name] = members
            state["profile_order"][name] = order
            state["dependency_exclusions"][name] = list(value["excluded_mods"])
            account["applied"][ident] = {"name": name, "members": deepcopy(members), "enabled": deepcopy(enabled)}
        # Remove only managed old names, preserve all unrelated local fields.
        for name in set(previous) - set(projected_names):
            for field in ("profiles", "members", "profile_order", "dependency_exclusions"):
                state[field].pop(name, None)
        account["names"] = projected_names
        subs.setdefault("mods", {})
        reverse = {i: n for n, i in projected_names.items()}
        for key, row in account["local"].items():
            if key.startswith("settings:"):
                subs["auto_update"] = True if row["deleted"] else row["value"]["auto_update"]
                account["applied_settings"] = subs["auto_update"]
            elif key.startswith("subscription:"):
                mid = row["id"] if row["deleted"] else row["value"]["mod_id"]
                if row["deleted"]:
                    subs["mods"].pop(mid, None)
                    continue
                value = row["value"]
                old = subs["mods"].get(mid, {})
                subs["mods"][mid] = {**old, "direct": value["direct"], "subscribed": value["subscribed"],
                    "auto_update": value["auto_update"], "version": value["version"], "sha256": value["sha256"],
                    "target_profiles": [reverse[i] for i in value["target_profile_ids"] if i in reverse],
                    "target_profile_ids": list(value["target_profile_ids"]), "required_by": old.get("required_by", [])}
                if value["subscribed"] and not value["direct"] and not old.get("required_by"):
                    subs["mods"][mid]["_awaiting_topology"] = True
                else:
                    subs["mods"][mid].pop("_awaiting_topology", None)
        account["pending"] = pending
        self._save()
        return state, subs, deepcopy(pending)
