"""J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — translate operator-
authored recontact-tracking events (Pydantic ``_FaultRecontactTracking``)
into the C++ ``m13_py.recontact.RecontactTrackingEvent`` consumed by
``Simulator.set_recontact_tracking_event``.

SEPARATE WIRE from ``actuator_resolver.build_actuator_fault_config`` +
``pogo_resolver.apply_pogo_to_simulator`` because recontact tracking is
PERMANENT post-separation physics (CATEGORY: flight_essential in
``core_cpp/src/dynamics/separated_body_dynamics.cpp``), NOT a transient
injector on ``ActuatorFaultConfig`` / ``EngineFaultConfig``. The
destination type is ``m13_py.recontact.RecontactTrackingEvent`` (NOT
``m13_py.actuator.*`` / ``m13_py.engine.*`` / ``m13_py.fin_loss.*`` /
``m13_py.pogo.*``).

This is the sibling of ``actuator_resolver.apply_fin_loss_to_simulator``
+ ``pogo_resolver.apply_pogo_to_simulator``. All three helpers share
the "permanent physics, lazily-attached model on the Simulator" pattern
(Rule #23 reusability — same shape, different model):

  fin_loss   : `_FaultFinLoss`          → `m13_py.fin_loss.FinLossEvent`
                                          → `Simulator.set_fin_loss_event`
  pogo       : `_FaultPogo`             → `m13_py.pogo.PogoFault`
                                          → `Simulator.set_pogo_event`
  recontact  : `_FaultRecontactTracking`→ `m13_py.recontact.RecontactTrackingEvent`
                                          → `Simulator.set_recontact_tracking_event`

The Simulator's `set_recontact_tracking_event` AUTO-CAPTURES the
current upper-stage world position + velocity (Rule #41 quantity
handoff — separation event seeds the SeparatedBodyDynamics initial
state). This is the key behavioural difference vs fin_loss + pogo:
recontact-tracking depends on the upper-stage's CURRENT state at
the schedule time, so the operator typically arms it just before
(or at) the actual separation event — not at simulator construction.

Rule compliance
---------------

* Rule #6  — Recontact tracking lives in flight_essential dynamics
  (the per-tick step body queries the model + the FCS must be aware
  of the recontact risk); the resolver bridge belongs in design_only
  Python (this module).

* Rule #11 — the wider sweep CFD-coupled 6-DOF separated-stage
  propagation parity test is tracked as a MOCK_DEBT under
  ``J-FAULT.4.1.WIDER-SWEEP``.

* Rule #12 (adversarial) — this is the operator-authored adversarial
  wire for post-separation recontact risk. Tests the FDIR's CPA
  estimation + the autopilot's evasive-Δv response under the
  Falcon-9-grasshopper-class recontact scenario.

* Rule #13 (fail-loud) — invalid configs are rejected at the Pydantic
  boundary (``_FaultRecontactTracking._all_fields_are_finite`` +
  field-level ``ge=/le=/gt=`` guards). This resolver trusts the
  validated input + defensively forwards the POD without re-validating.

* Rule #14 (cross-language parity) — the Pydantic
  ``_FaultRecontactTracking`` fields map to the C++
  ``RecontactTrackingEvent`` struct with one transformation: the 3
  scalar Δv components (``initial_delta_v_body_{x,y,z}_m_s``) pack
  into the C++ struct's ``initial_delta_v_body_m_s`` Vec3 field via
  ``m13_py.math.Vector3`` or direct list assignment. See the
  binding's ``initial_delta_v_body_m_s`` accessor in
  ``py_glue/bindings/jihad_py_module.cpp``.

* Rule #20 (determinism) — no RNG anywhere; ``None`` config ⇒ the
  caller skips ``set_recontact_tracking_event`` entirely, so the
  no-fault hot path is byte-identical to the pre-J-FAULT.4.1 step
  pipeline (the Simulator never instantiates SeparatedBodyDynamics).

* Rule #34 (approximation fidelity) — ``decision_class: advisory_only``
  per the ``APPROXIMATION_REGISTRY.yaml::recontact_tracking_ballistic_
  propagation`` contract until the wider-sweep parity test lands.

* Rule #41 (quantity handoff) — separation event
  (``mass_model_->execute_separation``) → SeparatedBodyDynamics
  initial state. The Simulator's ``set_recontact_tracking_event``
  auto-captures the upper stage's world pos+vel at the schedule
  time + the Δv is added to seed the separated body's velocity.
  Registered as ``recontact-separation-to-tracking-state`` in
  ``docs/system/QUANTITY_HANDOFF.yaml``.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultRecontactTracking


def apply_recontact_to_simulator(
    sim: object,
    recontact_fault: Optional[_FaultRecontactTracking],
) -> None:
    """Apply the operator-authored ``_FaultRecontactTracking`` to a live
    ``Simulator`` via ``Simulator.set_recontact_tracking_event``.

    The caller (``app._build_full_simulator_from_request``) calls this
    AFTER ``apply_fin_loss_to_simulator`` + ``apply_pogo_to_simulator``
    (sibling permanent-physics helpers) so the operator's intent
    reaches the Simulator on each wire independently. When
    ``recontact_fault`` is ``None`` this is a no-op (Rule #20 byte-
    exact — no Simulator state change, no SeparatedBodyDynamics
    instantiation).

    Mirror of ``actuator_resolver.apply_fin_loss_to_simulator`` +
    ``pogo_resolver.apply_pogo_to_simulator``:

      * Same standalone-helper shape (NOT routed through a fault-
        manager config the way the transient B.1-B.4 + C.1-C.5 + C.7
        injectors are).
      * Same lazy-import pattern (``m13_py.recontact`` instead of
        ``m13_py.fin_loss`` / ``m13_py.pogo``) — keeps unit tests
        that mock the binding loadable.
      * Same field-by-field translation (Pydantic → C++ POD) — no
        defensive re-validation; the boundary check already ran.

    The Δv translation differs from fin_loss / pogo because the C++
    struct uses a Vec3 (3-component vector) while the Pydantic wire
    is 3 separate scalars (Pydantic does not have a native Vector3
    type). The resolver packs the three scalars into the C++ struct's
    ``initial_delta_v_body_m_s`` member via ``m13_py.math.Vector3``
    (the canonical NED-vector type exposed by the pybind ``math``
    submodule).
    """
    if recontact_fault is None:
        return

    # Lazy import — same pattern as apply_fin_loss_to_simulator +
    # apply_pogo_to_simulator. The m13_py.recontact namespace is
    # exported by py_glue/m13_py/__init__.py (J-FAULT.4.1) which
    # maps to the C++ pybind submodule defined in
    # py_glue/bindings/jihad_py_module.cpp ("recontact" submodule).
    from m13_py import recontact as _cpprc  # type: ignore[import-not-found]

    event = _cpprc.RecontactTrackingEvent()
    event.t_separation_s = float(recontact_fault.t_separation_s)
    # Pack the 3 Pydantic scalars into the C++ Vec3 field. The
    # pybind binding exposes ``initial_delta_v_body_m_s`` as a
    # `def_property` accepting an Eigen::Ref<const Vector3> — any
    # iterable convertible to a 3-element Eigen vector works
    # (Python list, tuple, numpy array). The list literal is the
    # cheapest + most explicit form.
    event.initial_delta_v_body_m_s = [
        float(recontact_fault.initial_delta_v_body_x_m_s),
        float(recontact_fault.initial_delta_v_body_y_m_s),
        float(recontact_fault.initial_delta_v_body_z_m_s),
    ]
    event.mass_kg = float(recontact_fault.mass_kg)
    event.cd_a_m2 = float(recontact_fault.cd_a_m2)
    event.recontact_threshold_m = float(recontact_fault.recontact_threshold_m)
    event.max_track_duration_s = float(recontact_fault.max_track_duration_s)
    sim.set_recontact_tracking_event(event)
