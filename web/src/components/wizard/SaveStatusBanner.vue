<script setup lang="ts">
/**
 * Sandbox Mode — Save status banner for Stage 1 wizard.
 *
 * J-R7.PAGE10.GAP2 (2026-06-03) — Rule #13 fail-loud visibility for
 * the silent server-sync states. The `useVehicleStore` already wires
 * `reportError` toasts for 4xx/5xx PATCH/POST/sign failures (Finding
 * P-1 closure, 2026-05-23), but **network failures stay silent by
 * design** (transient + recoverable; spam suppression). The Rule #31
 * deep inspection of vehicle/entry (2026-06-03) found two operator-
 * visibility gaps that flow from that policy:
 *
 *   1. `serverState='offline'` produces **no visible UI signal** —
 *      the operator can edit for an hour, lose wifi mid-session, and
 *      only discover on reload that nothing reached the backend.
 *   2. `serverState='error'` surfaces a toast (auto-dismisses after
 *      8 s) but leaves no persistent affordance to retry — once the
 *      toast fades, the operator is back to silence.
 *
 * This banner closes both gaps with a single read-only surface mounted
 * at the wizard layout level (just below the signed-draft banner). It
 * follows the same visual vocabulary as the signed banner (Tailwind
 * `border + bg-warning/[0.04]`) so the operator's eye binds the
 * "wizard-level status strip" to one consistent block.
 *
 * 4 visual states:
 *   - `synced`   → component is `v-if`-suppressed (no banner). The
 *                  default happy path stays visually clean — operators
 *                  on a healthy connection never see this surface.
 *   - `offline`  → amber banner "Working offline — changes saved
 *                  locally, will sync when reconnected" + retry button.
 *   - `error`    → red banner "Last save was rejected by the server:
 *                  <lastError>" + retry button. The toast remains the
 *                  primary "you can act now" signal; this banner is
 *                  the **persistent** record so operators who missed
 *                  the toast (multitasking, brief tab focus loss) can
 *                  still see the state.
 *   - `creating`/`syncing`/`idle`/`signed` → component is
 *                  `v-if`-suppressed (the signed banner is rendered
 *                  by the layout itself for `signed`).
 *
 * Why a separate component (not inline in `VehicleWizardLayout.vue`):
 * the same banner shape applies to mission + GNC + scenario stores
 * (each owns a `serverState` of the same shape — `'idle' | 'creating' |
 * 'syncing' | 'synced' | 'offline' | 'error' | 'signed'`). Rule #23
 * reusability — the host wizard only injects the store handle + a
 * retry callback; the visual + a11y + retry-button structure stays
 * here. Mission/GNC wizards inherit the surface in their own GAP2
 * follow-up sessions without copy-pasting Tailwind classes.
 *
 * Why retry-via-prop, not direct store import: the same component
 * serves N wizards (Vehicle / Mission / GNC) whose stores have
 * different action signatures (`vehicle.retry()` vs `mission.retry()`).
 * The caller binds whichever fits — same pattern `ModifiedBadge` uses
 * for `applyRevert` (Rule #24 extend-by-injection).
 *
 * A11y: `role="status"` so screen readers announce changes;
 * `aria-live="polite"` so the announcement does not interrupt the
 * operator mid-form; retry button carries an explicit aria-label so
 * the announcement names the action verbatim.
 *
 * @req SR-DSN-VEHICLE-FAIL-LOUD-002 Rule #13 + Rule #23 + Rule #31 category 6
 */
import { computed } from 'vue'
import { CloudOff, AlertCircle, RotateCw } from 'lucide-vue-next'
import type { VehicleServerState } from '@/stores/useVehicleStore'
import { t } from '@/i18n/useI18n'

interface Props {
  /** Current sync state from the consuming wizard's store. */
  serverState: VehicleServerState
  /** Last error text (free-form from the backend or `errorMessage`). */
  lastError: string | null
  /**
   * Operator-initiated retry. Called when the user clicks the
   * "Retry now" button. Should be `vehicle.retry` / `mission.retry`
   * / etc — a function that clears `lastError`, resets the dedup
   * memo, and re-schedules a flush. See `useVehicleStore.retry`
   * for the canonical implementation contract.
   */
  onRetry: () => void
  /**
   * Optional in-flight flag — when `true`, the retry button shows a
   * spinner and disables itself to prevent double-clicks. Defaults
   * to `false` so callers that don't care can omit it.
   */
  retrying?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  retrying: false,
})

