"""WebSocket endpoint for Voxmancer Live."""

from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket, WebSocketDisconnect

from voxmancer.live.auth import origin_allowed
from voxmancer.live.manager import LiveManagerError, LiveSessionManager
from voxmancer.live.pcm import PcmError, parse_frame
from voxmancer.live.protocol import (
    CLOSE_AUTH,
    CLOSE_HELLO_TIMEOUT,
    CLOSE_INTERNAL,
    CLOSE_ORIGIN,
    CLOSE_PROTOCOL,
    CLOSE_SESSION_LIMIT,
    HelloMessage,
    PauseMessage,
    PingMessage,
    ProtocolError,
    ResumeMessage,
    StopMessage,
    error_event,
    parse_client_message,
    validate_hello,
)
from voxmancer.live.session import LiveSession
from voxmancer.live.tickets import LiveTicketStore, TicketError
from voxmancer.metrics import LIVE_RECONNECTIONS
from voxmancer.settings import Settings

log = logging.getLogger(__name__)


async def live_websocket(websocket: WebSocket) -> None:
    settings: Settings = websocket.app.state.settings
    manager: LiveSessionManager = websocket.app.state.live_manager
    tickets: LiveTicketStore = websocket.app.state.live_tickets

    if not origin_allowed(websocket.headers.get("origin"), websocket.headers.get("host"), settings):
        await websocket.close(code=CLOSE_ORIGIN)
        return

    await websocket.accept()
    session: LiveSession | None = None
    try:
        try:
            hello = await _wait_for_hello(websocket, settings)
        except ProtocolError as exc:
            await _send_fatal(websocket, exc.code, exc.message)
            await websocket.close(code=CLOSE_PROTOCOL)
            return
        if hello is None:
            await _send_fatal(websocket, "hello_timeout", "hello was not received in time")
            await websocket.close(code=CLOSE_HELLO_TIMEOUT)
            return
        try:
            validate_hello(hello)
            principal_id = tickets.consume(hello.ticket)
            session = await manager.create_session(principal_id, hello.config)
        except (ProtocolError, TicketError, LiveManagerError) as exc:
            await _send_fatal(websocket, exc.code, exc.message)
            await websocket.close(code=_close_code(exc.code))
            return

        if hello.reconnect:
            LIVE_RECONNECTIONS.inc()
        await websocket.send_json(session.ready_event())
        sender = asyncio.create_task(_sender(websocket, session), name="live-ws-sender")
        receiver = asyncio.create_task(
            _receiver(websocket, session, settings), name="live-ws-receiver"
        )
        done, pending = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            task_error = task.exception()
            if task_error is not None and not isinstance(
                task_error, (WebSocketDisconnect, asyncio.CancelledError)
            ):
                log.warning("live websocket task failed: %s", type(task_error).__name__)
    except TimeoutError:
        await _send_fatal(websocket, "hello_timeout", "hello was not received in time")
        try:
            await websocket.close(code=CLOSE_HELLO_TIMEOUT)
        except RuntimeError:
            pass
        return
    except WebSocketDisconnect:
        pass
    except Exception:
        log.error("live websocket failed")
        try:
            await websocket.send_json(
                error_event("internal_error", "the live session failed", fatal=True)
            )
        except (RuntimeError, WebSocketDisconnect):
            pass
    finally:
        if session is not None:
            await session.disconnect()
            await manager.remove(session.session_id)
        try:
            await websocket.close()
        except RuntimeError:
            pass


async def _wait_for_hello(websocket: WebSocket, settings: Settings) -> HelloMessage | None:
    try:
        message = await asyncio.wait_for(websocket.receive(), timeout=settings.live_hello_timeout_s)
    except TimeoutError:
        return None
    if message.get("type") == "websocket.disconnect":
        return None
    text = message.get("text")
    if not isinstance(text, str):
        raise ProtocolError("bad_message", "the first message must be a JSON hello")
    if len(text.encode("utf-8")) > settings.live_max_control_bytes:
        raise ProtocolError("bad_message", "the hello message is too large")
    parsed = parse_client_message(text)
    if not isinstance(parsed, HelloMessage):
        raise ProtocolError("bad_message", "the first message must be hello")
    return parsed


async def _sender(websocket: WebSocket, session: LiveSession) -> None:
    while True:
        if session.finished and session.events.empty():
            return
        try:
            event = await asyncio.wait_for(session.events.get(), timeout=0.5)
        except TimeoutError:
            if session.client_slow:
                return
            continue
        try:
            await websocket.send_json(event)
        except (WebSocketDisconnect, RuntimeError):
            return
        if event.get("type") == "completed":
            return
        if event.get("fatal") and session.state.value in {"failed", "cancelled"}:
            return


async def _receiver(websocket: WebSocket, session: LiveSession, settings: Settings) -> None:
    while True:
        message = await websocket.receive()
        if message.get("type") == "websocket.disconnect":
            return
        if message.get("bytes") is not None:
            raw = message["bytes"]
            try:
                frame = parse_frame(
                    raw,
                    min_ms=settings.live_min_frame_ms,
                    max_ms=settings.live_max_frame_ms,
                )
            except PcmError as exc:
                session.reject_frame(exc.code, exc.message)
                continue
            await session.push_frame(frame.sequence, frame.flags, frame.pcm)
            continue
        text = message.get("text")
        if text is None:
            continue
        if len(text.encode("utf-8")) > settings.live_max_control_bytes:
            session.reject_frame("bad_message", "the control message is too large")
            continue
        try:
            control = parse_client_message(text)
        except ProtocolError as exc:
            session.reject_frame(exc.code, exc.message)
            continue
        if isinstance(control, HelloMessage):
            session.reject_frame("bad_message", "hello is only valid once")
        elif isinstance(control, PauseMessage):
            await session.pause()
        elif isinstance(control, ResumeMessage):
            await session.resume()
        elif isinstance(control, PingMessage):
            session.emit_pong(control.id)
        elif isinstance(control, StopMessage):
            await session.stop()
            # Keep receiving. The sender delivers completed and ends the
            # connection; returning here would cancel it mid-send.


async def _send_fatal(websocket: WebSocket, code: str, message: str) -> None:
    try:
        await websocket.send_json(error_event(code, message, fatal=True))
    except (RuntimeError, WebSocketDisconnect):
        pass


def _close_code(code: str) -> int:
    if code in {"ticket_invalid", "ticket_expired", "ticket_used"}:
        return CLOSE_AUTH
    if code == "session_limit":
        return CLOSE_SESSION_LIMIT
    if code == "protocol_version":
        return CLOSE_PROTOCOL
    return CLOSE_PROTOCOL if code != "internal_error" else CLOSE_INTERNAL


__all__ = ["live_websocket"]
