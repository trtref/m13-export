<script setup lang="ts">
/**
 * J-CAT-BROWSE (2026-06-21) — Catalog CSV row browser + cell editor.
 *
 * Phase 1 (shipped 2026-06-21): tabulated read-only view of any catalog
 * CSV the runtime consumes, pinned to the file's SHA-256 + the catalog
 * manifest's `catalog_root_sha256` (Rule #68 + Rule #92 receipt).
 *
 * Phase 2 (shipped 2026-06-21): when `editable=true` AND `kind='aero_coeffs'`,
 * the CA/CN/CM cells become editable. Edits are tracked locally with a
 * per-cell OVERRIDDEN badge + revert button + bulk "Revert all". On
 * "Apply as override", the edited rows pivot to a `ParsedAeroGrid` and
 * emit upward — the parent wires it into `vehicle.aerodynamics.csvGrid`
 * which flows verbatim into `RunRequest.aero_override` (the existing
 * custom-csv path the simulator already consumes).
 *
 * Other kinds (damping / roll / CA-3D / fin / thrust) stay read-only —
 * there is no `damping_override` / `roll_override` field on the
 * RunRequest yet; the deferred MOCK_DEBT
 * `catalog-csv-override-sim-consumption-gate-deferred` tracks the path
 * to extend the backend.
 *
 * The catalog YAML on disk is NEVER modified — overrides live entirely
 * on the wizard's draft (or, after Save, on the customize-mode scenario).
 * Rule #68 source-of-truth integrity is preserved.
 */
import { computed, ref, watch } from "vue";
import {
  Loader2,
  AlertTriangle,
  FileSpreadsheet,
  Hash,
  Library,
  Undo2,
  Check,
} from "lucide-vue-next";
import {
  fetchCatalogCsv,
  type CatalogCsvKind,
  type CatalogCsvPayload,
} from "@/api/rockets";
import type { ParsedAeroGrid } from "@/types/vehicle";

const props = withDefaults(
  defineProps<{
    rocketId: string;
    /** Zero-based catalog stage index; keeps View Data stage-locked. */
    stageIndex?: number;
    kind: CatalogCsvKind;
    /** Operator-facing label rendered in the viewer header. */
    label: string;
    /**
     * J-CAT-EDIT — when true AND `kind === 'aero_coeffs'`, value columns
     * (CA/CN/CM) become editable. Defaults to false so non-aero kinds and
     * non-Page-1.5 mounts stay read-only.
     */
    editable?: boolean;
  }>(),
  { editable: false },
);

const emit = defineEmits<{
  /**
   * Fired when the operator clicks "Apply as override". The parent wires
   * the grid into `vehicle.aerodynamics.csvGrid` + `csvFilename` + flips
   * `preset='custom-csv'` so the next run carries the edits as
   * `RunRequest.aero_override` (existing custom-csv path).
   *
   * J-CAT-VALIDATION (2026-06-21) — `baseline` is the same Mach×α grid
   * pivoted from the un-edited catalog rows. Page 1.5 feeds it to
   * `validateAeroOverride` for drift + isolated-edit checks; pure
   * upload-CSV path leaves this slot `null`.
   */
  (
    e: "apply-override",
    payload: {
      csvGrid: ParsedAeroGrid;
      filename: string;
      baseline: ParsedAeroGrid | null;
    },
  ): void;
}>();

const payload = ref<CatalogCsvPayload | null>(null);
const loading = ref<boolean>(false);
const error = ref<string | null>(null);
let refreshGeneration = 0;

/**
 * Per-cell edit map. Key is `"<rowIdx>:<colIdx>"`; value is the operator's
 * edited number. Cleared on payload refresh (new rocket / kind) so the
 * operator never edits one rocket's grid and sees it leak to another.
 */
const edits = ref<Map<string, number>>(new Map());

function cellKey(rowIdx: number, colIdx: number): string {
  return `${rowIdx}:${colIdx}`;
}

