# SPDX-License-Identifier: Apache-2.0
"""Mock-HAL flight-exclusion contract (J-AUDIT-GREEN, 2026-07-04).

Founding audit finding: ``mock/mock_hal_factory.cpp`` was compiled
UNCONDITIONALLY into ``jihad_hal`` and ``hal_factory.cpp``'s default branch
silently degraded to ``create_mock_hal()`` — a cross-compiled flight binary
could fly on mock sensors without any gate noticing (Rule #6 / Rule #13 /
MOCK_DEBT charter violation).

The fix is structural, and the LINKER is the runtime gate: in a cross build
the mock TUs are not compiled at all, so any flight-path reference to
``create_mock_hal()`` fails loud with an undefined-symbol error. These
checks pin the three legs of that structure so a refactor cannot silently
restore the old behaviour.
"""
from __future__ import annotations

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CMAKE = _REPO_ROOT / "embedded" / "CMakeLists.txt"
_FACTORY = _REPO_ROOT / "embedded" / "hal" / "hal_factory.cpp"


def test_mock_sources_are_gated_behind_jihad_hal_mock() -> None:
    """The mock TUs must be appended only inside if(JIHAD_HAL_MOCK)."""
    text = _CMAKE.read_text(encoding="utf-8")
    gated = re.search(
        r"if\(JIHAD_HAL_MOCK\)\s*\n\s*list\(APPEND JIHAD_HAL_SOURCES\s*\n"
        r"\s*mock/mock_hal_factory\.cpp\s*\n"
        r"\s*mock/mock_hal_registrations\.cpp\)",
        text,
    )
    assert gated, (
        "embedded/CMakeLists.txt: mock/mock_hal_factory.cpp must be gated "
        "behind if(JIHAD_HAL_MOCK) — unconditional compilation lets flight "
        "binaries silently link mock sensors."
    )
    # And they must not ALSO appear in the unconditional base list.
    base = re.search(
        r"set\(JIHAD_HAL_SOURCES\s*\n(.*?)\)", text, re.S)
    assert base and "mock/" not in base.group(1), (
        "mock TUs leaked back into the unconditional JIHAD_HAL_SOURCES list."
    )


def test_cross_compile_forces_mock_off() -> None:
    """CMAKE_CROSSCOMPILING ⇒ JIHAD_HAL_MOCK defaults OFF and ON is FATAL."""
    text = _CMAKE.read_text(encoding="utf-8")
    assert re.search(
        r"if\(CMAKE_CROSSCOMPILING\)\s*\n\s*option\(JIHAD_HAL_MOCK.*OFF\)",
        text,
    ), "cross builds must default JIHAD_HAL_MOCK to OFF"
    assert re.search(
        r"if\(CMAKE_CROSSCOMPILING AND JIHAD_HAL_MOCK\)\s*\n\s*message\(FATAL_ERROR",
        text,
    ), "JIHAD_HAL_MOCK=ON in a cross build must be a hard configure error"


def test_hal_factory_mock_branch_is_compiled_out() -> None:
    """Both the MOCK case and the graceful-degradation default must live
    behind #ifdef JIHAD_HAL_MOCK; the flight default returns an all-null
    bundle (consumers null-check → DEVICE_ABSENT at init, Rule #13)."""
    text = _FACTORY.read_text(encoding="utf-8")
    assert text.count("#ifdef JIHAD_HAL_MOCK") >= 2, (
        "hal_factory.cpp: the PlatformId::MOCK case AND the mock fallback "
        "default must both be guarded by #ifdef JIHAD_HAL_MOCK"
    )
    # The unguarded (flight) default path must NOT call create_mock_hal.
    flight_default = text.split("#else", 1)[-1]
    assert "create_mock_hal" not in flight_default.split("#endif", 1)[0], (
        "flight default branch still calls create_mock_hal()"
    )
