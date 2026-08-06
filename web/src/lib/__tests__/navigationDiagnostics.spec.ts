import { describe, expect, it } from "vitest";

import {
  covarianceEllipse,
  formatScaleRadiusM,
  navigationCounterEvents,
  niceScaleRadiusM,
} from "@/lib/navigationDiagnostics";
import type { GncTraceSample } from "@/lib/mock-telemetry";

describe("niceScaleRadiusM", () => {
  it("rounds up to the next 1-2-5 step so the drawn ring is readable", () => {
    expect(niceScaleRadiusM(0.24)).toBeCloseTo(0.5, 10);
    expect(niceScaleRadiusM(1.4)).toBeCloseTo(2, 10);
    expect(niceScaleRadiusM(6)).toBeCloseTo(10, 10);
    expect(niceScaleRadiusM(0.03)).toBeCloseTo(0.05, 10);
  });

  it("never rounds below the value it must contain", () => {
    for (const value of [0.001, 0.24, 1, 3, 7.5, 99, 1234]) {
      expect(niceScaleRadiusM(value)!).toBeGreaterThanOrEqual(value);
    }
  });

  it("keeps an exact 1-2-5 value unchanged", () => {
    expect(niceScaleRadiusM(0.5)).toBeCloseTo(0.5, 10);
    expect(niceScaleRadiusM(2)).toBeCloseTo(2, 10);
  });

  it("has no scale for an empty or non-finite plot", () => {
    // A labelled ring on a picture with nothing in it would state a scale the
    // drawing does not have.
    expect(niceScaleRadiusM(0)).toBeNull();
    expect(niceScaleRadiusM(-1)).toBeNull();
    expect(niceScaleRadiusM(Number.NaN)).toBeNull();
    expect(niceScaleRadiusM(Number.POSITIVE_INFINITY)).toBeNull();
  });
});

describe("formatScaleRadiusM", () => {
  it("shows only the decimals the value needs", () => {
    expect(formatScaleRadiusM(0.5)).toBe("0.5");
    expect(formatScaleRadiusM(5)).toBe("5");
    expect(formatScaleRadiusM(0.05)).toBe("0.05");
    expect(formatScaleRadiusM(10)).toBe("10");
  });

  it("degrades visibly on a non-finite radius", () => {
    expect(formatScaleRadiusM(Number.NaN)).toBe("—");
  });
});

describe("navigation covariance projections", () => {
  it("projects the packed N/E covariance with authoritative 95% scaling", () => {
    const ellipse = covarianceEllipse([9, 0, 0, 4, 0, 1], "NE", "95");
    expect(ellipse?.majorM).toBeCloseTo(3 * Math.sqrt(5.991), 10);
    expect(ellipse?.minorM).toBeCloseTo(2 * Math.sqrt(5.991), 10);
    expect(ellipse?.angleDeg).toBeCloseTo(0);
  });

  it("rejects non-finite and non-PSD covariance without clamping it", () => {
    expect(covarianceEllipse([1, 2, 0, 1, 0, 1], "NE", "1sigma")).toBeNull();
    expect(
      covarianceEllipse([1, Number.NaN, 0, 1, 0, 1], "NE", "1sigma"),
    ).toBeNull();
  });
});

describe("navigation counter events", () => {
  it("keeps cumulative deltas aggregated at the retained sample boundary", () => {
    const nav = (accepted: number, rejected: number, propagated: number) => ({
      gps: { accepted, rejected },
      baro: { accepted: accepted + 1, rejected: 0 },
      mag: { accepted: 0, rejected },
      imu: { propagated },
    });
    const trace = [
      { t: 4, nav: nav(0, 0, 0) },
      { t: 5, nav: nav(3, 2, 20) },
    ] as unknown as GncTraceSample[];
    const events = navigationCounterEvents(trace, 0, 5);
    expect(events).toEqual([
      {
        timeS: 5,
        intervalStartS: 4,
        kind: "accepted",
        count: 6,
        sensors: ["GPS", "BARO"],
      },
      {
        timeS: 5,
        intervalStartS: 4,
        kind: "rejected",
        count: 4,
        sensors: ["GPS", "MAG"],
      },
      { timeS: 5, intervalStartS: 4, kind: "imu", count: 20, sensors: ["IMU"] },
    ]);
  });

  it("ignores counter resets instead of creating negative or fabricated events", () => {
    const trace = [
      {
        t: 1,
        nav: { gps: { accepted: 5, rejected: 2 }, imu: { propagated: 10 } },
      },
      {
        t: 2,
        nav: { gps: { accepted: 0, rejected: 0 }, imu: { propagated: 0 } },
      },
    ] as unknown as GncTraceSample[];
    expect(navigationCounterEvents(trace, 0, 2)).toEqual([]);
  });
});
