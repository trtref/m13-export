<script setup lang="ts">
/**
 * Controller-pane "preview-only" notice (Page 3.4).
 *
 * The four advanced-controller tuning panes (LQR / MPC / SMC / INDI) all
 * exercise the live `POST /api/controls/preview/<id>` endpoint to render
 * the closed-loop pole map / predicted rollout / sliding surface / SVD
 * condition number for the operator's design intuition. **Their local
 * knobs are NOT persisted into `useGncStore.draft.control` and do NOT
 * flow into the run-wire.** The actual runtime tuning for these
 * controllers is authored on Page 3.6 Tuning via the Ed25519-signed
 * ParameterStore overlay (LQR scalars: `lqr_q_scalar` / `lqr_r_scalar`;
 * MPC/SMC/INDI: their own overlay slots), or falls through to the C++
 * canonical defaults when untouched.
 *
 * Pre-J-R7-GNC-AUDIT the panes carried NO label saying so, so an operator
 * who saw "stable ✓" with `qAtti=10, rScalar=0.1` could reasonably assume
 * those values would be used on the run — they wouldn't (Rule #16 silent
 * UI option). This single notice closes the gap across all four panes
 * (Rule #23 — extract once, mount N times).
 *
 * @req Rule #16 Rule #23 Rule #34
 */
import { Info } from 'lucide-vue-next'
import { t } from '@/i18n/useI18n'
</script>

<template>
  <div
    class="mb-3 flex items-start gap-2.5 rounded-md border border-accent/25 bg-accent/[0.05] px-3 py-2 text-2xs leading-relaxed text-text-secondary"
    role="status"
    aria-live="polite"
    data-testid="controller-pane-preview-only"
  >
    <Info
      :size="13"
      :stroke-width="1.7"
      class="mt-0.5 shrink-0 text-accent"
      aria-hidden="true"
    />
    <span>
      <span class="font-medium text-text-primary">{{ t('previewOnly.lead') }}</span>
      {{ t('previewOnly.p1') }}
      <span class="text-text-secondary">{{ t('previewOnly.livePreviews') }}</span> {{ t('previewOnly.from') }}
      <code class="font-mono text-3xs text-text-muted">/api/controls/preview</code>
      {{ t('previewOnly.p2') }}
      <span class="font-medium text-text-primary">{{ t('previewOnly.notSaved') }}</span>
      {{ t('previewOnly.and') }}
      <span class="font-medium text-text-primary">{{ t('previewOnly.notFlow') }}</span>{{ t('previewOnly.p3') }}
      <span class="text-accent">{{ t('previewOnly.page36') }}</span>
      {{ t('previewOnly.p4') }}
    </span>
  </div>
</template>
