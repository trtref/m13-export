// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  deriveGncDiagnosticEvents,
  deriveGncEngineeringEvents,
  deriveGncUnifiedEvents,
  MAX_RENDERED_DIAGNOSTIC_REPEATS,
  MAX_RENDERED_PHASE_TRANSITIONS,
} from "@/lib/gncEngineeringEvents";
import type {
  GncTraceSample,
  TelemetryDataset,
  TelemetrySample,
} from "@/lib/mock-telemetry";

function sample(
  t: number,
  overrides: Partial<TelemetrySample> = {},
): TelemetrySample {
  return {
    t,
    alt: 100,
    speed: 200,
    vz: 0,
    g: 1,
    q: 1_000,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "boost",
    ...overrides,
  };
}

function dataset(
  samples: TelemetrySample[],
  meta: Partial<TelemetryDataset["meta"]> = {},
): TelemetryDataset {
  return {
    samples,
    meta: {
      durationSec: samples.at(-1)?.t ?? 0,
      max_q_pa: 50_000,
      maxQIndex: 0,
      maxG: 5,
      ...meta,
    } as TelemetryDataset["meta"],
  };
}

function event(
  result: ReturnType<typeof deriveGncEngineeringEvents>,
  id: string,
) {
  return result.events.find((item) => item.id === id);
}

