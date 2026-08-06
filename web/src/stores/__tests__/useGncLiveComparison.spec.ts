// SPDX-License-Identifier: Apache-2.0
// web/src/stores/__tests__/useGncLiveComparison.spec.ts
//
// Slice 1.A test suite — exercises the engine layer of the GNC Live
// Comparison Lab (J-GNC-LIVE-LAB.1.A) without touching the UI. Covers:
//
//   1. Initial state — every ref starts at the documented idle value.
//   2. runReference happy path — POSTs passthrough × 3 + stop on
//      ground + sets label / referenceKey / trajectory.
//   3. runReference honours `preset` from vehicle.draft.cloneSource.
//   4. runReference fail-loud (Rule #36) — error set + trajectory
//      cleared + label reset.
//   5. runReference cancellation (Rule #73) — second call invalidates
//      a still-in-flight first call.
//   6. runReference skipped when source = telemetry (immutable).
//   7. runCurrent happy path — POSTs the override request verbatim.
//   8. runCurrent cancellation (Rule #73).
//   9. scheduleRunCurrent debounce — rapid calls collapse to one.
//  10. loadReferenceFromTelemetry — sets source + label + skips
//      subsequent runReference calls (Rule #36 immutability).
//  11. buildReferenceRequest — exact shape verification (passthrough ×
//      3 + truth nav + stop_on_ground_impact + preset).
//  12. referenceKeyDerived — changes when vehicle.serverVersion bumps.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { nextTick } from "vue";

import { useGncLiveComparison } from "../useGncLiveComparison";
import { useGncStore } from "../useGncStore";
import { useVehicleStore } from "../useVehicleStore";
import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
import * as simApi from "@/api/sim";
import type { TelemetryDataset } from "@/lib/mock-telemetry";
import {
  DEFAULT_SENSOR_NOISE_MULTIPLIERS,
  DEFAULT_SENSOR_PER_PHASE,
} from "@/types/gnc";

// Tiny TelemetryDataset stub. `mapRunResponse` will be spied + replaced,
// so the shape only needs to satisfy the test assertions.
const STUB_DATASET = (apogee = 1234): TelemetryDataset => ({
  samples: [],
  meta: {
    apogee_m: apogee,
    max_q_pa: 0,
    maxG: 0,
    flight_time_s: 0,
    impact_alt_m: 0,
    history_min_dt: 0.05,
    final_speed_m_s: null,
    success_terminal_speed: null,
    missDistanceM: null,
    final_target_pose: null,
  } as unknown as TelemetryDataset["meta"],
});

const STUB_RUN_RESPONSE = (): simApi.RunResponse =>
  ({
    preset: "stub",
    duration: 60,
    steps: 1200,
    final_time: 60,
    max_altitude: 100,
    flight_phase_final: 0,
    history: [],
  }) as unknown as simApi.RunResponse;

beforeEach(() => {
  setActivePinia(createPinia());
  vi.restoreAllMocks();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("useGncLiveComparison — initial state", () => {
  it("starts every ref at the documented idle value", () => {
    const store = useGncLiveComparison();
    expect(store.referenceTrajectory).toBeNull();
    expect(store.currentTrajectory).toBeNull();
    expect(store.referenceExportIdentity).toBeNull();
    expect(store.currentExportIdentity).toBeNull();
    expect(store.referenceSource).toBe("sim_naked");
    // J-GNC-REF-LABEL — the idle sentinel must be FALSY. It used to be the
    // literal "—", which is truthy, so every `referenceLabel || t(…)` fallback
    // in the component tree was dead code and the translated "No baseline yet"
    // string was unreachable; the UI showed a bare dangling dash instead.
    expect(store.referenceLabel).toBe("");
    expect(store.referenceKey).toBe("");
    expect(store.runningReference).toBe(false);
    expect(store.runningCurrent).toBe(false);
    expect(store.referenceError).toBeNull();
    expect(store.currentError).toBeNull();
    expect(store.missionReference).toBeNull();
    expect(store.missionReferenceLoading).toBe(false);
    expect(store.missionReferenceError).toBeNull();
    expect(store.autoRunCurrent).toBe(true);
    expect(store.pendingCurrentRun).toBe(false);
    expect(store.currentRunLifecycleEvents).toEqual([]);
  });

  it("restores Auto as the default for every Live-Lab visit", () => {
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    expect(store.autoRunCurrent).toBe(false);

    store.restoreDefaultRunMode();

    expect(store.autoRunCurrent).toBe(true);
  });

  it("J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — settings pre-filled with server defaults, gate unconfirmed, warnings empty", () => {
    const store = useGncLiveComparison();
    expect(store.simSettingsConfirmed).toBe(false);
    expect(store.simSettings).toEqual({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 60,
      earthRotationMode: "full",
      roundEarthGravityModel: "firing_frame_j2",
    });
    expect(store.referenceWarnings).toEqual([]);
    expect(store.currentWarnings).toEqual([]);
  });

  it("runs the current design without the removed reference-contract gate", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    await store.runCurrent({ preset: "qabthah1" });

    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(store.pendingCurrentRun).toBe(false);
    expect(store.currentTrajectory).toEqual(STUB_DATASET());
    expect(store.currentError).toBeNull();
  });
});

describe("useGncLiveComparison — sim settings gate (J-GNC-LIVE-LAB.SIM-SETTINGS-GATE)", () => {
  it("confirmSimSettings persists the choice + flips the confirmed flag", () => {
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.005,
      durationS: 240,
      earthRotationMode: "coriolis",
      roundEarthGravityModel: "firing_frame_j2",
    });
    expect(store.simSettingsConfirmed).toBe(true);
    expect(store.simSettings).toEqual({
      integrator: "rk4",
      dtS: 0.005,
      durationS: 240,
      earthRotationMode: "coriolis",
      roundEarthGravityModel: "firing_frame_j2",
    });
  });

  it("J-CAT-SIM-SEED — seeds timing but ignores catalog integrator policy", () => {
    const store = useGncLiveComparison();
    // Qabthah1 catalog: end_time_s=55 (flight ≈33.6s would truncate at the
    // pre-J-CAT-SIM-SEED.2 default 30s), dt_s=0.01. A legacy integrator
    // key is deliberately ignored because numerical method is system/operator
    // policy, not rocket-catalog physics. The
    // J-CAT-SIM-SEED.2 default is 60s (≥ catalog 55) — the seed keeps the
    // longer default and never truncates DOWN silently.
    store.seedSimSettingsFromConfig({
      dt_s: 0.01,
      end_time_s: 55.0,
      integrator: "rk4",
    });
    expect(store.simSettingsConfirmed).toBe(false); // seeding doesn't confirm
    expect(store.simSettings.durationS).toBe(60); // Math.max(55, 60)
    expect(store.simSettings.dtS).toBe(0.01);
    expect(store.simSettings.integrator).toBe("rk4");
  });

  it("J-CAT-SIM-SEED.2 — catalog longer than default raises durationS to catalog value", () => {
    // A catalog whose end_time_s exceeds the 60 s default (e.g. long-cruise
    // families) must raise durationS to the catalog value — never truncate
    // silently. Gate stays unconfirmed on a fresh store (no operator choice
    // yet), so no re-open is triggered.
    const store = useGncLiveComparison();
    store.seedSimSettingsFromConfig({ end_time_s: 90.0 });
    expect(store.simSettings.durationS).toBe(90);
    expect(store.simSettingsConfirmed).toBe(false);
  });

  it("J-CAT-SIM-SEED — does NOT override the operator's confirmed settings", () => {
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.005,
      durationS: 120,
      earthRotationMode: "off",
    });
    store.seedSimSettingsFromConfig({ end_time_s: 55.0 }); // must be a no-op
    expect(store.simSettings.durationS).toBe(120);
  });

  it("catalog hydration never replaces a shorter confirmed duration", () => {
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 5.9,
      earthRotationMode: "off",
    });
    expect(store.simSettingsConfirmed).toBe(true);
    store.seedSimSettingsFromConfig({ end_time_s: 55.0 });
    expect(store.simSettings.durationS).toBe(5.9);
    expect(store.simSettingsConfirmed).toBe(true);
  });

  it("Raj's 500 second recommendation does not replace a 60 second confirmation", () => {
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 60,
      earthRotationMode: "full",
    });

    store.seedSimSettingsFromConfig({
      dt_s: 0.01,
      end_time_s: 500.0,
      history_min_dt: 0.05,
    });

    expect(store.simSettings.durationS).toBe(60);
    expect(store.simSettings.dtS).toBe(0.01);
    expect(store.simSettingsConfirmed).toBe(true);
  });

  it("J-CAT-SIM-SEED.2 — catalog SHORTER than confirmed keeps the operator's longer choice", () => {
    // A 240 s confirmed override wins against a 55 s catalog: operator
    // chose to integrate longer than the catalog needs, never truncate
    // down silently. Also confirms the gate stays confirmed (no
    // unnecessary re-open).
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 240,
      earthRotationMode: "off",
    });
    store.seedSimSettingsFromConfig({ end_time_s: 55.0 });
    expect(store.simSettings.durationS).toBe(240);
    expect(store.simSettingsConfirmed).toBe(true);
  });

  it("J-CAT-SIM-SEED — null/absent config is a no-op (keeps defaults)", () => {
    const store = useGncLiveComparison();
    store.seedSimSettingsFromConfig(null);
    expect(store.simSettings.durationS).toBe(60);
  });

  it("sanitises a non-positive dt / duration + unknown integrator back to defaults (Rule #13)", () => {
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "bogus" as never,
      dtS: 0,
      durationS: Number.NaN,
      earthRotationMode: "bogus" as never,
    });
    expect(store.simSettings).toEqual({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 60,
      earthRotationMode: "full",
      roundEarthGravityModel: "firing_frame_j2",
    });
  });

  it("Fajwa #2/#3 + F-ENV-1 — confirmed settings reach the reference RunRequest", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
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
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.005,
      durationS: 8,
      earthRotationMode: "coriolis",
    });

    await store.runReference();

    const req = runSimSpy.mock.calls[0]![0]!;
    expect(req.dt).toBe(0.005);
    expect(req.duration).toBe(8);
    expect(req.enable_coriolis_force).toBe(true);
    expect(req.enable_centrifugal_force).toBe(false);
    expect(req.integrator).toBe("rk4");
  });

  it("derives full Coriolis + centrifugal for an ECEF reference despite stale off storage", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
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
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 60,
      earthRotationMode: "off",
    });

    await store.runReference();

    const req = runSimSpy.mock.calls[0]![0]!;
    expect(req.integration_frame).toBe("ecef");
    expect(req.enable_coriolis_force).toBe(true);
    expect(req.enable_centrifugal_force).toBe(true);
  });

  it("J-GNC-LIVE-LAB.SIM-SETTINGS-CURRENT-REBUILD — confirming settings rebuilds the pending current request", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    store.wireWatchers(
      () =>
        ({
          preset: "qabthah1",
          duration: store.simSettings.durationS,
          dt: store.simSettings.dtS,
          integrator: store.simSettings.integrator,
        }) satisfies simApi.RunRequest,
    );

    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 10,
      earthRotationMode: "off",
    });
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 55,
      earthRotationMode: "off",
    });

    await store.runPendingCurrent();

    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(runSimSpy.mock.calls[0]![0]!.duration).toBe(55);
  });

  it("Rule #70/#81 — waits for persistence then rebuilds the visible GNC request before POST", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);

    let lawId = "pn-biased";
    let transitionS = 15;
    let pnGain = 2.7;
    let releasePreparation!: () => void;
    const preparationStarted = new Promise<void>((resolve) => {
      releasePreparation = resolve;
    });
    let releaseDrain!: () => void;
    const drain = new Promise<void>((resolve) => {
      releaseDrain = resolve;
    });
    const prepareCurrentRun = vi.fn(async () => {
      releasePreparation();
      await drain;
    });
    const builder = (): simApi.RunRequest => ({
      preset: "Qabthah1",
      guidance_program: [
        {
          law_id: lawId,
          guard: "time_since_start",
          guard_value: transitionS,
        },
      ],
      guidance_params: { pn_gain: pnGain },
    });
    store.wireWatchers(builder, 1000, prepareCurrentRun);
    await nextTick();

    const run = store.runPendingCurrent();
    await preparationStarted;
    expect(runSimSpy).not.toHaveBeenCalled();

    // Reproduce the real race: the UI changes while the server PATCH drain is
    // still in flight. The POST must be assembled after the drain, not from
    // the old request retained when the operator clicked Run.
    lawId = "pn";
    transitionS = 4;
    pnGain = 5;
    releaseDrain();
    await run;

    expect(prepareCurrentRun).toHaveBeenCalledTimes(1);
    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(runSimSpy.mock.calls[0]![0]).toMatchObject({
      guidance_program: [
        { law_id: "pn", guard: "time_since_start", guard_value: 4 },
      ],
      guidance_params: { pn_gain: 5 },
    });
  });

  it("Rule #70/#81 — fails closed when the pending GNC save cannot drain", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    store.wireWatchers(
      () => ({ preset: "Qabthah1", guidance_backend: "pn" }),
      1000,
      async () => {
        throw new Error("PATCH 409 conflict");
      },
    );
    await nextTick();

    await store.runPendingCurrent();

    expect(runSimSpy).not.toHaveBeenCalled();
    expect(store.currentError?.message).toContain("Run blocked");
    expect(store.currentError?.message).toContain("PATCH 409 conflict");
  });

  it("J-GNC-LIVE-LAB.SIM-SETTINGS-CURRENT-REBUILD — reopening settings cancels a stale queued auto run", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    store.wireWatchers(
      () =>
        ({
          preset: "qabthah1",
          duration: store.simSettings.durationS,
        }) satisfies simApi.RunRequest,
    );

    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 10,
      earthRotationMode: "off",
    });
    store.reopenSimSettings();
    await vi.advanceTimersByTimeAsync(1500);

    expect(runSimSpy).not.toHaveBeenCalled();
    expect(store.pendingCurrentRun).toBe(false);
  });

  it("J-GNC-LIVE-LAB.TEARDOWN-RACE — cancelInFlight drops a run that resolves after unmount", async () => {
    let resolveRun!: (r: simApi.RunResponse) => void;
    vi.spyOn(simApi, "runSim").mockReturnValue(
      new Promise<simApi.RunResponse>((res) => {
        resolveRun = res;
      }),
    );
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    const p = store.runReference(); // in-flight, not yet resolved
    expect(store.runningReference).toBe(true);

    store.cancelInFlight(); // simulate navigating away from Stage 3
    expect(store.runningReference).toBe(false);

    resolveRun(STUB_RUN_RESPONSE()); // late resolve, AFTER teardown
    await p;

    // The stale result is dropped — no trajectory write means no reactive
    // re-render of the torn-down component (no parentNode-null crash).
    expect(store.referenceTrajectory).toBeNull();
  });

  it("buildReferenceRequest exposes the confirmed settings to callers", () => {
    const store = useGncLiveComparison();
    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.02,
      durationS: 8,
      earthRotationMode: "off",
    });
    const req = store.buildReferenceRequest();
    expect(req.dt).toBe(0.02);
    expect(req.duration).toBe(8);
    expect(req.integrator).toBe("rk4");
  });
});

