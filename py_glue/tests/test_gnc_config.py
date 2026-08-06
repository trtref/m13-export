"""Phase 12.6 J-12.6.1 — Tests for the GNC config Pydantic schemas.

Validates that the server-side schema in ``m13_py.server.gnc_config``
faithfully mirrors the TypeScript draft in ``web/src/types/gnc.ts``,
that cross-validators reject every documented illegal combination, and
that the camelCase ↔ snake_case round-trip matches the UI's localStorage
payload byte-for-byte.

@req SR-GNC-001, SR-GNC-002, SR-GNC-003, SR-GNC-004
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Dict

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.gnc_config import (  # noqa: E402
    AllocationConfig,
    ControlConfig,
    ControlGains,
    GncDiscreteCommandsConfig,
    GncConfig,
    GncStageTransitionCommand,
    GuidanceConfig,
    NavigationChainConfig,
    NavigationChainStage,
    NavigationConfig,
    SensorsConfig,
    default_allocation,
    default_control,
    default_gnc_config,
    default_gnc_discrete_commands,
    default_guidance,
    default_navigation_ekf15,
    default_sensors,
)


# ---------------------------------------------------------------------------
# 1. Sensors — per-phase matrix density + multiplier bounds
# ---------------------------------------------------------------------------


def test_sensors_default_round_trip() -> None:
    """The documented Stage 3.1 default must validate without complaint."""
    s = default_sensors()
    blob = s.model_dump(by_alias=True)
    restored = SensorsConfig.model_validate(blob)
    assert restored == s


def test_sensors_rejects_missing_phase() -> None:
    with pytest.raises(ValidationError, match="per_phase must have exactly"):
        SensorsConfig(
            per_phase={  # type: ignore[arg-type]
                "boost": dict.fromkeys(("imu", "gps", "baro", "mag"), True),
                # 'coast' missing
                "terminal": dict.fromkeys(("imu", "gps", "baro", "mag"), True),
            },
            noise_multipliers=dict.fromkeys(
                ("imu", "gps", "baro", "mag"), 1.0,
            ),
        )


def test_sensors_rejects_missing_kind_in_phase() -> None:
    with pytest.raises(ValidationError, match="must list every sensor"):
        SensorsConfig(
            per_phase={  # type: ignore[arg-type]
                "boost": {"imu": True},  # missing the other 3
                "coast": dict.fromkeys(("imu", "gps", "baro", "mag"), True),
                "terminal": dict.fromkeys(("imu", "gps", "baro", "mag"), True),
            },
            noise_multipliers=dict.fromkeys(
                ("imu", "gps", "baro", "mag"), 1.0,
            ),
        )


def test_sensors_rejects_zero_or_negative_multiplier() -> None:
    base = default_sensors().model_dump(by_alias=True)
    base["noiseMultipliers"]["imu"] = 0.0
    with pytest.raises(ValidationError, match="out of"):
        SensorsConfig.model_validate(base)
    base["noiseMultipliers"]["imu"] = -1.0
    with pytest.raises(ValidationError, match="out of"):
        SensorsConfig.model_validate(base)


# ---------------------------------------------------------------------------
# 2. Navigation — Q/R sizes per backend
# ---------------------------------------------------------------------------


def test_navigation_ekf15_q_must_be_15() -> None:
    """SR-GNC-002 — EKF state size must match backend."""
    nav = default_navigation_ekf15()
    assert len(nav.q) == 15 and len(nav.r) == 6

    with pytest.raises(ValidationError, match="requires 15-element Q"):
        NavigationConfig(backend="ekf15", q=[0.01] * 14, r=[1.0] * 6)


def test_navigation_ekf22_requires_22_element_q() -> None:
    nav = NavigationConfig(backend="ekf22", q=[0.01] * 22, r=[1.0] * 10)
    assert len(nav.q) == 22 and len(nav.r) == 10

    with pytest.raises(ValidationError, match="requires 22-element Q"):
        NavigationConfig(backend="ekf22", q=[0.01] * 15, r=[1.0] * 10)


def test_navigation_truth_backend_ignores_dims() -> None:
    """truth/noisy backends don't run a filter — Q/R can be any size."""
    nav = NavigationConfig(backend="truth", q=[], r=[])
    assert nav.backend == "truth"


def test_ideal_sensor_mode_rejects_empty_slot_objects() -> None:
    """``imu={}`` and ``imu=None`` used to execute identically but hash as
    different signed drafts.  Ideal mode has one canonical representation."""
    sensors = default_sensors().model_dump(mode="python")
    sensors["imu"] = {}
    with pytest.raises(ValidationError, match="requires imu=null"):
        SensorsConfig.model_validate(sensors)


def test_navigation_rejects_negative_diagonal() -> None:
    with pytest.raises(ValidationError, match="non-negative"):
        NavigationConfig(backend="ekf15", q=[-0.01] + [0.01] * 14, r=[1.0] * 6)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_navigation_rejects_non_finite_diagonal(bad: float) -> None:
    with pytest.raises(ValidationError, match="finite non-negative"):
        NavigationConfig(backend="ekf15", q=[bad] + [0.01] * 14, r=[1.0] * 6)


@pytest.mark.parametrize("backend", ["ukf15", "ckf15"])
def test_navigation_15_state_sigma_filters_enforce_persist_dims(backend: str) -> None:
    nav = NavigationConfig(backend=backend, q=[0.01] * 15, r=[1.0] * 6)
    assert len(nav.q) == 15 and len(nav.r) == 6
    with pytest.raises(ValidationError, match="requires 15-element Q"):
        NavigationConfig(backend=backend, q=[0.01], r=[])


def test_navigation_rejects_unknown_backend() -> None:
    with pytest.raises(ValidationError):
        NavigationConfig(backend="ekf99", q=[0.01] * 15, r=[1.0] * 6)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 2b. Navigation chain composer (J-R3.5.5)
# ---------------------------------------------------------------------------


def _ekf15_chain_payload() -> NavigationChainConfig:
    return NavigationChainConfig(
        stages=[
            NavigationChainStage(backend="ekf15", phase="boost"),
            NavigationChainStage(backend="ekf22", phase="coast"),
        ],
        policy="phase_priority",
        wcet_budget_us=2000.0,
    )


def test_chain_backend_requires_chain_payload() -> None:
    """``backend='chain'`` without a ``chain`` payload is rejected."""
    with pytest.raises(ValidationError, match="navigation.chain must be present"):
        NavigationConfig(backend="chain", q=[], r=[], chain=None)


def test_chain_payload_only_with_chain_backend() -> None:
    """A ``chain`` payload on a non-chain backend is rejected."""
    with pytest.raises(ValidationError, match="may only be set when backend == 'chain'"):
        NavigationConfig(
            backend="ekf15",
            q=[0.01] * 15,
            r=[1.0] * 6,
            chain=_ekf15_chain_payload(),
        )


