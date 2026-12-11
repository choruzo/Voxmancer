"""M5 live transcription: incremental segmented ASR over WebSocket.

Cohere Transcribe 2.0 has no native streaming. This package captures audio,
runs VAD, closes segments and transcribes them with the same out-of-process
engine used by file jobs. See ``docs/m5_plan.md`` and ADR 0016..0018.
"""

from voxmancer.live.manager import LiveManagerError, LiveSessionManager, make_ticket_store
from voxmancer.live.protocol import PROTOCOL_NAME, PROTOCOL_VERSION
from voxmancer.live.session import LiveSession, LiveSessionConfig, LiveState
from voxmancer.live.tickets import LiveTicketStore, TicketError

__all__ = [
    "LiveManagerError",
    "LiveSession",
    "LiveSessionConfig",
    "LiveSessionManager",
    "LiveState",
    "LiveTicketStore",
    "PROTOCOL_NAME",
    "PROTOCOL_VERSION",
    "TicketError",
    "make_ticket_store",
]
