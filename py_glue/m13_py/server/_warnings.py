"""Sandbox Mode — Centralised warning collection for run requests.

Reframes Rule #18 (physics-architecture coupling) + Rule #32 (physical
envelope) violations from HTTP 422 blocks into ``RunResponse.warnings[]``
entries. The run proceeds and the user sees the physical consequence
in Stage 4. The strict mode (``RunRequest.strict_physics_check=True``)
reproduces pre-J-R7.34 behaviour for certification pipelines: any
warning of severity ``"error"`` is escalated to HTTP 422.

The seam between the upstream validators (``_physics_compat.py``,
``docs/system/PHYSICAL_ENVELOPE.yaml``) and the endpoint layer
(``app.py::run_sim``). Validators stay policy-free ("this is wrong");
the policy ("…and we reject" vs "…but we run") lives here.

Disciplines respected:
* Rule #13 (Fail-Loud): every ``except`` either re-raises or returns
  a structured warning. No silent swallow.
* Rule #20 (Determinism): the warnings list is deterministic for the
  same input. No wall clock, no RNG, no hidden state.
* Rule #22 (Maintainability): all functions < 50 LOC. The envelope
  loader is inlined today (3 hardcoded Page 1.2 mappings) and will
  be extracted to a shared helper once a second consumer appears.

@req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #13 Rule #18 Rule #32
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from fastapi import HTTPException
from pydantic import Field

from ._aliasing import CamelAliasModel
from ._audience import audience
from .actuator_realization import assess_allocation_realization
from .enums.flight_phase_generated import flight_phase_category  # J-APE Rule #18
from ._physics_compat import (
    PhysicsIncompatibleError,
    validate_stabilization_for_family,
)
from .vehicle_taxonomy_generated import FAMILY_LAUNCHERS  # J-R7.63 Rule #18


# ---------------------------------------------------------------------------
# Monte-Carlo sampling-error advisory (Zarchan Ch.4 — Noise Analysis).
#
# Ch.4: "large errors in the standard-deviation estimate occur when there are
# less than 20 samples"; "50 runs sufficient in the tradeoff between running
# time and numerical accuracy"; ">100 needed for ≤5%". The sample-σ scatter is
# SE(σ) ≈ σ/√(2(n-1)). The defaults are 50 (J-R7.48), but the override floors
# (dispersion n_samples ≥ 4, batch/harness seeds ≥ 1) are intentionally
# permissive for fast smoke previews (R7.34 sandbox). This advisory surfaces
# the statistical risk of a low override WITHOUT blocking it (Rule #13 / #34).
# ---------------------------------------------------------------------------
MC_LARGE_ERROR_FLOOR = 20   # Zarchan Ch.4 "fewer than 20 ⇒ large σ errors"
MC_RECOMMENDED_N = 50       # Zarchan Ch.4 "sufficient" tradeoff


def monte_carlo_sampling_advisory(
    n_samples: int, *, quantity: str = "sample"
) -> Optional[str]:
    """Return a Zarchan Ch.4 advisory string when a Monte-Carlo run count is
    below the 20-sample floor, else ``None``.

    Non-blocking by design (the caller surfaces it as an advisory, not a 422):
    low counts are legitimate for a quick preview, but the σ/CEP estimate is
    statistically unreliable and the operator must be told (not silently
    handed a noisy number). Deterministic; no wall clock, no RNG (Rule #20).
    """
    if n_samples >= MC_LARGE_ERROR_FLOOR:
        return None
    se_pct = 100.0 / math.sqrt(2.0 * max(n_samples - 1, 1))
    return (
        f"Monte-Carlo {quantity} count {n_samples} is below the Zarchan Ch.4 "
        f"floor of {MC_LARGE_ERROR_FLOOR} — the σ/CEP estimate is statistically "
        f"unreliable (sample-σ scatter ≈ ±{se_pct:.0f}%). Use ≥ "
        f"{MC_RECOMMENDED_N} for ≈±10%, ≥ 100 for ≈±5%. Low counts are fine "
        f"for a quick preview, not for an acceptance decision."
    )


def monte_carlo_result_advisory(
    *,
    n_runs: int,
    n_valid: int,
    raw_finite_miss_m: Sequence[float],
    n_unreliable: int,
    finite_impact_count: int,
    bivariate_cep_available: bool,
) -> Optional[str]:
    """Compose sampling, invalid-trial, outlier, and CEP-regime disclosures."""
    messages: List[str] = []
    sampling = monte_carlo_sampling_advisory(n_valid, quantity="valid run")
    if sampling is not None:
        messages.append(sampling)
    if n_unreliable:
        messages.append(
            f"Excluded {n_unreliable} of {n_runs} trial(s) from acceptance "
            "statistics because their RunResponse was unreliable; their raw "
            "miss values remain available for diagnosis."
        )
    finite = sorted(
        float(value) for value in raw_finite_miss_m if math.isfinite(float(value))
    )
    if len(finite) >= 3:
        median = finite[len(finite) // 2]
        maximum = finite[-1]
        if maximum > max(5.0 * max(median, 1.0), median + 100.0):
            messages.append(
                f"Catastrophic-tail advisory: maximum miss {maximum:.3f} m is "
                f"more than five times the median {median:.3f} m. Do not treat "
                "mean/standard deviation as a stable Gaussian summary."
            )
    if finite_impact_count >= 2 and not bivariate_cep_available:
        messages.append(
            "miss_cep_bivariate_m is unavailable because the observed 2-D "
            "dispersion is degenerate or violates the Schultz/Pearson axis-"
            "ratio validity bound (σmin/σmax ≥ 0.3). Use the empirical radial "
            "P50 and raw impact_xy_m; do not infer a parametric CEP."
        )
    return " ".join(messages) if messages else None


# Severity vocabulary, mirrored by ``RunWarningSeverity`` in
# ``web/src/api/sim.ts``. Drift between the two sides fails Rule #14.
WarningSeverity = Literal["info", "warn", "error"]


class RunWarning(CamelAliasModel):
    """A non-blocking advisory attached to a run response.

    Severity policy:
    * ``info`` — educational, no design concern.
    * ``warn`` — probable design issue; run proceeds.
    * ``error`` — severe. In default mode ships in ``warnings[]``;
      in strict mode (cert pipeline) triggers HTTP 422. J-R7.34.5
      emits no ``error`` warnings today; see
      ``MOCK_DEBT.yaml::warning-severity-error-no-blocking``.

    @req SR-DSN-SANDBOX-WARN-004
    """

    rule: str = Field(
        ..., description="Stable rule id, e.g. 'rule-18'.",
        **audience("operator"),
    )
    severity: WarningSeverity = Field(
        "warn", description="info | warn | error.",
        **audience("operator"),
    )
    message: str = Field(
        ..., description="Human-readable, ~80 chars.",
        **audience("operator"),
    )
    details: Dict[str, Any] = Field(
        default_factory=dict, description="Rule-specific structured payload.",
        **audience("operator"),
    )


def collect_physics_warnings(
    *,
    family: Optional[str],
    stabilization_mode: str,
) -> List[RunWarning]:
    """Rule #18 check — non-blocking. Returns 0 or 1 warning.

    Wraps :func:`_physics_compat.validate_stabilization_for_family`
    and converts the rejection into a ``warn``-severity warning.
    ``family=None`` skips the check (bit-exact with pre-J-R7.34
    behaviour — the upstream validator handles ``None`` by returning).

    Rule #13: the only exception caught is the well-known
    ``PhysicsIncompatibleError``. Any other exception (corrupt registry,
    missing taxonomy module) MUST propagate so the operator sees a
    500 rather than a silently empty list. We do NOT swallow unknown
    failures here.

    @req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #18
    """
    try:
        validate_stabilization_for_family(family, stabilization_mode)
    except PhysicsIncompatibleError as exc:
        return [RunWarning(
            rule="rule-18",
            severity="warn",
            message=(
                f"stabilization_mode={exc.stabilization_mode!r} is not "
                f"typical for family={exc.family!r}. Allowed for this "
                f"family: {sorted(exc.allowed_modes)}. The run will "
                "proceed; observe acceptance metrics in Stage 4."
            ),
            details=exc.to_detail(),
        )]
    return []


# ---------------------------------------------------------------------------
# Launch-site vs terrain sanity (RC1a/RC1c — underground-launch disclosure).
#
# The schema validator (schemas.py::_resolve_geodetic_target) only checks the
# MSL↔HAE geoid conversion; it never compares the authored launch altitude
# against the SRTM terrain at that lat/lon. So a site authored below its own
# terrain (e.g. a pad at 2250 m MSL where SRTM reads 2255 m ⇒ 5 m underground)
# starts the ECEF integrator with ground_clearance(t0) < 0 and — because the
# departure latch inits false for a buried start — is silently integrated out
# of the hole. This collector surfaces the burial as an operator-facing error
# (Rule #13 fail-loud, Rule #36 provenance, Rule #74 cross-field). Only the ECEF
# route-DEM ground-stop path has a terrain datum; flat-NED and the constant-shell
# ECEF compatibility path have none, so the caller passes terrain_ground_hae_m
# =None and the check is skipped (Rule #20: those runs stay bit-exact).
#
# A launch site cannot sit below the ground it lifts off from: this is invalid
# DATA (like NaN), not an explorable physics choice, so app.py always blocks it
# in BOTH sandbox and strict via ``raise_if_launch_below_terrain`` — unlike the
# Rule #18/#32 advisories which ship non-blocking in sandbox.
# ---------------------------------------------------------------------------

# Sub-metre pad structure + WGS-84 inverse-transform residual are tolerated; a
# deeper mismatch is a genuine site/terrain inconsistency the operator must
# resolve. Mirrors core_cpp kLaunchBelowGroundToleranceM (Rule #14 parity).
LAUNCH_BELOW_TERRAIN_TOLERANCE_M = 1.0
LAUNCH_BELOW_TERRAIN_RULE = "rule-74-launch-site-below-terrain"


def collect_launch_site_terrain_warnings(
    *,
    launch_altitude_hae_m: Optional[float],
    terrain_ground_hae_m: Optional[float],
    tolerance_m: float = LAUNCH_BELOW_TERRAIN_TOLERANCE_M,
) -> List[RunWarning]:
    """Return 1 ``error`` warning when the launch site is below its terrain.

    Pure + deterministic (Rule #20): the caller (app.py) performs the SRTM
    terrain lookup and passes the two HAE floats already resolved through the
    SAME EGM96 geoid conversion, so the undulation cancels and ``below_terrain_m``
    is the true burial depth. ``terrain_ground_hae_m=None`` (no terrain datum —
    flat-NED, or the ECEF constant-shell compatibility path) skips the check, as
    do non-finite inputs (the simulator's own finite guards own poisoned data —
    Rule #13). Returns at most one warning.

    @req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #36 Rule #74
    """
    if launch_altitude_hae_m is None or terrain_ground_hae_m is None:
        return []
    if not (math.isfinite(launch_altitude_hae_m)
            and math.isfinite(terrain_ground_hae_m)):
        return []
    below_terrain_m = float(terrain_ground_hae_m) - float(launch_altitude_hae_m)
    if below_terrain_m <= tolerance_m:
        return []
    return [RunWarning(
        rule=LAUNCH_BELOW_TERRAIN_RULE,
        severity="error",
        message=(
            f"Launch site is {below_terrain_m:.1f} m below the terrain at its "
            f"lat/lon (site {float(launch_altitude_hae_m):.1f} m HAE, terrain "
            f"{float(terrain_ground_hae_m):.1f} m HAE). The vehicle would start "
            "underground. Raise launch_altitude_m to the terrain height or move "
            "the launch site."
        ),
        details={
            "launch_altitude_hae_m": float(launch_altitude_hae_m),
            "terrain_ground_hae_m": float(terrain_ground_hae_m),
            "below_terrain_m": below_terrain_m,
            "tolerance_m": float(tolerance_m),
            "rule": "Rule #13 + Rule #36 + Rule #74",
        },
    )]


def raise_if_launch_below_terrain(warnings: List[RunWarning]) -> None:
    """Always block a below-terrain launch (both sandbox and strict).

    A site below its own terrain is invalid DATA, not a sandbox-explorable
    physics choice, so — unlike :func:`maybe_raise_on_strict` which fires only
    under strict mode — this rejects in every mode. Kept as the single decision
    site for the burial rule. Deterministic; no-op when no burial warning is
    present (Rule #20).

    @req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #74
    """
    blockers = [w for w in warnings if w.rule == LAUNCH_BELOW_TERRAIN_RULE]
    if not blockers:
        return
    raise HTTPException(
        status_code=422,
        detail={
            "reason": "launch_site_below_terrain",
            "warnings": [w.model_dump(by_alias=True) for w in blockers],
        },
    )
# CONTROL_INCOMPATIBLE_BY_CLASS (Rule #18 per-law baseline — the wizard
# grey-out and this run-path warning MUST agree, Rule #14/#18). Only the
# CATASTROPHIC direction: a controller too weak for the airframe's stability
# class. pid-cascade handles a statically STABLE airframe only; three-loop has
# limited gain margin (stable + marginal, not unstable).
#
# NOTE (J-R7.SLICE-QABTHAH1.5, control-types campaign — historical context):
# LQR / H∞ / linear-MPC / SMC / NMPC did NOT intercept with PN/APN guidance
# — but the EXACT cause was a COMMAND-TYPE MISMATCH, not "untuned gains":
# PN/APN emit an ACCELERATION command (accel_cmd_ned), while those controllers
# are PURE ATTITUDE regulators that consume ONLY quat_cmd, and no
# accel→attitude converter existed between guidance and autopilot
# (closed_loop_runner.cpp passes the command straight through). So they
# received no command they understood → hold the current attitude → miss
# (LQR 72 m, MPC 22 m, SMC 319 m, H∞ 66 m, INDI 246 m vs three-loop 3.5 m /
# pid-cascade 2.9 m hit — the latter two consume accel_cmd directly).
#
# J-R7.SLICE-QABTHAH1.6 (layer 1 — the accel→attitude adapter) closed the
# COMMAND-TYPE MISMATCH: AccelToAttitudeAutopilot wraps the attitude family
# and applies the SAME quat_from_body_x(accel_cmd_ned, nav.quat) conversion
# PIDCascade uses. J-R7.CH7.16/.17 (layer 2 — design-from-aero for
# LQR/MPC/H∞) + J-R7.CH7.SMC-REW (layer 2 SMC, 2026-07-01 — real-inertia
# equivalent control + gyroscopic decoupling) closed the GAIN layer. The
# H7 entry `advanced-controller-no-accel-to-attitude-adapter` is now CLOSED
# — all four attitude regulators (LQR / linear-MPC / H∞ / SMC) intercept on
# the validated Qabthah1 boresight geometry (lqr is an unrelated xfail:
# program-owned handoff transient, see lqr-design-from-aero-program-handoff-
# divergence).
# J-NCS.A1 (2026-06-05) — `passthrough` joins as a too-weak controller for
# marginal + unstable airframes: zero moment on a statically unstable rocket
# = divergent attitude (the passive aerodynamic stability the operator is
# trusting does not exist). Rev 3 correction: the founding plan briefly
# proposed `_CONTROL_REQUIRED_CLASSIFICATION` as a separate sibling, but the
# actual canonical name is `_CONTROL_INCOMPATIBLE_BY_CLASS` — same structural
# shape as the TS sibling `useAlgorithmRegistry.ts::
# CONTROL_INCOMPATIBLE_BY_CLASS` (Rule #14 parity, structural-exactly).
#
# J-RULE18-SEVERITY (2026-08-01, Rule #15 root-cause + Rule #34) — the value
# shape gained a severity, `{class: (severity, frozenset(controllers))}`,
# because the two classes assert PHYSICALLY DIFFERENT things and only one of
# them is a hard incompatibility:
#
#   * ``unstable`` ⇒ SM < 0 ⇒ C_mα > 0 ⇒ the open-loop pitch/yaw pole sits in
#     the RIGHT half-plane. The airframe diverges unaided, and neither a
#     cascade of SISO loops nor zero commanded moment carries a defensible
#     margin against that. Stays ``severity="error"`` — strict must reject it.
#
#   * ``marginal`` ⇒ SM ∈ [0, 1) caliber ⇒ C_mα ≤ 0 ⇒ the pole is in the LEFT
#     half-plane: the aerodynamic restoring moment EXISTS, it is merely
#     smaller than one caliber. That 1.0-caliber boundary (see
#     ``tools/compute_rocket_stability.py::_classify``) is an UNGUIDED
#     model-rocketry rule of thumb — the standard for an airframe that must
#     fly itself with no controller at all. A GUIDED airframe is deliberately
#     flown at low margin because it buys agility, and the closed-loop poles
#     are set by the controller, not by the passive margin. Declaring a tuned
#     PID "too weak" on that basis contradicts measured 6-DOF evidence:
#     Qabthah1 (SM = +0.715 cal, C_mα = −9.759 /rad) reaches 90 % of the
#     altitude setpoint at 4.06 s with 10.15 % overshoot (⇒ ζ ≈ 0.59) and
#     stays inside ±2 % from 7.51 s on `pid-cascade` — which is also its own
#     catalog-recommended controller. So ``marginal`` is ``severity="warn"``:
#     the reduced margin is real information for the reviewer, never a 422.
#
# The classification alone therefore no longer BLOCKS; only a genuinely
# right-half-plane airframe does.
_CONTROL_INCOMPATIBLE_BY_CLASS: Dict[str, Tuple[str, frozenset]] = {
    "marginal": ("warn", frozenset({"pid-cascade", "passthrough"})),
    "unstable": ("error", frozenset({"pid-cascade", "three-loop", "passthrough"})),
}


def collect_controller_compatibility_warnings(
    *,
    control_backend: Optional[str],
    classification: Optional[str],
) -> List[RunWarning]:
    """Rule #18 (controller ↔ airframe stability class) — non-blocking.

    The controller analogue of :func:`collect_launcher_compatibility_warnings`:
    when the operator pairs a controller too weak for the rocket's DERIVED
    stability class, surface it. ``classification`` comes from the catalog
    ``stability.classification`` (Barrowman, ``tools/compute_rocket_stability.py``)
    via ``rockets.rocket_stability_classification`` — the SAME source the Stage
    3.4 wizard filter reads, so the grey-out and this warning agree (Rule #14).

    Severity comes from :data:`_CONTROL_INCOMPATIBLE_BY_CLASS` and carries the
    physical claim (J-RULE18-SEVERITY — see that table's rationale):

    * ``unstable`` (right-half-plane airframe) ⇒ ``error`` → ships in
      ``warnings[]`` in sandbox (run proceeds, operator sees the note in Stage
      4) and escalates to HTTP 422 under ``strict_physics_check``;
    * ``marginal`` (positive but sub-caliber margin) ⇒ ``warn`` → ships in
      ``warnings[]`` and NEVER escalates; the airframe is statically stable, so
      controller adequacy is a measured closed-loop question, not a lookup.

    Deterministic; no wall clock, no RNG (Rule #20). Skipped (returns ``[]``)
    when ``control_backend`` / ``classification`` is None or the combo is
    compatible.

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #34
    """
    if not isinstance(control_backend, str) or not isinstance(classification, str):
        return []
    entry = _CONTROL_INCOMPATIBLE_BY_CLASS.get(classification)
    if entry is None:
        return []
    severity, incompatible = entry
    if control_backend not in incompatible:
        return []
    if severity == "error":
        message = (
            f"control_backend={control_backend!r} is too weak for a "
            f"{classification!r} airframe: a negative static margin puts the "
            f"open-loop attitude pole in the right half-plane, so the airframe "
            f"diverges unaided. Pick a full-state controller (lqr / h-infinity "
            f"/ sliding-mode-control / dynamic-inversion). The run proceeds "
            f"(sandbox); strict_physics_check rejects this combo."
        )
    else:
        message = (
            f"control_backend={control_backend!r} on a {classification!r} "
            f"airframe: the static margin is POSITIVE but below the 1-caliber "
            f"unguided rule of thumb, so the airframe is statically stable yet "
            f"lightly damped. Advisory only — verify the closed-loop damping / "
            f"overshoot in the acceptance report; a full-state controller (lqr "
            f"/ h-infinity / sliding-mode-control / dynamic-inversion) buys "
            f"more margin. Never blocks, including under strict_physics_check."
        )
    return [RunWarning(
        rule="rule-18-controller",
        severity=severity,
        message=message,
        details={
            "control_backend": control_backend,
            "classification": classification,
            "incompatible_controllers": sorted(incompatible),
            # J-RULE18-SEVERITY — makes the block/advise decision machine-
            # readable for consumers that must not treat the two alike
            # (e.g. tools/gnc_design_campaign.py::_physics_ok).
            "blocking": severity == "error",
        },
    )]


# Rule #18 (guidance ↔ actuator) — guidance laws that REQUIRE a specific
# actuator. Bang-Bang RCS guidance (Wertz §18.6) commands DISCRETE on/off
# thruster pulses; only an rcs / blended allocator provides reaction-control
# thrusters to realize them. (Engineering declaration, mirroring
# `_CONTROL_INCOMPATIBLE_BY_CLASS` above — a future refactor may source both
# from the algorithm registry.)
_GUIDANCE_REQUIRED_ACTUATOR: Dict[str, tuple] = {
    "bang-bang": ("rcs", "blended"),
}


def collect_allocator_realization_warnings(
    *,
    allocation_backend: Optional[str],
    rcs_model_attached: bool,
    active_steering_command: bool,
) -> List[RunWarning]:
    """Expose allocator commands that the simulator plant cannot consume."""

    if allocation_backend is None:
        return []
    realization = assess_allocation_realization(
        allocation_backend,
        rcs_model_attached=rcs_model_attached,
    )
    if realization.status == "passive" and active_steering_command:
        reason = (
            "an active guidance/control chain is paired with the passive "
            "ballistic allocator, so every steering moment is discarded"
        )
    elif realization.unbacked_channels:
        reason = realization.reason or "allocator has unbacked command channels"
    else:
        return []
    return [RunWarning(
        rule="rule-111-actuator-realization",
        severity="error",
        message=(
            f"allocation_backend={allocation_backend!r} is not fully realized: "
            f"{reason}. The run may proceed only in sandbox with this explicit "
            "warning; strict_physics_check rejects it."
        ),
        details={
            "allocation_backend": allocation_backend,
            "status": realization.status,
            "configured_channels": list(realization.configured_channels),
            "plant_backed_channels": list(realization.plant_backed_channels),
            "unbacked_channels": list(realization.unbacked_channels),
            "active_steering_command": active_steering_command,
        },
    )]


def collect_guidance_actuator_compatibility_warnings(
    *,
    allocation_backend: Optional[str],
    guidance_backend: Optional[str] = None,
    guidance_program: Optional[list] = None,
) -> List[RunWarning]:
    """Rule #18 (guidance ↔ actuator) — non-blocking.

    The guidance analogue of :func:`collect_controller_compatibility_warnings`:
    some guidance laws require a specific actuator. Bang-Bang **RCS** guidance
    (Wertz §18.6) commands DISCRETE on/off thruster pulses — a fin / TVC-only
    allocator cannot realize them as intended (the ``U_max`` default + the on/off
    switching assume reaction-control thrusters). Warn when the selected guidance
    needs an actuator the allocation backend (Stage 3.5) does not provide.

    J-GNC-FP (plan §5.1) — the legacy ``guidance_per_phase`` surface is
    REMOVED; the two remaining guidance-selection surfaces are the authored
    ``guidance_program`` segments and the single ``guidance_backend``.

    Severity ``error`` → ships in ``warnings[]`` in sandbox (run proceeds), and
    escalates to HTTP 422 under ``strict_physics_check`` via
    :func:`maybe_raise_on_strict`. Deterministic; no wall clock / RNG (Rule #20).
    Skipped (``[]``) when inputs are None or the combo is compatible.

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #34
    """
    alloc = allocation_backend if isinstance(allocation_backend, str) else "fins"
    out: List[RunWarning] = []
    seen: set = set()
    pairs: list = []
    # J-GNC-PROGRAM — the Rule #18 check must reach the authored guidance
    # program's segments (each {law_id, guard}) AND the single
    # ``guidance_backend`` (the one-law fallback path).
    if guidance_program:
        for idx, seg in enumerate(guidance_program):
            law = seg.get("law_id") if isinstance(seg, dict) \
                else getattr(seg, "law_id", None)
            if isinstance(law, str):
                pairs.append((f"segment {idx}", law))
    if isinstance(guidance_backend, str):
        pairs.append(("all", guidance_backend))
    for phase, law in pairs:
        if not isinstance(law, str) or law in seen:
            continue
        needed = _GUIDANCE_REQUIRED_ACTUATOR.get(law)
        if needed and alloc not in needed:
            seen.add(law)
            out.append(RunWarning(
                rule="rule-18-guidance-actuator",
                severity="error",
                message=(
                    f"guidance {law!r} (phase {phase!r}) needs a reaction-control "
                    f"actuator (discrete thrusters), but allocation_backend="
                    f"{alloc!r} provides none — the on/off RCS commands cannot be "
                    f"realized as intended. Pick an 'rcs' / 'blended' allocator "
                    f"(Page 3.5), or a continuous guidance law. The run proceeds "
                    f"(sandbox); strict_physics_check rejects this combo."
                ),
                details={
                    "guidance": law,
                    "phase": phase,
                    "allocation_backend": alloc,
                    "required_actuator": sorted(needed),
                },
            ))
    return out


# J-LGB (Launcher→GNC Bridge, Rule #18 + Rule #41) — launcher-archetype ↔
# guidance compatibility. SSOT-mirrored by the frontend
# `useAlgorithmRegistry.LAUNCHER_NON_VERTICAL_RELEASE` +
# `GUIDANCE_REQUIRES_VERTICAL_LAUNCH` (Rule #14 — keep the two in lock-step).
#
# Archetypes that release the airframe NON-vertically (the launcher/carrier
# controls the initial attitude, not a commanded vertical climb):
#   * aircraft_pylon / aircraft_rail — air-launched, carrier sets attitude;
#   * soft_tube — Javelin/Spike soft-eject + free-fall before ignition (the
#     airframe falls to its ballistic attitude, not a vertical gravity turn).
_LAUNCHER_NON_VERTICAL_RELEASE = frozenset(
    {"aircraft_pylon", "aircraft_rail", "soft_tube"}
)

# Boost-phase guidance laws that assume a FREE vertical launch — a free
# gravity-turn pitch program. Pairing one with a non-vertical-release archetype
# fights the launcher's release condition (Rule #41 quantity-handoff: the launch
# attitude the launcher establishes should CONTINUE into boost guidance, not be
# overwritten by an assumed-vertical program).
_GUIDANCE_REQUIRES_VERTICAL_LAUNCH = frozenset({"pitch-program", "gravity-turn"})


def collect_launcher_guidance_warnings(
    *,
    launcher_type: Optional[str],
    guidance_backend: Optional[str] = None,
    guidance_program: Optional[list] = None,
) -> List[RunWarning]:
    """Rule #18 (launcher ↔ guidance) + Rule #41 — non-blocking.

    The launcher-archetype analogue of
    :func:`collect_guidance_actuator_compatibility_warnings`: a boost-phase
    guidance law that assumes a FREE vertical launch (``pitch-program`` /
    ``gravity-turn``) is physically misapplied when the launcher releases the
    airframe non-vertically (aircraft pylon/rail, soft-eject tube) — the
    launcher already controls the initial attitude (Rule #41 quantity handoff),
    so a free pitch program fights the release condition instead of flying it.

    The QUANTITATIVE archetype → reference-trajectory effect (how much a 30°
    rail launch shifts the optimal boost pitch) is DEFERRED — it needs an
    aerospace-validated effect model, not a fabricated one (Rule #36; the J-LGB
    plan's risk table forbids shipping an unvalidated effect model). This
    collector is the operator-visible compatibility note only.

    Severity ``error`` → ships in ``warnings[]`` in sandbox (run proceeds), and
    escalates to HTTP 422 under ``strict_physics_check`` via
    :func:`maybe_raise_on_strict`. Deterministic; no wall clock / RNG (Rule #20).
    Skipped (``[]``) when ``launcher_type`` is None / free_body / a
    vertical-release archetype, or when no boost-phase vertical-launch law is
    selected.

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #41
    """
    if (
        not isinstance(launcher_type, str)
        or launcher_type not in _LAUNCHER_NON_VERTICAL_RELEASE
    ):
        return []
    out: List[RunWarning] = []
    seen: set = set()
    pairs: list = []
    # Same dual-surface reach as the actuator collector: the authored guidance
    # program segments AND the single guidance_backend fallback path.
    if guidance_program:
        for idx, seg in enumerate(guidance_program):
            law = seg.get("law_id") if isinstance(seg, dict) \
                else getattr(seg, "law_id", None)
            if isinstance(law, str):
                pairs.append((f"segment {idx}", law))
    if isinstance(guidance_backend, str):
        pairs.append(("all", guidance_backend))
    for phase, law in pairs:
        if not isinstance(law, str) or law in seen:
            continue
        if law not in _GUIDANCE_REQUIRES_VERTICAL_LAUNCH:
            continue
        seen.add(law)
        out.append(RunWarning(
            rule="rule-18-launcher-guidance",
            severity="error",
            message=(
                f"guidance {law!r} (phase {phase!r}) assumes a free vertical "
                f"launch, but launcher_type={launcher_type!r} releases the "
                f"airframe non-vertically — the launcher already sets the "
                f"initial attitude, so a free pitch program fights the release "
                f"condition. Prefer a terminal-homing / waypoint law, or set "
                f"the launch attitude on Page 2.3. The run proceeds (sandbox); "
                f"strict_physics_check rejects this combo."
            ),
            details={
                "guidance": law,
                "phase": phase,
                "launcher_type": launcher_type,
            },
        ))
    return out


# J-ATH — the propulsion kinds that can hold a cruise speed (continuous throttle).
_AUTOTHROTTLE_AIR_BREATHING_KINDS = frozenset(
    {"turbofan", "turbojet", "ramjet", "scramjet"}
)


def collect_autothrottle_applicability_warnings(
    *,
    autothrottle_enabled: bool,
    propulsion_override_kind: Optional[str],
) -> List[RunWarning]:
    """Rule #18 (autothrottle ↔ propulsion) — non-blocking.

    Speed-hold autothrottle modulates the engine throttle each tick to hold a
    cruise Mach — it only makes sense for an AIR-BREATHING engine (turbofan /
    turbojet / ramjet / scramjet) which throttles continuously. A rocket
    (solid / liquid / hybrid) burns its charge in one shot — there is no
    throttle to hold a speed. The C++ runner already gates the autothrottle off
    on a non-air-breathing engine (silent no-op); this surfaces it to the
    operator so a selected option is never silently ignored (Rule #36).

    Severity ``error`` → ships in ``warnings[]`` in sandbox (run proceeds, the
    autothrottle is simply inert), and escalates to HTTP 422 under
    ``strict_physics_check`` via :func:`maybe_raise_on_strict`. Skipped (``[]``)
    when autothrottle is off or the propulsion is air-breathing. Deterministic;
    no wall clock / RNG (Rule #20).

    @req SR-CTL-AUTOTHROTTLE-001 SR-DSN-SANDBOX-WARN-004 Rule #18 Rule #36
    """
    if not autothrottle_enabled:
        return []
    kind = (
        propulsion_override_kind
        if isinstance(propulsion_override_kind, str)
        else None
    )
    if kind in _AUTOTHROTTLE_AIR_BREATHING_KINDS:
        return []  # compatible — the autothrottle will engage
    return [RunWarning(
        rule="rule-18-autothrottle-propulsion",
        severity="error",
        message=(
            f"autothrottle (speed-hold) is enabled, but the propulsion "
            f"({kind or 'solid / rocket'}) is not air-breathing — a rocket "
            f"burns its charge in one shot and has no throttle to hold a cruise "
            f"speed, so the autothrottle is IGNORED. Use a turbofan / turbojet / "
            f"ramjet / scramjet propulsion, or disable autothrottle. The run "
            f"proceeds (sandbox); strict_physics_check rejects this combo."
        ),
        details={"propulsion_kind": kind or "rocket", "autothrottle_enabled": True},
    )]


# J-STAGE3-CONSISTENCY.G9 — Cruise altitude-hold ↔ propulsion.kind (Rule #18).
#
# The mirror of `_AUTOTHROTTLE_AIR_BREATHING_KINDS`. Speed-hold (autothrottle)
# modulates THROTTLE to hold a cruise Mach; altitude-hold (cruise / glide
# guidance) commands ANGLE OF ATTACK (lift) to fly level at a set altitude
# band. The lift-managed altitude hold requires SUSTAINED thrust to overcome
# drag at level cruise — only an air-breathing engine throttles continuously
# at the cruise duty cycle a level hold demands. A rocket (solid / liquid /
# hybrid) burns its charge in one shot and CANNOT sustain a level hold; the
# C++ CruiseGuidance law degrades to "hold the captured-handoff altitude"
# silently. Surface that to the operator (Rule #36) so the cruise-altitude
# slider on Page 3.3 is never silently inert.
_CRUISE_ALTITUDE_AIR_BREATHING_KINDS = _AUTOTHROTTLE_AIR_BREATHING_KINDS


def collect_cruise_altitude_applicability_warnings(
    *,
    cruise_altitude_m: Optional[float],
    sea_skim_altitude_m: Optional[float],
    propulsion_override_kind: Optional[str],
) -> List[RunWarning]:
    """Rule #18 (cruise altitude-hold ↔ propulsion) — non-blocking.

    Cruise altitude-hold (the `cruise` / `glide` guidance laws) commands the
    angle of attack (lift) needed to fly level at a set altitude band before
    the terminal dive. Holding a level cruise also requires SUSTAINED thrust
    to balance drag — only an air-breathing engine (turbofan / turbojet /
    ramjet / scramjet) throttles continuously at the duty cycle a level hold
    demands. A rocket burns its charge in one shot and CANNOT sustain a level
    altitude band — the C++ ``CruiseGuidance`` law degrades to the captured-
    handoff altitude silently. Surface that to the operator (Rule #36).

    Mirror of :func:`collect_autothrottle_applicability_warnings`:
    severity ``error`` → ships in ``warnings[]`` in sandbox (run proceeds, the
    cruise-altitude command is simply inert), and escalates to HTTP 422 under
    ``strict_physics_check`` via :func:`maybe_raise_on_strict`. Skipped
    (``[]``) when neither cruise_altitude_m nor sea_skim_altitude_m is set, or
    when propulsion is air-breathing. Deterministic; no wall clock / RNG.

    Fires for either ``cruise_altitude_m`` or ``sea_skim_altitude_m`` (the
    sea-skim is just a low cruise altitude — same physics, same dependency on
    a sustained engine). Only ONE warning is emitted even if both are set, to
    keep the operator-facing surface uncluttered.

    @req SR-GUI-CRUISE-001 SR-DSN-SANDBOX-WARN-004 Rule #18 Rule #36
    """
    has_cruise = cruise_altitude_m is not None and isinstance(
        cruise_altitude_m, (int, float)
    )
    has_sea_skim = sea_skim_altitude_m is not None and isinstance(
        sea_skim_altitude_m, (int, float)
    )
    if not (has_cruise or has_sea_skim):
        return []
    kind = (
        propulsion_override_kind
        if isinstance(propulsion_override_kind, str)
        else None
    )
    if kind in _CRUISE_ALTITUDE_AIR_BREATHING_KINDS:
        return []  # compatible — the cruise guidance can hold the band
    # Compose a human-readable summary of which knob is active. The
    # operator can have one or both set; mention both honestly.
    knobs: List[str] = []
    if has_cruise:
        knobs.append(f"cruise_altitude_m={cruise_altitude_m}")
    if has_sea_skim:
        knobs.append(f"sea_skim_altitude_m={sea_skim_altitude_m}")
    knobs_text = " + ".join(knobs)
    return [RunWarning(
        rule="rule-18-cruise-altitude-propulsion",
        severity="error",
        message=(
            f"cruise altitude-hold is requested ({knobs_text}), but the "
            f"propulsion ({kind or 'solid / rocket'}) is not air-breathing — "
            f"a rocket has no throttle to sustain level cruise, so the "
            f"CruiseGuidance / GlideGuidance law cannot command a level "
            f"hold and degrades to the captured-handoff altitude (silent "
            f"no-op). Use a turbofan / turbojet / ramjet / scramjet "
            f"propulsion, or remove the cruise altitude. The run proceeds "
            f"(sandbox); strict_physics_check rejects this combo."
        ),
        details={
            "propulsion_kind": kind or "rocket",
            "cruise_altitude_m": cruise_altitude_m,
            "sea_skim_altitude_m": sea_skim_altitude_m,
        },
    )]


# Rule #18 (extended to the mission ↔ vehicle dimension) — slack before a target
# is "out of envelope" when, and only when, the catalog supplies a separately
# validated upper bound. A finite empirical sweep is an achieved benchmark,
# not proof that a guided trajectory cannot fly farther (Rule #36/#105).
_MISSION_RANGE_TOLERANCE = 1.05
_MISSION_RANGE_UPPER_BOUND_KIND = "validated_upper_bound"

# Mission-envelope statuses for an airframe the ground-launch sim model does NOT
# represent (T/W < 1, or an unpowered glide weapon) — the campaign classifies
# these as air-launch only (tools/compute_rocket_mission_envelope.py).
_AIR_LAUNCH_ONLY_STATUSES: Tuple[str, ...] = ("air_launch_required", "blocked")


def collect_mission_compatibility_warnings(
    *,
    mission_envelope: Optional[Dict[str, Any]],
    target_position_ned: Optional[Sequence[float]],
    launch_mode: Optional[str],
    rocket_id: Optional[str] = None,
) -> List[RunWarning]:
    """Rule #18 (extended) — mission target ↔ rocket reachable envelope.

    The mission analogue of :func:`collect_controller_compatibility_warnings`
    and :func:`collect_guidance_actuator_compatibility_warnings`: the "mission
    matched to rocket" check. When the operator aims a rocket at a target
    BEYOND a VALIDATED UPPER BOUND, or ground-launches an airframe the envelope marks
    ``air_launch_required`` / ``blocked``, surface it. ``mission_envelope`` is
    the empirical block (``tools/compute_rocket_mission_envelope.py`` — a live
    6-DOF flight sweep) cached in the catalog ``rocket_properties.yaml`` next to
    the Rule #18 ``stability`` block. The caller reads it via the SAME catalog
    loader the stability classification uses (``rockets._catalog`` /
    ``_load_meta_block``), so the wizard reach hint and this warning agree
    (Rule #14/#18).

    Two checks, mutually exclusive by ``status``:

    * ``status == "derived"`` + ``range_limit_kind == "validated_upper_bound"``
      + target ground range > ``max_range_m`` × 1.05
      ⇒ ``rule-18-mission-range`` (target out of envelope).
    * ``status in {"air_launch_required", "blocked"}`` + a GROUND launch
      ⇒ ``rule-18-mission-launch`` (this airframe needs an air-launch; the
      ground-launch sim model does not represent it).

    Severity ``error`` → ships in ``warnings[]`` in sandbox (run proceeds,
    operator sees the note in Stage 4) and escalates to HTTP 422 under
    ``strict_physics_check`` via :func:`maybe_raise_on_strict` (mirrors the
    controller / actuator collectors). Deterministic; no wall clock, no RNG
    (Rule #20).

    Defensive skips (return ``[]``), each explicit — Rule #13 / #15:
    * no target supplied — the check is engagement-geometry only, so a
      ballistic / no-target run is legacy-safe (bit-exact pre-J-MIS behaviour);
    * ``mission_envelope`` absent / not a dict — a synthetic preset or a rocket
      whose YAML predates the derivation (permissive, sandbox-safe; mirrors
      ``rocket_stability_classification`` returning ``None``);
    * an unrecognised ``status`` or a malformed / non-finite target position.

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #34
    """
    if target_position_ned is None:
        return []
    if not isinstance(mission_envelope, dict):
        return []
    status = mission_envelope.get("status")
    if not isinstance(status, str):
        return []
    name = rocket_id if isinstance(rocket_id, str) and rocket_id else "this airframe"

    # Check A — target beyond an explicitly validated upper bound. Legacy and
    # algorithm-v3 empirical-sweep blocks intentionally do not vote: the
    # farthest trajectory sampled is a lower-bound achievement, not an
    # exhaustive maximum. Treating it as a 422 boundary produced a proven
    # contradiction for Raj (guided 564 km success vs passive 517 km sweep).
    if status == "derived":
        if mission_envelope.get("range_limit_kind") != _MISSION_RANGE_UPPER_BOUND_KIND:
            return []
        max_range_m = mission_envelope.get("max_range_m")
        if not (isinstance(max_range_m, (int, float))
                and math.isfinite(max_range_m) and max_range_m > 0.0):
            return []  # derived block without a usable range → skip (Rule #15)
        try:
            north = float(target_position_ned[0])
            east = float(target_position_ned[1])
        except (TypeError, ValueError, IndexError):
            return []
        if not (math.isfinite(north) and math.isfinite(east)):
            return []
        # Target ground range in the NED-launch frame: √(N² + E²).
        ground_range_m = math.hypot(north, east)
        if ground_range_m <= max_range_m * _MISSION_RANGE_TOLERANCE:
            return []
        return [RunWarning(
            rule="rule-18-mission-range",
            severity="error",
            message=(
                f"target at {ground_range_m / 1000.0:.1f} km exceeds {name} "
                f"derived max range {max_range_m / 1000.0:.1f} km — out of "
                f"envelope. The run proceeds (sandbox); strict_physics_check "
                f"rejects this combo."
            ),
            details={
                "rocket": name,
                "target_range_m": round(ground_range_m, 1),
                "max_range_m": float(max_range_m),
                "tolerance": _MISSION_RANGE_TOLERANCE,
                "status": status,
            },
        )]

    # Check B — airframe needs an air-launch but a GROUND launch was requested.
    # A ground launch is launch_mode None (legacy default) or "ground"; "air" /
    # "ship" opt into a launch model that can represent the airframe.
    if status in _AIR_LAUNCH_ONLY_STATUSES and launch_mode in (None, "ground"):
        return [RunWarning(
            rule="rule-18-mission-launch",
            severity="error",
            message=(
                f"{name} mission envelope is {status!r} — it needs an "
                f"air-launch (the ground-launch model does not represent it), "
                f"but a ground launch with a target was requested. Use "
                f"launch_mode.mode='air'. The run proceeds (sandbox); "
                f"strict_physics_check rejects this combo."
            ),
            details={
                "rocket": name,
                "status": status,
                "launch_mode": launch_mode or "ground",
                "required_launch_mode": "air",
            },
        )]
    return []


def collect_unpowered_glide_launch_warnings(
    *,
    is_unpowered_glide: bool,
    launch_mode: Optional[str],
    rocket_id: Optional[str] = None,
) -> List[RunWarning]:
    """Rule #18 (G2) — an UNPOWERED glide weapon cannot ground-launch.

    A glide bomb / boost-separated HGV dart (``preset.is_unpowered_glide`` —
    derived from intrinsic physics in ``presets._build_preset_from_entry``,
    Rule #37) carries no propulsion: ground-launched it simply falls off the
    pad. The physical launch is an AIR drop (or a separate booster stage). When
    the operator requests a ground launch for such an airframe, surface it.

    Severity ``error`` → ships in ``warnings[]`` in sandbox (the run proceeds —
    the operator may want to watch it fall) and escalates to HTTP 422 under
    ``strict_physics_check`` (mirrors the other Rule #18 collectors). Distinct
    from ``rule-18-mission-launch`` (which keys on the envelope ``status`` and
    needs a target): this keys on the preset's intrinsic unpowered flag and
    fires with or without a target. Deterministic; no wall clock / RNG (#20).

    Skipped (returns ``[]``) when the preset is powered, or when an air / ship
    launch was requested (the air-launch model represents the drop).

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #34
    """
    if not is_unpowered_glide:
        return []
    if launch_mode not in (None, "ground"):
        return []  # air / ship drop is the correct launch for a glider
    name = rocket_id if isinstance(rocket_id, str) and rocket_id else "this airframe"
    return [RunWarning(
        rule="rule-18-unpowered-glide-launch",
        severity="error",
        message=(
            f"{name} is an unpowered glide weapon (no propulsion) — it cannot "
            f"ground-launch (it would fall off the pad). Drop it from a carrier "
            f"with launch_mode.mode='air'. The run proceeds (sandbox); "
            f"strict_physics_check rejects this combo."
        ),
        details={
            "rocket": name,
            "launch_mode": launch_mode or "ground",
            "required_launch_mode": "air",
            "is_unpowered_glide": True,
        },
    )]


# ---------------------------------------------------------------------------
# Rule #74 (cross-field invariant) — air-launch supersedes the operator's
# ground launch elevation.
#
# ``_initial_state_from_request`` (app.py) builds the initial quaternion from
# ``launch_pitch_deg`` + ``launch_heading_deg`` ONLY for a ground launch. For
# ``mode=="air"`` the release attitude is physically determined by the carrier
# aircraft (``carrier_pitch_deg`` + ``release_pitch_offset_deg``), so the
# ground elevation is silently dropped. That is physically correct, but SILENT:
# the operator can author an elevation on Page 2.3, switch to air-launch, and
# never learn the value did not reach the sim (Rule #74 gap + Rule #36
# provenance). This collector surfaces the supersession as a non-blocking
# ``info`` advisory whenever an operator-authored (non-default) elevation
# coincides with an air launch.
#
# Scope (Rule #38 — honest coverage): keyed on ``launch_pitch_deg`` only, NOT
# ``launch_heading_deg``. The heading is resolved from ``None`` to a concrete
# azimuth (or 0° down-range) at PARSE time by RunRequest's
# ``_aim_launch_heading_at_target`` model-validator, so by the time any run-path
# collector sees the request an authored heading is indistinguishable from the
# resolved default — flagging it would false-positive on every air launch. The
# elevation, by contrast, reaches the collector unresolved with a reliable
# default (90°), so "the operator authored an elevation" is detectable here.
# ---------------------------------------------------------------------------
# Default vertical launch pitch — mirrors ``RunRequest.launch_pitch_deg``
# (schemas.py) and ``GncConfig.launch_pitch_deg`` (gnc.py). At the default the
# operator expressed no elevation intent, so nothing meaningful is dropped and
# the advisory stays silent (avoids firing on every air launch).
_DEFAULT_LAUNCH_PITCH_DEG = 90.0
# FP-equality tolerance (Rule #27: never test floats with ``==``). A pitch
# within this band of the default counts as "not authored".
_LAUNCH_ATTITUDE_EPS_DEG = 1e-6


def collect_air_launch_attitude_override_warnings(
    *,
    launch_mode: Optional[str],
    launch_pitch_deg: float,
) -> List[RunWarning]:
    """Rule #74 — air-launch drops the ground launch elevation. Non-blocking.

    Fires a single ``info`` warning when ``mode=="air"`` AND the operator
    authored a non-default ``launch_pitch_deg`` (≠ 90°): that ground-launch
    field is superseded by the carrier release geometry, so the advisory tells
    the operator their Page 2.3 elevation did not reach the sim and why.

    Skipped (returns ``[]``) for ground / ship / ``None`` launch modes, and for
    an air launch that left the elevation at its default (nothing dropped).
    Deterministic; no wall clock / RNG (Rule #20).

    @req SR-DSN-SANDBOX-WARN-004 Rule #74 Rule #36 Rule #34
    """
    if launch_mode != "air":
        return []  # ground / ship honour launch_pitch_deg

    pitch_authored = (
        isinstance(launch_pitch_deg, (int, float))
        and math.isfinite(launch_pitch_deg)
        and abs(float(launch_pitch_deg) - _DEFAULT_LAUNCH_PITCH_DEG)
        > _LAUNCH_ATTITUDE_EPS_DEG
    )
    if not pitch_authored:
        return []  # air launch with default elevation — nothing was dropped

    return [RunWarning(
        rule="rule-74-air-launch-attitude-override",
        severity="info",
        message=(
            f"Air launch: your launch elevation "
            f"({float(launch_pitch_deg):.1f}°) does not apply — the release "
            f"attitude comes from the carrier aircraft (carrier_pitch_deg + "
            f"release_pitch_offset_deg). Set those on the air-launch panel to "
            f"change the drop attitude. The run proceeds."
        ),
        details={
            "launch_mode": "air",
            "ignored_launch_pitch_deg": float(launch_pitch_deg),
            "attitude_source": [
                "carrier_pitch_deg",
                "release_pitch_offset_deg",
            ],
        },
    )]


def collect_launcher_compatibility_warnings(
    *,
    family: Optional[str],
    launcher_type: Optional[str],
) -> List[RunWarning]:
    """Rule #18 (launcher ↔ family) — non-blocking. Returns 0 or 1 warning.

    The launch-platform analogue of :func:`collect_physics_warnings`: when the
    operator picks a launcher archetype the rocket's family is not designed for
    (Stinger ≠ VLS, Iskander ≠ aircraft pylon), surface it. The applicable set
    is DERIVED from the family via the taxonomy SSOT (``FAMILY_LAUNCHERS``).
    The catalog API and validate endpoint read the same map. Stage 2.3 keeps
    this as an operator-visible catalog recommendation, while the picker
    disables cards from the previously selected launch mode so sandbox
    experiments can intentionally leave the catalog envelope.

    Skipped (returns ``[]``) when:
      * ``launcher_type`` is ``None`` or ``free_body`` — free_body means "no
        launch constraint", always allowed (Rule #34 sandbox);
      * the family is unknown / has no derivable set (permissive, legacy-safe);
      * the launcher is in the family's applicable set.

    Severity ``error`` → ships in ``warnings[]`` in sandbox (the run proceeds,
    the operator sees the doctrine note in Stage 4) and escalates to HTTP 422
    only under ``strict_physics_check`` (the pre-Sandbox Rule #18 hard-block
    intent — ``_validate_launcher_compatibility`` is the explicit-validate
    equivalent). Deterministic; no wall clock, no RNG (Rule #20).

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #34
    """
    if not isinstance(launcher_type, str) or launcher_type == "free_body":
        return []
    if not isinstance(family, str):
        return []
    applicable = FAMILY_LAUNCHERS.get(family)
    if not applicable:
        return []  # unknown / missing family → permissive (legacy-safe)
    if launcher_type in applicable:
        return []
    return [RunWarning(
        rule="rule-18-launcher",
        severity="error",
        message=(
            f"launcher_type={launcher_type!r} is not applicable to family="
            f"{family!r}. Applicable launchers: {list(applicable)}. The run "
            "proceeds (sandbox); strict_physics_check rejects this combo."
        ),
        details={
            "family": family,
            "launcher_type": launcher_type,
            "applicable_launchers": list(applicable),
        },
    )]


# Page 1.2 founding-scope envelope mappings (Rule #32). Maps a payload
# path to the bound in ``PHYSICAL_ENVELOPE.yaml``. Today Pydantic
# ``Field(ge, le)`` gates these at parse time → collector is a no-op
# for default callers. The seam ships now so Sandbox follow-ups that
# relax the Pydantic bounds get warnings for free.
# Schema: (path_in_payload, registry_id, min, max, units).
#
# J-R7.36.8 — Added `dt` (sim-integration-dt envelope) per Zarchan Ch.1
# audit Gap #6. Pre-J-R7.36.8 `RunRequest.dt` used `gt=0.0` only
# (Rule #32 half-check anti-pattern) — a direct API caller could POST
# `dt=0.5` and reach the simulator. Now Pydantic rejects at parse time
# `[1e-6, 0.1]` and this seam stays dormant for default callers; if a
# future Sandbox session relaxes the Pydantic bound, the collector here
# automatically generates a `rule-32` warning that ships in
# `RunResponse.warnings[]` while letting the run proceed.
_ENVELOPE_MAPPINGS: List[Tuple[Tuple[str, ...], str, float, float, str]] = [
    (("geometry_override", "length_m"),
     "vehicle-frame-length", 0.1, 50.0, "m"),
    (("geometry_override", "diameter_m"),
     "vehicle-frame-diameter", 0.01, 5.0, "m"),
    (("geometry_override", "wall_thickness_mm"),
     "vehicle-frame-wall-thickness", 0.1, 50.0, "mm"),
    (("dt",),
     "sim-integration-dt", 1e-6, 0.1, "s"),
]


def _get_path(payload: Dict[str, Any], path: Tuple[str, ...]) -> Optional[float]:
    """Walk a nested-dict path. ``None`` = missing key (wizard didn't author)."""
    cursor: Any = payload
    for key in path:
        if not isinstance(cursor, dict):
            return None
        cursor = cursor.get(key)
        if cursor is None:
            return None
    if isinstance(cursor, (int, float)):
        return float(cursor)
    return None


def collect_envelope_warnings(*, payload: Dict[str, Any]) -> List[RunWarning]:
    """Rule #32 check — non-blocking. Returns 0+ warnings per field.

    Today this is a no-op for default callers because Pydantic
    ``Field(ge, le)`` already rejects out-of-envelope inputs at parse
    time. The seam ships now so Sandbox follow-ups that relax those
    bounds get warnings for free.

    @req SR-DSN-SANDBOX-WARN-004 Rule #32
    """
    out: List[RunWarning] = []
    for path, reg_id, lo, hi, units in _ENVELOPE_MAPPINGS:
        value = _get_path(payload, path)
        if value is None:
            continue
        if value < lo or value > hi:
            out.append(RunWarning(
                rule="rule-32",
                severity="warn",
                message=(
                    f"{'.'.join(path)}={value} {units} is outside the "
                    f"validated envelope [{lo}, {hi}] {units}. The run "
                    "will proceed but results are extrapolation; "
                    f"see PHYSICAL_ENVELOPE.yaml::{reg_id}."
                ),
                details={
                    "reason": "envelope_out_of_range",
                    "registry_id": reg_id,
                    "path": list(path),
                    "value": value,
                    "min": lo,
                    "max": hi,
                    "units": units,
                    "rule": "Rule #32",
                },
            ))
    return out


# J-R7.31.23 — Rule #16 secondary closure: silent single-stage downgrade
# detection. The Page 1.1 deep-inspection audit (2026-05-24) discovered
# the F12 hazard where an operator picks "Two-stage" on Page 1.1 but
# skips Page 1.3 propulsion authoring → `useSimStore.buildStagesOverride()`
# returns null because the fresh stage's `SOLID_DEFAULTS` triple fails
# the "not authored" check → wire payload `stages_override=null` →
# server falls back to the catalog preset (typically single-stage) →
# the sim runs a DIFFERENT physics scenario than the operator declared,
# silently. No log, no UI cue, no warning — the trajectory just looks
# "the same as single-stage" and the operator may misattribute that to
# "two-stage adds nothing".
#
# Mapping kept module-private (not exposed via __all__) because it
# encodes the canonical `CLASS_META.numStages` from the TS taxonomy in
# a single place — adding a 4th mission class requires a coordinated
# bump here AND in `vehicle_taxonomy.yaml`. Keeping it private surfaces
# any drift as a Rule #14 schema-parity CI failure.
#
# @req SR-DSN-SANDBOX-WARN-004 SR-DSN-TAXONOMY-002 Rule #16 + Rule #34
_EXPECTED_STAGE_COUNT: Dict[str, int] = {
    "single-stage": 1,
    "two-stage": 2,
    "multi-stage": 3,
}


def collect_mission_class_warnings(
    *,
    mission_class: Optional[str],
    stages_override: Optional[List[Any]],
) -> List[RunWarning]:
    """Rule #16 secondary check — non-blocking. Returns 0 or 1 warning.

    Fires when the wizard declared `mission_class in {two-stage,
    multi-stage}` but `stages_override` is null OR carries fewer
    entries than the declared mission class expects. In that case the
    server falls back to the catalog preset and the sim runs a stage
    count that may not match the operator's declaration — silent F12
    runtime-reach hazard from the Page 1.1 deep-inspection audit.

    Scope rationale:
    * `mission_class is None` ⇒ legacy / direct-catalog caller, no
      check (bit-exact pre-J-R7.31.23 behaviour).
    * `mission_class == 'single-stage'` ⇒ no check because:
        - single-stage + catalog single-stage = no mismatch (common
          happy path; firing here would spam every catalog clone)
        - single-stage + catalog multi-stage = the operator sees the
          multi-stage trajectory in Stage 4 and can self-diagnose
          (the trajectory's visible asymmetry is a strong signal)
    * `mission_class in {two-stage, multi-stage}` + adequate override
      ⇒ no check (override is honoured server-side; mismatch is the
      catalog-vs-override case which doesn't apply when override wins).

    Rule #13: every branch returns explicitly — no silent fall-through.
    Rule #20: deterministic for the same input (no wall clock, no RNG).
    Rule #34: severity `warn` so the run proceeds; the Stage 4 banner
    surfaces the warning so the operator can self-diagnose in-flow.

    @req SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
    """
    if mission_class is None:
        return []
    if mission_class not in ("two-stage", "multi-stage"):
        return []
    expected_n = _EXPECTED_STAGE_COUNT.get(mission_class)
    if expected_n is None:
        # Defensive — should not happen because the Pydantic Literal
        # already constrains `mission_class` to the 3 canonical values.
        # If it does (e.g. a future taxonomy bump that ships TS-side
        # before Python-side), skip silently rather than crash. The
        # missing entry will surface in the Rule #14 schema-parity CI
        # gate within the same release.
        return []
    actual_override_n = 0 if stages_override is None else len(stages_override)
    # `multi-stage` declares "3+ stages" (per `vehicle_taxonomy.yaml`),
    # so an override of length 4 or 5 is still valid for multi-stage —
    # only undershoot triggers the warning. Two-stage requires exactly
    # 2; both overshoot and undershoot would be suspicious but the
    # overshoot case is honoured by `_apply_stage_overrides` (extra
    # entries appended) so we only catch undershoot here.
    if actual_override_n >= expected_n:
        return []
    return [RunWarning(
        rule="rule-16-secondary",
        severity="warn",
        message=(
            f"Vehicle declared mission_class={mission_class!r} "
            f"({expected_n}+ stage(s) expected) but stages_override has "
            f"{actual_override_n} authored stage(s). The sim will fall "
            f"back to the catalog preset — actual stage count may "
            f"differ from your declaration."
        ),
        details={
            "reason": "stages_override_undermatched",
            "declared_mission_class": mission_class,
            "expected_min_stage_count": expected_n,
            "actual_stages_override_count": actual_override_n,
            "fix_hint": (
                "Open Page 1.3 and author propulsion on each stage tab "
                "(set non-default thrust/Isp/burn_time, or pick a non-"
                "solid kind). The wizard's `stages_override` only "
                "emits when EVERY stage has non-sentinel propulsion "
                "data — leaving one stage at the SOLID_DEFAULTS triple "
                "(5000 N / 240 s / 30 s) suppresses the entire "
                "override and the catalog wins."
            ),
            "rule": "Rule #16",
        },
    )]


def _resolved_stage_count(
    preset_id: Optional[str], stages_override: Optional[List[Any]]
) -> int:
    """Return the number of stages the run will actually fly.

    `stages_override` (when present) is authoritative — that's what
    `_apply_stage_overrides` rebuilds `preset.stages` from. Otherwise,
    fall back to the catalog preset's stage count. Unknown preset id
    or load failure returns 0 (no run will succeed anyway; the warning
    collector treats that as "skip" rather than crashing during
    advisory collection — Rule #13 fail-loud belongs to the run path,
    not the warning path).
    """
    if stages_override is not None and len(stages_override) >= 1:
        return len(stages_override)
    if not isinstance(preset_id, str) or not preset_id:
        return 0
    # Local import to avoid the `_warnings` → `presets` → ... → `_warnings`
    # cycle that an import-time dependency would create.
    from .presets import get_preset

    try:
        return len(get_preset(preset_id).stages)
    except KeyError:
        return 0


def collect_aero_envelope_warnings(
    *,
    envelope_exceeded_count: int,
    grid_mach_max: Optional[float] = None,
    high_mach_correction_enabled: bool = False,
) -> List[RunWarning]:
    """J-R-AERO-1-WIRE (F-AERO-1 follow-up, 2026-06-02) — surface the silent
    aero table-clamp counter to operators. Returns 0 or 1 warning.

    The C++ `AerodynamicsModel` (J-R-AERO-1) increments
    `envelope_exceeded_count_` every integration tick where
    ``mach_raw > mach_max_`` AND ``apply_high_mach_correction == false``.
    The clamp itself was the symptom (Rule #13 silent-fallback hazard, F30-
    class output-provenance gap in the aero force path); J-R-AERO-1 added
    the counter inside the model; this collector closes the wire to the
    wizard so operators see the aggregate signal.

    **Severity is ``error``** — the run proceeds with the silent clamp
    intact (Rule #20 default-bit-exact), but in strict mode the cert
    pipeline gets a 422 ("we cannot certify a run whose aero force was
    sampled at table edge instead of at mach_raw"). The R7.34 sandbox
    philosophy: by default the user keeps the run + sees a banner; the
    cert lane explicitly opts into the block. Mirror of every other
    Rule #18 / #32 collector.

    Returns ``[]`` for any of these (legacy bit-exact):
      * ``envelope_exceeded_count == 0`` — happy path.
      * ``high_mach_correction_enabled == True`` — operator already
        flipped the high-Mach correction layer on, so the clamp does
        NOT silently degrade the result (the correction layer's own
        approximation is contracted in BASELINE_REGISTRY).
      * ``envelope_exceeded_count`` is non-int (defensive — Rule #13:
        diagnostics never crash the response builder).

    The warning carries the counter, the grid Mach max (when known), and
    a suggested remediation ("extend the aero table OR enable the high-
    Mach correction layer OR switch to a vehicle whose envelope covers
    this regime"). Deterministic; no wall clock, no RNG (Rule #20).

    @req SR-AER-ENV-EXCEEDED-001 Rule #13 + Rule #16 + Rule #34 + Rule #36
    @req J-R-AERO-1-WIRE (F-AERO-1 follow-up)
    """
    try:
        count = int(envelope_exceeded_count)
    except (TypeError, ValueError):
        return []
    if count <= 0:
        return []
    if high_mach_correction_enabled:
        # The high-Mach correction layer is opt-in; when it's on the
        # operator has accepted that the simulator extrapolates above
        # the tabulated Mach axis (with documented approximation error
        # per BASELINE_REGISTRY). The clamp counter still fires for
        # diagnostic completeness, but it's no longer a silent-fallback
        # hazard — the correction is the SOURCE OF TRUTH for that regime.
        return []
    mach_max_str = (
        f"Mach {grid_mach_max:.2f}"
        if (grid_mach_max is not None and math.isfinite(grid_mach_max))
        else "the table Mach max"
    )
    return [RunWarning(
        rule="rule-13-aero-envelope-exceeded",
        severity="error",
        message=(
            f"Aero table edge silently clamped on {count} tick"
            f"{'' if count == 1 else 's'}. The simulator returned CN/CM/CA "
            f"force at {mach_max_str} instead of at the operator's mach_raw "
            f"— the result is fidelity-degraded at hypersonic speeds. "
            f"Remediation: (a) extend the aero CSV's Mach axis, "
            f"(b) enable AerodynamicsModel.apply_high_mach_correction, or "
            f"(c) pick a vehicle whose tabulated envelope covers this "
            f"flight regime."
        ),
        details={
            "reason": "aero_table_edge_silently_clamped",
            "envelope_exceeded_count": count,
            "grid_mach_max": (
                float(grid_mach_max)
                if (grid_mach_max is not None and math.isfinite(grid_mach_max))
                else None
            ),
            "high_mach_correction_enabled": bool(high_mach_correction_enabled),
            "remediation": [
                "extend_aero_csv_mach_axis",
                "enable_high_mach_correction_layer",
                "switch_vehicle_with_wider_envelope",
            ],
            "rule": "rule-13-fail-loud + rule-36-output-provenance",
            "session": "J-R-AERO-1-WIRE",
        },
    )]


def collect_output_divergence_warnings(
    *,
    divergence_detected: bool,
    divergence_reason: int,
) -> List[RunWarning]:
    """J-DIVERGE (root-cause fix) — surface numerical divergence.

    The C++ Simulator's output-plausibility guard detects a run that produces a
    physically-impossible OUTPUT — a non-finite (NaN/Inf) state, dynamic
    pressure beyond 10 MPa (≈ Mach 12 in dense air), or lateral load beyond
    100 g. This is the fingerprint of the high-Mach aero edge-clamp blowup
    (forces ∝ V² past a frozen table). When it fires, the apogee / max-Q the
    run "reached" are fabricated numerics, NOT a real measurement.

    **Severity is ``error``** — like every Rule #13 collector, the sandbox
    keeps the (truncated) run + ships this banner so the operator never
    silently reads the fabricated KPI; strict mode escalates to HTTP 422. The
    paired ``RunResponse.reliable=False`` flag blanks the KPIs to "—".

    Returns ``[]`` when the run did not diverge (happy path — bit-exact).
    Deterministic; no wall clock, no RNG (Rule #20).

    @req SR-CONS-ENVELOPE-001 Rule #13 + Rule #36
    @req J-DIVERGE (high-Mach edge-clamp root-cause fix)
    """
    if not divergence_detected:
        return []
    try:
        reason_idx = int(divergence_reason)
    except (TypeError, ValueError):
        reason_idx = 0
    reason_map = {
        1: ("non_finite", "the state vector went non-finite (NaN/Inf)"),
        2: ("max_q", "dynamic pressure exceeded 10 MPa"),
        3: ("lateral_g", "lateral load exceeded 100 g"),
    }
    key, human = reason_map.get(
        reason_idx, ("divergence", "the physics diverged numerically")
    )
    return [RunWarning(
        rule="rule-13-output-divergence",
        severity="error",
        message=(
            f"Simulation stopped because the physics diverged numerically — "
            f"{human}. The reported apogee / max-Q are NOT a trustworthy "
            f"measurement and are shown as '—'. Most often this means the "
            f"vehicle flew past its aero table's Mach ceiling; remediation: "
            f"(a) enable the high-Mach correction layer, (b) extend the aero "
            f"CSV's Mach axis, or (c) pick a vehicle whose envelope covers "
            f"this flight regime."
        ),
        details={
            "reason": "numerical_output_divergence",
            "divergence_reason": key,
            "remediation": [
                "enable_high_mach_correction_layer",
                "extend_aero_csv_mach_axis",
                "switch_vehicle_with_wider_envelope",
            ],
            "rule": "rule-13-fail-loud + rule-36-output-provenance",
            "session": "J-DIVERGE",
        },
    )]


def collect_navigation_failure_warnings(
    *,
    navigation_failed: bool,
    failure_reason: int,
) -> List[RunWarning]:
    """Surface a fail-closed navigation termination to the operator.

    A finite simulator state is not evidence that the navigation solution is
    usable.  The closed-loop runner stops before guidance, control, actuators,
    or physics advance when the estimator reports ``Failed``.  This collector
    gives that distinct termination its own durable operator-facing meaning
    instead of letting it masquerade as a short but otherwise valid run.

    @req Rule #13 Rule #33 Rule #36 Rule #110
    """
    if not navigation_failed:
        return []

    try:
        reason_idx = int(failure_reason)
    except (TypeError, ValueError):
        reason_idx = 0

    reason_map = {
        1: "non_finite_state_or_covariance",
        2: "position_envelope_exceeded",
        3: "velocity_envelope_exceeded",
        4: "covariance_envelope_exceeded",
        5: "innovation_rejection_lockout",
        6: "missing_flight_initialization",
        7: "unsupported_flight_input",
        8: "invalid_imu_measurement",
        9: "invalid_gps_measurement",
        10: "invalid_barometer_measurement",
        11: "invalid_magnetometer_measurement",
        12: "invalid_alignment_measurement",
    }
    reason = reason_map.get(reason_idx, "unspecified_navigation_failure")
    return [RunWarning(
        rule="rule-110-navigation-fail-closed",
        severity="error",
        message=(
            "Navigation became invalid, so the run stopped before guidance, "
            "control, actuator output, or another physics step. Results after "
            "the failure do not exist and acceptance KPIs are not trustworthy."
        ),
        details={
            "reason": "navigation_failed",
            "navigation_failure_reason": reason,
            "navigation_failure_reason_code": reason_idx,
            "remediation": [
                "inspect_navigation_health_trace",
                "verify_sensor_validity_and_timestamps",
                "verify_estimator_initialization_and_covariance",
            ],
            "rule": "Rule #13 + Rule #33 + Rule #36 + Rule #110",
        },
    )]


def collect_navigation_degradation_warnings(*, trace: Sequence[Any]) -> List[RunWarning]:
    """Report a run that ended with a state-valid but degraded estimator.

    ``NavigationHealth::Degraded`` deliberately does not stop flight code, but
    it must not silently remain acceptance-grade. The final diagnostic is the
    authority; transient degraded samples that recovered to Healthy do not
    invalidate the completed run.
    """
    if not trace:
        return []

    def nav_value(sample: Any, name: str, legacy_name: str, default: Any) -> Any:
        nav = getattr(sample, "nav", None)
        if nav is not None:
            return getattr(nav, name, default)
        return getattr(sample, legacy_name, default)

    final = trace[-1]
    final_health = int(nav_value(final, "health", "nav_health", 0))
    if final_health != 2:
        return []
    covariance_values = [
        float(nav_value(sample, "covariance_trace", "nav_covariance_trace", 0.0))
        for sample in trace
        if bool(nav_value(sample, "has_covariance", "nav_has_covariance", False))
    ]
    final_rejections = int(
        nav_value(final, "rejections_total", "nav_rejections_total", 0)
    )
    return [RunWarning(
        rule="rule-110-navigation-degraded",
        severity="error",
        message=(
            "Navigation finished in Degraded health. The state remained finite "
            "so the physics completed, but this run is not reliable acceptance "
            "evidence; inspect innovation rejection and covariance diagnostics."
        ),
        details={
            "reason": "navigation_degraded",
            "final_health": "degraded",
            "final_rejections_total": final_rejections,
            "final_covariance_trace": (
                covariance_values[-1] if covariance_values else None
            ),
            "max_covariance_trace": (
                max(covariance_values) if covariance_values else None
            ),
            "remediation": [
                "inspect_navigation_health_trace",
                "inspect_measurement_rejection_gates",
                "retune_sensor_noise_and_estimator_covariance",
            ],
            "rule": "Rule #13 + Rule #33 + Rule #36 + Rule #110",
        },
    )]


def collect_mass_override_multistage_warnings(
    *,
    mass_override: Optional[Any],
    preset_id: Optional[str],
    stages_override: Optional[List[Any]],
) -> List[RunWarning]:
    """F-STAGE-1 / J-R-MASS-1 (2026-06-02) — Rule #16 closure for the
    rocket-level `mass_override` ↔ multi-stage `stages_override` precedence
    policy. Returns 0 or 1 warning.

    **Precedence policy** (the "least-surprising" choice for the wizard UX):

    Per-stage `stages_override[].mass_properties` is the SINGLE SOURCE OF
    TRUTH for multi-stage rockets. Rocket-level `mass_override` is for
    SINGLE-STAGE drafts only. When BOTH are sent against a multi-stage
    run (or `mass_override` is sent alone against a catalog multi-stage
    preset), the run keeps the per-stage masses and the rocket-level
    `mass_override` is IGNORED — with this warning surfacing the drop so
    the caller is not silently misled.

    Why this policy beats the alternatives:

    * "Multiplicative bias" (scale per-stage to match rocket-level sum)
      would silently REWRITE the operator's authored per-stage values.
      The Page 1.6 tabs would show 100 kg booster but the sim flies a
      200 kg booster after rescaling — the kind of magic Rule #15 forbids.
    * "Reverse-distribute" (split rocket-level back to N stages by ratio)
      would invent proportions out of thin air. There is no canonical
      ratio; the catalog's defaults, the previous per-stage values, and
      a flat 1/N split all disagree. Picking any one is surprising.
    * "Per-stage wins + warn" (this policy) is honest: per-stage is
      authoritative for multi-stage, the warning tells API callers why
      their `mass_override` did not change the run, and the wizard's
      existing `useSimStore.ts:1801-1815` gate keeps the wire silent
      for wizard runs (the multi-stage rocket-level mass on Page 1.6 is
      a mirror of stages[0] for legacy badges, not a separate authoring
      surface — see Page16Mass.vue:222-237).

    The pre-J-R-MASS-1 behaviour silently applied `mass_override` to
    rocket-level scalars AND clobbered `stages[0]` via
    `_sync_single_stage_mass` while leaving `stages[1..N]` untouched —
    a partial application that destroyed the operator's authored stage 0
    mass without ANY signal (Rule #13 violation, F36-class quantity
    handoff discontinuity for the mass quantity).

    Scope (returns `[]` for any of these):
      * `mass_override is None` ⇒ nothing to merge, no policy question.
      * resolved stage count < 2 ⇒ single-stage path, bit-exact legacy.
      * resolved stage count unknown ⇒ skip silently; the run path will
        fail loudly elsewhere (Rule #13 — diagnostics should not crash
        when they cannot diagnose).

    Severity `warn` — the run proceeds with per-stage masses (the
    correct, less-surprising answer); strict mode does NOT 422 because
    the policy is a clean merge, not a design concern. Deterministic;
    no wall clock, no RNG (Rule #20).

    @req SR-DSN-MASS-WIRE-001 SR-DSN-MULTISTAGE-WIRE-002 Rule #13 + Rule #14 +
    @req Rule #15 + Rule #16 + Rule #34 + Rule #41 (F-STAGE-1 / J-R-MASS-1 closure)
    """
    if mass_override is None:
        return []
    n_stages = _resolved_stage_count(preset_id, stages_override)
    if n_stages < 2:
        return []
    source = (
        "wizard stages_override"
        if (stages_override is not None and len(stages_override) >= 2)
        else f"catalog preset {preset_id!r}"
    )
    return [RunWarning(
        rule="rule-16-mass-override-multistage",
        severity="warn",
        message=(
            f"mass_override is ignored on multi-stage runs "
            f"({n_stages} stages from {source}). Per-stage "
            f"stages_override[].mass_properties is the single source of "
            f"truth for multi-stage; rocket-level mass_override is for "
            f"single-stage drafts only. The run proceeds with the "
            f"per-stage masses."
        ),
        details={
            "reason": "mass_override_ignored_on_multistage",
            "resolved_stage_count": n_stages,
            "stages_source": (
                "stages_override"
                if (stages_override is not None and len(stages_override) >= 2)
                else "catalog"
            ),
            "preset_id": preset_id,
            "fix_hint": (
                "Author per-stage mass on the stage tabs of Page 1.6 "
                "(or send stages_override[].mass_properties via API). "
                "If you need to rescale the whole rocket, edit every "
                "stage tab — there is no canonical 'rescale the rocket' "
                "operation because the per-stage masses are the authored "
                "physics, not a rocket-level summary."
            ),
            "rule": "Rule #16 + Rule #41",
        },
    )]


def collect_stage_role_warnings(
    *,
    stages_override: Optional[List[Any]],
) -> List[RunWarning]:
    """Rule #16 G2 closure — non-blocking. Returns 0 or N warnings.

    Walks the wizard-authored stages and emits warnings for two distinct
    issues introduced by J-R7.31.25 (StageRole C++ wiring):

    1. **Role / propellant coherence (Rule #13 fail-loud)**: when a
       stage declares `role in {'coast', 'spacer'}` but `mass_propellant
       > 0`, the operator's intent contradicts the physical model.
       The C++ side already treats the stage as powered (because
       `has_motor = mass_propellant > 0`); the role string is metadata-
       only today. Without a warning the contradiction is silent —
       the operator's "coast" stage burns propellant for the duration
       of `burn_time_s`. With the warning surfaced in Stage 4 the
       operator self-diagnoses in-flow. Emits one `warn` per offending
       stage.

    2. **PayloadBus RCS-only physics not implemented (Rule #34
       sandbox + Rule #16 honest scope)**: when a stage declares
       `role == 'payload_bus'`, the RCS-only physics regime that the
       role implies is still tracked as `MOCK_DEBT::pbv-post-boost-
       vehicle` (open). The C++ side stores the role for telemetry +
       audit but the simulator treats the stage as a regular powered
       (or coast) stage. The warning surfaces this gap to the
       operator BEFORE they make design decisions on a trajectory
       that does not reflect the declared deployment-vehicle physics.

    Scope rationale:
    * `stages_override is None` ⇒ catalog path; no wizard authoring
      to validate. Returns `[]`. The catalog's own `role` values are
      author-vetted upstream and pass through unchanged.
    * `stages_override is []` ⇒ no stages; returns `[]`.

    Rule #13: every branch returns explicitly — no silent fall-through.
    Rule #20: deterministic for the same input (no wall clock, no RNG).
    Rule #34: severity `warn` so the run proceeds; the Stage 4 banner
    surfaces the warning for in-flow self-diagnosis.

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-MULTISTAGE-ROLE-001 Rule #16 G2
    """
    if stages_override is None:
        return []
    if not isinstance(stages_override, list) or len(stages_override) == 0:
        return []
    out: List[RunWarning] = []
    for idx, sov in enumerate(stages_override):
        if not isinstance(sov, dict):
            continue
        role = sov.get("role")
        if not isinstance(role, str) or not role:
            continue
        role_lc = role.lower()
        name = str(sov.get("name") or f"Stage {idx + 1}")
        prop_mass = sov.get("mass_propellant_kg")
        # Coherence check #1 — coast/spacer with propellant > 0
        if role_lc in ("coast", "spacer") and isinstance(prop_mass, (int, float)) and prop_mass > 0:
            out.append(RunWarning(
                rule="rule-16-g2-coherence",
                severity="warn",
                message=(
                    f"Stage {idx + 1} ('{name}') declares role={role_lc!r} "
                    f"but carries mass_propellant_kg={prop_mass:.2f}. The "
                    f"simulator will burn the propellant — the role label "
                    f"is metadata-only and does not suppress motor physics."
                ),
                details={
                    "reason": "role_propellant_mismatch",
                    "stage_index": idx,
                    "stage_name": name,
                    "declared_role": role_lc,
                    "mass_propellant_kg": float(prop_mass),
                    "fix_hint": (
                        f"Either set `mass_propellant_kg: 0` on Page 1.3 "
                        f"(the wizard's 'Coast' kind in the propulsion "
                        f"composer does this automatically) or change "
                        f"the role to one of: boost / sustain / cruise / "
                        f"terminal / kick_motor."
                    ),
                    "rule": "Rule #16 G2",
                },
            ))
        # Coherence check #2 — payload_bus RCS physics not implemented
        if role_lc == "payload_bus":
            out.append(RunWarning(
                rule="rule-16-g2-payload-bus",
                severity="warn",
                message=(
                    f"Stage {idx + 1} ('{name}') declares role='payload_bus' "
                    f"(PBV). The simulator stores the role for audit/telemetry "
                    f"but the RCS-only physics regime is not yet implemented. "
                    f"The stage will run as a regular powered/coast stage."
                ),
                details={
                    "reason": "payload_bus_physics_unimplemented",
                    "stage_index": idx,
                    "stage_name": name,
                    "declared_role": role_lc,
                    "fix_hint": (
                        "Trajectory accuracy for true PBV deployment "
                        "(dispenser logic + per-warhead RCS thrust) "
                        "requires the RCS regime tracked as "
                        "MOCK_DEBT::pbv-post-boost-vehicle. Until that "
                        "lands, treat the trajectory as upper-bound + "
                        "use a single-payload sustainer stage for "
                        "first-order accuracy."
                    ),
                    "mock_debt_id": "pbv-post-boost-vehicle",
                    "rule": "Rule #16 G2",
                },
            ))
    return out


def collect_stage_fin_count_warnings(
    *,
    stages_override: Optional[List[Any]],
) -> List[RunWarning]:
    """Rule #16 G4 — non-blocking. Returns 0 or N warnings.

    J-R8.VARIABLE-FIN (2026-06-28) — the variable-fin mixing matrix is now
    WIRED in `aerodynamics.cpp::compute_state` with geometrically correct
    branches for 3-fin (Y-tail 120°), 6-fin (60° clocking), and 8-fin
    (45° star). The Simulator builds a cmd_vec matching the actuator's
    n_actuators (3 for Y-tail, 4 for 6/8-fin channel-mapped). The
    ActuatorModel n_actuators follows the effective fin count for n_fins
    ≤ 4. This warning now serves as an informational note about the
    mixing model in use, not a "scaling only" gap.

    Scope rationale:
    * `stages_override is None` ⇒ catalog path; no wizard authoring
      to scrutinise. Returns `[]`.
    * `fin_count is None` ⇒ stage inherits the default (4) → no warning.
    * `fin_count == 4` ⇒ standard 4-fin mixing → no warning.
    * `fin_count in {3, 6, 8}` ⇒ variable-fin mixing model active →
      informational warning emitted with the mixing model description.

    Rule #13: every branch returns explicitly — no silent fall-through.
    Rule #20: deterministic for the same input.
    Rule #34: severity `warn` so the run proceeds; the Stage 4 banner
    surfaces the warning for in-flow self-diagnosis.

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-MULTISTAGE-AERO-001 Rule #16 G4
    """
    if stages_override is None:
        return []
    if not isinstance(stages_override, list) or len(stages_override) == 0:
        return []
    out: List[RunWarning] = []
    for idx, sov in enumerate(stages_override):
        if not isinstance(sov, dict):
            continue
        fc = sov.get("fin_count")
        if fc is None or not isinstance(fc, int):
            continue
        if fc == 4:
            continue
        name = str(sov.get("name") or f"Stage {idx + 1}")
        mixing_desc = {
            3: "Y-tail 120° spacing (3 actuators)",
            6: "60° clocking (4-channel pitch/yaw/roll/spare)",
            8: "45° star (4-channel pitch/yaw/roll/spare)",
        }.get(fc, f"unsupported fin_count={fc}")
        out.append(RunWarning(
            rule="rule-16-g4-fin-count-variable-mixing",
            severity="warn",
            message=(
                f"Stage {idx + 1} ('{name}') declares fin_count={fc}. "
                f"Variable-fin mixing model active: {mixing_desc}. "
                f"Aero CN scaled by fin_count/4 = {fc/4:.2f}."
            ),
            details={
                "reason": "fin_count_variable_mixing_active",
                "stage_index": idx,
                "stage_name": name,
                "declared_fin_count": fc,
                "aero_cn_scaling_factor": fc / 4.0,
                "mixing_model": mixing_desc,
                "rule": "Rule #16 G4",
            },
        ))
    return out


# ---------------------------------------------------------------------------
# F-STAGE-2 closure (J-R-STAGE-2, 2026-06-02) — separation-mode runtime partial
#
# `SeparationMode::{Hot,MIRV,Parallel}` are accepted by the Pydantic
# schema (vehicles.py / schemas.py Literal["hot","cold","fairing","mirv",
# "parallel"]) and the C++ enum (`mass_properties.hpp` Cold/Hot/Fairing/
# DropTank/MIRV/Parallel). Pre-this-session, the operator could pick any
# of the three in the wizard, the run would execute, and the C++ mass-
# properties path would silently fall back to Cold semantics — Rule #13
# silent-fallback violation, F-STAGE-2 hazard.
#
# Honest scope audit (Rule #38 — 2026-06-02, source of truth = the live
# `core_cpp/src/dynamics/mass_properties.cpp::execute_separation` +
# `core_cpp/src/sim/simulator.cpp::step` + MOCK_DEBT.yaml::mirv-payload-bus-
# runtime + MOCK_DEBT.yaml::strap-on-mass-cursor-followup closure):
#
#   * **Hot** — C++ mass-side ALIASES to Cold semantics
#     (`mass_properties.cpp:917-952` documents this explicitly: "This is
#     bit-identical to Cold semantics from the C++ side; the merge already
#     handled the overlap"). The Python-side sum-of-curves merge in
#     `presets.py::_build_propulsion` (J-R7.11.7, 2026-05-22) embeds the
#     upper-stage thrust overlap into the booster's thrust profile so the
#     trajectory IS physically correct for the catalog + standard wizard
#     paths. The runtime gap a future native-C++ branch would close:
#     tracking 2 simultaneously-active stages during the overlap window
#     (sum mass + sum thrust from BOTH stages directly in the C++ tick
#     loop, no Python pre-merge dependency). Surfaced so an operator who
#     reads the C++ mass_properties.cpp source and expects a "real" Hot
#     branch knows the trajectory came from the Python pre-merge + Cold
#     mass semantics. Tracked in
#     `MOCK_DEBT::separation-mode-hot-mirv-parallel-runtime-partial`
#     (this session) — the J-R7.11.7 entry was already closed.
#
#   * **MIRV** — C++ mass-side ALIASES to Cold semantics. The bus stage
#     drops via Cold dispatch when the trigger fires. The Python-side
#     `PayloadTrajectory` infrastructure (J-R7.11.9-S1, 2026-05-22) spawns
#     N independent ballistic sub-trajectories at the deployment event,
#     with per-payload atmospheric drag + impact detection. Sessions 2
#     (telemetry stream) + 3 (wizard authoring UI) are deferred. Per-
#     payload GUIDANCE is also deferred — the spawned payloads fly
#     pure-ballistic, not under independent target homing. Surfaced so
#     an operator picking MIRV knows: bus spawn yes, per-payload guidance
#     + UI authoring + MCAP N-track telemetry NO. Tracked in
#     `MOCK_DEBT::mirv-payload-bus-runtime` (status=partial, remove_by_session
#     = J-R7.11.9-S2).
#
#   * **Parallel** — NOT in the warning set (Rule #38 honest verdict +
#     Rule #36 no-fabricated-gaps). J-R7.11.10b (2026-06-02, today)
#     added an explicit `SeparationMode::Parallel` branch in
#     `mass_properties.cpp::execute_separation` that correctly drops the
#     strap-on's FULL remaining mass (dry + propellant·(1-f) + insulation
#     ·(1-f)) into a dedicated `parallel_dropped_` accumulator without
#     advancing the stage cursor. The thrust-side parallel merge is
#     handled by `presets.py:2882-2941` (J-R7.11.10, 2026-05-22). The
#     `strap-on-mass-cursor-followup` MOCK_DEBT entry was CLOSED in the
#     same session today. Emitting a warning for Parallel here would
#     fabricate a non-existent runtime gap (Rule #36 violation). A
#     regression test pins this honest scope so a future refactor that
#     accidentally removes the Parallel branch would fail loudly.
#
# Rule #34 sandbox philosophy: `severity='error'` so the warning ships in
# `RunResponse.warnings[]` in default sandbox (operator sees the partial-
# runtime banner in Stage 4 and proceeds), and escalates to HTTP 422
# under `strict_physics_check=True` (cert pipeline rejects). This pairs
# with the existing `error`-severity collectors (controller compatibility,
# guidance↔actuator, integration step) for a uniform strict-mode contract.
# ---------------------------------------------------------------------------
_SEPARATION_MODE_RUNTIME_PARTIAL: Dict[str, Dict[str, Any]] = {
    "hot": {
        "runtime_status": "partial",
        "runtime_consumer_session": "J-R7.11.7",
        "summary": "thrust overlap handled by Python sum-of-curves pre-merge",
        "deferred": "native C++ overlap branch (tracks 2 simultaneously-active stages)",
        "mock_debt_id": "separation-mode-hot-mirv-parallel-runtime-partial",
    },
    "mirv": {
        "runtime_status": "partial",
        "runtime_consumer_session": "J-R7.11.9-S1",
        "summary": (
            "payload spawn yes (PayloadTrajectory N ballistic sub-trajectories), "
            "per-payload guidance + telemetry stream + wizard authoring NO"
        ),
        "deferred": (
            "Sessions 2 (telemetry stream) + 3 (wizard UI) + per-payload guidance"
        ),
        "mock_debt_id": "mirv-payload-bus-runtime",
    },
    # 'parallel' deliberately OMITTED — J-R7.11.10b (2026-06-02) closed the
    # native C++ branch + the strap-on-mass-cursor-followup MOCK_DEBT entry.
    # See module-level docstring above for the Rule #38 / Rule #36 rationale.
}


def collect_separation_mode_runtime_warnings(
    *,
    stages_override: Optional[List[Any]],
) -> List[RunWarning]:
    """F-STAGE-2 closure — non-blocking advisory. Returns 0 or N warnings.

    Walks the wizard-authored `stages_override` and emits one
    ``error``-severity warning per stage whose ``separation_mode`` aliases
    to Cold semantics in the C++ mass-properties path (Rule #13 silent-
    fallback surface). See the module-level commentary block above for
    the full honest-scope audit (Rule #38) covering each mode.

    Behaviour matrix:
        * stage[i].separation_mode == 'hot'      → 1 warning (partial)
        * stage[i].separation_mode == 'mirv'     → 1 warning (partial)
        * stage[i].separation_mode == 'parallel' → 0 warnings (J-R7.11.10b
                                                   added the native C++
                                                   branch — fully wired)
        * stage[i].separation_mode == 'cold'     → 0 warnings (default)
        * stage[i].separation_mode == 'fairing'  → 0 warnings (J-R7.11.8
                                                   added the branch)
        * stage[i].separation_mode == None       → 0 warnings (implicit cold)
        * stages_override is None / []           → 0 warnings (catalog path,
                                                   no wizard authoring to
                                                   scrutinise)

    Severity ``error`` → ships in ``warnings[]`` in sandbox (run proceeds,
    operator sees the partial-runtime banner in Stage 4 and self-diagnoses
    in-flow) and escalates to HTTP 422 under ``strict_physics_check`` via
    :func:`maybe_raise_on_strict` (the cert pipeline must reject any
    partial-runtime authoring). Deterministic; no wall clock, no RNG
    (Rule #20).

    Defensive skips (return ``[]``), each explicit — Rule #13 / #15:
    * stages_override is None        → catalog path (no wizard authoring)
    * stages_override is not a list  → upstream Pydantic already validates;
                                        belt-and-braces for direct callers
    * stage entry is not a dict      → ditto
    * separation_mode is None / ''   → implicit cold (silent legacy path)

    Rule cross-references:
      Rule #13 fail-loud      — silent C++ fall-through surfaced loudly
      Rule #14 schema parity  — Python Literal ↔ C++ enum agree, this
                                check fires regardless of which side
                                disagrees with runtime physics
      Rule #15 root-cause     — the root cause is "enum widened ahead of
                                C++ runtime implementation"; the fix
                                here is fail-loud + surface honestly per
                                Rule #34, not patch the C++ runtime (that
                                is J-R7.11.7-S2 / J-R7.11.9-S2/S3 scope)
      Rule #16 runtime-reach  — the wizard's separation_mode option now
                                reaches a runtime consumer (this warnings
                                collector + Stage 4 banner); the actual
                                C++ physics consumer is partial, which is
                                what this warning documents
      Rule #20 determinism    — module-level _SEPARATION_MODE_RUNTIME_PARTIAL
                                + sorted iteration = deterministic output
      Rule #34 sandbox        — error-severity per the R7.34 pattern
                                (sandbox warn, strict 422)
      Rule #36 output         — Parallel deliberately OMITTED from the
                                warning set (no fabricated gap — see
                                module-level audit)
      Rule #38 honest verdict — Hot+MIRV warn (real gaps); Parallel does
                                NOT warn (J-R7.11.10b closed 2026-06-02)

    @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009
         SR-DSN-MULTISTAGE-SEPARATION-001
         Rule #13 Rule #16 Rule #34 Rule #38
    """
    if stages_override is None:
        return []
    if not isinstance(stages_override, list) or len(stages_override) == 0:
        return []
    out: List[RunWarning] = []
    for idx, sov in enumerate(stages_override):
        if not isinstance(sov, dict):
            continue
        mode = sov.get("separation_mode")
        if not isinstance(mode, str) or not mode:
            continue
        mode_lc = mode.lower()
        spec = _SEPARATION_MODE_RUNTIME_PARTIAL.get(mode_lc)
        if spec is None:
            # cold / fairing / parallel / unknown → no warning (Rule #38;
            # Pydantic Literal catches truly-unknown values upstream).
            continue
        name = str(sov.get("name") or f"Stage {idx + 1}")
        out.append(RunWarning(
            rule=f"rule-stage-2-{mode_lc}-runtime-partial",
            severity="error",
            message=(
                f"Stage {idx + 1} ('{name}') uses separation_mode={mode_lc!r} — "
                f"runtime is PARTIAL: {spec['summary']}. The C++ mass-properties "
                f"path aliases to Cold semantics; {spec['deferred']} is deferred. "
                f"The run proceeds (sandbox); strict_physics_check rejects this "
                f"combo (tracked: MOCK_DEBT::{spec['mock_debt_id']})."
            ),
            details={
                "reason": f"separation_mode_runtime_partial_{mode_lc}",
                "stage_index": idx,
                "stage_name": name,
                "separation_mode": mode_lc,
                "runtime_status": spec["runtime_status"],
                "runtime_consumer_session": spec["runtime_consumer_session"],
                "deferred_work": spec["deferred"],
                "mock_debt_id": spec["mock_debt_id"],
                "fix_hint": (
                    "Sandbox runs proceed with the partial physics (see the "
                    "summary above). For a cert pipeline (strict mode) either "
                    "(a) pick `separation_mode=cold` / `fairing` / `parallel` "
                    "(all fully wired in the C++ runtime today), or (b) wait "
                    f"for {spec['runtime_consumer_session']} (and follow-up "
                    "sessions) to ship the native C++ branch and remove this "
                    "warning."
                ),
                "rule": "Rule #13 + Rule #16 + Rule #34 + Rule #38",
            },
        ))
    return out


def collect_stabilization_physics_gap_warnings(
    *,
    stabilization_mode: str,
) -> List[RunWarning]:
    """Rule #16 + Rule #34 honest disclosure — non-blocking. 0 or 1 warning.

    Fires when the operator picks ``tvc`` or ``rcs`` stabilization mode
    on Page 1.7. Both modes are accepted on the wire + stored in the C++
    ``Simulator::stabilization_mode()`` enum, but **no extra physics** is
    attached today:

    * ``tvc`` — the gimbal-actuator model (nozzle deflection → moment)
      is not yet wired from the wizard to the Simulator; the trajectory
      runs with the same fin-only aerodynamic control authority as ``fin``.
    * ``rcs`` — the existing ``ColdGasRcsModel`` (R3.6.5, 26 GTests) is
      not yet attached from the stabilization picker; only the explicit
      seeker-triggered ``rcs_override`` path on Stage 3.3b attaches it.

    Scope rationale:
    * ``fin`` — no warning (default legacy path; physics is fully wired).
    * ``spin`` — no warning (``SpinStabilizationModel`` is attached via
      ``_build_spin_model`` in ``presets.py``; Magnus + Sg + spin-decay
      physics are live).
    * ``tvc`` / ``rcs`` — emit one ``info``-severity warning naming the
      gap and pointing at the MOCK_DEBT entry. ``info`` (not ``warn``)
      because the trajectory IS valid (fin physics applies); the gap is
      that the EXTRA physics the mode implies is absent, not that the
      current physics is wrong. The Stage 4 banner renders the
      informational line so the operator knows the sim did not model
      the gimbal / RCS they expected.

    Tracked as ``MOCK_DEBT::tvc-rcs-stabilization-physics-gap`` with
    ``remove_by_session: J-R7.14.x``.

    @req SR-AER-SPIN-005 SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
    """
    if stabilization_mode in ("fin", "spin"):
        return []
    if stabilization_mode == "tvc":
        return [RunWarning(
            rule="rule-16-stabilization-physics-gap",
            severity="info",
            message=(
                "stabilization_mode='tvc' accepted — the trajectory runs "
                "with fin-aerodynamic control authority (no gimbal model "
                "attached yet). TVC gimbal physics tracked as "
                "MOCK_DEBT::tvc-rcs-stabilization-physics-gap (J-R7.14.x)."
            ),
            details={
                "reason": "stabilization_physics_gap",
                "mode": "tvc",
                "gap": "No gimbal-actuator model wired from the wizard.",
                "mock_debt_id": "tvc-rcs-stabilization-physics-gap",
                "remove_by_session": "J-R7.14.x",
            },
        )]
    if stabilization_mode == "rcs":
        return [RunWarning(
            rule="rule-16-stabilization-physics-gap",
            severity="info",
            message=(
                "stabilization_mode='rcs' accepted — the trajectory runs "
                "with fin-aerodynamic control authority (ColdGasRcsModel "
                "not attached from this picker yet). RCS physics tracked "
                "as MOCK_DEBT::tvc-rcs-stabilization-physics-gap "
                "(J-R7.14.x)."
            ),
            details={
                "reason": "stabilization_physics_gap",
                "mode": "rcs",
                "gap": (
                    "ColdGasRcsModel exists (R3.6.5) but is only wired "
                    "via the seeker-triggered rcs_override path on "
                    "Stage 3.3b, not from the stabilization picker."
                ),
                "mock_debt_id": "tvc-rcs-stabilization-physics-gap",
                "remove_by_session": "J-R7.14.x",
            },
        )]
    return []


def collect_guidance_target_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
) -> List[RunWarning]:
    """Rule #13 fail-loud + Rule #16 reachability — non-blocking. 0 or 1.

    A target-seeking guidance backend (PN / APN / optimal-PN / pure-pursuit /
    lead-collision / CLOS / IGC / bang-bang / sliding-mode / impact-angle)
    whose C++ ``compute()`` returns ``MissionMode::Standby`` when no target
    is supplied. Before J-R7.37 the closed-loop runner was built without a
    target, so every such selection produced a *silent* ballistic flight —
    the wizard's guidance choice never reached the hot path (the F12
    runtime-reach gap from the Zarchan Ch.2 audit). J-R7.37.3 wires the
    runner (``app.py`` builds a ``TargetState`` from ``target_pose``); this
    collector closes the converse honest gap: the operator picked a homing
    law but supplied no target, so the law idles and the trajectory is
    ballistic.

    Scope rationale:
    * ``guidance_backend is None`` ⇒ open-loop / legacy caller, no check
      (bit-exact pre-J-R7.37 behaviour).
    * non-target-seeking backend (passthrough / ballistic / pitch-program /
      waypoint-3d) ⇒ no check (they do not consume a target).
    * target-seeking backend + target present ⇒ no warning (happy path).
    * target-seeking backend + no target ⇒ one ``warn``.

    Single source of truth: the target-seeking set lives in
    ``gnc_factories.TARGET_SEEKING_GUIDANCE_BACKENDS`` (lazy import keeps this
    module dependency-light and prevents a re-declared list from drifting —
    Rule #23 / #24).

    Rule #13: explicit return on every branch — no silent fall-through.
    Rule #20: deterministic for the same input (no wall clock, no RNG).

    @req SR-DSN-SANDBOX-WARN-004 SR-GUI-WIRE-001 Rule #13 Rule #16
    """
    if guidance_backend is None:
        return []
    from .gnc_factories import TARGET_SEEKING_GUIDANCE_BACKENDS
    if guidance_backend.lower() not in TARGET_SEEKING_GUIDANCE_BACKENDS:
        return []
    if target_present:
        return []
    return [RunWarning(
        rule="rule-16-guidance-no-target",
        severity="warn",
        message=(
            f"guidance_backend={guidance_backend!r} is a target-seeking law "
            "but no target_pose was supplied — the guidance idles "
            "(MissionMode::Standby) and the vehicle flies ballistically. "
            "Set a target (Stage 2 target details) to engage homing."
        ),
        details={
            "reason": "guidance_target_missing",
            "guidance_backend": guidance_backend,
            "fix_hint": (
                "Provide RunRequest.target_pose {position_ned, velocity_ned, "
                "moving} so the closed-loop runner builds a TargetState and "
                "the PN-family law computes acceleration commands."
            ),
            "rule": "Rule #16",
        },
    )]


def collect_mission_regime_warnings(
    *,
    mission_type: Optional[str],
    target_present: bool,
    explicit_gnc: bool,
) -> List[RunWarning]:
    """Rule #16 + Rule #34 honest disclosure — non-blocking. Returns 0 or 1.

    J-R7.56 — when a GUIDED mission type whose default chain reuses the GENERIC
    proportional-navigation law (glide / cruise) actually derives that chain, the
    operator should know the homing law is a STAND-IN, not a regime-optimal law:
    there is no dedicated L/D-managed glide guidance or air-breathing cruise
    guidance yet (the caveat in ``gnc_factories.GENERIC_HOMING_REGIMES``).
    ``intercept`` is excluded — PN IS the canonical intercept law, so its
    derivation is regime-optimal, not a placeholder.

    Fires ONLY when the generic-homing chain is actually USED, mirroring
    ``default_chain_for_mission_type``:
    * ``mission_type in GENERIC_HOMING_REGIMES`` ({glide, cruise}), AND
    * a target is present (a guided chain with no target idles ballistically —
      ``collect_guidance_target_warnings`` covers that converse), AND
    * the operator did NOT pick an explicit GNC backend (their choice wins, so
      the mission-type default chain is not derived).

    Scope rationale (each branch returns explicitly — Rule #13):
    * ``mission_type is None`` ⇒ legacy / direct caller, no check.
    * ``mission_type not in GENERIC_HOMING_REGIMES`` ⇒ intercept (canonical) or
      an unguided regime (ballistic / data-collection) — nothing to disclose.
    * ``explicit_gnc`` ⇒ operator chose the chain; the default is not used.
    * ``not target_present`` ⇒ no chain derived (open-loop).

    Single source of truth: ``gnc_factories.GENERIC_HOMING_REGIMES`` (lazy import
    keeps this module dependency-light + prevents a re-declared set from drifting
    — Rule #23 / #24).

    Rule #20: deterministic for the same input (no wall clock, no RNG).
    Rule #34: severity ``info`` (educational — the trajectory IS guided + valid;
    the disclosure is that the law is generic, not a design fault).

    @req SR-GUI-WIRE-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
    """
    if mission_type is None:
        return []
    from .gnc_factories import GENERIC_HOMING_REGIMES
    if mission_type.lower() not in GENERIC_HOMING_REGIMES:
        return []
    if explicit_gnc or not target_present:
        return []
    return [RunWarning(
        rule="rule-16-mission-regime-generic-homing",
        severity="info",
        message=(
            f"mission_type={mission_type!r} derives the GENERIC proportional-"
            "navigation homing law as a stand-in — there is no dedicated "
            "L/D-managed glide or air-breathing cruise guidance law yet. The "
            "flight IS guided toward the target, but the law is not regime-"
            "optimal for this mission type."
        ),
        details={
            "reason": "generic_homing_stand_in",
            "mission_type": mission_type,
            "derived_guidance": "pn",
            "fix_hint": (
                "Pick an explicit guidance_backend (Stage 3.3) to override the "
                "mission-type default, or track the dedicated glide/cruise law "
                "as future work. This is an honest-disclosure advisory, not a "
                "design error — the run proceeds guided."
            ),
            "rule": "Rule #16",
        },
    )]


def collect_seeker_los_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
    seeker_los_noise_present: bool,
) -> List[RunWarning]:
    """Zarchan Ch.4 honest disclosure (Rule #16 + #34) — non-blocking. 0 or 1.

    Zarchan, *Tactical and Strategic Missile Guidance*, Ch.4 (Noise
    Analysis), opens with the central premise that the seeker measurement
    of the line-of-sight rate — the very signal proportional navigation
    consumes — is **corrupted by noise**. The closed-loop runner CAN model
    that (``RunRequest.seeker_los_noise`` → ``SeekerLosModel`` → the
    ``nav.has_los_rate_meas`` branch in ``guidance.cpp``), but the DEFAULT
    is the bit-exact ideal geometric LOS rate (Rule #20 keeps the default
    deterministic + every baseline safe). Left silent, the operator reads
    an *optimistic* miss / command-effort because the homing loop assumed a
    perfect seeker. This collector makes the idealization visible (it never
    flips the default — Rule #20).

    Two distinct disclosures:

    1. **PN-family + target + NO seeker noise** → ``info``: the homing loop
       is using an idealized noise-free LOS rate; miss / command KPIs are
       optimistic. Severity ``info`` (not ``warn``) because the trajectory
       IS valid — ideal analysis is a legitimate engineering mode; the gap
       is the missing realism, not a wrong result. Mirrors the
       ``collect_stabilization_physics_gap_warnings`` "valid-but-idealized"
       classification.

    2. **ZEM/geometry law + target + seeker noise CONFIGURED** → ``warn``:
       a reachability trap. The operator enabled ``seeker_los_noise``
       expecting realism, but optimal-PN / pure-pursuit / CLOS / IGC /
       bang-bang / sliding-mode / impact-angle derive their command from
       target position + velocity directly and NEVER read the measured LOS
       rate (see ``LOS_RATE_CONSUMING_GUIDANCE_BACKENDS``). The noise is
       silently ignored — ``warn`` because it is a probable mistake.

    Scope rationale:
    * ``guidance_backend is None`` ⇒ open-loop / legacy caller, no check
      (bit-exact pre-fix behaviour).
    * non-target-seeking law (passthrough / ballistic / pitch-program /
      waypoint-3d) ⇒ no check (no homing loop, no seeker).
    * target-seeking law + NO target ⇒ no check here — the law idles in
      Standby and ``collect_guidance_target_warnings`` already covers it;
      firing a seeker-LOS advisory on a ballistic idle would be noise.
    * ZEM law + target + NO seeker noise ⇒ no warning. That law always
      uses perfect target geometry; the broader "perfect nav + perfect
      target" fidelity gap is out of scope for this LOS-rate-specific
      disclosure (it is not silently ignoring anything the operator set).

    Single source of truth: ``gnc_factories.TARGET_SEEKING_GUIDANCE_BACKENDS``
    + ``LOS_RATE_CONSUMING_GUIDANCE_BACKENDS`` (lazy import — Rule #23/#24,
    keeps this module dependency-light and prevents a re-declared list from
    drifting from the C++ ``has_los_rate_meas`` branch).

    Rule #13: explicit return on every branch — no silent fall-through.
    Rule #20: deterministic for the same input (no wall clock, no RNG).

    @req SR-SIM-SEEKER-LOS-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
    """
    if guidance_backend is None:
        return []
    from .gnc_factories import (
        LOS_RATE_CONSUMING_GUIDANCE_BACKENDS,
        TARGET_SEEKING_GUIDANCE_BACKENDS,
    )
    backend_lc = guidance_backend.lower()
    if backend_lc not in TARGET_SEEKING_GUIDANCE_BACKENDS:
        return []
    if not target_present:
        return []
    if backend_lc in LOS_RATE_CONSUMING_GUIDANCE_BACKENDS:
        if seeker_los_noise_present:
            # Realistic homing loop is active — nothing to disclose.
            return []
        return [RunWarning(
            rule="rule-16-seeker-los-ideal",
            severity="info",
            message=(
                f"guidance_backend={guidance_backend!r} is using an "
                "idealized, noise-free line-of-sight rate (computed from "
                "truth geometry). Real seekers corrupt the LOS-rate "
                "measurement (Zarchan Ch.4) — the miss distance and "
                "command-effort KPIs are optimistic. Configure seeker "
                "LOS-rate noise (Stage 3.3b) to model a realistic homing "
                "loop."
            ),
            details={
                "reason": "ideal_los_rate",
                "guidance_backend": guidance_backend,
                "fix_hint": (
                    "Set RunRequest.seeker_los_noise "
                    "{angle_noise_sigma_mrad, angle_bias_sigma_mrad, "
                    "filter_cutoff_hz} so the ClosedLoopRunner replaces the "
                    "ideal geometric LOS rate with a noisy, finite-"
                    "differenced, noise-filtered seeker measurement "
                    "(SeekerLosModel)."
                ),
                "rule": "Rule #16 + Rule #34",
            },
        )]
    # Target-seeking but NOT a LOS-rate consumer (ZEM / geometry law).
    if seeker_los_noise_present:
        return [RunWarning(
            rule="rule-16-seeker-los-no-effect",
            severity="warn",
            message=(
                f"seeker_los_noise was configured but guidance_backend="
                f"{guidance_backend!r} does not consume the seeker LOS "
                "rate — this law computes its command from target "
                "position/velocity directly (ZEM/geometry formulation), so "
                "the seeker noise is ignored. Only the proportional-"
                "navigation family (pn / apn / pn-biased) uses the "
                "measured LOS rate."
            ),
            details={
                "reason": "seeker_los_noise_ignored_by_law",
                "guidance_backend": guidance_backend,
                "los_rate_consuming_backends": sorted(
                    LOS_RATE_CONSUMING_GUIDANCE_BACKENDS
                ),
                "fix_hint": (
                    "Pick guidance_backend='pn', 'apn', or 'pn-biased' to "
                    "exercise the "
                    "seeker LOS-rate noise, or remove seeker_los_noise for "
                    "this ZEM-based law (the trajectory is unaffected by "
                    "it)."
                ),
                "rule": "Rule #16",
            },
        )]
    return []


def collect_seeker_acquisition_reach_warnings(
    *,
    seeker_report_present: bool,
    locked_ticks: Optional[int],
    measurements_total: Optional[int],
    primary_fail_reason: Optional[str],
    hit: Optional[bool],
) -> List[RunWarning]:
    """Seeker live-gating vs. post-run-audit disclosure (Rule #16 + #36).

    J-R7.CH8.1/.2/.3 closed the headline gap: the wizard's ``seeker_override``
    FOV + detection-range (J-R7.CH8.1), range-dependent SNR / lock (J-R7.CH8.2),
    AND spectral / environment (J-R7.CH8.3 — illuminator / jam / daylight) now
    GATE the LIVE homing loop (``SeekerLosModel.acquires`` in the
    ``ClosedLoopRunner`` tick → ``NavState.seeker_gated`` → PN coasts when the
    target is outside FOV/range, too weak to lock (SNR < threshold), or the
    seeker is spectrally blind (a SARH without its illuminator, an RF seeker
    under jamming, an optical seeker at night) → a real miss). So a blind /
    out-of-range / low-SNR / jammed / night-blind seeker no longer intercepts.
    "Lock" is SNR-driven (the live analogue of ``FailReason::SnrTooLow``); the
    spectral gate is the live analogue of ``IlluminatorOff`` / ``Jammed`` /
    ``DaylightFailure``.

    J-R7.CH8.4/.5 completed the seeker live-gating: ALL seven dimensions now gate
    the LIVE intercept — FOV + range + SNR/lock + spectral (CH8.1/.2/.3) PLUS the
    gimbal travel envelope (CH8.4 — strap-down FOV cone superseded by the gimbal
    az/el limits) AND smoke / countermeasure obscuration (CH8.5 — Beer-Lambert
    LOS transmittance). The operator authors all of them in the Stage-3 seeker
    designer; ``SeekerLosModel::{acquires,gimbal_acquires,transmits}`` consume
    them in the ClosedLoopRunner tick, and the post-run report's SeekerModel
    delegates to the SAME shared primitives so the report and the intercept agree
    (Rule #23). NOTHING in the seeker contract is dormant any longer — the
    earlier "post-run audit only" caveat is fully retired.

    One ``info`` advisory whenever a seeker report is present, confirming every
    dimension live-gates the intercept. Never blocks (Rule #34 sandbox); never
    ``warn`` now that the full detection gate is live.

    Rule #13: explicit return on every branch. Rule #20: deterministic.

    @req SR-SEE-WIRE-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #36
    """
    if not seeker_report_present:
        return []
    total = measurements_total or 0
    locked = locked_ticks or 0
    lock_fraction = (locked / total) if total > 0 else 0.0
    return [RunWarning(
        rule="rule-16-seeker-report-audit-scope",
        severity="info",
        message=(
            "Seeker FOV + detection-range + SNR/lock + spectral + gimbal + "
            "smoke ALL gate the live homing loop (J-R7.CH8.1–.5): a target "
            "outside any gate — too far, too weak to lock, spectrally blind, "
            "beyond the gimbal travel, or obscured by smoke — makes the missile "
            "coast → miss. The full seeker contract is live; nothing is "
            "post-run-audit-only any longer. "
            f"Report lock: {locked}/{total}"
            + (f", fail={primary_fail_reason}" if primary_fail_reason else "")
            + "."
        ),
        details={
            "locked_ticks": locked,
            "measurements_total": total,
            "lock_fraction": round(lock_fraction, 4),
            "primary_fail_reason": primary_fail_reason,
            "intercept_hit": hit,
            "live_gated": [
                "fov", "range", "snr", "lock", "spectral", "gimbal", "smoke"],
            "dormant": [],
            "rule": "Rule #16 + Rule #36",
        },
    )]


def collect_seeker_los_filter_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
    angle_noise_sigma_mrad: float,
    filter_beta: Optional[float] = None,
    filter_cutoff_hz: float = 0.0,
) -> List[RunWarning]:
    """Zarchan Ch.7 — noisy seeker with smoothing EXPLICITLY disabled. 0 or 1.

    J-R7.CH7.2 — the seeker LOS-rate estimator is the Zarchan Ch.7 TWO-STATE
    fading-memory filter (memory factor β), and the filter is MANDATORY under
    noise. The run pipeline enforces this with a smart default: an OMITTED β
    (``filter_beta is None``) resolves to 0.8 when white noise is present
    (``gnc_factories.resolve_seeker_los_beta``), so a noisy seeker is NEVER
    left unsmoothed by accident. The ONLY way to reach the unsmoothed
    finite-difference corner (β=0) with white noise is to set ``filter_beta=0``
    EXPLICITLY — a deliberate raw-seeker experiment.

    That deliberate choice is surfaced as an ``error``-severity advisory:
    it ships in ``warnings[]`` in sandbox (red banner, the run still proceeds —
    R7.34) and is escalated to HTTP 422 under ``strict_physics_check`` (a cert
    pipeline must reject a noisy seeker with no smoothing — its LOS rate is
    physically meaningless). This is the converse of the smart default: the
    accidental footgun is eliminated, the deliberate one is loud + blockable.

    Scope (Rule #13 explicit branches; no silent fall-through):
    * ``guidance_backend is None`` ⇒ open-loop / legacy caller, no check.
    * no target ⇒ no homing loop, no seeker.
    * ``angle_noise_sigma_mrad <= 0`` ⇒ no white noise (bias-only does NOT
      trigger this: a constant boresight bias has no LOS rate).
    * ``filter_beta is None`` ⇒ smart default (0.8 under noise) ⇒ smoothed ⇒
      nothing to disclose (the accidental case is fixed, not warned).
    * ``filter_beta > 0`` OR ``filter_cutoff_hz > 0`` ⇒ fading memory active
      ⇒ the rate is smoothed ⇒ nothing to disclose.
    * non-LOS-rate-consuming law (ZEM / geometry) ⇒ the noise is ignored
      entirely; ``collect_seeker_los_warnings`` already warns about that — a
      filter advisory would be moot, so defer to it (no double-warning).

    Rule #20: deterministic (no wall clock, no RNG).

    @req SR-SIM-SEEKER-LOS-001 SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009
         Rule #13 Rule #34
    """
    if guidance_backend is None or not target_present:
        return []
    # NaN-safe: `not (x > 0)` rejects NaN/0/negative without accepting NaN.
    if not (angle_noise_sigma_mrad > 0.0):
        return []
    # Omitted β ⇒ the resolver smart-defaults to a smoothed value (0.8 under
    # noise) ⇒ no accidental footgun ⇒ nothing to disclose.
    if filter_beta is None:
        return []
    # Fading memory active via either an explicit positive β or the deprecated
    # cutoff bridge ⇒ the rate is smoothed ⇒ nothing to disclose.
    if filter_beta > 0.0 or filter_cutoff_hz > 0.0:
        return []
    from .gnc_factories import LOS_RATE_CONSUMING_GUIDANCE_BACKENDS

    if guidance_backend.lower() not in LOS_RATE_CONSUMING_GUIDANCE_BACKENDS:
        # The law never reads the measured LOS rate, so the unsmoothed noise
        # has no effect; collect_seeker_los_warnings already flags the trap.
        return []
    return [RunWarning(
        rule="rule-34-seeker-los-noise-unfiltered",
        severity="error",
        message=(
            f"seeker_los_noise.angle_noise_sigma_mrad={angle_noise_sigma_mrad:g} "
            "is set with filter_beta=0 EXPLICITLY — the Zarchan Ch.7 "
            "finite-difference corner (NO smoothing). The measured LOS-rate "
            "noise is then maximal and physically meaningless; the fading-"
            "memory filter is mandatory under noise. Omit filter_beta to get "
            "the smart default (0.8), or set β ∈ [0.5, 0.9]. Strict mode "
            "rejects this run."
        ),
        details={
            "reason": "seeker_los_noise_smoothing_disabled",
            "angle_noise_sigma_mrad": angle_noise_sigma_mrad,
            "filter_beta": filter_beta,
            "filter_cutoff_hz": filter_cutoff_hz,
            "guidance_backend": guidance_backend,
            "fix_hint": (
                "Omit seeker_los_noise.filter_beta for the smart default (0.8), "
                "or set it to ~0.5-0.9 (Stage 3.3b). β=0 is a deliberate raw-"
                "seeker experiment, not a normal configuration."
            ),
            "rule": "Rule #34",
        },
    )]


def collect_seeker_los_sample_rate_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
    seeker_los_noise_present: bool,
    sample_rate_hz: Optional[float],
    dt_s: float,
) -> List[RunWarning]:
    """Zarchan Ch.7 — seeker sample rate Ts vs the integration step H. 0 or 1.

    J-R7.CH7.4 — the seeker samples the LOS at a FIXED interval Ts decoupled
    from the integrator step H (= dt). Zarchan ("Listing 7.1"): "the ratio
    Ts/H must be a large integer so that effects in between sampling instants
    are treated properly." The server resolves the operator rate (or the 10 Hz
    nominal default) to an EXACT integer multiple of dt
    (``resolve_seeker_los_sample_interval_s``); this advisory surfaces the two
    cases where that resolution is visible to the operator (Rule #13 / #36 — no
    silent divergence):

      * Ts/H == 1 (realized stride is one tick) ⇒ the seeker samples every
        integration step, so the sample-and-hold lag the reference models is
        ABSENT — a degenerate, optimistic sampled-data loop ⇒ ``warn``.
      * the requested rate was SNAPPED (realized Ts ≠ 1/requested) to align with
        dt ⇒ ``info`` (the run flies the snapped rate, not the typed one).

    Only fires for a homing loop that actually consumes the LOS rate (target +
    PN/APN family + seeker noise present); ZEM/geometry laws ignore the seeker
    and ``collect_seeker_los_warnings`` already discloses that. Never escalates
    to 422 (warn/info only — R7.34 sandbox: a coarse sample rate is a fidelity
    note, not a contract violation).

    Rule #20: deterministic (no wall clock, no RNG).

    @req SR-SIM-SEEKER-LOS-004 SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #36
    """
    if (
        guidance_backend is None
        or not target_present
        or not seeker_los_noise_present
    ):
        return []
    from .gnc_factories import (
        LOS_RATE_CONSUMING_GUIDANCE_BACKENDS,
        resolve_seeker_los_sample_interval_s,
    )

    if guidance_backend.lower() not in LOS_RATE_CONSUMING_GUIDANCE_BACKENDS:
        # The law never reads the measured LOS rate ⇒ the sample rate is moot;
        # collect_seeker_los_warnings already flags the no-effect trap.
        return []
    # NaN-safe (dt is validated upstream, but guard defensively).
    if not (dt_s > 0.0):
        return []

    realized_ts_s = resolve_seeker_los_sample_interval_s(
        sample_rate_hz=sample_rate_hz, dt_s=dt_s
    )
    stride = max(1, round(realized_ts_s / dt_s))
    realized_rate_hz = 1.0 / realized_ts_s

    # Degenerate sampled-data loop: Ts == H (the seeker samples every tick).
    if stride <= 1:
        return [RunWarning(
            rule="rule-13-seeker-sample-rate-degenerate",
            severity="warn",
            message=(
                f"seeker samples every integration step (Ts/H=1, "
                f"Ts={realized_ts_s:g} s = dt). Zarchan Ch.7 needs Ts/H to be a "
                f"large integer so the seeker sample-and-hold lag is modelled; "
                f"at Ts/H=1 the homing loop is optimistic. Lower "
                f"seeker_los_noise.sample_rate_hz (e.g. 10 Hz, the Zarchan "
                f"nominal) or refine dt."
            ),
            details={
                "reason": "seeker_sample_interval_equals_dt",
                "sample_rate_hz": sample_rate_hz,
                "realized_sample_rate_hz": realized_rate_hz,
                "dt_s": dt_s,
                "ts_over_h": stride,
                "fix_hint": (
                    "Set seeker_los_noise.sample_rate_hz to ~10 Hz (Zarchan "
                    "nominal, Ts=0.1 s) or reduce dt so Ts/H is a large integer."
                ),
                "rule": "Rule #13",
            },
        )]

    # Requested rate snapped to the nearest integer multiple of dt.
    if sample_rate_hz is not None and sample_rate_hz > 0.0:
        requested_ts_s = 1.0 / float(sample_rate_hz)
        if abs(requested_ts_s - realized_ts_s) > 1e-9 * realized_ts_s:
            return [RunWarning(
                rule="rule-13-seeker-sample-rate-snapped",
                severity="info",
                message=(
                    f"seeker sample_rate_hz={sample_rate_hz:g} snapped to "
                    f"{realized_rate_hz:g} Hz (Ts={realized_ts_s:g} s, "
                    f"Ts/H={stride}) so the sample interval is an exact integer "
                    f"multiple of dt (Zarchan Ch.7: Ts/H must be an integer)."
                ),
                details={
                    "reason": "seeker_sample_rate_snapped_to_dt_multiple",
                    "requested_sample_rate_hz": sample_rate_hz,
                    "realized_sample_rate_hz": realized_rate_hz,
                    "dt_s": dt_s,
                    "ts_over_h": stride,
                    "rule": "Rule #13",
                },
            )]
    return []


def collect_target_maneuver_estimator_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
    seeker_los_noise_present: bool,
    estimate_target_maneuver: bool,
) -> List[RunWarning]:
    """Zarchan Ch.7 — target-maneuver estimator enabled but unconsumed. 0 or 1.

    J-R7.CH7.5 — the opt-in three-state target-maneuver estimator
    (seeker_los_noise.estimate_target_maneuver) produces an ESTIMATED target
    acceleration that ONLY the Augmented-PN family applies (the ½·N·a_T term —
    ``TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS``). Plain PN and the ZEM laws
    ignore it. Enabling the estimator with a non-consuming law is a Rule #16
    reachability trap: the estimator runs (and costs determinism budget) but its
    output never reaches the command. Disclose it (``warn``, non-blocking).

    Scope (Rule #13 explicit branches):
    * no backend / no target / no seeker noise ⇒ the estimator can't run.
    * estimate_target_maneuver false ⇒ nothing to disclose.
    * backend consumes it (apn) ⇒ realistic path active, silent.

    Rule #20: deterministic (no wall clock, no RNG).

    @req SR-GUI-TGT-MANEUVER-002 SR-DSN-SANDBOX-WARN-004 Rule #16
    """
    if (
        guidance_backend is None
        or not target_present
        or not seeker_los_noise_present
        or not estimate_target_maneuver
    ):
        return []
    from .gnc_factories import TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS

    if guidance_backend.lower() in TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS:
        # Augmented PN consumes the estimate — realistic homing loop active.
        return []
    return [RunWarning(
        rule="rule-16-target-maneuver-estimator-unconsumed",
        severity="warn",
        message=(
            f"seeker_los_noise.estimate_target_maneuver is on but "
            f"guidance_backend={guidance_backend!r} does not consume the "
            "estimated target acceleration — only the Augmented-PN family "
            "applies the ½·N·a_T augmentation term. The Zarchan Ch.7 "
            "three-state estimator runs but its output is ignored. Pick "
            "guidance_backend='apn' to use it."
        ),
        details={
            "reason": "target_maneuver_estimate_ignored_by_law",
            "guidance_backend": guidance_backend,
            "target_maneuver_consuming_backends": sorted(
                TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS
            ),
            "fix_hint": (
                "Set guidance_backend='apn' to consume the estimate, or "
                "disable seeker_los_noise.estimate_target_maneuver."
            ),
            "rule": "Rule #16",
        },
    )]


def collect_target_maneuver_truth_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
    estimate_target_maneuver: bool,
    target_acceleration_ned: Optional[List[float]],
) -> List[RunWarning]:
    """Zarchan Ch.7 — APN augmentation reads the TRUTH target accel. 0 or 1.

    The Augmented-PN family applies the ½·N·a_T,perp feed-forward term — the term
    that distinguishes APN from plain PN and the whole reason to pick it against a
    MANEUVERING target. In a real homing loop a_T is NOT known; it must be
    ESTIMATED from a noisy radar seeker (the Zarchan Ch.7 three-state
    fading-memory filter, opt-in via ``seeker_los_noise.estimate_target_maneuver``).
    By default the estimator is OFF and the C++ ``use_apn`` branch falls back to
    the SUPPLIED target acceleration — which is TRUTH in the sim
    (``tgt_ext.accel_ned``, deterministic — Rule #20 keeps the default + every
    baseline). Left silent, the operator reads an OPTIMISTIC miss because APN
    compensated the maneuver with perfect, zero-lag knowledge no real missile
    has. This collector makes that idealization visible (it NEVER flips the
    default — Rule #20).

    Severity ``info`` (the trajectory IS valid — ideal analysis is a legitimate
    engineering mode; the gap is the missing realism, mirroring
    ``rule-16-seeker-los-ideal`` + ``collect_stabilization_physics_gap_warnings``).

    This is the CONVERSE of :func:`collect_target_maneuver_estimator_warnings`
    (estimator ON but the law won't consume it). It is also INDEPENDENT of the
    LOS-rate idealization (:func:`collect_seeker_los_warnings`): a run can model a
    realistic noisy LOS rate yet still feed APN a TRUTH maneuver — that exact
    case (seeker noise ON, estimator OFF, maneuvering target) had no disclosure
    before this collector.

    Scope (Rule #13 explicit branches; no silent fall-through):
    * ``guidance_backend is None`` / no target ⇒ no homing loop.
    * ``estimate_target_maneuver`` True ⇒ the three-state estimator is active
      (it can only run with seeker noise present, so the app resolves the flag to
      False when ``seeker_los_noise is None``) ⇒ APN consumes the ESTIMATE ⇒
      realistic path ⇒ nothing to disclose.
    * non-consuming law (plain PN / ZEM / geometry) ⇒ no a_T augmentation term
      reads the maneuver ⇒ nothing to disclose.
    * non-maneuvering target (a_T ≈ 0) ⇒ the augmentation term a_T,perp ≈ 0 so
      truth-vs-estimate is moot ⇒ no fabricated concern (Rule #36).

    Single source of truth: ``gnc_factories.TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS``
    (lazy import — Rule #23/#24; the same set the C++ ``use_apn`` branch mirrors,
    so adding optimal-PN there later auto-extends this disclosure).

    Rule #20: deterministic (no wall clock, no RNG).

    @req SR-GUI-TGT-MANEUVER-002 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
    """
    if guidance_backend is None or not target_present:
        return []
    # The three-state estimator is active ⇒ APN augments with the ESTIMATE, not
    # truth ⇒ nothing to disclose. (The app resolves this flag to False when no
    # seeker noise is configured, so "no seeker noise" correctly falls through to
    # the truth-accel disclosure below.)
    if estimate_target_maneuver:
        return []
    from .gnc_factories import TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS
    if guidance_backend.lower() not in TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS:
        return []
    if target_acceleration_ned is None:
        return []
    try:
        ax = float(target_acceleration_ned[0])
        ay = float(target_acceleration_ned[1])
        az = float(target_acceleration_ned[2])
    except (TypeError, IndexError, ValueError):
        return []  # malformed vector — the Pydantic validator already guards 3-finite
    accel_mps2 = math.sqrt(ax * ax + ay * ay + az * az)
    # Rule #12: NaN/Inf compare safely; a non-maneuvering target ⇒ no caveat.
    if not (accel_mps2 > 0.0) or not math.isfinite(accel_mps2):
        return []
    maneuver_g = accel_mps2 / _G0_MPS2
    return [RunWarning(
        rule="rule-16-apn-truth-target-accel",
        severity="info",
        message=(
            f"guidance_backend={guidance_backend!r} (Augmented PN) compensated "
            f"the {maneuver_g:.1f} g target maneuver with the TRUE target "
            "acceleration (perfect, zero-lag knowledge). A real seeker must "
            "ESTIMATE the maneuver from noisy measurements (Zarchan Ch.7), so "
            "the miss / command-effort KPIs are optimistic. Enable seeker "
            "LOS-rate noise + target-maneuver estimation (Stage 3.3b) for a "
            "realistic homing loop."
        ),
        details={
            "reason": "ideal_target_maneuver",
            "guidance_backend": guidance_backend,
            "target_maneuver_g": maneuver_g,
            "fix_hint": (
                "Set seeker_los_noise.estimate_target_maneuver=true (with white "
                "noise so the three-state estimator runs) to replace the truth "
                "target acceleration with the Zarchan Ch.7 estimate; APN then "
                "augments with NavState.target_accel_est_ned instead of "
                "tgt_ext.accel_ned."
            ),
            "rule": "Rule #16 + Rule #34",
        },
    )]


_EKF_FILTER_BACKENDS = frozenset({"ekf15", "ekf22", "ukf15", "ckf15"})


def collect_navigation_compatibility_warnings(
    *,
    family: Optional[str],
    navigation_backend: Optional[str],
) -> List[RunWarning]:
    """Rule #18 (estimator ↔ flight regime) — non-blocking. Returns 0 or 1.

    The navigation analogue of :func:`collect_physics_warnings`
    (controller ↔ stability) + :func:`collect_launcher_compatibility_warnings`
    (launcher ↔ family). The estimator-relevant discriminator is the vehicle's
    flight REGIME (how strongly the navigation dynamics are nonlinear): an
    EKF-15 (linearized) filter is regime-optimal endoatmospherically but its
    linearization error grows in strongly-nonlinear exoatmospheric / reentry
    flight, where a sigma-point filter (UKF-15 / CKF-15) is preferred. The
    classification + citations live in ``_nav_compat.py`` as the single source
    of truth and are covered directly by ``test_nav_compat.py``.

    Fires ONLY on a ``not_recommended`` pick — a Kalman backend the regime does
    not support (today: EKF-15 on an exoatmospheric/reentry family). Skipped
    (returns ``[]``) when:
      * ``family`` is ``None`` / unknown ⇒ no regime to judge (Rule #34 sandbox,
        Rule #36 no fabrication — bit-exact with pre-feature behaviour);
      * ``navigation_backend`` is a non-Kalman backend (truth / noisy / chain /
        mht / factor-graph) ⇒ no regime recommendation;
      * the backend is ``recommended`` or ``acceptable`` for the regime.

    Severity ``error`` → ships in ``warnings[]`` in sandbox (red banner, the run
    proceeds and the operator sees the navigation error in Stage 4) and
    escalates to HTTP 422 only under ``strict_physics_check``
    (:func:`maybe_raise_on_strict`) — the "allow override unless strict" policy.

    Rule #13: explicit return on every branch — no silent fall-through.
    Rule #20: deterministic for the same input (no wall clock, no RNG).

    @req SR-NAV-COMPAT-001 SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009
         Rule #13 Rule #18 Rule #34
    """
    from ._nav_compat import recommend_navigation_backend

    rec = recommend_navigation_backend(family, navigation_backend)
    if rec.status != "not_recommended":
        return []
    recommended = sorted(
        b for b, r in (
            (b, recommend_navigation_backend(family, b))
            for b in ("ekf15", "ekf22", "ukf15", "ckf15")
        ) if r.status == "recommended"
    )
    return [RunWarning(
        rule="rule-18-nav",
        severity="error",
        message=(
            f"navigation_backend={navigation_backend!r} is {rec.reason} "
            f"Recommended for this vehicle: {' / '.join(recommended)}. The run "
            "proceeds (sandbox); strict_physics_check rejects this combo."
        ),
        details={
            "reason": "navigation_regime_incompatible",
            "family": family,
            "navigation_backend": rec.backend,
            "regime": rec.regime,
            "recommended_backends": recommended,
            "rule": "Rule #18",
        },
    )]


def collect_ekf_tuning_warnings(
    *,
    navigation_backend: Optional[str],
    ekf_q_diag_present: bool,
    ekf_r_diag_present: bool,
) -> List[RunWarning]:
    """ekf_q_diag / ekf_r_diag set on a NON-Kalman backend. 0 or 1.

    J-R7.62 wired the diagonals into the Kalman backends: ``ekf_q_diag``
    (process-noise densities → discrete Q, dt-safe: pos-vel via the full CWNA
    van-Loan block φ·dt³/3, φ·dt²/2, φ·dt; attitude/bias via φ·dt — see
    process_noise_q.hpp) and ``ekf_r_diag`` (per-sensor variances →
    measurement ``R``) are CONSUMED by
    ekf15 / ekf22 / ukf15 / ckf15. The ``truth`` / ``noisy`` / passthrough
    backends have no Kalman Q/R, so the diagonals are a no-op there — surface
    that (Rule #13) instead of silently ignoring an operator's tuning.

    Non-blocking ``warn`` (R7.34 sandbox). Rule #13 explicit branches.
    Rule #20 deterministic (no wall clock, no RNG).

    @req SR-NAV-WIRE-PARAMS-001 SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #16 Rule #34
    """
    if not (ekf_q_diag_present or ekf_r_diag_present):
        return []
    if (navigation_backend or "").lower() in _EKF_FILTER_BACKENDS:
        return []  # consumed by the Kalman filter (J-R7.62)
    fields = []
    if ekf_q_diag_present:
        fields.append("ekf_q_diag")
    if ekf_r_diag_present:
        fields.append("ekf_r_diag")
    return [RunWarning(
        rule="rule-16-ekf-qr-diag-no-filter",
        severity="warn",
        message=(
            f"navigation_params.{' + '.join(fields)} was set but "
            f"navigation_backend={navigation_backend!r} has no Kalman filter "
            "Q/R to tune — the diagonals are ignored. Select a filter backend "
            "(ekf15/ekf22/ukf15/ckf15) to apply them, or remove them."
        ),
        details={
            "reason": "ekf_qr_diag_no_filter_backend",
            "fields": fields,
            "navigation_backend": navigation_backend,
            "fix_hint": (
                "Select navigation_backend ∈ {ekf15, ekf22, ukf15, ckf15} to "
                "consume ekf_q_diag/ekf_r_diag (process-noise densities + "
                "per-sensor measurement variances), or tune simulated noise "
                "via sensor_noise_multipliers for the noisy backend."
            ),
            "rule": "Rule #16",
        },
    )]


# -----------------------------------------------------------------------------
# D1 — sensor_noise_multipliers inert under the picked navigation backend
# (J-R7.D1-NOISE-MULT, 2026-06-05). Founded by the user's "Schrödinger backend"
# audit: the 4 Page 3.1 "Quick stress sweep" sliders (imu / gps / baro / mag)
# scale per-sensor sigmas, but WHICH ones reach the runtime sigmas depends
# silently on the Page 3.2 navigation backend choice (no UI hint, no audit
# row). The combinations are:
#
#   * noisy backend           consumes imu_accel + imu_gyro + gps_pos + gps_vel
#                             + mag (proxy on sig_quat_noise). The `baro` key
#                             is INERT — NoisyTruthConfig has no sig_baro_noise
#                             field (truth_navigation.cpp:74-149 has no baro
#                             match in `grep sig_baro`).
#   * ekf15 / ekf22           consume imu + gps + baro + mag through
#                             `_apply_ekf_wire_sigmas`; both wrappers expose
#                             `synthesize_mag` and a physical `mag_sigma_nt`.
#   * ukf15 / ckf15           consume imu + gps + baro through the same helper;
#                             mag alone is inert because those wrappers expose
#                             no magnetometer fusion surface.
#   * truth                   consumes NOTHING — m13_py.gnc.TruthNavigation
#                             takes only long_range_mode (zero noise model).
#
# Rule #41 RULE41-EXT (`kind: ux_state_handoff`) covers the converse-mirror
# (collect_ekf_tuning_warnings) — but only for `ekf_q_diag`/`ekf_r_diag` on
# truth/noisy. This collector closes the OTHER direction: sliders set on a
# backend that ignores them. The Stage 3.1 + Stage 3.2 UI mirrors this with
# the `useNoiseMultiplierInert()` composable so each surface tells the same
# story (Rule #23 single source).
#
# Severity `warn` (sandbox, R7.34 philosophy): an inert slider is a tuning
# no-op, NOT a flight blocker — strict_physics_check does NOT escalate it
# (the cert pipeline rejects only `error` severity; this is `warn` because
# the run output is still valid, just NOT the sensitivity sweep the operator
# thinks they ran). The wire test pins all 4 inert classes so the strict
# escalation can never sneak in (test_run_endpoint_multiplier_inert.py).
# -----------------------------------------------------------------------------

# Wire keys consumed by NoisyTruthConfig (`_apply_noisy_truth_multipliers`).
# `mag` is a proxy on sig_quat_noise — flagged as a known-misleading mapping
# in the docstring; still consumed, so NOT classified as inert on noisy.
_NOISY_BACKEND_KEYS: frozenset[str] = frozenset({
    "imu_accel", "imu_gyro", "gps_pos", "gps_vel", "mag",
})
# Wire keys consumed by every EKF-family wrapper.
_EKF_NO_MAG_BACKEND_KEYS: frozenset[str] = frozenset({
    "imu_accel", "imu_gyro", "gps_pos", "gps_vel", "baro",
})
# EKF15 and EKF22 additionally expose real magnetometer fusion.
_EKF_MAG_BACKEND_KEYS: frozenset[str] = (
    _EKF_NO_MAG_BACKEND_KEYS | frozenset({"mag"})
)
_EKF_BACKEND_KEYS: frozenset[str] = _EKF_MAG_BACKEND_KEYS
# Every wire key the schema permits (the Page 3.1 sliders project into 6
# keys: imu → {imu_accel, imu_gyro}; gps → {gps_pos, gps_vel}; baro → baro;
# mag → mag — see useSimStore.buildNoiseMultipliers).
_ALL_MULTIPLIER_KEYS: frozenset[str] = _NOISY_BACKEND_KEYS | _EKF_BACKEND_KEYS
# Surface (Page 3.1) slider id ↔ wire key(s). Used to translate the inert
# wire-key set into the operator-facing slider names for the warning text.
_SLIDER_TO_WIRE_KEYS: dict[str, tuple[str, ...]] = {
    "imu":  ("imu_accel", "imu_gyro"),
    "gps":  ("gps_pos", "gps_vel"),
    "baro": ("baro",),
    "mag":  ("mag",),
}
_TRUTH_BACKEND = "truth"
_NOISY_BACKEND = "noisy"


def _non_identity_keys(
    multipliers: dict[str, float], candidates: frozenset[str]
) -> list[str]:
    """Return the subset of ``candidates`` whose value in ``multipliers`` is a
    FINITE non-identity (≠ 1.0) — i.e. the operator actually moved this slider
    and expects it to bite. Missing / non-finite / exactly-1.0 entries are NOT
    inert (an untouched slider is a non-event, not a warning).
    """
    out: list[str] = []
    for key in sorted(candidates):
        val = multipliers.get(key)
        if val is None:
            continue
        if not math.isfinite(val):
            continue  # validator already rejected; defensive (Rule #13)
        if math.isclose(val, 1.0, abs_tol=1e-9, rel_tol=1e-9):
            continue
        out.append(key)
    return out


def _slider_names_for_wire_keys(wire_keys: list[str]) -> list[str]:
    """Translate inert wire keys back to the operator-facing slider names so
    the warning text matches what the operator sees on Page 3.1.

    Example: ``["gps_pos", "gps_vel", "mag"]`` → ``["gps", "mag"]`` (sorted,
    de-duplicated). A `gps` slider edit projects to BOTH `gps_pos` + `gps_vel`,
    so the surface name appears once.
    """
    wire_set = set(wire_keys)
    surface: set[str] = set()
    for slider_id, keys in _SLIDER_TO_WIRE_KEYS.items():
        if any(k in wire_set for k in keys):
            surface.add(slider_id)
    return sorted(surface)


def _ekf_wire_keys_for_backend(backend: str) -> frozenset[str]:
    """Return the concrete EKF backend wire-surface for multiplier wiring."""
    if (backend or "").lower() in {"ekf15", "ekf22"}:
        return _EKF_MAG_BACKEND_KEYS
    return _EKF_NO_MAG_BACKEND_KEYS


def collect_multiplier_inert_warnings(
    *,
    navigation_backend: Optional[str],
    multipliers: Optional[dict[str, float]],
) -> List[RunWarning]:
    """``sensor_noise_multipliers`` set on a backend that IGNORES them. 0 or 1.

    Founded by the D1 audit (2026-06-05): the Page 3.1 stress-sweep sliders
    have different consumers depending on the Page 3.2 backend choice, and
    pre-fix there was no audit row / UI hint when an operator-moved slider
    was inert. The "Schrödinger backend" pattern: the same UI element
    silently does something or does nothing based on a choice on another
    page. This is the converse of :func:`collect_ekf_tuning_warnings`
    (ekf_q_diag on noisy) — closes both directions of the Page 3.1 ↔
    Page 3.2 handoff surface.

    Returns at most ONE warning (the operator gets one summary, not 5 fields
    of the same complaint). The warning lists the inert SLIDER NAMES
    (Page 3.1 surface labels), the wire keys (for the audit trail), and the
    `recommended_backends` set so the fix is discoverable.

    Severity ``warn`` (sandbox, R7.34): an inert slider is a tuning no-op,
    NOT a flight blocker. strict_physics_check does NOT escalate this
    (`maybe_raise_on_strict` only looks at `severity='error'`).

    Skipped (``[]``) when:
      * ``multipliers`` is None / empty ⇒ the operator never touched the
        sliders, nothing to warn about (Rule #36 — no fabricated noise);
      * every non-identity multiplier IS consumed by the picked backend ⇒
        the run honestly reflects the operator's intent.

    Rule #13: explicit return on every branch — no silent fall-through.
    Rule #20: deterministic for the same input (sorted output, no RNG).

    @req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #16 Rule #34 Rule #41
    """
    if not multipliers:
        return []
    # Filter to keys the operator ACTUALLY moved (≠ 1.0). An untouched matrix
    # of identity multipliers is a non-event; warning on it would be noise.
    moved = _non_identity_keys(multipliers, _ALL_MULTIPLIER_KEYS)
    if not moved:
        return []
    moved_set: frozenset[str] = frozenset(moved)
    backend = (navigation_backend or "").lower()

    # Per-backend inert set: keys the operator moved AND the picked backend
    # does NOT consume. Each branch ends in an explicit return (Rule #13).
    if backend == _NOISY_BACKEND:
        inert_wire = sorted(moved_set - _NOISY_BACKEND_KEYS)
        if not inert_wire:
            return []  # every moved slider IS consumed by noisy
        reason = "noisy_backend_ignores_baro_multiplier"
        rule_id = "rule-16-multiplier-inert-noisy"
        consumed_keys = sorted(_NOISY_BACKEND_KEYS & moved_set)
        recommended = sorted({"ekf15", "ekf22", "ukf15", "ckf15"})
        backend_desc = (
            "the noisy-truth backend (fuses no discrete baro measurements — "
            "NoisyTruthConfig has no sig_baro_noise field)"
        )
    elif backend in _EKF_FILTER_BACKENDS:
        consumed_keys_for_backend = _ekf_wire_keys_for_backend(backend)
        inert_wire = sorted(moved_set - consumed_keys_for_backend)
        if not inert_wire:
            return []  # every moved key is consumed by this EKF family member
        reason = "ekf_backend_ignores_unavailable_sensor_multipliers"
        rule_id = "rule-16-multiplier-inert-ekf"
        consumed_keys = sorted(consumed_keys_for_backend & moved_set)
        recommended = sorted({_NOISY_BACKEND, "ekf15", "ekf22"})
        backend_desc = (
            f"the {backend} Kalman filter (the configured sensor sigmas "
            "reach the EKF wrapper via sensor-resolution/wiring, then the "
            "noise multipliers apply as a final scale)"
        )
    elif backend == _TRUTH_BACKEND:
        # Truth backend has no noise model at all — every moved slider inert.
        inert_wire = sorted(moved_set)
        reason = "truth_backend_has_no_noise_model"
        rule_id = "rule-16-multiplier-inert-truth"
        consumed_keys = []
        recommended = sorted({_NOISY_BACKEND}) + sorted(_EKF_FILTER_BACKENDS)
        backend_desc = (
            "the truth backend (emits the perfect state every tick — there "
            "is no noise model to scale)"
        )
    else:
        return []  # unknown/None backend ⇒ no recommendation to make

    inert_sliders = _slider_names_for_wire_keys(inert_wire)
    fix_hint = (
        f"To apply the {', '.join(inert_sliders)} slider"
        f"{'s' if len(inert_sliders) != 1 else ''}, switch the navigation "
        f"backend on page 3.2 to one of: {', '.join(recommended)}. "
        "Alternatively, reset the inert slider(s) to 1.0 on page 3.1 if "
        "the current backend pick is intentional."
    )
    return [RunWarning(
        rule=rule_id,
        severity="warn",
        message=(
            f"sensor_noise_multipliers slider"
            f"{'s' if len(inert_sliders) != 1 else ''} "
            f"{inert_sliders!r} (page 3.1 'Quick stress sweep') has no effect "
            f"on {backend_desc}: the run will reflect the underlying chip "
            f"sigmas / truth state, not the multiplier"
            f"{'s' if len(inert_sliders) != 1 else ''} the operator set. "
            f"{fix_hint}"
        ),
        details={
            "reason": reason,
            "navigation_backend": navigation_backend,
            "inert_sliders": inert_sliders,
            "inert_wire_keys": inert_wire,
            "consumed_wire_keys": consumed_keys,
            "recommended_backends": recommended,
            "fix_hint": fix_hint,
            "rule": "Rule #16 + Rule #41",
        },
    )]


def collect_mission_regime_warnings(
    *,
    mission_type: Optional[str],
    target_present: bool,
    explicit_gnc: bool,
) -> List[RunWarning]:
    """Rule #34 honesty surfaced to the operator — non-blocking. 0 or 1.

    The Stage 2.1 regime picker derives a DEFAULT homing chain for a guided
    regime that has a target (``default_chain_for_mission_type``). For *glide*
    and *cruise* that chain reuses the GENERIC proportional-navigation law —
    there is no dedicated L/D-managed glide law or air-breathing cruise guidance
    yet (honestly documented in ``gnc_factories`` but, pre-J-R7.56, only in a
    code comment the operator never sees). ``intercept`` is excluded: PN IS the
    canonical intercept law, so its derivation is regime-optimal, not a stand-in.

    This collector lifts that scope limit to the operator surface (Stage 4
    ``warnings[]``), mirroring the seeker-LOS idealization disclosure above
    (Rule #23). Severity ``info``: the flight IS genuinely guided + maneuvers
    toward the target — it is "valid-but-generic", not wrong (same classification
    as the ideal-LOS-rate ``info`` and the stabilization-physics-gap ``info``).

    Scope rationale:
    * ``mission_type is None`` ⇒ legacy / open-loop caller, no check.
    * ``explicit_gnc`` ⇒ the operator picked GNC backends, so the mission-type
      default is NOT used (operator intent wins) — nothing to disclose.
    * no target ⇒ the derived homing law idles in ``MissionMode::Standby``
      (open-loop); ``collect_guidance_target_warnings`` covers that converse and
      there is no generic-law flight to disclose here.
    * ``intercept`` (or any non-placeholder regime) ⇒ PN is canonical ⇒ no
      warning.
    * glide / cruise + target + no explicit GNC ⇒ one ``info``.

    Single source of truth: the placeholder-law regime set lives in
    ``gnc_factories.GENERIC_HOMING_REGIMES`` (lazy import — Rule #23/#24 keeps
    this module dependency-light and prevents a re-declared list from drifting
    from the derivation in ``default_chain_for_mission_type``).

    Rule #13: explicit return on every branch — no silent fall-through.
    Rule #20: deterministic for the same input (no wall clock, no RNG).

    @req SR-GUI-WIRE-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
    """
    if not mission_type:
        return []
    if explicit_gnc:
        return []
    if not target_present:
        return []
    from .gnc_factories import GENERIC_HOMING_REGIMES
    if mission_type not in GENERIC_HOMING_REGIMES:
        return []
    return [RunWarning(
        rule="rule-16-mission-regime-generic-homing",
        severity="info",
        message=(
            f"mission_type={mission_type!r} uses the generic proportional-"
            "navigation homing law — there is no dedicated L/D-managed glide "
            "or air-breathing cruise guidance yet. The flight is genuinely "
            "guided and maneuvers toward the target, but the trajectory is not "
            "regime-optimal. Pick an explicit Stage 3 guidance backend to "
            "override the mission-type default."
        ),
        details={
            "reason": "generic_homing_for_regime",
            "mission_type": mission_type,
            "derived_guidance": "pn",
            "fix_hint": (
                "Select an explicit guidance_backend on Stage 3 (GNC) to "
                "replace the mission-type default, or treat the glide / cruise "
                "result as a generic-homing approximation pending a dedicated "
                "regime law."
            ),
            "rule": "Rule #16 + Rule #34",
        },
    )]


# Zarchan Ch.5 §Numerical Considerations: RK2 needs h ≤ T/5 (5× smaller than
# the fastest time constant). RK4 (the simulator's integrator) holds the same
# accuracy at ~2.5× the RK2 step (Ch.5's own example: 0.02 s RK4 == 0.01 s RK2),
# so the RK4-effective bound is h ≤ T/2. The integration/command step must
# resolve the fin-servo lag (a ZOH-held command sampled coarser than the servo
# responds aliases the closed loop even with the actuator's exact discret: the
# autopilot must update faster than the plant moves).
_RK4_STEP_FACTOR = 2.0          # dt ≤ τ_fastest / 2 for RK4 (Ch.5 τ/5 ÷ 2.5)
_DEFAULT_TAU_SERVO_S = 0.025    # presets.py default first-order fin-servo lag


def _los_filter_tau_s(los_rate_filter_cutoff_hz: Optional[float]) -> Optional[float]:
    """First-order time constant of a LOS-rate fading-memory filter, τ = 1/(2π·f_c).

    The guidance/seeker LOS-rate filter (``PNConfig::los_rate_filter_cutoff_hz`` /
    ``SeekerLosConfig::filter_cutoff_hz``) is an RK4-integrated fast mode just like
    the fin servo. Returns ``None`` when no filter is configured (cutoff None/≤0 ⇒
    filter disabled). Rule #12: non-finite/≤0 cutoff ⇒ None (no fabricated mode).
    """
    if (los_rate_filter_cutoff_hz is None
            or not (los_rate_filter_cutoff_hz > 0.0)
            or not math.isfinite(los_rate_filter_cutoff_hz)):
        return None
    return 1.0 / (2.0 * math.pi * los_rate_filter_cutoff_hz)


def collect_fin_control_authority_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
    fin_control_live: bool,
) -> List[RunWarning]:
    """Homing run with NO live fin control authority — the missile can't steer.

    J-R7.CH7.13 — root-cause disclosure. A target-seeking law (PN/APN/…) only
    homes if the autopilot's moment command reaches a fin that produces a real
    aerodynamic moment. The fin control-effectiveness table (CN_δ / CM_δ) comes
    from the rocket's ``fin_deflection_csv``; when it is missing OR fails to load
    (``_resolve_fin_interpolators`` returns None → ``fin_control_live=False``),
    the aero model has NO fin effectiveness, so fin deflections produce ZERO
    moment: the airframe never rotates (quat frozen, max_x ≡ 0) and the homing
    loop flies BALLISTIC regardless of the guidance command. Pre-fix this
    degraded SILENTLY (Rule #13 violation — the CSV ``ValueError`` was swallowed
    and the inert-fin run looked like a normal homing run). This collector makes
    it visible: the operator is told the run cannot steer toward the target.

    Severity ``warn`` (the run still produces a valid ballistic trajectory, but
    the guided INTENT is unmet — the miss is not a guided-intercept result).

    Scope (Rule #13 explicit branches):
    * ``guidance_backend is None`` ⇒ open-loop / legacy caller, no homing intent.
    * non-target-seeking law (passthrough / ballistic / …) ⇒ no fins-for-homing
      requirement.
    * no target ⇒ the law idles in Standby; ``collect_guidance_target_warnings``
      covers that converse (firing here would double-warn a ballistic idle).
    * ``fin_control_live`` True ⇒ the airframe has a live fin table ⇒ nothing to
      disclose (control AUTHORITY adequacy is a separate Verify-stage concern).

    Single source of truth: ``gnc_factories.TARGET_SEEKING_GUIDANCE_BACKENDS``.
    Rule #20: deterministic (no wall clock, no RNG).

    @req SR-GUI-WIRE-001 SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #16
    """
    if guidance_backend is None or not target_present:
        return []
    if fin_control_live:
        return []
    from .gnc_factories import TARGET_SEEKING_GUIDANCE_BACKENDS
    if guidance_backend.lower() not in TARGET_SEEKING_GUIDANCE_BACKENDS:
        return []
    return [RunWarning(
        rule="rule-16-no-fin-control-authority",
        severity="warn",
        message=(
            f"guidance_backend={guidance_backend!r} is a homing law but this "
            "airframe has NO live fin control table (the fin-deflection CSV is "
            "missing or failed to load), so fin commands produce zero "
            "aerodynamic moment — the missile cannot rotate or steer toward the "
            "target and flies ballistically. The miss is NOT a guided-intercept "
            "result. Provide a valid fin_deflection_csv (CN_δ/CM_δ table) for the "
            "preset, or pick a vehicle with live fin control."
        ),
        details={
            "reason": "no_fin_control_authority",
            "guidance_backend": guidance_backend,
            "fix_hint": (
                "The catalog rocket's fin_deflection_coeffs.csv must load as a "
                "Mach×delta CN_δ/CM_δ table. A missing/malformed CSV degrades to "
                "inert fins (the moment chain is severed). See "
                "MOCK_DEBT::homing-control-authority-gap."
            ),
            "rule": "Rule #13 + Rule #16",
        },
    )]


def collect_guidance_time_constant_warnings(
    *,
    guidance_backend: Optional[str],
    target_present: bool,
    seeker_los_noise_present: bool,
    los_rate_filter_cutoff_hz: float,
    cutoff_was_default: bool,
) -> List[RunWarning]:
    """Zarchan Ch.7 naming/concept disclosure — the LOS-rate filter's DUAL role.

    ``los_rate_filter_cutoff_hz`` (the PN-side ``FirstOrderIir`` on ω_LOS) serves
    TWO distinct physical roles that the single field name + the Ch.7 "noise
    filter" framing conflate:

      1. **Noise smoothing** (Zarchan Ch.7) — when a seeker measures a NOISY LOS
         angle. But in that case the ``ClosedLoopRunner`` filters UPSTREAM with
         the two-state β filter (``SeekerLosModel``) and PN consumes the measured
         rate directly (``guidance.cpp`` branch A) — the PN-side IIR is BYPASSED.
      2. **Guidance response time constant** — when there is NO seeker noise, PN
         computes the geometric (clean, truth) ω_LOS and the PN-side IIR is the
         ONLY filter applied (``guidance.cpp`` branch C). On a clean signal it
         removes no noise; it imposes a LAG τ = 1/(2π·f_c) that models the finite
         guidance-loop bandwidth (a real loop is not zero-lag — the deliberate
         ``DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ`` realism, Zarchan Ch.6).

    So on the default (no-noise) homing path the field NAMED like a noise filter
    is actually acting as the guidance time constant. That is correct + realistic
    (NOT optimistic — it adds CONSERVATIVE lag, the opposite of the ideal-LOS /
    truth-maneuver caveats), but the role is implicit. This collector makes it
    EXPLICIT: it names τ and the guidance-lag role so the operator is not
    surprised by a lag on a "clean" run, and so the dual role is visible rather
    than buried in the field name.

    Fires ``info`` (a valid, realistic modeling choice — never escalates to 422)
    only when the PN-side IIR is the filter actually applied:
      * the law consumes the (PN-side-filtered) LOS rate (pn / apn —
        ``PN_SIDE_LOS_FILTER_GUIDANCE_BACKENDS``), AND
      * a target is present, AND
      * NO seeker noise (else the β filter applies upstream and the cutoff is
        moot — ``guidance.cpp`` branch A), AND
      * the effective cutoff > 0 (``0.0`` is the explicit zero-lag escape hatch).

    Rule #20: deterministic (no wall clock, no RNG).

    @req SR-GUI-LOS-FILTER-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
    """
    if guidance_backend is None or not target_present:
        return []
    if seeker_los_noise_present:
        return []  # the seeker β filter applies upstream; the PN-side cutoff is moot
    from .gnc_factories import PN_SIDE_LOS_FILTER_GUIDANCE_BACKENDS
    if guidance_backend.lower() not in PN_SIDE_LOS_FILTER_GUIDANCE_BACKENDS:
        return []
    # NaN-safe: cutoff <= 0 (or NaN) ⇒ zero-lag, no PN-side filter applied.
    if not (los_rate_filter_cutoff_hz > 0.0):
        return []
    tau_s = _los_filter_tau_s(los_rate_filter_cutoff_hz)
    if tau_s is None:
        return []
    tau_ms = tau_s * 1000.0
    origin = "the default" if cutoff_was_default else "your configured"
    return [RunWarning(
        rule="rule-16-guidance-time-constant",
        severity="info",
        message=(
            f"With no seeker noise, {origin} LOS-rate filter (cutoff "
            f"{los_rate_filter_cutoff_hz:g} Hz) acts as a GUIDANCE response time "
            f"constant τ≈{tau_ms:.0f} ms on the clean (truth) LOS rate — it "
            "models finite guidance-loop bandwidth (Zarchan Ch.6), NOT Ch.7 "
            "noise smoothing (there is no noise to smooth). This adds realistic "
            "lag, not optimism. Set guidance_params.los_rate_filter_cutoff_hz=0 "
            "for a zero-lag ideal loop, or configure seeker LOS noise "
            "(Stage 3.3b) to exercise the Ch.7 noise-filter role instead."
        ),
        details={
            "reason": "los_filter_as_guidance_time_constant",
            "guidance_backend": guidance_backend,
            "los_rate_filter_cutoff_hz": los_rate_filter_cutoff_hz,
            "guidance_time_constant_ms": tau_ms,
            "cutoff_was_default": cutoff_was_default,
            "role": "guidance_response_time_constant",
            "fix_hint": (
                "los_rate_filter_cutoff_hz has a DUAL role: Ch.7 noise smoothing "
                "when a noisy seeker is configured (β filter upstream), and the "
                "guidance response time constant otherwise. Use 0 for zero-lag, "
                "raise it for a slower loop, or add seeker_los_noise to switch to "
                "the noise-filter role."
            ),
            "rule": "Rule #16 + Rule #34",
        },
    )]


def collect_integration_step_warnings(
    *,
    dt_s: float,
    tau_servo_s: Optional[float],
    los_rate_filter_cutoff_hz: Optional[float] = None,
    tau_airframe_s: Optional[float] = None,
) -> List[RunWarning]:
    """Rule #20 / Zarchan Ch.5 — flag a too-coarse integration step.

    The static dt envelope (`PHYSICAL_ENVELOPE::sim-integration-dt`, [1e-6, 0.1])
    is a FIXED bound; Ch.5 §Numerical Considerations requires the step to also be
    tied to the FASTEST time constant in the loop (`dt ≤ T_fastest / k`). For the
    RK4 integrator the bound is `dt ≤ T_fastest / 2` (Ch.5's RK2 rule is τ/5; RK4
    holds accuracy at ~2.5× the RK2 step). A coarser dt silently degrades the
    step-response / covariance fidelity and aliases the closed loop.

    ``T_fastest`` is the MINIMUM over the fast modes available at the warning
    site:

    * the fin-servo lag τ_servo;
    * the guidance/seeker LOS-rate fading-memory filter lag
      τ_filter = 1/(2π·f_c) (J-R7.72 folds this in — it is exact-known from the
      guidance/seeker config; a high LOS-filter cutoff tightens the bound below
      τ_servo);
    * the airframe short-period lag τ_airframe = 1/ω_AF, when the caller supplies
      it (``tau_airframe_s`` — the design-time estimate from
      :func:`local_plant_factory.airframe_short_period_tau_s`, extracted from an
      aero linearization at an explicit flight condition). ω_AF grows toward
      max-Q, so a stiff airframe at high dynamic pressure can bind the dt bound
      below the servo.

    Severity ``error`` (Rule #34 / R7.34 sandbox): ships in ``warnings[]`` so a
    default run proceeds with a visible red advisory, and escalates to HTTP 422
    under ``strict_physics_check`` (``maybe_raise_on_strict``).

    Scope note (Rule #36 honesty): τ_servo + τ_filter are exact-known from config
    and always folded. τ_airframe needs an aero linearization at a flight
    condition, so it is folded HERE only when the caller passes it; the RUNTIME
    C++ Simulator independently folds the ACTUAL max-Q ω_AF on every step
    (J-R7.72.1) — that runtime fold is the authoritative airframe-mode guard, and
    ``tau_airframe_s`` is its design-time complement (closes
    ``MOCK_DEBT::dt-step-airframe-tau-not-folded``).

    @req SR-DSN-SANDBOX-WARN-004 Rule #20 Zarchan Ch.5
    """
    tau_servo = (
        tau_servo_s
        if (tau_servo_s is not None and tau_servo_s > 0.0)
        else _DEFAULT_TAU_SERVO_S
    )
    # Fastest mode = min over the config-known fast modes (Ch.5 fastest-mode rule).
    tau = tau_servo
    binding_mode = "fin-servo lag"
    tau_filter = _los_filter_tau_s(los_rate_filter_cutoff_hz)
    if tau_filter is not None and tau_filter < tau:
        tau = tau_filter
        binding_mode = "LOS-rate filter lag"
    if (
        tau_airframe_s is not None
        and math.isfinite(tau_airframe_s)
        and tau_airframe_s > 0.0
        and tau_airframe_s < tau
    ):
        tau = tau_airframe_s
        binding_mode = "airframe short-period lag"
    if not (dt_s > 0.0):
        return []  # Pydantic gt=0 guards this; nothing to compare.
    max_dt = tau / _RK4_STEP_FACTOR
    if dt_s <= max_dt:
        return []
    return [RunWarning(
        rule="rule-20-integration-step",
        severity="error",
        message=(
            f"dt={dt_s} s is too coarse for the {binding_mode} τ={tau:.4g} s: RK4 "
            f"needs dt ≤ τ/2 = {max_dt:.4g} s (Zarchan Ch.5 — RK2 rule is τ/5; "
            f"τ is the FASTEST loop mode = min(τ_servo, τ_LOS-filter, τ_airframe)). "
            "The step-response / covariance fidelity degrades and the closed loop "
            "is under-sampled; reduce dt (or slow the binding mode). Strict mode "
            "rejects this run."
        ),
        details={
            "reason": "integration_step_vs_time_constant",
            "dt_s": dt_s,
            "tau_fastest_s": tau,
            "binding_mode": binding_mode,
            "tau_servo_s": tau_servo,
            "tau_los_filter_s": tau_filter,
            "tau_airframe_s": tau_airframe_s,
            "los_rate_filter_cutoff_hz": los_rate_filter_cutoff_hz,
            "recommended_max_dt_s": max_dt,
            "integrator": "RK4",
            "rk2_rule": "dt <= tau/5",
            "rk4_rule": "dt <= tau/2",
            "rule": "Rule #20 / Zarchan Ch.5",
        },
    )]


# Zarchan Ch.5 ("Covariance Analysis and the Homing Loop") — a missile needs
# roughly 3-5× the target's acceleration to avoid saturating against a
# maneuvering target. For N'=3 the required-acceleration σ_nL peaks at ~5× the
# target maneuver n_T; 3× is the practical MINIMUM (below it the missile is
# structurally under-powered for the engagement). The deterministic peak for a
# CONSTANT commanded maneuver is (N'/(N'−2))·n_T (engagement_2d closed form:
# 3× at N'=3, 2× at N'=4), so 3× is conservative across the usual N' band.
_ACCEL_MARGIN_MIN = 3.0          # Zarchan minimum (ratio below ⇒ error)
_ACCEL_MARGIN_COMFORTABLE = 5.0  # Zarchan comfortable upper (below ⇒ warn)
_G0_MPS2 = 9.80665               # standard gravity (g → m/s²; Rule #25)


def collect_acceleration_margin_warnings(
    *,
    guidance_backend: Optional[str],
    target_acceleration_ned: Optional[List[float]],
    accel_cmd_max_mps2: Optional[float],
) -> List[RunWarning]:
    """Rule #17 / Zarchan Ch.5 — flag a missile that cannot out-accelerate the
    commanded target maneuver by the 3-5× saturation margin.

    The chapter's central design insight: against a maneuvering target the
    required missile acceleration grows to 3-5× the target's maneuver (σ_nL ≈ 5×
    n_T for N'=3), so a missile whose lateral-acceleration ceiling is below ~3×
    the target's maneuver will acceleration-saturate and miss. Before this check
    that margin lived ONLY in Design Reviewer Studio with MANUAL inputs
    (``POST /api/design/acceleration-saturation``) — never fed from the mission's
    own target + missile, never surfaced on the run path (Rule #17 / F13 gap).

    Inputs come straight from the run request (Rule #16 reach):
    * ``target_acceleration_ned`` — the COMMANDED target maneuver
      (``target_pose.acceleration_ned``, authored on Page 2.5; the homing-loop
      disturbance of Ch.5). ``0`` ⇒ non-maneuvering ⇒ no margin concern.
    * ``accel_cmd_max_mps2`` — the guidance command ceiling
      (``GuidanceParams.accel_cmd_max``; ``None`` ⇒ the C++ default 100 m/s²).
      This is the binding limit on what the missile will COMMAND; the physical
      airframe authority (``control_authority::n_max_achievable_g``) is a tighter
      complementary bound surfaced post-run via fin-saturation telemetry +
      Design Studio (tracked in ``MOCK_DEBT::accel-margin-airframe-capability``).

    Only a target-seeking law homes on the maneuver, so the check is gated on
    ``gnc_factories.TARGET_SEEKING_GUIDANCE_BACKENDS`` (single source of truth —
    Rule #23). Severity ``error`` (ratio < 3×) ships in ``warnings[]`` in sandbox
    (red banner, run proceeds) and escalates to HTTP 422 under
    ``strict_physics_check`` (``maybe_raise_on_strict``); the marginal 3-5× band
    is a non-blocking ``warn``. Never fabricates a maneuver (Rule #36): a
    non-maneuvering target produces no warning.

    @req SR-DSN-SANDBOX-WARN-004 Rule #17 Rule #16 Zarchan Ch.5
    """
    if guidance_backend is None:
        return []
    from .gnc_factories import TARGET_SEEKING_GUIDANCE_BACKENDS
    if guidance_backend.lower() not in TARGET_SEEKING_GUIDANCE_BACKENDS:
        return []
    if target_acceleration_ned is None:
        return []
    try:
        ax = float(target_acceleration_ned[0])
        ay = float(target_acceleration_ned[1])
        az = float(target_acceleration_ned[2])
    except (TypeError, IndexError, ValueError):
        return []  # malformed vector — the Pydantic validator already guards 3-finite
    target_accel_mps2 = math.sqrt(ax * ax + ay * ay + az * az)
    # Rule #12: NaN/Inf compare safely; non-maneuvering ⇒ no margin concern.
    if not (target_accel_mps2 > 0.0) or not math.isfinite(target_accel_mps2):
        return []
    target_g = target_accel_mps2 / _G0_MPS2

    cap_mps2 = (
        accel_cmd_max_mps2
        if (accel_cmd_max_mps2 is not None and accel_cmd_max_mps2 > 0.0)
        else 100.0  # C++ PNConfig::accel_cmd_max default
    )
    cap_g = cap_mps2 / _G0_MPS2
    ratio = cap_g / target_g  # how many × the target maneuver the missile can command
    required_min_g = _ACCEL_MARGIN_MIN * target_g

    details = {
        "reason": "acceleration_saturation_margin",
        "target_maneuver_g": target_g,
        "missile_accel_cap_g": cap_g,
        "capability_vs_target_ratio": ratio,
        "required_min_g": required_min_g,
        "margin_factor_min": _ACCEL_MARGIN_MIN,
        "margin_factor_comfortable": _ACCEL_MARGIN_COMFORTABLE,
        "rule": "Rule #17 / Zarchan Ch.5",
    }
    if ratio < _ACCEL_MARGIN_MIN:
        return [RunWarning(
            rule="rule-17-accel-saturation-margin",
            severity="error",
            message=(
                f"missile accel ceiling {cap_g:.1f} g is below 3× the commanded "
                f"target maneuver {target_g:.1f} g (needs ≥ {required_min_g:.1f} g; "
                f"ratio {ratio:.1f}×). Zarchan Ch.5: a missile needs 3-5× the "
                f"target's acceleration or it saturates against a maneuvering "
                f"target and misses. Raise guidance accel_cmd_max AND confirm the "
                f"airframe can deliver it (Design Studio → Acceleration "
                f"Saturation for σ_nL / P(saturate)). Strict mode rejects this run."
            ),
            details=details,
        )]
    if ratio < _ACCEL_MARGIN_COMFORTABLE:
        return [RunWarning(
            rule="rule-17-accel-saturation-margin",
            severity="warn",
            message=(
                f"missile accel ceiling {cap_g:.1f} g is {ratio:.1f}× the "
                f"commanded target maneuver {target_g:.1f} g — within Zarchan "
                f"Ch.5's marginal 3-5× band (expect acceleration saturation; "
                f"~32% probability at the 1-σ 5× point). Raise accel_cmd_max "
                f"toward 5× the target for margin (Design Studio → Acceleration "
                f"Saturation)."
            ),
            details=details,
        )]
    return []


def collect_target_maneuver_fidelity_warnings(
    *,
    guidance_backend: Optional[str],
    target_acceleration_ned: Optional[List[float]],
    maneuver_kind: Optional[str] = "constant",
) -> List[RunWarning]:
    """Zarchan Ch.6 honesty (Rule #34 / Rule #36) — disclose that the run modelled
    the target maneuver as a CONSTANT, fixed-direction acceleration.

    J-R7.CH6.1: the Ch.6 PRACTICAL evasive maneuvers (``weave`` barrel-roll +
    ``vertical_s`` square wave) are now modelled in the run (``target_state_at``),
    so they are NO LONGER an optimistic bound — the advisory fires only for the
    ``constant`` (Ch.5 step) profile, which remains the simplest evasive class.
    Ramp / parabolic / optimal roll-reversal stay design-only (Ch.6 classes them
    as analysis disturbances; the optimal one needs a-priori t_go — "unrealistic").

    The production target propagates ``pos += v·t + ½·a·t²`` (``target_state_at``)
    with a frozen perpendicular direction (``missionTarget.ts::maneuverAccelNed``)
    — Zarchan's Ch.5 constant *step* disturbance, the SIMPLEST evasive class.
    Ch.6 ("Proportional Navigation and Miss Distance") shows time-varying (ramp /
    parabolic), optimal roll-reversal, and practical barrel-roll / Vertical-S
    maneuvers induce far MORE miss. So an ``intercept_hit`` / small
    ``miss_distance`` against the constant profile is an OPTIMISTIC bound on real
    evasive capability — the exact over-optimism the chapter's introduction warns
    against ("performance projections ... overly optimistic").

    Surfaced as ``info`` (educational, run proceeds) whenever a target-seeking law
    homes on a non-zero commanded maneuver, so the operator never reads the hit as
    proof against a worst-case evasive target. The worst-case bound is computable
    today via the design tools (``m13_py.design.optimal_evasive_miss`` →
    82.8 / 97.8 / 124.6 · T²·n_T for N'=3/4/5). Wiring the Ch.6 time-varying
    maneuvers into the production target is scheduled — see
    ``APPROXIMATION_REGISTRY::production_target_maneuver_constant`` +
    ``MOCK_DEBT::production-target-maneuver-constant-only`` (PENDING_PLAN
    J-R7.CH6-TARGET-MANEUVER). Never fabricates a maneuver (Rule #36): a
    non-maneuvering target produces no warning.

    @req SR-DSN-SANDBOX-WARN-004 Rule #34 Rule #36 Zarchan Ch.6
    """
    if guidance_backend is None:
        return []
    from .gnc_factories import TARGET_SEEKING_GUIDANCE_BACKENDS
    if guidance_backend.lower() not in TARGET_SEEKING_GUIDANCE_BACKENDS:
        return []
    if target_acceleration_ned is None:
        return []
    try:
        ax = float(target_acceleration_ned[0])
        ay = float(target_acceleration_ned[1])
        az = float(target_acceleration_ned[2])
    except (TypeError, IndexError, ValueError):
        return []
    accel_mps2 = math.sqrt(ax * ax + ay * ay + az * az)
    # Rule #12: NaN/Inf compare safely; a non-maneuvering target → no caveat.
    if not (accel_mps2 > 0.0) or not math.isfinite(accel_mps2):
        return []
    # J-R7.CH6.1: a time-varying Ch.6 evasive maneuver (barrel-roll / Vertical-S)
    # IS modelled in the run, so it is not the optimistic constant bound — no
    # advisory. Only the constant Ch.5 step profile remains optimistic.
    if (maneuver_kind or "constant").lower() != "constant":
        return []
    maneuver_g = accel_mps2 / _G0_MPS2
    return [RunWarning(
        rule="rule-34-target-maneuver-constant",
        severity="info",
        message=(
            f"intercept/miss evaluated against a CONSTANT, fixed-direction "
            f"{maneuver_g:.1f} g maneuver (the simplest evasive class). A "
            f"worst-case evasive target induces more miss, so a hit here is an "
            f"OPTIMISTIC bound — switch the Evasive profile to barrel-roll or "
            f"Vertical-S (now modelled in the run) for a worst-case evaluation. "
            f"Optimal-bound reference: Design tools optimal_evasive_miss "
            f"(82.8/97.8/124.6·T²·n_T for N'=3/4/5)."
        ),
        details={
            "reason": "target_maneuver_constant_fixed_direction",
            "commanded_maneuver_g": maneuver_g,
            "maneuver_class_modeled": "constant_step",  # Zarchan Ch.5
            "time_varying_now_modeled": ["weave", "vertical_s"],  # J-R7.CH6.1
            "worst_case_unmodeled": ["ramp", "parabolic", "roll_reversal"],
            "approximation_registry_id": "production_target_maneuver_constant",
            "rule": "Rule #34 / Rule #36 / Zarchan Ch.6",
        },
    )]


# Physical ceiling for closed-loop peak lateral acceleration. Real tactical
# missiles peak well under ~100 g (airframe structural limit); a finished run
# reporting more — or a non-finite value — is the fingerprint of a controller
# diverging numerically, NOT a real trajectory. Set generously at 200 g so no
# legitimate aggressive intercept is ever flagged (the observed divergences are
# 1e3-1e32 g).
_NONPHYSICAL_LATERAL_G = 200.0


def collect_divergence_warnings(
    *,
    peak_lateral_g: float,
    control_backend: Optional[str],
) -> List[RunWarning]:
    """A finished run whose peak lateral g is non-finite / non-physical is the
    fingerprint of a controller that diverged numerically — typically an
    optimization-based backend (``lqr`` / ``linear-mpc`` / ``sliding-mode-
    control`` / ``h-infinity``) run on DEFAULT gains not tuned for the airframe
    (the catalog-recommended controller stays stable on defaults). Pre-fix the
    server returned HTTP 200 with an absurd KPI (e.g. 1e14 g) that flowed
    straight to the operator's display — a Rule #36 honesty violation; the more
    extreme divergences fail the C++ tick and were caught as a bare HTTP 500.

    Emit ONE ``error``-severity advisory: it ships in the sandbox
    ``warnings[]`` (so the operator sees the result is untrustworthy) and
    escalates to HTTP 422 under ``strict_physics_check`` (cert pipeline) via
    :func:`maybe_raise_on_strict`. Rule #13 (fail-loud) + Rule #36 (honest KPI).
    Rule #20 deterministic — a pure function of the run's peak g.
    """
    g = peak_lateral_g
    finite = math.isfinite(g)
    if finite and abs(g) <= _NONPHYSICAL_LATERAL_G:
        return []
    reason = (
        "non-finite (NaN/Inf)"
        if not finite
        else f"{g:.3g} g exceeds the {_NONPHYSICAL_LATERAL_G:.0f} g non-physical ceiling"
    )
    return [
        RunWarning(
            rule="rule-13-controller-divergence",
            severity="error",
            message=(
                f"Closed-loop run produced a non-physical peak lateral "
                f"acceleration ({reason}) — the {control_backend!r} controller "
                f"diverged numerically, so the trajectory and miss KPIs are not "
                f"trustworthy. Optimization-based controllers (lqr / linear-mpc / "
                f"sliding-mode-control / h-infinity) need a gain schedule designed "
                f"for this airframe; with default gains they can be unstable. Use "
                f"the catalog-recommended controller, or design/load a gain table "
                f"for this airframe before running."
            ),
            details={
                "reason": "controller_numerical_divergence",
                "peak_lateral_g": (None if not finite else float(g)),
                "ceiling_g": _NONPHYSICAL_LATERAL_G,
                "control_backend": control_backend,
                "rule": "Rule #13 + Rule #36",
            },
        )
    ]


def maybe_raise_on_strict(
    warnings: List[RunWarning],
    *,
    strict: bool,
) -> None:
    """Escalate ``error``-severity warnings to HTTP 422 in strict mode.

    Centralised so the cert pipeline + future strict-only callers see
    a single decision site. In default mode this is a no-op regardless
    of severity. In strict mode it raises only when ≥ 1 warning has
    ``severity='error'`` — ``warn`` and ``info`` still ship in the
    response untouched even under strict mode.

    @req SR-DSN-SANDBOX-STRICT-009
    """
    if not strict:
        return
    blockers = [w for w in warnings if w.severity == "error"]
    if not blockers:
        return
    raise HTTPException(
        status_code=422,
        detail={
            "reason": "strict_physics_check_failed",
            "warnings": [w.model_dump(by_alias=True) for w in blockers],
        },
    )


# ===========================================================================
# Phase 5 — Catalog YAML metadata divergence collectors
# (J-CATALOG-WIRE.5.RECOMMENDED-GNC + J-CATALOG-WIRE.5.RECOMMENDED-MISSION +
# J-CATALOG-WIRE.5.VALIDATION-CEP — Phase 5 of CATALOG_RUNTIME_WIRE_PLAN.md)
#
# The catalog's `recommended_gnc` + `recommended_mission` + `validation`
# YAML blocks are derived metadata that today land in the wizard either
# (a) via the "Apply recommended" button (recommended_*), (b) as a
# display-only badge in the compliance dashboard (validation.reference_cep_m).
# Pre-J-CATALOG-WIRE.5, NONE of them surface a runtime warning when the
# operator diverges — the wizard is sandbox (Rule #34, R7.34 sandbox
# philosophy) so divergence is legitimate, but the certification reviewer
# should still see it. These collectors emit `severity="warn"` advisories
# that ship in `warnings[]` (never escalated to 422 — divergence is the
# wizard's whole point) so the Stage 4 review surface + the audit row
# carry the trace. The CEP collector escalates to `severity="error"`
# beyond the 1.5x ratio (warn) → 2.5x (error, sandbox+strict) → 4x
# (critical, always-loud) thresholds documented in
# CATALOG_RUNTIME_WIRE_PLAN.md §٩ Step 5.4.
#
# Rule #13 (fail-loud): the loaders that read the catalog YAML degrade
# silently to "no warning" when the catalog rocket is absent or the
# block is missing — the wizard's sandbox MAY run a draft with no
# upstream catalog (clean from-scratch builds). Rule #20 (determinism):
# zero RNG, no wall clock, output stable for the same input. Rule #36
# (output provenance): every warning quotes the catalog `derived_at` +
# `derived_by` so the operator knows the recommendation's origin.
# ===========================================================================


def _load_recommended_gnc_for_rocket(rocket_id: Optional[str]) -> Optional[Any]:
    """Lazy non-raising loader for the catalog's `recommended_gnc` block.

    The collectors below run on every `/api/runs` invocation; raising
    on missing rockets / missing blocks would convert the entire run
    into a 422 (HTTPException propagates through warnings collection
    in app.py). Instead we return None so the collector emits no
    advisory and the run proceeds untouched.

    Rule #38 (no silent fabrication): a missing block returns None
    (the wizard explicitly chose to fly from-scratch); a malformed
    block also returns None but the failure is preserved in the
    HTTPException chain via the upstream `get_recommended_gnc` raise —
    which the collector catches and discards. The collector then
    documents the catalog-source absence in its message text.
    """
    if not isinstance(rocket_id, str) or not rocket_id:
        return None
    try:
        from .rockets import get_recommended_gnc
        return get_recommended_gnc(rocket_id)
    except HTTPException:
        # 404 unknown rocket or 404 no recommended_gnc block: no warning.
        # Rule #38: this is honest disclosure — there's nothing to
        # diverge FROM. The wizard's sandbox grants from-scratch builds.
        return None
    except Exception:  # allow-silent-except: Rule #38 sandbox advisory loader — any load failure ⇒ no advisory, run proceeds untouched (J-CATALOG-WIRE.5)
        return None


def _load_recommended_mission_for_rocket(rocket_id: Optional[str]) -> Optional[Any]:
    """Non-raising loader for the catalog's `recommended_mission` block.

    Mirrors `_load_recommended_gnc_for_rocket` — same Rule #38 / #13
    behaviour. Returns None when the rocket is unknown OR the block
    is absent OR the loader raises for any other reason.
    """
    if not isinstance(rocket_id, str) or not rocket_id:
        return None
    try:
        from .rockets import get_recommended_mission
        return get_recommended_mission(rocket_id)
    except HTTPException:
        return None
    except Exception:  # allow-silent-except: Rule #38 sandbox advisory loader — any load failure ⇒ no advisory, run proceeds untouched (J-CATALOG-WIRE.5)
        return None


def _load_validation_for_rocket(rocket_id: Optional[str]) -> Optional[Any]:
    """Non-raising loader for the catalog's `validation` block.

    Returns a `ValidationSpec` Pydantic instance (with optional
    `reference_cep_m` + `reference_source` + `reference_confidence`)
    when the rocket is known and has a validation block; None
    otherwise. Same defensive pattern as the recommended_* loaders.
    """
    if not isinstance(rocket_id, str) or not rocket_id:
        return None
    try:
        from .rockets import get_properties
        props = get_properties(rocket_id)
        return props.validation_spec
    except HTTPException:
        return None
    except Exception:  # allow-silent-except: Rule #38 sandbox advisory loader — any load failure ⇒ no advisory, run proceeds untouched (J-CATALOG-WIRE.5)
        return None


def _load_capabilities_for_rocket(rocket_id: Optional[str]) -> Optional[Any]:
    """Non-raising loader for the catalog's `capabilities` block.

    Returns a `CapabilitiesSpec` Pydantic instance (with
    `guidance` / `control` / `navigation` / `allocation` allow-lists)
    when the rocket is known and has a capabilities block; None
    otherwise. Same defensive pattern as the recommended_* + validation
    loaders.
    """
    if not isinstance(rocket_id, str) or not rocket_id:
        return None
    try:
        from .rockets import get_properties
        props = get_properties(rocket_id)
        return props.capabilities
    except HTTPException:
        return None
    except Exception:  # allow-silent-except: Rule #38 sandbox advisory loader — any load failure ⇒ no advisory, run proceeds untouched (J-CATALOG-WIRE.5)
        return None


def collect_recommended_gnc_divergence_warnings(
    *,
    rocket_id: Optional[str],
    operator_control: Optional[str],
    operator_navigation: Optional[str],
    operator_allocation: Optional[str],
) -> List[RunWarning]:
    """Phase 5 J-CATALOG-WIRE.5.RECOMMENDED-GNC — `recommended_gnc` divergence.

    Compares the operator's chosen (control, navigation, allocation)
    triple with the catalog's derived `recommended_gnc` triple. When
    they diverge on any axis, emit ONE warning per axis enumerating
    what the recommendation was + what the operator chose + the catalog
    `derived_at` provenance (Rule #36 honest disclosure).

    Severity `warn` — divergence is the wizard's whole point (R7.34
    sandbox). Never escalates to 422 even under strict_physics_check
    (the cert reviewer needs to see WHICH axes diverged, not be
    blocked from running). Rule #20 deterministic.
    """
    rec = _load_recommended_gnc_for_rocket(rocket_id)
    if rec is None:
        return []  # no recommendation to diverge from

    warnings: List[RunWarning] = []
    rec_at = rec.derived_at or "unknown"
    rec_by = rec.derived_by or "unknown"

    # Compare each axis. Skip the comparison when the operator's choice
    # is None (Pydantic optional ⇒ the operator didn't override this
    # axis ⇒ the factory uses its canonical default; the recommendation
    # is silent on a "not set" choice).
    axes = (
        ("control", operator_control, rec.control),
        ("navigation", operator_navigation, rec.navigation),
        ("allocation", operator_allocation, rec.allocation),
    )

    for axis_name, op_choice, rec_choice in axes:
        if not isinstance(op_choice, str) or not isinstance(rec_choice, str):
            continue
        if op_choice == rec_choice:
            continue
        warnings.append(RunWarning(
            rule="rule-98-recommended-gnc-divergence",
            severity="warn",
            message=(
                f"GNC {axis_name} diverges from catalog recommendation: "
                f"operator chose {op_choice!r}, catalog recommends "
                f"{rec_choice!r} (derived {rec_at} by {rec_by}). The "
                f"run proceeds; this advisory is for certification "
                f"review only — divergence is sandbox-legitimate."
            ),
            details={
                "rocket_id": rocket_id,
                "axis": axis_name,
                "operator_choice": op_choice,
                "catalog_recommendation": rec_choice,
                "recommendation_derived_at": rec_at,
                "recommendation_derived_by": rec_by,
            },
        ))

    return warnings


def collect_atmosphere_profile_mismatch_warnings(
    *,
    rocket_id: Optional[str],
    flight_profile_id: Optional[str],
    control_backend: Optional[str],
    gain_schedule_enabled: Optional[bool],
) -> List[RunWarning]:
    """J-ATM-UNIFY.4.5 — gain-table design atmosphere vs the run's flight atmosphere.

    A scheduled controller's gains are tuned against the ρ(h)/q̄ of ONE
    climatology (stamped into ``gain_table.json`` as ``atmosphere_profile_id``
    by J-ATM-UNIFY.4.4). When the run flies a DIFFERENT profile, the airframe's
    real q̄ differs from the design q̄, so the loop authority is mistuned at
    altitude (Rule #108 physical-truth single-source). This surfaces that gap:

    * profile-id mismatch ⇒ ``severity="error"`` — ships in ``warnings[]`` in
      sandbox (run proceeds, R7.34), escalates to HTTP 422 under
      ``strict_physics_check`` via :func:`maybe_raise_on_strict` (the cert
      pipeline must not certify a schedule tuned for a different climate);
    * same id but the sealed profile's SHA-256 moved since the design
      (climatology regenerated) ⇒ ``severity="warn"`` (Rule #78 stale design,
      not a hard mismatch; never 422).

    **Influence precondition (Rule #99, J-ATM-INFLUENCE 2026-08-01).** Both
    branches above are claims about the SCHEDULED gains' authority, so they are
    only true when the schedule actually reaches the controller. ``gain_table
    .json`` sitting on disk is inert data until
    :func:`gnc_factories._install_gain_schedule_if_available` installs it, and
    the very same run already discloses that inertness as a ``severity="info"``
    ``rule-46-gain-schedule-not-applied`` entry from
    :func:`collect_gain_schedule_runtime_warnings`. Blocking a run at 422 over
    an artifact with ZERO causal influence on it is a false positive (and it
    contradicts the sibling collector's own verdict on the same fact), so this
    collector now returns ``[]`` whenever
    :func:`_gain_schedule_is_installed` says the table stays out of the loop —
    controller-family mismatch, or a runtime mode resolved to STATIC. The
    design-atmosphere gap is preserved for the runs it can actually mistune.

    ``control_backend`` / ``gain_schedule_enabled`` are REQUIRED keywords
    (Rule #13): the influence question has no honest default, so a caller that
    cannot answer it must not get a verdict.

    Backward-compat (Rule #38): a pre-4.4 gain table carries no
    ``atmosphere_profile_id`` (the ``isa_legacy_exp`` sentinel — see
    ``GAIN_TABLE_SCHEMA.md`` §2.4). This collector emits NO per-run warning for
    an unstamped table: the migration backlog is closed holistically by the
    Phase 6 catalog re-freeze, not by a warning on every un-refrozen rocket. The
    check activates as tables gain the stamp.

    Rule #13 (fail-loud boundary): the sidecar reader degrades to ``[]`` when
    the rocket is unknown OR has no ``gain_table.json`` (from-scratch sandbox
    builds fly with no schedule). Rule #20 deterministic — no RNG, no clock.
    """
    if not isinstance(rocket_id, str) or not rocket_id:
        return []
    try:
        from .gain_schedule_loader import read_gain_table_json
        data = read_gain_table_json(rocket_id)
    except Exception:  # allow-silent-except: Rule #38 sandbox advisory loader — corrupt/absent sidecar ⇒ no advisory, run proceeds untouched
        return []
    if not isinstance(data, dict):
        return []

    # Rule #99 — no influence, no verdict (see the docstring's precondition).
    if not _gain_schedule_is_installed(
        control_backend=control_backend,
        gain_schedule_enabled=gain_schedule_enabled,
        data=data,
    ):
        return []

    design_profile = data.get("atmosphere_profile_id")
    if not isinstance(design_profile, str) or not design_profile:
        # Pre-4.4 (isa_legacy_exp) — documented sentinel for readers, not a
        # per-run warning (the Phase 6 re-freeze stamps the catalog).
        return []
    design_sha = str(data.get("atmosphere_profile_sha256", "")).strip().lower()

    from . import atmosphere_lookup
    flight_explicit = isinstance(flight_profile_id, str) and bool(flight_profile_id)
    flight_profile = (
        flight_profile_id if flight_explicit else atmosphere_lookup.DEFAULT_PROFILE_ID
    )

    if design_profile != flight_profile:
        return [RunWarning(
            rule="rule-108-atmosphere-profile-mismatch",
            severity="error",
            message=(
                f"Gain table designed for atmosphere {design_profile!r} but the "
                f"run flies {flight_profile!r} — the scheduled gains were tuned "
                f"for a different ρ(h)/q̄, so loop authority is mistuned at "
                f"altitude. Sandbox proceeds; strict rejects (Rule #108)."
            ),
            details={
                "rocket_id": rocket_id,
                "design_profile_id": design_profile,
                "flight_profile_id": flight_profile,
                "flight_profile_explicit": flight_explicit,
            },
        )]

    # Same id — did the sealed climatology change since the design? Only
    # checked for an EXPLICIT flight profile (a None→isa_standard normalisation
    # cannot claim a stale seal it never pinned).
    if flight_explicit and design_sha:
        try:
            current_sha = atmosphere_lookup.profile_sha256(flight_profile)
        except atmosphere_lookup.AtmosphereLookupError:
            current_sha = ""
        if current_sha and current_sha != design_sha:
            return [RunWarning(
                rule="rule-108-atmosphere-profile-stale",
                severity="warn",
                message=(
                    f"Gain table designed against {design_profile!r}@"
                    f"{design_sha[:12]}… but the sealed profile is now @"
                    f"{current_sha[:12]}… (climatology regenerated since the "
                    f"design) — regenerate the schedule to re-tune (Rule #78)."
                ),
                details={
                    "rocket_id": rocket_id,
                    "profile_id": design_profile,
                    "design_sha256": design_sha,
                    "current_sha256": current_sha,
                },
            )]

    return []


def _gain_schedule_mode(
    gain_schedule_enabled: Optional[bool],
    runtime_default: Optional[str],
) -> str:
    """J-GNC-GAIN-SCHEDULING-MASTER Session 1 — the tri-state "Auto" is RETIRED.

    None now means STATIC unless the catalog sidecar explicitly declares
    ``runtime_default: schedule`` (matching the adapter in gnc_factories.py).
    The historical "auto" mode string is no longer emitted.
    """
    if gain_schedule_enabled is False:
        return "static"
    if gain_schedule_enabled is True:
        return "scheduled"
    # enabled is None — the retired-Auto default is static unless the sidecar
    # explicitly opts in with runtime_default=schedule.
    if runtime_default == "schedule":
        return "catalog_scheduled"
    if runtime_default == "static":
        return "catalog_static"
    return "static"


# The two `_gain_schedule_mode` values under which the sidecar's gains are
# actually installed into the controller. Every other value leaves the table as
# inspectable-but-inert catalog data.
_GAIN_SCHEDULE_INSTALLED_MODES = frozenset({"scheduled", "catalog_scheduled"})


def _gain_schedule_is_installed(
    *,
    control_backend: Optional[str],
    gain_schedule_enabled: Optional[bool],
    data: Dict[str, Any],
) -> bool:
    """Does this ``gain_table.json`` actually reach the controller on THIS run?

    J-ATM-INFLUENCE (2026-08-01, Rule #99 input-influence + Rule #23
    shared-helper-first) — the single predicate for "the sidecar participates",
    mirroring the gates the runtime installer itself applies in
    :func:`gnc_factories._install_gain_schedule_if_available`:

    * ``gain_schedule_enabled is False`` — explicit STATIC opt-out; the
      installer returns the controller untouched even when a sidecar exists.
    * **Controller family** — ``controller_kind`` must equal the run's
      ``control_backend``; a table designed for another family is never
      installed (the same discriminator as
      :func:`gain_schedule_loader.gain_schedule_metadata_for_controller`).
    * ``gain_schedule_enabled is True`` — the operator explicitly demanded the
      schedule and the installer RAISES (→ HTTP 422) rather than falling back
      to static, so the table participates by construction.
    * ``gain_schedule_enabled is None`` — the retired-Auto path: STATIC unless
      the sidecar explicitly declares ``runtime_default: schedule``. File
      presence is NOT a runtime decision (J-GNC-GAIN-SCHEDULING-MASTER
      Session 1).

    Known boundary (Rule #38 — declared, not hidden): under the ``None`` mode
    the caller must supply the RESOLVED ``control_backend``. ``app.py`` builds
    its warning list BEFORE the mission-type default-chain derivation
    (``eff_control``), so a request that leaves ``control_backend`` unset gets
    ``False`` here instead of a guess. That is the safe direction — it can only
    withhold an advisory, never invent a 422 — and it is unreachable today: no
    catalog sidecar declares ``runtime_default`` at all, so every ``None``
    request resolves to STATIC regardless.

    Warning collectors that make a claim ABOUT THE SCHEDULED GAINS (design
    atmosphere, design airframe, staleness) must gate on this: an inert table
    cannot mistune a run, so asserting that it does — let alone blocking the
    run at 422 — is a false positive (Rule #34 design-time estimate ≠ runtime
    truth). Pure + deterministic; no disk I/O (the caller supplies ``data``).
    """
    if gain_schedule_enabled is False:
        return False
    family_known = isinstance(control_backend, str) and bool(control_backend)
    if family_known and data.get("controller_kind") != control_backend:
        return False
    if gain_schedule_enabled is True:
        return True
    if not family_known:
        return False
    runtime_default = data.get("runtime_default")
    if not isinstance(runtime_default, str):
        runtime_default = None
    return _gain_schedule_mode(None, runtime_default) in _GAIN_SCHEDULE_INSTALLED_MODES


def _gain_schedule_warning_details(
    *,
    rocket_id: str,
    control_backend: str,
    gain_schedule_enabled: Optional[bool],
    data: Dict[str, Any],
    path: str,
) -> Dict[str, Any]:
    runtime_default = data.get("runtime_default")
    if not isinstance(runtime_default, str) or runtime_default not in {
        "auto",
        "schedule",
        "static",
    }:
        runtime_default = None
    return {
        "rocket_id": rocket_id,
        "controller": control_backend,
        "schedule_controller": data.get("controller_kind"),
        "gain_schedule_enabled": gain_schedule_enabled,
        "mode": _gain_schedule_mode(gain_schedule_enabled, runtime_default),
        "runtime_default": runtime_default,
        "runtime_default_reason": data.get("runtime_default_reason"),
        "catalog_field": "recommended_gnc.control_gain_table",
        "json_sidecar_path": path,
        "derived_at": data.get("derived_at"),
        "derived_by": data.get("derived_by"),
        "mach_count": data.get("mach_count"),
        "altitude_count": data.get("altitude_count"),
        "anchor_count": data.get("anchor_count"),
    }


def collect_gain_schedule_runtime_warnings(
    *,
    rocket_id: Optional[str],
    control_backend: Optional[str],
    gain_schedule_enabled: Optional[bool],
) -> List[RunWarning]:
    """Rule #46 / #36 — disclose catalog gain-schedule runtime provenance.

    The schedule installer logs whether ``gain_table.json`` was installed, but
    stderr is not an operator surface. This collector mirrors the same sidecar
    resolution and emits a structured warning/info entry so Live Lab and Verify
    show whether the catalog schedule is active, skipped by STATIC mode, or for
    a different controller.
    """
    if not isinstance(rocket_id, str) or not rocket_id:
        return []
    if not isinstance(control_backend, str) or not control_backend:
        return []
    from . import gain_schedule_loader as _gsl  # noqa: PLC0415

    try:
        data = _gsl.read_gain_table_json(rocket_id)
    except _gsl.GainScheduleLoadError as exc:
        return [RunWarning(
            rule="rule-46-gain-schedule-load",
            severity="warn",
            message=(
                f"Catalog gain schedule for {rocket_id!r} could not be read; "
                "controller will fall back to static gains."
            ),
            details={
                "rocket_id": rocket_id,
                "controller": control_backend,
                "reason": exc.reason,
                "path": str(exc.path),
                "catalog_field": "recommended_gnc.control_gain_table",
            },
        )]
    if data is None:
        return []

    disk_kind = data.get("controller_kind")
    details = _gain_schedule_warning_details(
        rocket_id=rocket_id,
        control_backend=control_backend,
        gain_schedule_enabled=gain_schedule_enabled,
        data=data,
        path=str(_gsl.gain_table_path(rocket_id)),
    )
    if not isinstance(disk_kind, str) or not disk_kind:
        return [RunWarning(
            rule="rule-46-gain-schedule-invalid-kind",
            severity="warn",
            message=(
                f"Catalog gain schedule for {rocket_id!r} has no valid "
                "controller_kind; controller will fall back to static gains."
            ),
            details=details,
        )]
    if disk_kind != control_backend:
        return [RunWarning(
            rule="rule-46-gain-schedule-not-applied",
            severity="info",
            message=(
                f"Catalog gain schedule exists for {disk_kind!r}, but this run "
                f"uses {control_backend!r}; the schedule is visible data, not "
                "applied runtime tuning."
            ),
            details=details,
        )]
    runtime_default = details.get("runtime_default")
    # J-GNC-GAIN-SCHEDULING-MASTER Session 1: None defaults to STATIC unless
    # runtime_default == "schedule". The retired "auto" path no longer installs.
    if gain_schedule_enabled is False or (
        gain_schedule_enabled is None and runtime_default != "schedule"
    ):
        reason = (
            "the catalog declares runtime_default=static"
            if gain_schedule_enabled is None and runtime_default == "static"
            else "STATIC mode (the retired-Auto default is static)"
            if gain_schedule_enabled is None
            else "STATIC mode disables it"
        )
        return [RunWarning(
            rule="rule-46-gain-schedule-static",
            severity="info",
            message=(
                f"Catalog gain schedule for {control_backend!r} exists, but "
                f"{reason}; this run uses static controller gains."
            ),
            details=details,
        )]
    return [RunWarning(
        rule="rule-46-gain-schedule-active",
        severity="warn",
        message=(
            f"Catalog gain schedule is active for {control_backend!r}. "
            "Controller gains come from recommended_gnc.control_gain_table and "
            "can change trajectory performance; switch to STATIC to compare."
        ),
        details=details,
    )]


def collect_recommended_mission_divergence_warnings(
    *,
    rocket_id: Optional[str],
    operator_archetype: Optional[str],
    operator_regime: Optional[str],
) -> List[RunWarning]:
    """Phase 5 J-CATALOG-WIRE.5.RECOMMENDED-MISSION — divergence warn.

    Mirrors `collect_recommended_gnc_divergence_warnings` but for
    mission archetype + regime. The catalog's `recommended_mission`
    block is derived by `tools/mission_design_campaign.py` after a
    Phase-1 verified mission-design pass. Operator's choice can
    diverge legitimately (sandbox); the warning surfaces it for the
    Stage 4 review + certification audit.

    Severity `warn` — never 422 (the wizard is sandbox by design).
    Rule #20 deterministic.
    """
    rec = _load_recommended_mission_for_rocket(rocket_id)
    if rec is None:
        return []

    warnings: List[RunWarning] = []
    rec_at = rec.derived_at or "unknown"
    rec_by = rec.derived_by or "unknown"

    axes = (
        ("archetype", operator_archetype, rec.archetype),
        ("regime", operator_regime, rec.regime),
    )

    for axis_name, op_choice, rec_choice in axes:
        if not isinstance(op_choice, str) or not isinstance(rec_choice, str):
            continue
        if op_choice == rec_choice:
            continue
        warnings.append(RunWarning(
            rule="rule-98-recommended-mission-divergence",
            severity="warn",
            message=(
                f"Mission {axis_name} diverges from catalog "
                f"recommendation: operator chose {op_choice!r}, "
                f"catalog recommends {rec_choice!r} (derived {rec_at} "
                f"by {rec_by}). The run proceeds; this advisory is "
                f"for certification review only — divergence is "
                f"sandbox-legitimate."
            ),
            details={
                "rocket_id": rocket_id,
                "axis": axis_name,
                "operator_choice": op_choice,
                "catalog_recommendation": rec_choice,
                "recommendation_derived_at": rec_at,
                "recommendation_derived_by": rec_by,
            },
        ))

    return warnings


# Phase 5 Step 5.4 — `validation.reference_cep_m` thresholds. The catalog
# stores the published spec CEP (e.g. AIM-9X = 5 m per the AGM-114K spec
# or LRASM = 3 m per Lockheed Martin product page). After a Monte-Carlo
# run produces a measured CEP, the ratio measured/reference is one of:
#   * ≤ 1.5 — within published spec; no warning (the rocket flies as advertised).
#   * 1.5 < ratio ≤ 2.5 — warn (drift detected, design review prudent).
#   * 2.5 < ratio ≤ 4.0 — error (significant departure; strict 422).
#   * ratio > 4.0 — critical (always-loud error even in sandbox + strict 422).
# Documented in CATALOG_RUNTIME_WIRE_PLAN.md §٩ Step 5.4.
CEP_DRIFT_WARN_RATIO = 1.5
CEP_DRIFT_ERROR_RATIO = 2.5
CEP_DRIFT_CRITICAL_RATIO = 4.0


def collect_validation_cep_drift_warnings(
    *,
    rocket_id: Optional[str],
    measured_cep_m: Optional[float],
) -> List[RunWarning]:
    """Phase 5 J-CATALOG-WIRE.5.VALIDATION-CEP — measured-vs-reference CEP.

    After a Monte-Carlo run produces `measured_cep_m`, compare it
    against the catalog's `validation.reference_cep_m` (the published
    spec CEP, with `reference_source` citation per AGENTS.md Rule #19
    industry-baseline anchoring). Surface the drift ratio + the citation
    so the operator sees the published reference + its source (Rule #36
    honest disclosure — the reviewer knows WHERE the reference came from).

    Severity escalates by ratio:
      * ratio > 4.0 — `error` always (Rule #13 fail-loud)
      * ratio > 2.5 — `error` (sandbox warn + strict 422)
      * ratio > 1.5 — `warn` (advisory only)
      * ratio ≤ 1.5 — no warning

    Skips when measured_cep_m is missing (no MC run), the rocket is
    unknown, or the catalog has no `validation.reference_cep_m`.
    """
    if not isinstance(measured_cep_m, (int, float)) or not math.isfinite(measured_cep_m):
        return []
    if measured_cep_m <= 0.0:
        return []
    validation = _load_validation_for_rocket(rocket_id)
    if validation is None:
        return []
    ref_cep_m = validation.reference_cep_m
    if not isinstance(ref_cep_m, (int, float)) or not math.isfinite(ref_cep_m):
        return []
    if ref_cep_m <= 0.0:
        return []  # nonsensical reference; can't compute a ratio

    ratio = float(measured_cep_m) / float(ref_cep_m)
    if ratio <= CEP_DRIFT_WARN_RATIO:
        return []  # within published spec

    severity: Literal["warn", "error"]
    band: str
    if ratio > CEP_DRIFT_CRITICAL_RATIO:
        severity = "error"
        band = "critical"
    elif ratio > CEP_DRIFT_ERROR_RATIO:
        severity = "error"
        band = "significant"
    else:
        severity = "warn"
        band = "advisory"

    source = validation.reference_source or "unknown source"
    confidence = validation.reference_confidence or "unspecified"

    return [RunWarning(
        rule="rule-98-validation-cep-drift",
        severity=severity,
        message=(
            f"Measured CEP {float(measured_cep_m):.2f} m is "
            f"{ratio:.2f}x the published reference CEP "
            f"{float(ref_cep_m):.2f} m for {rocket_id!r} ({band}). "
            f"Reference: {source} (confidence: {confidence})."
        ),
        details={
            "rocket_id": rocket_id,
            "measured_cep_m": float(measured_cep_m),
            "reference_cep_m": float(ref_cep_m),
            "ratio": float(ratio),
            "drift_band": band,
            "reference_source": validation.reference_source,
            "reference_confidence": validation.reference_confidence,
            "thresholds": {
                "warn": CEP_DRIFT_WARN_RATIO,
                "error": CEP_DRIFT_ERROR_RATIO,
                "critical": CEP_DRIFT_CRITICAL_RATIO,
            },
        },
    )]


def collect_capabilities_compatibility_warnings(
    *,
    rocket_id: Optional[str],
    operator_guidance: Optional[str],
    operator_control: Optional[str],
    operator_navigation: Optional[str],
    operator_allocation: Optional[str],
) -> List[RunWarning]:
    """Phase 5 J-CATALOG-WIRE.5.CAPABILITIES — `capabilities` allow-list.

    The catalog's `capabilities` block (24/38 rockets) declares the
    GNC backends the rocket was designed for (e.g. AIM-9 Lite:
    ``control: [pid-cascade, three-loop]``). It captures **rocket-
    specific intent** that goes beyond the physics-derived
    ``stability``-class filter (Rule #18) and beyond the
    ``.deps.yaml::applicable_classifications`` algorithm declaration:
    the catalog author saying "this rocket was designed with these
    algorithms in mind; flying anything else is legitimate but worth
    surfacing for the certification review".

    When the operator picks a backend outside the rocket's
    capabilities, emit ONE ``warn`` per diverging axis — same pattern
    as ``collect_recommended_gnc_divergence_warnings`` (sandbox-warn
    only; never escalates to 422 even under ``strict_physics_check``
    — divergence is the wizard's whole point per R7.34).

    Defensive (Rule #13 / #38):
      * Unknown rocket OR no ``capabilities`` block → no warnings.
      * Operator's choice is ``None`` (factory default) → axis skipped.
      * Capability list for an axis is empty → axis skipped (no
        constraint declared).

    Distinction from sibling rules:
      * **Rule #18** (``collect_controller_compatibility_warnings``):
        gates on physics-derived ``stability.classification`` — rejects
        physically incompatible picks (PID on unstable rocket). This is
        the HARD safety rail.
      * **``recommended_gnc``** divergence: surfaces the catalog's
        single curated 3-tuple recommendation. This is the SOFT
        guidance for the typical operator workflow.
      * **``capabilities``** allow-list: surfaces the catalog's
        per-axis allow-set. Broader than ``recommended_gnc`` (a rocket
        designed for "pid-cascade or three-loop" has 2 capability
        entries but 1 recommendation). This is the catalog author's
        DESIGN ENVELOPE for the rocket's algorithm space.

    Rule #20 deterministic.

    @req SR-DSN-SANDBOX-WARN-004 Rule #14 Rule #36 Rule #38 Rule #98
    """
    cap = _load_capabilities_for_rocket(rocket_id)
    if cap is None:
        return []  # no capabilities block to enforce

    warnings: List[RunWarning] = []

    # The 4 axes mirror the recommended_gnc divergence pattern, plus
    # the guidance axis (capabilities declares it explicitly; the
    # recommendation block leaves it implicit in the curated triple
    # because guidance is operator-policy-driven — every guidance law
    # works on every rocket physically).
    axes = (
        ("guidance", operator_guidance, list(cap.guidance or [])),
        ("control", operator_control, list(cap.control or [])),
        ("navigation", operator_navigation, list(cap.navigation or [])),
        ("allocation", operator_allocation, list(cap.allocation or [])),
    )

    for axis_name, op_choice, allowed in axes:
        if not isinstance(op_choice, str) or not op_choice:
            continue  # operator didn't override → factory default in the allow-set
        if not allowed:
            continue  # catalog declared no constraint on this axis
        if op_choice in allowed:
            continue  # within capabilities
        warnings.append(RunWarning(
            rule="rule-98-capabilities-divergence",
            severity="warn",
            message=(
                f"GNC {axis_name} {op_choice!r} is outside the catalog's "
                f"declared capabilities for {rocket_id!r} "
                f"(allowed: {sorted(allowed)}). The run proceeds; this "
                f"advisory is for certification review only — flying "
                f"outside the design envelope is sandbox-legitimate but "
                f"may invalidate published performance claims."
            ),
            details={
                "rocket_id": rocket_id,
                "axis": axis_name,
                "operator_choice": op_choice,
                "catalog_capabilities": sorted(allowed),
            },
        ))

    return warnings


# J-APE — map the generated FlightPhase coarse CATEGORY (boost/coast/apogee/
# terminal/preflight/safe — Rule #52 SSOT) onto the `LAW_APPLICABLE_PHASES`
# registry vocabulary ({boost, midcourse, terminal}). A guidance law valid in
# coast is valid through apogee (both unpowered ballistic flight) and through
# the detailed `Midcourse` phase — all three collapse to the registry's
# `midcourse`. preflight/safe have no guidance applicability (return None ⇒
# the segment is not asserted).
_FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE: Dict[str, str] = {
    "boost": "boost",
    "coast": "midcourse",
    "apogee": "midcourse",
    "terminal": "terminal",
}


def _seg_field(seg: Any, *names: str) -> Any:
    """Read the first present field from a segment that may be a dict (snake_ OR
    camelCase keys) or a Pydantic model (snake_case attrs)."""
    if isinstance(seg, dict):
        for n in names:
            if n in seg and seg[n] is not None:
                return seg[n]
        return None
    for n in names:
        v = getattr(seg, n, None)
        if v is not None:
            return v
    return None


def _segment_entry_phase(segments: list, index: int) -> Optional[str]:
    """The `LAW_APPLICABLE_PHASES` phase a segment is KNOWN to start in, or
    ``None`` when its entry is runtime-dependent (not assertable — Rule #36).

    A segment's OWN guard is its EXIT condition (when to advance to the NEXT
    segment), NOT the phase it runs in — so the phase is resolved from the
    PRECEDING segment's exit:
      * first segment ⇒ ``boost`` (a guidance program starts at launch);
      * preceding guard ``flight_phase_reached`` ⇒ map its ``guard_value``
        (a detailed FlightPhase id 0–14) through the category SSOT;
      * any other preceding guard (time / altitude / velocity / burnout /
        manual / immediate) ⇒ runtime-dependent ⇒ ``None`` (not asserted).
    """
    if index == 0:
        return "boost"
    prev = segments[index - 1]
    guard = _seg_field(prev, "guard", "guard_type")
    if guard != "flight_phase_reached":
        return None
    raw = _seg_field(prev, "guard_value", "phase")
    if raw is None:
        return None
    try:
        phase_id = int(raw)
    except (TypeError, ValueError):
        return None
    category = flight_phase_category(phase_id)  # boost/coast/apogee/terminal/...
    return _FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE.get(category)


def collect_misapplied_guidance_warnings(
    *,
    guidance_program: Optional[list],
) -> List[RunWarning]:
    """J-APE (Per-Phase Law Applicability Enforcement, Rule #18 + Rule #13) —
    per-phase law applicability advisory.

    Checks each guidance program segment's ``law_id`` against the law's declared
    ``LAW_APPLICABLE_PHASES`` and emits a ``severity=error`` warning when the
    law is run in a phase outside its design regime. In sandbox mode the run
    proceeds; in strict mode (``strict_physics_check=true``) the caller converts
    error-severity warnings to HTTP 422. ``force_phase_override=True`` on a
    segment downgrades the warning to ``severity=warn`` (acknowledged advisory,
    documented in the audit chain) so the run proceeds even under strict.

    PHASE RESOLUTION (the aerospace-honest fix, 2026-06-23 — Rule #36): a
    segment's OWN guard is its EXIT condition, not the phase it runs in. The
    entry phase is resolved from the PRECEDING segment's ``flight_phase_reached``
    guard (or ``boost`` for the first segment) via :func:`_segment_entry_phase`.
    Segments whose entry is runtime-dependent (time / altitude / velocity /
    burnout guards on the preceding segment) are NOT asserted — no fabricated
    certainty, no false positives. (The pre-fix logic read each segment's OWN
    ``guard_value`` as a phase NAME, which mis-flagged every numeric-guard
    segment, e.g. a ``flight_phase_reached`` id ``11.0`` → ``"11.0"`` ∉ any
    applicable set.)

    SSOT: ``gnc_factories.LAW_APPLICABLE_PHASES`` (Rule #23 — single registry,
    imported lazily to avoid an import cycle). Unknown laws pass through (the
    RUNNABLE set / picker is the gate for "is this a real law").

    @req SR-GNC-PHASE-APPLICABILITY-001 Rule #18 Rule #13 Rule #36
    """
    if not guidance_program:
        return []

    from .gnc_factories import LAW_APPLICABLE_PHASES

    warnings: List[RunWarning] = []
    for i, seg in enumerate(guidance_program):
        law_id = _seg_field(seg, "law_id", "lawId")
        if not isinstance(law_id, str) or not law_id:
            continue
        applicable = LAW_APPLICABLE_PHASES.get(law_id)
        if applicable is None:
            continue  # unknown law — picker should have refused; pass through

        resolved_phase = _segment_entry_phase(guidance_program, i)
        if resolved_phase is None:
            continue  # runtime-dependent entry — not assertable (Rule #36)
        if resolved_phase in applicable:
            continue  # applicable — no warning

        forced = bool(_seg_field(seg, "force_phase_override", "forcePhaseOverride"))
        warnings.append(RunWarning(
            rule="rule-jape-misapplied-guidance",
            severity="warn" if forced else "error",
            message=(
                f"Guidance law {law_id!r} is designed for "
                f"{sorted(applicable)} only; segment {i} runs in "
                f"phase={resolved_phase!r}."
                + (" Operator override acknowledged."
                   if forced else
                   " Move the segment, pick an applicable law, or tick the "
                   "per-segment Override if intended. The run proceeds "
                   "(sandbox); strict_physics_check rejects this combo.")
            ),
            details={
                "segment_index": i,
                "law_id": law_id,
                "resolved_phase": resolved_phase,
                "applicable_phases": sorted(applicable),
                "force_override": forced,
            },
        ))

    return warnings


# ---------------------------------------------------------------------------
# Sensor fault open-loop transparency (Rule #13 + Rule #99)
# ---------------------------------------------------------------------------


def _has_sensor_faults(sensors_cfg: Any) -> bool:
    """Return True when the SensorsConfig carries at least one populated fault.

    Mirrors the same None-guard logic in ``gnc_factories.build_sensor_faults``
    to keep a single truth for "faults are present" (Rule #23). Deterministic,
    no side effects (Rule #20).
    """
    if sensors_cfg is None:
        return False
    faults = getattr(sensors_cfg, "faults", None)
    if faults is None:
        return False
    return bool(faults.model_dump(exclude_none=True))


def collect_sensor_fault_open_loop_warnings(
    *, sensors_cfg: Any, gnc_specified: bool
) -> List[RunWarning]:
    """Rule #13 + Rule #99 — sensor faults have no effect without GNC.

    When the operator authors sensor faults (gyro_stuck, gps_dropout, etc.)
    but the run has no navigation backend (open-loop / ballistic), the faults
    are silently ignored because only the ``ClosedLoopRunner`` processes them.
    This function surfaces that fact as a ``warn``-severity advisory so the
    operator knows their fault scenario is inert.

    Non-blocking (sandbox philosophy): the run proceeds ballistically. The
    operator can either add a navigation backend to make the faults active,
    or ignore the warning for a baseline comparison.

    @req Rule #13 Rule #99 SR-DSN-SANDBOX-WARN-004
    """
    if gnc_specified:
        return []
    if not _has_sensor_faults(sensors_cfg):
        return []
    return [RunWarning(
        rule="rule-99-sensor-fault-no-effect",
        severity="warn",
        message=(
            "Sensor faults are authored but have no effect in open-loop mode — "
            "they require a navigation backend (EKF/UKF) to corrupt. Add a "
            "navigation_backend to activate them, or remove the faults to "
            "silence this warning."
        ),
        details={
            "reason": "no_navigation_backend",
            "fix_hint": (
                "Sensor faults are processed by the ClosedLoopRunner which "
                "only exists when GNC backends are specified. In open-loop "
                "(ballistic) mode the simulator steps without a navigation "
                "filter, so there is nothing to inject faults into."
            ),
        },
    )]


# ---------------------------------------------------------------------------
# Guidance authority + closed-loop saturation transparency
# ---------------------------------------------------------------------------


def collect_guidance_no_authority_warnings(
    *, guidance_program: Any, guidance_backend: Optional[str], guidance_params: Any
) -> List[RunWarning]:
    """Disclose guidance segments whose executable contract has no command.

    Passthrough and the Lambert planning alias are valid intentional coast
    choices, so they are not rejected. They must not, however, look like active
    steering laws merely because the sequencer granted them authority.
    """
    from .guidance_reference_contracts import effective_output_contract

    segments = list(guidance_program or [])
    authored: list[tuple[int, str]] = []
    if segments:
        for index, segment in enumerate(segments):
            law_id = _seg_field(segment, "law_id", "lawId")
            if isinstance(law_id, str) and law_id:
                authored.append((index, law_id))
    elif isinstance(guidance_backend, str) and guidance_backend:
        authored.append((0, guidance_backend))

    req = type("_GuidanceWarningRequest", (), {"guidance_params": guidance_params})()
    warnings: List[RunWarning] = []
    for index, law_id in authored:
        domains, composition, _reference_domains = effective_output_contract(
            law_id, req
        )
        if domains or composition != "none":
            continue
        warnings.append(
            RunWarning(
                rule="rule-16-guidance-no-command-authority",
                severity="warn",
                message=(
                    f"Guidance segment {index} ({law_id}) has sequencer authority "
                    "but produces no controller-facing command. The interval is "
                    "an intentional coast/no-guidance interval; the controller "
                    "receives no steering reference."
                ),
                details={
                    "segment_index": index,
                    "law_id": law_id,
                    "effective_output_domains": [],
                    "controller_selected_domains": [],
                    "runtime_effect": "no_controller_command",
                },
            )
        )
    return warnings


def collect_guidance_parameter_scope_warnings(
    *, guidance_program: Any, guidance_backend: Optional[str], guidance_params: Any
) -> List[RunWarning]:
    """Disclose authored guidance parameters that selected laws do not consume."""
    if guidance_params is None:
        return []
    cutoff = getattr(guidance_params, "los_rate_filter_cutoff_hz", None)
    if cutoff is None:
        return []

    authored: list[tuple[int, str]] = []
    for index, segment in enumerate(list(guidance_program or [])):
        law_id = _seg_field(segment, "law_id", "lawId")
        if isinstance(law_id, str) and law_id:
            authored.append((index, law_id.lower()))
    if not authored and isinstance(guidance_backend, str) and guidance_backend:
        authored.append((0, guidance_backend.lower()))

    from .gnc_factories import PN_SIDE_LOS_FILTER_GUIDANCE_BACKENDS

    ignored = [
        {"segment_index": index, "law_id": law_id}
        for index, law_id in authored
        if law_id not in PN_SIDE_LOS_FILTER_GUIDANCE_BACKENDS
    ]
    if not ignored:
        return []
    consuming = [
        {"segment_index": index, "law_id": law_id}
        for index, law_id in authored
        if law_id in PN_SIDE_LOS_FILTER_GUIDANCE_BACKENDS
    ]
    ignored_labels = ", ".join(
        f"{item['law_id']} (segment {item['segment_index'] + 1})"
        for item in ignored
    )
    consuming_labels = ", ".join(
        f"{item['law_id']} (segment {item['segment_index'] + 1})"
        for item in consuming
    )
    consuming_disclosure = (
        f" Consuming segment(s): {consuming_labels}."
        if consuming_labels
        else " No selected segment consumes this parameter."
    )
    return [RunWarning(
        rule="rule-16-guidance-parameter-scope",
        severity="warn",
        message=(
            "The authored LOS-rate filter cutoff is consumed only by PN/APN. "
            f"Ignored segment(s): {ignored_labels}."
            f"{consuming_disclosure}"
        ),
        details={
            "parameter": "los_rate_filter_cutoff_hz",
            "configured_value_hz": float(cutoff),
            "ignored_segments": ignored,
            "consuming_segments": consuming,
            "runtime_effect": "ignored_by_listed_laws",
        },
    )]


def collect_guidance_parameter_scope_runtime_warnings(
    *, trace: Any, guidance_params: Any
) -> List[RunWarning]:
    """Use runtime controller selection to disclose a capped but unused channel."""
    if guidance_params is None:
        return []
    cap = getattr(guidance_params, "accel_cmd_max", None)
    if cap is None:
        return []
    fired = [sample for sample in (trace or []) if bool(sample.control_fired)]
    if not fired:
        return []
    selected = [
        tuple(sample.guidance.controller_selected_output_domains or [])
        for sample in fired
    ]
    accel_selected = sum("acceleration_ned" in domains for domains in selected)
    if accel_selected:
        return []
    selected_domains = sorted({domain for domains in selected for domain in domains})
    return [RunWarning(
        rule="rule-16-guidance-accel-cap-unselected",
        severity="warn",
        message=(
            f"The acceleration-command cap ({float(cap):g} m/s²) clipped only "
            "the guidance acceleration_ned output, but the controller never "
            "selected that channel during this run. Path changes are therefore "
            "not expected when the controller tracks another channel such as "
            "attitude_quaternion."
        ),
        details={
            "parameter": "accel_cmd_max",
            "configured_value_m_s2": float(cap),
            "control_samples": len(fired),
            "acceleration_channel_selected_samples": 0,
            "controller_selected_output_domains": selected_domains,
            "runtime_effect": "guidance_output_capped_but_not_controller_selected",
        },
    )]


def collect_control_saturation_warnings(*, trace: Any) -> List[RunWarning]:
    """Summarise sustained control saturation from the authoritative trace."""
    fired = [sample for sample in (trace or []) if bool(sample.control_fired)]
    if not fired:
        return []
    saturated = [sample for sample in fired if bool(sample.control.saturated)]
    count = len(saturated)
    fraction = count / len(fired)
    # One isolated clipped tick is visible in the raw trace but not a design
    # advisory. Sustained saturation is either >=3 control updates or >=10% of
    # the active control samples, whichever establishes the condition first.
    if count == 0 or (count < 3 and fraction < 0.10):
        return []

    longest = 0
    current = 0
    for sample in fired:
        if bool(sample.control.saturated):
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    first_t = float(saturated[0].t)
    last_t = float(saturated[-1].t)
    selected_domains = sorted(
        {
            domain
            for sample in fired
            for domain in (sample.guidance.controller_selected_output_domains or [])
        }
    )
    return [
        RunWarning(
            rule="rule-17-control-saturation",
            severity="warn",
            message=(
                f"Control saturated on {count}/{len(fired)} active samples "
                f"({fraction:.1%}); guidance-gain changes may be masked by the "
                "controller moment limit."
            ),
            details={
                "saturated_samples": count,
                "control_samples": len(fired),
                "saturated_fraction": fraction,
                "longest_consecutive_saturated_samples": longest,
                "first_saturated_at_s": first_t,
                "last_saturated_at_s": last_t,
                "controller_selected_output_domains": selected_domains,
            },
        )
    ]


def collect_guidance_limiting_warnings(*, trace: Any) -> List[RunWarning]:
    """Disclose when guidance gains are hidden by an acceleration limiter."""
    fired = [sample for sample in (trace or []) if bool(sample.guidance_fired)]
    if not fired:
        return []
    limited = [
        sample for sample in fired
        if bool(getattr(sample.guidance, "accel_cmd_limited", False))
    ]
    if not limited:
        return []
    fraction = len(limited) / len(fired)
    return [
        RunWarning(
            rule="rule-99-guidance-command-limited",
            severity="warn",
            message=(
                f"Guidance acceleration was limited on {len(limited)}/"
                f"{len(fired)} active samples ({fraction:.1%}); gain changes "
                "can produce the same effective command while this limit is active."
            ),
            details={
                "limited_samples": len(limited),
                "guidance_samples": len(fired),
                "limited_fraction": fraction,
                "first_limited_at_s": float(limited[0].t),
                "last_limited_at_s": float(limited[-1].t),
                "raw_field": "guidance.accel_cmd_raw_ned",
                "effective_field": "guidance.accel_cmd_ned",
            },
        )
    ]
