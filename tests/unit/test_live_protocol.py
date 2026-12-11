from __future__ import annotations

import array
import math

import pytest

from voxmancer.live.pcm import (
    FRAME_HEADER,
    VAD_FRAME_BYTES,
    AudioFrame,
    PcmError,
    build_frame,
    parse_frame,
)
from voxmancer.live.protocol import (
    PROTOCOL_NAME,
    PROTOCOL_VERSION,
    HelloMessage,
    ProtocolError,
    parse_client_message,
    validate_hello,
)


def pcm_frame(*, seconds: float = 0.02, amplitude: float = 0.2, freq: float = 220.0) -> bytes:
    samples = int(16000 * seconds)
    data = array.array("h")
    for index in range(samples):
        value = amplitude * math.sin(2 * math.pi * freq * index / 16000)
        data.append(int(max(-1.0, min(1.0, value)) * 32767))
    return data.tobytes()


def hello(**overrides: object) -> str:
    payload: dict[str, object] = {
        "type": "hello",
        "protocol": PROTOCOL_NAME,
        "version": PROTOCOL_VERSION,
        "ticket": "x" * 32,
        "config": {"model": "fake-model", "language": "es"},
    }
    payload.update(overrides)
    import json

    return json.dumps(payload)


def test_parse_hello() -> None:
    message = parse_client_message(hello())
    assert isinstance(message, HelloMessage)
    validate_hello(message)
    assert message.config.frame_ms == 100
    assert message.config.partials is False


def test_hello_rejects_wrong_version() -> None:
    message = parse_client_message(hello(version=2))
    assert isinstance(message, HelloMessage)
    with pytest.raises(ProtocolError, match="unsupported"):
        validate_hello(message)


def test_hello_rejects_unknown_field() -> None:
    with pytest.raises(ProtocolError, match="extra"):
        parse_client_message(hello(extra=True))


def test_hello_rejects_bad_frame_multiple() -> None:
    payload = hello()
    payload = payload.replace('"language": "es"', '"language": "es", "frame_ms": 33')
    with pytest.raises(ProtocolError, match="multiple of 20"):
        parse_client_message(payload)


def test_control_messages() -> None:
    assert parse_client_message('{"type":"pause"}').type == "pause"  # type: ignore[union-attr]
    assert parse_client_message('{"type":"resume"}').type == "resume"  # type: ignore[union-attr]
    assert parse_client_message('{"type":"stop"}').type == "stop"  # type: ignore[union-attr]
    assert parse_client_message('{"type":"ping","id":7}').type == "ping"  # type: ignore[union-attr]


def test_unknown_message() -> None:
    with pytest.raises(ProtocolError, match="unknown message"):
        parse_client_message('{"type":"dance"}')


def test_binary_frame_roundtrip() -> None:
    pcm = pcm_frame()
    raw = build_frame(3, pcm)
    parsed = parse_frame(raw, min_ms=20, max_ms=200)
    assert parsed == AudioFrame(sequence=3, flags=0, pcm=pcm)
    assert parsed.duration_s == pytest.approx(0.02)
    assert not parsed.discontinuity


def test_frame_rejects_short_and_odd() -> None:
    with pytest.raises(PcmError, match="header"):
        parse_frame(b"\x00", min_ms=20, max_ms=200)
    pcm = pcm_frame()
    with pytest.raises(PcmError, match="odd"):
        parse_frame(FRAME_HEADER.pack(0, 0) + pcm[:-1], min_ms=20, max_ms=200)


def test_frame_rejects_not_multiple_of_20ms() -> None:
    pcm = pcm_frame(seconds=0.03)
    with pytest.raises(PcmError, match="multiple of 20"):
        parse_frame(FRAME_HEADER.pack(0, 0) + pcm, min_ms=20, max_ms=200)


def test_frame_rejects_too_large() -> None:
    pcm = pcm_frame(seconds=0.3)
    with pytest.raises(PcmError) as excinfo:
        parse_frame(FRAME_HEADER.pack(0, 0) + pcm, min_ms=20, max_ms=200)
    assert excinfo.value.code == "frame_too_large"


def test_frame_rejects_unknown_flags() -> None:
    with pytest.raises(PcmError, match="unknown flags"):
        parse_frame(FRAME_HEADER.pack(0, 2) + pcm_frame(), min_ms=20, max_ms=200)


def test_frame_discontinuity_flag() -> None:
    parsed = parse_frame(FRAME_HEADER.pack(0, 1) + pcm_frame(), min_ms=20, max_ms=200)
    assert parsed.discontinuity


def test_build_rejects_partial_frame() -> None:
    with pytest.raises(ValueError, match="whole 20 ms"):
        build_frame(0, b"\x00" * (VAD_FRAME_BYTES - 2))
