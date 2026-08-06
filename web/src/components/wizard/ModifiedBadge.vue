<script setup lang="ts">
/**
 * Sandbox Mode — Per-field "modified from baseline" badge (J-R7.34.3,
 * Wave A2 of SANDBOX_MODE_PLAN.md, design D3).
 *
 * Wraps a slot containing any input / select / button. Shows a 6 px
 * amber dot at `placement` when the bound `fieldPath` differs from the
 * cloned baseline; hover / focus opens a tooltip with before / current
 * values + a one-click revert.
 *
 *   <ModifiedBadge field-path="frame.length_m" label="Length">
 *     <input v-model="vehicle.draft.frame.length_m" type="number" />
 *   </ModifiedBadge>
 *
 * Resolves the diff via `inject('draftDiff')` first so a wizard layout
 * shares one `useDraftDiff` instance across N badges (Rule #23). When
 * no provider is in scope (standalone mount, unit test) the badge
 * falls back to a local `useDraftDiff` — Rule #11 honesty: ship a
 * functional component before its host layout exists.
 *
 * A11y: role="status" + aria-label on the dot; hover AND focus open
 * the tooltip; revert button has explicit text + aria-hidden glyph.
 * Rule #20 deterministic render; Rule #22 single concern; Rule #25
 * locale-aware numeric formatter.
 *
 * @req SR-DSN-SANDBOX-DIFF-002 Rule #20 Rule #23 Rule #25
 */
import { computed, inject, ref, type Ref } from "vue";
import { storeToRefs } from "pinia";

import { useVehicleStore } from "@/stores/useVehicleStore";
import {
  useDraftDiff,
  type DraftDiffHandle,
  type FieldPath,
} from "@/composables/useDraftDiff";
import { mergeRevertPatch } from "@/lib/revertPatch";
import { t } from "@/i18n/useI18n";

/** Where the dot sits relative to the wrapped element. */
type Placement = "top-right" | "top-left" | "bottom-right" | "bottom-left";

interface Props {
  /** Dot-path into `VehicleDraft` (e.g. `frame.length_m`, `stages.0.name`). */
  fieldPath: FieldPath;
  /** Tooltip header label; defaults to the final dot-path segment. */
  label?: string;
  /** Per-instance value formatter (e.g. units, inertia tensors). */
  formatter?: (value: unknown) => string;
  /** Dot corner relative to the wrapped element (default `top-right`). */
  placement?: Placement;
}

const props = withDefaults(defineProps<Props>(), {
  label: undefined,
  formatter: undefined,
  placement: "top-right",
});

// Provider-first / local fallback (Rule #11 honesty — see file header).
const injectedDiff = inject<DraftDiffHandle | null>("draftDiff", null);
const isWizardLocked = inject<Ref<boolean>>(
  "wizardLocked",
  computed(() => false),
);
// J-CAT-SCEN.FORK-NO-DIFF — diff-surface suppression decoupled from the
// read-only lock. Fork mode keeps inputs EDITABLE but hides every yellow
// "modified from baseline" badge (the operator forked precisely to author
// freely, so a per-field deviation warning against the catalog baseline is
// noise). Default `false` so standalone mounts / unit tests + any host that
// has not opted in keep the historical badge behaviour.
const isDiffSuppressed = inject<Ref<boolean>>(
  "wizardDiffSuppressed",
  computed(() => false),
);

// ── Decoupled revert applier (J-GNC.3.3) ────────────────────────────
//
// Injection contract: a host wizard MAY `provide('applyRevert', fn)`
// where `fn: (patch: Record<string, unknown>) => void` lands a revert
// patch on THAT wizard's own store. The Vehicle wizard binds it to
// `vehicle.update`; a GNC wizard binds it to `useGncStore().update`.
// `revert()` calls the applier with the merged patch (see below). When
// no provider is in scope (standalone mount, unit test, or a wizard
// that has not wired it yet) the badge FALLS BACK to the vehicle store
// — so the revert ACTION is decoupled from any single store without
// regressing the Vehicle path (Rule #23 reuse-without-coupling,
// Rule #11 honesty, Rule #24 extend-by-injection). The `draftDiff`
// handle resolution above is unchanged: the diff is still injected
// (or locally fallback-created) exactly as before.
type ApplyRevertFn = (patch: Record<string, unknown>) => void;
const applyRevert = inject<ApplyRevertFn | null>("applyRevert", null);

