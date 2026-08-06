// SPDX-License-Identifier: Apache-2.0
/**
 * gncSignalCatalog — PlotJuggler-style ad-hoc signal discovery for the GNC
 * Live Lab "Explore" surface.
 *
 * The Live Lab's `CHART_DEFINITIONS` registry is a FIXED set of charts: every
 * plot must be declared in code (id + host ref + i18n title + a hand-written
 * trace builder). That is correct for the operator sign-off surface, but it
 * means an engineer cannot plot an arbitrary signal — or one signal against
 * another (phase-plane) — without editing the ~10k-line panel.
 *
 * This module derives the *universe of plottable signals* from a
 * `TelemetryDataset` at runtime, so the Explore surface can offer "any field
 * vs time" and "any field vs any field" with zero per-signal code — exactly
 * the capability an external tool (PlotJuggler / Foxglove) would give, but
 * native to our own interface and bound to our own datasets.
 *
 * Discipline:
 *   * Honesty (Rule #36): a signal is listed only when the dataset actually
 *     carries at least one finite value for it; missing / non-finite samples
 *     become `null` (a gap), never a fabricated 0.
 *   * Determinism (Rule #20): pure functions, no clock / random / global state.
 *   * Fail-loud (Rule #13): cross-source XY pairing is rejected rather than
 *     silently interpolated across two mismatched time bases.
 *   * Auto-discovery: unknown numeric scalar fields the backend may add later
 *     surface automatically under the "other" group instead of being dropped.
 */
import type { TelemetryDataset } from "./mock-telemetry";

// ---------------------------------------------------------------------------
// Public types
// ---------------------------------------------------------------------------

/** Which time base a signal lives on. `sample` = history samples (own `t`);
 *  `gnc` = closed-loop GNC trace rows (own `t`). The two are NOT aligned. */
export type SignalSource = "sample" | "gnc";

export type SignalGroup =
  | "flight"
  | "position"
  | "attitude"
  | "rates"
  | "aero"
  | "actuator"
  | "control"
  | "propulsion"
  | "environment"
  | "other";

export type SignalTransform = "raw" | "abs" | "derivative";

export interface SignalDescriptor {
  /**
   * Stable, unique id. Grammar: `<source>:<path>` with an optional `[<i>]`
   * index for a vector/array component, e.g. `sample:alpha`,
   * `sample:omega_body[1]`, `gnc:control.omega_integrator[2]`,
   * `gnc:actuator.fin_cmd[0]`.
   */
  key: string;
  source: SignalSource;
  /** Concise engineering label (technical identifier, not a UI-chrome string). */
  label: string;
  /** Physical unit, or "—" when dimensionless / unknown. */
  unit: string;
  group: SignalGroup;
}

export interface SignalSeries {
  /** Time base (s), one entry per retained row. Monotonic per source. */
  t: number[];
  /** Value per row; `null` where the sample was missing or non-finite. */
  v: Array<number | null>;
}

export interface XySeries {
  x: number[];
  y: number[];
}

// ---------------------------------------------------------------------------
// Known-field metadata (labels + units for the typed wire fields)
// ---------------------------------------------------------------------------

interface ScalarMeta {
  label: string;
  unit: string;
  group: SignalGroup;
}

interface VectorMeta {
  label: string;
  comp: readonly string[];
  unit: string;
  group: SignalGroup;
}

