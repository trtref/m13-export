# SPDX-License-Identifier: Apache-2.0
"""Controller-scoped catalog control-tuning contract (J-CAT-CONTROL series).

CATALOG_CONTROL_COMPLETENESS_PLAN.md §3/§4 — the single source of truth for
what "a complete control catalog" means, per controller backend (Rule #104:
the contract is controller-scoped; LQR/H∞/INDI are never forced to author
fields they do not consume).

This module is deliberately PURE STDLIB (no pydantic, no pybind, no yaml) so
that:

  * ``tools/check_catalog_control_completeness.py`` can import it by file
    path in pure-doc CI (the same pattern ``tools/write_recommended_gnc.py``
    uses for ``_guidance_program.py``),
  * ``tools/write_recommended_gnc.py`` can materialize full control_tuning
    blocks without the compiled ``jihad_py`` module,
  * ``m13_py.server.control_materialize`` can cross-verify the
    ``PID_CASCADE_CPP_DEFAULTS`` table against the LIVE pybind
    ``PIDCascadeParams`` defaults (Rule #14 parity — drift in the C++
    defaults fails loud instead of silently changing the meaning of the
    table below).

Provenance tiers (plan §3) — three, not two:

  * ``catalog``               — value written explicitly in the YAML.
  * ``inherits_cpp_default``  — field deliberately absent, C++ default is
                                the reference, DECLARED in the contract.
  * ``implicit-default-gap``  — field absent without declaration. FORBIDDEN
                                in a ``completeness: full`` contract.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# pid-cascade wire fields (schemas.ControlParams flat keys) — the contract
# universe for controller "pid-cascade".
# ---------------------------------------------------------------------------

#: Inner rate-loop per-axis PID gains (J-UI-REACH-PH1.2 wire names).
PID_CASCADE_RATE_GAIN_FIELDS: Tuple[str, ...] = (
    "kp_pitch", "ki_pitch", "kd_pitch",
    "kp_yaw", "ki_yaw", "kd_yaw",
    "kp_roll", "ki_roll", "kd_roll",
)

#: Outer attitude-loop tuning (J-UI-REACH-PH2.1 wire names).
PID_CASCADE_ATTITUDE_FIELDS: Tuple[str, ...] = (
    "k_att_pitch", "k_att_yaw", "k_att_roll",
    "k_att_i_pitch", "k_att_i_yaw", "k_att_i_roll",
    "att_integrator_clamp_roll", "att_integrator_clamp_pitch",
    "att_integrator_clamp_yaw",
    "att_integrator_leak_hz",
    "omega_cmd_max",
)

#: Rate-loop filter + saturation + clamp (J-UI-REACH-PH2.2 wire names).
PID_CASCADE_RATE_LOOP_FIELDS: Tuple[str, ...] = (
    "omega_lpf_alpha", "omega_lpf_cutoff_hz",
    "moment_max_roll", "moment_max_pitch", "moment_max_yaw",
    "integrator_clamp_roll", "integrator_clamp_pitch", "integrator_clamp_yaw",
)

#: Alpha-hold authority POLICY knobs (J-ALPHA-AUTH wire names). Operator-
#: facing scalars that turn on / size the sustained-α authority (the M130
#: gap closure). The AERO/geometry INPUTS they act on (Cm_α/Cn_β/S/d) are
#: NOT here — those are catalog-DERIVED at runtime (Rule #37) and declared
#: as the ``alpha_auth_aero`` expert_excluded family below. All four default
#: to the C++ canonical (feature OFF) so materialising them across every
#: catalog is bit-exact (Rule #20).
PID_CASCADE_ALPHA_AUTH_FIELDS: Tuple[str, ...] = (
    "alpha_trim_ff_gain",
    "integral_authority_qbar_coeff",
    "moment_max_qbar_coeff",
    "alpha_ff_limit_rad",
)

#: Control-layer altitude-hold PID knobs (J-CTRL-ALT-HOLD wire names). The
#: q̄-scheduled single-loop altitude autopilot RELOCATED out of
#: BoostAltHoldGuidance and into PIDCascadeAutopilot (Rule #102/#104): guidance
#: hands the setpoint down (GuidanceCmd.alt_setpoint_m), this loop closes it on
#: fin authority. Ten gains + one OUTPUT-MODE flag
#: (``alt_hold_direct_fin_output``). All default to the C++ canonical
#: (feature OFF: kp/ki/kd/rate-damp 0.0, mode flag false) so materialising them
#: across every catalog is bit-exact (Rule #20). Only a catalog that sets
#: ``alt_hold_kp_per_qbar > 0`` AND a guidance law emitting a setpoint
#: activates the loop.
PID_CASCADE_ALT_HOLD_FIELDS: Tuple[str, ...] = (
    "alt_hold_kp_per_qbar",
    "alt_hold_ki",
    "alt_hold_kd",
    "alt_hold_err_norm_scale",
    "alt_hold_integral_clamp",
    "alt_hold_p_term_clamp_rad",
    "alt_hold_d_term_clamp_rad",
    "alt_hold_k_rate_damp",
    "alt_hold_rate_filter_beta",
    "alt_hold_cmd_limit_rad",
    "alt_hold_direct_fin_output",
)

#: The single boolean OUTPUT-MODE flag inside the alt-hold group. Handled
#: apart from the numeric machinery (``float()`` / envelope) where needed.
PID_CASCADE_BOOL_FIELDS: Tuple[str, ...] = (
    "alt_hold_direct_fin_output",
)

#: All operator-facing runtime-affecting pid-cascade fields (plan §3 item 1).
#: NOTE: the altitude-hold FEATURE group is intentionally NOT here — it is an
#: opt-in feature (default OFF) so a catalog that does not use altitude hold is
#: NOT forced to author 11 alt-hold fields to claim ``completeness: full``.
#: The alt-hold fields are still legal keys (PID_CASCADE_ALL_KEYS), carry C++
#: defaults, are classified + materialized + reported — just not mandatory.
PID_CASCADE_OPERATOR_FIELDS: Tuple[str, ...] = (
    PID_CASCADE_RATE_GAIN_FIELDS
    + PID_CASCADE_ATTITUDE_FIELDS
    + PID_CASCADE_RATE_LOOP_FIELDS
    + PID_CASCADE_ALPHA_AUTH_FIELDS
)

#: Expert anti-windup back-calculation fields (audience("expert") in
#: schemas.ControlParams; plan §3 item 2 — pin or explicitly exclude).
PID_CASCADE_EXPERT_FIELDS: Tuple[str, ...] = (
    "kaw_att_back_calc_roll", "kaw_att_back_calc_pitch", "kaw_att_back_calc_yaw",
    "kaw_back_calc_roll", "kaw_back_calc_pitch", "kaw_back_calc_yaw",
)

#: Expert field families → their per-axis members (contract expert_policy keys).
PID_CASCADE_EXPERT_FAMILIES: Dict[str, Tuple[str, ...]] = {
    "kaw_att_back_calc": (
        "kaw_att_back_calc_roll", "kaw_att_back_calc_pitch",
        "kaw_att_back_calc_yaw",
    ),
    "kaw_back_calc": (
        "kaw_back_calc_roll", "kaw_back_calc_pitch", "kaw_back_calc_yaw",
    ),
    # J-ALPHA-AUTH — the alpha-hold aero/geometry INPUTS (Cm_α/Cn_β/S/d).
    # ALWAYS expert_excluded: they are DERIVED at runtime from the aero
    # tables the sim flies (gnc_factories._apply_alpha_auth_aero, Rule #37),
    # never hand-authored in the catalog. A researcher may still override
    # them via the RunRequest.control_params API wire (audience("expert")),
    # but the catalog must not carry them (that would freeze a design-time
    # estimate as operator truth — Rule #34).
    "alpha_auth_aero": (
        "cm_alpha_per_rad", "cn_beta_per_rad", "ref_area_m2", "ref_length_m",
    ),
}

#: Broadcast triples — each covers three per-axis fields when the per-axis
#: keys are absent (`_apply_pid_gains` stage-1 semantics).
PID_CASCADE_BROADCAST_COVERS: Dict[str, Tuple[str, ...]] = {
    "pid_kp": ("kp_pitch", "kp_yaw", "kp_roll"),
    "pid_ki": ("ki_pitch", "ki_yaw", "ki_roll"),
    "pid_kd": ("kd_pitch", "kd_yaw", "kd_roll"),
}

#: Every key a pid-cascade ``control_tuning`` block may legally carry.
PID_CASCADE_ALL_KEYS: Tuple[str, ...] = (
    PID_CASCADE_OPERATOR_FIELDS
    + PID_CASCADE_EXPERT_FIELDS
    + PID_CASCADE_ALT_HOLD_FIELDS
    + tuple(PID_CASCADE_BROADCAST_COVERS)
)

# ---------------------------------------------------------------------------
# C++ canonical defaults — MUST mirror core_cpp/include/jihad/gnc/control.hpp
# ``struct PIDCascadeParams`` field-for-field. Verified against the LIVE
# pybind object by ``control_materialize.verify_cpp_defaults_parity()`` +
# ``py_glue/tests/test_catalog_control_materialization.py`` (Rule #14 —
# a C++ default change that is not mirrored here fails loud).
# ---------------------------------------------------------------------------
PID_CASCADE_CPP_DEFAULTS: Dict[str, float] = {
    # Inner rate loop (control.hpp: Kp/Ki/Kd_rate_<axis>)
    "kp_pitch": 0.30, "ki_pitch": 0.05, "kd_pitch": 0.005,
    "kp_yaw": 0.30, "ki_yaw": 0.05, "kd_yaw": 0.005,
    "kp_roll": 0.05, "ki_roll": 0.005, "kd_roll": 0.001,
    # Outer attitude loop (K_att_* / K_att_i_* / clamps / leak / omega sat)
    "k_att_pitch": 4.0, "k_att_yaw": 4.0, "k_att_roll": 4.0,
    "k_att_i_pitch": 0.0, "k_att_i_yaw": 0.0, "k_att_i_roll": 0.0,
    "att_integrator_clamp_roll": 1.0,
    "att_integrator_clamp_pitch": 1.0,
    "att_integrator_clamp_yaw": 1.0,
    "att_integrator_leak_hz": 0.0,
    "omega_cmd_max": 5.0,
    # Rate-loop filter + saturation + clamp
    "omega_lpf_alpha": 0.7,
    "omega_lpf_cutoff_hz": 0.0,
    "moment_max_roll": 0.5, "moment_max_pitch": 5.0, "moment_max_yaw": 5.0,
    "integrator_clamp_roll": 1.0,
    "integrator_clamp_pitch": 5.0,
    "integrator_clamp_yaw": 5.0,
    # Alpha-hold authority policy knobs (J-ALPHA-AUTH). Feature OFF at the
    # C++ canonical: gain/coeffs 0.0, |α| feedforward clamp 0.349 rad (≈20°).
    "alpha_trim_ff_gain": 0.0,
    "integral_authority_qbar_coeff": 0.0,
    "moment_max_qbar_coeff": 0.0,
    "alpha_ff_limit_rad": 0.349,
    # Expert anti-windup back-calculation (0 = legacy conditional rollback)
    "kaw_att_back_calc_roll": 0.0,
    "kaw_att_back_calc_pitch": 0.0,
    "kaw_att_back_calc_yaw": 0.0,
    "kaw_back_calc_roll": 0.0,
    "kaw_back_calc_pitch": 0.0,
    "kaw_back_calc_yaw": 0.0,
    # Control-layer altitude-hold PID (J-CTRL-ALT-HOLD). Feature OFF at the
    # C++ canonical: kp/ki/kd/rate-damp 0.0, mode flag false (⇒ 0.0), the
    # shape/clamp knobs at their M130 reference values. Mirrors
    # control.hpp PIDCascadeParams alt_hold_* field-for-field.
    "alt_hold_kp_per_qbar": 0.0,
    "alt_hold_ki": 0.0,
    "alt_hold_kd": 0.0,
    "alt_hold_err_norm_scale": 1.8,
    "alt_hold_integral_clamp": 1.5,
    "alt_hold_p_term_clamp_rad": 0.15,
    "alt_hold_d_term_clamp_rad": 0.3,
    "alt_hold_k_rate_damp": 0.0,
    "alt_hold_rate_filter_beta": 0.7,
    "alt_hold_cmd_limit_rad": 0.174533,
    "alt_hold_direct_fin_output": 0.0,
}

#: Controllers with a defined completeness contract. Other controllers
#: (lqr / h-infinity / dynamic-inversion / passthrough / three-loop) have NO
#: required field set — Rule #104 explicitly allows them to omit
#: ``control_tuning`` (⇒ C++ defaults) until their own contract is authored.
CONTRACTED_CONTROLLERS: Tuple[str, ...] = ("pid-cascade",)

#: Contract completeness enum (plan §3).
COMPLETENESS_LEVELS: Tuple[str, ...] = ("full", "partial")

#: Expert-policy enum for a family: pin zeros bit-exact, or exclude with reason.
EXPERT_POLICIES: Tuple[str, ...] = ("pinned_zero", "expert_excluded")

#: Rollout classification enum (plan Phase 5).
CLASSIFICATIONS: Tuple[str, ...] = (
    "full", "partial", "reference_defaulted", "fail", "not_applicable",
)


def classify_sources(control_tuning: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Per-field provenance for a pid-cascade ``control_tuning`` block.

    Returns ``{field: source}`` over ALL pid-cascade fields where source is:

    * ``catalog``            — the per-axis key is written in the block.
    * ``catalog_broadcast``  — covered by a ``pid_kp/ki/kd`` broadcast key.
    * ``cpp_default``        — operator field absent (C++ default rules).
    * ``expert_default``     — expert field absent (C++ default rules).
    """
    tuning = control_tuning or {}
    broadcast_covered = set()
    for bkey, members in PID_CASCADE_BROADCAST_COVERS.items():
        if bkey in tuning:
            broadcast_covered.update(members)
    out: Dict[str, str] = {}
    for field in PID_CASCADE_OPERATOR_FIELDS:
        if field in tuning:
            out[field] = "catalog"
        elif field in broadcast_covered:
            out[field] = "catalog_broadcast"
        else:
            out[field] = "cpp_default"
    for field in PID_CASCADE_EXPERT_FIELDS:
        out[field] = "catalog" if field in tuning else "expert_default"
    # Altitude-hold FEATURE group — legal + reported, not mandatory.
    for field in PID_CASCADE_ALT_HOLD_FIELDS:
        out[field] = "catalog" if field in tuning else "cpp_default"
    return out


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def evaluate_contract(
    recommended_gnc: Dict[str, Any], rocket_id: str
) -> Tuple[List[str], List[str], str]:
    """Validate a ``recommended_gnc`` block against the completeness contract.

    Returns ``(violations, warnings, classification)``. ``violations`` are
    Rule #13 fail-loud errors (each names the rocket + the missing/invalid
    field); ``warnings`` are advisory. ``classification`` is one of
    ``CLASSIFICATIONS`` (plan Phase 5 rollout taxonomy).
    """
    violations: List[str] = []
    warnings: List[str] = []

    controller = recommended_gnc.get("control")
    status = recommended_gnc.get("status")
    tuning = recommended_gnc.get("control_tuning")
    contract = recommended_gnc.get("control_tuning_contract")

    if tuning is not None and not isinstance(tuning, dict):
        violations.append(
            f"{rocket_id}: control_tuning must be a mapping, "
            f"got {type(tuning).__name__}"
        )
        tuning = None
    if contract is not None and not isinstance(contract, dict):
        violations.append(
            f"{rocket_id}: control_tuning_contract must be a mapping, "
            f"got {type(contract).__name__}"
        )
        contract = None

    if controller not in CONTRACTED_CONTROLLERS:
        # Rule #104 — no required set for this controller. A contract that
        # names a contracted controller anyway is a mismatch.
        if contract is not None and contract.get("controller") != controller:
            violations.append(
                f"{rocket_id}: control_tuning_contract.controller="
                f"{contract.get('controller')!r} does not match "
                f"recommended_gnc.control={controller!r}"
            )
        classification = "fail" if status == "fail" else "not_applicable"
        return violations, warnings, classification

    tuning = tuning or {}

    # Unknown keys are typo hazards — a misspelled field silently falls back
    # to the C++ default (the exact implicit-default-gap this plan forbids).
    unknown = sorted(k for k in tuning if k not in PID_CASCADE_ALL_KEYS)
    for key in unknown:
        violations.append(
            f"{rocket_id}: control_tuning key {key!r} is not a pid-cascade "
            f"wire field (typo? silent fallback to C++ default forbidden)"
        )

    # Broadcast + per-axis coexistence: legal (per-axis wins) but flag when a
    # per-axis value CONTRADICTS the broadcast — the YAML then reads
    # ambiguously (plan Phase 1 item 5).
    for bkey, members in PID_CASCADE_BROADCAST_COVERS.items():
        if bkey not in tuning:
            continue
        for member in members:
            if member in tuning and tuning[member] != tuning[bkey]:
                warnings.append(
                    f"{rocket_id}: {bkey}={tuning[bkey]!r} broadcast is "
                    f"contradicted by per-axis {member}={tuning[member]!r} "
                    f"(per-axis wins on the wire; prefer per-axis-only "
                    f"authoring for clarity)"
                )

    sources = classify_sources(tuning)

    if contract is None:
        # No contract declared: legacy block. Classify honestly.
        if status == "fail":
            return violations, warnings, "fail"
        authored = [f for f in PID_CASCADE_OPERATOR_FIELDS
                    if sources[f] in ("catalog", "catalog_broadcast")]
        if not authored:
            return violations, warnings, "reference_defaulted"
        return violations, warnings, "partial"

    # ── Contract structural validation ────────────────────────────────
    c_controller = contract.get("controller")
    if c_controller != controller:
        violations.append(
            f"{rocket_id}: control_tuning_contract.controller="
            f"{c_controller!r} does not match recommended_gnc.control="
            f"{controller!r}"
        )
    completeness = contract.get("completeness")
    if completeness not in COMPLETENESS_LEVELS:
        violations.append(
            f"{rocket_id}: control_tuning_contract.completeness="
            f"{completeness!r} not in {list(COMPLETENESS_LEVELS)}"
        )

    inherits = contract.get("inherits_cpp_default") or []
    if not isinstance(inherits, list):
        violations.append(
            f"{rocket_id}: control_tuning_contract.inherits_cpp_default "
            f"must be a list of field names"
        )
        inherits = []
    for field in inherits:
        if field not in PID_CASCADE_OPERATOR_FIELDS:
            violations.append(
                f"{rocket_id}: inherits_cpp_default names {field!r} which is "
                f"not a pid-cascade operator field"
            )
        elif field in tuning:
            violations.append(
                f"{rocket_id}: {field!r} is BOTH in control_tuning and "
                f"declared inherits_cpp_default — pick one provenance tier"
            )

    if completeness != "full":
        classification = "fail" if status == "fail" else "partial"
        return violations, warnings, classification

    # ── completeness: full — no implicit-default-gap allowed ──────────
    for field in PID_CASCADE_OPERATOR_FIELDS:
        if sources[field] in ("catalog", "catalog_broadcast"):
            continue
        if field in inherits:
            continue  # declared inherits_cpp_default — allowed in full
        violations.append(
            f"{rocket_id}: completeness=full but operator field {field!r} "
            f"is an implicit-default-gap (write it in control_tuning or "
            f"declare it in inherits_cpp_default)"
        )

    # Expert families: pinned_zero (all members present, exactly 0.0) or
    # expert_excluded with a recorded reason (plan §3 item 2).
    expert_policy = contract.get("expert_policy") or {}
    if not isinstance(expert_policy, dict):
        violations.append(
            f"{rocket_id}: control_tuning_contract.expert_policy must be a "
            f"mapping of family → policy"
        )
        expert_policy = {}
    for family, members in PID_CASCADE_EXPERT_FAMILIES.items():
        policy = expert_policy.get(family)
        policy_name = policy.get("policy") if isinstance(policy, dict) else policy
        if policy_name not in EXPERT_POLICIES:
            violations.append(
                f"{rocket_id}: completeness=full requires expert_policy."
                f"{family} in {list(EXPERT_POLICIES)}, got {policy_name!r}"
            )
            continue
        if policy_name == "pinned_zero":
            for member in members:
                value = tuning.get(member)
                if not _is_number(value) or float(value) != 0.0:
                    violations.append(
                        f"{rocket_id}: expert_policy.{family}=pinned_zero "
                        f"requires control_tuning.{member} == 0.0, got "
                        f"{value!r}"
                    )
        else:  # expert_excluded
            reason = policy.get("reason") if isinstance(policy, dict) else None
            if not reason:
                violations.append(
                    f"{rocket_id}: expert_policy.{family}=expert_excluded "
                    f"requires a recorded reason "
                    f"({{policy: expert_excluded, reason: ...}})"
                )
            for member in members:
                if member in tuning:
                    violations.append(
                        f"{rocket_id}: expert_policy.{family}=expert_excluded "
                        f"but {member!r} is authored in control_tuning — "
                        f"contradictory policy"
                    )

    if status == "fail":
        return violations, warnings, "fail"
    classification = "full" if not violations else "partial"
    return violations, warnings, classification


