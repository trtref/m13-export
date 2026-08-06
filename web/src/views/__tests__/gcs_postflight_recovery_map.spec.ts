// @vitest-environment jsdom
/* eslint-disable vue/one-component-per-file */

import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { FlightDetail } from "@/api/gcs";

const harness = vi.hoisted(() => ({
  getFlight: vi.fn(),
  recordLastKnown: vi.fn(),
  push: vi.fn(),
  toasts: {
    warning: vi.fn(),
    success: vi.fn(),
    error: vi.fn(),
  },
}));

vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { flightId: "flight-geo" } }),
  useRouter: () => ({ push: harness.push }),
}));

vi.mock("@/api/gcs", () => ({
  getFlight: harness.getFlight,
  recordLastKnown: harness.recordLastKnown,
  blackboxUrl: vi.fn(() => "/blackbox"),
  trackKmlUrl: vi.fn(() => "/track.kml"),
}));

vi.mock("@/stores/useToastStore", () => ({
  useToastStore: () => harness.toasts,
}));

vi.mock("@/components/gcs/GcsLocationMap.vue", async () => {
  const { defineComponent, h } = await import("vue");
  return {
    default: defineComponent({
      name: "GcsLocationMap",
      props: {
        mode: { type: String, required: true },
        point: { type: Object, default: null },
        recordedPoint: { type: Object, default: null },
        telemetryCandidate: { type: Object, default: null },
        height: { type: String, default: "360px" },
      },
      emits: ["pick"],
      setup: () => () => h("div", { "data-testid": "recovery-map-stub" }),
    }),
  };
});

vi.mock("@/components/gcs/ReplayPlayer.vue", async () => {
  const { defineComponent, h } = await import("vue");
  return { default: defineComponent({ setup: () => () => h("div") }) };
});

vi.mock("@/components/gcs/TelemetrySourceBanner.vue", async () => {
  const { defineComponent, h } = await import("vue");
  return { default: defineComponent({ setup: () => () => h("div") }) };
});

import GcsPostFlightView from "@/views/GcsPostFlightView.vue";

function flightDetail(saved = true): FlightDetail {
  return {
    flightId: "flight-geo",
    rocketId: "rocket-a",
    missionName: "Recovery geometry",
    operationalMissionId: null,
    flightReleaseId: null,
    boardUid: null,
    operationalMissionHash: null,
    status: "recovering",
    phase: "landed",
    createdAt: "2026-07-17T00:00:00Z",
    armedAt: null,
    launchedAt: "2026-07-17T00:01:00Z",
    recoveredAt: null,
    sampleCount: 20,
    launchSite: { lat: 15.36, lon: 44.19, alt: 2_250 },
    geofenceRadiusM: 5_000,
    signedCertHash: null,
    lastKnownPosition: saved
      ? { lat: 15.37, lon: 44.2, alt: 2_480, source: "rdf" }
      : null,
    checklist: [],
    lastTelemetry: {
      t: 12,
      alt: 250,
      speed: 0,
      vz: 0,
      g: 1,
      q: 0,
      thrust: 0,
      pitch: 0,
      roll: 0,
      yaw: 0,
      lat: 15.38,
      lon: 44.21,
      phase: "landed",
      mock: false,
    },
    calLoadResult: null,
    riskAssessment: null,
    riskAcknowledgement: null,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  harness.getFlight.mockResolvedValue(flightDetail(true));
  harness.recordLastKnown.mockResolvedValue({ flightId: "flight-geo" });
});

describe("GCS post-flight recovery map", () => {
  it("hydrates the saved source, keeps recorded authoritative, and saves a map-picked draft", async () => {
    const wrapper = mount(GcsPostFlightView);
    await flushPromises();

    const map = wrapper.findComponent({ name: "GcsLocationMap" });
    expect(map.props("recordedPoint")).toEqual({
      lat: 15.37,
      lon: 44.2,
      alt: 2_480,
      source: "rdf",
    });
    expect(map.props("telemetryCandidate")).toEqual({
      lat: 15.38,
      lon: 44.21,
      alt: 2_500,
      source: "telemetry",
    });
    expect(map.props("point")).toBeNull();
    expect(
      (
        wrapper.get('[data-testid="postflight-recovery-source"]')
          .element as HTMLSelectElement
      ).value,
    ).toBe("rdf");

    map.vm.$emit("pick", { lat: 15.390001, lon: 44.220002 });
    await wrapper.vm.$nextTick();
    expect(map.props("point")).toEqual({
      lat: 15.390001,
      lon: 44.220002,
      alt: 2_480,
      source: "rdf",
    });

    await wrapper
      .get('[data-testid="postflight-recovery-save"]')
      .trigger("click");
    await flushPromises();
    expect(harness.recordLastKnown).toHaveBeenCalledWith("flight-geo", {
      lat: 15.390001,
      lon: 44.220002,
      alt: 2_480,
      source: "rdf",
    });
    expect(harness.getFlight).toHaveBeenCalledTimes(2);
  });

  it("labels the final telemetry fix as unrecorded and converts pad-relative altitude to HAE", async () => {
    harness.getFlight.mockResolvedValue(flightDetail(false));
    const wrapper = mount(GcsPostFlightView);
    await flushPromises();

    expect(
      wrapper.get('[data-testid="postflight-telemetry-candidate"]').text(),
    ).toContain("not recorded");
    expect(
      (
        wrapper.get('[data-testid="postflight-recovery-alt"]')
          .element as HTMLInputElement
      ).value,
    ).toBe("2500");
    const map = wrapper.findComponent({ name: "GcsLocationMap" });
    expect(map.props("point")).toBeNull();
    expect(map.props("recordedPoint")).toBeNull();
    expect(map.props("telemetryCandidate").alt).toBe(2_500);
  });

  it("blocks out-of-bounds recovery coordinates before the API call", async () => {
    const wrapper = mount(GcsPostFlightView);
    await flushPromises();

    const latInput = wrapper.get('[data-testid="postflight-recovery-lat"]');
    await latInput.setValue("91");
    const save = wrapper.get('[data-testid="postflight-recovery-save"]');
    expect((save.element as HTMLButtonElement).disabled).toBe(true);
    await save.trigger("click");
    expect(harness.recordLastKnown).not.toHaveBeenCalled();
  });
});
