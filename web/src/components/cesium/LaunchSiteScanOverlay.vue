<script setup lang="ts">
/**
 * `LaunchSiteScanOverlay` — decision-support HUD listing the ranked launch
 * emplacements returned by POST /api/design/launch-site-scan (Stage 2.2).
 *
 * Purely presentational: the parent owns the scan result + selection. This
 * component renders the ranked candidate list with a per-criterion breakdown
 * (slope / local relief / downrange crest clearance) and is honest that the
 * scores are a transparent, configurable engineering heuristic grounded in
 * authoritative offline SRTM terrain — not a hidden standard (Rule #36). It
 * emits `select` (operator picks an emplacement) and `close`.
 */
import { computed } from 'vue'
import { Crosshair, X, MountainSnow, ShieldCheck, TriangleAlert } from 'lucide-vue-next'
import { useI18n } from '@/i18n/useI18n'
import type {
  LaunchSiteCandidate,
  SitingCriteria,
} from '@/api/launchSiteScan'

const { t } = useI18n()

const props = withDefaults(
  defineProps<{
    candidates: LaunchSiteCandidate[]
    criteria: SitingCriteria
    evaluatedCount: number
    compliantCount: number
    excludedCount: number
    eligibleCount: number
    terrainSource: string
    exclusionSource: string
    exclusionSourceMode: string
    exclusionSourceSha256: string
    exclusionFetchedAt: string
    exclusionFeatureCount: number
    selectedIndex?: number | null
  }>(),
  {
    selectedIndex: null,
  },
)

const emit = defineEmits<{
  select: [index: number]
  close: []
}>()

function scoreClass(c: LaunchSiteCandidate): string {
  if (c.excluded) return 'text-red-300'
  if (!c.terrain_available) return 'text-slate-400'
  if (!c.compliant) return 'text-amber-300'
  if ((c.suitability ?? 0) >= 80) return 'text-emerald-300'
  return 'text-lime-300'
}

function exclusionLabel(category: string): string {
  const key = `launchSiteScan.exclusionCategories.${category}`
  const translated = t(key)
  return translated === key ? category : translated
}

function selectCandidate(candidate: LaunchSiteCandidate, index: number): void {
  if (!candidate.compliant || candidate.excluded || !candidate.terrain_available) return
  emit('select', index)
}

const hasMask = computed(() =>
  props.candidates.some((c) => c.azimuth_mask_deg !== null),
)
const exclusionHashShort = computed(() => props.exclusionSourceSha256.slice(0, 12))
</script>

