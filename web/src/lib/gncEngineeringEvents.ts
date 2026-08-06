// SPDX-License-Identifier: Apache-2.0
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";
import { closestSampleIndex } from "@/lib/telemetry-index";
import type { GncChartId, GncChartPage } from "@/lib/gncChartContracts";
import type { GncTimeBasis } from "@/types/gncOperatorInterface";

export type GncEngineeringEventCategory =
  | "landmark"
  | "difference"
  | "transition";

export type GncEngineeringEventKind =
  | "max-q"
  | "peak-g"
  | "max-fin-activity"
  | "max-altitude-difference"
  | "phase-transition"
  | "stage-transition"
  | "saturation-onset"
  | "terminal-entry"
  | "impact"
  | "guidance-mode-transition"
  | "control-mode-transition"
  | "limit-crossing"
  | "cpa"
  | "target-reach"
  | "end-state";

export type GncEngineeringEventDomain =
  | "landmark"
  | "comparison"
  | "flight_phase"
  | "guidance_mode"
  | "control_mode"
  | "limit"
  | "stage"
  | "end_state";

export type GncEngineeringEventChartId = GncChartId;
export type GncEngineeringEventChartPage = GncChartPage;

export type GncEngineeringEventProvenance =
  | "backend-peak-nearest-published"
  | "displayed-samples"
  | "nearest-time-no-interpolation"
  | "published-phase"
  | "published-stage-index"
  | "gnc-trace"
  | "published-samples"
  | "backend-impact-event"
  | "guidance-program-effective"
  | "gnc-guidance-mode"
  | "gnc-control-diagnostic-kind"
  | "configured-limit-crossing"
  | "backend-cpa"
  | "backend-target-reach"
  | "backend-end-state";

export type GncEngineeringEventRun = "current" | "reference";

export interface GncEngineeringEvent {
  id: string;
  kind: GncEngineeringEventKind;
  category: GncEngineeringEventCategory;
  domain: GncEngineeringEventDomain;
  timeS: number;
  chartId: GncEngineeringEventChartId;
  chartPage: GncEngineeringEventChartPage;
  provenance: GncEngineeringEventProvenance;
  value: number | null;
  unit: string | null;
  decimals: number;
  currentSampleIndex?: number;
  currentSampleTimeS?: number;
  referenceSampleTimeS?: number;
  fromPhase?: string;
  toPhase?: string;
  run: GncEngineeringEventRun;
  runIdentity: string;
  timeBasis: GncTimeBasis;
  sourceDisclosure: string;
  fromMode?: string;
  toMode?: string;
  limitName?: "g-load" | "dynamic-pressure";
  endStateKind?: "ground_impact" | "target_intercept" | "failed" | "horizon";
}

export interface GncEngineeringEventResult {
  events: GncEngineeringEvent[];
  omittedTransitionCount: number;
}

export const MAX_RENDERED_PHASE_TRANSITIONS = 8;
export const MAX_RENDERED_DIAGNOSTIC_REPEATS = 8;

const KIND_PRIORITY: Record<GncEngineeringEventKind, number> = {
  "max-q": 0,
  "peak-g": 1,
  "max-fin-activity": 2,
  "max-altitude-difference": 3,
  "phase-transition": 4,
  "stage-transition": 5,
  "saturation-onset": 6,
  "terminal-entry": 7,
  impact: 8,
  "guidance-mode-transition": 9,
  "control-mode-transition": 10,
  "limit-crossing": 11,
  cpa: 12,
  "target-reach": 13,
  "end-state": 14,
};

