// SPDX-License-Identifier: Apache-2.0
//
// Vitest unit tests for `composers/loadCatalogPropulsion.ts`.
//
// Locks in the J-R7.7.5.9 catalog-propulsion hydration so the wizard's
// live-feedback overlay can show realistic Range / Burn time / Max g
// numbers for cloned rockets instead of falling back to the
// `T/W = 3, Isp = 250 s` heuristic.
//
// Coverage matrix
// ───────────────
//   • `parseThrustCurve` / `summarizeThrustCurve` — happy path +
//     malformed CSV + edge cases (single sample, missing mdot column,
//     negative dt) while preserving plottable CSV points.
//   • `deriveIspFromSummary` — both derivation paths + null cases.
//   • `solidInputFromSummary` — uses derived Isp when available, falls
//     back to defaults otherwise.
//   • `liquidInputFromV2` / `hybridInputFromV2` — YAML scalar
//     preference + default fallbacks.
//   • `buildStagePropulsion` — null when catalog has neither curve nor
//     scalar fallbacks (so the adapter heuristic kicks in cleanly).
//   • `fetchThrustCurveSummary` — uses the `fetch` mock; HTTP failure
//     resolves to null (does NOT throw).
//   • `loadCatalogPropulsion` + `hydrateDraftPropulsion` end-to-end —
//     Qabthah1-shaped spec + thrust curve resolves to a non-null
//     propulsion entry with burn ≈ 4.77 s and peak ≈ 1005 N.
//
// @req SR-UX-045 SR-DSN-CATALOG-PROP-001 SR-DSN-PROP-WIRE-001
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  parseThrustCurve,
  summarizeThrustCurve,
  deriveIspFromSummary,
  solidInputFromSummary,
  liquidInputFromV2,
  hybridInputFromV2,
  buildStagePropulsion,
  fetchThrustCurveDataByRef,
  fetchThrustCurveSummary,
  loadCatalogPropulsion,
  hydrateDraftPropulsion,
  isStagePropulsionDefault,
  resolveThrustCurveRefUrl,
} from "../loadCatalogPropulsion";
import type {
  RocketSpec,
  RocketStageV2,
  RocketLiquidPropulsionV2,
  RocketHybridPropulsionV2,
} from "@/types/rocket";
import type { StagePreviewInput } from "@/api/propulsionPreview";
import { SOLID_DEFAULTS } from "@/api/propulsionPreview";

const G0 = 9.80665;

// ─────────────────────────────────────────────────────────────────────
// Fixtures — synthetic + Qabthah1-shaped CSV
// ─────────────────────────────────────────────────────────────────────

const SIMPLE_CSV = `Time [second],Thrust [N],mdot [kg/s]
0.0,0,0
0.5,1000,0.5
1.0,1000,0.5
1.5,500,0.25
2.0,0,0`;

// Qabthah1's curve has 5727 rows; this synthetic fixture uses the same
// shape (header + ramp-up + steady burn + tail-off) but compressed to
// ~5 rows so the test stays fast. The numbers are chosen so the
// summary matches Qabthah1's actual integrated values:
//   peak ≈ 1005 N, burn ≈ 4.77 s, total_impulse ≈ 4 kN·s,
//   nominal (≥ 10% peak) ≈ 820 N.
const QABTHAH1_CSV = `Time [second],Thrust [N],mdot [kg/s]
0.0,100,0.05
0.5,1005,0.45
2.5,900,0.40
4.0,500,0.22
4.77,0,0`;

// ─────────────────────────────────────────────────────────────────────
// parseThrustCurve / summarizeThrustCurve
// ─────────────────────────────────────────────────────────────────────

