"""Rule #59 — unit tests for `tools/check_protocol_response_parity.py` (Rule #53).

The gate validates `docs/system/PROTOCOL_RESPONSE_SCOPE.yaml`: every Pydantic
field on `RunResponse` (the model published on both REST `POST /api/runs`
AND WS `/ws/telemetry done` event) must have a registry entry tagging its
scope (`shared` / `rest_only` / `ws_only` / `frame_subset` / `shared_partial`).
Non-`shared` entries must carry a `rationale`; `rest_only` / `ws_only` must
additionally carry a `parity_target_session` (debt tracking). The founding
defect: Cinema Live mode dropped 11 sidecars (ablation, spin, wind, gLoad,
envelope, …) so the operator saw a "successful" flight even when REST said
aborted.

The 5 mandatory test cases per Rule #59:
 1. negative — invalid scope, non-shared without rationale, rest_only
    without parity_target_session, Pydantic field with no registry entry.
 2. positive — full shared entry passes.
 3. allow-list — debt-tracked rest_only with rationale + parity_target_session
    is honored.
 4. edge case — empty registry, registry absent, `pydantic_fields` against
    a non-existent class.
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
GATE_PATH = REPO_ROOT / "tools" / "check_protocol_response_parity.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_protocol_response_parity", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# Helpers — author a fake registry + invoke `main()` against it
# ---------------------------------------------------------------------------


def _run_main_with_registry(gate, tmp_path, monkeypatch, entries, argv_tail=None):
    """Write a fake `PROTOCOL_RESPONSE_SCOPE.yaml` + invoke `main()`.

    Returns `(exit_code, json_string)` when invoked with `--json`."""
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True)
    reg_path = reg_dir / "PROTOCOL_RESPONSE_SCOPE.yaml"
    reg_path.write_text(
        yaml.safe_dump({"schema_version": 1, "entries": entries}, sort_keys=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REGISTRY", reg_path)
    # Stub `pydantic_fields` so the field-coverage check doesn't depend on
    # the live `RunResponse` class (which may import-fail in CI sandboxes).
    monkeypatch.setattr(gate, "pydantic_fields", lambda _cp: set())
    if argv_tail is None:
        argv_tail = []
    monkeypatch.setattr(sys, "argv", ["check_protocol_response_parity.py"] + list(argv_tail))
    return gate.main()


# ---------------------------------------------------------------------------
# 1. Negative — invalid scope + missing rationale + missing parity session
# ---------------------------------------------------------------------------


def test_negative_invalid_scope_recorded_in_errors(gate, tmp_path, monkeypatch, capsys) -> None:
    """An entry with a scope not in VALID_SCOPES is recorded as an error
    in `report['validation_errors']` and `--check` mode returns 1."""
    code = _run_main_with_registry(
        gate, tmp_path, monkeypatch,
        entries=[{
            "endpoint": "simulate.run",
            "response_model": "RunResponse",
            "field": "bogus_field",
            "scope": "not_a_real_scope",
        }],
        argv_tail=["--check"],
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "invalid scope" in out or "not_a_real_scope" in out


def test_negative_non_shared_requires_rationale(gate, tmp_path, monkeypatch, capsys) -> None:
    code = _run_main_with_registry(
        gate, tmp_path, monkeypatch,
        entries=[{
            "endpoint": "simulate.run",
            "response_model": "RunResponse",
            "field": "rest_only_field",
            "scope": "rest_only",
            # no rationale, no parity_target_session
        }],
        argv_tail=["--check"],
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "requires a rationale" in out


def test_negative_rest_only_requires_parity_target_session(gate, tmp_path, monkeypatch, capsys) -> None:
    code = _run_main_with_registry(
        gate, tmp_path, monkeypatch,
        entries=[{
            "endpoint": "simulate.run",
            "response_model": "RunResponse",
            "field": "rest_field",
            "scope": "rest_only",
            "rationale": "REST-only sidecar for now",
            # no parity_target_session
        }],
        argv_tail=["--check"],
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "parity_target_session" in out


# ---------------------------------------------------------------------------
# 2. Positive — full shared entry passes
# ---------------------------------------------------------------------------


def test_positive_shared_entry_is_clean(gate, tmp_path, monkeypatch) -> None:
    code = _run_main_with_registry(
        gate, tmp_path, monkeypatch,
        entries=[{
            "endpoint": "simulate.run",
            "response_model": "RunResponse",
            "field": "final_time",
            "scope": "shared",
            "rationale": "Both REST + WS publish.",
        }],
        argv_tail=["--check"],
    )
    assert code == 0


def test_positive_frame_subset_with_rationale_is_clean(gate, tmp_path, monkeypatch) -> None:
    """`frame_subset` carries a rationale but does NOT require a parity
    session (it's an intentional cadence difference, not debt)."""
    code = _run_main_with_registry(
        gate, tmp_path, monkeypatch,
        entries=[{
            "endpoint": "simulate.run",
            "response_model": "RunResponse",
            "field": "history",
            "scope": "frame_subset",
            "rationale": "WS streams history frame-by-frame; REST returns the full array.",
        }],
        argv_tail=["--check"],
    )
    assert code == 0


# ---------------------------------------------------------------------------
# 3. Allow-list — debt-tracked rest_only with parity_target_session
# ---------------------------------------------------------------------------


def test_allow_list_rest_only_with_parity_target_session_passes(gate, tmp_path, monkeypatch) -> None:
    """The founding shape: a sidecar REST-only with both rationale + a
    documented closure session is legal debt, not a fresh violation."""
    code = _run_main_with_registry(
        gate, tmp_path, monkeypatch,
        entries=[{
            "endpoint": "simulate.run",
            "response_model": "RunResponse",
            "field": "ablation",
            "scope": "rest_only",
            "rationale": "Closed-loop sidecar; see ws-done-closed-loop-sidecars.",
            "parity_target_session": "J-R7.RULE53.1",
        }],
        argv_tail=["--check"],
    )
    assert code == 0


# ---------------------------------------------------------------------------
# 4. Edge case — empty registry, absent registry, pydantic_fields bad class
# ---------------------------------------------------------------------------


def test_edge_empty_registry_is_clean(gate, tmp_path, monkeypatch) -> None:
    code = _run_main_with_registry(
        gate, tmp_path, monkeypatch, entries=[], argv_tail=["--check"]
    )
    assert code == 0


def test_edge_missing_registry_returns_skeleton(gate, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REGISTRY", tmp_path / "missing.yaml")
    out = gate.load_registry()
    assert out == {"schema_version": 1, "entries": []}


def test_edge_pydantic_fields_unknown_class_returns_empty(gate) -> None:
    """When the module exists but the class doesn't, return empty set
    (no crash)."""
    fields = gate.pydantic_fields("os:NoSuchClass")
    assert fields == set()


def test_edge_pydantic_fields_unknown_module_returns_empty(gate) -> None:
    """A non-importable module path returns empty set (gate degrades
    gracefully — it emits a warning to stderr but doesn't crash)."""
    fields = gate.pydantic_fields("totally.bogus.module:RunResponse")
    assert fields == set()


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_returns_int() -> None:
    """The live registry covers the `RunResponse` model; the gate exits
    0 in `--report` mode, possibly 1 in `--check` mode if there is fresh
    Pydantic field coverage drift (e.g. a new `run_snapshot` field not
    yet in the registry — tracked as live debt)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1), (
        f"check_protocol_response_parity crashed:\n--- STDOUT ---\n{result.stdout}\n"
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
