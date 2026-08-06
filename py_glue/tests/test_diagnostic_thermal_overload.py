"""J-R9.0-NEW-15 — ``_rule_thermal_overload`` detects TPS overload runs.

This is the **fifteenth** diagnostic rule (after ``_rule_dsmac_fix_quality``
from the previous batch) and the first rule that attributes a structural
failure rather than a seeker / propulsion / GNC one. The R3.8.8 ablation
integrator computes the running heat-flux integral at the stagnation
point and produces an ``AblationReport`` (schemas.py:999-1024) at the
end of every run with ``enable_ablation=True``. This rule turns that
report into a diagnostic verdict on whether the heat shield would have
survived: burn-through, < 20 % remaining, 20-40 % warning, or
disproportionate mass loss. The suggested-action pair branches on the
current material — recommending a thicker layer + ladder upgrade for
anything below carbon-carbon, and recommending a peak-Mach reduction
when already on carbon-carbon (no further material upgrade available).

The fifteen tests below cover:

  1. Positive — ``burn_through=True`` → ``warn`` + confidence 0.95.
  2. Positive — ``fraction_remaining < 0.20`` → ``warn`` + scaling
     confidence (condition B, "tps_critically_thin").
  3. Positive — ``0.20 ≤ fraction_remaining < 0.40`` → ``advice`` +
     capped confidence (condition C, "tps_warning_thin").
  4. Negative — healthy TPS (``fraction_remaining >= 0.40`` +
     ``burn_through=False`` + reasonable mass loss) → silent.
  5. Negative — no ablation field on any frame and no kwarg → silent.
  6. Acquisition path — ``ablation_report`` kwarg fires the rule
     even with an empty frame list (preferred path from ``/api/runs``
     when ``RunResponse.ablation`` is non-null).
  7. Acquisition path — frame-level ``ablation`` dict wins; the LAST
     frame that carries an ablation snapshot is the one consumed
     (matches AblationReport's "final state" semantics).
  8. Positive — ``final_mass_loss_kg > 0.5 * rocket_mass_dry_kg`` →
     ``warn`` + confidence 0.80 (condition D, "mass_loss_disproportionate").
  9. Suggested actions — non-carbon-carbon material → emits
     ``thermal.tps_thickness_mm`` (+1) AND ``thermal.material_choice``
     (+1). Both keys resolve to ``tuning.BASELINE``.
 10. Suggested actions — carbon-carbon material → emits
     ``thermal.tps_thickness_mm`` (+1) AND ``aero.peak_mach_limit``
     (−1). ``thermal.material_choice`` is NOT emitted (no further
     ladder upgrade available).
 11. Registration — ``_rule_thermal_overload`` is wired into
     ``diagnostic._RULES`` at position 14 (15th rule overall).
 12. Serialisation — ``DiagnosticReport.to_dict()`` round-trip
     preserves the new failure code + all six evidence rows.
 13. Co-existence — a log that triggers BOTH ``thermal_overload``
     AND ``seeker_lock_instability`` yields both failures (neither
     rule suppresses the other; structural and seeker channels are
     orthogonal).
 14. Narration — ``_FAILURE_BLURB`` carries EN + AR copy for the
     new code, both naming TPS / thermal so the operator immediately
     recognises the subsystem under discussion.
 15. Confidence monotonicity — fraction=0.18 vs fraction=0.05 →
     the second has higher confidence (the rule scales confidence
     with how deep the TPS crossed the 0.20 floor).

@req SR-DIAG-THERMAL-001
"""
from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
M13_PY_DIR = PY_GLUE / "m13_py"
for _p in (str(PY_GLUE), str(M13_PY_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
# The bundled `jihad_py` .so in this checkout pre-dates the R10
# air-breathing engine bindings (ramjet / scramjet / airbreath), so
# `m13_py/__init__.py` fails at import with `AttributeError: module
# 'jihad_py' has no attribute 'airbreath'`. The diagnostic engine is
# pure Python and never touches any native binding — stubbing the three
# missing attributes here lets `m13_py.server.diagnostic`,
# `m13_py.server.tuning`, and `m13_py.server.narration` resolve without
# rebuilding the C++ extension. The stub is local to this test module;
# production code is untouched.
try:  # pragma: no cover — guards against environments with a fresh .so
    import jihad_py as _native  # noqa: E402

    for _attr in ("airbreath", "ramjet", "scramjet"):
        if not hasattr(_native, _attr):
            setattr(_native, _attr, types.SimpleNamespace())
except Exception:  # pragma: no cover — fall through to the real import error
    pass

from m13_py.server import diagnostic, narration, tuning  # noqa: E402


# ---------------------------------------------------------------------------
# Frame + report fabricators
#
# The rule consumes a SINGLE end-of-run snapshot (AblationReport),
# either as the ``ablation_report`` kwarg or as the ``ablation`` dict
# attached to the LAST frame that carries it. So every test stitches
# together a generic cruise log and decides between:
#   * attaching the ablation dict to the final frame (frame-walk path), or
#   * leaving frames bare and passing the report directly (kwarg path).
# Both paths exercise the same condition/severity ladder, so a single
# fabricator covers all 15 tests below.
# ---------------------------------------------------------------------------

_DT = 0.05        # 20 Hz, matches the simulator's default telemetry rate
_T_START = 5.0    # cruise window begins 5 s into the flight


def _make_ablation_dict(
    *,
    material: str = "pica",
    fraction_remaining: float = 0.5,
    burn_through: bool = False,
    final_mass_loss_kg: float = 0.1,
    final_recession_m: float = 0.003,
    final_cg_shift_x_m: float = 0.0,
) -> Dict[str, object]:
    """Construct an AblationReport-shaped dict (mirrors schemas.py:999-1024).

    Every field defaults to a "healthy run" value so a test that
    overrides only one knob still produces a deterministically silent
    snapshot for the un-overridden fields. ``fraction_remaining=0.5``
    sits squarely in the safe band (>= 0.40), ``burn_through=False``
    bypasses condition A, and ``final_mass_loss_kg=0.1`` is well
    below any reasonable 0.5 × dry-mass threshold.
    """
    return {
        "material": material,
        "fraction_remaining": fraction_remaining,
        "burn_through": burn_through,
        "final_mass_loss_kg": final_mass_loss_kg,
        "final_recession_m": final_recession_m,
        "final_cg_shift_x_m": final_cg_shift_x_m,
    }


def _frame(
    t: float,
    *,
    ablation: Optional[Dict[str, object]] = None,
    seeker_active: bool = False,
    seeker_locked: bool = True,
    phase: str = "coast",
) -> Dict[str, object]:
    """Build one synthetic telemetry frame for the thermal-overload suite.

    The ``ablation`` kwarg is the primary lever: when ``None`` (default)
    the frame omits the ``"ablation"`` key entirely, exercising the
    "no telemetry" silent branch. The seeker fields are off by default
    so only the co-existence test (#13) opts in to exercise the
    ``_rule_seeker_lock_loss`` co-fire path.
    """
    f: Dict[str, object] = {
        "t": t,
        "alt": 5_000.0,
        "speed": 1_500.0,
        "vz": 0.0,
        "g": 1.0,
        "q": 50_000.0,
        "thrust": 0.0,
        "pitch": 5.0,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": phase,
    }
    if ablation is not None:
        f["ablation"] = ablation
    if seeker_active:
        f["seeker_active"] = True
        f["seeker_locked"] = seeker_locked
    return f


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> List[Dict[str, object]]:
    """Reference log with no ablation / seeker telemetry — every R9
    rule (including ``_rule_thermal_overload``) must stay silent on
    this trace.
    """
    boost = [
        {
            "t": 0.05 * i, "alt": 5.0 * (0.05 * i) ** 2, "speed": 10.0 * 0.05 * i,
            "vz": 10.0 * 0.05 * i, "g": 1.5, "q": 1_000.0 * 0.05 * i, "thrust": 800.0,
            "pitch": 90.0, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        }
        for i in range(1, n_boost + 1)
    ]
    coast_t0 = 0.05 * n_boost
    coast = [
        {
            "t": coast_t0 + 0.10 * i,
            "alt": 500.0 + 80.0 * (coast_t0 + 0.10 * i - 5.0),
            "speed": 50.0, "vz": 40.0 - 9.81 * (coast_t0 + 0.10 * i - 5.0),
            "g": 1.0, "q": 5_000.0, "thrust": 0.0,
            "pitch": 85.0, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "coast",
        }
        for i in range(1, n_coast + 1)
    ]
    return boost + coast


def _build_log_with_final_ablation(
    n_frames: int = 30,
    *,
    ablation: Optional[Dict[str, object]] = None,
) -> List[Dict[str, object]]:
    """Generic cruise log; attaches ``ablation`` to the LAST frame only.

    Mirrors how the simulator threads the AblationReport into a real
    telemetry stream — the running integrator emits its final state
    once the integration ends, so only the closing frame carries the
    ``ablation`` snapshot. The frame-walk path in
    ``_extract_ablation_report`` finds it on the first reverse-iteration
    hit.
    """
    frames: List[Dict[str, object]] = []
    for i in range(n_frames):
        t = _T_START + i * _DT
        is_last = i == n_frames - 1
        frames.append(_frame(t, ablation=ablation if is_last else None))
    return frames


# ===========================================================================
# 1. Burn-through → warn, confidence 0.95
# ===========================================================================
def test_rule_fires_on_burn_through() -> None:
    """``burn_through=True`` is the smoking gun: in a real flight the
    bare structure would be exposed to hypersonic stagnation heating
    and the rocket would not survive. Severity = ``warn`` with
    deterministic confidence (0.95 — the bool removes the
    interpretation step that the fraction-based conditions need)."""
    ab = _make_ablation_dict(
        burn_through=True,
        fraction_remaining=0.0,
        material="pica",
    )
    real = _build_log_with_final_ablation(n_frames=20, ablation=ab)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "thermal_overload"]
    assert fails, (
        "thermal_overload must fire on burn_through=True; got: "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = fails[0]
    assert f.root_cause == "structure"
    assert f.severity == "warn"
    assert f.confidence == pytest.approx(0.95, abs=1e-9)
    # Title and detail must explicitly name burn-through so the
    # operator skimming the UI immediately recognises the worst case.
    title_lower = f.title.lower()
    assert "burn" in title_lower or "thermal" in title_lower
    assert "burn" in f.detail.lower()


# ===========================================================================
# 2. fraction_remaining < 0.20 → warn (condition B, scaling confidence)
# ===========================================================================
def test_rule_fires_on_critically_thin_tps() -> None:
    """At ``fraction_remaining=0.10`` (50 % of the way through the
    critical band 0.00..0.20) the rule fires as ``warn`` with
    confidence = 0.60 + (0.20 − 0.10) × 2 = 0.80. The 0.20 floor is
    chosen because any contingency (unplanned attitude excursion,
    extended cruise) would exhaust the remaining margin."""
    ab = _make_ablation_dict(
        fraction_remaining=0.10,
        burn_through=False,
    )
    real = _build_log_with_final_ablation(n_frames=20, ablation=ab)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "thermal_overload"]
    assert fails
    f = fails[0]
    assert f.root_cause == "structure"
    assert f.severity == "warn"
    assert f.confidence == pytest.approx(0.80, abs=1e-9)
    # The condition label must surface in the detail so the operator
    # knows which gate fired without inspecting evidence rows.
    detail_lower = f.detail.lower()
    assert "20" in detail_lower or "critical" in detail_lower or "thicken" in detail_lower


# ===========================================================================
# 3. 0.20 <= fraction_remaining < 0.40 → advice (condition C)
# ===========================================================================
def test_rule_fires_on_warning_thin_tps() -> None:
    """At ``fraction_remaining=0.30`` (mid-warning-band) the rule
    fires as ``advice`` rather than ``warn`` — the TPS finished
    operational but with zero headroom for the next iteration.
    Confidence = min(0.70, 0.40 + (0.40 − 0.30)) = 0.50, capped at
    0.70 so condition-C entries never out-rank condition-A/B
    entries from the same engagement."""
    ab = _make_ablation_dict(
        fraction_remaining=0.30,
        burn_through=False,
    )
    real = _build_log_with_final_ablation(n_frames=20, ablation=ab)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "thermal_overload"]
    assert fails
    f = fails[0]
    assert f.root_cause == "structure"
    assert f.severity == "advice"
    assert f.confidence == pytest.approx(0.50, abs=1e-9)


