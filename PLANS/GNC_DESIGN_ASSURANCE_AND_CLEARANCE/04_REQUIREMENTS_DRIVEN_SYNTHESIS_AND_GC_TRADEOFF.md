# الطور 3 — التركيب المُوجَّه بالعقد ومقايضة التوجيه/التحكم
# Phase 3 — Requirements-Driven Synthesis & G&C Tradeoff (Stages 4–6)

> **الحالة**: 📐 مُقترَحة. جزء من `J-GNC-DESIGN-CLEARANCE`.
> **يعتمد على**: الطور 0, 1, 2. **يسبق**: 4, 5.
> **التصنيف**: `design_only` (توليد مكاسب). DAL B.
> **القاعدة الحاكمة**: Rule #115 الجديدة (التركيب يُحسّن ضد عقد صريح) + Rule #23 (لفّ `gain_synthesis`) + Rule #46 (جدولة) + Rule #38 (verdict صادق).
> **عقد العزل (§0.1 من الماستر)**: **لا تعديل لدالّة `synthesize_anchor` الحاليّة** — wrapper `synthesize_to_contract` جديد يستدعيها كما هي ويقيّم استشارياً. الكاتلوج/الـ live يبقى على الدالّة الأصليّة؛ الرفض fail-loud تحت `strict` فقط. golden CSVs bit-exact (Rule #20).

---

## 0. الهدف | Goal

اليوم `gain_synthesis.synthesize_anchor` يُحسّن ضد **ثوابت داخلية** (`_BW_FACTOR_CANDIDATES`). الهدف: يُحسّن ضد **`ControlRequirementsContract` صريح**، ويرفض fail-loud لو لم يحقّق العقد بدل قبول مكاسب صامتة. ثم إضافة **مقايضة التوجيه/التحكم** (المرحلة 6) الغائبة كـ stub.

---

## 1. تحويل التركيب من «رقم داخليّ» إلى «عقد» | Contract-Driven Synthesis

### 1.1 القائم (لا يُعاد كتابته — Rule #23)
`py_glue/m13_py/server/gain_synthesis.py::synthesize_anchor`:
- constrained optimizer فوق `_pid_cascade_controller` linearization
- moment budget محلّي `M_avail = q̄·S·d·|Cm_δ|·δmax`
- line-search على `_BW_FACTOR_CANDIDATES`
- قياس GM/PM عبر `_open_loop_for_backend`

### 1.2 التعديل
```
def synthesize_to_contract(characterization_point, contract) -> AnchorResult:
    # كما هو، لكن الهدف = العقد لا الثوابت:
    target_bw = contract.required_bw_rad_s.value        # بدل _BW_FACTOR_CANDIDATES
    gains = _existing_synthesize_anchor(..., target_bw=target_bw)
    gm, pm = _measure_margins(gains)                    # نفس _open_loop_for_backend
    meets = (gm >= contract.min_gain_margin_db.value and
             pm >= contract.min_phase_margin_deg.value)
    if not meets and contract_strict:
        raise SynthesisContractError(                    # Rule #13/#115 — لا قبول صامت
            f"anchor @ {point}: GM={gm:.1f}dB PM={pm:.0f}° لا يحقّق العقد "
            f"(GM≥{contract.min_gain_margin_db.value}, PM≥{contract.min_phase_margin_deg.value})")
    return AnchorResult(gains, gm, pm, meets_contract=meets)
```

**نقطة حرجة (Rule #110)**: `target_bw` من العقد يُستخدَم كـ **هدف تصميم** (design objective)، لا كـ evaluation threshold للحكم النهائي. القياس (GM/PM المُقاس) مستقلّ عن الهدف. الحكم «meets_contract» يقارن **المقيس** بالعقد. لا دائرية: الهدف يوجّه البحث، والعتبة تحكم على النتيجة، وهما منفصلان causally.

### 1.3 الجدولة (Rule #46) تبقى
التركيب لكل anchor عبر الشبكة → gain table مجدول (كما `GAIN_SCHEDULING_MASTER_PLAN`). كل anchor يحمل `meets_contract`؛ الجدول أخضر فقط لو كل anchors تحقّق (Rule #38).

---

## 2. مقايضة التوجيه/التحكم | Guidance–Control Tradeoff (Stage 6)

اليوم `_warnings.collect_guidance_time_constant_warnings` stub. التوسيع إلى **فحصين صلبين**:

### 2.1 فصل النطاق الزمنيّ (Zarchan/Nesline)
```
tau_guidance = LOS_filter_tau                # من guidance params
tau_control  = characterization_point.tau_af_s
ratio = tau_guidance / tau_control
passed = ratio >= contract.guidance_to_control_ratio_min.value   # ≥5
```
لو `ratio < 5` → التوجيه أسرع من الطيّار الآلي → عدم استقرار عمليّ (Nesline «لماذا تنهار المتحكمات الحديثة»). warning/block حسب strict.

### 2.2 الطلب مقابل السلطة (demanded vs achievable)
```
demanded_g  = contract.mission_demanded_g.value
achievable_g = characterization_point.n_max_achievable_g
passed = demanded_g <= achievable_g * SAFETY_FACTOR
```
يُغطّي الفجوة الموثّقة في `GAIN_SCHEDULING_MASTER_PLAN §3` (كانت stub — Rule #38).

**Endpoint**: `POST /api/design/gc-tradeoff/evaluate` → `GcTradeoffVerdict`.

---

## 3. الملفات | Files

| الملف | النوع | المحتوى |
|---|---|---|
| `py_glue/m13_py/server/gain_synthesis.py` | تعديل | `synthesize_to_contract` يلفّ `synthesize_anchor` (Rule #23) |
| `py_glue/m13_py/server/gc_tradeoff.py` | جديد | فصل النطاق + demanded-vs-achievable |
| `py_glue/m13_py/server/_warnings.py` | تعديل | ترقية stub إلى استدعاء `gc_tradeoff` |
| `py_glue/m13_py/server/app.py` | تعديل | endpoint tradeoff |
| `tools/gnc_design_campaign.py` | تعديل | يمرّر العقد إلى التركيب **كوضع advisory جديد**؛ المخرج الحاليّ دون تغيير افتراضاً (§0.1) |

**لا تعديل** لرياضيات `synthesize_anchor` الداخلية — فقط مصدر الهدف (Rule #23).

---

## 4. الاختبارات | Tests

| الاختبار | يثبت |
|---|---|
| `test_gain_synthesis.py::test_targets_contract_bw` | الهدف = `contract.required_bw`، لا `_BW_FACTOR_CANDIDATES` |
| `::test_rejects_when_margins_miss_contract` | GM/PM < العقد + strict → `SynthesisContractError` (Rule #115/#13) |
| `::test_schedule_green_only_all_anchors_meet` | anchor واحد يفشل → الجدول ليس أخضر (Rule #38) |
| `::test_bw_objective_vs_margin_eval_separated` | الهدف يوجّه، العتبة تحكم، A→B→A (Rule #110) |
| `test_gc_tradeoff.py::test_bandwidth_separation` | τ_g/τ_ap < 5 → fail (Nesline) |
| `::test_demanded_vs_achievable` | demanded > achievable → fail (يغلق stub §3) |
| `test_gnc_design_campaign` (تمديد) | الحملة تمرّر العقد وتُصنّف حسبه |

---

## 5. الشريحة الرأسية | Vertical Slice (Rule #5)

e2e: عقد (من الطور 2) → `synthesize_to_contract` لكل anchor → إمّا gain table كل anchoraته `meets_contract=true`، أو `SynthesisContractError` تسمّي الـ anchor الفاشل + الفجوة (GM/PM المقيس مقابل المطلوب). ثم `gc-tradeoff` يؤكّد فصل النطاق + السلطة.

---

## 6. بوابة القبول | Acceptance Gate

- ✅ التركيب يستهدف العقد لا الثوابت (Rule #115).
- ✅ يرفض fail-loud لو لم يحقّق العقد بدل قبول صامت (Rule #13/#38).
- ✅ الهدف والعتبة منفصلان causally — A→B→A أخضر (Rule #110).
- ✅ مقايضة التوجيه/التحكم فحص صلب لا stub (يغلق `GAIN_SCHEDULING_MASTER_PLAN §3`).
- ✅ صفر رياضيات جديدة في `synthesize_anchor` (Rule #23).
- ✅ `PENDING_PLAN.md` مُحدَّث (Rule #11).
