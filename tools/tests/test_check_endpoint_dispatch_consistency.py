"""Rule #59 — unit tests for ``tools/check_endpoint_dispatch_consistency.py``.

Covers the Rule #84 (Endpoint Dispatch Consistency) gate:

 1. Negative — drift detected: a registered pair whose pre-flight does
    NOT import the runtime SSOT fails the gate (the Rule #23 invariant).
 2. Negative — missing dispatch helper: status=enforced without a
    matching ``dispatch_check`` function in the pre-flight file fails.
 3. Negative — missing runtime SSOT: an ``accepted_via`` name that
    doesn't actually exist in the runtime file fails.
 4. Negative — missing non_runnable_reason_map: a declared reason map
    that doesn't exist in the runtime file fails.
 5. Positive — well-formed enforced pair passes silently.
 6. Deferred — a status=deferred pair without tracker + remove_by_session
    fails (Rule #11 closure discipline).
 7. Edge — empty registry returns OK (a fresh checkout before pairs
    are added must not be an immediate red gate).
 8. Edge — schema-malformed entry (missing required keys) fails with a
    clear message naming the missing key.
 9. Live-repo smoke — the gate runs against the real registry and
    verifies that the 4 founding pairs all pass (the J-D4.RULE84.1
    closure state we ship from).

@req SR-RULE59-001 Test-the-tester compliance (>= 5 cases per gate).
@req SR-RULE84-001 Rule #84 — Endpoint Dispatch Consistency.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_endpoint_dispatch_consistency.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_endpoint_dispatch_consistency", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


@pytest.fixture()
def fake_repo(tmp_path: Path):
    """Build a tiny synthetic repo: a `runtime.py` with a runnable SSOT
    + a `pre_flight.py` that imports (or doesn't import) it. The gate is
    then pointed at a registry inside ``tmp_path / 'registry.yaml'``."""
    (tmp_path / "py_glue").mkdir()
    (tmp_path / "py_glue" / "runtime.py").write_text(
        dedent(
            '''
            """Fake runtime module — mirrors gnc_factories.py shape."""
            RUNNABLE_BACKENDS = frozenset({"alpha", "beta"})
            NON_RUNNABLE_REASON = {"gamma": "design-time only"}

            def build_backend(name: str):
                if name not in RUNNABLE_BACKENDS:
                    raise ValueError(f"unknown: {name}")
                return name
            '''
        ).lstrip(),
        encoding="utf-8",
    )
    return tmp_path


def _write_pre_flight_with_import(repo: Path) -> None:
    (repo / "py_glue" / "pre_flight.py").write_text(
        dedent(
            '''
            """Fake pre-flight — imports the runtime SSOT (Rule #84 happy path)."""
            from .runtime import RUNNABLE_BACKENDS, NON_RUNNABLE_REASON

            def validate(cfg):
                return _check_dispatch(cfg)

            def _check_dispatch(cfg):
                if cfg["backend"] not in RUNNABLE_BACKENDS:
                    reason = NON_RUNNABLE_REASON.get(cfg["backend"], "not runnable")
                    return [{"loc": ["backend"], "msg": reason}]
                return []
            '''
        ).lstrip(),
        encoding="utf-8",
    )


def _write_pre_flight_without_import(repo: Path) -> None:
    (repo / "py_glue" / "pre_flight.py").write_text(
        dedent(
            '''
            """Fake pre-flight — REDEFINES its own copy (Rule #23 + #84 violation)."""
            _OWN_RUNNABLE = frozenset({"alpha", "beta"})

            def validate(cfg):
                return _check_dispatch(cfg)

            def _check_dispatch(cfg):
                if cfg["backend"] not in _OWN_RUNNABLE:
                    return [{"loc": ["backend"], "msg": "not runnable"}]
                return []
            '''
        ).lstrip(),
        encoding="utf-8",
    )


def _write_registry(repo: Path, body: str) -> Path:
    reg = repo / "registry.yaml"
    reg.write_text(body, encoding="utf-8")
    return reg


def _run_gate_on_tmp(gate, repo: Path, registry: Path):
    """Point the gate's REPO_ROOT at our tmp_path so file existence
    checks resolve correctly. Done by monkeypatching REPO_ROOT on
    the loaded module instance."""
    original_root = gate.REPO_ROOT
    gate.REPO_ROOT = repo
    try:
        return [
            gate._check_pair(p)
            for p in (gate.load_registry(registry).get("pairs") or [])
        ]
    finally:
        gate.REPO_ROOT = original_root


# ---------------------------------------------------------------------------
# 1. Negative — drift detected (pre-flight doesn't import runtime SSOT).
# ---------------------------------------------------------------------------


def test_drift_detected_when_pre_flight_redefines_runnable_set(gate, fake_repo):
    """The Rule #23 violation: pre-flight has its own ``_OWN_RUNNABLE`` copy
    instead of importing the runtime's ``RUNNABLE_BACKENDS``."""
    _write_pre_flight_without_import(fake_repo)
    reg = _write_registry(
        fake_repo,
        dedent(
            """
            schema_version: 1
            pairs:
              - id: tmp-pair
                status: enforced
                field: backend
                pre_flight:
                  endpoint: POST /validate
                  file: py_glue/pre_flight.py
                  function: validate
                  dispatch_check: _check_dispatch
                  accepted_via: pydantic enum
                runtime:
                  endpoint: POST /run
                  file: py_glue/runtime.py
                  function: build_backend
                  accepted_via: RUNNABLE_BACKENDS
                  non_runnable_reason_map: NON_RUNNABLE_REASON
                founding_session: J-D4.RULE84.1
                founding_fault: F84
            """
        ).lstrip(),
    )
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    assert len(results) == 1
    issues = results[0]
    assert any("does NOT import 'RUNNABLE_BACKENDS'" in i for i in issues), issues


# ---------------------------------------------------------------------------
# 2. Negative — missing dispatch_check helper.
# ---------------------------------------------------------------------------


def test_missing_dispatch_check_helper_in_pre_flight(gate, fake_repo):
    _write_pre_flight_with_import(fake_repo)
    reg = _write_registry(
        fake_repo,
        dedent(
            """
            schema_version: 1
            pairs:
              - id: tmp-pair
                status: enforced
                field: backend
                pre_flight:
                  endpoint: POST /validate
                  file: py_glue/pre_flight.py
                  function: validate
                  dispatch_check: missing_helper
                  accepted_via: pydantic enum
                runtime:
                  endpoint: POST /run
                  file: py_glue/runtime.py
                  function: build_backend
                  accepted_via: RUNNABLE_BACKENDS
                  non_runnable_reason_map: NON_RUNNABLE_REASON
                founding_session: J-D4.RULE84.1
                founding_fault: F84
            """
        ).lstrip(),
    )
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    issues = results[0]
    assert any("missing_helper" in i for i in issues), issues


# ---------------------------------------------------------------------------
# 3. Negative — runtime SSOT name doesn't exist.
# ---------------------------------------------------------------------------


def test_missing_runtime_ssot(gate, fake_repo):
    _write_pre_flight_with_import(fake_repo)
    reg = _write_registry(
        fake_repo,
        dedent(
            """
            schema_version: 1
            pairs:
              - id: tmp-pair
                status: enforced
                field: backend
                pre_flight:
                  endpoint: POST /validate
                  file: py_glue/pre_flight.py
                  function: validate
                  dispatch_check: _check_dispatch
                  accepted_via: pydantic enum
                runtime:
                  endpoint: POST /run
                  file: py_glue/runtime.py
                  function: build_backend
                  accepted_via: WRONG_SSOT_NAME
                founding_session: J-D4.RULE84.1
                founding_fault: F84
            """
        ).lstrip(),
    )
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    issues = results[0]
    assert any("WRONG_SSOT_NAME" in i for i in issues), issues


# ---------------------------------------------------------------------------
# 4. Negative — non_runnable_reason_map doesn't exist in runtime.
# ---------------------------------------------------------------------------


def test_missing_non_runnable_reason_map(gate, fake_repo):
    _write_pre_flight_with_import(fake_repo)
    reg = _write_registry(
        fake_repo,
        dedent(
            """
            schema_version: 1
            pairs:
              - id: tmp-pair
                status: enforced
                field: backend
                pre_flight:
                  endpoint: POST /validate
                  file: py_glue/pre_flight.py
                  function: validate
                  dispatch_check: _check_dispatch
                  accepted_via: pydantic enum
                runtime:
                  endpoint: POST /run
                  file: py_glue/runtime.py
                  function: build_backend
                  accepted_via: RUNNABLE_BACKENDS
                  non_runnable_reason_map: WRONG_REASON_MAP
                founding_session: J-D4.RULE84.1
                founding_fault: F84
            """
        ).lstrip(),
    )
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    issues = results[0]
    assert any("WRONG_REASON_MAP" in i for i in issues), issues


# ---------------------------------------------------------------------------
# 5. Positive — well-formed enforced pair.
# ---------------------------------------------------------------------------


def test_well_formed_enforced_pair_passes(gate, fake_repo):
    _write_pre_flight_with_import(fake_repo)
    reg = _write_registry(
        fake_repo,
        dedent(
            """
            schema_version: 1
            pairs:
              - id: tmp-pair
                status: enforced
                field: backend
                pre_flight:
                  endpoint: POST /validate
                  file: py_glue/pre_flight.py
                  function: validate
                  dispatch_check: _check_dispatch
                  accepted_via: pydantic enum
                runtime:
                  endpoint: POST /run
                  file: py_glue/runtime.py
                  function: build_backend
                  accepted_via: RUNNABLE_BACKENDS
                  non_runnable_reason_map: NON_RUNNABLE_REASON
                founding_session: J-D4.RULE84.1
                founding_fault: F84
            """
        ).lstrip(),
    )
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    assert results == [[]], (
        f"happy-path pair must return zero issues; got {results}"
    )


# ---------------------------------------------------------------------------
# 6. Deferred — missing tracker / remove_by_session fails.
# ---------------------------------------------------------------------------


def test_deferred_pair_requires_tracker_and_remove_by_session(gate, fake_repo):
    _write_pre_flight_with_import(fake_repo)
    reg = _write_registry(
        fake_repo,
        dedent(
            """
            schema_version: 1
            pairs:
              - id: tmp-deferred-pair
                status: deferred
                field: backend
                pre_flight:
                  endpoint: POST /validate
                  file: py_glue/pre_flight.py
                  function: validate
                  accepted_via: pydantic enum
                runtime:
                  endpoint: POST /run
                  file: py_glue/runtime.py
                  function: build_backend
                  accepted_via: RUNNABLE_BACKENDS
            """
        ).lstrip(),
    )
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    issues = results[0]
    assert any("tracker" in i for i in issues), issues
    assert any("remove_by_session" in i for i in issues), issues


# ---------------------------------------------------------------------------
# 7. Edge — empty registry returns no issues + exit-0 contract.
# ---------------------------------------------------------------------------


def test_empty_registry_returns_no_issues(gate, fake_repo):
    reg = _write_registry(fake_repo, "schema_version: 1\npairs: []\n")
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    assert results == []


# ---------------------------------------------------------------------------
# 8. Edge — schema-malformed entry surfaces a clear missing-key error.
# ---------------------------------------------------------------------------


def test_schema_malformed_entry_reports_missing_keys(gate, fake_repo):
    reg = _write_registry(
        fake_repo,
        dedent(
            """
            schema_version: 1
            pairs:
              - id: bad-pair
                status: enforced
                # missing: field, pre_flight, runtime
            """
        ).lstrip(),
    )
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    issues = results[0]
    assert any("missing top-level keys" in i for i in issues), issues


# ---------------------------------------------------------------------------
# 9. Live-repo smoke — the 4 founding pairs pass against the real registry.
# ---------------------------------------------------------------------------


def test_live_repo_founding_pairs_pass_check() -> None:
    """The committed J-D4.RULE84.1 state ships clean — gate exits 0 in
    --check mode. Any regression here means a pair drifted."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True, text=True, cwd=REPO_ROOT,
    )
    assert result.returncode == 0, (
        f"--check failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    for pair_id in (
        # Founding D4 pairs
        "gnc-validate-vs-runs-navigation-backend",
        "gnc-validate-vs-runs-control-backend",
        "gnc-compile-to-sim-vs-runs-navigation-backend",
        "gnc-compile-to-sim-vs-runs-control-backend",
        # J-NCS.D1 MDB sub-clause pairs (one per kind)
        "mdb-visible-runnable-parity-control",
        "mdb-visible-runnable-parity-guidance",
        "mdb-visible-runnable-parity-navigation",
        "mdb-visible-runnable-parity-allocation",
    ):
        assert f"[OK] {pair_id}" in result.stdout, (
            f"pair '{pair_id}' missing from --check output:\n"
            f"{result.stdout}"
        )


# ---------------------------------------------------------------------------
# J-NCS.D1 — MDB sub-clause: Rule #84 extension for MDB.yaml ↔ runnable
# parity. Five tests below mirror the Rule #59 contract for the new
# YAML-shaped pre-flight branch.
# ---------------------------------------------------------------------------


def _make_mdb_fixture(
    tmp_path: Path,
    *,
    algorithms: dict[str, dict],
    hidden: dict[str, list[str]] | None = None,
) -> Path:
    """Write a minimal MDB.yaml + a runtime.py with a RUNNABLE frozenset."""
    mdb_path = tmp_path / "MDB.yaml"
    mdb_doc: dict = {
        "schema_version": 1,
        "algorithms": algorithms,
    }
    if hidden is not None:
        mdb_doc["hidden_debug_backends"] = hidden
    import yaml
    mdb_path.write_text(yaml.safe_dump(mdb_doc), encoding="utf-8")
    return mdb_path


def _mdb_registry_entry(*, kind: str, runnable_name: str = "RUNNABLE_BACKENDS",
                        mdb_rel: str = "MDB.yaml") -> str:
    return dedent(
        f"""
        schema_version: 1
        pairs:
          - id: mdb-fixture-{kind}
            status: enforced
            field: algorithm-id
            pre_flight:
              endpoint: "MDB.yaml::algorithms (kind={kind})"
              file: {mdb_rel}
              function: "(static manifest)"
              dispatch_check: _check_mdb_subclause
              accepted_via: {kind}
            runtime:
              endpoint: build_backend
              file: py_glue/runtime.py
              function: build_backend
              accepted_via: {runnable_name}
              non_runnable_reason_map: NON_RUNNABLE_REASON
            founding_session: J-NCS.D1
            founding_fault: F84-extension
        """
    ).lstrip()


def test_mdb_subclause_clean_when_visible_equals_runnable(gate, fake_repo):
    """Positive — every MDB-visible id is runnable + no silent drift."""
    _make_mdb_fixture(
        fake_repo,
        algorithms={
            "alpha": {"kind": "control"},
            "beta": {"kind": "control"},
        },
    )
    reg = _write_registry(fake_repo, _mdb_registry_entry(kind="control"))
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    assert results == [[]], (
        f"MDB ↔ runnable parity clean state must return zero issues; got {results}"
    )


def test_mdb_subclause_catches_visible_but_not_runnable(gate, fake_repo):
    """Negative — MDB id missing from RUNNABLE set is the J-NCS.A1 shape."""
    _make_mdb_fixture(
        fake_repo,
        algorithms={
            "alpha": {"kind": "control"},
            "beta": {"kind": "control"},
            "ghost": {"kind": "control"},  # MDB-visible but not runnable
        },
    )
    reg = _write_registry(fake_repo, _mdb_registry_entry(kind="control"))
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    issues = results[0]
    assert any("ghost" in i for i in issues), issues
    assert any("RUNNABLE_BACKENDS" in i for i in issues), issues


def test_mdb_subclause_catches_runnable_but_not_visible(gate, fake_repo):
    """Negative — runnable id missing from MDB AND from hidden_debug = drift."""
    _make_mdb_fixture(
        fake_repo,
        algorithms={
            "alpha": {"kind": "control"},
            # `beta` is in RUNNABLE_BACKENDS but missing from MDB AND from
            # hidden_debug_backends.control → silent drift.
        },
        hidden={"control": []},
    )
    reg = _write_registry(fake_repo, _mdb_registry_entry(kind="control"))
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    issues = results[0]
    assert any("beta" in i for i in issues), issues
    assert any("silent drift" in i.lower() for i in issues), issues


def test_mdb_subclause_accepts_hidden_debug_opt_out(gate, fake_repo):
    """Allow-list — listing an id under hidden_debug clears both invariants.

    `ghost` is visible-but-not-runnable AND `beta` is runnable-but-not-MDB —
    both get cleared by placing them in `hidden_debug_backends.control`.
    """
    _make_mdb_fixture(
        fake_repo,
        algorithms={
            "alpha": {"kind": "control"},
            "ghost": {"kind": "control"},
        },
        hidden={"control": ["ghost", "beta"]},
    )
    reg = _write_registry(fake_repo, _mdb_registry_entry(kind="control"))
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    assert results == [[]], (
        f"hidden_debug opt-out must clear both invariants; got {results}"
    )


def test_mdb_subclause_id_override_resolves_to_runtime_id(gate, fake_repo):
    """`id:` override allows distinct YAML keys to alias the same runtime id.

    Mirrors the J-NCS.A1 codegen pattern: `passthrough-control` YAML key
    with `id: passthrough` so the wizard renders separate entries but the
    runtime sees the canonical id.
    """
    _make_mdb_fixture(
        fake_repo,
        algorithms={
            # YAML key 'gizmo' but runtime id 'alpha' — alias.
            "gizmo": {"kind": "control", "id": "alpha"},
            "beta": {"kind": "control"},
        },
    )
    reg = _write_registry(fake_repo, _mdb_registry_entry(kind="control"))
    results = _run_gate_on_tmp(gate, fake_repo, reg)
    assert results == [[]], (
        f"id-override aliasing must resolve to runtime id; got {results}"
    )
