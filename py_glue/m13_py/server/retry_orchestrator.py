"""R9.3.2 — Retry orchestrator: auto-apply mutations and re-simulate.
@req SR-RETRY-ORCH-001
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .diagnostic import diagnose
from .failure_analyzer import extract_features, suggest_mutations

MAX_RETRIES = 3

# J-GS.2.8 — Per-cell gain-schedule knob detection tolerance. A change
# smaller than this is treated as numerical noise (e.g. JSON round-trip
# rounding) rather than an intentional operator edit; it matches the
# 1e-9 floor used by the matching diagnostic rule (Rule #20 — the same
# threshold both surfaces use, so a "no change" report from one cannot
# disagree with a "changed" report from the other).
_PER_CELL_DELTA_EPS = 1e-9

_PITCH_PARAMS = frozenset({
    "gnc.pitch_rate_kd",
    "gnc.pitch_rate_kp",
    "gnc.gain_schedule_mach1_scale",
    "gnc.feedforward_wind_compensation",
    "gnc.control_authority_limit",
    "aero.cross_wind_gain",
    "sensor.imu_cross_validation_threshold",
})

_THRUST_PARAMS = frozenset({
    "propulsion.thrust_curve_scale",
    "propulsion.burn_time_s",
    "mass.propellant_kg",
    "mass.dry_mass_kg",
    "structure.tvc_throttle_max",
    "aero.drag_coeff_mach1_to_1p5",
    "aero.drag_coeff_subsonic",
    "scheduler.nav_rate_hz",
    "scheduler.control_rate_hz",
    "scheduler.guidance_rate_hz",
    "scheduler.telemetry_rate_hz",
    "scheduler.health_rate_hz",
})


@dataclass
class RetryAttempt:
    attempt_number: int
    mutations_applied: List[Dict[str, Any]]
    root_cause: Optional[str]
    improved: bool
    detail: str


@dataclass
class RetryResult:
    original_root_cause: str
    attempts: List[RetryAttempt]
    final_status: str  # "resolved" | "improved" | "infeasible" | "max_retries"
    total_attempts: int
    infeasibility_recommendation: Optional[str] = None


def _apply_mutation_to_frames(
    frames: List[Dict[str, Any]],
    mutation: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Simulate the effect of a parameter change on telemetry.

    Scaffold for R9.2.5 — real sim call replaces this.
    """
    param = mutation.get("param", "")
    delta = mutation.get("delta", 0.0)
    out = [dict(f) for f in frames]

    if param in _PITCH_PARAMS:
        damping = max(0.3, 1.0 - abs(delta) * 4.0)
        for f in out:
            pitch = f.get("pitch", 90.0)
            f["pitch"] = 90.0 + (pitch - 90.0) * damping
    elif param in _THRUST_PARAMS:
        scale = 1.0 + delta * 0.5
        for f in out:
            if "speed" in f:
                f["speed"] = f["speed"] * scale
            if "alt" in f:
                f["alt"] = f["alt"] * scale
    return out


