"""Data-channel peer connection adapted from aiortc 1.14.0.

Only application SDP is negotiated. The ICE, DTLS and SCTP transports retain
their upstream implementations. See LICENSE, NOTICE.md and UPSTREAM.json.
"""
import asyncio
import logging
from typing import Optional

from pyee.asyncio import AsyncIOEventEmitter

from . import clock, sdp
from .exceptions import InvalidStateError, OperationError
from .rtcconfiguration import RTCConfiguration
from .rtcdatachannel import RTCDataChannel, RTCDataChannelParameters
from .rtcdtlstransport import RTCCertificate, RTCDtlsTransport
from .rtcicetransport import RTCIceCandidate, RTCIceGatherer, RTCIceTransport
from .rtcsctptransport import RTCSctpTransport
from .rtcsessiondescription import RTCSessionDescription

DISCARD_HOST = "0.0.0.0"
DISCARD_PORT = 9
logger = logging.getLogger(__name__)


def add_transport_description(
    media: sdp.MediaDescription, dtlsTransport: RTCDtlsTransport
) -> None:
    # ice
    iceTransport = dtlsTransport.transport
    iceGatherer = iceTransport.iceGatherer
    media.ice_candidates = iceGatherer.getLocalCandidates()
    media.ice_candidates_complete = iceGatherer.state == "completed"
    media.ice = iceGatherer.getLocalParameters()
    if media.ice_candidates:
        media.host = media.ice_candidates[0].ip
        media.port = media.ice_candidates[0].port
    else:
        media.host = DISCARD_HOST
        media.port = DISCARD_PORT

    # dtls
    if media.dtls is None:
        media.dtls = dtlsTransport.getLocalParameters()
    else:
        media.dtls.fingerprints = dtlsTransport.getLocalParameters().fingerprints

async def add_remote_candidates(
    iceTransport: RTCIceTransport, media: sdp.MediaDescription
) -> None:
    coros = map(iceTransport.addRemoteCandidate, media.ice_candidates)
    await asyncio.gather(*coros)

    if media.ice_candidates_complete:
        await iceTransport.addRemoteCandidate(None)

def create_media_description_for_sctp(
    sctp: RTCSctpTransport, legacy: bool, mid: str
) -> sdp.MediaDescription:
    if legacy:
        media = sdp.MediaDescription(
            kind="application", port=DISCARD_PORT, profile="DTLS/SCTP", fmt=[sctp.port]
        )
        media.sctpmap[sctp.port] = f"webrtc-datachannel {sctp._outbound_streams_count}"
    else:
        media = sdp.MediaDescription(
            kind="application",
            port=DISCARD_PORT,
            profile="UDP/DTLS/SCTP",
            fmt=["webrtc-datachannel"],
        )
        media.sctp_port = sctp.port

    media.rtp.muxId = mid
    media.sctpCapabilities = sctp.getCapabilities()
    add_transport_description(media, sctp.transport)

    return media

def wrap_session_description(
    session_description: Optional[sdp.SessionDescription],
) -> Optional[RTCSessionDescription]:
    if session_description is not None:
        return RTCSessionDescription(
            sdp=str(session_description), type=session_description.type
        )
    return None

