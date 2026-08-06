# الطور 5 — العمود الفقري في الواجهة + القواعد + الإغلاق
# Phase 5 — UI Design-Assurance Spine + Rules + Closure

> **الحالة**: 📐 مُقترَحة. جزء من `J-GNC-DESIGN-CLEARANCE`.
> **يعتمد على**: الطور 0–4 (كل الـ backend جاهز — Rule #1). **يُغلِق**: السلسلة.
> **التصنيف**: `design_only` (UI). DAL B (تعرض قرارات DAL B).
> **القاعدة الحاكمة**: Rule #106 (co-location) + Rule #114 الجديدة (ordering) + Rule #103 (mode-invariant surface) + Rule #94 (decision support) + Rule #113 (catalog→UI reach).
> **عقد العزل (§0.1 من الماستر)**: العمود الفقري **view جديد منفصل** (`DesignAssuranceView`). في الوضع الافتراضيّ `advisory`، `GncFlowView` يبقى كما هو عدا **badge استشاريّ** لا يقفل شيئاً؛ قفل `GncControlCard` ودمج `design-studio` كبوابة يعملان تحت `strict` فقط.

---

## 0. الهدف | Goal

جزآن:
1. **العمود الفقري (Design-Assurance Spine)**: تحويل لوحة GNC المسطّحة إلى **تدفّق مرتّب ذي بوابة**: توصيف ← عقد ← قابلية ← تركيب ← تخليص، يبوّب الدخول إلى الضبط ودمج أدوات `design-studio` (إغلاق Rule #106).
2. **تأسيس القواعد #114–#116** + CI gates + الإغلاق.

---

## 1. العمود الفقري في الواجهة | The Spine

### 1.1 السطح الجديد بين المهمة والـ GNC
`web/src/views/stage3/DesignAssuranceView.vue` (جديد) على `/stage/gnc/design-assurance` — يسبق `live-lab` في الترتيب:

```
Mission → [Design Assurance] → GNC Live-Lab (control tuning) → Simulate → Verify
              ↑ جديد: يبوّب الدخول
```

يعرض **تدفّقاً مرتّباً ذا حكم** (لا لوحة مسطّحة):

```mermaid
flowchart LR
    C["① Characterize<br/>ω_af·achievable-g·static margin"] --> R["② Requirements<br/>العقد مُوسَّم المصدر"]
    R --> F{"③ Flyability<br/>PASS/MARGINAL/FAIL"}
    F -->|PASS| T["④ Synthesize<br/>مكاسب تحقّق العقد"]
    T --> CL["⑤ Clearance<br/>envelope + MC CEP"]
    CL --> V["✓ CLEARED → افتح التحكم"]
    F -->|FAIL strict| X["مغلق · السبب مُسمّى"]
```

### 1.2 بطاقات مُعاد استخدامها (Rule #23) لا جديدة
البطاقات موجودة — نرتّبها في العمود لا نكتبها:
- `GncDesignEnvelopePanel` → خطوة ① (achievable-g + ω_af)
- بطاقة عقد جديدة صغيرة `DesignRequirementsCard.vue` → خطوة ② (تعرض كل `RequirementField` + `source` badge — Rule #88)
- `FlyabilityGateCard.vue` جديدة → خطوة ③ (verdict + البنود)
- `GncGainSchedulePanel` → خطوة ④
- `GncStabilityMarginsCard` + `GncMonteCarloPanel` → خطوة ⑤ (خريطة هوامش + CEP)

### 1.3 التبويب (Rule #114)
- `GncControlCard` (الضبط) **مُقفَل** حتى flyability = PASS (strict) — بوابة بصريّة + منطقيّة.
- في sandbox (R7.34): يُفتَح مع banner أحمر لو FAIL (حرّية الاستكشاف).
- الحالة مُوسَّمة هوية ثابتة عبر الأوضاع (Rule #103 — لا سطح مختلف لكل mode).

### 1.4 دمج Design Studio (إغلاق Rule #106)
أدوات `web/src/views/design-studio/*` (ArxIdentifier, HinfWeights, Eigenstructure, Ltr, BalancedTruncation, WordLength) — تُدمَج كـ **drawer/panel داخل العمود** تقرأ المسودّة النشطة (`useVehicleStore`/`useGncStore`)، لا route منعزل يقرأ plant افتراضيّ. المسار المنعزل يبقى ثانوياً (Rule #106).

---

## 2. عرض المصدر والدرجة (Rule #88/#95/#113)

- كل `RequirementField` يعرض `source` badge: `MIL` / `airframe` / `override` بجانب القيمة (Rule #88 disclosure proximity).
- `ClearanceReport.verdict` يعرض `physical_validation_level = sim_6dof` صراحةً — «مُخلَّص محاكاةً (rung 1)»، لا «مُخلَّص للطيران» (Rule #95).
- كل رقم من backend (Rule #1/#3)؛ لا حساب في الواجهة (Rule #57).

---

## 3. القواعد الجديدة | New Rules (تُؤسَّس في `AGENTS.md`)

### Rule #114 — Design-Assurance Ordering Discipline
> **«لا يُعتمَد متحكم لمركبة معيّنة قبل تسلسل مُرتَّب: صِف الهيكل ← اشتقّ عقد متطلبات ← بوّب القابلية للطيران ← ركّب لتحقيق العقد ← خلّص عبر الغلاف. الترتيب بوابة إلزامية لا اختيار؛ لوحة مسطّحة تعرض التحليل كقرين للضبط = F114.»**
- الحارس: `DesignAssuranceView` ordering + flyability gate يقفل `GncControlCard` (strict) + `test_design_assurance_ordering.spec.ts`.
- F114: analysis-as-peer-not-gate.

### Rule #115 — Requirements-Contract-Driven Synthesis
> **«كل تركيب متحكم في DAL ≥ B يُحسّن ضد `ControlRequirementsContract` صريح مُوسَّم المصدر، ويرفض fail-loud لو لم يحقّقه؛ يُمنَع التحسين ضد ثوابت داخلية مجهولة المصدر أو قبول مكاسب لا تحقّق العقد صامتاً.»**
- الحارس: `synthesize_to_contract` + `SynthesisContractError` + `test_gain_synthesis::test_rejects_when_margins_miss_contract`.
- F115: silent-gain-acceptance / magic-internal-target.

### Rule #116 — Envelope Clearance Discipline
> **«لا verdict ‹cleared› من نقطة اسمية؛ يجب worst-case عبر الغلاف + Monte-Carlo CEP حتميّة، مع `physical_validation_level` صريح. أخضر من تشغيل اسميّ واحد = F116.»**
- الحارس: `clear_envelope` worst-case + `monte_carlo_clear` + `test_clearance::test_worst_case_not_nominal`.
- F116: nominal-point-clearance.

**إجراء التأسيس** (لكل قاعدة، حسب `AGENTS.md §0`):
1. أنشئ الملف السلطوي `docs/system/RULES/rule_NN_*.md` مباشرةً.
2. حدّث `_MANIFEST.txt` و`_CONTEXT_MAP.yaml` و`_PRINCIPLES.yaml`
   و`_ENFORCEMENT.yaml`.
3. شغّل `python3 tools/build_rules_index.py --write`.
4. شغّل بوابات فهرس القواعد والتغطية قبل الإغلاق.

---

## 4. بوابات CI | CI Gates (Rule #59 — test-the-tester لكلٍّ)

| البوابة | الأداة | يمنع |
|---|---|---|
| Design-assurance ordering | `tools/check_design_assurance_ordering.py` | Rule #114 — control مفتوح قبل flyability |
| Contract source completeness | `tools/check_requirements_contract.py` | Rule #115/#37 — حقل بلا `source` |
| Envelope clearance present | `tools/check_clearance_envelope.py` | Rule #116 — verdict من نقطة اسمية |
| Semantic role (تمديد) | `tools/check_semantic_role_flow.py` | Rule #110 — عتبة عقد تدخل plant |
| Schema parity (تمديد) | parity gate القائم | Rule #14 — الـ 3 artifacts |

كل بوابة لها اختبارها (`tools/tests/test_check_*.py`) — Rule #59.

---

## 5. الملفات | Files

| الملف | النوع |
|---|---|
| `web/src/views/stage3/DesignAssuranceView.vue` | جديد |
| `web/src/components/gnc/DesignRequirementsCard.vue` | جديد |
| `web/src/components/gnc/FlyabilityGateCard.vue` | جديد |
| `web/src/router/index.ts` | تعديل (route + ordering guard) |
| `web/src/views/stage3/GncFlowView.vue` | تعديل (قفل control حتى PASS) |
| `web/src/views/design-studio/*` | تعديل (دمج كـ drawer — Rule #106) |
| `AGENTS.md` | تعديل (Rules #114–#116) |
| `tools/check_design_assurance_ordering.py` + `check_requirements_contract.py` + `check_clearance_envelope.py` | جديد |
| `tools/tests/test_check_*.py` | جديد (Rule #59) |
| `.github/workflows/test.yml` | تعديل (البوابات blocking) |

---

## 6. الاختبارات | Tests

| الاختبار | يثبت |
|---|---|
| `DesignAssuranceView.spec.ts::test_ordered_flow` | التدفّق مرتّب لا مسطّح (Rule #114) |
| `::test_control_locked_until_pass` | `GncControlCard` مقفل حتى flyability PASS (strict) |
| `::test_source_badges_visible` | كل `RequirementField` يعرض مصدره (Rule #88) |
| `::test_validation_level_shown` | verdict يعرض `sim_6dof` (Rule #95) |
| `FlyabilityGateCard.spec.ts` | verdict + بنود + سبب الفشل مُسمّى |
| `test_check_design_assurance_ordering.py` | البوابة تمسك control-before-flyability (Rule #59) |
| Design-studio co-location spec | الأداة تُفتَح من العمود + تقرأ المسودّة النشطة (Rule #106) |

---

## 7. الشريحة الرأسية الكبرى | Grand Vertical Slice (Rule #5)

e2e كامل من الطرف إلى الطرف: مركبة موقّعة → مهمة → `/stage/gnc/design-assurance` → توصيف يظهر → عقد بمصادره → flyability PASS يفتح التحكم (أو FAIL يقفله ويسمّي السبب) → تركيب يحقّق العقد → تخليص CLEARED (sim_6dof) → يُسمَح Lock. حالة non-default (مهمة تتجاوز السلطة) تُظهِر السلسلة تمنع الاعتماد بصوت.

---

## 8. بوابة القبول الكلّية للسلسلة | Series-Level Acceptance Gate

- ✅ العمود الفقري يبوّب الدخول إلى الضبط (Rule #114).
- ✅ أدوات Design Studio مدمجة في سطح القرار وتقرأ المسودّة النشطة (Rule #106).
- ✅ Rules #114–#116 مُؤسَّسة + مُولَّدة عبر `build_rules_index.py`.
- ✅ كل CI gate جديد له اختباره (Rule #59).
- ✅ الشريحة الرأسية الكبرى خضراء e2e (Rule #5).
- ✅ `vue-tsc --noEmit` نظيف؛ parity gates خضراء (Rule #14).

---

## 9. الإغلاق | Closure (Rule #11)

عند خضرة كل الأطوار:
1. `AGENTS.md`: Rules #114–#116 + سطر إغلاق `J-GNC-DESIGN-CLEARANCE` في الرأس.
2. `PROGRESS.md`: session log كامل.
3. `PENDING_PLAN.md`: نقل السلسلة من pending إلى closed.
4. `00_MASTER_PLAN.md`: حالة كل طور من 📐 إلى ✅.
5. `docs/system/MOCK_DEBT.yaml`: إغلاق `gain-scheduling §3 stub` + أي دَين مؤقّت أُنشئ.
6. Maturity Matrix (`AGENTS.md §6.3`) إن انطبق.

---

## 10. ما بعد السلسلة | Follow-ups (خارج النطاق)

- **دمج المسار المرجعي (feedforward)**: ربط `reference_trajectory.py` كهدف تعقّب في `ClearanceReport` (§6 من الماستر) — سلسلة منفصلة.
- **الصعود في سُلَّم الواقع (Rule #95)**: HIL-bench margins (rung 2) → sub-scale (rung 3).
- **μ-analysis / structured singular value**: تخليص متانة مُتقدّم (COFCLUO) — توسعة لاحقة للطور 4.
