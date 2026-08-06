// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE55.6 — Vitest regression guard for the controlParams `??`
// composition wire (XZ-206 closure / F55 grand-sibling).
//
// PINS THE CONTRACT:
//
//   `useSimStore.startMockRun()` builds 6 mutually-exclusive sub-
//   builders (threeLoopParams, pidParams, lqrParams, indiParams,
//   smcParams, lmpcParams) gated on `controlBackend === "<id>"`, then
//   selects the first non-null via `?? ?? ?? ?? ??`. The result is
//   forwarded to `/api/runs` as `control_params: {...}`. This file
//   exercises every branch + the legacy null fall-through.
//
// CONTRACT VIOLATIONS THIS GUARDS AGAINST:
//
//   1. A new sub-builder is added but NOT chained into the `??`
//      composition — operator's gains silently dropped.
//   2. An existing sub-builder's gate is widened (e.g. `controlBackend
//      === "x" || controlBackend === "y"`) so two sub-builders are
//      non-null simultaneously — the `??` picks the first declared
//      one and the operator's intent for the second is lost.
//   3. A new field is added to `ControlParamsRequest` but no sub-
//      builder forwards it — the Rule #55 gate catches the silent
//      drop at PR time; this file catches the symptom (Page 3.4
//      slider sets it, /api/runs body never contains it).
//
//   The Rule #55 gate (tools/check_wire_helper_completeness.py) is the
//   STATIC machine check (composition union ⊇ ControlParamsRequest
//   minus the 4 permanent expert LMPC QP exclusions). This file is
//   the DYNAMIC mount-level check (each per-backend wizard authoring
//   reaches the wire).
//
// @req SR-CTL-WIRE-PARAMS-001 Rule #55 Rule #59
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { api } from "../../api/client";
import { useSimStore } from "../useSimStore";
import { useGncStore } from "../useGncStore";

