import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import type { RunWarning } from "@/api/sim";
import { useGncLiveLabSummary } from "@/composables/useGncLiveLabSummary";
import { useI18n } from "@/i18n/useI18n";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";

function blockingWarnings(count: number): RunWarning[] {
  return Array.from({ length: count }, (_, index) => ({
    rule: `rule-block-${index + 1}`,
    severity: "error" as const,
    message: `Blocking issue ${index + 1}`,
    details: {},
  }));
}

beforeEach(() => {
  setActivePinia(createPinia());
  useI18n().setLocale("en");
});

describe("useGncLiveLabSummary blocking advisory verdict", () => {
  // J-GNC-VERDICT-LABEL — the label is deliberately NOT "Run blocked": that
  // collides with the dispatch guards that grey out the Run button, and the two
  // states demand opposite operator actions. The detail leads with the outcome
  // (the run finished) before the demand (review the findings).
  it("describes exactly three error advisories as blocking issues, not a generic invalid run", () => {
    const lab = useGncLiveComparison();
    lab.currentWarnings = blockingWarnings(3);

    const summary = useGncLiveLabSummary();

    expect(summary.runWarningCounts.value.error).toBe(3);
    expect(summary.labVerdict.value).toEqual({
      kind: "invalid",
      label: "Blocking findings",
      detail: "Run completed — 3 blocking issues require review.",
    });
  });

  it("does not report a single blocking issue in the plural", () => {
    const lab = useGncLiveComparison();
    lab.currentWarnings = blockingWarnings(1);

    const summary = useGncLiveLabSummary();

    expect(summary.labVerdict.value.detail).toBe(
      "Run completed — 1 blocking issue requires review.",
    );
  });

  it("selects the Arabic dual form for two blocking issues", () => {
    useI18n().setLocale("ar");
    const lab = useGncLiveComparison();
    lab.currentWarnings = blockingWarnings(2);

    const summary = useGncLiveLabSummary();

    expect(summary.labVerdict.value.detail).toBe(
      "التَشغيل اكتمل — مشكلتان مانعتان تتطلبان المراجعة.",
    );
  });

  it("localizes the three-issue blocking verdict in Arabic", () => {
    useI18n().setLocale("ar");
    const lab = useGncLiveComparison();
    lab.currentWarnings = blockingWarnings(3);

    const summary = useGncLiveLabSummary();

    expect(summary.labVerdict.value).toEqual({
      kind: "invalid",
      label: "نتائج مانعة",
      detail: "التَشغيل اكتمل — 3 مشكلات مانعة تتطلب المراجعة.",
    });
  });

  it("keeps a real refresh error distinct and dominant over advisory copy", () => {
    const lab = useGncLiveComparison();
    lab.currentWarnings = blockingWarnings(3);
    lab.currentError = new Error("network unavailable");

    const summary = useGncLiveLabSummary();

    expect(summary.labVerdict.value).toEqual({
      kind: "invalid",
      label: "Invalid",
      detail: "Run refresh failed.",
    });
  });
});
