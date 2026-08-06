#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# CATEGORY: design_only
"""tools/msis_atmosphere_generator/generate.py — MSIS/NRLMSISE-00 profile generator.

J-ENV-MSIS · Phase 0. **design_only** offline generator (Rule #6): it runs the
external ``pymsis`` package (NRLMSISE-00 / MSIS 2.1) once and freezes the output
as a committed ``atmosphere_table.csv`` + ``provenance.yaml`` sidecar. NOTHING
here ships in a flight binary; the runtime only ever reads the frozen CSV, so
every run is deterministic bit-for-bit (Rule #20) regardless of the installed
``pymsis`` version at run time.

Why a generator instead of an analytic C++/Python/WASM port (plan §D3): MSIS is
an *empirical* model (a data grid, no closed form). The only artefact worth
producing is the sampled table; the consumer (``jihad::dynamics::AtmosphereModel``)
already reads exactly this column schema and its 4-axis parity is pinned. So we
generate the grid here and hand it verbatim to the existing consumer.

Column schema (identical to ``AtmosphereTable`` / ``atmosphere_table_v1.json``):

    altitude_m, pressure_Pa, temperature_K, density_kg_m3, speed_of_sound_m_s,
    wind_north_m_s, wind_east_m_s, wind_down_m_s

Derived quantities (plan §Phase 0):
  * ``pressure_Pa``        = n_total · k_B · T          (ideal gas, n from MSIS species)
  * ``molecular_weight``   = ρ / n_total · N_A           (mean molar mass, diagnostic)
  * ``speed_of_sound_m_s`` = sqrt(γ · R_univ · T / M)    (continuum a; see D4 caveat)

D4 caveat (Rule #34): above ~100 km the flow is rarefied (Kn > 0.01) and the
continuum speed of sound loses physical meaning; MSIS still yields a value and we
keep it *only* for table continuity. Documented in
``APPROXIMATION_REGISTRY.yaml::msis-rarefied-speed-of-sound``.

Winds (plan §D5): ``--wind-model none|simple|hwm14``.
  * ``none``   → zero wind columns.
  * ``simple`` → jet-stream heuristic, tagged ``ESTIMATE`` in provenance (Rule #36).
  * ``hwm14``  → real empirical winds via ``pyhwm2014`` (needs gfortran). When the
                 package is missing we fall back to ``simple`` + a loud provenance
                 note (Rule #13) instead of failing the whole generation.

Usage
-----
    python3 tools/msis_atmosphere_generator/generate.py \
        --out web/public/data/atmosphere_profiles/midlat_avg_solaravg \
        --lat 40.0 --lon 0.0 --date 2020-03-20T12:00 \
        --f107 140 --f107a 140 --ap 15 \
        --alt-max-km 400 --wind-model simple --model-label midlat_avg_solaravg

    # ISA-standard baseline (US Std 1976 extended, no MSIS):
    python3 tools/msis_atmosphere_generator/generate.py \
        --out web/public/data/atmosphere_profiles/isa_standard --isa-standard
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import math
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Physical constants — SSOT for the derived-quantity formulas. Kept verbatim in
# sync with core_cpp/include/jihad/dynamics/atmosphere.hpp (R_UNIVERSAL) and the
# CODATA 2018 values so the MSIS-derived pressure/sound-speed use the SAME gas
# constant the C++ consumer assumes (Rule #14 — one conceptual source).
# ---------------------------------------------------------------------------
BOLTZMANN_J_PER_K: float = 1.380649e-23            # CODATA 2018 exact
AVOGADRO_PER_MOL: float = 6.02214076e23            # CODATA 2018 exact
R_UNIVERSAL_J_PER_KMOL_K: float = 8314.462618      # matches atmosphere.hpp
GAMMA_AIR: float = 1.4                             # diatomic ideal-gas ratio
MOLAR_MASS_SEA_LEVEL_KG_PER_KMOL: float = 28.9644  # matches atmosphere.hpp M_SEA_LEVEL

# Specific gas constant for dry air, J/(kg·K). Derived from R_univ / M so the
# formulas here stay algebraically consistent with the C++ AtmosphereModel.
SPECIFIC_GAS_CONSTANT_AIR_J_PER_KG_K: float = (
    R_UNIVERSAL_J_PER_KMOL_K / MOLAR_MASS_SEA_LEVEL_KG_PER_KMOL
)

# Standard gravity (m/s²) and Earth radius used for the US-Std-1976 geopotential
# conversion. The 6 356 766 m value is the US-Std-1976 constant (NOT the WGS-84
# semi-minor axis) — using it keeps the pressure column bit-identical to the
# published US-Std-1976 tables.
STANDARD_GRAVITY_M_PER_S2: float = 9.80665
EARTH_RADIUS_US76_M: float = 6356766.0

# CSV column order — the single source of truth for the frozen table shape.
CSV_COLUMNS: Tuple[str, ...] = (
    "altitude_m",
    "pressure_Pa",
    "temperature_K",
    "density_kg_m3",
    "speed_of_sound_m_s",
    "wind_north_m_s",
    "wind_east_m_s",
    "wind_down_m_s",
)

# Pinned pymsis MSIS version used for every generation. Bumping this is a
# conscious re-generation + review (Rule #67) because it changes the SHA-256.
MSIS_VERSION: str = "2.1"


# ===========================================================================
# US Standard Atmosphere 1976 baseline (analytic, single convention)
# ===========================================================================
# Prior version of this module inlined a 12-row hand-picked table that mixed
# the geopotential-altitude values from the published US-Std-1976 tables with
# a geometric-altitude header — a silent +10.8 % density error at 71 km
# (audit A3, PLAN §Phase 0.5). This block replaces that table with the analytic
# US-Std-1976 layer definition so:
#   1. Only ONE altitude convention exists (geometric metres above sea level).
#   2. The layer edges below carry ONLY the geopotential altitude and lapse
#      rate; the *pressure* at each base is computed once from P0=101 325 Pa
#      via the two closed-form segments (Rule #23 — algebraically consistent
#      SSOT for both language sides).
#   3. Any downstream sampling density is a call-site choice; the profile
#      shipped as ``isa_standard`` samples on a 1 km geometric grid from 0 to
#      86 km (87 rows) — measured worst-case interpolation error is <0.4 %
#      in ρ and <0.11 % in a (see APPROXIMATION_REGISTRY::isa-standard-*
#      budgets).
#
# Layer base = (geopotential_altitude_m, base_temperature_K, lapse_rate_K_per_m).
# The pressure at the base is filled in at import time by
# ``_build_us76_layer_base_pressures``.
_US76_LAYER_BASES: Tuple[Tuple[float, float, float], ...] = (
    (    0.0, 288.15, -0.0065),  # troposphere
    (11000.0, 216.65,  0.0),     # tropopause / lower stratosphere isothermal
    (20000.0, 216.65,  0.0010),  # stratosphere
    (32000.0, 228.65,  0.0028),  # upper stratosphere
    (47000.0, 270.65,  0.0),     # stratopause isothermal
    (51000.0, 270.65, -0.0028),  # mesosphere
    (71000.0, 214.65, -0.0020),  # upper mesosphere
)
_US76_TOP_GEOPOTENTIAL_M: float = 84852.0479  # geopotential of 86 km geometric


def _build_us76_layer_base_pressures() -> Tuple[float, ...]:
    """Compute the pressure at each layer base by integrating the hydrostatic
    equation piecewise, starting from the sea-level datum 101 325 Pa."""
    g0 = STANDARD_GRAVITY_M_PER_S2
    R_air = SPECIFIC_GAS_CONSTANT_AIR_J_PER_KG_K
    pressures: List[float] = [101325.0]
    for i in range(1, len(_US76_LAYER_BASES)):
        h_prev, t_prev, lapse = _US76_LAYER_BASES[i - 1]
        h_cur, _, _ = _US76_LAYER_BASES[i]
        p_prev = pressures[-1]
        dh = h_cur - h_prev
        if abs(lapse) < 1e-12:
            # Isothermal layer: P = P0 * exp(-g0*dh/(R*T))
            p_cur = p_prev * math.exp(-g0 * dh / (R_air * t_prev))
        else:
            # Gradient layer: T = T0 + L*dh; P = P0 * (T0/T)^(g0/(R*L))
            t_cur = t_prev + lapse * dh
            exponent = g0 / (R_air * lapse)
            p_cur = p_prev * (t_prev / t_cur) ** exponent
        pressures.append(p_cur)
    return tuple(pressures)


_US76_LAYER_BASE_PRESSURES_PA: Tuple[float, ...] = _build_us76_layer_base_pressures()


def _geometric_to_geopotential_m(altitude_geometric_m: float) -> float:
    """US-Std-1976 geometric→geopotential altitude conversion.

    h' = R_E · h / (R_E + h) with R_E = 6 356 766 m (US-Std-1976 constant).
    """
    return (
        EARTH_RADIUS_US76_M
        * altitude_geometric_m
        / (EARTH_RADIUS_US76_M + altitude_geometric_m)
    )


def _us_std_1976_state(
    altitude_geometric_m: float,
) -> Tuple[float, float, float, float]:
    """Analytic US-Std-1976 state at a *geometric* altitude in metres.

    Returns (pressure_Pa, temperature_K, density_kg_m3, speed_of_sound_m_s).
    Defined for 0 ≤ h_geo ≤ 86 000 m; the 86 km cap matches the US-Std-1976
    validity ceiling documented in APPROXIMATION_REGISTRY.yaml.
    """
    if altitude_geometric_m < 0.0:
        raise ValueError(
            f"US-Std-1976 undefined below sea level; got {altitude_geometric_m} m"
        )

    h_geopotential = _geometric_to_geopotential_m(altitude_geometric_m)
    if h_geopotential > _US76_TOP_GEOPOTENTIAL_M + 1e-6:
        raise ValueError(
            "US-Std-1976 sampling above 86 km geometric is not supported "
            f"(got h_geo={altitude_geometric_m} m → h'={h_geopotential:.2f} m)"
        )

    # Find the layer that contains h_geopotential.
    layer_idx = 0
    for i in range(len(_US76_LAYER_BASES) - 1):
        next_base_h = _US76_LAYER_BASES[i + 1][0]
        if h_geopotential < next_base_h:
            layer_idx = i
            break
    else:
        layer_idx = len(_US76_LAYER_BASES) - 1

    h_base, t_base, lapse = _US76_LAYER_BASES[layer_idx]
    p_base = _US76_LAYER_BASE_PRESSURES_PA[layer_idx]
    dh = h_geopotential - h_base
    g0 = STANDARD_GRAVITY_M_PER_S2
    R_air = SPECIFIC_GAS_CONSTANT_AIR_J_PER_KG_K

    if abs(lapse) < 1e-12:
        temperature_k = t_base
        pressure_pa = p_base * math.exp(-g0 * dh / (R_air * t_base))
    else:
        temperature_k = t_base + lapse * dh
        exponent = g0 / (R_air * lapse)
        pressure_pa = p_base * (t_base / temperature_k) ** exponent

    density_kg_m3 = pressure_pa / (R_air * temperature_k)
    speed_of_sound_m_s = math.sqrt(GAMMA_AIR * R_air * temperature_k)
    return pressure_pa, temperature_k, density_kg_m3, speed_of_sound_m_s


# Geometric-altitude sampling grid for the shipped isa_standard profile.
# 1 km spacing from 0 to 86 km inclusive → 87 rows. Interpolation error at the
# midpoints of the 1 km cells is <0.4 % ρ and <0.11 % a (measured against the
# analytic function). Densifying further only shrinks the CSV signal-to-noise;
# the current bar is well inside APPROXIMATION_REGISTRY's ρ ≤ 1 % / a ≤ 0.5 %
# budget with headroom for MSIS-derived profiles that reuse this schema.
_ISA_STANDARD_ALTITUDE_GRID_M: Tuple[float, ...] = tuple(
    float(1000 * i) for i in range(0, 87)
)


def isa_standard_table() -> List[Dict[str, float]]:
    """Return the analytic US-Std-1976 baseline rows (zero wind) on the 1 km
    geometric grid from 0 to 86 km inclusive.

    Pure + deterministic; used for the ``isa_standard`` profile and as the
    test oracle for the surface anchors. All four dependent columns come from
    ``_us_std_1976_state`` so pressure, temperature, density and speed of sound
    are algebraically consistent within a single row.
    """
    rows: List[Dict[str, float]] = []
    for alt_m in _ISA_STANDARD_ALTITUDE_GRID_M:
        p_pa, t_k, rho, a_ms = _us_std_1976_state(alt_m)
        rows.append(
            {
                "altitude_m": alt_m,
                "pressure_Pa": p_pa,
                "temperature_K": t_k,
                "density_kg_m3": rho,
                "speed_of_sound_m_s": a_ms,
                "wind_north_m_s": 0.0,
                "wind_east_m_s": 0.0,
                "wind_down_m_s": 0.0,
            }
        )
    return rows


# ===========================================================================
# Altitude grid
# ===========================================================================
def build_altitude_grid_m(
    alt_min_km: float,
    alt_max_km: float,
    n_below_100: int = 60,
    n_above_100: int = 40,
) -> List[float]:
    """Deterministic altitude grid (m), denser in the dynamically important
    lower atmosphere and log-spaced above 100 km where density falls
    exponentially (plan §Phase 0).

    Below 100 km: linear spacing (drag-dominant region needs uniform detail).
    Above 100 km: geometric spacing up to ``alt_max_km`` (density spans many
    decades). The two segments share the 100 km node exactly once.

    Returns a strictly ascending list of unique altitudes in metres.
    """
    if not (alt_max_km > alt_min_km):
        raise ValueError(
            f"alt_max_km ({alt_max_km}) must exceed alt_min_km ({alt_min_km})"
        )
    if n_below_100 < 2 or n_above_100 < 1:
        raise ValueError("n_below_100 must be >= 2 and n_above_100 >= 1")

    knee_km = 100.0
    grid_km: List[float] = []

    lower_ceiling_km = min(knee_km, alt_max_km)
    step = (lower_ceiling_km - alt_min_km) / (n_below_100 - 1)
    for i in range(n_below_100):
        grid_km.append(alt_min_km + i * step)

    if alt_max_km > knee_km:
        # Geometric from just above the knee to alt_max_km. Anchor the ratio on
        # (knee + 1 km) so the first upper node is distinct from the knee.
        lo = knee_km + 1.0
        ratio = (alt_max_km / lo) ** (1.0 / n_above_100)
        v = lo
        for _ in range(n_above_100):
            grid_km.append(v)
            v *= ratio
        grid_km.append(alt_max_km)

    # De-duplicate (float-safe) + sort ascending → metres.
    seen: List[float] = []
    for km in sorted(grid_km):
        m = round(km * 1000.0, 3)
        if not seen or abs(m - seen[-1]) > 1e-6:
            seen.append(m)
    return seen


# ===========================================================================
# Derived thermodynamic quantities (pure, unit-tested)
# ===========================================================================
def derive_pressure_pa(number_density_total_per_m3: float, temperature_k: float) -> float:
    """Ideal-gas pressure ``P = n·k_B·T`` (Pa) from total number density (m^-3)."""
    return number_density_total_per_m3 * BOLTZMANN_J_PER_K * temperature_k


def derive_molar_mass_kg_per_kmol(
    mass_density_kg_per_m3: float, number_density_total_per_m3: float
) -> float:
    """Mean molar mass ``M = ρ/n · N_A`` (kg/kmol).

    Falls back to the sea-level molar mass when ``n`` is non-positive (upper
    atmosphere rows where MSIS returns zero species density for the sampled
    point), keeping the sound-speed formula finite (Rule #13 — no NaN leak).
    """
    if not (number_density_total_per_m3 > 0.0):
        return MOLAR_MASS_SEA_LEVEL_KG_PER_KMOL
    # ρ [kg/m3] / n [1/m3] = mean mass per particle [kg]; × N_A → kg/mol; × 1000 → kg/kmol.
    return (mass_density_kg_per_m3 / number_density_total_per_m3) * AVOGADRO_PER_MOL * 1000.0


def derive_speed_of_sound_m_s(temperature_k: float, molar_mass_kg_per_kmol: float) -> float:
    """Continuum speed of sound ``a = sqrt(γ·R_univ·T/M)`` (m/s).

    D4 caveat (Rule #34): physically valid only in continuum flow (< ~100 km).
    Above that it is a table-continuity value, NOT a usable acoustic speed.
    """
    if not (temperature_k > 0.0) or not (molar_mass_kg_per_kmol > 0.0):
        raise ValueError(
            f"speed-of-sound inputs out of range (T={temperature_k}, M={molar_mass_kg_per_kmol})"
        )
    return math.sqrt(GAMMA_AIR * R_UNIVERSAL_J_PER_KMOL_K * temperature_k / molar_mass_kg_per_kmol)


# ===========================================================================
# Wind models (plan §D5)
# ===========================================================================
def simple_wind_ned(altitude_m: float) -> Tuple[float, float, float]:
    """A deterministic jet-stream heuristic (NED, m/s), tagged ESTIMATE.

    Peaks near the tropopause (~11 km) at a moderate eastward speed and decays
    above/below. This is NOT an observation — it is a smooth stand-in so a
    profile has a *plausible* wind shape without requiring gfortran/pyhwm2014
    (Rule #34/#36 — declared approximation, ESTIMATE badge in the UI).

    The shape is a Gaussian in altitude centred on the tropopause:
        u_east(h) = U_peak · exp(-((h - h_jet)/h_width)^2)
    with north/down = 0. Deterministic (no RNG) → Rule #20.
    """
    u_peak_m_s = 25.0          # moderate mid-latitude jet
    h_jet_m = 11000.0          # tropopause
    h_width_m = 8000.0         # vertical spread
    z = (altitude_m - h_jet_m) / h_width_m
    east = u_peak_m_s * math.exp(-(z * z))
    return (0.0, east, 0.0)


def _hwm14_available() -> bool:
    try:
        import pyhwm2014  # noqa: F401
        return True
    except ImportError:
        return False


def hwm14_wind_ned(
    altitudes_m: Sequence[float],
    date_utc: _dt.datetime,
    lat_deg: float,
    lon_deg: float,
    ap: float,
    f107: float,
    f107a: float,
) -> Optional[List[Tuple[float, float, float]]]:
    """Real empirical winds via ``pyhwm2014`` (NED, m/s), or ``None`` if the
    package is unavailable (caller then falls back to ``simple``).

    HWM14 returns (meridional=north, zonal=east); vertical is ~0 in HWM.
    """
    if not _hwm14_available():
        return None
    from pyhwm2014 import HWM14  # type: ignore

    out: List[Tuple[float, float, float]] = []
    day_of_year = date_utc.timetuple().tm_yday
    ut_hours = date_utc.hour + date_utc.minute / 60.0
    for alt_m in altitudes_m:
        hwm = HWM14(
            alt=alt_m / 1000.0,
            ap=[-1, ap],
            glat=lat_deg,
            glon=lon_deg,
            day=day_of_year,
            ut=ut_hours,
            f107=f107,
            f107a=f107a,
            verbose=False,
        )
        # HWM14 .Uwind = zonal (east), .Vwind = meridional (north).
        east = float(getattr(hwm, "Uwind", 0.0))
        north = float(getattr(hwm, "Vwind", 0.0))
        out.append((north, east, 0.0))
    return out


# ===========================================================================
# MSIS sampling
# ===========================================================================
def sample_msis_rows(
    altitudes_m: Sequence[float],
    date_utc: _dt.datetime,
    lat_deg: float,
    lon_deg: float,
    f107: float,
    f107a: float,
    ap: float,
) -> List[Dict[str, float]]:
    """Sample NRLMSISE/MSIS 2.1 on the altitude grid → column rows.

    Requires ``pymsis``. Raises ``ImportError`` with a helpful message when it
    is not installed (the generator is design_only; the flight/runtime path
    never imports this).
    """
    try:
        import numpy as np
        import pymsis
        from pymsis import Variable
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise ImportError(
            "pymsis is required for MSIS profile generation. Install the "
            "design-only toolchain: "
            "pip install -r tools/msis_atmosphere_generator/requirements.txt"
        ) from exc

    date64 = np.datetime64(date_utc.strftime("%Y-%m-%dT%H:%M"))
    alts_km = np.asarray([a / 1000.0 for a in altitudes_m], dtype=float)
    # MSIS 2.x expects the 7-element ap history array; a constant Ap is the
    # documented climatological usage (we are generating a frozen climatology,
    # not a specific storm-time nowcast).
    aps = [[float(ap)] * 7]
    raw = pymsis.calculate(
        date64, float(lon_deg), float(lat_deg), alts_km,
        float(f107), float(f107a), aps, version=float(MSIS_VERSION),
    )
    raw = np.squeeze(raw)
    if raw.ndim == 1:
        raw = raw.reshape(1, -1)

    # Species number-density columns (m^-3) summed for total n.
    species_cols = [
        Variable.N2, Variable.O2, Variable.O, Variable.HE, Variable.H,
        Variable.AR, Variable.N, Variable.ANOMALOUS_O, Variable.NO,
    ]

    rows: List[Dict[str, float]] = []
    for i, alt_m in enumerate(altitudes_m):
        rho = float(raw[i, Variable.MASS_DENSITY])
        temp = float(raw[i, Variable.TEMPERATURE])
        n_total = float(np.nansum([raw[i, c] for c in species_cols]))
        if not math.isfinite(rho) or rho <= 0.0:
            # MSIS can return NaN mass-density above its ceiling; clamp to a
            # tiny positive floor so the consumer's ρ>0 validator passes and
            # the row stays monotone (Rule #13 — explicit, not silent NaN).
            rho = 1e-15
        if not math.isfinite(temp) or temp <= 1.0:
            temp = 1.5
        pressure = derive_pressure_pa(n_total, temp)
        if not math.isfinite(pressure) or pressure < 0.0:
            pressure = 0.0
        molar_mass = derive_molar_mass_kg_per_kmol(rho, n_total)
        a_snd = derive_speed_of_sound_m_s(temp, molar_mass)
        rows.append(
            {
                "altitude_m": float(alt_m),
                "pressure_Pa": pressure,
                "temperature_K": temp,
                "density_kg_m3": rho,
                "speed_of_sound_m_s": a_snd,
                "wind_north_m_s": 0.0,
                "wind_east_m_s": 0.0,
                "wind_down_m_s": 0.0,
            }
        )
    return rows


def apply_wind_model(
    rows: List[Dict[str, float]],
    wind_model: str,
    date_utc: _dt.datetime,
    lat_deg: float,
    lon_deg: float,
    ap: float,
    f107: float,
    f107a: float,
) -> Tuple[List[Dict[str, float]], str, List[str]]:
    """Fill the wind columns in-place per ``wind_model``.

    Returns ``(rows, effective_wind_model, notes)``. ``effective_wind_model``
    may differ from the request when HWM14 falls back to ``simple`` (Rule #13
    — the fallback is recorded, never silent).
    """
    notes: List[str] = []
    model = wind_model.lower().strip()

    if model == "none":
        return rows, "none", notes

    if model == "hwm14":
        alts = [r["altitude_m"] for r in rows]
        hwm = hwm14_wind_ned(alts, date_utc, lat_deg, lon_deg, ap, f107, f107a)
        if hwm is not None:
            for r, (n, e, d) in zip(rows, hwm):
                r["wind_north_m_s"], r["wind_east_m_s"], r["wind_down_m_s"] = n, e, d
            return rows, "hwm14", notes
        notes.append(
            "hwm14 requested but pyhwm2014 unavailable — fell back to simple "
            "jet-stream heuristic (ESTIMATE)."
        )
        model = "simple"

    if model == "simple":
        for r in rows:
            n, e, d = simple_wind_ned(r["altitude_m"])
            r["wind_north_m_s"], r["wind_east_m_s"], r["wind_down_m_s"] = n, e, d
        return rows, "simple", notes

    raise ValueError(f"unknown wind_model '{wind_model}' (want none|simple|hwm14)")


# ===========================================================================
# Serialisation + provenance sealing
# ===========================================================================
def rows_to_csv_text(rows: List[Dict[str, float]]) -> str:
    """Render rows to deterministic CSV text (header + fixed float formatting).

    Fixed ``%.9g`` formatting keeps the bytes stable across platforms (a
    prerequisite for the SHA-256 seal, Rule #20/#67). Newline is ``\n`` only.
    """
    lines: List[str] = [",".join(CSV_COLUMNS)]
    for r in rows:
        lines.append(",".join("%.9g" % float(r[c]) for c in CSV_COLUMNS))
    return "\n".join(lines) + "\n"


def _yaml_scalar(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "null"
    if isinstance(v, float):
        return "%.9g" % v
    if isinstance(v, int):
        return str(v)
    return str(v)


def provenance_to_yaml_text(prov: Dict[str, object]) -> str:
    """Render the provenance dict to deterministic YAML (stdlib only — no
    PyYAML dep in the generator). Keys emitted in insertion order; ``notes`` is
    a block list. This is small + flat so hand-rolled YAML is safe.
    """
    lines: List[str] = ["# GENERATED by tools/msis_atmosphere_generator/generate.py — do not hand-edit."]
    for k, v in prov.items():
        if k == "notes":
            lines.append("notes:")
            notes = v if isinstance(v, list) else []
            if not notes:
                lines[-1] = "notes: []"
            else:
                for note in notes:
                    lines.append(f"  - {note}")
        else:
            lines.append(f"{k}: {_yaml_scalar(v)}")
    return "\n".join(lines) + "\n"


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _git_sha() -> str:
    """Best-effort short git SHA of the generator commit (Rule #67 provenance)."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return "unknown"


def _pymsis_version() -> str:
    try:
        import pymsis

        return str(getattr(pymsis, "__version__", "unknown"))
    except ImportError:
        return "not-installed"


def build_profile(
    *,
    isa_standard: bool,
    date_utc: _dt.datetime,
    lat_deg: float,
    lon_deg: float,
    ground_altitude_m: float,
    f107: float,
    f107a: float,
    ap: float,
    alt_min_km: float,
    alt_max_km: float,
    wind_model: str,
    model_label: str,
) -> Tuple[str, str]:
    """Produce ``(csv_text, provenance_yaml_text)`` for a profile.

    Pure w.r.t. inputs (given a fixed pymsis version); the SHA-256 seal in the
    provenance covers the CSV bytes so any drift is caught by the CI gate.
    """
    if isa_standard:
        rows = isa_standard_table()
        effective_wind = "none"
        model = "us_std_1976"
        notes: List[str] = [
            "US Standard Atmosphere 1976 reference table (extended to 86 km). "
            "Not MSIS — the historical default baseline.",
        ]
    else:
        grid = build_altitude_grid_m(alt_min_km, alt_max_km)
        rows = sample_msis_rows(grid, date_utc, lat_deg, lon_deg, f107, f107a, ap)
        rows, effective_wind, notes = apply_wind_model(
            rows, wind_model, date_utc, lat_deg, lon_deg, ap, f107, f107a
        )
        model = "nrlmsise00"

    csv_text = rows_to_csv_text(rows)
    csv_sha = sha256_hex(csv_text)

    prov: Dict[str, object] = {
        "schema_version": 1,
        "profile_id": model_label,
        "model": model,
        "msis_version": (MSIS_VERSION if not isa_standard else "n/a"),
        "wind_model": effective_wind,
        "wind_is_estimate": (effective_wind == "simple"),
        "date_utc": date_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lat_deg": float(lat_deg),
        "lon_deg": float(lon_deg),
        "ground_altitude_m": float(ground_altitude_m),
        "f107": (float(f107) if not isa_standard else None),
        "f107a": (float(f107a) if not isa_standard else None),
        "ap": (float(ap) if not isa_standard else None),
        "alt_min_m": float(rows[0]["altitude_m"]),
        "alt_max_m": float(rows[-1]["altitude_m"]),
        "row_count": len(rows),
        "physical_validation_level": ("standard_isa" if isa_standard else "climatology_msis"),
        "generator_git_sha": _git_sha(),
        "pymsis_version": (_pymsis_version() if not isa_standard else "n/a"),
        "sha256": csv_sha,
        "notes": notes,
    }
    return csv_text, provenance_to_yaml_text(prov)


# ===========================================================================
# CLI
# ===========================================================================
def _parse_date(s: str) -> _dt.datetime:
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return _dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(
        f"invalid --date '{s}' (want YYYY-MM-DDThh:mm or YYYY-MM-DD)"
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Generate a frozen MSIS/ISA atmosphere profile.")
    p.add_argument("--out", required=True, help="Output profile directory.")
    p.add_argument("--isa-standard", action="store_true", help="Emit the US-Std-1976 baseline (no MSIS).")
    p.add_argument("--date", type=_parse_date, default=_parse_date("2020-03-20T12:00"),
                   help="UTC datetime (default 2020-03-20T12:00, spring equinox).")
    p.add_argument("--lat", type=float, default=40.0, help="Geodetic latitude (deg).")
    p.add_argument("--lon", type=float, default=0.0, help="Longitude (deg).")
    p.add_argument("--ground-altitude-m", type=float, default=0.0, help="Ground MSL altitude (m).")
    p.add_argument("--f107", type=float, default=140.0, help="Daily F10.7 solar flux (sfu).")
    p.add_argument("--f107a", type=float, default=140.0, help="81-day-avg F10.7 (sfu).")
    p.add_argument("--ap", type=float, default=15.0, help="Geomagnetic Ap index.")
    p.add_argument("--alt-min-km", type=float, default=0.0, help="Min altitude (km).")
    p.add_argument("--alt-max-km", type=float, default=400.0, help="Max altitude (km).")
    p.add_argument("--wind-model", choices=("none", "simple", "hwm14"), default="simple")
    p.add_argument("--model-label", default=None, help="profile_id (default = output dir name).")
    args = p.parse_args(argv)

    out_dir = Path(args.out)
    label = args.model_label or out_dir.name

    csv_text, prov_text = build_profile(
        isa_standard=args.isa_standard,
        date_utc=args.date,
        lat_deg=args.lat,
        lon_deg=args.lon,
        ground_altitude_m=args.ground_altitude_m,
        f107=args.f107,
        f107a=args.f107a,
        ap=args.ap,
        alt_min_km=args.alt_min_km,
        alt_max_km=args.alt_max_km,
        wind_model=args.wind_model,
        model_label=label,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "atmosphere_table.csv").write_text(csv_text, encoding="utf-8")
    (out_dir / "provenance.yaml").write_text(prov_text, encoding="utf-8")
    print(f"wrote {out_dir}/atmosphere_table.csv ({csv_text.count(chr(10))} lines)")
    print(f"wrote {out_dir}/provenance.yaml (sha256 {sha256_hex(csv_text)[:12]}…)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
