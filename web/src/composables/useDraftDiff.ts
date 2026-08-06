// SPDX-License-Identifier: Apache-2.0
// web/src/composables/useDraftDiff.ts
/**
 * Sandbox Mode — field-level diff between a current draft and a baseline.
 * Generic over the draft shape (`VehicleDraft`, `GncDraft`,
 * `SimulationScenarioDraft`, …): the comparison is a pure recursive dot-path diff
 * that assumes NO concrete schema. Pure-functional + reactive: yields a
 * `Set<string>` of dot-paths that differ + a revert-patch builder. NEVER
 * mutates either draft — the caller (J-R7.34.3) owns the merge strategy.
 *
 * Design (D2 of SANDBOX_MODE_PLAN.md §4): pure shared helper (Rule #23),
 * refs in / ComputedRefs out, Rule #25 FP tolerance (no `===` on floats),
 * Rule #20 deterministic. Array length mismatch → whole array reported
 * as one modified path. `null` vs `undefined` kept distinct.
 *
 * J-GNC.3.1 — generalised from the original `VehicleDraft`-only signature
 * so the GNC + Mission wizards reuse one diff engine instead of cloning
 * it (Rule #23). The Vehicle call sites (`useDraftDiff(draft, baseline)`)
 * are byte-for-byte unchanged: the generic parameter is inferred and the
 * default `ignoreKeys` reproduce the prior timestamp-exclusion exactly.
 *
 * @req SR-DSN-SANDBOX-DIFF-002 Rule #20 Rule #23 Rule #25
 */

import { computed, type ComputedRef, type Ref } from "vue";

/** Dot-path notation: `frame.length_m`, `stages.0.length_m`, `massProperties.wet.mass_kg`. */
export type FieldPath = string;

export interface DiffEntry {
  /** The baseline (unmodified) value at this path. */
  before: unknown;
  /** The current value at this path. */
  after: unknown;
}

export interface DraftDiffHandle {
  /** Set of dot-paths where current ≠ baseline (empty when baseline is null). */
  modifiedPaths: ComputedRef<ReadonlySet<FieldPath>>;
  hasModifications: ComputedRef<boolean>;
  count: ComputedRef<number>;
  /** Diff for one path, or null if unmodified / baseline missing. */
  diffOf(path: FieldPath): DiffEntry | null;
  /** Modified paths whose key equals or descends from `prefix`. */
  pathsUnder(prefix: string): ReadonlySet<FieldPath>;
  /**
   * Multi-prefix variant of `pathsUnder` — union of all paths whose
   * key equals or descends from ANY entry in `prefixes`. Deduplicated
   * via Set semantics, so overlapping prefixes (`['stages', 'stages.0']`)
   * never double-count. Empty array → empty set.
   *
   * Page 1.0 (Identity) needs this because it edits three sibling
   * top-level scalars (`name`, `family`, `source`) — a single prefix
   * cannot cover them, and the empty prefix would over-include every
   * other field on the draft.
   */
  pathsUnderAny(prefixes: readonly string[]): ReadonlySet<FieldPath>;
  /**
   * Revert patch for a single path back to baseline (e.g.
   * `{ frame: { length_m: 1.09 } }`). Returns `null` when unmodified
   * or baseline is null. Caller applies via store mutator.
   */
  buildRevertPatch(path: FieldPath): Record<string, unknown> | null;
  /** Combined revert patch for all modified paths under a prefix («Reset page»). */
  buildRevertPatchForPrefix(prefix: string): Record<string, unknown> | null;
  /**
   * Multi-prefix variant of `buildRevertPatchForPrefix` — deep-merges
   * the revert patches for every modified path under any of the given
   * `prefixes` into a single top-level patch. Returns `null` when no
   * prefix matches a modified path (or baseline is null). Use this
   * for a «Reset page» action on a wizard surface that owns multiple
   * sibling top-level fields.
   */
  buildRevertPatchForPrefixes(
    prefixes: readonly string[],
  ): Record<string, unknown> | null;
  /**
   * The resolved `ignorePrefixes` list (empty array when none was
   * passed). Frozen at construction time, deterministic across reads.
   * Consumers (e.g. `<PageDiffPanel>`) use it to detect when their
   * entire scope is baseline-uncovered and self-hide instead of
   * rendering a permanently-empty "(0)" panel. Rule #36 honesty
   * mirror: the panel disappears, it does not pretend "no
   * modifications" when in fact "no baseline to compare against".
   */
  ignorePrefixes: readonly string[];
}

