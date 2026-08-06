> Rule #96 — Payload Delivery Completeness Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #96 — Payload Delivery Completeness Discipline

> أُسست في 2026-06-07 لحماية الحد بين الخادم والبوردة، وصُححت سلطتها في
> 2026-08-05 بعد فصل تصميم المحاكاة عن إصدار الطيران. السياق التاريخي محفوظ
> في Git و`docs/system/RULES_HISTORY.md`؛ العقد أدناه هو النص النشط الوحيد.

#### القاعدة في سطر واحد

> **«لا يكفي أن توجد قيمة في الخادم أو أن تُوقّع. كل حقل تدّعي حزمة إنتاجية
> أنه يصل إلى البوردة يجب أن يملك producer وwire bytes وverify-after-write
> وdecoder وsemantic validator وruntime consumer ودليل تأثير. قائمة Phase 0B
> الإنتاجية الحية مغلقة: firmware وFlightGncPackage الجزئية وCalibrationPackage.
> FlightExecution v2 وOperationalMission v1 أرشيفان محتويان خارج allow-list؛
> board-event وoperations replacement فئتان مستقبليتان لا تصبحان إنتاجيتين
> قبل اكتمال عقودهما. ما عدا ذلك design-only أو
> مرفوض، ولا يصبح حمولة طيران بالتحويل أو التوافق.»**

#### حدود السلطات

| الحزمة | المصدر والسلطة | المستهلك على البوردة |
|---|---|---|
| Firmware | build + FlightRelease | executable image |
| FlightGncPackage | GNC release authority؛ `partial` حالياً | compiler/wire/decoder موجودة؛ production transfer غير موصول |
| Board-event package [PENDING] | flight-software/hardware release authority | لا schema نشطة؛ FlightExecution v2 محتواة |
| OperationalMission replacement [PENDING] | ground station operations authority | v1 أرشيف فقط؛ لا transfer/parser/commit حالي |
| CalibrationPackage | calibration authority بمفتاح مستقل | sensor correction قبل estimator |

`VehicleDesignDraft` و`SimulationScenario` ونتائج plant truth ليست board
payloads. يجوز لحزمة GNC أن تحمل quantities مشتقة typed مع provenance، لكنها
لا تحمل draft خاماً. OperationalMission مستقلة ولا تختار binary أو backend.

#### الشروط الإلزامية

1. `docs/system/BOARD_PAYLOAD_INVENTORY.yaml::production_allow_list` هو القائمة
   المغلقة للفئات الحية؛ الصفوف `n_a` المحتواة ليست production authority.
2. `status: wired` يحتاج evidence حياً على الجهات الثلاث: server producer،
   transfer/verify، on-board parser+consumer. وجود serializer وحده `partial`.
3. كل payload يستخدم magic + schema version + size bound + digest/signature +
   key role؛ unknown schema/field/backend أو stale hash يفشل قبل side effect.
4. Firmware/GNC/active board-event package تُقبل كمجموعة FlightRelease متطابقة. غياب واحدة أو
   mismatch في hash/board profile/firmware compatibility يمنع upload/arming.
5. لا توجد OperationalMission A/B slots أو prepare/commit حالية. العقد البديل
   المستقبلي يجب أن يثبت الذرية وread-back وanti-rollback قبل إضافته للـallow-list.
6. Calibration بمفتاح ومسار مستقلين؛ لا يستطيع build key كتابة calibration
   ولا يستطيع calibration key تغيير firmware/GNC/event/operations.
7. كل accepted field له runtime consumer واختبار A→B→A أو rejection. accepted
   dead data محظورة وفق Rule #111.
8. claim متعدد الأشكال لا يصبح `wired` باختبار شكل واحد. لكل enum variant أو
   backend أو launch mode مطلوب producer→wire→decoder→consumer test مستقل؛
   الأشكال غير المؤهلة تُرفض وتُسمى، لا تُحسب نجاحاً.
9. HIL/physical status لا يُرقّى بلا artifact حقيقي. host replay ليس HIL.
10. عند استبدال payload أو loader، Rule #120 تفرض حذف القديم من source/build/
    tests/docs/debt، مع دليل بحث سلبي ورمز ثنائي عند مسار الطيران.

#### ما يعنيه وصول GNC