describe("useGncLiveComparison — run warnings (Fajwa #1, Rule #13)", () => {
  it("runReference surfaces RunResponse.warnings[] instead of dropping them", async () => {
    const warnings: simApi.RunWarning[] = [
      {
        rule: "rule-32",
        severity: "warn",
        message: "dt may be too coarse",
        details: null,
      } as never,
    ];
    vi.spyOn(simApi, "runSim").mockResolvedValue({
      ...STUB_RUN_RESPONSE(),
      warnings,
    } as unknown as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    await store.runReference();

    expect(store.referenceWarnings).toEqual(warnings);
  });

  it("runReference DROPS rule-98 GNC-divergence (tautological on the naked baseline) but keeps other advisories", async () => {
    // J-GNC-LIVE-LAB.NAKED-REF-DIVERGENCE-NOISE — the naked reference is
    // passthrough × 3 BY CONSTRUCTION, so it always diverges from the
    // catalog's recommended stack. That advisory is noise on the baseline
    // (the operator's actual design still surfaces it via currentWarnings).
    const keep: simApi.RunWarning = {
      rule: "rule-32",
      severity: "warn",
      message: "dt may be too coarse",
      details: null,
    } as never;
    const drop: simApi.RunWarning = {
      rule: "rule-98-recommended-gnc-divergence",
      severity: "warn",
      message: "GNC navigation diverges from catalog recommendation",
      details: null,
    } as never;
    vi.spyOn(simApi, "runSim").mockResolvedValue({
      ...STUB_RUN_RESPONSE(),
      warnings: [keep, drop],
    } as unknown as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    await store.runReference();

    expect(store.referenceWarnings).toEqual([keep]);
  });

  it("runCurrent surfaces RunResponse.warnings[]", async () => {
    const warnings: simApi.RunWarning[] = [
      {
        rule: "rule-18",
        severity: "info",
        message: "horizon raised",
        details: null,
      } as never,
    ];
    vi.spyOn(simApi, "runSim").mockResolvedValue({
      ...STUB_RUN_RESPONSE(),
      warnings,
    } as unknown as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    await store.runCurrent({} satisfies simApi.RunRequest);

    expect(store.currentWarnings).toEqual(warnings);
  });

  it("clears stale warnings when a run rejects (Rule #36)", async () => {
    vi.spyOn(simApi, "runSim").mockRejectedValue(new Error("boom"));
    const store = useGncLiveComparison();
    store.referenceWarnings = [
      {
        rule: "rule-32",
        severity: "warn",
        message: "old",
        details: null,
      } as never,
    ];

    await store.runReference();

    expect(store.referenceWarnings).toEqual([]);
  });
});

describe("useGncLiveComparison.runReference — happy path", () => {
  it("POSTs a native open-loop baseline and sets the trajectory + label", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    const mapSpy = vi
      .spyOn(simApi, "mapRunResponse")
      .mockReturnValue(STUB_DATASET(8888));

    const store = useGncLiveComparison();
    await store.runReference();

    expect(runSimSpy).toHaveBeenCalledTimes(1);
    const req = runSimSpy.mock.calls[0]![0]!;
    expect(req.navigation_backend).toBeUndefined();
    expect(req.guidance_backend).toBeUndefined();
    expect(req.control_backend).toBeUndefined();
    expect(req.allocation_backend).toBeUndefined();
    expect(req.stop_on_ground_impact).toBe(true);
    expect(req.history_min_dt).toBe(0.5);
    expect(runSimSpy.mock.calls[0]![1]).toEqual(
      expect.objectContaining({
        signal: expect.anything(),
        operationGroup: expect.stringMatching(/^gnc-live-lab-/),
        responseProfile: "trajectory",
      }),
    );

    expect(mapSpy).toHaveBeenCalledTimes(1);
    expect(store.referenceTrajectory).not.toBeNull();
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(8888);
    expect(store.referenceLabel).toBe("خط أساس تشخيصي — محاكاة بلا تحكّم");
    expect(store.referenceError).toBeNull();
    expect(store.runningReference).toBe(false);
    expect(store.referenceExportIdentity).toEqual({
      source_kind: "simulation",
      preset: "stub",
      run_snapshot: null,
    });
  });

  it("forwards vehicle.draft.cloneSource as preset", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());

    const vehicle = useVehicleStore();
    // Hard-set draft.cloneSource directly; we're only testing the
    // engine's read path, not the vehicle store's setters.
    vehicle.draft.cloneSource = "qabthah1";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "qabthah1",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    const store = useGncLiveComparison();
    await store.runReference();

    expect(runSimSpy.mock.calls[0]![0]!.preset).toBe("qabthah1");
  });
});

describe("useGncLiveComparison.runReference — fail-loud (Rule #36)", () => {
  it("clears the trajectory + sets error + resets label on a runSim rejection", async () => {
    vi.spyOn(simApi, "runSim").mockRejectedValue(new Error("simulated 503"));
    const store = useGncLiveComparison();
    // Pre-seed a stale trajectory so we can confirm it gets cleared.
    store.referenceTrajectory = STUB_DATASET(9999);
    store.referenceLabel = "stale";

    await store.runReference();

    expect(store.referenceError).toBeInstanceOf(Error);
    expect(store.referenceError?.message).toBe("simulated 503");
    expect(store.referenceTrajectory).toBeNull();
    expect(store.referenceExportIdentity).toBeNull();
    expect(store.referenceLabel).toBe("");
    expect(store.runningReference).toBe(false);
  });
});

describe("useGncLiveComparison.runReference — cancellation (Rule #73)", () => {
  it("a newer call invalidates the result of an earlier in-flight call", async () => {
    // Tag each response by `max_altitude` so the order in which the
    // mocks resolve doesn't decide which dataset wins. The mapper
    // reads the tag and emits a dataset whose `apogee_m` matches the
    // origin run — proving the cancellation token discards the right
    // result.
    let resolveFirst!: (r: simApi.RunResponse) => void;
    const firstPromise = new Promise<simApi.RunResponse>((res) => {
      resolveFirst = res;
    });
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockImplementationOnce(() => firstPromise)
      .mockResolvedValueOnce({
        ...STUB_RUN_RESPONSE(),
        preset: "winning-reference",
        max_altitude: 222,
      } as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockImplementation((resp) =>
      STUB_DATASET(resp.max_altitude),
    );

    const store = useGncLiveComparison();
    const first = store.runReference();
    const second = store.runReference(); // starts before `first` resolves

    await second; // second completes immediately, sets trajectory to 222
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(222);

    // Now resolve the first — its mapped dataset (111) MUST be discarded.
    resolveFirst({
      ...STUB_RUN_RESPONSE(),
      preset: "stale-reference",
      max_altitude: 111,
    } as simApi.RunResponse);
    await first;
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(222); // still 222
    expect(store.referenceExportIdentity?.source_kind).toBe("simulation");
    expect(
      store.referenceExportIdentity && "preset" in store.referenceExportIdentity
        ? store.referenceExportIdentity.preset
        : null,
    ).toBe("winning-reference");
    expect(runSimSpy).toHaveBeenCalledTimes(2);
  });

  it("serializes reference/current work and resumes the cancelled current intent", async () => {
    vi.useFakeTimers();
    let call = 0;
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockImplementation((_request, options) => {
        call += 1;
        if (call === 1) {
          return new Promise((_resolve, reject) => {
            options?.signal?.addEventListener(
              "abort",
              () =>
                reject(
                  Object.assign(new Error("superseded"), {
                    name: "AbortError",
                  }),
                ),
              { once: true },
            );
          });
        }
        return Promise.resolve(STUB_RUN_RESPONSE());
      });
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    const currentRequest = { preset: "resume-me" } satisfies simApi.RunRequest;

    const current = store.runCurrent(currentRequest);
    expect(store.runningCurrent).toBe(true);
    await store.runReference();
    await current;
    await vi.advanceTimersByTimeAsync(350);

    expect(runSimSpy).toHaveBeenCalledTimes(3);
    expect(runSimSpy.mock.calls[0]![0]).toEqual(currentRequest);
    expect(runSimSpy.mock.calls[1]![1]).toEqual(
      expect.objectContaining({ responseProfile: "trajectory" }),
    );
    expect(runSimSpy.mock.calls[2]![0]).toEqual(currentRequest);
    expect(runSimSpy.mock.calls[2]![1]).toEqual(
      expect.objectContaining({ responseProfile: "full" }),
    );
    expect(store.pendingCurrentRun).toBe(false);
  });
});

describe("useGncLiveComparison.runReference — telemetry source is immutable", () => {
  it("skips the runSim call entirely when referenceSource === telemetry", async () => {
    const runSimSpy = vi.spyOn(simApi, "runSim");
    const store = useGncLiveComparison();
    store.loadReferenceFromTelemetry(STUB_DATASET(7777), "recording#42");

    await store.runReference();

    expect(runSimSpy).not.toHaveBeenCalled();
    // The telemetry-loaded reference is untouched.
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(7777);
    expect(store.referenceLabel).toBe("recording#42");
    expect(store.referenceSource).toBe("telemetry");
  });

  it("cannot attach a late simulation identity after telemetry wins", async () => {
    let resolveRun!: (response: simApi.RunResponse) => void;
    vi.spyOn(simApi, "runSim").mockReturnValue(
      new Promise((resolve) => {
        resolveRun = resolve;
      }),
    );
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET(111));
    const store = useGncLiveComparison();
    const run = store.runReference();
    store.loadReferenceFromTelemetry(STUB_DATASET(7777), "recording#winning");
    resolveRun({ ...STUB_RUN_RESPONSE(), preset: "stale-sim" });
    await run;
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(7777);
    expect(store.referenceExportIdentity).toBeNull();
  });
});