beforeEach(() => {
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

function mockRunResponse() {
  return {
    data: {
      preset: "single_stage_tactical",
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
    },
  };
}

async function postBody(): Promise<Record<string, unknown>> {
  const sim = useSimStore();
  const post = vi
    .spyOn(api, "post")
    .mockResolvedValue(mockRunResponse() as never);
  await sim.startMockRun();
  expect(post).toHaveBeenCalledTimes(1);
  return post.mock.calls[0][1] as Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// Legacy fallback — composition resolves to null when no sub-builder is active
// ---------------------------------------------------------------------------
describe("controlParams composition — legacy null fall-through", () => {
  it("sends control_params=null when no control backend is selected", async () => {
    // No GNC authoring → composition resolves to null → wire stays
    // bit-exact with the pre-J-R7.RULE55.6 caller pattern (Rule #20).
    const body = await postBody();
    expect(body.control_params).toBeNull();
  });

  it("sends control_params=null when an unknown control backend is picked", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      // @ts-expect-error — synthetic invalid id to probe the fall-through
      backend: "future-unknown-backend-id",
      gains: { kp: 1.5, ki: 0.2, kd: 0.05 },
    };
    const body = await postBody();
    // pidParams gates on `pid-cascade` OR null; with an unknown
    // backend, isPidLikeControl is false → pidParams null → and no
    // other sub-builder matches → composition null.
    expect(body.control_params).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// threeLoopParams branch
// ---------------------------------------------------------------------------
describe("controlParams composition — threeLoopParams branch", () => {
  it("forwards gains plus rate/authority limits when backend is three-loop", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "three-loop",
      threeLoop: {
        kA: 0.7,
        kQ: 1.3,
        kD: 0.4,
        kRoll: 0.08,
        qCmdMax: 6.5,
        accelAuthorityQbarCoeff: 0.004,
        accelAuthorityFloorMps2: 7.5,
      },
    };
    const body = await postBody();
    expect(body.control_backend).toBe("three-loop");
    expect(body.control_params).toMatchObject({
      three_loop_k_a: 0.7,
      three_loop_k_q: 1.3,
      three_loop_k_d: 0.4,
      three_loop_k_roll: 0.08,
      three_loop_q_cmd_max: 6.5,
      three_loop_accel_authority_qbar_coeff: 0.004,
      three_loop_accel_authority_floor_mps2: 7.5,
    });
  });
});

// ---------------------------------------------------------------------------
// pidParams branch
// ---------------------------------------------------------------------------
describe("controlParams composition — pidParams branch", () => {
  it("forwards pid_kp/ki/kd when backend is pid-cascade", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gains: { kp: 2.5, ki: 0.4, kd: 0.12 },
    };
    const body = await postBody();
    expect(body.control_backend).toBe("pid-cascade");
    expect(body.control_params).toMatchObject({
      pid_kp: 2.5,
      pid_ki: 0.4,
      pid_kd: 0.12,
    });
  });

  it("treats catalog control.params as authoritative and does not leak seeded PID gains", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
      params: {
        kp_roll: 0,
        ki_roll: 0,
        kd_roll: 0,
        k_att_roll: 0,
      },
    } as never;
    const body = await postBody();
    expect(body.control_backend).toBe("pid-cascade");
    expect(body.control_params).toMatchObject({
      kp_roll: 0,
      ki_roll: 0,
      kd_roll: 0,
      k_att_roll: 0,
    });
    const cp = body.control_params as Record<string, unknown> | null;
    expect(cp?.pid_kp).toBeUndefined();
    expect(cp?.pid_ki).toBeUndefined();
    expect(cp?.pid_kd).toBeUndefined();
  });

  it("preserves a catalog boolean in the flat control.params wire bag", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
      // This is the exact scenario/customize shape used immediately before a
      // catalog fork. Booleans are first-class ControlParams fields; the
      // passthrough must not silently filter them out as non-numeric.
      params: { alt_hold_direct_fin_output: true },
    } as never;

    const body = await postBody();
    expect(body.control_params).toMatchObject({
      alt_hold_direct_fin_output: true,
    });
  });

  it("forwards alpha-hold authority policy knobs when control.alphaAuth is set (J-ALPHA-AUTH)", async () => {
    // J-ALPHA-AUTH — the 4 operator policy knobs on control.alphaAuth
    // must reach control_params so the cascade can hold a commanded
    // angle-of-attack. The 4 aero terms (Cm_alpha/Cn_beta/S/d) are NOT
    // forwarded here — they are catalog-derived at runtime (Rule #37,
    // WIRE_HELPER_REGISTRY missing_fields=permanent).
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gains: { kp: 0.3, ki: 0.05, kd: 0.4 },
      alphaAuth: {
        alphaTrimFfGain: 0.8,
        integralAuthorityQbarCoeff: 2.0,
        momentMaxQbarCoeff: 3.0,
        alphaFfLimitRad: 0.349,
      },
    } as never;
    const body = await postBody();
    expect(body.control_backend).toBe("pid-cascade");
    expect(body.control_params).toMatchObject({
      alpha_trim_ff_gain: 0.8,
      integral_authority_qbar_coeff: 2.0,
      moment_max_qbar_coeff: 3.0,
      alpha_ff_limit_rad: 0.349,
    });
    // The catalog-derived aero terms never travel on the wizard wire.
    const cp = body.control_params as Record<string, unknown> | null;
    expect(cp?.cm_alpha_per_rad).toBeUndefined();
    expect(cp?.cn_beta_per_rad).toBeUndefined();
    expect(cp?.ref_area_m2).toBeUndefined();
    expect(cp?.ref_length_m).toBeUndefined();
  });

  it("omits alpha-hold fields when control.alphaAuth is absent (Rule #20 bit-exact default)", async () => {
    // No alphaAuth authoring ⇒ the composition must NOT invent any
    // alpha-hold key, so a legacy pid-cascade run stays bit-exact.
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gains: { kp: 0.3, ki: 0.05, kd: 0.4 },
    };
    const body = await postBody();
    const cp = body.control_params as Record<string, unknown> | null;
    expect(cp?.alpha_trim_ff_gain).toBeUndefined();
    expect(cp?.integral_authority_qbar_coeff).toBeUndefined();
    expect(cp?.moment_max_qbar_coeff).toBeUndefined();
    expect(cp?.alpha_ff_limit_rad).toBeUndefined();
  });
});

// ---------------------------------------------------------------------------
// lqrParams branch (the only IIFE-shaped sub-builder)
// ---------------------------------------------------------------------------
describe("controlParams composition — lqrParams branch (IIFE)", () => {
  it("forwards lqr_q_diag + lqr_r_diag when backend is lqr", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "lqr",
      lqrQDiag: [1, 2, 3, 4, 5, 6],
      lqrRDiag: [0.1, 0.2, 0.3],
    };
    const body = await postBody();
    expect(body.control_backend).toBe("lqr");
    expect(body.control_params).toMatchObject({
      lqr_q_diag: [1, 2, 3, 4, 5, 6],
      lqr_r_diag: [0.1, 0.2, 0.3],
    });
  });

  it("collapses lqrParams to null when arrays are malformed (wrong length)", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "lqr",
      // Wrong shapes — neither passes the length+positivity validator.
      lqrQDiag: [1, 2, 3], // length 3, expected 6
      lqrRDiag: [0.1, -0.5, 0.3], // negative entry
    };
    const body = await postBody();
    // The IIFE returns null when both arrays are invalid → the
    // composition falls through pidParams/etc. which are also null
    // (controlBackend === 'lqr', not 'pid-cascade'/etc.) → final null.
    expect(body.control_params).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// indiParams branch
// ---------------------------------------------------------------------------
describe("controlParams composition — indiParams branch", () => {
  it("forwards indi_omega_dot_cutoff_hz + moment_max triple when backend is dynamic-inversion", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "dynamic-inversion",
      indi: {
        omegaDotCutoffHz: 75,
        momentMaxRoll: 0.6,
        momentMaxPitch: 6,
        momentMaxYaw: 6,
      },
    };
    const body = await postBody();
    expect(body.control_backend).toBe("dynamic-inversion");
    expect(body.control_params).toMatchObject({
      indi_omega_dot_cutoff_hz: 75,
      indi_moment_max_roll: 0.6,
      indi_moment_max_pitch: 6,
      indi_moment_max_yaw: 6,
    });
  });
});

