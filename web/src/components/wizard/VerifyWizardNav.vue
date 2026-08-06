<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { AlertTriangle, Check, ChevronDown, Circle, CircleDot, Hourglass, Info, X, Loader2 } from 'lucide-vue-next'
import { VERIFY_PAGES, type SuiteStatus, type VerifyPageMeta } from '@/types/verify'
import { useVerifyStore } from '@/stores/useVerifyStore'
import { t } from '@/i18n/useI18n'
import { suiteStatusPresentation } from '@/lib/verify-presentation'

const props = withDefaults(
  defineProps<{
    /**
     * Verify keeps its richer suite states in either presentation.
     * Vertical remains the default for backward compatibility; the
     * Stage 5 shell opts into the compact horizontal gate timeline.
     */
    orientation?: 'vertical' | 'horizontal'
  }>(),
  { orientation: 'vertical' },
)

/** Localised title — falls back to the meta literal if the catalogue is silent. */
function pageTitle(meta: VerifyPageMeta): string {
  const translated = t(meta.titleKey)
  return translated === meta.titleKey ? meta.title : translated
}

/** Localised hint — falls back to the meta literal if the catalogue is silent. */
function pageHint(meta: VerifyPageMeta): string {
  const translated = t(meta.hintKey)
  return translated === meta.hintKey ? meta.hint : translated
}

/** Compact, localised label for horizontal pills. */
function pageShortLabel(meta: VerifyPageMeta): string {
  const shortLabelKey = meta.titleKey.replace(/\.title$/u, '.shortLabel')
  const translated = t(shortLabelKey)
  return translated === shortLabelKey ? meta.shortLabel || pageTitle(meta) : translated
}

/** Preserve the long-form number/title/hint when the pill uses a short label. */
function pageTooltip(meta: VerifyPageMeta): string {
  return `${meta.number} · ${pageTitle(meta)} — ${pageHint(meta)}`
}

const router = useRouter()
const route = useRoute()
const verify = useVerifyStore()

const currentSlug = computed(() => (route.meta?.wizardSlug as string | undefined) ?? '')

function pageStatus(meta: VerifyPageMeta): SuiteStatus | null {
  if (meta.slug === 'fleet') {
    const fleet = verify.draft.fleetAcceptance.status
    if (fleet === 'not_run') return 'idle'
    if (fleet === 'queued') return 'running'
    return fleet
  }
  if (!meta.suiteId) return null
  return verify.draft.suites[meta.suiteId].status
}

const STATUS_ICONS = {
  check: Check,
  x: X,
  loader: Loader2,
  info: Info,
  alert: AlertTriangle,
  hourglass: Hourglass,
}
const STATUS_TONES = {
  success: 'text-success',
  danger: 'text-danger',
  accent: 'text-accent',
  warning: 'text-warning',
  muted: 'text-text-muted',
}

function navStatus(meta: VerifyPageMeta) {
  const status = pageStatus(meta)
  if (status == null) return null
  const presentation = suiteStatusPresentation(status)
  return {
    Icon: STATUS_ICONS[presentation.icon],
    cls: `${STATUS_TONES[presentation.tone]}${presentation.spinning ? ' animate-spin' : ''}`,
    label: presentation.label,
  }
}

function isAccessible(_meta: VerifyPageMeta): boolean {
  // Browsing is always available; authority remains fail-closed elsewhere.
  return true
}

function go(meta: VerifyPageMeta) {
  void router.push({ name: meta.routeName })
}
</script>

