<script setup lang="ts">
/**
 * Stage 3 — GNC Guidance Card — `J-GNC-LIVE-LAB.2.B.5`.
 *
 * Third real card on the GNC Live Lab dock. Guidance is authored as an
 * ordered **guidance program** (J-GNC-FP — GNC_FLIGHT_PHASE_GUIDANCE_
 * PROGRAM_PLAN §3.1/§6): a state machine of segments, each running one
 * guidance law until its exit guard fires on the live telemetry, then
 * the sequencer advances. The legacy boost/coast/terminal per-phase
 * pickers are GONE (plan §6.1) — the program is the ONLY authoring +
 * sequencing surface (a single law is authored as a one-segment
 * program, plan §6.2). "Flight phases" stay a READ-ONLY state the
 * runner reports + a guard input (`flight_phase_reached`), never a
 * guidance plan. The "choose one thing then hide alternatives"
 * semantics of `GncStepCard` don't fit this surface — we render a
 * direct template that keeps every program segment visible at once.
 *
 * Visual style stays borderless / airy / cyan-accent — same tokens as
 * `GncStepCard` (Rule #23 shared design language) — so the card sits
 * naturally in the dock stack.
 *
 * Backends:
 *   * 16 entries in `RUNNABLE_GUIDANCE_BACKENDS` (gnc_factories.py).
 *     No catalog-but-non-runnable ids today (the empty
 *     `GUIDANCE_NON_RUNNABLE_REASON` dict mirrors that). Chips come
 *     from `useAlgorithmRegistry('guidance')` (Rule #84 SSOT mirror)
 *     so a new guidance law in `gnc_factories.py` appears here the
 *     moment the meta lands.
 *   * `passthrough` is the segment default fallback (an empty program
 *     means the runner uses passthrough). Kept in the dropdown so the
 *     operator can pin it EXPLICITLY without going through the
 *     fallback path — Rule #36 honest.
 *
 * Essentials:
 *   * `pnGain` (PN navigation ratio N′, default 4.0) — surfaces ONLY
 *     when at least one program segment uses a PN-family backend
 *     (pn / apn / optimal-pn / pn-biased). The C++ runner uses the gain for ALL
 *     PN-family segments (broadcast scalar — see `gnc_factories::
 *     build_guidance_backend::_make_pn_config`). Rule #94 starting-
 *     point: defaults to 4.0 from `defaultGuidanceSpec()`, slider
 *     lands non-zero.
 *
 * Rule #18 spin filter (J-OOSC Phase 3, 2026-06-23): `stabilizationMode=
 * 'spin'` now HARD-filters the terminal-homing LOS-rate laws out of the
 * picker (`GUIDANCE_INCOMPATIBLE_WITH_SPIN` via `filterByStability`) — a
 * spin-stabilised airframe precesses ≥1 Hz so LOS-rate guidance nets zero
 * command over a rotation. Same `aerodynamics.stabilizationMode` SSOT
 * GncControlCard reads (Rule #23).
 *
 * Out of scope (intentional, slice 2.B.6+):
 *   * Advanced guidance knobs (`accelCmdMax`, `cruiseAltitudeM`,
 *     `liftDragRatio`, `bangBangLambda`, ...) — Advanced link to
 *     Page33Guidance until those migrate onto the card.
 *
 * @req Rule #1 Rule #18 Rule #23 Rule #34 Rule #36 Rule #38 Rule #84 Rule #94
 */
import { computed, ref, watch } from "vue";
import {
  Activity,
  AlertCircle,
  ArrowDown,
  ArrowUp,
  Plus,
  Route,
  SlidersHorizontal,
  Trash2,
  Wind,
} from "lucide-vue-next";

import {
  useAlgorithmRegistry,
  collectMisappliedGuidancePhaseWarnings,
  phaseApplicabilityReason,
  segmentEntryLawPhase,
  type LawPhase,
  type MisappliedGuidanceFinding,
} from "@/composables/useAlgorithmRegistry";
import { useIsAirBreathing } from "@/composables/useIsAirBreathing";
import { usePnSaturationHint } from "@/composables/usePnSaturationHint";
import {
  getDefaultMissileSpeedMps,
  pickRangeLd,
} from "@/composers/familyDesignProfile";
import {
  parsePitchScheduleCsv,
  validatePitchSchedule,
} from "@/composers/pitchSchedule";
import { designPitchSchedule } from "@/composers/designPitchSchedule";
import { resolveLineagePresetId } from "@/composers/lineage";
import {
  fetchGeneratedReferenceTrajectory,
  type ReferenceTrajectory,
} from "@/api/referenceTrajectory";
import {
  buildMissionGuidanceReferencePatch,
  missionGuidanceReferencePatchIsApplied,
} from "@/composers/missionGuidanceReference";
import { t } from "@/i18n/useI18n";
import type {
  AutothrottleSpec,
  GuidanceBackend,
  GuidanceGuard,
  GuidanceHandoffType,
  GuidancePhase,
  GuidancePreactivationPolicy,
  GuidanceReferenceEpoch,
  GuidanceResetPolicy,
  GuidanceSpec,
  PitchScheduleRow,
} from "@/types/gnc";
import type { AerodynamicsSpec } from "@/types/vehicle";
import {
  GUIDANCE_GUARDS_NEEDING_VALUE,
  GUIDANCE_TERMINAL_GUARDS,
  MAX_GUIDANCE_SEGMENTS,
  MAX_PITCH_SCHEDULE_POINTS,
} from "@/types/gnc";
import {
  FLIGHT_PHASE_IDS,
  FLIGHT_PHASE_LABEL,
} from "@/types/enums/flight_phase.generated";
import { useGncStore } from "@/stores/useGncStore";
import { useGncFieldValidation } from "@/composables/useGncFieldValidation";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

const gnc = useGncStore();
const mission = useSimulationScenarioStore();
const vehicle = useVehicleStore();

// J-GNC-LIVE-LAB.GUIDANCE-EXPERT — Rule #41 cross-stage handoff. The
// autothrottle + cruise altitude knobs both depend on the propulsion
// being air-breathing (turbofan/turbojet/ramjet/scramjet). When the
// answer flips to `false` the wire becomes inert (the C++ runner has
// no continuous throttle on a rocket), so we surface a disabled state
// + amber explanation rather than letting the operator author values
// the runner will silently drop. Same `useIsAirBreathing()` SSOT that
// Page33Guidance + the cruise-altitude gate consume (Rule #23).
const isAirBreathing = useIsAirBreathing();

const props = withDefaults(
  defineProps<{
    /** Marks the card as the currently-focused editing surface. */
    active?: boolean;
    /** Locked catalog-reference mode: tabs stay inspectable; authoring freezes. */
    readOnly?: boolean;
  }>(),
  { active: false, readOnly: false },
);

const isReadOnly = computed<boolean>(() => props.readOnly);
const readOnlyControlTitle = computed<string | undefined>(() =>
  isReadOnly.value ? t("gncGuidanceCard.readOnlyControl") : undefined,
);
const programSourceLabel = computed<string>(() =>
  isReadOnly.value
    ? t("gncGuidanceCard.programSourceCatalog")
    : t("gncGuidanceCard.programSourceDraft"),
);
const hasCatalogGuidanceTuning = computed<boolean>(() => {
  if (!isReadOnly.value) return false;
  const g = gnc.draft.guidance as {
    accelCmdMax?: number;
    losRateFilterCutoffHz?: number;
    optimalPnNPrime?: number;
  } | null;
  return (
    g != null &&
    (typeof g.accelCmdMax === "number" ||
      typeof g.losRateFilterCutoffHz === "number" ||
      typeof g.optimalPnNPrime === "number")
  );
});
const guidanceTuningSourceLabel = computed<string>(() =>
  hasCatalogGuidanceTuning.value
    ? t("gncGuidanceCard.tuningSourceCatalog")
    : t("gncGuidanceCard.tuningReadOnlySource"),
);

/** PN-family backends — they share `pn_gain` on the wire. */
const PN_FAMILY: ReadonlySet<GuidanceBackend> = new Set<GuidanceBackend>([
  "pn" as GuidanceBackend,
  "apn" as GuidanceBackend,
  "optimal-pn" as GuidanceBackend,
  "pn-biased" as GuidanceBackend,
]);

/**
 * Chips computed FROM the algorithm registry (Rule #84 SSOT mirror).
 * Returns the 16 runnable guidance backends + display_name. The
 * `applicable_phases` field per algorithm is NOT used to per-phase
 * filter here — the Pydantic + runtime accept ANY guidance backend
 * per phase, so a hard filter would over-constrain. The advisory
 * "this guidance law normally runs in <phase>" is documented in the
 * legacy Page33Guidance hints.
 *
 * Slice 2.B.6 — the allocator-axis filter (Rule #18 actuator dim)
 * surfaces here too: a guidance law that REQUIRES a specific
 * allocator (e.g. bang-bang → rcs/blended, igc → fins) lights up
 * `actuatorIncompatibilityReason` when the operator picks an
 * incompatible allocator. The option in the dropdown is rendered
 * `disabled` with the reason as `title` (operator sees WHY it's
 * unavailable rather than silently 422-ing on the next run).
 */
const {
  algorithms,
  actuatorIncompatibilityReason,
  launcherIncompatibilityReason,
} = useAlgorithmRegistry(
  "guidance",
  undefined,
  // Reactive stability/launcher filters:
  //   * J-OOSC Phase 3 (Rule #18) — `stabilizationMode='spin'` HARD-filters
  //     terminal-homing LOS-rate guidance (PN/APN/optimal-PN/pure-pursuit/
  //     lead-collision/CLOS/IGC/bang-bang/sliding-mode/impact-angle) out of
  //     the picker via `GUIDANCE_INCOMPATIBLE_WITH_SPIN` — a spin-stabilised
  //     airframe precesses ≥1 Hz so LOS-rate guidance nets zero command over a
  //     rotation. Same `aerodynamics.stabilizationMode` SSOT GncControlCard
  //     reads (Rule #23).
  //   * J-LGB (Rule #18 + Rule #41) — the Page 2.3 launcher archetype drives
  //     the SOFT `launcherIncompatibilityReason` warning (a non-vertical-
  //     release archetype vs a free vertical-launch boost law).
  () => ({
    stabilizationMode:
      (vehicle.draft.aerodynamics as AerodynamicsSpec | null)
        ?.stabilizationMode ?? null,
    launcherArchetype: mission.draft.launchMode?.launcher_type ?? null,
  }),
  undefined,
  () => gnc.draft.allocation?.backend,
);

const chips = computed<
  ReadonlyArray<{
    id: GuidanceBackend;
    label: string;
    incompatibilityReason?: string;
    applicablePhases: readonly string[];
  }>
>(() =>
  algorithms.value.map((a) => ({
    id: a.id as GuidanceBackend,
    label: a.display_name,
    // Rule #18 — surface either the actuator-axis OR the launcher-axis
    // (J-LGB) incompatibility. Actuator takes precedence (it's a harder
    // mismatch: the allocator literally cannot realise the command),
    // launcher is the softer attitude-handoff note (Rule #41).
    incompatibilityReason:
      actuatorIncompatibilityReason(a.id) ??
      launcherIncompatibilityReason(a.id) ??
      undefined,
    // Rule #23 SoT — the per-segment misapplied-guidance advisory uses the
    // DESIGN-REGIME phases {boost,midcourse,terminal}
    // (`gnc_factories.LAW_APPLICABLE_PHASES`, surfaced as `design_phases`), NOT
    // the wizard-bucket `applicable_phases` {boost,coast,terminal}
    // (`GUIDANCE_PHASE_COMPAT`) — the two vocabularies are incompatible
    // (coast ≠ midcourse), so comparing against a resolved LAW-phase must use
    // `design_phases` to match the server (Rule #14). An empty array means
    // "no design-regime declared" ⇒ the advisory does not pre-judge (Rule #36).
    applicablePhases: a.design_phases ?? [],
  })),
);

function metadataForLaw(lawId: GuidanceBackend) {
  return algorithms.value.find((algorithm) => algorithm.id === lawId) ?? null;
}

function lifecycleOptionDisabled(
  lawId: GuidanceBackend,
  field:
    | "guidance_reference_epoch"
    | "guidance_preactivation_policy"
    | "guidance_reset_policy",
  option: string,
): boolean {
  const required = metadataForLaw(lawId)?.[field];
  return required != null && option !== "law_default" && option !== required;
}

function segmentHasNoCommandAuthority(index: number): boolean {
  const segment = program.value[index];
  if (!segment) return false;
  const metadata = metadataForLaw(segment.lawId);
  return (
    metadata?.guidance_default_output_composition === "none" ||
    (metadata?.guidance_default_output_domains != null &&
      metadata.guidance_default_output_domains.length === 0)
  );
}

function sameDomains(
  left: readonly string[],
  right: readonly string[],
): boolean {
  if (left.length !== right.length) return false;
  const sortedLeft = [...left].sort();
  const sortedRight = [...right].sort();
  return sortedLeft.every((domain, index) => domain === sortedRight[index]);
}

/** Mirrors the C++ crossfade contract using registry metadata as an authoring
 * guard. Missing metadata fails closed: an unknown command contract cannot be
 * asserted compatible and must never produce an option that /api/runs rejects. */
function lawsAllowCrossfade(
  fromLaw: GuidanceBackend,
  toLaw: GuidanceBackend,
): boolean {
  const from = metadataForLaw(fromLaw);
  const to = metadataForLaw(toLaw);
  if (
    !from?.guidance_default_output_composition ||
    !to?.guidance_default_output_composition ||
    !from.guidance_default_output_domains ||
    !to.guidance_default_output_domains
  )
    return false;
  if (
    from.guidance_default_output_composition === "alternatives" ||
    to.guidance_default_output_composition === "alternatives"
  )
    return false;
  if (
    from.guidance_default_output_composition !==
      to.guidance_default_output_composition ||
    (from.guidance_default_output_composition !== "single" &&
      from.guidance_default_output_composition !== "compound")
  )
    return false;
  return sameDomains(
    from.guidance_default_output_domains,
    to.guidance_default_output_domains,
  );
}

function lawsAllowAccelerationSlew(
  fromLaw: GuidanceBackend,
  toLaw: GuidanceBackend,
): boolean {
  const from = metadataForLaw(fromLaw);
  const to = metadataForLaw(toLaw);
  if (
    !from?.guidance_default_output_composition ||
    !to?.guidance_default_output_composition ||
    !from.guidance_default_output_domains ||
    !to.guidance_default_output_domains
  )
    return false;
  return (
    from.guidance_default_output_composition === "single" &&
    to.guidance_default_output_composition === "single" &&
    sameDomains(from.guidance_default_output_domains, ["acceleration_ned"]) &&
    sameDomains(to.guidance_default_output_domains, ["acceleration_ned"])
  );
}

function segmentCrossfadeReason(i: number): string | null {
  if (i <= 0) return null;
  const from = program.value[i - 1];
  const to = program.value[i];
  if (!from || !to) return t("gncGuidanceCard.handoffCrossfadeIncompatible");
  if (lawsAllowCrossfade(from.lawId, to.lawId)) {
    return null;
  }
  return t("gncGuidanceCard.handoffCrossfadeIncompatible");
}

function segmentSlewReason(i: number): string | null {
  if (i <= 0) return null;
  const from = program.value[i - 1];
  const to = program.value[i];
  if (!from || !to) return t("gncGuidanceCard.handoffSlewIncompatible");
  if (lawsAllowAccelerationSlew(from.lawId, to.lawId)) {
    return null;
  }
  return t("gncGuidanceCard.handoffSlewIncompatible");
}

function segmentHandoffValidationReason(i: number): string | null {
  const segment = program.value[i];
  if (!segment) return null;
  if (segment.handoffType === "crossfade" && segmentCrossfadeReason(i)) {
    return segmentCrossfadeReason(i);
  }
  if ((segment.handoffSlewRateMps3 ?? 0) > 0 && segmentSlewReason(i)) {
    return segmentSlewReason(i);
  }
  return null;
}

// ── Program-derived state (J-GNC-FP §6.1) ────────────────────────────
// The legacy boost/coast/terminal pickers are gone; the guidance PROGRAM is
// the only authoring surface. Every "which families are in play" derivation
// reads the set of law ids ACROSS the program segments.
const programLawIds = computed<ReadonlySet<GuidanceBackend>>(() => {
  const ids = new Set<GuidanceBackend>();
  for (const seg of gnc.draft.guidance?.program ?? []) {
    if (seg.lawId) ids.add(seg.lawId);
  }
  return ids;
});

// ── PN gain essential (broadcast across PN-family segments) ──────────

const anyPnBackend = computed<boolean>(() =>
  [...programLawIds.value].some((b) => PN_FAMILY.has(b)),
);

const pnGain = computed<number>(() => gnc.draft.guidance?.pnGain ?? 4.0);

