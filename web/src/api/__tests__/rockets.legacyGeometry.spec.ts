import { existsSync, readdirSync, readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import { parseRocketYaml } from "../rockets";
import { buildRocket, disposeRocket } from "@/composers/buildRocket";
import { vehicleDraftFromSpec } from "@/composers/specToDraft";
import { vehicleDraftToDesignSpec } from "@/composers/draftToDesignSpec";

function catalogYaml(id: string): string {
  return readFileSync(
    new URL(
      `../../../public/data/rocket_models/${id}/rocket_properties.yaml`,
      import.meta.url,
    ),
    "utf8",
  );
}

const catalogCanardIds = readdirSync(
  new URL("../../../public/data/rocket_models/", import.meta.url),
  { withFileTypes: true },
)
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name)
  .filter((id) =>
    existsSync(
      new URL(
        `../../../public/data/rocket_models/${id}/rocket_properties.yaml`,
        import.meta.url,
      ),
    ),
  )
  .filter((id) =>
    /^\s*fin_location_kind:\s*canard\s*$/m.test(catalogYaml(id)),
  )
  .sort();

describe("parseRocketYaml — legacy geometry inference", () => {
  it("keeps every unauthored catalog canard on the compact shared planform", () => {
    expect(catalogCanardIds.length).toBeGreaterThan(0);

    for (const id of catalogCanardIds) {
      const rocket = parseRocketYaml(catalogYaml(id), id);
      const canard = rocket.canardFins;
      expect(canard, id).not.toBeNull();
      expect(canard!.root_chord_m, id).toBeLessThanOrEqual(
        rocket.ref_diameter_m * 2,
      );
      expect(canard!.tip_chord_m, id).toBeCloseTo(
        canard!.root_chord_m * 0.6,
        12,
      );
      expect(canard!.span_m, id).toBeCloseTo(
        rocket.ref_diameter_m * 0.6,
        12,
      );
      expect(canard!.sweep_deg, id).toBe(25);
    }
  });

  it("does not invent Qabthah1 mid-body wings when the catalog has no wing_set", () => {
    const spec = parseRocketYaml(
      `
schema_version:
  major: 2
  minor: 3
meta:
  id: Qabthah1
  display_name: Qabthah1
  family: tactical_missile
geometry:
  length_m: 1.094
  diameter_m: 0.13
  wall_thickness_m: 0.002
mass:
  mass_dry_kg: 12.7
  mass_propellant_kg: 2.8
stages:
  - stage_id: main
    solid:
      nozzle_exit_area_m2: 0.0008
`,
      "Qabthah1",
    );

    expect(spec.wing_set).toBeNull();
    expect(spec.midBodyFins).toBeNull();
    expect(spec.tailFins).not.toBeNull();
  });

  it("renders Qabthah1 catalog wing_set as library-card mid-body wings", () => {
    const spec = parseRocketYaml(catalogYaml("Qabthah1"), "Qabthah1");

    expect(spec.wing_set).toEqual({
      count: 4,
      root_chord_m: 0.151,
      tip_chord_m: 0.14,
      span_m: 0.231,
      sweep_deg: 0,
      position_from_nose_m: 0.5,
      incidence_deg: 0,
      aero_active: false,
    });
    expect(vehicleDraftFromSpec(spec).frame?.wingSet).toEqual(spec.wing_set);
    expect(spec.midBodyFins).not.toBeNull();
    expect(spec.midBodyFins!.count).toBe(4);
    expect(spec.midBodyFins!.root_chord_m).toBeCloseTo(0.151, 9);
    expect(spec.midBodyFins!.tip_chord_m).toBeCloseTo(0.14, 9);
    expect(spec.midBodyFins!.span_m).toBeCloseTo(0.231 / 2, 9);
    expect(spec.midBodyFins!.sweep_deg).toBe(0);
    expect(spec.midBodyFins!.position_from_tail_m).toBeCloseTo(1.094 - 0.5, 9);
    expect(spec.midBodyFins!.roll_phase_rad).toBeCloseTo(Math.PI / 4, 9);
  });

  it("parses generated multi-stage YAMLs with duplicate recommended_gnc blocks", () => {
    const exocet = parseRocketYaml(
      catalogYaml("exocet_mm40_lite"),
      "exocet_mm40_lite",
    );
    const meteor = parseRocketYaml(catalogYaml("meteor_lite"), "meteor_lite");

    expect(exocet._v2?.stages).toHaveLength(2);
    expect(exocet.stage_geometries).toHaveLength(2);
    expect(exocet._v2?.recommended_gnc?.derived_at).toBe(
      "2026-07-02T19:19:12Z",
    );

    expect(meteor._v2?.stages).toHaveLength(2);
    expect(meteor.stage_geometries).toHaveLength(2);
    expect(meteor._v2?.recommended_gnc?.derived_at).toBe(
      "2026-07-02T19:19:12Z",
    );
  });

  it("renders the Raj shared canard→tail hardware once on the intact vehicle", () => {
    const spec = parseRocketYaml(
      catalogYaml("rocket_canard_warhead_raj"),
      "rocket_canard_warhead_raj",
    );

    expect(spec.fin_location).toBe("canard");
    expect(spec.tailFins).toBeNull();
    expect(spec.canardFins).not.toBeNull();
    expect(spec.stage_geometries?.map((stage) => stage.fin_set_id)).toEqual([
      "warhead_control_fins",
      "warhead_control_fins",
    ]);

    const built = buildRocket(spec);
    try {
      const physicalFinSlots: Array<{ slot?: string; axialBase?: number }> = [];
      built.group.traverse((node) => {
        const slot = node.userData?.__partSlot as
          | { slot?: string; axialBase?: number }
          | undefined;
        if (slot?.slot === "canardFins" || slot?.slot === "tailFins") {
          physicalFinSlots.push(slot);
        }
      });
      expect(physicalFinSlots).toHaveLength(4);
      expect(physicalFinSlots.every((slot) => slot.slot === "canardFins")).toBe(
        true,
      );
      expect(new Set(physicalFinSlots.map((slot) => slot.axialBase)).size).toBe(
        1,
      );
    } finally {
      disposeRocket(built.group);
    }
  });

  it.each([
    ["tail", true, false],
    ["canard", false, true],
    ["both", true, true],
  ] as const)(
    "honours the catalog fin_location=%s physical-set truth table",
    (finLocation, hasTail, hasCanard) => {
      const spec = parseRocketYaml(
        `
schema_version: {major: 2, minor: 1}
meta: {id: fin-truth-${finLocation}, display_name: Fin truth, family: tactical_missile}
geometry:
  length_m: 2.0
  diameter_m: 0.2
  fin_location_kind: ${finLocation}
mass: {mass_dry_kg: 10, mass_propellant_kg: 5}
stages:
  - stage_id: main
    propellant: solid
`,
        `fin-truth-${finLocation}`,
      );

      expect(spec.tailFins !== null).toBe(hasTail);
      expect(spec.canardFins !== null).toBe(hasCanard);
    },
  );

  it("keeps SAIER canard-only geometry and authored GOZ CG identical through YAML → draft → WASM", () => {
    const rocket = parseRocketYaml(
      catalogYaml("rocket_canard_single_Sa_r"),
      "rocket_canard_single_Sa_r",
    );

    expect(rocket.name).toBe("SAIER");
    expect(rocket.fin_location).toBe("canard");
    expect(rocket.tailFins).toBeNull();
    expect(rocket.canardFins).not.toBeNull();

    const noseLength = Math.min(
      rocket.ref_length_m * 0.25,
      rocket.ref_diameter_m * 5,
    );
    const bodyLength = rocket.ref_length_m - noseLength;
    const rootChord = Math.min(bodyLength * 0.1, rocket.ref_diameter_m * 2);
    const semiSpan = rocket.ref_diameter_m * 0.6;
    const positionFromNose = 1.106;
    const canard = rocket.canardFins!;
    expect(canard.root_chord_m).toBeCloseTo(rootChord, 12);
    expect(canard.tip_chord_m).toBeCloseTo(rootChord * 0.6, 12);
    expect(canard.span_m).toBeCloseTo(semiSpan, 12);
    expect(canard.sweep_deg).toBe(25);
    expect(canard.thickness_m).toBeCloseTo(rocket.ref_diameter_m * 0.025, 12);
    expect(canard.position_from_tail_m).toBeCloseTo(
      rocket.ref_length_m - positionFromNose,
      12,
    );

    const draft = vehicleDraftFromSpec(rocket);
    const design = vehicleDraftToDesignSpec(draft)!;
    expect(draft.massProperties?.wet.cg_x_m).toBeCloseTo(3.337, 12);
    expect(draft.massProperties?.dry.cg_x_m).toBeCloseTo(2.808, 12);
    expect(design.xcg_full_m).toBeCloseTo(3.337, 12);
    expect(design.xcg_dry_m).toBeCloseTo(2.808, 12);
    expect(design.fins_tail.count).toBe(0);
    expect(design.fins_canard.count).toBe(4);
    expect(design.fins_canard.root_chord_m).toBeCloseTo(rootChord, 12);
    expect(design.fins_canard.position_from_nose_m).toBeCloseTo(
      positionFromNose,
      12,
    );
  });
});
