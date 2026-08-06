# Session Closure — J-FRG-RAJEH-COMPARISON-SCOPE-CORRECTION

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-FRG-RAJEH-COMPARISON-SCOPE-CORRECTION — 2026-07-30 — CLOSED

- **التصحيح:** أُلغي إدخال `guidance.dat` و`position.dat` و
  `BurnOutVelocity.dat` في نسبة مولد المسار. مخرجات authoring المستقلة هي
  `laun/tetac/psic/zm` فقط؛ تطابق الجداول الأربع `99.5266%` وفق RMSE
  النسبي، مع أزمنة متطابقة. لا تُخلط هذه النسبة بنتيجة المحاكاة الكاملة.
- **المحاكاة الصحيحة:** شُغّل راجح عبر سيناريو الكتالوج ومسار
  `POST /api/runs` الكامل بوضع `fused_reserve`، request
  `1fc52a22…65f3`. مقارنة المرجع المغلق أعطت فروق محاور النهاية
  `[2.9297, 0.7114, 1.8246] m`، وفرق خطأ النهاية `0.3414 m`؛ كلاهما
  PASS. فرق الزمن `+1.1721 s` تجاوز حد `1.0 s` فقط، فالحكم الكلي FAIL.
- **دلالة guidance:** `guidance.dat` القديم هو ballistic finite-difference
  artifact لمرحلة التحكم/CEP، ولا يقابله
  `generated_reference.guidance_event` في مولد المسار. النظام الحديث يحسب
  التوجيه في الحلقة الكاملة؛ لذا تُفحص آثاره عبر نتيجة closed-loop أو extractor
  finite-difference مستقل، لا ضمن نسبة مولد المسار.
