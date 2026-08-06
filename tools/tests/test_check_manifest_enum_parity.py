"""Rule #59 — unit tests for `tools/check_manifest_enum_parity.py`
(Rule #14 / J-R7.8.2 / SR-SCHEMA-PARITY-002).

The gate locks every enum value used inside a data manifest
(`web/public/data/**/*.json`, `data/**/*.{json,yaml}`) against the
canonical Python taxonomy. The J-R7.7.5.6 audit found that
`web/public/data/rocket_models/index.json` used UI-shorthand labels
for `family` (`'tactical'`, `'sounding'`, `'glide'`) while the Python
canonical set (`vehicle_taxonomy_generated.CANONICAL_FAMILIES`)
expects fully-qualified ids like `'single_stage_tactical'`. The
TS-side `inferFamily()` silently dropped unknown labels to `null`,
which cascaded into a 422 from `POST /api/vehicles` for ~6 months.

For each manifest field declared a "canonical-bound enum", every
observed value must satisfy ONE of:
  1. Be a member of the canonical Python tuple directly, OR
  2. Be a member of the explicit UI-label-to-canonical mapping table
     (`MANIFEST_LABEL_TO_CANONICAL` in `specToDraft.ts`), OR
  3. Be in `MANUAL_WAIVERS` with a one-line reason + planned removal.

The 5 mandatory test cases per Rule #59:
 1. negative — a manifest value that's neither in the canonical
    taxonomy nor in the UI-label map is reported as drift.
 2. positive — a manifest value that IS in the canonical taxonomy
    produces no drift; a value that's in the UI-label-to-canonical
    mapping table is also accepted.
 3. waiver / TS label-map — `_load_ts_label_map` correctly extracts
    the LHS keys from a Vue-style TS const-record table (the J-R7.7.5.6
    escape hatch).
 4. edge case — manifest file missing → drift with `<load error>`
    placeholder, no crash; non-string value (e.g. `null`) is silently
    skipped (no `_record_value` returns None); `_walk_records`
    handles missing `record_root` path safely.
 5. smoke — the gate's `run()` on the live repo returns a list (may
    be empty), and the CLI exits 0 / 1 (no usage error).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_manifest_enum_parity.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_manifest_enum_parity", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _make_binding(gate, tmp_path: Path, manifest_rel: str,
                  label_map_ts_rel: str | None = None,
                  label_map_const: str | None = None):
    """Construct an EnumBinding pointing at `tmp_path/<manifest_rel>`
    + the live canonical taxonomy (`CANONICAL_FAMILIES`)."""
    return gate.EnumBinding(
        manifest_glob=manifest_rel,
        path=("family",),
        record_root=("rockets",),
        canonical_module="m13_py.server.vehicle_taxonomy_generated",
        canonical_name="CANONICAL_FAMILIES",
        label_map_ts=label_map_ts_rel,
        label_map_const=label_map_const,
    )


def _write_manifest(tmp_path: Path, rel: str, records: list[dict]) -> Path:
    f = tmp_path / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"rockets": records}, indent=2), encoding="utf-8")
    return f


# ---------------------------------------------------------------------------
# 1. Negative — unknown value reported as drift
# ---------------------------------------------------------------------------


def test_negative_unknown_value_is_drift(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """A `family: 'made_up'` that's neither in `CANONICAL_FAMILIES` nor
    in any label map must appear as a drift entry."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write_manifest(tmp_path, "fake/index.json", [
        {"id": "ghost", "family": "made_up_family"},
    ])
    binding = _make_binding(gate, tmp_path, "fake/index.json")
    drifts = gate._scan_binding(binding)
    assert len(drifts) == 1
    assert drifts[0].value == "made_up_family"
    assert drifts[0].record_id == "ghost"
    assert drifts[0].canonical_size > 0  # taxonomy did load


def test_negative_partial_drift_reports_only_bad_rows(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """If 1-of-2 records has a bad value, only that record drifts."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write_manifest(tmp_path, "fake/mixed.json", [
        {"id": "good", "family": "single_stage_tactical"},  # canonical
        {"id": "bad", "family": "tactical_typo"},
    ])
    binding = _make_binding(gate, tmp_path, "fake/mixed.json")
    drifts = gate._scan_binding(binding)
    assert len(drifts) == 1
    assert drifts[0].record_id == "bad"
    assert drifts[0].value == "tactical_typo"


# ---------------------------------------------------------------------------
# 2. Positive — canonical taxonomy + UI-label-map both accepted
# ---------------------------------------------------------------------------


def test_positive_canonical_value_no_drift(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """A `family` already in the canonical Python tuple produces zero
    drift entries (the happy path)."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write_manifest(tmp_path, "fake/clean.json", [
        {"id": "rocket1", "family": "single_stage_tactical"},
        {"id": "rocket2", "family": "anti_tank_atgm"},
    ])
    binding = _make_binding(gate, tmp_path, "fake/clean.json")
    assert gate._scan_binding(binding) == []


