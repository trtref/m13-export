// SPDX-License-Identifier: Apache-2.0
//
// J-MIS.2.3 — catalog `recommended_mission` → wizard `SimulationScenarioDraft` converter.
//
// Locks the mapping contract documented in `composers/missionSpecToDraft.ts`:
//   * a `RecommendedMission` maps onto the five Stage 2 sections it addresses
//     (missionType / launchSetup / launchMode / targetType / target);
//   * EVERY mode ('ground'/'air'/'ship') materialises a full default-seeded
//     LaunchModeSpec with the recommended mode (Rule #23 default seeding —
//     J-MIS-LAUNCHMODE-DIFF-SYMMETRY 2026-06-05 closure for the operator-
//     facing diff hazard: pre-fix 'ground' returned null so Page 2.2's
//     first click splatted a 17-field JSON in the diff panel; symmetric
//     full seed makes baseline + live-draft shape-equal so the diff engine
//     decomposes per-field and only operator edits surface);
//   * the target type is reconciled to the regime (data-collection ⇒ 'none'
//     with a null target — never a 422-inducing stationary/none mismatch);
//   * the launch-site-relative offset is NOT geo-projected (Rule #38).
//
// @req Rule #14 Rule #20 Rule #23 Rule #36 Rule #38 Rule #29 (essential round-trip)
import { describe, expect, it } from "vitest";

import { missionSpecToDraft } from "@/composers/missionSpecToDraft";
import { freshLaunchModeSpec } from "@/types/simulationScenario";
import type { RecommendedMission } from "@/types/simulationScenario";

// A complete, derived, GROUND-launch recommendation (ballistic regime, full
// provenance + acceptance) so the structural round-trip is exercised.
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

// ─── missionSpecToDraft — core mapping ─────────────────────────────────────

describe("missionSpecToDraft — core field mapping", () => {
  it("maps the regime onto missionType", () => {
    expect(missionSpecToDraft(SAMPLE_REC).missionType).toBe("ballistic");
  });

  it("preserves the backend-resolved terrain lock for a ground catalog site", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: {
        ...SAMPLE_REC.launch,
        site: {
          siteName: "BL5",
          country: "YE",
          lat_deg: 15.333333,
          lon_deg: 44.183333,
          alt_m: 2274.004798560012,
          altitude_mode: "ground",
          elevation_provenance: {
            source: "nasa_srtm1_yemen_cache",
            sourceTile: "N15E044",
            sourceSha256:
              "0536b03b8c0ef078f763eef3bb463a9da81e75271425d3f0e3c2ff4489bb00a4",
            datum: "msl",
            resolutionArcsec: 1,
            resolutionM: 30.92222222222222,
            authoritative: true,
            sampledLatDeg: 15.333333,
            sampledLonDeg: 44.183333,
            sampledHeightM: 2274.004798560012,
            geoidUndulationM: -4.709141435772766,
            geoidSource: "egm96_15min_gtx",
          },
        },
      },
    };

    expect(missionSpecToDraft(rec).launchSite).toMatchObject({
      alt_m: 2274.004798560012,
      altitudeMode: "ground",
      elevationProvenance: {
        authoritative: true,
        sampledHeightM: 2274.004798560012,
      },
    });
  });

  it("maps launch attitude/azimuth onto launchSetup, window left null", () => {
    const draft = missionSpecToDraft(SAMPLE_REC);
    expect(draft.launchSetup).toEqual({
      elevation_deg: 10,
      azimuth_mode: "manual",
      azimuth_deg: 90,
      aiming_azimuth_offset_deg: 0,
      window_start: null,
      window_end: null,
    });
  });

  it("preserves a catalog aiming offset as an independent launch field", () => {
    const draft = missionSpecToDraft({
      ...SAMPLE_REC,
      launch: {
        ...SAMPLE_REC.launch,
        azimuth_deg: 67.29016577,
        aiming_azimuth_offset_deg: 0.202296,
      },
    });
    expect(draft.launchSetup?.azimuth_deg).toBeCloseTo(67.29016577, 10);
    expect(draft.launchSetup?.aiming_azimuth_offset_deg).toBeCloseTo(
      0.202296,
      10,
    );
  });

  it("canonicalises a signed catalog heading into LaunchSetup [0, 360)", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: {
        ...SAMPLE_REC.launch,
        mode: "air",
        elevation_deg: -26.4,
        azimuth_deg: -0.06,
        carrier_heading_deg: -0.06,
        carrier_pitch_deg: -26.4,
      },
    };

    const draft = missionSpecToDraft(rec);

    expect(draft.launchSetup?.elevation_deg).toBe(1);
    expect(draft.launchSetup?.azimuth_deg).toBeCloseTo(359.94, 12);
    // The signed carrier attitude remains an air-launch state; only the
    // companion compass LaunchSetup representation is canonicalised.
    expect(draft.launchMode?.carrier_heading_deg).toBe(-0.06);
    expect(draft.launchMode?.carrier_pitch_deg).toBe(-26.4);
  });

  it("emits ONLY the five sections the recommendation addresses", () => {
    const draft = missionSpecToDraft(SAMPLE_REC);
    expect(Object.keys(draft).sort()).toEqual([
      "launchMode",
      "launchSetup",
      "missionType",
      "target",
      "targetType",
    ]);
  });
});

