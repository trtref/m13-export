"""J-ENV-MSIS — Empirical-atmosphere profile loader parity + seal tests.

The frozen MSIS/ISA CSV library (``web/public/data/atmosphere_profiles/``) is
the single produced artefact (D3 — no analytic MSIS port). C++, Python (via
pybind) and WASM all consume the SAME columns through the SAME
``AtmosphereModel``. This suite proves the Python server-side loader:

  * reads the committed CSV and reproduces its grid-node values bit-exactly
    through the C++ ``AtmosphereModel`` (Rule #14 — the consumer is shared, so
    "parity" is CSV-node → model-output fidelity, ULP-0 at the nodes);
  * verifies the SHA-256 seal and FAILS LOUD on a tampered table
    (Rule #67/#68 / #13);
  * echoes the sealed provenance subset for the RunResponse (Rule #36/#88);
  * threads the Tier-2 density offset uniformly (Rule #20 — 0.0 bit-exact);
  * keeps the ISA path bit-exact when no profile is selected.

@req SR-ENV-ATM-MSIS-001
"""
from __future__ import annotations

import math
import shutil
import struct
from pathlib import Path

import pytest

import m13_py
from m13_py.server import presets as P


_PROFILES_DIR = (
    Path(__file__).resolve().parents[2]
    / "web" / "public" / "data" / "atmosphere_profiles"
)

# Every committed profile id (folder name under the SSOT tree).
_ALL_PROFILE_IDS = sorted(
    d.name
    for d in _PROFILES_DIR.iterdir()
    if d.is_dir() and not d.name.startswith("_")
) if _PROFILES_DIR.is_dir() else []


def _bits(x: float) -> int:
    """IEEE-754 bit pattern for a bit-exact float comparison (ULP-0)."""
    return struct.unpack("<q", struct.pack("<d", float(x)))[0]


def _read_csv_columns(profile_id: str):
    """Parse the committed CSV independently of the loader (oracle)."""
    csv_path = _PROFILES_DIR / profile_id / "atmosphere_table.csv"
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    header = [c.strip() for c in lines[0].split(",")]
    rows = [
        [float(c) for c in ln.split(",")]
        for ln in lines[1:]
        if ln.strip()
    ]
    cols = {name: [r[i] for r in rows] for i, name in enumerate(header)}
    return cols


# ---------------------------------------------------------------------------
# Discovery — the suite must actually exercise the committed library.
# ---------------------------------------------------------------------------
def test_profiles_present():
    assert _PROFILES_DIR.is_dir(), f"missing profile tree {_PROFILES_DIR}"
    assert "isa_standard" in _ALL_PROFILE_IDS
    assert "m397_hl2t16_legacy" in _ALL_PROFILE_IDS
    assert "raj_v4_bl5t1_legacy" in _ALL_PROFILE_IDS
    # At least one MSIS climatology profile must exist.
    assert any(pid != "isa_standard" for pid in _ALL_PROFILE_IDS)


# ---------------------------------------------------------------------------
# Node fidelity — the C++ AtmosphereModel reproduces the CSV values exactly
# at every tabulated altitude (ULP-0). This is the shared-consumer parity:
# whatever loads the CSV (C++/Py/WASM) gets these same node values.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("profile_id", _ALL_PROFILE_IDS)
def test_csv_node_values_reproduced_bit_exact(profile_id: str):
    cols = _read_csv_columns(profile_id)
    model = P._atmosphere_from_profile(profile_id)
    alt = cols["altitude_m"]
    # Sample AT each grid node — linear interpolation returns the node value
    # exactly there, so the model output must equal the CSV cell bit-for-bit.
    for i, h in enumerate(alt):
        props = model.get_properties(h)
        assert _bits(props.pressure) == _bits(cols["pressure_Pa"][i]), (
            f"{profile_id} pressure @ {h} m"
        )
        assert _bits(props.temperature) == _bits(cols["temperature_K"][i]), (
            f"{profile_id} temperature @ {h} m"
        )
        assert _bits(props.density) == _bits(cols["density_kg_m3"][i]), (
            f"{profile_id} density @ {h} m"
        )
        assert _bits(props.speed_of_sound) == _bits(
            cols["speed_of_sound_m_s"][i]
        ), f"{profile_id} speed_of_sound @ {h} m"


