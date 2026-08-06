# Session Closure — J-RAJ-REFERENCE-GNC-ROOT-CAUSE

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-RAJ-REFERENCE-GNC-ROOT-CAUSE — 2026-07-30 — CLOSED

- **النتيجة:** ثُبت بعزل A/B أن `_solve_generated_reference` لا يعيد
  تشغيل جدول `tetac`: `direct_open_physics` يزيل guidance/backends فيسلك
  `sim.run()` بلا trace. تغيير الجدول `20°` لم يغيّر أي state، وتوصيله
  بـpitch-program غيّر الموضع `9,106.14 m`. الجدول الحالي إذا استُهلك
  يعطي خطأ مدى `−72.619 km` لا `≈99 m`.
- **التحقق:** A/B كامل حتى غلاف الهدف؛ burnout body↔table
  `11.1146°→0.00163°` عند توصيل المستهلك؛ counterfactual طولي
  `−2.52 m` عند offset تشخيصي `+10.5908°`. artifact التحليلي اجتاز
  validator. لا تعديل لخوارزمية/فيزياء النظام.
- **الحدود:** offset ليس إصلاحاً ثابتاً؛ لم يُعد حل aiming ولم يُشغّل FRG
  بartifact مصحح. HTML المحمول حُجب بعيب `horizontal_overflow` في قارئ
  التقرير المشترك؛ JSON الموثق والأدلة محفوظان.
