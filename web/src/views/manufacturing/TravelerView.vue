<template>
  <section data-testid="traveler-view" class="traveler-view">
    <header class="traveler-header">
      <h1>{{ t('traveler.title') }}</h1>
      <p class="subtitle">
        {{ t('traveler.subtitlePre') }}<code>/api/manufacturing/*</code>{{ t('traveler.subtitleMid') }}<code>tools/atp_runner.py</code>{{ t('traveler.subtitlePost') }}
      </p>
      <button
        type="button"
        class="refresh-btn"
        data-testid="traveler-refresh"
        :disabled="loading"
        @click="loadList"
      >
        {{ loading ? t('traveler.loading') : t('traveler.refresh') }}
      </button>
    </header>

    <p
      v-if="error"
      class="error-banner"
      data-testid="traveler-error"
    >
      {{ error }}
      <button type="button" class="retry-btn" @click="loadList">
        {{ t('traveler.retry') }}
      </button>
    </p>

    <div v-if="loading && !list" class="loading-banner" data-testid="traveler-loading">
      {{ t('traveler.loadingList') }}
    </div>

    <div
      v-else-if="list && list.total === 0"
      class="empty-banner"
      data-testid="traveler-empty"
    >
      {{ t('traveler.emptyPre') }}<code>POST /api/manufacturing/serialize</code>{{ t('traveler.emptyPost') }}
    </div>

    <div
      v-else-if="list"
      class="grid-wrap"
      data-testid="traveler-grid"
    >
      <table class="traveler-grid">
        <thead>
          <tr>
            <th>{{ t('traveler.serial') }}</th>
            <th>{{ t('traveler.kind') }}</th>
            <th>{{ t('traveler.vendorSerial') }}</th>
            <th>{{ t('traveler.state') }}</th>
            <th>{{ t('traveler.events') }}</th>
            <th>{{ t('traveler.lastEvent') }}</th>
            <th>{{ t('traveler.receivedAt') }}</th>
            <th>{{ t('traveler.detail') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="unit in list.units"
            :key="unit.jihad_serial"
            :data-testid="`traveler-row-${unit.jihad_serial}`"
          >
            <td><code>{{ unit.jihad_serial }}</code></td>
            <td>{{ unitKindLabel(unit.unit_kind) }}</td>
            <td><code>{{ unit.vendor_serial || '—' }}</code></td>
            <td>
              <span :class="stateClass(unit.current_state)">
                {{ stateLabel(unit.current_state) }}
              </span>
            </td>
            <td class="num">{{ unit.event_count }}</td>
            <td>
              {{ unit.last_event_action }}<br>
              <small>{{ formatTimestamp(unit.last_event_at) }}</small>
            </td>
            <td><small>{{ formatTimestamp(unit.received_at) }}</small></td>
            <td>
              <button
                type="button"
                class="detail-btn"
                :data-testid="`traveler-open-${unit.jihad_serial}`"
                @click="openDetail(unit.jihad_serial)"
              >
                {{ t('traveler.open') }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Detail drawer -->
    <aside
      v-if="detailVisible && detail"
      class="detail-drawer"
      data-testid="traveler-detail"
    >
      <header class="detail-header">
        <h2>
          <code>{{ detail.jihad_serial }}</code>
          <span :class="stateClass(detail.current_state)">
            {{ stateLabel(detail.current_state) }}
          </span>
        </h2>
        <button
          type="button"
          class="close-btn"
          data-testid="traveler-detail-close"
          @click="closeDetail"
        >
          ✕
        </button>
      </header>

      <dl class="detail-meta">
        <dt>{{ t('traveler.unitKind') }}</dt><dd>{{ unitKindLabel(detail.unit_kind) }}</dd>
        <dt>{{ t('traveler.vendorSerial') }}</dt><dd><code>{{ detail.vendor_serial || '—' }}</code></dd>
        <dt>{{ t('traveler.pcbRevision') }}</dt><dd>{{ detail.pcb_revision || '—' }}</dd>
        <dt>{{ t('traveler.firmwareLock') }}</dt><dd><code>{{ detail.firmware_lock || '—' }}</code></dd>
        <dt>{{ t('traveler.receivedBy') }}</dt><dd>{{ detail.received_by }}</dd>
        <dt>{{ t('traveler.receivedAt') }}</dt><dd><small>{{ formatTimestamp(detail.received_at) }}</small></dd>
        <dt>{{ t('traveler.bomHash') }}</dt>
        <dd>
          <code v-if="detail.bom_csv_sha256">{{ detail.bom_csv_sha256.slice(0, 12) }}…</code>
          <span v-else>—</span>
        </dd>
        <dt>{{ t('traveler.minorFailures') }}</dt><dd>{{ detail.minor_failure_count }}</dd>
      </dl>

      <h3>{{ t('traveler.auditChain', { n: detail.rows.length }) }}</h3>
      <ol class="chain-list" data-testid="traveler-chain">
        <li
          v-for="row in detail.rows"
          :key="row.entry_hash"
          :data-testid="`chain-row-${row.seq}`"
          class="chain-row"
        >
          <header>
            <code class="seq">#{{ row.seq }}</code>
            <span class="action">{{ row.action }}</span>
            <small>{{ formatTimestamp(row.timestamp) }}</small>
            <small>{{ t('traveler.actorColon') }} {{ row.actor }}</small>
          </header>
          <p v-if="row.notes" class="notes">{{ row.notes }}</p>
          <pre v-if="hasPayload(row)" class="payload">{{ formatPayload(row.payload) }}</pre>
          <p class="hashes">
            <small>{{ t('traveler.prev') }} <code>{{ row.prev_hash.slice(0, 8) }}…</code></small>
            <small>{{ t('traveler.entry') }} <code>{{ row.entry_hash.slice(0, 8) }}…</code></small>
          </p>
        </li>
      </ol>
    </aside>
  </section>
</template>

<script setup lang="ts">
/**
 * J-R2.8.7 — Manufacturing Traveler view (read-only over /api/manufacturing/*).
 * @req SR-MAN-003
 */
