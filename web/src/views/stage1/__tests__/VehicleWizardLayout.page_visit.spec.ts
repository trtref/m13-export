// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, shallowMount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

const route = vi.hoisted(() => ({
  meta: { title: "Identity", wizardSlug: "entry" },
  path: "/stage/vehicle/entry",
  fullPath: "/stage/vehicle/entry",
  name: "stage.vehicle.entry",
  params: {},
  query: {},
  hash: "",
}));

vi.mock("vue-router", () => ({
  useRoute: () => route,
}));

// The preview is irrelevant to page-visit authority and imports Cesium. Keep
// this mount focused on the layout lifecycle and its Pinia calls.
vi.mock("@/components/preview/CesiumVehiclePreview.vue", () => ({
  default: {
    name: "CesiumVehiclePreview",
    template: '<div data-testid="cesium-vehicle-preview-stub" />',
  },
}));

// The real composable starts an asynchronous WASM import during setup even
// when the draft has no design spec. This test only needs the two stability
// refs consumed by the layout; provide the complete inert handle so Vitest
// has no post-test dynamic-import rejection.
vi.mock("@/lib/wasm/useDesignFeedback", async () => {
  const { ref } = await import("vue");
  return {
    designFeedbackKey: Symbol("test.designFeedback"),
    useDesignFeedback: () => ({
      staticMarginFull: ref(null),
      staticMarginDry: ref(null),
      twRatioLiftoff: ref(null),
      twRatioBurnout: ref(null),
      ballistic: ref(null),
      trimLd: ref(null),
      launchAngleDeg: ref(45),
      isReady: ref(false),
      update: vi.fn(),
      clear: vi.fn(),
    }),
  };
});

import VehicleWizardLayout from "@/views/stage1/VehicleWizardLayout.vue";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.restoreAllMocks();
});

function enterM397CatalogReference(): void {
  const scenario = useScenarioStore();
  scenario.currentScenarioMode = "catalog-reference";
  scenario.currentScenarioMeta = {
    id: "sc-m397-reference",
    name: "M397 catalog reference",
    notes: "",
    createdAt: "2026-08-05T00:00:00Z",
    updatedAt: "2026-08-05T00:00:00Z",
    lastRunId: null,
    kind: "catalog-reference",
    sourceRocketId: "rocket_canard_warhead_mex397",
    sourceVehicleId: null,
    parentScenarioId: null,
    locked: true,
    catalogCompleteness: { ok: true, gaps: [] },
  };
}

async function mountAndFlush(): Promise<void> {
  wrapper = shallowMount(VehicleWizardLayout, {
    global: {
      stubs: {
        "router-link": { template: "<a><slot /></a>" },
      },
    },
  });
  await flushPromises();
  await wrapper.vm.$nextTick();
}

describe("VehicleWizardLayout — page-visit authority", () => {
  it.each([
    { label: "locked M397 catalog reference", locked: true },
    { label: "editable vehicle workspace", locked: false },
  ])("keeps create/visit behavior correct for $label", async ({ locked }) => {
    if (locked) enterM397CatalogReference();

    const vehicle = useVehicleStore();
    const ensureCreated = vi
      .spyOn(vehicle, "ensureCreated")
      .mockResolvedValue(undefined);
    const recordVisit = vi
      .spyOn(vehicle, "recordVisit")
      .mockResolvedValue(true);
    vi.spyOn(vehicle, "rehydrateServerRecord").mockResolvedValue(false);
    vi.spyOn(vehicle, "rehydrateCatalogPropulsion").mockResolvedValue(
      undefined,
    );

    await mountAndFlush();

    if (locked) {
      expect(ensureCreated).not.toHaveBeenCalled();
      expect(recordVisit).not.toHaveBeenCalled();
      expect(vehicle.lastError).toBeNull();
      expect(vehicle.serverState).not.toBe("error");
    } else {
      expect(ensureCreated).toHaveBeenCalled();
      expect(recordVisit).toHaveBeenCalledWith("entry");
    }
  });
});
