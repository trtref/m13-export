<script setup lang="ts">
/**
 * Sandbox Mode — Per-page modifications panel (J-R7.34.4, Wave A2).
 *
 * Collapsible aside that lists every dot-path under a given page's
 * field prefix where the live `VehicleDraft` differs from the cloned
 * `baseline`. Each row offers a per-field revert button and the panel
 * footer offers a single "Reset page" action that walks every row's
 * baseline value back into the store as one atomic patch.
 *
 * Companion to `<ModifiedBadge>` (J-R7.34.3) — the badge surfaces the
 * change per-input; the panel rolls up the same diff into a list view
 * the operator can scan without hunting fields. Both consume the same
 * `useDraftDiff` handle via inject('draftDiff'), so the wizard layout
 * pays the diff computation cost exactly once per page (Rule #23).
 *
 * `pagePrefix` accepts either a single string (e.g. `'frame'` for
 * Page 1.2 — one nested field tree) OR a readonly array of strings
 * (e.g. `['name', 'family']` for Page 1.0 — sibling top-level
 * scalars). The array form closes the F19 Rule #31 audit finding where
 * Page 1.0's panel was scoped to `family` only and silently hid
 * modifications to `name`, with a "Reset
 * page" button that left those fields untouched. The taxonomy
 * mirrors `WizardDiffModal::PAGE_GROUPS` so the per-page panel and
 * the wizard-wide modal always count the same modifications.
 *
 * Auto-collapse contract (SANDBOX_MODE_PLAN.md §8.2): the panel starts
 * collapsed when there are zero modifications and auto-expands on the
 * first one. The user can still toggle freely; auto-state only fires
 * on the count crossing the zero-boundary.
 *
 * Failure modes (Rule #13 fail-loud):
 *   - `baseline === null` (no cloneSource OR fetch failure) → render
 *     nothing. The badge UI swallows the same case for the same reason
 *     (every field would otherwise render as "modified").
 *
 * @req SR-DSN-SANDBOX-PAGEDIFF-003 Rule #20 Rule #23 Rule #31
 */
import { computed, inject, ref, watch, type Ref } from "vue";
import { storeToRefs } from "pinia";

import { useVehicleStore } from "@/stores/useVehicleStore";
import { useDraftDiff, type DraftDiffHandle } from "@/composables/useDraftDiff";
import { mergeRevertPatch } from "@/lib/revertPatch";
import { t } from "@/i18n/useI18n";

interface Props {
  /**
   * Field-path prefix(es) the panel filters to. Pass a single string
   * (e.g. `'frame'`) for pages that edit one nested field tree, or
   * an array (e.g. `['name', 'family']`) for pages that
   * edit multiple sibling top-level scalars. Empty string / empty
   * array → the panel reports zero modifications (no-op). The
   * scope-bounded design is intentional; the wizard-wide modal
   * (`WizardDiffModal`) owns the union across every Stage 1 surface.
   */
  pagePrefix: string | readonly string[];
  /** Header label override (defaults to "Modified on this page"). */
  title?: string;
  /**
   * J-FIX-PAGE-DIFF-EMPTY-HIDE (2026-06-08) — opt-in cognitive-load
   * relief (Rule #94). When `true`, the panel renders **nothing** while
   * `count === 0` (instead of the dimmed `▸ Modified … (0)` row).
   *
   * Default `false` so the 14 sibling consumers (Pages 1.2/1.3/1.6/
   * 1.7/1.8 + the 9 Stage 2 pages) keep the existing "panel always
   * visible, grey-out + auto-collapse on zero" UX their tests pin
   * (`PageDiffPanel.spec.ts::test #1` + 14 mount specs).
   *
   * Page 1.0 (Identity) opts in: pre-fix the operator saw "Modified
   * identity fields (0)" as a permanent ~28px-tall dim row beneath
   * the Source picker for the entire fresh-draft session — visual
   * noise with zero actionable signal. With `hideWhenEmpty=true`,
   * the panel materialises only when the first modification appears,
   * eliminating the empty-state weight entirely. The first-mod
   * appearance is its own auto-expand cue (test #2 still passes).
   */
  hideWhenEmpty?: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  title: "Modified on this page",
  hideWhenEmpty: false,
});

