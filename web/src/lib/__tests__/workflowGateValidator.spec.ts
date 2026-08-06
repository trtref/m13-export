/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Rule #50 validator unit tests — D5 founding closure.
 *
 * Each branch of `isSimulateRunSignable` is exercised with a
 * synthetic minimal draft so the test asserts the EXACT rule the
 * branch enforces. The same matrix exists on the Python side
 * (`py_glue/tests/test_approvals_rule50.py`) so the cross-language
 * parity holds (Rule #14).
 */
import { describe, expect, it } from "vitest";
import {
  JACKSON_GAIN_MARGIN_DB_MIN,
  JACKSON_PHASE_MARGIN_DEG_MIN,
  isSimulateRunSignable,
  isVerifyReportSignable,
  validateVehicleSignOff,
  validateVehicleControlAuthority,
  validateMissionSignOff,
  validateGncSignOff,
  validateHardwareSignOff,
  validateValidateSignOff,
} from "../workflowGateValidator";
import { SOURCE_TAG } from "@/lib/runSourceTag";
import { HARDWARE_APPROVAL_PARITY_CORPUS } from "@/lib/hardwareApprovalGate.generated";
import type { SimDraft } from "@/types/sim";
import type { SuiteId, SuiteStatus, VerifyDraft } from "@/types/verify";
import { freshSuiteResult, freshVerifyDraft } from "@/types/verify";

// J-EXPERT-D6.RULE90 (2026-06-05) — Rule #90 Origin-Stamp Integrity.
// Every real run produced by `/api/runs` writes `source: 1` into
// `verdict.kpis`. The test fixtures pre-Rule-90 omitted the field
// entirely; the gate silently accepted them because the only check
// was `if (source === 0) reject` (treating "missing" as "not mock"
// which is wrong — missing should be "untrusted"). Rule #90 closed
// the gap: missing source now rejects with "unknown / missing". The
// fixtures inject `source: REAL_BACKEND` by default so each test
// asserts the rule its name claims (envelope violation, g-load violation,
// Jackson margin, fidelity caveat). The dedicated source-tag tests
// override `source` explicitly (mock-preview, WASM-live, missing).
function makeDraft(verdict: unknown): SimDraft {
  // Cast loosely — SimDraft has many fields the validator never reads.
  // The validator only touches `.verdict.*`.
  if (verdict && typeof verdict === "object") {
    const v = verdict as {
      kpis?: Record<string, unknown> | null;
      strictPhysicsCheck?: boolean;
    };
    const kpis = (v.kpis ?? {}) as Record<string, unknown>;
    // Only inject the default stamp when the test fixture has NOT
    // supplied one. Tests that exercise the source-tag branches
    // (mock-preview / WASM-live / missing) set `source` explicitly
    // and that explicit value wins.
    if (!("source" in kpis)) {
      v.kpis = { ...kpis, source: SOURCE_TAG.REAL_BACKEND };
    }
    if (!("strictPhysicsCheck" in v)) v.strictPhysicsCheck = true;
  }
  return { verdict } as unknown as SimDraft;
}

describe("isSimulateRunSignable — Rule #50 validator", () => {
  it("rejects when draft is null", () => {
    const res = isSimulateRunSignable(null);
    expect(res.ok).toBe(false);
    expect(res.reason).toBe("No simulation draft.");
  });

  it("rejects when verdict is missing", () => {
    const res = isSimulateRunSignable(makeDraft(null));
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/run Page 4\.1 first/i);
  });

  it("rejects a cancelled simulation request with its reason", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "cancelled",
        kpis: { cancellation_reason: "operator_cancelled" },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/cancelled \(operator_cancelled\)/i);
  });

  it("rejects a cancelled simulation request without a reason", () => {
    const res = isSimulateRunSignable(
      makeDraft({ status: "cancelled", kpis: {} }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/^Simulation request was cancelled\. /);
  });

  it("rejects failed run with the error message echoed", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "fail",
        error: "HTTP 503 from /api/runs",
        kpis: {},
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/FAILED: HTTP 503/);
  });

  it("rejects a backend pass that did not run strict physics", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        strictPhysicsCheck: false,
        kpis: { source: SOURCE_TAG.REAL_BACKEND },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/strict physics mode/i);
  });

  it("rejects mock-preview run (kpis.source === 0)", () => {
    const res = isSimulateRunSignable(
      makeDraft({ status: "pass", kpis: { source: SOURCE_TAG.MOCK_PREVIEW } }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/Mock preview run/);
  });

  // J-EXPERT-D6.RULE90 (2026-06-05) — Rule #90 Origin-Stamp Integrity
  // F-EXPERT-D6 founding-instance regression. Pre-Rule-90 the gate
  // accepted `source: 1` (REAL_BACKEND) values that had been overwritten
  // by `Cinema::handleCrashSave` with WASM default-factory KPIs. The
  // fix introduced SOURCE_TAG.WASM_LIVE (2) which the handler now
  // stamps explicitly; the gate rejects with a Rule #90-specific
  // remediation pointing the operator to /api/runs.
  it("rejects Cinema crash save (kpis.source === WASM_LIVE) — F-EXPERT-D6", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: {
          source: SOURCE_TAG.WASM_LIVE,
          apogee_m: 15000, // WASM default-factory value, NOT the operator's vehicle
          max_q_pa: 28000,
        },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/Cinema crash save/);
    expect(res.reason).toMatch(/WASM/i);
    expect(res.reason).toMatch(/api\/runs/);
  });

  it("rejects imported external replay even when its verdict status is pass", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: { source: SOURCE_TAG.EXTERNAL_REPLAY, apogee_m: 4321 },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/External recording replay/);
    expect(res.reason).toMatch(/not a fresh \/api\/runs result/);
  });

  it("rejects when kpis.source is missing entirely (untrusted)", () => {
    // The dedicated branch — we bypass `makeDraft`'s auto-inject by
    // building the verdict object directly so the field is genuinely
    // absent. This used to silently pass (no `source: 0` → not mock →
    // signable) which is exactly the F-EXPERT-D6 silent-acceptance gap.
    const draft = {
      verdict: { status: "pass", strictPhysicsCheck: true, kpis: {} },
    } as unknown as SimDraft;
    const res = isSimulateRunSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/unknown \/ missing/);
    expect(res.reason).toMatch(/api\/runs/);
  });

  it("rejects when kpis.source is a non-integer (parse-failure surfaced)", () => {
    const draft = {
      verdict: {
        status: "pass",
        strictPhysicsCheck: true,
        kpis: { source: "live" },
      },
    } as unknown as SimDraft;
    const res = isSimulateRunSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/unknown \/ missing/);
  });

  it("rejects when kpis.source is an unknown integer (closed-set enforcement)", () => {
    const draft = {
      verdict: {
        status: "pass",
        strictPhysicsCheck: true,
        kpis: { source: 99 },
      },
    } as unknown as SimDraft;
    const res = isSimulateRunSignable(draft);
    expect(res.ok).toBe(false);
    // 99 is not in SOURCE_TAG → readSourceTag returns null → "unknown / missing"
    expect(res.reason).toMatch(/unknown \/ missing/);
  });

  it("rejects a pass-status run with an envelope violation", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: {},
        envelope: { violated: true, violation_reason: "geofence_range" },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(
      /Envelope violation recorded \(geofence_range\)/,
    );
  });

  it("rejects a pass-status run with a g-load violation", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: {},
        gLoad: {
          violated: true,
          peak_g_load: 12.4,
          g_load_max_configured: 8.0,
        },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/peak 12\.4 g exceeded configured 8\.0 g/);
  });

  it("rejects sub-Jackson gain margin (4.2 dB < 6 dB) — the D5 scenario", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: { apogee_m: 8400, max_q_pa: 102000 },
        acceptance: { gain_margin_db: 4.2, phase_margin_deg: 45 },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toContain("Gain margin 4.20 dB");
    expect(res.reason).toContain(
      `Jackson §VII threshold ${JACKSON_GAIN_MARGIN_DB_MIN} dB`,
    );
  });

  it("rejects sub-Jackson phase margin (22° < 30°)", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: {},
        acceptance: { gain_margin_db: 8.5, phase_margin_deg: 22 },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toContain("Phase margin 22.0°");
    expect(res.reason).toContain(
      `Jackson §VII threshold ${JACKSON_PHASE_MARGIN_DEG_MIN}°`,
    );
  });

  it("rejects when LOS fidelity caveat is set", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: { los_fidelity: "truth_rate" },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toContain('LOS fidelity caveat active ("truth_rate")');
  });

  it("rejects when maneuver fidelity caveat is set", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: { maneuver_fidelity: "truth_target_accel" },
      }),
    );
    expect(res.ok).toBe(false);
    expect(res.reason).toContain(
      'Maneuver fidelity caveat active ("truth_target_accel")',
    );
  });

  it("accepts a clean pass run with margins above Jackson §VII", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: { apogee_m: 8400 },
        acceptance: { gain_margin_db: 8.5, phase_margin_deg: 45 },
      }),
    );
    expect(res.ok).toBe(true);
    expect(res.reason).toBeUndefined();
  });

  it("accepts pass when acceptance sidecar is missing (open-loop ballistic)", () => {
    // Rule #36: don't fabricate a fail when the sidecar is unavailable —
    // pre-fix the gate happily signed regardless. The validator should
    // accept here because the OTHER gates (status, envelope, fidelity)
    // all pass.
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: { apogee_m: 8400 },
        // no .acceptance sidecar at all
      }),
    );
    expect(res.ok).toBe(true);
  });

  it("accepts pass when acceptance margins are exactly at the Jackson threshold", () => {
    const res = isSimulateRunSignable(
      makeDraft({
        status: "pass",
        kpis: {},
        acceptance: {
          gain_margin_db: JACKSON_GAIN_MARGIN_DB_MIN,
          phase_margin_deg: JACKSON_PHASE_MARGIN_DEG_MIN,
        },
      }),
    );
    expect(res.ok).toBe(true);
  });
});