describe("useGncLiveComparison.runCurrent", () => {
  it("POSTs the provided request verbatim and sets the trajectory", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET(444));

    const customReq: simApi.RunRequest = {
      preset: "aim9_lite",
      navigation_backend: "ekf15",
      guidance_backend: "proportional-navigation",
      control_backend: "lqr",
      allocation_backend: "pseudo-inverse",
    } satisfies simApi.RunRequest;
    const store = useGncLiveComparison();
    await store.runCurrent(customReq);

    // M6 — runCurrent now passes an AbortSignal as the 2nd arg so a newer
    // run can cancel this one mid-flight. Assert the request reaches the
    // wire verbatim; the signal is an implementation detail we only check
    // for presence.
    expect(runSimSpy).toHaveBeenCalledWith(
      customReq,
      expect.objectContaining({
        signal: expect.anything(),
        operationGroup: expect.stringMatching(/^gnc-live-lab-/),
        responseProfile: "full",
      }),
    );
    expect(store.currentTrajectory?.meta.apogee_m).toBe(444);
    expect(store.currentError).toBeNull();
    expect(store.currentExportIdentity).toEqual({
      source_kind: "simulation",
      preset: "stub",
      run_snapshot: null,
    });
  });

  it("clears trajectory + sets error on rejection (Rule #36)", async () => {
    vi.spyOn(simApi, "runSim").mockRejectedValue(
      new Error("422 invalid GNC combo"),
    );
    const store = useGncLiveComparison();
    store.currentTrajectory = STUB_DATASET(123);

    await store.runCurrent({} satisfies simApi.RunRequest);

    expect(store.currentTrajectory).toBeNull();
    expect(store.currentExportIdentity).toBeNull();
    expect(store.currentError).toBeInstanceOf(Error);
    expect(store.currentError?.message).toContain("422");
  });

  it("REGRESSION (J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE) — unpacks the FastAPI detail envelope from a 422 (Rule #13)", async () => {
    // Pre-fix the catch block stored `e.message` only — the operator saw
    // "Request failed with status code 422" with no clue WHICH field
    // was invalid. Post-fix the shared `formatRunError` helper unpacks
    // `e.response.data.detail` so the actual Pydantic message reaches
    // the lab banner.
    const axiosError = {
      isAxiosError: true,
      name: "AxiosError",
      message: "Request failed with status code 422",
      response: {
        status: 422,
        data: {
          detail:
            "Value error, target_pose must be supplied when seeker_override is set",
        },
      },
    };
    vi.spyOn(simApi, "runSim").mockRejectedValue(axiosError);
    const store = useGncLiveComparison();

    await store.runCurrent({} satisfies simApi.RunRequest);

    expect(store.currentError).toBeInstanceOf(Error);
    // The detail message now reaches the operator.
    expect(store.currentError?.message).toMatch(/target_pose/);
    expect(store.currentError?.message).toMatch(/seeker_override/);
    // The generic shell is NOT what the operator sees (the founding fix).
    expect(store.currentError?.message).not.toBe(
      "Request failed with status code 422",
    );
  });

  it("a newer runCurrent invalidates an in-flight earlier one", async () => {
    // Same identity-tagged-mapper trick as the runReference
    // cancellation test — the dataset is keyed on `max_altitude` so
    // it tracks the originating run regardless of resolution order.
    let resolveFirst!: (r: simApi.RunResponse) => void;
    const firstPromise = new Promise<simApi.RunResponse>((res) => {
      resolveFirst = res;
    });
    vi.spyOn(simApi, "runSim")
      .mockImplementationOnce(() => firstPromise)
      .mockResolvedValueOnce({
        ...STUB_RUN_RESPONSE(),
        preset: "winning-current",
        max_altitude: 200,
      } as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockImplementation((resp) =>
      STUB_DATASET(resp.max_altitude),
    );

    const store = useGncLiveComparison();
    const first = store.runCurrent({} satisfies simApi.RunRequest);
    const second = store.runCurrent({} satisfies simApi.RunRequest);

    await second;
    expect(store.currentTrajectory?.meta.apogee_m).toBe(200);
    resolveFirst({
      ...STUB_RUN_RESPONSE(),
      preset: "stale-current",
      max_altitude: 100,
    } as simApi.RunResponse);
    await first;
    expect(store.currentTrajectory?.meta.apogee_m).toBe(200); // stale dropped
    expect(store.currentExportIdentity?.source_kind).toBe("simulation");
    expect(
      store.currentExportIdentity && "preset" in store.currentExportIdentity
        ? store.currentExportIdentity.preset
        : null,
    ).toBe("winning-current");
  });

  // J-GNC-LIVE-LAB.CHARTS — Rule #17 acceptance forwarding.
  it("forwards RunResponse.acceptance to currentAcceptance ref on success", async () => {
    const acceptance = {
      command_kind: "attitude" as const,
      rise_time_s: 0.45,
      settling_time_s: 1.2,
      overshoot_pct: 12.5,
      steady_state_error_pct: 2.1,
      cross_coupling_pct: 5.0,
      gain_margin_db: 8.2,
      phase_margin_deg: 42.5,
      command_to_motion_lag_ms: 12.0,
    };
    vi.spyOn(simApi, "runSim").mockResolvedValue({
      ...STUB_RUN_RESPONSE(),
      acceptance,
    } as unknown as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET(2000));
    const store = useGncLiveComparison();
    await store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.currentAcceptance).toStrictEqual(acceptance);
  });

  it("stores non-default G/Q sidecars atomically with the winning current result", async () => {
    const gLoad: simApi.GLoadReport = {
      g_load_max_configured: 17.25,
      peak_g_load: 13.75,
      peak_time_s: 4.125,
      violated: false,
    };
    const envelope: simApi.EnvelopeReport = {
      max_q_pa_configured: 43_210,
      peak_q_pa: 41_234,
      geofence_max_range_m_configured: 0,
      peak_range_m: 123,
      geofence_max_altitude_m_configured: 0,
      peak_altitude_m: 456,
      geofence_lateral_bound_m_configured: 0,
      peak_lateral_m: 7,
      violated: true,
      violation_reason: "max_q",
    };
    vi.spyOn(simApi, "runSim").mockResolvedValue({
      ...STUB_RUN_RESPONSE(),
      g_load: gLoad,
      envelope,
    } as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET(2000));

    const store = useGncLiveComparison();
    await store.runCurrent({ preset: "sidecars" } satisfies simApi.RunRequest);

    expect(store.currentTrajectory).not.toBeNull();
    expect(store.currentRunSidecars).toStrictEqual({ gLoad, envelope });
  });

  it("clears G/Q sidecars on semantic invalidation, run start, and error", async () => {
    const store = useGncLiveComparison();
    store.currentRunSidecars = {
      gLoad: {
        g_load_max_configured: 9,
        peak_g_load: 8,
        peak_time_s: 1,
        violated: false,
      },
      envelope: null,
    };
    store.invalidateCurrentResultForInputChange();
    expect(store.currentRunSidecars).toBeNull();

    store.currentRunSidecars = {
      gLoad: null,
      envelope: {
        max_q_pa_configured: 9_000,
        peak_q_pa: 8_000,
        geofence_max_range_m_configured: 0,
        peak_range_m: 0,
        geofence_max_altitude_m_configured: 0,
        peak_altitude_m: 0,
        geofence_lateral_bound_m_configured: 0,
        peak_lateral_m: 0,
        violated: false,
        violation_reason: "",
      },
    };
    vi.spyOn(simApi, "runSim").mockRejectedValue(new Error("503 backend down"));
    const pending = store.runCurrent({
      preset: "error",
    } satisfies simApi.RunRequest);
    expect(store.currentRunSidecars).toBeNull();
    await pending;
    expect(store.currentRunSidecars).toBeNull();
    expect(store.currentTrajectory).toBeNull();
  });

  it("clears the exact current response synchronously when active inputs change", () => {
    const store = useGncLiveComparison();
    store.currentRunResponse = {
      ...STUB_RUN_RESPONSE(),
      seeker: {
        kind: "IR",
        measurements_total: 10,
        locked_ticks: 7,
        lock_acquired_time_s: 1,
        lock_lost_time_s: 4.5,
        lock_duration_s: 3.5,
        max_range_during_lock_m: 4_000,
        min_range_during_lock_m: 800,
        peak_snr_db: 18,
        final_snr_db: 7,
        final_los_rate_dps_norm: 0.2,
        lost_of_lock_count: 1,
        primary_fail_reason: "SnrTooLow",
        target_position_ned: [1_000, 0, 0],
        target_velocity_ned: [0, 0, 0],
      },
    } as simApi.RunResponse;

    store.invalidateCurrentResultForInputChange();

    expect(store.currentRunResponse).toBeNull();
  });

  it("never attaches stale sidecars from a superseded run to a new trajectory", async () => {
    let resolveOld!: (response: simApi.RunResponse) => void;
    const oldResponse = new Promise<simApi.RunResponse>((resolve) => {
      resolveOld = resolve;
    });
    vi.spyOn(simApi, "runSim")
      .mockImplementationOnce(() => oldResponse)
      .mockResolvedValueOnce({
        ...STUB_RUN_RESPONSE(),
        max_altitude: 222,
        g_load: {
          g_load_max_configured: 22,
          peak_g_load: 2,
          peak_time_s: 2,
          violated: false,
        },
        envelope: null,
      } as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockImplementation((response) =>
      STUB_DATASET(response.max_altitude),
    );
    const store = useGncLiveComparison();
    const oldRun = store.runCurrent({
      preset: "old",
    } satisfies simApi.RunRequest);
    await store.runCurrent({ preset: "new" } satisfies simApi.RunRequest);
    resolveOld({
      ...STUB_RUN_RESPONSE(),
      max_altitude: 111,
      g_load: {
        g_load_max_configured: 111,
        peak_g_load: 111,
        peak_time_s: 111,
        violated: true,
      },
    } as simApi.RunResponse);
    await oldRun;

    expect(store.currentTrajectory?.meta.apogee_m).toBe(222);
    expect(store.currentRunSidecars?.gLoad?.g_load_max_configured).toBe(22);
  });

  it("leaves currentAcceptance null when RunResponse.acceptance is missing (passthrough run)", async () => {
    vi.spyOn(simApi, "runSim").mockResolvedValue({
      ...STUB_RUN_RESPONSE(),
      // No `acceptance` field — simulates a passthrough/dead-stick run.
    } as unknown as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET(2000));
    const store = useGncLiveComparison();
    await store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.currentAcceptance).toBeNull();
  });

  it("Rule #36 — clears currentAcceptance BEFORE the next run completes (no stale grade)", async () => {
    // Seed a stale grade so we can prove the next run wipes it.
    const store = useGncLiveComparison();
    store.currentAcceptance = {
      command_kind: "attitude",
      rise_time_s: 99,
      settling_time_s: 99,
      overshoot_pct: 99,
      steady_state_error_pct: 99,
      cross_coupling_pct: 99,
      gain_margin_db: 99,
      phase_margin_deg: 99,
      command_to_motion_lag_ms: 99,
    };
    // The new run resolves with NO acceptance (passthrough) — the
    // stale 99s would still be visible without the clear, but
    // runCurrent must null it FIRST so the chart never shows an old
    // grade beside a fresh trajectory.
    vi.spyOn(simApi, "runSim").mockResolvedValue({
      ...STUB_RUN_RESPONSE(),
    } as unknown as simApi.RunResponse);
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET(2000));
    await store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.currentAcceptance).toBeNull();
  });

  it("Rule #36 — clears currentAcceptance on rejection (no grade survives a fail)", async () => {
    const store = useGncLiveComparison();
    store.currentAcceptance = {
      command_kind: "attitude",
      rise_time_s: 0.1,
      settling_time_s: 0.2,
      overshoot_pct: 1,
      steady_state_error_pct: 1,
      cross_coupling_pct: 1,
      gain_margin_db: 10,
      phase_margin_deg: 50,
      command_to_motion_lag_ms: 5,
    };
    vi.spyOn(simApi, "runSim").mockRejectedValue(new Error("503 backend down"));
    await store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.currentAcceptance).toBeNull();
    expect(store.currentTrajectory).toBeNull();
    expect(store.currentError).toBeInstanceOf(Error);
  });
});

