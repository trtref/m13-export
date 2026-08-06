# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_closed_enum_policy.py`` (Rule #24).

The gate scans every ``.hpp`` under the scoped directories
(``core_cpp/include/jihad/{nav,gnc,dynamics,estimator,fdir,control,
safety,mission,rt,command,parameters,bridge,design,sim,math,tuning,
template}``) for ``enum class`` declarations and requires a
``// CLOSED-ENUM`` policy comment within the LOOKBACK_LINES window
above each declaration.

These 9 tests pin every branch the gate enforces. The fixture
materialises a fake header tree inside ``tmp_path`` and invokes
``_scan_repo(tmp_path)`` directly — no cwd dance, matches the
``check_deprecation_lane.py`` and ``check_approximation_contract.py``
calling conventions.

@req Rule #24 (Extensibility — Open-Closed + closed-enum policy)
@req J-R7.13.4 (CLOSED-ENUM CI gate)
@req Rule #11 (Session Closure Discipline — gates cannot silently regress)
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str) -> Any:
    """Import a ``tools/<name>.py`` module by file path."""
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_closed_enum_policy")


# ───────────────────────────────────────────────────────────────────────
# Fixture helpers
# ───────────────────────────────────────────────────────────────────────
def _make_repo(tmp_path: Path, *, scoped_dir: str = "core_cpp/include/jihad/gnc") -> Path:
    """Create the directory matching one of the gate's SCOPED_DIRS."""
    full = tmp_path / scoped_dir
    full.mkdir(parents=True, exist_ok=True)
    return full


def _write_hpp(parent: Path, name: str, body: str) -> Path:
    p = parent / name
    p.write_text(body, encoding="utf-8")
    return p


# ───────────────────────────────────────────────────────────────────────
# 1. Vacuous pass
# ───────────────────────────────────────────────────────────────────────
def test_vacuous_pass_when_no_scoped_dirs(tmp_path: Path) -> None:
    """Empty repo (no scoped directories) ⇒ scan returns []."""
    enums = gate._scan_repo(tmp_path)
    assert enums == []


# ───────────────────────────────────────────────────────────────────────
# 2. Annotated enum
# ───────────────────────────────────────────────────────────────────────
def test_pass_when_closed_enum_directly_above(tmp_path: Path) -> None:
    """CLOSED-ENUM comment on the line immediately above the enum class."""
    d = _make_repo(tmp_path)
    _write_hpp(d, "foo.hpp", (
        "// CLOSED-ENUM (Rule #24): adding Foo requires...\n"
        "enum class Foo { A, B };\n"
    ))
    enums = gate._scan_repo(tmp_path)
    assert len(enums) == 1
    assert enums[0].name == "Foo"
    assert enums[0].has_policy is True


# ───────────────────────────────────────────────────────────────────────
# 3. Missing CLOSED-ENUM
# ───────────────────────────────────────────────────────────────────────
def test_fail_when_enum_lacks_closed_enum_comment(tmp_path: Path) -> None:
    """Enum class with no policy comment in the lookback window ⇒ flagged."""
    d = _make_repo(tmp_path)
    _write_hpp(d, "bar.hpp", (
        "// Just a regular comment with no policy token.\n"
        "enum class Bar { X, Y };\n"
    ))
    enums = gate._scan_repo(tmp_path)
    assert len(enums) == 1
    assert enums[0].name == "Bar"
    assert enums[0].has_policy is False


# ───────────────────────────────────────────────────────────────────────
# 4. CLOSED-ENUM at the boundary of LOOKBACK_LINES (inside window)
# ───────────────────────────────────────────────────────────────────────
def test_pass_when_closed_enum_at_lookback_boundary(tmp_path: Path) -> None:
    """CLOSED-ENUM exactly LOOKBACK_LINES above is inside the window.

    Window is ``lines[idx - LOOKBACK_LINES : idx]`` so the comment at the
    very first index of the window is still detected.
    """
    d = _make_repo(tmp_path)
    pad = ["// filler\n"] * (gate.LOOKBACK_LINES - 1)
    body = (
        "// CLOSED-ENUM (Rule #24): boundary case\n"
        + "".join(pad)
        + "enum class Boundary { A };\n"
    )
    _write_hpp(d, "boundary.hpp", body)
    enums = gate._scan_repo(tmp_path)
    assert len(enums) == 1
    assert enums[0].has_policy is True, (
        "CLOSED-ENUM at exact LOOKBACK_LINES distance must be detected"
    )


