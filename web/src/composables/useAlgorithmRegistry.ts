/**
 * R3.2.6 — Composable for dynamic GNC backend discovery.
 *
 * Primary source: ``GET /api/gnc/backends/{kind}`` — backed by the MDB
 * (Mission Database, R3.15.6). Returns the full 35-algorithm catalog
 * including ckf15 / factor-graph / mht / linear-mpc / sliding-mode-control
 * / h-infinity / 8 hidden guidance laws that are visible to the engine
 * via Track B's ``ClosedLoopRunner`` but were previously hardcoded out
 * of the wizard.
 *
 * Fallback: ``GET /api/algorithms/list?kind=...`` (legacy registry) — a
 * smaller subset (32 algorithms) used only when the MDB endpoint is
 * unreachable. Both shapes flow into the same ``AlgorithmEntry`` type so
 * downstream consumers don't care which path served the response.
 *
 * Usage:
 *   const { algorithms, loading, error, forPhase, isSelectable } =
 *     useAlgorithmRegistry('guidance')
 *   // or with capability filtering (J-R3.2.6.4):
 *   const { algorithms } = useAlgorithmRegistry('control', ['tvc'])
 *
 * @req SR-UX-REG-001 SR-UX-REG-002
 */

import {
  computed,
  onMounted,
  ref,
  toValue,
  type MaybeRefOrGetter,
  type Ref,
} from "vue";
import {
  listAlgorithms,
  type AlgorithmEntry,
  type AlgorithmKind,
} from "@/api/algorithms";
import {
  isAlgorithmCompatible,
  getIncompatibilityReason,
} from "@/lib/algorithmCompatibility";
import {
  flightPhaseCategory,
  type FlightPhaseCategory,
} from "@/types/enums/flight_phase.generated";

export interface UseAlgorithmRegistryReturn {
  /** All algorithms for this kind (filtered by capabilities if provided). */
  algorithms: Ref<AlgorithmEntry[]>;
  /** True while the initial fetch is in flight. */
  loading: Ref<boolean>;
  /** Non-null if fetch failed (algorithms will be empty). */
  error: Ref<string | null>;
  /** Filter algorithms by applicable phase (client-side). */
  forPhase: (phase: string) => AlgorithmEntry[];
  /** Check if an algorithm is selectable based on availability. */
  isSelectable: (entry: AlgorithmEntry) => boolean;
  /** Get display suffix for availability status. */
  availabilitySuffix: (entry: AlgorithmEntry) => string;
  /** R7.4.3 — Board-profile incompatibility reason, or null if compatible. */
  boardIncompatibilityReason: (entryId: string) => string | null;
  /**
   * Rule #18 (actuator dimension, J-R7.GUID-ACTUATOR-UI) — reactive
   * guidance↔actuator compatibility reason against the CHOSEN allocator, or
   * null when compatible / agnostic / no allocator picked yet. Unlike a board
   * incompatibility (which greys the option out), this is a VISIBLE WARNING the
   * caller renders WITHOUT disabling the option — the run still proceeds in
   * sandbox (R7.34); it mirrors the run-time `collect_guidance_actuator_
   * compatibility_warnings` so the operator sees the mismatch on Stage 3.3
   * instead of only after the run.
   */
  actuatorIncompatibilityReason: (entryId: string) => string | null;
  /**
   * J-LGB (Launcher→GNC Bridge, Rule #18 + Rule #41) — reactive
   * guidance↔launcher-archetype compatibility reason against the CHOSEN
   * launcher (Page 2.3), or null when compatible / agnostic / no launcher
   * picked yet. A SOFT WARNING (does NOT disable the option — R7.34 sandbox);
   * mirrors the run-time `collect_launcher_guidance_warnings`. Fires when a
   * boost-phase law that assumes a free vertical climb (`pitch-program` /
   * `gravity-turn`) is paired with a non-vertical-release archetype
   * (aircraft_pylon / aircraft_rail / soft_tube).
   */
  launcherIncompatibilityReason: (entryId: string) => string | null;
}

/**
 * Map an MDB ``/api/gnc/backends/{kind}`` row to the unified
 * ``AlgorithmEntry`` shape. The MDB row carries strictly less metadata
 * (no description / reference / param_schema) — Stage 3 pages don't
 * surface those fields anyway, so empty strings are honest defaults.
 */
