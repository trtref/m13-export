<!--
  R5.13 — Replay view (post-mortem mission analysis).

  Two-column layout:

      ┌─────────────┬───────────────────────────────────┐
      │ Archive     │ Header + scrubber                 │
      │ list panel  │                                   │
      │             │ Topic-latest cards (one per topic)│
      └─────────────┴───────────────────────────────────┘

  Reads:
    - GET /api/mcap                         → archives list (left rail)
    - GET /api/mcap/{id}/messages           → records stream (composable)

  No backend writes — this is read-only post-mortem analysis.
-->
<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { t } from '@/i18n/useI18n'
import ArchiveListPanel from '../components/replay/ArchiveListPanel.vue'
import TimelineScrubber from '../components/replay/TimelineScrubber.vue'
import TopicLatestPanel from '../components/replay/TopicLatestPanel.vue'

import { listArchives, type ArchiveSummary } from '../api/mcap'
import { useArchiveReplay } from '../composables/useArchiveReplay'

const archives = ref<ArchiveSummary[]>([])
const archivesLoading = ref(false)
const archivesError = ref<string | null>(null)
const selectedId = ref<string | null>(null)

const replay = useArchiveReplay(null, { autoLoad: false })

async function refreshArchives(): Promise<void> {
  archivesLoading.value = true
  archivesError.value = null
  try {
    const res = await listArchives()
    archives.value = res.archives
  } catch (err) {
    archivesError.value = (err as Error).message ?? 'failed to list archives'
  } finally {
    archivesLoading.value = false
  }
}

async function pickArchive(id: string): Promise<void> {
  selectedId.value = id
  await replay.load(id)
}

onMounted(refreshArchives)
</script>

<template>
  <main class="mx-auto max-w-7xl space-y-4 p-6">
    <header>
      <h1 class="text-2xl font-bold">{{ t('replayView.title') }}</h1>
      <p class="text-sm text-zinc-500">
        {{ t('replayView.subtitle') }}
      </p>
    </header>

    <div
      v-if="archivesError"
      class="rounded border border-red-300 bg-red-50 p-3 text-sm text-red-800"
      role="alert"
    >
      {{ archivesError }}
    </div>

    <div class="grid grid-cols-1 gap-4 lg:grid-cols-[300px_1fr]">
      <!-- Left rail: archive list -->
      <ArchiveListPanel
        :archives="archives"
        :selected-id="selectedId"
        :loading="archivesLoading"
        @pick="pickArchive"
        @refresh="refreshArchives"
      />

      <!-- Right column: replay -->
      <section class="space-y-4">
        <header
          v-if="replay.header.value"
          class="rounded-lg border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
        >
          <div class="flex items-baseline justify-between gap-2">
            <h2 class="text-lg font-semibold">{{ replay.header.value.label }}</h2>
            <span class="font-mono text-xs text-zinc-500">
              {{ replay.header.value.profile }} · {{ replay.header.value.library }}
            </span>
          </div>
          <dl class="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-4">
            <dt class="text-zinc-500">{{ t('replayView.created') }}</dt>
            <dd class="font-mono">{{ replay.header.value.created_at }}</dd>
            <dt class="text-zinc-500">{{ t('replayView.messages') }}</dt>
            <dd class="font-mono">{{ replay.messages.value.length }}</dd>
            <dt class="text-zinc-500">{{ t('replayView.topics') }}</dt>
            <dd class="font-mono">{{ replay.topics.value.length }}</dd>
            <dt class="text-zinc-500">{{ t('replayView.duration') }}</dt>
            <dd class="font-mono">
              {{ ((replay.endNs.value - replay.startNs.value) / 1e9).toFixed(2) }} s
            </dd>
          </dl>
        </header>

        <p
          v-else-if="!selectedId"
          class="rounded border border-dashed border-zinc-300 p-12 text-center text-sm text-zinc-500"
        >
          {{ t('replayView.pickArchive') }}
        </p>

        <p
          v-else-if="replay.isLoading.value"
          class="rounded border border-dashed border-zinc-300 p-12 text-center text-sm text-zinc-500"
        >
          {{ t('replayView.loadingArchive') }}
        </p>

        <p
          v-else-if="replay.loadError.value"
          class="rounded border border-red-300 bg-red-50 p-3 text-sm text-red-800"
        >
          {{ replay.loadError.value }}
        </p>

        <TimelineScrubber
          v-if="replay.header.value"
          :cursor-ns="replay.cursorNs.value"
          :start-ns="replay.startNs.value"
          :end-ns="replay.endNs.value"
          :is-playing="replay.isPlaying.value"
          :rate="replay.playbackRate.value"
          :loading="replay.isLoading.value"
          @seek="replay.seekNs"
          @seek-fraction="replay.seekFraction"
          @play="replay.play"
          @pause="replay.pause"
          @rate-change="replay.setRate"
        />

        <TopicLatestPanel
          v-if="replay.header.value"
          :latest-by-topic="replay.latestByTopic.value"
          :topics="replay.topics.value"
          :cursor-ns="replay.cursorNs.value"
        />
      </section>
    </div>
  </main>
</template>