@pytest.mark.parametrize("profile_id", _ALL_PROFILE_IDS)
def test_profile_physically_valid(profile_id: str):
    cols = _read_csv_columns(profile_id)
    model = P._atmosphere_from_profile(profile_id)
    for h in cols["altitude_m"]:
        props = model.get_properties(h)
        assert props.density > 0.0
        assert props.temperature > 1.0
        assert props.pressure > 0.0
        assert props.speed_of_sound > 0.0


# ---------------------------------------------------------------------------
# Dynamic ceiling — an MSIS profile extends far past the legacy 100 km table.
# ---------------------------------------------------------------------------
def test_msis_profile_reaches_400km():
    model = P._atmosphere_from_profile("midlat_avg_solaravg")
    assert model.max_altitude == pytest.approx(400000.0)
    # A query near the ceiling interpolates a real (thin) density.
    props = model.get_properties(300000.0)
    assert 0.0 < props.density < 1e-6


# ---------------------------------------------------------------------------
# Provenance echo (Rule #36/#88).
# ---------------------------------------------------------------------------
def test_provenance_echo_msis():
    prov = P.atmosphere_profile_provenance("midlat_avg_solaravg")
    assert prov["profile_id"] == "midlat_avg_solaravg"
    assert prov["model"] == "nrlmsise00"
    assert prov["f107"] == 140
    assert prov["ap"] == 15
    assert prov["physical_validation_level"] == "climatology_msis"
    assert prov["wind_model"] == "simple"
    assert prov["wind_is_estimate"] is True
    assert len(str(prov["sha256"])) == 64


def test_provenance_echo_isa():
    prov = P.atmosphere_profile_provenance("isa_standard")
    assert prov["model"] == "us_std_1976"
    assert prov["physical_validation_level"] == "standard_isa"
    # ISA has no space weather.
    assert prov["f107"] is None
    assert prov["ap"] is None


def test_provenance_echo_raj_v4_layered_bundle():
    prov = P.atmosphere_profile_provenance(
        "raj_v4_bl5t1_legacy", launch_altitude_m=2274.004798560012
    )
    assert prov["model"] == "legacy_raj_atmosp"
    assert prov["evaluator"] == "legacy_layered_raj_v4"
    assert prov["physical_validation_level"] == "legacy_software_reference"
    assert len(prov["bundle_sha256"]) == 64
    assert prov["surface_anchor_mode"] == "mission_launch"
    assert prov["surface_anchor_altitude_m"] == pytest.approx(2274.004798560012)
    assert prov["surface_anchor_temperature_K"] == pytest.approx(298.15)


def test_provenance_echo_m397_hl2t16_layered_bundle():
    prov = P.atmosphere_profile_provenance(
        "m397_hl2t16_legacy", launch_altitude_m=1500.0
    )
    assert prov["model"] == "legacy_m397_atmosp"
    assert prov["evaluator"] == "legacy_layered_raj_v4"
    assert prov["physical_validation_level"] == "legacy_software_reference"
    assert len(prov["bundle_sha256"]) == 64
    assert prov["surface_anchor_mode"] == "mission_launch"
    assert prov["surface_anchor_altitude_m"] == pytest.approx(1500.0)
    assert prov["surface_anchor_temperature_K"] == pytest.approx(298.15)


def test_raj_v4_runtime_reanchors_lower_layers_without_mutating_sealed_payload():
    profile_id = "raj_v4_bl5t1_legacy"
    _cols, prov = P._load_atmosphere_profile_raw(profile_id)
    layers, config = P._load_legacy_atmosphere_payload(
        profile_id,
        prov["sha256"],
        prov["legacy_layers_sha256"],
        prov["legacy_config_sha256"],
        prov["bundle_sha256"],
    )
    original_temperatures = tuple(layers[1])
    launch_altitude_m = 2274.004798560012
    adjusted = P._reanchor_legacy_temperature_layers(
        layers, config["reference_initialization"], launch_altitude_m
    )
    surface_temperature_K = 298.15
    slope = (layers[1][44] - surface_temperature_K) / (
        layers[0][44] - launch_altitude_m
    )
    for index in (0, 8, 17, 43, 44):
        expected = float(
            P.np.float32(
                surface_temperature_K
                + slope * (layers[0][index] - launch_altitude_m)
            )
        )
        assert adjusted[1][index] == expected
    assert adjusted[1][45:] == layers[1][45:]
    assert layers[1] == original_temperatures


