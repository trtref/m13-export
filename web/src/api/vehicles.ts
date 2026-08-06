/**
 * `/api/vehicles/*` client — Phase 10.5 J-10.5.1.
 *
 * Typed wrappers around the backend vehicle-persistence endpoints. The
 * wire format matches ``py_glue/m13_py/server/vehicles.py`` 1:1. Server
 * records serialize nested Pydantic aliases (e.g. ``diameterM``,
 * ``massKg``); callers must route ``VehicleRecord.draft`` through
 * ``vehicleRecordToDraft`` before assigning it to ``useVehicleStore``.
 *
 * The Pinia store (``useVehicleStore``) is expected to consume these
 * functions in J-10.5.3 so Stage 1's nine pages stop relying on
 * localStorage alone.
 */
import { api } from "./client";
import type {
  VehicleAuthoringPageSlug,
  VehicleDraft,
  VehicleFamily,
} from "@/types/vehicle";
import { vehicleRecordToDraft } from "@/composers/vehicleRecordToDraft";

// ---------------------------------------------------------------------------
// Wire types — mirror `VehicleRecord` / `ReadinessGap` in vehicles.py.
// ---------------------------------------------------------------------------

/**
 * J-R7.RULE67.1 (Rule #67 — Artifact Provenance Discipline).
 *
 * Snapshot of ONE file inside a `cloneSource` catalog folder, captured at
 * sign time. SHA-256 + size pin the exact byte content so a re-clone of
 * the same catalog id years later can be checked for drift via
 * `GET /api/vehicles/{id}/verify-provenance`.
 */
export interface CatalogFileHash {
  path: string;
  sha256: string;
  sizeBytes: number;
}

/**
 * Snapshot of every regular file under a `cloneSource` catalog folder at
 * sign time. `rootSha256` is a single value summarising the whole snapshot
 * — equal `rootSha256` ⇒ byte-for-byte identical catalog content.
 */
export interface CatalogSnapshot {
  catalogId: string;
  files: CatalogFileHash[];
  rootSha256: string;
  /**
   * J-CLONESOURCE-SEMANTIC-SPLIT — which lineage arm produced the
   * snapshot. `'library-clone'` (default) or `'family-default'`.
   * Absent on legacy records ⇒ treated as `'library-clone'`.
   */
  lineageKind?: 'library-clone' | 'family-default' | 'execution-fallback';
}

/**
 * Snapshot of executable identity at sign time. New manifests append an
 * import-time Python-server source SHA to the release version, hash the loaded
 * C++ extension and deployed WASM bytes directly, and treat optional `JIHAD_*`
 * SHA values as expected pins. Nullable SHA types are retained only to read
 * legacy records, which authority gates quarantine until fork/re-sign.
 */
export interface BuildEnvironment {
  serverVersion: string;
  cppBinarySha: string | null;
  wasmBlobSha: string | null;
  pythonVersion: string;
}

/**
 * J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).
 * The visited / total / skipped authoring-page projection frozen into the
 * signed manifest. Mirrors the Python `vehicles.CompletionRatio` (Rule #14
 * parity) and the shape `useVehicleStore.completionRatio` produces for the
 * pre-sign preview, so the CompletionMeter and the post-sign manifest agree
 * bit-for-bit (Rule #20).
 */
export interface CompletionRatio {
  visitedPages: string[];
  totalPages: number;
  skippedPages: string[];
  ratio: number;
}

/**
 * Full provenance manifest pinned to a signed vehicle record (Rule #67).
 * The parent `VehicleRecord.signedHash` is the SHA-256 of this whole
 * manifest in canonical-JSON form. Pre-J-R7.RULE67.1 records carry
 * `signedManifest=null` + the legacy draft-only hash.
 */
export interface SignManifest {
  manifestVersion: number;
  draftHash: string;
  catalogSnapshot: CatalogSnapshot | null;
  buildEnvironment: BuildEnvironment;
  /**
   * J-R7.RULE82.WIDER-SWEEP — `null` on legacy records signed before
   * Rule #82 (manifestVersion=1); populated on every post-Rule-82 sign
   * (manifestVersion=2).
   */
  completionRatio: CompletionRatio | null;
}

/** One file that changed between captured snapshot and live disk. */
export interface ProvenanceDrift {
  path: string;
  changeKind: "added" | "removed" | "modified";
  capturedSha256: string | null;
  currentSha256: string | null;
}

/** Result of `GET /api/vehicles/{id}/verify-provenance`. */
export interface ProvenanceVerification {
  /** Added for identity-bound consumers; absent/null on older or non-vehicle endpoints. */
  artifactId?: string | null;
  artifactVersion?: number | null;
  artifactHash?: string | null;
  ok: boolean;
  reason: string | null;
  catalogId: string | null;
  capturedRootSha256: string | null;
  currentRootSha256: string | null;
  drift: ProvenanceDrift[];
}

