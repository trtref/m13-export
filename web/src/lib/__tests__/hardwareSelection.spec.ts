import { describe, expect, it } from "vitest";

import {
  normalizeComponentsConfig,
  vehicleComponentIds,
} from "@/lib/hardwareSelection";

describe("hardwareSelection", () => {
  it("normalizes null vehicle components into the current Stage 6 shape", () => {
    const cfg = normalizeComponentsConfig(null);
    expect(cfg.fc).toBeNull();
    expect(cfg.motors).toEqual([]);
    expect(cfg.finActuators).toEqual([]);
  });

  it("collects vehicle component ids from single and multi-pick slots", () => {
    expect(
      vehicleComponentIds({
        fc: "pixhawk-6x",
        imu: "imu-bmi088",
        motors: ["motor-jbr-1500", null],
        finActuators: ["fin-actuator-pwm-dshot"],
      }),
    ).toEqual([
      "pixhawk-6x",
      "imu-bmi088",
      "motor-jbr-1500",
      "fin-actuator-pwm-dshot",
    ]);
  });
});
