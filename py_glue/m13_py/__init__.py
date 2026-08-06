"""jihad_py — Python interface to the JIHAD C++ GNC engine.

The compiled extension `jihad_py.<arch>.so` lives in this package directory.
When importing this package, we load that .so under its real init name
(PyInit_jihad_py) and re-export the submodules.

Usage:
    from m13_py import math
    q = math.euler_to_quaternion(0.0, 0.1, 0.2)
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_LOGGER = logging.getLogger(__name__)

# Make this directory importable so `import jihad_py` finds the .so file
# even when m13_py is imported via py_glue/.
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import jihad_py as _native  # noqa: E402 — populated above

try:
    from tools.native_fingerprint import compute_fingerprint, find_repo_root
except ImportError:  # pragma: no cover - installed wheel or stripped source tree
    compute_fingerprint = None  # type: ignore[assignment]
    find_repo_root = None  # type: ignore[assignment]


def _warn(message: str) -> None:
    _LOGGER.warning(message)


_native_build_fingerprint = getattr(_native, "__build_fingerprint__", None)
_native_fingerprint_ok: bool | None = None
if compute_fingerprint is None or find_repo_root is None:
    _warn(
        "jihad_py fingerprint helper is unavailable; skipping native ABI "
        "freshness check."
    )
elif _native_build_fingerprint is None:
    _warn(
        "jihad_py was built without __build_fingerprint__; skipping native "
        "ABI freshness check. Rebuild with: cmake -S py_glue -B py_glue/build "
        "-GNinja -DCMAKE_BUILD_TYPE=Release && cmake --build py_glue/build"
    )
else:
    _repo_root = find_repo_root(_HERE)
    if _repo_root is None:
        _warn(
            "Repository source tree is absent; skipping jihad_py native ABI "
            "freshness check."
        )
    else:
        _runtime_fingerprint = compute_fingerprint(_repo_root)
        _native_fingerprint_ok = _runtime_fingerprint == _native_build_fingerprint
        if not _native_fingerprint_ok:
            raise RuntimeError(
                "jihad_py native ABI fingerprint mismatch: "
                f"built={_native_build_fingerprint} runtime={_runtime_fingerprint}. "
                "Rebuild with: cmake -S py_glue -B py_glue/build -GNinja "
                "-DCMAKE_BUILD_TYPE=Release && cmake --build py_glue/build"
            )

# ---------------------------------------------------------------------------
# Single-source guarantee for the C++ extension.
#
# The compiled ``jihad_py.<arch>.so`` sits inside this package directory
# (``py_glue/m13_py/``). Without the two aliases below, the following
# innocuous-looking import:
#
#     from m13_py import jihad_py
#
# would (1) run this ``__init__`` (loading the .so once via the line
# above), then (2) discover that ``m13_py`` has no attribute named
# ``jihad_py`` and (3) fall through to the submodule loader, which finds
# the same ``.so`` inside ``__path__`` and tries to **re-import** it as
# ``m13_py.jihad_py``. pybind11's global type registry rejects the
# duplicate registration ("type X is already registered") and the
# resulting half-initialised state aborts the interpreter at shutdown
# (``free(): invalid pointer``).
#
# Fix: re-export the *same* module object under both names so any of
#
#     import jihad_py
#     from m13_py import jihad_py
#     import m13_py.jihad_py
#
# resolve to a single shared module instance. This eliminates the
# dual-load class of bug structurally; the call-site convention
# (preferring ``import jihad_py``) becomes hygiene, not a load-bearing
# safety guard.
jihad_py = _native
sys.modules.setdefault("m13_py.jihad_py", _native)
native_fingerprint = _native_build_fingerprint
native_fingerprint_ok = _native_fingerprint_ok
__build_fingerprint__ = _native_build_fingerprint
__build_type__ = getattr(_native, "__build_type__", None)
__reference_runner_profile__ = getattr(
    _native, "__reference_runner_profile__", "standard"
)

math = _native.math
geodesy = _native.geodesy
gravity = _native.gravity
atmosphere = _native.atmosphere
propulsion = _native.propulsion
actuator = _native.actuator
mass_properties = _native.mass_properties
aerodynamics = _native.aerodynamics
fleet = _native.fleet
flight_phase = _native.flight_phase
thermal = _native.thermal
structural = _native.structural
rcs = _native.rcs
liquid_engine = _native.liquid_engine
hybrid_engine = _native.hybrid_engine
spin = _native.spin
high_mach_aero = _native.high_mach_aero
ablation = _native.ablation
seeker = _native.seeker
eom = _native.eom
gnc = _native.gnc
sim = _native.sim
design = _native.design
nav = _native.nav
calibration = _native.calibration

templates = _native.templates
io = _native.io
constants = _native.constants
algorithms = _native.algorithms   # R3.2 plugin catalog
launchers = _native.launchers     # R7.21 launcher pluginization registry
bridge = _native.bridge           # J-R4.8.5 bridge daemon + WS relay
estimator = _native.estimator     # R5.14.12 impact predictor + MC dispersion
airbreath = _native.airbreath     # J-R10.1.2/10.2.2 shared primitives
ramjet = _native.ramjet           # J-R10.1.2 ramjet engine (design_only)
scramjet = _native.scramjet       # J-R10.2.2 scramjet engine (design_only)
fin_loss = _native.fin_loss       # J-FAULT.2.3 (B.5) permanent fin-loss physics
# J-FAULT.3.4 (C.6) — Pogo longitudinal coupled propellant-structure-combustion
# oscillation. PERMANENT structural-propulsion physics (sibling of fin_loss).
# CATEGORY: flight_essential in core_cpp/src/dynamics/pogo_oscillation.cpp.
# Exposes:
#   * m13_py.pogo.PogoFault  (POD: t_onset_s, frequency_hz,
#                              amplitude_fraction, damping_ratio)
#   * m13_py.pogo.PogoModel  (read-only — Simulator owns the lifecycle)
pogo = _native.pogo
# J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — engine fault injection submodule
# (Phase 3 founding). Founded by the flameout (C.1) session alongside the
# combustion_instability (C.7) session. The pybind submodule is registered
# as ``engine`` (see ``py_glue/bindings/jihad_py_module.cpp::m.def_submodule
# ("engine", ...)``) — NOT ``engine_fault`` — so the Python alias matches.
# EXPOSES:
#   * m13_py.engine.FlameoutFault              (POD, C.1)
#   * m13_py.engine.CombustionInstabilityFault (POD, C.7)
#   * m13_py.engine.EngineFaultConfig          (POD bundle)
# Consumer: ``py_glue/m13_py/server/engine_resolver.py::build_engine_fault_
# config`` translates a Pydantic ``EngineFaultInjection`` into a populated
# ``EngineFaultConfig`` and hands it to ``Simulator.set_engine_fault_config``.
engine = _native.engine
# J-FAULT.4.1 (Phase 4 D.1, 2026-06-07) — Recontact tracking submodule.
# PERMANENT post-separation physics (sibling of fin_loss + pogo).
# CATEGORY: flight_essential in core_cpp/src/dynamics/separated_body_dynamics.cpp.
# Exposes:
#   * m13_py.recontact.RecontactTrackingEvent  (POD: t_separation_s,
#       initial_delta_v_body_m_s, mass_kg, cd_a_m2,
#       recontact_threshold_m, max_track_duration_s)
#   * m13_py.recontact.SeparatedBodyDynamics   (read-only — Simulator
#       owns the lifecycle; exposes cpa_distance_m, cpa_time_s,
#       recontact_warning, separated_body_position_m,
#       separated_body_velocity_m_s, is_active(), initialized)
# Consumer: ``py_glue/m13_py/server/recontact_resolver.py::
# apply_recontact_to_simulator`` translates a Pydantic
# ``_FaultRecontactTracking`` into a populated
# ``RecontactTrackingEvent`` and hands it to
# ``Simulator.set_recontact_tracking_event`` (which auto-captures the
# current upper-stage world state as the separation-time reference,
# Rule #41 quantity handoff).
recontact = _native.recontact
# J-FAULT.4.2 (Phase 4 D.2, 2026-06-07) — Plume impingement submodule.
# PERMANENT post-separation physics (sibling of fin_loss + pogo + recontact).
# CATEGORY: flight_essential in core_cpp/src/dynamics/plume_impingement_model.cpp.
# Exposes:
#   * m13_py.plume.PlumeImpingementEvent  (POD: t_ignition_s, t_end_s,
#       plume_half_angle_deg, plume_origin_offset_m,
#       thermal_flux_at_1m_W_m2, dynamic_pressure_at_1m_Pa,
#       booster_exposed_area_m2, booster_thermal_limit_W_m2)
#   * m13_py.plume.PlumeImpingementModel   (read-only — Simulator
#       owns the lifecycle; exposes is_active(), separated_body_in_plume,
#       current_thermal_flux_W_m2, current_dynamic_pressure_Pa,
#       cumulative_heat_load_J_m2, thermal_limit_exceeded,
#       plume_force_on_body_N)
# Consumer: ``py_glue/m13_py/server/plume_resolver.py::
# apply_plume_to_simulator`` translates a Pydantic
# ``_FaultPlumeImpingement`` into a populated
# ``PlumeImpingementEvent`` and hands it to
# ``Simulator.set_plume_impingement_event`` (which auto-captures the
# current upper-stage world position as the design-time nozzle
# position, Rule #41 quantity handoff).
plume = _native.plume
# J-FAULT.4.3 (Phase 4 D.3, 2026-06-07) — Tumble dynamics submodule.
# Permanent post-separation rigid-body angular dynamics — linear damping
# ODE + Hamilton quaternion kinematics. Exposes TumbleEvent (operator-
# authored POD: t_start_s + initial_angular_rate_rad_s + damping +
# mass + diagonal inertia) + TumbleModel (read-only accessors for
# tests + telemetry: angular_rate_rad_s + orientation + started).
# SIBLING of fin_loss + pogo + recontact + plume (permanent flight_
# essential physics, NOT a transient injector). Rule #41 quantity
# handoff: separation event → tumble onset + initial angular rate.
tumble = _native.tumble

# J-FAULT.5 — Phase 5 (D.4-D.7) separation fault injection.
# 4 transient injectors (design_only, NOT permanent physics like the
# Phase 4 D.1-D.3 trio above) that pathologise a multi-stage rocket's
# separation events:
#   * m13_py.separation_faults.AsymmetricSeparationFault  (D.4 POD:
#       t_start_s, delta_omega_body_{x,y,z}_rad_s — operator-
#       authored angular kick at the next successful separation)
#   * m13_py.separation_faults.BoltFailureFault           (D.5 POD)
#   * m13_py.separation_faults.FairingFailureFault        (D.6 POD)
#   * m13_py.separation_faults.DropTankFailureFault       (D.7 POD)
#   * m13_py.separation_faults.SeparationFaultConfig      (bundle —
#       all 4 fields Optional; .any() short-circuits the no-fault
#       hot path for Rule #20 bit-exact baseline)
#   * m13_py.separation_faults.SeparationFaultManager     (read-only
#       — Simulator owns the lifecycle via set_separation_fault_config)
# Consumer: ``py_glue/m13_py/server/separation_resolver.py::
# apply_separation_to_simulator`` translates a Pydantic
# ``_FaultsHolder.separation`` (carrying _FaultAsymmetricSeparation +
# _FaultBoltFailure + _FaultFairingFailure + _FaultDropTankFailure)
# into a ``SeparationFaultConfig`` and pushes it through
# ``Simulator.set_separation_fault_config``.
separation_faults = _native.separation_faults

# J-FAULT.9 (Phase 9, 2026-06-07) — FCS computer fault injection.
#   * m13_py.fcs_faults.WatchdogTimeoutFault       (H.1 POD)
#   * m13_py.fcs_faults.MathNanFault               (H.2 POD + NanTarget enum)
#   * m13_py.fcs_faults.StackOverflowFault         (H.3 POD + StackOverflowTarget enum)
#   * m13_py.fcs_faults.WcetViolationFault         (H.4 POD + WcetMode enum)
#   * m13_py.fcs_faults.FcsFaultConfig             (bundle)
#   * m13_py.fcs_faults.FcsFaultManager            (read-only)
# Memory ECC error was removed permanently 2026-06-19 (host sim cannot
# model STM32H7 ECC). Consumer: py_glue/m13_py/server/fcs_resolver.py.
fcs_faults = _native.fcs_faults

# J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault injection.
#   * m13_py.comms_faults.CanBusDropFault          (F.1 POD)
#   * m13_py.comms_faults.UartCorruptionFault      (F.2 POD)
#   * m13_py.comms_faults.TelemetryLossFault       (F.3 POD + TelemetryChannel enum)
#   * m13_py.comms_faults.GpsSpoofingFault         (F.4 POD)
#   * m13_py.comms_faults.GpsJammingFault          (F.5 POD)
#   * m13_py.comms_faults.CommsFaultConfig         (bundle — Optional fields)
#   * m13_py.comms_faults.CommsFaultManager        (read-only — Simulator
#       owns the lifecycle via set_comms_fault_config; exposes
#       is_can_bus_down / is_telemetry_down / is_gps_jammed + the seed
#       accessor for diagnostics)
# Callsite wiring (CAN drivers + WS relay + nav GPS update) is wider
# sweep — see MOCK_DEBT::comms-* entries (5 entries).
# Consumer: py_glue/m13_py/server/comms_resolver.py.
comms_faults = _native.comms_faults

# J-FAULT.8 (Phase 8, 2026-06-07) — Power fault injection.
#   * m13_py.power_faults.BatterySagFault          (G.1 POD — linear
#       LiPo discharge, subsumes battery_cell_failure via cells_failed)
#   * m13_py.power_faults.BusUndervoltageFault     (G.2 POD)
#   * m13_py.power_faults.PowerSurgeFault          (G.3 POD)
#   * m13_py.power_faults.PowerFaultConfig         (bundle)
#   * m13_py.power_faults.PowerFaultManager        (read-only — exposes
#       bus_voltage_V + is_brownout(threshold_V) + nominal_bus_voltage_V
#       + set_nominal_bus_voltage_V for the wider-sweep SimInaSource
#       HAL hook — MOCK_DEBT::power-fault-fcs-brownout-wire-pending)
# Zero RNG by design (deterministic dispatch — Rule #20).
# Consumer: py_glue/m13_py/server/power_resolver.py.
power_faults = _native.power_faults

# J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault injection.
#   * m13_py.environment_faults.WindGustFault       (I.1 POD — additive
#       NED-frame wind step at t_start_s for duration_s)
#   * m13_py.environment_faults.ThermalLayerFault   (I.2 POD — density
#       multiplier step above transition_altitude_m)
#   * m13_py.environment_faults.EmiInterferenceFault (I.3 POD +
#       SensorChannel enum: Imu/Gps/Mag/Baro/Pitot/All)
#   * m13_py.environment_faults.SolarFlareFault     (I.4 POD — sustained
#       severity scalar in [0,1] for duration_s)
#   * m13_py.environment_faults.EnvironmentFaultConfig (bundle)
#   * m13_py.environment_faults.EnvironmentFaultManager (read-only —
#       exposes density_multiplier(t, alt) + is_sensor_jammed(t, ch) +
#       is_solar_event_active(t) + solar_severity(t) accessors for the
#       wider-sweep aero + atmo + sensor noise consumers. The wind
#       perturbation NED vector is consumed via the manager's internal
#       state — wider sweep wires it into AerodynamicsModel's wind input).
# Zero RNG by design (Rule #20). All 4 injectors are deterministic
# atmospheric perturbations. Callsite wiring deferred — see
# MOCK_DEBT::env-fault-* entries (6 entries).
# Consumer: py_glue/m13_py/server/environment_resolver.py.
environment_faults = _native.environment_faults

__version__ = getattr(_native, "__version__", "0.0.0")
__all__ = ["math", "geodesy", "gravity", "atmosphere", "propulsion",
           "actuator", "mass_properties", "aerodynamics", "fleet", "flight_phase",
           "thermal", "structural", "rcs",
           "liquid_engine", "hybrid_engine", "spin",
           "high_mach_aero", "ablation", "seeker",
           "eom", "gnc", "sim", "design", "nav", "calibration",
           "templates", "io", "constants", "algorithms",
           "launchers", "bridge", "estimator",
           "airbreath", "ramjet", "scramjet", "fin_loss", "pogo",
           "engine", "recontact", "plume", "tumble", "separation_faults",
           "fcs_faults", "comms_faults", "power_faults", "environment_faults",
           "__version__"]
