<script setup lang="ts">
/**
 * J-GNC-LIVE-LAB.TELEM-REF — MCAP reference picker dialog.
 *
 * Controlled modal that lists MCAP archives from `mcapApi.listArchives()`
 * and hands the operator's selection to
 * `useGncLiveComparison.loadReferenceFromMcap()`.
 *
 * Why a dialog (not an inline expand):
 *
 *   * The header is already dense with KPIs + the source toggle.
 *     Pushing a 200-row table into the same column hurts the operator's
 *     ability to see the chart while picking (Rule #94 cognitive
 *     load).
 *   * Dialogs make CANCEL the no-op (no reference change), which
 *     matches the operator's expectation when browsing archives
 *     ("just looking" should not commit).
 *
 * Lifecycle contract (mirrors `SaveScenarioDialog`, Rule #23):
 *
 *   * Parent controls `open`; the dialog only emits `close` and
 *     `loaded`.
 *   * On the open→true transition, the archive list re-fetches so
 *     newly-recorded archives appear without a page reload.
 *   * Selection is local until the operator clicks Load. Cancel does
 *     not mutate the comparison store.
 *
 * Failure surfacing (Rule #13):
 *
 *   * List fetch failure → inline error replaces the table.
 *   * Per-archive load failure (e.g. wrong topic) → inline error
 *     under the action row, archive list stays visible so the
 *     operator can pick another one without re-opening the dialog.
 *
 * Accessibility:
 *
 *   * role="dialog" + aria-modal + aria-labelledby.
 *   * Escape dismisses (same handler shape as SaveScenarioDialog).
 *   * Cancel button always present; backdrop click is intentionally
 *     not a dismiss path (avoids accidental loss of inline error
 *     context after a failed load).
 *
 * @req Rule #1 Rule #13 Rule #23 Rule #36 Rule #38 Rule #94
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { X, FileText, Upload } from 'lucide-vue-next'

import * as mcapApi from '@/api/mcap'
import { t } from '@/i18n/useI18n'
import { useGncLiveComparison } from '@/stores/useGncLiveComparison'

interface Props {
  open: boolean
}
const props = defineProps<Props>()
const emit = defineEmits<{
  close: []
  /** Operator successfully imported the archive → caller can close. */
  loaded: [archiveId: string]
}>()

const lab = useGncLiveComparison()

// ── List state ────────────────────────────────────────────────────
const archives = ref<mcapApi.ArchiveSummary[]>([])
const listing = ref<boolean>(false)
const listError = ref<string | null>(null)

// ── Per-import state ──────────────────────────────────────────────
const selectedId = ref<string | null>(null)
const loadError = ref<string | null>(null)

// ── File upload state ────────────────────────────────────────────
const fileInput = ref<HTMLInputElement | null>(null)
const uploading = ref<boolean>(false)
const uploadError = ref<string | null>(null)

function triggerFileSelect(): void {
  fileInput.value?.click()
}

async function onFileSelected(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  // Reset the input so the same file can be re-selected
  input.value = ''

  uploading.value = true
  uploadError.value = null
  loadError.value = null
  try {
    const summary = await mcapApi.uploadFile(file)
    // Re-fetch the list so the new archive appears
    await fetchList()
    // Auto-select the newly uploaded archive
    selectedId.value = summary.archive_id
  } catch (err) {
    uploadError.value = err instanceof Error ? err.message : String(err)
  } finally {
    uploading.value = false
  }
}

async function fetchList(): Promise<void> {
  listing.value = true
  listError.value = null
  loadError.value = null
  try {
    const { archives: rows } = await mcapApi.listArchives()
    // Sort by created_at descending — operators look for the newest
    // run first. Falls back to label sort when timestamps tie.
    archives.value = [...rows].sort((a, b) => {
      const ta = a.created_at || ''
      const tb = b.created_at || ''
      if (ta !== tb) return tb.localeCompare(ta)
      return (a.label || '').localeCompare(b.label || '')
    })
  } catch (err) {
    listError.value = err instanceof Error ? err.message : String(err)
    archives.value = []
  } finally {
    listing.value = false
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      selectedId.value = null
      loadError.value = null
      void fetchList()
    }
  },
  // immediate so a parent that mounts with open=true (e.g. unit tests
  // OR a deep-link that lands on this dialog) populates the list on
  // the first paint instead of waiting for a no-op transition.
  { immediate: true },
)

