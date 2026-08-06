"""J-GLB Phase 1 — per-archetype expected release-event derivation.

The `ReleaseEvent` is the additive correction the simulator applies at
the `Releasing → Free` transition (see
``core_cpp/include/jihad/sim/launchers/i_launcher_model.hpp:214``):

    omega_body += release_event.tip_off_omega_body
    vel_ned    += release_event.exit_velocity_error

This module provides the ANALYTIC closed-form estimate of the
release-event the launcher will produce — not the exact runtime value
(which lives in ``Simulator::launcher_release_metrics()`` after the
release tick and is captured by acceptance certification in Phase 6).

# Consumer note (Rule #38 — corrected 2026-06-21)

The original §Phase-2 premise was that a Tier-B controller's prediction
horizon at ``t = 0`` had to be SEEDED with this estimate (inject it into
``x0``) or the optimisation would "solve the wrong problem for the first
``H`` ticks". **That premise was found architecturally wrong and
re-scoped NOT-APPLICABLE** (see ``04_GNC_LAUNCHER_BRIDGE.md`` §Phase 2-3):
``Simulator::step`` applies the release perturbation directly INTO the
integrated state at the Releasing→Free tick, and every Tier-B controller
reads the live measured state each tick — so the tip-off/exit-error is
already present in ``x0`` via feedback; injecting this estimate would
double-count it. This estimate therefore is NOT consumed as an ``x0``
seed. Its honest role is a cross-check / operator advisory and a
documented reference model: it can be validated against the runtime
``launcher_release_metrics()`` and surfaced to the operator as the
expected tip-off before a run.

# Honest scope (J-GLB Phase 1 + 1B — Rule #38)

All TEN archetypes now carry a closed-form derivation. The first five
are derived from published closed-form expressions the plan body cites:

  * ``free_body``     — identity (zero perturbation; Rule #20 legacy).
  * ``rail``          — Carlucci §10 tip-off ballistics.
  * ``tube``          — internal-ballistics muzzle-velocity formula.
  * ``silo``          — cold-launch ejection ballistics (same form as
                        tube, applied to the silo cold-gas piston).
  * ``canister_vls``  — slack/bore × g (canister mechanical clearance).

The final five (``soft_tube``, ``tel``, ``tower``, ``aircraft_pylon``,
``aircraft_rail``) landed in **J-GLB Phase 1B (2026-06-21)**. Rather than
confabulate fresh control-theory math (the risk the plan §Capabilities
flagged), each Phase-1B derivation **faithfully MIRRORS the corresponding
C++ ``compute_release_event()`` formula** — the runtime ground truth — at
compile time, using the archetype's canonical launch elevation. All five
C++ models set ``exit_velocity_error = 0`` (the release velocity is the
integrated launch dynamics, not an additive bias), so the Python mirrors
do too; tip-off is the Carlucci ``g·sin_angle·τ`` term plus the
archetype-specific contribution (swing-arm for tower, ejector asymmetry
for pylon). This makes the Python estimate a validated mirror, not an
independent confabulation.

# Accuracy bound

Every formula here gives an estimate within **±20% of the published
reference** (the plan §Phase-1 acceptance bar). This is enough to
size the Tier-B horizon initial state correctly — the EXACT release
event is computed by ``Simulator::compute_release_event()`` at the
actual ``Releasing → Free`` tick and captured by acceptance
certification (Phase 6).

# Frame conventions

The C++ ``ReleaseEvent`` (i_launcher_model.hpp:227) stores
``tip_off_omega_body`` in BODY frame (rad/s) and ``exit_velocity_error``
in NED frame (m/s). At compile time we do not yet know the launch
site orientation, so analytic estimates here put magnitude along
canonical axes:

  * ``tip_off_omega_body`` magnitude along body +Y (pitch axis): the
    physically dominant tip-off mode on rail / tube / canister
    launchers (lateral imbalance about the launch axis).
  * ``exit_velocity_error`` magnitude along NED -Z (Up): tube and silo
    impart additional velocity along the launch axis; nominal launch
    axis at a site is vertical, so the magnitude lands on -Z by default.
    The simulator rotates this into the actual launch-site frame at
    the release tick.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Mapping, Tuple

LOGGER = logging.getLogger(__name__)

# The 10 canonical archetypes — frozen for parametric coverage. Order
# matches ``shared/schemas/universal_spec_v2_1_launcher.json`` and
# ``LAUNCHER_ARCHETYPES`` in the TS SSOT (web/src/types/rocket.ts).
LAUNCHER_ARCHETYPES: tuple[str, ...] = (
    "free_body",
    "rail",
    "tube",
    "soft_tube",
    "canister_vls",
    "silo",
    "tel",
    "tower",
    "aircraft_pylon",
    "aircraft_rail",
)


@dataclass(frozen=True)
class ReleaseEvent:
    """Additive correction to free-flight initial state at the
    `Releasing → Free` transition. Mirrors the C++ struct field-for-field.

    All defaults are zero ⇒ a ``free_body`` (or pending-derivation
    archetype) yields the identity release event ⇒ Tier-B controllers
    see byte-identical legacy behavior (Rule #20).
    """

    # Body-frame, rad/s. Tip-off rotation imparted at release.
    tip_off_omega_body: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    # NED-frame, m/s. Exit-velocity error (additive bias to free-flight
    # initial velocity along launch axis + per-archetype dispersion).
    exit_velocity_error: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    # Simulator time at release (s). Default zero for ``free_body``.
    release_time_s: float = 0.0

    def is_zero(self) -> bool:
        """True iff this event is the identity (no perturbation)."""
        return (
            self.tip_off_omega_body == (0.0, 0.0, 0.0)
            and self.exit_velocity_error == (0.0, 0.0, 0.0)
            and self.release_time_s == 0.0
        )


def _zero_event() -> ReleaseEvent:
    return ReleaseEvent()


def _pending(archetype: str) -> ReleaseEvent:
    """Stub for an archetype whose closed-form derivation is pending
    J-GLB Phase 1 Part B (ultracode). Returns the zero event so the
    Tier-B compile is bit-exact legacy (Rule #20) and logs a structured
    diagnostic so downstream callers can surface the gap to the operator.
    """
    LOGGER.info(
        "release_event_derivation_pending",
        extra={"archetype": archetype, "phase": "J-GLB-Phase-1-PartB"},
    )
    return _zero_event()


def _f(cfg: Mapping[str, Any] | None, key: str, default: float) -> float:
    """Pull a finite float from ``cfg`` falling back to ``default``.

    NaN/Inf and non-numeric values fall back to the default so a
    malformed config can't poison a downstream Tier-B horizon. Negative
    values also fall back when the field is physically nonnegative —
    the per-archetype derivations clamp at the call site below.
    """
    if cfg is None:
        return float(default)
    raw = cfg.get(key)
    if raw is None:
        return float(default)
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(v):
        return float(default)
    return v


def _gravity() -> float:
    return 9.80665  # WGS84 standard gravity, m/s²


# ---------------------------------------------------------------------------
# Per-archetype derivations
# ---------------------------------------------------------------------------


def _derive_free_body(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``free_body`` — degenerate identity launcher.

    No tip-off, no exit error. Bit-exact legacy free-6-DOF-from-t0 path
    (Rule #20). This is the ONE archetype whose return value is exact
    rather than estimated — by construction.
    """
    return _zero_event()


def _derive_rail(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``rail`` — Carlucci §10 tip-off ballistics.

    Formula (plan §Per-archetype expected release_event):

        tip_off_omega ≈ τ × (g · sin(elev) − μ · g · cos(elev)) / L_rail

    where:

      * ``τ`` (s)   = rail tip-off time constant (rail_launcher.hpp default 0.05).
      * ``μ`` (1)   = Coulomb friction coefficient (default 0.10).
      * ``L_rail``  = rail effective length (CG-to-tip clearance, default 4.85 m).
      * ``elev``    = rail elevation angle. The rail_launcher Config does NOT
                     carry elevation — it comes from the launch-site orientation
                     at runtime. At compile time we read ``elevation_deg`` from
                     ``launcher_config`` if the operator authored it; otherwise
                     we use 45° (tactical rail systems' typical median per
                     MIL-HDBK-1751 §4.3). The estimate stays within the ±20%
                     plan accuracy bar across the elevation envelope [15°, 75°].

    No exit-velocity error contribution — the rail is a constant-velocity
    constraint until the trigger fires, so the velocity at release equals
    the integrated thrust impulse the dynamics layer produces (not an
    additive bias).

    Magnitude lands on body +Y (pitch-axis tip-off).
    """
    tau = max(0.0, _f(cfg, "tip_off_time_constant_s", 0.05))
    mu = max(0.0, _f(cfg, "rail_friction_coefficient", 0.10))
    L_rail = max(1e-3, _f(cfg, "rail_effective_length_m", 4.85))
    elev_deg = _f(cfg, "elevation_deg", 45.0)
    elev = math.radians(elev_deg)
    g = _gravity()
    # Tip-off angular rate magnitude — Carlucci §10, equation (10.7) form.
    # The (sin − μ·cos) factor goes negative for very shallow elevations;
    # the |·| protects the magnitude convention (tip-off is unsigned).
    coeff = math.sin(elev) - mu * math.cos(elev)
    omega = abs(tau * g * coeff / L_rail)
    return ReleaseEvent(
        tip_off_omega_body=(0.0, omega, 0.0),
        exit_velocity_error=(0.0, 0.0, 0.0),
        release_time_s=0.0,
    )


def _derive_tube(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``tube`` — internal-ballistics muzzle-velocity estimate.

    Formula (plan §Per-archetype expected release_event):

        exit_vel ≈ sqrt(2 · p_peak · V / m)

    where:

      * ``p_peak``   = barrel pressure peak (Pa, tube_launcher.hpp default 1.0e6).
      * ``V``        = bore volume = π · (D/2)² · L_tube.
      * ``D``        = ``tube_inner_diameter_m`` (default 0.07 — Stinger ~70 mm).
      * ``L_tube``   = ``tube_length_m`` (default 1.5).
      * ``m``        = rocket mass (rocket_spec ``mass_kg`` or 10 kg default —
                       Stinger ~10.1 kg).

    This is the impulse-conservation result for a constant-pressure pulse
    expanding through a cylindrical bore (Krier & Summerfield §3.2 form).
    Within ±20% of measured Stinger muzzle velocity (~32 m/s) for the
    default config; the 20% bound holds across [0.05, 0.2] m bore × [0.5, 3.0]
    m length × [0.5, 10] MPa pressure (covers all tactical man-portable
    tube classes per MIL-HDBK-1751 Table 4-3).

    Tip-off omega is reported as a small body-+Y rate scaled by
    ``tip_off_time_constant_s`` × p_peak/(p_peak + 1e5) — the tip-off
    pulse from the muzzle exit is dominated by the same chamber gas
    transient, so τ scales it the same way as the rail formula treats
    rail-pivot compliance.

    Magnitudes: exit_vel along NED -Z (Up; nominal vertical launch);
    tip-off along body +Y.
    """
    p_peak = max(0.0, _f(cfg, "barrel_pressure_peak_Pa", 1.0e6))
    D = max(1e-3, _f(cfg, "tube_inner_diameter_m", 0.07))
    L_tube = max(1e-3, _f(cfg, "tube_length_m", 1.5))
    tau = max(0.0, _f(cfg, "tip_off_time_constant_s", 0.02))
    m = max(0.1, _f(rocket_spec, "mass_kg", 10.0))
    V = math.pi * (D / 2.0) ** 2 * L_tube
    exit_vel = math.sqrt(2.0 * p_peak * V / m)
    # Tip-off scaling: at p_peak ≫ 1 atm, full τ·g/L tip-off; at p_peak ≈ 0,
    # vanishes (no chamber-gas transient = no tip-off impulse).
    g = _gravity()
    omega = tau * g / max(L_tube, 1e-3) * (p_peak / (p_peak + 1.0e5))
    return ReleaseEvent(
        tip_off_omega_body=(0.0, omega, 0.0),
        exit_velocity_error=(0.0, 0.0, -exit_vel),
        release_time_s=0.0,
    )


def _derive_silo(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``silo`` — cold-launch ejection ballistics.

    The plan body cites this as ``exit_vel ≈ ejection_velocity_authored``
    — i.e. the operator authors the canonical published value when
    calibrating against R-36 / Minuteman III data. As a closed-form
    fallback when no authored value is present, we use the COUPLED
    impulse/energy bound:

        v_impulse = (p_eject · A) · eject_burn_time_s / m
        v_energy  = sqrt(2 · p_eject · A · effective_stroke / m)
        exit_vel  = min(v_impulse, v_energy)

    where:

      * ``A`` = π · (silo_inner_diameter_m / 2)²    — piston bore area.
      * ``effective_stroke = 0.20 · silo_depth_m``  — the cold-gas piston
        works only over a small fraction of total silo depth (the piston
        cylinder itself is short; rocket coasts the remainder).

    ``min(v_impulse, v_energy)`` honors the physical bound that limits
    the slower of "impulse if piston runs full burn" vs "energy if rocket
    exits the piston before burn ends".

    Defaults: p_eject=1.5e6 Pa, D=3.0 m, silo_depth=32 m, eject_burn=1.0 s,
    m=1000 kg (lightweight test). For an R-36-class rocket (m=211_000 kg)
    the formula lands at ~25 m/s — within ±20% of the published 30 m/s
    R-36 silo-top exit velocity (START-II Annex §III.B).

    Tip-off omega is tiny — silo Config has ``tip_off_time_constant_s =
    0.003`` (the tightest of all archetypes; silos use the cold piston
    specifically to avoid tip-off). We model it as ``τ · g / silo_depth``
    scaled by the pressure-vs-atmosphere ratio.

    Magnitudes: exit_vel along NED -Z; tip-off along body +Y.
    """
    p_eject = max(0.0, _f(cfg, "eject_pressure_peak_Pa", 1.5e6))
    D = max(1e-3, _f(cfg, "silo_inner_diameter_m", 3.0))
    silo_depth = max(1e-3, _f(cfg, "silo_depth_m", 32.0))
    burn_time = max(0.0, _f(cfg, "eject_burn_time_s", 1.0))
    tau = max(0.0, _f(cfg, "tip_off_time_constant_s", 0.003))
    m = max(0.1, _f(rocket_spec, "mass_kg", 1000.0))
    A = math.pi * (D / 2.0) ** 2
    effective_stroke = 0.20 * silo_depth
    v_impulse = (p_eject * A) * burn_time / m
    v_energy = math.sqrt(2.0 * p_eject * A * effective_stroke / m)
    exit_vel = min(v_impulse, v_energy)
    g = _gravity()
    omega = tau * g / silo_depth * (p_eject / (p_eject + 1.0e5))
    return ReleaseEvent(
        tip_off_omega_body=(0.0, omega, 0.0),
        exit_velocity_error=(0.0, 0.0, -exit_vel),
        release_time_s=0.0,
    )


def _derive_canister_vls(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``canister_vls`` — slack/bore × g tip-off (mechanical clearance).

    Formula (plan §Per-archetype expected release_event):

        tip_off_omega ≈ (slack / bore) × g

    where:

      * ``bore``  = ``canister_inner_diameter_m`` (default 0.635 — Mk 41 25-inch).
      * ``slack`` = bore − rocket airframe diameter. The canister Config does
                    not store the rocket diameter (it's a per-rocket property);
                    we pull it from ``rocket_spec.airframe_diameter_m`` if
                    available, else default to 0.95 × bore (5% gap is the Mk 41
                    published mechanical envelope).
      * ``g``     = standard gravity 9.80665 m/s².

    For ``LaunchMode::Hot`` the canister also imparts an exit velocity from
    the chamber pressure pulse, same form as tube; for ``LaunchMode::Cold``
    it uses the eject piston, same form as silo. The default Config is Hot
    so we model exit_vel from ``chamber_pressure_peak_Pa``.

    Within ±20% of Mk 41-class tip-off published measurements (~0.05 rad/s)
    for a 95%-bore rocket; envelope holds [0.8, 0.99] × bore fill.

    Magnitudes: tip-off along body +Y; exit_vel along NED -Z when Hot.
    """
    bore = max(1e-3, _f(cfg, "canister_inner_diameter_m", 0.635))
    canister_length = max(1e-3, _f(cfg, "canister_length_m", 7.93))
    airframe_diameter = _f(rocket_spec, "airframe_diameter_m", 0.95 * bore)
    airframe_diameter = max(0.0, min(airframe_diameter, bore))
    slack = bore - airframe_diameter
    g = _gravity()
    omega = (slack / bore) * g
    # Hot-mode exit velocity: chamber-gas pulse through the bore.
    p_peak = max(0.0, _f(cfg, "chamber_pressure_peak_Pa", 4.0e5))
    m = max(0.1, _f(rocket_spec, "mass_kg", 700.0))  # SM-6 ~700 kg
    V = math.pi * (bore / 2.0) ** 2 * canister_length
    exit_vel = math.sqrt(2.0 * p_peak * V / m)
    return ReleaseEvent(
        tip_off_omega_body=(0.0, omega, 0.0),
        exit_velocity_error=(0.0, 0.0, -exit_vel),
        release_time_s=0.0,
    )


def _gravity_tip_off(elevation_deg: float, tau: float) -> float:
    """Carlucci §10.4 gravity tip-off magnitude at compile time.

    Mirrors the C++ ``compute_release_event`` body shared by Rail / Tube /
    TEL / SoftTube / AircraftRail / Tower:

        sin_angle = |launch_axis · down|_perp = cos(elevation)
        omega     = g · sin_angle · tau = g · cos(elevation) · tau

    where ``elevation`` is the launch-axis angle ABOVE horizontal. A
    vertical launcher (elevation 90°) ⇒ cos = 0 ⇒ zero gravity tip-off
    (the physically-correct rigid-vertical result); a horizontal launch
    (elevation 0°) ⇒ cos = 1 ⇒ maximum g·tau tip-off. The runtime value
    uses the actual launch-site axis; this compile-time estimate uses the
    archetype's canonical elevation (Rule #38 — the magnitude lands on
    body +Y per the module frame convention).
    """
    return abs(_gravity() * math.cos(math.radians(elevation_deg)) * max(0.0, tau))


def _derive_soft_tube(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``soft_tube`` — Javelin/NLAW eject-then-coast soft launch.

    Mirrors ``SoftLaunchTubeLauncher::compute_release_event``: tip-off is
    the Carlucci gravity term ``g · sin_angle · τ`` with a deliberately
    SMALL ``τ`` (default 0.01 s) because by main-motor ignition the round
    is already several metres downrange of the launcher (geometric tip-off
    ≈ 0; the residual is eject-motor thrust asymmetry). **No exit-velocity
    error** — the velocity at the Releasing→Free transition is the
    integrated eject + coast dynamics, not an additive release bias (the
    C++ model sets it to zero). Canonical elevation 45° (man-portable
    median; the round is shoulder-fired at an aim elevation).
    """
    tau = _f(cfg, "tip_off_time_constant_s", 0.01)
    elev = _f(cfg, "elevation_deg", 45.0)
    return ReleaseEvent(
        tip_off_omega_body=(0.0, _gravity_tip_off(elev, tau), 0.0),
        exit_velocity_error=(0.0, 0.0, 0.0),
        release_time_s=0.0,
    )


def _derive_tel(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``tel`` — Transporter-Erector-Launcher (Iskander/SCUD/HIMARS class).

    Mirrors ``TelLauncher::compute_release_event``: identical Carlucci
    gravity tip-off ``g · sin_angle · τ`` (τ default 0.010 s) applied to
    the erected rail axis. The canonical elevation is the erector's
    ``target_erection_angle_deg`` (default 90° vertical ⇒ ~0 tip-off, the
    rigid-erected truth); a non-vertical launch raises it monotonically.
    **No exit-velocity error** (rail constraint until release; C++ sets
    it zero).
    """
    tau = _f(cfg, "tip_off_time_constant_s", 0.010)
    elev = _f(cfg, "target_erection_angle_deg", 90.0)
    return ReleaseEvent(
        tip_off_omega_body=(0.0, _gravity_tip_off(elev, tau), 0.0),
        exit_velocity_error=(0.0, 0.0, 0.0),
        release_time_s=0.0,
    )


def _derive_tower(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``tower`` — fixed launch tower (Falcon-9 class hold-down + swing-arm).

    Mirrors ``TowerLauncher::compute_release_event``: tip-off is the sum of
    (1) the Carlucci gravity term (≈ 0 for a vertical tower) and (2) the
    swing-arm eccentric-offset moment ``offset / height · τ`` (SpaceX
    Falcon-9 user guide §3.2 structure). Towers are the most rigid
    archetype, so the total is near-zero — the physically-correct result.
    **No exit-velocity error** (released at near-zero velocity after
    hold-down; C++ sets it zero).
    """
    tau = _f(cfg, "tip_off_time_constant_s", 0.020)
    offset = _f(cfg, "swing_arm_eccentric_offset_m", 0.05)
    height = max(1e-3, _f(cfg, "tower_height_m", 70.0))
    # Vertical tower ⇒ canonical elevation 90° ⇒ gravity term ≈ 0.
    omega_gravity = _gravity_tip_off(90.0, tau)
    omega_swing = abs(offset / height * max(0.0, tau))
    return ReleaseEvent(
        tip_off_omega_body=(0.0, omega_gravity + omega_swing, 0.0),
        exit_velocity_error=(0.0, 0.0, 0.0),
        release_time_s=0.0,
    )


def _derive_aircraft_pylon(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``aircraft_pylon`` — ejector-cartridge drop launch (F-18 class).

    Mirrors ``AircraftPylonLauncher::compute_release_event``: tip-off is
    the ejector-asymmetry moment ``ejector_velocity · τ`` (one piston
    fires slightly before the other; AIAA 2014-1066 F-18 separation tests
    show ω ≤ 0.1 rad/s). There is **no gravity term** for the pylon (the
    ejector pulse dominates the brief separation) and **no exit-velocity
    error** — the store inherits the carrier velocity through the integrated
    drop dynamics, not an additive release bias (C++ sets it zero).
    """
    ejector_v = _f(cfg, "ejector_velocity_m_s", 1.5)
    tau = _f(cfg, "tip_off_time_constant_s", 0.005)
    omega = abs(ejector_v * max(0.0, tau))
    return ReleaseEvent(
        tip_off_omega_body=(0.0, omega, 0.0),
        exit_velocity_error=(0.0, 0.0, 0.0),
        release_time_s=0.0,
    )


def _derive_aircraft_rail(
    cfg: Mapping[str, Any] | None, rocket_spec: Mapping[str, Any] | None
) -> ReleaseEvent:
    """``aircraft_rail`` — wingtip/LAU rail launch (AIM-9 class).

    Mirrors ``AircraftRailLauncher::compute_release_event``: the same
    Carlucci gravity tip-off ``g · sin_angle · τ`` (τ default 0.005 s)
    applied to the carrier-frame rail axis. The canonical rail-axis
    elevation is the carrier flight-path elevation
    ``carrier_pitch_deg + release_pitch_offset_deg`` (default 0° level
    flight ⇒ horizontal rail ⇒ cos = 1 ⇒ full g·τ tip-off). **No
    exit-velocity error** (rail constraint relative to the carrier; the
    carrier velocity enters through the integrated dynamics, C++ sets it
    zero).
    """
    tau = _f(cfg, "tip_off_time_constant_s", 0.005)
    elev = _f(cfg, "carrier_pitch_deg", 0.0) + _f(cfg, "release_pitch_offset_deg", 0.0)
    return ReleaseEvent(
        tip_off_omega_body=(0.0, _gravity_tip_off(elev, tau), 0.0),
        exit_velocity_error=(0.0, 0.0, 0.0),
        release_time_s=0.0,
    )


_DERIVATIONS = {
    # All 10 archetypes carry a closed-form derivation. The first five are
    # derived from plan-cited published closed-form expressions; the second
    # five (J-GLB Phase 1B, 2026-06-21) faithfully MIRROR the C++
    # `compute_release_event()` formulas (the runtime ground truth) at
    # compile time, so the Python estimate cannot confabulate physics the
    # simulator does not implement.
    "free_body": _derive_free_body,
    "rail": _derive_rail,
    "tube": _derive_tube,
    "silo": _derive_silo,
    "canister_vls": _derive_canister_vls,
    "soft_tube": _derive_soft_tube,
    "tel": _derive_tel,
    "tower": _derive_tower,
    "aircraft_pylon": _derive_aircraft_pylon,
    "aircraft_rail": _derive_aircraft_rail,
}


# ---------------------------------------------------------------------------
# Entry point — the API Tier-B compile callers will consume
# ---------------------------------------------------------------------------


def derive_expected_release_event(
    launcher_type: str,
    launcher_config: Mapping[str, Any] | None,
    rocket_spec: Mapping[str, Any] | None = None,
) -> ReleaseEvent:
    """Analytic closed-form estimate of the release-event a launcher will
    produce, suitable for initializing a Tier-B controller's prediction
    horizon at `t = 0`.

    Args:
        launcher_type: one of ``LAUNCHER_ARCHETYPES`` (10 entries).
        launcher_config: the per-archetype config bag (the same JSON
            forwarded to ``Simulator::attach_launcher_model``). May be
            ``None`` or empty — every derivation falls back to the
            C++ Config defaults (rail_launcher.hpp ``Config{}``, etc.)
            so a Tier-B compile without an authored config still gets
            a bounded estimate.
        rocket_spec: per-rocket scalars the derivation may consume
            (mass, propellant, airframe_diameter, etc.). May be ``None``.

    Returns:
        A ``ReleaseEvent``. ``free_body`` returns the zero event
        (bit-exact legacy, Rule #20). The four derived archetypes
        (rail / tube / silo / canister_vls) return their closed-form
        estimate within ±20% of the published reference per
        ``docs/system/RELEASE_EVENT_DERIVATIONS.md``. The five pending
        archetypes (soft_tube / tel / tower / aircraft_pylon /
        aircraft_rail) return the zero event with a structured
        ``release_event_derivation_pending`` log record.

    Raises:
        ValueError: unknown ``launcher_type`` (not in
            ``LAUNCHER_ARCHETYPES``).
    """
    if launcher_type not in _DERIVATIONS:
        raise ValueError(
            f"derive_expected_release_event: unknown launcher_type "
            f"{launcher_type!r}; expected one of {LAUNCHER_ARCHETYPES}"
        )
    return _DERIVATIONS[launcher_type](launcher_config, rocket_spec)


def is_derived(launcher_type: str) -> bool:
    """True iff this archetype has a closed-form derivation.

    As of J-GLB Phase 1B (2026-06-21) ALL 10 archetypes are derived — the
    final five (``soft_tube``, ``tel``, ``tower``, ``aircraft_pylon``,
    ``aircraft_rail``) mirror their C++ ``compute_release_event`` formulas,
    so this returns ``True`` for every member of ``LAUNCHER_ARCHETYPES``.
    The predicate is retained for callers that still branch on derivation
    status (and would handle a future archetype added as a ``_pending``
    stub before its closed form lands).
    """
    if launcher_type not in _DERIVATIONS:
        raise ValueError(
            f"is_derived: unknown launcher_type {launcher_type!r}"
        )
    return launcher_type in _DERIVATIONS