# ===========================================================================
# 4. Healthy TPS → silent
# ===========================================================================
def test_rule_silent_on_healthy_tps() -> None:
    """``fraction_remaining=0.50`` (above the 0.40 advice gate),
    ``burn_through=False``, and trivial mass loss (0.1 kg with no
    rocket_mass_dry_kg passed via diagnose()) → every gate misses
    and the rule short-circuits to None."""
    ab = _make_ablation_dict(
        fraction_remaining=0.50,
        burn_through=False,
        final_mass_loss_kg=0.1,
    )
    real = _build_log_with_final_ablation(n_frames=20, ablation=ab)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "thermal_overload"]
    assert not fails, (
        "thermal_overload must stay silent when TPS finished healthy "
        f"(fraction=0.50, burn_through=False); got: {fails}"
    )


# ===========================================================================
# 5. No ablation telemetry → silent
# ===========================================================================
def test_rule_silent_without_ablation_telemetry() -> None:
    """Legacy runs (``enable_ablation=False``) emit no ablation field
    on any frame and the ``/api/runs`` payload's ``RunResponse.ablation``
    is null. Both the frame-walk and the kwarg paths return None
    and the rule short-circuits — guarantees the rule does not
    suddenly start firing on pre-R3.8.8 simulator traces."""
    real = _build_log_with_final_ablation(n_frames=20, ablation=None)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "thermal_overload"]
    assert not fails, (
        "thermal_overload must stay silent on pre-R3.8.8 logs; got: "
        f"{fails}"
    )

    # Helper-level contract — None on a log with no ablation snapshot.
    assert diagnostic._extract_ablation_report(real) is None
    # And explicit kwarg=None preserves the None result.
    assert diagnostic._extract_ablation_report(real, ablation_report=None) is None