function mdbRowToEntry(row: {
  value: string;
  label: string;
  availability?: string;
  phases?: string[];
  design_phases?: string[];
  required_capabilities?: string[];
  runnable?: boolean;
  reason?: string | null;
  flight_runnable?: boolean | null;
  chain_child?: boolean;
  runtime_backend?: string | null;
  applicable_actuators?: string[];
  allocation_configured_channels?: string[];
  allocation_requires_rcs_model?: boolean;
  allocation_passive?: boolean;
  allocation_unavailable_reason?: string | null;
  guidance_possible_output_domains?: AlgorithmEntry["guidance_possible_output_domains"];
  guidance_output_composition?: AlgorithmEntry["guidance_output_composition"];
  guidance_default_output_domains?: AlgorithmEntry["guidance_default_output_domains"];
  guidance_default_output_composition?: AlgorithmEntry["guidance_default_output_composition"];
  guidance_reference_output_domains?: AlgorithmEntry["guidance_reference_output_domains"];
  guidance_default_reference_output_domains?: AlgorithmEntry["guidance_default_reference_output_domains"];
  guidance_reference_role?: AlgorithmEntry["guidance_reference_role"];
  guidance_reference_epoch?: AlgorithmEntry["guidance_reference_epoch"];
  guidance_preactivation_policy?: AlgorithmEntry["guidance_preactivation_policy"];
  guidance_reset_policy?: AlgorithmEntry["guidance_reset_policy"];
  guidance_required_inputs?: AlgorithmEntry["guidance_required_inputs"];
  normative_quantities?: string[];
  control_guidance_input_domains?: AlgorithmEntry["control_guidance_input_domains"];
  control_guidance_input_priority?: AlgorithmEntry["control_guidance_input_priority"];
  control_default_guidance_input_domains?: AlgorithmEntry["control_default_guidance_input_domains"];
  control_guidance_compound_input_domains?: AlgorithmEntry["control_guidance_compound_input_domains"];
  control_default_guidance_compound_input_domains?: AlgorithmEntry["control_default_guidance_compound_input_domains"];
}): AlgorithmEntry {
  return {
    id: row.value,
    display_name: row.label,
    description: "",
    reference: "",
    dal: "B",
    availability: (row.availability ??
      "available") as AlgorithmEntry["availability"],
    required_capabilities: row.required_capabilities ?? [],
    applicable_phases: row.phases ?? [],
    // J-APE design-regime phases (SSOT: LAW_APPLICABLE_PHASES). Distinct from
    // `phases` (wizard-bucket vocabulary). Empty ⇒ no design-regime declared.
    design_phases: row.design_phases ?? [],
    param_schema: {},
    // Runtime-reach (Rule #16 / GAP-1): default true so a row that predates
    // the field (or the legacy fallback endpoint) stays selectable.
    runnable: row.runnable ?? true,
    reason: row.reason ?? null,
    flight_runnable: row.flight_runnable ?? null,
    chain_child: row.chain_child ?? false,
    // Rule #16 transparency — runtime law for a planning alias (lambert→passthrough).
    runtime_backend: row.runtime_backend ?? null,
    // Rule #18 (actuator dimension) — empty ⇒ actuator-agnostic.
    applicable_actuators: row.applicable_actuators ?? [],
    allocation_configured_channels:
      row.allocation_configured_channels ?? [],
    allocation_requires_rcs_model:
      row.allocation_requires_rcs_model ?? false,
    allocation_passive: row.allocation_passive ?? false,
    allocation_unavailable_reason:
      row.allocation_unavailable_reason ?? null,
    guidance_possible_output_domains:
      row.guidance_possible_output_domains ?? [],
    guidance_output_composition: row.guidance_output_composition ?? null,
    guidance_default_output_domains: row.guidance_default_output_domains ?? [],
    guidance_default_output_composition:
      row.guidance_default_output_composition ?? null,
    guidance_reference_output_domains:
      row.guidance_reference_output_domains ?? [],
    guidance_default_reference_output_domains:
      row.guidance_default_reference_output_domains ?? [],
    guidance_reference_role: row.guidance_reference_role ?? null,
    guidance_reference_epoch: row.guidance_reference_epoch ?? null,
    guidance_preactivation_policy: row.guidance_preactivation_policy ?? null,
    guidance_reset_policy: row.guidance_reset_policy ?? null,
    guidance_required_inputs: row.guidance_required_inputs ?? [],
    normative_quantities: row.normative_quantities ?? [],
    control_guidance_input_domains: row.control_guidance_input_domains ?? [],
    control_guidance_input_priority: row.control_guidance_input_priority ?? [],
    control_default_guidance_input_domains:
      row.control_default_guidance_input_domains ?? [],
    control_guidance_compound_input_domains:
      row.control_guidance_compound_input_domains ?? [],
    control_default_guidance_compound_input_domains:
      row.control_default_guidance_compound_input_domains ?? [],
  };
}

/**
 * Hide an algorithm whose ``required_capabilities`` are not satisfied
 * by ``vehicle_caps``. Empty ``required_capabilities`` → always shown.
 */
function satisfiesCapabilities(
  entry: AlgorithmEntry,
  vehicleCaps: readonly string[],
): boolean {
  if (entry.required_capabilities.length === 0) return true;
  return entry.required_capabilities.every((c) => vehicleCaps.includes(c));
}

// ---------------------------------------------------------------------------
// GAPS §5.3 — stability-aware filtering.
//
// The decision-tree rules:
//
//   1. `staticMarginCal < 0` (statically unstable airframe):
//        → hide linear controllers that assume open-loop stability
//          (`pid-cascade`, `three-loop`). The operator MUST pick a
//          full-state controller (LQR / MPC / SMC / H∞ / adaptive)
//          otherwise the plant diverges before the integrator closes.
//
//   2. `stabilizationMode === 'spin'`:
//        → hide closed-loop terminal-homing guidance laws (PN / APN /
//          optimal-PN / pure-pursuit / lead-collision / CLOS / IGC /
//          bang-bang / sliding-mode-guidance / impact-angle). Spin
//          stabilised rockets precess at ≥ 1 Hz by design, so any
//          LOS-rate-based guidance produces zero net command over a
//          rotation period.
//
// Both filters are **hints**, not hard bans — empty filter args →
// full catalogue (legacy behaviour). When neither stability metric
// nor stabilisation mode is known (Stage 1 incomplete), every
// algorithm stays visible so the user can keep exploring.
// ---------------------------------------------------------------------------