import { ref, onMounted } from 'vue'
import { t } from '@/i18n/useI18n'
import {
  fetchTravelersList,
  fetchTravelerHistory,
  stateClass,
  stateLabel,
  UNIT_KIND_LABELS,
  type TravelersListResponse,
  type TravelerHistory,
  type TravelerRow,
} from '@/api/manufacturing'

const list = ref<TravelersListResponse | null>(null)
const detail = ref<TravelerHistory | null>(null)
const detailVisible = ref(false)
const loading = ref(false)
const error = ref<string | null>(null)

async function loadList(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    list.value = await fetchTravelersList()
  } catch (e) {
    error.value = t('traveler.failedLoad', { e: formatError(e) })
  } finally {
    loading.value = false
  }
}

async function openDetail(jihad_serial: string): Promise<void> {
  loading.value = true
  error.value = null
  try {
    detail.value = await fetchTravelerHistory(jihad_serial)
    detailVisible.value = true
  } catch (e) {
    error.value = t('traveler.failedLoadSerial', { serial: jihad_serial, e: formatError(e) })
  } finally {
    loading.value = false
  }
}

function closeDetail(): void {
  detailVisible.value = false
}

function unitKindLabel(kind: string): string {
  return (UNIT_KIND_LABELS as Record<string, string>)[kind] ?? kind
}

function hasPayload(row: TravelerRow): boolean {
  return !!row.payload && Object.keys(row.payload).length > 0
}

function formatPayload(payload: Record<string, unknown>): string {
  return JSON.stringify(payload, null, 2)
}

function formatTimestamp(ts: string): string {
  if (!ts) return '—'
  try {
    const d = new Date(ts)
    if (isNaN(d.getTime())) return ts
    return d.toISOString().replace('T', ' ').replace(/\.\d{3}Z$/, ' UTC')
  } catch {
    return ts
  }
}

function formatError(e: unknown): string {
  if (e instanceof Error) return e.message
  return String(e)
}