# ===========================================================================
# 6. Kwarg path — ``ablation_report`` fires the rule with empty frames
# ===========================================================================
def test_rule_reads_ablation_report_kwarg() -> None:
    """The preferred acquisition path: ``/api/runs`` returns
    ``RunResponse.ablation`` as a single end-of-run summary; the
    diagnose() caller forwards it via ``ablation_report=...`` kwarg.
    The rule must fire on the kwarg alone (no frame walk needed)
    so the report-level path works even when telemetry frames are
    not retained (e.g. quick parametric sweeps)."""
    ab = _make_ablation_dict(fraction_remaining=0.05, burn_through=False)
    empty = diagnostic.analyse([])
    out = diagnostic._rule_thermal_overload(
        empty, empty, [], [],
        events=None,
        ablation_report=ab,
    )
    assert out is not None, (
        "rule must fire on kwarg-supplied ablation_report even with "
        "an empty frame list"
    )
    assert out.code == "thermal_overload"
    assert out.root_cause == "structure"
    assert out.severity == "warn"
    # Helper-level contract too — the kwarg short-circuits any
    # frame walk.
    extracted = diagnostic._extract_ablation_report([], ablation_report=ab)
    assert extracted is ab


# ===========================================================================
# 7. Frame walk — last frame's ablation dict wins
# ===========================================================================
def test_rule_reads_ablation_from_last_frame() -> None:
    """When no kwarg is provided, the helper walks frames in reverse
    and returns the first ablation snapshot it finds. This matches
    AblationReport's "final state" semantics: the *closing* frame's
    snapshot is the one consumed, not an early-cruise intermediate.
    Tested by putting a "healthy" snapshot at frame 0 and a "critical"
    snapshot at frame 19 — the rule must fire on the critical one."""
    healthy = _make_ablation_dict(fraction_remaining=0.9)
    critical = _make_ablation_dict(fraction_remaining=0.10)
    frames: List[Dict[str, object]] = []
    for i in range(20):
        t = _T_START + i * _DT
        ab: Optional[Dict[str, object]] = None
        if i == 0:
            ab = healthy
        elif i == 19:
            ab = critical
        frames.append(_frame(t, ablation=ab))

    # Helper-level — reverse-walk returns the critical (last) snapshot,
    # NOT the healthy (first) snapshot.
    extracted = diagnostic._extract_ablation_report(frames)
    assert extracted is critical, (
        "helper must return the last frame's ablation dict, not the "
        f"first; got: {extracted}"
    )

    # End-to-end — diagnose() uses the critical snapshot via the
    # frame-walk path, so the rule fires on fraction=0.10.
    report = diagnostic.diagnose(frames, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "thermal_overload"]
    assert fails, (
        "rule must fire on the last-frame snapshot; got: "
        f"{[f.code for f in report.failures]}"
    )
    flat = " ".join(fails[0].evidence)
    assert "0.100" in flat, (
        "evidence must reflect the last-frame fraction (0.10), not "
        f"the first frame's 0.9; evidence: {fails[0].evidence}"
    )


