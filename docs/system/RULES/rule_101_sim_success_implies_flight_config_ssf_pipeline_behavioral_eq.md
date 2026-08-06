> Rule #101 — Qualified-Package Execution Equivalence (Package Replay ↔ Board)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #101 — Qualified-Package Execution Equivalence

> أُسست في 2026-06-08 لحماية التطابق السلوكي بين ما يُؤهَّل أرضياً وما
> تنفذه البوردة، ثم صُححت سلطتها في 2026-08-04 بعد فصل تصميم المحاكاة عن
> إصدار الطيران. سياق التأسيس التاريخي محفوظ في
> `docs/system/RULES_HISTORY.md#rule-101`؛ العقد أدناه هو النص النشط الوحيد.

#### القاعدة في سطر واحد

> **«الوحدة التي يجب أن تتطابق هي البايتات الموقعة نفسها من
> `FlightGncPackage` وactive board-event package: تُشغَّل في package replay ثم
> production host replay ثم ARM/HIL بعد اكتمال النقل، وبنفس trace الحساسات يجب أن تتوافق
> انتقالات الحالة والأوامر والـacks ومخرجات المشغلات ضمن tolerance معلن.
> `RunRequest` و`SimulationScenario` أدلة تصميم أرضية وليسا payload طيران،
> وOperationalMission البديلة عقد عمليات مستقل pending؛ v1 لا تعبر اللوحة.»**

#### حدود السلطة

| المجال | ما يملكه | ما لا يجوز أن يملكه |
|---|---|---|
| Design / Simulation | VehicleDesignDraft، SimulationScenario، GncDesignDraft، trajectories وKPIs | site/target/window الفعلية أو payload بوردة خام |
| Flight qualification | FlightGncPackage + active board-event package الموقعتان والمقيدتان بالعتاد والـfirmware | FlightExecution v2 المحتواة، أو RunRequest passthrough، أو Mission/Params/Catalog/Chain متقاعدة |
| Operations / GCS [PENDING] | replacement OperationalMission: الموقع والهدف والنافذة ومثيل الحدث | v1 محتواة ولا يوجد transfer/consumer حالي |
| Board | فك الحزم والتحقق منها واستهلاكها في الحلقة الفعلية | simulation truth/oracle أو fallback إلى backend آخر |

#### الشروط الإلزامية

1. compiler أرضي يقرأ أدلة التصميم، لكنه يخرج allow-list typed فقط. أي حقل
   مؤلف لا يملك تمثيلاً ومستهلكاً في الحزمة يفشل compile بصوت عالٍ؛ لا
   default أو passthrough يخفيه.
2. كل حقل مقبول في FlightGncPackage أو active board-event package يملك producer
   وwire encoder وboard decoder وsemantic validator وruntime consumer واختبار
   تأثير؛ قبول data ميتة محظور وفق Rule #111.
3. نفس bytes الحزم المؤهلة تُستخدم في package replay وhost replay وARM/HIL.
   إعادة بناء config موازٍ من UI أو RunRequest للاختبار ليست دليلاً.
4. backends الخاصة بالمحاكاة مثل `truth` و`noisy` لا تظهر في dispatch البوردة.
   unknown/unavailable backend يترك الربط المطلوب null ويمنع arming؛ silent
   fallback إلى passthrough أو backend آخر ممنوع.
5. scheduler rates وsensor acceptance وguidance lifecycle وallocator tuning
   تُقرأ من الحزم المؤهلة فقط. القيم الثابتة مسموحة فقط إذا لم تكن قابلة
   للتأليف ومعلنة كجزء من عقد الـfirmware.
6. عند تنفيذ OperationalMission replacement يجوز أن تغير الموقع/الهدف/النافذة/مثيل الحدث
   دون تغيير firmware أو FlightGnc/board-event hashes. حالياً لا مسار عمليات إلى اللوحة. وإذا احتاجت العملية
   تغيير GNC، يلزم compile→qualify→sign→release جديد قبل T-0.
7. SimulationScenario لا يغير artifact بوردة بمجرد نجاحه. الانتقال إلى
   الطيران فعل صريح: compile ثم verification/validation ثم توقيع FlightRelease.
8. لا تُدعى equivalence كاملة بلا rung 2 على الأقل. HIL والعتاد الحقيقي
   يبقيان `partial` حتى وجود evidence حقيقي؛ لا تُصطنع نتائج خارجية.