onMounted(() => {
  loadList()
})
</script>

<style scoped>
.traveler-view {
  padding: 1.5rem;
  font-family: var(--font-sans, system-ui);
  color: var(--text, #1f2937);
}

.traveler-header {
  display: flex;
  flex-wrap: wrap;
  gap: 1rem;
  align-items: baseline;
  margin-bottom: 1.5rem;
}
.traveler-header h1 {
  margin: 0;
  font-size: 1.5rem;
}
.subtitle {
  flex: 1;
  margin: 0;
  color: var(--muted, #6b7280);
  font-size: 0.875rem;
}
.refresh-btn,
.retry-btn,
.detail-btn,
.close-btn {
  background: var(--btn-bg, #1d4ed8);
  color: white;
  border: 0;
  padding: 0.4rem 0.85rem;
  border-radius: 0.375rem;
  font-size: 0.875rem;
  cursor: pointer;
}
.refresh-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.close-btn {
  background: transparent;
  color: var(--muted, #6b7280);
  padding: 0.2rem 0.5rem;
}

.error-banner {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
  padding: 0.75rem 1rem;
  border-radius: 0.375rem;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.loading-banner,
.empty-banner {
  background: #f3f4f6;
  padding: 1rem;
  border-radius: 0.375rem;
  text-align: center;
  color: var(--muted, #6b7280);
}

.grid-wrap {
  overflow-x: auto;
}
table.traveler-grid {
  width: 100%;
  border-collapse: collapse;
  background: white;
  font-size: 0.875rem;
}
table.traveler-grid th,
table.traveler-grid td {
  padding: 0.5rem 0.75rem;
  text-align: left;
  border-bottom: 1px solid #e5e7eb;
}
table.traveler-grid th {
  background: #f9fafb;
  font-weight: 600;
}
td.num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.state-pill {
  display: inline-block;
  padding: 0.125rem 0.5rem;
  border-radius: 9999px;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.025em;
}
.state-in-progress { background: #dbeafe; color: #1e3a8a; }
.state-quarantined { background: #fee2e2; color: #991b1b; }
.state-shipped     { background: #d1fae5; color: #065f46; }
.state-scrapped    { background: #e5e7eb; color: #374151; }

.detail-drawer {
  position: fixed;
  right: 0;
  top: 0;
  bottom: 0;
  width: min(560px, 100vw);
  background: white;
  box-shadow: -8px 0 24px rgba(0, 0, 0, 0.08);
  padding: 1.5rem;
  overflow-y: auto;
  z-index: 50;
}
.detail-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
}
.detail-header h2 {
  margin: 0;
  font-size: 1.125rem;
  display: flex;
  gap: 0.5rem;
  align-items: center;
}
.detail-meta {
  display: grid;
  grid-template-columns: 9rem 1fr;
  gap: 0.4rem 0.75rem;
  margin: 1rem 0;
  font-size: 0.875rem;
}
.detail-meta dt {
  font-weight: 600;
  color: var(--muted, #6b7280);
}
.detail-meta dd {
  margin: 0;
}

.chain-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}
.chain-row {
  border: 1px solid #e5e7eb;
  border-radius: 0.375rem;
  padding: 0.6rem 0.75rem;
}
.chain-row header {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.chain-row .seq { color: var(--muted, #6b7280); }
.chain-row .action {
  background: #ede9fe;
  color: #5b21b6;
  padding: 0.1rem 0.5rem;
  border-radius: 0.25rem;
  font-size: 0.75rem;
  font-weight: 600;
}
.chain-row .notes {
  margin: 0.5rem 0 0;
  font-size: 0.875rem;
}
.chain-row pre.payload {
  margin: 0.5rem 0 0;
  font-size: 0.75rem;
  background: #f9fafb;
  padding: 0.5rem;
  border-radius: 0.25rem;
  overflow-x: auto;
}
.chain-row .hashes {
  margin: 0.5rem 0 0;
  display: flex;
  gap: 1rem;
  color: var(--muted, #6b7280);
}
</style>
