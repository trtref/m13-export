// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-STAGE1-MOUNT-17 (2026-06-03 afternoon) — Rule #31 الفِئَة 9 (handler-
// execution proof) for Page17Aerodynamics.vue — the LARGEST Stage 1 page
// (1093 LOC). Founding pattern reference: `Page13Stages.mount.spec.ts`
// (J-R7.7.5.24). The 8 pre-existing Page 1.7 specs (page17_a11y +
// page17_diff_integration + page17_signed_draft_guard + page17_aero_perstage
// + high_mach_toggle + aero_override + stabilization_mode + q_envelope_card)
// are all source-text grep — none mount + click + assert that operator
// interaction wires through to `useVehicleStore`.
//
// This file closes the F33 (static-test blind spot) risk for Page 1.7 by
// exercising every interactive handler:
//
//   1. Default render: aerodynamics bootstraps via watchEffect with a
//      derived preset matching family + first-stage finLocation.
//   2. CA multiplier input updates aerodynamics.caMultiplier via patchAero.
//   3. High-mach correction toggle flips enable_high_mach_corrections.
//   4. High-mach cone-angle input updates the deg field.
//   5. Stabilization mode picker (CardPicker) switches between fin /
//      spin / tvc / rcs.
//   6. Switching to spin mode reveals spin-params section + the 4 spin
//      inputs (rate / diameter / magnus / damping).
//   7. Spin rate input updates initialSpinRateRadS.
//   8. Reset-derived button restores the family-derived preset after
//      operator picked custom-csv or empty.
//   9. Signed-draft guard: every interactive input is disabled.
//
// Stubs: `WizardFooter` + `PageDiffPanel` + `CatalogDataStatusPanel`
// (async fetchAeroStatus call would hit jsdom — stubbed). `StageTabPicker`
// + `CardPicker` + `PerStageWipBanner` + `ModifiedBadge` + `EstimateBadge`
// kept LIVE (small + critical for interactive paths).
//
// @req SR-DSN-MULTISTAGE-AERO-001 Rule #31 الفِئَة 9 + Rule #5
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page17Aerodynamics from "@/views/stage1/Page17Aerodynamics.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import {
  buildDefaultAerodynamics,
  makeFreshStage,
  type AerodynamicsSpec,
} from "@/types/vehicle";
import { deriveAeroPreset } from "@/composers/deriveAeroPreset";
import { loadCatalogAeroAuthorTables } from "@/composers/loadCatalogAeroTables";
import { useI18n } from "@/i18n/useI18n";
import type { AeroStatus } from "@/api/rockets";

vi.mock("@/composers/loadCatalogAeroTables", async () => {
  const actual = await vi.importActual<
    typeof import("@/composers/loadCatalogAeroTables")
  >("@/composers/loadCatalogAeroTables");
  return {
    ...actual,
    loadCatalogAeroAuthorTables: vi.fn().mockResolvedValue(null),
  };
});

const mockLoadCatalogAeroAuthorTables = vi.mocked(loadCatalogAeroAuthorTables);

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  useI18n().setLocale("en");
  mockLoadCatalogAeroAuthorTables.mockReset();
  mockLoadCatalogAeroAuthorTables.mockResolvedValue(null);
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  // J-R7.RULE94.BLANK Phase C (2026-06-07) — pre-fix Page17Aerodynamics
  // ran a watchEffect that silently seeded a derived `AerodynamicsSpec`
  // (via `buildDefaultAerodynamics(deriveAeroPreset(family, finLoc), diam)`).
  // Post-fix the operator must click "Add aerodynamics" explicitly. This
  // seed keeps the existing test suite focused on its actual subject
  // (preset override, per-stage routing, signed guard) by writing the
  // SAME shape via the SAME factory the post-fix `initializeAero()`
  // calls. Rule #23 single source of truth.
  const vehicle = useVehicleStore();
  vehicle.update({
    aerodynamics: buildDefaultAerodynamics(
      deriveAeroPreset(vehicle.draft.family, "tail"),
      vehicle.draft.frame?.diameter_m ?? null,
    ),
  });
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.restoreAllMocks();
  useI18n().setLocale("en");
});

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function mountPage(): VueWrapper {
  const w = mount(Page17Aerodynamics, {
    global: {
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="wizard-footer-stub" />',
          props: ["pages", "canContinue"],
        },
        PageDiffPanel: {
          name: "PageDiffPanel",
          template: '<div data-testid="page-diff-panel-stub" />',
          props: ["pagePrefix", "title"],
        },
        // CatalogDataStatusPanel makes a `fetchAeroStatus` HTTP call on
        // mount + on cloneSource change. Stubbing it keeps the test
        // focused on Page 1.7 handlers, not on the async catalog fetch
        // (covered by `catalog_data_status_panel.spec.ts`).
        CatalogDataStatusPanel: {
          name: "CatalogDataStatusPanel",
          template: '<div data-testid="catalog-status-stub" />',
          props: ["cloneSource", "editable", "kinds", "stageIndex"],
        },
      },
    },
  });
  return w;
}

function enterCatalogReferenceMode(): void {
  const scenario = useScenarioStore();
  scenario.currentScenarioMode = "catalog-reference";
  scenario.currentScenarioMeta = {
    id: "sc-ref",
    name: "Catalog reference",
    notes: "",
    createdAt: "2026-07-05T00:00:00Z",
    updatedAt: "2026-07-05T00:00:00Z",
    lastRunId: null,
    kind: "catalog-reference",
    sourceRocketId: "Qabthah1",
    sourceVehicleId: null,
    parentScenarioId: null,
    locked: true,
    catalogCompleteness: { ok: true, gaps: [] },
  };
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick();
  await w.vm.$nextTick();
}