// ─────────────────────────────────────────────────────────────────────────────
// J-PIPELINE.G2-VERIFY-VALIDATOR — Rule #50 Stage-5 ApprovalGate validator
// ─────────────────────────────────────────────────────────────────────────────
//
// Pre-fix Page55Review.vue mounted <ApprovalGate stage-id="verify" ...>
// WITHOUT a `:validator` prop. The default unconditional pass meant the
// operator could approve a verify report where ALL 4 suites were `idle`
// (never ran). The audit chain captured a verbatim approval over the
// payload `{ suites: { property: {status:'idle',...}, ... } }` — F50
// catastrophic. The reviewer reading the audit chain months later
// trusts the approval row + the verify had never actually run.
//
// These 12 tests cover:
//   * Pre-conditions (null draft, no aggregate run, aggregate not pass)
//   * Per-suite cross-check (one suite fail / error / idle / running / skip)
//   * Wire-shape integrity (missing suite slot)
//   * Rule #75 G1 chain link (lastSignedHash null after passing suites)
//   * Happy path (every gate satisfied)
//
// Each rejection asserts the reason text so a regression that loosens
// any gate trips the contract immediately.

/** Build a passing verify draft baseline that satisfies every Rule #50
 * gate EXCEPT the one the test is exercising. Tests mutate this then
 * call the validator to assert the specific rejection (or accept). */
