/**
 * Minimal i18n — no external dependency.
 *
 * Why no `vue-i18n`? At this stage we only need:
 *   • a typed `t(key)` helper for the operator-facing strings
 *   • a global locale that persists across reloads
 *   • a deterministic fallback chain (locale → en → raw key)
 *
 * Once the catalogues outgrow a single file (or we need pluralisation
 * / number formatting beyond what `Intl` already gives us), we swap
 * this for `vue-i18n` and the call sites stay identical.
 */
import { computed, ref, watch } from 'vue'
import { MESSAGES, type Locale, type Messages } from './messages'

const STORAGE_KEY = 'jihad.locale.v1'

function loadLocale(): Locale {
  if (typeof window === 'undefined') return 'en'
  const v = window.localStorage.getItem(STORAGE_KEY)
  return v === 'ar' ? 'ar' : 'en'
}

// Module-scope state so every component sees the same locale without
// having to install Pinia's reactivity machinery for one ref.
const locale = ref<Locale>(loadLocale())

watch(locale, (l) => {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(STORAGE_KEY, l)
  window.document.documentElement.setAttribute('lang', l)
  // Right-to-left layout for Arabic. The Tailwind classes already use
  // logical properties (start/end where it matters) so flipping `dir`
  // gives most of the layout for free.
  window.document.documentElement.setAttribute('dir', l === 'ar' ? 'rtl' : 'ltr')
}, { immediate: true })

function lookup(catalogue: Messages, parts: string[]): string | undefined {
  let cur: string | Messages = catalogue
  for (const p of parts) {
    if (typeof cur !== 'object' || cur === null) return undefined
    cur = (cur as Messages)[p]
    if (cur === undefined) return undefined
  }
  return typeof cur === 'string' ? cur : undefined
}

/**
 * `t('gcs.live.phase')` — returns the translated string, falling back
 * through `locale → en → raw key`.
 *
 * Interpolation: pass `params` to substitute `{name}`-style placeholders
 * — e.g. `t('pipelineStrip.counter', { done: 3, total: 8 })` against the
 * catalogue entry `'{done} / {total} approved'`. Unknown placeholders
 * stay verbatim so missing context renders visibly instead of silently
 * dropping the operator's value.
 *
 * Pure function — re-evaluating it when `locale.value` changes inside a
 * Vue reactive context (computed / watchEffect / template binding) is
 * what makes the UI flip when the toggle fires.
 */
export function t(key: string, params?: Record<string, string | number>): string {
  const parts = key.split('.')
  const hit = lookup(MESSAGES[locale.value], parts) ?? lookup(MESSAGES.en, parts)
  let out = hit ?? key
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      out = out.split(`{${k}}`).join(String(v))
    }
  }
  return out
}

export function useI18n() {
  return {
    locale: computed({
      get: () => locale.value,
      set: (v: Locale) => { locale.value = v },
    }),
    setLocale(v: Locale) { locale.value = v },
    /** Direction hint for template bindings (`:dir="dir"` on inputs). */
    dir: computed(() => (locale.value === 'ar' ? 'rtl' : 'ltr')),
    /** `true` when the active locale is RTL — gates ms/me logical helpers. */
    isRtl: computed(() => locale.value === 'ar'),
    t,
  }
}

/** Reactive locale ref — for places where `useI18n()` ergonomics don't fit
 * (e.g. plain `computed(() => t('x'))` outside setup; the ref subscription
 * keeps the computed alive across locale flips). */
export function useLocale() {
  return computed(() => locale.value)
}

export type { Locale }
