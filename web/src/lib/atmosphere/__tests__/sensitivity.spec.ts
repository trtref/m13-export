/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * J-ENV-MSIS Phase 5E — atmosphere sensitivity comparison helpers.
 *
 * Locks the pure comparison contract the Live-Lab panel builds its
 * disclosure from:
 *   1. a dataset WITHOUT provenance resolves to the ISA reference (the
 *      server only emits provenance when a profile resolved),
 *   2. `differs` is exactly "profile ids differ",
 *   3. deltas are current − reference, and NEVER fabricated when either
 *      side lacks a finite value (Rule #36),
 *   4. deterministic — pure function of the inputs (Rule #20).
 */
import { describe, expect, it } from "vitest";

import {
  compareAtmospheres,
  isIsaProfile,
  resolveProfileId,
} from "@/lib/atmosphere/sensitivity";

describe("resolveProfileId / isIsaProfile", () => {
  it("null / missing provenance resolves to the ISA reference", () => {
    expect(resolveProfileId(null)).toBe("isa_standard");
    expect(resolveProfileId(undefined)).toBe("isa_standard");
    expect(isIsaProfile(resolveProfileId(null))).toBe(true);
  });

  it("provenance with a profile id resolves verbatim", () => {
    expect(resolveProfileId({ profile_id: "tropical_avg_solaravg" })).toBe(
      "tropical_avg_solaravg",
    );
    expect(isIsaProfile("tropical_avg_solaravg")).toBe(false);
  });
});

describe("compareAtmospheres", () => {
  const isaSide = { provenance: null, apogeeM: 10_000, maxQPa: 80_000 };
  const msisSide = {
    provenance: { profile_id: "midlat_avg_solaravg", f107: 140, ap: 15 },
    apogeeM: 10_600,
    maxQPa: 76_500,
  };

  it("flags differs when reference=ISA(null) and current=MSIS", () => {
    const r = compareAtmospheres(isaSide, msisSide);
    expect(r.differs).toBe(true);
    expect(r.refProfileId).toBe("isa_standard");
    expect(r.curProfileId).toBe("midlat_avg_solaravg");
  });

  it("computes current − reference deltas", () => {
    const r = compareAtmospheres(isaSide, msisSide);
    expect(r.deltaApogeeM).toBe(600);
    expect(r.deltaMaxQPa).toBe(-3500);
  });

  it("same profile on both sides → differs=false (deltas still computed)", () => {
    const r = compareAtmospheres(msisSide, {
      ...msisSide,
      apogeeM: 10_700,
    });
    expect(r.differs).toBe(false);
    expect(r.deltaApogeeM).toBe(100);
  });

  it("missing / non-finite KPI on either side → null delta (Rule #36)", () => {
    const noApogee = { ...isaSide, apogeeM: null };
    expect(compareAtmospheres(noApogee, msisSide).deltaApogeeM).toBeNull();
    expect(compareAtmospheres(isaSide, { ...msisSide, maxQPa: Number.NaN }).deltaMaxQPa).toBeNull();
    // the OTHER delta still resolves — a missing apogee must not blank max-Q
    expect(compareAtmospheres(noApogee, msisSide).deltaMaxQPa).toBe(-3500);
  });

  it("deterministic — same inputs, same output (Rule #20)", () => {
    const a = compareAtmospheres(isaSide, msisSide);
    const b = compareAtmospheres(isaSide, msisSide);
    expect(a).toEqual(b);
  });
});
