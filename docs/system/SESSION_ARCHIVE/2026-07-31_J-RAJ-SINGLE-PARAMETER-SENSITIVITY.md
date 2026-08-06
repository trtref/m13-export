# Session Closure — J-RAJ-SINGLE-PARAMETER-SENSITIVITY

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-31 by Rule #11.

### J-RAJ-SINGLE-PARAMETER-SENSITIVITY — 2026-07-31 — PARTIAL

- **النتيجة:** غُيّر كسب الإطلاق البعيد مؤقتاً `15→16.5` في نسخة قديمة
  معزولة وطلب حديث في الذاكرة. اتجاه وحجم أثر زوايا الإطلاق/التصويب وTeta0
  والجداول متناسق بشدة. خطأ Choice-5 القديم تغيّر `+0.294 m`.
- **التحقق:** المصدر القديم الأصلي بقي بنفس SHA؛ `tetac` effect correlation
  `0.9974` و`zm position=0.999995`. جميع المخرجات الفيزيائية في `/tmp` فقط.
- **الحدود:** كلا المرجعين الحديثين بقي `failed/amber` (`785.643/787.393 m`)؛
  لذلك رفض مسار GNC الكامل كليهما بـ422 قبل التنفيذ. لم تُتجاوز بوابة الاعتماد.
