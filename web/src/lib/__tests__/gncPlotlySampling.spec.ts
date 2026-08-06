import { describe, expect, it } from "vitest";

import type {
  GncTraceSample,
  TelemetryDataset,
  TelemetrySample,
} from "../mock-telemetry";
import {
  GNC_PLOTLY_POINT_BUDGET,
  downsampleReferenceRowsForGncPlot,
  downsampleTelemetryForGncPlot,
  downsampleTraceForGncPlot,
} from "../gncPlotlySampling";

function makeLargeDataset(): TelemetryDataset {
  const count = GNC_PLOTLY_POINT_BUDGET + 317;
  const samples = Array.from({ length: count }, (_, index) => {
    const sample = {
      t: index * 0.01,
      alt: index === 8_765 ? 90_000 : index,
      speed: index === 9_111 ? 4_500 : 300,
      vz: 0,
      g: index === 7_777 ? -13 : 1,
      q: index === 432 ? 125_000 : 100,
      thrust: 1_000,
      pitch: 0,
      roll: 0,
      yaw: 0,
      lat: 0,
      lon: 0,
      north_m: index,
      east_m: 0,
      phase: index < 6_000 ? "boost" : "coast",
    } as TelemetrySample;
    return sample;
  });
  const trace = Array.from({ length: count }, (_, index) => {
    return {
      tick: index,
      t: index * 0.01,
      flight_phase: index < 5_500 ? 4 : 6,
      sat_flag: index >= 7_001 && index < 7_050,
      allocator_saturation_available: true,
      allocator_saturated: false,
      guidance: {
        mode: index < 6_500 ? 1 : 3,
        command: [index === 8_888 ? -25 : 0, 0, 0],
      },
      control: {
        diagnostic_kind: index < 7_500 ? 1 : 2,
      },
      nav: {
        seeker_gated: index >= 8_000,
      },
    } as unknown as GncTraceSample;
  });
  return {
    samples,
    gncTrace: trace,
    meta: {
      apogeeIndex: 8_765,
      maxQIndex: 432,
      stageEventIndices: [3_333],
      timeOfCpaS: 92.22,
      timeOfTargetReachS: 93.33,
      impactEvent: {
        kind: "ground_impact",
        t_s: samples.at(-1)!.t,
        altitude_m: 0,
        reason: null,
      },
      guidanceProgramEffective: {
        source: "authored",
        segments: [
          {
            index: 0,
            law_id: "law-a",
            guard: "time",
            guard_value: 0,
            activated_at_s: 0,
            activated_at_flight_phase: 4,
            exited_at_s: 65,
            exited_at_flight_phase: 6,
          },
          {
            index: 1,
            law_id: "law-b",
            guard: "time",
            guard_value: 65,
            activated_at_s: 65,
            activated_at_flight_phase: 6,
            exited_at_s: null,
            exited_at_flight_phase: null,
          },
        ],
      },
    } as unknown as TelemetryDataset["meta"],
  };
}

describe("GNC Plotly deterministic sampling", () => {
  it("caps telemetry while preserving extrema, events, and phase changes", () => {
    const dataset = makeLargeDataset();
    const sampled = downsampleTelemetryForGncPlot(
      dataset,
      GNC_PLOTLY_POINT_BUDGET,
      [100.03],
    );
    const times = sampled.map((row) => row.t);

    expect(sampled.length).toBeLessThanOrEqual(GNC_PLOTLY_POINT_BUDGET);
    expect(sampled[0]).toBe(dataset.samples[0]);
    expect(sampled.at(-1)).toBe(dataset.samples.at(-1));
    for (const index of [
      432, 3_333, 5_999, 6_000, 7_777, 8_765, 9_111, 9_222, 9_333,
      10_003,
    ]) {
      expect(sampled).toContain(dataset.samples[index]);
    }
    expect(times).toEqual([...times].sort((left, right) => left - right));
    expect(
      downsampleTelemetryForGncPlot(dataset, GNC_PLOTLY_POINT_BUDGET, [100.03]),
    ).toEqual(sampled);
  });

  it("caps GNC trace while preserving signal extrema and mode transitions", () => {
    const dataset = makeLargeDataset();
    const sampled = downsampleTraceForGncPlot(
      dataset,
      GNC_PLOTLY_POINT_BUDGET,
      [100.03],
    );
    const source = dataset.gncTrace!;

    expect(sampled.length).toBeLessThanOrEqual(GNC_PLOTLY_POINT_BUDGET);
    expect(sampled[0]).toBe(source[0]);
    expect(sampled.at(-1)).toBe(source.at(-1));
    for (const index of [
      3_333, 5_499, 5_500, 6_499, 6_500, 7_000, 7_001, 7_049, 7_050,
      7_499, 7_500, 7_999, 8_000, 8_888, 10_003,
    ]) {
      expect(sampled).toContain(source[index]);
    }
    expect(
      downsampleTraceForGncPlot(dataset, GNC_PLOTLY_POINT_BUDGET, [100.03]),
    ).toEqual(sampled);
  });

  it("returns original arrays when the canonical budget is not exceeded", () => {
    const dataset = makeLargeDataset();
    const short = {
      ...dataset,
      samples: dataset.samples.slice(0, 20),
      gncTrace: dataset.gncTrace!.slice(0, 20),
    };
    expect(downsampleTelemetryForGncPlot(short)).toBe(short.samples);
    expect(downsampleTraceForGncPlot(short)).toBe(short.gncTrace);
  });

  it("caps Mission-reference rows while preserving their original extrema", () => {
    const rows = Array.from(
      { length: GNC_PLOTLY_POINT_BUDGET + 211 },
      (_, index) => ({
        timeS: index * 0.02,
        altitudeM: index === 8_765 ? 92_000 : index,
        bodyPitchDeg: index === 9_111 ? -37 : 4,
      }),
    );
    const sampled = downsampleReferenceRowsForGncPlot(rows);

    expect(sampled.length).toBeLessThanOrEqual(GNC_PLOTLY_POINT_BUDGET);
    expect(sampled[0]).toBe(rows[0]);
    expect(sampled.at(-1)).toBe(rows.at(-1));
    expect(sampled).toContain(rows[8_765]);
    expect(sampled).toContain(rows[9_111]);
  });
});
