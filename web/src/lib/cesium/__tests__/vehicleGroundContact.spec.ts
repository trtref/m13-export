import { describe, expect, it } from "vitest";

import {
  assertVehicleGroundContactEnvelope,
  finiteBodyGroundContactOffsetM,
  finiteBodyRenderedTerrainOffsetFromFootprintM,
  finiteBodyRenderedTerrainOffsetM,
  vehicleReferenceGroundClearanceM,
  vehicleForwardUpComponent,
  vehicleForwardEnuFromNedEuler,
  vehicleGroundEnvelopeSurfaceOffsetsM,
  vehicleGroundSupportM,
  type VehicleGroundContactEnvelope,
} from "@/lib/cesium/vehicleGroundContact";

const ENVELOPE: VehicleGroundContactEnvelope = {
  forwardExtentM: 0.45,
  aftExtentM: 0.75,
  radialExtentM: 0.13,
};

describe("finite-body visual ground contact", () => {
  it("rests the tail on the surface during a vertical launch", () => {
    expect(
      finiteBodyGroundContactOffsetM(
        { ground_clearance_m: 0, pitch: 90, vel_ned: [0, 0, -20] },
        ENVELOPE,
      ),
    ).toBeCloseTo(ENVELOPE.aftExtentM, 12);
  });

  it("rests the nose on the surface during a vertical nose-down terminal frame", () => {
    expect(
      finiteBodyGroundContactOffsetM(
        { ground_clearance_m: 0, pitch: -90, vel_ned: [0, 0, 30] },
        ENVELOPE,
      ),
    ).toBeCloseTo(ENVELOPE.forwardExtentM, 12);
  });

  it("uses the radial envelope for horizontal flight", () => {
    expect(vehicleGroundSupportM(ENVELOPE, 0)).toBeCloseTo(
      ENVELOPE.radialExtentM,
      12,
    );
  });

  it("does not move a body whose reference-point clearance already contains the envelope", () => {
    expect(
      finiteBodyGroundContactOffsetM(
        { ground_clearance_m: 5, pitch: 20, vel_ned: [100, 0, -36.4] },
        ENVELOPE,
        0.005,
      ),
    ).toBe(0);
  });

  it("uses commanded pitch even when velocity points elsewhere", () => {
    expect(
      vehicleForwardUpComponent({ pitch: -90, vel_ned: [3, 4, 0] }),
    ).toBeCloseTo(-1, 12);
    expect(
      vehicleForwardUpComponent({ pitch: 30, vel_ned: [0, 0, 0] }),
    ).toBeCloseTo(0.5, 12);
    expect(
      vehicleForwardUpComponent({
        pitch: Number.NaN,
        vel_ned: [0, 0, -20],
      }),
    ).toBeCloseTo(1, 12);
  });

  it("maps aerospace NED pitch/yaw to the local ENU body-forward vector", () => {
    expect(vehicleForwardEnuFromNedEuler({ pitch: 0, yaw: 0 })).toEqual({
      eastM: 0,
      northM: 1,
      upM: 0,
    });
    const forward = vehicleForwardEnuFromNedEuler({ pitch: 30, yaw: 90 });
    expect(forward.eastM).toBeCloseTo(Math.cos(Math.PI / 6), 12);
    expect(forward.northM).toBeCloseTo(0, 12);
    expect(forward.upM).toBeCloseTo(0.5, 12);
  });

  it("includes the exact attitude-aware support point in the terrain footprint", () => {
    const forward = vehicleForwardEnuFromNedEuler({ pitch: 23, yaw: 37 });
    const footprint = vehicleGroundEnvelopeSurfaceOffsetsM(ENVELOPE, forward);
    const lowestUpM = Math.min(...footprint.map((point) => point.upM));
    expect(lowestUpM).toBeCloseTo(
      -vehicleGroundSupportM(ENVELOPE, forward.upM),
      12,
    );
  });

  it("preserves tiny negative root-solve residue instead of treating it as unavailable", () => {
    const offset = finiteBodyGroundContactOffsetM(
      {
        ground_clearance_m: -3.2e-11,
        pitch: -90,
        vel_ned: [0, 0, 30],
      },
      ENVELOPE,
    );
    expect(offset).toBeGreaterThan(ENVELOPE.forwardExtentM);
    expect(offset - ENVELOPE.forwardExtentM).toBeCloseTo(3.2e-11, 14);
  });

  it("does not invent a terrain correction when source clearance is unavailable", () => {
    expect(
      finiteBodyGroundContactOffsetM(
        {
          alt: 0,
          ground_clearance_m: null,
          ground_surface_kind: null,
          pitch: Number.NaN,
          vel_ned: undefined,
        },
        ENVELOPE,
      ),
    ).toBe(0);
  });

  it("uses pad-relative altitude only for the explicit Flat-NED pad plane", () => {
    const flatSample = {
      alt: 0.2,
      ground_clearance_m: null,
      ground_surface_kind: "flat_ned_pad_plane" as const,
    };
    expect(vehicleReferenceGroundClearanceM(flatSample)).toBe(0.2);
    expect(
      finiteBodyGroundContactOffsetM(
        { ...flatSample, pitch: 90, vel_ned: [0, 0, -20] },
        ENVELOPE,
      ),
    ).toBeCloseTo(ENVELOPE.aftExtentM - 0.2, 12);
  });

  it("does not reinterpret relative altitude when a non-flat source omits clearance", () => {
    expect(
      vehicleReferenceGroundClearanceM({
        alt: 0,
        ground_clearance_m: null,
        ground_surface_kind: "route_dem_wgs84_hae",
      }),
    ).toBeNull();
  });

  it("snaps a backend-contact body to the terrain mesh Cesium actually renders", () => {
    const sample = {
      alt: 0,
      ground_clearance_m: 0,
      ground_surface_kind: "route_dem_wgs84_hae" as const,
      pitch: -90,
      vel_ned: [0, 0, 30] as [number, number, number],
    };
    expect(
      finiteBodyRenderedTerrainOffsetM(
        sample,
        ENVELOPE,
        2_284.46,
        2_285.28,
        0.005,
      ),
    ).toBeCloseTo(ENVELOPE.forwardExtentM + 0.82 + 0.005, 12);
    expect(
      finiteBodyRenderedTerrainOffsetM(
        sample,
        ENVELOPE,
        2_348.59,
        2_348.45,
        0.005,
      ),
    ).toBeCloseTo(ENVELOPE.forwardExtentM - 0.14 + 0.005, 12);
  });

  it("never pulls an airborne body down to a lower rendered surface", () => {
    const sample = {
      alt: 10,
      ground_clearance_m: 10,
      ground_surface_kind: "route_dem_wgs84_hae" as const,
      pitch: 0,
      vel_ned: [30, 0, 0] as [number, number, number],
    };
    expect(
      finiteBodyRenderedTerrainOffsetM(sample, ENVELOPE, 1010, 1000, 0.005),
    ).toBe(0);
    expect(
      finiteBodyRenderedTerrainOffsetM(sample, ENVELOPE, 1010, 1010, 0.005),
    ).toBeCloseTo(ENVELOPE.radialExtentM + 0.005, 12);
  });

  it("uses the terrain under the finite-body footprint on a slope", () => {
    const sample = {
      alt: 0,
      ground_clearance_m: 0,
      ground_surface_kind: "route_dem_wgs84_hae" as const,
    };
    const offset = finiteBodyRenderedTerrainOffsetFromFootprintM(
      sample,
      0.45,
      [
        { bodyAltitudeM: 1000.0, terrainAltitudeM: 999.9 },
        // The CG terrain is lower, but the nose footprint climbs the slope.
        { bodyAltitudeM: 1000.2, terrainAltitudeM: 1000.31 },
        { bodyAltitudeM: 999.8, terrainAltitudeM: 999.75 },
      ],
      0.005,
    );
    expect(offset).toBeCloseTo(0.115, 12);
  });

  it("removes a false rendered hover at authoritative source contact", () => {
    expect(
      finiteBodyRenderedTerrainOffsetFromFootprintM(
        {
          alt: 0,
          ground_clearance_m: 0,
          ground_surface_kind: "route_dem_wgs84_hae",
        },
        0.45,
        [
          { bodyAltitudeM: 1000.2, terrainAltitudeM: 1000.1 },
          { bodyAltitudeM: 1000.0, terrainAltitudeM: 999.94 },
        ],
        0.005,
      ),
    ).toBeCloseTo(-0.055, 12);
  });

  it("fails loudly for non-finite or negative authored geometry", () => {
    expect(() =>
      assertVehicleGroundContactEnvelope({
        forwardExtentM: Number.NaN,
        aftExtentM: 0.75,
        radialExtentM: 0.13,
      }),
    ).toThrow(/forwardExtentM/);
    expect(() =>
      assertVehicleGroundContactEnvelope({
        forwardExtentM: 0.45,
        aftExtentM: -0.01,
        radialExtentM: 0.13,
      }),
    ).toThrow(/aftExtentM/);
  });
});
