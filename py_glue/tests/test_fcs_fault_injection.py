"""J-FAULT.9 (Phase 9, 2026-06-07) — Python unit tests for the 4 FCS
computer fault models, the holder, the resolver, and the pybind
round-trip. Mirror of `test_engine_fault_injection.py` (Phase 3
sibling).

Memory ECC error is intentionally absent — that fault was REMOVED
permanently per operator decision 2026-06-19 (host sim cannot model
STM32H7 ECC); it is no longer a planned fault.

Coverage (~25 tests):
  * Pydantic validation — defaults, envelopes (ge/le), NaN/Inf
    refusal, alias round-trip (camelCase ↔ snake_case).
  * Holder — Optional[None] semantics, partial arming.
  * Resolver — None → None, single + full holder → C++ POD,
    enum string → C++ enum mapping (Rule #14 + Rule #56).
  * Round-trip — pybind C++ classes mirror the Pydantic shape.
"""

from __future__ import annotations

import math

import pytest

from m13_py.server.gnc_config import (
    _FaultFcs,
    _FaultMathNan,
    _FaultStackOverflow,
    _FaultWatchdogTimeout,
    _FaultWcetViolation,
)
from m13_py.server.fcs_resolver import build_fcs_fault_config


# ── H.1 _FaultWatchdogTimeout ───────────────────────────────────────


class TestFaultWatchdogTimeout:
    def test_defaults_minimal(self):
        f = _FaultWatchdogTimeout(tStartS=0.0)
        assert f.t_start_s == 0.0
        assert f.recovery_delay_s == 0.1  # header default

    def test_envelope_recovery_too_small_rejects(self):
        with pytest.raises(Exception):
            _FaultWatchdogTimeout(tStartS=0.0, recoveryDelayS=0.0)

    def test_envelope_recovery_too_large_rejects(self):
        with pytest.raises(Exception):
            _FaultWatchdogTimeout(tStartS=0.0, recoveryDelayS=10.0)

    def test_negative_t_start_rejects(self):
        with pytest.raises(Exception):
            _FaultWatchdogTimeout(tStartS=-1.0)

    def test_non_finite_t_start_rejects(self):
        # Pydantic `ge=0` or model_validator catches non-finite —
        # both are loud refusals at the boundary.
        with pytest.raises(Exception):
            _FaultWatchdogTimeout(tStartS=math.inf)

    def test_alias_round_trip(self):
        f = _FaultWatchdogTimeout(tStartS=2.5, recoveryDelayS=0.2)
        # by_alias=True returns the camelCase wire shape (Rule #14)
        d = f.model_dump(by_alias=True)
        assert d == {"tStartS": 2.5, "recoveryDelayS": 0.2}


# ── H.2 _FaultMathNan ───────────────────────────────────────────────


class TestFaultMathNan:
    def test_defaults_target_velocity(self):
        f = _FaultMathNan(tStartS=0.0)
        assert f.target == "velocity"

    def test_all_4_targets_accepted(self):
        for t in ["position", "velocity", "attitude", "angularRate"]:
            f = _FaultMathNan(tStartS=0.0, target=t)
            assert f.target == t

    def test_invalid_target_rejects(self):
        with pytest.raises(Exception):
            _FaultMathNan(tStartS=0.0, target="invalid")  # not in Literal

    def test_negative_t_start_rejects(self):
        with pytest.raises(Exception):
            _FaultMathNan(tStartS=-0.1)

    def test_non_finite_t_start_rejects(self):
        # Pydantic `ge=0` catches NaN before the model_validator runs;
        # acceptable — both refusal paths surface a loud error.
        with pytest.raises(Exception):
            _FaultMathNan(tStartS=float("nan"))


# ── H.3 _FaultStackOverflow ─────────────────────────────────────────


