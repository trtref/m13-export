// @vitest-environment node
// SPDX-License-Identifier: Apache-2.0
//
// Unit suite for the ad-hoc signal catalog that backs the GNC Live Lab
// "Explore" surface. Pins the discipline that matters:
//   * only signals the dataset actually carries are listed (Rule #36);
//   * missing / non-finite values become null gaps, never fabricated 0;
//   * vector / array fields expand per component;
//   * unknown numeric scalars auto-discover under "other" (forward-compat);
//   * XY pairing is same-source only and drops null pairs (Rule #13).
import { describe, expect, it } from "vitest";

import type { TelemetryDataset } from "@/lib/mock-telemetry";
import {
  applyTransform,
  buildSignalCatalog,
  buildXySeries,
  extractSignal,
  mergeCatalogs,
  parseSignalKey,
  signalByKey,
  type SignalSeries,
} from "@/lib/gncSignalCatalog";

function ds(
  samples: Array<Record<string, unknown>>,
  gncTrace: Array<Record<string, unknown>> | null = null,
): TelemetryDataset {
  return {
    samples,
    gncTrace,
    meta: { durationSec: 1 },
  } as unknown as TelemetryDataset;
}

const keysOf = (dataset: TelemetryDataset) =>
  buildSignalCatalog(dataset).map((d) => d.key);

describe("buildSignalCatalog — sample discovery", () => {
  it("lists known scalar fields that carry finite values", () => {
    const catalog = buildSignalCatalog(
      ds([
        { t: 0, alt: 0, alpha: 0.1, q: 100 },
        { t: 0.1, alt: 10, alpha: 0.12, q: 110 },
      ]),
    );
    const keys = catalog.map((d) => d.key);
    expect(keys).toContain("sample:alt");
    expect(keys).toContain("sample:alpha");
    expect(keys).toContain("sample:q");
    const alpha = signalByKey(catalog, "sample:alpha");
    expect(alpha?.unit).toBe("rad");
    expect(alpha?.group).toBe("aero");
  });

  it("omits fields that are entirely missing or non-finite", () => {
    const keys = keysOf(
      ds([
        { t: 0, alt: 0, mach: Number.NaN },
        { t: 0.1, alt: 10, mach: Number.POSITIVE_INFINITY },
      ]),
    );
    expect(keys).toContain("sample:alt");
    expect(keys).not.toContain("sample:mach");
    expect(keys).not.toContain("sample:alpha");
  });

  it("expands fixed-length vectors per component", () => {
    const keys = keysOf(
      ds([
        { t: 0, omega_body: [1, 2, 3] },
        { t: 0.1, omega_body: [1.1, 2.1, 3.1] },
      ]),
    );
    expect(keys).toContain("sample:omega_body[0]");
    expect(keys).toContain("sample:omega_body[1]");
    expect(keys).toContain("sample:omega_body[2]");
  });

  it("expands variable-length arrays only up to the observed length", () => {
    const catalog = buildSignalCatalog(
      ds([
        { t: 0, fin_deflections: [0.1, 0.2, 0.3, 0.4] },
        { t: 0.1, fin_deflections: [0.11, 0.21, 0.31, 0.41] },
      ]),
    );
    const finKeys = catalog
      .map((d) => d.key)
      .filter((k) => k.startsWith("sample:fin_deflections"));
    expect(finKeys).toHaveLength(4);
    expect(finKeys).toContain("sample:fin_deflections[3]");
    expect(finKeys).not.toContain("sample:fin_deflections[4]");
  });

  it("auto-discovers unknown numeric scalars under 'other'", () => {
    const catalog = buildSignalCatalog(
      ds([
        { t: 0, alt: 0, custom_metric: 5, phase: "boost", flag: true },
        { t: 0.1, alt: 10, custom_metric: 6, phase: "boost", flag: false },
      ]),
    );
    const custom = signalByKey(catalog, "sample:custom_metric");
    expect(custom).not.toBeNull();
    expect(custom?.group).toBe("other");
    // Non-numeric fields never become signals.
    expect(catalog.map((d) => d.key)).not.toContain("sample:phase");
    expect(catalog.map((d) => d.key)).not.toContain("sample:flag");
  });

  it("never lists the time base itself as a signal", () => {
    expect(keysOf(ds([{ t: 0, alt: 1 }]))).not.toContain("sample:t");
  });
});

