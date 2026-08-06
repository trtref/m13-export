// SPDX-License-Identifier: Apache-2.0
/**
 * Contract tests for trajectory landmarks and end-of-series reasons — the marks
 * that turn two bare polylines into a readable flight, and that state WHY the
 * no-control baseline stops short instead of leaving it to read as lost data.
 *
 * @req Rule #13 Rule #36 Rule #51 Rule #57 Rule #59 Rule #102
 */
import { describe, expect, it } from "vitest";

import {
  deriveSeriesEndNote,
  deriveTrajectoryLandmarks,
} from "@/lib/gncTrajectoryLandmarks";
import type {
  ImpactEvent,
  TelemetryDataset,
  TelemetrySample,
} from "@/lib/mock-telemetry";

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

/** 3-4-5 triangles keep every expected range an exact decimal. */
const SAMPLES: TelemetrySample[] = [
  sample({ t: 0, alt: 0, q: 0, north_m: 0, east_m: 0 }),
  sample({ t: 5, alt: 500, q: 40000, north_m: 3000, east_m: 4000 }),
  sample({ t: 10, alt: 1200, q: 10000, north_m: 6000, east_m: 8000 }),
  sample({ t: 15, alt: 300, q: 5000, north_m: 9000, east_m: 12000 }),
];

function dataset(
  meta: Partial<TelemetryDataset["meta"]> = {},
  samples: TelemetrySample[] = SAMPLES,
): TelemetryDataset {
  return {
    samples,
    meta: {
      apogee_m: 1200,
      apogeeIndex: 2,
      max_q_pa: 40000,
      maxQIndex: 1,
      stageEventIndices: [],
      impactEvent: null,
      ...meta,
    },
  } as unknown as TelemetryDataset;
}

describe("deriveTrajectoryLandmarks", () => {
  it("places apogee and max-Q on the sample the vehicle actually occupied", () => {
    const landmarks = deriveTrajectoryLandmarks(dataset());
    expect(landmarks.map((landmark) => landmark.kind)).toEqual([
      "max-q",
      "apogee",
    ]);
    const maxQ = landmarks[0];
    expect(maxQ).toMatchObject({ timeS: 5, rangeKm: 5, altKm: 0.5 });
    // Published Pa converted to kPa for display.
    expect(maxQ.value).toBe(40);
    expect(maxQ.unit).toBe("kPa");
    const apogee = landmarks[1];
    expect(apogee).toMatchObject({ timeS: 10, rangeKm: 10, altKm: 1.2 });
  });

  it("reports the PUBLISHED apogee, not the plotted sample's altitude", () => {
    // The sampled history can land one tick off the true peak (Rule #51 D1-A):
    // the marker sits on the sample, the VALUE is the backend's peak.
    const landmarks = deriveTrajectoryLandmarks(dataset({ apogee_m: 1234.5 }));
    const apogee = landmarks.find((landmark) => landmark.kind === "apogee");
    expect(apogee?.value).toBe(1234.5);
    expect(apogee?.altKm).toBe(1.2);
  });

  it("orders every landmark by flight time", () => {
    const landmarks = deriveTrajectoryLandmarks(
      dataset({ stageEventIndices: [3, 0] }),
    );
    expect(landmarks.map((landmark) => landmark.timeS)).toEqual([0, 5, 10, 15]);
  });

  it("numbers repeated stage events without inventing a subtype", () => {
    const landmarks = deriveTrajectoryLandmarks(
      dataset({ stageEventIndices: [1, 3] }),
    ).filter((landmark) => landmark.kind === "stage-event");
    expect(landmarks.map((landmark) => landmark.sequence)).toEqual([0, 1]);
    // The backend publishes indices without subtypes; guessing "burnout" would
    // assert a physical claim the run never made.
    expect(landmarks.every((landmark) => landmark.value === null)).toBe(true);
  });

  it("de-duplicates and rejects out-of-range stage indices", () => {
    const landmarks = deriveTrajectoryLandmarks(
      dataset({ stageEventIndices: [1, 1, -1, 99, 3.5] }),
    ).filter((landmark) => landmark.kind === "stage-event");
    expect(landmarks).toHaveLength(1);
    expect(landmarks[0].timeS).toBe(5);
  });

  it("draws NOTHING for an unreliable run", () => {
    // apogee_m / max_q_pa are fabricated numerics when reliable === false;
    // labelling a peak from them would launder a rejected result.
    expect(
      deriveTrajectoryLandmarks(
        dataset({ reliable: false, stageEventIndices: [1] }),
      ),
    ).toEqual([]);
  });

  it("omits a landmark whose sample has no finite position", () => {
    const broken = [...SAMPLES];
    broken[2] = sample({ t: 10, alt: 1200, north_m: Number.NaN, east_m: 0 });
    const landmarks = deriveTrajectoryLandmarks(dataset({}, broken));
    expect(landmarks.map((landmark) => landmark.kind)).toEqual(["max-q"]);
  });

  it("omits a peak whose published magnitude is not finite", () => {
    const landmarks = deriveTrajectoryLandmarks(
      dataset({ max_q_pa: Number.NaN }),
    );
    expect(landmarks.map((landmark) => landmark.kind)).toEqual(["apogee"]);
  });

  it("returns an empty list for a missing or empty dataset", () => {
    expect(deriveTrajectoryLandmarks(null)).toEqual([]);
    expect(deriveTrajectoryLandmarks(dataset({}, []))).toEqual([]);
  });
});

