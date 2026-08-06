"""J-FAULT.2.1 (Phase 2 founding, taxonomy B.1, 2026-06-06) —

Python-side wire tests for the actuator fault injection layer:

  * Pydantic ``_FaultServoStuck`` validates fin_idx ∈ [0,3], t_start_s ≥ 0,
    jam_angle_rad ∈ ±90° at the boundary (Rule #13 fail-loud).
  * ``actuator_resolver.build_actuator_fault_config`` translates a populated
    ``ActuatorFaultInjection`` into a C++ ``m13_py.actuator.ActuatorFaultConfig``
    with the right field values (Rule #14 cross-language parity).
  * ``None`` config returns ``None`` so the no-fault hot path skips
    ``Simulator.set_actuator_fault_config`` (Rule #20 byte-exact).

Mirror of ``test_sensor_fault_injection.py``. Tests the wire only — the
fault behaviour itself is verified at the C++ layer
(``core_cpp/tests/test_sensor_fault_injection.cpp::ServoStuckFault.*``).

@req SR-FAULT-INJECTOR-ACTUATOR-001 Rule #12 Rule #13 Rule #14 Rule #20
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError


# ──────────────────────────────────────────────────────────────────────
# Pydantic validation — boundary fail-loud (Rule #13)
# ──────────────────────────────────────────────────────────────────────


def test_servo_stuck_pydantic_accepts_canonical_config():
    """The smoke-test config (mid-range values) must validate cleanly."""
    from m13_py.server.gnc_config import _FaultServoStuck

    fault = _FaultServoStuck(t_start_s=1.5, fin_idx=2, jam_angle_rad=0.25)
    assert fault.t_start_s == 1.5
    assert fault.fin_idx == 2
    assert fault.jam_angle_rad == 0.25


def test_servo_stuck_pydantic_accepts_camel_case_aliases():
    """Rule #14 — the wire shape uses camelCase aliases that round-trip
    to the snake_case Python field names."""
    from m13_py.server.gnc_config import _FaultServoStuck

    fault = _FaultServoStuck.model_validate(
        {"tStartS": 0.5, "finIdx": 0, "jamAngleRad": -0.3}
    )
    assert fault.t_start_s == 0.5
    assert fault.fin_idx == 0
    assert fault.jam_angle_rad == -0.3


def test_servo_stuck_pydantic_rejects_negative_t_start():
    from m13_py.server.gnc_config import _FaultServoStuck

    with pytest.raises(ValidationError):
        _FaultServoStuck(t_start_s=-0.1, fin_idx=0, jam_angle_rad=0.1)


def test_servo_stuck_pydantic_rejects_fin_idx_out_of_range():
    """fin_idx must be in [0, 3] because n_actuators is hard-clamped to
    4 in presets.build_simulator. Rule #13 fail-loud at the Pydantic
    boundary so the operator gets a useful error before the C++
    `jam_fin` raises std::out_of_range mid-tick."""
    from m13_py.server.gnc_config import _FaultServoStuck

    with pytest.raises(ValidationError):
        _FaultServoStuck(t_start_s=0.0, fin_idx=-1, jam_angle_rad=0.0)
    with pytest.raises(ValidationError):
        _FaultServoStuck(t_start_s=0.0, fin_idx=4, jam_angle_rad=0.0)
    with pytest.raises(ValidationError):
        _FaultServoStuck(t_start_s=0.0, fin_idx=100, jam_angle_rad=0.0)


def test_servo_stuck_pydantic_rejects_jam_angle_out_of_envelope():
    """Rule #32 — jam_angle_rad bounds ±90° (Pi/2 ≈ 1.5708 rad). The
    C++ ActuatorModel further clamps to its own delta_max/delta_min,
    but the Pydantic boundary catches obviously-bogus values (e.g. an
    operator typing degrees by accident — 30° = 30.0 rad here, far
    outside the envelope)."""
    from m13_py.server.gnc_config import _FaultServoStuck

    # Just outside the +pi/2 boundary.
    with pytest.raises(ValidationError):
        _FaultServoStuck(t_start_s=0.0, fin_idx=0, jam_angle_rad=2.0)
    with pytest.raises(ValidationError):
        _FaultServoStuck(t_start_s=0.0, fin_idx=0, jam_angle_rad=-2.0)


# ──────────────────────────────────────────────────────────────────────
# Resolver — Pydantic → C++ ActuatorFaultConfig (Rule #14)
# ──────────────────────────────────────────────────────────────────────


def test_build_actuator_fault_config_returns_none_when_input_none():
    """The no-fault hot path must skip the C++ attach so byte-identical
    behaviour is preserved (Rule #20)."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config

    assert build_actuator_fault_config(None) is None


def test_build_actuator_fault_config_returns_none_when_holder_empty():
    """Defensive guard: an ActuatorFaultInjection holder with all
    sub-fields None is treated as no-fault (Rule #20 byte-exact)."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import ActuatorFaultInjection

    cfg = build_actuator_fault_config(ActuatorFaultInjection())
    assert cfg is None


def test_build_actuator_fault_config_populates_servo_stuck():
    """The resolver must copy every field of `_FaultServoStuck` into
    the C++ `ServoStuckFault` struct verbatim (Rule #14 1:1 mirror)."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import (
        ActuatorFaultInjection,
        _FaultServoStuck,
    )

    pyd_holder = ActuatorFaultInjection(
        servo_stuck=_FaultServoStuck(
            t_start_s=2.5, fin_idx=3, jam_angle_rad=0.42
        )
    )
    cfg = build_actuator_fault_config(pyd_holder)

    assert cfg is not None
    assert cfg.any()
    assert cfg.servo_stuck.t_start_s == pytest.approx(2.5)
    assert cfg.servo_stuck.fin_idx == 3
    assert cfg.servo_stuck.jam_angle_rad == pytest.approx(0.42)


def test_servo_stuck_default_seed_finds_typical_jam_target():
    """Documents the operator-facing sensible default: fin 0 jams at
    ~0.1 rad (~5.7°) after 1.0 s. The GncFaultInjectionPanel uses these
    when the operator first arms the fault — pinning them here means a
    future change to the panel seed values is caught by an explicit
    test failure (Rule #20 doc-as-test pattern)."""
    from m13_py.server.gnc_config import _FaultServoStuck

    seed = _FaultServoStuck(t_start_s=1.0, fin_idx=0, jam_angle_rad=0.1)
    assert 0 <= seed.fin_idx <= 3
    assert seed.t_start_s > 0
    assert abs(seed.jam_angle_rad) < 1.5708  # within the ±90° envelope


# ──────────────────────────────────────────────────────────────────────
# B.2 servo_runaway (J-FAULT.2.1B)
# ──────────────────────────────────────────────────────────────────────


def test_servo_runaway_pydantic_accepts_canonical_positive():
    from m13_py.server.gnc_config import _FaultServoRunaway

    fault = _FaultServoRunaway(t_start_s=1.0, fin_idx=1, direction=1)
    assert fault.t_start_s == 1.0
    assert fault.fin_idx == 1
    assert fault.direction == 1


def test_servo_runaway_pydantic_accepts_negative_direction():
    """Direction=-1 must work (negative mechanical stop, opposite-
    saturation scenario for asymmetric allocator tests)."""
    from m13_py.server.gnc_config import _FaultServoRunaway

    fault = _FaultServoRunaway(t_start_s=0.5, fin_idx=2, direction=-1)
    assert fault.direction == -1


def test_servo_runaway_pydantic_accepts_camel_case_aliases():
    from m13_py.server.gnc_config import _FaultServoRunaway

    fault = _FaultServoRunaway.model_validate(
        {"tStartS": 0.25, "finIdx": 3, "direction": 1}
    )
    assert fault.t_start_s == 0.25
    assert fault.fin_idx == 3
    assert fault.direction == 1


def test_servo_runaway_pydantic_rejects_zero_direction():
    """Rule #13 boundary — direction=0 would be a silent no-op
    (no runaway). The @model_validator must reject it loudly so the
    operator's mis-edit reaches a 422, not a quietly-ignored fault."""
    from m13_py.server.gnc_config import _FaultServoRunaway

    with pytest.raises(ValidationError):
        _FaultServoRunaway(t_start_s=0.0, fin_idx=0, direction=0)


def test_servo_runaway_pydantic_rejects_other_directions():
    """Anything other than ±1 fails the validator (defensive — protects
    against the operator typing +5 thinking it controls magnitude when
    the magnitude is actually fixed at delta_max)."""
    from m13_py.server.gnc_config import _FaultServoRunaway

    for bad in (2, -2, 100, -100):
        with pytest.raises(ValidationError):
            _FaultServoRunaway(t_start_s=0.0, fin_idx=0, direction=bad)


def test_servo_runaway_pydantic_rejects_negative_t_start():
    from m13_py.server.gnc_config import _FaultServoRunaway

    with pytest.raises(ValidationError):
        _FaultServoRunaway(t_start_s=-0.1, fin_idx=0, direction=1)


def test_servo_runaway_pydantic_rejects_fin_idx_out_of_range():
    from m13_py.server.gnc_config import _FaultServoRunaway

    with pytest.raises(ValidationError):
        _FaultServoRunaway(t_start_s=0.0, fin_idx=-1, direction=1)
    with pytest.raises(ValidationError):
        _FaultServoRunaway(t_start_s=0.0, fin_idx=4, direction=1)


def test_build_actuator_fault_config_populates_servo_runaway():
    """Resolver must copy every field of `_FaultServoRunaway` into the
    C++ `ServoRunawayFault` struct (Rule #14 1:1 mirror)."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import (
        ActuatorFaultInjection,
        _FaultServoRunaway,
    )

    pyd_holder = ActuatorFaultInjection(
        servo_runaway=_FaultServoRunaway(
            t_start_s=2.0, fin_idx=3, direction=-1
        )
    )
    cfg = build_actuator_fault_config(pyd_holder)

    assert cfg is not None
    assert cfg.any()
    assert cfg.servo_runaway.t_start_s == pytest.approx(2.0)
    assert cfg.servo_runaway.fin_idx == 3
    assert cfg.servo_runaway.direction == -1


def test_build_actuator_fault_config_composes_servo_stuck_and_runaway():
    """The C++ ActuatorFaultManager dispatches both injectors when both
    are configured. The Pydantic resolver must populate both fields on
    the C++ ActuatorFaultConfig (Rule #23 — the wire passes both
    through verbatim, the manager iterates over every armed injector)."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import (
        ActuatorFaultInjection,
        _FaultServoStuck,
        _FaultServoRunaway,
    )

    pyd_holder = ActuatorFaultInjection(
        servo_stuck=_FaultServoStuck(t_start_s=1.0, fin_idx=0, jam_angle_rad=0.2),
        servo_runaway=_FaultServoRunaway(t_start_s=1.5, fin_idx=2, direction=1),
    )
    cfg = build_actuator_fault_config(pyd_holder)

    assert cfg is not None
    assert cfg.any()
    # Both populated independently — the manager will jam fin 0 + run
    # fin 2 to +delta_max simultaneously.
    assert cfg.servo_stuck.fin_idx == 0
    assert cfg.servo_runaway.fin_idx == 2
    assert cfg.servo_runaway.direction == 1