export interface StabilityFilters {
  /** Dry-state static margin in calibers. `undefined` disables the filter. */
  staticMarginCal?: number | null;
  /** Picked stabilization mode from Page 1.7 (`aero.stabilizationMode`). */
  stabilizationMode?: "fin" | "spin" | "tvc" | "rcs" | null;
  /**
   * Rule #18 (J-R7.RULE18-STAB) — the rocket's DERIVED stability class
   * (`vehicle/rocket stability.classification`, Barrowman). When present it is
   * the AUTHORITATIVE driver of the control-compatibility filter (consistent
   * with the run endpoint's 422 guard); `staticMarginCal` is the fallback for
   * in-wizard custom rockets that have no catalog `stability` block yet.
   */
  classification?: "stable" | "marginal" | "unstable" | null;
  /**
   * J-LGB (Launcher→GNC Bridge, Rule #18 + Rule #41) — the picked launcher
   * archetype from Page 2.3 (`mission.draft.launchMode.launcher_type`, one of
   * the canonical 10: `free_body / rail / tube / soft_tube / canister_vls /
   * silo / tel / tower / aircraft_pylon / aircraft_rail`). When the archetype
   * releases the airframe NON-vertically (tube / soft_tube / aircraft_pylon /
   * aircraft_rail), a boost-phase guidance law that assumes a free vertical
   * launch (`pitch-program` / `gravity-turn`) is physically misapplied — the
   * launcher already controls the initial attitude, so a free gravity-turn
   * program fights the release condition. `undefined`/`null` ⇒ filter disabled
   * (legacy behaviour — no archetype picked yet). Mirrors the run-side
   * `_warnings.collect_launcher_guidance_warnings` (Rule #14 / Rule #84 SSOT).
   */
  launcherArchetype?: string | null;
}

/** Controllers that assume open-loop-stable plant (hidden when SM < 0). */
const CONTROLLERS_REQUIRING_STABLE_PLANT = new Set<string>([
  "pid-cascade",
  "three-loop",
]);

/**
 * Rule #18 baseline (per-law, since the .deps.yaml declaration is per-file):
 * the catastrophic direction — a controller too weak for the airframe's
 * stability class. `pid-cascade` is a cascade of SISO loops; `three-loop` has
 * limited gain margin; `passthrough` (J-NCS.A1, 2026-06-05) emits zero moment
 * and relies entirely on passive aerodynamic stability. The over-engineered
 * direction (LQR on a stable airframe) is NOT filtered — it works, it is just
 * heavier (Rule #18 over-engineering is a soft note, and R7.34 sandbox keeps
 * it pickable).
 *
 * J-RULE18-SEVERITY (2026-08-01) — each class carries a `severity`, and ONLY
 * `error` hides an entry. The two classes are not the same physical claim:
 *
 *   - `unstable` ⇒ static margin < 0 ⇒ C_mα > 0 ⇒ the open-loop attitude pole
 *     is in the RIGHT half-plane and the airframe diverges unaided. Hard
 *     incompatibility ⇒ `error` ⇒ hidden from the picker, 422 under strict.
 *   - `marginal` ⇒ static margin ∈ [0, 1) caliber ⇒ C_mα ≤ 0 ⇒ the pole is in
 *     the LEFT half-plane; the restoring moment exists, it is just under the
 *     1-caliber UNGUIDED model-rocketry rule of thumb. A guided airframe is
 *     deliberately flown at low margin for agility, so this is advisory
 *     (`warn`) — the controller stays PICKABLE and the run is never blocked.
 *     Hiding it here would also desync the picker from the endpoint, which
 *     now only 422s on `error` (Rule #14 parity).
 *
 * Python sibling: `_warnings._CONTROL_INCOMPATIBLE_BY_CLASS` (same structural
 * shape — Rule #14 parity).
 */
const CONTROL_INCOMPATIBLE_BY_CLASS: Record<
  "marginal" | "unstable",
  { severity: "warn" | "error"; controllers: Set<string> }
> = {
  marginal: {
    severity: "warn",
    controllers: new Set<string>(["pid-cascade", "passthrough"]),
  },
  unstable: {
    severity: "error",
    controllers: new Set<string>(["pid-cascade", "three-loop", "passthrough"]),
  },
};

/** Terminal-homing guidance laws hidden under spin stabilisation. */
const GUIDANCE_INCOMPATIBLE_WITH_SPIN = new Set<string>([
  "pn",
  "apn",
  "optimal-pn",
  "pure-pursuit",
  "lead-collision",
  "clos",
  "igc",
  "bang-bang",
  "sliding-mode-guidance",
  "impact-angle",
]);

