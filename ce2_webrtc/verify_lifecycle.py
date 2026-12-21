"""Timeout and concurrent-close coverage for the local data-channel adaptation."""
import asyncio
import json
import re

from .verify_datachannel import RejectMediaImports
from . import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from .exceptions import InvalidStateError


async def main():
    peers = [RTCPeerConnection(RTCConfiguration(iceServers=[])) for _ in range(2)]
    channel = peers[0].createDataChannel("ce2-kcp", ordered=False, maxRetransmits=0)
    try:
        await peers[0].setLocalDescription(await peers[0].createOffer())
        offer = re.sub(r"a=candidate:[^\r\n]*", 
            "a=candidate:unreachable 1 udp 2130706431 127.0.0.1 9 typ host",
            peers[0].localDescription.sdp)
        await peers[1].setRemoteDescription(RTCSessionDescription(sdp=offer, type="offer"))
        await peers[1].setLocalDescription(await peers[1].createAnswer())
        # An unreachable loopback UDP endpoint gives the caller a real pending
        # ICE handshake to time out, without contacting an external address.
        answer = re.sub(r"a=candidate:[^\\r\\n]*", 
            "a=candidate:unreachable 1 udp 2130706431 127.0.0.1 9 typ host",
            peers[1].localDescription.sdp)
        await peers[0].setRemoteDescription(RTCSessionDescription(sdp=answer, type="answer"))
        try:
            await asyncio.wait_for(asyncio.Event().wait(), .2)
        except TimeoutError:
            pass
        assert channel.readyState != "open"
        await asyncio.wait_for(asyncio.gather(*(pc.close() for pc in peers)), 3)
        await asyncio.wait_for(asyncio.gather(*(pc.close() for pc in peers)), 3)
        assert all(pc.connectionState == "closed" and pc.iceConnectionState == "closed" for pc in peers)
        for pc in peers:
            assert not pc._RTCPeerConnection__connectTasks
            try:
                await pc.createOffer()
            except InvalidStateError:
                pass
            else:
                raise AssertionError("Closed peer accepted an offer")
        closed_before_start = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        closed_before_start.createDataChannel("pending")
        await asyncio.wait_for(asyncio.gather(closed_before_start.close(), closed_before_start.close()), 3)
        assert closed_before_start.signalingState == "closed"
        print(json.dumps({"handshake_timeout_close": True, "concurrent_repeat_close": True,
                          "connect_tasks_drained": True, "closed_api_rejected": True}))
    finally:
        await asyncio.gather(*(pc.close() for pc in peers))


if __name__ == "__main__":
    asyncio.run(main())