// Retain the authored value in the draft even when invalid. The synchronous
// run preflight rejects it, so the value visible to the operator can never be
// replaced silently by a previous/default value on the execution wire.
const pnGainInput = ref<string>(String(pnGain.value));
const parsedPnGainInput = computed<number>(() => Number(pnGainInput.value));
const pnGainValid = useGncFieldValidation(parsedPnGainInput, {
  min: 2,
  max: 10,
  custom: () =>
    parsedPnGainInput.value <= 2
      ? t("gncGuidanceCard.pnGainExclusiveMinError")
      : null,
});

watch(pnGain, (value) => {
  if (value !== parsedPnGainInput.value) pnGainInput.value = String(value);
});

function setPnGain(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.guidance;
  if (!existing) return;
  gnc.update({ guidance: { ...existing, pnGain: value } });
}

function setPnGainInput(raw: string): void {
  pnGainInput.value = raw;
  const value = Number(raw);
  if (Number.isFinite(value)) setPnGain(value);
}

// ── Guidance program (J-GNC-PROGRAM) — user-authored guidance state machine ──
// An ordered list of segments, each running a guidance law until its exit
// guard fires on the live telemetry, then the sequencer advances. When
// non-empty it is sent on the run wire as `guidance_program` (the ONLY
// sequencing path — there are no per-phase pickers anymore; the server runs a
// GuidanceProgramGuidance — see useSimStore wire assembly + the Python
// build_guidance_program factory). The last segment's guard must be a terminal
// guard (immediate / manual) — it runs to end-of-flight.

const program = computed<GuidancePhase[]>(
  () => gnc.draft.guidance?.program ?? [],
);

function segmentReachabilityWarning(index: number): string | null {
  return (
    (gnc.lastValidation?.warnings ?? []).find(
      (issue) =>
        issue.type.startsWith("reachability.guidance_phase_") &&
        issue.loc.length >= 3 &&
        issue.loc[0] === "guidance" &&
        issue.loc[1] === "program" &&
        issue.loc[2] === String(index),
    )?.msg ?? null
  );
}

// Guard catalog — snake_case ids mirror the server GuidanceGuard Literal
// (schemas._GUIDANCE_GUARD_LITERAL). Order = picker order.
const GUARD_OPTIONS: ReadonlyArray<{ id: GuidanceGuard; labelKey: string }> = [
  { id: "immediate", labelKey: "gncGuidanceCard.guardImmediate" },
  { id: "time_since_start", labelKey: "gncGuidanceCard.guardTimeSinceStart" },
  {
    id: "time_since_ignition",
    labelKey: "gncGuidanceCard.guardTimeSinceIgnition",
  },
  { id: "altitude_above", labelKey: "gncGuidanceCard.guardAltitudeAbove" },
  { id: "altitude_below", labelKey: "gncGuidanceCard.guardAltitudeBelow" },
  { id: "velocity_above", labelKey: "gncGuidanceCard.guardVelocityAbove" },
  { id: "velocity_below", labelKey: "gncGuidanceCard.guardVelocityBelow" },
  { id: "burnout", labelKey: "gncGuidanceCard.guardBurnout" },
  {
    id: "flight_phase_reached",
    labelKey: "gncGuidanceCard.guardFlightPhaseReached",
  },
  { id: "range_to_go_below", labelKey: "gncGuidanceCard.guardRangeToGoBelow" },
  { id: "manual", labelKey: "gncGuidanceCard.guardManual" },
];

function guardNeedsValue(g: GuidanceGuard): boolean {
  return GUIDANCE_GUARDS_NEEDING_VALUE.has(g);
}

function guardOptionDisabled(index: number, guard: GuidanceGuard): boolean {
  const isFinal = index === program.value.length - 1;
  return isFinal
    ? !GUIDANCE_TERMINAL_GUARDS.has(guard)
    : GUIDANCE_TERMINAL_GUARDS.has(guard);
}

function writeProgram(next: GuidancePhase[]): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.guidance;
  // Rule #94 starting-point: PN gain defaults to 4.0 (Zarchan §8 canonical,
  // also the C++ ProportionalNavigationParams.pn_gain default).
  const seed: GuidanceSpec = existing ?? { pnGain: 4.0 };
  gnc.update({ guidance: { ...seed, program: next } });
}

function addSegment(): void {
  if (program.value.length >= MAX_GUIDANCE_SEGMENTS) return;
  const next = program.value.slice();
  // Appending turns the old final row into a transition row. A terminal
  // sentinel there is invalid: immediate/manual are both non-firing final
  // sentinels and never advance autonomously. Pitch-program has a declared
  // physical boundary (burnout). Other laws receive an explicit zero-second
  // time guard: zero is the neutral, immediately-eligible transition and is
  // visible/editable in the row. Persisting null here used to create a draft
  // the backend necessarily rejected before the operator could continue.
  const previous = next[next.length - 1];
  if (previous && GUIDANCE_TERMINAL_GUARDS.has(previous.guard)) {
    next[next.length - 1] = {
      ...previous,
      guard:
        previous.lawId === "pitch-program" ? "burnout" : "time_since_start",
      guardValue: previous.lawId === "pitch-program" ? null : 0,
    };
  }
  // The appended row is now the sole terminal row.
  writeProgram([
    ...next,
    {
      lawId: "passthrough" as GuidanceBackend,
      guard: "immediate",
      guardValue: null,
      referenceEpoch: "law_default",
      preactivationPolicy: "law_default",
      resetPolicy: "law_default",
      guardDwellS: 0,
      handoffType: "immediate",
      handoffDurationS: 0,
      handoffSlewRateMps3: 0,
    },
  ]);
}

function removeSegment(i: number): void {
  const next = program.value.slice();
  next.splice(i, 1);
  writeProgram(next);
}

function moveSegment(i: number, dir: -1 | 1): void {
  const j = i + dir;
  if (j < 0 || j >= program.value.length) return;
  const next = program.value.slice();
  const tmp = next[i];
  next[i] = next[j];
  next[j] = tmp;
  // A terminal sentinel belongs only to the final row. Reordering must not
  // create a draft which the same UI can display but only the server rejects.
  for (let index = 0; index < next.length; index += 1) {
    const segment = next[index]!;
    const isFinal = index === next.length - 1;
    if (!isFinal && GUIDANCE_TERMINAL_GUARDS.has(segment.guard)) {
      next[index] = {
        ...segment,
        guard:
          segment.lawId === "pitch-program" ? "burnout" : "time_since_start",
        guardValue: segment.lawId === "pitch-program" ? null : 0,
      };
    } else if (isFinal && !GUIDANCE_TERMINAL_GUARDS.has(segment.guard)) {
      next[index] = { ...segment, guard: "manual", guardValue: null };
    }
  }
  writeProgram(next);
}

function normalizeHandoffForProgram(
  next: GuidancePhase[],
  handoffIndex: number,
): void {
  if (handoffIndex <= 0 || handoffIndex >= next.length) return;
  const from = next[handoffIndex - 1]!;
  const to = next[handoffIndex]!;
  const patch: Partial<GuidancePhase> = {};
  if (
    to.handoffType === "crossfade" &&
    lawsAllowCrossfade(from.lawId, to.lawId) === false
  ) {
    patch.handoffType = "immediate";
    patch.handoffDurationS = 0;
  }
  if (
    (to.handoffSlewRateMps3 ?? 0) > 0 &&
    lawsAllowAccelerationSlew(from.lawId, to.lawId) === false
  ) {
    patch.handoffSlewRateMps3 = 0;
  }
  if (Object.keys(patch).length > 0) {
    next[handoffIndex] = { ...to, ...patch };
  }
}

function setSegmentLaw(i: number, lawId: GuidanceBackend): void {
  const next = program.value.slice();
  // Stateful laws own their mathematical lifecycle. PN-biased integrates an
  // applied command, so its reference/state begins only when the segment owns
  // authority; shadow evolution would consume an unapplied bias. Other laws
  // retain their declared law defaults.
  const lifecycle =
    lawId === "pn-biased"
      ? {
          referenceEpoch: "segment_entry" as GuidanceReferenceEpoch,
          preactivationPolicy: "none" as GuidancePreactivationPolicy,
          resetPolicy: "segment_entry" as GuidanceResetPolicy,
        }
      : {
          referenceEpoch: "law_default" as GuidanceReferenceEpoch,
          preactivationPolicy: "law_default" as GuidancePreactivationPolicy,
          resetPolicy: "law_default" as GuidanceResetPolicy,
        };
  next[i] = { ...next[i], lawId, ...lifecycle };
  normalizeHandoffForProgram(next, i);
  normalizeHandoffForProgram(next, i + 1);
  writeProgram(next);
}

function updateSegment(i: number, patch: Partial<GuidancePhase>): void {
  const next = program.value.slice();
  next[i] = { ...next[i], ...patch };
  writeProgram(next);
}

function setSegmentReferenceEpoch(
  i: number,
  value: GuidanceReferenceEpoch,
): void {
  updateSegment(i, { referenceEpoch: value });
}

function setSegmentPreactivation(
  i: number,
  value: GuidancePreactivationPolicy,
): void {
  updateSegment(i, { preactivationPolicy: value });
}

function setSegmentResetPolicy(i: number, value: GuidanceResetPolicy): void {
  updateSegment(i, { resetPolicy: value });
}

function finiteNonnegative(raw: string): number {
  const value = Number(raw);
  return Number.isFinite(value) && value >= 0 ? value : 0;
}

function setSegmentHandoff(i: number, value: GuidanceHandoffType): void {
  if (value === "crossfade" && segmentCrossfadeReason(i)) return;
  updateSegment(i, {
    handoffType: value,
    handoffDurationS:
      value === "crossfade"
        ? Math.max(program.value[i]?.handoffDurationS ?? 0, 0.1)
        : 0,
  });
}

function setSegmentGuard(i: number, guard: GuidanceGuard): void {
  const next = program.value.slice();
  // Drop a stale threshold when switching to a no-threshold guard (the wire
  // sends null; the server ignores guard_value for those guards anyway).
  const guardValue = GUIDANCE_GUARDS_NEEDING_VALUE.has(guard)
    ? (next[i].guardValue ?? 0)
    : null;
  next[i] = { ...next[i], guard, guardValue };
  writeProgram(next);
}

function setSegmentValue(i: number, raw: string): void {
  const next = program.value.slice();
  const num = raw.trim() === "" ? null : Number(raw);
  next[i] = {
    ...next[i],
    // Preserve a finite invalid value exactly as typed. The inline error and
    // synchronous run preflight then reject those visible bytes; replacing a
    // negative value with null would hide the cause and repeat the old
    // "display differs from execution" failure mode.
    guardValue: num !== null && Number.isFinite(num) ? num : null,
  };
  writeProgram(next);
}

function segmentGuardValueIssue(segment: GuidancePhase): string | null {
  if (!guardNeedsValue(segment.guard)) return null;
  const value = segment.guardValue;
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return t("gncGuidanceCard.guardValueRequired");
  }
  if (
    value < 0 &&
    (segment.guard === "time_since_start" ||
      segment.guard === "time_since_ignition" ||
      segment.guard === "velocity_above" ||
      segment.guard === "velocity_below" ||
      segment.guard === "range_to_go_below")
  ) {
    return t("gncGuidanceCard.guardValueNonnegative");
  }
  return null;
}

// ── flight_phase_reached guard — CLOSED phase-name dropdown (J-GNC-FP §6.3) ──
// The wire carries an OFFICIAL flight-phase id, NEVER a free number. The picker
// offers ONLY the natural phases 0–14 (the generated FlightPhase SSOT); the
// diagnostic SafeMode(255) is never a transition guard (mirrors
// schemas._GUIDANCE_FLIGHT_PHASES_ALLOWED + the server backstop).
const GUIDANCE_PHASE_OPTIONS: ReadonlyArray<{ id: number; label: string }> =
  FLIGHT_PHASE_IDS.filter((id) => id <= 14).map((id) => ({
    id,
    // "Exoatmospheric coast (8)" — show the name AND the id so the operator
    // sees that e.g. «خارج الجو» is ExoatmCoast (8) (plan §6.3).
    label: `${(FLIGHT_PHASE_LABEL as Readonly<Record<number, string>>)[id] ?? id} (${id})`,
  }));

function setSegmentPhase(i: number, raw: string): void {
  const next = program.value.slice();
  const num = raw.trim() === "" ? null : Number(raw);
  next[i] = {
    ...next[i],
    guardValue: num !== null && Number.isFinite(num) ? num : null,
  };
  writeProgram(next);
}

/** Mirrors the runtime guard contract exactly: the guard fires on the selected
 * phase OR any later numeric phase (`flight_phase >= guard_value`). */
function segmentUsesPhaseReachedGuard(i: number): boolean {
  const seg = program.value[i];
  return seg?.guard === "flight_phase_reached";
}

// ── J-APE Phase 2 — per-segment phase-applicability warnings ───────────
// plan §4.2 / §5.3.2: when a guidance law's `applicable_phases` does not
// include the segment's entry law-phase, the segment is flagged. The
// operator sees (a) a red border + reason text on the segment row,
// (b) the dropdown disables options whose `applicable_phases` would also
// be violated at this position, and (c) a per-segment `forcePhaseOverride`
// checkbox that downgrades the violation from a hard error to an
// acknowledged advisory (server-side enforced by the Pydantic
// `field_validator` in J-APE Phase 4).

/**
 * Per-segment findings cache. `findingsForSegment(i)` returns the
 * `MisappliedGuidanceFinding` for the law currently seated at index `i`,
 * or `null` if the law applies to the segment's entry law-phase (or the
 * operator has ticked `forcePhaseOverride` and we want to show the
 * "acknowledged" colour rather than the hard-violation colour).
 *
 * The cache is keyed by segment index because the program array is
 * mutated immutably (`writeProgram`) — a change to any segment invalidates
 * the parent reactive dep, so a simple `computed` over `program.value`
 * is sufficient (no deep watch required).
 */
const segmentPhaseFindings = computed<
  ReadonlyArray<MisappliedGuidanceFinding | null>
>(() => {
  const segs = program.value;
  if (segs.length === 0) return [];
  // J-APE SSOT — build the law-id → DESIGN-REGIME phases map from the registry's
  // `design_phases` field (mirror of `gnc_factories.LAW_APPLICABLE_PHASES`,
  // {boost,midcourse,terminal}). This is the SAME data + vocabulary the server's
  // `collect_misapplied_guidance_warnings` uses — NOT the wizard-bucket
  // `applicable_phases` {boost,coast,terminal}, whose `coast` can never match a
  // resolved law-phase `midcourse` and caused false positives (Rule #14/#23).
  const lawApplicablePhases: Record<string, readonly LawPhase[]> = {};
  for (const a of algorithms.value) {
    const ap = (a as { design_phases?: readonly string[] }).design_phases;
    if (ap) lawApplicablePhases[a.id] = ap as readonly LawPhase[];
  }
  // The collector returns a COMPACT list (one finding per misapplied segment,
  // carrying `.segmentIndex`). Re-key it into a per-segment array so
  // `segmentPhaseFindings.value[i]` is segment `i`'s finding (or null). The
  // collector already downgrades an overridden segment to severity='warn'
  // (forceOverride=true), so the template decides border vs acknowledged from
  // the finding's severity — no remapping here (Rule #14 parity).
  const bySegment: (MisappliedGuidanceFinding | null)[] = segs.map(() => null);
  for (const f of collectMisappliedGuidancePhaseWarnings(
    segs as unknown as ReadonlyArray<Record<string, unknown>>,
    lawApplicablePhases,
  )) {
    bySegment[f.segmentIndex] = f;
  }
  return bySegment;
});

/** True when segment `i` has an un-acked phase-applicability violation (red
 * border). An acknowledged override downgrades to severity='warn' → no border. */
function segmentPhaseViolation(i: number): boolean {
  const f = segmentPhaseFindings.value[i];
  return f != null && f.severity === "error";
}

/** Reason text for segment `i`, or `""` when the law applies. */
function segmentPhaseReason(i: number): string {
  return segmentPhaseFindings.value[i]?.message ?? "";
}

/**
 * Per-segment, per-option disable predicate for the dropdown. An option is
 * disabled when (a) the registry already hard-marks it incompatible
 * (`chip.incompatibilityReason` — spin / launcher), OR (b) the option's
 * `applicable_phases` excludes the segment's entry law-phase. The reason
 * text is the SSOT `phaseApplicabilityReason` helper so the operator
 * sees the same wording the server emits.
 *
 * Returns the disable reason (string) or `undefined` when the option is
 * selectable. Drives both the `disabled` attr and the `title` tooltip.
 */