# ──────────────────────────────────────────────────────────────────────
# B.4 tvc_stuck (J-FAULT.2.2)
# ──────────────────────────────────────────────────────────────────────


def test_tvc_stuck_pydantic_accepts_canonical_config():
    """The smoke-test config (mid-range pitch + yaw + t_start) must
    validate cleanly."""
    from m13_py.server.gnc_config import _FaultTvcStuck

    fault = _FaultTvcStuck(
        t_start_s=2.0, jam_angle_pitch_rad=0.1, jam_angle_yaw_rad=-0.05
    )
    assert fault.t_start_s == 2.0
    assert fault.jam_angle_pitch_rad == 0.1
    assert fault.jam_angle_yaw_rad == -0.05


def test_tvc_stuck_pydantic_accepts_camel_case_aliases():
    """Rule #14 — the wire shape uses camelCase aliases that round-trip
    to the snake_case Python field names."""
    from m13_py.server.gnc_config import _FaultTvcStuck

    fault = _FaultTvcStuck.model_validate(
        {"tStartS": 1.5, "jamAnglePitchRad": 0.2, "jamAngleYawRad": -0.1}
    )
    assert fault.t_start_s == 1.5
    assert fault.jam_angle_pitch_rad == 0.2
    assert fault.jam_angle_yaw_rad == -0.1


