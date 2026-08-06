# SPDX-License-Identifier: Apache-2.0
# py_glue/m13_py/server/_csv_envelope.py
#
# Centralised physical-envelope bounds + isfinite + Imperial-unit
# guards for every catalog-imported CSV. Used by:
#   * py_glue/m13_py/server/rockets.py::_load_thrust_curve
#   * py_glue/m13_py/server/presets.py::_load_aero_csv
#   * py_glue/m13_py/server/presets.py::_load_fin_deflection_coeffs_csv
#   * core_cpp/include/jihad/fleet/csv_envelope.hpp (C++ mirror — Rule #14)
#
# Rule #32 (Physical Envelope Validation) + Rule #13 (Fail-Loud) closure
# for the CSV-import attack surface. Pre-J-R-CSV-ENV the Python parsers
# only checked schema + isfinite (where present); Imperial-unit headers
# (lbf / lb / in / ft) were silently accepted; values outside physical
# envelope were forwarded to the runtime where they propagated as
# numerical garbage (Ariane-501 class: "valid number, valid unit,
# impossible value"). This module makes every imported CSV cell pass
# the same 3-gate Vue/Pydantic/C++ contract the wizard fields enforce.
#
# Defence-in-depth contract:
#   1. Header-stage Imperial detection (rejects `Thrust (lbf)` etc.)
#   2. Per-row isfinite (rejects NaN / +Inf / -Inf)
#   3. Per-row physical-envelope bounds (rejects e.g. a Mach=111 typo —
#      the inaugural live bug class closed by this gate)
#
# Bounds rationale (all observed values in the 38-rocket catalog as of
# 2026-06-03 fall well within these envelopes; the bounds catch typos
# and unit errors without false-positiving any real entry):
#
#   * Mach axis [0, 25]:
#       observed [0.1, 15] across 16 rockets.
#       Envelope ceiling is ~2.5× the X-43 hypersonic record (Mach 9.6)
#       so any future scramjet still fits. Catches the live Mach=111
#       typo (the missing decimal — `11.0` mistyped as `111.0`).
#
#   * Alpha [-180°, +180°]:
#       observed [-24°, +135°] across post-stall canard rockets.
#       Envelope covers full attitude excursion (e.g. tumbling /
#       post-burnout) while catching column-mix errors where a Cn
#       column accidentally lands in alpha.
#
#   * Fin deflection [-45°, +45°]:
#       observed [-20°, +24°]. Envelope is the mechanical hard-stop
#       of the highest-throw fin actuators on the catalog (Patriot
#       PAC-3 = ~30°, with margin for future actuators).
#
#   * Coefficient magnitudes:
#       Cn ∈ [-50, +50] — observed [-9.32, +29.22]
#       Cm ∈ [-150, +150] — observed [-94.29, +64.77]  (high-alpha
#         tail rockets at 135° hit ~94 in absolute value — keep
#         the envelope wide; the gate's job is catching typos, not
#         post-stall physics)
#       Cd / CA ∈ [-2, +10] — observed [-0.1141, +3.829]
#       Cll ∈ [-20, +20] — observed [-4.031, +0.409]
#       Damping (Cmq/Cnq/Clp/Clnr/Cyr) ∈ [-200, +200] — observed [-56, +6]
#       Fin effectiveness (Cnd/Cmd/Cld/CH_d/Cb_*/Ch_*) ∈ [-50, +50] —
#         observed [-16.75, +9.812]
#
#   * Reynolds [100, 1e10]:
#       observed [1e4, 5e8]. Envelope covers low-q micro-Re flow up to
#       very-high-q hypersonic; catches column-mix or unit errors
#       (e.g. someone putting dyn-pressure here instead of Re).
#
#   * Thrust curve:
#       time_s ∈ [0, 3600] — observed [0, 37]. Envelope covers solid
#         motor sustainers up to 1 hour (boost-glide cruise stages).
#       thrust_N ∈ [0, 50e6] — observed [0, 1.86e5]. Envelope covers
#         Saturn V Stage 1 (33.4 MN) with 50% margin for future class.
#       mdot_kg_s ∈ [0, 20_000] — observed [0, 74]. Envelope covers
#         Saturn V Stage 1 mass flow (~12,800 kg/s) with margin.
#
# @req SR-DSN-CSV-ENVELOPE-001 Rule #32 + Rule #13 + Rule #14 (cross-lang parity)

