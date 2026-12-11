"""WebSocket endpoint for Voxmancer Live."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from fastapi import WebSocket, WebSocketDisconnect

from voxmancer.live.auth import expected_origin, origin_allowed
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

    expected = expected_origin(
        scheme=websocket.url.scheme,
        host=websocket.headers.get("host"),
        client_host=websocket.client.host if websocket.client else None,
        settings=settings,
        forwarded_proto=websocket.headers.get("x-forwarded-proto"),
        forwarded_host=websocket.headers.get("x-forwarded-host"),
    )
    if not origin_allowed(websocket.headers.get("origin"), expected, settings):
        await websocket.close(code=CLOSE_ORIGIN)
        return

    if not await manager.acquire_pending_connection():
        await websocket.accept()
        await _send_fatal(
            websocket,
            "connection_limit",
            "too many live connections are waiting for authentication",
        )
        await websocket.close(code=CLOSE_SESSION_LIMIT)
        return

    session: LiveSession | None = None
    try:
        await websocket.accept()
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
        sender = asyncio.create_task(_sender(websocket, session, settings), name="live-ws-sender")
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
        try:
            if session is not None:
                await session.disconnect()
                await manager.remove(session.session_id)
            await manager.release_pending_connection()
            try:
                await websocket.close()
            except (RuntimeError, WebSocketDisconnect):
                pass
        except asyncio.CancelledError:
            # Starlette/TestClient may cancel the endpoint task right after a
            # disconnect. Cleanup must survive that cancellation, so hand it
            # to an independent task that also removes the registry entry.
            task = asyncio.create_task(
                _cleanup_connection(session, manager, websocket),
                name="live-ws-cleanup",
            )
            task.add_done_callback(_log_cleanup_failure)


async def _cleanup_connection(
    session: LiveSession | None,
    manager: LiveSessionManager,
    websocket: WebSocket,
) -> None:
    try:
        if session is not None:
            await session.disconnect()
            await manager.remove(session.session_id)
    finally:
        await manager.release_pending_connection()
        with suppress(Exception):
            # The peer is already gone; closing is best effort.
            await websocket.close()


def _log_cleanup_failure(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.warning("live websocket cleanup failed: %s", type(error).__name__)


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


async def _sender(websocket: WebSocket, session: LiveSession, settings: Settings) -> None:
    while True:
        if session.delivery_failed:
            await session.abort_delivery()
            return
        event = await session.next_event(0.5)
        if event is None:
            if session.finished:
                return
            continue
        try:
            await asyncio.wait_for(websocket.send_json(event), timeout=settings.live_send_timeout_s)
        except TimeoutError:
            await session.abort_delivery()
            return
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
            if len(raw) > settings.live_max_frame_bytes:
                session.reject_frame(
                    "frame_too_large",
                    f"the binary frame exceeds {settings.live_max_frame_bytes} bytes",
                )
                await websocket.close(code=1009)
                return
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
    if code in {"session_limit", "ticket_limit", "connection_limit"}:
        return CLOSE_SESSION_LIMIT
    if code == "protocol_version":
        return CLOSE_PROTOCOL
    return CLOSE_PROTOCOL if code != "internal_error" else CLOSE_INTERNAL


__all__ = ["live_websocket"]
