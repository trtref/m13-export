// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  deriveGncIntervalAnalysis,
  type GncIntervalRunSidecars,
} from "@/lib/gncIntervalAnalysis";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";

function sample(
  t: number,
  overrides: Partial<TelemetrySample> = {},
): TelemetrySample {
  return {
    t,
    alt: t * 10,
    speed: 100 + t,
    vz: 5,
    g: 1 + t,
    q: 1000 * (1 + t),
    thrust: 0,
    pitch: t,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    mach: t / 10,
    phase: "boost",
    fin_deflections: [t * (Math.PI / 180)],
    ...overrides,
  } as TelemetrySample;
}

function dataset(samples: TelemetrySample[]): TelemetryDataset {
  return { samples, meta: {} } as TelemetryDataset;
}

function sidecars(
  overrides: Partial<GncIntervalRunSidecars> = {},
): GncIntervalRunSidecars {
  return {
    gLoad: {
      g_load_max_configured: 4,
      peak_g_load: 6,
      peak_time_s: 3,
      violated: false,
    },
    envelope: {
      max_q_pa_configured: 4000,
      peak_q_pa: 6000,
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

describe("deriveGncIntervalAnalysis", () => {
  it("normalizes reversed ranges and uses only included published samples", () => {
    const result = deriveGncIntervalAnalysis(
      dataset([sample(0), sample(1), sample(3), sample(8)]),
      null,
      { startS: 4, endS: 1 },
      sidecars(),
    );

    expect(result?.kind).toBe("available");
    if (result?.kind !== "available") return;
    expect(result.requestedStartS).toBe(1);
    expect(result.requestedEndS).toBe(4);
    expect(result.currentSampleCount).toBe(2);
    expect(result.currentCoverageStartS).toBe(1);
    expect(result.currentCoverageEndS).toBe(3);
  });

  it("computes published-sample stats and signed average rate deterministically", () => {
    const result = deriveGncIntervalAnalysis(
      dataset([
        sample(0, { alt: 0 }),
        sample(1, { alt: 10 }),
        sample(4, { alt: 50 }),
      ]),
      null,
      { startS: 0, endS: 4 },
      sidecars(),
    );

    expect(result?.kind).toBe("available");
    if (result?.kind !== "available") return;
    const altitude = result.metrics.find((metric) => metric.key === "altitude");
    expect(altitude?.current.min).toBe(0);
    expect(altitude?.current.max).toBe(50);
    expect(altitude?.current.mean).toBe(20);
    expect(altitude?.current.delta).toBe(50);
    expect(altitude?.current.ratePerS).toBe(12.5);
  });

  it("keeps reference statistics inside the same requested interval", () => {
    const result = deriveGncIntervalAnalysis(
      dataset([sample(1, { alt: 10 }), sample(2, { alt: 20 })]),
      dataset([
        sample(0, { alt: 1000 }),
        sample(1, { alt: 100 }),
        sample(2, { alt: 200 }),
        sample(5, { alt: 5000 }),
      ]),
      { startS: 1, endS: 2 },
      sidecars(),
    );

    expect(result?.kind).toBe("available");
    if (result?.kind !== "available") return;
    const altitude = result.metrics.find((metric) => metric.key === "altitude");
    expect(result.referenceSampleCount).toBe(2);
    expect(altitude?.reference?.mean).toBe(150);
    expect(altitude?.reference?.delta).toBe(100);
  });

  it("reports no-current-samples instead of inventing nearest coverage", () => {
    const result = deriveGncIntervalAnalysis(
      dataset([sample(0), sample(10)]),
      null,
      { startS: 2, endS: 3 },
      sidecars(),
    );
    expect(result).toStrictEqual({
      kind: "unavailable",
      requestedStartS: 2,
      requestedEndS: 3,
      reason: "no-current-samples",
    });
  });

  it("uses only backend-authored G and Q limits", () => {
    const result = deriveGncIntervalAnalysis(
      dataset([sample(1), sample(3), sample(5)]),
      null,
      { startS: 0, endS: 5 },
      sidecars(),
    );

    expect(result?.kind).toBe("available");
    if (result?.kind !== "available") return;
    const g = result.limits.find((limit) => limit.key === "gLoad");
    const q = result.limits.find((limit) => limit.key === "dynamicPressure");
    expect(result.limits.map((limit) => limit.key)).toStrictEqual([
      "gLoad",
      "dynamicPressure",
    ]);
    expect(g?.kind).toBe("configured");
    expect(q?.kind).toBe("configured");
    if (g?.kind === "configured") {
      expect(g.exceedanceSampleCount).toBe(1);
      expect(g.peakValue).toBe(6);
      expect(g.peakMargin).toBe(-2);
    }
    if (q?.kind === "configured") {
      expect(q.configuredValue).toBe(4);
      expect(q.exceedanceSampleCount).toBe(1);
      expect(q.sampleBoundedDurationS).toBe(0);
    }
  });

  it("distinguishes missing and disabled authored limits", () => {
    const disabled = deriveGncIntervalAnalysis(
      dataset([sample(1)]),
      null,
      { startS: 0, endS: 2 },
      sidecars({
        gLoad: {
          g_load_max_configured: 0,
          peak_g_load: 0,
          peak_time_s: 0,
          violated: false,
        },
        envelope: null,
      }),
    );

    expect(disabled?.kind).toBe("available");
    if (disabled?.kind !== "available") return;
    expect(disabled.limits[0]?.kind).toBe("disabled");
    expect(disabled.limits[1]?.kind).toBe("missing");
  });

  it("detects canonical phase transitions in published sample order", () => {
    const result = deriveGncIntervalAnalysis(
      dataset([
        sample(0, { phase: "preflight" }),
        sample(1, { phase: "boost" }),
        sample(2, { phase: "boost" }),
        sample(3, { phase: "coast" }),
      ]),
      null,
      { startS: 0, endS: 3 },
      sidecars(),
    );

    expect(result?.kind).toBe("available");
    if (result?.kind !== "available") return;
    expect(result.transitions).toStrictEqual([
      { timeS: 1, fromPhase: "preflight", toPhase: "boost" },
      { timeS: 3, fromPhase: "boost", toPhase: "coast" },
    ]);
  });
});
