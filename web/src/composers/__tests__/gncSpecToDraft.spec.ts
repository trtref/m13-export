// SPDX-License-Identifier: Apache-2.0
//
// J-GNC.2.2 — catalog `recommended_gnc` → wizard `GncDraft` converter.
//
// Locks the mapping contract documented in `composers/gncSpecToDraft.ts`:
//   * a `RecommendedGnc` maps onto the catalog-owned Stage 3 stack sections
//     with the recommendation's backends + guidance plan, catalog-pinned
//     tuning/actuator model when present, and canonical defaults for untouched
//     sub-fields;
//   * null/undefined per-phase entries are OMITTED, never fabricated (#36).
//
// @req Rule #14 Rule #20 Rule #23 Rule #36 Rule #29 (essential round-trip)
import { describe, expect, it } from "vitest";

import { gncSpecToDraft } from "@/composers/gncSpecToDraft";
import {
  defaultAllocationSpec,
  defaultGuidanceSpec,
  defaultNavigationSpec,
} from "@/types/gnc";
import type { RecommendedGnc } from "@/types/gnc";

// A complete, derived recommendation (every phase populated, full provenance
// + engagement + acceptance) so the full structural round-trip is exercised.
const SAMPLE_REC: RecommendedGnc = {
  derived: true,
  derived_at: "2026-06-01T00:00:00Z",
  derived_by: "gnc_design_campaign",
  status: "pass",
  navigation: "ekf15",
  control: "three-loop",
  allocation: "fins",
  guidance: { boost: "pitch-program", coast: "lambert", terminal: "apn" },
  engagement: {
    launch_pitch_deg: 80,
    target_ned: [12000, 3000, 0],
    success_radius_m: 5,
  },
  acceptance: {
    intercept: "pass",
    miss_m: 500,
    gain_margin_db: 8.2,
    phase_margin_deg: 42,
  },
};

// ─── gncSpecToDraft — backend + per-phase mapping ──────────────────────────

describe("gncSpecToDraft — backend mapping", () => {
  it("maps nav/control/allocation backends onto the draft sections", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(draft.navigation!.backend).toBe("ekf15");
    expect(draft.control!.backend).toBe("three-loop");
    expect(draft.allocation!.backend).toBe("fins");
  });

  it("maps the per-phase recommendation into an explicit guidance program (J-GNC-FP)", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(draft.guidance!.program).toEqual([
      { lawId: "pitch-program", guard: "burnout", guardValue: null },
      { lawId: "lambert", guard: "flight_phase_reached", guardValue: 11 },
      { lawId: "apn", guard: "manual", guardValue: null },
    ]);
  });

  it("emits the separated discriminator and clears the fused payload", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(Object.keys(draft).sort()).toEqual([
      "allocation",
      "control",
      "frgParams",
      "gncMode",
      "guidance",
      "navigation",
    ]);
    expect(draft.gncMode).toBe("separated");
    expect(draft.frgParams).toBeNull();
  });

  it("maps fused_reserve atomically without fabricating separated sections", () => {
    const draft = gncSpecToDraft({
      derived: true,
      status: "pending",
      gnc_mode: "fused_reserve",
      navigation: "ekf15",
      control: null,
      allocation: null,
      guidance: null,
      engagement: null,
    });

    expect(draft.gncMode).toBe("fused-reserve");
    expect(draft.frgParams).toBeNull();
    expect(draft.navigation?.backend).toBe("ekf15");
    expect(draft.control).toBeNull();
    expect(draft.allocation).toBeNull();
    expect(draft.guidance).toBeNull();
  });

  it("keeps a nullable separated recommendation null instead of emitting invalid backends", () => {
    const draft = gncSpecToDraft({
      derived: false,
      status: null,
      gnc_mode: null,
      navigation: null,
      control: null,
      allocation: null,
      guidance: null,
      engagement: null,
    });

    expect(draft).toMatchObject({
      gncMode: "separated",
      frgParams: null,
      navigation: null,
      control: null,
      allocation: null,
      guidance: null,
    });
  });
});

