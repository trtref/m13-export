> Rule #114 — Representation-Fidelity Discipline (Perceptual Adequacy — الشكل يفرض التمثيل)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #114 — Representation-Fidelity Discipline (Perceptual Adequacy — الشكل يفرض التمثيل)

> أُسِّسَت **2026-07-21** بعد مسح بصري شامل طلبه المستخدم: عشرات الكميّات المحسوبة في الـbackend تصل الواجهة لكنها تُعرض بشكل لا يليق بطبيعتها — معاملات الإيرو (حقل Mach×α) كجداول أرقام، وابتكار المُقدِّر χ² وأثر التغاير وعزوم التحكم (سلاسل زمنية) كأرقام نهائية، ومصفوفة soft-iron (بنية مصفوفية) كشبكة أرقام. السؤال «ما القاعدة الناقصة؟» كشف أن كل عائلة قواعد الوصول (#10/#16/#47/#49/#98/#99/#106/#113) تنتهي عند «وصلت إلى مستهلك / عُرضت مع مصدرها»، فيُرضيها «رقم في جدول»، ولا واحدة تحرس تطابق **نمط التمثيل** مع **طبيعة الكمية**.
>

> **«كل كمية backend في DAL ≥ B تُعلن صنف شكلها (shape class). التمثيل في الواجهة يجب أن يحفظ ذلك الشكل: السلسلة الزمنية تُرسم منحنى مقابل الزمن، والحقل ثنائي البعد heatmap أو سطح، والمقطع أحادي البعد منحنى مقابل مجاله، والتوزيع scatter أو histogram، والعلاقة المكانية إسقاطاً هندسياً على جسم أو خريطة، والبنية المصفوفية heatmap أو إهليلج، وحالة enum مؤشر حالة، وسلسلة الأحداث شريطاً زمنياً. اختزال كمية ذات شكل (غير scalar) إلى scalar أو جدول أو enum-رقم هو خسارة تمثيل صامتة — البيانات وصلت (أخضر على #10/#113) لكن المشغّل لا يدرك المعلومة التي يحملها شكلها. شرط النجاح الطرفي لقواعد الوصول يرتقي من reaches-a-consumer إلى reaches-a-shape-adequate-consumer.»**
>

#### تصنيف الأشكال (`shape_class` — قائمة مغلقة، تُدار وفق Rule #62)

`scalar` (رقم أو badge كافٍ) · `enum_state` (مؤشر حالة ملوّن) · `time_series` (منحنى مقابل t) · `profile_1d` (منحنى مقابل مجال فيزيائي) · `field_2d` (heatmap أو سطح) · `distribution` (scatter أو histogram أو CEP) · `spatial_geometric` (إسقاط على جسم 3D أو خريطة) · `matrix_structure` (heatmap أو إهليلج) · `event_timeline` (شريط زمني).

#### جوهر القاعدة

الـ«consumer» في زوج Rule #1↔︎#10 عُرِّف **بنيوياً** (هل يوجد callsite أو عرض؟) لا **إدراكياً** (هل التمثيل يليق بمحتوى المعلومة؟). Rule #114 هي **العكس الإدراكي** المفقود: لا كمية ذات شكل بلا view يحفظ شكلها. الدليل أن القدرة موجودة والناقص هو الحارس فقط: النظام يرسم الحقل ثنائي البعد صحيحاً في `GainScheduleHeatmap`، والتوزيع في `McDispersionPlots`، والسلسلة الزمنية في `GncLiveComparisonPanel`، والمقطع في `ThrustCurveChart` — لكن لأنّ لا بوابة تفرض عقد الشكل→التمثيل، طُبِّق حيث شاء المطوّر وسقط في الباقي، فجاءت الفجوات مبعثرة لا منهجية.

#### الشروط الإلزامية

1. كل كمية غير scalar في DAL ≥ B تصل الواجهة تحمل entry في `docs/system/VISUAL_REPRESENTATION_CONTRACTS.yaml` بـ `quantity_id` + `shape_class` + `source_ref` + `required_view_kind` + `status`.
2. `status: shape_adequate` يتطلّب `view_component` (path:fragment لمكوّن يرسم الشكل) + `tests` (اختبار mount أو e2e يثبت الرسم — روح Rule #59).
3. `status: scalar_reduced_debt` يتطلّب `tracker` (رمز دَين) + `remove_by_session` صريحاً؛ لا يجوز لكمية غير scalar أن تبقى مختزلة بلا دَين مُعلن.
4. `scalar` لا يُسجَّل كدَين (لا شكل ليُفقَد)؛ اختزاله ليس مخالفة.
5. green أو ready لا يُدّعى بينما كمية ذات شكل حرجة في `scalar_reduced_debt` بلا tracker — الدَين يظهر لا يُخفى (Rule #7 + Rule #13).

#### الممنوع

- عرض كمية `time_series`/`field_2d`/`distribution`/`matrix_structure`/`spatial_geometric`/`event_timeline` كرقم نهائي أو جدول فقط بلا view يحفظ شكلها وبلا دَين مُعلن.
- الاكتفاء بأنّ الكمية «وصلت مستهلكاً» (Rule #10/#16/#113) كدليل على كفاية التمثيل.
- اختيار الـ widget من نوع الـ schema فقط (`array => جدول`) دون سؤال: ما صنف شكل هذه الكمية؟
- allow-list دائم للاختزال بحجّة legacy؛ إما view مُلائم أو دَين بموعد إزالة.

#### النمط الصحيح

- صنّف الكمية أولاً (`shape_class`)، ثم اختر الـ view من التصنيف، ثم أعد استخدام مكوّن الرسم المشترك المناسب (Rule #23): `GainScheduleHeatmap` للحقل، و`ThrustCurveChart`/`GncLiveComparisonPanel`/`LineChart` للسلاسل، و`McDispersionPlots` للتوزيع، و`MissionMap` أو إسقاط 3D للهندسي.
- sidecar أو telemetry field جديد يحمل شكلاً ⇒ entry + view + test قبل الإغلاق.
- ما يتعذّر رسمه الآن ⇒ `scalar_reduced_debt` + tracker + `remove_by_session`، لا اختزال صامت.

#### الإنفاذ

- `docs/system/VISUAL_REPRESENTATION_CONTRACTS.yaml`: السجلّ (taxonomy + entries) — SSOT لعقود التمثيل، مع founding exemplars (shape_adequate) + founding gaps (scalar_reduced_debt).
- `tools/check_representation_fidelity.py --check`: يرفض entry ناقصة، أو `shape_class` خارج التصنيف، أو `shape_adequate` بلا view أو tests موجودة، أو `scalar_reduced_debt` بلا tracker أو remove_by_session، أو scalar مُعلن كدَين.
- `tools/tests/test_check_representation_fidelity.py`: test-the-tester (سلبي وإيجابي وCLI وlive — Rule #59).
- الجلسة التي تلمس telemetry أو sidecar أو catalog quantity تصل الواجهة لا تُغلق حتى يذكر closure: Rule #99 influence + Rule #113 semantic reach + **Rule #114 representation fidelity**.

#### العلاقة مع القواعد الأخرى

- **#1↔︎#10**: العكس البنيوي (لا backend بلا consumer)؛ **#114** العكس الإدراكي (لا كمية ذات شكل بلا view يحفظ شكلها).
- **#113**: تصل القيمة مع مصدرها (value+source)؛ **#114**: تصل بالشكل الملائم (form). رقم مع مصدر يُرضي #113 ويكسر #114 لو كان ذا شكل.
- **#94** (لا تُربك القرار) · **#106** (مكان الأداة) · **#85** (هوية المصدرين): **#114** متعامدة عليها — محور نمط التمثيل.
- **#36/#88**: صدق المصدر وقربه؛ **#114**: كفاية الشكل الذي يُعرض به.
- **#23**: مكوّن الرسم المشترك هو الافتراض؛ **#7/#13**: الدَين يُعلن fail-loud لا يُخفى.
- **#58**: founding instance لفئة صامتة — كل بوابات الوصول خضراء والمشغّل عاجز عن إدراك المعلومة.

#### Pattern Reference

- **shape-adequate exemplars (القدوة)**: `web/src/components/gain-schedule/GainScheduleHeatmap.vue` (field_2d) · `web/src/components/wizard/ThrustCurveChart.vue` (profile_1d) · `web/src/components/gnc/GncLiveComparisonPanel.vue` (time_series).
- **founding anti-patterns (الدَين)**: معاملات الإيرو Mach×α كجداول في `web/src/views/stage1/Page17Aerodynamics.vue` (field_2d) · ابتكار المُقدِّر χ² في `web/src/lib/mock-telemetry.ts` كأرقام (time_series) · مصفوفة soft-iron في `web/src/types/gnc.ts` كشبكة أرقام (matrix_structure).

#### F114

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F114 | Representation-fidelity loss: كمية ذات شكل (سلسلة أو حقل أو توزيع أو مصفوفة أو هندسة أو أحداث) تصل الواجهة لكن تُعرض scalar أو جدول أو enum-رقم، فتبقى المعلومة التي يحملها شكلها غير مُدرَكة بينما كل بوابات الوصول خضراء. | Rule #114 registry + shape_class taxonomy + shape-adequate view + non-default test + scalar_reduced_debt tracker + ready/green blocker |

#### السُؤال 114 في الـ checklist

**Representation-Fidelity (Rule #114)** — لكل كمية backend تصل الواجهة: ما صنف شكلها؟ هل التمثيل يحفظ الشكل (سلسلة→منحنى، وحقل→heatmap، وتوزيع→scatter، ومصفوفة→heatmap أو إهليلج، وهندسة→إسقاط، وأحداث→شريط زمني)؟ أم اختُزلت إلى رقم أو جدول؟ إن اختُزلت، هل هناك tracker + remove_by_session؟ السؤال الحاسم: «هل يستطيع المشغّل إدراك المعلومة التي يحملها شكل الكمية، أم يرى رقماً صادق المصدر لكنه أعمى عن الشكل؟»

---
