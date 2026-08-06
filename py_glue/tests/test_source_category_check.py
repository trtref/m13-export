"""R7.3.4.X — Source category enforcement tool is functional + comprehensive.

Six properties this test suite enforces on
``tools/source_category_check.py`` (the AGENTS.md Rule #6 gate):

  1. **Parser correctness** — the header parser recognises every legal
     ``// CATEGORY:`` form (different whitespace patterns) and rejects
     malformed tokens with a distinct ``invalid_token`` field.

  2. **Discovery determinism** — repeated scans return the same files
     in the same order (sorted by repo-relative POSIX path).

  3. **Missing-file detection** — synthetic source trees with mixed
     coverage produce the expected ``ScanResult.missing`` / ``.invalid``
     / ``.valid`` partition.

  4. **CLI ``--check`` mode** — exits 0 on a clean tree, 1 on missing
     or invalid headers; the error message names every offending path.

  5. **CLI ``--report`` mode** — emits a JSON document conforming to
     schema v1 (``schema_version``, ``scan_root``, ``total``,
     ``by_category``, ``files``). Counts match per-record outcomes.

  6. **CLI ``--missing`` mode** — emits exactly the missing-file paths,
     one per line, in deterministic order.

The suite uses an isolated ``tmp_path`` tree for behaviour tests so
the real ``core_cpp/src/`` content (which is incrementally being
migrated) cannot mask a parser regression. A single soft sanity test
also runs the tool against the real tree to guarantee the script
executes without crashing — but does **not** require zero missing
files, since the migration is multi-session by design.

@req SR-RULE6-001
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "source_category_check.py"


# ---------------------------------------------------------------------------
# Module loading — import the tool by file path without going through
# the ``tools.`` package (which doesn't exist) or polluting sys.path
# for the rest of the suite.
# ---------------------------------------------------------------------------
def _load_tool_module():
    module_name = "source_category_check_under_test"
    spec = importlib.util.spec_from_file_location(module_name, TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses look up cls.__module__ in sys.modules during decoration
    # (Python 3.10+). Register the module before exec_module so the
    # @dataclass calls in source_category_check.py can resolve themselves.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool_module()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )


def _make_cpp(path: Path, header_lines: list[str], body: str = "// body\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header_lines) + "\n" + body, encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Parser correctness
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "line, expected",
    [
        ("// CATEGORY: flight_essential", "flight_essential"),
        ("//CATEGORY: flight_essential", "flight_essential"),
        ("//  CATEGORY:  flight_essential  ", "flight_essential"),
        ("// CATEGORY:flight_optional", "flight_optional"),
        ("    // CATEGORY: design_only", "design_only"),
        ("// category: flight_essential", "flight_essential"),  # case-insensitive marker
    ],
)
def test_parser_accepts_legal_headers(line: str, expected: str) -> None:
    """Header parser handles the documented whitespace variants."""
    category, invalid, line_no = tool.parse_category_header(line + "\n")
    assert category == expected, f"line={line!r} → category={category!r}"
    assert invalid is None
    assert line_no == 1


def test_parser_rejects_invalid_token() -> None:
    """Unknown labels surface as ``invalid_token``, not as ``None``."""
    category, invalid, line_no = tool.parse_category_header(
        "// CATEGORY: flight_misc\n"
    )
    assert category is None
    assert invalid == "flight_misc"
    assert line_no == 1


def test_parser_ignores_unrelated_comments() -> None:
    """A normal // comment without ``CATEGORY:`` is not a header."""
    text = "// jihad/foo.cpp — bar.\n#include \"x.hpp\"\n"
    category, invalid, line_no = tool.parse_category_header(text)
    assert category is None
    assert invalid is None
    assert line_no is None


def test_parser_only_scans_top_of_file() -> None:
    """A CATEGORY marker buried below MAX_HEADER_LINES is NOT a contract."""
    padding = "\n".join(f"// pad {i}" for i in range(tool.MAX_HEADER_LINES + 5))
    text = padding + "\n// CATEGORY: flight_essential\n"
    category, invalid, line_no = tool.parse_category_header(text)
    assert category is None, "deep-in-file header should be ignored"
    assert invalid is None
    assert line_no is None


