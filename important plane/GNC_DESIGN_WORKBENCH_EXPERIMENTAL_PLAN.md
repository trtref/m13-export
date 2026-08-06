# خطة مهمة — منضدة تصميم GNC التجريبية المعزولة

> **الحالة:** خطة تنفيذ مقترحة، لم يبدأ تنفيذها بعد.
> **التاريخ:** 2026-07-27.
> **المعرّف المقترح:** `J-GNC-DESIGN-WORKBENCH`.
> **التصنيف:** `design_only` بالكامل.
> **الموضع في الرحلة:** واجهة اختيارية جديدة بين المهمة وواجهة GNC الحالية.
> **القرار الحاكم:** المنضدة أداة استكشاف وتصميم ومقارنة فقط. مخرجاتها ليست
> مدخلات مطلوبة للـGNC، ولا تمنع الوصول إليه، ولا تحتاج توقيعاً أو اعتماداً،
> ولا تكتب إلى إعدادات التشغيل أو جداول المكاسب الفعلية.

---

## 0. القرار المختصر

ننشئ واجهة جديدة مستقلة:

```text
Vehicle → Mission → [GNC Design Workbench — optional] → GNC Live Lab
```

على المسار المقترح:

```text
/stage/gnc/design-workbench
```

وتستخدم فعلياً:

```text
py_glue/m13_py/server/local_plant_factory.py
py_glue/m13_py/server/gain_synthesis.py
```

لكن ضمن سلسلة تصميم معزولة:

```text
مركبة أو مسودة + شرط طيران
        ↓
نموذج خطي محلي
        ↓
تجربة تركيب مكاسب
        ↓
رسوم ومقارنات وتشخيصات
        ↓
DesignStudyResult (للعرض/التصدير فقط)
```

لا يوجد في هذه الخطة:

- توقيع أو اعتماد أو Lock أو Burn.
- بوابة تمنع الدخول إلى GNC.
- تعديل لـ`RunRequest`.
- تعديل لـ`GncControlCard`.
- كتابة إلى `recommended_gnc` أو كاتلوج الصاروخ.
- استبدال جدول المكاسب الذي يستهلكه runtime.
- تحميل مخرجات المنضدة إلى firmware أو flight archive.
- ادعاء `CLEARED` أو `flight-ready`.
- طور `strict` أو Cutover.

---

## 1. لماذا هذه الخطة مستقلة؟

المشروع يملك أداتين كبيرتين لهما اختبارات ورياضيات مفيدة، لكنهما لا تصلان
اليوم إلى مستخدم فعلي:

1. `local_plant_factory` يبني نموذجاً خطياً محلياً للمركبة عند
   `(Mach, altitude)`.
2. `gain_synthesis` يستخدم ذلك النموذج لتوليد مكاسب PID مجدولة وفحص قيودها.

ربطهما مباشرة بمسار GNC التشغيلي الآن سيكون سابقاً لأوانه؛ فالمنظومة لم تُختبر
بعد كرحلة مستخدم كاملة، وأدوات تفسير الفشل والمقارنة والحساسية ما زالت ناقصة.

الحل في هذه الخطة هو إعطاؤهما مستهلكاً حقيقياً ومفيداً من دون منحهما سلطة
تشغيلية:

```text
usable design tool ≠ authoritative flight configuration
```

المنضدة تسمح للمستخدم أن يفهم النموذج ويجرب ويقارن، بينما يبقى GNC الحالي
مستقلاً تماماً.

---

## 2. عقد العزل الملزم

### 2.1 مخرجات المنضدة

كل مخرج يحمل دلالة صريحة:

```text
semantic_role = "design_study"
authority     = "informational"
runtime_use  = false
```

الأسماء المسموحة في الواجهة:

- `Plant Preview`
- `Candidate Gains`
- `Design Study`
- `Constraint Result`
- `Informational Feasibility`
- `Comparison`

الأسماء الممنوعة في هذه الخطة:

- `Approved`
- `Certified`
- `Cleared`
- `Flight Ready`
- `Production Gains`
- `Safe to Fly`

### 2.2 لا توقيع ولا اعتماد

