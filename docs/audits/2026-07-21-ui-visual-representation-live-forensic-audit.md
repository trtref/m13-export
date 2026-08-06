# تدقيق جنائي حي لفجوات التمثيل البصري

> **المعرّف:** `J-UI-VISUAL-REPRESENTATION-LIVE-FORENSIC-AUDIT`  
> **التاريخ:** 2026-07-21  
> **الحالة:** تشخيص مكتمل؛ لم تُنفّذ واجهات أو إصلاحات runtime  
> **نطاق البرهان:** backend وواجهة حقيقيان على host، بيانات منشأة عبر API حقيقية، ومتصفح Chromium فعلي. لا HIL ولا طيران فعلي.

## الحكم المختصر

يوجد في المشروع تمثيل بصري واسع بالفعل؛ المشكلة ليست نقص الرسوم عموماً. الفحص الحي أثبت **11 فجوة قرار بصرية**: أربع منها مرتفعة الخطورة، وسبع مهمة، إضافة إلى فجوة واحدة مشروطة بعقد backend typed. كما كشف **3 أعطال ربط مستقلة** تمنع أو تعطل صفحات مرتبطة بهذه المرئيات.

أهم تصحيح للتدقيق الساكن السابق: **Hardware Configurator ليس فجوة تمثيل بصري**. بعد اختيار `ARK FMU V6X` عرضت الصفحة الحية topology فعلية من 20 عقدة و19 وصلة مع validation. المتبقي هناك هو توحيد مصدر الحقيقة مع Stage 6، لا إضافة graph جديد.

## كيف تم التحقق

- شُغّل FastAPI ببيانات معزولة في `/tmp`، وشُغّلت حزمة Vite الإنتاجية خلف proxy محلي إلى الـAPI.
- أُنشئت أربع رحلات GCS حقيقية، وأُدخلت 100 عينة telemetry لكل رحلة. أعاد التشخيص الحقيقي 100 عينة و10 KPIs وأربع مراحل، وأعاد Paired Monte-Carlo عشرة KPIs بحدود ثقة 95%، وأعاد Risk ثماني إشارات وقرار `NO-GO`.
- أُنشئ سيناريو `Qabthah1` فعلي من catalog عبر الواجهة كي تجتاز صفحات الـwizard حراسها الحقيقيين.
- أُدخلت 12 audit event حقيقية في مخزن الاختبار المعزول، ثم عُرضت صفحة Audit.
- لم تُستخدم استجابات API وهمية. استُخدم route rewrite فقط لإظهار الواجهة المقصودة عندما ثبت أن client يرسل `/api/api/...`؛ الاستجابة بقيت من backend الحقيقي. وفي Diagnostic استُبدل جسم الطلب بـ`expectedFlightId` مدعوم فعلياً لتجنب تشغيل simulation البطيء؛ لم تُختلق النتيجة.

## النتائج المؤكدة

### 1. P0 — الإيروديناميك: شبكة Mach × α متعددة المتغيرات بلا رسم إنتاجي

Page 1.5 تحمل `ParsedAeroGrid` وجداول `CA/CN/CM` وتعرض authoring/validation و`VIEW DATA`، لكن التشغيل الحي لم يُظهر منحنيات أو surface أو موضع operating point. المعاينة العامة للصاروخ وCG/CP/static margin لا تجيب عن تغيّر المعاملات مع Mach وα.

**التمثيل اللازم:** slices/contours مترابطة لـCA/CN/CM، مؤشر operating point، domain/extrapolation state، واتجاهات القوى/العزم normalized. المصدر يجب أن يبقى catalog/edited/uploaded ملاصقاً للقيمة، والاستيفاء يجب أن يشارك semantics التشغيلية.

### 2. P0 — Page 2.9: منطقة الاسترداد وحدود النجاح لا تصل إلى الخريطة

الـroute يصف `success` بأنها صفحة globe لأن recovery zones ذات معنى مكاني، والصفحة تؤلف `recoveryZone` وmiss distance وtrajectory deviation. مع ذلك، الخريطة الحية أظهرت launch/target/path العامة فقط؛ لا دائرة استرداد ولا حلقة miss-distance ولا محور زمني.

**التمثيل اللازم:** overlay typed خاص بالصفحة يفصل بوضوح recovery geography عن success criteria وعن حدود المراقبة، مع إخفاء أي corridor عند stale trajectory identity.

