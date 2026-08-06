// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  deriveGncMomentExplanation,
  derivePublishedPhaseContext,
  readGncMomentMetricValue,
  signedLocalRate,
  type GncMomentRunSidecars,
} from "@/lib/gncMomentExplanation";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";

function sample(
  t: number,
  overrides: Partial<TelemetrySample> = {},
): TelemetrySample {
  return {
    t,
    alt: t * 10,
    speed: 100,
    vz: 5,
    g: 1 + t,
    q: 1000 * (1 + t),
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "boost",
    fin_deflections: [t * (Math.PI / 180)],
    ...overrides,
  } as TelemetrySample;
}

function dataset(samples: TelemetrySample[]): TelemetryDataset {
  return { samples, meta: {} } as TelemetryDataset;
}

function sidecars(
  overrides: Partial<GncMomentRunSidecars> = {},
): GncMomentRunSidecars {
  return {
    gLoad: {
      g_load_max_configured: 8,
      peak_g_load: 7.5,
      peak_time_s: 2.25,
      violated: false,
    },
    envelope: {
      max_q_pa_configured: 12_000,
      peak_q_pa: 10_000,
      geofence_max_range_m_configured: 0,
      peak_range_m: 0,
      geofence_max_altitude_m_configured: 0,
      peak_altitude_m: 0,
      geofence_lateral_bound_m_configured: 0,
      peak_lateral_m: 0,
      violated: false,
      violation_reason: "",
    },
    ...overrides,
  };
}