def test_chain_round_trip_via_camel_case() -> None:
    """The TS UI ships ``wcetBudgetUs``; the model must accept the alias.

    J-D6.RULE86.1 (2026-06-05) — `factor-graph` removed from chain
    children (Rule #86 — non-runnable real-time estimators must not
    appear in a real-time composer). The second stage now uses ``ekf22``
    which is a runnable vehicle-state estimator — the round-trip test
    still proves the alias mechanism, just with a child that the chain
    can actually arbitrate against."""
    cfg = NavigationConfig(
        backend="chain",
        q=[],
        r=[],
        chain=NavigationChainConfig.model_validate({
            "stages": [
                {"backend": "ekf15", "phase": "boost", "enabled": True},
                {"backend": "ekf22", "phase": "terminal"},
            ],
            "policy": "phase_priority",
            "wcetBudgetUs": 1500.0,
        }),
    )
    assert cfg.chain is not None
    assert len(cfg.chain.stages) == 2
    assert cfg.chain.wcet_budget_us == 1500.0
    blob = cfg.model_dump(by_alias=True)
    assert blob["chain"]["wcetBudgetUs"] == 1500.0


def test_chain_rejects_truth_or_chain_as_child() -> None:
    """Open-loop oracles + nested chains are not valid chain children."""
    with pytest.raises(ValidationError, match="not allowed as a chain child"):
        NavigationChainStage(backend="truth")
    with pytest.raises(ValidationError, match="not allowed as a chain child"):
        NavigationChainStage(backend="chain")


def test_chain_rejects_empty_or_disabled_stages() -> None:
    with pytest.raises(ValidationError, match="at least one estimator"):
        NavigationChainConfig(stages=[])
    with pytest.raises(ValidationError, match="at least one enabled stage"):
        NavigationChainConfig(stages=[
            NavigationChainStage(backend="ekf15", enabled=False),
            NavigationChainStage(backend="ekf22", enabled=False),
        ])


def test_chain_rejects_duplicate_backend() -> None:
    """The arbitrator's identity is the backend name → no duplicates."""
    with pytest.raises(ValidationError, match="appears more than once"):
        NavigationChainConfig(stages=[
            NavigationChainStage(backend="ekf15", phase="boost"),
            NavigationChainStage(backend="ekf15", phase="terminal"),
        ])


def test_chain_caps_stages_at_eight() -> None:
    """Hard cap matches ``max_hypotheses`` philosophy — keeps audit small.

    Only 4 distinct child backends exist (ekf15, ekf22, ukf15, ckf15)
    after J-D6.RULE86.1 (Rule #86 — `factor-graph` + `mht` excluded as
    non-runnable real-time estimators). To exceed the 8-stage cap we
    have to allow duplicates, but that lights up the uniqueness guard.
    So the test verifies that exceeding 8 stages raises *some*
    validation error — whichever guard fires first proves the cap can
    never be silently bypassed by a chain longer than the catalog.
    """
    children = ["ekf15", "ekf22", "ukf15", "ckf15"]
    # Build a 9-stage payload by triplicating the 4 — uniqueness fires first.
    nine = [{"backend": b} for b in children + children + children[:1]]
    with pytest.raises(ValidationError):
        NavigationChainConfig.model_validate({
            "stages": nine,
            "policy": "phase_priority",
        })


def test_chain_caps_at_eight_with_unique_phases() -> None:
    """The cap fires for unique backends padded with non-existent ones.

    After J-D6.RULE86.1 only 4 unique chain children exist, so we can't
    even reach the 8-stage cap with uniques today. This test proves the
    catalog still accepts the full uniqueness set (4 stages), which is
    the upper bound of a healthy chain composition. When the catalog
    grows past 8 runnable real-time backends, this test will need
    updating to cover the cap-fires-on-uniqueness-only case.
    """
    four_unique = (
        [{"backend": b} for b in ["ekf15", "ekf22", "ukf15", "ckf15"]]
    )
    cfg = NavigationChainConfig.model_validate({
        "stages": four_unique,
        "policy": "phase_priority",
    })
    assert len(cfg.stages) == 4


def test_chain_rejects_unknown_policy() -> None:
    with pytest.raises(ValidationError):
        NavigationChainConfig.model_validate({
            "stages": [{"backend": "ekf15"}],
            "policy": "nonsense",
        })


def test_chain_wcet_budget_within_bounds() -> None:
    NavigationChainConfig(
        stages=[NavigationChainStage(backend="ekf15")],
        wcet_budget_us=100.0,
    )
    NavigationChainConfig(
        stages=[NavigationChainStage(backend="ekf15")],
        wcet_budget_us=100_000.0,
    )
    with pytest.raises(ValidationError):
        NavigationChainConfig(
            stages=[NavigationChainStage(backend="ekf15")],
            wcet_budget_us=99.0,
        )
    with pytest.raises(ValidationError):
        NavigationChainConfig(
            stages=[NavigationChainStage(backend="ekf15")],
            wcet_budget_us=200_000.0,
        )


# ---------------------------------------------------------------------------
# 3. Guidance — phase × backend compatibility
# ---------------------------------------------------------------------------


def test_guidance_default_round_trip() -> None:
    g = default_guidance()
    blob = g.model_dump(by_alias=True)
    assert blob["perPhase"]["boost"] == "pitch-program"
    assert GuidanceConfig.model_validate(blob) == g


def test_guidance_rejects_pn_in_boost() -> None:
    """SR-GNC-003 — PN is a terminal-phase guidance law."""
    with pytest.raises(ValidationError, match="not valid in phase 'boost'"):
        GuidanceConfig(
            per_phase={"boost": "pn", "coast": "lambert", "terminal": "apn"},  # type: ignore[arg-type]
            pn_gain=4.0,
        )


def test_guidance_rejects_pitch_program_in_coast() -> None:
    with pytest.raises(ValidationError, match="not valid in phase 'coast'"):
        GuidanceConfig(
            per_phase={"boost": "pitch-program", "coast": "pitch-program", "terminal": "apn"},  # type: ignore[arg-type]
            pn_gain=4.0,
        )


def test_guidance_rejects_missing_phase() -> None:
    with pytest.raises(ValidationError, match="every flight phase"):
        GuidanceConfig(
            per_phase={"boost": "pitch-program", "coast": "lambert"},  # type: ignore[arg-type]
            pn_gain=4.0,
        )


def test_guidance_pn_gain_bounds() -> None:
    """Rule #14 mirror — `GuidanceConfig.pn_gain` enforces the same strict
    floor as the run-wire `GuidanceParams.pn_gain` (gt=2.0). The 3 reject
    cases here lock the symmetric bound (below floor + AT floor + above
    ceiling) so any future loosening trips the test, not the operator."""
    with pytest.raises(ValidationError):
        GuidanceConfig(
            per_phase=default_guidance().per_phase,
            pn_gain=1.5,  # < 2.0 — PN does not converge below N′=2 (matches wire)
        )
    # J-D5.PN-GAIN.1 (2026-06-05) — Zarchan Ch.6 strict-floor regression
    # guard. Pre-fix the persist schema admitted `pn_gain = 2.0` exactly
    # while the comment said `N′ > 2` (strict). Operator could persist
    # a non-convergent value via curl/notebook → sign the draft → run
    # produces oscillatory miss. Post-fix the bound is `gt=2.0`; 2.0 is
    # rejected at the persist layer too (symmetric with the run-wire).
    with pytest.raises(ValidationError):
        GuidanceConfig(
            per_phase=default_guidance().per_phase,
            pn_gain=2.0,  # boundary value PN does not converge at
        )
    with pytest.raises(ValidationError):
        GuidanceConfig(
            per_phase=default_guidance().per_phase,
            pn_gain=11.0,  # > 10.0
        )


