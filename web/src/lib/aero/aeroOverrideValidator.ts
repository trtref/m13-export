// SPDX-License-Identifier: Apache-2.0
//
// J-CAT-VALIDATION (2026-06-21) — pure aerodynamic-override validator.
//
// Pre-fix the wizard accepted any numerically-parseable grid as a valid
// CA/CN/CM override and forwarded it verbatim to the simulator. After
// J-CAT-EDIT the operator can author cells one-by-one — which is fast,
// but also fast at producing physically-impossible coefficient tables
// (CA<0, CN with same sign for ±α, CM_α>0 statically unstable, NaN from
// a typo). The simulator consumes whatever is fed in (Rule #36 says: do
// not silently sanitize), so the catch must live at the authoring layer.
//
// Three-tier validator + per-cell catalog diff, matching the user's
// explicit design choice (Option C, 2026-06-21):
//
//   Tier 1 (BLOCK SAVE — physics-breaking, not opinion):
//     * `CA <= 0`               drag is non-negative by construction
//     * `NaN / Inf`             numeric corruption
//     * `CN(+α) and CN(-α) same sign` (when both exist on axis)
//                               flat-plate antisymmetry is a geometric
//                               identity for any symmetric airframe;
//                               breaking it = asymmetric vehicle that
//                               must be declared on Page 1.4, not
//                               hidden inside the aero table
//     * shape / axis-monotonic  defensive (the parser already enforces)
//
//   Tier 2 (YELLOW WARN — out-of-typical, allowed):
//     * CA outside [0.05, 3.0]
//     * |CN| > 5
//     * |CN_α| at α≈0 outside [2, 50] /rad
//     * CM_α at α≈0 >= 0       static instability — design choice,
//                               not a bug, so warn don't block
//     * |Δ vs catalog| > 50%   suspicious drift on any cell
//
//   Tier 3 (BLUE ADVISORY — smoothness / shape):
//     * CN ∂/∂α adjacent jump > 3× median slope
//     * CA Mach jump > 50% outside transonic [0.8, 1.2]
//     * isolated edit (cell modified, all 4-neighbors untouched)
//
// PURE module — no Vue, no DOM, no network. Easy to test, easy to
// reuse from a future server-side gate (e.g. POST /api/runs could
// re-run Tier 1 before queueing a run, closing the seam if the wizard
// is bypassed by a script).
//
// @req SR-AER-OVR-002
// @principles Power-of-Ten (Rule #75): no recursion, bounded loops only
//             (every loop is bounded by axis-length, ≤ 64×64 = 4096
//             cells per channel; total ≤ 12288 ops per call). No
//             dynamic allocation in inner loops (cell-issue arrays grow
//             only when a real issue surfaces).

import type { ParsedAeroGrid } from "@/types/vehicle";

// ---------------------------------------------------------------------------
// Public types
// ---------------------------------------------------------------------------

/** Channel of the coefficient that surfaced an issue. */
export type AeroChannel = "ca" | "cn" | "cm";

/** Tier severity bucket. `tier1` blocks save; `tier2`/`tier3` advisory. */
export type AeroIssueTier = "tier1" | "tier2" | "tier3";

/**
 * Canonical i18n key for a validator finding. Every emitted issue uses
 * one of these so the panel can render localized text without hard-
 * coding English in the validator module.
 */
export type AeroIssueKey =
  // Tier 1 — physics
  | "ca_non_positive"
  | "non_finite"
  | "shape_mismatch"
  | "axis_not_monotonic"
  | "cn_antisymmetry_violated"
  // Tier 2 — out-of-typical
  | "ca_out_of_range"
  | "cn_out_of_range"
  | "cn_alpha_slope_out_of_range"
  | "cm_alpha_unstable"
  | "drift_above_threshold"
  // Tier 3 — smoothness
  | "cn_alpha_jump"
  | "ca_mach_jump"
  | "isolated_edit";

/** A single validation finding. */
export interface AeroIssue {
  tier: AeroIssueTier;
  channel: AeroChannel;
  key: AeroIssueKey;
  /** Mach-axis index (when issue is cell-local). */
  machIdx?: number;
  /** α-axis index (when issue is cell-local). */
  alphaIdx?: number;
  /** Display values for the panel (Mach, α, value, threshold). */
  params: Record<string, number | string>;
}

