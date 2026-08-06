<!--
  R5.14 — GlanceableStatusBar.

  Edge-of-screen colour bar that maps the dominant severity to a single
  colour the operator can read at a glance:

    severity = critical → red, pulsing
             = warning  → amber
             = info     → sky blue
             = null     → green (nominal)

  Pure CSS (no JS animation loop) — preserves the cockpit's frame
  budget per SR-UX-052.

  @req SR-UX-052 SR-UX-053
-->
<script setup lang="ts">
import { computed } from 'vue'

import type { Severity } from '../../api/awareness'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  severity: Severity | null
  /** Optional sub-label rendered next to the bar. */
  label?: string
  /** Position of the bar. Default 'bottom'. */
  edge?: 'top' | 'bottom'
  /** Disable the pulsing animation. Default false. */
  reduceMotion?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  label: '',
  edge: 'bottom',
  reduceMotion: false,
})

const tone = computed(() => {
  if (props.severity === 'critical') return 'critical'
  if (props.severity === 'warning')  return 'warning'
  if (props.severity === 'info')     return 'info'
  return 'nominal'
})

const labelText = computed(() => {
  if (props.label) return props.label
  switch (tone.value) {
    case 'critical': return t('glanceBar.critical')
    case 'warning':  return t('glanceBar.warning')
    case 'info':     return t('glanceBar.info')
    default:          return t('glanceBar.nominal')
  }
})
</script>

<template>
  <div
    :class="[
      'glanceable-bar',
      `glanceable-bar--${tone}`,
      `glanceable-bar--${props.edge}`,
      { 'glanceable-bar--no-pulse': props.reduceMotion },
    ]"
    role="status"
    :aria-label="labelText"
  >
    <span class="glanceable-bar__dot" />
    <span class="glanceable-bar__label">{{ labelText }}</span>
  </div>
</template>

<style scoped>
.glanceable-bar {
  position: fixed;
  left: 0;
  right: 0;
  z-index: 30;
  display: flex;
  align-items: center;
  gap: 0.5rem;
  height: 6px;
  font-size: 0.75rem;
  font-weight: 500;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  pointer-events: none;
}

.glanceable-bar--bottom { bottom: 0; }
.glanceable-bar--top    { top: 0; }

.glanceable-bar__dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: currentColor;
  margin-left: 0.75rem;
}

.glanceable-bar__label {
  display: inline-block;
  padding: 0 0.5rem;
  color: currentColor;
}

.glanceable-bar--nominal {
  background: rgba(16, 185, 129, 0.85);   /* emerald-500 */
  color: white;
}

.glanceable-bar--info {
  background: rgba(14, 165, 233, 0.95);   /* sky-500 */
  color: white;
}

.glanceable-bar--warning {
  background: rgba(245, 158, 11, 0.95);   /* amber-500 */
  color: white;
}

.glanceable-bar--critical {
  background: rgba(220, 38, 38, 1);       /* red-600 */
  color: white;
  animation: gb-pulse 1.2s ease-in-out infinite;
}

.glanceable-bar--no-pulse {
  animation: none !important;
}

@keyframes gb-pulse {
  0%, 100% { opacity: 1.0; }
  50%      { opacity: 0.55; }
}

@media (prefers-reduced-motion: reduce) {
  .glanceable-bar--critical {
    animation: none;
  }
}
</style>
