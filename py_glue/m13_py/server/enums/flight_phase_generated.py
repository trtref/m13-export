"""AUTO-GENERATED — DO NOT EDIT BY HAND.

Source: core_cpp/include/jihad/dynamics/flight_phase.hpp (FlightPhase enum)
Generator: tools/cpp_enum_codegen.py
Regenerate: `python3 tools/cpp_enum_codegen.py`
CI enforces: `python3 tools/check_enum_codegen_freshness.py` (exits 1 on drift)

Rule #52 — Enum Cross-Language Codegen. The C++ FlightPhase enum is the
canonical source; this module mirrors all 16 values + the UI display
category so Python callers (sim_runner, MCAP replay, fault analyser)
read the same names + codes the wire carries.
"""
from __future__ import annotations

from enum import IntEnum
from typing import Final, Literal

class FlightPhase(IntEnum):
    """C++ flight_phase.hpp::FlightPhase mirror — DO NOT EDIT."""

    SafeOnPad = 0
    Preflight = 1
    Armed = 2
    Launch = 3
    PoweredAscent = 4
    Burnout = 5
    CoastAscent = 6
    NearSpaceAscent = 7
    ExoatmCoast = 8
    Apogee = 9
    Midcourse = 10
    Terminal = 11
    ImpactPrep = 12
    Impact = 13
    MissionComplete = 14
    SafeMode = 255

FlightPhaseName = Literal["SafeOnPad", "Preflight", "Armed", "Launch", "PoweredAscent", "Burnout", "CoastAscent", "NearSpaceAscent", "ExoatmCoast", "Apogee", "Midcourse", "Terminal", "ImpactPrep", "Impact", "MissionComplete", "SafeMode"]

FlightPhaseCategory = Literal["preflight", "boost", "coast", "apogee", "terminal", "safe"]

FLIGHT_PHASE_CATEGORY: Final[dict[int, FlightPhaseCategory]] = {
    0: "preflight",  # SafeOnPad
    1: "preflight",  # Preflight
    2: "preflight",  # Armed
    3: "boost",  # Launch
    4: "boost",  # PoweredAscent
    5: "coast",  # Burnout
    6: "coast",  # CoastAscent
    7: "coast",  # NearSpaceAscent
    8: "coast",  # ExoatmCoast
    9: "apogee",  # Apogee
    10: "coast",  # Midcourse
    11: "terminal",  # Terminal
    12: "terminal",  # ImpactPrep
    13: "terminal",  # Impact
    14: "terminal",  # MissionComplete
    255: "safe",  # SafeMode
}

FLIGHT_PHASE_LABEL: Final[dict[int, str]] = {
    0: "Safe on pad",  # SafeOnPad
    1: "Pre-flight",  # Preflight
    2: "Armed",  # Armed
    3: "Launch",  # Launch
    4: "Powered ascent",  # PoweredAscent
    5: "Burnout",  # Burnout
    6: "Coast ascent",  # CoastAscent
    7: "Near-space ascent",  # NearSpaceAscent
    8: "Exoatmospheric coast",  # ExoatmCoast
    9: "Apogee",  # Apogee
    10: "Midcourse",  # Midcourse
    11: "Terminal",  # Terminal
    12: "Impact prep",  # ImpactPrep
    13: "Impact",  # Impact
    14: "Mission complete",  # MissionComplete
    255: "Safe mode",  # SafeMode
}

def flight_phase_category(value: int | None) -> FlightPhaseCategory:
    """Safe lookup — out-of-range ⇒ 'safe' (NEVER silent 'coast')."""
    if value is None:
        return "safe"
    return FLIGHT_PHASE_CATEGORY.get(value, "safe")

def flight_phase_label(value: int | None) -> str:
    """Safe lookup — out-of-range ⇒ 'Unknown phase {id}'."""
    if value is None:
        return "Unknown"
    return FLIGHT_PHASE_LABEL.get(value, f"Unknown phase {value}")
