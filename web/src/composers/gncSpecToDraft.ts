/**
 * Catalog `recommended_gnc` → wizard `GncDraft` fragment (J-GNC.2.2).
 *
 * Pure forward converter for the "apply recommended stack" action: a rocket
 * may ship a catalog-derived GNC recommendation (`RocketProperties
 * .recommended_gnc`); this maps it onto the Stage 3 stack sections
 * (navigation / control / allocation / guidance) plus optional actuator
 * model when the catalog carries one, so `useGncStore.update()` can
 * shallow-merge it into the operator's draft. Mirrors the
 * `specToDraft.ts` composer idiom — pure, exported, unit-tested — so the
 * merge contract is testable without mounting the wizard (Rule #22 / Rule #23).
 *
 * Mapping contract
 * ─────────────────────────────────────────────────────────────────────────
 * The recommendation addresses backend selection, the guidance program, and
 * catalog-pinned tuning that was present during the verified campaign. Control
 * deliberately maps only catalog-owned fields: `defaultControlSpec()` contains
 * UI/editor PID seeds, and promoting those seeds into run-wire truth changes
 * the verified flight.
 *
 *   gncMode    : rec.gnc_mode (`fused_reserve` maps to draft `fused-reserve`)
 *   frgParams  : always null; the catalog/native FRG source remains authoritative
 *   navigation : default Q/R diagonals  + backend + rec.navigation_tuning
 *   separated  : control + allocation + guidance from their catalog blocks
 *   fused      : control + allocation + guidance are cleared atomically
 *   actuators  : present only when rec.actuator_model is present
 *
 * Guidance per-phase: only the NON-NULL phases of `rec.guidance` are written.
 * A phase the campaign left `null`/undefined is omitted from `perPhase`
 * (matching its `Partial<Record<…>>` shape) rather than invented — the
 * operator picks it on Page 3.3 (Rule #36 — never fabricate a value the
 * source did not supply). The default `perPhase` from `defaultGuidanceSpec()`
 * is therefore fully replaced by the recommendation's plan (the spread only
 * survives for `pnGain`).
 *
 * Returns a `Partial<GncDraft>` containing only catalog-owned sections, so the
 * store's shallow-merge leaves untouched sections (sensors, seeker, tuning,
 * authoring metadata, and actuators when no catalog actuator model exists)
 * alone.
 *
 * @req Rule #14 Rule #22 Rule #23 Rule #36
 */
import {
  defaultAllocationSpec,
  defaultGuidanceSpec,
  defaultNavigationSpec,
} from "@/types/gnc";
import type {
  AllocationBackend,
  AllocationSpec,
  ActuatorSubsystems,
  ControlBackend,
  ControlSpec,
  GncDraft,
  GuidanceBackend,
  GuidanceGuard,
  GuidancePhase,
  GuidanceSpec,
  NavigationBackend,
  NavigationSpec,
  RecommendedGnc,
  RecommendedGncGuidance,
} from "@/types/gnc";
import { perPhaseToProgram } from "@/composers/guidanceProgram";

/**
 * Map the catalog per-phase guidance recommendation onto an explicit guidance
 * PROGRAM (J-GNC-FP §3.3/§6 — the only sequencing path; the legacy `perPhase`
 * buckets are no longer authored). Only non-null phases contribute a segment
 * (null/undefined ⇒ omitted, NOT fabricated — Rule #36). The shared
 * `perPhaseToProgram` converter applies the canonical guard mapping
 * (boost→burnout, coast→Terminal(11), last bucket→manual). Backend ids are
 * cast at the boundary because the catalog is authoritative and may name a
 * backend ahead of the UI `GuidanceBackend` union (Rule #14).
 */