def test_raj_v4_launch_anchor_influences_model_and_is_a_b_a_deterministic():
    profile_id = "raj_v4_bl5t1_legacy"
    reference = P._atmosphere_from_profile(profile_id, launch_altitude_m=2200.0)
    moved_a = P._atmosphere_from_profile(
        profile_id, launch_altitude_m=2274.004798560012
    )
    moved_b = P._atmosphere_from_profile(
        profile_id, launch_altitude_m=2274.004798560012
    )
    reference_again = P._atmosphere_from_profile(
        profile_id, launch_altitude_m=2200.0
    )
    sample_altitude_m = 2274.004798560012
    ref_props = reference.get_properties(sample_altitude_m)
    moved_a_props = moved_a.get_properties(sample_altitude_m)
    moved_b_props = moved_b.get_properties(sample_altitude_m)
    ref_again_props = reference_again.get_properties(sample_altitude_m)
    assert moved_a_props.temperature != ref_props.temperature
    assert moved_a_props.temperature == moved_b_props.temperature
    assert moved_a_props.pressure == moved_b_props.pressure
    assert ref_props.temperature == ref_again_props.temperature
    assert ref_props.pressure == ref_again_props.pressure


def test_raj_v4_profile_uses_exact_layered_evaluator():
    model = P._atmosphere_from_profile("raj_v4_bl5t1_legacy")
    assert model.uses_legacy_layered_evaluator is True
    expected = {
        0.0: (315.1875, 101300.0, 1.1196396267623079),
        2200.0: (
            298.1953199078776,
            78669.19557918285,
            0.919055391839626,
        ),
        10000.0: (
            238.0446543608282,
            28595.03728929054,
            0.4184754980966409,
        ),
        80000.0: (
            184.75970013855124,
            1.1064444648883311,
            2.0862203276142295e-05,
        ),
    }
    for altitude_m, (temperature, pressure, density) in expected.items():
        props = model.get_properties(altitude_m)
        assert props.temperature == pytest.approx(
            temperature, rel=0.0, abs=1e-12
        )
        assert props.pressure == pytest.approx(
            pressure, rel=0.0, abs=1e-9
        )
        assert props.density == pytest.approx(
            density, rel=0.0, abs=1e-15
        )


def test_raj_v4_reference_rejects_incompatible_surface_or_latitude():
    with pytest.raises(P.AtmosphereProfileError, match="surface-condition"):
        P._atmosphere_from_profile(
            "raj_v4_bl5t1_legacy", surface_temperature_c=25.0
        )
    with pytest.raises(
        P.AtmosphereProfileError, match="sealed for launch latitude"
    ):
        P._atmosphere_from_profile(
            "raj_v4_bl5t1_legacy", latitude_rad=math.radians(16.0)
        )


# ---------------------------------------------------------------------------
# Tier-2 density offset (Rule #20 — 0.0 bit-exact; ±frac scales uniformly).
# ---------------------------------------------------------------------------
def test_density_offset_zero_bit_exact():
    base = P._atmosphere_from_profile("midlat_avg_solaravg")
    off = P._atmosphere_from_profile(
        "midlat_avg_solaravg", density_offset_frac=0.0
    )
    for h in (0.0, 5000.0, 50000.0, 200000.0):
        assert _bits(off.get_properties(h).density) == _bits(
            base.get_properties(h).density
        )


def test_density_offset_scales_uniformly():
    base = P._atmosphere_from_profile("midlat_avg_solaravg")
    off = P._atmosphere_from_profile(
        "midlat_avg_solaravg", density_offset_frac=0.10
    )
    for h in (0.0, 5000.0, 50000.0):
        b = base.get_properties(h).density
        o = off.get_properties(h).density
        assert o == pytest.approx(b * 1.10, rel=1e-12)
    # Offset must NOT perturb temperature / pressure.
    assert _bits(off.get_properties(5000.0).temperature) == _bits(
        base.get_properties(5000.0).temperature
    )