export interface VehicleRecord {
  id: string;
  ownerActor: string;
  draft: VehicleDraft;
  version: number;
  /** VehicleRecord id this unsigned variant was forked from, when applicable. */
  parentVehicleId: string | null;
  /** Catalog rocket id this variant ultimately derives from, when applicable. */
  variantOfRocketId: string | null;
  signedAt: string | null;
  signedBy: string | null;
  /**
   * SHA-256 frozen at sign time. Post-J-R7.RULE67.1: this is the hash
   * of the full `signedManifest` (draft + catalog snapshot + build env)
   * — see Rule #67. Pre-J-R7.RULE67.1: legacy draft-only hash with
   * `signedManifest=null` (records still round-trip).
   */
  signedHash: string | null;
  /**
   * J-R7.RULE78.1 (Rule #78 — Hash Stability Under Schema Evolution):
   * the algorithm version used to compute `signedHash`. Defaults to 1
   * for legacy records loaded post-deploy. `verify-provenance`
   * dispatches on this field so vehicles signed under v1 keep
   * verifying via v1 even after the server starts signing new
   * vehicles under v2.
   */
  signedHashAlgorithmVersion: number;
  /** Captured at sign time post-J-R7.RULE67.1; `null` on legacy or unsigned. */
  signedManifest: SignManifest | null;
}

export interface VehiclePageVisitReceipt {
  vehicleId: string;
  pageSlug: VehicleAuthoringPageSlug;
  visitedAt: string;
  visitedPages: VehicleAuthoringPageSlug[];
}

/**
 * Result of the same server-side authority gate used immediately before a
 * signed simulation. A plain VehicleRecord never proves execution authority.
 */
export interface VehicleExecutionAuthority {
  verified: true;
  record: VehicleRecord;
}

export interface VehicleReadinessGap {
  field: string;
  detail: string;
}

export type VehicleForkSourceType = "catalog-rocket" | "signed-vehicle";

export interface VehicleForkRequest {
  sourceType: VehicleForkSourceType;
  rocketId?: string | null;
  vehicleId?: string | null;
  name?: string | null;
  draftPatch?: Partial<VehicleDraft>;
}

/**
 * The backend's ``422`` Pydantic error envelope and the ``400`` completeness
 * envelope share this shape when forwarded by FastAPI's exception handler.
 * Use ``isVehicleValidationError`` to discriminate.
 */
export interface VehicleValidationError {
  detail:
    | string
    | { message: string; gaps: VehicleReadinessGap[] }
    | Array<{
        loc: (string | number)[];
        msg: string;
        type: string;
      }>;
}

export function isVehicleCompletenessError(
  detail: unknown,
): detail is { message: string; gaps: VehicleReadinessGap[] } {
  return (
    typeof detail === "object" &&
    detail !== null &&
    "gaps" in detail &&
    Array.isArray((detail as { gaps?: unknown }).gaps)
  );
}

// ---------------------------------------------------------------------------
// Query types
// ---------------------------------------------------------------------------

export type VehicleListFilter = {
  family?: VehicleFamily;
  signed?: boolean;
  owner?: string;
  dedupe_by_hash?: boolean;
};

// ---------------------------------------------------------------------------
// Endpoint wrappers
// ---------------------------------------------------------------------------

/** ``POST /api/vehicles`` — create a fresh draft. Requires auth. */
export async function createVehicle(
  draft: Partial<VehicleDraft>,
): Promise<VehicleRecord> {
  const payload = { ...draft };
  delete payload.visitedPages;
  const r = await api.post<VehicleRecord>("/vehicles", payload);
  return r.data;
}

/** ``POST /api/vehicles/fork`` — create an unsigned lineage-tracked variant. */
export async function forkVehicle(
  request: VehicleForkRequest,
): Promise<VehicleRecord> {
  const r = await api.post<VehicleRecord>("/vehicles/fork", request);
  return r.data;
}

/**
 * ``GET /api/vehicles/catalog/{id}/draft-seed`` — the exact server-owned
 * catalog projection used by ``POST /api/vehicles/fork``. Comparison and
 * recovery paths use this instead of rebuilding a competing browser draft.
 */
export async function getCatalogVehicleDraftSeed(
  rocketId: string,
): Promise<VehicleDraft> {
  const r = await api.get<Record<string, unknown>>(
    `/vehicles/catalog/${encodeURIComponent(rocketId)}/draft-seed`,
  );
  return vehicleRecordToDraft({ draft: r.data });
}

/** ``GET /api/vehicles`` — list records; public read. */
export async function listVehicles(
  filter: VehicleListFilter = {},
): Promise<VehicleRecord[]> {
  const r = await api.get<VehicleRecord[]>("/vehicles", { params: filter });
  return r.data;
}

/** ``GET /api/vehicles/{id}`` — fetch one record; public read. */
export async function getVehicle(id: string): Promise<VehicleRecord> {
  const r = await api.get<VehicleRecord>(`/vehicles/${encodeURIComponent(id)}`);
  return r.data;
}

/**
 * ``GET /api/vehicles/{id}/execution-authority`` — verifies the complete
 * signed execution chain and returns the accepted immutable record snapshot.
 */
