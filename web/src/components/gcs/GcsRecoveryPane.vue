<script setup lang="ts">
/**
 * GcsRecoveryPane — visible only when status === 'recovering'.
 *
 * Surfaces the operator's recovery toolkit:
 *  • Last-known position (from final telemetry frame, prefilled,
 *    editable so the engineer can override with a visual / RDF fix)
 *  • Submit a manual fix (RDF bearing or visual sighting) — stored
 *    via `recordLastKnown()`
 *  • Time since the last frame (drives the urgency tone)
 *  • Quick links to the post-flight summary + black-box
 *
 * Designed as a compact card that drops into `GcsLiveView` between the
 * telemetry strip and the cinema pane. Hidden for any non-recovery
 * status so it never competes with the live readouts.
 */
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { Compass, Crosshair, Loader2, MapPin, Radio } from "lucide-vue-next";
import { t } from "@/i18n/useI18n";
import { recordLastKnown } from "@/api/gcs";
import { useFlightStore, LINK_THRESHOLDS } from "@/stores/useFlightStore";
import { useToastStore } from "@/stores/useToastStore";

const flight = useFlightStore();
const toasts = useToastStore();
const router = useRouter();

const visible = computed(() => flight.status === "recovering");

// Editable form for the recovery fix. Pre-fills from the last known
// position the server already has; falls back to the launch site so
// the operator never sees a NaN field.
const lat = ref(0);
const lon = ref(0);
const alt = ref(0);
const source = ref<"visual" | "rdf" | "telemetry">("visual");
const submitting = ref(false);

watch(
  () => flight.detail,
  (d) => {
    if (!d) return;
    const lk = d.lastKnownPosition;
    if (lk) {
      lat.value = lk.lat;
      lon.value = lk.lon;
      alt.value = lk.alt;
    } else {
      lat.value = d.launchSite.lat;
      lon.value = d.launchSite.lon;
      alt.value = d.launchSite.alt ?? 0;
    }
  },
  { immediate: true, deep: false },
);

const lastFrameAgoSec = computed<number | null>(() => {
  const s = flight.secondsSinceLastFrame;
  return s === null ? null : Math.floor(s);
});

// Auto-flip threshold copy from the store so this pane never drifts
// from the rest of the link-status UX.
const recoveringAfterSec = Math.floor(LINK_THRESHOLDS.recoveringMs / 1000);

async function submitFix() {
  if (!flight.detail || submitting.value) return;
  submitting.value = true;
  try {
    const updated = await recordLastKnown(flight.detail.flightId, {
      lat: lat.value,
      lon: lon.value,
      alt: alt.value,
      source: source.value,
    });
    if (flight.detail) {
      flight.detail = { ...flight.detail, ...updated };
    }
    toasts.success("Recovery fix saved", `Source: ${source.value}`);
  } catch (e: unknown) {
    const err = e as { response?: { data?: { detail?: string } } };
    toasts.error(
      "Save failed",
      err.response?.data?.detail ?? (e as Error).message,
    );
  } finally {
    submitting.value = false;
  }
}

function goPost() {
  if (!flight.detail) return;
  router.push({
    name: "gcs.post",
    params: { flightId: flight.detail.flightId },
  });
}
</script>

<template>
  <Transition
    enter-active-class="transition-opacity duration-200 ease-out"
    enter-from-class="opacity-0"
    enter-to-class="opacity-100"
  >
    <section
      v-if="visible"
      class="rounded-2xl border border-warning/40 bg-warning/[0.04] p-5"
      role="region"
      :aria-label="t('gcs.recovery.title')"
    >
      <header class="flex flex-wrap items-baseline justify-between gap-3">
        <div>
          <div class="inline-flex items-center gap-2 text-2xs text-warning">
            <Radio :size="12" :stroke-width="1.6" />
            <span>{{ t("gcs.recovery.title") }}</span>
          </div>
          <h2 class="mt-1 font-display text-md text-text-primary">
            {{ t("gcs.recovery.heading") }}
          </h2>
          <p class="mt-1 max-w-xl text-2xs leading-relaxed text-text-secondary">
            The mission switched to <span class="text-warning">recovering</span>
            <template v-if="lastFrameAgoSec !== null">
              after {{ lastFrameAgoSec }}s without a frame (auto-trip threshold
              {{ recoveringAfterSec }}s).
            </template>
            <template v-else>
              after the flight controller declared landing or impact.
            </template>
          </p>
        </div>
        <button
          class="inline-flex items-center gap-2 rounded-full border border-line px-4 py-2 text-2xs text-text-secondary hover:text-text-primary"
          @click="goPost"
        >
          <Compass :size="11" :stroke-width="1.6" />
          <span>{{ t("gcs.recovery.openPostSummary") }}</span>
        </button>
      </header>

      <div class="mt-5 grid grid-cols-1 gap-4 lg:grid-cols-4">
        <label class="space-y-1.5">
          <div class="text-2xs text-text-muted">
            {{ t("gcs.recovery.latitude") }}
          </div>
          <input
            v-model.number="lat"
            type="number"
            step="0.000001"
            class="w-full border-0 border-b border-line bg-transparent py-1 font-mono text-2xs tabular-nums text-text-primary focus:border-warning focus:outline-none focus:ring-0"
          />
        </label>
        <label class="space-y-1.5">
          <div class="text-2xs text-text-muted">
            {{ t("gcs.recovery.longitude") }}
          </div>
          <input
            v-model.number="lon"
            type="number"
            step="0.000001"
            class="w-full border-0 border-b border-line bg-transparent py-1 font-mono text-2xs tabular-nums text-text-primary focus:border-warning focus:outline-none focus:ring-0"
          />
        </label>
        <label class="space-y-1.5">
          <div class="text-2xs text-text-muted">
            {{ t("gcs.recovery.altitudeM") }}
          </div>
          <input
            v-model.number="alt"
            type="number"
            step="1"
            class="w-full border-0 border-b border-line bg-transparent py-1 font-mono text-2xs tabular-nums text-text-primary focus:border-warning focus:outline-none focus:ring-0"
          />
        </label>
        <label class="space-y-1.5">
          <div class="text-2xs text-text-muted">
            {{ t("gcs.recovery.source") }}
          </div>
          <select
            v-model="source"
            class="w-full border-0 border-b border-line bg-transparent py-1 font-mono text-2xs text-text-primary focus:border-warning focus:outline-none focus:ring-0"
          >
            <option value="visual">{{ t("gcs.recovery.sourceVisual") }}</option>
            <option value="rdf">{{ t("gcs.recovery.sourceRdf") }}</option>
            <option value="telemetry">
              {{ t("gcs.recovery.sourceTelemetry") }}
            </option>
          </select>
        </label>
      </div>

      <div class="mt-5 flex flex-wrap items-center justify-between gap-3">
        <div class="text-2xs text-text-muted">
          <MapPin :size="11" :stroke-width="1.6" class="mr-1 inline" />
          <span>{{ t("gcs.recovery.rdfPlaceholder") }}</span>
        </div>
        <button
          class="inline-flex items-center gap-2 rounded-full bg-warning px-5 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(224,176,101,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="submitting"
          @click="submitFix"
        >
          <Loader2
            v-if="submitting"
            :size="13"
            :stroke-width="1.6"
            class="animate-spin"
          />
          <Crosshair v-else :size="13" :stroke-width="1.6" />
          <span>{{
            submitting ? t("gcs.recovery.saving") : t("gcs.recovery.save")
          }}</span>
        </button>
      </div>
    </section>
  </Transition>
</template>
