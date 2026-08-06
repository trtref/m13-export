// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.10.5-FOLLOWUP-3 + J-R7.11.0 — Mount-based behavioural test for
// PropulsionComposerPane.setKind cross-kind state preservation.
//
// Post-J-R7.11.0 the composer is store-driven: it reads from and
// writes to `useVehicleStore().draft.stages[].propulsion` directly
// (no `initialStages` prop, no `update:stages` emit).  This spec
// mounts the pane with Pinia + a pre-populated Qabthah1-style draft
// stage and exercises the operator's three-click round-trip:
//
//   Solid (catalog hydrated) → Liquid → Solid
//
// The post-fix invariant: `vehicle.draft.stages[0].propulsion.solid`
// survives the detour through Liquid untouched.  Pre-fix the round-
// trip lost ~820 N / 248 s / 4.77 s catalog data and reset to bare
// SOLID_DEFAULTS.
//
// @req SR-UX-PROP-COMPOSER-001 SR-RULE-15-ROOT-CAUSE-001
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { nextTick, ref } from "vue";

import PropulsionComposerPane from "@/components/wizard/PropulsionComposerPane.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { makeFreshStage } from "@/types/vehicle";
import type { StageSpec } from "@/types/vehicle";
import {
  RAMJET_DEFAULTS,
  SCRAMJET_DEFAULTS,
  TURBOFAN_DEFAULTS,
  TURBOJET_DEFAULTS,
  type StagePreviewInput,
} from "@/api/propulsionPreview";

// ---------------------------------------------------------------------------
// Test fixtures
// ---------------------------------------------------------------------------

// A catalog-hydrated Qabthah1 ATGM Booster (the values
// `solidInputFromSummary` produces for the live thrust_curve.csv).
const QABTHAH1_BOOSTER_PROPULSION: StagePreviewInput = {
  name: "Booster",
  kind: "solid",
  dry_mass_kg: 11.11,
  propellant_mass_kg: 1.63,
  solid: {
    nominal_thrust_N: 820, // catalog mean
    isp_s: 248,
    burn_time_s: 4.77,
  },
};

function freshQabthah1Stage(): StageSpec {
  return {
    ...makeFreshStage(1),
    propulsion: {
      ...QABTHAH1_BOOSTER_PROPULSION,
      solid: { ...QABTHAH1_BOOSTER_PROPULSION.solid! },
    },
  };
}

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  // Stub the debounced /api/propulsion/preview client — we only test
  // local kind-switching behaviour, no wire calls.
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
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.resetAllMocks();
});

