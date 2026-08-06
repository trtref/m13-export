// SPDX-License-Identifier: Apache-2.0
//
// J-MIS.4.2 — vitest regression guard for `useSimulationScenarioStore.applyRecommended`.
//
// Locks the "apply recommended mission" action: feeding a catalog
// `RecommendedMission` through `applyRecommended` shallow-merges the five Stage 2
// sections (missionType / launchSetup / launchMode / targetType / target) onto
// the draft via the shared `missionSpecToDraft` converter (Rule #23) — the same
// mapping `useMissionBaseline` uses, so applying lands the draft on its baseline.
// Mirrors `gnc_apply_recommended.spec.ts` (the GNC campaign sibling).
//
// `@/api/simulationScenarios` is mocked so the store's debounced flush watcher never fires a
// real network call after the mutation (Rule #20 determinism — offline test).
//
// @req Rule #14 Rule #20 Rule #23
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
import { missionSpecToDraft } from "@/composers/missionSpecToDraft";
import { freshLaunchModeSpec } from "@/types/simulationScenario";
import type { RecommendedMission } from "@/types/simulationScenario";

// Stub the persist-wire calls — keeps the debounced flush watcher offline so a
// stray timer can never reach axios after the assertions.
vi.mock("@/api/simulationScenarios", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/simulationScenarios")>();
  return {
    ...actual,
    createSimulationScenario: vi.fn().mockResolvedValue({ id: "x", version: 1 }),
    patchSimulationScenarioDraft: vi.fn().mockResolvedValue({ version: 2 }),
  };
});

// A complete, derived, GROUND-launch ballistic recommendation (matches the
// `missionSpecToDraft` composer fixture).
const SAMPLE_REC: RecommendedMission = {
  derived: true,
  derived_at: "2026-06-01T00:00:00Z",
  derived_by: "mission_design_campaign",
  status: "pass",
  archetype: "short-range-ballistic",
  regime: "ballistic",
  target: { range_m: 12000, cross_m: 1500, altitude_m: 3000 },
  launch: { mode: "ground", elevation_deg: 10, azimuth_deg: 90 },
  acceptance: {
    metric: "miss_distance",
    miss_m: 4.2,
    success_radius_m: 5,
    within_envelope: true,
  },
};

