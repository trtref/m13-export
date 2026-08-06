// SPDX-License-Identifier: Apache-2.0
//
// Finite-body contact projection for operator-facing 3D replay.
//
// The simulator integrates the vehicle reference point (the CG in the native
// 6-DOF state) and reports its clearance above the configured ground surface.
// A metre-scale mesh cannot be placed with its origin directly on that point
// near zero clearance: half of the body would penetrate the terrain.  These
// pure helpers compute the *minimum visual-only lift* needed to keep the
// authored body envelope above the same surface.  The raw trajectory, HUD and
// KPIs remain untouched.

import type { TelemetrySample } from "@/lib/mock-telemetry";

const MIN_DIRECTION_SPEED_M_S = 1e-6;

export interface VehicleGroundContactEnvelope {
  /** Distance from the model reference point to the nose, metres. */
  forwardExtentM: number;
  /** Distance from the model reference point to the aft-most geometry, metres. */
  aftExtentM: number;
  /** Maximum radial distance from the longitudinal axis, metres. */
  radialExtentM: number;
}

export interface VehicleLocalEnuOffsetM {
  readonly eastM: number;
  readonly northM: number;
  readonly upM: number;
}

export interface RenderedTerrainFootprintSample {
  /** Raw authored body-point HAE before the visual contact offset. */
  readonly bodyAltitudeM: number;
  /** Cesium terrain HAE at that body's horizontal footprint. */
  readonly terrainAltitudeM: number;
}

export type VehicleGroundContactSample = Pick<
  TelemetrySample,
  "ground_clearance_m" | "ground_surface_kind" | "pitch" | "vel_ned"
> &
  Partial<Pick<TelemetrySample, "alt">>;

/**
 * Resolve the source-backed reference-point clearance used by the renderer.
 * Round-Earth runs carry an explicit DEM/shell clearance. Flat-NED has no
 * geodetic clearance field by design, but its documented pad-plane surface
 * makes the simulator's pad-relative `alt` exactly the same physical
 * quantity. No other missing value is inferred.
 */
export function vehicleReferenceGroundClearanceM(
  sample: Pick<
    VehicleGroundContactSample,
    "alt" | "ground_clearance_m" | "ground_surface_kind"
  >,
): number | null {
  if (Number.isFinite(sample.ground_clearance_m)) {
    return sample.ground_clearance_m as number;
  }
  if (
    sample.ground_surface_kind === "flat_ned_pad_plane" &&
    Number.isFinite(sample.alt)
  ) {
    return sample.alt as number;
  }
  return null;
}

function assertFiniteNonNegative(name: string, value: number): void {
  if (!Number.isFinite(value) || value < 0) {
    throw new RangeError(
      `${name} must be finite and non-negative; got ${value}`,
    );
  }
}

export function assertVehicleGroundContactEnvelope(
  envelope: VehicleGroundContactEnvelope,
): void {
  assertFiniteNonNegative("forwardExtentM", envelope.forwardExtentM);
  assertFiniteNonNegative("aftExtentM", envelope.aftExtentM);
  assertFiniteNonNegative("radialExtentM", envelope.radialExtentM);
}

/**
 * Body-forward dot local-up in [-1, 1]. The visible vehicle and its effects
 * are commanded by the simulator attitude, not by the velocity vector: angle
 * of attack and sideslip are physically allowed and must remain visible.
 * Velocity is retained only as a legacy fallback for a non-finite pitch.
 */
export function vehicleForwardUpComponent(
  sample: Pick<VehicleGroundContactSample, "pitch" | "vel_ned">,
): number {
  if (Number.isFinite(sample.pitch)) {
    return Math.sin((sample.pitch * Math.PI) / 180);
  }

  const velocity = sample.vel_ned;
  if (
    velocity &&
    velocity.length === 3 &&
    velocity.every((component) => Number.isFinite(component))
  ) {
    const speedMps = Math.hypot(velocity[0], velocity[1], velocity[2]);
    if (speedMps > MIN_DIRECTION_SPEED_M_S) {
      // NED down is positive, while local-up is negative down.
      return Math.max(-1, Math.min(1, -velocity[2] / speedMps));
    }
  }

  throw new RangeError(
    `pitch or vel_ned must supply a finite body direction; got pitch=${sample.pitch}`,
  );
}

/** Body-forward unit vector in the launch-local ENU frame. */
export function vehicleForwardEnuFromNedEuler(
  sample: Pick<TelemetrySample, "pitch" | "yaw">,
): VehicleLocalEnuOffsetM {
  if (!Number.isFinite(sample.pitch) || !Number.isFinite(sample.yaw)) {
    throw new RangeError(
      `pitch and yaw must be finite; got pitch=${sample.pitch}, yaw=${sample.yaw}`,
    );
  }
  const pitchRad = (sample.pitch * Math.PI) / 180;
  const yawRad = (sample.yaw * Math.PI) / 180;
  const horizontal = Math.cos(pitchRad);
  return {
    eastM: horizontal * Math.sin(yawRad),
    northM: horizontal * Math.cos(yawRad),
    upM: Math.sin(pitchRad),
  };
}