// ---------------------------------------------------------------------------
// J-LGB (Launcher→GNC Bridge, Rule #18 + Rule #41) — launcher-archetype ↔
// guidance compatibility.
//
// Boost-phase guidance laws that assume a FREE VERTICAL launch
// (`pitch-program`, `gravity-turn`) are physically misapplied when the
// launcher releases the airframe non-vertically: the launcher/carrier
// already controls the initial attitude, so a free gravity-turn program
// fights the release condition instead of flying it.
//
// This is a SOFT WARNING (not a hard removal — Rule #18 hints + R7.34
// sandbox keep the option pickable; the run still proceeds). It mirrors
// the run-side `_warnings.collect_launcher_guidance_warnings`
// (Rule #14 / Rule #84 SSOT). The QUANTITATIVE archetype → reference-
// trajectory effect (how much a 30°-rail launch shifts the optimal boost
// pitch program) is DEFERRED — it needs aerospace-validated physics, not a
// fabricated effect model (Rule #36 — no made-up numbers; the J-LGB plan's
// own risk table forbids shipping an unvalidated effect model).
//
// Archetypes that release NON-vertically (carrier/launcher-controlled
// attitude): aircraft_pylon + aircraft_rail (air-launched, carrier sets
// attitude) and soft_tube (Javelin/Spike soft-eject + free-fall before
// ignition — the airframe tumbles to its ballistic attitude, not a
// commanded vertical climb).
// ---------------------------------------------------------------------------
const LAUNCHER_NON_VERTICAL_RELEASE = new Set<string>([
  "aircraft_pylon",
  "aircraft_rail",
  "soft_tube",
]);

/** Boost-phase guidance laws that assume a free vertical climb. */
const GUIDANCE_REQUIRES_VERTICAL_LAUNCH = new Set<string>([
  "pitch-program",
  "gravity-turn",
]);

// ---------------------------------------------------------------------------
// J-APE (Per-Phase Law Applicability Enforcement, Rule #18) — TS mirror of the
// Python SSOT in `_warnings.py` (`_FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE`,
// `_seg_field`, `_segment_entry_phase`, `collect_misapplied_guidance_warnings`).
//
// The mapping is one-way: this code reflects the server's phase-resolution
// logic so the UI can grey-out laws the server will warn about, with the same
// rule semantics. Rule #14 (cross-language parity) + Rule #23 (single source
// of truth — the Python file owns the semantics; this file mirrors them).
//
// Phase vocabulary:
//   - "flight phase category" (from `flight_phase.generated.ts`):
//     {preflight, boost, coast, apogee, terminal, safe}
//   - "law phase" (the registry's `applicable_phases` vocabulary):
//     {boost, midcourse, terminal}
//   - coast/apogee collapse into midcourse (the server does the same).
// ---------------------------------------------------------------------------

/**
 * Mirror of Python `_FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE`.
 * Maps a `FlightPhaseCategory` to the law-applicability vocabulary used by
 * `AlgorithmEntry.applicable_phases`. coast + apogee collapse to `midcourse`.
 */
export const FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE: Readonly<
  Record<FlightPhaseCategory, LawPhase>
> = {
  preflight: "boost",
  boost: "boost",
  coast: "midcourse",
  apogee: "midcourse",
  terminal: "terminal",
  safe: "terminal",
};

/**
 * The 3-value vocabulary used by `applicable_phases` on the algorithm registry.
 * Keep in sync with `gnc_factories.LAW_APPLICABLE_PHASES` value set.
 */
export type LawPhase = "boost" | "midcourse" | "terminal";

/**
 * Mirror of Python `_seg_field(seg, *names)` — safely read a field from a
 * `GuidancePhase`-shaped object by trying each candidate name in order
 * (handles both snake_case wire fields and camelCase local fields). Returns
 * `undefined` if no candidate matches.
 *
 * We keep the multi-name behaviour for parity with the Python helper, even
 * though the TS side is fully camelCase — the wire shape from a fresh fetch
 * (snake_case) and the in-store draft (camelCase) can both pass through here.
 */
function segField<T = unknown>(
  seg: Record<string, unknown> | null | undefined,
  ...names: string[]
): T | undefined {
  if (!seg) return undefined;
  for (const n of names) {
    if (n in seg && seg[n] !== undefined && seg[n] !== null) {
      return seg[n] as T;
    }
  }
  return undefined;
}

/**
 * Resolve the flight-phase category a guidance segment *enters* in — an EXACT
 * mirror of Python `_warnings._segment_entry_phase`. Returns `null` when the
 * entry phase is runtime-dependent, so the UI MUST NOT pre-judge the segment
 * (Rule #36 mirror / Rule #14 parity).
 *
 * KEY INVARIANT (the aerospace-honest resolution — this is what makes the two
 * languages agree): a segment's OWN guard is its EXIT condition (when to advance
 * to the NEXT segment), NOT the phase it runs in. So a segment's ENTRY phase is
 * resolved from the PRECEDING segment's exit guard, never from its own:
 *   1. First segment (index 0) ⇒ ALWAYS `boost` — a guidance program starts at
 *      launch, regardless of segment 0's own (exit) guard.
 *   2. Preceding guard `flight_phase_reached` with a numeric `guardValue` ⇒ the
 *      static category of that flight-phase id.
 *   3. Any other preceding guard (time / altitude / velocity / burnout /
 *      manual / immediate) ⇒ runtime-dependent ⇒ `null` (NOT asserted). No
 *      recursion / no `boost` inheritance — mirrors the server, which only ever
 *      inspects the immediately-preceding segment.
 *
 * The pre-fix TS logic read each segment's OWN guard and, failing that, walked
 * back to segment 0's `preflight`→`boost` — so EVERY unanchored segment was
 * mis-judged as running in `boost`, flagging valid coast/terminal programs the
 * server never warns about. That divergence is what this rewrite closes.
 *
 * @param segments full guidance program (camelCase OR snake_case accepted)
 * @param index    index of the segment whose entry phase is being resolved
 */
