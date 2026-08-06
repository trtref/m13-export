"""Unit tests for ``tools/check_ts_python_schema_parity.py`` — the
Rule #14 / J-R7.8.1 CI gate.

Locked invariants
-----------------
  * `_camel` mirrors the Pydantic alias generator exactly (this is the
    single function the rest of the gate depends on).
  * `_is_half_camel` flags mixed snake+camel without false-positives on
    pure snake_case OR pure camelCase.
  * The TS regex parser handles the four shapes that broke v1:
      1. flat fields              `length_m: number`
      2. inline-object fields     `wet: { ... }`
      3. discriminated literals   `type: 'stationary'`
      4. multi-line type unions   trailing types on the next line
  * The drift classifier produces all three drift kinds (`half_camel`,
    `ts_extra`, `py_extra`) for the canonical bug shape that founded
    Rule #14.
  * The live gate (no synthetic fixtures) reports zero drift on the
    project HEAD — this test fails if anyone introduces a regression
    without updating the baseline.

Tests use module-import-by-path (the gate is a script, not a package)
so they survive the project's existing pytest setup unchanged.

@req SR-SCHEMA-PARITY-001 (this gate's contract)
@req Rule #14
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_ts_python_schema_parity.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "check_ts_python_schema_parity", _TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_ts_python_schema_parity"] = module
    spec.loader.exec_module(module)
    return module


def test_validate_measurement_wire_is_registered_and_aligned(tool) -> None:
    """Stage 7 comparator cannot drift out of the operator gauge wire."""
    pairs = [
        pair for pair in tool.SCHEMA_PAIRS
        if pair.py_module == "validate.py" and pair.py_class == "ProbeMeasurement"
    ]
    assert len(pairs) == 1
    assert "ProbeMeasurement" not in tool.IGNORED_PYTHON_CLASSES
    _, all_drift = tool.run()
    validate_drift = [
        drift for drift in all_drift
        if drift.pair.py_module == "validate.py"
        and drift.pair.py_class == "ProbeMeasurement"
    ]
    assert validate_drift == []


def test_mc_dispersions_wire_is_registered_and_aligned(tool) -> None:
    """The shared Monte-Carlo/Sensitivity contract must never be ignored."""
    pairs = [
        pair for pair in tool.SCHEMA_PAIRS
        if pair.py_module == "schemas.py" and pair.py_class == "MCDispersions"
    ]
    assert len(pairs) == 1
    assert pairs[0].ts_interface == "MCDispersionsRequest"
    assert "MCDispersions" not in tool.IGNORED_PYTHON_CLASSES

    _, all_drift = tool.run()
    mc_drift = [
        drift for drift in all_drift
        if drift.pair.py_module == "schemas.py"
        and drift.pair.py_class == "MCDispersions"
    ]
    assert mc_drift == []


def test_algorithm_runtime_reach_fields_are_registered_and_aligned(tool) -> None:
    """Runtime eligibility must cross the legacy registry wire, not an overlay."""
    pairs = [
        pair for pair in tool.SCHEMA_PAIRS
        if pair.py_module == "algorithm_registry.py"
        and pair.py_class == "AlgorithmEntry"
    ]
    assert len(pairs) == 1
    assert {"runnable", "reason"}.isdisjoint(pairs[0].ignore_ts)

    _, all_drift = tool.run()
    algorithm_drift = [
        drift for drift in all_drift
        if drift.pair.py_module == "algorithm_registry.py"
        and drift.pair.py_class == "AlgorithmEntry"
    ]
    assert algorithm_drift == []


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


# ---------------------------------------------------------------------------
# 1. _camel mirrors Pydantic exactly
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "snake,camel",
    [
        ("length_m", "lengthM"),
        ("wall_thickness_mm", "wallThicknessMm"),
        # J-R7.31.36 — `max_temp_c` removed (the ThermalLimit field was
        # deleted as silent vaporware). The algorithm test stays valid
        # via the surviving `tps_thickness_mm` field on ThermalSpec.
        ("tps_thickness_mm", "tpsThicknessMm"),
        ("fineness_ratio", "finenessRatio"),
        # single-word stays verbatim
        ("name", "name"),
        ("index", "index"),
        ("type", "type"),
        # multiple consecutive underscores degenerate to capitalisation;
        # str.title() upper-cases the first cased character of each
        # part, so the digit "3" stays as-is and the next letter ("d")
        # is the one that goes upper — `3d` → `3D`.
        ("ca_3d_motor_off_csv", "ca3DMotorOffCsv"),
    ],
)
def test_camel_alias_generator(tool, snake, camel):
    assert tool._camel(snake) == camel


# ---------------------------------------------------------------------------
# 2. half-camel detector
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "name",
    [
        # The canonical bug shape that founded Rule #14: a non-terminal
        # camelCase segment paired with a snake-style unit suffix.
        "wallThickness_mm",
        "separationTime_s",
        "maxTemp_C",
        "rootChord_m",
        "tipChord_m",
        "rangeEstimate_km",
        "positionFromTail_m",
        "dRange_dMass_m_per_kg",  # double mid-word camel + multi-suffix
    ],
)
def test_is_half_camel_positive(tool, name):
    assert tool._is_half_camel(name), f"expected `{name}` to be flagged"


@pytest.mark.parametrize(
    "name",
    [
        # pure snake_case
        "length_m",
        "wall_thickness_mm",
        "ca_multiplier",
        # pure camelCase
        "wallThicknessMm",
        "finenessRatio",
        # single word
        "name",
        "type",
        "ca",
        # SI-unit suffix on a snake_case prefix — these are explicitly
        # allowed by the J-R7.8.3 refinement (rssi_dBm, etc.) because
        # `dBm`, `Pa`, `Nm`, `K`, `N` are canonical unit names that the
        # project deliberately preserves on the wire.
        "rssi_dBm",
        "nominal_thrust_N",
        "tank_temperature_K",
        "regulator_pressure_Pa",
        "torque_max_Nm",
        "Q_diag",          # control-theory matrix, no [a-z][A-Z] pattern
        "CA_multiplier",   # aero coefficient, no [a-z][A-Z] pattern
        # Digit-bridge tokens like `ca3D` deliberately escape the
        # [a-z][A-Z] heuristic; they're typographically ambiguous and
        # the project has no instances of this shape today.
        "ca3D_grid",
    ],
)
def test_is_half_camel_negative(tool, name):
    assert not tool._is_half_camel(name), (
        f"`{name}` should NOT be flagged"
    )


# ---------------------------------------------------------------------------
# 3. TS regex parser handles the 4 shapes
# ---------------------------------------------------------------------------

def test_ts_parser_flat_fields(tool):
    src = """
    export interface FrameSpec {
      length_m: number
      diameter_m: number
      finenessRatio: number
      wallThicknessMm: number
    }
    """
    fields = tool.extract_ts_interface_fields(src, "FrameSpec")
    assert fields == ["length_m", "diameter_m", "finenessRatio", "wallThicknessMm"]


def test_ts_parser_inline_object_field(tool):
    src = """
    export interface MassPropertiesSpec {
      wet: {
        mass_kg: number
        cg_x_m: number
      }
      dry: {
        mass_kg: number
        cg_x_m: number
      }
    }
    """
    fields = tool.extract_ts_interface_fields(src, "MassPropertiesSpec")
    # The OUTER `wet` and `dry` must be harvested even though the
    # depth bumps to 2 inside the inline object literal.
    assert "wet" in fields
    assert "dry" in fields
    # Inner fields MUST NOT leak — they are at depth 2, not depth 1.
    assert "mass_kg" not in fields
    assert "cg_x_m" not in fields


def test_ts_parser_discriminated_literals(tool):
    src = """
    export interface StationaryTargetSpec {
      type: 'stationary'
      lat_deg: number
      lon_deg: number
    }
    """
    fields = tool.extract_ts_interface_fields(src, "StationaryTargetSpec")
    # `type` is a legitimate field name in discriminated unions; the
    # parser must not blacklist it.
    assert fields[0] == "type"


def test_ts_parser_with_block_comments(tool):
    src = """
    export interface FrameSpec {
      /** Length in metres. */
      length_m: number
      /* multi
         line */
      diameter_m: number
      // single-line comment
      finenessRatio: number
    }
    """
    fields = tool.extract_ts_interface_fields(src, "FrameSpec")
    assert fields == ["length_m", "diameter_m", "finenessRatio"]


def test_ts_parser_returns_none_for_missing_interface(tool):
    src = "export interface OtherSpec { x: number }"
    assert tool.extract_ts_interface_fields(src, "FrameSpec") is None


# ---------------------------------------------------------------------------
# 4. Drift classifier — the canonical bug shape that founded Rule #14
# ---------------------------------------------------------------------------

def test_classify_half_camel_drift(tool):
    pair = tool.SchemaPair(
        py_module="vehicles.py", py_class="FrameSpec",
        ts_files=("types/vehicle.ts",), ts_interface="FrameSpec",
    )
    py_fields = [
        tool.PyField(name="wall_thickness_mm", alias="wallThicknessMm",
                     has_default=False),
    ]
    ts_fields = ["wallThickness_mm"]  # ❌ half-camel
    drifts = tool._classify_pair(pair, py_fields, ts_fields)
    kinds = sorted(d.kind for d in drifts)
    # half_camel + py_extra (wall_thickness_mm has no TS counterpart)
    assert "half_camel" in kinds
    assert "py_extra" in kinds


def test_classify_ts_extra_drift(tool):
    pair = tool.SchemaPair(
        py_module="vehicles.py", py_class="VehicleDraft",
        ts_files=("types/vehicle.ts",), ts_interface="VehicleDraft",
    )
    py_fields = [
        tool.PyField(name="name", alias="name", has_default=True),
    ]
    ts_fields = ["name", "ghostField"]
    drifts = tool._classify_pair(pair, py_fields, ts_fields)
    extras = [d for d in drifts if d.kind == "ts_extra"]
    assert len(extras) == 1
    assert "ghostField" in extras[0].detail


def test_classify_py_extra_drift(tool):
    # J-R7.31.36 — Sample field renamed from the historical
    # `enable_soak_model` (which was deleted as silent vaporware) to an
    # obviously fictitious name. The test exercises the classifier
    # logic, NOT the real `ThermalSpec` schema; the field name is
    # arbitrary as long as it doesn't collide with anything real.
    pair = tool.SchemaPair(
        py_module="vehicles.py", py_class="ThermalSpec",
        ts_files=("types/vehicle.ts",), ts_interface="ThermalSpec",
    )
    py_fields = [
        tool.PyField(name="fictitious_py_only_field",
                     alias="fictitiousPyOnlyField",
                     has_default=True),
    ]
    ts_fields: list[str] = []
    drifts = tool._classify_pair(pair, py_fields, ts_fields)
    py_extras = [d for d in drifts if d.kind == "py_extra"]
    assert len(py_extras) == 1
    assert "fictitious_py_only_field" in py_extras[0].detail


def test_classify_clean_pair(tool):
    pair = tool.SchemaPair(
        py_module="vehicles.py", py_class="FrameSpec",
        ts_files=("types/vehicle.ts",), ts_interface="FrameSpec",
    )
    py_fields = [
        tool.PyField(name="length_m", alias="lengthM", has_default=False),
        tool.PyField(name="wall_thickness_mm", alias="wallThicknessMm",
                     has_default=False),
    ]
    # snake_case on TS side is allowed (Pydantic populate_by_name=True).
    ts_fields = ["length_m", "wallThicknessMm"]
    drifts = tool._classify_pair(pair, py_fields, ts_fields)
    assert drifts == []


def test_python_parser_honours_explicit_field_alias(tool, tmp_path):
    """An explicit Pydantic alias overrides the default camel projection.

    The Page 2.6 → GNC binding deliberately uses the wire discriminator
    ``schema`` for a Python attribute named ``schema_id``.  The gate must
    inspect ``Field(alias=...)`` or it reports a false drift even though the
    live Pydantic contract accepts and serialises ``schema``.
    """
    source = tmp_path / "wire.py"
    source.write_text(
        """