function makePassingVerifyDraft(): VerifyDraft {
  const draft = freshVerifyDraft();
  draft.createdAt = "2026-06-05T18:00:00Z";
  draft.lastAggregateJobId = "job-pass-001";
  draft.lastOverallStatus = "pass";
  draft.lastAuditId = "audit-001";
  draft.lastSignedAt = 1717610000;
  draft.lastSignedBy = "operator-x";
  draft.lastSignedHash = "a".repeat(64);
  draft.fleetAcceptance = {
    jobId: "fleet-pass-001",
    status: "pass",
    failedCells: 0,
    error: null,
  };
  const ids: SuiteId[] = ["property", "differential", "sentinel", "sanitizer"];
  for (const id of ids) {
    draft.suites[id] = {
      ...freshSuiteResult(),
      status: "pass",
      total: 1,
      passed: 1,
      failed: 0,
      durationSec: 1.2,
      startedAt: "2026-06-05T17:55:00Z",
      endedAt: "2026-06-05T17:55:01Z",
      note: "all green",
      jobId: "job-pass-001",
    };
  }
  return draft;
}

describe("isVerifyReportSignable — Rule #50 Stage-5 validator", () => {
  it("rejects when draft is null", () => {
    const res = isVerifyReportSignable(null);
    expect(res.ok).toBe(false);
    expect(res.reason).toBe("No verify draft.");
  });

  it("rejects when no aggregate run has happened (the F50 founding scenario)", () => {
    // The catastrophic scenario verbatim: operator opens Page 5.5,
    // never clicks "Run all suites", lastAggregateJobId stays null,
    // suites stay idle. Pre-fix the gate signed the idle payload.
    const draft = freshVerifyDraft();
    expect(draft.lastAggregateJobId).toBeNull();
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/no verify run yet/i);
    expect(res.reason).toMatch(/run all suites/i);
  });

  it("rejects when aggregate status is fail", () => {
    const draft = makePassingVerifyDraft();
    draft.lastOverallStatus = "fail";
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/aggregate verify status is fail/i);
  });

  it("rejects when aggregate status is error (orchestrator crash)", () => {
    const draft = makePassingVerifyDraft();
    draft.lastOverallStatus = "error";
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/aggregate verify status is error/i);
    expect(res.reason).toMatch(/orchestrator/i);
  });

  it("rejects when aggregate status is skip", () => {
    const draft = makePassingVerifyDraft();
    draft.lastOverallStatus = "skip";
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/aggregate verify status is skip/i);
  });

  it("rejects when one suite locally reports fail despite a pass aggregate (defensive cross-check)", () => {
    // Defensive — backend says pass, local cache says fail. Operator's
    // page is stale or the wire shape is corrupted; refuse rather than
    // trust the optimistic aggregate.
    const draft = makePassingVerifyDraft();
    draft.suites.property = {
      ...draft.suites.property,
      status: "fail",
      failed: 3,
    };
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/suite "property" status is fail/i);
    expect(res.reason).toMatch(/3 failed/i);
  });

  it("rejects when one suite is still idle / running (incomplete run)", () => {
    const draft = makePassingVerifyDraft();
    draft.suites.sanitizer = {
      ...draft.suites.sanitizer,
      status: "idle",
    };
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/suite "sanitizer" status is "idle"/i);
  });

  it("rejects when one suite has skip status (registry rule #2)", () => {
    const draft = makePassingVerifyDraft();
    draft.suites.differential = {
      ...draft.suites.differential,
      status: "skip",
    };
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/suite "differential" status is skip/i);
    expect(res.reason).toMatch(/every certification suite must run/i);
  });

  it("rejects when the wire shape is missing a canonical suite slot", () => {
    // Catches a future bug where the schema drift drops a slot. Pre-fix
    // the validator would have happily approved 3 suites without
    // noticing the 4th went missing.
    const draft = makePassingVerifyDraft();
    delete (draft.suites as Record<string, unknown>).sentinel;
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/missing the "sentinel" suite entry/i);
    expect(res.reason).toMatch(/wire shape is broken/i);
  });

  it("rejects when verify report has not been cryptographically signed (Rule #75 G1 link)", () => {
    // The 4 suites pass, but the operator never clicked the "Sign
    // verify report" button. Without that Ed25519 signature no later
    // qualification authority or FlightRelease can cite the report. Surface
    // here so the operator doesn't waste an audit row.
    const draft = makePassingVerifyDraft();
    draft.lastSignedHash = null;
    draft.lastSignedAt = null;
    draft.lastSignedBy = null;
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/has not been cryptographically signed/i);
    expect(res.reason).toMatch(/sign verify report/i);
    expect(res.reason).toMatch(/rule #75/i);
  });

  it("accepts a fully passing + cryptographically signed verify draft", () => {
    const draft = makePassingVerifyDraft();
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(true);
    expect(res.reason).toBeUndefined();
  });

  it("rejects a durable unified Fleet FAIL", () => {
    const draft = makePassingVerifyDraft();
    draft.fleetAcceptance = {
      jobId: "fleet-fail-001",
      status: "fail",
      failedCells: 3,
      error: null,
    };
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/unified verdict is fail/i);
    expect(res.reason).toMatch(/3 failed cell/i);
  });

  it("accepts only a durable backend Fleet PASS", () => {
    const draft = makePassingVerifyDraft();
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(true);
    expect(res.reason).toBeUndefined();
  });

  it("rejects not_run instead of treating missing Fleet evidence as advisory", () => {
    const draft = makePassingVerifyDraft();
    draft.fleetAcceptance = {
      jobId: null,
      status: "not_run",
      failedCells: 0,
      error: null,
    };
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/durable backend pass is required/i);
  });

  it("rejects the F50 founding scenario verbatim (Page 5.5 → tick checkbox → click sign on idle)", () => {
    // End-to-end reproduction of the user-reported catastrophic gap:
    // freshVerifyDraft() = exactly what `useVerifyStore` exposes on
    // first page mount. Every check rejects so the gate can't sign.
    const draft = freshVerifyDraft();
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    // The FIRST rejection the operator hits is "no aggregate run yet"
    // — they click Run all suites, fix any failures, then come back.
    expect(res.reason).toMatch(/no verify run yet/i);
  });

  it("rejection ordering is stable — aggregate-fail surfaces before per-suite check", () => {
    // Order matters for the operator's mental model: the aggregate
    // (broadest signal) fires first so the operator doesn't get a
    // misleading per-suite hint when the orchestrator itself failed.
    const draft = makePassingVerifyDraft();
    draft.lastOverallStatus = "fail";
    // Even with a fail suite locally, the aggregate-fail message wins.
    draft.suites.property = {
      ...draft.suites.property,
      status: "fail",
      failed: 1,
    };
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/aggregate verify status is fail/i);
    expect(res.reason).not.toMatch(/suite "property"/i);
  });

  it("rejection ordering — per-suite check fires before the Rule #75 signed-hash check", () => {
    // A failing suite is a more fundamental gap than a missing G1
    // signature — surface it first so the operator fixes the root
    // cause, not the symptom.
    const draft = makePassingVerifyDraft();
    draft.lastSignedHash = null; // would trigger G1 reject
    draft.suites.differential = {
      ...draft.suites.differential,
      status: "fail",
      failed: 2,
    };
    const res = isVerifyReportSignable(draft);
    expect(res.ok).toBe(false);
    expect(res.reason).toMatch(/suite "differential" status is fail/i);
    expect(res.reason).not.toMatch(/cryptographically signed/i);
  });
});