/** Scalar numeric fields of `TelemetrySample`. */
const SAMPLE_SCALAR_META: Readonly<Record<string, ScalarMeta>> = {
  alt: { label: "Altitude (rel)", unit: "m", group: "flight" },
  alt_world_m: { label: "Altitude (world)", unit: "m", group: "flight" },
  alt_msl_m: { label: "Altitude (MSL)", unit: "m", group: "flight" },
  ground_clearance_m: { label: "Ground clearance", unit: "m", group: "flight" },
  speed: { label: "Speed", unit: "m/s", group: "flight" },
  vz: { label: "Vertical velocity", unit: "m/s", group: "flight" },
  g: { label: "g-load", unit: "g", group: "flight" },
  current_stage: { label: "Active stage", unit: "—", group: "flight" },
  num_stages: { label: "Stage count", unit: "—", group: "flight" },
  lat: { label: "Latitude", unit: "deg", group: "position" },
  lon: { label: "Longitude", unit: "deg", group: "position" },
  north_m: { label: "North", unit: "m", group: "position" },
  east_m: { label: "East", unit: "m", group: "position" },
  pitch: { label: "Pitch", unit: "deg", group: "attitude" },
  roll: { label: "Roll", unit: "deg", group: "attitude" },
  yaw: { label: "Yaw", unit: "deg", group: "attitude" },
  q: { label: "Dynamic pressure q̄", unit: "Pa", group: "aero" },
  mach: { label: "Mach", unit: "—", group: "aero" },
  alpha: { label: "Angle of attack α", unit: "rad", group: "aero" },
  beta: { label: "Sideslip β", unit: "rad", group: "aero" },
  CA: { label: "Axial coeff C_A", unit: "—", group: "aero" },
  CN: { label: "Normal coeff C_N", unit: "—", group: "aero" },
  CM: { label: "Pitch-moment coeff C_M", unit: "—", group: "aero" },
  CM_static: { label: "C_M static", unit: "—", group: "aero" },
  CM_damping: { label: "C_M damping", unit: "—", group: "aero" },
  CM_control: { label: "C_M control", unit: "—", group: "aero" },
  CM_reference_transfer: {
    label: "C_M ref-transfer",
    unit: "—",
    group: "aero",
  },
  drag_force_n: { label: "Drag force", unit: "N", group: "aero" },
  thrust: { label: "Thrust", unit: "N", group: "propulsion" },
  mass: { label: "Mass", unit: "kg", group: "propulsion" },
  mass_flow: { label: "Mass flow", unit: "kg/s", group: "propulsion" },
  density: { label: "Air density", unit: "kg/m³", group: "environment" },
  temperature: { label: "Temperature", unit: "K", group: "environment" },
  speed_of_sound: {
    label: "Speed of sound",
    unit: "m/s",
    group: "environment",
  },
};

/** Fixed-length numeric vector fields of `TelemetrySample`. */
const SAMPLE_VECTOR_META: Readonly<Record<string, VectorMeta>> = {
  vel_ned: {
    label: "Velocity",
    comp: ["vN", "vE", "vD"],
    unit: "m/s",
    group: "flight",
  },
  omega_body: {
    label: "Body rate",
    comp: ["p", "q", "r"],
    unit: "rad/s",
    group: "rates",
  },
  forces_body: {
    label: "Force (body)",
    comp: ["Fx", "Fy", "Fz"],
    unit: "N",
    group: "aero",
  },
  moments_body: {
    label: "Moment (body)",
    comp: ["Mx", "My", "Mz"],
    unit: "N·m",
    group: "aero",
  },
};

/** Variable-length numeric array fields of `TelemetrySample`. */
const SAMPLE_ARRAY_META: Readonly<Record<string, ScalarMeta>> = {
  fin_deflections: { label: "Fin deflection", unit: "rad", group: "actuator" },
};

/**
 * Curated high-value scalars/vectors/arrays from the closed-loop GNC trace.
 * v1 covers the `control`, `actuator` and `actual` sub-traces (integrator
 * states, commanded vs achieved fin, plant coefficients, hinge moment). The
 * `nav` / `guidance` sub-traces are a documented follow-up.
 */
const GNC_SCALAR_META: Readonly<Record<string, ScalarMeta>> = {
  "control.lqr_gain_fro_norm": {
    label: "LQR gain ‖·‖_F",
    unit: "—",
    group: "control",
  },
  "control.lqr_cost_trace": { label: "LQR cost trace", unit: "—", group: "control" },
  "control.mpc_primal_residual": {
    label: "MPC primal residual",
    unit: "—",
    group: "control",
  },
  "control.mpc_dual_residual": {
    label: "MPC dual residual",
    unit: "—",
    group: "control",
  },
  "actual.mach": { label: "Mach (plant)", unit: "—", group: "aero" },
  "actual.dynamic_pressure": { label: "q̄ (plant)", unit: "Pa", group: "aero" },
  "actual.alpha": { label: "α (plant)", unit: "rad", group: "aero" },
  "actual.beta": { label: "β (plant)", unit: "rad", group: "aero" },
  "actual.CA": { label: "C_A (plant)", unit: "—", group: "aero" },
  "actual.CN": { label: "C_N (plant)", unit: "—", group: "aero" },
  "actual.CM": { label: "C_M (plant)", unit: "—", group: "aero" },
  "actual.CM_static": { label: "C_M static (plant)", unit: "—", group: "aero" },
  "actual.CM_damping": { label: "C_M damping (plant)", unit: "—", group: "aero" },
  "actual.CM_control": { label: "C_M control (plant)", unit: "—", group: "aero" },
  "actual.CM_reference_transfer": {
    label: "C_M ref-transfer (plant)",
    unit: "—",
    group: "aero",
  },
};

