// SPDX-License-Identifier: Apache-2.0
/**
 * Diagnosis time markers — the bridge between the causal-diagnosis rail
 * (which states onsets in seconds) and every chart on the GNC Live Lab.
 *
 * The rail publishes `sample_time_s` per abnormal subsystem node. Before this
 * module those seconds existed ONLY as prose: no chart carried a mark at the
 * stated instant, so "which subsystem owns the first actionable cause?" could
 * not be answered from the plots. These derivations turn each published onset
 * into a drawable mark on the time axis and a projected point on the
 * range/altitude trajectory (whose x-axis is distance, not time).
 *
 * Pure + side-effect free so the projection and ordering contracts are unit
 * testable without Plotly or a DOM (Rule #23 shared-helper-first, Rule #57
 * frontend-helper adversarial).
 *
 * @req Rule #23 Rule #36 Rule #57 Rule #88 Rule #94 Rule #114
 */
import type {
  SubsystemHealthReportLite,
  SubsystemNodeHealthLite,
  TelemetryDataset,
} from "@/lib/mock-telemetry";
import { closestSampleIndex } from "@/lib/telemetry-index";

export type DiagnosisMarkerStatus = SubsystemNodeHealthLite["status"];

export interface GncDiagnosisTimeMarker {
  /** Backend-published onset (s). Never rounded — the rail prints 3 dp. */
  readonly timeS: number;
  /** Subsystem that owns the onset; used as the annotation label + key. */
  readonly subsystem: SubsystemNodeHealthLite["subsystem"];
  readonly status: DiagnosisMarkerStatus;
  readonly causalRole: SubsystemNodeHealthLite["causal_role"];
}

export interface TrajectoryProjection {
  readonly rangeKm: number;
  readonly altKm: number;
  /** Time of the sample actually used — may differ from the requested time. */
  readonly sampleTimeS: number;
}

/**
 * Severity palette. Deliberately mirrors `STATUS_CLASS` in
 * `GncSubsystemHealthChain.vue` so a mark on a chart carries the SAME hue the
 * operator just read in the rail — a mark whose colour disagreed with its
 * source row would be a Rule #90 origin-stamp violation.
 */
const MARKER_COLOR: Record<DiagnosisMarkerStatus, string> = {
  ok: "rgba(52, 211, 153, 0.75)",
  degraded: "rgba(251, 146, 60, 0.85)",
  warning: "rgba(252, 211, 77, 0.85)",
  failed: "rgba(248, 113, 113, 0.9)",
  inhibited: "rgba(56, 189, 248, 0.85)",
  unavailable: "rgba(148, 163, 184, 0.6)",
};

export function diagnosisMarkerColor(status: DiagnosisMarkerStatus): string {
  return MARKER_COLOR[status] ?? MARKER_COLOR.unavailable;
}

/**
 * Rank used when two subsystems share one instant: the more severe finding
 * owns the label so the drawn annotation never understates the run.
 */
const STATUS_SEVERITY: Record<DiagnosisMarkerStatus, number> = {
  failed: 5,
  degraded: 4,
  warning: 3,
  inhibited: 2,
  unavailable: 1,
  ok: 0,
};

function isAbnormal(node: SubsystemNodeHealthLite): boolean {
  return node.status !== "ok" && node.status !== "unavailable";
}

/**
 * Every abnormal node carrying a finite onset, ordered by time then severity.
 *
 * Two nodes may legitimately share an instant (a sensor rejection and the
 * navigation degradation it causes can land on the same sample). Both are
 * retained — collapsing them would hide a subsystem from the chart while the
 * rail still lists it (Rule #10 consumer reach). Ordering is total and
 * deterministic so the drawn annotation order is reproducible (Rule #20).
 */
export function deriveDiagnosisTimeMarkers(
  report: SubsystemHealthReportLite | null | undefined,
): GncDiagnosisTimeMarker[] {
  const nodes = report?.nodes ?? [];
  return nodes
    .filter(
      (node) =>
        isAbnormal(node) &&
        node.sample_time_s !== null &&
        node.sample_time_s !== undefined &&
        Number.isFinite(node.sample_time_s),
    )
    .map<GncDiagnosisTimeMarker>((node) => ({
      timeS: node.sample_time_s as number,
      subsystem: node.subsystem,
      status: node.status,
      causalRole: node.causal_role,
    }))
    .sort((left, right) => {
      if (left.timeS !== right.timeS) return left.timeS - right.timeS;
      const severity =
        STATUS_SEVERITY[right.status] - STATUS_SEVERITY[left.status];
      if (severity !== 0) return severity;
      return left.subsystem.localeCompare(right.subsystem);
    });
}

/**
 * The earliest published onset — the answer to "what started the deviation?".
 * Returns null when no abnormal node carries a time.
 */
export function firstActionableOnsetS(
  markers: readonly GncDiagnosisTimeMarker[],
): number | null {
  return markers.length > 0 ? markers[0].timeS : null;
}

/**
 * Project an instant onto the range/altitude trajectory.
 *
 * The main chart plots ground-track range on x, so a time cannot be placed by
 * axis lookup the way it can on a `t (s)` chart. The instant is resolved to its
 * nearest telemetry sample and that sample's own (range, altitude) is returned
 * — the mark therefore sits ON the flown path rather than at an interpolated
 * point the vehicle never occupied (Rule #34 estimate ≠ truth). Range matches
 * `trajectoryXY` in the panel: `hypot(north, east)`, metres → km.
 *
 * Returns null when the dataset is empty or the nearest sample lacks a
 * complete finite spatial position — never a silent (0,0) (Rule #13).
 */
export function projectTimeOntoTrajectory(
  dataset: TelemetryDataset | null | undefined,
  timeS: number,
): TrajectoryProjection | null {
  if (!dataset || dataset.samples.length === 0) return null;
  if (!Number.isFinite(timeS)) return null;
  const sample = dataset.samples[closestSampleIndex(dataset.samples, timeS)];
  if (!sample) return null;
  const northM = sample.north_m;
  const eastM = sample.east_m;
  if (
    !Number.isFinite(sample.t) ||
    !Number.isFinite(sample.alt) ||
    !Number.isFinite(northM) ||
    !Number.isFinite(eastM)
  ) {
    return null;
  }
  return {
    rangeKm: Math.hypot(northM as number, eastM as number) / 1000,
    altKm: sample.alt / 1000,
    sampleTimeS: sample.t,
  };
}
