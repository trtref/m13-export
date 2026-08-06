> Rule #87 — Pipeline End-to-End Chain Integrity
> Canonical detailed rule for selective loading.

### القاعدة

لا يجوز أن تصل أي كتابة إلى لوحة الطيران إلا من خلال `FlightRelease` واحد
موقّع وغير منتهي وغير ملغى، ومتحقق منه في الخادم. يجب أن يربط الإصدار، بالقيم
نفسها لا بمجرد وجودها:

1. `build_id` وبصمة بايتات الـfirmware الفعلية.
2. هوية وبصمة `FlightGncPackage` الموقّعة.
3. هوية وبصمة active board-event package الموقّعة وربطها بحزمة GNC. schema
   `m13.flight-execution-package.v2` محتواة ولا تحقق هذا الشرط.
4. بصمة `HardwareConfiguration` واللوحة المستهدفة.
5. إيصالات Verify وValidate وHIL السلطوية بحالة passed.
6. مهلة الصلاحية وحالة عدم الإلغاء.

`VehicleDesign` و`SimulationScenario` أدلة تصميم فقط. لا يدخل أي منهما إلى
payload اللوحة ولا يُستعمل كسلطة رفع. `OperationalMission` سلطة عمليات مستقلة
تدخل من المحطة الأرضية بعد الإصدار، ولا تعيد بناء firmware/GNC/event package.

**حالة الانتقال 2026-08-05:** لا توجد active board-event schema بعد احتواء
FlightExecution v2. النتيجة الإلزامية هي منع compile/sign/build/release/
upload/certificate ورفض v2 على البوردة، لا تخفيف السلسلة أو استعمال v2
مؤقتاً. read/list/verify-integrity/revoke للسجلات التاريخية مسموحة فقط.

### السلوك الإلزامي

- `UploadRequest` يتطلب `flight_release_id` ولا يحوي bypass.
- `post_upload` يعيد تحميل الإصدار والحزم والعتاد من مصادر الحقيقة، يتحقق من
  التواقيع والبصمات والربط والصلاحية، ثم فقط يستدعي أداة الكتابة.
- `cert_pack` الموقّع يتطلب الإصدار نفسه، ويضم السجل المتحقق منه كقسم إلزامي.
- أي mismatch أو دليل مفقود يفشل مغلقاً قبل أول side effect مع سبب قابل للآلة.
- لا يوجد مسار تطوير يكتب إلى لوحة حقيقية مع تجاوز للسلسلة؛ المحاكاة الجافة
  ليست رفعاً ولا تولّد إيصالاً أو شهادة.

### الأنماط المحظورة

- سلسلة `vehicle → mission → gnc → verify → lock → burn` القديمة.
- `_chain_integrity.py` أو `verify_full_chain` أو `bypass_chain_check`.
- قبول `mission_id` في حزمة الشهادة أو الرفع.
- الثقة في حالات passed يرسلها العميل.
- التحقق من وجود release ثم كتابة payload آخر لا تطابق بصماته.
- التحقق بعد بدء `FirmwareUploader.upload_payload_set`.

### الإنفاذ

- البوابة: `python3 tools/check_pipeline_chain_integrity.py --check`.
- الاختبارات: `tools/tests/test_check_pipeline_chain_integrity.py`.
- البوابة تتحقق من غياب الماشي القديم، إلزام `flight_release_id`، وجود فحوص
  الربط الدقيقة في الرفع، تقدم الفحص على side effect، وربط cert-pack بالإصدار.
  وفي حالة الانتقال الحالية تتحقق أيضاً من احتواء Execution v2 عند compile/
  sign/build/release/upload/operations/certificate، ومن رفض wire على حد الرفع
  وفي semantic adapter الخاص بالبوردة قبل اكتسابه أي سلطة تشغيل.

### F87

`F87` هو رفع firmware أو حزمة تشغيل لا تطابق سلطة الإصدار، أو إصدار ناقص
الأدلة/منتهي/ملغى، أو إعادة إدخال تصميم المركبة أو سيناريو المحاكاة كسلطة
تشغيل. أثره المحتمل catastrophic؛ لذلك لا fallback ولا bypass.

### سؤال الإغلاق

هل يمكن لأي طلب، مع حذف أو تغيير أي حلقة من firmware/GNC/board-event/hardware/
Verify/Validate/HIL/expiry، الوصول إلى أول بايت كتابة؟ يجب أن تكون الإجابة «لا»
ويثبتها اختبار سلبي لكل حلقة.
