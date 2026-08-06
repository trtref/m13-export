/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Verify draft — software-test gate (DESIGN_VISION §7).
 *
 * Phase 13 J-13.4 rewired this draft to mirror the real orchestrator
 * at ``py_glue/m13_py/server/verify.py``: each suite now carries its
 * backend-emitted ``metrics``/``issues`` plus the job id it came from,
 * so Stage 5.5 Review can render the real report instead of fabricating
 * PASS/FAIL counters in the frontend.
 *
 * Historical note: the sanitizer suite used to be called ``tsan`` in
 * the UI (carry-over from an earlier oc_p-era prototype). The backend
 * ships a pluggable TSan/ASan/UBSan harness so we rename the SuiteId
 * to ``sanitizer`` and migrate old localStorage drafts in the store.
 */

export type SuiteId = "property" | "differential" | "sentinel" | "sanitizer";
// Source: shared/schemas/enums/status.yaml via tools/enum_codegen.py.
import type { SuiteStatus as _SuiteStatus } from "./enums/status.generated";
export type SuiteStatus = _SuiteStatus;
export { SUITE_STATUSES } from "./enums/status.generated";

/** Raw backend issue as it appears over the wire. */
export interface VerifyIssue {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  artifact: string | null;
}

export interface SuiteResult {
  status: SuiteStatus;
  /**
   * Exact backend counters for cases actually executed by the suite.
   * They are signed evidence; the UI never derives them from suite status.
   */
  total: number;
  passed: number;
  failed: number;
  skipped: number;
  durationSec: number;
  startedAt: string | null;
  endedAt: string | null;
  /** Optional human-readable note (e.g. backend summary). */
  note: string | null;
  /** Backend-supplied metrics keyed by suite (free-form). */
  metrics: Record<string, unknown>;
  /** Backend issues — surfaced in the Review page as a findings list. */
  issues: VerifyIssue[];
  /** Id of the last verify job that wrote into this slot. */
  jobId: string | null;
}

/** Editable UI state for the three per-design Rule #17 limits. */
export interface VerifyAcceptanceTargetDraft {
  riseTimeMaxS: number | null;
  settlingTimeMaxS: number | null;
  commandToMotionLagMaxMs: number | null;
}

export interface FleetAcceptanceState {
  jobId: string | null;
  status: "not_run" | "queued" | "running" | "pass" | "fail" | "error";
  failedCells: number;
  error: string | null;
}

export function freshSuiteResult(): SuiteResult {
  return {
    status: "idle",
    total: 0,
    passed: 0,
    failed: 0,
    skipped: 0,
    durationSec: 0,
    startedAt: null,
    endedAt: null,
    note: null,
    metrics: {},
    issues: [],
    jobId: null,
  };
}

export interface VerifyDraft {
  suites: Record<SuiteId, SuiteResult>;
  createdAt: string | null;
  lastEditedAt: string | null;
  /**
   * Id of the most recent aggregated verify job. Used by Page 5.5 to
   * fetch and sign the exact durable report.
   */
  lastAggregateJobId: string | null;
  /** Last overall verdict, cached so Review doesn't need to refetch. */
  lastOverallStatus: SuiteStatus | null;
  /** Audit chain id stamped when the aggregate job finished. */
  lastAuditId: string | null;

  /**
   * J-PIPELINE.STAGE5-UI — last sign mirror.
   *
   * Populated by ``useVerifyStore.signReport`` after a successful
   * ``POST /api/verify/jobs/{id}/sign``. Mirrors the 3 operator-visible
   * signing fields from the backend ``VerifyJobReport`` so:
   *
   *   * Page 5.5 can render "signed at … by …" without re-fetching the
   *     report (the report itself lives in the in-memory ``lastReport``
   *     ref, not the persisted draft, because it's large + the suites
   *     array is already mirrored field-by-field above);
   *   * a page reload restores the operator-visible signed state from
   *     localStorage while server evidence remains authoritative.
   *
   * All three are reset to ``null`` whenever a fresh aggregate run
   * starts (``runSuites``) — re-running a passing suite invalidates
   * the captured pin because the new ``signed_hash`` will be different.
   */
  lastSignedAt: number | null;
  lastSignedBy: string | null;
  lastSignedHash: string | null;

  /** No hidden defaults: all three values must be authored before Verify runs. */
  acceptanceTargets: VerifyAcceptanceTargetDraft;