### 3. P0 — GCS Diagnostic: `phases[]` حقيقية تموت في العميل

الـbackend الحي أعاد أربع مراحل (`boost/coast/apogee/terminal`) مع مدة وقمم real/expected. الواجهة عرضت الملخص و10 بطاقات KPI وقائمة failures، ولم تعرض المرحلة الزمنية إطلاقاً. البحث الإنتاجي لم يجد مستهلكاً لـ`report.phases`.

**التمثيل اللازم:** paired phase timeline، dumbbell/bullet للـKPIs، ثم causal lane محدود يربط failure→evidence→suggested parameter من دون رفع correlation إلى causation.

### 4. P0 — Monte-Carlo: الرسم الحالي قد يخلط التجارب غير الموثوقة بالموثوقة

العقد يعيد `per_run_reliable[]` مصطفاً مع `impact_xy_m` و`per_run_miss_m`، ويصرح أن التجربة غير الموثوقة تبقى للتشخيص وتُستبعد من الإحصاء. لكن `McDispersionPlots` يبني scatter وellipse وhistogram والإحصاءات من جميع arrays ولا يقرأ `per_run_reliable`، ويرسم كل النقاط باللون نفسه.

هذا ليس غياباً جمالياً فقط؛ إنه خطر **صدق إخراج**: قد يرى المشغّل نقطة غير موثوقة كجزء عادي من cloud، وقد يعيد frontend حساب إحصاء مختلفاً عن backend.

**التمثيل/الإصلاح اللازم:** فصل reliable/unreliable بصرياً، toggle تشخيصي، وحصر ellipse/histogram/statistics في reliable trials فقط أو استعمال الإحصاء backend-owned. يجب اختبار alignment واختلاف النتيجة عند إدخال trial غير موثوقة.

### 5. P1 — Seeker: أحداث countermeasure بلا timeline

`SeekerReport.countermeasure_events` موجودة في عقد Python وTypeScript، لكن لوحة التقرير تعرض Peak SNR وMax lock range وLock duration وLost lock فقط. لا يوجد مستهلك إنتاجي للأحداث.

**التمثيل اللازم:** engagement timeline للـlock acquire/loss وcountermeasure/obscurant events وhandoff، مع الزمن والمصدر والسبب.

### 6. P1 — RCS: توزيع الاستعمال على thrusters مختزل إلى أكبر نسبة

العقد يعيد `firing_counts[]` و`most_active_thruster` و`thruster_utilization[]`. الواجهة تحسب `Math.max(...)` فقط وتعرض `Peak thruster use`، فتُفقد هوية الـthruster وعدم التوازن.

**التمثيل اللازم:** per-thruster bar أو schematic مرتبط بترقيم/موضع thrusters الحقيقي، يعرض counts/utilization ويبرز الأكثر نشاطاً. لا يُرسم موضع هندسي إن لم يكن catalog يملكه.

### 7. P1 — GCS Compare: حدود الثقة/effect size داخل جدول فقط

Paired MC الحقيقي أعاد mean delta و95% CI وp-value وpaired Cohen's d لعشرة KPIs. الواجهة الحية عرضتها كنص `[low, high]` في جدول.

**التمثيل اللازم:** forest plot أفقي بخط zero. لأن الوحدات مختلفة، يجب عدم وضع raw deltas كلها على محور كمي واحد؛ استخدم lane منفصلة لكل KPI أو effect-size view موحداً، مع إبقاء الجدول للقيم الدقيقة.

### 8. P1 — Risk: دلالة `max()` والحدود غير ممثلة بصرياً

الخادم يحدد `risk_index = max(per_signal_severity)`؛ إشارة واحدة NO-GO تحكم القرار. الواجهة المقصودة تعرض رقماً كبيراً وقائمة إشارات مسطحة، فلا تبيّن signal المسيطرة ولا حدود 25/60. لا يجوز stacked contribution لأنه سيكذب دلالة `max`.

**التمثيل اللازم:** ranked lollipop/bars على 0–100 مع bands وحدود 25 و60 وإبراز dominant signal.

### 9. P1 — Cert Pack: manifest typed تُعرض raw JSON

عند فتح manifest حقيقية، ظهر `<pre>` يحوي `JSON.stringify(...)`. مع أن `sections[]` تحمل required/included/DAL/hash/size/signature، لا توجد completeness/signature matrix.