<template>
  <template v-if="props.orientation === 'horizontal'">
    <div class="relative min-w-0 max-w-full">
      <ol
        class="verify-nav-strip flex max-w-full flex-nowrap items-stretch gap-2 overflow-x-auto py-1"
        :aria-label="t('stage5.navAriaLabel')"
        aria-orientation="horizontal"
        data-testid="verify-horizontal-nav"
      >
      <li v-for="meta in VERIFY_PAGES" :key="meta.slug" class="shrink-0">
        <button
          class="verify-nav-pill group relative flex items-center gap-2 whitespace-nowrap rounded-md border px-3 py-2 text-start transition-colors"
          :class="[
            currentSlug === meta.slug
              ? 'border-accent/55 bg-accent/[0.09] text-text-primary'
              : isAccessible(meta)
                ? 'border-line/35 bg-graphite-deeper/35 text-text-secondary hover:border-line hover:bg-graphite-surface/55'
                : 'cursor-not-allowed border-transparent opacity-50',
          ]"
          :disabled="!isAccessible(meta)"
          :data-page-slug="meta.slug"
          :data-state="currentSlug === meta.slug ? 'active' : 'inactive'"
          :data-status="pageStatus(meta) ?? 'idle'"
          :aria-current="currentSlug === meta.slug ? 'page' : undefined"
          :title="pageTooltip(meta)"
          @click="go(meta)"
        >
          <span
            class="verify-nav-status flex h-5 w-5 shrink-0 items-center justify-center rounded border border-line/60 bg-graphite-panel/80"
          >
            <component
              :is="navStatus(meta)?.Icon"
              v-if="navStatus(meta) && pageStatus(meta) !== 'idle'"
              :size="13"
              :stroke-width="2"
              :class="navStatus(meta)?.cls"
              :aria-label="navStatus(meta)?.label"
            />
            <CircleDot v-else-if="currentSlug === meta.slug" :size="14" :stroke-width="1.8" class="text-accent" />
            <Circle v-else :size="14" :stroke-width="1.4" class="text-text-muted" />
          </span>

          <span
            class="verify-nav-number font-mono text-2xs tabular-nums"
            :class="currentSlug === meta.slug ? 'text-accent' : 'text-text-muted'"
          >
            {{ meta.number }}
          </span>
          <span
            class="verify-nav-label max-w-28 truncate font-display text-sm font-medium"
            :class="currentSlug === meta.slug ? 'text-text-primary' : 'text-text-secondary'"
          >
            {{ pageShortLabel(meta) }}
          </span>
        </button>
      </li>
      </ol>

      <span
        class="pointer-events-none absolute inset-y-1 end-0 w-10 bg-gradient-to-l from-graphite-deeper via-graphite-deeper/80 to-transparent rtl:bg-gradient-to-r xl:hidden"
        aria-hidden="true"
        data-testid="verify-nav-overflow-cue"
      />
    </div>

    <div
      class="mt-2 border-s-2 border-warning/35 bg-warning/[0.025] text-2xs leading-snug text-text-secondary"
      data-testid="navigation-authority-explainer"
      data-orientation="horizontal"
    >
      <details class="group sm:hidden">
        <summary class="flex cursor-pointer list-none items-center gap-2 px-3 py-1.5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-warning/60">
          <AlertTriangle :size="12" class="shrink-0 text-warning" />
          <span class="min-w-0 flex-1 truncate">{{ t('stage5.navigationAuthorityShort') }}</span>
          <ChevronDown
            :size="12"
            class="ms-auto shrink-0 text-text-muted transition-transform group-open:rotate-180"
            aria-hidden="true"
          />
        </summary>
        <p class="border-t border-warning/15 px-3 py-2 text-text-muted">
          {{ t('stage5.navigationAuthority') }}
        </p>
      </details>

      <p class="hidden items-start gap-2 px-3 py-1.5 sm:flex">
        <AlertTriangle :size="12" class="mt-0.5 shrink-0 text-warning" />
        <span>{{ t('stage5.navigationAuthority') }}</span>
      </p>
    </div>
  </template>

  <template v-else>
    <ol class="space-y-1.5" :aria-label="t('stage5.navAriaLabel')">
      <li v-for="meta in VERIFY_PAGES" :key="meta.slug">
        <button
          class="group relative flex w-full items-start gap-3 rounded-md px-3 py-2.5 text-start transition-colors"
          :class="[
            currentSlug === meta.slug
              ? 'bg-graphite-surface ring-1 ring-accent/30'
              : isAccessible(meta)
                ? 'hover:bg-graphite-surface/60'
                : 'cursor-not-allowed opacity-50',
          ]"
          :disabled="!isAccessible(meta)"
          :aria-current="currentSlug === meta.slug ? 'page' : undefined"
          :data-page-slug="meta.slug"
          :data-state="currentSlug === meta.slug ? 'active' : 'inactive'"
          :data-status="pageStatus(meta) ?? 'idle'"
          @click="go(meta)"
        >
          <span class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
            <component
              :is="navStatus(meta)?.Icon"
              v-if="navStatus(meta) && pageStatus(meta) !== 'idle'"
              :size="13"
              :stroke-width="2"
              :class="navStatus(meta)?.cls"
              :aria-label="navStatus(meta)?.label"
            />
            <CircleDot v-else-if="currentSlug === meta.slug" :size="14" :stroke-width="1.8" class="text-accent" />
            <Circle v-else :size="14" :stroke-width="1.4" class="text-text-muted" />
          </span>
          <div class="min-w-0 flex-1">
            <div class="flex items-baseline gap-2">
              <span class="text-2xs tabular-nums text-text-muted">
                {{ meta.number }}
              </span>
              <span
                class="truncate font-display text-sm font-medium"
                :class="currentSlug === meta.slug ? 'text-text-primary' : 'text-text-secondary'"
              >
                {{ pageTitle(meta) }}
              </span>
            </div>
            <div class="mt-0.5 line-clamp-1 text-2xs font-light text-text-muted">
              {{ pageHint(meta) }}
            </div>
          </div>
        </button>
      </li>
    </ol>

    <p
      class="mt-4 rounded-md border border-warning/25 bg-warning/[0.04] p-3 text-2xs leading-relaxed text-text-secondary"
      data-testid="navigation-authority-explainer"
      data-orientation="vertical"
    >
      <AlertTriangle :size="12" class="me-1 inline text-warning" />
      {{ t('stage5.navigationAuthority') }}
    </p>
  </template>
</template>

<style scoped>
.verify-nav-strip,
.verify-nav-pill,
.verify-nav-number,
.verify-nav-label {
  letter-spacing: 0;
}

.verify-nav-strip {
  scrollbar-width: thin;
}

.verify-nav-pill {
  min-height: 2.75rem;
  min-width: 8.35rem;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.035),
    0 8px 18px rgba(0, 0, 0, 0.14);
}

.verify-nav-pill::after {
  position: absolute;
  inset-inline: 0.75rem;
  bottom: -1px;
  height: 1px;
  content: '';
  background: var(--color-accent);
  opacity: 0;
  transition: opacity var(--motion-fast) var(--ease-aerospace);
}

.verify-nav-pill[data-state='active']::after {
  opacity: 1;
}

.verify-nav-pill[data-state='active'] .verify-nav-status {
  border-color: color-mix(in srgb, var(--color-accent) 62%, transparent);
  background: color-mix(in srgb, var(--color-accent) 12%, transparent);
}

@media (max-width: 640px) {
  .verify-nav-pill {
    min-width: 7.25rem;
  }
}
</style>
