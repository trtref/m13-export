# Session Closure — J-RAJ-REFERENCE-REPLAY-FIX-RAW-COMPARE

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-RAJ-REFERENCE-REPLAY-FIX-RAW-COMPARE — 2026-07-30 — CLOSED

- **النتيجة:** أُصلح root cause: مرشحو/final replay يستهلكون جدول
  `tetac/psic` فعلياً عبر design ideal-guidance؛ الحزمة تختم pre-table hold
  من أول حالة محققة، و`launch_setup` يدخل هوية الطلب. التوليد الجديد مقبول
  (`76.572 m`) ولا ينفذ أي مقارنة داخلية. المقارنة الخارجية مع raw BL5T1
  أثبتت بقاء فجوة عددية، لا تطابقاً كاملاً.
- **التحقق:** `97 pytest` و`24 vitest` ناجحة؛ Ruff و`git diff --check`
  ناجحان. دليل المقارنة يحفظ hashes وRMSE والمسار وburnout.
- **الحدود:** `guidance.dat` مستبعد عمداً حتى تشغيل FRG الكامل. فحص TypeScript
  الشامل ما زال أحمر بديون types واسعة خارج ملفات هذا الإصلاح؛ لا أخطاء
  متبقية مطبوعة لملفات الواجهة المعدلة في الفحص المرشّح.
