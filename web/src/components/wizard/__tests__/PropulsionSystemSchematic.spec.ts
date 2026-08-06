// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Rule #114 mount proof: propulsion.stage.kind_architecture is spatial /
// geometric information and must reach a shape-preserving conceptual cutaway.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, shallowMount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { nextTick, ref } from "vue";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import type {
  PropulsionMode,
  StageKind,
  StagePreviewInput,
} from "@/api/propulsionPreview";
import PropulsionComposerPane from "@/components/wizard/PropulsionComposerPane.vue";
import PropulsionSystemSchematic from "@/components/wizard/PropulsionSystemSchematic.vue";
import { createPropulsionInspectionGlb } from "@/components/wizard/propulsionInspectionGlb";
import { useI18n } from "@/i18n/useI18n";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { makeFreshStage } from "@/types/vehicle";

vi.mock("@/api/propulsionPreview", async () => {
  const actual = await vi.importActual<
    typeof import("@/api/propulsionPreview")
  >("@/api/propulsionPreview");
  return {
    ...actual,
    previewPropulsion: vi.fn(async () => ({
      stages: [],
      total_delta_v_mps: 0,
      total_burn_time_s: 0,
      total_propellant_kg: 0,
      total_initial_mass_kg: 0,
      bindings_ok: true,
    })),
  };
});

vi.mock("@/composers/loadCatalogPropulsion", async () => {
  const actual = await vi.importActual<
    typeof import("@/composers/loadCatalogPropulsion")
  >("@/composers/loadCatalogPropulsion");
  return {
    ...actual,
    fetchThrustCurveDataByRef: vi.fn(async () => ({
      points: [
        { t_s: 0, thrust_N: 0, mdot_kg_s: null },
        { t_s: 1, thrust_N: 100, mdot_kg_s: null },
      ],
      summary: {
        burn_time_s: 1,
        peak_thrust_N: 100,
        avg_thrust_N: 50,
        total_impulse_Ns: 50,
      },
    })),
  };
});

const KINDS: StageKind[] = [
  "solid",
  "liquid",
  "hybrid",
  "turbofan",
  "turbojet",
  "ramjet",
  "scramjet",
  "coast",
];

interface GlbInspectionJson {
  materials: Array<{
    name?: string;
    alphaMode?: string;
    pbrMetallicRoughness?: {
      baseColorFactor?: number[];
      metallicFactor?: number;
      roughnessFactor?: number;
    };
  }>;
  meshes: Array<{
    primitives: Array<{
      attributes: { POSITION: number; NORMAL: number };
      indices: number;
      material: number;
    }>;
  }>;
  accessors: Array<{
    count: number;
    type: "SCALAR" | "VEC3";
    min?: number[];
    max?: number[];
  }>;
}

function decodeGlbJson(payload: ArrayBuffer): GlbInspectionJson {
  const view = new DataView(payload);
  expect(view.getUint32(0, true)).toBe(0x46546c67);
  expect(view.getUint32(4, true)).toBe(2);
  const jsonLength = view.getUint32(12, true);
  const jsonType = view.getUint32(16, true);
  expect(jsonType).toBe(0x4e4f534a);
  return JSON.parse(
    new TextDecoder().decode(new Uint8Array(payload, 20, jsonLength)).trim(),
  ) as GlbInspectionJson;
}

function countPositionVertices(json: GlbInspectionJson): number {
  return json.meshes.reduce(
    (meshSum, mesh) =>
      meshSum +
      mesh.primitives.reduce((primitiveSum, primitive) => {
        const accessor = json.accessors[primitive.attributes.POSITION];
        return primitiveSum + (accessor?.count ?? 0);
      }, 0),
    0,
  );
}

function materialBounds(
  json: GlbInspectionJson,
  materialName: string,
): { min: number[]; max: number[] } {
  const materialIndex = json.materials.findIndex(
    (material) => material.name === materialName,
  );
  expect(materialIndex).toBeGreaterThanOrEqual(0);
  const accessors = json.meshes.flatMap((mesh) =>
    mesh.primitives
      .filter((primitive) => primitive.material === materialIndex)
      .map((primitive) => json.accessors[primitive.attributes.POSITION]),
  );
  expect(accessors.length).toBeGreaterThan(0);
  return {
    min: [0, 1, 2].map((axis) =>
      Math.min(...accessors.map((accessor) => accessor?.min?.[axis] ?? 0)),
    ),
    max: [0, 1, 2].map((axis) =>
      Math.max(...accessors.map((accessor) => accessor?.max?.[axis] ?? 0)),
    ),
  };
}