// Silence unused-import for SuiteStatus (kept for future tests).
void (null as unknown as SuiteStatus);

// ─────────────────────────────────────────────────────────────────────────────
// J-R7.RULE50.3..9 — the remaining 6 stage validators + MissionLock.
// Mirror of py_glue/tests/test_approvals_rule50_stages.py (Rule #14).
// ─────────────────────────────────────────────────────────────────────────────
const validVehicle = () => ({
  name: "Approval contract vehicle",
  family: "ballistic_missile",
  missionClass: "single-stage",
  frame: { length_m: 5, diameter_m: 0.5 },
  physicsLineage: {
    kind: "scratch",
    representativeId: null,
    recordedAt: "",
  },
  stages: [
    {
      index: 1,
      name: "Booster",
      finLocation: "tail",
      propulsion: {
        name: "Booster",
        kind: "solid",
        dry_mass_kg: 600,
        propellant_mass_kg: 400,
        solid: {
          nominal_thrust_N: 20_000,
          isp_s: 250,
          burn_time_s: 20,
        },
      },
    },
  ],
  massProperties: { wet: { mass_kg: 1000 } },
  aerodynamics: { preset: "tactical-tail" },
  thermal: {},
});
const validMission = () => ({
  missionType: "ballistic",
  launchSite: { lat_deg: 15, lon_deg: 44, alt_m: 100 },
  targetType: "stationary",
  target: {
    type: "stationary",
    lat_deg: 16,
    lon_deg: 45,
    alt_m: 0,
    facility: "Aim point",
    radius_m: 50,
    cep_m: 10,
    tot_s: null,
  },
  trajectory: {
    activeGncReferenceHash: "a".repeat(64),
    activeGncReferenceCaseId: "mission_generated_reference",
    activeGncReferenceMissionSha256: "b".repeat(64),
    activeGncReferenceRuntimeAcceptance: {
      runtimeStatus: "accepted",
      verificationScope: "software_sil",
      hardwareValidationStatus: "hil_deferred",
    },
  },
  success: { successCriteria: "impact" },
});
const validGnc = () => ({
  navigation: {
    backend: "ekf15",
    q: Array.from({ length: 15 }, () => 0.001),
    r: Array.from({ length: 6 }, () => 1),
  },
  guidance: { program: { segments: [] } },
  control: {
    backend: "pid-cascade",
    gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
  },
  allocation: { backend: "fins" },
  discreteCommands: {
    schemaVersion: "m13.gnc-discrete-commands.v2",
    transitions: [],
  },
});
const validHardware = () => ({
  configurationId: "hwcfg-01",
  version: 7,
  configurationHash: "configuration-sha256",
  topologyFingerprint: "topology-sha256",
  signedHash: "signed-sha256",
});
const validValidate = () => ({
  lastAggregateJobId: "job-1",
  lastOverallStatus: "pass",
  suites: {
    sensor_calibration: { status: "pass" },
    actuator_latency: { status: "pass" },
    power_budget: { status: "pass" },
    telemetry_link: { status: "pass" },
  },
});

