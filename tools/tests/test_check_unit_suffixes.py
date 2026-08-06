"""Unit tests for `tools/check_unit_suffixes.py` (Rule #59 backfill + Rule #25).

The gate flags Pydantic Field names in py_glue/m13_py/server/*.py that carry a
scalar quantity without a canonical unit suffix (_m/_s/_kg/_deg/_pa/...), unless
the name is in the dimensionless allow-list.

Rule #59 case classes:
  1. is_dimensionless — name in DIMENSIONLESS_NAMES (pn_gain, mach)
  2. is_dimensionless — dimensionless suffix (_count, _id, _at)
  3. is_dimensionless — legacy allow-list (accel_cmd_max)
  4. has_canonical_unit_suffix — _m / _kg / _pa true; bare name false
  5. scan_file negative — `altitude: float` (no suffix) → 1 hit
  6. scan_file positive — `altitude_m: float` → 0 hits
  7. scan_file skips underscore-prefixed + SKIP_NAMES (model_config)
  8. scan_file honors `# noqa: unit-suffix`
  9. main --strict on a temp tree with a violation → exit 1
 10. main default mode on the live repo → exit 0 (advisory) [live smoke]
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_unit_suffixes as gate  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_unit_suffixes.py"


def _model(body: str) -> str:
    return "from pydantic import BaseModel, Field\n\n\nclass M(BaseModel):\n" + body


# 1 ─────────────────────────────────────────────────────────────────────────
def test_is_dimensionless_known_names():
    assert gate.is_dimensionless("pn_gain")
    assert gate.is_dimensionless("mach")
    assert gate.is_dimensionless("damping_ratio")


# 2 ─────────────────────────────────────────────────────────────────────────
def test_is_dimensionless_suffixes():
    assert gate.is_dimensionless("stage_count")
    assert gate.is_dimensionless("vehicle_id")
    assert gate.is_dimensionless("signed_at")  # ISO string timestamp


# 3 ─────────────────────────────────────────────────────────────────────────
def test_is_dimensionless_legacy_allowlist():
    assert gate.is_dimensionless("accel_cmd_max")  # tracked rename follow-up
    assert not gate.is_dimensionless("altitude")  # real scalar, not allow-listed


# 4 ─────────────────────────────────────────────────────────────────────────
def test_has_canonical_unit_suffix():
    assert gate.has_canonical_unit_suffix("altitude_m")
    assert gate.has_canonical_unit_suffix("mass_kg")
    assert gate.has_canonical_unit_suffix("chamber_pa")
    assert not gate.has_canonical_unit_suffix("altitude")


# 5 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_flags_missing_suffix(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(_model("    altitude: float = Field(0.0)\n"))
    hits = gate.scan_file(f)
    assert len(hits) == 1
    assert hits[0].field_name == "altitude"
    assert hits[0].class_name == "M"


# 6 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_clean_with_suffix(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(_model("    altitude_m: float = Field(0.0)\n"))
    assert gate.scan_file(f) == []


# 7 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_skips_private_and_skip_names(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(
        _model(
            "    _private_scalar: float = Field(0.0)\n"
            "    model_config: dict = {}\n"
        )
    )
    assert gate.scan_file(f) == []


# 8 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_honors_noqa(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(_model("    altitude: float = Field(0.0)  # noqa: unit-suffix\n"))
    assert gate.scan_file(f) == []


# 9 ─────────────────────────────────────────────────────────────────────────
def test_main_strict_exits_1_on_violation(tmp_path):
    server = tmp_path / "py_glue" / "m13_py" / "server"
    server.mkdir(parents=True)
    (server / "x.py").write_text(_model("    altitude: float = Field(0.0)\n"))
    rc = gate.main(["--strict", "--repo-root", str(tmp_path)])
    assert rc == 1
    # default (non-strict) mode is advisory → exit 0 even with the hit
    assert gate.main(["--repo-root", str(tmp_path)]) == 0


# 10 ────────────────────────────────────────────────────────────────────────
def test_cli_live_repo_default_exits_zero():
    # The gate ships advisory (--report-style default) on the live repo; the
    # legacy hits are tracked debt, so default mode MUST exit 0.
    r = subprocess.run(
        [sys.executable, str(GATE_PATH)], capture_output=True, text=True
    )
    assert r.returncode == 0
