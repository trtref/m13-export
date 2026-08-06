# SPDX-License-Identifier: Apache-2.0
"""Rule #59 — unit tests for tools/msis_atmosphere_generator/generate.py.

J-ENV-MSIS · Phase 0. The generator is design_only, but its output is a frozen
SSOT consumed by the flight-path AtmosphereModel, so the generator + its seal
must be tested (Rule #59 test-the-tester).

The 5 mandatory test cases:
 1. schema     — the CSV header + provenance keys match the frozen contract.
 2. physical   — rows are altitude-ascending with ρ>0, T>1, a>1 (consumer's
                 validators would reject anything else).
 3. determinism— identical inputs → byte-identical CSV → identical SHA-256
                 (pymsis pinned), and the sealed sha256 matches the CSV bytes.
 4. fallback   — the derived-quantity helpers + HWM14→simple fallback behave
                 (no pymsis / no pyhwm2014 required for these).
 5. smoke      — the ISA-standard path emits a valid table end-to-end, and the
                 committed profiles on disk all pass their own seal.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import importlib.util
import math
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GEN_PATH = REPO_ROOT / "tools" / "msis_atmosphere_generator" / "generate.py"
PROFILES_DIR = REPO_ROOT / "web" / "public" / "data" / "atmosphere_profiles"


def _load_gen():
    spec = importlib.util.spec_from_file_location("msis_generate", GEN_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gen = _load_gen()

_HAS_PYMSIS = importlib.util.find_spec("pymsis") is not None


# ---------------------------------------------------------------------------
# 1. schema
# ---------------------------------------------------------------------------
def test_csv_columns_frozen_order():
    assert gen.CSV_COLUMNS == (
        "altitude_m",
        "pressure_Pa",
        "temperature_K",
        "density_kg_m3",
        "speed_of_sound_m_s",
        "wind_north_m_s",
        "wind_east_m_s",
        "wind_down_m_s",
    )


def test_isa_csv_header_matches_columns():
    rows = gen.isa_standard_table()
    csv_text = gen.rows_to_csv_text(rows)
    header = csv_text.splitlines()[0]
    assert header == ",".join(gen.CSV_COLUMNS)


def test_provenance_yaml_has_required_keys():
    csv_text, prov_text = gen.build_profile(
        isa_standard=True,
        date_utc=_dt.datetime(2020, 3, 20, 12, 0),
        lat_deg=40.0,
        lon_deg=0.0,
        ground_altitude_m=0.0,
        f107=140.0,
        f107a=140.0,
        ap=15.0,
        alt_min_km=0.0,
        alt_max_km=86.0,
        wind_model="none",
        model_label="isa_standard",
    )
    for key in (
        "schema_version:",
        "profile_id:",
        "model:",
        "wind_model:",
        "physical_validation_level:",
        "sha256:",
    ):
        assert key in prov_text, f"missing provenance key {key!r}"
    # ISA baseline must declare the standard_isa validation level.
    assert "physical_validation_level: standard_isa" in prov_text


# ---------------------------------------------------------------------------
# 2. physical
# ---------------------------------------------------------------------------
def _parse_csv(csv_text: str):
    lines = csv_text.strip().splitlines()
    header = lines[0].split(",")
    out = []
    for ln in lines[1:]:
        vals = [float(x) for x in ln.split(",")]
        out.append(dict(zip(header, vals)))
    return out


def test_isa_rows_physical_and_ascending():
    rows = _parse_csv(gen.rows_to_csv_text(gen.isa_standard_table()))
    assert len(rows) >= 2
    prev_alt = -math.inf
    for r in rows:
        assert r["altitude_m"] > prev_alt, "altitude must be strictly ascending"
        prev_alt = r["altitude_m"]
        assert r["density_kg_m3"] > 0.0
        assert r["temperature_K"] > 1.0
        assert r["speed_of_sound_m_s"] > 1.0
        assert r["pressure_Pa"] >= 0.0


def test_altitude_grid_ascending_and_spans_range():
    grid = gen.build_altitude_grid_m(0.0, 400.0)
    assert grid[0] == 0.0
    assert abs(grid[-1] - 400000.0) < 1.0
    for i in range(1, len(grid)):
        assert grid[i] > grid[i - 1]


def test_altitude_grid_rejects_bad_range():
    with pytest.raises(ValueError):
        gen.build_altitude_grid_m(400.0, 0.0)


# ---------------------------------------------------------------------------
# 3. determinism
# ---------------------------------------------------------------------------
def test_isa_build_is_byte_deterministic():
    kwargs = dict(
        isa_standard=True,
        date_utc=_dt.datetime(2020, 3, 20, 12, 0),
        lat_deg=40.0,
        lon_deg=0.0,
        ground_altitude_m=0.0,
        f107=140.0,
        f107a=140.0,
        ap=15.0,
        alt_min_km=0.0,
        alt_max_km=86.0,
        wind_model="none",
        model_label="isa_standard",
    )
    csv1, _ = gen.build_profile(**kwargs)
    csv2, _ = gen.build_profile(**kwargs)
    assert csv1 == csv2


def test_sealed_sha256_matches_csv_bytes():
    csv_text, prov_text = gen.build_profile(
        isa_standard=True,
        date_utc=_dt.datetime(2020, 3, 20, 12, 0),
        lat_deg=40.0,
        lon_deg=0.0,
        ground_altitude_m=0.0,
        f107=140.0,
        f107a=140.0,
        ap=15.0,
        alt_min_km=0.0,
        alt_max_km=86.0,
        wind_model="none",
        model_label="isa_standard",
    )
    expect = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()
    # extract the sha256 line
    sha_line = [ln for ln in prov_text.splitlines() if ln.startswith("sha256:")][0]
    sealed = sha_line.split(":", 1)[1].strip()
    assert sealed == expect


@pytest.mark.skipif(not _HAS_PYMSIS, reason="pymsis not installed")
def test_msis_sampling_deterministic():
    grid = gen.build_altitude_grid_m(0.0, 100.0, n_below_100=20, n_above_100=1)
    date = _dt.datetime(2020, 3, 20, 12, 0)
    rows1 = gen.sample_msis_rows(grid, date, 40.0, 0.0, 140.0, 140.0, 15.0)
    rows2 = gen.sample_msis_rows(grid, date, 40.0, 0.0, 140.0, 140.0, 15.0)
    csv1 = gen.rows_to_csv_text(rows1)
    csv2 = gen.rows_to_csv_text(rows2)
    assert csv1 == csv2
    # physical sanity of the MSIS surface row
    assert rows1[0]["density_kg_m3"] > 0.5  # sea-level ρ ~ 1.2
    assert 250.0 < rows1[0]["temperature_K"] < 320.0


# ---------------------------------------------------------------------------
# 4. fallback + derived-quantity helpers
# ---------------------------------------------------------------------------
def test_derive_pressure_ideal_gas():
    # n = 2.5e25 /m3, T = 288 K → P ≈ n k T
    p = gen.derive_pressure_pa(2.5e25, 288.0)
    assert p == pytest.approx(2.5e25 * gen.BOLTZMANN_J_PER_K * 288.0)


def test_derive_molar_mass_falls_back_on_zero_density():
    m = gen.derive_molar_mass_kg_per_kmol(1.2, 0.0)
    assert m == gen.MOLAR_MASS_SEA_LEVEL_KG_PER_KMOL


def test_derive_speed_of_sound_sea_level_reasonable():
    a = gen.derive_speed_of_sound_m_s(288.15, gen.MOLAR_MASS_SEA_LEVEL_KG_PER_KMOL)
    assert a == pytest.approx(340.29, abs=1.0)


def test_derive_speed_of_sound_rejects_bad_inputs():
    with pytest.raises(ValueError):
        gen.derive_speed_of_sound_m_s(0.0, 28.9644)
    with pytest.raises(ValueError):
        gen.derive_speed_of_sound_m_s(288.0, 0.0)


def test_simple_wind_peaks_at_tropopause():
    _, e_trop, _ = gen.simple_wind_ned(11000.0)
    _, e_ground, _ = gen.simple_wind_ned(0.0)
    _, e_high, _ = gen.simple_wind_ned(50000.0)
    assert e_trop > e_ground
    assert e_trop > e_high
    assert e_trop == pytest.approx(25.0, abs=0.5)


def test_wind_model_none_zeros_columns():
    rows = gen.isa_standard_table()
    out, eff, notes = gen.apply_wind_model(
        rows, "none", _dt.datetime(2020, 3, 20), 40.0, 0.0, 15.0, 140.0, 140.0
    )
    assert eff == "none"
    assert all(r["wind_east_m_s"] == 0.0 for r in out)


def test_wind_model_hwm14_falls_back_to_simple_when_unavailable(monkeypatch):
    # Force the HWM14 path to report "unavailable" → generator must fall back
    # to simple + emit a note (Rule #13 fail-loud fallback, never silent).
    monkeypatch.setattr(gen, "hwm14_wind_ned", lambda *a, **k: None)
    rows = gen.isa_standard_table()
    out, eff, notes = gen.apply_wind_model(
        rows, "hwm14", _dt.datetime(2020, 3, 20), 40.0, 0.0, 15.0, 140.0, 140.0
    )
    assert eff == "simple"
    assert any("fell back to simple" in n for n in notes)
    # simple wind must actually be present now
    assert any(r["wind_east_m_s"] > 0.0 for r in out)


def test_unknown_wind_model_raises():
    with pytest.raises(ValueError):
        gen.apply_wind_model(
            gen.isa_standard_table(), "typhoon",
            _dt.datetime(2020, 3, 20), 40.0, 0.0, 15.0, 140.0, 140.0,
        )


# ---------------------------------------------------------------------------
# 5. smoke — committed profiles pass their own seal
# ---------------------------------------------------------------------------
def test_committed_profiles_seal_matches_csv():
    if not PROFILES_DIR.exists():
        pytest.skip("atmosphere_profiles not generated")
    profile_dirs = [
        p for p in PROFILES_DIR.iterdir()
        if p.is_dir() and not p.name.startswith("_")
    ]
    assert profile_dirs, "no committed atmosphere profiles found"
    for pdir in profile_dirs:
        csv_path = pdir / "atmosphere_table.csv"
        prov_path = pdir / "provenance.yaml"
        assert csv_path.exists(), f"{pdir.name}: missing atmosphere_table.csv"
        assert prov_path.exists(), f"{pdir.name}: missing provenance.yaml"
        csv_bytes = csv_path.read_text(encoding="utf-8")
        actual_sha = hashlib.sha256(csv_bytes.encode("utf-8")).hexdigest()
        prov_text = prov_path.read_text(encoding="utf-8")
        sha_line = [ln for ln in prov_text.splitlines() if ln.startswith("sha256:")][0]
        sealed = sha_line.split(":", 1)[1].strip()
        assert sealed == actual_sha, (
            f"{pdir.name}: CSV bytes do not match sealed sha256 "
            f"(sealed {sealed[:12]}…, actual {actual_sha[:12]}…)"
        )