const PROVENANCE_DISCLOSURE: Record<GncEngineeringEventProvenance, string> = {
  "backend-peak-nearest-published":
    "Backend full-rate peak anchored to the nearest published sample.",
  "displayed-samples": "Derived from published display samples.",
  "nearest-time-no-interpolation":
    "Current/reference nearest-time comparison without interpolation.",
  "published-phase": "Published flight-phase category on this sample.",
  "published-stage-index":
    "Backend-retained stage transition sample; subtype not asserted.",
  "gnc-trace": "Closed-loop GNC trace transition.",
  "published-samples": "Published trajectory transition.",
  "backend-impact-event": "Backend ground-impact event.",
  "guidance-program-effective":
    "Backend effective guidance-program activation.",
  "gnc-guidance-mode": "Published closed-loop guidance-mode transition.",
  "gnc-control-diagnostic-kind":
    "Published closed-loop controller diagnostic-kind transition.",
  "configured-limit-crossing":
    "First published sample strictly beyond the backend-authored limit.",
  "backend-cpa": "Backend closest-point-of-approach report.",
  "backend-target-reach": "Backend first target-radius reach report.",
  "backend-end-state": "Backend end-of-run discriminator.",
};

function deterministicDatasetIdentity(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
): string {
  const finiteTimes = dataset.samples
    .map((sample) => sample.t)
    .filter(finiteNumber);
  const first = finiteTimes[0] ?? 0;
  const last = finiteTimes.at(-1) ?? dataset.meta.durationSec ?? 0;
  return `${run}:samples:${dataset.samples.length}:${first.toFixed(9)}:${last.toFixed(9)}`;
}

function eventAuthority(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  provenance: GncEngineeringEventProvenance,
  runIdentity?: string,
): Pick<
  GncEngineeringEvent,
  "run" | "runIdentity" | "timeBasis" | "sourceDisclosure"
> {
  return {
    run,
    runIdentity: runIdentity ?? deterministicDatasetIdentity(dataset, run),
    timeBasis: "simulation_elapsed",
    sourceDisclosure: PROVENANCE_DISCLOSURE[provenance],
  };
}

const CANONICAL_PHASES = new Set<TelemetrySample["phase"]>([
  "preflight",
  "boost",
  "coast",
  "apogee",
  "terminal",
  "safe",
]);

/**
 * Shared published-phase validity contract for every operator-facing GNC
 * explanation. Keeping the canonical set here prevents the event strip and
 * moment inspector from silently disagreeing about phase identity.
 */
export function isCanonicalFlightPhase(
  phase: unknown,
): phase is TelemetrySample["phase"] {
  return CANONICAL_PHASES.has(phase as TelemetrySample["phase"]);
}

interface PeakCandidate {
  sample: TelemetrySample;
  sampleIndex: number;
  value: number;
}

function finiteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function earlierCandidate(
  candidate: PeakCandidate,
  incumbent: PeakCandidate,
): boolean {
  if (candidate.sample.t !== incumbent.sample.t) {
    return candidate.sample.t < incumbent.sample.t;
  }
  return candidate.sampleIndex < incumbent.sampleIndex;
}

function finiteArgmax(
  samples: ReadonlyArray<TelemetrySample>,
  read: (sample: TelemetrySample) => number | null,
): PeakCandidate | null {
  let best: PeakCandidate | null = null;
  samples.forEach((sample, sampleIndex) => {
    if (!finiteNumber(sample.t)) return;
    const value = read(sample);
    if (value === null || !finiteNumber(value)) return;
    const candidate = { sample, sampleIndex, value };
    if (
      best === null ||
      value > best.value ||
      (value === best.value && earlierCandidate(candidate, best))
    ) {
      best = candidate;
    }
  });
  return best;
}

function validMaxQIndex(
  samples: ReadonlyArray<TelemetrySample>,
  value: unknown,
): number | null {
  if (!Number.isInteger(value)) return null;
  const index = value as number;
  if (index < 0 || index >= samples.length) return null;
  const sample = samples[index];
  return sample && finiteNumber(sample.t) && finiteNumber(sample.q)
    ? index
    : null;
}

