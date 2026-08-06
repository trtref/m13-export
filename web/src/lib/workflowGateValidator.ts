/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Rule #50 — Workflow Gate Content-Awareness validators.
 *
 * Founded **2026-06-04** by J-R7.RULE50.1 (D5 founding closure).
 *
 * The pre-fix `ApprovalGate.vue::canSign` only checked
 * `(accessible && acknowledged && payloadHash != null)` — semantically
 * BLIND to whether the payload was actually signable. An operator
 * could «I have read it» a Stage 4 run with a max-Q violation in
 * Stage 2.7 + carried `gain_margin_db = 4.2 dB` (under Jackson §VII
 * 6 dB) and the gate would seal the artifact. The signed verdict
 * then flowed into the DO-178C evidence chain as "PASS" — the
 * audit log received a verbatim approval for a run the engine
 * itself had flagged as violating its qualification envelope.
 *
 * This module exports the canonical Rule #50 validators each
 * Workflow Gate consumes via the new `:validator` prop on
 * `ApprovalGate.vue`. The validator returns
 * `{ ok: false, reason: string }` to block the signature AND tell
 * the operator WHY (Rule #13 fail-loud + Rule #36 output provenance
 * extended to the operator surface).
 *
 * Per gate / per stage:
 *   - `simulate` (Stage 4.5)  ⇒  `isSimulateRunSignable(sim.draft)`
 *   - `verify`   (Stage 5.5)  ⇒  `isVerifyReportSignable(verify.draft)`
 *
 * Each validator is a PURE function — no Vue reactivity, no side
 * effects, no I/O — so the tests can drive every branch with synthetic
 * payloads + the runtime caller is bit-exact deterministic
 * (Rule #20).
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-001 Rule #50 Rule #13 Rule #17
 * @req Rule #36 Rule #51
 */
import type { SimDraft, RunVerdict } from "@/types/sim";
import type { VerifyDraft, SuiteId } from "@/types/verify";
// J-R7.RULE50.3..9 — the remaining 6 Workflow Gate stages. Each validator
// is a PURE function of the corresponding store `.draft` (the object the
// ApprovalGate passes as `:payload`), mirrored server-side in
// `py_glue/m13_py/server/approvals.py` (Rule #14 cross-language parity).
import type { VehicleDraft } from "@/types/vehicle";
import {
  isStageMassComplete,
  isStageUnpowered,
} from "@/composers/stageMassReadiness";
import { isStagePropulsionDefault } from "@/composers/loadCatalogPropulsion";
import type { SimulationScenarioDraft } from "@/types/simulationScenario";
import { isTargetTypeCompatible } from "@/types/simulationScenario";
import type { GncDraft } from "@/types/gnc";
import type { ValidateDraft, ProbeId } from "@/types/validate";
import {
  SOURCE_TAG,
  isSignableSource,
  readSourceTag,
  sourceTagName,
} from "@/lib/runSourceTag";
import { validateHardwareApprovalPayload } from "@/lib/hardwareApprovalGate.generated";

export type { HardwareApprovalIdentity } from "@/lib/hardwareApprovalGate.generated";

/**
 * Common shape every gate validator returns. The `reason` string is
 * rendered verbatim in the gate's blocked-banner so operators learn
 * the exact rule that blocked the sign.
 */
export interface WorkflowGateValidatorResult {
  ok: boolean;
  /** Single-sentence operator-visible reason. Empty on `ok: true`. */
  reason?: string;
}

/** Jackson §VII (Rule #17) acceptance thresholds. */
export const JACKSON_GAIN_MARGIN_DB_MIN = 6.0;
export const JACKSON_PHASE_MARGIN_DEG_MIN = 30.0;

const GNC_NAV_PERSIST_DIMS: Record<string, readonly [number, number]> = {
  ekf15: [15, 6],
  ukf15: [15, 6],
  ckf15: [15, 6],
  ekf22: [22, 10],
};

function hasFiniteArrayLength(
  value: unknown,
  expected: number,
): value is number[] {
  return (
    Array.isArray(value) &&
    value.length === expected &&
    value.every((x) => typeof x === "number" && Number.isFinite(x))
  );
}

function hasControlGains(value: unknown): boolean {
  if (value == null || typeof value !== "object") return false;
  const gains = (value as { gains?: unknown }).gains;
  if (gains == null || typeof gains !== "object") return false;
  return ["kp", "ki", "kd"].every((k) => {
    const n = (gains as Record<string, unknown>)[k];
    return typeof n === "number" && Number.isFinite(n);
  });
}

/**
 * Stage 4.5 (`simulate`) gate validator.
 *
 * Rejects the sign when ANY of the following 7 conditions holds —
 * each check maps to a specific Rule that the pre-fix gate ignored:
 *
 *   1. **No verdict authored**          ⇒ the operator hasn't run a sim
 *   2. **`verdict.status === 'cancelled'`** ⇒ the simulation request was
 *      cancelled before producing signable evidence.
 *   3. **`verdict.status === 'fail'`**  ⇒ HTTP failure / Pydantic
 *      rejection / fallback path (`source: 0` mock). Rule #36 — a
 *      mock preview can never sign the certification chain.
 *   4. **`envelope.violated === true`** ⇒ EnvelopeReport flagged a
 *      qualification breach (max-Q / geofence).
 *   5. **`gLoad.violated === true`**    ⇒ GLoadReport breach. Same
 *      defensive cross-check.
 *   6. **`acceptance.gain_margin_db < 6`**  ⇒ Jackson §VII Rule #17
 *      gate failure. The acceptance metrics are AIRFRAME properties
 *      — a controller below the GM threshold is not flight-ready.
 *   7. **`acceptance.phase_margin_deg < 30`** ⇒ Jackson §VII PM gate.
 *   8. **`kpis.los_fidelity != null`**  ⇒ Rule #36 fidelity caveat
 *      (Augmented PN drove on truth LOS rate, not noisy seeker).
 *      The miss KPI is OPTIMISTIC; sign-off must wait for the
 *      realistic-noise re-run.
 *
 * Pre-fix all 8 conditions were silently bypassed — the gate sealed
 * with no visible reason. Now each blocked sign surfaces the
 * specific reason string in the gate banner so the operator can fix
 * the underlying problem instead of guessing.
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-001 Rule #50 Rule #17 Rule #51
 */
export function isSimulateRunSignable(
  payload: unknown,
): WorkflowGateValidatorResult {
  const draft = payload as SimDraft | null | undefined;
  if (draft == null) {
    return { ok: false, reason: "No simulation draft." };
  }
  const verdict: RunVerdict | null | undefined = draft.verdict;
  if (verdict == null) {
    return { ok: false, reason: "No simulation verdict — run Page 4.1 first." };
  }

  // 1) Run status must be PASS.
  if (verdict.status === "cancelled") {
    const reason = verdict.kpis?.cancellation_reason;
    const detail =
      typeof reason === "string" && reason.length > 0 ? ` (${reason})` : "";
    return {
      ok: false,
      reason: `Simulation request was cancelled${detail}. Re-run before signing.`,
    };
  }
  if (verdict.status === "fail") {
    const errDetail = verdict.error ? `: ${verdict.error}` : "";
    return {
      ok: false,
      reason: `Run FAILED${errDetail}. Investigate the error + re-run before signing.`,
    };
  }
  if (verdict.strictPhysicsCheck !== true) {
    return {
      ok: false,
      reason:
        "Simulation was not executed in strict physics mode. Re-run with strict_physics_check=true before certification approval.",
    };
  }
  // ── J-EXPERT-D6.RULE90 (2026-06-05) — Rule #90 Origin-Stamp Integrity.
  //
  // Pre-fix this branch ONLY rejected `source === 0` (mock preview).
  // The Cinema WASM live loop wrote `verdict.kpis` while preserving the
  // previous real-backend stamp `source: 1`, so the gate accepted
  // WASM-default-factory KPIs as if they were real-backend output for
  // the operator's vehicle (F-EXPERT-D6 catastrophic).
  //
  // Rule #90 fix: use the central allow-list `SIGNABLE_SOURCES`
  // (currently REAL_BACKEND only) and name the rejected source in the
  // remediation. The validator is now closed-by-default — adding a new
  // engine that writes into `verdict.kpis` requires an explicit edit to
  // `SIGNABLE_SOURCES` (which is gated by AGENTS.md §sign-off-discipline).
  const sourceTag = readSourceTag(
    verdict.kpis as Record<string, unknown> | null | undefined,
  );
  if (!isSignableSource(sourceTag)) {
    const name = sourceTagName(sourceTag);
    return {
      ok: false,
      reason:
        sourceTag === SOURCE_TAG.MOCK_PREVIEW
          ? "Mock preview run — cannot sign certification artifact. Trigger a live /api/runs first."
          : sourceTag === SOURCE_TAG.WASM_LIVE
            ? "Cinema crash save (WASM live engine) — these KPIs come from the in-browser physics loop running the catalog default rocket, NOT the real backend for your vehicle. Trigger a real /api/runs before signing."
            : sourceTag === SOURCE_TAG.EXTERNAL_REPLAY
              ? "External recording replay — imported telemetry is read-only evidence and is not a fresh /api/runs result for the active signed vehicle. Trigger a real /api/runs before signing."
              : `KPIs carry source tag "${name}" which is not on the sign-off allow-list. Trigger a live /api/runs first.`,
    };
  }

  // 2) Envelope qualification is independent from execution completion.
  if (verdict.envelope?.violated === true) {
    return {
      ok: false,
      reason: `Envelope violation recorded (${verdict.envelope.violation_reason ?? "envelope"}). Re-run after raising the configured limit or correcting the trajectory.`,
    };
  }
  if (verdict.gLoad?.violated === true) {
    return {
      ok: false,
      reason: `G-load violation recorded (peak ${verdict.gLoad.peak_g_load?.toFixed(1) ?? "?"} g exceeded configured ${verdict.gLoad.g_load_max_configured?.toFixed(1) ?? "?"} g).`,
    };
  }

  // 3) Jackson §VII acceptance gates (Rule #17). When the acceptance
  //    sidecar is null the run had no closed-loop controller wired —
  //    that's not a failure of THIS run, it's a different runtime
  //    surface (open-loop ballistic, e.g.). Per Rule #36 we don't
  //    fabricate a fail when the sidecar is unavailable; we let the
  //    operator sign on the other gates (which apply). A future
  //    session that wires acceptance to ALL controllers will tighten
  //    this — for now the absence is informative, not blocking.
  const acceptance = verdict.acceptance;
  if (acceptance != null) {
    if (
      acceptance.gain_margin_db != null &&
      acceptance.gain_margin_db < JACKSON_GAIN_MARGIN_DB_MIN
    ) {
      return {
        ok: false,
        reason: `Gain margin ${acceptance.gain_margin_db.toFixed(2)} dB is below Jackson §VII threshold ${JACKSON_GAIN_MARGIN_DB_MIN} dB. Re-tune the controller before signing.`,
      };
    }
    if (
      acceptance.phase_margin_deg != null &&
      acceptance.phase_margin_deg < JACKSON_PHASE_MARGIN_DEG_MIN
    ) {
      return {
        ok: false,
        reason: `Phase margin ${acceptance.phase_margin_deg.toFixed(1)}° is below Jackson §VII threshold ${JACKSON_PHASE_MARGIN_DEG_MIN}°. Re-tune the controller before signing.`,
      };
    }
  }

  // 4) Fidelity caveats — when the seeker LOS rate or APN target
  //    acceleration was driven from truth (not a noisy filtered
  //    estimate), the miss + command-effort KPIs are OPTIMISTIC. The
  //    pre-fix `<RunWarningsBanner>` showed this but the gate happily
  //    sealed on the optimistic numbers. We now block.
  const losFidelity = verdict.kpis?.los_fidelity;
  if (typeof losFidelity === "string" && losFidelity.length > 0) {
    return {
      ok: false,
      reason: `LOS fidelity caveat active ("${losFidelity}"). Re-run with realistic seeker noise (Stage 3.3b) before signing.`,
    };
  }
  const maneuverFidelity = verdict.kpis?.maneuver_fidelity;
  if (typeof maneuverFidelity === "string" && maneuverFidelity.length > 0) {
    return {
      ok: false,
      reason: `Maneuver fidelity caveat active ("${maneuverFidelity}"). APN compensated against truth target accel — re-run with seeker estimator.`,
    };
  }

  return { ok: true };
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 5.5 — `verify` ApprovalGate validator (J-PIPELINE.G2-VERIFY-VALIDATOR)
// ─────────────────────────────────────────────────────────────────────────────

/** Canonical Stage-5 suite ids — the only 4 that can populate the gate. */
const VERIFY_SUITES_CANONICAL: readonly SuiteId[] = Object.freeze([
  "property",
  "differential",
  "sentinel",
  "sanitizer",
]);

/**
 * Stage 5.5 (`verify`) gate validator — J-PIPELINE.G2-VERIFY-VALIDATOR.
 *
 * Pre-fix the Stage 5.5 ApprovalGate was mounted WITHOUT a `:validator`
 * prop. The default unconditional pass meant an operator who never ran
 * the suites could:
 *
 *   1. Open Page 5.5 with all 4 suites at `idle`
 *   2. Tick the "I have read it" checkbox
 *   3. Click "Sign & continue"
 *   4. The audit chain captured `verify approved` over a payload of
 *      `{ suites: { property:{status:'idle',...}, ... } }`
 *
 * The certification reviewer reading the audit chain months later
 * would see "verify approved by operator-X" and trust it — but the
 * verify had never run. F50 catastrophic.
 *
 * `WORKFLOW_GATE_REGISTRY.yaml::verify` documents the 3 business rules:
 *
 *   * "all 4 suites have status='pass'"
 *   * "no suite has skipped tests beyond the documented baseline"
 *   * "fleet acceptance dashboard: 0 rockets in 'fail' status"
 *
 * This validator implements all 3 registry business rules. Rules 1 + 2
 * are checked from the verify draft's suite state. Rule 3 requires the
 * explicit PASS state and durable job identity mirrored from the backend
 * Fleet evidence embedded in the Verify report. Missing, running, failed,
 * or errored evidence blocks the gate fail-closed. The validator stays
 * pure (Rule #20); the store performs the async fetch and hydration.
 *
 * Additional gate beyond the registry's 3 rules (Rule #75 chain-link
 * coupling):
 *
 *   * `lastSignedHash !== null` — the operator MUST first click the
 *     Stage 5.5 "Sign verify report" button (G1 — J-PIPELINE.STAGE5-UI)
 *     which produces the Rule #75 chain link via Ed25519. Without that
 *     pin cannot be cited by a FlightGncPackage. Surfacing this here means
 *     the operator cannot approve evidence that the package compiler will
 *     reject downstream — they go back to the Sign button immediately.
 *
 * Rejection ordering matches what an operator would notice first:
 *
 *   1. No draft / no aggregate run        → "run the suites first"
 *   2. Aggregate status not pass          → "fix failures + re-run"
 *   3. Per-suite check (one suite failed) → "suite X failed"
 *   4. Per-suite check (one suite idle)   → "suite X never ran"
 *   5. Per-suite check (one suite skip)   → "suite X skipped"
 *   6. lastSignedHash null                → "press Sign verify report first"
 *   7. Everything passes                  → ok
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-002 Rule #50 Rule #75 Rule #87
 */
export function isVerifyReportSignable(
  payload: unknown,
): WorkflowGateValidatorResult {
  const draft = payload as VerifyDraft | null | undefined;
  if (draft == null) {
    return { ok: false, reason: "No verify draft." };
  }

  // 1) Has any aggregate run produced a verdict?
  if (draft.lastAggregateJobId === null) {
    return {
      ok: false,
      reason:
        'No verify run yet. Click "Run all suites" first, then re-acknowledge.',
    };
  }

  // 2) Aggregate verdict must be PASS. This catches the failure modes
  //    the backend orchestrator surfaces (any suite fail, sanitizer
  //    error, infra crash). Pre-fix the gate signed regardless.
  const aggregate = draft.lastOverallStatus;
  if (aggregate === null) {
    return {
      ok: false,
      reason:
        "Aggregate verify status not recorded — the run produced no overall verdict. Re-run before signing.",
    };
  }
  if (aggregate === "fail") {
    return {
      ok: false,
      reason:
        "Aggregate verify status is FAIL. Investigate the failing suite(s) + re-run before signing.",
    };
  }
  if (aggregate === "error") {
    return {
      ok: false,
      reason:
        "Aggregate verify status is ERROR (orchestrator crashed or a suite raised). Re-run after fixing the underlying error.",
    };
  }
  if (aggregate === "skip") {
    return {
      ok: false,
      reason:
        "Aggregate verify status is SKIP. The suites never ran — re-run all 4 before signing.",
    };
  }
  if (aggregate !== "pass") {
    return {
      ok: false,
      reason: `Aggregate verify status is "${aggregate}" — only "pass" can sign the certification chain.`,
    };
  }

  // 3) Per-suite defensive cross-check. The backend aggregate is the
  //    primary truth, but if the wire shape disagrees (a suite slot
  //    locally has fail/idle/skip while the aggregate is pass) the
  //    operator's local state is stale or tampered with — refuse.
  //    Pre-fix neither was checked.
  for (const id of VERIFY_SUITES_CANONICAL) {
    const suite = draft.suites[id];
    if (suite === undefined) {
      return {
        ok: false,
        reason: `Verify draft is missing the "${id}" suite entry — the wire shape is broken; reload the page.`,
      };
    }
    const status = suite.status;
    if (status === "fail") {
      return {
        ok: false,
        reason: `Suite "${id}" status is FAIL (${suite.failed} failed tests). Fix the cause + re-run before signing.`,
      };
    }
    if (status === "error") {
      return {
        ok: false,
        reason: `Suite "${id}" status is ERROR (suite execution crashed). Investigate the orchestrator log + re-run.`,
      };
    }
    if (status === "idle" || status === "running") {
      return {
        ok: false,
        reason: `Suite "${id}" status is "${status}" — every suite must finish with PASS before signing. Re-run all 4 if needed.`,
      };
    }
    // J-PIPELINE.G2-VERIFY-VALIDATOR — registry business rule #2:
    // "no suite has skipped tests beyond the documented baseline".
    // Today the schema has no per-suite skipped-test-count field; the
    // closest signal is `status === 'skip'`, which means the suite as
    // a whole was skipped. A skip-as-a-whole at certification time is
    // categorically wrong (the test must run); a tighter
    // skipped-test-count gate ships in J-PIPELINE.G2-SKIP-BASELINE
    // alongside the schema bump.
    if (status === "skip") {
      return {
        ok: false,
        reason: `Suite "${id}" status is SKIP — every certification suite must run before signing. Remove the skip + re-run.`,
      };
    }
    // Everything else (only 'pass' remains by the closed-set enum) —
    // continue to the next suite.
  }

  // 4) Rule #75 chain link — the operator MUST have already pressed
  //    the "Sign verify report" button (G1, J-PIPELINE.STAGE5-UI).
  //    Its Ed25519 signed_hash is consumed by the later Flight GNC
  //    qualification authority / FlightRelease evidence binding.
  if (draft.lastSignedHash === null) {
    return {
      ok: false,
      reason:
        'Verify report has not been cryptographically signed yet. Click "Sign verify report" above (Rule #75 chain link) before approving the audit row.',
    };
  }

  // 5) Fleet authority is fail-closed. `not_run`, in-flight, transport
  //    failure, and a unified backend FAIL are all blocking. The job id is
  //    only a pointer; the sign endpoint independently loads and embeds the
  //    durable server report, so this browser cache never grants authority.
  if (
    draft.fleetAcceptance.jobId == null ||
    draft.fleetAcceptance.status !== "pass"
  ) {
    return {
      ok: false,
      reason:
        draft.fleetAcceptance.status === "fail"
          ? `Fleet Acceptance unified verdict is FAIL (${draft.fleetAcceptance.failedCells} failed cell(s)). Resolve CEP/success-rate failures before signing.`
          : `Fleet Acceptance is ${draft.fleetAcceptance.status}; a durable backend PASS is required before signing.`,
    };
  }

  return { ok: true };
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 1.9 — `vehicle` ApprovalGate validator (J-R7.RULE50.4)
// ─────────────────────────────────────────────────────────────────────────────
/**
 * Rejects the vehicle sign when the draft is structurally incomplete —
 * the airframe the whole certification chain is built on must at least
 * carry a broad vehicle class, a positive-geometry frame, >=1 stage,
 * authored physical authority (or sealed catalog lineage) for propulsion,
 * mass/CG/inertia, aerodynamics, and thermal protection. Coast / spacer
 * stages legitimately carry no powered propulsion. This is a browser
 * preflight mirror; `vehicles.py::_check_completeness` is authoritative and
 * the generic approval endpoint cannot approve vehicles.
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-003 Rule #50 Rule #18
 */
export function validateVehicleSignOff(
  payload: unknown,
): WorkflowGateValidatorResult {
  const draft = payload as VehicleDraft | null | undefined;
  if (draft == null) return { ok: false, reason: "No vehicle draft." };
  if (draft.name.trim().length === 0) {
    return { ok: false, reason: "Vehicle name is required before signing." };
  }
  if (draft.family == null) {
    return {
      ok: false,
      reason:
        "Vehicle class not selected — pick one of the four Page 1.0 class cards before signing.",
    };
  }
  if (draft.missionClass == null) {
    return {
      ok: false,
      reason: "Mission class not selected — complete Page 1.1 before signing.",
    };
  }
  const frame = draft.frame;
  if (frame == null) {
    return {
      ok: false,
      reason: "Frame geometry not authored — complete Page 1.2 before signing.",
    };
  }
  if (
    !(typeof frame.length_m === "number" && frame.length_m > 0) ||
    !(typeof frame.diameter_m === "number" && frame.diameter_m > 0)
  ) {
    return {
      ok: false,
      reason: `Frame length/diameter must be positive (length=${frame.length_m} m, diameter=${frame.diameter_m} m). Fix Page 1.2.`,
    };
  }
  const stages = Array.isArray(draft.stages) ? draft.stages : [];
  if (stages.length === 0) {
    return {
      ok: false,
      reason:
        "No stages defined — add at least one stage on Page 1.3 before signing.",
    };
  }
  const hasCatalogMassBacking =
    (draft.physicsLineage?.kind ?? "scratch") !== "scratch" ||
    draft.cloneSource != null;
  for (const s of stages) {
    const unpowered = isStageUnpowered(s);
    if (
      !unpowered &&
      (s.propulsion == null || isStagePropulsionDefault(s.propulsion)) &&
      !hasCatalogMassBacking
    ) {
      return {
        ok: false,
        reason: `Stage ${s.index ?? "?"} ("${s.name ?? "unnamed"}") has no authored propulsion — complete Page 1.3 or mark it coast/spacer.`,
      };
    }
    if (
      (s.finLocation === "canard" || s.finLocation === "both") &&
      s.canardGeom == null
    ) {
      return {
        ok: false,
        reason: `Stage ${s.index ?? "?"} ("${s.name ?? "unnamed"}") uses canards but has no canard geometry.`,
      };
    }
    const massReady =
      stages.length === 1
        ? draft.massProperties != null || hasCatalogMassBacking
        : isStageMassComplete(s, hasCatalogMassBacking) ||
          hasCatalogMassBacking;
    if (!massReady) {
      return {
        ok: false,
        reason: `Stage ${s.index ?? "?"} ("${s.name ?? "unnamed"}") has no complete mass/CG/inertia authority.`,
      };
    }
    if (
      s.aerodynamics == null &&
      draft.aerodynamics == null &&
      !hasCatalogMassBacking
    ) {
      return {
        ok: false,
        reason: `Stage ${s.index ?? "?"} ("${s.name ?? "unnamed"}") has no aerodynamic configuration.`,
      };
    }
    if (s.thermal == null && draft.thermal == null && !hasCatalogMassBacking) {
      return {
        ok: false,
        reason: `Stage ${s.index ?? "?"} ("${s.name ?? "unnamed"}") has no thermal-protection configuration.`,
      };
    }
  }
  return { ok: true };
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 1.9 — vehicle physics-feasibility gate (J-GAP10, Rule #50)
// ─────────────────────────────────────────────────────────────────────────────
/**
 * QEnvelopeVerdict.Danger — mirrors `web/src/lib/wasm/types.ts` (0 Safe,
 * 1 Marginal, 2 Danger, 3 NotEvaluated). Duplicated as a bare constant so
 * this pure validator has no WASM-types import (keeps it dependency-free +
 * bit-deterministic like the rest of the module).
 */
export const Q_ENVELOPE_VERDICT_DANGER = 2;
export const Q_ENVELOPE_VERDICT_NOT_EVALUATED = 3;

/**
 * The design-time physics verdicts Page 1.9 already computes via WASM
 * (`jihad::design::compute_control_authority` + `evaluate_q_envelope`).
 * Fields remain optional/nullable because computation is asynchronous, but
 * the validator treats absence as pending evidence and fails closed. The C++
 * `maneuvering_margin` is clamped to [0, 1]; the "−180 %" the operator sees
 * is `qMarginRatio` (peak q̄ ≈ 2.8× the structural ceiling ⇒ DANGER).
 */
export interface VehicleAuthorityVerdict {
  /** ControlAuthorityResult.maneuvering_margin (clamped [0, 1]). */
  maneuveringMargin?: number | null;
  /** ControlAuthorityResult.authority_saturated (|δ_trim| over the fin limit). */
  authoritySaturated?: boolean | null;
  /** QEnvelopeResult.verdict (numeric enum). */
  qVerdict?: number | null;
  /** QEnvelopeResult.margin_ratio ((q_threshold − max_q) / q_threshold). */
  qMarginRatio?: number | null;
  /** Worst displayed static-margin band from the same CP/CG values. */
  staticStabilityBand?:
    | "unstable"
    | "marginal"
    | "ok"
    | "high"
    | "over-stable"
    | "unknown"
    | null;
}

/**
 * J-GAP10 (Rule #50 physics-feasibility on the VEHICLE sign) — rejects the
 * seal when the design-time physics the review already renders says the
 * airframe is unflyable:
 *
 *   1. **Max-Q envelope DANGER** — peak dynamic pressure exceeds the selected
 *      structural class ceiling (the −180 %-margin card). A structurally-
 *      doomed airframe must not seal the certification chain.
 *   2. **Control authority SATURATED** — the trim fin deflection at max-Q
 *      exceeds the mechanical limit, so the autopilot cannot even hold the
 *      design AoA (the red saturation banner on the card).
 *   3. **Zero maneuvering margin** — a defensive backstop (the C++ value is
 *      clamped ≥ 0, and 0 coincides with full saturation, but keep the guard
 *      so a future un-clamped source is still caught).
 *
 * Static-stability classification is deliberately not a vehicle-sign blocker.
 * A known `unstable`, `marginal`, `high`, or `over-stable` result describes the
 * airframe the operator is sealing; Rule #18 consumes that classification in
 * Stage 3 to constrain the controller choice.  Only a missing/unknown result is
 * blocked here because then the signed vehicle would lack the evidence needed
 * by that downstream compatibility gate.
 *
 * Pre-fix these two cards appeared only AFTER the operator could click Sign,
 * and the gate never read them, so a −180 %-Max-Q airframe sealed with an
 * all-green CTA. This is a PURE function of the verdict summary the page hands
 * it (Rule #20) — no WASM, no reactivity — so every branch is unit-testable.
 * Composed with the structural `validateVehicleSignOff` in
 * `Page19Review.vue::vehicleSignGateValidator` (the same pattern Page 2.10 uses
 * to compose the completion-ratio gate). The verdicts are design-time
 * ESTIMATES kept out of the signed schema, so this is client-side fast
 * feedback; the AUTHORITATIVE physics gate is the Stage-4 run
 * (`isSimulateRunSignable`, server-mirrored).
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-003 Rule #50 Rule #34
 */
export function validateVehicleControlAuthority(
  verdict: VehicleAuthorityVerdict | null | undefined,
): WorkflowGateValidatorResult {
  if (verdict == null) {
    return {
      ok: false,
      reason:
        "Vehicle physics evidence has not been computed yet. Wait for static stability, Max-Q, and control authority before signing.",
    };
  }
  const qVerdict = verdict.qVerdict;
  if (qVerdict == null || qVerdict === Q_ENVELOPE_VERDICT_NOT_EVALUATED) {
    return {
      ok: false,
      reason:
        "Max-Q envelope has not been evaluated. Wait for the design calculation before signing.",
    };
  }
  if (typeof qVerdict !== "number" || !Number.isInteger(qVerdict)) {
    return {
      ok: false,
      reason:
        "Max-Q envelope returned a non-numeric verdict. Refusing to sign " +
        "until the WASM calculation contract is repaired.",
    };
  }
  if (qVerdict === 1) {
    const pct =
      typeof verdict.qMarginRatio === "number" &&
      Number.isFinite(verdict.qMarginRatio)
        ? ` (${(verdict.qMarginRatio * 100).toFixed(0)}% margin)`
        : "";
    return {
      ok: false,
      reason:
        `Max-Q envelope is MARGINAL${pct}. Resolve the pressure ` +
        `margin before signing.`,
    };
  }
  if (qVerdict === Q_ENVELOPE_VERDICT_DANGER) {
    const pct =
      typeof verdict.qMarginRatio === "number" &&
      Number.isFinite(verdict.qMarginRatio)
        ? ` (${(verdict.qMarginRatio * 100).toFixed(0)}% margin)`
        : "";
    return {
      ok: false,
      reason:
        `Max-Q envelope verdict is DANGER${pct} — peak dynamic pressure ` +
        `exceeds the selected structural-class ceiling. Lower max-Q ` +
        `(loft / thrust / launch angle) or pick a stronger structural class ` +
        `before signing.`,
    };
  }
  if (qVerdict !== 0) {
    return {
      ok: false,
      reason:
        `Max-Q envelope returned an unknown verdict (${qVerdict}). ` +
        `Refusing to sign until the calculation contract is repaired.`,
    };
  }
  if (
    verdict.authoritySaturated == null ||
    verdict.maneuveringMargin == null ||
    !Number.isFinite(verdict.maneuveringMargin)
  ) {
    return {
      ok: false,
      reason:
        "Control-authority calculation has not produced a complete result. Wait for it before signing.",
    };
  }
  if (verdict.authoritySaturated === true) {
    return {
      ok: false,
      reason:
        `Control authority is SATURATED — the trim fin deflection at max-Q ` +
        `exceeds the mechanical limit, so the autopilot cannot hold the ` +
        `design angle of attack. Enlarge the fins or lower max-Q before signing.`,
    };
  }
  if (
    typeof verdict.maneuveringMargin === "number" &&
    Number.isFinite(verdict.maneuveringMargin) &&
    verdict.maneuveringMargin <= 0
  ) {
    return {
      ok: false,
      reason:
        `Maneuvering margin is 0% — no fin authority remains after trim at ` +
        `max-Q. Enlarge the fins or lower max-Q before signing.`,
    };
  }
  if (
    verdict.staticStabilityBand == null ||
    verdict.staticStabilityBand === "unknown"
  ) {
    return {
      ok: false,
      reason:
        "Static-stability judgment is unavailable. Wait for both full and dry loading results before signing.",
    };
  }
  return { ok: true };
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 2.10 — `mission` ApprovalGate validator (J-R7.RULE50.5)
// ─────────────────────────────────────────────────────────────────────────────
/**
 * Validate an explicitly adopted Page 2.9 reference.
 *
 * Reference generation/adoption is optional for a mission. Absence of every
 * active-reference field is an intentional opt-out and must not block signing.
 * Once any active field is present, however, the adoption tuple must be
 * complete; the backend then performs the authoritative artifact verification.
 */
export function missionReferenceReason(trajectory: unknown): string | null {
  if (trajectory == null || typeof trajectory !== "object") {
    return null;
  }
  const t = trajectory as Record<string, unknown>;
  const activeValues = [
    t.activeGncReferenceHash,
    t.activeGncReferenceCaseId,
    t.activeGncReferenceMissionSha256,
    t.activeGncReferenceRuntimeAcceptance,
  ];
  if (activeValues.every((value) => value == null)) {
    return null;
  }
  const hashes = [t.activeGncReferenceHash, t.activeGncReferenceMissionSha256];
  const hasHashes = hashes.every(
    (value) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value),
  );
  if (
    !hasHashes ||
    typeof t.activeGncReferenceCaseId !== "string" ||
    t.activeGncReferenceCaseId.length === 0 ||
    t.activeGncReferenceRuntimeAcceptance == null ||
    typeof t.activeGncReferenceRuntimeAcceptance !== "object"
  ) {
    return "An active GNC reference was selected, but its adoption identity is incomplete. Re-adopt the current reference on Page 2.9 or clear the active reference before signing.";
  }
  return null;
}

/**
 * Rejects the mission sign when the engagement is under-specified: a
 * regime, a launch site, a target type, and success criteria are
 * mandatory; a concrete target spec is required for every regime EXCEPT
 * a `none` target (data-collection sorties legitimately have no target).
 * Adapted to the real `SimulationScenarioDraft` shape (`@/types/simulationScenario`). This is
 * the CONTENT gate; Page 2.10 also composes the pre-existing
 * completion-ratio acknowledgement gate (J-R7.RULE82.MISSIONS).
 *
 * The final branch validates the immutable generated reference only after the
 * operator explicitly adopts one for GNC. No adoption is a valid mission
 * configuration. Mirrored server-side in `approvals._check_mission_signable`
 * and enforced again at record freeze in `missions.sign_mission` (Rule #14
 * parity).
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-004 Rule #50
 */
export function validateMissionSignOff(
  payload: unknown,
): WorkflowGateValidatorResult {
  const draft = payload as SimulationScenarioDraft | null | undefined;
  if (draft == null) return { ok: false, reason: "No mission draft." };
  if (draft.missionType == null) {
    return {
      ok: false,
      reason:
        "Mission regime not selected — pick one on Page 2.1 before signing.",
    };
  }
  if (draft.launchSite == null) {
    return {
      ok: false,
      reason:
        "Launch site not authored — set launch latitude/longitude/altitude before signing.",
    };
  }
  if (draft.targetType == null) {
    return {
      ok: false,
      reason:
        "Target type not selected — choose one on Page 2.1/2.4 before signing.",
    };
  }
  if (!isTargetTypeCompatible(draft.missionType, draft.targetType)) {
    return {
      ok: false,
      reason:
        `Target type "${draft.targetType}" is not valid for a ` +
        `"${draft.missionType}" mission — correct it on Page 2.4.`,
    };
  }
  // A `none` target (data-collection regime) legitimately carries no
  // target spec; every other regime requires a concrete target.
  if (draft.targetType !== "none" && draft.target == null) {
    return {
      ok: false,
      reason:
        "Engagement target not authored — complete the target page before signing.",
    };
  }
  if (
    draft.targetType !== "none" &&
    draft.target != null &&
    draft.target.type !== draft.targetType
  ) {
    return {
      ok: false,
      reason:
        `Target discriminator "${draft.target.type}" does not match ` +
        `the selected target type "${draft.targetType}". Re-open Page 2.5.`,
    };
  }
  if (
    draft.targetType === "stationary" &&
    draft.target?.type === "stationary"
  ) {
    if (
      typeof draft.target.radius_m !== "number" ||
      !Number.isFinite(draft.target.radius_m) ||
      draft.target.radius_m <= 0
    ) {
      return {
        ok: false,
        reason:
          "Stationary target radius must be greater than 0 m before signing — correct it on Page 2.5.",
      };
    }
    if (
      typeof draft.target.cep_m !== "number" ||
      !Number.isFinite(draft.target.cep_m) ||
      draft.target.cep_m <= 0
    ) {
      return {
        ok: false,
        reason:
          "Stationary target CEP requirement must be greater than 0 m before signing — correct it on Page 2.5.",
      };
    }
  }
  if (draft.success == null) {
    return {
      ok: false,
      reason:
        "Success criteria not authored — complete the success page before signing.",
    };
  }
  const referenceReason = missionReferenceReason(draft.trajectory);
  if (referenceReason) {
    return { ok: false, reason: referenceReason };
  }
  return { ok: true };
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 3.7 — `gnc` ApprovalGate validator (J-R7.RULE50.6)
// ─────────────────────────────────────────────────────────────────────────────
/**
 * Rejects the GNC sign when any required algorithm section or the logical
 * discrete-command design is unauthored. nav/control/allocation
 * each carry a `.backend` enum id; guidance is authored as a `program`
 * (the legacy `perPhase` schedule is a deprecated tombstone, J-GNC-FP
 * §6.1), so the gate only requires the guidance SECTION to be present.
 * Adapted to the real `GncDraft` shape (`@/types/gnc`).
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-005 Rule #50 Rule #18
 */
export function validateGncSignOff(
  payload: unknown,
): WorkflowGateValidatorResult {
  const draft = payload as GncDraft | null | undefined;
  if (draft == null) return { ok: false, reason: "No GNC draft." };
  const fusedReserve = draft.gncMode === "fused-reserve";
  if (draft.navigation == null || draft.navigation.backend == null) {
    return {
      ok: false,
      reason:
        "Navigation backend not selected — choose one on Page 3.2 before signing.",
    };
  }
  const navDims = GNC_NAV_PERSIST_DIMS[draft.navigation.backend];
  if (navDims != null) {
    const [needQ, needR] = navDims;
    if (!hasFiniteArrayLength(draft.navigation.q, needQ)) {
      return {
        ok: false,
        reason:
          `Navigation ${draft.navigation.backend} design Q must contain ` +
          `${needQ} finite entries before signing.`,
      };
    }
    if (!hasFiniteArrayLength(draft.navigation.r, needR)) {
      return {
        ok: false,
        reason:
          `Navigation ${draft.navigation.backend} design R must contain ` +
          `${needR} finite entries before signing.`,
      };
    }
  }
  if (!fusedReserve && draft.guidance == null) {
    return {
      ok: false,
      reason:
        "Guidance not authored — configure the guidance program on Page 3.5 before signing.",
    };
  }
  if (
    !fusedReserve &&
    (draft.control == null || draft.control.backend == null)
  ) {
    return {
      ok: false,
      reason:
        "Control backend not selected — choose one on Page 3.4 before signing.",
    };
  }
  if (!fusedReserve && !hasControlGains(draft.control)) {
    return {
      ok: false,
      reason:
        "Control fallback gains are missing — choose a control backend " +
        "again or apply the catalog recommendation before signing.",
    };
  }
  if (
    !fusedReserve &&
    (draft.allocation == null || draft.allocation.backend == null)
  ) {
    return {
      ok: false,
      reason:
        "Allocation backend not selected — choose one on Page 3.6 before signing.",
    };
  }
  if (draft.discreteCommands == null) {
    return {
      ok: false,
      reason:
        "Discrete commands not configured — review stage separation and next-stage ignition before signing.",
    };
  }
  return { ok: true };
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 6 — `hardware` ApprovalGate identity validator
// ─────────────────────────────────────────────────────────────────────────────
/**
 * The browser does not reproduce Stage-6 readiness rules. Validation, current
 * hardware evidence, materialization/build identity, and signing are owned by
 * the durable HardwareConfigurationV2 service. This gate checks only that the
 * ApprovalGate snapshot has the exact identity tuple the backend will resolve
 * again against its signed record. Browser-local hardware state is rejected.
 *
 * @req Rule #3 Rule #23 Rule #50 Rule #67 Rule #71
 */
export function validateHardwareSignOff(
  payload: unknown,
): WorkflowGateValidatorResult {
  // Generated from the same declarative contract consumed by the server.
  // Keep this wrapper as the stable ApprovalGate import surface; the identity,
  // finding, and waiver rules themselves are not handwritten here.
  return validateHardwareApprovalPayload(payload);
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 7.5 — `validate` ApprovalGate validator (J-R7.RULE50.8)
// ─────────────────────────────────────────────────────────────────────────────
/** Canonical Stage-7 probe ids — closed set of 4 (mirrors `ValidateDraft.suites`). */
const VALIDATE_PROBES_CANONICAL: readonly ProbeId[] = Object.freeze([
  "sensor_calibration",
  "actuator_latency",
  "power_budget",
  "telemetry_link",
]);

/**
 * Rejects the validate sign unless an aggregate run finished PASS and
 * every one of the 4 probes individually passed. `ValidateDraft` mirrors
 * `VerifyDraft` (aggregate job id + overall status + per-probe suites),
 * so this validator mirrors `isVerifyReportSignable` minus the Rule #75
 * chain-link (validate has no separate cryptographic sign button).
 *
 * @req SR-DSN-WORKFLOW-GATE-VALIDATOR-007 Rule #50
 */
export function validateValidateSignOff(
  payload: unknown,
): WorkflowGateValidatorResult {
  const draft = payload as ValidateDraft | null | undefined;
  if (draft == null) return { ok: false, reason: "No validate draft." };
  if (draft.lastAggregateJobId == null) {
    return {
      ok: false,
      reason:
        "No validate run yet. Run all 4 probes first, then re-acknowledge.",
    };
  }
  const aggregate = draft.lastOverallStatus;
  if (aggregate == null) {
    return {
      ok: false,
      reason:
        "Aggregate validate status not recorded — the run produced no overall verdict. Re-run before signing.",
    };
  }
  if (aggregate === "fail") {
    return {
      ok: false,
      reason:
        "Aggregate validate status is FAIL. Investigate the failing probe(s) + re-run before signing.",
    };
  }
  if (aggregate === "error") {
    return {
      ok: false,
      reason:
        "Aggregate validate status is ERROR (a probe crashed). Re-run after fixing the underlying error.",
    };
  }
  if (aggregate === "skip") {
    return {
      ok: false,
      reason:
        "Aggregate validate status is SKIP. The probes never ran — re-run all 4 before signing.",
    };
  }
  if (aggregate !== "pass") {
    return {
      ok: false,
      reason: `Aggregate validate status is "${aggregate}" — only "pass" can sign the certification chain.`,
    };
  }
  for (const id of VALIDATE_PROBES_CANONICAL) {
    const probe = draft.suites?.[id];
    if (probe === undefined) {
      return {
        ok: false,
        reason: `Validate draft is missing the "${id}" probe entry — the wire shape is broken; reload the page.`,
      };
    }
    const status = probe.status;
    if (status === "fail") {
      return {
        ok: false,
        reason: `Probe "${id}" status is FAIL (${probe.failed} failed). Fix the cause + re-run before signing.`,
      };
    }
    if (status === "error") {
      return {
        ok: false,
        reason: `Probe "${id}" status is ERROR (execution crashed). Investigate + re-run.`,
      };
    }
    if (status === "idle" || status === "running") {
      return {
        ok: false,
        reason: `Probe "${id}" status is "${status}" — every probe must finish PASS before signing. Re-run all 4 if needed.`,
      };
    }
    if (status === "skip") {
      return {
        ok: false,
        reason: `Probe "${id}" status is SKIP — every certification probe must run before signing. Remove the skip + re-run.`,
      };
    }
  }
  return { ok: true };
}
