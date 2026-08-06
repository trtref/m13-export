// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 7 -- PreviewMap renderer contract.

import { flushPromises, mount } from "@vue/test-utils";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";

import PreviewMap from "@/components/preview/PreviewMap.vue";
import { CachedTrajectorySource } from "@/lib/preview/cachedTrajectorySource";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/PreviewMap.vue"),
  "utf-8",
);

const cesiumHarness = vi.hoisted(() => {
  class Cartesian2 {
    constructor(
      readonly x: number,
      readonly y: number,
    ) {}
  }

  class ConstantProperty {
    constructor(readonly value: number) {}
  }

  class PolylineDashMaterialProperty {
    constructor(readonly options: Record<string, unknown>) {}
  }

  const added: Array<Record<string, unknown>> = [];
  const removed: unknown[] = [];
  const viewer = {
    entities: {
      add: vi.fn((entity: Record<string, unknown>) => {
        added.push(entity);
        return entity;
      }),
      remove: vi.fn((entity: unknown) => {
        removed.push(entity);
        return true;
      }),
    },
  };

  return {
    added,
    removed,
    viewer,
    Cesium: {
      Cartesian2,
      ConstantProperty,
      PolylineDashMaterialProperty,
      Cartesian3: {
        fromDegrees: vi.fn((lon: number, lat: number, alt: number) => ({
          lon,
          lat,
          alt,
        })),
        fromDegreesArray: vi.fn((values: number[]) => values),
      },
      Color: {
        fromCssColorString: vi.fn((css: string) => ({ css })),
      },
      LabelStyle: {
        FILL: "fill",
      },
      HeightReference: {
        CLAMP_TO_GROUND: "clamp-to-ground",
      },
    },
    reset() {
      added.length = 0;
      removed.length = 0;
      viewer.entities.add.mockClear();
      viewer.entities.remove.mockClear();
      this.Cesium.Cartesian3.fromDegrees.mockClear();
      this.Cesium.Color.fromCssColorString.mockClear();
    },
  };
});

vi.mock("@/components/cesium/CesiumViewer.vue", async () => {
  const { defineComponent, h, onMounted } = await import("vue");
  return {
    default: defineComponent({
      name: "CesiumViewer",
      props: {
        anchor: {
          type: Object,
          default: null,
        },
        height: {
          type: String,
          default: "420px",
        },
      },
      emits: ["ready"],
      setup(props, { emit, expose }) {
        expose({
          getCesium: () => cesiumHarness.Cesium,
        });
        onMounted(() => emit("ready", cesiumHarness.viewer));
        return () =>
          h("div", {
            "data-testid": "mock-cesium-viewer",
            "data-anchor": props.anchor
              ? `${(props.anchor as { lat: number }).lat},${(props.anchor as { lon: number }).lon}`
              : "none",
            style: { height: props.height },
          });
      },
    }),
  };
});

function sample(overrides: Partial<TelemetrySample>): TelemetrySample {
  return {
    t: 0,
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 28.6,
    lon: -80.6,
    phase: "preflight",
    ...overrides,
  };
}

function dataset(samples: TelemetrySample[]): TelemetryDataset {
  return {
    samples,
    gncTrace: null,
    meta: {
      durationSec: 2,
      apogee_m: 320,
      apogeeIndex: 2,
      max_q_pa: 500,
      maxQIndex: 1,
      maxG: 1,
      reliable: true,
      unreliableReason: null,
      flight_time_s: 2,
      dtHistorySec: 1,
      impactEvent: {
        kind: "ground_impact",
        t_s: 2,
        altitude_m: 0,
        reason: null,
      },
      minAltitudeM: 0,
      missDistanceM: null,
      missVerticalM: null,
      missMetricKind: null,
      missIntercepted: null,
      missHit: null,
      missPhysicalHit: null,
      missTofMet: null,
      terminalVelocityMps: null,
      terminalVelocityMet: null,
      launchSite: { lat: 28.6, lon: -80.6, alt: 5 },
      impactSite: { lat: 28.62, lon: -80.58, alt: 0 },
      stageEventIndices: [],
    } as TelemetryDataset["meta"],
  };
}

function geoDataset(): TelemetryDataset {
  return dataset([
    sample({ t: 0, lat: 28.6, lon: -80.6, alt: 5 }),
    sample({ t: 1, lat: 28.61, lon: -80.59, alt: 180, phase: "boost" }),
    sample({ t: 2, lat: 28.62, lon: -80.58, alt: 0, phase: "coast" }),
  ]);
}