function deriveMaxQ(
  dataset: TelemetryDataset,
  runIdentity?: string,
): GncEngineeringEvent | null {
  if (dataset.meta.reliable === false || !finiteNumber(dataset.meta.max_q_pa)) {
    return null;
  }
  const indexed = validMaxQIndex(dataset.samples, dataset.meta.maxQIndex);
  const fallback = finiteArgmax(dataset.samples, (sample) =>
    finiteNumber(sample.q) ? sample.q : null,
  );
  const sampleIndex = indexed ?? fallback?.sampleIndex;
  const sample =
    sampleIndex === undefined ? undefined : dataset.samples[sampleIndex];
  if (!sample || !finiteNumber(sample.t)) return null;
  return {
    id: "max-q",
    kind: "max-q",
    category: "landmark",
    domain: "landmark",
    timeS: sample.t,
    chartId: "environment",
    chartPage: "aero",
    provenance: "backend-peak-nearest-published",
    value: dataset.meta.max_q_pa / 1000,
    unit: "kPa",
    decimals: 2,
    currentSampleIndex: sampleIndex,
    currentSampleTimeS: sample.t,
    ...eventAuthority(
      dataset,
      "current",
      "backend-peak-nearest-published",
      runIdentity,
    ),
  };
}

function derivePeakG(
  dataset: TelemetryDataset,
  runIdentity?: string,
): GncEngineeringEvent | null {
  if (dataset.meta.reliable === false || !finiteNumber(dataset.meta.maxG)) {
    return null;
  }
  const peak = finiteArgmax(dataset.samples, (sample) =>
    finiteNumber(sample.g) ? sample.g : null,
  );
  if (!peak) return null;
  return {
    id: "peak-g",
    kind: "peak-g",
    category: "landmark",
    domain: "landmark",
    timeS: peak.sample.t,
    chartId: "accel",
    chartPage: "overview",
    provenance: "backend-peak-nearest-published",
    value: dataset.meta.maxG,
    unit: "g",
    decimals: 2,
    currentSampleIndex: peak.sampleIndex,
    currentSampleTimeS: peak.sample.t,
    ...eventAuthority(
      dataset,
      "current",
      "backend-peak-nearest-published",
      runIdentity,
    ),
  };
}

function maxFiniteFinMagnitudeRad(sample: TelemetrySample): number | null {
  if (!Array.isArray(sample.fin_deflections)) return null;
  let result: number | null = null;
  for (const value of sample.fin_deflections) {
    if (!finiteNumber(value)) continue;
    const magnitude = Math.abs(value);
    result = result === null ? magnitude : Math.max(result, magnitude);
  }
  return result;
}

function deriveMaxFinActivity(
  dataset: TelemetryDataset,
  runIdentity?: string,
): GncEngineeringEvent | null {
  const peak = finiteArgmax(dataset.samples, maxFiniteFinMagnitudeRad);
  if (!peak) return null;
  return {
    id: "max-fin-activity",
    kind: "max-fin-activity",
    category: "landmark",
    domain: "landmark",
    timeS: peak.sample.t,
    chartId: "fins",
    chartPage: "gnc",
    provenance: "displayed-samples",
    value: (peak.value * 180) / Math.PI,
    unit: "deg",
    decimals: 2,
    currentSampleIndex: peak.sampleIndex,
    currentSampleTimeS: peak.sample.t,
    ...eventAuthority(dataset, "current", "displayed-samples", runIdentity),
  };
}