// ─── gncSpecToDraft — default sub-field seeding (Rule #23) ──────────────────

describe("gncSpecToDraft — seeds canonical defaults for untouched sub-fields", () => {
  it("seeds the EKF Q/R diagonals from defaultNavigationSpec()", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(draft.navigation!.q).toEqual(defaultNavigationSpec().q);
    expect(draft.navigation!.r).toEqual(defaultNavigationSpec().r);
  });

  it("projects navigation_tuning onto run-wire ekfQDiag/ekfRDiag", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      navigation_tuning: {
        ekf_q_diag: [0.05, 0.005, 0.0001, 0.000001],
        ekf_r_diag: [4.0, 0.04, 1.0],
      },
    });
    expect(draft.navigation!.ekfQDiag).toEqual([0.05, 0.005, 0.0001, 0.000001]);
    expect(draft.navigation!.ekfRDiag).toEqual([4.0, 0.04, 1.0]);
  });

  it("does not invent PID broadcast gains when the recommendation has none", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(draft.control!.gains).toBeUndefined();
  });

  // J-CAT-PID-MIGRATION / Rule #104 · Rule #55 · Rule #100/#101 — the catalog's
  // PID-cascade control_tuning (roll-off recipe) MUST reach the control draft so
  // the Live-Lab wire reproduces the campaign-verified controller. Before the
  // fix gncSpecToDraft dropped control_tuning entirely, so useSimStore never
  // emitted kp_roll/k_att_roll = 0 and the C++ PID flew with its default roll
  // loop ON → Qabthah1 (zero roll authority) departed → g-load violation.
  it("projects control_tuning roll-off (kp_roll/k_att_roll = 0) onto perAxisGains + attitudeLoop", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      control: "pid-cascade",
      control_tuning: {
        kp_roll: 0.0,
        ki_roll: 0.0,
        kd_roll: 0.0,
        k_att_roll: 0.0,
      },
    });
    // The decisive assertion: 0 is PRESERVED (not treated as "absent"), so the
    // roll channel is disabled on the wire (omission ⇒ C++ default ⇒ departure).
    expect(draft.control!.perAxisGains).toEqual({
      kpRoll: 0,
      kiRoll: 0,
      kdRoll: 0,
    });
    expect(draft.control!.attitudeLoop).toEqual({ kAttRoll: 0 });
    expect(
      (draft.control as unknown as { params: Record<string, number> }).params,
    ).toEqual({
      kp_roll: 0,
      ki_roll: 0,
      kd_roll: 0,
      k_att_roll: 0,
    });
  });

  it("maps the full per-axis / attitude / rate control_tuning fields", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      control: "pid-cascade",
      control_tuning: {
        pid_kp: 2.0,
        pid_ki: 0.1,
        pid_kd: 0.5,
        kp_pitch: 3.0,
        k_att_pitch: 4.5,
        omega_cmd_max: 6.0,
        omega_lpf_cutoff_hz: 20.0,
        moment_max_pitch: 30.0,
      },
    });
    expect(draft.control!.gains).toEqual({ kp: 2.0, ki: 0.1, kd: 0.5 });
    expect(draft.control!.perAxisGains).toEqual({ kpPitch: 3.0 });
    expect(draft.control!.attitudeLoop).toEqual({
      kAttPitch: 4.5,
      omegaCmdMax: 6.0,
    });
    expect(draft.control!.rateLoop).toEqual({
      omegaLpfCutoffHz: 20.0,
      momentMaxPitch: 30.0,
    });
  });

  it("leaves control tuning untouched when the catalog carries no control_tuning", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(draft.control!.perAxisGains).toBeUndefined();
    expect(draft.control!.attitudeLoop).toBeUndefined();
    expect(draft.control!.rateLoop).toBeUndefined();
  });

  // J-CAT-CONTROL.3 (CATALOG_CONTROL_COMPLETENESS_PLAN.md Phase 3) — the FULL
  // 34-field catalog recipe (Qabthah1-shaped: completeness=full contract) maps
  // completely: 9 per-axis + 11 attitude + 8 rate-loop structured fields, and
  // the exact 34-field wire bag lands on `control.params`. The six expert
  // kaw_* fields have no structured representation, while retaining all
  // structured keys in the bag preserves the same runtime authority as the
  // locked-catalog ingress (Rule #36/#55: no key silently dropped).
  it("maps a completeness=full catalog control_tuning without dropping any key", () => {
    const fullTuning: Record<string, number> = {
      kp_pitch: 0.3,
      ki_pitch: 0.05,
      kd_pitch: 0.005,
      kp_yaw: 0.3,
      ki_yaw: 0.05,
      kd_yaw: 0.005,
      kp_roll: 0,
      ki_roll: 0,
      kd_roll: 0,
      k_att_pitch: 4,
      k_att_yaw: 4,
      k_att_roll: 0,
      k_att_i_pitch: 0,
      k_att_i_yaw: 0,
      k_att_i_roll: 0,
      att_integrator_clamp_roll: 1,
      att_integrator_clamp_pitch: 1,
      att_integrator_clamp_yaw: 1,
      att_integrator_leak_hz: 0,
      omega_cmd_max: 5,
      omega_lpf_alpha: 0.7,
      omega_lpf_cutoff_hz: 0,
      moment_max_roll: 0.5,
      moment_max_pitch: 5,
      moment_max_yaw: 5,
      integrator_clamp_roll: 1,
      integrator_clamp_pitch: 5,
      integrator_clamp_yaw: 5,
      kaw_att_back_calc_roll: 0,
      kaw_att_back_calc_pitch: 0,
      kaw_att_back_calc_yaw: 0,
      kaw_back_calc_roll: 0,
      kaw_back_calc_pitch: 0,
      kaw_back_calc_yaw: 0,
    };
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      control: "pid-cascade",
      control_tuning: fullTuning,
    });
    expect(draft.control!.perAxisGains).toEqual({
      kpPitch: 0.3,
      kiPitch: 0.05,
      kdPitch: 0.005,
      kpYaw: 0.3,
      kiYaw: 0.05,
      kdYaw: 0.005,
      kpRoll: 0,
      kiRoll: 0,
      kdRoll: 0,
    });
    expect(draft.control!.attitudeLoop).toEqual({
      kAttPitch: 4,
      kAttYaw: 4,
      kAttRoll: 0,
      kAttIPitch: 0,
      kAttIYaw: 0,
      kAttIRoll: 0,
      attIntegratorClampRoll: 1,
      attIntegratorClampPitch: 1,
      attIntegratorClampYaw: 1,
      attIntegratorLeakHz: 0,
      omegaCmdMax: 5,
    });
    expect(draft.control!.rateLoop).toEqual({
      omegaLpfAlpha: 0.7,
      omegaLpfCutoffHz: 0,
      momentMaxRoll: 0.5,
      momentMaxPitch: 5,
      momentMaxYaw: 5,
      integratorClampRoll: 1,
      integratorClampPitch: 5,
      integratorClampYaw: 5,
    });
    // Exact wire bag — the SAME flat bag the locked-catalog projection uses;
    // buildCurrentRequest forwards it verbatim as the authoritative base.
    const params = (
      draft.control as unknown as { params?: Record<string, number> }
    ).params;
    expect(params).toEqual(fullTuning);
    // No UI seed gains invented — the broadcast triple stays absent.
    expect(draft.control!.gains).toBeUndefined();
  });

  it("projects gain-table runtime_default=static onto the control mode", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      control_gain_table: {
        schema_version: 1,
        controller_kind: "three-loop",
        path: "gain_table.bin",
        json_sidecar_path: "gain_table.json",
        mach_axis: [0.5],
        altitude_axis_m: [0],
        mach_count: 1,
        altitude_count: 1,
        anchor_count: 1,
        success_count: 1,
        failure_count: 0,
        runtime_default: "static",
        runtime_default_reason: "acceptance verified on static gains",
        derived: true,
        derived_from: [],
      },
    });
    expect(draft.control!.gainScheduleEnabled).toBe(false);
  });

  it("projects authored scalar tuning without a gain table as explicit Static", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      control_gain_table: null,
      control_tuning: { pid_kp: 1.5, pid_ki: 0.05, pid_kd: 0.4 },
    });
    expect(draft.control!.gainScheduleEnabled).toBe(false);
  });

  it("seeds pnGain from defaultGuidanceSpec() when no catalog guidance_tuning exists", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(draft.guidance!.pnGain).toBe(defaultGuidanceSpec().pnGain);
  });

  it("seeds a null mixer from defaultAllocationSpec()", () => {
    const draft = gncSpecToDraft(SAMPLE_REC);
    expect(draft.allocation!.mixer).toBe(defaultAllocationSpec().mixer);
  });
});

