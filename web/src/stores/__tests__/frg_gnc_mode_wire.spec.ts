// SPDX-License-Identifier: Apache-2.0
//
// J-FRG Phase A — Fused Reserve GNC mode wire parity (Rule #14).
// PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §8.
//
// Locks the draft→wire mapping for `gnc_mode`:
//   1. An untouched draft (default) sends `gnc_mode: "separated"` — the
//      legacy chain, byte-identical (Rule #20).
//   2. Selecting the merged core sends the snake-case wire value
//      `gnc_mode: "fused_reserve"` (kebab draft `fused-reserve` → snake wire).
//
// @req Rule #14 Rule #20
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

function lastPostBody(spy: {
  mock: { calls: unknown[][] };
}): Record<string, unknown> {
  const calls = spy.mock.calls;
  const call = calls[calls.length - 1] as unknown as [
    string,
    Record<string, unknown>,
  ];
  return call[1];
}

describe("J-FRG — gnc_mode wire parity", () => {
  it("defaults to 'separated' when the draft is untouched", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const sim = useSimStore();
    await sim.startMockRun();
    const body = lastPostBody(spy);
    expect(body.gnc_mode).toBe("separated");
  });

  it("maps kebab draft 'fused-reserve' to snake wire 'fused_reserve'", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const gnc = useGncStore();
    gnc.update({ gncMode: "fused-reserve" });

    const sim = useSimStore();
    await sim.startMockRun();
    const body = lastPostBody(spy);
    expect(body.gnc_mode).toBe("fused_reserve");
  });

  it("forwards the adopted mission tables and binding only in fused mode", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const gnc = useGncStore();
    const frgParams = {
      boost_pitch_schedule_s: [0, 1],
      boost_pitch_schedule_deg: [64, 63],
      boost_bearing_schedule_deg: [67.2, 67.1],
      boost_lateral_schedule_s: [0, 1],
      boost_lateral_position_m: [0, -0.5],
      boost_lateral_velocity_m_s: [0, -1],
      boost_lateral_k_vz: 20,
      boost_lateral_firing_azimuth_deg: 67.2,
      boost_lateral_cross_track_sign: 1 as const,
    };
    const binding = {
      schema: "jih-m13-guidance-reference-package-binding.v1" as const,
      rocketId: "rocket_canard_warhead_raj",
      caseId: "raj_v4_bl5t1",
      artifactSha256: "a".repeat(64),
      sourceArtifactSha256: "b".repeat(64),
      missionSolveRequestSha256: "c".repeat(64),
      runtimeAcceptance: {
        schema: "jih-m13-guidance-reference-runtime-acceptance.v1" as const,
        runtimeStatus: "accepted" as const,
        verificationScope: "software_sil" as const,
        hardwareValidationStatus: "hil_deferred" as const,
      },
      readyForGuidanceReplay: true,
      readyForControlTuningReference: false,
      appliedComponents: ["attitude_schedule", "lateral_reference"],
      missingComponents: [
        "reference_path",
        "guidance_correction",
        "burnout_reference",
      ],
    };
    gnc.update({
      gncMode: "fused-reserve",
      frgParams,
      guidanceReferencePackage: binding,
    });

    const sim = useSimStore();
    await sim.startMockRun();
    let body = lastPostBody(spy);
    expect(body.frg_params).toEqual(frgParams);
    expect(body.guidance_reference_package).toEqual(binding);

    gnc.update({ gncMode: "separated" });
    await sim.startMockRun();
    body = lastPostBody(spy);
    expect(body.frg_params).toBeNull();
    expect(body.guidance_reference_package).toBeNull();
  });

  it("forwards active causal regime gains and removes stale legacy phase pages", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const gnc = useGncStore();
    const activeProfile = {
      enabled: true,
      regime_gains: {
        terminal: {
          terminal_rising_q: [
            {
              form: "q_rational",
              q_floor_pa: 10,
              q_min_pa: 0,
              q_max_pa: 0,
              k_att_num: [11.1],
              k_att_den: [1],
              k_rate_num: [123.456],
              k_rate_den: [1],
              k_int_num: [13.3],
              k_int_den: [1],
              k_roll_num: [14.4],
              k_roll_den: [1],
              k_att_yaw_num: [15.5],
              k_att_yaw_den: [1],
              k_rate_yaw_num: [16.6],
              k_rate_yaw_den: [1],
              k_int_yaw_num: [17.7],
              k_int_yaw_den: [1],
              k_inner_pitch_num: [18.8],
              k_inner_pitch_den: [1],
              k_inner_yaw_num: [19.9],
              k_inner_yaw_den: [1],
              k_roll_att_num: [20.2],
              k_roll_att_den: [1],
              k_roll_int_num: [21.2],
              k_roll_int_den: [1],
            },
          ],
        },
      },
    };
    gnc.update({
      gncMode: "fused-reserve",
      frgParams: {
        // Stale saved forks used to retain this inactive table.
        phases: {
          terminal: {
            form: "q_norm_scalar",
            q_floor_pa: 1,
            k_rate: 999,
          },
        },
        rate_filter: {
          alpha_roll: 0.01,
          alpha_pitch: 0.01,
          alpha_yaw: 0.01,
        },
        roll_loop: {
          kp_qnorm: 999,
          ki_qnorm: 999,
          angle_sat_pos_rad: 1,
          angle_sat_neg_rad: 1,
          integ_limit: 1,
        },
        accel_feedback: {
          alpha: 0.01,
          gain: 999,
        },
        control_profile: activeProfile,
      } as never,
    });

    const sim = useSimStore();
    await sim.startMockRun();
    const body = lastPostBody(spy);
    const sent = body.frg_params as Record<string, unknown>;
    expect(sent).toEqual({ control_profile: activeProfile });
    expect(sent).not.toHaveProperty("phases");
    expect(sent).not.toHaveProperty("rate_filter");
    expect(sent).not.toHaveProperty("roll_loop");
    expect(sent).not.toHaveProperty("accel_feedback");
    expect(
      (gnc.draft.frgParams as { phases?: unknown } | null)?.phases,
    ).toBeDefined();
  });

  it("removes the separated guidance, control, and allocation stack in fused mode", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const gnc = useGncStore();
    gnc.update({
      gncMode: "fused-reserve",
      navigation: { backend: "ekf15", q: [], r: [] },
      guidance: {
        perPhase: { boost: "pitch-program", terminal: "pn" },
        pnGain: 4,
      },
      control: {
        backend: "pid-cascade",
        gains: { kp: 1, ki: 0.1, kd: 0.05 },
        gainScheduleEnabled: true,
      },
      allocation: {
        backend: "fins",
      },
    } as never);

    const sim = useSimStore();
    await sim.startMockRun();
    const body = lastPostBody(spy);

    // Navigation remains the state-estimation source for the fused core.
    expect(body.navigation_backend).toBe("ekf15");
    expect(body.guidance_backend).toBeNull();
    expect(body.guidance_program).toBeNull();
    expect(body.guidance_params).toBeNull();
    expect(body.control_backend).toBeNull();
    expect(body.control_params).toBeNull();
    expect(body.gain_schedule_enabled).toBeNull();
    expect(body.allocation_backend).toBeNull();
    expect(body.allocation_params).toBeNull();
  });

  it("sends 'separated' when the operator explicitly picks the default back", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const gnc = useGncStore();
    gnc.update({ gncMode: "fused-reserve" });
    gnc.update({ gncMode: "separated" });

    const sim = useSimStore();
    await sim.startMockRun();
    const body = lastPostBody(spy);
    expect(body.gnc_mode).toBe("separated");
  });
});
