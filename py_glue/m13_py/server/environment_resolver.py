"""J-FAULT.10 (Phase 10, 2026-06-07) — translate operator-authored
environment fault scenarios (Pydantic ``_FaultEnvironment``) into the
C++ ``m13_py.environment_faults.EnvironmentFaultConfig`` consumed by
``Simulator.set_environment_fault_config``.

Mirror of ``comms_resolver`` (Phase 7 sibling), ``power_resolver``
(Phase 8 sibling), ``fcs_resolver`` (Phase 9 sibling).

Four armed injectors today (Phase 10 close):

  * I.1 wind_gust         — additive NED-frame wind step at max-Q
  * I.2 thermal_layer     — density step above transition altitude
  * I.3 emi_interference  — broadband noise floor on a chosen sensor channel
  * I.4 solar_flare       — sustained X-class storm event

HONEST SCOPE (Rule #36): the EnvironmentFaultManager exposes
``wind_perturbation_ned`` + ``density_multiplier`` + ``is_sensor_jammed``
+ ``solar_severity`` accessors. The callsite wiring (AerodynamicsModel
wind input, AtmosphereModel density lookup, sensor noise pipelines, GPS
skip / mag noise / ECC error rate) is wider sweep — see MOCK_DEBT::
env-fault-* entries (6 entries). Until then the perturbations are
observable via the manager accessors + audit-log only.

When ``faults`` is ``None`` OR no armed sub-fault is present, the helper
returns ``None`` so the caller can skip the Simulator attach entirely —
keeps the no-fault hot path byte-exact (Rule #20).

Rule compliance
───────────────

* Rule #6  — design_only; resolver bridge mirrors the design_only manager.
* Rule #13 — invalid configs rejected at the Pydantic boundary
  (``_FaultWindGust._values_finite`` + 3 sibling validators).
* Rule #14 — Pydantic field aliases mirror the C++ binding's
  ``EnvironmentFaultConfig`` struct exposed in
  ``py_glue/bindings/jihad_py_module.cpp``.
* Rule #20 — deterministic translation; ZERO RNG (no environment injector
  uses RNG — all 4 are deterministic atmospheric perturbations as a
  function of time + altitude).
* Rule #23 — sibling helper of ``comms_resolver`` + ``power_resolver``
  + ``fcs_resolver``; same lazy-import pattern + translation shape.
"""

from __future__ import annotations

from typing import Optional

from .gnc_config import _FaultEnvironment


# Operator-facing string → C++ enum value mapping (Rule #56 distinct
# labels). The Pydantic Literal already enforces the allow-list; this
# dict is the bridge to the C++ SensorChannel enum the binding exposes.
_SENSOR_CHANNEL_MAP = {
    "imu": "Imu",
    "gps": "Gps",
    "mag": "Mag",
    "baro": "Baro",
    "pitot": "Pitot",
    "all": "All",
}


def build_environment_fault_config(faults: Optional[_FaultEnvironment]):
    """Translate the operator-authored ``_FaultEnvironment`` holder into
    a C++ ``EnvironmentFaultConfig``. Returns ``None`` when ``faults``
    is ``None`` OR no sub-fault is armed — the caller (``app._build_
    full_simulator_from_request``) MUST skip ``Simulator.set_
    environment_fault_config`` entirely in that case so the no-fault
    hot path is byte-exact (Rule #20).

    Returns the C++ ``m13_py.environment_faults.EnvironmentFaultConfig``
    instance (or ``None``). The caller passes it directly to
    ``Simulator.set_environment_fault_config(cfg)``.
    """
    if faults is None:
        return None

    # Lazy import — the C++ environment binding is loaded only when the
    # operator opts in. Keeps unit tests that mock the binding loadable
    # without forcing the m13_py.environment_faults submodule import.
    import jihad_py as _jp  # type: ignore[import-not-found]

    _cpp = _jp.environment_faults
    cfg = _cpp.EnvironmentFaultConfig()
    armed = False

    if faults.wind_gust is not None:
        f = _cpp.WindGustFault()
        v = faults.wind_gust
        f.t_start_s = float(v.t_start_s)
        f.duration_s = float(v.duration_s)
        f.gust_north_mps = float(v.gust_north_mps)
        f.gust_east_mps = float(v.gust_east_mps)
        f.gust_down_mps = float(v.gust_down_mps)
        cfg.wind_gust = f
        armed = True

    if faults.thermal_layer is not None:
        f = _cpp.ThermalLayerFault()
        v = faults.thermal_layer
        f.t_start_s = float(v.t_start_s)
        f.duration_s = float(v.duration_s)
        f.transition_altitude_m = float(v.transition_altitude_m)
        f.density_multiplier = float(v.density_multiplier)
        cfg.thermal_layer = f
        armed = True

    if faults.emi_interference is not None:
        f = _cpp.EmiInterferenceFault()
        v = faults.emi_interference
        f.t_start_s = float(v.t_start_s)
        f.t_end_s = float(v.t_end_s)
        # Pydantic Literal enforces the allow-list; the map bridges the
        # snake-case Python value to the C++ SensorChannel enum.
        f.channel = getattr(
            _cpp.SensorChannel, _SENSOR_CHANNEL_MAP[v.channel]
        )
        f.noise_floor_dB = float(v.noise_floor_dB)
        cfg.emi_interference = f
        armed = True

    if faults.solar_flare is not None:
        f = _cpp.SolarFlareFault()
        v = faults.solar_flare
        f.t_start_s = float(v.t_start_s)
        f.duration_s = float(v.duration_s)
        f.severity = float(v.severity)
        cfg.solar_flare = f
        armed = True

    if not armed:
        return None
    return cfg