function crossEnu(
  left: VehicleLocalEnuOffsetM,
  right: VehicleLocalEnuOffsetM,
): VehicleLocalEnuOffsetM {
  return {
    eastM: left.northM * right.upM - left.upM * right.northM,
    northM: left.upM * right.eastM - left.eastM * right.upM,
    upM: left.eastM * right.northM - left.northM * right.eastM,
  };
}

function normalizedEnu(value: VehicleLocalEnuOffsetM): VehicleLocalEnuOffsetM {
  const magnitude = Math.hypot(value.eastM, value.northM, value.upM);
  if (!Number.isFinite(magnitude) || magnitude <= 0) {
    throw new RangeError("ENU direction must be finite and non-zero");
  }
  return {
    eastM: value.eastM / magnitude,
    northM: value.northM / magnitude,
    upM: value.upM / magnitude,
  };
}

/**
 * Deterministic surface samples of the conservative authored body envelope.
 *
 * The returned points are offsets from the telemetry reference point. They
 * include axial stations, a radial ring and the exact flat-ground support
 * point, allowing the renderer to query terrain under the *body footprint*
 * instead of incorrectly querying only beneath its CG.
 */
export function vehicleGroundEnvelopeSurfaceOffsetsM(
  envelope: VehicleGroundContactEnvelope,
  forwardEnu: VehicleLocalEnuOffsetM,
  radialSegments = 16,
  axialSegments = 4,
): readonly VehicleLocalEnuOffsetM[] {
  assertVehicleGroundContactEnvelope(envelope);
  if (!Number.isInteger(radialSegments) || radialSegments < 4) {
    throw new RangeError("radialSegments must be an integer >= 4");
  }
  if (!Number.isInteger(axialSegments) || axialSegments < 1) {
    throw new RangeError("axialSegments must be an integer >= 1");
  }

  const forward = normalizedEnu(forwardEnu);
  const reference =
    Math.abs(forward.upM) < 0.9
      ? ({ eastM: 0, northM: 0, upM: 1 } as const)
      : ({ eastM: 1, northM: 0, upM: 0 } as const);
  const radialA = normalizedEnu(crossEnu(forward, reference));
  const radialB = normalizedEnu(crossEnu(forward, radialA));
  const points: VehicleLocalEnuOffsetM[] = [];

  for (let axialIndex = 0; axialIndex <= axialSegments; axialIndex += 1) {
    const fraction = axialIndex / axialSegments;
    const axialM =
      -envelope.aftExtentM +
      fraction * (envelope.aftExtentM + envelope.forwardExtentM);
    const axial = {
      eastM: forward.eastM * axialM,
      northM: forward.northM * axialM,
      upM: forward.upM * axialM,
    };
    points.push(axial);
    for (let radialIndex = 0; radialIndex < radialSegments; radialIndex += 1) {
      const angleRad = (radialIndex / radialSegments) * Math.PI * 2;
      const radialACoefficient = Math.cos(angleRad) * envelope.radialExtentM;
      const radialBCoefficient = Math.sin(angleRad) * envelope.radialExtentM;
      points.push({
        eastM:
          axial.eastM +
          radialA.eastM * radialACoefficient +
          radialB.eastM * radialBCoefficient,
        northM:
          axial.northM +
          radialA.northM * radialACoefficient +
          radialB.northM * radialBCoefficient,
        upM:
          axial.upM +
          radialA.upM * radialACoefficient +
          radialB.upM * radialBCoefficient,
      });
    }
  }

  // Preserve the exact analytic support point even when it falls between two
  // ring angles. This makes flat-terrain contact exact, not polygonal.
  const axialM =
    forward.upM >= 0 ? -envelope.aftExtentM : envelope.forwardExtentM;
  const down = { eastM: 0, northM: 0, upM: -1 };
  const downDotForward = -forward.upM;
  const radialDown = {
    eastM: down.eastM - forward.eastM * downDotForward,
    northM: down.northM - forward.northM * downDotForward,
    upM: down.upM - forward.upM * downDotForward,
  };
  const radialDownMagnitude = Math.hypot(
    radialDown.eastM,
    radialDown.northM,
    radialDown.upM,
  );
  const radialScale =
    radialDownMagnitude > MIN_DIRECTION_SPEED_M_S
      ? envelope.radialExtentM / radialDownMagnitude
      : 0;
  points.push({
    eastM: forward.eastM * axialM + radialDown.eastM * radialScale,
    northM: forward.northM * axialM + radialDown.northM * radialScale,
    upM: forward.upM * axialM + radialDown.upM * radialScale,
  });

  return Object.freeze(points);
}