# ---------------------------------------------------------------------------
# Surface conditions still scale a chosen profile (consistency with ISA path).
# ---------------------------------------------------------------------------
def test_surface_conditions_scale_profile():
    base = P._atmosphere_from_profile("isa_standard")
    hot = P._atmosphere_from_profile(
        "isa_standard", surface_temperature_c=35.0
    )
    # A hot day (+20 C over ISA 15 C) thins the air at the surface.
    assert hot.get_properties(0.0).density < base.get_properties(0.0).density
    # ΔT = 0 (surface_temperature_c=15) is bit-exact identity.
    ident = P._atmosphere_from_profile(
        "isa_standard", surface_temperature_c=15.0
    )
    assert _bits(ident.get_properties(0.0).density) == _bits(
        base.get_properties(0.0).density
    )


# ---------------------------------------------------------------------------
# Seal + fail-loud (Rule #67/#68 / #13).
# ---------------------------------------------------------------------------
def test_tampered_csv_fails_loud(tmp_path):
    # Copy a real profile, corrupt one density cell, keep the OLD seal.
    src = _PROFILES_DIR / "isa_standard"
    dst_root = tmp_path / "atmosphere_profiles"
    dst = dst_root / "isa_standard"
    dst.mkdir(parents=True)
    prov_text = (src / "provenance.yaml").read_text(encoding="utf-8")
    csv_text = (src / "atmosphere_table.csv").read_text(encoding="utf-8")
    lines = csv_text.splitlines()
    # Corrupt the first data row's density (column index 3).
    cells = lines[1].split(",")
    cells[3] = str(float(cells[3]) * 1.5)
    lines[1] = ",".join(cells)
    (dst / "atmosphere_table.csv").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    (dst / "provenance.yaml").write_text(prov_text, encoding="utf-8")

    orig_dir = P._ATMOSPHERE_PROFILES_DIR
    P._load_atmosphere_profile_raw.cache_clear()
    try:
        P._ATMOSPHERE_PROFILES_DIR = dst_root
        with pytest.raises(P.AtmosphereProfileError, match="SHA-256 mismatch"):
            P._atmosphere_from_profile("isa_standard")
    finally:
        P._ATMOSPHERE_PROFILES_DIR = orig_dir
        P._load_atmosphere_profile_raw.cache_clear()


def test_tampered_raj_layer_sidecar_fails_loud(tmp_path):
    src = _PROFILES_DIR / "raj_v4_bl5t1_legacy"
    dst_root = tmp_path / "atmosphere_profiles"
    dst = dst_root / src.name
    shutil.copytree(src, dst)
    layers = dst / "legacy_layers.csv"
    layers.write_text(
        layers.read_text(encoding="utf-8").replace(
            "315.1875", "315.2", 1
        ),
        encoding="utf-8",
    )

    orig_dir = P._ATMOSPHERE_PROFILES_DIR
    P._load_atmosphere_profile_raw.cache_clear()
    P._load_legacy_atmosphere_payload.cache_clear()
    try:
        P._ATMOSPHERE_PROFILES_DIR = dst_root
        with pytest.raises(P.AtmosphereProfileError, match="layer SHA-256"):
            P._atmosphere_from_profile(src.name)
    finally:
        P._ATMOSPHERE_PROFILES_DIR = orig_dir
        P._load_atmosphere_profile_raw.cache_clear()
        P._load_legacy_atmosphere_payload.cache_clear()


def test_unknown_profile_fails_loud():
    with pytest.raises(P.AtmosphereProfileError, match="not found"):
        P._atmosphere_from_profile("does_not_exist_xyz")


def test_path_traversal_rejected():
    for bad in ("../../etc", "..", "a/b", "a\\b"):
        with pytest.raises(P.AtmosphereProfileError):
            P._atmosphere_from_profile(bad)


# ---------------------------------------------------------------------------
# ISA-none path stays the legacy 7-point table (bit-exact) — profile=None.
# The build path selects _standard_atmosphere when atmosphere_profile_id is
# unset; confirm the two are DIFFERENT objects (superset vs 7-point) so the
# default truly stays legacy.
# ---------------------------------------------------------------------------
def test_isa_standard_profile_is_superset_not_legacy_7point():
    legacy = P._standard_atmosphere()
    isa_profile = P._atmosphere_from_profile("isa_standard")
    # The frozen isa_standard extends to 86 km (12 rows) — a superset of the
    # legacy 7-point 100 km grid, so max_altitude differs. This documents why
    # profile=None (legacy) is the wire default, not "isa_standard".
    assert legacy.max_altitude == pytest.approx(100000.0)
    assert isa_profile.max_altitude == pytest.approx(86000.0)