/**
 * Default `ignoreKeys` — machine-managed timestamps that re-stamp for
 * reasons unrelated to the operator's content edits and therefore can
 * NEVER match a frozen baseline:
 *
 *   - `createdAt`    — the live draft is stamped at clone-load time; the
 *                      baseline (`useBaseline` → `vehicleDraftFromSpec`) is
 *                      stamped at baseline-derivation time. Two different
 *                      instants → always differ.
 *   - `lastEditedAt` — the store's deep `watch(draft)` re-stamps this on
 *                      EVERY mutation, so it drifts the moment anything
 *                      changes (even a non-content one).
 *
 * Counting these as "modifications" produced phantom diffs on an untouched
 * clone (Rule #34 / #36 — the diff must reflect operator content, not
 * bookkeeping). They are excluded from the modified-path set so the count,
 * the header `[Diff (N)]` chip, and the diff modal are all content-only.
 *
 * Matching is by EXACT dot-path (`ignoreSet.has(path)`), byte-identical to
 * the pre-J-GNC.3.1 `OPAQUE_TIMESTAMP_PATHS` filter. The defaults are
 * top-level scalar metadata, so an exact-path match and a top-level-key
 * match coincide; a caller wanting to ignore a NESTED field passes its
 * full dot-path (e.g. `meta.lastEditedAt`).
 *
 * NOTE: `source` / `cloneSource` are deliberately NOT excluded — they are
 * set identically by `vehicleDraftFromSpec` on both the draft and the
 * baseline (so they never false-positive on a clone). If a source change is
 * introduced by an entry point outside Page 1.0, it still needs to surface
 * in wizard-wide diffs.
 */
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — `physicsLineage.recordedAt`
// is machine-managed audit metadata (the ISO timestamp the lineage
// transitioned to its current kind). It re-stamps each time the
// composer writes a new lineage, so two pipelines that produce the
// same `kind`+`representativeId` would otherwise false-positive a
// diff on the timestamp alone. The `.kind` and `.representativeId`
// fields stay diff-visible — those ARE operator-meaningful state.
const DEFAULT_IGNORE_KEYS: readonly FieldPath[] = [
  "createdAt",
  "lastEditedAt",
  "physicsLineage.recordedAt",
  // J-R7.RULE82.WIDER-SWEEP — visitedPages is auto-stamped by the
  // wizard route watcher, not operator-authored content. It must not
  // surface as a content diff (same rationale as timestamps).
  "visitedPages",
];

/** Options for {@link useDraftDiff}. */
export interface UseDraftDiffOptions {
  /**
   * Dot-paths excluded from the modified-path set (EXACT match). Defaults
   * to {@link DEFAULT_IGNORE_KEYS} (`createdAt`, `lastEditedAt`) so the
   * Vehicle behaviour is unchanged. Pass `[]` to diff every field.
   */
  ignoreKeys?: readonly string[];
  /**
   * Dot-path PREFIXES whose entire subtree is excluded from the
   * modified-path set. A path `p` is dropped when there exists a
   * prefix `q` in this list such that `p === q || p.startsWith(q + '.')`.
   *
   * Rule #36 (Output Provenance) + F30 closure — Mission Pages 2.6–2.9.
   * The catalog's `recommended_mission` block explicitly does NOT carry
   * Stage 2.6-2.9 detail (environment / constraints / success /
   * trajectory — see `missionSpecToDraft.ts` line 16-17 SSOT
   * docstring). So the mission baseline carries `null` for those four
   * sections. Without this option, the live draft (which becomes a
   * `{...}` object the moment the operator touches the page) diffs
   * against `null` and the engine reports the WHOLE subtree as one
   * modified path — a dishonest "modified from baseline" badge that
   * stays yellow regardless of what the operator picks, because there
   * is no baseline to be modified from. The Mission wizard layout
   * declares those four prefixes here so the diff stops fabricating a
   * comparison that has no baseline.
   *
   * Symmetric companion to `ignoreKeys`:
   *   * `ignoreKeys`     — EXACT dot-path match (single field).
   *   * `ignorePrefixes` — PREFIX match (whole subtree).
   *
   * Pass `[]` (the default) to disable subtree exclusion. The
   * resolved list is exposed on the handle as `ignorePrefixes` so
   * downstream consumers (e.g. `<PageDiffPanel>`) can detect when
   * their entire scope is ignored and self-hide instead of rendering
   * a permanent `(0)` panel.
   */
  ignorePrefixes?: readonly string[];
}

