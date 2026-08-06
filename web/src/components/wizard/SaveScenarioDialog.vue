<script setup lang="ts">
/**
 * Sandbox Mode — Save Scenario modal (J-R7.34.8, Wave B).
 *
 * Lightweight controlled-modal that prompts the operator for a name +
 * notes, then forwards the current Stage 1/2/3 drafts through
 * `useScenarioStore.save()`.
 *
 * Lifecycle contract:
 *
 *   * Controlled by the parent via the `open` prop. The dialog never
 *     toggles its own visibility — it only emits `close` (cancel /
 *     backdrop) or `saved` (success). This keeps the trigger button
 *     in the parent so multiple entry points (wizard header, library
 *     CTA) can share one dialog instance.
 *   * Form state resets every time `open` transitions to `true` so a
 *     stale previous-submission name does not leak across sessions.
 *
 * Accessibility:
 *
 *   * `role="dialog" aria-modal="true"` on the container.
 *   * `aria-labelledby` points at the H2 title.
 *   * Submit happens on form submit (Enter key works without mouse).
 *   * Close button + Cancel button + Escape key all dismiss; the
 *     backdrop click is intentionally NOT a dismiss path to avoid
 *     accidental form data loss.
 *
 * Rule compliance:
 *
 *   * Rule #22 — single concern, < 150 LOC, no nested-if forests.
 *   * Rule #23 — reused by `ScenarioLibraryView.vue` and the wizard
 *     header (`VehicleWizardLayout.vue`). One dialog, two callers.
 *   * Rule #13 — validation errors + server rejections both surface
 *     inline; no silent close on failure.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #22 Rule #23
 */
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { X } from 'lucide-vue-next'

import { useScenarioStore } from '@/stores/useScenarioStore'
// J-R7.31.16 — invisible-char hash-poisoning prevention. Same allow-
// list as Page 1.0 vehicle name input. Without this, two scenarios
// named "My Test" — one typed, one pasted from a PDF — would land in
// the library as two distinct records (different audit hashes) even
// though they look identical. Shared helper lives in `@/lib`; one
// edit there propagates to every consumer (Rule #23).
import { sanitizeName } from '@/lib/sanitizeName'
import { t } from '@/i18n/useI18n'

interface Props {
  /** Parent-controlled visibility flag. */
  open: boolean
  /**
   * J-CAT-SAVE (2026-06-21) — optional default name seeded into the
   * input when the dialog opens. Lets contextual triggers (e.g. Page
   * 1.5's "Save edited grid as scenario" entry point) prefill a
   * meaningful name like `Qabthah1 — aero_coeffs.csv.edited` so the
   * operator does not have to type one from scratch. Empty / undefined
   * preserves the legacy behaviour (blank input on open).
   */
  defaultName?: string
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** Cancelled / dismissed without saving. */
  close: []
  /** Successfully saved — payload is the new scenario id. */
  saved: [id: string]
}>()

const store = useScenarioStore()

// ── Form state ────────────────────────────────────────────────────
const name = ref('')
const notes = ref('')
const validationError = ref<string | null>(null)

/** Field constraints — kept in sync with the Pydantic max_length on
 *  `ScenarioCreate.name` and `ScenarioCreate.notes`. */
const NAME_MAX_LENGTH = 128
const NOTES_MAX_LENGTH = 2048

/**
 * Reset form state every time the dialog opens. We deliberately keep
 * the previous values intact while the dialog is *closed* so a parent
 * that re-toggles the prop within the same tick (e.g. a toast pulse)
 * does not flicker the inputs.
 */
watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      // J-CAT-SAVE — honour the optional defaultName so contextual
      // triggers (e.g. "Save edited grid as scenario") seed the input
      // with a meaningful proposal the operator can edit or accept.
      // Clamped to NAME_MAX_LENGTH so a runaway upstream name (e.g. a
      // very long filename) cannot bypass the Pydantic max_length on
      // the server side. Empty defaultName preserves legacy blank.
      const seeded = (props.defaultName ?? '').slice(0, NAME_MAX_LENGTH)
      name.value = seeded
      notes.value = ''
      validationError.value = null
    }
  },
  // immediate: true so a parent that mounts the dialog with `open=true`
  // (e.g. tests, or a route-driven deep-link to the save flow) gets
  // the defaultName seeded on first render — without this, the form
  // renders blank until the next open→close→open cycle. The `isOpen`
  // guard inside the callback keeps the legacy mount-closed path free
  // of any side effects.
  { immediate: true },
)

