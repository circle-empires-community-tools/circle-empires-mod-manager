"""Run the local manager and data-channel checks with disposable user directories."""
from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
import sys
from tempfile import mkdtemp


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--dependency-dir", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    tests = root / ".build" / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    run = Path(mkdtemp(prefix="checks-", dir=tests))
    env = {**os.environ, "CE2_SERVICE_URL": "", "PYTHONDONTWRITEBYTECODE": "1"}
    for key in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        path = run / key
        path.mkdir()
        env[key] = str(path)
    # Never pass the developer's credentials to a test subprocess.
    for key in tuple(env):
        if key.startswith(("CE2_", "ZIQI_")) and key != "CE2_SERVICE_URL":
            env.pop(key)
    if args.dependency_dir:
        env["PYTHONPATH"] = str(args.dependency_dir.resolve(strict=True))
    commands = (("verify_profiles.py",), ("-m", "ce2_webrtc.verify_datachannel"),
                ("-m", "unittest", "test_signed_release", "test_maintenance_client",
                 "test_maintenance_errors", "test_game_context", "test_game_contract", "test_multigame_client",
                 "test_account_update_r2", "test_map_bridge", "test_map_requirements", "test_map_public_trust"))
    for command in commands:
        subprocess.run([sys.executable, *command], cwd=root, env=env, check=True)


if __name__ == "__main__":
    main()
