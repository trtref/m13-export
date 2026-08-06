# Session Closure — J-RAJ-UI-CUMULATIVE-REPLAY-RERUN

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-31 by Rule #11.

### J-RAJ-UI-CUMULATIVE-REPLAY-RERUN — 2026-07-31 — COMPLETE

- **الإصلاح:** اختبار حفظ request subtype مرّ (`1 passed`)، وطلب الواجهة
  عاد HTTP 200 بدلاً من 500.
- **الرحلة:** fork راجح موقّع `d13c78e6…` باسم
  `Raj UI parity retry 16.5-7.7 2026-07-31`، وضُبط الكسبان `16.5/7.7`.
- **النتيجة العددية:** حلّ الإطلاق تقارب إلى `96.2479477983 m` خلال
  67 تكرار، ثم إعادة Teta0 لم تتقارب خلال 100 تكرار وانتهت إلى
  `550.5287099463 m`؛ لذلك كانت الصلاحية `failed` وحُجب زر اعتماد المرجع.
  artifact SHA هو `8773e7df50644705…`.
- **GNC:** بقي مقفلاً لأن المرجع غير مقبول؛ والمراجعة تكشف مانعاً مستقلاً:
  نصف قطر الهدف الثابت `0 m`.
- **مقارنة القديم:** Choice-3 القديم المحفوظ `693.9839857620 m`؛ نتيجة
  الحديث أقل `143.4552758158 m` (`20.6713%`) لكنه خارج حد `100 m`.
  لا نتيجة full-GNC جديدة لأن بوابة المرجع منعت التشغيل.
- **عيب مستقل:** حفظ المهمة يرفض
  `trajectory.referenceGeneratorSettings` كـ`extra_forbidden`؛ خلل
  schema/persistence لا يفسّر الخطأ العددي.
- **الحدود:** لا تعديل للكود أو الكتالوج أو القديم؛ الإثبات في
  `/tmp/raj_ui_retry_{generation_result,gnc_blocked,mission_review}.png`.
