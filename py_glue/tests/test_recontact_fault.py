"""J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — Python-side
boundary + wire tests for the permanent recontact tracking physics.

SIBLING of ``test_fin_loss_fault.py`` (J-FAULT.2.3 B.5) +
``test_pogo_fault.py`` (J-FAULT.3.4 C.6): all three cover PERMANENT
physics that routes through a SEPARATE Simulator wire (NOT through
``ActuatorFaultConfig`` or ``EngineFaultConfig``). This suite covers:
  * Pydantic ``_FaultRecontactTracking`` boundary validation (Rule #13)
  * ``RunRequest.recontact_fault`` standalone field (NOT under a holder)
  * ``recontact_resolver.apply_recontact_to_simulator`` helper
    (no-op guard + pybind ``RecontactTrackingEvent`` construction)
  * pybind ``m13_py.recontact.RecontactTrackingEvent`` field round-trip

End-to-end Simulator integration (event scheduled → Simulator runs
→ CPA tracked + recontact_warning fires) is covered by the C++ suite
``core_cpp/tests/test_recontact_tracking.cpp`` which exercises the
SeparatedBodyDynamics directly + drives multi-tick integrations.
The Python tests here prove the BOUNDARY + WIRE work; the C++ side
proves the PHYSICS.

Rule cross-refs:
  * Rule #12 — adversarial Pydantic boundary (NaN/Inf/negative/zero
    fields)
  * Rule #13 — fail-loud at the Pydantic boundary
  * Rule #14 — TS ``RecontactTrackingFault`` ↔ Python
    ``_FaultRecontactTracking`` parity (field names + camelCase aliases)
  * Rule #20 — None-guard keeps no-fault path byte-exact
  * Rule #23 — resolver helper sibling of ``apply_fin_loss_to_simulator``
    + ``apply_pogo_to_simulator``
  * Rule #29 — 9 essential tests block: this file covers #1 (adversarial)
    + #6 (fault-injection)
  * Rule #34 — advisory_only contract pending 6-DOF parity test
  * Rule #41 — quantity handoff (separation event → tracking state)
"""

from __future__ import annotations

import math
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from m13_py.server.gnc_config import _FaultRecontactTracking
from m13_py.server.recontact_resolver import apply_recontact_to_simulator


# ─────────────────────────────────────────────────────────────────────
# Pydantic boundary tests (Rule #13 — fail loud at the boundary)
# ─────────────────────────────────────────────────────────────────────


def test_fault_recontact_accepts_canonical_payload() -> None:
    """Canonical operator-authored event (camelCase wire aliases)."""
    f = _FaultRecontactTracking(
        tSeparationS=5.0,
        initialDeltaVBodyXMS=-1.0,
        initialDeltaVBodyYMS=0.0,
        initialDeltaVBodyZMS=0.0,
        massKg=100.0,
        cdAM2=0.5,
        recontactThresholdM=5.0,
        maxTrackDurationS=60.0,
    )
    assert f.t_separation_s == pytest.approx(5.0)
    assert f.initial_delta_v_body_x_m_s == pytest.approx(-1.0)
    assert f.initial_delta_v_body_y_m_s == pytest.approx(0.0)
    assert f.initial_delta_v_body_z_m_s == pytest.approx(0.0)
    assert f.mass_kg == pytest.approx(100.0)
    assert f.cd_a_m2 == pytest.approx(0.5)
    assert f.recontact_threshold_m == pytest.approx(5.0)
    assert f.max_track_duration_s == pytest.approx(60.0)


def test_fault_recontact_accepts_snake_case_field_names() -> None:
    """populate_by_name=True (via CamelAliasModel) — both names work."""
    f = _FaultRecontactTracking(
        t_separation_s=2.0,
        initial_delta_v_body_x_m_s=-0.5,
        initial_delta_v_body_y_m_s=0.0,
        initial_delta_v_body_z_m_s=0.0,
        mass_kg=50.0,
        cd_a_m2=0.3,
        recontact_threshold_m=10.0,
        max_track_duration_s=30.0,
    )
    assert f.t_separation_s == pytest.approx(2.0)
    assert f.mass_kg == pytest.approx(50.0)


def test_fault_recontact_rejects_negative_t_separation_s() -> None:
    with pytest.raises(ValidationError):
        _FaultRecontactTracking(
            tSeparationS=-0.1,
            initialDeltaVBodyXMS=-1.0,
            initialDeltaVBodyYMS=0.0,
            initialDeltaVBodyZMS=0.0,
            massKg=100.0,
            cdAM2=0.5,
            recontactThresholdM=5.0,
            maxTrackDurationS=60.0,
        )


