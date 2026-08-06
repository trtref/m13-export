import type { LaunchModeSpec } from "@/types/simulationScenario";

export interface NedVector {
  north: number;
  east: number;
  down: number;
}

export interface LaunchAttitude {
  rollDeg: number;
  pitchDeg: number;
  headingDeg: number;
}

export interface LaunchPosePreview {
  mode: "air" | "ship";
  platformAttitude: LaunchAttitude;
  rocketAttitude: LaunchAttitude;
  platformVelocityNed: NedVector;
  releaseImpulseNed: NedVector;
  resultantVelocityNed: NedVector;
  rocketNoseNed: NedVector;
  platformSpeedMps: number;
  releaseImpulseMps: number;
  resultantSpeedMps: number;
}

const DEG_TO_RAD = Math.PI / 180;

function finite(value: number): number {
  return Number.isFinite(value) ? value : 0;
}

/** Normalize a display heading without changing the persisted draft value. */
export function normalizeHeadingDeg(value: number): number {
  const safe = finite(value);
  return ((safe % 360) + 360) % 360;
}

/**
 * Rotate a body-frame vector into NED with the same ZYX convention as
 * launch_initial_conditions.hpp::detail::euler_zyx_to_R_deg.
 */
export function rotateBodyVectorToNed(
  body: readonly [number, number, number],
  attitude: LaunchAttitude,
): NedVector {
  const roll = finite(attitude.rollDeg) * DEG_TO_RAD;
  const pitch = finite(attitude.pitchDeg) * DEG_TO_RAD;
  const yaw = finite(attitude.headingDeg) * DEG_TO_RAD;
  const [x, y, z] = body.map(finite) as [number, number, number];

  const cr = Math.cos(roll);
  const sr = Math.sin(roll);
  const cp = Math.cos(pitch);
  const sp = Math.sin(pitch);
  const cy = Math.cos(yaw);
  const sy = Math.sin(yaw);

  return {
    north:
      cy * cp * x + (cy * sp * sr - sy * cr) * y + (cy * sp * cr + sy * sr) * z,
    east:
      sy * cp * x + (sy * sp * sr + cy * cr) * y + (sy * sp * cr - cy * sr) * z,
    down: -sp * x + cp * sr * y + cp * cr * z,
  };
}

export function addNedVectors(a: NedVector, b: NedVector): NedVector {
  return {
    north: a.north + b.north,
    east: a.east + b.east,
    down: a.down + b.down,
  };
}

export function nedMagnitude(vector: NedVector): number {
  return Math.hypot(vector.north, vector.east, vector.down);
}

/**
 * Deterministic UI preview of the C++ release initial-condition equations.
 * Ground mode has no air/ship platform pose and therefore returns null.
 */
export function buildLaunchPosePreview(
  spec: LaunchModeSpec,
): LaunchPosePreview | null {
  if (spec.mode === "ground") return null;

  if (spec.mode === "air") {
    const platformAttitude: LaunchAttitude = {
      rollDeg: finite(spec.carrier_bank_deg),
      pitchDeg: finite(spec.carrier_pitch_deg),
      headingDeg: normalizeHeadingDeg(spec.carrier_heading_deg),
    };
    const rocketAttitude: LaunchAttitude = {
      rollDeg: platformAttitude.rollDeg,
      pitchDeg:
        platformAttitude.pitchDeg + finite(spec.release_pitch_offset_deg),
      headingDeg: normalizeHeadingDeg(
        finite(spec.carrier_heading_deg) +
          finite(spec.release_heading_offset_deg),
      ),
    };
    const platformSpeedMps = finite(spec.carrier_speed_mps);
    const releaseImpulseMps = finite(spec.release_separation_mps);
    const platformVelocityNed = rotateBodyVectorToNed(
      [platformSpeedMps, 0, 0],
      platformAttitude,
    );
    const releaseImpulseNed = rotateBodyVectorToNed(
      [0, 0, releaseImpulseMps],
      platformAttitude,
    );
    const resultantVelocityNed = addNedVectors(
      platformVelocityNed,
      releaseImpulseNed,
    );

    return {
      mode: "air",
      platformAttitude,
      rocketAttitude,
      platformVelocityNed,
      releaseImpulseNed,
      resultantVelocityNed,
      rocketNoseNed: rotateBodyVectorToNed([1, 0, 0], rocketAttitude),
      platformSpeedMps: nedMagnitude(platformVelocityNed),
      releaseImpulseMps: nedMagnitude(releaseImpulseNed),
      resultantSpeedMps: nedMagnitude(resultantVelocityNed),
    };
  }

  const platformAttitude: LaunchAttitude = {
    rollDeg: finite(spec.vessel_roll_deg),
    pitchDeg: finite(spec.vessel_pitch_deg),
    headingDeg: normalizeHeadingDeg(spec.vessel_heading_deg),
  };
  const rocketAttitude: LaunchAttitude = {
    rollDeg: platformAttitude.rollDeg,
    pitchDeg: platformAttitude.pitchDeg + finite(spec.launcher_elevation_deg),
    headingDeg: normalizeHeadingDeg(
      finite(spec.vessel_heading_deg) + finite(spec.launcher_azimuth_deg),
    ),
  };
  const platformSpeedMps = finite(spec.vessel_speed_mps);
  const releaseImpulseMps = finite(spec.canister_eject_velocity_mps);
  // C++ deliberately applies heading only to vessel translation. Pitch and
  // roll rock the deck, but do not create translational vessel velocity.
  const platformVelocityNed = rotateBodyVectorToNed([platformSpeedMps, 0, 0], {
    rollDeg: 0,
    pitchDeg: 0,
    headingDeg: platformAttitude.headingDeg,
  });
  const releaseImpulseNed = rotateBodyVectorToNed(
    [releaseImpulseMps, 0, 0],
    rocketAttitude,
  );
  const resultantVelocityNed = addNedVectors(
    platformVelocityNed,
    releaseImpulseNed,
  );

  return {
    mode: "ship",
    platformAttitude,
    rocketAttitude,
    platformVelocityNed,
    releaseImpulseNed,
    resultantVelocityNed,
    rocketNoseNed: rotateBodyVectorToNed([1, 0, 0], rocketAttitude),
    platformSpeedMps: nedMagnitude(platformVelocityNed),
    releaseImpulseMps: nedMagnitude(releaseImpulseNed),
    resultantSpeedMps: nedMagnitude(resultantVelocityNed),
  };
}
