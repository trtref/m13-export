import type { ParamSummary } from "@/api/parameters";
import type { SchedulerRatesRequest } from "@/api/sim";

export const SCHEDULER_RATE_IDS = Object.freeze({
  nav_rate_hz: "scheduler.nav_rate_hz",
  guidance_rate_hz: "scheduler.guidance_rate_hz",
  control_rate_hz: "scheduler.control_rate_hz",
  telemetry_rate_hz: "scheduler.telemetry_rate_hz",
  health_rate_hz: "scheduler.health_rate_hz",
} as const);

export type SchedulerRateField = keyof typeof SCHEDULER_RATE_IDS;
export type SchedulerRateParameterId =
  (typeof SCHEDULER_RATE_IDS)[SchedulerRateField];

const SCHEDULER_RATE_FIELDS = Object.freeze(
  Object.keys(SCHEDULER_RATE_IDS) as SchedulerRateField[],
);

const SIM_EXECUTION_RATE_FIELDS = Object.freeze([
  "nav_rate_hz",
  "guidance_rate_hz",
  "control_rate_hz",
] as const);

export class SchedulerRateContractError extends Error {
  readonly issues: readonly string[];

  constructor(issues: readonly string[]) {
    super(`Scheduler ParameterStore contract invalid: ${issues.join("; ")}`);
    this.name = "SchedulerRateContractError";
    this.issues = [...issues];
  }
}

function gcd(a: number, b: number): number {
  let x = Math.abs(a);
  let y = Math.abs(b);
  while (y !== 0) {
    const next = x % y;
    x = y;
    y = next;
  }
  return x;
}

function lcm(a: number, b: number): number {
  return Math.abs(a * b) / gcd(a, b);
}

/**
 * Resolve the five signed scheduler records into the run-wire contract.
 *
 * Missing records, scalar-vs-int drift, missing MDB envelopes, and invalid
 * values are fatal. Callers must never substitute local defaults: doing so
 * would make the visible signed value differ from the value that actually
 * flies.
 */
export function schedulerRatesFromParameterStore(
  get: (id: string) => ParamSummary | undefined,
): SchedulerRatesRequest {
  const issues: string[] = [];
  const values = {} as Record<SchedulerRateField, number>;

  for (const field of SCHEDULER_RATE_FIELDS) {
    const id = SCHEDULER_RATE_IDS[field];
    const row = get(id);
    if (!row) {
      issues.push(`${id}: missing`);
      continue;
    }
    if (row.kind !== "int") {
      issues.push(`${id}: expected MDB int, got ${row.kind}`);
      continue;
    }
    if (
      typeof row.value !== "number" ||
      !Number.isSafeInteger(row.value) ||
      row.value <= 0
    ) {
      issues.push(`${id}: expected positive safe integer, got ${String(row.value)}`);
      continue;
    }
    if (
      row.range === null ||
      row.range.length !== 2 ||
      !row.range.every((bound) => Number.isFinite(bound))
    ) {
      issues.push(`${id}: missing finite MDB range`);
      continue;
    }
    const value = Number(row.value);
    if (value < row.range[0] || value > row.range[1]) {
      issues.push(
        `${id}: value ${value} outside MDB range [${row.range[0]}, ${row.range[1]}]`,
      );
      continue;
    }
    if (row.unit !== "Hz") {
      issues.push(`${id}: expected unit Hz, got ${row.unit || "<empty>"}`);
      continue;
    }
    values[field] = value;
  }

  if (issues.length > 0) {
    throw new SchedulerRateContractError(issues);
  }

  const baseRateHz = SCHEDULER_RATE_FIELDS.reduce(
    (base, field) => lcm(base, values[field]),
    1,
  );
  if (!Number.isSafeInteger(baseRateHz) || baseRateHz > 10_000) {
    throw new SchedulerRateContractError([
      `scheduler LCM base ${baseRateHz} Hz exceeds 10000 Hz`,
    ]);
  }

  return {
    nav_rate_hz: values.nav_rate_hz,
    guidance_rate_hz: values.guidance_rate_hz,
    control_rate_hz: values.control_rate_hz,
    telemetry_rate_hz: values.telemetry_rate_hz,
    health_rate_hz: values.health_rate_hz,
  };
}

/**
 * Keep an operator-selected integration step when it can execute every
 * flight scheduler cadence exactly. Otherwise refine it to the smallest
 * LCM-multiple tick that is at least as fast. The caller must disclose and
 * reconfirm the refined step; this helper only computes it.
 */
export function schedulerCompatibleDtS(
  requestedDtS: number,
  rates: SchedulerRatesRequest,
): number {
  if (!Number.isFinite(requestedDtS) || requestedDtS <= 0) {
    throw new SchedulerRateContractError([
      `integration dt must be finite and positive, got ${requestedDtS}`,
    ]);
  }

  const requestedTickRateHz = 1 / requestedDtS;
  const isCompatible = SIM_EXECUTION_RATE_FIELDS.every((field) => {
    const rate = rates[field];
    const ratio = requestedTickRateHz / rate;
    return (
      rate <= requestedTickRateHz + 1e-9 &&
      Math.abs(ratio - Math.round(ratio)) <= 1e-9
    );
  });
  if (isCompatible) return requestedDtS;

  const baseRateHz = SCHEDULER_RATE_FIELDS.reduce(
    (base, field) => lcm(base, rates[field]),
    1,
  );
  const multiplier = Math.max(
    1,
    Math.ceil((requestedTickRateHz - 1e-9) / baseRateHz),
  );
  return 1 / (baseRateHz * multiplier);
}