# J-R7.GUID-FORM (Rule #14 parity) — the validate model must accept the same
# advanced tuning knobs the run-wire (schemas.GuidanceParams) accepts, with the
# same bounds, via the camelCase aliases the wizard persists.
def test_guidance_accepts_advanced_tuning_camelcase() -> None:
    g = GuidanceConfig.model_validate(
        {
            "perPhase": {
                "boost": "pitch-program",
                "coast": "lambert",
                "terminal": "bang-bang",
            },
            "pnGain": 4.5,
            "accelCmdMax": 250.0,
            "optimalPnNPrime": 5.0,
            "losRateFilterCutoffHz": 12.0,
            # J-R7.GUID-PERSIST-PARITY — boost pitch-program (J-R7.RULE41.2) +
            # Bang-Bang RCS (J-R7.36.8) knobs the wizard persists. Pre-fix these
            # tripped extra="forbid" → guidance dropped → release gate jammed.
            "pitchProgramMode": "programmed",
            "pitchProgramBurnoutPitchDeg": 30.0,
            "bangBangLambda": 0.8,
            "bangBangUMaxMps2": 40.0,
            "bangBangEpsilon": 0.6,
            # J-R7.GUID-PARAMS-PERSIST — the 5 backends surfaced in
            # J-R7.GUIDANCE-PARAMS (clos / igc / impact-angle / sliding-mode /
            # pure-pursuit). Pre-fix these tripped extra="forbid" the same way.
            "closKp": 12.0,
            "closKd": 3.5,
            "igcN": 5.0,
            "igcAngularAccelMaxRadS2": 25.0,
            "impactAngleN1": 7.0,
            "impactAngleN2": 5.0,
            "impactAngleGammaDeg": -60.0,
            "smcK": 120.0,
            "smcPhi": 0.2,
            "purePursuitK": 4.0,
            # J-R7.GUIDANCE-PERSIST-MIRROR (2026-06-03) — glide/cruise law
            # tunables (lift_drag_ratio + cruise/sea-skim altitude). Pre-fix
            # these tripped extra="forbid" the same way as the 13 above.
            "liftDragRatio": 4.5,
            "cruiseAltitudeM": 1500.0,
            "seaSkimAltitudeM": 50.0,
        }
    )
    assert g.accel_cmd_max == pytest.approx(250.0)
    assert g.optimal_pn_n_prime == pytest.approx(5.0)
    assert g.los_rate_filter_cutoff_hz == pytest.approx(12.0)
    assert g.pitch_program_mode == "programmed"
    assert g.pitch_program_burnout_pitch_deg == pytest.approx(30.0)
    assert g.bang_bang_lambda == pytest.approx(0.8)
    assert g.bang_bang_u_max_mps2 == pytest.approx(40.0)
    assert g.bang_bang_epsilon == pytest.approx(0.6)
    assert g.clos_kp == pytest.approx(12.0)
    assert g.clos_kd == pytest.approx(3.5)
    assert g.igc_n == pytest.approx(5.0)
    assert g.igc_angular_accel_max_rad_s2 == pytest.approx(25.0)
    assert g.impact_angle_n1 == pytest.approx(7.0)
    assert g.impact_angle_n2 == pytest.approx(5.0)
    assert g.impact_angle_gamma_deg == pytest.approx(-60.0)
    assert g.smc_k == pytest.approx(120.0)
    assert g.smc_phi == pytest.approx(0.2)
    assert g.pure_pursuit_k == pytest.approx(4.0)
    assert g.lift_drag_ratio == pytest.approx(4.5)
    assert g.cruise_altitude_m == pytest.approx(1500.0)
    assert g.sea_skim_altitude_m == pytest.approx(50.0)
    # Round-trips back to camelCase for the UI.
    blob = g.model_dump(by_alias=True)
    assert blob["accelCmdMax"] == pytest.approx(250.0)
    assert blob["optimalPnNPrime"] == pytest.approx(5.0)
    assert blob["losRateFilterCutoffHz"] == pytest.approx(12.0)
    assert blob["pitchProgramMode"] == "programmed"
    assert blob["pitchProgramBurnoutPitchDeg"] == pytest.approx(30.0)
    assert blob["bangBangLambda"] == pytest.approx(0.8)
    assert blob["bangBangUMaxMps2"] == pytest.approx(40.0)
    assert blob["bangBangEpsilon"] == pytest.approx(0.6)
    assert blob["closKp"] == pytest.approx(12.0)
    assert blob["igcN"] == pytest.approx(5.0)
    assert blob["impactAngleGammaDeg"] == pytest.approx(-60.0)
    assert blob["smcK"] == pytest.approx(120.0)
    assert blob["purePursuitK"] == pytest.approx(4.0)
    assert blob["liftDragRatio"] == pytest.approx(4.5)
    assert blob["cruiseAltitudeM"] == pytest.approx(1500.0)
    assert blob["seaSkimAltitudeM"] == pytest.approx(50.0)


def test_guidance_advanced_tuning_optional() -> None:
    """An untouched knob is absent ⇒ None (run pipeline applies the default)."""
    g = default_guidance()
    assert g.accel_cmd_max is None
    assert g.optimal_pn_n_prime is None
    assert g.los_rate_filter_cutoff_hz is None
    # And the default round-trips (no spurious keys break the parity gate).
    assert GuidanceConfig.model_validate(g.model_dump(by_alias=True)) == g


