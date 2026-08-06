// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import type { AeroStatus } from "@/api/rockets";
import AerodynamicReferenceDimensionsCard from "@/views/stage1/AerodynamicReferenceDimensionsCard.vue";

let wrapper: VueWrapper | null = null;

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

function rajStatus(source: "catalog" | "default" = "catalog"): AeroStatus {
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
    reference_diameter_m: source === "catalog" ? 0.1 : 0.397,
    reference_diameter_source: source,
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

describe("AerodynamicReferenceDimensionsCard", () => {
  it("shows physical geometry and Raj D_body as distinct first-class values", () => {
    wrapper = mount(AerodynamicReferenceDimensionsCard, {
      props: { status: rajStatus(), editable: false, stageIndex: 1 },
    });

    expect(
      wrapper.get('[data-testid="aero-geometry-diameter-value"]').text(),
    ).toBe("0.397");
    expect(
      wrapper.get('[data-testid="aero-reference-diameter-value"]').text(),
    ).toBe("0.100");
    expect(
      wrapper.get('[data-testid="aero-reference-diameter-source"]').text(),
    ).toMatch(/catalog/i);
    expect(
      wrapper
        .find('[data-testid="aero-reference-dimensions-distinct"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper.get('[data-testid="aero-reference-equation-cue"]').text(),
    ).toContain("q̂ = q·D/(2V)");
    expect(
      wrapper
        .get('[data-testid="aero-reference-diameter-value-row"]')
        .find('[data-testid="aero-reference-diameter-source"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper.get('[data-testid="aero-reference-relation-marker"]').classes(),
    ).not.toContain("hidden");
  });

  it.each([
    ["catalog", rajStatus("catalog"), null, /catalog/i],
    ["default", rajStatus("default"), null, /default/i],
    ["custom", rajStatus("catalog"), 0.125, /custom/i],
  ] as const)(
    "shows %s provenance inline with D_body",
    (_, status, override, expected) => {
      wrapper = mount(AerodynamicReferenceDimensionsCard, {
        props: {
          status,
          referenceDiameterOverride: override,
          editable: false,
        },
      });
      expect(
        wrapper.get('[data-testid="aero-reference-diameter-source"]').text(),
      ).toMatch(expected);
    },
  );

  it("keeps the same semantic card read-only when locked", () => {
    wrapper = mount(AerodynamicReferenceDimensionsCard, {
      props: { status: rajStatus(), editable: false },
    });

    expect(
      wrapper.find('[data-testid="aero-reference-dimensions-card"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="aero-reference-diameter-value"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="aero-reference-diameter-input"]').exists(),
    ).toBe(false);
  });

  it("keeps the same semantic card editable and emits the per-stage override", async () => {
    wrapper = mount(AerodynamicReferenceDimensionsCard, {
      props: { status: rajStatus(), editable: true, stageIndex: 1 },
    });

    expect(
      wrapper.find('[data-testid="aero-reference-dimensions-card"]').exists(),
    ).toBe(true);
    const input = wrapper.get<HTMLInputElement>(
      '[data-testid="aero-reference-diameter-input"]',
    );
    expect(input.element.value).toBe("0.1");
    await input.setValue("0.125");
    expect(wrapper.emitted("update-reference-diameter")).toEqual([[0.125]]);

    const areaInput = wrapper.get<HTMLInputElement>(
      '[data-testid="aero-reference-area-input"]',
    );
    expect(areaInput.element.value).toBe("0.1");
    expect(
      wrapper.get('[data-testid="aero-reference-area-source"]').text(),
    ).toMatch(/catalog/i);
    await areaInput.setValue("0.123786");
    expect(wrapper.emitted("update-reference-area")).toEqual([[0.123786]]);
  });

  it("can remove a custom area and return authority to the inherited value", async () => {
    wrapper = mount(AerodynamicReferenceDimensionsCard, {
      props: {
        status: rajStatus(),
        editable: true,
        stageIndex: 1,
        referenceAreaOverride: 0.123786,
      },
    });

    expect(
      wrapper.get('[data-testid="aero-reference-area-source"]').text(),
    ).toMatch(/custom/i);
    await wrapper.get('[data-testid="aero-reference-area-reset"]').trigger("click");
    expect(wrapper.emitted("update-reference-area")).toEqual([[null]]);
  });

  it("renders loading and failure states without inventing a catalog value", async () => {
    wrapper = mount(AerodynamicReferenceDimensionsCard, {
      props: {
        status: null,
        catalogExpected: true,
        loading: true,
        fallbackGeometryDiameter: 0.397,
      },
    });
    expect(
      wrapper
        .find('[data-testid="aero-reference-dimensions-loading"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="aero-reference-diameter-value"]').exists(),
    ).toBe(false);

    await wrapper.setProps({ loading: false, error: "catalog unavailable" });
    expect(
      wrapper.find('[data-testid="aero-reference-dimensions-error"]').exists(),
    ).toBe(true);
  });
});
