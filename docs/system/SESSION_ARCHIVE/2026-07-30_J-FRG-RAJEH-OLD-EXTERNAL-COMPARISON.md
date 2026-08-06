# Session Closure — J-FRG-RAJEH-OLD-EXTERNAL-COMPARISON

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-FRG-RAJEH-OLD-EXTERNAL-COMPARISON — 2026-07-30 — CLOSED

- **العقد:** شُغّل مولد راجح الإنتاجي، ثم قورن خارجياً فقط بملفات
  `simulator_rajeh_v4/BL5T1`؛ لم تدخل القديمة في التوليد أو قبول GNC.
  الاستجابة لا تحمل `formal_numerical_parity_status`.
- **الحكم:** التوليد ناجح وخطأ الوصول `92.5766 m`، لكنه غير مطابق للقديم.
  RMSE لـ132 صفاً: `tetac 0.248981 deg`، `psic 0.000965 deg`،
  `zm 0.426607 m / 0.013011 m/s`، مع أزمنة متطابقة. على 438 توقيت مسار:
  المدى `64.0552 m`، الارتفاع `16.1286 m`، والسرعة `0.790857 m/s`.
  الاحتراق متأخر `0.41 s` وأبطأ `10.8349 m/s`؛ ووقت guidance الحالي
  `213.6905 s` مقابل `58.55 s`.
- **السبب:** المسار adaptive بلا policy تاريخية فيأخذ linearization بمنتصف
  burnout→terminal بدلاً من `burnout+35 s`. وhistory بفاصل `0.5 s` يسند
  burnout إلى `24.01 s` بدل `23.60 s`. بقية الفرق من النبات والحل الحديثين.
- **الدليل:** الواجهة المقفولة ونسختها متطابقتان (`3e927c46…24e2`)؛
  artifact ‏`78a54d6e…3bcc`؛ ملف التشغيل `c830d86c…a243f0` اجتاز 229
  وحدة، والكتالوج ناجح. القبول `software_sil؛ hil_deferred`.
