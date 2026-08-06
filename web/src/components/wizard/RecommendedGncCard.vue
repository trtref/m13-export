<script setup lang="ts">
/**
 * RecommendedGncCard — "Apply verified combo" surface (J-GNC.G1).
 *
 * Closes the operational orphan flagged by the user (G1 of the Stage-3
 * gap audit): every rocket in the catalog that finished `tools/gnc_design_campaign.py`
 * carries a `recommended_gnc:` block (verified per-rocket nav/control/allocation/
 * guidance combo), `useGncStore.applyRecommended(rec)` is implemented + tested
 * (J-GNC.2.3), and `gncSpecToDraft` is the shared converter (Rule #23 — the
 * canonical mapping used by the GNC store, so applying lands on the exact
 * recommendation without phantom differences) — but no Vue
 * page calls the action. The operator hand-picks 4 backends per rocket even
 * when a verified combo exists. This card is the missing button: a single
 * import path the wizard can mount on any Stage-3 page.
 *
 * Behaviour matrix (Rule #38 — count states honestly; Rule #36 — never
 * fabricate; Rule #13 — fail-loud on real error):
 *
 *   ┌──────────────────────┬──────────────────────────────────────────────┐
 *   │ State                │ Surface                                       │
 *   ├──────────────────────┼──────────────────────────────────────────────┤
 *   │ no cloneSource       │ muted info: "Authored from scratch — no       │
 *   │ (scratch authoring)  │  verified combo to import"                    │
 *   ├──────────────────────┼──────────────────────────────────────────────┤
 *   │ loading              │ spinner: "Loading verified combo…"            │
 *   ├──────────────────────┼──────────────────────────────────────────────┤
 *   │ rec === null (404)   │ muted info: "This rocket has no verified      │
 *   │                      │  combo yet — author from scratch"             │
 *   ├──────────────────────┼──────────────────────────────────────────────┤
 *   │ error (≠ 404)        │ red panel + Retry button (Rule #13)           │
 *   ├──────────────────────┼──────────────────────────────────────────────┤
 *   │ rec available        │ verified-combo preview (nav/ctrl/alloc/       │
 *   │                      │  per-phase guidance + status badge) +         │
 *   │                      │  primary CTA "Apply verified combo"           │
 *   ├──────────────────────┼──────────────────────────────────────────────┤
 *   │ just applied         │ 2-second "✓ Imported" affordance, then        │
 *   │                      │  re-enables (the operator can edit a section  │
 *   │                      │  on 3.2-3.5 and re-import here without        │
 *   │                      │  navigating away)                             │
 *   └──────────────────────┴──────────────────────────────────────────────┘
 *
 * Reusable by design (Rule #23): mounted on Page 3.7 (Review) per the user's
 * G1 ask, but the component takes NO props — it reads `cloneSource` from
 * `useVehicleStore` and dispatches into `useGncStore` directly — so dropping
 * `<RecommendedGncCard />` on any Stage-3 page (or in `GncWizardLayout` as a
 * header banner) is one line. Pinia stores are accessed lazily inside the
 * computed/setup body so the import order stays safe (same idiom
 * `useGncStore.upstreamSignedAt` uses).
 *
 * NOT a guarded apply: clicking re-applies on every press (Rule #34 sandbox —
 * everything editable, every change visible via `<ModifiedBadge>`, every
 * change revertable via `<PageDiffPanel>`). Re-importing after manual tuning
 * REPLACES the four stack sections (nav/ctrl/alloc/guidance) on top of the
 * draft via `gnc.applyRecommended` → `gncSpecToDraft` → shallow-merge; the
 * untouched sections (sensors/seeker/actuators/tuning/authoring metadata)
 * pass through unchanged. Same discipline as the Page-3.6 Smart Auto-Design
 * "Apply to GNC config" button (J-GNC.2.2 / R3.14.5).
 *
 * Rule #31 cat 9 (handler-execution proof): every `@click`/`@keydown` path
 * is asserted by a vue-test-utils mount spec (see
 * `__tests__/RecommendedGncCard.spec.ts`) — text-only / vue-tsc cannot see a
 * runtime crash like the `structuredClone(<reactive>)` footgun
 * (2026-05-31). This component holds NO reactive proxies in its handlers;
 * the data it forwards (`rec`) is the plain JSON `RecommendedGnc` returned
 * by axios — safe to pass directly to `gnc.applyRecommended`.
 *
 * @req SR-UX-050 Rule #13 Rule #16 Rule #23 Rule #31 Rule #36 Rule #38
 */
