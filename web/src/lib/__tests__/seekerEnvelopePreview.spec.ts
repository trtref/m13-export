import { describe, expect, it } from "vitest";

import {
  buildSeekerEnvelopePreview,
  sampleSeekerSnrProfile,
  seekerSnrDbAtRange,
} from "@/lib/seekerEnvelopePreview";

describe("seekerEnvelopePreview", () => {
  it("uses exact server defaults and source-tags omitted values", () => {
    const preview = buildSeekerEnvelopePreview({ kind: "IR" });
    expect(preview).not.toBeNull();
    expect(preview?.fovHalfAngleRad).toEqual({
      value: 0.087,
      source: "server-default",
    });
    expect(preview?.maximumRangeM.value).toBe(30_000);
    expect(preview?.snrThresholdDb.value).toBe(8);
    expect(preview?.referenceRangeM).toEqual({
      value: 1_000,
      source: "server-default",
    });
    expect(preview?.nominalSnrDb.value).toBe(20);
    expect(preview?.rangeSnrExponent.value).toBe(4);
  });

  it("matches the canonical SNR threshold-range equation exactly", () => {
    const preview = buildSeekerEnvelopePreview({
      kind: "RFActive",
      max_range_m: 30_000,
      snr_threshold_db: 8,
    });
    expect(preview?.snrThresholdRangeM).toBeCloseTo(
      1_000 * 10 ** ((20 - 8) / 40),
      12,
    );
    expect(preview?.effectiveAcquisitionRangeM).toBeCloseTo(
      1_995.2623149688789,
      9,
    );
    expect(preview?.limitingGate).toBe("snr");
  });

  it.each([
    [500, 20, "range"],
    [1_000, 20, "coincident"],
    [5_000, 20, "snr"],
  ] as const)(
    "classifies max=%s threshold=%s as %s",
    (maxRange, threshold, gate) => {
      const preview = buildSeekerEnvelopePreview({
        kind: "IR",
        max_range_m: maxRange,
        snr_threshold_db: threshold,
      });
      expect(preview?.limitingGate).toBe(gate);
    },
  );

  it("honours authored IR-like inverse-square exponent", () => {
    const preview = buildSeekerEnvelopePreview({
      kind: "IR",
      max_range_m: 10_000,
      snr_threshold_db: 10,
      range_snr_exponent: 2,
    });
    expect(preview?.rangeSnrExponent.source).toBe("authored");
    expect(preview?.snrThresholdRangeM).toBeCloseTo(3_162.2776601683795, 9);
    expect(seekerSnrDbAtRange(1_000, preview!)).toBeCloseTo(20, 12);
  });

  it("returns no preview for absent, non-finite, or out-of-contract inputs", () => {
    expect(buildSeekerEnvelopePreview(null)).toBeNull();
    expect(
      buildSeekerEnvelopePreview({ kind: "IR", max_range_m: Number.NaN }),
    ).toBeNull();
    expect(
      buildSeekerEnvelopePreview({ kind: "IR", reference_range_m: Infinity }),
    ).toBeNull();
    expect(
      buildSeekerEnvelopePreview({ kind: "IR", range_snr_exponent: 0 }),
    ).toBeNull();
  });

  it("resolves and validates the gimbal envelope without pretending it is FOV", () => {
    const preview = buildSeekerEnvelopePreview({
      kind: "Optical",
      is_gimballed: true,
      gimbal_az_limit_rad: 1.2,
      gimbal_el_limit_rad: 0.7,
    });
    expect(preview?.isGimballed).toBe(true);
    expect(preview?.gimbalAzLimitRad).toEqual({
      value: 1.2,
      source: "authored",
    });
    expect(preview?.gimbalElLimitRad).toEqual({
      value: 0.7,
      source: "authored",
    });
  });

  it("samples a deterministic, monotonic clean-path SNR profile", () => {
    const preview = buildSeekerEnvelopePreview({ kind: "IR" })!;
    const first = sampleSeekerSnrProfile(preview, 8);
    const second = sampleSeekerSnrProfile(preview, 8);
    expect(first).toEqual(second);
    expect(first).toHaveLength(8);
    for (let index = 1; index < first.length; index += 1) {
      expect(first[index].rangeM).toBeGreaterThan(first[index - 1].rangeM);
      expect(first[index].snrDb).toBeLessThan(first[index - 1].snrDb);
    }
  });
});
