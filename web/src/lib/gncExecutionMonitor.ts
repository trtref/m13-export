// SPDX-License-Identifier: Apache-2.0
/**
 * J-GNC-UI-05 §5.11 — execution / service monitoring derivation.
 *
 * Groups the raw timing facts by domain into the drill-down model the
 * `Timing` axis opens on stall / stale / timeout. Pure + deterministic
 * (Rule #20): output is a function of the inputs only, so it is trivially
 * unit-tested.
 *
 * Honesty contract (Rule #36 / §5.11):
 *  - A domain with no facts is `available: false` WITH its reason — never a
 *    value borrowed from another domain.
 *  - `flight_target_wcet` is OMITTED entirely (not even shown as unavailable)
 *    unless it carries traceable target evidence (`targetProfile` +
 *    `runtimeBuildId`) — «لا يظهر flight_target_wcet أصلاً ما لم توجد أدلة
 *    target قابلة للتتبع».
 *  - No percentile is invented: facts are passed through verbatim with their
 *    window + sampleCount so a lone number never appears without context.
 *
 * @req Rule #20 Rule #36
 */
import type {
  GncCurrentRunLifecycleEvent,
  GncExecutionMonitorModel,
  GncServiceSloReport,
  GncTimingDomain,
  GncTimingDomainReport,
  GncTimingFact,
  GncTimingTrigger,
} from "@/types/gncOperatorInterface";
import {
  GNC_CURRENT_RUN_OPERATION,
  GNC_CURRENT_RUN_PERCENTILE_MIN_SAMPLES,
  GNC_CURRENT_RUN_WINDOW_MAX,
} from "@/types/gncOperatorInterface";

export interface GncExecutionMonitorInput {
  readonly trigger: GncTimingTrigger;
  /** All real timing facts, any domain. Facts are grouped, never fabricated. */
  readonly facts: readonly GncTimingFact[];
  /** Reason a domain is unavailable, shown verbatim when it has no facts. */
  readonly unavailableReasons: Readonly<Record<GncTimingDomain, string>>;
  /**
   * Optional authoritative evaluation. Production omits this until an owner,
   * policy version and threshold exist; tests may inject a complete synthetic
   * policy to pin independence from the physical verdict path.
   */
  readonly serviceSloEvaluation?: Exclude<
    GncServiceSloReport,
    { readonly status: "unavailable" }
  >;
}

// Fixed presentation order. `flight_target_wcet` last — it is the one that
// disappears without evidence, so keeping it last avoids a layout jump.
const DOMAIN_ORDER: readonly GncTimingDomain[] = [
  "host_simulation_service",
  "telemetry_transport",
  "browser_render",
  "flight_target_wcet",
];

function factsForDomain(
  facts: readonly GncTimingFact[],
  domain: GncTimingDomain,
): GncTimingFact[] {
  return facts.filter((f) => f.timingDomain === domain);
}

export function deriveGncExecutionMonitor(
  input: GncExecutionMonitorInput,
): GncExecutionMonitorModel {
  const domains: GncTimingDomainReport[] = [];

  for (const domain of DOMAIN_ORDER) {
    const domainFacts = factsForDomain(input.facts, domain);

    if (domain === "flight_target_wcet") {
      // Only ever show WCET when it is backed by traceable target evidence.
      const evidenced = domainFacts.filter(
        (f) => Boolean(f.targetProfile) && Boolean(f.runtimeBuildId),
      );
      if (evidenced.length === 0) continue; // omit the row entirely
      domains.push({
        domain,
        available: true,
        unavailableReason: null,
        facts: evidenced,
      });
      continue;
    }

    if (domainFacts.length > 0) {
      domains.push({
        domain,
        available: true,
        unavailableReason: null,
        facts: domainFacts,
      });
    } else {
      domains.push({
        domain,
        available: false,
        unavailableReason: input.unavailableReasons[domain],
        facts: [],
      });
    }
  }

  return {
    trigger: input.trigger,
    domains,
    anyAvailable: domains.some((d) => d.available),
    serviceSlo: input.serviceSloEvaluation ?? {
      status: "unavailable",
      owner: null,
      version: null,
      threshold: null,
      unit: null,
      reason: null,
    },
  };
}

// ---------------------------------------------------------------------------
// host_simulation_service — real, client-observed run wall-clock aggregation.
//
// The Live Lab already measures each run's wall-clock (`lab.runElapsedSeconds`,
// J-GNC-LIVE-LAB.RUN-PROGRESS). Aggregating a bounded window of those REAL
// measured durations into p50/p95/p99 + a rate is honest: every number is a
// measured latency, echoed with its window + sample count. The `source` string
// is explicit that this is client-observed (includes transport), not a
// service-internal probe — no over-claim (Rule #36).
// ---------------------------------------------------------------------------

const HOST_TIMING_SOURCE =
  "current design-run lifecycle ledger (client-observed host simulation service wall-clock, includes transport)";

function round3(value: number): number {
  return Math.round(value * 1000) / 1000;
}

/** Nearest-rank percentile over an ascending-sorted array (n ≥ 1). */
function percentile(sortedAsc: readonly number[], p: number): number {
  const n = sortedAsc.length;
  const rank = Math.ceil((p / 100) * n) - 1;
  return sortedAsc[Math.min(n - 1, Math.max(0, rank))];
}

/**
 * Build `host_simulation_service` facts from the store-owned, bounded
 * per-dispatch lifecycle ledger.
 *
 * Percentiles are deliberately absent until the declared population is
 * complete (20 settled dispatches). Counts remain available immediately.
 * Rates exist only when the exact lifecycle window has a positive wall-clock
 * denominator; a zero/invalid denominator never becomes a misleading zero.
 */