/**
 * Build a reactive diff handle from caller-owned refs (typically from a
 * draft store). Generic over the draft shape `T` so the Vehicle, GNC, and
 * Mission wizards all reuse this one engine (Rule #23). Either ref
 * `=== null` → empty set + every helper returns null (UI hides badges
 * when baseline is unknown). Otherwise the recursive comparison runs and
 * yields dot-paths, minus any listed in `opts.ignoreKeys`.
 *
 * `T extends object` (NOT `Record<string, unknown>`): TypeScript does not
 * synthesise an implicit index signature for `interface` types, so an
 * `interface VehicleDraft` is assignable to `object` but NOT to
 * `Record<string, unknown>`. Constraining to `object` keeps every existing
 * Vehicle call site (`useDraftDiff(draft, baseline)` with
 * `Ref<VehicleDraft | null>`) compiling unchanged while still accepting
 * plain records (`GncDraft`, `SimulationScenarioDraft`). The recursive helpers below
 * operate on `unknown`, so no `T`-level property access is ever needed.
 */
export function useDraftDiff<T extends object>(
  current: Ref<T | null>,
  baseline: Ref<T | null>,
  opts?: UseDraftDiffOptions,
): DraftDiffHandle {
  const ignoreSet = new Set<FieldPath>(opts?.ignoreKeys ?? DEFAULT_IGNORE_KEYS);

  // Frozen prefix list — exposed on the handle (`ignorePrefixes` getter
  // below) so consumers can detect a baseline-uncovered scope. Empty by
  // default → bit-identical to pre-fix behaviour for every existing
  // caller (Vehicle wizard, GNC wizard). Stored as a sorted readonly
  // array so the exposed value is deterministic across reads (Rule #20).
  const resolvedIgnorePrefixes: readonly string[] = Object.freeze(
    [...(opts?.ignorePrefixes ?? [])].sort(),
  );
  // Pre-compute the dotted form once so the per-path filter below
  // does string concatenation N×M times instead of N×M×2.
  const ignorePrefixesDotted: readonly string[] = resolvedIgnorePrefixes.map(
    (p) => `${p}.`,
  );

  function _isUnderIgnoredPrefix(path: FieldPath): boolean {
    for (let i = 0; i < resolvedIgnorePrefixes.length; i++) {
      const prefix = resolvedIgnorePrefixes[i];
      if (path === prefix) return true;
      if (path.startsWith(ignorePrefixesDotted[i])) return true;
    }
    return false;
  }

  const modifiedPaths = computed<ReadonlySet<FieldPath>>(() => {
    const c = current.value;
    const b = baseline.value;
    if (c === null || b === null) return new Set<FieldPath>();
    return new Set(
      _collectDiffPaths(c, b).filter(
        (p) => !ignoreSet.has(p) && !_isUnderIgnoredPrefix(p),
      ),
    );
  });

  const hasModifications = computed(() => modifiedPaths.value.size > 0);
  const count = computed(() => modifiedPaths.value.size);

  function diffOf(path: FieldPath): DiffEntry | null {
    if (!modifiedPaths.value.has(path)) return null;
    return {
      before: _getAtPath(baseline.value, path),
      after: _getAtPath(current.value, path),
    };
  }

  function pathsUnder(prefix: string): ReadonlySet<FieldPath> {
    const result = new Set<FieldPath>();
    const dotted = `${prefix}.`;
    for (const path of modifiedPaths.value) {
      if (path === prefix || path.startsWith(dotted)) result.add(path);
    }
    return result;
  }

  function pathsUnderAny(prefixes: readonly string[]): ReadonlySet<FieldPath> {
    // Fast paths so callers do not pay a full sweep for the trivial
    // shapes (empty array, single entry).
    if (prefixes.length === 0) return new Set<FieldPath>();
    if (prefixes.length === 1) return pathsUnder(prefixes[0]);
    const result = new Set<FieldPath>();
    // One pass over the modified-paths set per prefix. The hot path is
    // tiny (Stage 1 has 12 fields → 12 prefixes worst case × ≤ 50
    // modified paths typical) so a nested loop is the simplest
    // deterministic implementation (Rule #20). No allocation per
    // iteration beyond the result Set itself.
    for (const prefix of prefixes) {
      const dotted = `${prefix}.`;
      for (const path of modifiedPaths.value) {
        if (path === prefix || path.startsWith(dotted)) result.add(path);
      }
    }
    return result;
  }

  function buildRevertPatch(path: FieldPath): Record<string, unknown> | null {
    if (baseline.value === null) return null;
    if (!modifiedPaths.value.has(path)) return null;
    return _buildPatch(path, _getAtPath(baseline.value, path));
  }

  function buildRevertPatchForPrefix(
    prefix: string,
  ): Record<string, unknown> | null {
    if (baseline.value === null) return null;
    const paths = pathsUnder(prefix);
    if (paths.size === 0) return null;
    let merged: Record<string, unknown> = {};
    for (const path of paths) {
      const single = _buildPatch(path, _getAtPath(baseline.value, path));
      merged = _mergePatches(merged, single) as Record<string, unknown>;
    }
    return merged;
  }

  function buildRevertPatchForPrefixes(
    prefixes: readonly string[],
  ): Record<string, unknown> | null {
    if (baseline.value === null) return null;
    const paths = pathsUnderAny(prefixes);
    if (paths.size === 0) return null;
    // Shared merge path with the single-prefix builder so the two
    // entry points produce bit-identical output for the trivial cases
    // (`prefixes.length === 1`). Keeps the «Reset page» behaviour
    // deterministic across single- and multi-prefix call sites.
    let merged: Record<string, unknown> = {};
    for (const path of paths) {
      const single = _buildPatch(path, _getAtPath(baseline.value, path));
      merged = _mergePatches(merged, single) as Record<string, unknown>;
    }
    return merged;
  }

  return {
    modifiedPaths,
    hasModifications,
    count,
    diffOf,
    pathsUnder,
    pathsUnderAny,
    buildRevertPatch,
    buildRevertPatchForPrefix,
    buildRevertPatchForPrefixes,
    ignorePrefixes: resolvedIgnorePrefixes,
  };
}

