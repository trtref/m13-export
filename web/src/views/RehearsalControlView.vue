<script setup lang="ts">
/**
 * J-HIL Phase 3 (2026-06-27) — Rehearsal Control View.
 *
 * Entry point for operator rehearsal mode. The operator:
 *   1. Picks a scenario from the curated catalogue.
 *   2. Starts a rehearsal session (creates a flight + emits CAL receipt).
 *   3. Is redirected to the GCS preflight for that flight — every
 *      subsequent action walks the same UI as a real flight.
 *
 * @req J-HIL Phase 3
 * @req HARDWARE_STAGE6_AUDIT §59
 */
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  Play,
  FlaskConical,
  CheckCircle2,
  AlertTriangle,
} from "lucide-vue-next";
import {
  fetchScenarios,
  startRehearsal,
  fetchRehearsalLog,
  fetchCommissioning,
  type RehearsalScenario,
  type RehearsalSession,
  type CommissioningStatus,
} from "@/api/rehearsal";

const router = useRouter();

const scenarios = ref<RehearsalScenario[]>([]);
const loading = ref(true);
const starting = ref(false);
const error = ref("");
const log = ref<RehearsalSession[]>([]);
const commissioning = ref<CommissioningStatus | null>(null);

onMounted(async () => {
  try {
    const [sc, lg, comm] = await Promise.all([
      fetchScenarios(),
      fetchRehearsalLog(),
      fetchCommissioning(),
    ]);
    scenarios.value = sc;
    log.value = lg;
    commissioning.value = comm;
  } catch (e: unknown) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
});

async function start(scenarioId: string) {
  starting.value = true;
  error.value = "";
  try {
    const session = await startRehearsal(scenarioId);
    // Redirect to the GCS preflight for the created flight — the
    // operator walks every stage using the same UI as production.
    router.push({
      name: "gcs.preflight",
      params: { flightId: session.flight_id },
    });
  } catch (e: unknown) {
    error.value = (e as Error).message;
  } finally {
    starting.value = false;
  }
}

const successCount = computed(
  () => log.value.filter((s) => s.outcome === "success").length,
);
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-8 px-6 pb-24 pt-24">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">REHEARSAL MODE</div>
      <h1
        class="font-display font-light tracking-tighter text-text-primary"
        style="font-size: clamp(1.6rem, 3vw, 2.2rem); letter-spacing: -0.025em"
      >
        Hardware-in-the-Loop Rehearsal
      </h1>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        Practise the full launch workflow against a simulated flight controller.
        Every UI element, REST endpoint, and WS feed is identical to production
        — the only difference is the dynamics source (C++ Simulator instead of
        real silicon).
      </p>
    </header>

    <!-- Commissioning status -->
    <section
      v-if="commissioning"
      class="rounded-lg border border-line bg-graphite-surface/30 p-4"
    >
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-2 text-2xs">
          <CheckCircle2
            v-if="commissioning.commissioned"
            :size="14"
            :stroke-width="1.8"
            class="text-success"
          />
          <AlertTriangle
            v-else
            :size="14"
            :stroke-width="1.8"
            class="text-warning"
          />
          <span
            :class="
              commissioning.commissioned ? 'text-success' : 'text-warning'
            "
          >
            {{ commissioning.completed }} /
            {{ commissioning.required }} successful rehearsals
          </span>
        </div>
        <span class="text-3xs text-text-muted">
          {{
            commissioning.commissioned
              ? "Commissioned for real flight"
              : "More rehearsals needed"
          }}
        </span>
      </div>
    </section>

    <!-- Scenarios -->
    <section v-if="!loading" class="space-y-3">
      <div class="text-2xs text-text-muted">
        Scenarios ({{ scenarios.length }})
      </div>
      <div
        v-for="scenario in scenarios"
        :key="scenario.scenario_id"
        data-testid="rehearsal-scenario-card"
        class="rounded-lg border border-line bg-graphite-surface/30 p-4 space-y-2"
      >
        <div class="flex items-center justify-between gap-3">
          <div>
            <div class="font-display text-sm font-medium text-text-primary">
              {{ scenario.label }}
            </div>
            <p class="mt-0.5 text-3xs text-text-muted">
              {{ scenario.description }}
            </p>
          </div>
          <button
            class="shrink-0 inline-flex items-center gap-1.5 rounded-full bg-text-primary px-4 py-2 text-2xs font-medium text-graphite-deeper transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-30"
            :disabled="starting"
            @click="start(scenario.scenario_id)"
          >
            <Play :size="11" :stroke-width="1.8" />
            Start
          </button>
        </div>
        <div
          v-if="scenario.cal_boot_status !== 'Ok'"
          class="flex items-center gap-1.5 text-3xs text-warning"
        >
          <FlaskConical :size="10" :stroke-width="1.6" />
          CAL boot: {{ scenario.cal_boot_status }}
        </div>
      </div>
    </section>

    <!-- Error -->
    <div
      v-if="error"
      class="rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-2xs text-danger"
    >
      {{ error }}
    </div>

    <!-- Rehearsal log -->
    <section v-if="log.length > 0" class="space-y-3">
      <div class="text-2xs text-text-muted">
        Rehearsal Log ({{ log.length }} sessions, {{ successCount }} successful)
      </div>
      <div class="overflow-hidden rounded-lg border border-line">
        <table class="w-full text-left text-2xs">
          <thead class="border-b border-line bg-graphite-surface/20">
            <tr>
              <th class="px-3 py-2 text-text-muted">Scenario</th>
              <th class="px-3 py-2 text-text-muted">Outcome</th>
              <th class="px-3 py-2 text-text-muted">Faults</th>
              <th class="px-3 py-2 text-text-muted">Finished</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="entry in log.slice().reverse().slice(0, 10)"
              :key="entry.session_id"
              class="border-b border-line/40 last:border-b-0"
            >
              <td class="px-3 py-2 font-mono text-text-secondary">
                {{ entry.scenario_id }}
              </td>
              <td
                class="px-3 py-2"
                :class="
                  entry.outcome === 'success'
                    ? 'text-success'
                    : entry.outcome === 'cancelled'
                      ? 'text-warning'
                      : 'text-danger'
                "
              >
                {{ entry.outcome ?? "—" }}
              </td>
              <td class="px-3 py-2 font-mono text-text-muted">
                {{ entry.faults_injected.length }}
              </td>
              <td class="px-3 py-2 font-mono text-text-muted">
                {{ entry.finished_at?.slice(0, 19) ?? "—" }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
