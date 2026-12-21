# CE2 WebRTC data-channel adaptation

This package is derived from aiortc 1.14.0, authored by Jeremy Lainé and the
aiortc contributors and distributed under BSD-3-Clause. The original license
is included as LICENSE. UPSTREAM.json records the SHA-256 of each upstream
file and the delivered copies.

The ICE, DTLS, SCTP, data-channel, SDP, certificate and wire-format utility
implementations originate in the pinned upstream sources. rtcpeerconnection.py
retains the upstream transport-description helpers, state calculations and
offer/answer validation, with a new data-channel-only negotiation path.
rtp.py removes the AudioFrame import and compute_audio_level_dbov helper.
Its RTP and RTCP wire-format utilities remain to support the unchanged DTLS
transport and SDP parser. The DTLS transport retains its existing pylibsrtp
dependency.

The peer accepts one application SDP section using UDP/DTLS/SCTP or legacy
DTLS/SCTP. Audio/video addTrack and addTransceiver calls are rejected with
OperationError. Offers and answers with audio/video or multiple media sections
are rejected before allocation. pranswer, rollback and ICE restart are outside
this adaptation's supported negotiation subset.

The aiortc, av and FFmpeg runtime packages are absent from this package's import
graph. The ce2_webrtc namespace makes this adaptation explicit. Bundlers must
keep this notice, LICENSE and the provenance manifest. Each third-party
dependency retains its own license and redistribution requirements.