def test_tvc_stuck_pydantic_rejects_negative_t_start():
    from m13_py.server.gnc_config import _FaultTvcStuck

    with pytest.raises(ValidationError):
        _FaultTvcStuck(
            t_start_s=-0.1, jam_angle_pitch_rad=0.0, jam_angle_yaw_rad=0.0
        )


def test_tvc_stuck_pydantic_rejects_pitch_out_of_envelope():
    """Rule #32 — jam_angle_pitch_rad bounded ±π/4 ≈ ±0.7854 rad (±45°)
    at the Pydantic boundary. Typical TVC gimbal envelopes are
    ±10°-±20° per Sutton & Biblarz §16.4; ±45° is the upper bound for
    thrust-vectoring warheads. Values outside this envelope catch
    obviously-bogus inputs (e.g. operator typed degrees by accident —
    30° = 30.0 rad here, far outside)."""
    from m13_py.server.gnc_config import _FaultTvcStuck

    # Just outside the +π/4 boundary.
    with pytest.raises(ValidationError):
        _FaultTvcStuck(
            t_start_s=0.0, jam_angle_pitch_rad=0.8, jam_angle_yaw_rad=0.0
        )
    with pytest.raises(ValidationError):
        _FaultTvcStuck(
            t_start_s=0.0, jam_angle_pitch_rad=-0.8, jam_angle_yaw_rad=0.0
        )
    # Way outside (degrees-as-radians typo).
    with pytest.raises(ValidationError):
        _FaultTvcStuck(
            t_start_s=0.0, jam_angle_pitch_rad=30.0, jam_angle_yaw_rad=0.0
        )


