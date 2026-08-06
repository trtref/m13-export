import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  requestChallenge,
  submitApproval,
  type ApprovalRequest,
  type ApprovalResponse,
} from "../approvals";
import { api } from "../client";

beforeEach(() => vi.restoreAllMocks());

function approvalRequest(): ApprovalRequest {
  return {
    stageId: "gnc",
    pageNumber: "3.13",
    challenge: "challenge",
    assertion: "signed-intent",
    artifactHash: "a".repeat(64),
    summary: "Signed GNC",
  };
}

describe("approvals API — active generic lifecycle", () => {
  it("requests a content-bound challenge", async () => {
    const request = {
      stageId: "gnc",
      pageNumber: "3.13",
      artifactHash: "a".repeat(64),
      summary: "Signed GNC",
    };
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: {
        challenge: "challenge",
        expiresAt: 1_700_000_000,
        assertion: "signed-intent",
      },
    } as never);

    const result = await requestChallenge(request);

    expect(post).toHaveBeenCalledWith("/approvals/challenge", request);
    expect(result.assertion).toBe("signed-intent");
  });

  it("submits a non-contained approval to the generic endpoint", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: {
        ok: true,
        auditId: "audit-1",
        waivers: [],
      } satisfies ApprovalResponse,
    } as never);

    const result = await submitApproval(approvalRequest());

    expect(post).toHaveBeenCalledWith("/approvals", approvalRequest());
    expect(post).not.toHaveBeenCalledWith(
      "/approvals/burn",
      expect.anything(),
    );
    expect(result.ok).toBe(true);
  });

  it.each(["execution", "burn"])(
    "rejects contained %s before challenge or approval POST",
    async (stageId) => {
      const post = vi.spyOn(api, "post");
      const challengeRequest = {
        stageId,
        pageNumber: "contained",
        artifactHash: "a".repeat(64),
        summary: "retired lifecycle",
      };
      const submitRequest: ApprovalRequest = {
        ...challengeRequest,
        challenge: "challenge",
        assertion: "assertion",
      };

      await expect(requestChallenge(challengeRequest)).rejects.toThrow(
        "flight_execution_v2_contained",
      );
      await expect(submitApproval(submitRequest)).rejects.toThrow(
        "flight_execution_v2_contained",
      );
      expect(post).not.toHaveBeenCalled();
    },
  );
});