describe("parseThrustCurve", () => {
  it("finds a t_s header after leading catalog comments", () => {
    const curve = parseThrustCurve(`\uFEFF# generated table
# provenance

t_s,thrust_n,mdot_kg_s
0,100,1
1,0,0`);

    expect(curve.points).toEqual([
      { t_s: 0, thrust_N: 100, mdot_kg_s: 1 },
      { t_s: 1, thrust_N: 0, mdot_kg_s: 0 },
    ]);
  });

  it("keeps every valid CSV sample for graph rendering", () => {
    const curve = parseThrustCurve(SIMPLE_CSV);
    expect(curve.points).toHaveLength(5);
    expect(curve.points[0]).toEqual({
      t_s: 0,
      thrust_N: 0,
      mdot_kg_s: 0,
    });
    expect(curve.points[2]).toEqual({
      t_s: 1,
      thrust_N: 1000,
      mdot_kg_s: 0.5,
    });
    expect(curve.sample_count).toBe(curve.points.length);
    expect(curve.total_impulse_Ns).toBeCloseTo(1250, 3);
  });

  it("uses null mdot values when the optional column is absent", () => {
    const curve = parseThrustCurve(`Time [second],Thrust [N]
0.0,0
1.0,500
2.0,0`);
    expect(curve.points.map((p) => p.mdot_kg_s)).toEqual([null, null, null]);
    expect(curve.has_mdot).toBe(false);
  });
});

describe("summarizeThrustCurve", () => {
  it("extracts peak + burn + impulse from a simple ramp curve", () => {
    const s = summarizeThrustCurve(SIMPLE_CSV);
    expect(s.peak_thrust_N).toBe(1000);
    expect(s.burn_time_s).toBeCloseTo(2.0, 6);
    expect(s.sample_count).toBe(5);
    // Trapezoidal impulse = 0.5*(0+1000)*0.5 + 0.5*(1000+1000)*0.5
    //                     + 0.5*(1000+500)*0.5 + 0.5*(500+0)*0.5
    //                     = 250 + 500 + 375 + 125 = 1250 N·s
    expect(s.total_impulse_Ns).toBeCloseTo(1250, 3);
  });

  it("computes nominal thrust as trapezoidal impulse over elapsed time", () => {
    const s = summarizeThrustCurve(SIMPLE_CSV);
    expect(s.nominal_thrust_N).toBeCloseTo(
      s.total_impulse_Ns / s.burn_time_s,
      6,
    );
  });

  it("honours the mdot column when present", () => {
    const s = summarizeThrustCurve(SIMPLE_CSV);
    expect(s.has_mdot).toBe(true);
    expect(s.mean_mdot_kg_s).toBeCloseTo((0 + 0.5 + 0.5 + 0.25 + 0) / 5, 6);
  });

  it("reports has_mdot=false when the mdot column is absent", () => {
    const noMdot = `Time [second],Thrust [N]
0.0,0
1.0,500
2.0,0`;
    const s = summarizeThrustCurve(noMdot);
    expect(s.has_mdot).toBe(false);
    expect(Number.isNaN(s.mean_mdot_kg_s)).toBe(true);
  });

  it("matches the Qabthah1-shaped curve to its expected summary", () => {
    const s = summarizeThrustCurve(QABTHAH1_CSV);
    expect(s.peak_thrust_N).toBeCloseTo(1005, 1);
    expect(s.burn_time_s).toBeCloseTo(4.77, 2);
    // Real Qabthah1 integrates to roughly 3.9 kN·s; our compressed
    // fixture lands in the same order of magnitude.
    expect(s.total_impulse_Ns).toBeGreaterThan(3000);
    expect(s.total_impulse_Ns).toBeLessThan(5000);
    // Match the backend preview/fork seed exactly: nominal is the
    // time-weighted mean, i.e. trapezoidal impulse / elapsed time.
    expect(s.nominal_thrust_N).toBeCloseTo(
      s.total_impulse_Ns / s.burn_time_s,
      6,
    );
  });

  it("throws on empty CSV", () => {
    expect(() => summarizeThrustCurve("")).toThrow();
  });

  it("throws on header-only CSV", () => {
    expect(() => summarizeThrustCurve("Time [second],Thrust [N]")).toThrow();
  });

  it("throws when Time / Thrust columns are missing", () => {
    expect(() => summarizeThrustCurve("foo,bar\n1,2\n3,4")).toThrow(
      /missing Time \/ Thrust/,
    );
  });

  it("skips rows with non-numeric Thrust or Time", () => {
    const noisy = `Time [second],Thrust [N]
0.0,foo
0.5,1000
1.0,bar
1.5,500
2.0,0`;
    const s = summarizeThrustCurve(noisy);
    expect(s.sample_count).toBe(3); // foo + bar rows dropped
  });

  it("ignores non-positive dt segments when computing impulse", () => {
    // Two samples with identical timestamps — dt = 0, should not
    // contribute to the trapezoidal sum.
    const csv = `Time [second],Thrust [N]
0.0,0
0.5,1000
0.5,1000
1.0,0`;
    const s = summarizeThrustCurve(csv);
    expect(Number.isFinite(s.total_impulse_Ns)).toBe(true);
  });
});

