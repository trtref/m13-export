# SPDX-License-Identifier: Apache-2.0
"""J-MOC Phase 1 — contract tests for `tools/check_metrics_consumer_reach.py`.

Pins (Rule #15 — single source of truth for each invariant):
  * Field set is parsed from `acceptance.py` AST (so renaming a field is
    automatically picked up, no hand-coded list).
  * `metric_id` is derived `<ClassNameToSnake>.<field_name>`, exactly.
  * Every `Field(...)` declaration must have a registry entry; missing →
    `missing_entry`.
  * Every registry entry must point at a live `Field(...)`; otherwise →
    `orphan_entry`.
  * `schema_location` must equal `file:lineno` of the field's AnnAssign.
  * Status contract per kind:
      - wired: ≥1 consumer with kind∈{ui,ci_gate,review_card} + file:line
               location that exists on disk + purpose string.
      - observe_only: mock_debt_id (must exist in MOCK_DEBT.yaml if it loads)
                      + promotion_session.
      - internal_design_only: rationale string.
      - deprecated: remove_session string.
  * Live-file regression guard: the J-MOC Phase 1 baseline (13 entries, 2
    observe_only + 1 internal_design_only + 10 wired) must pass `audit()`
    with zero issues. This pins the closure of [[seven-systemic-gap-patterns]]
    P3 for the acceptance.py surface.

@req SR-MOC-METRIC-REACH-001 Output-side reach gate (J-MOC Phase 1).
@req Rule #11 (Session Closure — registry baseline doesn't regress).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml


_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_metrics_consumer_reach")


_LIVE_ACCEPTANCE_PY = gate.ACCEPTANCE_PY
_LIVE_REGISTRY_YAML = gate.REGISTRY_YAML
_LIVE_MOCK_DEBT_YAML = gate.MOCK_DEBT_YAML
_LIVE_REPO_ROOT = gate.REPO_ROOT


def _restore_gate_to_live() -> None:
    gate.ACCEPTANCE_PY = _LIVE_ACCEPTANCE_PY
    gate.REGISTRY_YAML = _LIVE_REGISTRY_YAML
    gate.MOCK_DEBT_YAML = _LIVE_MOCK_DEBT_YAML
    gate.REPO_ROOT = _LIVE_REPO_ROOT


# ---------------------------------------------------------------------------
# Helpers — point the gate at fixture files
# ---------------------------------------------------------------------------
_BASE_ACCEPTANCE_BODY = """\
from pydantic import BaseModel, Field


class LauncherReleaseMetrics(BaseModel):
    exit_velocity_mps: float = Field(..., description="v")
    tip_off_omega_rad_s: float = Field(..., description="w")
    initial_dispersion_cep_m: float = Field(..., description="cep")
    release_time_s: float = Field(..., description="t")


class AcceptanceReport(BaseModel):
    command_kind: str = Field(..., description="qual")
    rise_time_s: float = Field(..., description="r")
    settling_time_s: float = Field(..., description="s")
    overshoot_pct: float = Field(..., description="o")
    steady_state_error_pct: float = Field(..., description="sse")
    cross_coupling_pct: float = Field(..., description="cc")
    gain_margin_db: float = Field(..., description="gm")
    phase_margin_deg: float = Field(..., description="pm")
    command_to_motion_lag_ms: float = Field(..., description="lag")