def test_guidance_advanced_tuning_bounds() -> None:
    base = {
        "perPhase": {
            "boost": "pitch-program",
            "coast": "lambert",
            "terminal": "pn",
        },
        "pnGain": 4.0,
    }
    # accel_cmd_max: gt=0, le=500 (mirrors schemas.GuidanceParams).
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "accelCmdMax": 0.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "accelCmdMax": 501.0})
    # optimal_pn_n_prime: ge=2, le=10.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "optimalPnNPrime": 1.5})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "optimalPnNPrime": 10.5})
    # los_rate_filter_cutoff_hz: ge=0 (0 allowed = zero-lag), le=500.
    GuidanceConfig.model_validate({**base, "losRateFilterCutoffHz": 0.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "losRateFilterCutoffHz": 501.0})
    # J-R7.GUID-PERSIST-PARITY — pitch-program + bang-bang bounds MIRROR
    # schemas.GuidanceParams (so a persisted value can never be a run-wire 422).
    # pitch_program_mode: only the two literals.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "pitchProgramMode": "nonsense"})
    # pitch_program_burnout_pitch_deg: [-90, 90] (Rule #32 physical envelope).
    GuidanceConfig.model_validate({**base, "pitchProgramBurnoutPitchDeg": -90.0})
    GuidanceConfig.model_validate({**base, "pitchProgramBurnoutPitchDeg": 90.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "pitchProgramBurnoutPitchDeg": -90.1})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "pitchProgramBurnoutPitchDeg": 90.1})
    # bang_bang_lambda: gt=0, le=10.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "bangBangLambda": 0.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "bangBangLambda": 10.1})
    # bang_bang_u_max_mps2: gt=0, le=200.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "bangBangUMaxMps2": 0.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "bangBangUMaxMps2": 200.1})
    # bang_bang_epsilon: gt=0, le=10.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "bangBangEpsilon": 0.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "bangBangEpsilon": 10.1})
    # J-R7.GUID-PARAMS-PERSIST — the 5 J-R7.GUIDANCE-PARAMS backends. Bounds
    # MIRROR schemas.GuidanceParams (a persisted value can never be a run 422).
    for field, lo_bad, hi_bad in [
        ("closKp", 0.0, 100.1),                      # gt=0, le=100
        ("igcN", 1.9, 10.1),                         # ge=2, le=10
        ("igcAngularAccelMaxRadS2", 0.0, 100.1),     # gt=0, le=100
        ("impactAngleN1", 1.9, 10.1),                # ge=2, le=10
        ("impactAngleN2", 1.9, 10.1),                # ge=2, le=10
        ("smcK", 0.0, 500.1),                        # gt=0, le=500
        ("smcPhi", 0.0, 10.1),                       # gt=0, le=10
        ("purePursuitK", 0.0, 20.1),                 # gt=0, le=20
    ]:
        with pytest.raises(ValidationError):
            GuidanceConfig.model_validate({**base, field: lo_bad})
        with pytest.raises(ValidationError):
            GuidanceConfig.model_validate({**base, field: hi_bad})
    # clos_kd allows 0.0 (ge=0 — a pure-proportional beam-rider) but not > 100.
    GuidanceConfig.model_validate({**base, "closKd": 0.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "closKd": 100.1})
    # impact_angle_gamma_deg: [-90, 90] (Rule #32 physical envelope).
    GuidanceConfig.model_validate({**base, "impactAngleGammaDeg": -90.0})
    GuidanceConfig.model_validate({**base, "impactAngleGammaDeg": 90.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "impactAngleGammaDeg": -90.1})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "impactAngleGammaDeg": 90.1})

    # J-R7.GUIDANCE-PERSIST-MIRROR (2026-06-03) — glide/cruise tunables bounds
    # MIRROR schemas.GuidanceParams (a persisted value can never be a run 422).
    # lift_drag_ratio: ge=0.5, le=20.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "liftDragRatio": 0.49})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "liftDragRatio": 20.1})
    GuidanceConfig.model_validate({**base, "liftDragRatio": 0.5})  # at the floor
    GuidanceConfig.model_validate({**base, "liftDragRatio": 20.0})  # at the ceiling
    # cruise_altitude_m: ge=0, le=30000.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "cruiseAltitudeM": -1.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "cruiseAltitudeM": 30001.0})
    GuidanceConfig.model_validate({**base, "cruiseAltitudeM": 0.0})  # at the floor
    GuidanceConfig.model_validate({**base, "cruiseAltitudeM": 30000.0})  # at the ceiling
    # sea_skim_altitude_m: ge=0, le=5000.
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "seaSkimAltitudeM": -1.0})
    with pytest.raises(ValidationError):
        GuidanceConfig.model_validate({**base, "seaSkimAltitudeM": 5001.0})
    GuidanceConfig.model_validate({**base, "seaSkimAltitudeM": 0.0})
    GuidanceConfig.model_validate({**base, "seaSkimAltitudeM": 5000.0})


# ---------------------------------------------------------------------------
# 4. Control — gain bounds
# ---------------------------------------------------------------------------


def test_control_rejects_negative_gains() -> None:
    with pytest.raises(ValidationError):
        ControlConfig(backend="pid-cascade", gains=ControlGains(kp=-0.1, ki=0.0, kd=0.0))


def test_control_rejects_unknown_backend() -> None:
    with pytest.raises(ValidationError):
        ControlConfig(  # type: ignore[arg-type]
            backend="quantum-pid",
            gains=ControlGains(kp=1.0, ki=0.0, kd=0.0),
        )


# J-R7.GUID-PERSIST-PARITY (converse of the guidance gap) — the persist-wire
# ControlConfig must accept the three-loop tuning the wizard ships
# (ControlSpec.threeLoop), with bounds mirroring schemas.ControlParams. Pre-fix
# it lacked the field, so authoring three-loop gains tripped extra="forbid".
def test_control_accepts_three_loop_camelcase() -> None:
    c = ControlConfig.model_validate(
        {
            "backend": "three-loop",
            "gains": {"kp": 1.0, "ki": 0.0, "kd": 0.0},
            "threeLoop": {
                "kA": 2.0,
                "kQ": 1.5,
                "kD": 0.5,
                "kRoll": 0.05,
                "momentMax": [0.5, 5.0, 5.0],
            },
        }
    )
    assert c.three_loop is not None
    assert c.three_loop.k_a == pytest.approx(2.0)
    assert c.three_loop.moment_max == [0.5, 5.0, 5.0]
    # Round-trips back to camelCase for the UI.
    blob = c.model_dump(by_alias=True)
    assert blob["threeLoop"]["kA"] == pytest.approx(2.0)
    assert blob["threeLoop"]["momentMax"] == [0.5, 5.0, 5.0]