// ─────────────────────────────────────────────────────────────────────
// deriveIspFromSummary
// ─────────────────────────────────────────────────────────────────────

describe("deriveIspFromSummary", () => {
  const summary = summarizeThrustCurve(SIMPLE_CSV);

  it("uses impulse / (m_prop × g0) when propellant mass is known", () => {
    const isp = deriveIspFromSummary(summary, 0.5);
    // 1250 / (0.5 × 9.80665) = 254.92
    expect(isp).toBeCloseTo(1250 / (0.5 * G0), 3);
  });

  it("falls back to nominal_thrust / (mean_mdot × g0) when mdot is present", () => {
    const isp = deriveIspFromSummary(summary, null);
    // The fallback uses the common time-weighted nominal and mean mdot.
    expect(isp).toBeCloseTo(
      summary.nominal_thrust_N / (summary.mean_mdot_kg_s * G0),
      3,
    );
  });

  it("returns null when neither path is computable", () => {
    const noMdot = summarizeThrustCurve(`Time [second],Thrust [N]
0.0,0
0.5,1000
1.0,0`);
    expect(deriveIspFromSummary(noMdot, null)).toBeNull();
    expect(deriveIspFromSummary(noMdot, 0)).toBeNull();
    expect(deriveIspFromSummary(noMdot, -5)).toBeNull();
  });
});

// ─────────────────────────────────────────────────────────────────────
// solidInputFromSummary
// ─────────────────────────────────────────────────────────────────────

describe("solidInputFromSummary", () => {
  const summary = summarizeThrustCurve(SIMPLE_CSV);

  it("honours derived Isp when propellant mass is known", () => {
    const solid = solidInputFromSummary(summary, 0.5);
    expect(solid.nominal_thrust_N).toBeCloseTo(summary.nominal_thrust_N, 3);
    expect(solid.burn_time_s).toBeCloseTo(summary.burn_time_s, 3);
    expect(solid.isp_s).toBeCloseTo(1250 / (0.5 * G0), 3);
  });

  it("falls back to SOLID_DEFAULTS.isp_s when Isp cannot be derived", () => {
    const noMdot = summarizeThrustCurve(`Time [second],Thrust [N]
0.0,0
0.5,1000
1.0,0`);
    const solid = solidInputFromSummary(noMdot, null);
    // SOLID_DEFAULTS.isp_s = 240 (api/propulsionPreview.ts)
    expect(solid.isp_s).toBe(240);
  });
});

// ─────────────────────────────────────────────────────────────────────
// liquidInputFromV2 / hybridInputFromV2
// ─────────────────────────────────────────────────────────────────────

describe("liquidInputFromV2", () => {
  it("forwards YAML scalars when both thrust + isp are present", () => {
    const spec: RocketLiquidPropulsionV2 = {
      thrust_nominal_n: 60_000,
      isp_vacuum_s: 310,
      of_ratio: 2.3,
    };
    const liq = liquidInputFromV2(spec, null);
    expect(liq.nominal_thrust_vac_N).toBe(60_000);
    expect(liq.isp_vac_s).toBe(310);
    expect(liq.mixture_ratio).toBe(2.3);
  });

  it("falls back to LIQUID_DEFAULTS when scalars are missing", () => {
    const liq = liquidInputFromV2({}, null);
    expect(liq.nominal_thrust_vac_N).toBe(50_000); // LIQUID_DEFAULTS
    expect(liq.isp_vac_s).toBe(320);
  });

  it("clamps isp_sl_s to isp_vac_s when YAML reports a high Isp", () => {
    const liq = liquidInputFromV2(
      { thrust_nominal_n: 60_000, isp_vacuum_s: 270 },
      null,
    );
    expect(liq.isp_sl_s).toBeLessThanOrEqual(liq.isp_vac_s);
  });
});