/** Downward support distance from the model reference point, metres. */
export function vehicleGroundSupportM(
  envelope: VehicleGroundContactEnvelope,
  forwardUp: number,
): number {
  assertVehicleGroundContactEnvelope(envelope);
  if (!Number.isFinite(forwardUp)) {
    throw new RangeError(`forwardUp must be finite; got ${forwardUp}`);
  }
  const clampedForwardUp = Math.max(-1, Math.min(1, forwardUp));
  const axialSupportM =
    clampedForwardUp >= 0
      ? envelope.aftExtentM * clampedForwardUp
      : envelope.forwardExtentM * -clampedForwardUp;
  const radialProjection = Math.sqrt(
    Math.max(0, 1 - clampedForwardUp * clampedForwardUp),
  );
  return axialSupportM + envelope.radialExtentM * radialProjection;
}

export function finiteBodyGroundContactOffsetFromSupportM(
  groundClearanceM: number | null | undefined,
  supportM: number,
  contactMarginM = 0,
): number {
  assertFiniteNonNegative("supportM", supportM);
  assertFiniteNonNegative("contactMarginM", contactMarginM);
  if (groundClearanceM == null || !Number.isFinite(groundClearanceM)) return 0;
  return Math.max(0, supportM + contactMarginM - groundClearanceM);
}

/**
 * Minimum visual-only vertical lift that prevents the finite body from
 * penetrating the source-backed ground surface. Missing clearance is not
 * guessed: legacy callers receive zero correction and retain their raw pose.
 */
export function finiteBodyGroundContactOffsetM(
  sample: VehicleGroundContactSample,
  envelope: VehicleGroundContactEnvelope,
  contactMarginM = 0,
): number {
  const clearanceM = vehicleReferenceGroundClearanceM(sample);
  if (clearanceM === null) return 0;
  const supportM = vehicleGroundSupportM(
    envelope,
    vehicleForwardUpComponent(sample),
  );
  return finiteBodyGroundContactOffsetFromSupportM(
    clearanceM,
    supportM,
    contactMarginM,
  );
}

/**
 * Signed visual offset against the terrain mesh Cesium actually renders.
 *
 * The backend DEM remains the collision authority. Near backend contact we
 * snap the finite body to the rendered mesh (the two terrain triangulations
 * can differ slightly even when sourced from the same HGT tile). Away from
 * backend contact, a rendered-terrain correction may only lift an intersecting
 * body; it may never pull an airborne trajectory down to the screen surface.
 */
export function finiteBodyRenderedTerrainOffsetM(
  sample: VehicleGroundContactSample,
  envelope: VehicleGroundContactEnvelope,
  worldAltitudeM: number,
  renderedTerrainAltitudeM: number,
  contactMarginM = 0,
): number {
  if (!Number.isFinite(worldAltitudeM)) {
    throw new RangeError(
      `worldAltitudeM must be finite; got ${worldAltitudeM}`,
    );
  }
  if (!Number.isFinite(renderedTerrainAltitudeM)) {
    throw new RangeError(
      `renderedTerrainAltitudeM must be finite; got ${renderedTerrainAltitudeM}`,
    );
  }
  assertFiniteNonNegative("contactMarginM", contactMarginM);

  const supportM = vehicleGroundSupportM(
    envelope,
    vehicleForwardUpComponent(sample),
  );
  return finiteBodyRenderedTerrainOffsetFromFootprintM(
    sample,
    supportM,
    [
      {
        bodyAltitudeM: worldAltitudeM - supportM,
        terrainAltitudeM: renderedTerrainAltitudeM,
      },
    ],
    contactMarginM,
  );
}

/**
 * Contact offset required by terrain sampled beneath finite-body surface
 * points. At an authoritative source contact it may be signed (removing a
 * false hover as well as an intersection); while airborne it may only lift.
 */
export function finiteBodyRenderedTerrainOffsetFromFootprintM(
  sample: Pick<
    VehicleGroundContactSample,
    "alt" | "ground_clearance_m" | "ground_surface_kind"
  >,
  sourceSupportM: number,
  footprint: readonly RenderedTerrainFootprintSample[],
  contactMarginM = 0,
): number {
  assertFiniteNonNegative("sourceSupportM", sourceSupportM);
  assertFiniteNonNegative("contactMarginM", contactMarginM);
  if (footprint.length === 0) {
    throw new RangeError("footprint must contain at least one terrain sample");
  }
  let renderedContactOffsetM = Number.NEGATIVE_INFINITY;
  for (const point of footprint) {
    if (!Number.isFinite(point.bodyAltitudeM)) {
      throw new RangeError(
        `bodyAltitudeM must be finite; got ${point.bodyAltitudeM}`,
      );
    }
    if (!Number.isFinite(point.terrainAltitudeM)) {
      throw new RangeError(
        `terrainAltitudeM must be finite; got ${point.terrainAltitudeM}`,
      );
    }
    renderedContactOffsetM = Math.max(
      renderedContactOffsetM,
      point.terrainAltitudeM + contactMarginM - point.bodyAltitudeM,
    );
  }
  const sourceClearanceM = vehicleReferenceGroundClearanceM(sample);
  const sourceBodyAtContact =
    sourceClearanceM !== null &&
    sourceClearanceM <= sourceSupportM + contactMarginM;

  return sourceBodyAtContact
    ? renderedContactOffsetM
    : Math.max(0, renderedContactOffsetM);
}
