> Rule #17 — Acceptance-Metric Completeness (Verify Stage, DAL ≥ B)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #17 — Acceptance-Metric Completeness (Verify Stage, DAL ≥ B)

> أُسِّسَت **2026-05-21** بَعد قِراءَة Jackson (APL) — *Overview of Missile Flight Control* (`@/home/yoga/FULL/m13/docs/references/29-01-Jackson-missile-autopilot.md` §VII + §VIII). الـ rules السابِقَة (#5 Vertical Slice، #12 Adversarial، #15 Root-Cause) تَحرُس **هَل الكود يَعمَل بِدون انهيار؟**. Rule #17 تَحرُس **هَل التَصميم قابِل لِلطَيران؟** — internal tests «خَضراء» لا تَكفي لَو نِصف الـ industry metrics غَير مَقيس.

#### القاعِدَة في سَطر واحِد

> **«كُلّ release لِـ controller / estimator / guidance DAL ≥ B يَجِب أن يَنشُر الـ 8 canonical metrics في الـ Verify stage. مِقياس مَفقود = release غَير مُكتَمِل. مِقياس تَحت الـ threshold المَنشور = release مَرفوض (إلّا بِـ exemption مُوَثَّق في `MOCK_DEBT.yaml::robustness_waiver`).»**

#### الـ 8 Canonical Metrics

عِندَ أَمر «اِنحَرِف بِـ N g» (step input):

| الـ metric | السُؤال البَسيط | الـ threshold (Jackson §VII) |
|---|---|---|
| `rise_time_s` | كَم ثانيَة حَتّى الصاروخ يَصِل لِـ 90% مِن N g؟ | ≤ design target (per vehicle) |
| `settling_time_s` | كَم ثانيَة حَتّى يَستَقِرّ ضِمنَ ±2% مِن N g؟ | ≤ design target |
| `overshoot_pct` | هَل تَخَطّى N g؟ كَم %؟ | ≤ 30% |
| `steady_state_error` | اِستَقَرّ على N g أَم على (N-δ) g؟ | ≤ 5% |
| `cross_coupling_pct` | كَم تَحَرَّك في المَحاوِر الأُخرى بِدون أَمر؟ | ≤ 10% |
| `gain_margin_db` | كَم خَطَأ في النَموذَج نَتَحَمَّل قَبل عَدَم الاستِقرار؟ | **≥ 6 dB** |
| `phase_margin_deg` | كَم تَأخير زَمَنيّ نَتَحَمَّل؟ | **≥ 30°** |
| `command_to_motion_lag_ms` | كَم ms بَين الأَمر وَأَوَّل حَرَكَة فِعليَّة؟ | ≤ design target |

#### Anti-patterns (مَحظورَة)

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| Verify endpoint يُرجِع `rise_time_s` فَقَط | يُرجِع dataclass `AcceptanceReport` بِالـ 8 حُقول كُلِّها | حُقول مَفقودَة = bugs مُخَبَّأَة (e.g. SS-error غَير مَقيس → silent gain mismatch) |
| Controller PR يُغلَق بِـ «65 tests pass» | PR يَتَطَلَّب block `## Acceptance Metrics` يَنسَخ الـ 8 + pass/fail | tests داخِليَّة تُؤَكِّد «الكود لا يَنهار»، لا «الصاروخ يَطير» |
| GM = 4 dB لَكِنّ الـ release يُقبَل صامِتاً | CI gate يَرفُض، إلّا بِـ `robustness_waiver` في `MOCK_DEBT.yaml` يَشرَح لِماذا + remove_session | الـ industry standard مَوضوع لِسَبَب — تَجاوُزه يُسَجَّل صَراحَةً |
| `acceptance_report.json` بِـ `gain_margin_db: null` | الـ schema يَفرِض الحُقول الثَمانيَة `Required`، لا `Optional` | `null` يَكسِر Rule #13 (silent fallback) |
| Verify page يَعرِض numbers بِلا context | كُلّ مِقياس مَع badge (🟢/🔴) + threshold + measured + delta | المُستَخدِم يَجِب أن يَعرِف «هَل أَنا تَحت أَم فَوق؟» |

#### Pattern Reference (لِلتَقليد)

- **Three-loop autopilot baseline**: Jackson Page 20 (Mach 3 / α=10°) — كُلّ controller لَه fixture مُماثِل في `core_cpp/tests/baselines/<algo>/<vehicle>_<mach>_<alpha>.csv`
- **Robustness numbers**: `core_cpp/src/gnc/design/robustness_metrics.cpp` (planned، J-R7.10.1) يَحسُب Bode + Nichols + GM/PM
- **Verify UI**: `web/src/views/stage4/Page42Verify.vue` يَعرِض الـ 8 badges (حالياً يَعرِض 3 فَقَط — `rise_time` + `settling` + `cross_coupling`)

#### Scope

تَنطَبِق على:
- `core_cpp/src/gnc/{controllers}/*.cpp` — كُلّ controller (PID، 3-loop، LQR، H∞، INDI، NMPC)
- `core_cpp/src/nav/{ekf,ukf,ckf}*.cpp` — estimator يَعرِض state-tracking metrics
- `core_cpp/src/gnc/guidance/*.cpp` — guidance يَعرِض miss distance + closure rate + LOS-rate accuracy
- `py_glue/m13_py/server/{verify,sim_runner,acceptance}.py` — endpoint يَحسُب وَيُرجِع
- `web/src/views/stage4/Page42Verify.vue` — UI يَعرِض

لا تَنطَبِق على: DAL D (UI، theming)، design-only modules (`covariance_homing.cpp`، `stability_analyzer.cpp`).

#### Enforcement (مُجَدوَل J-R7.10.1)

- **Schema جَديدَة** `AcceptanceReport` في `py_glue/m13_py/server/acceptance.py` بِـ الحُقول الثَمانيَة `Required`، لا `Optional`. الـ Verify endpoint يَرفُض الـ run artifact لَو حَقل واحِد ناقِص
- **CI gate جَديد** `tools/check_robustness_margins.py` — يَفحَص كُلّ release artifact: لَو `gain_margin_db < 6` أَو `phase_margin_deg < 30` بِلا `robustness_waiver` → fail الـ PR
- **PR template يَتَوَسَّع** بِـ block `## Acceptance Metrics` إلزاميّ لِأَيّ session تَلمِس `gnc/` أَو `nav/` flight_essential/optional
- **`tools/check_acceptance_completeness.py`** — لِكُلّ commit يَلمِس controller/estimator/guidance، يَفحَص أنّ الـ Verify endpoint يَحسُب الـ 8، الـ UI يَعرِضها، الـ test يُؤَكِّد الـ thresholds

#### F13 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F13 | Partial verification (release يُقبَل بِـ subset مِن الـ canonical metrics — overshoot/SS-error/margins غائِبَة → silent design bug) | Rule #17 `AcceptanceReport` schema + `check_robustness_margins.py` + `check_acceptance_completeness.py` + Verify UI badges |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-17` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
