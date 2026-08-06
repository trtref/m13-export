<script setup lang="ts">
/**
 * J-CAT-SCEN.9 — Save physical vehicle edits as a lineage-tracked variant.
 *
 * This dialog is deliberately separate from `SaveScenarioDialog`: a scenario
 * is a replayable mission/GNC/sim setup, while a vehicle variant is a new
 * VehicleRecord created through `/api/vehicles/fork`. The catalog source is
 * never written by this component.
 */
import { onMounted, onUnmounted, ref, watch } from "vue";
import { X } from "lucide-vue-next";

import { sanitizeName } from "@/lib/sanitizeName";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { t } from "@/i18n/useI18n";

interface Props {
  open: boolean;
  defaultName?: string;
}

const props = defineProps<Props>();
const emit = defineEmits<{
  close: [];
  saved: [id: string];
}>();

const store = useScenarioStore();
const name = ref("");
const validationError = ref<string | null>(null);

const NAME_MAX_LENGTH = 64;

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      name.value = sanitizeName(props.defaultName ?? "").trim();
      validationError.value = null;
    }
  },
  { immediate: true },
);

function onDocKey(e: KeyboardEvent): void {
  if (props.open && e.key === "Escape") {
    e.preventDefault();
    emit("close");
  }
}

onMounted(() => {
  document.addEventListener("keydown", onDocKey);
});
onUnmounted(() => {
  document.removeEventListener("keydown", onDocKey);
});

async function submit(): Promise<void> {
  const trimmed = sanitizeName(name.value).trim();
  if (trimmed.length === 0) {
    validationError.value = t("saveVehicleVariant.nameRequired");
    return;
  }
  validationError.value = null;
  try {
    const record = await store.saveVehicleVariant(trimmed);
    emit("saved", record.id);
  } catch (err) {
    validationError.value =
      err instanceof Error ? err.message : String(err) || "Save failed";
  }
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
      v-if="props.open"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="save-vehicle-variant-title"
      data-testid="save-vehicle-variant-dialog"
    >
      <form
        class="w-full max-w-md overflow-hidden rounded-lg border border-line bg-graphite-surface shadow-elevated"
        data-testid="save-vehicle-variant-form"
        @submit.prevent="submit"
      >
        <header
          class="flex items-center justify-between border-b border-line px-4 py-3"
        >
          <h2
            id="save-vehicle-variant-title"
            class="font-display text-sm font-medium text-text-primary"
          >
            {{ t("saveVehicleVariant.title") }}
          </h2>
          <button
            type="button"
            class="rounded p-1 text-text-muted transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :aria-label="t('common.close')"
            data-testid="save-vehicle-variant-close"
            @click="emit('close')"
          >
            <X :size="16" :stroke-width="1.5" />
          </button>
        </header>

        <div class="space-y-3 px-4 py-3">
          <p class="text-2xs leading-relaxed text-text-secondary">
            {{ t("saveVehicleVariant.body") }}
          </p>

          <label class="block text-2xs text-text-secondary">
            <span class="mb-1 block font-medium text-text-muted">
              {{ t("saveVehicleVariant.nameLabel") }}
              <span class="text-warning">*</span>
            </span>
            <input
              v-model="name"
              type="text"
              required
              :maxlength="NAME_MAX_LENGTH"
              autofocus
              data-testid="save-vehicle-variant-name"
              class="w-full rounded border border-line bg-graphite-deeper px-2 py-1.5 text-sm text-text-primary focus:border-accent focus:outline-none"
              :placeholder="t('saveVehicleVariant.namePlaceholder')"
            />
          </label>

          <div
            v-if="validationError"
            class="rounded border border-danger/40 bg-danger/10 px-2 py-1.5 text-2xs text-danger"
            data-testid="save-vehicle-variant-error"
            role="alert"
          >
            {{ validationError }}
          </div>
        </div>

        <footer
          class="flex items-center justify-end gap-2 border-t border-line px-4 py-3"
        >
          <button
            type="button"
            class="rounded border border-line bg-graphite-deeper px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary"
            data-testid="save-vehicle-variant-cancel"
            @click="emit('close')"
          >
            {{ t("common.cancel") }}
          </button>
          <button
            type="submit"
            :disabled="store.savingVehicleVariant"
            class="rounded border border-accent bg-accent/10 px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/20 disabled:cursor-not-allowed disabled:opacity-50"
            data-testid="save-vehicle-variant-submit"
          >
            {{
              store.savingVehicleVariant
                ? t("saveVehicleVariant.saving")
                : t("saveVehicleVariant.save")
            }}
          </button>
        </footer>
      </form>
    </div>
  </Transition>
</template>