class TestFaultStackOverflow:
    def test_defaults_target_control_recovery_1(self):
        f = _FaultStackOverflow(tStartS=0.0)
        assert f.target == "control"
        assert f.recovery_ticks == 1

    def test_all_4_targets_accepted(self):
        for t in ["navigation", "guidance", "control", "allocator"]:
            f = _FaultStackOverflow(tStartS=0.0, target=t)
            assert f.target == t

    def test_recovery_ticks_envelope(self):
        with pytest.raises(Exception):
            _FaultStackOverflow(tStartS=0.0, recoveryTicks=0)
        with pytest.raises(Exception):
            _FaultStackOverflow(tStartS=0.0, recoveryTicks=2000)


# ── H.4 _FaultWcetViolation ─────────────────────────────────────────


class TestFaultWcetViolation:
    def test_defaults(self):
        f = _FaultWcetViolation(tStartS=0.0)
        assert f.delay_factor == 2.0
        assert f.affected_ticks == 1
        assert f.mode == "stretch"

    def test_delay_factor_envelope(self):
        # Below 1.1 should reject
        with pytest.raises(Exception):
            _FaultWcetViolation(tStartS=0.0, delayFactor=1.0)
        # Above 10.0 should reject
        with pytest.raises(Exception):
            _FaultWcetViolation(tStartS=0.0, delayFactor=20.0)
        # 1.1 boundary accepted
        f = _FaultWcetViolation(tStartS=0.0, delayFactor=1.1)
        assert f.delay_factor == 1.1

    def test_affected_ticks_envelope(self):
        with pytest.raises(Exception):
            _FaultWcetViolation(tStartS=0.0, affectedTicks=0)
        with pytest.raises(Exception):
            _FaultWcetViolation(tStartS=0.0, affectedTicks=200)

    def test_mode_skip_accepted(self):
        f = _FaultWcetViolation(tStartS=0.0, mode="skip")
        assert f.mode == "skip"


# ── _FaultFcs holder ────────────────────────────────────────────────


class TestFaultFcsHolder:
    def test_empty_holder_all_none(self):
        h = _FaultFcs()
        assert h.watchdog_timeout is None
        assert h.math_nan is None
        assert h.stack_overflow is None
        assert h.wcet_violation is None

    def test_partial_arming(self):
        h = _FaultFcs(
            watchdogTimeout=_FaultWatchdogTimeout(tStartS=1.0),
        )
        assert h.watchdog_timeout is not None
        assert h.math_nan is None  # only one armed

    def test_full_arming(self):
        h = _FaultFcs(
            watchdogTimeout=_FaultWatchdogTimeout(tStartS=1.0),
            mathNan=_FaultMathNan(tStartS=2.0, target="attitude"),
            stackOverflow=_FaultStackOverflow(
                tStartS=3.0, target="navigation", recoveryTicks=5
            ),
            wcetViolation=_FaultWcetViolation(
                tStartS=4.0, delayFactor=3.0, affectedTicks=2, mode="skip"
            ),
        )
        assert all(
            x is not None
            for x in [
                h.watchdog_timeout,
                h.math_nan,
                h.stack_overflow,
                h.wcet_violation,
            ]
        )


# ── fcs_resolver — Pydantic → C++ POD ───────────────────────────────


