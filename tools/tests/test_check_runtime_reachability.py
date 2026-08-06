"""Rule #59 — unit tests for `tools/check_runtime_reachability.py` (Rule #16).

The gate enforces Rule #16 (Runtime Reachability Invariant): every entry
in `docs/system/UI_RUNTIME_REACH.yaml` must have a `runtime_consumer`
whose file + symbol actually exist. The F12 fault class (UI option
silently dropped between layers) is the founding instance: a wizard
collects a knob, the schema accepts it, but the C++ runner ignores it
— the registry then drifts from reality.

The 5 mandatory test cases per Rule #59:
 1. negative — entry references a non-existent file OR a symbol that
    isn't in the referenced file.
 2. positive — entry's runtime_consumer + e2e_test both resolve.
 3. allow-list — `removed` status skips ui_location resolution;
    `ui_orphan` + `mock_debt_id` cross-reference is honored.
 4. edge case — invalid status, missing fields, multi-consumer YAML
    block, narration arrows, malformed `file:symbol` shape — all
    handled without crashing.
 5. smoke — the gate's CLI runs against the live registry.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_runtime_reachability.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_runtime_reachability", GATE_PATH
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
# 1. Negative — drift detection
# ---------------------------------------------------------------------------


def test_negative_runtime_consumer_file_missing(gate, monkeypatch) -> None:
    """A wired entry whose runtime_consumer file does NOT exist is
    flagged as `runtime_consumer_path_missing`."""
    # No mock debt cross-check needed for this scenario.
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    entries = [
        {
            "id": "ghost-field",
            "status": "wired",
            "ui_location": None,
            "runtime_consumer": "py_glue/m13_py/server/__nonexistent_file__.py:foo",
            "e2e_test": None,
        }
    ]
    issues = gate.audit_entries(entries)
    kinds = [i.kind for i in issues]
    assert "runtime_consumer_path_missing" in kinds


def test_negative_runtime_consumer_symbol_missing(
    gate, tmp_path, monkeypatch
) -> None:
    """The file exists but the named symbol is NOT in it — flagged as
    `runtime_consumer_symbol_missing`."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    (tmp_path / "py_glue" / "m13_py" / "server").mkdir(parents=True)
    f = tmp_path / "py_glue" / "m13_py" / "server" / "presets.py"
    f.write_text("def build_simulator(): pass\n", encoding="utf-8")
    entries = [
        {
            "id": "drifted-symbol",
            "status": "wired",
            "ui_location": None,
            "runtime_consumer": "py_glue/m13_py/server/presets.py:vanished_function",
            "e2e_test": None,
        }
    ]
    issues = gate.audit_entries(entries)
    kinds = [i.kind for i in issues]
    assert "runtime_consumer_symbol_missing" in kinds


def test_negative_multiline_pytest_symbol_continuation_is_verified(
    gate, tmp_path, monkeypatch
) -> None:
    """Indented ``::test`` lines inherit the preceding test file.

    This is the false-green shape that let the payload-mass registry cite
    deleted tests while the gate checked only that the file existed.
    """
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    (tmp_path / "ui.vue").write_text("<template />\n", encoding="utf-8")
    (tmp_path / "runtime.py").write_text("def consume(): pass\n", encoding="utf-8")
    (tmp_path / "test_runtime.py").write_text(
        "class TestRuntime:\n    def test_present(self): pass\n",
        encoding="utf-8",
    )
    issues = gate.audit_entries([{
        "id": "continued-test",
        "status": "wired",
        "ui_location": "ui.vue",
        "runtime_consumer": "runtime.py::consume",
        "e2e_test": (
            "test_runtime.py\n"
            "  ::TestRuntime::test_present\n"
            "  ::TestRuntime::test_deleted"
        ),
    }])
    assert any(
        issue.kind == "e2e_test_symbol_missing"
        and "test_deleted" in issue.detail
        for issue in issues
    )