describe("gncSpecToDraft — projects catalog guidance tuning", () => {
  it("maps recommended_gnc.guidance_tuning onto GuidanceSpec scalars", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      guidance_tuning: {
        pn_gain: 4.5,
        accel_cmd_max: 200,
        los_rate_filter_cutoff_hz: 5,
        optimal_pn_n_prime: 3.5,
        cruise_altitude_m: 250,
      },
    });
    expect(draft.guidance!.pnGain).toBe(4.5);
    expect(draft.guidance!.accelCmdMax).toBe(200);
    expect(draft.guidance!.losRateFilterCutoffHz).toBe(5);
    expect(draft.guidance!.optimalPnNPrime).toBe(3.5);
    expect(draft.guidance!.cruiseAltitudeM).toBe(250);
  });

  it("maps only catalog pitch-program policy and leaves mission tables empty", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      guidance_tuning: {
        pitch_program_mode: "tabulated",
      },
    });

    expect(draft.guidance!.pitchProgramMode).toBe("tabulated");
    expect(draft.guidance!.pitchSchedule).toBeUndefined();
  });

  // J-M130-YAW-FIX follow-up (Rule #14 / #55) — the M130 biased-PN + boost
  // altitude-hold knobs must survive the catalog → draft projection. Pre-fix
  // `RecommendedGncGuidanceTuning` did not declare them, so the composer read
  // them off an untyped bag and the wizard flew C++ defaults instead of the
  // catalog's locked τ / θ_imp / hold-altitude / routing.
  it("maps the M130 boost-alt-hold + biased-PN tuning onto GuidanceSpec", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      guidance_tuning: {
        boost_alt_hold_altitude_m: 200,
        impact_angle_deg: -30,
        tau_bias_s: 5,
        pn_biased_k_att_rad_per_mps2: 0.04,
        pn_biased_att_bias_limit_rad: 0.52,
        boost_alt_hold_direct_fin_output: false,
        boost_alt_hold_k_rate_damp: 0.05,
      },
    });
    expect(draft.guidance!.boostAltHoldAltitudeM).toBe(200);
    expect(draft.guidance!.impactAngleDeg).toBe(-30);
    expect(draft.guidance!.tauBiasS).toBe(5);
    expect(draft.guidance!.pnBiasedKAttRadPerMps2).toBe(0.04);
    expect(draft.guidance!.pnBiasedAttBiasLimitRad).toBe(0.52);
    expect(draft.guidance!.boostAltHoldDirectFinOutput).toBe(false);
    // J-QABTHAH1-BOOST-RATE-LOOP — inner pitch-rate damping gain must survive
    // the catalog → draft projection (Rule #55 wire-helper completeness).
    expect(draft.guidance!.boostAltHoldKRateDamp).toBe(0.05);
  });
});

