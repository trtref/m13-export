/**
 * R3.2 — `useRocketWizard` composable.
 *
 * Drives the 3-step rocket designer:
 *
 *   1. Pick a template (`templates` reactive list).
 *   2. Edit overrides (deep-merged on the server via `from_template`).
 *   3. Save / export the validated spec.
 *
 * Live-validation: every change to `overrides` triggers a debounced
 * re-validation against the backend. The result feeds back into
 * `lastResponse` so the form can render per-field error tone classes.
 *
 * Backend-First: the composable never inspects the spec to decide what's
 * valid — it forwards every override to the server and renders whatever
 * comes back.
 */
import { computed, onUnmounted, ref, watch, type Ref } from 'vue'

import {
  fetchTemplates,
  rocketFromTemplate,
  type TemplateInfo,
  type ValidationError,
  type ValidationResponse,
} from '../api/rocketsV2'
import { groupErrorsByTopLevel } from '../api/rocketsV2'

export interface UseRocketWizardOptions {
  /** Debounce window for re-validation, ms. Default 250 ms. */
  debounceMs?: number
  /** If true (default), call `loadTemplates()` immediately on first use. */
  autoLoad?: boolean
}

export interface UseRocketWizard {
  // ---- Catalog -----------------------------------------------------------
  templates: Ref<TemplateInfo[]>
  templatesError: Ref<string | null>
  isLoadingTemplates: Ref<boolean>
  loadTemplates: () => Promise<void>

  // ---- Selection + overrides --------------------------------------------
  selectedTemplate: Ref<TemplateInfo | null>
  overrides: Ref<Record<string, unknown>>
  setOverride: (path: string, value: unknown) => void

  // ---- Live response ----------------------------------------------------
  lastResponse: Ref<ValidationResponse | null>
  isValidating: Ref<boolean>
  validationError: Ref<string | null>
  errorsByTopLevel: Ref<Record<string, ValidationError[]>>

  // ---- Derived ----------------------------------------------------------
  spec: Ref<Record<string, unknown> | null>
  isValid: Ref<boolean>

  // ---- Actions ----------------------------------------------------------
  pickTemplate: (info: TemplateInfo) => Promise<void>
  refresh: () => Promise<void>
  reset: () => void
}

export function useRocketWizard(
  options: UseRocketWizardOptions = {},
): UseRocketWizard {
  const { debounceMs = 250, autoLoad = true } = options

  const templates = ref<TemplateInfo[]>([])
  const templatesError = ref<string | null>(null)
  const isLoadingTemplates = ref(false)

  const selectedTemplate = ref<TemplateInfo | null>(null)
  const overrides = ref<Record<string, unknown>>({})

  const lastResponse = ref<ValidationResponse | null>(null)
  const isValidating = ref(false)
  const validationError = ref<string | null>(null)

  const errorsByTopLevel = computed(() =>
    groupErrorsByTopLevel(lastResponse.value?.errors ?? []),
  )

  const spec = computed(() => lastResponse.value?.spec ?? null)
  const isValid = computed(() => lastResponse.value?.valid ?? false)

  // ---------- Catalog --------------------------------------------------

  async function loadTemplates(): Promise<void> {
    isLoadingTemplates.value = true
    templatesError.value = null
    try {
      const res = await fetchTemplates()
      templates.value = res.templates
    } catch (err) {
      templatesError.value = (err as Error).message ?? 'failed to load templates'
    } finally {
      isLoadingTemplates.value = false
    }
  }

  // ---------- Validation -----------------------------------------------

  let debounceTimer: ReturnType<typeof setTimeout> | null = null

  async function _runValidation(): Promise<void> {
    if (selectedTemplate.value === null) {
      lastResponse.value = null
      return
    }
    isValidating.value = true
    try {
      const res = await rocketFromTemplate({
        template: selectedTemplate.value.template_id,
        overrides: overrides.value,
      })
      lastResponse.value = res
      validationError.value = null
    } catch (err) {
      validationError.value = (err as Error).message ?? 'validation failed'
    } finally {
      isValidating.value = false
    }
  }

  function _scheduleValidate(): void {
    if (debounceTimer !== null) clearTimeout(debounceTimer)
    debounceTimer = setTimeout(() => {
      void _runValidation()
      debounceTimer = null
    }, debounceMs)
  }

  /** Forced re-validation (skips the debounce). */
  async function refresh(): Promise<void> {
    if (debounceTimer !== null) clearTimeout(debounceTimer)
    debounceTimer = null
    await _runValidation()
  }

  // Watch overrides + selected template; re-validate on either change.
  watch(
    [overrides, selectedTemplate],
    () => _scheduleValidate(),
    { deep: true },
  )

  // ---------- Selection helpers ---------------------------------------

  async function pickTemplate(info: TemplateInfo): Promise<void> {
    selectedTemplate.value = info
    overrides.value = {}
    await refresh()
  }

  function setOverride(path: string, value: unknown): void {
    // Walk the path and write the value into a copy of overrides so
    // Vue's deep-watch picks up the change.
    const parts = path.split(/\.|\[|\]/).filter(Boolean)
    if (parts.length === 0) return
    const draft: Record<string, unknown> = JSON.parse(
      JSON.stringify(overrides.value),
    )
    let cur: Record<string, unknown> = draft
    for (let i = 0; i < parts.length - 1; i++) {
      const key = parts[i]
      const nextIsIndex = /^\d+$/.test(parts[i + 1])
      if (cur[key] === undefined || cur[key] === null) {
        cur[key] = nextIsIndex ? [] : {}
      }
      cur = cur[key] as Record<string, unknown>
    }
    cur[parts[parts.length - 1]] = value
    overrides.value = draft
  }

  function reset(): void {
    selectedTemplate.value = null
    overrides.value = {}
    lastResponse.value = null
  }

  if (autoLoad) void loadTemplates()
  onUnmounted(() => {
    if (debounceTimer !== null) clearTimeout(debounceTimer)
  })

  return {
    templates,
    templatesError,
    isLoadingTemplates,
    loadTemplates,
    selectedTemplate,
    overrides,
    setOverride,
    lastResponse,
    isValidating,
    validationError,
    errorsByTopLevel,
    spec,
    isValid,
    pickTemplate,
    refresh,
    reset,
  }
}
