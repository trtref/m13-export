// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  buildMomentInspectorSnapshot,
  nearestTelemetryMoment,
  useGncLinkedChartCursor,
} from "@/composables/useGncLinkedChartCursor";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";

function sample(
  t: number,
  overrides: Partial<TelemetrySample> = {},
): TelemetrySample {
  return {
    t,
    alt: 100 + t,
    speed: 200 + t,
    vz: 0,
    g: 1 + t / 10,
    q: 20_000 + t * 1000,
    thrust: 0,
    pitch: 2 + t,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    north_m: t * 10,
    east_m: t * 5,
    phase: "coast",
    ...overrides,
  };
}

function dataset(
  samples: TelemetrySample[],
  guidanceProgramEffective: TelemetryDataset["meta"]["guidanceProgramEffective"] = null,
): TelemetryDataset {
  return {
    samples,
    meta: {
      durationSec: samples.at(-1)?.t ?? 0,
      guidanceProgramEffective,
    } as TelemetryDataset["meta"],
  };
}

describe("useGncLinkedChartCursor", () => {
  it("rejects non-finite time and preserves a pinned selection", () => {
    const cursor = useGncLinkedChartCursor();
    expect(cursor.preview(Number.NaN, "accel")).toBe(false);
    expect(cursor.cursorTimeS.value).toBeNull();

    expect(cursor.preview(1.25, "accel")).toBe(true);
    expect(cursor.cursorTimeS.value).toBe(1.25);
    expect(cursor.sourceChartId.value).toBe("accel");
    expect(cursor.pin(1.5, "attitude")).toBe(true);
    expect(cursor.pinned.value).toBe(true);
    expect(cursor.preview(8.75, "fins")).toBe(false);
    expect(cursor.cursorTimeS.value).toBe(1.5);
    expect(cursor.clearPreview()).toBe(false);

    cursor.release();
    expect(cursor.pinned.value).toBe(false);
    expect(cursor.cursorTimeS.value).toBeNull();
    expect(cursor.sourceChartId.value).toBeNull();
  });

  it("clears an unpinned hover preview", () => {
    const cursor = useGncLinkedChartCursor();
    cursor.preview(3.2, "omega");
    expect(cursor.clearPreview()).toBe(true);
    expect(cursor.hasCursor.value).toBe(false);
  });

  it("keeps selected and preview time distinct at the non-default 7.375 s moment", () => {
    const cursor = useGncLinkedChartCursor();
    expect(cursor.preview(7.25, "accel")).toBe(true);
    expect(cursor.previewTimeS.value).toBe(7.25);
    expect(cursor.selectedTimeS.value).toBeNull();

    expect(cursor.pin(7.375, "event-strip", { eventId: "mode-7.375" })).toBe(
      true,
    );
    expect(cursor.cursorTimeS.value).toBe(7.375);
    expect(cursor.previewTimeS.value).toBeNull();
    expect(cursor.selectedTimeS.value).toBe(7.375);
    expect(cursor.selectedEventId.value).toBe("mode-7.375");
    expect(cursor.sourceConsumer.value).toBe("event-strip");
  });

  it("normalizes a canonical window and suppresses source and stale revision loops", () => {
    const cursor = useGncLinkedChartCursor();
    expect(
      cursor.setTimeWindow({ startS: 9.75, endS: 4.25 }, "accel"),
    ).toBe(true);
    expect(cursor.timeWindow.value).toEqual({ startS: 4.25, endS: 9.75 });
    const windowRevision = cursor.windowRevision.value;
    expect(cursor.shouldApplyWindow("accel", windowRevision)).toBe(false);
    expect(cursor.shouldApplyWindow("attitude", windowRevision)).toBe(true);
    expect(cursor.shouldApplyWindow("attitude", windowRevision)).toBe(false);

    cursor.pin(7.375, "event-strip");
    expect(
      cursor.setTimeWindow(
        { startS: 1, endS: 2 },
        "late-consumer",
        { observedRevision: windowRevision },
      ),
    ).toBe(false);
    expect(cursor.timeWindow.value).toEqual({ startS: 4.25, endS: 9.75 });
  });

  it("clears stale event, selection, and window when the result identity changes", () => {
    const cursor = useGncLinkedChartCursor();
    cursor.setDatasetIdentity("run-a");
    cursor.pin(7.375, "event-strip", { eventId: "event-a" });
    cursor.setTimeWindow({ startS: 4.25, endS: 9.75 }, "accel");
    const before = cursor.revision.value;

    expect(cursor.setDatasetIdentity("run-b")).toBe(true);
    expect(cursor.datasetIdentity.value).toBe("run-b");
    expect(cursor.cursorTimeS.value).toBeNull();
    expect(cursor.selectedEventId.value).toBeNull();
    expect(cursor.timeWindow.value).toBeNull();
    expect(cursor.revision.value).toBeGreaterThan(before);
    expect(cursor.setDatasetIdentity("run-b")).toBe(false);
  });
});

