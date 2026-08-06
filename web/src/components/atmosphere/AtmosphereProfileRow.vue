<script setup lang="ts">
/**
 * AtmosphereProfileRow — J-ENV-MSIS Phase 5A (Rule #103 domain_fact surface).
 *
 * The empirical atmosphere is a LAUNCH-ENVIRONMENT FACT (density/temperature/
 * wind depend on latitude + season + solar activity, NOT on the vehicle), so it
 * is a `domain_fact` (Rule #103), not a `tunable_parameter`. Per Rule #103 the
 * base representation is a STABLE read-only summary row + an explicit `Change`
 * action (a picker list) — NEVER a disabled `<select>`. The same surface renders
 * in locked / fork / edit; only the action availability changes.
 *
 * Layout:
 *   • Simple view (default): one read-only summary line
 *     «Mid-latitude · moderate solar · simple wind [EST]» + a `Change` button +
 *     an `<AtmosphereProvenanceRow>` (Rule #88 disclosure) + `Advanced ▾`.
 *   • Change: reveals a radio-list of the committed climatology profiles.
 *   • Advanced: READ-ONLY generation inputs (F10.7/F10.7a/Ap/wind model),
 *     table ceiling and bundle seal from the selected frozen artifact.
 *
 * Only the profile id is operator-authored. The numeric generation inputs and
 * wind model are immutable catalog facts: presenting them as editable commands
 * was a Rule #16/#36/#99 violation because runtime consumed the sealed CSV and
 * ignored the draft copies. Manual wind layers, when present, explicitly
 * override the profile wind and that precedence is shown next to the value.
 */
import { computed } from 'vue'
import { ChevronDown, Settings2, ShieldCheck } from 'lucide-vue-next'
import { t } from '@/i18n/useI18n'
import EstimateBadge from '@/components/composer/EstimateBadge.vue'
import AtmosphereProvenanceRow from './AtmosphereProvenanceRow.vue'
import {
  ATMOSPHERE_PROFILE_IDS,
  ATMOSPHERE_PROFILE_META,
  atmosphereProfileDefaultWindModel,
  atmosphereProfileUsesExactLegacyEvaluator,
  type AtmosphereProfileId,
} from '@/lib/atmosphere/defaults'

const props = withDefaults(
  defineProps<{
    /** The resolved profile id (already auto-derived upstream when unset). */
    profileId: AtmosphereProfileId
    /** True when the operator explicitly picked (vs. latitude auto-derive). */
    isExplicit?: boolean
    /** Local disclosure state only; never persisted into the mission draft. */
    advancedEnabled?: boolean
    /** Authored manual layers override the sealed profile's wind column. */
    manualWindLayerCount?: number
    /** Whether the "Change" picker list is open. */
    changeOpen?: boolean
    /** Signed/frozen — disables profile mutation; read-only disclosure remains. */
    signed?: boolean
    /** Catalog-reference read-only (locked but not signed) — same disable, warm
     *  styling handled by the parent shell. */
    readOnlyLocked?: boolean
  }>(),
  {
    isExplicit: false,
    advancedEnabled: false,
    manualWindLayerCount: 0,
    changeOpen: false,
    signed: false,
    readOnlyLocked: false,
  },
)

const emit = defineEmits<{
  (e: 'update:profileId', v: AtmosphereProfileId): void
  (e: 'update:advancedEnabled', v: boolean): void
  (e: 'update:changeOpen', v: boolean): void
}>()

const disabled = computed(() => props.signed || props.readOnlyLocked)

const meta = computed(() => ATMOSPHERE_PROFILE_META[props.profileId])
const isLegacyExact = computed(() =>
  atmosphereProfileUsesExactLegacyEvaluator(props.profileId),
)
const effectiveWindModel = computed(() => meta.value.windModel)
const manualWindOverrideActive = computed(() => props.manualWindLayerCount > 0)

function bandLabel(band: string): string {
  const key = `environmentAtmosphere.band${band.charAt(0).toUpperCase()}${band.slice(1)}`
  return t(key)
}
function solarLabel(solar: string): string {
  const key = `environmentAtmosphere.solar${solar.charAt(0).toUpperCase()}${solar.slice(1)}`
  return t(key)
}
function windLabel(w: 'none' | 'simple' | 'hwm14'): string {
  const key = `environmentAtmosphere.wind${w.charAt(0).toUpperCase()}${w.slice(1)}`
  return t(key)
}

/** The read-only domain-fact summary line (Rule #103 stable representation). */
const summary = computed(() =>
  t('environmentAtmosphere.summary', {
    band: bandLabel(meta.value.latBand),
    solar: solarLabel(meta.value.solar),
    wind: manualWindOverrideActive.value
      ? t('environmentAtmosphere.windManual')
      : windLabel(effectiveWindModel.value),
  }),
)

