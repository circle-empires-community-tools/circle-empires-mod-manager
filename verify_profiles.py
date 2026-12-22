"""Isolated regressions for profile membership, exports, and legacy update roots."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from dev_paths import temporary_directory as TemporaryDirectory
import zipfile

from core import GAME_BUILD, GAME_HASH, Store, digest, put_json, read_json, stage

ALPHA = "example.test.alpha"
BETA = "example.test.beta"
EXTRA = "example.test.extra"


def package(root, ident, number, dependencies=(), *, game=GAME_BUILD, game_hash=GAME_HASH):
    name = ident.rsplit(".", 1)[-1]
    path = root / f"{name}-{number}.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"name": name, "version_number": number,
                                                      "dependencies": list(dependencies)}))
        archive.writestr("ce2mod.json", json.dumps({"schema": 1, "id": ident, "author": "Example",
            "game_build": game, "game_sha256": game_hash, "entry": "plugins/example.dll"}))
        archive.writestr("README.md", "# Example")
        archive.writestr("icon.png", b"")
        archive.writestr("plugins/example.dll", (ident + number).encode())
    return path


def verify_profiles(root):
    folder = root / "manager"
    one, two = "1.0.0", "2.0.0"
    path = package(root, ALPHA, one)
    # Represents an existing v0.1.3 state with no independent membership list.
    put_json(folder / "profiles.json", {"selected": "默认", "profiles": {"默认": {ALPHA: one},
             "第二组": {ALPHA: one}}, "mod_order": [ALPHA + "|" + one]})
    store = Store(folder)
    assert not store.packages
    assert store.state["selected"] == "默认"
    assert store.current_members == {ALPHA: one}
    for item in (path, package(root, ALPHA, two),
                 package(root, BETA, one, ["Example-alpha-1.0.0"]),
                 package(root, EXTRA, one, game="1.210", game_hash="2" * 64)):
        store.install(item)
    assert store.latest()[ALPHA]["version"] == two
    store.add("默认", [(BETA, one), (EXTRA, one)])
    assert store.selected == {ALPHA: one}
    assert store.current_members == {ALPHA: one, BETA: one, EXTRA: one}
    store.change_members("默认", store.current_members, {ALPHA: one, BETA: one})
    store.remove(ALPHA, one)
    assert ALPHA not in store.current_members
    assert store.selected == {BETA: one}
    issues = []
    store.resolve(warnings=issues, inspect_only=True)
    assert any(issue["affected_id"] == BETA and issue["root_id"] == BETA for issue in issues)
    store.add("默认", [(ALPHA, one)], allow_older=True)
    store.change_members("默认", store.current_members, {ALPHA: one, BETA: one})
    store.remove(BETA, one)
    store.add("默认", [(ALPHA, two)])
    assert store.selected == {ALPHA: two}
    assert store.state["profiles"]["第二组"] == {ALPHA: one}
    assert (ALPHA, one) in store.packages
    assert (BETA, one) in store.packages
    assert Store(folder).current_members == {ALPHA: two, EXTRA: one}
    store.state["profile_order"]["默认"] = [EXTRA, ALPHA]
    store.save()
    export = root / "export.zip"
    store.export_profile(export)
    new = Store(root / "new")
    new.import_profile(export)
    assert new.current_members == {ALPHA: two, EXTRA: one}
    assert new.selected == {ALPHA: two}
    assert new.state["profile_order"][new.state["selected"]] == [EXTRA, ALPHA]
    new.change_members(new.state["selected"], new.current_members, dict(new.current_members))
    resolved = new.resolve()
    assert [meta["id"] for meta, _ in resolved] == [EXTRA, ALPHA]
    assert resolved[0][0]["game_build"] == "1.210"
    assert resolved[0][0]["game_sha256"] == "2" * 64
    fake_runtime = root / "Project.Runtime.dll"
    fake_runtime.write_bytes(b"unrecognized runtime hash")
    game_hash = digest(fake_runtime)
    stage(new, resolved, root / "run", game_hash=game_hash)
    assert read_json(root / "run/profile.lock.json")["game"] == game_hash
    assert (root / "run/BepInEx/plugins/000-example.test.extra/example.dll").is_file()

    retained = Store(root / "retain")
    retained_profile = retained.state["selected"]
    retained.install(path)
    retained.add(retained_profile, [(ALPHA, one)])
    retained.install(package(root, ALPHA, two))
    old_path = retained.packages[ALPHA, one][1]
    original = old_path.read_bytes()
    retained.change_members(retained_profile, retained.current_members, {ALPHA: one})
    retained.remove(ALPHA, one)
    assert not retained.selected and not retained.current_members
    assert retained.packages[ALPHA, one][1].read_bytes() == original
    assert Store(root / "retain").packages[ALPHA, one][1].read_bytes() == original
    assert retained.latest()[ALPHA]["version"] == two
    retained.add(retained_profile, [(ALPHA, two)])
    retained.change_members(retained_profile, retained.current_members, {ALPHA: two})
    retained.add(retained_profile, [(ALPHA, one)])
    assert retained.selected == {ALPHA: two}
    retained.add(retained_profile, [(ALPHA, one)], allow_older=True)
    assert retained.selected == {ALPHA: one}
    assert retained.current_members == {ALPHA: one}
    assert (ALPHA, two) in retained.packages

    pruning = Store(root / "prune")
    pruning_profile = pruning.state["selected"]
    pruning.install(path)
    pruning.add(pruning_profile, [(ALPHA, one)])
    pruning.install(package(root, ALPHA, two))
    pruning.add(pruning_profile, [(ALPHA, two)])
    assert (ALPHA, one) not in pruning.packages


def verify_legacy_root(root):
    boot = root / "ZiqiCE2"
    preview = boot / "ui-preview"
    for directory, timestamp in ((boot, 10), (preview, 20)):
        state = directory / "profiles.json"
        put_json(state, {})
        os.utime(state, (timestamp, timestamp))
    env = {**os.environ, "LOCALAPPDATA": str(root)}
    expected = subprocess.check_output([sys.executable, "-c", "from core import ROOT; print(ROOT.name)"],
                                       env=env, text=True).strip()
    assert expected == "ui-preview"
    token = "a" * 32
    ack = boot / "updates" / token / "ack.json"
    subprocess.run([sys.executable, "-c", "import core; assert core.ROOT == core.BOOTSTRAP_ROOT; "
                    "core.remember_profile_root()", "--updated-ack", str(ack), token], env=env, check=True)
    assert read_json(boot / "profile-location.json") == {"root": "."}
    expected = subprocess.check_output([sys.executable, "-c", "from core import ROOT; print(ROOT.name)"],
                                       env=env, text=True).strip()
    assert expected == "ZiqiCE2"


if __name__ == "__main__":
    with TemporaryDirectory(prefix="ce2-profile-test-") as directory:
        root = Path(directory)
        verify_profiles(root)
        verify_legacy_root(root)
    print("Profile membership, dependency, export, target mismatch and legacy root checks passed.")
