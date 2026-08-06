// SPDX-License-Identifier: Apache-2.0
//
// loadCatalogPropulsion.ts — hydrate `stage.propulsion` from the
// catalog's `thrust_curve.csv` (J-R7.7.5.9 fix for the live-feedback
// "T/W = 3.0 fallback" surfaced during the J-R7.7.5.8 audit).
//
// Background
// ----------
// The wizard's `vehicleDraftFromSpec()` reads frame + mass from
// `rocket_properties.yaml` but skips the propulsion block — partly
// because the v2 schema for solid stages typically points to an
// external `thrust_curve.csv` instead of carrying a scalar
// `nominal_thrust_N`. As a result, every cloned rocket arrives at
// Page 1.3 with `stages[i].propulsion = null`, the design-feedback
// adapter (`draftToDesignSpec.ts`) falls back to its
// `T/W = 3, Isp = 250 s` heuristic, and badges like Range / Burn time
// / Max g report numbers that do not match the rocket the operator
// actually picked (e.g. Qabthah1 ATGM showed Burn = 120 s while the
// real catalog `thrust_curve.csv` integrates to ~4.77 s).
//
// What this module does
// ---------------------
// 1. Parse the catalog `thrust_curve.csv` (Time, Thrust [N],
//    optional `mdot [kg/s]`) into summary stats:
//      - `peak_thrust_N`        — max(Thrust)
//      - `nominal_thrust_N`     — mean over rows above 10% of peak
//                                  (avoids the ignition transient
//                                  weighting the average down)
//      - `burn_time_s`          — last_time − first_time
//      - `total_impulse_Ns`     — ∫ thrust dt (trapezoidal)
//      - `isp_s`                — Isp = total_impulse / (m_prop × g0)
//                                  when `m_prop` is provided, else
//                                  fall back to (impulse / mdot×g0)
//                                  using mdot if present in the CSV.
//
// 2. Build a `StagePreviewInput` (the shape the wizard's propulsion
//    composer + `extractPropulsionFromStage()` already consume).
//
// 3. Walk every stage in `RocketYamlV2::stages` and load the matching
//    CSV concurrently. Missing CSVs degrade silently to `null` so the
//    legacy heuristic still kicks in.
//
// Wired by
// --------
//   - `RocketLibraryView.vue` clone-and-edit handler.
//   - `RocketProductPageView.vue` "Open in Wizard" button.
//   - Future Page10Entry rocket import flow.
//
// @req SR-UX-045 SR-DSN-PROP-WIRE-001 SR-DSN-CATALOG-PROP-001
//
// J-R7.7.5.9 — Catalog Propulsion Hydration.

import type {
  RocketSpec,
  RocketStageV2,
  RocketSolidPropulsionV2,
  RocketLiquidPropulsionV2,
  RocketHybridPropulsionV2,
} from "@/types/rocket";
import type {
  StagePreviewInput,
  SolidStageInput,
  LiquidStageInput,
  HybridStageInput,
} from "@/api/propulsionPreview";
import {
  SOLID_DEFAULTS,
  LIQUID_DEFAULTS,
  HYBRID_DEFAULTS,
} from "@/api/propulsionPreview";
import { parseCsvTable } from "@/lib/csvTable";

// ─────────────────────────────────────────────────────────────────────
// Default-propulsion sentinel (J-R7.7.5.13)
// ─────────────────────────────────────────────────────────────────────
//
// The wizard's `PropulsionComposerPane` emits `SOLID_DEFAULTS`
// (5000 N / 240 s / 30 s) for any stage that arrives without
// hydrated catalog data — the operator has done no authoring yet, but
// the composer still has to emit *something* to the draft so the
// downstream design-feedback adapter can compute T/W. Combined with
// `J-R7.7.5.12`'s propellant-consistency clip, this produces
// T/W = 40 and Burn = 0.8 s on Qabthah1 (an anti-tank ATGM with a
// real 1005 N / 4.77 s catalog thrust curve) — wildly wrong, and
// surfaced by the J-R7.7.5.13 page-1.1 audit.
//
// Root cause: `hydrateDraftPropulsion()` only replaces `null` entries,
// not entries that hold the literal `SOLID_DEFAULTS`. Stale drafts
// rehydrated from `localStorage` (the v2 key was bumped *before*
// catalog hydration shipped) therefore re-display the wrong numbers
// in perpetuity.
//
// The fix: treat exact `SOLID_DEFAULTS` matches as "unauthored" so
// every catalog-clone path (Library "Open", Product "Open in Wizard",
// `VehicleWizardLayout.onMounted` rehydrate) refreshes from the real
// `thrust_curve.csv`. Operator edits — even by a single ULP — bypass
// the sentinel and stay untouched.
//
// @req SR-DSN-CATALOG-PROP-002

