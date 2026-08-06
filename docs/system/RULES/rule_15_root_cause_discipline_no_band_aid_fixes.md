> Rule #15 — Root-Cause Discipline (No Band-Aid Fixes)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #15 — Root-Cause Discipline (No Band-Aid Fixes)

> أُسِّسَت **2026-05-21** بِطَلَب صَريح مِن المُستَخدِم. القَواعِد #1-#14 تَحرُس **بِنية الكود** (مَكتوب؟ مُتَّصِل؟ مُختَبَر؟ صَحيح عَدَدياً؟ مُتَّفِق عَبر الحُدود؟). #15 تَحرُس **مَنهَجيَّة الإصلاح**: كُلّ مُشكِلَة تُكتَشَف يَجِب أن تُفحَص كَأَنَّها عَرَض (symptom)، الإصلاح يَكون عِندَ المُسَبِّب الجَذريّ، الحُلول التَرقيعيَّة (band-aid / workaround) مَمنوعَة.
>
> **السُؤال الحاسِم**: «لَو نَفس الـ bug ظَهَر في مَلَفّ آخَر غَداً، هَل الـ fix الحاليّ يَمنَعه؟ نَعَم → جَذريّ ✅. لا → تَرقيعيّ ❌ مَرفوض.»

| الحالَة | السُلوك |
|---|---|
| اكتِشاف bug / failure / unexpected behaviour | اِسأَل «لِماذا؟» 5 مَرَّات (5-Whys) قَبل أَيّ سَطر كود |
| الـ symptom في مَلَفّ واحِد | اِبحَث `grep` في كُلّ الـ codebase عَن نَفس النَمَط — هَل المُشكِلَة مُكَرَّرَة في 5، 10، 18 مَوضِع؟ |
| إصلاح مُقتَرَح | اُكتُب نَصّاً صَريحاً قَبل البَدء: «الـ symptom هو X. الـ root cause هو Y. الـ fix يُعالِج Y، لَيس X» |
| فَحص الـ converse | هَل الـ fix يُعالِج كُلّ ظُهور لِلـ root cause؟ أَم فَقَط هذا الـ instance؟ |
| Regression test | يَفحَص الـ root cause (يَفشَل لَو الـ root cause رَجَعَ في مَلَفّ آخَر)، لَيس فَقَط الـ symptom المَحَلِّيّ |
| ادّعاء «المُشكِلَة مَحلولَة» | يَجِب أن يَجتاز السُؤال الحاسِم أَعلاه + الـ 6-step checklist في الـ fix description |

**أَنماط مَحظورَة (band-aid)**:

| نَمَط | لِماذا مَحظور | البَديل الجَذريّ |
|---|---|---|
| `try/except: pass` عَلى exception غَير مَفهوم | يُخفي الـ root cause + يَكسِر Rule #13 | اِفهَم الـ exception، اِصلَح المُسَبِّب، re-raise إن لَزِم |
| `if value is None: value = default` بِدون فَهم لِماذا None | data flow bug صامِت | تَتَبَّع لِماذا الـ value None ثُمّ اِصلَحها عِندَ المَصدَر |
| Hard-code قيمة لِتَجاوُز validation فاشِل | يُخفي contract violation | اِصلَح الـ contract أَو الـ validation logic |
| تَعديل test لِيَمُرّ بَدَل إصلاح الكود | يَكسِر Testing discipline | اِفهَم لِماذا الـ test يَفشَل — الـ test ground truth |
| `// @ts-ignore` أَو `# type: ignore` بِدون توثيق + ticket | يُخفي type bug | اِصلَح الـ type contract |
| Catch broad exception ثُمّ log فَقَط (لا re-raise) | silent failure — يَكسِر Rule #13 | re-raise أَو handle بِصَراحَة + audit |
| إضافَة `sleep()` لِتَجاوُز race condition | non-deterministic patch | اِصلَح الـ synchronisation الحَقيقيّ |
| إصلاح schema field واحِد بِدون فَحص الـ pattern في الـ codebase كُلِّها | يَكسِر Rule #14 (18 bug مُتَطابِق) | اِفحَص كُلّ المَواضِع + CI gate يَمنَع تَكرار النَمَط |
| إصلاح symptom في الـ UI بِدون فَحص هَل الـ backend يُرسِل قيمَة خاطِئَة | يَكسِر Rule #3 (backend = SoT) | اِصلَح عِندَ الـ backend أَوَّلاً |
| `// TODO: fix later` عَلى flight code (DAL ≥ B) | mock debt صامِت — يَكسِر Rule #7 | اِفتَح entry في `MOCK_DEBT.yaml` أَو اِصلَح فَوراً |

**أَمثِلَة تاريخيَّة في JIHAD** (الَّتي أَسَّسَت هذه القاعِدَة ضِمنياً):

| المُشكِلَة | Symptom | Band-aid مَحتَمَل | Root Cause | الإصلاح الجَذريّ |
|---|---|---|---|---|
| NaN-poisoning في EKF | EKF15 يَنهار صامِتاً | clamp NaN في الـ output | لا R-floor + `matrix.inverse()` فاشِل صامِتاً + Joseph form مَفقود | Rule #12 (أَصلَحَ EKF15+22 + UKF15 + CKF15 دَفعَة واحِدَة) |
| 18 schema drift bugs | `POST /api/vehicles` يَرجِع 422 | تَعديل `vehicle.ts` سَطر واحِد | «شِبه-camelCase» نَمَط مُتَكَرِّر + offline tolerance يَبتَلِع 422 + لا CI gate | Rule #14 (wire-level test + `check_ts_python_schema_parity.py`) |
| `dare.cpp` في ARM binary | ARM link fails بِـ exceptions disabled | تَفعيل exceptions في ARM | `LqrController` constructor يَستَدعي `solve_dare()` → design-time backdoor | Rule #6 (Source-Set Classification + offline runner + `gain_table.bin`) |
| `useSimStore` يَتَجاهَل `useGncStore` | sim يُشَغِّل PID رَغم اختيار LQR | تَعديل `startMockRun` لِيَقرَأ store آخَر | لا cross-store wiring test بِـ non-default value | Rule #9 (Playwright wiring test يَلتَقِط payload) |

**Enforcement**:
- قَبل قَول «done» في أَيّ session: 6-step checklist (5-Whys → scope → root cause → converse → regression → critical question) يَجِب أن تَجتاز جَميعها
- لِأَيّ bug fix في الـ commit message / PR description: حَقل صَريح **«Symptom → Root Cause → Fix Scope»** بَدَل وَصف الـ fix فَقَط
- F11 fault class: «Symptom-only fix» (band-aid يُخفي root cause، نَفس الـ bug يَتَكَرَّر في مَلَفّ مُجاوِر)