def run_retry_loop(
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    baseline: Optional[Dict[str, float]] = None,
) -> RetryResult:
    """Run diagnose -> mutate -> re-diagnose up to MAX_RETRIES times.

    Simulated scaffold — each mutation adjusts a copy of real_frames
    via heuristic transforms.  Will be replaced by actual sim calls in R9.2.5.
    """
    report = diagnose(real_frames, expected_frames)

    if not report.failures:
        return RetryResult(
            original_root_cause="none",
            attempts=[],
            final_status="resolved",
            total_attempts=0,
        )

    worst = max(report.failures, key=lambda f: f.confidence)
    original_root_cause = worst.root_cause
    prev_confidence = worst.confidence
    working_frames = copy.deepcopy(real_frames)
    attempts: List[RetryAttempt] = []
    best_confidence = prev_confidence

    for i in range(1, MAX_RETRIES + 1):
        features = extract_features(worst)
        mutations = suggest_mutations(features)

        mutations_applied: List[Dict[str, Any]] = []
        for m in mutations:
            mutation_record = {
                "param": m.param_key,
                "old_value": 0.0,
                "new_value": m.suggested_delta,
                "delta": m.suggested_delta,
            }
            mutations_applied.append(mutation_record)
            working_frames = _apply_mutation_to_frames(
                working_frames, mutation_record,
            )

        new_report = diagnose(working_frames, expected_frames)

        if not new_report.failures:
            attempts.append(RetryAttempt(
                attempt_number=i,
                mutations_applied=mutations_applied,
                root_cause=None,
                improved=True,
                detail="All failures resolved after mutation.",
            ))
            return RetryResult(
                original_root_cause=original_root_cause,
                attempts=attempts,
                final_status="resolved",
                total_attempts=i,
            )

        new_worst = max(new_report.failures, key=lambda f: f.confidence)
        improved = new_worst.confidence < prev_confidence

        if new_worst.confidence < best_confidence:
            best_confidence = new_worst.confidence

        attempts.append(RetryAttempt(
            attempt_number=i,
            mutations_applied=mutations_applied,
            root_cause=new_worst.root_cause,
            improved=improved,
            detail=(
                f"Confidence {prev_confidence:.2f} -> {new_worst.confidence:.2f} "
                f"({'improved' if improved else 'no improvement'})"
            ),
        ))

        prev_confidence = new_worst.confidence
        worst = new_worst

    any_improved = best_confidence < (
        max(report.failures, key=lambda f: f.confidence).confidence
    )

    if not any_improved:
        return RetryResult(
            original_root_cause=original_root_cause,
            attempts=attempts,
            final_status="infeasible",
            total_attempts=MAX_RETRIES,
            infeasibility_recommendation=(
                f"Root cause '{original_root_cause}' persisted through "
                f"{MAX_RETRIES} retry attempts with no measurable improvement. "
                f"Consider redesigning the {original_root_cause} subsystem "
                f"or relaxing the performance constraint."
            ),
        )

    return RetryResult(
        original_root_cause=original_root_cause,
        attempts=attempts,
        final_status="max_retries",
        total_attempts=MAX_RETRIES,
        infeasibility_recommendation=(
            f"Root cause '{original_root_cause}' improved but was not fully "
            f"resolved after {MAX_RETRIES} retries. Best confidence reached: "
            f"{best_confidence:.2f}. Consider increasing max retries or "
            f"applying larger mutations."
        ),
    )


# ── J-GS.2.8 — Per-cell gain-schedule change detection ────────────────────
def detect_per_cell_change(
    prev_tuning: Dict[str, Any],
    new_tuning: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """J-GS.2.8 — Surface per-anchor deltas in ``gnc.gain_schedule_per_cell_scale``.

    The retry loop uses this to attribute a tuning round's effect to SPECIFIC
    (Mach, altitude) cells — not just to "the gain schedule changed". A
    sibling of the scalar ``gnc.gain_schedule_mach1_scale`` delta detection;
    runs ON TOP of, not instead of, the existing retry pipeline (additive,
    Rule #24).

    Returns
    -------
    Empty list if both sides are ``None`` OR no cell moved beyond
    ``_PER_CELL_DELTA_EPS``. Otherwise a list of per-cell change records:

        {"cell_index": int, "prev": float, "new": float, "delta": float}

    Length-mismatch case (the schedule shape changed between rounds — e.g.
    a re-derive expanded the Mach axis) returns a single-element list
    carrying a ``"warning"`` key instead of per-cell records; the caller
    surfaces this to the operator rather than silently aligning indices.
    Missing side defaults to an all-ones array of the OTHER side's length —
    a fresh per-cell scale of ``[1.2, 0.8]`` therefore reports two
    intentional bumps, not "nothing happened because there was no prev".
    """
    prev = prev_tuning.get("gnc.gain_schedule_per_cell_scale")
    new = new_tuning.get("gnc.gain_schedule_per_cell_scale")
    if prev is None and new is None:
        return []
    if prev is None:
        prev = [1.0] * len(new) if isinstance(new, list) and new else []
    if new is None:
        new = [1.0] * len(prev) if isinstance(prev, list) and prev else []
    # Treat non-list inputs as inactive — the diagnostic rule already labels
    # them and emits the readable explanation; the retry path just records
    # "nothing actionable".
    if not isinstance(prev, list) or not isinstance(new, list):
        return []
    if len(prev) != len(new):
        return [{
            "warning": (
                f"length mismatch prev={len(prev)} new={len(new)} "
                "(schedule shape may have changed between tuning rounds)"
            )
        }]
    changes: List[Dict[str, Any]] = []
    for i, (p_raw, n_raw) in enumerate(zip(prev, new)):
        try:
            p = float(p_raw)
            n = float(n_raw)
        except (TypeError, ValueError):
            continue  # silently skip mal-typed entries — they are not deltas
        if abs(p - n) > _PER_CELL_DELTA_EPS:
            changes.append({
                "cell_index": i,
                "prev": p,
                "new": n,
                "delta": n - p,
            })
    return changes