// ── Escape-to-close (same pattern as SaveScenarioDialog) ──────────
function onDocKey(e: KeyboardEvent): void {
  if (props.open && e.key === 'Escape') {
    e.preventDefault()
    emit('close')
  }
}
onMounted(() => document.addEventListener('keydown', onDocKey))
onUnmounted(() => document.removeEventListener('keydown', onDocKey))

// ── Import action ────────────────────────────────────────────────
async function loadSelected(): Promise<void> {
  const id = selectedId.value
  if (!id) return
  loadError.value = null
  try {
    await lab.loadReferenceFromMcap(id)
    emit('loaded', id)
  } catch (err) {
    // Surface verbatim (the adapter formats useful messages — index,
    // missing field, topic name). The dialog stays open so the
    // operator can pick a different archive without re-entering.
    loadError.value = err instanceof Error ? err.message : String(err)
  }
}

// ── Display helpers ───────────────────────────────────────────────
function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—'
  // ISO 2026-01-01T12:34:56Z → 2026-01-01 12:34 (drop seconds + zone)
  return iso.length >= 16 ? iso.slice(0, 16).replace('T', ' ') : iso
}

const hasArchives = computed<boolean>(() => archives.value.length > 0)
const isImporting = computed<boolean>(() => lab.loadingReference)
const canLoad = computed<boolean>(
  () => selectedId.value !== null && !isImporting.value,
)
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
      aria-labelledby="mcap-picker-title"
      data-rule94-surface="mcap-reference-picker"
      data-testid="mcap-picker-dialog"
    >
      <div
        class="flex w-full max-w-2xl flex-col overflow-hidden rounded-lg border border-line bg-graphite-surface shadow-elevated"
      >
        <!-- Header -->
        <header class="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div class="space-y-1">
            <h2
              id="mcap-picker-title"
              class="font-display text-sm font-medium text-text-primary"
            >
              {{ t('gncLiveLab.mcapPickerTitle') }}
            </h2>
            <p class="text-3xs text-text-tertiary">
              {{ t('gncLiveLab.mcapPickerSubtitle') }}
            </p>
            <p
              class="text-3xs text-text-muted"
              data-testid="mcap-picker-contract"
            >
              {{ t('gncLiveLab.mcapContractNotice') }}
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded p-1 text-text-muted transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :aria-label="t('common.close')"
            data-testid="mcap-picker-close"
            @click="emit('close')"
          >
            <X :size="16" :stroke-width="1.5" />
          </button>
        </header>

        <!-- Body — list, empty, or error -->
        <div class="max-h-[60vh] overflow-y-auto px-4 py-3">
          <div
            v-if="listing"
            class="py-6 text-center text-2xs text-text-tertiary"
            data-state="loading"
          >
            {{ t('gncLiveLab.mcapPickerLoading') }}
          </div>
          <div
            v-else-if="listError"
            class="rounded border border-danger/40 bg-danger/10 px-3 py-2 text-2xs text-danger"
            role="alert"
            data-testid="mcap-picker-list-error"
          >
            {{ t('gncLiveLab.mcapPickerErrorList') }}
            <span class="opacity-70">({{ listError }})</span>
          </div>
          <div
            v-else-if="!hasArchives"
            class="py-6 text-center text-2xs text-text-tertiary"
            data-state="empty"
          >
            <p>{{ t('gncLiveLab.mcapPickerEmpty') }}</p>
            <button
              type="button"
              class="mt-3 inline-flex items-center gap-1.5 rounded border border-accent bg-accent/10 px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/20"
              data-testid="mcap-picker-upload-empty"
              :disabled="uploading"
              @click="triggerFileSelect"
            >
              <Upload :size="13" :stroke-width="1.5" />
              {{ uploading ? t('gncLiveLab.mcapPickerUploading') : t('gncLiveLab.mcapPickerUpload') }}
            </button>
            <p class="mt-2 text-3xs text-text-muted">
              {{ t('gncLiveLab.mcapPickerUploadHint') }}
            </p>
          </div>
          <table
            v-else
            class="w-full text-2xs"
            data-testid="mcap-picker-table"
          >
            <thead>
              <tr class="border-b border-line text-3xs uppercase tracking-wide text-text-muted">
                <th class="w-6 py-2 text-left" />
                <th class="py-2 text-left font-medium">
                  {{ t('gncLiveLab.mcapColLabel') }}
                </th>
                <th class="py-2 text-left font-medium">
                  {{ t('gncLiveLab.mcapColProfile') }}
                </th>
                <th class="py-2 text-right font-medium">
                  {{ t('gncLiveLab.mcapColMessages') }}
                </th>
                <th class="py-2 text-left font-medium">
                  {{ t('gncLiveLab.mcapColCreated') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="archive in archives"
                :key="archive.archive_id"
                class="cursor-pointer border-b border-line/40 transition-colors hover:bg-line/30"
                :class="{ 'bg-accent/10': selectedId === archive.archive_id }"
                :data-testid="`mcap-picker-row-${archive.archive_id}`"
                @click="selectedId = archive.archive_id"
              >
                <td class="py-2">
                  <input
                    type="radio"
                    name="mcap-archive"
                    :value="archive.archive_id"
                    :checked="selectedId === archive.archive_id"
                    class="accent-accent"
                    :aria-label="archive.label || archive.archive_id"
                    @change="selectedId = archive.archive_id"
                  >
                </td>
                <td class="py-2">
                  <div class="flex items-center gap-2 text-text-primary">
                    <FileText :size="12" :stroke-width="1.5" class="shrink-0 text-text-muted" />
                    <span class="font-medium">{{ archive.label || archive.archive_id }}</span>
                  </div>
                  <div class="mt-0.5 font-mono text-3xs text-text-muted">
                    {{ archive.archive_id }}
                  </div>
                </td>
                <td class="py-2 text-text-secondary">
                  {{ archive.profile }}
                </td>
                <td class="py-2 text-right font-mono tabular-nums text-text-secondary">
                  {{ archive.message_count.toLocaleString() }}
                </td>
                <td class="py-2 font-mono text-text-tertiary">
                  {{ formatTimestamp(archive.created_at) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Footer — load/upload errors + actions -->
        <div class="border-t border-line">
          <div
            v-if="loadError"
            class="border-b border-line bg-danger/10 px-4 py-2 text-2xs text-danger"
            role="alert"
            data-testid="mcap-picker-load-error"
          >
            {{ t('gncLiveLab.mcapPickerErrorLoad') }}
            <span class="opacity-70">({{ loadError }})</span>
          </div>
          <div
            v-if="uploadError"
            class="border-b border-line bg-danger/10 px-4 py-2 text-2xs text-danger"
            role="alert"
            data-testid="mcap-picker-upload-error"
          >
            {{ t('gncLiveLab.mcapPickerErrorUpload') }}
            <span class="opacity-70">({{ uploadError }})</span>
          </div>
          <!-- Hidden file input -->
          <input
            ref="fileInput"
            type="file"
            accept=".csv,.jsonl,.ndjson"
            class="hidden"
            data-testid="mcap-picker-file-input"
            @change="onFileSelected"
          >
          <footer class="flex items-center justify-between px-4 py-3">
            <button
              type="button"
              class="inline-flex items-center gap-1.5 rounded border border-line bg-graphite-deeper px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-50"
              data-testid="mcap-picker-upload"
              :disabled="uploading"
              @click="triggerFileSelect"
            >
              <Upload :size="13" :stroke-width="1.5" />
              {{ uploading ? t('gncLiveLab.mcapPickerUploading') : t('gncLiveLab.mcapPickerUpload') }}
            </button>
            <div class="flex items-center gap-2">
              <button
                type="button"
                class="rounded border border-line bg-graphite-deeper px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary"
                data-testid="mcap-picker-cancel"
                @click="emit('close')"
              >
                {{ t('gncLiveLab.mcapPickerCancel') }}
              </button>
              <button
                type="button"
                class="rounded border border-accent bg-accent/10 px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/20 disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="!canLoad"
                data-testid="mcap-picker-load"
                @click="loadSelected"
              >
                {{ isImporting ? t('gncLiveLab.mcapPickerImporting') : t('gncLiveLab.mcapPickerLoad') }}
              </button>
            </div>
          </footer>
        </div>
      </div>
    </div>
  </Transition>
</template>