async function refresh(): Promise<void> {
  const generation = ++refreshGeneration;
  loading.value = true;
  error.value = null;
  try {
    const next = await fetchCatalogCsv(
      props.rocketId,
      props.kind,
      undefined,
      props.stageIndex ?? 0,
    );
    if (generation !== refreshGeneration) return;
    payload.value = next;
  } catch (e) {
    if (generation !== refreshGeneration) return;
    error.value = e instanceof Error ? e.message : String(e);
    payload.value = null;
  } finally {
    if (generation === refreshGeneration) loading.value = false;
  }
  // J-CAT-EDIT — wipe edits on refresh so a stale rocket's overrides
  // never bleed into a freshly cloned grid (§54 honesty).
  if (generation === refreshGeneration) edits.value = new Map();
}

watch(
  () => [props.rocketId, props.kind, props.stageIndex ?? 0] as const,
  () => {
    payload.value = null;
    void refresh();
  },
  { immediate: true },
);

/** Render a numeric cell honestly: `null` → em-dash, otherwise compact fixed. */
function formatCell(value: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const abs = Math.abs(value);
  if (abs === 0) return "0";
  if (abs >= 1000) return value.toFixed(0);
  if (abs >= 1) return value.toFixed(3);
  return value.toPrecision(3);
}

const shortSha = computed(() =>
  payload.value ? payload.value.sha256.slice(0, 10) : "",
);
const shortCatalogSha = computed(() =>
  payload.value?.catalog_root_sha256
    ? payload.value.catalog_root_sha256.slice(0, 10)
    : null,
);

/**
 * Edit-mode arms ONLY for aero_coeffs (the one kind with a wired
 * `aero_override` consumption path). Everything else stays read-only
 * even when `editable=true` so the operator can never "edit" damping/roll
 * cells and silently get them ignored at runtime (§54 fake-edit foot-gun).
 */
const editArmed = computed(
  () => props.editable && props.kind === "aero_coeffs",
);

/**
 * For aero_coeffs the catalog convention is column 0 = Mach (axis),
 * column 1 = alpha_deg (axis), columns 2..N = values (CA, CN, CM, ...).
 * Only the value columns are editable; axes are immutable structure.
 */
function isAxisColumn(colIdx: number): boolean {
  return colIdx <= 1;
}

function effectiveCell(rowIdx: number, colIdx: number): number | null {
  const key = cellKey(rowIdx, colIdx);
  if (edits.value.has(key)) return edits.value.get(key) ?? null;
  return payload.value?.rows[rowIdx]?.[colIdx] ?? null;
}

function isCellEdited(rowIdx: number, colIdx: number): boolean {
  return edits.value.has(cellKey(rowIdx, colIdx));
}

function onCellInput(rowIdx: number, colIdx: number, raw: string): void {
  const next = new Map(edits.value);
  const trimmed = raw.trim();
  const original = payload.value?.rows[rowIdx]?.[colIdx] ?? null;
  if (!trimmed) {
    // Blank input clears the edit so the cell falls back to the catalog
    // value (operator-visible round-trip).
    next.delete(cellKey(rowIdx, colIdx));
    edits.value = next;
    return;
  }
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed)) return; // ignore garbage; keep prior state
  if (original !== null && Math.abs(parsed - original) < 1e-12) {
    // Edit matches the catalog value: clear the override so the cell
    // visually returns to CATALOG state.
    next.delete(cellKey(rowIdx, colIdx));
  } else {
    next.set(cellKey(rowIdx, colIdx), parsed);
  }
  edits.value = next;
}

function revertCell(rowIdx: number, colIdx: number): void {
  const next = new Map(edits.value);
  next.delete(cellKey(rowIdx, colIdx));
  edits.value = next;
}

function revertAll(): void {
  edits.value = new Map();
}

const editCount = computed(() => edits.value.size);
const hasEdits = computed(() => editCount.value > 0);