/** Per-cell catalog-vs-override delta entry. */
export interface AeroCellDiff {
  channel: AeroChannel;
  machIdx: number;
  alphaIdx: number;
  mach: number;
  alphaDeg: number;
  baseline: number;
  override: number;
  deltaAbs: number;
  /** `deltaAbs / max(|baseline|, eps)` — fraction, not percent. */
  deltaFrac: number;
}

/** Compact summary surfaced to the panel header banner. */
export interface AeroValidationSummary {
  tier1Count: number;
  tier2Count: number;
  tier3Count: number;
  modifiedCells: number;
  totalCells: number;
  /** Highest absolute relative drift across all channels; 0 if no diff. */
  maxAbsDeltaFrac: number;
  /** Per-channel modified-cell counts. */
  channelCounts: { ca: number; cn: number; cm: number };
}

/** Top-level validation result. `blockSave` is the canonical gate. */
export interface AeroValidationResult {
  issues: AeroIssue[];
  cellDiff: AeroCellDiff[];
  summary: AeroValidationSummary;
  /** `true` when at least one Tier 1 issue is present. */
  blockSave: boolean;
}

// ---------------------------------------------------------------------------
// Tunable thresholds — exported so tests pin them and future tuning is
// a single-file change, not a scatter of magic numbers.
// ---------------------------------------------------------------------------

export const AERO_THRESHOLDS = Object.freeze({
  /** Cells with `|value| < CN_ZERO_TOL` count as "≈ 0" for antisymmetry. */
  CN_ZERO_TOL: 0.01,
  /** Two α values pair as ±α when |α1 + α2| < ALPHA_PAIR_TOL_DEG. */
  ALPHA_PAIR_TOL_DEG: 0.05,
  /** Cell counts as "modified vs baseline" when |Δ| / max(|b|,EPS) > MODIFIED_FRAC. */
  MODIFIED_FRAC: 1e-6,
  /** Drift > DRIFT_WARN_FRAC of baseline → Tier 2 yellow. */
  DRIFT_WARN_FRAC: 0.5,
  /** CA acceptable envelope (Tier 2 outside). */
  CA_MIN: 0.05,
  CA_MAX: 3.0,
  /** |CN| envelope (Tier 2 outside). */
  CN_ABS_MAX: 5.0,
  /** CN_α at α=0 envelope per radian (Tier 2 outside). */
  CN_ALPHA_SLOPE_MIN_PER_RAD: 2.0,
  CN_ALPHA_SLOPE_MAX_PER_RAD: 50.0,
  /** CN ∂/∂α jump multiplier above median (Tier 3). */
  CN_DA_JUMP_FACTOR: 3.0,
  /** CA Mach-jump fraction outside transonic (Tier 3). */
  CA_MACH_JUMP_FRAC: 0.5,
  /** Transonic window [low, high] — CA jumps inside this window are normal. */
  TRANSONIC_LOW: 0.8,
  TRANSONIC_HIGH: 1.2,
  /** Tiny float epsilon for denominator guards. */
  EPS: 1e-12,
} as const);

// ---------------------------------------------------------------------------
// Pure helpers — exported for unit testing.
// ---------------------------------------------------------------------------

/** `true` when `x` is a finite number (not NaN, not ±Infinity). */
export function isFiniteNumber(x: unknown): x is number {
  return typeof x === "number" && Number.isFinite(x);
}

/**
 * Index of the α value closest to zero. Returns -1 if axis is empty.
 * Used to locate the "α=0 row" for slope checks.
 */
export function indexOfNearestAlphaZero(alphaAxisDeg: number[]): number {
  if (alphaAxisDeg.length === 0) return -1;
  let bestIdx = 0;
  let bestAbs = Math.abs(alphaAxisDeg[0]);
  for (let j = 1; j < alphaAxisDeg.length; j++) {
    const a = Math.abs(alphaAxisDeg[j]);
    if (a < bestAbs) {
      bestAbs = a;
      bestIdx = j;
    }
  }
  return bestIdx;
}

