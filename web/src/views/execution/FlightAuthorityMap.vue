<script setup lang="ts">
// CATEGORY: design_only
// Visual authority boundary for the post-GNC workflow. This component is
// intentionally explanatory only: it does not create, compile, sign, or move
// any flight artifact.
import {
  CheckCircle2,
  Cpu,
  Database,
  GitBranch,
  LockKeyhole,
  ShieldCheck,
} from "lucide-vue-next";

import { useI18n } from "@/i18n/useI18n";

const props = withDefaults(
  defineProps<{
    gncBound?: boolean;
  }>(),
  {
    gncBound: false,
  },
);

const { t, isRtl } = useI18n();
</script>

<template>
  <section
    class="authority-map"
    :dir="isRtl ? 'rtl' : 'ltr'"
    aria-labelledby="authority-map-title"
    data-testid="flight-authority-map"
  >
    <header class="map-heading">
      <div>
        <p class="map-kicker">
          {{ t("executionVisual.map.kicker") }}
        </p>
        <h2 id="authority-map-title">
          {{ t("executionVisual.map.title") }}
        </h2>
        <p>{{ t("executionVisual.map.subtitle") }}</p>
      </div>
      <span class="prelaunch-lock">
        <LockKeyhole
          :size="15"
          aria-hidden="true"
        />
        {{ t("executionVisual.map.preT0") }}
      </span>
    </header>

    <div class="authority-lanes">
      <article class="authority-lane ground-lane">
        <div class="lane-heading">
          <span class="lane-number">01</span>
          <div>
            <h3>{{ t("executionVisual.ground.title") }}</h3>
            <p>{{ t("executionVisual.ground.owner") }}</p>
          </div>
        </div>
        <div class="artifact-stack">
          <div class="artifact-card ground-card">
            <Database
              :size="17"
              aria-hidden="true"
            />
            <span>
              <strong>{{ t("executionVisual.ground.vehicle") }}</strong>
              <small>{{ t("executionVisual.ground.vehicleHint") }}</small>
            </span>
          </div>
          <div class="artifact-card ground-card">
            <Database
              :size="17"
              aria-hidden="true"
            />
            <span>
              <strong>{{ t("executionVisual.ground.scenario") }}</strong>
              <small>{{ t("executionVisual.ground.scenarioHint") }}</small>
            </span>
          </div>
        </div>
        <div class="boundary-stop">
          <span aria-hidden="true">×</span>
          <strong>{{ t("executionVisual.ground.stop") }}</strong>
          <small>{{ t("executionVisual.ground.stopHint") }}</small>
        </div>
      </article>

      <article class="authority-lane release-lane">
        <div class="lane-heading">
          <span class="lane-number">02</span>
          <div>
            <h3>{{ t("executionVisual.release.title") }}</h3>
            <p>{{ t("executionVisual.release.owner") }}</p>
          </div>
        </div>
        <div class="artifact-stack">
          <a
            class="artifact-card flight-card"
            href="#flight-gnc-step"
          >
            <ShieldCheck
              :size="17"
              aria-hidden="true"
            />
            <span>
              <strong>FlightGncPackage</strong>
              <small>{{ t("executionVisual.release.gncHint") }}</small>
            </span>
            <span
              class="artifact-status"
              :class="props.gncBound ? 'ready' : 'pending'"
            >
              {{
                props.gncBound
                  ? t("executionVisual.status.bound")
                  : t("executionVisual.status.required")
              }}
            </span>
          </a>
          <div class="artifact-card event-card">
            <GitBranch
              :size="17"
              aria-hidden="true"
            />
            <span>
              <strong>FlightEventPlan → JBEB</strong>
              <small>{{ t("executionVisual.containment.map.eventHint") }}</small>
            </span>
            <span class="artifact-status pending">
              {{ t("executionVisual.containment.map.eventStatus") }}
            </span>
          </div>
          <a
            class="artifact-card contained-card"
            href="#execution-policy-step"
          >
            <LockKeyhole
              :size="17"
              aria-hidden="true"
            />
            <span>
              <strong>{{ t("executionVisual.containment.map.artifactTitle") }}</strong>
              <small>{{ t("executionVisual.containment.map.artifactHint") }}</small>
            </span>
            <span class="artifact-status contained">
              {{ t("executionVisual.containment.map.contained") }}
            </span>
          </a>
        </div>
        <div class="lane-transfer contained-transfer">
          <span aria-hidden="true">×</span>
          {{ t("executionVisual.containment.map.transferBlocked") }}
        </div>
      </article>

      <article class="authority-lane operations-lane">
        <div class="lane-heading">
          <span class="lane-number">03</span>
          <div>
            <h3>{{ t("executionVisual.operations.title") }}</h3>
            <p>{{ t("executionVisual.operations.owner") }}</p>
          </div>
        </div>
        <div class="artifact-stack single-artifact">
          <div class="artifact-card operations-card">
            <Database
              :size="17"
              aria-hidden="true"
            />
            <span>
              <strong>{{ t("executionVisual.containment.map.operationalTitle") }}</strong>
              <small>{{ t("executionVisual.containment.map.operationalHint") }}</small>
            </span>
            <span class="artifact-status contained">
              {{ t("executionVisual.containment.map.operationalStatus") }}
            </span>
          </div>
        </div>
        <div class="lane-transfer contained-transfer">
          <span aria-hidden="true">↧</span>
          {{ t("executionVisual.containment.map.operationalTransferBlocked") }}
        </div>
      </article>
    </div>

    <div class="board-boundary">
      <div class="board-identity">
        <span class="board-icon"><Cpu
          :size="19"
          aria-hidden="true"
        /></span>
        <div>
          <p>{{ t("executionVisual.containment.map.boardBoundaryKicker") }}</p>
          <h3>{{ t("executionVisual.board.title") }}</h3>
        </div>
      </div>
      <div class="board-payload-boundary">
        <div
          class="board-payloads"
          :aria-label="t('executionVisual.containment.map.boardBoundaryAria')"
        >
          <span><CheckCircle2 :size="13" /> FlightGncPackage</span>
          <span><CheckCircle2 :size="13" /> BoardEventBindingPackage</span>
        </div>
        <span class="payload-rejected">
          <LockKeyhole :size="13" />
          {{ t("executionVisual.containment.map.rejectedChip") }}
        </span>
        <span class="payload-rejected">
          <LockKeyhole :size="13" />
          {{ t("executionVisual.containment.map.vehicleScenarioBlockedChip") }}
        </span>
      </div>
      <p class="board-rule">
        {{ t("executionVisual.containment.map.boardRule") }}
      </p>
    </div>

  </section>