describe("useGncLiveComparison.scheduleRunCurrent — debounce", () => {
  it("rapid calls collapse to a single eventual runSim call", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());

    const store = useGncLiveComparison();
    const req: simApi.RunRequest = { preset: "a" } satisfies simApi.RunRequest;

    store.scheduleRunCurrent(req, 100);
    store.scheduleRunCurrent(req, 100); // resets the timer
    store.scheduleRunCurrent(req, 100); // resets again

    // No call yet — the latest timer hasn't elapsed.
    expect(runSimSpy).not.toHaveBeenCalled();

    // Advance past the debounce window.
    await vi.advanceTimersByTimeAsync(150);
    expect(runSimSpy).toHaveBeenCalledTimes(1);
  });

  it("_testCancelPendingDebounce drops a pending scheduled call", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());

    const store = useGncLiveComparison();
    store.scheduleRunCurrent({} satisfies simApi.RunRequest, 100);
    store._testCancelPendingDebounce();
    await vi.advanceTimersByTimeAsync(200);

    expect(runSimSpy).not.toHaveBeenCalled();
  });
});

describe("useGncLiveComparison — manual current-run mode", () => {
  it("queueCurrentRun preserves the original auto behavior by default", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    const req: simApi.RunRequest = {
      preset: "auto",
    } satisfies simApi.RunRequest;

    store.queueCurrentRun(req, 100);

    expect(store.pendingCurrentRun).toBe(true);
    expect(runSimSpy).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(150);
    expect(runSimSpy).toHaveBeenCalledWith(
      req,
      expect.objectContaining({ signal: expect.anything() }),
    );
    expect(store.pendingCurrentRun).toBe(false);
  });

  it("manual mode queues edits without calling /api/runs until Run current", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    const req: simApi.RunRequest = {
      preset: "manual",
    } satisfies simApi.RunRequest;

    store.setAutoRunCurrent(false);
    store.queueCurrentRun(req, 100);
    await vi.advanceTimersByTimeAsync(200);

    expect(runSimSpy).not.toHaveBeenCalled();
    expect(store.pendingCurrentRun).toBe(true);

    await store.runPendingCurrent();

    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(runSimSpy).toHaveBeenCalledWith(
      req,
      expect.objectContaining({ signal: expect.anything() }),
    );
    expect(store.pendingCurrentRun).toBe(false);
  });

  it("manual Run current BUILDS on demand when nothing was edited (catalog draft already runnable)", async () => {
    // J-GNC-LIVE-LAB.MANUAL-RUN-ON-DEMAND — a fresh open in manual mode has
    // no watcher-queued request (the gnc.draft watcher only fires on CHANGE).
    // The operator presses Run current expecting the catalog-filled design to
    // run. runPendingCurrent must build a request via the wired builder and
    // POST it, even though pendingCurrentRun started false.
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    const built: simApi.RunRequest = {
      preset: "from-catalog",
    } satisfies simApi.RunRequest;
    store.wireWatchers(() => built);
    store.setAutoRunCurrent(false);

    // Nothing edited ⇒ no pending request yet.
    expect(store.pendingCurrentRun).toBe(false);

    await store.runPendingCurrent();

    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(runSimSpy).toHaveBeenCalledWith(
      built,
      expect.objectContaining({ signal: expect.anything() }),
    );
  });

  it("rebuilds from live checkbox state instead of dispatching a stale queued fault payload", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);

    let gpsDropoutArmed = true;
    store.wireWatchers(() => ({
      preset: "checkbox-atomicity",
      sensors: {
        mode: "ideal",
        perPhase: {
          boost: { ...DEFAULT_SENSOR_PER_PHASE.boost },
          coast: { ...DEFAULT_SENSOR_PER_PHASE.coast },
          terminal: { ...DEFAULT_SENSOR_PER_PHASE.terminal },
        },
        noiseMultipliers: { ...DEFAULT_SENSOR_NOISE_MULTIPLIERS },
        faults: gpsDropoutArmed
          ? { gpsDropout: { tStartS: 1, tEndS: 3 } }
          : null,
      },
    }));
    store.queueCurrentRun({
      preset: "checkbox-atomicity",
      sensors: {
        mode: "ideal",
        perPhase: {
          boost: { ...DEFAULT_SENSOR_PER_PHASE.boost },
          coast: { ...DEFAULT_SENSOR_PER_PHASE.coast },
          terminal: { ...DEFAULT_SENSOR_PER_PHASE.terminal },
        },
        noiseMultipliers: { ...DEFAULT_SENSOR_NOISE_MULTIPLIERS },
        faults: { gpsDropout: { tStartS: 1, tEndS: 3 } },
      },
    });

    // Model the same-tick UI race: the checkbox handler has changed the live
    // draft, but Vue's watcher has not replaced pendingCurrentRequest yet.
    gpsDropoutArmed = false;
    await store.runPendingCurrent();

    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(runSimSpy.mock.calls[0]![0]!.sensors?.faults).toBeNull();
  });

  it("switching auto back on schedules the latest pending request", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    const req: simApi.RunRequest = {
      preset: "queued",
    } satisfies simApi.RunRequest;

    store.setAutoRunCurrent(false);
    store.queueCurrentRun(req, 100);
    store.setAutoRunCurrent(true);

    await vi.advanceTimersByTimeAsync(1100);
    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(runSimSpy).toHaveBeenCalledWith(
      req,
      expect.objectContaining({ signal: expect.anything() }),
    );
    expect(store.pendingCurrentRun).toBe(false);
  });
});