/**
 * True when `propulsion` carries no operator authoring — either
 * because it is `null` / `undefined`, or because it is a solid stage
 * holding the literal `SOLID_DEFAULTS` triple (nominal_thrust_N=5000,
 * isp_s=240, burn_time_s=30). The exact-match check keeps operator
 * tweaks safe; the chance of a real motor authored at 5000/240/30 N
 * exactly is negligible compared to the visible-bug cost.
 *
 * Liquid / hybrid / ramjet / scramjet entries always count as
 * authored once present — the catalog has at most one liquid /
 * hybrid rocket per family today and the sentinel detection cost is
 * not worth it.
 *
 * @req SR-DSN-CATALOG-PROP-002
 */
export function isStagePropulsionDefault(
  prop: StagePreviewInput | null | undefined,
): boolean {
  if (prop == null) return true;
  if (prop.kind !== "solid") return false;
  const s = prop.solid;
  if (!s) return true;
  return (
    s.nominal_thrust_N === SOLID_DEFAULTS.nominal_thrust_N &&
    s.isp_s === SOLID_DEFAULTS.isp_s &&
    s.burn_time_s === SOLID_DEFAULTS.burn_time_s
  );
}

export function catalogThrustCurveRefFromStageV2(
  stageV2: RocketStageV2,
  rocketId: string,
): string | null {
  const csvPath =
    stageV2.solid?.thrust_curve_csv ??
    stageV2.liquid?.thrust_curve_csv ??
    stageV2.hybrid?.thrust_curve_csv ??
    null;
  return csvPath ? `${rocketId}/${csvPath}` : null;
}

// Standard gravity (mirrors `jihad::constants::G0`).
const G0 = 9.80665;

// ─────────────────────────────────────────────────────────────────────
// Thrust curve parser
// ─────────────────────────────────────────────────────────────────────

export interface ThrustCurveSummary {
  /** Peak instantaneous thrust [N] over the burn. */
  peak_thrust_N: number;
  /** Mean thrust [N] over the powered window (rows ≥ 10 % of peak). */
  nominal_thrust_N: number;
  /** Burn duration [s] = last_time − first_time. */
  burn_time_s: number;
  /** Total impulse [N·s] (trapezoidal ∫ thrust dt). */
  total_impulse_Ns: number;
  /** Number of valid samples consumed. */
  sample_count: number;
  /** True when the CSV exposed a per-row `mdot [kg/s]` column. */
  has_mdot: boolean;
  /** Mean mass-flow rate [kg/s] when `has_mdot`, else NaN. */
  mean_mdot_kg_s: number;
}

export interface ThrustCurvePoint {
  /** Sample time [s], copied from the catalog CSV. */
  t_s: number;
  /** Instantaneous thrust [N], copied from the catalog CSV. */
  thrust_N: number;
  /** Mass-flow rate [kg/s] when the CSV exposes it, else null. */
  mdot_kg_s: number | null;
}

export interface ThrustCurveData extends ThrustCurveSummary {
  /** Valid CSV samples in file order. */
  points: ThrustCurvePoint[];
}

interface ThrustCurveRow {
  t: number;
  th: number;
  md: number;
}