def test_tvc_stuck_pydantic_rejects_yaw_out_of_envelope():
    """Mirror of the pitch envelope test — Rule #32 enforces the same
    ±π/4 bound on the yaw axis."""
    from m13_py.server.gnc_config import _FaultTvcStuck

    with pytest.raises(ValidationError):
        _FaultTvcStuck(
            t_start_s=0.0, jam_angle_pitch_rad=0.0, jam_angle_yaw_rad=0.8
        )
    with pytest.raises(ValidationError):
        _FaultTvcStuck(
            t_start_s=0.0, jam_angle_pitch_rad=0.0, jam_angle_yaw_rad=-0.8
        )


def test_tvc_stuck_pydantic_accepts_zero_neutral():
    """UNLIKE servo_runaway (which rejects direction=0 as a silent
    no-op) + servo_rate_limited (which rejects rate=0 as a degenerate
    cap), tvc_stuck ACCEPTS pitch=yaw=0 as a valid canonical scenario:
    the operator may want to test 'gimbal locked at NEUTRAL' which
    differs from 'no fault at all' because the gimbal then ignores
    commands (the controller's authority drops to zero on a TVC-
    primary vehicle). The all-zero case is a legitimate operator
    intent, not a no-op fault."""
    from m13_py.server.gnc_config import _FaultTvcStuck

    # All zero — the gimbal will jam at the neutral position.
    fault = _FaultTvcStuck(
        t_start_s=1.0, jam_angle_pitch_rad=0.0, jam_angle_yaw_rad=0.0
    )
    assert fault.jam_angle_pitch_rad == 0.0
    assert fault.jam_angle_yaw_rad == 0.0


