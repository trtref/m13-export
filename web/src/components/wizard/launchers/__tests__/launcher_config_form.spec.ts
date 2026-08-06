// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.21.16 — Mount tests for the schema-driven LauncherConfigForm.
//
// Closes G4 (Page 2.3 deep inspection Finding #2 / MOCK_DEBT::
// launcher-config-form-deferred). The form fetches the per-archetype
// JSON Schema from `/api/launchers` + the per-field auto-derived
// placeholders from `/api/launchers/{id}/derive`, renders one
// `<input type="number">` per property, and lets the operator override
// per-field. These tests pin the Auto/Manual mode flip + per-field
// revert + signed-draft guard so the regressions Rule #31 (cat 9)
// founded — "input looks alive but is read-only" + "feature works in
// reach but not in execution" — never come back.
//
// @req SR-LAUNCH-UI-001 Rule #16 Rule #23 Rule #31 Rule #34
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import LauncherConfigForm from "@/components/wizard/launchers/LauncherConfigForm.vue";
import EstimateBadge from "@/components/composer/EstimateBadge.vue";
import {
  replaceLauncherConfig,
  switchLauncherArchetype,
} from "@/composers/launcherTypeTransition";
import { resetLauncherCacheForTests } from "@/api/launchers";
import { api } from "@/api/client";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { freshLaunchModeSpec, type SimulationScenarioDraft } from "@/types/simulationScenario";

// ─── Fixture — minimal but realistic Rail schema ─────────────────────
//
// Mirrors the shape returned by `GET /api/launchers` (verified end-to-
// end by the wire-level pytest below). The TS form generator only
// cares about `properties` for rendering + `required` for ordering, so
// the fixture is intentionally small but covers every code path
// (one required field, one optional field, distinct min/max).
const RAIL_ENTRY = Object.freeze({
  id: "rail",
  displayName: "Rail",
  description: "1-DOF rail constraint.",
  reference: "NAVAIR 01-AIM9 §3.4",
  dal: "B",
  availability: "available",
  requiredCapabilities: [],
  applicablePhases: ["boost"],
  paramSchema: {
    type: "object",
    required: ["rail_length_m", "rail_effective_length_m"],
    properties: {
      rail_length_m: {
        type: "number",
        minimum: 0.1,
        maximum: 50.0,
        description: "Physical rail length (m).",
      },
      rail_effective_length_m: {
        type: "number",
        minimum: 0.0,
        maximum: 50.0,
        description: "Effective rail length used for CG-exit geometry.",
      },
      rail_friction_coefficient: {
        type: "number",
        minimum: 0.0,
        maximum: 1.0,
        description: "Coulomb μ between shoe and rail.",
      },
      support_transition_length_m: {
        type: "number",
        minimum: 0.0,
        maximum: 50.0,
        description: "Final rail distance with distributed support.",
      },
      support_translation_constraint: {
        type: "string",
        enum: ["three_dimensional", "longitudinal_plane"],
        default: "three_dimensional",
        description: "Crossrange constraint during distributed support.",
      },
      support_station_from_nose_m: {
        type: "number",
        minimum: 0.0,
        maximum: 50.0,
        description: "Rear support station from the vehicle nose.",
      },
      support_normal_force_bias: {
        type: "number",
        minimum: 0.0,
        maximum: 10.0,
        description: "Additional rail-normal support load.",
      },
      support_friction_scale: {
        type: "number",
        minimum: 0.0,
        maximum: 10.0,
        description: "Friction multiplier during handoff.",
      },
      integration_mode: {
        type: "string",
        enum: ["semi_implicit_euler", "legacy_gill_output_phase"],
        default: "semi_implicit_euler",
        description: "Typed rail integration contract.",
      },
      support_accelerometer_semantics: {
        type: "string",
        enum: [
          "executed_constraint_specific_force",
          "free_body_force_over_mass",
        ],
        default: "executed_constraint_specific_force",
        description: "Specific-force source while the launcher owns the tick.",
      },
      trigger: {
        type: "object",
        description: "Release trigger and fallback.",
        properties: {
          kind: {
            type: "string",
            enum: ["time", "exit_velocity", "thrust_to_weight"],
          },
          threshold: { type: "number", minimum: 0.0 },
          fallback_time_s: { type: "number", minimum: 0.0 },
        },
      },
    },
  },
});