describe("deriveGncMomentExplanation", () => {
  it("uses an irregular-timestamp central secant and actual neighbor samples", () => {
    const result = deriveGncMomentExplanation(
      dataset([
        sample(0, { alt: 0 }),
        sample(1.5, { alt: 30 }),
        sample(4, { alt: 80 }),
      ]),
      1.5,
      sidecars(),
    );

    const altitude = result?.metrics.find(
      (metric) => metric.key === "altitude",
    );
    expect(result?.selectedSampleTimeS).toBe(1.5);
    expect(altitude?.before).toStrictEqual({ timeS: 0, value: 0 });
    expect(altitude?.pinned).toStrictEqual({ timeS: 1.5, value: 30 });
    expect(altitude?.after).toStrictEqual({ timeS: 4, value: 80 });
    expect(altitude?.signedRatePerS).toBe(20);
  });

  it("uses one-sided secants only at the start and end", () => {
    const samples = [sample(0, { alt: 5 }), sample(2, { alt: 25 })];
    const start = deriveGncMomentExplanation(dataset(samples), 0, null);
    const end = deriveGncMomentExplanation(dataset(samples), 2, null);
    expect(start?.metrics[0]?.signedRatePerS).toBe(10);
    expect(end?.metrics[0]?.signedRatePerS).toBe(10);
  });

  it("makes rates unavailable for duplicate/non-increasing timestamps", () => {
    const duplicate = deriveGncMomentExplanation(
      dataset([sample(0, { alt: 1 }), sample(0, { alt: 2 })]),
      0,
      null,
    );
    expect(duplicate?.metrics[0]?.signedRatePerS).toBeNull();

    const nonIncreasing = deriveGncMomentExplanation(
      dataset([
        sample(1, { alt: 1 }),
        sample(2, { alt: 2 }),
        sample(1, { alt: 3 }),
      ]),
      2,
      null,
    );
    expect(nonIncreasing?.metrics[0]?.signedRatePerS).toBeNull();

    // Regression: checking only (after - before) > 0 incorrectly accepted
    // [0, 2, 1], because after remained later than before even though it was
    // earlier than the pinned sample. Every adjacent timestamp must increase.
    const nonIncreasingTimes = [0, 2, 1];
    expect(
      signedLocalRate(
        { timeS: nonIncreasingTimes[0]!, value: 0 },
        { timeS: nonIncreasingTimes[1]!, value: 20 },
        { timeS: nonIncreasingTimes[2]!, value: 10 },
        1,
        nonIncreasingTimes.length,
      ),
    ).toBeNull();
  });

  it("does not derive a rate through a missing or non-finite metric", () => {
    const result = deriveGncMomentExplanation(
      dataset([
        sample(0, { g: 1 }),
        sample(1, { g: 2 }),
        sample(2, { g: Number.NaN }),
      ]),
      1,
      null,
    );
    expect(
      result?.metrics.find((metric) => metric.key === "gLoad")?.signedRatePerS,
    ).toBeNull();

    const missingAtPinned = deriveGncMomentExplanation(
      dataset([
        sample(0, { g: 1 }),
        sample(1, { g: Number.NaN }),
        sample(2, { g: 3 }),
      ]),
      1,
      null,
    );
    expect(
      missingAtPinned?.metrics.find((metric) => metric.key === "gLoad")
        ?.signedRatePerS,
    ).toBeNull();
  });

  it("converts published fin radians to max absolute degrees and labels the semantic", () => {
    const s = sample(1, {
      fin_deflections: [Math.PI / 18, -Math.PI / 12, Number.NaN],
    });
    expect(readGncMomentMetricValue(s, "finDeflection")).toBeCloseTo(15);
    const fin = deriveGncMomentExplanation(dataset([s]), 1, null)?.metrics.find(
      (metric) => metric.key === "finDeflection",
    );
    expect(fin?.pinned.value).toBeCloseTo(15);
    expect(fin?.disclosure).toBe("published-max-fin-magnitude");
  });

  it("distinguishes configured, disabled, and missing G/Q run limits", () => {
    const configured = deriveGncMomentExplanation(
      dataset([sample(1, { g: 3, q: 4000 })]),
      1,
      sidecars(),
    );
    const gConfigured = configured?.metrics.find(
      (metric) => metric.key === "gLoad",
    );
    const qConfigured = configured?.metrics.find(
      (metric) => metric.key === "dynamicPressure",
    );
    expect(gConfigured?.limit).toMatchObject({
      kind: "configured",
      configuredValue: 8,
      remainingMargin: 5,
      fullRatePeakValue: 7.5,
      fullRatePeakTimeS: 2.25,
    });
    expect(qConfigured?.limit).toMatchObject({
      kind: "configured",
      configuredValue: 12,
      remainingMargin: 8,
      fullRatePeakValue: 10,
      fullRatePeakTimeS: null,
    });

    const disabled = deriveGncMomentExplanation(
      dataset([sample(1)]),
      1,
      sidecars({
        gLoad: { ...sidecars().gLoad!, g_load_max_configured: 0 },
        envelope: { ...sidecars().envelope!, max_q_pa_configured: 0 },
      }),
    );
    expect(
      disabled?.metrics.find((metric) => metric.key === "gLoad")?.limit,
    ).toStrictEqual({
      kind: "disabled",
    });
    expect(
      disabled?.metrics.find((metric) => metric.key === "dynamicPressure")
        ?.limit,
    ).toStrictEqual({ kind: "disabled" });

    const missing = deriveGncMomentExplanation(dataset([sample(1)]), 1, null);
    expect(
      missing?.metrics.find((metric) => metric.key === "gLoad")?.limit,
    ).toStrictEqual({
      kind: "missing",
    });
  });

  it("never invents numeric limits for altitude or fins", () => {
    const result = deriveGncMomentExplanation(
      dataset([sample(1)]),
      1,
      sidecars(),
    );
    expect(
      result?.metrics.find((metric) => metric.key === "altitude")?.limit,
    ).toStrictEqual({
      kind: "none",
    });
    expect(
      result?.metrics.find((metric) => metric.key === "finDeflection")?.limit,
    ).toStrictEqual({ kind: "none" });
  });
});

describe("derivePublishedPhaseContext", () => {
  it("reports first-published, next-published, and current contexts", () => {
    const phases = [
      sample(0, { phase: "boost" }),
      sample(1, { phase: "coast" }),
      sample(2, { phase: "coast" }),
      sample(3, { phase: "terminal" }),
      sample(4, { phase: "terminal" }),
    ];
    expect(derivePublishedPhaseContext(phases, 1)).toStrictEqual({
      kind: "first-published",
      currentPhase: "coast",
      adjacentPhase: "boost",
    });
    expect(derivePublishedPhaseContext(phases, 2)).toStrictEqual({
      kind: "next-published",
      currentPhase: "coast",
      adjacentPhase: "terminal",
    });
    expect(derivePublishedPhaseContext(phases, 4)).toStrictEqual({
      kind: "current",
      currentPhase: "terminal",
    });
  });
});
