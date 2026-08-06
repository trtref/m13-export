import { describe, expect, it } from "vitest";

import { buildRunRequestPayload } from "@/api/sim";
import { DEFAULT_INTEGRATION_FRAME, freshSimulationScenarioDraft } from "@/types/simulationScenario";
import {
  DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
  resolveEarthRotationMode,
} from "@/types/sim";

describe("system-owned Earth-model default", () => {
  it("seeds new UI drafts with ECEF", () => {
    expect(DEFAULT_INTEGRATION_FRAME).toBe("ecef");
    expect(freshSimulationScenarioDraft().integrationFrame).toBe("ecef");
  });

  it("serializes omission and null as ECEF, never hidden flat-NED", () => {
    expect(buildRunRequestPayload({}).integration_frame).toBe("ecef");
    expect(
      buildRunRequestPayload({ integration_frame: null }).integration_frame,
    ).toBe("ecef");
    expect(buildRunRequestPayload({}).round_earth_gravity_model).toBe(
      "firing_frame_j2",
    );
    expect(DEFAULT_ROUND_EARTH_GRAVITY_MODEL).toBe("firing_frame_j2");
  });

  it("preserves an explicit flat-NED compatibility choice", () => {
    expect(
      buildRunRequestPayload({ integration_frame: "flat_ned" }),
    ).toMatchObject({
      integration_frame: "flat_ned",
      round_earth_gravity_model: null,
    });
  });

  it("preserves an explicit WGS-84 J2 alternative on ECEF", () => {
    expect(
      buildRunRequestPayload({
        integration_frame: "ecef",
        round_earth_gravity_model: "wgs84_j2",
      }).round_earth_gravity_model,
    ).toBe("wgs84_j2");
  });

  it("derives full rotation from ECEF despite stale standalone settings", () => {
    expect(resolveEarthRotationMode("ecef", "off")).toBe("full");
    expect(resolveEarthRotationMode("ecef", "coriolis")).toBe("full");
    expect(resolveEarthRotationMode(null, "off")).toBe("full");
  });

  it("allows only off/Coriolis as standalone flat-NED modes", () => {
    expect(resolveEarthRotationMode("flat_ned", "off")).toBe("off");
    expect(resolveEarthRotationMode("flat_ned", "coriolis")).toBe("coriolis");
    expect(resolveEarthRotationMode("flat_ned", "full")).toBe("off");
  });
});