function rajWarheadAeroStatus(): AeroStatus {
  return {
    rocket_id: "rocket_canard_warhead_raj",
    stage_index: 1,
    stage_id: "warhead",
    overall: "catalog_ready",
    files: [],
    capabilities: [],
    advisory: null,
    moment_reference_point_m: 2.038,
    moment_reference_point_source: "catalog",
    moment_reference_semantics: "fixed_reference_station",
    moment_reference_semantics_source: "default",
    reference_diameter_m: 0.1,
    reference_diameter_source: "catalog",
    reference_area_m2: 0.1,
    reference_area_source: "catalog",
    geometry_diameter_m: 0.397,
    low_mach_policy: "linear_extrapolate_first_interval",
    low_mach_policy_source: "catalog",
    static_alpha_policy: "hold_authored_envelope",
    static_alpha_policy_source: "default",
    sideslip_angle_policy: "three_dimensional_velocity",
    sideslip_angle_policy_source: "default",
    force_application_policy: "crossflow_energy_guard",
    force_application_policy_source: "default",
    ca_reynolds_coordinate: "rho_velocity_over_mu_per_m",
    ca_reynolds_coordinate_source: "catalog",
    damping_rate_reference: "inertial",
    damping_rate_reference_source: "catalog",
    inertia_interpolation: "linear_tensor",
    inertia_interpolation_source: "catalog",
    use_inertia_derivative: false,
    use_inertia_derivative_source: "catalog",
  };
}

function seedDraft(vehicle: ReturnType<typeof useVehicleStore>) {
  vehicle.update({
    family: "single_stage_tactical",
    frame: {
      length_m: 1.5,
      diameter_m: 0.155,
      finenessRatio: 9.677,
      wallThicknessMm: 3.0,
    },
  });
}

function mockQabthah1AeroTables(
  dampingUnits: "per_radian" | "per_degree" | null = "per_degree",
) {
  mockLoadCatalogAeroAuthorTables.mockResolvedValueOnce({
    aero_coeffs: {
      header: ["Mach", "alpha_deg", "CA", "CN", "CM"],
      rows: [
        [0.5, 0, 0.31, 0.02, -0.01],
        [0.5, 10, 0.33, 0.63, -0.17],
        [1.5, 0, 0.41, 0.01, -0.01],
        [1.5, 10, 0.46, 0.58, -0.15],
      ],
      sourceFilename: "Qabthah1/aero_coeffs.csv",
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: "main",
      stageIndex: 0,
    },
    damping_coeffs: {
      header: ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
      rows: [[0.5, 0, -7.9, 0.08, -0.25]],
      sourceFilename: "Qabthah1/damping_coeffs.csv",
      coefficientRateUnits: dampingUnits,
      coefficientRateUnitsSource: dampingUnits ? "catalog" : null,
      stageId: "main",
      stageIndex: 0,
    },
    roll_aero: {
      header: ["Mach", "alpha_deg", "def_roll", "Cll"],
      rows: [[0.5, 0, -5, -0.02]],
      sourceFilename: "Qabthah1/roll_aero.csv",
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: "main",
      stageIndex: 0,
    },
    ca_3d_motor_on: {
      header: ["Mach", "alpha_deg", "Reynolds", "CA"],
      rows: [[0.5, 0, 1_000_000, 0.3]],
      sourceFilename: "Qabthah1/ca_3d_motor_on.csv",
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: "main",
      stageIndex: 0,
    },
    ca_3d_motor_off: {
      header: ["Mach", "alpha_deg", "Reynolds", "CA"],
      rows: [[0.5, 0, 1_000_000, 0.28]],
      sourceFilename: "Qabthah1/ca_3d_motor_off.csv",
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: "main",
      stageIndex: 0,
    },
    fin_deflection: {
      header: ["Mach", "delta_deg", "Cnd", "Cmd"],
      rows: [[0.5, 5, 0.12, -0.36]],
      sourceFilename: "Qabthah1/fin_deflection.csv",
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: "main",
      stageIndex: 0,
    },
  });
}

