> Rule #102 — Meaning-Contract Discipline (Semantic Role ↔ Engineering Claim Agreement)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #102 — Meaning-Contract Discipline (Semantic Role ↔ Engineering Claim Agreement)

> أُسِّسَت **2026-06-09** بَعد سلسلة أَسئِلَة مِن المُستَخدِم حول مسار الـ GNC المرجعي: «هل المسار الذي نضبط على أساسه التحكم هو مسار المحاكاة بدون تحكم؟ ... ما القاعدة التي يجب أن تُضاف؟ ... لا أريد القاعدة مخصصة لهذا الخطأ فقط». الـ gap لَم يَكُن backend gap، ولا wiring gap، ولا behavioral-effect gap فَقَط. الـ artifact كانَ موجوداً ومُرسوماً ومُستَمَداً مِن simulation حقيقيّة، لَكِنّ **اسمه ودوره الهندسيّ** كانا يَسمحان بِفهم خاطئ: `reference` قد تُقرأ كـ commanded/control reference، بينما الموجود قد يكون no-control baseline للمقارنة فقط.
>
> القاعدة العامة: لا يكفي أن يكون الشيء «موجوداً + موصولاً + مختبراً + يؤثّر». يجب أن يكون **معناه الهندسيّ مطابقاً للاسم والقرار الذي سيُبنى عليه**. أي concept يَظهر للمُشغّل، أو يَدخل chain توقيع/اعتماد، أو يَحمل اسماً هندسياً قوياً، يجب أن يملك Meaning Contract صريحاً.

#### القاعِدَة في سَطر واحِد

> **«كُلّ artifact / API field / status / visualization / label في DAL ≥ B يؤثّر على قرار هندسي أو تشغيلي يجب أن يملك Meaning Contract صريحاً: ما دوره، ما ليس دوره، من ينتجه، من يستهلكه أو يقيّمه، ما القرارات المسموحة بناءً عليه، وما التأويلات الممنوعة. الاسم لا يجوز أن يدّعي دوراً لا يملكه.»**

#### الـ Meaning Contract الإلزامي

| الحقل | المطلوب |
|---|---|
| `semantic_role` | الدور الحقيقي: `baseline` / `reference` / `commanded` / `actual` / `estimate` / `telemetry` / `validation` / `readiness` / `safety_envelope` / `certification_evidence` / غيرها |
| `means` | ماذا يعني هندسياً بدقّة |
| `does_not_mean` | ماذا لا يعني، خصوصاً المعنى الذي قد يتبادر للمُشغّل |
| `source_of_truth` | الـ backend/schema/model/driver الذي ينتجه |
| `producer` | الوظيفة أو الخدمة التي تحسبه |
| `consumer_or_evaluator` | من يستهلكه أو يقارنه أو يقرر بناءً عليه |
| `allowed_operator_decisions` | القرارات المسموحة بناءً عليه |
| `forbidden_interpretations` | التأويلات الممنوعة صراحةً |
| `evidence` | test/audit/doc path يثبت أن المعنى لا يخالف الاسم |

#### الحالات الإلزامية

أي مفهوم جديد أو مُعدّل في DAL ≥ B يحتاج Meaning Contract إذا كان:

- يظهر للمُشغّل أو reviewer باسم قوي: `reference`, `target`, `commanded`, `actual`, `truth`, `validated`, `ready`, `safe`, `certified`, `complete`, `baseline`, `telemetry`, `prediction`, `phase`, `authority`, `envelope`.
- يدخل في chart/KPI/status/legend يُستخدم لاتخاذ قرار هندسي.
- يدخل في sign/cert/flight-readiness evidence.
- يُعاد استخدام نفس اسمه لمعنيين مختلفين عبر الـ UI/backend/firmware.

#### أنماط ممنوعة

| ❌ الاسم/الادّعاء | ✅ المطلوب |
|---|---|
| `reference` لمسار مقارنة فقط | `no_control_baseline` أو `comparison_baseline`، إلا إذا كان فعلاً command/reference يقرأه guidance/control |
| `validated` لنجاح schema فقط | `schema_validated`، ولا يُسمّى `flight_validated` إلا بوجود evidence flight/bench حسب Rule #5/#95 |
| `ready` لشيء sim-ready | `sim_ready`، ولا يُسمّى `flight_ready` إلا إذا اجتاز شروط flight-ready المقابلة |
| `actual` لمسار simulation/prediction | `simulated_actual` أو `predicted`, و`actual` يُحجز للـ telemetry/recorded execution حسب السياق |
| `phase` يخلط authored guidance phase مع observed flight phase | `planned_guidance_phase` مقابل `estimated_flight_phase` |
| `safe` بلا safety case أو envelope evidence | `within_model_envelope` أو `not_evaluated_for_safety` حسب الحقيقة |

