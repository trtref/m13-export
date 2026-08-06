<!--
  R5.13 — Archive picker (left rail).

  Lists every archive returned by `GET /api/mcap`, sorted newest-first.
  Clicking a row emits `pick` with the archive_id; the parent threads
  it into `useArchiveReplay.load()`.

  @req SR-MCAP-003
-->
<script setup lang="ts">
import { computed } from 'vue'

import type { ArchiveSummary } from '../../api/mcap'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  archives: ArchiveSummary[]
  selectedId?: string | null
  loading?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  selectedId: null,
  loading: false,
})

const emit = defineEmits<{
  (e: 'pick', archiveId: string): void
  (e: 'refresh'): void
}>()

const sorted = computed(() =>
  [...props.archives].sort((a, b) =>
    b.created_at.localeCompare(a.created_at),
  ),
)

function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function fmtDuration(ns: number): string {
  const s = ns / 1e9
  if (s < 60) return t('archiveList.durSec', { s: s.toFixed(1) })
  const min = Math.floor(s / 60)
  const sec = (s % 60).toFixed(0)
  return t('archiveList.durMin', { min, sec })
}
</script>

<template>
  <aside
    class="archive-list rounded-lg border border-zinc-200 bg-white p-3 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
    :aria-label="t('archiveList.aria')"
  >
    <header class="mb-3 flex items-center justify-between">
      <h2 class="text-sm font-semibold uppercase tracking-wide text-zinc-500">
        {{ t('archiveList.header', { n: props.archives.length }) }}
      </h2>
      <button
        type="button"
        class="rounded border border-zinc-300 px-2 py-0.5 text-xs hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
        :disabled="props.loading"
        @click="emit('refresh')"
      >
        {{ t('archiveList.refresh') }}
      </button>
    </header>

    <ul role="list" class="space-y-1">
      <li
        v-for="arc in sorted"
        :key="arc.archive_id"
      >
        <button
          type="button"
          :class="[
            'w-full rounded px-2 py-2 text-left text-sm transition',
            props.selectedId === arc.archive_id
              ? 'bg-sky-100 ring-1 ring-sky-500 dark:bg-sky-900/40'
              : 'hover:bg-zinc-50 dark:hover:bg-zinc-800',
          ]"
          @click="emit('pick', arc.archive_id)"
        >
          <div class="flex items-baseline justify-between gap-2">
            <span class="font-medium">{{ arc.label }}</span>
            <span
              class="rounded px-1 text-[10px] font-medium"
              :class="arc.is_open
                ? 'bg-amber-100 text-amber-800'
                : 'bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300'"
            >
              {{ arc.is_open ? t('archiveList.open') : t('archiveList.closed') }}
            </span>
          </div>
          <div class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-zinc-500">
            <span class="font-mono">{{ arc.archive_id.slice(0, 8) }}</span>
            <span>{{ t('archiveList.msgs', { n: arc.message_count }) }}</span>
            <span>{{ t('archiveList.chans', { n: arc.channel_count }) }}</span>
            <span>{{ fmtDuration(arc.duration_ns) }}</span>
            <span>{{ fmtBytes(arc.bytes_on_disk) }}</span>
          </div>
        </button>
      </li>
    </ul>

    <p
      v-if="!sorted.length && !props.loading"
      class="mt-3 rounded border border-dashed border-zinc-200 p-4 text-center text-xs text-zinc-400 dark:border-zinc-700"
    >
      {{ t('archiveList.emptyPre') }}<br>
      <code class="text-[10px]">POST /api/mcap/start</code> {{ t('archiveList.emptyPost') }}
    </p>
  </aside>
</template>