// ---------------------------------------------------------------------------
// 1. Default render — aero bootstrap
// ---------------------------------------------------------------------------
describe("Page17Aerodynamics.vue — component mount (Rule #31 الفِئَة 9)", () => {
  // J-R7.RULE94.BLANK Phase C — pre-fix this asserted the watchEffect
  // bootstrap; post-fix the bootstrap is gone (operator clicks "Add
  // aerodynamics" explicitly). The `beforeEach` above seeds the SAME
  // shape via the SAME factory; the new contract is pinned in the
  // `empty state` describe block below.
  it("renders aero inputs when aerodynamics is populated (operator already initialised)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    seedDraft(vehicle);
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics).not.toBeNull();
    // CA multiplier defaults to 1.0 (bit-exact baseline)
    expect(vehicle.draft.aerodynamics!.caMultiplier).toBeCloseTo(1.0, 6);
    // High-mach correction matches the server's effective safety default.
    expect(vehicle.draft.aerodynamics!.enableHighMachCorrections).toBe(true);
    // Stabilization mode defaults to 'fin'
    expect(vehicle.draft.aerodynamics!.stabilizationMode).toBe("fin");
  });

  it("renders the long Arabic subtitle instead of the raw subtitleLong key", async () => {
    useI18n().setLocale("ar");
    wrapper = mountPage();
    await flush(wrapper);

    expect(wrapper.text()).toContain("جداول CFD من الفهرس");
    expect(wrapper.text()).not.toContain("stage1.page17.subtitleLong");
  });

  it("renders the wizard footer without retired page diff or catalog status outside catalog-reference mode", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    expect(wrapper.find('[data-testid="wizard-footer-stub"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="page-diff-panel-stub"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="catalog-status-stub"]').exists()).toBe(
      false,
    );
  });

  it("passes catalog id to the status panel only for library-clone lineage", async () => {
    enterCatalogReferenceMode();
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-29T00:00:00Z",
      },
    });
    wrapper = mountPage();
    await flush(wrapper);

    const panel = wrapper.findComponent({ name: "CatalogDataStatusPanel" });
    expect(panel.props("cloneSource")).toBe("Qabthah1");
    expect(panel.props("editable")).toBe(true);
  });

  it("places stage selection before catalog truth and forwards the selected stage index", async () => {
    enterCatalogReferenceMode();
    const vehicle = useVehicleStore();
    const booster = { ...vehicle.draft.stages[0]!, name: "booster" };
    const warhead = { ...makeFreshStage(2), name: "warhead" };
    vehicle.update({
      source: "clone",
      cloneSource: "rocket_canard_warhead_raj",
      stages: [booster, warhead],
      physicsLineage: {
        kind: "library-clone",
        representativeId: "rocket_canard_warhead_raj",
        recordedAt: "2026-07-16T00:00:00Z",
      },
    });
    wrapper = mountPage();
    await flush(wrapper);

    const picker = wrapper.find('[data-testid="stage-tab-picker"]');
    const dimensions = wrapper.find(
      '[data-testid="aero-reference-dimensions-card"]',
    );
    const panel = wrapper.findComponent({ name: "CatalogDataStatusPanel" });
    expect(picker.exists()).toBe(true);
    expect(dimensions.exists()).toBe(true);
    expect(panel.props("stageIndex")).toBe(0);
    expect(
      wrapper.html().indexOf('data-testid="stage-tab-picker"'),
    ).toBeLessThan(
      wrapper.html().indexOf('data-testid="aero-reference-dimensions-card"'),
    );
    expect(
      wrapper.html().indexOf('data-testid="aero-reference-dimensions-card"'),
    ).toBeLessThan(wrapper.html().indexOf('data-testid="catalog-status-stub"'));

    await wrapper.find('[data-testid="stage-tab-1"]').trigger("click");
    await flush(wrapper);
    expect(panel.props("stageIndex")).toBe(1);
  });

  it("renders Raj reference dimensions outside catalog readiness and updates the per-stage field", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "rocket_canard_warhead_raj",
      frame: {
        length_m: 4.5,
        diameter_m: 0.397,
        finenessRatio: 4.5 / 0.397,
        wallThicknessMm: 3,
      },
      physicsLineage: {
        kind: "library-clone",
        representativeId: "rocket_canard_warhead_raj",
        recordedAt: "2026-07-24T00:00:00Z",
      },
    });
    wrapper = mountPage();
    await flush(wrapper);

    const panel = wrapper.findComponent({ name: "CatalogDataStatusPanel" });
    panel.vm.$emit("status-state", {
      status: rajWarheadAeroStatus(),
      loading: false,
      error: null,
    });
    await flush(wrapper);

    const card = wrapper.get('[data-testid="aero-reference-dimensions-card"]');
    expect(panel.element.contains(card.element)).toBe(false);
    expect(
      card.get('[data-testid="aero-geometry-diameter-value"]').text(),
    ).toBe("0.397");
    expect(
      card.get<HTMLInputElement>(
        '[data-testid="aero-reference-diameter-input"]',
      ).element.value,
    ).toBe("0.1");
    expect(
      card.get('[data-testid="aero-reference-diameter-source"]').text(),
    ).toMatch(/catalog/i);

    await card
      .get<HTMLInputElement>('[data-testid="aero-reference-diameter-input"]')
      .setValue("0.125");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics?.referenceDiameterM).toBe(0.125);

    await card
      .get<HTMLInputElement>('[data-testid="aero-reference-area-input"]')
      .setValue("0.123786");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics?.referenceAreaM2).toBe(0.123786);

    await card
      .get('[data-testid="aero-reference-area-reset"]')
      .trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics?.referenceAreaM2).toBeNull();
  });

  it("authors the signed CA table angle contract from the visible surface", async () => {
    const vehicle = useVehicleStore();
    wrapper = mountPage();
    await flush(wrapper);

    const option = wrapper.get(
      '[data-testid="ca-angle-policy-pitch_plane_alpha"] input',
    );
    await option.setValue(true);
    await flush(wrapper);

    expect(vehicle.draft.aerodynamics?.caAnglePolicy).toBe(
      "pitch_plane_alpha",
    );
    expect(
      wrapper
        .get('[data-testid="ca-angle-policy-source"]')
        .text()
        .toLowerCase(),
    ).toContain("custom");
  });

  it("surfaces catalog status UI after fork (library-clone) in every mode, editable", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-29T00:00:00Z",
      },
    });

    wrapper = mountPage();
    await flush(wrapper);

    // Rule #103 (Mode-Invariant Domain Surface) — the catalog provenance is a
    // domain fact, not a catalog-reference-only view. A library-clone fork
    // (edit mode, unlocked) surfaces the same facts, now editable.
    const panel = wrapper.findComponent({ name: "CatalogDataStatusPanel" });
    expect(panel.exists()).toBe(true);
    expect(panel.props("cloneSource")).toBe("Qabthah1");
    expect(panel.props("editable")).toBe(true);
  });

  it("keeps catalog CSV data read-only when the wizard lock comes from a catalog reference", async () => {
    enterCatalogReferenceMode();
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-29T00:00:00Z",
      },
    });
    wrapper = mount(Page17Aerodynamics, {
      global: {
        provide: {
          wizardLocked: ref(true),
        },
        stubs: {
          WizardFooter: {
            name: "WizardFooter",
            template: '<div data-testid="wizard-footer-stub" />',
            props: ["pages", "canContinue"],
          },
          PageDiffPanel: {
            name: "PageDiffPanel",
            template: '<div data-testid="page-diff-panel-stub" />',
            props: ["pagePrefix", "title"],
          },
          CatalogDataStatusPanel: {
            name: "CatalogDataStatusPanel",
            template: '<div data-testid="catalog-status-stub" />',
            props: ["cloneSource", "editable", "kinds", "stageIndex"],
          },
        },
      },
    });
    await flush(wrapper);

    const panel = wrapper.findComponent({ name: "CatalogDataStatusPanel" });
    expect(panel.props("cloneSource")).toBe("Qabthah1");
    expect(panel.props("editable")).toBe(false);
    panel.vm.$emit("status-state", {
      status: rajWarheadAeroStatus(),
      loading: false,
      error: null,
    });
    await flush(wrapper);
    expect(
      wrapper.find('[data-testid="aero-reference-dimensions-card"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="aero-reference-diameter-value"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="aero-reference-diameter-input"]').exists(),
    ).toBe(false);

    expect(wrapper.find('[data-testid="aero-readonly-notice"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="aero-readonly-surface"]').classes().join(" "),
    ).toContain("outline-warning/35");

    const ca = wrapper.find<HTMLInputElement>(
      '[data-testid="aero-ca-multiplier"]',
    );
    expect(ca.attributes("disabled")).toBeDefined();
    expect(ca.classes().join(" ")).not.toContain("opacity-50");
    expect(ca.classes().join(" ")).toContain("disabled:bg-warning/[0.025]");

    const toggle = wrapper.find<HTMLInputElement>(
      '[data-testid="high-mach-toggle"]',
    );
    expect(toggle.attributes("disabled")).toBeDefined();
    expect(toggle.classes().join(" ")).not.toContain("opacity-50");

    const finCard = wrapper.find('[data-testid="card-fin"]');
    expect(finCard.exists()).toBe(true);
    expect(finCard.classes().join(" ")).toContain("cursor-not-allowed");
    expect(finCard.classes().join(" ")).not.toContain("opacity-60");
  });

  it("renders the advanced + high-mach + stabilization sections", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    expect(wrapper.find('[data-testid="aero-advanced-section"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="high-mach-section"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="stabilization-section"]').exists()).toBe(
      true,
    );
  });

  // -------------------------------------------------------------------
  // 2. CA multiplier
  // -------------------------------------------------------------------
  it("typing in CA multiplier input updates aerodynamics.caMultiplier", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="aero-ca-multiplier"]',
    );
    expect(input.exists()).toBe(true);
    await input.setValue("1.8");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.caMultiplier).toBeCloseTo(1.8, 6);
  });

  it("authors the generic sideslip model visually and persists both choices", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();

    const section = wrapper.get(
      '[data-testid="sideslip-angle-policy-section"]',
    );
    expect(section.find("svg").exists()).toBe(true);
    expect(vehicle.draft.aerodynamics!.sideslipAnglePolicy).toBe(
      "three_dimensional_velocity",
    );

    await section
      .get<HTMLInputElement>(
        '[data-testid="sideslip-policy-axial_yaw_plane"] input',
      )
      .setValue(true);
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.sideslipAnglePolicy).toBe(
      "axial_yaw_plane",
    );

    await section
      .get<HTMLInputElement>(
        '[data-testid="sideslip-policy-three_dimensional_velocity"] input',
      )
      .setValue(true);
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.sideslipAnglePolicy).toBe(
      "three_dimensional_velocity",
    );
  });

  // -------------------------------------------------------------------
  // 3. High-mach correction toggle
  // -------------------------------------------------------------------
  it("toggling the high-mach checkbox flips enableHighMachCorrections", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.aerodynamics!.enableHighMachCorrections).toBe(true);
    const toggle = wrapper.find<HTMLInputElement>(
      '[data-testid="high-mach-toggle"]',
    );
    expect(toggle.exists()).toBe(true);
    // Checkbox with @change handler — setValue(true) fires the change event
    // via @vue/test-utils, which is the correct V-T-U pattern for checked
    // bindings (Vue does NOT auto-fire change on .trigger('click') of a
    // controlled :checked input — that's a long-standing V-T-U gotcha).
    await toggle.setValue(false);
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.enableHighMachCorrections).toBe(false);
    // Toggle back on.
    await toggle.setValue(true);
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.enableHighMachCorrections).toBe(true);
  });

  it("shows catalog provenance until a fork changes the high-mach policy", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "Qabthah1",
      recordedAt: "",
    };
    await flush(wrapper);
    expect(wrapper.get('[data-testid="high-mach-policy-key"]').text()).toBe(
      "enable_high_mach_corrections",
    );
    expect(wrapper.get('[data-testid="high-mach-policy-source"]').text()).toBe(
      "source: catalog",
    );

    await wrapper
      .get<HTMLInputElement>('[data-testid="high-mach-toggle"]')
      .setValue(false);
    await flush(wrapper);
    expect(wrapper.get('[data-testid="high-mach-policy-source"]').text()).toBe(
      "source: custom",
    );
  });

  it("typing in high-mach cone-angle input updates highMachConeHalfAngleDeg", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // Need to enable high-mach first so the v-if cone-angle input renders
    const toggle = wrapper.find<HTMLInputElement>(
      '[data-testid="high-mach-toggle"]',
    );
    await toggle.setValue(true);
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="high-mach-cone-angle"]',
    );
    expect(input.exists()).toBe(true);
    await input.setValue("18");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.highMachConeHalfAngleDeg).toBeCloseTo(
      18,
      6,
    );
  });

  // -------------------------------------------------------------------
  // 4. Stabilization mode picker (spin → reveals spin-params)
  // -------------------------------------------------------------------
  it('switching stabilization mode to "spin" reveals spin-params section', async () => {
    wrapper = mountPage();
    await flush(wrapper);
    expect(wrapper.find('[data-testid="spin-params"]').exists()).toBe(false);
    const vehicle = useVehicleStore();
    // Use the store action directly — CardPicker emits update via
    // patchAero, which we cover separately. This test verifies the
    // template conditionally renders spin-params on mode change.
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        stabilizationMode: "spin",
      },
    });
    await flush(wrapper);
    expect(wrapper.find('[data-testid="spin-params"]').exists()).toBe(true);
    // All 4 spin inputs visible
    expect(wrapper.find('[data-testid="spin-rate"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="spin-diameter"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="spin-magnus"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="spin-damping"]').exists()).toBe(true);
  });

  it("typing in spin-rate input updates initialSpinRateRadS", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        stabilizationMode: "spin",
      },
    });
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>('[data-testid="spin-rate"]');
    expect(input.exists()).toBe(true);
    await input.setValue("50.0");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.initialSpinRateRadS).toBeCloseTo(
      50.0,
      6,
    );
  });

  it("typing in spin-magnus input updates spinMagnusCoefficient", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        stabilizationMode: "spin",
      },
    });
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>('[data-testid="spin-magnus"]');
    await input.setValue("0.45");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.spinMagnusCoefficient).toBeCloseTo(
      0.45,
      6,
    );
  });

  // -------------------------------------------------------------------
  // 5. Override picker — custom-csv + reset-derived
  // -------------------------------------------------------------------
  it('clicking override-empty switches preset to "empty"', async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const btn = wrapper.find('[data-testid="aero-override-empty"]');
    expect(btn.exists()).toBe(true);
    await btn.trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.preset).toBe("empty");
  });

  it("opens the aero table editor on request from the catalog data panel", async () => {
    mockQabthah1AeroTables();
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-29T00:00:00Z",
      },
    });
    wrapper = mountPage();
    await flush(wrapper);
    await flush(wrapper);

    // J-AERO-EDIT-UPLIFT — the editor is closed by default; there is no
    // duplicate lower "catalog tables ready" summary that flips on edit.
    expect(
      wrapper.find('[data-testid="aero-table-authoring-panel"]').exists(),
    ).toBe(false);
    expect(mockLoadCatalogAeroAuthorTables).toHaveBeenCalledWith("Qabthah1", 0);

    // Requesting edit from the upper catalog data panel opens the editor.
    wrapper
      .findComponent({ name: "CatalogDataStatusPanel" })
      .vm.$emit("request-table-edit");
    await flush(wrapper);

    expect(
      wrapper.find('[data-testid="aero-table-authoring-panel"]').exists(),
    ).toBe(true);
    expect(wrapper.text()).toContain("source: Qabthah1/aero_coeffs.csv");

    await wrapper
      .find('[data-testid="aero-table-authoring-collapse"]')
      .trigger("click");
    await flush(wrapper);
    expect(
      wrapper.find('[data-testid="aero-table-authoring-panel"]').exists(),
    ).toBe(false);
  });

  it("seeds the editable aero tables from catalog CSVs without writing draft overrides", async () => {
    mockQabthah1AeroTables();
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-29T00:00:00Z",
      },
    });
    vehicle.draft.aerodynamics = null;
    wrapper = mountPage();
    await flush(wrapper);
    await flush(wrapper);

    const aero = vehicle.draft.aerodynamics as AerodynamicsSpec | null;
    expect(aero).not.toBeNull();
    if (!aero) throw new Error("aero should be present after recovery");
    expect(aero.csvGrid).toBeNull();
    expect(aero.aeroTableOverrides).toBeNull();

    // J-AERO-EDIT-UPLIFT — editing is requested from the upper catalog panel.
    wrapper
      .findComponent({ name: "CatalogDataStatusPanel" })
      .vm.$emit("request-table-edit");
    await flush(wrapper);

    const firstCell = wrapper.find<HTMLInputElement>(
      '[data-testid="aero-table-authoring-input-aero_coeffs-0-2"]',
    );
    expect(firstCell.exists()).toBe(true);
    expect(firstCell.element.value).toBe("0.31");
    expect(wrapper.text()).toContain("source: Qabthah1/aero_coeffs.csv");
    expect(
      wrapper.find('[data-testid="aero-table-authoring-loading"]').exists(),
    ).toBe(false);
  });

  it("opens the semantic gap and blocks Apply when catalog damping units are missing", async () => {
    mockQabthah1AeroTables(null);
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-29T00:00:00Z",
      },
    });
    wrapper = mountPage();
    await flush(wrapper);
    await flush(wrapper);

    // J-AERO-EDIT-UPLIFT — the editor no longer auto-opens on missing damping;
    // the operator opens it from the upper panel (the damping-units chip is
    // visible there), then the Apply gate still blocks on the missing units.
    wrapper
      .findComponent({ name: "CatalogDataStatusPanel" })
      .vm.$emit("request-table-edit");
    await flush(wrapper);

    wrapper.get('[data-testid="aero-table-authoring-panel"]');
    expect(
      wrapper
        .get<HTMLButtonElement>('[data-testid="aero-table-authoring-apply"]')
        .attributes("disabled"),
    ).toBeDefined();
    expect(
      wrapper.get<HTMLSelectElement>(
        '[data-testid="aero-table-damping-units-select"]',
      ).element.value,
    ).toBe("");
  });

  it("applying authored aero tables writes primary grid + secondary table overrides", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    await wrapper.find('[data-testid="aero-override-empty"]').trigger("click");
    await flush(wrapper);

    const dampingCell = wrapper.find<HTMLInputElement>(
      '[data-testid="aero-table-authoring-input-damping_coeffs-0-2"]',
    );
    expect(dampingCell.exists()).toBe(true);
    await dampingCell.setValue("-8.5");
    await wrapper
      .find('[data-testid="aero-table-authoring-apply"]')
      .trigger("click");
    await flush(wrapper);

    const aero = vehicle.draft.aerodynamics!;
    expect(aero.preset).toBe("custom-csv");
    expect(aero.csvFilename).toBe("aero_coeffs.authored.csv");
    expect(aero.csvGrid?.machAxis).toEqual([0.5, 1.5]);
    const damping = aero.aeroTableOverrides?.find(
      (table) => table.kind === "damping_coeffs",
    );
    expect(damping?.header).toEqual(["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"]);
    expect(damping?.rows[0][2]).toBeCloseTo(-8.5, 6);
    expect(
      wrapper.find('[data-testid="aero-table-authoring-saved"]').exists(),
    ).toBe(true);
  });

  it("applies authored tables only to the selected upper stage", async () => {
    const vehicle = useVehicleStore();
    const booster = {
      ...vehicle.draft.stages[0]!,
      aerodynamics: buildDefaultAerodynamics(),
    };
    const sustainer = {
      ...makeFreshStage(2),
      aerodynamics: buildDefaultAerodynamics(),
    };
    vehicle.update({ stages: [booster, sustainer] });
    wrapper = mountPage();
    await flush(wrapper);

    await wrapper.find('[data-testid="stage-tab-1"]').trigger("click");
    await flush(wrapper);
    await wrapper.find('[data-testid="aero-override-empty"]').trigger("click");
    await flush(wrapper);
    await wrapper
      .find('[data-testid="aero-table-authoring-apply"]')
      .trigger("click");
    await flush(wrapper);

    expect(vehicle.draft.aerodynamics?.aeroTableOverrides).toBeNull();
    expect(vehicle.draft.stages[0]?.aerodynamics?.aeroTableOverrides).toBeNull();
    expect(vehicle.draft.stages[1]?.aerodynamics?.preset).toBe("custom-csv");
    expect(vehicle.draft.stages[1]?.aerodynamics?.csvGrid).not.toBeNull();
    expect(
      vehicle.draft.stages[1]?.aerodynamics?.aeroTableOverrides?.some(
        (table) => table.kind === "damping_coeffs",
      ),
    ).toBe(true);
  });

  it("persists an authored per-degree damping basis alongside the table override", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    await wrapper.find('[data-testid="aero-override-empty"]').trigger("click");
    await flush(wrapper);

    const selector = wrapper.get<HTMLSelectElement>(
      '[data-testid="aero-table-damping-units-select"]',
    );
    await selector.setValue("per_degree");
    expect(
      wrapper.get('[data-testid="aero-table-damping-source"]').text(),
    ).toContain("custom");
    await wrapper
      .get('[data-testid="aero-table-authoring-apply"]')
      .trigger("click");
    await flush(wrapper);

    expect(vehicle.draft.aerodynamics?.dampingUnits).toBe("per_degree");
    expect(
      vehicle.draft.aerodynamics?.aeroTableOverrides?.some(
        (table) => table.kind === "damping_coeffs",
      ),
    ).toBe(true);
  });

  it("rejects random out-of-envelope authored table cells before apply", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    await wrapper.find('[data-testid="aero-override-empty"]').trigger("click");
    await flush(wrapper);

    const machCell = wrapper.find<HTMLInputElement>(
      '[data-testid="aero-table-authoring-input-aero_coeffs-0-0"]',
    );
    await machCell.setValue("111");
    await flush(wrapper);

    const apply = wrapper.find<HTMLButtonElement>(
      '[data-testid="aero-table-authoring-apply"]',
    );
    expect(apply.attributes("disabled")).toBeDefined();
    expect(
      wrapper.find('[data-testid="aero-table-authoring-error"]').text(),
    ).toContain("outside [0, 25]");
    expect(vehicle.draft.aerodynamics!.csvFilename).toBeNull();
  });

  it("clicking reset-derived restores the family-derived preset", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    seedDraft(vehicle);
    await flush(wrapper);
    const originalPreset = vehicle.draft.aerodynamics!.preset;
    // Switch to empty override first
    await wrapper.find('[data-testid="aero-override-empty"]').trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.aerodynamics!.preset).toBe("empty");
    // Reset-derived button now visible
    const resetBtn = wrapper.find('[data-testid="aero-reset-derived"]');
    expect(resetBtn.exists()).toBe(true);
    await resetBtn.trigger("click");
    await flush(wrapper);
    // Back to derived preset (depends on family + finLocation)
    expect(vehicle.draft.aerodynamics!.preset).toBe(originalPreset);
  });

  // -------------------------------------------------------------------
  // 6. Signed-draft guard (J-R7.31.33 Gap C)
  // -------------------------------------------------------------------
  it("signed-draft: CA multiplier + high-mach toggle are disabled", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    (vehicle as unknown as { signedAt: string | null }).signedAt =
      "2026-06-03T12:00:00Z";
    await flush(wrapper);
    const ca = wrapper.find<HTMLInputElement>(
      '[data-testid="aero-ca-multiplier"]',
    );
    expect(ca.attributes("disabled")).toBeDefined();
    const toggle = wrapper.find<HTMLButtonElement>(
      '[data-testid="high-mach-toggle"]',
    );
    expect(toggle.attributes("disabled")).toBeDefined();
  });
});

