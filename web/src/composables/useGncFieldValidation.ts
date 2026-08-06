/**
 * useGncFieldValidation — shared numeric-field validation composable
 * (Rule #23 shared helper, H8 closure for Rule #13 + #94).
 *
 * Founded 2026-06-29 to close the H8 finding: 8 GNC cards surfaced
 * validation errors only at sign-off in GncReviewCard. This composable
 * provides per-field `aria-invalid` + inline error message so the
 * operator sees invalid values immediately (Rule #13 fail-loud at the
 * point of entry, not at the gate).
 *
 * Usage:
 *   const qValid = useGncFieldValidation(ekfQ0, { min: 0 })
 *   // template: :aria-invalid="qValid.ariaInvalid"
 *   //           :aria-errormessage="qValid.errorMessage ?? undefined"
 *   //   <p v-if="qValid.errorMessage" ...>{{ qValid.errorMessage }}</p>
 *
 * @req Rule #13 Rule #23 Rule #94
 */
import { computed, type ComputedRef } from 'vue'

import { t } from '@/i18n/useI18n'

export interface FieldValidationOptions {
  /** Minimum allowed value (inclusive). null = no lower bound. */
  min?: number | null
  /** Maximum allowed value (inclusive). null = no upper bound. */
  max?: number | null
  /** Whether the field must be strictly positive (> 0). */
  requirePositive?: boolean
  /** Custom validator returning an error message string, or null if valid. */
  custom?: (() => string | null) | null
}

export interface FieldValidationResult {
  readonly isInvalid: boolean
  readonly errorMessage: string | null
  readonly ariaInvalid: true | undefined
}

/**
 * Returns a reactive validation report for a single numeric field.
 *
 * Checks (in order): finite-ness → positive → min → max → custom.
 * The first failing check wins (deterministic — Rule #20).
 */
export function useGncFieldValidation(
  value: ComputedRef<number> | (() => number),
  options: FieldValidationOptions = {},
): ComputedRef<FieldValidationResult> {
  return computed<FieldValidationResult>(() => {
    const v = typeof value === 'function' ? value() : value.value
    const {
      min = null,
      max = null,
      requirePositive = false,
      custom = null,
    } = options

    if (!Number.isFinite(v)) {
      return {
        isInvalid: true,
        errorMessage: t('gncValidation.errNotFinite'),
        ariaInvalid: true,
      }
    }

    if (requirePositive && v <= 0) {
      return {
        isInvalid: true,
        errorMessage: t('gncValidation.errMustBePositive'),
        ariaInvalid: true,
      }
    }

    if (min !== null && v < min) {
      return {
        isInvalid: true,
        errorMessage: t('gncValidation.errBelowMin', { min }),
        ariaInvalid: true,
      }
    }

    if (max !== null && v > max) {
      return {
        isInvalid: true,
        errorMessage: t('gncValidation.errAboveMax', { max }),
        ariaInvalid: true,
      }
    }

    if (custom) {
      const msg = custom()
      if (msg) {
        return { isInvalid: true, errorMessage: msg, ariaInvalid: true }
      }
    }

    return { isInvalid: false, errorMessage: null, ariaInvalid: undefined }
  })
}
