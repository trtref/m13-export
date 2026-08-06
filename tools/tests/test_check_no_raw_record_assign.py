"""Rule #59 — unit tests for the F-MIS-4 CI gate.

The gate (`tools/check_no_raw_record_assign.py`) forbids raw rehydration
of a wire ``SimulationScenarioRecord.draft`` (or sibling ``VehicleRecord.draft``)
into a wizard store. These tests cover the contract:

  1. Negative — the gate detects the 4 forbidden patterns.
  2. Positive — the gate accepts the safe in-store partial spreads.
  3. Allow-list — files in the canonical store/adapter/api allow-list
     are not flagged even when they contain the patterns.
  4. ``__tests__/`` files are always allow-listed.
  5. Edge — malformed input doesn't crash; empty trees + non-TS files
     are skipped silently.
  6. Live-repo smoke — the gate's live run on the real codebase
     produces a clean result (regression guard).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_raw_record_assign.py"


def _load_gate():
    """Import the gate module fresh under a stable name."""
    spec = importlib.util.spec_from_file_location("check_no_raw_record_assign", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — the 4 forbidden patterns are detected
# ---------------------------------------------------------------------------
def test_detects_store_property_assign(tmp_path: Path, gate) -> None:
    """`mission.draft = response.draft` is the headline F-MIS-4 pattern."""
    f = tmp_path / "ViewMissionLoad.vue"
    f.write_text(
        "<script setup>\n"
        "const mission = useSimulationScenarioStore()\n"
        "async function load() {\n"
        "  const response = await api.get('/missions/x')\n"
        "  mission.draft = response.draft   // ← F-MIS-4 trap\n"
        "}\n"
        "</script>\n",
        encoding="utf-8",
    )
    hits = gate.scan_file(f)
    assert len(hits) == 1
    line_no, name, text = hits[0]
    assert line_no == 5
    assert "store property assign" in name
    assert "mission.draft = response.draft" in text


def test_detects_draft_value_unwrap_assign(tmp_path: Path, gate) -> None:
    """`draft.value = record.draft` is the Vue ref unwrap variant."""
    f = tmp_path / "store_buggy.ts"
    f.write_text(
        "export function bad() {\n"
        "  const record = api.fetch()\n"
        "  draft.value = record.draft  // ← F-MIS-4 trap (ref unwrap)\n"
        "}\n",
        encoding="utf-8",
    )
    hits = gate.scan_file(f)
    assert len(hits) == 1
    line_no, name, text = hits[0]
    assert line_no == 3
    assert "draft.value" in name
    assert "draft.value = record.draft" in text


def test_detects_object_assign_into_draft(tmp_path: Path, gate) -> None:
    """`Object.assign(mission.draft, response.draft)` — any-key copy
    that lands the camelCase nested keys at the snake_case slots."""
    f = tmp_path / "MissionLoader.vue"
    f.write_text(
        "<script setup>\n"
        "function load(response) {\n"
        "  Object.assign(mission.draft, response.draft)\n"
        "}\n"
        "</script>\n",
        encoding="utf-8",
    )
    hits = gate.scan_file(f)
    assert any("Object.assign" in name for _, name, _ in hits)
    # The matched text must carry the actual statement.
    assert any("Object.assign(mission.draft, response.draft)" in text
               for _, _, text in hits)


def test_detects_spread_of_whole_record_draft(tmp_path: Path, gate) -> None:
    """`draft = { ...record.draft }` spread of the whole wire shape."""
    f = tmp_path / "MissionLoader.vue"
    f.write_text(
        "<script setup>\n"
        "function load(record) {\n"
        "  const next = { ...record.draft }\n"
        "  draft.value = next\n"
        "}\n"
        "</script>\n",
        encoding="utf-8",
    )
    hits = gate.scan_file(f)
    assert any("spread" in name for _, name, _ in hits), [
        (n, t) for _, n, t in hits
    ]


# ---------------------------------------------------------------------------
# 2. Positive — safe in-store partial spreads + reads are NOT flagged
# ---------------------------------------------------------------------------
def test_accepts_safe_subspec_spread(tmp_path: Path, gate) -> None:
    """`{ ...vehicle.draft.frame, ...patch }` spreads a SUB-SPEC, not
    the whole `.draft`. The negative lookahead `(?!\\s*\\.\\w)` on the
    `\\.draft\\b` token ensures this benign pattern doesn't fire."""
    f = tmp_path / "Page12Frame.vue"
    f.write_text(
        "<script setup>\n"
        "function patch(p) {\n"
        "  const next: FrameSpec = { ...vehicle.draft.frame, ...p }\n"
        "  vehicle.update({ frame: next })\n"
        "}\n"
        "</script>\n",
        encoding="utf-8",
    )
    hits = gate.scan_file(f)
    assert hits == [], [(n, t) for _, n, t in hits]


def test_accepts_draft_read_in_condition(tmp_path: Path, gate) -> None:
    """`if (mission.draft) { ... }` and `mission.draft.missionType`
    are READS, not ASSIGNMENTS — the gate only flags writes."""
    f = tmp_path / "Page21.vue"
    f.write_text(
        "<script setup>\n"
        "if (mission.draft.missionType === null) {\n"
        "  console.log(vehicle.draft.frame.length_m)\n"
        "}\n"
        "</script>\n",
        encoding="utf-8",
    )
    hits = gate.scan_file(f)
    assert hits == []


def test_accepts_local_draft_initialised_from_fresh_factory(
    tmp_path: Path, gate,
) -> None:
    """`const draft = freshMissionDraft()` creates a fresh TS-shape
    draft — no `.draft` read on the RHS, so no match."""
    f = tmp_path / "Composer.ts"
    f.write_text(
        "const draft = freshMissionDraft()\n"
        "draft.missionType = 'ballistic'\n",
        encoding="utf-8",
    )
    hits = gate.scan_file(f)
    assert hits == []