describe("useGncLiveComparison — semantic upstream request watcher", () => {
  const confirmedSettings = {
    integrator: "rk4" as const,
    dtS: 0.01,
    durationS: 60,
    earthRotationMode: "off" as const,
  };

  function seedUpstreamInputs(): void {
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    vehicle.draft.frame = {
      length_m: 2,
      diameter_m: 0.2,
      finenessRatio: 10,
      wallThicknessMm: 2,
    };
    mission.draft.launchSetup = {
      elevation_deg: 5,
      azimuth_deg: 90,
      launcher_azimuth_deg: 0,
    } as never;
  }

  function wireUpstreamProjection(
    store: ReturnType<typeof useGncLiveComparison>,
    delayMs = 100,
  ): () => simApi.RunRequest {
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    const builder = () =>
      ({
        geometry_override: {
          length_m: vehicle.draft.frame?.length_m ?? 1,
          diameter_m: vehicle.draft.frame?.diameter_m ?? 0.1,
        },
        launch_pitch_deg: mission.draft.launchSetup?.elevation_deg ?? 90,
      }) satisfies simApi.RunRequest;
    store.wireWatchers(builder, delayMs);
    return builder;
  }

  // J-GNC-VERDICT-LABEL — the Rule #73 staleness exemption recorded in
  // `WIRE_HELPER_REGISTRY.yaml` justifies omitting `vehicle_draft_version` /
  // `mission_draft_version` on the ground that "the Live Lab re-runs
  // continuously on every edit … so staleness detection is N/A". That premise
  // is FALSE in Manual mode — an edit there queues instead of dispatching — so
  // the exemption only holds because `queueCurrentRun` invalidates the retained
  // result BEFORE branching on `autoRunCurrent`. A stale trajectory can never
  // be displayed because it is deleted, not because it is re-run. If that
  // ordering ever regresses, Manual mode starts showing a previous run's
  // trajectory beside the edited draft — the exact SG-9 confusion Rule #73
  // exists to prevent — with no banner anywhere on this surface to catch it.
  it("Manual mode drops the retained result on edit, not just Auto (Rule #73)", async () => {
    vi.useFakeTimers();
    vi.spyOn(simApi, "runSim").mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    seedUpstreamInputs();
    const store = useGncLiveComparison();
    store.confirmSimSettings(confirmedSettings);
    wireUpstreamProjection(store);

    await nextTick();
    await vi.advanceTimersByTimeAsync(150);
    expect(store.currentTrajectory).not.toBeNull();

    store.setAutoRunCurrent(false);
    expect(store.autoRunCurrent).toBe(false);

    const vehicle = useVehicleStore();
    vehicle.draft.frame!.length_m = 3.1;
    await nextTick();

    // No dispatch happens in Manual mode …
    expect(store.pendingCurrentRun).toBe(true);
    // … and precisely because of that, the previous run's trajectory must be
    // gone rather than left on screen describing a design that no longer
    // matches the drafts beside it.
    expect(store.currentTrajectory).toBeNull();
    expect(store.currentRunResponse).toBeNull();
    expect(store.currentAcceptance).toBeNull();
    expect(store.currentWarnings).toEqual([]);

    // Waiting does not resurrect it either — Manual means Manual.
    await vi.advanceTimersByTimeAsync(1000);
    expect(store.currentTrajectory).toBeNull();
  });

  it("Auto reacts to vehicle + mission changes and coalesces them into one latest run", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    seedUpstreamInputs();
    const store = useGncLiveComparison();
    store.confirmSimSettings(confirmedSettings);
    wireUpstreamProjection(store);

    await nextTick();
    expect(store.pendingCurrentRun).toBe(true);
    await vi.advanceTimersByTimeAsync(150);
    expect(runSimSpy).toHaveBeenCalledTimes(1); // initial live identity
    expect(store.pendingCurrentRun).toBe(false);
    expect(store.currentTrajectory).not.toBeNull();

    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    vehicle.draft.frame!.length_m = 2.4;
    mission.draft.launchSetup!.elevation_deg = 8;
    await nextTick();

    expect(store.pendingCurrentRun).toBe(true);
    expect(store.currentTrajectory).toBeNull(); // old identity is never "current"
    await vi.advanceTimersByTimeAsync(150);

    expect(runSimSpy).toHaveBeenCalledTimes(2);
    const latest = runSimSpy.mock.calls[1]![0]!;
    expect(latest.geometry_override?.length_m).toBe(2.4);
    expect(latest.launch_pitch_deg).toBe(8);
    expect(store.pendingCurrentRun).toBe(false);
  });

  it("Manual marks upstream changes pending but waits for Run current", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    seedUpstreamInputs();
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    store.confirmSimSettings(confirmedSettings);
    wireUpstreamProjection(store);
    await nextTick();

    expect(store.pendingCurrentRun).toBe(true);
    await vi.advanceTimersByTimeAsync(200);
    expect(runSimSpy).not.toHaveBeenCalled();
    await store.runPendingCurrent();
    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(store.pendingCurrentRun).toBe(false);

    useVehicleStore().draft.frame!.diameter_m = 0.24;
    useSimulationScenarioStore().draft.launchSetup!.elevation_deg = 11;
    await nextTick();
    await vi.advanceTimersByTimeAsync(200);

    expect(store.pendingCurrentRun).toBe(true);
    expect(runSimSpy).toHaveBeenCalledTimes(1);
    await store.runPendingCurrent();
    expect(runSimSpy).toHaveBeenCalledTimes(2);
    const latest = runSimSpy.mock.calls[1]![0]!;
    expect(latest.geometry_override?.diameter_m).toBe(0.24);
    expect(latest.launch_pitch_deg).toBe(11);
  });

  it("ignores same-content object replacement and version-only rehydrate noise", async () => {
    vi.useFakeTimers();
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    seedUpstreamInputs();
    const store = useGncLiveComparison();
    store.confirmSimSettings(confirmedSettings);
    wireUpstreamProjection(store);
    await nextTick();
    await vi.advanceTimersByTimeAsync(150);
    expect(runSimSpy).toHaveBeenCalledTimes(1);

    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    vehicle.draft = {
      ...vehicle.draft,
      frame: { ...vehicle.draft.frame! },
    };
    mission.draft = {
      ...mission.draft,
      launchSetup: { ...mission.draft.launchSetup! },
    };
    vehicle.serverVersion = (vehicle.serverVersion ?? 0) + 1;
    mission.serverVersion = (mission.serverVersion ?? 0) + 1;
    await nextTick();
    await vi.advanceTimersByTimeAsync(200);

    expect(runSimSpy).toHaveBeenCalledTimes(1);
    expect(store.pendingCurrentRun).toBe(false);
    expect(store.currentTrajectory).not.toBeNull();
  });

  it("drops an older in-flight result when newer upstream intent is queued", async () => {
    let resolveOld!: (response: simApi.RunResponse) => void;
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockReturnValueOnce(
        new Promise<simApi.RunResponse>((resolve) => {
          resolveOld = resolve;
        }),
      )
      .mockResolvedValueOnce(STUB_RUN_RESPONSE());
    const mapSpy = vi
      .spyOn(simApi, "mapRunResponse")
      .mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    const oldRequest = { preset: "old" } satisfies simApi.RunRequest;
    const newRequest = { preset: "new" } satisfies simApi.RunRequest;
    store.queueCurrentRun(oldRequest);
    const oldRun = store.runPendingCurrent();
    store.queueCurrentRun(newRequest);

    resolveOld(STUB_RUN_RESPONSE());
    await oldRun;
    expect(mapSpy).not.toHaveBeenCalled();
    expect(store.currentTrajectory).toBeNull();
    expect(store.pendingCurrentRun).toBe(true);
    expect(store.currentRunSuperseded).toBe(1);
    expect(store.currentRunLifecycleEvents).toHaveLength(1);
    expect(store.currentRunLifecycleEvents[0]).toMatchObject({
      outcome: "superseded",
      settledAtMs: expect.any(Number),
      durationMs: expect.any(Number),
    });
    expect(
      store.currentRunLifecycleEvents.some((event) => event.outcome === null),
    ).toBe(false);

    await store.runPendingCurrent();
    expect(runSimSpy).toHaveBeenCalledTimes(2);
    expect(runSimSpy.mock.calls[1]![0]).toEqual(newRequest);
    expect(mapSpy).toHaveBeenCalledTimes(1);
    expect(store.pendingCurrentRun).toBe(false);
    expect(
      store.currentRunLifecycleEvents.map((event) => event.outcome),
    ).toEqual(["superseded", "completed"]);
    expect(
      store.currentRunLifecycleEvents.some((event) => event.outcome === null),
    ).toBe(false);
  });

  it("settles an Auto run superseded while its replacement is still debounced", async () => {
    vi.useFakeTimers();
    let resolveOld!: (response: simApi.RunResponse) => void;
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockReturnValueOnce(
        new Promise<simApi.RunResponse>((resolve) => {
          resolveOld = resolve;
        }),
      )
      .mockResolvedValueOnce(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    const oldRequest = { preset: "auto-old" } satisfies simApi.RunRequest;
    const newRequest = { preset: "auto-new" } satisfies simApi.RunRequest;

    store.queueCurrentRun(oldRequest, 0);
    await vi.advanceTimersByTimeAsync(0);
    expect(runSimSpy).toHaveBeenCalledTimes(1);

    store.queueCurrentRun(newRequest, 300);
    resolveOld(STUB_RUN_RESPONSE());
    await vi.advanceTimersByTimeAsync(0);

    expect(store.currentRunSuperseded).toBe(1);
    expect(
      store.currentRunLifecycleEvents.map((event) => event.outcome),
    ).toEqual(["superseded"]);
    expect(store.pendingCurrentRun).toBe(true);

    await vi.advanceTimersByTimeAsync(300);
    expect(runSimSpy).toHaveBeenCalledTimes(2);
    expect(runSimSpy.mock.calls[1]![0]).toEqual(newRequest);
    expect(
      store.currentRunLifecycleEvents.map((event) => event.outcome),
    ).toEqual(["superseded", "completed"]);
    expect(
      store.currentRunLifecycleEvents.some((event) => event.outcome === null),
    ).toBe(false);
  });

  it("re-runs when inputs return to a resolved key whose visible result was cleared", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    const requestA = { preset: "a" } satisfies simApi.RunRequest;
    const requestB = { preset: "b" } satisfies simApi.RunRequest;

    store.queueCurrentRun(requestA);
    await store.runPendingCurrent();
    expect(store.currentTrajectory).not.toBeNull();

    store.queueCurrentRun(requestB);
    expect(store.currentTrajectory).toBeNull();
    store.queueCurrentRun(requestA);

    expect(store.pendingCurrentRun).toBe(true);
    await store.runPendingCurrent();
    expect(runSimSpy).toHaveBeenCalledTimes(2);
    expect(runSimSpy.mock.calls[1]![0]).toEqual(requestA);
    expect(store.currentTrajectory).not.toBeNull();
  });

  it("treats a newer direct runCurrent call as the winning intent", async () => {
    let resolveOld!: (response: simApi.RunResponse) => void;
    let resolveNew!: (response: simApi.RunResponse) => void;
    vi.spyOn(simApi, "runSim")
      .mockReturnValueOnce(
        new Promise<simApi.RunResponse>((resolve) => {
          resolveOld = resolve;
        }),
      )
      .mockReturnValueOnce(
        new Promise<simApi.RunResponse>((resolve) => {
          resolveNew = resolve;
        }),
      );
    const mapSpy = vi
      .spyOn(simApi, "mapRunResponse")
      .mockReturnValue(STUB_DATASET(222));
    const store = useGncLiveComparison();

    const oldRun = store.runCurrent({ preset: "direct-old" });
    const newRun = store.runCurrent({ preset: "direct-new" });
    resolveNew(STUB_RUN_RESPONSE());
    await newRun;
    resolveOld(STUB_RUN_RESPONSE());
    await oldRun;

    expect(mapSpy).toHaveBeenCalledTimes(1);
    expect(store.currentTrajectory?.meta.apogee_m).toBe(222);
    expect(store.pendingCurrentRun).toBe(false);
  });

  it("does not restart the same in-flight request when switching Manual to Auto", async () => {
    vi.useFakeTimers();
    let resolveRun!: (response: simApi.RunResponse) => void;
    const runSimSpy = vi.spyOn(simApi, "runSim").mockReturnValue(
      new Promise<simApi.RunResponse>((resolve) => {
        resolveRun = resolve;
      }),
    );
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    store.queueCurrentRun({ preset: "same-in-flight" });
    const inFlight = store.runPendingCurrent();

    store.setAutoRunCurrent(true);
    await vi.advanceTimersByTimeAsync(1500);
    expect(runSimSpy).toHaveBeenCalledTimes(1);

    resolveRun(STUB_RUN_RESPONSE());
    await inFlight;
    expect(store.currentRunSuperseded).toBe(0);
  });

  it("unwires the old reactive watcher before a route remount", async () => {
    seedUpstreamInputs();
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    store.confirmSimSettings(confirmedSettings);
    let builds = 0;
    const vehicle = useVehicleStore();
    const builder = () => {
      builds += 1;
      return {
        geometry_override: {
          length_m: vehicle.draft.frame!.length_m,
          diameter_m: vehicle.draft.frame!.diameter_m,
        },
      } satisfies simApi.RunRequest;
    };
    store.wireWatchers(builder);
    await nextTick();
    store.unwireWatchers();
    store.wireWatchers(builder);
    await nextTick();
    const beforeEdit = builds;

    vehicle.draft.frame!.length_m = 2.8;
    await nextTick();
    expect(builds).toBe(beforeEdit + 1);
  });

  it("recollects dependencies when wireWatchers receives a new builder", async () => {
    seedUpstreamInputs();
    const store = useGncLiveComparison();
    store.setAutoRunCurrent(false);
    store.confirmSimSettings(confirmedSettings);
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    store.wireWatchers(() => ({
      duration: vehicle.draft.frame!.length_m,
    }));
    await nextTick();
    let missionBuilds = 0;
    store.wireWatchers(() => {
      missionBuilds += 1;
      return {
        launch_pitch_deg: mission.draft.launchSetup!.elevation_deg,
      };
    });
    await nextTick();
    const beforeMissionEdit = missionBuilds;

    mission.draft.launchSetup!.elevation_deg = 13;
    await nextTick();
    expect(missionBuilds).toBe(beforeMissionEdit + 1);
  });
});

// ──────────────────────────────────────────────────────────────────────────
// M6 (J-GNC-LIVE-LAB.RUN-BUDGET) — run-budget visibility + no-stacking.
//
// The pre-fix store let a fast operator stack a dozen heavy 6-DOF runs:
// `runSim` had no AbortController, and the Rule #73 token only dropped the
// RESULT — the backend kept computing for the full ≈1-2 min. These tests
// pin (a) the counter increments at POST time, (b) a newer run ABORTS the
// in-flight one (true cancellation, not just result-dropping), (c) the
// abort is swallowed silently (not surfaced as a fail-loud error), and
// (d) the counters reset on demand.
// ──────────────────────────────────────────────────────────────────────────
describe("useGncLiveComparison — run budget (M6)", () => {
  it("counts each current run at POST time, starting from zero", async () => {
    vi.spyOn(simApi, "runSim").mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    expect(store.currentRunCount).toBe(0);
    expect(store.currentRunSuperseded).toBe(0);

    await store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.currentRunCount).toBe(1);
    expect(store.currentRunLifecycleEvents).toHaveLength(1);
    expect(store.currentRunLifecycleEvents[0]).toMatchObject({
      operationId: "current_design_run_dispatch",
      outcome: "completed",
    });
    expect(store.currentRunLifecycleEvents[0]?.durationMs).toEqual(
      expect.any(Number),
    );

    await store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.currentRunCount).toBe(2);
    // No supersession when each run resolves before the next starts.
    expect(store.currentRunSuperseded).toBe(0);
  });

  it("passes a real AbortSignal to runSim", async () => {
    const runSimSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    await store.runCurrent({ preset: "x" } satisfies simApi.RunRequest);

    const opts = runSimSpy.mock.calls[0]?.[1];
    expect(opts?.signal).toBeInstanceOf(AbortSignal);
    expect(opts?.signal?.aborted).toBe(false);
  });

  it("a newer run ABORTS the in-flight one + increments the superseded counter", async () => {
    // First run hangs (in-flight). The second run must abort the first's
    // signal AND bump currentRunSuperseded.
    let firstSignal: AbortSignal | undefined;
    let resolveFirst!: (r: simApi.RunResponse) => void;
    const firstPromise = new Promise<simApi.RunResponse>((res) => {
      resolveFirst = res;
    });
    vi.spyOn(simApi, "runSim")
      .mockImplementationOnce((_req, opts) => {
        firstSignal = opts?.signal;
        return firstPromise;
      })
      .mockResolvedValueOnce(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());

    const store = useGncLiveComparison();
    const first = store.runCurrent({ preset: "a" } satisfies simApi.RunRequest);
    expect(store.runningCurrent).toBe(true);
    expect(firstSignal?.aborted).toBe(false);

    // Second run while the first is still in flight.
    const second = store.runCurrent({
      preset: "b",
    } satisfies simApi.RunRequest);

    // The first run's signal is now aborted (true cancellation), and the
    // superseded counter recorded the wasted backend cost.
    expect(firstSignal?.aborted).toBe(true);
    expect(store.currentRunSuperseded).toBe(1);
    expect(store.currentRunCount).toBe(2); // both counted at POST time
    expect(store.currentRunLifecycleEvents[0]?.outcome).toBe("superseded");
    expect(store.currentRunLifecycleEvents[0]?.settledAtMs).toEqual(
      expect.any(Number),
    );

    await second;
    expect(store.currentRunLifecycleEvents[1]?.outcome).toBe("completed");
    // Let the first settle (it would have been aborted in production; the
    // mock just resolves so we can assert the result is dropped).
    resolveFirst(STUB_RUN_RESPONSE());
    await first;
  });

  it("swallows an AbortError but does not restore a chart from another request identity", async () => {
    // Seed a good trajectory, then a different request that rejects with a
    // CanceledError (what axios throws on abort). Cancellation is not an error,
    // but the old chart cannot masquerade as the new request's result.
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET(777));
    const store = useGncLiveComparison();
    vi.spyOn(simApi, "runSim").mockResolvedValueOnce(STUB_RUN_RESPONSE());
    await store.runCurrent({ preset: "good" } satisfies simApi.RunRequest);
    expect(store.currentTrajectory?.meta.apogee_m).toBe(777);

    const canceled = Object.assign(new Error("canceled"), {
      name: "CanceledError",
      code: "ERR_CANCELED",
    });
    vi.spyOn(simApi, "runSim").mockRejectedValueOnce(canceled);
    await store.runCurrent({ preset: "aborted" } satisfies simApi.RunRequest);

    // Rule #36/#73 — abort is NOT a failure, and stale identity stays hidden.
    expect(store.currentError).toBeNull();
    expect(store.currentTrajectory).toBeNull();
    expect(store.pendingCurrentRun).toBe(true);
    expect(store.currentRunLifecycleEvents.at(-1)?.outcome).toBe("cancelled");
  });

  it("resetRunBudget zeroes both counters", async () => {
    vi.spyOn(simApi, "runSim").mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();
    await store.runCurrent({} satisfies simApi.RunRequest);
    await store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.currentRunCount).toBe(2);

    store.resetRunBudget();
    expect(store.currentRunCount).toBe(0);
    expect(store.currentRunSuperseded).toBe(0);
    expect(store.currentRunLifecycleEvents).toEqual([]);
  });

  it("cancelInFlight aborts the in-flight current run", async () => {
    let inFlightSignal: AbortSignal | undefined;
    const hang = new Promise<simApi.RunResponse>(() => {
      /* never resolves */
    });
    vi.spyOn(simApi, "runSim").mockImplementation((_req, opts) => {
      inFlightSignal = opts?.signal;
      return hang;
    });
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());

    const store = useGncLiveComparison();
    void store.runCurrent({} satisfies simApi.RunRequest);
    expect(store.runningCurrent).toBe(true);
    expect(inFlightSignal?.aborted).toBe(false);

    store.cancelInFlight();
    expect(inFlightSignal?.aborted).toBe(true);
    expect(store.runningCurrent).toBe(false);
    expect(store.currentRunLifecycleEvents[0]?.outcome).toBe("cancelled");
  });

  it("records a failed dispatch once with a finite measured duration", async () => {
    let nowMs = 10_000;
    vi.spyOn(Date, "now").mockImplementation(() => {
      nowMs += 25;
      return nowMs;
    });
    vi.spyOn(simApi, "runSim").mockRejectedValue(new Error("service failed"));
    const store = useGncLiveComparison();

    await store.runCurrent({ preset: "failure" } satisfies simApi.RunRequest);

    expect(store.currentRunLifecycleEvents).toHaveLength(1);
    expect(store.currentRunLifecycleEvents[0]).toMatchObject({
      outcome: "failed",
      durationMs: 25,
    });
    expect(store.currentRunLifecycleEvents[0]?.settledAtMs).toEqual(
      expect.any(Number),
    );
  });

  it("records mapping/application rejection as failed, never completed", async () => {
    vi.spyOn(simApi, "runSim").mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockImplementation(() => {
      throw new Error("deterministic mapper rejection");
    });
    const store = useGncLiveComparison();

    await store.runCurrent({
      preset: "mapper-rejection",
    } satisfies simApi.RunRequest);

    expect(store.currentRunLifecycleEvents).toHaveLength(1);
    expect(store.currentRunLifecycleEvents[0]).toMatchObject({
      outcome: "failed",
    });
    expect(
      store.currentRunLifecycleEvents.some(
        (event) => event.outcome === "completed",
      ),
    ).toBe(false);
    expect(store.currentTrajectory).toBeNull();
    expect(store.currentRunResponse).toBeNull();
    expect(store.currentError?.message).toContain(
      "deterministic mapper rejection",
    );
  });

  it("bounds the lifecycle ledger to the latest 50 dispatch events", async () => {
    vi.spyOn(simApi, "runSim").mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    for (let index = 0; index < 51; index += 1) {
      await store.runCurrent({
        preset: `bounded-${index}`,
      } satisfies simApi.RunRequest);
    }

    expect(store.currentRunLifecycleEvents).toHaveLength(50);
    expect(store.currentRunLifecycleEvents[0]?.requestId).toBe(2);
    expect(store.currentRunLifecycleEvents.at(-1)?.requestId).toBe(51);
  });
});