const RAIL_DERIVED = Object.freeze({
  launcherType: "rail",
  fields: {
    rail_length_m: { value: 4.75, source: "auto_derived" },
    rail_effective_length_m: { value: 4.275, source: "auto_derived" },
  },
});

const TUBE_ENTRY = Object.freeze({
  id: "tube",
  displayName: "Tube",
  description: "Closed tube with pressure pulse.",
  reference: "Carlucci §10.4",
  dal: "B",
  availability: "available",
  requiredCapabilities: [],
  applicablePhases: ["boost"],
  paramSchema: {
    type: "object",
    required: [
      "tube_length_m",
      "tube_inner_diameter_m",
      "barrel_pressure_peak_Pa",
    ],
    properties: {
      tube_length_m: {
        type: "number",
        minimum: 0.3,
        maximum: 25.0,
        description: "Tube physical length (m).",
      },
      tube_inner_diameter_m: {
        type: "number",
        minimum: 0.04,
        maximum: 3.0,
        description: "Tube inner diameter (bore) (m).",
      },
      tube_friction_coefficient: {
        type: "number",
        minimum: 0.0,
        maximum: 1.0,
        description: "Coulomb friction against the tube wall.",
      },
      barrel_pressure_peak_Pa: {
        type: "number",
        minimum: 0.0,
        maximum: 50000000.0,
        description: "Peak chamber gas pressure (Pa).",
      },
      barrel_burn_time_s: {
        type: "number",
        minimum: 0.0,
        maximum: 10.0,
        description: "Duration of the barrel pressure pulse.",
      },
      tip_off_time_constant_s: {
        type: "number",
        minimum: 0.0,
        maximum: 10.0,
        description: "Tip-off time constant at muzzle exit.",
      },
    },
  },
});

const TUBE_DERIVED = Object.freeze({
  launcherType: "tube",
  fields: {
    tube_length_m: { value: 1.149, source: "auto_derived" },
    tube_inner_diameter_m: { value: 0.14, source: "auto_derived" },
  },
});

const FREE_BODY_ENTRY = Object.freeze({
  id: "free_body",
  displayName: "Free body",
  description: "Degenerate identity.",
  reference: "",
  dal: "D",
  availability: "available",
  requiredCapabilities: [],
  applicablePhases: [],
  paramSchema: {},
});

// ─── Mock the axios calls — the wire path is exercised separately by
// the pytest TestClient (test_launchers_api_wire.py) ────────────────

function mockApiResponses(): void {
  vi.spyOn(api, "get").mockImplementation(async (path: string) => {
    if (path === "/launchers") {
      return {
        data: { archetypes: [FREE_BODY_ENTRY, RAIL_ENTRY, TUBE_ENTRY] },
      } as unknown as ReturnType<typeof api.get>;
    }
    throw new Error(`unexpected GET ${path}`);
  });
  vi.spyOn(api, "post").mockImplementation(async (path: string) => {
    if (path === "/launchers/rail/derive") {
      return { data: RAIL_DERIVED } as unknown as ReturnType<typeof api.post>;
    }
    if (path === "/launchers/tube/derive") {
      return { data: TUBE_DERIVED } as unknown as ReturnType<typeof api.post>;
    }
    if (path === "/launchers/free_body/derive") {
      return {
        data: { launcherType: "free_body", fields: {} },
      } as unknown as ReturnType<typeof api.post>;
    }
    throw new Error(`unexpected POST ${path}`);
  });
}

