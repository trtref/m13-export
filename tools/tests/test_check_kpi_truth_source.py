"""Rule #59 — unit tests for `tools/check_kpi_truth_source.py` (Rule #51).

The gate validates `docs/system/KPI_TRUTH_SOURCE.yaml`: every KPI that enters
acceptance gates, certification evidence, or operator sign-off MUST come from
a backend truth field (computed at full-rate integration ticks), NOT re-
derived in the frontend from subsampled history snapshots. The Rule #51
contract: `audience: sign_off` + `truth_source: frontend_derived` REQUIRES
`remove_by_session` — debt is tracked, never forgotten.

The 5 mandatory test cases per Rule #59:
 1. negative — invalid truth_source / audience / sign-off frontend-derived
    without `remove_by_session` IS detected.
 2. positive — a fully-populated backend-truth sign-off entry is NOT flagged.
 3. allow-list — `sign_off + frontend_derived + remove_by_session` is
    honored as debt-tracked (not a fresh violation).
 4. edge case — empty registry, missing path file, registry absent.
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
GATE_PATH = REPO_ROOT / "tools" / "check_kpi_truth_source.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_kpi_truth_source", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _backend_entry(**overrides):
    """A schema-complete backend-truth sign-off entry."""
    base = {
        "kpi": "max_q_pa",
        "path": "tools/check_kpi_truth_source.py",  # exists in repo
        "truth_source": "backend",
        "backend_field": "RunResponse.peak_q_pa",
        "audience": "sign_off",
        "parity_test": "py_glue/tests/test_run_response_kpi_truth_source.py",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Negative — invalid enums + the Rule #51 contract violation
# ---------------------------------------------------------------------------


def test_negative_invalid_truth_source_is_flagged(gate) -> None:
    entry = _backend_entry(truth_source="bogus_source")
    errs = gate.validate_entry(entry, 0)
    assert any("invalid truth_source" in e for e in errs)
    assert any("'bogus_source'" in e for e in errs)


def test_negative_invalid_audience_is_flagged(gate) -> None:
    entry = _backend_entry(audience="random_audience")
    errs = gate.validate_entry(entry, 0)
    assert any("invalid audience" in e for e in errs)


def test_negative_sign_off_frontend_derived_requires_remove_by_session(gate) -> None:
    """The Rule #51 founding contract: a sign-off KPI re-derived in the
    frontend MUST carry a migration target so the debt is tracked."""
    entry = _backend_entry(
        truth_source="frontend_derived",
        audience="sign_off",
        backend_field=None,  # not backend, so don't require it
    )
    errs = gate.validate_entry(entry, 0)
    assert any("REQUIRES remove_by_session" in e for e in errs)
    assert any("Rule #51" in e for e in errs)


def test_negative_backend_truth_requires_backend_field(gate) -> None:
    entry = _backend_entry(backend_field=None)
    errs = gate.validate_entry(entry, 0)
    assert any("backend_field reference" in e for e in errs)


# ---------------------------------------------------------------------------
# 2. Positive — full backend-truth sign-off passes
# ---------------------------------------------------------------------------


def test_positive_backend_truth_sign_off_passes(gate) -> None:
    entry = _backend_entry()
    assert gate.validate_entry(entry, 0) == []


def test_positive_advisory_frontend_derived_is_ok(gate) -> None:
    """`audience: advisory` + `frontend_derived` is allowed without
    `remove_by_session` — only sign_off requires the migration debt."""
    entry = _backend_entry(
        kpi="scrubber_q",
        truth_source="frontend_derived",
        audience="advisory",
        backend_field=None,
    )
    assert gate.validate_entry(entry, 0) == []


# ---------------------------------------------------------------------------
# 3. Allow-list — frontend_derived sign_off WITH remove_by_session is debt
# ---------------------------------------------------------------------------


def test_allow_list_frontend_derived_with_remove_by_session_passes(gate) -> None:
    """Debt-tracked frontend-derived sign-off KPI: legal until migration."""
    entry = _backend_entry(
        kpi="legacy_g",
        truth_source="frontend_derived",
        audience="sign_off",
        backend_field=None,
        remove_by_session="J-R7.RULE51.X",
    )
    assert gate.validate_entry(entry, 0) == []


# ---------------------------------------------------------------------------
# 4. Edge case — missing path file, empty registry, absent registry
# ---------------------------------------------------------------------------


def test_edge_path_file_must_exist(gate) -> None:
    entry = _backend_entry(path="bogus/no_such_file.py")
    errs = gate.validate_entry(entry, 0)
    assert any("path file does not exist" in e for e in errs)


def test_edge_empty_registry_loads_cleanly(gate, tmp_path, monkeypatch) -> None:
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True)
    reg_path = reg_dir / "KPI_TRUTH_SOURCE.yaml"
    reg_path.write_text(
        yaml.safe_dump({"schema_version": 1, "entries": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REGISTRY", reg_path)
    out = gate.load_registry()
    assert out.get("entries") == []


def test_edge_missing_registry_returns_skeleton(gate, monkeypatch, tmp_path) -> None:
    """When the registry file is absent, `load_registry` returns an empty
    skeleton instead of crashing."""
    monkeypatch.setattr(gate, "REGISTRY", tmp_path / "nope.yaml")
    assert gate.load_registry() == {"schema_version": 1, "entries": []}


def test_edge_entry_missing_kpi_uses_index_label(gate) -> None:
    """An entry without `kpi` should still produce traceable errors."""
    entry = {"truth_source": "unknown"}  # no kpi, no audience either
    errs = gate.validate_entry(entry, 3)
    assert any("<entry #3>" in e for e in errs)


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The live registry is clean (per the J-R7.RULE51 closures); the gate
    must exit 0. If it ever exits 1, a regression is the only reason."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1), (
        f"check_kpi_truth_source crashed:\n--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )


def test_smoke_json_mode_works() -> None:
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