/**
 * Floating-point tolerance scale (Rule #25 — never `===` on floats).
 * `|a-b| < Number.EPSILON × max(1, |a|, |b|) × kFpComparisonScale`.
 * `Number.EPSILON ≈ 2.22e-16` × 1e6 → ~2.22e-10 relative tolerance:
 * narrow enough to catch a 1-g mass edit (1e-3 kg) as «modified»,
 * wide enough to absorb JSON round-trip / Number↔string coercion drift.
 */
const kFpComparisonScale = 1e6;

// Internals — `_`-prefixed so the unit tests can hit them directly.

/**
 * Recursively collect dot-paths where `current` ≠ `baseline`. Plain
 * objects recurse on the union of keys; equal-length arrays recurse
 * per index; length-mismatched arrays / mixed types / scalar diffs
 * emit `prefix` (whole subtree modified). FP comparison uses tolerance.
 */
export function _collectDiffPaths(
  current: unknown,
  baseline: unknown,
  prefix: FieldPath = "",
): FieldPath[] {
  if (current === baseline) return [];

  if (Array.isArray(current) && Array.isArray(baseline)) {
    if (current.length !== baseline.length) return [prefix];
    const paths: FieldPath[] = [];
    for (let i = 0; i < current.length; i++) {
      const childPrefix = prefix ? `${prefix}.${i}` : String(i);
      paths.push(..._collectDiffPaths(current[i], baseline[i], childPrefix));
    }
    return paths;
  }

  if (_isPlainObject(current) && _isPlainObject(baseline)) {
    const paths: FieldPath[] = [];
    for (const key of _unionKeys(current, baseline)) {
      const childPrefix = prefix ? `${prefix}.${key}` : key;
      paths.push(
        ..._collectDiffPaths(current[key], baseline[key], childPrefix),
      );
    }
    return paths;
  }

  if (_isEqualScalar(current, baseline)) return [];
  return [prefix];
}

/** Get the value at a dot-path, or `undefined` if any segment is missing. */
export function _getAtPath(obj: unknown, path: FieldPath): unknown {
  if (path === "") return obj;
  let cursor: unknown = obj;
  for (const seg of path.split(".")) {
    if (cursor === null || cursor === undefined) return undefined;
    if (typeof cursor !== "object") return undefined;
    cursor = (cursor as Record<string, unknown>)[seg];
  }
  return cursor;
}

