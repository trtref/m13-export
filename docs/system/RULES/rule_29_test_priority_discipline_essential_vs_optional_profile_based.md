> Rule #29 — Test Priority Discipline (Essential vs Optional, Profile-Based)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #29 — Test Priority Discipline (Essential vs Optional, Profile-Based)

> أُسِّسَت **2026-05-22** بَعد سُؤال المُستَخدِم: «أَتَأَخَّر في بِناء النِظام بِسَبَب شُروط مِثل شُروط الاختبارات. هَناك اختبارات مِن الضَروريّ عَملها وَهَناك اختبارات غَير هامَّة». الـ Rules #5 (Vertical Slice) + #12 (Adversarial) + #14 (Schema parity) + #17 (Acceptance) + #19 (Baseline) + #20 (Determinism) + R2 (4-axis parity) كُلُّها تَفرِض tests، وَكَثير مِنها overkill لِكُلّ PR. الـ session typical تَستَغرِق 30-45 دَقيقَة في tests، 60-70% مِنها خارِج الـ critical path. القاعِدَة لا تُلغي tests، تُمَيِّز صَراحَةً: ما هو blocker لِكُلّ session، وَما هو scoped بِـ profile (PR / nightly / release).
>
> الـ rule لا تَتَعارَض مَع Rules السابِقَة — هي طَبَقَة جَدوَلَة فَوقها: الـ 9 essential tests إلزاميَّة كَما كانَت، الـ optional tests تَستَخدِم الـ profiles المَوجودَة بِالفِعل (Hypothesis `quick/ci/thorough`، Monte Carlo sample-N، إلخ) بَدَل أن تَكون «all-or-nothing» في كُلّ PR.

#### القاعِدَة في سَطر واحِد

> **«كُلّ session تُغلِق item في DAL ≥ B يَجِب أن تُشَغِّل الـ 9 essential tests كَ blocker قَبل closure (adversarial، industry baseline، 4-axis parity، wire-level schema، acceptance metrics، fault-injection، mission journey، physics compatibility، reproducibility). الـ tests القابِلَة لِلتَخفيف (property stress، Monte Carlo، wizard snapshots، design_only exhaustive، per-driver replay) تَتبَع profile-based scheduling: profile=quick لِلـ PR (< 10 min)، profile=ci لِلـ nightly (< 60 min)، profile=thorough لِلـ release-gate فَقَط (< 4 h). حَذف essential test = blocker. تَخفيف optional test ضِمن الـ profile المُتاح = مَسموح + مُوَثَّق في الـ closure note.»**

#### الـ 9 Essential Tests (blocker لِكُلّ session تَلمِس DAL ≥ B)

| # | Test | الـ Rule | الـ scope الأَدنى | السَبَب |
|---|---|---|---|---|
| 1 | **Adversarial fixture** (NaN/Inf/zero/subnormal injection) | #12 | ≥ 1 test لِكُلّ algorithm DAL ≥ B تُعَدَّل في الـ session | NaN-poisoning bug 2026-05-19 |
| 2 | **Industry baseline anchor** (frozen CSV + citation + tolerance) | #19 | ≥ 1 entry في `BASELINE_REGISTRY.yaml` لِكُلّ algorithm جَديد/مُعَدَّل | external truth — لا internal validation تَكفي |
| 3 | **4-axis parity** (C++/Py/WASM/firmware ULP ≤ 4) | R2 §2 | لِكُلّ math/EKF/control change | hard contract، drift في bit واحِد = release block |
| 4 | **Wire-level schema parity** (FastAPI TestClient، لَيس mock) | #14 | لِكُلّ cross-boundary POST تَتَأَثَّر | 18 schema drift bug 2026-05-20 |
| 5 | **Acceptance metrics 8/8** (rise/settle/overshoot/SS/cross-coupling/GM/PM/lag) | #17 | لِكُلّ controller/estimator release | release sign-off (Jackson §VII) |
| 6 | **Fault-injection** (try/except + exception path) | #13 | ≥ 1 test لِكُلّ exception path جَديد في DAL ≥ B | silent fallback hazard 2026-05-19 |
| 7 | **Mission journey e2e** (non-default user choices، Stage 0 → firmware byte) | #5 | ≥ 1 per release (لَيس بالضَرورَة per session) | catches integration gaps |
| 8 | **Physics compatibility** (Vehicle ↔ Controller endpoint guard 422) | #18 | لِكُلّ tweak لِـ `applicable_classifications` أَو wizard filter | F14 fault class |
| 9 | **Reproducibility** (SOURCE_DATE_EPOCH + SHA-256 round-trip أَو deterministic seed run twice) | #20 | لِكُلّ change يَلمِس flight binary | deterministic guarantee |

