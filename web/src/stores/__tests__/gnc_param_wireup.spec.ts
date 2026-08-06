// SPDX-License-Identifier: Apache-2.0
//
// J-R7.1.2 — Vitest regression guard for the GNC parameter wire-up.
//
// Locks four contracts:
//
//   1. When the wizard sets `gnc.draft.guidance.pnGain`, the value is
//      forwarded to `/api/runs` as `guidance_params: { pn_gain }`.
//      Until R7.1.2, every PN/APN run silently ignored the wizard's
//      gain knob and used PNConfig::N = 4.0 unconditionally.
//
//   2. When the wizard sets `gnc.draft.control.gains` AND control
//      backend == 'pid-cascade', the kp/ki/kd values reach
//      `/api/runs` as `control_params: { pid_kp, pid_ki, pid_kd }`.
//      For other autopilot backends the gains are NOT forwarded
//      (the per-axis schema mismatch would mis-map the operator's
//      intent).
//
//   3. When the wizard sets `gnc.draft.sensors.noiseMultipliers`,
//      they are translated to the server's expected keys
//      ('imu' → 'imu_accel' + 'imu_gyro') and forwarded as
//      `navigation_params.sensor_noise_multipliers`.
//
//   4. When the wizard has authored NOTHING, every `*_params`
//      block is `null` so the server falls through to C++ defaults
//      (bit-exact with pre-R7.1.2 callers). Rule #9: assertions use
//      non-default values everywhere so a regression is visible.
//
// @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { api } from "../../api/client";
import { useSimStore } from "../useSimStore";
import { useGncStore } from "../useGncStore";
import { useSimulationScenarioStore } from "../useSimulationScenarioStore";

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

// ---------------------------------------------------------------------------
// 1. Legacy fallback — no wizard authoring ⇒ all params null
// ---------------------------------------------------------------------------
describe("useSimStore.startMockRun — GNC params legacy fallback", () => {
  it("sends all four *_params = null when GncDraft is empty", async () => {
    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    expect(post).toHaveBeenCalledTimes(1);
    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      guidance_params: null,
      control_params: null,
      navigation_params: null,
      allocation_params: null,
    });
  });
});

// ---------------------------------------------------------------------------
// 1b. GNC Live Lab simulation settings — Stage 4 Cinema payload bridge
// ---------------------------------------------------------------------------
describe("useSimStore.startMockRun — GNC sim settings wire-up", () => {
  it("forwards the confirmed Stage 4 run config and Coriolis mode to /api/runs", async () => {
    useSimulationScenarioStore().update({
      integrationFrame: "flat_ned",
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    const sim = useSimStore();
    sim.update({
      config: {
        preset: "baseline",
        integrator: "rk4",
        dt_s: 0.005,
        end_time_s: 110,
        earthRotationMode: "coriolis",
        monteCarloCount: 1,
        seed: null,
        injectNoise: false,
        mcDispersions: {
          windSigmaMps: 0,
          launchPitchSigmaDeg: 0,
          launchHeadingSigmaDeg: 0,
          massSigmaPct: 0,
          cgSigmaM: 0,
          aeroDragPct: 0,
        },
      },
    });
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      dt: 0.005,
      duration: 110,
      integrator: "rk4",
      launch_latitude_deg: 24.5,
      enable_coriolis_force: true,
      enable_centrifugal_force: false,
    });
  });

  it("derives full Coriolis + centrifugal from ECEF despite stale off config", async () => {
    useSimulationScenarioStore().update({
      integrationFrame: "ecef",
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    const sim = useSimStore();
    sim.update({
      config: {
        preset: "baseline",
        integrator: "rk4",
        dt_s: 0.01,
        end_time_s: 60,
        // Simulates a pre-fix persisted value. ECEF must remain authoritative.
        earthRotationMode: "off",
        roundEarthGravityModel: "wgs84_j2",
        monteCarloCount: 1,
        seed: null,
        injectNoise: false,
        mcDispersions: {
          windSigmaMps: 0,
          launchPitchSigmaDeg: 0,
          launchHeadingSigmaDeg: 0,
          massSigmaPct: 0,
          cgSigmaM: 0,
          aeroDragPct: 0,
        },
      },
    });
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      integration_frame: "ecef",
      round_earth_gravity_model: "wgs84_j2",
      enable_coriolis_force: true,
      enable_centrifugal_force: true,
    });
  });
});