describe("validateVehicleSignOff", () => {
  it("accepts a complete vehicle draft", () => {
    expect(validateVehicleSignOff(validVehicle()).ok).toBe(true);
  });
  it("rejects null draft", () => {
    expect(validateVehicleSignOff(null).ok).toBe(false);
  });
  it("rejects missing family", () => {
    const r = validateVehicleSignOff({ ...validVehicle(), family: null });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/class/i);
  });
  it("rejects non-positive geometry", () => {
    const r = validateVehicleSignOff({
      ...validVehicle(),
      frame: { length_m: 0, diameter_m: 0.5 },
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/positive/i);
  });
  it("rejects a powered stage with no propulsion", () => {
    const r = validateVehicleSignOff({
      ...validVehicle(),
      stages: [{ index: 1, name: "B" }],
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/propulsion/i);
  });
  it("rejects a coast stage without runtime mass authority", () => {
    const r = validateVehicleSignOff({
      ...validVehicle(),
      massProperties: null,
      stages: [
        {
          ...validVehicle().stages[0],
          massProperties: validVehicle().massProperties,
        },
        {
          index: 2,
          name: "Coast",
          role: "coast",
          massProperties: validVehicle().massProperties,
        },
      ],
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/mass/i);
  });
});

describe("validateMissionSignOff", () => {
  it("accepts a complete mission draft", () => {
    expect(validateMissionSignOff(validMission()).ok).toBe(true);
  });
  it("rejects missing regime", () => {
    expect(
      validateMissionSignOff({ ...validMission(), missionType: null }).ok,
    ).toBe(false);
  });
  it("rejects missing target for a non-none type", () => {
    const r = validateMissionSignOff({ ...validMission(), target: null });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/target/i);
  });
  it("accepts a none target type with no target", () => {
    expect(
      validateMissionSignOff({
        ...validMission(),
        missionType: "data-collection",
        targetType: "none",
        target: null,
      }).ok,
    ).toBe(true);
  });
  it("rejects a target type that is incompatible with the mission regime", () => {
    const r = validateMissionSignOff({
      ...validMission(),
      missionType: "ballistic",
      targetType: "none",
      target: null,
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/not valid/i);
  });
  it.each([
    ["radius_m", 0],
    ["radius_m", Number.NaN],
    ["radius_m", Number.POSITIVE_INFINITY],
    ["cep_m", 0],
    ["cep_m", Number.NaN],
    ["cep_m", Number.POSITIVE_INFINITY],
  ] as const)("rejects stationary target %s=%s", (field, value) => {
    const base = validMission();
    const r = validateMissionSignOff({
      ...base,
      target: { ...base.target, [field]: value },
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/greater than 0/i);
  });
  it("rejects a target discriminator that differs from targetType", () => {
    const base = validMission();
    const r = validateMissionSignOff({
      ...base,
      target: { type: "moving" },
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/does not match/i);
  });
  it("rejects missing success criteria", () => {
    expect(
      validateMissionSignOff({ ...validMission(), success: null }).ok,
    ).toBe(false);
  });
  it("accepts a mission without a generated reference (optional opt-out)", () => {
    const r = validateMissionSignOff({
      ...validMission(),
      trajectory: null,
    });
    expect(r.ok).toBe(true);
  });
  it("accepts a generated candidate that was not adopted for GNC", () => {
    const r = validateMissionSignOff({
      ...validMission(),
      trajectory: {
        referenceTrajectoryCandidateHash: "a".repeat(64),
      },
    });
    expect(r.ok).toBe(true);
  });
  it("rejects an incomplete active reference identity", () => {
    const r = validateMissionSignOff({
      ...validMission(),
      trajectory: {
        activeGncReferenceHash: "a".repeat(64),
        activeGncReferenceCaseId: "mission_generated_reference",
      },
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/incomplete/i);
  });
});

// ─────────────────────────────────────────────────────────────────────────────
// J-GAP10 — vehicle physics-feasibility gate (Max-Q DANGER / control authority)
// ─────────────────────────────────────────────────────────────────────────────
describe("validateVehicleControlAuthority", () => {
  it("fails closed when the verdict summary is absent", () => {
    expect(validateVehicleControlAuthority(null).ok).toBe(false);
    expect(validateVehicleControlAuthority(undefined).ok).toBe(false);
  });
  it("accepts a healthy airframe", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0.6,
      authoritySaturated: false,
      qVerdict: 0, // Safe
      qMarginRatio: 0.4,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(true);
  });
  it("rejects a Max-Q DANGER verdict (the −180% margin card)", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0.6,
      authoritySaturated: false,
      qVerdict: 2, // Danger
      qMarginRatio: -1.8,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/max-q/i);
    expect(r.reason).toMatch(/-180%/);
  });
  it("rejects a saturated control authority", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0,
      authoritySaturated: true,
      qVerdict: 0,
      qMarginRatio: 0.1,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/saturat/i);
  });
  it("rejects a zero maneuvering margin defensively", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0,
      authoritySaturated: false,
      qVerdict: 0,
      qMarginRatio: 0.5,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/maneuvering margin/i);
  });
  it("blocks a Marginal Max-Q verdict", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0.5,
      authoritySaturated: false,
      qVerdict: 1, // Marginal
      qMarginRatio: 0.05,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/marginal/i);
  });
  it("blocks when control authority has not produced a result", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: null,
      authoritySaturated: null,
      qVerdict: 0,
      qMarginRatio: 0.5,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/control-authority calculation/i);
  });
  it.each(["unstable", "marginal", "high", "over-stable"] as const)(
    "accepts a known non-nominal static-stability classification for downstream controller matching: %s",
    (staticStabilityBand) => {
      const r = validateVehicleControlAuthority({
        maneuveringMargin: 0.5,
        authoritySaturated: false,
        qVerdict: 0,
        qMarginRatio: 0.5,
        staticStabilityBand,
      });
      expect(r.ok).toBe(true);
    },
  );
  it("blocks an unknown static-stability result", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0.5,
      authoritySaturated: false,
      qVerdict: 0,
      qMarginRatio: 0.5,
      staticStabilityBand: "unknown",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/static[- ]stability/i);
  });
  it("blocks when Max-Q was not evaluated", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0.5,
      authoritySaturated: false,
      qVerdict: 3,
      qMarginRatio: null,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/not been evaluated/i);
  });
  it("fails closed on an unknown Max-Q enum value", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0.5,
      authoritySaturated: false,
      qVerdict: 99,
      qMarginRatio: 0.5,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/unknown verdict/i);
  });
  it("fails closed without leaking an Embind enum object into operator copy", () => {
    const r = validateVehicleControlAuthority({
      maneuveringMargin: 0.5,
      authoritySaturated: false,
      qVerdict: { value: 0 } as never,
      qMarginRatio: 0.5,
      staticStabilityBand: "ok",
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/non-numeric verdict/i);
    expect(r.reason).not.toContain("[object Object]");
  });
});

