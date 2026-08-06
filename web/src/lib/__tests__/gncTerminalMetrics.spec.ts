// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/gncTerminalMetrics.spec.ts
//
// J-GNC-SURFACE (Work A) — adversarial + happy-path unit tests for the
// pure terminal-guidance extraction helpers (Rule #57 frontend
// adversarial + Rule #59 test-the-tester). No store, no Plotly — the
// helpers are pure, so the suite drives NaN / empty / partial-sample /
// single-law cases directly.
import { describe, expect, it } from "vitest";

import {
  guidanceProgramTimeline,
  isAugmentedPnRun,
  losRateNormSeries,
  vec3Norm,
  zemNormSeries,
} from "@/lib/gncTerminalMetrics";
import {
  emptyGncGuidanceTrace,
  type GncGuidanceTrace,
  type GncTraceSample,
  type GuidanceProgramEffective,
} from "@/lib/mock-telemetry";

function guidance(partial: Partial<GncGuidanceTrace>): GncGuidanceTrace {
  return {
    ...emptyGncGuidanceTrace(),
    mode: 0,
    accel_cmd_ned: [0, 0, 0],
    has_accel_cmd: false,
    quat_cmd: [1, 0, 0, 0],
    has_quat_cmd: false,
    omega_cmd: [0, 0, 0],
    has_omega_cmd: false,
    thrust_cmd: 0,
    has_thrust_cmd: false,
    los_los_rate: [0, 0, 0],
    has_los_los_rate: false,
    time_to_go: 0,
    has_time_to_go: false,
    angular_accel_cmd_body: [0, 0, 0],
    has_angular_accel_cmd: false,
    diagnostic_kind: 0,
    is_augmented_pn: false,
    los_filter_rejections: 0,
    has_min_range: false,
    min_range_m: 0,
    has_opn_diagnostics: false,
    opn_t_go: 0,
    opn_closing_speed: 0,
    opn_zem: [0, 0, 0],
    ...partial,
  };
}

function sample(t: number, g: GncGuidanceTrace): GncTraceSample {
  // Only the fields the helpers read need to be real; the rest are
  // shaped stubs (the helpers never touch nav/control/actuator/actual).
  return {
    tick: Math.round(t * 100),
    t,
    flight_phase: 0,
    nav_fired: true,
    guidance_fired: true,
    control_fired: true,
    allocation_fired: true,
    tick_us: 0,
    keep_running: true,
    sat_flag: false,
    allocator_saturation_available: true,
    allocator_saturated: false,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    nav: {} as any,
    guidance: g,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    control: {} as any,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    actuator: {} as any,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    actual: {} as any,
  };
}

describe("vec3Norm", () => {
  it("computes the Euclidean norm", () => {
    expect(vec3Norm([3, 4, 0])).toBeCloseTo(5, 9);
  });
  it("returns NaN for a short / absent vector (Rule #13 no throw)", () => {
    expect(Number.isNaN(vec3Norm(null))).toBe(true);
    expect(Number.isNaN(vec3Norm(undefined))).toBe(true);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    expect(Number.isNaN(vec3Norm([1, 2] as any))).toBe(true);
  });
});

describe("zemNormSeries", () => {
  it("emits ‖ZEM‖ only for ticks carrying OPN diagnostics", () => {
    const samples = [
      sample(0, guidance({ has_opn_diagnostics: false, opn_zem: [9, 9, 9] })),
      sample(1, guidance({ has_opn_diagnostics: true, opn_zem: [3, 4, 0] })),
      sample(2, guidance({ has_opn_diagnostics: true, opn_zem: [0, 0, 12] })),
    ];
    const s = zemNormSeries(samples);
    expect(s.t).toEqual([1, 2]); // tick 0 skipped (no diagnostics)
    expect(s.v[0]).toBeCloseTo(5, 9);
    expect(s.v[1]).toBeCloseTo(12, 9);
  });

  it("skips non-finite ZEM (Rule #36 — no fabricated zero)", () => {
    const samples = [
      sample(0, guidance({ has_opn_diagnostics: true, opn_zem: [NaN, 0, 0] })),
      sample(1, guidance({ has_opn_diagnostics: true, opn_zem: [Infinity, 0, 0] })),
      sample(2, guidance({ has_opn_diagnostics: true, opn_zem: [1, 0, 0] })),
    ];
    const s = zemNormSeries(samples);
    expect(s.t).toEqual([2]);
    expect(s.v).toEqual([1]);
  });

  it("returns empty arrays for an empty input", () => {
    expect(zemNormSeries([])).toEqual({ t: [], v: [] });
  });
});

