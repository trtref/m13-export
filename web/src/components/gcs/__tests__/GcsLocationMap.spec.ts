// @vitest-environment jsdom

import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => {
  const setInputAction = vi.fn();
  const destroyHandler = vi.fn();
  const addEntity = vi.fn((spec: Record<string, unknown>) => ({ ...spec }));
  const removeEntity = vi.fn();
  const pickEllipsoid = vi.fn();
  const flyToBoundingSphere = vi.fn();

  class Cartesian2 {
    constructor(
      readonly x: number,
      readonly y: number,
    ) {}
  }
  class Cartesian3 {
    constructor(
      readonly x: number,
      readonly y: number,
      readonly z: number,
    ) {}
    static fromDegrees = vi.fn(
      (lon: number, lat: number, alt = 0) => new Cartesian3(lon, lat, alt),
    );
  }
  class Cartographic {
    constructor(
      readonly latitude: number,
      readonly longitude: number,
      readonly height = 0,
    ) {}
    static fromCartesian = vi.fn();
  }
  class ScreenSpaceEventHandler {
    setInputAction = setInputAction;
    destroy = destroyHandler;
  }
  class Color {
    constructor(readonly css: string) {}
    static fromCssColorString = vi.fn((css: string) => new Color(css));
  }
  class BoundingSphere {
    constructor(
      readonly center: unknown,
      readonly radius: number,
    ) {}
  }
  class HeadingPitchRange {
    constructor(
      readonly heading: number,
      readonly pitch: number,
      readonly range: number,
    ) {}
  }

  const Cesium = {
    Cartesian2,
    Cartesian3,
    Cartographic,
    ScreenSpaceEventHandler,
    ScreenSpaceEventType: {
      LEFT_CLICK: 1,
      LEFT_DOWN: 2,
      MOUSE_MOVE: 3,
      LEFT_UP: 4,
    },
    Color,
    BoundingSphere,
    HeadingPitchRange,
    HeightReference: { CLAMP_TO_GROUND: "clamp" },
    Math: {
      toDegrees: (rad: number) => (rad * 180) / Math.PI,
      toRadians: (deg: number) => (deg * Math.PI) / 180,
    },
  };
  const viewer = {
    entities: { add: addEntity, remove: removeEntity },
    scene: {
      canvas: document.createElement("div"),
      globe: { ellipsoid: {} },
      pickPositionSupported: false,
      pickPosition: vi.fn(),
    },
    camera: { pickEllipsoid, flyToBoundingSphere },
  };

  return {
    Cesium,
    viewer,
    setInputAction,
    destroyHandler,
    addEntity,
    removeEntity,
    pickEllipsoid,
    flyToBoundingSphere,
  };
});

vi.mock("@/components/cesium/CesiumViewer.vue", async () => {
  const { defineComponent, h, onMounted } = await import("vue");
  return {
    default: defineComponent({
      name: "CesiumViewer",
      props: {
        anchor: { type: Object, default: null },
        height: { type: String, default: "500px" },
        cameraDistance: { type: Number, default: undefined },
        showTerrainStatus: { type: Boolean, default: true },
        showLoadError: { type: Boolean, default: true },
      },
      emits: ["ready", "error", "terrain-status"],
      setup(_props, { emit, expose }) {
        expose({ getCesium: () => harness.Cesium });
        onMounted(() => emit("ready", harness.viewer));
        return () => h("div", { "data-testid": "cesium-viewer-stub" });
      },
    }),
  };
});

import GcsLocationMap from "@/components/gcs/GcsLocationMap.vue";

function inputAction(eventType: number): (...args: any[]) => void {
  const call = harness.setInputAction.mock.calls.find(
    (args) => args[1] === eventType,
  );
  expect(call).toBeTruthy();
  return call![0];
}

beforeEach(() => {
  vi.clearAllMocks();
  harness.pickEllipsoid.mockReturnValue(new harness.Cesium.Cartesian3(1, 2, 0));
  harness.Cesium.Cartographic.fromCartesian.mockReturnValue(
    new harness.Cesium.Cartographic(0.25, 0.5, 0),
  );
});

