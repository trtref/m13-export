from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest


TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import compare_frg_replacement_reference as subject


def candidate_from_reference(reference: dict) -> dict:
    return {
        "case_identity": copy.deepcopy(reference["case_identity"]),
        "result": copy.deepcopy(reference["reference_result"]),
    }


def test_identical_replacement_result_passes() -> None:
    reference = subject.load_json(subject.DEFAULT_REFERENCE)
    report = subject.compare(candidate_from_reference(reference), reference)
    assert report["status"] == "pass"
    assert all(report["checks"].values())


def test_position_outside_limit_fails() -> None:
    reference = subject.load_json(subject.DEFAULT_REFERENCE)
    candidate = candidate_from_reference(reference)
    candidate["result"]["terminal_position_m"][0] += 5.001
    report = subject.compare(candidate, reference)
    assert report["status"] == "fail"
    assert report["checks"]["terminal_position_axes"] is False


def test_case_identity_mismatch_fails_loudly() -> None:
    reference = subject.load_json(subject.DEFAULT_REFERENCE)
    candidate = candidate_from_reference(reference)
    candidate["case_identity"]["target_index"] = 2
    with pytest.raises(subject.ComparisonError, match="does not match"):
        subject.compare(candidate, reference)


def test_nonfinite_result_is_rejected() -> None:
    reference = subject.load_json(subject.DEFAULT_REFERENCE)
    candidate = candidate_from_reference(reference)
    candidate["result"]["terminal_error_3d_m"] = float("nan")
    with pytest.raises(subject.ComparisonError, match="must be finite"):
        subject.compare(candidate, reference)