import { computed, onUnmounted, ref, watch } from 'vue'
import { Check, Loader2, RefreshCw, ShieldCheck, AlertTriangle, Info } from 'lucide-vue-next'
import { fetchRecommendedGnc } from '@/api/rockets'
import { useGncStore } from '@/stores/useGncStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { resolveLineagePresetId } from '@/composers/lineage'
import type { RecommendedGnc, RecommendedGncStatus } from '@/types/gnc'
import { t } from '@/i18n/useI18n'

// Lazy store access mirrors `useGncStore.upstreamSignedAt` — the GNC store
// never imports the vehicle store at module scope, so reaching for it inside
// the setup body keeps Pinia init order trivially safe.
const gnc = useGncStore()
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — feed the lineage-aware
// resolver so a family-default draft still loads the rep's
// `recommended_gnc.combo` (Stage-3 advisory) without re-reading raw
// cloneSource (null on that arm post-plan). The variable name stays
// `cloneSource` for prop compatibility downstream — the value is the
// resolved lineage id, not the raw field.
const cloneSource = computed<string | null>(() => resolveLineagePresetId(useVehicleStore().draft))

// ── Fetch lifecycle (Rule #13 fail-loud honesty matrix) ──
//
// loading=true while a request is in flight.
// recommended=null    → either no cloneSource (scratch) OR the rocket has no
//                        verified combo on disk (the API collapses 404 → null
//                        on its side, so the catch path below NEVER sees a
//                        404 — it's only triggered by a REAL failure 500 /
//                        network / malformed body, Rule #13).
// error !== null      → the real failure surfaced loud + the operator gets a
//                        Retry button. The combo preview is hidden while
//                        error is set so we never fabricate a stack the API
//                        did not supply (Rule #36).
const recommended = ref<RecommendedGnc | null>(null)
const loading = ref(false)
const error = ref<Error | null>(null)
const recommendedGuidance = computed(() => recommended.value?.guidance ?? null)
const isFusedRecommended = computed(
  () => recommended.value?.gnc_mode === 'fused_reserve',
)
const recommendedMode = computed(() =>
  isFusedRecommended.value ? 'fused-reserve' : 'separated',
)

// Bumps on every load; lets a stale Promise that resolves AFTER the
// cloneSource changed bail out instead of clobbering fresh state.
let _loadEpoch = 0

async function load(): Promise<void> {
  const id = cloneSource.value
  const epoch = ++_loadEpoch
  if (id === null) {
    recommended.value = null
    loading.value = false
    error.value = null
    return
  }
  loading.value = true
  error.value = null
  try {
    const rec = await fetchRecommendedGnc(id)
    if (epoch !== _loadEpoch) return
    recommended.value = rec
  } catch (err) {
    if (epoch !== _loadEpoch) return
    error.value = err instanceof Error ? err : new Error(String(err))
    recommended.value = null
  } finally {
    if (epoch === _loadEpoch) loading.value = false
  }
}

// `immediate: true` so the first watcher fire is the initial load — the
// component doesn't have to call any kick-off function.
watch(cloneSource, () => void load(), { immediate: true })

// ── Apply action ──────────────────────────────────────────────────────
//
// `applyOk` is a 2-second flash AFFORDANCE after a successful apply — the
// operator sees a green "Imported" pill so the silent state mutation has a
// visible acknowledgment. Then the button re-enables so they can edit
// Page 3.2-3.5 and re-import without navigating away. NOT a permanent
// disable: re-applying is a legitimate UX (Rule #34 sandbox — every action
// is reversible by editing a section + re-clicking).
const applyOk = ref(false)
let _applyOkTimer: ReturnType<typeof setTimeout> | null = null

