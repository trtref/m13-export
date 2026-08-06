"""Unit tests for `tools/check_output_provenance.py` (Rule #59 backfill + Rule #36).

The gate flags F30 fabricated output: a bare numeric literal masquerading as a
measured value inside a `kpis`/`metrics`/`verdict` object literal whose other
members ARE backend-bound (member access). Founding instance:
`miss_distance_m: 6.2` next to `apogee_m: Math.round(data.meta.apogee_m)`.

Rule #59 case classes:
  1. extract_balanced — returns inner body + end index, string/comment aware
  2. split_top_level — respects nested braces/brackets, splits on top-level comma
  3. value_of — strips key + trailing // comment
  4. scan_file negative — fabricated literal among bound siblings → finding (F30)
  5. scan_file positive — all members bound → clean
  6. scan_file allowed literals (0/1/-1) → not flagged
  7. scan_file MOCK: inline comment → registered placeholder, not flagged
  8. scan_file pure-constant object (no bound sibling) → not a hazard, not flagged
  9. scan_file non-target object (not kpis/metrics/verdict) → ignored
 10. CLI live-repo smoke (--report exits 0)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_output_provenance as gate  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_output_provenance.py"


def _scan(tmp_path, monkeypatch, ts: str) -> list[str]:
    """Write a .ts fixture under a patched REPO root and scan it."""
    monkeypatch.setattr(gate, "REPO", tmp_path)
    f = tmp_path / "f.ts"
    f.write_text(ts, encoding="utf-8")
    return gate.scan_file(f)


# 1 ─────────────────────────────────────────────────────────────────────────
def test_extract_balanced_basic():
    text = "x = { a: 1 } tail"
    open_idx = text.index("{")
    body, end = gate.extract_balanced(text, open_idx)
    assert body == " a: 1 "
    assert text[end:] == " tail"


# 2 ─────────────────────────────────────────────────────────────────────────
def test_extract_balanced_ignores_braces_in_strings_and_comments():
    text = 'x = { a: "}{", b: 2 /* } */ } end'
    body, _ = gate.extract_balanced(text, text.index("{"))
    # The closing brace inside the string and the comment must NOT end the block.
    assert "b: 2" in body


# 3 ─────────────────────────────────────────────────────────────────────────
def test_split_top_level_respects_nesting():
    body = " a: f(1, 2), b: { c: 3, d: 4 }, e: 5 "
    parts = gate.split_top_level(body)
    assert len(parts) == 3  # NOT split on the inner commas
    assert parts[0].strip().startswith("a:")
    assert parts[2].strip().startswith("e:")


# 4 ─────────────────────────────────────────────────────────────────────────
def test_value_of_strips_key_and_trailing_comment():
    assert gate.value_of("  apogee_m: 6.2 // note") == "6.2"
    assert gate.value_of("foo: data.meta.x").startswith("data.meta")
    assert gate.value_of("no_colon_here") is None


# 5 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_flags_fabricated_among_bound(tmp_path, monkeypatch):
    ts = (
        "const r = {\n"
        "  kpis: {\n"
        "    apogee_m: Math.round(data.meta.apogee_m),\n"
        "    miss_distance_m: 6.2,\n"  # ← fabricated among bound siblings
        "  },\n"
        "}\n"
    )
    findings = _scan(tmp_path, monkeypatch, ts)
    assert len(findings) == 1
    assert "miss_distance_m" in findings[0]
    assert "6.2" in findings[0]


# 6 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_clean_when_all_bound(tmp_path, monkeypatch):
    ts = (
        "const r = {\n"
        "  kpis: {\n"
        "    apogee_m: Math.round(data.meta.apogee_m),\n"
        "    miss_distance_m: data.meta.miss_distance_m,\n"
        "  },\n"
        "}\n"
    )
    assert _scan(tmp_path, monkeypatch, ts) == []


# 7 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_allowed_literals_not_flagged(tmp_path, monkeypatch):
    ts = (
        "const r = {\n"
        "  kpis: {\n"
        "    apogee_m: data.meta.apogee_m,\n"
        "    source: 1,\n"  # flag-like literal — allowed
        "    fallback: 0,\n"
        "    sign: -1,\n"
        "  },\n"
        "}\n"
    )
    assert _scan(tmp_path, monkeypatch, ts) == []


# 8 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_mock_comment_not_flagged(tmp_path, monkeypatch):
    ts = (
        "const r = {\n"
        "  kpis: {\n"
        "    apogee_m: data.meta.apogee_m,\n"
        "    miss_distance_m: 6.2, // MOCK: see MOCK_DEBT::fabricated-miss\n"
        "  },\n"
        "}\n"
    )
    assert _scan(tmp_path, monkeypatch, ts) == []


# 9 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_pure_constant_object_not_flagged(tmp_path, monkeypatch):
    # No source-bound sibling → not a provenance hazard.
    ts = (
        "const r = {\n"
        "  metrics: {\n"
        "    a: 6.2,\n"
        "    b: 3.1,\n"
        "  },\n"
        "}\n"
    )
    assert _scan(tmp_path, monkeypatch, ts) == []


# 10 ────────────────────────────────────────────────────────────────────────
def test_scan_file_non_target_object_ignored(tmp_path, monkeypatch):
    # `config` is not kpis/metrics/verdict → out of scope even with a bound sibling.
    ts = (
        "const r = {\n"
        "  config: {\n"
        "    threshold: data.meta.threshold,\n"
        "    fudge: 6.2,\n"
        "  },\n"
        "}\n"
    )
    assert _scan(tmp_path, monkeypatch, ts) == []


# 11 ────────────────────────────────────────────────────────────────────────
def test_cli_live_repo_report_exits_zero():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0
    assert "Rule #36" in r.stdout
