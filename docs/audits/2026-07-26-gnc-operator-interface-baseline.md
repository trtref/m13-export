# J-GNC-UI-00 — GNC operator-interface inventory and baseline

**Date:** 2026-07-26  
**Status:** Complete; the acceptance gate for `J-GNC-UI-00` is satisfied.  
**Canonical route:** `/stage/gnc/live-lab`

The machine-readable source of this report is
[`gnc_operator_interface_baseline.v1.json`](gnc_operator_interface_baseline.v1.json).
Runtime measurements and screenshot hashes are in
[`runtime-baseline.json`](evidence/gnc-operator-interface/2026-07-26/runtime-baseline.json).

## Outcome

The current GNC surface is now pinned before any information-architecture
move:

- 17 operator questions/surfaces have a named owner, source, execution
  context/time basis, shape, semantic role, unit/frame, validity rule,
  prediction/limit contract, timing window, and refresh cost.
- The inventory matches 14 inspector rails, 7 chart pages, and 29 registered
  charts exactly.
- Mission reference, no-control diagnostic reference, and current
  closed-loop result are three distinct trajectory roles with separate
  identity and validity contracts.
- Route ownership remains singular: Live Lab owns design-time GNC decisions,
  GCS Live owns real-time safety/command/link health, and GCS Analysis owns
  archived replay. No separate GNC Analysis or Dashboard route exists.
- Every unavailable field is explicit. No value was invented to complete the
  visual baseline.

The next phase may define the view model and source contracts, but it must
preserve this inventory and may not create duplicate routes or silently
substitute missing backend data.

## Source and ownership findings

| Concern | Authoritative surface/source | Finding |
|---|---|---|
| GNC configuration and diagnosis | `GncFlowView.vue` + `GncLiveComparisonPanel.vue` | Primary operator decision surface |
| Mission reference | `Page26Trajectory.vue` → adopted mission artifact → Live Lab binding | Authored reference; never the current result |
| No-control baseline | Explicit `/api/runs` request with passthrough GNC stack | Diagnostic comparison only |
| Current closed loop | Exact visible GNC/vehicle/mission/simulation request → `/api/runs` | Cleared on semantic input change; accepted only for matching request identity |
| Live link and flight command | `GcsLiveView.vue` + GCS WebSocket | GCS-owned; not duplicated into Live Lab |
| Replay and post-flight analysis | `GcsAnalysisView.vue` + `ReplayPlayer.vue` | GCS post-flight owner |
| Predicted impact/dispersion | Awareness API + `PredictiveTrajectoryLayer.vue` | GCS live owner; 1 Hz polling |

Eight mounted shared components were classified before any new component is
created. The Live Lab remains the sole Stage 3 operator surface; the removed
standalone analysis workspace is not grounds for a second route.

## Wire availability

| Quantity | Live Lab state | Contract |
|---|---|---|
| Flight phase | Available | Published `TelemetrySample.phase` / `GncTraceSample.phase` |
| MET | Available | Simulation time `TelemetrySample.t`; request elapsed time remains browser wall-clock |
| Link freshness | Unavailable in Live Lab | GCS live owner |
| Recording status | Unavailable | Backend need `GNC-UI-BE-RECORDING-STATUS` |
| Power health | Unavailable | Backend need `GNC-UI-BE-POWER-TELEMETRY` |
| Actuator command/position | Available | Run history and GNC allocation trace |
| Predicted impact/dispersion | Available in GCS only | Awareness API contract |
| Configured limits | Available where published | Response sidecars/authored settings only |

Acceptance metrics remain a backend controller-class benchmark. Their
population/window metadata is not currently published, so
`GNC-UI-BE-ACCEPTANCE-POPULATION` records that need. Percentiles remain absent
until a declared population, window, formula, and sample count exist.

## Metric truth

- Miss and apogee use backend full-rate accumulators; they are not recomputed
  from downsampled chart history.
- Interval mean divides the finite displayed-value sum by the finite displayed
  sample count, and exposes the count and actual coverage.
- Interval rate is `(last value - first value) / (last time - first time)` over
  the finite displayed samples in the selected inclusive interval. It is
  unavailable for fewer than two samples or a non-positive time delta.
- Acceptance values come verbatim from `RunResponse.acceptance`; the browser
  does not re-grade an undeclared sample population.
