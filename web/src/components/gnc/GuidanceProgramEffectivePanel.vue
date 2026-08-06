<script setup lang="ts">
/**
 * Stage 3 — Effective Guidance Program panel (J-GNC-FP plan §5.5 / §6.5).
 *
 * Renders the post-run `guidance_program_effective` summary so the operator
 * sees the REAL flight phase SEPARATELY from the active guidance step — the
 * plan's core anti-conflation goal (§6.5):
 *
 *   Flight phase : ExoatmCoast (8)
 *   Guidance step: Step 2 — passthrough
 *
 * Each authored segment shows which guidance law drove it and the flight phase
 * at which it activated / exited (read back from the closed-loop trace). A
 * segment that ran to end-of-flight shows "ran to end of flight"; one whose
 * guard phase was never reached (a frozen mid-segment, plan §5.3.1) shows
 * "never activated" — an honest gap, never a fabricated end (Rule #36).
 *
 * Presentational only: it takes the summary as a prop and never touches a
 * store, so it is trivially unit-mountable (Rule #22).
 *
 * @req Rule #22 Rule #23 Rule #36
 */
import { computed } from "vue";

import { t } from "@/i18n/useI18n";
import type {
  GncTraceSample,
  GuidanceProgramEffective,
} from "@/lib/mock-telemetry";
import { FLIGHT_PHASE_LABEL } from "@/types/enums/flight_phase.generated";

const props = defineProps<{
  /** The run's effective-program summary; null on open-loop / no-guidance. */
  effective?: GuidanceProgramEffective | null;
  /** Per-tick runtime evidence. The last program sample is labelled as such. */
  trace?: GncTraceSample[] | null;
  /** Cockpit canvas shows the lifecycle strip without expanding the full list. */
  compact?: boolean;
  /**
   * Shared linked-cursor time (s). When a finite time is pinned, the lifecycle
   * row and active-segment highlight track the runtime sample nearest that
   * time instead of the run's last program sample — so mode transitions read
   * as time-linked evidence tied to the same moment as the scene/charts
   * (J-GNC-UI-04). Null / non-finite ⇒ fall back to the last program sample.
   */
  cursorTimeS?: number | null;
}>();

const eff = computed<GuidanceProgramEffective | null>(
  () => props.effective ?? null,
);

function lastProgramSample(
  samples: ReadonlyArray<GncTraceSample>,
): GncTraceSample | null {
  for (let i = samples.length - 1; i >= 0; i -= 1) {
    const sample = samples[i];
    if (sample?.guidance.has_program) return sample;
  }
  return null;
}

/**
 * The runtime sample whose lifecycle state is displayed. When the shared
 * cursor is pinned to a finite time, resolve the program sample nearest that
 * time (no interpolation — honest nearest-sample); otherwise the last program
 * sample as before.
 */
const lifecycleSample = computed<GncTraceSample | null>(() => {
  const samples = props.trace ?? [];
  const cursor = props.cursorTimeS;
  if (cursor != null && Number.isFinite(cursor)) {
    let best: GncTraceSample | null = null;
    let bestDelta = Number.POSITIVE_INFINITY;
    for (const sample of samples) {
      if (!sample?.guidance.has_program || !Number.isFinite(sample.t)) continue;
      const delta = Math.abs(sample.t - cursor);
      if (delta < bestDelta) {
        bestDelta = delta;
        best = sample;
      }
    }
    if (best) return best;
  }
  return lastProgramSample(samples);
});

/** True when the displayed lifecycle row tracks the shared cursor. */
const cursorLinked = computed<boolean>(
  () =>
    props.cursorTimeS != null &&
    Number.isFinite(props.cursorTimeS) &&
    lifecycleSample.value !== null,
);

/** Authored segment index active at the displayed lifecycle sample, or null. */
const activeSegmentIndex = computed<number | null>(() => {
  const index = lifecycleSample.value?.guidance.program_authority_index;
  return typeof index === "number" && index >= 0 ? index : null;
});

function lawLabel(index: number | undefined): string {
  if (index == null || index < 0) return "—";
  const segment = eff.value?.segments.find(
    (candidate) => candidate.index === index,
  );
  return segment ? `${segment.law_id} (#${index + 1})` : `#${index + 1}`;
}