def test_parser_finds_first_header_when_two_present() -> None:
    """If two CATEGORY lines exist in the header, the first one wins."""
    text = (
        "// SPDX\n"
        "// CATEGORY: flight_essential\n"
        "// CATEGORY: design_only\n"
        "#include\n"
    )
    category, invalid, line_no = tool.parse_category_header(text)
    assert category == "flight_essential"
    assert invalid is None
    assert line_no == 2


# ---------------------------------------------------------------------------
# 2. Discovery determinism
# ---------------------------------------------------------------------------
def test_discover_sources_is_sorted(tmp_path: Path) -> None:
    """Two scans of the same tree return identical, sorted file lists."""
    (tmp_path / "z" / "z.cpp").parent.mkdir(parents=True)
    (tmp_path / "z" / "z.cpp").write_text("// CATEGORY: design_only\n")
    (tmp_path / "a" / "a.cpp").parent.mkdir(parents=True)
    (tmp_path / "a" / "a.cpp").write_text("// CATEGORY: flight_essential\n")
    (tmp_path / "m.cpp").write_text("// CATEGORY: flight_optional\n")

    first = tool.discover_sources(tmp_path)
    second = tool.discover_sources(tmp_path)
    assert first == second
    # POSIX-sorted: a/a.cpp < m.cpp < z/z.cpp
    relatives = [p.relative_to(tmp_path).as_posix() for p in first]
    assert relatives == ["a/a.cpp", "m.cpp", "z/z.cpp"]


def test_discover_sources_returns_empty_for_missing_root(tmp_path: Path) -> None:
    assert tool.discover_sources(tmp_path / "does-not-exist") == []


