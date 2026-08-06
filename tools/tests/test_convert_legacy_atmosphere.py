# SPDX-License-Identifier: Apache-2.0
"""Tests for the Raj-v4 ATMO.BIN → modern sealed-profile converter."""

from __future__ import annotations

import importlib.util
import json
import math
import struct
import sys
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "convert_legacy_atmosphere.py"
LIVE_PROFILE = REPO_ROOT / "web/public/data/atmosphere_profiles/raj_v4_bl5t1_legacy"


def _load_tool():
    spec = importlib.util.spec_from_file_location("convert_legacy_atmosphere", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def _layer_altitudes() -> list[float]:
    return (
        [float(value) for value in range(0, 11001, 250)]
        + [float(value) for value in range(11500, 32001, 500)]
        + [float(value) for value in range(33000, 90001, 1000)]
        + [float(value) for value in range(92000, 116001, 2000)]
    )


def _write_source_fixture(root: Path) -> None:
    altitudes = _layer_altitudes()
    assert len(altitudes) == tool.LAYER_COUNT
    rows = []
    for _table in range(tool.TABLE_COUNT):
        rows.extend(
            (altitude, 300.0, 101300.0 * math.exp(-altitude / 8500.0)) for altitude in altitudes
        )
    flat = [value for row in rows for value in row]
    (root / "ATMO.BIN").write_bytes(struct.pack(f"<{len(flat)}f", *flat))
    (root / "ATMOSP.CPP").write_text("void atmosp_reference();\n", encoding="utf-8")
    (root / "M273N.CPP").write_text(
        "// main1 //t4 override: Hlf=2200; Latlf=15.333333*d2r; Longlf=44.183333*d2r;\n",
        encoding="utf-8",
    )
    case_dir = root / tool.REFERENCE_CASE_NAME
    case_dir.mkdir()
    indexed_values = {index: 0.0 for index in range(1, 36)}
    indexed_values.update({1: 1807.0, 2: 16.457392, 3: 44.115439, 22: 25.0, 23: 2.0})
    (case_dir / "laun.dat").write_text(
        "".join(f"{index:3d}  {value:.8e}\n" for index, value in indexed_values.items()),
        encoding="utf-8",
    )


def test_converter_selects_tropical_table_zero_and_preserves_float32_adjustment(tmp_path):
    _write_source_fixture(tmp_path)
    initialization = tool.load_reference_initialization(
        tmp_path / tool.REFERENCE_CASE_NAME / "laun.dat"
    )
    layers, table_index = tool.load_adjusted_layers(tmp_path / "ATMO.BIN", initialization)
    assert table_index == 0
    assert len(layers) == 158
    assert layers[44][1] == pytest.approx(300.0, abs=1e-6)
    assert layers[0][1] != 300.0
    assert struct.unpack("<f", struct.pack("<f", layers[0][1]))[0] == layers[0][1]


def test_converter_seals_all_runtime_files_in_bundle(tmp_path):
    _write_source_fixture(tmp_path)
    reference_laun = tmp_path / tool.REFERENCE_CASE_NAME / "laun.dat"
    outputs = tool.build_outputs(tmp_path, reference_laun)
    provenance = yaml.safe_load(outputs["provenance.yaml"])
    config = json.loads(outputs["legacy_config.json"])
    assert set(outputs) == {
        "atmosphere_table.csv",
        "legacy_layers.csv",
        "legacy_config.json",
        "provenance.yaml",
    }
    assert config["evaluator"] == tool.EVALUATOR
    assert config["reference_initialization"]["selected_table_index"] == 0
    # The executed binary overrides the laun.dat geodetics unconditionally
    # (M273N.CPP::main1 //t4) — the sealed anchor must be the flown one.
    assert config["reference_initialization"]["launch_latitude_deg"] == 15.333333
    assert config["reference_initialization"]["launch_altitude_m"] == 2200.0
    authored = config["reference_initialization"]["authored_laun_dat"]
    assert authored["launch_altitude_m"] == 1807.0
    assert authored["launch_latitude_deg"] == 16.457392
    assert "reference_laun_sha256" in config["source"]
    assert "m273n_cpp_sha256" in config["source"]
    assert provenance["source_m273n_cpp_sha256"] == config["source"]["m273n_cpp_sha256"]
    assert provenance["physical_validation_level"] == "legacy_software_reference"
    assert provenance["bundle_sha256"] == tool._bundle_sha256(
        {
            "atmosphere_table.csv": provenance["sha256"],
            "legacy_config.json": provenance["legacy_config_sha256"],
            "legacy_layers.csv": provenance["legacy_layers_sha256"],
        }
    )


def test_live_profile_pins_bl5t1_oracle_reference_values():
    rows = (LIVE_PROFILE / "atmosphere_table.csv").read_text(encoding="utf-8").splitlines()
    # The launch anchor is the executed main1 override altitude (2200 m), not
    # the authored laun.dat 1807 m (J-FRG-PLANT-ISOLATION).
    row_anchor = next(row for row in rows[1:] if row.startswith("2200,"))
    altitude, pressure, temperature, density, speed, wn, we, wd = map(float, row_anchor.split(","))
    assert altitude == 2200.0
    assert temperature == pytest.approx(298.15, abs=0.1)
    assert pressure > 0.0
    assert density > 0.0
    assert speed > 0.0
    assert (wn, we, wd) == (0.0, 0.0, 0.0)


def test_reference_initialization_fails_loudly_when_required_field_is_missing(tmp_path):
    laun_dat = tmp_path / "laun.dat"
    laun_dat.write_text("1 1807\n2 16.457392\n3 44.115439\n22 25\n", encoding="utf-8")
    with pytest.raises(ValueError, match="23"):
        tool.load_reference_initialization(laun_dat)