# ===========================================================================
# 8. Mass loss disproportionate → warn (condition D, confidence 0.80)
# ===========================================================================
def test_rule_fires_on_mass_loss_disproportionate() -> None:
    """Condition D is the sanity check: real-world TPS is < 10 % of
    dry mass, so > 50 % loss indicates a simulator misconfiguration
    or an extreme over-design. Severity = ``warn`` with confidence
    0.80. The rule needs both ``rocket_mass_dry_kg`` and
    ``ablation_report`` as kwargs (``diagnose()`` does not forward
    rocket_mass_dry_kg yet, so this gate is exercised via direct
    call from the report-level acquisition path)."""
    ab = _make_ablation_dict(
        fraction_remaining=0.60,  # above the advice gate (silences A/B/C)
        burn_through=False,
        final_mass_loss_kg=10.0,
        material="silica-phenolic",
    )
    empty = diagnostic.analyse([])
    out = diagnostic._rule_thermal_overload(
        empty, empty, [], [],
        ablation_report=ab,
        rocket_mass_dry_kg=10.0,  # so 0.5 × 10 = 5 kg threshold; 10 > 5 → fires
    )
    assert out is not None, (
        "rule must fire when mass loss exceeds 50 % of dry mass"
    )
    assert out.code == "thermal_overload"
    assert out.root_cause == "structure"
    assert out.severity == "warn"
    assert out.confidence == pytest.approx(0.80, abs=1e-9)
    # Condition label must surface in the title for skimmability.
    title_lower = out.title.lower()
    assert "mass" in title_lower or "disproportionate" in title_lower
    # Anti-regression: when rocket_mass_dry_kg=0 the gate must NOT fire
    # (avoids false positives in legacy callers that do not pass it).
    out_zero_mass = diagnostic._rule_thermal_overload(
        empty, empty, [], [],
        ablation_report=ab,
        rocket_mass_dry_kg=0.0,
    )
    assert out_zero_mass is None, (
        "condition D must stay silent when rocket_mass_dry_kg=0 (no "
        "ratio to compare against); got: "
        f"{out_zero_mass and out_zero_mass.code}"
    )


