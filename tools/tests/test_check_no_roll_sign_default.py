"""Rule #59 — unit tests for `tools/check_no_roll_sign_default.py`.

Test-the-tester for the J-FRG-PRE-P0A-FALLBACK-PURGE grep guard. Two ways
in:
 1. `_scan_file(path)` against tmp files carrying either the banned
    pattern or a clean pattern → exercises the regex directly.
 2. `subprocess.run(["python3", GATE, ...])` monkey-patched to point at
    tmp files → exercises the CLI (exit-1 vs exit-0).

The guard has no CLI arg for target files, so the subprocess test edits
its constants via the module's public attrs (`_TARGET_HEADER`,
`_TARGET_SOURCE`) — cheap, no packaging changes.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_roll_sign_default.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_no_roll_sign_default", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# --- direct regex checks ---------------------------------------------------

_BANNED_HEADER = (
    "namespace jihad::gnc_fused {\n"
    "struct FusedReserveConfig {\n"
    "  jihad::Scalar roll_control_sign_boost = jihad::Scalar{1};\n"
    "  jihad::Scalar roll_control_sign_post_sep = jihad::Scalar{1};\n"
    "};\n"
    "}\n"
)

_BANNED_SETTER = (
    "void FusedReserveConfig::set_roll_control_sign(\n"
    "    jihad::Scalar b, jihad::Scalar p) noexcept {\n"
    "  const auto safe = [](jihad::Scalar s) -> jihad::Scalar {\n"
    "    if (!std::isfinite(s) || s == jihad::Scalar{0}) return jihad::Scalar{1};\n"
    "    return (s > jihad::Scalar{0}) ? jihad::Scalar{1} : jihad::Scalar{-1};\n"
    "  };\n"
    "  roll_control_sign_boost = safe(b);\n"
    "}\n"
)

_CLEAN_HEADER = (
    "namespace jihad::gnc_fused {\n"
    "struct FusedReserveConfig {\n"
    "  std::optional<jihad::Scalar> roll_control_sign_boost;\n"
    "  std::optional<jihad::Scalar> roll_control_sign_post_sep;\n"
    "};\n"
    "}\n"
)

_CLEAN_SETTER = (
    "void FusedReserveConfig::set_roll_control_sign(\n"
    "    jihad::Scalar b, jihad::Scalar p) {\n"
    "  if (!std::isfinite(b) || b == jihad::Scalar{0}) {\n"
    "    throw std::invalid_argument(\"bad boost\");\n"
    "  }\n"
    "  roll_control_sign_boost = (b > jihad::Scalar{0}) ? jihad::Scalar{1}\n"
    "                                                   : jihad::Scalar{-1};\n"
    "}\n"
)


def test_scan_flags_literal_default(tmp_path: Path, gate) -> None:
    f = tmp_path / "bad_hpp.hpp"
    f.write_text(_BANNED_HEADER, encoding="utf-8")
    hits = gate._scan_file(f)
    labels = {h[1] for h in hits}
    assert "field_literal_default" in labels, hits


def test_scan_flags_silent_coerce(tmp_path: Path, gate) -> None:
    f = tmp_path / "bad_cpp.cpp"
    f.write_text(_BANNED_SETTER, encoding="utf-8")
    hits = gate._scan_file(f)
    labels = {h[1] for h in hits}
    assert "silent_coerce_to_plus_one" in labels, hits


def test_scan_clean_header_is_clean(tmp_path: Path, gate) -> None:
    f = tmp_path / "ok_hpp.hpp"
    f.write_text(_CLEAN_HEADER, encoding="utf-8")
    assert gate._scan_file(f) == []


def test_scan_clean_setter_is_clean(tmp_path: Path, gate) -> None:
    f = tmp_path / "ok_cpp.cpp"
    f.write_text(_CLEAN_SETTER, encoding="utf-8")
    assert gate._scan_file(f) == []


# --- subprocess CLI checks -------------------------------------------------


def _run_gate_with_targets(header: Path, source: Path) -> subprocess.CompletedProcess:
    """Run the guard via subprocess, redirecting its constants to tmp paths."""
    # We shim by writing a tiny driver that imports the gate module then
    # overrides _TARGET_HEADER / _TARGET_SOURCE before calling main().
    driver = (
        "import importlib.util, sys, pathlib\n"
        f"spec = importlib.util.spec_from_file_location('g', r'{GATE_PATH}')\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules['g'] = mod\n"
        "spec.loader.exec_module(mod)\n"
        f"mod._TARGET_HEADER = pathlib.Path(r'{header}')\n"
        f"mod._TARGET_SOURCE = pathlib.Path(r'{source}')\n"
        "raise SystemExit(mod.main([]))\n"
    )
    return subprocess.run(
        [sys.executable, "-c", driver],
        capture_output=True, text=True, timeout=30,
    )


def test_subprocess_fails_on_banned_pattern(tmp_path: Path) -> None:
    header = tmp_path / "fused_gnc.hpp"
    header.write_text(_BANNED_HEADER, encoding="utf-8")
    source = tmp_path / "fused_gnc.cpp"
    source.write_text("// clean\n", encoding="utf-8")
    result = _run_gate_with_targets(header, source)
    assert result.returncode == 1, result.stderr
    assert "J-FRG-PRE-P0A-FALLBACK-PURGE" in result.stderr


def test_subprocess_passes_on_clean_files(tmp_path: Path) -> None:
    header = tmp_path / "fused_gnc.hpp"
    header.write_text(_CLEAN_HEADER, encoding="utf-8")
    source = tmp_path / "fused_gnc.cpp"
    source.write_text(_CLEAN_SETTER, encoding="utf-8")
    result = _run_gate_with_targets(header, source)
    assert result.returncode == 0, result.stderr + "\n" + result.stdout
    assert "clean" in result.stdout


def test_subprocess_live_repo_clean() -> None:
    """Smoke: the guard runs green against the actual repo (Rule #59 smoke)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True, text=True, timeout=30, cwd=REPO_ROOT,
    )
    assert result.returncode == 0, result.stderr + "\n" + result.stdout
