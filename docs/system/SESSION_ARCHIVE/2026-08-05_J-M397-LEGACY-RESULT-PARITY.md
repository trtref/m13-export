# Session Closure — J-M397-LEGACY-RESULT-PARITY

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-08-05 by Rule #11.

### J-M397-LEGACY-RESULT-PARITY — 2026-08-05 — PARTIAL

- **النتيجة:** compatibility replay مقابل HL2T16 يمر على `position.dat` فقط: 438 عينة في `30.03–64.99 s`.
- **التحقق:** max error: downrange `34.224 m`، altitude `87.659 m`، speed `1.282 m/s`؛ داخل حدود `100 m / 100 m / 5 m/s`.
- **الحدود:** ليس تطابقاً عددياً أو كاملاً؛ replay يعطّل boost trim ويستخدم `cp_shift=0.04510 m` و`base_drag=0.98`. التشغيل الكاتالوجي الحالي يعيد `422` حتى تبنّي reference package، والـlive adoption محجوب بـ`409` stale pin.