def test_negative_ui_symbol_missing_from_existing_file(
    gate, tmp_path, monkeypatch
) -> None:
    """A real UI file is insufficient when `file::symbol` claims an
    element that is not rendered — the original SMC false-positive."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    (tmp_path / "Card.vue").write_text(
        '<input data-field="smc-k-roll" />\n',
        encoding="utf-8",
    )
    (tmp_path / "factory.py").write_text(
        "def apply_smc(): pass\n",
        encoding="utf-8",
    )
    issues = gate.audit_entries([{
        "id": "smc-moment-max-pitch",
        "status": "wired",
        "ui_location": 'Card.vue::data-field="smc-moment-max-pitch"',
        "runtime_consumer": "factory.py:apply_smc",
        "e2e_test": None,
    }])
    assert any(i.kind == "ui_location_symbol_missing" for i in issues)


def test_negative_invalid_status_flagged(gate, monkeypatch) -> None:
    """`status` outside `VALID_STATUSES` is flagged."""
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    entries = [
        {
            "id": "bad-status",
            "status": "unknown_state",
            "ui_location": None,
            "runtime_consumer": None,
            "e2e_test": None,
        }
    ]
    issues = gate.audit_entries(entries)
    assert any(i.kind == "status_invalid" for i in issues)


# ---------------------------------------------------------------------------
# 2. Positive — wired entry whose pieces all resolve
# ---------------------------------------------------------------------------


def test_positive_wired_entry_resolves_cleanly(
    gate, tmp_path, monkeypatch
) -> None:
    """A wired entry whose ui_location + runtime_consumer + e2e_test all
    resolve to real files + real symbols produces ZERO issues."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    # ui_location
    (tmp_path / "web" / "src" / "views").mkdir(parents=True)
    (tmp_path / "web" / "src" / "views" / "Page12.vue").write_text(
        "<template></template>\n", encoding="utf-8"
    )
    # runtime_consumer
    (tmp_path / "py_glue" / "m13_py" / "server").mkdir(parents=True)
    (tmp_path / "py_glue" / "m13_py" / "server" / "presets.py").write_text(
        "def build_simulator():\n    pass\n", encoding="utf-8"
    )
    # e2e_test
    (tmp_path / "py_glue" / "tests").mkdir(parents=True)
    (tmp_path / "py_glue" / "tests" / "test_x.py").write_text(
        "def test_full_path():\n    assert True\n", encoding="utf-8"
    )
    entries = [
        {
            "id": "fully-wired",
            "status": "wired",
            "ui_location": "web/src/views/Page12.vue",
            "runtime_consumer": "py_glue/m13_py/server/presets.py:build_simulator",
            "e2e_test": "py_glue/tests/test_x.py::test_full_path",
        }
    ]
    issues = gate.audit_entries(entries)
    assert issues == [], f"expected zero issues, got: {[i.kind for i in issues]}"


def test_positive_wired_entry_resolves_exact_ui_symbol(
    gate, tmp_path, monkeypatch
) -> None:
    """`file::symbol` proves the actual data-field exists in the UI file."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    (tmp_path / "Card.vue").write_text(
        '<input data-field="smc-moment-max-pitch" />\n',
        encoding="utf-8",
    )
    (tmp_path / "factory.py").write_text(
        "def apply_smc(): pass\n",
        encoding="utf-8",
    )
    issues = gate.audit_entries([{
        "id": "smc-moment-max-pitch",
        "status": "wired",
        "ui_location": 'Card.vue::data-field="smc-moment-max-pitch"',
        "runtime_consumer": "factory.py:apply_smc",
        "e2e_test": None,
    }])
    assert issues == []


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — removed status + mock_debt cross-reference
# ---------------------------------------------------------------------------


def test_allow_list_removed_status_skips_ui_resolution(
    gate, monkeypatch
) -> None:
    """A `removed` entry documents an amputated field; its `ui_location`
    is the sentinel `REMOVED` and MUST NOT be resolved to a file."""
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: {"amputated-field-debt"})
    entries = [
        {
            "id": "amputated-field",
            "status": "removed",
            "ui_location": "REMOVED",  # sentinel — would not resolve
            "runtime_consumer": None,
            "e2e_test": None,
            "mock_debt_id": "amputated-field-debt",
        }
    ]
    issues = gate.audit_entries(entries)
    # `removed` is in VALID_STATUSES + ui_location skipped → no issues
    assert issues == []


def test_allow_list_ui_orphan_requires_mock_debt(gate, monkeypatch) -> None:
    """`status: ui_orphan` MUST cross-reference `mock_debt_id`.
    Absence is flagged; presence is honored."""
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: {"my-debt-id"})
    # missing mock_debt_id → flagged
    entries_missing = [
        {
            "id": "orphan-without-debt",
            "status": "ui_orphan",
            "ui_location": None,
            "runtime_consumer": None,
            "e2e_test": None,
        }
    ]
    issues_missing = gate.audit_entries(entries_missing)
    assert any(i.kind == "mock_debt_id_missing" for i in issues_missing)
    # present + known → clean
    entries_present = [
        {
            "id": "orphan-with-debt",
            "status": "ui_orphan",
            "ui_location": None,
            "runtime_consumer": None,
            "e2e_test": None,
            "mock_debt_id": "my-debt-id",
        }
    ]
    issues_present = gate.audit_entries(entries_present)
    assert not any(i.kind.startswith("mock_debt_id") for i in issues_present)


# ---------------------------------------------------------------------------
# 4. Edge — helpers + malformed input
# ---------------------------------------------------------------------------


def test_edge_split_multi_consumers_strips_narration(gate) -> None:
    """Multi-line YAML block with narration arrows (`→`) — only the
    file/symbol chunks pass through, narration is silently skipped."""
    ref = (
        "presets.py:build_simulator\n"
        "  → _go_len = geometry_override.length_m\n"
        "  → preset.L_ref (replaces catalog)\n"
        "+ vehicle-yaml.ts:dumpVehicleYaml"
    )
    chunks = gate._split_multi_consumers(ref)
    # Narration lines starting with → are skipped; only 2 real chunks remain.
    assert "presets.py:build_simulator" in chunks
    assert any("vehicle-yaml.ts" in c for c in chunks)
    assert not any(c.startswith("→") for c in chunks)


def test_edge_clean_symbol_token_strips_parens_and_arrows(gate) -> None:
    """`_clean_symbol_token` normalises `_make_aero (WASM)` → `_make_aero`,
    drops pure line numbers, splits on `::`."""
    assert gate._clean_symbol_token("_make_aero (WASM helper)") == "_make_aero"
    # Pure line number → empty (`piece.isdigit()` branch)
    assert gate._clean_symbol_token("1085") == ""
    # `::` separator (pytest-nested)
    assert gate._clean_symbol_token("TestClass::test_method") == "TestClass"


def test_edge_file_contains_symbol_handles_dotted(
    gate, tmp_path, monkeypatch
) -> None:
    """`StagePreset.canard_geom` is accepted when EITHER `StagePreset`
    OR `canard_geom` appears in the file (the operator's intuitive
    reading)."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    p = tmp_path / "preset.py"
    p.write_text("class StagePreset:\n    pass\n", encoding="utf-8")
    assert gate._file_contains_symbol(p, "StagePreset.canard_geom") is True
    assert gate._file_contains_symbol(p, "StagePreset") is True
    assert gate._file_contains_symbol(p, "nonexistent") is False


