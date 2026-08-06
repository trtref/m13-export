"""
py_glue/tests/test_algorithm_reach.py — tests for Rule #10 Consumer-Reach tool

Covers:
  * stem_to_camel parser
  * implicit flight-essential classification
  * consumer detection against mock content
  * scan_all integration against a temp repo tree
  * exception handling (files in exceptions.yaml are not flagged)
  * CLI modes (--check, --report, --orphans)
  * real-tree smoke tests against the live repo

@req SR-RULE10-001
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOL_PATH = REPO_ROOT / "tools" / "check_algorithm_reach.py"

_spec = importlib.util.spec_from_file_location("check_algorithm_reach", TOOL_PATH)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

stem_to_camel = _mod.stem_to_camel
is_implicit_flight_essential = _mod.is_implicit_flight_essential
check_consumer = _mod.check_consumer
scan_all = _mod.scan_all
cmd_check = _mod.cmd_check
cmd_report = _mod.cmd_report
cmd_orphans = _mod.cmd_orphans


# ── Parser: stem → CamelCase ─────────────────────────────────────

class TestStemToCamel:
    def test_snake_case(self):
        assert stem_to_camel("lqr_controller") == "LqrController"

    def test_abbreviation_with_digits(self):
        assert stem_to_camel("ekf15") == "Ekf15"

    def test_single_word(self):
        assert stem_to_camel("quaternion") == "Quaternion"

    def test_multi_part(self):
        assert stem_to_camel("three_loop_autopilot") == "ThreeLoopAutopilot"


# ── Implicit flight-essential classification ──────────────────────

class TestImplicitClassification:
    def test_nav_dir_implicit(self):
        assert is_implicit_flight_essential("nav/ekf15")

    def test_fdir_dir_implicit(self):
        assert is_implicit_flight_essential("fdir/geofence")

    def test_safety_dir_implicit(self):
        assert is_implicit_flight_essential("safety/pyro_arming")

    def test_specific_ids_implicit(self):
        assert is_implicit_flight_essential("math/quaternion")
        assert is_implicit_flight_essential("dynamics/atmosphere")
        assert is_implicit_flight_essential("gnc/types")
        assert is_implicit_flight_essential("control/gain_table")

    def test_design_not_implicit(self):
        assert not is_implicit_flight_essential("design/hinf_weights")
        assert not is_implicit_flight_essential("design/word_length_analyzer")

    def test_gnc_controller_not_implicit(self):
        assert not is_implicit_flight_essential("gnc/lqr_controller")


# ── Consumer detection (text search) ──────────────────────────────

class TestConsumerDetection:
    def test_stem_in_content(self):
        content = '#include "jihad/gnc/lqr_controller.hpp"\n'
        assert check_consumer("lqr_controller", "LqrController", content)

    def test_camel_in_content(self):
        content = 'py::class_<LqrController>("LqrController")\n'
        assert check_consumer("lqr_controller", "LqrController", content)

    def test_no_match(self):
        content = "import jihad_py\nresult = foo.compute()\n"
        assert not check_consumer("lqr_controller", "LqrController", content)


# ── Scan integration (temp tree) ──────────────────────────────────

@pytest.fixture
def mock_repo(tmp_path):
    """Minimal repo tree for scan_all."""
    src = tmp_path / "core_cpp" / "src"

    (src / "gnc").mkdir(parents=True)
    (src / "gnc" / "lqr_controller.cpp").write_text(
        "// CATEGORY: flight_optional\nclass LqrController {};\n"
    )

    (src / "nav").mkdir(parents=True)
    (src / "nav" / "ekf15.cpp").write_text("// CATEGORY: flight_essential\n")

    (src / "design").mkdir(parents=True)
    (src / "design" / "hinf_weights.cpp").write_text(
        "// CATEGORY: design_only\nclass HinfWeights {};\n"
    )

    (src / "wasm").mkdir(parents=True)
    (src / "wasm" / "wasm_bindings.cpp").write_text("// wasm\n")

    bindings = tmp_path / "py_glue" / "bindings"
    bindings.mkdir(parents=True)
    (bindings / "jihad_py_module.cpp").write_text(
        '#include "jihad/gnc/lqr_controller.hpp"\n'
        'py::class_<LqrController>("LqrController")\n'
    )

    server = tmp_path / "py_glue" / "m13_py" / "server"
    server.mkdir(parents=True)
    (server / "__init__.py").write_text("")

    tools = tmp_path / "tools"
    tools.mkdir(parents=True)
    (tools / "some_tool.py").write_text("# tool\n")

    (tools / "check_algorithm_reach.exceptions.yaml").write_text(
        "exceptions: []\n"
    )

    docs = tmp_path / "docs" / "system"
    docs.mkdir(parents=True)
    (docs / "ALGORITHM_REACH.yaml").write_text(
        "schema_version: 1\nentries: []\n"
    )

    return tmp_path


def test_scan_wired_via_consumer(mock_repo):
    entries = scan_all(mock_repo)
    by_id = {e["id"]: e for e in entries}
    assert by_id["gnc/lqr_controller"]["status"] == "wired"


def test_scan_implicit(mock_repo):
    entries = scan_all(mock_repo)
    by_id = {e["id"]: e for e in entries}
    assert by_id["nav/ekf15"]["status"] == "wired"
    assert "implicit" in by_id["nav/ekf15"]["notes"]


def test_scan_orphan_detected(mock_repo):
    entries = scan_all(mock_repo)
    by_id = {e["id"]: e for e in entries}
    assert by_id["design/hinf_weights"]["status"] == "orphan"
    assert "NEW" in by_id["design/hinf_weights"]["notes"]


def test_scan_wasm_skipped(mock_repo):
    entries = scan_all(mock_repo)
    ids = {e["id"] for e in entries}
    assert "wasm/wasm_bindings" not in ids


def test_category_extraction(mock_repo):
    entries = scan_all(mock_repo)
    by_id = {e["id"]: e for e in entries}
    assert by_id["gnc/lqr_controller"]["category"] == "flight_optional"
    assert by_id["nav/ekf15"]["category"] == "flight_essential"
    assert by_id["design/hinf_weights"]["category"] == "design_only"


# ── Exception handling ────────────────────────────────────────────

def test_exception_not_flagged(mock_repo):
    exc_path = mock_repo / "tools" / "check_algorithm_reach.exceptions.yaml"
    exc_path.write_text(
        "exceptions:\n"
        '  - id: design/hinf_weights\n'
        '    reason: "consumed transitively"\n'
    )
    entries = scan_all(mock_repo)
    by_id = {e["id"]: e for e in entries}
    assert by_id["design/hinf_weights"]["status"] == "exception"


# ── CLI modes (unit-level) ────────────────────────────────────────

def test_check_clean(mock_repo):
    reach = mock_repo / "docs" / "system" / "ALGORITHM_REACH.yaml"
    reach.write_text(
        "schema_version: 1\n"
        "entries:\n"
        "  - id: design/hinf_weights\n"
        "    status: orphan\n"
    )
    entries = scan_all(mock_repo)
    assert cmd_check(entries) == 0


def test_check_fails_new_orphan(mock_repo):
    entries = scan_all(mock_repo)
    assert cmd_check(entries) == 1


def test_report_json(mock_repo, capsys):
    entries = scan_all(mock_repo)
    cmd_report(entries)
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["schema_version"] == 1
    assert data["total"] == 3


# ── Real-tree smoke tests ────────────────────────────────────────

_HAS_REPO = (REPO_ROOT / "core_cpp" / "src").is_dir()


@pytest.mark.skipif(not _HAS_REPO, reason="Full repo tree not available")
def test_real_tree_smoke():
    """Run --report against the actual repo; verify known orphans appear."""
    result = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--report"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["schema_version"] == 1
    assert data["total"] > 100

    # J-R7.5.1 (2026-05-18) wired hinf_weights, ltr_recovery,
    # eigenstructure_assignment via pybind + /api/design/* endpoints.
    # J-R7.5.2 (2026-05-18) wired word_length_analyzer, balanced_truncation,
    # arx_identifier — closing the last six Stevens.G* design orphans.
    known_wired_by_r751 = {
        "design/hinf_weights",
        "design/ltr_recovery",
        "design/eigenstructure_assignment",
    }
    known_wired_by_r752 = {
        "design/word_length_analyzer",
        "design/balanced_truncation",
        "design/arx_identifier",
    }
    by_id = {e["id"]: e for e in data["entries"]}
    for oid in known_wired_by_r751:
        assert oid in by_id, f"{oid} not found in scan"
        assert by_id[oid]["status"] == "wired", (
            f"{oid} should be wired (J-R7.5.1), got {by_id[oid]['status']}"
        )
    for oid in known_wired_by_r752:
        assert oid in by_id, f"{oid} not found in scan"
        assert by_id[oid]["status"] == "wired", (
            f"{oid} should be wired (J-R7.5.2), got {by_id[oid]['status']}"
        )


@pytest.mark.skipif(not _HAS_REPO, reason="Full repo tree not available")
def test_real_tree_check_passes():
    """--check must pass with the committed ALGORITHM_REACH.yaml."""
    result = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, (
        f"--check failed with new orphans:\n{result.stderr}"
    )
