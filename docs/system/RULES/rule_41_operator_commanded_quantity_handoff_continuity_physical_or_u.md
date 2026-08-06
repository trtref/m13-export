> Rule #41 — Operator-Commanded Quantity Handoff Continuity (Physical OR UX-State)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #41 — Operator-Commanded Quantity Handoff Continuity (Physical OR UX-State)

> أُسِّسَت **2026-06-01** بِطَلَب صَريح مِن المُستَخدِم بَعد فَحص عَميق كَشَفَ أنّ زاوية الإطلاق (Stage 2.3) وَالـ pitch program (Stage 3.3) **مُنفَصِلان**: الـ `PitchProgramGuidance` يثبّت 45° ثابتة (ctor افتراضيّ في `gnc_factories.build_guidance_backend`) وَيتَجاهَل `launch_pitch_deg` تماماً — فَبمُجَرَّد دُخول طور `Launch(3)/PoweredAscent(4)` يَقفِز الاتجاه المأمور مِن زاوية الإطلاق إلى 45°. كُلّ جانِب «مَوصول» مُنفَرِداً (Rule #16: زاوية الإطلاق **لها** مُستهلِك — الحالة الابتدائية) وَيَجتاز فَحص صَفحَته المُنفَرِد (Rule #31)، لَكِنّ **التَسليم** بَينَهما لا يَملِكه أحد.
>
> **مُوَسَّعَة 2026-06-04 (J-STAGE3-CONSISTENCY.RULE41-EXT)** بَعد فَحص `/stage/gnc` كَشَفَ نَفس النَمَط على **UX-state** لا فيزياء: G7 (Page 3.1 perPhase matrix يَصير inert حين Page 3.2 backend = truth/noisy)، G8 (Page 3.7 readiness checklist تَعتَبِر draft `ready` بَينَما seeker/autothrottle غَير مُكتَمِلَة)، G9 (Cruise altitude knob على رُكوب لا يَستَطيع cruise — physical-architecture coupling). الـ pattern مُشتَرَك بِالكامِل (operator يَضبُط X على صَفحَة N، اختيار incompatible على صَفحَة M يَجعَل X صامِتاً inert)، فَالـ rule تَتَّسِع لِتُغَطّي «أَيّ كَمّيَّة يُحَدِّدها المُشغِّل» — فيزيائيَّة أَو UX-state. الـ scope الحالي يَستَخدِم `kind:` enum (3 قِيَم) لِلتَمييز بَدَل بُمب رَقم rule جَديد (Rule #24 open-closed).
>
> القَواعِد السابِقَة تَحرُس وحدات قِياس مُنفَصِلَة: #16 حقل→مُستهلِك (حقل واحد)، #31 صَفحَة→8 طبقات (صَفحَة واحِدَة)، #37 اشتقاق-لا-تثبيت (literal واحد)، #18 توافُق vehicle↔controller (اختيار). **لا قاعِدَة تَفحَص تماسُك كَمّيَّة مُشتَرَكَة (فيزيائيَّة أَو UX-state) بَين ميزتَيْن مُتَّصِلَتَيْن** — الفجوة خاصِّيَّة ناشِئَة (emergent) مِن تفاعُل ميزتَيْن كلٌّ مِنهما صحيح منفرداً.

#### القاعِدَة في سَطر واحِد

> **«كُلّ كَمّيَّة عاملِيَّة (فيزيائيَّة أَو UX-state) تُحَدِّدها ميزة/مرحلة (establisher — تَضبِط قيمتها) ثُمّ تُؤمَر بِها أَو تُستَهلَك في ميزة/مرحلة أُخرى مُتَّصِلَة (commander — تُعيد تأكيد أَو تَستَهلِك نَفس الكَمّيَّة) يَجِب أن يَكون التَسليم بَينَهما **مُتَّصِلاً وَمَملوكاً**: لا قفزة صامِتَة، وَلا تَجاوُز ثابِت لِقيمَة حَدَّدها المُشغِّل، وَلا «inertness صامِت» في الاتِّجاه الآخَر. كُلّ تَسليم مُسَجَّل في `docs/system/QUANTITY_HANDOFF.yaml` بِأَحَد الـ 3 `kind:` (`physical_quantity` | `ux_state_handoff` | `physical_architecture_coupling`) كَـ `continuous` (مَع `handoff_evidence`) أَو `discontinuous` (مَع `tracker` في `MOCK_DEBT.yaml` + `remove_by_session`). discontinuity صامِتَة بِلا entry = blocker.»**

#### الـ 3 `kind:` enum (Rule #24 open-closed extension)

| `kind:` | المَعنى | المِثال المُؤَسِّس | الـ founding session |
|---|---|---|---|
| `physical_quantity` | كَمّيَّة فيزيائيَّة (attitude/mass/velocity/target/position/thrust) تُحَدَّد في ميزة وَتُؤمَر في أُخرى | launch_pitch_deg (Stage 2.3) → PitchProgramGuidance (Stage 3.3) | J-R7.RULE41.1 (2026-06-01) — F36 founding |
| `ux_state_handoff` | UX-state (operator decision على صَفحَة) يَجعَل feature على صَفحَة أُخرى inert | perPhase sensor matrix (Page 3.1) → nav backend = truth/noisy (Page 3.2) → matrix inert | J-STAGE3-CONSISTENCY.G7 (2026-06-04) |
| `physical_architecture_coupling` | الـ commander يَتَطَلَّب architecture قَرار سابِق (propulsion / controller / actuator) — لَو الـ architecture غَير مُتَوافِق، الـ commanded quantity يَدخُل no-op | Cruise altitude (Page 3.3) → propulsion.kind (Stage 1.3) — rocket لا يَستَطيع hold cruise altitude | J-STAGE3-CONSISTENCY.G9 (2026-06-04) |

الـ schema الـ default = `physical_quantity` (backward-compatible لِكُلّ entry قَبل 2026-06-04). الـ `kind:` field يُسَجَّل صَراحَةً في كُلّ entry جَديد بَعد الـ founding session.

#### السُؤال الحاسِم (الـ discriminator)

> «هَل ميزتان مُختَلِفتان (غالباً في مرحلتَيْن مُختَلِفتَيْن) تَلمِسان نَفس الكَمّيَّة — فيزيائيَّة (attitude/mass/velocity/target/position/thrust) أَو UX-state (operator decision يَجعَل feature أُخرى inert) أَو architecture coupling (propulsion/controller/actuator choice يُلغي معنى commanded value)؟ → نَعَم: التَسليم بَينَهما يَجِب أن يَكون مُسَجَّلاً + مَملوكاً + مُتَّصِلاً (أَو discontinuity مُعلَنَة بِـ tracker).»

#### الـ 4 شُروط الإلزاميَّة

| الحالة | السلوك |
|---|---|
| كَمّيَّة فيزيائيَّة تُحَدَّد في ميزة A وَتُؤمَر/تُستَهلَك في ميزة B مُتَّصِلَة | entry إلزاميّ في `QUANTITY_HANDOFF.yaml` (establisher + commander + status) |
| الـ commander يَتَجاوَز قيمَة حَدَّدها المُشغِّل بِثابِت مُثَبَّت | `status: discontinuous` صَريح + `tracker` (MOCK_DEBT) + `remove_by_session` — **مَمنوع** التَجاوُز الصامِت |
| تَسليم مُعلَن `continuous` | `handoff_evidence` إلزاميّ (test أَو code-link يُثبِت أنّ قيمَة A تَتَدَفَّق فِعلاً إلى B) |
| ادّعاء «الميزة B مُكتَمِلَة» وَهي تُؤمِر كَمّيَّة تُحَدِّدها A | الـ closure note يُؤَكِّد فَحص التَسليم: «A→B مُتَّصِل (evidence) أَو discontinuous (tracker)» — لا يَكفي أنّ B «مَوصولَة» مُنفَرِدَة |

#### أَنماط مَحظورَة ✗ / مَسموحَة ✓

```text
✗ المُشغِّل يُدخِل launch_pitch_deg (يَصِل الحالة الابتدائية فقط)، ثُمّ
  PitchProgramGuidance() يثبّت 45° → قفزة صامِتَة عِندَ طور الـ boost.

✓ continuous: PitchProgramGuidance(target_pitch_deg = launch_pitch_deg)
  فيبدأ الـ boost مِن زاوية الإطلاق (تَسليم مُتَّصِل) + handoff_evidence (test).

✓ discontinuous مُعلَنَة: status=discontinuous + tracker=<MOCK_DEBT id> +
  remove_by_session — الفجوة مَملوكَة، لا صامِتَة.
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| commander يَستَخدِم ctor افتراضيّ ثابِت لِكَمّيَّة يُحَدِّدها establisher | تَمرير قيمَة الـ establisher (أَو اشتقاق يَبدأ مِنها — Rule #37) | تَجاوُز صامِت لِقيمَة المُشغِّل = discontinuity |
| «B مَوصولَة» لِأنّها تَجتاز فَحص صَفحَتها (Rule #31) | فَحص التَسليم A→B عابِر-الصَفحتَيْن (Rule #31 category 10) | الفجوة بَين الصَفحَتَيْن، لا داخِل أيّ صَفحَة |
| الـ establisher «يَصِل مُستهلِكاً» (Rule #16 يَمُرّ) | يَصِل المُستهلِك الَّذي **قَصَده** المُشغِّل عَبر كُلّ الميزات الَّتي تَلمِس الكَمّيَّة | reach جُزئيّ: يَصِل لِغَرَض X لا Y (نَفس عَمى F12) |
| discontinuity بِدون entry | `QUANTITY_HANDOFF.yaml` + `MOCK_DEBT` tracker | discontinuity صامِتَة = F36 |

#### Pattern Reference

- **Anti-pattern الحَيّ المُؤَسِّس (F36, kind: physical_quantity)**: establisher `@/home/yoga/FULL/m13/py_glue/m13_py/server/app.py:225` (`_quat_from_launch_angles`) + commander `@/home/yoga/FULL/m13/core_cpp/src/gnc/guidance.cpp:172` (`PitchProgramGuidance`، 45° ثابتة) + الـ glue `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_factories.py:788` (`PitchProgramGuidance()` بِلا وسيط). مُسَجَّل في `QUANTITY_HANDOFF.yaml::launch-attitude-to-boost-guidance` (status=discontinuous) + `MOCK_DEBT.yaml::quantity-handoff-launch-pitch-to-pitch-program`.
- **UX-state handoff pattern (kind: ux_state_handoff)**: Page 3.1 perPhase matrix يَصير inert لَمّا Page 3.2 nav backend = truth/noisy (لِأنّ الـ truth/noisy nav backends لا تَدمج measurements — فَيَكون أيّ disabling لِخَلية GPS/baro/mag لا أَثَر لَه). الـ founding session = J-STAGE3-CONSISTENCY.G7. مُسَجَّل في `QUANTITY_HANDOFF.yaml::sensor-phase-gate-to-navigation-backend`.
- **UX-state handoff pattern — sibling instance (D1 "Schrödinger backend"، 2026-06-05)**: Page 3.1 "Quick stress sweep" sliders (imu/gps/baro/mag) silently inert بِشَكل مُختَلِف حَسَب Page 3.2 nav backend — `noisy` يَستَهلِك imu/gps/mag (baro inert)، الـ EKF family يَستَهلِك baro (imu/gps/mag inert)، `truth` يَستَهلِك لا شَيء. نَفس Rule #41 RULE41-EXT pattern كَ G7 لَكِنّ على 4×6 matrix بَدَل 2×2 — الـ shared composable `useNoiseMultiplierInert()` + الـ server `collect_multiplier_inert_warnings()` يُحَصِّنانه. الـ founding session = J-R7.D1-NOISE-MULT. مُسَجَّل في `QUANTITY_HANDOFF.yaml::sensor-noise-multipliers-to-navigation-backend`. **الـ subagent القادِم الَّذي يَكتَشِف pattern مُماثِل (UI element silently inert under another page's choice) يَجِب أن يَستَخدِم نَفس الـ 6-طَبَقات (backend collector + composable + slider tag + summary block + Page mirror + registry entry) — لا rule جَديد لاينمنح الـ existing `ux_state_handoff` kind**.
- **physical_architecture_coupling pattern**: cruise altitude knob (Page 3.3 `cruiseAltitudeM`) يَصير inert لَمّا propulsion (Stage 1.3) ≠ air-breathing (rocket لا throttle لِيَحفَظ cruise altitude → الـ CruiseGuidance يَتَراجَع إلى captured-handoff altitude). الـ founding session = J-STAGE3-CONSISTENCY.G9. مُسَجَّل في `QUANTITY_HANDOFF.yaml::cruise-altitude-to-propulsion-kind`.
- **النَمَط المَرجِعيّ السابِق**: Rule #18 (derive stability from geometry) + Rule #16 `UI_RUNTIME_REACH.yaml` — نَفس فِكرَة الـ registry + gate.

#### Scope

تَنطَبِق على كُلّ كَمّيَّة عاملِيَّة تَعبُر حُدود الميزات/المراحل:
- **physical_quantity**: attitude (launch ↔ guidance)، mass (Stage 1.6 ↔ sim)، velocity/speed، target pose (Stage 2 ↔ guidance)، thrust/burn، position
- **ux_state_handoff**: operator decision على صَفحَة يُغَيِّر دلالة feature على صَفحَة أُخرى (sensor matrix ↔ nav backend، seeker enabled ↔ seeker.config، autothrottle enabled ↔ targetMach)
- **physical_architecture_coupling**: architecture قَرار (propulsion / controller / actuator) يُلغي معنى commanded value (cruise altitude لِـ rocket-propelled، RCS guidance لِـ allocator بِلا rcs، LQR لِـ stable rocket)

لا تَنطَبِق على: DAL D (UI/theming) في حال لَم تَعبُر الكَمّيَّة حُدود ميزات (تَفاعُل داخِل صَفحَة واحِدَة فَقَط)، الكَمّيَّات الَّتي تَلمِسها ميزة واحِدَة (لا تَسليم)، test fixtures.

#### Enforcement

- **CI gate** `tools/check_quantity_handoff.py` (J-R7.RULE41.1، مُوَسَّعَة J-STAGE3-CONSISTENCY.RULE41-EXT 2026-06-04) — يَقرَأ `QUANTITY_HANDOFF.yaml`، يَفحَص: (1) schema، (2) anti-drift (establisher/commander `file::symbol` مَوجودَة عَبر grep)، (3) `discontinuous` ⇒ tracker + remove_by_session، (4) `continuous` ⇒ handoff_evidence، (5) **`kind:` field** — إذا حاضِر يَجِب أن يَكون أحد {`physical_quantity` | `ux_state_handoff` | `physical_architecture_coupling`}؛ غياب الـ `kind:` يُعامَل كـ `physical_quantity` (backward-compatible لِكُلّ entries pre-RULE41-EXT). blocking افتراضياً (`--report` advisory).
- **Registry** `docs/system/QUANTITY_HANDOFF.yaml` — founding entries: `launch-attitude-to-boost-guidance` (continuous بَعد J-R7.RULE41.2)، `lambert-engagement-solve-to-run-launch-elevation`، `mass-override-page-16-to-multistage-runtime`، `mach-altitude-to-scheduler`، `vehicle-family-to-launch-pitch-default`. الـ J-STAGE3-CONSISTENCY campaign يُضيف 3 جَديدَة كَ `kind: ux_state_handoff` + `kind: physical_architecture_coupling`.
- **الـ history**: J-R7.RULE41.2 رَبَطَ `launch_pitch_deg` بِالـ pitch program (continuous + evidence). J-STAGE3-CONSISTENCY.RULE41-EXT (2026-06-04) وَسَّعَ الـ rule بِـ 3 `kind:` enum، sourceful لِـ G7/G8/G9 sessions.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العَلاقَة بِـ #41 |
|---|---|
| **#16** Runtime Reach | #16 يَفحَص حقل→مُستهلِك (يَصِل ≥1)؛ #41 يَفحَص أنّ الكَمّيَّة تَصِل المُستهلِك المَقصود عَبر **كُلّ** الميزات الَّتي تَلمِسها (يَسُدّ عَمى reach الجُزئيّ) |
| **#31** Deep Inspection | #31 وحدته صَفحَة واحِدَة؛ #41 + category 10 الجَديدَة تُغَطّيان التَسليم عابِر-الصَفحات |
| **#37** Input-Derived Physics | الإصلاح الكامِل لِـ #41 غالباً = اشتقاق (#37): الـ commander يَشتَقّ مِن قيمَة الـ establisher |
| **#18** Physics-Architecture | #18 توافُق الاختيار؛ #41 تَسليم القيمَة بَعد الاختيار |
| **#36** Output Provenance | #36 مرآة المُخرَجات؛ #41 يَحرُس تَدفُّق كَمّيَّة بَين ميزتَيْن داخِليّاً |

#### F36 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F36 | Physical-quantity handoff discontinuity (كَمّيَّة فيزيائيَّة يُحَدِّدها establisher — زاوية الإطلاق — ثُمّ يَتَجاوَزها commander — الـ pitch program — بِثابِت مُثَبَّت صامِت، فَيَقفِز الاتجاه المأمور عِندَ التَسليم بَين المرحلتَيْن؛ كُلّ جانِب يَجتاز Rule #16 reach + Rule #31 single-page بِمُفرَده لِأنّ الفجوة خاصِّيَّة ناشِئَة بَين الميزتَيْن لا داخِل أيّ واحِدَة — F36 هو عَمى «التَسليم غَير المَملوك») | Rule #41 `docs/system/QUANTITY_HANDOFF.yaml` (registry establisher↔commander) + `tools/check_quantity_handoff.py` (schema + anti-drift + discontinuous⇒tracker + continuous⇒evidence) + `MOCK_DEBT.yaml::quantity_handoff_discontinuity` + Rule #31 category 10 (cross-page physical-quantity continuity inspection) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-41` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
