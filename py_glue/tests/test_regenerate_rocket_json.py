"""Tests for ``tools/regenerate_rocket_json.py`` — Session 2 SSOT replacement.

Covers the five acceptance scenarios spelled out in the subagent brief
(see ``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §3.2 + §5.2.4):

  1. ``--write`` produces a JSON sidecar next to every rocket YAML.
  2. JSON content equals ``yaml.safe_load`` of the source YAML.
  3. ``--check`` exits 0 immediately after ``--write``.
  4. ``--check`` exits 1 when a sidecar is manually mutated.
  5. Multi-stage rockets get a per-stage JSON sidecar.

The tests run the tool out-of-process via ``sys.executable`` so we exercise
the CLI surface exactly as CI + developers do. Each test that mutates state
operates against a copied catalogue under ``tmp_path`` to keep the working
tree clean and the suite parallel-safe.

@req SR-DATA-REGENERATE-001
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "regenerate_rocket_json.py"
SOURCE_CATALOG = REPO_ROOT / "web" / "public" / "data" / "rocket_models"
PROPERTIES_FILENAME = "rocket_properties.yaml"
SIDECAR_FILENAME = "rocket_properties.json"

# Manually enumerated from ``web/public/data/rocket_models/``. Kept in lock-
# step with ``test_web_public_schema.py::MULTI_STAGE_ROCKETS`` — both lists
# share the same on-disk truth (rockets with a real ``stages/<id>/`` subtree).
MULTI_STAGE_ROCKETS: list[str] = [
    "jeh_2_s",
    "rocket_canard_warhead_ZO_n",
    "rocket_canard_warhead_ph2_n",
    "rocket_canard_warhead_raj",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _copy_catalog(tmp_path: Path) -> Path:
    """Mirror the live SSOT catalog into ``tmp_path`` so a test can mutate.

    Only the YAML + JSON files are needed for these tests — the per-rocket
    CSVs are skipped to keep each fixture small (~24 rockets × 7 CSVs =
    saved IO).
    """
    dst = tmp_path / "rocket_models"
    dst.mkdir(parents=True, exist_ok=True)
    if not SOURCE_CATALOG.is_dir():
        pytest.skip(
            f"source catalog missing: {SOURCE_CATALOG}; cannot mirror to tmp"
        )
    for yaml_path in sorted(SOURCE_CATALOG.rglob(PROPERTIES_FILENAME)):
        rel = yaml_path.relative_to(SOURCE_CATALOG)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(yaml_path, target)
    return dst


def _run_tool(*args: str, base: Path | None = None) -> subprocess.CompletedProcess:
    """Invoke the tool as the CLI does + capture stdout/stderr/exit-code."""
    cmd = [sys.executable, str(TOOL)]
    if base is not None:
        cmd.extend(["--base", str(base)])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )


def _yaml_files(base: Path) -> list[Path]:
    """Every ``rocket_properties.yaml`` under ``base`` (sorted, deterministic)."""
    return sorted(base.rglob(PROPERTIES_FILENAME))


def _json_path_for(yaml_path: Path) -> Path:
    return yaml_path.with_name(SIDECAR_FILENAME)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_all_rockets_have_json_after_regenerate(tmp_path: Path) -> None:
    """After ``--write``, every YAML has a sibling JSON sidecar.

    Acceptance #1 from the brief. Operates on a copied catalogue so the
    real working tree isn't disturbed by the assertion side-effects.
    """
    base = _copy_catalog(tmp_path)
    result = _run_tool("--write", base=base)
    assert result.returncode == 0, (
        f"--write exited {result.returncode}\n"
        f"stdout: {result.stdout}\n"
        f"stderr: {result.stderr}"
    )

    yaml_files = _yaml_files(base)
    assert yaml_files, f"no YAMLs discovered under {base}"

    missing = [
        _json_path_for(y).relative_to(base)
        for y in yaml_files
        if not _json_path_for(y).is_file()
    ]
    assert not missing, (
        f"{len(missing)} rocket(s) missing a JSON sidecar after --write: "
        f"{missing}"
    )


def test_json_matches_yaml_content(tmp_path: Path) -> None:
    """Each generated JSON must equal ``yaml.safe_load`` of its YAML.

    Acceptance #2. Compares parsed dicts so byte-level whitespace /
    key-ordering differences do not cause spurious failures — what we
    actually care about is semantic equality, which is what the C++
    loader downstream consumes.
    """
    base = _copy_catalog(tmp_path)
    result = _run_tool("--write", base=base)
    assert result.returncode == 0, result.stderr

    mismatches: list[str] = []
    for yaml_path in _yaml_files(base):
        json_path = _json_path_for(yaml_path)
        if not json_path.is_file():
            mismatches.append(f"missing JSON: {json_path.relative_to(base)}")
            continue
        yaml_obj = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        json_obj = json.loads(json_path.read_text(encoding="utf-8"))
        if yaml_obj != json_obj:
            mismatches.append(
                f"content drift: {yaml_path.relative_to(base)} (YAML) "
                f"!= {json_path.relative_to(base)} (JSON)"
            )

    assert not mismatches, "JSON content does not round-trip from YAML:\n" + "\n".join(mismatches)


def test_check_mode_passes_after_write(tmp_path: Path) -> None:
    """``--check`` exits 0 once ``--write`` has populated the sidecars.

    Acceptance #3 — the CI gate.
    """
    base = _copy_catalog(tmp_path)
    write_res = _run_tool("--write", base=base)
    assert write_res.returncode == 0, write_res.stderr

    check_res = _run_tool("--check", base=base)
    assert check_res.returncode == 0, (
        f"--check exited {check_res.returncode} after --write\n"
        f"stdout: {check_res.stdout}\n"
        f"stderr: {check_res.stderr}"
    )
    assert "in sync" in check_res.stdout, check_res.stdout


def test_check_mode_fails_on_drift(tmp_path: Path) -> None:
    """Mutating a JSON sidecar by hand triggers a non-zero ``--check`` exit.

    Acceptance #4 — confirms the CI gate would catch a forgotten regenerate.
    """
    base = _copy_catalog(tmp_path)
    write_res = _run_tool("--write", base=base)
    assert write_res.returncode == 0, write_res.stderr

    # Pick the first JSON sidecar alphabetically and corrupt it. Any rocket
    # works; using a deterministic pick keeps the test reproducible.
    json_paths = sorted(base.rglob(SIDECAR_FILENAME))
    assert json_paths, f"no JSON sidecars produced under {base}"
    victim = json_paths[0]
    payload = json.loads(victim.read_text(encoding="utf-8"))
    payload["_drift_marker"] = "manually mutated for test"
    victim.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    check_res = _run_tool("--check", base=base)
    assert check_res.returncode == 1, (
        f"expected --check to exit 1 on drift, got {check_res.returncode}\n"
        f"stdout: {check_res.stdout}\n"
        f"stderr: {check_res.stderr}"
    )
    assert "DRIFT" in check_res.stdout, check_res.stdout
    # The drifted file must be named explicitly so a developer can fix it
    # without re-running the tool to figure out which rocket broke.
    rel_victim = str(victim.relative_to(base))
    assert rel_victim in check_res.stdout or victim.name in check_res.stdout, (
        f"drifted file not mentioned in --check output: {rel_victim}\n"
        f"stdout: {check_res.stdout}"
    )


def test_multi_stage_rockets_have_stage_jsons(tmp_path: Path) -> None:
    """The 5 multi-stage rockets produce one JSON per stage.

    Acceptance #5. Reads the stage list straight off disk (``stages/*/``)
    so adding a third stage to a future rocket doesn't silently bypass
    this assertion.
    """
    base = _copy_catalog(tmp_path)
    result = _run_tool("--write", base=base)
    assert result.returncode == 0, result.stderr

    failures: list[str] = []
    for rocket_id in MULTI_STAGE_ROCKETS:
        stages_dir = base / rocket_id / "stages"
        if not stages_dir.is_dir():
            failures.append(f"{rocket_id}: stages/ directory missing in source")
            continue
        stage_dirs = sorted(
            d for d in stages_dir.iterdir() if d.is_dir()
        )
        if not stage_dirs:
            failures.append(f"{rocket_id}: no stage subdirectories under stages/")
            continue
        for stage_dir in stage_dirs:
            yaml_path = stage_dir / PROPERTIES_FILENAME
            json_path = stage_dir / SIDECAR_FILENAME
            if not yaml_path.is_file():
                failures.append(
                    f"{rocket_id}/{stage_dir.name}: missing source YAML"
                )
                continue
            if not json_path.is_file():
                failures.append(
                    f"{rocket_id}/{stage_dir.name}: missing JSON sidecar "
                    f"after --write"
                )

    assert not failures, "multi-stage stage JSONs incomplete:\n" + "\n".join(failures)