// ─── missionSpecToDraft — launch mode branch (Rule #23 default seeding) ─────

describe("missionSpecToDraft — launch mode", () => {
  it("ground ⇒ a default-seeded LaunchModeSpec with mode=ground (J-MIS-LAUNCHMODE-DIFF-SYMMETRY 2026-06-05)", () => {
    // Pre-fix this returned null as the "legacy ground sentinel". That made
    // the baseline + the live draft shape-asymmetric (baseline `null` vs
    // live `{17 fields}` after Page 2.2's first click), so the diff engine
    // emitted ONE path (`launchMode`) carrying the WHOLE object as JSON.
    // Now both sides share a full LaunchModeSpec → per-field diff only.
    expect(missionSpecToDraft(SAMPLE_REC).launchMode).toEqual({
      ...freshLaunchModeSpec(),
      mode: "ground",
    });
  });

  it("air ⇒ projects the complete catalog release state", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: {
        mode: "air",
        elevation_deg: 3,
        azimuth_deg: 135,
        carrier_altitude_m: 8000,
        carrier_speed_mps: 280,
        carrier_heading_deg: 135,
        carrier_pitch_deg: 3,
        carrier_bank_deg: -4,
        release_pitch_offset_deg: 2,
        release_heading_offset_deg: -1,
        release_separation_mps: 6,
        drop_delay_s: 0.75,
      },
    };
    const draft = missionSpecToDraft(rec);
    expect(draft.launchMode!.mode).toBe("air");
    expect(draft.launchMode).toMatchObject({
      carrier_altitude_m: 8000,
      carrier_speed_mps: 280,
      carrier_heading_deg: 135,
      carrier_pitch_deg: 3,
      carrier_bank_deg: -4,
      release_pitch_offset_deg: 2,
      release_heading_offset_deg: -1,
      release_separation_mps: 6,
      drop_delay_s: 0.75,
    });
  });

  it("level air release keeps mode attitude at 0 but projects a valid persisted launch setup", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: { mode: "air", elevation_deg: 0, azimuth_deg: 135 },
    };

    const draft = missionSpecToDraft(rec);

    expect(draft.launchSetup!.elevation_deg).toBe(1);
    expect(draft.launchMode!.carrier_pitch_deg).toBe(0);
  });

  it("ship ⇒ a LaunchModeSpec seeded with the recommended mode", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: { mode: "ship", elevation_deg: 80, azimuth_deg: 200 },
    };
    const draft = missionSpecToDraft(rec);
    expect(draft.launchMode!.mode).toBe("ship");
    expect(draft.launchMode!.launcher_elevation_deg).toBe(90);
  });
});

// ─── J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — launcher_type seeding ──
//
// User screenshot 2026-06-05: an operator clicking "Free body" (the rocket's
// actual catalog default for Qabthah1) on Page 2.3 generates a false-positive
// `launcher_type: <unset> → free_body` modification badge + a "Reset page"
// button asking them to revert their picked-the-default-value selection.
//
// Root cause: pre-fix `RecommendedMissionLaunch` did not carry
// `launcher_type`, so the baseline `launchMode.launcher_type` was always
// `undefined` even when the catalog declared a Rule #18 default at the
// top-level `launch.launcher_type` YAML block. The diff engine sees
// `undefined vs 'free_body'` ⇒ false-positive `<unset> → free_body`.
//
// These regression tests pin the symmetric forward + inverse + round-trip
// of the new optional field. Backward compat: a rec WITHOUT
// `launcher_type` keeps the legacy `launcher_type=undefined` baseline shape
// (same as before this field landed — no regression). With it, the operator's
// no-op click on the rocket's actual default produces NO diff badge.

