<script setup lang="ts">
/**
 * Workspace leave guard — Save / Discard / Keep-editing modal
 * (J-WORKSPACE-LIFECYCLE).
 *
 * Mounted once globally in `App.vue`. It renders only when the router guard in
 * `router/index.ts` detects the operator navigating back to the library with
 * UNSAVED work (`useWorkspaceStore.promptOpen`). The three choices map to the
 * lifecycle the operator asked for:
 *
 *   * Save    → persist to the database (`useScenarioStore.saveCurrent`,
 *               update-or-create), re-anchor "clean", then continue to the
 *               stashed destination. A never-saved workspace reveals an inline
 *               name field (no second dialog hop).
 *   * Discard → `discardWorkspace()` resets every wizard store + clears the
 *               persisted drafts, so the next entry starts genuinely fresh,
 *               then continues.
 *   * Keep editing → dismiss; navigation is abandoned, work untouched.
 *
 * The backdrop is intentionally NOT a dismiss path (accidental data loss),
 * mirroring `SaveScenarioDialog.vue`. Escape maps to "Keep editing" (the
 * non-destructive default).
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #13 Rule #22 Rule #36
 */
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { X } from "lucide-vue-next";

import { useWorkspaceStore } from "@/stores/useWorkspaceStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { sanitizeName } from "@/lib/sanitizeName";
import { t } from "@/i18n/useI18n";

const workspace = useWorkspaceStore();
const scenario = useScenarioStore();
const router = useRouter();

const NAME_MAX_LENGTH = 128;

const name = ref("");
const localError = ref<string | null>(null);
const busy = ref(false);

/**
 * A locked catalog reference (or a never-saved fresh workspace) cannot
 * update-in-place, so the operator must name a NEW scenario. An editable
 * opened scenario re-saves silently over itself.
 */
const needsName = computed(() => {
  if (scenario.currentScenarioId === null) return true;
  if (scenario.currentScenarioMode === "catalog-reference") return true;
  if (scenario.currentScenarioMeta?.locked === true) return true;
  return false;
});

// Reset transient form state each time the prompt opens.
watch(
  () => workspace.promptOpen,
  (open) => {
    if (open) {
      name.value = "";
      localError.value = null;
      busy.value = false;
    }
  },
);

function onDocKey(e: KeyboardEvent): void {
  if (workspace.promptOpen && e.key === "Escape") {
    e.preventDefault();
    onKeepEditing();
  }
}
onMounted(() => document.addEventListener("keydown", onDocKey));
onUnmounted(() => document.removeEventListener("keydown", onDocKey));

/** Continue to the destination the guard stashed, bypassing a re-prompt. */
function proceed(): void {
  const to = workspace.takePendingRoute();
  if (to) {
    workspace.bypassNextLeave();
    void router.push(to);
  }
}

async function onSave(): Promise<void> {
  const typed = sanitizeName(name.value).trim();
  if (needsName.value && typed.length === 0) {
    localError.value = t("workspaceGuard.nameRequired");
    return;
  }
  localError.value = null;
  busy.value = true;
  try {
    await scenario.saveCurrent(needsName.value ? typed : undefined);
    workspace.captureBaseline();
    proceed();
  } catch (err) {
    localError.value =
      err instanceof Error ? err.message : String(err) || "Save failed";
  } finally {
    busy.value = false;
  }
}

function onDiscard(): void {
  workspace.discardWorkspace();
  proceed();
}

function onKeepEditing(): void {
  workspace.cancelLeave();
}
</script>

<template>
  <Transition
    enter-active-class="transition duration-150 ease-out"
    enter-from-class="opacity-0"
    leave-active-class="transition duration-100 ease-in"
    leave-to-class="opacity-0"
  >
    <div
      v-if="workspace.promptOpen"
      class="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 px-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="workspace-guard-title"
      data-testid="workspace-leave-dialog"
    >
      <div
        class="w-full max-w-md overflow-hidden rounded-lg border border-line bg-graphite-surface shadow-elevated"
        data-testid="workspace-leave-card"
      >
        <header
          class="flex items-center justify-between border-b border-line px-4 py-3"
        >
          <h2
            id="workspace-guard-title"
            class="font-display text-sm font-medium text-text-primary"
          >
            {{ t("workspaceGuard.title") }}
          </h2>
          <button
            type="button"
            class="rounded p-1 text-text-muted transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :aria-label="t('common.close')"
            data-testid="workspace-leave-close"
            @click="onKeepEditing"
          >
            <X :size="16" :stroke-width="1.5" />
          </button>
        </header>

        <div class="space-y-3 px-4 py-3">
          <p class="text-2xs leading-relaxed text-text-secondary">
            {{ t("workspaceGuard.body") }}
          </p>

          <label
            v-if="needsName"
            class="block text-2xs text-text-secondary"
            data-testid="workspace-leave-name-field"
          >
            <span class="mb-1 block font-medium text-text-muted">
              {{ t("workspaceGuard.nameLabel") }}
              <span class="text-warning">*</span>
            </span>
            <input
              v-model="name"
              type="text"
              :maxlength="NAME_MAX_LENGTH"
              data-testid="workspace-leave-name"
              class="w-full rounded border border-line bg-graphite-deeper px-2 py-1.5 text-sm text-text-primary focus:border-accent focus:outline-none"
              :placeholder="t('workspaceGuard.namePlaceholder')"
              @keydown.enter.prevent="onSave"
            />
          </label>

          <div
            v-if="localError"
            class="rounded border border-danger/40 bg-danger/10 px-2 py-1.5 text-2xs text-danger"
            data-testid="workspace-leave-error"
            role="alert"
          >
            {{ localError }}
          </div>
        </div>

        <footer
          class="flex items-center justify-between gap-2 border-t border-line px-4 py-3"
        >
          <button
            type="button"
            class="rounded border border-danger/40 bg-danger/5 px-3 py-1.5 text-2xs font-medium text-danger transition-colors hover:bg-danger/15 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="busy"
            data-testid="workspace-leave-discard"
            @click="onDiscard"
          >
            {{ t("workspaceGuard.discard") }}
          </button>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="rounded border border-line bg-graphite-deeper px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary"
              data-testid="workspace-leave-keep"
              @click="onKeepEditing"
            >
              {{ t("workspaceGuard.keepEditing") }}
            </button>
            <button
              type="button"
              :disabled="busy"
              class="rounded border border-accent bg-accent/10 px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/20 disabled:cursor-not-allowed disabled:opacity-50"
              data-testid="workspace-leave-save"
              @click="onSave"
            >
              {{ busy ? t("common.saving") : t("workspaceGuard.save") }}
            </button>
          </div>
        </footer>
      </div>
    </div>
  </Transition>
</template>
