# Session Closure — J-RAJ-GENERATOR-DIFFERENCE-ROOT-CAUSE

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-RAJ-GENERATOR-DIFFERENCE-ROOT-CAUSE — 2026-07-30 — CLOSED

- **النتيجة:** الفرق الكبير السابق ليس عيب معادلة `tetac/psic`؛ سببه مقارنة
  هويتين غير متجانستين: طلب حديث يدوي غير مماثل للواجهة، وأرشيف `BL5T1`
  يختلف عن نواتج جذر النظام القديم نفسه. عند توحيد المدخلات صار
  `tetac RMSE=0.0255119°` و`psic RMSE=0.0002462°`.
- **التحقق:** فُحص طلب الواجهة المكافئ كاملاً، وفُصلت مراحل launch solve
  وtable authoring وTeta0/final replay، واختُبر أثر CP shift سببياً. الفرق
  الحقيقي مقابل `BL5T1` هو `0.160510°` في أمر الميل النهائي و
  `347.784/328.945 m` في downrange/altitude خلال 30.03–64.99 s.
- **الحدود:** لا يمكن إسناد الباقي إلى سطر حديث بعينه لأن الـlegacy archive
  لا يحفظ binary وكامل المدخلات، وحتى replay المصدر القديم المستعاد يحتاج
  ملفات مستعارة ولا يعيد oracle. لم يُعدّل أي كود إنتاج في هذا الفحص.
