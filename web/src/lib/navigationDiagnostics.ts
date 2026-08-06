import type {
  GncImuDiagnostics,
  GncMeasurementDiagnostics,
  GncTraceSample,
} from "@/lib/mock-telemetry";

export type NavigationPlane = "NE" | "ND" | "ED";
export type NavigationConfidence = "1sigma" | "95";

export interface CovarianceEllipse {
  majorM: number;
  minorM: number;
  angleDeg: number;
  axisX: "N" | "E";
  axisY: "E" | "D";
}

export interface NavigationCounterEvent {
  /** Retained trace-sample time at which the cumulative delta became visible. */
  timeS: number;
  /** Previous retained trace-sample time; individual event times are unknown. */
  intervalStartS: number;
  kind: "accepted" | "rejected" | "imu";
  count: number;
  sensors: string[];
}

const PLANE_INDICES: Record<
  NavigationPlane,
  readonly [number, number, number]
> = {
  NE: [0, 1, 3],
  ND: [0, 2, 5],
  ED: [3, 4, 5],
};

const CONFIDENCE_SCALE_2D: Record<NavigationConfidence, number> = {
  "1sigma": 1,
  "95": Math.sqrt(5.991),
};

export function covarianceEllipse(
  packed: readonly number[] | null | undefined,
  plane: NavigationPlane,
  confidence: NavigationConfidence,
): CovarianceEllipse | null {
  if (
    !packed ||
    packed.length !== 6 ||
    packed.some((value) => !Number.isFinite(value))
  )
    return null;
  const [aaIndex, abIndex, bbIndex] = PLANE_INDICES[plane];
  const aa = packed[aaIndex]!;
  const ab = packed[abIndex]!;
  const bb = packed[bbIndex]!;
  if (aa < 0 || bb < 0 || aa * bb - ab * ab < -1e-10) return null;

  const discriminant = Math.hypot(aa - bb, 2 * ab);
  const lambdaMajor = (aa + bb + discriminant) / 2;
  const lambdaMinor = (aa + bb - discriminant) / 2;
  if (lambdaMinor < -1e-10 || !Number.isFinite(lambdaMajor)) return null;
  const scale = CONFIDENCE_SCALE_2D[confidence];
  const axes =
    plane === "NE" ? ["N", "E"] : plane === "ND" ? ["N", "D"] : ["E", "D"];
  return {
    majorM: Math.sqrt(lambdaMajor) * scale,
    minorM: Math.sqrt(Math.max(0, lambdaMinor)) * scale,
    angleDeg: (Math.atan2(2 * ab, aa - bb) * 90) / Math.PI,
    axisX: axes[0] as "N" | "E",
    axisY: axes[1] as "E" | "D",
  };
}

/**
 * Round a radius up to the next 1-2-5 step so a drawn scale reference lands on
 * a value an operator can read at a glance (0.5 m, not 0.4831 m).
 *
 * Returns null for a non-positive or non-finite input: there is no meaningful
 * scale for an empty plot, and inventing one would put a labelled ring on a
 * picture with nothing in it (Rule #13).
 */
export function niceScaleRadiusM(maxRadiusM: number): number | null {
  if (!Number.isFinite(maxRadiusM) || maxRadiusM <= 0) return null;
  const exponent = Math.floor(Math.log10(maxRadiusM));
  const magnitude = 10 ** exponent;
  const normalized = maxRadiusM / magnitude;
  const step =
    normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10;
  return step * magnitude;
}

/**
 * Metric label for a scale radius, with only as many decimals as the value
 * needs. `0.5 → "0.5"`, `5 → "5"`, `0.05 → "0.05"`.
 */
export function formatScaleRadiusM(radiusM: number): string {
  if (!Number.isFinite(radiusM)) return "—";
  const decimals = Math.max(0, Math.min(4, -Math.floor(Math.log10(radiusM))));
  return radiusM.toFixed(decimals);
}

export function effectiveCadenceHz(
  trace: readonly GncTraceSample[],
  counter: (sample: GncTraceSample) => number | null | undefined,
): number | null {
  if (trace.length < 2) return null;
  const first = trace[0]!;
  const last = trace[trace.length - 1]!;
  const dt = last.t - first.t;
  const start = counter(first);
  const end = counter(last);
  if (!(dt > 0) || !Number.isFinite(start) || !Number.isFinite(end))
    return null;
  const delta = Number(end) - Number(start);
  return delta >= 0 ? delta / dt : null;
}

export function sensorEventTime(
  sensor: GncMeasurementDiagnostics | GncImuDiagnostics | null | undefined,
): number | null {
  if (!sensor?.supported) return null;
  const value =
    "last_sample_time_s" in sensor
      ? sensor.last_sample_time_s
      : sensor.last_attempt_time_s;
  return Number.isFinite(value) && value >= 0 ? value : null;
}

/**
 * Convert authoritative cumulative counters into retained-sample deltas.
 * Multiple physical events between two retained rows remain one aggregate;
 * this function deliberately does not manufacture per-event timestamps.
 */
export function navigationCounterEvents(
  trace: readonly GncTraceSample[],
  startTimeS: number,
  endTimeS: number,
): NavigationCounterEvent[] {
  if (
    trace.length < 2 ||
    !Number.isFinite(startTimeS) ||
    !Number.isFinite(endTimeS) ||
    endTimeS < startTimeS
  )
    return [];
  const events: NavigationCounterEvent[] = [];
  for (let index = 1; index < trace.length; index += 1) {
    const previous = trace[index - 1]!;
    const current = trace[index]!;
    if (current.t < startTimeS || current.t > endTimeS) continue;
    let acceptedCount = 0;
    let rejectedCount = 0;
    const acceptedSensors: string[] = [];
    const rejectedSensors: string[] = [];
    for (const sensor of ["gps", "baro", "mag"] as const) {
      const before = previous.nav[sensor];
      const after = current.nav[sensor];
      const accepted = (after?.accepted ?? 0) - (before?.accepted ?? 0);
      const rejected = (after?.rejected ?? 0) - (before?.rejected ?? 0);
      if (accepted > 0) {
        acceptedCount += accepted;
        acceptedSensors.push(sensor.toUpperCase());
      }
      if (rejected > 0) {
        rejectedCount += rejected;
        rejectedSensors.push(sensor.toUpperCase());
      }
    }
    if (acceptedCount > 0)
      events.push({
        timeS: current.t,
        intervalStartS: previous.t,
        kind: "accepted",
        count: acceptedCount,
        sensors: acceptedSensors,
      });
    if (rejectedCount > 0)
      events.push({
        timeS: current.t,
        intervalStartS: previous.t,
        kind: "rejected",
        count: rejectedCount,
        sensors: rejectedSensors,
      });
    const imuCount =
      (current.nav.imu?.propagated ?? 0) - (previous.nav.imu?.propagated ?? 0);
    if (imuCount > 0)
      events.push({
        timeS: current.t,
        intervalStartS: previous.t,
        kind: "imu",
        count: imuCount,
        sensors: ["IMU"],
      });
  }
  return events;
}
