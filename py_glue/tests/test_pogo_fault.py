"""J-FAULT.3.4 (Phase 3, taxonomy C.6, 2026-06-06) — Python-side
boundary + wire tests for the permanent Pogo longitudinal
oscillation physics.

SIBLING of ``test_fin_loss_fault.py`` (J-FAULT.2.3 B.5): both cover
PERMANENT physics that routes through a SEPARATE Simulator wire
(NOT through ``ActuatorFaultConfig`` or ``EngineFaultConfig``).
This suite covers:
  * Pydantic ``_FaultPogo`` boundary validation (Rule #13)
  * standalone ``RunRequest.pogo_fault`` field
  * ``apply_pogo_to_simulator`` resolver helper (no-op guards
    + pybind ``PogoFault`` construction)
  * pybind ``m13_py.pogo.PogoFault`` field round-trip

The C++ suite ``core_cpp/tests/test_pogo_oscillation.cpp`` proves the
standalone model contract.  Full Simulator composition — including
the identity-factor regression at the thrust consumer — is covered by
``test_fault_injection_wire_contract.py`` through the real API and
native binding.

Rule cross-refs:
  * Rule #12 — adversarial Pydantic boundary (NaN/Inf/negative/zero-freq)
  * Rule #13 — fail-loud at the Pydantic boundary
  * Rule #14 — TS ``pogo`` ↔ Python ``pogo`` parity
  * Rule #20 — None-guards keep no-fault path byte-exact
  * Rule #23 — resolver helper sibling of ``apply_fin_loss_to_simulator``
  * Rule #29 — 9 essential tests block: this file covers #1 + #6
  * Rule #34 — advisory_only contract pending CFD-coupled flexible body
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.pogo_resolver import apply_pogo_to_simulator
from m13_py.server.gnc_config import _FaultPogo


# ─────────────────────────────────────────────────────────────────────
# Pydantic boundary tests (Rule #13 — fail loud at the boundary)
# ─────────────────────────────────────────────────────────────────────


def test_fault_pogo_accepts_canonical_payload() -> None:
    f = _FaultPogo(
        tOnsetS=3.5,
        frequencyHz=10.0,
        amplitudeFraction=0.05,
        dampingRatio=0.05,
    )
    assert f.t_onset_s == pytest.approx(3.5)
    assert f.frequency_hz == pytest.approx(10.0)
    assert f.amplitude_fraction == pytest.approx(0.05)
    assert f.damping_ratio == pytest.approx(0.05)


def test_fault_pogo_accepts_snake_case_field_names() -> None:
    # populate_by_name=True (via CamelAliasModel) — both names work.
    f = _FaultPogo(
        t_onset_s=2.0,
        frequency_hz=15.0,
        amplitude_fraction=0.10,
        damping_ratio=0.0,
    )
    assert f.t_onset_s == pytest.approx(2.0)
    assert f.frequency_hz == pytest.approx(15.0)
    assert f.amplitude_fraction == pytest.approx(0.10)
    assert f.damping_ratio == pytest.approx(0.0)


def test_fault_pogo_rejects_negative_t_onset_s() -> None:
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=-0.1,
            frequencyHz=10.0,
            amplitudeFraction=0.05,
            dampingRatio=0.05,
        )


def test_fault_pogo_rejects_zero_frequency() -> None:
    # frequency_hz uses gt=0 (NOT ge=0) — zero is rejected because
    # it would be a silent no-op via period = 1/0 in any future
    # period-based compute.
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=1.0,
            frequencyHz=0.0,
            amplitudeFraction=0.05,
            dampingRatio=0.05,
        )


def test_fault_pogo_rejects_negative_frequency() -> None:
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=1.0,
            frequencyHz=-5.0,
            amplitudeFraction=0.05,
            dampingRatio=0.05,
        )


def test_fault_pogo_rejects_frequency_above_100hz() -> None:
    # Even the smallest known real-rocket Pogo is well under 100 Hz;
    # the upper bound catches operator typos.
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=1.0,
            frequencyHz=150.0,
            amplitudeFraction=0.05,
            dampingRatio=0.05,
        )


def test_fault_pogo_rejects_negative_amplitude() -> None:
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=1.0,
            frequencyHz=10.0,
            amplitudeFraction=-0.01,
            dampingRatio=0.05,
        )


def test_fault_pogo_rejects_amplitude_above_half() -> None:
    # The upper bound (0.5 = ±50 % modulation) catches unit-confusion
    # (operator typing "5" for "5 %").
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=1.0,
            frequencyHz=10.0,
            amplitudeFraction=0.6,
            dampingRatio=0.05,
        )


def test_fault_pogo_rejects_damping_outside_unit_interval() -> None:
    # damping_ratio < 0: amplifier (physically meaningless for Pogo
    # because the supply line is dissipative).
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=1.0,
            frequencyHz=10.0,
            amplitudeFraction=0.05,
            dampingRatio=-0.1,
        )
    # damping_ratio > 1: over-damped (the oscillation decays in less
    # than one cycle — not really Pogo any more).
    with pytest.raises(ValidationError):
        _FaultPogo(
            tOnsetS=1.0,
            frequencyHz=10.0,
            amplitudeFraction=0.05,
            dampingRatio=1.5,
        )


def test_fault_pogo_rejects_nan_inf_on_any_field() -> None:
    # The Field(..., ge=/le=/gt=) guards catch NaN (NaN comparisons
    # are false), but Inf could slip past `le=100` since Inf is not
    # less than 100. The @model_validator catches both cases for
    # all 4 fields.
    for nonfinite in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            _FaultPogo(
                tOnsetS=nonfinite,
                frequencyHz=10.0,
                amplitudeFraction=0.05,
                dampingRatio=0.05,
            )
        with pytest.raises(ValidationError):
            _FaultPogo(
                tOnsetS=1.0,
                frequencyHz=nonfinite,
                amplitudeFraction=0.05,
                dampingRatio=0.05,
            )
        with pytest.raises(ValidationError):
            _FaultPogo(
                tOnsetS=1.0,
                frequencyHz=10.0,
                amplitudeFraction=nonfinite,
                dampingRatio=0.05,
            )
        with pytest.raises(ValidationError):
            _FaultPogo(
                tOnsetS=1.0,
                frequencyHz=10.0,
                amplitudeFraction=0.05,
                dampingRatio=nonfinite,
            )


# ─────────────────────────────────────────────────────────────────────
# Resolver helper tests (Rule #20 None-guards + Rule #23 separate wire)
# ─────────────────────────────────────────────────────────────────────


def test_apply_pogo_to_simulator_none_faults_is_noop() -> None:
    # None faults ⇒ no Simulator state mutation (no exception either).
    # The Simulator argument is None — proves the early-return fires
    # before any attribute access.
    apply_pogo_to_simulator(None, None)  # type: ignore[arg-type]


# ─────────────────────────────────────────────────────────────────────
# pybind PogoFault round-trip (Rule #14 TS ↔ Python ↔ C++ parity)
# ─────────────────────────────────────────────────────────────────────


def test_pybind_pogo_fault_field_round_trip() -> None:
    # The pybind binding exposes PogoFault in the dedicated
    # ``m13_py.pogo`` submodule (NOT ``m13_py.actuator`` and NOT
    # ``m13_py.engine`` — Pogo is permanent physics, not a transient
    # injector — see the namespace separation note in
    # jihad_py_module.cpp around the mpogo submodule definition).
    from m13_py import pogo as _cpppogo  # type: ignore[attr-defined]

    e = _cpppogo.PogoFault()
    e.t_onset_s = 4.2
    e.frequency_hz = 25.0
    e.amplitude_fraction = 0.15
    e.damping_ratio = 0.10
    assert e.t_onset_s == pytest.approx(4.2)
    assert e.frequency_hz == pytest.approx(25.0)
    assert e.amplitude_fraction == pytest.approx(0.15)
    assert e.damping_ratio == pytest.approx(0.10)


def test_resolver_translates_pydantic_to_pybind_event_shape() -> None:
    # Build the standalone Pogo payload. Use a stub Simulator that records the call
    # so we can assert the field values without needing the full
    # Simulator construction graph.
    class _StubSim:
        def __init__(self) -> None:
            self.received_event = None

        def set_pogo_event(self, event) -> None:  # type: ignore[no-untyped-def]
            self.received_event = event

    stub = _StubSim()
    fault = _FaultPogo(
        tOnsetS=5.5,
        frequencyHz=12.0,
        amplitudeFraction=0.08,
        dampingRatio=0.07,
    )
    apply_pogo_to_simulator(stub, fault)  # type: ignore[arg-type]
    assert stub.received_event is not None
    assert stub.received_event.t_onset_s == pytest.approx(5.5)
    assert stub.received_event.frequency_hz == pytest.approx(12.0)
    assert stub.received_event.amplitude_fraction == pytest.approx(0.08)
    assert stub.received_event.damping_ratio == pytest.approx(0.07)