#### الـ semantic_contract_test contract

كُلّ session تُغيّر مفهوماً أو تسمية أو field في DAL ≥ B يحمل معنى هندسياً يجب أن تضيف أو تحدّث فحصاً واحداً على الأقل من هذا النوع:

1. **Positive meaning test**: يثبت أن الـ intended consumer/evaluator يستهلك الـ artifact للدور المُعلن، أو أن الـ artifact مُعلَن صراحةً كـ display-only / baseline-only ولا يدخل قرار control/cert.
2. **Negative meaning test**: يثبت أن التأويل الممنوع لا يمكن أن يحدث: لا label مضلّل، لا API field باسم أقوى من دوره، لا feeding إلى consumer خاطئ، لا legend يجعل baseline يبدو command.
3. **Rename/split test عند الاشتراك اللفظي**: إذا نفس term يخدم معنيين، يُقسَم إلى اسمين أو تُضاف طبقة contract تمنع الالتباس.

الـ wiring tests و Rule #99 differential tests لا تكفي وحدها هنا. قد يَصِل الـ field ويُغيّر الـ output، لكنه ما زال يَكذب دلالياً لو اسمه يوحي بقرار مختلف.

#### Pattern Reference

**Anti-pattern reference الحَيّ**:

- `referenceTrajectory` في واجهة GNC Live Comparison قد يكون no-control comparison anchor، لا control/guidance reference. هو ليس mock وليس بلا backend، لكنه semantic-role drift: الاسم أقوى من الدور.

**Pattern الصحيح**:

- `noControlBaselineTrajectory`: مسار passive للمقارنة، لا يستهلكه controller.
- `guidanceReferenceTrajectory` أو `commandedTrajectory`: مسار مقصود للتوجيه/التحكم، مصدره mission/guidance program أو planner.
- `actualClosedLoopTrajectory`: نتيجة run مغلق الحلقة.
- `recordedTelemetryTrajectory`: مسار مقاس من MCAP/board/HIL.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كيف تتكامل مع #102 |
|---|---|
| **#1** Backend-first | #1 يسأل: هل له backend؟ #102 يسأل: هل الاسم يطابق معنى ما ينتجه الـ backend؟ |
| **#10/#16/#98** Consumer/Reach | هذه تسأل: هل وصل إلى consumer؟ #102 تسأل: هل وصل إلى consumer الصحيح للدور الصحيح؟ |
| **#36/#38/#88/#90** Honesty/Source | هذه تحرس الصدق والمصدر. #102 تحرس معنى المصطلح نفسه قبل أن يُبنى عليه قرار |
| **#83** Semantic vs structural reach | #83 أسّست الفرق بين الوصول البنيوي والدلالي في سياق audience. #102 تعمّم ذلك على كل engineering claim |
| **#94** Operator usability | #94 يسأل: هل يستطيع المُشغّل استخدام السطح؟ #102 يسأل: هل يفهم المُشغّل ما يعنيه السطح فعلاً؟ |
| **#99** Input influence | #99 يثبت أن input يؤثر. #102 يثبت أن التأثير هو التأثير الذي يدّعيه الاسم |
| **#101** Sim-success-flight equivalence | #101 يحرس equivalence السلوكي بين sim والـ board. #102 يحرس equivalence الدلالي بين label/claim والواقع الهندسي |

#### F102 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F102 | Semantic-role/claim drift (artifact موجود + backend موجود + endpoint موجود + tests خضراء + وربما له behavioral effect، لكن الاسم/الlegend/status يجعله يُفهم كشيء آخر. المسار baseline يُقرأ كـ control reference، schema-valid يُقرأ كـ flight-valid، sim-ready يُقرأ كـ flight-ready، predicted يُقرأ كـ actual telemetry. القواعد البنيوية والسلوكية تمرّ لأنها تفحص الوجود والوصول والتأثير، لا معنى الادّعاء. الخطر: المُشغّل أو reviewer يبني قراراً صحيحاً شكلياً على مفهوم خاطئ دلالياً) | Rule #102 Meaning Contract + semantic_contract_test (positive intended role + negative forbidden interpretation) + rename/split requirement عند الاشتراك اللفظي + cross-reference Rules #1/#10/#16/#36/#38/#83/#88/#90/#94/#99/#101 |

#### السُؤال 93 في الـ checklist

