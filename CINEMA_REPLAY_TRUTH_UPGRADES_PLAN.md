# Cinema Replay — Truth Upgrades Plan

**Scope:** Close the three remaining *honest-limitation* gaps in the Stage‑4 3D
Cinema replay layer, promoting each from a client-side heuristic / visual aid to
a backend-authoritative source of truth.

| # | Gap | Current state | Target |
|---|-----|---------------|--------|
| 6 | **Crash detection** | Client heuristic (altitude floor + downward velocity) on the history-rate stream | Reconcile with backend `impact_event`; (opt.) backend impact velocity |
| 7 | **Impact circle** | Ground projection of the *current* rocket position, fixed CEP = 1 unit | Real predicted impact point + dispersion CEP from a ballistic estimator |
| 8 | **Stage events** | Client heuristic (`detectStageEvents` over subsampled history) | Authoritative C++ event log on `RunResponse.stage_events` |

> **Founding context.** The Cinema page (`web/src/views/stage4/Page44Cinema.vue`)
> is now **replay-only** — it reads the official `/api/runs` result and never
> runs an independent WASM physics sim. The three items below are the last
> places where the *displayed* physics is derived on the client instead of read
> from the backend run. None of them is a bug today (each is honestly labelled
> in code + the registries); this plan describes how to *upgrade* them to truth.

> **ملخص بالعربية.** هذه خطة لترقية ثلاث نقاط في طبقة العرض الثلاثي (السينما)
> من تقديرات تُحسب على العميل إلى مصدر حقيقة من الباكند: (٦) كشف الـ crash
> ليُطابق `impact_event` الرسمي، (٧) دائرة الاصطدام لتصبح تنبؤاً بالستياً حقيقياً
> بدل إسقاط أرضي بصري، (٨) أحداث المراحل لتأتي من سجل أحداث C++ موثوق بدل
> heuristic. كل بند مُقسَّم إلى مرحلة أمامية (بلا باكند) ومرحلة باكند، مع ملفات
> واختبارات ومعايير قبول وتسلسل وتقدير جهد.

---

## 0. Truth-source hierarchy (the principle this plan enforces)

The Cinema must obey one rule (the repo's **Rule #36 — no fabricated truth** +
**Rule #88 — KPI source provenance**):

```
backend authoritative log  >  backend per-sample telemetry  >  client heuristic over telemetry  >  visual placeholder
        (preferred)                  (acceptable)                 (label as advisory)              (must be labelled non-physics)
```

Every item below moves one rung up this ladder. Where a backend rung does not
exist yet, the plan splits into **Phase A** (frontend-only honesty / partial
truth, shippable now) and **Phase B** (backend work that delivers full truth).

---

## 6. Crash detection — heuristic → backend-reconciled truth

### 6.1 What it is today

`web/src/components/playground/crashDetector.ts` is a **pure-TS** stateful
detector fed the `SnapshotJs` stream during replay. It:

- Aggregates peak KPIs (apogee, max‑Q, max‑G, speed) — `updateFlightStats`.
- Fires a one-shot `CrashEvent` when, after arming (altitude rose above
  `3 × altitudeFloorM`), a frame satisfies **all** of
  (`altitude ≤ altitudeFloorM (1.0 m)` **and** `downVel ≥ minImpactVelDownMs`
  **and** `|vel| ≥ minImpactSpeedMs` **and** the phase is not already a
  landed phase) — `CrashDetector.update`, `crashDetector.ts:186`.
- Classifies severity by descent velocity — `classifyCrash`
  (`< 10` nominal · `10–30` hard · `30–100` high-speed · `≥ 100`
  catastrophic). Registered as **advisory_only** in
  `docs/system/APPROXIMATION_REGISTRY.yaml::crash_classification` (30 % band-edge
  budget, parity test `crashDetector.spec.ts`).

### 6.2 Why it is a limitation

1. **Two end-of-run authorities can disagree.** The backend already ships an
   honest end-of-run discriminator, `ImpactEvent` (`web/src/api/sim.ts:2311`):
   `kind ∈ {ground_impact, target_intercept, failed, horizon}`, `t_s`,
   `altitude_m`, `reason`.
   The Cinema's visual detector can fire a "crash" overlay on a frame the
   backend classifies as `failed` (technical runtime failure) or `horizon`
   (ran out of time), or *miss* an impact that happened between the
   `history_min_dt` samples it sees.
2. **The severity uses history-rate velocity, not the C++ end state.** The
   `impact_event` carries **no velocity** field today, so `classifyCrash`
   reads the subsampled `velNed[2]` — which under-resolves the true terminal
   velocity at impact.

### 6.3 Target

The crash overlay, camera shake, sound, and `crash_kind` become a **rendering of
the backend's end-of-run verdict**, with the velocity-band classifier kept as an
explicitly-advisory refinement.

### 6.4 Plan — Phase A (frontend reconciliation, no backend change)

**Goal:** the visual crash UX never contradicts `impact_event.kind`.

1. **Gate the detector against `impact_event`.** In `Page44Cinema.vue`, when the
   run resolves, read `sim.draft` / the mapped run's `impact_event` (already on
   the dataset meta — see `mapRunResponse`, `sim.ts:3390`+). Pass the backend
   `impact_event.kind` into the crash UX:
   - `ground_impact` → allow the crash overlay (current behaviour).
   - `failed` → show a **simulation failure** overlay, not a "crash"; label
     with the technical `impact_event.reason`.
   - `target_intercept` → show the authored success-volume entry, not a crash.
   - `horizon` → show **no** terminal overlay ("ran to time limit").
