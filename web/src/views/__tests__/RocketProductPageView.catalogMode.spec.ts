// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import { freshGncDraft } from "@/types/gnc";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";
import { freshVehicleDraft } from "@/types/vehicle";

const pushMock = vi.fn();
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { rocketId: "agm88_lite" } }),
  useRouter: () => ({ push: pushMock }),
}));

vi.mock("@/components/RocketComposer.vue", () => ({
  default: {
    name: "RocketComposer",
    template: '<div data-testid="composer-stub" />',
  },
}));
vi.mock("@/components/library/Rocket3DHotspots.vue", () => ({
  default: { name: "Rocket3DHotspots", template: "<div />" },
}));
vi.mock("@/components/library/RocketHotspotDrawer.vue", () => ({
  default: { name: "RocketHotspotDrawer", template: "<div />" },
}));
vi.mock("@/components/library/GuidedTourControls.vue", () => ({
  default: { name: "GuidedTourControls", template: "<div />" },
}));
vi.mock("@/components/library/GuidedTourInfoCard.vue", () => ({
  default: { name: "GuidedTourInfoCard", template: "<div />" },
}));
vi.mock("@/composables/useRocketHotspots", () => ({
  useRocketHotspots: () => ({ hotspots: { value: [] } }),
}));
vi.mock("@/composables/useGuidedTour", () => ({
  useGuidedTour: () => ({
    isActive: { value: false },
    currentStop: { value: null },
    goTo: vi.fn(),
  }),
}));

vi.mock("@/api/rocketProduct", () => ({
  getDatasheetPdfUrl: vi.fn(() => "/api/rockets/agm88_lite/datasheet.pdf"),
  fetchProductCard: vi.fn(async () => ({
    id: "agm88_lite",
    display_name: "AGM-88 Lite",
    classification: "verified",
    family: "anti_radiation_missile",
    nation: "US",
    operator_class: "air_launch",
    summary: "test rocket",
    mission_capabilities: [],
    potential_targets: [],
    technical_specs: [],
  })),
}));

vi.mock("@/api/rockets", () => ({
  fetchRocketManifest: vi.fn(async () => [
    {
      id: "agm88_lite",
      name: "AGM-88 Lite",
      display_family: "tactical",
      family: "anti_radiation_missile",
      stages: 1,
      status: "verified",
    },
  ]),
  fetchRocketSpec: vi.fn(async () => ({ ref_length_m: 4.0 })),
}));

vi.mock("@/api/scenarios", () => ({
  createScenario: vi.fn(),
  createScenarioFromCatalog: vi.fn(),
  listScenarios: vi.fn(),
  getScenario: vi.fn(),
  updateScenario: vi.fn(),
  deleteScenario: vi.fn(),
  runScenario: vi.fn(),
  loadTemplate: vi.fn(),
}));

vi.mock("@/api/vehicles", () => ({
  forkVehicle: vi.fn(),
}));

import RocketProductPageView from "@/views/RocketProductPageView.vue";
import * as scenariosApi from "@/api/scenarios";
import * as vehiclesApi from "@/api/vehicles";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

const mockedCreateFromCatalog =
  scenariosApi.createScenarioFromCatalog as ReturnType<typeof vi.fn>;
const mockedForkVehicle = vehiclesApi.forkVehicle as ReturnType<typeof vi.fn>;

let wrapper: VueWrapper | null = null;

function makeScenario(kind: "catalog-reference" | "catalog-customized") {
  return {
    id: kind === "catalog-reference" ? "sc-ref" : "sc-custom",
    name: "AGM scenario",
    notes: "",
    createdAt: "2026-06-10T12:00:00Z",
    updatedAt: "2026-06-10T12:00:00Z",
    lastRunId: null,
    kind,
    sourceRocketId: "agm88_lite",
    locked: kind === "catalog-reference",
    catalogCompleteness: { ok: true, gaps: [] },
    vehicleDraft: {
      ...freshVehicleDraft(),
      source: "clone",
      cloneSource: "agm88_lite",
    },
    missionDraft: freshSimulationScenarioDraft(),
    gncDraft: freshGncDraft(),
    simDraft: null,
  };
}

async function mountReady() {
  wrapper = mount(RocketProductPageView);
  await wrapper.vm.$nextTick();
  await new Promise((resolve) => setTimeout(resolve, 0));
  await wrapper.vm.$nextTick();
}

beforeEach(() => {
  setActivePinia(createPinia());
  pushMock.mockReset();
  mockedCreateFromCatalog.mockReset();
  mockedForkVehicle.mockReset();
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("RocketProductPageView — J-CAT-SCEN.7 mode buttons", () => {
  it("Simulate catalog data consumes the backend from-catalog endpoint", async () => {
    mockedCreateFromCatalog.mockResolvedValue(
      makeScenario("catalog-reference"),
    );
    await mountReady();

    await wrapper!
      .find('[data-testid="rocket-product-simulate-catalog"]')
      .trigger("click");
    await wrapper!.vm.$nextTick();

    expect(mockedCreateFromCatalog).toHaveBeenCalledWith(
      "agm88_lite",
      "reference",
      "AGM-88 Lite",
    );
    expect(pushMock).toHaveBeenCalledWith({ name: "stage.vehicle.entry" });
  });

  it("returns to an active signed fork for this rocket instead of recreating catalog-reference mode", async () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "veh-signed-agm";
    vehicle.signedAt = "2026-07-05T00:00:00Z";
    vehicle.signedHash = "deadbeef";
    vehicle.draft.cloneSource = "agm88_lite";

    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "catalog-customized";
    scenario.currentScenarioMeta = {
      id: "sc-signed",
      name: "AGM signed fork",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-customized",
      sourceRocketId: null,
      sourceVehicleId: "veh-signed-agm",
      parentScenarioId: null,
      locked: false,
      catalogCompleteness: null,
    };

    await mountReady();
    await wrapper!
      .find('[data-testid="rocket-product-simulate-catalog"]')
      .trigger("click");
    await wrapper!.vm.$nextTick();

    expect(mockedCreateFromCatalog).not.toHaveBeenCalled();
    expect(scenario.currentScenarioMeta?.sourceVehicleId).toBe(
      "veh-signed-agm",
    );
    expect(scenario.currentScenarioMeta?.sourceRocketId).toBeNull();
    expect(pushMock).toHaveBeenCalledWith({ name: "stage.vehicle.entry" });
  });

  // J-CAT-SCEN.FORK-NO-DIFF — the product page no longer offers a
  // "Customize" entry.
  it("does not render a Customize button", async () => {
    await mountReady();
    expect(
      wrapper!.find('[data-testid="rocket-product-customize"]').exists(),
    ).toBe(false);
  });

  // J-CAT-FORK-COMMIT (2026-07-03) — the direct "Fork vehicle" button was
  // removed: it forked the VehicleRecord WITHOUT re-seeding the mission/GNC
  // drafts from the catalog (Rule #89 hazard). The only catalog entry is
  // the locked reference; fork happens from the wizard header, where
  // `useScenarioStore.saveVehicleVariant` re-seeds all three drafts.
  it("does not render a direct Fork vehicle button", async () => {
    await mountReady();
    expect(
      wrapper!.find('[data-testid="rocket-product-fork-vehicle"]').exists(),
    ).toBe(false);
    expect(mockedForkVehicle).not.toHaveBeenCalled();
  });
});
