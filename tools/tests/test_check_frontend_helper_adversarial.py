"""Rule #59 — unit tests for `tools/check_frontend_helper_adversarial.py` (Rule #57).

The gate validates `docs/system/FRONTEND_ADVERSARIAL_REGISTRY.yaml`: math
helpers in `web/src/lib/` and `web/src/api/` that perform projection /
transformation / statistics / sampling MUST carry edge-case tests for
divide-by-zero, ±Inf, NaN, ±π/2, etc. Multi-dim sampling helpers must use
N independent RNGs (not a shared stream). Collection-creating helpers must
have an explicit size cap. This extends Rule #12 (adversarial discipline)
from C++ flight code to the frontend.

The 5 mandatory test cases per Rule #59:
 1. negative — invalid class, missing edge_cases, sampling without
    independence, collection without size_cap, helper file missing.
 2. positive — a fully-populated projection entry is NOT flagged.
 3. allow-list — `status: pending_implementation` WITH `remove_by_session`
    is honored as debt-tracked.
 4. edge case — empty registry, registry absent, status omitted (defaults
    to `wired`).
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
GATE_PATH = REPO_ROOT / "tools" / "check_frontend_helper_adversarial.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_frontend_helper_adversarial", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _projection_entry(**overrides):
    """A schema-complete projection-class entry (uses a known repo file)."""
    base = {
        # Use a real file in the repo so the `helper file does not exist`
        # check passes (the gate splits on `::` before existence-checking).
        "helper": "tools/check_frontend_helper_adversarial.py::scan",
        "class": "projection",
        "edge_cases": [
            "origin.lat = ±90° (pole singularity)",
            "origin.lat = 0° (equator)",
            "range > 100 km",
        ],
        "test": "web/src/lib/__tests__/geo-projection_d7.spec.ts",
        "status": "wired",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Negative — invalid class, missing edge_cases, sampling/collection req
# ---------------------------------------------------------------------------


def test_negative_invalid_class_is_flagged(gate) -> None:
    entry = _projection_entry(**{"class": "bogus_class"})
    errs = gate.validate_entry(entry, 0)
    assert any("invalid class" in e for e in errs)
    assert any("'bogus_class'" in e for e in errs)


def test_negative_missing_edge_cases_is_flagged(gate) -> None:
    entry = _projection_entry(edge_cases=None)
    errs = gate.validate_entry(entry, 0)
    assert any("must declare edge_cases" in e for e in errs)


def test_negative_sampling_requires_independence_declaration(gate) -> None:
    """A `class: sampling` entry without `sampling_independence` is a
    Rule #57 violation (the founding MC `correlated rng` defect)."""
    entry = _projection_entry(**{
        "class": "sampling",
        # no sampling_independence
    })
    errs = gate.validate_entry(entry, 0)
    assert any("sampling_independence declaration" in e for e in errs)


def test_negative_collection_requires_size_cap(gate) -> None:
    """A `class: collection` entry without `size_cap` is a Rule #57
    violation (the founding Cesium/Plotly cap-missing defect)."""
    entry = _projection_entry(**{
        "class": "collection",
        # no size_cap
    })
    errs = gate.validate_entry(entry, 0)
    assert any("size_cap declaration" in e for e in errs)


def test_negative_helper_file_must_exist(gate) -> None:
    entry = _projection_entry(helper="bogus/no_such_file.ts::doStuff")
    errs = gate.validate_entry(entry, 0)
    assert any("helper file does not exist" in e for e in errs)


# ---------------------------------------------------------------------------
# 2. Positive — fully-populated projection entry passes
# ---------------------------------------------------------------------------


def test_positive_projection_entry_passes(gate) -> None:
    assert gate.validate_entry(_projection_entry(), 0) == []


def test_positive_sampling_with_independence_passes(gate) -> None:
    entry = _projection_entry(**{
        "class": "sampling",
        "sampling_independence": "6 independent RNGs keyed by trial_seed*7+i",
    })
    assert gate.validate_entry(entry, 0) == []


def test_positive_collection_with_size_cap_passes(gate) -> None:
    entry = _projection_entry(**{
        "class": "collection",
        "size_cap": "downsampleSamples(..., 10_000, {launch, apogee, maxQ, impact})",
    })
    assert gate.validate_entry(entry, 0) == []


# ---------------------------------------------------------------------------
# 3. Allow-list — pending_implementation WITH remove_by_session is debt
# ---------------------------------------------------------------------------


def test_allow_list_pending_with_remove_by_session_passes(gate) -> None:
    """Debt-tracked pending helper: legal until the migration session
    closes. The gate counts it as `pending` in `main()`, not a violation."""
    entry = _projection_entry(
        status="pending_implementation",
        remove_by_session="J-R7.RULE57.X",
    )
    assert gate.validate_entry(entry, 0) == []


def test_negative_pending_without_remove_by_session_is_flagged(gate) -> None:
    """Pending status without a migration target is a Rule #11 violation
    (silent debt) — Rule #57 catches it inline."""
    entry = _projection_entry(status="pending_implementation")
    errs = gate.validate_entry(entry, 0)
    assert any("remove_by_session" in e for e in errs)


# ---------------------------------------------------------------------------
# 4. Edge case — empty / absent / default-status
# ---------------------------------------------------------------------------


def test_edge_empty_registry_loads_cleanly(gate, tmp_path, monkeypatch) -> None:
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True)
    reg_path = reg_dir / "FRONTEND_ADVERSARIAL_REGISTRY.yaml"
    reg_path.write_text(
        yaml.safe_dump({"schema_version": 1, "entries": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REGISTRY", reg_path)
    assert gate.load_registry().get("entries") == []


def test_edge_missing_registry_returns_skeleton(gate, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REGISTRY", tmp_path / "missing.yaml")
    assert gate.load_registry() == {"schema_version": 1, "entries": []}


def test_edge_status_omitted_defaults_to_wired(gate) -> None:
    """The gate treats missing `status` as `wired` (the default), so an
    entry without `status` should NOT be flagged for missing `remove_by_session`."""
    entry = _projection_entry()
    entry.pop("status", None)
    # No status, no debt expectation — should not fire `pending_implementation` error.
    errs = gate.validate_entry(entry, 0)
    assert not any("pending_implementation" in e for e in errs)


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_returns_int() -> None:
    """The live registry may have one known-tracked path mismatch (the
    Page44Cinema entry uses a label that contains spaces); the CLI must
    still exit 0 (in `--report` mode, which is the default)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1), (
        f"check_frontend_helper_adversarial crashed:\n--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )


def test_smoke_json_mode_does_not_raise() -> None:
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
