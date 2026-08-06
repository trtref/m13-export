# SPDX-License-Identifier: Apache-2.0
# py_glue/m13_py/server/atmosphere_lookup.py
#
# CATEGORY: design_only
"""Shared atmosphere lookup for the offline GNC/design tools (J-ATM-UNIFY.4).

Single source of design-time density + speed-of-sound for ``controls_design``,
the gain-schedule builder, the DARE/SDRE offline designers and the propulsion
preview — replacing the divergent ``1.225 * exp(-h / 8500)`` scale-height fit
and the ``_SPEED_OF_SOUND_MPS = 340`` constant those tools each carried
(Rule #108 physical-truth single-source).

Design goal (Rule #23 / Rule #108): the density + speed-of-sound a controller
is *designed* against MUST be the same values the airframe *flies* in at
runtime. Rather than reimplement the table interpolation in Python (which would
drift from the C++ ``AtmosphereModel`` — the exact failure mode Rule #64 warns
about), this module DELEGATES to the C++ ``AtmosphereModel`` built by the run
path's own profile loader (``presets._atmosphere_from_profile``). The C++ model
interpolates ``density`` and ``speed_of_sound`` linearly from the frozen,
SHA-256-sealed profile CSV (``AtmosphereModel::get_properties`` →
``linear_interp(altitude_m, density_kg_m3, h)``); calling it here makes the
design lookup *bit-identical to the runtime by construction*, so there is no
second interpolation to keep in parity (the parity test in
``test_atmosphere_lookup.py`` pins exactly this).

Provenance (Rule #68): ``_atmosphere_from_profile`` verifies the profile's
SHA-256 seal via ``_load_atmosphere_profile_raw`` before building the model, so
a tampered climatology CSV fails loudly at load, not silently at design time.

Determinism (Rule #20): the lookup is a pure function of ``(profile_id, h[, v])``
— no RNG, no wall clock. The per-profile model is cached (the CSV load + seal
check happens once per profile per process).

Wind / surface conditions: the design lookup uses the BASE profile at standard
surface conditions (no operator ``surface_temperature_c`` / wind overlay). The
design point is a nominal flight condition; operator surface conditions belong
to the *runtime* atmosphere the physics integrates, not the offline gain
design. ``density`` / ``speed_of_sound`` are pure table interpolations and are
unaffected by the latitude/gravity fields anyway.
"""

from __future__ import annotations

import functools
import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    import m13_py.atmosphere  # noqa: F401

# The canonical climatology profile (densified analytic US-Standard-1976,
# J-ATM-UNIFY.0b — 87 rows over [0, 86 km]). Every design tool defaults to
# this unless the rocket declares its own ``mission_envelope.atmosphere_profile_id``.
DEFAULT_PROFILE_ID = "isa_standard"

# Backward-compat sentinel (J-ATM-UNIFY.4.4). A gain table produced BEFORE the
# provenance stamp existed carries no ``atmosphere_profile_id`` field; a reader
# MUST interpret that absence as this sentinel — the pre-migration design used
# the crude ``1.225·exp(-h/8500)`` scale-height fit + ``a=340`` constant, NOT a
# sealed climatology table. It is a READER-side default only: no live design
# tool writes it (they all stamp a real, sealed profile), and it is NOT a
# loadable profile — ``load_profile``/``profile_sha256`` reject it.
LEGACY_EXP_PROFILE_ID = "isa_legacy_exp"


class AtmosphereLookupError(RuntimeError):
    """Raised when a profile cannot be loaded or yields a non-physical value."""


@functools.lru_cache(maxsize=16)
def load_profile(profile_id: str = DEFAULT_PROFILE_ID) -> "m13_py.atmosphere.AtmosphereModel":
    """Return the cached C++ ``AtmosphereModel`` for ``profile_id``.

    Delegates to ``presets._atmosphere_from_profile`` (the run-path builder) so
    the design-time model is the SAME construction the physics integrates —
    base profile, standard surface conditions, no operator wind overlay. The
    profile's SHA-256 seal is verified during the load (Rule #68). The result
    is cached per ``profile_id`` for the process lifetime (the CSV read + seal
    check is not repeated).

    Imports ``presets`` lazily to avoid pulling the (large) server module in at
    import time and to keep this helper usable from lightweight tool contexts
    that only need the lookup.
    """
    # Lazy import: presets does NOT import controls_design/this module, so there
    # is no circular dependency; deferring keeps import cost off the hot path.
    from m13_py.server import presets  # noqa: PLC0415

    try:
        model = presets._atmosphere_from_profile(profile_id)
    except Exception as exc:  # noqa: BLE001 - re-raise as a typed design error
        raise AtmosphereLookupError(
            f"atmosphere_lookup: failed to load profile '{profile_id}': {exc}"
        ) from exc
    return model