// ─── Mount harness ──────────────────────────────────────────────────

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  resetLauncherCacheForTests();
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  vi.clearAllMocks();
  mockApiResponses();
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.restoreAllMocks();
});

function mountForm(opts: {
  archetype: "rail" | "free_body" | "tube" | null;
  rocketLengthM?: number | null;
  rocketDiameterM?: number | null;
  signed?: boolean;
  baseline?: Readonly<SimulationScenarioDraft> | null;
}): VueWrapper {
  const mission = useSimulationScenarioStore();
  const fresh = freshLaunchModeSpec();
  mission.update({
    launchMode:
      opts.archetype === null
        ? fresh
        : switchLauncherArchetype(fresh, opts.archetype),
  });
  // `??` would collapse an EXPLICIT `null` to the default — distinguish
  // "not supplied" (use 5.0) from "supplied as null" (pass through).
  const lengthM = "rocketLengthM" in opts ? (opts.rocketLengthM ?? null) : 5.0;
  const diameterM =
    "rocketDiameterM" in opts ? (opts.rocketDiameterM ?? null) : 0.5;
  return mount(LauncherConfigForm, {
    global: {
      provide: {
        wizardSigned: ref(opts.signed ?? false),
        missionBaseline: ref(opts.baseline ?? null),
      },
    },
    props: {
      archetype: opts.archetype,
      rocketLengthM: lengthM,
      rocketDiameterM: diameterM,
    },
  });
}

/** Two ticks after a fetch settles so the watchEffect + the derive
 * watch both flush. The exact tick count is what `vue-test-utils`
 * recommends after async data lands. */
async function flushAsync(w: VueWrapper): Promise<void> {
  // Let the registry + derive promises resolve.
  await new Promise((resolve) => setTimeout(resolve, 0));
  await w.vm.$nextTick();
  await new Promise((resolve) => setTimeout(resolve, 0));
  await w.vm.$nextTick();
}

function launcherConfigRecord(): Record<string, unknown> {
  const config = useSimulationScenarioStore().draft.launchMode?.launcher_config;
  return config === null || config === undefined
    ? {}
    : (config as unknown as Record<string, unknown>);
}

// ─── Tests ──────────────────────────────────────────────────────────