describe("useGncLiveComparison.loadReferenceFromTelemetry", () => {
  it("switches source to telemetry, sets label, and freezes the reference", () => {
    const store = useGncLiveComparison();
    const recording = STUB_DATASET(5555);
    store.loadReferenceFromTelemetry(
      recording,
      "Falcon-9 ascent recording 2024-11-03",
    );

    expect(store.referenceSource).toBe("telemetry");
    expect(store.referenceLabel).toBe("Falcon-9 ascent recording 2024-11-03");
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(5555);
    expect(store.referenceExportIdentity).toBeNull();
    expect(store.referenceError).toBeNull();
  });
});

describe("useGncLiveComparison.buildReferenceRequest — shape", () => {
  it("emits exactly the native open-loop + stop-on-ground contract", () => {
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.navigation_backend).toBeUndefined();
    expect(req.guidance_backend).toBeUndefined();
    expect(req.control_backend).toBeUndefined();
    expect(req.allocation_backend).toBeUndefined();
    expect(req.stop_on_ground_impact).toBe(true);
  });

  it("omits preset when the vehicle has no cloneSource (scratch authoring)", () => {
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.preset).toBeUndefined();
  });

  it("includes preset = cloneSource when the vehicle is cloned from a catalog rocket", () => {
    const v = useVehicleStore();
    v.draft.cloneSource = "rocket_canard_warhead_ZO_n";
    v.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "rocket_canard_warhead_ZO_n",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.preset).toBe("rocket_canard_warhead_ZO_n");
    // J-GNC-LIVELAB-WIRE-GUARD — preset PROVENANCE now forwarded too. The
    // shared composer already derived `preset_source`; pre-fix both Live-Lab
    // builders dropped it despite forwarding the preset id (Rule #80 banner
    // would have shown the wrong provenance vs Stage 4).
    expect(req.preset_source).toBe("operator-clone");
  });

  it("omits preset_source on the scratch arm (no lineage → bit-exact legacy)", () => {
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.preset_source).toBeUndefined();
  });
});

// ---------------------------------------------------------------------------
// J-LIVE-LAB.REF-SLICE-2 (2026-06-08) — operator's vehicle + mission edits
// MUST reach the reference RunRequest.
//
// Pre-Slice-2 the helper forwarded only `cloneSource` + the 4 passthrough
// backends + `stop_on_ground_impact`. The result was a uselessly-identical
// reference for every wizard configuration: every operator's reference
// trajectory plotted as a near-vertical ballistic loft (~2.5 km × ~250 m)
// regardless of vehicle type, because the server defaulted launch_pitch_deg
// to 90° (vertical) when the wizard didn't forward it.
//
// Operator screenshot (2026-06-08, Stage 3 GNC Live Lab on Qabthah1
// anti-tank missile): the reference was lofted vertical despite the
// operator authoring a ~5° launch elevation in Stage 2.3. The diagnostic
// chain confirmed every Stage 1 + Stage 2 edit was being silently dropped.
//
// Rule #41 quantity handoff: Stage 1 (vehicle wizard) + Stage 2 (mission
// wizard) ARE the establishers; the live-comparison reference run IS the
// consumer. The handoff was broken — the consumer ignored the establisher
// edits and used catalog + Pydantic defaults instead. This test suite pins
// the corrected handoff so a future regression would surface immediately.
// ---------------------------------------------------------------------------

describe("useGncLiveComparison.buildReferenceRequest — Slice 2 propagation (J-LIVE-LAB.REF-SLICE-2)", () => {
  // ── Vehicle propagation ──────────────────────────────────────────────

  it("forwards vehicle.serverId as vehicle_id only after the backend vehicle is signed", () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "veh-signed-abc";
    const store = useGncLiveComparison();

    expect(store.buildReferenceRequest().vehicle_id).toBeNull();

    vehicle.signedAt = "2026-06-09T22:30:00Z";
    const req = store.buildReferenceRequest();
    expect(req.vehicle_id).toBe("veh-signed-abc");
  });

  it("forwards vehicle.draft.frame as geometry_override (Page 1.2 reaches reference)", () => {
    const vehicle = useVehicleStore();
    vehicle.draft.frame = {
      length_m: 1.094,
      diameter_m: 0.13,
      finenessRatio: 8.42,
      wallThicknessMm: 2,
    } as never;
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.geometry_override).toEqual({
      length_m: 1.094,
      diameter_m: 0.13,
      wall_thickness_mm: 2,
    });
  });

  it("forwards single-stage mass_override (Page 1.6 → run baseline)", () => {
    const vehicle = useVehicleStore();
    vehicle.draft.massProperties = {
      wet: { mass_kg: 12.5, cg_x_m: 0.572, inertia_kgm2: [0.04, 0.5, 0.5] },
      dry: { mass_kg: 8.0, cg_x_m: 0.45, inertia_kgm2: [0.03, 0.35, 0.35] },
    } as never;
    vehicle.draft.stages = []; // single-stage gate (matches useSimStore)
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.mass_override?.wet.mass_kg).toBe(12.5);
    expect(req.mass_override?.dry.mass_kg).toBe(8.0);
    expect(req.mass_override?.wet.cg_x_m).toBe(0.572);
  });

  it("does not forward obsolete payloadMassKg metadata", () => {
    const vehicle = useVehicleStore();
    vehicle.draft.payloadMassKg = 5;
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect("payload_mass_kg" in req).toBe(false);
  });

  // ── Mission propagation ──────────────────────────────────────────────

  it("forwards launchSetup.attitude_deg as launch_pitch_deg (converts ° from vertical → ° from horizontal)", () => {
    const mission = useSimulationScenarioStore();
    // Stage 2.3 stores attitude_deg = ° from VERTICAL. The wizard
    // (and the operator's mental model in Stage 2.3) uses ° from
    // HORIZONTAL via `launchElevation.ts`. So an operator authoring
    // a 5°-from-horizontal launch sees `elevation = 5°` in the UI,
    // which round-trips as `attitude_deg = 85°` (90 − 5) in the
    // persisted draft. The reference run must convert back so the
    // server's `launch_pitch_deg` (° from horizontal) gets 5°.
    mission.draft.launchSetup = {
      elevation_deg: 5,
      azimuth_deg: 270,
      launcher_azimuth_deg: 0,
    } as never;
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.launch_pitch_deg).toBe(5);
    expect(req.launch_heading_deg).toBe(270);
  });

  it("forwards launchSite.alt_m as launch_altitude_m + lat_deg as launch_latitude_deg", () => {
    const mission = useSimulationScenarioStore();
    mission.draft.launchSite = {
      country: "YE",
      siteName: "Sa'ada plateau",
      lat_deg: 16.94,
      lon_deg: 43.76,
      alt_m: 1850,
    };
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.launch_altitude_m).toBe(1850);
    expect(req.launch_latitude_deg).toBeCloseTo(16.94);
    // J-GNC-LIVELAB-WIRE-GUARD — longitude now forwarded too (was dropped:
    // the shared composer produced latitude but not longitude pre-fix).
    expect(req.launch_longitude_deg).toBeCloseTo(43.76);
  });

  it("defaults launch_altitude_m to 0 when launchSite is absent (bit-exact legacy)", () => {
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.launch_altitude_m).toBe(0);
    expect(req.launch_latitude_deg).toBeNull();
    expect(req.launch_longitude_deg).toBeNull();
  });

  it("forwards air-launch mode block (Page 2.2 → reference)", () => {
    const mission = useSimulationScenarioStore();
    // LaunchModeSpec extends AirLaunchParamsSpec + ShipLaunchParamsSpec
    // by composition, so all `carrier_*` fields are flat at the top
    // level (matches the wire shape `LaunchModeRequest`).
    mission.draft.launchMode = {
      mode: "air",
      carrier_altitude_m: 9000,
      carrier_speed_mps: 250,
      carrier_heading_deg: 90,
      carrier_pitch_deg: 0,
      carrier_bank_deg: 0,
      release_pitch_offset_deg: 0,
      release_heading_offset_deg: 0,
      release_separation_mps: 0,
      drop_delay_s: 0,
      deck_altitude_m: 0,
      vessel_heading_deg: 0,
      vessel_speed_mps: 0,
      vessel_pitch_deg: 0,
      vessel_roll_deg: 0,
      launcher_azimuth_deg: 0,
      launcher_type: "free_body",
    } as never;
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.launch_mode?.mode).toBe("air");
    expect(req.launch_mode?.carrier_altitude_m).toBe(9000);
    expect(req.launch_mode?.carrier_speed_mps).toBe(250);
  });

  it("omits launch_mode for default ground + free_body (bit-exact legacy)", () => {
    const mission = useSimulationScenarioStore();
    mission.draft.launchMode = {
      mode: "ground",
      carrier_altitude_m: 0,
      carrier_speed_mps: 0,
      carrier_heading_deg: 0,
      carrier_pitch_deg: 0,
      carrier_bank_deg: 0,
      release_pitch_offset_deg: 0,
      release_heading_offset_deg: 0,
      release_separation_mps: 0,
      drop_delay_s: 0,
      deck_altitude_m: 0,
      vessel_heading_deg: 0,
      vessel_speed_mps: 0,
      vessel_pitch_deg: 0,
      vessel_roll_deg: 0,
      launcher_azimuth_deg: 0,
      launcher_type: "free_body",
    } as never;
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    // Ground + free_body ⇒ server uses flat launch_pitch/heading fields
    // ⇒ no need to forward the launchMode block (matches
    // `useSimStore.startMockRun()`'s `forwardedLaunchMode` predicate).
    expect(req.launch_mode).toBeNull();
  });

  // ── The full catastrophic scenario the operator screenshot showed ────

  it("the Qabthah1 anti-tank scenario: operator-authored 5°-from-horizontal launch reaches the reference", () => {
    // Reproduce the operator screenshot setup:
    //   - Vehicle: Qabthah1 (anti-tank guided missile, ~13 kg wet)
    //   - Mission: ground launch from Sa'ada, ~5° elevation, heading east
    // Pre-Slice-2 the reference flew vertical (90° default) regardless;
    // this test pins that all three operator edits reach the run.
    const vehicle = useVehicleStore();
    vehicle.draft.cloneSource = "qabthah1";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "qabthah1",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    vehicle.draft.frame = {
      length_m: 1.094,
      diameter_m: 0.13,
      finenessRatio: 8.42,
      wallThicknessMm: 2,
    } as never;
    vehicle.draft.massProperties = {
      wet: { mass_kg: 12.5, cg_x_m: 0.572, inertia_kgm2: [0.04, 0.5, 0.5] },
      dry: { mass_kg: 8.0, cg_x_m: 0.45, inertia_kgm2: [0.03, 0.35, 0.35] },
    } as never;

    const mission = useSimulationScenarioStore();
    mission.draft.launchSite = {
      country: "YE",
      siteName: "Sa'ada plateau",
      lat_deg: 16.94,
      lon_deg: 43.76,
      alt_m: 1850,
    };
    mission.draft.launchSetup = {
      elevation_deg: 5, // 5° from horizontal
      azimuth_deg: 90, // east
      launcher_azimuth_deg: 0,
    } as never;

    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();

    // GNC stays absent so the server selects its native open-loop path.
    expect(req.navigation_backend).toBeUndefined();
    expect(req.guidance_backend).toBeUndefined();

    // Vehicle reaches the run.
    expect(req.preset).toBe("qabthah1");
    expect(req.geometry_override?.length_m).toBe(1.094);
    expect(req.mass_override?.wet.mass_kg).toBe(12.5);

    // Mission reaches the run — THIS is the catastrophic test (pre-Slice-2
    // launch_pitch_deg was undefined ⇒ server defaulted to 90° vertical).
    expect(req.launch_pitch_deg).toBe(5);
    expect(req.launch_heading_deg).toBe(90);
    expect(req.launch_altitude_m).toBe(1850);
    expect(req.launch_latitude_deg).toBeCloseTo(16.94);
  });
});

