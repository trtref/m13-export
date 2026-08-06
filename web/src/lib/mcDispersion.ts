// SPDX-License-Identifier: Apache-2.0
// web/src/lib/mcDispersion.ts
//
// J-REPORT-DISP Work A (zero-backend) — pure descriptive statistics +
// bivariate confidence-ellipse geometry for the Monte-Carlo miss
// dispersion visuals. Every input is already on the wire
// (`MonteCarloResponse.impact_xy_m` [Δnorth, Δeast] per trial +
// `per_run_miss_m` radial miss per trial); this module only projects
// that raw data into the shapes Plotly draws (scatter cloud, CEP
// ellipse, histogram bins) + a per-variable statistics table.
//
// Pure (arrays in → numbers/points out); the adversarial suite
// (Rule #57) drives NaN / Inf / empty / single-sample / degenerate
// (zero-variance) cases so the review never renders a fabricated
// statistic (Rule #36 — `null` when undefined, never 0). These are
// design-time / verification views (RAND R-234 CEP reporting), not
// hot-path flight code (Rule #6 design_only — no C++, no flight binary).
//
// References:
//   * RAND R-234 / MIL-STD-1235 — bivariate-Gaussian CEP definition.
//   * Schultz 1987 — CEP ≈ 0.589·(σ_x+σ_y) (already pre-computed on the
//     wire as `miss_cep_bivariate_m`; the ellipse here is the geometric
//     companion of that scalar).
//   * Zarchan Ch.4/Ch.7 — N≥20 small-sample threshold + miss dispersion.
//
// @req Rule #6 Rule #23 Rule #36 Rule #54 Rule #57

/**
 * Descriptive statistics over a finite numeric sample. Every field is
 * `null` when it is mathematically undefined for the given sample size
 * (Rule #36 — the review shows "—", never a fabricated 0):
 *   * `mean` / `min` / `max` / `median` — `null` when n == 0.
 *   * `std` (sample, ddof=1) / `sem` — `null` when n < 2.
 *   * `q25` / `q75` — `null` when n == 0.
 */
export interface SampleStats {
  n: number;
  mean: number | null;
  std: number | null;
  /** Standard error of the mean = std / √n. `null` when n < 2. */
  sem: number | null;
  min: number | null;
  q25: number | null;
  median: number | null;
  q75: number | null;
  max: number | null;
}

/**
 * Keep only the finite numbers from a mixed / nullable list. Shared
 * pre-filter for every statistic below (Rule #36 — a `null` trial
 * [open-loop / degenerate seed] or a NaN/Inf must never enter a mean).
 */
export function finiteNumbers(
  values: readonly (number | null | undefined)[],
): number[] {
  const out: number[] = [];
  for (const v of values) {
    if (typeof v !== "number") continue;
    if (!Number.isFinite(v)) continue;
    out.push(v);
  }
  return out;
}

/**
 * Linear-interpolated percentile (the "type-7" / Excel `PERCENTILE.INC`
 * definition — the same convention numpy uses by default). `p` in
 * [0, 1]. Assumes `sorted` is ascending + non-empty (callers guard).
 */
function percentileSorted(sorted: readonly number[], p: number): number {
  const n = sorted.length;
  if (n === 1) return sorted[0]!;
  const rank = p * (n - 1);
  const lo = Math.floor(rank);
  const hi = Math.ceil(rank);
  if (lo === hi) return sorted[lo]!;
  const frac = rank - lo;
  return sorted[lo]! + (sorted[hi]! - sorted[lo]!) * frac;
}

/**
 * Full descriptive statistics for a nullable numeric sample. Filters to
 * the finite subset first (Rule #36), then computes mean / sample-std
 * (ddof=1) / SEM / quartiles / min / max — each `null` when undefined
 * for the sample size.
 */