describe("LauncherConfigForm — G4 closure (J-R7.21.16)", () => {
  it("renders nothing when no archetype is selected", () => {
    wrapper = mountForm({ archetype: null });
    expect(wrapper.find('[data-testid="launcher-config-form"]').exists()).toBe(
      false,
    );
  });

  it("renders one input per numeric property in registration order", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    expect(wrapper.find('[data-testid="launcher-config-form"]').exists()).toBe(
      true,
    );
    // All 3 fields render (length + effective length + friction coeff).
    expect(
      wrapper.find('[data-testid="launcher-input-rail_length_m"]').exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="launcher-input-rail_effective_length_m"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="launcher-input-rail_friction_coefficient"]')
        .exists(),
    ).toBe(true);
  });

  it("groups tube settings into compact accordions", async () => {
    wrapper = mountForm({ archetype: "tube" });
    await flushAsync(wrapper);

    expect(
      wrapper.find('[data-testid="launcher-field-group-geometry"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="launcher-field-group-impulse"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="launcher-field-group-release"]').exists(),
    ).toBe(true);

    const geometryToggle = wrapper.find(
      '[data-testid="launcher-field-group-toggle-geometry"]',
    );
    expect(geometryToggle.classes()).toContain("min-h-[5rem]");
    expect(geometryToggle.classes()).toContain("px-4");
    expect(geometryToggle.find("svg").exists()).toBe(true);

    // Geometry is the first operator-relevant group, so it starts open.
    expect(
      wrapper.find('[data-testid="launcher-input-tube_length_m"]').exists(),
    ).toBe(true);
    const fieldTile = wrapper.find(
      '[data-testid="launcher-field-tube_length_m"]',
    );
    expect(fieldTile.classes()).toContain("rounded-lg");
    expect(fieldTile.classes()).toContain("bg-gradient-to-b");
    expect(
      wrapper.find('[data-testid="launcher-input-tube_length_m"]').classes(),
    ).toContain("[appearance:textfield]");
    // Pressure / impulse stays folded until requested, keeping Tube from
    // reading as one long parameter table.
    expect(
      wrapper
        .find('[data-testid="launcher-input-barrel_pressure_peak_Pa"]')
        .exists(),
    ).toBe(false);

    await wrapper
      .find('[data-testid="launcher-field-group-toggle-impulse"]')
      .trigger("click");
    await wrapper.vm.$nextTick();

    expect(
      wrapper
        .find('[data-testid="launcher-input-barrel_pressure_peak_Pa"]')
        .exists(),
    ).toBe(true);
  });

  it("persists and shows the auto-derived value in auto mode", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launcher-input-rail_length_m"]',
    );
    // The displayed value and operational mission artifact are identical.
    expect(input.element.value).toBe("4.75");
    expect(input.element.placeholder).toBe("4.75");
    // Auto mode chip + EstimateBadge are both visible for this field.
    expect(
      wrapper.find('[data-testid="launcher-mode-auto-rail_length_m"]').exists(),
    ).toBe(true);
    expect(wrapper.findComponent(EstimateBadge).exists()).toBe(true);
    expect(useSimulationScenarioStore().draft.launchMode?.launcher_config).toEqual({
      rail_length_m: 4.75,
      rail_effective_length_m: 4.275,
    });
  });

  it("typing a value flips the field to manual mode + writes launcher_config", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launcher-input-rail_length_m"]',
    );
    await input.setValue("7.5");
    await wrapper.vm.$nextTick();

    // Manual mode chip is now visible; Auto chip is gone.
    expect(
      wrapper
        .find('[data-testid="launcher-mode-manual-rail_length_m"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="launcher-mode-auto-rail_length_m"]').exists(),
    ).toBe(false);

    // The mission draft now carries the override.
    const mission = useSimulationScenarioStore();
    expect(mission.draft.launchMode?.launcher_config).toEqual({
      rail_length_m: 7.5,
      rail_effective_length_m: 4.275,
    });
  });

  it("shows catalog values, edits them, and restores the catalog block", async () => {
    const mission = useSimulationScenarioStore();
    const catalogConfig = {
      rail_length_m: 5.0,
      rail_effective_length_m: 5.0,
      rail_friction_coefficient: 0.1,
      support_transition_length_m: 0.8,
      support_station_from_nose_m: 3.4611912179,
      support_normal_force_bias: 0.05,
      support_friction_scale: 0.5,
      integration_mode: "legacy_gill_output_phase",
      support_translation_constraint: "longitudinal_plane",
      support_accelerometer_semantics: "free_body_force_over_mass",
      trigger: {
        kind: "time",
        threshold: 60.0,
        fallback_time_s: 0.0,
      },
    };
    const catalogLaunchMode = replaceLauncherConfig(
      switchLauncherArchetype(freshLaunchModeSpec(), "rail"),
      "rail",
      catalogConfig,
    );
    const catalogBaseline = {
      ...mission.draft,
      launchMode: catalogLaunchMode,
    } as SimulationScenarioDraft;

    wrapper = mountForm({
      archetype: "rail",
      baseline: catalogBaseline,
    });
    mission.update({ launchMode: catalogLaunchMode });
    await flushAsync(wrapper);

    const length = wrapper.find<HTMLInputElement>(
      '[data-testid="launcher-input-rail_length_m"]',
    );
    expect(length.element.value).toBe("5");
    expect(
      wrapper
        .find('[data-testid="launcher-mode-catalog-rail_length_m"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="launcher-trigger-source-catalog"]').exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="launcher-enum-source-catalog-integration_mode"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-source"]')
        .attributes("data-source"),
    ).toBe("catalog");
    expect(
      wrapper
        .find('[data-testid="launcher-accelerometer-semantics-schematic"]')
        .attributes("data-mode"),
    ).toBe("free_body_force_over_mass");
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-effectiveness"]')
        .attributes("data-state"),
    ).toBe("active");
    expect(mission.draft.launchMode?.launcher_config).toEqual(catalogConfig);

    await wrapper
      .find<HTMLButtonElement>(
        '[data-testid="launcher-translation-choice-three-dimensional"]',
      )
      .trigger("click");
    await wrapper.vm.$nextTick();
    expect(launcherConfigRecord().support_translation_constraint).toBe(
      "three_dimensional",
    );
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-source"]')
        .attributes("data-source"),
    ).toBe("manual");

    await length.setValue("6.25");
    await wrapper.vm.$nextTick();
    expect(launcherConfigRecord().rail_length_m).toBe(6.25);
    expect(
      wrapper
        .find('[data-testid="launcher-mode-manual-rail_length_m"]')
        .exists(),
    ).toBe(true);

    await wrapper
      .find<HTMLSelectElement>('[data-testid="launcher-trigger-kind"]')
      .setValue("exit_velocity");
    await wrapper.vm.$nextTick();
    expect(launcherConfigRecord().trigger).toMatchObject({
      kind: "exit_velocity",
      threshold: 60.0,
    });

    const integrationMode = wrapper.find<HTMLSelectElement>(
      '[data-testid="launcher-enum-integration_mode"]',
    );
    expect(
      integrationMode
        .findAll("option")
        .map((option) => option.attributes("value")),
    ).toEqual(["semi_implicit_euler", "legacy_gill_output_phase"]);
    expect(integrationMode.element.value).toBe("legacy_gill_output_phase");
    await integrationMode.setValue("semi_implicit_euler");
    await wrapper.vm.$nextTick();
    expect(launcherConfigRecord().integration_mode).toBe("semi_implicit_euler");
    expect(
      wrapper
        .find('[data-testid="launcher-enum-source-manual-integration_mode"]')
        .exists(),
    ).toBe(true);

    await wrapper
      .find('[data-testid="launcher-config-autosize-all"]')
      .trigger("click");
    await wrapper.vm.$nextTick();
    expect(mission.draft.launchMode?.launcher_config).toEqual(catalogConfig);
  });

  it("per-field revert restores the mission-owned derived value", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    // Author a manual value first.
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launcher-input-rail_length_m"]',
    );
    await input.setValue("12.5");
    await wrapper.vm.$nextTick();

    // Click ↺.
    const revert = wrapper.find(
      '[data-testid="launcher-revert-rail_length_m"]',
    );
    expect(revert.exists()).toBe(true);
    await revert.trigger("click");
    await wrapper.vm.$nextTick();

    // Back to auto mode with the complete operational payload retained.
    expect(
      wrapper.find('[data-testid="launcher-mode-auto-rail_length_m"]').exists(),
    ).toBe(true);
    const mission = useSimulationScenarioStore();
    expect(mission.draft.launchMode?.launcher_config).toEqual({
      rail_length_m: 4.75,
      rail_effective_length_m: 4.275,
    });
  });

  it("renders the rail translation constraint as a visual control, not a raw enum", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-section"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find(
          '[data-testid="launcher-enum-field-support_translation_constraint"]',
        )
        .exists(),
    ).toBe(false);

    const full3d = wrapper.find<HTMLButtonElement>(
      '[data-testid="launcher-translation-choice-three-dimensional"]',
    );
    const longitudinal = wrapper.find<HTMLButtonElement>(
      '[data-testid="launcher-translation-choice-longitudinal-plane"]',
    );
    expect(full3d.attributes("aria-checked")).toBe("true");
    expect(longitudinal.attributes("aria-checked")).toBe("false");
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-source"]')
        .attributes("data-source"),
    ).toBe("default");
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-schematic"]')
        .attributes("data-mode"),
    ).toBe("three_dimensional");
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-effectiveness"]')
        .attributes("data-state"),
    ).toBe("inactive");
    expect(useSimulationScenarioStore().draft.launchMode?.launcher_config).toEqual({
      rail_length_m: 4.75,
      rail_effective_length_m: 4.275,
    });

    await longitudinal.trigger("click");
    await wrapper.vm.$nextTick();

    expect(launcherConfigRecord().support_translation_constraint).toBe(
      "longitudinal_plane",
    );
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-source"]')
        .attributes("data-source"),
    ).toBe("manual");
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-schematic"]')
        .attributes("data-mode"),
    ).toBe("longitudinal_plane");
    expect(
      wrapper
        .find('[data-testid="launcher-translation-guide-reaction"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-enum"]')
        .text(),
    ).toBe("longitudinal_plane");
  });

  it("shows which launcher force path feeds the supported-flight accelerometer", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    const schematic = wrapper.find(
      '[data-testid="launcher-accelerometer-semantics-schematic"]',
    );
    expect(schematic.exists()).toBe(true);
    expect(schematic.attributes("data-mode")).toBe(
      "executed_constraint_specific_force",
    );

    await wrapper
      .find<HTMLSelectElement>(
        '[data-testid="launcher-enum-support_accelerometer_semantics"]',
      )
      .setValue("free_body_force_over_mass");
    await wrapper.vm.$nextTick();

    expect(launcherConfigRecord().support_accelerometer_semantics).toBe(
      "free_body_force_over_mass",
    );
    expect(schematic.attributes("data-mode")).toBe("free_body_force_over_mass");
    expect(
      wrapper
        .find('[data-testid="launcher-accelerometer-free-body-flow"]')
        .classes(),
    ).toContain("border-accent/60");
  });

  it("shows the translation constraint only for rail launchers", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-section"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-effectiveness"]')
        .attributes("data-state"),
    ).toBe("inactive");

    wrapper.unmount();
    wrapper = mountForm({ archetype: "tube" });
    await flushAsync(wrapper);

    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-section"]')
        .exists(),
    ).toBe(false);
  });

  it("shows whether distributed support makes the stored constraint effective", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    const effectiveness = () =>
      wrapper!.find(
        '[data-testid="launcher-translation-constraint-effectiveness"]',
      );
    expect(effectiveness().attributes("data-state")).toBe("inactive");

    await wrapper
      .find<HTMLInputElement>(
        '[data-testid="launcher-input-support_transition_length_m"]',
      )
      .setValue("0.8");
    await wrapper.vm.$nextTick();
    expect(effectiveness().attributes("data-state")).toBe("active");
    expect(effectiveness().text()).toContain("0.8");

    await wrapper
      .find<HTMLInputElement>(
        '[data-testid="launcher-input-support_transition_length_m"]',
      )
      .setValue("0");
    await wrapper.vm.$nextTick();
    expect(effectiveness().attributes("data-state")).toBe("inactive");
  });

  it("“Auto-size all” clears every manual override at once", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    // Author two manual values.
    await wrapper
      .find<HTMLInputElement>('[data-testid="launcher-input-rail_length_m"]')
      .setValue("7.5");
    await wrapper.vm.$nextTick();
    await wrapper
      .find<HTMLInputElement>(
        '[data-testid="launcher-input-rail_effective_length_m"]',
      )
      .setValue("6.5");
    await wrapper.vm.$nextTick();

    const mission = useSimulationScenarioStore();
    expect(mission.draft.launchMode?.launcher_config).toEqual({
      rail_length_m: 7.5,
      rail_effective_length_m: 6.5,
    });

    // Click "Auto-size all".
    const btn = wrapper.find('[data-testid="launcher-config-autosize-all"]');
    expect(btn.exists()).toBe(true);
    await btn.trigger("click");
    await wrapper.vm.$nextTick();

    // Everything reverts to the complete mission-owned derived snapshot.
    expect(mission.draft.launchMode?.launcher_config).toEqual({
      rail_length_m: 4.75,
      rail_effective_length_m: 4.275,
    });
  });

  it("signed drafts disable every input + hide the revert buttons", async () => {
    wrapper = mountForm({ archetype: "rail", signed: true });
    await flushAsync(wrapper);

    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launcher-input-rail_length_m"]',
    );
    expect(input.attributes("disabled")).toBeDefined();
    // No manual values authored → no revert buttons anyway, but verify
    // that even forcing one in (via direct store mutation) doesn't get
    // a revert button under the signed guard.
    const mission = useSimulationScenarioStore();
    mission.draft.launchMode = replaceLauncherConfig(
      mission.draft.launchMode!,
      "rail",
      { rail_length_m: 9.0 },
    );
    await flushAsync(wrapper);
    expect(
      wrapper.find('[data-testid="launcher-revert-rail_length_m"]').exists(),
    ).toBe(false);
    expect(
      wrapper
        .find<HTMLButtonElement>(
          '[data-testid="launcher-translation-choice-three-dimensional"]',
        )
        .attributes("disabled"),
    ).toBeDefined();
    expect(
      wrapper
        .find<HTMLButtonElement>(
          '[data-testid="launcher-translation-choice-longitudinal-plane"]',
        )
        .attributes("disabled"),
    ).toBeDefined();
  });

  it('free_body archetype renders the "no knobs" hint instead of inputs', async () => {
    wrapper = mountForm({ archetype: "free_body" });
    await flushAsync(wrapper);

    expect(
      wrapper.find('[data-testid="launcher-config-no-knobs"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="launcher-input-rail_length_m"]').exists(),
    ).toBe(false);
    expect(
      wrapper
        .find('[data-testid="launcher-translation-constraint-section"]')
        .exists(),
    ).toBe(false);
  });

  it("renders inline help from the C++ schema description (Rule #14)", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    const help = wrapper.find('[data-testid="launcher-help-rail_length_m"]');
    expect(help.exists()).toBe(true);
    expect(help.text()).toContain("Physical rail length");
  });

  it("clamps min/max from the schema bounds onto the input element", async () => {
    wrapper = mountForm({ archetype: "rail" });
    await flushAsync(wrapper);

    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launcher-input-rail_length_m"]',
    );
    expect(input.element.min).toBe("0.1");
    expect(input.element.max).toBe("50");
  });

  it("skips the derive call when rocket geometry is incomplete", async () => {
    wrapper = mountForm({
      archetype: "rail",
      rocketLengthM: null,
      rocketDiameterM: null,
    });
    await flushAsync(wrapper);

    // The registry call still happens (we need the schema to render),
    // but the derive call does NOT (no auto-derived placeholders to
    // show — the form falls through to the C++ defaults at run time).
    expect(api.post).not.toHaveBeenCalled();
    // The form still renders the inputs, but with no placeholder text.
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launcher-input-rail_length_m"]',
    );
    expect(input.exists()).toBe(true);
    expect(input.element.placeholder).toBe("");
  });

  it("emits a wire-level POST when geometry changes (G4 sub-claim: re-derives on rocket update)", async () => {
    wrapper = mountForm({
      archetype: "rail",
      rocketLengthM: 5.0,
      rocketDiameterM: 0.5,
    });
    await flushAsync(wrapper);
    expect(api.post).toHaveBeenCalledWith("/launchers/rail/derive", {
      rocketLengthM: 5.0,
      rocketDiameterM: 0.5,
    });

    await wrapper.setProps({ rocketLengthM: 10.0 });
    await flushAsync(wrapper);
    // Second call after the prop change.
    expect(api.post).toHaveBeenCalledWith("/launchers/rail/derive", {
      rocketLengthM: 10.0,
      rocketDiameterM: 0.5,
    });
  });
});