/**
 * Pivot the (header + rows + edits) into a Mach × α grid for
 * `ParsedAeroGrid`. Throws if the catalog table is too thin (< 2 Mach or
 * < 2 alpha) — those payloads have no Mach×α grid to consume; the
 * `aero_override` schema requires ≥ 2 on each axis. Truncated rows are
 * rejected too (we cannot ship a partial override and call it complete).
 */
function pivotToGrid(): ParsedAeroGrid {
  const p = payload.value;
  if (!p) throw new Error("no catalog payload");
  if (p.truncated) {
    throw new Error(
      "catalog view is truncated — re-fetch with max_rows large enough to cover the whole CSV before applying an override.",
    );
  }
  // Required column shape for aero_coeffs: Mach, alpha_deg, CA, CN, CM.
  if (p.header.length < 5) {
    throw new Error(
      `aero_coeffs needs ≥ 5 columns (Mach, alpha_deg, CA, CN, CM); got ${p.header.length}.`,
    );
  }
  // Build axis sets in row order; we'll sort + dedup afterwards.
  const machSet = new Set<number>();
  const alphaSet = new Set<number>();
  for (let r = 0; r < p.rows.length; r++) {
    const m = effectiveCell(r, 0);
    const a = effectiveCell(r, 1);
    if (m === null || a === null) {
      throw new Error(`row ${r + 1}: Mach or alpha is empty.`);
    }
    machSet.add(m);
    alphaSet.add(a);
  }
  const machAxis = [...machSet].sort((x, y) => x - y);
  const alphaAxisDeg = [...alphaSet].sort((x, y) => x - y);
  if (machAxis.length < 2 || alphaAxisDeg.length < 2) {
    throw new Error(
      `aero_override needs ≥ 2 Mach and ≥ 2 alpha samples; got ${machAxis.length}×${alphaAxisDeg.length}.`,
    );
  }
  const machIdx = new Map(machAxis.map((m, i) => [m, i]));
  const alphaIdx = new Map(alphaAxisDeg.map((a, i) => [a, i]));
  const empty = (): number[][] =>
    Array.from({ length: machAxis.length }, () =>
      Array.from({ length: alphaAxisDeg.length }, () => 0),
    );
  const ca = empty();
  const cn = empty();
  const cm = empty();
  for (let r = 0; r < p.rows.length; r++) {
    const m = effectiveCell(r, 0) as number;
    const a = effectiveCell(r, 1) as number;
    const i = machIdx.get(m);
    const j = alphaIdx.get(a);
    if (i === undefined || j === undefined) continue;
    const cax = effectiveCell(r, 2);
    const cnx = effectiveCell(r, 3);
    const cmx = effectiveCell(r, 4);
    if (cax === null || cnx === null || cmx === null) {
      throw new Error(`row ${r + 1}: CA/CN/CM contains an empty cell.`);
    }
    ca[i][j] = cax;
    cn[i][j] = cnx;
    cm[i][j] = cmx;
  }
  return { machAxis, alphaAxisDeg, ca, cn, cm };
}

const applyError = ref<string | null>(null);

/**
 * Pivot the original catalog rows WITHOUT the operator's edits so the
 * parent can diff override-vs-baseline cell-by-cell. Identical shape to
 * `pivotToGrid()` so the validator sees aligned axes. Returns `null`
 * when the catalog payload is too thin or truncated — diff is then
 * skipped, which is honest fallback (no false comparisons).
 */
