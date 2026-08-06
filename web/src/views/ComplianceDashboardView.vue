<script setup lang="ts">
/**
 * J-R3.10.6 — Compliance Dashboard.
 *
 * Renders two standards side-by-side via a tab switcher:
 *
 *   - AIAA G-077 — per-rocket V&V evidence (10 rockets × 4 blocks)
 *   - DO-178C    — per-DAL mapping (4 DALs × 15 Annex A objectives)
 *
 * Every cell is classified server-side as ``closed``, ``partial``, or
 * ``deferred`` (``deferred_dal_a_reviewer`` for DO-178C objectives);
 * this view does not mutate the classification — it only renders.
 *
 * Backend-First: all data comes from ``/api/compliance/*``. No
 * client-side fabrication of evidence.
 *
 * @req SR-CMP-DASH-001
 */
import { computed, onMounted, ref } from 'vue'
import { t } from '@/i18n/useI18n'
import {
  BLOCK_LABELS,
  COMPLIANCE_TAB_LABELS,
  STANAG4404_FAMILY_LABELS,
  do178cObjectiveStatus,
  fetchAiaaSummary,
  fetchDo178cSummary,
  fetchMilStd882eSummary,
  fetchSigningModeSummary,
  fetchStanag4404Summary,
  fetchStandardsIndex,
  milStd882eRowStatus,
  stanag4404CellStatus,
  statusClass,
  statusSymbol,
  type ComplianceAiaaSummary,
  type ComplianceRocketSummary,
  type ComplianceStandardsIndex,
  type ComplianceTab,
  type Do178cSummary,
  type MilStd882eSummary,
  type SigningModeSummary,
  type Stanag4404Compliance,
  type Stanag4404Summary,
} from '@/api/compliance'
import TraceabilityPanel from '@/components/compliance/TraceabilityPanel.vue'

const loading = ref(true)
const error = ref<string | null>(null)
const aiaaSummary = ref<ComplianceAiaaSummary | null>(null)
const do178cSummary = ref<Do178cSummary | null>(null)
const milStd882eSummary = ref<MilStd882eSummary | null>(null)
const stanag4404Summary = ref<Stanag4404Summary | null>(null)
const standards = ref<ComplianceStandardsIndex | null>(null)
const expanded = ref<string | null>(null)
const activeTab = ref<ComplianceTab>('aiaa')

// J-AUH Phase 5 — signing-mode timeline; loaded alongside the standards
// so a single dashboard mount paints the operator-visible signing-mode
// state without a second click. `null` means "still loading"; the empty
// totals shape arrives once the audit chain has zero signed rows.
const signingModeSummary = ref<SigningModeSummary | null>(null)

const BLOCK_ORDER: Array<keyof ComplianceRocketSummary['blocks']> = [
  'code_verification',
  'solution_verification',
  'validation',
  'uncertainty_quantification',
]

const TAB_ORDER: ComplianceTab[] = [
  'aiaa',
  'do178c',
  'milstd882e',
  'stanag4404',
  'traceability'
]

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    const [aiaa, do178c, milstd, stanag, idx, signing] = await Promise.all([
      fetchAiaaSummary(),
      fetchDo178cSummary(),
      fetchMilStd882eSummary(),
      fetchStanag4404Summary(),
      fetchStandardsIndex(),
      fetchSigningModeSummary(),
    ])
    aiaaSummary.value = aiaa
    do178cSummary.value = do178c
    milStd882eSummary.value = milstd
    stanag4404Summary.value = stanag
    standards.value = idx
    signingModeSummary.value = signing
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    loading.value = false
  }
}

onMounted(load)

function toggle(rowKey: string): void {
  expanded.value = expanded.value === rowKey ? null : rowKey
}

function switchTab(tab: ComplianceTab): void {
  activeTab.value = tab
  expanded.value = null
}

// ── AIAA-specific derived state ──────────────────────────────────────

const inventoryChips = computed(() => {
  if (!aiaaSummary.value) return []
  const inv = aiaaSummary.value.global_inventory
  return [
    { label: t('compliance.cppCtests'), value: inv.cpp_test_cases },
    { label: 'pytest', value: inv.py_test_cases },
    { label: 'vitest', value: inv.vitest_test_cases },
    { label: 'Playwright', value: inv.playwright_e2e_files },
  ]
})

const aiaaTotalsChips = computed(() => {
  if (!aiaaSummary.value) return []
  const tot = aiaaSummary.value.block_status_totals
  return [
    { label: t('compliance.closed'), value: tot.closed ?? 0, cls: 'cmp-totals--closed' },
    { label: t('compliance.partial'), value: tot.partial ?? 0, cls: 'cmp-totals--partial' },
    { label: t('compliance.deferred'), value: tot.deferred ?? 0, cls: 'cmp-totals--deferred' },
  ]
})

// ── DO-178C-specific derived state ───────────────────────────────────

const do178cDalChips = computed(() => {
  if (!do178cSummary.value) return []
  return do178cSummary.value.dal_rows.map((row) => ({
    label: `DAL ${row.dal}`,
    value: row.sr_count,
  }))
})

const do178cStatusChips = computed(() => {
  if (!do178cSummary.value) return []
  const tot = do178cSummary.value.dal_status_totals
  return [
    { label: t('compliance.closed'), value: tot.closed ?? 0, cls: 'cmp-totals--closed' },
    { label: t('compliance.partial'), value: tot.partial ?? 0, cls: 'cmp-totals--partial' },
    { label: t('compliance.deferred'), value: tot.deferred ?? 0, cls: 'cmp-totals--deferred' },
  ]
})

const do178cObjectiveTotals = computed(() => {
  if (!do178cSummary.value) return []
  const tot = do178cSummary.value.objective_status_totals
  return [
    {
      label: t('compliance.closed'),
      value: tot.closed ?? 0,
      cls: 'cmp-totals--closed',
    },
    {
      label: t('compliance.partial'),
      value: tot.partial ?? 0,
      cls: 'cmp-totals--partial',
    },
    {
      label: t('compliance.deferred'),
      value: tot.deferred_dal_a_reviewer ?? 0,
      cls: 'cmp-totals--deferred',
    },
  ]
})

function objectiveAppliesToDal(
  obj: Do178cSummary['objectives'][number],
  dal: string,
): boolean {
  return obj.mandatory_dals.includes(dal as 'A' | 'B' | 'C' | 'D')
}

// ── MIL-STD-882E-specific derived state (J-R3.10.2) ──────────────────

const milStd882eSeverityChips = computed(() => {
  if (!milStd882eSummary.value) return []
  return milStd882eSummary.value.severity_rows.map((row) => ({
    label: `Cat ${row.severity}`,
    value: row.hazard_count,
    title: row.name,
  }))
})