describe("deriveGncEngineeringEvents", () => {
  it("keeps backend peak values distinct from published cursor times", () => {
    const current = dataset(
      [
        sample(0, { q: 10, g: 1 }),
        sample(3, { q: 20, g: 7 }),
        sample(2, { q: 90, g: 7 }),
      ],
      { max_q_pa: 123_400, maxQIndex: 1, maxG: 9.25 },
    );
    const result = deriveGncEngineeringEvents(current, null);

    expect(event(result, "max-q")).toMatchObject({
      value: 123.4,
      unit: "kPa",
      timeS: 3,
      currentSampleTimeS: 3,
      provenance: "backend-peak-nearest-published",
    });
    expect(event(result, "peak-g")).toMatchObject({
      value: 9.25,
      timeS: 2,
      currentSampleTimeS: 2,
      provenance: "backend-peak-nearest-published",
    });
  });

  it("falls back from an invalid maxQIndex and breaks equal peaks by earliest time", () => {
    const current = dataset(
      [sample(4, { q: 80 }), sample(1, { q: 80 }), sample(2, { q: 10 })],
      { max_q_pa: 81_000, maxQIndex: 99 },
    );
    expect(
      event(deriveGncEngineeringEvents(current, null), "max-q")?.timeS,
    ).toBe(1);

    const sameTime = dataset([sample(1, { q: 80 }), sample(1, { q: 80 })], {
      max_q_pa: 81_000,
      maxQIndex: 99,
    });
    expect(
      event(deriveGncEngineeringEvents(sameTime, null), "max-q")
        ?.currentSampleIndex,
    ).toBe(0);

    const nonFiniteIndexedQ = dataset(
      [
        sample(0, { q: 10 }),
        sample(1, { q: Number.NaN }),
        sample(2, { q: 90 }),
      ],
      { max_q_pa: 91_000, maxQIndex: 1 },
    );
    expect(
      event(deriveGncEngineeringEvents(nonFiniteIndexedQ, null), "max-q"),
    ).toMatchObject({ timeS: 2, currentSampleIndex: 2 });
  });

  it("derives maximum finite absolute fin activity in degrees", () => {
    const malformed = [Number.NaN, 0.1] as unknown as number[];
    const current = dataset([
      sample(0, { fin_deflections: malformed }),
      sample(2, { fin_deflections: [-0.3, Number.POSITIVE_INFINITY] }),
    ]);
    const fin = event(
      deriveGncEngineeringEvents(current, null),
      "max-fin-activity",
    );
    expect(fin?.timeS).toBe(2);
    expect(fin?.value).toBeCloseTo((0.3 * 180) / Math.PI);
    expect(fin?.provenance).toBe("displayed-samples");
  });

  it("pairs independent nonuniform grids by nearest time without interpolation", () => {
    const current = dataset([
      sample(0.2, { alt: 100 }),
      sample(2.8, { alt: 70 }),
      sample(5.7, { alt: 160 }),
    ]);
    const reference = dataset([
      sample(0, { alt: 95 }),
      sample(3.1, { alt: 120 }),
      sample(7, { alt: 140 }),
    ]);
    const difference = event(
      deriveGncEngineeringEvents(current, reference),
      "max-altitude-difference",
    );

    expect(difference).toMatchObject({
      timeS: 2.8,
      value: -50,
      currentSampleTimeS: 2.8,
      referenceSampleTimeS: 3.1,
      provenance: "nearest-time-no-interpolation",
    });
  });

  it("detects adjacent phase changes and ignores the initial phase", () => {
    const current = dataset([
      sample(0, { phase: "boost" }),
      sample(1, { phase: "boost" }),
      sample(2, { phase: "coast" }),
      sample(3, { phase: "terminal" }),
    ]);
    const transitions = deriveGncEngineeringEvents(current, null).events.filter(
      (item) => item.category === "transition",
    );
    expect(transitions).toHaveLength(2);
    expect(transitions.map((item) => item.timeS)).toEqual([2, 3]);
    expect(transitions[0]).toMatchObject({
      fromPhase: "boost",
      toPhase: "coast",
    });
  });

  it("omits unavailable malformed and non-finite inputs honestly", () => {
    const legacy = dataset(
      [
        sample(0, {
          q: Number.NaN,
          g: Number.POSITIVE_INFINITY,
          alt: Number.NaN,
          fin_deflections: "bad" as unknown as number[],
          phase: "unknown" as TelemetrySample["phase"],
        }),
      ],
      {
        max_q_pa: Number.NaN,
        maxQIndex: Number.NaN,
        maxG: Number.POSITIVE_INFINITY,
      },
    );
    expect(deriveGncEngineeringEvents(null, null).events).toEqual([]);
    expect(deriveGncEngineeringEvents(dataset([]), null).events).toEqual([]);
    expect(deriveGncEngineeringEvents(legacy, null).events).toEqual([]);
  });

  it("caps transitions explicitly and returns stable sorted IDs", () => {
    const samples = Array.from({ length: 12 }, (_, index) =>
      sample(index, { phase: index % 2 === 0 ? "boost" : "coast" }),
    );
    const current = dataset(samples, {
      max_q_pa: Number.NaN,
      maxG: Number.NaN,
    });
    const first = deriveGncEngineeringEvents(current, null);
    const second = deriveGncEngineeringEvents(current, null);
    const transitions = first.events.filter(
      (item) => item.category === "transition",
    );

    expect(transitions).toHaveLength(MAX_RENDERED_PHASE_TRANSITIONS);
    expect(first.omittedTransitionCount).toBe(3);
    expect(first).toEqual(second);
    expect(first.events.map((item) => item.timeS)).toEqual(
      [...first.events.map((item) => item.timeS)].sort((a, b) => a - b),
    );
    expect(new Set(first.events.map((item) => item.id)).size).toBe(
      first.events.length,
    );
  });
});

