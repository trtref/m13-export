// @vitest-environment jsdom

import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import CesiumVehicleEngineeringOverlay from "@/components/preview/CesiumVehicleEngineeringOverlay.vue";
import type { CpCgMarkers } from "@/composables/useCpCgMarkers";
import { useI18n } from "@/i18n/useI18n";

// @req SR-DSN-CPCG-MARKER-003
// @req SR-DSN-CPCG-MARKER-004

const EDGE_MARKERS: CpCgMarkers = {
  full: {
    cpWorldY_m: 0.98,
    cgWorldY_m: -0.96,
    cpFromNose_m: 0.02,
    cgFromNose_m: 1.96,
    staticMargin_cal: 4.75,
  },
  dry: {
    cpWorldY_m: 0.9,
    cgWorldY_m: -0.8,
    cpFromNose_m: 0.1,
    cgFromNose_m: 1.8,
    staticMargin_cal: 5.0,
  },
  worst: {
    cpWorldY_m: 0.98,
    cgWorldY_m: -0.96,
    cpFromNose_m: 0.02,
    cgFromNose_m: 1.96,
    staticMargin_cal: 4.75,
  },
  refLength_m: 2,
  bodyRadius_m: 0.08,
  classification: "over-stable",
  worstIsFull: true,
};

beforeEach(() => {
  localStorage.setItem("jihad.locale.v1", "en");
  useI18n().setLocale("en");
});

afterEach(() => useI18n().setLocale("en"));

describe("CesiumVehicleEngineeringOverlay populated state", () => {
  it("renders source-backed CP, CG, static margin, loading, and long classification", () => {
    const wrapper = mount(CesiumVehicleEngineeringOverlay, {
      props: { markers: EDGE_MARKERS },
    });

    expect(wrapper.get('[data-testid="cesium-cp-value"]').text()).toContain(
      "0.020 m",
    );
    expect(wrapper.get('[data-testid="cesium-cg-value"]').text()).toContain(
      "1.960 m",
    );
    expect(wrapper.get('[data-testid="cesium-sm-value"]').text()).toContain(
      "4.75 cal",
    );
    expect(wrapper.get('[data-testid="cesium-sm-label"]').text()).toContain(
      "Over-stable",
    );
    expect(wrapper.text()).toContain("wet");
  });

  it("keeps edge-near stations inside the reserved 11–89% model band", () => {
    const wrapper = mount(CesiumVehicleEngineeringOverlay, {
      props: { markers: EDGE_MARKERS },
    });

    expect(
      wrapper.get('[data-testid="cesium-cp-value"]').attributes("style"),
    ).toContain("top: 11.78%");
    expect(
      wrapper.get('[data-testid="cesium-cg-value"]').attributes("style"),
    ).toContain("top: 87.44%");
    expect(
      wrapper.get('[data-testid="cesium-sm-value"]').attributes("style"),
    ).toContain("top: 49.61%");
  });

  it("assigns every populated label to a responsive callout cell", () => {
    const wrapper = mount(CesiumVehicleEngineeringOverlay, {
      props: { markers: EDGE_MARKERS },
    });
    const callouts = wrapper.findAll(".cesium-callout");
    expect(callouts).toHaveLength(6);
    expect(wrapper.findAll(".cesium-callout--value")).toHaveLength(3);
    expect(wrapper.findAll(".cesium-callout--label")).toHaveLength(3);
  });

  it("pairs the technical acronyms with natural Arabic descriptions", () => {
    useI18n().setLocale("ar");
    const wrapper = mount(CesiumVehicleEngineeringOverlay, {
      props: { markers: EDGE_MARKERS },
    });

    expect(wrapper.get('[data-testid="cesium-cg-label"]').text()).toContain(
      "مركز الثقل",
    );
    expect(wrapper.get('[data-testid="cesium-cp-label"]').text()).toContain(
      "مركز الضغط",
    );
    expect(wrapper.get('[data-testid="cesium-sm-label"]').text()).toContain(
      "الهامش الساكن",
    );
    expect(wrapper.get('[data-testid="cesium-sm-label"]').text()).toContain(
      "مفرط الاستقرار",
    );
    expect(wrapper.get('[data-testid="cesium-cg-value"]').text()).toContain(
      "1.960 م",
    );
    expect(wrapper.get('[data-testid="cesium-sm-value"]').text()).toContain(
      "4.75 عيار",
    );
    expect(wrapper.get(".cesium-callout__descriptor").classes()).toContain(
      "font-display",
    );
  });

  it.each([
    ["unstable", "Unstable"],
    ["marginal", "Marginal"],
    ["ok", "Stable"],
    ["high", "Heavy"],
    ["over-stable", "Over-stable"],
    ["unknown", "Awaiting inputs"],
  ] as const)("renders the exhaustive %s stability mapping", (classification, label) => {
    const wrapper = mount(CesiumVehicleEngineeringOverlay, {
      props: {
        markers: { ...EDGE_MARKERS, classification },
      },
    });

    const badge = wrapper.get('[data-testid="cesium-sm-label"]');
    expect(badge.attributes("data-classification")).toBe(classification);
    expect(badge.text()).toContain(label);
  });
});