function nedDataset(): TelemetryDataset {
  return dataset([
    sample({ t: 0, lat: 0, lon: 0, alt: 5, north_m: 0, east_m: 0 }),
    sample({
      t: 1,
      lat: 0,
      lon: 0,
      alt: 180,
      north_m: 100,
      east_m: 50,
      phase: "boost",
    }),
    sample({
      t: 2,
      lat: 0,
      lon: 0,
      alt: 0,
      north_m: 200,
      east_m: 100,
      phase: "coast",
    }),
  ]);
}

beforeEach(() => {
  cesiumHarness.reset();
});

describe("PreviewMap", () => {
  it("uses the shared CesiumViewer boundary instead of owning a new viewer lifecycle", () => {
    expect(SRC).toContain(
      'import CesiumViewer from "@/components/cesium/CesiumViewer.vue"',
    );
    expect(SRC).not.toMatch(/new\s+(C\.)?Viewer/u);
  });

  it("draws the Phase 7 launch, impact, current marker, CEP, and ground track", async () => {
    const source = CachedTrajectorySource.fromDataset(geoDataset(), {
      label: "geo-run",
      launcherReleaseMetrics: {
        exit_velocity_mps: 42,
        tip_off_omega_rad_s: 0.7,
        initial_dispersion_cep_m: 25,
        release_time_s: 0.4,
      },
    });
    const wrapper = mount(PreviewMap, {
      props: { source, currentTimeS: 1, height: "320px" },
      attachTo: document.body,
    });

    await flushPromises();

    const map = wrapper.find('[data-testid="preview-map"]');
    expect(map.exists()).toBe(true);
    expect(map.attributes("style")).toContain("height: 320px");
    expect(
      wrapper.find('[data-testid="mock-cesium-viewer"]').attributes("style"),
    ).toContain("height: 320px");
    expect(
      wrapper
        .find('[data-testid="mock-cesium-viewer"]')
        .attributes("data-anchor"),
    ).toBe("28.6,-80.6");
    expect(entityNames()).toEqual(
      expect.arrayContaining([
        "Preview ground track",
        "Preview launch site",
        "Preview impact point",
        "Preview current position",
        "Launcher release dispersion CEP 25.0 m",
      ]),
    );
    expect(wrapper.text()).toContain("Track · 3 pts");
    expect(wrapper.text()).toContain("Launcher dispersion CEP · 25.0 m");
    const track = entity("Preview ground track");
    const positions = (track.polyline as { positions: Array<{ alt: number }> })
      .positions;
    expect(positions.every((p) => p.alt === 0)).toBe(true);
    expect(track.polyline).toMatchObject({ clampToGround: true });

    const groundReference =
      cesiumHarness.Cesium.HeightReference.CLAMP_TO_GROUND;
    for (const name of [
      "Preview launch site",
      "Preview impact point",
      "Preview current position",
    ]) {
      const marker = entity(name);
      expect(marker.point).toMatchObject({ heightReference: groundReference });
      expect(marker.label).toMatchObject({ heightReference: groundReference });
    }
    expect(entity("Launcher release dispersion CEP 25.0 m").ellipse).toMatchObject({
      height: 0,
      heightReference: groundReference,
    });

    wrapper.unmount();
  });

  it("draws exact run-bound target thresholds at targetSite with separate verdicts", async () => {
    const telemetry = geoDataset();
    telemetry.meta.targetSite = { lat: 28.625, lon: -80.575, alt: 14 };
    telemetry.meta.missTargetRadiusM = 80;
    telemetry.meta.missSuccessRadiusM = 25;
    telemetry.meta.missPhysicalHit = true;
    telemetry.meta.missHit = false;
    const source = CachedTrajectorySource.fromDataset(telemetry);
    const wrapper = mount(PreviewMap, {
      props: { source, currentTimeS: 2 },
      attachTo: document.body,
    });

    await flushPromises();

    expect(entityNames()).toEqual(
      expect.arrayContaining([
        "Run snapshot target point",
        "Target radius",
        "Target radius fill",
        "Required accuracy / CEP gate",
      ]),
    );
    expect(entity("Run snapshot target point").position).toEqual({
      lon: -80.575,
      lat: 28.625,
      alt: 0,
    });
    expect(entity("Target radius").properties).toMatchObject({
      source: "run-snapshot",
      radius_m: 80,
      semantics: "physical-hit-extent",
    });
    expect(entity("Required accuracy / CEP gate").properties).toMatchObject({
      source: "run-snapshot",
      cep_m: 25,
      semantics: "deterministic-success-radius-gate",
    });
    expect(
      (entity("Target radius").polyline as { positions: number[] }).positions,
    ).toHaveLength(194);
    const readout = wrapper.get(
      '[data-testid="simulation-target-rings-readout"]',
    );
    expect(readout.attributes("data-source")).toBe("run-snapshot");
    expect(wrapper.get('[data-testid="simulation-target-radius-value"]').text()).toBe("80 m");
    expect(wrapper.get('[data-testid="simulation-target-accuracy-value"]').text()).toBe("25 m");
    expect(wrapper.get('[data-testid="simulation-target-physical-verdict"]').text()).toContain("Physical hit");
    expect(wrapper.get('[data-testid="simulation-target-accuracy-verdict"]').text()).toContain("Accuracy fail");
    expect(readout.attributes("data-layout-contract")).toBe(
      "component-local-overlay",
    );
    expect(readout.classes()).toContain("top-16");
    expect(readout.classes()).toContain("end-3");

    wrapper.unmount();
  });

  it("updates the current-position marker when currentTimeS changes", async () => {
    const source = CachedTrajectorySource.fromDataset(geoDataset());
    const wrapper = mount(PreviewMap, {
      props: { source, currentTimeS: 1 },
      attachTo: document.body,
    });
    await flushPromises();

    const current = entity("Preview current position");
    expect(current.position).toEqual({ lon: -80.59, lat: 28.61, alt: 0 });

    await wrapper.setProps({ currentTimeS: 1.5 });
    await flushPromises();

    expect((current.position as { lon: number }).lon).toBeCloseTo(-80.585);
    expect((current.position as { lat: number }).lat).toBeCloseTo(28.615);
    expect((current.position as { alt: number }).alt).toBe(0);

    wrapper.unmount();
  });

  it("keeps all map overlays ground-projected so launch stays on the track origin", async () => {
    const telemetry = dataset([
      sample({ t: 0, lat: 15.3694, lon: 44.191, alt: 2250 }),
      sample({ t: 1, lat: 15.382, lon: 44.191, alt: 7000 }),
      sample({ t: 2, lat: 15.3964, lon: 44.191, alt: 1200 }),
    ]);
    telemetry.meta.launchSite = { lat: 15.3694, lon: 44.191, alt: 2250 };
    telemetry.meta.impactSite = { lat: 15.3964, lon: 44.191, alt: 1200 };
    const source = CachedTrajectorySource.fromDataset(telemetry);
    const wrapper = mount(PreviewMap, {
      props: { source, currentTimeS: 1 },
      attachTo: document.body,
    });

    await flushPromises();

    const launch = entity("Preview launch site");
    const current = entity("Preview current position");
    const impact = entity("Preview impact point");
    const track = entity("Preview ground track");
    const positions = (
      track.polyline as {
        positions: Array<{ lat: number; lon: number; alt: number }>;
      }
    ).positions;

    expect(launch.position).toEqual({ lat: 15.3694, lon: 44.191, alt: 0 });
    expect(current.position).toEqual({ lat: 15.382, lon: 44.191, alt: 0 });
    expect(impact.position).toEqual({ lat: 15.3964, lon: 44.191, alt: 0 });
    expect(positions[0]).toEqual({ lat: 15.3694, lon: 44.191, alt: 0 });
    expect(positions[1]).toEqual({ lat: 15.382, lon: 44.191, alt: 0 });
    expect(positions[2]).toEqual({ lat: 15.3964, lon: 44.191, alt: 0 });

    wrapper.unmount();
  });

  it("projects NED samples from the launch site when lat/lon are not authored", async () => {
    const source = CachedTrajectorySource.fromDataset(nedDataset());
    const wrapper = mount(PreviewMap, {
      props: { source, currentTimeS: 1 },
      attachTo: document.body,
    });

    await flushPromises();

    const track = entity("Preview ground track");
    const positions = (
      track.polyline as { positions: Array<{ lat: number; lon: number }> }
    ).positions;
    expect(positions[0]).toMatchObject({ lat: 28.6, lon: -80.6 });
    expect(positions[1].lat).toBeGreaterThan(28.6);
    expect(positions[1].lon).toBeGreaterThan(-80.6);

    wrapper.unmount();
  });

  it("keeps the empty state honest when no trajectory source is provided", async () => {
    const wrapper = mount(PreviewMap, {
      props: { source: null, currentTimeS: 0 },
      attachTo: document.body,
    });

    await flushPromises();

    expect(wrapper.find('[data-testid="preview-map-empty"]').exists()).toBe(
      true,
    );
    expect(cesiumHarness.viewer.entities.add).not.toHaveBeenCalled();

    wrapper.unmount();
  });
});

function entityNames(): string[] {
  return cesiumHarness.added.map((entity) => String(entity.name));
}

function entity(name: string): Record<string, unknown> {
  const found = cesiumHarness.added.find((e) => e.name === name);
  if (!found) throw new Error(`Missing entity ${name}`);
  return found;
}
