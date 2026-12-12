from __future__ import annotations

import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parents[2] / "tools" / "bench"
sys.path.insert(0, str(BENCH_DIR))

import m6_diarization_eval  # noqa: E402
import m6_summary_eval  # noqa: E402


def test_summary_eval_reports_coverage_and_unsupported_claims() -> None:
    artifact = {
        "result": {
            "decisions": [
                {"text": "Desplegar el viernes", "segment_ids": [0]},
                {"text": "Sin cita", "segment_ids": [99]},
            ],
            "action_items": [
                {
                    "task": "Preparar el release",
                    "owner": "Ana",
                    "due_date": "2026-12-20",
                    "segment_ids": [1],
                }
            ],
            "topics": [],
            "open_questions": [],
        }
    }
    result_doc = {
        "segments": [
            {"index": 0, "text": "Decidimos desplegar el viernes"},
            {"index": 1, "text": "Ana prepara el release el 2026-12-20"},
        ]
    }
    reference = {
        "decisions": [
            {"text": "Desplegar el viernes"},
            {"text": "Contratar a dos personas"},
        ],
        "actions": [
            {"task": "Preparar el release", "owner": "Ana", "due_date": "2026-12-20"},
            {"task": "Revisar el presupuesto", "owner": "Luis", "due_date": None},
        ],
    }
    report = m6_summary_eval.evaluate(artifact, result_doc, reference)
    assert report["coverage"]["decisions_covered"] == 1
    assert report["coverage"]["decisions_omitted"] == 1
    assert report["traceability"]["unsupported_items"] == 1
    assert abs(report["traceability"]["ratio"] - (2 / 3)) < 1e-9
    assert report["owners"]["correct"] == 1
    assert report["owners"]["recall"] == 0.5
    assert report["dates"]["correct"] == 1
    assert report["human_review_required"] is True
    assert report["human_review"] is None


def test_summary_eval_accepts_a_separate_human_review() -> None:
    artifact = {"result": {"decisions": [], "actions": [], "topics": [], "open_questions": []}}
    human = {"items": [{"id": 1, "verdict": "supported"}, {"id": 2, "verdict": "unsupported"}]}
    report = m6_summary_eval.evaluate(artifact, {"segments": []}, {}, human)
    assert report["human_review_required"] is False
    assert report["human_review"]["supported"] == 1
    assert report["human_review"]["unsupported"] == 1


def test_diarization_eval_is_label_invariant_and_counts_false_alarm() -> None:
    reference = [
        {"start": 0.5, "end": 1.5, "speaker": "A"},
        {"start": 1.5, "end": 2.5, "speaker": "B"},
    ]
    predicted = [
        {"start": 0.5, "end": 1.5, "speaker": "S2"},
        {"start": 1.5, "end": 2.5, "speaker": "S1"},
    ]
    report = m6_diarization_eval.evaluate(predicted, reference, collar_s=0.0)
    assert report["der"] == 0.0
    assert report["mapping"] == {"S2": "A", "S1": "B"}

    noisy = [*predicted, {"start": 3.0, "end": 3.5, "speaker": "S1"}]
    report = m6_diarization_eval.evaluate(noisy, reference, collar_s=0.0)
    assert report["false_alarm_s"] > 0
    assert report["der"] > 0


def test_diarization_eval_uses_an_optimal_assignment_not_greedy() -> None:
    reference = [
        {"start": 0.0, "end": 10.0, "speaker": "A"},
        {"start": 10.0, "end": 20.0, "speaker": "B"},
    ]
    # Greedy would map X to A (10 s) and leave Y unmapped; the optimal
    # assignment is X->B (9 s) plus Y->A (9 s).
    predicted = [
        {"start": 0.0, "end": 19.0, "speaker": "X"},
        {"start": 0.0, "end": 9.0, "speaker": "Y"},
    ]
    report = m6_diarization_eval.evaluate(predicted, reference, collar_s=0.0)
    assert report["mapping_method"] == "hungarian"
    assert report["mapping"] == {"X": "B", "Y": "A"}
    assert report["der"] > 0
    assert report["overlap_ref_s"] == 0.0