// ── Live-draft ref injection (J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS) ─
//
// The `revert()` function below deep-merges the sparse revert patch
// against the LIVE draft before dispatch — without that merge the
// shallow-assign in the store's `update()` would replace the whole
// nested branch with a one-key stub (F-WIZ-PATCH). Pre-fix the merge
// always used `useVehicleStore().draft`; for the Vehicle wizard this is
// correct, but for the Mission + GNC wizards (which mount the same
// shared badge) it merged against a draft that has NO mission / gnc
// fields, so EVERY sibling silently disappeared from the patch and the
// next `update()` stripped them from the live draft (the screenshot
// pattern: `launchSetup.window_start` rendered as `<unset>` after the
// operator clicked Revert on `launchSetup.attitude_deg`).
//
// The host wizard now provides `'liveDraft'` (a `Ref<...>` to its own
// draft); we inject it here and use it for the merge. Fallback to the
// vehicle store's draft when no provider is in scope — same Rule #11
// honesty contract as `draftDiff` + `applyRevert`, same Rule #23
// reuse-without-coupling, same Rule #24 extend-by-injection. Vehicle
// path stays bit-identical (vehicle layout also provides `liveDraft`
// now, AND the fallback resolves to the same store ref). Mission +
// GNC paths now preserve every sibling field.
const injectedLiveDraft = inject<Ref<unknown> | null>("liveDraft", null);

const vehicle = useVehicleStore();
const { draft, baseline } = storeToRefs(vehicle);

// Resolve the live-draft ref the merge will read against. The fallback
// (`draft` from the vehicle store) is a `Ref<VehicleDraft>` — we widen
// to `Ref<unknown>` so the unified type accommodates Mission / GNC /
// future drafts via the injected provider.
const liveDraft: Ref<unknown> =
  injectedLiveDraft ?? (draft as unknown as Ref<unknown>);

const diff: DraftDiffHandle = injectedDiff ?? useDraftDiff(draft, baseline);

// ── Reactive state ──────────────────────────────────────────────────

const entry = computed(() => diff.diffOf(props.fieldPath));
const isModified = computed(
  () => !isWizardLocked.value && !isDiffSuppressed.value && entry.value !== null,
);

const fallbackLabel = computed(() => {
  const segs = props.fieldPath.split(".");
  return segs[segs.length - 1] ?? props.fieldPath;
});

const displayLabel = computed(() => props.label ?? fallbackLabel.value);

// Default formatter — locale-aware numbers, raw strings, JSON for
// nested structures. Per-field overrides go via the `formatter` prop.
function defaultFormatter(v: unknown): string {
  if (v === null) return "—";
  if (v === undefined) return "<unset>";
  if (typeof v === "number") {
    return Number.isFinite(v)
      ? v.toLocaleString(undefined, { maximumFractionDigits: 4 })
      : String(v);
  }
  if (typeof v === "string") return v;
  if (typeof v === "boolean") return v ? "true" : "false";
  return JSON.stringify(v);
}

const format = (v: unknown) => (props.formatter ?? defaultFormatter)(v);

const beforeText = computed(() =>
  entry.value ? format(entry.value.before) : "",
);
const afterText = computed(() =>
  entry.value ? format(entry.value.after) : "",
);

const ariaLabel = computed(() =>
  t("modifiedBadge.ariaModified", {
    label: displayLabel.value,
    before: beforeText.value,
    after: afterText.value,
  }),
);

// ── Tooltip + revert ────────────────────────────────────────────────

const tooltipVisible = ref(false);
function showTooltip(): void {
  tooltipVisible.value = true;
}
function hideTooltip(): void {
  tooltipVisible.value = false;
}

function revert(): void {
  const patch = diff.buildRevertPatch(props.fieldPath);
  if (patch === null) {
    hideTooltip();
    return;
  }
  // Deep-merge with the live draft before dispatch — the store's
  // `update()` is `Object.assign(draft, patch)` (shallow), so a nested
  // patch like `{ frame: { length_m: 1.094 } }` (Vehicle) or
  // `{ launchSetup: { attitude_deg: 89 } }` (Mission) would otherwise
  // replace the WHOLE branch and drop every sibling field — F-WIZ-PATCH
  // (Rule #15 root-cause hazard). `mergeRevertPatch` lives in `@/lib` so
  // PageDiffPanel + WizardDiffModal (J-R7.34.4) share the fix (#23).
  //
  // J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS (2026-06-05): the merge
  // reads against `liveDraft` (the INJECTED ref) so non-vehicle
  // wizards merge against their OWN draft, not the vehicle store. See
  // the `liveDraft` injection block above for the founding scenario.
  const merged = mergeRevertPatch(
    (liveDraft.value ?? {}) as Record<string, unknown>,
    patch,
  );
  // Decoupled dispatch (J-GNC.3.3): prefer the injected applier so the
  // badge serves ANY wizard; fall back to the vehicle store when no
  // applier is provided (unprovided wizard / standalone / unit test).
  if (applyRevert !== null) {
    applyRevert(merged);
  } else {
    vehicle.update(merged as Parameters<typeof vehicle.update>[0]);
  }
  hideTooltip();
}

