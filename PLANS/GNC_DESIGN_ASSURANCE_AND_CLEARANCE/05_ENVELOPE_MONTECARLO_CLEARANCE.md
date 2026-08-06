# الطور 4 — التخليص الغلافي و Monte-Carlo
# Phase 4 — Envelope + Monte-Carlo Clearance (Stage 7)

> **الحالة**: 📐 مُقترَحة. جزء من `J-GNC-DESIGN-CLEARANCE`.
> **يعتمد على**: الطور 0–3. **يسبق**: 5 (UI يعرضه).
> **التصنيف**: `design_only` (تحليل offline). DAL B.
> **القاعدة الحاكمة**: Rule #116 الجديدة (لا cleared من نقطة اسمية) + Rule #95 (reality-gap) + Rule #20 (حتمية seed) + Rule #38 (verdict صادق) + Rule #54 (CEP صيغة قياسية).
> **عقد العزل (§0.1 من الماستر)**: التخليص على endpoint/artifact جديد؛ `gnc_design_campaign` يُنتِج `ClearanceReport` **بالإضافة** إلى مخرجه الحاليّ لا بدلاً منه. لا تغيير لأيّ verdict قائم في الوضع الافتراضيّ `advisory`.

---

## 0. الهدف | Goal

اليوم `gnc_design_campaign` + Verify يحكمان من **نقاط اسمية**. الهدف: `ClearanceReport` يثبت أن الحلقة المغلقة تحقّق العقد في **أسوأ حالة عبر الغلاف** + **Monte-Carlo CEP** تحت التشتّت. أخضر فقط عند التخليص الكامل (Rule #116/#38).

---

## 1. خريطة الهوامش الغلافية | Envelope Margin Map

`py_glue/m13_py/server/clearance.py` (جديد):

```
def clear_envelope(characterization, contract, gain_table) -> List[EnvelopeMarginCell]:
    cells = []
    for point in characterization.grid:
        gains = interpolate_gain_table(gain_table, point)     # Rule #46
        gm, pm, bw = measure_closed_loop(point, gains)        # نفس stability_analyzer (Rule #23)
        cells.append(EnvelopeMarginCell(point, gm, pm, bw,
            meets_contract = gm >= contract.min_gain_margin_db.value
                         and pm >= contract.min_phase_margin_deg.value))
    return cells

worst_case = min(cells, key=lambda c: c.gain_margin_db)       # أسوأ نقطة تحكم
```

**إعادة استخدام (Rule #23)**: `measure_closed_loop` يلفّ `core_cpp/src/design/stability_analyzer.cpp` (bode/GM/PM القائم). لا رياضيات جديدة.

---

## 2. Monte-Carlo CEP | Dispersion Clearance

```
def monte_carlo_clear(run_request, *, n_runs, seed) -> ClearanceMonteCarloSummary:
    result = run_live_montecarlo_service(             # POST /api/runs/montecarlo
        run=run_request,
        n_runs=n_runs,
        base_seed=seed,
    )
    return ClearanceMonteCarloSummary(
        n_runs=result.n_runs,
        seed=seed,
        miss_mean_m=result.miss_mean_m,
        cep_m=result.miss_cep_bivariate_m,            # Schultz bivariate CEP
        worst_miss_m=result.miss_max_m)
```

**إعادة استخدام (Rule #23)**: يستهلك خدمة `/api/runs/montecarlo` الحية التي تعيد استخدام `run_sim` لكل trial، وتستعمل `_mc_cep.compute_schultz_bivariate_cep` لحساب CEP ثنائي المتغير. لا يوجد منفذ Monte-Carlo موازٍ داخل `core_cpp/src/design`.

> **CEP (Rule #54)**: الصيغة القياسية (نصف القطر الذي يحوي 50% من الإصابات)، لا تقريب. تُسجَّل في `KPI` registry باسمها الصحيح.

---

## 3. الحكم | Verdict

```
def build_clearance_report(...) -> ClearanceReport:
    per_req = [
        RequirementVerdict("gain_margin", contract.min_gain_margin_db.value,
            worst_case.gain_margin_db, worst_case.gain_margin_db >= ...),
        RequirementVerdict("phase_margin", ...),
        RequirementVerdict("cep", mission.success_radius_m, mc.cep_m, mc.cep_m <= ...),
        ...
    ]
    verdict = ("CLEARED" if all(r.passed for r in per_req)
               else "CLEARED_WITH_LIMITS" if only_soft else "NOT_CLEARED")
    return ClearanceReport(..., verdict=verdict,
        physical_validation_level="sim_6dof")        # Rule #95 — لا يُدّعى أعلى
```

> **Rule #110 (حرج)**: `mission.success_radius_m` هو `evaluation_threshold` للـ CEP — **يُمنَع** أن يدخل الـ plant أو ينهي المحاكاة (الحادثة المؤسِّسة لـ Rule #110). سطح الإنهاء الفيزيائيّ منفصل عن حدّ القبول. CPA يُقاس مستقلاً.

> **Rule #95 (reality-gap)**: `verdict=CLEARED` يعني **sim-cleared rung 1** فقط. لا يُدّعى flight-cleared قبل HIL/flight. الواجهة (الطور 5) تعرض الدرجة صراحةً.

---

## 4. الملفات | Files

| الملف | النوع | المحتوى |
|---|---|---|
| `py_glue/m13_py/server/clearance.py` | جديد | envelope map + MC + build report (لفّ القائم) |
| `py_glue/m13_py/server/app.py` | تعديل | `POST /api/design/clearance/run` → `ClearanceReport` |
| `tools/gnc_design_campaign.py` | تعديل | يُنتِج `ClearanceReport` **بالإضافة إلى** المخرج الاسميّ الحاليّ (advisory §0.1) |
| `docs/system/KPI_REGISTRY` (أينما هو) | تعديل | CEP بصيغته القياسية (Rule #54) |
| `web/src/api/designAssurance.ts` | تعديل | client |

---

## 5. الاختبارات | Tests

| الاختبار | يثبت |
|---|---|
| `test_clearance.py::test_worst_case_not_nominal` | الحكم من أسوأ نقطة لا من الاسمية (Rule #116) |
| `::test_mc_deterministic_seed` | نفس seed → نفس CEP (Rule #20) |
| `::test_cep_standard_formula` | CEP = نصف قطر 50% مُتحقَّق ضد توزيع معروف (Rule #54) |
| `::test_green_only_when_cleared` | نقطة واحدة تفشل العقد → NOT_CLEARED (Rule #38) |
| `::test_success_radius_not_terminate` | `success_radius_m` لا ينهي المحاكاة (Rule #110) |
| `::test_validation_level_sim_only` | verdict يحمل `sim_6dof` لا أعلى (Rule #95) |
| `::test_reuses_stability_analyzer` | GM/PM تطابق `stability_analyzer` (Rule #23) |

---

## 6. الشريحة الرأسية | Vertical Slice (Rule #5)

e2e: مركبة موقّعة + مهمة + gain table (من الطور 3) → `POST /api/design/clearance/run` → `ClearanceReport` بخريطة هوامش غير فارغة + MC CEP + verdict. حالتان: توليفة جيدة → CLEARED؛ توليفة بأسوأ-نقطة سيئة → NOT_CLEARED تسمّي النقطة والبند.

---

## 7. بوابة القبول | Acceptance Gate

- ✅ الحكم من worst-case غلافي + MC، لا نقطة اسمية (Rule #116).
- ✅ MC حتميّ بـ seed ثابت (Rule #20).
- ✅ CEP بصيغة قياسية مُتحقَّقة (Rule #54).
- ✅ أخضر فقط عند التخليص الكامل (Rule #38).
- ✅ `success_radius_m` لا يدخل الـ plant/الإنهاء (Rule #110).
- ✅ verdict يحمل `sim_6dof` صراحةً (Rule #95).
- ✅ صفر رياضيات جديدة (Rule #23 — يلفّ `stability_analyzer` + `ClosedLoopRunner`).
- ✅ `PENDING_PLAN.md` مُحدَّث (Rule #11).
