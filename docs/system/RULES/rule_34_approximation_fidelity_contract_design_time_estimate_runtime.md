> Rule #34 — Approximation Fidelity Contract (Design-Time Estimate ≠ Runtime Truth)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #34 — Approximation Fidelity Contract (Design-Time Estimate ≠ Runtime Truth)

> أُسِّسَت **2026-05-25** بَعد اكتِشاف أَنّ `estimate_ballistic_3dof()` في `ballistic_estimator.hpp` مُعلَن honesty-wise كَـ approximation design-time (`Forward Euler`، `±15%`) لَكِنّ أَرقامَه تَصِل فِعليّاً إلى badges + `max_q_pa` review surfaces + `controlAuthority` في الـ wizard. Rules #16 + #19 + #29 تَحرُس consumer reach + external truth + test priority، لَكِنّ لا واحِدَة مِنها تَسأَل: **«مَتى تَوَقَّفَ هذا الـ helper عَن أَن يَكون helper، وَصار operator truth؟»**
>
> **«كُلّ solver / estimator / classifier مِن فِئَة `design_only` أَو `design-time feedback` يُنتِج رَقماً يَظهر لِلمُشَغِّل أَو يَدخُل في badge / warning / recommendation / verdict يَجِب أَن يَحمِل عقد fidelity صَريح: `truth_source` + `declared_error_budget` + `applicable_regimes` + `consumer_surfaces` + `promotion_threshold`. لا يَجوز أَن يَقود approximation decision surface (أَحمَر/أَخضَر، reject/allow، structural verdict، safety hint) إِلّا بَعد parity machine-checked مَع المصدر الأَعلى fidelity ضِمن budget مُعلَن. خِلاف ذَلِك يُعرَض بِصيغَة `estimate` advisory فَقَط.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالة | السلوك |
|---|---|
| Approximation design-time لَه consumer UI / endpoint / review | entry إلزامي في `docs/system/APPROXIMATION_REGISTRY.yaml` |
| Output يَدخُل في badge / hint / summary card | label صَريح `estimate` + `declared_error_budget_pct` visible في الـ tooltip أَو docs pointer |
| Output يَدخُل في gate / warning severity ≥ `warn` / structural verdict / recommendation | parity test ضِدّ `truth_source` + pass ضِمن budget، وإِلّا downgrade إلى advisory-only |
| Integrator / solver تقريبي | convergence test إلزامي (`dt`, `dt/2`, `dt/4`) يَثبُت shrinking error أَو bounded drift في regimes المعلنة |
| consumer surface جَديد لِـ approximation قائِم | re-audit fidelity في نَفس الـ commit؛ consumer expansion بِدون تَحديث العقد = rejected |

#### Approximation Registry (schema minimum)

| الحَقل | المَعنى |
|---|---|
| `id` | مُعَرِّف تقريبي واحِد (`ballistic_estimator_3dof_design_feedback`) |
| `approx_source` | الملف/الدالَّة الَّتي تُنتِج الـ estimate |
| `truth_source` | المصدر الأَعلى fidelity (`Simulator`، `ClosedLoopRunner`، analytic closed-form، published baseline) |
| `declared_error_budget_pct` | نِسبَة الخطأ المَسموحَة المعلنة |
| `applicable_regimes` | النِطاق الَّذي يَبقى فيه الـ estimate صالحاً |
| `consumers` | كُلّ surface تَعرِضه أَو تَستَهلِكه |
| `decision_class` | `advisory_only` أَو `decision_ok_after_parity` |
| `parity_test` | اِسم test أَو gate يَثبُت fidelity |
| `convergence_test` | اِسم test dt-halving أَو drift-bound |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: approximation يَقود verdict بِلا contract
auto ballistic = estimate_ballistic_3dof(spec, opt);
if (ballistic.max_q_pa > limit_pa) {
 return StructuralVerdict::Reject; // ← مَمنوع ما لَم يَثبُت parity ضِمن budget
}

