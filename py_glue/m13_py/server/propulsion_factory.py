"""J-R3.7.4 — Pre-baked-thrust-curve factory for liquid / hybrid / ramjet engines.

Bridges the gap between R3.7.1 / R3.7.2 / R10.1 (real `LiquidEngine` +
`HybridEngine` + `RamjetEngine` C++ classes, fully tested, fully bound) and
R3.7.4 (Simulator main loop integration). The host-side `Simulator` consumes
`PropulsionModel(time, thrust, mass_flow)` curves; this module runs the real
engine `.step()` / free-function loop offline under a programmed input profile
and returns the resulting curve, ready to feed `PropulsionModel`.

Honest scope (the lesson R3.7.5 wrote into its own header):

  * Pre-bake means the throttle / oxidizer-flow profile is fixed before
    the trajectory starts. Real-time GNC throttle control would require
    a `Simulator` ABI change (different propulsion source object) and
    a DAL-A reviewer (it's flight-critical authority). That work stays
    blocked under R2 Hardware-First, separately.
  * The pre-bake DOES exercise:
        - LiquidEngine: throttle slew, pump-spool first-order lag,
          ambient-pressure linear interpolation, depletion gating.
        - HybridEngine: Marxman regression rate, port-radius growth,
          2-D (O/F, ambient) Isp interpolation, mass conservation.
    Every per-tick number flowing into the Simulator is the engine's
    own output, not a synthetic curve.
  * Altitude correction. The engine `.step()` is driven at fixed sea-
    level ambient so the recorded curve is the SL thrust history. The
    factory derives a nozzle exit area from the spec's vac/SL nominal
    thrust split: ``A_exit = (F_vac - F_SL) / P_SL``. The Simulator's
    `PropulsionModel.get_thrust(t, ambient)` then applies
    ``F_alt = F_SL(t) + (P_SL - P_amb) * A_exit`` — i.e. SL at the pad,
    F_vac at vacuum, smooth between. Matches the textbook convention.

@req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-PROP-THROTTLE-001 SR-LE-* SR-HE-*
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import m13_py

# ---------------------------------------------------------------------------
# Constants — match liquid_engine.cpp / hybrid_engine.cpp
# ---------------------------------------------------------------------------
G0 = 9.80665
P_SL = 101325.0


# ---------------------------------------------------------------------------
# Summaries — JSON-serializable burn telemetry returned alongside the curve
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LiquidBurnSummary:
    burn_time_s: float
    total_impulse_Ns: float
    avg_thrust_sl_N: float
    avg_isp_s: float
    propellant_consumed_kg: float
    final_propellant_kg: float
    nominal_thrust_sl_N: float
    nominal_thrust_vac_N: float
    nozzle_exit_area_m2: float
    reached_steady_state: bool
    # J-R3.7.4-THROTTLE — profile-aware telemetry (only meaningful when
    # the pre-bake was driven by a `LiquidThrottleProfile`; scalar
    # path leaves these at their defaults so legacy callers stay
    # bit-exact-comparable to pre-throttle-path summaries).
    used_throttle_profile: bool = False
    profile_waypoints: int = 0
    min_throttle_commanded: float = 0.0
    max_throttle_commanded: float = 0.0
    cutoff_below_min_throttle_count: int = 0


@dataclass(frozen=True)
class HybridBurnSummary:
    burn_time_s: float
    total_impulse_Ns: float
    avg_thrust_sl_N: float
    avg_isp_s: float
    fuel_consumed_kg: float
    oxidizer_consumed_kg: float
    final_port_radius_m: float
    initial_port_radius_m: float
    grain_outer_radius_m: float
    nozzle_exit_area_m2: float
    burned_to_grain_outer: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _exit_area_for_pressure_thrust(
    thrust_sl_N: float, thrust_vac_N: float, p_sl_Pa: float = P_SL
) -> float:
    """Derive nozzle exit area from the SL/vacuum thrust split.

    From the textbook altitude-correction model
    ``F(P_amb) = F_SL + (P_SL - P_amb) * A_exit`` (with ``F_SL`` recorded
    at sea level), setting ``F(0) = F_vac`` gives
    ``A_exit = (F_vac - F_SL) / P_SL``. We clamp at zero to stay physical
    when callers give us ``F_vac == F_SL`` (no altitude scaling).
    """
    if thrust_vac_N < thrust_sl_N or p_sl_Pa <= 0.0:
        return 0.0
    return max(0.0, (thrust_vac_N - thrust_sl_N) / p_sl_Pa)


# ---------------------------------------------------------------------------
# Throttle profile sampler (J-R3.7.4-THROTTLE)
# ---------------------------------------------------------------------------
class _ThrottleSampler:
    """Per-tick throttle lookup for the pre-bake loop.

    Holds a parallel ``(time_s, throttle)`` pair plus the interpolation
    policy from :class:`LiquidThrottleProfile`. ``value_at(t)`` is the
    only hot-path method; everything else is one-time validation.

    Design notes:
      * Out-of-range ``t`` clamps to the first/last waypoint. The
        Pydantic schema's docstring documents this explicitly so
        clients can request a hard cutoff by appending a trailing
        ``(t_end, 0.0)`` waypoint.
      * ZOH searches with bisect for O(log N) per tick; small profiles
        (≤ 16 waypoints, the realistic case for mission-file commands)
        amortise to near-O(1). Linear interp adds one fma per tick.
      * The sampler is stateless across `value_at` calls — the
        pre-bake loop drives ``t = k·dt`` monotonically but we don't
        rely on that order. Tests can sample non-monotonically.

    @req SR-PROP-THROTTLE-001
    """

    __slots__ = ("_time", "_throttle", "_linear", "_n")

    def __init__(
        self,
        time_s: Sequence[float],
        throttle: Sequence[float],
        interp: str = "zoh",
    ) -> None:
        if len(time_s) != len(throttle):
            raise ValueError(
                "ThrottleSampler: time_s and throttle must be same length "
                f"(got {len(time_s)} vs {len(throttle)})"
            )
        if len(time_s) < 2:
            raise ValueError("ThrottleSampler: need ≥ 2 waypoints")
        if interp not in ("zoh", "linear"):
            raise ValueError(
                f"ThrottleSampler: interp must be 'zoh' or 'linear', "
                f"got {interp!r}"
            )
        # Defensive copy — caller can mutate the input lists without
        # affecting us. Tests rely on this for parameterised cases.
        self._time = list(map(float, time_s))
        self._throttle = list(map(float, throttle))
        self._linear = (interp == "linear")
        self._n = len(self._time)

    def value_at(self, t: float) -> float:
        """Return the commanded throttle at time `t` (clamped at edges)."""
        # Edge cases — clamp.
        if t <= self._time[0]:
            return self._throttle[0]
        if t >= self._time[-1]:
            return self._throttle[-1]
        # Find right-hand index via bisect (Python's `bisect_right`
        # equivalent — small N, manual loop is faster than the import
        # for the realistic case of ≤ 16 waypoints).
        lo, hi = 0, self._n - 1
        while lo < hi - 1:
            mid = (lo + hi) // 2
            if self._time[mid] <= t:
                lo = mid
            else:
                hi = mid
        # `lo` is the largest index with self._time[lo] <= t.
        if not self._linear:
            return self._throttle[lo]
        # Linear interpolation between (time[lo], throttle[lo]) and
        # (time[lo+1], throttle[lo+1]).
        t0 = self._time[lo]
        t1 = self._time[lo + 1]
        y0 = self._throttle[lo]
        y1 = self._throttle[lo + 1]
        # t1 > t0 invariant guaranteed by Pydantic monotonicity check.
        alpha = (t - t0) / (t1 - t0)
        return y0 + alpha * (y1 - y0)


# ---------------------------------------------------------------------------
# Liquid engine pre-bake
# ---------------------------------------------------------------------------
def simulate_liquid_burn(
    spec: "m13_py.liquid_engine.LiquidEngineSpec",
    propellant_mass_kg: float,
    *,
    throttle_command: float = 1.0,
    throttle_profile: Optional[_ThrottleSampler] = None,
    dt: float = 0.01,
    max_duration_s: float = 600.0,
) -> Tuple[List[float], List[float], List[float], LiquidBurnSummary]:
    """Run a LiquidEngine through full-depletion under a throttle policy.

    Returns ``(time_data, thrust_sl_data, mass_flow_data, summary)`` —
    arrays sized for ``PropulsionModel(time_data, thrust_data,
    mass_flow_data, …)``. Ambient pressure is held at sea level for the
    bake; the caller derives ``nozzle_exit_area`` from
    ``summary.nozzle_exit_area_m2`` so the Simulator scales thrust with
    altitude per the standard convention.

    Throttle policy:
      * ``throttle_profile is None`` (default) — the scalar
        ``throttle_command`` is held constant across the burn. This is
        the legacy R3.7.4 path; results are bit-exact-comparable to
        pre-J-R3.7.4-THROTTLE callers.
      * ``throttle_profile`` is a :class:`_ThrottleSampler` — the
        profile is sampled at each tick (``t = k·dt``) and pushed into
        ``LiquidEngineInputs.throttle_command``. The engine's slew
        limiter, pump-spool lag, and ``min_throttle`` cutoff all stay
        in effect — the profile commands what we *want*, the engine
        decides what it can *deliver*. The scalar ``throttle_command``
        argument is ignored in this mode.

    The engine clamps the commanded throttle to ``[0,1]`` internally;
    below ``spec.min_throttle`` the engine cuts off (no-thrust gate).
    The function step-loops until either the propellant depletes or
    ``max_duration_s`` is reached.

    @req SR-PROP-THROTTLE-001
    """
    if propellant_mass_kg <= 0.0:
        raise ValueError("simulate_liquid_burn: propellant_mass_kg must be > 0")
    if dt <= 0.0:
        raise ValueError("simulate_liquid_burn: dt must be > 0")
    if max_duration_s <= 0.0:
        raise ValueError("simulate_liquid_burn: max_duration_s must be > 0")

    engine = m13_py.liquid_engine.LiquidEngine(spec)
    engine.load_propellant(propellant_mass_kg)
    engine.arm()

    inputs = m13_py.liquid_engine.LiquidEngineInputs()
    inputs.ambient_pressure_Pa = P_SL

    # Initial commanded throttle — scalar path uses the legacy `throttle_command`
    # arg; profile path samples at t=0 (which is anchored in the schema).
    if throttle_profile is None:
        scalar_throttle = max(0.0, min(1.0, throttle_command))
        inputs.throttle_command = scalar_throttle
        target_throttle_for_steady_state = scalar_throttle
    else:
        inputs.throttle_command = throttle_profile.value_at(0.0)
        # When driven by a profile, "steady state" is not a meaningful
        # global concept — the operator *wants* the throttle to move.
        # We mark steady_state=True up-front so the summary doesn't
        # mislead operators into thinking a profile-driven burn never
        # reached steady-state. Per-tick min_throttle cutoffs are
        # surfaced separately via `cutoff_below_min_throttle_count`.
        target_throttle_for_steady_state = 0.0

    time_data: List[float] = []
    thrust_data: List[float] = []
    mflow_data: List[float] = []

    # Anchor at t=0 with thrust=0 so the Simulator sees a clean ignition
    # ramp (the engine state pre-step is "armed but not yet running").
    time_data.append(0.0)
    thrust_data.append(0.0)
    mflow_data.append(0.0)

    t = 0.0
    reached_steady_state = (throttle_profile is not None)
    nominal_thrust_sl = spec.nominal_thrust_sl_N
    min_throttle_cutoff_count = 0
    min_throttle_commanded = inputs.throttle_command
    max_throttle_commanded = inputs.throttle_command

    while t < max_duration_s:
        # Profile path: refresh commanded throttle BEFORE stepping so
        # the engine sees the right setpoint for this tick.
        if throttle_profile is not None:
            cmd = throttle_profile.value_at(t)
            inputs.throttle_command = cmd
            if cmd > 0.0 and cmd < spec.min_throttle:
                # Below min_throttle the engine should cut. Count it
                # so the summary can surface how often the profile
                # asked for an unsustainable setpoint.
                min_throttle_cutoff_count += 1
            if cmd < min_throttle_commanded:
                min_throttle_commanded = cmd
            if cmd > max_throttle_commanded:
                max_throttle_commanded = cmd

        state = engine.step(inputs, dt)
        t += dt
        time_data.append(t)
        thrust_data.append(float(state.thrust_N))
        mflow_data.append(float(state.mass_flow_kg_s))
        if (
            throttle_profile is None
            and not reached_steady_state
            and state.throttle_actual >= 0.95 * target_throttle_for_steady_state
        ):
            reached_steady_state = True
        # Stop once propellant is fully drained AND the engine reports off.
        if state.propellant_mass_kg <= 0.0 and not state.is_running:
            # Append a final zero anchor so PropulsionModel.find_burn_time
            # has an unambiguous cliff.
            time_data.append(t + dt)
            thrust_data.append(0.0)
            mflow_data.append(0.0)
            break

    # Per-tick area underneath thrust(t) — total impulse.
    total_impulse = sum(
        0.5 * (thrust_data[i] + thrust_data[i + 1]) * (time_data[i + 1] - time_data[i])
        for i in range(len(thrust_data) - 1)
    )
    propellant_consumed = sum(
        0.5 * (mflow_data[i] + mflow_data[i + 1]) * (time_data[i + 1] - time_data[i])
        for i in range(len(mflow_data) - 1)
    )
    final_propellant = max(0.0, propellant_mass_kg - propellant_consumed)
    # Effective burn time: span between first and last samples with > 1 N.
    nonzero = [i for i, T in enumerate(thrust_data) if T > 1.0]
    if nonzero:
        burn_time = time_data[nonzero[-1]] - time_data[nonzero[0]]
    else:
        burn_time = 0.0
    avg_thrust = total_impulse / burn_time if burn_time > 0 else 0.0
    avg_isp = (
        total_impulse / (propellant_consumed * G0)
        if propellant_consumed > 0
        else 0.0
    )

    summary = LiquidBurnSummary(
        burn_time_s=burn_time,
        total_impulse_Ns=total_impulse,
        avg_thrust_sl_N=avg_thrust,
        avg_isp_s=avg_isp,
        propellant_consumed_kg=propellant_consumed,
        final_propellant_kg=final_propellant,
        nominal_thrust_sl_N=nominal_thrust_sl,
        nominal_thrust_vac_N=spec.nominal_thrust_vac_N,
        nozzle_exit_area_m2=_exit_area_for_pressure_thrust(
            nominal_thrust_sl, spec.nominal_thrust_vac_N
        ),
        reached_steady_state=reached_steady_state,
        used_throttle_profile=(throttle_profile is not None),
        profile_waypoints=(
            throttle_profile._n if throttle_profile is not None else 0
        ),
        min_throttle_commanded=(
            min_throttle_commanded if throttle_profile is not None else 0.0
        ),
        max_throttle_commanded=(
            max_throttle_commanded if throttle_profile is not None else 0.0
        ),
        cutoff_below_min_throttle_count=min_throttle_cutoff_count,
    )
    return time_data, thrust_data, mflow_data, summary


# ---------------------------------------------------------------------------
# Hybrid engine pre-bake
# ---------------------------------------------------------------------------
def simulate_hybrid_burn(
    spec: "m13_py.hybrid_engine.HybridEngineSpec",
    oxidizer_mass_kg: float,
    *,
    oxidizer_flow_command_kg_s: Optional[float] = None,
    dt: float = 0.01,
    max_duration_s: float = 600.0,
) -> Tuple[List[float], List[float], List[float], HybridBurnSummary]:
    """Run a HybridEngine through full-depletion at constant ox flow.

    Default ``oxidizer_flow_command_kg_s = spec.max_ox_flow_kg_s`` — i.e.
    full throttle. The engine internally rolls in the Marxman regression
    rate so the recorded curve naturally accelerates as the grain port
    opens, then cuts off when either the oxidizer tank empties or the
    grain burns through to the outer radius (whichever first).

    Ambient is held at sea level for the bake; the caller derives a
    nozzle exit area from the engine's SL/vac design Isp ratio so the
    Simulator applies altitude correction in lockstep with the SL bake.
    """
    if oxidizer_mass_kg <= 0.0:
        raise ValueError("simulate_hybrid_burn: oxidizer_mass_kg must be > 0")
    if dt <= 0.0:
        raise ValueError("simulate_hybrid_burn: dt must be > 0")
    if max_duration_s <= 0.0:
        raise ValueError("simulate_hybrid_burn: max_duration_s must be > 0")

    if oxidizer_flow_command_kg_s is None:
        oxidizer_flow_command_kg_s = spec.max_ox_flow_kg_s

    engine = m13_py.hybrid_engine.HybridEngine(spec)
    engine.load_propellant(oxidizer_mass_kg)
    engine.arm()

    initial_fuel = m13_py.hybrid_engine.initial_fuel_mass_kg(spec)

    inputs = m13_py.hybrid_engine.HybridEngineInputs()
    inputs.oxidizer_flow_command_kg_s = max(
        0.0, min(spec.max_ox_flow_kg_s, oxidizer_flow_command_kg_s)
    )
    inputs.ambient_pressure_Pa = P_SL

    time_data: List[float] = [0.0]
    thrust_data: List[float] = [0.0]
    mflow_data: List[float] = [0.0]

    t = 0.0
    burned_to_outer = False
    while t < max_duration_s:
        state = engine.step(inputs, dt)
        t += dt
        time_data.append(t)
        # Total mass flow = ox + fuel; that's what the Simulator drains.
        thrust_data.append(float(state.thrust_N))
        mflow_data.append(
            float(state.oxidizer_flow_kg_s + state.fuel_flow_kg_s)
        )
        # Stop when either tank empty or grain burned through.
        if (
            state.oxidizer_mass_remaining_kg <= 0.0
            or state.fuel_mass_remaining_kg <= 0.0
            or state.port_radius_m >= spec.grain_outer_radius_m - 1e-9
        ):
            if state.port_radius_m >= spec.grain_outer_radius_m - 1e-9:
                burned_to_outer = True
            # Final zero anchor.
            time_data.append(t + dt)
            thrust_data.append(0.0)
            mflow_data.append(0.0)
            break

    total_impulse = sum(
        0.5 * (thrust_data[i] + thrust_data[i + 1]) * (time_data[i + 1] - time_data[i])
        for i in range(len(thrust_data) - 1)
    )
    propellant_consumed = sum(
        0.5 * (mflow_data[i] + mflow_data[i + 1]) * (time_data[i + 1] - time_data[i])
        for i in range(len(mflow_data) - 1)
    )
    # Read final remaining masses directly from the engine state (avoids
    # the small trapezoidal-vs-forward-Euler drift between bake + engine).
    final_state = engine.state
    fuel_consumed = max(0.0, initial_fuel - final_state.fuel_mass_remaining_kg)
    ox_consumed = max(0.0, oxidizer_mass_kg - final_state.oxidizer_mass_remaining_kg)
    nonzero = [i for i, T in enumerate(thrust_data) if T > 1.0]
    if nonzero:
        burn_time = time_data[nonzero[-1]] - time_data[nonzero[0]]
    else:
        burn_time = 0.0
    avg_thrust = total_impulse / burn_time if burn_time > 0 else 0.0
    avg_isp = (
        total_impulse / (propellant_consumed * G0)
        if propellant_consumed > 0
        else 0.0
    )

    # Nozzle exit area from the design SL/vac Isp ratio applied to the
    # design average thrust. We use the mass-flow-equivalent F_vac:
    # F_vac / F_sl = Isp_vac / Isp_sl (same mdot at design O/F).
    if spec.isp_sl_design_s > 0.0:
        f_vac_estimate = avg_thrust * (spec.isp_vac_design_s / spec.isp_sl_design_s)
    else:
        f_vac_estimate = avg_thrust
    exit_area = _exit_area_for_pressure_thrust(avg_thrust, f_vac_estimate)

    summary = HybridBurnSummary(
        burn_time_s=burn_time,
        total_impulse_Ns=total_impulse,
        avg_thrust_sl_N=avg_thrust,
        avg_isp_s=avg_isp,
        fuel_consumed_kg=fuel_consumed,
        oxidizer_consumed_kg=ox_consumed,
        final_port_radius_m=float(final_state.port_radius_m),
        initial_port_radius_m=spec.initial_port_radius_m,
        grain_outer_radius_m=spec.grain_outer_radius_m,
        nozzle_exit_area_m2=exit_area,
        burned_to_grain_outer=burned_to_outer,
    )
    return time_data, thrust_data, mflow_data, summary


# ---------------------------------------------------------------------------
# Spec builders — translate Pydantic override DTOs into C++ spec objects
# ---------------------------------------------------------------------------
def build_liquid_spec(
    *,
    name: str,
    mode: str,
    nominal_thrust_sl_N: float,
    nominal_thrust_vac_N: float,
    isp_sl_s: float,
    isp_vac_s: float,
    min_throttle: float,
    max_throttle: float,
    throttle_rate_per_s: float,
    pump_spool_tau_s: float,
    mixture_ratio: float,
    nominal_chamber_pressure_Pa: float,
    throat_area_m2: float,
    thrust_coefficient_cf: float,
) -> "m13_py.liquid_engine.LiquidEngineSpec":
    """Construct a `LiquidEngineSpec` from a request-level DTO."""
    spec = m13_py.liquid_engine.LiquidEngineSpec()
    spec.name = name
    mode_map = {
        "pressure_fed": m13_py.liquid_engine.LiquidEngineMode.PressureFed,
        "pump_fed": m13_py.liquid_engine.LiquidEngineMode.PumpFed,
    }
    spec.mode = mode_map[mode]
    spec.nominal_thrust_sl_N = nominal_thrust_sl_N
    spec.nominal_thrust_vac_N = nominal_thrust_vac_N
    spec.isp_sl_s = isp_sl_s
    spec.isp_vac_s = isp_vac_s
    spec.min_throttle = min_throttle
    spec.max_throttle = max_throttle
    spec.throttle_rate_per_s = throttle_rate_per_s
    spec.pump_spool_tau_s = pump_spool_tau_s
    spec.mixture_ratio = mixture_ratio
    spec.nominal_chamber_pressure_Pa = nominal_chamber_pressure_Pa
    spec.throat_area_m2 = throat_area_m2
    spec.thrust_coefficient_cf = thrust_coefficient_cf
    spec.thermal_efficiency = 1.0
    return spec


def build_hybrid_spec(
    *,
    name: str,
    fuel_density_kg_m3: float,
    grain_outer_radius_m: float,
    grain_length_m: float,
    initial_port_radius_m: float,
    regression_a_m_s: float,
    regression_n: float,
    regression_m: float,
    isp_sl_lean_s: float,
    isp_sl_design_s: float,
    isp_sl_rich_s: float,
    isp_vac_lean_s: float,
    isp_vac_design_s: float,
    isp_vac_rich_s: float,
    of_lean: float,
    of_design: float,
    of_rich: float,
    max_ox_flow_kg_s: float,
) -> "m13_py.hybrid_engine.HybridEngineSpec":
    """Construct a `HybridEngineSpec` from a request-level DTO."""
    spec = m13_py.hybrid_engine.HybridEngineSpec()
    spec.name = name
    spec.fuel_density_kg_m3 = fuel_density_kg_m3
    spec.grain_outer_radius_m = grain_outer_radius_m
    spec.grain_length_m = grain_length_m
    spec.initial_port_radius_m = initial_port_radius_m
    spec.regression_a_m_s = regression_a_m_s
    spec.regression_n = regression_n
    spec.regression_m = regression_m
    spec.isp_sl_lean_s = isp_sl_lean_s
    spec.isp_sl_design_s = isp_sl_design_s
    spec.isp_sl_rich_s = isp_sl_rich_s
    spec.isp_vac_lean_s = isp_vac_lean_s
    spec.isp_vac_design_s = isp_vac_design_s
    spec.isp_vac_rich_s = isp_vac_rich_s
    spec.of_lean = of_lean
    spec.of_design = of_design
    spec.of_rich = of_rich
    spec.max_ox_flow_kg_s = max_ox_flow_kg_s
    spec.of_low_factor = 0.5
    spec.of_high_factor = 1.5
    return spec


# ---------------------------------------------------------------------------
# Ramjet engine summary + pre-bake (J-R10.1.2)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RamjetBurnSummary:
    burn_time_s: float
    total_impulse_Ns: float
    avg_thrust_N: float
    avg_isp_fuel_s: float
    fuel_consumed_kg: float
    final_fuel_remaining_kg: float
    design_mach: float
    design_altitude_m: float
    fuel_mass_total_kg: float
    final_verdict: str


def _isa_ambient(altitude_m: float) -> Tuple[float, float, float]:
    """ISA-1976 two-layer sampler → (T_K, P_Pa, rho_kg_m3).

    Troposphere (< 11 km): 6.5 K/km lapse + barometric power law.
    Stratosphere (≥ 11 km): isothermal T = 216.65 K, exponential P decay.
    """
    if altitude_m < 11000.0:
        T = 288.15 - 0.0065 * altitude_m
        P = 101325.0 * (T / 288.15) ** 5.2561
    else:
        T = 216.65
        P = 22632.0 * math.exp(-(altitude_m - 11000.0) / 6341.6)
    rho = P / (287.0 * T)
    return T, P, rho


def build_ramjet_spec(
    *,
    design_mach: float = 3.0,
    design_altitude_m: float = 15000.0,
    fuel_mass_total_kg: float = 50.0,
    throttle_min: float = 0.0,
    throttle_max: float = 1.0,
    capture_area_m2: float = 0.015,
    cone_half_angle_deg: float = 12.0,
    second_cone_half_angle_deg: float = 20.0,
    baseline_capture_efficiency: float = 0.95,
    aoa_critical_deg: float = 20.0,
    mach_loss_slope: float = 0.05,
    combustor_volume_m3: float = 0.01,
    combustor_area_m2: float = 0.02,
    fuel_heating_value_J_per_kg: float = 43.0e6,
    far_stoichiometric: float = 0.0683,
    combustor_efficiency: float = 0.95,
    throat_area_m2: float = 0.012,
    exit_area_m2: float = 0.025,
    expansion_efficiency: float = 0.97,
) -> "m13_py.ramjet.RamjetEngineSpec":
    """Construct a `RamjetEngineSpec` from a request-level DTO.

    Defaults reproduce the Meteor-class BVRAAM reference from the C++ test
    fixture (`make_meteor_like_spec` in test_ramjet_engine.cpp).
    """
    ab = m13_py.airbreath
    rj = m13_py.ramjet

    spec = rj.RamjetEngineSpec()

    inlet = ab.InletGeometry()
    inlet.kind = ab.InletKind.TwoShockCone
    inlet.capture_area_m2 = capture_area_m2
    inlet.cone_half_angle_rad = math.radians(cone_half_angle_deg)
    inlet.second_cone_half_angle_rad = math.radians(second_cone_half_angle_deg)
    inlet.design_mach = design_mach
    spec.inlet = inlet

    cap = ab.AirCaptureSpec()
    cap.capture_area_m2 = capture_area_m2
    cap.baseline_efficiency = baseline_capture_efficiency
    cap.aoa_loss_exponent = 1.0
    cap.aoa_critical_rad = math.radians(aoa_critical_deg)
    cap.mach_design = design_mach
    cap.mach_loss_slope = mach_loss_slope
    spec.air_capture = cap

    burn = ab.CombustorSpec()
    burn.mode = ab.CombustorMode.Subsonic
    burn.chamber_volume_m3 = combustor_volume_m3
    burn.chamber_area_m2 = combustor_area_m2
    burn.fuel_heating_value_J_per_kg = fuel_heating_value_J_per_kg
    burn.far_stoichiometric = far_stoichiometric
    burn.baseline_efficiency = combustor_efficiency
    spec.combustor = burn

    noz = ab.NozzleGeometry()
    noz.kind = ab.NozzleKind.FixedConvDiv
    noz.throat_area_m2 = throat_area_m2
    noz.exit_area_m2 = exit_area_m2
    noz.expansion_efficiency = expansion_efficiency
    spec.nozzle = noz

    spec.envelope = ab.envelope_for_ramjet()
    spec.design_mach = design_mach
    spec.design_altitude_m = design_altitude_m
    spec.fuel_mass_total_kg = fuel_mass_total_kg
    spec.throttle_min = throttle_min
    spec.throttle_max = throttle_max
    return spec


def simulate_ramjet_burn(
    spec: "m13_py.ramjet.RamjetEngineSpec",
    *,
    mach: float = 3.0,
    altitude_m: float = 15000.0,
    throttle: float = 0.7,
    alpha_rad: float = 0.0,
    beta_rad: float = 0.0,
    dt: float = 0.01,
    max_duration_s: float = 600.0,
) -> Tuple[List[float], List[float], List[float], RamjetBurnSummary]:
    """Run the ramjet free-function loop at a fixed flight condition.

    Holds Mach / altitude / throttle constant and steps until fuel
    depletes or ``max_duration_s`` is reached.  Returns ``(time_data,
    thrust_data, fuel_flow_data, summary)`` — arrays suitable for
    ``PropulsionModel``.

    Unlike liquid / hybrid engines the ramjet uses the pure-function API
    (``compute_ramjet_thrust`` + ``step_ramjet_state``), not a stateful
    engine object.  The atmospheric conditions are derived from an
    ISA-1976 two-layer model at the given altitude.
    """
    import math as _math

    rj = m13_py.ramjet

    if dt <= 0.0:
        raise ValueError("simulate_ramjet_burn: dt must be > 0")
    if max_duration_s <= 0.0:
        raise ValueError("simulate_ramjet_burn: max_duration_s must be > 0")

    rj.validate_ramjet_engine_spec(spec)

    T_K, P_Pa, rho = _isa_ambient(altitude_m)

    inputs = rj.RamjetEngineInputs()
    inputs.mach = mach
    inputs.altitude_m = altitude_m
    inputs.alpha_rad = alpha_rad
    inputs.beta_rad = beta_rad
    inputs.ambient_pressure_Pa = P_Pa
    inputs.ambient_temperature_K = T_K
    inputs.ambient_density_kg_m3 = rho
    inputs.throttle = throttle

    state = rj.RamjetEngineState()
    state.fuel_remaining_kg = spec.fuel_mass_total_kg
    state.accumulated_burn_time_s = 0.0

    time_data: List[float] = [0.0]
    thrust_data: List[float] = [0.0]
    fuelflow_data: List[float] = [0.0]

    t = 0.0
    last_verdict = "Idle"
    while t < max_duration_s:
        result = rj.compute_ramjet_thrust(spec, inputs)
        state = rj.step_ramjet_state(spec, state, result, dt)
        t += dt
        time_data.append(t)
        thrust_data.append(float(result.thrust_N))
        fuelflow_data.append(float(result.m_dot_fuel_kg_s))
        last_verdict = str(result.verdict).rsplit(".", 1)[-1]

        if state.fuel_remaining_kg <= 0.0:
            time_data.append(t + dt)
            thrust_data.append(0.0)
            fuelflow_data.append(0.0)
            last_verdict = "OutOfFuel"
            break

    total_impulse = sum(
        0.5 * (thrust_data[i] + thrust_data[i + 1])
        * (time_data[i + 1] - time_data[i])
        for i in range(len(thrust_data) - 1)
    )
    fuel_consumed = sum(
        0.5 * (fuelflow_data[i] + fuelflow_data[i + 1])
        * (time_data[i + 1] - time_data[i])
        for i in range(len(fuelflow_data) - 1)
    )
    nonzero = [i for i, T in enumerate(thrust_data) if T > 1.0]
    if nonzero:
        burn_time = time_data[nonzero[-1]] - time_data[nonzero[0]]
    else:
        burn_time = 0.0
    avg_thrust = total_impulse / burn_time if burn_time > 0 else 0.0
    avg_isp = (
        total_impulse / (fuel_consumed * G0)
        if fuel_consumed > 0
        else 0.0
    )

    summary = RamjetBurnSummary(
        burn_time_s=burn_time,
        total_impulse_Ns=total_impulse,
        avg_thrust_N=avg_thrust,
        avg_isp_fuel_s=avg_isp,
        fuel_consumed_kg=fuel_consumed,
        final_fuel_remaining_kg=float(state.fuel_remaining_kg),
        design_mach=spec.design_mach,
        design_altitude_m=spec.design_altitude_m,
        fuel_mass_total_kg=spec.fuel_mass_total_kg,
        final_verdict=last_verdict,
    )
    return time_data, thrust_data, fuelflow_data, summary


# ---------------------------------------------------------------------------
# Scramjet burn summary
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ScramjetBurnSummary:
    burn_time_s: float
    total_impulse_Ns: float
    avg_thrust_N: float
    avg_isp_s: float
    fuel_consumed_kg: float
    final_fuel_remaining_kg: float
    peak_thrust_N: float
    final_verdict: str
    steps_nominal: int
    steps_derated: int
    mach: float
    altitude_m: float


# ---------------------------------------------------------------------------
# Scramjet spec builder
# ---------------------------------------------------------------------------
def build_scramjet_spec(
    *,
    design_mach: float = 7.0,
    design_altitude_m: float = 30000.0,
    fuel_mass_total_kg: float = 20.0,
    minimum_lighting_mach: float = 4.5,
    high_enthalpy_correction: float = 0.80,
    throttle_min: float = 0.0,
    throttle_max: float = 1.0,
    capture_area_m2: float = 0.05,
    combustor_fuel_heating_value_J_per_kg: float = 120.0e6,
    combustor_far_stoichiometric: float = 0.0292,
    combustor_baseline_efficiency: float = 0.85,
    throat_area_m2: float = 0.04,
    exit_area_m2: float = 0.20,
    nozzle_expansion_efficiency: float = 0.95,
) -> "m13_py.scramjet.ScramjetEngineSpec":
    """Construct a `ScramjetEngineSpec` with X-43-class defaults.

    The sub-specs (inlet, air capture, combustor, nozzle, envelope) are
    built internally with physically sensible defaults derived from the
    X-43A Hyper-X reference design.  The caller specifies the major
    engine-level knobs; sub-spec internals are derived from the design
    Mach and capture area so everything stays geometrically consistent.
    """
    ab = m13_py.airbreath
    sj = m13_py.scramjet

    spec = sj.ScramjetEngineSpec()

    inlet = ab.InletGeometry()
    inlet.kind = ab.InletKind.TwoDimensionalRamp
    inlet.capture_area_m2 = capture_area_m2
    inlet.ramp_angle_rad = 0.2618  # ~15 deg
    inlet.design_mach = design_mach
    spec.inlet = inlet

    cap = ab.AirCaptureSpec()
    cap.capture_area_m2 = capture_area_m2
    cap.baseline_efficiency = 0.92
    cap.aoa_loss_exponent = 1.5
    cap.aoa_critical_rad = 0.140
    cap.mach_design = design_mach
    cap.mach_loss_slope = 0.03
    spec.air_capture = cap

    burn = ab.CombustorSpec()
    burn.mode = ab.CombustorMode.Supersonic
    burn.chamber_volume_m3 = 0.008
    burn.chamber_area_m2 = capture_area_m2 * 0.8
    burn.fuel_heating_value_J_per_kg = combustor_fuel_heating_value_J_per_kg
    burn.far_stoichiometric = combustor_far_stoichiometric
    burn.baseline_efficiency = combustor_baseline_efficiency
    burn.ignition_delay_ms = 0.3
    burn.minimum_residence_time_s = 5e-5
    spec.combustor = burn

    noz = ab.NozzleGeometry()
    noz.kind = ab.NozzleKind.FixedConvDiv
    noz.throat_area_m2 = throat_area_m2
    noz.exit_area_m2 = exit_area_m2
    noz.expansion_efficiency = nozzle_expansion_efficiency
    spec.nozzle = noz

    spec.envelope = ab.envelope_for_scramjet()
    spec.design_mach = design_mach
    spec.design_altitude_m = design_altitude_m
    spec.fuel_mass_total_kg = fuel_mass_total_kg
    spec.minimum_lighting_mach = minimum_lighting_mach
    spec.high_enthalpy_correction = high_enthalpy_correction
    spec.throttle_min = throttle_min
    spec.throttle_max = throttle_max
    return spec


# ---------------------------------------------------------------------------
# Scramjet burn simulation
# ---------------------------------------------------------------------------
def simulate_scramjet_burn(
    spec: "m13_py.scramjet.ScramjetEngineSpec",
    *,
    mach: float = 7.0,
    altitude_m: float = 30000.0,
    throttle: float = 0.7,
    dt: float = 0.01,
    max_duration_s: float = 600.0,
) -> ScramjetBurnSummary:
    """Run a scramjet compute/step loop at a fixed flight condition.

    This is a design-time sizing tool: the flight condition (Mach,
    altitude) is held constant across the burn.  The ISA-1976 two-layer
    model derives ambient pressure/temperature/density from altitude.
    Returns a :class:`ScramjetBurnSummary` with integrated performance.
    """
    import math as _math

    sj = m13_py.scramjet

    if dt <= 0.0:
        raise ValueError("simulate_scramjet_burn: dt must be > 0")
    if max_duration_s <= 0.0:
        raise ValueError("simulate_scramjet_burn: max_duration_s must be > 0")

    inputs = sj.ScramjetEngineInputs()
    inputs.mach = mach
    inputs.altitude_m = altitude_m
    inputs.alpha_rad = 0.0
    inputs.beta_rad = 0.0
    if altitude_m < 11000.0:
        inputs.ambient_temperature_K = 288.15 - 0.0065 * altitude_m
        inputs.ambient_pressure_Pa = (
            101325.0 * (inputs.ambient_temperature_K / 288.15) ** 5.2561
        )
    else:
        inputs.ambient_temperature_K = 216.65
        inputs.ambient_pressure_Pa = 22632.0 * _math.exp(
            -(altitude_m - 11000.0) / 6341.6
        )
    inputs.ambient_density_kg_m3 = inputs.ambient_pressure_Pa / (
        287.0 * inputs.ambient_temperature_K
    )
    inputs.throttle = throttle

    state = sj.ScramjetEngineState()
    state.fuel_remaining_kg = spec.fuel_mass_total_kg
    state.accumulated_burn_time_s = 0.0

    total_impulse = 0.0
    total_fuel_impulse = 0.0
    peak_thrust = 0.0
    steps_nominal = 0
    steps_derated = 0
    last_verdict = "Idle"
    t = 0.0

    while t < max_duration_s:
        result = sj.compute_scramjet_thrust(spec, inputs)

        if state.fuel_remaining_kg <= 0.0 and result.m_dot_fuel_kg_s > 0.0:
            last_verdict = "OutOfFuel"
            break

        total_impulse += result.thrust_N * dt
        total_fuel_impulse += result.m_dot_fuel_kg_s * dt
        if result.thrust_N > peak_thrust:
            peak_thrust = result.thrust_N

        v = result.verdict
        if v == sj.ScramjetEngineVerdict.Nominal:
            steps_nominal += 1
        elif v == sj.ScramjetEngineVerdict.HighEnthalpyDerated:
            steps_derated += 1

        last_verdict = str(v).split(".")[-1]

        state = sj.step_scramjet_state(spec, state, result, dt)
        t += dt

        if state.fuel_remaining_kg <= 0.0:
            last_verdict = "OutOfFuel"
            break

    burn_time = t
    fuel_consumed = spec.fuel_mass_total_kg - state.fuel_remaining_kg
    avg_thrust = total_impulse / burn_time if burn_time > 0 else 0.0
    avg_isp = (
        total_impulse / (fuel_consumed * G0) if fuel_consumed > 0 else 0.0
    )

    return ScramjetBurnSummary(
        burn_time_s=burn_time,
        total_impulse_Ns=total_impulse,
        avg_thrust_N=avg_thrust,
        avg_isp_s=avg_isp,
        fuel_consumed_kg=fuel_consumed,
        final_fuel_remaining_kg=state.fuel_remaining_kg,
        peak_thrust_N=peak_thrust,
        final_verdict=last_verdict,
        steps_nominal=steps_nominal,
        steps_derated=steps_derated,
        mach=mach,
        altitude_m=altitude_m,
    )
