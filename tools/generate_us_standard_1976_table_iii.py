#!/usr/bin/env python3
"""Generate the US Standard Atmosphere 1976 Table III baseline anchor rows.

This script implements the closed-form ISA piecewise-linear/isothermal
hydrostatic-pressure layer math directly so the baseline CSV at
``core_cpp/tests/baselines/atmosphere/us_standard_1976_table_iii.csv`` can be
extended through ISA layers 6 and 7 (71 -> 86 km geopotential) without
hand-typing the values.

Constants are the canonical US Standard 1976 values:
    g0' = 9.80665 m'/s^2 (standard gravity at MSL, geopotential meter)
    M0  = 28.9644 kg/kmol (sea-level molecular weight, well-mixed regime)
    R*  = 8314.32 J/(kmol*K) (universal gas constant, US Std 1976
                                historical value -- NOT the modern CODATA
                                8314.462618 which would shift every
                                pressure column by ~5 ppm; the existing
                                rows in the CSV are anchored to 8314.32)
    gamma = 1.4 (ratio of specific heats for dry air)

Layer table (NASA-TM-X-74335 / NOAA-S/T-76-1562 Table III headers):
    b | H'_b (m')  | T_M,b (K) | L_M,b (K/m')
    0 |       0    |  288.150  |  -0.0065
    1 |   11000    |  216.650  |   0.0
    2 |   20000    |  216.650  |  +0.0010
    3 |   32000    |  228.650  |  +0.0028
    4 |   47000    |  270.650  |   0.0
    5 |   51000    |  270.650  |  -0.0028
    6 |   71000    |  214.650  |  -0.0020
    7 |   84852    |  186.946  |   0.0       (top of US Std 1976 spec)

Closed forms used:
    L != 0:  T(H')  = T_b + L*(H' - H'_b)
             p(H')  = p_b * (T(H') / T_b) ^ (-g0'*M0 / (R* * L))
    L == 0:  T(H')  = T_b
             p(H')  = p_b * exp(-g0'*M0*(H' - H'_b) / (R* * T_b))
    rho(H') = p(H') * M0 / (R* * T(H'))
    a(H')   = sqrt(gamma * R* * T(H') / M0)

The script PRINTS the layer 6/7 rows in the same comma-separated format
as the existing CSV and stops there -- the caller decides whether to
append them to the baseline file. Existing rows (layers 0-5) are LEFT
ALONE per Rule #20 (bit-exact preservation).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List

# ---------------------------------------------------------------------------
# US Std 1976 physical constants (frozen).
# ---------------------------------------------------------------------------
G0 = 9.80665         # m'/s^2
M0 = 28.9644         # kg/kmol
R_STAR = 8314.32     # J/(kmol*K) -- US Std 1976 historical
GAMMA = 1.4          # dry air


# ---------------------------------------------------------------------------
# Layer definitions (b, H'_b in geopotential m, T_M,b in K, L_M,b in K/m).
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class IsaLayer:
    b: int
    h_b: float        # geopotential m
    T_b: float        # K
    L_b: float        # K/m (positive = T increases with altitude)


# Each layer's base p_b is the upper edge of the previous layer. Cascade
# down from sea level so the table is self-consistent.
LAYERS: List[IsaLayer] = [
    IsaLayer(0,     0.0, 288.150, -0.0065),
    IsaLayer(1, 11000.0, 216.650,  0.0   ),
    IsaLayer(2, 20000.0, 216.650, +0.0010),
    IsaLayer(3, 32000.0, 228.650, +0.0028),
    IsaLayer(4, 47000.0, 270.650,  0.0   ),
    IsaLayer(5, 51000.0, 270.650, -0.0028),
    IsaLayer(6, 71000.0, 214.650, -0.0020),
    IsaLayer(7, 84852.0, 186.946,  0.0   ),  # top of US Std 1976
]
P0_SEA_LEVEL = 101325.0


# ---------------------------------------------------------------------------
# Closed-form helpers.
# ---------------------------------------------------------------------------
def _pressure_in_layer(layer: IsaLayer, h: float, p_b: float) -> float:
    """Return ISA pressure (Pa) at geopotential ``h`` (m) within ``layer``."""
    if abs(layer.L_b) < 1e-12:
        # Isothermal layer.
        return p_b * math.exp(-G0 * M0 * (h - layer.h_b) / (R_STAR * layer.T_b))
    # Non-isothermal layer.
    T = layer.T_b + layer.L_b * (h - layer.h_b)
    return p_b * (T / layer.T_b) ** (-G0 * M0 / (R_STAR * layer.L_b))


def _propagate_layer_bases() -> List[float]:
    """Return the base pressure of each layer (chained from sea level)."""
    p_b = [P0_SEA_LEVEL]
    for i in range(1, len(LAYERS)):
        prev = LAYERS[i - 1]
        # Evaluate prev layer's pressure at the next layer's base altitude.
        p_b.append(_pressure_in_layer(prev, LAYERS[i].h_b, p_b[-1]))
    return p_b


_LAYER_BASE_PRESSURES = _propagate_layer_bases()


# ---------------------------------------------------------------------------
# Public ISA query.
# ---------------------------------------------------------------------------
def isa_properties(h_geopotential_m: float) -> tuple:
    """Return ``(T_K, p_Pa, rho_kg_m3, a_m_s)`` at the given geopotential m.

    Rejects altitudes outside [0, 86000] m (the US Std 1976 layer 0-7
    validity range) with a ValueError -- mirrors the Rule #13 fail-loud
    posture the C++ AtmosphereModel adopts when strict_envelope is set.
    """
    if not math.isfinite(h_geopotential_m):
        raise ValueError(f"non-finite altitude {h_geopotential_m!r}")
    if h_geopotential_m < 0.0 or h_geopotential_m > 86000.0:
        raise ValueError(
            f"altitude {h_geopotential_m} m outside US Std 1976 layer 0-7 "
            f"validity range [0, 86000] m geopotential"
        )

    # Locate enclosing layer (binary-search-friendly small table).
    layer = LAYERS[0]
    p_base = _LAYER_BASE_PRESSURES[0]
    for i, candidate in enumerate(LAYERS):
        if h_geopotential_m >= candidate.h_b:
            layer = candidate
            p_base = _LAYER_BASE_PRESSURES[i]
        else:
            break

    T = (
        layer.T_b
        if abs(layer.L_b) < 1e-12
        else layer.T_b + layer.L_b * (h_geopotential_m - layer.h_b)
    )
    p = _pressure_in_layer(layer, h_geopotential_m, p_base)
    rho = p * M0 / (R_STAR * T)
    a = math.sqrt(GAMMA * R_STAR * T / M0)
    return T, p, rho, a


# ---------------------------------------------------------------------------
# Driver.
# ---------------------------------------------------------------------------
def _format_row(h: float, T: float, p: float, rho: float, a: float) -> str:
    """Return the row in the CSV's existing variable-precision style."""
    return (
        f"{int(h) if h.is_integer() else h:g},"
        f"{T:.3f},"
        f"{p:.4f},"
        f"{rho:.4e},"
        f"{a:.3f}"
    )


def main() -> None:
    """Print Layer 6/7 anchor rows in the CSV's existing column layout."""
    # Anchor points covering the layer-6 lapse + the 84.852 km layer boundary
    # + the 86 km ceiling. Picked to match the user's task brief (J-R-ENV-6):
    # 71 / 75 / 80 / 84.852 / 86 km. 71 km already in CSV -- emit the other
    # four so the caller can append them.
    anchors_m = [75000.0, 80000.0, 84852.0, 86000.0]
    print("# Layer 6 + Layer 7 ISA closed-form anchors (J-R-ENV-6, 2026-06-02):")
    for h in anchors_m:
        T, p, rho, a = isa_properties(h)
        print(_format_row(h, T, p, rho, a))


if __name__ == "__main__":
    main()
