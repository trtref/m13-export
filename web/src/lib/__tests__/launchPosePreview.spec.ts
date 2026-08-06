import { describe, expect, it } from "vitest";
import {
  buildLaunchPosePreview,
  normalizeHeadingDeg,
} from "@/lib/launchPosePreview";
import { freshLaunchModeSpec } from "@/types/simulationScenario";

function expectClose(actual: number, expected: number): void {
  expect(actual).toBeCloseTo(expected, 10);
}

describe("launchPosePreview", () => {
  it("composes a non-default air release in NED", () => {
    const preview = buildLaunchPosePreview({
      ...freshLaunchModeSpec(),
      mode: "air",
      carrier_speed_mps: 120,
      carrier_heading_deg: 90,
      carrier_pitch_deg: 0,
      carrier_bank_deg: 0,
      release_separation_mps: 8,
    })!;

    expectClose(preview.platformVelocityNed.north, 0);
    expectClose(preview.platformVelocityNed.east, 120);
    expectClose(preview.platformVelocityNed.down, 0);
    expect(preview.releaseImpulseNed).toEqual({ north: 0, east: 0, down: 8 });
    expectClose(preview.resultantVelocityNed.east, 120);
    expectClose(preview.resultantVelocityNed.down, 8);
    expectClose(preview.resultantSpeedMps, Math.hypot(120, 8));
  });

  it("changes the air rocket nose with release offsets without changing inherited velocity", () => {
    const base = {
      ...freshLaunchModeSpec(),
      mode: "air" as const,
      carrier_speed_mps: 210,
      carrier_heading_deg: 35,
      carrier_pitch_deg: 4,
      carrier_bank_deg: 12,
    };
    const zeroOffset = buildLaunchPosePreview(base)!;
    const offset = buildLaunchPosePreview({
      ...base,
      release_pitch_offset_deg: 18,
      release_heading_offset_deg: -25,
    })!;

    expect(offset.platformVelocityNed).toEqual(zeroOffset.platformVelocityNed);
    expect(offset.rocketNoseNed).not.toEqual(zeroOffset.rocketNoseNed);
    expect(offset.rocketAttitude.pitchDeg).toBe(22);
    expect(offset.rocketAttitude.headingDeg).toBe(10);
  });

  it("uses heading only for ship translation but launcher attitude for eject", () => {
    const rocked = buildLaunchPosePreview({
      ...freshLaunchModeSpec(),
      mode: "ship",
      vessel_heading_deg: 90,
      vessel_speed_mps: 12,
      vessel_pitch_deg: 20,
      vessel_roll_deg: 30,
      launcher_elevation_deg: 15,
      launcher_azimuth_deg: -30,
      canister_eject_velocity_mps: 40,
    })!;
    const levelTranslation = buildLaunchPosePreview({
      ...freshLaunchModeSpec(),
      mode: "ship",
      vessel_heading_deg: 90,
      vessel_speed_mps: 12,
      vessel_pitch_deg: 0,
      vessel_roll_deg: 0,
      launcher_elevation_deg: 15,
      launcher_azimuth_deg: -30,
      canister_eject_velocity_mps: 40,
    })!;

    expect(rocked.platformVelocityNed).toEqual(
      levelTranslation.platformVelocityNed,
    );
    expectClose(rocked.platformVelocityNed.north, 0);
    expectClose(rocked.platformVelocityNed.east, 12);
    expect(rocked.releaseImpulseNed).not.toEqual(
      levelTranslation.releaseImpulseNed,
    );
    expect(rocked.rocketAttitude).toEqual({
      rollDeg: 30,
      pitchDeg: 35,
      headingDeg: 60,
    });
    expectClose(
      rocked.resultantVelocityNed.north,
      rocked.platformVelocityNed.north + rocked.releaseImpulseNed.north,
    );
    expectClose(
      rocked.resultantVelocityNed.east,
      rocked.platformVelocityNed.east + rocked.releaseImpulseNed.east,
    );
    expectClose(
      rocked.resultantVelocityNed.down,
      rocked.platformVelocityNed.down + rocked.releaseImpulseNed.down,
    );
  });

  it("supports zero velocity and zero impulse without inventing a direction", () => {
    const preview = buildLaunchPosePreview({
      ...freshLaunchModeSpec(),
      mode: "air",
      carrier_speed_mps: 0,
      release_separation_mps: 0,
    })!;

    expect(preview.platformVelocityNed).toEqual({ north: 0, east: 0, down: 0 });
    expect(preview.releaseImpulseNed).toEqual({ north: 0, east: 0, down: 0 });
    expect(preview.resultantSpeedMps).toBe(0);
  });

  it("normalizes displayed headings and replaces non-finite inputs deterministically", () => {
    expect(normalizeHeadingDeg(-30)).toBe(330);
    expect(normalizeHeadingDeg(725)).toBe(5);
    expect(normalizeHeadingDeg(Number.NaN)).toBe(0);

    const preview = buildLaunchPosePreview({
      ...freshLaunchModeSpec(),
      mode: "ship",
      vessel_heading_deg: Number.POSITIVE_INFINITY,
      vessel_speed_mps: Number.NaN,
      canister_eject_velocity_mps: Number.NEGATIVE_INFINITY,
    })!;
    expect(preview.platformAttitude.headingDeg).toBe(0);
    expect(preview.platformSpeedMps).toBe(0);
    expect(preview.releaseImpulseMps).toBe(0);
    expect(
      Object.values(preview.resultantVelocityNed).every(Number.isFinite),
    ).toBe(true);
  });

  it("returns no air/ship visual state for the ground default", () => {
    expect(buildLaunchPosePreview(freshLaunchModeSpec())).toBeNull();
  });
});