def materialize_full_tuning(
    control_params: Optional[Dict[str, Any]],
) -> Dict[str, float]:
    """Expand a (possibly partial) pid-cascade tuning dict to the FULL set.

    Pure-dict semantics of ``gnc_factories._apply_pid_gains``: broadcast
    triples fill their three axes first, explicit per-axis keys override,
    every remaining field takes the C++ canonical default from
    ``PID_CASCADE_CPP_DEFAULTS``. Used by ``tools/write_recommended_gnc.py``
    (plan Phase 5 option أ) so a campaign-derived catalog block is always
    materialized-complete — never a 4-field partial recipe.
    """
    src = control_params or {}
    # J-CTRL-ALT-HOLD-MIGRATION — the alt-hold PID is an OPTIONAL feature group
    # (PID_CASCADE_ALT_HOLD_FIELDS). It is materialized ONLY for a rocket that
    # actually opts in (authors at least one alt_hold_* key, e.g. Qabthah1). A
    # pid-cascade rocket that does not use altitude-hold keeps its verbatim
    # block — forcing 11 inert alt_hold_* defaults into every pid-cascade block
    # would drift 27 unrelated catalog references (Rule #104 never forces a
    # controller to author fields it does not consume).
    authors_alt_hold = any(
        field in src and src[field] is not None
        for field in PID_CASCADE_ALT_HOLD_FIELDS
    )
    active_fields = PID_CASCADE_OPERATOR_FIELDS + PID_CASCADE_EXPERT_FIELDS + (
        PID_CASCADE_ALT_HOLD_FIELDS if authors_alt_hold else ()
    )
    out: Dict[str, float] = {
        field: PID_CASCADE_CPP_DEFAULTS[field] for field in active_fields
    }
    for bkey, members in PID_CASCADE_BROADCAST_COVERS.items():
        if bkey in src and _is_number(src[bkey]):
            for member in members:
                out[member] = float(src[bkey])
    for field in active_fields:
        if field in PID_CASCADE_BOOL_FIELDS:
            # Output-mode flag: copy as 0.0/1.0 (the table stores it numeric).
            if field in src and src[field] is not None:
                out[field] = 1.0 if bool(src[field]) else 0.0
        elif field in src and _is_number(src[field]):
            out[field] = float(src[field])
    return out