def test_edge_expand_brace_groups(gate) -> None:
    """Shell-style `draw{A,B,C}` expands to [drawA, drawB, drawC]; a
    token with no brace group is returned unchanged; inner whitespace
    is trimmed."""
    assert gate._expand_brace_groups("draw{LosRate,TimeToGo,Zem}") == [
        "drawLosRate",
        "drawTimeToGo",
        "drawZem",
    ]
    assert gate._expand_brace_groups("drawMargins") == ["drawMargins"]
    assert gate._expand_brace_groups("f{ a , b }") == ["fa", "fb"]


def test_edge_resolve_symbol_expands_brace_notation(
    gate, tmp_path, monkeypatch
) -> None:
    """`_resolve_symbol_in_file` expands `Panel.vue::draw{A,B}` so each
    `drawA` / `drawB` is verified individually — the Rule #15 root-cause
    closure for the brace-notation phantom `*_symbol_missing` drift."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    panel = tmp_path / "Panel.vue"
    panel.write_text(
        "function drawLosRate() {}\nfunction drawTimeToGo() {}\n",
        encoding="utf-8",
    )
    resolved = gate._resolve_symbol_in_file("Panel.vue::draw{LosRate,TimeToGo}")
    assert len(resolved) == 1
    resolved_path, symbols = resolved[0]
    assert symbols == ["drawLosRate", "drawTimeToGo"]
    assert all(gate._file_contains_symbol(resolved_path, s) for s in symbols)


def test_edge_non_dict_entry_flagged(gate, monkeypatch) -> None:
    """A non-mapping entry in the registry produces a `shape` issue
    rather than crashing the gate."""
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    issues = gate.audit_entries(["not-a-dict"])
    assert any(i.kind == "shape" for i in issues)


# ---------------------------------------------------------------------------
# 5. Smoke — live registry CLI run
# ---------------------------------------------------------------------------


def test_smoke_live_registry_runs_without_crash() -> None:
    """The gate's CLI MUST run against the live registry without
    crashing. The returncode may be 0 (no drift) or 1 (known drift
    that hasn't been migrated yet)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    # Exit 2 = registry missing (catastrophic) — fail the smoke test.
    assert result.returncode in (0, 1), (
        f"unexpected exit {result.returncode}:\n"
        f"--- STDOUT ---\n{result.stdout[-2000:]}\n"
        f"--- STDERR ---\n{result.stderr[-2000:]}"
    )


def test_smoke_json_flag_emits_parseable_output() -> None:
    """`--json` emits a JSON array (possibly empty). The flag must
    parse cleanly even when issues are present."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode in (0, 1)
    import json
    payload = json.loads(result.stdout)
    assert isinstance(payload, list)
