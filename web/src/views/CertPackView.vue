<script setup lang="ts">
/**
 * R3.12 — Historical certification-pack archive (`/cert-pack`).
 *
 * Phase 0B containment preserves only browse, manifest inspection and
 * download for existing v2-era records. It deliberately has no producer.
 *
 * @req SR-UX-CERT-EXPORT-001
 */
import { onMounted, ref } from 'vue'
import {
  Archive,
  Download,
  FileText,
  RefreshCcw,
  ShieldCheck,
} from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import {
  fetchCertPackArchive,
  fetchCertPackManifest,
  fetchCertPackPdf,
  listCertPacks,
  type CertPackListEntry,
  type CertPackManifest,
} from '@/api/certPack'

// ─────────────────────────────────────────────────────────────────────
// State
// ─────────────────────────────────────────────────────────────────────

const listLoading = ref(false)
const listError = ref<string | null>(null)
const bundles = ref<CertPackListEntry[]>([])

const manifestArtifactId = ref<string | null>(null)
const manifestData = ref<CertPackManifest | null>(null)
const manifestError = ref<string | null>(null)
const downloadingArtifactId = ref<string | null>(null)
const downloadError = ref<string | null>(null)

function fmtKB(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return '—'
  return n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`
}

function fmtTime(iso: string): string {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

// ─────────────────────────────────────────────────────────────────────
// Actions
// ─────────────────────────────────────────────────────────────────────

async function refreshList() {
  listLoading.value = true
  listError.value = null
  try {
    const res = await listCertPacks()
    bundles.value = res.bundles
  } catch (e) {
    listError.value = e instanceof Error ? e.message : String(e)
    bundles.value = []
  } finally {
    listLoading.value = false
  }
}

async function showManifest(artifactId: string) {
  manifestArtifactId.value = artifactId
  manifestData.value = null
  manifestError.value = null
  try {
    manifestData.value = await fetchCertPackManifest(artifactId)
  } catch (e) {
    manifestError.value = e instanceof Error ? e.message : String(e)
  }
}

function closeManifest() {
  manifestArtifactId.value = null
  manifestData.value = null
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

async function downloadArchive(bundle: CertPackListEntry) {
  downloadingArtifactId.value = bundle.artifact_id
  downloadError.value = null
  try {
    saveBlob(
      await fetchCertPackArchive(bundle.artifact_id),
      `${bundle.artifact_id}.zip`,
    )
  } catch (e) {
    downloadError.value = e instanceof Error ? e.message : String(e)
  } finally {
    downloadingArtifactId.value = null
  }
}

async function downloadPdf(bundle: CertPackListEntry) {
  downloadingArtifactId.value = bundle.artifact_id
  downloadError.value = null
  try {
    saveBlob(
      await fetchCertPackPdf(bundle.artifact_id),
      `${bundle.artifact_id}-report.pdf`,
    )
  } catch (e) {
    downloadError.value = e instanceof Error ? e.message : String(e)
  } finally {
    downloadingArtifactId.value = null
  }
}

onMounted(() => {
  refreshList()
})
</script>

<template>
  <div
    class="mx-auto max-w-6xl space-y-6 p-6 text-sm text-slate-100"
    data-testid="cert-pack-view"
  >
    <header class="space-y-2">
      <h1 class="flex items-center gap-2 text-2xl font-semibold">
        <ShieldCheck class="h-6 w-6 text-emerald-300" />
        {{ t('certPackView.title') }}
      </h1>
      <p class="text-slate-400">
        {{ t('certPackView.subtitle') }}
      </p>
    </header>

    <!-- Phase 0B containment: archive access only; no v2 producer. -->
    <section
      class="flex items-start gap-3 rounded-lg border border-amber-700/70 bg-amber-950/20 p-4"
      data-testid="cert-pack-history-only-notice"
      role="status"
    >
      <Archive class="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
      <div class="space-y-1">
        <h2 class="font-semibold text-amber-100">
          {{ t('certPackView.historyOnlyTitle') }}
        </h2>
        <p class="max-w-3xl text-xs leading-5 text-amber-100/75">
          {{ t('certPackView.historyOnlyBody') }}
        </p>
      </div>
    </section>

    <!-- ── Bundle list ──────────────────────────────────────────── -->
    <section
      class="space-y-3 rounded-lg border border-slate-700 bg-slate-900/40 p-4"
      data-testid="cert-pack-list"
    >
      <header class="flex items-center justify-between gap-3">
        <h2 class="text-base font-semibold">{{ t('certPackView.existingPacks') }}</h2>
        <div class="flex items-center gap-3">
          <span class="text-xs text-slate-400">
            {{ t('certPackView.bundleCount', { n: bundles.length }) }}
          </span>
          <button
            type="button"
            class="inline-flex items-center gap-2 rounded border border-slate-600 px-3 py-2 text-xs text-slate-200 hover:bg-slate-800"
            data-testid="cert-pack-refresh-btn"
            @click="refreshList"
          >
            <RefreshCcw class="h-3 w-3" />
            {{ t('certPackView.refreshList') }}
          </button>
        </div>
      </header>

      <div
        v-if="downloadError"
        class="rounded border border-rose-700 bg-rose-900/20 p-2 text-xs text-rose-200"
        data-testid="cert-pack-download-error"
      >
        {{ downloadError }}
      </div>
      <div
        v-if="listLoading"
        class="text-xs italic text-slate-400"
        data-testid="cert-pack-list-loading"
      >
        {{ t('certPackView.loading') }}
      </div>
      <div
        v-else-if="listError"
        class="rounded border border-rose-700 bg-rose-900/20 p-2 text-xs text-rose-200"
        data-testid="cert-pack-list-error"
      >
        {{ listError }}
      </div>
      <div
        v-else-if="bundles.length === 0"
        class="rounded border border-slate-700 bg-slate-800/40 p-3 text-xs text-slate-400"
        data-testid="cert-pack-list-empty"
      >
        {{ t('certPackView.emptyList') }}
      </div>
      <table
        v-else
        class="w-full text-left text-xs"
        data-testid="cert-pack-list-table"
      >
        <thead class="text-slate-400">
          <tr>
            <th class="py-1">{{ t('certPackView.thArtifact') }}</th>
            <th class="py-1">{{ t('certPackView.thProject') }}</th>
            <th class="py-1">{{ t('certPackView.thGenerated') }}</th>
            <th class="py-1">{{ t('certPackView.thSections') }}</th>
            <th class="py-1">{{ t('certPackView.thStandards') }}</th>
            <th class="py-1">{{ t('certPackView.thPdfa') }}</th>
            <th class="py-1">{{ t('certPackView.thSize') }}</th>
            <th class="py-1 text-right">{{ t('certPackView.thActions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="b in bundles"
            :key="b.artifact_id"
            class="border-t border-slate-800"
            :data-testid="`cert-pack-row-${b.artifact_id}`"
          >
            <td class="py-1 font-mono text-slate-200">{{ b.artifact_id }}</td>
            <td class="py-1 text-slate-300">{{ b.project }}</td>
            <td class="py-1 text-slate-300">{{ fmtTime(b.generated_at) }}</td>
            <td class="py-1 font-mono text-slate-300">
              {{ t('certPackView.sectionsCell', { inc: b.sections_included, signed: b.sections_signed }) }}
            </td>
            <td class="py-1 text-slate-300">
              {{ b.standards.join(', ') || '—' }}
            </td>
            <td
              class="py-1 text-slate-300"
              :data-testid="`cert-pack-pdfa-cell-${b.artifact_id}`"
            >
              <span
                v-if="b.has_pdfa"
                class="inline-flex items-center gap-1 rounded bg-sky-900/40 px-1.5 py-0.5 text-sky-200"
              >
                <FileText class="h-3 w-3" /> 1b
              </span>
              <span v-else class="text-slate-500">—</span>
            </td>
            <td class="py-1 font-mono text-slate-300">{{ fmtKB(b.size_bytes) }}</td>
            <td class="py-1 text-right">
              <button
                type="button"
                class="mr-2 inline-flex items-center gap-1 text-slate-300 underline hover:text-slate-100"
                :data-testid="`cert-pack-manifest-btn-${b.artifact_id}`"
                @click="showManifest(b.artifact_id)"
              >
                <FileText class="h-3 w-3" /> {{ t('certPackView.manifest') }}
              </button>
              <button
                type="button"
                class="mr-2 inline-flex items-center gap-1 text-emerald-300 underline hover:text-emerald-100"
                :disabled="downloadingArtifactId === b.artifact_id"
                :data-testid="`cert-pack-download-btn-${b.artifact_id}`"
                @click="downloadArchive(b)"
              >
                <Archive class="h-3 w-3" /> {{ t('certPackView.zip') }}
              </button>
              <button
                v-if="b.has_pdfa"
                type="button"
                class="inline-flex items-center gap-1 text-sky-300 underline hover:text-sky-100"
                :disabled="downloadingArtifactId === b.artifact_id"
                :data-testid="`cert-pack-pdf-btn-${b.artifact_id}`"
                @click="downloadPdf(b)"
              >
                <Download class="h-3 w-3" /> {{ t('certPackView.pdfa') }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- ── Manifest viewer ─────────────────────────────────────── -->
    <section
      v-if="manifestArtifactId"
      class="space-y-3 rounded-lg border border-sky-700 bg-sky-900/20 p-4"
      data-testid="cert-pack-manifest-panel"
    >
      <header class="flex items-center justify-between">
        <h2 class="text-base font-semibold">
          {{ t('certPackView.manifestTitle') }} <span class="font-mono text-sky-200">{{ manifestArtifactId }}</span>
        </h2>
        <button
          type="button"
          class="rounded border border-slate-600 px-2 py-1 text-xs text-slate-200 hover:bg-slate-800"
          data-testid="cert-pack-manifest-close"
          @click="closeManifest"
        >
          {{ t('certPackView.close') }}
        </button>
      </header>
      <div
        v-if="manifestError"
        class="rounded border border-rose-700 bg-rose-900/20 p-2 text-xs text-rose-200"
        data-testid="cert-pack-manifest-error"
      >
        {{ manifestError }}
      </div>
      <pre
        v-else-if="manifestData"
        class="max-h-96 overflow-auto rounded border border-slate-700 bg-slate-900 p-3 font-mono text-[10px] text-slate-200"
        data-testid="cert-pack-manifest-json"
      >{{ JSON.stringify(manifestData, null, 2) }}</pre>
      <div
        v-else
        class="text-xs italic text-slate-400"
        data-testid="cert-pack-manifest-loading"
      >
        {{ t('certPackView.loadingManifest') }}
      </div>
    </section>
  </div>
</template>
