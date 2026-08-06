> Rule #91 — Multi-Stage Event Preservation Discipline (Downsampler ↔ Stage Transition Coverage)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #91 — Multi-Stage Event Preservation Discipline (Downsampler ↔ Stage Transition Coverage)

> أُسِّسَت **2026-06-05** بَعد F-EXPERT-D7: `telemetry-downsample.ts::RequiredSampleIndices` يَحوي 4 events فَقَط (launch / apogee / maxQ / impact). JIHAD يَدعَم 18+ archetype مُتَعَدِّد المَراحِل (cold-staging 2/3-stage، hot، multi-pulse SRM، dual-thrust، strap-on، fairing/drop-tank، MIRV — AGENTS.md §6.3). الـ stage transitions (ignition 0→80 kN، separation 700→200 kg) تَقَع بَين stride boundaries في الـ 10K-cap → الـ Plotly chart يَنسَى الـ discontinuity وَ يَرسُم ramp ناعِم → operator يَفتَرِض single-stage → controller selection wrong.
>
> Founding instance خامِس-عَشَر لِـ Rule #58. الـ pattern: الـ 4-event taxonomy كانَت تَكفي single-stage، الـ archetypes المُتَعَدِّدَة المَراحِل تَتَجاوَزها silently.

#### القاعِدَة في سَطر واحِد

> **«كُلّ downsampler يُغَذّي operator-facing chart / map / trail لِـ multi-stage telemetry يَجِب أن يَكشِف stage transitions (ignition + burnout + separation + thrust step) عَبر `detectStageEvents` heuristic، وَ يُمَرِّر الـ indices إلى `RequiredSampleIndices.stageEvents` لِيَنجو الـ 10K-cap stride. الـ wider sweep يُضيف authoritative event log مِن C++ Simulator (`mass_model_->execute_separation`) إلى الـ wire لِيَستَبدِل الـ heuristic بِـ ground truth.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Downsampler call على telemetry تُرسَم لِلمُشَغِّل | يَجِب تَمرير `stageEvents: meta.stageEventIndices` في الـ `RequiredSampleIndices` |
| `mapRunResponse` (الـ wire shaper) | يَستَدعي `detectStageEvents(run.history)` + يَكتُب الـ indices إلى `dataset.meta.stageEventIndices` |
| إضافَة archetype جَديد | يَجِب أَن يُولِّد الـ Simulator events يَكشِفها الـ heuristic. لَو الـ archetype يَستَخدِم event غَير قابِل لِلكَشف (مَثَلاً MIRV spawn بِدون mass drop) → `MOCK_DEBT::rule-91-backend-stage-events-pending` |
| Session تَلمِس chart/map/trail downsampler | الـ closure note يُؤَكِّد: «Rule #91: stageEvents مُمَرَّرَة، multi-stage fixture يُؤَكِّد survival» |

#### الـ 3 أَنماط مَحظورَة + مَسموحَة

```typescript
// ❌ النَمَط 1: downsample بِدون stageEvents
downsampleSamples(samples, 10_000, { apogee, maxQ, impact })  // multi-stage events lost

// ❌ النَمَط 2: detector غَير مُستَدعى في mapRunResponse
return { samples, meta: { /* no stageEventIndices */ } }

// ❌ النَمَط 3: thresholds مُختَلِفَة عَن الـ canonical
if (thrust < 50) ...  // ← magic، لَيس IGNITION_OFF_THRUST_N

// ✅ النَمَط 1: downsample مَع stageEvents
downsampleSamples(samples, 10_000, { apogee, maxQ, impact, stageEvents: meta.stageEventIndices })

// ✅ النَمَط 2: mapRunResponse populates the indices
const events = detectStageEvents(run.history)
return { samples, meta: { /* ... */ stageEventIndices: stageEventIndices(events) } }

// ✅ النَمَط 3: canonical constants (Rule #23 SoT)
import { IGNITION_OFF_THRUST_N } from '@/lib/stageEventDetection'
```

#### Pattern Reference