  /** Display cache + durable job pointer; authority comes from the server. */
  fleetAcceptance: FleetAcceptanceState;
}

export function freshVerifyDraft(): VerifyDraft {
  return {
    suites: {
      property: freshSuiteResult(),
      differential: freshSuiteResult(),
      sentinel: freshSuiteResult(),
      sanitizer: freshSuiteResult(),
    },
    createdAt: null,
    lastEditedAt: null,
    lastAggregateJobId: null,
    lastOverallStatus: null,
    lastAuditId: null,
    lastSignedAt: null,
    lastSignedBy: null,
    lastSignedHash: null,
    acceptanceTargets: {
      riseTimeMaxS: null,
      settlingTimeMaxS: null,
      commandToMotionLagMaxMs: null,
    },
    fleetAcceptance: {
      jobId: null,
      status: "not_run",
      failedCells: 0,
      error: null,
    },
  };
}

// ── Wizard pages ────────────────────────────────────────────────────────────

export interface VerifyPageMeta {
  slug: string;
  routeName: string;
  number: string;
  title: string;
  shortLabel: string;
  hint: string;
  /** Explicit catalogue keys: route slugs are identifiers, not translation keys. */
  titleKey: string;
  hintKey: string;
  /** Maps to the SuiteId for runner pages; null for Review. */
  suiteId: SuiteId | null;
  alwaysAccessible?: boolean;
}

export const VERIFY_PAGES: readonly VerifyPageMeta[] = Object.freeze([
  {
    slug: "fleet",
    routeName: "stage.verify.fleet",
    number: "5.0",
    title: "Selected rocket acceptance",
    shortLabel: "Rocket",
    hint: "Durable acceptance evidence for the rocket bound to the signed vehicle.",
    titleKey: "stage5.pages.fleet.title",
    hintKey: "stage5.pages.fleet.hint",
    suiteId: null,
    alwaysAccessible: true,
  },
  {
    slug: "property",
    routeName: "stage.verify.property",
    number: "5.1",
    title: "Trajectory invariants",
    shortLabel: "Invariants",
    hint: "One deterministic C++ trajectory — quaternion norm, mass monotonicity, finiteness.",
    titleKey: "stage5.pages.property.title",
    hintKey: "stage5.pages.property.hint",
    suiteId: "property",
    alwaysAccessible: true,
  },
  {
    slug: "differential",
    routeName: "stage.verify.differential",
    number: "5.2",
    title: "Executable runtime parity",
    shortLabel: "Runtime parity",
    hint: "Selected-vehicle determinism, Native↔Python/pybind↔WASM reference state/control parity, and deterministic firmware host replay.",
    titleKey: "stage5.pages.differential.title",
    hintKey: "stage5.pages.differential.hint",
    suiteId: "differential",
  },
  {
    slug: "sentinel",
    routeName: "stage.verify.sentinel",
    number: "5.3",
    title: "Config sentinel",
    shortLabel: "Sentinel",
    hint: "Require and cross-reference the signed vehicle, signed mission and catalog rocket identities.",
    titleKey: "stage5.pages.sentinel.title",
    hintKey: "stage5.pages.sentinel.hint",
    suiteId: "sentinel",
  },
  {
    slug: "sanitizer",
    routeName: "stage.verify.sanitizer",
    number: "5.4",
    title: "Sanitizer",
    shortLabel: "Sanitizer",
    hint: "TSan/ASan/UBSan harness — configurable via JIHAD_SANITIZER_CMD.",
    titleKey: "stage5.pages.sanitizer.title",
    hintKey: "stage5.pages.sanitizer.hint",
    suiteId: "sanitizer",
  },
  {
    slug: "review",
    routeName: "stage.verify.review",
    number: "5.5",
    title: "Review & sign",
    shortLabel: "Review",
    hint: "Decision summary and exact verify.canonical.json signing artifact.",
    titleKey: "stage5.pages.review.title",
    hintKey: "stage5.pages.review.hint",
    suiteId: null,
  },
] as const);

export const VERIFY_PAGE_BY_SLUG: Readonly<Record<string, VerifyPageMeta>> =
  Object.freeze(
    Object.fromEntries(VERIFY_PAGES.map((p) => [p.slug, p])) as Record<
      string,
      VerifyPageMeta
    >,
  );