describe("useGncLiveComparison.referenceKeyDerived — sensitivity", () => {
  it("ignores a version-only save when the reference request is unchanged", () => {
    const vehicle = useVehicleStore();
    const store = useGncLiveComparison();

    const k0 = store.referenceKeyDerived;
    vehicle.serverVersion = 7;
    const k1 = store.referenceKeyDerived;
    expect(k1).toBe(k0);
  });

  it("changes when vehicle.draft.cloneSource changes", () => {
    const vehicle = useVehicleStore();
    const store = useGncLiveComparison();
    const k0 = store.referenceKeyDerived;
    vehicle.draft.cloneSource = "aim9_lite";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "aim9_lite",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    const k1 = store.referenceKeyDerived;
    expect(k1).not.toBe(k0);
  });

  it("changes when a mission input in the naked reference request changes", () => {
    const mission = useSimulationScenarioStore();
    mission.draft.launchSetup = {
      elevation_deg: 5,
      azimuth_deg: 90,
      launcher_azimuth_deg: 0,
    } as never;
    const store = useGncLiveComparison();
    const k0 = store.referenceKeyDerived;

    mission.draft.launchSetup = {
      elevation_deg: 7,
      azimuth_deg: 90,
      launcher_azimuth_deg: 0,
    } as never;
    expect(store.referenceKeyDerived).not.toBe(k0);
  });

  it("does not change for a GNC-only edit", () => {
    const store = useGncLiveComparison();
    const gnc = useGncStore();
    const k0 = store.referenceKeyDerived;

    gnc.draft.control = {
      backend: "pid-cascade",
      gains: { kp: 2, ki: 0.1, kd: 0.2 },
    };
    expect(store.referenceKeyDerived).toBe(k0);
  });

  it("changes when the shared numerical settings change", () => {
    const store = useGncLiveComparison();
    const k0 = store.referenceKeyDerived;

    store.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.02,
      durationS: 75,
      earthRotationMode: "off",
    });
    expect(store.referenceKeyDerived).not.toBe(k0);
  });

  it("drops a reference response when upstream inputs change in flight", async () => {
    let resolveRun!: (response: simApi.RunResponse) => void;
    vi.spyOn(simApi, "runSim").mockReturnValue(
      new Promise<simApi.RunResponse>((resolve) => {
        resolveRun = resolve;
      }),
    );
    const mapSpy = vi
      .spyOn(simApi, "mapRunResponse")
      .mockReturnValue(STUB_DATASET());
    const vehicle = useVehicleStore();
    vehicle.draft.frame = {
      length_m: 2,
      diameter_m: 0.2,
      finenessRatio: 10,
      wallThicknessMm: 2,
    };
    const store = useGncLiveComparison();
    const running = store.runReference();

    vehicle.draft.frame.length_m = 2.3;
    resolveRun(STUB_RUN_RESPONSE());
    await running;

    expect(mapSpy).not.toHaveBeenCalled();
    expect(store.referenceTrajectory).toBeNull();
    expect(store.referenceKey).toBe("");
  });
});

// ---------------------------------------------------------------------------
// J-GNC-LIVE-LAB.TELEM-REF — MCAP import + sim-naked reset
// ---------------------------------------------------------------------------
//
// These suites exercise the two new actions added in the TELEM-REF
// slice:
//
//   * `loadReferenceFromMcap(archiveId)` — fetches an archive +
//     converts it + hands off to `loadReferenceFromTelemetry`.
//   * `resetReferenceToSimNaked()` — flips back to the live sim
//     reference and (when watchers are wired) triggers a fresh run.
//
// The MCAP API is mocked at the module boundary so the unit suite
// doesn't need an HTTP server (Rule #29 essential #4 — wire-level
// integration tests live in `/__tests__/page31_*.spec.ts`).

import * as mcapApi from "@/api/mcap";
import type { ArchiveRecord, ArchiveSummary } from "@/api/mcap";
import { SIM_STATE_TOPIC } from "@/lib/mcap-to-telemetry";

function _validArchiveRecords(): ArchiveRecord[] {
  return [
    {
      type: "header",
      library: "jihad-py/test",
      profile: "jihad-test",
      label: "Captured run",
      created_at: "2026-06-06T12:00:00Z",
    },
    { type: "schema", schema_id: 1, name: "TelemetrySample", encoding: "json" },
    {
      type: "channel",
      channel_id: 1,
      schema_id: 1,
      topic: SIM_STATE_TOPIC,
      message_encoding: "json",
    },
    {
      type: "message",
      channel_id: 1,
      publish_time_ns: 0,
      log_time_ns: 0,
      sequence: 1,
      data: {
        t: 0.0,
        alt: 0.0,
        speed: 0.0,
        vz: 0.0,
        g: 1.0,
        q: 0.0,
        thrust: 0.0,
        pitch: 88,
        roll: 0,
        yaw: 90,
        lat: 28.6,
        lon: -80.6,
        phase: "preflight",
      },
    },
    {
      type: "message",
      channel_id: 1,
      publish_time_ns: 500_000_000,
      log_time_ns: 500_000_000,
      sequence: 2,
      data: {
        t: 0.5,
        alt: 250,
        speed: 120,
        vz: 80,
        g: 4.2,
        q: 8000,
        thrust: 12000,
        pitch: 85,
        roll: 0,
        yaw: 90,
        lat: 28.6,
        lon: -80.59,
        phase: "boost",
      },
    },
  ];
}

function _summary(overrides: Partial<ArchiveSummary> = {}): ArchiveSummary {
  return {
    archive_id: "arc-1",
    label: "Captured run",
    profile: "jihad-test",
    library: "jihad-py/test",
    created_at: "2026-06-06T12:00:00Z",
    finalized_at: "2026-06-06T12:01:00Z",
    is_open: false,
    message_count: 2,
    schema_count: 1,
    channel_count: 1,
    duration_ns: 500_000_000,
    bytes_on_disk: 4096,
    ...overrides,
  };
}

describe("useGncLiveComparison.loadReferenceFromMcap — happy path", () => {
  it("fetches the archive + converts it + flips source to telemetry", async () => {
    const store = useGncLiveComparison();
    vi.spyOn(mcapApi, "getArchive").mockResolvedValue(_summary());
    vi.spyOn(mcapApi, "fetchAllRecords").mockResolvedValue(
      _validArchiveRecords(),
    );

    await store.loadReferenceFromMcap("arc-1");

    expect(store.referenceSource).toBe("telemetry");
    expect(store.referenceTrajectory?.samples).toHaveLength(2);
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(250);
    expect(store.referenceError).toBeNull();
    expect(store.loadingReference).toBe(false);
    // Default label includes the archive label + truncated timestamp.
    expect(store.referenceLabel).toContain("Captured run");
    expect(store.referenceExportIdentity).toEqual({
      source_kind: "mcap",
      archive: {
        archive_id: "arc-1",
        label: "Captured run",
        profile: "jihad-test",
        library: "jihad-py/test",
        created_at: "2026-06-06T12:00:00Z",
        finalized_at: "2026-06-06T12:01:00Z",
      },
    });
  });

  it("does not attach a stale archive identity after a newer telemetry result wins", async () => {
    const store = useGncLiveComparison();
    let resolveFetch!: (records: ArchiveRecord[]) => void;
    vi.spyOn(mcapApi, "getArchive").mockResolvedValue(_summary());
    vi.spyOn(mcapApi, "fetchAllRecords").mockReturnValue(
      new Promise((resolve) => {
        resolveFetch = resolve;
      }),
    );
    const importPromise = store.loadReferenceFromMcap("arc-1");
    await Promise.resolve();
    store.loadReferenceFromTelemetry(STUB_DATASET(4321), "newer telemetry");
    resolveFetch(_validArchiveRecords());
    await importPromise;
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(4321);
    expect(store.referenceExportIdentity).toBeNull();
  });

  it("uses the labelOverride when supplied (trimmed)", async () => {
    const store = useGncLiveComparison();
    vi.spyOn(mcapApi, "getArchive").mockResolvedValue(_summary());
    vi.spyOn(mcapApi, "fetchAllRecords").mockResolvedValue(
      _validArchiveRecords(),
    );

    await store.loadReferenceFromMcap("arc-1", "  Flight 42  ");

    expect(store.referenceLabel).toBe("Flight 42");
  });

  it("sets loadingReference true during the import and false after", async () => {
    const store = useGncLiveComparison();
    let resolveFetch: ((v: ArchiveRecord[]) => void) | null = null;
    vi.spyOn(mcapApi, "getArchive").mockResolvedValue(_summary());
    vi.spyOn(mcapApi, "fetchAllRecords").mockImplementation(
      () =>
        new Promise((res) => {
          resolveFetch = res;
        }),
    );

    const promise = store.loadReferenceFromMcap("arc-1");
    // Microtask: getArchive resolves; fetchAllRecords still pending.
    await Promise.resolve();
    expect(store.loadingReference).toBe(true);

    resolveFetch!(_validArchiveRecords());
    await promise;
    expect(store.loadingReference).toBe(false);
  });
});