2. **Make `CrashDetector` advisory of the kind only.** Keep the visual detector
   for *timing the effect* (which frame to shake on) but take the **kind** from
   `impact_event`, not from `classifyCrash`, when a backend event exists.
   `classifyCrash` stays only as the sub-band refinement *within* a confirmed
   `ground_impact`.
3. **Provenance tag.** Stamp the crash summary panel with the source
   (`REAL_BACKEND` when `impact_event` drove the kind; `MOCK_PREVIEW` when only
   the heuristic was available) per Rule #88.

**Files:** `Page44Cinema.vue` (crash wiring ~`handleCrashSave`,
`crashEvent`), `crashDetector.ts` (no logic change — only how the result is
consumed), `CrashSummaryPanel.vue` (kind/label/source).
**Tests:** extend `crashDetector.spec.ts` + add a `Page44Cinema` reconciliation
spec asserting: `failed` ⇒ no crash overlay; `target_intercept` ⇒ success
overlay; `horizon` ⇒ no terminal overlay; `ground_impact` ⇒ overlay + severity band.
**Effort:** ~3–4 h. **No backend work. Ships independently.**

### 6.5 Plan — Phase B (backend impact velocity — full truth)

**Goal:** severity is keyed on the C++ terminal state, not the subsampled stream.

1. **C++:** at the end-of-run sample, capture the full-rate terminal velocity
   (the accumulators already run full-rate — `app.py:3370`). Add
   `impact_velocity_down_ms: float` (and optionally `impact_speed_ms`) to the
   impact event.
2. **schemas.py:** extend `ImpactEvent` (`schemas.py:7615`) with the two fields.
3. **sim.ts:** extend the `ImpactEvent` interface (`sim.ts:2311`).
4. **Frontend:** `classifyCrash(impact_event.impact_velocity_down_ms, phase)`
   when present; fall back to the history-rate value otherwise.

**Files:** `core_cpp/src/sim/simulator.cpp` (terminal capture), pybind binding,
`schemas.py`, `app.py`, `sim.ts`, `crashDetector.ts` consumer.
**Tests:** C++ unit (terminal velocity matches accumulator), schema round-trip,
`classifyCrash` reads the backend field.
**Effort:** ~5–6 h. **Depends on a C++ build.**
**Registry:** update `crash_classification` notes — `truth_source` becomes the
C++ terminal velocity once Phase B lands (drop the "no higher-fidelity model"
clause).

---

## 7. Impact circle — visual ground projection → ballistic prediction

### 7.1 What it is today

`ImpactCircle` (a Three.js group) is created at scene setup
(`Page44Cinema.vue:615`) and updated each frame
(`Page44Cinema.vue:919`):

```ts
// Predicted impact = ground projection of current rocket position
// until a ballistic estimator drives it. CEP = 1 scene unit ...
impactCircle.update([built.group.position.x, 0, built.group.position.z], 1.0, null)
```

i.e. it drops a fixed-radius ring straight **down** from wherever the rocket is
*right now*. It is **not** a prediction of where the vehicle will land, and the
CEP (1 scene unit) is a constant visual marker, not a dispersion estimate. It is
labelled honestly in code + `MOCK_DEBT::physics-rendering-keplerian-backend-pending`.