function deriveMaxAltitudeDifference(
  current: TelemetryDataset,
  reference: TelemetryDataset | null,
  runIdentity?: string,
): GncEngineeringEvent | null {
  if (!reference) return null;
  const finiteReference = reference.samples.filter(
    (sample) => finiteNumber(sample.t) && finiteNumber(sample.alt),
  );
  if (finiteReference.length === 0) return null;

  let best: {
    currentSample: TelemetrySample;
    referenceSample: TelemetrySample;
    currentIndex: number;
    deltaM: number;
  } | null = null;
  for (
    let currentIndex = 0;
    currentIndex < current.samples.length;
    currentIndex += 1
  ) {
    const currentSample = current.samples[currentIndex]!;
    if (!finiteNumber(currentSample.t) || !finiteNumber(currentSample.alt)) {
      continue;
    }
    const referenceSample =
      finiteReference[closestSampleIndex(finiteReference, currentSample.t)];
    if (!referenceSample) continue;
    const deltaM = currentSample.alt - referenceSample.alt;
    if (!finiteNumber(deltaM)) continue;
    if (
      best === null ||
      Math.abs(deltaM) > Math.abs(best.deltaM) ||
      (Math.abs(deltaM) === Math.abs(best.deltaM) &&
        (currentSample.t < best.currentSample.t ||
          (currentSample.t === best.currentSample.t &&
            currentIndex < best.currentIndex)))
    ) {
      best = { currentSample, referenceSample, currentIndex, deltaM };
    }
  }
  if (!best) return null;
  return {
    id: "max-altitude-difference",
    kind: "max-altitude-difference",
    category: "difference",
    domain: "comparison",
    timeS: best.currentSample.t,
    chartId: "range-altitude",
    chartPage: "overview",
    provenance: "nearest-time-no-interpolation",
    value: best.deltaM,
    unit: "m",
    decimals: 1,
    currentSampleIndex: best.currentIndex,
    currentSampleTimeS: best.currentSample.t,
    referenceSampleTimeS: best.referenceSample.t,
    ...eventAuthority(
      current,
      "current",
      "nearest-time-no-interpolation",
      runIdentity,
    ),
  };
}

function derivePhaseTransitions(
  dataset: TelemetryDataset,
  runIdentity?: string,
): {
  events: GncEngineeringEvent[];
  omittedCount: number;
} {
  const transitions: GncEngineeringEvent[] = [];
  let previousPhase: TelemetrySample["phase"] | null = null;
  dataset.samples.forEach((sample, sampleIndex) => {
    if (!finiteNumber(sample.t) || !isCanonicalFlightPhase(sample.phase)) {
      return;
    }
    if (previousPhase !== null && sample.phase !== previousPhase) {
      transitions.push({
        id: `phase-transition-${sampleIndex}-${previousPhase}-${sample.phase}`,
        kind: "phase-transition",
        category: "transition",
        domain: "flight_phase",
        timeS: sample.t,
        chartId: "accel",
        chartPage: "overview",
        provenance: "published-phase",
        value: null,
        unit: null,
        decimals: 0,
        currentSampleIndex: sampleIndex,
        currentSampleTimeS: sample.t,
        fromPhase: previousPhase,
        toPhase: sample.phase,
        ...eventAuthority(dataset, "current", "published-phase", runIdentity),
      });
    }
    previousPhase = sample.phase;
  });
  return {
    events: transitions.slice(0, MAX_RENDERED_PHASE_TRANSITIONS),
    omittedCount: Math.max(
      0,
      transitions.length - MAX_RENDERED_PHASE_TRANSITIONS,
    ),
  };
}

export function deriveGncEngineeringEvents(
  current: TelemetryDataset | null,
  reference: TelemetryDataset | null,
  currentRunIdentity?: string,
): GncEngineeringEventResult {
  if (!current || current.samples.length === 0) {
    return { events: [], omittedTransitionCount: 0 };
  }
  const transitions = derivePhaseTransitions(current, currentRunIdentity);
  const candidates = [
    deriveMaxQ(current, currentRunIdentity),
    derivePeakG(current, currentRunIdentity),
    deriveMaxFinActivity(current, currentRunIdentity),
    deriveMaxAltitudeDifference(current, reference, currentRunIdentity),
    ...transitions.events,
  ].filter((event): event is GncEngineeringEvent => event !== null);

  candidates.sort(
    (left, right) =>
      left.timeS - right.timeS ||
      KIND_PRIORITY[left.kind] - KIND_PRIORITY[right.kind] ||
      (left.id < right.id ? -1 : left.id > right.id ? 1 : 0),
  );
  return {
    events: candidates,
    omittedTransitionCount: transitions.omittedCount,
  };
}