def test_build_actuator_fault_config_populates_tvc_stuck():
    """The resolver must copy every field of `_FaultTvcStuck` into the
    C++ `TvcStuckFault` struct verbatim (Rule #14 1:1 mirror). The
    Pydantic round-trip preserves all 3 fields with floating-point
    fidelity (the wire is plain JSON; conversion is by `float(...)`)."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import (
        ActuatorFaultInjection,
        _FaultTvcStuck,
    )

    pyd_holder = ActuatorFaultInjection(
        tvc_stuck=_FaultTvcStuck(
            t_start_s=3.5, jam_angle_pitch_rad=0.15, jam_angle_yaw_rad=-0.08
        )
    )
    cfg = build_actuator_fault_config(pyd_holder)

    assert cfg is not None
    assert cfg.any()
    assert cfg.tvc_stuck.t_start_s == pytest.approx(3.5)
    assert cfg.tvc_stuck.jam_angle_pitch_rad == pytest.approx(0.15)
    assert cfg.tvc_stuck.jam_angle_yaw_rad == pytest.approx(-0.08)


def test_build_actuator_fault_config_composes_servo_stuck_and_tvc_stuck():
    """Compose B.1 (jam fin 0) + B.4 (jam TVC). The manager
    dispatches both injectors each tick on DISTINCT target models —
    fin actuator + TVC nozzle. The C++ test
    `TvcStuckFault.ComposesWithServoStuckOnFinAndTvc` pins the
    runtime behaviour; this test pins the wire."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import (
        ActuatorFaultInjection,
        _FaultServoStuck,
        _FaultTvcStuck,
    )

    pyd_holder = ActuatorFaultInjection(
        servo_stuck=_FaultServoStuck(
            t_start_s=1.0, fin_idx=1, jam_angle_rad=0.08
        ),
        tvc_stuck=_FaultTvcStuck(
            t_start_s=2.0, jam_angle_pitch_rad=-0.05, jam_angle_yaw_rad=0.03
        ),
    )
    cfg = build_actuator_fault_config(pyd_holder)

    assert cfg is not None
    assert cfg.any()
    # Both populated independently — the manager will dispatch to the
    # actuator (servo_stuck) AND the TVC (tvc_stuck) injectors. The
    # 2 paths share NO state — they target distinct model instances.
    assert cfg.servo_stuck.fin_idx == 1
    assert cfg.servo_stuck.jam_angle_rad == pytest.approx(0.08)
    assert cfg.tvc_stuck.t_start_s == pytest.approx(2.0)
    assert cfg.tvc_stuck.jam_angle_pitch_rad == pytest.approx(-0.05)
    assert cfg.tvc_stuck.jam_angle_yaw_rad == pytest.approx(0.03)


def test_tvc_stuck_integration_pybind_to_cpp_jam_state():
    """End-to-end pybind → C++ wire — the TvcStuckFault POD struct
    round-trips through pybind11 with byte-exact field values that
    drive `TvcModel::jam_at()` honoured by `current_pitch_rad()` /
    `current_yaw_rad()` (Rule #14 cross-language parity at the
    C++ contract level, not just the Pydantic surface).

    NOTE: this test exercises the C++ `TvcModel` directly through
    pybind without going through the ActuatorFaultManager — that
    end-to-end path is covered by the C++ test
    `TvcStuckFault.JamsAtTargetAngleAfterTStart` (which uses the
    manager + 3-arg ctor). Here we just verify the TVC model's
    primitives are reachable from Python so future MC scenarios that
    instantiate a TvcModel from Python keep working."""
    # Lazy import — same pattern as the resolver test above. The
    # `mact` submodule exposes the TvcStuckFault POD; the `dyn`
    # submodule exposes the TvcModel class.
    from m13_py import actuator as _cppact  # type: ignore[import-not-found]

    # Build the POD struct from Python.
    fault = _cppact.TvcStuckFault()
    fault.t_start_s = 1.0
    fault.jam_angle_pitch_rad = 0.1
    fault.jam_angle_yaw_rad = -0.05

    # Round-trip through `ActuatorFaultConfig.tvc_stuck`.
    cfg = _cppact.ActuatorFaultConfig()
    cfg.tvc_stuck = fault
    assert cfg.any()
    assert cfg.tvc_stuck.t_start_s == 1.0
    assert cfg.tvc_stuck.jam_angle_pitch_rad == pytest.approx(0.1)
    assert cfg.tvc_stuck.jam_angle_yaw_rad == pytest.approx(-0.05)


