> Rule #5 — Vertical Slice Discipline (Mission Journey)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #5 — Vertical Slice Discipline (Mission Journey)

> قَبل ادّعاء «complete»، يَجِب أن يَمُرّ ≥ 1 e2e test مِن أَوَّل click في UI إلى آخِر firmware byte، بِـ **non-default user choice**، بِدون أَيّ mock.

- Component tests + parity tests **لا تَستَبدِل** mission journey test
- الـ default value في caller = قَناع integration gap
- Vertical release (R7+) يَتَطَلَّب ≥ 1 journey بِـ rocket + algorithms + board مُحَدَّدَة

#### تَوسيع 2026-06-06 — «firmware byte» = الَّذي يَنفِذه الـ board، لا الَّذي يُنتِجه gcc (founding instance جَديد لِـ Rule #58)

> أُسِّسَ بَعد deep audit `BOARD_PAYLOAD_DELIVERY_PLAN.md §2.5` (سُؤال المُستَخدِم 2026-06-06: «افحَص السِلسِلَة كامِلَة مِن قِراءَة الحَسّاس إلى المَخارِج»). الـ audit كَشَفَ أنّ الـ Pixhawk-6X firmware (213,532 byte binary) يَجتاز **كُلّ** الـ rules حالياً: Rule #6 source-set discipline ✅، Rule #87 chain integrity ✅، Rule #67/68/92 catalog provenance ✅، Rule #76 board re-check ✅، Rule #14 schema parity ✅، الـ binary مُوَقَّع + مَختوم + مُحَصَّن. لَكِنّ `embedded/firmware/main.cpp:81-82` يَبني `FlightTaskBindings{}` فارِغَة ⇒ `register_flight_tasks` يَرفُض (Rule #13 fail-loud ✅) ⇒ الـ scheduler يَبدَأ بِصِفر tasks ⇒ الـ CPU يَدور في `for(;;) ++g_heartbeat` فَقَط. الـ founding statement كانَت تَقول «firmware byte» لَكِنّ التَفسير الضِمنيّ في كُلّ founding instances السابِقَة كانَ «الـ byte الَّذي يُنتِجه `arm-none-eabi-gcc`»، لَيس «الـ byte الَّذي يُنَفِّذه الـ CPU عَلى الـ board فَيَنتِج actuator command مَرئيّ». الـ النَتيجَة الكارِثيَّة: rule صَحيحَة structurally، scope blind spot في founding instances، **firmware حَيّ مَيِّت يَجتاز كُلّ الـ gates**.

#### الـ 3 شُروط الجَديدَة لِـ Rule #5 الـ canonical

