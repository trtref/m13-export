"""J-FAULT.4.2 (Phase 4, taxonomy D.2) — translate operator-authored
plume impingement events (Pydantic ``_FaultPlumeImpingement``) into
the C++ ``m13_py.plume.PlumeImpingementEvent`` consumed by
``Simulator.set_plume_impingement_event``.

SEPARATE WIRE from ``actuator_resolver.build_actuator_fault_config``
+ ``actuator_resolver.apply_fin_loss_to_simulator`` +
``pogo_resolver.apply_pogo_to_simulator`` +
``recontact_resolver.apply_recontact_to_simulator``. Plume
impingement is PERMANENT post-separation physics (CATEGORY:
flight_essential in ``core_cpp/src/dynamics/plume_impingement_model.
cpp``), NOT a transient injector on ``ActuatorFaultConfig`` /
``EngineFaultConfig``. The destination type is
``m13_py.plume.PlumeImpingementEvent`` (NOT ``m13_py.actuator.*`` /
``m13_py.engine.*`` / ``m13_py.fin_loss.*`` / ``m13_py.pogo.*`` /
``m13_py.recontact.*``).

This is the 4th in the Phase D family of permanent-physics resolvers
(D.1 recontact tracking, D.2 plume impingement, D.3 tumble dynamics
pending). All share the "permanent physics, lazily-attached model
on the Simulator" pattern (Rule #23 reusability — same shape,
different model).

Integration with D.1 (recontact tracking)
─────────────────────────────────────────

The plume model's per-tick ``update()`` needs a separated-body
position to evaluate the cone geometry. The Simulator wires this:

  * When D.1 ``set_recontact_tracking_event`` has been called AND
    the tracker is active, the Simulator passes
    ``recontact_tracker_->separated_body_position_m()`` to the
    plume model's ``update()`` second argument.
  * When D.1 is NOT armed, the Simulator passes a sentinel non-
    finite vector. The plume model's ``update()`` short-circuits
    on the ``!vec3_is_finite(separated_body_pos)`` guard (Rule
    #12 NaN-safe) — the model captures the operator's intent but
    produces no flux until D.1 is also armed.

Operator UX consequence: the plume fault editor in the GNC Live
Lab fault panel will surface this dependency via an info badge
("Requires D.1 recontact tracking active to compute impingement").
The wizard does NOT auto-arm D.1 because the two have independent
semantics (the operator may want to track recontact without
modelling plume, or vice versa for design exploration), but the
panel makes the dependency visible.

Rule compliance
───────────────

* Rule #6  — plume_impingement lives in flight_essential dynamics
  (the per-tick step path queries the model + the FDIR must be
  aware of the modulation); the resolver bridge belongs in
  design_only Python (this module).

* Rule #11 — the wider sweep CFD parity test (Saturn V S-IC retro-
  rocket plume CFD) is tracked as a MOCK_DEBT under
  ``J-FAULT.4.2.WIDER-SWEEP``.

* Rule #12 (adversarial) — this is the operator-authored
  adversarial wire for plume thermal + pressure loads on the
  separated booster. Tests the controller's separation-event
  FDIR + the booster's structural envelope check.

* Rule #13 (fail-loud) — invalid configs are rejected at the
  Pydantic boundary (``_FaultPlumeImpingement._validate_envelope``:
  ``t_ignition_s`` ≥ 0, ``t_end_s`` ≥ 0, window valid,
  ``plume_half_angle_deg`` ∈ (0, 90), ``thermal_flux_at_1m_W_m2``
  ∈ (0, 1e7], etc). This resolver trusts the validated input +
  defensively forwards the POD without re-validating.

* Rule #14 (cross-language parity) — the Pydantic
  ``_FaultPlumeImpingement`` fields map 1:1 to the C++
  ``PlumeImpingementEvent`` struct exposed by the binding (see
  ``py_glue/bindings/jihad_py_module.cpp`` ``PlumeImpingementEvent``).
  The snake_case ↔ snake_case mapping is exact (no alias rename
  across the language boundary — the camelCase aliases on the
  Pydantic Field are only for the TS↔Python wire, not the
  resolver-side C++ binding).

* Rule #20 (determinism) — no RNG anywhere; ``None`` config ⇒ the
  caller skips ``set_plume_impingement_event`` entirely, so the
  no-fault hot path is byte-identical to the pre-J-FAULT.4.2
  thrust + dynamics pipeline.

* Rule #34 (approximation fidelity) — ``decision_class:
  advisory_only`` per the
  ``APPROXIMATION_REGISTRY.yaml::plume_impingement_inverse_square_cone``
  contract until the Saturn V S-IC parity test lands.

* Rule #41 (quantity handoff) — the upper-stage ignition event
  (operator-authored ``t_ignition_s``) is the establisher; the
  per-tick flux + pressure + cumulative heat are the commanded
  quantities consumed by the separated body's thermal accumulator
  + structural FDIR.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultPlumeImpingement


def apply_plume_to_simulator(
    sim: object,
    plume_fault: Optional[_FaultPlumeImpingement],
) -> None:
    """Apply the operator-authored ``_FaultPlumeImpingement`` to a
    live ``Simulator`` via ``Simulator.set_plume_impingement_event``.

    The caller (``app._build_full_simulator_from_request``) calls this
    AFTER ``apply_recontact_to_simulator`` (D.1 sibling permanent-
    physics helper) so the plume model can read the recontact tracker's
    separated-body position on the very next tick. The Simulator's
    step body handles the order — D.1 update fires before D.2 update
    so the per-tick position read is current.

    When ``plume_fault`` is ``None`` this is a no-op (Rule #20 byte-
    exact — no Simulator state change).

    Mirror of ``recontact_resolver.apply_recontact_to_simulator``:

      * Same standalone-helper shape (NOT routed through a fault-
        manager config the way the transient B.1-B.4 + C.1-C.5 +
        C.7 injectors are).
      * Same lazy-import pattern (``m13_py.plume`` instead of
        ``m13_py.recontact``) — keeps unit tests that mock the
        binding loadable.
      * Same field-by-field translation (Pydantic → C++ POD) — no
        defensive re-validation; the boundary check already ran.
    """
    if plume_fault is None:
        return

    # Lazy import — same pattern as apply_pogo_to_simulator +
    # apply_recontact_to_simulator. The m13_py.plume namespace is
    # exported by py_glue/m13_py/__init__.py (J-FAULT.4.2) which
    # maps to the C++ pybind submodule defined in
    # py_glue/bindings/jihad_py_module.cpp.
    from m13_py import plume as _cppplume  # type: ignore[import-not-found]

    event = _cppplume.PlumeImpingementEvent()
    event.t_ignition_s = float(plume_fault.t_ignition_s)
    event.t_end_s = float(plume_fault.t_end_s)
    event.plume_half_angle_deg = float(plume_fault.plume_half_angle_deg)
    event.plume_origin_offset_m = float(plume_fault.plume_origin_offset_m)
    event.thermal_flux_at_1m_W_m2 = float(
        plume_fault.thermal_flux_at_1m_W_m2
    )
    event.dynamic_pressure_at_1m_Pa = float(
        plume_fault.dynamic_pressure_at_1m_Pa
    )
    event.booster_exposed_area_m2 = float(
        plume_fault.booster_exposed_area_m2
    )
    event.booster_thermal_limit_W_m2 = float(
        plume_fault.booster_thermal_limit_W_m2
    )
    sim.set_plume_impingement_event(event)