describe("nearest telemetry moment", () => {
  it("uses closestSampleIndex independently on non-uniform grids", () => {
    const current = dataset([sample(0), sample(1.7), sample(4.2)]);
    const reference = dataset([sample(0), sample(2.9), sample(5.1)]);

    expect(nearestTelemetryMoment(current, 2.8)?.sampleTimeS).toBe(1.7);
    expect(nearestTelemetryMoment(reference, 2.8)?.sampleTimeS).toBe(2.9);
    const snapshot = buildMomentInspectorSnapshot(current, reference, 2.8);
    expect(snapshot?.currentSampleTimeS).toBe(1.7);
    expect(snapshot?.referenceSampleTimeS).toBe(2.9);
  });

  it("resolves current and reference independently at 7.375 s", () => {
    const current = dataset([sample(7.25), sample(7.4), sample(8)]);
    const reference = dataset([sample(7), sample(7.5), sample(8.25)]);
    const snapshot = buildMomentInspectorSnapshot(current, reference, 7.375);
    expect(snapshot?.selectedTimeS).toBe(7.375);
    expect(snapshot?.currentSampleTimeS).toBe(7.4);
    expect(snapshot?.referenceSampleTimeS).toBe(7.5);
  });

  it("returns no moment for empty data or a non-finite target", () => {
    expect(nearestTelemetryMoment(dataset([]), 1)).toBeNull();
    expect(
      nearestTelemetryMoment(dataset([sample(0)]), Number.POSITIVE_INFINITY),
    ).toBeNull();
  });
});

describe("moment inspector projection", () => {
  it("projects position, direction, and the canonical telemetry deltas from the same nearest samples", () => {
    const current = dataset([
      sample(1.7, {
        alt: 125,
        north_m: 3000,
        east_m: 4000,
        speed: 330,
        g: 4.2,
        yaw: 37,
        pitch: 12,
        mach: 0.82,
        q: 42_000,
        fin_deflections: [0.1, -0.2],
        phase: "terminal",
      }),
    ]);
    const reference = dataset([
      sample(1.9, {
        alt: 120,
        north_m: 0,
        east_m: 4000,
        speed: 300,
        g: 3.8,
        yaw: 32,
        pitch: 10,
        mach: 0.8,
        q: 40_000,
        fin_deflections: [0.1],
      }),
    ]);
    const snapshot = buildMomentInspectorSnapshot(current, reference, 1.8);
    expect(snapshot?.rows).toHaveLength(9);
    expect(snapshot?.phase).toBe("terminal");
    expect(
      snapshot?.rows.find((row) => row.key === "horizontalRange"),
    ).toMatchObject({
      current: 5,
      reference: 4,
      delta: 1,
      unit: "km",
    });
    expect(snapshot?.rows.find((row) => row.key === "heading")).toMatchObject({
      current: 37,
      reference: 32,
      delta: 5,
      unit: "deg",
    });
    expect(snapshot?.rows.find((row) => row.key === "altitude")).toMatchObject({
      current: 125,
      reference: 120,
      delta: 5,
      unit: "m",
    });
    expect(
      snapshot?.rows.find((row) => row.key === "dynamicPressure"),
    ).toMatchObject({
      current: 42,
      reference: 40,
      delta: 2,
      unit: "kPa",
    });
    expect(
      snapshot?.rows.find((row) => row.key === "finDeflection")?.current,
    ).toBeCloseTo((0.2 * 180) / Math.PI);
  });

  it("keeps missing optional Mach/fins unavailable instead of coercing zero", () => {
    const snapshot = buildMomentInspectorSnapshot(
      dataset([sample(0, { mach: undefined, fin_deflections: undefined })]),
      dataset([sample(0, { mach: 0.4, fin_deflections: [0.1] })]),
      0,
    );
    expect(snapshot?.rows.find((row) => row.key === "mach")).toMatchObject({
      current: null,
      delta: null,
    });
    expect(
      snapshot?.rows.find((row) => row.key === "finDeflection"),
    ).toMatchObject({
      current: null,
      delta: null,
    });
  });

  it("derives the active guidance law from the effective timeline", () => {
    const current = dataset([sample(0), sample(8)], {
      source: "authored",
      segments: [
        {
          index: 0,
          law_id: "midcourse-pn",
          guard: "time",
          guard_value: 0,
          activated_at_s: 0,
          activated_at_flight_phase: 5,
          exited_at_s: 5,
          exited_at_flight_phase: 11,
        },
        {
          index: 1,
          law_id: "terminal-apn",
          guard: "flight_phase",
          guard_value: 11,
          activated_at_s: 5,
          activated_at_flight_phase: 11,
          exited_at_s: null,
          exited_at_flight_phase: null,
        },
      ],
    });
    expect(buildMomentInspectorSnapshot(current, null, 6)?.guidanceLaw).toBe(
      "terminal-apn",
    );
  });
});
