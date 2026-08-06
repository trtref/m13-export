#!/usr/bin/env python3
"""R3.15.7 — BSP ↔ MDB consistency CI gate (SR-MDB-008).

Every non-peripheral slot key in every ``embedded/boards/*/default.bsp``
file MUST match a component id declared in ``MDB.yaml`` ``components:``.
This eliminates the parallel-source-of-truth problem: BSPs only describe
*which* driver populates a slot — the slot identity itself lives in MDB.

What this test does **not** do:
  * It does not validate the driver name itself (that's
    ``test_board_manifests.py``'s job).
  * It does not assert that all MDB components appear in every BSP —
    boards are allowed to leave a slot ``absent`` or ``forbidden``.

Peripheral keys (low-level MCU resources like ``spi``, ``gpio``, ``timer``,
``watchdog``, ``can_bus``, ``serial``, ``adc``, ``motor_esc``) are skipped:
they are board-internal plumbing, not flight components.

@req SR-MDB-008
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Set, Tuple

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.mdb import COMPONENTS  # noqa: E402

BOARDS_ROOT = ROOT / "embedded" / "boards"

# Internal MCU peripherals + future-reserved slots that legitimately
# exist in BSPs but are NOT first-class flight components (no MDB id
# expected). Keep this list small and reviewed.
PERIPHERAL_KEYS: Set[str] = {
    # Low-level MCU resources
    "spi", "i2c", "gpio", "adc", "timer", "watchdog",
    "can_bus", "serial",
    # Wired transport PHY (e.g. LAN8742 on badr3-h753) — board-internal
    # plumbing / debug link, not a first-class flight component (no MDB id).
    "ethernet",
    # Future propulsion ESC slot — currently "absent", will become
    # a real component in R2.4.x.
    "motor_esc",
}


def _discover_bsps() -> List[Path]:
    """Find every default.bsp under embedded/boards/."""
    if not BOARDS_ROOT.is_dir():
        return []
    return sorted(BOARDS_ROOT.glob("*/default.bsp"))


def _load_bsp_drivers(path: Path) -> dict:
    """Load a BSP and return its drivers section (or empty dict)."""
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    drivers = data.get("drivers") or {}
    if not isinstance(drivers, dict):
        return {}
    return drivers


# Discover at collection time so pytest emits one test per (board, slot)
# pair — failure messages name the offender directly.
_BSP_PATHS = _discover_bsps()


def _bsp_test_ids() -> List[Tuple[Path, str]]:
    out: List[Tuple[Path, str]] = []
    for path in _BSP_PATHS:
        drivers = _load_bsp_drivers(path)
        for slot in drivers.keys():
            if slot in PERIPHERAL_KEYS:
                continue
            out.append((path, slot))
    return out


_TEST_IDS = _bsp_test_ids()


@pytest.mark.skipif(not _BSP_PATHS, reason="no embedded/boards/*/default.bsp files")
def test_at_least_one_bsp_present() -> None:
    """Sanity: the gate is meaningful only if at least one BSP exists."""
    assert _BSP_PATHS, "Expected at least one embedded/boards/*/default.bsp"


@pytest.mark.parametrize(
    ("bsp_path", "slot"),
    _TEST_IDS,
    ids=[f"{p.parent.name}::{slot}" for p, slot in _TEST_IDS],
)
def test_bsp_slot_matches_mdb_component(bsp_path: Path, slot: str) -> None:
    """Every non-peripheral slot in a BSP must map to an MDB component."""
    assert slot in COMPONENTS, (
        f"BSP {bsp_path.relative_to(ROOT)} declares slot {slot!r} "
        f"but no matching component is defined in docs/system/MDB.yaml. "
        f"Either add it to MDB components or list it in PERIPHERAL_KEYS "
        f"if it is a low-level MCU resource."
    )


@pytest.mark.parametrize("bsp_path", _BSP_PATHS, ids=lambda p: p.parent.name)
def test_bsp_uses_only_known_keys(bsp_path: Path) -> None:
    """Defensive: every key in the BSP is either a peripheral or in MDB.

    Same constraint as the parametrized test above, but this version
    fails *once per BSP* with the full set of orphan slots, which is
    easier to read when reviewing a new board.
    """
    drivers = _load_bsp_drivers(bsp_path)
    orphans = [
        slot for slot in drivers.keys()
        if slot not in PERIPHERAL_KEYS and slot not in COMPONENTS
    ]
    assert not orphans, (
        f"BSP {bsp_path.relative_to(ROOT)} has slots that are neither "
        f"MDB components nor declared peripherals: {orphans}"
    )