function pivotBaseline(): ParsedAeroGrid | null {
  const p = payload.value;
  if (!p || p.truncated) return null;
  if (p.header.length < 5) return null;
  const machSet = new Set<number>();
  const alphaSet = new Set<number>();
  for (let r = 0; r < p.rows.length; r++) {
    const m = p.rows[r]?.[0];
    const a = p.rows[r]?.[1];
    if (typeof m !== "number" || typeof a !== "number") return null;
    machSet.add(m);
    alphaSet.add(a);
  }
  const machAxis = [...machSet].sort((x, y) => x - y);
  const alphaAxisDeg = [...alphaSet].sort((x, y) => x - y);
  if (machAxis.length < 2 || alphaAxisDeg.length < 2) return null;
  const machIdx = new Map(machAxis.map((m, i) => [m, i]));
  const alphaIdx = new Map(alphaAxisDeg.map((a, i) => [a, i]));
  const empty = (): number[][] =>
    Array.from({ length: machAxis.length }, () =>
      Array.from({ length: alphaAxisDeg.length }, () => 0),
    );
  const ca = empty();
  const cn = empty();
  const cm = empty();
  for (let r = 0; r < p.rows.length; r++) {
    const m = p.rows[r][0] as number;
    const a = p.rows[r][1] as number;
    const i = machIdx.get(m);
    const j = alphaIdx.get(a);
    if (i === undefined || j === undefined) continue;
    const cax = p.rows[r][2];
    const cnx = p.rows[r][3];
    const cmx = p.rows[r][4];
    if (
      typeof cax !== "number" ||
      typeof cnx !== "number" ||
      typeof cmx !== "number"
    )
      return null;
    ca[i][j] = cax;
    cn[i][j] = cnx;
    cm[i][j] = cmx;
  }
  return { machAxis, alphaAxisDeg, ca, cn, cm };
}

function applyAsOverride(): void {
  applyError.value = null;
  if (!payload.value || !hasEdits.value) return;
  let grid: ParsedAeroGrid;
  try {
    grid = pivotToGrid();
  } catch (e) {
    applyError.value = e instanceof Error ? e.message : String(e);
    return;
  }
  const baseFilename = payload.value.filename;
  // Mark the override filename so the post-run report shows the
  // provenance honestly: `<original>.edited`, not the unmodified
  // catalog name.
  emit("apply-override", {
    csvGrid: grid,
    filename: `${baseFilename}.edited`,
    baseline: pivotBaseline(),
  });
}
</script>

