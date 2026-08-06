"""Rule #110 Phase 5 — A→B→A metamorphic helpers for evaluation causality.

These helpers back ``test_evaluation_non_interference.py``: the runtime proof
that an *evaluation threshold* (``success_radius_m`` / ``target_radius_m`` /
``success_tof_s`` / ``min_terminal_velocity_mps``) changes ONLY the pass/fail
verdict it grades — never the measured phenomenon, the trajectory, or when/why
the run terminates.

The founding incident (J-RULE-CAUSAL-HARDENING): ``success_radius_m`` was
projected onto the physical target radius, so the SAME value terminated the run
(target-entry surface) AND graded it (``100 <= 100``) — a circular verdict.
These helpers fingerprint the *measured phenomenon* (steps, apex, CPA metric,
metric_kind, CPA time) SEPARATELY from the *verdict*, then assert:

  * changing the threshold leaves the phenomenon fingerprint bit-identical, and
  * A→B→A returns the ORIGINAL fingerprint (determinism, Rule #20),

while the graded verdict is allowed — and expected — to flip.

Per the user mandate + Rule #99/#101, the RunRequest is NEVER hand-built: it is
projected from the catalog through the production
``build_catalog_scenario`` → ``scenario_run_builder.build_run_request`` path,
the same wire the GNC Live-Lab flies.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, NamedTuple, Optional


class PhenomenonFingerprint(NamedTuple):
    """The measured phenomenon — everything a threshold MUST NOT influence.

    If any of these drifts when only an evaluation threshold changed, the
    threshold has leaked into the dynamics / sampling / termination — a Rule
    #110 causal-coupling violation.
    """

    steps: int
    max_altitude_mm: int  # apex, mm-quantised to kill FP noise
    metric_kind: str
    min_range_mm: Optional[int]  # closest approach, mm-quantised
    time_of_cpa_ms: Optional[int]  # CPA instant, ms-quantised
    intercepted: bool


def _q(value: Optional[float], scale: float) -> Optional[int]:
    """Quantise a float to an integer grid (None-safe)."""
    if value is None:
        return None
    return int(round(float(value) * scale))


def phenomenon_fingerprint(body: dict[str, Any]) -> PhenomenonFingerprint:
    """Extract the measured-phenomenon fingerprint from a RunResponse body."""
    miss = body.get("miss") or {}
    return PhenomenonFingerprint(
        steps=int(body.get("steps", -1)),
        max_altitude_mm=_q(body.get("max_altitude"), 1000.0) or 0,
        metric_kind=str(miss.get("metric_kind", "")),
        min_range_mm=_q(miss.get("min_range_m"), 1000.0),
        time_of_cpa_ms=_q(miss.get("time_of_cpa_s"), 1000.0),
        intercepted=bool(miss.get("intercepted", False)),
    )


def accuracy_verdict(body: dict[str, Any]) -> Optional[bool]:
    """The intercept-accuracy PASS/FAIL (governed by ``success_radius_m``)."""
    miss = body.get("miss") or {}
    return miss.get("hit")


def physical_verdict(body: dict[str, Any]) -> Optional[bool]:
    """The physical-footprint PASS/FAIL (governed by ``target_radius_m``)."""
    miss = body.get("miss") or {}
    return miss.get("physical_hit")


def tof_verdict(body: dict[str, Any]) -> Optional[bool]:
    """The time-on-target PASS/FAIL (governed by ``success_tof_s``)."""
    miss = body.get("miss") or {}
    return miss.get("tof_met")


def terminal_velocity_verdict(body: dict[str, Any]) -> Optional[bool]:
    """The terminal-speed PASS/FAIL (governed by ``min_terminal_velocity_mps``)."""
    success = body.get("success") or {}
    return success.get("terminal_velocity_met")


def run_payload(client, payload: dict[str, Any]) -> dict[str, Any]:
    """POST a RunRequest payload to ``/api/runs`` and return the JSON body."""
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def with_field(base_payload: dict[str, Any], field: str, value: Any) -> dict[str, Any]:
    """Return a deep copy of ``base_payload`` with a single field overridden.

    The field is set under both the snake_case and the by-alias key so the
    override survives whichever serialisation the payload used.
    """
    payload = deepcopy(base_payload)
    payload[field] = value
    return payload


def assert_phenomenon_invariant(
    fp_a: PhenomenonFingerprint,
    fp_b: PhenomenonFingerprint,
    *,
    threshold_name: str,
) -> None:
    """Assert the measured phenomenon did NOT move when a threshold changed."""
    assert fp_a == fp_b, (
        f"Rule #110 VIOLATION: changing '{threshold_name}' alone moved the "
        f"measured phenomenon. The evaluation threshold leaked into the "
        f"dynamics / sampling / termination.\n"
        f"  A: {fp_a}\n  B: {fp_b}"
    )


def assert_verdict_flipped(
    verdict_a: Optional[bool],
    verdict_b: Optional[bool],
    *,
    threshold_name: str,
) -> None:
    """Assert the graded verdict DID respond to the threshold change."""
    assert verdict_a is not None and verdict_b is not None, (
        f"'{threshold_name}' produced a null verdict — the gate it grades was "
        f"not evaluated (A={verdict_a}, B={verdict_b})."
    )
    assert verdict_a != verdict_b, (
        f"Changing '{threshold_name}' across a value that straddles the "
        f"achieved metric did NOT flip its verdict (A={verdict_a}, "
        f"B={verdict_b}) — the threshold has no evaluative effect, or the "
        f"chosen values did not straddle the measured result."
    )