export function describe(
  values: readonly (number | null | undefined)[],
): SampleStats {
  const xs = finiteNumbers(values);
  const n = xs.length;
  if (n === 0) {
    return {
      n: 0,
      mean: null,
      std: null,
      sem: null,
      min: null,
      q25: null,
      median: null,
      q75: null,
      max: null,
    };
  }
  const mean = xs.reduce((a, b) => a + b, 0) / n;
  let std: number | null = null;
  let sem: number | null = null;
  if (n >= 2) {
    const ss = xs.reduce((a, b) => a + (b - mean) * (b - mean), 0);
    std = Math.sqrt(ss / (n - 1)); // ddof=1 sample std
    sem = std / Math.sqrt(n);
  }
  const sorted = [...xs].sort((a, b) => a - b);
  return {
    n,
    mean,
    std,
    sem,
    min: sorted[0]!,
    q25: percentileSorted(sorted, 0.25),
    median: percentileSorted(sorted, 0.5),
    q75: percentileSorted(sorted, 0.75),
    max: sorted[sorted.length - 1]!,
  };
}

/** A single 2-D impact point in the target-centered NED launch frame. */
export interface ImpactPoint {
  /** Δeast (m) — plotted on the x-axis (cross-range). */
  east: number;
  /** Δnorth (m) — plotted on the y-axis (down-range). */
  north: number;
}

/**
 * Project the wire `impact_xy_m` ([Δnorth, Δeast] per trial, `null` for
 * trials with no aim point / no history) into finite {east, north}
 * points. Malformed entries (wrong arity, NaN/Inf) are dropped
 * (Rule #57 adversarial). NOTE the wire order is [north, east]; the
 * plot axes are (east=x, north=y) so the swap happens HERE, once.
 */
export function impactPoints(
  impactXy: readonly (number[] | null | undefined)[],
): ImpactPoint[] {
  const out: ImpactPoint[] = [];
  for (const pair of impactXy) {
    if (!Array.isArray(pair) || pair.length < 2) continue;
    const north = pair[0];
    const east = pair[1];
    if (typeof north !== "number" || !Number.isFinite(north)) continue;
    if (typeof east !== "number" || !Number.isFinite(east)) continue;
    out.push({ east, north });
  }
  return out;
}

/** 2-D centroid (mean east, mean north). `null` when no finite points. */
export function centroid(points: readonly ImpactPoint[]): ImpactPoint | null {
  if (points.length === 0) return null;
  let se = 0;
  let sn = 0;
  for (const p of points) {
    se += p.east;
    sn += p.north;
  }
  return { east: se / points.length, north: sn / points.length };
}

/**
 * Polyline (closed loop) tracing a bivariate confidence ellipse of the
 * impact distribution, centred on the empirical centroid. Derived from
 * the 2×2 sample covariance matrix via its eigen-decomposition:
 *
 *   * eigenvectors → ellipse axis orientation,
 *   * eigenvalues (λ = σ²) → axis half-lengths = √(k·λ),
 *   * k = the χ²₂ quantile for the requested containment probability
 *     (50% → k = −2·ln(1−0.5) = 1.3863; 90% → k = 4.6052; 95% → 5.9915).
 *
 * `null` when fewer than 3 finite points OR the covariance is
 * degenerate (a non-positive eigenvalue ⇒ collinear impacts) — Rule #36
 * honest "no ellipse" rather than a zero-width line masquerading as a
 * 2-D dispersion. `segments` controls the polyline resolution.
 */
