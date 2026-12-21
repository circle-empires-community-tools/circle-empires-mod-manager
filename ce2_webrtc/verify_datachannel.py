"""Local-only regression for the data-channel adaptation.

Run with python -m ce2_webrtc.verify_datachannel from the Mod工具 directory.
Use PYTHONPATH to point at the pinned dependency directory if necessary.
"""
import asyncio
import importlib.abc
import json
from pathlib import Path
import sys


class RejectMediaImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        root = fullname.split(".")[0]
        if root in {"aiortc", "av"} or "ffmpeg" in fullname.lower():
            raise AssertionError(f"Forbidden media import: {fullname}")
        return None


sys.meta_path.insert(0, RejectMediaImports())

from . import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from .exceptions import OperationError


class UDPBridge(asyncio.DatagramProtocol):
    def __init__(self):
        self.channel = None
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        self.channel.send(data)


class UDPSink(asyncio.DatagramProtocol):
    def __init__(self):
        self.messages = asyncio.Queue()

    def datagram_received(self, data, address):
        self.messages.put_nowait(data)


async def roundtrip(*, negotiated=False, legacy=False):
    loop = asyncio.get_running_loop()
    peers = [RTCPeerConnection(RTCConfiguration(iceServers=[])) for _ in range(2)]
    opened = [asyncio.Event(), asyncio.Event()]
    sinks, bridges, sockets = [], [], []
    channels = [None, None]
    for _ in range(2):
        transport, sink = await loop.create_datagram_endpoint(UDPSink, local_addr=("127.0.0.1", 0))
        sockets.append(transport)
        sinks.append(sink)
        transport, bridge = await loop.create_datagram_endpoint(UDPBridge, local_addr=("127.0.0.1", 0))
        sockets.append(transport)
        bridges.append(bridge)

    def bind(index, channel):
        channels[index] = channel
        bridges[index].channel = channel
        channel.on("open", opened[index].set)
        if channel.readyState == "open":
            opened[index].set()
        channel.on("message", lambda packet: sockets[index * 2 + 1].sendto(
            packet, sockets[index * 2].get_extra_info("sockname")))

    try:
        options = {"ordered": False, "maxRetransmits": 0}
        if negotiated:
            options.update(negotiated=True, id=0)
        bind(0, peers[0].createDataChannel("ce2-kcp", **options))
        peers[0]._sctpLegacySdp = legacy
        if negotiated:
            bind(1, peers[1].createDataChannel("ce2-kcp", **options))
        else:
            peers[1].on("datachannel", lambda channel: bind(1, channel))
        await peers[0].setLocalDescription(await peers[0].createOffer())
        await peers[1].setRemoteDescription(peers[0].localDescription)
        await peers[1].setLocalDescription(await peers[1].createAnswer())
        await peers[0].setRemoteDescription(peers[1].localDescription)
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in opened)), 10)
        for pc in peers:
            assert pc.connectionState == "connected"
            assert pc.iceConnectionState == "completed"
            assert pc.signalingState == "stable"
            assert pc.getSenders() == [] and pc.getReceivers() == [] and pc.getTransceivers() == []
            assert "m=application" in pc.localDescription.sdp
            assert "m=audio" not in pc.localDescription.sdp and "m=video" not in pc.localDescription.sdp
            assert await pc.getStats()
        for index in range(2):
            assert channels[index].ordered is False
            assert channels[index].maxRetransmits == 0
            for size in (1, 64, 1200, 16000):
                payload = bytes((offset + index) % 256 for offset in range(size))
                # A real UDP datagram enters the local bridge, traverses SCTP /
                # DTLS / ICE, and is delivered as a UDP datagram to the other sink.
                sockets[index * 2].sendto(payload, sockets[index * 2 + 1].get_extra_info("sockname"))
                actual = await asyncio.wait_for(sinks[1 - index].messages.get(), 5)
                assert actual == payload
        for pc in peers:
            for method in (pc.addTrack, pc.addTransceiver):
                try:
                    method("audio")
                except OperationError:
                    pass
                else:
                    raise AssertionError("Audio API was not rejected")
        # Media SDP must be rejected before creating transports.
        invalid = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        try:
            audio = peers[0].localDescription.sdp.replace(
                "m=application  ", "m=audio  ")
            audio = audio.replace("m=application", "m=audio")
            try:
                await invalid.setRemoteDescription(RTCSessionDescription(sdp=audio, type="offer"))
            except (OperationError, ValueError, AssertionError):
                assert invalid.sctp is None
            else:
                raise AssertionError("Audio SDP was not rejected")
        finally:
            await invalid.close()
        # Closing twice and while a connection callback exists must be safe.
    finally:
        await asyncio.gather(*(pc.close() for pc in peers))
        await asyncio.gather(*(pc.close() for pc in peers))
        for transport in sockets:
            transport.close()
    assert all(pc.connectionState == "closed" for pc in peers)
    return {"negotiated": negotiated, "legacy": legacy, "directions": 2, "udp_payload_sizes": [1, 64, 1200, 16000]}


async def main():
    results = [await roundtrip(), await roundtrip(negotiated=True), await roundtrip(legacy=True)]
    forbidden = [name for name in sys.modules if name.split(".")[0] in {"aiortc", "av"} or "ffmpeg" in name.lower()]
    assert forbidden == [], forbidden
    print(json.dumps({"results": results, "forbidden_imports": forbidden}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
