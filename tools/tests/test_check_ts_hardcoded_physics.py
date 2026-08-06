"""Unit tests for `tools/check_ts_hardcoded_physics.py` (Rule #59 backfill).

Rule #37 TS-scope gate: flags a `const NAME = { key: <non-trivial-number> }`
(or inline `const NAME = 0.85;`) where NAME carries a physical-suffix token
(LIFT_TO_DRAG, CD, THRUST, MASS, ...) — i.e. a hardcoded physics lookup that
ignores the actual vehicle inputs. UI constants (*_COLOR, *_PX, ...) + trivial
literals (0/1/-1/2/0.5) + a `// allow-hardcoded-physics:` waiver are exempt.

Rule #59 case classes:

  1. physical Record with a non-trivial literal -> flagged
  2. UI constant (BUTTON_COLOR) with a number -> NOT flagged
  3. physical Record with only trivial literals (1/0.5) -> NOT flagged
  4. inline physical const (FIN_EFFICIENCY = 0.85) -> flagged
  5. `// allow-hardcoded-physics:` waiver -> skipped
  6. _has_phys_token / _is_ui_constant predicates
  7. excluded files (.spec.ts / messages.ts) -> skipped
  8. CLI: --strict exit 1 on a finding ; --report exit 0 ; live-repo smoke
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_ts_hardcoded_physics as gate  # type: ignore  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_ts_hardcoded_physics.py"


def _ts(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


# 1. physical Record with a non-trivial literal -> flagged
def test_physical_record_flagged(tmp_path):
    f = _ts(
        tmp_path,
        "familyDesignProfile.ts",
        "const LIFT_TO_DRAG_BY_FAMILY = {\n"
        "  atgm: 0.8,\n"
        "  cruise: 8.0,\n"
        "}\n",
    )
    hits = gate.scan_ts_file(f)
    literals = {h["literal"] for h in hits}
    assert "0.8" in literals and "8.0" in literals


# 2. UI constant -> NOT flagged
def test_ui_constant_not_flagged(tmp_path):
    f = _ts(
        tmp_path,
        "theme.ts",
        "const BUTTON_COLOR = {\n  primary: 12,\n  danger: 99,\n}\n",
    )
    assert gate.scan_ts_file(f) == []


# 3. physical Record with only trivial literals -> NOT flagged
def test_trivial_literals_not_flagged(tmp_path):
    f = _ts(
        tmp_path,
        "mass.ts",
        "const MASS_SCALE_BY_KIND = {\n  solid: 1,\n  liquid: 0.5,\n}\n",
    )
    assert gate.scan_ts_file(f) == []


# 4. inline physical const -> flagged
def test_inline_physical_const_flagged(tmp_path):
    f = _ts(tmp_path, "fin.ts", "const FIN_EFFICIENCY = 0.85;\n")
    hits = gate.scan_ts_file(f)
    assert len(hits) == 1
    assert hits[0]["literal"] == "0.85"
    assert hits[0]["var_name"] == "FIN_EFFICIENCY"


# 5. waiver marker -> skipped
def test_waiver_skips(tmp_path):
    f = _ts(
        tmp_path,
        "drag.ts",
        "// allow-hardcoded-physics: empirical Hoerner base-drag table\n"
        "const CD_BASE_BY_MACH = {\n  m0: 0.3,\n  m1: 0.45,\n}\n",
    )
    assert gate.scan_ts_file(f) == []


# 5b. precision: string/name length limit is NOT flagged as physics
#     (`LENGTH` is a phys token, but `NAME_MAX_LENGTH` is a string limit —
#     a real physical length carries a unit suffix like `_M`).
def test_name_max_length_not_flagged(tmp_path):
    f = _ts(tmp_path, "dialog.ts", "const NAME_MAX_LENGTH = 64;\n")
    assert gate.scan_ts_file(f) == []


# 6. predicates
def test_predicates():
    assert gate._has_phys_token("LIFT_TO_DRAG_BY_FAMILY")
    assert gate._has_phys_token("THRUST_TABLE")
    assert not gate._has_phys_token("BUTTON_LABELS")
    assert gate._is_ui_constant("CARD_WIDTH")
    assert gate._is_ui_constant("FADE_DURATION")
    assert not gate._is_ui_constant("CD_TABLE")


# 7. excluded files -> skipped
def test_excluded_files(tmp_path):
    assert gate._is_excluded(tmp_path / "foo.spec.ts")
    assert gate._is_excluded(tmp_path / "messages.ts")
    assert gate._is_excluded(tmp_path / "x_generated.ts")
    assert not gate._is_excluded(tmp_path / "familyDesignProfile.ts")


# 8a. CLI: --strict exit 1 on a finding (scan a tmp tree)
def test_cli_strict_exits_1_on_finding(tmp_path):
    scope = tmp_path / "web" / "src" / "composers"
    scope.mkdir(parents=True)
    (scope / "bad.ts").write_text("const CD_BY_FAMILY = {\n  a: 0.7,\n}\n", encoding="utf-8")
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), str(tmp_path), "--strict"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1, r.stdout + r.stderr


# 8b. CLI: --report exits 0 even with a finding + live-repo --json smoke
def test_cli_report_exits_0_and_json_smoke():
    # --report on the real repo must always exit 0 (advisory CI mode).
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), str(ROOT), "--report"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr

    rj = subprocess.run(
        [sys.executable, str(GATE_PATH), str(ROOT), "--json"],
        capture_output=True,
        text=True,
    )
    assert rj.returncode == 0
    json.loads(rj.stdout)  # must be valid JSON (a list of hits)