export function segmentEntryPhaseCategory(
  segments: ReadonlyArray<Record<string, unknown>>,
  index: number,
): FlightPhaseCategory | null {
  if (index < 0 || index >= segments.length) return null;

  // (1) A guidance program starts at launch ⇒ the first segment enters boost.
  if (index === 0) return "boost";

  // (2)/(3) The entry phase is the PRECEDING segment's exit guard. Only a
  //         static `flight_phase_reached` guard is assertable; everything else
  //         is runtime-dependent ⇒ null (Rule #36 — no fabricated certainty).
  const prev = segments[index - 1];
  if (!prev) return null;
  const guard = segField<string>(prev, "guard", "guard_kind", "guardKind");
  if (guard !== "flight_phase_reached") return null;
  const target = segField<number>(prev, "guardValue", "guard_value");
  if (typeof target !== "number" || !Number.isFinite(target)) return null;
  return flightPhaseCategory(target);
}

/**
 * Resolve the *law phase* (boost/midcourse/terminal) for a segment's entry,
 * collapsing the 6-category flight-phase vocabulary to the 3-value law
 * vocabulary. Mirrors the Python collapse inside `_segment_entry_phase` +
 * `collect_misapplied_guidance_warnings`.
 *
 * Returns `null` when the segment's entry phase is runtime-dependent — callers
 * MUST treat this as "no pre-judgement" (Rule #36).
 */
export function segmentEntryLawPhase(
  segments: ReadonlyArray<Record<string, unknown>>,
  index: number,
): LawPhase | null {
  const cat = segmentEntryPhaseCategory(segments, index);
  if (cat === null) return null;
  return FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE[cat];
}

/**
 * A single misapplied-guidance finding, mirroring the `RunWarning` the server
 * emits for `rule-jape-misapplied-guidance`. The UI uses the same shape so the
 * grey-out text + per-segment reason match the run-time advisory byte-for-byte
 * (Rule #14 parity, Rule #36 honest about runtime-dependent segments).
 */
export interface MisappliedGuidanceFinding {
  segmentIndex: number;
  lawId: string;
  /** The resolved law-phase (boost/midcourse/terminal) for this segment's entry,
   *  or `null` when the segment's entry is runtime-dependent (Rule #36). */
  resolvedPhase: LawPhase | null;
  /** The law's declared applicable phases from the registry
   *  (`AlgorithmEntry.applicablePhases`). Empty ⇒ phase-agnostic law. */
  applicablePhases: readonly LawPhase[];
  /** True when the operator ticked `forcePhaseOverride` on this segment — the
   *  finding is downgraded from `error` to `warn` (acknowledged advisory). */
  forceOverride: boolean;
  /** Severity as the server would emit it: `error` (strict→422, sandbox→proceed),
   *  `warn` (acknowledged override, proceeds under strict too). */
  severity: "error" | "warn";
  /** Inline reason text suitable for the per-segment UI badge. */
  message: string;
}

/**
 * Pure mirror of Python `_warnings.collect_misapplied_guidance_warnings`. Walks
 * a guidance program segment-by-segment, resolves each segment's entry phase
 * (via `segmentEntryLawPhase`), and emits a finding for each segment whose law
 * is run outside its declared `applicable_phases`.
 *
 * Behaviour parity with the server:
 *   - Empty / undefined program ⇒ `[]`.
 *   - Law absent from `lawApplicablePhases` (unknown law) ⇒ skipped (picker is
 *     the gate for "real law"; UI mirror passes through, same as the server).
 *   - `resolvedPhase === null` (runtime-dependent segment entry) ⇒ skipped
 *     (Rule #36 — no fabricated certainty, no false positives).
 *   - `resolvedPhase ∈ applicablePhases` ⇒ skipped (no warning).
 *   - `forcePhaseOverride === true` ⇒ `severity='warn'` (acknowledged advisory).
 *   - Otherwise ⇒ `severity='error'` (sandbox proceeds, strict → 422).
 *
 * @param segments            full guidance program (camelCase OR snake_case)
 * @param lawApplicablePhases map from `lawId` → declared applicable phases
 *   (the registry's per-law `applicablePhases`, keyed by `lawId`). This is the
 *   UI-side mirror of `gnc_factories.LAW_APPLICABLE_PHASES`; the caller builds
 *   it once from the algorithm registry.
 */