// Normalize the prop to a readonly array of prefixes. The string form
// (which 5 sibling pages still use — `frame`, `stages`, `massProperties`,
// `aerodynamics`, `thermal`) becomes `[<prefix>]` so the downstream
// composable + template paths only ever see the array shape.
const prefixes = computed<readonly string[]>(() =>
  Array.isArray(props.pagePrefix)
    ? (props.pagePrefix as readonly string[])
    : [props.pagePrefix as string],
);

// Stable id slug for `aria-controls` + body element id. Single-prefix
// panels keep the historical `page-diff-body-frame` shape so existing
// tests + screen-reader bookmarks survive; multi-prefix panels join
// with `-` (e.g. `page-diff-body-name-family-source`) — deterministic
// + unique per panel instance.
const bodyId = computed(() => `page-diff-body-${prefixes.value.join("-")}`);

// Inject-first / fallback-create — same contract as `<ModifiedBadge>`
// so the panel survives mounts where the wizard layout has not yet
// wired `provide('draftDiff', ...)`. The fallback path costs one extra
// `useDraftDiff` instance per consumer; mainline use always hits the
// shared injected handle (Rule #23 — single computation per page).
const injectedDiff = inject<DraftDiffHandle | null>("draftDiff", null);
const isWizardLocked = inject<Ref<boolean>>(
  "wizardLocked",
  computed(() => false),
);
// J-CAT-SCEN.FORK-NO-DIFF — diff-surface suppression decoupled from the
// read-only lock (mirrors `<ModifiedBadge>`). Fork mode keeps inputs
// EDITABLE but hides the per-page "Modified on this page" panel entirely.
// Default `false` so standalone mounts / unit tests + any host that has
// not opted in keep the historical panel behaviour.
const isDiffSuppressed = inject<Ref<boolean>>(
  "wizardDiffSuppressed",
  computed(() => false),
);

// ── Decoupled revert applier (J-GNC.3.3) ────────────────────────────
//
// Injection contract: a host wizard MAY `provide('applyRevert', fn)`
// where `fn: (patch: Record<string, unknown>) => void` lands a revert
// patch on THAT wizard's own store. `revertOne` + `resetPage` route
// every dispatch through `dispatchPatch` below, so the panel serves
// ANY wizard (Vehicle today, GNC next) without importing a specific
// store. When no applier is in scope (standalone mount / unit test /
// unprovided wizard) it FALLS BACK to the vehicle store so the Vehicle
// path is bit-identical (Rule #23 reuse-without-coupling, Rule #11
// honesty, Rule #24 extend-by-injection). The `draftDiff` handle
// resolution above is unchanged (still inject-first / fallback-create).
type ApplyRevertFn = (patch: Record<string, unknown>) => void;
const applyRevert = inject<ApplyRevertFn | null>("applyRevert", null);

// ── Live-draft ref injection (J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS) ─
//
// `dispatchPatch` below deep-merges the sparse revert patch against
// the live draft before dispatch — without that merge, the store's
// shallow `update()` strips every sibling field from the patched
// branch (F-WIZ-PATCH). Pre-fix the merge always used
// `useVehicleStore().draft`, which is correct for the Vehicle wizard
// but catastrophic for Mission + GNC: those wizards mount this same
// panel, but vehicle.draft has NO mission/gnc fields, so the merge
// dropped every sibling, the panel showed them as `<unset>` on the
// next render (the F-WIZ-PATCH founding screenshot reproduced on
// Stage 2.3: `launchSetup.window_start` rendered as `current →
// <unset>` after the operator clicked Revert on a sibling).
//
// The host wizard now provides `'liveDraft'` (a `Ref<...>` to its own
// draft); inject + use for the merge with the vehicle ref as fallback
// — same Rule #11 honesty pattern as `applyRevert`. Vehicle path
// bit-identical; Mission + GNC now preserve every sibling field.
const injectedLiveDraft = inject<Ref<unknown> | null>("liveDraft", null);

const vehicle = useVehicleStore();
const { draft, baseline } = storeToRefs(vehicle);

// Live-draft for `mergeRevertPatch`. Vehicle store ref falls back
// when no `liveDraft` provider is in scope. Widened to `Ref<unknown>`
// so the unified type accommodates Mission / GNC / future drafts.
const liveDraft: Ref<unknown> =
  injectedLiveDraft ?? (draft as unknown as Ref<unknown>);

