import { describe, expect, it } from "vitest";

import type { ParamSummary } from "@/api/parameters";
import {
  SCHEDULER_RATE_IDS,
  SchedulerRateContractError,
  schedulerCompatibleDtS,
  schedulerRatesFromParameterStore,
} from "@/lib/schedulerRates";

const DEFAULTS = {
  nav_rate_hz: 1000,
  guidance_rate_hz: 100,
  control_rate_hz: 250,
  telemetry_rate_hz: 50,
  health_rate_hz: 10,
} as const;

const RANGES = {
  nav_rate_hz: [1000, 1000],
  guidance_rate_hz: [10, 200],
  control_rate_hz: [250, 250],
  telemetry_rate_hz: [1, 200],
  health_rate_hz: [1, 100],
} as const;

function rows(
  overrides: Partial<Record<keyof typeof DEFAULTS, Partial<ParamSummary>>> = {},
): Map<string, ParamSummary> {
  return new Map(
    (Object.keys(DEFAULTS) as Array<keyof typeof DEFAULTS>).map((field) => {
      const id = SCHEDULER_RATE_IDS[field];
      const row: ParamSummary = {
        id,
        kind: "int",
        value: DEFAULTS[field],
        version: 0,
        dal: "B",
        reload: "warm",
        range: [...RANGES[field]],
        unit: "Hz",
        ...overrides[field],
      };
      return [id, row];
    }),
  );
}

function resolve(source: Map<string, ParamSummary>) {
  return schedulerRatesFromParameterStore((id) => source.get(id));
}

describe("schedulerRatesFromParameterStore", () => {
  it("maps all five signed ParameterStore rows onto RunRequest", () => {
    expect(resolve(rows())).toEqual(DEFAULTS);
  });

  it("fails loud when any required row is absent", () => {
    const source = rows();
    source.delete(SCHEDULER_RATE_IDS.health_rate_hz);
    expect(() => resolve(source)).toThrowError(SchedulerRateContractError);
    expect(() => resolve(source)).toThrow(/scheduler\.health_rate_hz: missing/);
  });

  it("rejects a scalar shadow for an integer MDB rate", () => {
    expect(() =>
      resolve(rows({ guidance_rate_hz: { kind: "scalar" } })),
    ).toThrow(/expected MDB int/);
  });

  it("rejects fractional, out-of-range, and non-Hz records", () => {
    expect(() =>
      resolve(rows({ guidance_rate_hz: { value: 100.5 } })),
    ).toThrow(/positive safe integer/);
    expect(() =>
      resolve(rows({ guidance_rate_hz: { value: 201 } })),
    ).toThrow(/outside MDB range/);
    expect(() =>
      resolve(rows({ guidance_rate_hz: { unit: "kHz" } })),
    ).toThrow(/expected unit Hz/);
  });

  it("rejects scheduler combinations whose bounded LCM exceeds 10 kHz", () => {
    expect(() =>
      resolve(
        rows({
          guidance_rate_hz: { value: 199 },
          telemetry_rate_hz: { value: 197 },
        }),
      ),
    ).toThrow(/LCM base .* exceeds 10000 Hz/);
  });
});

describe("schedulerCompatibleDtS", () => {
  it("refines the legacy 0.01 s step to the 1000 Hz scheduler base", () => {
    expect(schedulerCompatibleDtS(0.01, DEFAULTS)).toBeCloseTo(0.001, 12);
  });

  it("keeps an already-compatible operator step unchanged", () => {
    expect(schedulerCompatibleDtS(0.0005, DEFAULTS)).toBe(0.0005);
  });

  it("uses the bounded 3000 Hz base for a 150 Hz guidance rate", () => {
    const rates = { ...DEFAULTS, guidance_rate_hz: 150 };
    expect(schedulerCompatibleDtS(0.01, rates)).toBeCloseTo(1 / 3000, 12);
  });

  it("rejects non-positive integration steps", () => {
    expect(() => schedulerCompatibleDtS(0, DEFAULTS)).toThrow(
      /integration dt must be finite and positive/,
    );
  });
});