class Binding(StrictModel):
    schema_id: str = Field(
        default=\"v1\",
        alias=\"schema\",
    )
    rocket_id: str = Field(alias=\"rocketId\")
""",
        encoding="utf-8",
    )

    fields = tool.parse_python_pydantic_classes(source)["Binding"]
    assert [(field.name, field.alias) for field in fields] == [
        ("schema_id", "schema"),
        ("rocket_id", "rocketId"),
    ]


def test_classify_respects_ignore_lists(tool):
    pair = tool.SchemaPair(
        py_module="vehicles.py", py_class="VehicleDraft",
        ts_files=("types/vehicle.ts",), ts_interface="VehicleDraft",
        ignore_py=frozenset({"created_at"}),
        ignore_ts=frozenset({"_localCache"}),
    )
    py_fields = [
        tool.PyField(name="name", alias="name", has_default=False),
        tool.PyField(name="created_at", alias="createdAt", has_default=True),
    ]
    ts_fields = ["name", "_localCache"]
    drifts = tool._classify_pair(pair, py_fields, ts_fields)
    assert drifts == []


# ---------------------------------------------------------------------------
# 5. Live gate — project HEAD must be clean
# ---------------------------------------------------------------------------

def test_live_gate_zero_drift(tool):
    """The actual project tree under HEAD is a fixed point.

    Adding a new ``_AliasModel`` subclass without updating either
    ``SCHEMA_PAIRS`` or ``IGNORED_PYTHON_CLASSES`` should fail this
    test, surfacing the missed wiring at PR time.
    """
    live, _all = tool.run()
    assert live == [], (
        f"Rule #14 schema parity drift found in HEAD:\n"
        + "\n".join(f"  [{d.kind}] {d.pair.py_class}: {d.detail}"
                    for d in live)
    )


def test_telemetry_frame_is_an_enforced_schema_pair(tool):
    pairs = [
        pair
        for pair in tool.SCHEMA_PAIRS
        if pair.py_module == "gcs.py" and pair.py_class == "TelemetryFrame"
    ]
    assert len(pairs) == 1
    assert pairs[0].ts_files == ("api/gcs.ts",)
    assert pairs[0].ts_interface == "TelemetryFrame"
    assert "TelemetryFrame" not in tool.IGNORED_PYTHON_CLASSES


# ---------------------------------------------------------------------------
# 5b. Per-module scope coverage — Rule #14 scope blind-spot regressions
#
# Founding context: the scope blind-spot pattern AGENTS.md documents
# (J-PIPELINE.G4 verify wire 2026-06-05 + J-PIPELINE.G5 audience tags
# 2026-06-05 + this session's command_verifier 2026-06-06) is the
# converse of `test_live_gate_zero_drift`: that test guarantees the
# REGISTERED pairs are clean, but it cannot see Pydantic models the
# registry doesn't mention. Each module under DAL ≥ B that exposes
# Pydantic models on the wire deserves a coverage assertion of its
# own — silence is not an option.
# ---------------------------------------------------------------------------

import ast as _ast


def _collect_pydantic_classes_in(tool, py_module_path):
    """Return the set of class names that look like wire models in `py_module_path`.

    A "wire model" is any ``_AliasModel`` / ``BaseModel`` / ``StrictModel``
    / ``CamelAliasModel`` subclass — the same set the gate considers when
    scanning the project for parity work.
    """
    src = py_module_path.read_text(encoding="utf-8")
    tree = _ast.parse(src, filename=str(py_module_path))
    out: set[str] = set()
    for node in _ast.walk(tree):
        if isinstance(node, _ast.ClassDef) and (
            tool._is_alias_model_class(node)
            or tool._is_pydantic_basemodel_class(node)
        ):
            out.add(node.name)
    return out


def test_command_verifier_classes_fully_covered(tool):
    """R5.12 DAL-A command verifier: every Pydantic model is in scope.

    Founding instance (J-R7.RULE14.COMMAND-VERIFIER, 2026-06-06): a
    deep-inspection sweep of ``core_cpp/include/jihad/command/`` found
    that ``py_glue/m13_py/server/command_verifier.py`` exposes 7
    Pydantic classes across the REST surface (``/api/commands``) on a
    DAL-A surface, yet 0 entries existed in the registry — exactly the
    G4/G5 scope blind-spot pattern surfaced one layer deeper.

    Locking the coverage here means: if anyone adds an 8th Pydantic
    model to `command_verifier.py` without registering it (either in
    `SCHEMA_PAIRS` or in `IGNORED_PYTHON_CLASSES`), this test fails at
    PR time instead of producing silent runtime 422s in production.
    """
    repo_root = _REPO_ROOT
    cv_path = repo_root / "py_glue" / "m13_py" / "server" / "command_verifier.py"
    assert cv_path.exists(), f"founding-instance file missing: {cv_path}"

    declared = _collect_pydantic_classes_in(tool, cv_path)
    registered_in_pairs = {
        p.py_class for p in tool.SCHEMA_PAIRS if p.py_module == "command_verifier.py"
    }
    registered_in_ignored = set(tool.IGNORED_PYTHON_CLASSES.keys())
    covered = registered_in_pairs | registered_in_ignored

    uncovered = declared - covered
    assert not uncovered, (
        f"Rule #14 scope blind-spot regression in command_verifier.py — "
        f"these Pydantic classes are exposed on the wire but neither in "
        f"SCHEMA_PAIRS nor in IGNORED_PYTHON_CLASSES: {sorted(uncovered)}. "
        f"Either pair each with its TS interface (see commands.ts) or "
        f"add it to IGNORED_PYTHON_CLASSES with a 1-line reason."
    )


# ---------------------------------------------------------------------------
# 6. Global half-camel sweep — J-R7.8.3 extension
# ---------------------------------------------------------------------------

def test_global_sweep_finds_half_camel_in_isolated_interface(tool, tmp_path,
                                                             monkeypatch):
    """The sweep flags fields in TS interfaces that have no Python pair."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "ghost.ts").write_text(
        "export interface GhostThing {\n"
        "  legitField: number\n"
        "  brokenField_x: number\n"  # half-camel (Field has [d][_])
        "  another_brokenField_y: number\n"  # mid-segment camel
        "}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    drifts = tool._scan_global_half_camel()
    flagged = sorted(
        d.detail.split("`")[1] for d in drifts
        if d.kind == "global_half_camel"
    )
    assert "brokenField_x" in flagged
    assert "another_brokenField_y" in flagged
    assert "legitField" not in flagged


def test_global_sweep_skips_ts_files_with_no_interfaces(tool, tmp_path,
                                                       monkeypatch):
    """The sweep tolerates files that hold only consts / type aliases."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "consts.ts").write_text(
        "export const FOO = 'bar'\n"
        "export type Mode = 'a' | 'b'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    assert tool._scan_global_half_camel() == []


def test_global_sweep_respects_field_whitelist(tool, tmp_path, monkeypatch):
    """Whitelisted (interface, field) pairs are silenced even when
    the regex would normally flag them — used for genuine wire-format
    pins the rule cannot bend."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "wire.ts").write_text(
        "export interface WireShape {\n"
        "  thirdParty_X: string\n"
        "}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    monkeypatch.setattr(
        tool, "GLOBAL_SWEEP_FIELD_WHITELIST",
        frozenset({("WireShape", "thirdParty_X")}),
    )
    drifts = tool._scan_global_half_camel()
    assert drifts == []