class TestFcsResolver:
    def test_none_input_returns_none(self):
        assert build_fcs_fault_config(None) is None

    def test_empty_holder_returns_none(self):
        # Empty (all-None) holder ⇒ resolver returns None so the
        # Simulator never attaches the manager (Rule #20 byte-exact).
        assert build_fcs_fault_config(_FaultFcs()) is None

    def test_single_watchdog_armed(self):
        from m13_py import jihad_py as jp

        h = _FaultFcs(
            watchdogTimeout=_FaultWatchdogTimeout(tStartS=2.0, recoveryDelayS=0.2)
        )
        cfg = build_fcs_fault_config(h)
        assert cfg is not None
        assert cfg.any()
        assert cfg.watchdog_timeout is not None
        assert cfg.watchdog_timeout.t_start_s == 2.0
        assert cfg.watchdog_timeout.recovery_delay_s == 0.2
        assert cfg.math_nan is None
        assert cfg.stack_overflow is None
        assert cfg.wcet_violation is None

    def test_math_nan_target_enum_mapping(self):
        from m13_py import jihad_py as jp

        for ts_target, cpp_target in [
            ("position", jp.fcs_faults.NanTarget.Position),
            ("velocity", jp.fcs_faults.NanTarget.Velocity),
            ("attitude", jp.fcs_faults.NanTarget.Attitude),
            ("angularRate", jp.fcs_faults.NanTarget.AngularRate),
        ]:
            h = _FaultFcs(mathNan=_FaultMathNan(tStartS=1.0, target=ts_target))
            cfg = build_fcs_fault_config(h)
            assert cfg.math_nan.target == cpp_target

    def test_stack_overflow_target_enum_mapping(self):
        from m13_py import jihad_py as jp

        for ts_target, cpp_target in [
            ("navigation", jp.fcs_faults.StackOverflowTarget.Navigation),
            ("guidance", jp.fcs_faults.StackOverflowTarget.Guidance),
            ("control", jp.fcs_faults.StackOverflowTarget.Control),
            ("allocator", jp.fcs_faults.StackOverflowTarget.Allocator),
        ]:
            h = _FaultFcs(
                stackOverflow=_FaultStackOverflow(
                    tStartS=1.0, target=ts_target, recoveryTicks=3
                )
            )
            cfg = build_fcs_fault_config(h)
            assert cfg.stack_overflow.target == cpp_target
            assert cfg.stack_overflow.recovery_ticks == 3

    def test_wcet_mode_enum_mapping(self):
        from m13_py import jihad_py as jp

        for ts_mode, cpp_mode in [
            ("stretch", jp.fcs_faults.WcetMode.Stretch),
            ("skip", jp.fcs_faults.WcetMode.Skip),
        ]:
            h = _FaultFcs(
                wcetViolation=_FaultWcetViolation(
                    tStartS=1.0, delayFactor=2.5, affectedTicks=2, mode=ts_mode
                )
            )
            cfg = build_fcs_fault_config(h)
            assert cfg.wcet_violation.mode == cpp_mode
            assert cfg.wcet_violation.delay_factor == 2.5
            assert cfg.wcet_violation.affected_ticks == 2

    def test_full_holder_all_4_armed(self):
        h = _FaultFcs(
            watchdogTimeout=_FaultWatchdogTimeout(tStartS=1.0, recoveryDelayS=0.05),
            mathNan=_FaultMathNan(tStartS=2.0, target="attitude"),
            stackOverflow=_FaultStackOverflow(
                tStartS=3.0, target="control", recoveryTicks=10
            ),
            wcetViolation=_FaultWcetViolation(
                tStartS=4.0, delayFactor=3.0, affectedTicks=3, mode="skip"
            ),
        )
        cfg = build_fcs_fault_config(h)
        assert cfg.any()
        assert cfg.watchdog_timeout.t_start_s == 1.0
        assert cfg.math_nan.t_start_s == 2.0
        assert cfg.stack_overflow.t_start_s == 3.0
        assert cfg.wcet_violation.t_start_s == 4.0


# ── pybind round-trip — pure Python ↔ C++ POD ───────────────────────


class TestPybindRoundTrip:
    def test_fcs_fault_config_pod_fields(self):
        from m13_py import jihad_py as jp

        cfg = jp.fcs_faults.FcsFaultConfig()
        assert cfg.any() is False

        wd = jp.fcs_faults.WatchdogTimeoutFault()
        wd.t_start_s = 1.5
        wd.recovery_delay_s = 0.2
        cfg.watchdog_timeout = wd
        assert cfg.any() is True
        assert cfg.watchdog_timeout.t_start_s == 1.5

    def test_run_request_carries_fcs_fault_field(self):
        # Pydantic RunRequest must accept `fcsFault` (camelCase alias)
        # — Rule #14 wire parity.
        from m13_py.server.schemas import RunRequest

        rr = RunRequest(
            preset="single_stage_tactical",
            duration=1.0,
            fcsFault=_FaultFcs(
                mathNan=_FaultMathNan(tStartS=0.5, target="velocity"),
            ),
        )
        assert rr.fcs_fault is not None
        assert rr.fcs_fault.math_nan.target == "velocity"
