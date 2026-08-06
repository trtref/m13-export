// @vitest-environment jsdom

import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({
  push: vi.fn(),
  uploadRealFlight: vi.fn(),
  flight: {
    flights: [] as unknown[],
    lastError: null as string | null,
    refreshList: vi.fn(async () => undefined),
  },
  rockets: {
    rockets: [{ id: "rocket-a", display_name: "Rocket A" }],
    defaultRocketId: "rocket-a",
    ensureLoaded: vi.fn(async () => undefined),
  },
  toasts: {
    warning: vi.fn(),
    success: vi.fn(),
    error: vi.fn(),
  },
}));

vi.mock("vue-router", () => ({
  useRouter: () => ({ push: harness.push }),
}));

vi.mock("@/stores/useFlightStore", () => ({
  useFlightStore: () => harness.flight,
}));

vi.mock("@/stores/useRocketStore", () => ({
  useRocketStore: () => harness.rockets,
}));

vi.mock("@/stores/useToastStore", () => ({
  useToastStore: () => harness.toasts,
}));

vi.mock("@/api/gcs", () => ({
  uploadRealFlight: harness.uploadRealFlight,
}));

import GcsListView from "@/views/GcsListView.vue";

beforeEach(() => {
  vi.clearAllMocks();
  harness.uploadRealFlight.mockResolvedValue({
    flightId: "uploaded-flight",
    missionName: "Upload mission",
    uploadSamples: 42,
  });
});

describe("GCS operational-authority separation", () => {
  it("contains operational flight creation while retaining history and telemetry tools", async () => {
    const wrapper = mount(GcsListView, {
      global: { stubs: { Transition: false } },
    });
    await flushPromises();

    expect(wrapper.find('[data-testid="create-flight-range-editor"]').exists()).toBe(false);
    expect(wrapper.findComponent({ name: "GcsLocationMap" }).exists()).toBe(false);
    expect(wrapper.get('[data-testid="gcs-forward-contained"]').text()).toContain(
      "flight_execution_v2_contained",
    );
    expect(wrapper.find('[data-testid="create-flight-name"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="create-flight-release-id"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="create-flight-submit"]').exists()).toBe(false);
  });

  it("does not attach hidden range defaults to a recovered-flight upload", async () => {
    const wrapper = mount(GcsListView, {
      global: { stubs: { Transition: false } },
    });
    await flushPromises();
    const file = new File(["t,alt,speed\n0,0,0"], "Upload_mission.csv", {
      type: "text/csv",
    });
    const fileInput = wrapper.get('[data-testid="gcs-upload-file-input"]');
    Object.defineProperty(fileInput.element, "files", {
      configurable: true,
      value: [file],
    });
    await fileInput.trigger("change");
    await wrapper.get('[data-testid="gcs-upload-submit"]').trigger("click");
    await flushPromises();

    expect(harness.uploadRealFlight).toHaveBeenCalledWith({
      file,
      rocketId: "rocket-a",
      missionName: "Upload mission",
    });
  });
});
