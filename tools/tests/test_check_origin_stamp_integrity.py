#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# tools/tests/test_check_origin_stamp_integrity.py
"""
Rule #90 gate unit tests — `tools/check_origin_stamp_integrity.py`.

Rule #59 (Test-the-Tester Discipline) — every CI gate ships with ≥ 5
focused unit tests covering: (1) negative case (the pattern the gate
catches), (2) positive case (the pattern the gate accepts), (3)
allow-list honored, (4) edge case (malformed input), (5) live-repo
smoke (the gate scans the real codebase and the result is
deterministic).

Founded J-EXPERT-D6.RULE90 (2026-06-05).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_origin_stamp_integrity.py"

# Load the gate as a module so we can call its functions directly +
# substitute paths for the synthetic-source tests. The module MUST be
# registered in `sys.modules` BEFORE exec — `@dataclass` introspects
# the module via `sys.modules.get(cls.__module__)` and crashes otherwise.
spec = importlib.util.spec_from_file_location("check_origin_stamp_integrity", GATE_PATH)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
sys.modules["check_origin_stamp_integrity"] = gate
spec.loader.exec_module(gate)


def _scan_text(text: str, *, name: str = "synthetic.vue") -> list[gate.Violation]:
    """Run the file scanner over a synthetic snippet (no real I/O).

    The temp file is written INSIDE the repo (under a tmp subdir of
    `tools/tests/`) so the gate's `path.relative_to(REPO_ROOT)` call
    succeeds. Cleanup is in `finally` so a failing assertion never
    leaves stray fixtures behind.
    """
    import uuid

    tmp_dir = REPO_ROOT / "tools" / "tests" / ".rule90_gate_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    suffix = name.rsplit(".", 1)[-1] if "." in name else "txt"
    tmp_path = tmp_dir / f"{uuid.uuid4().hex}.{suffix}"
    tmp_path.write_text(text, encoding="utf-8")
    try:
        return list(gate._scan_file(tmp_path))
    finally:
        tmp_path.unlink(missing_ok=True)
        # Best-effort cleanup of the staging dir on the last test;
        # ignore failures (other parallel tests may still own files).
        try:
            tmp_dir.rmdir()
        except OSError:
            pass


class TestRule90GateNegativeCases:
    """The gate FIRES on the F-EXPERT-D6 anti-pattern."""

    def test_fires_on_spread_plus_value_override_without_source(self):
        # The canonical F-EXPERT-D6 reproduction: `...v.kpis` + apogee_m
        # override + NO `source:` override. This is what
        # `handleCrashSave` looked like before the Rule #90 fix.
        src = textwrap.dedent(
            """
            function handleCrashSave() {
              const v = sim.draft.verdict
              if (v) {
                sim.update({
                  verdict: {
                    ...v,
                    kpis: {
                      ...v.kpis,
                      apogee_m: 15000,
                      max_q_pa: 28000,
                    },
                  },
                })
              }
            }
            """
        )
        violations = _scan_text(src)
        assert len(violations) == 1
        assert "F-EXPERT-D6" in violations[0].reason

    def test_fires_when_only_one_value_field_is_overridden(self):
        # Even a single value override is enough to contaminate the
        # stamp; the gate doesn't need a full set of overrides.
        src = textwrap.dedent(
            """
            verdict: {
              kpis: {
                ...other.kpis,
                apogee_m: 5000,
              },
            }
            """
        )
        violations = _scan_text(src)
        assert len(violations) == 1

    def test_fires_with_long_dotted_spread_path(self):
        # The spread regex allows dotted access — `...this.foo.kpis`
        # should fire too (real codebases reach the kpis object through
        # nested stores).
        src = textwrap.dedent(
            """
            kpis: {
              ...store.draft.verdict.kpis,
              max_g: 8.5,
            }
            """
        )
        violations = _scan_text(src)
        assert len(violations) == 1


class TestRule90GatePositiveCases:
    """The gate is QUIET on the structurally-correct shapes."""

    def test_accepts_explicit_source_override(self):
        # The Rule #90 fix: same shape as the F-EXPERT-D6 anti-pattern
        # but WITH a `source:` override. The gate must accept this.
        src = textwrap.dedent(
            """
            verdict: {
              kpis: {
                ...v.kpis,
                source: SOURCE_TAG.WASM_LIVE,
                apogee_m: 15000,
                max_q_pa: 28000,
              },
            }
            """
        )
        violations = _scan_text(src)
        assert violations == []

    def test_accepts_full_rebuild_without_spread(self):
        # No spread → no contamination vector → no Rule #90 issue.
        # (The validator's `readSourceTag` enforces the source-tag
        # presence separately at sign time.)
        src = textwrap.dedent(
            """
            kpis: {
              apogee_m: 5000,
              max_q_pa: 12000,
              source: 1,
            }
            """
        )
        violations = _scan_text(src)
        assert violations == []

    def test_accepts_spread_only_without_value_overrides(self):
        # Passing kpis through unchanged keeps the original stamp +
        # original values together — no contamination.
        src = textwrap.dedent(
            """
            verdict: {
              kpis: {
                ...v.kpis,
              },
            }
            """
        )
        violations = _scan_text(src)
        assert violations == []

    def test_does_not_match_non_kpis_property_names(self):
        # `recordKpis:` / `runKpis:` / `myKpis:` are unrelated — the
        # regex's non-word boundary keeps the false-positive surface
        # near zero.
        src = textwrap.dedent(
            """
            myKpis: {
              ...source.kpis,
              apogee_m: 5000,
            }
            """
        )
        violations = _scan_text(src)
        assert violations == []


class TestRule90GateAllowList:
    """The allow-list filters reported violations by `file::line` key."""

    def test_allow_list_parser_accepts_empty_file(self, tmp_path, monkeypatch):
        empty_yaml = tmp_path / "ORIGIN_STAMP_ALLOW_LIST.yaml"
        empty_yaml.write_text(
            "schema_version: 1\nallow_list: []\n", encoding="utf-8"
        )
        monkeypatch.setattr(gate, "ALLOW_LIST_PATH", empty_yaml)
        assert gate._load_allow_list() == set()

    def test_allow_list_parser_reads_file_line_pairs(self, tmp_path, monkeypatch):
        # Two entries with deliberately different shape so the parser's
        # tolerance is locked.
        yaml = tmp_path / "ORIGIN_STAMP_ALLOW_LIST.yaml"
        yaml.write_text(
            textwrap.dedent(
                """
                schema_version: 1
                allow_list:
                  - file: web/src/views/legacy/Old.vue
                    line: 42
                    justification: legacy passthrough — removed in J-LEGACY.1
                    tracker: MOCK_DEBT::origin-stamp-legacy-old-vue
                    remove_by_session: J-LEGACY.1
                  - file: "web/src/views/another/Page.vue"
                    line: 99
                    justification: same
                    tracker: MOCK_DEBT::origin-stamp-another
                    remove_by_session: J-LEGACY.2
                """
            ).lstrip(),
            encoding="utf-8",
        )
        monkeypatch.setattr(gate, "ALLOW_LIST_PATH", yaml)
        out = gate._load_allow_list()
        assert "web/src/views/legacy/Old.vue::42" in out
        assert "web/src/views/another/Page.vue::99" in out


class TestRule90GateEdgeCases:
    """The gate degrades gracefully on malformed input."""

    def test_unbalanced_braces_does_not_crash(self):
        # Syntactically broken Vue source — the gate should skip the
        # block silently and let vue-tsc be the syntax authority.
        src = textwrap.dedent(
            """
            kpis: {
              ...v.kpis,
              apogee_m: 15000,
              // unbalanced — missing closing brace
            """
        )
        # No assertion on the violation count — we only care it does
        # not raise. The gate is allowed to skip or surface; both are
        # tolerable. The hard contract: no exception escapes.
        _scan_text(src)

    def test_empty_file_returns_no_violations(self):
        assert _scan_text("") == []

    def test_file_without_kpis_literal_returns_no_violations(self):
        assert _scan_text("const x = 5\nconsole.log(x)\n") == []


class TestRule90GateLiveRepo:
    """Smoke test against the real codebase (no synthetic input)."""

    def test_real_codebase_passes_after_rule90_closure(self):
        # The founding session shipped with all known violations fixed.
        # If this test fails it means a regression has snuck back in OR
        # a new write site appeared without `source:`. Both are
        # Rule #90 violations the operator must fix or allow-list.
        result = subprocess.run(
            [sys.executable, str(GATE_PATH), "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 0, (
            f"stderr={result.stderr}\nstdout={result.stdout}"
        )
        payload = json.loads(result.stdout)
        assert payload["violations"] == [], (
            "Rule #90 regression detected — "
            f"new violations: {payload['violations']}"
        )
        # The scan covered SOMETHING (otherwise the gate is no-op).
        assert payload["files_scanned"], "gate scanned zero files — scope misconfigured"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