// ── Escape-to-close ───────────────────────────────────────────────
//
// Bind at the document level so the listener works no matter where
// focus currently sits (input, button, body). The cleanup hook drops
// the listener on unmount so a closed-then-discarded dialog does not
// leak event listeners across hot-reloads.
function onDocKey(e: KeyboardEvent): void {
  if (props.open && e.key === 'Escape') {
    e.preventDefault()
    emit('close')
  }
}

onMounted(() => {
  document.addEventListener('keydown', onDocKey)
})
onUnmounted(() => {
  document.removeEventListener('keydown', onDocKey)
})

// ── Submit handler ────────────────────────────────────────────────
async function submit(): Promise<void> {
  // J-R7.31.16 — sanitize BEFORE trim so a paste like
  // "My\u2028Scenario" (PDF-copied) does not bypass the validator
  // when only the visible portion is empty (`\u2028` would otherwise
  // count as a "non-empty" character but render as nothing). Order:
  // sanitize (invisible → space) → trim (collapse edge whitespace).
  const trimmed = sanitizeName(name.value).trim()
  if (trimmed.length === 0) {
    validationError.value = t('saveScenario.nameRequired')
    return
  }
  validationError.value = null
  try {
    const saved = await store.save(trimmed, notes.value.trim())
    emit('saved', saved.id)
  } catch (err) {
    // Surface server-side errors inline. The store already populated
    // `store.error` but this dialog keeps the message local so a
    // dismissed dialog does not leave a stale banner upstream.
    validationError.value =
      err instanceof Error ? err.message : String(err) || 'Save failed'
  }
}
</script>

<template>
  <Transition
    enter-active-class="transition duration-150 ease-out"
    enter-from-class="opacity-0"
    leave-active-class="transition duration-100 ease-in"
    leave-to-class="opacity-0"
  >
    <div
      v-if="props.open"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="save-scenario-title"
      data-testid="save-scenario-dialog"
    >
      <form
        class="w-full max-w-md overflow-hidden rounded-lg border border-line bg-graphite-surface shadow-elevated"
        data-testid="save-scenario-form"
        @submit.prevent="submit"
      >
        <header class="flex items-center justify-between border-b border-line px-4 py-3">
          <h2 id="save-scenario-title" class="font-display text-sm font-medium text-text-primary">
            {{ t('saveScenario.title') }}
          </h2>
          <button
            type="button"
            class="rounded p-1 text-text-muted transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :aria-label="t('common.close')"
            data-testid="save-scenario-close"
            @click="emit('close')"
          >
            <X :size="16" :stroke-width="1.5" />
          </button>
        </header>

        <div class="space-y-3 px-4 py-3">
          <label class="block text-2xs text-text-secondary">
            <span class="mb-1 block font-medium text-text-muted">{{ t('saveScenario.nameLabel') }} <span class="text-warning">*</span></span>
            <input
              v-model="name"
              type="text"
              required
              :maxlength="NAME_MAX_LENGTH"
              autofocus
              data-testid="save-scenario-name"
              class="w-full rounded border border-line bg-graphite-deeper px-2 py-1.5 text-sm text-text-primary focus:border-accent focus:outline-none"
              :placeholder="t('saveScenario.namePlaceholder')"
            />
          </label>

          <label class="block text-2xs text-text-secondary">
            <span class="mb-1 block font-medium text-text-muted">{{ t('saveScenario.notesLabel') }}</span>
            <textarea
              v-model="notes"
              rows="3"
              :maxlength="NOTES_MAX_LENGTH"
              data-testid="save-scenario-notes"
              class="w-full rounded border border-line bg-graphite-deeper px-2 py-1.5 text-sm text-text-primary focus:border-accent focus:outline-none"
              :placeholder="t('saveScenario.notesPlaceholder')"
            />
          </label>

          <div
            v-if="validationError"
            class="rounded border border-danger/40 bg-danger/10 px-2 py-1.5 text-2xs text-danger"
            data-testid="save-scenario-error"
            role="alert"
          >
            {{ validationError }}
          </div>
        </div>

        <footer class="flex items-center justify-end gap-2 border-t border-line px-4 py-3">
          <button
            type="button"
            class="rounded border border-line bg-graphite-deeper px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary"
            data-testid="save-scenario-cancel"
            @click="emit('close')"
          >
            {{ t('common.cancel') }}
          </button>
          <button
            type="submit"
            :disabled="store.saving"
            class="rounded border border-accent bg-accent/10 px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/20 disabled:cursor-not-allowed disabled:opacity-50"
            data-testid="save-scenario-submit"
          >
            {{ store.saving ? t('saveScenario.saving') : t('saveScenario.save') }}
          </button>
        </footer>
      </form>
    </div>
  </Transition>
</template>