// ❌ النَمَط 2: header honesty only (لا machine-checked proof)
// "Expected accuracy: ±15% vs full sim"
// ← comment only، بِلا test / gate / registry entry = debt صامِت

// ❌ النَمَط 3: consumer expansion بِلا re-audit
// was used in one badge → now feeds control-authority / review / warnings
// no update to docs/tests/contracts

// ❌ النَمَط 4: fixed-step solver بِلا convergence test
for (...) {
 x += f(x, t) * dt; // ← no dt-halving evidence that the chosen dt is acceptable
}
```

#### الـ 4 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: advisory-only estimate
// UI label: "Max-Q estimate (±15%, design-time only)"
// Decision class: advisory_only

// ✅ النَمَط 2: promotion only after parity
// `max_q_pa` may drive a warning badge only after
// `test_ballistic_estimator_parity_vs_sim.cpp` passes within declared budget.

// ✅ النَمَط 3: explicit truth source
truth_source: core_cpp/src/sim/simulator.cpp::step
approx_source: core_cpp/src/design/ballistic_estimator.cpp::estimate_ballistic_3dof

// ✅ النَمَط 4: convergence contract
// dt = 0.05, 0.025, 0.0125 all converge monotonically in subsonic-tactical regime;
// drift > budget outside regime → UI downgrades to "estimate only".
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `Forward Euler` estimator يَغَذّي `max_q_pa` review card بِلا parity | registry entry + dt-halving + sim parity | helper صار operator truth بِصَمت |
| comment `±15% acceptable` بِلا CI gate | test يَفشَل لَو drift > budget | الوَصف لَيس contract |
| consumer واحِد صار 3 consumers بِلا re-audit | update registry + tests in same commit | blast radius تغيَّر |
| badge أَحمَر/أَخضَر مَبنيّ على estimate مُجرَّد | estimate advisory badge only | red/green يُغيِّر قرار المُشَغِّل |

#### Pattern Reference (لِلتَقليد)

- **Founding instance الَّذي أَسَّس القاعِدَة**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/design/ballistic_estimator.hpp` + `@/home/yoga/FULL/m13/core_cpp/src/design/ballistic_estimator.cpp` + `@/home/yoga/FULL/m13/web/src/lib/wasm/useDesignFeedback.ts` + `@/home/yoga/FULL/m13/web/src/views/stage1/Page19Review.vue`
  - honesty موجودة (`Forward Euler`، `±15%`) لَكِنّ contract machine-checked مَفقود
  - consumer reach تَوَسَّع (badges + `max_q_pa` + `controlAuthority`) أَسرَع مِن fidelity audit