**Meaning-Contract Discipline (Rule #102)** — لكل field/status/chart/label في DAL ≥ B يحمل اسماً هندسياً قوياً، هل يوجد Meaning Contract يحدد `semantic_role` و`does_not_mean` و`forbidden_interpretations`؟ هل الاسم يساوي الدور الحقيقي أم يبالغ فيه؟ هل الـ legend/tooltip/API schema يمنع القراءة الخاطئة؟ هل يوجد semantic_contract_test يثبت أن الـ artifact يُستهلك للدور المُعلن أو يُعلن كـ baseline/display-only؟ هل يوجد negative test يمنع أن baseline يدخل كـ command أو أن sim-ready يظهر كـ flight-ready؟ السؤال الحاسم: «لو قرأ reviewer هذا الاسم وحده، هل سيبني نفس المعنى الذي يقصده الكود؟ إذا لا — الاسم كاذب دلالياً، حتى لو كل الاختبارات خضراء.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-102` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

---

### Hidden Fault Classes Summary

> الجَدوَل أَدناه فِهرِس F# → الـ rule/الـ guard. الشَرح التَفصيليّ لِكُلّ fault class مَوجود في الـ `#### F# fault class` section داخِل الـ rule المُقابِل (لا تَكرار). الـ founding sessions + timeline التاريخيّ في `docs/system/RULES_HISTORY.md`.

| F# | الفِئَة | الـ Rule + الـ guard |
|---|---|---|
| F1 | Integration gap | Rule #9 |
| F2 | Source-set leak | Rule #6 |
| F3 | Mock debt | Rule #7 |
| F4 | Target assumption | Rule #8 |
| F5 | Journey gap | Rule #5 |
| F6 | Orphan backend | Rule #10 |
| F7 | Plan drift | Rule #11 |
| F8 | Adversarial-input fragility | Rule #12 |
| F9 | Silent-fallback hazard | Rule #13 |
| F10 | Cross-language schema drift | Rule #14 |
| F11 | Symptom-only fix | Rule #15 |
| F12 | Runtime-reach gap | Rule #16 |
| F13 | Partial verification | Rule #17 |
| F14 | Physics-blind picker | Rule #18 |
| F15 | Internal-only validation | Rule #19 |
| F16 | Hidden non-determinism | Rule #20 |
| F17 | Hidden portability assumption | Rule #21 |
| F18 | Hidden maintainability debt | Rule #22 |
| F19 | Hidden reusability debt | Rule #23 |
| F20 | Hidden extensibility debt | Rule #24 |
| F21 | Hidden self-documentation debt | Rule #25 |
| F22 | Hidden temporal non-determinism | Rule #26 |
| F23 | Hidden control-flow gap | Rule #27 |
| F24 | Hidden type-system violation | Rule #28 |
| **F25** | **Hidden test-priority gap (الـ session تُغلَق بِـ subset مِن essential tests بِحُجَّة «وَقت» — مَثَلاً session تَلمِس EKF بِدون adversarial fixture، أَو session تُضيف controller بِدون baseline anchor، أَو session تُضيف cross-boundary endpoint بِدون wire-level TestClient — الـ unit tests تَمُرّ، الـ session تَدَّعي «✅ complete»، لَكِنّ الـ Rule #12/#14/#17/#19 violated صامِتاً؛ أَو الـ opposite: الـ PR يُشَغِّل profile=thorough على كُلّ commit → 45-min feedback loop → developers يَتَخَلَّون عَن الـ tests → silent skip → real essential gap يَتَسَلَّل؛ أَو session closure note بِلا «tests:» block صَريح → لا أَحَد يَعرِف أَيّ tests شُغِّلَت + أَيّ profile + ما تَأَجَّل → الـ velocity يَنخَفِض لِأنّ الـ مُهَندِسين يَخمِّنون أَيّ tests إلزاميّ وَأَيّها اختياريّ في كُلّ session)**
| F26 | Hidden envelope violation | Rule #32 |
| F27 | Hidden observability gap | Rule #33 |
| F28 | Hidden approximation-promotion drift | Rule #34 |
| F29 | Reference-as-identifier | Rule #35 |
| F30 | Fabricated output | Rule #36 |
| F31 | Hardcoded input-derived physics | Rule #37 |
| F32 | Consistency-as-completeness | Rule #38 |
| F34 | Uninitialized-before-use | Rule #39 |
| F37 | Forbidden stdlib leak | Rule #42 |
| F38 | Integer operator silent UB | Rule #43 |
| F39 | Unreachable / useless code | Rule #44 |
| F40 | Unencapsulated global state | Rule #45 |
| F46 | Controller-scheduling silent drop | Rule #46 |
| F47 | Untagged-audience param | Rule #47 |
| F48 | (RETIRED 2026-06-04 — كانَ Skill-skipped session؛ Rule #48 أُزيلَت بِطَلَب صَريح مِن المُستَخدِم. الرَقم F48 مَحفوظ كَ retired لِيَبقى تَرقيم الباقي ثابِتاً، وَ تَأسيس fault class جَديد بِنَفس الرَقم لاحِقاً مَسموح.) | — |
| F49 | UI-orphan function | Rule #49 |
| F59 | Untested CI gate | Rule #59 |
| F60 | Permanent advisory rule | Rule #60 |
| F61 | Founding-instance-only scope | Rule #61 |
| F62 | Registry taxonomy chaos | Rule #62 |
| F63 | DAL D blind spot | Rule #63 |
| F64 | Cross-language drift خارِج TS↔Python | Rule #64 |
| F65 | Rule-system staleness | Rule #65 |
| F66 | Volatile certification evidence | Rule #66 |
| F67 | Volatile artifact provenance | Rule #67 |
| F68 | Tampered source-of-truth | Rule #68 |
| ⋯ | (الـ summary table behind بِـ 16 row — F69-F84 موجودون في rule-internal tables فَقَط — هذا debt مَنفَصِل، الـ rule-internal tables هي الـ canonical reference) | — |
| F85 | Visual-Physics identity decoupling | Rule #85 |
| F86 | (reserved لِـ Rule #86 Composer Child-Set Semantic Closure — يَستَخدِم prose form حالياً) | Rule #86 |
| **F87** | **Pipeline incomplete-chain flash (binary مُوَقَّع تَقنياً لَكِنّ link مَفقود/قَديم في السِلسِلَة — verify لَم يَنجَح، vehicle تَغَيَّرَ بَعد التَوقيع، mission re-signed بَعد lock، toolchain غَير مُعتَمَد، cert_pack بِدون chain check — الـ flash يَستَمِرّ، DO-178C certification يَفشَل خارِجياً)** | **Rule #87 — Pipeline E2E Chain Integrity** |
| **F-WIZ-PATCH** | **PageDiffPanel / WizardDiffModal revert dispatches raw sparse patch (`_buildPatch(stages.0.X, value)` → `{ stages: [{ X: value }] }`) into `vehicle.update` which is `Object.assign` shallow — the WHOLE stages[i] gets replaced with a one-key stub, silently stripping Pydantic-required `index`+`name`+`finCount` + every other operator-authored field; next flush() PATCHes the corrupt shape; server Rule #71 `_deep_merge` atomic-replaces the list verbatim; Pydantic 422s on missing required fields; the operator can neither edit nor reset their way out (every revert click re-poisons local state); diff panel shows every `stages.0.*` field as `current → <unset>` because the local Pinia draft is genuinely `{}`. Founding instance: user-reported 2026-06-05 morning, persistent UI validation errors on every Qabthah1 wizard edit, every flush 422 with `stages.0.{index,name,finCount}: Field required`. Root cause: the `@/lib/revertPatch.ts:14-18` docblock CLAIMED both PageDiffPanel + WizardDiffModal consume `mergeRevertPatch` but the actual code in both consumers shipped without the call (the helper was extracted, the claim was written, no CI gate verified the claim against the consuming code). Rule #15 + Rule #23 documentation-only contract was the gap. **Cross-wizard generalisation gap discovered 2026-06-05 afternoon (J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS)**: the original Vehicle-only fix correctly routed every dispatch through `mergeRevertPatch`, but the 3 shared revert consumers (`ModifiedBadge`, `PageDiffPanel`, `WizardDiffModal`) hardcoded `useVehicleStore()` as the source of the `draft` ref the merge reads against. The Mission + GNC wizards mount the same components but `vehicle.draft` has NO `launchSetup` / `navigation` / `control` blocks, so the merge dropped every sibling field, the next `mission.update()`/`gnc.update()` shallow-assigned the one-key stub, and the diff panel rendered the stripped siblings as `<unset>` on the operator's screen. User-reported 2026-06-05 with a Stage 2.3 screenshot showing `launchSetup.window_start` rendered as `current → <unset>` after a revert click on a sibling. Rule #61 cross-wizard scope coverage gap was the underlying classification.** | **Rule #15 + Rule #23 closure: 3-layer fix shipped in J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05) = (1) PageDiffPanel.dispatchPatch wraps `mergeRevertPatch(draft.value, patch)` before update — matches `<ModifiedBadge>.revert()` (Rule #23 single source); (2) WizardDiffModal extracted same shared `dispatchPatch` helper + routes both revertOne + resetAll through it; (3) loadDraft.\_repairMalformedStages migration heals existing corrupt localStorage from `makeFreshStage(idx)` defaults WITHOUT clobbering operator-authored values (Rule #20 idempotent — re-running on a healthy draft is a byte-identical no-op). Defense-in-depth: even if a future regression re-introduces the corruption pattern, the next page-load heals the draft silently. **Regression guard** via vitest `PageDiffPanel.spec.ts::test #20` source-text contract that asserts the dispatch path imports + calls `mergeRevertPatch` (lint-level guard — any future refactor that reintroduces the shallow-assign hazard trips this assertion immediately). 35 new + updated tests across 3 spec files (PageDiffPanel 4 new + 1 updated, WizardDiffModal 1 updated, useVehicleStore 4 migration tests). **Cross-wizard generalisation closure J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS (2026-06-05) adds a 4th layer: (a) the 3 wizard layouts (`VehicleWizardLayout` + `MissionWizardLayout` + `GncWizardLayout`) now `provide('liveDraft', draft)` alongside the existing `provide('draftDiff', ...)` and `provide('applyRevert', ...)` (Rule #23 reuse-without-coupling, mirrors the J-GNC.3.3 `applyRevert` injection pattern); (b) the 3 shared consumers (`ModifiedBadge`, `PageDiffPanel`, `WizardDiffModal`) inject `'liveDraft'` and use it in `mergeRevertPatch` with a `useVehicleStore().draft` fallback for unprovided contexts (legacy tests / standalone mounts stay bit-identical); (c) 7 regression tests in `cross_wizard_revert_preserves_siblings.spec.ts` pin both the pre-fix Mission catastrophe (test #1 reproduces the stripped-siblings shape WITHOUT the injection) AND the post-fix correctness across Mission, GNC, Vehicle (with + without injection, badge + panel). Operator recovery: a single "Reset page" click on the affected wizard panel restores every stripped sibling from the baseline because the fixed `mergeRevertPatch` now correctly preserves the existing `attitude_deg` AND fills the missing `azimuth_deg`/`window_start`/`window_end` from the patch (Rule #20 idempotent).** |
| **F89** | **Vehicle identity switch undetected (operator switches إلى vehicle مُختَلِف بِالكامِل بَين Run وَ view — الـ 3D mesh + الـ sidebar + الـ wizard كُلُّها تَعرِض الـ new vehicle reactively، لَكِنّ الـ KPIs + verdict + acceptance metrics تَبقى لِلـ old vehicle لِأنّ الـ run snapshot مَحفوظ + الـ store cache صَحيح. الـ Rule #73 لا يَكشِفه لِأنَّه يَفحَص `live.version > snap.version` على نَفس الـ vehicle — الـ new vehicle مُحتَمَل version=1 < snap.version=3 = staleness false. الـ Rule #75 يَعرِض الـ run's UUID لَكِنّ لا يُقارِنه مَع الـ current vehicle's UUID. الـ certification chain تَقبَل التَوقيع مَع الـ زَوج الخاطِئ: Qabthah1's apogee (8 km) يَنزِل في الـ AIM-9 Lite cert (real value ~5 km). F-EXPERT-D4 founding 2026-06-05)** | **Rule #89 — Vehicle Identity Continuity** (`useSimStore.runVehicleMismatched` tuple-compare computed + `<RunVehicleMismatchBanner>` RED CRITICAL Vue component + `SimHudSourceBadge::mismatch-vehicle` variant (Rule #88 inline dual layer) + Cinema hudSource ladder strict precedence + banner sweep على Pages 4.3/4.4/4.5/4.6 + 64 tests كُلُّها passing + cross-reference Rules #73/#75/#85/#88/#36/#58) |
| **F90** | **Stamped-source contamination (مَكان يَكتُب على `verdict.kpis` يَستَخدِم `...x.kpis` spread + value override بِدون إعادَة كِتابَة `source:` → الـ stamp يَبقى يَدَّعي backend سابِق بَينَما الـ values مِن backend مُختَلِف بِالكامِل → الـ sign-off validator يَقبَل الـ payload كَأنّه backend الأَصليّ → certification chain تَقبَل KPIs مِن engine مُختَلِف. الـ Rule #36 لا يَكشِفه (الـ values traceable to A backend)، الـ Rule #51 لا يَكشِفه (لا full-rate truth check خاصّ لِلـ source field). founding F-EXPERT-D6 2026-06-05: Cinema crash save لِـ WASM default-factory يَختَتِم في certification report مَع الـ AIM-9 Lite name + apogee 15 km بَدَل 5 km)** | **Rule #90 — Origin-Stamp Integrity** (`runSourceTag.ts` Rule #23 SoT: SOURCE_TAG enum + SIGNABLE_SOURCES allow-list closed-set + readSourceTag/sourceTagName/isSignableSource helpers + `isSimulateRunSignable` per-variant rejection reasons + `tools/check_origin_stamp_integrity.py` CI gate (regex AST + balanced-brace walker) + `ORIGIN_STAMP_ALLOW_LIST.yaml` (empty founding) + 43 tests passing + cross-reference Rules #23/#36/#50/#51/#58/#85) |
| **F91** | **Multi-stage event silent drop (downsampler يَحفَظ launch / apogee / maxQ / impact فَقَط، الـ multi-stage transitions — stage ignition / burnout / separation / thrust step — تَقَع بَين stride boundaries في الـ 10K-cap → الـ Plotly chart + Cesium track يَرسُمان smooth ramps بَدَل الـ discontinuities الحَقيقيَّة → operator يَفتَرِض single-stage صاروخ مُتَعَدِّد المَراحِل → اختيار controller غَير مُناسِب → certification reviewer يَرى نَفس الـ chart المُضَلِّل وَ يُوافِق. JIHAD يَدعَم 18+ archetype (cold-staging 2/3-stage، hot، multi-pulse SRM، dual-thrust، strap-on، fairing/drop-tank، MIRV) — الـ 4-event taxonomy تُغَطّي single-stage فَقَط. founding F-EXPERT-D7 2026-06-05)** | **Rule #91 — Multi-Stage Event Preservation** (`stageEventDetection.ts` heuristic detector عَبر mass + thrust discontinuities مَع 4 event kinds + thresholds canonical constants + `telemetry-downsample.ts::RequiredSampleIndices.stageEvents` MUST-keep field + `mapRunResponse` populates `meta.stageEventIndices` + `TelemetryDataset` interface field + 28 tests (21 detector + 7 downsampler integration) + wider sweeps مُجَدوَلَة (chart markers + backend authoritative events + CI gate) + cross-reference Rules #23/#36/#51/#56/#58/#85) |
| **F92** | **Sandbox catalog trust (الـ Rule #68 scope ضَيِّق على الـ sign-time فَقَط — الـ `POST /api/runs` sandbox iteration path يَقرَأ `aero_coeffs.csv` / `thrust_curve.csv` مُباشَرَةً مِن `web/public/data/rocket_models/<preset>/` بِدون أَيّ integrity check. بَين الـ CI verify وَ الـ sign-time، أَيّ tampering يَلحَق بِالـ catalog files يَتَسَلَّل إلى الـ sandbox runs لِساعات/أَيّام → operator يَتَّخِذ engineering decisions على tampered physics قَبل ما يَكتَشِف الـ Rule #68 يَفير عِندَ الـ sign → engineering effort مُهدَر + mental model مُضَلِّل. الـ certification chain مَحميَّة (Rule #68 يَكشِف في النِهايَة) لَكِنّ الـ damage الـ engineering حَقيقيّ. founding F-EXPERT-D10 2026-06-05: الـ founding session اكتَشَفَ أَيضاً 38 stale manifest entries في الـ production catalog — exactly الـ scenario)** | **Rule #92 — Runtime Catalog Integrity** (`catalog_integrity.ensure_verified_for_run` mtime-cached wrapper around `verify_rocket_integrity` (Rule #23 SoT) + wired في `presets.build_simulator_with_aero_report` كَ first executable statement + `app.py::run_sim` REST + WS telemetry يَتَرجِمان `CatalogTamperedError` + `CatalogManifestMissingError` إلى HTTP 503 / WS error frame مَع envelope `{message, reason, rule, preset, remediation}` (Rule #14 cross-protocol parity) + `JIHAD_CATALOG_RUNTIME_STRICT` env (defaults to `JIHAD_CATALOG_STRICT`) + `JIHAD_CATALOG_RUNTIME_BYPASS` emergency env (stderr WARN every time) + `_skip_runtime_catalog_check` test escape hatch + `tools/check_runtime_catalog_verification.py` CI gate + `RUNTIME_CATALOG_VERIFY_ALLOW_LIST.yaml` (empty founding) + 21 tests passing (12 runtime integration including E2E HTTP 503 + 9 gate unit) + cross-reference Rules #13/#14/#23/#42/#58/#67/#68) |
| **F88** | **Disclosure separation by distance (KPI/value مَعروض بِلا inline source-tag في نَفس الـ visual region — الـ disclosure مَوجودَة لَكِنّ في بَنر فَوق الصَفحَة بِأَكثَر مِن 200 px مِن الـ value؛ عَين المُشَغِّل تَهبِط على الرَقَم وَ يَتَجاوَز الـ banner؛ F-EXPERT-D2 founding instance: Cinema HUD يَعرِض default-factory numbers بِلا inline source-tag)** | **Rule #88 — Disclosure Proximity Discipline** |
| **F94** | **Operator-blind surface / usability gap (سطح يواجه المُشغّل «مكتمل + صحيح + موصول + مُختبَر + نزيه» يجتاز كل القواعد التقنيّة لكنّ المُشغّل لا يستطيع إنجاز مهمّته: لا نقطة بداية (أصفار/خيال)، لا تغذية راجعة (يضبط أعمى)، لا إرشاد (لا يعرف ما يُضبَط)، حِمل مُفرِط (N»7 حقل دفعةً)، لا نموذج ذهنيّ — يَمُرّ مِن كل بوّابة آليّة ويُخفِق مع الإنسان؛ صامت حتى يَشتكي مُشغّل (لا CI أحمر، لا انهيار، لا رقم مُلفّق)؛ founding: الـ GNC «سوق بلا ضابط» — ٩٠ بارامتراً عمياء اجتازت ٩٣ قاعِدَة)** | **Rule #94 — Operator Decision-Support / Usability** |
| **F98** | **Catalog field structural drop (catalog asset مُعلَن، يُقرَأ، يَدخُل الـ Pydantic، لَكِنّ لا يَصِل الـ runtime ctor — الـ parser → dataclass chain مَوجودَة، الـ dataclass → ctor chain مَكسورَة. الـ Rule #16 لا يَنطَبِق لِأَنّ الـ scope هُناك «UI option» لا «catalog asset». الـ 14 defect في `CATALOG_RUNTIME_WIRE_PLAN.md` v1.1 كُلُّها instances لِهذا الـ class. founding J-RULE-FIX-2026-06-08)** | **Rule #98 — Catalog Field Reach** (`tools/check_catalog_field_reach.py` + `CATALOG_FIELD_REACH.yaml` registry عَبر 3 axes: CSV columns + YAML blocks + companion files. structural pair لِـ Rule #99) |
| **F99** | **Silent backdoor — declared field has zero output influence (الـ 97 قاعِدَة السابِقَة كُلُّها تَفحَص structural presence، صِفر منها تَفحَص behavioral effect. الـ field يَجتاز Rule #16 + #47 + #98 + كُلّ structural rules — وَ swap الـ field لا يُغَيِّر الـ trajectory أَو KPI. الـ canonical founding evidence: 5 controllers في Rule #46 stash-and-warn pattern (PID-cascade + INDI + SMC + Linear-MPC + L1-adaptive) — الـ schedule يَدخُل + الـ stash يَستَقبِل + الـ warn يَنبَعِث + الـ compute() يَتَجاهَل بِالكامِل. الـ certification chain تَختِم على cosmetic optionality. هذه الـ deep rule — الـ category-error الَّتي كانَت baked في الـ 97-rule system: data flow ≠ data effect. founding J-RULE-FIX-2026-06-08)** | **Rule #99 — Input Influence Verification** (`tools/check_input_influence.py` + `INPUT_INFLUENCE_REGISTRY.yaml` (9 founding pending entries) + `INPUT_INFLUENCE_ALLOW_LIST.yaml` (5 founding exemptions) + differential test pattern (baseline vs perturbed، assert delta > threshold) + 14 unit tests Rule #59 + advisory 90-day grace per Rule #60. الـ behavioral pair لِـ Rule #98) |
| **F100** | **Parallel-path divergence (مَسارَيْن أَو أَكثَر لِبِناء الـ simulator في DAL ≥ B يَستَهلِكان catalog subsets مُختَلِفَة. الـ production path قَد يَكون subset مِن الـ test path — الـ test يَنجَح لِأَنّ الـ test path يَستَخدِم الـ data، لَكِنّ الـ production يَفشَل صامِتاً لِأَنّ الـ production path لا يَستَخدِمها. الـ founding evidence: 14 defects في v1.1 plan كُلُّها تَنبُع مِن الـ Python wizard path consumes subset of what C++ fleet_runner consumes — 14 symptoms of ONE architectural divergence. الـ Rule #23 لا يَكشِفها لِأَنّ الـ scope هُناك code-level (no copy-paste)، لا architecture-level. founding J-RULE-FIX-2026-06-08)** | **Rule #100 — Sim Path Convergence** (`tools/check_sim_path_convergence.py` + `SIM_PATH_REGISTRY.yaml` (4 founding paths) + `SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml` (12 founding entries: 10 transitional + 2 permanent) + symmetric difference computation across path pairs + 12 unit tests Rule #59 + gate passes blocking-ready today (78 divergences كُلُّها allow-listed)) |
| **F101** | **Qualified-package execution divergence: FlightGncPackage أو أي active board-event package مستقبلية تنجح في التأهيل، لكن البوردة تتجاهل حقلاً مقبولاً أو تستخدم default/fallback أو تعيد بناء config مختلفاً، فتختلف transitions أو commands أو acks أو actuator outputs صامتاً. FlightExecutionPackage v2 محتواة وليست active package، وSimulationScenario وRunRequest ليسا payload طيران ولا يصلحان دليلاً بديلاً.** | **Rule #101 — Qualified-Package Execution Equivalence** (نفس bytes الحزم النشطة في package replay ثم production host replay ثم ARM/HIL، واختبار A→B→A بنفس trace. صفوف v2 التاريخية `deprecated`، ولا يحول decode/containment إلى دليل تنفيذ) |
| **F102** | **Semantic-role/claim drift (artifact موجود وموصول ومُختَبَر وربما يؤثر، لكن اسمه/legend/status/API field يدّعي معنى أقوى من دوره الحقيقي: `reference` لمسار baseline، `validated` لنجاح schema فقط، `ready` لمعنى sim-ready بينما السياق يوحي flight-ready، `actual` لمسار prediction لا telemetry. الـ rules البنيوية والسلوكية تمرّ لأنها تفحص الوجود والوصول والتأثير، لا تطابق الاسم مع المعنى الهندسي. الخطر أن المُشغّل أو reviewer يبني قراراً صحيحاً شكلياً على concept خاطئ دلالياً. founding evidence: سؤال 2026-06-09 عن GNC reference trajectory كشف أن no-control comparison path يمكن أن يُفهم كمسار ضبط التحكم إذا لم يكن له Meaning Contract صريح)** | **Rule #102 — Meaning-Contract Discipline** (Meaning Contract fields: `semantic_role` + `does_not_mean` + `source_of_truth` + `producer` + `consumer_or_evaluator` + `allowed_operator_decisions` + `forbidden_interpretations` + `evidence`; `semantic_contract_test` positive intended-role + negative forbidden-interpretation; rename/split requirement عند الاشتراك اللفظي; cross-reference Rules #1/#10/#16/#36/#38/#83/#88/#90/#94/#99/#101) |
| **F95** | **Reality Gap — sim-only certification chain (الـ 94 قاعِدَة كُلُّها تَحرُس الـ digital envelope: code ↔ schema ↔ runtime ↔ chain ↔ operator ↔ UX. صِفر قاعِدَة تَحرُس الـ digital envelope ↔ physical reality. 38 rocket + 4 board في الـ catalog، كُلُّها بِدون `physical_validation_level` field، تُعتَبَر «ready لِلـ sign» في كُلّ DAL paths رَغم أَنّ صِفر منها فُصِل كَ PCB أَو طار في wind tunnel. الـ aero CSVs غالِبيَّتها synthetic مُعَلَّمَة كَ valid catalog data. الـ Pixhawk-6X status: production لَكِنّ JIHAD لَم يَفصل واحِد. Rule #5 ladder rung 1 (sim only) مَقبول كَ default بِلا alarm يَحسُب الـ accumulation. بَعد 12 شَهراً: 200 signed mission + 200 cert_pack + 0 hardware hour. الـ trigger الخارِجيّ (DO-178C audit، first range slot، procurement reviewer) يَكشِف أَنّ كُلّ الـ chain مَبنيَّة عَلى assumptions غَير مُؤَكَّدَة فيزيائياً — wind tunnel يُؤَكِّد aero خاطئ 35%، PCB fab يَكشِف pin errors، first HIL يَكشِف controller saturation عَلى q_dyn 30% أَعلى، first flight يَكشِف EKF divergence. كُلّ 200 signed cert يَفقُد قيمَتها لِأنّ الـ underlying model proven wrong. recovery = 6 أَشهُر مِن CFD + tunnel + fab + HIL + re-sign كُلّ الـ chain. الـ Rule #19 (industry baseline) يَستَخدِم paper figures لا physical tests. الـ Rule #34 (approximation fidelity) "truth source" هو sim آخَر. الـ Rule #67/#68/#92 يَحرُسون الـ content، لا validity. فِئَة كامِلَة (sim-reality validation) خارِجَة عَن الـ rule system رَغم 94 قاعِدَة. الـ unique meta-quality: هذه أَوَّل rule founded مِن سُؤال «ما الَّذي لَن نَكتَشِفه بَعد عام؟» — proactive بَدَل reactive)** | **Rule #95 — Physical Validation Provenance Discipline** |
| **F96** | **Signed-package delivery gap: FlightGnc/active-board-event/OperationalMission bytes تُختم وتصل إلى التخزين، لكن loader أو semantic validator أو runtime consumer مفقود، فتطير البوردة على defaults أو بلا task فعلي. FlightExecution v2 محتواة ولا تُعد delivered، والأدلة التصميمية الخام والكتالوج ليست payload بوردة.** | **Rule #96 — Payload Delivery Completeness Discipline** |
| **F96-V** | **Multi-variant package-delivery collapse: a feature is labelled delivered for several variants while only one has producer → signed package → board loader → runtime consumer → replay/HIL proof.** | **Rule #96 multi-variant clause — every claimed FlightGnc/active-board-event/OperationalMission variant must independently satisfy the full delivery chain؛ historical v2 rows لا تحققها.** |

---
