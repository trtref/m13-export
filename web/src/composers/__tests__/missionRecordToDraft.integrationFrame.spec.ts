// SPDX-License-Identifier: Apache-2.0
//
// GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1 / Phase 2 — the record→draft load path
// must carry the Earth-model field. missionRecordToDraft() rebuilds a draft from
// a persisted SimulationScenarioRecord; a regression that dropped the integrationFrame line
// would silently lose the operator's frame choice on every reload / round-trip.
// This spec pins:
//   (a) an authored 'ecef' record reloads as 'ecef' (not floored to default);
//   (b) an unsigned LEGACY record lacking the key adopts the ECEF system
//       default, while a signed artifact preserves its historical flat-NED
//       meaning;
//   (c) a null draft (no record) yields the fresh default.
//
// @req SR-DSN-SCENARIO-PERSIST-006 Rule #14 Rule #16
import { describe, expect, it } from "vitest";

import { missionRecordToDraft } from "@/composers/missionRecordToDraft";
import { buildTargetPoseForRun } from "@/composers/buildTargetPoseForRun";

describe("missionRecordToDraft — integrationFrame carry", () => {
  it("preserves an authored 'ecef' frame on reload", () => {
    const draft = missionRecordToDraft({
      draft: { missionType: "ballistic", integrationFrame: "ecef" },
    });
    expect(draft.integrationFrame).toBe("ecef");
  });

  it("preserves an authored 'flat_ned' frame on reload", () => {
    const draft = missionRecordToDraft({
      draft: { missionType: "ballistic", integrationFrame: "flat_ned" },
    });
    expect(draft.integrationFrame).toBe("flat_ned");
  });

  it("floors an unsigned legacy record (no key) to the ECEF system default", () => {
    // A draft persisted before the field existed has no integrationFrame.
    const draft = missionRecordToDraft({
      draft: { missionType: "ballistic" },
    });
    expect(draft.integrationFrame).toBe("ecef");
  });

  it("preserves flat-NED meaning for a signed legacy artifact", () => {
    const draft = missionRecordToDraft({
      signedAt: "2026-06-18T00:00:00Z",
      draft: { missionType: "ballistic" },
    });
    expect(draft.integrationFrame).toBe("flat_ned");
  });

  it("yields the fresh default when there is no record at all", () => {
    expect(missionRecordToDraft(null).integrationFrame).toBe("ecef");
    expect(missionRecordToDraft(undefined).integrationFrame).toBe("ecef");
  });
});

describe("missionRecordToDraft — Rule #115 launcher hydration", () => {
  it("repairs a stale server record before it enters the wizard store", () => {
    const draft = missionRecordToDraft({
      draft: {
        launchMode: {
          mode: "ground",
          launcherType: "free_body",
          launcherConfig: {
            tube_length_m: 3.3,
            tube_inner_diameter_m: 2.44,
          },
        },
      },
    });

    expect(draft.launchMode?.launcher_type).toBe("free_body");
    expect(draft.launchMode).not.toHaveProperty("launcher_config");
  });
});

describe("missionRecordToDraft — Rule #115 target hydration", () => {
  it("repairs a stale server target pair before it enters the wizard store", () => {
    const draft = missionRecordToDraft({
      draft: {
        targetType: "moving",
        target: {
          type: "stationary",
          latDeg: 33,
          lonDeg: 35,
          altM: 0,
          facility: "old aim point",
          radiusM: 5,
          cepM: 5,
          totS: null,
        },
      },
    });

    expect(draft.targetType).toBe("moving");
    expect(draft.target).toBeNull();
  });
});

describe("missionRecordToDraft — catalog targetPose authority", () => {
  it("normalizes camelCase server targetPose and keeps it above the derived target", () => {
    const draft = missionRecordToDraft({
      draft: {
        targetType: "stationary",
        target: {
          type: "stationary",
          latDeg: 15.365,
          lonDeg: 44.183333,
          altM: 2275,
          facility: "derived map seed",
          radiusM: 0,
          cepM: 100,
          totS: null,
        },
        targetPose: {
          positionNed: [3500, 0, 0],
        },
      },
    });

    expect(draft.targetPose).toEqual({
      position_ned: [3500, 0, 0],
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
      moving: false,
    });

    const runTarget = buildTargetPoseForRun({
      missionTargetPose: draft.targetPose,
      missionTarget: draft.target,
      missionLaunchSite: null,
      seekerOverride: null,
    });
    expect(runTarget.targetPose?.position_ned).toEqual([3500, 0, 0]);
    expect(runTarget.targetGeodetic).toBeNull();
  });

  it("preserves snake_case motion and maneuver fields", () => {
    const draft = missionRecordToDraft({
      draft: {
        target_pose: {
          position_ned: [3500, 25, -10],
          velocity_ned: [12, 0, 0],
          acceleration_ned: [0, 2, 0],
          moving: true,
          maneuver_kind: "weave",
          maneuver_freq_rad_s: 1.25,
        },
      },
    });

    expect(draft.targetPose).toEqual({
      position_ned: [3500, 25, -10],
      velocity_ned: [12, 0, 0],
      acceleration_ned: [0, 2, 0],
      moving: true,
      maneuver_kind: "weave",
      maneuver_freq_rad_s: 1.25,
    });
  });

  it("fails loudly instead of falling back to a derived target", () => {
    expect(() =>
      missionRecordToDraft({
        draft: {
          targetPose: {
            positionNed: [3500, Number.NaN],
          },
        },
      }),
    ).toThrow(/targetPose\.position_ned.*three finite numbers/);
  });
});

describe("missionRecordToDraft — terrain provenance migration", () => {
  const launchBase = {
    country: null,
    siteName: "Sanaa",
    lat_deg: 15.3694,
    lon_deg: 44.191,
    alt_m: 2255,
    altitudeMode: "ground",
  };

  it("preserves a complete checksum-bound ground lock", () => {
    const draft = missionRecordToDraft({
      draft: {
        launchSite: {
          ...launchBase,
          elevationProvenance: {
            source: "nasa_srtm1_global_cache",
            sourceTile: "N15E044",
            sourceSha256: "a".repeat(64),
            datum: "msl",
            authoritative: true,
            sampledLatDeg: 15.3694,
            sampledLonDeg: 44.191,
            sampledHeightM: 2255,
          },
        },
      },
    });
    expect(draft.launchSite?.altitudeMode).toBe("ground");
    expect(draft.launchSite?.elevationProvenance?.sourceTile).toBe("N15E044");
  });

  it("downgrades a legacy null-checksum placeholder to honest absolute altitude", () => {
    const draft = missionRecordToDraft({
      draft: {
        launchSite: {
          ...launchBase,
          elevationProvenance: {
            source: "legacy",
            sourceTile: null,
            sourceSha256: null,
            datum: "msl",
            authoritative: true,
            sampledLatDeg: 15.3694,
            sampledLonDeg: 44.191,
            sampledHeightM: 2255,
          },
        },
      },
    });
    expect(draft.launchSite?.altitudeMode).toBe("absolute");
    expect(draft.launchSite?.elevationProvenance).toBeNull();
  });
});