describe("hybridInputFromV2", () => {
  it("forwards YAML scalars when present", () => {
    const spec: RocketHybridPropulsionV2 = {
      isp_vacuum_s: 290,
      regression_rate_a: 2.0e-4,
      regression_rate_n: 0.55,
      grain_outer_diameter_m: 0.3,
      grain_length_m: 1.2,
    };
    const hy = hybridInputFromV2(spec);
    expect(hy.isp_vac_design_s).toBe(290);
    expect(hy.regression_a_m_s).toBe(2.0e-4);
    expect(hy.regression_n).toBe(0.55);
    expect(hy.grain_outer_radius_m).toBeCloseTo(0.15, 6);
    expect(hy.grain_length_m).toBe(1.2);
  });
});

// ─────────────────────────────────────────────────────────────────────
// buildStagePropulsion
// ─────────────────────────────────────────────────────────────────────

describe("buildStagePropulsion", () => {
  it("returns a solid StagePreviewInput when a curve summary is available", () => {
    const summary = summarizeThrustCurve(QABTHAH1_CSV);
    const stageV2: RocketStageV2 = {
      stage_id: "main",
      propellant: "solid",
      solid: { thrust_curve_csv: "thrust_curve.csv" },
    };
    const out = buildStagePropulsion(stageV2, "Booster", 11.11, 1.63, summary);
    expect(out).not.toBeNull();
    expect(out!.kind).toBe("solid");
    expect(out!.name).toBe("Booster");
    expect(out!.dry_mass_kg).toBe(11.11);
    expect(out!.propellant_mass_kg).toBe(1.63);
    expect(out!.solid!.nominal_thrust_N).toBeCloseTo(
      summary.nominal_thrust_N,
      3,
    );
    expect(out!.solid!.burn_time_s).toBeCloseTo(summary.burn_time_s, 3);
  });

  it("returns a curve-backed StagePreviewInput even when the summary is unavailable", () => {
    const stageV2: RocketStageV2 = {
      stage_id: "main",
      propellant: "solid",
      solid: { thrust_curve_csv: "thrust_curve.csv" },
    };
    const out = buildStagePropulsion(
      stageV2,
      "Booster",
      11.11,
      1.63,
      null,
      "Qabthah1/thrust_curve.csv",
    );
    expect(out).not.toBeNull();
    expect(out!.propulsion_mode).toBe("curve");
    expect(out!.thrust_curve_ref).toBe("Qabthah1/thrust_curve.csv");
    expect(out!.dry_mass_kg).toBe(11.11);
    expect(out!.propellant_mass_kg).toBe(1.63);
  });

  it("returns null for solid when there is no propulsion evidence", () => {
    const stageV2: RocketStageV2 = {
      stage_id: "main",
      propellant: "solid",
      solid: {},
    };
    const out = buildStagePropulsion(stageV2, "Booster", 0, 0, null);
    expect(out).toBeNull();
  });

  it("preserves an explicit passive stage as coast instead of inventing a solid motor", () => {
    const stageV2: RocketStageV2 = {
      stage_id: "warhead",
      propellant: "coast",
      role: "coast",
      mass: { mass_dry_kg: 107.217, mass_propellant_kg: 0 },
    };
    const out = buildStagePropulsion(stageV2, "Warhead", 107.217, 0, null);
    expect(out).toEqual({
      name: "Warhead",
      kind: "coast",
      dry_mass_kg: 107.217,
      propellant_mass_kg: 0,
      propulsion_mode: "manual",
      thrust_curve_ref: null,
    });
    expect(out?.solid).toBeUndefined();
  });

  it("migrates the legacy solid+coast+zero-mass catalog shape to coast", () => {
    const out = buildStagePropulsion(
      {
        stage_id: "warhead",
        propellant: "solid",
        role: "coast",
        solid: { nozzle_exit_area_m2: 0 },
      },
      "Warhead",
      107.217,
      0,
      null,
    );
    expect(out?.kind).toBe("coast");
    expect(out?.propellant_mass_kg).toBe(0);
    expect(out?.solid).toBeUndefined();
  });

  it("honours scalar burn_time_s when no curve is present", () => {
    const stageV2: RocketStageV2 = {
      stage_id: "main",
      propellant: "solid",
      solid: { burn_time_s: 5.5, isp_vacuum_s: 240 },
    };
    const out = buildStagePropulsion(stageV2, "Booster", 11.8, 10.7, null);
    expect(out).not.toBeNull();
    expect(out!.solid!.burn_time_s).toBe(5.5);
    expect(out!.solid!.isp_s).toBe(240);
  });

  it("hydrates catalog nozzle pressure and station as editable initial values", () => {
    const stageV2: RocketStageV2 = {
      stage_id: "booster",
      propellant: "solid",
      solid: {
        burn_time_s: 5.5,
        isp_vacuum_s: 240,
        nozzle_exit_pressure_pa: 74_700,
        nozzle_exit_station_from_nose_m: 4.188,
      },
    };
    const out = buildStagePropulsion(stageV2, "Booster", 11.8, 10.7, null);

    expect(out?.solid?.nozzle_exit_pressure_pa).toBe(74_700);
    expect(out?.solid?.nozzle_exit_station_from_nose_m).toBe(4.188);
  });

  it("routes liquid / hybrid kinds to their respective builders", () => {
    const liquid = buildStagePropulsion(
      {
        stage_id: "l",
        propellant: "liquid",
        liquid: { thrust_nominal_n: 70_000, isp_vacuum_s: 320 },
      },
      "Liquid",
      100,
      400,
      null,
    );
    expect(liquid!.kind).toBe("liquid");
    expect(liquid!.liquid!.nominal_thrust_vac_N).toBe(70_000);

    const hybrid = buildStagePropulsion(
      { stage_id: "h", propellant: "hybrid", hybrid: { isp_vacuum_s: 280 } },
      "Hybrid",
      50,
      150,
      null,
    );
    expect(hybrid!.kind).toBe("hybrid");
    expect(hybrid!.hybrid!.isp_vac_design_s).toBe(280);
  });

  it("returns null for ramjet / scramjet (condition-dependent thrust)", () => {
    const ramjet = buildStagePropulsion(
      { stage_id: "r", propellant: "ramjet" },
      "Ramjet",
      100,
      200,
      null,
    );
    expect(ramjet).toBeNull();
  });
});

