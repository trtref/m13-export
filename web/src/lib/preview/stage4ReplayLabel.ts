// SPDX-License-Identifier: Apache-2.0
// web/src/lib/preview/stage4ReplayLabel.ts
//
// GAP-29/30 — honest Stage-4 Cinema replay source label.
//
// Root cause: `Page44Cinema.vue` labelled the cached telemetry source with a
// hard-coded "Stage 4 verified run" string, rendered by `PreviewMultiView`
// (`preview-source-label`). That claim was UNCONDITIONAL — it stood even when
// the run was stale (the operator edited the vehicle / mission after the run,
// so `useSimStore.runResultIsStale` is true) and even when a fresh run can no
// longer be reproduced (the stage was reached by a direct link with the
// prerequisites now invalid). The operator read "verified" next to a replay
// that no longer matches the signed design.
//
// This pure mapping keeps the label truthful:
//   * fresh (not stale)  → "Stage 4 verified run"
//   * stale              → "Stage 4 replay — stale, re-run to verify"
//
// It is a pure function (no Vue reactivity) so the label semantics are unit-
// testable without mounting the 1900-line Cinema view (Rule #23 shared-helper,
// Rule #56 semantic-conditional label).

/** True → the replay no longer matches the live signed vehicle/mission. */
export function stage4ReplayLabel(isStale: boolean): string {
  return isStale
    ? "Stage 4 replay — stale, re-run to verify"
    : "Stage 4 verified run";
}
