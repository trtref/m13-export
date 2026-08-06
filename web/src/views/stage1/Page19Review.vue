<script setup lang="ts">
/**
 * Stage 1.9 — Review & sign (DESIGN_VISION §3.1).
 *
 * Full read-out of the draft, generated YAML preview, and the ApprovalGate
 * that closes the stage. Signing here:
 *   1. Captures the artifact's hash (via ApprovalGate)
 *   2. Pins every upstream's hash in `useDependenciesStore`
 *   3. Auto-navigates to Stage 2 (Mission)
 */
import { computed, inject, onMounted, ref, watch, watchEffect } from "vue";
import {
  Copy,
  Check,
  Download,
  AlertTriangle,
  Loader2,
  CheckCircle2,
  XCircle,
  ShieldCheck,
  Target,
} from "lucide-vue-next";
import WizardPageHeader from "@/components/wizard/WizardPageHeader.vue";
import { t } from "@/i18n/useI18n";
import ApprovalGate from "@/components/ApprovalGate.vue";
import {
  validateVehicleSignOff,
  validateVehicleControlAuthority,
} from "@/lib/workflowGateValidator";
import EstimateBadge from "@/components/composer/EstimateBadge.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import {
  verifyVehicleProvenance,
  type ProvenanceVerification,
} from "@/api/vehicles";
import { vehicleDraftToYaml } from "@/lib/vehicle-yaml";
import type { ServerSignResult } from "@/lib/signResult";
import { validateTemplate } from "@/api/templateValidator";
import type { TemplateValidationReport } from "@/api/templateValidator";
import { buildTemplateInput } from "@/composers/buildTemplateInput";
import {
  useDesignFeedback,
  designFeedbackKey,
} from "@/lib/wasm/useDesignFeedback";
import { vehicleDraftToDesignSpec } from "@/composers/draftToDesignSpec";
import { staticStabilityAuthorityKey } from "@/composers/staticStabilityAuthority";
import {
  classifyStaticMarginBand,
  formatStaticMarginCal,
  resolveStaticMarginPending,
  worstCaseLoadingIsFull,
  type SmPendingReason,
  type StaticMarginBand,
} from "@/composers/staticMarginState";
import {
  buildVehicleReadinessChecklist,
  summarizeReadiness,
  type ReadinessRow,
} from "@/composers/vehicleReadiness";
import { DATA_ONLY_DESIGN_LAUNCH_ANGLE_DEG } from "@/composers/familyDesignProfile";
import {
  evaluateCouplingsSync,
  warmUpCouplingRules,
} from "@/composers/couplingRules";
import {
  evaluateControlAuthorityForDraftSync,
  warmUpControlAuthority,
} from "@/composers/controlAuthority";
import {
  evaluateQEnvelopeSync,
  qClassDescription,
  qClassLabel,
  qVerdictLabel,
  warmUpQEnvelope,
  QEnvelopeVerdict,
  StructuralClass,
  STRUCTURAL_CLASSES,
} from "@/composers/qEnvelope";
import type { AerodynamicsSpec } from "@/types/vehicle";
import { WIZARD_PAGE_BY_SLUG } from "@/types/vehicle";
import { useGncStore } from "@/stores/useGncStore";
import { useStructuralClassPreference } from "@/composables/useStructuralClassPreference";
import CompletionMeter from "@/components/wizard/CompletionMeter.vue";
import { ref as _ref } from "vue";
import { stableStringify } from "@/lib/hash";

const vehicle = useVehicleStore();
const deps = useDependenciesStore();
const gnc = useGncStore();
const scenarioStore = useScenarioStore();

onMounted(() => {
  void vehicle.rehydrateCatalogPropulsion();
});

watchEffect(() => {
  const vehicleArtifact = deps.get("vehicle");
  if (vehicleArtifact.status === "approved" && vehicle.signedAt === null) {
    deps.invalidateArtifact(
      "vehicle",
      "vehicle approval revoked: backend record is not signed",
    );
  }
});

// Finding #3 (Rule #13 + #15) — pass provenance so the preview + the
// downloaded file both declare they are a human-readable projection of the
// draft, NOT the signed bytes (the sealed truth is the server-canonical
// record + its hash). `signedHash` is null until the gate seals the record.
const yamlText = computed(() =>
  vehicleDraftToYaml(vehicle.draft, {
    artifact: "vehicle",
    signedHash: vehicle.signedHash,
    signedAt: vehicle.signedAt,
  }),
);

/**
 * ApprovalGate ``serverSign`` hook — see ``useVehicleStore``
 * ``signDraftServer``. Drains the pending PATCH, freezes the record on
 * the backend, then returns the canonical ``signedHash`` so the audit
 * chain pins the server bytes (not the in-browser stableStringify).
 *
 * On failure it returns ``{ ok: false, reason }`` carrying the precise
 * cause the backend gave — ``signDraftServer`` parks it in
 * ``vehicle.lastError`` ("vehicle draft is incomplete — missing:
 * stages[1].propulsion", "already signed", or a network message). The
 * gate renders that verbatim, so an incomplete draft no longer masquerades
 * as a connectivity failure (Rule #13 + Rule #15).
 */
// J-R7.RULE82.WIDER-SWEEP — operator's explicit acknowledgement for
// a partial vehicle sign (ratio < 1.0). Forwarded to `signDraftServer`
// → `signVehicle` → `POST /vehicles/{id}/sign` wire body.
const acknowledgePartial = _ref(false);

function vehicleLabelFor(slug: string): string {
  const meta = WIZARD_PAGE_BY_SLUG[slug];
  return meta ? `${meta.number} ${meta.title}` : slug;
}

async function signVehicleOnServer(summary: string): Promise<ServerSignResult> {
  const record = await vehicle.signDraftServer(
    summary,
    acknowledgePartial.value,
  );
  if (record?.signedHash) {
    // J-CAT-FORK-SOLE-GATE — only an explicit fork detaches the workspace from
    // a locked catalog reference. Signing a non-forked (catalog-reference)
    // vehicle must NOT rebind/unlock the chain (user rule: no fork ⇒ locked).
    if (vehicle.isForkWorkspace) {
      scenarioStore.bindCurrentScenarioToSignedVehicle(record.id);
    }
    return { ok: true, hash: record.signedHash };
  }
  return {
    ok: false,
    reason: vehicle.lastError ?? t("reviewBody.sealFailed"),
  };
}

// ── Completeness checks ──────────────────────────────────────────────────────
//
// F5 — the checklist logic now lives in the pure, store-free
// `buildVehicleReadinessChecklist` helper so the per-stage multi-stage rows
// (the J-R7.11.0 "lit the checkmark on an empty sustainer" bug surface) are
// unit-tested without mounting the page, and the BLOCKING subset that mirrors
// the backend sign gate (`vehicles.py::_check_completeness`, Rule #3) is
// documented in one place. `readiness` drives the two warning banners only
// — the ApprovalGate is never disabled on it (server-side
// `_check_completeness` is the real gate). See `composers/vehicleReadiness.ts`.
//
// @req SR-DSN-MULTISTAGE-WIRE-002
const checklist = computed(() =>
  buildVehicleReadinessChecklist(vehicle.draft, vehicle.hasAuthoredStages),
);

// F2 closure (Rule #15 + #16) — split the missing rows into the BLOCKING
// subset (mirrors `vehicles.py::_check_completeness` → a hard 400 on sign)
// and any explicitly ADVISORY rows future review surfaces may add. Vehicle
// propulsion, mass, aero, TPS, and canard geometry are all blocking: a signed
// executable vehicle cannot silently inherit unreviewed defaults. The banner
// used to call missing physical authority optional while a different gate
// rejected it; the `blocking` flag now mirrors the backend contract.
const readiness = computed(() => summarizeReadiness(checklist.value));

function readinessLabel(row: ReadinessRow): string {
  return row.labelKey ? t(row.labelKey, row.labelParams) : row.label;
}

function readinessList(rows: ReadinessRow[]): string {
  return rows.map(readinessLabel).join(" · ");
}

// ── Static Margin (GAPS §2.1–2.3) ────────────────────────────────────────────
// One resolved CP/CG authority: catalog aerodynamic slopes for an unmodified
// library clone, live WASM Barrowman for a custom/modified draft. Traffic light:
//   SM < 0.0 cal  → unstable (🔴) — CP is ahead of CG
//   0.0 ≤ SM < 1.0 → marginal (🟡) — positive, weak restoring margin
//   1.0 ≤ SM ≤ 2.5 → ok (🟢)        — nominal stability
//   2.5 < SM ≤ 4.0 → stable but heavy (🟡) — sluggish, large trim authority
//   SM > 4.0      → over-stable (🟠) — wastes control authority, weather-cock
// F3 closure (Rule #23 / #20 / #31) — consume the wizard layout's SINGLE
// `useDesignFeedback` instance instead of spawning a second one. The layout
// (`VehicleWizardLayout`) owns the instance + its update lifecycle: it
// re-runs `feedback.update(...)` on every draft / aero change
// (`immediate: true`) and feeds the 3D CP/CG markers + the constraint badge
// overlay. This page just READS `staticMarginFull` / `staticMarginDry` /
// `ballistic`. Pre-fix two instances each raced their own async WASM load
// and recomputed the same Barrowman / ballistic numbers, which let this
// page's stability card sit at "Awaiting frame + mass inputs" while the
// overlay already had values — one screen, two answers.
const injectedFeedback = inject(designFeedbackKey, null);
const injectedStabilityAuthority = inject(staticStabilityAuthorityKey, null);
const feedback = injectedFeedback ?? useDesignFeedback();