function stageInput(mode: PropulsionMode = "manual"): StagePreviewInput {
  return {
    name: "Sustainer",
    kind: "solid",
    dry_mass_kg: 10,
    propellant_mass_kg: 4,
    propulsion_mode: mode,
    thrust_curve_ref: mode === "curve" ? "test/thrust_curve.csv" : null,
    solid: {
      nominal_thrust_N: 1000,
      isp_s: 240,
      burn_time_s: 4,
    },
  };
}

describe("PropulsionSystemSchematic", () => {
  afterEach(() => {
    useI18n().setLocale("en");
  });

  it.each(KINDS)(
    "renders the shared shape-adequate schematic for %s",
    async (kind) => {
      const wrapper = mount(PropulsionSystemSchematic, {
        props: { kind, stageName: "Sustainer" },
      });

      expect(
        wrapper
          .get('[data-testid="propulsion-system-schematic"]')
          .attributes("data-kind"),
      ).toBe(kind);
      expect(
        wrapper
          .get(`[data-testid="propulsion-schematic-kind-${kind}"]`)
          .attributes("aria-labelledby"),
      ).toBeTruthy();
      expect(wrapper.get("title").text()).toContain("Sustainer");
      expect(
        wrapper
          .get('[data-testid="propulsion-schematic-facts"]')
          .findAll(".fact-row"),
      ).toHaveLength(3);
    },
  );

  it("changes the architecture state and accessible label with the selected kind", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "solid", stageName: "Booster" },
    });
    expect(wrapper.get("title").text()).toContain("Solid");
    expect(wrapper.find('[data-testid="schematic-solid-grain"]').exists()).toBe(
      true,
    );

    await wrapper.setProps({ kind: "liquid" });
    expect(wrapper.get("title").text()).toContain("Liquid");
    expect(wrapper.find('[data-testid="schematic-solid-grain"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="schematic-liquid-tanks"]').exists(),
    ).toBe(true);
  });

  it("renders representative architecture-specific geometry", () => {
    const parts: Array<[StageKind, string]> = [
      ["solid", "schematic-solid-grain"],
      ["liquid", "schematic-liquid-tanks"],
      ["hybrid", "schematic-hybrid-grain"],
      ["turbofan", "schematic-turbofan-bypass"],
      ["turbojet", "schematic-turbojet-compressor"],
      ["ramjet", "schematic-ramjet-diffuser"],
      ["scramjet", "schematic-scramjet-ramp"],
      ["coast", "schematic-coast-empty-stage"],
    ];

    for (const [kind, testId] of parts) {
      const wrapper = mount(PropulsionSystemSchematic, {
        props: { kind, stageName: "Stage 1" },
      });
      expect(wrapper.find(`[data-testid="${testId}"]`).exists()).toBe(true);
      wrapper.unmount();
    }
  });

  it("shows an explicitly empty coast stage without a nozzle or thrust plume", () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "coast", stageName: "Glide body" },
    });

    expect(
      wrapper.find('[data-testid="propulsion-coast-stage"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="propulsion-cesium-viewer"]').exists(),
    ).toBe(false);
    expect(wrapper.text()).toContain("NO MOTOR INSTALLED");
    expect(
      wrapper.find('[data-testid="schematic-coast-empty-stage"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="schematic-no-motor-marker"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="schematic-nozzle"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="schematic-thrust-plume"]').exists(),
    ).toBe(false);
  });

  it("lets operators select an inspection fact on the realistic engine plate", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "liquid", stageName: "Sustainer" },
    });
    const facts = wrapper
      .get('[data-testid="propulsion-schematic-facts"]')
      .findAll(".fact-row");

    expect(facts[0].attributes("aria-pressed")).toBe("true");
    expect(facts[1].attributes("aria-pressed")).toBe("false");
    expect(
      wrapper
        .get('[data-testid="propulsion-system-schematic"]')
        .attributes("data-inspection-component"),
    ).toBe("full-system");

    await facts[1].trigger("click");

    expect(facts[0].attributes("aria-pressed")).toBe("false");
    expect(facts[1].attributes("aria-pressed")).toBe("true");
    expect(
      wrapper
        .get('[data-testid="propulsion-system-schematic"]')
        .attributes("data-inspection-component"),
    ).toBe("component-2");
  });

  it("drives a real three-zone inspection state for the hybrid architecture", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "hybrid", stageName: "Sustainer" },
    });
    const facts = wrapper
      .get('[data-testid="propulsion-schematic-facts"]')
      .findAll(".fact-row");

    await facts[0].trigger("click");
    expect(
      wrapper
        .get('[data-testid="propulsion-system-schematic"]')
        .attributes("data-inspection-component"),
    ).toBe("component-1");

    await facts[1].trigger("click");
    expect(facts[1].attributes("aria-pressed")).toBe("true");
    expect(
      wrapper
        .get('[data-testid="propulsion-system-schematic"]')
        .attributes("data-inspection-component"),
    ).toBe("component-2");

    await facts[2].trigger("click");
    expect(facts[2].attributes("aria-pressed")).toBe("true");
    expect(
      wrapper
        .get('[data-testid="propulsion-system-schematic"]')
        .attributes("data-inspection-component"),
    ).toBe("component-3");
  });

  it("drives inlet, core, and exhaust inspection states for the turbofan", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "turbofan", stageName: "Sustainer" },
    });
    const facts = wrapper
      .get('[data-testid="propulsion-schematic-facts"]')
      .findAll(".fact-row");

    for (const [index, expectedState] of [
      [0, "component-1"],
      [1, "component-2"],
      [2, "component-3"],
    ] as const) {
      await facts[index].trigger("click");
      expect(facts[index].attributes("aria-pressed")).toBe("true");
      expect(
        wrapper
          .get('[data-testid="propulsion-system-schematic"]')
          .attributes("data-inspection-component"),
      ).toBe(expectedState);
    }

    const source = readFileSync(
      resolve(__dirname, "../PropulsionSystemSchematic.vue"),
      "utf8",
    );
    expect(source).toContain('if (kind === "turbofan"');
    expect(source).toContain("return [-4.58, 0, -0.04]");
    expect(source).toContain("return [3.82, 0, -0.08]");
    expect(source).toContain("[12.4, 12.2, 12.4]");
  });

  it("uses a Cesium-loaded procedural GLB/PBR model for powered stages", () => {
    const source = readFileSync(
      resolve(__dirname, "../PropulsionSystemSchematic.vue"),
      "utf8",
    );

    expect(source).toContain("C.Model.fromGltfAsync");
    expect(source).toContain("createPropulsionInspectionGlbUrl");
    expect(source).toContain("LOCAL GLB/PBR MODEL");
    expect(source).toContain("controls.enableZoom = false");
    expect(source).toContain('@wheel.capture.prevent.stop="handleWheelZoom"');
    expect(source).toContain("CAMERA_ZOOM_MIN_RANGE_M");
    expect(source).toContain("CAMERA_ZOOM_MAX_RANGE_M");
    expect(source).toContain("componentInspectionActive");
    expect(source).toContain("if (activeFact.value === 1)");
    expect(source).not.toContain("<img");
    expect(source).not.toContain("hotspot-pin");
    expect(source).not.toContain("active-reticle");
  });

  it("generates a binary glTF with PBR materials for the engine body", () => {
    const payload = createPropulsionInspectionGlb("liquid");
    const json = decodeGlbJson(payload);

    expect(json.meshes[0]?.primitives.length).toBeGreaterThan(4);
    expect(
      json.materials.some((material) => material.alphaMode === "BLEND"),
    ).toBe(true);
    expect(
      json.materials.some(
        (material) =>
          (material.pbrMetallicRoughness?.metallicFactor ?? 0) >= 0.55,
      ),
    ).toBe(true);
  });

  it("keeps the liquid engine as a deterministic twin-tank/feed/chamber/bell cutaway", () => {
    const payload = createPropulsionInspectionGlb("liquid");
    const rebuiltPayload = createPropulsionInspectionGlb("liquid");
    const json = decodeGlbJson(payload);
    const materialNames = json.materials.map((material) => material.name);

    expect(countPositionVertices(json)).toBeGreaterThan(55_000);
    expect(json.meshes[0]?.primitives.length).toBeGreaterThanOrEqual(16);
    expect(materialNames).toEqual(
      expect.arrayContaining([
        "cold brushed nickel oxidizer pressure vessel",
        "restrained cyan oxidizer inspection volume",
        "warm titanium fuel pressure vessel",
        "muted amber fuel inspection volume",
        "insulated oxidizer feed circuit",
        "copper-coded fuel feed circuit",
        "cool cyan liquid-oxygen identification sleeves",
        "warm amber fuel identification sleeves",
        "machined nickel turbopump package",
        "drilled nickel injector face and manifolds",
        "heat-stained nickel combustion chamber jacket",
        "regenerative copper cooling channels",
        "violet bronze liquid-engine throat heat stain",
        "dark ceramic liquid-engine throat insert",
      ]),
    );
    expect(Buffer.from(payload).equals(Buffer.from(rebuiltPayload))).toBe(true);

    const source = readFileSync(
      resolve(__dirname, "../propulsionInspectionGlb.ts"),
      "utf8",
    );
    const liquidSource = source.slice(
      source.indexOf("const LIQUID_CUT_START"),
      source.indexOf("function addSolidCaseAndLiner"),
    );
    expect(source).toContain("addLiquidPressureVessel");
    expect(source).toContain("addLiquidFeedCircuits");
    expect(source).toContain("addLiquidServiceBayFrame");
    expect(source).toContain("addLiquidInjectorAndChamber");
    expect(source).toContain("addLiquidBellNozzle");
    expect(source).toContain("addLiquidEngineMount");
    expect(liquidSource).not.toContain("channel < 64");
    expect(liquidSource).not.toContain("for (let petal");
  });

  it("uses all three Liquid rail items as distinct Cesium inspections", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "liquid", stageName: "Bipropellant test article" },
    });
    const root = wrapper.get('[data-testid="propulsion-system-schematic"]');
    const items = wrapper.findAll(".fact-row");

    expect(root.attributes("data-inspection-component")).toBe("full-system");
    for (const [index, expectedState] of [
      [0, "component-1"],
      [1, "component-2"],
      [2, "component-3"],
    ] as const) {
      await items[index]!.trigger("click");
      expect(items[index]!.attributes("aria-pressed")).toBe("true");
      expect(root.attributes("data-inspection-component")).toBe(expectedState);
    }

    const source = readFileSync(
      resolve(__dirname, "../PropulsionSystemSchematic.vue"),
      "utf8",
    );
    expect(source).toContain('if (kind === "liquid"');
    expect(source).toContain("return [-3.72, 0, -0.18]");
    expect(source).toContain("return [4.25, 0, -0.12]");
    expect(source).toContain("[13.6, 13.0, 12.7]");
    expect(source).toContain("[-2.2, 1.3, 4.3]");
  });

  it("keeps the solid motor as a dense grain/case/igniter/nozzle cutaway", () => {
    const payload = createPropulsionInspectionGlb("solid");
    const json = decodeGlbJson(payload);

    expect(countPositionVertices(json)).toBeGreaterThan(30_000);
    expect(json.meshes[0]?.primitives.length).toBeGreaterThanOrEqual(14);
    expect(json.materials.map((material) => material.name)).toEqual(
      expect.arrayContaining([
        "charcoal filament-wound motor case",
        "cast ochre solid propellant grain",
        "freshly sectioned seven-lobed propellant face",
        "dark elastomer insulation",
        "forward igniter ceramic and initiator",
        "machined graphite throat insert",
        "layered phenolic ablative nozzle liner",
        "heat-stained phenolic throat transition",
        "heat-treated nozzle structural shell",
      ]),
    );
  });

  it("keeps the hybrid motor as a dense tank/feed/injector/regression/nozzle cutaway", () => {
    const payload = createPropulsionInspectionGlb("hybrid");
    const json = decodeGlbJson(payload);

    expect(countPositionVertices(json)).toBeGreaterThan(55_000);
    expect(json.meshes[0]?.primitives.length).toBeGreaterThanOrEqual(18);
    expect(json.materials.map((material) => material.name)).toEqual(
      expect.arrayContaining([
        "brushed nickel hybrid oxidizer pressure vessel",
        "restrained cyan hybrid oxidizer inspection volume",
        "insulated oxidizer feed circuit",
        "machined hybrid feed valve and regulator hardware",
        "bolted drilled hybrid oxidizer injector head",
        "gunmetal hybrid test-stand saddles and thrust frame",
        "sectioned hybrid motor filament-wound pressure case",
        "segmented muted HTPB hybrid fuel grain",
        "sectioned five-lobed hybrid fuel port face",
        "charred hybrid fuel regression and pyrolysis layer",
        "thin port-wall hybrid boundary-layer flame",
        "hybrid motor graphite throat insert",
        "sectioned hybrid nozzle phenolic ablative liner",
        "satin heat-treated hybrid nozzle structural shell",
        "soft hybrid exhaust plume beginning at exit plane",
      ]),
    );
  });

  it("keeps the turbofan as a dense two-spool fan/bypass/core/combustor/turbine cutaway", () => {
    const payload = createPropulsionInspectionGlb("turbofan");
    const json = decodeGlbJson(payload);

    expect(countPositionVertices(json)).toBeGreaterThan(120_000);
    expect(json.meshes[0]?.primitives.length).toBeGreaterThanOrEqual(17);
    expect(json.materials.map((material) => material.name)).toEqual(
      expect.arrayContaining([
        "sectioned brushed titanium turbofan nacelle and bypass duct",
        "wide-chord swept carbon-titanium fan blades",
        "polished titanium fan leading edges and retention hardware",
        "progressive titanium booster and high-pressure compressor",
        "nickel variable stators and outlet guide vanes",
        "perforated heat-stained annular combustor hardware",
        "sectioned ceramic combustor liner and dilution ports",
        "heat-stained nickel high and low pressure turbine stages",
        "concentric machined two-spool shaft and bearing system",
        "connected gunmetal turbofan maintenance cradle",
        "restrained cool annular bypass airflow",
        "compressed cool core airflow",
        "confined amber turbofan core gas path",
      ]),
    );
  });

  it("keeps the turbojet as an ordered inlet/compressor/combustor/turbine/tailpipe cutaway", () => {
    const payload = createPropulsionInspectionGlb("turbojet");
    const json = decodeGlbJson(payload);

    expect(countPositionVertices(json)).toBeGreaterThan(110_000);
    expect(json.meshes[0]?.primitives.length).toBeGreaterThanOrEqual(13);
    expect(json.materials.map((material) => material.name)).toEqual(
      expect.arrayContaining([
        "sectioned brushed titanium turbojet pressure casing",
        "machined turbojet casing flanges and cut edges",
        "grouped swept titanium turbojet compressor rotors",
        "staggered nickel turbojet inlet and compressor stators",
        "subordinate cool turbojet annulus airflow",
        "dark nickel turbojet annular combustor case",
        "perforated bronze ceramic turbojet combustor liner",
        "localized restrained amber turbojet flame core",
        "heat-stained nickel turbojet turbine rotors",
        "machined concentric turbojet shaft and bearing system",
        "charcoal heat-stained turbojet tailpipe and nozzle",
        "restrained turbojet exhaust trace beginning at exit plane",
        "connected gunmetal turbojet maintenance cradle",
      ]),
    );
  });

  it("uses the three Turbojet rail items as real Cesium component inspections", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "turbojet", stageName: "Sustainer" },
    });

    const root = wrapper.get('[data-testid="propulsion-system-schematic"]');
    expect(root.attributes("data-inspection-component")).toBe("full-system");

    const items = wrapper.findAll(".fact-row");
    expect(items).toHaveLength(3);
    await items[1]!.trigger("click");
    expect(root.attributes("data-inspection-component")).toBe("component-2");
    await items[2]!.trigger("click");
    expect(root.attributes("data-inspection-component")).toBe("component-3");
  });

  it("keeps the ramjet as a deterministic fixed-geometry inlet/combustor/nozzle cutaway", () => {
    const payload = createPropulsionInspectionGlb("ramjet");
    const rebuiltPayload = createPropulsionInspectionGlb("ramjet");
    const json = decodeGlbJson(payload);
    const materialNames = json.materials.map((material) => material.name);

    expect(countPositionVertices(json)).toBeGreaterThan(45_000);
    expect(json.meshes[0]?.primitives.length).toBeGreaterThanOrEqual(13);
    expect(materialNames).toEqual(
      expect.arrayContaining([
        "sectioned dark nickel ramjet cowl and pressure casing",
        "machined titanium ramjet cut edges and structural flanges",
        "fixed heat-resistant ramjet inlet centerbody",
        "restrained cyan inlet shock and compression surfaces",
        "crisp cyan ramjet shock intersection traces",
        "subordinate compressed ramjet diffuser airflow",
        "aged bronze ramjet fuel manifold and injector struts",
        "perforated inconel ramjet combustor liner",
        "machined bronze ramjet dilution port sleeves",
        "ceramic-coated ramjet vee-gutter flameholders",
        "pale amber ramjet flameholding core",
        "restrained orange ramjet combustion mid-zone",
        "faint contained ramjet hot-gas envelope",
        "heat-stained ramjet transition duct and throat",
        "graded violet bronze ramjet nozzle hot-wall bands",
        "continuous nickel ceramic ramjet nozzle shell and liner",
        "faint fading ramjet exhaust envelope at exit plane",
        "short translucent orange ramjet exhaust body",
        "compact pale amber ramjet exhaust core",
        "bright machined ramjet nozzle exit cut edge",
        "connected gunmetal ramjet inspection cradle",
      ]),
    );
    expect(
      materialNames.some((name) =>
        /(compressor|rotor|turbine)/i.test(name ?? ""),
      ),
    ).toBe(false);
    expect(Buffer.from(payload).equals(Buffer.from(rebuiltPayload))).toBe(true);
  });

  it("uses all three Ramjet rail items as distinct Cesium inspections", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "ramjet", stageName: "Sustainer" },
    });
    const root = wrapper.get('[data-testid="propulsion-system-schematic"]');
    const items = wrapper.findAll(".fact-row");

    expect(root.attributes("data-inspection-component")).toBe("full-system");
    for (const [index, expectedState] of [
      [0, "component-1"],
      [1, "component-2"],
      [2, "component-3"],
    ] as const) {
      await items[index]!.trigger("click");
      expect(items[index]!.attributes("aria-pressed")).toBe("true");
      expect(root.attributes("data-inspection-component")).toBe(expectedState);
    }

    const source = readFileSync(
      resolve(__dirname, "../PropulsionSystemSchematic.vue"),
      "utf8",
    );
    expect(source).toContain('if (kind === "ramjet"');
    expect(source).toContain("return [-4.45, 0, -0.04]");
    expect(source).toContain("return [4.35, 0, -0.08]");
    expect(source).toContain("[12.6, 12.1, 12.3]");
  });

  it("keeps the scramjet model as a broad airframe-integrated ramp/isolator/burner/afterbody cutaway", () => {
    const payload = createPropulsionInspectionGlb("scramjet");
    const rebuiltPayload = createPropulsionInspectionGlb("scramjet");
    const json = decodeGlbJson(payload);
    const materialNames = json.materials.map((material) => material.name);

    expect(countPositionVertices(json)).toBeGreaterThan(16_000);
    expect(json.meshes[0]?.primitives.length).toBeGreaterThanOrEqual(18);
    expect(materialNames).toEqual(
      expect.arrayContaining([
        "sectioned dark nickel scramjet load-bearing shell",
        "machined cool-steel scramjet compression ramps and cowl",
        "bright titanium scramjet cut edges fasteners and hard points",
        "restrained translucent scramjet oblique-shock diagnostic sheets",
        "crisp cyan-white scramjet shock intersection traces",
        "subordinate compressed supersonic scramjet core flow",
        "ceramic-charcoal scramjet isolator and combustor liner",
        "machined inconel scramjet liner cooling ports",
        "aged bronze scramjet fuel manifold and distribution rails",
        "heat-resistant inconel scramjet aerodynamic injector struts",
        "refractory scramjet cavity flameholder and backward-facing step",
        "violet bronze heat-stained scramjet hot-wall panels",
        "pale amber scramjet cavity-stabilized reaction core",
        "restrained orange scramjet staged-combustion streaks",
        "faint contained supersonic scramjet hot-gas envelope",
        "integrated asymmetric scramjet expansion-nozzle shell",
        "machined titanium scramjet wide shallow afterbody exit lip",
        "short fading scramjet exhaust envelope at the exit plane",
        "continuous translucent amber scramjet plume expansion layer",
        "compact pale amber scramjet exhaust core",
        "connected gunmetal scramjet research-article cradle",
      ]),
    );
    expect(
      materialNames.some((name) =>
        /(compressor|rotor|turbine|cage|bead)/i.test(name ?? ""),
      ),
    ).toBe(false);
    expect(Buffer.from(payload).equals(Buffer.from(rebuiltPayload))).toBe(true);

    const forebody = materialBounds(
      json,
      "machined cool-steel scramjet compression ramps and cowl",
    );
    const plume = materialBounds(
      json,
      "short fading scramjet exhaust envelope at the exit plane",
    );
    const forebodyWidth = forebody.max[1]! - forebody.min[1]!;
    const plumeWidth = plume.max[1]! - plume.min[1]!;
    const plumeHeight = plume.max[2]! - plume.min[2]!;
    expect(forebodyWidth).toBeGreaterThan(3.3);
    expect(forebodyWidth).toBeGreaterThan(plumeWidth);
    expect(plumeWidth).toBeGreaterThan(plumeHeight * 3);

    const source = readFileSync(
      resolve(__dirname, "../propulsionInspectionGlb.ts"),
      "utf8",
    );
    expect(source).toContain("addScramjetRampInlet");
    expect(source).toContain("addScramjetFuelAndFlameholding");
    expect(source).toContain("addScramjetIntegratedNozzle");
    expect(source).toContain("The upper afterbody terminates early");
    expect(source).toContain("One broad, shallow lower lip defines the exit");
    expect(source).not.toContain("addScramjetCompressionFan");
    expect(source).not.toContain("addScramjetIsolatorRibs");
    const scramjetSource = source.slice(
      source.indexOf("function addScramjetRampInlet"),
      source.indexOf("const LIQUID_CUT_START"),
    );
    expect(scramjetSource).not.toMatch(/addBellNozzle|addFrustum/);
  });

  it("uses all three Scramjet rail items as distinct Cesium inspections", async () => {
    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "scramjet", stageName: "Hypersonic test article" },
    });
    const root = wrapper.get('[data-testid="propulsion-system-schematic"]');
    const items = wrapper.findAll(".fact-row");

    expect(root.attributes("data-inspection-component")).toBe("full-system");
    for (const [index, expectedState] of [
      [0, "component-1"],
      [1, "component-2"],
      [2, "component-3"],
    ] as const) {
      await items[index]!.trigger("click");
      expect(items[index]!.attributes("aria-pressed")).toBe("true");
      expect(root.attributes("data-inspection-component")).toBe(expectedState);
    }

    const source = readFileSync(
      resolve(__dirname, "../PropulsionSystemSchematic.vue"),
      "utf8",
    );
    expect(source).toContain('if (kind === "scramjet"');
    expect(source).toContain("return [-4.3, 0, -0.12]");
    expect(source).toContain("return [4.18, 0, -0.35]");
    expect(source).toContain("[10.8, 10.4, 10.7]");
    expect(source).toContain("[-7.2, -1.35, 7.35]");
  });

  it("keeps physical flow left-to-right under Arabic RTL localization", async () => {
    useI18n().setLocale("ar");
    await nextTick();

    const wrapper = mount(PropulsionSystemSchematic, {
      props: { kind: "ramjet", stageName: "المُديم" },
    });
    expect(
      wrapper
        .get('[data-testid="propulsion-schematic-physical-flow"]')
        .attributes("dir"),
    ).toBe("ltr");
    expect(wrapper.text()).toContain("بِنية الدَفع");
    expect(wrapper.get("title").text()).toContain("رامجِت");
  });
});