function segmentOptionDisableReason(
  segIdx: number,
  chip: { id: GuidanceBackend; applicablePhases: readonly string[] },
): string | undefined {
  // (a) hard incompatibility (spin / launcher) — already on the chip.
  if (chips.value.find((c) => c.id === chip.id)?.incompatibilityReason) {
    return chips.value.find((c) => c.id === chip.id)?.incompatibilityReason;
  }
  // (b) J-APE Phase 2 — phase incompatibility at this segment's entry.
  const seg = program.value[segIdx];
  if (!seg) return undefined;
  const resolvedPhase = segmentEntryLawPhase(
    program.value as unknown as ReadonlyArray<Record<string, unknown>>,
    segIdx,
  );
  const reason = phaseApplicabilityReason(
    chip.id,
    resolvedPhase,
    chip.applicablePhases,
  );
  return reason ?? undefined;
}

/** Flip the per-segment `forcePhaseOverride` flag (plan §5.3.2). */
function setSegmentForcePhaseOverride(i: number, value: boolean): void {
  const next = program.value.slice();
  next[i] = { ...next[i], forcePhaseOverride: value };
  writeProgram(next);
}

// Rule #94 hint — the server 422s when the last segment's guard is not a
// terminal guard; surface it here (non-blocking; the server is the authority).
const programLastGuardValid = computed<boolean>(() => {
  const p = program.value;
  return p.length === 0 || GUIDANCE_TERMINAL_GUARDS.has(p[p.length - 1].guard);
});

const programMiddleGuardsValid = computed<boolean>(() =>
  program.value
    .slice(0, -1)
    .every((segment) => !GUIDANCE_TERMINAL_GUARDS.has(segment.guard)),
);

// ── Summary label (header right side) ────────────────────────────────

/**
 * Compact program summary in the header (e.g. "Pitch program → Passthrough →
 * APN"). "—" when no program is authored yet (Rule #36 honest — the runner
 * falls back to passthrough but we do not fabricate that name).
 */
const summary = computed<string>(() => {
  const labelById = new Map<string, string>(
    chips.value.map((c) => [c.id, c.label]),
  );
  const segs = program.value;
  if (segs.length === 0) return "—";
  return segs.map((s) => labelById.get(s.lawId) ?? s.lawId).join(" → ");
});

// ── Advanced — output-scoped + per-family knobs (J-GNC-LIVE-LAB.GUIDANCE-ADV)
// All knobs live on `gnc.draft.guidance` (extending the spec). Each
// undefined ⇒ C++ canonical default. Conditional families render only
// when their backend is picked in any phase (Rule #94 — no clutter).

type GuidanceCardTab = "program" | "tuning" | "diagnostics";

const activeTab = ref<GuidanceCardTab>("program");
const TABS: readonly GuidanceCardTab[] = [
  "program",
  "tuning",
  "diagnostics",
] as const;

type GuidanceAdvanced = {
  // J-GNC-LIVE-LAB.GUIDANCE-ADV (output-scoped + 3 families)
  accelCmdMax?: number;
  losRateFilterCutoffHz?: number;
  cruiseAltitudeM?: number;
  seaSkimAltitudeM?: number;
  // J-M130-FIX2 — boost-phase climb / altitude-hold set-point (m MSL).
  boostAltHoldAltitudeM?: number;
  // J-QABTHAH1-WINGLESS-FIX — direct-fin PID tuning (bypasses cascade).
  boostAltHoldDirectFinOutput?: boolean;
  boostAltHoldKp?: number;
  boostAltHoldKi?: number;
  boostAltHoldKd?: number;
  boostAltHoldCmdLimitRad?: number;
  // J-QABTHAH1-BOOST-RATE-LOOP — inner body-pitch-rate damping gain
  // (rad fin per rad/s). Quiets the wingless-airframe boost desaturation ring.
  boostAltHoldKRateDamp?: number;
  // J-M130-FIX3 — biased-PN impact-angle constraint (deg, up-positive) +
  // Bref bias-decay time constant (s).
  impactAngleDeg?: number;
  tauBiasS?: number;
  liftDragRatio?: number;
  optimalPnNPrime?: number;
  // J-GNC-LIVE-LAB.GUIDANCE-ADV-MORE (7 remaining families)
  // bang-bang RCS (Wertz §18.6): λ + U_max + ε
  bangBangLambda?: number;
  bangBangUMaxMps2?: number;
  bangBangEpsilon?: number;
  // CLOS beam-rider: Kp + Kd
  closKp?: number;
  closKd?: number;
  // Integrated Guidance-Control: N + angular accel max
  igcN?: number;
  igcAngularAccelMaxRadS2?: number;
  // Impact-angle: N1 + N2 + terminal γ
  impactAngleN1?: number;
  impactAngleN2?: number;
  impactAngleGammaDeg?: number;
  // SMC guidance: K + Φ
  smcK?: number;
  smcPhi?: number;
  // Pure pursuit / lead collision: heading-rate gain
  purePursuitK?: number;
  // Pitch program: mode (enum) + burnout pitch + tabulated θ(t) schedule
  pitchProgramMode?: "gravity-turn" | "programmed" | "tabulated";
  pitchProgramBurnoutPitchDeg?: number;
  pitchSchedule?: PitchScheduleRow[];
  // J-INFLUENCE.3.UI — accel-path guidance gains (Rule #99). Added to the
  // draft type + wire by commit d03c0f5 (GuidanceParams 22→25) and rendered by
  // the k_alt/k_vz/k_γ inputs below; this local mirror was left stale, so the
  // readAdv/writeAdv calls referencing these keys failed to typecheck. Sync it
  // so the operator's authoring path is fully typed (the Live Lab run builder
  // forwards these — J-GNC-LIVELAB-PARITY).
  kAltAccelMps2PerM?: number | null;
  kVzAccelMps2PerMps?: number | null;
  kGammaAccel?: number | null;
  // J-GUIDANCE-ATT-GAINS (2026-07-10) — Cruise/Glide/PnBiased attitude-path
  // gains (Rule #99). Twins of the accel-path gains above for the attitude /
  // quaternion command consumed by every non-three-loop autopilot (lqr, indi,
  // sdre, h-infinity, smc). Each null/undefined ⇒ C++ default (Rule #20).
  cruiseAlphaTrimDeg?: number | null;
  cruiseKAlt?: number | null;
  cruiseKVz?: number | null;
  cruiseKI?: number | null;
  glideAlphaTrimDeg?: number | null;
  glideKGamma?: number | null;
  pnBiasedAlphaTrimDeg?: number | null;
  pnBiasedKAttRadPerMps2?: number | null;
  pnBiasedAttBiasLimitRad?: number | null;
};

// J-GNC-FP — "which families are in play" reads the PROGRAM's law ids
// (`programLawIds`), not the removed per-phase pickers. Each advanced group
// reveals only when its law appears in some program segment (Rule #94).
const _has = (id: string): boolean =>
  programLawIds.value.has(id as GuidanceBackend);
const hasCruise = computed<boolean>(() => _has("cruise"));
const hasBoostAltHold = computed<boolean>(() => _has("boost-alt-hold"));
const hasPnBiased = computed<boolean>(() => _has("pn-biased"));
const hasGlide = computed<boolean>(() => _has("glide"));
const hasOptimalPn = computed<boolean>(() => _has("optimal-pn"));
const hasBangBang = computed<boolean>(() => _has("bang-bang"));
const hasClos = computed<boolean>(() => _has("clos"));
const hasIgc = computed<boolean>(() => _has("igc"));
const hasImpactAngle = computed<boolean>(() => _has("impact-angle"));
const hasSmcGuidance = computed<boolean>(() => _has("sliding-mode-guidance"));
const hasPurePursuit = computed<boolean>(
  () => _has("pure-pursuit") || _has("lead-collision"),
);
const hasPitchProgram = computed<boolean>(() => _has("pitch-program"));

const activeTuningFamilies = computed<readonly string[]>(() => {
  const families: string[] = [];
  if (hasCruise.value) families.push("Cruise");
  if (hasBoostAltHold.value) families.push("Boost hold");
  if (hasPnBiased.value) families.push("Biased PN");
  if (hasGlide.value) families.push("Glide");
  if (hasOptimalPn.value) families.push("Optimal PN");
  if (hasBangBang.value) families.push("Bang-bang");
  if (hasClos.value) families.push("CLOS");
  if (hasIgc.value) families.push("IGC");
  if (hasImpactAngle.value) families.push("Impact angle");
  if (hasSmcGuidance.value) families.push("SMC");
  if (hasPurePursuit.value) families.push("Pursuit");
  if (hasPitchProgram.value) families.push("Pitch program");
  return families;
});

function readAdv<K extends keyof GuidanceAdvanced>(
  key: K,
  def: GuidanceAdvanced[K] extends number
    ? number
    : NonNullable<GuidanceAdvanced[K]>,
): NonNullable<GuidanceAdvanced[K]> {
  const g = gnc.draft.guidance as unknown as GuidanceAdvanced | null;
  return (g?.[key] ?? def) as NonNullable<GuidanceAdvanced[K]>;
}

function writeAdv<K extends keyof GuidanceAdvanced>(
  key: K,
  value: NonNullable<GuidanceAdvanced[K]>,
): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.guidance as unknown as
    | (GuidanceAdvanced & object)
    | null;
  if (!existing) return;
  // Surrounding object preserves program/pnGain (R7.34 sandbox).
  gnc.update({ guidance: { ...existing, [key]: value } as never });
}

// J-INFLUENCE.3.UI — CLEARABLE optional variants. Unlike readAdv/writeAdv
// (always-present-with-default semantics, hence a NonNullable default), the
// expert overrides are meant to be blanked back to the C++ default. The local
// read can therefore return number | null | undefined. A clear is persisted as
// JSON null (not undefined, which PATCH would omit and thereby retain the old
// server value); the run composer omits non-numbers from the execution wire.
function readAdvOpt<K extends keyof GuidanceAdvanced>(
  key: K,
): GuidanceAdvanced[K] {
  const g = gnc.draft.guidance as unknown as GuidanceAdvanced | null;
  return g?.[key] as GuidanceAdvanced[K];
}

function writeAdvOpt<K extends keyof GuidanceAdvanced>(
  key: K,
  value: GuidanceAdvanced[K],
): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.guidance as unknown as
    | (GuidanceAdvanced & object)
    | null;
  if (!existing) return;
  // `null` is an explicit persisted clear; `undefined` disappears from JSON
  // PATCH and leaves the old server value intact.
  gnc.update({ guidance: { ...existing, [key]: value ?? null } as never });
}

// ── J-GNC-PITCHTAB — Tabulated pitch-program θ(t) schedule editor ──
// The operator authors an ordered list of (time-since-boost-start s, pitch
// above horizon deg) knots. Times must be strictly increasing and pitch ∈
// [-90, 90] (Rule #32); ≥ 2 knots are required for the run to engage the mode
// (the server holds γ₀ otherwise). The list is written verbatim onto the draft
// and serialized to parallel wire arrays by the run builders.
const pitchSchedule = computed<readonly PitchScheduleRow[]>(
  () => readAdvOpt("pitchSchedule") ?? [],
);

// A generated reference can contain hundreds of knots (Raj has 132). Mounting
// every editable input at once made the tuning inspector unnecessarily heavy.
// The draft still owns the complete array; disclosure + pagination only bound
// the number of DOM controls and never down-sample or rewrite the schedule.
const PITCH_SCHEDULE_PAGE_SIZE = 20;
const pitchScheduleTableOpen = ref(
  pitchSchedule.value.length <= PITCH_SCHEDULE_PAGE_SIZE,
);
const pitchSchedulePage = ref(0);
const pitchSchedulePageCount = computed(() =>
  Math.max(1, Math.ceil(pitchSchedule.value.length / PITCH_SCHEDULE_PAGE_SIZE)),
);
const pitchSchedulePageStart = computed(
  () => pitchSchedulePage.value * PITCH_SCHEDULE_PAGE_SIZE,
);
const visiblePitchScheduleRows = computed(() =>
  pitchSchedule.value
    .slice(
      pitchSchedulePageStart.value,
      pitchSchedulePageStart.value + PITCH_SCHEDULE_PAGE_SIZE,
    )
    .map((row, offset) => ({
      row,
      index: pitchSchedulePageStart.value + offset,
    })),
);

function togglePitchScheduleTable(): void {
  pitchScheduleTableOpen.value = !pitchScheduleTableOpen.value;
}

function showPreviousPitchSchedulePage(): void {
  pitchSchedulePage.value = Math.max(0, pitchSchedulePage.value - 1);
}

function showNextPitchSchedulePage(): void {
  pitchSchedulePage.value = Math.min(
    pitchSchedulePageCount.value - 1,
    pitchSchedulePage.value + 1,
  );
}

function writePitchSchedule(rows: readonly PitchScheduleRow[]): void {
  const previousLength = pitchSchedule.value.length;
  writeAdvOpt(
    "pitchSchedule",
    rows.map((r) => ({
      timeS: r.timeS,
      pitchDeg: r.pitchDeg,
      ...(typeof r.bearingDeg === "number" && Number.isFinite(r.bearingDeg)
        ? { bearingDeg: r.bearingDeg }
        : {}),
    })),
  );
  const lastPage = Math.max(
    0,
    Math.ceil(rows.length / PITCH_SCHEDULE_PAGE_SIZE) - 1,
  );
  pitchSchedulePage.value = Math.min(pitchSchedulePage.value, lastPage);
  if (
    rows.length > PITCH_SCHEDULE_PAGE_SIZE &&
    previousLength <= PITCH_SCHEDULE_PAGE_SIZE
  ) {
    pitchScheduleTableOpen.value = false;
    pitchSchedulePage.value = 0;
  }
}

function addPitchScheduleRow(): void {
  if (isReadOnly.value) return;
  const rows = pitchSchedule.value;
  if (rows.length >= MAX_PITCH_SCHEDULE_POINTS) return;
  // Seed the new knot one second after the last (keeps times increasing).
  const last = rows.length > 0 ? rows[rows.length - 1] : undefined;
  const nextTime = last ? last.timeS + 1 : 0;
  const nextPitch = last ? last.pitchDeg : 45;
  writePitchSchedule([...rows, { timeS: nextTime, pitchDeg: nextPitch }]);
}

function removePitchScheduleRow(index: number): void {
  if (isReadOnly.value) return;
  const rows = pitchSchedule.value;
  if (index < 0 || index >= rows.length) return;
  writePitchSchedule(rows.filter((_, i) => i !== index));
}

function updatePitchScheduleRow(
  index: number,
  field: "timeS" | "pitchDeg" | "bearingDeg",
  raw: string,
): void {
  if (isReadOnly.value) return;
  const value = Number(raw);
  if (!Number.isFinite(value)) return;
  const rows = pitchSchedule.value;
  if (index < 0 || index >= rows.length) return;
  writePitchSchedule(
    rows.map((r, i) => (i === index ? { ...r, [field]: value } : r)),
  );
}

function updatePitchScheduleBearing(index: number, raw: string): void {
  if (isReadOnly.value) return;
  const rows = pitchSchedule.value;
  if (index < 0 || index >= rows.length) return;
  if (raw.trim() === "") {
    writePitchSchedule(
      rows.map((row, rowIndex) => {
        if (rowIndex !== index) return row;
        const { bearingDeg: _removed, ...withoutBearing } = row;
        return withoutBearing;
      }),
    );
    return;
  }
  updatePitchScheduleRow(index, "bearingDeg", raw);
}

// ── Page 2.9 → GNC guidance-reference package binding ───────────────
// Page 2.9 owns generation. This card consumes the immutable artifact by
// identity/hash and projects its tabulated pitch + bearing law into the
// existing GuidanceSpec fields. The run and lock builders already serialize
// those rows to the C++ guidance wire, so there is one authoring path.
const referenceRocketId = computed<string | null>(() =>
  resolveLineagePresetId(vehicle.draft),
);
const referencePackageLoading = ref(false);
const referencePackageError = ref<string | null>(null);
let referencePackageRequestId = 0;

const persistedReferencePackage = computed(
  () => gnc.draft.guidanceReferencePackage,
);
const missionActiveReferenceHash = computed<string | null>(() => {
  const trajectory = mission.draft.trajectory;
  if (!trajectory || typeof trajectory !== "object") return null;
  const value = (trajectory as Record<string, unknown>)[
    "activeGncReferenceHash"
  ];
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value)
    ? value
    : null;
});
const missionActiveReferenceMissionSha256 = computed<string | null>(() => {
  const trajectory = mission.draft.trajectory;
  if (!trajectory || typeof trajectory !== "object") return null;
  const value = (trajectory as Record<string, unknown>)[
    "activeGncReferenceMissionSha256"
  ];
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value)
    ? value
    : null;
});
const boundReferencePackage = computed(() => {
  const binding = persistedReferencePackage.value;
  const rocketId = referenceRocketId.value;
  return binding && rocketId && binding.rocketId === rocketId ? binding : null;
});
const mismatchedReferencePackage = computed(() => {
  const binding = persistedReferencePackage.value;
  const rocketId = referenceRocketId.value;
  return binding && rocketId && binding.rocketId !== rocketId ? binding : null;
});
const referenceWirePointCounts = computed(() => {
  const params = gnc.draft.frgParams;
  const lengths = (arrays: readonly unknown[]) =>
    arrays.map((value) => (Array.isArray(value) ? value.length : 0));
  const attitude = lengths([
    params?.boost_pitch_schedule_s,
    params?.boost_pitch_schedule_deg,
    params?.boost_bearing_schedule_deg,
  ]);
  const lateral = lengths([
    params?.boost_lateral_schedule_s,
    params?.boost_lateral_position_m,
    params?.boost_lateral_velocity_m_s,
  ]);
  const summarize = (counts: number[]) => ({
    counts,
    aligned: counts[0] !== 0 && counts.every((count) => count === counts[0]),
    label:
      counts[0] !== 0 && counts.every((count) => count === counts[0])
        ? String(counts[0])
        : counts.join(" / "),
  });
  return {
    attitude: summarize(attitude),
    lateral: summarize(lateral),
  };
});

function referenceErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === "object" && error !== null) {
    const responseDetail = (
      error as { response?: { data?: { detail?: unknown } } }
    ).response?.data?.detail;
    if (typeof responseDetail === "string") return responseDetail;
  }
  return String(error);
}

function applyGuidanceReferencePackage(
  reference: ReferenceTrajectory,
  generationHash: string,
): void {
  const rocketId = referenceRocketId.value;
  const adoptedMissionSha256 = missionActiveReferenceMissionSha256.value;
  if (!rocketId || !adoptedMissionSha256) {
    throw new Error(t("gncGuidanceCard.referencePackageIdentityMismatch"));
  }
  const patch = buildMissionGuidanceReferencePatch(
    reference,
    {
      generationSha256: generationHash,
      rocketId,
      caseId: reference.case_id,
      missionSolveRequestSha256: adoptedMissionSha256,
    },
    gnc.draft.guidance,
    gnc.draft.frgParams,
  );
  if (!missionGuidanceReferencePatchIsApplied(gnc.draft, patch)) {
    gnc.update(patch);
  }
  pitchSchedulePage.value = 0;
  pitchScheduleTableOpen.value =
    (patch.guidance?.pitchSchedule?.length ?? 0) <= PITCH_SCHEDULE_PAGE_SIZE;
}

watch(
  [
    referenceRocketId,
    missionActiveReferenceHash,
    missionActiveReferenceMissionSha256,
  ],
  async ([rocketId, generationHash]) => {
    const requestId = ++referencePackageRequestId;
    referencePackageError.value = null;
    if (!rocketId || !generationHash) return;

    referencePackageLoading.value = true;
    try {
      const reference = await fetchGeneratedReferenceTrajectory(generationHash);
      if (requestId !== referencePackageRequestId) return;
      // Read-only controls do not make the adopted Mission package optional.
      // In fused-reserve mode this card is intentionally inert/read-only, but
      // its mission-owned tables still have to hydrate the unsigned GNC draft
      // before the first run.  Only an actually signed/authoring-locked GNC
      // artifact may refuse that programmatic synchronization.
      if (gnc.signedAt !== null || gnc.authoringLocked) {
        if (boundReferencePackage.value?.artifactSha256 !== generationHash) {
          throw new Error(
            t("gncGuidanceCard.referencePackageReadOnlyMismatch"),
          );
        }
        return;
      }
      applyGuidanceReferencePackage(reference, generationHash);
    } catch (error) {
      if (requestId === referencePackageRequestId) {
        referencePackageError.value = referenceErrorMessage(error);
      }
    } finally {
      if (requestId === referencePackageRequestId) {
        referencePackageLoading.value = false;
      }
    }
  },
  { immediate: true },
);

// Parse a pasted/imported CSV of "t,deg" rows via the shared composer (Rule
// #23). Replaces the current schedule on success.
function importPitchScheduleCsv(text: string): void {
  if (isReadOnly.value) return;
  const parsed = parsePitchScheduleCsv(text);
  if (parsed.length > 0) writePitchSchedule(parsed);
}

function onPitchScheduleCsvFile(ev: Event): void {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    importPitchScheduleCsv(String(reader.result ?? ""));
    input.value = "";
  };
  reader.readAsText(file);
}

// ── Auto-designer (SR-GUI-PITCHPROG-003) — seed the schedule from a
// gravity-turn arc. Design-only convenience; the signed sim / board runs the
// real 6-DOF physics. Reuses the TS port of the Python designer (Rule #23).
const pitchDesignGamma0Deg = ref(85);
const pitchDesignTEndS = ref(12);
const pitchDesignKnots = ref(6);
const pitchDesignTargetApogeeM = ref<number | null>(null);

function designPitchScheduleFromArc(): void {
  if (isReadOnly.value) return;
  try {
    const rows = designPitchSchedule({
      knots: Math.min(
        Math.max(Math.trunc(pitchDesignKnots.value), 2),
        MAX_PITCH_SCHEDULE_POINTS,
      ),
      gamma0Deg: pitchDesignGamma0Deg.value,
      tEndS: pitchDesignTEndS.value,
      targetApogeeM:
        pitchDesignTargetApogeeM.value && pitchDesignTargetApogeeM.value > 0
          ? pitchDesignTargetApogeeM.value
          : null,
    });
    if (rows.length > 0) writePitchSchedule(rows);
  } catch {
    // Invalid inputs (e.g. t_end <= 0) — leave the schedule untouched; the
    // advisory warning + server gate cover the operator.
  }
}

// Advisory validation surfaced under the editor (the server is the hard gate).
const pitchScheduleWarning = computed<string | null>(() => {
  const issue = validatePitchSchedule(pitchSchedule.value);
  if (issue === null) return null;
  const key = {
    tooFew: "gncGuidanceCard.pitchScheduleWarnTooFew",
    nonFinite: "gncGuidanceCard.pitchScheduleWarnNonFinite",
    envelope: "gncGuidanceCard.pitchScheduleWarnEnvelope",
    monotonic: "gncGuidanceCard.pitchScheduleWarnMonotonic",
  }[issue];
  return t(key);
});

// ── J-GNC-LIVE-LAB.GUIDANCE-EXPERT (1/4) — family-derived glide L/D ──
//
// Pre-EXPERT the Card used a hardcoded `3.0` default (matching
// `GlideConfig` MVP). That's a Rule #37 violation — `liftDragRatio` is
// a function of the vehicle (an anti-tank ATGM ≈ 0.8 vs a cruise
// missile ≈ 8.0), so the default should adapt. `pickRangeLd(null,
// family)` returns the family-typical L/D from the J-F-G.1 table; we
// fall back to 3.0 only when the family is unknown or vertical/glide-
// placeholder (returns null).
const familyLiftDragDefault = computed<number>(() => {
  const family = vehicle.draft.family ?? null;
  return pickRangeLd(null, family) ?? 3.0;
});

// ── J-GNC-LIVE-LAB.GUIDANCE-EXPERT (2/4) — autothrottle state ────────

// Same DEFAULT used by Page33Guidance pre-migration. The Mach setpoint
// 0.8 is a turbofan/turbojet cruise canonical; kp 0.5 + ki 0.1 are the
// `AutothrottleParams` C++ defaults.
const DEFAULT_AUTOTHROTTLE: AutothrottleSpec = {
  enabled: false,
  targetMach: 0.8,
  kp: 0.5,
  ki: 0.1,
};

const autothrottle = computed<AutothrottleSpec | null>(
  () => gnc.draft.autothrottle,
);

const visibleTuningKnobCount = computed<number>(() => {
  let count = 2; // output-scoped acceleration cap + LOS-rate filter
  if (hasCruise.value) count += 2;
  if (hasBoostAltHold.value) count += 1;
  if (hasPnBiased.value) count += 2;
  if (hasCruise.value || hasGlide.value) count += hasCruise.value ? 3 : 1;
  count += 1; // autothrottle enable switch is always inspectable
  if (autothrottle.value?.enabled === true && isAirBreathing.value) count += 4;
  if (hasGlide.value) count += 1;
  // J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gain panes.
  if (hasCruise.value) count += 4; // α_trim + k_alt + k_vz + k_i
  if (hasGlide.value) count += 2; // α_trim + k_γ
  if (hasPnBiased.value) count += 3; // α_trim + k_att + att_bias_limit
  if (hasOptimalPn.value) count += 1;
  if (hasBangBang.value) count += 3;
  if (hasClos.value) count += 2;
  if (hasIgc.value) count += 2;
  if (hasImpactAngle.value) count += 3;
  if (hasSmcGuidance.value) count += 2;
  if (hasPurePursuit.value) count += 1;
  if (hasPitchProgram.value) count += 2;
  return count;
});

function setAth(patch: Partial<AutothrottleSpec>): void {
  if (isReadOnly.value) return;
  const cur = gnc.draft.autothrottle ?? DEFAULT_AUTOTHROTTLE;
  gnc.update({ autothrottle: { ...cur, ...patch } });
}

function toggleAth(enabled: boolean): void {
  if (isReadOnly.value) return;
  if (enabled) {
    setAth({ enabled: true });
  } else {
    // Disabling clears the wire (null ⇒ runner uses no autothrottle,
    // Rule #20 bit-exact pre-autothrottle behaviour).
    gnc.update({ autothrottle: null });
  }
}

// ── J-GNC-LIVE-LAB.GUIDANCE-EXPERT (3/4) — PN saturation hint ────────
//
// Zarchan Ch.2 PN acceleration-saturation advisory — runs whenever the
// operator picks a PN-family backend. The advisory is informational
// (Rule #34 — accompanied by <EstimateBadge> via the `loading/error`
// states the composable exposes). Inputs:
//   * navRatio    ← `gnc.draft.guidance.pnGain`
//   * accelCapG   ← `accelCmdMax` from advanced (default 100 g — wide)
//   * missileSpeedMps ← family default
//   * flightTimeS ← null when no mission target (composable hides the
//                    advisory honestly per Rule #36)
//   * headingErrorDeg ← 0 (initial heading-error demand is out of scope)
//   * targetManeuverG ← from `mission.draft.target.maneuver_g` when
//                       the target is a moving one; 0 otherwise.

const missionTarget = computed<{ type: string; maneuver_g?: number } | null>(
  () => mission.draft.target as { type: string; maneuver_g?: number } | null,
);

const accelCapG = computed<number>(() => readAdv("accelCmdMax", 100));
const targetManeuverG = computed<number>(() => {
  const tgt = missionTarget.value;
  if (tgt != null && tgt.type === "moving") return tgt.maneuver_g ?? 0;
  return 0;
});

const missileSpeedMpsRef = computed<number>(() =>
  getDefaultMissileSpeedMps(vehicle.draft.family ?? null),
);

// Flight time = null when no mission target ⇒ composable returns
// `inputs_incomplete` and the badge stays hidden (Rule #13 fail-loud
// over fabricated advisory).
const flightTimeS = computed<number | null>(() => null);
const headingErrorDeg = computed<number>(() => 0);

const pnSaturationHint = usePnSaturationHint({
  navRatio: pnGain,
  accelCapG,
  missileSpeedMps: missileSpeedMpsRef,
  flightTimeS,
  headingErrorDeg,
  targetManeuverG,
});

const saturationResult = computed(() => pnSaturationHint.result.value);
const saturationClass = computed<string>(() => {
  const r = saturationResult.value;
  if (r == null) return "text-text-tertiary";
  if (r.miss_class === "high") return "text-amber-600";
  if (r.miss_class === "low") return "text-text-secondary";
  if (r.miss_class === "none") return "text-emerald-500";
  return "text-text-tertiary";
});
const saturationLabel = computed<string>(() => {
  const r = saturationResult.value;
  if (r == null) return "";
  if (r.miss_class === "high") return t("gncGuidanceCard.satExpected");
  if (r.miss_class === "low") return t("gncGuidanceCard.satLowHeadroom");
  if (r.miss_class === "none") return t("gncGuidanceCard.satWithinEnvelope");
  return "";
});
</script>

