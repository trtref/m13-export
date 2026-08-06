# SPDX-License-Identifier: Apache-2.0
"""Rule #59 — unit tests for tools/regenerate_atmosphere_index.py.

J-ENV-MSIS · Phase 1. The atmosphere index gate is the last line of defense for
the frozen-SSOT contract (Rule #67/#68). If the gate itself is wrong, a tampered
CSV or stale manifest slips through — so the gate needs its own tests.

The 5 mandatory test cases:
 1. negative   — a hand-edited CSV (seal mismatch) is detected.
 2. positive   — a freshly generated profile validates and yields a manifest entry.
 3. allow-list — n/a (no exceptions file); instead: profile_id must match folder.
 4. edge case  — missing files, bad header, <2 rows, bad validation level.
 5. smoke      — the gate runs --check against the live repo profiles and passes.
"""
from __future__ import annotations

import hashlib
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "regenerate_atmosphere_index.py"
LIVE_PROFILES = REPO_ROOT / "web" / "public" / "data" / "atmosphere_profiles"

_HEADER = (
    "altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s,"
    "wind_north_m_s,wind_east_m_s,wind_down_m_s"
)
_GOOD_ROWS = "0,101325,288.15,1.225,340.29,0,0,0\n1000,89876,281.65,1.1117,336.43,0,0,0\n"


def _load_gate():
    spec = importlib.util.spec_from_file_location("regen_atm_index", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gate = _load_gate()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_profile(base: Path, name: str, *, csv_text: str, sha: str | None = None,
                   extra_prov: str = "") -> Path:
    pdir = base / name
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "atmosphere_table.csv").write_text(csv_text, encoding="utf-8")
    sealed = sha if sha is not None else _sha(csv_text)
    prov = (
        "schema_version: 1\n"
        f"profile_id: {name}\n"
        "model: nrlmsise00\n"
        "wind_model: simple\n"
        "wind_is_estimate: true\n"
        "lat_deg: 40\n"
        "f107: 140\n"
        "f107a: 135\n"
        "ap: 15\n"
        "physical_validation_level: climatology_msis\n"
        f"sha256: {sealed}\n"
        + extra_prov
    )
    (pdir / "provenance.yaml").write_text(prov, encoding="utf-8")
    return pdir


# ---------------------------------------------------------------------------
# 1. negative — seal mismatch
# ---------------------------------------------------------------------------
def test_hand_edited_csv_trips_seal(tmp_path):
    csv_text = _HEADER + "\n" + _GOOD_ROWS
    # Seal against the ORIGINAL, then tamper the CSV.
    original_sha = _sha(csv_text)
    tampered = csv_text.replace("1.225", "9.999")
    _write_profile(tmp_path, "bad", csv_text=tampered, sha=original_sha)
    with pytest.raises(gate.ProfileError, match="do not match sealed"):
        gate.validate_profile(tmp_path / "bad")


# ---------------------------------------------------------------------------
# 2. positive — good profile validates
# ---------------------------------------------------------------------------
def test_good_profile_validates(tmp_path):
    csv_text = _HEADER + "\n" + _GOOD_ROWS
    _write_profile(tmp_path, "good", csv_text=csv_text)
    entry = gate.validate_profile(tmp_path / "good")
    assert entry["id"] == "good"
    assert entry["model"] == "nrlmsise00"
    assert entry["wind_is_estimate"] is True
    assert entry["f107"] == 140
    assert entry["f107a"] == 135
    assert entry["ap"] == 15
    assert entry["row_count"] == 2
    assert entry["sha256"] == _sha(csv_text)


def test_build_index_deterministic(tmp_path):
    csv_text = _HEADER + "\n" + _GOOD_ROWS
    _write_profile(tmp_path, "a", csv_text=csv_text)
    _write_profile(tmp_path, "b", csv_text=csv_text)
    idx1 = gate.build_index(tmp_path)
    idx2 = gate.build_index(tmp_path)
    assert gate._serialise(idx1) == gate._serialise(idx2)
    assert [p["id"] for p in idx1["profiles"]] == ["a", "b"]


# ---------------------------------------------------------------------------
# 3. profile_id must match folder name
# ---------------------------------------------------------------------------
def test_profile_id_folder_mismatch(tmp_path):
    csv_text = _HEADER + "\n" + _GOOD_ROWS
    pdir = tmp_path / "folder_x"
    pdir.mkdir()
    (pdir / "atmosphere_table.csv").write_text(csv_text, encoding="utf-8")
    (pdir / "provenance.yaml").write_text(
        "schema_version: 1\nprofile_id: WRONG\nmodel: nrlmsise00\n"
        "wind_model: simple\nphysical_validation_level: climatology_msis\n"
        f"sha256: {_sha(csv_text)}\n",
        encoding="utf-8",
    )
    with pytest.raises(gate.ProfileError, match="profile_id"):
        gate.validate_profile(pdir)