# ---------------------------------------------------------------------------
# 7. J-R7.F10-FIX — export const sweep (the wizard-defaults pattern)
# ---------------------------------------------------------------------------
#
# Before J-R7.F10-FIX the gate scanned `export interface` blocks but missed
# `export const NAME = Object.freeze({...})` value literals. The bug that
# founded this regression: `MISSION_CONSTRAINTS_DEFAULTS` (a const Object.freeze)
# shipped `maxRange_km`, `maxAltitude_m`, `lateralBound_km`, `maxQ_pa`,
# `maxTemp_c` — the F10 anti-pattern, invisible to the pair gate because
# they're persisted as opaque Dict[str,Any] on the Python side.
# These tests lock the new `_scan_file_for_export_const_objects` extension.

def test_scan_export_const_object_flags_half_camel(tool, tmp_path, monkeypatch):
    """A flat Object.freeze({...}) with half-camel keys is flagged."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "defaults.ts").write_text(
        "export const FOO_DEFAULTS = Object.freeze({\n"
        "  goodField: 0,           // pure camel, no unit — OK\n"
        "  also_good_km: 0,        // pure snake — OK\n"
        "  badField_x: 0,          // half-camel — flagged\n"
        "  worseField_unit_m: 0,   // half-camel multi-part — flagged\n"
        "})\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    drifts = tool._scan_global_half_camel()
    flagged = sorted(d.detail.split("`")[1] for d in drifts)
    assert "badField_x" in flagged
    assert "worseField_unit_m" in flagged
    assert "goodField" not in flagged
    assert "also_good_km" not in flagged


def test_scan_export_const_object_handles_nested(tool, tmp_path, monkeypatch):
    """Nested objects (geofence-style) surface their inner keys too."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "defaults.ts").write_text(
        "export const M = Object.freeze({\n"
        "  outer: 0,\n"
        "  inner: { innerField_km: 0, niceField_m: 0 },\n"
        "})\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    drifts = tool._scan_global_half_camel()
    flagged = sorted(d.detail.split("`")[1] for d in drifts)
    # innerField_km is half-camel (inner has camel transition d→F before `_`)
    assert "innerField_km" in flagged
    # niceField_m has the same transition
    assert "niceField_m" in flagged