const calculatingLabel = computed<string>(() => {
  const guidance = lifecycleSample.value?.guidance;
  if (!guidance) return "—";
  const mask = guidance.program_calculating_mask ?? 0;
  const count =
    guidance.program_segment_count ?? eff.value?.segments.length ?? 0;
  const laws: string[] = [];
  for (let index = 0; index < count; index += 1) {
    if ((mask & (1 << index)) !== 0) laws.push(lawLabel(index));
  }
  return laws.length > 0 ? laws.join(" + ") : "—";
});

const authorityLabel = computed<string>(() =>
  lawLabel(lifecycleSample.value?.guidance.program_authority_index),
);

const controllerInputLabel = computed<string>(() => {
  const domains =
    lifecycleSample.value?.guidance.controller_selected_output_domains;
  if (domains == null) {
    return t("gncLiveLab.effProgramControllerInputUnavailable");
  }
  if (domains.length === 0) {
    return t("gncLiveLab.effProgramControllerInputNone");
  }
  return domains.join(" | ");
});

const referenceLabel = computed<string>(() => {
  const labels = ["law default", "mission start", "launch", "segment entry"];
  const ordinal = lifecycleSample.value?.guidance.program_reference_epoch;
  return ordinal == null ? "—" : (labels[ordinal] ?? `#${ordinal}`);
});

const preactivationLabel = computed<string>(() => {
  const labels = [
    "law default",
    "none",
    "initialize only",
    "full state evolution",
  ];
  const ordinal = lifecycleSample.value?.guidance.program_preactivation_policy;
  return ordinal == null ? "—" : (labels[ordinal] ?? `#${ordinal}`);
});

const blendLabel = computed<string>(() => {
  const guidance = lifecycleSample.value?.guidance;
  if (!guidance?.program_blending) return t("gncLiveLab.effProgramNoBlend");
  const alpha = guidance.program_blend_alpha;
  const percent =
    typeof alpha === "number" && Number.isFinite(alpha)
      ? `${(alpha * 100).toFixed(0)}%`
      : "—";
  return `${lawLabel(guidance.program_blend_from_index)} → ${lawLabel(
    guidance.program_blend_to_index,
  )} · ${percent}`;
});

const sourceLabel = computed<string>(() => {
  switch (eff.value?.source) {
    case "authored":
      return t("gncLiveLab.effProgramSourceAuthored");
    case "template":
      return t("gncLiveLab.effProgramSourceTemplate");
    case "single_law_default":
      return t("gncLiveLab.effProgramSourceSingleLaw");
    default:
      return "";
  }
});

/**
 * The lifecycle facts that sit behind the summary line. Data-driven so the five
 * label/value pairs share one markup path instead of five copies that drifted
 * apart in spacing (Rule #23).
 */
const authorityFactLabel = computed<string>(() =>
  t("gncLiveLab.effProgramAuthority"),
);

/** Which instant the lifecycle row describes, and whether the cursor chose it. */
const lifecycleTimeLabel = computed<string>(() => {
  const sample = lifecycleSample.value;
  if (!sample) return "";
  const time = sample.t.toFixed(3);
  return cursorLinked.value
    ? t("gncLiveLab.effProgramRuntimeStateAt", { time })
    : t("gncLiveLab.effProgramLastRuntimeState", { time });
});

const lifecycleFacts = computed<
  ReadonlyArray<{
    testId: string;
    label: string;
    value: string;
    valueClass: string;
  }>
>(() => [
  {
    testId: "gnc-guidance-calculating",
    label: t("gncLiveLab.effProgramCalculating"),
    value: calculatingLabel.value,
    valueClass: "ms-1 font-mono text-text-primary",
  },
  {
    testId: "gnc-controller-selected-input",
    label: t("gncLiveLab.effProgramControllerInput"),
    value: controllerInputLabel.value,
    valueClass: "ms-1 font-mono text-accent",
  },
  {
    testId: "gnc-guidance-reference",
    label: t("gncLiveLab.effProgramReference"),
    value: referenceLabel.value,
    valueClass: "ms-1 text-text-secondary",
  },
  {
    testId: "gnc-guidance-preactivation",
    label: t("gncLiveLab.effProgramPreactivation"),
    value: preactivationLabel.value,
    valueClass: "ms-1 text-text-secondary",
  },
  {
    testId: "gnc-guidance-blend",
    label: t("gncLiveLab.effProgramHandoff"),
    value: blendLabel.value,
    valueClass: "ms-1 text-text-secondary",
  },
]);

