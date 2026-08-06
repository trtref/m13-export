> Rule #75 — Cross-Stage Pin Discipline
> Canonical detailed rule for selective loading.

### القاعدة

كل انتقال بين سلطتين يعتمد على artifact موقّع يجب أن يثبت هوية وبصمة
dependency عند الإنشاء، ثم يعيد التحقق منها قبل الاستعمال. لا توجد سلسلة
واحدة من واجهة «المركبة/المهمة» إلى اللوحة؛ توجد ثلاث سلاسل منفصلة:

1. **Design evidence:** `SimulationScenario → signed VehicleDesign` لأغراض
   المحاكاة والتحقق فقط.
2. **Flight release:** `FlightRelease → firmware + FlightGncPackage +
   active board-event authority + HardwareConfiguration + Verify/Validate/HIL`.
   لا توجد active board-event authority أثناء احتواء
   `m13.flight-execution-package.v2`؛ لذلك لا إصدار أو رفع حتى اعتماد
   replacement schema جديدة.
3. **Operations:** `OperationalMission → signed FlightRelease + board UID +
   sequence + nonce` وتدخل من المحطة الأرضية.

### الشروط

- كل dependency pin يحمل `id` وSHA-256 أو signed hash، لا مرجعاً نصياً فقط.
- المُنشئ يرفض dependency المفقودة أو غير الموقعة أو الملغاة أو غير المتوافقة.
- المستهلك يعيد تحميل كل dependency من مصدر الحقيقة ويقارن البصمة الحية.
- drift يوقف الانتقال قبل side effect ويُرجع اسم dependency والقيمتين.
- raw VehicleDesign/SimulationScenario ممنوعان من FlightRelease وboard payload.
- تغيير OperationalMission لا يغير firmware/GNC/board-event authority؛ يغير حزمة العمليات فقط.

### محظور

- `LockManifest` أو mission lock كحلقة سلطة طيران.
- `dependency_pins` حرة النوع بلا schema مغلق.
- pin إلى سجل mutable بلا نسخة/بصمة.
- fallback إلى آخر dependency متاحة عند فقد الهوية المطلوبة.
- توثيق claim بلا تحقق تنفيذي واختبار drift.

### الإنفاذ

- تصميم السيناريو: `missions.py::verify_simulation_scenario_chain` يفحص pin
  المركبة فقط ولا يمنح سلطة طيران.
- الرفع والشهادة: Rule #87 يفرض FlightRelease والربط الكامل.
- العمليات الحالية في Phase 0B: `operational_missions.py` يتيح قراءة/تحقق/
  إلغاء السجل التاريخي فقط؛ مسار النقل القديم حُذف وكل forward mutation تعيد
  tombstone ثابتة. تعود سلسلة release/board/sequence/nonce فقط مع عقد
  OperationalMission البديل واختبارات الانجراف في مرحلة لاحقة.
- parity والحقول المغلقة تخضعان للقواعد #14 و#79، والإزالة الكاملة للقديم
  تخضع للقاعدة #120.

### F75

`F75` هو drift بين artifact ومصدره عبر مرحلة أو سلطة. يُغلق فقط بإثبات اختبار
إيجابي، واختبار dependency مفقودة، واختبار drift، واختبار إلغاء/انتهاء، واختبار
أن design evidence لا تصل إلى flight payload.
