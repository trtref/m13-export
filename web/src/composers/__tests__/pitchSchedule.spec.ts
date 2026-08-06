/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
import { describe, expect, it } from "vitest";
import {
  parsePitchScheduleCsv,
  validatePitchSchedule,
} from "@/composers/pitchSchedule";
import { designPitchSchedule } from "@/composers/designPitchSchedule";
import { MAX_PITCH_SCHEDULE_POINTS, type PitchScheduleRow } from "@/types/gnc";

describe("parsePitchScheduleCsv", () => {
  it("parses comma-separated t,deg rows", () => {
    const rows = parsePitchScheduleCsv("0,85\n3,82\n6,80");
    expect(rows).toEqual([
      { timeS: 0, pitchDeg: 85 },
      { timeS: 3, pitchDeg: 82 },
      { timeS: 6, pitchDeg: 80 },
    ]);
  });

  it("tolerates a non-numeric header row, blank lines, and ; or tab", () => {
    const rows = parsePitchScheduleCsv("t_s,deg\n\n0;85\n3\t82\n");
    expect(rows).toEqual([
      { timeS: 0, pitchDeg: 85 },
      { timeS: 3, pitchDeg: 82 },
    ]);
  });

  it("preserves the optional bearing column used by generated references", () => {
    const rows = parsePitchScheduleCsv(
      "time_s,pitch_deg,bearing_deg\n0,85,67.2\n3,82,67.4",
    );
    expect(rows).toEqual([
      { timeS: 0, pitchDeg: 85, bearingDeg: 67.2 },
      { timeS: 3, pitchDeg: 82, bearingDeg: 67.4 },
    ]);
  });

  it("caps at MAX_PITCH_SCHEDULE_POINTS", () => {
    const lines = Array.from(
      { length: MAX_PITCH_SCHEDULE_POINTS + 10 },
      (_, i) => `${i},${45 - i * 0.1}`,
    ).join("\n");
    expect(parsePitchScheduleCsv(lines)).toHaveLength(
      MAX_PITCH_SCHEDULE_POINTS,
    );
  });

  it("returns empty for junk", () => {
    expect(parsePitchScheduleCsv("hello\nworld")).toEqual([]);
  });
});

describe("validatePitchSchedule", () => {
  it("passes an empty schedule (mode holds γ₀)", () => {
    expect(validatePitchSchedule([])).toBeNull();
  });

  it("passes a clean 3-knot schedule", () => {
    const rows: PitchScheduleRow[] = [
      { timeS: 0, pitchDeg: 85 },
      { timeS: 3, pitchDeg: 80 },
      { timeS: 6, pitchDeg: 75 },
    ];
    expect(validatePitchSchedule(rows)).toBeNull();
  });

  it("flags a single-knot schedule as tooFew", () => {
    expect(validatePitchSchedule([{ timeS: 0, pitchDeg: 85 }])).toBe("tooFew");
  });

  it("flags a non-finite value", () => {
    expect(
      validatePitchSchedule([
        { timeS: 0, pitchDeg: 85 },
        { timeS: NaN, pitchDeg: 80 },
      ]),
    ).toBe("nonFinite");
  });

  it("flags a non-finite bearing", () => {
    expect(
      validatePitchSchedule([
        { timeS: 0, pitchDeg: 85, bearingDeg: 67 },
        { timeS: 3, pitchDeg: 80, bearingDeg: Number.POSITIVE_INFINITY },
      ]),
    ).toBe("nonFinite");
  });

  it("flags an out-of-envelope pitch", () => {
    expect(
      validatePitchSchedule([
        { timeS: 0, pitchDeg: 85 },
        { timeS: 3, pitchDeg: 120 },
      ]),
    ).toBe("envelope");
  });

  it("flags non-strictly-increasing time", () => {
    expect(
      validatePitchSchedule([
        { timeS: 0, pitchDeg: 85 },
        { timeS: 3, pitchDeg: 80 },
        { timeS: 3, pitchDeg: 75 },
      ]),
    ).toBe("monotonic");
  });
});

describe("designPitchSchedule", () => {
  it("matches the Python designer (shape mode) knot-for-knot", () => {
    // Reference: tools/design_pitch_schedule.py --knots 5 --gamma0-deg 85
    //            --t-end 12 --thrust 40 --v0 30
    const rows = designPitchSchedule({
      knots: 5,
      gamma0Deg: 85,
      tEndS: 12,
      thrustMps2: 40,
      v0Mps: 30,
    });
    const times = rows.map((r) => r.timeS);
    const pitches = rows.map((r) => r.pitchDeg);
    expect(times).toEqual([0.0, 3.0, 6.0, 9.0, 12.0]);
    expect(pitches).toEqual([85.0, 82.154268, 80.598285, 79.452269, 78.522963]);
  });

  it("matches the Python designer (target-apogee mode) knot-for-knot", () => {
    // Reference: tools/design_pitch_schedule.py --knots 6 --gamma0-deg 85
    //            --t-end 12 --target-apogee-m 4000 --v0 30
    const rows = designPitchSchedule({
      knots: 6,
      gamma0Deg: 85,
      tEndS: 12,
      targetApogeeM: 4000,
      v0Mps: 30,
    });
    const times = rows.map((r) => r.timeS);
    const pitches = rows.map((r) => r.pitchDeg);
    expect(times).toEqual([0.0, 2.4, 4.8, 7.2, 9.6, 12.0]);
    expect(pitches).toEqual([
      85.0, 83.171612, 82.355983, 81.79804, 81.36598, 81.009973,
    ]);
  });

  it("is deterministic", () => {
    const a = designPitchSchedule({ knots: 6, gamma0Deg: 85, tEndS: 12 });
    const b = designPitchSchedule({ knots: 6, gamma0Deg: 85, tEndS: 12 });
    expect(a).toEqual(b);
  });

  it("produces strictly-increasing times inside the envelope", () => {
    const rows = designPitchSchedule({ knots: 10, gamma0Deg: 89, tEndS: 15 });
    for (let i = 1; i < rows.length; i += 1) {
      expect(rows[i].timeS).toBeGreaterThan(rows[i - 1].timeS);
    }
    for (const r of rows) {
      expect(r.pitchDeg).toBeGreaterThanOrEqual(-90);
      expect(r.pitchDeg).toBeLessThanOrEqual(90);
    }
    // The design must survive the client validator it will seed.
    expect(validatePitchSchedule(rows)).toBeNull();
  });

  it("first knot equals the launch angle", () => {
    const rows = designPitchSchedule({ knots: 5, gamma0Deg: 82.5, tEndS: 8 });
    expect(rows[0].pitchDeg).toBeCloseTo(82.5, 6);
    expect(rows[0].timeS).toBe(0);
  });

  it("rejects < 2 or > MAX_PITCH_SCHEDULE_POINTS knots", () => {
    expect(() =>
      designPitchSchedule({ knots: 1, gamma0Deg: 85, tEndS: 12 }),
    ).toThrow();
    expect(() =>
      designPitchSchedule({
        knots: MAX_PITCH_SCHEDULE_POINTS + 1,
        gamma0Deg: 85,
        tEndS: 12,
      }),
    ).toThrow();
  });
});
