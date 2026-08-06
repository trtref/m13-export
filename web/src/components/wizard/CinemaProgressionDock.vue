<script setup lang="ts">
/**
 * Stage 4's persistent workflow hand-off.
 *
 * Cinema is a single full-bleed surface, so removing the retired Review page
 * also removed the only ApprovalGate and left Verify permanently guarded. This
 * compact dock restores that canonical gate without re-introducing a second
 * wizard page or bypassing the cross-stage router guard.
 *
 * @req Rule #13 Rule #15 Rule #50 Rule #73 Rule #94 Rule #106
 */
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  AlertTriangle,
  ChevronRight,
  Lock,
  ShieldCheck,
  X,
} from "lucide-vue-next";

import ApprovalGate from "@/components/ApprovalGate.vue";
import { t, useI18n } from "@/i18n/useI18n";
import {
  isSimulateRunSignable,
  type WorkflowGateValidatorResult,
} from "@/lib/workflowGateValidator";
import { pushWizardRoute } from "@/router/wizardNavigation";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useSimStore } from "@/stores/useSimStore";
import { STAGE_BY_ID } from "@/types/stages";

const router = useRouter();
const route = useRoute();
const deps = useDependenciesStore();
const sim = useSimStore();
const { isRtl } = useI18n();

const approvalOpen = ref(false);
const simulateArtifact = computed(() => deps.get("simulate"));
const signability = computed(() => isSimulateRunSignable(sim.draft));

const canProceed = computed(
  () =>
    simulateArtifact.value.status === "approved" &&
    deps.isAccessible("verify") &&
    signability.value.ok &&
    !sim.runResultIsStale,
);

type BlockerKind =
  | "ready"
  | "stale"
  | "invalidated"
  | "not-signable"
  | "approval-required";

const blockerKind = computed<BlockerKind>(() => {
  if (canProceed.value) return "ready";
  if (sim.runResultIsStale) return "stale";
  if (simulateArtifact.value.status === "invalidated") return "invalidated";
  if (!signability.value.ok) return "not-signable";
  return "approval-required";
});

const blockerMessage = computed(() =>
  t(`cinemaBody.progression.blockers.${blockerKind.value}`),
);

const blockerAction = computed(() =>
  t(`cinemaBody.progression.actions.${blockerKind.value}`),
);

/**
 * The canonical content validator owns simulation acceptance. Cinema adds only
 * run-identity freshness because that evidence lives in the Sim store rather
 * than in SimDraft. This closes the stale-run path without copying any physics
 * or signability checks into the component.
 */
function validateCurrentRun(payload: unknown): WorkflowGateValidatorResult {
  if (sim.runResultIsStale) {
    return {
      ok: false,
      reason: t("cinemaBody.progression.blockers.stale"),
    };
  }
  return isSimulateRunSignable(payload);
}

function onApproved(): void {
  approvalOpen.value = false;
}

function continueToVerify(): void {
  if (!canProceed.value) return;
  void pushWizardRoute(router, route, {
    name: STAGE_BY_ID.verify.routeName,
  });
}
</script>

