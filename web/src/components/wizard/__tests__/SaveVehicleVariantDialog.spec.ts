// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import SaveVehicleVariantDialog from "@/components/wizard/SaveVehicleVariantDialog.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { freshVehicleDraft } from "@/types/vehicle";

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

import { createScenario as apiCreateScenario } from "@/api/scenarios";
import { forkVehicle as apiForkVehicle } from "@/api/vehicles";

const mockedCreateScenario = apiCreateScenario as ReturnType<typeof vi.fn>;
const mockedForkVehicle = apiForkVehicle as ReturnType<typeof vi.fn>;

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  mockedCreateScenario.mockReset();
  mockedForkVehicle.mockReset();
  localStorage.clear();
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.restoreAllMocks();
});

function mountDialog(open = true, defaultName = "AGM variant"): VueWrapper {
  return mount(SaveVehicleVariantDialog, {
    props: { open, defaultName },
  });
}

describe("SaveVehicleVariantDialog", () => {
  it("does not render when closed", () => {
    wrapper = mountDialog(false);
    expect(
      wrapper.find('[data-testid="save-vehicle-variant-dialog"]').exists(),
    ).toBe(false);
  });

  it("rejects a blank variant name without calling the backend", async () => {
    wrapper = mountDialog(true, "");
    await wrapper
      .find('[data-testid="save-vehicle-variant-form"]')
      .trigger("submit");

    expect(
      wrapper.find('[data-testid="save-vehicle-variant-error"]').text(),
    ).toContain("Variant name is required");
    expect(mockedForkVehicle).not.toHaveBeenCalled();
    expect(wrapper.emitted("saved")).toBeUndefined();
  });

  it("saves through the vehicle fork endpoint and emits the VehicleRecord id", async () => {
    const vehicle = useVehicleStore();
    vehicle.draft.name = "Live fin edit";
    vehicle.draft.source = "clone";
    vehicle.draft.cloneSource = "agm88_lite";

    mockedForkVehicle.mockResolvedValue({
      id: "veh-dialog",
      ownerActor: "alice",
      draft: {
        ...freshVehicleDraft(),
        name: "Dialog variant",
        source: "clone",
        cloneSource: "agm88_lite",
      },
      version: 1,
      parentVehicleId: null,
      variantOfRocketId: "agm88_lite",
      signedAt: null,
      signedBy: null,
      signedHash: null,
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    });

    wrapper = mountDialog(true, "Dialog variant");
    await wrapper
      .find('[data-testid="save-vehicle-variant-form"]')
      .trigger("submit");
    await flushPromises();

    expect(mockedForkVehicle).toHaveBeenCalledTimes(1);
    expect(mockedCreateScenario).not.toHaveBeenCalled();
    expect(wrapper.emitted("saved")).toEqual([["veh-dialog"]]);
  });

  it("shows the backend validation detail instead of the generic Axios status", async () => {
    const vehicle = useVehicleStore();
    vehicle.draft.name = "Live fin edit";
    vehicle.draft.source = "clone";
    vehicle.draft.cloneSource = "agm88_lite";

    mockedForkVehicle.mockRejectedValue(
      Object.assign(new Error("Request failed with status code 422"), {
        response: {
          data: {
            detail: [
              {
                loc: [],
                msg: "Value error, physics_lineage.kind='scratch' must have source='new' (operator did not clone a library rocket)",
                type: "value_error",
              },
            ],
          },
        },
      }),
    );

    wrapper = mountDialog(true, "Dialog variant");
    await wrapper
      .find('[data-testid="save-vehicle-variant-form"]')
      .trigger("submit");
    await flushPromises();

    const error = wrapper.find('[data-testid="save-vehicle-variant-error"]');
    expect(error.text()).toContain("physics_lineage.kind='scratch'");
    expect(error.text()).not.toContain("Request failed with status code 422");
    expect(wrapper.emitted("saved")).toBeUndefined();
  });

  it("cancel and close emit close without saving", async () => {
    wrapper = mountDialog(true);
    await wrapper
      .find('[data-testid="save-vehicle-variant-cancel"]')
      .trigger("click");
    await wrapper
      .find('[data-testid="save-vehicle-variant-close"]')
      .trigger("click");

    expect(wrapper.emitted("close")?.length).toBe(2);
    expect(mockedForkVehicle).not.toHaveBeenCalled();
  });
});
