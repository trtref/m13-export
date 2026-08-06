"""Unit tests for ``tools/check_arm_canary.sh`` (J-R7.3.4b ARM cross-compile gate).

Rule #59 compliance — every CI gate must have its own tests. The full gate
requires arm-none-eabi-g++, but the drift class that broke it (J-AUDIT-GREEN
2026-07-04: hand-maintained 82-TU list rotted — src/fdir/* deleted, dare.cpp
split, ~60 TUs added — and the canary died at TU 31 unnoticed) is testable
without the toolchain via the ``--list`` derivation mode + script-text
invariants:

  1.  --list derives ≥ 100 TUs from CMakeLists.txt (parse not broken)
  2.  every derived TU exists on disk (no stale paths — the founding failure)
  3.  every derived TU carries a flight CATEGORY tag (Rule #6)
  4.  dare boundary: both kernel and throwing wrapper out (Rule #6)
  5.  Generic-profile exclusions honoured (posix_clock / bridge_daemon /
      fleet CSV loaders / parameters store — host-only I/O)
  6.  all 4 FP determinism flags present in the script (Rule #20)
  7.  derived list ⊆ the CMake jihad_core_flight block (no phantom TUs)
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "check_arm_canary.sh"
CORE = ROOT / "core_cpp"
CMAKELISTS = CORE / "CMakeLists.txt"


@pytest.fixture(scope="module")
def derived_sources() -> list[str]:
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--list"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def test_list_mode_derives_at_least_100_tus(derived_sources: list[str]) -> None:
    assert len(derived_sources) >= 100, (
        f"--list derived only {len(derived_sources)} TUs — the "
        "add_library(jihad_core_flight ...) parse in derive_sources() is broken"
    )


def test_every_derived_tu_exists_on_disk(derived_sources: list[str]) -> None:
    missing = [src for src in derived_sources if not (CORE / src).is_file()]
    assert not missing, (
        "canary lists TUs that do not exist (the founding drift failure — "
        f"src/fdir/sensor_health.cpp class): {missing}"
    )


def test_every_derived_tu_has_flight_category_tag(
    derived_sources: list[str],
) -> None:
    bad: list[tuple[str, str]] = []
    for src in derived_sources:
        head = "\n".join(
            (CORE / src).read_text(encoding="utf-8").splitlines()[:40]
        )
        m = re.search(r"CATEGORY: *([a-z_]+)", head)
        tag = m.group(1) if m else "none"
        if tag not in ("flight_essential", "flight_optional"):
            bad.append((src, tag))
    assert not bad, f"flight TUs without flight CATEGORY tag (Rule #6): {bad}"


def test_dare_split_boundary(derived_sources: list[str]) -> None:
    assert "src/math/dare_kernel.cpp" not in derived_sources, (
        "noexcept DARE is still offline synthesis and must remain design_only"
    )
    assert "src/math/dare_throwing.cpp" not in derived_sources, (
        "throwing DARE wrapper is design_only (jihad_core_design) — "
        "must never enter the flight canary (J-R7.3.4b)"
    )
    assert "src/math/dare.cpp" not in derived_sources, (
        "dare.cpp was split 2026-06-02 — a reference to it means the "
        "derivation regressed to a stale hardcoded list"
    )


def test_generic_profile_exclusions(derived_sources: list[str]) -> None:
    host_only = [
        "src/rt/posix_clock.cpp",
        "src/rt/posix_scheduler.cpp",
        "src/bridge/bridge_daemon.cpp",
        "src/parameters/store.cpp",
        "src/fleet/csv_table.cpp",
        "src/fleet/rocket_properties.cpp",
    ]
    leaked = [src for src in host_only if src in derived_sources]
    assert not leaked, (
        "host-only TUs (POSIX / <filesystem> / <fstream>) leaked into the "
        f"bare-metal canary list: {leaked}"
    )


def test_all_four_fp_determinism_flags_present() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    for flag in (
        "-ffp-contract=off",
        "-fno-fast-math",
        "-fno-associative-math",
        "-frounding-math",
    ):
        assert flag in text, (
            f"FP determinism flag {flag} missing from the canary flags "
            "(Rule #20 / AGENTS.md §2 — all 4 are mandatory)"
        )


def test_derived_list_is_subset_of_cmake_block(
    derived_sources: list[str],
) -> None:
    cmake_text = CMAKELISTS.read_text(encoding="utf-8")
    m = re.search(
        r"add_library\(jihad_core_flight STATIC(.*?)^\)",
        cmake_text,
        re.DOTALL | re.MULTILINE,
    )
    assert m, "jihad_core_flight block not found in CMakeLists.txt"
    block_paths = set(re.findall(r"src/[A-Za-z_0-9/]+\.cpp", m.group(1)))
    phantom = [src for src in derived_sources if src not in block_paths]
    assert not phantom, f"canary lists TUs absent from CMake: {phantom}"