from __future__ import annotations

import math
from typing import Dict, Iterable, Optional, Tuple

# ---------------------------------------------------------------------------
# Bound constants — single source of truth for both layers + the C++ mirror.
#
# Naming convention: kCsv<DOMAIN><FIELD>Min / Max. Values are exposed as
# module-level constants (not class members) so the C++ mirror header can
# reference them via the same numeric literals — Rule #14 cross-lang parity
# enforced by `core_cpp/include/jihad/fleet/csv_envelope.hpp` carrying the
# same values, parity-tested in `py_glue/tests/test_csv_envelope.py`.
# ---------------------------------------------------------------------------

# Axes (independent variables that grid the lookup tables).
kCsvMachMin: float = 0.0
kCsvMachMax: float = 25.0

kCsvAlphaDegMin: float = -180.0
kCsvAlphaDegMax: float = 180.0

kCsvDeflectionDegMin: float = -45.0
kCsvDeflectionDegMax: float = 45.0

kCsvReynoldsMin: float = 1.0e2
kCsvReynoldsMax: float = 1.0e10

# Aerodynamic coefficients (dimensionless).
kCsvCnMin: float = -50.0
kCsvCnMax: float = 50.0

kCsvCmMin: float = -150.0
kCsvCmMax: float = 150.0

kCsvCdCaMin: float = -2.0
kCsvCdCaMax: float = 10.0

kCsvCllMin: float = -20.0
kCsvCllMax: float = 20.0

# Damping derivatives (per-rad, dimensionless).
kCsvDampingMin: float = -200.0
kCsvDampingMax: float = 200.0

# Fin / hinge / body effectiveness coefficients (per-rad-ish, dimensionless).
kCsvFinEffMin: float = -50.0
kCsvFinEffMax: float = 50.0

# Thrust curve fields (SI).
kCsvTimeSMin: float = 0.0
kCsvTimeSMax: float = 3600.0

kCsvThrustNMin: float = 0.0
kCsvThrustNMax: float = 50.0e6

kCsvMdotKgSMin: float = 0.0
kCsvMdotKgSMax: float = 20_000.0


# ---------------------------------------------------------------------------
# Imperial-unit detection — header substrings that mark a non-SI input.
#
# These tokens are matched against the normalised (lowercased) header.
# Imperial-unit CSVs MUST be rejected at the load boundary: every consumer
# downstream (presets, Simulator, controllers) assumes SI. Silently
# accepting `Thrust (lbf)` and using the raw number as Newtons produces a
# 4.448× error invisible to every downstream test (Mars Climate Orbiter
# class — "good number, wrong unit").
# ---------------------------------------------------------------------------

# Substrings that unambiguously mark Imperial units. Each entry covers
# one common spelling; the matcher checks the casefolded header so
# `LBF` / `lbf` / `Lbf` all hit. Curly + paren-bracketed forms are
# covered by the case-folded substring match.
_IMPERIAL_TOKENS: Tuple[str, ...] = (
    "lbf",       # pound-force
    "lbs",       # pound (plural)
    "lb-s",      # pound-second
    "(lb)",      # parenthesised pound (singular — ambiguous without delim)
    "[lb]",      # bracketed pound
    "(in)",      # parenthesised inch — same singular-ambiguity guard
    "[in]",
    "(ft)",
    "[ft]",
    "psi",       # pound per square inch
    "psf",       # pound per square foot
    "slug",      # mass slug
    "btu",       # British thermal unit
    "hp",        # horsepower (note: matched case-insensitively, see below)
    "mph",
    "knot",      # nautical mile per hour
    "fpm",       # feet per minute
    "fps",       # feet per second
)


def _norm_header(header: str) -> str:
    """Lowercase + strip the BOM/whitespace so the matcher is symmetric
    with the C++ ``normalise_column_name`` helper."""
    s = header.strip()
    if s.startswith("\ufeff"):
        s = s[1:]
    return s.casefold()


