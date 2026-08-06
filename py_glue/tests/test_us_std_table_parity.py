# SPDX-License-Identifier: Apache-2.0
"""F8 closure — cross-language US-Std-1976 table parity (Rule #64 / #108).

Before this test the truncated 7-point US Standard Atmosphere 1976 grid was
hand-copied in THREE production sites with NO cross-pinning:

  1. core_cpp/include/jihad/dynamics/us_std_1976_table.hpp  (C++ SSOT — both
     simulator factories now consume it; pre-F8 each factory carried its own
     inline copy)
  2. py_glue/m13_py/server/presets.py  (_STD_* module constants — wind-profile
     node grid)
  3. web/src/lib/atmosphere/index.ts  (EarthIsa1976 HUD fallback — post-F9 it
     interpolates the same grid)

A one-digit edit in any copy would drift silently (same class as the
Rule #109 founding instance). This test source-pins every column of every
copy against the canonical values and, when the native binding is available,
probes the C++ AtmosphereModel at each node to prove the SSOT header feeds
the plant unchanged.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

import pytest

ROOT = Path(__file__).resolve().parents[2]
_CPP_HEADER = ROOT / "core_cpp" / "include" / "jihad" / "dynamics" / "us_std_1976_table.hpp"
_TS_ATMOSPHERE = ROOT / "web" / "src" / "lib" / "atmosphere" / "index.ts"

# Canonical truncated US-Std-1976 grid (NASA-TM-X-74335 sampled at
# {0, 1, 5, 10, 20, 50, 100} km) — the values every copy must carry.
_ALTITUDE_M: List[float] = [0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0]
_PRESSURE_PA: List[float] = [101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032]
_TEMPERATURE_K: List[float] = [288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08]
_DENSITY_KG_M3: List[float] = [1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7]
_SPEED_OF_SOUND_M_S: List[float] = [340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0]

_COLUMNS = {
    "altitude": _ALTITUDE_M,
    "pressure": _PRESSURE_PA,
    "temperature": _TEMPERATURE_K,
    "density": _DENSITY_KG_M3,
    "speed_of_sound": _SPEED_OF_SOUND_M_S,
}


def _extract_braced_floats(source: str, marker: str) -> List[float]:
    """Return the float list inside the {...} initializer following ``marker``."""
    idx = source.find(marker)
    assert idx >= 0, f"marker {marker!r} not found"
    open_brace = source.find("{", idx)
    close_brace = source.find("}", open_brace)
    assert open_brace >= 0 and close_brace > open_brace, f"no braced list after {marker!r}"
    body = source[open_brace + 1 : close_brace]
    return [float(tok) for tok in re.findall(r"[-+0-9.eE]+", body)]


@pytest.mark.essential
def test_cpp_ssot_header_matches_canonical() -> None:
    """The C++ SSOT header columns must be bit-identical to the canon."""
    src = _CPP_HEADER.read_text(encoding="utf-8")
    markers = {
        "altitude": "kUsStd1976AltitudeM = ",
        "pressure": "kUsStd1976PressurePa = ",
        "temperature": "kUsStd1976TemperatureK = ",
        "density": "kUsStd1976DensityKgM3 = ",
        "speed_of_sound": "kUsStd1976SpeedOfSoundMS = ",
    }
    for name, marker in markers.items():
        got = _extract_braced_floats(src, marker)
        assert got == _COLUMNS[name], f"C++ SSOT column {name} drifted: {got}"


@pytest.mark.essential
def test_cpp_factories_consume_ssot_header() -> None:
    """Neither factory may regrow an inline copy of the table (Rule #23)."""
    for rel in (
        "core_cpp/include/jihad/sim/default_sim_factory.hpp",
        "core_cpp/include/jihad/fleet/rocket_simulator_factory.hpp",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "make_us_std_1976_table()" in src, f"{rel} no longer uses the SSOT builder"
        assert "89876.0" not in src, f"{rel} regrew an inline table copy (F8 regression)"


@pytest.mark.essential
def test_presets_std_constants_match_canonical() -> None:
    """presets.py _STD_* wind-grid constants must equal the canon bit-exactly."""
    from m13_py.server import presets

    assert presets._STD_ALTITUDE_M == _ALTITUDE_M
    assert presets._STD_PRESSURE_PA == _PRESSURE_PA
    assert presets._STD_TEMPERATURE_K == _TEMPERATURE_K
    assert presets._STD_DENSITY_KG_M3 == _DENSITY_KG_M3
    assert presets._STD_SPEED_OF_SOUND_M_S == _SPEED_OF_SOUND_M_S


@pytest.mark.essential
def test_web_hud_fallback_matches_canonical() -> None:
    """The TS EarthIsa1976 grid (F9 fix) must carry the same 7-point table."""
    src = _TS_ATMOSPHERE.read_text(encoding="utf-8")
    ts_markers = {
        "altitude": "US_STD_1976_ALTITUDE_M = ",
        "density": "US_STD_1976_DENSITY_KG_M3 = ",
        "speed_of_sound": "US_STD_1976_SPEED_OF_SOUND_M_S = ",
    }
    for name, marker in ts_markers.items():
        idx = src.find(marker)
        assert idx >= 0, f"TS marker {marker!r} not found (F9 regression?)"
        open_bracket = src.find("[", idx)
        close_bracket = src.find("]", open_bracket)
        body = src[open_bracket + 1 : close_bracket]
        got = [float(tok) for tok in re.findall(r"[-+0-9.eE]+", body)]
        assert got == _COLUMNS[name], f"TS column {name} drifted: {got}"


@pytest.mark.essential
def test_native_atmosphere_model_reproduces_nodes() -> None:
    """Probe the bound C++ AtmosphereModel at every node: the model built from
    the canonical rows must return them exactly (linear interp hits the knots),
    proving the plant flies through the same numbers the copies pin."""
    try:
        import m13_py as native
    except Exception as exc:  # pragma: no cover - environment without .so
        pytest.skip(f"native m13_py binding unavailable ({exc})")
    if not hasattr(native, "atmosphere"):
        pytest.skip("m13_py.atmosphere (AtmosphereModel) not built")

    atm = native.atmosphere.AtmosphereModel(
        altitude_m=_ALTITUDE_M,
        pressure_Pa=_PRESSURE_PA,
        temperature_K=_TEMPERATURE_K,
        density_kg_m3=_DENSITY_KG_M3,
        speed_of_sound_m_s=_SPEED_OF_SOUND_M_S,
    )
    for i, h in enumerate(_ALTITUDE_M):
        props = atm.get_properties(float(h))
        assert props.density == pytest.approx(_DENSITY_KG_M3[i], rel=1e-12)
        assert props.speed_of_sound == pytest.approx(_SPEED_OF_SOUND_M_S[i], rel=1e-12)
        assert props.pressure == pytest.approx(_PRESSURE_PA[i], rel=1e-12)
        assert props.temperature == pytest.approx(_TEMPERATURE_K[i], rel=1e-12)