- Terminal/end-state labels preserve backend termination identity. Horizon or
  numerical failure is not presented as ground impact, and absent/non-finite KPI values
  render unavailable.

## Runtime baseline

The evidence harness logs in to the real application and confirms the real
simulation-settings gate. It marks Vehicle and Mission approved in frontend
dependency state solely to traverse the route guard; it seeds no draft,
backend record, telemetry, metric, signature, or catalog scenario. It selects
Manual immediately after confirmation so the deliberately incomplete
route-access harness cannot dispatch an auto-run.

| Viewport | FPS over measured 2 s | DOM nodes | Chart scroller client/total | Horizontal overflow | Accessibility scan |
|---|---:|---:|---:|---:|---|
| 1920×1080 | 60.53 | 941 | 738 / 2072 px | 0 px | clean |
| 1366×768 | 60.98 | 942 | 426 / 2072 px | 0 px | clean |
| 1024×768 | 60.69 | 944 | 392 / 2183 px | 0 px | clean |

At all three sizes:

- document and cockpit horizontal overflow are `0 px`;
- the chart stack owns vertical overflow with `overflow-y:auto`, and its
  bottom was reached programmatically;
- there is exactly one visible `main` landmark;
- visible nameless interactives, unlabeled form controls, and duplicate IDs
  are all zero;
- browser console errors, uncaught page errors, and failed HTTP responses are
  all zero.

The cold Vite development navigation measured FCP `1100 ms`, LCP `1464 ms`,
and three long tasks totalling `1112 ms`. This is a development-server
baseline, not a production performance claim; steady-state rendering is near
60 FPS. The accessibility scan is a deterministic visible-name/label/ID/
landmark check, not a substitute for a full axe or manual assistive-technology
audit.

Screenshots:

- [`settings-gate-1920x1080.png`](evidence/gnc-operator-interface/2026-07-26/settings-gate-1920x1080.png)
- [`cockpit-1920x1080.png`](evidence/gnc-operator-interface/2026-07-26/cockpit-1920x1080.png)
- [`cockpit-1366x768.png`](evidence/gnc-operator-interface/2026-07-26/cockpit-1366x768.png)
- [`cockpit-1024x768.png`](evidence/gnc-operator-interface/2026-07-26/cockpit-1024x768.png)

## Defects closed while pinning the baseline

- Rehydrating a GNC spec previously retained only selected expert/unstructured
  `control_tuning` keys, allowing UI defaults to masquerade as runtime truth.
  `applyControlTuning` now retains the complete finite wire bag in
  `control.params` while preserving typed UI projections.
- The Live Lab nested a second `main` landmark inside the application shell.
  The inner surface is now a labelled `section`.
- The test fixtures for the 18-member analysis registry, actuator search
  results, Plotly loading, current source contracts, and optimistic-concurrency
  round-trip were brought back into agreement with the live contracts.
- An inline SVG favicon removes the baseline-only `/favicon.ico` 404 without
  adding a network dependency.

## Verification

- Vitest: `411/411` passed across the Live panel, Flow view, event strip,
  moment/interval analysis, focus workspace, diagnostics, settings, review,
  Page 2.6 reference binding, route retirement, baseline inventory, and GNC
  spec composition.
- Playwright: `2/2` passed for supported viewport fit, accessible control
  naming, single landmark, explicit horizontal scrolling, and reachable
  vertical chart content.
- Evidence capture: passed its fail-loud gate with zero console, page, or HTTP
  failures.
- ESLint on touched files: zero errors. The repository file
  `GncFlowView.vue` still carries 48 pre-existing formatting warnings outside
  this change, so `--max-warnings 0` remains red without a broad unrelated
  reformat.
- Repository-wide `vue-tsc` remains red from unrelated concurrent contract
  drift (notably Hardware/Stage 6, launcher fixtures, Design Studio exports,
  and existing GNC API/panel declarations). No reported error points to the
  new inventory, baseline tests, capture harness, `gncSpecToDraft` change, or
  the Live Lab landmark change.

## Acceptance decision

`J-GNC-UI-00` is complete: the source of every current v1 surface group is
known, unavailable values are explicit, trajectory identities are distinct,
duplicate route ownership is prohibited, and the next phase is machine-gated
by both static and runtime regression assets.