export function collectMisappliedGuidancePhaseWarnings(
  segments: ReadonlyArray<Record<string, unknown>> | null | undefined,
  lawApplicablePhases: Readonly<Record<string, readonly LawPhase[]>>,
): MisappliedGuidanceFinding[] {
  if (!segments || segments.length === 0) return [];
  const findings: MisappliedGuidanceFinding[] = [];

  segments.forEach((seg, i) => {
    const lawId = segField<string>(seg, "lawId", "law_id");
    if (typeof lawId !== "string" || lawId.length === 0) return;

    const applicable = lawApplicablePhases[lawId];
    // Unknown law (absent from the map) OR no design-regime declared (empty —
    // e.g. the `lambert` planning alias) ⇒ pass through, no pre-judgement. This
    // mirrors the server's `LAW_APPLICABLE_PHASES.get(law_id) is None` skip:
    // every REAL design-regime entry has ≥1 phase, so empty reliably means
    // "not in the design registry" (Rule #36 — no fabricated certainty).
    if (!applicable || applicable.length === 0) return;

    const resolved = segmentEntryLawPhase(segments, i);
    if (resolved === null) return; // runtime-dependent entry — not assertable
    if (applicable.includes(resolved)) return; // applicable — no warning

    const forceOverride = Boolean(
      segField<boolean>(seg, "forcePhaseOverride", "force_phase_override"),
    );
    const sorted = [...applicable].sort().join(" / ");
    const tail = forceOverride
      ? " Operator override acknowledged."
      : " Move the segment, pick an applicable law, or tick the per-segment " +
        "Override if intended. The run proceeds (sandbox); strict_physics_check " +
        "rejects this combo.";
    findings.push({
      segmentIndex: i,
      lawId,
      resolvedPhase: resolved,
      applicablePhases: applicable,
      forceOverride,
      severity: forceOverride ? "warn" : "error",
      message:
        `'${lawId}' is designed for ${sorted} only; segment ${i} runs in ` +
        `phase='${resolved}'.` +
        tail,
    });
  });

  return findings;
}

/**
 * Pure helper for the per-segment phase-applicability reason text. The SSOT
 * for which law is applicable to which phase is the SERVER
 * (`gnc_factories.LAW_APPLICABLE_PHASES` → surfaced per-algorithm as
 * `applicable_phases` from the MDB endpoint), so this helper takes the
 * algorithm's `applicablePhases` (from the registry) + the segment's resolved
 * phase and returns a reason string when the law is misapplied, mirroring the
 * run-side `_warnings.collect_misapplied_guidance_warnings`.
 *
 * Phase vocabulary: the registry's `{boost, midcourse, terminal}` — the
 * caller maps a coarse flight-phase category to this vocabulary before calling
 * (coast/apogee → midcourse), the same collapse the server does.
 */
export function phaseApplicabilityReason(
  lawId: string,
  resolvedPhase: string | null,
  applicablePhases: readonly string[],
): string | null {
  // No declared applicability (phase-agnostic law) or no resolved phase
  // (runtime-dependent segment entry) ⇒ no pre-judgement (Rule #36).
  if (applicablePhases.length === 0) return null;
  if (!resolvedPhase) return null;
  if (applicablePhases.includes(resolvedPhase)) return null;
  return (
    `'${lawId}' is designed for ${[...applicablePhases].sort().join(" / ")} ` +
    `only — this segment runs in '${resolvedPhase}'. Running a law outside ` +
    `its design phase violates its assumptions. Move the segment, pick an ` +
    `applicable law, or tick Override if you intend this on purpose. The run ` +
    `still proceeds (sandbox); strict_physics_check rejects it.`
  );
}

/**
 * Pure filter — returns a new array with disallowed algorithms
 * removed. Callers can apply after the capability filter.
 */
export function filterByStability(
  kind: AlgorithmKind,
  entries: AlgorithmEntry[],
  filters: StabilityFilters,
): AlgorithmEntry[] {
  const { staticMarginCal, stabilizationMode, classification } = filters;
  return entries.filter((e) => {
    if (kind === "control") {
      // Rule #18: prefer the DERIVED classification (authoritative, matches the
      // endpoint guard); fall back to the WASM static margin sign for custom
      // in-wizard rockets with no catalog stability block.
      //
      // J-RULE18-SEVERITY (2026-08-01) — only an `error`-severity class hides
      // an entry, so both branches now agree on the SAME physical predicate:
      // a right-half-plane (negative static margin) airframe. A `marginal`
      // airframe keeps every controller pickable and merely warns at run time.
      if (classification === "marginal" || classification === "unstable") {
        const rule = CONTROL_INCOMPATIBLE_BY_CLASS[classification];
        if (rule.severity === "error" && rule.controllers.has(e.id))
          return false;
      } else if (
        classification == null &&
        staticMarginCal != null &&
        Number.isFinite(staticMarginCal) &&
        staticMarginCal < 0 &&
        CONTROLLERS_REQUIRING_STABLE_PLANT.has(e.id)
      ) {
        return false;
      }
    }
    if (
      kind === "guidance" &&
      stabilizationMode === "spin" &&
      GUIDANCE_INCOMPATIBLE_WITH_SPIN.has(e.id)
    ) {
      return false;
    }
    return true;
  });
}

// ---------------------------------------------------------------------------
// Pure async loader — exported for unit tests so we can exercise the MDB /
// fallback paths without spinning up a Vue component context.
// ---------------------------------------------------------------------------
export interface FetchAlgorithmsResult {
  entries: AlgorithmEntry[];
  /** Non-null if both the MDB endpoint AND the legacy fallback failed. */
  error: string | null;
}

/**
 * Fetch the RAW algorithm catalog for ``kind`` (MDB primary, legacy fallback)
 * with NO capability / stability / board filtering. The list depends only on
 * ``kind``; the three filters are pure + synchronous (``applyAlgorithmFilters``)
 * so the composable can apply them in a reactive computed — a late input change
 * (board picked in Stage 8.1, or a vehicle edit) re-derives the visible list
 * without re-fetching (M1). Exported for the pure-helper unit tests.
 */