# ===========================================================================
# 9. Suggested actions for non-carbon-carbon material
# ===========================================================================
def test_suggested_actions_carry_baseline_keys_for_non_carbon_carbon() -> None:
    """Material ``pica`` sits below carbon-carbon on the ladder, so
    the rule recommends the "thicken + upgrade material" pair:
    ``thermal.tps_thickness_mm`` (+1) and ``thermal.material_choice``
    (+1). ``aero.peak_mach_limit`` must NOT appear (that branch is
    reserved for carbon-carbon where ladder upgrades are exhausted).
    Both emitted keys must resolve to ``tuning.BASELINE`` so the
    patch generator can apply them — otherwise the actions are
    dropped silently downstream."""
    ab = _make_ablation_dict(
        material="pica",
        fraction_remaining=0.10,
        burn_through=False,
    )
    real = _build_log_with_final_ablation(n_frames=20, ablation=ab)
    report = diagnostic.diagnose(real, _build_nominal_log())
    f = next(x for x in report.failures if x.code == "thermal_overload")

    by_key = {a.param_key: a for a in f.suggested_actions}
    assert "thermal.tps_thickness_mm" in by_key, by_key
    assert "thermal.material_choice" in by_key, by_key
    assert "aero.peak_mach_limit" not in by_key, (
        "non-carbon-carbon material must NOT recommend peak_mach_limit "
        "(that branch is reserved for the ladder-exhausted case)"
    )
    assert by_key["thermal.tps_thickness_mm"].direction == pytest.approx(+1.0)
    assert by_key["thermal.material_choice"].direction == pytest.approx(+1.0)

    # Anti-orphan: every key must exist in BASELINE so
    # tuning.generate_patch does not silently drop the action.
    for key in by_key:
        assert key in tuning.BASELINE, (
            f"suggested_action param_key {key!r} is not in "
            "tuning.BASELINE — the action would not resolve to a "
            "tunable knob"
        )

    # Rationale for the material action must name the current material
    # and reference the ladder so the operator understands the next step.
    material_rationale = by_key["thermal.material_choice"].rationale.lower()
    assert "pica" in material_rationale
    assert "carbon" in material_rationale


