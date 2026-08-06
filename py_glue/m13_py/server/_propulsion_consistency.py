"""Propellant-consistency clip — single source of truth (Rule #23).

A solid motor's operator-authored ``(nominal_thrust_N, isp_s, burn_time_s)``
triple is only physically realisable while propellant remains. The realised
burn is capped by the propellant budget::

    ṁ           = thrust / (Isp · g0)          # constant-thrust mass flow
    consumed    = ṁ · requested_burn
    realized    = requested_burn                 if consumed ≤ propellant
                = propellant / ṁ                 otherwise (propellant exhausts)

Before J-GAP25 this clip lived ONLY in the design paths:

  * ``propulsion_preview._preview_solid`` (the composer's "physics-limited
    to X s" warning), and
  * ``draftToDesignSpec.extractPropulsionFromStage`` (the TS design-constraint
    badge).

The **run** path (``presets._apply_stage_overrides``) previously read the RAW
requested ``burn_time_s`` and built the thrust trapezoid from it, so the
simulator burned the full requested window at a silently lowered effective
Isp — the composer said "physics-limited to 19.5 s" while the run burned 30 s
(the requested value, not the computed one). That is a
pre-flight-vs-runtime divergence (Rule #84) and a sim-path-convergence gap
(Rule #100): the same input produced two different physics.

This module hoists the clip into ONE place so the preview and the run agree
bit-for-bit (Rule #20 determinism, Rule #99 input influence). The TS mirror
lives in
``web/src/composers/draftToDesignSpec.ts::extractPropulsionFromStage`` and is
kept in parity by ``py_glue/tests/test_propulsion_burn_consistency.py``
(Rule #14).

@req SR-UX-PROPULSION-CLIP-001
"""

from __future__ import annotations

import math

# Standard gravity (mirrors ``jihad::constants::G0`` + the ``G0`` in
# ``propulsion_preview`` / ``draftToDesignSpec.ts``).
G0_MS2 = 9.80665

# The preview warning fires (and the clip engages) only when the requested
# burn overshoots the propellant budget by more than this fraction. Matches
# ``_preview_solid``'s historical ``propellant_mass_kg * 1.01`` guard so the
# realised value is bit-identical to the number the operator already saw.
_OVERSHOOT_TOLERANCE = 1.01


def realized_solid_burn_time_s(
    thrust_N: float,
    isp_s: float,
    requested_burn_s: float,
    propellant_kg: float,
) -> float:
    """Return the physics-limited solid burn time (s).

    Clips ``requested_burn_s`` down to ``propellant / ṁ`` when the
    constant-thrust mass flow would exhaust the propellant before the
    requested shutoff. Returns ``requested_burn_s`` unchanged when the
    triple is consistent (or when any input is non-finite / non-positive,
    so the caller keeps its legacy behaviour rather than fabricating a
    clip from garbage — Rule #13 fail-loud is the caller's job, this
    helper is a pure physics function).
    """
    if not (
        math.isfinite(thrust_N)
        and math.isfinite(isp_s)
        and math.isfinite(requested_burn_s)
        and math.isfinite(propellant_kg)
    ):
        return requested_burn_s
    if thrust_N <= 0.0 or isp_s <= 0.0 or requested_burn_s <= 0.0 or propellant_kg <= 0.0:
        return requested_burn_s

    mass_flow = thrust_N / (isp_s * G0_MS2)
    if mass_flow <= 0.0:
        return requested_burn_s
    consumed = mass_flow * requested_burn_s
    if consumed > propellant_kg * _OVERSHOOT_TOLERANCE:
        return propellant_kg / mass_flow
    return requested_burn_s