const profiles = computed(() =>
  ATMOSPHERE_PROFILE_IDS.map((id) => ({
    id,
    meta: ATMOSPHERE_PROFILE_META[id],
    label: `${ATMOSPHERE_PROFILE_META[id].latBand === 'reference' ? `${id} · ` : ''}${t(
      `environmentAtmosphere.summary`,
      {
        band: bandLabel(ATMOSPHERE_PROFILE_META[id].latBand),
        solar: solarLabel(ATMOSPHERE_PROFILE_META[id].solar),
        wind: windLabel(atmosphereProfileDefaultWindModel(id)),
      },
    )}`,
  })),
)

function toggleChange(): void {
  if (disabled.value) return
  emit('update:changeOpen', !props.changeOpen)
}

function pickProfile(id: AtmosphereProfileId): void {
  if (disabled.value) return
  emit('update:profileId', id)
  emit('update:changeOpen', false)
}

function toggleAdvanced(): void {
  // This toggles a local read-only disclosure; it is intentionally available
  // on signed missions so provenance remains inspectable (Rule #103/#88).
  emit('update:advancedEnabled', !props.advancedEnabled)
}

const rarefiedRelevant = computed(() => meta.value.model === 'nrlmsise00')

function physicalValue(value: number | null): string {
  return value === null
    ? t('environmentAtmosphere.notApplicable')
    : String(value)
}
</script>

