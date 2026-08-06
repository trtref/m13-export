// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import type { Scenario } from "@/types/scenario";
import { freshGncDraft } from "@/types/gnc";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";
import { freshVehicleDraft } from "@/types/vehicle";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useToastStore } from "@/stores/useToastStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

const pushMock = vi.fn();
vi.mock("vue-router", () => ({
  useRouter: () => ({ push: pushMock }),
  RouterLink: { name: "RouterLink", template: "<a><slot /></a>" },
}));

vi.mock("@/i18n/useI18n", () => ({
  t: (key: string): string => key,
  locale: { value: "en" },
  isRtl: { value: false },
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
  fetchRocketSpec: vi.fn(async () => ({
    ref_length_m: 4.0,
    _v2: { envelope: { range_max_km: 100 } },
  })),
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

vi.mock("@/components/library/LibraryGrid.vue", () => ({
  default: {
    name: "LibraryGrid",
    props: ["compareMode", "compareSelectedIds"],
    emits: ["simulateCatalog", "viewDetails", "newVehicle", "compareToggle"],
    template: `
      <div data-testid="library-grid-stub">
        <button data-testid="grid-simulate" @click="$emit('simulateCatalog', 'agm88_lite')">Simulate catalog data</button>
        <button data-testid="grid-compare" @click="$emit('compareToggle', 'agm88_lite')">Compare</button>
        <span data-testid="grid-compare-mode">{{ compareMode ? 'on' : 'off' }}</span>
        <span data-testid="grid-compare-count">{{ compareSelectedIds.length }}</span>
      </div>
    `,
  },
}));

vi.mock("@/composables/useBodyScrollLock", () => ({
  useBodyScrollLock: vi.fn(),
}));

import RocketLibraryView from "@/views/RocketLibraryView.vue";
import * as scenariosApi from "@/api/scenarios";
import * as vehiclesApi from "@/api/vehicles";

const mockedCreateFromCatalog =
  scenariosApi.createScenarioFromCatalog as ReturnType<typeof vi.fn>;
const mockedForkVehicle = vehiclesApi.forkVehicle as ReturnType<typeof vi.fn>;

let wrapper: VueWrapper | null = null;

function makeScenario(overrides: Partial<Scenario> = {}): Scenario {
  return {
    id: "sc-cat",
    name: "AGM catalog reference",
    notes: "",
    createdAt: "2026-06-10T12:00:00Z",
    updatedAt: "2026-06-10T12:00:00Z",
    lastRunId: null,
    kind: "catalog-reference",
    sourceRocketId: "agm88_lite",
    locked: true,
    catalogCompleteness: {
      ok: false,
      gaps: ["recommended_gnc.status is partial"],
    },
    vehicleDraft: {
      ...freshVehicleDraft(),
      source: "clone",
      cloneSource: "agm88_lite",
      name: "AGM-88 Lite",
    },
    missionDraft: freshSimulationScenarioDraft(),
    gncDraft: freshGncDraft(),
    simDraft: null,
    ...overrides,
  };
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick();
  await new Promise((resolve) => setTimeout(resolve, 0));
  await w.vm.$nextTick();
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

describe("RocketLibraryView — J-CAT-SCEN.7 catalog mode gate", () => {
  it("Simulate catalog data calls backend and stores locked reference meta", async () => {
    mockedCreateFromCatalog.mockResolvedValue(makeScenario());
    wrapper = mount(RocketLibraryView);
    await flush(wrapper);

    await wrapper.find('[data-testid="grid-simulate"]').trigger("click");
    await flush(wrapper);

    expect(mockedCreateFromCatalog).toHaveBeenCalledWith(
      "agm88_lite",
      "reference",
      "AGM-88 Lite",
    );
    const scenario = useScenarioStore();
    expect(scenario.currentScenarioMode).toBe("catalog-reference");
    expect(scenario.currentScenarioMeta?.locked).toBe(true);
    expect(pushMock).toHaveBeenCalledWith({ name: "stage.vehicle.entry" });
  });

  it("returns to an active signed fork for the selected rocket instead of recreating catalog-reference mode", async () => {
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

    wrapper = mount(RocketLibraryView);
    await flush(wrapper);

    await wrapper.find('[data-testid="grid-simulate"]').trigger("click");
    await flush(wrapper);

    expect(mockedCreateFromCatalog).not.toHaveBeenCalled();
    expect(scenario.currentScenarioMeta?.sourceVehicleId).toBe(
      "veh-signed-agm",
    );
    expect(scenario.currentScenarioMeta?.sourceRocketId).toBeNull();
    expect(pushMock).toHaveBeenCalledWith({ name: "stage.vehicle.entry" });
  });

  // J-CAT-SCEN.FORK-NO-DIFF + J-CAT-FORK-COMMIT (2026-07-03) — the library
  // no longer wires a "Customize" action NOR a direct "Fork" card action:
  // the direct fork created a VehicleRecord WITHOUT re-seeding mission/GNC
  // drafts from the catalog (Rule #89 hazard). The single catalog entry is
  // the locked reference; fork happens from the wizard header via
  // `useScenarioStore.saveVehicleVariant` (catalog-committed re-seed).
  it("does not wire a direct fork action from the library card", async () => {
    wrapper = mount(RocketLibraryView);
    await flush(wrapper);

    expect(wrapper.find('[data-testid="grid-fork"]').exists()).toBe(false);
    expect(wrapper.html()).not.toContain("grid-fork");
    expect(mockedForkVehicle).not.toHaveBeenCalled();
  });

  it("backend errors surface to the toast store", async () => {
    mockedCreateFromCatalog.mockRejectedValue({
      response: {
        data: { detail: { reason: "rocket_not_found", id: "missing" } },
      },
    });
    wrapper = mount(RocketLibraryView);
    await flush(wrapper);

    await wrapper.find('[data-testid="grid-simulate"]').trigger("click");
    await flush(wrapper);

    const toast = useToastStore();
    expect(
      toast.toasts.some(
        (m) => m.kind === "error" && m.detail?.includes("rocket_not_found"),
      ),
    ).toBe(true);
    expect(pushMock).not.toHaveBeenCalled();
  });

  it("Compare enters selection mode, then opens the compare route with selected rockets", async () => {
    wrapper = mount(RocketLibraryView);
    await flush(wrapper);

    await wrapper.find('[data-testid="library-compare-link"]').trigger("click");
    await flush(wrapper);

    expect(wrapper.find('[data-testid="library-compare-tray"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="grid-compare-mode"]').text()).toBe("on");
    expect(pushMock).not.toHaveBeenCalled();

    await wrapper.find('[data-testid="grid-compare"]').trigger("click");
    await flush(wrapper);
    expect(wrapper.find('[data-testid="grid-compare-count"]').text()).toBe("1");

    await wrapper.find('[data-testid="library-compare-open"]').trigger("click");
    await flush(wrapper);

    expect(pushMock).toHaveBeenCalledWith({
      name: "compare.rockets",
      query: { rockets: "agm88_lite" },
    });
  });
});