# ===========================================================================
# 10. Suggested actions for carbon-carbon → peak_mach_limit instead
# ===========================================================================
def test_suggested_actions_recommend_peak_mach_for_carbon_carbon() -> None:
    """Material ``carbon-carbon`` is the top of the ladder — no
    further upgrade available. The rule swaps the material-choice
    action for ``aero.peak_mach_limit`` (direction = −1) which
    reduces the stagnation-point heat-flux integral over the flight.
    ``thermal.material_choice`` must NOT appear (would recommend
    upgrading past the top of the ladder, a no-op for the patch
    generator)."""
    ab = _make_ablation_dict(
        material="carbon-carbon",
        fraction_remaining=0.10,
        burn_through=False,
    )
    real = _build_log_with_final_ablation(n_frames=20, ablation=ab)
    report = diagnostic.diagnose(real, _build_nominal_log())
    f = next(x for x in report.failures if x.code == "thermal_overload")

    by_key = {a.param_key: a for a in f.suggested_actions}
    assert "thermal.tps_thickness_mm" in by_key, by_key
    assert "aero.peak_mach_limit" in by_key, by_key
    assert "thermal.material_choice" not in by_key, (
        "carbon-carbon must NOT recommend material upgrade (already "
        "at the top of the ladder); got: "
        f"{[a.param_key for a in f.suggested_actions]}"
    )
    assert by_key["thermal.tps_thickness_mm"].direction == pytest.approx(+1.0)
    assert by_key["aero.peak_mach_limit"].direction == pytest.approx(-1.0)

    # Anti-orphan: every key must exist in BASELINE.
    for key in by_key:
        assert key in tuning.BASELINE, (
            f"suggested_action param_key {key!r} is not in tuning.BASELINE"
        )

    # The peak-Mach rationale must explain *why* this branch is taken
    # (so the operator does not interpret it as a generic recommendation).
    mach_rationale = by_key["aero.peak_mach_limit"].rationale.lower()
    assert "carbon" in mach_rationale or "strongest" in mach_rationale


