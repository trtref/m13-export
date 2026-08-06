"""J-R3.6.7 — Cold-gas RCS spec builder + run-summary extractor.

The C++ ``ColdGasRcsModel`` (R3.6.5, ``core_cpp/include/jihad/
dynamics/cold_gas_rcs.hpp``) is stateful: every ``step(command, dt)``
depletes propellant + updates the body-frame force / moment / firing
counters. The Simulator (extended in J-R3.6.7) attaches the model
via ``Simulator.attach_rcs_model`` and steps it ONCE per simulator
tick, caching the resulting force/moment for the RK4 stages.

This factory is the bridge between the wizard's JSON payload (Pydantic
``RcsOverride`` + ``RcsThrusterSpec``) and the C++ classes:

* ``build_rcs_thrusters([...])`` → ``std::vector<RcsThrusterSpec>``
  ready to construct ``ColdGasRcsModel``.
* ``build_rcs_config(...)`` → ``RcsConfig``.
* ``build_rcs_model(...)`` → constructed + un-initialised model
  (the Simulator's ``attach_rcs_model`` will call ``initialize``).
* ``extract_rcs_summary(model, initial_propellant_kg)`` → frozen
  dataclass summary the FastAPI layer wraps into ``RcsReport``.

Unlike ``seeker_factory.simulate_seeker_trace``, RCS is **live-
attached** to the Simulator (not post-run). The wiring lives in
``app.py::run_sim`` + the new ``Simulator::attach_rcs_model`` C++
method.

@req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RCS-WIRE-003
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import m13_py


# ---------------------------------------------------------------------------
# Constants — used by the validators + tests
# ---------------------------------------------------------------------------
RCS_VERDICTS: Tuple[str, ...] = ("Nominal", "Warning", "Depleted")
MIN_THRUSTERS = 1
MAX_THRUSTERS = 32  # tactical missiles + sounding rockets stay well under this


# ---------------------------------------------------------------------------
# RcsRunSummary — what /api/runs surfaces as RunResponse.rcs
# ---------------------------------------------------------------------------
@dataclass
class RcsRunSummary:
    """Aggregated per-run cold-gas RCS performance summary."""

    n_thrusters: int                            # equal to len(firing_counts)
    firing_counts: List[int]                    # per-thruster total firings
    total_firings: int                          # sum across all thrusters
    initial_propellant_kg: float                # echo of attach value
    final_propellant_kg: float                  # remaining at end of run
    propellant_consumed_kg: float               # initial - final
    propellant_fraction_remaining: float        # 0..1
    final_tank_pressure_Pa: float
    initial_tank_pressure_Pa: float             # config.regulator_pressure_Pa
    tank_pressure_ratio: float                  # final / initial (0..1)
    cumulative_impulse_Ns: float                # ∫|F| dt over the run
    verdict: str                                # "Nominal" | "Warning" | "Depleted"
    most_active_thruster: int                   # argmax firing_counts (or -1)
    thruster_utilization: List[float]           # firing_counts[i] / max_counts
    final_force_magnitude_N: float              # |last_force_body_N|
    final_moment_magnitude_Nm: float            # |last_moment_body_Nm|


# ---------------------------------------------------------------------------
# Builders — Pydantic dict-shape → C++ struct
# ---------------------------------------------------------------------------
def build_rcs_thrusters(thruster_specs: List[Dict]) -> List:
    """Translate a list of Pydantic-shaped thruster dicts into
    ``RcsThrusterSpec`` C++ objects."""

    if not (MIN_THRUSTERS <= len(thruster_specs) <= MAX_THRUSTERS):
        raise ValueError(
            "build_rcs_thrusters: thruster count must be in "
            f"[{MIN_THRUSTERS}, {MAX_THRUSTERS}]; got {len(thruster_specs)}"
        )
    out = []
    for i, t in enumerate(thruster_specs):
        spec = m13_py.rcs.RcsThrusterSpec()
        spec.name = t.get("name", f"thruster_{i}")
        # Normalise direction in Python so the C++ model receives a
        # unit vector even if the wizard sent a non-normalised one.
        dx, dy, dz = (float(x) for x in t["direction_body"])
        norm = math.sqrt(dx * dx + dy * dy + dz * dz)
        if not (norm > 1e-9):
            raise ValueError(
                f"thruster_{i}: direction_body must be non-zero"
            )
        spec.direction_body = [dx / norm, dy / norm, dz / norm]
        spec.position_body = list(t["position_body"])
        spec.nominal_thrust_N = float(t["nominal_thrust_N"])
        spec.specific_impulse_s = float(t["specific_impulse_s"])
        spec.min_pulse_width_s = float(t.get("min_pulse_width_s", 0.020))
        spec.impulse_bit_Ns = float(t.get("impulse_bit_Ns", 0.05))
        if not (spec.nominal_thrust_N > 0):
            raise ValueError(
                f"thruster_{i}: nominal_thrust_N must be > 0"
            )
        if not (spec.specific_impulse_s > 0):
            raise ValueError(
                f"thruster_{i}: specific_impulse_s must be > 0"
            )
        out.append(spec)
    return out


def build_rcs_config(
    *,
    tank_volume_m3: float = 0.0030,
    tank_temperature_K: float = 293.15,
    regulator_pressure_Pa: float = 2.0e6,
    shutoff_pressure_Pa: float = 0.5e6,
    gamma_adiabatic: float = 1.0,
):
    """Build an ``RcsConfig`` from kwargs (Pydantic invariants
    repeated here so direct-Python callers fail the same way)."""
    if not (tank_volume_m3 > 0):
        raise ValueError("build_rcs_config: tank_volume_m3 must be > 0")
    if not (tank_temperature_K > 0):
        raise ValueError("build_rcs_config: tank_temperature_K must be > 0")
    if not (regulator_pressure_Pa > shutoff_pressure_Pa):
        raise ValueError(
            "build_rcs_config: regulator_pressure_Pa must exceed "
            "shutoff_pressure_Pa"
        )
    if not (shutoff_pressure_Pa >= 0):
        raise ValueError(
            "build_rcs_config: shutoff_pressure_Pa must be >= 0"
        )
    if not (1.0 <= gamma_adiabatic <= 1.67):
        raise ValueError(
            "build_rcs_config: gamma_adiabatic must be in [1.0, 1.67]"
        )

    config = m13_py.rcs.RcsConfig()
    config.tank_volume_m3 = tank_volume_m3
    config.tank_temperature_K = tank_temperature_K
    config.regulator_pressure_Pa = regulator_pressure_Pa
    config.shutoff_pressure_Pa = shutoff_pressure_Pa
    config.gamma_adiabatic = gamma_adiabatic
    return config


def build_rcs_model(thrusters_pydantic: List[Dict], config_kwargs: Dict):
    """Convenience: build thrusters + config + return a constructed
    ``ColdGasRcsModel`` (NOT yet initialized — ``Simulator.attach_rcs_model``
    will call ``initialize`` with the operator-supplied propellant mass)."""

    thrusters = build_rcs_thrusters(thrusters_pydantic)
    config = build_rcs_config(**config_kwargs)
    return m13_py.rcs.ColdGasRcsModel(thrusters, config)


# ---------------------------------------------------------------------------
# Verdict + summary extraction
# ---------------------------------------------------------------------------
def _verdict_to_str(verdict_enum) -> str:
    text = str(verdict_enum)
    if "." in text:
        return text.split(".", 1)[1]
    for name in RCS_VERDICTS:
        if getattr(m13_py.rcs.RcsVerdict, name) == verdict_enum:
            return name
    return text


def extract_rcs_summary(
    model, initial_propellant_kg: float, initial_pressure_Pa: float,
) -> RcsRunSummary:
    """Build a ``RcsRunSummary`` from the model's terminal state.

    Called AFTER ``sim.run()`` completes. The model state at this
    point reflects every firing pulse the allocator latched in via
    ``Simulator::set_rcs_command``.
    """

    state = model.state
    firing_counts: List[int] = [int(c) for c in state.firing_counts]
    total_firings = sum(firing_counts)
    n_thrusters = len(firing_counts)

    final_mass = float(state.propellant_mass_kg)
    consumed = max(0.0, initial_propellant_kg - final_mass)
    frac_remaining = (
        final_mass / initial_propellant_kg
        if initial_propellant_kg > 0 else 0.0
    )
    frac_remaining = max(0.0, min(1.0, frac_remaining))

    final_pressure = float(state.tank_pressure_Pa)
    pressure_ratio = (
        final_pressure / initial_pressure_Pa
        if initial_pressure_Pa > 0 else 0.0
    )
    pressure_ratio = max(0.0, min(1.0, pressure_ratio))

    # Most-active + per-thruster utilization.
    if total_firings > 0:
        max_count = max(firing_counts)
        most_active = firing_counts.index(max_count)
        utilization = [
            float(c) / max_count if max_count > 0 else 0.0
            for c in firing_counts
        ]
    else:
        most_active = -1
        utilization = [0.0] * n_thrusters

    # Final force / moment magnitudes (last tick).
    fx, fy, fz = (float(x) for x in state.last_force_body_N)
    final_force_mag = math.sqrt(fx * fx + fy * fy + fz * fz)
    mx, my, mz = (float(x) for x in state.last_moment_body_Nm)
    final_moment_mag = math.sqrt(mx * mx + my * my + mz * mz)

    verdict_str = _verdict_to_str(model.pressure_verdict())

    return RcsRunSummary(
        n_thrusters=n_thrusters,
        firing_counts=firing_counts,
        total_firings=total_firings,
        initial_propellant_kg=float(initial_propellant_kg),
        final_propellant_kg=final_mass,
        propellant_consumed_kg=consumed,
        propellant_fraction_remaining=frac_remaining,
        final_tank_pressure_Pa=final_pressure,
        initial_tank_pressure_Pa=float(initial_pressure_Pa),
        tank_pressure_ratio=pressure_ratio,
        cumulative_impulse_Ns=float(state.cumulative_impulse_Ns),
        verdict=verdict_str,
        most_active_thruster=most_active,
        thruster_utilization=utilization,
        final_force_magnitude_N=final_force_mag,
        final_moment_magnitude_Nm=final_moment_mag,
    )