class RTCPeerConnection(AsyncIOEventEmitter):
    """A WebRTC peer with one SCTP data-channel transport and no media tracks."""

    def __init__(self, configuration=None):
        super().__init__()
        self.__configuration = configuration or RTCConfiguration()
        self.__certificates = [RTCCertificate.generateCertificate()]
        self.__dtlsTransports = set()
        self.__iceTransports = set()
        self.__remoteDtls = {}
        self.__remoteIce = {}
        self.__sctp = None
        self.__sctp_mline_index = None
        self.__sctpRemotePort = None
        self.__sctpRemoteCaps = None
        self._sctpLegacySdp = False
        self.__closeTask = None
        self.__isClosed = None
        self.__connectTasks = set()
        self.__connectionState = "new"
        self.__iceConnectionState = "new"
        self.__iceGatheringState = "new"
        self.__signalingState = "stable"
        self.__currentLocalDescription = None
        self.__currentRemoteDescription = None
        self.__pendingLocalDescription = None
        self.__pendingRemoteDescription = None

    def addTrack(self, *args, **kwargs):
        raise OperationError("Audio and video are unsupported by ce2_webrtc")

    def addTransceiver(self, *args, **kwargs):
        raise OperationError("Audio and video are unsupported by ce2_webrtc")

    def getReceivers(self):
        return []

    def getSenders(self):
        return []

    def getTransceivers(self):
        return []

    async def getStats(self):
        if self.__sctp:
            return self.__sctp.transport._get_stats()
        from .stats import RTCStatsReport
        return RTCStatsReport()

    @property
    def connectionState(self) -> str:
        """
        The current connection state.

        Possible values: `"connected"`, `"connecting"`, `"closed"`, `"failed"`, `"new`".

        When the state changes, the `"connectionstatechange"` event is fired.
        """
        return self.__connectionState

    @property
    def iceConnectionState(self) -> str:
        """
        The current ICE connection state.

        Possible values: `"checking"`, `"completed"`, `"closed"`, `"failed"`, `"new`".

        When the state changes, the `"iceconnectionstatechange"` event is fired.
        """
        return self.__iceConnectionState

    @property
    def iceGatheringState(self) -> str:
        """
        The current ICE gathering state.

        Possible values: `"complete"`, `"gathering"`, `"new`".

        When the state changes, the `"icegatheringstatechange"` event is fired.
        """
        return self.__iceGatheringState

    @property
    def localDescription(self) -> RTCSessionDescription:
        """
        An :class:`RTCSessionDescription` describing the session for
        the local end of the connection.
        """
        return wrap_session_description(self.__localDescription())

    @property
    def remoteDescription(self) -> RTCSessionDescription:
        """
        An :class:`RTCSessionDescription` describing the session for
        the remote end of the connection.
        """
        return wrap_session_description(self.__remoteDescription())

    @property
    def sctp(self) -> Optional[RTCSctpTransport]:
        """
        An :class:`RTCSctpTransport` describing the SCTP transport being used
        for datachannels or `None`.
        """
        return self.__sctp

    @property
    def signalingState(self) -> str:
        """
        The current signaling state.

        Possible values: `"closed"`, `"have-local-offer"`, `"have-remote-offer`",
        `"stable"`.

        When the state changes, the `"signalingstatechange"` event is fired.
        """
        return self.__signalingState

    def createDataChannel(
        self,
        label: str,
        maxPacketLifeTime: Optional[int] = None,
        maxRetransmits: Optional[int] = None,
        ordered: bool = True,
        protocol: str = "",
        negotiated: bool = False,
        id: Optional[int] = None,
    ) -> RTCDataChannel:
        """
        Create a data channel with the given label.

        :rtype: :class:`RTCDataChannel`
        """
        if maxPacketLifeTime is not None and maxRetransmits is not None:
            raise ValueError("Cannot specify both maxPacketLifeTime and maxRetransmits")

        if not self.__sctp:
            self.__createSctpTransport()

        parameters = RTCDataChannelParameters(
            id=id,
            label=label,
            maxPacketLifeTime=maxPacketLifeTime,
            maxRetransmits=maxRetransmits,
            negotiated=negotiated,
            ordered=ordered,
            protocol=protocol,
        )
        return RTCDataChannel(self.__sctp, parameters)

    async def close(self):
        if self.__isClosed:
            await self.__isClosed
            return
        self.__isClosed = asyncio.get_running_loop().create_future()
        self.__setSignalingState("closed")
        tasks = tuple(self.__connectTasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.__sctp:
            await self.__sctp.stop()
            await self.__sctp.transport.stop()
            await self.__sctp.transport.transport.stop()
        self.__updateIceGatheringState()
        self.__updateIceConnectionState()
        self.__updateConnectionState()
        self.remove_all_listeners()
        self.__isClosed.set_result(True)

    async def addIceCandidate(self, candidate):
        self.__assertNotClosed()
        if candidate is not None and candidate.sdpMid is None and candidate.sdpMLineIndex is None:
            raise ValueError("Candidate must have either sdpMid or sdpMLineIndex")
        if self.__sctp and (candidate is None or candidate.sdpMid == self.__sctp.mid or
                            candidate.sdpMLineIndex == self.__sctp_mline_index):
            await self.__sctp.transport.transport.addRemoteCandidate(candidate)
        remote = self.__remoteDescription()
        if remote is not None:
            for index, media in enumerate(remote.media):
                if candidate is None:
                    media.ice_candidates_complete = True
                elif candidate.sdpMLineIndex == index or candidate.sdpMid == media.rtp.muxId:
                    media.ice_candidates.append(candidate)

    def __newDescription(self, kind):
        ntp_seconds = clock.current_ntp_time() >> 32
        description = sdp.SessionDescription()
        description.origin = f"- {ntp_seconds} {ntp_seconds} IN IP4 0.0.0.0"
        description.msid_semantic.append(sdp.GroupDescription(semantic="WMS", items=["*"]))
        description.type = kind
        return description

    async def createOffer(self):
        self.__assertNotClosed()
        if self.__sctp is None:
            raise InvalidStateError("Create a data channel before creating an offer")
        description = self.__newDescription("offer")
        mid = self.__sctp.mid if self.__sctp.mid is not None else "0"
        self.__sctp_mline_index = 0
        description.media.append(create_media_description_for_sctp(
            self.__sctp, legacy=self._sctpLegacySdp, mid=mid))
        description.group.append(sdp.GroupDescription(semantic="BUNDLE", items=[mid]))
        return wrap_session_description(description)

    async def createAnswer(self):
        self.__assertNotClosed()
        if self.signalingState not in ("have-remote-offer", "have-local-pranswer"):
            raise InvalidStateError(f"Cannot create answer in signaling state {self.signalingState}")
        description = self.__newDescription("answer")
        media = create_media_description_for_sctp(
            self.__sctp, legacy=self._sctpLegacySdp, mid=self.__sctp.mid)
        role = self.__sctp.transport._role
        media.dtls.role = "client" if role == "auto" else role
        description.media.append(media)
        description.group.append(sdp.GroupDescription(semantic="BUNDLE", items=[self.__sctp.mid]))
        return wrap_session_description(description)

    async def setLocalDescription(self, sessionDescription=None):
        self.__assertNotClosed()
        if sessionDescription is None:
            if self.signalingState == "have-remote-offer":
                sessionDescription = await self.createAnswer()
            else:
                sessionDescription = await self.createOffer()
        description = sdp.SessionDescription.parse(sessionDescription.sdp)
        description.type = sessionDescription.type
        self.__validate_description(description, is_local=True)
        if self.__sctp is None:
            raise InvalidStateError("No local SCTP transport")
        self.__sctp.mid = description.media[0].rtp.muxId
        if description.type == "offer":
            self.__setSignalingState("have-local-offer")
            for transport in self.__iceTransports:
                if not transport._role_set:
                    transport._connection.ice_controlling = True
                    transport._role_set = True
        elif description.type == "answer":
            self.__setSignalingState("stable")
            self.__sctp.transport._set_role(description.media[0].dtls.role)
        await self.__gather()
        add_transport_description(description.media[0], self.__sctp.transport)
        self.__scheduleConnect()
        if description.type == "answer":
            self.__currentLocalDescription = description
            self.__pendingLocalDescription = None
        else:
            self.__pendingLocalDescription = description

    async def setRemoteDescription(self, sessionDescription):
        self.__assertNotClosed()
        description = sdp.SessionDescription.parse(sessionDescription.sdp)
        description.type = sessionDescription.type
        self.__validate_description(description, is_local=False)
        media = description.media[0]
        if not self.__sctp:
            self.__createSctpTransport()
        if self.__sctp.mid is None:
            self.__sctp.mid = media.rtp.muxId
            self.__sctp_mline_index = 0
        self._sctpLegacySdp = media.profile == "DTLS/SCTP"
        self.__sctpRemotePort = int(media.fmt[0]) if self._sctpLegacySdp else media.sctp_port
        self.__sctpRemoteCaps = media.sctpCapabilities
        transport = self.__sctp.transport
        self.__remoteDtls[self.__sctp] = media.dtls
        self.__remoteIce[self.__sctp] = media.ice
        ice = transport.transport
        if description.type == "offer" and not ice._role_set:
            ice._connection.ice_controlling = media.ice.iceLite
            ice._role_set = True
        if description.type == "offer" and media.dtls.role == "client":
            transport._set_role(role="server")
        elif description.type == "answer":
            transport._set_role(role="server" if media.dtls.role == "client" else "client")
        await add_remote_candidates(ice, media)
        self.__scheduleConnect()
        if description.type == "offer":
            self.__setSignalingState("have-remote-offer")
        elif description.type == "answer":
            self.__setSignalingState("stable")
        if description.type == "answer":
            self.__currentRemoteDescription = description
            self.__pendingRemoteDescription = None
        else:
            self.__pendingRemoteDescription = description

    def __scheduleConnect(self):
        task = asyncio.create_task(self.__connect())
        self.__connectTasks.add(task)
        task.add_done_callback(self.__connectDone)

    def __connectDone(self, task):
        self.__connectTasks.discard(task)
        if not task.cancelled() and task.exception() is not None and not self.__isClosed:
            error = task.exception()
            logger.error("Data-channel connection failed", exc_info=(type(error), error, error.__traceback__))
            self.__connectionState = "failed"
            self.emit("connectionstatechange")

    async def __connect(self):
        if self.__sctp:
            transport = self.__sctp.transport
            ice = transport.transport
            if ice.iceGatherer.getLocalCandidates() and self.__sctp in self.__remoteIce:
                await ice.start(self.__remoteIce[self.__sctp])
                if transport.state == "new":
                    await transport.start(self.__remoteDtls[self.__sctp])
                if transport.state == "connected":
                    await self.__sctp.start(self.__sctpRemoteCaps, self.__sctpRemotePort)

    def __createDtlsTransport(self):
        gatherer = RTCIceGatherer(iceServers=self.__configuration.iceServers)
        gatherer.on("statechange", self.__updateIceGatheringState)
        ice = RTCIceTransport(gatherer)
        ice.on("statechange", self.__updateIceConnectionState)
        ice.on("statechange", self.__updateConnectionState)
        self.__iceTransports.add(ice)
        transport = RTCDtlsTransport(ice, self.__certificates)
        transport.on("statechange", self.__updateConnectionState)
        self.__dtlsTransports.add(transport)
        self.__updateIceGatheringState()
        self.__updateIceConnectionState()
        self.__updateConnectionState()
        return transport

    def __createSctpTransport(self):
        self.__sctp = RTCSctpTransport(self.__createDtlsTransport())
        self.__sctp._bundled = False
        self.__sctp.mid = None

        @self.__sctp.on("datachannel")
        def on_datachannel(channel):
            self.emit("datachannel", channel)

    async def __gather(self) -> None:
        coros = map(lambda t: t.iceGatherer.gather(), self.__iceTransports)
        await asyncio.gather(*coros)

    def __assertNotClosed(self) -> None:
        if self.__isClosed:
            raise InvalidStateError("RTCPeerConnection is closed")

    def __localDescription(self) -> Optional[sdp.SessionDescription]:
        return self.__pendingLocalDescription or self.__currentLocalDescription

    def __remoteDescription(self) -> Optional[sdp.SessionDescription]:
        return self.__pendingRemoteDescription or self.__currentRemoteDescription

    def __log_debug(self, msg: str, *args: object) -> None:
        logger.debug(f"RTCPeerConnection() {msg}", *args)

    def __setSignalingState(self, state: str) -> None:
        self.__signalingState = state
        self.emit("signalingstatechange")

    def __updateConnectionState(self) -> None:
        # compute new state
        # NOTE: we do not have a "disconnected" state
        dtlsStates = set(map(lambda x: x.state, self.__dtlsTransports))
        iceStates = set(map(lambda x: x.state, self.__iceTransports))
        if self.__isClosed:
            state = "closed"
        elif "failed" in iceStates or "failed" in dtlsStates:
            state = "failed"
        elif not iceStates.difference(["new", "closed"]) and not dtlsStates.difference(
            ["new", "closed"]
        ):
            state = "new"
        elif "checking" in iceStates or "connecting" in dtlsStates:
            state = "connecting"
        elif "new" in dtlsStates:
            # this avoids a spurious connecting -> connected -> connecting
            # transition after ICE connects but before DTLS starts
            state = "connecting"
        else:
            state = "connected"

        # update state
        if state != self.__connectionState:
            self.__log_debug("connectionState %s -> %s", self.__connectionState, state)
            self.__connectionState = state
            self.emit("connectionstatechange")

        # if all DTLS connections are closed, initiate a shutdown
        if (
            not self.__isClosed
            and self.__closeTask is None
            and dtlsStates == set(["closed"])
        ):
            self.__closeTask = asyncio.ensure_future(self.close())

    def __updateIceConnectionState(self) -> None:
        # compute new state
        # NOTE: we do not have "connected" or "disconnected" states
        states = set(map(lambda x: x.state, self.__iceTransports))
        if self.__isClosed:
            state = "closed"
        elif "failed" in states:
            state = "failed"
        elif states == set(["completed"]):
            state = "completed"
        elif "checking" in states:
            state = "checking"
        else:
            state = "new"

        # update state
        if state != self.__iceConnectionState:
            self.__log_debug(
                "iceConnectionState %s -> %s", self.__iceConnectionState, state
            )
            self.__iceConnectionState = state
            self.emit("iceconnectionstatechange")

    def __updateIceGatheringState(self) -> None:
        # compute new state
        states = set(map(lambda x: x.iceGatherer.state, self.__iceTransports))
        if states == set(["completed"]):
            state = "complete"
        elif "gathering" in states:
            state = "gathering"
        else:
            state = "new"

        # update state
        if state != self.__iceGatheringState:
            self.__log_debug(
                "iceGatheringState %s -> %s", self.__iceGatheringState, state
            )
            self.__iceGatheringState = state
            self.emit("icegatheringstatechange")

    def __validate_description(
        self, description: sdp.SessionDescription, is_local: bool
    ) -> None:
        if description.type not in ("offer", "answer"):
            raise OperationError("Only offer/answer descriptions are supported")
        if len(description.media) != 1 or description.media[0].kind != "application":
            raise OperationError("Only one application data-channel section is supported")
        media = description.media[0]
        if media.profile not in ("UDP/DTLS/SCTP", "DTLS/SCTP"):
            raise OperationError("Unsupported data-channel transport profile")
        if not media.rtp.muxId or media.dtls is None or not media.dtls.fingerprints:
            raise ValueError("Data-channel MID and DTLS fingerprints are required")
        if media.sctpCapabilities is None:
            raise ValueError("SCTP capabilities are required")
        if media.profile == "UDP/DTLS/SCTP" and (media.fmt != ["webrtc-datachannel"] or
                media.sctp_port is None or not 1 <= media.sctp_port <= 65535):
            raise ValueError("Invalid SCTP port or format")
        if media.profile == "DTLS/SCTP" and (len(media.fmt) != 1 or
                not str(media.fmt[0]).isdecimal() or not 1 <= int(media.fmt[0]) <= 65535):
            raise ValueError("Invalid legacy SCTP port")
        bundles = [group for group in description.group if group.semantic == "BUNDLE"]
        if len(bundles) > 1 or any(group.items != [media.rtp.muxId] for group in bundles):
            raise OperationError("Only the application transport may be bundled")
        # check description is compatible with signaling state
        if is_local:
            if description.type == "offer":
                if self.signalingState not in ["stable", "have-local-offer"]:
                    raise InvalidStateError(
                        "Cannot handle offer in signaling state "
                        f'"{self.signalingState}"'
                    )
            elif description.type == "answer":
                if self.signalingState not in [
                    "have-remote-offer",
                    "have-local-pranswer",
                ]:
                    raise InvalidStateError(
                        "Cannot handle answer in signaling state "
                        f'"{self.signalingState}"'
                    )
        else:
            if description.type == "offer":
                if self.signalingState not in ["stable", "have-remote-offer"]:
                    raise InvalidStateError(
                        "Cannot handle offer in signaling state "
                        f'"{self.signalingState}"'
                    )
            elif description.type == "answer":
                if self.signalingState not in [
                    "have-local-offer",
                    "have-remote-pranswer",
                ]:
                    raise InvalidStateError(
                        "Cannot handle answer in signaling state "
                        f'"{self.signalingState}"'
                    )

        for media in description.media:
            # check ICE credentials were provided
            if not media.ice.usernameFragment or not media.ice.password:
                raise ValueError("ICE username fragment or password is missing")

            # check DTLS role is allowed
            if description.type in ["answer", "pranswer"] and media.dtls.role not in [
                "client",
                "server",
            ]:
                raise ValueError(
                    "DTLS setup attribute must be 'active' or 'passive' for an answer"
                )

        # check the number of media section matches
        if description.type in ["answer", "pranswer"]:
            offer = (
                self.__remoteDescription() if is_local else self.__localDescription()
            )
            offer_media = [(media.kind, media.rtp.muxId) for media in offer.media]
            answer_media = [
                (media.kind, media.rtp.muxId) for media in description.media
            ]
            if answer_media != offer_media:
                raise ValueError("Media sections in answer do not match offer")

