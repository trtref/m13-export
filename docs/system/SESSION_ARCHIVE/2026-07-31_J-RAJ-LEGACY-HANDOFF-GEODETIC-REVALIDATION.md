# Session Closure — J-RAJ-LEGACY-HANDOFF-GEODETIC-REVALIDATION

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-31 by Rule #11.

### J-RAJ-LEGACY-HANDOFF-GEODETIC-REVALIDATION — 2026-07-31 — COMPLETE

- **النتيجة:** خطأ الوصول المفتوح في Raj Choice-3 صار تشخيصياً كما في
  التسليم القديم، من دون مقارنة تلقائية أو إضعاف حواجز سلامة المسار.
  الواجهة ولّدت `558.095580 m`، فعّلت الاعتماد، ووقّعت المهمة. أُصلح
  جذر HTTP 500 في إعادة تحقق `RunRequest`: `target_pose` المشتق من
  `target_geodetic` يُعاد اشتقاقه ولا يُعامل كهدف ثانٍ من المشغّل.
- **التحقق:** `94` اختبار reference generation، `36` mission schema،
  `12` Vitest للمرجع، `40` اختبار run binding/geodetic؛ py_compile وRuff
  ناجحان. فحص واجهة حي: التشغيل المؤقت غير المحفوظ فوق التضاريس أعاد
  HTTP 200 حتى `420.960914 s` و`8355` عينة GNC.
- **الحدود:** طلب المهمة الأصلي عند `2200 m MSL` مرفوض بحق لأن DEM يضع
  موقع BL5 تحته بـ`74.005 m`. لم تُغيّر قيمة المهمة ولم تُعطّل البوابة؛
  يلزم حسم datum/ارتفاع الموقع قبل المقارنة العددية النهائية.