describe("gncSpecToDraft — projects catalog actuator model", () => {
  it("maps recommended_gnc.actuator_model onto ActuatorSubsystems", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      actuator_model: {
        has_tvc: false,
        has_rcs: false,
        rcs_config: null,
        fin_servo_model: {
          tau_servo_s: 0.025,
          delta_max_deg: 15,
          delta_min_deg: -15,
          rate_max_dps: 300,
        },
      },
    });
    expect(draft.actuators).toEqual({
      hasTVC: false,
      hasRCS: false,
      rcsConfig: null,
      finServoModel: {
        source: "catalog",
        catalogRef: "recommended_gnc.actuator_model",
        tauServoS: 0.025,
        deltaMaxDeg: 15,
        deltaMinDeg: -15,
        rateMaxDps: 300,
      },
    });
  });
});

describe("gncSpecToDraft — projects catalog allocation_tuning (J-FINALLOC-UI-CATALOG)", () => {
  it("seeds fin knobs from allocation_tuning when present", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      allocation_tuning: {
        fin_q_dyn_floor_pa: 75,
        fin_delta_trim_deg: [0.5, -0.5, 0.25, 0],
        fin_delta_scale: [1.0, 0.95, 1.1, 1.0],
      },
    });
    expect(draft.allocation?.finQDynFloorPa).toBe(75);
    expect(draft.allocation?.finDeltaTrimDeg).toEqual([0.5, -0.5, 0.25, 0]);
    expect(draft.allocation?.finDeltaScale).toEqual([1.0, 0.95, 1.1, 1.0]);
  });

  it("leaves fin knobs at defaults when allocation_tuning is absent (bit-exact legacy)", () => {
    const draft = gncSpecToDraft({ ...SAMPLE_REC, allocation_tuning: null });
    expect(draft.allocation?.finQDynFloorPa).toBeNull();
    expect(draft.allocation?.finDeltaTrimDeg).toBeNull();
    expect(draft.allocation?.finDeltaScale).toBeNull();
  });

  it("drops wrong-length or non-finite vectors (defensive parse)", () => {
    const draft = gncSpecToDraft({
      ...SAMPLE_REC,
      allocation_tuning: {
        fin_q_dyn_floor_pa: Number.NaN,
        fin_delta_trim_deg: [1, 2, 3], // wrong length
        fin_delta_scale: [1, 1, 1, Number.POSITIVE_INFINITY],
      },
    });
    expect(draft.allocation?.finQDynFloorPa).toBeNull();
    expect(draft.allocation?.finDeltaTrimDeg).toBeNull();
    expect(draft.allocation?.finDeltaScale).toBeNull();
  });
});