function diagnosticEvent(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  kind: Extract<
    GncEngineeringEventKind,
    "stage-transition" | "saturation-onset" | "terminal-entry" | "impact"
  >,
  timeS: number,
  provenance: GncEngineeringEventProvenance,
  sequence: number,
  runIdentity?: string,
): GncEngineeringEvent {
  const domain: GncEngineeringEventDomain =
    kind === "stage-transition"
      ? "stage"
      : kind === "saturation-onset"
        ? "limit"
        : kind === "terminal-entry"
          ? "flight_phase"
          : "end_state";
  return {
    id: `${run}-${kind}-${sequence}-${timeS.toFixed(9)}`,
    kind,
    category: kind === "impact" ? "landmark" : "transition",
    domain,
    timeS,
    chartId: kind === "saturation-onset" ? "fins" : "accel",
    chartPage: "gnc",
    provenance,
    value: null,
    unit: null,
    decimals: 0,
    ...eventAuthority(dataset, run, provenance, runIdentity),
  };
}

function deriveStageEvents(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  runIdentity?: string,
): GncEngineeringEvent[] {
  const uniqueIndices = Array.from(
    new Set(
      (dataset.meta.stageEventIndices ?? []).filter(
        (index) =>
          Number.isInteger(index) &&
          index >= 0 &&
          index < dataset.samples.length,
      ),
    ),
  ).sort((left, right) => left - right);
  return uniqueIndices.flatMap((sampleIndex, sequence) => {
    const timeS = dataset.samples[sampleIndex]?.t;
    return finiteNumber(timeS)
      ? [
          diagnosticEvent(
            dataset,
            run,
            "stage-transition",
            timeS,
            "published-stage-index",
            sequence,
            runIdentity,
          ),
        ]
      : [];
  });
}

function risingEdges<T>(
  rows: ReadonlyArray<T>,
  time: (row: T) => unknown,
  active: (row: T) => boolean,
): number[] {
  const times: number[] = [];
  let previous = false;
  for (const row of rows) {
    const current = active(row);
    const timeS = time(row);
    if (current && !previous && finiteNumber(timeS)) times.push(timeS);
    previous = current;
  }
  return times;
}

function deriveSaturationEvents(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  runIdentity?: string,
): { events: GncEngineeringEvent[]; omittedCount: number } {
  const trace = dataset.gncTrace ?? [];
  const usesTrace = trace.some(
    (row) =>
      finiteNumber(row.t) &&
      typeof (row as { sat_flag?: unknown }).sat_flag === "boolean",
  );
  const times = usesTrace
    ? risingEdges(
        trace,
        (row) => row.t,
        (row) => row.sat_flag === true,
      )
    : risingEdges(
        dataset.samples,
        (row) => row.t,
        (row) => row.any_saturated === true,
      );
  const visible = times.slice(0, MAX_RENDERED_DIAGNOSTIC_REPEATS);
  return {
    events: visible.map((timeS, sequence) =>
      diagnosticEvent(
        dataset,
        run,
        "saturation-onset",
        timeS,
        usesTrace ? "gnc-trace" : "published-samples",
        sequence,
        runIdentity,
      ),
    ),
    omittedCount: Math.max(0, times.length - visible.length),
  };
}

function deriveTerminalEntry(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  runIdentity?: string,
): GncEngineeringEvent | null {
  for (let index = 1; index < dataset.samples.length; index += 1) {
    const previous = dataset.samples[index - 1];
    const sample = dataset.samples[index];
    if (
      previous?.phase !== "terminal" &&
      sample?.phase === "terminal" &&
      finiteNumber(sample.t)
    ) {
      return diagnosticEvent(
        dataset,
        run,
        "terminal-entry",
        sample.t,
        "published-phase",
        0,
        runIdentity,
      );
    }
  }
  return null;
}