// Fallback driver: ONLY when the page is mounted without the wizard layout
// (e.g. an isolated unit test). Under the live wizard `injectedFeedback` is
// non-null and the layout's watcher is the sole update driver, so there is
// exactly one computation per draft and the surfaces cannot desync. It
// uses the same family-agnostic design-feedback fallback as the layout:
// Page 1.0 class labels must not alter these design figures.
if (!injectedFeedback) {
  watchEffect(() => {
    const designSpec = vehicleDraftToDesignSpec(vehicle.draft);
    if (!designSpec) {
      feedback.clear?.();
      return;
    }
    const cdMult =
      (vehicle.draft.aerodynamics as AerodynamicsSpec | null)?.caMultiplier ??
      1.0;
    feedback.update(designSpec, DATA_ONLY_DESIGN_LAUNCH_ANGLE_DEG, cdMult);
  });
}

const smFull = computed(() =>
  injectedStabilityAuthority
    ? injectedStabilityAuthority.result.value.full
    : feedback.staticMarginFull.value,
);
const smDry = computed(() =>
  injectedStabilityAuthority
    ? injectedStabilityAuthority.result.value.dry
    : feedback.staticMarginDry.value,
);
const smSource = computed(
  () => injectedStabilityAuthority?.result.value.source ?? "live-barrowman",
);
const smUsesCatalogAero = computed(() => smSource.value === "catalog-aero");
const smSourceTitle = computed(() =>
  smUsesCatalogAero.value
    ? t("reviewBody.staticStabilityCatalog")
    : t("reviewBody.staticStability"),
);
const smSourceDetail = computed(() => {
  const result = injectedStabilityAuthority?.result.value;
  if (!result || result.source !== "catalog-aero") return null;
  return t("reviewBody.smCatalogSource", {
    mach: result.criticalMach?.toFixed(3) ?? "—",
    table: result.aeroTable ?? "—",
    ref: result.momentReferencePointM?.toFixed(3) ?? "—",
  });
});

// F1 closure (Rule #31 + #23 + #15) — WHICH loading binds stability is
// COMPUTED, not assumed to be burnout. For a forward-bias airframe (the
// Qabthah1 ATGM: full 2.17 < dry 2.39 cal) the full tank is the tighter
// margin, so the card used to hardcode "Dry (… worst case)" while the 3D
// CP/CG overlay (which already computes it) flagged the full tank — one
// screen, two answers. Both surfaces now read the SAME
// `worstCaseLoadingIsFull` decision so they agree:
//   true → full tank binds   false → dry/burnout binds   null → no result
const smWorstIsFull = computed<boolean | null>(() =>
  worstCaseLoadingIsFull(
    smFull.value?.static_margin_calibers,
    smDry.value?.static_margin_calibers,
  ),
);

// F4 closure (Rule #13 / #31) — name WHY the static margin is missing
// instead of mapping "no frame", "engine still loading", and "engine
// returned no result" all to the single misleading "Awaiting frame + mass
// inputs" label. The screenshot symptom was a fully-framed Qabthah1 clone
// telling the operator to supply a frame it already had. See
// `composers/staticMarginState.ts`.
const hasFrameGeometry = computed(() => {
  const f = vehicle.draft.frame;
  // Mirrors `vehicleDraftToDesignSpec`'s null guard exactly.
  return f != null && f.length_m > 0 && f.diameter_m > 0;
});
const smHasResult = computed(() => {
  const full = smFull.value?.static_margin_calibers;
  const dry = smDry.value?.static_margin_calibers;
  return (
    full != null && Number.isFinite(full) && dry != null && Number.isFinite(dry)
  );
});
const smPending = computed<SmPendingReason | null>(() =>
  resolveStaticMarginPending({
    hasResult: smHasResult.value,
    hasFrameGeometry: hasFrameGeometry.value,
    engineReady: feedback.isReady.value,
  }),
);

// ── Control Authority (GAPS §3 + §7) ───────────────────────────────────
// Backend-first per Rule #1: every number is computed by the C++ engine
// (`jihad::design::compute_control_authority`) via WASM. No analytical
// fallback in the UI — see MEMORY[3886d12b-...] for the lesson learned
// when this view used to ship its own pure-TS formulas.  As with the Q
// envelope below, the wrapper's WASM handle is module-local and non-reactive;
// make readiness an explicit Vue dependency so an already-populated ballistic
// result cannot leave this calculation cached at null.
const controlAuthorityReady = _ref(false);
void Promise.resolve(warmUpControlAuthority()).then(() => {
  controlAuthorityReady.value = true;
});

const controlAuthority = computed(() => {
  if (!controlAuthorityReady.value) return null;
  // The wizard's wet mass is preferred when captured (Page 1.6) so the
  // n_max calculation matches the launch state the user is signing off on.
  const wetMass = vehicle.draft.massProperties?.wet.mass_kg ?? 0;
  return evaluateControlAuthorityForDraftSync(
    vehicle.draft,
    feedback.ballistic.value?.max_q_pa ?? null,
    wetMass > 0 ? { mass_kg_override: wetMass } : {},
  );
});

// Actuator sizing was REMOVED from the vehicle review (J-ACTUATOR-STAGE-MOVE,
// 2026-05-30). Fin servos are not configured at Stage 1: the servo MODEL
// lives in GNC Stage 3.5 (`gnc.draft.actuators.finServoModel`, J-ACT-MODEL)
// and the hardware servo (with the torque/rate rating the sizing check
// needs) is picked at Stage 6 (J-ARCH-HARDWARE-MOVE). Sizing the servo
// against the aero hinge moment therefore belongs at the hardware stage,
// not here (Rule #16 — verify the field at the stage that owns it). The
// hinge-moment DEMAND (a vehicle aero output) stays visible in the Control
// Authority card below; the demand-vs-capability check moved to Stage 6.
// GAPS §6.2 — pre-load max-Q envelope check.  The wrapper's cached WASM
// handle is intentionally module-local and non-reactive; without this Vue
// signal, a review page opened after design feedback has already populated
// `ballistic` can cache `qEnvelope = null` in the microtask before the wrapper
// installs its handle, then never recompute.  Readiness is therefore part of
// the computed dependency graph instead of a fire-and-forget warm-up.
const qEnvelopeReady = _ref(false);
void Promise.resolve(warmUpQEnvelope()).then(() => {
  qEnvelopeReady.value = true;
});

// GAPS §6.2 — Operator picks the airframe's structural class. Defaults to
// `Sounding` (200 kPa ceiling) which covers the typical 2–3 mm wall aluminum
// sounding-rocket / amateur HPR designs.
//
// F-3 closure (Rule #16) — this is a DESIGN-TIME advisory threshold for the
// Max-Q envelope verdict (F-2 labels that verdict as an estimate), not a
// flight parameter: the simulator never reads it, so it stays out of the
// signed artifact / backend schema. It used to be a page-local `ref` that
// reset to `Sounding` on every navigation; `useStructuralClassPreference`
// now persists the choice to localStorage so it survives navigation +
// reload. Eventual home: the Page 1.2 frame schema, derived from wall
// material (Rule #18), at which point the composable retires.
const structuralClass = useStructuralClassPreference();

function onStructuralClassChange(event: Event): void {
  const target = event.currentTarget as HTMLSelectElement;
  const selected = Number.parseInt(target.value, 10) as StructuralClass;
  if (!STRUCTURAL_CLASSES.includes(selected)) {
    target.value = String(structuralClass.value);
    return;
  }
  structuralClass.value = selected;
}

const qEnvelope = computed(() => {
  if (!qEnvelopeReady.value) return null;
  const maxQ = feedback.ballistic.value?.max_q_pa ?? 0;
  return evaluateQEnvelopeSync(maxQ, structuralClass.value);
});

const Q_VERDICT_META = computed<
  Record<
    QEnvelopeVerdict,
    { glyph: string; bgClass: string; textClass: string; title: string }
  >