export function buildHostServiceTimingFacts(
  lifecycleEvents: readonly GncCurrentRunLifecycleEvent[],
): GncTimingFact[] {
  const window = lifecycleEvents
    .filter(
      (event) =>
        event.operationId === GNC_CURRENT_RUN_OPERATION &&
        Number.isFinite(event.startedAtMs),
    )
    .slice(-GNC_CURRENT_RUN_WINDOW_MAX);
  if (window.length === 0) return [];

  const settled = window.filter(
    (
      event,
    ): event is GncCurrentRunLifecycleEvent & {
      settledAtMs: number;
      durationMs: number;
      outcome: NonNullable<GncCurrentRunLifecycleEvent["outcome"]>;
    } =>
      event.outcome !== null &&
      typeof event.settledAtMs === "number" &&
      Number.isFinite(event.settledAtMs) &&
      typeof event.durationMs === "number" &&
      Number.isFinite(event.durationMs) &&
      event.durationMs >= 0,
  );
  const durations = settled
    .map((event) => event.durationMs / 1000)
    .sort((a, b) => a - b);
  const startedAt = window.map((event) => event.startedAtMs);
  const distinctDispatchTimestamps = [...new Set(startedAt)];
  const settledAt = settled.map((event) => event.settledAtMs);
  const windowStartMs = Math.min(...startedAt);
  const windowEndMs = Math.max(...startedAt, ...settledAt);
  if (!Number.isFinite(windowStartMs) || !Number.isFinite(windowEndMs)) {
    return [];
  }

  const settledCount = settled.length;
  const completedCount = settled.filter(
    (event) => event.outcome === "completed",
  ).length;
  const failedCount = settled.filter(
    (event) => event.outcome === "failed",
  ).length;
  const supersededCancelledCount = settled.filter(
    (event) =>
      event.outcome === "superseded" || event.outcome === "cancelled",
  ).length;
  const percentileWindowComplete =
    settledCount >= GNC_CURRENT_RUN_PERCENTILE_MIN_SAMPLES;
  const base = {
    timingDomain: "host_simulation_service" as const,
    source: HOST_TIMING_SOURCE,
    windowStart: new Date(windowStartMs).toISOString(),
    windowEnd: new Date(windowEndMs).toISOString(),
    sampleCount: settledCount,
    targetProfile: null,
    runtimeBuildId: null,
    sloThreshold: null,
    operationId: GNC_CURRENT_RUN_OPERATION,
    windowMaxDispatches: GNC_CURRENT_RUN_WINDOW_MAX,
    minimumPercentileSamples: GNC_CURRENT_RUN_PERCENTILE_MIN_SAMPLES,
    percentileWindowComplete,
  };

  const facts: GncTimingFact[] = [
    {
      ...base,
      aggregation: "raw",
      unit: "dispatches",
      value: window.length,
      denominator: `rolling window ≤ ${GNC_CURRENT_RUN_WINDOW_MAX} dispatches`,
    },
    {
      ...base,
      aggregation: "raw",
      unit: "settled",
      value: settledCount,
      denominator: `${window.length} dispatched`,
    },
    {
      ...base,
      aggregation: "raw",
      unit: "completed",
      value: completedCount,
      denominator: `${settledCount} settled`,
    },
    {
      ...base,
      aggregation: "raw",
      unit: "failed",
      value: failedCount,
      denominator: `${settledCount} settled`,
    },
    {
      ...base,
      aggregation: "raw",
      unit: "superseded/cancelled",
      value: supersededCancelledCount,
      denominator: `${settledCount} settled`,
    },
  ];

  // Request arrival rate is defined strictly by dispatch timestamps. Never
  // reuse settlement latency as its denominator: one completed request has a
  // duration but no observable inter-dispatch window.
  const dispatchWindowStartMs = Math.min(...distinctDispatchTimestamps);
  const dispatchWindowEndMs = Math.max(...distinctDispatchTimestamps);
  const dispatchSpanMs = dispatchWindowEndMs - dispatchWindowStartMs;
  const dispatchSpanMinutes = dispatchSpanMs / 60000;
  if (
    distinctDispatchTimestamps.length >= 2 &&
    Number.isFinite(dispatchSpanMinutes) &&
    dispatchSpanMinutes > 0
  ) {
    const dispatchRateWindow = {
      windowStart: new Date(dispatchWindowStartMs).toISOString(),
      windowEnd: new Date(dispatchWindowEndMs).toISOString(),
    };
    facts.push({
      ...base,
      ...dispatchRateWindow,
      aggregation: "rate",
      unit: "dispatches/min",
      value: round3(window.length / dispatchSpanMinutes),
      denominator: `${round3(dispatchSpanMs / 1000)} s dispatch timestamp span (max startedAt − min startedAt)`,
    });
    facts.push({
      ...base,
      ...dispatchRateWindow,
      aggregation: "error_rate",
      unit: "superseded+cancelled/min",
      value: round3(
        supersededCancelledCount / dispatchSpanMinutes,
      ),
      denominator: `${round3(dispatchSpanMs / 1000)} s dispatch timestamp span (max startedAt − min startedAt)`,
    });
  }

  if (percentileWindowComplete) {
    facts.push(
      {
        ...base,
        aggregation: "p50",
        unit: "s",
        value: round3(percentile(durations, 50)),
        denominator: `${settledCount} settled lifecycle durations`,
      },
      {
        ...base,
        aggregation: "p95",
        unit: "s",
        value: round3(percentile(durations, 95)),
        denominator: `${settledCount} settled lifecycle durations`,
      },
      {
        ...base,
        aggregation: "p99",
        unit: "s",
        value: round3(percentile(durations, 99)),
        denominator: `${settledCount} settled lifecycle durations`,
      },
    );
  }

  return facts;
}
