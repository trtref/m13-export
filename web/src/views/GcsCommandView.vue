<!--
  Phase 0B containment: the command protocol remains inspectable as durable
  history, but this route cannot load, uplink, advance, arm, launch, swap GNC,
  or test pyrotechnics.
-->
<script setup lang="ts">
import { onMounted, ref } from "vue";
import { History, LockKeyhole, RefreshCw, TerminalSquare } from "lucide-vue-next";

import { listCommands, type CommandSnapshot } from "@/api/commands";
import { t } from "@/i18n/useI18n";

const commands = ref<CommandSnapshot[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);

async function refreshHistory(): Promise<void> {
  loading.value = true;
  error.value = null;
  try {
    const response = await listCommands();
    commands.value = response.commands;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : t("gcs.cmdError");
  } finally {
    loading.value = false;
  }
}

onMounted(() => void refreshHistory());
</script>

<template>
  <main class="mx-auto max-w-6xl space-y-5 p-6" data-test="command-history-view">
    <header class="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-5">
      <div>
        <div class="mb-2 flex items-center gap-2 font-mono text-2xs uppercase tracking-[0.18em] text-cyan">
          <History :size="14" />
          {{ t("gcs.cmdHistoryLabel") }}
        </div>
        <h1 class="text-xl font-semibold text-text-primary">
          {{ t("gcs.cmdTitle") }}
        </h1>
        <p class="mt-1 max-w-3xl text-xs leading-relaxed text-text-muted">
          {{ t("gcs.cmdSubtitle") }}
        </p>
      </div>
      <button
        type="button"
        class="inline-flex items-center gap-2 border border-line bg-graphite-surface/30 px-3 py-2 text-xs text-text-secondary transition-colors hover:border-cyan/50 hover:text-cyan disabled:cursor-wait disabled:opacity-50"
        :disabled="loading"
        data-test="command-history-refresh"
        @click="refreshHistory"
      >
        <RefreshCw :size="14" :class="{ 'animate-spin': loading }" />
        {{ t("gcs.cmdRefresh") }}
      </button>
    </header>

    <section
      class="border border-warning/35 bg-warning/[0.04] p-5"
      data-test="command-containment"
    >
      <div class="flex items-start gap-3">
        <LockKeyhole :size="17" class="mt-0.5 shrink-0 text-warning" />
        <div>
          <h2 class="text-sm font-semibold text-warning">
            {{ t("gcs.containment.commandsTitle") }}
          </h2>
          <p class="mt-1 max-w-4xl text-xs leading-relaxed text-text-muted">
            {{ t("gcs.containment.commandsHint") }}
          </p>
          <code class="mt-3 block font-mono text-2xs text-warning" data-test="containment-reason">
            flight_execution_v2_contained
          </code>
        </div>
      </div>
    </section>

    <p v-if="error" class="border border-danger/40 bg-danger/[0.05] p-4 text-xs text-danger" data-test="command-history-error">
      {{ error }}
    </p>

    <section class="border border-line" :aria-label="t('gcs.cmdHistoryLabel')">
      <div class="flex items-center gap-2 border-b border-line bg-graphite-surface/25 px-4 py-3">
        <TerminalSquare :size="15" class="text-cyan" />
        <h2 class="text-xs font-semibold text-text-primary">
          {{ t("gcs.cmdHistoryLabel") }} · {{ commands.length }}
        </h2>
      </div>

      <div v-if="commands.length" class="divide-y divide-line" data-test="command-history-list">
        <article
          v-for="command in commands"
          :key="command.seq_id"
          class="grid gap-3 px-4 py-4 md:grid-cols-[7rem_1fr_10rem]"
          data-test="command-history-record"
        >
          <div>
            <div class="font-mono text-xs text-cyan">#{{ command.seq_id }}</div>
            <div class="mt-1 font-mono text-2xs uppercase tracking-wide text-text-muted">
              {{ command.stage }}
            </div>
          </div>
          <div>
            <div class="text-xs font-medium text-text-primary">{{ command.kind }}</div>
            <code class="mt-1 block break-all font-mono text-2xs text-text-muted">
              {{ JSON.stringify(command.payload) }}
            </code>
          </div>
          <div class="text-2xs text-text-muted md:text-right">
            <div>{{ t("gcs.cmdCreatedBy") }} {{ command.created_by }}</div>
            <time class="mt-1 block font-mono">{{ command.created_at }}</time>
          </div>
        </article>
      </div>
      <div v-else-if="!loading" class="px-4 py-12 text-center text-xs text-text-muted" data-test="command-history-empty">
        {{ t("gcs.cmdEmpty") }}
      </div>
    </section>
  </main>
</template>