>(() => ({
  [QEnvelopeVerdict.Safe]: {
    glyph: "✓",
    bgClass: "border-success/40 bg-success/[0.08]",
    textClass: "text-success",
    title: t("reviewBody.qSafe"),
  },
  [QEnvelopeVerdict.Marginal]: {
    glyph: "!",
    bgClass: "border-warning/40 bg-warning/[0.08]",
    textClass: "text-warning",
    title: t("reviewBody.qMarginal"),
  },
  [QEnvelopeVerdict.Danger]: {
    glyph: "✗",
    bgClass: "border-danger/40 bg-danger/[0.08]",
    textClass: "text-danger",
    title: t("reviewBody.qDanger"),
  },
  [QEnvelopeVerdict.NotEvaluated]: {
    glyph: "·",
    bgClass: "border-line bg-graphite-surface/40",
    textClass: "text-text-muted",
    title: t("reviewBody.qAwaiting"),
  },
}));

// J-LIBRARY-BLANK-NAV follow-up (2026-06-11) — crash-safe verdict meta. The
// template previously indexed `Q_VERDICT_META[qEnvelope.verdict]` directly; if
// the WASM core ever hands back an off-enum / undefined verdict (e.g. an embind
// enum wrapper, or a transient pre-warm result) the lookup is `undefined` and
// `.bgClass` throws "Cannot read properties of undefined" on the SIGN page
// (Rule #12 fail-safe render). Fall back to the NotEvaluated styling instead.
const qVerdictMeta = computed(() => {
  const meta = Q_VERDICT_META.value;
  const verdict = qEnvelope.value?.verdict;
  return (
    meta[verdict as QEnvelopeVerdict] ?? meta[QEnvelopeVerdict.NotEvaluated]
  );
});

// The status next to the two live numbers is classified from the binding
// (smallest) live number itself. A cached catalog verdict must never override
// this pill while leaving the displayed CP/CG/SM values unchanged: doing so
// produced the impossible red "unstable" banner beside +5.84 cal in the
// founding SAIER screenshot (Rule #36 source/value coherence).
const smWorstStatus = computed<StaticMarginBand>(() => {
  if (smWorstIsFull.value == null) return "unknown";
  return classifyStaticMarginBand(
    smWorstIsFull.value
      ? smFull.value?.static_margin_calibers
      : smDry.value?.static_margin_calibers,
  );
});

// ── Coupling rules (GAPS §1.6 + §5.4) ────────────────────────────────────────
// J-GNC-FP §3.1 — the guidance PROGRAM is the only sequencing path; the legacy
// `perPhase` buckets are no longer authored (migrated to `program` on load).
// For coupling purposes the rocket is "passive" iff at least ONE program
// segment runs a passive law — that is the moment the autopilot stops issuing
// commands.
const passivePhaseGuidance = computed<string | null>(() => {
  const segments = gnc.draft.guidance?.program ?? [];
  for (const seg of segments) {
    const lawId = seg?.lawId;
    if (
      lawId != null &&
      ["passive", "open-loop", "drag-brake"].includes(String(lawId))
    ) {
      return String(lawId);
    }
  }
  return null;
});

warmUpCouplingRules(); // pre-load WASM so first computed() returns immediately

const couplingViolations = computed(() => {
  // Backend-first per Rule #1: every rule is evaluated by
  // `jihad::design::check_couplings` in C++. We just supply the inputs.
  const designSpec = vehicleDraftToDesignSpec(vehicle.draft);
  const lastStage = vehicle.draft.stages[vehicle.draft.stages.length - 1];
  const ca = controlAuthority.value;
  return evaluateCouplingsSync({
    spec: designSpec,
    gnc: {
      uses_canards:
        lastStage?.finLocation === "canard" ||
        lastStage?.finLocation === "both",
      allocation_backend: gnc.draft.allocation?.backend ?? "",
      passive_guidance_backend: passivePhaseGuidance.value ?? "",
      n_demanded_g: 0, // populated when guidance solver lands (Sprint 4)
      n_achievable_g: ca?.n_max_achievable_g ?? 0,
      // R16 (torque) + R17 (rate) are actuator-hardware couplings. The fin
      // servo is not picked at the vehicle stage — its torque/rate rating
      // comes from the Stage 6 hardware pick (the servo MODEL lives in GNC
      // Stage 3.5). Grading actuator adequacy here would read the legacy
      // Stage 1.4 component slot (J-ACTUATOR-STAGE-MOVE, 2026-05-30), so we
      // keep these axes silent and let Stage 6 own the demand-vs-capability
      // check (Rule #16). The canard / allocation / passive-guidance
      // couplings above remain — they are genuine vehicle-stage concerns.
      hinge_moment_per_fin_Nm: 0,
      actuator_torque_max_Nm: 0,
      actuator_rate_max_dps: 0,
      actuator_delta_max_deg: 0,
      actuator_torque_safety_factor: 0,
      control_bandwidth_hz: 0,
    },
  });
});

// Sprint 2 saturation warning (§3.5) — surfaces in the Control Authority
// section as a banner; not part of the cross-stage coupling list because
// it depends on a single design point (max-Q + wet mass) and is more of
// a vehicle property than a multi-stage interaction. Boolean comes
// directly from `ControlAuthorityResult.authority_saturated` in C++.
const authoritySaturationActive = computed(
  () => controlAuthority.value?.authority_saturated === true,
);

// J-GAP10 (Rule #50 physics-feasibility on the vehicle sign) — compose the
// structural completeness gate (`validateVehicleSignOff`, mirrored by the
// authoritative `vehicles.py::_check_completeness`) with the design-time
// physics verdicts THIS page already
// renders: the Max-Q envelope (DANGER = peak q̄ over the structural ceiling,
// the −180 %-margin card) and the control-authority saturation flag. Pre-fix
// these cards appeared only AFTER the operator could click Sign and the gate
// never read them, so a −180 %-Max-Q airframe sealed behind an all-green CTA
// (the exact D5 founding scenario, workflowGateValidator.ts docstring). Same
// composition pattern Page 2.10 uses (`completionGateValidator`). The physics
// numbers are WASM design-time ESTIMATES kept out of the signed schema, so this
// is client-side fast feedback; the authoritative flight gate remains the
// Stage-4 run (`isSimulateRunSignable`, server-mirrored). Missing design
// evidence now fails closed: absence is not proof of safety. The same
// worst-case stability judgment displayed in the card must be available, but
// a known non-nominal classification is not an airframe-sign blocker: it is
// consumed by the Rule #18 controller-compatibility gate in Stage 3. This
// preserves an unstable canard vehicle as a valid physical design while still
// preventing an incompatible controller from being selected silently.
function vehicleSignGateValidator(payload?: unknown): {
  ok: boolean;
  reason?: string;
} {
  const content = validateVehicleSignOff(payload ?? vehicle.draft);
  if (!content.ok) return content;
  const ca = controlAuthority.value;
  const q = qEnvelope.value;
  return validateVehicleControlAuthority({
    maneuveringMargin: ca?.maneuvering_margin ?? null,
    authoritySaturated: ca?.authority_saturated ?? null,
    qVerdict: q?.verdict ?? null,
    qMarginRatio: q?.margin_ratio ?? null,
    staticStabilityBand: smWorstStatus.value,
  });
}

// `unknown` is intentionally absent — the missing-result case is resolved
// by `smPending` + `SM_PENDING_META` (F4), which names the real reason
// instead of one catch-all "Awaiting frame + mass inputs" label.
const SM_STATUS_META = computed<
  Record<
    Exclude<StaticMarginBand, "unknown">,
    { label: string; tone: string; pillClass: string }
  >
>(() => ({
  unstable: {
    label: t("reviewBody.smUnstable"),
    tone: "danger",
    pillClass: "border-danger/40 bg-danger/[0.08] text-danger",
  },
  marginal: {
    label: t("reviewBody.smMarginal"),
    tone: "warning",
    pillClass: "border-warning/40 bg-warning/[0.08] text-warning",
  },
  ok: {
    label: t("reviewBody.smNominal"),
    tone: "success",
    pillClass: "border-success/40 bg-success/[0.08] text-success",
  },
  high: {
    label: t("reviewBody.smHeavy"),
    tone: "warning",
    pillClass: "border-warning/40 bg-warning/[0.08] text-warning",
  },
  "over-stable": {
    label: t("reviewBody.smOverStable"),
    tone: "warning",
    pillClass: "border-warning/50 bg-warning/[0.10] text-warning",
  },
}));

// F4 — reason-aware labels for the missing-result case. `no-frame` +
// `computing` stay muted (not errors); `unavailable` is a warning because
// the engine ran and still produced nothing (Rule #13 fail-loud).
const SM_PENDING_META = computed<
  Record<SmPendingReason, { label: string; pillClass: string }>
>(() => ({
  "no-frame": {
    label: t("reviewBody.smAwaiting"),
    pillClass: "border-line bg-graphite-surface/40 text-text-muted",
  },
  computing: {
    label: t("reviewBody.smComputing"),
    pillClass: "border-line bg-graphite-surface/40 text-text-muted",
  },
  unavailable: {
    label: t("reviewBody.smUnavailable"),
    pillClass: "border-warning/40 bg-warning/[0.08] text-warning",
  },
}));

type SmIcon = "ok" | "danger" | "warning" | "spinner" | "idle";

