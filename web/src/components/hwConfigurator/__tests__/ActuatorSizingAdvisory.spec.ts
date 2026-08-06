// @vitest-environment jsdom

import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

const {
  evaluateActuatorMatch,
  evaluateControlAuthority,
  updateDesignFeedback,
  clearDesignFeedback,
  vehicleDraft,
  designSpec,
} = vi.hoisted(() => ({
  evaluateActuatorMatch: vi.fn(),
  evaluateControlAuthority: vi.fn(),
  updateDesignFeedback: vi.fn(),
  clearDesignFeedback: vi.fn(),
  vehicleDraft: {
    family: "single_stage_tactical",
    aerodynamics: { caMultiplier: 1.18 },
    massProperties: { wet: { mass_kg: 84.5 } },
  },
  designSpec: { body: { length_m: 5.2, diameter_m: 0.28 } },
}));

vi.mock("@/lib/wasm/jihad-core", () => ({
  getJihadCore: vi.fn(async () => ({
    evaluate_actuator_match: evaluateActuatorMatch,
  })),
}));

vi.mock("@/stores/useVehicleStore", () => ({
  useVehicleStore: () => ({ draft: vehicleDraft }),
}));

vi.mock("@/lib/wasm/useDesignFeedback", () => ({
  useDesignFeedback: () => ({
    ballistic: { value: { max_q_pa: 42_500 } },
    update: updateDesignFeedback,
    clear: clearDesignFeedback,
  }),
}));

vi.mock("@/composers/draftToDesignSpec", () => ({
  vehicleDraftToDesignSpec: vi.fn(() => designSpec),
}));

vi.mock("@/composers/familyDesignProfile", () => ({
  getDefaultLaunchAngleDeg: vi.fn(() => 82),
}));

vi.mock("@/composers/controlAuthority", () => ({
  warmUpControlAuthority: vi.fn(async () => undefined),
  evaluateControlAuthorityForDraftSync: evaluateControlAuthority,
}));

import ActuatorSizingAdvisory from "@/components/hwConfigurator/ActuatorSizingAdvisory.vue";
import { ActuatorMatchVerdict } from "@/lib/wasm/types";
import type { HardwareComponentV2 } from "@/types/hardwareConfiguration";

function finActuator(
  overrides: Partial<HardwareComponentV2> = {},
): HardwareComponentV2 {
  return {
    id: "fin-actuator/precision-735",
    category: "fin-actuator",
    name: "Precision 735",
    manufacturer: "Fixture Dynamics",
    mass_g: 83,
    dimensions_mm: [41, 21, 39],
    stats: {
      torque_max_Nm: 7.35,
      rate_max_dps: 512,
      delta_max_deg: 27,
      model_order: 2,
      wn_rad_s: 68.4,
    },
    source_path: "data/components/fin-actuator/precision-735.yaml",
    physical_validation_level: "catalog_only",
    runtime_status: "available",
    unavailable_reason: null,
    ...overrides,
  };
}

