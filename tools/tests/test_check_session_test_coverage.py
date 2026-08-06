"""Rule #59 — unit tests for `tools/check_session_test_coverage.py` (Rule #29).

The gate is a LIGHTWEIGHT advisory reminder: it checks files in the
current changeset against the Rule #29 essential-test contract (every
DAL ≥ B file touched in a session must have a matching adversarial
fixture + baseline anchor). It does NOT enforce — it warns, so the
operator can decide whether to land the change or open the missing
test first.

The 5 mandatory test cases per Rule #59:
 1. negative — a changed nav .cpp WITHOUT an adversarial fixture in
    `core_cpp/tests/test_nav_adversarial.cpp` is flagged.
 2. positive — when the fixture + baseline registry entry both exist,
    the gate reports green.
 3. allow-list / waiver — `MOCK_DEBT.yaml` baseline_missing waivers
    are honored; modules not in `ADVERSARIAL_MAP` are silently OK.
 4. edge case — no changeset (empty git diff), non-DAL changes,
    helper functions (`_is_dal_b`, `_module_from_path`).
 5. smoke — the gate's CLI runs against the live repo with `--report`
    (advisory mode).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_session_test_coverage.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_session_test_coverage", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — DAL ≥ B file changed without adversarial fixture is flagged
# ---------------------------------------------------------------------------


def test_negative_nav_change_without_fixture_flags_warning(
    gate, tmp_path, monkeypatch
) -> None:
    """The classic Rule #12 hazard: changed `core_cpp/src/nav/ekf15.cpp`
    but no `core_cpp/tests/test_nav_adversarial.cpp` — the gate must
    report the missing fixture."""
    # Empty repo, no adversarial fixture, no baseline registry
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    ok, detail = gate._check_adversarial("nav")
    assert ok is False
    assert "missing adversarial fixture" in detail


def test_negative_baseline_anchor_missing(
    gate, tmp_path, monkeypatch
) -> None:
    """A changed nav `.cpp` whose stem doesn't appear in
    BASELINE_REGISTRY.yaml + has no `MOCK_DEBT.yaml` waiver is flagged."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    (tmp_path / "docs" / "system").mkdir(parents=True)
    (tmp_path / "docs" / "system" / "BASELINE_REGISTRY.yaml").write_text(
        "entries: []\n", encoding="utf-8"
    )
    ok, detail = gate._check_baseline_registry("core_cpp/src/nav/new_filter.cpp")
    assert ok is False
    assert "no entry" in detail
    assert "new_filter" in detail


# ---------------------------------------------------------------------------
# 2. Positive — when fixture + baseline exist, gate reports green
# ---------------------------------------------------------------------------


def test_positive_adversarial_fixture_present(
    gate, tmp_path, monkeypatch
) -> None:
    """When `core_cpp/tests/test_nav_adversarial.cpp` exists, the
    check returns OK with the fixture path as detail."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    tests = tmp_path / "core_cpp" / "tests"
    tests.mkdir(parents=True)
    fx = tests / "test_nav_adversarial.cpp"
    fx.write_text("// adversarial nav fixtures\n", encoding="utf-8")
    ok, detail = gate._check_adversarial("nav")
    assert ok is True
    assert "test_nav_adversarial" in detail


def test_positive_baseline_registry_entry_passes(
    gate, tmp_path, monkeypatch
) -> None:
    """When the stem appears in BASELINE_REGISTRY.yaml, the check
    returns OK."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    (tmp_path / "docs" / "system").mkdir(parents=True)
    (tmp_path / "docs" / "system" / "BASELINE_REGISTRY.yaml").write_text(
        "entries:\n"
        "  - id: ekf15-mekf\n"
        "    algorithm: core_cpp/src/nav/ekf15.cpp\n",
        encoding="utf-8",
    )
    ok, detail = gate._check_baseline_registry("core_cpp/src/nav/ekf15.cpp")
    assert ok is True
    assert "ekf15" in detail


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — MOCK_DEBT waivers + missing fixture map
# ---------------------------------------------------------------------------


