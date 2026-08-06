<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Check, Circle, CircleDot, Loader2, X } from 'lucide-vue-next'
import { VALIDATE_PAGES, type ValidatePageMeta } from '@/types/validate'
import { useValidateStore } from '@/stores/useValidateStore'
import { t } from '@/i18n/useI18n'

/** Localised title — falls back to the meta literal. */
function pageTitle(meta: ValidatePageMeta): string {
  const key = `stage7.pages.${meta.slug}.title`
  const tr = t(key)
  return tr === key ? meta.title : tr
}

/** Localised hint — falls back to the meta literal. */
function pageHint(meta: ValidatePageMeta): string {
  const key = `stage7.pages.${meta.slug}.hint`
  const tr = t(key)
  return tr === key ? meta.hint : tr
}

const router = useRouter()
const route = useRoute()
const validate = useValidateStore()

const currentSlug = computed(() => (route.meta?.wizardSlug as string | undefined) ?? '')

function suiteStatus(meta: ValidatePageMeta) {
  if (!meta.suiteId) return null
  return validate.draft.suites[meta.suiteId].status
}

function isCompleted(meta: ValidatePageMeta) {
  return meta.suiteId ? validate.draft.suites[meta.suiteId].status === 'pass' : false
}
</script>

<template>
  <ol class="space-y-1.5" :aria-label="t('stage7.navAriaLabel')">
    <li v-for="meta in VALIDATE_PAGES" :key="meta.slug">
      <button
        class="group relative flex w-full items-start gap-3 rounded-md px-3 py-2.5 text-start transition-colors hover:bg-graphite-surface/60"
        :class="
          currentSlug === meta.slug ? 'bg-graphite-surface ring-1 ring-accent/30' : ''
        "
        @click="router.push({ name: meta.routeName })"
      >
        <span class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
          <Loader2
            v-if="suiteStatus(meta) === 'running'"
            :size="13"
            :stroke-width="1.6"
            class="animate-spin text-accent"
          />
          <Check
            v-else-if="isCompleted(meta)"
            :size="14"
            :stroke-width="2"
            class="text-success"
          />
          <X
            v-else-if="suiteStatus(meta) === 'fail'"
            :size="13"
            :stroke-width="2"
            class="text-danger"
          />
          <CircleDot
            v-else-if="currentSlug === meta.slug"
            :size="14"
            :stroke-width="1.8"
            class="text-accent"
          />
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
</template>