beforeEach(() => {
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

describe("useSimulationScenarioStore.applyRecommended (J-MIS.4.2)", () => {
  it("merges the recommended mission sections into the draft", () => {
    const mission = useSimulationScenarioStore();
    // Fresh draft starts with every mission section null EXCEPT launchMode,
    // which seeds a default `freshLaunchModeSpec()` (mode='ground') so the
    // sandbox diff panel decomposes per-field instead of splatting a 17-
    // field JSON on the operator's first Page 2.2 click. See
    // J-MIS-LAUNCHMODE-DIFF-SYMMETRY (2026-06-05) closure for the full
    // rationale.
    expect(mission.draft.missionType).toBeNull();
    expect(mission.draft.launchSetup).toBeNull();
    expect(mission.draft.targetType).toBeNull();
    expect(mission.draft.target).toBeNull();
    expect(mission.draft.launchMode).toEqual(freshLaunchModeSpec());

    mission.applyRecommended(SAMPLE_REC);

    expect(mission.draft.missionType).toBe("ballistic");
    expect(mission.draft.launchSetup).toEqual({
      elevation_deg: 10,
      azimuth_mode: "manual",
      azimuth_deg: 90,
      aiming_azimuth_offset_deg: 0,
      window_start: null,
      window_end: null,
    });
    // ground ⇒ default-seeded LaunchModeSpec (mode='ground') — symmetric
    // with the baseline so the per-page diff panel stays clean post-apply
    // (J-MIS-LAUNCHMODE-DIFF-SYMMETRY 2026-06-05).
    expect(mission.draft.launchMode).toEqual({
      ...freshLaunchModeSpec(),
      mode: "ground",
    });
    // ballistic admits a stationary aim-point marker; targetType + target.type
    // stay consistent (no _target_matches 422 — Rule #14 L3b).
    expect(mission.draft.targetType).toBe("stationary");
    expect(mission.draft.target?.type).toBe("stationary");
  });

  it("lands the draft on the baseline converter output (Rule #23 — same mapping)", () => {
    const mission = useSimulationScenarioStore();
    mission.applyRecommended(SAMPLE_REC);
    // The five emitted sections equal the shared converter's output — the SAME
    // converter `useMissionBaseline` uses, so applying = zero phantom diffs.
    expect({
      missionType: mission.draft.missionType,
      launchSetup: mission.draft.launchSetup,
      launchMode: mission.draft.launchMode,
      targetType: mission.draft.targetType,
      target: mission.draft.target,
    }).toEqual(missionSpecToDraft(SAMPLE_REC));
  });

  it("fills every air-release field from the catalog recommendation", () => {
    const mission = useSimulationScenarioStore();
    const airRecommendation: RecommendedMission = {
      ...SAMPLE_REC,
      regime: "glide",
      launch: {
        mode: "air",
        elevation_deg: 0,
        azimuth_deg: 0,
        carrier_altitude_m: 8000,
        carrier_speed_mps: 280,
        carrier_heading_deg: 0,
        carrier_pitch_deg: 0,
        carrier_bank_deg: 0,
        release_pitch_offset_deg: 0,
        release_heading_offset_deg: 0,
        release_separation_mps: 0,
        drop_delay_s: 0,
        launcher_type: "aircraft_pylon",
      },
    };

    mission.applyRecommended(airRecommendation);

    expect(mission.draft.launchMode).toMatchObject({
      mode: "air",
      carrier_altitude_m: 8000,
      carrier_speed_mps: 280,
      carrier_heading_deg: 0,
      carrier_pitch_deg: 0,
      carrier_bank_deg: 0,
      release_pitch_offset_deg: 0,
      release_heading_offset_deg: 0,
      release_separation_mps: 0,
      drop_delay_s: 0,
      launcher_type: "aircraft_pylon",
    });
  });

  it("leaves untouched sections (launchSite/trajectory/environment) alone", () => {
    const mission = useSimulationScenarioStore();
    mission.applyRecommended(SAMPLE_REC);
    // Shallow-merge discipline — only the five mission sections are written.
    expect(mission.draft.launchSite).toBeNull();
    expect(mission.draft.trajectory).toBeNull();
    expect(mission.draft.environment).toBeNull();
    expect(mission.draft.constraints).toBeNull();
    expect(mission.draft.success).toBeNull();
  });

  it("data-collection regime ⇒ none target + null target (Rule #36 no fabrication)", () => {
    const mission = useSimulationScenarioStore();
    mission.applyRecommended({ ...SAMPLE_REC, regime: "data-collection" });
    expect(mission.draft.missionType).toBe("data-collection");
    expect(mission.draft.targetType).toBe("none");
    expect(mission.draft.target).toBeNull();
  });

  it("does NOT auto-apply on store creation (no behaviour change on mount)", () => {
    const mission = useSimulationScenarioStore();
    // Merely creating the store must not apply any recommendation.
    expect(mission.draft.missionType).toBeNull();
    expect(mission.draft.launchSetup).toBeNull();
  });

  it("is a no-op on a signed draft (freeze discipline, GAP F)", () => {
    const mission = useSimulationScenarioStore();
    mission.signedAt = "2026-06-01T00:00:00Z";
    mission.applyRecommended(SAMPLE_REC);
    // update() rejects edits on a signed draft → the draft stays empty.
    expect(mission.draft.missionType).toBeNull();
    expect(mission.draft.targetType).toBeNull();
  });

  // J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — the "apply recommended"
  // path must also propagate launcher_type so the post-apply draft equals
  // the baseline byte-for-byte on this field (else the Page 2.3 diff panel
  // surfaces a false-positive `<unset> → free_body` modification badge the
  // moment the operator visits the page).
  it("propagates launcher_type from rec onto draft.launchMode (J-MIS-LAUNCHER-BASELINE-DEFAULT)", () => {
    const mission = useSimulationScenarioStore();
    const recWithLauncher: RecommendedMission = {
      ...SAMPLE_REC,
      launch: { ...SAMPLE_REC.launch, launcher_type: "free_body" },
    };
    mission.applyRecommended(recWithLauncher);
    expect(mission.draft.launchMode).toEqual({
      ...freshLaunchModeSpec(),
      mode: "ground",
      launcher_type: "free_body",
    });
    // Apply-output equals the converter-output (Rule #23 same mapping)
    // — pins the user's screenshot scenario at the apply path too.
    expect(mission.draft.launchMode).toEqual(
      missionSpecToDraft(recWithLauncher).launchMode,
    );
  });
});
