"""J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) — translate
operator-authored separation faults (Pydantic ``_FaultSeparation``)
into the C++ ``m13_py.separation_faults.SeparationFaultConfig``
consumed by ``Simulator.set_separation_fault_config``.

Distinct from the Phase 4 D.1-D.3 PERMANENT physics resolvers
(``recontact_resolver`` / ``plume_resolver`` / ``tumble_resolver``):
this resolver builds a transient injector config that the Simulator
attaches to a manager. The manager is consulted at TWO points each
tick (around ``mass_model_->execute_separation``) per the architecture
documented in ``i_separation_fault_injector.hpp``.

SHARED PATTERN with ``actuator_resolver.build_actuator_fault_config``
+ ``engine_resolver.build_engine_fault_config``: bundle four
independent Optional injectors into a config object with an ``.any()``
short-circuit for the no-fault hot path (Rule #20 bit-exact).

Wire shape:
  GncDraft.faults.separation: Optional[_FaultSeparation]
    .asymmetric:        Optional[_FaultAsymmetricSeparation]  → D.4
    .bolt_failure:      Optional[_FaultBoltFailure]           → D.5
    .fairing_failure:   Optional[_FaultFairingFailure]        → D.6
    .drop_tank_failure: Optional[_FaultDropTankFailure]       → D.7

Rule #14 schema parity: every field on the wire mirrors the C++ POD
field-for-field. The Pydantic envelope already validated the inputs;
the resolver trusts the validated payload (no re-validation here).
"""

from __future__ import annotations

from typing import Optional

import m13_py
from m13_py.server.gnc_config import _FaultSeparation


def build_separation_fault_config(
    separation_fault: Optional[_FaultSeparation],
):
    """Build a ``m13_py.separation_faults.SeparationFaultConfig`` from
    the Pydantic holder. Returns ``None`` when the holder is None or
    when every sub-field is None — the caller (``apply_separation_to_
    simulator`` below + ``app.py``) treats None as a no-op so the
    Simulator's bit-exact baseline is preserved (Rule #20).
    """
    if separation_fault is None:
        return None
    cfg = m13_py.separation_faults.SeparationFaultConfig()
    armed = False
    if separation_fault.asymmetric is not None:
        f = m13_py.separation_faults.AsymmetricSeparationFault()
        f.t_start_s = float(separation_fault.asymmetric.t_start_s)
        f.delta_omega_body_x_rad_s = float(
            separation_fault.asymmetric.delta_omega_body_x_rad_s
        )
        f.delta_omega_body_y_rad_s = float(
            separation_fault.asymmetric.delta_omega_body_y_rad_s
        )
        f.delta_omega_body_z_rad_s = float(
            separation_fault.asymmetric.delta_omega_body_z_rad_s
        )
        cfg.asymmetric = f
        armed = True
    if separation_fault.bolt_failure is not None:
        f = m13_py.separation_faults.BoltFailureFault()
        f.t_start_s = float(separation_fault.bolt_failure.t_start_s)
        cfg.bolt_failure = f
        armed = True
    if separation_fault.fairing_failure is not None:
        f = m13_py.separation_faults.FairingFailureFault()
        f.t_start_s = float(separation_fault.fairing_failure.t_start_s)
        cfg.fairing_failure = f
        armed = True
    if separation_fault.drop_tank_failure is not None:
        f = m13_py.separation_faults.DropTankFailureFault()
        f.t_start_s = float(separation_fault.drop_tank_failure.t_start_s)
        # J-FAULT.5.WIDER-SWEEP (2026-06-08) — operator-armed lateral
        # CG asymmetry. Defaults to (0, 0) ⇒ bit-exact pre-WIDER-
        # SWEEP behaviour (Rule #20). When the operator authors the
        # override, the values flow straight to the C++ POD; the
        # injector's one-shot guard applies the shift_cg on the first
        # suppression event.
        override = separation_fault.drop_tank_failure.geometry_override
        if override is not None:
            f.cg_offset_y_m = float(override.cg_offset_y_m)
            f.cg_offset_z_m = float(override.cg_offset_z_m)
        cfg.drop_tank_failure = f
        armed = True
    return cfg if armed else None


def apply_separation_to_simulator(sim, separation_fault: Optional[_FaultSeparation]):
    """Attach the operator-authored separation fault config to the
    given Simulator. No-op (does not even call set_separation_fault_
    config) when the holder is None or every sub-field is None —
    preserves the Rule #20 bit-exact baseline for pre-Phase-5 runs.

    Idempotent: calling twice with the same payload re-attaches the
    same config (the Simulator's set_separation_fault_config replaces
    the manager so the Monte Carlo trial starts pre-fault).
    """
    cfg = build_separation_fault_config(separation_fault)
    if cfg is None:
        return
    sim.set_separation_fault_config(cfg)