| الحالة | السلوك |
|---|---|
| «firmware byte» في الـ founding statement | يَعني الآن صَراحَةً: **الـ byte الَّذي يُنَفِّذه الـ board's CPU وَ يُنتِج actuator command مَرئيّ على HIL bench** (أَو instrumented-host build بِالـ production wiring + MockServo recording). الـ byte الَّذي تُنتِجه `arm-none-eabi-gcc` + الـ chain integrity gate لا يَكفي. |
| Sim-only path (`wizard → /api/runs → C++ ClosedLoopRunner host build`) | لا يَكفي وَحده لِإغلاق Rule #5. هذا الـ path قَيِّم لِـ Rule #19 (industry baseline) + Rule #29 essential #7 (mission journey at sim level) لَكِنّه لا يَفحَص الـ wiring مِن HAL drivers → `FlightTaskBindings` → tick body → actuator sink. الـ founding instances السابِقَة كُلُّها هُنا — يَلزَم تَصعيد. |
| Vertical release (R7+) acceptance | يَتَطَلَّب الآن **5 شُروط** مَعاً لِـ «true e2e»: (أ) الـ wizard يَختار non-default rocket/algorithms/board، (ب) الـ binary يَمُرّ بِالـ chain integrity (Rule #87)، (ج) الـ binary يُحرَق على board حَقيقيّ أَو HIL bench (لَيس host process)، (د) الـ board يُنَفِّذ ≥ 1 control tick (لَيس `g_heartbeat` فَقَط)، (ه) `MockServo::recorded_commands().size() >= 1` على الـ HIL bench أَو نَظيره. |

#### الـ acceptance ladder (مُرَتَّبَة مِن الأَدنى إلى الأَعلى — كُلّ release يُحَدِّد الـ rung صَراحَةً)

| Rung | المُحتَوى | يُغلِق |
|---|---|---|
| **1 — Sim journey** | `wizard → POST /api/runs (TestClient) → C++ ClosedLoopRunner host build` | Rule #29 essential #7 فَقَط. **لا يُغلِق Rule #5**. |
| **2 — Instrumented-host journey** | نَفس الـ #1 + `arm-none-eabi-gcc cross-compile → host-side simulator that loads the production wiring (FlightTaskBindings populated عبر FlightGncPackage + active signed board-event package + OperationalMissionPackage، StubSpi feeding canned IMU samples، MockServo recording commands)` | الأَدنى الَّذي يُغلِق Rule #5 الجَديدَة بِدون HIL. أثناء احتواء FlightExecution v2 وغياب بديل board-event نشط لا يمكن ادعاء هذا الـrung. |
| **3 — HIL bench journey** | نَفس الـ #2 لَكِنّ الـ binary يُحرَق على board حَقيقيّ (Pixhawk-6X / MicoAir-H743 / badr3-h753) في bench رَفّ، الـ IMU حَقيقيّ، الـ servo حَقيقيّ، الـ telemetry حَقيقيّ. | Rule #5 الـ canonical. مَطلوب لِكُلّ release R8+ أَو certification submission. |
| **4 — Field flight journey** | بَنشن صاروخ. لا يُمكِن أَتمَتَتها — تُوَثَّق في `docs/system/FLIGHT_LOG.yaml` يَدوياً. | Rule #5 + DAL-A reviewer + range safety + insurance. |

كُلّ release closure note يَجِب أن يَحوي سَطر صَريح: «**Rule #5 ladder rung**: 1 / 2 / 3 / 4». الـ release الَّتي تَدَّعي rung ≥ 2 بِدون evidence فَنّيّ مَكتوب (test file path + سَطر assertion على recorded actuator command) = blocker.

#### Pattern Reference

| Rung | Path | Status |
|---|---|---|
| 1 (sim) | `web/tests/e2e/<rocket>.full.spec.ts` + `core_cpp/tests/test_closed_loop_runner_*` | ✅ canonical (مُستَخدَم اليَوم) |
| 2 (instrumented-host) | `embedded/runtime/tests/test_flight_package_boot_gate.cpp` + `embedded/runtime/tests/test_flight_preflight_init.cpp` + `embedded/firmware/tests/test_flight_bindings.cpp` | 🟡 متطلبات التمهيد والتوصيل مغطاة؛ لا يوجد بعد اختبار واحد لمسار sensor→control→recorded actuator كامل |
| 3 (HIL bench) | `docs/validation/` bench evidence | ⏳ لا يوجد اختبار HIL حيّ يغلق المسار الكامل بعد |
| 4 (field) | `docs/system/FLIGHT_LOG.yaml` entry | لا instance حَيّ بَعد |

#### Anti-pattern reference الحَيّ (الَّذي أَسَّسَ التَوسيع)

`@/home/yoga/FULL/m13/embedded/firmware/main.cpp:81-82` كانَ:

```cpp
jihad::runtime::FlightTaskBindings bindings{};
jihad::runtime::register_flight_tasks(*sched, std::move(bindings));
```

كُلّ rules السابِقَة خَضراء (الـ binary سَليم + الـ flash sealed + الـ chain integrity تَجتاز + الـ catalog verified)، لَكِنّ لا rule كانَ يَسأَل «هَل الـ scheduler يَسجِّل أَيّ task فِعلاً عَلى الـ board؟». الـ founding question مِن المُستَخدِم 2026-06-06 («افحَص السِلسِلَة كامِلَة مِن قِراءَة الحَسّاس إلى المَخارِج») كَشَفَ الـ pattern — الـ rule #58 cadence (deep audit بِسُؤال جَوهَريّ) عَمِلَ كَما هو مَطلوب، الـ rule #5 كانَت تَحتاج توسيع، لا rule جَديدَة.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع التَوسيع |
|---|---|
| **#29** Test Priority essential #7 (mission journey) | scope = sim-level (rung 1). Rule #5 الجَديدَة تَرفَع الـ bar إلى rung 2+ لِلـ release-gate. الاثنان مُكَمِّلان — essential #7 يَبقى blocker لِكُلّ PR، Rule #5 rung 2+ blocker لِلـ release tag. |
| **#87** Pipeline E2E Chain Integrity | scope = byte integrity (هَل الـ binary صَحيح cryptographically؟). Rule #5 الجَديدَة scope = byte execution (هَل الـ binary يَعمَل وَظيفياً؟). الاثنان مُكَمِّلان — chain integrity passing + binary executing = certifiable journey. الـ Rule #87 وَحدها كَشَفَت الـ founding catastrophic: قَبل Rule #5 expansion، كانَ مُمكِن flash heartbeat-only binary مَع chain integrity green. |
| **#16** Runtime Reach + **#10** Consumer Reach | كِلاهُما scope = wizard side. Rule #5 الجَديدَة تُكَمِّل بِفَرض أنّ الـ runtime consumer لَيس فَقَط مَوجود في الكود، بَل **يُنَفَّذ على الـ board**. |
| **#58** Rule-system Self-Audit | هذا التَوسيع instance لِـ Rule #58 لِـ نَمَط جَديد: **scope blind spot في rule قائِمَة، لا في rule مَفقودَة**. الـ founding cycle الأَصليّ يَكشِف فِئات جَديدَة. هذا الـ cycle يَكشِف أنّ founding instances نَفسها قَد تَترُك scope blind spot في rule صَحيحَة structurally. |
| **BOARD_PAYLOAD_DELIVERY_PLAN.md** | Phase 0 (Runtime Wiring، ~21h، 4 sessions C1-C4) يُغلِق الـ wiring الَّذي يَحتاجه rung 2. Phase 3g (HIL proof، ~16h) يُغلِق rung 3. الـ plan هو الـ structured implementation الَّذي يُحَوِّل rung 1 → rung 3. |

#### الـ Migration debt

كُلّ release حالياً (R7.x) ادَّعى «journey complete» على rung 1 ضِمنياً. لا يُعتَبَر retroactive failure — لَكِنّ كُلّ release **جَديد** (R7.36+) بِدون closure note يُحَدِّد الـ rung = blocker. المُؤَجَّل لِـ R8 (الـ vertical release الَّذي يَطير فِعلاً): rung 3 إلزاميّ. مُسَجَّل في `MOCK_DEBT.yaml::rule5-ladder-rung-backfill-pending` مَع `remove_by_session: J-FLIGHT-WIRE.0a` (لأنّ rung 2 = الأَوَّل القابِل لِلتَطبيق فَوراً).

#### تَوسيع 2026-06-11 — حَتّى rung 1 (sim) يَفشَل لَو الـ acceptance بُنيَوِيّ لا سُلوكِيّ (founding instance: Qabthah1 EKF15 divergence)

> أُسِّسَ بَعد سُؤال المُستَخدِم 2026-06-11 («لِماذا ظَهَر هذا الخَطَأ مَع أنّنا خَطَّطنا جَيِّداً وَلَدَينا قَواعِد كَثيرَة؟») عَقِبَ تَشخيص تَباعُد مُرَشِّح `ekf15` (إلى ~1e13 m midcourse) عِندَ تَشغيل كتلوج Qabthah1 الحَيّ بِحَسّاسات `library` واقِعِيَّة. الـ pattern: **كُلّ الـ rules كانَت خَضراء وَالـ feature بُنِيَت بِتَخطيط، لَكِنّ الثَغرَة عاشَت في اللُّحام بَينَ مُكَوِّنات نُجِّحَت مُنفَرِدَة.**

الـ السَبَب الجَوهَريّ لِإفلات الثَغرَة (لَيس ضَعف تَخطيط — بَل الـ gates تَحمي الشَيء الخَطَأ):

| العامِل | الشَرح |
|---|---|
| **default-as-safe-fallback يُخفي التَوصيل المَفقود** | نَمَط `None ⇒ bit-exact legacy` (Rule #20) في كُلّ طَبَقَة توصيل يَجعَل الحَقل غَير المُوَصَّل **يَسقُط بِصَمت إلى قيمَة تَبدو آمِنَة** (مَلاحَة قَريبَة مِن الحَقيقَة). الـ rule يَضمَن «لا تَراجُع» لا «المَسار الواقِعِيّ الجَديد يَعمَل». هذا تَطبيق مُباشِر لِـ Rule #5: «الـ default value في caller = قِناع integration gap». |
| **الاختِبار أكَّد وُجود التَوصيل لا النَتيجَة الفيزيائِيَّة** | الاختِبارات فَحَصَت *«هَل مُرِّرَت الحَسّاسات إلى طَلَب التَشغيل؟»* (بُنيَوِيّ) وَلَم تَفحَص قَطّ *«هَل ekf15 + library لا يَتَباعَد وَيُصيب الهَدَف؟»* (سُلوكِيّ). الـ acceptance شَكلِيّ لا نَتيجِيّ. |
| **بِناء طَبَقات بِلا مالِك لِلسِلسِلَة كامِلَة** | `J-R7.9.1` (resolver) + `J-R7.62` (Q/R عامّ) + `J-R7.SENSOR-PHASE-BARO` (baro فَقَط). كُلّ شَريحَة وَصَّلَت قِطعَتَها — لَكِنّ GPS وَ IMU **لَم يَحصُلا عَلى شَقيق `_apply_baro_chip_sigma`**. عَطَب حُدود التَكامُل الكلاسيكيّ. |
| **كُلّ مُكَوِّن نُجِّحَ مُنفَرِداً بِمَلاحَة مِثالِيَّة** | الكتلوج/الواجِهَة/الـ preset جُرِّبَت مَع `ideal`/`truth` (تُصيب). الـ تَباعُد لا يَظهَر إلّا عِندَ **التَقاطُع**: `library` + `ekf15` + انقِطاع GPS في boost + المَسار. **التَركيب لَم يُختَبَر، فَقَط القِطَع.** |
| **مَتانَة EKF الكَثيرَة = ثِقَة زائِفَة** | Joseph form + LDLT + r_floor + self-heal عَلى NaN/Inf تَحرُس ضِدّ نَمَط فَشَل خَطَأ (NaN/PSD) لا ضِدّ **انغِلاق بَوّابَة الابتِكار** (قيمَة مُنتَهِيَة لَكِن مُتَباعِدَة). |
| **الخُطَّة وَصَفَت النِيَّة نَثراً لا عَقداً تَنفيذِيّاً** | المُؤَلِّف كَتَبَ «realistic IMU+baro+GPS» لَكِنّ `realistic` لَيسَت `SensorMode` صالِحَة. **التَخطيط لَيسَ عَقداً** ما لَم يَتَحَوَّل إلى تَأكيد آلِيّ. |

الـ القاعِدَة العَمَلِيَّة (تُضاف لِـ Rule #5 rung 1):

> **rung 1 (sim journey) لا يُغلَق بِتَأكيد بُنيَوِيّ (الحَقل مُمَرَّر) — بَل بِتَأكيد سُلوكِيّ على النَتيجَة الفيزيائِيَّة:** الهَدَف أُصيبَ ضِمنَ `acceptance.miss_m` **وَ** خَطَأ المَلاحَة مَحدود (لا تَباعُد) عَبرَ التَتَبُّع، بِأكثَر مِن مُكَوِّن واقِعِيّ مُفَعَّل مَعاً (مَثَلاً `library` sensors + `ekf15`، لا `ideal`). أَيّ feature واقِعِيّ يُدَّعى «يَعمَل» وَهو مُختَبَر فَقَط بِالـ default الآمِن (`ideal`/`truth`/`None`) = integration gap مَقنَّع. الإثبات يَكون بِاختِبار فَرقِيّ (Rule #99): اقلِب مُتَغَيِّراً واحِداً وَأَكِّد تَغَيُّر النَتيجَة كَما هو مُتَوَقَّع.

الـ تَفاصيل التِقنِيَّة الكامِلَة (الأَدِلَّة، السَبَب الجَذرِيّ، الإصلاح المُقتَرَح بِمَرحَلَتَيه) في `important plane/ROCKET_CATALOG_AUTHORING_PLAYBOOK.md §4` + `QABTHAH1_CATALOG_RUNTIME_CASE_STUDY.md`.

الـ العَلاقَة بِالـ rules: هذا instance لِـ **Rule #58** (scope blind spot في rule قائِمَة لا مَفقودَة — نَفس نَمَط تَوسيع 2026-06-06 لَكِن على مُستَوى الـ sim لا الـ firmware)، وَيُعَمِّق **Rule #99** (الاختِبار الفَرقِيّ هو ما عَزَلَ تَأثير الحَسّاس وَالتَباعُد)، وَيُكَمِّل **Rule #16** (Runtime Reach: لا يَكفي أنّ الحَقل يَصِل الـ runtime — يَجِب أن يُنتِج النَتيجَة الفيزيائِيَّة الصَحيحَة).

### تعديل سلطوي 2026-08-05 — ثلاث شرائح مستقلة واحتواء v2

ينسخ هذا التعديل كل عبارة أقدم تجعل `VehicleDraft` أو Stage-2 Mission جزءاً
من payload الطيران، وينسخ كذلك أي عبارة تجعل `FlightExecutionPackage v2`
سلطة إصدار نشطة. الإغلاق الرأسي هو: (1) Design slice تنتهي
بـDesignEvidenceManifest أرضي، (2) Release slice تبقي FlightGncPackage نشطة
وتتطلب مستقبلاً active signed board-event package مشتقة من FlightEventPlan
وربط العتاد؛ البديل غير منفذ حالياً ولذلك لا إغلاق release/rung 2 أو 3،
(3) Operations slice تنشئ OperationalMission مستقلة في GCS ثم
prepare→verify→atomic-commit→FlightReceipt قبل T-0. سجلات v2 متاحة للقراءة
والتحقق والنقض فقط، ولا يجوز لاختبار containment أن يُحسب كتشغيل للحزمة.
البوابة البنيوية: `tools/check_design_artifact_board_leak.py`، ويثبت احتواء
v2 اختبار `py_glue/tests/test_flight_execution_v2_containment.py`.
