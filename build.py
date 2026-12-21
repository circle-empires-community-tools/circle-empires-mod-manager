"""Build a standalone Windows manager using the resources in this repository."""
from argparse import ArgumentParser
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from urllib.parse import urlsplit

from app_version import VERSION

ROOT = Path(__file__).resolve().parent
WORK = ROOT / ".build"
RESOURCE = ROOT / "resources"


def service_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or set(config) != {"base", "legacy_admin_origin"}:
        raise ValueError("Service configuration must contain only base and legacy_admin_origin.")
    for key, value in config.items():
        if not isinstance(value, str):
            raise ValueError(f"Invalid {key}")
        if not value:
            continue
        parsed = urlsplit(value)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError(f"{key} must be an HTTP(S) origin without credentials")
        if parsed.scheme == "http" and (key == "legacy_admin_origin"
                or parsed.hostname not in ("localhost", "127.0.0.1", "::1")):
            raise ValueError(f"{key} requires HTTPS outside local tests")
        # Accessing the port also rejects invalid or out-of-range values.
        parsed.port
    admin = config["legacy_admin_origin"].rstrip("/").casefold()
    if admin and admin != config["base"].rstrip("/").casefold():
        raise ValueError("The admin origin must be the configured service origin.")
    return config


def version_info(filename):
    number = (*map(int, VERSION.split(".")), 0)
    strings = {
        "CompanyName": "ZiQi_Star", "FileDescription": "环形帝国2 Mod 管理器",
        "FileVersion": VERSION, "OriginalFilename": filename,
        "ProductName": "环形帝国2 Mod 管理器", "ProductVersion": VERSION,
    }
    values = ", ".join(f"StringStruct({key!r}, {value!r})" for key, value in strings.items())
    return (
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={number}, prodvers={number}, "
        f"mask=63, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)), "
        f"kids=[StringFileInfo([StringTable('080404B0', [{values}])]), "
        "VarFileInfo([VarStruct('Translation', [2052, 1200])])])"
    )


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--service-config", type=Path, default=RESOURCE / "service.json.example")
    parser.add_argument("--ca-file", type=Path, help="Optional public CA certificate for the configured service.")
    parser.add_argument("--dependency-dir", type=Path, help="Optional pre-installed Python dependency directory.")
    args = parser.parse_args()
    config = service_config(args.service_config)
    WORK.mkdir(exist_ok=True)
    run = Path(mkdtemp(prefix="package-", dir=WORK))
    bundle = run / "resources"
    shutil.copytree(RESOURCE, bundle, ignore=shutil.ignore_patterns(
        "service.json", "service.json.example", "server-cert.pem", "bin", "obj", "__pycache__"))
    (bundle / "service.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    if args.ca_file:
        certificate = args.ca_file.read_bytes()
        if b"-----BEGIN CERTIFICATE-----" not in certificate or b"PRIVATE KEY-----" in certificate:
            raise ValueError("Expected a public PEM certificate without a private key.")
        (bundle / "server-cert.pem").write_bytes(certificate)
    filename = f"环形帝国2 Mod 管理器_v{VERSION}.exe"
    version = run / "windows-version.txt"
    version.write_text(version_info(filename), encoding="utf-8")
    temp = run / "temp"
    temp.mkdir()
    env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(run / "pyinstaller-cache"),
           "TEMP": str(temp), "TMP": str(temp), "PYTHONDONTWRITEBYTECODE": "1"}
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
               "--name", "ZiqiCE2Manager", "--icon", str(bundle / "game.ico"),
               "--version-file", str(version), "--distpath", str(run / "dist"),
               "--workpath", str(run / "pyinstaller"), "--specpath", str(run),
               "--add-data", str(bundle) + ":resources",
               "--exclude-module", "av", "--exclude-module", "aiortc", "--exclude-module", "ffmpeg",
               "--collect-submodules", "ce2_webrtc", "--exclude-module", "ce2_webrtc.verify_interop",
               "--exclude-module", "ce2_webrtc.verify_lifecycle", "--collect-submodules", "aioice",
               "--hidden-import", "mistune.plugins.table", "--hidden-import", "mistune.plugins.formatting"]
    if args.dependency_dir:
        deps = str(args.dependency_dir.resolve(strict=True))
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (deps, env.get("PYTHONPATH", ""))))
        command.extend(("--paths", deps))
    command.append(str(ROOT / "manager.py"))
    with (run / "build.log").open("wb") as log:
        subprocess.run(command, env=env, cwd=run, stdout=log, stderr=log, check=True)
    exe = run / "dist" / filename
    (run / "dist" / "ZiqiCE2Manager.exe").replace(exe)
    with exe.open("rb") as stream:
        sha = file_digest(stream, "sha256").hexdigest()
    receipt = {"version": VERSION, "exe": str(exe.relative_to(ROOT)), "sha256": sha,
               "size": exe.stat().st_size}
    (run / "build-receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False))


if __name__ == "__main__":
    main()
