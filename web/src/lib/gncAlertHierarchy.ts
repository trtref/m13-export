// SPDX-License-Identifier: Apache-2.0
/**
 * J-GNC-UI-05 §5.12 — operator alert hierarchy.
 *
 * Re-presents ALREADY-published run evidence (`RunResponse.warnings`,
 * `.envelope`, `.g_load`, `.reliable`) as a single severity-ordered list so the
 * operator reads one hierarchy instead of scattered badges. Every alert is
 * grounded in a backend value/limit/source — never an invented threshold
 * (Rule #3 single source of truth, Rule #36). Pure + deterministic: the output
 * is a function of the inputs only (Rule #20), so it is trivially unit-tested.
 *
 * The five tiers (ascending): info < advisory < warning < violation < failure.
 * - failure   : the run itself is untrustworthy (unreliable) or an error-level
 *               advisory escalated it.
 * - violation : a configured envelope / g-load limit was strictly breached
 *               (backend qualification verdict; the run continues).
 * - warning   : reserved for an authoritative approaching-limit signal; not
 *               fabricated from a client-side percentage.
 * - advisory  : Rule #18 / #32 non-blocking advisories (`warn` severity).
 * - info      : informational notes (`info` severity).
 *
 * @req Rule #3 Rule #20 Rule #36
 */
import type { EnvelopeReport, GLoadReport, RunWarning } from "@/api/sim";

export type GncAlertSeverity =
  | "info"
  | "advisory"
  | "warning"
  | "violation"
  | "failure";

export interface GncAlert {
  readonly id: string;
  readonly severity: GncAlertSeverity;
  /** Stable machine code (rule id, or 'unreliable' / 'envelope:*' / 'g_load'). */
  readonly code: string;
  /** Human-readable, single line. */
  readonly message: string;
  readonly value: number | null;
  readonly limit: number | null;
  readonly unit: string | null;
  /** Provenance path, e.g. 'RunResponse.envelope'. */
  readonly source: string;
  readonly timeS: number | null;
}

export interface GncAlertHierarchyInput {
  readonly warnings: readonly RunWarning[];
  readonly envelope: EnvelopeReport | null;
  readonly gLoad: GLoadReport | null;
  readonly reliable: boolean;
  readonly unreliableReason: string | null;
}

const SEVERITY_RANK: Record<GncAlertSeverity, number> = {
  failure: 4,
  violation: 3,
  warning: 2,
  advisory: 1,
  info: 0,
};

export function gncAlertSeverityRank(severity: GncAlertSeverity): number {
  return SEVERITY_RANK[severity];
}

function readNumber(
  details: Record<string, unknown>,
  keys: string[],
): number | null {
  for (const key of keys) {
    const value = details[key];
    if (typeof value === "number" && Number.isFinite(value)) return value;
  }
  return null;
}

function warningSeverity(warning: RunWarning): GncAlertSeverity {
  if (warning.severity === "error") return "failure";
  if (warning.severity === "warn") return "advisory";
  return "info";
}

const ENVELOPE_VIOLATIONS: Record<
  Exclude<EnvelopeReport["violation_reason"], "">,
  { value: keyof EnvelopeReport; limit: keyof EnvelopeReport; unit: string }
> = {
  max_q: {
    value: "peak_q_pa",
    limit: "max_q_pa_configured",
    unit: "Pa",
  },
  geofence_range: {
    value: "peak_range_m",
    limit: "geofence_max_range_m_configured",
    unit: "m",
  },
  geofence_altitude: {
    value: "peak_altitude_m",
    limit: "geofence_max_altitude_m_configured",
    unit: "m",
  },
  geofence_lateral: {
    value: "peak_lateral_m",
    limit: "geofence_lateral_bound_m_configured",
    unit: "m",
  },
};

export function deriveGncAlertHierarchy(
  input: GncAlertHierarchyInput,
): GncAlert[] {
  const alerts: GncAlert[] = [];

  // 1. Run-trust failure — an unreliable numeric run outranks everything.
  if (!input.reliable) {
    alerts.push({
      id: "alert-unreliable",
      severity: "failure",
      code: "unreliable",
      message: input.unreliableReason
        ? `unreliable result: ${input.unreliableReason}`
        : "unreliable result",
      value: null,
      limit: null,
      unit: null,
      source: "RunResponse.reliable",
      timeS: null,
    });
  }

  // 2. Structural-envelope / geofence qualification breach.
  const envelope = input.envelope;
  if (envelope && envelope.violated && envelope.violation_reason !== "") {
    const spec = ENVELOPE_VIOLATIONS[envelope.violation_reason];
    alerts.push({
      id: `alert-envelope-${envelope.violation_reason}`,
      severity: "violation",
      code: `envelope:${envelope.violation_reason}`,
      message: `envelope breach: ${envelope.violation_reason}`,
      value: (envelope[spec.value] as number) ?? null,
      limit: (envelope[spec.limit] as number) ?? null,
      unit: spec.unit,
      source: "RunResponse.envelope",
      timeS: null,
    });
  }

  // 3. g-load qualification breach.
  const gLoad = input.gLoad;
  if (gLoad && gLoad.violated) {
    alerts.push({
      id: "alert-g-load",
      severity: "violation",
      code: "g_load",
      message: "g-load limit breach",
      value: Number.isFinite(gLoad.peak_g_load) ? gLoad.peak_g_load : null,
      limit: Number.isFinite(gLoad.g_load_max_configured)
        ? gLoad.g_load_max_configured
        : null,
      unit: "g",
      source: "RunResponse.g_load",
      timeS: Number.isFinite(gLoad.peak_time_s) ? gLoad.peak_time_s : null,
    });
  }

  // 4. Backend advisories (Rule #18 / #32), mapped by severity.
  input.warnings.forEach((warning, index) => {
    alerts.push({
      id: `alert-warning-${index}-${warning.rule}`,
      severity: warningSeverity(warning),
      code: warning.rule,
      message: warning.message,
      value: readNumber(warning.details, [
        "value",
        "actual",
        "mach",
        "threshold",
      ]),
      limit: readNumber(warning.details, [
        "limit",
        "max",
        "allowed",
        "recommended_value",
      ]),
      unit:
        typeof warning.details.unit === "string" ? warning.details.unit : null,
      source: `RunResponse.warnings (${warning.rule})`,
      timeS: readNumber(warning.details, ["t_s", "time_s", "timeS"]),
    });
  });

  // Stable sort by descending severity rank (preserves insertion order within
  // a tier so the run-trust failure and envelope breach stay first).
  return alerts
    .map((alert, index) => ({ alert, index }))
    .sort(
      (a, b) =>
        SEVERITY_RANK[b.alert.severity] - SEVERITY_RANK[a.alert.severity] ||
        a.index - b.index,
    )
    .map(({ alert }) => alert);
}
