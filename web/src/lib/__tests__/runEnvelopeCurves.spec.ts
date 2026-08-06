// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/runEnvelopeCurves.spec.ts
//
// J-GNC-SURFACE Work D (part 1) — adversarial unit tests for the pure
// envelope aggregations (Rule #57 + #59).
import { describe, expect, it } from "vitest";

import {
  dragPolarPoints,
  qAlphaEnvelopePoints,
  vnDiagramPoints,
} from "@/lib/runEnvelopeCurves";
import type { TelemetrySample } from "@/lib/mock-telemetry";

function sample(p: Partial<TelemetrySample> & { t: number }): TelemetrySample {
  return {
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "boost",
    ...p,
  };
}

describe("dragPolarPoints", () => {
  it("keeps only ticks with both CA and CN", () => {
    const p = dragPolarPoints([
      sample({ t: 0, CA: 0.3, CN: 0.2 }),
      sample({ t: 1, CA: 0.35 }), // no CN ⇒ dropped
      sample({ t: 2, CN: 0.4 }), // no CA ⇒ dropped
      sample({ t: 3, CA: 0.32, CN: 0.5 }),
    ]);
    expect(p.x).toEqual([0.3, 0.32]);
    expect(p.y).toEqual([0.2, 0.5]);
  });

  it("drops non-finite coefficients", () => {
    const p = dragPolarPoints([sample({ t: 0, CA: NaN, CN: 0.2 })]);
    expect(p.x).toEqual([]);
  });
});

describe("vnDiagramPoints", () => {
  it("maps (speed, g) points", () => {
    const p = vnDiagramPoints([
      sample({ t: 0, speed: 100, g: 2 }),
      sample({ t: 1, speed: 250, g: 5.5 }),
    ]);
    expect(p.x).toEqual([100, 250]);
    expect(p.y).toEqual([2, 5.5]);
  });
});

describe("qAlphaEnvelopePoints", () => {
  it("converts alpha rad→deg and pairs with Q", () => {
    const p = qAlphaEnvelopePoints([
      sample({ t: 0, q: 5000, alpha: Math.PI / 180 }), // 1°
      sample({ t: 1, q: 6000 }), // no alpha ⇒ dropped
    ]);
    expect(p.x).toHaveLength(1);
    expect(p.x[0]).toBeCloseTo(1, 6);
    expect(p.y[0]).toBe(5000);
  });

  it("returns empty for empty input", () => {
    expect(qAlphaEnvelopePoints([])).toEqual({ x: [], y: [] });
  });
});
