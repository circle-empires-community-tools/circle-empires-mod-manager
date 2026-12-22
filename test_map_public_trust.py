"""Isolated trust, launch argument and run ownership regressions."""
from base64 import b64decode
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
from pathlib import Path
import ssl
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError
from urllib.request import HTTPSHandler, build_opener
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

import core
from dev_paths import temporary_directory
from game_definition import GAMES
from map_public_trust import (DESCRIPTOR_NAME, OWNER_NAME, TRUST_ARGUMENT, MapPublicTrust,
                              descriptor_bytes, reap_stale_public_trust)


class CatalogFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.requests.append((self.path, self.headers.get("Authorization"), self.headers.get("Cookie")))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


class PublicTrustTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temporary_directory(prefix="public-map-trust-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.resources = self.root / "resources"
        self.resources.mkdir()
        with patch.object(core, "RESOURCE", self.resources):
            self.service = core.Service("https://maps.fixture.invalid", game_id="ce2")

    def run_dir(self):
        run = self.root / "runs" / uuid4().hex
        run.mkdir(parents=True)
        return run

    def test_system_trust_and_invalid_origins(self):
        expected = {"schema": 1, "game_id": "ce2", "origin": "https://maps.fixture.invalid", "trusted_ca_der": []}
        # Extra product settings, credentials, and resource paths never become fields.
        self.service.unrelated = {"token": "fixture-only", "path": str(self.root)}
        self.assertEqual(json.loads(descriptor_bytes(self.service)), expected)
        for base in ("", "http://127.0.0.1:5000", "https://fixture.invalid/a",
                     "https://fixture.invalid?", "https://fixture.invalid#", "https://u@fixture.invalid",
                     "https://fixture.invalid\\other", "https://fixture.invalid:0",
                     "https://fixture.invalid:65536", "https://[::1]extra", "https://bad..fixture.invalid"):
            service = SimpleNamespace(base=base, game_id="ce2", explicit_ca=False, ssl=self.service.ssl)
            with self.subTest(base=base):
                self.assertIsNone(descriptor_bytes(service))
        self.assertIsNone(descriptor_bytes(SimpleNamespace(base=self.service.base, game_id="rivals")))
        for anchors in ([], [b"x"] * 9, [b"x" * (16 * 1024 + 1)], [b"x" * (14 * 1024)] * 8):
            context = SimpleNamespace(check_hostname=True, verify_mode=ssl.CERT_REQUIRED,
                                      get_ca_certs=lambda **_: anchors)
            self.assertIsNone(descriptor_bytes(SimpleNamespace(base=self.service.base, game_id="ce2",
                                                               explicit_ca=True, ssl=context)))

    def test_actual_configured_ca_establishes_independent_anon_tls(self):
        now = datetime.now(timezone.utc)
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic Map Root")])
        ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
              .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
              .not_valid_after(now + timedelta(days=1))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .sign(ca_key, hashes.SHA256()))
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
        leaf = (x509.CertificateBuilder().subject_name(leaf_name).issuer_name(ca_name).public_key(leaf_key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .sign(ca_key, hashes.SHA256()))
        (self.resources / "server-cert.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
        certificate, private = self.root / "fixture-leaf.pem", self.root / "fixture-key.pem"
        certificate.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
        private.write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
        server = ThreadingHTTPServer(("127.0.0.1", 0), CatalogFixture)
        server.requests = []
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(certificate, private)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f"https://127.0.0.1:{server.server_port}"
        with patch.object(core, "RESOURCE", self.resources):
            service = core.Service(origin, game_id="ce2")
        lease = MapPublicTrust.create(service, self.run_dir())
        self.addCleanup(lease.discard)
        descriptor = json.loads((lease.run / DESCRIPTOR_NAME).read_bytes())
        self.assertEqual(set(descriptor), {"schema", "game_id", "origin", "trusted_ca_der"})
        self.assertEqual(descriptor["origin"], origin)
        self.assertEqual([b64decode(value) for value in descriptor["trusted_ca_der"]],
                         [ca.public_bytes(serialization.Encoding.DER)])
        independent = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        independent.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(b64decode(descriptor["trusted_ca_der"][0])))
        opener = build_opener(core.NoRedirect(), HTTPSHandler(context=independent))
        route = "/ce2/v1/games/ce2/maps"
        with opener.open(descriptor["origin"] + route, timeout=5) as response:
            self.assertEqual(response.read(), b"{}")
        self.assertEqual(server.requests, [(route, None, None)])
        with self.assertRaises(URLError):
            opener.open(origin.replace("127.0.0.1", "localhost") + route, timeout=5)

    def abandoned_run(self):
        run = self.run_dir()
        command = ("from pathlib import Path; import sys; from core import Service; "
                   "from map_public_trust import MapPublicTrust; "
                   "MapPublicTrust.create(Service('https://maps.fixture.invalid',game_id='ce2'),Path(sys.argv[1]))")
        subprocess.run([sys.executable, "-B", "-c", command, str(run)], check=True,
                       creationflags=0x08000000, timeout=10)
        return MapPublicTrust(run, json.loads((run / OWNER_NAME).read_bytes()))

    def fixture_game(self, trust_path):
        finish = self.root / (uuid4().hex + ".finish")
        command = ("from pathlib import Path\nimport sys,time\n"
                   "finish=Path(sys.argv[1])\ndeadline=time.monotonic()+15\n"
                   "while not finish.exists() and time.monotonic()<deadline:\n time.sleep(.03)")
        process = subprocess.Popen([sys.executable, "-B", "-c", command, str(finish), TRUST_ARGUMENT, str(trust_path)],
                                   creationflags=0x08000000)

        def close():
            finish.touch()
            process.wait(timeout=16)

        self.addCleanup(close)
        return process, close

    def test_actual_birth_identity_and_stale_cleanup(self):
        lease = self.abandoned_run()
        descriptor = lease.run / DESCRIPTOR_NAME
        wrong, _ = self.fixture_game(self.root / "other.json")
        lease.note_game([wrong.pid])
        self.assertIsNone(lease.owner["game"])
        game, stop_game = self.fixture_game(descriptor)
        lease.note_game([game.pid])
        self.assertEqual(lease.owner["game"]["pid"], game.pid)
        self.assertTrue(descriptor.exists())
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [game.pid], pending_timeout=90), 0)
        # Even an empty process-name snapshot cannot override the recorded live birth identity.
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90), 0)
        stop_game()
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90), 1)
        self.assertFalse(descriptor.exists())
        self.assertFalse((lease.run / OWNER_NAME).exists())

    def test_abandoned_wait_live_manager_tamper_and_game_side_cleanup(self):
        pending = self.abandoned_run()
        now = pending.owner["started_at"]
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90, now=now + 89), 0)
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90, now=now + 91), 1)
        live = MapPublicTrust.create(self.service, self.run_dir())
        self.addCleanup(live.discard)
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90, now=now + 1000), 0)
        prior = self.abandoned_run()
        # Normal game shutdown can remove the public descriptor first.
        (prior.run / DESCRIPTOR_NAME).unlink()
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90,
                                                now=prior.owner["started_at"] + 91), 1)
        self.assertFalse((prior.run / OWNER_NAME).exists())
        tampered = self.abandoned_run()
        (tampered.run / DESCRIPTOR_NAME).write_text("fixture replacement", encoding="utf-8")
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90,
                                                now=tampered.owner["started_at"] + 91), 0)
        self.assertEqual((tampered.run / DESCRIPTOR_NAME).read_text("utf-8"), "fixture replacement")
        self.assertEqual(reap_stale_public_trust(self.root, Mock(side_effect=RuntimeError("unknown")),
                                                pending_timeout=90), 0)

    def test_stale_reparse_run_is_preserved(self):
        from path_compat import _WinAPI, _make_junction

        lease = self.abandoned_run()
        target = self.root / "junction-target"
        target.mkdir()
        descriptor = (lease.run / DESCRIPTOR_NAME).read_bytes()
        (target / DESCRIPTOR_NAME).write_bytes(descriptor)
        (target / OWNER_NAME).write_bytes((lease.run / OWNER_NAME).read_bytes())
        junction = self.run_dir()
        api = _WinAPI()
        _make_junction(api, junction, target)
        # Native RemoveDirectoryW only unlinks this exact test junction.
        self.addCleanup(lambda: api.check(api.kernel.RemoveDirectoryW(str(junction))))
        self.assertTrue(junction.samefile(target))
        self.assertEqual(reap_stale_public_trust(self.root, lambda: [], pending_timeout=90,
                                                now=lease.owner["started_at"] + 91), 1)
        self.assertTrue(junction.samefile(target))
        self.assertEqual((target / DESCRIPTOR_NAME).read_bytes(), descriptor)
        self.assertTrue((target / OWNER_NAME).is_file())

    def test_normal_manager_launch_and_close_keep_the_public_descriptor(self):
        from manager import Manager
        maps = {"id": "cn.ziqi.ce2.maps", "version": "1.0.0"}
        app = SimpleNamespace(game_activity=lambda *_: "idle", locate_game=lambda: (Path("steam.exe"), self.root),
                              store=SimpleNamespace(resolve=lambda: [(maps, self.root / "fixture.zip")]),
                              service=self.service, accounts=None, events=Mock(), preferences={"automatic_diagnostics": False},
                              set_game_identity=lambda _: None, installed_game_hash=None, installed_game_build="fixture",
                              state=Mock(), refresh=Mock(), stop_agent=Mock(), stop_map_bridge=Mock(),
                              save_recent_diagnostics=Mock(), save_window_layout=Mock(), root=Mock(), sync=None,
                              session=None, agent=None, map_bridge=None)
        with patch.multiple("manager", ROOT=self.root, ACTIVE_GAME="ce2"), patch("manager.game_pids", return_value=[]), \
                patch("manager.stage"), patch("manager.bootstrap"), patch("manager.game_identity", return_value=(None, "")), \
                patch("manager.MapBridge"), patch("manager.Journal"), patch("core.game_pids", return_value=[]), \
                patch("core.loader_session_path", side_effect=lambda path: path), \
                patch("core.subprocess.Popen", return_value=SimpleNamespace()) as spawn:
            Manager.launch(app)
            lease = app.session["map_public_trust"]
            self.assertIsNotNone(lease)
            command = spawn.call_args.args[0]
            self.assertEqual(command[command.index(TRUST_ARGUMENT) + 1], str(lease.run / DESCRIPTOR_NAME))
            self.assertEqual(command[command.index("--ce2-run") + 1], str(lease.run))
        game, stop_game = self.fixture_game(lease.run / DESCRIPTOR_NAME)
        app.game_activity = lambda *_: "running"
        with patch("manager.game_pids", return_value=[game.pid]):
            Manager.close(app)
        self.assertTrue((lease.run / DESCRIPTOR_NAME).exists())
        self.assertEqual(lease.owner["game"]["pid"], game.pid)
        stop_game()
        app.session["game_started"] = 1
        with patch("manager.cleanup_alias"):
            Manager.game_exited(app, app.session, 0)
        self.assertFalse((lease.run / DESCRIPTOR_NAME).exists())
        self.assertFalse((lease.run / OWNER_NAME).exists())

    def test_manager_respects_maps_selection_and_failed_launch_cleanup(self):
        from manager import Manager

        for ident, vanilla, selected, fail in (
            ("ce2", False, False, False),
            ("ce2", True, True, False),
            ("rivals", False, True, False),
            ("ce2", False, True, True),
        ):
            meta = {"id": "cn.ziqi.ce2.maps" if selected else "fixture.other", "version": "1.0.0"}
            app = SimpleNamespace(game_activity=lambda *_: "idle", locate_game=lambda: (Path("steam.exe"), self.root),
                                  store=SimpleNamespace(resolve=lambda: [(meta, self.root / "fixture.zip")]),
                                  service=self.service, accounts=None, events=Mock(), preferences={"automatic_diagnostics": False},
                                  set_game_identity=lambda _: None, installed_game_hash=None, installed_game_build="fixture",
                                  state=Mock(), refresh=Mock(), stop_agent=Mock(), stop_map_bridge=Mock(),
                                  capture_path_failure=Mock(), flush_auto=Mock(), session=None, agent=None, map_bridge=None)
            with self.subTest(game=ident, vanilla=vanilla, selected=selected, fail=fail), \
                    patch.multiple("manager", ROOT=self.root, ACTIVE_GAME=ident), patch("manager.game_pids", return_value=[]), \
                    patch("manager.stage"), patch("manager.bootstrap"), patch("manager.game_identity", return_value=(None, "")), \
                    patch("manager.MapBridge"), patch("manager.Journal"), patch("manager.launch_game") as start:
                if fail:
                    start.side_effect = OSError("fixture Steam launch failed")
                    with self.assertRaises(OSError):
                        Manager.launch(app, vanilla)
                    self.assertTrue(start.call_args.kwargs["map_public_trust"])
                    run = start.call_args.args[2]
                else:
                    Manager.launch(app, vanilla)
                    self.assertFalse(start.call_args.kwargs["map_public_trust"])
                    run = app.session["directory"]
                self.assertFalse((run / DESCRIPTOR_NAME).exists())
                self.assertFalse((run / OWNER_NAME).exists())

    def test_cancelled_steam_wait_preserves_late_start_descriptor(self):
        from manager import Manager
        lease = MapPublicTrust.create(self.service, self.run_dir())
        self.addCleanup(lease.discard)
        session = {"map_public_trust": lease, "directory": lease.run}
        app = SimpleNamespace(session=session, stop_agent=Mock(), stop_map_bridge=Mock(),
                              save_recent_diagnostics=Mock(), state=Mock(), refresh=Mock())
        with patch("manager.cleanup_alias") as cleanup:
            Manager.game_exited(app, session, None, cancelled=True)
        self.assertTrue((lease.run / DESCRIPTOR_NAME).is_file())
        self.assertTrue((lease.run / OWNER_NAME).is_file())
        cleanup.assert_not_called()

    def test_unobserved_steam_timeout_also_preserves_late_start_descriptor(self):
        from manager import Manager
        lease = MapPublicTrust.create(self.service, self.run_dir())
        self.addCleanup(lease.discard)
        session = {"map_public_trust": lease, "directory": lease.run, "game_started": None}
        app = SimpleNamespace(session=session, stop_agent=Mock(), stop_map_bridge=Mock(),
                              save_recent_diagnostics=Mock(), state=Mock(), refresh=Mock(), journal=Mock())
        with patch("manager.cleanup_alias") as cleanup:
            Manager.game_exited(app, session, None)
        self.assertTrue((lease.run / DESCRIPTOR_NAME).is_file())
        self.assertTrue((lease.run / OWNER_NAME).is_file())
        cleanup.assert_not_called()
        app.journal.record.assert_called_once_with("launch_failed")

    def test_launch_parameter_is_absent_for_other_launch_modes(self):
        run = self.run_dir()
        lease = MapPublicTrust.create(self.service, run)
        self.addCleanup(lease.discard)
        for ident in ("ce2", "rivals"):
            with patch.multiple(core, ACTIVE_GAME=ident, APP_ID=GAMES[ident].steam_app_id), \
                    patch("core.game_pids", return_value=[]), patch("core.loader_session_path", side_effect=lambda path: path), \
                    patch("core.subprocess.Popen", return_value=SimpleNamespace()) as spawn:
                core.launch_game(Path("steam.exe"), self.root, run, managed=False)
                self.assertNotIn(TRUST_ARGUMENT, spawn.call_args.args[0])
                core.launch_game(Path("steam.exe"), self.root, run, managed=True)
                self.assertNotIn(TRUST_ARGUMENT, spawn.call_args.args[0])
                with self.assertRaises(ValueError):
                    core.launch_game(Path("steam.exe"), self.root, run, managed=False, map_public_trust=True)
                if ident == "rivals":
                    with self.assertRaises(ValueError):
                        core.launch_game(Path("steam.exe"), self.root, run, managed=True, map_public_trust=True)


if __name__ == "__main__":
    unittest.main()
