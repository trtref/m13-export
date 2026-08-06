# الطور 2 — عقد المتطلبات وبوابة القابلية للطيران
# Phase 2 — Requirements Contract & Flyability Gate (Stage 3 — Keystone)

> **الحالة**: 📐 مُقترَحة. جزء من `J-GNC-DESIGN-CLEARANCE`.
> **يعتمد على**: الطور 0, 1. **يسبق**: 3, 4, 5.
> **التصنيف**: `design_only` (اشتقاق + تقييم، لا يطير). DAL B.
> **القاعدة الحاكمة**: Rule #18 (physics-arch coupling — هذا إنفاذها الصلب) + Rule #110 (فصل التقييم عن التنفيذ) + Rule #13 (fail-loud) + Rule #37/#88 (لا رقم بلا مصدر).
> **هذا الطور هو المفتاح**: بدونه يبقى النظام «اختر ثم تحقّق». به يصبح «صِف ← اشترِط ← بوّب ← ركّب ليحقّق».
> **عقد العزل (§0.1 من الماستر)**: هذا الطور **إضافيّ ولا يمسّ GNC الحاليّ**. بوابة القابلية تُصدِر verdict على endpoint جديد؛ الافتراضيّ `advisory` (تعرض ولا تمنع). الرفض 422 وقفل الدخول للضبط تحت flag `strict` فقط — تفعيل لاحق (Rule #7 deferred).

---

## 0. الهدف | Goal

جزآن:
1. **اشتقاق `ControlRequirementsContract`** — تحويل توصيف الهيكل + طلب المهمة إلى عقد كمّي مُوسَّم المصدر.
2. **بوابة القابلية للطيران (Flyability Gate)** — evaluator نقيّ يأخذ (توصيف + مهمة + عقد) ويُصدِر verdict يمنع اعتماد توليفة عاجزة **قبل** أي ضبط.

---

## 1. اشتقاق العقد | Contract Derivation

`py_glue/m13_py/server/control_requirements.py` (جديد):

```
def derive_contract(characterization, mission, archetype) -> ControlRequirementsContract:
    # كل حقل مُوسَّم المصدر (Rule #37/#88):
    min_gain_margin_db   = RequirementField(6.0,  "mil_baseline",     "MIL-F-9490D")
    min_phase_margin_deg = RequirementField(45.0, "mil_baseline",     "MIL-F-9490D")
    required_bw_rad_s    = RequirementField(
        k_bw * min(p.omega_af_rad_s for p in characterization.grid),
        "airframe_derived", "BW = k·ω_af (أبطأ نقطة في الغلاف)")
    mission_demanded_g   = RequirementField(
        _demanded_g_from_mission(mission),   # منعطف/اعتراض/انزلاق
        "airframe_derived", "من هندسة المهمة")
    guidance_to_control_ratio_min = RequirementField(5.0, "mil_baseline", "Zarchan Ch. autopilot")
    ...
```

### 1.1 مصدر كل رقم (القرار الحاسم)

| البند | المصدر | الاشتقاق |
|---|---|---|
| GM ≥ 6 dB | `mil_baseline` | MIL-F-9490D ثابت (Rule #19/#54) |
| PM ≥ 45° | `mil_baseline` | MIL-F-9490D ثابت |
| BW المطلوب | `airframe_derived` | كسر `k_bw` من `min(ω_af)` — الهيكل يحدّ السقف |
| demanded-g | `airframe_derived` | من هندسة المهمة (نصف قطر المنعطف، سرعة الاقتراب) |
| τ_g/τ_ap ≥ 5 | `mil_baseline` | فصل النطاق (Zarchan/Nesline) |
| target damping | `mil_baseline` | 0.6–0.7 قياسيّ |

> **لا literal مخترَع**: `k_bw` نفسه ثابت مُسجَّل في `APPROXIMATION_REGISTRY` مع budget (Rule #109)، لا رقم سحريّ في الكود (Rule #37).

### 1.2 مصدر العقد لكل archetype أم لكل صاروخ؟ (سؤال مفتوح للمستخدم)
القرار المُقترَح: **العقد لكل archetype كافتراضي** (من `GNC_ARCHETYPES.yaml`) + **تجاوز لكل صاروخ** عند الحاجة (mission-specific demanded-g). يُحسَم قبل التنفيذ.

---

## 2. بوابة القابلية للطيران | Flyability Gate

`py_glue/m13_py/server/flyability_gate.py` (جديد) — **evaluator نقيّ حتميّ**:

```
def evaluate_flyability(characterization, mission, contract) -> FlyabilityVerdict:
    checks = []
    # 1. هل الهيكل يوفّر demanded-g بهامش؟
    worst_achievable = min(p.n_max_achievable_g for p in relevant_points)
    checks.append(Check("demanded_vs_achievable",
        demanded=contract.mission_demanded_g.value,
        available=worst_achievable,
        passed = worst_achievable >= contract.mission_demanded_g.value * SAFETY_FACTOR))
    # 2. هل ω_af يسمح بالـ BW المطلوب؟ (لا يمكن BW > ω_af)
    checks.append(Check("bw_feasible",
        required=contract.required_bw_rad_s.value,
        ceiling=min(p.omega_af_rad_s for p in relevant_points),
        passed = contract.required_bw_rad_s.value <= ceiling))
    # 3. NMP zero: لو ذيليّ، BW محدود بـ ω_z/2 (قيد أساسيّ)
    checks.append(Check("nmp_bw_limit", ...))
    # 4. static margin: مستقر أم هامشيّ أم غير مستقر؟ (Rule #18 classification)
    checks.append(Check("stability_class", ...))
    verdict = "PASS" if all_passed else ("MARGINAL" if only_soft_fail else "FAIL")
    return FlyabilityVerdict(verdict, checks, ...)
```

**Endpoint**: `POST /api/design/flyability/evaluate` → `FlyabilityVerdict`.

### 2.1 السلوك عند الفشل (Rule #13 + R7.34 sandbox)

| الوضع | `strict_physics_check` | السلوك عند FAIL |
|---|---|---|
| **Sandbox (افتراضي)** | `false` | يمرّ مع verdict أحمر بارز + banner (لا حجب — R7.34) |
| **Strict (release-gate)** | `true` | 422 + يمنع الدخول إلى synthesis/lock (Rule #13/#18) |

> **Rule #110 (حرج)**: عتبات العقد (`demanded_g`, `required_bw`) تُقيِّم القابلية — **يُمنَع** أن تدخل الـ plant أو تغيّر ما يُقاس. البوابة تقرأ `AirframeCharacterization` (مقيس مستقلاً) وتقارنه بالعقد. اختبار A→B→A: تغيير `demanded_g` وحده يغيّر verdict فقط، لا يغيّر `n_max_achievable_g` (خاصية الهيكل).

---

## 3. الملفات | Files

| الملف | النوع | المحتوى |
|---|---|---|
| `py_glue/m13_py/server/control_requirements.py` | جديد | `derive_contract` + `_demanded_g_from_mission` |
| `py_glue/m13_py/server/flyability_gate.py` | جديد | `evaluate_flyability` (نقيّ) + `FlyabilityVerdict` |
| `py_glue/m13_py/server/app.py` | تعديل | endpoints: contract derive + flyability evaluate |
| `docs/system/GNC_ARCHETYPES.yaml` | تعديل | `requirements:` block لكل archetype (المصدر الافتراضي) |
| `docs/system/APPROXIMATION_REGISTRY.yaml` | تعديل | `k_bw` + `SAFETY_FACTOR` + budget (Rule #109) |
| `docs/system/SEMANTIC_ROLE_REGISTRY.yaml` | تعديل | حقول العقد `evaluation_threshold` (Rule #110) |
| `web/src/api/designAssurance.ts` | تعديل | clients للـ endpoints |

---

## 4. الاختبارات | Tests

| الاختبار | يثبت |
|---|---|
| `test_control_requirements.py::test_every_field_has_source` | لا `RequirementField` بلا `source` صالح (Rule #37/#88) |
| `::test_bw_derived_from_omega_af` | `required_bw` يتتبّع `min(ω_af)` (Rule #108) |
| `::test_demanded_g_from_mission_geometry` | منعطف أضيق → demanded-g أعلى (Rule #99) |
| `test_flyability_gate.py::test_fail_when_demanded_exceeds_achievable` | هيكل عاجز → FAIL (Rule #18) |
| `::test_strict_blocks_soft_passes` | strict=true → 422؛ sandbox → warning (R7.34) |
| `::test_aba_threshold_non_interference` | تغيير `demanded_g` وحده → verdict فقط، لا `achievable_g` (Rule #110) |
| `::test_bw_ceiling_omega_af` | BW مطلوب > ω_af → FAIL (قيد فيزيائيّ) |
| `tools/tests/test_check_semantic_role_flow.py` (تمديد) | حقول العقد `evaluation_threshold` |

---

## 5. الشريحة الرأسية | Vertical Slice (Rule #5)

سيناريوهان e2e:
1. **PASS**: `Qabthah1` + مهمة معقولة → عقد → flyability PASS → يُسمَح الدخول إلى synthesis.
2. **FAIL**: نفس المركبة + مهمة تطلب demanded-g > achievable → FAIL (strict) → 422 يمنع الضبط، ويسمّي البند الفاشل.

---

## 6. بوابة القبول | Acceptance Gate

- ✅ كل حقل عقد مُوسَّم المصدر — صفر literal مخترَع (Rule #37/#88).
- ✅ بوابة القابلية تفشل fail-loud على توليفة عاجزة (Rule #13/#18).
- ✅ strict يمنع الدخول إلى الضبط؛ sandbox يحذّر (R7.34).
- ✅ A→B→A: عتبة العقد لا تغيّر ما يُقاس (Rule #110).
- ✅ `k_bw`/`SAFETY_FACTOR` مُسجَّلان + budget مُقاس (Rule #109).
- ✅ parity gate أخضر (Rule #14).
- ✅ `PENDING_PLAN.md` مُحدَّث (Rule #11).