- **Truth-source family reference**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/dynamics/rk4_integrator.hpp` + `@/home/yoga/FULL/m13/core_cpp/src/sim/simulator.cpp`
  - fixed-step RK4 + real run samples = source أَعلى fidelity لِكُلّ trajectory KPI promotion

#### Scope

تَنطَبِق على:
- `core_cpp/src/design/ballistic_estimator.cpp` + WASM consumers in `web/src/lib/wasm/`
- `core_cpp/src/dynamics/thermal_model.cpp` عِندَ استِهلاكِه كَ preview / review estimate خارج الـ full runtime
- `core_cpp/src/sim/payload_trajectory.cpp` لَو أَصبَح يُغَذّي operator-facing metrics
- `py_glue/m13_py/server/mission_awareness.py` ballistic impact predictors
- أَيّ `design_only` / `design-time feedback` helper يَنتِج KPI مَرئيّاً

لا تَنطَبِق على:
- `core_cpp/src/sim/simulator.cpp` full 6-DOF runtime truth
- `ClosedLoopRunner` / acceptance metrics path (هُناك truth-source بِالفِعل)
- UI theming / DAL D surfaces الَّتي لا تُنتِج physics numbers

#### Enforcement (مُجَدوَل J-R7.36.1 .. J-R7.36.4)

- **J-R7.36.1** (founding، هذا الـ session): Rule #34 founded in `AGENTS.md`
- **J-R7.36.2** (~3h): `docs/system/APPROXIMATION_REGISTRY.yaml`
  - register current approximations: `ballistic_estimator_3dof`, `thermal_preview`, `payload_trajectory`, `mission_awareness_impact_predictor`
  - classify each as `advisory_only` أَو `decision_ok_after_parity`
- **J-R7.36.3** ✅ **BUILT 2026-06-01** (كانَت scheduled): `tools/check_approximation_contract.py` + `tools/check_estimate_labeling.py` — كِلاهُما wired blocking في `.github/workflows/test.yml` + 16 gate-tool tests:
  - **contract gate**: schema completeness + `decision_class` validity + الـ CONTRACT الأساسيّ (`decision_ok_after_parity ⇒ parity_test` non-null) + `approx_source` file existence + unique ids. (كَشَفَ + أصلَحَ YAML syntax error صامِت في الـ registry — unquoted colon في `parity_test` سَطر 42 جَعَلَ الـ "machine-readable" registry غَير قابِل لِلـ parse مُنذ تأسيسه.)
  - **labeling gate**: كُلّ `advisory_only` approximation لَه web/src consumer يَجِب أن يَحمِل estimate label مَرئيّ (`EstimateBadge` / "design-time" / "advisory" / "lower bound"). كَشَفَ تاريخياً `thermal_preview` ومسار reachability الباليستي؛ الأخير أُزيل كلياً من السطح العام في 2026-07-29.
  - الـ converse-scan (approximation بِلا registry entry) = follow-up (يَتَطَلَّب enumerating كُلّ design solver بِـ UI consumer).
- **J-R7.36.4** (~4h): ballistic estimator hardening
  - upgrade `estimate_ballistic_3dof` إلى shared RK family أَو equivalent bounded proof
  - add `dt-halving` convergence fixture
  - add parity test vs `Simulator` KPIs within declared budget
  - reclassify its consumers after evidence lands

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | كَيف يَتَكامَل مَع #34 |
|---|---|---|
| **#16** Runtime reachability | هَل الـ field لَه consumer؟ | #34 يَسأَل: هَل الـ consumer يَستَهلِك truth أَم estimate؟ |
| **#17** Acceptance metrics | 8/8 release metrics | #34 يَمنَع estimate design-time مِن انتحال صِفة acceptance truth |
| **#19** Industry baseline | external truth | #34 يَستخدِم baseline أَو full sim كَ `truth_source` |
| **#29** Test priority | essential vs optional | #34 يَجعَل parity + convergence essential لِـ promoted approximations |
| **#15** Root-cause | لا band-aid | #34 يَمنَع band-aid مِن نوع "helper سريع" يَترقّى صامِتاً إلى source-of-truth |

الـ 5 مَعاً = «الـ consumer مَوجود (#16) + الـ truth مُعَرَّف (#19) + الـ estimate لا يَنتَحِل الـ truth (#34) + الـ release metrics لا تَختَلِط بِـ previews (#17) + الـ tests تُثبِت ذَلِك (#29)».

#### F28 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F28 | Hidden approximation-promotion drift (helper design-time سَريع يُولِّد أَرقاماً "مَعقولة" فَيُرَقّى بِصَمت مِن preview advisory إلى operator truth أَو review/gating input — comment honesty مَوجودة (`±15%`, `Forward Euler`) لَكِن no registry + no parity + no convergence + no estimate label؛ consumer surfaces تَتَوسَّع مِن badge واحِد إلى review card + warning + authority calc، والـ approximation يَبقى على نَفس contract الضَعيف — النَتيجَة: المُشَغِّل يَتَّخِذ قراراً على رَقَم مُقَرَّب يَظُنُّه truth) | Rule #34 `docs/system/APPROXIMATION_REGISTRY.yaml` + `tools/check_approximation_contract.py` + `tools/check_estimate_labeling.py` + parity test vs `truth_source` + dt-halving convergence fixture + consumer re-audit on expansion |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-34` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
