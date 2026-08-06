> Rule #37 — Input-Derived Physics (No Hardcoded Stand-ins for Computed Quantities)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #37 — Input-Derived Physics (No Hardcoded Stand-ins for Computed Quantities)

> أُسِّسَت **2026-05-31** بِطَلَب صَريح مِن المُستَخدِم بَعد اكتِشافه على الشاشة الحَيَّة أنّ `d.burnout_altitude_m = 50000.0` كانَت **مُثَبَّتَة** في `targeting_solver.cpp` — قيمَة لا تَعتَمِد على الصاروخ وَلا المَدى، فَأَعطَت أَوجاً ‎~50 كم لِكُلّ مَسار حَتّى مَدى ‎3 كم (سُؤال المُستَخدِم: «لا أُريد شَيئاً يُثَبَّت في الكود هكذا يُعطي نَتيجَة غَير مَحسوبَة»). Rule #18 تَشتَقّ **الاستِقرار** مِن الجِيومتري («derive, don't declare») لَكِنّها مَحصورَة في الـ stability؛ Rule #37 تُعَمِّم المَبدَأ على **كُلّ كَمّيَّة فيزيائيَّة دالَّة في مُدخَلات التَشغيل**.

#### القاعِدَة في سَطر واحِد

> **«كُلّ كَمّيَّة فيزيائيَّة هي دالَّة في مُدخَلات التَشغيل (الصاروخ، الجِيومتري، المَدى، البيئَة، الهَدَف) يَجِب أن تُشتَقّ مِنها حِسابياً — لا تُثَبَّت كَثابِت في الكود. ثابِت مُثَبَّت لِكَمّيَّة قابِلَة لِلحِساب = نَتيجَة غَير مَحسوبَة = مَمنوع.»**

#### السُؤال الحاسِم (الـ discriminator)

> «لَو غَيَّرتُ الصاروخ أَو الهَدَف أَو الجِيومتري أَو البيئَة، هَل يَجِب أن تَتَغَيَّر هذه القيمَة؟ → نَعَم: تُشتَقّ. لا: يَجوز تَثبيتها.»

#### الـ taxonomy — ما يَجوز تَثبيته vs ما يَجِب اشتِقاقه