- **Founding**: `web/src/lib/stageEventDetection.ts` (pure heuristic detector + thresholds constants) + `telemetry-downsample.ts::RequiredSampleIndices.stageEvents` (MUST-keep field) + `api/sim.ts::mapRunResponse` (يَستَدعي الـ detector + يَكتُب الـ indices) + `lib/mock-telemetry.ts::TelemetryDataset` (interface field).
- **Test coverage**: 21 detector tests + 7 downsampler integration tests = **28 tests**.
- **Anti-pattern reference (الـ founding)**: pre-J-EXPERT-D7.RULE91 الـ Plotly chart كانَ يَستَدعي downsampler بِدون stage transitions → Gehad2 stage-2 ignition spike (0→80 kN في tick واحِد) يَقَع بَين stride boundaries → chart يَرسُم smooth ramp → operator يَفتَرِض single-stage → controller wrong.

#### Scope + Enforcement

تَنطَبِق على downsampler calls لِـ Plotly (Page 4.2) + Cesium (Page 4.3) + Three.js trail (Page 4.4) + scrubber (Page 4.5). **الـ closed status (founding J-EXPERT-D7.RULE91)**: الـ structural primitives (detector + RequiredSampleIndices field + mapRunResponse wire + mock interface field) كُلُّها مَبنيَّة + tested. الـ wider sweeps:

| Session | المُحتَوى |
|---|---|
| `J-R7.RULE91.CHART-WIRE` (~3h) | Plotly + Cesium يَستَخدِمان `meta.stageEventIndices` في الـ downsampler call + يَرسُمان vertical markers مَع labels |
| `J-R7.RULE91.BACKEND-EVENTS` (~5h) | C++ Simulator يَتَتَبَّع authoritative event log + pybind binding + Pydantic `RunResponse.stage_events` + `mapRunResponse` يَستَخدِم backend events لَو حاضِرَة (heuristic كَ fallback) |
| `J-R7.RULE91.GATE` (~3h) | `tools/check_multi_stage_event_preservation.py` CI gate يَستَخدِم multi-stage fixtures (Gehad2، Atlas-V، AIM-9) |

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #91 |
|---|---|
| **#23** Reusability | thresholds + detector pure functions — لا duplicate في كُلّ chart caller |
| **#36** Output Provenance | chart مَربوط بِـ `run.history` snapshots حَقيقيّة، events traceable إلى mass + thrust fields |
| **#51** KPI Truth | #51: peak KPIs مِن backend truth؛ #91: event TIMING مِن backend (بَعد الـ wider sweep). الاثنان: "backend truth survives downsample" |
| **#56** Label Semantic | Plotly markers تَحمِل labels مُحَدَّدَة (ignition/burnout/separation/thrust_step) — Rule #56 يَفرِض label يَتَطابَق مَع event kind |
| **#85** Visual-Physics | Cinema + Map + Charts كُلُّها تَعرِض trajectories — #91 يَحرُس multi-stage transitions تَبقى مَرئيَّة |
| **#58** Self-Audit | founding instance خامِس-عَشَر |

#### F91 fault class

اِنظُر الـ summary table أَدناه (entry F91).

#### السُؤال 82 في الـ checklist

**Multi-Stage Event Preservation (Rule #91)** — هَل أَيّ downsampler call (Plotly/Cesium/Three.js/scrubber) يَستَخدِم 4-event RequiredSampleIndices فَقَط بِدون `stageEvents: meta.stageEventIndices`؟ هَل `mapRunResponse` يَستَدعي `detectStageEvents` + يَكتُب الـ indices؟ هَل أَيّ archetype مُتَعَدِّد المَراحِل ينتِج events لا يَكشِفها الـ heuristic (يَجِب MOCK_DEBT entry)؟ هَل الـ thresholds مُستَخدَمَة مِن canonical constants (لَيس magic numbers)؟ هَل الـ Plotly chart يَرسُم vertical markers مَع labels لِكُلّ stage event (wider sweep)؟ السُؤال الحاسِم: «لَو فَحَصتُ chart لِصاروخ 2-stage بَعد downsample، هَل الـ stage ignition + separation discontinuities مَرئيَّة، أَم الـ chart يَبدو single-stage smooth ramp؟»

---