<template>
  <section
    class="relative py-4"
    :class="props.active ? 'pl-3' : 'pl-0'"
    data-rule94-surface="gnc-guidance-card"
  >
    <span
      v-if="props.active"
      class="absolute left-0 top-4 bottom-4 w-px bg-accent"
      aria-hidden="true"
      data-active-edge="true"
    />

    <!-- ── Header ─────────────────────────────────────────────── -->
    <header class="flex items-start justify-between gap-3">
      <h3
        class="shrink-0 font-display text-sm font-medium text-text-primary"
        data-card-title
      >
        {{ t("gncGuidanceCard.title") }}
      </h3>
      <span
        class="min-w-0 truncate text-right text-3xs text-text-tertiary"
        data-state="phase-summary"
        >{{ summary }}</span
      >
    </header>

    <nav
      class="mt-3 grid grid-cols-3 rounded-md border border-line/70 bg-graphite-deeper/70 p-0.5"
      aria-label="Guidance editor tabs"
      data-section="guidance-tabs"
    >
      <button
        v-for="tab in TABS"
        :key="tab"
        type="button"
        class="min-w-0 rounded px-2 py-1 text-3xs text-text-tertiary transition-colors hover:text-text-secondary"
        :class="
          activeTab === tab
            ? 'border border-accent/35 bg-accent/20 text-text-primary shadow-[inset_0_0_0_1px_rgba(77,204,224,0.12)]'
            : 'border border-transparent'
        "
        :aria-selected="activeTab === tab"
        :aria-pressed="activeTab === tab"
        :data-tab="tab"
        :data-selected="activeTab === tab ? 'true' : 'false'"
        :data-action="tab === 'tuning' ? 'toggle-advanced' : undefined"
        @click="activeTab = tab"
      >
        {{ t(`gncGuidanceCard.tab.${tab}`) }}
      </button>
    </nav>

    <!-- ── Guidance program (J-GNC-FP §6.1) — the ONLY guidance authoring
         surface. An ordered list of segments; each runs a guidance law until
         its exit guard fires on the live telemetry, then the sequencer
         advances. Sent on the run wire as `guidance_program`. The legacy
         boost/coast/terminal pickers are gone (plan §3.1/§6.1). -->
    <div
      v-if="activeTab === 'program'"
      class="mt-3 max-h-[min(52vh,34rem)] space-y-3 overflow-y-auto overflow-x-hidden pr-1"
      data-state="guidance-program"
      data-tab-panel="program"
    >
      <header class="flex items-center justify-between gap-2">
        <div class="min-w-0">
          <span
            class="block truncate text-3xs font-semibold uppercase tracking-wide text-text-tertiary"
            data-state="guidance-program-title"
          >
            {{ t("gncGuidanceCard.programTitle") }}
          </span>
          <p class="mt-1 text-3xs leading-relaxed text-text-muted">
            {{ t("gncGuidanceCard.programHint") }}
          </p>
        </div>
        <span
          class="shrink-0 rounded border border-line/70 bg-graphite-deeper px-2 py-1 font-mono text-3xs text-text-muted"
        >
          {{ program.length }}
        </span>
      </header>

      <p
        class="rounded-md border border-warning/35 bg-warning/10 px-2.5 py-2 text-3xs leading-relaxed text-warning"
        data-rule88-source="guidance-program"
        :data-source="
          isReadOnly
            ? 'catalog.recommended_gnc.guidance.program'
            : 'draft.guidance.program'
        "
      >
        {{ programSourceLabel }}
      </p>

      <section
        class="space-y-2 rounded-md border border-accent/25 bg-accent/[0.04] p-2.5"
        data-section="guidance-reference-package"
      >
        <header class="flex items-start justify-between gap-2">
          <div class="flex min-w-0 items-start gap-2">
            <Route
              :size="14"
              :stroke-width="1.7"
              class="mt-0.5 shrink-0 text-accent"
              aria-hidden="true"
            />
            <div class="min-w-0">
              <h4 class="text-3xs font-semibold text-text-secondary">
                {{ t("gncGuidanceCard.referencePackageTitle") }}
              </h4>
              <p class="mt-1 text-3xs leading-relaxed text-text-muted">
                {{ t("gncGuidanceCard.referencePackageHelp") }}
              </p>
            </div>
          </div>
          <span
            v-if="boundReferencePackage"
            class="shrink-0 rounded border border-success/35 bg-success/10 px-1.5 py-0.5 font-mono text-3xs text-success"
            data-state="reference-package-bound"
          >
            {{ boundReferencePackage.artifactSha256.slice(0, 12) }}
          </span>
        </header>

        <p
          class="text-3xs leading-relaxed text-text-muted"
          data-rule88-source="guidance-reference-package"
          data-source="page-2.9.reference-trajectories"
        >
          {{ t("gncGuidanceCard.referencePackageSource") }}
        </p>

        <p
          v-if="mismatchedReferencePackage"
          class="rounded border border-warning/35 bg-warning/10 px-2 py-1.5 text-3xs leading-relaxed text-warning"
          data-state="reference-package-identity-mismatch"
        >
          {{
            t("gncGuidanceCard.referencePackageStaleIdentity", {
              boundRocket: mismatchedReferencePackage.rocketId,
              currentRocket: referenceRocketId ?? "—",
            })
          }}
        </p>

        <p
          v-if="!referenceRocketId"
          class="rounded border border-warning/35 bg-warning/10 px-2 py-1.5 text-3xs text-warning"
          data-state="reference-package-no-lineage"
        >
          {{ t("gncGuidanceCard.referencePackageNoRocket") }}
        </p>
        <template v-else>
          <p
            v-if="referencePackageLoading"
            class="text-3xs text-text-muted"
            data-state="reference-package-loading"
          >
            {{ t("gncGuidanceCard.referencePackageLoading") }}
          </p>
          <p
            v-else-if="!missionActiveReferenceHash && !referencePackageError"
            class="rounded border border-line/70 bg-graphite-deeper/55 px-2 py-1.5 text-3xs leading-relaxed text-text-muted"
            data-state="reference-package-empty"
          >
            {{ t("gncGuidanceCard.referencePackageAdoptInMission") }}
          </p>
          <p
            v-else-if="missionActiveReferenceHash"
            class="rounded border border-line/70 bg-graphite-deeper/55 px-2 py-1.5 font-mono text-3xs text-text-secondary"
            data-state="reference-package-mission-binding"
          >
            Mission 2.9 · {{ missionActiveReferenceHash.slice(0, 12) }}
          </p>
        </template>

        <p
          v-if="referencePackageError"
          class="rounded border border-danger/35 bg-danger/10 px-2 py-1.5 text-3xs text-danger"
          data-state="reference-package-error"
        >
          {{ referencePackageError }}
        </p>

        <dl
          v-if="boundReferencePackage"
          class="grid grid-cols-2 gap-1.5 rounded border border-line/60 bg-graphite-deeper/60 p-2 text-3xs"
          data-state="reference-package-details"
        >
          <div class="min-w-0">
            <dt class="text-text-muted">
              {{ t("gncGuidanceCard.referencePackageBound") }}
            </dt>
            <dd class="truncate font-mono text-text-secondary">
              {{ boundReferencePackage.caseId }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("gncGuidanceCard.referencePackageReplayReady") }}
            </dt>
            <dd
              :class="
                boundReferencePackage.readyForGuidanceReplay
                  ? 'text-success'
                  : 'text-danger'
              "
            >
              {{
                boundReferencePackage.readyForGuidanceReplay
                  ? t("gncGuidanceCard.referencePackageReady")
                  : t("gncGuidanceCard.referencePackageNotReady")
              }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("gncGuidanceCard.referencePackageTuningReady") }}
            </dt>
            <dd
              :class="
                boundReferencePackage.readyForControlTuningReference
                  ? 'text-success'
                  : 'text-warning'
              "
            >
              {{
                boundReferencePackage.readyForControlTuningReference
                  ? t("gncGuidanceCard.referencePackageReady")
                  : t("gncGuidanceCard.referencePackageNotReady")
              }}
            </dd>
          </div>
          <div class="min-w-0">
            <dt class="text-text-muted">
              {{ t("gncGuidanceCard.referencePackageComponents") }}
            </dt>
            <dd class="truncate text-text-secondary">
              {{ boundReferencePackage.appliedComponents.join(", ") }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("gncGuidanceCard.referencePackageAttitudePoints") }}
            </dt>
            <dd
              class="font-mono"
              :class="
                referenceWirePointCounts.attitude.aligned
                  ? 'text-success'
                  : 'text-warning'
              "
              data-testid="gnc-reference-attitude-points"
            >
              {{ referenceWirePointCounts.attitude.label }}
              <span
                v-if="!referenceWirePointCounts.attitude.aligned"
                class="font-sans"
              >
                · {{ t("gncGuidanceCard.referencePackagePointMismatch") }}
              </span>
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("gncGuidanceCard.referencePackageLateralPoints") }}
            </dt>
            <dd
              class="font-mono"
              :class="
                referenceWirePointCounts.lateral.aligned
                  ? 'text-success'
                  : 'text-warning'
              "
              data-testid="gnc-reference-lateral-points"
            >
              {{ referenceWirePointCounts.lateral.label }}
              <span
                v-if="!referenceWirePointCounts.lateral.aligned"
                class="font-sans"
              >
                · {{ t("gncGuidanceCard.referencePackagePointMismatch") }}
              </span>
            </dd>
          </div>
        </dl>

        <a
          v-if="boundReferencePackage"
          href="/stage/mission/trajectory#mission-guidance-reference"
          class="flex items-center justify-between gap-3 rounded border border-accent/30 bg-accent/[0.06] px-3 py-2 text-3xs text-accent transition-colors hover:border-accent/55 hover:bg-accent/[0.1]"
          data-testid="gnc-reference-open-mission-link"
        >
          <span>
            <strong class="font-medium">{{
              t("gncGuidanceCard.referencePackageInspectMission")
            }}</strong>
            <span class="mt-0.5 block text-text-muted">
              {{ t("gncGuidanceCard.referencePackageInspectHelp") }}
            </span>
          </span>
          <span aria-hidden="true">→</span>
        </a>
      </section>

      <fieldset
        class="guidance-readonly-surface m-0 min-w-0 space-y-2 border-0 p-0 disabled:opacity-100"
        :disabled="isReadOnly"
        :title="readOnlyControlTitle"
        data-readonly-surface="guidance-program"
      >
        <div class="space-y-2" data-state="guidance-program-open">
          <div
            v-for="(seg, i) in program"
            :key="i"
            class="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-2"
            :data-segment-index="i"
            :data-segment-phase-violation="
              segmentPhaseViolation(i) ? 'true' : 'false'
            "
          >
            <div class="relative flex justify-center pt-2" aria-hidden="true">
              <span
                class="z-10 h-2.5 w-2.5 rounded-full border border-accent bg-graphite-panel shadow-[0_0_0_3px_rgba(77,204,224,0.08)]"
              />
              <span
                v-if="i < program.length - 1"
                class="absolute top-5 bottom-[-1.25rem] w-px bg-accent/35"
              />
            </div>

            <section
              class="min-w-0 space-y-2 rounded-md border bg-graphite-deeper/55 p-2.5"
              :class="
                segmentPhaseViolation(i)
                  ? 'border-danger/80'
                  : segmentReachabilityWarning(i)
                    ? 'border-warning/70'
                    : 'border-line/70'
              "
            >
              <div class="flex items-center justify-between gap-2">
                <span class="truncate text-3xs font-medium text-text-secondary">
                  {{ t("gncGuidanceCard.programSegment") }} {{ i + 1 }}
                </span>
                <div class="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    class="inline-flex h-6 w-6 items-center justify-center rounded border border-line/70 text-text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-30"
                    :disabled="isReadOnly || i === 0"
                    :title="t('gncGuidanceCard.moveUp')"
                    data-action="move-up"
                    @click="moveSegment(i, -1)"
                  >
                    <ArrowUp
                      :size="12"
                      :stroke-width="1.7"
                      aria-hidden="true"
                    />
                  </button>
                  <button
                    type="button"
                    class="inline-flex h-6 w-6 items-center justify-center rounded border border-line/70 text-text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-30"
                    :disabled="isReadOnly || i === program.length - 1"
                    :title="t('gncGuidanceCard.moveDown')"
                    data-action="move-down"
                    @click="moveSegment(i, 1)"
                  >
                    <ArrowDown
                      :size="12"
                      :stroke-width="1.7"
                      aria-hidden="true"
                    />
                  </button>
                  <button
                    type="button"
                    class="inline-flex h-6 w-6 items-center justify-center rounded border border-danger/40 text-danger transition-colors hover:border-danger disabled:opacity-30"
                    :disabled="isReadOnly"
                    :title="t('gncGuidanceCard.removeSegment')"
                    data-action="remove-segment"
                    @click="removeSegment(i)"
                  >
                    <Trash2 :size="12" :stroke-width="1.7" aria-hidden="true" />
                  </button>
                </div>
              </div>

              <div class="space-y-2">
                <label class="block min-w-0">
                  <span class="mb-1 block truncate text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.lawLabel") }}
                  </span>
                  <select
                    class="w-full min-w-0 rounded-md border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
                    :value="seg.lawId"
                    :data-segment-law="i"
                    :disabled="isReadOnly"
                    @change="
                      setSegmentLaw(
                        i,
                        ($event.target as HTMLSelectElement)
                          .value as GuidanceBackend,
                      )
                    "
                  >
                    <option
                      v-for="chip in chips"
                      :key="chip.id"
                      :value="chip.id"
                      :disabled="
                        Boolean(chip.incompatibilityReason) ||
                        Boolean(segmentOptionDisableReason(i, chip))
                      "
                      :title="
                        segmentOptionDisableReason(i, chip)
                          ? segmentOptionDisableReason(i, chip)
                          : chip.incompatibilityReason
                            ? chip.incompatibilityReason
                            : undefined
                      "
                    >
                      {{ chip.label }}
                    </option>
                  </select>
                </label>

                <!-- exit guard + (conditional) threshold -->
                <label class="block min-w-0">
                  <span class="mb-1 block truncate text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.exitLabel") }}
                  </span>
                  <select
                    class="w-full min-w-0 rounded-md border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
                    :value="seg.guard"
                    :data-segment-guard="i"
                    :disabled="isReadOnly"
                    @change="
                      setSegmentGuard(
                        i,
                        ($event.target as HTMLSelectElement)
                          .value as GuidanceGuard,
                      )
                    "
                  >
                    <option
                      v-for="g in GUARD_OPTIONS"
                      :key="g.id"
                      :value="g.id"
                      :disabled="guardOptionDisabled(i, g.id)"
                    >
                      {{ t(g.labelKey) }}
                    </option>
                  </select>
                </label>

                <!-- flight_phase_reached: CLOSED phase-name dropdown (no raw id,
                   plan §6.3). All other threshold guards: numeric input. -->
                <label
                  v-if="seg.guard === 'flight_phase_reached'"
                  class="block min-w-0"
                >
                  <span class="mb-1 block truncate text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.programPhaseLabel") }}
                  </span>
                  <select
                    class="w-full min-w-0 rounded-md border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
                    :value="seg.guardValue ?? ''"
                    :data-segment-phase="i"
                    :disabled="isReadOnly"
                    :aria-label="t('gncGuidanceCard.programPhaseLabel')"
                    @change="
                      setSegmentPhase(
                        i,
                        ($event.target as HTMLSelectElement).value,
                      )
                    "
                  >
                    <option value="">
                      {{ t("gncGuidanceCard.programThreshold") }}
                    </option>
                    <option
                      v-for="opt in GUIDANCE_PHASE_OPTIONS"
                      :key="opt.id"
                      :value="opt.id"
                    >
                      {{ opt.label }}
                    </option>
                  </select>
                </label>
                <label
                  v-else-if="guardNeedsValue(seg.guard)"
                  class="grid grid-cols-[minmax(0,1fr)_6rem] items-center gap-2"
                >
                  <span class="truncate text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.thresholdLabel") }}
                  </span>
                  <input
                    type="number"
                    class="min-w-0 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                    :value="seg.guardValue ?? ''"
                    :data-segment-value="i"
                    :disabled="isReadOnly"
                    :placeholder="t('gncGuidanceCard.programThreshold')"
                    :aria-invalid="segmentGuardValueIssue(seg) !== null"
                    @input="
                      setSegmentValue(
                        i,
                        ($event.target as HTMLInputElement).value,
                      )
                    "
                  />
                  <p
                    v-if="segmentGuardValueIssue(seg)"
                    class="col-span-2 text-3xs text-danger"
                    :data-segment-value-error="i"
                  >
                    {{ segmentGuardValueIssue(seg) }}
                  </p>
                </label>

                <div
                  class="space-y-2 rounded border border-line/60 bg-graphite-panel/35 p-2"
                  :data-segment-execution-contract="i"
                >
                  <p class="text-3xs font-medium text-text-secondary">
                    {{ t("gncGuidanceCard.executionContract") }}
                  </p>
                  <label class="block min-w-0">
                    <span class="mb-1 block text-3xs text-text-muted">{{
                      t("gncGuidanceCard.referenceEpoch")
                    }}</span>
                    <select
                      class="w-full rounded-md border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
                      :value="seg.referenceEpoch ?? 'law_default'"
                      :data-segment-reference-epoch="i"
                      @change="
                        setSegmentReferenceEpoch(
                          i,
                          ($event.target as HTMLSelectElement)
                            .value as GuidanceReferenceEpoch,
                        )
                      "
                    >
                      <option value="law_default">
                        {{ t("gncGuidanceCard.lawDefault") }}
                      </option>
                      <option
                        value="mission_start"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_reference_epoch',
                            'mission_start',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.missionStart") }}
                      </option>
                      <option
                        value="launch"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_reference_epoch',
                            'launch',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.launchEpoch") }}
                      </option>
                      <option
                        value="segment_entry"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_reference_epoch',
                            'segment_entry',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.segmentEntry") }}
                      </option>
                    </select>
                  </label>
                  <label class="block min-w-0">
                    <span class="mb-1 block text-3xs text-text-muted">{{
                      t("gncGuidanceCard.preactivation")
                    }}</span>
                    <select
                      class="w-full rounded-md border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
                      :value="seg.preactivationPolicy ?? 'law_default'"
                      :data-segment-preactivation="i"
                      @change="
                        setSegmentPreactivation(
                          i,
                          ($event.target as HTMLSelectElement)
                            .value as GuidancePreactivationPolicy,
                        )
                      "
                    >
                      <option value="law_default">
                        {{ t("gncGuidanceCard.lawDefault") }}
                      </option>
                      <option
                        value="none"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_preactivation_policy',
                            'none',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.preactivationNone") }}
                      </option>
                      <option
                        value="initialize_only"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_preactivation_policy',
                            'initialize_only',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.initializeOnly") }}
                      </option>
                      <option
                        value="full_state_evolution"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_preactivation_policy',
                            'full_state_evolution',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.fullStateEvolution") }}
                      </option>
                    </select>
                  </label>
                  <label class="block min-w-0">
                    <span class="mb-1 block text-3xs text-text-muted">{{
                      t("gncGuidanceCard.resetPolicy")
                    }}</span>
                    <select
                      class="w-full rounded-md border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
                      :value="seg.resetPolicy ?? 'law_default'"
                      :data-segment-reset-policy="i"
                      @change="
                        setSegmentResetPolicy(
                          i,
                          ($event.target as HTMLSelectElement)
                            .value as GuidanceResetPolicy,
                        )
                      "
                    >
                      <option value="law_default">
                        {{ t("gncGuidanceCard.lawDefault") }}
                      </option>
                      <option
                        value="mission_start"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_reset_policy',
                            'mission_start',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.missionStart") }}
                      </option>
                      <option
                        value="segment_entry"
                        :disabled="
                          lifecycleOptionDisabled(
                            seg.lawId,
                            'guidance_reset_policy',
                            'segment_entry',
                          )
                        "
                      >
                        {{ t("gncGuidanceCard.segmentEntry") }}
                      </option>
                    </select>
                  </label>
                </div>

                <p
                  v-if="segmentHasNoCommandAuthority(i)"
                  class="rounded border border-warning/35 bg-warning/10 px-2 py-1.5 text-3xs leading-relaxed text-warning"
                  :data-segment-no-command-authority="i"
                >
                  {{ t("gncGuidanceCard.noCommandAuthorityWarning") }}
                </p>

                <label
                  class="grid grid-cols-[minmax(0,1fr)_6rem] items-center gap-2"
                >
                  <span class="text-3xs text-text-muted">{{
                    t("gncGuidanceCard.guardDwell")
                  }}</span>
                  <input
                    type="number"
                    min="0"
                    max="60"
                    step="0.05"
                    class="rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                    :value="seg.guardDwellS ?? 0"
                    :data-segment-guard-dwell="i"
                    @input="
                      updateSegment(i, {
                        guardDwellS: finiteNonnegative(
                          ($event.target as HTMLInputElement).value,
                        ),
                      })
                    "
                  />
                </label>

                <div v-if="i > 0" class="space-y-2" :data-segment-handoff="i">
                  <label class="block min-w-0">
                    <span class="mb-1 block text-3xs text-text-muted">{{
                      t("gncGuidanceCard.handoffType")
                    }}</span>
                    <select
                      class="w-full rounded-md border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
                      :value="seg.handoffType ?? 'immediate'"
                      @change="
                        setSegmentHandoff(
                          i,
                          ($event.target as HTMLSelectElement)
                            .value as GuidanceHandoffType,
                        )
                      "
                    >
                      <option value="immediate">
                        {{ t("gncGuidanceCard.handoffImmediate") }}
                      </option>
                      <option
                        value="crossfade"
                        :disabled="Boolean(segmentCrossfadeReason(i))"
                        :title="segmentCrossfadeReason(i) ?? undefined"
                      >
                        {{ t("gncGuidanceCard.handoffCrossfade") }}
                      </option>
                    </select>
                  </label>
                  <label
                    v-if="seg.handoffType === 'crossfade'"
                    class="grid grid-cols-[minmax(0,1fr)_6rem] items-center gap-2"
                  >
                    <span class="text-3xs text-text-muted">{{
                      t("gncGuidanceCard.handoffDuration")
                    }}</span>
                    <input
                      type="number"
                      min="0.01"
                      max="30"
                      step="0.05"
                      class="rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                      :value="seg.handoffDurationS ?? 0.1"
                      :disabled="Boolean(segmentCrossfadeReason(i))"
                      :aria-invalid="
                        segmentCrossfadeReason(i) ? true : undefined
                      "
                      :data-segment-handoff-duration="i"
                      @input="
                        updateSegment(i, {
                          handoffDurationS: finiteNonnegative(
                            ($event.target as HTMLInputElement).value,
                          ),
                        })
                      "
                    />
                  </label>
                  <label
                    class="grid grid-cols-[minmax(0,1fr)_6rem] items-center gap-2"
                  >
                    <span class="text-3xs text-text-muted">{{
                      t("gncGuidanceCard.handoffJerk")
                    }}</span>
                    <input
                      type="number"
                      min="0"
                      max="10000"
                      step="1"
                      class="rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                      :value="seg.handoffSlewRateMps3 ?? 0"
                      :disabled="Boolean(segmentSlewReason(i))"
                      :aria-invalid="segmentSlewReason(i) ? true : undefined"
                      :data-segment-handoff-jerk="i"
                      @input="
                        updateSegment(i, {
                          handoffSlewRateMps3: finiteNonnegative(
                            ($event.target as HTMLInputElement).value,
                          ),
                        })
                      "
                    />
                  </label>
                  <p
                    v-if="segmentHandoffValidationReason(i)"
                    class="rounded border border-warning/30 bg-warning/5 px-2 py-1 text-[10px] leading-tight text-warning"
                    :data-segment-handoff-validation="i"
                  >
                    {{ segmentHandoffValidationReason(i) }}
                  </p>
                </div>
              </div>

              <!-- J-APE Phase 2: per-segment phase incompatibility reason + override. -->
              <div
                v-if="segmentPhaseReason(i)"
                class="rounded border border-warning/30 bg-warning/5 px-2 py-1.5"
                :data-segment-phase-reason="i"
              >
                <p
                  class="text-[10px] leading-tight text-warning"
                  :data-segment-phase-reason-text="i"
                >
                  {{ segmentPhaseReason(i) }}
                </p>
                <label
                  class="mt-1 flex items-center gap-1 text-[10px] leading-tight text-text-secondary"
                >
                  <input
                    type="checkbox"
                    class="h-3 w-3 cursor-pointer accent-warning"
                    :checked="Boolean(seg.forcePhaseOverride)"
                    :data-segment-force-override="i"
                    :disabled="isReadOnly"
                    @change="
                      setSegmentForcePhaseOverride(
                        i,
                        ($event.target as HTMLInputElement).checked,
                      )
                    "
                  />
                  <span>{{ t("gncGuidanceCard.forcePhaseOverride") }}</span>
                </label>
              </div>

              <p
                v-if="segmentReachabilityWarning(i)"
                class="rounded border border-warning/35 bg-warning/10 px-2 py-1.5 text-3xs leading-relaxed text-warning"
                role="status"
                :data-segment-reachability-warning="i"
              >
                {{ segmentReachabilityWarning(i) }}
              </p>

              <!-- Runtime semantics disclosure — C++ fires on phase >= value. -->
              <p
                v-if="segmentUsesPhaseReachedGuard(i)"
                class="rounded border border-accent/25 bg-accent/5 px-2 py-1.5 text-3xs leading-relaxed text-text-tertiary"
                :data-segment-phase-semantics="i"
              >
                {{ t("gncGuidanceCard.programPhaseReachedSemantics") }}
              </p>
            </section>
          </div>

          <button
            type="button"
            class="inline-flex w-full items-center justify-center gap-1.5 rounded-md border border-dashed border-line py-1.5 text-xs text-text-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-40"
            data-action="add-segment"
            :disabled="isReadOnly || program.length >= MAX_GUIDANCE_SEGMENTS"
            @click="addSegment"
          >
            <Plus :size="13" :stroke-width="1.7" aria-hidden="true" />
            {{ t("gncGuidanceCard.programAdd") }}
          </button>

          <p
            v-if="!programLastGuardValid"
            class="rounded border border-danger/30 bg-danger/5 px-2 py-1.5 text-3xs leading-relaxed text-danger"
            data-state="program-last-guard-warning"
          >
            {{ t("gncGuidanceCard.programLastGuardWarning") }}
          </p>
          <p
            v-if="!programMiddleGuardsValid"
            class="rounded border border-danger/30 bg-danger/5 px-2 py-1.5 text-3xs leading-relaxed text-danger"
            data-state="program-middle-guard-warning"
          >
            {{ t("gncGuidanceCard.programMiddleGuardWarning") }}
          </p>
        </div>

        <!-- ── PN gain essential (only when a PN-family backend is picked) ── -->
        <div
          v-if="anyPnBackend"
          class="rounded-md border border-line/70 bg-graphite-deeper/55 p-2.5"
          data-state="pn-essentials-open"
        >
          <label class="grid grid-cols-[minmax(0,1fr)_6rem] items-center gap-2">
            <span class="truncate text-3xs text-text-muted">{{
              t("gncGuidanceCard.pnGain")
            }}</span>
            <input
              type="number"
              step="0.1"
              min="2.0"
              max="10.0"
              :value="pnGainInput"
              data-field="pn-gain"
              :aria-invalid="pnGainValid.ariaInvalid"
              :aria-errormessage="
                pnGainValid.errorMessage ? 'guidance-pn-gain-error' : undefined
              "
              class="min-w-0 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
              @input="setPnGainInput(($event.target as HTMLInputElement).value)"
            />
          </label>
          <p
            v-if="pnGainValid.errorMessage"
            id="guidance-pn-gain-error"
            class="mt-1 text-3xs text-danger"
            role="alert"
            data-state="pn-gain-error"
          >
            {{ pnGainValid.errorMessage }}
          </p>
          <p class="mt-1 text-3xs leading-relaxed text-text-tertiary">
            {{ t("gncGuidanceCard.pnGainNote") }}
          </p>
          <p
            v-if="hasCatalogGuidanceTuning"
            class="mt-1 rounded border border-warning/30 bg-warning/10 px-2 py-1 text-3xs leading-relaxed text-warning"
            data-rule88-source="guidance-pn-gain"
            data-source="catalog.recommended_gnc.guidance_tuning.pn_gain"
          >
            {{ t("gncGuidanceCard.pnGainSourceCatalog") }}
          </p>
          <p
            v-if="saturationLabel"
            class="mt-1 inline-flex items-center gap-1 text-3xs"
            :class="saturationClass"
            data-state="pn-saturation-badge"
            data-rule94-surface="pn-saturation-hint"
          >
            <AlertCircle :size="10" :stroke-width="1.6" aria-hidden="true" />
            <span>{{ saturationLabel }}</span>
            <span class="opacity-50"
              >— {{ t("gncGuidanceCard.satEstimate") }}</span
            >
          </p>
        </div>
      </fieldset>
    </div>

    <!-- ── Tuning — bounded internal scroll, no horizontal overflow ── -->
    <div
      v-else-if="activeTab === 'tuning'"
      class="guidance-tuning-panel mt-3 max-h-[min(52vh,34rem)] space-y-3 overflow-y-auto overflow-x-hidden pr-1 text-3xs leading-relaxed text-text-tertiary"
      data-state="advanced-open"
      data-tab-panel="tuning"
    >
      <p
        v-if="isReadOnly"
        class="rounded-md border border-warning/35 bg-warning/10 px-2.5 py-2 text-3xs leading-relaxed text-warning"
        data-rule88-source="guidance-tuning"
        :data-source="
          hasCatalogGuidanceTuning
            ? 'catalog.recommended_gnc.guidance_tuning'
            : 'draft.guidance.scalar-tuning'
        "
      >
        {{ guidanceTuningSourceLabel }}
      </p>

      <section
        class="guidance-tuning-overview"
        data-state="guidance-tuning-overview"
      >
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <span class="guidance-tuning-overview__icon" aria-hidden="true">
              <SlidersHorizontal :size="13" :stroke-width="1.8" />
            </span>
            <span class="text-3xs font-semibold uppercase text-text-secondary">
              Guidance tuning
            </span>
          </div>
          <p class="mt-1 truncate text-xs text-text-primary">
            {{ summary }}
          </p>
        </div>
        <dl class="guidance-tuning-overview__stats">
          <div>
            <dt>knobs</dt>
            <dd>{{ visibleTuningKnobCount }}</dd>
          </div>
          <div>
            <dt>families</dt>
            <dd>{{ activeTuningFamilies.length }}</dd>
          </div>
        </dl>
      </section>

      <div
        class="guidance-tuning-family-strip"
        data-state="guidance-tuning-families"
      >
        <span class="guidance-tuning-chip guidance-tuning-chip--base">
          Output-scoped
        </span>
        <span
          v-for="family in activeTuningFamilies"
          :key="family"
          class="guidance-tuning-chip"
        >
          {{ family }}
        </span>
      </div>

      <fieldset
        class="guidance-readonly-surface m-0 min-w-0 space-y-3 border-0 p-0 disabled:opacity-100"
        :disabled="isReadOnly"
        :title="readOnlyControlTitle"
        data-readonly-surface="guidance-tuning"
      >
        <!-- Output-scoped: lateral-accel cap + LOS-rate filter cutoff -->
        <div class="space-y-1.5" data-advanced-group="output-scoped">
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedUniversalHelp") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">a_cmd_max (m/s²)</span>
              <input
                type="number"
                step="1"
                min="0"
                :value="readAdv('accelCmdMax', 200)"
                data-field="accel-cmd-max"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'accelCmdMax',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">LOS filter (Hz)</span>
              <input
                type="number"
                step="0.5"
                min="0"
                :value="readAdv('losRateFilterCutoffHz', 5)"
                data-field="los-rate-filter-cutoff-hz"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'losRateFilterCutoffHz',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
        </div>

        <!-- Cruise family: altitude hold + sea-skim band -->
        <div v-if="hasCruise" class="space-y-1.5" data-advanced-group="cruise">
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedCruiseHelp") }}
          </p>
          <!--
            J-GNC-LIVE-LAB.GUIDANCE-EXPERT (2/4) — isAirBreathing gate.
            A rocket has no continuous throttle, so a cruise-altitude
            knob on a rocket-propelled vehicle is inert at the runner.
            Rule #41 (cross-stage handoff) + Rule #13 (fail-loud): we
            surface the constraint inline, disabled, instead of letting
            the operator author a value the C++ silently drops.
          -->
          <p
            v-if="!isAirBreathing"
            class="rounded bg-amber-500/5 px-2 py-1 text-text-tertiary"
            data-state="cruise-air-breathing-warning"
          >
            <AlertCircle
              :size="10"
              class="-mt-px mr-1 inline"
              :stroke-width="1.6"
              aria-hidden="true"
            />
            {{ t("gncGuidanceCard.cruiseAirBreathingOnly") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">cruise alt (m AGL)</span>
              <input
                type="number"
                step="100"
                min="0"
                max="12000"
                :value="readAdv('cruiseAltitudeM', 1000)"
                data-field="cruise-altitude-m"
                :disabled="!isAirBreathing"
                class="guidance-tuning-input disabled:cursor-not-allowed disabled:opacity-50"
                @input="
                  (ev) =>
                    writeAdv(
                      'cruiseAltitudeM',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">sea-skim alt (m)</span>
              <input
                type="number"
                step="10"
                min="0"
                max="5000"
                :value="readAdv('seaSkimAltitudeM', 0)"
                data-field="sea-skim-altitude-m"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'seaSkimAltitudeM',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
        </div>

        <!--
          J-M130-FIX2 — boost altitude-hold set-point. Revealed only when the
          program carries a boost-alt-hold segment (Rule #94). Unset ⇒ omitted
          ⇒ capture-at-first-call (BoostAltHoldConfig default, Rule #20).
        -->
        <div
          v-if="hasBoostAltHold"
          class="space-y-1.5"
          data-advanced-group="boost-alt-hold"
        >
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted"
              >boost hold height above launch (m)</span
            >
            <input
              type="number"
              step="100"
              min="0"
              max="60000"
              :value="readAdv('boostAltHoldAltitudeM', 0)"
              data-field="boost-alt-hold-altitude-m"
              class="guidance-tuning-input"
              @input="
                (ev) =>
                  writeAdv(
                    'boostAltHoldAltitudeM',
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <!--
            J-CTRL-ALT-HOLD-MIGRATION (2026-07-10, Rule #102/#104) — the
            altitude-hold PID (gains kp/ki/kd + rate-damp + cmd-limit + the
            direct-fin output mode) RELOCATED out of guidance and INTO the
            pid-cascade controller. Guidance now authors ONLY the SETPOINT
            (above); the loop gains live in the Control card's "altitude-hold
            PID" panel (control.altHold → control_params alt_hold_*). This is
            the correct guidance/control split (Rule #102: guidance decides
            WHERE, control decides HOW).
          -->
          <p
            class="text-3xs text-text-muted"
            data-field="boost-alt-hold-pid-relocated-note"
          >
            {{ t("gncGuidanceCard.boostAltHoldPidRelocated") }}
          </p>
        </div>

        <!--
          J-M130-FIX3 — biased-PN impact-angle constraint. Revealed only when
          the program carries a pn-biased segment (Rule #94). Both inputs
          Unset ⇒ omitted ⇒ PnBiasedConfig defaults (impact -60°, tau 15 s;
          bit-exact, Rule #20). impactAngleDeg is up-positive; negative dives.
        -->
        <div
          v-if="hasPnBiased"
          class="space-y-1.5"
          data-advanced-group="pn-biased"
        >
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">impact angle (deg)</span>
            <input
              type="number"
              step="1"
              min="-89"
              max="89"
              :value="readAdv('impactAngleDeg', -60)"
              data-field="pn-biased-impact-angle-deg"
              class="guidance-tuning-input"
              @input="
                (ev) =>
                  writeAdv(
                    'impactAngleDeg',
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">bias decay τ (s)</span>
            <input
              type="number"
              step="1"
              min="0.1"
              max="60"
              :value="readAdv('tauBiasS', 15)"
              data-field="pn-biased-tau-bias-s"
              class="guidance-tuning-input"
              @input="
                (ev) =>
                  writeAdv(
                    'tauBiasS',
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
        </div>

        <!--
          J-INFLUENCE.3.UI — accel-path guidance gains (Rule #99). Expert sub-
          section shown for any cruise or glide phase. Until 2026-06-12 these
          gains lived as hard-coded literals (0.5 / 1.5 / 2.0) in guidance.cpp,
          so under the DEFAULT three-loop autopilot — the crash-free consumer
          of `accel_cmd_ned` — operator tuning had zero effect. The attitude-
          path siblings (k_alt / k_vz / k_gamma) reach only the quat-tracking
          autopilots (LQR / H∞). Each input forwards via useSimStore →
          guidance_params.{k_alt_accel_mps2_per_m, k_vz_accel_mps2_per_mps,
          k_gamma_accel} → CruiseConfig / GlideConfig. Unset ⇒ omitted ⇒ C++
          default = legacy literal ⇒ bit-exact (Rule #20).
        -->
        <div
          v-if="hasCruise || hasGlide"
          class="space-y-1.5"
          data-advanced-group="accel-path-gains"
        >
          <p class="flex items-center gap-1 text-text-muted">
            <span class="font-mono text-[10px] uppercase tracking-wider">
              accel-path gains (expert)
            </span>
          </p>
          <p class="rounded bg-graphite-panel/40 px-2 py-1 text-text-tertiary">
            Tune the acceleration command consumed by the default three-loop
            autopilot. Leave blank for canonical defaults (0.5 / 1.5 / 2.0).
          </p>
          <div v-if="hasCruise" class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted"
                >k_alt accel (m/s²·m⁻¹)</span
              >
              <input
                type="number"
                step="0.05"
                min="0"
                max="10"
                :value="readAdvOpt('kAltAccelMps2PerM')"
                placeholder="0.5"
                data-field="k-alt-accel"
                class="guidance-tuning-input"
                @input="
                  (ev) => {
                    const raw = (ev.target as HTMLInputElement).value;
                    writeAdvOpt(
                      'kAltAccelMps2PerM',
                      raw === '' ? undefined : Number(raw),
                    );
                  }
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted"
                >k_vz accel (m/s²·(m/s)⁻¹)</span
              >
              <input
                type="number"
                step="0.1"
                min="0"
                max="10"
                :value="readAdvOpt('kVzAccelMps2PerMps')"
                placeholder="1.5"
                data-field="k-vz-accel"
                class="guidance-tuning-input"
                @input="
                  (ev) => {
                    const raw = (ev.target as HTMLInputElement).value;
                    writeAdvOpt(
                      'kVzAccelMps2PerMps',
                      raw === '' ? undefined : Number(raw),
                    );
                  }
                "
              />
            </label>
          </div>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">k_γ accel (× g)</span>
            <input
              type="number"
              step="0.1"
              min="0"
              max="20"
              :value="readAdvOpt('kGammaAccel')"
              placeholder="2.0"
              data-field="k-gamma-accel"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const raw = (ev.target as HTMLInputElement).value;
                  writeAdvOpt(
                    'kGammaAccel',
                    raw === '' ? undefined : Number(raw),
                  );
                }
              "
            />
          </label>
        </div>

        <!--
          J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #99).
          The Cruise/Glide/PnBiased laws each emit BOTH an accel command AND an
          attitude (quaternion) command. The accel-path gains above were exposed
          earlier, but the attitude-path twins (k_alt / k_vz / k_i / k_gamma /
          alpha_trim / k_att) stayed hardcoded server-side inside the C++ Config
          defaults — a Rule #36 provenance gap: an operator running under a
          quat-tracking autopilot (lqr / indi / sdre / h-infinity / smc) could
          not see or tune what actually shaped the trajectory. Each input
          forwards via useSimStore → guidance_params.{cruise,glide,pn_biased}_*
          → the matching C++ Config. Blank ⇒ omitted ⇒ C++ default ⇒ bit-exact
          (Rule #20). Revealed only for the law that owns each knob (Rule #94).
        -->
        <div
          v-if="hasCruise"
          class="space-y-1.5"
          data-advanced-group="cruise-attitude-gains"
        >
          <p class="flex items-center gap-1 text-text-muted">
            <span class="font-mono text-[10px] uppercase tracking-wider">
              {{ t("gncGuidanceCard.attGainsCruiseTitle") }}
            </span>
          </p>
          <p class="rounded bg-graphite-panel/40 px-2 py-1 text-text-tertiary">
            {{ t("gncGuidanceCard.attGainsCruiseHelp") }}
          </p>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">α_trim (deg)</span>
            <input
              type="number"
              step="0.5"
              min="-10"
              max="15"
              :value="readAdvOpt('cruiseAlphaTrimDeg')"
              placeholder="3.0"
              data-field="cruise-alpha-trim"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt(
                    'cruiseAlphaTrimDeg',
                    r === '' ? null : Number(r),
                  );
                }
              "
            />
          </label>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">k_alt (rad·m⁻¹)</span>
            <input
              type="number"
              step="0.001"
              min="0"
              max="0.05"
              :value="readAdvOpt('cruiseKAlt')"
              placeholder="0.002"
              data-field="cruise-k-alt"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt('cruiseKAlt', r === '' ? undefined : Number(r));
                }
              "
            />
          </label>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">k_vz (rad·(m/s)⁻¹)</span>
            <input
              type="number"
              step="0.005"
              min="0"
              max="0.5"
              :value="readAdvOpt('cruiseKVz')"
              placeholder="0.02"
              data-field="cruise-k-vz"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt('cruiseKVz', r === '' ? undefined : Number(r));
                }
              "
            />
          </label>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">k_i (rad·(m·s)⁻¹)</span>
            <input
              type="number"
              step="0.0005"
              min="0"
              max="0.01"
              :value="readAdvOpt('cruiseKI')"
              placeholder="0.0"
              data-field="cruise-k-i"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt('cruiseKI', r === '' ? undefined : Number(r));
                }
              "
            />
          </label>
        </div>

        <div
          v-if="hasGlide"
          class="space-y-1.5"
          data-advanced-group="glide-attitude-gains"
        >
          <p class="flex items-center gap-1 text-text-muted">
            <span class="font-mono text-[10px] uppercase tracking-wider">
              {{ t("gncGuidanceCard.attGainsGlideTitle") }}
            </span>
          </p>
          <p class="rounded bg-graphite-panel/40 px-2 py-1 text-text-tertiary">
            {{ t("gncGuidanceCard.attGainsGlideHelp") }}
          </p>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">α_trim (deg)</span>
            <input
              type="number"
              step="0.5"
              min="-10"
              max="20"
              :value="readAdvOpt('glideAlphaTrimDeg')"
              placeholder="4.0"
              data-field="glide-alpha-trim"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt('glideAlphaTrimDeg', r === '' ? null : Number(r));
                }
              "
            />
          </label>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">k_γ (dimensionless)</span>
            <input
              type="number"
              step="0.1"
              min="0"
              max="5"
              :value="readAdvOpt('glideKGamma')"
              placeholder="0.5"
              data-field="glide-k-gamma"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt('glideKGamma', r === '' ? undefined : Number(r));
                }
              "
            />
          </label>
        </div>

        <div
          v-if="hasPnBiased"
          class="space-y-1.5"
          data-advanced-group="pn-biased-attitude-gains"
        >
          <p class="flex items-center gap-1 text-text-muted">
            <span class="font-mono text-[10px] uppercase tracking-wider">
              {{ t("gncGuidanceCard.attGainsPnBiasedTitle") }}
            </span>
          </p>
          <p class="rounded bg-graphite-panel/40 px-2 py-1 text-text-tertiary">
            {{ t("gncGuidanceCard.attGainsPnBiasedHelp") }}
          </p>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">α_trim (deg)</span>
            <input
              type="number"
              step="0.5"
              min="-10"
              max="15"
              :value="readAdvOpt('pnBiasedAlphaTrimDeg')"
              placeholder="0.0"
              data-field="pn-biased-alpha-trim"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt(
                    'pnBiasedAlphaTrimDeg',
                    r === '' ? null : Number(r),
                  );
                }
              "
            />
          </label>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">k_att (rad·(m/s²)⁻¹)</span>
            <input
              type="number"
              step="0.005"
              min="0"
              max="1"
              :value="readAdvOpt('pnBiasedKAttRadPerMps2')"
              placeholder="0.02"
              data-field="pn-biased-k-att"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt(
                    'pnBiasedKAttRadPerMps2',
                    r === '' ? undefined : Number(r),
                  );
                }
              "
            />
          </label>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">att bias limit (rad)</span>
            <input
              type="number"
              step="0.05"
              min="0"
              max="1.57"
              :value="readAdvOpt('pnBiasedAttBiasLimitRad')"
              placeholder="0.349"
              data-field="pn-biased-att-bias-limit"
              class="guidance-tuning-input"
              @input="
                (ev) => {
                  const r = (ev.target as HTMLInputElement).value;
                  writeAdvOpt(
                    'pnBiasedAttBiasLimitRad',
                    r === '' ? undefined : Number(r),
                  );
                }
              "
            />
          </label>
        </div>

        <!--
          J-GNC-LIVE-LAB.GUIDANCE-EXPERT (4/4) — autothrottle (J-ATH).
          Speed-hold Mach controller for air-breathing cruise. The
          isAirBreathing gate disables the entire panel + surfaces the
          honest "rockets have no throttle" advisory (Rule #41 cross-
          stage handoff + Rule #13 fail-loud). Editing on a rocket would
          author bytes the C++ runner silently drops.
        -->
        <div class="space-y-1.5" data-advanced-group="autothrottle">
          <p class="flex items-center gap-1 text-text-muted">
            <Wind :size="11" :stroke-width="1.6" aria-hidden="true" />
            {{ t("gncGuidanceCard.advancedAutothrottleHelp") }}
          </p>
          <p
            v-if="!isAirBreathing"
            class="rounded bg-amber-500/5 px-2 py-1 text-text-tertiary"
            data-state="autothrottle-air-breathing-warning"
          >
            <AlertCircle
              :size="10"
              class="-mt-px mr-1 inline"
              :stroke-width="1.6"
              aria-hidden="true"
            />
            {{ t("gncGuidanceCard.autothrottleAirBreathingOnly") }}
          </p>
          <label class="flex items-center gap-2">
            <input
              type="checkbox"
              :checked="autothrottle?.enabled ?? false"
              :disabled="!isAirBreathing"
              data-field="autothrottle-enabled"
              class="rounded border-line bg-graphite-panel text-accent disabled:cursor-not-allowed disabled:opacity-40"
              @change="toggleAth(($event.target as HTMLInputElement).checked)"
            />
            <span class="truncate text-text-muted">{{
              t("gncGuidanceCard.autothrottleEnabled")
            }}</span>
          </label>
          <div
            v-if="autothrottle?.enabled && isAirBreathing"
            class="space-y-1.5"
            data-state="autothrottle-knobs"
          >
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">target Mach</span>
              <input
                type="number"
                step="0.05"
                min="0.3"
                max="3.0"
                :value="autothrottle?.targetMach ?? 0.8"
                data-field="autothrottle-target-mach"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    setAth({
                      targetMach: Number((ev.target as HTMLInputElement).value),
                    })
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">Kp</span>
              <input
                type="number"
                step="0.05"
                min="0"
                max="5"
                :value="autothrottle?.kp ?? 0.5"
                data-field="autothrottle-kp"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    setAth({
                      kp: Number((ev.target as HTMLInputElement).value),
                    })
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">Ki</span>
              <input
                type="number"
                step="0.01"
                min="0"
                max="2"
                :value="autothrottle?.ki ?? 0.1"
                data-field="autothrottle-ki"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    setAth({
                      ki: Number((ev.target as HTMLInputElement).value),
                    })
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">throttle min</span>
              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                :value="autothrottle?.throttleMin ?? 0"
                data-field="autothrottle-throttle-min"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    setAth({
                      throttleMin: Number(
                        (ev.target as HTMLInputElement).value,
                      ),
                    })
                "
              />
            </label>
          </div>
        </div>

        <!--
          Glide family: equilibrium L/D.
          J-GNC-LIVE-LAB.GUIDANCE-EXPERT (1/4) — family-derived default.
          Pre-EXPERT the placeholder was a hardcoded `3.0` (Rule #37
          violation — L/D varies by vehicle: anti-tank ATGM ≈ 0.8, cruise
          missile ≈ 8.0). `pickRangeLd(null, family)` returns the J-F-G.1
          family-typical L/D so the wizard knob lands at a realistic
          baseline + the operator can override.
        -->
        <div v-if="hasGlide" class="space-y-1.5" data-advanced-group="glide">
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedGlideHelp") }}
          </p>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">L/D ratio</span>
            <input
              type="number"
              step="0.5"
              min="0.5"
              max="12"
              :value="readAdv('liftDragRatio', familyLiftDragDefault)"
              :placeholder="familyLiftDragDefault.toFixed(1)"
              data-field="lift-drag-ratio"
              class="guidance-tuning-input"
              @input="
                (ev) =>
                  writeAdv(
                    'liftDragRatio',
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <p class="text-text-tertiary" data-state="glide-family-default">
            {{
              t("gncGuidanceCard.glideFamilyDefault", {
                value: familyLiftDragDefault.toFixed(1),
              })
            }}
          </p>
        </div>

        <!-- Optimal-PN family: N' (Bryson 1969) -->
        <div
          v-if="hasOptimalPn"
          class="space-y-1.5"
          data-advanced-group="optimal-pn"
        >
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedOptimalPnHelp") }}
          </p>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">N' (Bryson)</span>
            <input
              type="number"
              step="0.1"
              min="3"
              max="10"
              :value="readAdv('optimalPnNPrime', 3.5)"
              data-field="optimal-pn-n-prime"
              class="guidance-tuning-input"
              @input="
                (ev) =>
                  writeAdv(
                    'optimalPnNPrime',
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
        </div>

        <!-- Bang-bang RCS family: λ + U_max + ε (Wertz §18.6) -->
        <div
          v-if="hasBangBang"
          class="space-y-1.5"
          data-advanced-group="bang-bang"
        >
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedBangBangHelp") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">λ</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="readAdv('bangBangLambda', 1.0)"
                data-field="bang-bang-lambda"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'bangBangLambda',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">U_max (m/s²)</span>
              <input
                type="number"
                step="1"
                min="0"
                :value="readAdv('bangBangUMaxMps2', 50)"
                data-field="bang-bang-u-max"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'bangBangUMaxMps2',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">ε (m/s)</span>
              <input
                type="number"
                step="0.01"
                min="0"
                :value="readAdv('bangBangEpsilon', 0.1)"
                data-field="bang-bang-epsilon"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'bangBangEpsilon',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
        </div>

        <!-- CLOS beam-rider family: Kp + Kd -->
        <div v-if="hasClos" class="space-y-1.5" data-advanced-group="clos">
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedClosHelp") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">Kp</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="readAdv('closKp', 2.0)"
                data-field="clos-kp"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'closKp',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">Kd</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="readAdv('closKd', 0.5)"
                data-field="clos-kd"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'closKd',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
        </div>

        <!-- IGC family: N + angular accel max -->
        <div v-if="hasIgc" class="space-y-1.5" data-advanced-group="igc">
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedIgcHelp") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">N</span>
              <input
                type="number"
                step="0.1"
                min="2"
                max="10"
                :value="readAdv('igcN', 4.0)"
                data-field="igc-n"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'igcN',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">α̇_max (rad/s²)</span>
              <input
                type="number"
                step="1"
                min="0"
                :value="readAdv('igcAngularAccelMaxRadS2', 20)"
                data-field="igc-angular-accel-max"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'igcAngularAccelMaxRadS2',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
        </div>

        <!-- Impact-angle family: N1 + N2 + terminal γ -->
        <div
          v-if="hasImpactAngle"
          class="space-y-1.5"
          data-advanced-group="impact-angle"
        >
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedImpactAngleHelp") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">N₁</span>
              <input
                type="number"
                step="0.1"
                min="2"
                max="10"
                :value="readAdv('impactAngleN1', 4.0)"
                data-field="impact-angle-n1"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'impactAngleN1',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">N₂</span>
              <input
                type="number"
                step="0.1"
                min="2"
                max="10"
                :value="readAdv('impactAngleN2', 2.5)"
                data-field="impact-angle-n2"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'impactAngleN2',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">γ_des (°)</span>
              <input
                type="number"
                step="1"
                min="-90"
                max="0"
                :value="readAdv('impactAngleGammaDeg', -45)"
                data-field="impact-angle-gamma"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'impactAngleGammaDeg',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
        </div>

        <!-- SMC guidance family: K + Φ -->
        <div
          v-if="hasSmcGuidance"
          class="space-y-1.5"
          data-advanced-group="smc-guidance"
        >
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedSmcHelp") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">K</span>
              <input
                type="number"
                step="0.5"
                min="0"
                :value="readAdv('smcK', 5.0)"
                data-field="smc-guidance-k"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'smcK',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">Φ</span>
              <input
                type="number"
                step="0.01"
                min="0"
                :value="readAdv('smcPhi', 0.1)"
                data-field="smc-guidance-phi"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'smcPhi',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
        </div>

        <!-- Pure pursuit / lead collision: heading-rate gain K -->
        <div
          v-if="hasPurePursuit"
          class="space-y-1.5"
          data-advanced-group="pure-pursuit"
        >
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedPurePursuitHelp") }}
          </p>
          <label class="guidance-tuning-row">
            <span class="truncate text-text-muted">K (rad/s)</span>
            <input
              type="number"
              step="0.1"
              min="0"
              :value="readAdv('purePursuitK', 1.0)"
              data-field="pure-pursuit-k"
              class="guidance-tuning-input"
              @input="
                (ev) =>
                  writeAdv(
                    'purePursuitK',
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
        </div>

        <!-- Pitch program: mode (enum) + burnout pitch -->
        <div
          v-if="hasPitchProgram"
          class="space-y-1.5"
          data-advanced-group="pitch-program"
        >
          <p class="text-text-muted">
            {{ t("gncGuidanceCard.advancedPitchProgramHelp") }}
          </p>
          <div class="space-y-1.5">
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">mode</span>
              <select
                :value="readAdv('pitchProgramMode', 'gravity-turn')"
                data-field="pitch-program-mode"
                class="guidance-tuning-input"
                @change="
                  (ev) =>
                    writeAdv(
                      'pitchProgramMode',
                      (ev.target as HTMLSelectElement).value as
                        | 'gravity-turn'
                        | 'programmed'
                        | 'tabulated',
                    )
                "
              >
                <option value="gravity-turn">gravity-turn</option>
                <option value="programmed">programmed</option>
                <option value="tabulated">tabulated</option>
              </select>
            </label>
            <label class="guidance-tuning-row">
              <span class="truncate text-text-muted">γ_burnout (°)</span>
              <input
                type="number"
                step="1"
                min="-90"
                max="90"
                :value="readAdv('pitchProgramBurnoutPitchDeg', 45)"
                data-field="pitch-program-burnout-pitch"
                class="guidance-tuning-input"
                @input="
                  (ev) =>
                    writeAdv(
                      'pitchProgramBurnoutPitchDeg',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <!-- J-GNC-PITCHTAB — Tabulated θ(t) schedule editor -->
            <div
              v-if="readAdv('pitchProgramMode', 'gravity-turn') === 'tabulated'"
              class="space-y-1.5"
              data-field="pitch-program-schedule"
            >
              <p class="text-3xs text-text-muted">
                {{ t("gncGuidanceCard.pitchScheduleHelp") }}
              </p>
              <div
                class="flex items-center justify-between gap-2 rounded border px-2 py-1.5"
                :class="
                  pitchScheduleWarning === null
                    ? 'border-success/30 bg-success/[0.06]'
                    : 'border-warning/30 bg-warning/[0.06]'
                "
                data-state="pitch-schedule-summary"
              >
                <span
                  class="inline-flex min-w-0 items-center gap-1.5 font-mono text-3xs"
                  :class="
                    pitchScheduleWarning === null
                      ? 'text-success'
                      : 'text-warning'
                  "
                >
                  <span aria-hidden="true">✓</span>
                  <span>
                    {{
                      t("gncGuidanceCard.pitchScheduleLoaded", {
                        count: pitchSchedule.length,
                      })
                    }}
                  </span>
                </span>
                <button
                  type="button"
                  class="shrink-0 rounded border border-line/60 px-2 py-0.5 text-3xs text-text-muted hover:text-text-primary"
                  :aria-expanded="pitchScheduleTableOpen"
                  data-action="pitch-schedule-toggle"
                  @click="togglePitchScheduleTable()"
                >
                  {{
                    pitchScheduleTableOpen
                      ? t("gncGuidanceCard.pitchScheduleHide")
                      : t("gncGuidanceCard.pitchScheduleShow")
                  }}
                </button>
              </div>
              <div
                v-if="pitchScheduleTableOpen"
                class="space-y-1.5"
                data-state="pitch-schedule-table"
              >
                <div
                  v-for="item in visiblePitchScheduleRows"
                  :key="item.index"
                  class="flex items-center gap-1.5"
                  data-pitch-schedule-row
                  :data-pitch-schedule-index="item.index"
                >
                  <input
                    type="number"
                    step="0.5"
                    :value="item.row.timeS"
                    :disabled="isReadOnly"
                    data-field="pitch-schedule-time"
                    class="guidance-tuning-input min-w-0 flex-1"
                    :aria-label="t('gncGuidanceCard.pitchScheduleTimeLabel')"
                    @input="
                      (ev) =>
                        updatePitchScheduleRow(
                          item.index,
                          'timeS',
                          (ev.target as HTMLInputElement).value,
                        )
                    "
                  />
                  <input
                    type="number"
                    step="1"
                    min="-90"
                    max="90"
                    :value="item.row.pitchDeg"
                    :disabled="isReadOnly"
                    data-field="pitch-schedule-pitch"
                    class="guidance-tuning-input min-w-0 flex-1"
                    :aria-label="t('gncGuidanceCard.pitchSchedulePitchLabel')"
                    @input="
                      (ev) =>
                        updatePitchScheduleRow(
                          item.index,
                          'pitchDeg',
                          (ev.target as HTMLInputElement).value,
                        )
                    "
                  />
                  <input
                    type="number"
                    step="0.1"
                    :value="item.row.bearingDeg ?? ''"
                    :disabled="isReadOnly"
                    data-field="pitch-schedule-bearing"
                    class="guidance-tuning-input min-w-0 flex-1"
                    :aria-label="t('gncGuidanceCard.pitchScheduleBearingLabel')"
                    @input="
                      (ev) =>
                        updatePitchScheduleBearing(
                          item.index,
                          (ev.target as HTMLInputElement).value,
                        )
                    "
                  />
                  <button
                    type="button"
                    :disabled="isReadOnly"
                    data-action="pitch-schedule-remove"
                    class="shrink-0 rounded border border-line/60 px-1.5 text-text-muted hover:text-text-primary disabled:opacity-40"
                    :aria-label="t('gncGuidanceCard.pitchScheduleRemove')"
                    @click="removePitchScheduleRow(item.index)"
                  >
                    ✕
                  </button>
                </div>
                <div
                  v-if="pitchSchedulePageCount > 1"
                  class="flex items-center justify-between gap-2 border-t border-line/40 pt-1.5"
                  data-state="pitch-schedule-pagination"
                >
                  <button
                    type="button"
                    class="rounded border border-line/60 px-2 py-0.5 text-3xs text-text-muted hover:text-text-primary disabled:opacity-40"
                    :disabled="pitchSchedulePage === 0"
                    data-action="pitch-schedule-previous"
                    @click="showPreviousPitchSchedulePage()"
                  >
                    {{ t("gncGuidanceCard.pitchSchedulePrevious") }}
                  </button>
                  <span class="font-mono text-3xs text-text-muted">
                    {{
                      t("gncGuidanceCard.pitchScheduleRange", {
                        start: pitchSchedulePageStart + 1,
                        end: Math.min(
                          pitchSchedulePageStart + PITCH_SCHEDULE_PAGE_SIZE,
                          pitchSchedule.length,
                        ),
                        total: pitchSchedule.length,
                      })
                    }}
                  </span>
                  <button
                    type="button"
                    class="rounded border border-line/60 px-2 py-0.5 text-3xs text-text-muted hover:text-text-primary disabled:opacity-40"
                    :disabled="pitchSchedulePage >= pitchSchedulePageCount - 1"
                    data-action="pitch-schedule-next"
                    @click="showNextPitchSchedulePage()"
                  >
                    {{ t("gncGuidanceCard.pitchScheduleNext") }}
                  </button>
                </div>
              </div>
              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  :disabled="
                    isReadOnly ||
                    pitchSchedule.length >= MAX_PITCH_SCHEDULE_POINTS
                  "
                  data-action="pitch-schedule-add"
                  class="rounded border border-line/60 px-2 py-0.5 text-3xs text-text-muted hover:text-text-primary disabled:opacity-40"
                  @click="addPitchScheduleRow()"
                >
                  {{ t("gncGuidanceCard.pitchScheduleAdd") }}
                </button>
                <label
                  class="cursor-pointer rounded border border-line/60 px-2 py-0.5 text-3xs text-text-muted hover:text-text-primary"
                  :class="{ 'pointer-events-none opacity-40': isReadOnly }"
                >
                  {{ t("gncGuidanceCard.pitchScheduleImportCsv") }}
                  <input
                    type="file"
                    accept=".csv,text/csv,text/plain"
                    class="hidden"
                    :disabled="isReadOnly"
                    data-field="pitch-schedule-csv"
                    @change="onPitchScheduleCsvFile"
                  />
                </label>
                <span class="text-3xs text-text-muted">
                  {{ pitchSchedule.length }}/{{ MAX_PITCH_SCHEDULE_POINTS }}
                </span>
              </div>
              <p
                v-if="pitchScheduleWarning"
                class="text-3xs text-warning"
                data-field="pitch-schedule-warning"
              >
                {{ pitchScheduleWarning }}
              </p>
              <!-- Auto-designer (SR-GUI-PITCHPROG-003): seed from a gravity
                   turn. Design-only; the signed sim runs the real physics. -->
              <div
                class="mt-1 space-y-1.5 rounded border border-line/50 bg-graphite-deeper/40 px-2 py-1.5"
                data-field="pitch-schedule-designer"
              >
                <p class="text-3xs font-semibold text-text-tertiary">
                  {{ t("gncGuidanceCard.pitchScheduleDesignTitle") }}
                </p>
                <p class="text-3xs text-text-muted">
                  {{ t("gncGuidanceCard.pitchScheduleDesignHelp") }}
                </p>
                <div class="flex flex-wrap items-end gap-1.5">
                  <label class="flex flex-col gap-0.5 text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.pitchScheduleDesignGamma0") }}
                    <input
                      v-model.number="pitchDesignGamma0Deg"
                      type="number"
                      step="1"
                      min="-90"
                      max="90"
                      :disabled="isReadOnly"
                      data-field="pitch-design-gamma0"
                      class="guidance-tuning-input w-16"
                    />
                  </label>
                  <label class="flex flex-col gap-0.5 text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.pitchScheduleDesignTEnd") }}
                    <input
                      v-model.number="pitchDesignTEndS"
                      type="number"
                      step="0.5"
                      min="0.5"
                      :disabled="isReadOnly"
                      data-field="pitch-design-tend"
                      class="guidance-tuning-input w-16"
                    />
                  </label>
                  <label class="flex flex-col gap-0.5 text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.pitchScheduleDesignKnots") }}
                    <input
                      v-model.number="pitchDesignKnots"
                      type="number"
                      step="1"
                      min="2"
                      :max="MAX_PITCH_SCHEDULE_POINTS"
                      :disabled="isReadOnly"
                      data-field="pitch-design-knots"
                      class="guidance-tuning-input w-14"
                    />
                  </label>
                  <label class="flex flex-col gap-0.5 text-3xs text-text-muted">
                    {{ t("gncGuidanceCard.pitchScheduleDesignApogee") }}
                    <input
                      v-model.number="pitchDesignTargetApogeeM"
                      type="number"
                      step="100"
                      min="0"
                      :disabled="isReadOnly"
                      data-field="pitch-design-apogee"
                      class="guidance-tuning-input w-20"
                      :placeholder="
                        t(
                          'gncGuidanceCard.pitchScheduleDesignApogeePlaceholder',
                        )
                      "
                    />
                  </label>
                  <button
                    type="button"
                    :disabled="isReadOnly"
                    data-action="pitch-schedule-design"
                    class="rounded border border-accent/50 bg-accent/10 px-2 py-0.5 text-3xs text-accent hover:bg-accent/20 disabled:opacity-40"
                    @click="designPitchScheduleFromArc()"
                  >
                    {{ t("gncGuidanceCard.pitchScheduleDesignApply") }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <p
          class="rounded-md border border-accent/25 bg-accent/5 px-2.5 py-2 leading-relaxed"
        >
          {{ t("gncGuidanceCard.advancedLink") }}
        </p>
      </fieldset>
    </div>

    <div
      v-else
      class="mt-3 max-h-[min(52vh,34rem)] space-y-2 overflow-y-auto overflow-x-hidden pr-1"
      data-tab-panel="diagnostics"
    >
      <section
        class="rounded-md border border-line/70 bg-graphite-deeper/55 px-3 py-2"
      >
        <div
          class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-text-tertiary"
        >
          <Route :size="12" :stroke-width="1.7" aria-hidden="true" />
          {{ t("gncGuidanceCard.diagnosticsProgramTitle") }}
        </div>
        <p class="mt-1 text-3xs leading-relaxed text-text-muted">
          {{ t("gncGuidanceCard.diagnosticsProgramBody") }}
        </p>
      </section>

      <section
        class="rounded-md border border-line/70 bg-graphite-deeper/55 px-3 py-2"
      >
        <div
          class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-text-tertiary"
        >
          <SlidersHorizontal
            :size="12"
            :stroke-width="1.7"
            aria-hidden="true"
          />
          {{ t("gncGuidanceCard.diagnosticsTuningTitle") }}
        </div>
        <p class="mt-1 text-3xs leading-relaxed text-text-muted">
          {{ t("gncGuidanceCard.diagnosticsTuningBody") }}
        </p>
      </section>

      <section
        class="rounded-md border px-3 py-2"
        :class="
          programLastGuardValid
            ? 'border-emerald-500/25 bg-emerald-500/5'
            : 'border-danger/30 bg-danger/5'
        "
      >
        <div
          class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide"
          :class="programLastGuardValid ? 'text-emerald-500' : 'text-danger'"
        >
          <Activity :size="12" :stroke-width="1.7" aria-hidden="true" />
          {{ t("gncGuidanceCard.diagnosticsGuardTitle") }}
        </div>
        <p class="mt-1 text-3xs leading-relaxed text-text-muted">
          {{
            programLastGuardValid
              ? t("gncGuidanceCard.diagnosticsGuardOk")
              : t("gncGuidanceCard.programLastGuardWarning")
          }}
        </p>
      </section>
    </div>
  </section>
</template>

<style scoped>
.guidance-tuning-panel {
  scrollbar-width: thin;
  scrollbar-color: rgb(79 184 214 / 0.45) rgb(255 255 255 / 0.05);
}

.guidance-tuning-panel::-webkit-scrollbar {
  width: 7px;
}

.guidance-tuning-panel::-webkit-scrollbar-track {
  background: rgb(255 255 255 / 0.04);
  border-radius: 999px;
}

.guidance-tuning-panel::-webkit-scrollbar-thumb {
  background: rgb(79 184 214 / 0.42);
  border-radius: 999px;
}

.guidance-tuning-overview {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.75rem;
  align-items: center;
  min-height: 4.25rem;
  padding: 0.75rem;
  overflow: hidden;
  border: 1px solid rgb(79 184 214 / 0.26);
  border-radius: 8px;
  background:
    linear-gradient(135deg, rgb(79 184 214 / 0.14), transparent 52%),
    linear-gradient(180deg, rgb(28 28 31 / 0.78), rgb(1 1 2 / 0.82));
  box-shadow:
    inset 0 1px 0 rgb(255 255 255 / 0.05),
    0 10px 32px rgb(0 0 0 / 0.28);
}

.guidance-tuning-overview__icon {
  display: inline-grid;
  width: 1.55rem;
  height: 1.55rem;
  place-items: center;
  border: 1px solid rgb(79 184 214 / 0.28);
  border-radius: 6px;
  color: #7ac9df;
  background: rgb(15 31 37 / 0.74);
}

.guidance-tuning-overview__stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(3.2rem, auto));
  gap: 0.4rem;
}