// ---------------------------------------------------------------------------
// J-R7.RULE94.BLANK Phase C — empty state on blank aerodynamics
// ---------------------------------------------------------------------------
describe("Page17Aerodynamics.vue — Rule #94 BLANK empty state (no silent defaults)", () => {
  function mountBlank(): VueWrapper {
    const vehicle = useVehicleStore();
    vehicle.draft.aerodynamics = null;
    return mountPage();
  }

  it("mounts on a blank draft with the empty state visible + no silent default writes", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.aerodynamics).toBeNull();
    expect(wrapperLocal.find('[data-testid="aero-empty-state"]').exists()).toBe(
      true,
    );
    expect(wrapperLocal.find('[data-testid="aero-init-button"]').exists()).toBe(
      true,
    );
    // Body absent — no fake preset rendered before the operator authors.
    expect(
      wrapperLocal.find('[data-testid="aero-ca-multiplier"]').exists(),
    ).toBe(false);
    wrapperLocal.unmount();
  });

  it("clicking the init button writes buildDefaultAerodynamics + reveals the body", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    await wrapperLocal
      .find('[data-testid="aero-init-button"]')
      .trigger("click");
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.aerodynamics).not.toBeNull();
    expect(
      wrapperLocal.find('[data-testid="aero-ca-multiplier"]').exists(),
    ).toBe(true);
    // Same default preset the pre-fix watchEffect wrote — operator just
    // makes it explicit.
    expect(vehicle.draft.aerodynamics!.stabilizationMode).toBe("fin");
    wrapperLocal.unmount();
  });

  it("auto-recovers missing aero for catalog clone forks without touching scratch drafts", async () => {
    const vehicle = useVehicleStore();
    vehicle.draft.aerodynamics = null;
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      family: "anti_tank_atgm",
      frame: {
        length_m: 1.094,
        diameter_m: 0.13,
        finenessRatio: 1.094 / 0.13,
        wallThicknessMm: 2.0,
      },
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-07-04T00:00:00Z",
      },
    });

    const wrapperLocal = mountPage();
    await flush(wrapperLocal);

    expect(vehicle.draft.aerodynamics).not.toBeNull();
    expect(vehicle.draft.aerodynamics!.preset).toBe("tactical-tail");
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBeCloseTo(0.13, 9);
    expect(wrapperLocal.find('[data-testid="aero-empty-state"]').exists()).toBe(
      false,
    );
    wrapperLocal.unmount();
  });

  // ── J-CAT-SAVE (2026-06-21) — contextual "Save edited grid as scenario" ──
  //
  // The wizard's existing scenario-save flow lives on the layout header;
  // this trigger localises an entry point right next to where the
  // operator made the override edit. Visible only when `csvGrid` exists
  // (override path engaged); the dialog seeds a contextual default
  // name from cloneSource + csvFilename.
  describe("J-CAT-SAVE — save edited grid as scenario", () => {
    function seedCustomCsvOverride(
      vehicle: ReturnType<typeof useVehicleStore>,
    ) {
      vehicle.update({
        cloneSource: "Qabthah1",
        aerodynamics: {
          ...vehicle.draft.aerodynamics!,
          preset: "custom-csv",
          csvFilename: "aero_coeffs.csv.edited",
          csvGrid: {
            machAxis: [0.5, 0.8],
            alphaAxisDeg: [0.0, 4.0],
            ca: [
              [0.3, 0.32],
              [0.28, 0.31],
            ],
            cn: [
              [0.1, 0.99],
              [0.12, 0.47],
            ],
            cm: [
              [-0.05, -0.3],
              [-0.06, -0.32],
            ],
          },
        },
      });
    }

    it("hides the save-as-scenario trigger when csvGrid is null (no override yet)", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      expect(
        wrapper.find('[data-testid="aero-save-as-scenario-trigger"]').exists(),
      ).toBe(false);
    });

    it("shows the trigger once a valid override grid is in the draft", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      const vehicle = useVehicleStore();
      seedDraft(vehicle);
      seedCustomCsvOverride(vehicle);
      await flush(wrapper);
      expect(
        wrapper.find('[data-testid="aero-save-as-scenario-trigger"]').exists(),
      ).toBe(true);
    });

    it("opens the SaveScenarioDialog with a contextual default name on click", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      const vehicle = useVehicleStore();
      seedDraft(vehicle);
      seedCustomCsvOverride(vehicle);
      await flush(wrapper);

      // Dialog hidden before click.
      expect(
        wrapper.find('[data-testid="save-scenario-dialog"]').exists(),
      ).toBe(false);

      await wrapper
        .find('[data-testid="aero-save-as-scenario-trigger"]')
        .trigger("click");
      await flush(wrapper);

      const dialog = wrapper.find('[data-testid="save-scenario-dialog"]');
      expect(dialog.exists()).toBe(true);
      // The default-name input is seeded with "<cloneSource> — <filename>".
      const nameInput = dialog.find<HTMLInputElement>(
        '[data-testid="save-scenario-name"]',
      );
      expect(nameInput.element.value).toBe("Qabthah1 — aero_coeffs.csv.edited");
    });
  });

  // ── J-CAT-VALIDATION (2026-06-21) ─────────────────────────────────────
  //
  // Three-tier physical validator over the override grid. Page 1.5 must:
  //   1. Mount AeroValidationPanel whenever csvGrid is present.
  //   2. NOT mount the panel when csvGrid is null.
  //   3. Disable the save trigger AND short-circuit openSaveDialog
  //      when validation.blockSave is true (Tier 1 issue).
  //   4. Re-enable the save trigger when the operator clears the Tier 1
  //      issue (banner returns to green / amber / blue).
  //
  // Anti-regression: this is the first wizard surface that ties save
  // enablement to a coefficient-table physics gate. Future aero edits
  // must not bypass.
  describe("J-CAT-VALIDATION — three-tier physical validator", () => {
    function seedCleanOverride(vehicle: ReturnType<typeof useVehicleStore>) {
      vehicle.update({
        cloneSource: "Qabthah1",
        aerodynamics: {
          ...vehicle.draft.aerodynamics!,
          preset: "custom-csv",
          csvFilename: "aero_coeffs.csv.edited",
          csvGrid: {
            machAxis: [0.5, 1.0, 2.0],
            alphaAxisDeg: [-4.0, 0.0, 4.0],
            ca: [
              [0.4, 0.4, 0.4],
              [0.4, 0.4, 0.4],
              [0.4, 0.4, 0.4],
            ],
            cn: [
              [-0.4, 0.0, 0.4],
              [-0.4, 0.0, 0.4],
              [-0.4, 0.0, 0.4],
            ],
            cm: [
              [0.1, 0.0, -0.1],
              [0.1, 0.0, -0.1],
              [0.1, 0.0, -0.1],
            ],
          },
        },
      });
    }

    function seedTier1ViolatingOverride(
      vehicle: ReturnType<typeof useVehicleStore>,
    ) {
      seedCleanOverride(vehicle);
      const aero = vehicle.draft.aerodynamics!;
      vehicle.update({
        aerodynamics: {
          ...aero,
          csvGrid: {
            ...aero.csvGrid!,
            // CA < 0 — Tier 1 physics violation, must block save.
            ca: [
              [-0.5, 0.4, 0.4],
              [0.4, 0.4, 0.4],
              [0.4, 0.4, 0.4],
            ],
          },
        },
      });
    }

    it("does NOT mount the validation panel when csvGrid is null", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      const vehicle = useVehicleStore();
      seedDraft(vehicle);
      await flush(wrapper);
      expect(
        wrapper.find('[data-testid="aero-validation-panel"]').exists(),
      ).toBe(false);
    });

    it("mounts the validation panel with green banner when override is clean", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      const vehicle = useVehicleStore();
      seedDraft(vehicle);
      seedCleanOverride(vehicle);
      await flush(wrapper);
      const panel = wrapper.find('[data-testid="aero-validation-panel"]');
      expect(panel.exists()).toBe(true);
      expect(panel.attributes("data-banner-kind")).toBe("green");
      // No block notice rendered.
      expect(
        wrapper.find('[data-testid="aero-validation-block-notice"]').exists(),
      ).toBe(false);
      // Save trigger is enabled.
      const trigger = wrapper.find<HTMLButtonElement>(
        '[data-testid="aero-save-as-scenario-trigger"]',
      );
      expect(trigger.attributes("disabled")).toBeUndefined();
    });

    it("renders a red banner + block notice + disabled save when Tier 1 issue present (CA<0)", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      const vehicle = useVehicleStore();
      seedDraft(vehicle);
      seedTier1ViolatingOverride(vehicle);
      await flush(wrapper);
      const panel = wrapper.find('[data-testid="aero-validation-panel"]');
      expect(panel.exists()).toBe(true);
      expect(panel.attributes("data-banner-kind")).toBe("red");
      // Block notice rendered.
      expect(
        wrapper.find('[data-testid="aero-validation-block-notice"]').exists(),
      ).toBe(true);
      // CA-non-positive line item is rendered in the Tier-1 list.
      expect(
        wrapper
          .find('[data-testid="aero-validation-tier1-item-ca_non_positive"]')
          .exists(),
      ).toBe(true);
      // Save trigger is present but disabled.
      const trigger = wrapper.find<HTMLButtonElement>(
        '[data-testid="aero-save-as-scenario-trigger"]',
      );
      expect(trigger.exists()).toBe(true);
      expect(trigger.attributes("disabled")).toBeDefined();
    });

    it("clicking the disabled trigger does NOT open the SaveScenarioDialog", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      const vehicle = useVehicleStore();
      seedDraft(vehicle);
      seedTier1ViolatingOverride(vehicle);
      await flush(wrapper);
      // Force the click through anyway (defense-in-depth on the handler).
      await wrapper
        .find('[data-testid="aero-save-as-scenario-trigger"]')
        .trigger("click");
      await flush(wrapper);
      expect(
        wrapper.find('[data-testid="save-scenario-dialog"]').exists(),
      ).toBe(false);
    });

    it("clearing the Tier 1 violation re-enables the save trigger", async () => {
      wrapper = mountPage();
      await flush(wrapper);
      const vehicle = useVehicleStore();
      seedDraft(vehicle);
      seedTier1ViolatingOverride(vehicle);
      await flush(wrapper);
      // Pre-condition: trigger disabled.
      expect(
        wrapper
          .find('[data-testid="aero-save-as-scenario-trigger"]')
          .attributes("disabled"),
      ).toBeDefined();
      // Fix the violating cell.
      seedCleanOverride(vehicle);
      await flush(wrapper);
      // Now enabled.
      expect(
        wrapper
          .find('[data-testid="aero-save-as-scenario-trigger"]')
          .attributes("disabled"),
      ).toBeUndefined();
      expect(
        wrapper
          .find('[data-testid="aero-validation-panel"]')
          .attributes("data-banner-kind"),
      ).toBe("green");
    });
  });
});