describe("validateGncSignOff", () => {
  it("accepts a complete gnc draft", () => {
    expect(validateGncSignOff(validGnc()).ok).toBe(true);
  });
  it.each(["navigation", "guidance", "control", "allocation"])(
    "rejects missing %s section",
    (key) => {
      const r = validateGncSignOff({ ...validGnc(), [key]: null });
      expect(r.ok).toBe(false);
      expect(r.reason?.toLowerCase()).toContain(key);
    },
  );

  it("rejects an unauthored discrete-command design", () => {
    const r = validateGncSignOff({
      ...validGnc(),
      discreteCommands: null,
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/discrete commands/i);
  });

  it("rejects an EKF backend without persist-schema Q/R dimensions", () => {
    const r = validateGncSignOff({
      ...validGnc(),
      navigation: { backend: "ekf15", q: [], r: [] },
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/design Q/i);
  });

  it.each(["ukf15", "ckf15"])(
    "rejects %s without its 15/6 persist-schema Q/R dimensions",
    (backend) => {
      const r = validateGncSignOff({
        ...validGnc(),
        navigation: { backend, q: [0.01], r: [] },
      });
      expect(r.ok).toBe(false);
      expect(r.reason).toMatch(/15 finite entries/i);
    },
  );

  it("rejects a control backend without fallback scalar gains", () => {
    const r = validateGncSignOff({
      ...validGnc(),
      control: { backend: "pid-cascade" },
    });
    expect(r.ok).toBe(false);
    expect(r.reason).toMatch(/gains/i);
  });

  it("accepts fused-reserve without the inert separated stack", () => {
    const base = validGnc();
    const r = validateGncSignOff({
      ...base,
      gncMode: "fused-reserve",
      guidance: null,
      control: null,
      allocation: null,
    });
    expect(r).toEqual({ ok: true });
  });
});

describe("validateHardwareSignOff", () => {
  it.each(HARDWARE_APPROVAL_PARITY_CORPUS)(
    "matches generated frontend/server corpus: $name",
    ({ payload, expected }) => {
      expect(validateHardwareSignOff(payload)).toEqual(expected);
    },
  );
  it("accepts the exact signed HardwareConfigurationV2 identity tuple", () => {
    expect(validateHardwareSignOff(validHardware()).ok).toBe(true);
  });
  it("rejects null and legacy readiness snapshots", () => {
    expect(validateHardwareSignOff(null).ok).toBe(false);
    expect(
      validateHardwareSignOff({ inventory: [], calibrationCompleted: true }).ok,
    ).toBe(false);
  });
  it.each([
    "configurationId",
    "version",
    "configurationHash",
    "topologyFingerprint",
    "signedHash",
  ])("rejects an identity missing %s", (field) => {
    const identity = {
      ...validHardware(),
      [field]: field === "version" ? undefined : "",
    };
    expect(validateHardwareSignOff(identity).ok).toBe(false);
  });
  it("rejects a non-positive configuration version", () => {
    expect(validateHardwareSignOff({ ...validHardware(), version: 0 }).ok).toBe(
      false,
    );
  });
});

describe("validateValidateSignOff", () => {
  it("accepts an all-pass validate draft", () => {
    expect(validateValidateSignOff(validValidate()).ok).toBe(true);
  });
  it("rejects no aggregate run", () => {
    expect(
      validateValidateSignOff({ ...validValidate(), lastAggregateJobId: null })
        .ok,
    ).toBe(false);
  });
  it("rejects aggregate fail", () => {
    expect(
      validateValidateSignOff({ ...validValidate(), lastOverallStatus: "fail" })
        .ok,
    ).toBe(false);
  });
  it("rejects an idle probe despite a pass aggregate", () => {
    const v = validValidate();
    v.suites.power_budget = { status: "idle" };
    const r = validateValidateSignOff(v);
    expect(r.ok).toBe(false);
    expect(r.reason).toContain("power_budget");
  });
});
