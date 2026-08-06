# الطور 6 — التحقّق من الصحّة ثم الربط
# Phase 6 — Validation & Cutover (Shadow → Active Wiring)

> **الحالة**: 📐 مُقترَحة. جزء من `J-GNC-DESIGN-CLEARANCE`. **الطور الأخير**.
> **يعتمد على**: الأطوار 0–5 (كلّها مبنيّة ومعزولة `advisory`). **يُنهي**: السلسلة بربطها بالـ GNC.
> **التصنيف**: أدوات التحقّق `design_only`؛ خطوة الربط تمسّ مسار الاعتماد (`flight_essential` gate). DAL B.
> **القاعدة الحاكمة**: Rule #95 (سُلَّم الواقع) + Rule #38 (verdict مُثبَت لا موجود) + Rule #59 (test-the-tester) + Rule #50 (workflow gate content-aware) + Rule #66 (durable evidence) + Rule #7 (deferred activation).
> **منهج المستخدم (إلزاميّ)**: «It works» **ليس كافياً**. صحّة المنظومة تُثبَت بمصفوفة اتّفاق توقّع↔نتيجة + تعليل فيزيائيّ، أو يُحدَّد bug دقيق.

---

## 0. الهدف | Goal

المنظومة (الأطوار 0–5) مبنيّة كاملةً لكنها **معزولة استشارية** (§0.1 من الماستر). هذا الطور خطوتان:
1. **التحقّق (Validation)**: إثبات أن **توقّعات** المنظومة تطابق **النتيجة الفعليّة** في 6-DOF — لا «موجودة» بل «صحيحة» (Rule #38).
2. **الربط (Cutover)**: **بعد** توقيع تقرير التحقّق فقط، قلب `strict` وربط العمود بمسار الـ GNC. هذه **الخطوة الوحيدة** التي تغيّر سلوك النظام الحاليّ.

> **مبدأ**: لا يُمنَح المراقِب authority قبل أن يُثبِت أنه يتنبّأ صحيحاً (passive-then-active / monitor-channel qualification).

---

## 1. ماذا يعني «التحقّق من صحّته»؟ | What "Validated Correct" Means

توقّعات المنظومة (flyability PASS/FAIL، clearance CLEARED/NOT) هي **PREDICTIONS**. التحقّق = إثبات مطابقتها لـ **ground truth** من 6-DOF كامل.

### 1.1 تحقّق بوابة القابلية (الأهمّ) — مصفوفة الاتّفاق
مجموعة حالات مُعنونة `(vehicle × mission)` تُشغَّل 6-DOF كاملاً؛ verdict البوابة يُقارَن بالنتيجة الفعليّة:

| | فعليّاً: يعترض (طار) | فعليّاً: يفشل |
|---|---|---|
| البوابة: PASS | ✅ TP | ❌ **false-PASS (خطير)** |
| البوابة: FAIL | 🟡 false-FAIL (تحفّظ مقبول) | ✅ TN |

**الشرط الحاسم**: **صفر false-PASS**. البوابة التي تقول «يطير» ثم يفشل فعلاً = فشل تحقّق قاطع (لأنه يمرّر توليفة عاجزة). البوابة التي تقول «لا يطير» ثم يطير = تحفّظ مقبول (تُراجَع عتبة `SAFETY_FACTOR` لاحقاً، لا تمنع الربط).

### 1.2 تحقّق العقد — directional (Rule #99)
- إثبات: تحقيق `GM/PM/BW` من العقد ⇒ حلقة مستقرّة عالية الأداء في 6-DOF.
- إثبات: انتهاكه ⇒ تدهور/عدم استقرار مرصود.
- كل مشتقّة تحرّك النتيجة في الاتّجاه المتوقّع.

### 1.3 تحقّق التخليص — shadow parity
- تشغيل **متوازٍ**: التخليص الغلافي الجديد + الحملة الاسميّة القائمة (`gnc_design_campaign`).
- إثبات: `worst_case margins` + `CEP` الجديدة تطابق التشتّت المرصود ضمن `±X%` مُعلَن.

### 1.4 الحتميّة والمطابقة
bit-exact + schema parity (مُثبَتة في الأطوار 0–5، تُعاد هنا كـ regression).

---

## 2. جمع الأدلّة في الوضع الاستشاريّ | Shadow Evidence Collection

- تشغيل `advisory` **بالتوازي** عبر الكاتلوج (38 صاروخ) + مهمّات ممثِّلة لكل archetype.
- تسجيل `(verdict, actual_outcome)` لكل حالة.
- بناء **`DesignAssuranceValidationReport`** (artifact جديد):
  - `agreement_matrix` (TP/TN/FP/FN) لبوابة القابلية
  - `false_pass_count` (يجب = 0 للربط)
  - `clearance_cep_vs_observed_pct` (per-rocket)
  - `contract_directional_checks` (Rule #99)
  - `content_sha256` + provenance (Rule #66/#67)

---

## 3. بوابة التحقّق | Validation Gate (متى يُعتبَر «صحيحاً»)

الربط مسموح **فقط** لو:
- ✅ `false_pass_count == 0` (بوابة القابلية) — لا توليفة عاجزة مُرِّرت.
- ✅ `clearance_cep_vs_observed` ضمن `±X%` المُعلَن لكل صاروخ.
- ✅ كل `contract_directional_checks` أخضر (Rule #99).
- ✅ كل A→B→A أخضر (Rule #110 — لا حكم دائريّ).
- ✅ **توقيع صريح** على `DesignAssuranceValidationReport` (Rule #50 content-aware + Rule #66 durable).

بدون التوقيع، يبقى `design_assurance_enforcement = advisory`، والـ GNC كما هو.

---

## 4. الربط | Cutover (فقط بعد التوقيع)

الخطوة الوحيدة التي تغيّر سلوك GNC — كلّها خلف بوابة §3:
1. قلب `design_assurance_enforcement → strict` (تحديث `MOCK_DEBT.yaml::design-assurance-strict-activation` مع `activation_session` — Rule #7).
2. ربط بوابة القابلية في **مسار الاعتماد** (`RunRequest.strict_physics_check` أو gate الـ commit) — البوابة تُنفَّذ لا تُعرَض فقط.
3. دمج العمود في التدفّق: `GncControlCard` يُقفَل حتى PASS؛ co-locate `design-studio` (Rule #106/#114).
4. `ClearanceReport.verdict` يصبح شرطاً في release-gate (Lock/Burn).

> **Rule #50**: قلب `strict` فعل side-effect؛ يتطلّب قراءة التقرير + تأكيداً صريحاً، لا زرّاً صامتاً.

---

## 5. الرجوع | Rollback

- قلب `design_assurance_enforcement → advisory` **فوراً، بلا تغيير كود**.
- golden CSVs تعود bit-exact (لم تتغيّر أصلاً).
- الربط قابل للعكس بالكامل (خاصيّة نمط Strangler/Flag).

---

## 6. الملفات | Files (فروق الربط — مؤجَّلة لهذا الطور)

| الملف | النوع | المحتوى |
|---|---|---|
| `py_glue/m13_py/server/design_assurance_validation.py` | جديد | shadow evidence + agreement matrix + report |
| `py_glue/m13_py/server/app.py` | تعديل | `POST /api/design/validation/run` + `.../report` |
| `docs/system/MOCK_DEBT.yaml` | تعديل | `design-assurance-strict-activation` + `activation_session` |
| `py_glue/m13_py/server/schemas.py` | تعديل | `design_assurance_enforcement` flag (default `advisory`) |
| مسار الاعتماد/الـ commit | تعديل (خلف flag) | ربط البوابة تحت `strict` فقط |
| `web/src/views/stage3/GncFlowView.vue` | تعديل (خلف flag) | قفل control تحت `strict` |

---

## 7. الاختبارات | Tests

| الاختبار | يثبت |
|---|---|
| `test_design_assurance_validation.py::test_agreement_matrix` | مصفوفة الاتّفاق صحيحة على مجموعة معنونة |
| `::test_zero_false_pass_required_for_cutover` | الربط يُرفَض لو `false_pass_count > 0` (Rule #59) |
| `::test_report_deterministic` | نفس المدخل → نفس التقرير (Rule #20) |
| `::test_advisory_default_no_gnc_effect` | في advisory: golden CSVs bit-exact، مسار التشغيل غير متغيّر (§0.1) |
| `::test_strict_wires_gate` | في strict: البوابة تُنفَّذ في مسار الاعتماد |
| `::test_rollback_bit_exact` | قلب flag→advisory يعيد السلوك bit-exact |

---

## 8. الشريحة الرأسية | Vertical Slice (Rule #5)

e2e كامل: تشغيل `advisory` shadow عبر الكاتلوج → `DesignAssuranceValidationReport` بـ `false_pass_count = 0` → توقيع → قلب `strict` → مركبة+مهمة عاجزة تُمنَع الآن في مسار الاعتماد بصوت → rollback إلى advisory يعيد السلوك bit-exact. **هذه الشريحة وحدها تلمس الـ GNC الحاليّ، وبعد إثبات الصحّة فقط.**

---

## 9. بوابة القبول | Acceptance Gate

- ✅ `DesignAssuranceValidationReport` موقّع بـ agreement matrix + **صفر false-PASS** (Rule #38/#66).
- ✅ الربط خلف `strict` مُسجَّل ديناً مؤجَّلاً بـ `activation_session` (Rule #7).
- ✅ قلب `strict` فعل content-aware مُوقَّع (Rule #50).
- ✅ rollback مُثبَت bit-exact (Rule #20).
- ✅ حتى القلب: صفر أثر على GNC الحاليّ (§0.1 من الماستر).
- ✅ `PENDING_PLAN.md` + `AGENTS.md` (Rules #114–#116) + `PROGRESS.md` مُحدَّثة (Rule #11) — إغلاق السلسلة.