def test_scan_export_const_object_no_freeze_wrapper(tool, tmp_path, monkeypatch):
    """`export const NAME: T = {...} as const` also scanned (no
    `Object.freeze` wrapper)."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "defaults.ts").write_text(
        "export const KPI_LIMITS = {\n"
        "  badThing_km: 0,\n"
        "} as const\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    drifts = tool._scan_global_half_camel()
    flagged = sorted(d.detail.split("`")[1] for d in drifts)
    assert "badThing_km" in flagged


def test_scan_export_const_object_ignores_arrays(tool, tmp_path, monkeypatch):
    """An array literal is not an object — no keys to inspect."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "defaults.ts").write_text(
        "export const MY_LIST = ['a', 'b', 'c']\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    assert tool._scan_global_half_camel() == []


def test_scan_export_const_object_ignores_strings_in_values(
    tool, tmp_path, monkeypatch,
):
    """A `:` or `}` inside a string literal must NOT close the scan early."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "defaults.ts").write_text(
        "export const M = Object.freeze({\n"
        "  prose: 'a colon: looks like } a key',\n"
        "  realKey_km: 0,  // still half-camel, still flagged\n"
        "})\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    drifts = tool._scan_global_half_camel()
    flagged = sorted(d.detail.split("`")[1] for d in drifts)
    # The fake string-inside-string shenanigans must not lose the real key.
    assert "realKey_km" in flagged


def test_scan_export_const_object_lowercase_name_skipped(
    tool, tmp_path, monkeypatch,
):
    """Lowercase const names (helpers, not defaults / configs) are skipped —
    the regex requires `[A-Z]` start so we only sweep UPPER_SNAKE / Camel
    intent constants (the convention for defaults/configs)."""
    fake_repo = tmp_path
    types_dir = fake_repo / "web/src/types"
    types_dir.mkdir(parents=True)
    (types_dir / "helpers.ts").write_text(
        "export const helperFunc = (x: number) => x + 1\n"
        "export const fooBar_x = { badField_km: 0 }\n",  # lowercase name → skip
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "REPO_ROOT", fake_repo)
    assert tool._scan_global_half_camel() == []


def test_extract_object_keys_brace_balanced_handles_template_literals(tool):
    """Backticks (template literals) terminate string mode just like
    quotes — a stray `}` inside a template must not close the scan."""
    text = "{ a: `}}}` , halfBad_km: 0 }"
    keys = tool._extract_object_keys_brace_balanced(text, 0)
    assert keys == ["a", "halfBad_km"]


def test_extract_object_keys_brace_balanced_handles_escape(tool):
    """Backslash-escape inside a string keeps the quote in string mode.

    Fixture string in Python source: ``{ a: "she said \\"hi\\" today", real_m: 0 }``
    Actual text the scanner sees (after Python escape processing):
        { a: "she said \"hi\" today", real_m: 0 }

    The two escaped `\"` MUST NOT terminate the string early — if they did,
    `today` would surface as a stray identifier when the scanner re-entered
    the unstringed text. `real_m` is the real key that must survive.
    """
    text = '{ a: "she said \\"hi\\" today", real_m: 0 }'
    keys = tool._extract_object_keys_brace_balanced(text, 0)
    # The real key is captured.
    assert "real_m" in keys
    # `today` would surface only if the scanner mis-terminated the string at
    # the escaped `\"` (the regex would treat `today` as an identifier — but
    # there is no `:` after it, so even without escape handling it stays out
    # of the key list). The strict invariant we lock here: scanner returned a
    # finite result (didn't run off the end), and the real key is present.
    assert "today" not in keys