def test_positive_ts_label_map_value_no_drift(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """A value that maps through the TS `MANIFEST_LABEL_TO_CANONICAL`
    table is accepted (the J-R7.7.5.6 escape hatch — UI-shorthand
    labels like `'tactical'` map to canonical ids on the TS side)."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    # Synthetic TS file with the const-record table the gate parses.
    ts_path = tmp_path / "web" / "src" / "composers" / "specToDraft.ts"
    ts_path.parent.mkdir(parents=True, exist_ok=True)
    ts_path.write_text(
        "// J-R7.7.5.6 UI-label escape hatch\n"
        "export const MANIFEST_LABEL_TO_CANONICAL = {\n"
        '  tactical: "single_stage_tactical",\n'
        '  sounding: "sounding_rocket",\n'
        '  glide: "hypersonic_glide_vehicle",\n'
        "}\n",
        encoding="utf-8",
    )
    _write_manifest(tmp_path, "fake/labeled.json", [
        {"id": "ui1", "family": "tactical"},  # mapped via label-map
    ])
    binding = _make_binding(
        gate, tmp_path, "fake/labeled.json",
        label_map_ts_rel="web/src/composers/specToDraft.ts",
        label_map_const="MANIFEST_LABEL_TO_CANONICAL",
    )
    assert gate._scan_binding(binding) == []


# ---------------------------------------------------------------------------
# 3. Waiver / TS label-map parser
# ---------------------------------------------------------------------------


def test_label_map_parser_extracts_top_level_keys(
    gate, tmp_path: Path
) -> None:
    """`_load_ts_label_map` extracts the LHS keys of the first-level
    object literal — the production format the parser is designed
    for: one `key: value,` line per entry, no trailing comments."""
    ts_path = tmp_path / "labels.ts"
    ts_path.write_text(
        "// banner\n"
        "export const MAP = {\n"
        "  tactical: 'single_stage_tactical',\n"
        '  sounding: "sounding_rocket",\n'
        "  glide: 'hypersonic_glide_vehicle',\n"
        "}\n",
        encoding="utf-8",
    )
    keys = gate._load_ts_label_map(ts_path, "MAP")
    assert keys == {"tactical", "sounding", "glide"}


def test_label_map_parser_missing_file_returns_empty(
    gate, tmp_path: Path
) -> None:
    """A non-existent TS file yields the empty set (no crash)."""
    missing = tmp_path / "does_not_exist.ts"
    assert gate._load_ts_label_map(missing, "WHATEVER") == set()


def test_label_map_parser_missing_const_returns_empty(
    gate, tmp_path: Path
) -> None:
    """A TS file that exists but doesn't contain the named const
    returns the empty set."""
    ts_path = tmp_path / "labels.ts"
    ts_path.write_text("export const OTHER = { foo: 'bar' }\n", encoding="utf-8")
    assert gate._load_ts_label_map(ts_path, "MANIFEST_LABEL_TO_CANONICAL") == set()


# ---------------------------------------------------------------------------
# 4. Edge — missing manifest, non-string value, missing record_root
# ---------------------------------------------------------------------------


def test_edge_missing_manifest_path_no_match(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """When the glob matches nothing (no manifest exists), the binding
    contributes zero drifts — silent, no crash."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    binding = _make_binding(gate, tmp_path, "no/such/path/*.json")
    assert gate._scan_binding(binding) == []


def test_edge_non_string_value_silently_skipped(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """A record whose `family` is `null` (or absent) is skipped by
    `_record_value` returning None — not reported as drift."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write_manifest(tmp_path, "fake/nulls.json", [
        {"id": "missing_family"},  # no `family` key
        {"id": "explicit_null", "family": None},
    ])
    binding = _make_binding(gate, tmp_path, "fake/nulls.json")
    assert gate._scan_binding(binding) == []


def test_edge_missing_record_root_yields_empty(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """If `record_root` doesn't reach a list (e.g. the manifest is
    keyed by `entries` instead of `rockets`), `_walk_records` returns
    [] and no drift is reported."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    f = tmp_path / "fake" / "wrong_root.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"entries": [{"family": "tactical"}]}), encoding="utf-8")
    binding = _make_binding(gate, tmp_path, "fake/wrong_root.json")
    # `rockets` key doesn't exist → empty record set → no drift.
    assert gate._scan_binding(binding) == []


def test_edge_malformed_json_reports_load_error_no_crash(
    gate, tmp_path: Path, monkeypatch
) -> None:
    """A malformed JSON manifest is captured as a load-error drift
    entry — the gate continues with the remaining bindings."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    f = tmp_path / "fake" / "broken.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("{not even close to JSON", encoding="utf-8")
    binding = _make_binding(gate, tmp_path, "fake/broken.json")
    drifts = gate._scan_binding(binding)
    assert len(drifts) == 1
    assert "load error" in drifts[0].value


# ---------------------------------------------------------------------------
# 5. Smoke — `run()` + CLI on the live tree
# ---------------------------------------------------------------------------


def test_smoke_run_against_live_repo_returns_list(gate) -> None:
    """`run()` on the live repo returns a list (possibly empty).
    The post-J-R7.7.5.6 contract is `len(drifts) == 0`."""
    drifts = gate.run()
    assert isinstance(drifts, list)
    # On the live tree (today) drift count is zero — pin the invariant.
    assert len(drifts) == 0, (
        f"manifest enum drift regressed: {[d.to_dict() for d in drifts]}"
    )


def test_smoke_cli_default_run_exits_clean() -> None:
    """The CLI on the production tree exits 0 (every observed enum
    value resolves)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_manifest_enum_parity regressed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )


def test_smoke_cli_json_mode_returns_parseable(tmp_path: Path) -> None:
    """`--json` emits parseable JSON; exit code is 0 on a clean tree."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1)
    payload = json.loads(result.stdout)
    assert "drift_count" in payload
    assert "drift" in payload