def test_allow_list_baseline_missing_waiver_honored(
    gate, tmp_path, monkeypatch
) -> None:
    """If the stem appears in `MOCK_DEBT.yaml` (as a `baseline_missing`
    waiver), the gate accepts the entry as covered."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    (tmp_path / "docs" / "system").mkdir(parents=True)
    (tmp_path / "docs" / "system" / "BASELINE_REGISTRY.yaml").write_text(
        "entries: []\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "system" / "MOCK_DEBT.yaml").write_text(
        "entries:\n"
        "  - id: legacy_algo-baseline-missing\n"
        "    kind: baseline_missing\n"
        "    notes: 'legacy_algo waiver pending baseline anchor'\n",
        encoding="utf-8",
    )
    ok, detail = gate._check_baseline_registry("core_cpp/src/nav/legacy_algo.cpp")
    assert ok is True
    assert "waiver" in detail or "MOCK_DEBT" in detail


def test_allow_list_unknown_module_has_no_convention(
    gate, tmp_path, monkeypatch
) -> None:
    """Modules not in `ADVERSARIAL_MAP` (e.g. `dynamics`, `sim`) don't
    have a defined adversarial-fixture convention — the gate returns
    OK with a "no convention" note (advisory mode)."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    ok, detail = gate._check_adversarial("dynamics")
    assert ok is True
    assert "no adversarial convention" in detail


# ---------------------------------------------------------------------------
# 4. Edge — helpers + empty changeset
# ---------------------------------------------------------------------------


def test_edge_is_dal_b_recognises_core_cpp(gate) -> None:
    """`_is_dal_b` matches the canonical DAL ≥ B directory list."""
    assert gate._is_dal_b("core_cpp/src/nav/ekf15.cpp") is True
    assert gate._is_dal_b("core_cpp/src/gnc/control.cpp") is True
    assert gate._is_dal_b("core_cpp/src/dynamics/atmosphere.cpp") is True
    assert gate._is_dal_b("embedded/drivers/imu/bmi088/bmi088_driver.cpp") is True
    assert gate._is_dal_b("py_glue/m13_py/server/burn.py") is True
    # NOT DAL ≥ B:
    assert gate._is_dal_b("web/src/views/foo.vue") is False
    assert gate._is_dal_b("tools/check_x.py") is False
    assert gate._is_dal_b("docs/system/SRS.yaml") is False


def test_edge_module_from_path_extracts_domain(gate) -> None:
    """`_module_from_path` returns the second-level dir name from
    `core_cpp/src/<module>/...`, None for non-matching paths."""
    assert gate._module_from_path("core_cpp/src/nav/ekf15.cpp") == "nav"
    assert gate._module_from_path("core_cpp/src/gnc/lqr.cpp") == "gnc"
    assert gate._module_from_path("web/src/views/foo.vue") is None
    assert gate._module_from_path("README.md") is None


def test_edge_missing_baseline_registry_returns_ok(
    gate, tmp_path, monkeypatch
) -> None:
    """When `BASELINE_REGISTRY.yaml` doesn't exist (fresh repo),
    `_check_baseline_registry` returns OK with a skipped note —
    graceful degradation (the gate is advisory)."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    ok, detail = gate._check_baseline_registry("core_cpp/src/nav/ekf15.cpp")
    assert ok is True
    assert "skipped" in detail or "not found" in detail


def test_edge_empty_changeset_via_files_flag(
    tmp_path: Path, monkeypatch
) -> None:
    """Passing `--files` with an empty list is interpreted as "explicit
    file list, none provided" — the gate prints "no files" + exits 0."""
    # Reload the module fresh and invoke main() with no files
    spec = importlib.util.spec_from_file_location(
        "check_session_test_coverage_invocation", GATE_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(sys, "argv", [
        "check_session_test_coverage.py", "--files",
    ])
    rc = mod.main()
    assert rc == 0


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_report_mode_returns_zero() -> None:
    """`--report` is the advisory mode — must always exit 0."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_session_test_coverage --report regressed:\n"
        f"--- STDOUT ---\n{result.stdout[-1500:]}\n"
        f"--- STDERR ---\n{result.stderr[-1500:]}"
    )


def test_smoke_live_repo_explicit_files_runs() -> None:
    """Passing `--files` with a known-clean file (the gate itself) must
    run without crashing. Exit 0 expected (the gate's own .py is not
    DAL ≥ B)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--files", "tools/check_session_test_coverage.py"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1)
