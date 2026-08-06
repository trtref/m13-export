// @vitest-environment jsdom
/**
 * J-TTS Phase 1 (2026-06-23) — Telemetry source banner tests.
 *
 * Verifies the `TelemetrySourceBanner` component renders the correct
 * colour + label per source state, and carries the a11y attributes
 * (role=status, aria-live=polite) so assistive tech announces source
 * changes to the operator.
 *
 * @req SR-TTS-001 Rule #36 Rule #13
 */
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import TelemetrySourceBanner from "@/components/gcs/TelemetrySourceBanner.vue";

describe("TelemetrySourceBanner", () => {
  it("renders hardware source with green styling + bridge identity", () => {
    const wrapper = mount(TelemetrySourceBanner, {
      props: { source: "hardware" },
    });
    expect(
      wrapper.find('[data-testid="telemetry-source-banner-hardware"]').exists(),
    ).toBe(true);
    expect(wrapper.text()).toContain("HARDWARE");
    expect(wrapper.text()).toContain("BOARD LINK · BRIDGE V2");
    expect(wrapper.classes().some((c) => c.includes("emerald"))).toBe(true);
  });

  it("renders sim source with blue styling + SIMULATOR — REPLAYABLE", () => {
    const wrapper = mount(TelemetrySourceBanner, {
      props: { source: "sim" },
    });
    expect(
      wrapper.find('[data-testid="telemetry-source-banner-sim"]').exists(),
    ).toBe(true);
    expect(wrapper.text()).toContain("SIM");
    expect(wrapper.text()).toContain("SIMULATOR");
    expect(wrapper.classes().some((c) => c.includes("sky"))).toBe(true);
  });

  it("renders idle source with neutral styling + NO TELEMETRY", () => {
    const wrapper = mount(TelemetrySourceBanner, {
      props: { source: "idle" },
    });
    expect(
      wrapper.find('[data-testid="telemetry-source-banner-idle"]').exists(),
    ).toBe(true);
    expect(wrapper.text()).toContain("NO TELEMETRY");
  });

  it("renders unattested legacy source as UNKNOWN, never hardware", () => {
    const wrapper = mount(TelemetrySourceBanner, {
      props: { source: "unknown" },
    });
    expect(wrapper.text()).toContain("UNKNOWN");
    expect(wrapper.text()).toContain("UNATTESTED SOURCE");
    expect(wrapper.text()).not.toContain("HARDWARE");
  });

  it("renders demo as non-flight synthetic evidence", () => {
    const wrapper = mount(TelemetrySourceBanner, {
      props: { source: "demo" },
    });
    expect(wrapper.text()).toContain("DEMO");
    expect(wrapper.text()).toContain("NOT FLIGHT EVIDENCE");
  });

  it("carries role=status + aria-live=polite for a11y", () => {
    const wrapper = mount(TelemetrySourceBanner, {
      props: { source: "hardware" },
    });
    expect(wrapper.attributes("role")).toBe("status");
    expect(wrapper.attributes("aria-live")).toBe("polite");
  });
});