describe("missionSpecToDraft — launcher_type seeding (J-MIS-LAUNCHER-BASELINE-DEFAULT)", () => {
  it("rec WITHOUT launcher_type ⇒ baseline launchMode.launcher_type stays undefined", () => {
    // Backward-compat: legacy rec blocks predate the field; the baseline
    // shape stays identical to the pre-fix behaviour so existing
    // wizards / tests are unaffected.
    const draft = missionSpecToDraft(SAMPLE_REC);
    expect(draft.launchMode!.launcher_type).toBeUndefined();
  });

  it("rec WITH launcher_type ⇒ baseline launchMode.launcher_type seeded", () => {
    // The forward fix: when the catalog declares a Rule #18 default, the
    // baseline carries it, so an operator's first click on the picker
    // for the rocket's actual default produces ZERO modification badges.
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: { ...SAMPLE_REC.launch, launcher_type: "free_body" },
    };
    expect(missionSpecToDraft(rec).launchMode).toEqual({
      ...freshLaunchModeSpec(),
      mode: "ground",
      launcher_type: "free_body",
    });
  });

  it("rec WITH launcher_type ⇒ baseline launchMode.launcher_type seeded (non-default archetype)", () => {
    // Pin the wire integrity for every non-trivial archetype the catalog
    // may carry (a regression that drops `aircraft_rail` to `free_body`
    // silently would re-introduce the user's bug for AIM-9 / Hellfire).
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: {
        mode: "air",
        elevation_deg: 90,
        azimuth_deg: 90,
        launcher_type: "aircraft_rail",
      },
    };
    expect(missionSpecToDraft(rec).launchMode!.launcher_type).toBe(
      "aircraft_rail",
    );
  });

  it("rec WITH launcher_config ⇒ preserves the verified release parameters", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      launch: {
        ...SAMPLE_REC.launch,
        launcher_type: "tower",
        launcher_config: {
          tower_height_m: 30,
          trigger: { kind: "time", threshold: 0.01, fallback_time_s: 7 },
        },
      },
    };
    expect(missionSpecToDraft(rec).launchMode).toMatchObject({
      mode: "ground",
      launcher_type: "tower",
      launcher_config: rec.launch.launcher_config,
    });
  });

  it("user screenshot reproduction — Qabthah1-like rec eliminates the false-positive diff", () => {
    // The user's 2026-06-05 screenshot scenario, end-to-end:
    //   1. Operator opens Page 2.3 for a rocket whose recommendation
    //      carries `launcher_type: free_body` (Qabthah1's verified default).
    //   2. Operator clicks the "Free body" card (the rocket's actual
    //      catalog default).
    //   3. The diff panel SHOULD show zero modifications for launchMode
    //      (the live picked value equals the baseline value).
    //
    // Pre-fix: baseline.launchMode.launcher_type was undefined; the live
    // value 'free_body' differed → false-positive diff. Post-fix:
    // baseline.launchMode.launcher_type === 'free_body', the live value
    // equals it, diff is empty.
    const qabthah1LikeRec: RecommendedMission = {
      derived: true,
      derived_at: "2026-06-05T07:05:47Z",
      derived_by: "mission_design_campaign",
      status: "pass",
      archetype: "M-B",
      regime: "ballistic",
      target: { range_m: 4627.5, cross_m: 0, altitude_m: 0 },
      launch: {
        mode: "ground",
        elevation_deg: 35,
        azimuth_deg: 0,
        launcher_type: "free_body",
      },
      acceptance: {
        metric: "cep",
        miss_m: 4.28,
        success_radius_m: 100,
        within_envelope: true,
      },
    };
    const baseline = missionSpecToDraft(qabthah1LikeRec);
    // The operator's "live draft" after clicking Free body on Page 2.3:
    const liveAfterClick = {
      ...baseline.launchMode!,
      launcher_type: "free_body" as const,
    };
    // Baseline + live now agree byte-for-byte on launcher_type → no diff.
    expect(baseline.launchMode!.launcher_type).toBe("free_body");
    expect(liveAfterClick.launcher_type).toBe(
      baseline.launchMode!.launcher_type,
    );
    expect(liveAfterClick).toEqual(baseline.launchMode);
  });
});

// ─── missionSpecToDraft — target marker + regime coupling ──────────────────

