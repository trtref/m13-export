/**
 * Approvals API client — DESIGN_VISION §15.6.
 *
 * Talks to the FastAPI approval-gate router. The flow is always:
 *
 *   1. `requestChallenge(...)` — server returns a one-time nonce plus an
 *      Ed25519-signed intent bound to the reviewed approval content.
 *   2. `submitApproval(...)` — echoes that signed intent; the backend
 *      verifies its public-key signature and exact content binding.
 * FlightExecution v2 and its Stage-8 approval lifecycle are contained;
 * this client exposes no burn approval mutation or countdown endpoint.
 */
import { api } from "./client";
import type { HardwareFindingWaiverRequest } from "@/lib/hardwareApprovalGate.generated";

const CONTAINED_APPROVAL_STAGES = new Set(["execution", "burn"]);

function assertApprovalStageIsActive(stageId: string): void {
  if (CONTAINED_APPROVAL_STAGES.has(stageId)) {
    throw new Error("flight_execution_v2_contained");
  }
}

export interface ChallengeRequest {
  stageId: string;
  pageNumber: string;
  artifactHash: string;
  summary: string;
  verdictSnapshot?: unknown;
  acknowledgePartial?: boolean;
  draftId?: string;
  expectedVersion?: number;
}

export interface ChallengeResponse {
  challenge: string;
  expiresAt: number;
  assertion: string;
}

export interface ApprovalRequest {
  stageId: string;
  pageNumber: string;
  challenge: string;
  assertion: string;
  artifactHash?: string | null;
  summary: string;
  /**
   * J-R7.RULE50.1 — D5 backend mirror (Rule #50 defense-in-depth).
   *
   * When `stageId === 'simulate'`, the verdict snapshot the operator
   * is trying to sign. The server re-runs the Rule #50 validator
   * against this snapshot and rejects with HTTP 422 if the run is
   * cancelled requests / acceptance failures / fidelity caveats are open — even
   * if the frontend gate was bypassed.
   *
   * Free-form `unknown` because RunVerdict is a UI-shape object the
   * server doesn't pin (the backend validator reads only the keys
   * it needs). Other stages ignore this field.
   */
  verdictSnapshot?: unknown;
  /**
   * J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency) for GNC.
   *
   * When `stageId === 'gnc'`, the operator's explicit acknowledgement
   * that the GNC draft is partial (some authoring pages were not
   * visited). Required to sign when completion ratio < 1.0. The server
   * refuses the sign with 422 + the Rule #82 envelope unless this is
   * `true`. Other stages ignore this field.
   */
  acknowledgePartial?: boolean;
  /**
   * J-R7.RULE70.GNC — Rule #70 (Workflow Atomicity) for GNC.
   *
   * When `stageId === 'gnc'`, the server-side GNC draft record id.
   * The server checks `expectedVersion` against the live version and
   * refuses with 409 if a concurrent edit bumped the version.
   */
  draftId?: string;
  /**
   * J-R7.RULE70.GNC — Rule #70 (Workflow Atomicity) for GNC.
   *
   * The version the client last saw. If the server's version is higher,
   * the sign is refused with 409 (stale snapshot).
   */
  expectedVersion?: number;
}

export interface ApprovalResponse {
  ok: boolean;
  auditId: string;
  commitGroup?: string | null;
  waivers: HardwareFindingWaiverRecord[];
}

export interface HardwareFindingWaiverRecord extends HardwareFindingWaiverRequest {
  actor: string;
  timestamp: string;
}

export async function requestChallenge(
  req: ChallengeRequest,
): Promise<ChallengeResponse> {
  assertApprovalStageIsActive(req.stageId);
  const res = await api.post<ChallengeResponse>("/approvals/challenge", req);
  return res.data;
}

export async function submitApproval(
  req: ApprovalRequest,
): Promise<ApprovalResponse> {
  assertApprovalStageIsActive(req.stageId);
  const res = await api.post<ApprovalResponse>("/approvals", req);
  return res.data;
}