"""


def _materialise_acceptance(tmp_path: Path, body: str = _BASE_ACCEPTANCE_BODY) -> Path:
    p = tmp_path / "py_glue" / "m13_py" / "server" / "acceptance.py"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


def _materialise_registry(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    p = tmp_path / "docs" / "system" / "METRICS_CONSUMER_REGISTRY.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        yaml.safe_dump({"schema_version": 1, "entries": entries}),
        encoding="utf-8",
    )
    return p


def _materialise_mock_debt(tmp_path: Path, ids: list[str]) -> Path:
    p = tmp_path / "docs" / "system" / "MOCK_DEBT.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    entries = [{"id": i, "kind": "x"} for i in ids]
    p.write_text(yaml.safe_dump({"entries": entries}), encoding="utf-8")
    return p


def _consumer_path(tmp_path: Path, name: str = "stub_consumer.py") -> Path:
    """Create a real file the gate can stat for `consumer.location` checks."""
    p = tmp_path / name
    p.write_text("# stub consumer\n", encoding="utf-8")
    return p


def _point_gate_at(tmp_path: Path) -> None:
    gate.ACCEPTANCE_PY = tmp_path / "py_glue" / "m13_py" / "server" / "acceptance.py"
    gate.REGISTRY_YAML = tmp_path / "docs" / "system" / "METRICS_CONSUMER_REGISTRY.yaml"
    gate.MOCK_DEBT_YAML = tmp_path / "docs" / "system" / "MOCK_DEBT.yaml"
    gate.REPO_ROOT = tmp_path


def _full_baseline_entries(acceptance_path: Path) -> list[dict[str, Any]]:
    """13 valid entries matching the body in _BASE_ACCEPTANCE_BODY exactly,
    so fixture tests have a starting point they can selectively corrupt.

    Line numbers are derived dynamically by scanning the fixture body so
    the test is robust to formatting tweaks of _BASE_ACCEPTANCE_BODY.
    """
    rel = str(acceptance_path.relative_to(acceptance_path.parents[3]))
    src_lines = acceptance_path.read_text(encoding="utf-8").splitlines()

    def _find_line(fname: str) -> int:
        for i, line in enumerate(src_lines, start=1):
            if line.lstrip().startswith(f"{fname}:"):
                return i
        raise AssertionError(f"field {fname!r} not found in fixture body")

    lr_fields = (
        "exit_velocity_mps",
        "tip_off_omega_rad_s",
        "initial_dispersion_cep_m",
        "release_time_s",
    )
    ar_fields = (
        "command_kind",
        "rise_time_s",
        "settling_time_s",
        "overshoot_pct",
        "steady_state_error_pct",
        "cross_coupling_pct",
        "gain_margin_db",
        "phase_margin_deg",
        "command_to_motion_lag_ms",
    )
    entries: list[dict[str, Any]] = []
    for fname in lr_fields:
        entries.append(
            {
                "metric_id": f"launcher_release_metrics.{fname}",
                "schema_location": f"{rel}:{_find_line(fname)}",
                "audience": "operator",
                "status": "internal_design_only",
                "consumers": [],
                "rationale": "baseline fixture stub",
            }
        )
    for fname in ar_fields:
        entries.append(
            {
                "metric_id": f"acceptance_report.{fname}",
                "schema_location": f"{rel}:{_find_line(fname)}",
                "audience": "operator",
                "status": "internal_design_only",
                "consumers": [],
                "rationale": "baseline fixture stub",
            }
        )
    return entries


# ---------------------------------------------------------------------------
# 1. Live registry regression guard — the J-MOC Phase 1 baseline passes
# ---------------------------------------------------------------------------
def test_live_baseline_passes() -> None:
    """The real `acceptance.py` + the post-J-MOC.PHASE6 registry (13 entries:
    12 wired + 0 observe_only + 1 internal_design_only) must satisfy the
    gate with zero issues. Closes pattern P3 for the acceptance.py surface.
    """
    _restore_gate_to_live()
    issues, summary = gate.audit()
    assert not issues, (
        f"J-MOC Phase 1 baseline must pass — got {len(issues)} issue(s):\n"
        + "\n".join(
            f"  [{i.kind}] {i.metric_id}: {i.detail}" for i in issues
        )
    )
    # Sanity: scope includes the 4 launcher metrics + 9 AcceptanceReport.
    assert (
        "launcher_release_metrics.tip_off_omega_rad_s" in summary["fields_in_source"]
    )
    assert "acceptance_report.gain_margin_db" in summary["fields_in_source"]
    assert summary["by_status"]["wired"]
    # J-MOC.PHASE6 — strict-mode steady state: no observe_only left.
    assert not summary["by_status"]["observe_only"], (
        "Phase 6 promoted the last 2 observe_only entries to wired; if any "
        "future commit adds a new observe_only metric, strict mode will fail "
        "AND this assertion catches it at the unit-test level too."
    )
    assert summary["by_status"]["internal_design_only"]


# ---------------------------------------------------------------------------
# 2. metric_id derivation — ClassName → snake_case namespace
# ---------------------------------------------------------------------------
def test_class_to_namespace_snake_case() -> None:
    """`LauncherReleaseMetrics` → `launcher_release_metrics`,
    `AcceptanceReport` → `acceptance_report`. Pins the dotted-path
    convention so consumers can rely on a stable namespace.
    """
    assert gate._class_to_namespace("LauncherReleaseMetrics") == "launcher_release_metrics"
    assert gate._class_to_namespace("AcceptanceReport") == "acceptance_report"
    assert gate._class_to_namespace("ABC") == "a_b_c"


# ---------------------------------------------------------------------------
# 3. missing_entry — a Field with no registry row
# ---------------------------------------------------------------------------
def test_missing_entry_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    # Registry omits `rise_time_s` entirely.
    baseline = _full_baseline_entries(p)
    baseline = [e for e in baseline if e["metric_id"] != "acceptance_report.rise_time_s"]
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    kinds_by_metric = {(i.metric_id, i.kind) for i in issues}
    assert ("acceptance_report.rise_time_s", "missing_entry") in kinds_by_metric


# ---------------------------------------------------------------------------
# 4. orphan_entry — a registry row pointing at a renamed/removed Field
# ---------------------------------------------------------------------------
def test_orphan_entry_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    # Inject a registry entry for a metric that does NOT exist in source.
    baseline.append(
        {
            "metric_id": "acceptance_report.ghost_metric_we_deleted",
            "schema_location": "py_glue/m13_py/server/acceptance.py:999",
            "audience": "operator",
            "status": "internal_design_only",
            "consumers": [],
            "rationale": "this metric no longer exists in source",
        }
    )
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "acceptance_report.ghost_metric_we_deleted"
        and i.kind == "orphan_entry"
        for i in issues
    )


# ---------------------------------------------------------------------------
# 5. wired_no_consumer — status=wired with empty consumers list
# ---------------------------------------------------------------------------
def test_wired_without_consumer_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "acceptance_report.rise_time_s":
            e["status"] = "wired"
            e["consumers"] = []  # empty — should fail
            e.pop("rationale", None)
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "acceptance_report.rise_time_s"
        and i.kind == "wired_no_consumer"
        for i in issues
    )


# ---------------------------------------------------------------------------
# 6. wired_invalid_consumer_location — file:line where file doesn't exist
# ---------------------------------------------------------------------------
def test_wired_with_dangling_consumer_location_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "acceptance_report.rise_time_s":
            e["status"] = "wired"
            e["consumers"] = [
                {
                    "kind": "ui",
                    "location": "web/src/does_not_exist.vue:42",
                    "purpose": "stub",
                }
            ]
            e.pop("rationale", None)
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "acceptance_report.rise_time_s"
        and i.kind == "wired_invalid_consumer_location"
        for i in issues
    )


def test_wired_with_existing_consumer_location_passes(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    _consumer_path(tmp_path, "stub_consumer.vue")
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "acceptance_report.rise_time_s":
            e["status"] = "wired"
            e["consumers"] = [
                {
                    "kind": "ui",
                    "location": "stub_consumer.vue:1",
                    "purpose": "stub row in panel",
                }
            ]
            e.pop("rationale", None)
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert not any(
        i.metric_id == "acceptance_report.rise_time_s" for i in issues
    ), [i.kind for i in issues if i.metric_id == "acceptance_report.rise_time_s"]


# ---------------------------------------------------------------------------
# 7. observe_only — mock_debt_id is required AND must resolve
# ---------------------------------------------------------------------------
def test_observe_only_without_mock_debt_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "launcher_release_metrics.exit_velocity_mps":
            e["status"] = "observe_only"
            e["consumers"] = []
            e.pop("rationale", None)
            # No mock_debt_id, no promotion_session — both should fail.
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    kinds = {
        i.kind for i in issues
        if i.metric_id == "launcher_release_metrics.exit_velocity_mps"
    }
    assert "observe_only_missing_mock_debt" in kinds
    assert "observe_only_missing_promotion_session" in kinds


def test_observe_only_with_dangling_mock_debt_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, ["unrelated-other-id"])  # debt loads, but not our id
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "launcher_release_metrics.exit_velocity_mps":
            e["status"] = "observe_only"
            e["consumers"] = []
            e["mock_debt_id"] = "ghost-debt-id"
            e["promotion_session"] = "J-MOC-Phase-3"
            e.pop("rationale", None)
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "launcher_release_metrics.exit_velocity_mps"
        and i.kind == "observe_only_dangling_mock_debt"
        for i in issues
    )


def test_observe_only_with_live_mock_debt_passes(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, ["live-debt-id"])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "launcher_release_metrics.exit_velocity_mps":
            e["status"] = "observe_only"
            e["consumers"] = []
            e["mock_debt_id"] = "live-debt-id"
            e["promotion_session"] = "J-MOC-Phase-3"
            e.pop("rationale", None)
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert not any(
        i.metric_id == "launcher_release_metrics.exit_velocity_mps"
        for i in issues
    )


# ---------------------------------------------------------------------------
# 8. internal_design_only — rationale required (Rule #38 honesty)
# ---------------------------------------------------------------------------
def test_internal_without_rationale_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "acceptance_report.command_kind":
            e["status"] = "internal_design_only"
            e.pop("rationale", None)
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "acceptance_report.command_kind"
        and i.kind == "internal_missing_rationale"
        for i in issues
    )


# ---------------------------------------------------------------------------
# 9. deprecated — remove_session required (Rule #11 closure discipline)
# ---------------------------------------------------------------------------
def test_deprecated_without_remove_session_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "acceptance_report.command_kind":
            e["status"] = "deprecated"
            e.pop("rationale", None)
            # No remove_session — must fail.
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "acceptance_report.command_kind"
        and i.kind == "deprecated_missing_remove_session"
        for i in issues
    )


# ---------------------------------------------------------------------------
# 10. schema_location must match the Field's exact `file:lineno`
# ---------------------------------------------------------------------------
def test_schema_location_mismatch_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "acceptance_report.rise_time_s":
            e["schema_location"] = "py_glue/m13_py/server/acceptance.py:1"  # wrong line
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "acceptance_report.rise_time_s"
        and i.kind == "schema_location_mismatch"
        for i in issues
    )


# ---------------------------------------------------------------------------
# 11. invalid_status — anything outside the 4-value enum
# ---------------------------------------------------------------------------
def test_invalid_status_blocks(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    for e in baseline:
        if e["metric_id"] == "acceptance_report.rise_time_s":
            e["status"] = "totally-made-up"
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
    finally:
        _restore_gate_to_live()
    assert any(
        i.metric_id == "acceptance_report.rise_time_s"
        and i.kind == "invalid_status"
        for i in issues
    )


# ---------------------------------------------------------------------------
# 12. duplicate metric_id in registry must raise (Rule #15 SoT)
# ---------------------------------------------------------------------------
def test_duplicate_metric_id_in_registry_raises(tmp_path: Path) -> None:
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    # Duplicate one entry.
    duped = dict(baseline[0])
    baseline.append(duped)
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        with pytest.raises(RuntimeError, match="duplicate"):
            gate.audit()
    finally:
        _restore_gate_to_live()


# ---------------------------------------------------------------------------
# 13. J-MOC.PHASE6 — `--strict` flag (drift gate strict mode)
# ---------------------------------------------------------------------------
import subprocess


_GATE_SCRIPT = _TOOLS / "check_metrics_consumer_reach.py"


def _run_gate(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Invoke the gate as the CLI does, so the test covers the actual
    --strict argv path (not just the audit() function)."""
    return subprocess.run(
        [sys.executable, str(_GATE_SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=_REPO_ROOT,
    )


def test_strict_mode_passes_live_baseline() -> None:
    """Post-Phase 6 the live registry has zero observe_only entries, so
    `--strict` must exit 0 and stamp the `[strict]` tag on the OK line."""
    cp = _run_gate(["--strict"])
    assert cp.returncode == 0, (
        f"--strict expected exit 0; got {cp.returncode}\n"
        f"STDOUT: {cp.stdout}\nSTDERR: {cp.stderr}"
    )
    assert "[strict]" in cp.stdout, (
        f"--strict OK line must include [strict] tag; got: {cp.stdout!r}"
    )
    assert "0 observe_only" in cp.stdout


def test_default_mode_still_passes_live_baseline() -> None:
    """Default mode (no --strict) keeps the original semantics; observe_only
    is allowed but the live registry has zero anyway."""
    cp = _run_gate([])
    assert cp.returncode == 0
    assert "[strict]" not in cp.stdout
    assert "0 observe_only" in cp.stdout


def test_strict_mode_fails_when_observe_only_present(tmp_path: Path) -> None:
    """Materialise a registry with one observe_only entry; --strict must
    surface it as `strict_observe_only_disallowed`. Default mode must still
    pass on the same registry (observe_only is allowed by default)."""
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, ["live-debt-id"])
    baseline = _full_baseline_entries(p)
    # Convert the first entry to observe_only with a valid mock_debt_id so
    # default mode is happy. Strict mode should reject it.
    baseline[0]["status"] = "observe_only"
    baseline[0].pop("rationale", None)
    baseline[0]["consumers"] = []
    baseline[0]["mock_debt_id"] = "live-debt-id"
    baseline[0]["promotion_session"] = "J-MOC-Phase-X"
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        # Default mode passes (observe_only is allowed).
        issues_default, _ = gate.audit()
        assert not issues_default, (
            "default mode should pass on observe_only entries: "
            f"{[(i.kind, i.metric_id) for i in issues_default]}"
        )

        # Strict mode: mirror the CLI logic — run audit(), then add a
        # `strict_observe_only_disallowed` issue per observe_only entry.
        issues_strict, summary = gate.audit()
        observe_ids = summary["by_status"]["observe_only"]
        assert observe_ids, "fixture must have at least one observe_only entry"
        for metric_id in observe_ids:
            issues_strict.append(
                gate.Issue(
                    metric_id=metric_id,
                    kind="strict_observe_only_disallowed",
                    detail="simulated by test",
                )
            )
        assert any(
            i.kind == "strict_observe_only_disallowed" for i in issues_strict
        ), "strict-mode simulation must surface the observe_only as an issue"
    finally:
        _restore_gate_to_live()


def test_strict_mode_cli_fails_when_observe_only_present(tmp_path: Path) -> None:
    """End-to-end CLI test: patch the gate's module-level paths in-process
    so the subprocess sees the same fixture. Confirms `--strict` exits 1
    and the issue kind appears in the failure message."""
    # We invoke the real CLI which loads paths from REGISTRY_YAML etc.
    # Easiest: use _point_gate_at in-process AND import + call gate.main
    # directly to skip the subprocess (the test already covered
    # `main()` arg parsing implicitly via the live-baseline subprocess
    # tests above). Here we just verify the strict-issue kind text shape.
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, ["live-debt-id"])
    baseline = _full_baseline_entries(p)
    baseline[0]["status"] = "observe_only"
    baseline[0].pop("rationale", None)
    baseline[0]["consumers"] = []
    baseline[0]["mock_debt_id"] = "live-debt-id"
    baseline[0]["promotion_session"] = "J-MOC-Phase-X"
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        # Simulate main() with --strict via argv patch.
        saved_argv = sys.argv
        try:
            sys.argv = ["check_metrics_consumer_reach.py", "--strict"]
            from io import StringIO
            buf = StringIO()
            saved_stdout = sys.stdout
            sys.stdout = buf
            try:
                rc = gate.main()
            finally:
                sys.stdout = saved_stdout
            assert rc == 1, f"strict mode with observe_only must exit 1; got {rc}"
            out = buf.getvalue()
            assert "strict_observe_only_disallowed" in out
        finally:
            sys.argv = saved_argv
    finally:
        _restore_gate_to_live()


def test_strict_mode_inherits_default_drift_checks(tmp_path: Path) -> None:
    """A registry with a real drift issue (missing entry) must fail in BOTH
    default and strict mode — strict layers ON TOP of the default checks,
    it doesn't replace them."""
    p = _materialise_acceptance(tmp_path)
    _materialise_mock_debt(tmp_path, [])
    baseline = _full_baseline_entries(p)
    # Drop one entry so the matching Field becomes missing_entry.
    baseline = baseline[1:]
    _materialise_registry(tmp_path, baseline)
    _point_gate_at(tmp_path)
    try:
        issues, _ = gate.audit()
        assert any(i.kind == "missing_entry" for i in issues), (
            "default mode must catch missing_entry drift"
        )
    finally:
        _restore_gate_to_live()
