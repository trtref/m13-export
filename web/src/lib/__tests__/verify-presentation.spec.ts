import { beforeEach, describe, expect, it } from "vitest";
import { useI18n } from "@/i18n/useI18n";
import {
  presentVerifyIssue,
  suiteStatusLabel,
} from "@/lib/verify-presentation";

describe("Stage 5 presentation adapter", () => {
  beforeEach(() => useI18n().setLocale("ar"));

  it.each(["idle", "running", "pass", "fail", "skip", "error"] as const)(
    "localises %s without collapsing it into IDLE",
    (status) => {
      const label = suiteStatusLabel(status);
      expect(label).not.toContain("stage5.status");
      if (status !== "idle") expect(label).not.toBe(suiteStatusLabel("idle"));
    },
  );

  it("localises a known decision and preserves raw server evidence separately", () => {
    const issue = presentVerifyIssue({
      severity: "error",
      code: "VEHICLE_NOT_SIGNED",
      message: "vehicle draft must be signed before Verify",
      artifact: null,
    });
    expect(issue.summary).toContain("المركبة");
    expect(issue.technicalDetail).toBe(
      "vehicle draft must be signed before Verify",
    );
  });

  it("explains stale WASM as an artifact problem, not a physics divergence", () => {
    const issue = presentVerifyIssue({
      severity: "error",
      code: "WASM_PARITY_RUNTIME_STALE",
      message: "published fingerprint differs from current source",
      artifact: null,
    });
    expect(issue.summary).toContain("أقدم");
    expect(issue.summary).toContain("WASM");
    expect(issue.technicalDetail).toContain("fingerprint");
  });

  it("explains a signed-vehicle/rocket identity mismatch in Arabic", () => {
    const issue = presentVerifyIssue({
      severity: "error",
      code: "VEHICLE_ROCKET_ID_MISMATCH",
      message:
        "signed vehicle lineage is 'Qabthah1', but Verify requested 'BrahMos'",
      artifact: null,
    });
    expect(issue.summary).toContain("المركبة الموقعة");
    expect(issue.summary).toContain("ليسا الصاروخ نفسه");
    expect(issue.technicalDetail).toContain("Qabthah1");
  });

  it("labels unknown server prose instead of pretending it is localised", () => {
    const issue = presentVerifyIssue({
      severity: "warning",
      code: "FUTURE_CODE",
      message: "future detail",
      artifact: null,
    });
    expect(issue.summary).toContain("تفصيل");
    expect(issue.technicalDetail).toBe("future detail");
  });
});
