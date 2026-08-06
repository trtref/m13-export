import { describe, expect, it } from "vitest";
import rajProperties from "../../../public/data/rocket_models/rocket_canard_warhead_raj/rocket_properties.json";
import {
  FRG_PROFILE_GAIN_NAMES,
  formatExactNumber,
  formatExactNumberArray,
} from "../frgSurfaceContract";

/**
 * The gain card renders every rational coefficient through
 * `formatExactNumberArray` and parses the same string straight back into the
 * draft on change. A lossy formatter therefore does not merely mis-display a
 * number, it rewrites the authored value the moment an operator touches the
 * field. These tests pin the round-trip, and pin it against the coefficients
 * the shipped raj catalog actually carries rather than invented samples.
 */
describe("frg coefficient display fidelity", () => {
  it("round-trips every raj rational coefficient exactly", () => {
    const regimeGains = (rajProperties as Record<string, any>)
      .frg_control_profile?.regime_gains;
    expect(regimeGains).toBeTruthy();

    const coefficients: number[] = [];
    for (const regimes of Object.values<any>(regimeGains)) {
      for (const bands of Object.values<any>(regimes)) {
        if (!Array.isArray(bands)) continue;
        for (const band of bands) {
          for (const gain of FRG_PROFILE_GAIN_NAMES) {
            for (const part of ["num", "den"] as const) {
              const values = band?.[`${gain}_${part}`];
              if (Array.isArray(values)) coefficients.push(...values);
            }
          }
        }
      }
    }
    // Guards against a silently emptied traversal reporting a vacuous pass.
    expect(coefficients.length).toBeGreaterThan(200);

    const lossy = coefficients.filter(
      (value) => Number(formatExactNumber(value)) !== value,
    );
    expect(lossy).toEqual([]);
  });

  it("keeps the terminal rate numerator that toPrecision(6) destroyed", () => {
    // PILOT.CPP:730 a = 0.3980991000035 folded into 4.241.
    const authored = 1.6883382831148435;
    expect(Number(formatExactNumber(authored))).toBe(authored);
    // The regression this replaces: 1.68834, a 1.0e-6 relative shift.
    const lossy = Number(authored.toPrecision(6));
    expect(Math.abs(lossy - authored) / authored).toBeGreaterThan(1e-7);
  });

  it("formats arrays as a parseable comma list and empties to ''", () => {
    expect(formatExactNumberArray([0.89591125, -1.3439725e-6])).toBe(
      "0.89591125, -1.3439725e-6",
    );
    expect(formatExactNumberArray([])).toBe("");
    expect(formatExactNumberArray(undefined)).toBe("");
    for (const text of formatExactNumberArray([2.03, 0.0001]).split(", ")) {
      expect(Number.isFinite(Number(text))).toBe(true);
    }
  });

  it("prefers the shorter of the two lossless renderings", () => {
    expect(formatExactNumber(9.06e-8)).toBe("9.06e-8");
    expect(formatExactNumber(0.89591125)).toBe("0.89591125");
    expect(formatExactNumber(0)).toBe("0");
  });

  it("passes non-finite values through instead of throwing", () => {
    expect(formatExactNumber(Number.NaN)).toBe("NaN");
    expect(formatExactNumber(Number.POSITIVE_INFINITY)).toBe("Infinity");
  });
});
