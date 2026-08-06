"""Rule #18 + Rule #14 parity gate — STABILIZATION_COMPAT cross-language.

The wizard's `STABILIZATION_COMPAT` table in
`web/src/views/stage1/Page17Aerodynamics.vue:210-227` filters the UI
to hide nonsensical (family, stabilization_mode) pairs (e.g. `spin`
for a cruise missile). The server-side mirror in
`py_glue/m13_py/server/_physics_compat.py::STABILIZATION_COMPAT`
enforces the same rule at the endpoint boundary so a curl call,
a wizard race condition, or a future UI regression cannot bypass it.

This test fails CI the instant either side drifts. Either both tables
get updated together, or the engineer hits a clear "drift detected"
error pointing at the exact (family, mode) pair that diverged.

Also catches Rule #18's "physics-blind picker" hazard for unknown
families: every canonical family in
`vehicle_taxonomy_generated.CANONICAL_FAMILIES` MUST have an entry
in `STABILIZATION_COMPAT` — pre-fix, a new family added to the
taxonomy would silently allow all 4 modes (the wizard's
`disabledStabilizationModes` returned an empty set).

@req SR-AER-SPIN-005 Rule #18 Rule #14
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from m13_py.server._physics_compat import STABILIZATION_COMPAT
from m13_py.server.vehicle_taxonomy_generated import CANONICAL_FAMILIES


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PAGE17_PATH = REPO_ROOT / "web/src/views/stage1/Page17Aerodynamics.vue"


def _parse_wizard_stabilization_compat() -> dict[str, frozenset[str]]:
    """Pull the wizard `STABILIZATION_COMPAT` table by parsing the .vue source.

    A real parser would be overkill — the entries follow a fixed shape:
        family_id: new Set(['mode1', 'mode2', ...]),
    so a regex over the relevant block is enough. The test fails loud
    if the shape ever changes.
    """
    src = PAGE17_PATH.read_text(encoding="utf-8")
    # Scope the parse to the const block to avoid false hits in comments.
    block_match = re.search(
        r"const STABILIZATION_COMPAT:\s*Record<string,\s*Set<string>>\s*=\s*\{(.*?)\n\}",
        src,
        re.DOTALL,
    )
    if not block_match:
        raise RuntimeError(
            f"Cannot locate STABILIZATION_COMPAT block in {PAGE17_PATH}"
        )
    block = block_match.group(1)
    entries: dict[str, frozenset[str]] = {}
    for line in block.splitlines():
        m = re.match(
            r"\s*(\w+)\s*:\s*new Set\(\[([^\]]*)\]\)",
            line.strip(),
        )
        if not m:
            continue
        family = m.group(1)
        modes_raw = m.group(2)
        modes = frozenset(
            tok.strip().strip("'\"")
            for tok in modes_raw.split(",")
            if tok.strip()
        )
        entries[family] = modes
    if not entries:
        raise RuntimeError(
            f"Parsed STABILIZATION_COMPAT block but found 0 entries — "
            f"the shape probably changed. Path: {PAGE17_PATH}"
        )
    return entries


def test_wizard_and_server_compat_tables_match() -> None:
    """Per (family, mode) — every entry must be identical on both sides."""
    wizard = _parse_wizard_stabilization_compat()
    server = STABILIZATION_COMPAT

    wizard_families = set(wizard.keys())
    server_families = set(server.keys())

    missing_in_server = wizard_families - server_families
    missing_in_wizard = server_families - wizard_families
    assert not missing_in_server, (
        f"Wizard has families not in server _physics_compat: {missing_in_server}. "
        f"Add them to py_glue/m13_py/server/_physics_compat.py::STABILIZATION_COMPAT."
    )
    assert not missing_in_wizard, (
        f"Server _physics_compat has families not in wizard: {missing_in_wizard}. "
        f"Add them to web/src/views/stage1/Page17Aerodynamics.vue::STABILIZATION_COMPAT."
    )

    for family in wizard_families:
        w_modes = wizard[family]
        s_modes = server[family]
        assert w_modes == s_modes, (
            f"Drift for family={family!r}: "
            f"wizard={sorted(w_modes)} vs server={sorted(s_modes)}. "
            f"Update both sides together."
        )


def test_every_canonical_family_has_compat_entry() -> None:
    """Rule #18 F14 closure: unknown family must NOT silently fall open."""
    canonical = set(CANONICAL_FAMILIES)
    server_families = set(STABILIZATION_COMPAT.keys())
    missing = canonical - server_families
    assert not missing, (
        f"Canonical families missing from STABILIZATION_COMPAT: {sorted(missing)}. "
        f"Every family in vehicle_taxonomy.yaml MUST have an explicit "
        f"compatibility entry — pre-fix, an unknown family silently "
        f"allowed all 4 modes (F14 physics-blind picker hazard)."
    )


def test_no_orphan_compat_entries() -> None:
    """Catch typos — every key in STABILIZATION_COMPAT must be a canonical family."""
    canonical = set(CANONICAL_FAMILIES)
    server_families = set(STABILIZATION_COMPAT.keys())
    orphans = server_families - canonical
    assert not orphans, (
        f"STABILIZATION_COMPAT has keys that are NOT canonical families: "
        f"{sorted(orphans)}. Typo? Or stale entry after family rename?"
    )


def test_all_modes_are_valid() -> None:
    """Each compat-allowed mode must be one of the 4 supported by the simulator."""
    valid_modes = {"fin", "spin", "tvc", "rcs"}
    for family, modes in STABILIZATION_COMPAT.items():
        unknown = modes - valid_modes
        assert not unknown, (
            f"Family {family!r} allows unknown mode(s): {sorted(unknown)}. "
            f"Valid: {sorted(valid_modes)}."
        )
        assert modes, (
            f"Family {family!r} has empty allowed-modes set — every family "
            f"must support at least one mode (typically 'fin')."
        )