<template>
  <section class="space-y-3" data-testid="atmosphere-profile-row">
    <div class="text-2xs text-text-muted">
      {{ t('environmentAtmosphere.sectionLabel') }}
    </div>

    <!-- Domain-fact summary row (Rule #103 — stable across locked/fork/edit) -->
    <div
      class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-gradient-to-br from-graphite-surface/70 to-graphite-panel/85 px-4 py-3 shadow-[inset_0_1px_0_rgba(255,255,255,0.035),0_10px_24px_rgba(0,0,0,0.2)]"
    >
      <div class="min-w-0 space-y-1">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t('environmentAtmosphere.profileFactLabel') }}
        </div>
        <div
          class="font-display text-sm font-medium text-text-primary"
          data-testid="atmosphere-summary"
        >
          {{ summary }}
        </div>
        <div
          v-if="!isExplicit"
          class="text-3xs text-text-tertiary"
          data-testid="atmosphere-autoderived-note"
        >
          {{ t('environmentAtmosphere.autoDerivedNote') }}
        </div>
        <div
          v-if="isLegacyExact"
          class="text-3xs leading-relaxed text-warning/90"
          data-testid="atmosphere-legacy-exact-note"
        >
          {{ t('environmentAtmosphere.legacyExactNote') }}
        </div>
      </div>
      <button
        type="button"
        :disabled="disabled"
        data-testid="atmosphere-change-btn"
        class="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-line bg-black/20 px-3 py-1.5 text-2xs font-medium text-text-secondary transition-all hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-40 disabled:grayscale"
        :aria-expanded="changeOpen"
        @click="toggleChange"
      >
        <Settings2 :size="13" :stroke-width="1.7" aria-hidden="true" />
        <span>{{ t('environmentAtmosphere.changeAction') }}</span>
      </button>
    </div>

    <!-- Provenance disclosure (Rule #88) sits right below the fact it explains -->
    <AtmosphereProvenanceRow
      :profile-id="profileId"
      :f107="meta.f107"
      :ap="meta.ap"
      :ceiling-m="meta.altMaxM"
      :seal-prefix="meta.bundleSha256.slice(0, 8)"
      :manual-wind-layer-count="manualWindLayerCount"
    />

    <!-- Change picker (revealed on demand — NOT a disabled dropdown) -->
    <ul
      v-if="changeOpen && !disabled"
      class="space-y-1.5"
      role="radiogroup"
      :aria-label="t('environmentAtmosphere.profileFactLabel')"
      data-testid="atmosphere-picker-list"
    >
      <li v-for="p in profiles" :key="p.id">
        <button
          type="button"
          role="radio"
          :aria-checked="p.id === profileId"
          :data-testid="`atmosphere-option-${p.id}`"
          class="flex w-full items-center justify-between gap-3 rounded-md border px-3 py-2 text-start text-2xs transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
          :class="
            p.id === profileId
              ? 'border-accent/70 bg-accent/10 text-accent ring-1 ring-accent/40'
              : 'border-line bg-graphite-surface/40 text-text-secondary hover:border-accent/40 hover:text-text-primary'
          "
          @click="pickProfile(p.id)"
        >
          <span class="min-w-0 truncate">{{ p.label }}</span>
          <span
            v-if="p.meta.model === 'us_std_1976'"
            class="shrink-0 rounded border border-line px-1 font-mono text-3xs text-text-tertiary"
            >ISA</span
          >
          <span
            v-else-if="atmosphereProfileUsesExactLegacyEvaluator(p.id)"
            class="shrink-0 rounded border border-warning/45 px-1 font-mono text-3xs text-warning"
            >EXACT</span
          >
        </button>
      </li>
    </ul>

    <!-- Advanced expander (collapsed by default — D8) -->
    <div>
      <button
        type="button"
        data-testid="atmosphere-advanced-toggle"
        data-readonly-disclosure="true"
        class="inline-flex items-center gap-1.5 text-2xs font-medium text-text-tertiary transition-colors hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
        :aria-expanded="advancedEnabled"
        @click="toggleAdvanced"
      >
        <ChevronDown
          :size="13"
          :stroke-width="1.7"
          aria-hidden="true"
          class="transition-transform"
          :class="advancedEnabled ? 'rotate-180' : ''"
        />
        <span>{{ t('environmentAtmosphere.advancedToggle') }}</span>
        <span class="text-text-muted"
          >· {{ t('environmentAtmosphere.advancedHint') }}</span
        >
      </button>

      <div
        v-if="advancedEnabled"
        class="mt-3 space-y-4 rounded-lg border border-line/80 bg-black/15 px-4 py-4"
        data-testid="atmosphere-advanced-panel"
      >
        <div
          class="flex items-center gap-2 rounded-md border border-success/25 bg-success/[0.035] px-3 py-2 text-3xs text-text-tertiary"
          data-testid="atmosphere-sealed-metadata-source"
        >
          <ShieldCheck
            :size="13"
            :stroke-width="1.7"
            class="shrink-0 text-success"
            aria-hidden="true"
          />
          <span>{{
            t('environmentAtmosphere.sealedMetadataSource', { id: profileId })
          }}</span>
        </div>

        <!-- Read-only generation inputs. These values created the sealed CSV;
             changing a draft copy cannot change runtime physics. -->
        <div class="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div class="space-y-1">
            <span class="text-3xs text-text-muted">{{
              t('environmentAtmosphere.f107Label')
            }}</span>
            <output
              data-testid="atmosphere-f107"
              class="block rounded-md border border-line/70 bg-black/20 px-2 py-1 font-mono text-sm tabular-nums text-text-primary"
              >{{ physicalValue(meta.f107) }}</output
            >
          </div>
          <div class="space-y-1">
            <span class="text-3xs text-text-muted">{{
              t('environmentAtmosphere.f107aLabel')
            }}</span>
            <output
              data-testid="atmosphere-f107a"
              class="block rounded-md border border-line/70 bg-black/20 px-2 py-1 font-mono text-sm tabular-nums text-text-primary"
              >{{ physicalValue(meta.f107a) }}</output
            >
          </div>
          <div class="space-y-1">
            <span class="text-3xs text-text-muted">{{
              t('environmentAtmosphere.apLabel')
            }}</span>
            <output
              data-testid="atmosphere-ap"
              class="block rounded-md border border-line/70 bg-black/20 px-2 py-1 font-mono text-sm tabular-nums text-text-primary"
              >{{ physicalValue(meta.ap) }}</output
            >
          </div>
        </div>

        <!-- The profile's sealed wind model is a fact, not a selector. -->
        <div class="space-y-1.5">
          <div class="flex items-center gap-2">
            <span class="text-3xs text-text-muted">{{
              t('environmentAtmosphere.profileWindModelLabel')
            }}</span>
            <EstimateBadge
              v-if="effectiveWindModel === 'simple'"
              :label="'wind'"
              :truth-source="'sealed simple-wind estimate'"
            />
          </div>
          <output
            data-testid="atmosphere-profile-wind-model"
            class="block rounded-md border border-line/70 bg-black/20 px-2 py-1 font-mono text-sm text-text-primary"
            >{{ windLabel(effectiveWindModel) }}</output
          >
        </div>

        <p
          v-if="manualWindOverrideActive"
          class="rounded-md border border-accent/30 bg-accent/[0.04] px-3 py-2 text-3xs leading-relaxed text-accent"
          data-testid="atmosphere-manual-wind-override"
        >
          {{
            t('environmentAtmosphere.manualWindOverride', {
              n: manualWindLayerCount,
            })
          }}
        </p>

        <!-- Warnings (Rule #34 rarefied-flow, Rule #36 estimate provenance) -->
        <p
          v-if="effectiveWindModel === 'simple' && !manualWindOverrideActive"
          class="text-3xs leading-relaxed text-warning/90"
          data-testid="atmosphere-estimate-wind-warning"
        >
          {{ t('environmentAtmosphere.estimateWindWarning') }}
        </p>
        <p
          v-if="rarefiedRelevant"
          class="text-3xs leading-relaxed text-text-muted"
          data-testid="atmosphere-rarefied-warning"
        >
          {{ t('environmentAtmosphere.rarefiedFlowWarning') }}
        </p>
        <p
          v-if="isLegacyExact"
          class="text-3xs leading-relaxed text-warning/90"
          data-testid="atmosphere-legacy-exact-warning"
        >
          {{ t('environmentAtmosphere.legacyExactWarning') }}
        </p>
      </div>
    </div>
  </section>
</template>
