// @vitest-environment jsdom

import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => {
  const fromDegrees = vi.fn((lon: number, lat: number, alt: number) => ({
    lon,
    lat,
    alt,
  }));
  const addEntity = vi.fn((spec: Record<string, unknown>) => ({ ...spec }));
  const removeEntity = vi.fn();
  const flyTo = vi.fn();
  const destroy = vi.fn();
  const sampleTerrainMostDetailed = vi.fn(
    async (_provider: unknown, positions: Array<{ height?: number }>) => {
      positions[0].height = 2250;
      return positions;
    },
  );
  const viewer = {
    scene: {
      backgroundColor: null as unknown,
      skyAtmosphere: { show: false },
      globe: { enableLighting: true },
    },
    entities: { add: addEntity, remove: removeEntity },
    camera: { flyTo },
    terrainProvider: { kind: "terrain" },
    destroy,
  };
  class Cartesian2 {
    constructor(
      readonly x: number,
      readonly y: number,
    ) {}
  }
  const Cesium = {
    Cartesian3: { fromDegrees },
    Cartographic: {
      fromDegrees: vi.fn((lon: number, lat: number) => ({ lon, lat })),
    },
    sampleTerrainMostDetailed,
    Cartesian2,
    Color: {
      fromCssColorString: vi.fn((value: string) => value),
    },
    Math: {
      toRadians: (degrees: number) => (degrees * Math.PI) / 180,
    },
    HeightReference: { CLAMP_TO_GROUND: "clamp-to-ground" },
  };
  return {
    fromDegrees,
    addEntity,
    removeEntity,
    flyTo,
    destroy,
    sampleTerrainMostDetailed,
    viewer,
    Cesium,
  };
});

vi.mock("@/components/cesium/CesiumViewer.vue", async () => {
  const { defineComponent, h, onMounted } = await import("vue");
  return {
    default: defineComponent({
      name: "CesiumViewer",
      emits: ["ready", "error", "terrain-status"],
      setup(_props, { emit, expose }) {
        expose({ getCesium: () => harness.Cesium });
        onMounted(() => {
          emit("terrain-status", {
            state: "terrain3d",
            source: "local-yemen",
            url: "/tiles/terrain/yemen",
            failures: [],
          });
          emit("ready", harness.viewer);
        });
        return () => h("div", { "data-testid": "cesium-viewer-stub" });
      },
    }),
  };
});

import GcsMapPane from "../GcsMapPane.vue";
import { useFlightStore } from "@/stores/useFlightStore";

function seedFlight(): void {
  const flight = useFlightStore();
  const frame = {
    t: 4.66,
    alt: 241,
    speed: 246.8,
    vz: 10,
    g: 10.66,
    q: 29_700,
    thrust: 80,
    pitch: -8,
    roll: 0,
    yaw: 0,
    lat: 15.3694,
    lon: 44.191,
    phase: "coast",
  };
  flight.detail = {
    flightId: "terrain-flight",
    rocketId: "Qabthah1",
    missionName: "terrain truth",
    status: "flying",
    phase: "coast",
    createdAt: "2026-07-11T00:00:00Z",
    armedAt: null,
    launchedAt: null,
    recoveredAt: null,
    sampleCount: 1,
    launchSite: { lat: 15.3694, lon: 44.191, alt: 2250 },
    geofenceRadiusM: 5000,
    signedCertHash: null,
    lastKnownPosition: null,
    checklist: [],
    lastTelemetry: frame,
    riskAssessment: null,
    riskAcknowledgement: null,
  } as unknown as typeof flight.detail;
  flight.telemetry = [frame];
}

beforeEach(() => {
  vi.clearAllMocks();
  setActivePinia(createPinia());
  seedFlight();
});

describe("GcsMapPane terrain integration", () => {
  it("uses the shared Viewer and maps pad-relative telemetry above SRTM", async () => {
    const wrapper = mount(GcsMapPane);
    await flushPromises();

    expect(wrapper.get('[data-testid="gcs-terrain-status"]').text()).toContain(
      "offline Yemen",
    );
    expect(harness.fromDegrees).toHaveBeenCalledWith(44.191, 15.3694, 2491);
    expect(wrapper.emitted("ready")).toHaveLength(1);

    const geofence = harness.addEntity.mock.calls
      .map(
        (call) =>
          call[0] as { name?: string; ellipse?: Record<string, unknown> },
      )
      .find((entity) => entity.name === "Geofence");
    expect(geofence?.ellipse?.heightReference).toBe("clamp-to-ground");

    wrapper.unmount();
    expect(harness.destroy).not.toHaveBeenCalled();
  });

  it("samples a terrain datum before drawing raw pad-relative telemetry", async () => {
    const flight = useFlightStore();
    flight.detail = null;

    mount(GcsMapPane);
    await flushPromises();
    await flushPromises();

    expect(harness.sampleTerrainMostDetailed).toHaveBeenCalledTimes(1);
    expect(harness.fromDegrees).toHaveBeenCalledWith(44.191, 15.3694, 2491);
  });
});