const GNC_VECTOR_META: Readonly<Record<string, VectorMeta>> = {
  "control.moment_body": {
    label: "Control moment",
    comp: ["Mx", "My", "Mz"],
    unit: "N·m",
    group: "control",
  },
  "control.force_body": {
    label: "Control force",
    comp: ["Fx", "Fy", "Fz"],
    unit: "N",
    group: "control",
  },
  "control.unsat_moment_body": {
    label: "Unsat. moment",
    comp: ["Mx", "My", "Mz"],
    unit: "N·m",
    group: "control",
  },
  "control.omega_integrator": {
    label: "Rate integrator",
    comp: ["x", "y", "z"],
    unit: "—",
    group: "control",
  },
  "control.attitude_integrator": {
    label: "Attitude integrator",
    comp: ["x", "y", "z"],
    unit: "—",
    group: "control",
  },
};

const GNC_ARRAY_META: Readonly<Record<string, ScalarMeta>> = {
  "actuator.fin_cmd": { label: "Fin cmd", unit: "rad", group: "actuator" },
  "actuator.tvc_gimbal": { label: "TVC gimbal", unit: "rad", group: "actuator" },
  "actual.fin_deflections": {
    label: "Fin pos (plant)",
    unit: "rad",
    group: "actuator",
  },
  "actual.hinge_moment_per_fin_Nm": {
    label: "Hinge moment",
    unit: "N·m",
    group: "actuator",
  },
};

/** Presentation order for signal groups in the picker. */
const GROUP_ORDER: readonly SignalGroup[] = [
  "flight",
  "position",
  "attitude",
  "rates",
  "aero",
  "actuator",
  "control",
  "propulsion",
  "environment",
  "other",
];

// ---------------------------------------------------------------------------
// Low-level helpers
// ---------------------------------------------------------------------------

function toFiniteOrNull(x: unknown): number | null {
  return typeof x === "number" && Number.isFinite(x) ? x : null;
}

function isRecord(x: unknown): x is Record<string, unknown> {
  return typeof x === "object" && x !== null;
}

/** Walk a dotted path (e.g. "control.omega_integrator") through nested objects. */
function resolvePath(obj: unknown, path: string): unknown {
  let cur: unknown = obj;
  for (const part of path.split(".")) {
    if (!isRecord(cur)) return undefined;
    cur = cur[part];
  }
  return cur;
}

function indexInto(value: unknown, index: number | null): unknown {
  if (index === null) return value;
  return Array.isArray(value) ? value[index] : undefined;
}

interface ParsedKey {
  source: SignalSource;
  path: string;
  index: number | null;
}

const KEY_RE = /^(sample|gnc):([A-Za-z0-9_.]+)(?:\[(\d+)\])?$/;

/** Parse a descriptor key into its source / path / component index. */
export function parseSignalKey(key: string): ParsedKey {
  const m = KEY_RE.exec(key);
  if (!m) throw new Error(`gncSignalCatalog: malformed signal key "${key}"`);
  return {
    source: m[1] as SignalSource,
    path: m[2],
    index: m[3] === undefined ? null : Number(m[3]),
  };
}

export function signalSourceOf(key: string): SignalSource {
  return parseSignalKey(key).source;
}

/** Rows (with their own `t`) for a given source. */
function rowsForSource(
  dataset: TelemetryDataset,
  source: SignalSource,
): ReadonlyArray<Record<string, unknown>> {
  if (source === "gnc") {
    return (dataset.gncTrace ?? []) as unknown as ReadonlyArray<
      Record<string, unknown>
    >;
  }
  return dataset.samples as unknown as ReadonlyArray<Record<string, unknown>>;
}