وصول GNC مطلوب: `FlightGncPackage` تُكتب في `FLIGHT_GNC_SEC`، تُقرأ وتُتحقق،
ثم تتحول إلى `FlightRuntimeConfig` وتدخل dispatch والجداول والمعدلات الفعلية.
لكن هذا لا يمنح `GncDesignDraft` أو SimulationScenario سلطة مباشرة؛ compiler
هو الحد الذي يسمح فقط بالحقول المؤهلة والمستهلكة.

#### ما يعنيه دخول المهمة من المحطة الأرضية

`OperationalMissionPackage` لا تصل حالياً؛ v1 محتواة والبديل pending. عند تنفيذ
البديل يجب أن يصل عبر قناة GCS مستقلة وفي وقت التشغيل. استقلاله هو المطلوب: تغيير target/site/window/event instance
لا يعيد بناء GNC أو firmware ولا يغير hashes الحزم المؤهلة. إذا احتاجت العملية
خوارزمية أو tuning مختلفاً، يلزم FlightGncPackage وإصدار جديدان؛ وإذا تغير
الأمر المتقطع أو ربطه العتادي يلزم active board-event package وإصدار جديدان
بعد تنفيذ ذلك العقد. FlightExecution v2 المحتواة لا تملأ هذا الدور.

#### أنماط ممنوعة

```text
server field -> signed JSON -> no board consumer
design scenario -> firmware build selector
new package -> retired aggregate -> retired loader
GNC package missing -> default controller
unknown backend -> passthrough
operational target change -> rebuild firmware
one tested variant -> whole family marked wired
host replay -> claim physical HIL
```

#### الإنفاذ

- السجل: `docs/system/BOARD_PAYLOAD_INVENTORY.yaml` schema v2.
- البوابة: `python3 tools/check_board_payload_inventory.py --check`.
- دليل البوابة: `tools/tests/test_check_board_payload_inventory.py`.
- عناوين الفلاش: linker scripts +
  `py_glue/tests/test_firmware_upload_board_layout.py`.
- النقل: `py_glue/m13_py/server/firmware_upload.py`؛ أثناء الانتقال ترفض
  JEXE v2 قبل أول write. لاحقاً تكون GNC وboard-event package
  all-or-nothing وFlightRelease-only.
- فك الحزم: `embedded/runtime/flight_package_wire_loader.cpp` و
  `flight_package_semantic_adapter.cpp`.
- الاستهلاك: `embedded/firmware/flight_bindings.cpp` و
  `embedded/runtime/flight_tasks.cpp`.
- العمليات الذرية: لا implementation نشطة؛ replacement contract واختباراته
  شرطان قبل أي إعادة لإضافة الفئة إلى production allow-list.
- التكافؤ السلوكي: Rule #101 و`PIPELINE_EQUIVALENCE_REGISTRY.yaml`.
- إزالة المسارات المتقاعدة: Rule #120 و
  `REPLACEMENT_CLOSURE_CONTRACTS.yaml`.

#### العلاقة بالقواعد الأخرى

| Rule | العلاقة |
|---|---|
| #13 | أي payload ناقص/فاسد/غير مدعوم يفشل بصوت عالٍ |
| #14/#64 | schema/key/value parity عبر Python/TS/C++ |
| #75 | pins بين السلطات المنفصلة تعاد مراجعتها عند الاستعمال |
| #87 | FlightRelease وسلامة السلسلة قبل upload/arming |
| #95 | الدليل الفيزيائي لا يُفبرك |
| #101 | نفس bytes المؤهلة تُشغّل في replay والboard |
| #111 | كل accepted field/variant له consumer وتأثير |
| #112 | raw design وplant truth لا تعبران إلى flight |
| #120 | الاستبدال يغلق بحذف المسار السابق، لا بإضافة موازية |

#### F96 وسؤال الفحص

| Fault | الوصف | الحارس |
|---|---|---|
| F96 | حزمة أو حقل موقع يظهر في الخادم لكنه لا يصل/لا يتحقق/لا يؤثر على البوردة، أو شكل واحد يُستخدم دليلاً على عائلة كاملة. | closed inventory + 3-side evidence + field/variant tests + package replay + fail-closed board loader |

**سؤال Rule #96:** لكل قيمة نقول إنها تطير، أين bytes نفسها؟ من وقعها؟ أين
verify-after-write؟ أين decoder والsemantic validation والـhot-path consumer؟
هل اختبار تغييرها يغير observable المقصود؟ وهل GNC تصل كحزمة GNC، والمهمة
التشغيلية تصل مستقلة من GCS، من دون أن يعيد أحدهما امتلاك الآخر؟
