<!--
  R5.13 — Topic-latest panel.

  Renders the **latest** message for each topic at the current cursor.
  For the v0 we render the message data as syntax-highlighted JSON;
  per-topic schema-aware visualisation can be added in follow-up work
  once the schema_text records are populated by the recorder.

  @req SR-MCAP-001 SR-MCAP-003
-->
<script setup lang="ts">
import { computed } from 'vue'

import type { ArchiveMessageRecord } from '../../api/mcap'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  /** Latest message per topic at the current cursor. */
  latestByTopic: Record<string, ArchiveMessageRecord | null>
  /** Topics (sorted by name) — drives the render order. */
  topics: string[]
  /** Optional cursor (ns) used to compute "age" of the latest sample. */
  cursorNs?: number | null
}

const props = withDefaults(defineProps<Props>(), { cursorNs: null })

const cards = computed(() =>
  props.topics.map((topic) => {
    const msg = props.latestByTopic[topic]
    let ageMs: number | null = null
    if (msg !== null && msg !== undefined && props.cursorNs !== null) {
      ageMs = Math.max(
        0,
        Math.round((props.cursorNs - msg.publish_time_ns) / 1e6),
      )
    }
    return { topic, msg, ageMs }
  }),
)

function fmtJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
</script>

<template>
  <section
    class="topic-panel grid gap-3 grid-cols-1 lg:grid-cols-2"
    :aria-label="t('topicPanel.aria')"
  >
    <article
      v-for="card in cards"
      :key="card.topic"
      class="rounded-lg border border-zinc-200 bg-white p-3 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
    >
      <header class="mb-2 flex items-baseline justify-between gap-2">
        <h3 class="text-sm font-semibold">
          <span class="font-mono">{{ card.topic }}</span>
        </h3>
        <span
          v-if="card.ageMs !== null"
          class="rounded bg-zinc-100 px-2 py-0.5 font-mono text-[10px] text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"
        >
          age {{ card.ageMs }} ms
        </span>
      </header>

      <pre
        v-if="card.msg !== null"
        class="max-h-48 overflow-auto rounded border border-zinc-100 bg-zinc-50 p-2 font-mono text-[11px] leading-snug text-zinc-700 dark:border-zinc-800 dark:bg-zinc-800 dark:text-zinc-300"
      >{{ fmtJson(card.msg.data) }}</pre>

      <p
        v-else
        class="rounded border border-dashed border-zinc-200 p-4 text-center text-xs italic text-zinc-400 dark:border-zinc-700"
      >
        No sample yet at cursor.
      </p>
    </article>

    <div
      v-if="!cards.length"
      class="col-span-full rounded border border-dashed border-zinc-300 p-8 text-center text-sm text-zinc-500"
    >
      Pick an archive on the left to load its topics.
    </div>
  </section>
</template>
