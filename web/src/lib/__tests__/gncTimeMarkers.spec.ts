// SPDX-License-Identifier: Apache-2.0
/**
 * Contract tests for the diagnosis time-marker derivations — the bridge that
 * turns the causal-diagnosis rail's published onsets (seconds) into marks the
 * operator can actually see on the charts.
 *
 * @req Rule #13 Rule #20 Rule #36 Rule #57 Rule #59
 */
import { describe, expect, it } from "vitest";

import {
  deriveDiagnosisTimeMarkers,
  diagnosisMarkerColor,
  firstActionableOnsetS,
  projectTimeOntoTrajectory,
} from "@/lib/gncTimeMarkers";
import type {
  SubsystemHealthReportLite,
  SubsystemNodeHealthLite,
  TelemetryDataset,
  TelemetrySample,
} from "@/lib/mock-telemetry";

function node(
  over: Partial<SubsystemNodeHealthLite> = {},
): SubsystemNodeHealthLite {
  return {
    subsystem: "navigation",
    status: "degraded",
    reason_code: "nav_state_degraded",
    reason_text: "State estimate degraded",
    source: "backend",
    sample_time_s: 4.701,
    causal_role: "candidate_cause",
    navigation_usable: true,
    navigation_state_valid: true,
    navigation_failure_reason: 0,
    navigation_failure_reason_name: "none",
    first_invalid_time_s: null,
    last_valid_time_s: 4.701,
    measurement_time_reference_s: 4.701,
    measurement_freshness: [],
    ...over,
  } as SubsystemNodeHealthLite;
}

function report(nodes: SubsystemNodeHealthLite[]): SubsystemHealthReportLite {
  return { source: "closed_loop_trace", nodes };
}

function sample(over: Partial<TelemetrySample> = {}): TelemetrySample {
  return {
    t: 0,
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    north_m: 0,
    east_m: 0,
    ...over,
  } as unknown as TelemetrySample;
}

function dataset(samples: TelemetrySample[]): TelemetryDataset {
  return { samples, meta: {} } as unknown as TelemetryDataset;
}

describe("deriveDiagnosisTimeMarkers", () => {
  it("keeps only abnormal nodes that carry a finite onset", () => {
    const markers = deriveDiagnosisTimeMarkers(
      report([
        node({ subsystem: "sensors", status: "warning", sample_time_s: 3.2 }),
        // ok — the rail lists it under CLEAR LAYERS, it is not a finding
        node({ subsystem: "guidance", status: "ok", sample_time_s: 1.0 }),
        // unavailable — no measurement exists, drawing a mark would invent one
        node({
          subsystem: "allocation",
          status: "unavailable",
          sample_time_s: 2.0,
        }),
        // abnormal but timeless — cannot be located on any axis
        node({ subsystem: "control", status: "failed", sample_time_s: null }),
        node({
          subsystem: "actuation",
          status: "failed",
          sample_time_s: Number.NaN,
        }),
      ]),
    );
    expect(markers).toHaveLength(1);
    expect(markers[0]).toMatchObject({ subsystem: "sensors", timeS: 3.2 });
  });

  it("orders by time, then severity, then subsystem — total and stable", () => {
    const markers = deriveDiagnosisTimeMarkers(
      report([
        node({ subsystem: "control", status: "degraded", sample_time_s: 15.3 }),
        node({ subsystem: "sensors", status: "warning", sample_time_s: 4.701 }),
        // same instant as sensors: the more severe finding sorts first
        node({
          subsystem: "navigation",
          status: "failed",
          sample_time_s: 4.701,
        }),
      ]),
    );
    expect(markers.map((m) => m.subsystem)).toEqual([
      "navigation",
      "sensors",
      "control",
    ]);
  });

  it("retains co-incident findings so no rail row is missing from the charts", () => {
    const markers = deriveDiagnosisTimeMarkers(
      report([
        node({ subsystem: "sensors", status: "warning", sample_time_s: 4.701 }),
        node({
          subsystem: "navigation",
          status: "degraded",
          sample_time_s: 4.701,
        }),
      ]),
    );
    expect(markers).toHaveLength(2);
  });

  it("preserves the published onset exactly — no rounding", () => {
    const markers = deriveDiagnosisTimeMarkers(
      report([node({ sample_time_s: 4.7009999 })]),
    );
    expect(markers[0].timeS).toBe(4.7009999);
  });

  it("returns an empty list for a missing or empty report", () => {
    expect(deriveDiagnosisTimeMarkers(null)).toEqual([]);
    expect(deriveDiagnosisTimeMarkers(undefined)).toEqual([]);
    expect(deriveDiagnosisTimeMarkers(report([]))).toEqual([]);
  });
});