// Resolved status pill for the template: a numeric traffic-light when the
// engine produced a result, otherwise the reason-aware pending state (F4).
const smDisplay = computed<{ label: string; pillClass: string; icon: SmIcon }>(
  () => {
    if (smSource.value === "catalog-pending") {
      return {
        label: t("reviewBody.smCatalogLoading"),
        pillClass: "border-line bg-graphite-surface/40 text-text-muted",
        icon: "spinner",
      };
    }
    const status = smWorstStatus.value;
    if (status !== "unknown") {
      const meta = SM_STATUS_META.value[status];
      const icon: SmIcon =
        status === "ok" ? "ok" : status === "unstable" ? "danger" : "warning";
      return { label: meta.label, pillClass: meta.pillClass, icon };
    }
    const reason = smPending.value ?? "no-frame";
    const meta = SM_PENDING_META.value[reason];
    const icon: SmIcon =
      reason === "computing"
        ? "spinner"
        : reason === "unavailable"
          ? "warning"
          : "idle";
    return { label: meta.label, pillClass: meta.pillClass, icon };
  },
);

// ── Server-side C1..C14 clause validation ───────────────────────────────────
// Builds a TemplateInput DTO from the vehicle draft (with sensible defaults
// where the wizard hasn't captured a value yet) and submits it to the C++
// validator over HTTP. The reactive `report` powers the badge below.
const running = ref(false);
const report = ref<TemplateValidationReport | null>(null);
const reportContextKey = ref<string | null>(null);
const reportError = ref<string | null>(null);
let reportRequestGeneration = 0;

const templateInput = computed(() =>
  buildTemplateInput(vehicle.draft, {
    full: smFull.value,
    dry: smDry.value,
  }),
);
const currentTemplateContextKey = computed(() =>
  stableStringify({
    vehicleId: vehicle.serverId,
    vehicleVersion: vehicle.serverVersion,
    signedHash: vehicle.signedHash,
    input: templateInput.value,
  }),
);
const boundReport = computed(() =>
  reportContextKey.value === currentTemplateContextKey.value
    ? report.value
    : null,
);

watch(
  currentTemplateContextKey,
  () => {
    reportRequestGeneration += 1;
    report.value = null;
    reportContextKey.value = null;
    reportError.value = null;
    running.value = false;
  },
  { flush: "sync" },
);

async function runTemplateCheck() {
  const requestGeneration = ++reportRequestGeneration;
  const requestContextKey = currentTemplateContextKey.value;
  const requestInput = templateInput.value;
  running.value = true;
  reportError.value = null;
  report.value = null;
  try {
    // J-R7.8.7 BUG-07 fix — `buildTemplateInput` now lives in
    // `composers/buildTemplateInput.ts` so the wet→dry mass extraction
    // is unit-testable. Pre-fix this lived inline here and read the
    // imaginary flat-key shape on `draft.massProperties`, so the C1..C14
    // validator always graded a hardcoded 80 kg / 50 kg rocket regardless
    // of what the operator typed on Page 1.6.
    //
    // GAP-9 (Rule #31) — forward the resolved CP/CG this page already
    // computed (the Static Margin card above reads the same `smFull`/`smDry`)
    // so the C5 clause verifies the displayed margin instead of warning
    // "xcp not provided — static margin cannot be verified" beside a card
    // that shows a real CP. When the engine has no result yet both are null
    // and `buildTemplateInput` leaves xcp=0 (C5 keeps its honest warning).
    const result = await validateTemplate(requestInput);
    if (
      requestGeneration !== reportRequestGeneration ||
      requestContextKey !== currentTemplateContextKey.value
    ) {
      return;
    }
    report.value = result;
    reportContextKey.value = requestContextKey;
  } catch (err) {
    if (requestGeneration !== reportRequestGeneration) return;
    reportError.value =
      err instanceof Error ? err.message : t("reviewBody.validateFailed");
  } finally {
    if (requestGeneration === reportRequestGeneration) {
      running.value = false;
    }
  }
}

// ── Clause 7 (fin actuators) is a GNC/Stage-3 concern, not a vehicle one ──
//
// Fin servo models are configured on Stage 3.5 (Allocation,
// `gnc.draft.actuators.finServoModel`) and verified at the GNC review
// (Page 3.7) — both AFTER this Stage-1 vehicle review. `buildTemplateInput`
// can only see the `VehicleDraft`; it cannot read the GNC servo model, so
// the C++ validator's clause 7 ("fin_count > 0 but no actuators declared")
// ALWAYS fires here even though the operator configures the servo two
// stages later. Grading actuators at the vehicle stage is the wrong-stage
// coupling (Rule #16 — check the field at the stage that owns it): TVC/RCS
// already moved Page 1.4 → Stage 3 (J-ARCH-TVC-RCS-MOVE) and the fin servo
// model lives in Stage 3.5 (J-ACT-MODEL). We therefore drop clause 7 from
// the vehicle-stage view (it is graded at the GNC review) and surface a
// note pointing the operator there.
const ACTUATOR_CLAUSE_ID = 7;
const gradedResults = computed(() =>
  (boundReport.value?.results ?? []).filter(
    (r) => r.clause_id !== ACTUATOR_CLAUSE_ID,
  ),
);
const errorIssues = computed(() =>
  gradedResults.value.filter((r) => r.severity === "error"),
);
const warnIssues = computed(() =>
  gradedResults.value.filter((r) => r.severity === "warning"),
);
const gradedErrorCount = computed(() => errorIssues.value.length);
const gradedWarningCount = computed(() => warnIssues.value.length);
const gradedValid = computed(
  () => boundReport.value != null && gradedErrorCount.value === 0,
);
// True when the validator flagged the actuator clause — drives the
// "deferred to GNC" note so the clause is moved, not silently hidden.
const actuatorClauseDeferred = computed(() =>
  (boundReport.value?.results ?? []).some(
    (r) => r.clause_id === ACTUATOR_CLAUSE_ID && r.severity !== "info",
  ),
);

// ── Rule #67 — Verify vehicle provenance ─────────────────────────────────────
// J-R7.RULE67.2 — closes MOCK_DEBT::ui-orphan-vehicles-verifyVehicleProvenance.
// The `verifyVehicleProvenance` wrapper shipped + was wire-tested (31 provenance
// tests) but had no Vue caller (Rule #49 orphan). READ-ONLY drift probe: it
// re-clones the catalog snapshot pinned at sign time and reports whether a
// re-clone right now would reproduce the signed simulation byte-for-byte.
// `ok=false` enumerates the drifted files (added / removed / modified) per-row.
// Only meaningful once the vehicle is server-signed, so the surface renders
// only when `vehicle.signedAt` is set.
const provVerifying = ref(false);
const provResult = ref<ProvenanceVerification | null>(null);
const provResultContextKey = ref<string | null>(null);
const provError = ref<string | null>(null);
let provenanceRequestGeneration = 0;

const currentProvenanceContextKey = computed(() =>
  stableStringify({
    vehicleId: vehicle.serverId,
    vehicleVersion: vehicle.serverVersion,
    signedHash: vehicle.signedHash,
  }),
);
const boundProvResult = computed(() =>
  provResultContextKey.value === currentProvenanceContextKey.value
    ? provResult.value
    : null,
);

watch(
  currentProvenanceContextKey,
  () => {
    provenanceRequestGeneration += 1;
    provResult.value = null;
    provResultContextKey.value = null;
    provError.value = null;
    provVerifying.value = false;
  },
  { flush: "sync" },
);

async function verifyProvenance() {
  if (
    !vehicle.hasVerifiedSignature ||
    !vehicle.serverId ||
    vehicle.serverVersion === null ||
    !vehicle.signedHash
  ) {
    provError.value = t("reviewBody.provNoServer");
    return;
  }
  const requestedId = vehicle.serverId;
  const requestedVersion = vehicle.serverVersion;
  const requestedHash = vehicle.signedHash;
  const requestContextKey = currentProvenanceContextKey.value;
  const requestGeneration = ++provenanceRequestGeneration;
  provVerifying.value = true;
  provError.value = null;
  provResult.value = null;
  try {
    const result = await verifyVehicleProvenance(requestedId);
    if (
      requestGeneration !== provenanceRequestGeneration ||
      requestContextKey !== currentProvenanceContextKey.value
    ) {
      return;
    }
    if (
      result.artifactId !== requestedId ||
      result.artifactVersion !== requestedVersion ||
      result.artifactHash !== requestedHash
    ) {
      throw new Error("Vehicle provenance response identity mismatch");
    }
    provResult.value = result;
    provResultContextKey.value = requestContextKey;
  } catch (err) {
    if (requestGeneration !== provenanceRequestGeneration) return;
    provError.value =
      err instanceof Error ? err.message : t("reviewBody.provFailed");
  } finally {
    if (requestGeneration === provenanceRequestGeneration) {
      provVerifying.value = false;
    }
  }
}

