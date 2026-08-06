"""Rule #59 — unit tests for `tools/check_algorithm_reach.py` (Rule #10).

The gate enforces Rule #10 (Consumer Reach): every `.cpp` under
`core_cpp/src/` must have at least one declared consumer (WASM binding,
pybind module, FastAPI endpoint, CLI tool) OR be an implicit
flight-essential module (nav/fdir/calibration/...) OR be registered as
an orphan in `docs/system/ALGORITHM_REACH.yaml`, otherwise the module
ships untraceable code in the flight binary (F6 fault class).

The 5 mandatory test cases per Rule #59:
 1. negative — a design_only .cpp with no consumer is detected as orphan.
 2. positive — a design_only .cpp referenced from `tools/*.py` (CLI
    consumer) is wired; a `nav/*.cpp` is implicit flight-essential.
 3. allow-list — an entry in `tools/check_algorithm_reach.exceptions.yaml`
    is honored; a registered orphan in `ALGORITHM_REACH.yaml` is OK.
 4. edge case — empty repo, missing exception files, helper functions
    (`stem_to_camel`, `extract_category`, `is_implicit_flight_essential`).
 5. smoke — the gate's CLI runs against the live repo without crashing.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_algorithm_reach.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_algorithm_reach", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _make_fake_repo(tmp_path: Path) -> Path:
    """Create a minimal fake repo with `core_cpp/src/` + empty consumer dirs."""
    (tmp_path / "core_cpp" / "src").mkdir(parents=True)
    (tmp_path / "core_cpp" / "src" / "wasm").mkdir()
    (tmp_path / "py_glue" / "bindings").mkdir(parents=True)
    (tmp_path / "py_glue" / "m13_py" / "server").mkdir(parents=True)
    (tmp_path / "tools").mkdir()
    return tmp_path


# ---------------------------------------------------------------------------
# 1. Negative — design_only .cpp with NO consumer is detected as orphan
# ---------------------------------------------------------------------------


def test_negative_design_only_no_consumer_is_unregistered_orphan(
    tmp_path: Path, gate
) -> None:
    """A `design_only` module with no consumer + no registry entry is
    flagged as NEW unregistered orphan (the F6 catastrophic pattern)."""
    repo = _make_fake_repo(tmp_path)
    design = repo / "core_cpp" / "src" / "design"
    design.mkdir()
    (design / "lonely_solver.cpp").write_text(
        "// CATEGORY: design_only\n"
        "namespace jihad::design { void run() {} }\n",
        encoding="utf-8",
    )
    entries = gate.scan_all(repo)
    target = [e for e in entries if e["id"] == "design/lonely_solver"]
    assert len(target) == 1
    assert target[0]["status"] == "orphan"
    assert "NEW" in target[0]["notes"]


# ---------------------------------------------------------------------------
# 2. Positive — wired modules pass (implicit flight-essential + CLI tool)
# ---------------------------------------------------------------------------


def test_positive_nav_cpp_is_implicit_flight_essential(
    tmp_path: Path, gate
) -> None:
    """`nav/` is implicit flight-essential (Rule #10 — ships in every
    flight binary by definition; no external consumer required)."""
    repo = _make_fake_repo(tmp_path)
    nav = repo / "core_cpp" / "src" / "nav"
    nav.mkdir()
    (nav / "ekf15.cpp").write_text("namespace jihad::nav { void f() {} }\n", encoding="utf-8")
    entries = gate.scan_all(repo)
    target = [e for e in entries if e["id"] == "nav/ekf15"][0]
    assert target["status"] == "wired"
    assert target["notes"] == "implicit_flight_essential"


def test_positive_design_only_with_cli_consumer_is_wired(
    tmp_path: Path, gate
) -> None:
    """A `design_only` solver consumed from a tools/*.py CLI passes
    Rule #10 (the CLI is its reach surface)."""
    repo = _make_fake_repo(tmp_path)
    design = repo / "core_cpp" / "src" / "design"
    design.mkdir()
    (design / "my_solver.cpp").write_text(
        "// CATEGORY: design_only\nvoid solve() {}\n", encoding="utf-8"
    )
    # CLI tool that references the stem `my_solver`
    (repo / "tools" / "run_my_solver.py").write_text(
        "# uses my_solver via pybind\n", encoding="utf-8"
    )
    entries = gate.scan_all(repo)
    target = [e for e in entries if e["id"] == "design/my_solver"][0]
    assert target["status"] == "wired"
    assert target["consumers"]["cli_tool"] is True


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — exceptions.yaml + registered orphans
# ---------------------------------------------------------------------------


def test_allow_list_registered_orphan_is_not_new(
    tmp_path: Path, gate
) -> None:
    """A module registered in `ALGORITHM_REACH.yaml` with
    `status: orphan` is honored (not flagged as NEW)."""
    repo = _make_fake_repo(tmp_path)
    design = repo / "core_cpp" / "src" / "design"
    design.mkdir()
    (design / "tracked_orphan.cpp").write_text(
        "// CATEGORY: design_only\nvoid f() {}\n", encoding="utf-8"
    )
    reach_yaml = repo / "docs" / "system" / "ALGORITHM_REACH.yaml"
    reach_yaml.parent.mkdir(parents=True)
    reach_yaml.write_text(
        "entries:\n"
        "  - id: design/tracked_orphan\n"
        "    status: orphan\n",
        encoding="utf-8",
    )
    entries = gate.scan_all(repo)
    target = [e for e in entries if e["id"] == "design/tracked_orphan"][0]
    assert target["status"] == "orphan"
    assert target["notes"] == ""  # NOT marked NEW
    # cmd_check should NOT flag this one
    assert gate.cmd_check(entries) == 0


def test_allow_list_exception_entry_marked_as_exception(
    tmp_path: Path, gate
) -> None:
    """A module listed in `check_algorithm_reach.exceptions.yaml` gets
    `status: exception` rather than orphan."""
    repo = _make_fake_repo(tmp_path)
    design = repo / "core_cpp" / "src" / "design"
    design.mkdir()
    (design / "exempted.cpp").write_text(
        "// CATEGORY: design_only\nvoid f() {}\n", encoding="utf-8"
    )
    exc_yaml = repo / "tools" / "check_algorithm_reach.exceptions.yaml"
    exc_yaml.write_text(
        "exceptions:\n"
        "  - id: design/exempted\n"
        "    reason: documented historical exemption\n",
        encoding="utf-8",
    )
    entries = gate.scan_all(repo)
    target = [e for e in entries if e["id"] == "design/exempted"][0]
    assert target["status"] == "exception"
    assert "historical" in target["notes"]


# ---------------------------------------------------------------------------
# 4. Edge — empty repo, helpers, missing exception files
# ---------------------------------------------------------------------------


def test_edge_empty_repo_scan_yields_no_entries(tmp_path: Path, gate) -> None:
    """An empty `core_cpp/src/` tree yields zero entries, no crash."""
    repo = _make_fake_repo(tmp_path)
    entries = gate.scan_all(repo)
    assert entries == []
    # cmd_check is happy with zero entries
    assert gate.cmd_check(entries) == 0


def test_edge_wasm_consumer_dir_is_skipped(tmp_path: Path, gate) -> None:
    """`core_cpp/src/wasm/*.cpp` are consumer files, not algorithms —
    they MUST be excluded from the scan (otherwise they'd be flagged
    as orphans themselves)."""
    repo = _make_fake_repo(tmp_path)
    (repo / "core_cpp" / "src" / "wasm" / "bindings.cpp").write_text(
        "// wasm binding\n", encoding="utf-8"
    )
    entries = gate.scan_all(repo)
    assert all(not e["id"].startswith("wasm/") for e in entries)


def test_edge_helper_stem_to_camel(gate) -> None:
    """`stem_to_camel` mirrors the Python ↔ C++ naming convention."""
    assert gate.stem_to_camel("lqr_controller") == "LqrController"
    assert gate.stem_to_camel("ekf15") == "Ekf15"
    assert gate.stem_to_camel("my_widget") == "MyWidget"
    assert gate.stem_to_camel("foo") == "Foo"


def test_edge_helper_is_implicit_flight_essential(gate) -> None:
    """`is_implicit_flight_essential` recognises the canonical dirs +
    the explicit ID list (math/quaternion, gnc/types, etc.)."""
    assert gate.is_implicit_flight_essential("nav/ekf15") is True
    assert gate.is_implicit_flight_essential("fdir/voter") is True
    assert gate.is_implicit_flight_essential("math/quaternion") is True
    assert gate.is_implicit_flight_essential("gnc/types") is True
    # Not in implicit set:
    assert gate.is_implicit_flight_essential("design/my_solver") is False


def test_edge_extract_category_reads_header(tmp_path: Path, gate) -> None:
    """`extract_category` finds the `// CATEGORY:` line in the first
    ~30 lines (anywhere later is rejected)."""
    p = tmp_path / "x.cpp"
    p.write_text("// CATEGORY: flight_essential\nvoid f() {}\n", encoding="utf-8")
    assert gate.extract_category(p) == "flight_essential"
    # Unknown category → 'unknown'
    p.write_text("// CATEGORY: nonsense\nvoid f() {}\n", encoding="utf-8")
    assert gate.extract_category(p) == "unknown"
    # Missing entirely → 'unknown'
    p.write_text("void f() {}\n", encoding="utf-8")
    assert gate.extract_category(p) == "unknown"


def test_edge_check_consumer_matches_stem_or_camel(gate) -> None:
    """`check_consumer` finds either the snake_case stem OR the
    CamelCase class name in the consumer content."""
    assert gate.check_consumer("lqr_controller", "LqrController",
                                "import LqrController from ...") is True
    assert gate.check_consumer("lqr_controller", "LqrController",
                                "x = lqr_controller.compute()") is True
    assert gate.check_consumer("lqr_controller", "LqrController",
                                "no match here") is False


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_report_runs() -> None:
    """`--report` against the production tree must always exit 0 with
    a JSON manifest. This is the lowest-risk smoke check — it doesn't
    assert the orphan count (which evolves session-to-session)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode == 0, (
        f"check_algorithm_reach --report regressed:\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    # The manifest is JSON — parse to verify shape.
    import json
    payload = json.loads(result.stdout)
    assert "entries" in payload
    assert isinstance(payload["entries"], list)


def test_smoke_live_repo_check_returns_int() -> None:
    """`--check` on the live repo exits 0 (clean) or 1 (new orphans).
    Exit 2 is reserved for `core_cpp/src/` missing (catastrophic)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode in (0, 1)