// ---------------------------------------------------------------------------
// Extraction
// ---------------------------------------------------------------------------

/**
 * Extract a `{ t, v }` series for one signal from one dataset. Rows with a
 * non-finite `t` are dropped entirely; a missing/non-finite value yields a
 * `null` gap (Rule #36 — never a fabricated 0).
 */
export function extractSignal(
  dataset: TelemetryDataset,
  key: string,
): SignalSeries {
  const { source, path, index } = parseSignalKey(key);
  const rows = rowsForSource(dataset, source);
  const t: number[] = [];
  const v: Array<number | null> = [];
  for (const row of rows) {
    const rowT = toFiniteOrNull(row["t"]);
    if (rowT === null) continue;
    t.push(rowT);
    v.push(toFiniteOrNull(indexInto(resolvePath(row, path), index)));
  }
  return { t, v };
}

/** Apply a per-signal transform. Deterministic; introduces `null` where the
 *  transform is undefined (e.g. the first derivative point). */
export function applyTransform(
  series: SignalSeries,
  transform: SignalTransform,
): SignalSeries {
  if (transform === "raw") return series;
  if (transform === "abs") {
    return {
      t: series.t,
      v: series.v.map((x) => (x === null ? null : Math.abs(x))),
    };
  }
  // derivative — backward difference dv/dt.
  const out: Array<number | null> = new Array(series.v.length).fill(null);
  for (let i = 1; i < series.v.length; i += 1) {
    const a = series.v[i];
    const b = series.v[i - 1];
    const dt = series.t[i] - series.t[i - 1];
    if (a !== null && b !== null && Number.isFinite(dt) && dt > 0) {
      out[i] = (a - b) / dt;
    }
  }
  return { t: series.t, v: out };
}

/**
 * Pair two signals into an XY series. Both keys MUST share a source so their
 * rows align by index; a cross-source request throws (Rule #13 — no silent
 * interpolation across mismatched time bases). Pairs where either side is
 * `null` are dropped.
 */
export function buildXySeries(
  dataset: TelemetryDataset,
  xKey: string,
  yKey: string,
  xTransform: SignalTransform = "raw",
  yTransform: SignalTransform = "raw",
): XySeries {
  if (signalSourceOf(xKey) !== signalSourceOf(yKey)) {
    throw new Error(
      `gncSignalCatalog: XY requires a shared source (${xKey} vs ${yKey})`,
    );
  }
  const xs = applyTransform(extractSignal(dataset, xKey), xTransform);
  const ys = applyTransform(extractSignal(dataset, yKey), yTransform);
  const x: number[] = [];
  const y: number[] = [];
  const n = Math.min(xs.v.length, ys.v.length);
  for (let i = 0; i < n; i += 1) {
    const xv = xs.v[i];
    const yv = ys.v[i];
    if (xv !== null && yv !== null) {
      x.push(xv);
      y.push(yv);
    }
  }
  return { x, y };
}

// ---------------------------------------------------------------------------
// Catalog construction
// ---------------------------------------------------------------------------

function anyFinite(
  rows: ReadonlyArray<Record<string, unknown>>,
  path: string,
  index: number | null,
): boolean {
  for (const row of rows) {
    if (toFiniteOrNull(indexInto(resolvePath(row, path), index)) !== null) {
      return true;
    }
  }
  return false;
}

function maxArrayLen(
  rows: ReadonlyArray<Record<string, unknown>>,
  path: string,
): number {
  let max = 0;
  for (const row of rows) {
    const arr = resolvePath(row, path);
    if (Array.isArray(arr) && arr.length > max) max = arr.length;
  }
  return max;
}

function sortDescriptors(a: SignalDescriptor, b: SignalDescriptor): number {
  const ga = GROUP_ORDER.indexOf(a.group);
  const gb = GROUP_ORDER.indexOf(b.group);
  if (ga !== gb) return ga - gb;
  return a.label.localeCompare(b.label, "en");
}