// ── Clipboard / download ─────────────────────────────────────────────────────
const copied = ref(false);
async function copyYaml() {
  try {
    await navigator.clipboard.writeText(yamlText.value);
    copied.value = true;
    setTimeout(() => (copied.value = false), 1500);
  } catch {
    /* clipboard blocked — silent */
  }
}
function downloadYaml() {
  const slug = (vehicle.draft.name || "rocket").replace(/\s+/g, "_");
  const blob = new Blob([yamlText.value], { type: "text/yaml" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${slug}-rocket_properties.yaml`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
</script>

<template>
  <div class="space-y-12">
    <WizardPageHeader page="1.7" :title="t('stage1.page19.title')">
      {{ t("stage1.page19.subtitleLong") }}
    </WizardPageHeader>

    <!-- ── Readiness ──────────────────────────────────────────── -->
    <section class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("reviewBody.readiness") }}
      </div>
      <ul class="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
        <li
          v-for="c in checklist"
          :key="c.labelKey ?? c.label"
          class="flex items-center gap-2.5 rounded-md bg-graphite-surface/40 px-3 py-2 text-2xs"
        >
          <Check
            v-if="c.ok"
            :size="13"
            :stroke-width="2"
            class="shrink-0 text-success"
          />
          <AlertTriangle
            v-else
            :size="13"
            :stroke-width="1.6"
            class="shrink-0 text-warning"
          />
          <span :class="c.ok ? 'text-text-secondary' : 'text-warning'">{{
            readinessLabel(c)
          }}</span>
        </li>
      </ul>
      <!-- BLOCKING gaps — the server sign gate (`_check_completeness`)
           returns 400 for these, so signing WILL be rejected until they
           are filled. Danger tone matches the hard-stop reality; pairs with
           the gate now surfacing the same reason (finding #1). -->
      <p
        v-if="readiness.blockingMissing.length > 0"
        class="rounded-md border border-danger/40 bg-danger/[0.06] p-3 text-2xs text-danger"
        data-testid="readiness-blocking-banner"
      >
        {{
          t("reviewBody.signRejected", {
            n: readiness.blockingMissing.length,
            items:
              readiness.blockingMissing.length === 1
                ? t("reviewBody.itemSingular")
                : t("reviewBody.itemPlural"),
          })
        }}
        <span class="text-danger/85">{{
          readinessList(readiness.blockingMissing)
        }}</span
        >.
        {{
          t("reviewBody.signRejectedTail", {
            pronoun:
              readiness.blockingMissing.length === 1
                ? t("reviewBody.pronounIt")
                : t("reviewBody.pronounThem"),
          })
        }}
      </p>
      <!-- ADVISORY gaps — optional per-stage sub-specs (mass / aero / TPS)
           the engine fills with defaults. Signing IS allowed here, so the
           softer warning tone + the honest "falls back to defaults" copy. -->
      <p
        v-else-if="readiness.advisoryMissing.length > 0"
        class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
        data-testid="readiness-advisory-banner"
      >
        {{
          t("reviewBody.optionalUnfilled", {
            n: readiness.advisoryMissing.length,
            items:
              readiness.advisoryMissing.length === 1
                ? t("reviewBody.itemSingular")
                : t("reviewBody.itemPlural"),
          })
        }}
        <span class="text-warning/85">{{
          readinessList(readiness.advisoryMissing)
        }}</span
        >. {{ t("reviewBody.optionalTail") }}
      </p>
    </section>

    <!-- ── Static Margin (GAPS §2.1–2.3) ────────────────────── -->
    <section
      class="space-y-3"
      data-testid="static-margin-card"
      :data-stability-source="smSource"
    >
      <div
        class="flex items-center justify-between gap-2 text-2xs text-text-muted"
      >
        <div class="flex items-center gap-2">
          <Target :size="11" :stroke-width="1.6" />
          <span>{{ smSourceTitle }}</span>
        </div>
        <span
          v-if="smUsesCatalogAero"
          class="rounded border border-cyan/30 bg-cyan/[0.06] px-2 py-1 font-mono text-3xs text-cyan"
          data-testid="static-margin-source"
        >
          {{ smSourceDetail }}
        </span>
        <EstimateBadge v-else :budget-pct="15" />
      </div>

      <div class="rounded-md border p-4" :class="smDisplay.pillClass">
        <!-- Status pill — F4: reason-aware when the engine has no result yet
             (no frame → idle, still loading → spinner, ready-but-empty →
             warning) instead of one misleading "Awaiting…" + perma-spinner. -->
        <div class="flex items-center justify-between gap-3">
          <div class="flex items-center gap-2">
            <CheckCircle2
              v-if="smDisplay.icon === 'ok'"
              :size="14"
              :stroke-width="1.8"
            />
            <AlertTriangle
              v-else-if="
                smDisplay.icon === 'danger' || smDisplay.icon === 'warning'
              "
              :size="14"
              :stroke-width="1.8"
            />
            <Loader2
              v-else-if="smDisplay.icon === 'spinner'"
              :size="14"
              :stroke-width="1.8"
              class="animate-spin"
            />
            <Target v-else :size="14" :stroke-width="1.8" />
            <span
              class="font-display text-sm font-medium"
              data-testid="static-margin-status"
            >
              {{ smDisplay.label }}
            </span>
          </div>
        </div>

        <!-- Two columns: full-tank | dry/burnout -->
        <div class="mt-4 grid grid-cols-2 gap-4">
          <!-- Full tank -->
          <div class="space-y-1.5">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.fullTank")
              }}<span
                v-if="smWorstIsFull === true"
                class="ml-1 text-text-secondary"
                data-testid="sm-worst-marker-full"
                >{{ " " }}{{ t("reviewBody.worstCase") }}</span
              >
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="sm-full-cal"
            >
              <template v-if="smFull">
                {{ formatStaticMarginCal(smFull.static_margin_calibers) }}
                <span class="text-sm text-text-muted">cal</span>
              </template>
              <template v-else>
                <span class="text-text-muted">—</span>
              </template>
            </div>
            <div
              v-if="smFull"
              class="space-y-0.5 text-3xs font-mono text-text-muted"
            >
              <div>
                {{
                  t("reviewBody.cpFromNose", {
                    v: smFull.x_cp_m_from_nose.toFixed(3),
                  })
                }}
              </div>
              <div>
                {{
                  t("reviewBody.cgFromNose", {
                    v: smFull.x_cg_m_from_nose.toFixed(3),
                  })
                }}
              </div>
              <div>
                {{ t("reviewBody.dRef", { v: smFull.d_ref_m.toFixed(3) }) }}
              </div>
            </div>
          </div>

          <!-- Dry (burnout) -->
          <div class="space-y-1.5">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.dryBurnout")
              }}<span
                v-if="smWorstIsFull === false"
                class="ml-1 text-text-secondary"
                data-testid="sm-worst-marker-dry"
                >{{ " " }}{{ t("reviewBody.worstCase") }}</span
              >
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="sm-dry-cal"
            >
              <template v-if="smDry">
                {{ formatStaticMarginCal(smDry.static_margin_calibers) }}
                <span class="text-sm text-text-muted">cal</span>
              </template>
              <template v-else>
                <span class="text-text-muted">—</span>
              </template>
            </div>
            <div
              v-if="smDry"
              class="space-y-0.5 text-3xs font-mono text-text-muted"
            >
              <div>
                {{
                  t("reviewBody.cpFromNose", {
                    v: smDry.x_cp_m_from_nose.toFixed(3),
                  })
                }}
              </div>
              <div>
                {{
                  t("reviewBody.cgFromNose", {
                    v: smDry.x_cg_m_from_nose.toFixed(3),
                  })
                }}
              </div>
              <div>
                {{
                  t("reviewBody.cnAlpha", {
                    v: smDry.CN_alpha_total_per_rad.toFixed(2),
                  })
                }}
              </div>
            </div>
          </div>
        </div>

        <!-- Bands legend -->
        <div class="mt-4 grid grid-cols-2 gap-2 text-3xs sm:grid-cols-5">
          <div
            class="rounded border border-danger/30 bg-graphite-surface/30 px-2 py-1.5 text-center"
          >
            <div class="font-display text-text-primary">&lt; 0.0</div>
            <div class="text-text-muted">
              {{ t("reviewBody.bandUnstable") }}
            </div>
          </div>
          <div
            class="rounded border border-warning/30 bg-graphite-surface/30 px-2 py-1.5 text-center"
          >
            <div class="font-display text-text-primary">0.0 – 1.0</div>
            <div class="text-text-muted">
              {{ t("reviewBody.bandMarginal") }}
            </div>
          </div>
          <div
            class="rounded border border-success/30 bg-graphite-surface/30 px-2 py-1.5 text-center"
          >
            <div class="font-display text-text-primary">1.0 – 2.5</div>
            <div class="text-text-muted">
              {{ t("reviewBody.bandNominal") }}
            </div>
          </div>
          <div
            class="rounded border border-warning/30 bg-graphite-surface/30 px-2 py-1.5 text-center"
          >
            <div class="font-display text-text-primary">2.5 – 4.0</div>
            <div class="text-text-muted">
              {{ t("reviewBody.bandHeavy") }}
            </div>
          </div>
          <div
            class="rounded border border-warning/40 bg-graphite-surface/30 px-2 py-1.5 text-center"
          >
            <div class="font-display text-text-primary">&gt; 4.0</div>
            <div class="text-text-muted">
              {{ t("reviewBody.bandOverStable") }}
            </div>
          </div>
        </div>

        <p class="mt-4 text-2xs leading-relaxed text-text-muted">
          <template v-if="smUsesCatalogAero">
            {{ t("reviewBody.smCatalogFooter") }}
          </template>
          <template v-else>
            {{ t("reviewBody.smFooter") }}
            <code
              class="rounded bg-graphite-deeper/40 px-1 font-mono text-3xs text-text-secondary"
              >stability</code
            >
            {{ t("reviewBody.smFooterTail") }}
          </template>
        </p>
      </div>
    </section>

    <!-- ── Control Authority (GAPS §3 + §7) ───────────────── -->
    <section
      v-if="controlAuthority"
      class="space-y-3"
      data-testid="control-authority-card"
    >
      <div
        class="flex items-center justify-between gap-2 text-2xs text-text-muted"
      >
        <div class="flex items-center gap-2">
          <Target :size="11" :stroke-width="1.6" />
          <span>{{ t("reviewBody.controlAuthority") }}</span>
        </div>
        <!-- Rule #34 (F2) — first-order trim estimate at max-Q (inherits the
             ±5% ballistic max-Q); the 6-DoF run is authoritative. -->
        <EstimateBadge :budget-pct="25" />
      </div>

      <div
        class="rounded-md border p-4"
        :class="
          authoritySaturationActive
            ? 'border-danger/40 bg-danger/[0.06]'
            : controlAuthority.maneuvering_margin > 0.5
              ? 'border-success/40 bg-success/[0.06]'
              : 'border-warning/40 bg-warning/[0.06]'
        "
      >
        <!-- Saturation warning banner (§3.5) -->
        <div
          v-if="authoritySaturationActive"
          class="mb-3 flex items-center gap-2 rounded border border-danger/40 bg-danger/[0.08] px-3 py-2 text-2xs text-danger"
          data-testid="authority-saturation-warning"
        >
          <AlertTriangle :size="13" :stroke-width="1.8" class="shrink-0" />
          <span>
            {{
              t("reviewBody.saturationWarn", {
                trim: controlAuthority.trim_deflection_deg.toFixed(1),
                cap: ((controlAuthority.delta_max_rad * 180) / Math.PI).toFixed(
                  0,
                ),
              })
            }}
          </span>
        </div>

        <!-- Two-column metric grid -->
        <div class="grid grid-cols-2 gap-x-6 gap-y-3">
          <!-- Trim deflection -->
          <div class="space-y-1">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.trimDeflection") }}
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="trim-deflection-deg"
            >
              {{ controlAuthority.trim_deflection_deg.toFixed(2) }}
              <span class="text-sm text-text-muted">deg</span>
            </div>
            <div class="text-3xs font-mono text-text-muted">
              {{
                t("reviewBody.trimDeflectionSub", {
                  rad: controlAuthority.trim_deflection_rad.toFixed(4),
                  cap: (
                    (controlAuthority.delta_max_rad * 180) /
                    Math.PI
                  ).toFixed(0),
                })
              }}
            </div>
          </div>

          <!-- Maneuvering margin -->
          <div class="space-y-1">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.maneuveringMargin") }}
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="maneuvering-margin-pct"
            >
              {{ (controlAuthority.maneuvering_margin * 100).toFixed(0) }}
              <span class="text-sm text-text-muted">%</span>
            </div>
            <!-- Margin gauge -->
            <div
              class="h-1.5 w-full overflow-hidden rounded bg-graphite-surface/60"
            >
              <div
                class="h-full transition-all"
                :class="
                  controlAuthority.maneuvering_margin >= 0.5
                    ? 'bg-success'
                    : controlAuthority.maneuvering_margin >= 0.3
                      ? 'bg-warning'
                      : 'bg-danger'
                "
                :style="`width: ${Math.max(0, Math.min(100, controlAuthority.maneuvering_margin * 100))}%`"
              />
            </div>
          </div>

          <!-- n-max aero -->
          <div class="space-y-1">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.nMaxAero") }}
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="nmax-aero-g"
            >
              {{ controlAuthority.n_max_aero_g.toFixed(1) }}
              <span class="text-sm text-text-muted">g</span>
            </div>
            <div class="text-3xs font-mono text-text-muted">
              q · S · CL_max / (m · g)
            </div>
          </div>

          <!-- n-max actuator -->
          <div class="space-y-1">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.nMaxActuator") }}
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="nmax-actuator-g"
            >
              {{ controlAuthority.n_max_actuator_g.toFixed(1) }}
              <span class="text-sm text-text-muted">g</span>
            </div>
            <div class="text-3xs font-mono text-text-muted">
              <span
                :class="
                  controlAuthority.n_max_actuator_g <
                  controlAuthority.n_max_aero_g
                    ? 'text-warning'
                    : 'text-text-muted'
                "
              >
                {{
                  t("reviewBody.achievable", {
                    v: controlAuthority.n_max_achievable_g.toFixed(1),
                  })
                }}
              </span>
            </div>
          </div>

          <!-- Hinge moment (per fin) -->
          <div class="space-y-1">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.hingeMoment") }}
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="hinge-moment-nm"
            >
              {{ Math.abs(controlAuthority.hinge_moment_Nm).toFixed(2) }}
              <span class="text-sm text-text-muted">N·m</span>
            </div>
            <div class="text-3xs font-mono text-text-muted">
              {{ t("reviewBody.hingeMomentSub") }}
            </div>
          </div>

          <!-- Control moment (whole vehicle) -->
          <div class="space-y-1">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.controlMoment") }}
            </div>
            <div
              class="font-mono text-2xl tabular-nums"
              data-testid="control-moment-nm"
            >
              {{ Math.abs(controlAuthority.control_moment_Nm).toFixed(1) }}
              <span class="text-sm text-text-muted">N·m</span>
            </div>
            <div class="text-3xs font-mono text-text-muted">
              q · S · d · CN_δ · δ_trim
            </div>
          </div>
        </div>

        <p class="mt-3 text-2xs text-text-muted">
          {{ t("reviewBody.caFooter") }}
        </p>
      </div>
    </section>

    <!-- ── Sprint 4 §6.2 — Max-Q envelope card (GAPS §6.2) ──────── -->
    <section v-if="qEnvelope" class="space-y-3" data-testid="q-envelope-card">
      <div class="flex items-baseline justify-between">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <Target :size="11" :stroke-width="1.6" />
          <span>{{ t("reviewBody.qEnvelopeTitle") }}</span>
        </div>
        <span class="font-mono text-3xs text-text-muted">
          {{
            t("reviewBody.qClassSuffix", {
              label: qClassLabel(qEnvelope.applied_class),
            })
          }}
        </span>
      </div>

      <div
        class="rounded-md border p-4"
        :class="qVerdictMeta.bgClass"
        :data-testid="`q-envelope-verdict-${qVerdictLabel(qEnvelope.verdict)}`"
      >
        <!-- Verdict header -->
        <!--
          Rule #34 (F-2 closure) — this verdict is a decision surface
          (Safe / Marginal / DANGER) but its input `max_q_pa` is the
          `estimate_ballistic_3dof` advisory-only estimate (±5%,
          parity_test: null in APPROXIMATION_REGISTRY.yaml). The badge
          marks it as a design-time estimate so the operator does not
          read DANGER as an authoritative flight clearance.
        -->
        <div class="flex items-baseline justify-between gap-3">
          <div class="flex items-center gap-2">
            <span
              class="font-mono text-base font-semibold"
              :class="qVerdictMeta.textClass"
              >{{ qVerdictMeta.glyph }}</span
            >
            <span
              class="font-display text-sm font-medium"
              :class="qVerdictMeta.textClass"
              >{{ qVerdictMeta.title }}</span
            >
          </div>
          <EstimateBadge :budget-pct="5" />
        </div>

        <!-- Numbers + class picker -->
        <div class="mt-3 grid grid-cols-2 gap-x-4 gap-y-3">
          <div class="space-y-1" data-testid="q-envelope-trajectory">
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              {{ t("reviewBody.qTrajectoryPeak") }}
            </div>
            <div class="font-mono text-lg tabular-nums">
              {{ (qEnvelope.max_q_pa / 1000).toFixed(0) }}
              <span class="text-2xs text-text-muted">{{
                t("reviewBody.qThreshold", {
                  v: (qEnvelope.q_threshold_pa / 1000).toFixed(0),
                })
              }}</span>
            </div>
            <div class="text-3xs font-mono text-text-muted">
              <template
                v-if="qEnvelope.verdict !== QEnvelopeVerdict.NotEvaluated"
              >
                {{
                  t("reviewBody.qMargin", {
                    v: (qEnvelope.margin_ratio * 100).toFixed(0),
                  })
                }}
              </template>
              <template v-else>
                {{ t("reviewBody.qAwaitingEstimate") }}
              </template>
            </div>
          </div>

          <div class="space-y-1">
            <label
              for="q-envelope-class-picker"
              class="text-2xs uppercase tracking-wider text-text-muted"
              >{{ t("reviewBody.structuralClass") }}</label
            >
            <select
              id="q-envelope-class-picker"
              data-testid="q-envelope-class-picker"
              :value="structuralClass"
              :title="t('reviewBody.qClassPickerTitle')"
              class="w-full rounded-md border border-line bg-graphite-deeper/40 px-2 py-1 font-mono text-2xs text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              @change="onStructuralClassChange"
            >
              <option v-for="c in STRUCTURAL_CLASSES" :key="c" :value="c">
                {{ qClassLabel(c) }} — {{ qClassDescription(c) }}
              </option>
            </select>
            <div class="text-3xs font-mono text-text-muted">
              {{ t("reviewBody.qAdvisoryNote") }}
            </div>
          </div>
        </div>

        <!-- Hint footer -->
        <p class="mt-4 text-2xs leading-relaxed text-text-muted">
          {{ t("reviewBody.qFooter") }}
          <span class="text-text-secondary">{{
            t("reviewBody.qFooterEstimate")
          }}</span>
          {{ t("reviewBody.qFooterBody") }}
          (<code
            class="rounded bg-graphite-deeper/40 px-1 font-mono text-3xs text-text-secondary"
            >estimate_ballistic_3dof</code
          >{{ t("reviewBody.qFooterBody2") }}
          <code
            class="rounded bg-graphite-deeper/40 px-1 font-mono text-3xs text-text-secondary"
            >jihad::design::evaluate_q_envelope</code
          >.
        </p>
      </div>
    </section>

    <!--
      Actuator sizing cards were REMOVED from the vehicle review
      (J-ACTUATOR-STAGE-MOVE, 2026-05-30). Fin servos are not picked at
      Stage 1 — the servo MODEL lives in GNC Stage 3.5
      (`gnc.draft.actuators.finServoModel`) and the hardware servo (with the
      torque/rate rating the demand-vs-capability check needs) is picked at
      Stage 6. The hinge-moment DEMAND (a vehicle aero output) stays in the
      Control Authority card above; the sizing check moved to the hardware
      stage that owns the servo (Rule #16). The GNC review (Page 3.7) now
      surfaces the fin-servo model status.
    -->

    <!-- ── Cross-stage coupling rules (GAPS §1.6 + §5.4) ──────── -->
    <section
      v-if="couplingViolations.length > 0"
      class="space-y-2"
      data-testid="coupling-rules-card"
    >
      <div
        class="flex items-center justify-between gap-2 text-2xs text-text-muted"
      >
        <div class="flex items-center gap-2">
          <AlertTriangle :size="11" :stroke-width="1.6" />
          <span>{{
            t("reviewBody.couplingTitle", {
              n: couplingViolations.length,
              violations:
                couplingViolations.length === 1
                  ? t("reviewBody.violationSingular")
                  : t("reviewBody.violationPlural"),
            })
          }}</span>
        </div>
        <!-- Rule #34 (F2) — rule classifier over design-time estimates
             (static margin, control authority, ballistic max-Q). -->
        <EstimateBadge :label="t('reviewBody.designTime')" />
      </div>
      <ul class="space-y-2">
        <li
          v-for="v in couplingViolations"
          :key="v.rule_id"
          :data-testid="`coupling-${v.rule_id}`"
          class="rounded-md border p-3"
          :class="
            v.severity === 'error'
              ? 'border-danger/40 bg-danger/[0.06] text-danger'
              : 'border-warning/40 bg-warning/[0.06] text-warning'
          "
        >
          <div class="flex items-center gap-2">
            <span
              class="font-mono text-3xs uppercase tracking-wider opacity-70"
              >{{ v.rule_id }}</span
            >
            <span class="font-display text-sm font-medium">{{ v.title }}</span>
          </div>
          <p class="mt-1.5 text-2xs leading-relaxed text-text-secondary">
            {{ v.rationale }}
          </p>
          <p
            v-if="v.action"
            class="mt-1.5 text-2xs leading-relaxed text-text-secondary"
          >
            <span class="text-text-muted">{{
              t("reviewBody.couplingAction")
            }}</span>
            {{ v.action }}
          </p>
        </li>
      </ul>
    </section>

    <!-- ── Server contract check (C1..C14) — Phase 10 ────────── -->
    <section class="space-y-3">
      <div class="flex items-baseline justify-between">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <ShieldCheck :size="11" :stroke-width="1.6" />
          <span>{{ t("reviewBody.clauseCheck") }}</span>
        </div>
        <button
          class="inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/[0.08] px-3 py-1.5 text-2xs text-accent transition-colors hover:bg-accent/[0.14] disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="running"
          @click="runTemplateCheck"
        >
          <Loader2
            v-if="running"
            :size="11"
            :stroke-width="1.8"
            class="animate-spin"
          />
          <ShieldCheck v-else :size="11" :stroke-width="1.8" />
          <span>{{
            running ? t("reviewBody.checking") : t("reviewBody.runClauses")
          }}</span>
        </button>
      </div>

      <p
        v-if="reportError"
        class="rounded-md border border-danger/40 bg-danger/[0.06] p-3 font-mono text-3xs text-danger"
      >
        {{ reportError }}
      </p>

      <div
        v-if="boundReport"
        data-testid="vehicle-template-report"
        class="rounded-md border p-3"
        :class="
          gradedValid
            ? 'border-success/40 bg-success/[0.06]'
            : 'border-warning/40 bg-warning/[0.06]'
        "
      >
        <div class="flex items-center gap-2 text-2xs">
          <CheckCircle2
            v-if="gradedValid"
            :size="12"
            :stroke-width="1.8"
            class="text-success"
          />
          <XCircle v-else :size="12" :stroke-width="1.8" class="text-warning" />
          <span
            :class="gradedValid ? 'text-success' : 'text-warning'"
            class="tabular-nums"
          >
            {{
              gradedValid
                ? t("reviewBody.pass")
                : t("reviewBody.errorCount", {
                    n: gradedErrorCount,
                    errors:
                      gradedErrorCount === 1
                        ? t("reviewBody.errorSingular")
                        : t("reviewBody.errorPlural"),
                  })
            }}
            <span v-if="gradedWarningCount > 0" class="ml-2 text-text-muted">
              ·
              {{
                t("reviewBody.warningCount", {
                  n: gradedWarningCount,
                  warnings:
                    gradedWarningCount === 1
                      ? t("reviewBody.warningSingular")
                      : t("reviewBody.warningPlural"),
                })
              }}
            </span>
            <span class="ml-2 text-text-muted"
              >·
              {{
                t("reviewBody.clausesCount", { n: gradedResults.length })
              }}</span
            >
          </span>
        </div>

        <!--
          Clause 7 (fin actuators) is graded at the GNC review (Page 3.7),
          not here — fin servo models are configured on Stage 3.5
          (`gnc.draft.actuators.finServoModel`), two stages after this
          vehicle review. The note keeps the move explicit so the operator
          knows the actuator check was relocated, not dropped (Rule #16).
        -->
        <p
          v-if="actuatorClauseDeferred"
          class="mt-2 text-3xs leading-relaxed text-text-muted"
          data-testid="actuator-clause-deferred-note"
        >
          {{ t("reviewBody.actuatorDeferred") }}
        </p>

        <ul
          v-if="errorIssues.length > 0 || warnIssues.length > 0"
          class="mt-3 space-y-1.5 font-mono text-3xs"
        >
          <li
            v-for="r in errorIssues"
            :key="`err-${r.clause_id}`"
            class="flex items-start gap-2 leading-snug text-warning"
          >
            <span class="shrink-0 tabular-nums"
              >C{{ r.clause_id }} · {{ r.code }}</span
            >
            <span>{{ r.message }}</span>
          </li>
          <li
            v-for="r in warnIssues"
            :key="`warn-${r.clause_id}`"
            class="flex items-start gap-2 leading-snug text-text-secondary"
          >
            <span class="shrink-0 tabular-nums"
              >C{{ r.clause_id }} · {{ r.code }}</span
            >
            <span>{{ r.message }}</span>
          </li>
        </ul>
      </div>
      <p v-else-if="!reportError" class="text-2xs text-text-muted">
        {{ t("reviewBody.validatorIdle") }}
      </p>
    </section>

    <!-- ── Summary cards ──────────────────────────────────────── -->
    <section class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("reviewBody.summary") }}
      </div>
      <dl class="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3">
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("reviewBody.name") }}
          </dt>
          <dd
            class="mt-1 font-display text-base font-medium tracking-tight text-text-primary"
          >
            {{ vehicle.draft.name || "—" }}
          </dd>
        </div>
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("reviewBody.family") }}
          </dt>
          <dd class="mt-1 font-display text-base text-text-primary">
            {{ vehicle.draft.family ?? "—" }}
          </dd>
        </div>
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("reviewBody.missionClass") }}
          </dt>
          <dd class="mt-1 font-display text-base text-text-primary">
            {{ vehicle.draft.missionClass ?? "—" }}
          </dd>
        </div>
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("reviewBody.length") }}
          </dt>
          <dd class="mt-1 font-mono text-base tabular-nums text-text-primary">
            {{
              vehicle.draft.frame
                ? `${vehicle.draft.frame.length_m.toFixed(2)} m`
                : "—"
            }}
          </dd>
        </div>
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("reviewBody.diameter") }}
          </dt>
          <dd class="mt-1 font-mono text-base tabular-nums text-text-primary">
            {{
              vehicle.draft.frame
                ? `${(vehicle.draft.frame.diameter_m * 1000).toFixed(0)} mm`
                : "—"
            }}
          </dd>
        </div>
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("reviewBody.fineness") }}
          </dt>
          <dd class="mt-1 font-mono text-base tabular-nums text-text-primary">
            {{
              vehicle.draft.frame
                ? vehicle.draft.frame.finenessRatio.toFixed(2)
                : "—"
            }}
          </dd>
        </div>
        <div class="col-span-2 sm:col-span-3">
          <dt class="text-2xs text-text-muted">
            {{ t("reviewBody.stages") }}
          </dt>
          <dd class="mt-1 space-y-1.5">
            <div
              v-for="s in vehicle.draft.stages"
              :key="s.index"
              class="flex items-baseline gap-3 rounded-md bg-graphite-surface/40 px-3 py-2 text-2xs"
            >
              <span class="text-2xs text-accent">
                ST {{ String(s.index).padStart(2, "0") }}
              </span>
              <span class="font-display text-text-primary">{{ s.name }}</span>
              <span class="text-text-muted">·</span>
              <span class="font-mono text-text-secondary">{{
                t("reviewBody.fins", { config: s.finConfig, count: s.finCount })
              }}</span>
            </div>
            <div
              v-if="vehicle.draft.stages.length === 0"
              class="text-2xs text-text-muted"
            >
              {{ t("reviewBody.noneConfigured") }}
            </div>
          </dd>
        </div>
      </dl>
    </section>

    <!-- ── YAML preview ───────────────────────────────────────── -->
    <section class="space-y-3">
      <div class="flex items-center justify-between">
        <div class="space-y-0.5">
          <div class="text-2xs text-text-muted">
            {{ t("reviewBody.yamlPreview") }}
          </div>
          <!-- Finding #3 (Rule #13 + #15) — name what this file IS: a
               human-readable projection of the draft, not the sealed bytes.
               The sealed truth is the server-canonical record + its hash. -->
          <div
            class="font-mono text-3xs text-text-muted"
            data-testid="yaml-provenance-note"
          >
            <template v-if="vehicle.signedHash">
              {{
                t("reviewBody.yamlSealed", {
                  hash: vehicle.signedHash.slice(0, 10),
                })
              }}
            </template>
            <template v-else>
              {{ t("reviewBody.yamlDraft") }}
            </template>
          </div>
        </div>
        <div class="flex items-center gap-1">
          <button
            class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-2.5 py-1.5 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
            @click="copyYaml"
          >
            <Copy v-if="!copied" :size="11" :stroke-width="1.6" />
            <Check v-else :size="11" :stroke-width="2" class="text-success" />
            <span>{{
              copied ? t("reviewBody.copied") : t("reviewBody.copy")
            }}</span>
          </button>
          <button
            class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-2.5 py-1.5 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
            @click="downloadYaml"
          >
            <Download :size="11" :stroke-width="1.6" />
            <span>{{ t("reviewBody.download") }}</span>
          </button>
        </div>
      </div>
      <pre
        class="overflow-x-auto rounded-lg border border-line bg-graphite-deeper p-5 font-mono text-2xs leading-relaxed text-text-secondary"
        style="max-height: 22rem"
      ><code>{{ yamlText }}</code></pre>
    </section>

    <!-- ── Verify provenance (Rule #67) ───────────────────────── -->
    <!--
      J-R7.RULE67.2 — closes MOCK_DEBT::ui-orphan-vehicles-verifyVehicleProvenance.
      Only meaningful once the vehicle is server-signed (the catalog
      snapshot the probe re-clones is captured at sign time), so the
      whole section is gated on `vehicle.signedAt`. Read-only — it never
      re-signs. `ok=false` lists the drifted catalog files per-row.
    -->
    <section
      v-if="vehicle.hasVerifiedSignature"
      class="space-y-3"
      data-testid="vehicle-provenance-section"
    >
      <div class="flex items-baseline justify-between">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <ShieldCheck :size="11" :stroke-width="1.6" />
          <span>{{ t("reviewBody.provTitle") }}</span>
        </div>
        <button
          class="inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/[0.08] px-3 py-1.5 text-2xs text-accent transition-colors hover:bg-accent/[0.14] disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="provVerifying"
          data-testid="verify-vehicle-provenance-button"
          @click="verifyProvenance"
        >
          <Loader2
            v-if="provVerifying"
            :size="11"
            :stroke-width="1.8"
            class="animate-spin"
          />
          <ShieldCheck v-else :size="11" :stroke-width="1.8" />
          <span>{{
            provVerifying
              ? t("reviewBody.provVerifying")
              : t("reviewBody.provVerify")
          }}</span>
        </button>
      </div>

      <!-- Error bubble -->
      <p
        v-if="provError"
        class="rounded-md border border-danger/40 bg-danger/[0.06] p-3 font-mono text-3xs text-danger"
        data-testid="vehicle-prov-error"
      >
        {{ provError }}
      </p>

      <!-- OK — a re-clone now would reproduce the signed simulation -->
      <div
        v-else-if="boundProvResult?.ok"
        class="flex items-center gap-2 rounded-md border border-success/40 bg-success/[0.06] p-3 text-2xs text-success"
        data-testid="vehicle-prov-ok-badge"
      >
        <CheckCircle2 :size="12" :stroke-width="1.8" />
        <span>{{ t("reviewBody.provOk") }}</span>
      </div>

      <!-- Drift — catalog files changed; one row per file -->
      <div
        v-else-if="boundProvResult"
        class="space-y-2 rounded-md border border-warning/40 bg-warning/[0.06] p-3 text-2xs text-warning"
        data-testid="vehicle-prov-drift"
      >
        <div class="flex items-center gap-2">
          <XCircle :size="12" :stroke-width="1.8" />
          <span>{{ boundProvResult?.reason || t("reviewBody.provDrift") }}</span>
        </div>
        <table
          v-if="boundProvResult && boundProvResult.drift.length > 0"
          class="w-full font-mono text-3xs text-text-secondary"
          data-testid="vehicle-prov-drift-table"
        >
          <tbody>
            <tr
              v-for="(d, idx) in boundProvResult.drift"
              :key="idx"
              class="border-t border-warning/20"
            >
              <td class="py-1 pr-3 align-top uppercase text-warning">
                {{ d.changeKind }}
              </td>
              <td class="py-1 align-top break-all">
                {{ d.path }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Idle hint -->
      <p v-else class="text-2xs text-text-muted">
        {{ t("reviewBody.provHint") }}
      </p>
    </section>

    <!-- ── Approval gate ──────────────────────────────────────── -->
    <!--
      J-R7.RULE82.WIDER-SWEEP — Rule #82 completion-ratio transparency.
      Surfaces how many Stage-1 authoring pages the operator opened before
      the sign gate. When ratio < 1.0, the operator must explicitly
      acknowledge defaults before the sign can proceed.
    -->
    <CompletionMeter
      :ratio="vehicle.completionRatio"
      :acknowledged="acknowledgePartial"
      :disabled="!!vehicle.signedAt"
      :label-for="vehicleLabelFor"
      test-id-prefix="vehicle"
      @update:acknowledged="acknowledgePartial = $event"
    />

    <!--
      The ``server-sign`` hook freezes the draft on the backend and
      returns the canonical hash so the audit row anchors to the same
      bytes the server stored — see ``useVehicleStore.signDraftServer``
      and the J-10.5.1 Phase 10.5 plan. If the call fails (offline /
      4xx) the gate aborts and surfaces the error without committing
      a stale local hash.
    -->
    <ApprovalGate
      stage-id="vehicle"
      :payload="vehicle.draft"
      page-number="1.9"
      :summary="
        t('reviewBody.gateSummary', {
          len: vehicle.draft.frame?.length_m ?? 0,
          stages: vehicle.draft.stages?.length ?? 0,
        })
      "
      :server-sign="signVehicleOnServer"
      server-owns-approval
      :validator="vehicleSignGateValidator"
    />
  </div>
</template>