function readThrustCurveRows(csvText: string): ThrustCurveRow[] {
  const table = parseCsvTable(csvText, "thrust_curve CSV");
  const header = table.header.cells.map((h) => h.trim().toLowerCase());
  const tIdx = header.findIndex((h) => h.startsWith("time") || h === "t_s");
  const thIdx = header.findIndex((h) => h.startsWith("thrust"));
  const mdIdx = header.findIndex((h) => h.startsWith("mdot"));
  if (tIdx < 0 || thIdx < 0) {
    throw new Error(
      `thrust_curve CSV missing Time / Thrust columns; header=${header.join(",")}`,
    );
  }

  const rows: ThrustCurveRow[] = [];
  for (const record of table.rows) {
    const cells = record.cells;
    const t = Number(cells[tIdx]);
    const th = Number(cells[thIdx]);
    const md = mdIdx >= 0 ? Number(cells[mdIdx]) : Number.NaN;
    if (!Number.isFinite(t) || !Number.isFinite(th)) continue;
    rows.push({ t, th, md });
  }
  if (rows.length < 2) {
    throw new Error("thrust_curve CSV had fewer than 2 valid samples");
  }
  return rows;
}

function summarizeRows(rows: ThrustCurveRow[]): ThrustCurveSummary {
  // Peak. The nominal value is computed below from the same trapezoidal
  // impulse / elapsed-time rule used by the backend preview and fork seed.
  // A previous row-count mean over the powered window disagreed whenever
  // samples were non-uniformly spaced, making a no-edit catalog fork appear
  // to contain an operator thrust edit.
  let peak = 0;
  for (const r of rows) {
    if (r.th > peak) peak = r.th;
  }

  // Burn time + total impulse (trapezoidal).
  const burn = rows[rows.length - 1]!.t - rows[0]!.t;
  let impulse = 0;
  for (let i = 1; i < rows.length; i++) {
    const dt = rows[i]!.t - rows[i - 1]!.t;
    if (dt <= 0) continue;
    impulse += 0.5 * (rows[i]!.th + rows[i - 1]!.th) * dt;
  }
  const nominal = burn > 0 ? impulse / burn : peak;

  // Mean mdot (if the column exists).
  let mdotSum = 0;
  let mdotCount = 0;
  for (const r of rows) {
    if (Number.isFinite(r.md)) {
      mdotSum += r.md;
      mdotCount++;
    }
  }
  const hasMdot = mdotCount > 0;
  const meanMdot = hasMdot ? mdotSum / mdotCount : Number.NaN;

  return {
    peak_thrust_N: peak,
    nominal_thrust_N: nominal,
    burn_time_s: burn,
    total_impulse_Ns: impulse,
    sample_count: rows.length,
    has_mdot: hasMdot,
    mean_mdot_kg_s: meanMdot,
  };
}

/**
 * Parse a catalog `thrust_curve.csv` into plottable samples plus summary
 * stats. The expected header is `Time [second], Thrust [N], mdot [kg/s]`
 * (mdot optional).
 *
 * Throws on a malformed CSV — the caller should `try/catch` and treat
 * a parse failure as a "no propulsion" signal so the wizard keeps
 * working with the legacy heuristic.
 */
export function parseThrustCurve(csvText: string): ThrustCurveData {
  const rows = readThrustCurveRows(csvText);
  const summary = summarizeRows(rows);
  return {
    ...summary,
    points: rows.map((r) => ({
      t_s: r.t,
      thrust_N: r.th,
      mdot_kg_s: Number.isFinite(r.md) ? r.md : null,
    })),
  };
}

/**
 * Parse a catalog `thrust_curve.csv` into summary stats. The expected
 * header is `Time [second], Thrust [N], mdot [kg/s]` (mdot optional).
 *
 * Throws on a malformed CSV — the caller should `try/catch` and treat
 * a parse failure as a "no propulsion" signal so the wizard keeps
 * working with the legacy heuristic.
 */
export function summarizeThrustCurve(csvText: string): ThrustCurveSummary {
  const curve = parseThrustCurve(csvText);
  return {
    peak_thrust_N: curve.peak_thrust_N,
    nominal_thrust_N: curve.nominal_thrust_N,
    burn_time_s: curve.burn_time_s,
    total_impulse_Ns: curve.total_impulse_Ns,
    sample_count: curve.sample_count,
    has_mdot: curve.has_mdot,
    mean_mdot_kg_s: curve.mean_mdot_kg_s,
  };
}

/**
 * Derive Isp from a thrust-curve summary.
 *
 * Preference order:
 *   1. `total_impulse / (m_prop × g0)` — the canonical definition,
 *      used whenever `m_prop > 0` (mass page committed).
 *   2. `nominal_thrust / (mean_mdot × g0)` — only available when the
 *      CSV exposes the per-row `mdot` column (e.g. Qabthah1).
 *
 * Returns `null` when neither path is computable.
 */