// Placement → Tailwind utility lookups (not switch) so Rule #24
// extensibility is one entry, not a new branch.
const PLACEMENT_DOT_CLASS: Record<Placement, string> = {
  "top-right": "-top-0.5 -right-0.5",
  "top-left": "-top-0.5 -left-0.5",
  "bottom-right": "-bottom-0.5 -right-0.5",
  "bottom-left": "-bottom-0.5 -left-0.5",
};
const PLACEMENT_TOOLTIP_CLASS: Record<Placement, string> = {
  "top-right": "top-4 right-0",
  "top-left": "top-4 left-0",
  "bottom-right": "bottom-4 right-0",
  "bottom-left": "bottom-4 left-0",
};
const dotPlacementClass = computed(() => PLACEMENT_DOT_CLASS[props.placement]);
const tooltipPlacementClass = computed(
  () => PLACEMENT_TOOLTIP_CLASS[props.placement],
);
</script>

<template>
  <span class="relative inline-block">
    <slot />
    <span
      v-if="isModified"
      class="modified-badge-anchor absolute z-10"
      :class="dotPlacementClass"
      data-testid="modified-badge-dot"
      :data-field-path="fieldPath"
    >
      <button
        type="button"
        class="block h-1.5 w-1.5 rounded-full bg-warning shadow-glow-warning transition-transform hover:scale-125 focus:scale-125 focus:outline-none focus-visible:ring-1 focus-visible:ring-warning/60"
        role="status"
        :aria-label="ariaLabel"
        :title="`${displayLabel}: ${beforeText} → ${afterText}`"
        @mouseenter="showTooltip"
        @mouseleave="hideTooltip"
        @focusin="showTooltip"
        @focusout="hideTooltip"
        @click.stop.prevent="revert"
      />
      <transition name="modified-badge-fade">
        <div
          v-if="tooltipVisible"
          class="absolute z-20 min-w-[14rem] rounded-md border border-line bg-graphite-elevated/95 p-2.5 text-2xs shadow-elevated backdrop-blur-sm"
          :class="tooltipPlacementClass"
          role="tooltip"
          data-testid="modified-badge-tooltip"
          @mouseenter="showTooltip"
          @mouseleave="hideTooltip"
        >
          <div
            class="mb-1.5 font-display font-medium text-warning"
            data-testid="modified-badge-label"
          >
            {{ displayLabel }} · {{ t("modifiedBadge.modified") }}
          </div>
          <div class="space-y-1 text-text-secondary">
            <div class="flex gap-2">
              <span class="text-text-muted">{{
                t("modifiedBadge.original")
              }}</span>
              <span
                class="font-mono tabular-nums text-text-primary"
                data-testid="modified-badge-before"
                >{{ beforeText }}</span
              >
            </div>
            <div class="flex gap-2">
              <span class="text-text-muted">{{
                t("modifiedBadge.current")
              }}</span>
              <span
                class="font-mono tabular-nums text-text-primary"
                data-testid="modified-badge-after"
                >{{ afterText }}</span
              >
            </div>
          </div>
          <button
            type="button"
            class="mt-2 inline-flex w-full items-center justify-center gap-1 rounded border border-line bg-graphite-tint px-2 py-1 text-2xs font-medium text-text-secondary transition-colors hover:border-warning/60 hover:text-warning focus:border-warning/60 focus:text-warning focus:outline-none"
            data-testid="modified-badge-revert"
            @click.stop.prevent="revert"
          >
            <span aria-hidden="true">↺</span>
            <span>{{ t("modifiedBadge.revert") }}</span>
          </button>
        </div>
      </transition>
    </span>
  </span>
</template>

<style scoped>
.modified-badge-fade-enter-active,
.modified-badge-fade-leave-active {
  transition: opacity 120ms ease;
}
.modified-badge-fade-enter-from,
.modified-badge-fade-leave-to {
  opacity: 0;
}

/* `.modified-badge-anchor` keeps the dot pointer-events-on so the
   button is clickable, but transparent to the surrounding flex/grid
   layout (the dot lives in absolute positioning, not in the input's
   inline box). */
.modified-badge-anchor {
  pointer-events: auto;
}
</style>