describe("GcsLocationMap", () => {
  it("reactively redraws the editable launch pin and clamped geofence", async () => {
    const wrapper = mount(GcsLocationMap, {
      props: {
        mode: "launch",
        point: { lat: 15.36, lon: 44.19 },
        geofenceRadiusM: 5_000,
      },
    });
    await flushPromises();

    const initialEntities = harness.addEntity.mock.calls.map((call) => call[0]);
    expect(initialEntities).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ name: "Launch geofence" }),
        expect.objectContaining({ name: "Authored launch site" }),
      ]),
    );
    const fence = initialEntities.find(
      (entity) => entity.name === "Launch geofence",
    );
    expect(fence).toBeDefined();
    if (!fence) throw new Error("Launch geofence entity was not rendered");
    expect(fence.ellipse).toEqual(
      expect.objectContaining({
        semiMajorAxis: 5_000,
        heightReference: "clamp",
      }),
    );

    await wrapper.setProps({
      point: { lat: 16, lon: 45 },
      geofenceRadiusM: 8_000,
    });
    expect(harness.removeEntity).toHaveBeenCalled();
    const latestFence = harness.addEntity.mock.calls
      .map((call) => call[0])
      .filter((entity) => entity.name === "Launch geofence")
      .at(-1);
    expect(latestFence).toBeDefined();
    if (!latestFence) {
      throw new Error("Updated launch geofence entity was not rendered");
    }
    expect(latestFence.ellipse).toEqual(
      expect.objectContaining({ semiMajorAxis: 8_000 }),
    );
    expect(harness.Cesium.Cartesian3.fromDegrees).toHaveBeenCalledWith(
      45,
      16,
      0,
    );
  });

  it("emits bounded WGS84 coordinates for a click and ignores a camera drag", async () => {
    const wrapper = mount(GcsLocationMap, {
      props: { mode: "launch", point: { lat: 15, lon: 44 } },
    });
    await flushPromises();

    inputAction(harness.Cesium.ScreenSpaceEventType.LEFT_CLICK)({
      position: new harness.Cesium.Cartesian2(5, 5),
    });
    expect(wrapper.emitted("pick")?.[0]).toEqual([
      {
        lat: (0.25 * 180) / Math.PI,
        lon: (0.5 * 180) / Math.PI,
      },
    ]);

    inputAction(harness.Cesium.ScreenSpaceEventType.LEFT_DOWN)({
      position: new harness.Cesium.Cartesian2(0, 0),
    });
    inputAction(harness.Cesium.ScreenSpaceEventType.MOUSE_MOVE)({
      endPosition: new harness.Cesium.Cartesian2(20, 0),
    });
    inputAction(harness.Cesium.ScreenSpaceEventType.LEFT_UP)();
    inputAction(harness.Cesium.ScreenSpaceEventType.LEFT_CLICK)({
      position: new harness.Cesium.Cartesian2(20, 0),
    });
    expect(wrapper.emitted("pick")).toHaveLength(1);
  });

  it("keeps provenance markers distinct and exposes a visible failure state", async () => {
    const wrapper = mount(GcsLocationMap, {
      props: {
        mode: "recovery",
        point: null,
        recordedPoint: { lat: 15, lon: 44, source: "rdf" },
        telemetryCandidate: { lat: 15.01, lon: 44.01, source: "telemetry" },
      },
    });
    await flushPromises();

    const names = harness.addEntity.mock.calls.map((call) => call[0].name);
    expect(names).toContain("Recorded recovery fix");
    expect(names).toContain("Telemetry recovery candidate");
    expect(names).not.toContain("Recovery draft");
    expect(
      wrapper.find('[data-testid="gcs-location-legend-recorded"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="gcs-location-legend-telemetry"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="gcs-location-legend-draft"]').exists(),
    ).toBe(false);

    await wrapper.setProps({ telemetryCandidate: null });
    expect(
      wrapper.find('[data-testid="gcs-location-legend-recorded"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="gcs-location-legend-telemetry"]').exists(),
    ).toBe(false);

    const cesiumViewer = wrapper.findComponent({ name: "CesiumViewer" });
    expect(cesiumViewer.props("showTerrainStatus")).toBe(false);
    expect(cesiumViewer.props("showLoadError")).toBe(false);
    cesiumViewer.vm.$emit("error", "offline terrain failed");
    await wrapper.vm.$nextTick();
    expect(
      wrapper.get('[data-testid="gcs-location-map-error"]').text(),
    ).toContain("offline terrain failed");
  });

  it("surfaces terrain provenance away from the bottom instrumentation", async () => {
    const wrapper = mount(GcsLocationMap, {
      props: { mode: "launch", point: { lat: 15, lon: 44 } },
    });
    await flushPromises();

    wrapper.findComponent({ name: "CesiumViewer" }).vm.$emit("terrain-status", {
      state: "ellipsoid",
      source: null,
      reason: "not-installed",
      failures: [],
    });
    await wrapper.vm.$nextTick();

    const badge = wrapper.get('[data-testid="gcs-location-terrain-status"]');
    expect(badge.classes()).toContain("top-3");
    expect(badge.classes()).toContain("right-3");
    expect(badge.text()).toContain("Smooth globe");
  });
});