describe("buildSignalCatalog — GNC trace", () => {
  const gncDataset = () =>
    ds(
      [{ t: 0, alt: 0 }],
      [
        {
          t: 0,
          actual: { alpha: 0.1, fin_deflections: [0.1, 0.2] },
          actuator: { fin_cmd: [0.05, 0.06] },
          control: {
            omega_integrator: [1, 2, 3],
            moment_body: [0, 0, 0],
            lqr_gain_fro_norm: 2.5,
          },
        },
        {
          t: 0.1,
          actual: { alpha: 0.12, fin_deflections: [0.11, 0.21] },
          actuator: { fin_cmd: [0.051, 0.061] },
          control: {
            omega_integrator: [1.1, 2.1, 3.1],
            moment_body: [0, 0, 0],
            lqr_gain_fro_norm: 2.6,
          },
        },
      ],
    );

  it("lists curated GNC signals only when a trace is present", () => {
    const keys = keysOf(gncDataset());
    expect(keys).toContain("gnc:actual.alpha");
    expect(keys).toContain("gnc:actuator.fin_cmd[0]");
    expect(keys).toContain("gnc:control.omega_integrator[2]");
    expect(keys).toContain("gnc:control.lqr_gain_fro_norm");
    // 0 is a real value → moment_body components are finite and listed.
    expect(keys).toContain("gnc:control.moment_body[0]");
  });

  it("omits all GNC signals when there is no trace", () => {
    const keys = keysOf(ds([{ t: 0, alt: 0 }], null));
    expect(keys.some((k) => k.startsWith("gnc:"))).toBe(false);
  });
});

describe("extractSignal", () => {
  it("returns the shared time base and null gaps for non-finite values", () => {
    const series = extractSignal(
      ds([
        { t: 0, alt: 5 },
        { t: 0.1, alt: Number.NaN },
        { t: 0.2, alt: 7 },
      ]),
      "sample:alt",
    );
    expect(series.t).toEqual([0, 0.1, 0.2]);
    expect(series.v).toEqual([5, null, 7]);
  });

  it("drops rows whose time is non-finite", () => {
    const series = extractSignal(
      ds([
        { t: 0, alt: 5 },
        { t: Number.NaN, alt: 6 },
      ]),
      "sample:alt",
    );
    expect(series.t).toEqual([0]);
    expect(series.v).toEqual([5]);
  });

  it("indexes into vector components", () => {
    const series = extractSignal(
      ds([{ t: 0, omega_body: [1, 2, 3] }]),
      "sample:omega_body[1]",
    );
    expect(series.v).toEqual([2]);
  });
});

describe("applyTransform", () => {
  const s: SignalSeries = { t: [0, 1, 2], v: [-1, 2, -3] };

  it("raw is identity", () => {
    expect(applyTransform(s, "raw")).toBe(s);
  });

  it("abs takes the magnitude, preserving null", () => {
    const out = applyTransform({ t: [0, 1], v: [-4, null] }, "abs");
    expect(out.v).toEqual([4, null]);
  });

  it("derivative is the backward difference with a null first point", () => {
    const out = applyTransform({ t: [0, 1, 2], v: [0, 10, 30] }, "derivative");
    expect(out.v).toEqual([null, 10, 20]);
  });

  it("derivative yields null across gaps and zero dt", () => {
    const out = applyTransform(
      { t: [0, 0, 1], v: [1, 2, null] },
      "derivative",
    );
    // second point: dt == 0 → null; third point: value null → null.
    expect(out.v).toEqual([null, null, null]);
  });
});

describe("buildXySeries", () => {
  it("pairs two same-source signals by index, dropping null pairs", () => {
    const dataset = ds([
      { t: 0, alt: 0, alpha: 0.1 },
      { t: 1, alt: 10, alpha: Number.NaN },
      { t: 2, alt: 20, alpha: 0.3 },
    ]);
    const xy = buildXySeries(dataset, "sample:alt", "sample:alpha");
    expect(xy.x).toEqual([0, 20]);
    expect(xy.y).toEqual([0.1, 0.3]);
  });

  it("applies the y transform when pairing", () => {
    const dataset = ds([
      { t: 0, alt: 0, alpha: -0.1 },
      { t: 1, alt: 10, alpha: -0.3 },
    ]);
    const xy = buildXySeries(dataset, "sample:alt", "sample:alpha", "raw", "abs");
    expect(xy.y).toEqual([0.1, 0.3]);
  });

  it("refuses to pair across different sources (Rule #13)", () => {
    const dataset = ds(
      [{ t: 0, alt: 0 }],
      [{ t: 0, actual: { alpha: 0.1 } }],
    );
    expect(() =>
      buildXySeries(dataset, "sample:alt", "gnc:actual.alpha"),
    ).toThrow(/shared source/);
  });
});

describe("parseSignalKey", () => {
  it("parses source, path and component index", () => {
    expect(parseSignalKey("gnc:control.omega_integrator[2]")).toEqual({
      source: "gnc",
      path: "control.omega_integrator",
      index: 2,
    });
    expect(parseSignalKey("sample:alt")).toEqual({
      source: "sample",
      path: "alt",
      index: null,
    });
  });

  it("throws on a malformed key", () => {
    expect(() => parseSignalKey("bogus")).toThrow(/malformed/);
  });
});

describe("mergeCatalogs", () => {
  it("unions descriptors by key without duplicates", () => {
    const a = buildSignalCatalog(ds([{ t: 0, alt: 1 }]));
    const b = buildSignalCatalog(ds([{ t: 0, alt: 1, pitch: 5 }]));
    const merged = mergeCatalogs(a, b);
    const keys = merged.map((d) => d.key);
    expect(keys).toContain("sample:alt");
    expect(keys).toContain("sample:pitch");
    expect(keys.filter((k) => k === "sample:alt")).toHaveLength(1);
  });
});
