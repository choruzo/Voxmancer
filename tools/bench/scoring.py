"""WER/CER scoring for the Voxmancer benchmark.

Kept in the benchmark tool, not in the runtime package: scoring is not part of
the transcription service. No third-party dependency.
"""

from __future__ import annotations

import re
import unicodedata

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def normalize(text: str) -> str:
    """Lowercase, NFKC, strip punctuation, keep Spanish diacritics."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = text.replace("_", " ")
    text = _PUNCT.sub(" ", text)
    return " ".join(text.split())


def edit_distance(reference: list[str] | str, hypothesis: list[str] | str) -> int:
    """Levenshtein distance with substitution, insertion and deletion."""
    if len(reference) < len(hypothesis):
        reference, hypothesis = hypothesis, reference
    previous = list(range(len(hypothesis) + 1))
    for i, ref_item in enumerate(reference, start=1):
        current = [i]
        for j, hyp_item in enumerate(hypothesis, start=1):
            cost = 0 if ref_item == hyp_item else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def wer(reference: str, hypothesis: str) -> float | None:
    ref = normalize(reference).split()
    hyp = normalize(hypothesis).split()
    if not ref:
        return None
    return edit_distance(ref, hyp) / len(ref)


def cer(reference: str, hypothesis: str) -> float | None:
    ref = normalize(reference).replace(" ", "")
    hyp = normalize(hypothesis).replace(" ", "")
    if not ref:
        return None
    return edit_distance(ref, hyp) / len(ref)