const diff: DraftDiffHandle = injectedDiff ?? useDraftDiff(draft, baseline);

// Reactive view-model — paths sorted lexicographically so the rendering
// is deterministic (Rule #20) and the operator's eye does not jump
// across renders. `pathsUnderAny` deduplicates across overlapping
// prefixes via Set semantics so a single path never renders twice
// even if the caller passes (defensively) `['stages', 'stages.0']`.
const pagePaths = computed(() =>
  [...diff.pathsUnderAny(prefixes.value)].sort(),
);
const count = computed(() => pagePaths.value.length);

// J-MIS.RULE36.TRAJECTORY-DIFF (2026-06-05) — F30 closure.
//
// Detect "scope entirely under ignored prefixes" so the panel
// self-hides instead of rendering a permanent "(0)" placeholder on
// the four Mission pages (2.6 trajectory / 2.7 environment / 2.8
// constraints / 2.9 success) whose sections the catalog's
// `recommended_mission` does NOT carry. The Mission wizard layout
// declares those four sections via `ignorePrefixes` on the shared
// `draftDiff` handle (see MissionWizardLayout.vue, same session).
//
// Scope coverage rule: a panel's scope is "fully ignored" when every
// one of its `prefixes` is equal to or descends from some prefix in
// `diff.ignorePrefixes`. The check is conservative — if even one
// panel prefix is NOT covered, the panel still renders (the
// uncovered prefix may legitimately surface a modification).
//
// Empty `ignorePrefixes` (the Vehicle / GNC wizards' default) → the
// inner `.every` collapses to `false` for every prefix → `false` →
// bit-identical to pre-fix behaviour on those wizards.
const scopeFullyIgnored = computed<boolean>(() => {
  // Defensive `?? []` for test stubs that satisfy `DraftDiffHandle`
  // duck-typed via `provide({ draftDiff: ... })` and don't supply the
  // newer `ignorePrefixes` field. Production callers (`useDraftDiff()`)
  // always return a defined, frozen array. The defensive read keeps
  // legacy + future test stubs working without forcing every author to
  // touch them after a contract evolution.
  const ignored = diff.ignorePrefixes ?? [];
  if (ignored.length === 0) return false;
  return prefixes.value.every((panelPrefix) =>
    ignored.some(
      (ignoredPrefix) =>
        panelPrefix === ignoredPrefix ||
        panelPrefix.startsWith(`${ignoredPrefix}.`),
    ),
  );
});

// Auto-collapse on the count crossing the zero-boundary. We do NOT
// force the panel closed on every count change so the operator can
// keep it open while editing multiple fields in a row.
const collapsed = ref(true);
watch(
  count,
  (now, prev) => {
    if (prev === undefined) {
      collapsed.value = now === 0;
      return;
    }
    if (prev === 0 && now > 0) collapsed.value = false;
    else if (prev > 0 && now === 0) collapsed.value = true;
  },
  { immediate: true },
);

function toggle(): void {
  collapsed.value = !collapsed.value;
}

/**
 * Strip the matching page-prefix from a dot-path for display.
 * `frame.length_m` under prefix `frame` → `length_m`; a top-level
 * scalar (path equals prefix) renders as the prefix itself so the
 * operator still sees something readable. With multi-prefix scopes
 * we iterate the prefixes longest-first so an entry like `['stages',
 * 'stages.0']` strips the more specific prefix when both match.
 */
function formatPath(path: string): string {
  // Longest-first ordering so overlapping prefixes (defensive — the
  // typical Page 1.0 case is disjoint top-level scalars) strip the
  // more specific match. Deterministic + stable across renders.
  const sortedPrefixes = [...prefixes.value].sort(
    (a, b) => b.length - a.length,
  );
  for (const prefix of sortedPrefixes) {
    if (path === prefix) return path;
    const dotted = `${prefix}.`;
    if (path.startsWith(dotted)) return path.slice(dotted.length);
  }
  return path;
}

/**
 * Locale-aware value formatter shared with `<ModifiedBadge>` defaults.
 * `null` / `undefined` get explicit sentinels so the operator never
 * stares at an empty cell; arrays show length so the row stays one
 * line even when an inertia tensor changed; objects fall back to
 * JSON because per-field decomposition belongs in the badge layer.
 */
