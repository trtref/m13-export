// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import WindProfileChart from "@/components/environment/WindProfileChart.vue";

const labels = {
  title: "Wind profile",
  layersLabel: "4 layers",
  altitudeLabel: "altitude",
  speedLabel: "speed",
  headingLabel: "heading",
  fromLabel: "FROM",
  towardLabel: "TOWARD",
  calmLabel: "calm",
  chartAriaLabel: "Interactive wind profile",
  layerAriaLabels: ["Layer 1", "Layer 2", "Layer 3", "Layer 4"],
};

const layers = [
  { altitude_m: 5000, speed_mps: 12.5, heading_deg: 290 },
  { altitude_m: 0, speed_mps: 3, heading_deg: 270 },
  { altitude_m: 5000, speed_mps: 18, heading_deg: 450 },
  { altitude_m: 12000, speed_mps: 40, heading_deg: 45 },
];

describe("WindProfileChart", () => {
  it("plots every authored layer in altitude order while retaining original indices", () => {
    const wrapper = mount(WindProfileChart, {
      props: { layers, selectedIndex: 0, ...labels },
    });

    const plotted = wrapper.findAll("[data-layer-index]");
    expect(plotted).toHaveLength(4);
    expect(plotted.map((node) => node.attributes("data-layer-index"))).toEqual([
      "1",
      "0",
      "2",
      "3",
    ]);
    expect(plotted[1].attributes("data-plot-y")).toBe(
      plotted[2].attributes("data-plot-y"),
    );
  });

  it("reacts immediately to altitude, speed, heading and selected exact values", async () => {
    const wrapper = mount(WindProfileChart, {
      props: { layers, selectedIndex: 0, ...labels },
    });

    const before = wrapper.find('[data-layer-index="0"]');
    const beforeX = before.attributes("data-plot-x");
    const beforeY = before.attributes("data-plot-y");

    const changed = layers.map((layer) => ({ ...layer }));
    changed[0] = { altitude_m: 9000, speed_mps: 30.25, heading_deg: 450 };
    await wrapper.setProps({ layers: changed });

    const after = wrapper.find('[data-layer-index="0"]');
    expect(after.attributes("data-plot-x")).not.toBe(beforeX);
    expect(after.attributes("data-plot-y")).not.toBe(beforeY);
    expect(after.find("[data-arrow-heading]").attributes("data-arrow-heading")).toBe(
      "270",
    );
    expect(wrapper.get('[data-testid="wind-profile-selected-readout"]').text()).toContain(
      "9000",
    );
    expect(wrapper.get('[data-testid="wind-profile-selected-readout"]').text()).toContain(
      "30.25",
    );
    expect(wrapper.get('[data-testid="wind-profile-selected-readout"]').text()).toContain(
      "FROM 90° E→TOWARD 270° W",
    );
  });

  it("supports pointer and keyboard selection with exact accessible names", async () => {
    const wrapper = mount(WindProfileChart, {
      props: { layers, selectedIndex: 0, ...labels },
    });
    const layer = wrapper.get('[data-layer-index="2"]');

    expect(layer.attributes("role")).toBe("button");
    expect(layer.attributes("tabindex")).toBe("0");
    expect(layer.attributes("aria-label")).toContain(
      "5000 m; 18 m/s; FROM 90° E; TOWARD 270° W",
    );

    await layer.trigger("mouseenter");
    await layer.trigger("keydown", { key: "Enter" });
    await layer.trigger("keydown", { key: " " });
    expect(wrapper.emitted("select")).toEqual([[2], [2], [2]]);
  });

  it("renders single, zero-speed, non-finite and 64-layer inputs without invalid SVG", async () => {
    const wrapper = mount(WindProfileChart, {
      props: {
        layers: [{ altitude_m: 0, speed_mps: 0, heading_deg: Number.NaN }],
        selectedIndex: 0,
        ...labels,
        layersLabel: "1 layer",
        layerAriaLabels: ["Layer 1"],
      },
    });
    expect(wrapper.findAll("[data-layer-index]")).toHaveLength(1);
    expect(wrapper.html()).not.toMatch(/NaN|Infinity/);

    const many = Array.from({ length: 64 }, (_, index) => ({
      altitude_m: index % 2 === 0 ? 1000 : index * 900,
      speed_mps: index === 0 ? 0 : index * 2,
      heading_deg: index * 45,
    }));
    await wrapper.setProps({
      layers: many,
      layerAriaLabels: many.map((_, index) => `Layer ${index + 1}`),
    });
    expect(wrapper.findAll("[data-layer-index]")).toHaveLength(64);
    expect(wrapper.html()).not.toMatch(/NaN|Infinity/);
  });
});