export function deriveIspFromSummary(
  summary: ThrustCurveSummary,
  propellantMassKg: number | null,
): number | null {
  if (propellantMassKg != null && propellantMassKg > 0) {
    return summary.total_impulse_Ns / (propellantMassKg * G0);
  }
  if (summary.has_mdot && summary.mean_mdot_kg_s > 0) {
    return summary.nominal_thrust_N / (summary.mean_mdot_kg_s * G0);
  }
  return null;
}

// ─────────────────────────────────────────────────────────────────────
// Per-stage hydration
// ─────────────────────────────────────────────────────────────────────

/** Resolve a relative thrust-curve path against a rocket id folder. */
export function resolveCsvUrl(rocketId: string, csvPath: string): string {
  // Catalog CSVs are referenced relatively from the rocket folder.
  if (csvPath.startsWith("/") || csvPath.includes("://")) return csvPath;
  return `/data/rocket_models/${encodeURIComponent(rocketId)}/${csvPath}`;
}

async function fetchThrustCurveDataFromUrl(
  url: string,
): Promise<ThrustCurveData | null> {
  try {
    const res = await fetch(url, {
      headers: { Accept: "text/csv,text/plain" },
    });
    if (!res.ok) return null;
    const text = await res.text();
    return parseThrustCurve(text);
  } catch {
    return null;
  }
}

function summaryOnly(curve: ThrustCurveData): ThrustCurveSummary {
  return {
    peak_thrust_N: curve.peak_thrust_N,
    nominal_thrust_N: curve.nominal_thrust_N,
    burn_time_s: curve.burn_time_s,
    total_impulse_Ns: curve.total_impulse_Ns,
    sample_count: curve.sample_count,
    has_mdot: curve.has_mdot,
    mean_mdot_kg_s: curve.mean_mdot_kg_s,
  };
}

/**
 * Fetch a thrust curve CSV from `web/public/data/rocket_models/<id>/`.
 * Resolves to `null` on any HTTP / parse failure so the caller can
 * gracefully fall back to the heuristic instead of throwing.
 */
export async function fetchThrustCurveData(
  rocketId: string,
  csvPath: string,
): Promise<ThrustCurveData | null> {
  return fetchThrustCurveDataFromUrl(resolveCsvUrl(rocketId, csvPath));
}

/**
 * Resolve a stored `thrust_curve_ref` (for example
 * `Qabthah1/thrust_curve.csv`) to the browser-loadable catalog URL.
 */
export function resolveThrustCurveRefUrl(ref: string): string | null {
  const clean = ref.trim();
  if (!clean) return null;
  if (clean.startsWith("/") || clean.includes("://")) return clean;

  const slash = clean.indexOf("/");
  if (slash <= 0 || slash === clean.length - 1) return null;
  return resolveCsvUrl(clean.slice(0, slash), clean.slice(slash + 1));
}

/**
 * Fetch the complete point set referenced by a stage's `thrust_curve_ref`.
 * This is the UI graph path; the physics preview remains backend-owned.
 */
export async function fetchThrustCurveDataByRef(
  ref: string,
): Promise<ThrustCurveData | null> {
  const url = resolveThrustCurveRefUrl(ref);
  if (!url) return null;
  return fetchThrustCurveDataFromUrl(url);
}

/**
 * Fetch a thrust curve summary from `web/public/data/rocket_models/<id>/`.
 * Resolves to `null` on any HTTP / parse failure so the caller can
 * gracefully fall back to the heuristic instead of throwing.
 */
export async function fetchThrustCurveSummary(
  rocketId: string,
  csvPath: string,
): Promise<ThrustCurveSummary | null> {
  const curve = await fetchThrustCurveData(rocketId, csvPath);
  return curve ? summaryOnly(curve) : null;
}

/**
 * Build a `SolidStageInput` from a parsed thrust curve. Falls back to
 * `SOLID_DEFAULTS` for any field we cannot derive (e.g. Isp when no
 * mdot column and no operator-supplied propellant mass).
 */