المنضدة تقبل:

- مركبة من الكاتلوج.
- مسودة مركبة غير موقعة.
- تعديلات محلية غير محفوظة.
- إعداد مهمة اختياري لتحسين سياق المقارنة.

لا تطلب:

- `signed_at`.
- approval record.
- release authority.
- vehicle lock.
- mission lock.

بدلاً من التوقيع، تربط النتيجة بـ`input_fingerprint` حتمي يوضح فقط أي لقطة
من المدخلات أنتجتها. تغير المسودة يجعل الدراسة `stale`، لكنه لا يمنع المستخدم
من متابعة العمل أو فتح GNC.

### 2.3 لا تأثير على GNC

يُمنع على كود المنضدة الكتابة إلى:

```text
useGncStore
useGainScheduleStore.baseline
RunRequest
recommended_gnc
gain_table.json
gain_table.bin
JPID / firmware payload
```

كما يُمنع استدعاء المنضدة من:

- مسار `/api/runs`.
- مصنع المتحكم في runtime.
- loader جداول المكاسب.
- مسار Lock/Burn/Verify.

اختبار عزل آلي يثبت أن فتح المنضدة وتشغيل كل أدواتها لا يغير بصمة طلب التشغيل
ولا جدول المكاسب الفعلي.

### 2.4 الواجهة اختيارية

وجودها بين المهمة وGNC هو ترتيب تنقّل وتعليم، لا بوابة:

```text
Mission ───────────────→ GNC Live Lab
    └→ Design Workbench ─→ GNC Live Lab
```

يستطيع المستخدم تجاوزها دائماً. لا guard في الـrouter ولا تعطيل لبطاقات GNC.

---

## 3. رحلة المستخدم

### 3.1 الدخول

بعد اختيار المركبة أو تعديلها، يستطيع المستخدم فتح:

```text
/stage/gnc/design-workbench
```

تعرض الواجهة في رأسها:

- هوية المركبة أو المسودة الحالية.
- مصدر البيانات: `catalog | draft`.
- بصمة المدخل.
- حالة الدراسة: `fresh | stale | not-run`.
- عبارة ثابتة: «أداة تصميم تجريبية — لا تغيّر إعدادات الطيران».

### 3.2 خطوات المنضدة

```text
① Flight Condition
   اختر Mach والارتفاع أو شبكة مشتقة من الإيروديناميك
        ↓
② Local Plant
   شاهد الأقطاب ودوال التحويل وω_AF وسلطة التحكم
        ↓
③ Design Objectives
   حدد أهدافاً تجريبية مثل bandwidth وGM وPM
        ↓
④ Candidate Synthesis
   ولّد مكاسب مرشحة عبر نقطة أو شبكة
        ↓
⑤ Inspect & Compare
   قارن المرشح بجدول الكاتلوج وافحص القيود والحساسية
        ↓
⑥ Study Summary
   احفظ الدراسة داخل جلسة المنضدة أو صدّر JSON غير تشغيلي
```

لا يوجد زر `Apply to GNC`. الزر النهائي هو:

```text
Export Design Study
```

ويصدر ملفاً يحمل بوضوح:

```json
{
  "artifact_kind": "gnc_design_study",
  "runtime_eligible": false
}
```

---

## 4. معمارية الـbackend

### 4.1 Router مستقل

ملف جديد:

```text
py_glue/m13_py/server/design_workbench_endpoints.py
```

بـprefix:

```text
/api/design-workbench
```

يُسجّل كـ`APIRouter` في `app.py`. تبقى endpoints المنضدة منفصلة دلالياً عن:

```text
/api/runs
/api/rockets/{id}/gain-table
```

### 4.2 محلل مدخل الكاتلوج والمسودة

الدالة الحالية:

```python
local_plant_factory.build_local_plant(preset_id, mach, altitude_m)
```

تقبل `preset_id` ولا تقبل draft payload مباشرة. لذلك لا يجوز أن تطلب الواجهة
مسودة ثم يحسب الخادم نموذج الكاتلوج الأصلي بصمت.

يضاف عقد request-scoped:

```text
DesignVehicleSnapshotResolver
```

