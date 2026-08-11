import struct
from typing import NamedTuple


PROTOCOL_MARKER = b"MPC1"
_HEADER = struct.Struct("<4s16sQ")


class MeetingPcmFrame(NamedTuple):
    capture_session_id: bytes
    start_sample: int
    pcm: bytes


def decode_meeting_pcm_frame(data: bytes) -> MeetingPcmFrame:
    if len(data) < _HEADER.size:
        raise ValueError("meeting PCM frame is shorter than its protocol header")

    marker, capture_session_id, start_sample = _HEADER.unpack_from(data)
    if marker != PROTOCOL_MARKER:
        raise ValueError("unsupported meeting PCM frame protocol")

    pcm = data[_HEADER.size:]
    if not pcm or len(pcm) % 2 != 0:
        raise ValueError("meeting PCM payload must contain complete Int16 samples")

    return MeetingPcmFrame(capture_session_id, start_sample, pcm)
