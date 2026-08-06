#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# tools/tests/test_check_runtime_catalog_verification.py
"""
Rule #92 gate unit tests — `tools/check_runtime_catalog_verification.py`.

Rule #59 (Test-the-Tester Discipline) — every CI gate ships with ≥ 5
focused unit tests covering: (1) negative case (the pattern the gate
catches), (2) positive case (the pattern the gate accepts), (3)
allow-list honored, (4) edge case, (5) live-repo smoke.

Founded J-EXPERT-D10.RULE92 (2026-06-05).

The gate scans two files at REPO-fixed locations:
  * py_glue/m13_py/server/presets.py
  * py_glue/m13_py/server/app.py

So most "negative case" tests work by monkey-patching the gate's PATH
constants to point at synthetic fixtures.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import textwrap
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_runtime_catalog_verification.py"

# Load the gate as a module so we can call its functions directly +
# patch its constants for the synthetic-source tests.
spec = importlib.util.spec_from_file_location(
    "check_runtime_catalog_verification", GATE_PATH
)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
sys.modules["check_runtime_catalog_verification"] = gate
spec.loader.exec_module(gate)


def _write_tmp(text: str, *, name: str = "fixture.py") -> Path:
    """Write a synthetic fixture inside the repo so the gate's
    relative-path arithmetic works. Cleanup is in `finally`."""
    tmp_dir = REPO_ROOT / "tools" / "tests" / ".rule92_gate_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_dir / f"{uuid.uuid4().hex}__{name}"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _cleanup_tmp() -> None:
    yield
    tmp_dir = REPO_ROOT / "tools" / "tests" / ".rule92_gate_tmp"
    if tmp_dir.exists():
        for child in tmp_dir.iterdir():
            try:
                child.unlink()
            except OSError:
                pass
        try:
            tmp_dir.rmdir()
        except OSError:
            pass


class TestRule92GateNegativeCases:
    """The gate FIRES when the structural contract is broken."""

    def test_fires_on_presets_without_verify_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Synthetic presets.py that defines the canonical entry point
        # but DOESN'T call `catalog_integrity.ensure_verified_for_run`.
        # This is the F-EXPERT-D10 anti-pattern: build_simulator reads
        # the catalog with no integrity check.
        bad_presets = _write_tmp(
            textwrap.dedent(
                """
                def build_simulator_with_aero_report(
                    preset_name, dt=0.01, duration=30.0,
                ):
                    '''Build sim'''
                    preset = get_preset(preset_name)  # ← reads catalog!
                    return Simulator(preset)
                """
            ).lstrip(),
            name="bad_presets.py",
        )
        monkeypatch.setattr(gate, "PRESETS_PY", bad_presets)
        # Use a valid app.py path so we only see the presets failure.
        violations = []
        gate._check_presets_invokes_verify(violations)
        assert any(
            "ensure_verified_for_run" in v.reason for v in violations
        ), [v.reason for v in violations]

    def test_fires_on_missing_canonical_entry_point(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Synthetic presets.py without `def build_simulator_with_aero_report`
        # at all — the gate must surface this distinctively (the contract
        # depends on this specific function name).
        bad_presets = _write_tmp(
            "def something_else(preset_name):\n    pass\n",
            name="no_canonical_entry.py",
        )
        monkeypatch.setattr(gate, "PRESETS_PY", bad_presets)
        violations = []
        gate._check_presets_invokes_verify(violations)
        assert any("renamed" in v.reason for v in violations), [
            v.reason for v in violations
        ]

    def test_fires_on_app_without_tampered_handler(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # app.py that calls `_build_full_simulator_from_request(req)`
        # but doesn't import or handle `CatalogTamperedError` — the
        # Rule #92 HTTP 503 envelope is missing.
        bad_app = _write_tmp(
            textwrap.dedent(
                """
                def run_sim(req):
                    sim = _build_full_simulator_from_request(req)
                    return sim
                """
            ).lstrip(),
            name="bad_app.py",
        )
        monkeypatch.setattr(gate, "APP_PY", bad_app)
        violations = []
        gate._check_app_handles_tampered_error(violations)
        assert any(
            "CatalogTamperedError" in v.reason for v in violations
        ), [v.reason for v in violations]


class TestRule92GatePositiveCases:
    """The gate is QUIET on the structurally-correct shapes."""

    def test_accepts_presets_with_verify_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        good_presets = _write_tmp(
            textwrap.dedent(
                """
                def build_simulator_with_aero_report(preset_name):
                    '''Build sim'''
                    catalog_integrity.ensure_verified_for_run(preset_name)
                    preset = get_preset(preset_name)
                    return Simulator(preset)

                def build_simulator(preset_name):
                    '''Shim'''
                    return build_simulator_with_aero_report(preset_name)
                """
            ).lstrip(),
            name="good_presets.py",
        )
        monkeypatch.setattr(gate, "PRESETS_PY", good_presets)
        violations = []
        gate._check_presets_invokes_verify(violations)
        assert violations == []

    def test_accepts_verify_after_a_signature_larger_than_old_scan_window(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        long_parameters = ",\n".join(
            f"    parameter_{index}: float = {index}.0"
            for index in range(900)
        )
        good_presets = _write_tmp(
            "def build_simulator_with_aero_report(\n"
            "    preset_name: str,\n"
            f"{long_parameters},\n"
            "):\n"
            "    catalog_integrity.ensure_verified_for_run(preset_name)\n"
            "    preset = get_preset(preset_name)\n"
            "    return Simulator(preset)\n",
            name="long_signature_presets.py",
        )
        assert len(good_presets.read_text(encoding="utf-8")) > 15_000
        monkeypatch.setattr(gate, "PRESETS_PY", good_presets)

        violations = []
        gate._check_presets_invokes_verify(violations)

        assert violations == []

    def test_accepts_app_with_tampered_handler(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        good_app = _write_tmp(
            textwrap.dedent(
                """
                import catalog_integrity
                def run_sim(req):
                    try:
                        sim = _build_full_simulator_from_request(req)
                    except catalog_integrity.CatalogTamperedError as e:
                        raise HTTPException(503, detail={'rule': 'Rule #92'})
                    return sim
                """
            ).lstrip(),
            name="good_app.py",
        )
        monkeypatch.setattr(gate, "APP_PY", good_app)
        violations = []
        gate._check_app_handles_tampered_error(violations)
        assert violations == []


class TestRule92GateBypassDetection:
    """The gate FIRES on bypass-in-flight-code violations."""

    def test_allow_list_loader_returns_baked_in_dirs(self) -> None:
        # Even without a YAML on disk, the defaults are present.
        dirs = gate._load_allow_list_dirs()
        assert "py_glue/tests/" in dirs
        assert "tools/tests/" in dirs

    def test_allow_list_loader_reads_yaml_path_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        yaml = tmp_path / "RUNTIME_CATALOG_VERIFY_ALLOW_LIST.yaml"
        yaml.write_text(
            textwrap.dedent(
                """
                schema_version: 1
                allow_list:
                  - path: dev/tools/some_repl.py
                    justification: dev REPL — removed in J-DEV.1
                    tracker: MOCK_DEBT::rule-92-dev-repl
                    remove_by_session: J-DEV.1
                    permanent: false
                """
            ).lstrip(),
            encoding="utf-8",
        )
        monkeypatch.setattr(gate, "ALLOW_LIST_PATH", yaml)
        dirs = gate._load_allow_list_dirs()
        assert "dev/tools/some_repl.py" in dirs


class TestRule92GateLiveRepo:
    """Smoke test against the real codebase."""

    def test_real_codebase_passes_after_rule92_closure(self) -> None:
        # The founding session shipped clean: presets.py + app.py both
        # wire the verify + handler. A regression here means somebody
        # removed the call without removing the gate (or added a new
        # build_simulator variant without the verify).
        result = subprocess.run(
            [sys.executable, str(GATE_PATH), "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 0, (
            f"stderr={result.stderr}\nstdout={result.stdout}"
        )
        payload = json.loads(result.stdout)
        assert payload["violations"] == [], (
            f"Rule #92 regression: new violations = {payload['violations']}"
        )

    def test_cli_exits_nonzero_on_synthetic_break(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Run the gate as a subprocess with a synthetic broken
        # presets.py via env override. We patch the in-memory module
        # then call `run` directly — same effect as the subprocess
        # would have if it could see our patch.
        bad_presets = _write_tmp(
            "def build_simulator_with_aero_report(preset_name):\n"
            "    return Simulator(preset_name)  # no verify\n",
            name="bad_for_cli.py",
        )
        monkeypatch.setattr(gate, "PRESETS_PY", bad_presets)
        # Direct call — `run` returns 1 in check mode on violations.
        rc = gate.run(report_only=False, json_out=False)
        assert rc == 1


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