function deriveImpact(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  runIdentity?: string,
): GncEngineeringEvent | null {
  const impact = dataset.meta.impactEvent;
  return impact?.kind === "ground_impact" && finiteNumber(impact.t_s)
    ? diagnosticEvent(
        dataset,
        run,
        "impact",
        impact.t_s,
        "backend-impact-event",
        0,
        runIdentity,
      )
    : null;
}

/**
 * Operator-grade diagnostic events for one run. These intentionally use only
 * published event evidence and never infer stage subtypes, terminal guidance,
 * or impact from the final sample.
 */
export function deriveGncDiagnosticEvents(
  dataset: TelemetryDataset | null,
  run: GncEngineeringEventRun,
  runIdentity?: string,
): GncEngineeringEventResult {
  if (!dataset) return { events: [], omittedTransitionCount: 0 };
  const saturation = deriveSaturationEvents(dataset, run, runIdentity);
  const terminalEntry = deriveTerminalEntry(dataset, run, runIdentity);
  const impact = deriveImpact(dataset, run, runIdentity);
  const events = [
    ...deriveStageEvents(dataset, run, runIdentity),
    ...saturation.events,
    ...(terminalEntry ? [terminalEntry] : []),
    ...(impact ? [impact] : []),
  ];
  events.sort(
    (left, right) =>
      left.timeS - right.timeS ||
      KIND_PRIORITY[left.kind] - KIND_PRIORITY[right.kind] ||
      left.id.localeCompare(right.id),
  );
  return {
    events,
    omittedTransitionCount: saturation.omittedCount,
  };
}

export interface GncUnifiedEventOptions {
  readonly currentRunIdentity?: string;
  readonly referenceRunIdentity?: string;
  readonly limits?: {
    readonly gLoad?: {
      readonly g_load_max_configured: number;
    } | null;
    readonly envelope?: {
      readonly max_q_pa_configured: number;
    } | null;
  } | null;
}

function modeEvent(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  runIdentity: string | undefined,
  kind: "guidance-mode-transition" | "control-mode-transition",
  timeS: number,
  sequence: number,
  fromMode: string | undefined,
  toMode: string,
  provenance:
    | "guidance-program-effective"
    | "gnc-guidance-mode"
    | "gnc-control-diagnostic-kind",
): GncEngineeringEvent {
  const guidance = kind === "guidance-mode-transition";
  return {
    id: `${run}-${kind}-${sequence}-${timeS.toFixed(9)}-${toMode}`,
    kind,
    category: "transition",
    domain: guidance ? "guidance_mode" : "control_mode",
    timeS,
    chartId: guidance ? "program-timeline" : "controller-diag",
    chartPage: guidance ? "terminal" : "diag",
    provenance,
    value: null,
    unit: null,
    decimals: 0,
    fromMode,
    toMode,
    ...eventAuthority(dataset, run, provenance, runIdentity),
  };
}

function deriveGuidanceModeEvents(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  runIdentity?: string,
): GncEngineeringEvent[] {
  const effective = dataset.meta.guidanceProgramEffective;
  const activated = (effective?.segments ?? [])
    .filter(
      (segment) =>
        finiteNumber(segment.activated_at_s) &&
        typeof segment.law_id === "string" &&
        segment.law_id.length > 0,
    )
    .slice()
    .sort(
      (left, right) =>
        left.activated_at_s! - right.activated_at_s! ||
        left.index - right.index,
    );
  if (activated.length > 0 && effective?.source !== "single_law_default") {
    return activated.map((segment, sequence) =>
      modeEvent(
        dataset,
        run,
        runIdentity,
        "guidance-mode-transition",
        segment.activated_at_s!,
        sequence,
        activated[sequence - 1]?.law_id,
        segment.law_id,
        "guidance-program-effective",
      ),
    );
  }

  const events: GncEngineeringEvent[] = [];
  let previous: number | null = null;
  for (const row of dataset.gncTrace ?? []) {
    const mode = row.guidance?.mode;
    if (!finiteNumber(row.t) || !Number.isInteger(mode)) continue;
    if (previous !== null && mode !== previous) {
      events.push(
        modeEvent(
          dataset,
          run,
          runIdentity,
          "guidance-mode-transition",
          row.t,
          events.length,
          `mode ${previous}`,
          `mode ${mode}`,
          "gnc-guidance-mode",
        ),
      );
    }
    previous = mode;
  }
  return events;
}