export function solidInputFromSummary(
  summary: ThrustCurveSummary,
  propellantMassKg: number | null,
): SolidStageInput {
  const isp = deriveIspFromSummary(summary, propellantMassKg);
  return {
    nominal_thrust_N: summary.nominal_thrust_N,
    isp_s: isp ?? SOLID_DEFAULTS.isp_s,
    burn_time_s: summary.burn_time_s,
  };
}

/**
 * Liquid stage — prefer the YAML scalar fields when present, otherwise
 * derive from the thrust curve.
 */
export function liquidInputFromV2(
  spec: RocketLiquidPropulsionV2,
  summary: ThrustCurveSummary | null,
): LiquidStageInput {
  const peak = spec.thrust_nominal_n ?? summary?.nominal_thrust_N ?? null;
  const isp = spec.isp_vacuum_s ?? null;
  if (peak == null || peak <= 0 || isp == null || isp <= 0) {
    return { ...LIQUID_DEFAULTS };
  }
  return {
    ...LIQUID_DEFAULTS,
    nominal_thrust_vac_N: peak,
    isp_vac_s: isp,
    isp_sl_s: Math.min(isp, LIQUID_DEFAULTS.isp_sl_s),
    mixture_ratio: spec.of_ratio ?? LIQUID_DEFAULTS.mixture_ratio,
  };
}

/**
 * Hybrid stage — prefer the YAML scalar fields when present, otherwise
 * use the hybrid defaults.
 */
export function hybridInputFromV2(
  spec: RocketHybridPropulsionV2,
): HybridStageInput {
  return {
    ...HYBRID_DEFAULTS,
    isp_vac_design_s: spec.isp_vacuum_s ?? HYBRID_DEFAULTS.isp_vac_design_s,
    of_design: HYBRID_DEFAULTS.of_design,
    regression_a_m_s:
      spec.regression_rate_a ?? HYBRID_DEFAULTS.regression_a_m_s,
    regression_n: spec.regression_rate_n ?? HYBRID_DEFAULTS.regression_n,
    grain_outer_radius_m:
      spec.grain_outer_diameter_m != null
        ? spec.grain_outer_diameter_m / 2
        : HYBRID_DEFAULTS.grain_outer_radius_m,
    grain_length_m: spec.grain_length_m ?? HYBRID_DEFAULTS.grain_length_m,
  };
}

/**
 * Hydrate a single stage's propulsion field from the v2 metadata +
 * any fetched thrust-curve summary. Returns `null` when there is not
 * enough data to build a meaningful `StagePreviewInput`.
 *
 * `defaultStageName` is used to label the StagePreviewInput so it
 * shows up sensibly in the propulsion composer's stage list.
 */