def density(altitude_m: float, profile_id: str = DEFAULT_PROFILE_ID) -> float:
    """Air density ρ(h) in kg/m³ from the profile table (Rule #108 truth).

    Replaces ``1.225 * exp(-max(h, 0) / 8500)`` — which over-estimates ρ by
    +31 % at 20 km and +95 % at 30 km vs US-Standard-1976 (see
    ``APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa``).
    """
    h = float(altitude_m)
    if not math.isfinite(h):
        raise AtmosphereLookupError(
            f"atmosphere_lookup.density: non-finite altitude {altitude_m!r}"
        )
    rho = float(load_profile(profile_id).get_properties(h).density)
    if not math.isfinite(rho) or rho <= 0.0:
        raise AtmosphereLookupError(
            f"atmosphere_lookup.density: profile '{profile_id}' returned "
            f"non-physical ρ={rho!r} at h={h} m"
        )
    return rho


def speed_of_sound(altitude_m: float, profile_id: str = DEFAULT_PROFILE_ID) -> float:
    """Speed of sound a(h) in m/s from the profile table.

    Replaces the ``_SPEED_OF_SOUND_MPS = 340`` sea-level constant so a design
    anchor's Mach uses the true a(h) at altitude (a falls to ~295 m/s in the
    lower stratosphere — a ~13 % Mach error at 20 km if held at 340).
    """
    h = float(altitude_m)
    if not math.isfinite(h):
        raise AtmosphereLookupError(
            f"atmosphere_lookup.speed_of_sound: non-finite altitude {altitude_m!r}"
        )
    a = float(load_profile(profile_id).get_properties(h).speed_of_sound)
    if not math.isfinite(a) or a <= 0.0:
        raise AtmosphereLookupError(
            f"atmosphere_lookup.speed_of_sound: profile '{profile_id}' returned "
            f"non-physical a={a!r} at h={h} m"
        )
    return a


def mach(velocity_mps: float, altitude_m: float, profile_id: str = DEFAULT_PROFILE_ID) -> float:
    """Mach number = |v| / a(h) using the table speed-of-sound at ``altitude_m``."""
    v = float(velocity_mps)
    if not math.isfinite(v):
        raise AtmosphereLookupError(
            f"atmosphere_lookup.mach: non-finite velocity {velocity_mps!r}"
        )
    return v / speed_of_sound(altitude_m, profile_id)


def q_bar(altitude_m: float, velocity_mps: float, profile_id: str = DEFAULT_PROFILE_ID) -> float:
    """Dynamic pressure q̄ = ½·ρ(h)·v² in Pa using the profile density."""
    v = float(velocity_mps)
    if not math.isfinite(v):
        raise AtmosphereLookupError(
            f"atmosphere_lookup.q_bar: non-finite velocity {velocity_mps!r}"
        )
    return 0.5 * density(altitude_m, profile_id) * v * v


def profile_sha256(profile_id: str = DEFAULT_PROFILE_ID) -> str:
    """Committed SHA-256 seal of a profile's atmosphere table CSV (Rule #67/#68).

    Returns the lowercase hex digest recorded in the profile's
    ``provenance.yaml`` — the SAME seal ``load_profile`` verifies against the
    live CSV bytes before building the model. Stamped into gain-table sidecars
    (J-ATM-UNIFY.4.4) so a run can detect a design built against a
    since-changed climatology (profile mismatch → ``RunWarning`` / 422 in
    J-ATM-UNIFY.4.5).

    Fail-loud (Rule #13) on an unknown / unsealed profile. The
    ``LEGACY_EXP_PROFILE_ID`` sentinel is a formula, not a sealed table, and is
    rejected here — it is a reader-side default for pre-4.4 tables that carry no
    profile field, never a value a live design stamps.

    Determinism (Rule #20): a pure function of the frozen, sealed CSV bytes.
    """
    if profile_id == LEGACY_EXP_PROFILE_ID:
        raise AtmosphereLookupError(
            f"atmosphere_lookup.profile_sha256: {LEGACY_EXP_PROFILE_ID!r} is a "
            "legacy-exp sentinel (no sealed table) — not a stampable profile"
        )
    # Lazy import mirrors ``load_profile`` (presets does not import this module).
    from m13_py.server import presets  # noqa: PLC0415

    try:
        _cols, prov = presets._load_atmosphere_profile_raw(profile_id)
    except Exception as exc:  # noqa: BLE001 - re-raise as a typed design error
        raise AtmosphereLookupError(
            f"atmosphere_lookup.profile_sha256: failed to load profile "
            f"'{profile_id}': {exc}"
        ) from exc
    # Layered profiles consume multiple sealed files. Prefer the bundle seal
    # so gain/design provenance covers every runtime input; ordinary one-file
    # profiles keep their historical CSV seal unchanged.
    sha = str(
        prov.get("bundle_sha256") or prov.get("sha256", "")
    ).strip().lower()
    if not sha:
        raise AtmosphereLookupError(
            f"atmosphere_lookup.profile_sha256: profile '{profile_id}' has no "
            "sha256 seal in provenance.yaml (Rule #67)"
        )
    return sha
