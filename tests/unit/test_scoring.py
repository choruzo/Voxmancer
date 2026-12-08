from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "bench"))

from scoring import cer, normalize, wer  # noqa: E402


def test_normalize_keeps_diacritics_and_drops_punctuation() -> None:
    assert normalize("¡Hola, señor! ¿Qué tal?") == "hola señor qué tal"


def test_wer_perfect_match() -> None:
    assert wer("hola mundo", "Hola, mundo.") == 0.0


def test_wer_substitution() -> None:
    assert wer("hola mundo", "hola mando") == 0.5


def test_wer_insertion_and_deletion() -> None:
    assert wer("a b c", "a c") == pytest.approx(1 / 3)


def test_cer_counts_characters() -> None:
    assert cer("casa", "cassa") == 0.25


def test_empty_reference_returns_none() -> None:
    assert wer("", "algo") is None
    assert cer("", "algo") is None