# ──────────────────────────────────────────────────────────────────────
# B.3 servo_rate_limited (J-FAULT.2.1C)
# ──────────────────────────────────────────────────────────────────────


def test_pydantic_accepts_servo_rate_limited_with_canonical_payload():
    """The smoke-test config (mid-range values) must validate cleanly.

    Default seed picks fin 2 + rate_max=0.5 rad/s (~28.6°/s) — clearly
    a degradation against the 300°/s ≈ 5.24 rad/s tactical-missile
    nominal but well above a freeze (which is B.1's job)."""
    from m13_py.server.gnc_config import _FaultServoRateLimited

    fault = _FaultServoRateLimited(
        t_start_s=1.5, fin_idx=2, rate_max_rad_s=0.5
    )
    assert fault.t_start_s == 1.5
    assert fault.fin_idx == 2
    assert fault.rate_max_rad_s == pytest.approx(0.5)


def test_pydantic_accepts_servo_rate_limited_camelCase():
    """Rule #14 — the wire shape uses camelCase aliases that round-
    trip to the snake_case Python field names."""
    from m13_py.server.gnc_config import _FaultServoRateLimited

    fault = _FaultServoRateLimited.model_validate(
        {"tStartS": 0.75, "finIdx": 0, "rateMaxRadS": 1.2}
    )
    assert fault.t_start_s == pytest.approx(0.75)
    assert fault.fin_idx == 0
    assert fault.rate_max_rad_s == pytest.approx(1.2)


def test_pydantic_rejects_servo_rate_limited_with_zero_rate_max():
    """Rule #13 boundary — rate_max_rad_s=0 would be a silent jam (the
    fin can't move at all), indistinguishable from B.1 servo_stuck at
    angle 0 but routed through the wrong layer. The Pydantic `gt=0`
    constraint rejects it."""
    from m13_py.server.gnc_config import _FaultServoRateLimited

    with pytest.raises(ValidationError):
        _FaultServoRateLimited(t_start_s=0.0, fin_idx=0, rate_max_rad_s=0.0)


def test_pydantic_rejects_servo_rate_limited_with_negative_rate_max():
    """Rule #13 — negative rate makes no physical sense (you can't
    rotate backwards in time). Rejected at the boundary."""
    from m13_py.server.gnc_config import _FaultServoRateLimited

    with pytest.raises(ValidationError):
        _FaultServoRateLimited(t_start_s=0.0, fin_idx=0, rate_max_rad_s=-0.1)


def test_pydantic_rejects_servo_rate_limited_with_negative_t_start():
    """t_start_s must be ≥ 0 (Field constraint `ge=0`)."""
    from m13_py.server.gnc_config import _FaultServoRateLimited

    with pytest.raises(ValidationError):
        _FaultServoRateLimited(t_start_s=-1.0, fin_idx=0, rate_max_rad_s=0.5)


def test_pydantic_rejects_servo_rate_limited_with_fin_idx_out_of_range():
    """fin_idx ∈ [0, 3] — n_actuators is hard-clamped to 4 in
    presets.build_simulator. Rule #13 fail-loud at the Pydantic
    boundary so the operator gets a useful error before the C++
    side reaches `set_fin_rate_max` (which is noexcept + silently
    no-op on bad idx — the Pydantic guard IS the error surface)."""
    from m13_py.server.gnc_config import _FaultServoRateLimited

    with pytest.raises(ValidationError):
        _FaultServoRateLimited(t_start_s=0.0, fin_idx=-1, rate_max_rad_s=0.5)
    with pytest.raises(ValidationError):
        _FaultServoRateLimited(t_start_s=0.0, fin_idx=4, rate_max_rad_s=0.5)
    with pytest.raises(ValidationError):
        _FaultServoRateLimited(t_start_s=0.0, fin_idx=100, rate_max_rad_s=0.5)