**القَواعِد**:
- لا واحِد مِن الـ 9 يُمكِن حَذفه بِحُجَّة «تَأخير» أَو «mock مَوجود»
- الـ 9 مُجَمَّعَة typical 2-4 ساعات لِـ session DAL ≥ B
- لَو الـ session في DAL C/D فَقَط (UI، theming، dashboard)، الـ 9 لا تَنطَبِق بِالضَرورَة — اِنظُر §Scope أَدناه

#### الـ Optional Tests (profile-based scheduling)

| Test family | profile=quick (PR، < 10 min) | profile=ci (nightly، < 60 min) | profile=thorough (release-gate، < 4 h) |
|---|---|---|---|
| **Hypothesis property stress** (R5.10 — 56 tests × N invocations) | 100 invocations × 56 = 5.6K | 1,000 × 56 = 56K | 10,000 × 56 = 560K |
| **Live Monte Carlo endpoint** (`POST /api/runs/montecarlo`) | N=4 smoke | N=30 | N=200 bounded full |
| **Wizard e2e (Playwright)** | 1 per stage بِـ non-default | كُلّ stage × 2 user paths | كُلّ stage × all branches + visual regression |
| **MCAP replay determinism** (91 file regression) | 5 representative files | 30 files | 91 files كامِل |
| **Per-driver hardware-replay parity** (26 HAL drivers) | 1 representative driver | 10 drivers + sim/hw cross-check | 26 drivers + hardware bench |
| **`design_only` exhaustive sweep** (DARE convergence، Monte Carlo، eigenstructure) | sample-based smoke | mid-N sweep | full grid |
| **C++ ctest sweep** (currently 957+ tests) | tests يَلمِسها الـ change | كامِل sweep | كامِل + valgrind + ASan/UBSan |
| **vitest unit tests** (`web/src`) | tests يَلمِسها الـ change | كامِل | كامِل + coverage report |
| **TSan/ASan on closed-loop runner** | لا (manual `/tsan` slash) | nightly auto | release auto + full duration |
| **Component snapshot tests** (Vue) | فَقَط public-API components | كامِل visible-surface | كامِل + visual diff |

**الـ profile bindings**:
- **profile=quick** → كُلّ PR (pre-merge gate). الـ session يُؤَكِّد «الـ 9 essential + الـ quick profile pass» قَبل closure
- **profile=ci** → nightly CI run، أَو manual trigger لِـ PR كَبير (≥ 500 LOC)
- **profile=thorough** → release-gate فَقَط (J-RX.Y.0 tag) + procurement bench session

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: حَذف essential test بِحُجَّة «تَأخير»
# closure note: "skipped adversarial fixture for EKF update — out of time"
# ← مَمنوع: Rule #12 + Rule #29 essential #1
# الصَحيح: لَو فِعلاً لا وَقت، أَجِّل الـ session نَفسها، لا تَخفِّف الـ test

# ❌ النَمَط 2: تَشغيل profile=thorough لِكُلّ PR
# CI: pytest -n auto --hypothesis-profile=thorough  ← كُلّ PR
# ← يُؤَدّي إلى 45-min PR feedback loop = developers يَتَخَلَّون عَن الـ tests
# الصَحيح: profile=quick لِلـ PR، thorough لِلـ release tag

# ❌ النَمَط 3: تَخفيف بِلا توثيق في الـ closure note
# الـ session تَستَخدِم profile=quick لَكِنّ لا تَذكُر ذَلِك
# ← يَكسِر transparency
# الصَحيح: closure note يَقول صَراحَةً: "tests: 9 essential ✅، property=quick (5.6K invocations)، MC=smoke N=100"