<template>
  <div
    class="pointer-events-auto absolute right-2 top-2 z-20 flex max-h-[calc(100%-1rem)] w-72 flex-col overflow-hidden rounded-lg bg-slate-900/85 text-slate-100 shadow-xl ring-1 ring-emerald-400/25 backdrop-blur-sm"
    data-testid="launch-site-scan-overlay"
  >
    <!-- Header -->
    <div class="flex items-center justify-between gap-2 border-b border-white/10 px-3 py-2">
      <span class="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-widest text-emerald-300">
        <Crosshair :size="13" :stroke-width="1.75" />
        {{ t('launchSiteScan.title') }}
      </span>
      <button
        type="button"
        class="rounded p-0.5 text-slate-300 transition hover:bg-white/10 hover:text-white"
        data-testid="launch-site-scan-close"
        :aria-label="t('launchSiteScan.close')"
        @click="emit('close')"
      >
        <X :size="14" :stroke-width="2" />
      </button>
    </div>

    <!-- Summary + honesty note -->
    <div class="space-y-1 border-b border-white/10 px-3 py-2 text-[11px] text-slate-300">
      <p data-testid="launch-site-scan-summary">
        {{
          t('launchSiteScan.summary', {
            compliant: compliantCount,
            eligible: eligibleCount,
            excluded: excludedCount,
            total: evaluatedCount,
          })
        }}
      </p>
      <p class="text-[10px] leading-snug text-slate-400">
        {{
          t('launchSiteScan.criteriaNote', {
            slope: criteria.max_slope_deg,
            relief: criteria.max_relief_m,
            mask: criteria.max_mask_deg,
            footprint: criteria.footprint_radius_m,
            road: criteria.max_road_distance_m,
          })
        }}
      </p>
      <p class="flex items-start gap-1 text-[10px] leading-snug text-slate-500">
        <MountainSnow :size="11" class="mt-px shrink-0" :stroke-width="1.75" />
        <span>{{ terrainSource }}</span>
      </p>
      <p
        class="flex items-start gap-1 text-[10px] leading-snug text-slate-500"
        data-testid="launch-site-exclusion-provenance"
      >
        <ShieldCheck :size="11" class="mt-px shrink-0" :stroke-width="1.75" />
        <span>
          {{
            t('launchSiteScan.exclusionSource', {
              source: exclusionSource,
              mode: exclusionSourceMode,
              count: exclusionFeatureCount,
              fetchedAt: exclusionFetchedAt,
              hash: exclusionHashShort,
            })
          }}
        </span>
      </p>
    </div>

    <!-- Ranked candidate list -->
    <ul class="flex-1 divide-y divide-white/5 overflow-y-auto">
      <li
        v-for="(c, i) in candidates"
        :key="`${c.lat_deg},${c.lon_deg}`"
        class="px-3 py-2 transition"
        :class="[
          c.compliant && !c.excluded && c.terrain_available
            ? 'cursor-pointer hover:bg-white/5'
            : 'cursor-not-allowed opacity-80',
          selectedIndex === i
            ? 'bg-emerald-500/10 ring-1 ring-inset ring-emerald-400/40'
            : '',
        ]"
        :data-testid="`launch-site-candidate-${i}`"
        :aria-disabled="!c.compliant || c.excluded || !c.terrain_available"
        @click="selectCandidate(c, i)"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="flex items-center gap-1.5 text-xs font-semibold">
            <span class="text-slate-400">#{{ i + 1 }}</span>
            <ShieldCheck
              v-if="c.compliant && !c.excluded"
              :size="12"
              class="text-emerald-400"
              :stroke-width="2"
            />
            <TriangleAlert
              v-else
              :size="12"
              class="text-amber-400"
              :stroke-width="2"
            />
            <span :class="scoreClass(c)" class="tabular-nums">
              {{
                c.suitability === null
                  ? t('launchSiteScan.excluded')
                  : `${Math.round(c.suitability)}%`
              }}
            </span>
          </span>
          <span class="text-[10px] tabular-nums text-slate-400">
            {{ c.lat_deg.toFixed(4) }}, {{ c.lon_deg.toFixed(4) }}
          </span>
        </div>

        <div class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-slate-400">
          <span v-if="c.slope_deg !== null" class="tabular-nums">
            {{ t('launchSiteScan.slope') }}: {{ c.slope_deg.toFixed(1) }}°
          </span>
          <span v-if="c.relief_m !== null" class="tabular-nums">
            {{ t('launchSiteScan.relief') }}: {{ c.relief_m.toFixed(1) }} m
          </span>
          <span v-if="c.azimuth_mask_deg !== null" class="tabular-nums">
            {{ t('launchSiteScan.crest') }}: {{ c.azimuth_mask_deg.toFixed(1) }}°
          </span>
          <span v-if="c.elevation_m !== null" class="tabular-nums">
            {{ t('launchSiteScan.elevation') }}: {{ Math.round(c.elevation_m) }} m
          </span>
          <span
            v-if="c.nearest_road_distance_m !== null"
            class="tabular-nums"
            :class="c.road_accessible ? 'text-emerald-300' : 'text-amber-300'"
          >
            {{ t('launchSiteScan.roadDistance') }}:
            {{ Math.round(c.nearest_road_distance_m) }} m
          </span>
          <span
            v-else
            class="text-amber-300"
            data-testid="launch-site-road-missing"
          >
            {{ t('launchSiteScan.roadMissing') }}
          </span>
        </div>

        <p
          v-if="c.exclusion_categories.length"
          class="mt-1 text-[10px] font-medium leading-snug text-red-300"
          data-testid="launch-site-exclusion-categories"
        >
          {{ t('launchSiteScan.hardExcluded') }}:
          {{ c.exclusion_categories.map(exclusionLabel).join(' · ') }}
        </p>

        <p
          v-if="c.reasons.length && !c.excluded"
          class="mt-1 text-[10px] leading-snug text-amber-300/80"
        >
          {{ c.reasons.join(' · ') }}
        </p>
      </li>

      <li
        v-if="!candidates.length"
        class="px-3 py-4 text-center text-[11px] text-slate-400"
        data-testid="launch-site-scan-empty"
      >
        {{ t('launchSiteScan.empty') }}
      </li>
    </ul>

    <!-- Footer hint -->
    <div
      v-if="hasMask || candidates.length"
      class="border-t border-white/10 px-3 py-1.5 text-[10px] text-slate-400"
    >
      {{ t('launchSiteScan.selectHint') }}
    </div>
  </div>
</template>