// ---------------------------------------------------------------------------
// 2. Guidance params — pn_gain forwarded
// ---------------------------------------------------------------------------
describe("useSimStore.startMockRun — guidance_params wire-up", () => {
  it("forwards gnc.draft.guidance.pnGain as guidance_params.pn_gain", async () => {
    const gnc = useGncStore();
    gnc.draft.guidance = {
      perPhase: { terminal: "pn" },
      pnGain: 5.5,
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      guidance_backend: "pn",
      guidance_params: { pn_gain: 5.5 },
    });
  });

  it("omits guidance_params when only legacy backend id is set", async () => {
    const gnc = useGncStore();
    gnc.draft.guidance = {
      perPhase: { terminal: "passthrough" },
      // pnGain absent / NaN ⇒ no wire-through
      pnGain: Number.NaN,
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect((body as { guidance_params: unknown }).guidance_params).toBeNull();
  });

  // J-R7.GUID-FORM — the full advanced tuning surface (Rule #31 cat 3). Each
  // knob is forwarded with its snake_case run-wire key when finite.
  it("forwards the full guidance tuning surface (pn_gain + accel_cmd_max + N′ + los cutoff)", async () => {
    const gnc = useGncStore();
    gnc.draft.guidance = {
      perPhase: { terminal: "pn" },
      pnGain: 4.5,
      accelCmdMax: 250,
      optimalPnNPrime: 5,
      losRateFilterCutoffHz: 12,
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect((body as { guidance_params: unknown }).guidance_params).toEqual({
      pn_gain: 4.5,
      accel_cmd_max: 250,
      optimal_pn_n_prime: 5,
      los_rate_filter_cutoff_hz: 12,
    });
  });

  // An explicit 0.0 LOS cutoff (deliberate zero-lag) must survive the finite
  // check — it is a meaningful value, not "unset".
  it("forwards an explicit los_rate_filter_cutoff_hz of 0 (zero-lag opt-out)", async () => {
    const gnc = useGncStore();
    gnc.draft.guidance = {
      perPhase: { terminal: "pn" },
      pnGain: 4,
      losRateFilterCutoffHz: 0,
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    const gp = (body as { guidance_params: Record<string, unknown> })
      .guidance_params;
    expect(gp).toEqual({ pn_gain: 4, los_rate_filter_cutoff_hz: 0 });
  });
});

// ---------------------------------------------------------------------------
// 3. Control params — kp/ki/kd forwarded for pid-cascade only
// ---------------------------------------------------------------------------
describe("useSimStore.startMockRun — control_params wire-up", () => {
  it("forwards (kp, ki, kd) when backend is pid-cascade", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gains: { kp: 8.5, ki: 0.3, kd: 2.7 },
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      control_backend: "pid-cascade",
      control_params: {
        pid_kp: 8.5,
        pid_ki: 0.3,
        pid_kd: 2.7,
      },
    });
  });

  it("omits control_params when backend is lqr (gains schema mismatch)", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "lqr",
      gains: { kp: 8.5, ki: 0.3, kd: 2.7 },
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      control_backend: "lqr",
      control_params: null,
    });
  });

  // J-R7.CH7.14 — three-loop tuning wire-up.
  it("forwards three-loop gains + moment_max when backend is three-loop", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "three-loop",
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
      threeLoop: {
        kA: 3.0,
        kQ: 4.0,
        kD: 1.5,
        kRoll: 0.2,
        momentMax: [20, 200, 250],
      },
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      control_backend: "three-loop",
      control_params: {
        three_loop_k_a: 3.0,
        three_loop_k_q: 4.0,
        three_loop_k_d: 1.5,
        three_loop_k_roll: 0.2,
        three_loop_moment_max: [20, 200, 250],
      },
    });
    // The pid (kp/ki/kd) triple must NOT leak onto a three-loop run.
    const cp = (body as { control_params: Record<string, unknown> })
      .control_params;
    expect(cp).not.toHaveProperty("pid_kp");
  });

  it("forwards only the touched three-loop fields (rest fall through to C++ default)", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "three-loop",
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
      threeLoop: { momentMax: [0.5, 500, 500] },
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    const cp = (body as { control_params: Record<string, unknown> })
      .control_params;
    expect(cp).toEqual({ three_loop_moment_max: [0.5, 500, 500] });
  });

  it("omits control_params for three-loop when no threeLoop block authored", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "three-loop",
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    expect(body).toMatchObject({
      control_backend: "three-loop",
      control_params: null,
    });
  });
});