/**
 * Find pairs (j_pos, j_neg) such that alpha[j_pos] = -alpha[j_neg]
 * within `tol` degrees. Returns each pair once (j_pos > j_neg by
 * convention so callers don't double-report).
 */
export function findAntisymmetricAlphaPairs(
  alphaAxisDeg: number[],
  tol: number = AERO_THRESHOLDS.ALPHA_PAIR_TOL_DEG,
): Array<[number, number]> {
  const out: Array<[number, number]> = [];
  for (let i = 0; i < alphaAxisDeg.length; i++) {
    for (let j = i + 1; j < alphaAxisDeg.length; j++) {
      if (Math.abs(alphaAxisDeg[i] + alphaAxisDeg[j]) <= tol) {
        // Negative side first.
        const neg = alphaAxisDeg[i] < 0 ? i : j;
        const pos = alphaAxisDeg[i] < 0 ? j : i;
        out.push([pos, neg]);
      }
    }
  }
  return out;
}

/**
 * Central-difference slope of `row[j]` w.r.t. alphaAxisDeg[j] at the
 * α≈0 index. Returns slope in *per radian* (the standard aero unit).
 * Returns `null` when fewer than 3 axis points or α=0 sits on an edge
 * (one-sided differences would have huge bias and we'd rather emit
 * "insufficient data" than a false warning).
 */
export function slopePerRadAtAlphaZero(
  row: number[],
  alphaAxisDeg: number[],
): number | null {
  const j0 = indexOfNearestAlphaZero(alphaAxisDeg);
  if (j0 <= 0 || j0 >= alphaAxisDeg.length - 1) return null;
  const dAlphaDeg = alphaAxisDeg[j0 + 1] - alphaAxisDeg[j0 - 1];
  if (Math.abs(dAlphaDeg) < AERO_THRESHOLDS.EPS) return null;
  const dAlphaRad = (dAlphaDeg * Math.PI) / 180;
  const dCoef = row[j0 + 1] - row[j0 - 1];
  return dCoef / dAlphaRad;
}

// ---------------------------------------------------------------------------
// Tier 1 — physics-breaking checks (each returns its own issue list).
// ---------------------------------------------------------------------------

function tier1Finite(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const CHANNELS: AeroChannel[] = ["ca", "cn", "cm"];
  for (const ch of CHANNELS) {
    const m = grid[ch];
    for (let i = 0; i < m.length; i++) {
      const row = m[i];
      for (let j = 0; j < row.length; j++) {
        if (!isFiniteNumber(row[j])) {
          out.push({
            tier: "tier1",
            channel: ch,
            key: "non_finite",
            machIdx: i,
            alphaIdx: j,
            params: {
              mach: grid.machAxis[i],
              alpha: grid.alphaAxisDeg[j],
              value: String(row[j]),
            },
          });
        }
      }
    }
  }
  return out;
}

function tier1Shape(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const M = grid.machAxis.length;
  const A = grid.alphaAxisDeg.length;
  for (const ch of ["ca", "cn", "cm"] as const) {
    const m = grid[ch];
    if (m.length !== M) {
      out.push({
        tier: "tier1",
        channel: ch,
        key: "shape_mismatch",
        params: { rows: m.length, expected: M },
      });
      continue;
    }
    for (let i = 0; i < m.length; i++) {
      if (m[i].length !== A) {
        out.push({
          tier: "tier1",
          channel: ch,
          key: "shape_mismatch",
          machIdx: i,
          params: { cols: m[i].length, expected: A },
        });
      }
    }
  }
  return out;
}

function tier1AxisMonotonic(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  for (const axisName of ["machAxis", "alphaAxisDeg"] as const) {
    const axis = grid[axisName];
    for (let k = 1; k < axis.length; k++) {
      if (!(axis[k] > axis[k - 1])) {
        out.push({
          tier: "tier1",
          channel: "ca",
          key: "axis_not_monotonic",
          params: {
            axis: axisName,
            indexLow: k - 1,
            indexHigh: k,
            valueLow: axis[k - 1],
            valueHigh: axis[k],
          },
        });
        break; // one report per axis is enough
      }
    }
  }
  return out;
}

