// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 1 -- trajectory source helpers shared by cached and WASM sources.

import { bracketSampleIndices } from "@/lib/telemetry-index";
import type { TelemetrySample } from "@/lib/mock-telemetry";
import type {
  TickState,
  TrajectorySource,
  TrajectoryTimeRange,
} from "./trajectoryTypes";

export class InvalidTrajectoryError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "InvalidTrajectoryError";
  }
}

type PreviewTelemetrySample = TelemetrySample & {
  pos_ned?: [number, number, number];
  quat?: [number, number, number, number];
};

const REQUIRED_NUMERIC_FIELDS: ReadonlyArray<keyof TelemetrySample> = [
  "t",
  "alt",
  "speed",
  "g",
  "q",
  "thrust",
  "pitch",
  "roll",
  "yaw",
];

const VALID_PHASES: ReadonlySet<TelemetrySample["phase"]> = new Set([
  "preflight",
  "boost",
  "coast",
  "apogee",
  "terminal",
  "safe",
]);

export function validateTrajectorySamples(
  samples: readonly TelemetrySample[],
): void {
  let previousT = Number.NEGATIVE_INFINITY;
  samples.forEach((sample, index) => {
    for (const field of REQUIRED_NUMERIC_FIELDS) {
      const value = sample[field];
      if (typeof value !== "number" || !Number.isFinite(value)) {
        throw new InvalidTrajectoryError(
          `trajectory sample #${index + 1} has invalid "${String(field)}"`,
        );
      }
    }
    if (sample.t < previousT) {
      throw new InvalidTrajectoryError(
        `trajectory sample #${index + 1} is out of time order`,
      );
    }
    if (!VALID_PHASES.has(sample.phase)) {
      throw new InvalidTrajectoryError(
        `trajectory sample #${index + 1} has invalid "phase"`,
      );
    }
    previousT = sample.t;
  });
}

export function trajectoryTimeRange(
  samples: readonly { t: number }[],
): TrajectoryTimeRange {
  if (samples.length === 0) return { start_s: 0, end_s: 0 };
  return {
    start_s: samples[0].t,
    end_s: samples[samples.length - 1].t,
  };
}

export function assertTrajectorySourceContract(source: TrajectorySource): void {
  validateTrajectorySamples(source.samples);
  if (source.sampleCount !== source.samples.length) {
    throw new InvalidTrajectoryError("trajectory source sampleCount drifted");
  }
  const expectedRange = trajectoryTimeRange(source.samples);
  if (
    source.timeRange.start_s !== expectedRange.start_s ||
    source.timeRange.end_s !== expectedRange.end_s
  ) {
    throw new InvalidTrajectoryError("trajectory source timeRange drifted");
  }
}

export function interpolateTrajectoryTick(
  samples: readonly TelemetrySample[],
  t_s: number,
  options: { validate?: boolean } = {},
): TickState | null {
  if (samples.length === 0) return null;
  if (options.validate !== false) validateTrajectorySamples(samples);
  const { i0, i1, frac } = bracketSampleIndices(samples, t_s);
  const a = samples[i0] as PreviewTelemetrySample;
  const b = samples[i1] as PreviewTelemetrySample;
  const nearest = frac >= 0.5 ? b : a;
  return {
    t: Number.isFinite(t_s) ? t_s : a.t,
    sampleIndex0: i0,
    sampleIndex1: i1,
    interpolationFraction: frac,
    pos_ned: vector3At(a.pos_ned, b.pos_ned, frac),
    quat: vector4At(a.quat, b.quat, frac),
    alt: lerp(a.alt, b.alt, frac),
    speed: lerp(a.speed, b.speed, frac),
    vz: lerpOptional(a.vz, b.vz, frac),
    g: lerp(a.g, b.g, frac),
    pitch: lerp(a.pitch, b.pitch, frac),
    roll: lerp(a.roll, b.roll, frac),
    yaw: lerp(a.yaw, b.yaw, frac),
    phase: nearest.phase,
    q: lerp(a.q, b.q, frac),
    thrust: lerp(a.thrust, b.thrust, frac),
    mass: lerpOptional(a.mass, b.mass, frac),
    lat: lerpOptional(a.lat, b.lat, frac),
    lon: lerpOptional(a.lon, b.lon, frac),
    north_m: lerpOptional(a.north_m, b.north_m, frac),
    east_m: lerpOptional(a.east_m, b.east_m, frac),
    mach: lerpOptional(a.mach, b.mach, frac),
    alpha: lerpOptional(a.alpha, b.alpha, frac),
    beta: lerpOptional(a.beta, b.beta, frac),
    omega_body: vector3At(a.omega_body, b.omega_body, frac),
    vel_ned: vector3At(a.vel_ned, b.vel_ned, frac),
    finDeflections: finDeflectionsAt(
      a.fin_deflections,
      b.fin_deflections,
      frac,
    ),
    anySaturated: nearest.any_saturated,
  };
}

export function lerp(a: number, b: number, f: number): number {
  return a + (b - a) * f;
}

function lerpOptional(
  a: number | undefined,
  b: number | undefined,
  f: number,
): number | undefined {
  return a != null && b != null ? lerp(a, b, f) : undefined;
}

function vector3At(
  a: [number, number, number] | undefined,
  b: [number, number, number] | undefined,
  f: number,
): [number, number, number] | undefined {
  if (!a || !b) return undefined;
  return [lerp(a[0], b[0], f), lerp(a[1], b[1], f), lerp(a[2], b[2], f)];
}

function vector4At(
  a: [number, number, number, number] | undefined,
  b: [number, number, number, number] | undefined,
  f: number,
): [number, number, number, number] | undefined {
  if (!a || !b) return undefined;
  return [
    lerp(a[0], b[0], f),
    lerp(a[1], b[1], f),
    lerp(a[2], b[2], f),
    lerp(a[3], b[3], f),
  ];
}

function finDeflectionsAt(
  a: number[] | undefined,
  b: number[] | undefined,
  f: number,
): number[] {
  const aa = a ?? [];
  const bb = b ?? [];
  if (aa.length === 0) return [...bb];
  if (aa.length !== bb.length) return [...(f >= 0.5 ? bb : aa)];
  return aa.map((v, i) => lerp(v, bb[i], f));
}