# ❌ النَمَط 4: ادّعاء «session complete» بِدون أَيّ مِن الـ 9 essential
# session تَلمِس `ekf15.cpp` لَكِنّ لا adversarial test، لا baseline anchor، لا parity check
# ← rejected — الـ 9 blocker، لَيس suggestion
```

#### الـ 3 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: closure note صَريح + profile mention
# "J-R7.X.Y closure:
#  tests:
#    essential 9/9 ✅ (adversarial test_ekf15_adversarial.cpp added, baseline jackson_apl
#                      regenerated, R2 parity ULP=2, wire schema 201 OK, ...)
#    optional: property=quick (5.6K invocations, 12s), MC=smoke (N=100, 4s),
#              replay=5 files (8s)
#    deferred to nightly: MC N=1000, MCAP 30 files
#    deferred to release-gate: property=thorough, MC N=10000, MCAP 91 files"

# ✅ النَمَط 2: explicit waiver لِـ essential test (rare، يَتَطَلَّب §Scope justification)
# session تَلمِس design_only module + lite refactor
# closure note:
#   "essential #5 (acceptance metrics) deferred — module is design_only, not DAL ≥ B
#    therefore #5 N/A by §Scope. No MOCK_DEBT entry needed."
# ← الـ waiver عَبر §Scope (DAL، CATEGORY)، لَيس بِحُجَّة «وَقت»

# ✅ النَمَط 3: profile escalation لِـ PR كَبير
# PR بِـ 800 LOC في 3 controllers
# closure note:
#   "PR ≥ 500 LOC threshold → escalated to profile=ci (1K property invocations,
#    MC N=1000, 10 replay files) — pre-merge ran 18 min"
```

#### Pattern Reference (لِلتَقليد)

- **Hypothesis profiles مَوجودَة**: `@/home/yoga/FULL/m13/pytest.ini` + `conftest.py` (يُكتَب في J-R7.18.1) — `quick=100`, `ci=1000`, `thorough=10000` — اِستَخدَم `pytest --hypothesis-profile=quick`
- **Monte Carlo profile**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/app.py::run_montecarlo` يَقبل `n_runs` في المجال المغلق 2..200؛ اختبارات الـwire في `py_glue/tests/test_montecarlo_endpoint.py`
- **Wizard e2e selection**: `@/home/yoga/FULL/m13/web/tests/e2e/` — `*.smoke.spec.ts` (PR)، `*.full.spec.ts` (nightly)
- **CI matrix**: `@/home/yoga/FULL/m13/.github/workflows/` — `pr-fast.yml` / `nightly.yml` / `release-gate.yml` (مُجَدوَل J-R7.18.3)
- **Closure note template**: `@/home/yoga/FULL/m13/docs/templates/session_closure.md` (مُجَدوَل J-R7.18.1)

#### Scope

تَنطَبِق على:
- **كُلّ session تَلمِس DAL ≥ B**: `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math}/` + `embedded/{drivers,runtime,rt,boards}/` flight_essential + flight_optional + `py_glue/m13_py/server/{burn,missions,sim_runner,gnc_factories}.py` (DAL A/B factories)
- **CI scheduling**: PR ↔ nightly ↔ release-gate matrix
- **Closure note discipline**: كُلّ session closure note تَحوي «tests:» block صَريح بِالـ 9 essential + الـ optional profile المُستَخدَم

لا تَنطَبِق على:
- **DAL D pure UI** (theming، animations، dashboard rendering، sidebar) — الـ 9 essential N/A بِالضَرورَة، الـ optional يَستَخدِم profile=quick فَقَط
- **Documentation-only sessions** (تَعديل `.md` فَقَط، لا code) — لا tests مَطلوبَة
- **Generated code** (codegen output) — الـ tests تَنطَبِق على الـ generator، لَيس الـ output
- **Test fixtures + golden files** — هي tests، لا tests-for-tests
- **`design_only` modules** (Rule #6) — essential #1-#5 + #7-#9 N/A، فَقَط essential #6 (fault-injection لَو الـ module يَرمي exceptions) + optional sweep بِـ profile مُناسِب

#### Enforcement (مُجَدوَل J-R7.18.1 .. J-R7.18.3 — **3 sessions جَديدَة**)

- **J-R7.18.1** `docs/templates/session_closure.md` template (~2h): block إلزاميّ `## Tests` يَحوي 9 essential checkboxes + optional profile dropdown. الـ session closure note الجَديدَة تَستَخدِمه. الـ template يَفرِض explicit declaration. + `conftest.py` يَضُمّ Hypothesis profiles `quick=100`, `ci=1000`, `thorough=10000` مَنشورَة رَسمياً (مَوجودَة ضِمنياً في R5.10).
- **J-R7.18.2** `tools/check_session_test_coverage.py` (~4h): يَفحَص آخِر commit (أَو PR diff) لِكَشف files تَلمِس DAL ≥ B + يُؤَكِّد أنّ الـ 9 essential tests مَوجودَة في الـ test suite الَّتي يُسَمّيها. لَو session تَلمِس `ekf15.cpp` بِدون `test_ekf15_adversarial.cpp` تَعديل/إضافَة → blocker. populate `MOCK_DEBT.yaml::test_priority_debt` لِلـ legacy sessions الَّتي أُغلِقَت بِدون essential coverage كامِلَة.
- **J-R7.18.3** CI workflow scheduling (~5h): split `.github/workflows/ci.yml` إلى 3 جُدوَل:
  - `pr-fast.yml` (profile=quick، < 10 min، blocker لِكُلّ PR)
  - `nightly.yml` (profile=ci، < 60 min، scheduled cron + manual trigger)
  - `release-gate.yml` (profile=thorough، < 4 h، tag-triggered فَقَط)

  + إضافَة `pytest` markers `@pytest.mark.essential` و `@pytest.mark.optional(profile="quick|ci|thorough")` لِلتَمييز.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | كَيف يَتَكامَل مَع #29 |