<template>
  <section
    class="relative z-40 rounded-lg border border-line/80 bg-graphite-deeper/95 px-3 py-2.5 shadow-lg backdrop-blur-md"
    data-testid="cinema-progression-dock"
    :data-progression-state="blockerKind"
    :aria-label="t('cinemaBody.progression.aria')"
  >
    <div class="flex min-w-0 flex-wrap items-center gap-3">
      <div
        class="grid h-8 w-8 shrink-0 place-items-center rounded-md border"
        :class="
          canProceed
            ? 'border-success/40 bg-success/10 text-success'
            : 'border-warning/40 bg-warning/10 text-warning'
        "
        aria-hidden="true"
      >
        <ShieldCheck
          v-if="canProceed"
          :size="15"
          :stroke-width="1.7"
        />
        <Lock
          v-else
          :size="14"
          :stroke-width="1.7"
        />
      </div>

      <div class="min-w-[12rem] flex-1">
        <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          <span
            class="font-mono text-[10px] uppercase tracking-[0.14em] text-accent"
          >
            {{ t("cinemaBody.progression.eyebrow") }}
          </span>
          <span
            class="text-[10px] text-text-muted"
            aria-hidden="true"
          >·</span>
          <span
            class="text-[10px] uppercase tracking-wide"
            :class="canProceed ? 'text-success' : 'text-warning'"
            data-testid="cinema-progression-state"
          >
            {{ blockerMessage }}
          </span>
        </div>
        <h2 class="mt-0.5 text-xs font-medium text-text-primary">
          {{ t("cinemaBody.progression.title") }}
        </h2>
        <p
          v-if="!canProceed"
          id="cinema-progression-blocker"
          class="mt-0.5 text-2xs leading-relaxed text-text-muted"
          role="status"
          data-testid="cinema-progression-blocker"
        >
          {{ blockerAction }}
        </p>
      </div>

      <div class="ms-auto flex shrink-0 flex-wrap items-center gap-2">
        <button
          type="button"
          class="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-graphite-panel px-3 text-2xs text-text-secondary transition hover:border-accent/40 hover:text-text-primary"
          data-testid="cinema-progression-review"
          @click="approvalOpen = true"
        >
          <ShieldCheck
            :size="13"
            :stroke-width="1.7"
            aria-hidden="true"
          />
          {{ t("cinemaBody.progression.review") }}
        </button>
        <button
          type="button"
          class="inline-flex h-8 items-center gap-1.5 rounded-md border px-3 text-2xs font-medium transition"
          :class="
            canProceed
              ? 'border-accent/50 bg-accent/15 text-accent hover:bg-accent/25'
              : 'cursor-not-allowed border-line bg-graphite-panel text-text-muted opacity-65'
          "
          :disabled="!canProceed"
          :aria-describedby="
            canProceed ? undefined : 'cinema-progression-blocker'
          "
          data-testid="cinema-progression-next"
          @click="continueToVerify"
        >
          {{ t("cinemaBody.continueToVerify") }}
          <ChevronRight
            :size="13"
            :stroke-width="1.8"
            :class="isRtl ? 'rotate-180' : ''"
            aria-hidden="true"
            data-testid="cinema-progression-chevron"
          />
        </button>
      </div>
    </div>

    <Teleport to="body">
      <div
        v-if="approvalOpen"
        class="fixed inset-0 z-[140]"
        data-testid="cinema-approval-drawer"
      >
        <button
          type="button"
          class="absolute inset-0 bg-black/60"
          :aria-label="t('cinemaBody.progression.close')"
          @click="approvalOpen = false"
        />
        <aside
          class="absolute inset-y-0 end-0 flex w-[min(620px,96vw)] flex-col border-s border-line bg-graphite-deeper shadow-2xl"
          role="dialog"
          aria-modal="true"
          :aria-label="t('cinemaBody.progression.drawerTitle')"
        >
          <header
            class="flex shrink-0 items-start justify-between gap-3 border-b border-line px-4 py-3"
          >
            <div>
              <h2 class="text-sm font-medium text-text-primary">
                {{ t("cinemaBody.progression.drawerTitle") }}
              </h2>
              <p class="mt-1 text-2xs leading-relaxed text-text-muted">
                {{ t("cinemaBody.progression.drawerHint") }}
              </p>
            </div>
            <button
              type="button"
              class="grid h-8 w-8 shrink-0 place-items-center rounded-md border border-line text-text-secondary transition hover:border-accent/40 hover:text-text-primary"
              :aria-label="t('cinemaBody.progression.close')"
              data-testid="cinema-approval-drawer-close"
              @click="approvalOpen = false"
            >
              <X
                :size="14"
                :stroke-width="1.8"
                aria-hidden="true"
              />
            </button>
          </header>

          <div class="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4">
            <div
              v-if="!signability.ok || sim.runResultIsStale"
              class="mb-3 flex items-start gap-2 rounded-md border border-warning/35 bg-warning/[0.07] px-3 py-2 text-2xs leading-relaxed text-warning"
              role="alert"
            >
              <AlertTriangle
                class="mt-0.5 shrink-0"
                :size="13"
                :stroke-width="1.7"
                aria-hidden="true"
              />
              <span>{{ blockerAction }}</span>
            </div>

            <ApprovalGate
              stage-id="simulate"
              :payload="sim.draft"
              page-number="4.4"
              :summary="t('cinemaBody.progression.approvalSummary')"
              :validator="validateCurrentRun"
              :auto-advance="false"
              @signed="onApproved"
            />
          </div>
        </aside>
      </div>
    </Teleport>
  </section>
</template>
