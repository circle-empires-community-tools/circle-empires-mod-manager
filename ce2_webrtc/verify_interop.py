"""Wire interoperability with upstream aiortc in a separate reference process.

The adaptation process keeps the media-import rejection guard. The child process
is an explicit compatibility reference using the pinned upstream package.
"""
import asyncio
import json
import os
from pathlib import Path
import sys

from .verify_datachannel import RejectMediaImports
from . import RTCConfiguration, RTCPeerConnection, RTCSessionDescription


REFERENCE = r"""
import asyncio, json, sys
import aiortc
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

async def read():
    return json.loads(await asyncio.to_thread(sys.stdin.readline))

def write(value):
    print(json.dumps(value), flush=True)

async def main():
    role = sys.argv[1]
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    ready = asyncio.Event()
    def bind(channel):
        channel.on("message", lambda data: channel.send(b"reference:" + data))
        def opened():
            channel.send(b"reference-ready")
            ready.set()
        channel.on("open", opened)
        if channel.readyState == "open":
            opened()
    try:
        if role == "offer":
            bind(pc.createDataChannel("ce2-kcp", ordered=False, maxRetransmits=0))
            await pc.setLocalDescription(await pc.createOffer())
            write({"sdp": pc.localDescription.sdp, "type": "offer", "version": aiortc.__version__})
            description = await read()
            await pc.setRemoteDescription(RTCSessionDescription(**description))
        else:
            pc.on("datachannel", bind)
            description = await read()
            await pc.setRemoteDescription(RTCSessionDescription(**description))
            await pc.setLocalDescription(await pc.createAnswer())
            write({"sdp": pc.localDescription.sdp, "type": "answer", "version": aiortc.__version__})
        await asyncio.wait_for(ready.wait(), 10)
        assert await read() == {"close": True}
    finally:
        await pc.close()

asyncio.run(main())
"""


async def interop(reference_role):
    parent = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    messages = asyncio.Queue()
    channel_ready = asyncio.Event()
    channel = None

    def bind(value):
        nonlocal channel
        channel = value
        channel.on("message", messages.put_nowait)
        channel.on("open", channel_ready.set)
        if channel.readyState == "open":
            channel_ready.set()

    child = await asyncio.create_subprocess_exec(
        sys.executable, "-B", "-c", REFERENCE, reference_role,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    async def send(description):
        child.stdin.write((json.dumps(description) + "\n").encode())
        await child.stdin.drain()
    async def read():
        value = json.loads(await asyncio.wait_for(child.stdout.readline(), 15))
        assert value.pop("version") == "1.14.0"
        return RTCSessionDescription(**value)

    try:
        if reference_role == "answer":
            bind(parent.createDataChannel("ce2-kcp", ordered=False, maxRetransmits=0))
            await parent.setLocalDescription(await parent.createOffer())
            await send({"sdp": parent.localDescription.sdp, "type": "offer"})
            await parent.setRemoteDescription(await read())
        else:
            parent.on("datachannel", bind)
            await parent.setRemoteDescription(await read())
            await parent.setLocalDescription(await parent.createAnswer())
            await send({"sdp": parent.localDescription.sdp, "type": "answer"})
        await asyncio.wait_for(channel_ready.wait(), 10)
        assert await asyncio.wait_for(messages.get(), 5) == b"reference-ready"
        payload = b"CE2-KCP-interop" + bytes(range(256)) * 8
        channel.send(payload)
        assert await asyncio.wait_for(messages.get(), 5) == b"reference:" + payload
        assert parent.connectionState == "connected"
        await send({"close": True})
        await asyncio.wait_for(child.wait(), 5)
        assert child.returncode == 0, (await child.stderr.read()).decode("utf-8", "replace")
    finally:
        await parent.close()
        if child.returncode is None:
            child.kill()
            await child.wait()
    forbidden = [name for name in sys.modules if name.split(".")[0] in {"av", "aiortc"} or "ffmpeg" in name.lower()]
    assert not forbidden, forbidden
    return {"reference_role": reference_role, "reference": "aiortc 1.14.0", "binary_echo": True}


async def main():
    results = [await interop("answer"), await interop("offer")]
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
