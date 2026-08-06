// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Unit coverage for the Propulsion Composer thrust-curve graph. The chart
// must be driven by the catalog CSV point set, not by hand-authored SVG or
// summary-only placeholder values.
//
// @req SR-UX-PROP-COMPOSER-001 SR-DSN-CATALOG-PROP-001
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import ThrustCurveChart from "@/components/wizard/ThrustCurveChart.vue";
import { parseThrustCurve } from "@/composers/loadCatalogPropulsion";

const CURVE_CSV = `Time [second],Thrust [N],mdot [kg/s]
0.0,0,0
0.5,1000,0.5
1.0,750,0.35
1.5,250,0.1
2.0,0,0`;

describe("ThrustCurveChart", () => {
  it("renders an SVG path from the complete thrust-curve point set", () => {
    const curve = parseThrustCurve(CURVE_CSV);
    const wrapper = mount(ThrustCurveChart, {
      props: {
        curve,
        sourceRef: "Qabthah1/thrust_curve.csv",
        stageName: "Booster",
      },
    });

    expect(wrapper.find('[data-testid="thrust-curve-chart"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="thrust-curve-source"]').text()).toBe(
      "Qabthah1/thrust_curve.csv",
    );
    expect(
      wrapper.find('[data-testid="thrust-curve-sample-count"]').text(),
    ).toContain("5");

    const path = wrapper.find('[data-testid="thrust-curve-path"]');
    expect(path.exists()).toBe(true);
    expect(path.attributes("d")).toMatch(/^M /);
    expect(path.attributes("d")).toContain(" L ");
    expect(
      wrapper.find('[data-testid="thrust-curve-svg"]').classes(),
    ).toContain("h-56");
    expect(
      wrapper.find('[data-testid="thrust-curve-svg"]').classes(),
    ).toContain("sm:h-64");
    expect(wrapper.find('[data-testid="thrust-curve-peak"]').exists()).toBe(
      true,
    );
    expect(wrapper.text()).toContain("1000.0 N");
    expect(wrapper.text()).toContain("2.00 s");
  });

  it("shows a loading state before the CSV points arrive", () => {
    const wrapper = mount(ThrustCurveChart, {
      props: {
        curve: null,
        loading: true,
        sourceRef: "Qabthah1/thrust_curve.csv",
      },
    });

    expect(wrapper.find('[data-testid="thrust-curve-loading"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="thrust-curve-svg"]').exists()).toBe(
      false,
    );
  });

  it("shows a visible error when the catalog CSV cannot be loaded", () => {
    const wrapper = mount(ThrustCurveChart, {
      props: {
        curve: null,
        error: "Could not load this stage thrust curve.",
        sourceRef: "missing/thrust_curve.csv",
      },
    });

    expect(wrapper.find('[data-testid="thrust-curve-error"]').text()).toContain(
      "Could not load",
    );
    expect(wrapper.find('[data-testid="thrust-curve-svg"]').exists()).toBe(
      false,
    );
  });
});
