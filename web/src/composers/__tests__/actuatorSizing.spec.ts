import { describe, expect, it } from "vitest";

import {
  prepareActuatorSizingInput,
  verdictLabel,
  verdictTone,
  ActuatorMatchVerdict,
} from "@/composers/actuatorSizing";
import type { HardwareComponentV2 } from "@/types/hardwareConfiguration";

function component(
  overrides: Partial<HardwareComponentV2> = {},
): HardwareComponentV2 {
  return {
    id: "fin-actuator/non-default-servo",
    category: "fin-actuator",
    name: "Non-default servo",
    manufacturer: "Fixture Dynamics",
    mass_g: 83,
    dimensions_mm: [41, 21, 39],
    stats: {
      torque_max_Nm: 7.35,
      rate_max_dps: 512,
      delta_max_deg: 27,
      model_order: 2,
      wn_rad_s: 68.4,
    },
    source_path: "data/components/fin-actuator/non-default-servo.yaml",
    physical_validation_level: "catalog_only",
    runtime_status: "available",
    unavailable_reason: null,
    ...overrides,
  };
}

describe("prepareActuatorSizingInput", () => {
  it("maps complete canonical V2 facts without legacy aliases or defaults", () => {
    expect(
      prepareActuatorSizingInput(component(), {
        hinge_moment_Nm: 2.15,
        control_bandwidth_hz: 4.25,
        torque_safety_factor: 1.72,
        bandwidth_ratio: 4.6,
      }),
    ).toEqual({
      status: "ready",
      componentId: "fin-actuator/non-default-servo",
      capability: {
        torque_max_Nm: 7.35,
        rate_max_dps: 512,
        delta_max_deg: 27,
        model_order: 2,
        tau_servo_s: 0,
        wn_rad_s: 68.4,
        id: "fin-actuator/non-default-servo",
      },
      options: {
        hinge_moment_Nm: 2.15,
        control_bandwidth_hz: 4.25,
        torque_safety_factor: 1.72,
        bandwidth_ratio: 4.6,
      },
    });
  });

  it("accepts strict numeric strings and requires first-order tau dynamics", () => {
    const prepared = prepareActuatorSizingInput(
      component({
        stats: {
          torque_max_Nm: "5.8",
          rate_max_dps: "420",
          delta_max_deg: "24",
          model_order: "1",
          tau_servo_s: "0.028",
        },
      }),
      {
        hinge_moment_Nm: "1.8",
        control_bandwidth_hz: "3.5",
        torque_safety_factor: "1.6",
        bandwidth_ratio: "5.2",
      },
    );

    expect(prepared.status).toBe("ready");
    if (prepared.status !== "ready") throw new Error("fixture should be ready");
    expect(prepared.capability).toMatchObject({
      model_order: 1,
      tau_servo_s: 0.028,
      wn_rad_s: 0,
    });
  });

  it("reports every missing canonical fact instead of emitting zero stand-ins", () => {
    const prepared = prepareActuatorSizingInput(
      component({
        stats: {
          rated_torque_Ncm: 735,
          rate_dps: 512,
          deflection_deg: 27,
        },
      }),
      null,
    );

    expect(prepared.status).toBe("unavailable");
    if (prepared.status !== "unavailable")
      throw new Error("fixture should be unavailable");
    expect(prepared.issues.map(({ fact }) => fact)).toEqual([
      "torque_max_Nm",
      "rate_max_dps",
      "delta_max_deg",
      "hinge_moment_Nm",
      "model_order",
    ]);
  });

  it("rejects invalid dynamics and unavailable catalog entries", () => {
    const prepared = prepareActuatorSizingInput(
      component({
        runtime_status: "unavailable",
        unavailable_reason: "bench source not qualified",
        stats: {
          ...component().stats,
          model_order: 2,
          wn_rad_s: 0,
        },
      }),
      { hinge_moment_Nm: 2.15 },
    );

    expect(prepared.status).toBe("unavailable");
    if (prepared.status !== "unavailable")
      throw new Error("fixture should be unavailable");
    expect(prepared.issues).toEqual(
      expect.arrayContaining([
        { fact: "runtime_status", reason: "invalid" },
        { fact: "wn_rad_s", reason: "invalid" },
      ]),
    );
  });

  it.each(["0x10", "0b10", "Infinity", "1_000", "3.5 Hz"])(
    "rejects non-decimal numeric syntax %s",
    (autopilotBandwidth) => {
      const prepared = prepareActuatorSizingInput(component(), {
        hinge_moment_Nm: 2.15,
        control_bandwidth_hz: autopilotBandwidth,
      });

      expect(prepared.status).toBe("unavailable");
      if (prepared.status !== "unavailable") {
        throw new Error("non-decimal fixture should be unavailable");
      }
      expect(prepared.issues).toContainEqual({
        fact: "autopilot_bandwidth_hz",
        reason: "invalid",
      });
    },
  );

  it("uses the canonical C++ policy defaults without catalog stand-ins", () => {
    const prepared = prepareActuatorSizingInput(component(), {
      hinge_moment_Nm: 2.15,
    });

    expect(prepared.status).toBe("ready");
    if (prepared.status !== "ready") throw new Error("fixture should be ready");
    expect(prepared.options).toEqual({
      hinge_moment_Nm: 2.15,
      control_bandwidth_hz: 0,
      torque_safety_factor: 0,
      bandwidth_ratio: 0,
    });
  });
});

describe("verdict presentation", () => {
  it.each([
    [ActuatorMatchVerdict.Pass, "success", "pass"],
    [ActuatorMatchVerdict.Warn, "warning", "warn"],
    [ActuatorMatchVerdict.Fail, "danger", "fail"],
    [ActuatorMatchVerdict.NotEvaluated, "muted", "not_evaluated"],
  ] as const)(
    "maps verdict %s to a stable tone and label",
    (verdict, tone, label) => {
      expect(verdictTone(verdict)).toBe(tone);
      expect(verdictLabel(verdict)).toBe(label);
    },
  );

  it("fails loudly for an unknown enum representation", () => {
    expect(() => verdictTone({ value: 99 } as never)).toThrow(
      /Invalid actuator verdict/,
    );
    expect(() => verdictLabel(undefined as never)).toThrow(
      /Invalid actuator verdict/,
    );
  });
});