function deriveControlModeEvents(
  dataset: TelemetryDataset,
  run: GncEngineeringEventRun,
  runIdentity?: string,
): GncEngineeringEvent[] {
  const events: GncEngineeringEvent[] = [];
  let previous: number | null = null;
  for (const row of dataset.gncTrace ?? []) {
    const mode = row.control?.diagnostic_kind;
    if (!finiteNumber(row.t) || !Number.isInteger(mode)) continue;
    if (previous !== null && mode !== previous) {
      events.push(
        modeEvent(
          dataset,
          run,
          runIdentity,
          "control-mode-transition",
          row.t,
          events.length,
          `controller ${previous}`,
          `controller ${mode}`,
          "gnc-control-diagnostic-kind",
        ),
      );
    }
    previous = mode;
  }
  return events;
}

function firstLimitCrossing(
  dataset: TelemetryDataset,
  runIdentity: string | undefined,
  limitName: "g-load" | "dynamic-pressure",
  configured: number | undefined,
): GncEngineeringEvent | null {
  if (!finiteNumber(configured) || configured <= 0) return null;
  const sampleIndex = dataset.samples.findIndex((sample) => {
    const value = limitName === "g-load" ? sample.g : sample.q;
    return finiteNumber(sample.t) && finiteNumber(value) && value > configured;
  });
  if (sampleIndex < 0) return null;
  const sample = dataset.samples[sampleIndex]!;
  const rawValue = limitName === "g-load" ? sample.g : sample.q;
  const dynamicPressure = limitName === "dynamic-pressure";
  return {
    id: `current-limit-crossing-${limitName}-${sampleIndex}-${sample.t.toFixed(9)}`,
    kind: "limit-crossing",
    category: "transition",
    domain: "limit",
    timeS: sample.t,
    chartId: dynamicPressure ? "environment" : "accel",
    chartPage: dynamicPressure ? "aero" : "overview",
    provenance: "configured-limit-crossing",
    value: dynamicPressure ? rawValue / 1000 : rawValue,
    unit: dynamicPressure ? "kPa" : "g",
    decimals: 2,
    currentSampleIndex: sampleIndex,
    currentSampleTimeS: sample.t,
    limitName,
    ...eventAuthority(
      dataset,
      "current",
      "configured-limit-crossing",
      runIdentity,
    ),
  };
}

function deriveTerminalReportEvents(
  dataset: TelemetryDataset,
  runIdentity?: string,
): GncEngineeringEvent[] {
  const events: GncEngineeringEvent[] = [];
  if (
    finiteNumber(dataset.meta.timeOfCpaS) &&
    finiteNumber(dataset.meta.missDistanceM)
  ) {
    events.push({
      id: `current-cpa-${dataset.meta.timeOfCpaS.toFixed(9)}`,
      kind: "cpa",
      category: "landmark",
      domain: "end_state",
      timeS: dataset.meta.timeOfCpaS,
      chartId: "min-range",
      chartPage: "terminal",
      provenance: "backend-cpa",
      value: dataset.meta.missDistanceM,
      unit: "m",
      decimals: 2,
      ...eventAuthority(dataset, "current", "backend-cpa", runIdentity),
    });
  }
  if (
    dataset.meta.targetReached === true &&
    finiteNumber(dataset.meta.timeOfTargetReachS)
  ) {
    events.push({
      id: `current-target-reach-${dataset.meta.timeOfTargetReachS.toFixed(9)}`,
      kind: "target-reach",
      category: "landmark",
      domain: "end_state",
      timeS: dataset.meta.timeOfTargetReachS,
      chartId: "min-range",
      chartPage: "terminal",
      provenance: "backend-target-reach",
      value: finiteNumber(dataset.meta.rangeAtTargetReachM)
        ? dataset.meta.rangeAtTargetReachM
        : null,
      unit: "m",
      decimals: 2,
      ...eventAuthority(
        dataset,
        "current",
        "backend-target-reach",
        runIdentity,
      ),
    });
  }
  const end = dataset.meta.impactEvent;
  if (end && finiteNumber(end.t_s)) {
    events.push({
      id: `current-end-state-${end.kind}-${end.t_s.toFixed(9)}`,
      kind: "end-state",
      category: "landmark",
      domain: "end_state",
      timeS: end.t_s,
      chartId: end.kind === "target_intercept" ? "min-range" : "range-altitude",
      chartPage: end.kind === "target_intercept" ? "terminal" : "overview",
      provenance: "backend-end-state",
      value: finiteNumber(end.altitude_m) ? end.altitude_m : null,
      unit: "m",
      decimals: 1,
      endStateKind: end.kind,
      ...eventAuthority(dataset, "current", "backend-end-state", runIdentity),
    });
  }
  return events;
}