// ─── gncSpecToDraft — null-phase omission (Rule #36) ───────────────────────

describe("gncSpecToDraft — never fabricates an unspecified phase", () => {
  it("omits null/undefined phases instead of inventing a default", () => {
    const rec: RecommendedGnc = {
      ...SAMPLE_REC,
      guidance: { boost: null, coast: undefined, terminal: "pn" },
    };
    const draft = gncSpecToDraft(rec);
    // Only terminal contributes a segment — boost/coast are absent, NOT seeded
    // from the default plan. A single-segment program runs to end-of-flight
    // (last guard forced to manual).
    expect(draft.guidance!.program).toEqual([
      { lawId: "pn", guard: "manual", guardValue: null },
    ]);
  });

  it("falls back to the default seed program when the recommendation specifies no phases", () => {
    const rec: RecommendedGnc = {
      ...SAMPLE_REC,
      guidance: { boost: null, coast: null, terminal: null },
    };
    const draft = gncSpecToDraft(rec);
    // No phases ⇒ keep the canonical default seed program (never an empty
    // program the operator would have to rebuild from scratch, Rule #94).
    expect(draft.guidance!.program).toEqual(defaultGuidanceSpec().program);
    expect(draft.guidance!.pnGain).toBe(4);
  });
});

describe("gncSpecToDraft — purity (Rule #20)", () => {
  it("returns equal output for the same input on repeated calls", () => {
    expect(gncSpecToDraft(SAMPLE_REC)).toEqual(gncSpecToDraft(SAMPLE_REC));
  });
});