export async function getVehicleExecutionAuthority(
  id: string,
): Promise<VehicleExecutionAuthority> {
  const r = await api.get<VehicleExecutionAuthority>(
    `/vehicles/${encodeURIComponent(id)}/execution-authority`,
  );
  return r.data;
}

/**
 * ``PATCH /api/vehicles/{id}/draft`` — partial merge into the stored
 * draft. Cross-validators run on every patch; 422 on validation error,
 * 409 on signed records.
 */
/**
 * ``PATCH /api/vehicles/{id}/draft`` — partial merge into the stored draft.
 *
 * Status codes (Rule #71 — Mutation Concurrency Discipline):
 *   * ``200`` — patch merged, version bumped.
 *   * ``404`` — record lost (server restart cleared the in-memory store);
 *     caller falls back to ``recreateAfterOrphan`` (Rule #15).
 *   * ``409`` with ``code="record_frozen"`` — patch hit a signed record;
 *     ApprovalGate handling applies.
 *   * ``409`` with ``code="version_conflict"`` — Rule #71 OCC guard
 *     fired: another tab/session raced ahead and bumped the version.
 *     The caller should refetch and re-apply.
 *   * ``422`` — Pydantic validation failure on the merged full draft.
 *
 * The optional ``expectedVersion`` is sent as the ``If-Match`` header
 * (RFC 7232 idiom). ``useVehicleStore`` always passes it (= the version
 * returned by the last successful response). External callers may omit
 * it; the server treats absence as "no concurrency check" for pre-
 * J-R7.RULE71.1 compatibility.
 */
export async function patchVehicleDraft(
  id: string,
  patch: Partial<VehicleDraft>,
  expectedVersion?: number,
): Promise<VehicleRecord> {
  const payload = { ...patch };
  delete payload.visitedPages;
  const config =
    expectedVersion !== undefined
      ? { headers: { "If-Match": String(expectedVersion) } }
      : undefined;
  const r = await api.patch<VehicleRecord>(
    `/vehicles/${encodeURIComponent(id)}/draft`,
    payload,
    config,
  );
  return r.data;
}

/** Record one actual Stage-1 route open; `visitedPages` is server-owned. */
export async function recordVehiclePageVisit(
  id: string,
  pageSlug: VehicleAuthoringPageSlug,
): Promise<VehiclePageVisitReceipt> {
  const r = await api.post<VehiclePageVisitReceipt>(
    `/vehicles/${encodeURIComponent(id)}/visits/${encodeURIComponent(pageSlug)}`,
  );
  return r.data;
}

/**
 * ``POST /api/vehicles/{id}/sign`` — freeze the draft and write an
 * audit row.
 *
 * Status codes:
 *   * ``400`` with ``{message, gaps[]}`` — Stage-1 completeness
 *     checklist not satisfied.
 *   * ``409`` with ``code="version_conflict"`` — Rule #70 optimistic
 *     concurrency guard fired; reload before retrying.
 *   * ``409`` with ``code="already_signed"`` — the record was already
 *     sealed; fork it instead of retrying the mutation.
 *   * ``422`` with ``{message, reason, rule}`` — Rule #67 (cloneSource
 *     catalog missing / empty) OR Rule #68 (catalog tampering).
 *   * ``503`` with ``{message, reason, rule}`` — Rule #68 strict mode +
 *     missing catalog manifest.
 *
 * The optional ``expectedVersion`` enables the Rule #70 workflow-
 * atomicity check. ``useVehicleStore`` always passes it (= the version
 * carried by the most recent PATCH response). External callers may
 * omit it; the server treats ``None`` as "no concurrency check" for
 * pre-J-R7.RULE70.1 compatibility.
 */
export async function signVehicle(
  id: string,
  summary: string = "",
  expectedVersion?: number,
  acknowledgePartial: boolean = false,
): Promise<VehicleRecord> {
  const body: { summary: string; expectedVersion?: number; acknowledgePartial?: boolean } = { summary };
  if (expectedVersion !== undefined) body.expectedVersion = expectedVersion;
  if (acknowledgePartial) body.acknowledgePartial = true;
  const r = await api.post<VehicleRecord>(
    `/vehicles/${encodeURIComponent(id)}/sign`,
    body,
  );
  return r.data;
}

/**
 * ``GET /api/vehicles/{id}/verify-provenance`` (Rule #67).
 *
 * Rebuilds the catalog snapshot now + diffs against the snapshot captured
 * at sign time. `ok=true` means a re-clone right now would reproduce the
 * signed simulation byte-for-byte. `ok=false` exposes the drifted files
 * in the `drift[]` array (added / removed / modified).
 *
 * Read-only — never mutates the captured manifest or re-signs.
 */
export async function verifyVehicleProvenance(
  id: string,
): Promise<ProvenanceVerification> {
  const r = await api.get<ProvenanceVerification>(
    `/vehicles/${encodeURIComponent(id)}/verify-provenance`,
  );
  return r.data;
}