describe("firstActionableOnsetS", () => {
  it("answers the screen's question with the earliest published onset", () => {
    const markers = deriveDiagnosisTimeMarkers(
      report([
        node({ subsystem: "control", status: "degraded", sample_time_s: 15.3 }),
        node({ subsystem: "sensors", status: "warning", sample_time_s: 4.701 }),
      ]),
    );
    expect(firstActionableOnsetS(markers)).toBe(4.701);
  });

  it("is null when nothing is actionable", () => {
    expect(firstActionableOnsetS([])).toBeNull();
  });
});

describe("diagnosisMarkerColor", () => {
  it("gives every status a distinct hue so severity survives the chart", () => {
    const colors = (
      [
        "failed",
        "degraded",
        "warning",
        "inhibited",
        "ok",
        "unavailable",
      ] as const
    ).map(diagnosisMarkerColor);
    expect(new Set(colors).size).toBe(colors.length);
    expect(colors.every((color) => color.startsWith("rgba("))).toBe(true);
  });
});

describe("projectTimeOntoTrajectory", () => {
  const flown = dataset([
    sample({ t: 0, alt: 0, north_m: 0, east_m: 0 }),
    sample({ t: 5, alt: 1000, north_m: 3000, east_m: 4000 }),
    sample({ t: 10, alt: 200, north_m: 6000, east_m: 8000 }),
  ]);

  it("lands on the sample the vehicle actually occupied", () => {
    const projected = projectTimeOntoTrajectory(flown, 5);
    // range = hypot(3000, 4000) = 5000 m -> 5 km (3-4-5 triangle)
    expect(projected).toEqual({ rangeKm: 5, altKm: 1, sampleTimeS: 5 });
  });

  it("snaps to the nearest sample and reports which one it used", () => {
    const projected = projectTimeOntoTrajectory(flown, 4.9);
    expect(projected?.sampleTimeS).toBe(5);
    expect(projected?.rangeKm).toBe(5);
  });

  it("clamps to the run's ends instead of extrapolating off the path", () => {
    expect(projectTimeOntoTrajectory(flown, -3)?.sampleTimeS).toBe(0);
    expect(projectTimeOntoTrajectory(flown, 999)?.sampleTimeS).toBe(10);
  });

  it("returns null rather than a silent origin when position is missing", () => {
    const broken = dataset([
      sample({ t: 1, alt: 100, north_m: Number.NaN, east_m: 10 }),
    ]);
    expect(projectTimeOntoTrajectory(broken, 1)).toBeNull();

    const noAlt = dataset([
      sample({ t: 1, alt: Number.NaN, north_m: 10, east_m: 10 }),
    ]);
    expect(projectTimeOntoTrajectory(noAlt, 1)).toBeNull();
  });

  it("rejects an empty dataset, a missing dataset and a non-finite time", () => {
    expect(projectTimeOntoTrajectory(dataset([]), 1)).toBeNull();
    expect(projectTimeOntoTrajectory(null, 1)).toBeNull();
    expect(projectTimeOntoTrajectory(flown, Number.NaN)).toBeNull();
    expect(
      projectTimeOntoTrajectory(flown, Number.POSITIVE_INFINITY),
    ).toBeNull();
  });
});