**التمثيل اللازم:** matrix للـsections تبرز required-missing وunsigned، مع size وDAL/source وhash disclosure. يبقى JSON خلف details للتدقيق.

### 10. P1 — Stage 8: أدلة صحيحة موزعة بلا lineage موحدة

Build وSign وUpload وCert تعرض كل منها دليلاً جزئياً، لكن لا يوجد surface واحد يطابق pinned inputs→binary hash→manifest/signers→upload read-back→cert ويكشف الرابط stale أو المختلف.

**التمثيل اللازم:** evidence lineage data-bound محلية، لا schematic عامة يتيمة. قد يلزم summary endpoint لمنع جمع تاريخ غير ذري من عدة stores.

### 11. P1 — Audit: سجل زمني/سببي معروض كسطور مسطحة

بعد إدخال 12 حدثاً حقيقياً، عرضت الصفحة approve/reject/rerun كسطور متشابهة. لا يوجد timeline أو swimlane يجيب: في أي stage انكسرت السلسلة، وما retry الذي تلاه؟

**التمثيل اللازم:** stage swimlane زمني مع filters، مع إبقاء القائمة كتفاصيل دقيقة. ربط causal/prev-hash لا يُدعى إن لم تعده endpoint.

### 12. P2 مشروطة — Stage 5 Verify تحتاج typed metrics قبل الرسوم

`SuiteReport.metrics` ما زالت `Dict[str, Any]`/`Record<string, unknown>` وتعرض key/value. بناء gauges من أسماء مفاتيح حرة سيكون تخميناً.

**الإجراء:** backend-first discriminated union يحدد value/unit/threshold/comparator/source لكل suite، ثم bullet gauges وdeterminism deviation plots.

## أعطال تشغيلية منفصلة يجب إصلاحها قبل المرئيات المرتبطة

1. **Risk client:** `api` base URL هي `/api`، لكن `risk.ts` يطلب `/api/risk/...`، فيصبح الطلب `/api/api/risk/...` ويعود 404.
2. **Rehearsal client:** النمط نفسه في جميع endpoints داخل `rehearsal.ts`، فتفشل الصفحة بـ404.
3. **Diagnostic:** axios الافتراضي 10 ثوانٍ، و`diagnoseFlight()` لا يمرر `RUN_TIMEOUT_MS=120000`؛ النقر الحي انتهى timeout. كما أن الواجهة ترسل `expectedRun` فقط، مع أن العقد يدعم `expectedFlightId` الأسرع والأكثر مباشرة.

هذه bugs في reachability/timeout وليست مبرراً لتصميم chart أولاً.

## ما ليس فجوة

- Hardware Configurator: topology فعلية ومفيدة بعد اختيار board؛ المطلوب توحيد الحقيقة مع Stage 6.
- Page 2.8 Constraints: geofence overlay وmeters موجودة فعلياً.
- GCS Analysis/Post/Range: charts/Cesium/HUD موجودة.
- Stage 7 وStage 8.4 وPage 1.6 TPS وPage 2.7 Environment: لها تمثيلات فعلية؛ لا تُكرر.
- Manufacturing Traveler: لديه ordered chain وهويات/هاشات، وإن كانت Stage 8 الأشمل ما زالت بلا lineage موحدة.

## ترتيب التنفيذ المقترح

1. Monte-Carlo reliability truth، ثم Diagnostic timeout/`expectedFlightId` والـphase timeline.
2. Page 2.9 overlay، ثم Aerodynamics production explorer.
3. إصلاح Risk/Rehearsal URL roots، ثم Risk ranked-threshold وPaired-MC forest.
4. Seeker timeline وRCS per-thruster distribution.
5. Cert manifest matrix وStage-8 lineage وAudit swimlane.
6. Stage-5 typed metrics ثم رسومها.
7. حارس جذري response-field consumer + visual relationship taxonomy كي لا تصل arrays/events/grids operator-facing بلا مستهلك مناسب.

## حدود التحقق

- `npx vite build` نجح، لكن `npm run build` فشل على أخطاء TypeScript baseline موجودة في ملفات متعددة؛ لذلك لا يُدعى build gate أخضر.
- route rewrite في Risk وطلب `expectedFlightId` في Diagnostic استُخدما للتشخيص فقط، ولم يُعدلا الكود.
- لا HIL، لا board، لا طيران فعلي، ولم يُنفذ أي إصلاح أو UI في هذه الجلسة.