وله مساران صريحان:

```text
catalog id → resolve immutable catalog snapshot
draft payload → validate immutable DesignVehicleSnapshot → snapshot-capable adapter
```

الـadapter يعيد استخدام primitives القائمة ولا يكتب ملفاً مؤقتاً داخل
الكاتلوج، ولا يبدل global preset، ولا يستخدم monkeypatch مشتركاً بين الطلبات.
إذا لم يكتمل مسار draft في المرحلة الأولى، يرفضه الخادم بـ422 وسبب
`draft_snapshot_not_supported` بدلاً من الرجوع إلى بيانات الكاتلوج.

اختبار تزامن يشغل مسودتين للمركبة نفسها بقيم مختلفة ويثبت أن كل response
مرتبط ببصمته ولا تتسرب حالة إحداهما إلى الأخرى.

### 4.3 Endpoint معاينة النموذج

```http
POST /api/design-workbench/plant/preview
```

المدخل:

```text
vehicle snapshot أو catalog id
Mach
altitude_m
aero_interp
delta_max_deg
```

التنفيذ:

```python
local_plant_factory.build_local_plant(...)
```

المخرج `PlantPreviewResult`:

- الحالة الجوية الفعالة.
- مشتقات النموذج.
- `omega_af`, classification, response type.
- سلطة الميل والدوران.
- state-space matrices.
- transfer functions/poles/zeros.
- warnings وأسباب الفشل المسماة.
- `input_fingerprint` و`content_sha256`.

### 4.4 Endpoint شبكة التوصيف

```http
POST /api/design-workbench/plant/grid
```

يشتق الشبكة من:

```python
gain_schedule_envelope.build_flight_condition_grid(...)
```

ثم يستدعي `build_local_plant` لكل خلية. يعيد `PlantGridStudy` للعرض فقط.
الفشل في خلية لا يتحول إلى صفر أو قيمة مصطنعة؛ يحمل اسم الخطأ ويستمر التقرير
في بقية الخلايا.

### 4.5 Endpoint تركيب المكاسب المرشحة

```http
POST /api/design-workbench/gains/synthesize
```

الوضعان الأوليان:

```text
single_anchor
full_grid
```

التنفيذ يعيد استخدام:

```python
gain_synthesis.synthesize_anchor(...)
gain_synthesis.synthesize_schedule(...)
```

المخرج `CandidateGainStudy` يتضمن:

- المكاسب المرشحة لكل خلية.
- قيود GM/PM والاستقرار والسيرفو والعزم.
- `status` و`design_error` الصريحين.
- تصنيف فائدة الجدول.
- فحص bumpless transfer.
- فحص scheduling rate عند توفر trace.
- مقارنة مع مكاسب الكاتلوج، إن وجدت.
- `runtime_eligible = false`.

### 4.6 Endpoint المقارنة

```http
POST /api/design-workbench/compare
```

يقارن، من دون كتابة:

```text
catalog schedule
vs
candidate study
```

ويعيد:

- فرق كل gain عبر الخلايا.
- الخلايا التي غيّرت القيد النشط.
- worst constraint margin.
- الخلايا غير القابلة للتصميم.
- الفرق عن المكاسب الساكنة.

لا ينتج verdict اعتماد. الحالة النهائية:

```text
informational: complete | incomplete | infeasible | error
```

### 4.7 Endpoint الحساسية

```http
POST /api/design-workbench/sensitivity
```

يجري perturbation محدداً ومحدوداً على مدخل واحد في كل مرة:

- Mach/altitude.
- كتلة أو inertia من المسودة.
- مشتقة إيروديناميكية.
- زمن السيرفو.
- حد انحراف الزعنفة.
- objective تصميمي.

ويعيد اتجاه وحجم تأثيره على:

- `omega_af`.
- سلطة التحكم.
- المكاسب المرشحة.
- GM/PM.
- constraint status.

هذه أداة تفسير وليست Monte Carlo اعتماد.

---

## 5. عقود البيانات

تضاف models مشتركة واضحة بين Python وTypeScript:

