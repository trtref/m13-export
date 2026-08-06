// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import TargetTypeVisualizer from "@/components/mission/TargetTypeVisualizer.vue";
import { useI18n } from "@/i18n/useI18n";
import type {
  AreaTargetSpec,
  MovingTargetSpec,
  StationaryTargetSpec,
  TargetType,
} from "@/types/simulationScenario";

const STATIONARY: StationaryTargetSpec = {
  type: "stationary",
  lat_deg: 15.4,
  lon_deg: 44.2,
  alt_m: 2250,
  facility: "bridge",
  radius_m: 37.5,
  cep_m: 8.25,
  tot_s: null,
};

const MOVING: MovingTargetSpec = {
  type: "moving",
  vehicle: "ship",
  initial_lat_deg: 14.9,
  initial_lon_deg: 42.9,
  initial_alt_m: 0,
  speed_mps: 18.4,
  heading_deg: 237,
  maneuverability_g: 1.5,
  maneuver_g: 0,
  maneuver_dir: "right",
  maneuver_kind: "constant",
  maneuver_freq_rad_s: 1,
};

const AREA: AreaTargetSpec = {
  type: "area",
  shape: "circle",
  geometry: [15.3, 44.1, 425],
};

const wrappers: VueWrapper[] = [];

function render(
  targetType: TargetType | null,
  target:
    | StationaryTargetSpec
    | MovingTargetSpec
    | AreaTargetSpec
    | null = null,
) {
  const wrapper = mount(TargetTypeVisualizer, {
    props: { targetType, target },
  });
  wrappers.push(wrapper);
  return wrapper;
}

beforeEach(() => {
  useI18n().setLocale("en");
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("TargetTypeVisualizer", () => {
  it.each([
    [null, "unselected"],
    ["stationary", "stationary"],
    ["moving", "moving"],
    ["area", "area"],
    ["none", "none"],
  ] as const)("renders the %s categorical scene", (targetType, scene) => {
    const wrapper = render(targetType);
    expect(
      wrapper
        .get("[data-testid='target-type-visualizer']")
        .attributes("data-scene"),
    ).toBe(scene);
    expect(wrapper.find(`[data-testid="target-scene-${scene}"]`).exists()).toBe(
      true,
    );
  });

  it("shows real stationary radius and CEP only for a matching authored target", () => {
    const authored = render("stationary", STATIONARY);
    expect(authored.get("[data-testid='stationary-radius-value']").text()).toBe(
      "37.5 m",
    );
    expect(authored.get("[data-testid='stationary-cep-value']").text()).toBe(
      "8.3 m",
    );
    expect(
      authored.get("[data-testid='target-visualizer-status']").text(),
    ).toBe("authored details");

    const preview = render("stationary");
    expect(
      preview.find("[data-testid='stationary-radius-value']").exists(),
    ).toBe(false);
    expect(preview.find("[data-testid='stationary-cep-value']").exists()).toBe(
      false,
    );
    expect(preview.text()).not.toContain("37.5");
  });

  it("shows non-default moving values and vehicle kind without fabricating missing values", () => {
    const authored = render("moving", MOVING);
    expect(authored.get("[data-testid='moving-vehicle-value']").text()).toBe(
      "Ship",
    );
    expect(authored.get("[data-testid='moving-speed-value']").text()).toBe(
      "18.4 m/s",
    );
    expect(authored.get("[data-testid='moving-heading-value']").text()).toBe(
      "237°",
    );

    const preview = render("moving");
    expect(preview.find("[data-testid='moving-speed-value']").exists()).toBe(
      false,
    );
    expect(preview.find("[data-testid='moving-heading-value']").exists()).toBe(
      false,
    );
    expect(preview.text()).not.toContain("18.4");
    expect(preview.text()).not.toContain("237°");
  });

  it("reflects authored area shape and radius, while absent details stay schematic", () => {
    const authored = render("area", AREA);
    expect(authored.get("[data-testid='area-shape-value']").text()).toBe(
      "Circle",
    );
    expect(authored.get("[data-testid='area-radius-value']").text()).toBe(
      "425 m",
    );

    const preview = render("area");
    expect(preview.get("[data-testid='area-shape-value']").text()).toBe(
      "Schematic footprint",
    );
    expect(preview.find("[data-testid='area-radius-value']").exists()).toBe(
      false,
    );
  });

  it("does not leak values from a mismatched stale target", () => {
    const wrapper = render("area", MOVING);
    expect(wrapper.get("[data-testid='target-visualizer-status']").text()).toBe(
      "type preview",
    );
    expect(wrapper.text()).not.toContain("18.4");
    expect(wrapper.text()).not.toContain("237°");
    expect(wrapper.text()).not.toContain("Ship");
  });

  it("plays and pauses the local moving preview, then cancels its frame on cleanup", async () => {
    const requestFrame = vi.fn(() => 41);
    const cancelFrame = vi.fn();
    vi.stubGlobal("requestAnimationFrame", requestFrame);
    vi.stubGlobal("cancelAnimationFrame", cancelFrame);
    const wrapper = render("moving", MOVING);
    const button = wrapper.get("[data-testid='target-preview-play']");

    await button.trigger("click");
    expect(button.attributes("aria-label")).toBe(
      "Pause moving-target type preview",
    );
    expect(requestFrame).toHaveBeenCalledTimes(1);
    await button.trigger("click");
    expect(button.attributes("aria-label")).toBe(
      "Play moving-target type preview",
    );
    expect(cancelFrame).toHaveBeenCalledWith(41);

    await button.trigger("click");
    wrapper.unmount();
    expect(cancelFrame).toHaveBeenCalledWith(41);
  });

  it("disables animated playback when reduced motion is requested", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({
        matches: true,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    const wrapper = render("moving", MOVING);
    await wrapper.vm.$nextTick();
    const button = wrapper.get("[data-testid='target-preview-play']");
    expect(button.attributes("disabled")).toBeDefined();
    expect(button.attributes("aria-label")).toContain("reduced-motion");
    expect(wrapper.find("[data-testid='moving-preview-marker']").exists()).toBe(
      true,
    );
  });

  it("keeps finite SVG output and exposes an exact localized screen-reader summary", () => {
    useI18n().setLocale("ar");
    const wrapper = render("moving", MOVING);
    const svg = wrapper.get("[data-testid='target-visualizer-svg']");
    const description = svg.get("desc").text();
    expect(svg.attributes("dir")).toBeUndefined();
    expect(description).toContain("18.4 m/s");
    expect(description).toContain("237°");
    expect(description).toContain("سفينة");
    expect(wrapper.html()).not.toMatch(/NaN|Infinity/);
  });
});