# ===========================================================================
# 11. Registered in _RULES at position 14 (15th overall)
# ===========================================================================
def test_rule_registered_in_rules_tuple() -> None:
    """Without registration the rule lives in module scope but is
    never invoked by ``diagnose()`` — the most common new-rule
    regression. Lock the position in deterministically: the new
    rule lives at ``_RULES[14]`` (15th entry, 0-indexed), with the
    14 prior rules unchanged."""
    assert diagnostic._rule_thermal_overload in diagnostic._RULES
    assert diagnostic._RULES[14] is diagnostic._rule_thermal_overload
    assert len(diagnostic._RULES) >= 15
    # The previous rule (#14 in the tuple, _rule_dsmac_fix_quality)
    # must still sit at position 13 — guards against an accidental
    # reorder that pushes the seeker rule out from under its own
    # test suite.
    assert diagnostic._RULES[13] is diagnostic._rule_dsmac_fix_quality


# ===========================================================================
# 12. DiagnosticReport.to_dict() round-trip preserves the new code
# ===========================================================================
def test_to_dict_serialises_thermal_overload() -> None:
    """The JSON wire format used by ``/api/gcs/.../diagnose`` must
    carry the new failure end-to-end: code, rootCause, severity,
    every evidence row, and the two suggestedActions with their
    paramKey + direction fields. Test the frame-walk path so the
    serialisation contract is locked in for the production flow."""
    ab = _make_ablation_dict(
        material="pica",
        fraction_remaining=0.10,
        burn_through=False,
        final_mass_loss_kg=0.5,
        final_recession_m=0.012,
    )
    real = _build_log_with_final_ablation(n_frames=20, ablation=ab)
    report = diagnostic.diagnose(real, _build_nominal_log())
    payload = report.to_dict()

    entries = [
        f for f in payload["failures"] if f["code"] == "thermal_overload"
    ]
    assert entries, (
        "thermal_overload must appear in serialised report; got: "
        f"{[f['code'] for f in payload['failures']]}"
    )
    entry = entries[0]
    assert entry["rootCause"] == "structure"
    assert entry["severity"] == "warn"
    assert isinstance(entry["evidence"], list) and entry["evidence"]
    flat = " ".join(entry["evidence"])
    for marker in (
        "material",
        "finalMassLossKg",
        "finalRecessionM",
        "fractionRemaining",
        "burnThrough",
        "conditionLabel",
    ):
        assert marker in flat, (
            f"missing evidence row '{marker}': {entry['evidence']}"
        )
    assert isinstance(entry["suggestedActions"], list)
    assert len(entry["suggestedActions"]) == 2
    action_keys = {a["paramKey"] for a in entry["suggestedActions"]}
    # Material is `pica` so the non-carbon-carbon branch fires.
    assert action_keys == {
        "thermal.tps_thickness_mm",
        "thermal.material_choice",
    }


# ===========================================================================
# 13. Co-existence — thermal_overload AND seeker_lock_instability both fire
# ===========================================================================
def test_coexists_with_other_rules() -> None:
    """A log that exhibits BOTH a TPS overload AND a sustained seeker
    lock loss should produce BOTH failures — neither rule suppresses
    the other. Structural (thermal_overload) and seeker
    (seeker_lock_instability) channels are orthogonal: a missile
    can lose lock for radiometric reasons while the heat shield is
    independently being eaten by stagnation heating."""
    ab = _make_ablation_dict(
        material="pica",
        fraction_remaining=0.10,
        burn_through=False,
    )
    # Build a 20-frame log; every frame is seeker_active+unlocked so
    # the lock-loss rule sees > 50 % unlock fraction. Only the last
    # frame carries the ablation snapshot so the thermal rule reads
    # it via the frame-walk path.
    frames: List[Dict[str, object]] = []
    for i in range(20):
        t = _T_START + i * _DT
        is_last = i == 19
        frames.append(
            _frame(
                t,
                ablation=ab if is_last else None,
                seeker_active=True,
                seeker_locked=False,
            )
        )

    report = diagnostic.diagnose(frames, _build_nominal_log())
    codes = {f.code for f in report.failures}
    assert "thermal_overload" in codes, (
        f"thermal_overload must fire alongside the seeker rule; got "
        f"codes={codes}"
    )
    assert "seeker_lock_instability" in codes, (
        f"seeker_lock_instability must fire when seeker is unlocked "
        f"for > 50 % of engagement; got codes={codes}"
    )

    # Two distinct root causes (structure + seeker) — a downstream
    # failure_analyzer can group them under separate subsystem
    # sections in the UI.
    root_causes = {f.root_cause for f in report.failures}
    assert "structure" in root_causes
    assert "seeker" in root_causes


