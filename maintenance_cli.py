"""Scriptable maintenance interface using the manager's current protected account session."""
import argparse
import json
from pathlib import Path
import sys

from account_client import AccountClient, AccountError
from core import GLOBAL_ROOT, Service, package_meta, service_base
from maintenance_client import MODS, PERMISSIONS, MaintenanceClient, manager_metadata


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="operation", required=True)
    for name in ("capabilities", "manager-state", "grants"):
        subs.add_parser(name)
    status = subs.add_parser("release-status")
    status.add_argument("upload_id")
    release = subs.add_parser("publish-manager")
    release.add_argument("exe", type=Path)
    release.add_argument("version")
    release.add_argument("--notes-file", type=Path, required=True)
    release.add_argument("--source-commit")
    release.add_argument("--expected-revision", type=int, required=True)
    release.add_argument("--upload-id", help="Resume a previously prepared upload.")
    release.add_argument("--yes", action="store_true", required=True)
    rollback = subs.add_parser("rollback-manager")
    rollback.add_argument("target_revision", type=int)
    rollback.add_argument("--expected-revision", type=int, required=True)
    rollback.add_argument("--yes", action="store_true", required=True)
    retry = subs.add_parser("retry-mirror")
    retry.add_argument("--yes", action="store_true", required=True)
    grant = subs.add_parser("grant")
    grant.add_argument("account_id")
    grant.add_argument("permission", choices=PERMISSIONS)
    grant.add_argument("action", choices=("enable", "revoke"))
    grant.add_argument("--expected-revision", type=int, required=True)
    grant.add_argument("--yes", action="store_true", required=True)
    mod = subs.add_parser("mod-state")
    mod.add_argument("mod_id", choices=MODS)
    upload = subs.add_parser("publish-mod")
    upload.add_argument("zip", type=Path)
    upload.add_argument("--expected-sha256", required=True)
    upload.add_argument("--expected-metadata-revision", type=int, required=True)
    upload.add_argument("--grant-revision", type=int, required=True)
    upload.add_argument("--tag", action="append")
    upload.add_argument("--yes", action="store_true", required=True)
    edit = subs.add_parser("edit-mod")
    edit.add_argument("mod_id", choices=MODS)
    edit.add_argument("changes_file", type=Path)
    edit.add_argument("--expected-sha256", required=True)
    edit.add_argument("--expected-metadata-revision", type=int, required=True)
    edit.add_argument("--grant-revision", type=int, required=True)
    edit.add_argument("--yes", action="store_true", required=True)
    return cli


def active_client():
    service = Service(service_base())
    account_client = AccountClient(service, GLOBAL_ROOT)
    account, headers = account_client.authorization_for(service)
    if account is None:
        raise AccountError(401, "invalid_session")
    return MaintenanceClient({"account": account, "headers": headers, "service": service, "client": account_client})


def execute(client, args, on_draft=None):
    op = args.operation
    if op == "capabilities":
        return client.capabilities()
    if op == "manager-state":
        return client.manager_state()
    if op == "grants":
        return client.developer_grants()
    if op == "release-status":
        return client.release_status(args.upload_id)
    if op == "publish-manager":
        metadata = manager_metadata(args.exe, args.version, args.notes_file.read_text("utf-8"),
                                    args.expected_revision, args.source_commit)
        return client.complete_release(args.exe, metadata, args.upload_id, on_draft)
    if op == "rollback-manager":
        state = client.manager_state()
        if state["revision"] != args.expected_revision:
            raise ValueError("Current release revision changed")
        target = next((item for item in state["releases"] if item["revision"] == args.target_revision), None)
        if target is None:
            raise ValueError("Target revision is not present in the release history")
        return client.rollback(target, args.expected_revision)
    if op == "retry-mirror":
        return client.retry_mirror()
    if op == "grant":
        return client.set_grant(args.account_id, args.permission, args.action == "enable", args.expected_revision)
    if op == "mod-state":
        return client.mod_state(args.mod_id)
    if op in {"publish-mod", "edit-mod"}:
        meta = package_meta(args.zip, expected_game_id="ce2") if op == "publish-mod" else None
        ident = meta["id"] if meta is not None else args.mod_id
        baseline = client.mod_state(ident)
        if (baseline["package"]["sha256"] != args.expected_sha256
                or baseline["metadata_revision"] != args.expected_metadata_revision):
            raise ValueError("Current Mod metadata changed")
        if op == "publish-mod":
            return client.publish_mod(args.zip, meta, baseline, args.grant_revision, args.tag)
        return client.update_mod_metadata(ident, baseline, args.grant_revision,
                                          json.loads(args.changes_file.read_text("utf-8")))
    raise ValueError("Unknown operation")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(active_client(), args, lambda ident: print("upload_id=" + ident, file=sys.stderr, flush=True))
    except (RuntimeError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