// Only render for the two states that need operator visibility.
// `creating`/`syncing` are transient (sub-second), `synced`/`idle`
// are the happy paths, `signed` already gets its own banner from
// the layout. Hiding here keeps the wizard visually clean on the
// dominant path; only `offline` + `error` surface.
const visible = computed(
  () => props.serverState === 'offline' || props.serverState === 'error',
)

const isOffline = computed(() => props.serverState === 'offline')
const isError = computed(() => props.serverState === 'error')

// Retry button gates: disable while in-flight (avoid the operator
// triple-clicking and queueing 3 redundant PATCHes). The visible flag
// already gates the surface for the wrong serverState; this guard is
// only about the click-through.
const canRetry = computed<boolean>(() => visible.value && !props.retrying)

// Long error strings can overflow the banner. Soft-truncate at 160
// chars with an ellipsis — the toast carries the full string, the
// banner is the persistent at-a-glance signal. The chosen cap leaves
// room for the title + retry button on a 720px viewport.
const MAX_DETAIL_CHARS = 160
const detailText = computed<string | null>(() => {
  const raw = props.lastError
  if (!raw) return null
  return raw.length > MAX_DETAIL_CHARS
    ? raw.slice(0, MAX_DETAIL_CHARS - 1) + '…'
    : raw
})

function handleRetry(): void {
  if (!canRetry.value) return
  props.onRetry()
}
</script>

<template>
  <!--
    Rendered as a sibling of the signed-draft banner in
    VehicleWizardLayout.vue so the visual stack reads:
      [ signed banner    ] (only when signed)
      [ save status      ] (only when offline / error)
      [ hairline rule    ]
      [ wizard grid      ]
    Operators on the happy path see nothing here — only the hairline
    separates header from form.
  -->
  <div
    v-if="visible"
    class="flex items-start gap-3 rounded-lg border px-4 py-3 text-2xs"
    :class="
      isError
        ? 'border-danger/40 bg-danger/[0.06] text-danger'
        : 'border-warning/40 bg-warning/[0.06] text-warning'
    "
    role="status"
    aria-live="polite"
    data-testid="save-status-banner"
    :data-state="serverState"
  >
    <component
      :is="isError ? AlertCircle : CloudOff"
      :size="14"
      :stroke-width="1.8"
      class="mt-0.5 shrink-0"
      aria-hidden="true"
    />
    <div class="min-w-0 flex-1 space-y-1">
      <div data-testid="save-status-title">
        <template v-if="isOffline">
          {{ t('wizardChrome.saveStatus.offlineDetail') }}
        </template>
        <template v-else-if="isError">
          {{ t('wizardChrome.saveStatus.errorDetail') }}
        </template>
      </div>
      <p
        v-if="detailText"
        class="font-mono text-2xs opacity-80"
        data-testid="save-status-detail"
      >
        {{ detailText }}
      </p>
    </div>
    <button
      type="button"
      class="inline-flex shrink-0 items-center gap-1.5 rounded-md border px-3 py-1.5 text-2xs font-medium transition-all disabled:cursor-not-allowed disabled:opacity-50"
      :class="
        isError
          ? 'border-danger/40 bg-danger/10 hover:bg-danger/20 focus:bg-danger/20'
          : 'border-warning/40 bg-warning/10 hover:bg-warning/20 focus:bg-warning/20'
      "
      :disabled="!canRetry"
      data-testid="save-status-retry"
      :aria-label="t('wizardChrome.saveStatus.retryAria', { state: serverState })"
      @click="handleRetry"
    >
      <RotateCw
        v-if="!retrying"
        :size="12"
        :stroke-width="2"
        aria-hidden="true"
      />
      <span
        v-else
        class="inline-block h-3 w-3 animate-spin rounded-full border-2 border-current opacity-30 border-t-current"
        aria-hidden="true"
      />
      <span v-if="retrying">{{ t('wizardChrome.saveStatus.retrying') }}</span>
      <span v-else>{{ t('wizardChrome.saveStatus.retryNow') }}</span>
    </button>
  </div>
</template>
