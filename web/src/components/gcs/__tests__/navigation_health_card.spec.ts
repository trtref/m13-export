// @vitest-environment jsdom
// @req SR-BRIDGE-TELEM-006
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import type { TelemetryFrame } from "@/api/gcs";
import NavigationHealthCard from "@/components/gcs/NavigationHealthCard.vue";

describe("NavigationHealthCard", () => {
  it("surfaces failed board navigation and its physical provenance", () => {
    const frame = {
      source: "hardware",
      mock: false,
      nav_health: "failed",
      nav_state_valid: false,
      nav_failure_reason: "invalid_gps_measurement",
      nav_reset_count: 3,
      nav_failed_ticks: 27,
      bridge_schema_version: 3,
      board_sample_time_us: 1_250_000,
      phase: "safe_mode",
      phase_start_time_s: 1.2,
      phase_epoch: 4,
      phase_transition_reason: "navigation_failure",
      phase_transition_reason_code: 21,
      burnout_evidence: "scheduled_time_and_acceleration",
      burnout_evidence_code: 2,
      burnout_accel_body_x_m_s2: 4.9,
      burnout_threshold_m_s2: 9.80665,
    } as TelemetryFrame;
    const wrapper = mount(NavigationHealthCard, { props: { frame } });

    expect(wrapper.attributes("role")).toBe("alert");
    expect(wrapper.text()).toContain("failed");
    expect(wrapper.get('[data-testid="navigation-state-valid"]').text()).toBe(
      "INVALID",
    );
    expect(
      wrapper.get('[data-testid="navigation-failure-reason"]').text(),
    ).toContain("invalid gps measurement");
    expect(
      wrapper.get('[data-testid="navigation-health-source"]').text(),
    ).toContain("BOARD NAV · BRIDGE V3");
    expect(wrapper.text()).toContain("27");
    expect(wrapper.text()).toContain("1.250 s");
    expect(wrapper.get('[data-testid="phase-epoch"]').text()).toContain(
      "safe_mode / 4",
    );
    expect(
      wrapper.get('[data-testid="phase-transition-reason"]').text(),
    ).toContain("navigation failure");
    expect(wrapper.get('[data-testid="burnout-evidence"]').text()).toContain(
      "scheduled time and acceleration",
    );
    expect(wrapper.get('[data-testid="burnout-acceleration"]').text()).toContain(
      "4.90 / 9.81",
    );
  });

  it("does not fabricate diagnostics when the frame lacks them", () => {
    const wrapper = mount(NavigationHealthCard, {
      props: { frame: { source: "sim", mock: true } as TelemetryFrame },
    });
    expect(wrapper.attributes("role")).toBe("status");
    expect(wrapper.text()).toContain("unavailable");
    expect(wrapper.text()).toContain("SIM NAV");
  });

  it("distinguishes expected uninitialized state from a latched failure", () => {
    const wrapper = mount(NavigationHealthCard, {
      props: {
        frame: {
          source: "hardware",
          nav_health: "uninitialized",
          nav_state_valid: false,
          nav_failure_reason: "none",
          phase: "preflight",
        } as TelemetryFrame,
      },
    });
    expect(wrapper.attributes("role")).toBe("status");
    expect(wrapper.text()).toContain("uninitialized");
    expect(wrapper.get('[data-testid="navigation-state-valid"]').text()).toBe(
      "INVALID",
    );
  });
});