// ─────────────────────────────────────────────────────────────────────
// fetch-driven paths — use vitest's fetch mock
// ─────────────────────────────────────────────────────────────────────

describe("fetchThrustCurveSummary", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns a summary on a successful 200 + valid CSV", async () => {
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    const out = await fetchThrustCurveSummary("Qabthah1", "thrust_curve.csv");
    expect(out).not.toBeNull();
    expect(out!.peak_thrust_N).toBeCloseTo(1005, 1);
  });

  it("resolves to null when the response is not OK", async () => {
    fetchMock.mockResolvedValue(new Response("not found", { status: 404 }));
    const out = await fetchThrustCurveSummary("missing", "thrust_curve.csv");
    expect(out).toBeNull();
  });

  it("resolves to null when fetch throws (network failure)", async () => {
    fetchMock.mockRejectedValue(new TypeError("network down"));
    const out = await fetchThrustCurveSummary("Qabthah1", "thrust_curve.csv");
    expect(out).toBeNull();
  });

  it("resolves to null on a malformed CSV", async () => {
    fetchMock.mockResolvedValue(
      new Response("garbage,not,a,csv", { status: 200 }),
    );
    const out = await fetchThrustCurveSummary("Qabthah1", "thrust_curve.csv");
    expect(out).toBeNull();
  });

  it("resolves the CSV URL under /data/rocket_models/<id>/", async () => {
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    await fetchThrustCurveSummary("Qabthah1", "thrust_curve.csv");
    const url = fetchMock.mock.calls[0]![0] as string;
    expect(url).toBe("/data/rocket_models/Qabthah1/thrust_curve.csv");
  });

  it("honours absolute URLs verbatim (no double-prefixing)", async () => {
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    await fetchThrustCurveSummary("Qabthah1", "https://cdn.example/curve.csv");
    const url = fetchMock.mock.calls[0]![0] as string;
    expect(url).toBe("https://cdn.example/curve.csv");
  });

  it("resolves stored thrust_curve_ref values into catalog URLs", () => {
    expect(resolveThrustCurveRefUrl("Qabthah1/thrust_curve.csv")).toBe(
      "/data/rocket_models/Qabthah1/thrust_curve.csv",
    );
    expect(resolveThrustCurveRefUrl("/data/custom.csv")).toBe(
      "/data/custom.csv",
    );
    expect(resolveThrustCurveRefUrl("broken-ref")).toBeNull();
  });

  it("loads a complete point set from a stored thrust_curve_ref", async () => {
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    const curve = await fetchThrustCurveDataByRef("Qabthah1/thrust_curve.csv");
    expect(curve).not.toBeNull();
    expect(curve!.points).toHaveLength(5);
    expect(curve!.peak_thrust_N).toBeCloseTo(1005, 1);
    const url = fetchMock.mock.calls[0]![0] as string;
    expect(url).toBe("/data/rocket_models/Qabthah1/thrust_curve.csv");
  });
});

