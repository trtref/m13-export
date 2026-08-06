"""J-FAULT.3.4 (Phase 3, taxonomy C.6) — translate operator-authored Pogo
oscillation events (Pydantic ``_FaultPogo``) into the C++
``m13_py.pogo.PogoFault`` consumed by ``Simulator.set_pogo_event``.

SEPARATE WIRE from ``actuator_resolver.build_actuator_fault_config`` because
Pogo is PERMANENT structural-propulsion physics (CATEGORY: flight_essential
in ``core_cpp/src/dynamics/pogo_oscillation.cpp``), NOT a transient injector
on ``ActuatorFaultConfig``. The destination type is
``m13_py.pogo.PogoFault`` (NOT ``m13_py.actuator.*`` or ``m13_py.fin_loss.*``).

This is the engine-side mirror of ``actuator_resolver.apply_fin_loss_to_simulator``.
Both helpers share the "permanent physics, lazily-attached model on the
Simulator" pattern (Rule #23 reusability — same shape, different model).

Rule compliance
───────────────

* Rule #6  — Pogo lives in flight_essential dynamics (the per-tick thrust
  path queries the model + the FCS must be aware of the modulation);
  the resolver bridge belongs in design_only Python (this module).

* Rule #11 — the wider sweep CFD / Apollo TM-X-1419 telemetry parity
  test is tracked as a MOCK_DEBT under ``J-FAULT.3.4.WIDER-SWEEP``.

* Rule #12 (adversarial) — this is the operator-authored adversarial wire
  for engine thrust modulation. Tests the controller's notch-filter
  design + the autopilot's anti-windup behaviour under sustained axial
  oscillation (the same way Apollo 13 S-II Pogo broke the cruise stage
  inertial nav before manual intervention).

* Rule #13 (fail-loud) — invalid configs are rejected at the Pydantic
  boundary (``t_onset_s`` ≥ 0, ``frequency_hz`` ∈ (0, 100],
  ``amplitude_fraction`` ∈ [0, 0.5], ``damping_ratio`` ∈ [0, 1]).
  This resolver trusts the validated input + defensively
  forwards the POD without re-validating.

* Rule #14 (cross-language parity) — the Pydantic ``_FaultPogo`` fields
  map 1:1 to the C++ ``PogoFault`` struct exposed by the binding (see
  ``py_glue/bindings/jihad_py_module.cpp`` ``PogoFault``). The
  snake_case ↔ snake_case mapping is exact (no alias rename across the
  language boundary — the camelCase aliases on the Pydantic Field are
  only for the TS↔Python wire, not the resolver-side C++ binding).

* Rule #20 (determinism) — no RNG anywhere; ``None`` config ⇒ the caller
  skips ``set_pogo_event`` entirely, so the no-fault hot path is
  byte-identical to the pre-J-FAULT.3.4 thrust pipeline.

* Rule #34 (approximation fidelity) — ``decision_class: advisory_only``
  per the ``APPROXIMATION_REGISTRY.yaml::pogo_oscillation_simple_sinusoid``
  contract until the parity test lands.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultPogo


def apply_pogo_to_simulator(
    sim: object,
    pogo_fault: Optional[_FaultPogo],
) -> None:
    """Apply the operator-authored ``_FaultPogo`` to a live ``Simulator``
    via ``Simulator.set_pogo_event``.

    The caller (``app._build_full_simulator_from_request``) calls this
    AFTER ``apply_fin_loss_to_simulator`` (sibling permanent-physics
    helper) so the operator's intent reaches the Simulator on either
    or both wires independently. When ``pogo_fault`` is ``None`` this
    is a no-op (Rule #20 byte-exact — no Simulator state change).

    Mirror of ``actuator_resolver.apply_fin_loss_to_simulator``:

      * Same standalone-helper shape (NOT routed through a fault-
        manager config the way the transient B.1-B.4 + C.1-C.5 + C.7
        injectors are).
      * Same lazy-import pattern (``m13_py.pogo`` instead of
        ``m13_py.fin_loss``) — keeps unit tests that mock the binding
        loadable.
      * Same field-by-field translation (Pydantic → C++ POD) — no
        defensive re-validation; the boundary check already ran.
    """
    if pogo_fault is None:
        return

    # Lazy import — same pattern as apply_fin_loss_to_simulator. The
    # m13_py.pogo namespace is exported by py_glue/m13_py/__init__.py
    # (J-FAULT.3.4) which maps to the C++ pybind submodule defined in
    # py_glue/bindings/jihad_py_module.cpp.
    from m13_py import pogo as _cpppg  # type: ignore[import-not-found]

    event = _cpppg.PogoFault()
    event.t_onset_s = float(pogo_fault.t_onset_s)
    event.frequency_hz = float(pogo_fault.frequency_hz)
    event.amplitude_fraction = float(pogo_fault.amplitude_fraction)
    event.damping_ratio = float(pogo_fault.damping_ratio)
    sim.set_pogo_event(event)
