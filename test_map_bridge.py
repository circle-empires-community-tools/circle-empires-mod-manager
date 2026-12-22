"""Exercise the manager's real HTTP loopback and exact account authorization."""
from hashlib import sha256
from contextlib import contextmanager
from http.client import HTTPConnection, IncompleteRead, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone, timedelta
from ipaddress import ip_address
import json
from pathlib import Path
import socket
import ssl
import threading
import time
import unittest

from account_client import AccountClient, AccountError, _account
from core import Service, NoRedirect, read_json
from urllib.request import HTTPSHandler, build_opener
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from dev_paths import temporary_directory
from map_bridge import (BINDING_HEADER, CHUNK, FIXED_UPLOAD_DRAIN_LIMIT, LOCAL_PREFIX,
                        RANDOM_UPLOAD_DRAIN_LIMIT, REMOTE_PREFIX, UPLOAD_DRAIN_SECONDS, MapBridge, _Handler)


DATA = b"fixed-map-fixture" * 10000
SHA = sha256(DATA).hexdigest()
ACCOUNT = {"account_id": "test", "name": "test", "role": "developer", "authors": ["Test"]}
CURRENT_GENERATION = object()


class Fixture(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, status, value, *, binary=False):
        raw = value if binary else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream" if binary else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Set-Cookie", "private=secret")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def dispatch(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.binding_headers.extend(self.headers.get_all(BINDING_HEADER, []))
        self.server.expect_headers.extend(self.headers.get_all("Expect", []))
        self.server.calls.append((self.command, self.path, self.headers.get("Authorization"),
                                  self.headers.get("X-CE2-Map-SHA256"), raw))
        if self.path == "/ce2/v1/accounts/map-author":
            if self.server.author_wait:
                self.server.entered.set()
                self.server.author_wait.wait(5)
            if self.server.author_status_missing:
                self.reply(404, {"error": "not_found"})
            elif self.command == "POST":
                self.reply(200, self.server.enrollment)
            else:
                self.reply(200, {"map_author": self.server.author, "password_set": self.server.password_set})
        elif self.server.error is not None:
            status, value = self.server.error
            if self.server.wait:
                self.server.entered.set()
                self.server.wait.wait(5)
            self.reply(status, value)
        elif self.server.success_override is not None:
            status = 201 if self.path.endswith("/upload") else 200
            self.reply(status, self.server.success_override)
        elif "/package/" in self.path:
            if self.server.package_wait and self.command == "GET":
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(self.server.package)))
                self.end_headers()
                self.wfile.write(self.server.package[:65536])
                self.wfile.flush()
                self.server.entered.set()
                self.server.package_wait.wait(5)
                try:
                    self.wfile.write(self.server.package[65536:])
                except OSError:
                    pass
            else:
                self.reply(200, self.server.package, binary=True)
        elif self.path.endswith("/upload"):
            self.reply(503, {"error": "map_format_unavailable"})
        elif self.path.endswith("/subscriptions"):
            self.reply(200, {"subscriptions": [{"game_id": "ce2", "map_id": "fixture", "subscribed": True,
                                               "owner_account_id": "private"}]})
        else:
            self.reply(200, {"game_id": "ce2", "map_id": "fixture", "sha256": SHA,
                             "actor_name": "private", "owner_account_id": "private", "session_token": "private",
                             "description": "Map description"})

    do_GET = do_HEAD = do_POST = do_PATCH = dispatch


class MapBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="map-bridge-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        self.upstream.daemon_threads = True
        self.upstream.calls = []
        self.upstream.binding_headers = []
        self.upstream.expect_headers = []
        self.upstream.author = True
        self.upstream.password_set = True
        self.upstream.author_status_missing = False
        self.upstream.author_wait = None
        self.upstream.package = DATA
        self.upstream.error = self.upstream.wait = None
        self.upstream.package_wait = None
        self.upstream.success_override = None
        self.upstream.entered = threading.Event()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic map fixture")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False)
                .sign(key, hashes.SHA256()))
        certificate, private = self.root / "fixture-cert.pem", self.root / "fixture-key.pem"
        certificate.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(certificate, private)
        self.upstream.socket = tls.wrap_socket(self.upstream.socket, server_side=True)
        self.thread = threading.Thread(target=self.upstream.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.upstream.server_close)
        self.addCleanup(self.upstream.shutdown)
        self.service = Service("https://127.0.0.1:" + str(self.upstream.server_port), game_id="ce2")
        self.service.opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context(cafile=certificate)))
        self.accounts = AccountClient(self.service, self.root)
        self.accounts._save_session(self.session())
        self.opened = threading.Event()
        self.bridge = MapBridge(self.service, self.accounts, self.root, self.opened.set)
        self.bridge.start()
        self.addCleanup(self.bridge.close)

    def session(self, token="a", account=None):
        return {"account": dict(account or ACCOUNT), "session_token": token * 64, "expires_at": time.time() + 3600}

    def request(self, method, suffix, data=None, *, headers=None, token=None, prefix=LOCAL_PREFIX,
                generation=CURRENT_GENERATION):
        conn = HTTPConnection(self.bridge.host, timeout=5)
        auth = "Bearer " + (self.bridge.token if token is None else token)
        request_headers = {"Authorization": auth, **(headers or {})}
        if method in ("POST", "PATCH") and suffix != "/account/open":
            if generation is CURRENT_GENERATION:
                binding = self.bridge._binding
                generation = binding.generation if binding else None
            if generation is not None:
                request_headers[BINDING_HEADER] = generation
        try:
            conn.request(method, prefix + suffix, body=data, headers=request_headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, dict(response.headers), raw
        finally:
            conn.close()

    def result(self, method, suffix, data=None, *, generation=CURRENT_GENERATION):
        return self.request(method, suffix, json.dumps(data).encode() if data is not None else None,
                            headers={"Content-Type": "application/json"} if data is not None else None,
                            generation=generation)

    @contextmanager
    def expect_upload(self, suffix, generation, *, token=None, length=len(DATA), extra_headers=(),
                      expect="100-continue"):
        # Deliberately send headers only until the proxy has actually emitted
        # the interim or final HTTP response. HTTPConnection skips interim 100.
        headers = [("Host", self.bridge.host), ("Authorization", "Bearer " + (token or self.bridge.token)),
                   ("Content-Type", "application/octet-stream"), ("Content-Length", str(length)),
                   ("Expect", expect), ("Connection", "close")]
        if generation is not None:
            headers.append((BINDING_HEADER, generation))
        headers.extend(extra_headers)
        head = f"POST {LOCAL_PREFIX}{suffix} HTTP/1.1\r\n"
        head += "".join(f"{name}: {value}\r\n" for name, value in headers) + "\r\n"
        with socket.create_connection(self.bridge.server.server_address, timeout=5) as connection:
            with connection.makefile("rb") as stream:
                def response():
                    line = stream.readline().decode("ascii")
                    self.assertTrue(line.startswith("HTTP/1.1 "), line)
                    status = int(line.split()[1])
                    fields = {}
                    while True:
                        line = stream.readline().decode("ascii")
                        if line == "\r\n":
                            break
                        self.assertTrue(line)
                        name, value = line.split(":", 1)
                        fields[name.lower()] = value.strip()
                    length = int(fields.get("content-length", "0"))
                    raw = stream.read(length)
                    return status, json.loads(raw) if raw else None

                connection.sendall(head.encode("ascii"))
                yield connection, response

    def test_public_and_descriptor(self):
        self.assertEqual(read_json(self.bridge.descriptor), {"schema": 1, "game_id": "ce2",
                         "url": "http://" + self.bridge.host, "token": self.bridge.token})
        status, headers, raw = self.request("GET", "?q=abc&limit=10")
        self.assertEqual(status, 200)
        self.assertEqual(self.upstream.calls[-1][:3], ("GET", REMOTE_PREFIX + "?q=abc&limit=10", None))
        self.assertEqual(set(json.loads(raw)), {"game_id", "map_id", "sha256", "description"})
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn("a"*64, self.bridge.descriptor.read_text())
        self.assertEqual(self.result("POST", "/account/open", {})[0], 202)
        self.assertTrue(self.opened.is_set())

    def test_no_upstream_for_invalid_local_requests(self):
        for method, path, data in [
            ("GET", "/author/works/../versions", None),
            ("GET", "/author/works/a%2fb", None),
            ("GET", "?limit=1&limit=2", None),
            ("GET", "/subscriptions?q=a", None),
            ("GET", "/admin/works/fixture", None),
            ("GET", "/ce2/v1/accounts/me", None),
            ("POST", "/account/open", {"account_id": "another"}),
            ("POST", "/subscriptions", {"map_id": "fixture", "expected_revision": 0,
                                       "subscribed": True, "account_id": "another"}),
        ]:
            with self.subTest(method=method, path=path):
                self.assertGreaterEqual(self.result(method, path, data)[0], 400)
        self.assertEqual(self.request("GET", "", token="bad")[0], 403)
        self.assertEqual(self.request("GET", "", headers={"Origin": "null"})[0], 403)
        self.assertEqual(self.request("GET", "", headers={"Cookie": "x=1"})[0], 403)
        self.assertEqual(self.request("GET", "", headers={"Host": "other"})[0], 403)
        connection = HTTPConnection(self.bridge.host)
        connection.putrequest("GET", LOCAL_PREFIX)
        connection.putheader("Authorization", "Bearer " + self.bridge.token)
        connection.putheader("Authorization", "Bearer " + self.bridge.token)
        connection.endheaders()
        self.assertEqual(connection.getresponse().status, 403)
        connection.close()
        self.assertEqual(self.upstream.calls, [])

    def test_private_operations_and_identity_rebind(self):
        status = json.loads(self.result("GET", "/status")[2])
        self.assertRegex(status.pop("binding_generation"), r"^[0-9a-f]{32}$")
        self.assertEqual(status, {"game_id": "ce2", "signed_in": True, "map_author": True,
                                  "password_set": True, "password_change_required": False, "account_name": "test",
                                  "upload_expect_continue": True})
        result = self.result("GET", "/subscriptions")
        self.assertEqual(result[0], 200)
        self.assertNotIn("owner_account_id", result[2].decode())
        self.assertEqual(self.upstream.calls[-1][2], "Bearer " + "a" * 64)
        self.assertEqual(self.result("GET", "/author/works/fixture")[0], 200)
        self.assertEqual(self.result("PATCH", "/author/works/fixture", {"expected_revision": 0, "listed": False})[0], 200)
        other = AccountClient(self.service, self.root)
        other._save_session(self.session("b"))
        call_count = len(self.upstream.calls)
        self.assertEqual(self.result("GET", "/subscriptions")[0], 401)
        unbound = json.loads(self.result("GET", "/status")[2])
        self.assertFalse(unbound["signed_in"])
        self.assertNotIn("binding_generation", unbound)
        self.assertEqual(len(self.upstream.calls), call_count)
        account, headers = self.accounts.authorization_for(self.service)
        self.assertTrue(self.bridge.bind(expected_headers=headers, account_id=account["account_id"]))
        self.assertEqual(self.result("GET", "/subscriptions")[0], 200)
        self.assertEqual(self.upstream.calls[-1][2], "Bearer " + "b" * 64)
        self.accounts.forget()
        self.assertEqual(self.result("GET", "/subscriptions")[0], 401)
        self.assertEqual(self.result("GET", "")[0], 200)
        self.assertIsNone(self.upstream.calls[-1][2])

    def test_binding_generation_rejects_stale_and_missing_writes(self):
        status_a = json.loads(self.result("GET", "/status")[2])
        generation_a = status_a["binding_generation"]
        self.assertEqual(status_a["account_name"], "test")
        subscription = {"map_id": "fixture", "expected_revision": 0, "subscribed": True}
        other = AccountClient(self.service, self.root)
        other._save_session(self.session("b", {**ACCOUNT, "account_id": "second", "name": "Second"}))

        def rejected(method, suffix, payload, generation):
            before = len(self.upstream.calls)
            status, _, raw = self.result(method, suffix, payload, generation=generation)
            self.assertEqual((status, json.loads(raw)), (401, {"error": "session_changed"}))
            self.assertEqual(len(self.upstream.calls), before)

        rejected("POST", "/subscriptions", subscription, generation_a)
        account, headers = self.accounts.authorization_for(self.service)
        self.assertTrue(self.bridge.bind(expected_headers=headers, account_id=account["account_id"]))
        status_b = json.loads(self.result("GET", "/status")[2])
        generation_b = status_b["binding_generation"]
        self.assertEqual(status_b["account_name"], "Second")
        self.assertNotEqual(generation_a, generation_b)
        for namespace in ("", "/random-templates"):
            for generation in (generation_a, None, "invalid", generation_b + ", " + generation_b):
                rejected("POST", namespace + "/subscriptions", subscription, generation)
            rejected("PATCH", namespace + "/author/works/fixture", {"expected_revision": 0, "listed": False}, generation_a)
            rejected("POST", namespace + "/works/fixture/report", {"reason": "other"}, generation_a)
            status, _, raw = self.request("POST", namespace + "/upload", DATA,
                                          headers={"Content-Type": "application/octet-stream"}, generation=generation_a)
            self.assertEqual((status, json.loads(raw)), (401, {"error": "session_changed"}))
        before = len(self.upstream.calls)
        raw = json.dumps(subscription).encode()
        with_duplicate = HTTPConnection(self.bridge.host, timeout=5)
        try:
            with_duplicate.putrequest("POST", LOCAL_PREFIX + "/subscriptions")
            with_duplicate.putheader("Authorization", "Bearer " + self.bridge.token)
            with_duplicate.putheader("Content-Type", "application/json")
            with_duplicate.putheader("Content-Length", str(len(raw)))
            with_duplicate.putheader(BINDING_HEADER, generation_b)
            with_duplicate.putheader(BINDING_HEADER, generation_b)
            with_duplicate.endheaders(raw)
            response = with_duplicate.getresponse()
            self.assertEqual((response.status, json.loads(response.read())), (401, {"error": "session_changed"}))
        finally:
            with_duplicate.close()
        self.assertEqual(len(self.upstream.calls), before)
        self.assertEqual(self.result("POST", "/subscriptions", subscription, generation=generation_b)[0], 200)
        self.assertEqual(self.upstream.calls[-1][2], "Bearer " + "b" * 64)
        self.assertEqual(self.upstream.binding_headers, [])
        self.assertEqual(self.result("GET", "/subscriptions", generation=None)[0], 200)
        self.assertTrue(self.bridge.bind())
        generation_b2 = json.loads(self.result("GET", "/status")[2])["binding_generation"]
        self.assertNotEqual(generation_b, generation_b2)
        rejected("POST", "/subscriptions", subscription, generation_b)
        self.assertEqual(self.result("POST", "/subscriptions", subscription, generation=generation_b2)[0], 200)
        self.accounts.forget()
        self.assertFalse(self.bridge.bind())
        self.assertNotIn("binding_generation", json.loads(self.result("GET", "/status")[2]))
        rejected("POST", "/subscriptions", subscription, generation_b2)
        self.assertEqual(self.result("GET", "")[0], 200)

    def test_upload_expect_rejections_arrive_before_body(self):
        generation_a = json.loads(self.result("GET", "/status")[2])["binding_generation"]
        account_b = {**ACCOUNT, "account_id": "second", "name": "Second"}
        self.accounts._save_session(self.session("b", account_b))
        self.assertTrue(self.bridge.bind())
        status_b = json.loads(self.result("GET", "/status")[2])
        self.assertIs(status_b["upload_expect_continue"], True)
        generation_b = status_b["binding_generation"]
        before = len(self.upstream.calls)
        for prefix in ("", "/random-templates"):
            cases = [
                (generation_a, {}, (401, "session_changed")),
                (None, {}, (401, "session_changed")),
                (generation_b, {"extra_headers": [(BINDING_HEADER, generation_b)]}, (401, "session_changed")),
                (generation_b, {"token": "wrong"}, (403, "map_token_invalid")),
                (generation_b, {"length": 0}, (411, "map_request_invalid")),
                (generation_b, {"length": 2**31}, (413, "map_request_too_large")),
                (generation_b, {"extra_headers": [("X-CE2-Map-SHA256", "bad")]}, (400, "invalid_map_sha256")),
                (generation_b, {"extra_headers": [("Expect", "100-continue")]}, (417, "map_request_invalid")),
                (generation_b, {"expect": "other"}, (417, "map_request_invalid")),
            ]
            for generation, options, (status, error) in cases:
                with self.subTest(prefix=prefix, error=error, options=options):
                    with self.expect_upload(prefix + "/upload", generation, **options) as (_, response):
                        self.assertEqual(response(), (status, {"error": error}))
        with self.expect_upload("/subscriptions", generation_b) as (_, response):
            self.assertEqual(response(), (417, {"error": "map_request_invalid"}))
        self.assertEqual(len(self.upstream.calls), before)

        self.upstream.author = False
        for prefix in ("", "/random-templates"):
            with self.expect_upload(prefix + "/upload", generation_b) as (_, response):
                self.assertEqual(response(), (403, {"error": "map_author_required"}))
        self.assertTrue(all(call[:2] == ("GET", "/ce2/v1/accounts/map-author")
                            for call in self.upstream.calls[before:]))
        self.accounts.forget()
        self.assertFalse(self.bridge.bind())
        status = json.loads(self.result("GET", "/status")[2])
        self.assertIs(status["upload_expect_continue"], True)
        self.assertNotIn("binding_generation", status)
        with self.expect_upload("/random-templates/upload", None) as (_, response):
            self.assertEqual(response(), (401, {"error": "session_changed"}))

    def test_upload_expect_success_and_same_binding_transfer(self):
        status = json.loads(self.result("GET", "/status")[2])
        generation = status["binding_generation"]
        self.assertIs(status["upload_expect_continue"], True)
        for namespace in ("", "/random-templates"):
            record = self.random_record() if namespace else {
                "game_id": "ce2", "map_id": "fixture", "sha256": SHA, "version": "0.1.0"}
            if namespace:
                record["native_check"] = {"scope": "unknown_runtime_catalog", "runtime_validation_required": True,
                                          "checked_document": "embedded_fixed_base", "requirements": []}
            self.upstream.success_override = record
            before = len(self.upstream.calls)
            with self.expect_upload(namespace + "/upload", generation, extra_headers=[("X-CE2-Map-SHA256", SHA)]) as (connection, response):
                self.assertEqual(response(), (100, None))
                self.assertEqual(self.upstream.calls[before][:3],
                                 ("GET", "/ce2/v1/accounts/map-author", "Bearer " + "a" * 64))
                connection.sendall(DATA)
                self.assertEqual(response(), (201, record))
            self.assertEqual(self.upstream.calls[-1], ("POST", REMOTE_PREFIX + namespace + "/upload",
                                                      "Bearer " + "a" * 64, SHA, DATA))
        self.assertEqual(self.upstream.binding_headers, [])
        self.assertEqual(self.upstream.expect_headers, [])

    def test_delayed_upload_rejection_preserves_final_error_with_late_body(self):
        generation = json.loads(self.result("GET", "/status")[2])["binding_generation"]
        self.upstream.author = False
        for namespace, length in (("", FIXED_UPLOAD_DRAIN_LIMIT), ("/random-templates", 5_592_887)):
            with self.subTest(namespace=namespace, length=length):
                self.upstream.entered.clear()
                self.upstream.author_wait = threading.Event()
                self.addCleanup(self.upstream.author_wait.set)
                before = len(self.upstream.calls)
                first_chunk_sent = threading.Event()
                sender_errors = []
                sent = []
                with self.expect_upload(namespace + "/upload", generation, length=length) as (connection, response):
                    def send_late_body():
                        try:
                            first = b"x" * CHUNK
                            connection.sendall(first)
                            first_chunk_sent.set()
                            remaining = length - len(first)
                            while remaining:
                                block = first[:min(remaining, len(first))]
                                connection.sendall(block)
                                remaining -= len(block)
                            sent.append(length)
                        except OSError as error:
                            sender_errors.append(str(error))

                    self.assertTrue(self.upstream.entered.wait(5))
                    sender = threading.Thread(target=send_late_body)
                    sender.start()
                    try:
                        self.assertTrue(first_chunk_sent.wait(3))
                        self.upstream.author_wait.set()
                        self.assertEqual(response(), (403, {"error": "map_author_required"}))
                        sender.join(5)
                        self.assertFalse(sender.is_alive())
                        self.assertEqual(sender_errors, [])
                        self.assertEqual(sent, [length])
                        self.assertEqual(connection.recv(1), b"")
                    finally:
                        self.upstream.author_wait.set()
                        sender.join(5)
                self.assertEqual(self.upstream.calls[before:], [
                    ("GET", "/ce2/v1/accounts/map-author", "Bearer " + "a" * 64, None, b"")])

    def test_rejected_upload_drain_bounds_and_deadline(self):
        # Check the actual transport helper with a deliberately controlled clock
        # and buffered-reader substitute; response flush and half-close precede reads.
        from unittest.mock import Mock, patch, call
        handler = object.__new__(_Handler)
        handler.responded = False
        handler.send_json = Mock()
        handler.wfile = Mock()
        handler.connection = Mock()
        handler.rfile = Mock()
        events = Mock()
        events.attach_mock(handler.send_json, "send_json")
        events.attach_mock(handler.wfile, "wfile")
        events.attach_mock(handler.connection, "connection")
        events.attach_mock(handler.rfile, "rfile")
        handler.rfile.read1.side_effect = [b"x" * CHUNK, b"xy"]
        with patch("map_bridge.time.monotonic", side_effect=[10, 10.25, 10.5]):
            handler._reject(401, "session_changed", CHUNK + 2)
        self.assertEqual(events.mock_calls, [call.send_json(401, {"error": "session_changed"}),
            call.wfile.flush(), call.connection.shutdown(socket.SHUT_WR),
            call.connection.settimeout(UPLOAD_DRAIN_SECONDS - 0.25), call.rfile.read1(CHUNK),
            call.connection.settimeout(UPLOAD_DRAIN_SECONDS - 0.5), call.rfile.read1(2)])
        events.reset_mock()
        handler.rfile.read1.side_effect = [b"x"]
        with patch("map_bridge.time.monotonic", side_effect=[10, 11.75, 12.01]):
            handler._reject(401, "session_changed", CHUNK)
        self.assertEqual(handler.rfile.read1.call_count, 1)
        self.assertEqual(handler.connection.settimeout.call_args.args, (0.25,))
        events.reset_mock()
        handler.rfile.read1.side_effect = [b""]
        with patch("map_bridge.time.monotonic", side_effect=[10, 10.5]):
            handler._reject(401, "session_changed", CHUNK)
        self.assertEqual(handler.rfile.read1.call_count, 1)
        events.reset_mock()
        handler._reject(401, "session_changed", 0)
        self.assertEqual(events.mock_calls, [call.send_json(401, {"error": "session_changed"})])

    def test_expect_oversized_declaration_does_not_enable_discard(self):
        from unittest.mock import patch
        generation = json.loads(self.result("GET", "/status")[2])["binding_generation"]
        for namespace, cap in (("", FIXED_UPLOAD_DRAIN_LIMIT), ("/random-templates", RANDOM_UPLOAD_DRAIN_LIMIT)):
            with self.subTest(namespace=namespace):
                with patch.object(_Handler, "_reject", autospec=True, side_effect=_Handler._reject) as rejected:
                    # Stay within the established generic transport bound; only
                    # the graceful-close allowance must be zero above the format cap.
                    with self.expect_upload(namespace + "/upload", "invalid", length=cap + 1) as (_, response):
                        self.assertEqual(response(), (401, {"error": "session_changed"}))
                    self.assertEqual(rejected.call_args.args[1:], (401, "session_changed", 0))

    def test_author_gate_and_enrollment(self):
        self.upstream.author = self.upstream.password_set = False
        ordinary = {**ACCOUNT, "role": "ordinary", "authors": []}
        self.accounts._save_session(self.session("b", ordinary))
        self.assertTrue(self.bridge.bind())
        self.assertEqual(self.result("GET", "/subscriptions")[0], 200)
        self.assertEqual(json.loads(self.result("GET", "/author/works/fixture")[2])["error"], "map_author_required")
        self.upstream.enrollment = self.session("c", {**ordinary, "map_author": True})
        _, headers = self.accounts.authorization_for(self.service)
        result = self.accounts.enroll_map_author("new-password", expected_headers=headers, account_id="test")
        self.assertTrue(result["map_author"])
        self.assertEqual(result["account_id"], "test")
        self.assertEqual(self.result("GET", "/subscriptions")[0], 401)
        with self.assertRaises(AccountError):
            self.accounts.enroll_map_author(expected_headers=headers, account_id="test")
        persisted = AccountClient(self.service, self.root)
        self.assertTrue(persisted.current_account["map_author"])
        with self.assertRaises(AccountError):
            _account({**ordinary, "map_author": "true"})

    def test_anonymous_start_and_unavailable_author_service(self):
        self.accounts.forget()
        self.bridge.close()
        directory = self.root / "anonymous"
        directory.mkdir()
        self.bridge = MapBridge(self.service, self.accounts, directory, self.opened.set)
        self.bridge.start()
        self.addCleanup(self.bridge.close)
        self.assertFalse(json.loads(self.result("GET", "/status")[2])["signed_in"])
        self.assertEqual(self.result("GET", "/subscriptions")[0], 401)
        self.assertEqual(self.result("GET", "")[0], 200)
        self.assertIsNone(self.upstream.calls[-1][2])
        self.accounts._save_session(self.session("b"))
        self.assertEqual(self.result("GET", "/subscriptions")[0], 401)
        self.assertTrue(self.bridge.bind())
        self.upstream.author_status_missing = True
        self.assertFalse(json.loads(self.result("GET", "/status")[2])["map_author"])
        self.assertEqual(json.loads(self.result("GET", "/author/works/fixture")[2])["error"],
                         "map_author_unavailable")
        self.assertEqual(self.result("GET", "/subscriptions")[0], 200)

    def test_stale_server_error_and_password_change(self):
        self.upstream.error = (403, {"error": "map_not_owned"})
        self.assertEqual(self.result("GET", "/author/works/fixture")[0], 403)
        self.assertIsNotNone(self.accounts.account)
        self.upstream.error = (403, {"error": "password_change_required"})
        self.upstream.wait = threading.Event()
        received = []

        def waiting():
            try:
                received.append(self.result("GET", "/subscriptions")[0])
            except (RemoteDisconnected, ConnectionResetError, OSError):
                received.append("cancelled")

        worker = threading.Thread(target=waiting)
        worker.start()
        self.assertTrue(self.upstream.entered.wait(5))
        self.accounts._save_session(self.session("b"))
        self.bridge.bind()
        self.upstream.wait.set()
        worker.join(5)
        self.assertIn(received[0], (401, "cancelled"))
        self.assertFalse(self.accounts.current_account.get("password_change_required"))
        self.upstream.wait = None
        self.assertEqual(self.result("GET", "/subscriptions")[0], 403)
        self.assertTrue(self.accounts.current_account["password_change_required"])
        self.assertEqual(AccountClient(self.service, self.root).headers_for(self.service), {})

    def test_generation_preserves_in_flight_write_cancellation(self):
        generation = json.loads(self.result("GET", "/status")[2])["binding_generation"]
        self.upstream.error = (403, {"error": "map_not_owned"})
        payload = {"map_id": "fixture", "expected_revision": 0, "subscribed": True}
        outcomes = []

        def waiting():
            try:
                status, _, raw = self.result("POST", "/subscriptions", payload, generation=generation)
                outcomes.append((status, json.loads(raw)["error"]))
            except (RemoteDisconnected, ConnectionResetError, OSError):
                outcomes.append("cancelled")

        for rebind in (False, True):
            self.upstream.wait = threading.Event()
            self.addCleanup(self.upstream.wait.set)
            self.upstream.entered.clear()
            worker = threading.Thread(target=waiting)
            worker.start()
            try:
                self.assertTrue(self.upstream.entered.wait(5))
                if rebind:
                    self.accounts._save_session(self.session("b", {**ACCOUNT, "account_id": "second", "name": "Second"}))
                    self.assertTrue(self.bridge.bind())
                self.assertEqual(self.upstream.calls[-1][2], "Bearer " + "a" * 64)
            finally:
                self.upstream.wait.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes[0], (403, "map_not_owned"))
        self.assertIn(outcomes[1], ((401, "invalid_session"), "cancelled"))
        self.assertEqual(self.upstream.binding_headers, [])

    def test_upstream_projection_and_error_codes_are_bounded(self):
        self.upstream.success_override = {"total": {"session_token": "synthetic-secret"}}
        self.assertEqual(self.result("GET", "")[0], 502)
        self.upstream.success_override = {"description": "a" * 64}
        self.assertEqual(self.result("GET", "/subscriptions")[0], 502)
        self.upstream.success_override = None
        self.upstream.error = (500, {"error": "internal_secret_identifier"})
        self.assertEqual(json.loads(self.result("GET", "/subscriptions")[2]), {"error": "map_request_failed"})

    def test_service_utc_timestamps_across_map_responses(self):
        # Fixed MapService _now() emits this actual fixture timestamp shape.
        timestamp = "2026-12-22T02:43:02.247579Z"
        record = {"game_id": "ce2", "map_id": "fixture", "version": "1.0.0",
                  "format_version": "1", "kind": "fixed", "game_build": "1.285",
                  "requirements": [], "sha256": SHA, "size": len(DATA),
                  "published_at": timestamp, "created_at": timestamp, "updated_at": timestamp,
                  "author": "fixture", "name": "Map", "description": "",
                  "listed": True, "metadata_revision": 1, "latest_version": "1.0.0",
                  "owner_account_id": "synthetic-private-owner", "actor_name": "synthetic-private-actor"}
        public = {key: value for key, value in record.items()
                  if key not in ("owner_account_id", "actor_name")}
        self.upstream.success_override = {"maps": [record], "total": 1, "offset": 0, "limit": 40}
        status, _, raw = self.result("GET", "")
        self.assertEqual((status, json.loads(raw)["maps"]), (200, [public]))
        self.upstream.success_override = {"versions": [record], "total": 1, "offset": 0, "limit": 40}
        for suffix in ("/works/fixture/versions", "/author/works/fixture/versions"):
            status, _, raw = self.result("GET", suffix)
            self.assertEqual((status, json.loads(raw)["versions"]), (200, [public]))
        self.upstream.success_override = record
        for suffix in ("/works/fixture", "/version/" + SHA, "/author/works/fixture"):
            status, _, raw = self.result("GET", suffix)
            self.assertEqual((status, json.loads(raw)), (200, public))
        status, _, raw = self.result("PATCH", "/author/works/fixture", {"expected_revision": 0, "name": "Map"})
        self.assertEqual((status, json.loads(raw)), (200, public))
        status, _, raw = self.request("POST", "/upload", DATA, headers={
            "X-CE2-Map-SHA256": SHA, "Content-Type": "application/octet-stream"})
        self.assertEqual((status, json.loads(raw)), (201, public))
        self.upstream.error = (409, {"error": "revision_conflict", "current": record})
        status, _, raw = self.result("PATCH", "/author/works/fixture", {"expected_revision": 0, "name": "Map"})
        self.assertEqual((status, json.loads(raw)), (409, {"error": "revision_conflict", "current": public}))

    def test_timestamp_calendar_bounds_and_numeric_compatibility(self):
        # Old local callers already accepted bounded numeric times. Keep that
        # representation while rejecting non-UTC, malformed and nested values.
        valid = (0, 1.25, 2**53 - 1, "2026-12-22T02:43:02Z", "2026-12-22T02:43:02.1+00:00")
        for item in valid:
            self.upstream.success_override = {"published_at": item}
            status, _, raw = self.result("GET", "/version/" + SHA)
            self.assertEqual((status, json.loads(raw)["published_at"]), (200, item))
        invalid = (False, -1, 2**53, None, {"session_token": "synthetic-secret"}, [],
                   "2026-02-30T02:43:02.247579Z", "2026-12-22T24:00:00Z",
                   "2026-12-22T02:43:02.1234567Z", "2026-12-22T02:43:02+08:00",
                   "2026-12-22T02:43:02", "2026-12-22 02:43:02Z", "a" * 64)
        for key in ("published_at", "created_at", "updated_at"):
            for item in invalid:
                with self.subTest(key=key, item=item):
                    self.upstream.success_override = {key: item}
                    status, _, raw = self.result("GET", "/version/" + SHA)
                    self.assertEqual((status, json.loads(raw)), (502, {"error": "map_response_invalid"}))

    def native_upload(self):
        return self.request("POST", "/upload", b"fixture", headers={"Content-Type": "application/octet-stream"})

    @staticmethod
    def random_record():
        return {"game_id": "ce2", "map_id": "fixture", "version": "0.1.0", "latest_version": "0.1.0",
                "kind": "random_template", "format_version": "ce2.random.template.1",
                "sha256": SHA, "size": len(DATA), "requirements": [], "name": "Template"}

    def test_random_status_and_exact_route_allowlist(self):
        prefix = "/random-templates"
        self.upstream.success_override = {"maps": [], "total": 0, "offset": 0, "limit": 1}
        status, _, raw = self.result("GET", prefix + "/status")
        self.assertEqual((status, json.loads(raw)), (200, {"game_id": "ce2", "kind": "random_template",
            "format_version": "ce2.random.template.1", "available": True}))
        self.assertEqual(self.upstream.calls[-1][:3], ("GET", REMOTE_PREFIX + prefix + "?limit=1", None))
        self.upstream.error = (404, {"error": "map_not_found"})
        self.assertEqual(json.loads(self.result("GET", prefix + "/status")[2])["reason"],
                         "random_templates_unavailable")
        self.upstream.error = None
        before = len(self.upstream.calls)
        for method, suffix in (("GET", prefix + "/admin/works/fixture"),
                               ("POST", prefix + "/account/open"),
                               ("GET", prefix + "/status?limit=1"),
                               ("GET", prefix + "//works/fixture"),
                               ("GET", prefix + "/works/a%2Fb"),
                               ("GET", prefix + "/works/../versions"),
                               ("GET", prefix + "/random-templates")):
            payload = {} if method == "POST" else None
            self.assertGreaterEqual(self.result(method, suffix, payload)[0], 400)
        self.assertEqual(len(self.upstream.calls), before)

    def test_random_results_require_correct_type_game_and_identity(self):
        prefix = "/random-templates"
        record = self.random_record()
        for suffix in (prefix + "/works/fixture", prefix + "/version/" + SHA,
                       prefix + "/author/works/fixture"):
            self.upstream.success_override = record
            status, _, raw = self.result("GET", suffix)
            self.assertEqual((status, json.loads(raw)), (200, record))
        self.assertEqual(self.upstream.calls[-1][2], "Bearer " + "a" * 64)
        self.upstream.success_override = {"maps": [record], "total": 1, "offset": 0, "limit": 40}
        self.assertEqual(self.result("GET", prefix)[0], 200)
        self.assertEqual(self.result("GET", "")[0], 502)
        for bad in ({**record, "kind": "fixed"}, {**record, "format_version": "ce2.fixed.1"},
                    {**record, "game_id": "rivals"}, {**record, "map_id": "other"},
                    {**record, "sha256": "0" * 64}, {key: item for key, item in record.items() if key != "kind"}):
            self.upstream.success_override = bad
            route = prefix + ("/version/" + SHA if bad.get("sha256") != SHA else "/works/fixture")
            self.assertEqual(self.result("GET", route)[0], 502)
        subscription = {"game_id": "ce2", "map_id": "fixture", "revision": 1, "subscribed": True,
                        "auto_update": False, "version": "0.1.0", "sha256": SHA}
        self.upstream.success_override = subscription
        requested = {"map_id": "fixture", "expected_revision": 0, "subscribed": True,
                     "auto_update": False, "version": "0.1.0", "sha256": SHA}
        status, _, raw = self.result("POST", prefix + "/subscriptions", requested)
        self.assertEqual((status, json.loads(raw)), (200, subscription))
        self.upstream.error = (409, {"error": "revision_conflict", "current": subscription})
        self.assertEqual(json.loads(self.result("POST", prefix + "/subscriptions", requested)[2])["current"],
                         subscription)

    def test_random_native_upload_projection_and_fixed_boundary(self):
        prefix = "/random-templates"
        record = self.random_record()
        report = {"scope": "unknown_runtime_catalog", "runtime_validation_required": True,
                  "checked_document": "embedded_fixed_base", "requirements": []}
        self.upstream.success_override = {**record, "native_check": report}

        def upload(suffix=prefix + "/upload"):
            return self.request("POST", suffix, DATA, headers={"Content-Type": "application/octet-stream",
                                                              "X-CE2-Map-SHA256": SHA})

        status, _, raw = upload()
        self.assertEqual((status, json.loads(raw)["native_check"]), (201, report))
        self.assertEqual(upload("/upload")[0], 502)
        self.upstream.success_override = {**record, "native_check": {key: item for key, item in report.items()
                                                                    if key != "checked_document"}}
        self.assertEqual(upload()[0], 502)
        self.upstream.success_override = record
        self.assertEqual(upload()[0], 502)
        self.upstream.error = (202, {**record, "native_check": report})
        self.assertEqual(upload()[0], 502)
        error = {"error": "invalid_map_native", "field": "base.objects[0].type_id", "reason": "native_id_key_mismatch"}
        self.upstream.error = (400, error)
        self.assertEqual(json.loads(upload()[2]), error)
        self.assertEqual(upload("/upload")[0], 502)
        self.upstream.error = (400, {**error, "field": "objects[0].type_id"})
        self.assertEqual(upload()[0], 502)
        self.upstream.error = None
        self.upstream.success_override = None
        self.assertEqual(self.result("GET", prefix + "/package/" + SHA)[2], DATA)
        self.assertEqual(self.result("HEAD", prefix + "/package/" + SHA)[1]["Content-Length"], str(len(DATA)))

    def test_native_receipt_upload_only_matches_fixed_service(self):
        base = {"game_id": "ce2", "map_id": "fixture", "sha256": SHA, "requirements": [],
                "version": "0.1.0", "owner_account_id": "synthetic-private"}
        actual = {"scope": "matching_static_catalog",
                  "catalog_sha256": "aee3e060387dc662293039041e95b9f9776333924ff1cabf41005f6dafff0f2c",
                  "runtime_validation_required": True, "unverified": {"preset_keys": 252}, "requirements": []}
        self.upstream.success_override = {**base, "native_check": actual}
        status, _, raw = self.native_upload()
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(raw)["native_check"], actual)
        self.assertNotIn("owner_account_id", json.loads(raw))
        self.upstream.error = (200, self.upstream.success_override)
        status, _, raw = self.native_upload()
        self.assertEqual((status, json.loads(raw)["native_check"]), (200, actual))
        self.upstream.error = None
        self.upstream.success_override = {"maps": [{**base, "requirements": [{"native_check": actual}],
                                                  "native_check": actual}], "native_check": actual}
        self.assertNotIn("native_check", self.result("GET", "")[2].decode())
        requirements = [{"mod_id": "fixture.native.provider", "version_range": ">=1.0.0 <2.0.0",
                         "capability": "fixture.a", "capability_version": 1},
                        {"mod_id": "fixture.native.provider", "version_range": ">=2.0.0",
                         "capability": "fixture.b", "capability_version": 2},
                        {"mod_id": "fixture.other.provider", "version_range": "*",
                         "capability": "fixture.c", "capability_version": 1}]
        statuses = ("published_version_capability_unverified", "no_matching_published_version",
                    "not_available_in_catalog")
        unknown = {"scope": "unknown_runtime_catalog", "runtime_validation_required": True,
                   "requirements": [{**entry, "status": state} for entry, state in zip(requirements, statuses)]}
        self.upstream.success_override = {**base, "requirements": requirements, "native_check": unknown}
        self.assertEqual(json.loads(self.native_upload()[2])["native_check"], unknown)
        self.upstream.success_override = base
        self.assertNotIn("native_check", json.loads(self.native_upload()[2]))

    def test_native_error_specific_field_and_reason_allowlist(self):
        examples = [
            ("objects[0].owner", "native_forced_faction_mismatch"),
            ("geometry.area_id", "unknown_native_id"),
            ("geometry.holders[1].biome_id", "native_id_key_mismatch"),
            ("geometry.circle_size_id", "native_circle_size_mismatch"),
            ("geometry.holders[0].biome_id", "monster_hunt_biome_conflicts_with_full_conquest"),
            ("objects[1].kind", "native_kind_mismatch"),
            ("scenario.starting_resources.base_amounts[7].resource_id", "native_resource_sentinel"),
        ]
        for field, reason in examples:
            value = {"error": "invalid_map_native", "field": field, "reason": reason}
            self.upstream.error = (400, value)
            status, _, raw = self.native_upload()
            self.assertEqual((status, json.loads(raw)), (400, value))
        self.assertEqual(json.loads(self.result("GET", "/subscriptions")[2]), {"error": "map_request_failed"})
        for field, reason in (("objects[0].owner", "unrecognized_reason"),
                              ("objects[1].owner", "native_kind_mismatch"),
                              ("objects[2147483648].owner", "native_forced_faction_mismatch"),
                              ("objects[00].owner", "native_forced_faction_mismatch"),
                              ("C:\\Users\\fixture", "native_forced_faction_mismatch"),
                              ({"session_token": "synthetic-secret"}, "native_forced_faction_mismatch")):
            self.upstream.error = (400, {"error": "invalid_map_native", "field": field, "reason": reason})
            status, _, raw = self.native_upload()
            self.assertEqual((status, json.loads(raw)), (502, {"error": "map_response_invalid"}))

    def test_native_receipt_rejects_unbounded_or_private_fields(self):
        requirement = {"mod_id": "fixture.native.provider", "version_range": "*", "capability": "fixture.a",
                       "capability_version": 1}
        entry = {**requirement, "status": "not_available_in_catalog"}
        check = {"scope": "matching_static_catalog", "catalog_sha256": "a" * 64,
                 "runtime_validation_required": True, "unverified": {"preset_keys": 252}, "requirements": [entry]}
        malformed = [
            {**check, "runtime_validation_required": False},
            {**check, "runtime_validation_required": 1},
            {**check, "scope": "unknown_runtime_catalog"},
            {**check, "catalog_sha256": "unknown"},
            {**check, "unverified": {"preset_keys": True}},
            {**check, "unverified": {"preset_keys": 2**31}},
            {**check, "unverified": {"session_token": 1}},
            {**check, "session_token": "synthetic-secret"},
            {**check, "requirements": [{**entry, "status": "unrecognized"}]},
            {**check, "requirements": [{**entry, "capability_version": True}]},
            {**check, "requirements": [{**entry, "version_range": "https://fixture.invalid"}]},
            {**check, "requirements": [{**entry, "account_id": "synthetic-private"}]},
            {**check, "requirements": [entry, entry]},
            {**check, "requirements": [entry] * 129},
            {**check, "requirements": [{"mod_id": "different.provider", "version_range": "*",
                                       "capability": "fixture.a", "capability_version": 1,
                                       "status": "not_available_in_catalog"}]},
        ]
        for report in malformed:
            self.upstream.success_override = {"game_id": "ce2", "requirements": [requirement], "native_check": report}
            status, _, raw = self.native_upload()
            self.assertEqual((status, json.loads(raw)), (502, {"error": "map_response_invalid"}))
        large = []
        for index in range(128):
            large.append({**requirement, "mod_id": f"fixture.{index:03d}." + "x" * 80,
                          "capability": "a" * 60})
        self.upstream.success_override = {"game_id": "ce2", "requirements": large,
                                          "native_check": {**check, "requirements": [
                                              {**item, "status": "not_available_in_catalog"} for item in large]}}
        self.assertEqual(self.native_upload()[0], 502)

    def test_package_and_upload(self):
        status, headers, raw = self.result("HEAD", "/package/" + SHA)
        self.assertEqual((status, int(headers["Content-Length"]), raw), (200, len(DATA), b""))
        self.assertEqual(self.result("GET", "/package/" + SHA)[2], DATA)
        self.assertEqual(self.result("GET", "/author/package/" + SHA)[2], DATA)
        self.assertEqual(self.upstream.calls[-1][2], "Bearer " + "a" * 64)
        self.upstream.package = b"corrupt"
        with self.assertRaises(IncompleteRead):
            self.result("GET", "/package/" + SHA)
        upload = self.request("POST", "/upload", DATA, headers={
            "X-CE2-Map-SHA256": SHA, "Content-Type": "application/octet-stream"})
        self.assertEqual((upload[0], json.loads(upload[2])["error"]), (503, "map_format_unavailable"))
        self.assertEqual(self.upstream.calls[-1][3:], (SHA, DATA))

    def test_close_and_new_run(self):
        old = self.bridge.token
        self.bridge.close()
        self.assertFalse(self.bridge.descriptor.exists())
        directory = self.root / "new"
        directory.mkdir()
        self.bridge = MapBridge(self.service, self.accounts, directory, self.opened.set)
        self.bridge.start()
        self.addCleanup(self.bridge.close)
        self.assertNotEqual(old, self.bridge.token)
        self.assertEqual(self.request("GET", "", token=old)[0], 403)

    def test_cross_instance_change_interrupts_private_download(self):
        self.upstream.package_wait = threading.Event()
        self.addCleanup(self.upstream.package_wait.set)
        results = []

        def download():
            try:
                results.append(self.result("GET", "/author/package/" + SHA)[2])
            except (IncompleteRead, RemoteDisconnected, OSError):
                results.append("cancelled")

        worker = threading.Thread(target=download)
        worker.start()
        self.assertTrue(self.upstream.entered.wait(5))
        other = AccountClient(self.service, self.root)
        other._save_session(self.session("b"))
        self.bridge.cancel_stale_transfers()
        worker.join(2)
        self.assertEqual(results, ["cancelled"])
        deadline = time.monotonic() + 2
        while self.bridge._transfers and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertFalse(self.bridge._transfers)


if __name__ == "__main__":
    unittest.main()
