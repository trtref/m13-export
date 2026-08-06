// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  applyStagePropulsionMassEdit,
  propulsionMassAnchorsKg,
} from "@/composers/stageMassReadiness";
import {
  freshVehicleDraft,
  makeFreshStage,
  type MassPropertiesSpec,
  type StagePropulsionSpec,
} from "@/types/vehicle";

function propulsion(
  name: string,
  dryMassKg: number,
  propellantMassKg: number,
  kind: "solid" | "coast" = "solid",
): StagePropulsionSpec {
  return {
    name,
    kind,
    dry_mass_kg: dryMassKg,
    propellant_mass_kg: propellantMassKg,
    ...(kind === "solid"
      ? {
          solid: {
            nominal_thrust_N: 43_277.18149681533,
            isp_s: 249.3765890543093,
            burn_time_s: 23.55,
          },
        }
      : {}),
  };
}

function massProperties(
  wetMassKg: number,
  dryMassKg: number,
): MassPropertiesSpec {
  return {
    wet: {
      mass_kg: wetMassKg,
      cg_x_m: 2.448802,
      inertia_kgm2: [13.434399, 538.321029, 538.321029],
    },
    dry: {
      mass_kg: dryMassKg,
      cg_x_m: 1.995907,
      inertia_kgm2: [5.450438, 311.273479, 311.273479],
    },
  };
}

function rajDraft() {
  const draft = freshVehicleDraft();
  const intact = makeFreshStage(1);
  intact.name = "booster";
  intact.propulsion = propulsion("booster", 204.64245, 416.748);
  intact.massProperties = massProperties(621.39045, 204.64245);

  const warhead = makeFreshStage(2);
  warhead.name = "warhead";
  warhead.role = "coast";
  warhead.propulsion = propulsion("warhead", 107.745184, 0, "coast");
  warhead.massProperties = massProperties(107.745184, 107.745184);

  draft.missionClass = "two-stage";
  draft.stageMassSemantics = "configuration_snapshots";
  draft.stages = [intact, warhead];
  draft.massProperties = massProperties(621.39045, 204.64245);
  return draft;
}

describe("applyStagePropulsionMassEdit — explicit stage mass semantics", () => {
  it("propagates Raj warhead dry-mass delta into the intact snapshot", () => {
    const draft = rajDraft();
    const editedWarhead = {
      ...draft.stages[1]!.propulsion!,
      dry_mass_kg: 137.745184,
    };

    const result = applyStagePropulsionMassEdit(draft, 1, editedWarhead);
    const intact = propulsionMassAnchorsKg(result.stages[0]!.propulsion)!;
    const warhead = propulsionMassAnchorsKg(result.stages[1]!.propulsion)!;

    expect(warhead.dryKg).toBeCloseTo(137.745184, 9);
    expect(warhead.wetKg).toBeCloseTo(137.745184, 9);
    expect(intact.dryKg).toBeCloseTo(234.64245, 9);
    expect(intact.wetKg).toBeCloseTo(651.39045, 9);
    expect(result.massProperties!.dry.mass_kg).toBeCloseTo(234.64245, 9);
    expect(result.massProperties!.wet.mass_kg).toBeCloseTo(651.39045, 9);
  });

  it("propagates later propellant as carried full mass without changing its dry anchor", () => {
    const draft = rajDraft();
    const editedWarhead = {
      ...draft.stages[1]!.propulsion!,
      kind: "solid" as const,
      propellant_mass_kg: 10,
      solid: {
        nominal_thrust_N: 1_000,
        isp_s: 240,
        burn_time_s: 2,
      },
    };

    const result = applyStagePropulsionMassEdit(draft, 1, editedWarhead);
    const intact = propulsionMassAnchorsKg(result.stages[0]!.propulsion)!;
    const warhead = propulsionMassAnchorsKg(result.stages[1]!.propulsion)!;

    expect(warhead.dryKg).toBeCloseTo(107.745184, 9);
    expect(warhead.wetKg).toBeCloseTo(117.745184, 9);
    expect(intact.dryKg).toBeCloseTo(214.64245, 9);
    expect(intact.wetKg).toBeCloseTo(631.39045, 9);
  });

  it("does not double-apply a direct intact-snapshot edit", () => {
    const draft = rajDraft();
    const editedIntact = {
      ...draft.stages[0]!.propulsion!,
      dry_mass_kg: 209.64245,
    };

    const result = applyStagePropulsionMassEdit(draft, 0, editedIntact);

    expect(result.stages[0]!.propulsion!.dry_mass_kg).toBeCloseTo(209.64245, 9);
    expect(result.stages[1]!.propulsion!.dry_mass_kg).toBeCloseTo(
      107.745184,
      9,
    );
  });

  it("propagates a third snapshot edit through every earlier configuration", () => {
    const draft = rajDraft();
    const terminal = makeFreshStage(3);
    terminal.propulsion = propulsion("terminal", 20, 0, "coast");
    terminal.massProperties = massProperties(20, 20);
    draft.stages[1]!.propulsion = propulsion("middle", 50, 10);
    draft.stages[1]!.massProperties = massProperties(60, 50);
    draft.stages.push(terminal);

    const result = applyStagePropulsionMassEdit(
      draft,
      2,
      propulsion("terminal", 25, 0, "coast"),
    );

    expect(result.stages[0]!.propulsion!.dry_mass_kg).toBeCloseTo(209.64245, 9);
    expect(result.stages[1]!.propulsion!.dry_mass_kg).toBeCloseTo(55, 9);
    expect(result.stages[2]!.propulsion!.dry_mass_kg).toBeCloseTo(25, 9);
  });

  it("keeps component-stack stage edits local", () => {
    const draft = rajDraft();
    draft.stageMassSemantics = "component_stack";
    draft.massProperties = massProperties(
      621.39045 + 107.745184,
      204.64245 + 107.745184,
    );

    const result = applyStagePropulsionMassEdit(
      draft,
      1,
      propulsion("warhead", 137.745184, 0, "coast"),
    );

    expect(result.stages[0]!.propulsion!.dry_mass_kg).toBeCloseTo(204.64245, 9);
    expect(result.stages[1]!.propulsion!.dry_mass_kg).toBeCloseTo(
      137.745184,
      9,
    );
    expect(result.massProperties!.dry.mass_kg).toBeCloseTo(
      204.64245 + 137.745184,
      9,
    );
    expect(result.massProperties!.wet.mass_kg).toBeCloseTo(
      621.39045 + 137.745184,
      9,
    );
  });

  it("keeps the component-stack root total current before every stage has CG/inertia", () => {
    const draft = rajDraft();
    draft.stageMassSemantics = "component_stack";
    draft.stages[1]!.massProperties = null;
    draft.massProperties = massProperties(
      621.39045 + 107.745184,
      204.64245 + 107.745184,
    );

    const result = applyStagePropulsionMassEdit(
      draft,
      1,
      propulsion("warhead", 137.745184, 0, "coast"),
    );

    expect(result.stages[1]!.massProperties).toBeNull();
    expect(result.massProperties!.dry.mass_kg).toBeCloseTo(
      204.64245 + 137.745184,
      9,
    );
    expect(result.massProperties!.wet.mass_kg).toBeCloseTo(
      621.39045 + 137.745184,
      9,
    );
  });
});