.guidance-tuning-overview__stats div {
  min-width: 3.2rem;
  padding: 0.4rem 0.5rem;
  border: 1px solid rgb(255 255 255 / 0.07);
  border-radius: 6px;
  background: rgb(1 1 2 / 0.62);
  text-align: right;
}

.guidance-tuning-overview__stats dt {
  color: #8f98a6;
  font-size: 0.625rem;
  line-height: 0.8rem;
  text-transform: uppercase;
}

.guidance-tuning-overview__stats dd {
  margin: 0.05rem 0 0;
  color: #f7f8f8;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.875rem;
  line-height: 1rem;
  font-variant-numeric: tabular-nums;
}

.guidance-tuning-family-strip {
  display: flex;
  gap: 0.35rem;
  padding-bottom: 0.1rem;
  overflow-x: auto;
  scrollbar-width: none;
}

.guidance-tuning-family-strip::-webkit-scrollbar {
  display: none;
}

.guidance-tuning-chip {
  flex: 0 0 auto;
  padding: 0.18rem 0.5rem;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 999px;
  color: #c2c9d8;
  background: rgb(28 28 31 / 0.62);
  font-size: 0.65rem;
  line-height: 0.9rem;
  white-space: nowrap;
}

.guidance-tuning-chip--base {
  border-color: rgb(79 184 214 / 0.3);
  color: #7ac9df;
  background: rgb(15 31 37 / 0.72);
}