def detect_imperial_units(headers: Iterable[str], path: str) -> None:
    """Raise ``ValueError`` if any header carries an Imperial-unit token.

    Called from every CSV loader's header-parse stage. The error message
    names the offending header so the operator can fix the source file
    or convert + re-export from the SI catalog.

    The matcher is intentionally heuristic (substring on casefolded
    header). False positives are vanishingly rare — none of the 38
    catalog rockets carry any of these tokens. The (lb)/(in)/(ft)
    bracketed forms are required because the bare letters appear in
    many SI words (e.g. "alpha"::"lp", "thickness"::"in"). Bare-word
    Imperial markers (lbf / psi / mph / slug etc.) are unambiguous.
    """
    for h in headers:
        if not h:
            continue
        norm = _norm_header(h)
        for tok in _IMPERIAL_TOKENS:
            # Bracketed/paren tokens — substring match.
            if tok.startswith("(") or tok.startswith("["):
                if tok in norm:
                    raise ValueError(
                        f"{path}: Imperial-unit header '{h}' rejected "
                        f"(token '{tok}'). JIHAD CSV imports are SI only "
                        f"(N, m, kg, s, deg). Convert at the source — see "
                        f"docs/system/CSV_IMPORT_CONTRACT.md."
                    )
                continue
            # Bare-word tokens — match as a whole word to avoid hits
            # inside longer SI tokens (e.g. "psi" should not match
            # "psia" mistakenly; "hp" should not match e.g.
            # "throughput"). Split on common separators and check.
            sep_norm = norm.replace("(", " ").replace(")", " ")
            sep_norm = sep_norm.replace("[", " ").replace("]", " ")
            sep_norm = sep_norm.replace("/", " ").replace("-", " ")
            sep_norm = sep_norm.replace("_", " ").replace(",", " ")
            words = sep_norm.split()
            if tok in words:
                raise ValueError(
                    f"{path}: Imperial-unit header '{h}' rejected "
                    f"(token '{tok}'). JIHAD CSV imports are SI only "
                    f"(N, m, kg, s, deg). Convert at the source — see "
                    f"docs/system/CSV_IMPORT_CONTRACT.md."
                )


# ---------------------------------------------------------------------------
# Per-cell validators — one entry-point per quantity. Each raises
# ``ValueError`` with a fail-loud message that locates the offending row +
# column + value + envelope. Returns the value unchanged on success so
# callers can use it as a wrapper around the float cast:
#
#     v = require_finite_in_range("Mach", row[mach_col], path, line_no,
#                                 kCsvMachMin, kCsvMachMax)
# ---------------------------------------------------------------------------


def require_finite_in_range(
    name: str,
    value: float,
    path: str,
    line_no: int,
    lo: float,
    hi: float,
) -> float:
    """Validate that ``value`` is finite + within [lo, hi]; raise on failure.

    The two-stage check (finite first, then bounds) keeps the error
    message diagnostic: NaN-failures say "non-finite", magnitude-failures
    say "out of envelope [lo, hi]" with the actual value. Callers MUST
    wrap every numeric cell that crosses into the runtime.
    """
    if not math.isfinite(value):
        raise ValueError(
            f"{path}:{line_no}: non-finite {name}={value!r} "
            f"(NaN/Inf not allowed in catalog imports; fix the source CSV)."
        )
    if value < lo or value > hi:
        raise ValueError(
            f"{path}:{line_no}: {name}={value!r} out of envelope "
            f"[{lo}, {hi}]. JIHAD physical-envelope rejection — see "
            f"docs/system/PHYSICAL_ENVELOPE.yaml::csv-import-{name.lower()}."
        )
    return value


# Convenience wrappers — one per known column family. Each just forwards
# to ``require_finite_in_range`` with the right envelope; centralising
# them here means a future envelope tightening is a single-file edit.

def require_mach(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "Mach", value, path, line_no, kCsvMachMin, kCsvMachMax
    )


def require_alpha_deg(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "alpha_deg", value, path, line_no, kCsvAlphaDegMin, kCsvAlphaDegMax
    )


def require_deflection_deg(
    name: str, value: float, path: str, line_no: int
) -> float:
    return require_finite_in_range(
        name, value, path, line_no, kCsvDeflectionDegMin, kCsvDeflectionDegMax
    )


def require_reynolds(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "Reynolds", value, path, line_no, kCsvReynoldsMin, kCsvReynoldsMax
    )


def require_cn(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "Cn", value, path, line_no, kCsvCnMin, kCsvCnMax
    )


