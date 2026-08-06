# خطة: تقرير طيران PDF + بصريات تشتّت مونت-كارلو + إحياء لوحات التقرير
# Flight-Report PDF + Monte-Carlo Dispersion Visuals + Reviving RunReportPanels — Full Plan

> **الحالة**: ✅ مغلق — J-REPORT-DISP (2026-07-06).
> **المُعرِّف المقترح للجلسة**: `J-REPORT-DISP`
> **المصدر**: تحليل الفجوة مقابل `6DOF_v2_130` (`report_generator.py` 13-صفحة PDF عربي + `analyze_results.py::MonteCarloAnalyzer` + `interactive_viewer.py`). **لا نسخ كود** — نقلّد بنية «أيّ صفحات/مقاييس» فقط ونعيد استخدام أنماط JIHAD القائمة.
> **الإطار الصادق (Rule #38)**: واجهة GNC عندك **أغنى** من المرجع في العرض الحيّ (Live Lab: 13 Plotly overlay + مصفوفة ~40 مقياس + 8 مقاييس قبول + 3D + تشخيص المتحكم + صحّة الملاحة). هذه الخطة تُغلق **ثلاث فجوات محدّدة** فقط، لا تعيد بناء ما هو موجود.

---

## 0. الملخص التنفيذي | Executive Summary

ثلاثة أعمال مستقلّة (تُنفَّذ بأي ترتيب)، كلّها تُغلق فجوات حقيقية دون تكرار ما هو موجود:

| العمل | الفجوة التي يُغلقها | الجهد | الاعتماد |
|---|---|---|---|
| **A — بصريات تشتّت MC** في `GncMonteCarloPanel.vue` | لا scatter/ellipse/histogram/جدول إحصاء — KPIs فقط | **منخفض** | **صفر backend** — البيانات على السلك أصلاً (`impact_xy_m`, `per_run_miss_m`, `miss_cep_bivariate_m`) |
| **B — إحياء + توسيع `RunReportPanels.vue`** | مبني لكن **غير مركّب في أي مكان** (dead code) + ينقصه تاريخ الدفع الزمني/جدول المراحل/مرجع vacuum-range | متوسط | mount + توسيع عرض |
| **C — تقرير طيران PDF خادمي** (عربي) | **لا تقرير مطبوع/قابل للأرشفة** إطلاقاً | متوسط-عالٍ | يقلّد نمط `datasheet_pdf.py` القائم |

**اكتشافان حاسمان يبسّطان الخطة**:
1. بيانات تشتّت MC **كاملة على السلك**: `MonteCarloResponse.impact_xy_m` (لكل trial `[Δnorth, Δeast]` target-centered في إطار NED، `schemas.py:9395`) + `per_run_miss_m` (`:9413`) + `miss_cep_bivariate_m` (Schultz، `:9376`) + `miss_radial_p50_m` + bootstrap CI. فالعمل A **عرض بحت** (Rule #16 — المستهلِك ناقص، لا الـ backend).
2. **تصدير PDF خادمي نمط مُثبَت**: `datasheet_pdf.py` + `comparison_pdf.py` + `rocket_compare_pdf.py` تستخدم ReportLab + `StreamingResponse` + **canonical-SHA** (تجزئة payload المصدر لا bytes الـ PDF، لأنّ ReportLab يحقن timestamps) + رأس `X-*-SHA256`. حظر PDF يخصّ **العميل فقط** (`jspdf/pdfmake/html2pdf` ممنوعة في `cert_pack_view.spec.ts`) — الخادم مسموح.

**ما لن نفعله**: لا نقل `interactive_viewer.py` (تجاوزه Live Lab)؛ لا PDF في المتصفّح (محظور)؛ لا نكرّر مخطّطات Live Lab الـ13.

---

## 1. الفجوة الدقيقة | Precise Gap (reference → your GNC UI)

| بيان المرجع | موضعه في المرجع | حالته عندك | يُعالَج في |
|---|---|---|---|
| scatter نقاط الإصابة + CEP ellipse + histogram + جدول إحصاء لكل متغيّر (mean/std/SE/quartiles) + تشتّت كواتيرنيون زاوي | `analyze_results.py::MonteCarloAnalyzer`, `_plot_impact_ellipse`, `_compute_ned_impact_metrics` (CEP50/90) | `GncMonteCarloPanel` KPIs فقط؛ الخريطة دائرة CEP واحدة | **A** |
| الحسّاس المقاس-مع-الانحياز مقابل الحقيقة + قيم الانحياز المحقونة | `report_generator._page_gforce_sensors` + summary «SENSOR BIASES» | صحّة المرشّح فقط (P-trace/χ²)، لا overlay خام | **B/C** |
| النبض التراكمي vs الزمن، تدفّق الكتلة vs الزمن، **جدول لكل مرحلة** (burnout+propellant)، المرحلة النشطة vs الزمن | `_page_thrust_curve`, `_page_atmospheric_data` | سكالارات فقط + `ThrustCurveChart` | **B/C** |
| مراجع تحليلية: vacuum range + max vacuum range (45°) | `_build_summary_text` | غائبة | **B/C** |
| أطر ECEF + FUR (Forward-Up-Right) | `_page_velocity` (ECEF), `_page_fur_frame_data` | NED فقط | **C** (اختياري) |
| معدّل المدى الأرضي، الارتفاع الجيوديسي vs الزمن، سرعة الصوت vs الارتفاع، مرحلة الطيران vs الزمن (خط زمني) | صفحات متعددة | متفرّقة/غائبة | **C** |
| تقرير PDF مطبوع (عربي، 13 صفحة) | `report_generator.py` | **لا PDF** | **C** |

> **تمكين**: `gnc_trace[]` عندك يحمل **أعمق** مما يعرضه المرجع (nav covariance/innovation، LQR ‖K‖، MPC residuals، الحسّاس measured + truth، actuator cmd vs actual). معظم النواقص **موجود في السلك وغير معروض** — فالإغلاق عرض/تجميع، لا حساب جديد.

---

## 2. العمل A — بصريات تشتّت مونت-كارلو (Frontend فقط)

### القرار المعماري
البيانات على السلك (`MonteCarloResponse`). Plotly مُحمَّل ديناميكياً أصلاً (`web/src/lib/plotly-loader.ts`). فالعمل = إضافة بصريات إلى `GncMonteCarloPanel.vue` (أو مكوّن ابن `McDispersionPlots.vue` — Rule #23) تُستهلَك `impact_xy_m` + `per_run_miss_m`. **صفر تعديل backend** (Rule #16: المستهلِك هو الناقص).

### المخرجات (كلّها تُخفى ذاتياً عند غياب البيانات — Rule #36 لا صفر مُختلَق)
1. **Scatter نقاط الإصابة**: نقطة لكل trial من `impact_xy_m` (Δeast محور-x، Δnorth محور-y)، نقطة الهدف في الأصل، centroid مميّز.
2. **CEP ellipse**: بيضاوي 50% من تحليل التغاير الثنائي لِـ `impact_xy_m` (نفس أساس `miss_cep_bivariate_m` Schultz)؛ رسم كل من p50 (تجريبي) + bivariate (بارامتري) للتمييز bias مقابل dispersion.
3. **Histogram** لِـ `per_run_miss_m` مع خطوط median (p50) + CI (bootstrap).
4. **جدول إحصاء لكل متغيّر**: mean/std/SE/q25/q75/min/max — يُحسَب في TS من المتّجهات المتاحة (miss + أيّ متّجهات تشتّت أخرى تُصدَّر). (توسيع اختياري: طلب متّجهات أكثر من الخادم عند الحاجة — Phase A.2.)
5. **مؤشّر عدم اليقين**: عرض CI + `n_valid/n_runs` بصرياً (موجود جزئياً) + شارة «small-N» عند `n_valid<20` (Zarchan Ch.4 — Rule #36).

### الاختبارات (Rule #59 + #57 frontend-adversarial)
- mount test: مع `impact_xy_m` واقعي → scatter+ellipse يُرسمان؛ مع `None` entries → تُتجاهل (لا تحطّم)؛ مع `n_valid<2` → ellipse تختفي، رسالة صادقة.
- helper الإحصاء له اختبار وحدة (mean/std/quartiles) + حالات NaN/فارغ (Rule #57).

---

## 3. العمل B — إحياء + توسيع `RunReportPanels.vue`

### الحقيقة
المكوّن **مبنيّ** (`web/src/components/verify/RunReportPanels.vue`، 460 سطراً، 10 أقسام: envelope/gLoad/wind/spin/acceptance/ablation/aero/propulsion/seeker/rcs) لكن **لا شيء يستورده** — dead code (`MOCK_DEBT::stage4-review-report-panels-removed-by-live-refactor` يدّعي إغلاقاً عبر `SimWizardLayout.vue` لكنه لا يستورده فعلاً). كلّ قسم يُخفى ذاتياً عند `null` (Rule #36 مُطبَّق أصلاً).

### الخطوات
1. **التركيب (Rule #16)**: استيراد + عرض `RunReportPanels` في مسار مرئي (Stage 4 Cinema review sidebar أو Stage 5 `Page55Review.vue`)، وإغلاق قيد MOCK_DEBT الكاذب (Rule #38 — الادّعاء الحالي غير صحيح).
2. **توسيع الأقسام الناقصة من المرجع** (تُستهلَك من `RunResponse` + `gnc_trace`، تُخفى عند الغياب):
   - **Propulsion**: مخطّطات النبض التراكمي vs الزمن + تدفّق الكتلة vs الزمن (من `history[].mass_flow` + تكامل الدفع)، + **جدول لكل مرحلة** (burnout time + propellant لكل stage).
   - **مرجع vacuum-range**: بطاقة تعرض `v_max²·sin(2·pitch)/g` و`v_max²/g` (45° الأمثل) بجانب المدى الفعلي كمعيار عقلانية (تُعلَّم `EstimateBadge` — Rule #34).
   - **Sensor truth-vs-measured** (اختياري): overlay مصغّر من `gnc_trace[].nav.accel_body` (measured) مقابل truth، + عرض الانحياز المحقون من صدى fault-injection.
3. **زرّ تصدير**: «Export flight report (PDF)» يستدعي endpoint العمل C.

### الاختبارات
- mount test: كل قسم يظهر عند توفّر sidecar ويختفي عند `null` (Rule #36) — بما فيها الأقسام الجديدة.
- تركيب القسم الجديد لا يكسر الأقسام العشرة القائمة (Rule #20 — لا انحدار بصري).

---

## 4. العمل C — تقرير طيران PDF خادمي (عربي)

### القرار المعماري (يقلّد `datasheet_pdf.py` بدقّة)
- **الموضع**: endpoint خادمي جديد `py_glue/m13_py/server/flight_report_pdf.py` بادئة `/api/runs` → `POST /api/runs/report.pdf` (يأخذ `RunResponse`/`run_id`) → `StreamingResponse(application/pdf)` + `Content-Disposition` + رأس `X-Flight-Report-SHA256`.
- **الحتمية (Rule #20/#67)**: bytes الـ PDF ليست bit-stable (timestamps مضمَّنة)؛ لذا **canonical-SHA على payload المصدر** (JSON مُرتَّب المفاتيح) — نفس نمط `datasheet_pdf.render_datasheet_pdf`. الرأس يردّ SHA لإعادة الاشتقاق.
- **الرسم**: `matplotlib` PdfPages (مثل المرجع — الرسوم تُهيمن) مع دعم خط عربي (`arabic_reshaper` + `python-bidi`، أو Noto Naskh) — **مكتبة design/server، لا تدخل أي flight binary** (Rule #6 `design_only`). matplotlib مُستخدَم أصلاً في `tools/`/`tests/` (نرقّيها لتبعية تقرير خادمية موثّقة).
- **مصدر البيانات الوحيد (Rule #36/#51)**: `RunResponse` + `gnc_trace[]` فقط — لا حساب فيزيائي مكرّر في مولّد الـ PDF (طبقة عرض بحتة، مثل `datasheet_pdf` فوق `ProductCard`).
- **الحيازة (Rule #67/#88)**: صفحة غلاف تختم: vehicle id + signed hash + catalog snapshot SHA + الـ profile الجوّي المستخدم + إصدار الـ binary + `canonical_sha256`.

### الصفحات (مستوحاة من المرجع، مُغذّاة من بيانات JIHAD)
غلاف+ملخّص (المقاييس الرئيسية + الحيازة) · Trajectory (altitude/range/Mach/q vs t + 3D) · Velocity (NED؛ ECEF اختياري) · Attitude (euler + rates + AoA/β) · Forces & Mass · Moments & Control (moments + fin authority + saturation) · G-Force & Sensors (total/axial/lateral + measured-vs-truth) · Atmospheric & Multi-Stage (sound-speed، active-stage timeline) · Geographic (ground track lat/lon) · Ground Range (+range-rate) · Thrust Curve (thrust + mass-flow + cumulative impulse + per-stage) · Acceptance (8 مقاييس + PASS/FAIL) · Diagnostics (nav covariance/innovation، controller residuals من `gnc_trace`).

### الاختبارات
- `test_flight_report_pdf.py`: الـ endpoint يُرجِع `application/pdf` غير فارغ؛ رأس SHA يطابق canonical-SHA لِـ payload؛ 404 على run غير موجود؛ تشغيل بلا sidecar معيّن → الصفحة تُحذف لا تُختلَق (Rule #36).
- Rule #59: اختبار للـ canonical-SHA (نفس payload → نفس SHA رغم اختلاف bytes الـ PDF).

---

## 5. الملفات المتأثّرة | Affected Files

| ملف | إنشاء/تعديل | العمل |
|---|---|---|
| `web/src/components/gnc/GncMonteCarloPanel.vue` (+ `McDispersionPlots.vue`) | تعديل/إنشاء | A — scatter/ellipse/histogram/جدول |
| `web/src/components/gnc/__tests__/mc_dispersion*.spec.ts` | إنشاء | A — اختبارات |
| `web/src/components/verify/RunReportPanels.vue` | تعديل | B — أقسام جديدة + زرّ export |
| `web/src/views/stage4|stage5/*` (mount point) | تعديل | B — التركيب (Rule #16) |
| `web/src/api/*` + `types` + `i18n/messages.ts` | تعديل | A/B/C — أنواع + نصوص + استدعاء endpoint |
| `py_glue/m13_py/server/flight_report_pdf.py` | إنشاء | C — endpoint PDF |
| `py_glue/m13_py/server/app.py` | تعديل | C — تسجيل الـ router |
| `py_glue/m13_py/tools|server/requirements*` | تعديل | C — matplotlib + arabic_reshaper + python-bidi (design/server) |
| `py_glue/tests/test_flight_report_pdf.py` | إنشاء | C — اختبارات |
| `docs/system/{MOCK_DEBT,UI_RUNTIME_REACH,SRS}.yaml`, `PROVENANCE.md`, `PENDING_PLAN.md` | تعديل | إغلاق قيد dead-code + reach + provenance + Rule #11 |

---

## 6. المخاطر والقيود | Risks

1. **تبعية matplotlib/عربي على الخادم** (C): `design_only`، لا تدخل flight binary (Rule #6). مثبّتة الإصدار. الخط العربي يحتاج fallback (Noto Naskh مُضمَّن أو `arabic_reshaper`).
2. **حتمية الـ PDF** (Rule #20): bytes غير مستقرّة → canonical-SHA على المصدر (نمط datasheet_pdf مُثبَت).
3. **ادّعاء MOCK_DEBT الكاذب** (B): القيد الحالي يدّعي أنّ `RunReportPanels` مركّب — يجب تصحيحه صراحةً (Rule #38) لا تجاهله.
4. **جدول الإحصاء لكل متغيّر** (A): يحتاج متّجهات لكل متغيّر؛ اليوم `per_run_miss_m` + `impact_xy_m` فقط. الإحصاء الأوسع = توسيع اختياري (Phase A.2) بطلب متّجهات إضافية — لا نختلق (Rule #36).
5. **صدق المراجع التحليلية** (B): vacuum-range تقدير مثالي — يُعلَّم `EstimateBadge`/`ESTIMATE` (Rule #34)، ليس تنبّؤاً.

---

## 7. معايير القبول | Acceptance Gate (Rule #11/#16/#36/#38)

- [x] **A**: `GncMonteCarloPanel` يعرض scatter + CEP ellipse + histogram + شارة small-N؛ تُخفى عند `n_valid<2` برسالة صادقة؛ اختبارات mount + helper خضراء؛ صفر تعديل backend.
- [x] **B**: `RunReportPanels` **مركّب ومرئي** في مسار فعلي؛ الأقسام الجديدة (propulsion time-histories + per-stage + vacuum-ref) تظهر/تختفي بصدق؛ قيد MOCK_DEBT الكاذب مُصحَّح.
- [x] **C**: `POST /api/runs/report.pdf` يُرجِع PDF عربياً غير فارغ؛ canonical-SHA في الرأس؛ الصفحات تُحذف عند غياب sidecar (لا اختلاق)؛ الحيازة مختومة على الغلاف.
- [x] السجلّات محدّثة (MOCK_DEBT/UI_RUNTIME_REACH/SRS/PROVENANCE) + `PENDING_PLAN.md` (Rule #11).
- [x] صفر انحدار على Live Lab + الأقسام العشرة القائمة (Rule #20).

---

## 8. المراجع | References

1. **RAND R-234 / MIL-STD-1235** — تعريف CEP الكلاسيكي (bivariate-Gaussian 50%).
2. **Schultz (1987)** — تبسيط `CEP ≈ 0.589·(σ_x+σ_y)` (مُطبَّق في `miss_cep_bivariate_m`).
3. **Efron & Tibshirani (1993)** — bootstrap CI (مُطبَّق في `miss_radial_p50_ci_*`).
4. **Zarchan, *Tactical and Strategic Missile Guidance*** Ch.4/Ch.7 — عتبة N≥20 + تحليل miss-dispersion.
5. أنماط JIHAD القائمة: `datasheet_pdf.py`, `comparison_pdf.py`, `rocket_compare_pdf.py` (ReportLab + canonical-SHA + StreamingResponse).

> **توافق**: العمل A عرض بحت فوق حقول `MonteCarloResponse` القائمة. العمل B يُحيي مكوّناً مبنيّاً. العمل C يقلّد نمط PDF خادمي مُثبَت (design_only). لا سطر منقول من كود المرجع؛ فقط بنية «أيّ صفحات/مقاييس تُدرَج».