const milStd882eRiskChips = computed(() => {
  if (!milStd882eSummary.value) return []
  const r = milStd882eSummary.value.risk_rollup
  return [
    { label: t('compliance.high'), value: r.high ?? 0, cls: 'cmp-totals--deferred' },
    { label: t('compliance.serious'), value: r.serious ?? 0, cls: 'cmp-totals--partial' },
    { label: t('compliance.medium'), value: r.medium ?? 0, cls: 'cmp-totals--partial' },
    { label: t('compliance.low'), value: r.low ?? 0, cls: 'cmp-totals--closed' },
  ]
})

const milStd882eStatusChips = computed(() => {
  if (!milStd882eSummary.value) return []
  const tot = milStd882eSummary.value.severity_status_totals
  const closed = tot.closed ?? 0
  const partial =
    (tot.partial ?? 0) + (tot.deferred_milstd_safety_officer ?? 0) + (tot.no_hazards ?? 0)
  const deferred = tot.deferred ?? 0
  return [
    { label: t('compliance.closed'), value: closed, cls: 'cmp-totals--closed' },
    { label: t('compliance.partial'), value: partial, cls: 'cmp-totals--partial' },
    { label: t('compliance.deferred'), value: deferred, cls: 'cmp-totals--deferred' },
  ]
})

function milStd882eTotalMitigated(): number {
  if (!milStd882eSummary.value) return 0
  return milStd882eSummary.value.severity_rows.reduce(
    (sum, row) => sum + (row.mitigated_count ?? 0),
    0,
  )
}

// ── STANAG 4404-specific derived state (J-R3.10.4) ───────────────────

const stanag4404FamilyChips = computed(() => {
  if (!stanag4404Summary.value) return []
  return stanag4404Summary.value.family_rows.map((row) => ({
    label: row.family,
    value: row.rule_count,
    title: row.family_name,
  }))
})

const stanag4404StatusChips = computed(() => {
  if (!stanag4404Summary.value) return []
  const tot = stanag4404Summary.value.status_counts
  return [
    { label: t('compliance.closed'), value: tot.closed ?? 0, cls: 'cmp-totals--closed' },
    { label: t('compliance.partial'), value: tot.partial ?? 0, cls: 'cmp-totals--partial' },
    { label: t('compliance.deferred'), value: tot.deferred ?? 0, cls: 'cmp-totals--deferred' },
  ]
})

const stanag4404CoverageChips = computed(() => {
  if (!stanag4404Summary.value) return []
  const c = stanag4404Summary.value.coverage_totals
  return [
    { label: t('compliance.srPairs'), value: c.sr_pair_total, cls: '' },
    { label: t('compliance.withCode'), value: c.sr_pair_with_code, cls: 'cmp-totals--closed' },
    { label: t('compliance.withTest'), value: c.sr_pair_with_test, cls: 'cmp-totals--closed' },
  ]
})

// ── Formatters ───────────────────────────────────────────────────────

function formatPct(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${value.toFixed(2)}%`
}

function formatKm(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${value.toFixed(2)} km`
}

function topCategories(
  categories: Record<string, number>,
  n = 3,
): Array<{ name: string; count: number }> {
  return Object.entries(categories)
    .sort((a, b) => b[1] - a[1])
    .slice(0, n)
    .map(([name, count]) => ({ name, count }))
}

// Alias so the template reads `do178cStatus(...)` rather than the long name.
const do178cStatus = do178cObjectiveStatus
</script>

