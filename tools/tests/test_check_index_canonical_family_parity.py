# SPDX-License-Identifier: Apache-2.0
"""tools/tests/test_check_index_canonical_family_parity.py — Rule #59.

Covers the F-4 guard (``tools/check_index_canonical_family_parity.py``)
with the 5 mandatory case kinds plus a live-repo smoke test:

  1. negative — canonical drift on one rocket → exit 1
  2. negative — display-family drift → exit 1
  3. negative — missing display_family field → exit 1
  4. negative — missing canonical family field → exit 1
  5. positive — fully-aligned manifest → exit 0
  6. edge — empty index.json (zero rockets) → exit 0
  7. edge — rocket with no YAML (folder vanished mid-run) → no entry, no drift
  8. report mode — drift present but ``--report`` returns exit 0
  9. JSON mode — emits machine-readable payload with drift_count + kinds
 10. live-repo smoke — the real catalog passes the gate
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

THIS_DIR = Path(__file__).resolve().parent
TOOLS_DIR = THIS_DIR.parent
GATE_PATH = TOOLS_DIR / "check_index_canonical_family_parity.py"

assert GATE_PATH.is_file(), f"Gate script not found at {GATE_PATH}"


def _load_module():
    """Dynamically import the gate module so we can call find_drifts() directly.

    The module uses ``@dataclass``, and CPython's dataclass machinery looks
    up the owning module via ``sys.modules[cls.__module__]`` — so we must
    register the module in ``sys.modules`` BEFORE ``exec_module``. Without
    this, dataclass decoration raises ``AttributeError: 'NoneType' object
    has no attribute '__dict__'`` (collected during pytest import).
    Also ensure ``tools/`` is on ``sys.path`` so the gate's
    ``from regenerate_index_json import ...`` import resolves.
    """
    sys.path.insert(0, str(TOOLS_DIR))
    module_name = "check_index_canonical_family_parity"
    spec = importlib.util.spec_from_file_location(module_name, GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod  # ← dataclass needs this
    spec.loader.exec_module(mod)
    return mod


GATE = _load_module()


def _seed_minimal_rocket(
    base: Path,
    rocket_id: str,
    canonical_family: str,
) -> Path:
    """Write a minimal rocket_properties.yaml with the given canonical family."""
    folder = base / rocket_id
    folder.mkdir(parents=True, exist_ok=True)
    yml = folder / "rocket_properties.yaml"
    payload = {
        "schema_version": {"major": 2, "minor": 0},
        "meta": {
            "id": rocket_id,
            "display_name": rocket_id.replace("_", " ").title(),
            "family": canonical_family,
        },
        "geometry": {"length_m": 1.0, "diameter_m": 0.1},
        "stages": [{"id": "stage_0", "name": "Stage 0"}],
    }
    yml.write_text(yaml.safe_dump(payload, sort_keys=False))
    return folder


def _seed_index(
    base: Path,
    *,
    rocket_id: str,
    family_in_index: str | None,
    display_family_in_index: str | None,
) -> None:
    """Write index.json with optional canonical / display fields."""
    entry: dict = {
        "id": rocket_id,
        "name": rocket_id,
        "config": "tail",
        "stages": 1,
        "status": "draft",
    }
    if family_in_index is not None:
        entry["family"] = family_in_index
    if display_family_in_index is not None:
        entry["display_family"] = display_family_in_index
    (base / "index.json").write_text(
        json.dumps({"rockets": [entry], "version": 1}, indent=2, sort_keys=True)
    )


# ───────────────────────── 1. negative — canonical drift ──────────────────────
def test_negative_canonical_drift_detected(tmp_path: Path) -> None:
    _seed_minimal_rocket(tmp_path, "fake_atgm", "anti_tank_atgm")
    _seed_index(
        tmp_path,
        rocket_id="fake_atgm",
        family_in_index="tactical",  # bucket — wrong, must mirror YAML canonical
        display_family_in_index="tactical",
    )
    drifts = GATE.find_drifts(tmp_path)
    assert len(drifts) == 1
    assert drifts[0].kind == "canonical_drift"
    assert drifts[0].yaml_family == "anti_tank_atgm"
    assert drifts[0].index_family == "tactical"


# ───────────────────────── 2. negative — display drift ────────────────────────
def test_negative_display_drift_detected(tmp_path: Path) -> None:
    _seed_minimal_rocket(tmp_path, "fake_atgm", "anti_tank_atgm")
    _seed_index(
        tmp_path,
        rocket_id="fake_atgm",
        family_in_index="anti_tank_atgm",  # canonical OK
        display_family_in_index="glide",  # wrong bucket projection
    )
    drifts = GATE.find_drifts(tmp_path)
    assert len(drifts) == 1
    assert drifts[0].kind == "display_drift"
    assert drifts[0].expected_display_family == "tactical"
    assert drifts[0].index_display_family == "glide"


# ───────────────────────── 3. negative — missing display ──────────────────────
def test_negative_missing_display_family(tmp_path: Path) -> None:
    _seed_minimal_rocket(tmp_path, "fake_atgm", "anti_tank_atgm")
    _seed_index(
        tmp_path,
        rocket_id="fake_atgm",
        family_in_index="anti_tank_atgm",
        display_family_in_index=None,  # field omitted
    )
    drifts = GATE.find_drifts(tmp_path)
    assert len(drifts) == 1
    assert drifts[0].kind == "missing_display"


# ───────────────────────── 4. negative — missing canonical ────────────────────
def test_negative_missing_canonical_family(tmp_path: Path) -> None:
    _seed_minimal_rocket(tmp_path, "fake_atgm", "anti_tank_atgm")
    _seed_index(
        tmp_path,
        rocket_id="fake_atgm",
        family_in_index=None,  # canonical field omitted
        display_family_in_index="tactical",
    )
    drifts = GATE.find_drifts(tmp_path)
    assert len(drifts) == 1
    assert drifts[0].kind == "missing_canonical"


# ───────────────────────── 5. positive — fully aligned ────────────────────────
def test_positive_fully_aligned(tmp_path: Path) -> None:
    _seed_minimal_rocket(tmp_path, "fake_glide", "hypersonic_glide_vehicle")
    _seed_minimal_rocket(tmp_path, "fake_atgm", "anti_tank_atgm")
    # Both correct entries.
    payload = {
        "rockets": [
            {
                "id": "fake_atgm",
                "name": "fake_atgm",
                "config": "tail",
                "family": "anti_tank_atgm",
                "display_family": "tactical",
                "stages": 1,
                "status": "draft",
            },
            {
                "id": "fake_glide",
                "name": "fake_glide",
                "config": "tail",
                "family": "hypersonic_glide_vehicle",
                "display_family": "glide",
                "stages": 1,
                "status": "draft",
            },
        ],
        "version": 1,
    }
    (tmp_path / "index.json").write_text(json.dumps(payload, indent=2, sort_keys=True))
    drifts = GATE.find_drifts(tmp_path)
    assert drifts == []


# ───────────────────────── 6. edge — empty index ──────────────────────────────
def test_edge_empty_index(tmp_path: Path) -> None:
    (tmp_path / "index.json").write_text(json.dumps({"rockets": [], "version": 1}))
    drifts = GATE.find_drifts(tmp_path)
    assert drifts == []


# ───────────────────────── 7. edge — folder vanished mid-run ──────────────────
def test_edge_rocket_yaml_missing_gives_blank_canonical(tmp_path: Path) -> None:
    # Index references a rocket whose folder has no YAML — YAML side returns
    # empty string, so a manifest entry that ALSO has empty canonical doesn't
    # drift (both are "" — they match).
    _seed_index(
        tmp_path,
        rocket_id="ghost_rocket",
        family_in_index="",
        display_family_in_index="tactical",  # bucket('') = 'tactical' fallback
    )
    drifts = GATE.find_drifts(tmp_path)
    assert drifts == []


# ───────────────────────── 8. report mode → exit 0 even on drift ──────────────
def test_report_mode_returns_zero_on_drift(tmp_path: Path) -> None:
    _seed_minimal_rocket(tmp_path, "fake_atgm", "anti_tank_atgm")
    _seed_index(
        tmp_path,
        rocket_id="fake_atgm",
        family_in_index="tactical",
        display_family_in_index="tactical",
    )
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--base", str(tmp_path), "--report"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "DRIFT" in result.stdout


# ───────────────────────── 9. JSON mode ───────────────────────────────────────
def test_json_mode_emits_structured_payload(tmp_path: Path) -> None:
    _seed_minimal_rocket(tmp_path, "fake_atgm", "anti_tank_atgm")
    _seed_index(
        tmp_path,
        rocket_id="fake_atgm",
        family_in_index="tactical",
        display_family_in_index="tactical",
    )
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--base", str(tmp_path), "--json", "--report"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["drift_count"] == 1
    assert payload["drifts"][0]["kind"] == "canonical_drift"
    assert payload["drifts"][0]["rocket_id"] == "fake_atgm"
    assert "tactical" in payload["buckets_known"]


# ───────────────────────── 10. live-repo smoke ────────────────────────────────
def test_live_repo_passes_the_gate() -> None:
    """The real catalog must pass the gate (regression guard for F-4 closure)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"Live catalog has canonical-family drift!\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}\n"
        "Run `python3 tools/regenerate_index_json.py --write` "
        "and `python3 tools/build_catalog_manifest.py --write` to refresh."
    )
    assert "OK" in result.stdout