/**
 * Build the full plottable-signal catalog for a dataset. Only signals with at
 * least one finite value are listed, so a mock/legacy dataset that lacks
 * `alpha` or `gncTrace` simply won't offer them.
 */
export function buildSignalCatalog(
  dataset: TelemetryDataset | null,
): SignalDescriptor[] {
  if (dataset === null) return [];
  const out: SignalDescriptor[] = [];

  const samples = rowsForSource(dataset, "sample");
  const handledSampleFields = new Set<string>(["t"]);

  // Known scalar sample fields.
  for (const [field, meta] of Object.entries(SAMPLE_SCALAR_META)) {
    handledSampleFields.add(field);
    if (anyFinite(samples, field, null)) {
      out.push({ key: `sample:${field}`, source: "sample", ...meta });
    }
  }
  // Known fixed-length vector sample fields.
  for (const [field, meta] of Object.entries(SAMPLE_VECTOR_META)) {
    handledSampleFields.add(field);
    meta.comp.forEach((comp, i) => {
      if (anyFinite(samples, field, i)) {
        out.push({
          key: `sample:${field}[${i}]`,
          source: "sample",
          label: `${meta.label} ${comp}`,
          unit: meta.unit,
          group: meta.group,
        });
      }
    });
  }
  // Known variable-length array sample fields.
  for (const [field, meta] of Object.entries(SAMPLE_ARRAY_META)) {
    handledSampleFields.add(field);
    const len = maxArrayLen(samples, field);
    for (let i = 0; i < len; i += 1) {
      if (anyFinite(samples, field, i)) {
        out.push({
          key: `sample:${field}[${i}]`,
          source: "sample",
          label: `${meta.label} ${i}`,
          unit: meta.unit,
          group: meta.group,
        });
      }
    }
  }
  // Auto-discovered unknown scalar sample fields (forward-compat).
  const unionKeys = new Set<string>();
  for (const row of samples) {
    for (const k of Object.keys(row)) unionKeys.add(k);
  }
  for (const field of unionKeys) {
    if (handledSampleFields.has(field)) continue;
    if (anyFinite(samples, field, null)) {
      out.push({
        key: `sample:${field}`,
        source: "sample",
        label: field,
        unit: "—",
        group: "other",
      });
    }
  }

  // GNC trace signals (own time base).
  const gncRows = rowsForSource(dataset, "gnc");
  if (gncRows.length > 0) {
    for (const [path, meta] of Object.entries(GNC_SCALAR_META)) {
      if (anyFinite(gncRows, path, null)) {
        out.push({ key: `gnc:${path}`, source: "gnc", ...meta });
      }
    }
    for (const [path, meta] of Object.entries(GNC_VECTOR_META)) {
      meta.comp.forEach((comp, i) => {
        if (anyFinite(gncRows, path, i)) {
          out.push({
            key: `gnc:${path}[${i}]`,
            source: "gnc",
            label: `${meta.label} ${comp}`,
            unit: meta.unit,
            group: meta.group,
          });
        }
      });
    }
    for (const [path, meta] of Object.entries(GNC_ARRAY_META)) {
      const len = maxArrayLen(gncRows, path);
      for (let i = 0; i < len; i += 1) {
        if (anyFinite(gncRows, path, i)) {
          out.push({
            key: `gnc:${path}[${i}]`,
            source: "gnc",
            label: `${meta.label} ${i}`,
            unit: meta.unit,
            group: meta.group,
          });
        }
      }
    }
  }

  out.sort(sortDescriptors);
  return out;
}

/** Merge the catalogs of two datasets (current ∪ reference) by key. */
export function mergeCatalogs(
  primary: SignalDescriptor[],
  secondary: SignalDescriptor[],
): SignalDescriptor[] {
  const byKey = new Map<string, SignalDescriptor>();
  for (const d of primary) byKey.set(d.key, d);
  for (const d of secondary) if (!byKey.has(d.key)) byKey.set(d.key, d);
  return [...byKey.values()].sort(sortDescriptors);
}

export function signalByKey(
  catalog: readonly SignalDescriptor[],
  key: string,
): SignalDescriptor | null {
  return catalog.find((d) => d.key === key) ?? null;
}

export { GROUP_ORDER };