describe("losRateNormSeries", () => {
  it("emits ‖LOS-rate‖ only when has_los_los_rate", () => {
    const samples = [
      sample(0, guidance({ has_los_los_rate: false, los_los_rate: [5, 0, 0] })),
      sample(1, guidance({ has_los_los_rate: true, los_los_rate: [0, 3, 4] })),
    ];
    const s = losRateNormSeries(samples);
    expect(s.t).toEqual([1]);
    expect(s.v[0]).toBeCloseTo(5, 9);
  });
});

describe("isAugmentedPnRun", () => {
  it("is true when any sample flags APN", () => {
    expect(
      isAugmentedPnRun([
        sample(0, guidance({ is_augmented_pn: false })),
        sample(1, guidance({ is_augmented_pn: true })),
      ]),
    ).toBe(true);
  });
  it("is false for a pure-PN run", () => {
    expect(
      isAugmentedPnRun([sample(0, guidance({ is_augmented_pn: false }))]),
    ).toBe(false);
  });
  it("is false for an empty run", () => {
    expect(isAugmentedPnRun([])).toBe(false);
  });
});

describe("guidanceProgramTimeline", () => {
  const eff = (
    over: Partial<GuidanceProgramEffective>,
  ): GuidanceProgramEffective => ({
    source: "authored",
    segments: [],
    ...over,
  });

  it("returns [] for a single-law-default run (Rule #38 — no fake program)", () => {
    expect(
      guidanceProgramTimeline(eff({ source: "single_law_default" }), 30),
    ).toEqual([]);
    expect(guidanceProgramTimeline(null, 30)).toEqual([]);
    expect(guidanceProgramTimeline(undefined, 30)).toEqual([]);
  });

  it("clamps an open final window to the run horizon", () => {
    const bars = guidanceProgramTimeline(
      eff({
        segments: [
          {
            index: 0,
            law_id: "pn",
            guard: "on_launch",
            guard_value: null,
            activated_at_s: 0,
            activated_at_flight_phase: 1,
            exited_at_s: 5,
            exited_at_flight_phase: 3,
          },
          {
            index: 1,
            law_id: "opn",
            guard: "time_to_go_below",
            guard_value: 2,
            activated_at_s: 5,
            activated_at_flight_phase: 3,
            exited_at_s: null, // ran to end
            exited_at_flight_phase: null,
          },
        ],
      }),
      19,
    );
    expect(bars).toHaveLength(2);
    expect(bars[0]).toMatchObject({ startS: 0, endS: 5, activated: true, ranToEnd: false });
    expect(bars[1]).toMatchObject({ startS: 5, endS: 19, activated: true, ranToEnd: true });
  });

  it("marks a never-activated (frozen) segment honestly", () => {
    const bars = guidanceProgramTimeline(
      eff({
        segments: [
          {
            index: 0,
            law_id: "pn",
            guard: "on_launch",
            guard_value: null,
            activated_at_s: null, // never reached
            activated_at_flight_phase: null,
            exited_at_s: null,
            exited_at_flight_phase: null,
          },
        ],
      }),
      30,
    );
    expect(bars).toHaveLength(1);
    expect(bars[0].activated).toBe(false);
    expect(Number.isNaN(bars[0].startS)).toBe(true);
  });
});