function eventDeduplicationKey(event: GncEngineeringEvent): string {
  return [
    event.run,
    event.domain,
    event.kind,
    event.timeS.toFixed(9),
    event.fromPhase ?? "",
    event.toPhase ?? "",
    event.fromMode ?? "",
    event.toMode ?? "",
    event.limitName ?? "",
    event.endStateKind ?? "",
  ].join("|");
}

/**
 * One stable operator timeline across engineering landmarks and typed
 * diagnostic evidence. Unsupported claims are omitted instead of inferred.
 */
export function deriveGncUnifiedEvents(
  current: TelemetryDataset | null,
  reference: TelemetryDataset | null,
  options: GncUnifiedEventOptions = {},
): GncEngineeringEventResult {
  if (!current) return { events: [], omittedTransitionCount: 0 };
  const engineering = deriveGncEngineeringEvents(
    current,
    reference,
    options.currentRunIdentity,
  );
  const currentDiagnostic = deriveGncDiagnosticEvents(
    current,
    "current",
    options.currentRunIdentity,
  );
  const referenceDiagnostic = deriveGncDiagnosticEvents(
    reference,
    "reference",
    options.referenceRunIdentity,
  );
  const candidates = [
    ...engineering.events,
    ...currentDiagnostic.events.filter(
      (event) =>
        event.kind !== "terminal-entry" ||
        !engineering.events.some(
          (candidate) =>
            candidate.kind === "phase-transition" &&
            candidate.toPhase === "terminal" &&
            candidate.timeS === event.timeS,
        ),
    ),
    ...referenceDiagnostic.events,
    ...deriveGuidanceModeEvents(current, "current", options.currentRunIdentity),
    ...deriveControlModeEvents(current, "current", options.currentRunIdentity),
    firstLimitCrossing(
      current,
      options.currentRunIdentity,
      "g-load",
      options.limits?.gLoad?.g_load_max_configured,
    ),
    firstLimitCrossing(
      current,
      options.currentRunIdentity,
      "dynamic-pressure",
      options.limits?.envelope?.max_q_pa_configured,
    ),
    ...deriveTerminalReportEvents(current, options.currentRunIdentity),
  ].filter((event): event is GncEngineeringEvent => event !== null);

  const deduplicated = new Map<string, GncEngineeringEvent>();
  for (const event of candidates) {
    const key = eventDeduplicationKey(event);
    if (!deduplicated.has(key)) deduplicated.set(key, event);
  }
  const events = [...deduplicated.values()].sort(
    (left, right) =>
      left.timeS - right.timeS ||
      KIND_PRIORITY[left.kind] - KIND_PRIORITY[right.kind] ||
      left.id.localeCompare(right.id),
  );
  return {
    events,
    omittedTransitionCount:
      engineering.omittedTransitionCount +
      currentDiagnostic.omittedTransitionCount +
      referenceDiagnostic.omittedTransitionCount,
  };
}
