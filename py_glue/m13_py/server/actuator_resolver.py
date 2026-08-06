"""J-FAULT.2.1 (Phase 2, taxonomy B) — translate operator-authored actuator
fault scenarios (Pydantic ``ActuatorFaultInjection``) into the C++
``m13_py.actuator.ActuatorFaultConfig`` consumed by
``Simulator.set_actuator_fault_config``.

This is the actuator-side mirror of ``sensor_resolver``. The two differ in
*where* the fault lands:

  * ``sensor_resolver.apply_sensor_faults_to_noisy_config`` folds sensor
    faults into the ``NoisyTruthConfig`` that builds the navigation backend
    (the fault corrupts the *measurement* the EKF fuses).

  * ``actuator_resolver.build_actuator_fault_config`` builds a standalone
    ``ActuatorFaultConfig`` that the run-assembly path attaches to the live
    ``Simulator`` *after* construction (the fault jams the *actuator* the
    allocator drives). The Simulator owns the ``ActuatorModel`` internally,
    so Python cannot build the ``ActuatorFaultManager`` itself — it hands
    the config to ``Simulator.set_actuator_fault_config`` which wires the
    manager to its own model.

Rule compliance
───────────────

* Rule #12 (adversarial) — this is the operator-authored adversarial wire
  for actuator loss (servo jam). It tests the allocator's cross-axis
  compensation + the controller's robustness to actuator failure.

* Rule #13 (fail-loud) — invalid configs are rejected at the Pydantic
  boundary (``_FaultServoStuck``: ``fin_idx`` in [0, 3], ``t_start_s`` ≥ 0,
  ``jam_angle_rad`` in ±90°). This resolver trusts the validated input.

* Rule #14 (cross-language parity) — the Pydantic ``_FaultServoStuck``
  fields map 1:1 to the C++ ``ServoStuckFault`` struct exposed by the
  binding (see ``py_glue/bindings/jihad_py_module.cpp`` ``ServoStuckFault``).

* Rule #20 (determinism) — no RNG anywhere; ``None`` config ⇒ the caller
  skips ``set_actuator_fault_config`` entirely, so the no-fault hot path is
  byte-identical to the pre-J-FAULT.2.1 actuator pipeline.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import ActuatorFaultInjection


def build_actuator_fault_config(
    faults: Optional[ActuatorFaultInjection],
) -> object | None:
    """Build a C++ ``m13_py.actuator.ActuatorFaultConfig`` from the
    operator's ``ActuatorFaultInjection``.

    Returns ``None`` when no actuator fault is authored (the caller then
    skips ``Simulator.set_actuator_fault_config`` so the no-fault path stays
    byte-exact — Rule #20). Otherwise returns a populated config ready to
    hand to ``sim.set_actuator_fault_config(cfg)``.
    """
    if faults is None:
        return None

    # Lazy import (we only need m13_py at the C++-wiring point, not at
    # module-import time — keeps unit tests that mock the binding loadable).
    from m13_py import actuator as _cppact  # type: ignore[import-not-found]

    cfg = _cppact.ActuatorFaultConfig()
    armed = False

    # B.1 servo_stuck — single fin servo locks at a fixed angle.
    ss = faults.servo_stuck
    if ss is not None:
        fault = _cppact.ServoStuckFault()
        fault.t_start_s = float(ss.t_start_s)
        fault.fin_idx = int(ss.fin_idx)
        fault.jam_angle_rad = float(ss.jam_angle_rad)
        cfg.servo_stuck = fault
        armed = True

    # B.2 servo_runaway (J-FAULT.2.1B) — single fin servo drives to
    # ±delta_max (mechanical stop) ignoring commands. The C++
    # injector queries the live ActuatorModel's delta_max() /
    # delta_min() at apply() time, so the Python side only sends the
    # direction (+1 or -1) not the magnitude.
    sr = faults.servo_runaway
    if sr is not None:
        fault = _cppact.ServoRunawayFault()
        fault.t_start_s = float(sr.t_start_s)
        fault.fin_idx = int(sr.fin_idx)
        fault.direction = int(sr.direction)
        cfg.servo_runaway = fault
        armed = True

    # B.3 servo_rate_limited (J-FAULT.2.1C) — single fin servo's per-tick
    # rate ceiling drops to `rate_max_rad_s` from tStartS onward. UNLIKE
    # B.1 + B.2 (which reuse jam_fin), this uses the NEW per-fin rate
    # cap mechanism on ActuatorModel (`set_fin_rate_max(idx, rate)` —
    # applied on activation, `clear_fin_rate_max(idx)` reverted on
    # `ActuatorFaultManager::reset()` for Monte Carlo independence).
    srl = faults.servo_rate_limited
    if srl is not None:
        fault = _cppact.ServoRateLimitedFault()
        fault.t_start_s = float(srl.t_start_s)
        fault.fin_idx = int(srl.fin_idx)
        fault.rate_max_rad_s = float(srl.rate_max_rad_s)
        cfg.servo_rate_limited = fault
        armed = True

    # B.4 tvc_stuck (J-FAULT.2.2) — Thrust-Vector Control nozzle locks
    # at a 2-axis (pitch + yaw) target from tStartS onward. DIFFERENT
    # target model from B.1-B.3 (TvcModel vs ActuatorModel). The
    # ActuatorFaultManager constructs the injector unconditionally so
    # the operator's intent reaches the audit/log layer, but the
    # runtime dispatch is a silent no-op until the host vehicle gains
    # a TVC archetype (the current catalog is 38/38 fin-only per
    # AGENTS.md §6.3 — wider-sweep tracker in MOCK_DEBT).
    ts = faults.tvc_stuck
    if ts is not None:
        fault = _cppact.TvcStuckFault()
        fault.t_start_s = float(ts.t_start_s)
        fault.jam_angle_pitch_rad = float(ts.jam_angle_pitch_rad)
        fault.jam_angle_yaw_rad = float(ts.jam_angle_yaw_rad)
        cfg.tvc_stuck = fault
        armed = True

    # B.6 rcs_stuck_open (J-FAULT.2.4) — single RCS thruster's valve
    # fails open from tStartS, bleeding gas continuously at force_N
    # regardless of commands. The C++ injector calls
    # ColdGasRcsModel::stick_open(idx, force_N) on activation; the
    # model holds the override force + uses it directly (NOT the
    # regulator curve) as the per-tick thrust force for that
    # thruster's fault signature. Same nullable-host contract as
    # B.4 tvc_stuck: ActuatorFaultManager constructs the injector
    # unconditionally so the operator's intent reaches the audit log,
    # runtime dispatch becomes a silent no-op when the host vehicle
    # has no RCS archetype attached.
    rso = faults.rcs_stuck_open
    if rso is not None:
        fault = _cppact.RcsStuckOpenFault()
        fault.t_start_s = float(rso.t_start_s)
        fault.thruster_idx = int(rso.thruster_idx)
        fault.force_N = float(rso.force_N)
        cfg.rcs_stuck_open = fault
        armed = True

    # B.7 rcs_failed_off (J-FAULT.2.4) — single RCS thruster stops
    # responding to ON commands entirely (failed-closed valve / blown
    # solenoid). The C++ injector calls
    # ColdGasRcsModel::set_failed_off(idx, True) on activation. Two
    # fields only (no force_N) — the fault IS the absence of thrust.
    # Same composition contract as the model: setting both faults on
    # the SAME thruster_idx makes failed_off WIN (a blown driver is
    # dead even if the valve is mechanically stuck open).
    rfo = faults.rcs_failed_off
    if rfo is not None:
        fault = _cppact.RcsFailedOffFault()
        fault.t_start_s = float(rfo.t_start_s)
        fault.thruster_idx = int(rfo.thruster_idx)
        cfg.rcs_failed_off = fault
        armed = True

    if not armed:
        # All sub-faults were None (a defensive guard — the holder existed
        # but carried no enabled fault). Treat as no-fault so the caller
        # skips the attach (Rule #20 byte-exact).
        return None

    return cfg


def apply_fin_loss_to_simulator(
    sim: object,
    faults: Optional[ActuatorFaultInjection],
) -> None:
    """J-FAULT.2.3 (Phase 2, B.5) — apply the operator-authored
    ``_FaultFinLoss`` to a live ``Simulator`` via
    ``Simulator.set_fin_loss_event``.

    SEPARATE WIRE from ``build_actuator_fault_config`` because fin_loss
    is PERMANENT structural physics (CATEGORY: flight_essential in
    ``core_cpp/src/dynamics/fin_loss.cpp``), NOT a transient injector
    on ``ActuatorFaultConfig``. The destination type is
    ``m13_py.fin_loss.FinLossEvent`` (NOT ``m13_py.actuator.*``).

    The caller (``app._build_full_simulator_from_request``) calls
    this AFTER ``set_actuator_fault_config`` so the operator's intent
    reaches the Simulator on either or both wires independently. When
    ``faults`` is ``None`` or ``faults.fin_loss`` is ``None`` this is
    a no-op (Rule #20 byte-exact — no Simulator state change).

    Rule cross-refs:
      * Rule #6 — fin_loss lives in flight_essential dynamics (FCS
        + FDIR must see the structural change); the resolver bridge
        belongs in design_only Python.
      * Rule #11 — the wider sweep CFD parity test is tracked as a
        MOCK_DEBT under ``J-FAULT.2.3.WIDER-SWEEP``.
      * Rule #20 — None ⇒ no Simulator call ⇒ byte-exact baseline.
      * Rule #23 — sibling helper of ``build_actuator_fault_config``;
        same module so the operator surface is one resolver import.
      * Rule #34 — ``decision_class: advisory_only`` per the
        ``APPROXIMATION_REGISTRY.yaml::fin_loss_aero_simple_multiplier``
        contract.
    """
    if faults is None or faults.fin_loss is None:
        return

    # Lazy import — same pattern as build_actuator_fault_config.
    from m13_py import fin_loss as _cppfl  # type: ignore[import-not-found]

    fl = faults.fin_loss
    event = _cppfl.FinLossEvent()
    event.t_loss_s = float(fl.t_loss_s)
    event.fin_idx = int(fl.fin_idx)
    sim.set_fin_loss_event(event)
