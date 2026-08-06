# Session Closure — J-GNC-CAUSAL-DRAWER

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-08-03 by Rule #11.

### J-GNC-CAUSAL-DRAWER — 2026-08-03 — CLOSED

- **النتيجة:** أزيل عمود `Causal diagnosis` الدائم؛ تفتح اللوحة كـoverlay قابل لتغيير العرض بلا ضغط للمخططات، مع pin صريح للشاشات ≥1500px وbottom sheet محدود للأصغر.
- **السبب:** عمود XL الثابت كان يقتطع عرض المخططات دائماً حتى حين لا يحتاج المشغّل إلى التشخيص.
- **التحقق:** Vitest `152/152`؛ build ناجح؛ ESLint بلا أخطاء؛ فحص بصري PASS: reflow=`0px` عند 1920 و1366، ونجحت RTL/resize/focus والمحتويات بلا overflow.
- **الحدود:** لم تتغير بيانات التشخيص أو حسابات المخططات أو عقود backend/store؛ pin غير متاح تحت 1500px عمداً.
