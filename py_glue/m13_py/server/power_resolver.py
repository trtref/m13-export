"""J-FAULT.8 (Phase 8, 2026-06-07) — translate operator-authored power
fault scenarios (Pydantic ``_FaultPower``) into the C++ ``m13_py.
power_faults.PowerFaultConfig`` consumed by
``Simulator.set_power_fault_config``.

Mirror of ``comms_resolver.build_comms_fault_config`` (Phase 7 sibling) +
``fcs_resolver.build_fcs_fault_config`` (Phase 9 sibling).

Three armed injectors today (Phase 8 close):

  * G.1 battery_sag       — linear LiPo discharge from v_start_V to
                            v_end_V over [t_start_s, t_end_s], with
                            optional cell-failure reduction (subsumes
                            the original taxonomy G.2 battery_cell_
                            failure scenario via the cells_failed knob)
  * G.2 bus_undervoltage  — force-to-brownout voltage for a window
  * G.3 power_surge       — transient over-voltage spike

HONEST SCOPE (Rule #36): the PowerFaultManager exposes
``bus_voltage_V()`` + ``is_brownout(threshold_V)``. The wider-sweep
SimInaSource HAL hook that feeds the FCS brownout monitor is deferred —
see MOCK_DEBT::power-fault-fcs-brownout-wire-pending. Until then the
perturbed voltage is observable via the manager accessor + audit-log
only; runtime trajectories are bit-exact baseline.

When ``faults`` is ``None`` OR no armed sub-fault is present, the helper
returns ``None`` so the caller can skip the Simulator attach entirely —
keeps the no-fault hot path byte-exact (Rule #20).

Rule compliance
───────────────

* Rule #6  — design_only; resolver bridge mirrors the design_only manager.
* Rule #13 — invalid configs rejected at the Pydantic boundary
  (``_FaultBatterySag._validate`` + 2 sibling validators).
* Rule #14 — Pydantic field aliases mirror the C++ binding's
  ``PowerFaultConfig`` struct exposed in
  ``py_glue/bindings/jihad_py_module.cpp``.
* Rule #20 — deterministic translation; ZERO RNG (none of the 3 power
  injectors uses RNG by design — voltage perturbations are deterministic
  functions of time).
* Rule #23 — sibling helper of ``comms_resolver`` + ``fcs_resolver``;
  same lazy-import pattern + same translation shape.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultPower


def build_power_fault_config(faults: Optional[_FaultPower]):
    """Translate the operator-authored ``_FaultPower`` holder into a C++
    ``PowerFaultConfig``. Returns ``None`` when ``faults`` is ``None`` OR
    no sub-fault is armed — the caller (``app._build_full_simulator_
    from_request``) MUST skip ``Simulator.set_power_fault_config``
    entirely in that case so the no-fault hot path is byte-exact
    (Rule #20).

    Returns the C++ ``m13_py.power_faults.PowerFaultConfig`` instance (or
    ``None``). The caller passes it directly to
    ``Simulator.set_power_fault_config(cfg)``.
    """
    if faults is None:
        return None

    # Lazy import — the C++ power binding is loaded only when the
    # operator opts in. Keeps unit tests that mock the binding loadable
    # without forcing the m13_py.power_faults submodule import.
    import jihad_py as _jp  # type: ignore[import-not-found]

    _cpp = _jp.power_faults
    cfg = _cpp.PowerFaultConfig()
    armed = False

    if faults.battery_sag is not None:
        f = _cpp.BatterySagFault()
        v = faults.battery_sag
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        f.v_start_V = float(v.v_start_V)
        f.v_end_V = float(v.v_end_V)
        f.cells_failed = int(v.cells_failed)
        cfg.battery_sag = f
        armed = True

    if faults.bus_undervoltage is not None:
        f = _cpp.BusUndervoltageFault()
        v = faults.bus_undervoltage
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        f.v_brownout_V = float(v.v_brownout_V)
        cfg.bus_undervoltage = f
        armed = True

    if faults.power_surge is not None:
        f = _cpp.PowerSurgeFault()
        v = faults.power_surge
        f.t_start_s = float(v.t_start_s)
        f.duration_s = float(v.duration_s)
        f.surge_magnitude_V = float(v.surge_magnitude_V)
        cfg.power_surge = f
        armed = True

    if not armed:
        return None
    return cfg