export function confidenceEllipse(
  points: readonly ImpactPoint[],
  containment = 0.5,
  segments = 96,
): { east: number[]; north: number[] } | null {
  const n = points.length;
  if (n < 3) return null;
  if (!(containment > 0 && containment < 1)) return null;

  const c = centroid(points);
  if (c === null) return null;

  // Sample covariance (ddof=1).
  let sxx = 0;
  let syy = 0;
  let sxy = 0;
  for (const p of points) {
    const de = p.east - c.east;
    const dn = p.north - c.north;
    sxx += de * de;
    syy += dn * dn;
    sxy += de * dn;
  }
  const denom = n - 1;
  const cxx = sxx / denom;
  const cyy = syy / denom;
  const cxy = sxy / denom;

  // Eigenvalues of the symmetric 2×2 covariance [[cxx, cxy],[cxy, cyy]].
  const tr = cxx + cyy;
  const det = cxx * cyy - cxy * cxy;
  const disc = (tr * tr) / 4 - det;
  if (disc < 0) return null; // numerical guard (symmetric ⇒ real, but be safe)
  const sqrtDisc = Math.sqrt(disc);
  const lambda1 = tr / 2 + sqrtDisc; // major
  const lambda2 = tr / 2 - sqrtDisc; // minor
  if (!(lambda1 > 0) || !(lambda2 > 0)) return null; // degenerate / collinear

  // Major-axis orientation from the dominant eigenvector.
  let angle: number;
  if (Math.abs(cxy) < 1e-12) {
    // Diagonal covariance ⇒ axes aligned with east/north; pick the
    // larger-variance axis as "major".
    angle = cxx >= cyy ? 0 : Math.PI / 2;
  } else {
    angle = Math.atan2(lambda1 - cxx, cxy);
  }

  const k = -2 * Math.log(1 - containment); // χ²₂ inverse-CDF
  const aMajor = Math.sqrt(k * lambda1);
  const aMinor = Math.sqrt(k * lambda2);
  const cosA = Math.cos(angle);
  const sinA = Math.sin(angle);

  const east: number[] = [];
  const north: number[] = [];
  for (let i = 0; i <= segments; i++) {
    const th = (2 * Math.PI * i) / segments;
    const ex = aMajor * Math.cos(th);
    const ey = aMinor * Math.sin(th);
    east.push(c.east + ex * cosA - ey * sinA);
    north.push(c.north + ex * sinA + ey * cosA);
  }
  return { east, north };
}

/** Histogram bin edges + counts for a nullable numeric sample. */
export interface Histogram {
  /** Bin centres (m) — one per count, for a bar chart x-axis. */
  centers: number[];
  /** Per-bin counts. */
  counts: number[];
  /** Uniform bin width (m). `null` when the sample is degenerate. */
  binWidth: number | null;
}

/**
 * Fixed-count histogram of the finite subset of `values`. Uses
 * Freedman-Diaconis-lite defaulting to √n bins (capped) which is stable
 * for the small N (20–1000) the MC batch produces. `null`-degenerate
 * (empty, or all-identical ⇒ zero range) returns empty arrays +
 * `binWidth: null` (Rule #36 — no fabricated single spike of width 0).
 */
export function histogram(
  values: readonly (number | null | undefined)[],
  binCount?: number,
): Histogram {
  const xs = finiteNumbers(values);
  const n = xs.length;
  if (n === 0) return { centers: [], counts: [], binWidth: null };
  let min = xs[0]!;
  let max = xs[0]!;
  for (const v of xs) {
    if (v < min) min = v;
    if (v > max) max = v;
  }
  const range = max - min;
  if (!(range > 0)) {
    // All identical — a single degenerate bin; disclose width null so
    // the caller can render "all trials ≈ X" instead of a fake spread.
    return { centers: [min], counts: [n], binWidth: null };
  }
  const bins =
    binCount && binCount > 0
      ? Math.floor(binCount)
      : Math.max(1, Math.min(30, Math.ceil(Math.sqrt(n))));
  const width = range / bins;
  const counts = new Array<number>(bins).fill(0);
  for (const v of xs) {
    let idx = Math.floor((v - min) / width);
    if (idx >= bins) idx = bins - 1; // the max lands in the last bin
    if (idx < 0) idx = 0;
    counts[idx]! += 1;
  }
  const centers: number[] = [];
  for (let i = 0; i < bins; i++) centers.push(min + width * (i + 0.5));
  return { centers, counts, binWidth: width };
}