/** "Exoatmospheric coast (8)" — name + id so the operator sees that e.g.
 *  «خارج الجو» is ExoatmCoast (8) (plan §6.3/§6.5). */
function phaseLabel(id: number | null): string {
  if (id == null) return "";
  const name = (FLIGHT_PHASE_LABEL as Readonly<Record<number, string>>)[id];
  return `${name ?? id} (${id})`;
}
</script>

<template>
  <section
    class="border border-line/60 bg-graphite-surface/40"
    :class="
      compact
        ? 'h-[3.25rem] min-h-[3.25rem] overflow-hidden rounded px-3 py-2'
        : 'rounded-md p-3'
    "
    :data-density="compact ? 'compact' : 'full'"
    data-rule94-surface="guidance-program-effective"
    data-testid="gnc-eff-program"
  >
    <div
      :class="
        compact
          ? 'flex h-[2.125rem] min-w-0 flex-nowrap items-center gap-x-3'
          : undefined
      "
    >
      <header
        class="flex items-center gap-2"
        :class="
          compact
            ? 'min-w-0 flex-1 min-[900px]:flex-none'
            : 'mb-2 justify-between'
        "
      >
        <h4
          class="font-display text-xs font-medium text-text-primary"
          :class="compact ? 'min-w-0 truncate' : undefined"
        >
        {{ t("gncLiveLab.effProgramTitle") }}
      </h4>
      <span
        v-if="eff"
          class="hidden rounded border border-accent/40 bg-accent/10 px-2 py-0.5 text-3xs uppercase tracking-wide text-accent sm:inline-flex rtl:normal-case rtl:tracking-normal"
        data-testid="gnc-eff-program-source"
      >
        {{ sourceLabel }}
      </span>
    </header>

    <div
      v-if="lifecycleSample"
        class="text-3xs"
        :class="
          compact
            ? 'hidden min-w-0 flex-[1_1_48rem] flex-wrap items-center gap-x-2 gap-y-1 min-[900px]:flex'
            : 'mb-2 rounded border border-accent/25 bg-accent/[0.05] px-3 py-1.5'
        "
      data-testid="gnc-guidance-lifecycle"
    >
      <!--
        The lifecycle facts used to occupy a 5-column grid in which `Handoff`
        spanned four columns for a two-word value — three tall rows of mostly
        empty space directly above the trajectory chart, which was left
        squeezed. In the cockpit shell that height is taken FROM the plot.

        Restructured as: one always-visible summary line carrying the only two
        facts that must never be hidden — WHICH law is commanding, and AT WHAT
        INSTANT the state was read — with the remaining five facts one click
        away in a native disclosure. Nothing is removed; the default height is
        ~1 line instead of ~3 (Rule #94 — decision support first, Rule #88 —
        the authority value keeps its label at all times).
      -->
      <details
        class="group"
          :class="compact ? 'min-w-0 flex-[1_1_38rem]' : undefined"
        :open="!compact"
        data-testid="gnc-guidance-lifecycle-details"
      >
        <summary
            class="flex min-w-0 cursor-pointer list-none flex-wrap items-baseline gap-y-0.5"
            :class="compact ? 'gap-x-2' : 'gap-x-3'"
          data-testid="gnc-guidance-lifecycle-summary"
        >
          <span class="text-text-muted">{{ authorityFactLabel }}:</span>
          <span
            class="font-mono text-accent"
            data-testid="gnc-guidance-authority"
              >{{ authorityLabel }}</span
            >
          <span
            class="ms-auto text-text-muted"
            data-testid="gnc-guidance-lifecycle-time"
              >{{ lifecycleTimeLabel }}</span
            >
          <span
            class="text-text-tertiary underline decoration-dotted underline-offset-2 group-open:hidden"
            data-testid="gnc-guidance-lifecycle-more"
          >
            {{ t("gncLiveLab.effProgramMoreFacts") }}
          </span>
        </summary>

        <!--
          Dense wrapping row, not a fixed column grid: the values have wildly
          different widths, so a grid reserved the widest column for every one
          of them and paid for it in vertical space.
        -->
        <div
          class="mt-1 flex flex-wrap items-baseline gap-x-4 gap-y-0.5 border-t border-accent/15 pt-1"
          data-testid="gnc-guidance-lifecycle-facts"
        >
            <div v-for="fact in lifecycleFacts" :key="fact.testId">
            <span class="text-text-muted">{{ fact.label }}:</span>
              <span :class="fact.valueClass" :data-testid="fact.testId">{{
                fact.value
              }}</span>
          </div>
        </div>
      </details>

      <!--
        Never inside the disclosure: a blocked transition is a finding, and a
        finding the operator must expand something to see is a finding that
        does not exist (Rule #94).
      -->
      <div
        v-if="lifecycleSample.guidance.program_transition_blocked"
          class="text-warning"
          :class="
            compact
              ? 'shrink-0 rounded border border-warning/35 bg-warning/[0.06] px-2 py-0.5'
              : 'mt-1'
          "
        role="status"
        data-testid="gnc-guidance-transition-blocked"
      >
        {{ t("gncLiveLab.effProgramTransitionBlocked") }}
      </div>
    </div>

    <p
      v-if="!eff || eff.segments.length === 0"
      class="text-2xs text-text-muted"
        :class="compact ? 'hidden min-w-0 flex-1 min-[900px]:block' : undefined"
      data-testid="gnc-eff-program-empty"
    >
      {{ t("gncLiveLab.effProgramEmpty") }}
    </p>

      <!--
        The cockpit shell owns operational actions that share this evidence
        rail (for example Alerts). A named slot keeps the 52 px guidance
        surface reusable and prevents the parent from stacking a second card
        above the plots. Full-document consumers remain unchanged.
      -->
      <div
        v-if="compact && $slots.actions"
        class="ms-auto flex shrink-0 items-center"
        data-testid="gnc-eff-program-actions"
      >
        <slot name="actions" />
      </div>

    <ol
        v-if="eff && eff.segments.length > 0 && !compact"
      class="flex flex-col gap-2"
      data-testid="gnc-eff-program-list"
    >
      <li
        v-for="seg in eff.segments"
        :key="seg.index"
        class="rounded border px-3 py-2"
        :class="
          seg.index === activeSegmentIndex
            ? 'border-accent/60 bg-accent/[0.08]'
            : 'border-line/50 bg-graphite-deeper/60'
        "
        :data-active-segment="
          seg.index === activeSegmentIndex ? 'true' : undefined
        "
        data-testid="gnc-eff-program-segment"
      >
        <!-- Guidance step line — the AUTHORED decision -->
        <div class="flex items-baseline justify-between gap-2">
          <span class="text-3xs uppercase tracking-wide text-text-muted">
            {{ t("gncLiveLab.effProgramGuidanceStepCol") }}
          </span>
          <span class="flex items-baseline gap-1.5">
            <span
              v-if="seg.index === activeSegmentIndex"
              class="rounded border border-accent/50 bg-accent/10 px-1 py-0.5 text-3xs uppercase tracking-wide text-accent"
              data-testid="gnc-eff-program-active-badge"
            >
              {{ t("gncLiveLab.effProgramActiveNow") }}
            </span>
            <span
              class="font-mono text-xs text-text-primary"
              data-testid="gnc-eff-program-step-law"
            >
              {{ t("gncLiveLab.effProgramStep", { n: seg.index + 1 }) }} —
              {{ seg.law_id }}
            </span>
          </span>
        </div>
        <!-- Flight phase line — the REAL state, kept DISTINCT (plan §6.5) -->
        <div class="mt-1 flex items-baseline justify-between gap-2">
          <span class="text-3xs uppercase tracking-wide text-text-muted">
            {{ t("gncLiveLab.effProgramFlightPhaseCol") }}
          </span>
          <span
            class="text-2xs text-text-secondary"
            data-testid="gnc-eff-program-step-phase"
          >
            <template v-if="seg.activated_at_flight_phase != null">
              {{
                t("gncLiveLab.effProgramActiveFrom", {
                  phase: phaseLabel(seg.activated_at_flight_phase),
                })
              }}<template v-if="seg.exited_at_flight_phase != null">
                ·
                {{
                  t("gncLiveLab.effProgramExitedAt", {
                    phase: phaseLabel(seg.exited_at_flight_phase),
                  })
                  }}</template
                ><template v-else>
                  · {{ t("gncLiveLab.effProgramRanToEnd") }}</template
                >
            </template>
            <template v-else>
              {{ t("gncLiveLab.effProgramNotReached") }}
            </template>
          </span>
        </div>
      </li>
    </ol>
    </div>
  </section>
</template>