describe("PropulsionComposerPane schematic integration", () => {
  let wrapper: VueWrapper | null = null;

  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    vi.clearAllMocks();
  });

  function mountComposer(mode: PropulsionMode, signed = false) {
    const vehicle = useVehicleStore();
    vehicle.update({
      missionClass: "single-stage",
      stages: [
        {
          ...makeFreshStage(1),
          propulsion: stageInput(mode),
        },
      ],
    });
    wrapper = shallowMount(PropulsionComposerPane, {
      global: {
        provide: { wizardSigned: ref(signed) },
        stubs: {
          PropulsionSystemSchematic: false,
          ThrustCurveChart: true,
        },
      },
    });
    return wrapper;
  }

  it.each<PropulsionMode>(["manual", "curve", "table"])(
    "mounts the s.kind-driven schematic in %s mode",
    async (mode) => {
      const mounted = mountComposer(mode);
      await nextTick();
      expect(
        mounted.find('[data-testid="propulsion-system-schematic"]').exists(),
      ).toBe(true);
      expect(
        mounted
          .get('[data-testid="propulsion-system-schematic"]')
          .attributes("data-kind"),
      ).toBe("solid");
    },
  );

  it("keeps the propulsion fact visible when the composer is signed", async () => {
    const mounted = mountComposer("manual", true);
    await nextTick();
    expect(
      mounted.find('[data-testid="propulsion-system-schematic"]').exists(),
    ).toBe(true);
    expect(mounted.get("fieldset").attributes("disabled")).toBeDefined();
  });
});