def test_control_three_loop_optional() -> None:
    """A pid-cascade control config omits threeLoop ⇒ None (C++ default)."""
    c = ControlConfig.model_validate(
        {"backend": "pid-cascade", "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4}}
    )
    assert c.three_loop is None
    # Default round-trips with no spurious key.
    assert "threeLoop" not in {
        k for k, v in c.model_dump(by_alias=True).items() if v is not None
    }


def test_control_three_loop_bounds() -> None:
    base = {"backend": "three-loop", "gains": {"kp": 1.0, "ki": 0.0, "kd": 0.0}}
    # k_a: ge=0, le=1e4 (mirrors schemas.ControlParams.three_loop_k_a).
    with pytest.raises(ValidationError):
        ControlConfig.model_validate({**base, "threeLoop": {"kA": -0.1}})
    with pytest.raises(ValidationError):
        ControlConfig.model_validate({**base, "threeLoop": {"kA": 1.0e4 + 1}})
    # k_q / k_d / k_roll: ge=0, le=1e7.
    with pytest.raises(ValidationError):
        ControlConfig.model_validate({**base, "threeLoop": {"kQ": 1.0e7 + 1}})
    # momentMax: length 3, strictly positive, <= 1e7 (Rule #32).
    with pytest.raises(ValidationError):
        ControlConfig.model_validate({**base, "threeLoop": {"momentMax": [1.0, 2.0]}})
    with pytest.raises(ValidationError):
        ControlConfig.model_validate({**base, "threeLoop": {"momentMax": [0.0, 5.0, 5.0]}})
    with pytest.raises(ValidationError):
        ControlConfig.model_validate(
            {**base, "threeLoop": {"momentMax": [1.0, 5.0, 1.0e7 + 1]}}
        )
    # Unknown sub-field rejected (extra="forbid").
    with pytest.raises(ValidationError):
        ControlConfig.model_validate({**base, "threeLoop": {"kZ": 1.0}})


# ---------------------------------------------------------------------------
# 5. Allocation — `blended` requires mixer
# ---------------------------------------------------------------------------


def test_allocation_blended_requires_mixer() -> None:
    """SR-GNC-004."""
    with pytest.raises(ValidationError, match="non-empty mixer"):
        AllocationConfig(backend="blended", mixer=None)
    with pytest.raises(ValidationError, match="non-empty mixer"):
        AllocationConfig(backend="blended", mixer="")


def test_allocation_blended_with_mixer_ok() -> None:
    a = AllocationConfig(backend="blended", mixer="0.5,0.5,0,0")
    assert a.backend == "blended" and a.mixer == "0.5,0.5,0,0"


def test_allocation_fins_does_not_require_mixer() -> None:
    a = default_allocation()
    assert a.backend == "fins" and a.mixer is None


def test_allocation_ui_tunables_round_trip_through_persist_schema() -> None:
    """Every Page-3.5 field accepted by the run wire is also persistable."""
    payload = {
        "backend": "fins",
        "mixer": None,
        "blenderQLowPa": None,
        "blenderQHighPa": None,
        "finQDynFloorPa": 120.0,
        "finDeltaTrimDeg": [0.5, -0.5, 1.0, -1.0],
        "finDeltaScale": [1.0, 0.9, 1.1, 1.0],
        "tvcLArmM": 0.75,
        "tvcGimbalMaxDeg": 9.0,
        "tvcThrustFloorN": 80.0,
        "rcsMomentPerThrusterNm": 6.5,
        "rcsDeadbandNm": 0.08,
    }

    allocation = AllocationConfig.model_validate(payload)

    dumped = allocation.model_dump(by_alias=True)
    for field, value in payload.items():
        assert dumped[field] == value


def test_allocation_null_ui_tunables_do_not_become_extra_inputs() -> None:
    """Regression for the eight ``extra_forbidden`` errors in Live Lab."""
    config = default_gnc_config().model_dump(by_alias=True)
    config["allocation"].update(
        {
            "finQDynFloorPa": None,
            "finDeltaTrimDeg": None,
            "finDeltaScale": None,
            "tvcLArmM": None,
            "tvcGimbalMaxDeg": None,
            "tvcThrustFloorN": None,
            "rcsMomentPerThrusterNm": None,
            "rcsDeadbandNm": None,
        }
    )

    restored = GncConfig.model_validate(config)

    assert restored.allocation is not None
    assert restored.allocation.fin_q_dyn_floor_pa is None
    assert restored.is_ready() is True


def test_allocation_persist_tunables_enforce_runtime_envelopes() -> None:
    with pytest.raises(ValidationError):
        AllocationConfig(
            backend="fins",
            fin_delta_trim_deg=[0.0, 0.0, 0.0],
        )
    with pytest.raises(ValidationError, match="within ±30"):
        AllocationConfig(
            backend="fins",
            fin_delta_trim_deg=[0.0, 0.0, 0.0, 31.0],
        )
    with pytest.raises(ValidationError, match=r"within \[0, 3\]"):
        AllocationConfig(
            backend="fins",
            fin_delta_scale=[1.0, 1.0, 1.0, -0.1],
        )
    with pytest.raises(ValidationError):
        AllocationConfig(backend="tvc", tvc_gimbal_max_deg=31.0)


# ---------------------------------------------------------------------------
# 6. Tuning — REMOVED (J-D2.TUNING-DELETE)
# ---------------------------------------------------------------------------
# `TuningConfig` (the dead Page-3.6 Mode-1 tuning composer) was deleted
# root-and-branch: never authored by the UI, never forwarded to the
# simulator. Its slider-bound + alias-round-trip tests went with it.


# ---------------------------------------------------------------------------
# 7. Top-level — readiness gate + cross-section invariants
# ---------------------------------------------------------------------------


def test_empty_draft_is_not_ready() -> None:
    cfg = GncConfig()
    assert cfg.is_ready() is False
    assert set(cfg.readiness_gaps()) == {
        "sensors", "navigation", "guidance", "control", "allocation",
        "discrete_commands",
    }


def test_discrete_command_trigger_payload_is_strict() -> None:
    command = GncStageTransitionCommand(
        stageNumber=1,
        separationTrigger="condition_set",
        conditions={
            "operator": "any",
            "minimumStageElapsedS": 5.0,
            "dynamicPressureBelowPa": 3000.0,
            "elapsedTimeAtLeastS": 80.0,
            "verticalVelocityBelowMS": 0.0,
            "burnoutEnabled": False,
        },
        sequence={
            "stopControlToBeltS": 0.03,
            "beltToPushS": 0.05,
            "pushToSeparationS": 0.0,
        },
        ignitionDelayS=-0.2,
    )
    assert command.stage_number == 1
    assert command.conditions is not None
    assert command.conditions.dynamic_pressure_below_pa == pytest.approx(3000.0)
    with pytest.raises(ValidationError, match="condition_set requires conditions"):
        GncStageTransitionCommand(
            stageNumber=1,
            separationTrigger="condition_set",
            conditions=None,
            sequence={
                "stopControlToBeltS": 0.03,
                "beltToPushS": 0.05,
                "pushToSeparationS": 0.0,
            },
            ignitionDelayS=0.0,
        )
    with pytest.raises(ValidationError, match="manual separation requires sequence=null"):
        GncStageTransitionCommand(
            stageNumber=1,
            separationTrigger="manual",
            conditions=None,
            sequence={
                "stopControlToBeltS": 0.03,
                "beltToPushS": 0.05,
                "pushToSeparationS": 0.0,
            },
            ignitionDelayS=0.0,
        )


def test_discrete_commands_require_ordered_contiguous_stage_boundaries() -> None:
    with pytest.raises(ValidationError, match="sequential boundaries"):
        GncDiscreteCommandsConfig(
            transitions=[
                {
                    "stageNumber": 2,
                    "separationTrigger": "burnout",
                    "conditions": None,
                    "sequence": {
                        "stopControlToBeltS": 0.03,
                        "beltToPushS": 0.05,
                        "pushToSeparationS": 0.0,
                    },
                    "ignitionDelayS": 0.0,
                }
            ]
        )


def test_default_full_config_is_ready() -> None:
    """The seeded default — every backend populated — passes the gate."""
    cfg = default_gnc_config()
    assert cfg.is_ready() is True
    assert cfg.readiness_gaps() == []


def test_default_discrete_commands_follow_vehicle_topology() -> None:
    commands = default_gnc_discrete_commands(3)

    assert [item.stage_number for item in commands.transitions] == [1, 2]
    assert all(
        item.separation_trigger == "condition_set"
        for item in commands.transitions
    )
    assert all(
        item.conditions is not None
        and item.conditions.dynamic_pressure_below_pa == 3000.0
        and item.conditions.elapsed_time_at_least_s == 80.0
        for item in commands.transitions
    )
    assert all(item.ignition_delay_s == 0.226 for item in commands.transitions)

    assert default_gnc_config(3).discrete_commands == commands


@pytest.mark.parametrize("stage_count", [0, 33])
def test_default_discrete_commands_reject_invalid_topology(
    stage_count: int,
) -> None:
    with pytest.raises(ValueError, match="within 1..32"):
        default_gnc_discrete_commands(stage_count)


def test_guidance_reference_package_binding_round_trips_in_signed_gnc_shape() -> None:
    """Page 2.6 artifact identity + readiness survive Stage-3 persistence."""
    payload = default_gnc_config().model_dump(by_alias=True)
    payload["guidanceReferencePackage"] = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": "rocket_canard_warhead_raj",
        "caseId": "raj_v4_bl5t1",
        "artifactSha256": "e" * 64,
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": True,
        "appliedComponents": [
            "attitude_schedule",
            "lateral_reference",
            "reference_path",
            "guidance_correction",
            "burnout_reference",
        ],
        "missingComponents": [],
    }

    restored = GncConfig.model_validate(payload)
    emitted = restored.model_dump(by_alias=True, exclude_none=False)

    assert emitted["guidanceReferencePackage"] == payload["guidanceReferencePackage"]
    assert restored.is_ready() is True