### 7.2 Why it is a limitation

- It **looks** like an impact prediction (a ring on the ground ahead of the
  vehicle) but tracks the instantaneous sub-vehicle point, so an operator could
  misread it as range-safety guidance. The pre-existing comment flags exactly
  this risk.
- No dispersion → the CEP communicates a false precision (always 1 unit).

### 7.3 Target

A ring centred on the **predicted ground-impact point** with a radius equal to
the run's **dispersion CEP** (when a Monte-Carlo run exists) or a single-shot
free-fall prediction (deterministic run).

### 7.4 Plan — Phase A (frontend honesty, immediate)

**Goal:** stop implying a prediction we don't have.

1. **Relabel + restyle** the ring as a **"current ground track"** marker
   (distinct colour / dashed) with a tooltip/legend entry stating it is the
   sub-vehicle point, **not** a predicted impact. OR
2. **Hide it** entirely until Phase B lands (gate `impactCircle.setEnabled` on a
   `predictedImpactAvailable` flag that is currently always false).

Pick (1) if the sub-vehicle marker has UX value; pick (2) if any chance of
range-safety misread is unacceptable. **Recommended: (1)** — keep the marker but
make its meaning unambiguous.
**Files:** `Page44Cinema.vue` (impact-circle update + legend), `ImpactCircle`
component (style/label).
**Tests:** source-text/mount spec asserting the legend/label text + that the
radius is not presented as CEP.
**Effort:** ~2 h. **No backend.**

### 7.5 Plan — Phase B (real ballistic impact predictor)

**Goal:** a true predicted impact point + CEP.

1. **Predictor (C++ preferred):** add a free-fall / drag-ballistic impact-point
   integrator that, from any in-flight state `(pos, vel, mass, aero)`, integrates
   to ground and returns the impact `(downrange, crossrange)` (or lat/lon). The
   repo already has `core_cpp/src/mission/lambert_ballistic.cpp` (transfer
   solver) as a starting point; a forward free-fall integrator is the smaller
   addition. Expose via WASM (`predict_impact_point(state) → {x, z}`) **or** as a
   server field (see step 2). The orbital propagator referenced by
   `physics-rendering-keplerian-backend-pending` is a *different* gap (orbital
   visualiser) — do **not** conflate; impact prediction is sub-orbital ballistic.
