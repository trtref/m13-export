<script setup lang="ts">
import { nextTick } from "vue";
import {
  FileSearch,
  GitCompareArrows,
  ShieldCheck,
  Stethoscope,
} from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import type {
  GncOperatorViewModel,
  GncWorkMode,
} from "@/types/gncOperatorInterface";

const props = defineProps<{
  model: GncOperatorViewModel;
  activeMode: GncWorkMode;
}>();

const emit = defineEmits<{
  select: [mode: GncWorkMode, restoreTabFocus?: boolean];
}>();

const iconByMode = {
  readiness: ShieldCheck,
  compare: GitCompareArrows,
  diagnose: Stethoscope,
  evidence: FileSearch,
} as const;

function select(mode: GncWorkMode, restoreTabFocus = false): void {
  if (restoreTabFocus) {
    emit("select", mode, true);
    return;
  }
  emit("select", mode);
}

function visualDirection(element: HTMLElement): "ltr" | "rtl" {
  const scopedDirection = element.closest<HTMLElement>("[dir]")?.dir;
  const documentDirection = document.documentElement.dir;
  return scopedDirection === "rtl" ||
    (!scopedDirection && documentDirection === "rtl")
    ? "rtl"
    : "ltr";
}

async function selectAndFocus(mode: GncWorkMode): Promise<void> {
  select(mode, true);
  await nextTick();
  document.getElementById(tabId(mode))?.focus();
}

function onTabKeydown(event: KeyboardEvent, currentMode: GncWorkMode): void {
  const modes = props.model.workModes.map((mode) => mode.id);
  const currentIndex = modes.indexOf(currentMode);
  if (currentIndex < 0 || modes.length === 0) return;

  let targetIndex: number | null = null;
  if (event.key === "Home") {
    targetIndex = 0;
  } else if (event.key === "End") {
    targetIndex = modes.length - 1;
  } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    // Arrow keys follow visual order: Right moves right and Left moves left.
    // Consequently the logical delta reverses under RTL.
    const rtl = visualDirection(event.currentTarget as HTMLElement) === "rtl";
    const logicalDelta =
      event.key === "ArrowRight" ? (rtl ? -1 : 1) : rtl ? 1 : -1;
    targetIndex = (currentIndex + logicalDelta + modes.length) % modes.length;
  }

  if (targetIndex === null) return;
  event.preventDefault();
  const targetMode = modes[targetIndex];
  if (targetMode) void selectAndFocus(targetMode);
}

function tabId(mode: GncWorkMode): string {
  return `gnc-work-mode-tab-${mode}`;
}

function panelId(mode: GncWorkMode): string {
  return `gnc-work-mode-panel-${mode}`;
}
</script>

<template>
  <section
    class="min-w-0 bg-graphite-deeper/45"
    data-testid="gnc-work-mode-nav"
    :data-active-mode="activeMode"
  >
    <nav
      class="grid min-w-0 grid-cols-4"
      role="tablist"
      aria-orientation="horizontal"
      :aria-label="t('gncOperator.workModes.aria')"
      data-testid="gnc-work-mode-options"
    >
      <button
        v-for="mode in model.workModes"
        :id="tabId(mode.id)"
        :key="mode.id"
        type="button"
        role="tab"
        class="group relative inline-flex min-h-12 min-w-0 items-center justify-center gap-1.5 border-e border-line/60 px-1.5 py-1 text-[9px] font-medium transition-colors focus:outline-none focus-visible:z-10 focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-accent sm:text-[10px]"
        :class="
          mode.id === activeMode
            ? 'bg-accent/[0.08] text-accent'
            : 'text-text-muted hover:bg-line/25 hover:text-text-primary'
        "
        :aria-selected="mode.id === activeMode"
        :aria-label="mode.label"
        :title="mode.question"
        :aria-controls="panelId(mode.id)"
        :tabindex="mode.id === activeMode ? 0 : -1"
        :data-mode="mode.id"
        data-testid="gnc-work-mode-button"
        @click="select(mode.id)"
        @keydown="onTabKeydown($event, mode.id)"
      >
        <component
          :is="iconByMode[mode.id]"
          :size="14"
          :stroke-width="1.6"
          aria-hidden="true"
        />
        <span class="hidden truncate sm:inline">{{ mode.label }}</span>
        <span
          v-if="mode.id === activeMode"
          class="absolute inset-x-3 bottom-0 h-px bg-accent"
          aria-hidden="true"
        />
      </button>
    </nav>

    <div
      class="sr-only"
      role="status"
      aria-live="polite"
      aria-atomic="true"
      data-testid="gnc-work-mode-question"
    >
      <span
        class="sr-only shrink-0 font-mono text-[8px] font-semibold uppercase tracking-wide text-text-muted sm:not-sr-only"
      >
        {{ t("gncOperator.workModes.activeQuestion") }}
      </span>
      <span
        class="min-w-0 flex-1 truncate text-[9px] leading-tight text-text-secondary sm:text-[10px]"
        :title="
          props.model.workModes.find((mode) => mode.id === activeMode)
            ?.question ?? ''
        "
      >
        {{
          props.model.workModes.find((mode) => mode.id === activeMode)
            ?.question ?? ""
        }}
      </span>
    </div>
  </section>
</template>