export async function fetchRawAlgorithms(
  kind: AlgorithmKind,
): Promise<FetchAlgorithmsResult> {
  let entries: AlgorithmEntry[] = [];
  let error: string | null = null;
  try {
    // Primary: MDB-backed endpoint (35 algos, canonical per R3.15.6).
    const res = await fetch(`/api/gnc/backends/${kind}`);
    if (!res.ok) throw new Error(`MDB endpoint HTTP ${res.status}`);
    const rows = (await res.json()) as Array<{
      value: string;
      label: string;
      availability?: string;
      phases?: string[];
      design_phases?: string[];
      required_capabilities?: string[];
      runnable?: boolean;
      reason?: string | null;
      flight_runnable?: boolean | null;
      chain_child?: boolean;
      runtime_backend?: string | null;
      applicable_actuators?: string[];
      guidance_possible_output_domains?: AlgorithmEntry["guidance_possible_output_domains"];
      guidance_output_composition?: AlgorithmEntry["guidance_output_composition"];
      guidance_default_output_domains?: AlgorithmEntry["guidance_default_output_domains"];
      guidance_default_output_composition?: AlgorithmEntry["guidance_default_output_composition"];
      guidance_reference_output_domains?: AlgorithmEntry["guidance_reference_output_domains"];
      guidance_default_reference_output_domains?: AlgorithmEntry["guidance_default_reference_output_domains"];
      guidance_reference_role?: AlgorithmEntry["guidance_reference_role"];
      guidance_reference_epoch?: AlgorithmEntry["guidance_reference_epoch"];
      guidance_preactivation_policy?: AlgorithmEntry["guidance_preactivation_policy"];
      guidance_reset_policy?: AlgorithmEntry["guidance_reset_policy"];
      guidance_required_inputs?: AlgorithmEntry["guidance_required_inputs"];
      normative_quantities?: string[];
      control_guidance_input_domains?: AlgorithmEntry["control_guidance_input_domains"];
      control_guidance_input_priority?: AlgorithmEntry["control_guidance_input_priority"];
      control_default_guidance_input_domains?: AlgorithmEntry["control_default_guidance_input_domains"];
      control_guidance_compound_input_domains?: AlgorithmEntry["control_guidance_compound_input_domains"];
      control_default_guidance_compound_input_domains?: AlgorithmEntry["control_default_guidance_compound_input_domains"];
    }>;
    entries = rows.map(mdbRowToEntry);
  } catch (mdbErr) {
    // Fallback: legacy registry endpoint (smaller subset). Capability filtering
    // is applied client-side (below), so the raw fetch does not pass it through.
    try {
      entries = await listAlgorithms(kind);
    } catch (legacyErr) {
      const msg =
        legacyErr instanceof Error ? legacyErr.message : String(legacyErr);
      const mdbMsg = mdbErr instanceof Error ? mdbErr.message : String(mdbErr);
      error = `${msg} (MDB ${mdbMsg})`;
      entries = [];
    }
  }
  return { entries, error };
}

/**
 * Apply the capability + stability + board filters to a fetched catalog. Pure +
 * synchronous so the one-shot ``fetchAlgorithms`` (tests) and the reactive
 * composable share ONE implementation (Rule #23 — the two cannot drift).
 */
function applyAlgorithmFilters(
  kind: AlgorithmKind,
  entries: AlgorithmEntry[],
  capabilities: readonly string[] | undefined,
  stabilityFilters: StabilityFilters | undefined,
  boardId: string | null | undefined,
): AlgorithmEntry[] {
  let out = entries;
  // J-R3.2.6.4 — Capability filter (client-side). The MDB endpoint doesn't
  // honour a capabilities query param today.
  if (capabilities && capabilities.length > 0) {
    out = out.filter((e) => satisfiesCapabilities(e, capabilities));
  }
  // GAPS §5.3 — Stability filter (after capabilities so the decision-tree rules
  // never resurrect entries the vehicle can't physically support).
  if (stabilityFilters) {
    out = filterByStability(kind, out, stabilityFilters);
  }
  // R7.4.3 — board-profile (Rule #8): mark an algorithm the chosen board cannot
  // run as `unavailable` so the picker greys it out.
  if (boardId) {
    out = out.map((e) =>
      isAlgorithmCompatible(e.id, boardId)
        ? e
        : {
            ...e,
            availability: "unavailable" as AlgorithmEntry["availability"],
          },
    );
  }
  return out;
}

/**
 * One-shot fetch + filter. Retained for the pure-helper unit tests
 * (``useAlgorithmRegistry.spec.ts``); the composable uses
 * ``fetchRawAlgorithms`` + a reactive computed instead (M1).
 */
export async function fetchAlgorithms(
  kind: AlgorithmKind,
  capabilities?: readonly string[],
  stabilityFilters?: StabilityFilters,
  boardId?: string | null,
): Promise<FetchAlgorithmsResult> {
  const { entries, error } = await fetchRawAlgorithms(kind);
  return {
    entries: applyAlgorithmFilters(
      kind,
      entries,
      capabilities,
      stabilityFilters,
      boardId,
    ),
    error,
  };
}