// ---------------------------------------------------------------------------
// 4. Navigation params — sensor noise multipliers translated
// ---------------------------------------------------------------------------
describe("useSimStore.startMockRun — navigation_params wire-up", () => {
  it("translates SensorKind multipliers to server keys", async () => {
    const gnc = useGncStore();
    gnc.draft.sensors = {
      mode: "ideal",
      perPhase: {
        boost: { imu: true, gps: true, baro: false, mag: false },
        coast: { imu: true, gps: true, baro: false, mag: false },
        terminal: { imu: true, gps: true, baro: false, mag: false },
      },
      noiseMultipliers: {
        imu: 2.5,
        gps: 0.5,
        baro: 1.0,
        mag: 1.2,
      },
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    const navParams = (
      body as {
        navigation_params: { sensor_noise_multipliers: Record<string, number> };
      }
    ).navigation_params;
    expect(navParams).not.toBeNull();
    expect(navParams.sensor_noise_multipliers).toMatchObject({
      imu_accel: 2.5,
      imu_gyro: 2.5,
      gps_pos: 0.5,
      gps_vel: 0.5,
      baro: 1.0,
      mag: 1.2,
    });
  });

  // q/r contract fix (Rule #14 + #16). NavigationSpec.q/r is the EKF
  // COVARIANCE diagonal (15/6) — the persist/validate representation. It is
  // NOT the run-wire EKF tuning (ekf_q_diag = 4/7 spectral densities,
  // ekf_r_diag = 3/4 variances, strictly positive). Routing the covariance
  // diagonal verbatim made every run 422 (length 15≠4, 6≠3 + zero entries
  // violate the strict-positive validator). The previous version of this test
  // mocked `api.post` and used a 3/2-length q/r, so it locked in the bug
  // without ever exercising the server contract. The wire-level proof lives in
  // py_glue/tests/test_run_endpoint_nav_qr_contract.py (real /api/runs → 200).
  it("does NOT route the covariance q/r diagonal into the run-wire densities", async () => {
    const gnc = useGncStore();
    // The actual wizard seed: 15-state Q (with zero bias entries) + 6-state R.
    gnc.draft.navigation = {
      backend: "ekf15",
      q: [
        0.01, 0.01, 0.01, 0.001, 0.001, 0.001, 0.0001, 0.0001, 0.0001, 0, 0, 0,
        0, 0, 0,
      ],
      r: [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    const typed = body as {
      navigation_backend: string | null;
      navigation_params: { ekf_q_diag?: unknown; ekf_r_diag?: unknown } | null;
    };
    // The backend selection still reaches the run (that is the page's job).
    expect(typed.navigation_backend).toBe("ekf15");
    // …but the incompatible covariance diagonal must NOT be sent as the
    // run-wire densities/variances. No multipliers authored ⇒ null.
    expect(typed.navigation_params).toBeNull();
  });

  it("still forwards sensor multipliers (without leaking the covariance q/r)", async () => {
    const gnc = useGncStore();
    gnc.draft.navigation = {
      backend: "ekf15",
      q: [
        0.01, 0.01, 0.01, 0.001, 0.001, 0.001, 0.0001, 0.0001, 0.0001, 0, 0, 0,
        0, 0, 0,
      ],
      r: [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
    };
    gnc.draft.sensors = {
      mode: "ideal",
      perPhase: {
        boost: { imu: true, gps: true, baro: false, mag: false },
        coast: { imu: true, gps: true, baro: false, mag: false },
        terminal: { imu: true, gps: true, baro: false, mag: false },
      },
      noiseMultipliers: { imu: 2.5, gps: 0.5, baro: 1.0, mag: 1.2 },
    };

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    await sim.startMockRun();

    const [, body] = post.mock.calls[0];
    const navParams = (
      body as {
        navigation_params: Record<string, unknown> | null;
      }
    ).navigation_params;
    expect(navParams).not.toBeNull();
    expect(navParams!.sensor_noise_multipliers).toMatchObject({
      imu_accel: 2.5,
      imu_gyro: 2.5,
    });
    // The covariance diagonal must NOT have leaked into the run-wire.
    expect(navParams).not.toHaveProperty("ekf_q_diag");
    expect(navParams).not.toHaveProperty("ekf_r_diag");
  });
});