function formatValue(v: unknown): string {
  if (v === null) return "—";
  if (v === undefined) return "<unset>";
  if (typeof v === "number") {
    if (!Number.isFinite(v)) return String(v);
    return v.toLocaleString(undefined, { maximumFractionDigits: 4 });
  }
  if (typeof v === "string") return v;
  if (typeof v === "boolean") return v ? "true" : "false";
  if (Array.isArray(v)) return `[${v.length}]`;
  return JSON.stringify(v);
}

/**
 * Land a revert patch on the host wizard's store. Decoupled from
 * `useVehicleStore` (J-GNC.3.3): prefer the injected `applyRevert`
 * applier, fall back to `vehicle.update` when none is in scope. One
 * helper, two callers (`revertOne` + `resetPage`) so the injection
 * branch lives in exactly one place (Rule #23).
 *
 * J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05) — Rule #15 root-cause
 * closure for the catastrophic per-page revert hazard that put every
 * operator into a 422 loop the moment they touched `stages.0.<field>`
 * in the diff panel. Pre-fix this function shipped the raw patch from
 * `useDraftDiff.buildRevertPatch` straight to `vehicle.update`, which
 * is `Object.assign(draft, patch)` (shallow). For a path like
 * `stages.0.finCount`, the patch becomes `{ stages: [{ finCount: 4 }] }`
 * and the assign REPLACED the whole `stages[0]` with that one-key stub,
 * silently stripping the Pydantic-required `index` + `name` + `finCount`
 * + every other authored stage field. The next flush() PATCHed the
 * corrupt shape, the server's Rule #71 `_deep_merge` atomic-replaced
 * the list verbatim, and Pydantic 422'd on `Field required` for
 * `stages.0.index/name/finCount`. The wizard then trapped the operator
 * in a feedback loop: any further edit re-tried the broken PATCH; any
 * revert attempt corrupted the local draft a second time. The diff
 * panel screenshot showed all 12 stage fields as `current → <unset>`
 * because the stage was now just `{ finCount: 4 }`.
 *
 * J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS (2026-06-05) — the
 * Vehicle-only fix above closed Stage 1 but left the same bug open
 * for the Mission + GNC wizards because the merge call hardcoded
 * `draft.value` from `useVehicleStore`. The Mission wizard mounts
 * this same panel on Pages 2.1–2.9; clicking Revert on (say)
 * `launchSetup.attitude_deg` produced the same F-WIZ-PATCH cascade,
 * just on `mission.draft.launchSetup` (siblings: `azimuth_deg`,
 * `window_start`, `window_end` all silently stripped → diff panel
 * showed `<unset>`, exactly the screenshot that founded this fix).
 * `liveDraft` is now injected so the merge reads against THIS
 * wizard's draft regardless of which store it belongs to.
 *
 * The sibling `<ModifiedBadge>` consumer ALREADY routed through
 * `mergeRevertPatch` (see its `revert()` function + the @lib/revertPatch
 * docblock that names every consumer that needs this). The Rule #15
 * + Rule #23 closure was bandaged in one of two callers and forgotten
 * in the other — exactly the copy-paste-leak hazard the rule warns
 * against (F19 Rule #23 violation).
 *
 * The fix mirrors `<ModifiedBadge>.revert()`: deep-merge the sparse
 * patch onto the live draft first, then dispatch only the top-level
 * keys the operator actually touched. Sparse-array merge inside
 * `mergeRevertPatch` walks per-index and preserves every untouched
 * sibling field, so `stages.0` keeps its `index`/`name`/`finCount`/etc.
 * after a per-field revert. Server-side `_deep_merge` still atomic-
 * replaces the array, but the array we now send is fully shaped, so
 * Pydantic accepts it.
 */
function dispatchPatch(patch: Record<string, unknown>): void {
  const merged = mergeRevertPatch(
    (liveDraft.value ?? {}) as Record<string, unknown>,
    patch,
  );
  if (applyRevert !== null) applyRevert(merged);
  else vehicle.update(merged);
}

function revertOne(path: string): void {
  const patch = diff.buildRevertPatch(path);
  if (patch !== null) dispatchPatch(patch);
}