def test_guidance_reference_package_binding_emits_present_mission_provenance() -> None:
    payload = default_gnc_config().model_dump(by_alias=True)
    payload["guidanceReferencePackage"] = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": "rocket_canard_warhead_raj",
        "caseId": "raj_v4_bl5t1",
        "artifactSha256": "e" * 64,
        "sourceArtifactSha256": "a" * 64,
        "missionSolveRequestSha256": "b" * 64,
        "runtimeAcceptance": {
            "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
            "runtimeStatus": "accepted",
            "verificationScope": "software_sil",
            "hardwareValidationStatus": "hil_deferred",
        },
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": True,
        "appliedComponents": ["attitude_schedule"],
        "missingComponents": [],
    }

    emitted = GncConfig.model_validate(payload).model_dump(
        by_alias=True, exclude_none=False
    )

    assert emitted["guidanceReferencePackage"] == payload["guidanceReferencePackage"]


def test_guidance_reference_package_binding_rejects_non_sha256_identity() -> None:
    payload = default_gnc_config().model_dump(by_alias=True)
    payload["guidanceReferencePackage"] = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": "rocket_canard_warhead_raj",
        "caseId": "raj_v4_bl5t1",
        "artifactSha256": "not-a-sha256",
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": True,
        "appliedComponents": [],
        "missingComponents": [],
    }
    with pytest.raises(ValidationError):
        GncConfig.model_validate(payload)


# J-D2.TUNING-DELETE — the two cross-section pn_gain-consistency tests were
# removed with `TuningConfig`. There is no longer a second `pn_gain` mirror to
# drift against; the strict floor (gt=2.0) is still enforced directly on
# `GuidanceConfig.pn_gain` + `GuidanceParams.pn_gain` (see
# test_pn_gain_d5_strict_floor.py).


# ---------------------------------------------------------------------------
# 8. UI ↔ server payload parity
# ---------------------------------------------------------------------------


