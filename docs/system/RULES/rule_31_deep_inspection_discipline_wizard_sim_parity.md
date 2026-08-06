> Rule #31 — Deep Inspection Discipline (Wizard ↔ Sim Parity)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #31 — Deep Inspection Discipline (Wizard ↔ Sim Parity)

> أُسِّسَت **2026-05-23** بَعد فَحص صَفَحات 1.0–1.3 كَشَف **5 فَجَوات Rule #16** حَيث الـ wizard يَكتُب بَيانات لا تَصِل لِلمُحاكاة. الـ badges وَالمُعايَنة 3D تَعرِض أَرقاماً مُختَلِفَة عَن الـ sim لِأَنَّها تَقرَأ مِن الـ draft بَينَما الـ sim يَقرَأ مِن الـ catalog YAML. القَواعِد السابِقَة (#5 Vertical Slice، #16 Runtime Reachability) وَثَّقَت المَبدَأ لَكِنّ **لا أَداة وَلا مَنهَج فَحص** فَرَضَ التَحَقُّق عِندَ كُلّ فَحص صَفحَة.

> **مُوَسَّعَة 2026-05-30 (عُمق الفَحص)**: بَعد ~12 جَلسة فَحص مُتَتالِيَة عَلى Stage 2 (R7.53 → R7.59.5) أَعادَت اكتِشاف **نَفس الـ 8 فِئات** عَلى كُلّ صَفحَة، تَبَيَّنَ أنّ التَتَبُّع الأَصليّ (6 طَبَقات، input-only، اتِّجاه واحِد) لَه **3 نِقاط عَمياء**: (أ) **مَنبَع الـ clone** (catalog YAML) غَير مَفحوص — فَتَتَسَرَّب bugs الاستِنساخ (`cloneSource → stages_override=null`، baseline-parity false-positives في `J-VEHICLE-BASELINE-PARITY`)، (ب) **الـ persist-wire** (PATCH draft، `extra="forbid"`) مُوازٍ لِلـ run-wire وَيَنحَرِف عَنه صامِتاً (R7.58 `launcher_type` → 422 مَبلوع كَـ offline)، (ج) **مَسار الإخراج** (sim → KPI) غَير مُتَتَبَّع — فَيَتَسَرَّب رَقَم مُلفّق (Rule #36، `miss_distance_m: 6.2`). التَوسيع يُحَوِّل المَنهَج مِن «6 طَبَقات اتِّجاه واحِد» إلى **round-trip بِـ 8 طَبَقات + اتِّجاهَيْن (input reach + output provenance) + 3 مَسارات + 8 فِئات فَحص إلزاميَّة**.

#### القاعِدَة في سَطر واحِد (مُوَسَّعَة 2026-05-30 — عُمق round-trip)

> **«كُلّ فَحص لِصَفحَة wizard يَبدَأ مِن سُؤالَيْن مُتَلازِمَيْن — لا واحِد: (أ) ما الَّذي يَكتُبه المُستَخدِم هُنا وَلا يَصِل لِلمُحاكاة؟ (input reach — Rule #16)، وَ(ب) ما الَّذي تَحسِبه المُحاكاة وَلا يَعود لِلمُشَغِّل صادِقاً؟ (output provenance — Rule #36) — قَبل أَيّ فَحص سَطحيّ (styling، naming). لِكُلّ حَقل، يُتَتَبَّع round-trip كامِل عَبر 8 طَبَقات: (0) Catalog YAML → (1) Vue component → (2) Pinia store → (3a) run-wire POST `/runs` + (3b) persist-wire PATCH draft → (4) Pydantic (RunRequest + Draft) → (5) `presets.py` → (6) C++ Simulator → (7) RunResponse → KPI/badge. وَكُلّ صَفحَة تُفحَص في 3 مَسارات: blank draft + catalog clone + signed/frozen. انقِطاع في أَيّ طَبَقَة أَو مَسار = فَجوَة تُسَجَّل وَتُصلَح قَبل ادّعاء «الصَفحَة نَظيفَة».»**

#### مَنهَج الفَحص العَميق (8 طَبَقات — round-trip ثُنائيّ الاتِّجاه)

> مُوَسَّع **2026-05-30** مِن 6 طَبَقات input-only إلى 8 طَبَقات round-trip. الجَديد: **L0** (catalog source — مَنبَع مَسار الـ clone، كانَ غَير مَفحوص فَيَتَسَرَّب bug الـ clone)، **L3b** (persist-wire — مُوازٍ لِلـ run-wire، حَقل قَد يَصِل لِلأَوَّل وَيَرفُضه الثاني بِـ 422 — R7.58)، وَ**L7** (output → operator — يَربِط Rule #31 بِـ Rule #36، فَلا يُعرَض رَقَم مُلفّق). الفَحص يَنزِل في الطَبَقات بِالتَرتيب، ثُمّ يَصعَد في L7.

| الطَبَقَة | الاتِّجاه | السُؤال (العُمق) | الأَداة |
|---|---|---|---|
| **L0. Catalog YAML** | ← مَنبَع | هَل مَسار الـ clone يَحمِل الحَقل؟ هَل blank-default يُطابِق clone-value (لا divergence صامِت)؟ | grep في `rocket_properties.yaml` + `specToDraft.ts` |
| **L1. Vue component** | → input | ما الحُقول الَّتي يَكتُبها؟ + clamp (Rule #32) + a11y (`for`/`id`، radiogroup) + signed indicator (Rule #34) + `ModifiedBadge`/`PageDiffPanel` | قِراءَة المَلَفّ |
| **L2. Pinia store** | → input | هَل `update()` يَحمِل signed-draft guard (GAP F)؟ هَل الـ store يَقرَأ الحَقل في `startMockRun()`؟ | grep في `use*Store.ts` |
| **L3a. Run-wire** | → input | هَل الحَقل في `runSim()` POST `/runs` body؟ | grep في `sim.ts::runSim()` |
| **L3b. Persist-wire** | → input | هَل الحَقل في PATCH draft body بِلا 422 (`extra="forbid"`)؟ | grep في `use*Store.ts::flush` + `missions.py`/`vehicles.py` |
| **L4. Pydantic (×2)** | → input | هَل الحَقل في **كِلا** النَموذَجَيْن (RunRequest + Draft)؟ drift بَينهما = F10 | grep في `schemas.py` + `missions.py`/`vehicles.py` |
| **L5. presets.py** | → input | هَل يُطَبَّق عَلى الـ preset قَبل بِناء الـ sim؟ | grep في `build_simulator_*` |
| **L6. C++ Simulator** | → consume | هَل الـ sim يَستَهلِكه (grep non-trivial — لا `stages[0]` يَتَجاهَل البَقيَّة)؟ | grep في C++ factory/tick |
| **L7. Output → operator** | ← output | هَل النَتيجَة تَعود لِلـ KPI/badge مَربوطَة بِمَصدَر حَقيقيّ (`data.meta.*`) لا ثابِت مُلفّق (Rule #36)؟ | grep في `useSimStore` KPIs + `RunResponse` |

#### الـ 8 فِئات فَحص إلزاميَّة لِكُلّ صَفحَة (تَصنيف الفَجَوات المُتَكَرِّرَة)

> مُستَنبَطَة مِن ~12 جَلسة فَحص (R7.53 → R7.59.5، 2026-05-30): كُلّ صَفحَة في Stage 2 أَعادَت اكتِشاف نَفس الـ 8 فِئات. الفَحص العَميق لا يَكتَفي بِـ «هَل الحَقل يَصِل؟» بَل يَفحَص الـ 8 صَراحَةً قَبل ادّعاء «الصَفحَة نَظيفَة».

| # | الفِئَة | الطَبَقَة | القاعِدَة | السَّابِقَة |
|---|---|---|---|---|
| 1 | Persistence-wire drift (حَقل في run-wire لا persist-wire → 422 صامِت مَبلوع كَـ offline) | L3b/L4 | #14/F10 | R7.58 |
| 2 | Partial runtime-reach (يَصِل لِغَرَض X لا Y — مَثَلاً altitude → target_pose لا atmosphere) | L5/L6 | #16/F12 | R7.55, R7.59 |
| 3 | Form completeness (N مِن M حَقل مَكشوف — air-launch 6/9) | L1 | #16 | R7.59.2 |
| 4 | Envelope UI clamp مَفقود → typed out-of-range → 422 صامِت | L1 | #32/#13 | R7.59.3 |
| 5 | Signed-draft store guard مَفقود (`update()` يُعَدِّل draft مُجَمَّد بِصَمت) | L2 | GAP F | R7.53 |
| 6 | لا مُؤَشِّر بَصَريّ لِلـ signed/frozen (input يَبدو حَيّاً لَكِنّه read-only) | L1 | #34 | R7.59.5 |
| 7 | a11y picker/label (radiogroup + `for`/`id` association) | L1 | WCAG | R7.54, R7.59.4 |
| 8 | Output مُلفّق / registry-copy drift (ثابِت يَتَنَكَّر كَقياس، أَو UI_RUNTIME_REACH line drift) | L7/سِجلّ | #36/#11 | R7.56 |

#### مَصفوفَة المَسارات (كُلّ صَفحَة تُفحَص × 3)

> الفَحص في مَسار واحِد يُخفي bugs المَسارات الأُخرى. الـ blank-draft يَكشِف الـ defaults الخاطِئَة، الـ clone يَكشِف divergence الـ L0، الـ signed يَكشِف الـ guard المَفقود.

| المَسار | المَعنى | الفَجوَة النَموذَجيَّة |
|---|---|---|
| **Blank draft** | تَأليف مِن الصِفر | default خاطِئ (`launch_pitch=90°` لِكُلّ العائِلات — R7 founding) |
| **Catalog clone** | استِنساخ مِن المَكتَبَة | L0 divergence (`cloneSource → stages_override=null`؛ baseline-parity 5 false-positives) |
| **Signed/frozen** | read-only بَعد التَوقيع | store guard مَفقود (GAP F، R7.53) + لا مُؤَشِّر بَصَريّ (R7.59.5) |

#### الفَجَوات المُكتَشَفَة الَّتي أَسَّسَت القاعِدَة (2026-05-23)

| الفَجوَة | الصَفحَة | الطَبَقَة المَكسورَة | الإصلاح |
|---|---|---|---|
| `frame.length_m/diameter_m` لا يَصِل لِلـ sim | 1.2 | طَبَقَة 2 (لا `geometry_override` في `RunRequest`) | أُضيف `geometry_override` عَبر 5 مَلَفّات |
| `massProperties` rocket-level (single-stage) لا يَصِل | 1.6 | طَبَقَة 2 | أُضيف `mass_override` |
| `payloadMassKg` في الـ badges فَقَط | 1.3 | طَبَقَة 2 | أُضيف `payload_mass_kg` على `RunRequest` |
| `launch_pitch_deg` = 90° لِكُلّ العائِلات | 1.0 | طَبَقَة 2 (لا يُرسَل) | أُضيف `_familyLaunchAngle()` |
| `runSim()` يَحذِف 3 حُقول جَديدَة مِن POST body | — | طَبَقَة 3 | أُضيفَت الحُقول لِلـ POST body |
| Single-stage solid propulsion لا يَصِل | 1.3 | طَبَقَة 2 (`composerStageToOverride` = null لِـ solid) | مُجَدوَل |
| Clone + edit stages → sim يَتَجاهَل | 1.3 | طَبَقَة 2 (`cloneSource` → `stages_override = null`) | مُجَدوَل |
| Per-stage `stage.length_m` لا يَصِل (multi-stage) | 1.2 | طَبَقَة 6 (C++ `L_ref` post-separation) | ✅ مُغلَق 2026-05-24 — Layers 1-6 wired (J-R7.31.8) |

#### Anti-patterns (مَحظورَة في الفَحص)

| ❌ خَطَأ | ✅ صَحيح |
|---|---|
| فَحص UI فَقَط (styling، a11y، naming) ثُمّ ادّعاء «نَظيفَة» | فَحص 8 طَبَقات أَوَّلاً، UI ثانياً |
| فَحص schema parity (TS ↔ Python) بِدون تَتَبُّع الـ runtime | schema parity + runtime consumption |
| ادّعاء «الحَقل wired» لِأَنَّه مَوجود في `RunRequest` | تَتَبُّع حَتّى `presets.py` يُطَبِّقه وَ C++ يَستَخدِمه |
| تَتَبُّع input فَقَط (L0→L6) ثُمّ ادّعاء «round-trip كامِل» | تَتَبُّع L7 أَيضاً: هَل النَتيجَة تَعود لِلمُشَغِّل صادِقَة (Rule #36)؟ |
| فَحص الـ run-wire (L3a) وَنِسيان الـ persist-wire (L3b) | فَحص الاثنَيْن — حَقل يَصِل لِلـ run وَيَرفُضه PATCH draft بِـ 422 (R7.58) |
| البَدء مِن L1 (Vue draft) وَتَجاهُل L0 (catalog) | فَحص مَنبَع الـ clone — blank-default يُطابِق clone-value (لا divergence) |
| ادّعاء «الصَفحَة فُحِصَت» بِفَحص الـ 8 طَبَقات في مَسار واحِد | كُلّ صَفحَة تُفحَص في 3 مَسارات: blank draft + catalog clone + signed/frozen |
| فَحص «هَل الحَقل يَصِل؟» فَقَط | فَحص الـ 8 فِئات المُتَكَرِّرَة صَراحَةً (drift/reach/clamp/guard/indicator/a11y/output) |
| فَحص reach مَع افتِراض أنّ L1 (التِقاط النَقرة) يَعمَل | إثبات أنّ المعالِج **يُنَفَّذ** فِعلياً (الفِئَة التاسِعَة أَدناه) قَبل تَتَبُّع reach |
| `structuredClone(<reactive>)` لِاستِنساخ draft | `deepClone(...)` مِن `@/lib/deepClone` (structuredClone يَرمي على الـ Proxy) |
| تَشخيص عَرَض UI بِفَرضِيَّة قَبل قِراءَة الـ console | افتَح browser console أوّلاً (console-first، Rule #15) |

#### تَحديث 2026-05-31 — L1 runtime (handler-execution proof) + `structuredClone` footgun + console-first

> أُضيفَت بَعد bug حَيّ: Page 3.1 mode-selector لَم يَستَجِب لِلنَقر. الـ 8-layer trace كانَ «أَخضَر» (الحُقول تَصِل، الـ schemas مُتَطابِقَة، C++ يَستَهلِك) لِأنَّه يَتَتَبَّع **وُصول البَيانات** وَيَفتَرِض ضِمنياً أنّ L1 (التِقاط النَقرة) يَعمَل. السَبَب الفِعليّ: `structuredClone(sensors.value)` يَرمي `DataCloneError` («could not be cloned») لِأنّ `sensors.value` هو Vue reactive **Proxy** (V8 يَرفُض استِنساخ الـ Proxy — مُؤَكَّد تَجريبياً: `structuredClone(new Proxy({},{}))` يَرمي). المعالِج يَنفَجِر قَبل أن يَصِل لِلـ store. اختبارات الصَفحَة كُلُّها نَصِّيَّة (لا mount) فَلَم تَلتَقِطه؛ وَالتَشخيص الأَوَّل (signed-guard) كانَ خَطَأً لِأنّ الـ console لَم يُقرَأ أوّلاً (كَسر Rule #15).

##### الفِئَة التاسِعَة (L1 — handler execution proof) — إلزاميَّة قَبل تَتَبُّع الـ reach

| الحالَة | السُلوك |
|---|---|
| قَبل تَتَبُّع أَيّ reach (input L1→L6 أَو output L7) | أَثبِت أوّلاً أنّ كُلّ معالِج (`@click`/`@input`/`@change`) **يُنَفَّذ دون استِثناء runtime**. الفَحص النَصِّيّ + `vue-tsc` لا يَريان أخطاء runtime (`structuredClone` على Proxy، `undefined` deref، خَطَأ `watchEffect`/`computed`) — هي أخطاء وَقت تَشغيل فَقَط |
| الإثبات | بِأَحَد: (أ) mount/smoke test، أَو (ب) تَشغيل الصَفحَة في المُتَصَفِّح + النَقر على كُلّ مُعَدِّل + **console خالٍ مِن الأخطاء** |
| تَشخيص أَيّ عَرَض UI («لا يَعمَل / لا أَستَطيع التَغيير») | **الخَطوَة 0: افتَح browser console** قَبل أَيّ فَرضِيَّة (console-first). تَخَطّيها = كَسر Rule #15 (تَشخيص قَبل دَليل) |

##### Anti-pattern قاتِل: `structuredClone(<reactive>)`

| ❌ خَطَأ | ✅ صَحيح |
|---|---|
| `structuredClone(store.draft.x)` / `structuredClone(sensors.value)` / `structuredClone(reactiveProxy)` | `deepClone(...)` مِن `@/lib/deepClone` (JSON round-trip، proxy-safe، lossless لِبيانات الـ draft النَقِيَّة) |

`structuredClone` يَرمي `DataCloneError` على أَيّ Vue reactive Proxy. **مَمنوع** في `web/src` كامِلاً — الـ CI gate `tools/check_no_structured_clone_on_reactive.py` يَفرِضه (الـ draft pure-data فَالـ JSON clone كافٍ وَ lossless). الـ founding instances (2026-05-31): `Page31Sensors.setMode` + `Page11MissionClass` (`stages.map(structuredClone)`) + `Page13Stages` (`structuredClone(stage.propulsion)`) — كُلُّها latent crash لَم تَلتَقِطها الـ source-text tests.

##### F33 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F33 | Static-test blind spot — مُكَوِّن Vue مُختَبَر نَصِّياً فَقَط (لا mount)، فَانهيار المعالِج وَقت التشغيل (`structuredClone` على Proxy، `undefined` deref، خَطَأ `watchEffect`/`computed`) غَير مُكتَشَف؛ الـ 8-layer trace يَظهَر «أَخضَر» لِأنَّه يَفحَص reach لا execution، وَالـ user هو أَوَّل مَن يُنَفِّذ المعالِج في مُتَصَفِّح | Rule #31 الفِئَة التاسِعَة (handler-execution proof: mount/smoke أَو browser + console خالٍ) + console-first في التَشخيص (Rule #15) + `tools/check_no_structured_clone_on_reactive.py` (يَمنَع `structuredClone` في web/src → `@/lib/deepClone`) + الإصلاح الجَذريّ المُؤَجَّل: تَثبيت `@vue/test-utils` + mount tests لِمَسارات النَقر الحَرِجَة |

#### تَحديث 2026-06-01 — الفِئَة العاشِرة (cross-page physical-quantity continuity) + Rule #41

> أُضيفَت بَعد فَجوَة زاوية الإطلاق ↔ الـ pitch program (F36): المُشغِّل يُحَدِّد زاوية الإطلاق في Stage 2.3 (تَصِل الحالة الابتدائية فَقَط)، ثُمّ الـ pitch program في Stage 3.3 يثبّت 45° ثابتة وَيَتَجاهَلها — قفزة في الاتجاه المأمور عِندَ التَسليم بَين المرحلتَيْن. الـ 9 فِئات السابِقَة كُلُّها **داخِل صَفحَة واحِدَة** (round-trip عَموديّ L0→L7)؛ هذه الفجوة **بَين صَفحَتَيْن**: كُلّ صَفحَة تَجتاز فَحصها المُنفَرِد، وَالتَسليم بَينَهما لا مالِك لَه. الفِئَة العاشِرة تَجعَل الفَحص **أُفُقِياً** (عابِراً-للصَفحات) بَعد العَموديّ.

##### الفِئَة العاشِرة (cross-page) — إلزاميَّة عِندَ فَحص صَفحَة تَلمِس كَمّيَّة فيزيائيَّة مُشتَرَكَة

| الحالَة | السُلوك |
|---|---|
| الصَفحَة تُحَدِّد أَو تُؤمِر كَمّيَّة فيزيائيَّة (attitude، mass، velocity، target pose، thrust، position) | اِسأَل: «هَل صَفحَة/مرحلة أُخرى تَلمِس نَفس الكَمّيَّة؟» — لا تَكتَفِ بِفَحص الـ round-trip العَموديّ لِهذه الصَفحَة |
| وُجِدَت صَفحَة أُخرى تَلمِس نَفس الكَمّيَّة | تَتَبَّع التَسليم establisher→commander: هَل قيمَة الـ establisher تَصِل الـ commander، أَم يَتَجاوَزها الـ commander بِثابِت؟ سَجِّل في `QUANTITY_HANDOFF.yaml` (Rule #41) |
| الـ commander يَتَجاوَز قيمَة المُشغِّل صامِتاً | فجوَة F36 — `status: discontinuous` + tracker، أَو أَصلِح التَسليم (continuous + evidence) |
| ادّعاء «الصَفحَة نَظيفَة» | لا يَكفي الـ 8 فِئات + الفِئَة التاسِعَة (handler) — يَجِب أيضاً فَحص الفِئَة العاشِرة (cross-page handoff) لِكُلّ كَمّيَّة فيزيائيَّة تَلمِسها الصَفحَة |

> **الفَرق عَن الفِئَة التاسِعَة**: التاسِعَة تُثبِت أنّ معالِج صَفحَة واحِدَة **يُنَفَّذ** (L1 runtime). العاشِرة تُثبِت أنّ كَمّيَّة فيزيائيَّة تَعبُر **بَين صَفحَتَيْن** بِتَسليم مُتَّصِل. الأُولى عَموديَّة (داخِل الصَفحَة)، الثانيَة أُفُقِيَّة (بَين الصَفحات). الفَحص الكامِل = 8 فِئات (round-trip) + التاسِعَة (execution) + العاشِرة (cross-page handoff).

#### Pattern Reference (لِلتَقليد) — Page 1.2 (Frame) كَ canonical exemplar

> أُضيفَت **2026-05-24** (J-R7.32.x) بَعد Rule #31 deep inspection على صَفحَة 1.2 الَّتي أَكَّدَت 6-layer wiring + كُلّ الـ CI gates خَضراء. الـ subagent الَّذي يَريد تَطبيق Rule #31 على صَفحَة جَديدَة يَستَنسِخ نَمَط Page 1.2 — كُلّ طَبَقَة لَها مَلَفّ + سَطر مَرجِعيّ مُحَدَّد أَدناه. هذه الصَفحَة وَحدها أَغلَقَت **14 session مُتَتالِيَة** بَين 2026-05-23 و 2026-05-24 (J-R7.31.3..14) — كُلّ session أَغلَقَت طَبَقَة واحِدَة أَو فَجوَة دَعم (a11y، signed-draft guard، cgAuthored، إلخ). الـ density هذه هي الحَدّ الأَعلى لِما يُمكِن أن تَكون عَلَيه صَفحَة wizard.

**الـ طَبَقات بِالـ anchors المَرجِعيَّة** (L1–L6 هُنا؛ L0 + L3b + L7 في supporting evidence أَدناه — أُضيفَت في تَوسيع 2026-05-30):

| الطَبَقَة | الـ Anchor | المَلاحَظات |
|---|---|---|
| 1. Vue component | `@/home/yoga/FULL/m13/web/src/views/stage1/Page12Frame.vue:34-44` | `watchEffect` يُفَعِّل الـ defaults، `<ModifiedBadge field-path="...">` على كُلّ input، `<PageDiffPanel page-prefix="frame">` لِلـ per-page diff، `aria-describedby` + `role="status"` + `aria-live="polite"` لِلـ a11y، live `wallVerdict` يَستَخدِم نَفس الـ formula الـ C++ |
| 2. Pinia store | `@/home/yoga/FULL/m13/web/src/stores/useVehicleStore.ts:60` (v3 storage key) + `useSimStore.ts:952-961` (POST body) | الـ `update()` يَفحَص `isSigned` كَ store-layer guard (J-R7.31.5)، الـ `wallThicknessMm` → `wall_thickness_mm` rename يَتِمّ في الـ POST body |
| 3. POST body | `@/home/yoga/FULL/m13/web/src/api/sim.ts:259` + `1364` | `GeometryOverrideRequest` interface + serialisation default `?? null` لِبِقاء bit-exact legacy |
| 4. Pydantic schema | `@/home/yoga/FULL/m13/py_glue/m13_py/server/schemas.py:1403-1427` | `GeometryOverride` بِـ `ge=0.1, le=50` لِكُلّ حَقل مَرفوع لِيُطابِق `PHYSICAL_ENVELOPE.yaml` (J-R7.31.11 Gap C closure) |
| 5. `presets.py` builder | `@/home/yoga/FULL/m13/py_glue/m13_py/server/presets.py:2582-2594` | `dataclasses.replace` يَستَبدِل `L_ref / D_body / S_ref / wall_thickness_m / body_diameter_m`. الـ order: `stages_override` ثُمّ `geometry_override` ثُمّ `mass_override` ثُمّ `payload_mass_kg` |
| 6. C++ Simulator | `@/home/yoga/FULL/m13/core_cpp/src/sim/simulator.cpp:549-552` (`AerodynamicsModel::set_reference_length`) + `presets.py:3092-3097` (`attach_structural_model_default`) | الـ `MassPropertiesModel` ctor يَستَدعي `assert_vehicle_stage_axial_length_m` (J-R7.31.10) كَ native-caller defense |

**الـ supporting evidence (يَجِب أن تَكون مَوجودَة في صَفحَة جَديدَة)**:

| النَوع | الـ Anchor | الغَرَض |
|---|---|---|
| Vue mount tests | `@/home/yoga/FULL/m13/web/src/views/stage1/__tests__/page12_a11y.spec.ts` + `page12_cg_authored_guard.spec.ts` + `page12_multistage_sync.spec.ts` (17 tests) | يُؤَكِّد a11y + signed-draft guard + bidirectional length sync |
| Store wireup test | `@/home/yoga/FULL/m13/web/src/stores/__tests__/geometry_override_wireup.spec.ts` (4 tests) | يَلتَقِط الـ POST body بِـ `vi.spyOn(api, 'post')` ويُؤَكِّد `wall_thickness_mm` rename + field names + null path |
| **L0** Composer parity test | `@/home/yoga/FULL/m13/web/src/composers/__tests__/specToDraft.wallThickness.spec.ts` (6 tests) | **هذا هو فَحص L0** (catalog clone → wizard draft wallThickness conversion، J-R7.31.3 Gap #1 regression) — يُؤَكِّد أنّ مَنبَع الـ clone لا يَنحَرِف عَن الـ blank-default |
| Wire-level pytest | `@/home/yoga/FULL/m13/py_glue/tests/test_run_endpoint_geometry_override.py` (12 tests) | FastAPI TestClient (لَيس mock) — boundary + below-min reject + over-max reject + bit-exact legacy path |
| **L3b** Persist-wire test | (يُضاف لِكُلّ صَفحَة تَكتُب draft persistence) — مِثال R7.58 `test_launch_mode_e2e.py` | PATCH draft بِـ الحَقل الجَديد لا يَرجِع 422 (`extra="forbid"` parity بَين run-wire وَ draft-wire) |
| **L7** Output provenance | (يُضاف لِكُلّ صَفحَة تَعرِض KPI مِن الـ run) — Rule #36 surface | KPI/badge مَربوط بِـ `data.meta.*` حَقيقيّ لا ثابِت مُلفّق؛ يُفحَص بِـ `check_output_provenance.py` |
| PHYSICAL_ENVELOPE entries | `@/home/yoga/FULL/m13/docs/system/PHYSICAL_ENVELOPE.yaml:75-279` | 4 entries (length / diameter / wall / per-stage length) مَع `enforced_in` × 3 layers + `consumer_in` × 3-6 layers + `cpp_assertion` pointer |
| UI_RUNTIME_REACH entries | `@/home/yoga/FULL/m13/docs/system/UI_RUNTIME_REACH.yaml:283-356` | 4 entries (نَفس الـ 4) بِـ `runtime_consumer` YAML literal block + `e2e_test` references + `status: wired` |

**الـ session-closure pattern** (يُتَبَع في Pull Requests):

كُلّ session تَلمِس Page 1.2 (أَو أَيّ صَفحَة wizard) تَتبَع نَفس الـ checklist:
1. حَدِّد الطَبَقَة المُتَأَثِّرَة (L0–L7) + الـ 3 مَسارات (blank / clone / signed).
2. لِكُلّ طَبَقَة، اقرَأ الـ anchor المَرجِعيّ أَعلاه ثُمّ كَيِّف الـ pattern.
3. افحَص الـ 8 فِئات المُتَكَرِّرَة صَراحَةً (drift L3b/L4 + reach L5/L6 + completeness + clamp + guard + indicator + a11y + output L7).
4. أَضِف entry في `PHYSICAL_ENVELOPE.yaml` لِأَيّ مُتَغَيِّر فيزيائيّ جَديد (Rule #32).
5. أَضِف entry في `UI_RUNTIME_REACH.yaml` لِأَيّ wire field جَديد (Rule #16).
6. أَضِف tests على 4 مُستَويات: L0 composer parity + Vue mount + L3b persist-wire + L7 output provenance + wire-level pytest.
7. شَغِّل CI gates: `check_runtime_reachability.py` + `check_physical_envelope.py` + `check_ts_python_schema_parity.py` + `check_output_provenance.py` (Rule #36) + vitest + pytest.
8. حَدِّث `PENDING_PLAN.md` بِـ closure row (Rule #11).

**Anti-pattern**: ادّعاء «صَفحَة جَديدَة وَصَلَت مُستَوى Page 1.2» بِلا تَكرار البِنيَة أَعلاه = blocker. الـ density (14 session لِصَفحَة واحِدَة) لَيست هَدَفاً لِكُلّ صَفحَة — هي الـ ceiling. الصَفحَة الجَديدَة تَختار أَيّ مِن المُكَوِّنات تُطَبِّقها حَسَب الـ DAL + المُخاطَرَة.