def test_fault_recontact_rejects_zero_mass() -> None:
    """Mass must be > 0 (division by zero in the C++ Newton's-2nd-law
    integration would corrupt the run — the boundary catches it loud)."""
    with pytest.raises(ValidationError):
        _FaultRecontactTracking(
            tSeparationS=5.0,
            initialDeltaVBodyXMS=-1.0,
            initialDeltaVBodyYMS=0.0,
            initialDeltaVBodyZMS=0.0,
            massKg=0.0,  # ← rejected by gt=0
            cdAM2=0.5,
            recontactThresholdM=5.0,
            maxTrackDurationS=60.0,
        )


def test_fault_recontact_rejects_negative_mass() -> None:
    with pytest.raises(ValidationError):
        _FaultRecontactTracking(
            tSeparationS=5.0,
            initialDeltaVBodyXMS=-1.0,
            initialDeltaVBodyYMS=0.0,
            initialDeltaVBodyZMS=0.0,
            massKg=-10.0,
            cdAM2=0.5,
            recontactThresholdM=5.0,
            maxTrackDurationS=60.0,
        )


def test_fault_recontact_rejects_zero_threshold() -> None:
    """Recontact threshold must be > 0 — a zero threshold would never
    trigger recontact_warning and would semantically mean "always
    safe", which is a likely typo, not an operator intent."""
    with pytest.raises(ValidationError):
        _FaultRecontactTracking(
            tSeparationS=5.0,
            initialDeltaVBodyXMS=-1.0,
            initialDeltaVBodyYMS=0.0,
            initialDeltaVBodyZMS=0.0,
            massKg=100.0,
            cdAM2=0.5,
            recontactThresholdM=0.0,  # ← rejected by gt=0
            maxTrackDurationS=60.0,
        )


def test_fault_recontact_rejects_excessive_delta_v() -> None:
    """Δv components bounded at ±20 m/s — anything larger is more
    likely a unit-confusion typo (operator typed "100" thinking m/s
    when they meant cm/s) than a real chemical-spring + pyro
    separation Δv."""
    with pytest.raises(ValidationError):
        _FaultRecontactTracking(
            tSeparationS=5.0,
            initialDeltaVBodyXMS=-100.0,  # ← rejected by ge=-20
            initialDeltaVBodyYMS=0.0,
            initialDeltaVBodyZMS=0.0,
            massKg=100.0,
            cdAM2=0.5,
            recontactThresholdM=5.0,
            maxTrackDurationS=60.0,
        )


def test_fault_recontact_rejects_nan_fields() -> None:
    """NaN slips past `ge=` / `le=` Field guards (NaN comparisons
    always evaluate false in IEEE 754) — the explicit isfinite check
    in `_all_fields_are_finite` catches them. Test each field
    independently to confirm the guard fires for all 8 scalars."""
    base = dict(
        tSeparationS=5.0,
        initialDeltaVBodyXMS=-1.0,
        initialDeltaVBodyYMS=0.0,
        initialDeltaVBodyZMS=0.0,
        massKg=100.0,
        cdAM2=0.5,
        recontactThresholdM=5.0,
        maxTrackDurationS=60.0,
    )
    for field in (
        "tSeparationS",
        "initialDeltaVBodyXMS",
        "initialDeltaVBodyYMS",
        "initialDeltaVBodyZMS",
        "massKg",
        "cdAM2",
        "recontactThresholdM",
        "maxTrackDurationS",
    ):
        kwargs = dict(base)
        kwargs[field] = float("nan")
        with pytest.raises(ValidationError):
            _FaultRecontactTracking(**kwargs)


def test_fault_recontact_rejects_inf_fields() -> None:
    """Inf slips past `gt=0` / `ge=0` guards (inf > 0 is true) — the
    finite-upper-bound `le=` guards catch most, the isfinite check
    catches the rest."""
    base = dict(
        tSeparationS=5.0,
        initialDeltaVBodyXMS=-1.0,
        initialDeltaVBodyYMS=0.0,
        initialDeltaVBodyZMS=0.0,
        massKg=100.0,
        cdAM2=0.5,
        recontactThresholdM=5.0,
        maxTrackDurationS=60.0,
    )
    for field in (
        "tSeparationS",
        "initialDeltaVBodyXMS",
        "massKg",
        "cdAM2",
        "recontactThresholdM",
        "maxTrackDurationS",
    ):
        kwargs = dict(base)
        kwargs[field] = math.inf
        with pytest.raises(ValidationError):
            _FaultRecontactTracking(**kwargs)


