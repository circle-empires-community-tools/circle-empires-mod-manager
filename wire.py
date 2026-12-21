"""Authenticated datagrams for the shared UDP relay. KCP bytes stay opaque."""
import base64
import secrets
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

HEADER = struct.Struct("!4s16sQ")
MAGIC = b"CE2R"
MAX_DATA = 1400


class TunnelCipher:
    def __init__(self, peer, secret, *, server=False):
        self.peer = bytes.fromhex(peer)
        self.key = ChaCha20Poly1305(base64.urlsafe_b64decode(secret))
        self.tx = 0
        self.rx = -1
        self.seen = 0
        self.server = server

    @staticmethod
    def credentials():
        return {"peer": secrets.token_hex(16),
                "secret": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")}

    def seal(self, payload):
        if len(payload) > MAX_DATA:
            raise ValueError("UDP 数据报过大")
        header = HEADER.pack(MAGIC, self.peer, self.tx)
        nonce = struct.pack("!IQ", int(self.server), self.tx)
        self.tx += 1
        return header + self.key.encrypt(nonce, payload, header)

    def open(self, data, *, on_reject=None):
        if not HEADER.size + 16 <= len(data) <= HEADER.size + 16 + MAX_DATA:
            if on_reject is not None:
                on_reject("relay_format_rejected", len(data))
            return None
        magic, peer, index = HEADER.unpack_from(data)
        if magic != MAGIC or peer != self.peer:
            if on_reject is not None:
                on_reject("relay_format_rejected", len(data))
            return None
        back = self.rx - index
        if back >= 128 or (back >= 0 and self.seen & (1 << back)):
            if on_reject is not None:
                on_reject("relay_replay_or_old", len(data))
            return None
        try:
            payload = self.key.decrypt(struct.pack("!IQ", int(not self.server), index),
                                       data[HEADER.size:], data[:HEADER.size])
        except InvalidTag:
            if on_reject is not None:
                on_reject("relay_auth_failed", len(data))
            return None
        if index > self.rx:
            self.seen = (0 if -back >= 128 else self.seen << -back) | 1
            self.rx = index
        else:
            self.seen |= 1 << back
        self.seen &= (1 << 128) - 1
        return payload