<template>
  <main class="cmp-page" data-test="compliance-dashboard">
    <header class="cmp-header">
      <h1>{{ t('compliance.title') }}</h1>
      <p class="cmp-subtitle">
        {{ t('compliance.subtitle') }}
      </p>
    </header>

    <section v-if="loading" class="cmp-loading" data-test="compliance-loading">
      {{ t('compliance.loading') }}
    </section>

    <section v-else-if="error" class="cmp-error" data-test="compliance-error">
      <h2>{{ t('compliance.failedLoad') }}</h2>
      <pre>{{ error }}</pre>
      <button type="button" class="cmp-btn" @click="load">{{ t('compliance.retry') }}</button>
    </section>

    <template
      v-else-if="aiaaSummary && do178cSummary && milStd882eSummary && stanag4404Summary"
    >
      <!-- J-AUH Phase 5 — signing-mode timeline.                     -->
      <!-- Always-visible (above the tab switcher) because signing-    -->
      <!-- mode state is dashboard-global: it is not bound to AIAA /  -->
      <!-- DO-178C / etc. The operator must spot a yellow/red bucket  -->
      <!-- regardless of which standards tab is currently active.     -->
      <!-- @req J-AUH Phase 5 (HARDWARE_STAGE6_AUDIT §53)              -->
      <section
        v-if="signingModeSummary"
        class="cmp-signing-mode"
        data-test="compliance-signing-mode"
      >
        <header class="cmp-signing-mode__head">
          <h2 class="cmp-signing-mode__title">Signing mode</h2>
          <p class="cmp-signing-mode__hint">
            {{ signingModeSummary.total_signed_rows }} signed calibration
            row{{ signingModeSummary.total_signed_rows === 1 ? '' : 's' }}.
          </p>
        </header>
        <div class="cmp-signing-mode__chips">
          <span
            class="cmp-chip cmp-chip--green"
            data-test="signing-mode-green"
            :title="'server_ed25519 — server is the sole signer (J-AUH Phase 4).'"
          >
            <span class="cmp-chip__dot" aria-hidden="true" />
            server-signed
            <strong>{{ signingModeSummary.totals.green }}</strong>
          </span>
          <span
            class="cmp-chip cmp-chip--yellow"
            data-test="signing-mode-yellow"
            :title="'ed25519_provided_via_upload — air-gapped upload path; needs fingerprint allow-list (J-AUH Phase 5 deferred).'"
          >
            <span class="cmp-chip__dot" aria-hidden="true" />
            air-gapped upload
            <strong>{{ signingModeSummary.totals.yellow }}</strong>
          </span>
          <span
            class="cmp-chip cmp-chip--red"
            data-test="signing-mode-red"
            :title="'ed25519_provided / none — legacy client-supplied paths; should not appear in new traffic.'"
          >
            <span class="cmp-chip__dot" aria-hidden="true" />
            legacy / unknown
            <strong>{{ signingModeSummary.totals.red }}</strong>
          </span>
        </div>
        <p
          v-if="signingModeSummary.unknown_modes.length"
          class="cmp-signing-mode__warn"
          data-test="signing-mode-unknown"
        >
          ⚠ Unknown signing modes in audit chain:
          {{ signingModeSummary.unknown_modes.join(', ') }}
          — update the legend in
          <code>py_glue/m13_py/server/compliance.py</code>
          (<code>_SIGNING_MODE_CATEGORIES</code>).
        </p>
      </section>

      <!-- Tab switcher: AIAA | DO-178C (+ future standards) -->
      <nav class="cmp-tabs" role="tablist" data-test="compliance-tabs">
        <button
          v-for="tab in TAB_ORDER"
          :key="tab"
          type="button"
          class="cmp-tab"
          :class="{ 'cmp-tab--active': activeTab === tab }"
          role="tab"
          :aria-selected="activeTab === tab"
          :data-test="`tab-${tab}`"
          @click="switchTab(tab)"
        >
          {{ COMPLIANCE_TAB_LABELS[tab] }}
        </button>
      </nav>

      <!-- ───────────────────── AIAA G-077 TAB ───────────────────── -->
      <template v-if="activeTab === 'aiaa'">
        <section class="cmp-strip" data-test="compliance-strip">
          <div class="cmp-strip__group">
            <h3>{{ t('compliance.testInventory') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in inventoryChips"
                :key="chip.label"
                class="cmp-chip"
                :data-test="`chip-${chip.label}`"
              >
                <strong>{{ chip.value.toLocaleString() }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.blockStatus') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in aiaaTotalsChips"
                :key="chip.label"
                class="cmp-chip"
                :class="chip.cls"
                :data-test="`totals-${chip.label}`"
              >
                <strong>{{ chip.value }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              {{ aiaaSummary.fleet_count }} rockets × 4 AIAA blocks =
              {{ aiaaSummary.fleet_count * 4 }} classified cells.
            </p>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.freshness') }}</h3>
            <p class="cmp-fresh" data-test="freshness">
              {{ t('compliance.generated') }}
              <strong>{{
                aiaaSummary.freshness.generated_utc
                  ? new Date(aiaaSummary.freshness.generated_utc).toLocaleString()
                  : 'never'
              }}</strong>
              ·
              <span
                :class="{
                  'cmp-fresh--stale': aiaaSummary.freshness.stale,
                  'cmp-fresh--warn':
                    aiaaSummary.freshness.stale_soft && !aiaaSummary.freshness.stale_hard,
                }"
              >
                {{
                  aiaaSummary.freshness.age_days !== null
                    ? `${aiaaSummary.freshness.age_days.toFixed(1)} days old`
                    : 'unknown age'
                }}
              </span>
            </p>
            <p v-if="aiaaSummary.rule_1_audit_status" class="cmp-strip__hint">
              Rule #1 audit: {{ aiaaSummary.rule_1_audit_status }}
            </p>
          </div>
        </section>

        <!-- J-ENV-MSIS Phase 5G — Environment Models evidence (Rule #95).
             Every sealed atmosphere profile is badged with its
             physical_validation_level (climatology_msis / standard_isa) so a
             reviewer sees at a glance which artifacts consumed the empirical
             MSIS climatology vs the US-Standard reference. -->
        <section
          v-if="aiaaSummary.environment_models?.length"
          class="cmp-strip"
          data-test="compliance-environment-models"
        >
          <div
            v-for="em in aiaaSummary.environment_models"
            :key="em.id"
            class="cmp-strip__group"
          >
            <h3>{{ t('compliance.environmentModels') }}</h3>
            <p class="cmp-strip__hint">{{ em.title }}</p>
            <div class="cmp-chips">
              <span
                v-for="p in em.profiles"
                :key="p.id"
                class="cmp-chip"
                :class="
                  p.physical_validation_level === 'climatology_msis'
                    ? 'cmp-totals--partial'
                    : 'cmp-totals--closed'
                "
                :data-test="`env-profile-${p.id}`"
                :title="`${p.model} · sha256 ${p.sha256.slice(0, 12)}…`"
              >
                <strong>{{ p.id }}</strong>
                <span class="cmp-chip__label">{{
                  p.physical_validation_level
                }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              {{ em.sr_ids.join(' · ') }} — {{ em.ci_gate }}
            </p>
          </div>
        </section>

        <section v-if="standards" class="cmp-standards" data-test="compliance-standards">
          <h2>{{ t('compliance.standardsCoverage') }}</h2>
          <ul class="cmp-standards__list">
            <li
              v-for="s in standards.available"
              :key="`avail-${s.standard}`"
              class="cmp-standards__item cmp-standards__item--ok"
              data-test="standard-available"
            >
              <strong>{{ s.standard }}</strong>
              <span class="cmp-standards__status">{{ t('compliance.available') }}</span>
              <span v-if="s.fleet_count" class="cmp-standards__meta">
                {{ s.fleet_count }} records
              </span>
              <span v-else-if="s.sr_count" class="cmp-standards__meta">
                {{ s.sr_count }} SRs
              </span>
            </li>
            <li
              v-for="s in standards.pending"
              :key="`pend-${s.standard}`"
              class="cmp-standards__item cmp-standards__item--pending"
              data-test="standard-pending"
            >
              <strong>{{ s.standard }}</strong>
              <span class="cmp-standards__status">{{ t('compliance.pending') }}</span>
              <span v-if="s.session" class="cmp-standards__meta">{{
                s.session
              }}</span>
            </li>
          </ul>
        </section>

        <section class="cmp-heatmap-wrap" data-test="compliance-heatmap">
          <h2>{{ t('compliance.aiaaEvidence') }}</h2>
          <table class="cmp-heatmap" role="grid">
            <thead>
              <tr>
                <th scope="col">{{ t('compliance.rocket') }}</th>
                <th
                  v-for="block in BLOCK_ORDER"
                  :key="block"
                  scope="col"
                  :data-test="`col-${block}`"
                >
                  {{ BLOCK_LABELS[block] }}
                </th>
                <th scope="col">{{ t('compliance.cepRef') }}</th>
                <th scope="col">{{ t('compliance.rangeDrift') }}</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="rec in aiaaSummary.summaries" :key="rec.rocket_id">
                <tr
                  class="cmp-heatmap__row"
                  :data-test="`row-${rec.rocket_id}`"
                  @click="toggle(rec.rocket_id)"
                >
                  <th scope="row" class="cmp-heatmap__rocket">
                    <strong>{{ rec.display_name }}</strong>
                    <span class="cmp-heatmap__family">{{ rec.family }}</span>
                  </th>
                  <td
                    v-for="block in BLOCK_ORDER"
                    :key="block"
                    class="cmp-cell"
                    :class="statusClass(rec.blocks[block].status)"
                    :data-test="`cell-${rec.rocket_id}-${block}`"
                    :title="`${rec.blocks[block].status}: ${t('compliance.claimsSummary', { closed: rec.blocks[block].closed_claims.length, deferred: rec.blocks[block].deferred_claims.length })}`"
                  >
                    <span class="cmp-cell__symbol">{{
                      statusSymbol(rec.blocks[block].status)
                    }}</span>
                    <span class="cmp-cell__label">{{
                      rec.blocks[block].status
                    }}</span>
                  </td>
                  <td class="cmp-heatmap__num">
                    {{
                      rec.validation_snapshot.reference_cep_m !== null
                        ? `${rec.validation_snapshot.reference_cep_m} m`
                        : '—'
                    }}
                  </td>
                  <td
                    class="cmp-heatmap__num"
                    :class="{
                      'cmp-heatmap__num--high':
                        (rec.validation_snapshot.range_drift_pct ?? 0) > 15,
                    }"
                  >
                    {{ formatPct(rec.validation_snapshot.range_drift_pct) }}
                  </td>
                </tr>
                <tr
                  v-if="expanded === rec.rocket_id"
                  class="cmp-heatmap__detail"
                  :data-test="`detail-${rec.rocket_id}`"
                >
                  <td :colspan="BLOCK_ORDER.length + 3">
                    <div class="cmp-detail">
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.reference') }}</h4>
                        <p>{{ rec.validation_snapshot.reference_source ?? '—' }}</p>
                        <dl>
                          <dt>{{ t('compliance.referenceApogee') }}</dt>
                          <dd>{{ formatKm(rec.validation_snapshot.achieved_apogee_km) }} achieved</dd>
                          <dt>{{ t('compliance.referenceRange') }}</dt>
                          <dd>{{ formatKm(rec.validation_snapshot.achieved_range_km) }} achieved</dd>
                          <dt>{{ t('compliance.apogeeDrift') }}</dt>
                        <dd>{{ formatPct(rec.validation_snapshot.apogee_drift_pct) }}</dd>
                      </dl>
                    </div>

                    <div class="cmp-detail__group">
                      <h4>{{ t('compliance.capabilities') }}</h4>
                      <ul class="cmp-detail__caps">
                        <li>
                          <strong>{{ t('compliance.guidance') }}</strong>
                          {{ rec.capabilities.guidance.join(', ') || '—' }}
                        </li>
                        <li>
                          <strong>{{ t('compliance.control') }}</strong>
                          {{ rec.capabilities.control.join(', ') || '—' }}
                        </li>
                        <li>
                          <strong>{{ t('compliance.navigation') }}</strong>
                          {{ rec.capabilities.navigation.join(', ') || '—' }}
                        </li>
                        <li>
                          <strong>{{ t('compliance.allocation') }}</strong>
                          {{ rec.capabilities.allocation.join(', ') || '—' }}
                        </li>
                      </ul>
                    </div>

                    <div class="cmp-detail__group">
                      <h4>{{ t('compliance.deferredClaims') }}</h4>
                      <ul class="cmp-detail__deferred">
                        <template
                          v-for="block in BLOCK_ORDER"
                          :key="`def-${rec.rocket_id}-${block}`"
                        >
                          <li
                            v-for="claim in rec.blocks[block].deferred_claims"
                            :key="`${block}-${claim}`"
                            :data-test="`deferred-${rec.rocket_id}-${claim}`"
                          >
                            <span class="cmp-detail__block">{{
                              BLOCK_LABELS[block]
                            }}</span>
                            · {{ claim }}
                          </li>
                        </template>
                      </ul>
                    </div>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </section>
      </template>

      <!-- ───────────────────── DO-178C TAB ───────────────────── -->
      <template v-if="activeTab === 'do178c'">
        <section class="cmp-strip" data-test="compliance-strip">
          <div class="cmp-strip__group">
            <h3>{{ t('compliance.dalDistribution') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in do178cDalChips"
                :key="chip.label"
                class="cmp-chip"
                :data-test="`chip-${chip.label.replace(' ', '-')}`"
              >
                <strong>{{ chip.value.toLocaleString() }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              {{ do178cSummary.sr_count_total }} total SRs harvested from
              SRS.yaml.
            </p>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.dalBucketStatus') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in do178cStatusChips"
                :key="chip.label"
                class="cmp-chip"
                :class="chip.cls"
                :data-test="`dal-totals-${chip.label}`"
              >
                <strong>{{ chip.value }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.annexAObjectives') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in do178cObjectiveTotals"
                :key="chip.label"
                class="cmp-chip"
                :class="chip.cls"
                :data-test="`obj-totals-${chip.label}`"
              >
                <strong>{{ chip.value }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              {{ do178cSummary.objectives.length }} DO-178C objectives
              mapped.
            </p>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.freshness') }}</h3>
            <p class="cmp-fresh" data-test="do178c-freshness">
              {{ t('compliance.generated') }}
              <strong>{{
                do178cSummary.freshness.generated_utc
                  ? new Date(do178cSummary.freshness.generated_utc).toLocaleString()
                  : 'never'
              }}</strong>
              ·
              <span
                :class="{
                  'cmp-fresh--stale': do178cSummary.freshness.stale,
                  'cmp-fresh--warn':
                    do178cSummary.freshness.stale_soft &&
                    !do178cSummary.freshness.stale_hard,
                }"
              >
                {{
                  do178cSummary.freshness.age_days !== null
                    ? `${do178cSummary.freshness.age_days.toFixed(1)} days old`
                    : 'unknown age'
                }}
              </span>
            </p>
            <p class="cmp-strip__hint cmp-dal-a-warn" data-test="dal-a-reviewer-warn">
              ⚠️ DAL A reviewer (DER) sign-off required before
              certification claim. MCDC coverage deferred.
            </p>
          </div>
        </section>

        <!-- DAL rows × classification -->
        <section class="cmp-heatmap-wrap" data-test="do178c-dal-heatmap">
          <h2>{{ t('compliance.perDalCoverage') }}</h2>
          <table class="cmp-heatmap" role="grid">
            <thead>
              <tr>
                <th scope="col">DAL</th>
                <th scope="col">{{ t('compliance.srs') }}</th>
                <th scope="col">{{ t('compliance.status') }}</th>
                <th scope="col">{{ t('compliance.componentCoverage') }}</th>
                <th scope="col">{{ t('compliance.testVerification') }}</th>
                <th scope="col">{{ t('compliance.topCategories') }}</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="row in do178cSummary.dal_rows" :key="row.dal">
                <tr
                  class="cmp-heatmap__row"
                  :data-test="`dal-row-${row.dal}`"
                  @click="toggle(`dal-${row.dal}`)"
                >
                  <th scope="row" class="cmp-heatmap__rocket">
                    <strong>DAL {{ row.dal }}</strong>
                  </th>
                  <td class="cmp-heatmap__num">
                    {{ row.sr_count.toLocaleString() }}
                  </td>
                  <td
                    class="cmp-cell"
                    :class="statusClass(row.classification.status)"
                    :data-test="`dal-cell-${row.dal}`"
                    :title="`${row.classification.status}: ${t('compliance.claimsSummary', { closed: row.classification.closed_claims.length, deferred: row.classification.deferred_claims.length })}`"
                  >
                    <span class="cmp-cell__symbol">{{
                      statusSymbol(row.classification.status)
                    }}</span>
                    <span class="cmp-cell__label">{{
                      row.classification.status
                    }}</span>
                  </td>
                  <td class="cmp-heatmap__num">
                    {{ formatPct(row.classification.component_coverage_pct) }}
                  </td>
                  <td class="cmp-heatmap__num">
                    {{ formatPct(row.classification.test_verification_pct) }}
                  </td>
                  <td class="cmp-heatmap__categories">
                    <span
                      v-for="cat in topCategories(row.categories, 3)"
                      :key="cat.name"
                      class="cmp-category-chip"
                    >
                      {{ cat.name }} <em>{{ cat.count }}</em>
                    </span>
                  </td>
                </tr>
                <tr
                  v-if="expanded === `dal-${row.dal}`"
                  class="cmp-heatmap__detail"
                  :data-test="`dal-detail-${row.dal}`"
                >
                  <td colspan="6">
                    <div class="cmp-detail">
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.verificationBreakdown') }}</h4>
                        <dl>
                          <dt>{{ t('compliance.test') }}</dt>
                          <dd>{{ row.verification_breakdown.test }}</dd>
                          <dt>{{ t('compliance.review') }}</dt>
                          <dd>{{ row.verification_breakdown.review }}</dd>
                          <dt>{{ t('compliance.analysis') }}</dt>
                          <dd>{{ row.verification_breakdown.analysis }}</dd>
                          <dt>{{ t('compliance.otherMissing') }}</dt>
                          <dd>
                            {{ row.verification_breakdown.other_or_missing ?? 0 }}
                          </dd>
                        </dl>
                      </div>
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.closedClaims') }}</h4>
                        <ul class="cmp-detail__deferred">
                          <li
                            v-for="claim in row.classification.closed_claims"
                            :key="`dal-${row.dal}-closed-${claim}`"
                            :data-test="`dal-${row.dal}-closed-${claim}`"
                          >
                            ✓ {{ claim }}
                          </li>
                        </ul>
                      </div>
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.deferredClaims') }}</h4>
                        <ul class="cmp-detail__deferred">
                          <li
                            v-for="claim in row.classification.deferred_claims"
                            :key="`dal-${row.dal}-def-${claim}`"
                            :data-test="`dal-${row.dal}-deferred-${claim}`"
                          >
                            ⏳ {{ claim }}
                          </li>
                        </ul>
                      </div>
                    </div>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </section>

        <!-- Objectives × mandatory DALs heatmap -->
        <section class="cmp-heatmap-wrap" data-test="do178c-objectives-heatmap">
          <h2>{{ t('compliance.annexAApplicability') }}</h2>
          <table class="cmp-heatmap" role="grid">
            <thead>
              <tr>
                <th scope="col">{{ t('compliance.objective') }}</th>
                <th scope="col">{{ t('compliance.summary') }}</th>
                <th
                  v-for="dal in do178cSummary.dal_order"
                  :key="`col-dal-${dal}`"
                  scope="col"
                  :data-test="`obj-col-${dal}`"
                >
                  DAL {{ dal }}
                </th>
                <th scope="col">{{ t('compliance.status') }}</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="obj in do178cSummary.objectives" :key="obj.objective_id">
                <tr
                  class="cmp-heatmap__row"
                  :data-test="`obj-row-${obj.objective_id}`"
                  @click="toggle(`obj-${obj.objective_id}`)"
                >
                  <th scope="row" class="cmp-heatmap__rocket">
                    <strong>{{ obj.objective_id }}</strong>
                    <span class="cmp-heatmap__family">Table {{ obj.table }}</span>
                  </th>
                  <td class="cmp-heatmap__summary">{{ obj.summary }}</td>
                  <td
                    v-for="dal in do178cSummary.dal_order"
                    :key="`${obj.objective_id}-${dal}`"
                    class="cmp-cell cmp-cell--applies"
                    :class="
                      objectiveAppliesToDal(obj, dal)
                        ? statusClass(do178cStatus(obj.status))
                        : 'cmp-cell--na'
                    "
                    :data-test="`obj-cell-${obj.objective_id}-${dal}`"
                    :title="
                      objectiveAppliesToDal(obj, dal)
                        ? `${obj.status} at DAL ${dal}`
                        : `not required at DAL ${dal}`
                    "
                  >
                    <span class="cmp-cell__symbol">{{
                      objectiveAppliesToDal(obj, dal)
                        ? statusSymbol(do178cStatus(obj.status))
                        : '—'
                    }}</span>
                  </td>
                  <td
                    class="cmp-cell"
                    :class="statusClass(do178cStatus(obj.status))"
                    :data-test="`obj-status-${obj.objective_id}`"
                  >
                    <span class="cmp-cell__label">{{ obj.status }}</span>
                  </td>
                </tr>
                <tr
                  v-if="expanded === `obj-${obj.objective_id}`"
                  class="cmp-heatmap__detail"
                  :data-test="`obj-detail-${obj.objective_id}`"
                >
                  <td :colspan="do178cSummary.dal_order.length + 3">
                    <div class="cmp-detail">
                      <div class="cmp-detail__group">
                        <h4>{{ obj.name }}</h4>
                        <p>{{ obj.summary }}</p>
                        <dl>
                          <dt>{{ t('compliance.evidenceKind') }}</dt>
                          <dd>{{ obj.jihad_evidence_kind }}</dd>
                          <dt>{{ t('compliance.mandatoryAt') }}</dt>
                          <dd>
                            {{ obj.mandatory_dals.map((d) => `DAL ${d}`).join(', ') }}
                          </dd>
                        </dl>
                      </div>
                      <div class="cmp-detail__group cmp-detail__group--wide">
                        <h4>{{ t('compliance.jihadEvidence') }}</h4>
                        <p class="cmp-detail__path">
                          {{ obj.jihad_evidence_path || '—' }}
                        </p>
                      </div>
                    </div>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </section>
      </template>

      <!-- ─────────────── MIL-STD-882E HAZARD LOG TAB (J-R3.10.2) ─────────────── -->
      <!-- @req SR-CMP-DASH-MILSTD882E-001                                       -->
      <template v-if="activeTab === 'milstd882e'">
        <section class="cmp-strip" data-test="compliance-strip">
          <div class="cmp-strip__group">
            <h3>{{ t('compliance.severityDistribution') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in milStd882eSeverityChips"
                :key="chip.label"
                class="cmp-chip"
                :title="chip.title"
                :data-test="`chip-${chip.label.replace(' ', '-')}`"
              >
                <strong>{{ chip.value.toLocaleString() }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              {{ milStd882eSummary.hazard_count_total }} hazards harvested from
              FAILURE_MATRIX.yaml ·
              {{ milStd882eTotalMitigated() }} mitigated.
            </p>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.severityRowStatus') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in milStd882eStatusChips"
                :key="chip.label"
                class="cmp-chip"
                :class="chip.cls"
                :data-test="`sev-totals-${chip.label}`"
              >
                <strong>{{ chip.value }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.riskRollup') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in milStd882eRiskChips"
                :key="chip.label"
                class="cmp-chip"
                :class="chip.cls"
                :data-test="`risk-${chip.label}`"
              >
                <strong>{{ chip.value }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              {{ t('compliance.probabilitiesDeferred') }}
            </p>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.freshness') }}</h3>
            <p class="cmp-fresh" data-test="milstd882e-freshness">
              {{ t('compliance.generated') }}
              <strong>{{
                milStd882eSummary.freshness.generated_utc
                  ? new Date(milStd882eSummary.freshness.generated_utc).toLocaleString()
                  : 'never'
              }}</strong>
              ·
              <span
                :class="{
                  'cmp-fresh--stale': milStd882eSummary.freshness.stale,
                  'cmp-fresh--warn':
                    milStd882eSummary.freshness.stale_soft &&
                    !milStd882eSummary.freshness.stale_hard,
                }"
              >
                {{
                  milStd882eSummary.freshness.age_days !== null
                    ? `${milStd882eSummary.freshness.age_days.toFixed(1)} days old`
                    : 'unknown age'
                }}
              </span>
            </p>
            <p class="cmp-strip__hint cmp-dal-a-warn" data-test="safety-officer-warn">
              ⚠️ MIL-STD-882E system-safety officer sign-off required before
              certification claim. Probability rating deferred.
            </p>
          </div>
        </section>

        <!-- Severity × mitigation heatmap -->
        <section class="cmp-heatmap-wrap" data-test="milstd882e-severity-heatmap">
          <h2>{{ t('compliance.perSeverity') }}</h2>
          <table class="cmp-heatmap" role="grid">
            <thead>
              <tr>
                <th scope="col">{{ t('compliance.category') }}</th>
                <th scope="col">{{ t('compliance.hazards') }}</th>
                <th scope="col">{{ t('compliance.mitigated') }}</th>
                <th scope="col">{{ t('compliance.status') }}</th>
                <th scope="col">{{ t('compliance.topCategories') }}</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="row in milStd882eSummary.severity_rows" :key="row.severity">
                <tr
                  class="cmp-heatmap__row"
                  :data-test="`sev-row-${row.severity}`"
                  @click="toggle(`sev-${row.severity}`)"
                >
                  <th scope="row" class="cmp-heatmap__rocket">
                    <strong>Cat {{ row.severity }}</strong>
                    <span class="cmp-heatmap__family">{{ row.name }}</span>
                  </th>
                  <td class="cmp-heatmap__num">
                    {{ row.hazard_count.toLocaleString() }}
                  </td>
                  <td class="cmp-heatmap__num">
                    {{ row.mitigated_count }} /
                    {{ row.hazard_count }}
                  </td>
                  <td
                    class="cmp-cell"
                    :class="statusClass(milStd882eRowStatus(row.status))"
                    :data-test="`sev-cell-${row.severity}`"
                    :title="`${row.status}: ${t('compliance.claimsSummary', { closed: row.closed_claims.length, deferred: row.deferred_claims.length })}`"
                  >
                    <span class="cmp-cell__symbol">{{
                      statusSymbol(milStd882eRowStatus(row.status))
                    }}</span>
                    <span class="cmp-cell__label">{{ row.status }}</span>
                  </td>
                  <td class="cmp-heatmap__categories">
                    <span
                      v-for="cat in topCategories(row.categories, 3)"
                      :key="cat.name"
                      class="cmp-category-chip"
                    >
                      {{ cat.name }} <em>{{ cat.count }}</em>
                    </span>
                  </td>
                </tr>
                <tr
                  v-if="expanded === `sev-${row.severity}`"
                  class="cmp-heatmap__detail"
                  :data-test="`sev-detail-${row.severity}`"
                >
                  <td colspan="5">
                    <div class="cmp-detail">
                      <div class="cmp-detail__group">
                        <h4>{{ row.name }}</h4>
                        <p>{{ row.description }}</p>
                      </div>
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.closedClaims') }}</h4>
                        <ul class="cmp-detail__deferred">
                          <li
                            v-for="claim in row.closed_claims"
                            :key="`sev-${row.severity}-closed-${claim}`"
                            :data-test="`sev-${row.severity}-closed-${claim}`"
                          >
                            ✓ {{ claim }}
                          </li>
                        </ul>
                      </div>
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.deferredClaims') }}</h4>
                        <ul class="cmp-detail__deferred">
                          <li
                            v-for="claim in row.deferred_claims"
                            :key="`sev-${row.severity}-def-${claim}`"
                            :data-test="`sev-${row.severity}-deferred-${claim}`"
                          >
                            ⏳ {{ claim }}
                          </li>
                        </ul>
                      </div>
                    </div>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </section>
      </template>

      <!-- ─────────────── STANAG 4404 MUNITIONS-SAFETY TAB (J-R3.10.4) ─────────────── -->
      <!-- @req SR-CMP-STANAG4404-001                                                  -->
      <template v-if="activeTab === 'stanag4404'">
        <section
          class="cmp-strip cmp-strip--stanag"
          data-test="stanag4404-strip"
        >
          <div class="cmp-strip__group">
            <h3>{{ t('compliance.ruleFamilies') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in stanag4404FamilyChips"
                :key="chip.label"
                class="cmp-chip"
                :title="chip.title"
                :data-test="`stanag-fam-${chip.label}`"
              >
                <strong>{{ chip.value.toLocaleString() }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              {{ stanag4404Summary.rule_count_total }} rules tracked across
              {{ stanag4404Summary.family_rows.length }} families
              (DM / RT / FT / SR).
            </p>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.complianceStatus') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in stanag4404StatusChips"
                :key="chip.label"
                class="cmp-chip"
                :class="chip.cls"
                :data-test="`stanag-totals-${chip.label}`"
              >
                <strong>{{ chip.value }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.srPairCoverage') }}</h3>
            <div class="cmp-chips">
              <span
                v-for="chip in stanag4404CoverageChips"
                :key="chip.label"
                class="cmp-chip"
                :class="chip.cls"
                :data-test="`stanag-cov-${chip.label.replace(' ', '-')}`"
              >
                <strong>{{ chip.value }}</strong>
                <span class="cmp-chip__label">{{ chip.label }}</span>
              </span>
            </div>
            <p class="cmp-strip__hint">
              SR pairs = rule × SR (a rule can cite multiple SRs).
              "with code" + "with test" both must equal "SR pairs"
              for a rule to auto-promote to `closed`.
            </p>
          </div>

          <div class="cmp-strip__group">
            <h3>{{ t('compliance.freshness') }}</h3>
            <p class="cmp-fresh" data-test="stanag4404-freshness">
              {{ t('compliance.generated') }}
              <strong>{{
                stanag4404Summary.freshness.generated_utc
                  ? new Date(stanag4404Summary.freshness.generated_utc).toLocaleString()
                  : 'never'
              }}</strong>
              ·
              <span
                :class="{
                  'cmp-fresh--stale': stanag4404Summary.freshness.stale,
                  'cmp-fresh--warn':
                    stanag4404Summary.freshness.stale_soft &&
                    !stanag4404Summary.freshness.stale_hard,
                }"
              >
                {{
                  stanag4404Summary.freshness.age_days !== null
                    ? `${stanag4404Summary.freshness.age_days.toFixed(1)} days old`
                    : 'unknown age'
                }}
              </span>
            </p>
            <p
              class="cmp-strip__hint cmp-dal-a-warn"
              data-test="nato-restricted-warn"
            >
              ⚠️ STANAG 4404 full rule text is NATO-restricted distribution.
              The catalog ships rule IDs + JIHAD mapping + open-source
              principle summaries; the verbatim normative text is
              intentionally placeholder. Auditors with controlled
              access can overlay the official text without rebuilding
              the mapping.
            </p>
          </div>
        </section>

        <!-- Per-family rollup -->
        <section
          class="cmp-heatmap-wrap"
          data-test="stanag4404-family-heatmap"
        >
          <h2>{{ t('compliance.perFamily') }}</h2>
          <table class="cmp-heatmap" role="grid">
            <thead>
              <tr>
                <th scope="col">{{ t('compliance.family') }}</th>
                <th scope="col">{{ t('compliance.rules') }}</th>
                <th scope="col">{{ t('compliance.closed') }}</th>
                <th scope="col">{{ t('compliance.partial') }}</th>
                <th scope="col">{{ t('compliance.deferred') }}</th>
                <th scope="col">{{ t('compliance.status') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in stanag4404Summary.family_rows"
                :key="row.family"
                class="cmp-heatmap__row"
                :data-test="`stanag-fam-row-${row.family}`"
              >
                <th scope="row" class="cmp-heatmap__rocket">
                  <strong>{{ row.family }}</strong>
                  <span class="cmp-heatmap__family">{{
                    row.family_name ||
                    STANAG4404_FAMILY_LABELS[row.family as keyof typeof STANAG4404_FAMILY_LABELS] ||
                    row.family
                  }}</span>
                </th>
                <td class="cmp-heatmap__num">{{ row.rule_count }}</td>
                <td class="cmp-heatmap__num">{{ row.status_counts.closed ?? 0 }}</td>
                <td class="cmp-heatmap__num">{{ row.status_counts.partial ?? 0 }}</td>
                <td class="cmp-heatmap__num">{{ row.status_counts.deferred ?? 0 }}</td>
                <td
                  class="cmp-cell"
                  :class="statusClass(stanag4404CellStatus(
                    (row.family_status === 'no_rules' ? 'na' : row.family_status) as Stanag4404Compliance,
                  ))"
                  :data-test="`stanag-fam-status-${row.family}`"
                >
                  <span class="cmp-cell__symbol">{{
                    statusSymbol(stanag4404CellStatus(
                      (row.family_status === 'no_rules' ? 'na' : row.family_status) as Stanag4404Compliance,
                    ))
                  }}</span>
                  <span class="cmp-cell__label">{{ row.family_status }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </section>

        <!-- Per-rule heatmap -->
        <section
          class="cmp-heatmap-wrap"
          data-test="stanag4404-rule-heatmap"
        >
          <h2>Per-rule compliance ({{ stanag4404Summary.rule_count_total }} rules)</h2>
          <table class="cmp-heatmap" role="grid">
            <thead>
              <tr>
                <th scope="col">{{ t('compliance.rule') }}</th>
                <th scope="col">{{ t('compliance.clause') }}</th>
                <th scope="col">{{ t('compliance.cmpTitle') }}</th>
                <th scope="col">DAL</th>
                <th scope="col">{{ t('compliance.srPairs') }}</th>
                <th scope="col">{{ t('compliance.complianceCol') }}</th>
              </tr>
            </thead>
            <tbody>
              <template
                v-for="row in stanag4404Summary.rule_records"
                :key="row.id"
              >
                <tr
                  class="cmp-heatmap__row"
                  :data-test="`stanag-rule-row-${row.id}`"
                  @click="toggle(`stanag-${row.id}`)"
                >
                  <th scope="row" class="cmp-heatmap__rocket">
                    <strong>{{ row.id }}</strong>
                    <span class="cmp-heatmap__family">{{ row.family_name }}</span>
                  </th>
                  <td class="cmp-heatmap__num">§{{ row.clause }}</td>
                  <td class="cmp-heatmap__categories">{{ row.title }}</td>
                  <td class="cmp-heatmap__num">{{ row.dal }}</td>
                  <td class="cmp-heatmap__num">
                    {{ row.sr_with_code }}/{{ row.sr_with_test }}/{{ row.sr_total }}
                  </td>
                  <td
                    class="cmp-cell"
                    :class="statusClass(stanag4404CellStatus(row.compliance))"
                    :data-test="`stanag-rule-status-${row.id}`"
                    :title="`hint=${row.compliance_hint}, actual=${row.compliance}`"
                  >
                    <span class="cmp-cell__symbol">{{
                      statusSymbol(stanag4404CellStatus(row.compliance))
                    }}</span>
                    <span class="cmp-cell__label">{{ row.compliance }}</span>
                  </td>
                </tr>
                <tr
                  v-if="expanded === `stanag-${row.id}`"
                  class="cmp-heatmap__detail"
                  :data-test="`stanag-rule-detail-${row.id}`"
                >
                  <td colspan="6">
                    <div class="cmp-detail">
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.principle') }}</h4>
                        <p>{{ row.principle }}</p>
                      </div>
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.linkedSrs') }}</h4>
                        <ul class="cmp-detail__deferred">
                          <li
                            v-for="sr in row.srs"
                            :key="`${row.id}-${sr}`"
                          >
                            {{ sr }}
                          </li>
                          <li v-if="row.srs.length === 0">
                            <em>(no SRs linked yet — rule deferred)</em>
                          </li>
                        </ul>
                      </div>
                      <div class="cmp-detail__group">
                        <h4>{{ t('compliance.notes') }}</h4>
                        <p>{{ row.notes }}</p>
                      </div>
                    </div>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </section>
      </template>

      <!-- ──────────────── Tier 1.9 — TRACEABILITY TAB ──────────────── -->
      <!-- @req SR-TRACEABILITY-001                                    -->
      <template v-if="activeTab === 'traceability'">
        <TraceabilityPanel data-test="traceability-tab" />
      </template>
    </template>
  </main>
</template>

<style scoped>
.cmp-page {
  max-width: 1280px;
  margin: 0 auto;
  padding: 24px;
  font-family: system-ui, sans-serif;
  color: #1f2937;
}

.cmp-header h1 {
  margin: 0 0 6px;
  font-size: 24px;
  font-weight: 600;
}
.cmp-subtitle {
  margin: 0 0 24px;
  color: #6b7280;
  font-size: 14px;
}

.cmp-loading,
.cmp-error {
  padding: 24px;
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}
.cmp-error {
  background: #fef2f2;
  border-color: #fecaca;
}

.cmp-tabs {
  display: flex;
  gap: 4px;
  margin-bottom: 20px;
  border-bottom: 1px solid #e5e7eb;
}
.cmp-tab {
  padding: 8px 16px;
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  color: #6b7280;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}
.cmp-tab:hover {
  color: #374151;
}
.cmp-tab--active {
  color: #1f2937;
  border-bottom-color: #1f2937;
  font-weight: 600;
}

.cmp-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 16px;
  margin-bottom: 24px;
}
.cmp-strip__group h3 {
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 600;
  color: #6b7280;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.cmp-strip__hint {
  margin: 8px 0 0;
  font-size: 12px;
  color: #9ca3af;
}

.cmp-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.cmp-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 6px 10px;
  background: #f3f4f6;
  border: 1px solid #e5e7eb;
  border-radius: 999px;
  font-size: 13px;
}
.cmp-chip strong {
  font-variant-numeric: tabular-nums;
}
.cmp-chip__label {
  color: #6b7280;
  font-size: 12px;
}
.cmp-totals--closed {
  background: #d1fae5;
  border-color: #6ee7b7;
}
.cmp-totals--partial {
  background: #fef3c7;
  border-color: #fcd34d;
}
.cmp-totals--deferred {
  background: #e0e7ff;
  border-color: #a5b4fc;
}

.cmp-fresh {
  margin: 0;
  font-size: 13px;
}
.cmp-fresh--warn {
  color: #b45309;
  font-weight: 600;
}
.cmp-fresh--stale {
  color: #b91c1c;
  font-weight: 600;
}

.cmp-standards {
  margin-bottom: 24px;
}
.cmp-standards h2 {
  margin: 0 0 12px;
  font-size: 16px;
  font-weight: 600;
}
.cmp-standards__list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
}
.cmp-standards__item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #ffffff;
  font-size: 13px;
}
.cmp-standards__item--ok {
  border-color: #6ee7b7;
}
.cmp-standards__item--pending {
  border-color: #d1d5db;
  background: #f9fafb;
  color: #6b7280;
}
.cmp-standards__status {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #6b7280;
}
.cmp-standards__meta {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: #6b7280;
}

.cmp-heatmap-wrap h2 {
  margin: 0 0 12px;
  font-size: 16px;
  font-weight: 600;
}
.cmp-heatmap {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.cmp-heatmap th,
.cmp-heatmap td {
  padding: 10px 12px;
  border: 1px solid #e5e7eb;
  text-align: left;
}
.cmp-heatmap thead th {
  background: #f9fafb;
  font-weight: 600;
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #6b7280;
}
.cmp-heatmap__row {
  cursor: pointer;
}
.cmp-heatmap__row:hover {
  background: #f9fafb;
}
.cmp-heatmap__rocket {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.cmp-heatmap__family {
  font-size: 11px;
  color: #6b7280;
  font-weight: 400;
}
.cmp-heatmap__num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.cmp-heatmap__num--high {
  color: #b45309;
  font-weight: 600;
}

.cmp-cell {
  text-align: center;
  font-variant-numeric: tabular-nums;
}
.cmp-cell__symbol {
  display: block;
  font-size: 18px;
  line-height: 1;
}
.cmp-cell__label {
  display: block;
  font-size: 10px;
  color: inherit;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  margin-top: 2px;
}
.cmp-cell--closed {
  background: #d1fae5;
  color: #065f46;
}
.cmp-cell--partial {
  background: #fef3c7;
  color: #92400e;
}
.cmp-cell--deferred {
  background: #e0e7ff;
  color: #3730a3;
}

.cmp-heatmap__detail td {
  background: #fdfdfd;
}
.cmp-detail {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px;
}
.cmp-detail__group h4 {
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 600;
  color: #6b7280;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.cmp-detail__group p {
  margin: 0 0 8px;
  font-size: 13px;
}
.cmp-detail__group dl {
  margin: 0;
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 4px 12px;
  font-size: 12px;
}
.cmp-detail__group dt {
  color: #6b7280;
}
.cmp-detail__group dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}
.cmp-detail__caps,
.cmp-detail__deferred {
  list-style: none;
  margin: 0;
  padding: 0;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.cmp-detail__block {
  color: #6b7280;
  font-size: 11px;
}

.cmp-btn {
  padding: 8px 16px;
  background: #1f2937;
  color: white;
  border: 0;
  border-radius: 6px;
  font-size: 13px;
  cursor: pointer;
}

/* ─── DO-178C-specific styles ─────────────────────────────── */
.cmp-dal-a-warn {
  color: #b45309 !important;
  font-weight: 500;
}
.cmp-heatmap__categories {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.cmp-category-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 2px 8px;
  background: #f3f4f6;
  border: 1px solid #e5e7eb;
  border-radius: 999px;
  font-size: 11px;
  color: #4b5563;
}
.cmp-category-chip em {
  font-style: normal;
  font-variant-numeric: tabular-nums;
  color: #1f2937;
  font-weight: 600;
}
.cmp-heatmap__summary {
  font-size: 12px;
  color: #4b5563;
  max-width: 280px;
}
.cmp-cell--na {
  background: #f9fafb;
  color: #d1d5db;
}
.cmp-cell--applies {
  min-width: 48px;
}
.cmp-detail__group--wide {
  grid-column: span 2;
}
.cmp-detail__path {
  font-family: 'JetBrains Mono', ui-monospace, monospace;
  font-size: 11px;
  color: #4b5563;
  word-break: break-all;
  margin: 0;
}

/* ─── J-AUH Phase 5 — signing-mode timeline widget ───────────────── */
.cmp-signing-mode {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 16px;
  margin-bottom: 16px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
}
.cmp-signing-mode__head {
  display: flex;
  align-items: baseline;
  gap: 12px;
}
.cmp-signing-mode__title {
  font-size: 14px;
  font-weight: 600;
  color: #1f2937;
  margin: 0;
}
.cmp-signing-mode__hint {
  font-size: 12px;
  color: #6b7280;
  margin: 0;
}
.cmp-signing-mode__chips {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.cmp-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  border: 1px solid transparent;
}
.cmp-chip__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.cmp-chip strong {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.cmp-chip--green {
  background: #ecfdf5;
  border-color: #a7f3d0;
  color: #065f46;
}
.cmp-chip--green .cmp-chip__dot { background: #10b981; }
.cmp-chip--yellow {
  background: #fffbeb;
  border-color: #fde68a;
  color: #92400e;
}
.cmp-chip--yellow .cmp-chip__dot { background: #f59e0b; }
.cmp-chip--red {
  background: #fef2f2;
  border-color: #fecaca;
  color: #991b1b;
}
.cmp-chip--red .cmp-chip__dot { background: #ef4444; }
.cmp-signing-mode__warn {
  margin: 0;
  padding: 6px 10px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 4px;
  color: #991b1b;
  font-size: 12px;
}
.cmp-signing-mode__warn code {
  font-family: 'JetBrains Mono', ui-monospace, monospace;
  font-size: 11px;
  background: rgba(0, 0, 0, 0.05);
  padding: 1px 4px;
  border-radius: 3px;
}
</style>