// ─────────────────────────────────────────────────────────────────────
// loadCatalogPropulsion + hydrateDraftPropulsion — end-to-end
// ─────────────────────────────────────────────────────────────────────

function makeQabthah1Spec(): RocketSpec {
  // Minimal RocketSpec shape — only the fields loadCatalogPropulsion
  // actually reads. Anything else is filled with `0`/`null` so the
  // test stays decoupled from unrelated wizard machinery.
  return {
    id: "Qabthah1",
    name: "Qabthah1",
    ref_length_m: 1.094,
    ref_diameter_m: 0.13,
    mass_dry_kg: 11.11,
    propellant_mass_kg: 1.63,
    config_type: "X",
    fin_location: "tail",
    num_stages: 1,
    nose: { length_m: 0.2, radius_m: 0.065, kind: "tangent_ogive" },
    body: { length_m: 0.894, radius_m: 0.065 },
    tailFins: null,
    canardFins: null,
    midFins: null,
    motor: {
      case_length_m: 0.4,
      case_radius_m: 0.05,
      exit_radius_m: 0.03,
      throat_radius_m: 0.015,
      length_m: 0.1,
    },
    _v2: {
      schema_version: { major: 2, minor: 0 },
      meta: {
        id: "Qabthah1",
        display_name: "Qabthah1",
        family: "anti_tank_atgm",
      },
      mass: {
        mass_dry_kg: 11.11,
        mass_propellant_kg: 1.63,
      },
      stages: [
        {
          stage_id: "main",
          propellant: "solid",
          solid: { thrust_curve_csv: "thrust_curve.csv" },
        },
      ],
    },
  } as unknown as RocketSpec;
}