#### عقد اختبار التكافؤ

كل قدرة تغيّر سلوك البوردة تملك اختباراً differential من الشكل التالي:

1. أنشئ package pair A صالحاً وموقعاً، وpair B يغير field/axis واحداً فقط.
2. شغّل A→B→A في package replay مع sensor/event trace ثابت، وأثبت الحتمية.
3. شغّل bytes نفسها A→B→A في production host replay، ثم ARM/HIL عند الإغلاق.
4. أثبت أن B يغير observable المسمى فوق threshold، وأن A الثانية تطابق A
   الأولى، وأن اتجاه/توقيت delta بين replay والboard ضمن tolerance المعلن.
5. اختبر unknown value وcorrupt/stale hash، ويجب أن يكون الناتج rejection لا
   substitution.

الـobservables المغلقة بحسب المجال تشمل: navigation state series، guidance
commands، actuator command series، phase/event timestamps، HAL commands، acks
وauthority acceptance. مجرد نجاح decode أو وجود pointer دليل بنيوي `partial`
وليس تكافؤاً سلوكياً `wired`.

#### سجل التغطية والإنفاذ

- السجل السلطوي: `docs/system/PIPELINE_EQUIVALENCE_REGISTRY.yaml` schema v2.
- البوابة الحاجبة: `python3 tools/check_pipeline_equivalence.py --check`.
- scope النشط يُستخرج آلياً من `FlightGncPackage` ومن active board-event
  schema عند اعتمادها؛ v2 تبقى containment/removal scope فقط ولا يجوز أن
  تمنح `wired` qualification. لا يُستخرج scope من RunRequest.
- التغطية التسجيلية يجب أن تكون 100%: كل field يظهر مرة عبر
  `audience_field` أو `covered_fields/prefixes`. `wired` يحتاج test حي وdelta
  وtolerance؛ `partial/pending` يظلان ظاهرين ولا يسمحان بادعاء الإغلاق.
- دليل Rule #59: `tools/tests/test_check_pipeline_equivalence.py`، ومنه اختبار
  صريح يرفض رجوع scope إلى RunRequest.
- التنفيذ الفعلي: `embedded/firmware/flight_bindings.cpp` يستهلك الحزم عبر
  `flight_package_wire_loader` و`flight_package_semantic_adapter`، و
  `embedded/bench/host_replay/` هو rung-2 harness.

#### أنماط ممنوعة

```text
SimulationScenario/RunRequest → old Mission/Params → board
FlightGncPackage → adapter يعيد إنشاء aggregate متقاعد → old implementation
unknown backend → passthrough
accepted signed field → decoder فقط بلا runtime consumer
اختبار يبني config جديداً بدلاً من تشغيل released package bytes نفسها
```

#### العلاقة بالقواعد الأخرى

- #5 تثبت الرحلة الرأسية؛ #101 تثبت أن نفس الحزم تتصرف بالطريقة نفسها عبر
  درجات التنفيذ.
- #87 تحرس سلامة البايتات والسلسلة؛ #101 تحرس أثر تلك البايتات عند التنفيذ.
- #96 تحرس وصول payload؛ #101 تحرس behavior، و#111 تمنع accepted dead data.
- #112 تمنع simulation oracle من عبور الحد، و#120 تمنع بقاء المسار المتقاعد
  بجانب الحزم الجديدة.

#### F101 وسؤال الفحص

| Fault | الوصف | الحارس |
|---|---|---|
| F101 | الحزم المؤهلة تنجح أرضياً، لكن البوردة تتجاهل حقلاً أو تستخدم default/fallback أو تعيد بناء config مختلفاً، فتختلف الحالة أو الأوامر أو التوقيت صامتاً. | package-native A→B→A replay + production host replay + ARM/HIL evidence + registry/gate fail-closed |

**سؤال Rule #101:** هل أستطيع أخذ **نفس bytes** FlightGncPackage وactive
board-event package من الإصدار، تشغيلها A→B→A بنفس sensor trace على replay
وعلى البوردة، وإظهار delta متوافق وحتمية A، مع رفض كل backend أو field غير
مدعوم؟ إذا كانت الإجابة تعتمد على RunRequest أو Mission/Params قديمة، فالعقد
غير مغلق.
