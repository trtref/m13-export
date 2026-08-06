# SPDX-License-Identifier: Apache-2.0
"""Legacy per-phase guidance → guidance-program converter (SSOT, J-GNC session 6).

Python mirror of ``web/src/composers/guidanceProgram.ts::perPhaseToProgram``.

The legacy boost/coast/terminal per-phase schedule is NO LONGER a run path: the
server rejects ``guidance_per_phase`` with HTTP 422 (Session 1) and the only
sequencing wire is ``guidance_program`` — an ordered list of
``{law_id, guard, guard_value}`` segments forming a guidance state machine
(``schemas.GuidancePhaseSpec``). This pure converter turns the legacy 3-bucket
schedule into an explicit, ordered program so the GNC catalog-generation
pipeline (``tools/gnc_design_campaign.py`` → ``tools/write_recommended_gnc.py``)
and the catalog→UI projection (``catalog_scenarios._gnc_draft``) all sequence
guidance the SAME way the frontend does.

Conversion rules (identical to ``perPhaseToProgram`` — Rule #23 single logic):
  - ``boost``    → runs until motor ``burnout``
  - ``coast``    → runs until ``flight_phase_reached`` Terminal (11)
  - ``terminal`` → ``manual`` (runs to end-of-flight)
  - only present, non-empty buckets are emitted (ordered boost→coast→terminal)
  - the LAST present segment is forced to a terminal guard (``manual``,
    ``guard_value=None``) so the program always satisfies the server's
    "last segment is immediate/manual" rule even when only boost (+coast) is
    authored.

Key casing (intentional, Rule #14): this converter emits **snake_case** segment
dicts ``{law_id, guard, guard_value}`` because its primary consumers are the
run-wire ``RunRequest.guidance_program`` and the catalog ``recommended_gnc``
YAML — both snake_case. The frontend ``GuidancePhase`` uses camelCase
(``{lawId, guard, guardValue}``); the catalog→UI projection in
``catalog_scenarios`` maps these snake_case keys to camelCase at that boundary.

Pure + deterministic (Rule #20): no I/O, no global state, same input ⇒ same
output. Standalone module (no relative imports) so the ``tools/`` scripts can
load it by file path without triggering the heavy ``m13_py.server`` package
init, while server code imports it natively as ``._guidance_program``.

@req Rule #20 Rule #23
"""
from __future__ import annotations

from typing import Dict, List, Optional

# FlightPhase Terminal ordinal — mirrors the generated FlightPhase SSOT
# (Rule #52), the TS ``FLIGHT_PHASE_TERMINAL`` constant in guidanceProgram.ts,
# and ``schemas._GUIDANCE_FLIGHT_PHASES_ALLOWED`` (0–14, Terminal == 11).
FLIGHT_PHASE_TERMINAL = 11

# Ordered (bucket, guard, guard_value) triples — identical to the TS
# ``order`` table in ``perPhaseToProgram``.
_PER_PHASE_ORDER = (
    ("boost", "burnout", None),
    ("coast", "flight_phase_reached", FLIGHT_PHASE_TERMINAL),
    ("terminal", "manual", None),
)

# Guards that terminate a program (run to end-of-flight). Mirrors the TS
# ``GUIDANCE_TERMINAL_GUARDS`` + the server's last-segment rule in
# ``schemas.RunRequest._check_guidance_program``.
_TERMINAL_GUARDS = frozenset({"immediate", "manual"})


def perphase_to_program(
    per_phase: Optional[Dict[str, str]],
) -> List[Dict[str, object]]:
    """Convert a legacy ``{boost,coast,terminal: law_id}`` map → ordered program.

    Returns a list of snake_case segment dicts ``{law_id, guard, guard_value}``
    matching the run-wire ``GuidancePhaseSpec`` shape. Returns ``[]`` when no
    bucket is populated (the caller decides the fallback). Mirrors
    ``web/src/composers/guidanceProgram.ts::perPhaseToProgram`` exactly.
    """
    if not per_phase:
        return []
    segs: List[Dict[str, object]] = []
    for key, guard, guard_value in _PER_PHASE_ORDER:
        law_id = per_phase.get(key)
        if isinstance(law_id, str) and law_id:
            segs.append(
                {"law_id": law_id, "guard": guard, "guard_value": guard_value}
            )
    if not segs:
        return []
    # The last segment runs to end-of-flight — force a terminal guard so the
    # program satisfies the server's last-segment rule (e.g. a boost-only
    # schedule whose last guard would otherwise be ``burnout``).
    last = segs[-1]
    if last["guard"] not in _TERMINAL_GUARDS:
        segs[-1] = {"law_id": last["law_id"], "guard": "manual", "guard_value": None}
    return segs
