# Session Closure — J-RAJ-SMART-GAIN-CAUSAL-EXPERIMENT

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-RAJ-SMART-GAIN-CAUSAL-EXPERIMENT — 2026-07-30 — CLOSED

- **النتيجة:** غُيّر متغير واحد فقط في نسختين معزولتين:
  `launcher_far_pitch_gain=15→16.5`. تحسن خطأ مولد القديم
  `138.90→131.19 m`، والحديث `99.027→97.453 m` مع
  `70→64` دورة؛ إذن الوصول السببي صحيح. لكن التشغيل الكامل غير متناسق:
  القديم `21.024→21.068 m`، والحديث لنفس المدخل
  `35,375.378→35,366.230 m`. الحكم: لا تطابق عددي end-to-end؛ الفجوة
  الباقية في أداء GNC الحديث لا في وصول إعداد المولد.
- **الإصلاح:** وُحّد tolerance محاور جداول artifact عند `1e-9`، وأُعيدت
  سياسات `frg_guidance/frg_control_profile/frg_gain_schedule` التشغيلية
  التي حُذفت خطأً؛ إعدادات توليد Choice‑3 بقيت خارج الكتالوج. أُصلح أيضاً
  فاحص Rule #92 ليقرأ جسم الدالة عبر AST بدل نافذة 15 KB.
- **التحقق:** 90+5 pytest، و5 unittest، و10 اختبارات لفاحص Rule #92؛
  catalog integrity/JSON freshness/field reach/fork identity خضراء. تكرار
  التشغيل الحديث المعدّل مرتين أعطى stdout متطابقاً حرفياً.
- **الحدود:** تنفيذ القديم source-reconstructed hermetic وليس MATLAB/MEX
  تاريخياً قابلاً للإثبات؛ لا HIL. المقارنة خارجية بطلب المستخدم، ولم
  يُضف أي comparator إلى مولد المسار أو مسار المهمة.