describe("deriveGncDiagnosticEvents", () => {
  it("maps published stage indices and only the first published terminal transition", () => {
    const current = dataset(
      [
        sample(0, { phase: "boost" }),
        sample(1, { phase: "coast" }),
        sample(2, { phase: "terminal" }),
        sample(3, { phase: "terminal" }),
      ],
      { stageEventIndices: [3, 1, 1, 99] },
    );
    const result = deriveGncDiagnosticEvents(current, "current");

    expect(
      result.events
        .filter((item) => item.kind === "stage-transition")
        .map((item) => item.timeS),
    ).toEqual([1, 3]);
    expect(
      result.events.filter((item) => item.kind === "terminal-entry"),
    ).toMatchObject([
      { timeS: 2, provenance: "published-phase", run: "current" },
    ]);
    expect(result.events.every((item) => item.id.startsWith("current-"))).toBe(
      true,
    );
  });

  it("uses GNC trace rising edges in preference to published saturation samples", () => {
    const current = dataset([
      sample(0, { any_saturated: false }),
      sample(1, { any_saturated: true }),
      sample(2, { any_saturated: false }),
    ]);
    current.gncTrace = [
      { t: 0, sat_flag: false },
      { t: 1.25, sat_flag: false },
      { t: 1.5, sat_flag: true },
      { t: 1.75, sat_flag: true },
      { t: 2, sat_flag: false },
      { t: 2.5, sat_flag: true },
    ] as GncTraceSample[];

    const saturation = deriveGncDiagnosticEvents(
      current,
      "reference",
    ).events.filter((item) => item.kind === "saturation-onset");
    expect(saturation.map((item) => item.timeS)).toEqual([1.5, 2.5]);
    expect(saturation.every((item) => item.provenance === "gnc-trace")).toBe(
      true,
    );
  });

  it("falls back to published saturation edges and never calls non-ground termination impact", () => {
    const current = dataset(
      [
        sample(0, { any_saturated: true }),
        sample(1, { any_saturated: true }),
        sample(2, { any_saturated: false }),
        sample(3, { any_saturated: true }),
      ],
      {
        impactEvent: {
          kind: "horizon",
          t_s: 4,
          altitude_m: 100,
          reason: null,
        },
      },
    );
    const first = deriveGncDiagnosticEvents(current, "current");
    expect(
      first.events
        .filter((item) => item.kind === "saturation-onset")
        .map((item) => [item.timeS, item.provenance]),
    ).toEqual([
      [0, "published-samples"],
      [3, "published-samples"],
    ]);
    expect(first.events.some((item) => item.kind === "impact")).toBe(false);

    current.meta.impactEvent = {
      kind: "ground_impact",
      t_s: 4.25,
      altitude_m: 0,
      reason: null,
    };
    expect(
      deriveGncDiagnosticEvents(current, "current").events.find(
        (item) => item.kind === "impact",
      ),
    ).toMatchObject({
      timeS: 4.25,
      provenance: "backend-impact-event",
    });
  });

  it("caps repeated saturation edges with deterministic ids and ordering", () => {
    const samples = Array.from({ length: 22 }, (_, index) =>
      sample(index, { any_saturated: index % 2 === 1 }),
    );
    const current = dataset(samples);
    const first = deriveGncDiagnosticEvents(current, "current");
    const second = deriveGncDiagnosticEvents(current, "current");
    const saturation = first.events.filter(
      (item) => item.kind === "saturation-onset",
    );

    expect(saturation).toHaveLength(MAX_RENDERED_DIAGNOSTIC_REPEATS);
    expect(first.omittedTransitionCount).toBe(3);
    expect(first).toEqual(second);
    expect(first.events.map((item) => item.timeS)).toEqual(
      [...first.events.map((item) => item.timeS)].sort((a, b) => a - b),
    );
  });
});