describe("useGncLiveComparison.loadReferenceFromMcap — fail-loud (Rule #13)", () => {
  it("rejects when the archive does not declare the /sim/state topic", async () => {
    const store = useGncLiveComparison();
    vi.spyOn(mcapApi, "getArchive").mockResolvedValue(_summary());
    vi.spyOn(mcapApi, "fetchAllRecords").mockResolvedValue([
      {
        type: "header",
        library: "x",
        profile: "x",
        label: "x",
        created_at: "",
      },
      { type: "schema", schema_id: 1, name: "X", encoding: "json" },
      {
        type: "channel",
        channel_id: 1,
        schema_id: 1,
        topic: "/imu/raw",
        message_encoding: "json",
      },
    ]);

    await expect(store.loadReferenceFromMcap("arc-1")).rejects.toThrow(
      SIM_STATE_TOPIC,
    );
    // Source did NOT flip — the operator stays on naked simulated.
    expect(store.referenceSource).toBe("sim_naked");
    // Error is captured for the panel to surface.
    expect(store.referenceError?.message).toContain(SIM_STATE_TOPIC);
    expect(store.loadingReference).toBe(false);
  });

  it("rejects when the network call fails", async () => {
    const store = useGncLiveComparison();
    vi.spyOn(mcapApi, "getArchive").mockRejectedValue(
      new Error("Network down"),
    );
    vi.spyOn(mcapApi, "fetchAllRecords").mockRejectedValue(
      new Error("Network down"),
    );

    await expect(store.loadReferenceFromMcap("arc-1")).rejects.toThrow(
      /Network down/,
    );
    expect(store.referenceSource).toBe("sim_naked");
    expect(store.referenceError?.message).toContain("Network down");
    expect(store.loadingReference).toBe(false);
  });

  it("refuses a reentrant import while one is in flight", async () => {
    const store = useGncLiveComparison();
    let resolveFetch: ((v: ArchiveRecord[]) => void) | null = null;
    vi.spyOn(mcapApi, "getArchive").mockResolvedValue(_summary());
    vi.spyOn(mcapApi, "fetchAllRecords").mockImplementation(
      () =>
        new Promise((res) => {
          resolveFetch = res;
        }),
    );

    const inFlight = store.loadReferenceFromMcap("arc-1");
    await Promise.resolve();
    // Second call while still loading → throws synchronously into the promise.
    await expect(store.loadReferenceFromMcap("arc-2")).rejects.toThrow(
      /in flight/,
    );
    // Clean up the first.
    resolveFetch!(_validArchiveRecords());
    await inFlight;
  });

  it("clears stale referenceError BEFORE the next fetch starts (Rule #36)", async () => {
    const store = useGncLiveComparison();
    // Prime the error from a previous failed attempt.
    store.referenceError = new Error("previous failure");

    let resolveFetch: ((v: ArchiveRecord[]) => void) | null = null;
    vi.spyOn(mcapApi, "getArchive").mockResolvedValue(_summary());
    vi.spyOn(mcapApi, "fetchAllRecords").mockImplementation(
      () =>
        new Promise((res) => {
          resolveFetch = res;
        }),
    );

    const promise = store.loadReferenceFromMcap("arc-1");
    await Promise.resolve();
    // The store cleared the stale error before await — operator does
    // not see "previous failure" red text while fresh fetch is running.
    expect(store.referenceError).toBeNull();
    resolveFetch!(_validArchiveRecords());
    await promise;
  });
});

describe("useGncLiveComparison.resetReferenceToSimNaked", () => {
  it("flips source back to sim_naked, clears the imported dataset, and re-runs the reference", async () => {
    const store = useGncLiveComparison();
    // Start by loading a telemetry reference.
    store.loadReferenceFromTelemetry(STUB_DATASET(7777), "Test recording");
    expect(store.referenceSource).toBe("telemetry");
    expect(store.referenceTrajectory).not.toBeNull();

    // The reset triggers a fresh runReference() — mock the sim API so
    // it succeeds without HTTP.
    const runSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    const mapSpy = vi
      .spyOn(simApi, "mapRunResponse")
      .mockReturnValue(STUB_DATASET(9999));

    await store.resetReferenceToSimNaked();

    expect(store.referenceSource).toBe("sim_naked");
    expect(store.referenceTrajectory?.meta.apogee_m).toBe(9999); // the fresh sim
    expect(store.referenceError).toBeNull();
    expect(runSpy).toHaveBeenCalledOnce();
    expect(mapSpy).toHaveBeenCalledOnce();
  });

  it("is a no-op when already on sim_naked with a trajectory loaded", async () => {
    const store = useGncLiveComparison();
    const runSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    const mapSpy = vi
      .spyOn(simApi, "mapRunResponse")
      .mockReturnValue(STUB_DATASET(1234));

    // Run the sim once to populate the naked-source trajectory.
    await store.runReference();
    expect(store.referenceSource).toBe("sim_naked");
    expect(store.referenceTrajectory).not.toBeNull();
    expect(runSpy).toHaveBeenCalledOnce();

    runSpy.mockClear();
    mapSpy.mockClear();
    await store.resetReferenceToSimNaked();
    // No fresh sim was kicked off — already on naked + trajectory present.
    expect(runSpy).not.toHaveBeenCalled();
    expect(mapSpy).not.toHaveBeenCalled();
  });

  it("triggers a sim run even when sim_naked is the current source IF the trajectory is null (recovery from prior error)", async () => {
    const store = useGncLiveComparison();
    // The store's initial state IS exactly the "naked + no trajectory"
    // scenario (recovery from a prior failure looks identical to
    // first-mount). No need to mutate refs by hand.
    expect(store.referenceSource).toBe("sim_naked");
    expect(store.referenceTrajectory).toBeNull();

    const runSpy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(STUB_RUN_RESPONSE());
    const mapSpy = vi
      .spyOn(simApi, "mapRunResponse")
      .mockReturnValue(STUB_DATASET(5555));

    await store.resetReferenceToSimNaked();
    expect(runSpy).toHaveBeenCalledOnce();
    expect(mapSpy).toHaveBeenCalledOnce();
    expect(store.referenceTrajectory).not.toBeNull();
    const traj = store.referenceTrajectory as TelemetryDataset | null;
    expect(traj?.meta.apogee_m).toBe(5555);
  });
});

// M5 (J-GNC-LIVE-LAB.RUN-PROGRESS, 2026-06-29) — wall-clock run-progress.
// The pre-fix indicator was a binary `running` flag (no counter, no
// liveness), so a 2 s run and a 30 s stall looked identical. These tests
// pin the honest fix: an elapsed counter that climbs in real wall-clock
// time during the in-flight run + a stall flag past the threshold +
// reset-to-zero on idle/cancel (Rule #94 decision-support + Rule #36).
describe("useGncLiveComparison — M5 run-progress (J-GNC-LIVE-LAB.RUN-PROGRESS)", () => {
  it("starts idle: zero elapsed + not stalled", () => {
    const store = useGncLiveComparison();
    expect(store.runElapsedSeconds).toBe(0);
    expect(store.runStalled).toBe(false);
  });

  it("climbs the wall-clock elapsed counter while a run is in flight", () => {
    vi.useFakeTimers();
    // Never-resolving run → stays in flight while we advance the clock.
    vi.spyOn(simApi, "runSim").mockReturnValue(
      new Promise<simApi.RunResponse>(() => {}),
    );
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    void store.runReference();
    expect(store.runningReference).toBe(true);
    expect(store.runElapsedSeconds).toBe(0);

    vi.advanceTimersByTime(2500); // 2.5 s of real wall-clock
    expect(store.runElapsedSeconds).toBeCloseTo(2.5, 1);
    expect(store.runStalled).toBe(false); // under the 10 s threshold

    // Teardown the orphaned in-flight run so the interval doesn't leak.
    store.cancelInFlight();
    expect(store.runElapsedSeconds).toBe(0);
    expect(store.runStalled).toBe(false);
  });

  it("flags a stall once the run exceeds the wall-clock threshold", () => {
    vi.useFakeTimers();
    vi.spyOn(simApi, "runSim").mockReturnValue(
      new Promise<simApi.RunResponse>(() => {}),
    );
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    void store.runReference();
    vi.advanceTimersByTime(9000);
    expect(store.runStalled).toBe(false); // still under 10 s

    vi.advanceTimersByTime(2000); // now 11 s — past the 10 s threshold
    expect(store.runStalled).toBe(true);
    expect(store.runElapsedSeconds).toBeCloseTo(11, 1);

    store.cancelInFlight();
    expect(store.runStalled).toBe(false); // gated on the running flag
  });

  it("resets the elapsed counter to zero once the run resolves (idle)", async () => {
    vi.spyOn(simApi, "runSim").mockResolvedValue(STUB_RUN_RESPONSE());
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    await store.runReference();
    expect(store.runningReference).toBe(false);
    expect(store.runElapsedSeconds).toBe(0);
    expect(store.runStalled).toBe(false);
  });

  it("keeps the clock running across a superseding current run (continuous in-flight time)", () => {
    vi.useFakeTimers();
    vi.spyOn(simApi, "runSim").mockReturnValue(
      new Promise<simApi.RunResponse>(() => {}),
    );
    vi.spyOn(simApi, "mapRunResponse").mockReturnValue(STUB_DATASET());
    const store = useGncLiveComparison();

    void store.runCurrent({ preset: "p" } as unknown as simApi.RunRequest);
    vi.advanceTimersByTime(3000);
    expect(store.runElapsedSeconds).toBeCloseTo(3, 1);

    // A second current run supersedes the first — the single clock keeps
    // climbing (it reflects continuous in-flight time, the useful stall
    // signal for a rapid-edit operator), it does NOT restart at zero.
    void store.runCurrent({ preset: "p2" } as unknown as simApi.RunRequest);
    vi.advanceTimersByTime(2000);
    expect(store.runElapsedSeconds).toBeCloseTo(5, 1);

    store.cancelInFlight();
    expect(store.runElapsedSeconds).toBe(0);
  });
});

describe("useGncLiveComparison.buildReferenceRequest — physics cluster parity (J-GNC-LIVELAB-PHYSICS-PARITY)", () => {
  // The gray naked baseline must fly the SAME rocket through the SAME air as
  // the cyan run + Stage 4 Verify — only the GNC stack (passthrough × 3 here)
  // differs. Pre-fix the reference dropped the entire environment / aero /
  // thermal cluster, so the baseline ignored the operator's wind / CA /
  // ablation / spin authoring and diverged from Stage 4 (F100/F101 on TS).
  it("forwards authored aero + thermal + environment from the shared composer", () => {
    const vehicle = useVehicleStore();
    vehicle.draft.aerodynamics = {
      preset: "tactical-tail",
      csvFilename: null,
      csvGrid: null,
      aeroTableOverrides: null,
      caMultiplier: 1.4,
      enableHighMachCorrections: true,
      highMachConeHalfAngleDeg: 16,
      stabilizationMode: "spin",
      initialSpinRateRadS: 30,
      spinBodyDiameterM: 0.18,
      spinMagnusCoefficient: 0.45,
      spinRollingDampingCoefficient: -0.002,
    } as never;
    vehicle.draft.thermal = {
      enableAblation: true,
      ablationMaterial: "pica",
      tpsThicknessMm: 10,
      noseRadiusM: 0.07,
    } as never;
    const mission = useSimulationScenarioStore();
    mission.draft.environment = {
      atmosphere: "custom",
      surface_temp_c: 38,
      surface_pressure_hpa: 995,
      humidityPct: 70,
      windLayers: [{ altitude_m: 0, speed_mps: 8, heading_deg: 270 }],
    } as never;
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    // Aero.
    expect(req.ca_multiplier).toBe(1.4);
    expect(req.enable_high_mach_corrections).toBe(true);
    expect(req.stabilization_mode).toBe("spin");
    expect(req.initial_spin_rate_rad_s).toBe(30);
    expect(req.spin_magnus_coefficient).toBe(0.45);
    // Thermal.
    expect(req.enable_ablation).toBe(true);
    expect(req.ablation_material).toBe("pica");
    expect(req.tps_thickness_mm).toBe(10);
    expect(req.nose_radius_m).toBe(0.07);
    // Environment (custom atmosphere + wind FROM 270° west → +east).
    expect(req.surface_temperature_c).toBe(38);
    expect(req.surface_pressure_hpa).toBe(995);
    expect(req.humidity_pct).toBe(70);
    expect(req.wind_profile).toHaveLength(1);
    expect(req.wind_profile?.[0]?.east_m_s).toBeCloseTo(8, 6);
  });

  it("stays bit-exact (server defaults) for an untouched draft and omits qualification thresholds", () => {
    const store = useGncLiveComparison();
    const req = store.buildReferenceRequest();
    expect(req.stabilization_mode).toBe("fin");
    expect(req.ca_multiplier).toBe(1.0);
    expect(req.enable_ablation).toBe(false);
    expect(req.wind_profile).toEqual([]);
    expect(req.surface_temperature_c).toBeNull();
    // Qualification thresholds belong to the cyan run only — the naked reference must end
    // on ground impact, never abort early (Rule #23 verdict-vs-trajectory).
    expect(req.g_load_max).toBeUndefined();
    expect(req.geofence_max_range_m).toBeUndefined();
    expect(req.max_q_pa).toBeUndefined();
  });
});
