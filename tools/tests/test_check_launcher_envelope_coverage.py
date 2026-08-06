"""Unit tests for `tools/check_launcher_envelope_coverage.py` (Rule #59 backfill).

The gate measures how much of each Pydantic schema envelope a `clamp(cfg.X, lo,
hi, default)` in buildLauncher.ts lets through, and ratchets coverage monotonic
non-decreasing vs a baseline. Rule #59 case classes:

  1. parse_clamps extracts (field, lo, hi) from a clamp line
  2. parse_schema extracts (field, ge, le) from a Field(ge=, le=) block
  3. compute_coverage: clamp [1,5] vs schema [0,10] -> 0.4
  4. compute_coverage: whitelisted field -> skipped
  5. compute_coverage: field with no schema env -> coverage None
  6. compute_coverage: degenerate schema (le == ge) -> coverage None
  7. aggregate_per_field: widest coverage wins across archetypes
  8. CLI --check exit code + --json shape on the real repo (live smoke)
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_launcher_envelope_coverage as gate  # type: ignore  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_launcher_envelope_coverage.py"


# 1. parse_clamps
def test_parse_clamps_extracts_lo_hi():
    text = "  const x = clamp(cfg.rail_length_m, 0.3, 5.0, 1.0)\n"
    sites = gate.parse_clamps(text)
    assert len(sites) == 1
    assert sites[0].field == "rail_length_m"
    assert sites[0].lo == 0.3
    assert sites[0].hi == 5.0


# 2. parse_schema
def test_parse_schema_extracts_ge_le():
    text = (
        "class RailLauncherConfig(_InnerType):\n"
        "    rail_length_m: Optional[float] = Field(\n"
        "        None, ge=0.2, le=12.0, description='rail length'\n"
        "    )\n"
    )
    envs = gate.parse_schema(text)
    assert "rail_length_m" in envs
    env = envs["rail_length_m"][0]
    assert env.ge == 0.2
    assert env.le == 12.0


# 3. compute_coverage — fractional coverage
def test_compute_coverage_fraction():
    clamps = [gate.ClampSite(line=1, field="f", lo=1.0, hi=5.0)]
    envs = {"f": [gate.SchemaEnv(field="f", ge=0.0, le=10.0)]}
    rows = gate.compute_coverage(clamps, envs, whitelist=[])
    assert len(rows) == 1
    assert abs(rows[0].coverage - 0.4) < 1e-9


# 4. whitelisted field is skipped
def test_compute_coverage_whitelist_skips():
    clamps = [gate.ClampSite(line=1, field="cells_per_row", lo=1.0, hi=8.0)]
    envs = {"cells_per_row": [gate.SchemaEnv(field="cells_per_row", ge=1.0, le=8.0)]}
    rows = gate.compute_coverage(clamps, envs, whitelist=["cells_per_row"])
    assert rows == []


# 5. field with no schema env -> coverage None
def test_compute_coverage_missing_schema_is_none():
    clamps = [gate.ClampSite(line=1, field="orphan", lo=1.0, hi=5.0)]
    rows = gate.compute_coverage(clamps, envs={}, whitelist=[])
    assert len(rows) == 1
    assert rows[0].coverage is None
    assert rows[0].schema_ge is None


# 6. degenerate schema (le == ge) -> coverage None (no divide-by-zero)
def test_compute_coverage_degenerate_schema_is_none():
    clamps = [gate.ClampSite(line=1, field="f", lo=1.0, hi=1.0)]
    envs = {"f": [gate.SchemaEnv(field="f", ge=5.0, le=5.0)]}
    rows = gate.compute_coverage(clamps, envs, whitelist=[])
    assert rows[0].coverage is None


# 7. aggregate_per_field -> widest coverage wins
def test_aggregate_per_field_takes_widest():
    rows = [
        gate.CoverageRow("f", 0.6, 2.5, 0.0, 10.0, 0.19, 1),
        gate.CoverageRow("f", 0.3, 5.0, 0.0, 10.0, 0.47, 2),
    ]
    best = gate.aggregate_per_field(rows)
    assert abs(best["f"] - 0.47) < 1e-9


# 8a. live-repo smoke: --check exits 0 (no regression on the real baseline)
def test_cli_check_live_repo():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr


# 8b. --json shape on the real repo
def test_cli_json_shape():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0
    data = json.loads(r.stdout)
    for key in ("live_coverage", "pinned_baseline", "regressions", "new_fields"):
        assert key in data
