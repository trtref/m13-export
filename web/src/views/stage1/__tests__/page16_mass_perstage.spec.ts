/**
 * J-R7.11.4 Phase E — Page 1.6 (Mass) per-stage authoring contract.
 *
 * Covers the new multi-stage code paths added to `Page16Mass.vue`,
 * `useVehicleStore.hasAuthoredMassPerStage`, and `WizardNav`'s mass
 * checkmark logic.
 *
 * The repo intentionally avoids `@vue/test-utils` mounts for these
 * checks (see the pattern reference in `seeker_designer_pane.spec.ts`
 * + `seeker_store_wiring.spec.ts`). We exercise the store reactivity
 * directly and grep the .vue source-text for the wiring contracts.
 *
 * @req SR-DSN-MULTISTAGE-MASS-001
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import { useVehicleStore } from "@/stores/useVehicleStore";
import { freshVehicleDraft, makeFreshStage } from "@/types/vehicle";
import type {
  MassPropertiesSpec,
  StagePropulsionSpec,
  StageSpec,
} from "@/types/vehicle";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..", "..", "..");

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), "utf-8");
}

function nonDegenerateMass(wet: number, dry: number): MassPropertiesSpec {
  return {
    wet: { mass_kg: wet, cg_x_m: 0.5, inertia_kgm2: [0.05, 1.4, 1.4] },
    dry: { mass_kg: dry, cg_x_m: 0.45, inertia_kgm2: [0.04, 1.1, 1.1] },
  };
}

function catalogStage(
  index: number,
  dry: number,
  propellant: number,
): StageSpec {
  const stage = makeFreshStage(index);
  const propulsion: StagePropulsionSpec = {
    name: stage.name,
    kind: "solid",
    dry_mass_kg: dry,
    propellant_mass_kg: propellant,
    solid: { nominal_thrust_N: 9100 + index, isp_s: 255, burn_time_s: 7 },
  };
  stage.propulsion = propulsion;
  stage.massProperties = null;
  return stage;
}

describe("Phase E — StageSpec carries massProperties? (step 42)", () => {
  it("makeFreshStage seeds massProperties to null (legacy bit-exact)", () => {
    const s = makeFreshStage(1);
    expect(s.massProperties).toBe(null);
    expect(s.aerodynamics).toBe(null);
    expect(s.thermal).toBe(null);
  });
});

describe("Phase E — Page16Mass.vue per-stage source-text contract (step 44)", () => {
  const src = readSrc("src/views/stage1/Page16Mass.vue");

  it("imports StageTabPicker reusable component", () => {
    expect(src).toMatch(
      /import StageTabPicker from ["']@\/components\/wizard\/StageTabPicker\.vue["']/,
    );
  });

  it("mounts the synchronized Wet-to-Dry visualizer from the active-stage decision surface", () => {
    expect(src).toMatch(
      /import MassPropertiesEvolution from ["']@\/components\/vehicle\/MassPropertiesEvolution\.vue["']/,
    );
    expect(src).toMatch(/extractPropulsionFromStage/);
    expect(src).toMatch(
      /<MassPropertiesEvolution[\s\S]*?:key="activeStageIdentity"[\s\S]*?:mass-properties="mp"[\s\S]*?:burn-duration-s="realizedBurnDurationS"[\s\S]*?:unpowered="activeStageUnpowered"/,
    );
  });

  it('renders <StageTabPicker> in the template with v-model="activeStageIdx"', () => {
    expect(src).toMatch(/<StageTabPicker[\s\S]*?v-model="activeStageIdx"/);
  });

  it("defines multistage computed gated on stages.length >= 2", () => {
    expect(src).toMatch(
      /multistage\s*=\s*computed\(\(\)\s*=>\s*vehicle\.draft\.stages\.length\s*>=\s*2\)/,
    );
  });

  it("patchAnchor writes per-stage massProperties on the multi-stage branch", () => {
    expect(src).toMatch(/stages:\s*nextStages/);
    expect(src).toMatch(
      /i === activeStageIdx\.value\s*\?\s*\{\s*\.\.\.s,\s*massProperties:\s*next\s*\}/,
    );
  });

  it("stageAuthoredFlags computed flags per-stage authoring state", () => {
    expect(src).toMatch(/stageAuthoredFlags\s*=\s*computed/);
    expect(src).toMatch(/isStageMassComplete/);
  });

  it("canContinue requires every stage authored when multi-stage", () => {
    expect(src).toMatch(
      /multistage\.value[\s\S]*?stageAuthoredFlags\.value\.every\(Boolean\)/,
    );
  });

  it("keeps catalog-reference mass data readable while locked", () => {
    expect(src).toMatch(/import \{[^}]*Lock[^}]*\} from "lucide-vue-next"/);
    expect(src).toContain('data-testid="mass-readonly-notice"');
    expect(src).toContain('data-testid="mass-readonly-surface"');
    expect(src).toContain("readOnlyCopyPrefix");
    expect(src).toContain("massBody.${readOnlyCopyPrefix}Title");
    expect(src).toContain("massBody.${readOnlyCopyPrefix}Body");
    expect(src).toContain("outline-warning/35");
  });
});

describe("Phase E — useVehicleStore.hasAuthoredMassPerStage (step 45)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("single-stage: false when massProperties is null", () => {
    const store = useVehicleStore();
    store.update({ ...freshVehicleDraft(), massProperties: null });
    expect(store.hasAuthoredMassPerStage).toBe(false);
  });

  it("single-stage: true when rocket-level massProperties is non-degenerate", () => {
    const store = useVehicleStore();
    store.update({ massProperties: nonDegenerateMass(12.5, 11.1) });
    expect(store.hasAuthoredMassPerStage).toBe(true);
  });

  it("single-stage: false when wet <= dry (degenerate, no propellant)", () => {
    const store = useVehicleStore();
    store.update({ massProperties: nonDegenerateMass(11.0, 11.0) });
    expect(store.hasAuthoredMassPerStage).toBe(false);
  });

  it("multi-stage: false when only booster authored", () => {
    const store = useVehicleStore();
    const stages = [makeFreshStage(1), makeFreshStage(2)];
    stages[0].massProperties = nonDegenerateMass(50, 30);
    store.update({ stages });
    expect(store.hasAuthoredMassPerStage).toBe(false);
  });

  it("multi-stage: true when EVERY stage authored", () => {
    const store = useVehicleStore();
    const stages = [makeFreshStage(1), makeFreshStage(2)];
    stages[0].massProperties = nonDegenerateMass(50, 30);
    stages[1].massProperties = nonDegenerateMass(20, 12);
    store.update({ stages });
    expect(store.hasAuthoredMassPerStage).toBe(true);
  });

  it("multi-stage: false when one stage has wet <= dry", () => {
    const store = useVehicleStore();
    const stages = [makeFreshStage(1), makeFreshStage(2), makeFreshStage(3)];
    stages[0].massProperties = nonDegenerateMass(50, 30);
    stages[1].massProperties = nonDegenerateMass(20, 12);
    stages[2].massProperties = nonDegenerateMass(10, 10); // degenerate
    store.update({ stages });
    expect(store.hasAuthoredMassPerStage).toBe(false);
  });

  it("multi-stage: passive coast stage accepts equal wet/dry mass and zero propellant", () => {
    const store = useVehicleStore();
    const booster = makeFreshStage(1);
    booster.massProperties = nonDegenerateMass(622.563, 199.584);
    const warhead = makeFreshStage(2);
    warhead.role = "coast";
    warhead.propulsion = {
      name: "warhead",
      kind: "coast",
      dry_mass_kg: 107.217,
      propellant_mass_kg: 0,
    };
    warhead.massProperties = nonDegenerateMass(107.217, 107.217);
    store.update({ missionClass: "two-stage", stages: [booster, warhead] });

    expect(store.hasAuthoredMassPerStage).toBe(true);
  });

  it("multi-stage clone: true when every stage has catalog propulsion mass even without massProperties", () => {
    const store = useVehicleStore();
    const stages = [catalogStage(1, 350, 400), catalogStage(2, 140, 90)];
    store.update({
      source: "clone",
      cloneSource: "rocket_canard_warhead_ph2_n",
      stages,
    });
    expect(store.hasAuthoredMassPerStage).toBe(true);
    expect(store.draft.stages.every((s) => s.massProperties === null)).toBe(
      true,
    );
  });

  it("multi-stage clone: false when an appended fresh placeholder stage is still unauthored", () => {
    const store = useVehicleStore();
    store.update({
      source: "clone",
      cloneSource: "rocket_canard_warhead_ph2_n",
      stages: [catalogStage(1, 350, 400), makeFreshStage(2)],
    });
    expect(store.hasAuthoredMassPerStage).toBe(false);
  });

  it("GAP 7/8/23: false when massProperties authored but propulsion dry mass is non-positive (server needs mass_dry_kg)", () => {
    // The green mass checkmark must mirror what the server accepts: the run
    // wire sources `mass_dry_kg` from `propulsion.dry_mass_kg`, so authored
    // CG/inertia alone (with a zeroed dry mass) must NOT light it — otherwise
    // the checkmark is green while /api/runs 400s the same stage.
    const store = useVehicleStore();
    const s1 = makeFreshStage(1);
    s1.massProperties = nonDegenerateMass(50, 30);
    const s2 = makeFreshStage(2);
    s2.massProperties = nonDegenerateMass(20, 12);
    s2.propulsion = { ...s2.propulsion!, dry_mass_kg: 0 };
    store.update({ stages: [s1, s2] });
    expect(store.hasAuthoredMassPerStage).toBe(false);
  });
});

describe("Phase E — WizardNav mass checkmark uses per-stage check (step 46)", () => {
  const src = readSrc("src/components/wizard/WizardNav.vue");

  it('case "mass" delegates to vehicle.hasAuthoredMassPerStage', () => {
    // Accept either quote style — `case 'mass'` (single) or `case "mass"`
    // (double, current convention after the prettier sweep).
    expect(src).toMatch(
      /case ['"]mass['"][\s\S]*?vehicle\.hasAuthoredMassPerStage/,
    );
  });

  it("comment documents the per-stage tightening (Rule #15 documentation)", () => {
    expect(src).toMatch(/J-R7\.11\.4\s+Phase\s+E/);
  });
});

describe("Phase E — StageTabPicker reusable component (step 43)", () => {
  const src = readSrc("src/components/wizard/StageTabPicker.vue");

  it("hides itself when stages.length < 2 (single-stage stays legacy)", () => {
    expect(src).toMatch(/v-if="visible"/);
    expect(src).toMatch(/props\.stages\.length\s*>=\s*2/);
  });

  it("emits update:modelValue when a different tab is clicked", () => {
    expect(src).toMatch(/emit\('update:modelValue'/);
  });

  it('exposes data-testid="stage-tab-picker" + data-stage-index for selector tests', () => {
    expect(src).toMatch(/data-testid="stage-tab-picker"/);
    expect(src).toMatch(/data-testid="`stage-tab-\$\{idx\}`"/);
    expect(src).toMatch(/data-stage-index="idx"/);
  });

  it("renders authoredFlags via Check / Circle Lucide icons", () => {
    expect(src).toMatch(
      /import \{[^}]*Check[^}]*Circle[^}]*\} from 'lucide-vue-next'/,
    );
  });
});