# ---------------------------------------------------------------------------
# 4. edge cases
# ---------------------------------------------------------------------------
def test_missing_csv(tmp_path):
    pdir = tmp_path / "nocsv"
    pdir.mkdir()
    (pdir / "provenance.yaml").write_text("schema_version: 1\n", encoding="utf-8")
    with pytest.raises(gate.ProfileError, match="missing atmosphere_table.csv"):
        gate.validate_profile(pdir)


def test_missing_provenance(tmp_path):
    pdir = tmp_path / "noprov"
    pdir.mkdir()
    (pdir / "atmosphere_table.csv").write_text(_HEADER + "\n" + _GOOD_ROWS, encoding="utf-8")
    with pytest.raises(gate.ProfileError, match="missing provenance.yaml"):
        gate.validate_profile(pdir)


def test_bad_csv_header(tmp_path):
    bad = "alt,p,t\n0,1,2\n1,2,3\n"
    _write_profile(tmp_path, "hdr", csv_text=bad)
    with pytest.raises(gate.ProfileError, match="CSV header mismatch"):
        gate.validate_profile(tmp_path / "hdr")


def test_too_few_rows(tmp_path):
    one_row = _HEADER + "\n0,101325,288.15,1.225,340.29,0,0,0\n"
    _write_profile(tmp_path, "onerow", csv_text=one_row)
    with pytest.raises(gate.ProfileError, match=">= 2 data rows"):
        gate.validate_profile(tmp_path / "onerow")


def test_bad_validation_level(tmp_path):
    csv_text = _HEADER + "\n" + _GOOD_ROWS
    pdir = tmp_path / "badlvl"
    pdir.mkdir()
    (pdir / "atmosphere_table.csv").write_text(csv_text, encoding="utf-8")
    (pdir / "provenance.yaml").write_text(
        "schema_version: 1\nprofile_id: badlvl\nmodel: nrlmsise00\n"
        "wind_model: simple\nphysical_validation_level: made_up\n"
        f"sha256: {_sha(csv_text)}\n",
        encoding="utf-8",
    )
    with pytest.raises(gate.ProfileError, match="physical_validation_level"):
        gate.validate_profile(pdir)


def test_msis_profile_requires_all_space_weather_generation_inputs(tmp_path):
    csv_text = _HEADER + "\n" + _GOOD_ROWS
    pdir = tmp_path / "missing_f107a"
    pdir.mkdir()
    (pdir / "atmosphere_table.csv").write_text(csv_text, encoding="utf-8")
    (pdir / "provenance.yaml").write_text(
        "schema_version: 1\nprofile_id: missing_f107a\nmodel: nrlmsise00\n"
        "wind_model: simple\nwind_is_estimate: true\n"
        "f107: 140\nap: 15\nphysical_validation_level: climatology_msis\n"
        f"sha256: {_sha(csv_text)}\n",
        encoding="utf-8",
    )
    with pytest.raises(gate.ProfileError, match="f107, f107a, and ap"):
        gate.validate_profile(pdir)


def test_missing_required_key(tmp_path):
    csv_text = _HEADER + "\n" + _GOOD_ROWS
    pdir = tmp_path / "nokey"
    pdir.mkdir()
    (pdir / "atmosphere_table.csv").write_text(csv_text, encoding="utf-8")
    (pdir / "provenance.yaml").write_text(
        f"schema_version: 1\nprofile_id: nokey\nmodel: nrlmsise00\nsha256: {_sha(csv_text)}\n",
        encoding="utf-8",
    )
    with pytest.raises(gate.ProfileError, match="missing key"):
        gate.validate_profile(pdir)


def test_layered_profile_sidecar_tamper_trips_seal(tmp_path):
    source = LIVE_PROFILES / "raj_v4_bl5t1_legacy"
    if not source.exists():
        pytest.skip("Raj-v4 layered profile not generated")
    copied = tmp_path / source.name
    shutil.copytree(source, copied)
    layers = copied / "legacy_layers.csv"
    layers.write_text(
        layers.read_text(encoding="utf-8").replace(
            "315.1875", "999.0", 1
        ),
        encoding="utf-8",
    )
    with pytest.raises(gate.ProfileError, match="legacy_layers_sha256"):
        gate.validate_profile(copied)


def test_layered_profile_bundle_must_cover_all_runtime_files(tmp_path):
    source = LIVE_PROFILES / "raj_v4_bl5t1_legacy"
    if not source.exists():
        pytest.skip("Raj-v4 layered profile not generated")
    copied = tmp_path / source.name
    shutil.copytree(source, copied)
    provenance = copied / "provenance.yaml"
    provenance.write_text(
        provenance.read_text(encoding="utf-8").replace(
            "bundle_sha256: ",
            "bundle_sha256: " + "0" * 64 + " # replaced ",
            1,
        ),
        encoding="utf-8",
    )
    with pytest.raises(gate.ProfileError, match="bundle_sha256"):
        gate.validate_profile(copied)


# ---------------------------------------------------------------------------
# 5. smoke — live repo passes
# ---------------------------------------------------------------------------
def test_live_repo_check_passes():
    if not LIVE_PROFILES.exists():
        pytest.skip("atmosphere_profiles not generated")
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"live --check failed:\nstdout={result.stdout}\nstderr={result.stderr}"
    )