/**
 * Build a nested patch object from a single path + value. Numeric
 * segments → array indices (sparse if index > 0); other segments →
 * object keys. E.g. `_buildPatch('stages.0.length_m', 1.09)` ⇒
 * `{ stages: [{ length_m: 1.09 }] }`.
 */
export function _buildPatch(
  path: FieldPath,
  value: unknown,
): Record<string, unknown> {
  // Defensive guard — unreachable in practice (the top-level draft is
  // always a non-empty object so the composable never passes '').
  if (path === "") throw new Error("useDraftDiff._buildPatch: empty path");
  const segments = path.split(".");
  let nested: unknown = value;
  for (let i = segments.length - 1; i >= 0; i--) {
    const seg = segments[i];
    if (_isArrayIndexSegment(seg)) {
      const arr: unknown[] = [];
      arr[Number(seg)] = nested;
      nested = arr;
    } else {
      nested = { [seg]: nested };
    }
  }
  return nested as Record<string, unknown>;
}

/**
 * Scalar equality with Rule #25 FP tolerance. Two numbers → tolerance
 * band (see `kFpComparisonScale`); NaN vs NaN → equal (avoid spurious
 * diffs); everything else → strict `===` (null, undefined, string,
 * bool kept distinct).
 */
function _isEqualScalar(a: unknown, b: unknown): boolean {
  if (typeof a === "number" && typeof b === "number") {
    if (Number.isNaN(a) || Number.isNaN(b)) {
      return Number.isNaN(a) && Number.isNaN(b);
    }
    if (!Number.isFinite(a) || !Number.isFinite(b)) return a === b;
    const scale = Math.max(1, Math.abs(a), Math.abs(b));
    return Math.abs(a - b) < Number.EPSILON * scale * kFpComparisonScale;
  }
  return a === b;
}

const _isPlainObject = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === "object" && !Array.isArray(v);

const _unionKeys = (
  a: Record<string, unknown>,
  b: Record<string, unknown>,
): string[] => [...new Set([...Object.keys(a), ...Object.keys(b)])];

// True for non-negative integer literals (`0`, `1`, `42`) — not `01`, `-1`, `1.0`.
const _isArrayIndexSegment = (seg: string): boolean =>
  /^(0|[1-9][0-9]*)$/.test(seg);

/**
 * Deep-merge two patch trees. Plain objects merge recursively; arrays
 * merge per-index (sparse-array safe); `b` wins on type mismatch.
 */
function _mergePatches(a: unknown, b: unknown): unknown {
  if (_isPlainObject(a) && _isPlainObject(b)) {
    const out: Record<string, unknown> = { ...a };
    for (const key of Object.keys(b)) {
      out[key] = key in out ? _mergePatches(out[key], b[key]) : b[key];
    }
    return out;
  }
  if (Array.isArray(a) && Array.isArray(b)) {
    const length = Math.max(a.length, b.length);
    const out: unknown[] = new Array(length);
    for (let i = 0; i < length; i++) {
      const aHas = i in a;
      const bHas = i in b;
      if (aHas && bHas) out[i] = _mergePatches(a[i], b[i]);
      else if (bHas) out[i] = b[i];
      else if (aHas) out[i] = a[i];
    }
    return out;
  }
  return b;
}

// Rule #16 Reachability Map — Page mapping for every modifiable field.
// Every dot-path this composable can yield as "modified" MUST be
// editable in some Stage 1 wizard page (no orphan diffs):
//   name              → Page 1.0 Entry
//   family            → Page 1.0 Entry
//   missionClass      → Page 1.1 MissionClass
//   frame.*           → Page 1.2 Frame
//   stages.*          → Page 1.3 Stages
//   components.*      → Page 1.4 Components (Hardware Twin, R5b)
//   pyrotechnics.*    → Page 1.5 Pyrotechnics
//   seekerConfig.*    → Page 1.5b Seeker
//   payloadMassKg     → Page 1.3 Propulsion composer (payload field)
//   massProperties.*  → Page 1.6 Mass
//   aerodynamics.*    → Page 1.7 Aerodynamics
//   thermal.*         → Page 1.8 Thermal
// Operator-opaque metadata still surfaces here but J-R7.34.3 filters
// it from the user-visible badge surface via an explicit allow-list:
//   source, cloneSource, createdAt, lastEditedAt, cgAuthored
// New top-level VehicleDraft fields without a matching Stage 1 page
// will surface as "modified" with no UI revert path — either add a
// wizard page or extend the badge-integration opaque-fields list.