def require_cm(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "Cm", value, path, line_no, kCsvCmMin, kCsvCmMax
    )


def require_cd_ca(name: str, value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        name, value, path, line_no, kCsvCdCaMin, kCsvCdCaMax
    )


def require_cll(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "Cll", value, path, line_no, kCsvCllMin, kCsvCllMax
    )


def require_damping(
    name: str, value: float, path: str, line_no: int
) -> float:
    return require_finite_in_range(
        name, value, path, line_no, kCsvDampingMin, kCsvDampingMax
    )


def require_fin_eff(
    name: str, value: float, path: str, line_no: int
) -> float:
    return require_finite_in_range(
        name, value, path, line_no, kCsvFinEffMin, kCsvFinEffMax
    )


def require_time_s(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "time_s", value, path, line_no, kCsvTimeSMin, kCsvTimeSMax
    )


def require_thrust_n(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "thrust_N", value, path, line_no, kCsvThrustNMin, kCsvThrustNMax
    )


def require_mdot_kg_s(value: float, path: str, line_no: int) -> float:
    return require_finite_in_range(
        "mdot_kg_s", value, path, line_no, kCsvMdotKgSMin, kCsvMdotKgSMax
    )


# ---------------------------------------------------------------------------
# Envelope summary for tests + C++ parity check.
# ---------------------------------------------------------------------------

ENVELOPE_BOUNDS: Dict[str, Tuple[float, float]] = {
    "mach":         (kCsvMachMin,        kCsvMachMax),
    "alpha_deg":    (kCsvAlphaDegMin,    kCsvAlphaDegMax),
    "deflection":   (kCsvDeflectionDegMin, kCsvDeflectionDegMax),
    "reynolds":     (kCsvReynoldsMin,    kCsvReynoldsMax),
    "cn":           (kCsvCnMin,          kCsvCnMax),
    "cm":           (kCsvCmMin,          kCsvCmMax),
    "cd_ca":        (kCsvCdCaMin,        kCsvCdCaMax),
    "cll":          (kCsvCllMin,         kCsvCllMax),
    "damping":      (kCsvDampingMin,     kCsvDampingMax),
    "fin_eff":      (kCsvFinEffMin,      kCsvFinEffMax),
    "time_s":       (kCsvTimeSMin,       kCsvTimeSMax),
    "thrust_n":     (kCsvThrustNMin,     kCsvThrustNMax),
    "mdot_kg_s":    (kCsvMdotKgSMin,     kCsvMdotKgSMax),
}
"""Read-only envelope dictionary — exported for tests + C++ parity.

The Rule #14 parity test in ``py_glue/tests/test_csv_envelope.py`` reads
the C++ header values via pybind11 (see ``csv_envelope_bindings`` in
``py_glue/bindings/jihad_py_module.cpp``) and asserts every entry here
matches. A bound change MUST land in both files in the same commit.
"""


# Aliases used by Python loaders. (The keys MUST stay lower-case + match
# the canonical envelope dictionary above so a single dict drives both
# layers — Rule #23 reusability + Rule #14 parity.)
__all__ = [
    "kCsvMachMin", "kCsvMachMax",
    "kCsvAlphaDegMin", "kCsvAlphaDegMax",
    "kCsvDeflectionDegMin", "kCsvDeflectionDegMax",
    "kCsvReynoldsMin", "kCsvReynoldsMax",
    "kCsvCnMin", "kCsvCnMax",
    "kCsvCmMin", "kCsvCmMax",
    "kCsvCdCaMin", "kCsvCdCaMax",
    "kCsvCllMin", "kCsvCllMax",
    "kCsvDampingMin", "kCsvDampingMax",
    "kCsvFinEffMin", "kCsvFinEffMax",
    "kCsvTimeSMin", "kCsvTimeSMax",
    "kCsvThrustNMin", "kCsvThrustNMax",
    "kCsvMdotKgSMin", "kCsvMdotKgSMax",
    "ENVELOPE_BOUNDS",
    "detect_imperial_units",
    "require_finite_in_range",
    "require_mach", "require_alpha_deg", "require_deflection_deg",
    "require_reynolds", "require_cn", "require_cm", "require_cd_ca",
    "require_cll", "require_damping", "require_fin_eff",
    "require_time_s", "require_thrust_n", "require_mdot_kg_s",
]