<template>
  <section
    class="space-y-2 rounded-md border border-line/70 bg-graphite-deeper/40 p-3"
    :data-testid="`catalog-csv-viewer-${kind}`"
    role="region"
    :aria-label="`Catalog ${label} viewer`"
  >
    <header class="flex flex-wrap items-baseline gap-2 text-2xs">
      <FileSpreadsheet
        :size="13"
        :stroke-width="1.8"
        class="text-text-secondary"
      />
      <span class="font-display font-medium text-text-primary">{{
        label
      }}</span>
      <span
        v-if="payload?.filename"
        class="font-mono text-3xs uppercase tracking-wider text-text-muted"
      >
        {{ payload.filename }}
      </span>
      <span
        v-if="payload?.stage_id"
        class="rounded border border-accent/25 bg-accent/[0.05] px-1.5 py-0.5 font-mono text-3xs uppercase tracking-wider text-accent"
        :data-testid="`catalog-csv-viewer-stage-${kind}`"
      >
        {{ payload.stage_id }}
      </span>
      <span
        v-if="editArmed"
        class="inline-flex items-center gap-1 rounded border border-accent/40 bg-accent/[0.08] px-1.5 py-0.5 font-mono text-3xs uppercase tracking-wider text-accent"
        :data-testid="`catalog-csv-viewer-editable-badge-${kind}`"
      >
        Editable
      </span>
      <span
        v-if="payload"
        class="ml-auto inline-flex items-center gap-1 rounded border border-line bg-graphite-surface/40 px-1.5 py-0.5 font-mono text-3xs uppercase tracking-wider text-text-secondary"
        :data-testid="`catalog-csv-viewer-rows-${kind}`"
      >
        {{ payload.rows.length }}/{{ payload.total_rows }} rows
      </span>
    </header>

    <p
      v-if="loading"
      class="flex items-center gap-1.5 text-2xs text-text-secondary"
      :data-testid="`catalog-csv-viewer-loading-${kind}`"
    >
      <Loader2 :size="11" :stroke-width="1.8" class="animate-spin" />
      Loading {{ label }}…
    </p>

    <p
      v-else-if="error"
      class="flex items-start gap-1.5 text-2xs text-red-400"
      role="alert"
      :data-testid="`catalog-csv-viewer-error-${kind}`"
    >
      <AlertTriangle :size="11" :stroke-width="1.8" class="mt-0.5" />
      {{ error }}
    </p>

    <p
      v-else-if="!payload"
      class="text-2xs text-text-secondary"
      :data-testid="`catalog-csv-viewer-empty-${kind}`"
    >
      No data on disk for this rocket.
    </p>

    <div
      v-else
      class="space-y-2"
      :data-testid="`catalog-csv-viewer-body-${kind}`"
    >
      <div
        class="overflow-x-auto rounded border border-line/60 bg-graphite-surface/30"
      >
        <table
          class="min-w-full font-mono text-3xs tabular-nums"
          :aria-label="`${label} catalog values`"
          :data-testid="`catalog-csv-viewer-table-${kind}`"
        >
          <thead>
            <tr class="border-b border-line/60 bg-graphite-deeper/60">
              <th
                v-for="col in payload.header"
                :key="col"
                class="px-2 py-1 text-left text-text-secondary"
                scope="col"
              >
                {{ col }}
              </th>
              <th
                v-if="editArmed"
                class="px-2 py-1 text-left text-text-muted"
                scope="col"
                aria-label="row controls"
              ></th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(row, rIdx) in payload.rows"
              :key="rIdx"
              class="border-b border-line/30 last:border-0 odd:bg-graphite-deeper/30"
              :data-testid="`catalog-csv-viewer-row-${kind}-${rIdx}`"
            >
              <td
                v-for="(_, cIdx) in row"
                :key="cIdx"
                class="px-2 py-1 text-right"
                :class="{
                  'text-text-muted': effectiveCell(rIdx, cIdx) === null,
                  'text-text-primary': effectiveCell(rIdx, cIdx) !== null,
                  'bg-accent/[0.08]': editArmed && isCellEdited(rIdx, cIdx),
                }"
                :data-testid="`catalog-csv-viewer-cell-${kind}-${rIdx}-${cIdx}`"
                :data-edited="isCellEdited(rIdx, cIdx) ? 'true' : 'false'"
              >
                <template v-if="!editArmed || isAxisColumn(cIdx)">
                  {{ formatCell(effectiveCell(rIdx, cIdx)) }}
                </template>
                <template v-else>
                  <span class="inline-flex items-center justify-end gap-1">
                    <input
                      type="number"
                      step="0.001"
                      class="w-16 border-0 border-b border-line bg-transparent px-1 py-0.5 text-right font-mono text-3xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                      :value="effectiveCell(rIdx, cIdx) ?? ''"
                      :aria-label="`${payload.header[cIdx]} row ${rIdx + 1}`"
                      :data-testid="`catalog-csv-viewer-input-${kind}-${rIdx}-${cIdx}`"
                      @input="
                        onCellInput(
                          rIdx,
                          cIdx,
                          ($event.target as HTMLInputElement).value,
                        )
                      "
                    />
                    <span
                      v-if="isCellEdited(rIdx, cIdx)"
                      class="rounded bg-accent/15 px-1 text-3xs font-medium uppercase tracking-wider text-accent"
                      :data-testid="`catalog-csv-viewer-overridden-${kind}-${rIdx}-${cIdx}`"
                    >
                      OVR
                    </span>
                  </span>
                </template>
              </td>
              <td v-if="editArmed" class="px-2 py-1 text-right">
                <button
                  v-if="[2, 3, 4].some((c) => isCellEdited(rIdx, c))"
                  type="button"
                  class="inline-flex items-center gap-0.5 rounded border border-line bg-graphite-surface/40 px-1 py-0.5 text-3xs text-text-secondary transition-colors hover:border-accent hover:text-accent"
                  :aria-label="`Revert row ${rIdx + 1}`"
                  :data-testid="`catalog-csv-viewer-revert-row-${kind}-${rIdx}`"
                  @click="[2, 3, 4].forEach((c) => revertCell(rIdx, c))"
                >
                  <Undo2 :size="9" :stroke-width="1.8" />
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <p
        v-if="payload.truncated"
        class="text-3xs text-amber-400"
        :data-testid="`catalog-csv-viewer-truncated-${kind}`"
      >
        Showing first {{ payload.rows.length }} rows of
        {{ payload.total_rows }} — the simulator consumes the full file
        verbatim. This is a viewer cap, not a data cap.
      </p>

      <div
        v-if="editArmed"
        class="flex flex-wrap items-center gap-2 rounded-md border border-accent/25 bg-accent/[0.04] px-2.5 py-2"
        :data-testid="`catalog-csv-viewer-edit-toolbar-${kind}`"
      >
        <span
          class="font-mono text-3xs uppercase tracking-wider text-text-secondary"
        >
          Edits:
          <span
            class="text-accent"
            :data-testid="`catalog-csv-viewer-edit-count-${kind}`"
          >
            {{ editCount }}
          </span>
        </span>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded border border-line bg-graphite-surface/40 px-2 py-0.5 text-3xs font-medium uppercase tracking-wider text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="!hasEdits"
          :data-testid="`catalog-csv-viewer-revert-all-${kind}`"
          @click="revertAll"
        >
          <Undo2 :size="10" :stroke-width="1.8" />
          Revert all
        </button>
        <button
          type="button"
          class="ml-auto inline-flex items-center gap-1 rounded border border-accent/50 bg-accent/[0.12] px-3 py-1 text-3xs font-medium uppercase tracking-wider text-accent transition-colors hover:bg-accent/[0.20] disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="!hasEdits"
          :data-testid="`catalog-csv-viewer-apply-override-${kind}`"
          @click="applyAsOverride"
        >
          <Check :size="10" :stroke-width="1.8" />
          Apply as override
        </button>
      </div>

      <p
        v-if="applyError"
        class="flex items-start gap-1.5 text-3xs text-red-400"
        role="alert"
        :data-testid="`catalog-csv-viewer-apply-error-${kind}`"
      >
        <AlertTriangle :size="10" :stroke-width="1.8" class="mt-0.5" />
        {{ applyError }}
      </p>

      <p
        v-else-if="editable && kind !== 'aero_coeffs'"
        class="text-3xs italic text-text-muted"
        :data-testid="`catalog-csv-viewer-noedit-hint-${kind}`"
      >
        Editing is wired for aero_coeffs only. {{ label }} has no runtime
        override path yet — tracked under MOCK_DEBT
        `catalog-csv-override-sim-consumption-gate-deferred`.
      </p>

      <footer
        class="flex flex-wrap items-center gap-2 border-t border-line/40 pt-2 text-3xs text-text-muted"
      >
        <span class="inline-flex items-center gap-1">
          <Hash :size="10" :stroke-width="1.8" />
          file
          <code class="font-mono text-text-secondary">{{ shortSha }}…</code>
        </span>
        <span
          v-if="shortCatalogSha"
          class="inline-flex items-center gap-1"
          :data-testid="`catalog-csv-viewer-manifest-pin-${kind}`"
        >
          <Library :size="10" :stroke-width="1.8" />
          catalog
          <code class="font-mono text-text-secondary"
            >{{ shortCatalogSha }}…</code
          >
        </span>
        <span class="ml-auto italic">
          Rule #68 + #92 — view is byte-identical to what the simulator reads.
          Edits live on the draft, never on disk.
        </span>
      </footer>
    </div>
  </section>
</template>
