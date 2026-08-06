> Rule #36 — Output Provenance (صِدق المُخرَجات المعروضة — DAL D included)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #36 — Output Provenance (صِدق المُخرَجات المعروضة — DAL D included)

> أُسِّسَت **2026-05-30** بَعد فَحص عَميق ضِدّ Zarchan "Tactical and Strategic Missile Guidance" Ch.3 (Method of Adjoints and the Homing Loop) كَشَفَ `miss_distance_m: 6.2` ثابِتاً مُلفّقاً يَصِل لِلمُشغّل في المَسار الحيّ (`web/src/stores/useSimStore.ts:598`) — كُلّ KPI مُجاوِر (apogee/max_q/max_g/flight_time) مَربوط بِـ `data.meta.*` حَقيقيّ، إلّا miss الَّتي لا backend يَحسِبها (الـ 6-DOF لا يَحسِب CPA — اِنظُر فَحص Ch.3 MAJOR-2). القَواعِد #1–#16 تَحرُس **المُدخلات** (UI → endpoint → runtime consumer)؛ Rule #36 هي **المرآة المفقودَة** لِلـ **المُخرَجات** (backend → قيمة → شاشة المُشغّل)، تماماً كَما Rule #10 مرآة Rule #1.
>
> نَجا الـ 6.2 لِأنّه وَقَعَ في **تَقاطُع النِقاط العَمياء**: DAL D (تَستَثنيه #12/#13/#20/#25/#26 صَراحَةً)، غَير مُعلَن (Rule #16 gate يَقرَأ `UI_RUNTIME_REACH.yaml` فَقَط — registry-driven، لا يَمسَح الكود)، غَير مُسَمّى كـ mock (Rule #7 grep يَبحَث عَن `MOCK\|_stub\|_fake\|fixme` — `6.2` المُجرَّد لا يُطابِق). الدَليل القاطِع على الوَعي الجُزئيّ: `web/src/stores/__tests__/sim_fail_loud.spec.ts:107` يَقفِل miss على `undefined` في مَسار الفَشَل — لَكِنّ مَسار النَجاح بَقِيَ يُزَيِّف.

#### القاعِدَة في سَطر واحِد

> **«كُلّ قيمة تُعرَض لِلمُشغّل (KPI، verdict، badge، metric، رَقَم في تَقرير) يَجِب أن تَكون في واحِدَة مِن ثَلاث حالات فَقَط: (1) **حَقيقيّة** — تَتَتَبَّع إلى حِساب backend فِعليّ عَبر grep، أَو (2) **مُعَلَّمة** — تَحمِل label صَريح (`estimate` / `unavailable` / `—`) يُخبِر المُشغّل أنَّها لَيست مَقيسَة، أَو (3) **مُسَجَّلَة** — placeholder مُؤَقَّت لَه entry في `MOCK_DEBT.yaml::fabricated_output_debt` مَع `remove_by_session`. الثابِت المُلفّق الَّذي يَتَنَكَّر كَقيمَة مَقيسَة = مَمنوع.»**

#### العَقد الثُلاثيّ (قَلب القاعِدَة)

عِندَما تَحتاج عَرض رَقَم وَلا مَصدَر حَقيقيّ لَه، اختَر **واحِداً** — لا رابِع:

| الخيار | متى | السلوك |
|---|---|---|
| **اربطه بالـ backend** | المصدر موجود | `miss_distance_m: data.meta.miss_distance_m` |
| **أظهِر «غير متاح»** | الـ backend لا يحسبه بعد | `miss_distance_m: null` → الـ UI يعرض `—` أو يُخفي البطاقة |
| **سجّله كـ mock مؤقّت** | placeholder ضروريّ | قيمة + comment `MOCK: see MOCK_DEBT::<id>` + entry مع `remove_by_session` |

#### الـ 4 شُروط الإلزاميَّة

| الحالة | السلوك |
|---|---|
| حقل في `kpis`/`metrics`/`verdict`/تقرير معروض | قيمته إمّا تعبير يقرأ `data.*`/`api.*`/`props.*`/store getter (حقيقيّة)، أو `null`/`undefined` + UI fallback صريح، أو literal + comment `MOCK:` + MOCK_DEBT entry |
| حقل قيمته literal رقميّ ثابت بينما أشقّاؤه يُقرَأون من مصدر | blocker — هذا نمط الـ 6.2 بالضبط |
| الـ backend لا يُنتِج قيمة مطلوبة في الـ UI | الـ UI يعرض `unavailable`/`—`، لا يخترع رقماً (Rule #13 fail-loud يَمتَدّ إلى DAL D عند العرض) |
| ادّعاء «الميزة تعرض X» | grep يؤكّد أنّ X يتتبّع إلى حساب backend، أو entry في `UI_RUNTIME_REACH.yaml` بـ status مناسب |

#### أنماط محظورة + مسموحة

```typescript
// ✗ ثابت مُلفّق يبدو مقيساً (الجار يُربَط بمصدر حقيقيّ، وهو وحده ثابت)
kpis: { apogee_m: Math.round(data.meta.apogee_m), miss_distance_m: 6.2 }

// ✓ مربوط بمصدر backend حقيقيّ
kpis: { apogee_m: Math.round(data.meta.apogee_m), miss_distance_m: data.meta.miss_distance_m }

// ✓ غير متاح بصراحة (الـ UI يعرض — بدل رقم كاذب)
kpis: { apogee_m: Math.round(data.meta.apogee_m), miss_distance_m: null }

// ✓ placeholder مُسجَّل (label + MOCK_DEBT entry + remove_by_session)
kpis: { miss_distance_m: 6.2 /* MOCK: see MOCK_DEBT::fabricated-output-sim-miss */ }
```

#### Pattern Reference (anti-pattern الحيّ الذي أسّس القاعدة)

- `@/home/yoga/FULL/m13/web/src/stores/useSimStore.ts:598` + `:1160` — `miss_distance_m: 6.2` ثابِت في المُنهي المُشترَك (live + mock) بَينَما أشقّاؤه مَربوطون بِـ `data.meta.*`
- `@/home/yoga/FULL/m13/web/src/stores/__tests__/sim_fail_loud.spec.ts:107` — الدَليل على الوَعي الجُزئيّ: miss مَقفولَة على `undefined` في مَسار الفَشَل، لَكِنّ مَسار النَجاح بَقِيَ يُزَيِّف
- النَمَط الصَحيح لِلتَقليد: `apogee_m: Math.round(data.meta.apogee_m)` في نَفس الكائن — مَربوط بِمَصدَر حَقيقيّ

#### Scope

تَنطَبِق على طبقة العَرض كاملةً **بما فيها DAL D** (هنا الفَرق عن باقي القواعد الَّتي تَستَثني DAL D): `web/src/stores/`، `web/src/views/`، `web/src/components/`، وأيّ `RunResponse`/تقرير backend يُغذّي الشاشة. لا تَنطَبِق على: قيم الإدخال الافتراضيّة في النماذج/الـ drafts (Rule #16 يُغطّيها)، test fixtures، generated code، الثوابت الفيزيائيّة المُسمّاة (Rule #25).

#### Enforcement (مُجَدوَل J-R7.39.1..2)

- **J-R7.39.1** `tools/check_output_provenance.py` (~4h): يَمسَح كائنات `kpis`/`metrics`/`verdict` في `web/src/`؛ أيّ حقل قيمته literal رقميّ ثابِت بَينَما أشقّاؤه مَربوطون بِـ `data.*`/`api.*`/store getter → fail، إلّا `null`/`undefined` أو comment `MOCK:` + entry في `MOCK_DEBT.yaml::fabricated_output_debt`.
- **J-R7.39.2** الإصلاح الفِعليّ (~3h): ربط `miss_distance_m` بِمَصدَر backend حَقيقيّ (بَعد إغلاق فَحص Ch.3 MAJOR-2: CPA + miss في الـ run pipeline) أَو `null` + UI `—`؛ + توسيع نطاق Rule #13 إلى DAL D عند عرض قيمة؛ + populate `MOCK_DEBT.yaml::fabricated_output_debt` بِالـ 6.2 الحاليّة.

#### العلاقة بالقواعد الأخرى

| Rule | المُهِمَّة | العلاقة |
|---|---|---|
| **#16** Runtime reachability | UI input → runtime consumer | #36 مرآته: backend → displayed output |
| **#13** Fail-loud | failure → loud | #36 يَمتَدّ به إلى DAL D: لا قيمة مُلفّقة بَدَل الفَشَل |
| **#34** Approximation fidelity | estimate → label + contract | #36 يَمنَع الـ estimate غَير المُعَلَّم في سطح العرض |
| **#7** Mock debt | كل mock مُسَجَّل | #36 يُضيف `fabricated_output_debt` kind لِلـ literals غَير المُسمّاة |

#### F30 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F30 | Fabricated output (قيمة ثابِتَة مُلفّقَة تَتَنَكَّر كَقياس حَقيقيّ على شاشة المُشغّل — لا backend، لا label، لا MOCK_DEBT entry — المُشغّل يَتَّخِذ قَراراً على رَقَم مُختَرَع) | Rule #36 `tools/check_output_provenance.py` + العَقد الثُلاثيّ + توسيع Rule #13 لِـ DAL D + مرآة Rule #16 + `MOCK_DEBT.yaml::fabricated_output_debt` |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-36` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