function recGuidanceToProgram(
  guidance: RecommendedGncGuidance,
): GuidancePhase[] {
  // J-GNC session 6 — the catalog now carries the ordered guidance PROGRAM
  // (snake_case segments mirroring the run-wire `guidance_program`). Prefer it
  // verbatim, mapping snake_case → the camelCase `GuidancePhase` the wizard
  // authors. Backend/guard ids are cast at the boundary because the catalog is
  // authoritative and may name one ahead of the UI unions (Rule #14). Drop any
  // segment lacking a `law_id` (Rule #36 — never fabricate the law).
  if (Array.isArray(guidance.program) && guidance.program.length > 0) {
    const segs: GuidancePhase[] = [];
    for (const seg of guidance.program) {
      if (seg?.law_id == null) continue;
      segs.push({
        lawId: seg.law_id as GuidanceBackend,
        guard: (seg.guard ?? "manual") as GuidanceGuard,
        guardValue: seg.guard_value ?? null,
        referenceEpoch: seg.reference_epoch ?? "law_default",
        preactivationPolicy: seg.preactivation_policy ?? "law_default",
        resetPolicy: seg.reset_policy ?? "law_default",
        guardDwellS: seg.guard_dwell_s ?? 0,
        handoffType: seg.handoff_type ?? "immediate",
        handoffDurationS: seg.handoff_duration_s ?? 0,
        handoffSlewRateMps3: seg.handoff_slew_rate_mps3 ?? 0,
      });
    }
    if (segs.length > 0) return segs;
  }
  // Legacy catalog (pre-program) — convert the boost/coast/terminal map via the
  // shared converter (boost→burnout, coast→Terminal(11), last bucket→manual).
  const perPhase: GuidanceSpec["perPhase"] = {};
  if (guidance.boost != null)
    perPhase.boost = guidance.boost as GuidanceBackend;
  if (guidance.coast != null)
    perPhase.coast = guidance.coast as GuidanceBackend;
  if (guidance.terminal != null) {
    perPhase.terminal = guidance.terminal as GuidanceBackend;
  }
  return perPhaseToProgram(perPhase);
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function finiteNumberArray(value: unknown): number[] | null {
  if (!Array.isArray(value)) return null;
  const out: number[] = [];
  for (const item of value) {
    const n = finiteNumber(item);
    if (n == null) return null;
    out.push(n);
  }
  return out;
}

function recActuatorModelToDraft(
  rec: RecommendedGnc,
): ActuatorSubsystems | null {
  const model = rec.actuator_model;
  if (model == null) return null;

  const fin = model.fin_servo_model ?? null;
  const tauServoS = finiteNumber(fin?.tau_servo_s);
  const deltaMaxDeg = finiteNumber(fin?.delta_max_deg);
  const deltaMinDeg = finiteNumber(fin?.delta_min_deg);
  const rateMaxDps = finiteNumber(fin?.rate_max_dps);
  const hasFullFinModel =
    tauServoS != null &&
    deltaMaxDeg != null &&
    deltaMinDeg != null &&
    rateMaxDps != null;

  return {
    hasTVC: model.has_tvc === true,
    hasRCS: model.has_rcs === true,
    rcsConfig: model.rcs_config ?? null,
    finServoModel: hasFullFinModel
      ? {
          source: "catalog",
          catalogRef: "recommended_gnc.actuator_model",
          tauServoS,
          deltaMaxDeg,
          deltaMinDeg,
          rateMaxDps,
        }
      : null,
  };
}

/**
 * Overlay the catalog `recommended_gnc.control_tuning` block onto the control
 * draft (J-CAT-PID-MIGRATION / Rule #104 · Rule #55 · Rule #100/#101).
 *
 * `control_tuning` is a flat snake_case `Record<string, number>` mirroring the
 * run-wire `schemas.ControlParams` PID-cascade fields — the SAME keys the
 * server-side `catalog_scenarios.py` copies into `control_draft["params"]` and
 * the SAME keys `useSimStore` emits into `control_params`. This converter had
 * previously dropped the block entirely, so the Live-Lab wire never carried the
 * airframe's roll-off recipe (`kp_roll/ki_roll/kd_roll/k_att_roll = 0`). For a
 * catalog like Qabthah1 (zero roll authority, `Cll≡0`) the C++ PID cascade then
 * flew with its DEFAULT roll loop ON, the roll integrator wound up against a
 * moment it could never realise, and the round departed → g-load violation. Mapping
 * the block here makes the Live-Lab draft reproduce the campaign-verified stack
 * (the two sim paths now agree — Rule #100/#101).
 *
 * `finiteNumber` PRESERVES 0 (roll-off is the value 0, not "absent"), so the
 * decisive `kp_roll = 0` reaches `perAxisGains.kpRoll` and thence the wire.
 * Only keys the catalog actually carries are overlaid; the rest remain absent
 * from the wire and therefore fall through to the C++ canonical default (Rule
 * #36 — never fabricate).
 */
export function applyControlTuning(
  control: ControlSpec,
  tuning: Record<string, unknown> | null | undefined,
  options: { preferExisting?: boolean } = {},
): void {
  if (tuning == null || typeof tuning !== "object") return;
  const preferExisting = options.preferExisting === true;

  const num = (key: string): number | null => finiteNumber(tuning[key]);

  // Stage 1: broadcast triple (pid_kp/ki/kd → gains.{kp,ki,kd}). Only create it
  // when the catalog names one; otherwise no UI seed gains reach the run wire.
  const pidKp = num("pid_kp");
  const pidKi = num("pid_ki");
  const pidKd = num("pid_kd");
  if (pidKp != null || pidKi != null || pidKd != null) {
    const base = control.gains ?? { kp: 1.5, ki: 0.05, kd: 0.4 };
    const projected = {
      kp: pidKp ?? base.kp,
      ki: pidKi ?? base.ki,
      kd: pidKd ?? base.kd,
    };
    control.gains =
      preferExisting && control.gains
        ? { ...projected, ...control.gains }
        : projected;
  }

  // Stage 2: per-axis rate-loop overrides (kp_pitch … kd_roll → perAxisGains).
  const perAxis: NonNullable<ControlSpec["perAxisGains"]> = {};
  const perAxisMap: Array<
    [string, keyof NonNullable<ControlSpec["perAxisGains"]>]
  > = [
    ["kp_pitch", "kpPitch"],
    ["ki_pitch", "kiPitch"],
    ["kd_pitch", "kdPitch"],
    ["kp_yaw", "kpYaw"],
    ["ki_yaw", "kiYaw"],
    ["kd_yaw", "kdYaw"],
    ["kp_roll", "kpRoll"],
    ["ki_roll", "kiRoll"],
    ["kd_roll", "kdRoll"],
  ];
  for (const [wire, field] of perAxisMap) {
    const v = num(wire);
    if (v != null) perAxis[field] = v;
  }
  if (Object.keys(perAxis).length > 0) {
    control.perAxisGains = preferExisting
      ? { ...perAxis, ...control.perAxisGains }
      : { ...control.perAxisGains, ...perAxis };
  }

  // Stage 3: outer attitude-loop overrides (k_att_* → attitudeLoop). This is
  // where `k_att_roll = 0` (the other half of the roll-off recipe) lands.
  const attLoop: NonNullable<ControlSpec["attitudeLoop"]> = {};
  const attMap: Array<
    [string, keyof NonNullable<ControlSpec["attitudeLoop"]>]
  > = [
    ["k_att_pitch", "kAttPitch"],
    ["k_att_yaw", "kAttYaw"],
    ["k_att_roll", "kAttRoll"],
    ["k_att_i_pitch", "kAttIPitch"],
    ["k_att_i_yaw", "kAttIYaw"],
    ["k_att_i_roll", "kAttIRoll"],
    ["att_integrator_clamp_roll", "attIntegratorClampRoll"],
    ["att_integrator_clamp_pitch", "attIntegratorClampPitch"],
    ["att_integrator_clamp_yaw", "attIntegratorClampYaw"],
    ["att_integrator_leak_hz", "attIntegratorLeakHz"],
    ["omega_cmd_max", "omegaCmdMax"],
  ];
  for (const [wire, field] of attMap) {
    const v = num(wire);
    if (v != null) attLoop[field] = v;
  }
  if (Object.keys(attLoop).length > 0) {
    control.attitudeLoop = preferExisting
      ? { ...attLoop, ...control.attitudeLoop }
      : { ...control.attitudeLoop, ...attLoop };
  }

  // Stage 4: inner rate-loop overrides (omega_lpf_* / moment_max_* /
  // integrator_clamp_* → rateLoop).
  const rateLoop: NonNullable<ControlSpec["rateLoop"]> = {};
  const rateMap: Array<[string, keyof NonNullable<ControlSpec["rateLoop"]>]> = [
    ["omega_lpf_alpha", "omegaLpfAlpha"],
    ["omega_lpf_cutoff_hz", "omegaLpfCutoffHz"],
    ["moment_max_roll", "momentMaxRoll"],
    ["moment_max_pitch", "momentMaxPitch"],
    ["moment_max_yaw", "momentMaxYaw"],
    ["integrator_clamp_roll", "integratorClampRoll"],
    ["integrator_clamp_pitch", "integratorClampPitch"],
    ["integrator_clamp_yaw", "integratorClampYaw"],
  ];
  for (const [wire, field] of rateMap) {
    const v = num(wire);
    if (v != null) rateLoop[field] = v;
  }
  if (Object.keys(rateLoop).length > 0) {
    control.rateLoop = preferExisting
      ? { ...rateLoop, ...control.rateLoop }
      : { ...control.rateLoop, ...rateLoop };
  }

  // Stage 4b: alpha-hold authority overrides (alpha_* / *_qbar_coeff →
  // alphaAuth). The four aero terms are catalog-derived at runtime (Rule #37)
  // and never round-trip through the draft.
  const alphaAuth: NonNullable<ControlSpec["alphaAuth"]> = {};
  const alphaMap: Array<[string, keyof NonNullable<ControlSpec["alphaAuth"]>]> =
    [
      ["alpha_trim_ff_gain", "alphaTrimFfGain"],
      ["integral_authority_qbar_coeff", "integralAuthorityQbarCoeff"],
      ["moment_max_qbar_coeff", "momentMaxQbarCoeff"],
      ["alpha_ff_limit_rad", "alphaFfLimitRad"],
    ];
  for (const [wire, field] of alphaMap) {
    const v = num(wire);
    if (v != null) alphaAuth[field] = v;
  }
  if (Object.keys(alphaAuth).length > 0) {
    control.alphaAuth = preferExisting
      ? { ...alphaAuth, ...control.alphaAuth }
      : { ...control.alphaAuth, ...alphaAuth };
  }

  // Stage 4c: control-layer altitude-hold PID overrides (alt_hold_* →
  // altHold). Moved out of BoostAltHoldGuidance into the pid-cascade
  // controller (Rule #102/#104). directFinOutput is a bool (single-loop fin
  // write vs cascade); the ten gains/clamps are numeric.
  const altHold: NonNullable<ControlSpec["altHold"]> = {};
  const altHoldMap: Array<[string, keyof NonNullable<ControlSpec["altHold"]>]> =
    [
      ["alt_hold_kp_per_qbar", "kpPerQbar"],
      ["alt_hold_ki", "ki"],
      ["alt_hold_kd", "kd"],
      ["alt_hold_err_norm_scale", "errNormScale"],
      ["alt_hold_integral_clamp", "integralClamp"],
      ["alt_hold_p_term_clamp_rad", "pTermClampRad"],
      ["alt_hold_d_term_clamp_rad", "dTermClampRad"],
      ["alt_hold_k_rate_damp", "kRateDamp"],
      ["alt_hold_rate_filter_beta", "rateFilterBeta"],
      ["alt_hold_cmd_limit_rad", "cmdLimitRad"],
    ];
  for (const [wire, field] of altHoldMap) {
    const v = num(wire);
    if (v != null) (altHold[field] as number) = v;
  }
  // `/recommended-gnc` carries this OUTPUT MODE as 0/1, while the catalog
  // customize/fork projection keeps the native bool on `control.params`.
  // Accept both ingress shapes and normalize them to control.altHold.
  const directFinRaw = tuning.alt_hold_direct_fin_output;
  if (typeof directFinRaw === "boolean") {
    altHold.directFinOutput = directFinRaw;
  } else {
    const directFinNumber = finiteNumber(directFinRaw);
    if (directFinNumber != null) {
      altHold.directFinOutput = directFinNumber !== 0;
    }
  }
  if (Object.keys(altHold).length > 0) {
    control.altHold = preferExisting
      ? { ...altHold, ...control.altHold }
      : { ...control.altHold, ...altHold };
  }

  // Stage 5: preserve the complete catalog wire bag (J-CAT-CONTROL.3 —
  // Rules #36/#55/#100/#101), including keys that also have a structured UI
  // projection above. The server-side locked-catalog path stores the complete
  // `control_tuning` object in `control.params`; the `/recommended-gnc` path
  // must retain the same authority marker. Otherwise a create → rehydrate
  // normalisation can seed generic UI broadcast gains and the Live-Lab builder
  // mistakes those display defaults for catalog-authored runtime truth.
  //
  // Structured fields remain available for the existing controls, while
  // `control.params` is the exact finite wire base. Operator edits explicitly
  // update that bag, and the builder overlays structured per-axis fields where
  // applicable, so both catalog ingress paths converge without dropping expert
  // keys or inventing pid_kp/pid_ki/pid_kd.
  const passthrough: Record<string, number> = {};
  for (const key of Object.keys(tuning)) {
    const v = num(key);
    if (v != null) passthrough[key] = v;
  }
  if (Object.keys(passthrough).length > 0) {
    const existing = (control as unknown as { params?: Record<string, number> })
      .params;
    (control as unknown as { params?: Record<string, number> }).params = {
      ...(existing ?? {}),
      ...passthrough,
    };
  }
}

/**
 * Convert a catalog `RecommendedGnc` into the `GncDraft` fragment the wizard
 * applies. Pure: no store access, no side effects, deterministic given the
 * same input (Rule #20). The result is a partial containing only catalog-
 * owned sections, ready for `useGncStore.update()`.
 */
export function gncSpecToDraft(rec: RecommendedGnc): Partial<GncDraft> {
  const gncMode =
    rec.gnc_mode === "fused_reserve" ? "fused-reserve" : "separated";
  const navigation: NavigationSpec | null =
    rec.navigation == null
      ? null
      : {
          ...defaultNavigationSpec(),
          backend: rec.navigation as NavigationBackend,
        };
  const navigationTuning = rec.navigation_tuning;
  if (navigation != null && navigationTuning != null) {
    const ekfQDiag = finiteNumberArray(navigationTuning.ekf_q_diag);
    const ekfRDiag = finiteNumberArray(navigationTuning.ekf_r_diag);
    if (ekfQDiag != null && ekfQDiag.length > 0) {
      navigation.ekfQDiag = ekfQDiag;
    }
    if (ekfRDiag != null && ekfRDiag.length > 0) {
      navigation.ekfRDiag = ekfRDiag;
    }
  }
  const out: Partial<GncDraft> = {
    gncMode,
    frgParams: null,
    navigation,
    control: null,
    allocation: null,
    guidance: null,
  };
  const actuators = recActuatorModelToDraft(rec);
  if (actuators != null) out.actuators = actuators;

  // `gnc_mode` is the discriminator for two mutually-exclusive runtime
  // shapes. Fused Reserve owns guidance/control/allocation inside its merged
  // core, so retaining separated payloads here would create a mixed state and
  // could silently route stale defaults. Navigation remains a shared estimator
  // surface in both modes; FRG parameters stay null so catalog-native values
  // remain authoritative until explicitly authored elsewhere (Rule #115).
  if (gncMode === "fused-reserve") return out;

  const control: ControlSpec | null =
    rec.control == null
      ? null
      : {
          backend: rec.control as ControlBackend,
        };
  const runtimeDefault = rec.control_gain_table?.runtime_default;
  if (control != null && runtimeDefault === "static") {
    control.gainScheduleEnabled = false;
  } else if (control != null && runtimeDefault === "schedule") {
    control.gainScheduleEnabled = true;
  } else if (
    control != null &&
    rec.control_gain_table == null &&
    rec.control_tuning != null
  ) {
    // An authored scalar tuning block with no table is an explicit Static
    // catalog source. Do not expose it as legacy Auto merely because the
    // schedule manifest is absent (Rule #36/#46).
    control.gainScheduleEnabled = false;
  }
  // J-CAT-PID-MIGRATION / Rule #104 · Rule #55 · Rule #100/#101 — overlay the
  // catalog's PID-cascade tuning (roll-off recipe etc.) so the Live-Lab wire
  // reproduces the campaign-verified controller instead of the C++ defaults.
  if (control != null) applyControlTuning(control, rec.control_tuning);
  const allocation: AllocationSpec | null =
    rec.allocation == null
      ? null
      : {
          ...defaultAllocationSpec(),
          backend: rec.allocation as AllocationBackend,
        };
  // J-FINALLOC-UI-CATALOG — seed the wizard's FinAllocator operator knobs
  // from the catalog's `allocation_tuning` block. Absent / every field null
  // ⇒ wizard keeps the C++ default (0° trim, 1.0 scale, 50 Pa floor)
  // (Rule #20 bit-exact for legacy catalogs). Present ⇒ the operator sees
  // the catalog's authored values as the starting point in the Allocation
  // card, and edits become deltas on top of the catalog.
  const allocationTuning = rec.allocation_tuning;
  if (allocation != null && allocationTuning != null) {
    const finQDynFloorPa = finiteNumber(allocationTuning.fin_q_dyn_floor_pa);
    if (finQDynFloorPa != null) allocation.finQDynFloorPa = finQDynFloorPa;
    const trim = finiteNumberArray(allocationTuning.fin_delta_trim_deg);
    if (trim != null && trim.length === 4) allocation.finDeltaTrimDeg = trim;
    const scale = finiteNumberArray(allocationTuning.fin_delta_scale);
    if (scale != null && scale.length === 4) allocation.finDeltaScale = scale;
    // J-TVC-UI — seed TVC operator knobs from catalog.
    const tvcLArmM = finiteNumber(allocationTuning.tvc_l_arm_m);
    if (tvcLArmM != null) allocation.tvcLArmM = tvcLArmM;
    const tvcGimbalMaxDeg = finiteNumber(allocationTuning.tvc_gimbal_max_deg);
    if (tvcGimbalMaxDeg != null) allocation.tvcGimbalMaxDeg = tvcGimbalMaxDeg;
    const tvcThrustFloorN = finiteNumber(allocationTuning.tvc_thrust_floor_n);
    if (tvcThrustFloorN != null) allocation.tvcThrustFloorN = tvcThrustFloorN;
    // J-RCS-UI — seed RCS operator knobs from catalog.
    const rcsMomentPerThrusterNm = finiteNumber(
      allocationTuning.rcs_moment_per_thruster_nm,
    );
    if (rcsMomentPerThrusterNm != null)
      allocation.rcsMomentPerThrusterNm = rcsMomentPerThrusterNm;
    const rcsDeadbandNm = finiteNumber(allocationTuning.rcs_deadband_nm);
    if (rcsDeadbandNm != null) allocation.rcsDeadbandNm = rcsDeadbandNm;
  }
  const recProgram =
    rec.guidance == null ? [] : recGuidanceToProgram(rec.guidance);
  const guidance: GuidanceSpec | null =
    rec.guidance == null
      ? null
      : {
          ...defaultGuidanceSpec(),
          // The recommendation's phases become the authored program. When the
          // recommendation carries no guidance at all, keep the default seed
          // program (never an empty program the operator would have to rebuild
          // from scratch).
          program:
            recProgram.length > 0
              ? recProgram
              : defaultGuidanceSpec().program,
        };
  const guidanceTuning = rec.guidance_tuning;
  if (guidance != null && guidanceTuning != null) {
    const pnGain = finiteNumber(guidanceTuning.pn_gain);
    const accelCmdMax = finiteNumber(guidanceTuning.accel_cmd_max);
    const losRateFilterCutoffHz = finiteNumber(
      guidanceTuning.los_rate_filter_cutoff_hz,
    );
    const optimalPnNPrime = finiteNumber(guidanceTuning.optimal_pn_n_prime);
    const cruiseAltitudeM = finiteNumber(guidanceTuning.cruise_altitude_m);
    const boostAltHoldAltitudeM = finiteNumber(
      guidanceTuning.boost_alt_hold_altitude_m,
    );
    // J-BOOST-ALT-HOLD-CASCADE-ROUTE (2026-07-04) — carry the two pn-biased
    // knobs the wizard was silently dropping. Without these, catalog τ=5s
    // + θ_imp=-30° collapse to C++ defaults (τ=15, θ=-60) and the UI flies
    // a different engagement than the catalog's locked acceptance.
    const impactAngleDeg = finiteNumber(guidanceTuning.impact_angle_deg);
    const tauBiasS = finiteNumber(guidanceTuning.tau_bias_s);
    const pnBiasedKAttRadPerMps2 = finiteNumber(
      guidanceTuning.pn_biased_k_att_rad_per_mps2,
    );
    const pnBiasedAttBiasLimitRad = finiteNumber(
      guidanceTuning.pn_biased_att_bias_limit_rad,
    );
    const boostAltHoldDirectFinOutputRaw =
      guidanceTuning.boost_alt_hold_direct_fin_output;
    const boostAltHoldDirectFinOutput =
      typeof boostAltHoldDirectFinOutputRaw === "boolean"
        ? boostAltHoldDirectFinOutputRaw
        : null;
    if (pnGain != null) guidance.pnGain = pnGain;
    if (accelCmdMax != null) guidance.accelCmdMax = accelCmdMax;
    if (losRateFilterCutoffHz != null) {
      guidance.losRateFilterCutoffHz = losRateFilterCutoffHz;
    }
    if (optimalPnNPrime != null) guidance.optimalPnNPrime = optimalPnNPrime;
    // J-QABTHAH1-CRUISE-ALT (2026-07-03) — cruise / glide altitude target.
    // Missing this line silently dropped the catalog's `cruise_altitude_m`
    // (e.g. Qabthah1's 200 m) so the wizard flew a ballistic arc while the
    // direct catalog run held altitude correctly (Rule #55 helper gap).
    if (cruiseAltitudeM != null) guidance.cruiseAltitudeM = cruiseAltitudeM;
    // J-M130-FIX2 — boost climb / hold altitude (BoostAltHoldGuidance).
    if (boostAltHoldAltitudeM != null) {
      guidance.boostAltHoldAltitudeM = boostAltHoldAltitudeM;
    }
    if (impactAngleDeg != null) guidance.impactAngleDeg = impactAngleDeg;
    if (tauBiasS != null) guidance.tauBiasS = tauBiasS;
    if (pnBiasedKAttRadPerMps2 != null) {
      guidance.pnBiasedKAttRadPerMps2 = pnBiasedKAttRadPerMps2;
    }
    if (pnBiasedAttBiasLimitRad != null) {
      guidance.pnBiasedAttBiasLimitRad = pnBiasedAttBiasLimitRad;
    }
    if (boostAltHoldDirectFinOutput != null) {
      guidance.boostAltHoldDirectFinOutput = boostAltHoldDirectFinOutput;
    }
    // J-QABTHAH1-WINGLESS-FIX — carry direct-fin PID gains from catalog.
    const boostAltHoldKp = finiteNumber(guidanceTuning.boost_alt_hold_kp);
    const boostAltHoldKi = finiteNumber(guidanceTuning.boost_alt_hold_ki);
    const boostAltHoldKd = finiteNumber(guidanceTuning.boost_alt_hold_kd);
    const boostAltHoldCmdLimitRad = finiteNumber(
      guidanceTuning.boost_alt_hold_cmd_limit_rad,
    );
    if (boostAltHoldKp != null) guidance.boostAltHoldKp = boostAltHoldKp;
    if (boostAltHoldKi != null) guidance.boostAltHoldKi = boostAltHoldKi;
    if (boostAltHoldKd != null) guidance.boostAltHoldKd = boostAltHoldKd;
    if (boostAltHoldCmdLimitRad != null) {
      guidance.boostAltHoldCmdLimitRad = boostAltHoldCmdLimitRad;
    }
    // J-QABTHAH1-BOOST-RATE-LOOP — inner pitch-rate damping gain from catalog.
    const boostAltHoldKRateDamp = finiteNumber(
      guidanceTuning.boost_alt_hold_k_rate_damp,
    );
    if (boostAltHoldKRateDamp != null) {
      guidance.boostAltHoldKRateDamp = boostAltHoldKRateDamp;
    }
    const pitchProgramMode = guidanceTuning.pitch_program_mode;
    if (pitchProgramMode === "tabulated") {
      guidance.pitchProgramMode = "tabulated";
    }
  }
  out.control = control;
  out.allocation = allocation;
  out.guidance = guidance;
  return out;
}