```text
DesignWorkbenchInputSnapshot
PlantPreviewResult
PlantGridStudy
DesignObjectiveSet
CandidateGainStudy
DesignComparisonResult
DesignSensitivityResult
DesignStudyBundle
```

كل response يحمل:

```text
schema_version
artifact_kind
runtime_eligible = false
input_fingerprint
source_vehicle_id?
source_kind = catalog | draft
warnings[]
errors[]
```

لا يحمل أي model:

```text
approved_by
signed_at
clearance_verdict
flight_release_id
```

### 5.1 Staleness

تُحسب البصمة من كل مدخل يؤثر في الدراسة:

- snapshot المركبة.
- جداول الإيروديناميك المستخدمة.
- شرط/شبكة الطيران.
- إعدادات السيرفو والزعانف.
- أهداف التصميم.
- نسخة الخوارزمية.

إذا تغير أي منها:

```text
fresh → stale
```

الـstale يمنع فقط عرض النتيجة كأنها تخص المدخل الحالي؛ لا يقفل GNC ولا يحذف
الدراسة.

---

## 6. معمارية الواجهة

### 6.1 الملفات

```text
web/src/views/stage3/GncDesignWorkbenchView.vue
web/src/api/gncDesignWorkbench.ts
web/src/stores/useGncDesignWorkbenchStore.ts
web/src/types/gncDesignWorkbench.ts
```

مكونات مقترحة:

```text
components/gnc-design/FlightConditionExplorer.vue
components/gnc-design/LocalPlantInspector.vue
components/gnc-design/PlantPoleMap.vue
components/gnc-design/TransferFunctionViewer.vue
components/gnc-design/DesignObjectivesPanel.vue
components/gnc-design/CandidateGainGrid.vue
components/gnc-design/ConstraintInspector.vue
components/gnc-design/GainComparisonPanel.vue
components/gnc-design/DesignSensitivityPanel.vue
components/gnc-design/DesignStudySummary.vue
```

### 6.2 إعادة الاستخدام

يعاد استخدام ما هو قائم:

- `GncGainSchedulePanel.vue` لهيكل عرض الجدول عند توافق العقد.
- `GainScheduleHeatmap.vue` لرسم شبكة المكاسب.
- `GncStabilityMarginsCard.vue` أو primitives الرسم الخاصة بها.
- lifecycle/error pattern من `useGainScheduleStore`.
- هوية المركبة من `useVehicleStore`.
- سياق المهمة للعرض فقط من `useMissionStore`.

لا يُستخدم `useGainScheduleStore.baseline` لتخزين المرشح. يحتفظ
`useGncDesignWorkbenchStore` بـ`candidateStudy` مستقلة.

### 6.3 التنقل

يضاف route:

```text
path: /stage/gnc/design-workbench
name: stage.gnc.design-workbench
```

ويظهر في ترتيب التنقل بين Mission وGNC Live Lab مع:

```text
Optional · Experimental
```

زر واضح:

```text
Skip to GNC Live Lab
```

لا router guard، ولا شرط اكتمال، ولا redirect إجباري.

### 6.4 العرض الصادق

كل نتيجة تعرض بجانبها:

- `Catalog` أو `Draft`.
- شرط الطيران الذي أنتجها.
- `Fresh` أو `Stale`.
- `Candidate only`.
- سبب أي خلية فاشلة.

لا تحسب الواجهة GM/PM أو الأقطاب أو سلطة التحكم؛ تعرض قيم الـbackend فقط.

---

## 7. الأدوات المساعدة المطلوبة قبل اعتبار المنضدة مكتملة

### 7.1 مستكشف شروط الطيران

- اختيار نقطة مفردة.
- اختيار شبكة مشتقة.
- منع Mach خارج مجال جداول الإيروديناميك برسالة مسماة.
- إظهار الخلايا المستبعدة أو الفاشلة، لا إخفاؤها.

### 7.2 عارض النموذج

- pole/zero map.
- transfer-function coefficients.
- `ω_AF` و`τ_AF`.
- stable/marginal/unstable.
- minimum/non-minimum phase.
- pitch/roll authority.

### 7.3 محرر أهداف التصميم

الأهداف اختيارية وتجريبية:

- target bandwidth.
- minimum GM/PM للفرز المعلوماتي.
- servo bandwidth margin.
- maximum derivative lead.
- moment-budget fraction.

كل قيمة تعرض مصدرها:

```text
algorithm default | vehicle-derived | user study override
```

ولا تسمى `ControlRequirementsContract` في هذا الطور كي لا توحي بعقد اعتماد.

### 7.4 مفسر القيود

لكل خلية يجيب:

- لماذا اختيرت هذه المكاسب؟
- ما القيد النشط؟
- ما مقدار المسافة إلى الحد؟
- هل الفشل بسبب النموذج، السلطة، السيرفو، GM/PM أو numerics؟
- ما التغيير الذي حسّن/أساء النتيجة؟

### 7.5 المقارنة

- مرشح مقابل كاتلوج.
- نقطة مقابل نقطة.
- شبكة مقابل شبكة.
- study A مقابل study B.
- إبراز الفروق ذات المعنى، لا مجرد اختلاف الأرقام.

### 7.6 الحساسية

- perturbation واحد في المرة.
- A→B→A لإثبات الحتمية وعدم تسرب الحالة.
- حدود حجم الإدخال وعدد الخلايا.
- إلغاء request الطويل.
- progress ظاهر.

### 7.7 التصدير والاستيراد داخل المنضدة

يسمح بـ:

- تصدير `DesignStudyBundle.json`.
- إعادة فتحه داخل المنضدة للمقارنة.

لا يسمح بـ:

- استيراده إلى GNC.
- تحويله إلى `gain_table.bin`.
- اعتباره signed artifact.

---

## 8. مراحل التنفيذ

### المرحلة 0 — العقود وحراس العزل

العمل:

- تعريف models في Python وTypeScript.
- تعريف `DesignVehicleSnapshotResolver` وعقد الفصل بين catalog وdraft.
- إضافة `runtime_eligible=false` كقيمة ثابتة غير قابلة للطلب.
- بناء `input_fingerprint`.
- إنشاء اختبار يمنع imports من المنضدة داخل run/runtime/loader.
- إنشاء اختبار يثبت ثبات `RunRequest` وجدول المكاسب قبل/بعد الدراسة.

بوابة الإغلاق:

- schema parity حقيقية.
- fingerprint حتمي.
- اختبارات العزل خضراء.
- لا endpoint يكتب إلى الكاتلوج أو الـstores التشغيلية.

### المرحلة 1 — مستكشف النموذج المحلي

العمل:

- Router وendpoint المعاينة.
- Endpoint الشبكة.
- تنفيذ snapshot-capable adapter بلا كتابة إلى الكاتلوج أو global state.
- store وAPI client.
- `FlightConditionExplorer`.
- `LocalPlantInspector` و`PlantPoleMap`.

بوابة الإغلاق:

- المستخدم يفتح مركبة catalog أو draft ويرى نموذجاً حقيقياً.
- تغيير Mach/altitude يغير النتائج المقصودة.
- out-of-domain يفشل باسم واضح.
- اختلاف draft عن catalog يغير النموذج فعلاً، ولا يحدث fallback صامت.
- طلبان متزامنان لمسودتين مختلفتين لا تتسرب حالتهما.
- لا أثر على GNC.

### المرحلة 2 — تركيب المكاسب المرشحة

العمل:

- endpoint نقطة مفردة وشبكة.
- adapter صريح من `GainSynthesisResult` إلى wire model.
- `CandidateGainGrid`.
- `ConstraintInspector`.
- عرض `design_error` لكل خلية.

بوابة الإغلاق:

- `gain_synthesis` لديه consumer فعلي من UI.
- كل gain المعروض مصدره backend.
- الفشل لا يتحول إلى مكاسب صفرية خضراء.
- المرشح يبقى داخل store المنضدة فقط.

### المرحلة 3 — المقارنة وأهداف التصميم

العمل:

- محرر الأهداف التجريبية.
- مقارنة المرشح بجدول الكاتلوج.
- مقارنة دراستين.
- تفسير القيد النشط والمسافة إلى الحد.

بوابة الإغلاق:

- المستخدم يستطيع الإجابة: لماذا اختلف المرشح عن الكاتلوج؟
- كل مقارنة مرتبطة بنفس هوية المركبة وشرط الطيران.
- اختلاف الهوية أو fingerprint يظهر كخطأ، لا مقارنة مضللة.

### المرحلة 4 — الحساسية والتشخيص

العمل:

- endpoint الحساسية.
- progress/cancel.
- A→B→A.
- رسوم تأثير المدخلات.
- حدود الموارد والمهلة.

بوابة الإغلاق:

- كل مدخل معلن يظهر أثره أو تقريراً صريحاً بأنه غير مؤثر.
- إلغاء العملية لا يترك state جزئية.
- نفس الدراسة ونفس seed/المدخل تعطي نفس البصمة.

### المرحلة 5 — اكتمال الواجهة والتصدير

العمل:

- route والتنقل الاختياري.
- empty/loading/error/stale states.
- responsive layout وkeyboard/a11y.
- export/import لـ`DesignStudyBundle`.
- نصوص عربية وإنجليزية كاملة.

بوابة الإغلاق:

- رحلة المستخدم كاملة من المركبة إلى دراسة قابلة لإعادة الفتح.
- زر تجاوز واضح إلى GNC.
- لا زر Apply/Approve/Sign.
- لا تسمية توحي بصلاحية طيران.

### المرحلة 6 — الاختبار التجريبي الشامل

العمل:

- تشغيل كاتلوج تمثيلي عبر الحالات المختلفة.
- مقارنة نتائج factory مع primitives القائمة.
- مقارنة margin outputs مع محلل الهوامش الحالي.
- حالات low-q/high-q/no-roll-authority/out-of-domain.
- قياس زمن نقطة وشبكة.
- اختبار استخدام فعلي للواجهة وتسجيل نقاط الالتباس.

بوابة الإغلاق:

- صفر crash وصفر نتيجة غير منتهية معروضة كصالحة.
- نتائج قابلة للتكرار.
- أسباب الفشل مفهومة من الواجهة دون قراءة logs.
- كل الأدوات المساعدة في القسم 7 مكتملة ومختبرة.
- العزل عن GNC مثبت باختبار end-to-end.

---

## 9. استراتيجية الاختبار

### 9.1 Backend

- unit tests لـwrappers دون تكرار اختبارات الرياضيات الأصلية.
- differential tests لتأثير Mach/altitude/aero/servo.
- adversarial tests لـNaN/Inf/empty grid/out-of-domain.
- catalog-vs-draft differential test واختبار عزل طلبين متزامنين.
- deterministic hash tests.
- bounded-grid/resource tests.
- response provenance tests.

### 9.2 Wire

- Python ↔ TypeScript parity payload حقيقي.
- كل field في response يصل إلى client/store.
- أخطاء 422/500 تظهر للمستخدم ولا تعامل كـoffline.

### 9.3 Frontend

- mount tests لكل حالة: empty/loading/success/partial/error/stale.
- اختبار تشغيل handler فعلياً، لا وجود الزر فقط.
- اختبار تغيير المركبة أثناء request ومنع نتيجة المركبة القديمة من الظهور.
- اختبار عدم الكتابة إلى `useGncStore` و`useGainScheduleStore`.
- اختبار route الاختياري وزر التجاوز.
- a11y وi18n parity.

### 9.4 End-to-end

```text
draft غير موقع
→ افتح المنضدة
→ ابنِ plant grid
→ ولّد candidate schedule
→ قارن بالكاتلوج
→ غيّر المدخل فيصبح الناتج stale
→ أعد الحساب
→ صدّر DesignStudyBundle
→ افتح GNC
→ أثبت أن RunRequest وجدول التشغيل لم يتغيرا
```

---

## 10. الملفات المتوقعة

### Backend

```text
py_glue/m13_py/server/design_workbench_models.py
py_glue/m13_py/server/design_workbench_service.py
py_glue/m13_py/server/design_workbench_endpoints.py
py_glue/m13_py/server/app.py
```

### Frontend