| الفِئَة | مُثَبَّت؟ | أَمثِلَة |
|---|---|---|
| ثوابِت كَونيَّة | ✅ مَسموح | `g0=9.80665`، `EARTH_R`، `μ` (GM)، `R`، `π`، تَحويلات الوَحَدات |
| مُعامِلات نَموذَج مُوَثَّقَة | ✅ مَسموح (مَع citation/comment — Rule #19/#34) | boost efficiency 0.7، Cd correlations، نِسَب تَجريبيَّة |
| حُدود envelope | ✅ مَسموح (Rule #32) | max-Q ceiling، Mach max، dt floor |
| ثوابِت عَدَديَّة/خوارزميَّة | ✅ مَسموح (Rule #25) | tolerances، `max_iter`، `epsilon` |
| **كَمّيَّة دالَّة في المُدخَلات** | ❌ **مَمنوع** | burnout altitude (f(boost))، payload mass (f(rocket))، required ΔV، max-Q الفِعليّ (f(trajectory)) |

#### الـ 4 شُروط الإلزاميَّة (كود physics/solver/mission/dynamics)

| الحالة | السلوك |
|---|---|
| كَمّيَّة فيزيائيَّة دالَّة في المُدخَلات | تُشتَقّ في دالَّة `estimate_*`/`compute_*`/`derive_*` تَأخُذ المُدخَلات؛ لا literal |
| غياب المُدخَل لِلاشتِقاق | fallback **مُشتَقّ** (مَثَلاً range-scaled) — لا ثابِت سِحريّ؛ + entry في `MOCK_DEBT` إن مُؤَقَّت |
| ثابِت في كود physics | يَجِب أن يَكون في إحدى الفِئات المَسموحَة، مَع تَعليق يُصَنِّفه (كَونيّ/مُعامِل/حَدّ/عَدَديّ) |
| **default/توصية مَعطى فيزيائيّ قابِل لِلتأليف (operator knob)** | **يَجِب أن يُشتَقّ هو الآخَر مِن المُدخَلات** — لا flat constant. الـ sandbox (R7.34) يَسمَح لِلمُشغِّل بِالتجاوُز، لكنّ القيمَة الافتراضيَّة/الموصى بها لِكَمّيَّة دالَّة في (الصاروخ/الهدف/المدى) تُشتَقّ، لا تُثبَّت. مِثال: `burnout_pitch_deg` الافتراضيّ لِلـ pitch program يَجِب أن يُشتَقّ مِن T/W + المقاومة + المدى، لا 45° ثابتة. **توسيع 2026-06-01 (J-R7.RULE18-ENF)**: حرف Rule #37 كانَ يَمسِك literals في C++ فَقَط؛ هذه الفِقرَة تَمُدّه إلى «default المعطى القابل للتأليف» (لأنّ الـ operator knob لَيس literal، فبوّابة `check_input_derived_physics.py` لا تَراه). الإنفاذ: مُراجَعَة يَدَويَّة في الـ checklist السُؤال 30 حالياً؛ بوّابة آليَّة مُجَدوَلَة. |
| ادّعاء «session complete» يَلمِس physics | لا literal فيزيائيّ دالّ-في-المُدخَلات بَقِيَ بِلا اشتِقاق أَو تَبرير مُسَجَّل؛ وَلا default لِـ operator knob فيزيائيّ بَقِيَ flat constant حَيث يُمكِن اشتِقاقه |

#### أَنماط مَحظورَة + مَسموحَة

```cpp
// ❌ مَمنوع: قيمَة دالَّة في الصاروخ/المَدى مُثَبَّتَة → نَتيجَة غَير مَحسوبَة
d.burnout_altitude_m = 50000.0;      // 50 km لِكُلّ صاروخ + كُلّ مَدى
d.payload_mass_kg    = 100.0;        // كُتلَة ثابِتَة بِغَضّ النَظَر عَن الصاروخ

// ✅ مَسموح: مُشتَقّ مِن المُدخَلات (+ fallback مُشتَقّ عِندَ غياب القُدرَة)
d.burnout_altitude_m =
    estimate_burnout_altitude_m(in.rocket, ground_range_m);  // f(rocket, range)

// ✅ مَسموح: ثابِت كَونيّ (مُصَنَّف صَراحَةً)
constexpr Scalar G0 = 9.80665;       // universal constant
// ✅ مَسموح: مُعامِل نَموذَج مُوَثَّق
constexpr Scalar kBoostEfficiency = 0.7;  // gravity+drag loss model coeff (Rule #34)
// ✅ مَسموح: حَدّ envelope (Rule #32)
constexpr Scalar kMachMax = 10.0;    // aero tables cover [0,8] + 25% margin
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `burnout_altitude_m = 50000` | `estimate_burnout_altitude_m(rocket, range)` | الأَوج/الزَمَن يَتَجاهَلان الصاروخ والمَدى |
| `payload_mass_kg = 100.0` لِـ max-G | يُشتَقّ مِن كُتلَة الصاروخ الفِعليَّة | max-G لِصاروخ آخَر يَبقى كَما هو |
| `kSomething = 50000 // typical` (مُسَمّى لَكِنّه دالّ-في-المُدخَلات) | اشتِقاق — التَسمِيَة لا تُصلِح كَمّيَّة يَجِب حِسابها | Rule #25 يُسَمّي، #37 يَشتَقّ |
| fallback ثابِت عِندَ غياب المُدخَل | fallback مُشتَقّ (range-scaled) + `MOCK_DEBT` | الثابِت يُعيد المُشكِلَة الأَصليَّة |

#### Pattern Reference (لِلتَقليد)

- **founding instance + الإصلاح**: `@/home/yoga/FULL/m13/core_cpp/src/mission/targeting_solver.cpp::estimate_burnout_altitude_m` — يَشتَقّ burnout altitude مِن (v_burnout · t_burn) أَو range-scaled fallback، مَحدوداً + adversarial-guarded.
- **النَمَط المَرجِعيّ السابِق**: Rule #18 — `compute_static_margin_calibers_full_tank` يَشتَقّ الاستِقرار مِن الجِيومتري بَدَل hand-write.

#### Scope

تَنطَبِق على: `core_cpp/src/{mission,gnc,dynamics,nav,estimator,sim,design,control}/` + `py_glue/m13_py/server/{presets,gnc_factories,mission}.py` + أَيّ كود يَحسُب كَمّيَّة فيزيائيَّة. لا تَنطَبِق على: DAL D (UI/theming)، test fixtures، الثوابِت الكَونيَّة/المُعامِلات/الحُدود المُصَنَّفَة.

> **Scope blind spot (F-G discovery, J-F-G.1 2026-06-05)**: الـ existing scope **لا يَشمَل** `web/src/composers/` + `web/src/lib/` — الـ wizard's TS layer. الـ founding offender كانَ `LIFT_TO_DRAG_BY_FAMILY[family]` في `web/src/composers/familyDesignProfile.ts:194` — table بِـ L/D ثابِت لِكُلّ صاروخ family (انتي-تَنك ATGM = 0.8، cruise = 8.0...) تَجاهَلَ الـ fin/wing/body geometry بِالكامِل. الـ Range badge في Stage 1.2 كانَ يَعرِض «2.9 km لِـ Qabthah1» بِغَضّ النَظَر عَن أَيّ تَعديل عَلى الـ design. الـ violation سَدَّتها J-F-G.1 (يُنشِئ `core/derive_trim_ld` + WASM binding + per-spec consumer) لَكِنّ الـ **CI gate الَّذي يَمنَع الـ regression** (TS-layer scope expansion) مُجَدوَل في `MOCK_DEBT::rule-37-ts-composer-scope` لِـ J-RULE-37.TS-SCOPE-EXPANSION. الـ closure of J-RULE-37.TS-SCOPE-EXPANSION سَيُضيف `web/src/composers/*.ts` + `web/src/lib/*.ts` إلى الـ scope أَعلاه بِـ allow-list لِلـ UI constants (color/layout/animation) + block-list لِلـ physical scalars (L/D، Cd، lift slope، structural margins).

#### Enforcement (مُجَدوَل J-R7.40.x)

- **`tools/check_input_derived_physics.py`** — يَفحَص إسناد مُتَغَيِّر بِـ suffix فيزيائيّ (`_m`/`_km`/`_kg`/`_mps`/`_s`/`_pa`/`_rad`/`_n`/`_w_m2`...) إلى literal رَقَميّ ≠ {0, 1, -1} في كود الـ scope، ويَطلُب: (أ) تَعليق يُصَنِّفه ضِمن الفِئات المَسموحَة، أَو (ب) اشتِقاق دالّيّ، أَو (ج) `MOCK_DEBT::hardcoded_physics_debt` entry مَع `remove_by_session`.
- **founding sweep**: `burnout_altitude_m` ✅ (مُصلَح J-R7.40.0)؛ `payload_mass_kg = 100.0` (مُرَشَّح تالٍ) + sweep لِبَقيَّة `core_cpp/src/mission/`.
- **F-G immediate fix (2026-06-05)**: الـ wizard's Range badge L/D source upgraded من family-constant lookup إلى per-spec `core.derive_trim_ld(spec, mach, alt)` derivation عَبر `useDesignFeedback.trimLd` (J-F-G.1). الـ TS-layer scope expansion مُجَدوَل (انظر §Scope blind spot أَعلاه).

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | العَلاقَة بِـ #37 |
|---|---|---|
| **#18** Physics-Architecture | اشتِقاق الاستِقرار مِن الجِيومتري | #37 يُعَمِّم «derive, don't declare» مِن stability إلى **كُلّ** كَمّيَّة دالَّة في المُدخَلات |
| **#25** Self-Documenting | تَسمِيَة الـ magic numbers | مُكَمِّل: رَقَم مُسَمّى قَد يَبقى مُثَبَّتاً خاطِئاً (#37 يَشتَقّه) |
| **#32** Physical Envelope | حُدود min/max | تَكامُل: الحَدّ ثابِت مَسموح؛ القيمَة الدالَّة لا |
| **#34** Approximation Fidelity | الـ estimate مُعَلَّم + parity | #37 يَضمَن أنّ **مُدخَلات** الـ estimate مُشتَقَّة، لا مُثَبَّتَة |
| **#36** Output Provenance | القيمَة المَعروضَة تَتَتَبَّع backend | #37 يَمنَع أنّ يَكون مَصدَر الـ backend نَفسه ثابِتاً مُثَبَّتاً |

#### F31 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F31 | Hardcoded input-derived physics (كَمّيَّة فيزيائيَّة دالَّة في مُدخَلات التَشغيل — burnout altitude، payload mass، إلخ — مُثَبَّتَة كَثابِت بَدَل اشتِقاقها → «نَتيجَة غَير مَحسوبَة» تَتَجاهَل الصاروخ/المَدى/الجِيومتري الفِعليَّة؛ صَحيحَة صُدفَةً لِحالَة واحِدَة (long-range)، كارِثيَّة لِلباقي (3 كم → أَوج 50 كم)؛ تَمُرّ كُلّ الفُحوصات لِأنّ الرَقَم «صَحيح عَدَدياً» وَ«بِوِحدَة صَحيحَة» وَ«ضِمن الحُدود» — لَكِنَّه لا يُحسَب) | Rule #37 `tools/check_input_derived_physics.py` (physical-suffix variable = literal في physics code) + الـ taxonomy (كَونيّ/مُعامِل/حَدّ مَسموح، دالّ-في-المُدخَلات مَمنوع) + `MOCK_DEBT::hardcoded_physics_debt` + السُؤال الحاسِم «لَو غَيَّرتُ المُدخَل هَل تَتَغَيَّر؟» |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-37` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