|---|---|---|
| **#5** Vertical Slice | mission journey e2e | essential #7 |
| **#12** Adversarial | NaN/Inf/zero injection | essential #1 |
| **#13** Fail-loud | audit + propagate | essential #6 (fault-injection) |
| **#14** Schema parity | TS ↔ Python | essential #4 (wire-level) |
| **#17** Acceptance metrics | 8 canonical | essential #5 |
| **#18** Physics coupling | Vehicle ↔ Controller | essential #8 |
| **#19** Industry baseline | external truth | essential #2 |
| **#20** Determinism | seed + reproducibility | essential #9 |
| **R2** 4-axis parity | C++/Py/WASM/firmware | essential #3 |
| **#11** Session Closure | PENDING_PLAN updates | يَتَكامَل: الـ closure note يَتَضَمَّن tests block |
| **#15** Root-Cause | لا band-aid | يَتَكامَل: تَخفيف test لِتَمريرها = band-aid ❌ |

الـ rule **لا تُلغي** أَيّ Rule سابِقَة. هي **طَبَقَة جَدوَلَة** فَوقها: الـ 9 essential blocker كَما كانَت، الـ optional يَستَخدِم الـ profiles المَوجودَة بِالفِعل بَدَل «all-or-nothing». الـ subagents تَفهَم بِالضَبط ما هو blocker وَما هو scoped — لا تَخمين.

#### F25 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F25 | Hidden test-priority gap (الـ session تُغلَق بِـ subset مِن essential tests بِحُجَّة «وَقت» — مَثَلاً session تَلمِس EKF بِدون adversarial fixture، أَو session تُضيف controller بِدون baseline anchor، أَو session تُضيف cross-boundary endpoint بِدون wire-level TestClient — الـ unit tests تَمُرّ، الـ session تَدَّعي «✅ complete»، لَكِنّ الـ Rule #12/#14/#17/#19 violated صامِتاً؛ أَو الـ opposite: الـ PR يُشَغِّل profile=thorough على كُلّ commit → 45-min feedback loop → developers يَتَخَلَّون عَن الـ tests → silent skip → real essential gap يَتَسَلَّل؛ أَو session closure note بِلا «tests:» block صَريح → لا أَحَد يَعرِف أَيّ tests شُغِّلَت + أَيّ profile + ما تَأَجَّل) | Rule #29 `docs/templates/session_closure.md` (block `## Tests` إلزاميّ بِـ 9 essential checkboxes + optional profile dropdown) + `tools/check_session_test_coverage.py` (يَفحَص آخِر commit + يُؤَكِّد essential tests مَوجودَة لِكُلّ DAL ≥ B file تُعَدَّل) + CI workflows split (`pr-fast.yml` quick، `nightly.yml` ci، `release-gate.yml` thorough) + `pytest.mark.essential` و `pytest.mark.optional(profile=...)` markers + `MOCK_DEBT.yaml::test_priority_debt` (kind جَديد لِلـ legacy sessions الَّتي أُغلِقَت بِدون essential coverage كامِلَة) + cross-reference Rules #5/#12/#13/#14/#17/#18/#19/#20/R2 (لا تَكرار للـ overlap — الـ 9 essential ≡ مَجموع الـ rules السابِقَة، #29 يُجَدوِلهم) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-29` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
