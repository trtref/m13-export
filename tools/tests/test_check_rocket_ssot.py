"""Rule #59 — unit tests for `tools/check_rocket_ssot.py` (AGENTS.md §6.2).

The gate enforces the Single-Source-of-Truth contract for rocket data:
every spec the codebase consumes must live under
`web/public/data/rocket_models/<id>/`, and no source file may reference
the three legacy roots that Session 4 of the SSOT migration deleted
on 2026-05-19:
    * `data/rockets/`
    * `data/fleet/`
    * `6DOF_v4_pure/data/rocket_models/`

This closes Bug #3 of the SSOT plan (C++ reading stale data because the
JSON sidecars drifted from the YAML truth).

The 5 mandatory test cases per Rule #59:
 1. negative — a fresh source file referencing `data/rockets/` is
    detected as a violation.
 2. positive — files using the canonical SSOT path are clean; files
    with unrelated content produce no hits.
 3. allow-list — files in `ALLOWLIST_FILES` (or under
    `ALLOWLIST_DIRS`) are skipped; the per-line allowlist file
    (`--allowlist=...`) registers extra entries.
 4. edge case — extensions outside `SCANNED_EXTENSIONS` are skipped;
    `SKIPPED_DIRS` (`.git/`, `node_modules/`, `build-*/`) are dropped;
    `is_allowlisted` returns `(False, None)` for unknown paths.
 5. smoke — the gate's CLI runs against the live repo.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_rocket_ssot.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_rocket_ssot", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — fresh references to legacy roots are flagged
# ---------------------------------------------------------------------------


def test_negative_legacy_data_rockets_reference_detected(
    tmp_path: Path, gate
) -> None:
    """A `.py` file referencing `data/rockets/` is a Bug #3 hazard
    (silent legacy load) — must be flagged at the exact line."""
    (tmp_path / "loader.py").write_text(
        "from pathlib import Path\n"
        "ROCKETS = Path('data/rockets/Qabthah1/aero.csv')\n",
        encoding="utf-8",
    )
    violations, scanned, _ = gate.find_violations(tmp_path, {}, {})
    assert scanned == 1
    assert len(violations) == 1
    rel, lineno, pattern = violations[0]
    assert rel == "loader.py"
    assert lineno == 2
    assert pattern == "data/rockets/"


def test_negative_all_three_legacy_patterns_caught(
    tmp_path: Path, gate
) -> None:
    """All three banned patterns must be detected in a single sweep."""
    (tmp_path / "mixed.py").write_text(
        "a = 'data/rockets/x'\n"
        "b = 'data/fleet/y.yaml'\n"
        "c = '6DOF_v4_pure/data/rocket_models/z/aero.csv'\n",
        encoding="utf-8",
    )
    violations, _, _ = gate.find_violations(tmp_path, {}, {})
    patterns = {v[2] for v in violations}
    assert patterns == set(gate.LEGACY_PATTERNS)


def test_negative_ts_and_yaml_extensions_scanned(
    tmp_path: Path, gate
) -> None:
    """`.ts`, `.vue`, `.yaml`, `.cpp` are all in SCANNED_EXTENSIONS;
    each one with a legacy reference must be flagged."""
    (tmp_path / "store.ts").write_text("const p = 'data/fleet/x'\n", encoding="utf-8")
    (tmp_path / "spec.yaml").write_text("source: data/rockets/y\n", encoding="utf-8")
    violations, scanned, _ = gate.find_violations(tmp_path, {}, {})
    assert scanned == 2
    assert len(violations) == 2


# ---------------------------------------------------------------------------
# 2. Positive — SSOT references + unrelated content are clean
# ---------------------------------------------------------------------------


def test_positive_ssot_path_is_not_flagged(tmp_path: Path, gate) -> None:
    """The canonical `web/public/data/rocket_models/` path MUST NOT
    trigger any violation."""
    (tmp_path / "good.py").write_text(
        f"ROOT = '{gate.SSOT_PATH}Qabthah1/aero.csv'\n",
        encoding="utf-8",
    )
    violations, scanned, _ = gate.find_violations(tmp_path, {}, {})
    assert scanned == 1
    assert violations == []


def test_positive_unrelated_content_is_clean(tmp_path: Path, gate) -> None:
    """A file with no rocket-path references at all produces zero hits."""
    (tmp_path / "math.py").write_text(
        "def add(a, b): return a + b\n",
        encoding="utf-8",
    )
    violations, scanned, _ = gate.find_violations(tmp_path, {}, {})
    assert scanned == 1
    assert violations == []


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — file allowlist + dir allowlist
# ---------------------------------------------------------------------------


def test_allow_list_file_entry_skipped(tmp_path: Path, gate) -> None:
    """A file listed in the per-file allowlist is skipped wholesale —
    `skipped` counter increments, `scanned` does not."""
    (tmp_path / "legacy_doc.py").write_text(
        "# documents legacy data/rockets/ history\n",
        encoding="utf-8",
    )
    files_allow = {"legacy_doc.py": "documented historical exemption"}
    violations, scanned, skipped = gate.find_violations(
        tmp_path, files_allow, {}
    )
    assert scanned == 0
    assert skipped == 1
    assert violations == []


def test_allow_list_dir_prefix_skipped(tmp_path: Path, gate) -> None:
    """A file whose POSIX path starts with an allowlisted directory
    prefix is skipped (used for the SSOT data tree itself, where
    provenance fields cite the migration source)."""
    sub = tmp_path / "data_tree" / "Qabthah1"
    sub.mkdir(parents=True)
    (sub / "spec.yaml").write_text(
        "provenance: 'migrated from data/rockets/Qabthah1.yaml'\n",
        encoding="utf-8",
    )
    dirs_allow = {"data_tree/": "SSOT data tree — provenance fields cite the legacy origin"}
    violations, scanned, skipped = gate.find_violations(
        tmp_path, {}, dirs_allow
    )
    assert scanned == 0
    assert skipped == 1
    assert violations == []


def test_allow_list_is_allowlisted_helper(gate) -> None:
    """`is_allowlisted` returns `(True, reason)` for known entries +
    `(False, None)` for unknown."""
    files_allow = {"foo.py": "documented"}
    dirs_allow = {"web/public/data/rocket_models/": "SSOT tree"}
    ok, reason = gate.is_allowlisted("foo.py", files_allow, dirs_allow)
    assert ok is True
    assert reason == "documented"
    ok2, reason2 = gate.is_allowlisted(
        "web/public/data/rocket_models/Qabthah1/spec.yaml",
        files_allow,
        dirs_allow,
    )
    assert ok2 is True
    assert reason2 is not None
    assert "SSOT tree" in reason2
    # Unknown path
    ok3, reason3 = gate.is_allowlisted("random/path.py", files_allow, dirs_allow)
    assert ok3 is False
    assert reason3 is None


# ---------------------------------------------------------------------------
# 4. Edge — extension filter + skipped dirs + helpers
# ---------------------------------------------------------------------------


def test_edge_unsupported_extension_skipped(tmp_path: Path, gate) -> None:
    """A `.md` file mentioning legacy paths is NOT scanned (only
    SCANNED_EXTENSIONS — .py/.ts/.vue/.cpp/.hpp/.txt/.cmake/.yml/.yaml)."""
    (tmp_path / "README.md").write_text(
        "Historical note: data/rockets/ was deleted in Session 4.\n",
        encoding="utf-8",
    )
    violations, scanned, _ = gate.find_violations(tmp_path, {}, {})
    assert scanned == 0
    assert violations == []


def test_edge_skipped_dir_drops_node_modules(tmp_path: Path, gate) -> None:
    """`node_modules/` is in SKIPPED_DIRS — any file inside is dropped
    regardless of extension or content (build artefacts are noise)."""
    nm = tmp_path / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    (nm / "leak.ts").write_text("const p = 'data/rockets/x'\n", encoding="utf-8")
    violations, scanned, _ = gate.find_violations(tmp_path, {}, {})
    assert scanned == 0  # never reached the candidate set
    assert violations == []


def test_edge_skipped_dir_prefix_build_dash(tmp_path: Path, gate) -> None:
    """Directory-name prefixes (`build-`, `build_`, `.cmake-`) are
    dropped — `build-arm/`, `build-host/` etc. are CMake out-of-source
    trees full of generated CMakeFiles.txt that would mask real drift."""
    ba = tmp_path / "build-arm" / "_deps"
    ba.mkdir(parents=True)
    (ba / "generated.cmake").write_text(
        "include(data/rockets/x)\n",
        encoding="utf-8",
    )
    violations, scanned, _ = gate.find_violations(tmp_path, {}, {})
    assert scanned == 0


def test_edge_empty_tree_no_violations(tmp_path: Path, gate) -> None:
    """An empty tmp_path produces zero violations + zero scanned files."""
    violations, scanned, skipped = gate.find_violations(tmp_path, {}, {})
    assert violations == []
    assert scanned == 0
    assert skipped == 0


def test_edge_parse_extra_allowlist_file(tmp_path: Path, gate) -> None:
    """`_parse_extra_allowlist` reads the `--allowlist=...` text file:
    one entry per line; trailing `/` means dir prefix; `#` starts a
    comment."""
    al = tmp_path / "extra.txt"
    al.write_text(
        "# my notes\n"
        "tools/legacy_tool.py  # historical exemption\n"
        "docs/old/  # whole docs dir\n",
        encoding="utf-8",
    )
    extra = gate._parse_extra_allowlist(al)
    assert "tools/legacy_tool.py" in extra
    assert "docs/old/" in extra
    assert "historical exemption" in extra["tools/legacy_tool.py"]


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_check_mode_returns_int() -> None:
    """The CLI MUST exit 0 (no drift) or 1 (drift detected) in --check
    mode. Anything else (2, crash) is a regression."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode in (0, 1), (
        f"check_rocket_ssot crashed:\n"
        f"--- STDERR ---\n{result.stderr[-2000:]}"
    )


def test_smoke_live_repo_default_mode_runs() -> None:
    """Default mode (no `--check`) reports violations but does NOT
    exit non-zero — only `--check` is the strict CI mode."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode == 0