function applyVerifiedCombo(): void {
  const rec = recommended.value
  if (rec === null) return
  // The store action handles the merge via the shared `gncSpecToDraft`
  // converter — the canonical store mapping, so applying lands the draft
  // exactly on the recommendation without phantom differences.
  gnc.applyRecommended(rec)
  applyOk.value = true
  if (_applyOkTimer !== null) clearTimeout(_applyOkTimer)
  _applyOkTimer = setTimeout(() => {
    applyOk.value = false
    _applyOkTimer = null
  }, 2000)
}

onUnmounted(() => {
  if (_applyOkTimer !== null) clearTimeout(_applyOkTimer)
})

// ── Status badge styling (catalog status is nullable on the wire) ──
// Missing or future/unknown values fail closed to `pending`: the card must not
// present an ungraded recommendation as verified merely because an older
// catalog omitted the status field (Rule #36).
const recommendedStatus = computed<RecommendedGncStatus>(() => {
  const status = recommended.value?.status
  if (status === 'pass' || status === 'partial' || status === 'fail') return status
  return 'pending'
})

const STATUS_STYLE = computed<Record<
  RecommendedGncStatus,
  { label: string; cls: string }
>>(() => ({
  pass: {
    label: t('recGnc.statusPass'),
    cls: 'border-success/40 bg-success/[0.08] text-success',
  },
  partial: {
    label: t('recGnc.statusPartial'),
    cls: 'border-warning/40 bg-warning/[0.08] text-warning',
  },
  fail: {
    label: t('recGnc.statusFail'),
    cls: 'border-error/40 bg-error/[0.08] text-error',
  },
  pending: {
    label: t('recGnc.statusPending'),
    cls: 'border-line bg-graphite-surface/40 text-text-secondary',
  },
}))
</script>