function resetPage(): void {
  // Multi-prefix-aware: a single atomic `vehicle.update(patch)` lands
  // every sibling field on the wizard surface back to baseline in one
  // tick. Critical for the Page 1.0 (source ↔ cloneSource) consistency
  // pair: the Python cross-validator (`source='clone' requires
  // cloneSource`) would 422 if the two fields landed in separate
  // debounced PATCHes, so we deliberately fold them into one patch.
  const patch = diff.buildRevertPatchForPrefixes(prefixes.value);
  if (patch !== null) dispatchPatch(patch);
}
</script>

<template>
  <aside
    v-if="
      !isWizardLocked &&
      !isDiffSuppressed &&
      baseline !== null &&
      !scopeFullyIgnored &&
      (!hideWhenEmpty || count > 0)
    "
    class="rounded-md border border-line bg-graphite-surface/30 text-2xs"
    :class="{ 'opacity-60': count === 0 }"
    :aria-label="t('diffPanel.panelAria', { title, count })"
    data-testid="page-diff-panel"
  >
    <button
      type="button"
      class="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-text-secondary transition-colors hover:bg-graphite-tint focus:bg-graphite-tint focus:outline-none focus-visible:ring-1 focus-visible:ring-warning/60"
      :aria-expanded="!collapsed"
      :aria-controls="bodyId"
      data-testid="page-diff-toggle"
      @click="toggle"
    >
      <span class="flex items-center gap-2">
        <span aria-hidden="true" class="font-mono text-text-muted">
          {{ collapsed ? "▸" : "▾" }}
        </span>
        <span>{{ title }}</span>
        <span class="font-mono tabular-nums text-text-muted">
          ({{ count }})
        </span>
      </span>
    </button>
    <div
      v-show="!collapsed"
      :id="bodyId"
      class="space-y-1.5 border-t border-line px-3 py-2"
      data-testid="page-diff-body"
    >
      <div
        v-if="count === 0"
        class="text-text-muted"
        data-testid="page-diff-empty"
      >
        {{ t("diffPanel.noneOnPage") }}
      </div>
      <ul v-else class="space-y-1.5">
        <li
          v-for="path in pagePaths"
          :key="path"
          class="flex items-start justify-between gap-2"
          :data-testid="`page-diff-row-${path}`"
        >
          <div class="min-w-0 flex-1">
            <!--
              Inner cell testids use the `page-diff-cell-*` prefix so the
              broad row-iterator selector `[data-testid^="page-diff-row-"]`
              matches only the `<li>` row wrappers, not the path + values
              labels nested inside. This keeps test assertions that walk
              the row collection from accidentally counting / asserting
              against the inner divs.
            -->
            <div
              class="truncate font-mono text-text-primary"
              data-testid="page-diff-cell-path"
            >
              {{ formatPath(path) }}
            </div>
            <div class="text-text-muted" data-testid="page-diff-cell-values">
              <span class="font-mono tabular-nums">
                {{ formatValue(diff.diffOf(path)?.before) }}
              </span>
              <span aria-hidden="true" class="mx-1">→</span>
              <span class="font-mono tabular-nums text-text-secondary">
                {{ formatValue(diff.diffOf(path)?.after) }}
              </span>
            </div>
          </div>
          <button
            type="button"
            class="shrink-0 rounded border border-line bg-graphite-tint px-2 py-1 text-text-secondary transition-colors hover:border-warning/60 hover:text-warning focus:border-warning/60 focus:text-warning focus:outline-none focus-visible:ring-1 focus-visible:ring-warning/60"
            :aria-label="
              t('diffPanel.revertField', { field: formatPath(path) })
            "
            :data-testid="`page-diff-revert-${path}`"
            @click="revertOne(path)"
          >
            <span aria-hidden="true">↺</span>
          </button>
        </li>
      </ul>
      <button
        v-if="count > 0"
        type="button"
        class="mt-2 inline-flex w-full items-center justify-center gap-1 rounded border border-warning/40 bg-warning/[0.06] px-3 py-1.5 text-2xs font-medium text-warning transition-colors hover:bg-warning/[0.12] focus:bg-warning/[0.12] focus:outline-none focus-visible:ring-1 focus-visible:ring-warning/60"
        data-testid="page-diff-reset-page"
        @click="resetPage"
      >
        {{ t("diffPanel.resetPage") }}
      </button>
    </div>
  </aside>
</template>
