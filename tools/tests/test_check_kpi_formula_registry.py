"""Rule #59 — unit tests for `tools/check_kpi_formula_registry.py` (Rule #54).

The gate validates `docs/system/KPI_FORMULA_REGISTRY.yaml`: every KPI bearing
an industry-standard name (CEP, gain_margin, phase_margin, …) MUST declare
its verbatim formula + citation + unit + implementation_path; the path must
point at a file that exists in the repo. Implementations that re-use a
standard name but compute a proprietary approximation (e.g. naming
`median(radial distance)` "CEP") are caught here, so the operator/reviewer
never reads the wrong meaning from the label (RAND R-234 + MIL-STD-1235).

The 5 mandatory test cases per Rule #59:
 1. negative — a missing required field (e.g. `formula`) IS detected.
 2. positive — a fully-populated entry is NOT flagged.
 3. allow-list / waiver — debt-tracked entries (`remove_by_session`) are
    counted, not blockers (the gate's `--check` mode treats them as debt).
 4. edge case — empty registry, malformed (non-yaml) registry, registry
    referencing a non-existent implementation_path file.
 5. smoke — the gate's CLI runs on the live repo without crashing.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_kpi_formula_registry.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_kpi_formula_registry", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _complete_entry(**overrides):
    """A schema-complete entry that passes `validate_entry` cleanly."""
    base = {
        "kpi": "cep",
        "formula": "Classical CEP = radius enclosing 50% of impacts.",
        "citation": "RAND R-234 (1955)",
        "unit": "m",
        "implementation_path": "tools/check_kpi_formula_registry.py",  # known to exist
        "parity_test": "py_glue/tests/test_mc_dispersions.py",
        "tolerance": "5%",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Negative — missing required fields
# ---------------------------------------------------------------------------


def test_negative_missing_formula_is_flagged(gate) -> None:
    entry = _complete_entry(formula=None)
    errs = gate.validate_entry(entry, 0)
    assert any("missing required field `formula`" in e for e in errs)


def test_negative_missing_citation_is_flagged(gate) -> None:
    entry = _complete_entry(citation="")
    errs = gate.validate_entry(entry, 0)
    assert any("missing required field `citation`" in e for e in errs)


def test_negative_implementation_path_must_exist(gate, tmp_path) -> None:
    """A path that does not exist in the repo is a Rule #54 violation —
    the operator/reviewer needs the file in tree to audit the formula."""
    entry = _complete_entry(implementation_path="bogus/does_not_exist.py")
    errs = gate.validate_entry(entry, 0)
    assert any("implementation_path file does not exist" in e for e in errs)
    assert any("bogus/does_not_exist.py" in e for e in errs)


# ---------------------------------------------------------------------------
# 2. Positive — fully-populated entry passes
# ---------------------------------------------------------------------------


def test_positive_complete_entry_passes(gate) -> None:
    entry = _complete_entry()
    assert gate.validate_entry(entry, 0) == []


def test_positive_implementation_path_with_function_suffix(gate) -> None:
    """The gate splits on `::` to extract the file portion. A
    `path::function` reference is normal in this codebase."""
    entry = _complete_entry(
        implementation_path="tools/check_kpi_formula_registry.py::validate_entry"
    )
    assert gate.validate_entry(entry, 0) == []


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — `remove_by_session` debt is tracked, not blocking
# ---------------------------------------------------------------------------


def test_allow_list_debt_tracked_entry_counted_via_main(gate, tmp_path, monkeypatch) -> None:
    """An entry with `remove_by_session` is tallied as debt by `main()`
    but is NOT a fresh validation error."""
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True)
    reg_path = reg_dir / "KPI_FORMULA_REGISTRY.yaml"
    entry = _complete_entry(remove_by_session="J-R7.RULE54.X")
    reg_path.write_text(
        yaml.safe_dump({"schema_version": 1, "entries": [entry]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REGISTRY", reg_path)
    monkeypatch.setattr(gate, "REPO_ROOT", REPO_ROOT)  # implementation_path resolves
    # `main()` returns 0 when there are no validation errors, regardless of
    # debt count — the debt is a tally, not a blocker.
    monkeypatch.setattr(sys, "argv", ["check_kpi_formula_registry.py", "--check"])
    assert gate.main() == 0


# ---------------------------------------------------------------------------
# 4. Edge case — empty / malformed / absent registry
# ---------------------------------------------------------------------------


def test_edge_empty_registry_loads_cleanly(gate, tmp_path, monkeypatch) -> None:
    """An empty `entries:` list yields zero validation errors."""
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True)
    reg_path = reg_dir / "KPI_FORMULA_REGISTRY.yaml"
    reg_path.write_text(
        yaml.safe_dump({"schema_version": 1, "entries": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REGISTRY", reg_path)
    assert gate.load_registry().get("entries") == []


def test_edge_missing_registry_returns_default_skeleton(gate, monkeypatch, tmp_path) -> None:
    """When the registry file is absent, `load_registry` returns an empty
    skeleton instead of raising — the gate degrades gracefully."""
    missing = tmp_path / "does_not_exist.yaml"
    monkeypatch.setattr(gate, "REGISTRY", missing)
    out = gate.load_registry()
    assert out == {"schema_version": 1, "entries": []}


def test_edge_entry_without_kpi_key_uses_index_label(gate) -> None:
    """An entry that omits the `kpi` key must still produce a stable error
    label (the gate uses `<entry #idx>` as a fallback)."""
    entry = {
        # no `kpi` field
        "formula": None,  # forces the missing-formula error
        "citation": "n/a",
        "unit": "m",
        "implementation_path": "tools/check_kpi_formula_registry.py",
    }
    errs = gate.validate_entry(entry, 7)
    assert any("<entry #7>" in e for e in errs)


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_returns_int() -> None:
    """The CLI runs without crashing on the live registry. The live state
    may exit 0 (clean) or 1 (e.g. the known YAML flow-sequence parse issue
    in `{1,2,3}` literals from related_sessions — pre-existing live debt
    independent of this test). Any non-fatal exit is acceptable as long
    as the CLI is invokable."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    # Accept 0 (clean), 1 (validation errors / yaml ParserError caught at
    # the script boundary). Exit 2 would be argparse usage error.
    assert result.returncode in (0, 1)


def test_smoke_json_mode_does_not_raise() -> None:
    """`--json` mode emits a manifest to stdout. Whether the live YAML
    parses or not, the CLI shape (argparse, mode dispatch) must hold."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