.guidance-tuning-panel [data-advanced-group] {
  padding: 0.65rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 8px;
  background:
    linear-gradient(180deg, rgb(35 35 38 / 0.42), rgb(15 16 17 / 0.46)),
    rgb(8 9 10 / 0.72);
  box-shadow: inset 0 1px 0 rgb(255 255 255 / 0.035);
}

.guidance-tuning-panel [data-advanced-group] > p:first-child {
  margin-bottom: 0.5rem;
  color: #a8b0bd;
}

.guidance-tuning-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(5.35rem, 6.25rem);
  gap: 0.65rem;
  align-items: center;
  min-height: 2.25rem;
  padding: 0.45rem 0.5rem 0.45rem 0.65rem;
  border: 1px solid rgb(255 255 255 / 0.065);
  border-radius: 6px;
  background: rgb(1 1 2 / 0.42);
  transition:
    border-color 160ms ease,
    background 160ms ease;
}

.guidance-tuning-row:focus-within {
  border-color: rgb(79 184 214 / 0.45);
  background: rgb(15 31 37 / 0.5);
}

.guidance-tuning-input {
  width: 100%;
  min-width: 0;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 5px;
  background: rgb(15 16 17 / 0.94);
  padding: 0.25rem 0.45rem;
  color: #f7f8f8;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.6875rem;
  line-height: 1rem;
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.guidance-tuning-input:focus {
  border-color: rgb(79 184 214 / 0.62);
  outline: none;
  box-shadow: 0 0 0 1px rgb(79 184 214 / 0.18);
}

.guidance-readonly-surface :is(input, select, textarea, button):disabled {
  cursor: not-allowed;
  opacity: 1;
}

.guidance-readonly-surface :is(input, select, textarea):disabled {
  border-color: rgba(250, 204, 21, 0.35);
  background: rgba(250, 204, 21, 0.04);
  color: #f7f8f8;
  -webkit-text-fill-color: #f7f8f8;
}

.guidance-readonly-surface button:disabled {
  border-color: rgba(250, 204, 21, 0.3);
  color: #c6ceda;
}
</style>