<template>
  <section
    class="space-y-2"
    data-testid="recommended-gnc-card"
  >
    <div class="text-2xs text-text-muted">
      {{ t('recGnc.header') }}
    </div>

    <!-- (1) Scratch authoring — no cloneSource, nothing to import. ──── -->
    <div
      v-if="cloneSource === null"
      class="flex items-start gap-2 rounded-md border border-line bg-graphite-surface/40 p-3 text-2xs text-text-muted"
      role="status"
      data-testid="recommended-gnc-scratch"
    >
      <Info
        :size="12"
        :stroke-width="1.6"
        class="mt-0.5 shrink-0"
      />
      <span>
        {{ t('recGnc.scratch') }}
      </span>
    </div>

    <!-- (2) Loading state ─────────────────────────────────────────────── -->
    <div
      v-else-if="loading"
      class="flex items-center gap-2 rounded-md border border-line bg-graphite-surface/40 p-3 text-2xs text-text-muted"
      role="status"
      data-testid="recommended-gnc-loading"
    >
      <Loader2
        :size="12"
        :stroke-width="1.7"
        class="animate-spin shrink-0"
      />
      <span>{{ t('recGnc.loading') }}</span>
    </div>

    <!-- (3) Real fetch error — surfaced LOUD (Rule #13) + Retry. ──────── -->
    <div
      v-else-if="error !== null"
      class="space-y-2 rounded-md border border-error/30 bg-error/[0.06] p-3 text-2xs"
      role="alert"
      aria-live="polite"
      data-testid="recommended-gnc-error"
    >
      <div class="flex items-start gap-2 text-error">
        <AlertTriangle
          :size="12"
          :stroke-width="1.7"
          class="mt-0.5 shrink-0"
        />
        <span class="leading-relaxed">
          {{ t('recGnc.errPre') }}
          <span class="font-mono text-text-primary">{{ cloneSource }}</span>{{ t('recGnc.errPost') }}
        </span>
      </div>
      <p class="font-mono text-3xs text-text-secondary/80 break-words">
        {{ error.message }}
      </p>
      <button
        class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-2.5 py-1 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary focus:outline-none focus:ring-1 focus:ring-accent"
        data-testid="recommended-gnc-retry"
        @click="load"
      >
        <RefreshCw
          :size="11"
          :stroke-width="1.6"
        />
        <span>{{ t('recGnc.retry') }}</span>
      </button>
    </div>

    <!-- (4) Rocket has no verified combo (legit 404 — Rule #36 honest). ── -->
    <div
      v-else-if="recommended === null"
      class="flex items-start gap-2 rounded-md border border-line bg-graphite-surface/40 p-3 text-2xs text-text-muted"
      role="status"
      data-testid="recommended-gnc-none"
    >
      <Info
        :size="12"
        :stroke-width="1.6"
        class="mt-0.5 shrink-0"
      />
      <span>
        <span class="font-mono text-text-secondary">{{ cloneSource }}</span>
        {{ t('recGnc.nonePost') }}
      </span>
    </div>

    <!-- (5) Verified combo available — preview + primary CTA. ─────────── -->
    <div
      v-else
      class="space-y-3 rounded-md border p-3 text-2xs"
      :class="STATUS_STYLE[recommendedStatus].cls"
      data-testid="recommended-gnc-available"
    >
      <header class="flex items-start justify-between gap-3">
        <div class="flex items-start gap-2">
          <ShieldCheck
            :size="13"
            :stroke-width="1.7"
            class="mt-0.5 shrink-0"
          />
          <div class="space-y-0.5">
            <p class="font-medium text-text-primary leading-tight">
              {{ t('recGnc.comboForPre') }}
              <span class="font-mono">{{ cloneSource }}</span>
            </p>
            <p class="text-text-secondary leading-relaxed">
              {{ t(isFusedRecommended ? 'recGnc.comboDescFused' : 'recGnc.comboDesc') }}
            </p>
          </div>
        </div>
        <span
          class="shrink-0 rounded-full border px-2 py-0.5 text-3xs font-medium"
          :class="STATUS_STYLE[recommendedStatus].cls"
          data-testid="recommended-gnc-status-badge"
        >
          {{ STATUS_STYLE[recommendedStatus].label }}
        </span>
      </header>

      <!-- Combo preview (read-only). ──────────────────────────────────── -->
      <dl
        class="grid grid-cols-2 gap-x-4 gap-y-2 border-t border-line/40 pt-2.5 sm:grid-cols-4"
        data-testid="recommended-gnc-preview"
      >
        <div>
          <dt class="text-3xs uppercase tracking-wide text-text-muted">
            {{ t('recGnc.nav') }}
          </dt>
          <dd class="mt-0.5 font-mono text-2xs text-text-primary">
            {{ recommended.navigation ?? '—' }}
          </dd>
        </div>
        <div data-testid="recommended-gnc-mode">
          <dt class="text-3xs uppercase tracking-wide text-text-muted">
            {{ t('recGnc.mode') }}
          </dt>
          <dd class="mt-0.5 font-mono text-2xs text-text-primary">
            {{ recommendedMode }}
          </dd>
        </div>
        <div v-if="!isFusedRecommended">
          <dt class="text-3xs uppercase tracking-wide text-text-muted">
            {{ t('recGnc.ctrl') }}
          </dt>
          <dd class="mt-0.5 font-mono text-2xs text-text-primary">
            {{ recommended.control ?? '—' }}
          </dd>
        </div>
        <div v-if="!isFusedRecommended">
          <dt class="text-3xs uppercase tracking-wide text-text-muted">
            {{ t('recGnc.alloc') }}
          </dt>
          <dd class="mt-0.5 font-mono text-2xs text-text-primary">
            {{ recommended.allocation ?? '—' }}
          </dd>
        </div>
        <div v-if="!isFusedRecommended">
          <dt class="text-3xs uppercase tracking-wide text-text-muted">
            {{ t('recGnc.guidance') }}
          </dt>
          <dd class="mt-0.5 space-y-0.5 font-mono text-3xs leading-relaxed text-text-secondary">
            <!-- J-GNC session 6 — the catalog now carries the ordered guidance
                 PROGRAM (snake_case segments). Render it verbatim when present;
                 fall back to the legacy boost/coast/terminal map for catalogs
                 not yet regenerated; show — when neither is set (Rule #36). -->
            <template
              v-if="
                Array.isArray(recommendedGuidance?.program) &&
                  recommendedGuidance.program.length > 0
              "
            >
              <div
                v-for="(seg, i) in recommendedGuidance.program"
                :key="i"
              >
                {{ seg.law_id
                }}<template v-if="seg.guard"> → {{ seg.guard }}</template>
              </div>
            </template>
            <template v-else>
              <div v-if="recommendedGuidance?.boost">
                boost: {{ recommendedGuidance.boost }}
              </div>
              <div v-if="recommendedGuidance?.coast">
                coast: {{ recommendedGuidance.coast }}
              </div>
              <div v-if="recommendedGuidance?.terminal">
                terminal: {{ recommendedGuidance.terminal }}
              </div>
              <div
                v-if="
                  !recommendedGuidance?.boost &&
                    !recommendedGuidance?.coast &&
                    !recommendedGuidance?.terminal
                "
                class="text-text-muted"
              >
                —
              </div>
            </template>
          </dd>
        </div>
      </dl>

      <!-- Acceptance margins (only when the campaign measured them).
           F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME, 2026-06-05): read
           `miss_m` (the achieved closest-approach distance from the C1
           intercept test) instead of the pre-F-7 `min_range_m` (which
           implied a min-range envelope capability). Mirrors
           `recommended_mission.acceptance.miss_m` semantics — the
           displayed copy now matches the field name and the operator's
           mental model ("miss 4 m" reads as the achieved miss, not a
           vehicle minimum-range capability). ─── -->
      <p
        v-if="
          recommended.acceptance &&
            (recommended.acceptance.gain_margin_db != null ||
              recommended.acceptance.phase_margin_deg != null ||
              recommended.acceptance.miss_m != null)
        "
        class="font-mono text-3xs text-text-secondary/80"
        data-testid="recommended-gnc-acceptance"
      >
        <template v-if="recommended.acceptance.gain_margin_db != null">
          GM {{ recommended.acceptance.gain_margin_db.toFixed(1) }} dB ·
        </template>
        <template v-if="recommended.acceptance.phase_margin_deg != null">
          PM {{ recommended.acceptance.phase_margin_deg.toFixed(1) }}° ·
        </template>
        <template v-if="recommended.acceptance.miss_m != null">
          {{ t('recGnc.missPrefix') }} {{ recommended.acceptance.miss_m.toFixed(0) }} m ·
        </template>
        {{ t('recGnc.interceptPrefix') }} {{ recommended.acceptance.intercept ?? '—' }}
      </p>

      <!-- Primary CTA. ────────────────────────────────────────────────── -->
      <div class="flex items-center gap-2 border-t border-line/40 pt-2.5">
        <button
          class="inline-flex items-center gap-2 rounded-md bg-accent px-3.5 py-1.5 text-xs font-medium text-white transition-opacity hover:opacity-90 focus:outline-none focus:ring-2 focus:ring-accent disabled:cursor-not-allowed disabled:opacity-40"
          data-testid="recommended-gnc-apply"
          :aria-label="t('recGnc.applyAria', { x: cloneSource ?? '' })"
          @click="applyVerifiedCombo"
        >
          <ShieldCheck
            :size="13"
            :stroke-width="1.8"
          />
          <span>{{ t('recGnc.apply') }}</span>
        </button>
        <span
          v-if="applyOk"
          class="inline-flex items-center gap-1.5 text-2xs text-success"
          role="status"
          data-testid="recommended-gnc-applied"
        >
          <Check
            :size="12"
            :stroke-width="2"
          />
          <span>{{ t('recGnc.imported') }}</span>
        </span>
      </div>
    </div>
  </section>
</template>