# ---------------------------------------------------------------------------
# 3. Allow-list — canonical stores + adapters + api files are exempt
# ---------------------------------------------------------------------------
def test_allow_list_files_are_exempt(gate) -> None:
    """The allow-listed canonical files (the stores, the adapter, the
    api-client interface declarations) may legitimately contain the
    same patterns — the gate must skip them."""
    expected = {
        "web/src/composers/missionRecordToDraft.ts",
        "web/src/composers/missionSpecToDraft.ts",
        "web/src/stores/useSimulationScenarioStore.ts",
        "web/src/stores/useVehicleStore.ts",
        "web/src/api/simulationScenarios.ts",
        "web/src/api/vehicles.ts",
    }
    assert expected <= gate.ALLOW_LIST_FILES


def test_is_allowed_routes_canonical_paths(gate) -> None:
    """The `is_allowed()` helper resolves the canonical files + every
    `__tests__/` file as allow-listed."""
    canonical = REPO_ROOT / "web" / "src" / "composers" / "missionRecordToDraft.ts"
    assert gate.is_allowed(canonical) is True

    test_file = REPO_ROOT / "web" / "src" / "stores" / "__tests__" / "fake.spec.ts"
    assert gate.is_allowed(test_file) is True

    regular = REPO_ROOT / "web" / "src" / "views" / "stage2" / "Page21.vue"
    assert gate.is_allowed(regular) is False


# ---------------------------------------------------------------------------
# 4. `__tests__/` files are always allow-listed (test fixtures can do
#    anything — the production code is the surface of interest)
# ---------------------------------------------------------------------------
def test_tests_folder_is_always_allow_listed(tmp_path: Path, gate) -> None:
    """A file under a `__tests__/` directory is allow-listed regardless
    of its content — vitest fixtures freely manipulate drafts + records."""
    test_dir = tmp_path / "src" / "stores" / "__tests__"
    test_dir.mkdir(parents=True)
    f = test_dir / "fake.spec.ts"
    f.write_text(
        "// Test fixture freely manipulates the wire shape:\n"
        "mission.draft = mockResponse.draft\n",
        encoding="utf-8",
    )
    # The file would normally hit the gate, but the path makes it
    # allow-listed. `is_allowed` must return True so it's skipped.
    assert gate.is_allowed(f) is True


# ---------------------------------------------------------------------------
# 5. Edge — malformed input + non-target files
# ---------------------------------------------------------------------------
def test_skips_non_ts_non_vue_files(tmp_path: Path, gate) -> None:
    """`iter_target_files` only yields .ts and .vue; .py, .md, .json
    are skipped silently."""
    (tmp_path / "noise.py").write_text("mission.draft = response.draft", encoding="utf-8")
    (tmp_path / "noise.md").write_text("# mission.draft = response.draft", encoding="utf-8")
    (tmp_path / "noise.json").write_text('{"mission.draft": "response.draft"}', encoding="utf-8")
    yielded = list(gate.iter_target_files(tmp_path))
    assert yielded == []


def test_skips_d_ts_files(tmp_path: Path, gate) -> None:
    """`.d.ts` type-only declarations are skipped (no runtime code)."""
    (tmp_path / "shape.d.ts").write_text("declare const x: any", encoding="utf-8")
    yielded = list(gate.iter_target_files(tmp_path))
    assert yielded == []


def test_handles_empty_files(tmp_path: Path, gate) -> None:
    """An empty .ts file produces no hits, no crash."""
    f = tmp_path / "empty.ts"
    f.write_text("", encoding="utf-8")
    hits = gate.scan_file(f)
    assert hits == []


# ---------------------------------------------------------------------------
# 6. Live-repo smoke — the gate's blocking run on the real codebase
#    succeeds (the post-J-R7.RULE23.MISSION-REHYDRATION state has 0
#    violations + 7 allow-listed canonical files)
# ---------------------------------------------------------------------------
def test_live_repo_run_is_clean() -> None:
    """The gate's actual CLI run on the production codebase succeeds
    with exit 0 + 'no raw .draft rehydration' message. This guards
    against accidental regressions landed via a different code path."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode == 0, (
        f"F-MIS-4 gate regressed:\n--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "no raw `record.draft` rehydration" in result.stdout


def test_report_mode_always_exits_zero_even_with_violations(
    tmp_path: Path, gate,
) -> None:
    """`--report` mode prints findings but always exits 0 (advisory).
    The CI workflow uses this until the broader sweep + vehicle
    adapter land (Rule #60 advisory-deadline discipline)."""
    bad = tmp_path / "web" / "src" / "Bad.vue"
    bad.parent.mkdir(parents=True)
    bad.write_text(
        "<script setup>\n"
        "mission.draft = response.draft\n"
        "</script>\n",
        encoding="utf-8",
    )
    # Run with --root pointing at the temp tree so we don't pollute
    # the real-codebase smoke test.
    rc = gate.main(["--report", "--root", str(tmp_path / "web" / "src")])
    assert rc == 0, "--report mode must always exit 0"


def test_check_mode_exits_one_on_violations(tmp_path: Path, gate) -> None:
    """`--check` mode (the default) returns exit 1 when a non-allow-
    listed file carries a forbidden pattern."""
    bad = tmp_path / "web" / "src" / "Bad.vue"
    bad.parent.mkdir(parents=True)
    bad.write_text(
        "<script setup>\n"
        "mission.draft = response.draft\n"
        "</script>\n",
        encoding="utf-8",
    )
    rc = gate.main(["--check", "--root", str(tmp_path / "web" / "src")])
    assert rc == 1, "--check mode must exit 1 on a fresh violation"