describe("ActuatorSizingAdvisory", () => {
  beforeEach(() => {
    evaluateActuatorMatch.mockReset();
    evaluateControlAuthority.mockReset();
    updateDesignFeedback.mockReset();
    clearDesignFeedback.mockReset();
    evaluateControlAuthority.mockReturnValue({ hinge_moment_Nm: -2.75 });
  });

  it("dispatches complete non-default V2 facts to WASM and renders its verdict", async () => {
    evaluateActuatorMatch.mockReturnValue({
      required_torque_Nm: 3.698,
      required_rate_dps: 521.12,
      required_bandwidth_hz: 19.55,
      actuator_bandwidth_hz: 10.886,
      // C++ defines margin as capability / requirement - 1.0.
      torque_margin: 0.987,
      rate_margin: -0.0175,
      bandwidth_margin: -0.4432,
      // Real Embind enum fields are handles with a numeric `.value`, not the
      // numeric TypeScript enum used by handwritten mocks.
      torque_verdict: { value: ActuatorMatchVerdict.Pass },
      rate_verdict: { value: ActuatorMatchVerdict.Warn },
      bandwidth_verdict: { value: ActuatorMatchVerdict.Fail },
      overall_verdict: { value: ActuatorMatchVerdict.Warn },
      torque_undersized: false,
      rate_undersized: false,
      bandwidth_undersized: true,
    });

    const wrapper = mount(ActuatorSizingAdvisory, {
      props: {
        component: finActuator(),
        hingeMomentNm: 2.15,
        instanceId: "fin-servo-starboard-2",
        catalogSnapshotSha256:
          "8f0d7132acee7139fd30f497099372375f8a2cafb7c03ca7d97bd35cc384de41",
      },
    });
    await flushPromises();

    expect(evaluateActuatorMatch).toHaveBeenCalledTimes(1);
    expect(evaluateActuatorMatch).toHaveBeenCalledWith(
      {
        torque_max_Nm: 7.35,
        rate_max_dps: 512,
        delta_max_deg: 27,
        model_order: 2,
        tau_servo_s: 0,
        wn_rad_s: 68.4,
        id: "fin-actuator/precision-735",
      },
      {
        hinge_moment_Nm: 2.15,
        control_bandwidth_hz: 0,
        torque_safety_factor: 0,
        bandwidth_ratio: 0,
      },
    );
    expect(wrapper.get('[data-testid="actuator-sizing-verdict"]').text()).toBe(
      "Warn",
    );
    expect(
      wrapper.get('[data-testid="actuator-sizing-result"]').text(),
    ).toContain("7.35 N·m");
    expect(
      wrapper.get('[data-testid="actuator-sizing-result"]').text(),
    ).toContain("headroom +98.7%");
    expect(
      wrapper.get('[data-testid="actuator-sizing-result"]').text(),
    ).toContain("headroom -1.8%");
    expect(
      wrapper.get('[data-testid="actuator-sizing-result"]').text(),
    ).not.toContain("×");
    expect(
      wrapper.get('[data-testid="actuator-sizing-provenance"]').text(),
    ).toContain("data/components/fin-actuator/precision-735.yaml");
    expect(
      wrapper.get('[data-testid="estimate-badge"]').attributes("title"),
    ).toContain("±25%");
  });

  it("shows unavailable missing facts and never dispatches the engine", async () => {
    const wrapper = mount(ActuatorSizingAdvisory, {
      props: {
        component: finActuator({
          stats: {
            rated_torque_Ncm: 735,
            rate_dps: 512,
            deflection_deg: 27,
          },
        }),
        hingeMomentNm: 2.15,
        instanceId: "fin-servo-port-1",
        catalogSnapshotSha256: "catalog-fixture-with-incomplete-servo-facts",
      },
    });
    await flushPromises();

    expect(evaluateActuatorMatch).not.toHaveBeenCalled();
    const unavailable = wrapper.get(
      '[data-testid="actuator-sizing-unavailable"]',
    );
    expect(unavailable.text()).toContain("Sizing unavailable");
    expect(unavailable.text()).toContain("torque_max_Nm · missing");
    expect(unavailable.text()).toContain("rate_max_dps · missing");
    expect(unavailable.text()).toContain("model_order · missing");
    expect(
      wrapper.find('[data-testid="actuator-sizing-result"]').exists(),
    ).toBe(false);
  });

  it("derives max-Q demand from the bound vehicle when Stage 6 omits an override", async () => {
    evaluateActuatorMatch.mockReturnValue({
      required_torque_Nm: 4.125,
      required_rate_dps: 110,
      required_bandwidth_hz: 25,
      actuator_bandwidth_hz: 10.886,
      torque_margin: 0.78,
      rate_margin: 3.65,
      bandwidth_margin: -0.56,
      torque_verdict: ActuatorMatchVerdict.Pass,
      rate_verdict: ActuatorMatchVerdict.Pass,
      bandwidth_verdict: ActuatorMatchVerdict.Fail,
      overall_verdict: ActuatorMatchVerdict.Warn,
      torque_undersized: false,
      rate_undersized: false,
      bandwidth_undersized: true,
    });

    const wrapper = mount(ActuatorSizingAdvisory, {
      props: {
        component: finActuator(),
        upstreamMatches: true,
        instanceId: "fin-servo-derived-demand",
        catalogSnapshotSha256: "catalog-derived-demand",
      },
    });
    await flushPromises();

    expect(updateDesignFeedback).toHaveBeenCalledWith(designSpec, 82, 1.18);
    expect(evaluateControlAuthority).toHaveBeenCalledWith(
      vehicleDraft,
      42_500,
      { mass_kg_override: 84.5 },
    );
    expect(evaluateActuatorMatch).toHaveBeenCalledWith(
      expect.objectContaining({ id: "fin-actuator/precision-735" }),
      {
        hinge_moment_Nm: 2.75,
        control_bandwidth_hz: 0,
        torque_safety_factor: 0,
        bandwidth_ratio: 0,
      },
    );
    expect(
      wrapper.get('[data-testid="actuator-sizing-provenance"]').text(),
    ).toContain("2.75 N·m");
    expect(
      wrapper.get('[data-testid="actuator-sizing-provenance"]').text(),
    ).toContain("canonical C++ defaults");
  });
});