</template>

<style scoped>
.authority-map {
  @apply mt-5 overflow-hidden border border-white/[0.1] bg-graphite-panel shadow-panel;
}
.map-heading {
  @apply flex flex-col gap-4 border-b border-white/[0.08] bg-gradient-to-r from-accent/[0.07] via-transparent to-warning/[0.04] px-5 py-5 lg:flex-row lg:items-center lg:justify-between;
}
.map-heading h2 {
  @apply mt-1 font-display text-lg font-semibold text-text-primary sm:text-xl;
}
.map-heading p:not(.map-kicker) {
  @apply mt-1 max-w-3xl text-sm leading-6 text-text-secondary;
}
.map-kicker {
  @apply font-mono text-[9px] font-semibold tracking-[0.12em] text-accent;
}
.prelaunch-lock {
  @apply inline-flex w-fit shrink-0 items-center gap-2 border border-warning/35 bg-warning/[0.07] px-3 py-2 text-xs font-semibold text-warning;
}
.authority-lanes {
  @apply grid gap-px bg-white/[0.08] lg:grid-cols-3;
}
.authority-lane {
  @apply relative flex min-w-0 flex-col bg-graphite px-4 py-4;
}
.lane-heading {
  @apply flex items-start gap-3;
}
.lane-number {
  @apply flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-white/[0.12] font-mono text-[9px] text-text-muted;
}
.lane-heading h3 {
  @apply font-display text-sm font-semibold text-text-primary;
}
.lane-heading p {
  @apply mt-0.5 text-xs leading-5 text-text-muted;
}
.artifact-stack {
  @apply mt-4 grid gap-2;
}
.single-artifact {
  @apply content-start;
}
.artifact-card {
  @apply grid min-h-[72px] min-w-0 grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-1 border px-3 py-3 text-start transition-colors;
}
.artifact-card > svg {
  @apply row-span-2;
}
.artifact-card strong {
  @apply block break-words font-display text-xs font-semibold text-text-primary;
}
.artifact-card small {
  @apply mt-1 block text-[11px] leading-4 text-text-muted;
}
.ground-card {
  @apply border-white/[0.07] bg-white/[0.015] text-text-muted;
}
.event-card {
  @apply border-accent/45 bg-accent/[0.065] text-accent;
}
.contained-card {
  @apply min-h-[58px] border-warning/25 bg-warning/[0.025] text-warning opacity-85 hover:border-warning/45 hover:bg-warning/[0.045];
}
.operations-card {
  @apply border-accent/30 bg-accent/[0.035] text-accent;
}
.artifact-status {
  @apply col-start-2 mt-1 w-fit border px-2 py-0.5 font-sans text-[9px] font-semibold;
}
.artifact-status.ready {
  @apply border-success/35 bg-success/[0.08] text-success;
}
.artifact-status.pending,
.artifact-status.required {
  @apply border-warning/30 bg-warning/[0.07] text-warning;
}
.artifact-status.contained {
  @apply border-warning/35 bg-warning/[0.08] text-warning;
}
.boundary-stop {
  @apply mt-auto flex min-h-[58px] items-center gap-2 border-t border-danger/25 pt-4 text-danger;
}
.boundary-stop > span {
  @apply flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-danger/40 font-mono text-sm;
}
.boundary-stop strong {
  @apply text-[11px] font-semibold;
}
.boundary-stop small {
  @apply ms-auto max-w-[15rem] text-end text-[10px] leading-4 text-text-muted;
}
.lane-transfer {
  @apply mt-auto flex min-h-[58px] items-center justify-center gap-2 border-t pt-4 text-center text-[11px] font-semibold;
}
.lane-transfer span {
  @apply font-mono text-base;
}
.contained-transfer {
  @apply border-warning/30 text-warning;
}
.board-boundary {
  @apply grid gap-4 border-t border-accent/25 bg-accent/[0.055] px-5 py-4 lg:grid-cols-[auto_minmax(0,1fr)] lg:items-center;
}
.board-identity {
  @apply flex items-center gap-3;
}
.board-icon {
  @apply flex h-10 w-10 items-center justify-center border border-accent/40 bg-accent/[0.1] text-accent;
}
.board-identity p {
  @apply font-mono text-[9px] font-semibold tracking-[0.1em] text-accent;
}
.board-identity h3 {
  @apply mt-0.5 font-display text-base font-semibold text-text-primary;
}
.board-payload-boundary {
  @apply flex flex-wrap gap-2 lg:justify-end;
}
.board-payloads {
  @apply flex flex-wrap gap-2;
}
.board-payloads span {
  @apply inline-flex items-center gap-1.5 border border-success/25 bg-success/[0.06] px-2.5 py-1.5 font-mono text-[9px] text-success;
}
.payload-rejected {
  @apply inline-flex items-center gap-1.5 border border-danger/35 bg-danger/[0.07] px-2.5 py-1.5 font-mono text-[9px] text-danger;
}
.board-rule {
  @apply text-xs leading-5 text-text-secondary lg:col-span-2;
}
.authority-map[dir="rtl"] .map-kicker,
.authority-map[dir="rtl"] .board-identity p {
  letter-spacing: normal;
}
.authority-map[dir="rtl"] .map-heading {
  background-image: linear-gradient(
    to left,
    rgb(79 184 214 / 0.07),
    transparent,
    rgb(240 191 0 / 0.04)
  );
}

@media (max-width: 639px) {
  .authority-map {
    @apply mt-3;
  }
  .map-heading {
    @apply px-4 py-4;
  }
  .boundary-stop {
    @apply flex-wrap;
  }
  .boundary-stop small {
    @apply ms-8 max-w-none text-start;
  }
}
</style>
