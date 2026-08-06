"""Rule #59 unit tests for ``tools/check_visual_clamp_ratchet.py``.

J-LPL Phase 5 STATIC HALF. The ratchet gate encodes the
monotonic-decrease invariant for ``clamp(cfg.*)`` / ``clamp(spec.*)``
operand identities inside ``web/src/composers/buildLauncher.ts``. The visual
half of Phase 5 (Playwright + headless three sweep across schema
envelopes) is deferred; this STATIC half prevents NEW clamp() calls
from sneaking into the composer at PR review time.

Contracts pin exact additions/substitutions, multiline parsing, duplicate
occurrence identities, malformed baselines, CLI modes, and GitHub wiring:

  1. POSITIVE — live tree honors the baseline (gate exits 0).
  2. NEGATIVE-regression — synthetic composer with count > baseline
     fails ``--check`` and exits non-zero (proves NOT vacuous).
  3. PARSER — only ``clamp(cfg.*)`` / ``clamp(spec.*)`` count;
     ``clamp(local_var, ...)`` and ``clamp(2 * x, ...)`` do NOT match
     (those are viewport math, not silent operator truncation).
  4. PARSER — both ``cfg.`` and ``spec.`` are recognized (both name
     the operator-authored config object across the codebase).
  5. BASELINE-MISSING — absent file ``SystemExit``s (loud failure
     beats silent default to zero).
  6. BASELINE-MISSING — field absent inside the YAML ``SystemExit``s.
  7. SMOKE — CLI no-args produces a readable report.
  8. SMOKE — CLI ``--json`` produces a parseable payload.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "check_visual_clamp_ratchet.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_visual_clamp_ratchet", TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_exact_baseline(mod, path: Path, identities: list[str]) -> dict:
    previous = {
        "schema_version": 1,
        "clamp_baseline": len(identities),
        "history": [],
    }
    document = mod.exact.build_v2_document(
        previous_v1=previous,
        previous_ceiling=len(identities),
        ratchet_id=mod.RATCHET_ID,
        source=mod.SOURCE,
        identities=identities,
        recorded_at="2026-07-31",
        recorded_in_session="J-TEST-EXACT-CLAMP",
        rationale="Synthetic reviewed exact identity baseline for unit testing.",
    )
    path.write_text(
        yaml.safe_dump(document, sort_keys=False),
        encoding="utf-8",
    )
    return document


# ---------------------------------------------------------------------------
# 1. POSITIVE — live tree passes
# ---------------------------------------------------------------------------


def test_live_tree_within_baseline_passes_strict_mode() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"strict mode failed unexpectedly:\n"
        f"stdout:\n{proc.stdout}\n"
        f"stderr:\n{proc.stderr}"
    )
    assert "clamp" in proc.stderr


# ---------------------------------------------------------------------------
# 2. NEGATIVE-regression — synthetic overrun fails
# ---------------------------------------------------------------------------


def test_synthetic_overrun_fails_strict_mode(tmp_path: Path) -> None:
    mod = _load_gate()
    composer = tmp_path / "buildLauncher.ts"
    composer.write_text(
        textwrap.dedent(
            """\
            const a = clamp(cfg.rail_length_m, 0.3, 5.0, 1.6)
            const b = clamp(cfg.bore_diameter_m, 0.04, 0.4, 0.127)
            const c = clamp(spec.tower_height_m, 30.0, 150.0, 70.0)
            """
        ),
        encoding="utf-8",
    )
    baseline = tmp_path / "VISUAL_CLAMP_BASELINE.yaml"
    _write_exact_baseline(mod, baseline, ["cfg.rail_length_m#1"])

    verdict = mod.compute_verdict(
        composer_path=composer, baseline_path=baseline
    )
    assert verdict.live_count == 3
    assert verdict.baseline == 1
    assert verdict.regressed is True
    assert verdict.slack == -2
    assert set(verdict.exact_verdict.added) == {
        "cfg.bore_diameter_m#1",
        "spec.tower_height_m#1",
    }


def test_same_count_clamp_substitution_is_blocked(tmp_path: Path) -> None:
    mod = _load_gate()
    composer = tmp_path / "buildLauncher.ts"
    composer.write_text(
        "const a = clamp(cfg.a, 0, 1)\n"
        "const replacement = clamp(cfg.replacement, 0, 1)\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "VISUAL_CLAMP_BASELINE.yaml"
    _write_exact_baseline(mod, baseline, ["cfg.a#1", "cfg.legacy#1"])
    verdict = mod.compute_verdict(
        composer_path=composer,
        baseline_path=baseline,
    )
    assert verdict.regressed is True
    assert verdict.exact_verdict.added == ("cfg.replacement#1",)
    assert verdict.exact_verdict.removed == ("cfg.legacy#1",)


# ---------------------------------------------------------------------------
# 3. PARSER — only cfg/spec args count; locals do not
# ---------------------------------------------------------------------------


def test_collect_clamp_sites_ignores_non_cfg_spec_args(
    tmp_path: Path,
) -> None:
    """``clamp(localVar, ...)`` is viewport math (e.g. orbit camera
    framing); it must NOT contribute to the silent-truncation count.
    Only operator-authored ``cfg.`` / ``spec.`` fields count."""
    mod = _load_gate()
    composer = tmp_path / "buildLauncher.ts"
    composer.write_text(
        textwrap.dedent(
            """\
            const operatorClamp = clamp(cfg.rail_length_m, 0.3, 5.0, 1.6)
            const viewportClamp = clamp(orbitRadius, 1.0, 200.0)
            const derivedClamp = clamp(2 * Math.PI * r, 0, 100)
            const specClamp = clamp(spec.tube_length_m, 0.5, 1.5, 1.1)
            const safeMath = clamp(Math.max(a, b), 0, 10)
            """
        ),
        encoding="utf-8",
    )
    sites = mod.collect_clamp_sites(composer)
    assert [s.line for s in sites] == [1, 4]


# ---------------------------------------------------------------------------
# 4. PARSER — both cfg.* and spec.* are detected
# ---------------------------------------------------------------------------


def test_collect_clamp_sites_matches_both_cfg_and_spec(
    tmp_path: Path,
) -> None:
    """The launcher codebase uses both ``cfg`` (in archetype builders)
    and ``spec`` (in wrapper code). Both must be detected — missing
    either would leave a silent regression hole."""
    mod = _load_gate()
    composer = tmp_path / "buildLauncher.ts"
    composer.write_text(
        textwrap.dedent(
            """\
            const x = clamp(cfg.a, 0, 1, 0.5)
            const y = clamp(spec.b, 0, 1, 0.5)
            """
        ),
        encoding="utf-8",
    )
    sites = mod.collect_clamp_sites(composer)
    assert len(sites) == 2


def test_collect_clamp_sites_detects_multiline_calls(tmp_path: Path) -> None:
    """Whitespace/newlines cannot hide a cfg/spec clamp from the ratchet."""
    mod = _load_gate()
    composer = tmp_path / "buildLauncher.ts"
    composer.write_text(
        "const x = clamp(\n"
        "  cfg.rail_effective_length_m,\n"
        "  0.1,\n"
        "  50.0,\n"
        ")\n",
        encoding="utf-8",
    )
    sites = mod.collect_clamp_sites(composer)
    assert [site.identity for site in sites] == [
        "cfg.rail_effective_length_m#1"
    ]


def test_duplicate_operand_uses_occurrence_identity(tmp_path: Path) -> None:
    mod = _load_gate()
    composer = tmp_path / "buildLauncher.ts"
    composer.write_text(
        "const x = clamp(cfg.a, 0, 1)\n"
        "const y = clamp(cfg.a, 0, 2)\n",
        encoding="utf-8",
    )
    sites = mod.collect_clamp_sites(composer)
    assert [site.identity for site in sites] == ["cfg.a#1", "cfg.a#2"]


# ---------------------------------------------------------------------------
# 5. BASELINE-MISSING — fail loud, do not silently default
# ---------------------------------------------------------------------------


def test_missing_baseline_file_fails_loud(tmp_path: Path) -> None:
    mod = _load_gate()
    missing = tmp_path / "definitely_missing.yaml"
    with pytest.raises(SystemExit):
        mod.load_baseline(missing)


def test_missing_baseline_field_fails_loud(tmp_path: Path) -> None:
    mod = _load_gate()
    bad = tmp_path / "VISUAL_CLAMP_BASELINE.yaml"
    bad.write_text("schema_version: 1\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        mod.load_baseline(bad)


# ---------------------------------------------------------------------------
# 6. SMOKE — CLI runs end-to-end
# ---------------------------------------------------------------------------


def test_cli_smoke_no_args() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "visual-clamp ratchet" in proc.stdout
    assert "live clamp" in proc.stdout


def test_cli_smoke_json() -> None:
    import json as _json

    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    payload = _json.loads(proc.stdout)
    assert {"live_count", "baseline", "regressed", "sites"} <= set(
        payload
    )
    assert isinstance(payload["live_count"], int)
    assert isinstance(payload["sites"], list)


def test_live_github_workflow_wires_visual_clamp_gate_and_tests() -> None:
    """Regression for the founding defect: local-only gate is not enforcement."""
    workflow = (
        REPO_ROOT / ".github" / "workflows" / "test.yml"
    ).read_text(encoding="utf-8")
    assert "tools/check_visual_clamp_ratchet.py --check" in workflow
    assert '--base-ref "$RULE_ENFORCEMENT_BASE_REF"' in workflow
    assert "tools/tests/test_check_visual_clamp_ratchet.py" in workflow