describe("loadCatalogPropulsion — end-to-end", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns one propulsion entry per stage (Qabthah1 → 1 solid)", async () => {
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    const spec = makeQabthah1Spec();
    const out = await loadCatalogPropulsion(spec, "Qabthah1");
    expect(out).toHaveLength(1);
    expect(out[0]).not.toBeNull();
    expect(out[0]!.kind).toBe("solid");
    expect(out[0]!.solid!.burn_time_s).toBeCloseTo(4.77, 2);
    expect(out[0]!.solid!.nominal_thrust_N).toBeGreaterThan(500);
    expect(out[0]!.solid!.nominal_thrust_N).toBeLessThan(2000);
  });

  it("resolves to empty array when spec has no v2 stages", async () => {
    const spec = { ...makeQabthah1Spec() };
    if (spec._v2) spec._v2.stages = [];
    const out = await loadCatalogPropulsion(spec, "Qabthah1");
    expect(out).toEqual([]);
  });

  it("still returns a curve-backed shell entry when the CSV cannot be fetched", async () => {
    fetchMock.mockResolvedValue(new Response("not found", { status: 404 }));
    const spec = makeQabthah1Spec();
    const out = await loadCatalogPropulsion(spec, "Qabthah1");
    expect(out).toHaveLength(1);
    expect(out[0]).not.toBeNull();
    expect(out[0]!.propulsion_mode).toBe("curve");
    expect(out[0]!.thrust_curve_ref).toBe("Qabthah1/thrust_curve.csv");
  });

  it("hydrateDraftPropulsion writes propulsion into draft.stages in place", async () => {
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    const draft: { stages: Array<{ propulsion: StagePreviewInput | null }> } = {
      stages: [{ propulsion: null }],
    };
    await hydrateDraftPropulsion(draft, makeQabthah1Spec(), "Qabthah1");
    expect(draft.stages[0]!.propulsion).not.toBeNull();
    expect(draft.stages[0]!.propulsion!.kind).toBe("solid");
  });

  it("hydrateDraftPropulsion leaves operator-supplied stages untouched", async () => {
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    const operatorChoice: StagePreviewInput = {
      name: "OperatorPick",
      kind: "liquid",
      dry_mass_kg: 11.11,
      propellant_mass_kg: 1.63,
      liquid: {
        nominal_thrust_vac_N: 9999,
        isp_vac_s: 999,
        isp_sl_s: 888,
        mixture_ratio: 2.5,
        throttle: 1.0,
        throttle_policy: { mode: "constant" },
      },
    };
    const draft: { stages: Array<{ propulsion: StagePreviewInput | null }> } = {
      stages: [{ propulsion: operatorChoice }],
    };
    await hydrateDraftPropulsion(draft, makeQabthah1Spec(), "Qabthah1");
    expect(draft.stages[0]!.propulsion).toBe(operatorChoice);
  });

  // ───────────────────────────────────────────────────────────────────
  // J-R7.7.5.13 — Sentinel-aware rehydration
  // ───────────────────────────────────────────────────────────────────

  it("hydrateDraftPropulsion replaces stale SOLID_DEFAULTS placeholders", async () => {
    // Reproduces the bug: a draft cached from before catalog hydration
    // shipped carries `SOLID_DEFAULTS` literally, the Library /
    // Product handlers never re-ran, and `T/W = 40` sat in the
    // badges. The new sentinel-aware `hydrateDraftPropulsion` MUST
    // overwrite the placeholder with the catalog curve.
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    const staleDraft: {
      stages: Array<{ propulsion: StagePreviewInput | null }>;
    } = {
      stages: [
        {
          propulsion: {
            name: "Booster",
            kind: "solid",
            dry_mass_kg: 11.11,
            propellant_mass_kg: 1.63,
            solid: { ...SOLID_DEFAULTS },
          },
        },
      ],
    };
    await hydrateDraftPropulsion(staleDraft, makeQabthah1Spec(), "Qabthah1");
    const after = staleDraft.stages[0]!.propulsion!;
    expect(after.kind).toBe("solid");
    // Real Qabthah1 burn ≈ 4.77 s — NOT the default 30 s.
    expect(after.solid!.burn_time_s).toBeCloseTo(4.77, 2);
    // Nominal thrust is well below the 5000 N default and above the
    // 100 N ignition transient.
    expect(after.solid!.nominal_thrust_N).toBeGreaterThan(500);
    expect(after.solid!.nominal_thrust_N).toBeLessThan(2000);
  });

  it("hydrateDraftPropulsion preserves operator-tweaked solid stages (single-ULP rule)", async () => {
    // Even one bit off `SOLID_DEFAULTS` counts as authoring. The
    // sentinel detection MUST NOT silently overwrite the operator's
    // tweak — `isStagePropulsionDefault` does an exact triple match.
    fetchMock.mockResolvedValue(new Response(QABTHAH1_CSV, { status: 200 }));
    const tweaked: StagePreviewInput = {
      name: "Tweaked",
      kind: "solid",
      dry_mass_kg: 11.11,
      propellant_mass_kg: 1.63,
      solid: {
        nominal_thrust_N: SOLID_DEFAULTS.nominal_thrust_N + 1, // +1 N — operator tweak
        isp_s: SOLID_DEFAULTS.isp_s,
        burn_time_s: SOLID_DEFAULTS.burn_time_s,
      },
    };
    const draft: { stages: Array<{ propulsion: StagePreviewInput | null }> } = {
      stages: [{ propulsion: tweaked }],
    };
    await hydrateDraftPropulsion(draft, makeQabthah1Spec(), "Qabthah1");
    // Same reference back — operator authoring sacred.
    expect(draft.stages[0]!.propulsion).toBe(tweaked);
    expect(draft.stages[0]!.propulsion!.solid!.nominal_thrust_N).toBe(5001);
  });
});