export function buildStagePropulsion(
  stageV2: RocketStageV2,
  defaultStageName: string,
  dryMassKg: number,
  propellantMassKg: number,
  curveSummary: ThrustCurveSummary | null,
  csvRef: string | null = null,
): StagePreviewInput | null {
  const kind = stageV2.propellant;
  const passiveRole = ["coast", "terminal", "payload_bus", "spacer"].includes(
    stageV2.role?.trim().toLowerCase() ?? "",
  );
  if (kind === "coast" || (passiveRole && propellantMassKg === 0)) {
    // Catalog truth for a passive configuration. Returning an explicit
    // coast entry is important: ``null`` is interpreted by the composer as
    // "unauthored" and may be replaced with SOLID_DEFAULTS, recreating a
    // fictitious motor on a zero-propellant warhead. The role+zero-mass arm
    // also migrates cached drafts made before UniversalSpec admitted coast.
    return {
      name: defaultStageName,
      kind: "coast",
      dry_mass_kg: dryMassKg,
      propellant_mass_kg: propellantMassKg,
      propulsion_mode: "manual",
      thrust_curve_ref: null,
    };
  }
  if (kind === "solid") {
    const solid: RocketSolidPropulsionV2 = stageV2.solid ?? {};
    // Prefer YAML scalars if the rocket actually carries them.
    let solidInput: SolidStageInput;
    if (
      solid.burn_time_s != null &&
      solid.burn_time_s > 0 &&
      curveSummary == null
    ) {
      solidInput = {
        ...SOLID_DEFAULTS,
        burn_time_s: solid.burn_time_s,
        isp_s:
          solid.isp_vacuum_s ?? solid.isp_sea_level_s ?? SOLID_DEFAULTS.isp_s,
      };
    } else if (curveSummary) {
      solidInput = solidInputFromSummary(
        curveSummary,
        propellantMassKg > 0 ? propellantMassKg : null,
      );
    } else {
      const hasEvidence =
        csvRef != null ||
        dryMassKg > 0 ||
        propellantMassKg > 0 ||
        solid.burn_time_s != null ||
        solid.isp_vacuum_s != null ||
        solid.isp_sea_level_s != null ||
        solid.nozzle_exit_area_m2 != null ||
        solid.nozzle_exit_pressure_pa != null ||
        solid.nozzle_exit_station_from_nose_m != null;
      if (!hasEvidence) {
        // No thrust curve, scalar burn time, or mass evidence — let the
        // adapter heuristic take over instead of guessing badly here.
        return null;
      }
      solidInput = {
        ...SOLID_DEFAULTS,
        burn_time_s:
          solid.burn_time_s != null && solid.burn_time_s > 0
            ? solid.burn_time_s
            : SOLID_DEFAULTS.burn_time_s,
        isp_s:
          solid.isp_vacuum_s ?? solid.isp_sea_level_s ?? SOLID_DEFAULTS.isp_s,
      };
    }
    // Mirror the Pydantic SolidStageInput default explicitly.  Catalog YAML
    // adapters and server-record adapters must produce one semantic shape:
    // otherwise a server round-trip expands omitted dual_thrust to false and
    // a no-edit fork is misclassified as an operator propulsion edit.
    solidInput = {
      ...solidInput,
      dual_thrust: solidInput.dual_thrust ?? false,
    };
    // J-PROP.NOZZLE-EXIT — surface the catalog's authored nozzle exit
    // area so the composer field shows the rocket's real value (not a
    // blank placeholder) and the operator can see / tweak it. Independent
    // of the thrust source (curve vs scalar) — it's the altitude-
    // correction knob layered on top. Absent in the catalog ⇒ leave
    // undefined so the field renders blank (= inherit on the server).
    if (solid.nozzle_exit_area_m2 != null && solid.nozzle_exit_area_m2 >= 0) {
      solidInput = {
        ...solidInput,
        nozzle_exit_area_m2: solid.nozzle_exit_area_m2,
      };
    }
    if (
      solid.nozzle_exit_pressure_pa != null &&
      solid.nozzle_exit_pressure_pa > 0
    ) {
      solidInput = {
        ...solidInput,
        nozzle_exit_pressure_pa: solid.nozzle_exit_pressure_pa,
      };
    }
    if (
      solid.nozzle_exit_station_from_nose_m != null &&
      solid.nozzle_exit_station_from_nose_m >= 0
    ) {
      solidInput = {
        ...solidInput,
        nozzle_exit_station_from_nose_m: solid.nozzle_exit_station_from_nose_m,
      };
    }
    return {
      name: defaultStageName,
      kind: "solid",
      dry_mass_kg: dryMassKg,
      propellant_mass_kg: propellantMassKg,
      solid: solidInput,
      propulsion_mode: csvRef ? "curve" : "manual",
      thrust_curve_ref: csvRef,
    };
  }

  if (kind === "liquid") {
    const liquid: RocketLiquidPropulsionV2 = stageV2.liquid ?? {};
    return {
      name: defaultStageName,
      kind: "liquid",
      dry_mass_kg: dryMassKg,
      propellant_mass_kg: propellantMassKg,
      liquid: liquidInputFromV2(liquid, curveSummary),
      propulsion_mode: csvRef ? "curve" : "manual",
      thrust_curve_ref: csvRef,
    };
  }

  if (kind === "hybrid") {
    const hybrid: RocketHybridPropulsionV2 = stageV2.hybrid ?? {};
    return {
      name: defaultStageName,
      kind: "hybrid",
      dry_mass_kg: dryMassKg,
      propellant_mass_kg: propellantMassKg,
      hybrid: hybridInputFromV2(hybrid),
      propulsion_mode: csvRef ? "curve" : "manual",
      thrust_curve_ref: csvRef,
    };
  }

  // ramjet / scramjet — air-breathing thrust is condition-dependent;
  // the wizard's propulsion composer has its own dedicated panes.
  // Return null so `extractPropulsionFromStage` falls back gracefully.
  return null;
}