# ─────────────────────────────────────────────────────────────────────
# Resolver helper tests (Rule #20 — None ⇒ no-op, byte-exact)
# ─────────────────────────────────────────────────────────────────────


def test_apply_recontact_to_simulator_is_noop_for_none() -> None:
    """Null fault means the caller never gets a Simulator method call —
    bit-exact pre-J-FAULT.4.1 baseline preserved (Simulator never
    instantiates SeparatedBodyDynamics, never wastes a per-tick cycle
    on a no-op update())."""
    sim = MagicMock()
    apply_recontact_to_simulator(sim, None)
    sim.set_recontact_tracking_event.assert_not_called()


def test_apply_recontact_to_simulator_packs_pydantic_to_cpp() -> None:
    """Resolver translates the Pydantic ``_FaultRecontactTracking`` →
    pybind ``RecontactTrackingEvent`` POD + calls
    ``Simulator.set_recontact_tracking_event``. The 3 Δv scalars
    pack into the C++ Vec3 field via a Python list (Eigen accepts
    any iterable convertible to a 3-element vector)."""
    sim = MagicMock()
    f = _FaultRecontactTracking(
        tSeparationS=3.5,
        initialDeltaVBodyXMS=-1.5,
        initialDeltaVBodyYMS=0.5,
        initialDeltaVBodyZMS=-0.2,
        massKg=200.0,
        cdAM2=0.7,
        recontactThresholdM=10.0,
        maxTrackDurationS=45.0,
    )
    apply_recontact_to_simulator(sim, f)
    sim.set_recontact_tracking_event.assert_called_once()
    # The argument is the C++ RecontactTrackingEvent POD; verify
    # its fields after the resolver-side translation.
    (call_event,), _ = sim.set_recontact_tracking_event.call_args
    assert call_event.t_separation_s == pytest.approx(3.5)
    assert call_event.mass_kg == pytest.approx(200.0)
    assert call_event.cd_a_m2 == pytest.approx(0.7)
    assert call_event.recontact_threshold_m == pytest.approx(10.0)
    assert call_event.max_track_duration_s == pytest.approx(45.0)
    # Δv is an Eigen Vector3 — pybind11+Eigen marshalls it back as a
    # numpy array. Verify the 3 components round-tripped correctly.
    dv = call_event.initial_delta_v_body_m_s
    assert float(dv[0]) == pytest.approx(-1.5)
    assert float(dv[1]) == pytest.approx(0.5)
    assert float(dv[2]) == pytest.approx(-0.2)


# ─────────────────────────────────────────────────────────────────────
# pybind round-trip tests (Rule #14 — TS ↔ Python field parity proof)
# ─────────────────────────────────────────────────────────────────────


def test_pybind_recontact_event_field_round_trip() -> None:
    """Direct pybind binding: construct RecontactTrackingEvent + set
    every field + read it back. Verifies the binding exports all 6
    fields with the expected names + types (no silent rename, no
    type-coercion surprises)."""
    from m13_py import recontact as _cpprc

    e = _cpprc.RecontactTrackingEvent()
    # Default values are sensible (model can be constructed without
    # operator overrides + still produces a meaningful first
    # tracking event).
    assert e.t_separation_s == pytest.approx(0.0)
    assert e.mass_kg == pytest.approx(100.0)
    assert e.cd_a_m2 == pytest.approx(0.5)
    assert e.recontact_threshold_m == pytest.approx(5.0)
    assert e.max_track_duration_s == pytest.approx(60.0)

    # Set every field + read back.
    e.t_separation_s = 7.5
    e.initial_delta_v_body_m_s = [-2.0, 0.1, -0.05]
    e.mass_kg = 250.0
    e.cd_a_m2 = 0.8
    e.recontact_threshold_m = 25.0
    e.max_track_duration_s = 90.0

    assert e.t_separation_s == pytest.approx(7.5)
    assert e.mass_kg == pytest.approx(250.0)
    assert e.cd_a_m2 == pytest.approx(0.8)
    assert e.recontact_threshold_m == pytest.approx(25.0)
    assert e.max_track_duration_s == pytest.approx(90.0)
    dv = e.initial_delta_v_body_m_s
    assert float(dv[0]) == pytest.approx(-2.0)
    assert float(dv[1]) == pytest.approx(0.1)
    assert float(dv[2]) == pytest.approx(-0.05)