describe("deriveGncUnifiedEvents", () => {
  it("merges, sorts, and deduplicates typed domains with complete provenance", () => {
    const current = dataset(
      [
        sample(0, { phase: "boost", g: 1, q: 1_000 }),
        sample(4.25, { phase: "coast", g: 4, q: 20_000 }),
        sample(7.375, {
          phase: "terminal",
          g: 6,
          q: 55_000,
          any_saturated: true,
        }),
        sample(9.75, { phase: "terminal", g: 3, q: 10_000 }),
      ],
      {
        stageEventIndices: [1],
        timeOfCpaS: 8.5,
        missDistanceM: 12.5,
        targetReached: true,
        timeOfTargetReachS: 9,
        rangeAtTargetReachM: 5,
        impactEvent: {
          kind: "target_intercept",
          t_s: 9.75,
          altitude_m: 45,
          reason: null,
        },
        guidanceProgramEffective: {
          source: "authored",
          segments: [
            {
              index: 0,
              law_id: "midcourse-pn",
              guard: "time",
              guard_value: 0,
              activated_at_s: 0,
              activated_at_flight_phase: 4,
              exited_at_s: 7.375,
              exited_at_flight_phase: 12,
            },
            {
              index: 1,
              law_id: "terminal-apn",
              guard: "flight_phase_reached",
              guard_value: 12,
              activated_at_s: 7.375,
              activated_at_flight_phase: 12,
              exited_at_s: null,
              exited_at_flight_phase: null,
            },
          ],
        },
      },
    );
    current.gncTrace = [
      { t: 0, guidance: { mode: 1 }, control: { diagnostic_kind: 2 } },
      {
        t: 7.375,
        guidance: { mode: 3 },
        control: { diagnostic_kind: 4 },
      },
    ] as unknown as GncTraceSample[];

    const result = deriveGncUnifiedEvents(current, null, {
      currentRunIdentity: "request-hash-current",
      limits: {
        gLoad: { g_load_max_configured: 5 },
        envelope: { max_q_pa_configured: 50_000 },
      },
    });

    expect(result.events.map((item) => item.timeS)).toEqual(
      [...result.events.map((item) => item.timeS)].sort((a, b) => a - b),
    );
    expect(new Set(result.events.map((item) => item.id)).size).toBe(
      result.events.length,
    );
    expect(
      result.events.filter(
        (item) =>
          item.kind === "terminal-entry" ||
          (item.kind === "phase-transition" &&
            item.toPhase === "terminal"),
      ),
    ).toHaveLength(1);
    const domains = new Set(result.events.map((item) => item.domain));
    for (const domain of [
      "flight_phase",
      "guidance_mode",
      "control_mode",
      "limit",
      "stage",
      "end_state",
    ]) {
      expect(domains.has(domain as (typeof result.events)[number]["domain"])).toBe(
        true,
      );
    }
    expect(
      result.events.find(
        (item) =>
          item.kind === "guidance-mode-transition" &&
          item.timeS === 7.375,
      ),
    ).toMatchObject({
      fromMode: "midcourse-pn",
      toMode: "terminal-apn",
      provenance: "guidance-program-effective",
      chartId: "program-timeline",
    });
    expect(
      result.events.find((item) => item.kind === "control-mode-transition"),
    ).toMatchObject({
      fromMode: "controller 2",
      toMode: "controller 4",
      domain: "control_mode",
    });
    expect(
      result.events.filter((item) => item.kind === "limit-crossing"),
    ).toHaveLength(2);
    expect(result.events.find((item) => item.kind === "cpa")).toMatchObject({
      timeS: 8.5,
      value: 12.5,
      provenance: "backend-cpa",
    });
    expect(
      result.events.find((item) => item.kind === "target-reach"),
    ).toMatchObject({ timeS: 9, value: 5 });
    expect(
      result.events.find((item) => item.kind === "end-state"),
    ).toMatchObject({
      timeS: 9.75,
      endStateKind: "target_intercept",
      chartId: "min-range",
    });
    for (const item of result.events) {
      expect(item.runIdentity).toBeTruthy();
      expect(item.timeBasis).toBe("simulation_elapsed");
      expect(item.sourceDisclosure).toBeTruthy();
    }
  });

  it("omits unsupported mode, limit, CPA, target, and end-state claims", () => {
    const current = dataset([sample(0), sample(2)]);
    current.gncTrace = null;
    const events = deriveGncUnifiedEvents(current, null).events;
    expect(
      events.some((item) =>
        [
          "guidance-mode-transition",
          "control-mode-transition",
          "limit-crossing",
          "cpa",
          "target-reach",
          "end-state",
        ].includes(item.kind),
      ),
    ).toBe(false);
  });
});
