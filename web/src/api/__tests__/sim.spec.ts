/**
 * Track B (J-TB.8) — Vitest contract tests for the /api/runs client.
 *
 * Locks the wire contract: the four GNC backend fields (navigation /
 * guidance / control / allocation) must reach the server as plain
 * snake_case strings. Any rename or accidental drop here would silently
 * disable the closed-loop runner on the server side.
 *
 * @req SR-CTL-TB-001 SR-CTL-TB-006
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api, LONG_RUN_TIMEOUT_MS } from "../client";
import {
  APN_TRUTH_ACCEL_RULE,
  buildRunRequestPayload,
  missLosFidelity,
  missManeuverFidelity,
  runSim,
  SEEKER_LOS_IDEAL_RULE,
  type RunRequest,
  type RunResponse,
  type RunWarning,
} from "../sim";

beforeEach(() => {
  vi.restoreAllMocks();
});

function _emptyRunResponse(): RunResponse {
  return {
    preset: "single_stage_tactical",
    duration: 0,
    steps: 0,
    final_time: 0,
    max_altitude: 0,
    flight_phase_final: 0,
    // J-R7.RULE51.1/2/3 — Backend full-rate truth (D1-B/C/D closure).
    // Zero on an empty run; populated on a real run from
    // Simulator::peak_q_pa / peak_g_load / final flight phase.
    peak_q_pa: 0,
    peak_lateral_g: 0,
    impact_event: {
      kind: "horizon",
      t_s: 0,
      altitude_m: 0,
      reason: null,
    },
    history: [],
  };
}

describe("runSim — GNC backend wiring (Track B / J-TB.5)", () => {
  it("binds every run to a cancellable operation and optional single-flight profile", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim(
      { preset: "single_stage_tactical" },
      {
        operationGroup: "gnc-live-lab-test",
        responseProfile: "trajectory",
      },
    );

    const config = spy.mock.calls[0]![2] as {
      headers: Record<string, string>;
    };
    expect(config.headers["X-Jihad-Run-Id"]).toMatch(/^run-/);
    expect(config.headers["X-Jihad-Run-Group"]).toBe("gnc-live-lab-test");
    expect(config.headers["X-Jihad-Response-Profile"]).toBe("trajectory");
    expect((spy.mock.calls[0]![2] as { timeout: number }).timeout).toBe(
      LONG_RUN_TIMEOUT_MS,
    );
  });

  it("turns an AbortSignal into a native cancellation request", async () => {
    const abort = new AbortController();
    const spy = vi
      .spyOn(api, "post")
      .mockImplementation((url, _body, config) => {
        if (url !== "/runs") {
          return Promise.resolve({ data: {} }) as never;
        }
        return new Promise((_resolve, reject) => {
          config?.signal?.addEventListener?.(
            "abort",
            () => reject(new Error("transport aborted")),
            { once: true },
          );
        }) as never;
      });

    const pending = runSim({}, { signal: abort.signal });
    const operationId = (
      spy.mock.calls[0]![2] as { headers: Record<string, string> }
    ).headers["X-Jihad-Run-Id"];
    abort.abort();

    await expect(pending).rejects.toThrow("transport aborted");
    expect(spy).toHaveBeenCalledWith(
      `/runs/${encodeURIComponent(operationId)}/cancel`,
      undefined,
      { timeout: 5_000 },
    );
  });

  it("forwards every GNC backend field to /runs", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    const req: RunRequest = {
      duration: 1,
      navigation_backend: "ekf15",
      guidance_backend: "pn",
      control_backend: "lqr",
      allocation_backend: "fins",
    };
    await runSim(req);

    const call = spy.mock.calls[0];
    expect(call[0]).toBe("/runs");
    const body = call[1] as Record<string, unknown>;
    expect(body.navigation_backend).toBe("ekf15");
    expect(body.guidance_backend).toBe("pn");
    expect(body.control_backend).toBe("lqr");
    expect(body.allocation_backend).toBe("fins");
  });

  it("defaults all four backend fields to null when unspecified", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({});

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.navigation_backend).toBeNull();
    expect(body.guidance_backend).toBeNull();
    expect(body.control_backend).toBeNull();
    expect(body.allocation_backend).toBeNull();
  });

  it("forwards scheduler_rates to /runs when provided", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      dt: 1 / 3000,
      scheduler_rates: {
        nav_rate_hz: 1000,
        guidance_rate_hz: 150,
        control_rate_hz: 250,
        telemetry_rate_hz: 50,
        health_rate_hz: 10,
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.scheduler_rates).toEqual({
      nav_rate_hz: 1000,
      guidance_rate_hz: 150,
      control_rate_hz: 250,
      telemetry_rate_hz: 50,
      health_rate_hz: 10,
    });
    expect(body.dt).toBeCloseTo(1 / 3000);
  });

  it("forwards a partial GNC selection (control only)", async () => {
    // Picking just one backend should still reach the server intact —
    // the FastAPI side decides whether to treat it as closed-loop based
    // on whether ANY of the four is non-null.
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({ control_backend: "three-loop" });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.control_backend).toBe("three-loop");
    expect(body.navigation_backend).toBeNull();
    expect(body.guidance_backend).toBeNull();
    expect(body.allocation_backend).toBeNull();
  });

  it("forwards Stage 3.1 sensors to /runs when provided", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      navigation_backend: "ekf15",
      sensors: {
        mode: "custom",
        perPhase: {
          boost: { imu: true, gps: false, baro: false, mag: false },
          coast: { imu: true, gps: false, baro: false, mag: false },
          terminal: { imu: true, gps: false, baro: false, mag: false },
        },
        noiseMultipliers: { imu: 1, gps: 1, baro: 1, mag: 1 },
        imu: {
          chipRef: "bmi088",
          overrides: {
            accelScaleFactorX: 0.01,
            gyroGSensY: 0.0002,
          },
        },
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.sensors).toMatchObject({
      mode: "custom",
      imu: {
        chipRef: "bmi088",
        overrides: {
          accelScaleFactorX: 0.01,
          gyroGSensY: 0.0002,
        },
      },
    });
  });

  it("still forwards canonical defaults for non-GNC fields", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({});

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.preset).toBe("single_stage_tactical");
    expect(body.dt).toBe(0.01);
    expect(body.duration).toBe(30);
    expect(body.history_min_dt).toBe(0.05);
    expect(body.stop_on_ground_impact).toBe(true);
    expect(body.launch_pitch_deg).toBe(90);
    expect(body.launch_heading_deg).toBe(90);
  });

  it("aims the launch at the target (null heading) when a target is present but no explicit heading", async () => {
    // J-R7.SLICE-QABTHAH1.2 — Rule #16 reach: a run with an engagement target
    // but no operator-set heading sends launch_heading_deg=null so the backend
    // resolves it to the target azimuth (cross-range fix). With NO target it
    // keeps the legacy 90° default.
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({ target_pose: { position_ned: [800, 300, -300] } });
    const aimed = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(aimed.launch_heading_deg).toBeNull();

    spy.mockClear();
    await runSim({});
    const noTarget = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(noTarget.launch_heading_deg).toBe(90);

    spy.mockClear();
    await runSim({
      target_pose: { position_ned: [800, 300, -300] },
      launch_heading_deg: 12,
    });
    const explicit = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(explicit.launch_heading_deg).toBe(12); // operator override wins
  });
});

// ---------------------------------------------------------------------------
// R3.8.4 + R3.8.5 — Launch-mode wiring (J-R3.8.4 / J-R3.8.5 / J-R3.8.6)
//
// Locks that the wizard-side picker reaches the server as a flat
// LaunchModeRequest object. Without this, the server's
// _initial_state_from_request() dispatcher silently falls back to the
// legacy ground-launch path → carrier altitude / vessel motion lost.
//
// @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
// ---------------------------------------------------------------------------
describe("runSim — Launch mode wiring (R3.8.4 / R3.8.5 / R3.8.6)", () => {
  it("defaults launch_mode to null when omitted", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({});

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.launch_mode).toBeNull();
  });

  it("forwards an air-launch payload verbatim", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      launch_mode: {
        mode: "air",
        carrier_altitude_m: 6000,
        carrier_speed_mps: 250,
        carrier_heading_deg: 0,
        carrier_pitch_deg: -10,
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    const lm = body.launch_mode as Record<string, unknown>;
    expect(lm.mode).toBe("air");
    expect(lm.carrier_altitude_m).toBe(6000);
    expect(lm.carrier_speed_mps).toBe(250);
    expect(lm.carrier_heading_deg).toBe(0);
    expect(lm.carrier_pitch_deg).toBe(-10);
  });

  it("forwards a ship-launch payload verbatim", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      launch_mode: {
        mode: "ship",
        deck_altitude_m: 20,
        canister_eject_velocity_mps: 30,
        vessel_heading_deg: 45,
        launcher_elevation_deg: 90,
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    const lm = body.launch_mode as Record<string, unknown>;
    expect(lm.mode).toBe("ship");
    expect(lm.deck_altitude_m).toBe(20);
    expect(lm.canister_eject_velocity_mps).toBe(30);
    expect(lm.vessel_heading_deg).toBe(45);
    expect(lm.launcher_elevation_deg).toBe(90);
  });

  it("forwards the v2.1 launcher_type + launcher_config (Rule #14 run-wire parity, J-R7.59.8)", async () => {
    // Page 2.3's LauncherTypePicker writes launcher_type/launcher_config into
    // mission.draft.launchMode; useSimStore forwards the whole object verbatim.
    // Before J-R7.59.8 the LaunchModeRequest TS type dropped these two fields,
    // so they rode the run wire untyped (a latent F10 drift vs the Python
    // schemas.LaunchModeSpec which has them). This pins that the run wire now
    // both TYPES (object-literal excess-property check below would fail to
    // compile otherwise) AND carries them through to the POST body.
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      launch_mode: {
        mode: "air",
        launcher_type: "aircraft_rail",
        launcher_config: { rail_length_m: 3.2 },
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    const lm = body.launch_mode as Record<string, unknown>;
    expect(lm.launcher_type).toBe("aircraft_rail");
    expect(lm.launcher_config).toEqual({ rail_length_m: 3.2 });
  });

  it("passes through an explicit ground-mode payload (round-trip safety)", async () => {
    // The wizard keeps an explicit { mode: 'ground' } object once the user
    // has touched the picker so saving + reloading the mission file
    // preserves the choice. The server treats explicit ground identically
    // to null (legacy bit-exact) but the request must still reach it.
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({ launch_mode: { mode: "ground" } });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect((body.launch_mode as { mode: string }).mode).toBe("ground");
  });
});

// ───────────────────────────────────────────────────────────────────────
// J-R3.7.4-THROTTLE — Liquid throttle profile wire contract
//
// Locks that the new `throttle_profile` field on
// `LiquidPropulsionOverrideRequest` round-trips intact through `runSim`
// and that the new `PropulsionReport` profile-aware fields survive the
// response deserialiser.
//
// @req SR-PROP-THROTTLE-001
// ───────────────────────────────────────────────────────────────────────
describe("runSim — J-R3.7.4-THROTTLE liquid throttle profile", () => {
  it("forwards a throttle_profile inside propulsion_override.liquid", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      propulsion_override: {
        kind: "liquid",
        propellant_mass_kg: 50,
        liquid: {
          name: "L",
          mode: "pressure_fed",
          nominal_thrust_sl_N: 10000,
          nominal_thrust_vac_N: 11000,
          isp_sl_s: 250,
          isp_vac_s: 275,
          min_throttle: 0.4,
          max_throttle: 1.0,
          throttle_rate_per_s: 5,
          pump_spool_tau_s: 0,
          mixture_ratio: 2.3,
          nominal_chamber_pressure_Pa: 2e6,
          throat_area_m2: 5e-4,
          thrust_coefficient_cf: 1.55,
          throttle_command: 1.0,
          throttle_profile: {
            time_s: [0.0, 2.0, 10.0],
            throttle: [0.5, 1.0, 0.7],
            interp: "linear",
          },
        },
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    const liquid = (body.propulsion_override as any).liquid;
    expect(liquid.throttle_profile).toBeDefined();
    expect(liquid.throttle_profile.time_s).toEqual([0.0, 2.0, 10.0]);
    expect(liquid.throttle_profile.throttle).toEqual([0.5, 1.0, 0.7]);
    expect(liquid.throttle_profile.interp).toBe("linear");
  });

  it("keeps the wire payload unchanged when throttle_profile absent", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      propulsion_override: {
        kind: "liquid",
        propellant_mass_kg: 50,
        liquid: {
          name: "L",
          mode: "pressure_fed",
          nominal_thrust_sl_N: 10000,
          nominal_thrust_vac_N: 11000,
          isp_sl_s: 250,
          isp_vac_s: 275,
          min_throttle: 0.4,
          max_throttle: 1.0,
          throttle_rate_per_s: 5,
          pump_spool_tau_s: 0,
          mixture_ratio: 2.3,
          nominal_chamber_pressure_Pa: 2e6,
          throat_area_m2: 5e-4,
          thrust_coefficient_cf: 1.55,
          throttle_command: 1.0,
        },
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    const liquid = (body.propulsion_override as any).liquid;
    // Legacy path: `throttle_profile` MUST NOT appear in the payload,
    // otherwise the bit-exact-parity guarantee breaks server-side.
    expect("throttle_profile" in liquid).toBe(false);
  });

  it("round-trips PropulsionReport profile telemetry from response", async () => {
    const fakeResponse: RunResponse = {
      ..._emptyRunResponse(),
      propulsion: {
        kind: "liquid",
        burn_time_s: 10.0,
        total_impulse_Ns: 100000.0,
        avg_thrust_sl_N: 10000.0,
        avg_isp_s: 250.0,
        nozzle_exit_area_m2: 0.001,
        propellant_consumed_kg: 50.0,
        propellant_initial_kg: 50.0,
        reached_steady_state: true,
        burned_to_grain_outer: false,
        used_throttle_profile: true,
        profile_waypoints: 3,
        min_throttle_commanded: 0.5,
        max_throttle_commanded: 1.0,
        cutoff_below_min_throttle_count: 0,
      },
    };
    vi.spyOn(api, "post").mockResolvedValue({ data: fakeResponse } as never);

    const out = await runSim({});
    expect(out.propulsion?.used_throttle_profile).toBe(true);
    expect(out.propulsion?.profile_waypoints).toBe(3);
    expect(out.propulsion?.min_throttle_commanded).toBe(0.5);
    expect(out.propulsion?.cutoff_below_min_throttle_count).toBe(0);
  });
});

// ───────────────────────────────────────────────────────────────────────
// Rule #31 / Rule #15 closure (2026-05-23) — F12 WS-path wire parity
//
// Locks the SSOT contract: `buildRunRequestPayload` produces the same
// shape whether it ends up in a REST POST body or a WS start frame.
// Pre-fix, the WS start frame forwarded only 9 fields and silently
// dropped every Page 1.7 / 1.8 / Stage 3 wizard choice; these tests
// guarantee future regressions are caught at PR time.
//
// @req SR-AER-OVR-001 SR-AER-HMA-003 SR-AER-SPIN-005 SR-CTL-WIRE-001
// @req Rule #16 runtime reach Rule #31 wizard-sim parity
// ───────────────────────────────────────────────────────────────────────
describe("buildRunRequestPayload — wizard-wire SSOT (Rule #31 / F12 closure)", () => {
  it("forwards every Page 1.7 root aero semantic", () => {
    const body = buildRunRequestPayload({
      aero_override: {
        mach_axis: [0.5, 1.5],
        alpha_axis_deg: [0, 10],
        ca: [
          [0.6, 0.7],
          [0.8, 0.9],
        ],
        cn: [
          [0.1, 0.2],
          [0.3, 0.4],
        ],
        cm: [
          [0.01, 0.02],
          [0.03, 0.04],
        ],
        source_filename: "custom.csv",
      },
      reference_diameter_m: 0.222,
      ca_angle_policy: "pitch_plane_alpha",
      ca_multiplier: 2.5,
      sideslip_angle_policy: "axial_yaw_plane",
      enable_high_mach_corrections: true,
      high_mach_cone_half_angle_deg: 8.0,
    });
    expect(body.aero_override).not.toBeNull();
    expect(
      (body.aero_override as { source_filename: string }).source_filename,
    ).toBe("custom.csv");
    expect(body.aero_table_overrides).toBeNull();
    expect(body.aero_damping_units).toBeNull();
    expect(body.reference_diameter_m).toBe(0.222);
    expect(body.ca_angle_policy).toBe("pitch_plane_alpha");
    expect(body.ca_multiplier).toBe(2.5);
    expect(body.sideslip_angle_policy).toBe("axial_yaw_plane");
    expect(body.enable_high_mach_corrections).toBe(true);
    expect(body.high_mach_cone_half_angle_deg).toBe(8.0);
  });

  it("forwards authored secondary aero tables", () => {
    const body = buildRunRequestPayload({
      aero_table_overrides: [
        {
          kind: "damping_coeffs",
          header: ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
          rows: [
            [0.5, 0, -8, 0.08, -0.25],
            [0.5, 10, -7.4, 0.09, -0.24],
            [1.5, 0, -10, 0.1, -0.3],
            [1.5, 10, -9.2, 0.11, -0.28],
          ],
          source_filename: "damping_coeffs.authored.csv",
        },
      ],
      aero_damping_units: "per_degree",
    });

    expect(body.aero_table_overrides).toEqual([
      {
        kind: "damping_coeffs",
        header: ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
        rows: [
          [0.5, 0, -8, 0.08, -0.25],
          [0.5, 10, -7.4, 0.09, -0.24],
          [1.5, 0, -10, 0.1, -0.3],
          [1.5, 10, -9.2, 0.11, -0.28],
        ],
        source_filename: "damping_coeffs.authored.csv",
      },
    ]);
    expect(body.aero_damping_units).toBe("per_degree");

    const noDamping = buildRunRequestPayload({
      aero_table_overrides: [
        {
          kind: "roll_aero",
          header: ["Mach", "alpha_deg", "def_roll", "Cll"],
          rows: [[0.5, 0, 0, 0]],
          source_filename: "roll.csv",
        },
      ],
      aero_damping_units: "per_degree",
    });
    expect(noDamping.aero_damping_units).toBeNull();
  });

  it("forwards per-stage ca_multiplier in stages_override (J-R7.AERO-CA-PERSTAGE)", () => {
    // Per-stage CA multiplier closure: when the operator authors
    // distinct CA values per stage on Page 1.7, each value rides on
    // `stages_override[i].ca_multiplier` and presets.py routes it
    // through `_make_aero(..., user_ca_multiplier=...)` for THAT
    // stage only. Pre-fix the field did not exist on
    // `StageOverrideRequest` — per-stage values were silently
    // dropped at the wizard↔sim boundary.
    const body = buildRunRequestPayload({
      ca_multiplier: 1.05, // rocket-level (legacy field, still works)
      stages_override: [
        {
          name: "Booster",
          mass_dry_kg: 100,
          mass_propellant_kg: 400,
          burn_time_s: 10,
          separation_trigger: "Burnout",
          ca_multiplier: 1.2, // booster: +20% drag (per-stage)
        },
        {
          name: "Sustainer",
          mass_dry_kg: 40,
          mass_propellant_kg: 100,
          burn_time_s: 20,
          separation_trigger: "Burnout",
          ca_multiplier: 0.85, // sustainer: -15% drag (per-stage)
        },
      ],
    });
    expect(body.ca_multiplier).toBe(1.05);
    const stages = body.stages_override as Array<Record<string, unknown>>;
    expect(stages).toHaveLength(2);
    expect(stages[0].ca_multiplier).toBe(1.2);
    expect(stages[1].ca_multiplier).toBe(0.85);
  });

  it("forwards Page 1.7 stabilization mode + all 4 spin params", () => {
    const body = buildRunRequestPayload({
      stabilization_mode: "spin",
      initial_spin_rate_rad_s: 1200,
      spin_body_diameter_m: 0.155,
      spin_magnus_coefficient: 0.42,
      spin_rolling_damping_coefficient: -0.003,
    });
    expect(body.stabilization_mode).toBe("spin");
    expect(body.initial_spin_rate_rad_s).toBe(1200);
    expect(body.spin_body_diameter_m).toBe(0.155);
    expect(body.spin_magnus_coefficient).toBe(0.42);
    expect(body.spin_rolling_damping_coefficient).toBe(-0.003);
  });

  it("preserves an explicit short duration instead of raising it to 30 seconds", () => {
    expect(buildRunRequestPayload({ duration: 8 }).duration).toBe(8);
  });

  it("defaults every field to a value matching the server Pydantic defaults", () => {
    // The "empty request" round-trip is the contract that guarantees
    // legacy callers (no wizard authoring) get bit-exact behaviour as
    // before the WS-path SSOT refactor.
    const body = buildRunRequestPayload({});
    expect(body.preset).toBe("single_stage_tactical");
    expect(body.dt).toBe(0.01);
    expect(body.duration).toBe(30);
    expect(body.enable_high_mach_corrections).toBe(true);
    expect(body.enable_coriolis_force).toBe(false);
    expect(body.enable_centrifugal_force).toBe(false);
    expect(body.high_mach_cone_half_angle_deg).toBe(12.0);
    expect(body.stabilization_mode).toBe("fin");
    expect(body.initial_spin_rate_rad_s).toBe(0.0);
    expect(body.spin_body_diameter_m).toBe(0.127);
    expect(body.spin_magnus_coefficient).toBe(0.3);
    expect(body.spin_rolling_damping_coefficient).toBe(-0.001);
    expect(body.aero_override).toBeNull();
    expect(body.ca_multiplier).toBe(1.0);
    expect(body.stages_override).toBeNull();
    expect(body.geometry_override).toBeNull();
    expect(body.mass_override).toBeNull();
    expect("payload_mass_kg" in body).toBe(false);
    expect(body.vehicle_family).toBeNull();
    // J-R7.31.23 — Rule #16 secondary closure: default null so legacy
    // callers (no wizard mission_class context) skip the mismatch check.
    expect(body.vehicle_mission_class).toBeNull();
    // J-R7.34.5 — Sandbox Mode opt-in strict flag defaults to false so
    // sandbox runs proceed with warnings instead of 422 blocks.
    expect(body.strict_physics_check).toBe(false);
    // Stage 2.7 structural-envelope + geofence qualification thresholds
    // default to 0 (disabled) ⇒ legacy bit-exact path.
    expect(body.max_q_pa).toBe(0.0);
    expect(body.geofence_max_range_m).toBe(0.0);
    expect(body.geofence_max_altitude_m).toBe(0.0);
    expect(body.geofence_lateral_bound_m).toBe(0.0);
  });

  it("uses signed vehicle identity as the sole authority for all vehicle physics", () => {
    const body = buildRunRequestPayload({
      vehicle_id: "signed-vehicle-1",
      preset: "runtime-preset",
      geometry_override: { length_m: 9, diameter_m: 0.9 },
      wing_override: { remove: true },
      mass_override: {
        wet: { mass_kg: 900, cg_x_m: 4, inertia_kgm2: [1, 2, 3] },
        dry: { mass_kg: 500, cg_x_m: 3, inertia_kgm2: [4, 5, 6] },
      },
      stages_override: [],
      stage_mass_semantics: "configuration_snapshots",
      propulsion_override: { kind: "hybrid", propellant_mass_kg: 75 },
      aero_override: {
        mach_axis: [0, 1],
        alpha_axis_deg: [0, 5],
        ca: [
          [1, 1],
          [1, 1],
        ],
        cn: [
          [0, 0],
          [0, 0],
        ],
        cm: [
          [0, 0],
          [0, 0],
        ],
        source_filename: "stale.csv",
      },
      aero_table_overrides: [
        {
          kind: "damping_coeffs",
          header: ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
          rows: [[0.5, 0, -8, 0.08, -0.25]],
          source_filename: "stale-damping.csv",
        },
      ],
      aero_damping_units: "per_degree",
      reference_diameter_m: 0.9,
      ca_angle_policy: "pitch_plane_alpha",
      ca_multiplier: 2.5,
      sideslip_angle_policy: "axial_yaw_plane",
      enable_high_mach_corrections: false,
      high_mach_cone_half_angle_deg: 8,
      stabilization_mode: "spin",
      initial_spin_rate_rad_s: 1200,
      spin_body_diameter_m: 0.9,
      spin_magnus_coefficient: 0.8,
      spin_rolling_damping_coefficient: -0.02,
      enable_ablation: true,
      ablation_material: "cork",
      tps_thickness_mm: 30,
      nose_radius_m: 0.2,
      vehicle_family: "cruise_missile",
      vehicle_mission_class: "multi-stage",
      launch_pitch_deg: 37,
    });

    expect(body).toMatchObject({
      vehicle_id: "signed-vehicle-1",
      preset: "single_stage_tactical",
      geometry_override: null,
      wing_override: null,
      mass_override: null,
      stages_override: null,
      stage_mass_semantics: "component_stack",
      propulsion_override: null,
      aero_override: null,
      aero_table_overrides: null,
      aero_damping_units: null,
      reference_diameter_m: null,
      ca_angle_policy: null,
      ca_multiplier: 1,
      sideslip_angle_policy: null,
      enable_high_mach_corrections: true,
      high_mach_cone_half_angle_deg: 12,
      stabilization_mode: "fin",
      initial_spin_rate_rad_s: 0,
      spin_body_diameter_m: 0.127,
      spin_magnus_coefficient: 0.3,
      spin_rolling_damping_coefficient: -0.001,
      enable_ablation: false,
      ablation_material: "carbon-carbon",
      tps_thickness_mm: 5,
      nose_radius_m: 0.05,
      vehicle_family: null,
      vehicle_mission_class: null,
      launch_pitch_deg: 37,
    });
  });

  it("preserves an explicit catalog/operator high-Mach opt-out", () => {
    expect(
      buildRunRequestPayload({ enable_high_mach_corrections: false })
        .enable_high_mach_corrections,
    ).toBe(false);
  });

  it("forwards Earth-rotation apparent-acceleration flags (F-ENV-1)", () => {
    const body = buildRunRequestPayload({
      launch_latitude_deg: 24.5,
      enable_coriolis_force: true,
      enable_centrifugal_force: false,
    });
    expect(body.launch_latitude_deg).toBe(24.5);
    expect(body.enable_coriolis_force).toBe(true);
    expect(body.enable_centrifugal_force).toBe(false);
  });

  it("forwards Stage 2.7 structural-envelope + geofence qualification limits", () => {
    const body = buildRunRequestPayload({
      max_q_pa: 100_000,
      geofence_max_range_m: 50_000,
      geofence_max_altitude_m: 30_000,
      geofence_lateral_bound_m: 5_000,
    });
    expect(body.max_q_pa).toBe(100_000);
    expect(body.geofence_max_range_m).toBe(50_000);
    expect(body.geofence_max_altitude_m).toBe(30_000);
    expect(body.geofence_lateral_bound_m).toBe(5_000);
  });

  it("runSim() POST body and buildRunRequestPayload() output are identical", async () => {
    // SSOT guarantee: anything we send through REST is exactly the shape
    // we now ship through the WebSocket start frame. This kills the
    // duplication that caused F12 (UI option without runtime consumer
    // on the live-telemetry path).
    const req: RunRequest = {
      enable_high_mach_corrections: true,
      stabilization_mode: "spin",
      ca_multiplier: 3.0,
      vehicle_family: "artillery_rocket",
    };
    const expected = buildRunRequestPayload(req);
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);
    await runSim(req);
    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body).toEqual(expected);
  });

  it("vehicle_family + Rule #18 fields round-trip when set", () => {
    const body = buildRunRequestPayload({
      vehicle_family: "cruise_missile",
      stabilization_mode: "fin",
    });
    expect(body.vehicle_family).toBe("cruise_missile");
    expect(body.stabilization_mode).toBe("fin");
  });

  it("target_profile round-trips for SDRE target-profile validation", () => {
    const body = buildRunRequestPayload({
      control_backend: "sdre",
      target_profile: "mcu",
      control_params: { sdre_online_solve: true },
    });
    expect(body.control_backend).toBe("sdre");
    expect(body.target_profile).toBe("mcu");
    expect(body.control_params).toEqual({ sdre_online_solve: true });

    const defaultBody = buildRunRequestPayload({});
    expect(defaultBody.target_profile).toBeNull();
  });

  it("vehicle_mission_class round-trips when set (J-R7.31.23 Rule #16 secondary)", () => {
    // J-R7.31.23 — The wizard sends this from `vehicle.draft.missionClass`
    // so the server can detect the silent single-stage downgrade hazard.
    // Each of the 3 canonical values MUST round-trip verbatim.
    for (const mc of ["single-stage", "two-stage", "multi-stage"] as const) {
      const body = buildRunRequestPayload({ vehicle_mission_class: mc });
      expect(body.vehicle_mission_class).toBe(mc);
    }
    // Explicit null also round-trips (caller wants to opt out).
    const bodyNull = buildRunRequestPayload({ vehicle_mission_class: null });
    expect(bodyNull.vehicle_mission_class).toBeNull();
  });

  it("forwards every declared key + invents no extras (Rule #55 bidirectional)", () => {
    // Rule #55 — Wire-Helper Field Completeness (founded 2026-06-04
    // after the `autothrottle` silent-drop, F55 founding instance).
    //
    // PRE-2026-06-04 this test only ran the FORWARD direction
    // (`Object.keys(body)` ⊆ `wireKeys`) — a "no surprise extras" check.
    // That caught typos that would trigger Pydantic's `extra='forbid'`
    // 422, but it could NOT catch the converse: a field DECLARED in the
    // TS interface + populated by `useSimStore` + accepted by Pydantic
    // but silently dropped by `buildRunRequestPayload`'s explicit
    // enumeration (Rule #55 F55). The autothrottle defect lived for
    // ~2 days because of this half-check: declared 2026-06-02, wired
    // 2026-06-04.
    //
    // J-R7.RULE55.1 — the test now runs BOTH directions:
    //   FORWARD : Object.keys(body)  ⊆ wireKeys  → no Pydantic 422
    //   BACKWARD: wireKeys           ⊆ Object.keys(body) → no silent drop
    // Both must hold ⇒ `Object.keys(body) === wireKeys` as sets.
    //
    // Adding a new wire field is now a 3-step contract:
    //   (1) declare in `RunRequest` interface
    //   (2) add `<field>: req.<field> ?? <default>,` to buildRunRequestPayload
    //   (3) add `<field>` to `wireKeys` below
    // Skipping (2) trips this test's BACKWARD direction. Skipping (3)
    // trips the FORWARD direction. The CI gate
    // `tools/check_wire_helper_completeness.py` triangulates by parsing
    // the TS interface AND the helper return-object body and flagging
    // any interface field NOT in `WIRE_HELPER_REGISTRY.yaml::
    // missing_fields`.
    //
    // @req SR-RULE55-001 Rule #55 Rule #14 Rule #16
    const wireKeys = new Set([
      "run_purpose",
      "design_case",
      "preset",
      // J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
      // provenance enum for `preset`. `buildRunRequestPayload` forwards
      // null for pre-plan callers + the Literal value when the wizard
      // tagged the channel that resolved the preset. The server-side
      // RunRequest carries the matching Optional[Literal[...]] field.
      "preset_source",
      "dt",
      "duration",
      "history_min_dt",
      "round_earth_gravity_model",
      "guidance_reference_package",
      "stop_on_ground_impact",
      "wind_ned",
      "launch_pitch_deg",
      "launch_heading_deg",
      "initial_speed_m_s",
      "launch_mode",
      // J-UI-REACH-PH1.1 — Stage 4.1 integrator dropdown (Rule #16 F12 closure).
      // The integration method is an explicit simulation input.
      "integrator",
      // J-R7.59 (altitude → atmosphere MSL offset) + J-R7.59.6 (latitude →
      // WGS84 Somigliana pad gravity) — Stage 2.2 launch-site top-level
      // RunRequest fields. Both are server-accepted (schemas.py RunRequest);
      // added to this guard when the launch-site wire work was completed.
      "launch_altitude_m",
      "launch_altitude_hae_m",
      "launch_latitude_deg",
      // GEODETIC_TARGET_ECEF §6 (item 10) — display-only launch longitude that
      // anchors the per-sample geodetic history; serialised for both transports.
      "launch_longitude_deg",
      // F-ENV-1 / J-R-ENV-3 — Earth-rotation apparent accelerations. These
      // flags are server-accepted and default-false; the GNC settings gate
      // forwards the non-default Coriolis choice before the reference run.
      "enable_coriolis_force",
      "enable_centrifugal_force",
      // GEODETIC_TARGET_ECEF §6 (Phase 3) — operator Earth-model selector.
      // "ecef" ⇒ server round-earth path (J2 + Coriolis + centrifugal);
      // null/"flat_ned" ⇒ bit-exact flat-NED. Emitted by serializeRunRequest.
      "integration_frame",
      // J-R7.27 — Stage 2.6 custom surface conditions (temp / pressure /
      // humidity → run atmosphere). Server-accepted (schemas.py RunRequest
      // surface_temperature_c / surface_pressure_hpa / humidity_pct); emitted
      // by buildRunRequestPayload but previously missing from this guard
      // (stale-allowlist drift, Rule #14 / #31 parity).
      "surface_temperature_c",
      "surface_pressure_hpa",
      "humidity_pct",
      // J-ENV-MSIS — Stage 2.6 empirical-atmosphere profile selector +
      // Tier-2 density offset. Server-accepted (schemas.py RunRequest
      // atmosphere_profile_id / atmosphere_density_offset_frac); emitted by
      // buildRunRequestPayload (null / 0 ⇒ legacy ISA, bit-exact). Rule
      // #55 bidirectional wire-drop guard.
      "atmosphere_profile_id",
      "atmosphere_density_offset_frac",
      "navigation_backend",
      "guidance_backend",
      "guidance_per_phase",
      // J-R7.37 — closed guidance program wire surface. Server-accepted
      // as RunRequest.guidance_program and emitted by buildRunRequestPayload
      // as null unless Stage 3.3 provides phase-specific segments.
      "guidance_program",
      "control_backend",
      // J-FRG (Fused Reserve GNC) — GNC execution mode (separated default |
      // fused_reserve merged core). Emitted on every call (default 'separated').
      "gnc_mode",
      // J-FRG inline params — operator-authored FRG gains/terminal/boost.
      // Emitted on every call (null unless fused-reserve with authored gains).
      "frg_params",
      "target_profile",
      "allocation_backend",
      "guidance_params",
      "control_params",
      "navigation_params",
      "allocation_params",
      "sensors",
      "enable_high_mach_corrections",
      "high_mach_cone_half_angle_deg",
      "enable_ablation",
      "ablation_material",
      "tps_thickness_mm",
      "nose_radius_m",
      "stabilization_mode",
      "initial_spin_rate_rad_s",
      "spin_body_diameter_m",
      "spin_magnus_coefficient",
      "spin_rolling_damping_coefficient",
      "vehicle_family",
      // J-R7.31.23 — Rule #16 secondary closure (silent single-stage downgrade).
      "vehicle_mission_class",
      // Pre-existing allow-list drift (server-accepted, schemas.py RunRequest):
      // emitted by buildRunRequestPayload + RunRequest.mission_type since an
      // earlier session but never added to this guard.
      "mission_type",
      "wind_profile",
      "g_load_max",
      // J-PIPELINE.E2E.13.2 — scheduler guidance-rate equivalence. The
      // wizard forwards the effective 5-rate block so sim cadence matches
      // the params-backed board cadence under the same operator choice.
      "scheduler_rates",
      // PRE-EXISTING ALLOWLIST DRIFT (fixed incidentally during GEODETIC §6):
      // gain_schedule_enabled is declared in RunRequest + emitted by
      // serializeRunRequest (sim.ts) but was never added to this guard — the
      // same step-3 omission this test was written to catch (Rule #55). Added
      // here so the bidirectional set check is green.
      "gain_schedule_enabled",
      "gain_schedule_artifact_id",
      "gain_schedule_jpid_sha256",
      // Stage 2.7 structural-envelope (max-Q) + geofence evaluations
      // accepted by schemas.py RunRequest.
      "max_q_pa",
      "geofence_max_range_m",
      "geofence_max_altitude_m",
      "geofence_lateral_bound_m",
      "aero_override",
      "aero_table_overrides",
      "aero_damping_units",
      "reference_diameter_m",
      "reference_area_m2",
      "ca_angle_policy",
      "ca_multiplier",
      "sideslip_angle_policy",
      // J-MC.15-PHASE16-K — CN + CM multipliers (Phase 16 K Tier-1).
      "cn_multiplier",
      "cm_multiplier",
      // J-MC.AERO.TIER2 — Tier-2 aero multipliers (Phase 16 K Tier-2).
      "cy_multiplier",
      "clp_multiplier",
      "cnr_multiplier",
      "cn_delta_multiplier",
      "cm_delta_multiplier",
      "cp_shift_m",
      "magnus_multiplier",
      "base_drag_multiplier",
      "compressibility_multiplier",
      "fin_effectiveness_multiplier",
      "propulsion_override",
      // J-ATH (declared 2026-06-02) + J-R7.RULE55.1 (wired 2026-06-04) —
      // speed-hold autothrottle. F55 founding instance.
      "autothrottle",
      "stages_override",
      "stage_mass_semantics",
      "geometry_override",
      "mass_override",
      // WING_LIFTING_SURFACE_MODELING_PLAN.md — Page 1.2 fixed lifting surface.
      "wing_override",
      "seeker_override",
      "target_pose",
      "target_geodetic",
      // J-R7.46 — Zarchan Ch.4 #2: realistic homing-loop LOS-rate noise.
      "seeker_los_noise",
      "rcs_override",
      // J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC).
      "actuator_override",
      // J-CWE Phase 5 — IMU calibration coefficients auto-wired from
      // useHardwareStore by useSimStore.runSim. Default null = identity.
      "calibration_override",
      // J-R7.34.5 — Sandbox Mode opt-in strict-physics gate.
      "strict_physics_check",
      // MAJOR-4 — intercept-accuracy acceptance threshold.
      "success_radius_m",
      // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint + time-on-target gates.
      "target_radius_m",
      "success_tof_s",
      // R7.PAGE29-REACH — Stage 2.8 terminal-speed success gate.
      "min_terminal_velocity_mps",
      // J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding). Both
      // draft-version fields are emitted on every call (helper defaults
      // them to `null` when the caller omits) so the snapshot's
      // `request_hash` is stable. Pre-existing allow-list drift caught
      // by J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) when adding
      // `vehicle_id` made the test trip on this older oversight.
      "vehicle_draft_version",
      "mission_draft_version",
      // J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75
      // (Wizard-Store ⟷ Backend-Record Identity Synchronization).
      // The signed vehicle id the run is for; `null` on the legacy
      // preset+overrides path (sandbox runs).
      "vehicle_id",
      // J-FAULT.2.x (Phase 2 actuator faults) + J-FAULT.3.x (Phase
      // 3 engine faults) — fault holders forwarded by buildRunRequest
      // Payload. Pre-existing wire fields whose absence from this
      // allow-list was earlier drift caught + closed by J-FAULT.5.
      "actuator_faults",
      "engine_faults",
      // J-FAULT.3.4 (Phase 3 C.6) — Pogo permanent physics. Sibling of
      // recontact_fault + plume_impingement_fault + tumble_fault (no
      // holder, lives on RunRequest directly).
      "pogo_fault",
      // J-FAULT.7/8/9/10 — later fault holders are also RunRequest fields
      // and buildRunRequestPayload emits null for bit-exact baseline runs.
      "comms_fault",
      "power_fault",
      "fcs_fault",
      "environment_fault",
      // J-FAULT.4.1/4.2/4.3 (Phase 4 D.1-D.3) — permanent post-
      // separation physics. Each lives on RunRequest directly (no
      // holder) because the model is singleton, not a manager.
      "recontact_fault",
      "plume_impingement_fault",
      "tumble_fault",
      // J-FAULT.5 (Phase 5 D.4-D.7, 2026-06-07) — separation fault
      // injection holder. Bundles asymmetric / boltFailure /
      // fairingFailure / dropTankFailure (the 4 transient injectors).
      "separation_fault",
    ]);
    const body = buildRunRequestPayload({});
    const bodyKeys = new Set(Object.keys(body));

    // FORWARD direction (pre-Rule #55): no unexpected keys (would trip
    // Pydantic `extra='forbid'` 422).
    for (const k of bodyKeys) {
      expect(
        wireKeys.has(k),
        `unexpected key '${k}' on wire — Pydantic extra='forbid' would 422`,
      ).toBe(true);
    }

    // BACKWARD direction (Rule #55, J-R7.RULE55.1): no silent drops
    // (every declared wire field must be emitted by the helper).
    for (const k of wireKeys) {
      expect(
        bodyKeys.has(k),
        `Rule #55 silent wire-drop: '${k}' is in wireKeys but missing from buildRunRequestPayload() output. ` +
          `If intentionally omitted, declare it in docs/system/WIRE_HELPER_REGISTRY.yaml::missing_fields.`,
      ).toBe(true);
    }
  });

  it("classifies sensor-only and top-level faults as gnc_robustness with matching provenance", () => {
    const sensor = buildRunRequestPayload({
      launch_pitch_deg: 33,
      sensors: {
        faults: {
          gyroStuck: { tStartS: 1, axis: "x" },
        },
      } as never,
    });
    expect(sensor.run_purpose).toBe("gnc_robustness");
    expect(sensor.design_case).toMatchObject({ launch_pitch_deg: 33 });

    const comms = buildRunRequestPayload({
      comms_fault: {
        canBusDrop: { tStartS: 1, tEndS: 2, busId: 0 },
      } as never,
    });
    expect(comms.run_purpose).toBe("gnc_robustness");
    expect(comms.design_case).toMatchObject({ launch_pitch_deg: 90 });
  });

  it("forwards the canonical Pogo and IMU bias-walk field names", () => {
    const body = buildRunRequestPayload({
      pogo_fault: {
        tOnsetS: 4,
        frequencyHz: 15,
        amplitudeFraction: 0.05,
        dampingRatio: 0.1,
      },
      sensors: {
        faults: {
          imuBiasWalk: {
            tStartS: 1,
            gyroDriftXRadSPerS: 0.001,
            gyroDriftYRadSPerS: 0,
            gyroDriftZRadSPerS: 0,
            accelDriftXMps2PerS: 0,
            accelDriftYMps2PerS: 0,
            accelDriftZMps2PerS: 0,
          },
        },
      } as never,
    });
    expect(body.pogo_fault).toMatchObject({
      tOnsetS: 4,
      amplitudeFraction: 0.05,
    });
    expect((body.sensors as any).faults.imuBiasWalk).toHaveProperty(
      "gyroDriftXRadSPerS",
    );
  });

  it("forwards autothrottle when set (J-ATH + J-R7.RULE55.1 F55 founding closure)", async () => {
    // F55 founding instance regression guard. Pre-J-R7.RULE55.1 the
    // helper's explicit enumeration omitted `autothrottle` even though
    // the field was declared on `RunRequest`, populated by
    // `useSimStore::startMockRun`, and consumed by the C++
    // ClosedLoopRunner — so the wizard's Stage 3.3 speed-hold panel
    // looked alive but the throttle never modulated. This test pins
    // the round-trip end-to-end via `vi.spyOn(api, 'post')` so the
    // failure mode is impossible to re-introduce without going
    // through the gate machinery.
    //
    // @req SR-RULE55-001 Rule #55 Rule #14 Rule #16
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _emptyRunResponse() } as never);

    await runSim({
      autothrottle: {
        enabled: true,
        target_mach: 0.85,
        kp: 0.5,
        ki: 0.1,
        throttle_min: 0.1,
        throttle_max: 0.9,
        deadband_mach: 0.02,
      },
    });

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body, "POST /runs body must contain autothrottle").toHaveProperty(
      "autothrottle",
    );
    expect(body.autothrottle).toEqual({
      enabled: true,
      target_mach: 0.85,
      kp: 0.5,
      ki: 0.1,
      throttle_min: 0.1,
      throttle_max: 0.9,
      deadband_mach: 0.02,
    });
  });

  it("defaults autothrottle to null when unspecified (bit-exact legacy)", () => {
    // Rule #20 — bit-exact backward compat. A caller that does not
    // opt into the speed-hold autothrottle must produce a POST body
    // with `autothrottle: null`, which the Pydantic
    // `AutothrottleParams = None` default consumes verbatim and the
    // C++ runner treats as "engine at the simulator default throttle".
    const body = buildRunRequestPayload({});
    expect(body.autothrottle).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// missLosFidelity — Rule #36 (output provenance, KPI granularity) helper.
//
// Derives the LOS-rate fidelity tag for the miss KPI from the run's advisory
// list. The backend (`_warnings.collect_seeker_los_warnings`) is the single
// source of truth for whether the homing loop ran on an idealized noise-free
// LOS rate (Zarchan Ch.7); this helper just reads its `rule-16-seeker-los-ideal`
// signal so the store can tag the optimistic miss number.
// ---------------------------------------------------------------------------
describe("missLosFidelity — Zarchan Ch.7 idealized-LOS provenance", () => {
  const warn = (rule: string): RunWarning => ({
    rule,
    severity: "info",
    message: `${rule} message`,
    details: {},
  });

  it('tags "idealized (optimistic)" when the ideal-LOS rule is present', () => {
    expect(missLosFidelity([warn(SEEKER_LOS_IDEAL_RULE)])).toBe(
      "idealized (optimistic)",
    );
  });

  it("finds the ideal-LOS rule among other advisories", () => {
    const warnings = [
      warn("rule-18"),
      warn(SEEKER_LOS_IDEAL_RULE),
      warn("rule-32"),
    ];
    expect(missLosFidelity(warnings)).toBe("idealized (optimistic)");
  });

  it("returns null when no advisory is the ideal-LOS rule (realistic seeker)", () => {
    expect(missLosFidelity([warn("rule-16-seeker-los-no-effect")])).toBeNull();
  });

  it("returns null for an empty / null / undefined advisory list", () => {
    expect(missLosFidelity([])).toBeNull();
    expect(missLosFidelity(null)).toBeNull();
    expect(missLosFidelity(undefined)).toBeNull();
  });

  it("is pure — same input yields the same output (Rule #20)", () => {
    const warnings = [warn(SEEKER_LOS_IDEAL_RULE)];
    expect(missLosFidelity(warnings)).toBe(missLosFidelity(warnings));
  });
});

// ---------------------------------------------------------------------------
// missManeuverFidelity — Rule #36 companion to missLosFidelity, INDEPENDENT.
//
// Flags the optimistic miss when Augmented PN compensated a maneuvering target
// with the TRUE target acceleration (backend `rule-16-apn-truth-target-accel`,
// Zarchan Ch.7) because the three-state estimator was off.
// ---------------------------------------------------------------------------
describe("missManeuverFidelity — Zarchan Ch.7 truth-target-accel provenance", () => {
  const warn = (rule: string): RunWarning => ({
    rule,
    severity: "info",
    message: `${rule} message`,
    details: {},
  });

  it('tags "truth (optimistic)" when the APN truth-accel rule is present', () => {
    expect(missManeuverFidelity([warn(APN_TRUTH_ACCEL_RULE)])).toBe(
      "truth (optimistic)",
    );
  });

  it("returns null when no advisory is the truth-accel rule", () => {
    expect(missManeuverFidelity([warn(SEEKER_LOS_IDEAL_RULE)])).toBeNull();
  });

  it("returns null for an empty / null / undefined advisory list", () => {
    expect(missManeuverFidelity([])).toBeNull();
    expect(missManeuverFidelity(null)).toBeNull();
    expect(missManeuverFidelity(undefined)).toBeNull();
  });

  it("is independent of the LOS-rate caveat (both can co-exist)", () => {
    const both = [warn(SEEKER_LOS_IDEAL_RULE), warn(APN_TRUTH_ACCEL_RULE)];
    expect(missLosFidelity(both)).toBe("idealized (optimistic)");
    expect(missManeuverFidelity(both)).toBe("truth (optimistic)");
  });
});
