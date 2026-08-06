// SPDX-License-Identifier: Apache-2.0
//
// J-CINEMA.MASS-FIX (2026-06-17) — the mock-preview generator (the
// server-offline fallback fired from `useSimStore.startMockRun`'s catch)
// previously omitted `mass`, so the 3D HUD fell back to a CONSTANT 130 kg +
// FUEL 100% that never depleted. This regression guards that the mock now
// emits a realistic depleting mass AND that it survives the HUD adapter
// (instead of the synthetic full-tank default).

import { describe, it, expect } from "vitest";

import { generateMockTelemetry } from "../mock-telemetry";
import { telemetrySampleToSnapshot } from "@/components/playground/useSimHud";

describe("generateMockTelemetry — J-CINEMA.MASS-FIX mass channel", () => {
  const data = generateMockTelemetry({ dt: 0.05, seed: 42 });

  it("emits a wet mass (~130 kg) at ignition depleting to dry (~80 kg) by burnout", () => {
    const first = data.samples[0]!;
    expect(first.mass!).toBeCloseTo(130, 0);
    // Boost ends at t = 6 s; any later sample sits at the dry mass.
    const postBoost = data.samples.find((s) => s.t >= 6.5)!;
    expect(postBoost.mass!).toBeCloseTo(80, 0);
    expect(postBoost.mass!).toBeLessThan(first.mass!);
  });

  it("the HUD adapter shows the real depleting mass, NOT the frozen 130 kg fallback", () => {
    const postBoost = data.samples.find((s) => s.t >= 6.5)!;
    const snap = telemetrySampleToSnapshot(postBoost);
    expect(snap.mass).toBeCloseTo(80, 0);
    // The pre-fix bug: the adapter substituted a constant full-tank default.
    expect(snap.mass).not.toBe(130);
  });
});
