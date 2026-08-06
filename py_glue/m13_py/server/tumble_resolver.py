"""J-FAULT.4.3 (Phase 4, taxonomy D.3, 2026-06-07) — translate operator-
authored tumble events (Pydantic ``_FaultTumble``) into the C++
``m13_py.tumble.TumbleEvent`` consumed by
``Simulator.set_tumble_event``.

SEPARATE WIRE from ``actuator_resolver.build_actuator_fault_config`` +
``engine_resolver.build_engine_fault_config`` because tumble dynamics
are PERMANENT post-separation physics (CATEGORY: flight_essential in
``core_cpp/src/dynamics/tumble_dynamics.cpp``), NOT a transient
injector on ``ActuatorFaultConfig`` / ``EngineFaultConfig``. The
destination type is ``m13_py.tumble.TumbleEvent`` (NOT
``m13_py.actuator.*`` / ``m13_py.engine.*`` / ``m13_py.fin_loss.*`` /
``m13_py.pogo.*`` / ``m13_py.recontact.*`` / ``m13_py.plume.*``).

This is the sibling of ``apply_fin_loss_to_simulator`` +
``apply_pogo_to_simulator`` + ``apply_recontact_to_simulator`` +
``apply_plume_to_simulator``. All five helpers share the "permanent
physics, lazily-attached model on the Simulator" pattern (Rule #23
reusability — same shape, different model):

  fin_loss   : `_FaultFinLoss`            → `m13_py.fin_loss.FinLossEvent`
                                            → `Simulator.set_fin_loss_event`
  pogo       : `_FaultPogo`               → `m13_py.pogo.PogoFault`
                                            → `Simulator.set_pogo_event`
  recontact  : `_FaultRecontactTracking`  → `m13_py.recontact.RecontactTrackingEvent`
                                            → `Simulator.set_recontact_tracking_event`
  plume      : `_FaultPlumeImpingement`   → `m13_py.plume.PlumeImpingementEvent`
                                            → `Simulator.set_plume_impingement_event`
  tumble     : `_FaultTumble`             → `m13_py.tumble.TumbleEvent`
                                            → `Simulator.set_tumble_event`

The Simulator's `set_tumble_event` does NOT auto-capture any live
state (UNLIKE recontact which auto-captures the upper-stage world
pos+vel). The operator-authored initial angular rate IS the seed
directly — typically the residual body-frame ω from the last
gimbal / RCS torque before stage cutoff (Rule #41 quantity handoff
from separation event to tumble onset).

Rule compliance
---------------

* Rule #6  — Tumble dynamics live in flight_essential dynamics (the
  FDIR + FCS must read the tumble state); the resolver bridge belongs
  in design_only Python (this module).

* Rule #11 — the wider sweep full 6-DOF parity test against Wiesel
  Ch.6 + Tewari §7.3 is tracked as a MOCK_DEBT under
  ``J-FAULT.4.3.WIDER-SWEEP``.

* Rule #12 (adversarial) — this is the operator-authored adversarial
  wire for post-separation tumble dynamics. Tests gyro-saturation
  detection and operator-facing fault reporting under uncontrolled
  angular dynamics.

* Rule #13 (fail-loud) — invalid configs are rejected at the Pydantic
  boundary (``_FaultTumble._all_fields_are_finite`` + field-level
  ``ge=/le=/gt=`` guards). This resolver trusts the validated input
  + defensively forwards the POD without re-validating.

* Rule #14 (cross-language parity) — the Pydantic ``_FaultTumble``
  fields map to the C++ ``TumbleEvent`` struct with two
  transformations: the 3 angular-rate scalars + the 3 inertia
  scalars pack into Vec3 fields via ``m13_py.math.Vector3`` or
  direct list assignment (same pattern as recontact).

* Rule #20 (determinism) — no RNG anywhere; ``None`` config ⇒ the
  caller skips ``set_tumble_event`` entirely, so the no-fault hot
  path is byte-identical to the pre-J-FAULT.4.3 step pipeline (the
  Simulator never instantiates TumbleModel).

* Rule #34 (approximation fidelity) — ``decision_class: advisory_only``
  per the ``APPROXIMATION_REGISTRY.yaml::tumble_dynamics_rigid_body_
  decay`` contract until the wider-sweep parity test lands.

* Rule #41 (quantity handoff) — separation event
  (``mass_model_->execute_separation``) → TumbleEvent initial angular
  rate. The operator authors the residual ω based on the last gimbal
  torque before stage cutoff (typical: 0.1-10 rad/s for tactical
  classes). Registered as ``tumble-separation-to-angular-rate`` in
  ``docs/system/QUANTITY_HANDOFF.yaml`` (J-FAULT.4.3.RULE41).
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultTumble


def apply_tumble_to_simulator(
    sim: object,
    tumble_fault: Optional[_FaultTumble],
) -> None:
    """Apply the operator-authored ``_FaultTumble`` to a live
    ``Simulator`` via ``Simulator.set_tumble_event``.

    The caller (``app._build_full_simulator_from_request``) calls this
    AFTER ``apply_fin_loss_to_simulator`` + ``apply_pogo_to_simulator``
    + ``apply_recontact_to_simulator`` + ``apply_plume_to_simulator``
    (sibling permanent-physics helpers) so the operator's intent
    reaches the Simulator on each wire independently. When
    ``tumble_fault`` is ``None`` this is a no-op (Rule #20 byte-
    exact — no Simulator state change, no TumbleModel instantiation).

    Mirror of ``apply_recontact_to_simulator`` +
    ``apply_plume_to_simulator``:

      * Same standalone-helper shape (NOT routed through a fault-
        manager config the way the transient B.1-B.4 + C.1-C.5 + C.7
        injectors are).
      * Same lazy-import pattern (``m13_py.tumble`` instead of
        ``m13_py.recontact`` / ``m13_py.plume``).
      * Same field-by-field translation (Pydantic → C++ POD) — no
        defensive re-validation; the boundary check already ran.

    The Vec3 packing pattern (angular rate + inertia tensor) matches
    recontact (Δv packing): each 3-scalar group becomes a Python list
    that the pybind binding converts to Eigen::Vector3 via the
    ``def_property`` accessor.
    """
    if tumble_fault is None:
        return

    # Lazy import — same pattern as apply_fin_loss_to_simulator +
    # apply_pogo_to_simulator + apply_recontact_to_simulator +
    # apply_plume_to_simulator. The m13_py.tumble namespace is
    # exported by py_glue/m13_py/__init__.py (J-FAULT.4.3) which
    # maps to the C++ pybind submodule defined in
    # py_glue/bindings/jihad_py_module.cpp ("tumble" submodule).
    from m13_py import tumble as _cpptb  # type: ignore[import-not-found]

    event = _cpptb.TumbleEvent()
    event.t_start_s = float(tumble_fault.t_start_s)
    # Pack the 3 angular-rate scalars into the C++ Vec3 field. Same
    # pattern as recontact (Δv) — Python list converts to Eigen
    # Vector3 via the pybind def_property accessor.
    event.initial_angular_rate_rad_s = [
        float(tumble_fault.initial_angular_rate_body_x_rad_s),
        float(tumble_fault.initial_angular_rate_body_y_rad_s),
        float(tumble_fault.initial_angular_rate_body_z_rad_s),
    ]
    event.aero_damping_coeff_per_s = float(
        tumble_fault.aero_damping_coeff_per_s
    )
    event.mass_kg = float(tumble_fault.mass_kg)
    # Pack the 3 inertia scalars into the C++ Vec3 field. Diagonal
    # inertia tensor only (cross-products OUT OF SCOPE per Rule #34
    # contract — `APPROXIMATION_REGISTRY.yaml::tumble_dynamics_rigid_
    # body_decay`).
    event.inertia_diag_kgm2 = [
        float(tumble_fault.inertia_diag_xx_kgm2),
        float(tumble_fault.inertia_diag_yy_kgm2),
        float(tumble_fault.inertia_diag_zz_kgm2),
    ]
    sim.set_tumble_event(event)
