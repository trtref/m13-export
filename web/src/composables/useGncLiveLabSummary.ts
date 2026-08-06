import { computed } from "vue";

import { t, useLocale } from "@/i18n/useI18n";
import { pluralKey } from "@/i18n/plural";
import type { RunWarning } from "@/api/sim";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";

export function useGncLiveLabSummary() {
  const lab = useGncLiveComparison();
  const locale = useLocale();

  /**
   * J-GNC-REF-LABEL — the single answer to "what is the reference called?".
   *
   * The "no baseline" fact used to be restated in five different shapes on one
   * screen: a bare dangling em-dash in the chart legend, a repeated
   * "unavailable" under each covariance card, and a separate "Baseline source:"
   * strip. Two root causes, both fixed here and at the store sentinel:
   *
   *   1. `REFERENCE_LABEL_IDLE` was the literal "—", which is TRUTHY, so every
   *      `lab.referenceLabel || t(…)` fallback in the tree was dead code and
   *      `gncLiveLab.refIdle` was an unreachable translated string.
   *   2. The store hardcodes an ARABIC literal for the no-control baseline, so
   *      an English session rendered Arabic in the legend while the command
   *      strip rendered English for the very same run.
   *
   * `referenceSource` is the discriminator the store already owns; display text
   * is derived from it here and never read raw from the store again.
   */
  const referenceDisplayLabel = computed<string>(() => {
    if (!lab.referenceLabel) return t("gncLiveLab.refIdle");
    return lab.referenceSource === "sim_naked"
      ? t("gncLiveLab.sourceSimNaked")
      : lab.referenceLabel;
  });

  const missText = computed<string>(() => {
    const meta = lab.currentTrajectory?.meta;
    const miss = meta?.missDistanceM ?? null;
    if (miss === null || !Number.isFinite(miss)) return "—";
    return `${miss.toFixed(1)} m`;
  });

  const missLabel = computed<string>(() =>
    lab.currentTrajectory?.meta.missMetricKind === "target_entry"
      ? t("gncLiveLab.targetEntryRange")
      : t("gncLiveLab.miss"),
  );

  const apogeeText = computed<string>(() => {
    const meta = lab.currentTrajectory?.meta;
    const apogee = meta?.apogee_m ?? null;
    if (apogee === null || !Number.isFinite(apogee)) return "—";
    return `${(apogee / 1000).toFixed(2)} km`;
  });

  const errorMessage = computed<string | null>(() => {
    if (lab.referenceError) return lab.referenceError.message;
    if (lab.currentError) return lab.currentError.message;
    return null;
  });

  // M4 — expose field-level error pointing so the panel can render a
  // "go to field" action instead of displacing the chart.
  const errorSectionId = computed<string | null>(() => lab.errorSectionId);
  const errorFieldPath = computed<string | null>(() => lab.errorFieldPath);

  const bothEmpty = computed<boolean>(
    () => lab.referenceTrajectory === null && lab.currentTrajectory === null,
  );

  const runWarnings = computed<RunWarning[]>(() => [
    ...lab.referenceWarnings,
    ...lab.currentWarnings,
  ]);

  const runWarningCounts = computed(() => {
    const counts = { error: 0, warn: 0, info: 0 };
    for (const warning of runWarnings.value) {
      counts[warning.severity] += 1;
    }
    return counts;
  });

  const labVerdict = computed(() => {
    // 1. A failed run has no trustworthy miss — a broken integration can
    //    report any closest-approach number, so "invalid" outranks the
    //    intercept grade (Rule #36 — do not read a fabricated hit off an
    //    unreliable run).
    if (errorMessage.value) {
      return {
        kind: "invalid",
        label: t("gncLiveLab.verdictInvalid"),
        detail: t("gncLiveLab.verdictInvalidRun"),
      } as const;
    }

    // Error-level advisories are an accepted backend response with blocking
    // review findings, not a transport / refresh failure. Keep that distinction
    // explicit so the operator sees the actual state instead of generic
    // "Invalid" copy (Rules #36 and #94).
    //
    // J-GNC-VERDICT-LABEL — the label used to read "Run blocked", which
    // collides with the OTHER "blocked" concept on this screen: the dispatch
    // guards (`guidanceRunIssue`, `runtimeDispatchRunBlock`,
    // `requiresSignedVehicleReview`) that disable the Run button because a run
    // cannot be started at all. Those two states demand opposite operator
    // actions — fix the configuration and try to run, versus review the
    // findings of a run that already finished — and an operator reading
    // "Run blocked" beside a greyed-out Run button reasonably concludes the
    // system refused to run. Every sibling verdict in this family describes the
    // OUTCOME of a completed run (note `verdictWarningsDetail`: "run
    // proceeded"); this one is now phrased the same way (Rule #102 — the label
    // must not assert something the state does not say; Rule #56).
    if (runWarningCounts.value.error > 0) {
      return {
        kind: "invalid",
        label: t("gncLiveLab.verdictRunBlocked"),
        // Leads with the OUTCOME (the run finished) before the ACTION (review
        // the findings). The previous order appended "; run completed." after
        // the demand, which read as a blocker and a success glued into one
        // sentence. Pluralised so a single finding is not reported as "1
        // blocking issues" (Rule #56).
        detail: t(
          pluralKey(
            "gncLiveLab.verdictBlockingIssues",
            locale.value,
            runWarningCounts.value.error,
          ),
          { n: runWarningCounts.value.error },
        ),
      } as const;
    }

    // 2. Accuracy gate (MAJOR-4). `missHit` is PASS/FAIL of
    //    (achieved miss ≤ success radius). It is NOT a collision verdict.
    //    Only `missPhysicalHit` represents the separately-authored physical
    //    footprint test. `missIntercepted` merely means the CPA solver
    //    resolved and must never drive either label (Rules #36/#54/#56/#110).
    const meta = lab.currentTrajectory?.meta;
    const missHit = meta?.missHit ?? null;
    const missM = meta?.missDistanceM ?? null;
    const missText =
      missM !== null && Number.isFinite(missM) ? missM.toFixed(1) : null;
    const successRadiusM = meta?.missSuccessRadiusM ?? null;
    const successRadiusText =
      successRadiusM !== null && Number.isFinite(successRadiusM)
        ? Number.isInteger(successRadiusM)
          ? successRadiusM.toFixed(0)
          : successRadiusM.toFixed(1)
        : null;
    const targetRadiusM = meta?.missTargetRadiusM ?? null;
    const targetRadiusText =
      targetRadiusM !== null && Number.isFinite(targetRadiusM)
        ? Number.isInteger(targetRadiusM)
          ? targetRadiusM.toFixed(0)
          : targetRadiusM.toFixed(1)
        : null;

    if (meta?.missPhysicalHit === true) {
      if (missHit === false || meta?.missTofMet === false) {
        return {
          kind: "partial",
          label: t("gncLiveLab.verdictPhysicalHitPartial"),
          detail: t("gncLiveLab.verdictPhysicalHitPartialDetail", {
            miss: missText ?? "—",
          }),
        } as const;
      }
      return {
        kind: "physical-hit",
        label: t("gncLiveLab.verdictPhysicalHit"),
        detail: t("gncLiveLab.verdictPhysicalHitDetail", {
          miss: missText ?? "—",
          radius: targetRadiusText ?? "—",
        }),
      } as const;
    }

    if (missHit === false) {
      return {
        kind: "accuracy-fail",
        label: successRadiusText
          ? t("gncLiveLab.verdictAccuracyFail", { radius: successRadiusText })
          : t("gncLiveLab.verdictAccuracyFailNoRadius"),
        detail: missText
          ? t("gncLiveLab.verdictAccuracyFailDetail", {
              miss: missText,
              radius: successRadiusText ?? "—",
            })
          : t("gncLiveLab.verdictAccuracyFailDetailNoRange"),
      } as const;
    }

    if (missHit === true) {
      // If a separately graded footprint or time gate failed, expose that
      // secondary failure without renaming the accuracy pass as a collision.
      const physicalFail = meta?.missPhysicalHit === false;
      const tofFail = meta?.missTofMet === false;
      if (physicalFail || tofFail) {
        return {
          kind: "partial",
          label: t("gncLiveLab.verdictAccuracyPassPartial"),
          detail: t("gncLiveLab.verdictAccuracyPassPartialDetail", {
            miss: missText ?? "—",
            radius: successRadiusText ?? "—",
          }),
        } as const;
      }
      // Accuracy pass only. A null physical_hit explicitly means physical
      // impact was not evaluated, which the detail states next to the value.
      const advisories = runWarnings.value.length;
      return {
        kind: "accuracy-pass",
        label: successRadiusText
          ? t("gncLiveLab.verdictAccuracyPass", { radius: successRadiusText })
          : t("gncLiveLab.verdictAccuracyPassNoRadius"),
        detail:
          advisories > 0
            ? t("gncLiveLab.verdictAccuracyPassDetailAdvisories", {
                miss: missText ?? "—",
                radius: successRadiusText ?? "—",
                n: advisories,
              })
            : missText
              ? t("gncLiveLab.verdictAccuracyPassDetail", {
                  miss: missText,
                  radius: successRadiusText ?? "—",
                })
              : t("gncLiveLab.verdictAccuracyPassDetailNoRange"),
      } as const;
    }

    // 3. No engagement grade — fall back to the advisory-based verdict.
    if (runWarnings.value.length > 0) {
      return {
        kind: "warnings",
        label: t("gncLiveLab.verdictWarnings"),
        detail: t("gncLiveLab.verdictWarningsDetail", {
          n: runWarnings.value.length,
        }),
      } as const;
    }
    return {
      kind: "ready",
      label: t("gncLiveLab.verdictReady"),
      detail: t("gncLiveLab.verdictReadyDetail"),
    } as const;
  });

  const labVerdictClass = computed<string>(() => {
    // A resolved miss is as hard a failure as an invalid run — both red.
    if (
      labVerdict.value.kind === "invalid" ||
      labVerdict.value.kind === "accuracy-fail"
    ) {
      return "border-danger/50 bg-danger/[0.08] text-danger";
    }
    // Advisories-only and partial-success (accuracy pass but a secondary
    // gate failed) both read amber.
    if (
      labVerdict.value.kind === "warnings" ||
      labVerdict.value.kind === "partial"
    ) {
      return "border-warning/50 bg-warning/[0.08] text-warning";
    }
    // Physical-footprint hit, accuracy pass, and ready are green, with
    // deliberately distinct operator labels.
    return "border-success/50 bg-success/[0.08] text-success";
  });

  return {
    apogeeText,
    bothEmpty,
    errorMessage,
    errorSectionId,
    errorFieldPath,
    labVerdict,
    labVerdictClass,
    missText,
    missLabel,
    referenceDisplayLabel,
    runWarningCounts,
    runWarnings,
  };
}
