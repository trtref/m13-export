"""J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.2 + J-FAULT.3.5 (Phase 3) —
translate operator-authored engine-fault scenarios (Pydantic
``EngineFaultInjection``) into the C++ ``m13_py.engine.EngineFault
Config`` consumed by ``Simulator.set_engine_fault_config``.

Mirror of ``actuator_resolver.build_actuator_fault_config`` (Phase 2).
Four armed injectors today (Phase 3 close):

  * C.1 flameout (Pattern A — direct engine mutation via
    ``IPropulsionSource::set_burn_terminator_s``).
  * C.2 / C.3 thrust_scale (Pattern A — direct engine mutation via
    ``IPropulsionSource::set_thrust_scale_override``; combined
    under/over-performance parameterised by a scale factor).
  * C.4 thrust_asymmetry (Pattern C — body-frame side-force
    accumulator; Simulator-side body-force consumption is OPEN,
    tracked in ``MOCK_DEBT::thrust-asymmetry-simulator-wire-pending``).
  * C.7 combustion_instability (Pattern B — scalar multiplier
    accumulator; the C++ injector composes the per-tick contribution
    that the Simulator multiplies into the propulsion thrust).

When ``faults`` is ``None`` OR no armed sub-fault is present, the helper
returns ``None`` so the caller can skip the Simulator attach entirely —
keeps the no-fault hot path byte-exact (Rule #20).

Rule compliance
───────────────

* Rule #6  — the C++ ``EngineFaultManager`` + ``IEngineFaultInjector``
  subclasses are design_only; the resolver bridge belongs in design_only
  Python (this module).
* Rule #13 — invalid configs are rejected at the Pydantic boundary
  (``_FaultFlameout._t_start_is_finite`` +
  ``_FaultCombustionInstability._validate_envelope`` +
  ``_FaultThrustScale._validate_envelope`` +
  ``_FaultThrustAsymmetry._validate_envelope``). This resolver trusts
  the validated input + defensively forwards the POD without re-
  validating.
* Rule #14 — the Pydantic ``EngineFaultInjection`` fields map 1:1 to the
  C++ ``EngineFaultConfig`` struct exposed by the binding (see
  ``py_glue/bindings/jihad_py_module.cpp`` ``EngineFaultConfig`` +
  ``FlameoutFault`` + ``CombustionInstabilityFault`` +
  ``ThrustScaleFault`` + ``ThrustAsymmetryFault``).
* Rule #20 — no RNG anywhere; the C++ ``EngineFaultManager`` seeds its
  RNG deterministically from the config so two runs produce bit-
  identical waveforms.
* Rule #23 — sibling helper of ``actuator_resolver.build_actuator_fault_
  config``; same lazy-import pattern + same translation shape.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import EngineFaultInjection


def build_engine_fault_config(
    faults: Optional[EngineFaultInjection],
):
    """Translate the operator-authored ``EngineFaultInjection`` into a
    C++ ``EngineFaultConfig``. Returns ``None`` when ``faults`` is
    ``None`` OR no sub-fault is armed — the caller (``app._build_full_
    simulator_from_request``) MUST skip ``Simulator.set_engine_fault_
    config`` entirely in that case so the no-fault hot path is byte-
    exact (Rule #20).

    Returns the C++ ``m13_py.engine.EngineFaultConfig`` instance (or
    ``None``). The caller passes it directly to
    ``Simulator.set_engine_fault_config(cfg)``.
    """
    if faults is None:
        return None

    # Lazy import — the C++ engine binding is loaded only when the
    # operator opts in. Keeps unit tests that mock the binding loadable
    # without forcing the m13_py.engine submodule import.
    from m13_py import engine as _cppeng  # type: ignore[import-not-found]

    cfg = _cppeng.EngineFaultConfig()
    armed = False

    if faults.flameout is not None:
        f = _cppeng.FlameoutFault()
        f.t_start_s = float(faults.flameout.t_start_s)
        cfg.flameout = f
        armed = True

    if faults.combustion_instability is not None:
        ci = _cppeng.CombustionInstabilityFault()
        c = faults.combustion_instability
        ci.t_start_s = float(c.t_start_s)
        ci.t_end_s = float(c.t_end_s)
        ci.frequency_hz = float(c.frequency_hz)
        ci.amplitude_pct = float(c.amplitude_pct)
        ci.noise_sigma_pct = float(c.noise_sigma_pct)
        cfg.combustion_instability = ci
        armed = True

    if faults.thrust_scale is not None:
        # J-FAULT.3.2 (C.2/C.3) — combined under/over-performance.
        # Pattern A — direct engine mutation via
        # IPropulsionSource::set_thrust_scale_override. The operator
        # picks the direction via the scale value: <1 = under (C.2),
        # >1 = over (C.3), ==1 = no-op degenerate.
        ts = _cppeng.ThrustScaleFault()
        s = faults.thrust_scale
        ts.t_start_s = float(s.t_start_s)
        ts.t_end_s = float(s.t_end_s)
        ts.scale = float(s.scale)
        cfg.thrust_scale = ts
        armed = True

    if faults.thrust_asymmetry is not None:
        # J-FAULT.3.2 (C.4) — multi-nozzle differential producing a
        # body-frame side force. Pattern C (apply_side_force vector
        # accumulator). The Simulator-side body-force consumption is
        # the OPEN scope for J-FAULT.3.2-WIRE-SIMULATOR (tracked in
        # MOCK_DEBT::thrust-asymmetry-simulator-wire-pending). The
        # backend wire is fully functional today — the injector
        # accumulates the vector into EngineFaultManager::side_
        # force_body_N(), but the Simulator does not yet read +
        # apply it to the body force. The resolver still arms the
        # injector so the wire round-trip is testable end-to-end.
        ta = _cppeng.ThrustAsymmetryFault()
        a = faults.thrust_asymmetry
        ta.t_start_s = float(a.t_start_s)
        ta.t_end_s = float(a.t_end_s)
        ta.side_force_body_y_N = float(a.side_force_body_y_N)
        ta.side_force_body_z_N = float(a.side_force_body_z_N)
        cfg.thrust_asymmetry = ta
        armed = True

    if faults.nozzle_burn_through is not None:
        # J-FAULT.3.3 (C.5) — nozzle erosion / heat soak. Pattern A —
        # direct engine mutation via IPropulsionSource::set_isp_
        # degradation_rate. The C++ injector installs the schedule
        # once at first apply() crossing t_start_s (idempotent via
        # the `armed_` guard); PropulsionModel re-computes the
        # cumulative drop (clamped at 99%) from in.t_s on every
        # evaluate() so the per-tick degradation factor is current
        # across all RK4 sub-stages.
        nb = _cppeng.NozzleBurnThroughFault()
        n = faults.nozzle_burn_through
        nb.t_start_s = float(n.t_start_s)
        nb.rate_per_s = float(n.rate_per_s)
        cfg.nozzle_burn_through = nb
        armed = True

    return cfg if armed else None