// ─────────────────────────────────────────────────────────────────────
// Top-level: walk every stage in the spec and hydrate concurrently.
// ─────────────────────────────────────────────────────────────────────

/**
 * Hydrate `StagePreviewInput[]` for every stage in the v2 spec. Length
 * matches `spec._v2?.stages?.length ?? 0`. Each entry is `null` when
 * the catalog data was insufficient (no CSV + no scalar fallback) so
 * the legacy heuristic in `draftToDesignSpec.ts` keeps owning that
 * stage.
 *
 * The fetch promises run concurrently, but the function awaits all of
 * them before resolving so the caller gets a deterministic ordering
 * before writing back into the draft.
 */
export async function loadCatalogPropulsion(
  spec: RocketSpec,
  rocketId: string,
): Promise<Array<StagePreviewInput | null>> {
  const stagesV2 = spec._v2?.stages ?? [];
  if (stagesV2.length === 0) return [];

  const massStage = spec._v2?.mass;
  const massDryTotal = spec.mass_dry_kg || massStage?.mass_dry_kg || 0;
  const propTotal =
    spec.propellant_mass_kg || massStage?.mass_propellant_kg || 0;

  const summaries = await Promise.all(
    stagesV2.map((s) => {
      const csv =
        s.solid?.thrust_curve_csv ??
        s.liquid?.thrust_curve_csv ??
        s.hybrid?.thrust_curve_csv ??
        null;
      if (!csv) return Promise.resolve<ThrustCurveSummary | null>(null);
      return fetchThrustCurveSummary(rocketId, csv);
    }),
  );

  return stagesV2.map((stageV2, i) => {
    const stageName =
      i === 0 ? "Booster" : i === 1 ? "Sustainer" : `Stage ${i + 1}`;
    const stageDry = stageV2.mass?.mass_dry_kg ?? massDryTotal;
    const stageProp = stageV2.mass?.mass_propellant_kg ?? propTotal;
    const csvRef = catalogThrustCurveRefFromStageV2(stageV2, rocketId);
    return buildStagePropulsion(
      stageV2,
      stageName,
      stageDry,
      stageProp,
      summaries[i] ?? null,
      csvRef,
    );
  });
}

/**
 * Convenience: load propulsion from the catalog and write the result
 * into a `VehicleDraft` so the caller doesn't have to thread the array
 * back through manually. Mutates `draft.stages[i].propulsion` in
 * place. Stages that already have an operator-supplied propulsion
 * spec are left untouched.
 *
 * "Operator-supplied" is determined by `isStagePropulsionDefault`:
 * a stage holding `null` *or* the literal `SOLID_DEFAULTS` triple
 * counts as unauthored and gets replaced. Any other shape — liquid /
 * hybrid / tweaked solid — is preserved. This is the J-R7.7.5.13 fix
 * for the stale-localStorage path that re-displayed `T/W = 40` on
 * Qabthah1 even after the J-R7.7.5.9 catalog-hydration shipped.
 *
 * Caller pattern (Library "Open" / Product page "Open in Wizard" /
 * `VehicleWizardLayout.onMounted` rehydrate):
 *
 *     const draft = vehicleDraftFromSpec(spec, manifestEntry)
 *     await hydrateDraftPropulsion(draft, spec, rocketId)
 *     Object.assign(vehicle.draft, draft)
 *
 * @req SR-DSN-CATALOG-PROP-001 SR-DSN-CATALOG-PROP-002
 */
export async function hydrateDraftPropulsion(
  draft: { stages: Array<{ propulsion?: StagePreviewInput | null }> },
  spec: RocketSpec,
  rocketId: string,
): Promise<void> {
  const propulsion = await loadCatalogPropulsion(spec, rocketId);
  for (let i = 0; i < draft.stages.length; i++) {
    const existing = draft.stages[i]!.propulsion;
    const next = propulsion[i] ?? null;

    if (isStagePropulsionDefault(existing)) {
      if (next) draft.stages[i]!.propulsion = next;
    } else if (
      existing &&
      next?.thrust_curve_ref &&
      !existing.thrust_curve_ref
    ) {
      existing.thrust_curve_ref = next.thrust_curve_ref;
      if (existing.propulsion_mode == null) {
        existing.propulsion_mode = "curve";
      }
    }
  }
}