describe("deriveSeriesEndNote", () => {
  function impact(over: Partial<ImpactEvent> = {}): ImpactEvent {
    return {
      kind: "ground_impact",
      t_s: 15,
      altitude_m: 0,
      reason: null,
      ...over,
    } as ImpactEvent;
  }

  it("names a landing so an early-ending baseline is not read as lost data", () => {
    const note = deriveSeriesEndNote(dataset({ impactEvent: impact() }));
    expect(note).toMatchObject({
      kind: "ground_impact",
      timeS: 15,
      rangeKm: 15,
      altKm: 0.3,
    });
  });

  it("carries every published end kind through verbatim", () => {
    for (const kind of [
      "ground_impact",
      "target_intercept",
      "failed",
      "horizon",
    ] as const) {
      expect(
        deriveSeriesEndNote(dataset({ impactEvent: impact({ kind }) }))?.kind,
      ).toBe(kind);
    }
  });

  it("forwards the backend's free-text reason", () => {
    const note = deriveSeriesEndNote(
      dataset({ impactEvent: impact({ reason: "terrain collision" }) }),
    );
    expect(note?.reason).toBe("terrain collision");
  });

  it("still marks the end when no event was published", () => {
    // A bare line-end reads as a dropout; saying "end of published samples" is
    // the honest statement (Rule #13 — no silent absence).
    const note = deriveSeriesEndNote(dataset({ impactEvent: null }));
    expect(note?.kind).toBe("unpublished");
    expect(note?.reason).toBeNull();
    expect(note?.timeS).toBe(15);
  });

  it("anchors the mark on the drawn polyline, not the published instant", () => {
    // impactEvent.t_s may be a sub-step interpolation; the marker must sit on
    // the last plotted sample or it floats off the line.
    const note = deriveSeriesEndNote(
      dataset({ impactEvent: impact({ t_s: 15.482 }) }),
    );
    expect(note?.timeS).toBe(15);
  });

  it("returns null for a missing, empty or position-less dataset", () => {
    expect(deriveSeriesEndNote(null)).toBeNull();
    expect(deriveSeriesEndNote(dataset({}, []))).toBeNull();
    expect(
      deriveSeriesEndNote(
        dataset({}, [sample({ t: 1, alt: 1, north_m: Number.NaN })]),
      ),
    ).toBeNull();
  });
});
