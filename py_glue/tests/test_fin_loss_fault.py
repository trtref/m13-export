"""J-FAULT.2.3 (Phase 2, taxonomy B.5, 2026-06-06) — Python-side
boundary + wire tests for the permanent fin-loss physics.

UNLIKE ``test_actuator_fault_injection.py`` (which covers B.1-B.4
+ B.6-B.7 transient injectors), this suite covers the PERMANENT
fin-loss event:
  * Pydantic ``_FaultFinLoss`` boundary validation (Rule #13)
  * ``ActuatorFaultInjection.fin_loss`` holder field
  * ``apply_fin_loss_to_simulator`` resolver helper (no-op guards
    + pybind ``FinLossEvent`` construction)
  * pybind ``m13_py.fin_loss.FinLossEvent`` field round-trip

End-to-end Simulator integration (event scheduled → Simulator
runs → lost_mask flips at t_loss → aero multipliers reduce) is
covered by the C++ suite ``core_cpp/tests/test_fin_loss.cpp``
which exercises the FinLossModel directly. The Python tests here
prove the BOUNDARY + WIRE work; the C++ side proves the PHYSICS.

Rule cross-refs:
  * Rule #12 — adversarial Pydantic boundary (NaN/Inf/negative)
  * Rule #13 — fail-loud at the Pydantic boundary
  * Rule #14 — TS ``finLoss`` ↔ Python ``fin_loss`` parity
  * Rule #20 — None-guards keep no-fault path byte-exact
  * Rule #23 — resolver helper sibling of ``build_actuator_fault_config``
  * Rule #29 — 9 essential tests block: this file covers #1 + #6
"""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from m13_py.server.actuator_resolver import apply_fin_loss_to_simulator
from m13_py.server.gnc_config import ActuatorFaultInjection, _FaultFinLoss


# ─────────────────────────────────────────────────────────────────────
# Pydantic boundary tests (Rule #13 — fail loud at the boundary)
# ─────────────────────────────────────────────────────────────────────


def test_fault_fin_loss_accepts_canonical_payload() -> None:
    f = _FaultFinLoss(tLossS=3.0, finIdx=2)
    assert f.t_loss_s == pytest.approx(3.0)
    assert f.fin_idx == 2


def test_fault_fin_loss_accepts_snake_case_field_names() -> None:
    # populate_by_name=True (via CamelAliasModel) — both names work.
    f = _FaultFinLoss(t_loss_s=2.5, fin_idx=0)
    assert f.t_loss_s == pytest.approx(2.5)
    assert f.fin_idx == 0


def test_fault_fin_loss_rejects_negative_t_loss_s() -> None:
    with pytest.raises(ValidationError):
        _FaultFinLoss(tLossS=-0.1, finIdx=0)


def test_fault_fin_loss_rejects_fin_idx_below_zero() -> None:
    with pytest.raises(ValidationError):
        _FaultFinLoss(tLossS=1.0, finIdx=-1)


def test_fault_fin_loss_rejects_fin_idx_above_max() -> None:
    # Today's catalog uses 4-fin archetypes universally; index 4+ is
    # rejected at the Pydantic boundary so the operator's bad input
    # never reaches the FinLossModel::schedule guard.
    with pytest.raises(ValidationError):
        _FaultFinLoss(tLossS=1.0, finIdx=4)


def test_fault_fin_loss_rejects_nan_t_loss_s() -> None:
    # ge=0 + the post-validator both filter NaN — Rule #13 mirror.
    with pytest.raises(ValidationError):
        _FaultFinLoss(tLossS=float("nan"), finIdx=0)


def test_fault_fin_loss_rejects_inf_t_loss_s() -> None:
    with pytest.raises(ValidationError):
        _FaultFinLoss(tLossS=float("inf"), finIdx=0)


def test_actuator_fault_injection_carries_fin_loss_holder() -> None:
    holder = ActuatorFaultInjection(
        finLoss={"tLossS": 3.0, "finIdx": 1},
    )
    assert holder.fin_loss is not None
    assert holder.fin_loss.t_loss_s == pytest.approx(3.0)
    assert holder.fin_loss.fin_idx == 1


def test_actuator_fault_injection_fin_loss_default_is_none() -> None:
    # Holder with no fin_loss carries it as None — Rule #20 byte-exact
    # no-fault path (the resolver helper is a no-op).
    holder = ActuatorFaultInjection()
    assert holder.fin_loss is None


# ─────────────────────────────────────────────────────────────────────
# Resolver helper tests (Rule #20 None-guards + Rule #23 separate wire)
# ─────────────────────────────────────────────────────────────────────


def test_apply_fin_loss_to_simulator_none_faults_is_noop() -> None:
    # None faults ⇒ no Simulator state mutation (no exception either).
    # The Simulator argument is None — proves the early-return fires
    # before any attribute access.
    apply_fin_loss_to_simulator(None, None)  # type: ignore[arg-type]


def test_apply_fin_loss_to_simulator_holder_without_fin_loss_is_noop() -> None:
    # Holder exists but fin_loss is None ⇒ same byte-exact baseline.
    holder = ActuatorFaultInjection()
    apply_fin_loss_to_simulator(None, holder)  # type: ignore[arg-type]


# ─────────────────────────────────────────────────────────────────────
# pybind FinLossEvent round-trip (Rule #14 TS ↔ Python ↔ C++ parity)
# ─────────────────────────────────────────────────────────────────────


def test_pybind_fin_loss_event_field_round_trip() -> None:
    # The pybind binding exposes FinLossEvent in the dedicated
    # ``m13_py.fin_loss`` submodule (NOT ``m13_py.actuator`` — see
    # the namespace separation note in jihad_py_module.cpp line 1579).
    from m13_py import fin_loss as _cppfl  # type: ignore[attr-defined]

    e = _cppfl.FinLossEvent()
    e.t_loss_s = 4.2
    e.fin_idx = 3
    assert e.t_loss_s == pytest.approx(4.2)
    assert e.fin_idx == 3


def test_resolver_translates_pydantic_to_pybind_event_shape() -> None:
    # Build a holder with all three faults — only fin_loss should
    # reach the FinLossEvent path (the others go through
    # build_actuator_fault_config). Use a stub Simulator that records
    # the call so we can assert the field values without needing the
    # full Simulator construction graph.
    class _StubSim:
        def __init__(self) -> None:
            self.received_event = None

        def set_fin_loss_event(self, event) -> None:  # type: ignore[no-untyped-def]
            self.received_event = event

    stub = _StubSim()
    holder = ActuatorFaultInjection(
        finLoss={"tLossS": 5.5, "finIdx": 2},
    )
    apply_fin_loss_to_simulator(stub, holder)  # type: ignore[arg-type]
    assert stub.received_event is not None
    assert stub.received_event.t_loss_s == pytest.approx(5.5)
    assert stub.received_event.fin_idx == 2