// ---------------------------------------------------------------------------
// Helper — seed the store + mount the (now propless) composer
// ---------------------------------------------------------------------------
function mountWithStoreStage(
  initial: StageSpec,
  opts: { signed?: boolean } = {},
): {
  wrapper: VueWrapper;
  vehicle: ReturnType<typeof useVehicleStore>;
} {
  const vehicle = useVehicleStore();
  // Pre-populate the draft with the test stage BEFORE mounting so the
  // composer's `stages` computed picks it up immediately.
  vehicle.update({ stages: [initial], missionClass: "single-stage" });
  const w = mount(PropulsionComposerPane, {
    global: { provide: { wizardSigned: ref(opts.signed ?? false) } },
  });
  return { wrapper: w, vehicle };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------
describe("PropulsionComposerPane.setKind — cross-kind state preservation (FOLLOWUP-3 + J-R7.11.0 store-driven)", () => {
  it.each([
    {
      kind: "turbofan" as const,
      blob: TURBOFAN_DEFAULTS,
      testId: "propulsion-stage-0-airbreathing-fuel-mass",
    },
    {
      kind: "turbojet" as const,
      blob: TURBOJET_DEFAULTS,
      testId: "propulsion-stage-0-airbreathing-fuel-mass",
    },
    {
      kind: "ramjet" as const,
      blob: RAMJET_DEFAULTS,
      testId: "propulsion-stage-0-ramjet-fuel-mass",
    },
    {
      kind: "scramjet" as const,
      blob: SCRAMJET_DEFAULTS,
      testId: "propulsion-stage-0-scramjet-fuel-mass",
    },
  ])("$kind fuel edit updates the canonical wet-mass anchor", async (entry) => {
    const stage = makeFreshStage(1);
    const fuelMassKg = entry.blob.fuel_mass_kg;
    stage.propulsion = {
      name: entry.kind,
      kind: entry.kind,
      dry_mass_kg: 50,
      propellant_mass_kg: fuelMassKg,
      [entry.kind]: structuredClone(entry.blob),
    } as StagePreviewInput;
    stage.massProperties = {
      wet: {
        mass_kg: 50 + fuelMassKg,
        cg_x_m: 1,
        inertia_kgm2: [1, 2, 2],
      },
      dry: {
        mass_kg: 50,
        cg_x_m: 0.9,
        inertia_kgm2: [0.8, 1.8, 1.8],
      },
    };
    const { wrapper: w, vehicle } = mountWithStoreStage(stage);
    wrapper = w;
    await nextTick();

    const nextFuelMassKg = fuelMassKg + 10;
    await w.get(`[data-testid="${entry.testId}"]`).setValue(nextFuelMassKg);
    await nextTick();

    const propulsion = vehicle.draft.stages[0]!.propulsion!;
    expect(propulsion.propellant_mass_kg).toBe(nextFuelMassKg);
    expect(
      (propulsion[entry.kind] as { fuel_mass_kg: number }).fuel_mass_kg,
    ).toBe(nextFuelMassKg);
    expect(vehicle.draft.massProperties!.wet.mass_kg).toBe(
      50 + nextFuelMassKg,
    );
  });

  it("switching into an air-breathing kind makes its seeded fuel the stage propellant", async () => {
    const { wrapper: w, vehicle } = mountWithStoreStage(freshQabthah1Stage());
    wrapper = w;
    await nextTick();

    await w
      .get('[data-testid="propulsion-stage-0-kind-turbofan"]')
      .trigger("click");
    await nextTick();

    const propulsion = vehicle.draft.stages[0]!.propulsion!;
    expect(propulsion.turbofan!.fuel_mass_kg).toBe(
      TURBOFAN_DEFAULTS.fuel_mass_kg,
    );
    expect(propulsion.propellant_mass_kg).toBe(
      TURBOFAN_DEFAULTS.fuel_mass_kg,
    );
  });

  it("Raj warhead +30 kg updates the intact snapshot and rocket-level mirror", async () => {
    const vehicle = useVehicleStore();
    const intact = makeFreshStage(1);
    intact.name = "booster";
    intact.propulsion = {
      name: "booster",
      kind: "solid",
      dry_mass_kg: 204.64245,
      propellant_mass_kg: 416.748,
      solid: {
        nominal_thrust_N: 43_277.18149681533,
        isp_s: 249.3765890543093,
        burn_time_s: 23.55,
      },
    };
    intact.massProperties = {
      wet: {
        mass_kg: 621.39045,
        cg_x_m: 2.448802,
        inertia_kgm2: [13.434399, 538.321029, 538.321029],
      },
      dry: {
        mass_kg: 204.64245,
        cg_x_m: 1.995907,
        inertia_kgm2: [5.450438, 311.273479, 311.273479],
      },
    };
    const warhead = makeFreshStage(2);
    warhead.name = "warhead";
    warhead.role = "coast";
    warhead.propulsion = {
      name: "warhead",
      kind: "coast",
      dry_mass_kg: 107.745184,
      propellant_mass_kg: 0,
    };
    warhead.massProperties = {
      wet: {
        mass_kg: 107.745184,
        cg_x_m: 1.060379,
        inertia_kgm2: [1.833941, 13.866809, 13.866809],
      },
      dry: {
        mass_kg: 107.745184,
        cg_x_m: 1.060379,
        inertia_kgm2: [1.833941, 13.866809, 13.866809],
      },
    };
    vehicle.update({
      missionClass: "two-stage",
      stageMassSemantics: "configuration_snapshots",
      stages: [intact, warhead],
      massProperties: structuredClone(intact.massProperties),
    });
    const w = mount(PropulsionComposerPane, {
      global: { provide: { wizardSigned: ref(false) } },
    });
    wrapper = w;
    await nextTick();

    await w
      .get('[data-testid="propulsion-stage-1-dry-mass"]')
      .setValue("137.745184");
    await nextTick();

    expect(vehicle.draft.stages[1]!.propulsion!.dry_mass_kg).toBeCloseTo(
      137.745184,
      9,
    );
    expect(vehicle.draft.stages[0]!.propulsion!.dry_mass_kg).toBeCloseTo(
      234.64245,
      9,
    );
    expect(vehicle.draft.stages[0]!.massProperties!.wet.mass_kg).toBeCloseTo(
      651.39045,
      9,
    );
    expect(vehicle.draft.massProperties!.wet.mass_kg).toBeCloseTo(651.39045, 9);
  });

  it("contains wide controls inside the composer at narrow widths", async () => {
    const { wrapper: w } = mountWithStoreStage(freshQabthah1Stage());
    wrapper = w;
    await nextTick();

    const pane = w.get('[data-testid="propulsion-composer-pane"]');
    expect(pane.classes()).toContain("min-w-0");
    expect(pane.classes()).toContain("max-w-full");
    expect(pane.classes()).toContain("overflow-x-hidden");
    const stage = w.get('[data-testid="propulsion-stage-0"]');
    expect(stage.classes()).toContain("min-w-0");
    expect(stage.classes()).toContain("overflow-x-hidden");
  });

  it("solid → liquid → solid round-trip preserves the original solid sub-spec", async () => {
    const { wrapper: w, vehicle } = mountWithStoreStage(freshQabthah1Stage());
    wrapper = w;
    await nextTick();

    // Initial: stage 0 kind=solid, with catalog-hydrated values.
    const initialKind = w.find('[data-testid="propulsion-stage-0-kind-solid"]');
    expect(initialKind.attributes("aria-checked")).toBe("true");

    // Step 1 — click Liquid chip.
    const liquidChip = w.find('[data-testid="propulsion-stage-0-kind-liquid"]');
    await liquidChip.trigger("click");
    await nextTick();
    expect(liquidChip.attributes("aria-checked")).toBe("true");

    // The kind chip switched; the store should still carry `solid`
    // sub-spec (FOLLOWUP-3 preservation) AND now a `liquid` sub-spec.
    const propAfterLiquid = vehicle.draft.stages[0]!.propulsion!;
    expect(propAfterLiquid.kind).toBe("liquid");
    expect(propAfterLiquid.solid).toEqual(QABTHAH1_BOOSTER_PROPULSION.solid);
    expect(propAfterLiquid.liquid).toBeDefined();

    // Step 2 — click Solid chip again.
    const solidChip = w.find('[data-testid="propulsion-stage-0-kind-solid"]');
    await solidChip.trigger("click");
    await nextTick();
    expect(solidChip.attributes("aria-checked")).toBe("true");

    // Round-trip invariant: solid sub-spec must match the original
    // 820 / 248 / 4.77 — NOT the bare SOLID_DEFAULTS (5000 / 240 / 30).
    const propAfterRoundTrip = vehicle.draft.stages[0]!.propulsion!;
    expect(propAfterRoundTrip.kind).toBe("solid");
    expect(propAfterRoundTrip.solid).toEqual(QABTHAH1_BOOSTER_PROPULSION.solid);
    // Liquid sub-spec ALSO persists (operator may bounce back to it).
    expect(propAfterRoundTrip.liquid).toBeDefined();
  });

  it("same-kind re-click is a no-op (FOLLOWUP-2 idempotence preserved)", async () => {
    const { wrapper: w, vehicle } = mountWithStoreStage(freshQabthah1Stage());
    wrapper = w;
    await nextTick();

    const solidChip = w.find('[data-testid="propulsion-stage-0-kind-solid"]');
    // Snapshot the propulsion BEFORE the re-click.
    const before = JSON.parse(
      JSON.stringify(vehicle.draft.stages[0]!.propulsion),
    );
    await solidChip.trigger("click");
    await nextTick();
    // The solid sub-spec must still match the original (no
    // SOLID_DEFAULTS pollution).
    expect(vehicle.draft.stages[0]!.propulsion!.solid).toEqual(
      QABTHAH1_BOOSTER_PROPULSION.solid,
    );
    // Whole propulsion identical to pre-click (idempotent).
    expect(vehicle.draft.stages[0]!.propulsion).toEqual(before);
  });

  it("first-time kind switch seeds defaults for the new kind only", async () => {
    const { wrapper: w, vehicle } = mountWithStoreStage(freshQabthah1Stage());
    wrapper = w;
    await nextTick();

    const hybridChip = w.find('[data-testid="propulsion-stage-0-kind-hybrid"]');
    await hybridChip.trigger("click");
    await nextTick();

    const prop = vehicle.draft.stages[0]!.propulsion!;
    expect(prop.kind).toBe("hybrid");
    expect(prop.hybrid).toBeDefined();
    // Solid sub-spec survives.
    expect(prop.solid).toEqual(QABTHAH1_BOOSTER_PROPULSION.solid);
    // Liquid not seeded (operator never visited Liquid).
    expect(prop.liquid).toBeUndefined();
  });

  // J-R7.11.0 — `setMissionClass('two-stage')` adds a sustainer.
  // Pre-fix the composer (with local reactive copy) stayed at 1 panel
  // because props only fire at mount.  Post-fix the composer reads
  // `vehicle.draft.stages` reactively and immediately shows 2 panels.
  it('store-driven: setMissionClass("two-stage") grows the composer to 2 panels live', async () => {
    const { wrapper: w, vehicle } = mountWithStoreStage(freshQabthah1Stage());
    wrapper = w;
    await nextTick();

    // Initial: 1 stage / 1 composer panel.
    expect(
      w.findAll('[data-testid^="propulsion-stage-"][data-testid$="-name"]'),
    ).toHaveLength(1);

    // Grow to two-stage via store action.
    vehicle.setMissionClass("two-stage");
    await nextTick();

    // Composer reactively renders 2 panels (no remount required).
    expect(
      w.findAll('[data-testid^="propulsion-stage-"][data-testid$="-name"]'),
    ).toHaveLength(2);
    // Stage 2 panel carries the makeFreshStage seeded propulsion
    // (5000 N / 240 s / 30 s sentinel — operator will edit).
    expect(vehicle.draft.stages[1]!.propulsion!.kind).toBe("solid");
    expect(vehicle.draft.stages[1]!.propulsion!.solid!.nominal_thrust_N).toBe(
      5000,
    );
  });

  it("wizardSigned disables editing with a visible read-only badge but no dimming", async () => {
    const { wrapper: w, vehicle } = mountWithStoreStage(freshQabthah1Stage(), {
      signed: true,
    });
    wrapper = w;
    await nextTick();

    const pane = w.find('[data-testid="propulsion-composer-pane"]');
    expect(pane.attributes("disabled")).toBeDefined();
    expect(pane.attributes("class") ?? "").not.toContain("opacity-");
    expect(pane.attributes("class") ?? "").toContain("ring-warning");
    const badge = w.find('[data-testid="propulsion-readonly-badge"]');
    expect(badge.exists()).toBe(true);
    expect(badge.text()).toContain("Read-only");

    // payload-mass field removed (J-R7.PAYLOAD-REVERT) — no input to test.

    await w
      .find('[data-testid="propulsion-stage-0-kind-liquid"]')
      .trigger("click");
    await nextTick();
    expect(vehicle.draft.stages[0]!.propulsion!.kind).toBe("solid");
    expect(vehicle.draft.stages[0]!.propulsion!.liquid).toBeUndefined();
  });
});
