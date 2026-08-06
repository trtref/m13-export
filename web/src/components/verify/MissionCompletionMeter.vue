<script setup lang="ts">
/**
 * J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) — D-MIS-5
 *
 * Stage-2 Page 2.10 sub-component that surfaces "how much of the wizard
 * did the operator actually open?" to the operator BEFORE the sign
 * gate fires. Three responsibilities:
 *
 *   1. Render the visited/total/skipped breakdown so the operator
 *      sees their authoring coverage explicitly (was: invisible —
 *      readiness checklist only counted the 3 mandatory items, see
 *      D-MIS-5 founding scenario).
 *
 *   2. When ratio < 1.0, expose an «I acknowledge defaults will be
 *      used» checkbox. The parent (Page 2.10) wires `:acknowledged`
 *      into the `acknowledgePartial` flag that `useSimulationScenarioStore.
 *      signDraftServer` forwards to `POST /api/simulationScenarios/{id}/sign` —
 *      so a partial sign is a positive operator decision, not a
 *      silent default.
 *
 *   3. List the EXACT page slugs that would fall back to defaults —
 *      so the operator can decide whether each one matters for this
 *      mission (e.g. skipping `environment` is fine for a sandbox
 *      run, skipping `success` is high-stakes).
 *
 * The numbers come from `useSimulationScenarioStore.completionRatio` (a derived
 * `computed` over `draft.visitedPages` + the canonical
 * `SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS` list). The component itself is pure
 * presentation + a checkbox bound via v-model — Rule #36 honest
 * provenance: every value displayed traces directly to the backend-
 * captured projection.
 *
 * @req SR-DSN-COMPLETION-RATIO-TRANSPARENCY-001 Rule #82 Rule #36
 */
import { SIMULATION_SCENARIO_PAGE_BY_SLUG } from "@/types/simulationScenario";
import CompletionMeter from "@/components/wizard/CompletionMeter.vue";

interface Props {
  ratio: {
    visitedPages: readonly string[];
    totalPages: number;
    skippedPages: readonly string[];
    ratio: number;
  };
  acknowledged: boolean;
  disabled?: boolean;
}

defineProps<Props>();
const emit = defineEmits<{
  "update:acknowledged": [boolean];
}>();

function labelFor(slug: string): string {
  const meta = SIMULATION_SCENARIO_PAGE_BY_SLUG[slug];
  return meta ? `${meta.number} ${meta.title}` : slug;
}
</script>

<template>
  <CompletionMeter
    :ratio="ratio"
    :acknowledged="acknowledged"
    :disabled="disabled"
    :label-for="labelFor"
    test-id-prefix="mission"
    @update:acknowledged="emit('update:acknowledged', $event)"
  />
</template>