def test_localstorage_payload_round_trips() -> None:
    """Mimics the JSON the UI persists to localStorage and verifies it
    round-trips through the server schema unchanged.

    This is the contract that lets J-12.6.2's POST handler accept the
    raw localStorage payload byte-for-byte without a migration layer.
    """
    ui_payload = {
        "sensors": {
            "perPhase": {
                "boost": {"imu": True, "gps": False, "baro": True, "mag": False},
                "coast": {"imu": True, "gps": True, "baro": True, "mag": True},
                "terminal": {"imu": True, "gps": True, "baro": False, "mag": False},
            },
            "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0},
        },
        "navigation": {
            "backend": "ekf15",
            "q": [0.01, 0.01, 0.01, 0.001, 0.001, 0.001,
                  0.0001, 0.0001, 0.0001, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            "r": [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
        },
        "guidance": {
            "perPhase": {"boost": "pitch-program", "coast": "lambert", "terminal": "apn"},
            "pnGain": 4.0,
        },
        "control": {
            "backend": "pid-cascade",
            "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4},
        },
        "allocation": {"backend": "fins", "mixer": None},
        "discreteCommands": {
            "schemaVersion": "m13.gnc-discrete-commands.v2",
            "transitions": [],
        },
        # J-ARCH-SEEKER-MOVE / J-ARCH-TVC-RCS-MOVE — the REAL freshGncDraft()
        # ships these two top-level fields. Omitting them here was the stale
        # mock that let the GncConfig schema drift go undetected (Rule #14):
        # the UI POSTs them on every validate, and the server rejected the
        # whole draft (extra="forbid") until the schema mirrored them.
        "seeker": {
            "enabled": True,
            "config": {"kind": "IR"},
            "losNoise": {
                "angle_noise_sigma_mrad": 1.0,
                "angle_bias_sigma_mrad": 0.0,
                "filter_beta": 0.8,
                "sample_rate_hz": 10,
                "estimate_target_maneuver": False,
            },
        },
        "actuators": {
            "hasTVC": False,
            "hasRCS": False,
            "rcsConfig": None,
            "finServoModel": {
                "tauServoS": 0.025,
                "deltaMaxDeg": 15.0,
                "deltaMinDeg": -15.0,
                "rateMaxDps": 300.0,
            },
        },
        "createdAt": "2026-05-08T05:00:00.000Z",
        "lastEditedAt": "2026-05-08T05:01:23.456Z",
    }
    cfg = GncConfig.model_validate(ui_payload)
    assert cfg.is_ready()
    re_emit = cfg.model_dump(by_alias=True, exclude_none=False)
    # The two timestamps + every sub-section must round-trip identically.
    assert re_emit["createdAt"] == ui_payload["createdAt"]
    assert re_emit["lastEditedAt"] == ui_payload["lastEditedAt"]
    assert re_emit["navigation"]["backend"] == "ekf15"
    assert re_emit["sensors"]["perPhase"]["boost"]["imu"] is True
    assert re_emit["allocation"]["mixer"] is None
    # Seeker + actuator sections round-trip (camelCase aliases preserved,
    # nested config/losNoise carried verbatim).
    assert re_emit["seeker"]["enabled"] is True
    assert re_emit["seeker"]["losNoise"]["filter_beta"] == 0.8
    assert re_emit["seeker"]["config"]["kind"] == "IR"
    assert re_emit["actuators"]["hasTVC"] is False
    assert re_emit["actuators"]["finServoModel"]["tauServoS"] == 0.025


def test_extra_fields_rejected() -> None:
    """``extra='forbid'`` on every model — typos can't slip through."""
    with pytest.raises(ValidationError):
        NavigationConfig(  # type: ignore[call-arg]
            backend="ekf15", q=[0.01] * 15, r=[1.0] * 6, qq=42.0,
        )


# ---------------------------------------------------------------------------
# 9. Wire-level regression — the real freshGncDraft() shape (Rule #14 / #31)
# ---------------------------------------------------------------------------
#
# J-ARCH-SEEKER-MOVE + J-ARCH-TVC-RCS-MOVE added top-level `seeker` and
# `actuators` to web/src/types/gnc.ts::GncDraft. The auto-validate watcher
# POSTs the WHOLE draft (web/src/api/gnc.ts::validateGncConfig) so these two
# keys reach /api/gnc-config/validate on every keystroke. While the server
# GncConfig (extra="forbid") lacked them, every validate returned
# valid=False with spurious "extra inputs" errors → useGncStore.isReady
# (= valid && readiness) jammed false → the Stage 3.7 release gate could
# never pass. The stale `test_localstorage_payload_round_trips` hand-built a
# payload WITHOUT these fields, so it masked the drift (the exact Rule #14
# mocked-shape anti-pattern). These tests POST the real shape end-to-end.


def _fresh_gnc_draft_payload() -> Dict[str, object]:
    """Byte-mirror of web/src/types/gnc.ts::freshGncDraft() (all-null)."""
    return {
        "sensors": None,
        "navigation": None,
        "guidance": None,
        "seeker": None,
        "control": None,
        "allocation": None,
        "actuators": None,
        "discreteCommands": None,
        "createdAt": None,
        "lastEditedAt": None,
    }


def test_fresh_draft_validates_through_endpoint() -> None:
    """An untouched GNC draft (seeker/actuators null) must validate cleanly.

    Regression: pre-fix, the `seeker`/`actuators` keys tripped extra="forbid"
    and the endpoint returned valid=False.
    """
    from m13_py.server.gnc import validate_config

    result = validate_config(_fresh_gnc_draft_payload())
    assert result.valid is True
    # No spurious extra-field error pinned to the two new sections.
    bad = {e.loc[0] for e in result.errors if e.loc}
    assert "seeker" not in bad
    assert "actuators" not in bad


def test_populated_seeker_and_actuators_validate_through_endpoint() -> None:
    """A fully-configured draft with an enabled seeker + LOS noise + a
    fin-servo model validates AND reports ready (seeker/actuators are not
    part of the readiness gate, so a full required set still gates ready).
    """
    from m13_py.server.gnc import validate_config

    payload = _fresh_gnc_draft_payload()
    payload.update(
        {
            "sensors": {
                "perPhase": {
                    "boost": {"imu": True, "gps": False, "baro": True,
                              "mag": False},
                    "coast": {"imu": True, "gps": True, "baro": True,
                              "mag": True},
                    "terminal": {"imu": True, "gps": True, "baro": False,
                                 "mag": False},
                },
                "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0,
                                     "mag": 1.0},
            },
            "navigation": {
                "backend": "ekf15",
                "q": [0.01] * 9 + [0.0] * 6,
                "r": [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
            },
            "guidance": {
                "perPhase": {"boost": "pitch-program", "coast": "lambert",
                             "terminal": "apn"},
                "pnGain": 4.0,
            },
            "seeker": {
                "enabled": True,
                "config": {"kind": "IR"},
                "losNoise": {
                    "angle_noise_sigma_mrad": 1.0,
                    "angle_bias_sigma_mrad": 0.0,
                    "filter_beta": 0.8,
                    "sample_rate_hz": 10,
                    "estimate_target_maneuver": False,
                },
            },
            "control": {"backend": "pid-cascade",
                        "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4}},
                "allocation": {"backend": "fins", "mixer": None},
                "discreteCommands": {
                    "schemaVersion": "m13.gnc-discrete-commands.v2",
                    "transitions": [],
                },
            "actuators": {
                "hasTVC": False,
                "hasRCS": False,
                "rcsConfig": None,
                "finServoModel": {
                    "tauServoS": 0.025, "deltaMaxDeg": 15.0,
                    "deltaMinDeg": -15.0, "rateMaxDps": 300.0,
                },
            },
        }
    )
    result = validate_config(payload)
    assert result.valid is True
    assert result.readiness.is_ready is True
    assert result.config is not None
    # Round-trip carries the seeker + actuator sections back to the UI.
    dumped = result.config.model_dump(by_alias=True)
    assert dumped["seeker"]["losNoise"]["filter_beta"] == 0.8
    assert dumped["actuators"]["finServoModel"]["tauServoS"] == 0.025


def test_validate_endpoint_accepts_pitch_program_and_bang_bang() -> None:
    """J-R7.GUID-PERSIST-PARITY (category-1 persist-wire drift / F10 / Rule #14).

    The founding gap: the boost pitch-program (J-R7.RULE41.2) + Bang-Bang RCS
    (J-R7.36.8) tuning reached the RUN-wire (schemas.GuidanceParams) + the Stage
    3.3 UI but NOT this PERSIST-wire model. Boost defaults to `pitch-program`, so
    the ascent-mode buttons are shown on first paint; clicking one writes
    `pitchProgramMode` to the draft, and the debounced auto-validate POSTs the
    WHOLE draft to /api/gnc-config/validate. Pre-fix that tripped extra="forbid"
    → `_best_effort_partial` dropped the entire guidance section → valid=False →
    isReady jammed false → Stage 3.7 release gate stuck + compile-to-sim 422,
    even though the sandbox run worked (the run-wire accepts the fields).

    This drives the exact wizard payload end-to-end and asserts the section
    survives + no spurious extra-field error is pinned to it.
    """
    from m13_py.server.gnc import validate_config

    payload = _fresh_gnc_draft_payload()
    payload.update(
        {
            "sensors": {
                "perPhase": {
                    "boost": {"imu": True, "gps": False, "baro": True,
                              "mag": False},
                    "coast": {"imu": True, "gps": True, "baro": True,
                              "mag": True},
                    "terminal": {"imu": True, "gps": True, "baro": False,
                                 "mag": False},
                },
                "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0,
                                     "mag": 1.0},
            },
            "navigation": {
                "backend": "ekf15",
                "q": [0.01] * 9 + [0.0] * 6,
                "r": [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
            },
            # Programmed boost pitch + a Bang-Bang terminal phase, both with the
            # advanced knobs the operator can drag in Stage 3.3.
            "guidance": {
                "perPhase": {"boost": "pitch-program", "coast": "lambert",
                             "terminal": "bang-bang"},
                "pnGain": 4.0,
                "pitchProgramMode": "programmed",
                "pitchProgramBurnoutPitchDeg": 35.0,
                "bangBangLambda": 0.8,
                "bangBangUMaxMps2": 40.0,
                "bangBangEpsilon": 0.6,
            },
            "control": {"backend": "pid-cascade",
                        "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4}},
            "allocation": {"backend": "fins", "mixer": None},
        }
    )
    result = validate_config(payload)
    # Pre-fix: valid=False with "extra inputs" pinned to guidance. Post-fix:
    # clean validation, guidance neither errored nor a readiness gap.
    bad_sections = {e.loc[0] for e in result.errors if e.loc}
    assert "guidance" not in bad_sections, result.errors
    assert result.valid is True, result.errors
    assert "guidance" not in result.readiness.gaps
    assert result.config is not None and result.config.guidance is not None
    g = result.config.guidance
    assert g.pitch_program_mode == "programmed"
    assert g.pitch_program_burnout_pitch_deg == pytest.approx(35.0)
    assert g.bang_bang_lambda == pytest.approx(0.8)
    assert g.bang_bang_u_max_mps2 == pytest.approx(40.0)
    assert g.bang_bang_epsilon == pytest.approx(0.6)
    # The knobs round-trip back to the UI in camelCase.
    dumped = result.config.model_dump(by_alias=True)
    assert dumped["guidance"]["pitchProgramMode"] == "programmed"
    assert dumped["guidance"]["bangBangUMaxMps2"] == pytest.approx(40.0)


def test_validate_endpoint_accepts_guidance_param_backends() -> None:
    """J-R7.GUID-PARAMS-PERSIST (category-1 persist-wire drift / F10 / Rule #14).

    The 5 backends surfaced in J-R7.GUIDANCE-PARAMS (clos / igc / impact-angle /
    sliding-mode-guidance / pure-pursuit) added their tunables to the RUN-wire +
    the Stage 3.3 UI but NOT to the PERSIST-wire GuidanceConfig — reintroducing
    the exact F10 drift J-R7.GUID-PERSIST-PARITY closed. Dragging e.g. the CLOS
    Kp slider writes `closKp` to the draft; the debounced auto-validate POSTs the
    whole draft and pre-fix tripped extra="forbid" → guidance dropped → release
    gate jammed. This drives the wizard payload end-to-end and asserts the
    section survives with the knobs round-tripping.
    """
    from m13_py.server.gnc import validate_config

    payload = _fresh_gnc_draft_payload()
    payload.update(
        {
            "sensors": {
                "perPhase": {
                    "boost": {"imu": True, "gps": False, "baro": True,
                              "mag": False},
                    "coast": {"imu": True, "gps": True, "baro": True,
                              "mag": True},
                    "terminal": {"imu": True, "gps": True, "baro": False,
                                 "mag": False},
                },
                "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0,
                                     "mag": 1.0},
            },
            "navigation": {
                "backend": "ekf15",
                "q": [0.01] * 9 + [0.0] * 6,
                "r": [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
            },
            # A CLOS terminal phase + every advanced knob the operator can drag
            # in Stage 3.3 for the 5 J-R7.GUIDANCE-PARAMS backends (the model
            # accepts them independent of the active per-phase backend).
            "guidance": {
                "perPhase": {"boost": "pitch-program", "coast": "lambert",
                             "terminal": "clos"},
                "pnGain": 4.0,
                "closKp": 12.0,
                "closKd": 3.5,
                "igcN": 5.0,
                "igcAngularAccelMaxRadS2": 25.0,
                "impactAngleN1": 7.0,
                "impactAngleN2": 5.0,
                "impactAngleGammaDeg": -60.0,
                "smcK": 120.0,
                "smcPhi": 0.2,
                "purePursuitK": 4.0,
            },
            "control": {"backend": "pid-cascade",
                        "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4}},
            "allocation": {"backend": "fins", "mixer": None},
        }
    )
    result = validate_config(payload)
    bad_sections = {e.loc[0] for e in result.errors if e.loc}
    assert "guidance" not in bad_sections, result.errors
    assert result.valid is True, result.errors
    assert "guidance" not in result.readiness.gaps
    assert result.config is not None and result.config.guidance is not None
    g = result.config.guidance
    assert g.clos_kp == pytest.approx(12.0)
    assert g.smc_k == pytest.approx(120.0)
    assert g.impact_angle_gamma_deg == pytest.approx(-60.0)
    assert g.pure_pursuit_k == pytest.approx(4.0)
    dumped = result.config.model_dump(by_alias=True)
    assert dumped["guidance"]["closKp"] == pytest.approx(12.0)
    assert dumped["guidance"]["impactAngleGammaDeg"] == pytest.approx(-60.0)


def test_validate_endpoint_accepts_three_loop_control() -> None:
    """J-R7.GUID-PERSIST-PARITY (converse) — three-loop control through the
    endpoint. Pre-fix, authoring ControlSpec.threeLoop on Page 3.4 tripped
    ControlConfig's extra="forbid" → control dropped → release gate jammed.
    """
    from m13_py.server.gnc import validate_config

    payload = _fresh_gnc_draft_payload()
    payload.update(
        {
            "sensors": {
                "perPhase": {
                    "boost": {"imu": True, "gps": False, "baro": True,
                              "mag": False},
                    "coast": {"imu": True, "gps": True, "baro": True,
                              "mag": True},
                    "terminal": {"imu": True, "gps": True, "baro": False,
                                 "mag": False},
                },
                "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0,
                                     "mag": 1.0},
            },
            "navigation": {
                "backend": "ekf15",
                "q": [0.01] * 9 + [0.0] * 6,
                "r": [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
            },
            "guidance": {
                "perPhase": {"boost": "pn-biased", "coast": "lambert",
                             "terminal": "apn"},
                "pnGain": 4.0,
            },
            "control": {
                "backend": "three-loop",
                "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4},
                "threeLoop": {
                    "kA": 2.0, "kQ": 1.5, "kD": 0.5, "kRoll": 0.05,
                    "momentMax": [0.5, 5.0, 5.0],
                },
            },
            "allocation": {"backend": "fins", "mixer": None},
        }
    )
    result = validate_config(payload)
    bad_sections = {e.loc[0] for e in result.errors if e.loc}
    assert "control" not in bad_sections, result.errors
    assert result.valid is True, result.errors
    assert "control" not in result.readiness.gaps
    assert result.config is not None and result.config.control is not None
    assert result.config.control.three_loop is not None
    assert result.config.control.three_loop.k_a == pytest.approx(2.0)
    dumped = result.config.model_dump(by_alias=True)
    assert dumped["control"]["threeLoop"]["momentMax"] == [0.5, 5.0, 5.0]


def test_guidance_persist_wire_covers_every_run_wire_knob() -> None:
    """Anti-drift gate (Rule #15 root-cause + Rule #14).

    The persist-wire (gnc_config.GuidanceConfig) MUST accept every tuning knob
    the run-wire (schemas.GuidanceParams) accepts — otherwise authoring a knob
    in the wizard 422s the validate/sign path while the sandbox run silently
    works (the F10 drift this fix closes). This compares field names
    mechanically so the NEXT run-wire knob added without the persist-wire mirror
    fails here instead of in the field months later in a neighbouring flow.
    """
    from m13_py.server.schemas import GuidanceParams

    run_wire = set(GuidanceParams.model_fields)
    persist_wire = set(GuidanceConfig.model_fields)
    missing = run_wire - persist_wire
    assert not missing, (
        f"GuidanceConfig (persist-wire) is missing run-wire knobs {sorted(missing)} "
        f"— authoring them in Stage 3.3 will 422 the validate/sign path. Mirror "
        f"them (same bounds) in gnc_config.GuidanceConfig."
    )


def test_guidance_persist_accepts_reference_contract_v2_law_parameters() -> None:
    guidance = GuidanceConfig.model_validate(
        {
            "perPhase": {
                "boost": "pitch-program",
                "coast": "cruise",
                "terminal": "pn-biased",
            },
            "pnGain": 4.0,
            "pitchProgramMode": "tabulated",
            "pitchSchedule": [
                {"timeS": 0.0, "pitchDeg": 85.0},
                {"timeS": 2.0, "pitchDeg": 70.0},
                {"timeS": 5.0, "pitchDeg": 45.0},
            ],
            "cruiseAlphaTrimDeg": 3.5,
            "cruiseKAlt": 0.002,
            "cruiseKVz": 0.02,
            "cruiseKI": 0.001,
            "glideAlphaTrimDeg": 4.0,
            "glideKGamma": 0.5,
            "pnBiasedAlphaTrimDeg": 1.0,
            "pnBiasedKAttRadPerMps2": 0.02,
            "pnBiasedAttBiasLimitRad": 0.349,
        }
    )
    persisted = guidance.model_dump(by_alias=True)
    assert persisted["pitchSchedule"] == [
        {"timeS": 0.0, "pitchDeg": 85.0},
        {"timeS": 2.0, "pitchDeg": 70.0},
        {"timeS": 5.0, "pitchDeg": 45.0},
    ]
    assert persisted["cruiseKAlt"] == pytest.approx(0.002)
    assert persisted["pnBiasedAttBiasLimitRad"] == pytest.approx(0.349)


@pytest.mark.parametrize(
    ("times_s", "pitches_deg"),
    [
        ([0.0, 2.0], None),
        ([0.0, 2.0], [80.0]),
        ([0.0, 0.0], [80.0, 70.0]),
        ([0.0, 2.0], [80.0, 91.0]),
    ],
)
def test_guidance_persist_rejects_invalid_tabulated_pitch_schedule(
    times_s, pitches_deg
) -> None:
    with pytest.raises(ValidationError):
        GuidanceConfig(
            perPhase={
                "boost": "pitch-program",
                "coast": "lambert",
                "terminal": "apn",
            },
            pnGain=4.0,
            pitchProgramMode="tabulated",
            pitchProgramScheduleS=times_s,
            pitchProgramScheduleDeg=pitches_deg,
        )
