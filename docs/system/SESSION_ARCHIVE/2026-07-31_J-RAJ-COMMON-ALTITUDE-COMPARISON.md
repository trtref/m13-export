# Session Closure — J-RAJ-COMMON-ALTITUDE-COMPARISON

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-31 by Rule #11.

### J-RAJ-COMMON-ALTITUDE-COMPARISON — 2026-07-31 — PARTIAL

- **النتيجة:** أُعيد Choice-3/4/5 القديم في نسخة `/tmp` معزولة، ثم وُلّد
  المرجع الحديث وشُغّل fused-reserve عبر طلب الواجهة المنتج. `tetac/psic/zm`
  متشابهة جداً عبر 132 صفاً؛ الكامل `15.317 m` قديم و`902.465 m` حديث.
  الحزمة `eec1a9…f450` ظهرت في نتيجة التشغيل وتتبع GNC فهرسي `0→1`.
- **التحقق:** مولد الحديث ready؛ `/api/runs` أعاد `reliable=true` و8567
  trace rows؛ تقرير HTML اجتاز validation/package/browser على `1440/390`؛
  JSON صالح وSQL materialization يعيد 13 صفاً.
- **الحدود:** القديم diagnostic reconstruction لا oracle تاريخي. دلالة
  ارتفاع الهدف تختلف بنحو 74 m، ومرساة atmosphere الحديثة ما زالت 2200 m؛
  لذلك موضع فجوة المحاكاة downstream ثابت، لكن نسبتها إلى plant/control لم
  تُحسم بعد. الأصل القديم لم يُكتب؛ كل تعديل تجريبي كان في `/tmp`.
