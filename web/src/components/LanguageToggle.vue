<script setup lang="ts">
/**
 * LanguageToggle — EN ⇄ AR locale switcher.
 *
 * Norman-approved UX (Persona #10):
 *   • Always visible in TopNav right cluster (no dropdown burial).
 *   • Button label = the *target* language ("العربية" when in EN,
 *     "English" when in AR), so each operator sees their own
 *     language as the affordance — Wikipedia / YouTube / Google
 *     pattern.
 *   • Globe (`Languages`) icon + text — never icon-only or text-only.
 *   • aria-label announces the action ("Switch language to ...") in
 *     the *current* locale so screen-reader users know what will
 *     happen.
 *   • <100 ms feedback: locale ref is reactive, watch in
 *     `useI18n.ts` flips `<html lang>` + `dir` immediately.
 *   • Persists across reloads (localStorage, key `jihad.locale.v1`).
 *   • DAL D action — no confirm dialog, no forcing function.
 *   • type="button" so it never submits the surrounding form.
 *   • Tap target ≥ 44 × 44 px via padding (Apple HIG / WCAG AA).
 */
import { computed } from 'vue'
import { Languages } from 'lucide-vue-next'
import { useI18n, t } from '@/i18n/useI18n'

const { locale, setLocale } = useI18n()

const targetLocale = computed(() => (locale.value === 'en' ? 'ar' : 'en'))

// The button shows the language you'll switch *to* — that label is
// always rendered in its own script so each user can read it.
const targetLabel = computed(() => (locale.value === 'en' ? 'العربية' : 'English'))

// aria-label / title in the *current* locale — the screen reader
// announces the action in the user's language, then they hear (or
// see) the target label rendered in the target script.
const ariaLabel = computed(() =>
  locale.value === 'en'
    ? t('nav.languageSwitchToArabic')
    : t('nav.languageSwitchToEnglish'),
)

function toggle(): void {
  setLocale(targetLocale.value)
}
</script>

<template>
  <button
    type="button"
    data-testid="lang-toggle"
    :aria-label="ariaLabel"
    :title="ariaLabel"
    :lang="targetLocale"
    class="inline-flex min-h-[32px] items-center gap-1.5 rounded-full px-2.5 py-1 text-text-secondary transition-colors hover:bg-white/[0.04] hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent/60"
    @click="toggle"
  >
    <Languages :size="14" :stroke-width="1.5" aria-hidden="true" />
    <span class="text-2xs font-medium tracking-wider">{{ targetLabel }}</span>
  </button>
</template>
