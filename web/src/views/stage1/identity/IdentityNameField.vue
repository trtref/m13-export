<script setup lang="ts">
/**
 * Stage 1.0 Identity — Vehicle name input.
 *
 * Extracted from `Page10Entry.vue` in J-R7.31.20 (Rule #22 maintainability
 * split — the host page was 700 LOC; the audit recommended a 3-section
 * extraction). Single concern: capture the operator-typed name + flow it
 * through the shared invisible-Unicode sanitiser (Rule #23 — same helper
 * `SaveScenarioDialog` + every future text-input page consumes).
 *
 * Self-contained surface:
 *   * Reads the live name from `useVehicleStore().draft.name` so the
 *     sibling identity controls see the same draft state via a single
 *     Pinia store instance (singleton per pinia instance).
 *   * Honours the wizard-wide `wizardSigned` injection so a signed
 *     draft locks the input synchronously (Rule #13 fail-loud — every
 *     mutator early-returns when the host page provides the inject).
 *
 * @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #22 + Rule #23
 */
import { computed, inject, type Ref } from 'vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { t } from '@/i18n/useI18n'
// J-R7.31.16 — shared invisible-char sanitiser. Extracted from this
// page so SaveScenarioDialog (and future text-input pages) share the
// same protection without copy-pasting the regex (Rule #23). Adding a
// new invisible code point = one edit in @/lib/sanitizeName.ts.
import { sanitizeName } from '@/lib/sanitizeName'

const vehicle = useVehicleStore()
const isSigned = inject<Ref<boolean>>('wizardSigned', computed(() => false))

function setName(value: string) {
  if (isSigned.value) return
  // Strip whitespace control chars + invisible Unicode that can poison
  // the SHA-256 signed-draft hash (Page 1.9 sign-off).
  //
  // History:
  //   * Bug #1 closure (2026-05-23) — added the bidi family
  //     (LRM / RLM / LRE / RLE / PDF / LRO / RLO) which copy-paste
  //     from Arabic-mixed sources (WhatsApp, Telegram, Word) silently
  //     inserts. Two visually identical names would otherwise hash to
  //     different values, breaking the audit chain + library lookups.
  //   * J-R7.31.16 (2026-05-24) — extracted into `@/lib/sanitizeName`
  //     so SaveScenarioDialog + future text-input pages reuse the
  //     same allow-list (Rule #23). Same audit added 4 more invisible
  //     categories: U+2028/U+2029 (PDF + Word LINE/PARAGRAPH SEP),
  //     U+2060 (Notion + Slack WORD JOINER), U+180E (rare MONGOLIAN
  //     VOWEL SEP). The canonical list + behavioural tests live in
  //     `@/lib/__tests__/sanitizeName.spec.ts`.
  //   * J-R7.31.20 (2026-05-24) — extracted to this sub-component
  //     during the Rule #22 maintainability split. The function body
  //     + comment block move VERBATIM so future readers see the
  //     same history grep-able in one place.
  //
  // @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #15 + Rule #23
  vehicle.update({ name: sanitizeName(value) })
}
</script>

<template>
  <!--
    Visual hierarchy fix (J-FIX-NAME-FIELD-HIERARCHY, 2026-06-08, Rule #94)
    ───────────────────────────────────────────────────────────────────────
    Pre-fix the input was a floating bottom-line `border-b` with a giant
    `text-2xl font-light` value over a `max-w-md` container, so the
    underline read ~448px wide with a 44px-tall, 300-weight value sitting
    in a 11px uppercase label's headspace. Three Rule #94 problems:
      (1) no visual containment — the input "floated"; the operator
          could not see where the editable region ended.
      (2) hierarchy clash — 4× size ratio between label and value made
          the label look like a caption for the wrong thing.
      (3) underline weakness — a 1px line under a thin 300-weight value
          read as decorative, not as an interactive surface.

    Post-fix the input is a proper bordered field on `bg-graphite-surface`
    with `rounded-md` (Linear's 8px standard, tailwind.config.ts §borderRadius).
    The value drops from `text-2xl font-light` (44px / 300) to
    `text-lg font-medium` (24px / 510) so it's still primary text but
    no longer competes with the page title "Identity" (which is the
    real H1 of the page via WizardPageHeader). The focus state adds an
    `accent` ring + lift to `bg-graphite-elevated` so the affordance is
    explicit (Rule #88 — inline disclosure that THIS is the editable
    surface, not a label-on-air).

    Spacing tightens from `space-y-3` (12px) to `space-y-1.5` (6px) so
    the label/input pair reads as ONE unit rather than three stacked
    independent elements. The hint stays at the bottom with regular
    margin from the input box.

    The field now uses the full parent width so it aligns with the
    broad-class grid instead of stopping at a narrower max-width.
  -->
  <section class="space-y-1.5">
    <label class="text-3xs font-medium uppercase tracking-wide text-text-secondary" for="vehicle-name">{{ t('identity.nameLabel') }}</label>

      <input
        id="vehicle-name"
        :value="vehicle.draft.name"
        type="text"
        maxlength="64"
        :placeholder="t('identity.namePlaceholder')"
        autocomplete="off"
        spellcheck="false"
        :disabled="isSigned"
        class="w-full rounded-md border border-line bg-graphite-surface px-3.5 py-2.5 font-display text-lg font-medium tracking-tight text-text-primary placeholder:text-text-muted/60 transition-colors duration-150 hover:border-line-strong focus:border-accent focus:bg-graphite-elevated focus:outline-none focus:ring-2 focus:ring-accent/20 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
        @input="setName(($event.target as HTMLInputElement).value)"
      />

    <!--
      Contrast lift (J-FIX-IDENTITY-HINT-CONTRAST, 2026-06-08, Rule #94
      condition #3 + WCAG AA). Pre-fix the field hint sat on `text-text-
      muted` (#62666d) over the page-panel background (~#0f1011) for
      ~2.9:1 contrast — below the AA 4.5:1 floor for body text. Founding
      observation: «بعض النصوص الثانوية خافتة أكثر من اللازم على الخلفية
      السوداء، خصوصاً الشروحات الصغيرة تحت الحقول». Lifted to `text-
      text-secondary` (#c2c9d8, comfortably above AA) — same tier the
      sibling `IdentityFamilyPicker` family-card descriptions use after this
      contrast pass (Rule #23 — one visual vocabulary for every hint).
    -->
    <p class="pt-1 text-2xs text-text-secondary">
      {{ t('identity.nameHint') }}
    </p>
  </section>
</template>