describe("missionSpecToDraft — target marker", () => {
  it("preserves an exact catalog NED execution coordinate as targetPose", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      target: {
        ...SAMPLE_REC.target,
        position_ned_m: [217842.136293439, 520517.378889911, 27184.709072055],
      },
    };
    expect(missionSpecToDraft(rec).targetPose).toEqual({
      position_ned: [217842.136293439, 520517.378889911, 27184.709072055],
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
      moving: false,
    });
  });

  it("seeds a stationary marker for a stationary-compatible regime", () => {
    const draft = missionSpecToDraft(SAMPLE_REC);
    expect(draft.targetType).toBe("stationary");
    expect(draft.target).toEqual({
      type: "stationary",
      lat_deg: 0,
      lon_deg: 0,
      alt_m: 0,
      facility: "",
      // Acceptance accuracy is not a physical target footprint. Keeping the
      // footprint unknown prevents a tautological target-entry Hit at 5 m.
      radius_m: 0,
      cep_m: 5, // from acceptance.success_radius_m
      tot_s: null,
    });
  });

  it("keeps targetType and target.type consistent (no _target_matches 422)", () => {
    const draft = missionSpecToDraft(SAMPLE_REC);
    expect(draft.target!.type).toBe(draft.targetType);
  });

  it("does NOT project the launch-relative offset onto geo (Rule #38)", () => {
    // range/cross/altitude are dropped — lat/lon/alt stay at neutral defaults.
    const draft = missionSpecToDraft(SAMPLE_REC);
    const t = draft.target as Extract<
      typeof draft.target,
      { type: "stationary" }
    >;
    expect(t.lat_deg).toBe(0);
    expect(t.lon_deg).toBe(0);
    expect(t.alt_m).toBe(0);
  });

  it("defaults both physical radius and required CEP to 0 when the recommendation has no acceptance", () => {
    const rec: RecommendedMission = { ...SAMPLE_REC, acceptance: null };
    const draft = missionSpecToDraft(rec);
    const t = draft.target as Extract<
      typeof draft.target,
      { type: "stationary" }
    >;
    expect(t.radius_m).toBe(0);
    expect(t.cep_m).toBe(0);
  });

  it("never promotes a catalog accuracy radius into the physical target footprint", () => {
    const qabthah1LikeRec: RecommendedMission = {
      ...SAMPLE_REC,
      acceptance: {
        metric: "cep",
        miss_m: 24.75,
        success_radius_m: 100,
        within_envelope: true,
      },
    };
    const target = missionSpecToDraft(qabthah1LikeRec).target;
    expect(target).toMatchObject({
      type: "stationary",
      radius_m: 0,
      cep_m: 100,
    });
    // The historical measured miss remains recommendation evidence; it is
    // not reinterpreted as either target geometry or a new acceptance limit.
    expect(qabthah1LikeRec.acceptance?.miss_m).toBe(24.75);
  });

  it("intercept regime keeps a stationary marker (intercept admits stationary)", () => {
    const rec: RecommendedMission = { ...SAMPLE_REC, regime: "intercept" };
    const draft = missionSpecToDraft(rec);
    expect(draft.missionType).toBe("intercept");
    expect(draft.targetType).toBe("stationary");
    expect(draft.target!.type).toBe("stationary");
  });

  it("data-collection regime ⇒ targetType none + null target (Rule #36)", () => {
    const rec: RecommendedMission = {
      ...SAMPLE_REC,
      regime: "data-collection",
    };
    const draft = missionSpecToDraft(rec);
    expect(draft.missionType).toBe("data-collection");
    expect(draft.targetType).toBe("none");
    // No fabricated test goals — Page 2.5 bootstraps the NoneTargetSpec.
    expect(draft.target).toBeNull();
  });

  it("carries an unknown regime verbatim and degrades to a stationary marker", () => {
    // Catalog may name a regime ahead of the UI union (Rule #14) — the lookup
    // guard must not crash; it falls through to a stationary marker.
    const rec = {
      ...SAMPLE_REC,
      regime: "hypersonic-skip",
    } as RecommendedMission;
    const draft = missionSpecToDraft(rec);
    expect(draft.missionType).toBe("hypersonic-skip");
    expect(draft.targetType).toBe("stationary");
    expect(draft.target!.type).toBe("stationary");
  });
});

// ─── missionSpecToDraft — purity (Rule #20) ────────────────────────────────

describe("missionSpecToDraft — purity", () => {
  it("returns equal output for the same input on repeated calls", () => {
    expect(missionSpecToDraft(SAMPLE_REC)).toEqual(
      missionSpecToDraft(SAMPLE_REC),
    );
  });

  it("returns a fresh launchSetup object per call (no shared mutable state)", () => {
    const a = missionSpecToDraft(SAMPLE_REC);
    const b = missionSpecToDraft(SAMPLE_REC);
    expect(a.launchSetup).not.toBe(b.launchSetup);
    expect(a.launchSetup).toEqual(b.launchSetup);
  });
});