2. **CEP from dispersion:** when the operator ran a Monte-Carlo dispersion
   (`/api/runs/montecarlo`, already wired — `useSimStore.startMockRun` MC path),
   compute the CEP from the impact-point scatter and ship it on the response
   (`predicted_impact: { x_m, z_m, cep_m }`). Single-shot runs ⇒ `cep_m = null`
   (no dispersion ⇒ no honest CEP — Rule #36).
3. **Frontend:** drive `impactCircle.update([x, 0, z], cep_m ?? <small>, …)` from
   the backend field; centre on the predicted point, radius = CEP.

**Files:** `core_cpp` predictor + binding **or** `app.py` MC aggregation,
`schemas.py` (`PredictedImpact`), `sim.ts` (interface + `mapRunResponse`),
`Page44Cinema.vue`.
**Tests:** C++ predictor unit (known projectile range), MC CEP aggregation unit,
schema round-trip, Cinema mount spec (ring centres on backend point).
**Effort:** ~8–12 h (C++ predictor + MC aggregation). **Depends on C++ build.**
**Registry:** add a dedicated `cinema-impact-prediction-pending` MOCK_DEBT entry
(the current code points at the *orbital* keplerian entry, which is the wrong
gap); remove it when Phase B lands.

---

## 8. Stage events — heuristic → authoritative C++ event log

### 8.1 What it is today

`mapRunResponse` calls `detectStageEvents(run.history)`
(`web/src/api/sim.ts:3449`), a **heuristic** in
`web/src/lib/stageEventDetection.ts` that walks the **subsampled** snapshot
stream for **mass + thrust discontinuities** (ignition, burnout, cold-stage
separation, fairing/drop-tank, dual-thrust step). The detected indices feed
`meta.stageEventIndices` so the downsampler can pin them through the 10 K stride.

The C++ Simulator **already** fires `mass_model_->execute_separation(t_)` at
every transition (`core_cpp/src/sim/simulator.cpp:~900`), and the server already
ships a **per-snapshot** boolean `stage_separation_event`
(`py_glue/m13_py/server/schemas.py:5389`, populated at `:5440`) — but there is
**no authoritative event *log*** (with kinds + stage indices), and the per-sample
boolean does not even reach the TS `TelemetrySample`.

### 8.2 Why it is a limitation

The heuristic is good enough for "every discontinuity the operator can see on a
chart" but, per `MOCK_DEBT::rule-91-backend-stage-events-pending`, it **cannot**
reach three kinds without backend help:

1. **MIRV / PBV spawn** without a mass drop (bus spins thrusters down before
   release — smooth mass + thrust, no edge).
2. **Hot-staging overlap onset** (stage‑2 ignites while stage‑1 still fires — the
   thrust sum never dips below the on-threshold).
3. **Pulse-coast-pulse** where the inter-pulse coast is shorter than
   `history_min_dt` (the coast vanishes into one sample step).

It also cannot label **sub-kinds** (cold-stage vs fairing vs MIRV-spawn).

### 8.3 Target

An authoritative `RunResponse.stage_events` log emitted by the C++ Simulator,
consumed by `mapRunResponse` (heuristic kept only as the legacy fallback), and
rendered as labelled markers on the chart / track / 3D trail / scrubber.

### 8.4 Plan — Phase A (wire the existing per-sample flag, partial truth)

**Goal:** surface the truth the backend *already* emits, cheaply.

1. **Plumb `stage_separation_event` to TS.** Add it to the `TelemetrySample`
   interface (`sim.ts`) and carry it in `mapRunResponse`. It is a real backend
   separation marker (one boolean per sample) — strictly better than inferring
   separation from mass deltas for the cold-stage case.
2. **Prefer it in the index builder.** Where `detectStageEvents` infers a
   "separation" index, override/confirm with the sample's
   `stage_separation_event === true`. Keep the heuristic for ignition / burnout /
   thrust-step (no backend flag for those yet).
**Files:** `sim.ts` (interface + map), `stageEventDetection.ts` (consume the
flag). **Tests:** `stageEventDetection.spec.ts` — separation index comes from the
flag when present. **Effort:** ~3 h. **No new backend.**

### 8.5 Plan — Phase B (authoritative event log — the full sweep)

This is already fully specified in
`docs/system/MOCK_DEBT.yaml::rule-91-backend-stage-events-pending`. Implement it:

1. **C++** (`core_cpp/src/sim/simulator.cpp`): capture each transition at the
   existing `mass_model_->execute_separation(t_)` site into
   `std::vector<StageEventOut> stage_events_` with
   `{ kind, t_s, stage_idx_before, stage_idx_after }`. Kinds:
   `ignition | burnout | separation | fairing | drop_tank | mirv_spawn | thrust_step`.
2. **pybind11:** expose `get_stage_events()`.
3. **schemas.py:** add `StageEventReport` model and
   `RunResponse.stage_events: Optional[List[StageEventReport]] = None`.
4. **app.py** (`run_sim`): populate `stage_events` from the Simulator getter.
5. **sim.ts** (`mapRunResponse`): **use `run.stage_events` when present**; fall
   back to `detectStageEvents(run.history)` only when the field is absent
   (legacy fixtures). The downstream structural primitive
   (`RequiredSampleIndices.stageEvents` + `meta.stageEventIndices`) is **already
   shipped** — only the data *source* swaps.

**Files:** C++ simulator + binding, `schemas.py`, `app.py`, `sim.ts`.
**Tests:** C++ unit (MIRV / hot-stage / fast-pulse archetypes the heuristic
misses now resolve), schema round-trip, `mapRunResponse` prefers backend events,
and (per the MOCK_DEBT note) extend `stageEventDetection.spec.ts` to *document*
the heuristic's under-detection on those 3 archetypes.
**Effort:** ~8–10 h. **Depends on C++ build.**

### 8.6 Plan — Phase C (render the markers — `rule-91-chart-wire-pending`)

Independent UI sweep already specified in
`MOCK_DEBT::rule-91-chart-wire-pending`:

1. Each downsampler call site (`Page42Charts.vue`, `Page43Map.vue`,
   `Page44Cinema.vue` trail, `Page45Review.vue` scrubber) passes
   `stageEvents: dataset.meta.stageEventIndices` in its `downsampleSamples`
   options.
2. Plotly: labelled vertical markers (`shapes` + `annotations`) per event kind.
3. Cesium: billboard pins. 4. Scrubber: "Jump to next stage event" buttons.
4. **Cinema 3D:** a small label/marker on the `FlightTrail` at each event index.

**Effort:** ~4–6 h. **No backend. Can ship after Phase A or B.**

---

## 9. Sequencing & dependencies

```
#6 Phase A ─┐                         (frontend-only, ship now)
#7 Phase A ─┤── independent, parallel (frontend-only, ship now)
#8 Phase A ─┘

#8 Phase C  ── depends on 8A or 8B for richer kinds, but the index
               primitive already exists → can start after 8A.

#6 Phase B ─┐
#7 Phase B ─┤── each needs one C++ build; independent of each other
#8 Phase B ─┘   (8B supersedes 8A's flag-plumbing for separation).
```

**Recommended order:** 6A → 7A → 8A (one frontend PR, all honesty/partial-truth,
low risk) → 8C (markers) → then the C++ phases 8B → 6B → 7B as backend capacity
allows.

## 10. Effort summary

| Item | Phase A (frontend) | Phase B (backend) | Phase C |
|------|-------------------|-------------------|---------|
| #6 Crash | ~3–4 h | ~5–6 h | — |
| #7 Impact circle | ~2 h | ~8–12 h | — |
| #8 Stage events | ~3 h | ~8–10 h | ~4–6 h |

**Frontend-only total (shippable without a C++ build): ~8–9 h.**

## 11. Risk register

| Risk | Mitigation |
|------|------------|
| Backend `impact_event` velocity changes break `classifyCrash` bands | Phase B keeps `classifyCrash` thresholds; only the *input* velocity source changes. Parity test pins bands. |
| Stage-event log diverges from heuristic on legacy fixtures | `mapRunResponse` falls back to the heuristic when `stage_events` is absent → bit-exact on old fixtures (Rule #20). |
| Impact predictor adds per-frame cost | Predict once per run (or per MC batch), not per render frame; cache on the dataset meta. |
| MC CEP shown for a single-shot run (false precision) | `cep_m = null` ⇒ render a single point / small fixed marker explicitly tagged "no dispersion". |
| Removing the impact-circle's misleading look regresses a UX expectation | Phase A relabels rather than deletes; the marker stays, its meaning is corrected. |

## 12. Registry / MOCK_DEBT bookkeeping

On completion, update:

- `docs/system/MOCK_DEBT.yaml::rule-91-backend-stage-events-pending` → **closed**
  by §8.5; `rule-91-chart-wire-pending` → closed by §8.6.
- Add `cinema-impact-prediction-pending` (replaces the *mis-pointed* reference to
  the orbital `physics-rendering-keplerian-backend-pending` in
  `Page44Cinema.vue:920`); close it on §7.5.
- `docs/system/APPROXIMATION_REGISTRY.yaml::crash_classification` → update
  `truth_source` to the C++ terminal velocity once §6.5 lands.

## 13. Acceptance checklist

- [ ] **6A** Cinema crash overlay matches `impact_event.kind` (ground_impact ⇒
      crash; failed ⇒ failure marker + reason; target_intercept ⇒ success;
      horizon ⇒ no terminal overlay);
      crash summary carries a source tag. Tests green.
- [ ] **6B** `ImpactEvent` carries terminal velocity; `classifyCrash` reads it;
      registry `truth_source` updated.
- [ ] **7A** Impact ring is unambiguously labelled "current ground track" (not a
      prediction); no CEP claim. Test asserts the label.
- [ ] **7B** Ring centres on a backend-predicted impact point; radius = MC CEP
      (or null ⇒ point); MOCK_DEBT entry closed.
- [ ] **8A** `stage_separation_event` reaches TS and drives the separation index.
- [ ] **8B** `RunResponse.stage_events` authoritative log consumed by
      `mapRunResponse`; heuristic kept as fallback; MIRV/hot-stage/fast-pulse
      archetypes resolve. Legacy fixtures bit-exact.
- [ ] **8C** Chart / track / trail / scrubber render labelled stage-event
      markers.
- [ ] `npm run typecheck` green; affected suites green; eslint no new errors;
      C++ unit tests green for any Phase B.

---

*Authored 2026-06-17 as the follow-up plan to the Cinema replay-parity fixes
(#1 broken re-run, #2 mission staleness, #3/#4 fin+thrust threading). Items #6/#7/#8
were deferred from that change as honest limitations; this document is their
implementation path.*