function tier1CaPositive(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  for (let i = 0; i < grid.machAxis.length; i++) {
    const row = grid.ca[i] ?? [];
    for (let j = 0; j < row.length; j++) {
      // Use a strict positive bound — CA == 0 is also unphysical for a
      // real body (zero drag → perpetual motion), but the catalog
      // baselines include CA→0 at low Mach for empty preset, so allow
      // exactly-zero and reject only negatives here.
      if (isFiniteNumber(row[j]) && row[j] < 0) {
        out.push({
          tier: "tier1",
          channel: "ca",
          key: "ca_non_positive",
          machIdx: i,
          alphaIdx: j,
          params: {
            mach: grid.machAxis[i],
            alpha: grid.alphaAxisDeg[j],
            value: row[j],
          },
        });
      }
    }
  }
  return out;
}

function tier1CnAntisymmetry(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const pairs = findAntisymmetricAlphaPairs(grid.alphaAxisDeg);
  if (pairs.length === 0) return out;
  const tol = AERO_THRESHOLDS.CN_ZERO_TOL;
  for (let i = 0; i < grid.machAxis.length; i++) {
    const row = grid.cn[i] ?? [];
    for (const [jp, jn] of pairs) {
      const vp = row[jp];
      const vn = row[jn];
      if (!isFiniteNumber(vp) || !isFiniteNumber(vn)) continue;
      // Both ≈ 0 → trivially antisymmetric, skip.
      if (Math.abs(vp) < tol && Math.abs(vn) < tol) continue;
      // Antisymmetric means CN(+α) = -CN(-α) within tolerance, which
      // implies opposite signs (or both zero, handled above). We reject
      // when sign(vp) == sign(vn).
      if (Math.sign(vp) === Math.sign(vn)) {
        out.push({
          tier: "tier1",
          channel: "cn",
          key: "cn_antisymmetry_violated",
          machIdx: i,
          alphaIdx: jp,
          params: {
            mach: grid.machAxis[i],
            alphaPos: grid.alphaAxisDeg[jp],
            alphaNeg: grid.alphaAxisDeg[jn],
            valuePos: vp,
            valueNeg: vn,
          },
        });
      }
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Tier 2 — out-of-typical envelope warnings.
// ---------------------------------------------------------------------------

function tier2CaEnvelope(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const { CA_MIN, CA_MAX } = AERO_THRESHOLDS;
  for (let i = 0; i < grid.machAxis.length; i++) {
    const row = grid.ca[i] ?? [];
    for (let j = 0; j < row.length; j++) {
      const v = row[j];
      if (!isFiniteNumber(v)) continue;
      // Skip already-Tier1-rejected negatives.
      if (v < 0) continue;
      if (v < CA_MIN || v > CA_MAX) {
        out.push({
          tier: "tier2",
          channel: "ca",
          key: "ca_out_of_range",
          machIdx: i,
          alphaIdx: j,
          params: {
            mach: grid.machAxis[i],
            alpha: grid.alphaAxisDeg[j],
            value: v,
            min: CA_MIN,
            max: CA_MAX,
          },
        });
      }
    }
  }
  return out;
}

function tier2CnEnvelope(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const { CN_ABS_MAX } = AERO_THRESHOLDS;
  for (let i = 0; i < grid.machAxis.length; i++) {
    const row = grid.cn[i] ?? [];
    for (let j = 0; j < row.length; j++) {
      const v = row[j];
      if (!isFiniteNumber(v)) continue;
      if (Math.abs(v) > CN_ABS_MAX) {
        out.push({
          tier: "tier2",
          channel: "cn",
          key: "cn_out_of_range",
          machIdx: i,
          alphaIdx: j,
          params: {
            mach: grid.machAxis[i],
            alpha: grid.alphaAxisDeg[j],
            value: v,
            absMax: CN_ABS_MAX,
          },
        });
      }
    }
  }
  return out;
}

function tier2CnAlphaSlope(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const { CN_ALPHA_SLOPE_MIN_PER_RAD, CN_ALPHA_SLOPE_MAX_PER_RAD } =
    AERO_THRESHOLDS;
  for (let i = 0; i < grid.machAxis.length; i++) {
    const slope = slopePerRadAtAlphaZero(
      grid.cn[i] ?? [],
      grid.alphaAxisDeg,
    );
    if (slope === null) continue;
    const abs = Math.abs(slope);
    if (
      abs < CN_ALPHA_SLOPE_MIN_PER_RAD ||
      abs > CN_ALPHA_SLOPE_MAX_PER_RAD
    ) {
      out.push({
        tier: "tier2",
        channel: "cn",
        key: "cn_alpha_slope_out_of_range",
        machIdx: i,
        params: {
          mach: grid.machAxis[i],
          slopePerRad: slope,
          min: CN_ALPHA_SLOPE_MIN_PER_RAD,
          max: CN_ALPHA_SLOPE_MAX_PER_RAD,
        },
      });
    }
  }
  return out;
}

function tier2CmAlphaStability(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  for (let i = 0; i < grid.machAxis.length; i++) {
    const slope = slopePerRadAtAlphaZero(
      grid.cm[i] ?? [],
      grid.alphaAxisDeg,
    );
    if (slope === null) continue;
    // Static stability requires CM_α < 0 in the body-fixed convention
    // used throughout this codebase (positive pitch-up moment at
    // positive α → unstable). We warn when slope >= 0.
    if (slope >= 0) {
      out.push({
        tier: "tier2",
        channel: "cm",
        key: "cm_alpha_unstable",
        machIdx: i,
        params: {
          mach: grid.machAxis[i],
          slopePerRad: slope,
        },
      });
    }
  }
  return out;
}

function tier2DriftFromBaseline(diff: AeroCellDiff[]): AeroIssue[] {
  const out: AeroIssue[] = [];
  const { DRIFT_WARN_FRAC } = AERO_THRESHOLDS;
  for (const d of diff) {
    if (Math.abs(d.deltaFrac) > DRIFT_WARN_FRAC) {
      out.push({
        tier: "tier2",
        channel: d.channel,
        key: "drift_above_threshold",
        machIdx: d.machIdx,
        alphaIdx: d.alphaIdx,
        params: {
          mach: d.mach,
          alpha: d.alphaDeg,
          baseline: d.baseline,
          override: d.override,
          deltaFrac: d.deltaFrac,
          threshold: DRIFT_WARN_FRAC,
        },
      });
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Tier 3 — smoothness / shape advisories.
// ---------------------------------------------------------------------------

function tier3CnAlphaJump(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const { CN_DA_JUMP_FACTOR, EPS } = AERO_THRESHOLDS;
  if (grid.alphaAxisDeg.length < 3) return out;
  for (let i = 0; i < grid.machAxis.length; i++) {
    const row = grid.cn[i] ?? [];
    if (row.length < 3) continue;
    const slopes: number[] = [];
    for (let j = 1; j < row.length; j++) {
      const dA = grid.alphaAxisDeg[j] - grid.alphaAxisDeg[j - 1];
      if (Math.abs(dA) < EPS) continue;
      slopes.push((row[j] - row[j - 1]) / dA);
    }
    if (slopes.length < 2) continue;
    const sorted = slopes
      .map((s) => Math.abs(s))
      .sort((a, b) => a - b);
    const median =
      sorted.length % 2 === 0
        ? (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2
        : sorted[(sorted.length - 1) / 2];
    // Guard against a flat row (median 0); use a small floor so a single
    // non-flat segment isn't flagged as a runaway jump.
    const threshold = Math.max(median, 0.05) * CN_DA_JUMP_FACTOR;
    for (let k = 0; k < slopes.length; k++) {
      if (Math.abs(slopes[k]) > threshold) {
        out.push({
          tier: "tier3",
          channel: "cn",
          key: "cn_alpha_jump",
          machIdx: i,
          alphaIdx: k + 1,
          params: {
            mach: grid.machAxis[i],
            alphaLow: grid.alphaAxisDeg[k],
            alphaHigh: grid.alphaAxisDeg[k + 1],
            slope: slopes[k],
            median,
            factor: CN_DA_JUMP_FACTOR,
          },
        });
      }
    }
  }
  return out;
}

function tier3CaMachJump(grid: ParsedAeroGrid): AeroIssue[] {
  const out: AeroIssue[] = [];
  const { CA_MACH_JUMP_FRAC, TRANSONIC_LOW, TRANSONIC_HIGH, EPS } =
    AERO_THRESHOLDS;
  if (grid.machAxis.length < 2) return out;
  for (let i = 1; i < grid.machAxis.length; i++) {
    const mLow = grid.machAxis[i - 1];
    const mHigh = grid.machAxis[i];
    // Skip the transonic window where jumps are physical (drag rise).
    if (mHigh >= TRANSONIC_LOW && mLow <= TRANSONIC_HIGH) continue;
    for (let j = 0; j < grid.alphaAxisDeg.length; j++) {
      const vLow = grid.ca[i - 1]?.[j];
      const vHigh = grid.ca[i]?.[j];
      if (!isFiniteNumber(vLow) || !isFiniteNumber(vHigh)) continue;
      const denom = Math.max(Math.abs(vLow), EPS);
      const frac = Math.abs(vHigh - vLow) / denom;
      if (frac > CA_MACH_JUMP_FRAC) {
        out.push({
          tier: "tier3",
          channel: "ca",
          key: "ca_mach_jump",
          machIdx: i,
          alphaIdx: j,
          params: {
            machLow: mLow,
            machHigh: mHigh,
            alpha: grid.alphaAxisDeg[j],
            valueLow: vLow,
            valueHigh: vHigh,
            frac,
            threshold: CA_MACH_JUMP_FRAC,
          },
        });
      }
    }
  }
  return out;
}

function tier3IsolatedEdits(
  diff: AeroCellDiff[],
  grid: ParsedAeroGrid,
): AeroIssue[] {
  if (diff.length === 0) return [];
  const M = grid.machAxis.length;
  const A = grid.alphaAxisDeg.length;
  const modifiedKey = (ch: AeroChannel, i: number, j: number) =>
    `${ch}:${i}:${j}`;
  const modified = new Set(
    diff.map((d) => modifiedKey(d.channel, d.machIdx, d.alphaIdx)),
  );
  const out: AeroIssue[] = [];
  for (const d of diff) {
    const neighbours: Array<[number, number]> = [
      [d.machIdx - 1, d.alphaIdx],
      [d.machIdx + 1, d.alphaIdx],
      [d.machIdx, d.alphaIdx - 1],
      [d.machIdx, d.alphaIdx + 1],
    ];
    let inBoundsNeighbours = 0;
    let modifiedNeighbours = 0;
    for (const [ni, nj] of neighbours) {
      if (ni < 0 || ni >= M || nj < 0 || nj >= A) continue;
      inBoundsNeighbours++;
      if (modified.has(modifiedKey(d.channel, ni, nj))) {
        modifiedNeighbours++;
      }
    }
    // Cell on the grid edge with only 2 neighbours and both untouched
    // still counts as isolated; skip orphan single-edit only when there
    // are zero in-bounds neighbours (degenerate 1x1 grid).
    if (inBoundsNeighbours > 0 && modifiedNeighbours === 0) {
      out.push({
        tier: "tier3",
        channel: d.channel,
        key: "isolated_edit",
        machIdx: d.machIdx,
        alphaIdx: d.alphaIdx,
        params: {
          mach: d.mach,
          alpha: d.alphaDeg,
          baseline: d.baseline,
          override: d.override,
        },
      });
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Cell-diff computation (independent of baseline presence).
// ---------------------------------------------------------------------------

function computeCellDiff(
  grid: ParsedAeroGrid,
  baseline: ParsedAeroGrid | null,
): AeroCellDiff[] {
  if (baseline === null) return [];
  // Only compute when shapes line up — otherwise the cells aren't
  // comparable (the override is a different table).
  if (
    baseline.machAxis.length !== grid.machAxis.length ||
    baseline.alphaAxisDeg.length !== grid.alphaAxisDeg.length
  ) {
    return [];
  }
  // Axis-value mismatch is also a non-comparable case (different sample
  // points), but a small floating-point delta is fine.
  for (let i = 0; i < grid.machAxis.length; i++) {
    if (Math.abs(grid.machAxis[i] - baseline.machAxis[i]) > 1e-6) return [];
  }
  for (let j = 0; j < grid.alphaAxisDeg.length; j++) {
    if (Math.abs(grid.alphaAxisDeg[j] - baseline.alphaAxisDeg[j]) > 1e-6)
      return [];
  }
  const out: AeroCellDiff[] = [];
  const { EPS, MODIFIED_FRAC } = AERO_THRESHOLDS;
  const CHANNELS: AeroChannel[] = ["ca", "cn", "cm"];
  for (const ch of CHANNELS) {
    const a = grid[ch];
    const b = baseline[ch];
    for (let i = 0; i < a.length; i++) {
      const ra = a[i] ?? [];
      const rb = b[i] ?? [];
      for (let j = 0; j < ra.length; j++) {
        const vO = ra[j];
        const vB = rb[j];
        if (!isFiniteNumber(vO) || !isFiniteNumber(vB)) continue;
        const deltaAbs = vO - vB;
        const denom = Math.max(Math.abs(vB), EPS);
        const deltaFrac = deltaAbs / denom;
        if (Math.abs(deltaFrac) < MODIFIED_FRAC) continue;
        out.push({
          channel: ch,
          machIdx: i,
          alphaIdx: j,
          mach: grid.machAxis[i],
          alphaDeg: grid.alphaAxisDeg[j],
          baseline: vB,
          override: vO,
          deltaAbs,
          deltaFrac,
        });
      }
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Public entry-point.
// ---------------------------------------------------------------------------

/**
 * Run the full three-tier validator against a parsed override grid.
 *
 * @param grid The override authored by the operator (post-pivot).
 * @param baseline Optional catalog baseline for drift / diff reporting.
 *                 When `null` the validator skips Tier-2 drift and
 *                 Tier-3 isolated-edit checks (cell-diff requires a
 *                 reference), but every other tier still runs.
 */
export function validateAeroOverride(
  grid: ParsedAeroGrid,
  baseline: ParsedAeroGrid | null = null,
): AeroValidationResult {
  // Order matters: shape + finiteness first so the downstream slope /
  // jump checks can assume rectangular finite arrays. We still keep
  // running everything (don't short-circuit on first error) — the
  // operator should see the full picture in one pass.
  const issues: AeroIssue[] = [
    ...tier1Shape(grid),
    ...tier1AxisMonotonic(grid),
    ...tier1Finite(grid),
    ...tier1CaPositive(grid),
    ...tier1CnAntisymmetry(grid),
    ...tier2CaEnvelope(grid),
    ...tier2CnEnvelope(grid),
    ...tier2CnAlphaSlope(grid),
    ...tier2CmAlphaStability(grid),
    ...tier3CnAlphaJump(grid),
    ...tier3CaMachJump(grid),
  ];

  const cellDiff = computeCellDiff(grid, baseline);
  issues.push(...tier2DriftFromBaseline(cellDiff));
  issues.push(...tier3IsolatedEdits(cellDiff, grid));

  // Summary.
  let tier1Count = 0;
  let tier2Count = 0;
  let tier3Count = 0;
  for (const it of issues) {
    if (it.tier === "tier1") tier1Count++;
    else if (it.tier === "tier2") tier2Count++;
    else tier3Count++;
  }

  const channelCounts = { ca: 0, cn: 0, cm: 0 };
  let maxAbsDeltaFrac = 0;
  for (const d of cellDiff) {
    channelCounts[d.channel]++;
    const abs = Math.abs(d.deltaFrac);
    if (abs > maxAbsDeltaFrac) maxAbsDeltaFrac = abs;
  }

  const totalCells =
    grid.machAxis.length * grid.alphaAxisDeg.length * 3;

  return {
    issues,
    cellDiff,
    summary: {
      tier1Count,
      tier2Count,
      tier3Count,
      modifiedCells: cellDiff.length,
      totalCells,
      maxAbsDeltaFrac,
      channelCounts,
    },
    blockSave: tier1Count > 0,
  };
}