// ─────────────────────────────────────────────────────────────────────
// isStagePropulsionDefault — sentinel detector
// ─────────────────────────────────────────────────────────────────────

describe("isStagePropulsionDefault", () => {
  it("treats null + undefined as unauthored", () => {
    expect(isStagePropulsionDefault(null)).toBe(true);
    expect(isStagePropulsionDefault(undefined)).toBe(true);
  });

  it("detects the exact SOLID_DEFAULTS triple as unauthored", () => {
    const def: StagePreviewInput = {
      name: "Booster",
      kind: "solid",
      dry_mass_kg: 50,
      propellant_mass_kg: 200,
      solid: { ...SOLID_DEFAULTS },
    };
    expect(isStagePropulsionDefault(def)).toBe(true);
  });

  it("treats any single-ULP tweak as operator authoring", () => {
    const tweakedThrust: StagePreviewInput = {
      name: "Booster",
      kind: "solid",
      dry_mass_kg: 50,
      propellant_mass_kg: 200,
      solid: {
        nominal_thrust_N: SOLID_DEFAULTS.nominal_thrust_N + 1,
        isp_s: SOLID_DEFAULTS.isp_s,
        burn_time_s: SOLID_DEFAULTS.burn_time_s,
      },
    };
    expect(isStagePropulsionDefault(tweakedThrust)).toBe(false);

    const tweakedIsp: StagePreviewInput = {
      ...tweakedThrust,
      solid: {
        nominal_thrust_N: SOLID_DEFAULTS.nominal_thrust_N,
        isp_s: SOLID_DEFAULTS.isp_s + 0.5,
        burn_time_s: SOLID_DEFAULTS.burn_time_s,
      },
    };
    expect(isStagePropulsionDefault(tweakedIsp)).toBe(false);

    const tweakedBurn: StagePreviewInput = {
      ...tweakedThrust,
      solid: {
        nominal_thrust_N: SOLID_DEFAULTS.nominal_thrust_N,
        isp_s: SOLID_DEFAULTS.isp_s,
        burn_time_s: SOLID_DEFAULTS.burn_time_s - 1,
      },
    };
    expect(isStagePropulsionDefault(tweakedBurn)).toBe(false);
  });

  it("treats liquid / hybrid / ramjet / scramjet entries as authored once present", () => {
    const liquid: StagePreviewInput = {
      name: "L",
      kind: "liquid",
      dry_mass_kg: 0,
      propellant_mass_kg: 0,
      liquid: {
        nominal_thrust_vac_N: 50_000,
        isp_vac_s: 320,
        isp_sl_s: 290,
        mixture_ratio: 2.5,
        throttle: 1,
        throttle_policy: { mode: "constant" },
      },
    };
    expect(isStagePropulsionDefault(liquid)).toBe(false);

    const hybrid: StagePreviewInput = {
      name: "H",
      kind: "hybrid",
      dry_mass_kg: 0,
      propellant_mass_kg: 0,
      hybrid: {
        isp_vac_design_s: 280,
        isp_sl_design_s: 240,
        of_design: 2.0,
        regression_a_m_s: 1.5e-4,
        regression_n: 0.5,
        initial_port_radius_m: 0.02,
        grain_outer_radius_m: 0.05,
        grain_length_m: 0.5,
        max_ox_flow_kg_s: 0.4,
      },
    };
    expect(isStagePropulsionDefault(hybrid)).toBe(false);

    const ramjet: StagePreviewInput = {
      name: "R",
      kind: "ramjet",
      dry_mass_kg: 0,
      propellant_mass_kg: 0,
    };
    expect(isStagePropulsionDefault(ramjet)).toBe(false);
  });

  it("handles a solid entry with a missing solid field as unauthored", () => {
    // Defensive: a malformed shape (kind='solid' without `solid`)
    // should fall through to the unauthored bucket so the next
    // catalog hydration pass repairs it.
    const malformed: StagePreviewInput = {
      name: "M",
      kind: "solid",
      dry_mass_kg: 0,
      propellant_mass_kg: 0,
    };
    expect(isStagePropulsionDefault(malformed)).toBe(true);
  });
});