// ---------------------------------------------------------------------------
// smcParams branch
// ---------------------------------------------------------------------------
describe("controlParams composition — smcParams branch", () => {
  it("forwards smc_k/phi triples, eta, and all moment limits", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "sliding-mode-control",
      smc: {
        kRoll: 6,
        kPitch: 7,
        kYaw: 7,
        phiRoll: 0.12,
        phiPitch: 0.12,
        phiYaw: 0.12,
        eta: 4.5,
        momentMaxRoll: 0.8,
        momentMaxPitch: 8,
        momentMaxYaw: 9,
      },
    };
    const body = await postBody();
    expect(body.control_backend).toBe("sliding-mode-control");
    expect(body.control_params).toMatchObject({
      smc_k_roll: 6,
      smc_k_pitch: 7,
      smc_k_yaw: 7,
      smc_phi_roll: 0.12,
      smc_phi_pitch: 0.12,
      smc_phi_yaw: 0.12,
      smc_eta: 4.5,
      smc_moment_max_roll: 0.8,
      smc_moment_max_pitch: 8,
      smc_moment_max_yaw: 9,
    });
  });
});

// ---------------------------------------------------------------------------
// lmpcParams branch
// ---------------------------------------------------------------------------
describe("controlParams composition — lmpcParams branch", () => {
  it("forwards lmpc_attitude_integral_gain + clamps when backend is linear-mpc", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "linear-mpc",
      lmpc: {
        attitudeIntegralGain: 0.5,
        attitudeIntegralClampRoll: 0.8,
        attitudeIntegralClampPitch: 0.8,
        attitudeIntegralClampYaw: 0.8,
        attitudeIntegralLeakHz: 0.1,
      },
    };
    const body = await postBody();
    expect(body.control_backend).toBe("linear-mpc");
    expect(body.control_params).toMatchObject({
      lmpc_attitude_integral_gain: 0.5,
      lmpc_attitude_integral_clamp_roll: 0.8,
      lmpc_attitude_integral_clamp_pitch: 0.8,
      lmpc_attitude_integral_clamp_yaw: 0.8,
      lmpc_attitude_integral_leak_hz: 0.1,
    });
  });
});

// ---------------------------------------------------------------------------
// Mutual-exclusivity — the canonical Rule #55 composition invariant
// ---------------------------------------------------------------------------
describe("controlParams composition — mutual exclusivity", () => {
  it("does NOT forward pid_kp when backend is lqr (even if wizard authored both)", async () => {
    // The operator picks LQR, but stale per-axis PID gains exist on
    // the draft from a prior session. The composition MUST NOT leak
    // the PID gains because the pidParams sub-builder gates on
    // `isPidLikeControl` (backend === 'pid-cascade' OR null), and
    // here it's 'lqr' so pidParams resolves to null.
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "lqr",
      lqrQDiag: [1, 2, 3, 4, 5, 6],
      lqrRDiag: [0.1, 0.2, 0.3],
      gains: { kp: 9.9, ki: 9.9, kd: 9.9 }, // stale PID values — must NOT leak
    };
    const body = await postBody();
    expect(body.control_backend).toBe("lqr");
    const cp = body.control_params as Record<string, unknown>;
    // LQR fields present
    expect(cp.lqr_q_diag).toEqual([1, 2, 3, 4, 5, 6]);
    // PID fields NOT present (mutual-exclusivity contract — the
    // pidParams sub-builder is null because backend !== 'pid-cascade'
    // and !== null, so `isPidLikeControl` is false)
    expect(cp.pid_kp).toBeUndefined();
    expect(cp.pid_ki).toBeUndefined();
    expect(cp.pid_kd).toBeUndefined();
  });

  it("does NOT forward three_loop_* when backend is sliding-mode-control", async () => {
    // Same invariant from the opposite direction: SMC picked, but
    // stale three-loop gains exist. The threeLoopParams sub-builder
    // gates on `controlBackend === 'three-loop'` so it resolves to
    // null → composition's `??` picks the smcParams entry.
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "sliding-mode-control",
      smc: { kRoll: 5, kPitch: 5, kYaw: 5 },
      threeLoop: { kA: 0.7, kQ: 1.3, kD: 0.4, kRoll: 0.08 }, // stale — must NOT leak
    };
    const body = await postBody();
    expect(body.control_backend).toBe("sliding-mode-control");
    const cp = body.control_params as Record<string, unknown>;
    expect(cp.smc_k_roll).toBe(5);
    expect(cp.three_loop_k_a).toBeUndefined();
    expect(cp.three_loop_k_q).toBeUndefined();
    expect(cp.three_loop_k_d).toBeUndefined();
  });
});