export function useAlgorithmRegistry(
  kind: AlgorithmKind,
  capabilities?: MaybeRefOrGetter<readonly string[] | undefined>,
  stabilityFilters?: MaybeRefOrGetter<StabilityFilters | undefined>,
  boardId?: MaybeRefOrGetter<string | null | undefined>,
  // Rule #18 (actuator dimension) — the CHOSEN allocator backend (Stage 3.5,
  // picked AFTER guidance). A reactive getter (`() => gnc.draft.allocation?.
  // backend`) so the warning re-derives when the operator goes back and changes
  // it. undefined/null ⇒ no allocator chosen yet ⇒ no pre-judgement.
  allocationBackend?: MaybeRefOrGetter<string | null | undefined>,
): UseAlgorithmRegistryReturn {
  const rawAlgorithms = ref<AlgorithmEntry[]>([]);
  const loading = ref(true);
  const error = ref<string | null>(null);

  onMounted(async () => {
    // Fetch the raw catalog ONCE — it depends only on `kind`. The filters are
    // applied reactively below (M1): a board picked later (Stage 8.1, AFTER this
    // stage) or an upstream vehicle edit (Stage 1 stabilization — R7.34 sandbox
    // lets it change anytime) now updates the visible list WITHOUT a remount,
    // instead of being frozen at the snapshot captured on first mount.
    const result = await fetchRawAlgorithms(kind);
    rawAlgorithms.value = result.entries;
    error.value = result.error;
    loading.value = false;
  });

  // Reactive filtered view. `toValue` accepts a plain value, a ref, OR a getter
  // (e.g. `() => burn.draft.target`), so the list re-derives whenever a reactive
  // source changes; a plain snapshot still works (the pre-M1 behaviour).
  const algorithms = computed<AlgorithmEntry[]>(() =>
    applyAlgorithmFilters(
      kind,
      rawAlgorithms.value,
      toValue(capabilities),
      toValue(stabilityFilters),
      toValue(boardId),
    ),
  );

  function forPhase(phase: string): AlgorithmEntry[] {
    return algorithms.value.filter(
      (a) =>
        a.applicable_phases.length === 0 || a.applicable_phases.includes(phase),
    );
  }

  function isSelectable(entry: AlgorithmEntry): boolean {
    return (
      entry.runnable !== false &&
      (entry.availability === "available" ||
        entry.availability === "beta" ||
        entry.availability === "experimental")
    );
  }

  function availabilitySuffix(entry: AlgorithmEntry): string {
    if (entry.availability === "beta") return " (β)";
    if (entry.availability === "experimental") return " (exp)";
    if (entry.availability === "deprecated") return " (deprecated)";
    return "";
  }

  function boardIncompatibilityReason(entryId: string): string | null {
    const board = toValue(boardId);
    if (!board) return null;
    return getIncompatibilityReason(entryId, board);
  }

  function actuatorIncompatibilityReason(entryId: string): string | null {
    const alloc = toValue(allocationBackend);
    // No allocator chosen yet ⇒ no pre-judgement (mirrors boardIncompatibility:
    // null board ⇒ null). The static per-section note still guides the operator.
    if (!alloc) return null;
    const entry = rawAlgorithms.value.find((e) => e.id === entryId);
    const required = entry?.applicable_actuators ?? [];
    // Actuator-agnostic law (the common case) or the chosen allocator satisfies
    // the requirement ⇒ compatible, no warning.
    if (required.length === 0 || required.includes(alloc)) return null;
    const opts = required.join(" / ");
    return (
      `Needs a ${opts} allocator (discrete reaction-control thrusters); the ` +
      `chosen allocator '${alloc}' can't realize its on/off commands as ` +
      `intended. Pick ${opts} on Page 3.5, or a continuous guidance law. ` +
      `The run still proceeds (sandbox); strict_physics_check rejects it.`
    );
  }

  // J-LGB — guidance↔launcher-archetype soft warning. Reads the archetype from
  // the `stabilityFilters.launcherArchetype` slot (Page 2.3 launch_mode) so the
  // caller threads ONE reactive filters getter rather than a 6th positional
  // arg (Rule #23 — fewer call-site shapes to keep in sync). Mirrors the
  // run-side `_warnings.collect_launcher_guidance_warnings`.
  function launcherIncompatibilityReason(entryId: string): string | null {
    const archetype = toValue(stabilityFilters)?.launcherArchetype;
    if (!archetype) return null;
    if (!LAUNCHER_NON_VERTICAL_RELEASE.has(archetype)) return null;
    if (!GUIDANCE_REQUIRES_VERTICAL_LAUNCH.has(entryId)) return null;
    return (
      `'${entryId}' assumes a free vertical launch (gravity-turn pitch ` +
      `program), but the '${archetype}' launcher releases the airframe ` +
      `non-vertically — the launcher/carrier already sets the initial ` +
      `attitude, so a free pitch program fights the release condition. ` +
      `Prefer a terminal-homing or waypoint law, or set the launch ` +
      `attitude on Page 2.3. The run still proceeds (sandbox).`
    );
  }

  return {
    algorithms,
    loading,
    error,
    forPhase,
    isSelectable,
    availabilitySuffix,
    boardIncompatibilityReason,
    actuatorIncompatibilityReason,
    launcherIncompatibilityReason,
  };
}