```text
web/src/views/stage3/GncDesignWorkbenchView.vue
web/src/api/gncDesignWorkbench.ts
web/src/stores/useGncDesignWorkbenchStore.ts
web/src/types/gncDesignWorkbench.ts
web/src/components/gnc-design/*
web/src/router/index.ts
web/src/i18n/messages.ts
```

### Tests and governance

```text
py_glue/tests/test_design_workbench_*.py
web/src/views/stage3/__tests__/GncDesignWorkbenchView.spec.ts
web/src/stores/__tests__/useGncDesignWorkbenchStore.spec.ts
web/e2e/gnc_design_workbench.spec.ts
docs/system/UI_RUNTIME_REACH.yaml
docs/system/INPUT_INFLUENCE_REGISTRY.yaml
```

لا تعدل هذه الخطة:

```text
core_cpp flight hot path
embedded runtime
gain_schedule_loader.py
gnc_factories.py runtime behavior
RunRequest behavior
gain_table.bin
recommended_gnc
```

---

## 11. تعريف الاكتمال

تعتبر المنضدة مكتملة عندما:

1. يصل المستخدم إليها من التنقل كخطوة اختيارية بين Mission وGNC.
2. يعمل `local_plant_factory` من الواجهة عبر endpoint حقيقي.
3. يعمل `gain_synthesis` من الواجهة عبر endpoint حقيقي.
4. توجد أدوات النموذج والقيود والمقارنة والحساسية والتصدير.
5. كل نتيجة تحمل fingerprint ومصدرها وحالة fresh/stale.
6. كل فشل ظاهر بالاسم ولا توجد قيم بديلة مصطنعة.
7. مخرجات المنضدة لا تدخل GNC ولا runtime بأي شكل.
8. لا توقيع ولا اعتماد ولا Lock ولا `strict`.
9. يمكن فتح GNC وتجاوز المنضدة دائماً.
10. اختبارات backend/wire/frontend/e2e والعزل كلها خضراء.

اكتمال هذه الخطة يعني:

```text
منضدة تصميم تجريبية كاملة ومستخدمة
```

ولا يعني:

```text
اعتماد المكاسب للطيران أو تخليص منظومة التحكم
```

---

## 12. العلاقة بالخطة الأقدم

الخطة:

```text
PLANS/GNC_DESIGN_ASSURANCE_AND_CLEARANCE/
```

تصف مساراً أكبر قد ينتهي مستقبلاً إلى بوابات واعتماد وربط `strict`. هذه الخطة
الجديدة هي المرجع الحاكم **للبداية الحالية فقط**، وتستبعد عمداً:

- التوقيع.
- الاعتماد.
- التخليص.
- Cutover.
- جعل النتائج شرطاً للـGNC.

لا يُنفذ طور الربط أو `strict` من الخطة الأقدم ضمن
`J-GNC-DESIGN-WORKBENCH`.

إذا أُريد مستقبلاً تحويل دراسة تصميم إلى جدول يستهلكه GNC، فهذا مشروع منفصل
يحتاج:

1. طلباً وقراراً صريحاً جديداً من المستخدم.
2. خطة مستقلة لتحويل `design_study` إلى artifact تشغيلي.
3. تحققاً ضد 6-DOF/HIL مناسباً للمستوى المدعى.
4. اختبارات rollback وعدم الانحدار.

غياب هذه الخطوة المستقبلية لا يعد نقصاً في هذه الخطة؛ العزل هو السلوك المقصود.

---

## 13. ترتيب البدء المقترح

أول جلسة تنفيذية:

```text
J-GNC-DESIGN-WORKBENCH.0
```

وتنفذ المرحلة 0 فقط:

- models.
- fingerprint.
- router فارغ بعقد واضح.
- store معزول.
- اختبارات منع الكتابة إلى GNC.

ثم:

```text
.1 Plant Explorer
.2 Candidate Synthesis
.3 Compare/Objectives
.4 Sensitivity/Diagnostics
.5 UI Completion
.6 Experimental Validation
```

لا تبدأ مرحلة قبل خضرة بوابة المرحلة السابقة، ولا تضاف سلطة تشغيلية خلال أي
مرحلة من هذه السلسلة.