# ───────────────────────────────────────────────────────────────────────
# 5. CLOSED-ENUM just outside LOOKBACK_LINES
# ───────────────────────────────────────────────────────────────────────
def test_fail_when_closed_enum_one_line_past_boundary(tmp_path: Path) -> None:
    """CLOSED-ENUM at LOOKBACK_LINES + 1 lines above is outside the window."""
    d = _make_repo(tmp_path)
    pad = ["// filler\n"] * gate.LOOKBACK_LINES
    body = (
        "// CLOSED-ENUM (Rule #24): one line too far\n"
        + "".join(pad)
        + "enum class TooFar { A };\n"
    )
    _write_hpp(d, "toofar.hpp", body)
    enums = gate._scan_repo(tmp_path)
    assert len(enums) == 1
    assert enums[0].has_policy is False, (
        "CLOSED-ENUM at LOOKBACK_LINES+1 must be considered missing"
    )


# ───────────────────────────────────────────────────────────────────────
# 6. Multiple enums in one file are checked independently
# ───────────────────────────────────────────────────────────────────────
def test_multiple_enums_per_file_checked_independently(tmp_path: Path) -> None:
    """File with two enums: one annotated, one not — gate flags only the gap.

    Padding between A and B is wider than ``LOOKBACK_LINES`` so the gate
    cannot mis-attribute A's CLOSED-ENUM to B.
    """
    d = _make_repo(tmp_path)
    filler = "\n".join(["// padding line " + str(i) for i in range(gate.LOOKBACK_LINES + 5)])
    body = (
        "// CLOSED-ENUM (Rule #24): A is closed.\n"
        "enum class A { x, y };\n"
        "\n"
        + filler
        + "\n// No policy here for the second enum.\n"
        "enum class B { z };\n"
    )
    _write_hpp(d, "mixed.hpp", body)
    enums = gate._scan_repo(tmp_path)
    by_name = {e.name: e for e in enums}
    assert by_name["A"].has_policy is True
    assert by_name["B"].has_policy is False


# ───────────────────────────────────────────────────────────────────────
# 7. Out-of-scope directories are ignored
# ───────────────────────────────────────────────────────────────────────
def test_out_of_scope_directory_ignored(tmp_path: Path) -> None:
    """An enum under ``core_cpp/include/jihad/common`` is NOT in scope."""
    out_of_scope = tmp_path / "core_cpp/include/jihad/common"
    out_of_scope.mkdir(parents=True, exist_ok=True)
    _write_hpp(out_of_scope, "skip.hpp", (
        "enum class ShouldBeSkipped { A };\n"
    ))
    enums = gate._scan_repo(tmp_path)
    assert enums == [], "common/ is not in SCOPED_DIRS — must be skipped"


# ───────────────────────────────────────────────────────────────────────
# 8. CLI exit codes (--strict)
# ───────────────────────────────────────────────────────────────────────
def test_cli_strict_exits_nonzero_when_missing(tmp_path: Path) -> None:
    """``--strict`` returns exit 1 when ≥ 1 enum lacks policy comment."""
    d = _make_repo(tmp_path)
    _write_hpp(d, "missing.hpp", "enum class Missing { A };\n")
    cmd = [
        sys.executable,
        str(_TOOLS / "check_closed_enum_policy.py"),
        "--strict",
        "--repo-root", str(tmp_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 1, (
        f"Expected exit 1 in --strict, got {result.returncode}\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )


def test_cli_report_exits_zero_even_when_missing(tmp_path: Path) -> None:
    """``--report`` always returns exit 0 (audit mode, no fail)."""
    d = _make_repo(tmp_path)
    _write_hpp(d, "missing.hpp", "enum class Missing { A };\n")
    cmd = [
        sys.executable,
        str(_TOOLS / "check_closed_enum_policy.py"),
        "--report",
        "--repo-root", str(tmp_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 0, (
        f"--report must always exit 0 even with missing enums; "
        f"got {result.returncode}\nstdout: {result.stdout}"
    )


# ───────────────────────────────────────────────────────────────────────
# 9. The live repo passes the strict gate
# ───────────────────────────────────────────────────────────────────────
def test_live_repo_passes_strict_mode() -> None:
    """Regression test: the live repo must satisfy ``--strict`` going forward.

    This is the cohesion check that completes Rule #24 enforcement —
    the 115 annotations applied in the 2026-06-02 sweep ("تحقق واصلح
    بشكل كامل") must remain in place, and every future enum must add
    its own CLOSED-ENUM comment in the same commit.
    """
    enums = gate._scan_repo(_REPO_ROOT)
    missing = [e for e in enums if not e.has_policy]
    assert missing == [], (
        f"Rule #24 regression: {len(missing)} enum(s) lack CLOSED-ENUM "
        f"policy in the live repo. Add the comment within "
        f"{gate.LOOKBACK_LINES} lines above the declaration. Offenders:\n"
        + "\n".join(
            f"  {e.file.relative_to(_REPO_ROOT)}:{e.line}  {e.name}"
            for e in missing
        )
    )
