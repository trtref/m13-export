import { describe, expect, it } from "vitest";

import {
  applyGncDesignCase,
  designCaseHasPhysicalOverrides,
  generateGncCampaignCases,
  type GncDesignCaseDraft,
} from "@/composers/gncDesignCase";

const design: GncDesignCaseDraft = {
  enabled: true,
  caseId: "pitch-34",
  label: "Pitch 34",
  campaignId: null,
  launchPitchDeg: 34,
  launchHeadingDeg: null,
  launchAltitudeM: 150,
  targetPositionNed: [3500, 100, -20],
  windNed: [null, null, null],
};

describe("GNC design case projection", () => {
  it("distinguishes authored physical values from the activation switch", () => {
    expect(designCaseHasPhysicalOverrides({ ...design, enabled: false })).toBe(true);
  });
  it("applies identical metadata and plant inputs without mutating the base", () => {
    const base = {
      launch_pitch_deg: 33,
      launch_altitude_hae_m: 201,
      target_geodetic: {
        lat_deg: 1,
        lon_deg: 2,
        altitude_m: 3,
        altitude_reference: "msl" as const,
      },
    };
    const run = applyGncDesignCase(base, design);
    expect(run.launch_pitch_deg).toBe(34);
    expect(run.launch_altitude_hae_m).toBeNull();
    expect(run.target_pose?.position_ned).toEqual([3500, 100, -20]);
    expect(run.target_geodetic).toBeNull();
    expect(run.design_case?.target_position_ned).toEqual(
      run.target_pose?.position_ned,
    );
    expect(run.run_purpose).toBe("gnc_design");
    expect(base.launch_pitch_deg).toBe(33);
  });

  it("labels composition with faults as robustness, not nominal design", () => {
    const run = applyGncDesignCase(
      { actuator_faults: {} },
      design,
    );
    expect(run.run_purpose).toBe("gnc_robustness");
  });

  it("generates a deterministic bounded pitch-altitude campaign", () => {
    const cases = generateGncCampaignCases(
      design,
      { min: 30, max: 34, step: 2 },
      { min: 0, max: 100, step: 100 },
    );
    expect(cases).toHaveLength(6);
    expect(cases[0]?.caseId).toBe("p30-h0");
    expect(cases.at(-1)?.caseId).toBe("p34-h100");
    expect(() =>
      generateGncCampaignCases(
        design,
        { min: 1, max: 90, step: 1 },
        { min: 0, max: 1000, step: 10 },
      ),
    ).toThrow(/exceeds 64/);
  });
});
