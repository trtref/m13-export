# Session Closure — J-MISSION-SIGN-CONTENT-AUTHORITY

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-MISSION-SIGN-CONTENT-AUTHORITY — 2026-07-30 — CLOSED

- **النتيجة:** أُغلق اختلاف بوابة Page 2.10 عن التوقيع الدائم. صار
  `target.stationary.radius_m/cep_m` غير الموجب أو غير المحدود، واختلاف
  `target.type` عن `targetType`، مانعاً مشتركاً في معاينة القابلية للتوقيع
  و`POST /missions/{id}/sign` وخدمة الموافقات. الواجهة تمنع التوقيع محلياً،
  وتبقيه ممنوعاً بعد HTTP 422، ومدخلات Page 2.5 لا تُنشئ صفراً جديداً.
- **التحقق:** 90 pytest، و147 Vitest، و`vue-tsc --noEmit`، وPython
  `py_compile`. اختبار الخادم يثبت بقاء `signedAt/signedBy/signedHash`
  فارغة بعد محاولة توقيع هدف نصف قطره أو CEP له صفر.
- **الحدود:** حفظ مسودة قديمة بقيمة صفر يبقى مسموحاً عمداً كي يتمكن
  المشغّل من إصلاحها؛ المنع يقع عند حدود المعاينة/الموافقة/التوقيع.
