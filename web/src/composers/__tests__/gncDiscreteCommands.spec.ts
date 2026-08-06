import { describe, expect, it } from "vitest";

import {
  assertGncDiscreteCommandsMatchVehicle,
  deriveGncDiscreteCommands,
  initializeGncDiscreteCommands,
  resolveGncDiscreteCommandsForRun,
} from "@/composers/gncDiscreteCommands";
import type { VehicleDraft } from "@/types/vehicle";

describe("GNC discrete command design", () => {
  it("derives every sequential boundary from Vehicle Design", () => {
    const vehicle = {
      stages: [{}, {}],
    } as unknown as VehicleDraft;

    expect(deriveGncDiscreteCommands(vehicle)).toEqual({
      schemaVersion: "m13.gnc-discrete-commands.v2",
      transitions: [
        {
          stageNumber: 1,
          separationTrigger: "condition_set",
          conditions: {
            operator: "any",
            minimumStageElapsedS: 5,
            dynamicPressureBelowPa: 3000,
            elapsedTimeAtLeastS: 80,
            verticalVelocityBelowMS: 0,
            burnoutEnabled: false,
          },
          sequence: {
            stopControlToBeltS: 0.03,
            beltToPushS: 0.05,
            pushToSeparationS: 0,
          },
          ignitionDelayS: 0.226,
        },
      ],
    });
  });

  it("upgrades only an absent or legacy-empty command section", () => {
    const vehicle = { stages: [{}, {}] } as unknown as VehicleDraft;
    const seeded = initializeGncDiscreteCommands(null, vehicle);
    expect(seeded.transitions).toHaveLength(1);
    expect(
      initializeGncDiscreteCommands(
        { schemaVersion: "m13.gnc-discrete-commands.v2", transitions: [] },
        vehicle,
      ).transitions,
    ).toHaveLength(1);

    seeded.transitions[0].ignitionDelayS = 0.4;
    expect(initializeGncDiscreteCommands(seeded, vehicle)).toBe(seeded);
    expect(seeded.transitions[0].ignitionDelayS).toBe(0.4);
  });

  it("fails loudly when the signed command topology no longer matches Vehicle", () => {
    expect(() =>
      assertGncDiscreteCommandsMatchVehicle({
        schemaVersion: "m13.gnc-discrete-commands.v2",
        transitions: [
          {
            stageNumber: 1,
            separationTrigger: "burnout",
            conditions: null,
            sequence: {
              stopControlToBeltS: 0.03,
              beltToPushS: 0.05,
              pushToSeparationS: 0,
            },
            ignitionDelayS: 0,
          },
        ],
      }, { stages: [{}] } as unknown as VehicleDraft),
    ).toThrow(/describe 1 stage boundaries.*requires 0/i);

    expect(() =>
      assertGncDiscreteCommandsMatchVehicle({
        schemaVersion: "m13.gnc-discrete-commands.v2",
        transitions: [],
      }, { stages: [{}, {}] } as unknown as VehicleDraft),
    ).toThrow(/describe 0 stage boundaries.*requires 1/i);
  });

  it("seeds editable legacy drafts but never repairs a signed artifact implicitly", () => {
    const vehicle = { stages: [{}, {}] } as unknown as VehicleDraft;

    expect(
      resolveGncDiscreteCommandsForRun(null, vehicle, false).transitions,
    ).toHaveLength(1);
    expect(() =>
      resolveGncDiscreteCommandsForRun(null, vehicle, true),
    ).toThrow(/not configured.*fork/i);
  });
});
