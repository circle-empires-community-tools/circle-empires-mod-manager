"""Synthetic signed-release checks. No GitHub or primary service traffic is sent."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import unittest
from urllib.error import URLError

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dev_paths import temporary_directory
import signed_release as signed


class MockOpener:
    def __init__(self, replies):
        self.replies = replies
        self.calls = []

    def open(self, request, timeout=None):
        self.calls.append(request.full_url)
        data = self.replies[request.full_url]
        if isinstance(data, Exception):
            raise data
        return BytesIO(data)


class Service:
    base = "https://primary.example.invalid"

    def __init__(self, opener, signed_document):
        self.opener = opener
        self.signed_document = signed_document

    def json(self, *args, **kwargs):
        return self.signed_document

    def download(self, *args):
        raise URLError("primary unavailable")


class SignedReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="signed-release-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes(serialization.Encoding.Raw,
                                                        serialization.PublicFormat.Raw).hex()
        self.repository = "Example/ExampleManager"
        self.payload = b"MZ" + b"test" * 300
        self.manifest = {"schema": 1, "channel": "stable", "repository": self.repository,
                         "revision": 4, "version": "1.4.0", "sha256": hashlib.sha256(self.payload).hexdigest(),
                         "size": len(self.payload), "notes": "中文 / English", "tag": "manager-v1.4.0",
                         "asset": signed.ASSET_NAME}
        self.envelope = self.sign(self.manifest)

    def sign(self, manifest):
        return {"manifest": manifest, "signature": self.key.sign(signed.canonical(manifest)).hex()}

    def replies(self, manifest=None, *, envelope=None):
        manifest = manifest or self.manifest
        raw = json.dumps(envelope or self.sign(manifest), ensure_ascii=False).encode()
        assets = [{"name": name, "size": size,
                   "browser_download_url": signed.asset_url(self.repository, manifest["tag"], name)}
                  for name, size in ((signed.SIGNATURE_NAME, len(raw)), (signed.ASSET_NAME, len(self.payload)))]
        data = json.dumps({"tag_name": manifest["tag"], "draft": False, "prerelease": False,
                           "assets": assets}).encode()
        base = f"https://api.github.com/repos/{self.repository}/releases"
        return {base + "/latest": data, base + "/tags/" + manifest["tag"]: data,
                signed.asset_url(self.repository, manifest["tag"], signed.SIGNATURE_NAME): raw,
                signed.asset_url(self.repository, manifest["tag"], signed.ASSET_NAME): self.payload}

    def channel(self, replies):
        return signed.MirrorChannel(self.repository, self.public, self.root / "state.json", MockOpener(replies))

    def test_signatures_and_fields(self):
        verified = signed.verify_signed(self.envelope, self.repository, self.public)
        self.assertEqual(verified, self.manifest)
        for changes in ({"schema": True}, {"revision": True}, {"revision": -1}, {"size": 0},
                        {"notes": "a" * 2001}, {"repository": "Elsewhere/Repo"}, {"version": "01.4.0"},
                        {"tag": "other"}, {"asset": "else.exe"}, {"extra": 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                signed.verify_signed(self.sign({**self.manifest, **changes}), self.repository, self.public)
        for envelope in ({**self.envelope, "signature": "0" * 128},
                         {**self.envelope, "manifest": {**self.manifest, "notes": "altered"}}):
            with self.assertRaises(ValueError):
                signed.verify_signed(envelope, self.repository, self.public)
        with self.assertRaises(ValueError):
            signed.strict_json(b'{"revision":1,"revision":2}')

    def test_primary_match_and_revision(self):
        mirror = self.channel(self.replies())
        primary = {"available": True, **self.manifest}
        self.assertTrue(mirror.fetch(primary=primary, current="1.3.9")["newer"])
        with self.assertRaises(ValueError):
            mirror.fetch(primary={**primary, "size": self.manifest["size"] + 1}, current="1.3.9")
        for bad in ({**self.manifest, "revision": 3}, {**self.manifest, "notes": "conflicting"}):
            with self.assertRaises(ValueError):
                self.channel(self.replies(bad)).fetch(current="1.3.9")
        self.assertFalse(mirror.fetch(current="1.4.1")["newer"])

    def test_primary_unavailable_and_exact_download(self):
        mirror = self.channel(self.replies())
        endpoint = Service.base + "/ce2/v1/app/release"
        primary = Service(MockOpener({endpoint: URLError("offline")}), self.envelope)
        release = signed.check_release(primary, mirror, "1.3.9")
        self.assertTrue(release["mirror"])
        target = self.root / "download.exe"
        signed.download_release(primary, mirror, release, target)
        self.assertEqual(target.read_bytes(), self.payload)
        bad = self.replies()
        bad[signed.asset_url(self.repository, self.manifest["tag"], signed.ASSET_NAME)] = b"MZ" + b"x" * 1200
        with self.assertRaises(ValueError):
            self.channel(bad).download(release, target)
        self.assertEqual(target.read_bytes(), self.payload)

    def test_primary_success_precedes_mirror(self):
        primary_meta = {key: self.manifest[key] for key in ("version", "sha256", "size", "notes")}
        endpoint = Service.base + "/ce2/v1/app/release"
        mirror = self.channel(self.replies())
        service = Service(MockOpener({endpoint: json.dumps({"available": True, **primary_meta}).encode()}),
                          self.envelope)
        release = signed.check_release(service, mirror, "1.3.9")
        self.assertNotIn("mirror", release)
        self.assertFalse(mirror.opener.calls)
        signed.download_release(service, mirror, release, self.root / "recovered.exe")
        with self.assertRaises(ValueError):
            signed.check_release(Service(MockOpener({endpoint: b"not-json"}), self.envelope), mirror)

    def test_mirror_metadata(self):
        replies = self.replies()
        endpoint = f"https://api.github.com/repos/{self.repository}/releases/latest"
        data = json.loads(replies[endpoint])
        data["assets"][0]["browser_download_url"] = "https://elsewhere.example.invalid/manager-release.json"
        replies[endpoint] = json.dumps(data).encode()
        with self.assertRaises(ValueError):
            self.channel(replies).fetch()
        data = json.loads(self.replies()[endpoint])
        data["assets"].append(data["assets"][0])
        replies[endpoint] = json.dumps(data).encode()
        with self.assertRaises(ValueError):
            self.channel(replies).fetch()


if __name__ == "__main__":
    unittest.main()
