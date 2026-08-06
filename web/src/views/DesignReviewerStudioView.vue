<script setup lang="ts">
/**
 * J-R7.5.3 — Design Reviewer Studio.
 *
 * Consumer surface for the six Stevens design tools wired in J-R7.5.1
 * (G2/G3/G4) and J-R7.5.2 (G6/G9/G10). Each tab is a thin form +
 * Plotly visualisation over one POST endpoint under `/api/design/*`;
 * the heavy lifting lives in the C++ utilities exposed via pybind11.
 *
 * Tabs (Stevens chapter shown in parentheses):
 *
 *   • H∞ Weights         (G3)  — mixed-sensitivity weight synthesis
 *   • LTR Recovery       (G2)  — Doyle-Stein loop transfer recovery
 *   • Word-Length        (G6)  — fixed-point quantisation analyser
 *   • ARX SysID          (G9)  — least-squares system identification
 *   • Balanced Truncation (G10) — Moore (1981) order reduction
 *   • Eigenstructure     (G4)  — output-feedback assignment
 *
 * The active tab is mirrored in the URL query (`?tab=hinf`) so the
 * operator can deep-link / refresh without losing context, matching
 * the pattern used by the Compliance Dashboard.
 *
 * Backend-First — every datum surfaced here is computed by the C++
 * binding; nothing is fabricated in the browser.
 *
 * @req SR-DSN-STEV-G234-001 SR-DSN-STEV-G6910-001
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import TabBar, { type TabItem } from '@/components/TabBar.vue'
import { DESIGN_TOOL_META, DESIGN_TOOL_ORDER, type DesignTool } from '@/api/designStudio'
import { t } from '@/i18n/useI18n'
import HinfWeightsTab from './design-studio/HinfWeightsTab.vue'
import LtrRecoveryTab from './design-studio/LtrRecoveryTab.vue'
import WordLengthTab from './design-studio/WordLengthTab.vue'
import ArxIdentifierTab from './design-studio/ArxIdentifierTab.vue'
import BalancedTruncationTab from './design-studio/BalancedTruncationTab.vue'
import EigenstructureAssignmentTab from './design-studio/EigenstructureAssignmentTab.vue'

const route = useRoute()
const router = useRouter()

const TAB_ITEMS: readonly TabItem[] = DESIGN_TOOL_ORDER.map((id) => ({
  id,
  label: DESIGN_TOOL_META[id].label,
  icon: DESIGN_TOOL_META[id].stevens,
}))

function _coerceTab(raw: unknown): DesignTool {
  if (typeof raw === 'string' && (DESIGN_TOOL_ORDER as readonly string[]).includes(raw)) {
    return raw as DesignTool
  }
  // Default landing tab is the H∞ mixed-sensitivity synthesis tool
  // (the stability / frequency / saturation gates now live in the GNC
  // Live Lab, bound to the active vehicle — J-MARGINS-MIGRATE).
  return 'hinf'
}

const activeTab = ref<DesignTool>(_coerceTab(route.query.tab))

// Keep the URL query in sync — operators bookmark and we want the
// bookmark to round-trip to the exact tab they were on.
watch(activeTab, (val) => {
  if (route.query.tab !== val) {
    void router.replace({ query: { ...route.query, tab: val } })
  }
})

watch(
  () => route.query.tab,
  (raw) => {
    const next = _coerceTab(raw)
    if (next !== activeTab.value) activeTab.value = next
  },
)

onMounted(() => {
  if (!route.query.tab) {
    void router.replace({ query: { ...route.query, tab: activeTab.value } })
  }
})

const currentComponent = computed(() => {
  switch (activeTab.value) {
    case 'hinf':
      return HinfWeightsTab
    case 'ltr':
      return LtrRecoveryTab
    case 'word_length':
      return WordLengthTab
    case 'arx':
      return ArxIdentifierTab
    case 'truncation':
      return BalancedTruncationTab
    case 'eig':
      return EigenstructureAssignmentTab
    default:
      return HinfWeightsTab
  }
})

const currentMeta = computed(() => DESIGN_TOOL_META[activeTab.value])
</script>

<template>
  <main class="design-studio" data-test="design-studio">
    <header class="design-studio__header">
      <h1>{{ t('designStudio.title') }}</h1>
      <p class="design-studio__subtitle">
        {{ t('designStudio.subtitlePre') }}<code>/api/design/*</code>{{ t('designStudio.subtitlePost') }}
      </p>
      <p class="design-studio__stevens" data-test="design-studio-stevens">
        {{ t('designStudio.activeTool') }} — <strong>{{ currentMeta.label }}</strong> ·
        {{ t('designStudio.stevensChapter') }} <strong>{{ currentMeta.stevens }}</strong> ·
        {{ t('designStudio.endpoint') }} <code>{{ currentMeta.endpoint }}</code>
      </p>
    </header>

    <TabBar
      v-model:active="activeTab"
      :tabs="TAB_ITEMS"
      data-test="design-studio-tabs"
    />

    <div class="design-studio__panel" :data-test="`design-studio-panel-${activeTab}`">
      <KeepAlive>
        <component :is="currentComponent" />
      </KeepAlive>
    </div>
  </main>
</template>

<style scoped>
.design-studio {
  max-width: 1280px;
  margin: 0 auto;
  padding: 24px;
  font-family: system-ui, sans-serif;
  color: #1f2937;
}

.design-studio__header h1 {
  margin: 0 0 6px;
  font-size: 24px;
  font-weight: 600;
}
.design-studio__subtitle {
  margin: 0 0 8px;
  color: #6b7280;
  font-size: 14px;
}
.design-studio__subtitle code,
.design-studio__stevens code {
  font-family: 'JetBrains Mono', ui-monospace, monospace;
  font-size: 12px;
  background: #f3f4f6;
  padding: 1px 6px;
  border-radius: 4px;
}
.design-studio__stevens {
  margin: 0 0 18px;
  font-size: 12px;
  color: #6b7280;
}
.design-studio__panel {
  padding: 12px 0;
}
</style>
