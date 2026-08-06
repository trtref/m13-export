# Session Closure — J-QABTHAH1-UI-FRG-WALKTHROUGH

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-QABTHAH1-UI-FRG-WALKTHROUGH — 2026-07-30 — PARTIAL / RUN BLOCKED

- نُفّذت الرحلة التشغيلية من الواجهة على `Qabthah1`: أُنشئ fork باسم
  `Qabthah1 reserve-guidance fork`، ومُرّ على بيانات المركبة والمهمة،
  ووقّعت المركبة ثم وُلّد المسار المرجعي واعتمد في GNC ووقّعت المهمة.
- المركبة الموقعة:
  `2708d304-14ef-4845-9caf-1b25418a881f`،
  SHA-256=`7677db42a47673512f533aea556bfed6d163c81939ee91ea472b0916be8799c0`.
  المهمة الموقعة: `041a1830-9b72-4b73-ada6-89ac27464001`،
  SHA-256=`b13617aa76829f8949dd9cea11263896b15a10685cb3a59edb25f9a3e98bc14d`.
- المسار المرجعي المقبول software/SIL:
  artifact=`442d528c6e321d6303f4864d8513c00aa607be12b708576459218873b3f87e18`،
  `132` عينة attitude و`132` lateral و`37` path، وخطأ نهائي
  `17.036 m ≤ 100 m`؛ HIL مؤجل.
- حُفظ GNC draft `709ba8f6-8890-40bd-990f-b20b2c63b79f` في وضع
  `fused-reserve`، لكن كل تشغيل رُفض HTTP 422:
  `pitch_program_schedule_s` في guidance لا يطابق adopted artifact.
  الـFRG draft يحمل الجدول المرجعي، بينما run-wire يحذفه لأن البرنامج
  الحالي `boost-alt-hold + pn-biased` بلا قانون `pitch-program`.
- ظهرت بوابة توقيع غير متسقة: `/api/mission-file/validate` رفض
  `target.stationary.radius_m=0`، لكن الواجهة أبقت التوقيع متاحاً ونجح.
  كما ظهرت auto-retries متكررة مع Readiness خضراء رغم غياب نتيجة مقبولة.
- حدود إضافية: FRG بلا control-gain/catalog schedule وبلا board/HIL،
  وتشغيل النظام المنفصل كشف atmosphere mismatch وتشبع
  control/allocation ورفض قياسات ملاحة. لم يُوقّع GNC ولم يُدعَ flight
  readiness.
