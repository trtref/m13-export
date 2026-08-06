"""J-R7.7.5.24 — Tests for `tools/check_runtime_reachability.py`.

The CI gate is itself code; per Rule #5 it needs regression tests
that prove:
  (a) the live registry passes (so any future drift fails the gate),
  (b) injected drift fails the gate with the right issue kind,
  (c) the parser handles the edge cases the registry actually uses
      (multi-consumer chunks, dotted notation, parenthetical
      descriptions, pure-digit line tokens).

@req SR-DSN-RULE16-GATE-001 Rule #16 CI gate
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "check_runtime_reachability.py"


def _load_tool():
    """Import the script as a module without invoking its CLI."""
    spec = importlib.util.spec_from_file_location(
        "check_runtime_reachability", TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_runtime_reachability"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


# ---------------------------------------------------------------------------
# 1. Live registry passes (the canonical state)
# ---------------------------------------------------------------------------
def test_live_registry_passes(tool) -> None:
    """The HEAD state of `UI_RUNTIME_REACH.yaml` must have zero drift.

    Any new entry that lands without a real runtime consumer + e2e
    test (or a properly-scoped MOCK_DEBT pointer) will fail this.
    """
    raw = yaml.safe_load(tool.UI_REACH_YAML.read_text(encoding="utf-8"))
    issues = tool.audit_entries(raw["entries"])
    assert issues == [], (
        "Registry drift detected:\n  - "
        + "\n  - ".join(f"[{i.entry_id}] {i.kind}: {i.detail}" for i in issues)
    )


# ---------------------------------------------------------------------------
# 2. Injected drift fails — each issue kind has its own canary
# ---------------------------------------------------------------------------
def _stub_entry(**overrides) -> dict:
    """Minimal-valid entry; override any field for negative tests."""
    base = {
        "id": "stub",
        "ui_location": "web/src/views/stage1/Page13Stages.vue",
        "wire_field": "stub_field",
        "runtime_consumer": "py_glue/m13_py/server/presets.py:RocketPreset",
        "e2e_test": None,
        "status": "wired",
        "mock_debt_id": None,
        "notes": "stub",
    }
    base.update(overrides)
    return base


def test_invalid_status_flagged(tool) -> None:
    entries = [_stub_entry(status="totally-made-up")]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "status_invalid" in kinds


def test_removed_status_accepted_and_skips_ui_location(tool) -> None:
    """An amputated field (Rule #15 deletion) is a valid `removed` entry:
    the status is accepted, the `REMOVED` ui_location sentinel is NOT
    resolved to a file, and a real mock_debt_id still cross-checks. Was
    the J-R7.56-followup gap: `vehicle-stage-motor-ref-id` (status
    `removed`) tripped both `status_invalid` and `ui_location_missing`."""
    entries = [_stub_entry(
        status="removed",
        ui_location="REMOVED",
        wire_field="REMOVED",
        runtime_consumer=None,
        e2e_test=None,
        mock_debt_id="multi-stage-ui-orphan",  # known-stable real id
    )]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "status_invalid" not in kinds
    assert "ui_location_missing" not in kinds
    assert issues == []


def test_ui_location_missing_flagged(tool) -> None:
    entries = [_stub_entry(ui_location="nope/does/not/exist.vue")]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "ui_location_missing" in kinds


def test_runtime_consumer_missing_for_wired_flagged(tool) -> None:
    entries = [_stub_entry(runtime_consumer=None)]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "runtime_consumer_missing" in kinds


def test_runtime_consumer_path_missing_flagged(tool) -> None:
    entries = [
        _stub_entry(runtime_consumer="path/that/does/not/exist.py:foo")
    ]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "runtime_consumer_path_missing" in kinds


def test_runtime_consumer_symbol_missing_flagged(tool) -> None:
    entries = [
        _stub_entry(
            runtime_consumer=(
                "py_glue/m13_py/server/presets.py:totally_fictional_function"
            )
        )
    ]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "runtime_consumer_symbol_missing" in kinds


def test_ui_orphan_needs_mock_debt_id(tool) -> None:
    entries = [
        _stub_entry(
            status="ui_orphan", runtime_consumer=None, mock_debt_id=None
        )
    ]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "mock_debt_id_missing" in kinds


def test_wired_partial_needs_mock_debt_id(tool) -> None:
    entries = [_stub_entry(status="wired_partial", mock_debt_id=None)]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "mock_debt_id_missing_partial" in kinds


def test_mock_debt_id_must_exist_in_registry(tool) -> None:
    entries = [
        _stub_entry(
            status="ui_orphan",
            runtime_consumer=None,
            mock_debt_id="this-id-does-not-exist",
        )
    ]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "mock_debt_id_not_found" in kinds


def test_e2e_test_symbol_missing_flagged(tool) -> None:
    """Existing file but fictional test name — gate must catch."""
    entries = [
        _stub_entry(
            e2e_test=(
                "py_glue/tests/test_vehicles.py::test_does_not_exist_anywhere"
            )
        )
    ]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "e2e_test_symbol_missing" in kinds


# ---------------------------------------------------------------------------
# 2b. Strict mode — "tracked-or-bust" incomplete-reach (J-CPG Phase 5)
# ---------------------------------------------------------------------------
def test_live_registry_strict_passes(tool) -> None:
    """The HEAD registry must have zero UNTRACKED incomplete-reach entries:
    every wired_partial / ui_orphan / backend_orphan / planned entry carries
    a valid MOCK_DEBT tracker (Rule #16 option-c). This is the J-CPG Phase 5
    strict-green acceptance — any future incomplete-reach entry that lands
    without a tracker fails here."""
    raw = yaml.safe_load(tool.UI_REACH_YAML.read_text(encoding="utf-8"))
    known = tool._load_mock_debt_ids()
    warnings = tool.untracked_incomplete_reach(raw["entries"], known)
    assert warnings == [], (
        "Untracked incomplete-reach entries:\n  - "
        + "\n  - ".join(f"[{w.entry_id}] {w.detail}" for w in warnings)
    )


def test_untracked_backend_orphan_flagged_in_strict(tool) -> None:
    """A backend_orphan with no tracker is NOT caught by the default gate
    (which only requires mock_debt for ui_orphan / wired_partial) but MUST
    fail --strict — it is an incomplete reach nobody is tracking."""
    entries = [_stub_entry(status="backend_orphan", mock_debt_id=None)]
    assert tool.audit_entries(entries) == []  # default gate is clean
    warnings = tool.untracked_incomplete_reach(entries, set())
    assert [w.kind for w in warnings] == ["untracked_incomplete_reach"]


def test_tracked_backend_orphan_passes_strict(tool) -> None:
    """A backend_orphan WITH a valid MOCK_DEBT tracker is an honest, stable
    deferral and passes --strict (the resolution Stage-4 regression entries
    use)."""
    entries = [_stub_entry(status="backend_orphan", mock_debt_id="real-id")]
    warnings = tool.untracked_incomplete_reach(entries, {"real-id"})
    assert warnings == []


def test_untracked_planned_flagged_in_strict(tool) -> None:
    """A `planned` entry with mock_debt_id=None fails --strict."""
    entries = [_stub_entry(status="planned", mock_debt_id=None)]
    warnings = tool.untracked_incomplete_reach(entries, set())
    assert [w.kind for w in warnings] == ["untracked_incomplete_reach"]


def test_dangling_tracker_fails_strict(tool) -> None:
    """A tracker that does not resolve in MOCK_DEBT.yaml is not honest
    tracking — --strict flags it (and the default gate flags it as
    mock_debt_id_not_found too)."""
    entries = [_stub_entry(status="backend_orphan", mock_debt_id="ghost-id")]
    warnings = tool.untracked_incomplete_reach(entries, {"some-other-id"})
    assert [w.kind for w in warnings] == ["untracked_incomplete_reach"]


# ---------------------------------------------------------------------------
# 3. Parser edge cases
# ---------------------------------------------------------------------------
def test_parser_skips_pure_line_numbers(tool) -> None:
    """`presets.py:1085` should NOT be flagged as a missing symbol —
    `1085` is a line anchor, not a Python identifier."""
    cleaned = tool._clean_symbol_token("1085")
    assert cleaned == ""


def test_parser_strips_parenthetical_descriptions(tool) -> None:
    cleaned = tool._clean_symbol_token("_make_aero (WASM Barrowman)")
    assert cleaned == "_make_aero"


def test_parser_strips_path_test_count_annotation(tool) -> None:
    """`path.py (13 tests):` annotates the path with a test count on the
    SAME line; the gate strips the trailing parenthetical so the path
    resolves (mirrors the symbol-side paren stripping). Was the
    J-R7.56-followup gap: `vehicle-stage-{fin-count,fin-config,role}`
    e2e_test blocks used this style and tripped `e2e_test_path_missing`."""
    resolved = tool._resolve_symbol_in_file(
        "py_glue/tests/test_vehicles.py (13 tests):"
    )
    names = [p.name for p, _ in resolved]
    assert "test_vehicles.py" in names


def test_parser_strips_unicode_arrows(tool) -> None:
    cleaned = tool._clean_symbol_token("_apply_stage_overrides → StagePreset")
    # The first piece after splitting on the arrow is what we want.
    assert cleaned == "_apply_stage_overrides"


def test_parser_handles_multi_consumer_split(tool) -> None:
    """`a.py:foo + b.py:bar` should split into two chunks."""
    chunks = tool._split_multi_consumers("a.py:foo + b.py:bar")
    assert chunks == ["a.py:foo", "b.py:bar"]


# ---------------------------------------------------------------------------
# 3b. Multi-line YAML literal block parser (J-R7.32.x — Rule #15 fix)
# ---------------------------------------------------------------------------
# Before this session, ``_split_multi_consumers`` only handled the legacy
# single-line ``a + b + c`` form. Page-1.2-era entries (and onwards) use
# YAML literal blocks (``|``) with one path per line and ``→`` arrows
# narrating the downstream dataflow. The parser concatenated the whole
# block and shoved it into ``Path.is_file()``, raising
# ``OSError: File name too long``. These tests pin the new contract.
def test_parser_splits_yaml_literal_block_on_newlines(tool) -> None:
    """YAML ``|`` literal blocks decompose one reference per line."""
    block = (
        "presets.py:build_simulator\n"
        "  presets.py:_apply_stage_overrides\n"
        "  vehicles.py:FrameSpec"
    )
    chunks = tool._split_multi_consumers(block)
    assert chunks == [
        "presets.py:build_simulator",
        "presets.py:_apply_stage_overrides",
        "vehicles.py:FrameSpec",
    ]


def test_parser_skips_arrow_continuation_lines(tool) -> None:
    """``→`` / ``➔`` / ``➞`` / ``↳`` prefixes mark narration — not paths."""
    block = (
        "presets.py:build_simulator_with_aero_report\n"
        "  → _go_len = geometry_override.length_m\n"
        "  → preset.L_ref (replaces catalog)\n"
        "  ➔ C++ AerodynamicsModel.L_ref + S_ref\n"
        "  ➞ StructuralModel tube_outer_radius derivation\n"
        "  ↳ downstream consumer"
    )
    chunks = tool._split_multi_consumers(block)
    assert chunks == ["presets.py:build_simulator_with_aero_report"]


def test_parser_skips_parenthetical_narration_lines(tool) -> None:
    """Lines that start with ``(`` are narration footnotes, not paths."""
    block = (
        "presets.py:build_simulator\n"
        "  (this is a comment line that explains what build_simulator does)\n"
        "  vehicles.py:FrameSpec"
    )
    chunks = tool._split_multi_consumers(block)
    assert chunks == ["presets.py:build_simulator", "vehicles.py:FrameSpec"]


def test_parser_combines_newline_and_plus_split(tool) -> None:
    """Mixed style — newline-separated chunks may also carry ``+`` joiners
    on a single line (the e2e_test field in vehicle-stage-length-m uses
    exactly this pattern)."""
    block = (
        "web/src/stores/__tests__/stages_override_length_wireup.spec.ts\n"
        "  + py_glue/tests/test_run_endpoint_perstage_length.py\n"
        "  + core_cpp/tests/test_per_stage_length_l_ref.cpp"
    )
    chunks = tool._split_multi_consumers(block)
    assert chunks == [
        "web/src/stores/__tests__/stages_override_length_wireup.spec.ts",
        "py_glue/tests/test_run_endpoint_perstage_length.py",
        "core_cpp/tests/test_per_stage_length_l_ref.cpp",
    ]


def test_resolver_defensive_guard_against_multiline_path(tool) -> None:
    """Rule #13 defensive guard — even if a multi-line string ever
    reaches ``_resolve_symbol_in_file``, the gate must NOT raise
    ``OSError``. The chunk is skipped cleanly so the caller's
    ``runtime_consumer_path_missing`` branch reports it instead.

    Founding scenario: pre-fix, the Page 1.2 multi-line literal block
    leaked into ``Path.is_file()`` and crashed the script with
    ``OSError: File name too long``. The line-split fix prevents the
    leak; this guard is the second line of defense for any future
    authoring style we haven't anticipated.
    """
    pathological = (
        "py_glue/m13_py/server/presets.py:_apply_stage_overrides\n"
        "  with embedded newlines and " + ("x" * 2000) + " padding"
    )
    # Direct call must not raise even though the chunk is malformed.
    out = tool._resolve_symbol_in_file(pathological)
    # The first chunk (line 1) resolves cleanly because presets.py exists;
    # the padded line is skipped. We just want NO crash.
    paths = [str(p) for p, _ in out]
    assert all("\n" not in p for p in paths)
    assert all(len(p) <= 4096 for p in paths)


def test_parser_dotted_field_matches_either_part(tool) -> None:
    """`StagePreset.canard_geom` should match either the class
    declaration OR the field declaration, since Python source
    typically declares `canard_geom:` on the dataclass body."""
    # Both halves exist in presets.py — dotted form should match.
    presets = REPO_ROOT / "py_glue" / "m13_py" / "server" / "presets.py"
    assert tool._file_contains_symbol(presets, "StagePreset.canard_geom")
    # Either half on its own resolves too.
    assert tool._file_contains_symbol(presets, "StagePreset")
    assert tool._file_contains_symbol(presets, "canard_geom")


# ---------------------------------------------------------------------------
# 4. Cross-doc reference integrity
# ---------------------------------------------------------------------------
def test_mock_debt_registry_loads(tool) -> None:
    """The gate's cross-reference into MOCK_DEBT.yaml must not raise."""
    ids = tool._load_mock_debt_ids()
    assert isinstance(ids, set)
    # The known-stable entry created in J-R7.7.5.14 must be present.
    assert "multi-stage-ui-orphan" in ids


def test_known_mock_debt_pointer_accepted(tool) -> None:
    """When a wired_partial entry points at a real MOCK_DEBT id, the
    cross-reference check passes."""
    entries = [
        _stub_entry(
            status="wired_partial",
            mock_debt_id="canard-aero-cpp-coefficient-grid",
        )
    ]
    issues = tool.audit_entries(entries)
    kinds = {i.kind for i in issues}
    assert "mock_debt_id_not_found" not in kinds
    assert "mock_debt_id_missing_partial" not in kinds