# ===========================================================================
# 14. Narration carries EN + AR copy for the new code
# ===========================================================================
def test_narration_has_en_and_ar_blurb_for_thermal_overload() -> None:
    """Rule #11 (documentation-as-code): every rule that ships a new
    failure code must also ship a Narrative blurb so the operator UI
    can render a localised explanation rather than the raw detail
    sentence. Both copies must name TPS / thermal so the operator
    skimming the UI immediately recognises the subsystem."""
    blurb = narration._FAILURE_BLURB.get("thermal_overload")
    assert blurb is not None, "_FAILURE_BLURB missing thermal_overload entry"
    assert "en" in blurb and "ar" in blurb
    assert len(blurb["en"]) > 80, "EN blurb too short — must explain the fix"
    assert len(blurb["ar"]) > 80, "AR blurb too short — must explain the fix"

    en_lower = blurb["en"].lower()
    # The EN copy must name the subsystem under discussion.
    assert "tps" in en_lower or "thermal" in en_lower or "heat shield" in en_lower
    # And reference at least one of the corrective levers so the
    # next-step direction is obvious from the headline alone.
    assert (
        "carbon" in en_lower
        or "mach" in en_lower
        or "thicken" in en_lower
        or "burn" in en_lower
    )
    # The AR copy must name TPS in Arabic context (we keep the
    # acronym so the operator can correlate it with the UI label).
    assert "tps" in blurb["ar"].lower() or "حَرار" in blurb["ar"]


# ===========================================================================
# 15. Confidence scales with TPS thinness (monotonic)
# ===========================================================================
def test_confidence_scales_with_thinness() -> None:
    """Holding ``burn_through=False`` (so condition A does not
    short-circuit), confidence must be monotonically increasing as
    ``fraction_remaining`` shrinks deeper into the critical band.
    The formula ``conf = min(0.92, 0.60 + (0.20 − fraction) × 2)``
    gives 0.64 at fraction=0.18 and 0.90 at fraction=0.05 — a
    clean ordering the verification suite can rely on to flag any
    future refactor that flattens or inverts the response curve."""
    empty = diagnostic.analyse([])

    ab_18 = _make_ablation_dict(fraction_remaining=0.18)
    out_18 = diagnostic._rule_thermal_overload(
        empty, empty, [], [], ablation_report=ab_18,
    )
    ab_05 = _make_ablation_dict(fraction_remaining=0.05)
    out_05 = diagnostic._rule_thermal_overload(
        empty, empty, [], [], ablation_report=ab_05,
    )

    assert out_18 is not None and out_05 is not None
    assert out_05.confidence > out_18.confidence, (
        "confidence must rise as fraction_remaining shrinks; got "
        f"0.18 → {out_18.confidence}, 0.05 → {out_05.confidence}"
    )
    # Concrete values per the formula.
    assert out_18.confidence == pytest.approx(0.64, abs=1e-9)
    assert out_05.confidence == pytest.approx(0.90, abs=1e-9)
    # Both must remain warn-severity (both fractions are below the
    # 0.20 floor, even if 0.18 is only just under it).
    assert out_18.severity == "warn"
    assert out_05.severity == "warn"