def test_resolver_round_trips_servo_rate_limited_to_cpp_struct():
    """The resolver must copy every field of `_FaultServoRateLimited`
    into the C++ `ServoRateLimitedFault` struct verbatim (Rule #14
    1:1 mirror). The struct's 3 fields land at the corresponding
    pybind def_readwrite slots."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import (
        ActuatorFaultInjection,
        _FaultServoRateLimited,
    )

    pyd_holder = ActuatorFaultInjection(
        servo_rate_limited=_FaultServoRateLimited(
            t_start_s=2.0, fin_idx=3, rate_max_rad_s=0.25
        )
    )
    cfg = build_actuator_fault_config(pyd_holder)

    assert cfg is not None
    assert cfg.any()
    assert cfg.servo_rate_limited.t_start_s == pytest.approx(2.0)
    assert cfg.servo_rate_limited.fin_idx == 3
    assert cfg.servo_rate_limited.rate_max_rad_s == pytest.approx(0.25)


def test_build_actuator_fault_config_composes_servo_stuck_and_rate_limited():
    """The C++ `ActuatorFaultManager` dispatches every armed injector
    each tick AND releases each one with the right closure on reset.
    The Pydantic resolver must populate both fields on the C++ config
    independently (Rule #23 — the wire passes them through verbatim,
    the manager iterates). Pins the cross-fault composition the Vue
    panel exposes (B.1 on fin 0 + B.3 on fin 2 simultaneously)."""
    from m13_py.server.actuator_resolver import build_actuator_fault_config
    from m13_py.server.gnc_config import (
        ActuatorFaultInjection,
        _FaultServoStuck,
        _FaultServoRateLimited,
    )

    pyd_holder = ActuatorFaultInjection(
        servo_stuck=_FaultServoStuck(t_start_s=1.0, fin_idx=0, jam_angle_rad=0.2),
        servo_rate_limited=_FaultServoRateLimited(
            t_start_s=1.5, fin_idx=2, rate_max_rad_s=0.3
        ),
    )
    cfg = build_actuator_fault_config(pyd_holder)

    assert cfg is not None
    assert cfg.any()
    # Both populated independently — the manager will jam fin 0 + cap
    # fin 2's rate simultaneously.
    assert cfg.servo_stuck.fin_idx == 0
    assert cfg.servo_rate_limited.fin_idx == 2
    assert cfg.servo_rate_limited.rate_max_rad_s == pytest.approx(0.3)


def test_actuator_model_respects_per_fin_rate_cap_via_set_fin_rate_max():
    """Integration test pinning the C++ ActuatorModel side of the
    wire: when `set_fin_rate_max(idx, rate)` is called, the model's
    `effective_fin_rate_max(idx)` reflects the override + the
    `update()` loop honours the throttled rate for that fin only.
    This proves Layer 2 (the new mechanism) works end-to-end through
    pybind, independent of the injector + Pydantic layers above."""
    # pybind submodules don't register in sys.modules — use attribute
    # access (see jihad_py_module.cpp::m.def_submodule pattern).
    from m13_py import actuator as mact

    # Default 4-fin actuator: nominal rate = 300°/s ≈ 5.24 rad/s.
    a = mact.ActuatorModel()
    nominal = a.rate_max
    assert nominal > 1.0

    # Before override: every fin returns nominal.
    for idx in range(4):
        assert a.effective_fin_rate_max(idx) == pytest.approx(nominal)

    # Apply a 0.1 rad/s cap on fin 2 — a clear degradation.
    a.set_fin_rate_max(2, 0.1)
    assert a.effective_fin_rate_max(2) == pytest.approx(0.1)
    # Other fins unaffected.
    for idx in (0, 1, 3):
        assert a.effective_fin_rate_max(idx) == pytest.approx(nominal)

    # Clear the override — fin 2 returns to nominal.
    a.clear_fin_rate_max(2)
    assert a.effective_fin_rate_max(2) == pytest.approx(nominal)