# ---------------------------------------------------------------------------
# 3. Missing-file detection on a synthetic tree
# ---------------------------------------------------------------------------
def test_scan_tree_partitions_valid_missing_invalid(tmp_path: Path) -> None:
    """A mixed tree produces a clean valid/missing/invalid partition."""
    _make_cpp(tmp_path / "ok_essential.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(tmp_path / "ok_optional.cpp", ["// CATEGORY: flight_optional"])
    _make_cpp(tmp_path / "ok_design.cpp", ["// CATEGORY: design_only"])
    _make_cpp(tmp_path / "missing.cpp", ["// SPDX", "// jihad/foo.cpp"])
    _make_cpp(tmp_path / "invalid.cpp", ["// CATEGORY: flight_legacy"])

    result = tool.scan_tree(tmp_path)
    assert result.total == 5
    assert {r.path.name for r in result.valid} == {
        "ok_essential.cpp",
        "ok_optional.cpp",
        "ok_design.cpp",
    }
    assert {r.path.name for r in result.missing} == {"missing.cpp"}
    assert {r.path.name for r in result.invalid} == {"invalid.cpp"}
    invalid_record = next(r for r in result.invalid)
    assert invalid_record.invalid_token == "flight_legacy"


# ---------------------------------------------------------------------------
# 4. CLI --check
# ---------------------------------------------------------------------------
def test_cli_check_passes_on_clean_tree(tmp_path: Path) -> None:
    _make_cpp(tmp_path / "a.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(tmp_path / "b.cpp", ["// CATEGORY: design_only"])
    result = _run_cli("--check", "--scan-root", str(tmp_path))
    assert result.returncode == 0, result.stderr
    # Wording changed in J-INSP-FIX-2026-06-06 from "source(s)" to "file(s)"
    # when the gate was extended to cover headers (Rule #22) as well as
    # sources (Rule #6). The wording is the user-facing surface of the
    # broader scope.
    assert "All 2 file(s)" in result.stdout


def test_cli_check_fails_on_missing(tmp_path: Path) -> None:
    _make_cpp(tmp_path / "ok.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(tmp_path / "bad.cpp", ["// SPDX"])
    result = _run_cli("--check", "--scan-root", str(tmp_path))
    assert result.returncode == 1
    assert "bad.cpp" in result.stderr
    assert "ok.cpp" not in result.stderr  # only offenders printed


def test_cli_check_fails_on_invalid_token(tmp_path: Path) -> None:
    _make_cpp(tmp_path / "bad.cpp", ["// CATEGORY: flight_misc"])
    result = _run_cli("--check", "--scan-root", str(tmp_path))
    assert result.returncode == 1
    assert "flight_misc" in result.stderr
    assert "unknown token" in result.stderr


def test_cli_check_fails_on_missing_scan_root(tmp_path: Path) -> None:
    result = _run_cli("--check", "--scan-root", str(tmp_path / "ghost"))
    assert result.returncode == 1
    assert "does not exist" in result.stderr


# ---------------------------------------------------------------------------
# 5. CLI --report (JSON schema v1)
# ---------------------------------------------------------------------------
def test_cli_report_emits_schema_v1_payload(tmp_path: Path) -> None:
    _make_cpp(tmp_path / "a.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(tmp_path / "b.cpp", ["// CATEGORY: flight_optional"])
    _make_cpp(tmp_path / "c.cpp", ["// CATEGORY: design_only"])
    _make_cpp(tmp_path / "d.cpp", ["// SPDX"])
    _make_cpp(tmp_path / "e.cpp", ["// CATEGORY: flight_misc"])

    result = _run_cli("--report", "--scan-root", str(tmp_path))
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)

    assert payload["schema_version"] == 1
    assert payload["total"] == 5
    assert payload["by_category"]["flight_essential"] == 1
    assert payload["by_category"]["flight_optional"] == 1
    assert payload["by_category"]["design_only"] == 1
    assert payload["by_category"]["missing"] == 1
    assert payload["by_category"]["invalid"] == 1
    # Counts must reconcile with the files list.
    assert len(payload["files"]) == 5
    counted = sum(payload["by_category"].values())
    assert counted == payload["total"]


def test_cli_report_writes_to_output_path(tmp_path: Path) -> None:
    _make_cpp(tmp_path / "a.cpp", ["// CATEGORY: flight_essential"])
    out_file = tmp_path / "report.json"
    result = _run_cli(
        "--report",
        "--scan-root",
        str(tmp_path),
        "--output",
        str(out_file),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""  # JSON went to file, not stdout
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["total"] == 1


# ---------------------------------------------------------------------------
# 6. CLI --missing
# ---------------------------------------------------------------------------
def test_cli_missing_lists_only_missing_paths(tmp_path: Path) -> None:
    _make_cpp(tmp_path / "tagged.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(tmp_path / "untagged_a.cpp", ["// SPDX"])
    _make_cpp(tmp_path / "untagged_b.cpp", ["// SPDX"])
    _make_cpp(tmp_path / "invalid.cpp", ["// CATEGORY: bogus"])

    result = _run_cli("--missing", "--scan-root", str(tmp_path))
    assert result.returncode == 0, result.stderr
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    # Only the two truly-missing files; invalid tokens are NOT listed
    # under --missing (they are surfaced by --check / --report).
    assert all("untagged" in line for line in lines)
    assert len(lines) == 2
    # Deterministic: sorted POSIX paths.
    assert lines == sorted(lines)


# ---------------------------------------------------------------------------
# 7. CLI usage hardening
# ---------------------------------------------------------------------------
def test_cli_requires_mode_flag() -> None:
    """No mode flag → argparse error (exit code 2)."""
    result = _run_cli("--scan-root", str(REPO_ROOT / "core_cpp" / "src"))
    assert result.returncode == 2
    assert "one of the arguments" in result.stderr


def test_cli_rejects_two_mode_flags() -> None:
    """``--check`` and ``--report`` together → argparse error."""
    result = _run_cli("--check", "--report")
    assert result.returncode == 2
    assert "not allowed with argument" in result.stderr


# ---------------------------------------------------------------------------
# 8. Smoke test against the real tree
# ---------------------------------------------------------------------------
def test_real_tree_scan_does_not_crash() -> None:
    """The tool must execute against the real repo without crashing.

    This is intentionally NOT a strict ``--check`` gate yet: the
    migration to ``// CATEGORY:`` headers is incremental across
    R7.3.4.X (this session) + R7.3.4b (full split) + future sessions.
    Once every source carries a category, the assertion below flips
    to ``returncode == 0``.
    """
    result = _run_cli("--report")
    assert result.returncode == 0, (
        f"--report against real tree crashed:\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    payload = json.loads(result.stdout)
    assert payload["schema_version"] == 1
    # scan_root in the JSON is the FIRST anchor; the gate now scans two
    # anchors by default (core_cpp/src + core_cpp/include/jihad) so the
    # total file count includes both. See the J-INSP-FIX-2026-06-06
    # closure of Rule #61 (universal scope discipline).
    assert payload["scan_root"] == "core_cpp/src"
    assert payload["total"] >= 1, "expected at least one source/header"


def test_real_tree_categorised_files_are_legal() -> None:
    """Files already migrated must declare one of the three legal labels."""
    result = _run_cli("--report")
    payload = json.loads(result.stdout)
    for entry in payload["files"]:
        if entry["category"] is None:
            continue
        assert entry["category"] in tool.VALID_CATEGORIES, (
            f"{entry['path']} carries unknown category {entry['category']!r}"
        )


# ---------------------------------------------------------------------------
# 9. Header anchor support — J-INSP-FIX-2026-06-06 (Rule #61 closure)
# ---------------------------------------------------------------------------
# These tests pin the AGENTS.md Rule #6 (sources) + Rule #22 (headers)
# scope expansion: the gate must now also enforce CATEGORY on .hpp/.h
# files under any anchor whose POSIX path contains "/include/". The
# 2026-06-06 deep inspection of core_cpp/include/jihad surfaced this
# gap (170/257 headers had no CATEGORY tag because the gate only
# scanned .cpp).
def test_header_anchor_scans_hpp_and_h_files(tmp_path: Path) -> None:
    """An anchor whose path contains ``/include/`` scans .hpp + .h."""
    include_root = tmp_path / "include"
    _make_cpp(include_root / "foo.hpp", ["// CATEGORY: flight_essential"], body="")
    _make_cpp(include_root / "bar.h", ["// CATEGORY: design_only"], body="")
    # An unrelated .cpp under the same include root MUST be ignored —
    # the anchor's extension discriminator is path-based.
    _make_cpp(include_root / "skip_me.cpp", ["// nothing here"], body="")

    result = tool.scan_tree(include_root)
    paths = {p.name for p in [r.path for r in result.records]}
    assert paths == {"foo.hpp", "bar.h"}
    assert all(r.has_valid_category for r in result.records)


def test_source_anchor_still_scans_only_cpp(tmp_path: Path) -> None:
    """A non-``/include/`` anchor stays .cpp-only (no regression for sources)."""
    src_root = tmp_path / "src"
    _make_cpp(src_root / "a.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(src_root / "ignored.hpp", ["// CATEGORY: design_only"], body="")

    result = tool.scan_tree(src_root)
    paths = {p.name for p in [r.path for r in result.records]}
    assert paths == {"a.cpp"}, (
        ".hpp under a non-include anchor must NOT be scanned "
        "(preserves backward compat for src-only invocations)"
    )


def test_scan_trees_merges_two_anchors_without_duplicates(tmp_path: Path) -> None:
    """``scan_trees`` is the multi-anchor entry-point."""
    src = tmp_path / "src"
    inc = tmp_path / "include"
    _make_cpp(src / "engine.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(inc / "engine.hpp", [], body="// no category here\n")

    result = tool.scan_trees([src, inc])
    rel_names = sorted(p.name for p in [r.path for r in result.records])
    assert rel_names == ["engine.cpp", "engine.hpp"]
    # The .hpp is missing — gate must surface it.
    missing_names = {p.name for p in [r.path for r in result.missing]}
    assert missing_names == {"engine.hpp"}


def test_cli_default_scans_both_default_anchors() -> None:
    """No ``--scan-root`` flag → both ``src`` and ``include/jihad`` scanned.

    Confirms the J-INSP-FIX-2026-06-06 closure: the default invocation
    of the gate now covers Rule #22 (headers) by virtue of expanding
    DEFAULT_SCAN_ROOTS to include ``core_cpp/include/jihad``.
    """
    result = _run_cli("--report")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    # The set of seen file paths must include AT LEAST one .hpp and AT
    # LEAST one .cpp — otherwise the multi-anchor merge did not run.
    paths = [entry["path"] for entry in payload["files"]]
    assert any(p.endswith(".cpp") for p in paths), \
        "expected at least one .cpp in default-anchor scan"
    assert any(p.endswith(".hpp") for p in paths), \
        "expected at least one .hpp in default-anchor scan"


def test_cli_supports_repeated_scan_root_flags(tmp_path: Path) -> None:
    """``--scan-root A --scan-root B`` resolves both anchors."""
    src = tmp_path / "src"
    inc = tmp_path / "include"
    _make_cpp(src / "a.cpp", ["// CATEGORY: flight_essential"])
    _make_cpp(inc / "b.hpp", ["// CATEGORY: design_only"], body="")

    result = _run_cli(
        "--check",
        "--scan-root", str(src),
        "--scan-root", str(inc),
    )
    assert result.returncode == 0, result.stderr
    assert "All 2 file(s)" in result.stdout
