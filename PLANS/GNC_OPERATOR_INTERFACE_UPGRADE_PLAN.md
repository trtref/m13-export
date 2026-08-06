# J-GNC-UI — خطة ترقية واجهة تشغيل وتحليل GNC

> **الحالة:** مكتمل في 2026-07-28 — أُغلقت `J-GNC-UI-00..07` وجميع
> أولويات التدقيق `J-GNC-UI-POST05-01..04`. لا يبقى بند تنفيذ مفتوح داخل
> هذه الخطة؛ أي قدرة جديدة تبدأ بعقد/خطة مستقلة ولا تعيد فتح الواجهة
> القديمة.
> **السطح الأساسي:** `web/src/views/stage3/GncFlowView.vue` مع
> `web/src/components/gnc/GncLiveComparisonPanel.vue` وما يلزمهما من
> مكوّنات عرض مشتركة وعقود بيانات.
> **السطح upstream:** `web/src/views/stage2/Page26Trajectory.vue` يبقى سطح
> تأليف/اختيار مرجع المهمة؛ يصل منه السياق والمرجع إلى GNC، ولا يتحول إلى
> cockpit أو dashboard مكرر.
> **نوع العمل:** تصميم وتنفيذ واجهة مرحلي؛ لا تغيّر خوارزميات التوجيه أو
> الملاحة أو التحكم، ولا تدّعي وجود بيانات أو endpoints قبل التحقق منها.
> **المراجع غير السلطوية:** صورة لوحة تتبّع فضائي/محطة تشغيل، وصورة لوحة
> مراقبة latency/rate/key operations، وصورة M13 Ground Control / Flight
> Telemetry قدّمها المستخدم، ولقطة واجهة GNC الحالية، وموك HTML ثابت
> `~/Downloads/gnc.html` (لوحة GNC عربية RTL، فُحص 2026-07-26)، ومرجع
> [Grafana dashboard best practices](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/best-practices/)
> (اطّلاع 2026-07-26). تُستخدم للتسلسل البصري وهندسة المعلومات والحوكمة،
> لا كقوالب تُنسخ حرفياً ولا كبديل عن قواعد المشروع. الموك تحديداً يولّد
> كل أرقامه داخلياً؛ لا يُنقل منه سطر كود واحد.

---

## 1. الهدف

تحويل واجهة GNC إلى **محطة قرار هندسية واحدة** تحكي قصة تشغيلية متدرجة
وتساعد المشغّل على الإجابة عن ثلاثة أسئلة رئيسية:

1. **هل هذا التصميم/التشغيل جاهز؟**
   - ما المركبة والمهمة والتشغيل والمصدر والزمن؟
   - هل النتيجة ضمن قيود المهمة وسلطة النظام؟
2. **أين بدأ الانحراف؟**
   - أين مرجع المهمة، والـbaseline التشخيصي، والتشغيل الحالي؟
   - ما أول حدث أو interval تغيّر عنده الحكم؟
3. **لماذا حدث، وأين أتصرف؟**
   - هل السبب Navigation أم Guidance أم Control أم Allocation/Actuation؟
   - ما الرسم والدليل والإعداد المرتبط بالسبب؟

النتيجة المطلوبة ليست dashboard استعراضياً، بل سطحاً تشغيلياً صادقاً
يجمع المسار والهوية والصحة والقيود والتشخيص في سياق زمني واحد.

---

## 2. ما يُستفاد من المراجع

### 2.1 الصورة المرجعية

| عنصر الصورة | التكييف المناسب لواجهة GNC | ما لا يُنقل |
|---|---|---|
| شريط الحالة العلوي | هوية المركبة والمهمة والتشغيل، طور الطيران، حالة الاتصال، `DESIGN_RUN / REPLAY`، زمن العينة؛ ويظهر `PREDICTED` كدور دلالي مستقل | اسم تجميلي أو حالة اتصال بلا مصدر وزمن |
| لوحة معلومات الجهاز | ملخص المركبة، جودة حل الملاحة، نمط GNC، حالة المشغلات والقيود | بطاقات Battery/Storage غير المرتبطة بقرار GNC |
| المشهد المركزي الكبير | مرجع المهمة والـbaseline التشخيصي والتشغيل الحالي، وضع المركبة، المحاور، LOS، نقطة الاعتراض وممر الطيران | خلفية سينمائية تقلل وضوح البيانات |
| اللوحة السياقية اليمنى | `Moment/Cause Inspector` للعينة أو الحدث المختار، مع السبب والدليل والفعل التالي | تكديس بطاقات ثابتة لا تتغير مع الزمن أو الاختيار |
| المخطط القطبي | تمثيل مشروط للمهمّة: LOS az/el داخل FOV، أو gimbal/control-authority envelope عندما تكون هذه هندسة القرار | مخطط راداري دائم لمهمات لا تملك seeker/LOS أو علاقة اتجاهية |
| الـHUD فوق المشهد | كميات ذات معنى مكاني مباشر: اتجاه السرعة، زاوية المسار، LOS، خطأ الاتجاه | مؤشرات زخرفية أو أرقام بلا وحدة وإطار مرجعي |
| الرسوم السفلية | منحنيات متزامنة للأوامر والاستجابة والأخطاء والابتكارات والمشغلات | رسوم بلا محاور ووحدات أو نسب غامضة |
| الألوان المحدودة | نظام دلالي للحالة والاقتراب من الحدود والتجاوز | استعمال السماوي لكل شيء أو الاعتماد على اللون وحده |

#### 2.1.1 ترجمة اللوحات الأربع إلى أوضاع عمل

تُستفاد بنية الصورة المركّبة كأربع **زوايا قرار**، لا كأربع صفحات أو
dashboards مستقلة:

| كتلة الصورة | وضع GNC المقابل | التحويل الدلالي |
|---|---|---|
| الحالة والديناميكيات في الأعلى | `Compare` | verdict والمسار الحالي ومرجع المهمة والـbaseline والأحداث ذات الصلة |
| الوحدات والأنظمة الفرعية | `Diagnose` | سلسلة `Sensors → Navigation → Guidance → Control → Allocation → Actuation` مع حالة كل عقدة وسببها |
| العدّ التنازلي والفحص القبلي | `Readiness` | تسلسل جاهزية قائم على شروط حقيقية، لا مؤقّت سينمائي |
| الموجات والطيف والتحليل | `Evidence` | الرسوم المتزامنة والقبول والهوامش وMonte Carlo والمنشأ وإعادة الإنتاج |

ترتيب هذه الأوضاع يتبع سؤال المشغّل وحالة التشغيل، ولا يفرض أن يمر
المشغّل بها خطياً أو أن تملك كل واحدة store أو route مستقلاً.

### 2.2 خط الأساس المرئي للواجهة الحالية

لقطة الواجهة الحالية تثبت أن Live Lab ليس ناقص telemetry أو evidence؛ فهو
يعرض بالفعل `SIGNED VEHICLE` وحالة القفل والحكم، ومرجع المهمة وبصماته،
والبرنامج المؤلف مقابل ما طار فعلياً، وتحذيرات التشغيل، وسبب نهاية run،
ودليل fault injection، ورسوم command/measurement/error، و`Moment
Inspector`. لذلك **المشكلة الأساسية ترتيب القرار والهوية والزمن، لا إضافة
مزيد من البطاقات**.

الجرد الأولي من اللقطة — ويُعاد إثباته من الكود والـwire في
`J-GNC-UI-00` — هو:

| الموجود حالياً | القيمة التي يجب حفظها | الفجوة المرئية التي تعالجها الخطة |
|---|---|---|
| `Invalid` مع miss/apogee | حكم سريع وKPI حقيقية | الحكم لا يقود مباشرة إلى السبب الأول؛ وقد تظهر terminal KPI رغم أن run انتهى عند horizon |
| `No-control simulation` و`Active Mission reference` | baseline تشخيصي ومرجع مهمة كلاهما مفيدان | كلمة reference/baseline لا تكفي؛ الدوران مختلفان ويجب ألا يختلطا مع current closed-loop |
| `Guidance program — what actually flew` مقابل `AUTHORED PROGRAM` | مقارنة authoring/runtime ممتازة | تُربط mode transitions بالـtimeline والمشهد بدلاً من بقائها شريطاً منفصلاً |
| run advisories وend-state وfault evidence | أدلة صريحة لا يجوز فقدها | تظهر كشرائط متجاورة متساوية الوزن بدل سلسلة `verdict → cause → event → evidence` |
| range/altitude وZM tracking | تمثيل هندسي وتشخيصي غني | الرسم الكبير لا يعلن فوراً أي مسار mission/current/diagnostic، وكثافة السلاسل تضعف سؤال القرار |
| `Moment Inspector` وkey moments | نواة صحيحة للتصفح الزمني السببي | المساحة ضيقة والارتباط بالـverdict والإعداد التالي غير مكتمل |
| `Numbers / Charts` | كلا التمثيلين مطلوب للتدقيق | هذا اختيار widget لا وضع عمل؛ يصبح اختياراً ثانوياً داخل `Readiness/Compare/Diagnose/Evidence` |
| سكّتا الأيقونات والـinspectors | وصول سريع للأدوات والتفاصيل | icon-only يرفع كلفة الاكتشاف؛ الوضع/السؤال النشط يجب أن يكون معنونا |
| controller-class acceptance reference | provenance وbenchmark صريحان | المرجع غير المحسوب من run الحالي لا يزاحم الدليل التشغيلي؛ ينتقل إلى `Evidence` أو يظهر عند وجود grade |

**القرار التصميمي:** لا تعاد كتابة الأدلة الموجودة ولا يُنشأ dashboard
جديد. يُعاد توزيعها فوق نفس الحقيقة إلى أوضاع عمل، ويصبح المشهد المكاني
فهرساً للأدلة: اختيار نقطة/حدث يحرّك الـMoment Inspector والرسوم إلى الزمن
نفسه.

#### 2.2.1 أصول قائمة يجب إعادة استخدامها وحمايتها

يُثبت `J-GNC-UI-00` اختبارات عدم تراجع للأصول الآتية قبل نقل layout:

- `GncEngineeringEventStrip` وربط الحدث بالمؤشر الزمني.
- `GncMomentInspector` وinterval analysis والـlinked cursor.
- chart focus workspace وأدوات zoom/pan/reset وإضافة الطبقات.
- صفحات الرسوم الحالية وpresets الإشارات، ولا سيما Navigation وGNC
  diagnostics وterminal/seeker.
- acceptance metrics ومنشؤها وسبب عدم توفرها.
- `GncSimSettingsGate` و`GncReviewCard` والتحقق قبل التوقيع.
- effective guidance program وfault evidence وrun advisories/end-state.

هذه القدرات لا تُنسخ إلى مكوّنات موازية؛ إما تُعاد استضافتها أو تُحاط بعقد
عرض مشترك. كما لا تُعدّ المساحة السوداء في لقطة قديمة دليلاً على عيب عرض
قبل إعادة إنتاجها: `MainLayout.vue` يسمح حالياً لمسار Stage 3 بعرض
`max-w-none`. تُلتقط baseline حديثة على دقات التشغيل المستهدفة قبل تغيير
قيود العرض.

### 2.3 مرجع Grafana — ما يُنقل إلى GNC

| مبدأ Grafana | التكييف المناسب لواجهة GNC | بوابة الخطة |
|---|---|---|
| كل dashboard يروي قصة أو يجيب عن سؤال | تنظيم السطح حول `جاهز؟ → أين انحرف؟ → لماذا؟`، لا حول قائمة telemetry أو schema | لكل view سؤال معلن ومخرج قرار واضح |
| تقليل الحمل الإدراكي | ملخص قرار صغير، ثم drill-down؛ لا تُعرض كل الأدوات والرسوم والحقول في الطية الأولى | لا يزيد الملخص الافتراضي على 4 KPIs قراريّة |
| dashboard هرمي مع drill-down | `verdict/KPI → event/interval → chart → subsystem inspector → rerun` | كل failure يملك مسار انتقال قابل للاختبار |
| directed browsing بدل البحث العشوائي | التنبيه أو الحدث يفتح الرسم والزمن والقسم المرتبط، لا يترك المشغّل يتنقل بين 7 تبويبات و14 inspector بالتخمين | الوصول إلى دليل السبب من الحكم في نقرَتين كحد مستهدف |
| compare like with like | الحالي وأي مسار مقارنة مختار على الوحدة والإطار والمحور نفسها؛ الخطأ لا يُخلط مع القيمة المطلقة | chart contract يرفض المقارنات غير المتجانسة |
| meaningful color + normalized axes | ألوان السلاسل ثابتة، وألوان الحالة محجوزة للأحكام؛ `authority/limit utilization` يُعرض كنسبة من الحد مع raw value في التفاصيل | اختبار دلالة اللون والحدود والمحاور |
| variables/templates تمنع نسخ dashboards | vehicle/mission/run/source/time range/work mode سياق واحد قابل للتبديل؛ presets تغيّر العرض لا تنسخ الصفحة | لا dashboard لكل مركبة أو خوارزمية |
| تجنب dashboard sprawl | تطوير Live Lab القائم؛ لا إعادة مسار `Analysis/Dashboard` الذي أزيل لكونه مكرراً | اختبار يمنع عودة switch أو surface مكرر بلا قرار صريح |
| refresh بحسب معدل تغير البيانات | Auto-run مؤجل بعد استقرار التعديل، مع `pending/stale`; الأدوات المكلفة manual | سياسة refresh/run budget مكتوبة ومقاسة |
| إضافة وصف للـdashboard والـpanels | لكل رسم وصف قريب يشرح السؤال، المصدر، الوحدة، الإطار، العتبة ومعدل العينة | لا chart تقني بلا description contract |
| الحذر من stacking | لا stacking افتراضي لإشارات GNC الفيزيائية لأنه يخفي component أو violation | stacking يحتاج مبرراً واختباراً |
| version-controlled dashboards | layout، chart specs، presets ودلالات اللون تبقى في الكود والسجلات المختبرة | لا تحرير إنتاجي ad-hoc يصنع حقيقة غير مراجَعة |

### 2.4 حدود نقل USE/RED/Golden Signals

لا تُطبّق استراتيجيات مراقبة الخدمات حرفياً على فيزياء GNC:

- **RED** (`rate/errors/duration`) مناسب لصحة خدمة التشغيل والمحاكاة:
  معدل requests/runs، أخطاء التشغيل، ومدة التنفيذ.
- **USE** مناسب لموارد المنصة/المتصفح/الخادم، لا ليحكم جودة قانون التوجيه.
- سطح القرار الفيزيائي يستخدم استراتيجية GNC خاصة:
  **Outcome · Integrity · Authority · Timing**.

| المحور | السؤال | أمثلة صادقة عند توفرها |
|---|---|---|
| Outcome | هل تحققت غاية المهمة؟ | miss/terminal condition/constraint verdict |
| Integrity | هل أستطيع الثقة في الحالة المقدّرة؟ | innovation، covariance، measurement validity |
| Authority | هل التوجيه والتحكم والمشغلات قادرون على تنفيذ الأمر؟ | command tracking، saturation، remaining authority |
| Timing | هل القرار والبيانات في الزمن الصحيح؟ | sample age، phase reachability، run duration/latency |

تُفصل صحة خدمة المحاكاة عن صحة GNC الفيزيائية بصرياً ودلالياً؛ نجاح HTTP أو
سرعة التشغيل لا ينتجان verdict أخضر للتوجيه والتحكم.

#### 2.4.1 ما يُنقل من لوحة مراقبة الأداء

| عنصر الصورة | التكييف المناسب داخل GNC | الحظر الدلالي |
|---|---|---|
| Latency `p50/p95/p99` | زمن dispatch/run/trace-decode أو UI update ضمن نافذة زمنية معلنة | لا يُسمّى host p99 بـWCET ولا يثبت real-time flight |
| Rate `ops/s` | runs/min، samples/s أو event throughput عندما يغيّر تشخيص stall/backpressure | لا يُفسّر معدل الخدمة كجودة guidance/control |
| Error percentage | run failures/timeouts/cancellations/schema rejects مع denominator واضح | لا يحوّل فشل الخدمة الـphysical verdict إلى PASS أو FAIL |
| Apdex + threshold | `Operator-response SLO` معرف ومصدره ونافذته معلنة، إن احتاجه التشغيل | لا يُستخدم “GNC health score” أو نسبة رضا غامضة |
| Key Operations table | مراحل pipeline الفعلية مع count وp50/p95/p99 وerror rate ورابط للأثر | لا تُعرض أسماء endpoint/DB داخل الطية الأولى بلا سؤال تشغيلي |
| Overview/DB/External tabs | ملخص Runtime ثم drill-down لمصدر البطء أو dependency | لا تنشئ work modes منافسة لـReadiness/Compare/Diagnose/Evidence |

تدخل هذه المعلومات في `Evidence → Runtime`، ويصل إليها محور `Timing` عند
وجود stale/stall/timeout. لا تظهر بجانب outcome الفيزيائي كأنها من النوع
نفسه. تبقى صحة الخدمة وصدق الفيزياء حكمين مستقلين قد يختلفان: تشغيل سريع
يمكن أن يكون فيزيائياً فاشلاً، وتشغيل فيزيائي صالح يمكن أن تكون خدمته
بطيئة.

### 2.5 مرجع Ground Control / Flight Telemetry وحدود السطح

هذه الصورة هي الأقرب إلى لغة GNC التشغيلية، لكن معظمها ينتمي دلالياً إلى
GCS الحي الموجود فعلاً، لا إلى Stage 3 وحده:

- `/gcs/:flightId/live` يملك TopBar للمهمة وT+ والطور وحالة الرابط،
  و`TelemetrySourceBanner` وpredictive trajectory.
- `GcsAnalysisView` يملك KPI strip وphase timeline وتحليل telemetry.
- `ReplayPlayer` يملك الأحداث والمؤشر الزمني، و`PredictiveTrajectoryLayer`
  يملك trajectory وσ₁/σ₃.
- `GncLiveComparisonPanel` يملك المقارنة والـlinked cursor والـMoment
  Inspector وEngineering Event Strip.

لا تعيد الخطة بناء هذه الأسطح. تُستفاد الصورة لتوحيد العقود واللغة
البصرية مع إبقاء سلطة كل surface مستقلة.

| عنصر الصورة | ما يدخل إلى GNC Live Lab | ما يبقى في GCS أو يُحجب |
|---|---|---|
| Vehicle/run/campaign + phase + T+ | run/vehicle/mission/source + phase + time basis واضح | live link/arming تبقى في GCS |
| KPI strip | أربعة KPIs مشروطة بالمهمة في الطية الأولى، والباقي drill-down | Battery Bus أو radio power لا يظهران بلا telemetry field حقيقي |
| Altitude measured + predicted apogee | measured/current مع `PREDICTED` موثق المصدر والأفق وعدم اليقين | لا dashed prediction من extrapolation داخل Vue |
| Actual vs planned trajectory | Mission reference/current أو زوج مقارنة متجانس | لا يختزل diagnostic baseline إلى planned |
| Range limit/keep-out band | limit/geometry سلطوي بوحدة وإطار وإصدار وشدة | لا red band hardcoded أو مأخوذ من screenshot |
| Burnout/phase markers | events ذات timestamp على المؤشر المشترك | لا phase مشتق محلياً إذا كان backend ينشره |
| Attitude + fin actuators | estimated attitude وcommanded/measured actuator مفصولان | لا تسمية fin command بأنه actual position |
| System Health | سلسلة §5.9 القابلة للتفسير | لا نسخ FDIR nominal أو Battery status بلا source |
| Event Log | Engineering Event Strip مع severity/source/jump-to-time | لا قائمة نصية منفصلة عن الرسوم والزمن |
| Link + MCAP REC | source/freshness/recording artifact provenance عند توفرها | لا `REC` إن لم توجد جلسة تسجيل مؤكدة |

**حدود عدم التكرار:**

- Live Lab سطح design/simulation/replay؛ لا يكتسب أوامر flight-critical مثل
  arm/launch.
- GCS يظل سطح live hardware/flight operations. أي تحسين له يكون في خطته
  واختباراته، لا كتوسع صامت لهذه الخطة.
- يمكن استخراج presentation helpers/tokens مشتركة للهوية والطور والزمن
  والمنشأ، لكن لا store مشترك يخلط draft/run truth مع live flight truth.
- demo controls والـmock telemetry الموجودة في بعض أسطح GCS لا تُستخدم
  كمصدر لقيم Live Lab، وتبقى موسومة بوضوح عند اختبار التكامل.

### 2.6 موك `gnc.html` — ما يُستخرج وما يُرفض

**التصنيف:** صفحة HTML واحدة ثابتة (522 سطراً) تولّد كل أرقامها من مُكامل
مزيّف داخل `<script>`؛ لا اتصال بأي backend، ولا مصدر لأي قيمة. قيمتها
**تخطيط بصري وترتيب معلومات فقط**، وكودها غير قابل للنقل بأي حال.

**ما يفتح فجوة حقيقية — يدخل النطاق بعد إثبات المصدر:**

| عنصر الموك | الحالة المثبتة في الواجهة | الحكم |
|---|---|---|
| شريط الوقود المتبقي % | `fuel_remaining_pct` موجود في `web/src/api/awareness.ts` بلا أي مستهلك UI | يسدّ مخالفة Rule #10 قائمة؛ لا يحتاج backend جديداً |
| مخطط ارتفاع×مدى: current + reference متقطّع + Q على محور ثانٍ، يُرسم تدريجياً | Plotly بعد التشغيل فقط؛ الحيّ sparklines مفردة | يدعم §5.4/§5.6 مباشرة، ويخضع لعقد §5.6 (like-with-like، محورا Y مبرَّران) |
| مؤشر TVC ثنائي المحور (Y/Z داخل حلقة حدّ) | لا يوجد عرض gimbal؛ `FinGauges` للزعانف فقط | تمثيل ملائم لشكل الكمية (§مبدأ 8)، مشروط بحقل wire حقيقي وعقد §5.12 للحد |
| عدّاد الانطفاء + الذروة المتوقعة حيّاً | الذروة post-run فقط | مشروط بعقد `prediction_*` كاملاً في §5.12؛ لا extrapolation داخل Vue |
| شريط أحداث بأزمنة T+ (إشعال → max-Q → ماخ 1 → انطفاء → قمة) | `GcsLiveView` أطوار مصلَّبة؛ `GncEngineeringEventStrip` أحداث تحليلية | سدّ جزئي لـ§5.7 فقط إذا كان `event_source` سلطوياً و`time_basis` معلناً |

**ما هو مكرر — يُحظر إعادة بنائه:** الـADI موجود ومُتقن في
`web/src/components/gcs/AttitudeHorizon.vue` وفيه حالة «لا تليمتري» وفق
Rule #36 (الموك ليس فيها)؛ وماخ/Q/الدفع/المعدلات/الزعانف في
`web/src/components/perceptual/HudOverlay.vue`؛ وساعة MET وشريط الأطوار
موجودان. أي نسخة موازية تخالف §2.2.1 و§4.2.

**ما هو vaporware في الموك — يُرفض نصاً:** ضغط الهيدروليك `207 بار`، زمن
الاستجابة `18 م.ث`، تشبّع المشغّل، خطأ الانحراف الجانبي، زاوية الهجوم α،
`ΔV/2950`، **وقائمة السلامة كاملة** (IMU-A/B، «11 قمراً»، `-92 dBm`،
`28.4 V`، حرارة خليج المشغّلات). لا شيء منها على الـwire؛ نقلها يخرق
Rule #37 و#16 و#36 ومبدأ 10 ومعيار القبول 8 و31.

**تعارضات تقنية عند أي اقتباس بصري:**

| المحور | الموك | المشروع | القرار |
|---|---|---|---|
| التوكنز | `#141414/#1c1c1c/#5E9FE8` | `#08090a/#0f1011/#4fb8d6` | إعادة تعيين إلزامية إلى توكنز `main.css`؛ لا نسخ ألوان |
| الخط العربي | `Noto Sans Arabic` | `IBM Plex Sans Arabic` محلي | يُستخدم خط المشروع؛ لا اعتماد شبكي |
| الرسم | Canvas 2D يدوي | Plotly للتحليل + SVG للمسار الحيّ | لا نهج ثالث (Rule #23)؛ يُنفَّذ SVG على المسار الحيّ |
| الاتجاه | `dir="rtl"` مثبَّت | تبديل حسب locale + logical properties | يُحتفظ بمنطق logical properties فقط |

### 2.7 نتائج تحقق مثبتة من الكود — مدخل إلزامي إلى J-GNC-UI-00

هذه نتائج مُتحقَّق منها بالقراءة المباشرة في 2026-07-26، وتُعدّ **جزءاً
منجزاً** من جرد §8/J-GNC-UI-00 لا بديلاً عنه. الجرد يبقى ناقصاً حتى
تُغطّى بقية الأسطح.

**(أ) جرد `TelemetryFrame` الفعلي** — `web/src/api/gcs.ts`:

| موجود على الـwire | غائب تماماً |
|---|---|
| `t`، `alt` (فوق منصة الإطلاق لا MSL)، `speed`، `vz`، `g`، `q`، `thrust`، `pitch`، `roll`، `yaw`، `lat`، `lon`، `phase`، `mock?`، `vel_n/e/d?`، `mach?`، `speed_of_sound?`، `omega_body?`، `fin_deflections?` الفعلية بعد المشغّل | AoA، TVC gimbal، الوقود %، ΔV، cross-track، الذروة المتوقعة، صحة كل مستشعر، RSSI، الجهد، الحرارات، حالة التسجيل |

هذا يجيب مباشرةً عن سؤال §12: «هل Battery Bus وlink budget وFDIR status
وfin measured position وrecording state موجودة على wire؟» — **لا**. تبقى
غائبة لا placeholders.

**(ب) مخالفتان كانتا قائمتين لمبدأ 9 «لا حسابات في طبقة العرض» ومبدأ 10،
وأُغلقتا في 2026-07-26:**

1. **[مغلقة] ماخ كان يُحسب في Vue بثابت مستوى البحر.** في
   `HudOverlay.vue`:
   `mach = speed / (soundSpeed ?? 343)`، والتعليق نفسه يقرّ بأن نموذج
   الغلاف الدقيق في C++. الأثر ليس تجميلياً — عند 11 km وفق ISA:

   ```text
   a = sqrt(gamma * R * T) = sqrt(1.4 * 287.05 * 216.65) = 295.1 m/s
   M_displayed / M_true = 295.1 / 343 = 0.860   → أقل بـ 14%
   عتبة النطاق الأحمر 1.2 لا تُبلَّغ إلا عند M_true = 1.2 / 0.860 = 1.40
   ```

   أي عتبة عابرة للصوت مزاحة نحو 40% تُعرض للمشغّل كقياس. مخالفة
   Rule #37 و#34 ومعيار القبول 8.
2. **[مغلقة] الزعانف والمعدلات كانت تُستبدل بأصفار صامتة.**
   `HudOverlay.vue` كان يعلن
   نصاً أنها «ليست على الـframe بعد»، ثم يعيد `[0,0,0,0]` و`[0,0,0]`
   افتراضياً. النتيجة أن `FinGauges` و`RatePyramid` يعرضان `0.0°`
   كقيمة مقاسة لا كـ`غير متاح`. مخالفة Rule #13 fail-loud و#36 ومبدأ 10
   ومعيار القبول 13.

**(ج) بيانات يتيمة (Rule #10):** `fuel_remaining_pct` في
`web/src/api/awareness.ts` تعبر الـwire ولا يستهلكها أي مكوّن.

**بوابة إضافية على P0:** تُصحَّح (ب1) و(ب2) قبل أي عمل تمثيلي في
`J-GNC-UI-03/04`؛ إما نشر `mach` و`fin_deflections` و`omega_body` من
المصدر السلطوي، أو إظهار `غير متاح` مع السبب. لا يُبنى تمثيل جديد فوق
قيمة مشتقة في الواجهة أو صفر صامت.

> **الحالة: مغلقة في 2026-07-26 — `J-GNC-HUD-TRUTH-P0`.** ينشر المصدر
> السلطوي `mach/speed_of_sound/omega_body/fin_deflections` عبر live REST/WS
> و`lastTelemetry` والأرشيف وreplay والرفع الحقيقي. يستهلك HUD قيمة Mach
> المنشورة فقط، ويحوّل rad/rad·s⁻¹ مرة واحدة عند حد العرض، ويحفظ الصفر
> الفيزيائي الصحيح، ويعرض `غير متاح` مع السبب والمصدر عند الغياب أو فساد
> الشكل. سُجل عقد Rule #14 وعقدا Rule #114، واجتاز التقييم البصري المستقل
> `PASS`. رُفعت هذه البوابة عن `J-GNC-UI-03/04`.

---

## 3. مبادئ التصميم الحاكمة

1. **السؤال قبل الرسم:** كل view وpanel يعلن السؤال الذي يجيب عنه؛ الرسم
   الذي لا يغيّر قراراً أو تفسيراً لا يظهر افتراضياً.
2. **المشهد الرئيسي أولاً:** المسارات الثلاثة والعلاقة بينها تأخذ المساحة
   الأكبر.
3. **صدق المصدر:** لا KPI أو badge بلا مصدر backend حقيقي، أو وسم صريح
   `estimated` / `predicted` / `unavailable`.
4. **قرب الوصف من القيمة:** الوحدة، الإطار المرجعي، الدور الدلالي والمصدر
   تظهر بجوار القيمة، لا في نافذة بعيدة.
5. **الزمن المشترك:** المشهد والرسوم والـtimeline تستخدم مؤشراً زمنياً واحداً.
6. **التفاصيل عند الطلب:** الملخص يعطي verdict؛ النقر أو التوسيع يعرض
   covariance/residuals والتفاصيل.
7. **لا اعتماد على اللون وحده:** اللون يصاحبه نص ورمز ونمط خط.
8. **التمثيل يحفظ شكل الكمية:** السلسلة الزمنية منحنى، والتوزيع scatter،
   والمصفوفة heatmap/ellipse، والهندسة مسار أو إسقاط.
9. **لا حسابات في طبقة العرض:** الواجهة تنسّق وتعرض؛ الفيزياء والـverdicts
   تأتي من المصدر السلطوي.
10. **الحالة الناقصة تفشل بصوت واضح:** البيانات المفقودة تظهر `—` مع السبب،
    ولا تُستبدل برقم افتراضي يبدو مقاساً.
11. **تصفح موجّه:** الحكم أو التنبيه أو الحدث يوجّه إلى الدليل والسبب
    والإعداد، لا إلى صفحة عامة.
12. **المقارنة المتجانسة:** لا تُجمع إشارات مختلفة الوحدة أو الإطار أو
    الرتبة العددية في مقارنة توحي بعلاقة زائفة.
13. **التطبيع للقرار، والخام للتدقيق:** يعرض الملخص نسبة الاقتراب من الحد
    عندما يكون الحد سلطوياً، وتبقى القيمة الخام والوحدة والمصدر متاحة.
14. **لا تكاثر للسطوح:** context selectors وpresets قبل إنشاء route أو
    dashboard جديد؛ النسخ يتطلب سؤالاً تشغيلياً مختلفاً فعلاً.
15. **التحديث بميزانية:** لا إعادة تشغيل أو إعادة رسم أسرع من تغير المدخل
    المفيد؛ كل نتيجة قديمة تحمل stale/pending واضحاً.
16. **التوثيق ملاصق للقرار:** وصف الرسم والعتبة والمصدر والوحدة ومعدل العينة
    متاح من header نفسه، لا من وثيقة منفصلة فقط.
17. **صلاحية الـKPI قبل قيمتها:** لا تُعرض terminal KPI كحكم نهائي إذا لم
    يصل التشغيل إلى terminal condition صالح؛ تعرض `غير متاحة` مع سبب
    الانقطاع، وتبقى القيمة الوسطية — إن لزم عرضها — موسومة بأنها interim.
18. **الأدوار الثلاثة للمسار لا تختزل إلى current/reference:** يُفصل
    `MISSION_REFERENCE` عن `DIAGNOSTIC_NO_CONTROL_BASELINE` عن
    `CURRENT_CLOSED_LOOP` في الاسم والـlegend والنمط والمنشأ.
19. **وضع العمل قبل شكل العرض:** `Readiness/Compare/Diagnose/Evidence`
    هي بنية التنقل العليا؛ `Numbers/Charts` و2D/3D اختيارات تمثيل داخل الوضع
    وليست أوضاع قرار منافسة.
20. **صحة السلسلة ليست رقماً مركباً:** تعرض كل عقدة GNC حالتها وسببها
    ومصدرها وزمنها؛ لا تُختزل الأنظمة إلى “87% healthy” بلا تعريف سلطوي.
21. **التسلسل لا التمثيل المسرحي:** شكل العدّ التنازلي يتحول إلى شروط
    readiness قابلة للإثبات؛ لا يظهر مؤقّت ما لم توجد عملية زمنية حقيقية.
22. **الحالة الحرجة مقروءة بلا تكبير:** لا microtype للـverdict أو السبب أو
    الوحدة أو freshness، ولا icon-only للوجهة أو الوضع النشط؛ تُختبر
    المقروئية على الجهاز والدقة المستهدفين.
23. **مجال الزمن جزء من معنى الرقم:** كل latency أو percentile أو budget
    يحمل `timing_domain` صريحاً؛ زمن host simulation وtelemetry/browser
    وflight-target WCET لا يُجمع ولا يعاد تسميته بين المجالات.
24. **السياق التشغيلي لا يوسّع السلطة:** تشابه الشكل بين Live Lab وGCS لا
    ينقل أوامر arm/launch ولا live semantics إلى Stage 3؛ السياق
    والهوية والمصدر يحددون ما يجوز عرضه وفعله.
25. **التنبؤ والحدود عقود لا زخرفة:** كل predicted curve أو limit band
    يحمل model/source وgenerated-at/horizon/uncertainty أو
    source/frame/version/severity؛ الخط المتقطع أو اللون وحدهما لا يكفيان.

---

## 4. النطاق الصادق

### 4.1 داخل النطاق

- إعادة تنظيم `GncFlowView.vue` و`GncLiveComparisonPanel.vue` كسطح قرار
  GNC متدرج، مع الحفاظ على السلوك التشغيلي القائم.
- ربط مرجع المهمة المؤلف في `Page26Trajectory.vue` بالسطح مع هوية ومنشأ
  صريحين، دون نسخ أدوات التأليف إلى Stage 3.
- إنشاء مكوّنات عرض مشتركة عند الحاجة تحت مسار GNC مناسب بعد مرحلة الجرد.
- شريط هوية وحالة موحّد.
- أوضاع عمل task-oriented: readiness، compare، diagnose، evidence.
- مشهد مسار مركزي وHUD هندسي محدود.
- بطاقات صحة واختصارات قيود.
- رسوم زمنية متزامنة وشريط أحداث.
- سلسلة صحة قابلة للنقر من Sensors إلى Actuation.
- تسلسل readiness صريح مع شرط فاشل وسبب وفعل recovery.
- تمييز `mission reference / diagnostic baseline / current closed-loop`
  إضافة إلى `commanded / measured / estimated / predicted`.
- حجب terminal KPIs أو وسمها interim عندما لا يصل التشغيل إلى شرط النهاية
  الذي يجعلها صالحة للحكم.
- حالات loading، stale، disconnected، unavailable، degraded وerror.
- إمكانية الوصول، الاستجابة للشاشات المختلفة، واختبارات الأداء البصري.
- ربط كل قيمة ببيانات حقيقية موجودة أو إظهارها صراحةً كغير متاحة.
- سياسة refresh/auto-run/run-budget وحوكمة presets والسطوح.
- Runtime observability داخل `Evidence` مع فصل صريح عن الحكم الفيزيائي.
- phase/time/prediction/limit overlays مشتركة الدلالة مع GCS من دون نقل
  صلاحيات التحكم الحي.

### 4.2 خارج النطاق

- تعديل رياضيات `GUIDANCE.cpp` أو قوانين الملاحة والتحكم.
- اختراع KPIs أو تقديرات جديدة في Vue.
- إنشاء dashboard/route مكرر لكل مركبة أو backend أو خوارزمية.
- إنشاء مسار `Analysis/Dashboard` موازٍ دون قرار جديد يثبت أن السؤال
  التشغيلي مختلف وغير مغطى في Live Lab.
- تحويل Stage 2.6 إلى شاشة تشغيل GNC موازية.
- تغيير schema أو endpoint قبل جرد العقود الحالية.
- إضافة خلفية تصويرية أو نموذج مدينة.
- تقديم العرض ثلاثي الأبعاد كبديل عن الرسوم الكمية الدقيقة.
- ادعاء صلاحية للطيران اعتماداً على نجاح العرض أو المحاكاة.
- بناء APM عام أو نسخ DB/external-service dashboard كامل داخل Live Lab.
- تسمية host/browser percentile أو request latency بـflight-loop WCET.
- نقل arm/launch أو أي command authority من GCS إلى Live Lab.
- عرض Battery/Link/recording أو FDIR status غير موجود على wire الحقيقي.

---

## 5. بنية المعلومات المستهدفة

```text
┌ Vehicle · Mission · Run · Source · Phase · t · Freshness ┐
├ Verdict + first cause ─ Outcome ─ Integrity ─ Authority ─ Timing ┤
├ Readiness │ Compare │ Diagnose │ Evidence                ┤
├───────────────┬───────────────────────────────┬───────────┤
│ Context       │ Mission ref + diagnostic      │ Moment /  │
│ on demand     │ baseline + current trajectory │ Cause     │
│               │ Event focus + limited HUD     │ Inspector │
├───────────────┴───────────────────────────────┴───────────┤
│ Events: launch · burnout · mode · reject · saturation · CPA│
├───────────────────────────────────────────────────────────┤
│ Question-scoped synchronized charts · Numbers on demand   │
└───────────────────────────────────────────────────────────┘
```

### 5.1 أوضاع العمل الموجّهة بالسؤال

| الوضع | السؤال الأساسي | المحتوى الافتراضي |
|---|---|---|
| `Readiness` | هل التشغيل/التصميم جاهز، ولماذا؟ | verdict + Outcome/Integrity/Authority/Timing + القيود الفاشلة فقط |
| `Compare` | أين اختلف current عن مرجع المهمة أو baseline التشخيصي؟ | المسارات الثلاثة، delta KPIs، event/interval differences مع اختيار زوج المقارنة صراحةً |
| `Diagnose` | أي subsystem سبّب الانحراف؟ | سلسلة `Sensors → Navigation → Guidance → Control → Allocation → Actuation` ورسومها |
| `Evidence` | ما مصدر الحكم وهل يمكن إعادة إنتاجه؟ | run/vehicle/trajectory identities، validation level، sample cadence، export |

هذه الأوضاع views فوق نفس الحقيقة والهوية؛ ليست dashboards منفصلة ولا
تملك نسخاً مستقلة من البيانات.

`Numbers / Charts` لا يبقى switch أعلى الصفحة يغيّر معنى السطح كله. يكون
اختيار تمثيل داخل الوضع أو الـpanel الحالي: الرسم هو الافتراضي للكميات ذات
الشكل، والأرقام/raw samples متاحة للتدقيق من inspector أو Evidence. كذلك
2D/3D اختيار تمثيل للمشهد نفسه، لا route ولا work mode جديداً.

**الهبوط المعتمد على الحالة:**

- قبل وجود نتيجة: إعداد المصدر والمرجع وحالة readiness المطلوبة للتشغيل.
- بعد نتيجة سليمة: `Readiness`.
- عند failure/violation: الوضع والرسم والزمن المرتبطون بأول سبب قابل للتنفيذ.
- عند اختيار event: الوضع الذي يملك دليله مع تثبيت المؤشر الزمني.
- اختيار المستخدم اليدوي يبقى محترماً؛ لا تقفز الواجهة باستمرار أثناء
  التشخيص.

### 5.2 شريط الهوية والحالة

يتكون الشريط من مستويين ثابتَي المعنى:

1. **هوية وسياق:** vehicle، mission، run، source، phase، timestamp،
   freshness وحالة الاتصال.
2. **قرار وتشغيل:** verdict وسببه الأول، Outcome/Integrity/Authority/Timing
   والفعل الأساسي `Run/Cancel/Rerun`.

تنقل إعدادات الجلسة مثل template/reference/sim settings، وأدوات Design
Envelope/export، إلى مجموعة ثانوية قابلة للكشف من المستوى الثاني؛ لا
تزاحم سبب الفشل أو freshness. يبقى المستويان مرتبطين بالهوية نفسها ولا
يحدث كل منهما مستقلاً.

يعرض، عند توفرها من مصدر حقيقي:

- `vehicle_id` واسم النموذج.
- `mission_id`.
- `run_id` أو replay artifact identity.
- سياق المصدر: `DESIGN_RUN` أو `REPLAY`؛ ويُعرض `PREDICTED` كدور دلالي
  لطبقة أو قيمة، لا كسياق تشغيل.
- طور الطيران ونمط guidance/control الفعال.
- زمن المحاكاة أو timestamp العينة.
- حالة الاتصال وعمر آخر عينة.
- terminal/run validity: هل وصل التشغيل إلى شرط نهاية يسمح بحساب outcome
  النهائي، أم انتهى عند horizon/failure؟

**بوابة القبول:** لا يجوز أن يتغير run أو vehicle بينما تبقى الرسوم القديمة
معروضة تحت الهوية الجديدة. الانتقال ذري أو تظهر حالة loading واضحة.

### 5.3 ملخص القرار المختصر

يعرض أربعة محاور كحد أعلى في الطية الأولى:

1. **Outcome:** KPI المهمة الفعلي؛ مثل miss/terminal condition.
2. **Integrity:** صلاحية Navigation/estimation.
3. **Authority:** tracking + saturation/remaining authority.
4. **Timing:** freshness/phase reachability/run state.

تتغير KPI النتيجة حسب نوع المهمة؛ `apogee` لا يبقى KPI رئيسياً لمجرد أنه
متاح إذا لم يكن قرار المهمة متعلقاً به. Envelope violations تظهر تحت المحور
الذي أثّر في الحكم أو في قائمة القيود الفاشلة، لا كبطاقات دائمة تزيح القرار.

كل محور يعرض verdict مختصراً وسبباً واحداً قابلاً للتنفيذ، ويفتح التفاصيل
عند الطلب. لا تعرض البطاقة نسبة مركبة مثل “الصحة 87%” ما لم يكن تعريفها
ومصدرها وحدودها موثقة.

**بوابة صلاحية الـOutcome:** إذا انتهى التشغيل عند simulation horizon أو
failure قبل terminal condition المطلوبة، لا يُعرض miss/CPA/terminal
error كحكم نهائي لمجرد أن backend أعاد رقماً وسطياً. يعرض Outcome:
`غير متاح — terminal condition not reached`، ويقود Timing إلى حدث الانقطاع
وإعداد horizon ثم rerun. يمكن عرض القيمة الوسطية في التفاصيل فقط بوسم
`INTERIM · not a terminal KPI`.

### 5.4 المشهد المركزي

- يعرض ثلاثة أدوار مستقلة عند توفرها: مرجع المهمة
  `MISSION_REFERENCE`، وbaseline بلا تحكم
  `DIAGNOSTIC_NO_CONTROL_BASELINE`، والتشغيل المغلق الحالي
  `CURRENT_CLOSED_LOOP`.
- يختار المشغّل زوج المقارنة عند ازدحام المسارات؛ لا يختزل النظام النوعين
  الأولين إلى label عام `reference`.
- اتجاه الحركة واتجاه الجسم عند العينة المختارة.
- نقطة الهدف أو الاعتراض وLOS عندما تكون ذات صلة.
- ممر أو حدود flight envelope إن كانت متاحة.
- marker واضح للأحداث الرئيسية.
- اختيار 2D/3D بحسب كفاية التمثيل، لا بقصد الإبهار.
- legend ثابت يوضح معنى كل خط ونمط.

**المشهد مشروط بالمهمّة:**

- الافتراضي: trajectory 2D يحافظ على المحاور والوحدات والإطار، ويعرض
  reference/baseline/current والأحداث.
- 3D اختياري عندما يضيف معلومة مكانية لا يحفظها 2D، ولا يحل محل الرسوم
  الكمية.
- terminal/seeker diagnosis: عرض قطبي LOS az/el داخل FOV أو gimbal
  envelope إذا كانت البيانات موجودة.
- لا يُعرض polar/radar أو خريطة جغرافية لمهمة لا تملك كمية مكانية مناسبة.

### 5.5 الـHUD الهندسي

يقتصر على الكميات التي لها علاقة مكانية مباشرة بالمشهد:

- flight-path angle.
- heading/track error.
- LOS angle/rate.
- cross-track أو vertical-track error.
- body/velocity axes.

كل كمية تحمل الوحدة والإطار، مثل `deg · NED` أو `m · cross-track`.
الكميات التشخيصية غير المكانية تبقى في الرسوم أو inspector.

عند استعمال NED يجب ألا يضطر المشغّل إلى استنتاج أن `D < 0` يعني ارتفاعاً
موجباً: يظهر axis label والإطار بوضوح، ويعرض الـtooltip القيمة الأصلية
والصيغة التشغيلية المفهومة، من دون إخفاء التحويل أو تغيير الحقيقة.

### 5.6 الرسوم المتزامنة

المجموعة الأولية المرشحة، بعد التحقق من توفر البيانات:

- مسار المقارنة المختار مقابل القياس/التقدير للموضع والسرعة.
- commanded مقابل actual للاتجاه أو المعدلات.
- cross-track وvertical-track error.
- EKF innovations أو covariance بما يلائم شكلها.
- أوامر المشغلات مقابل الموضع الفعلي وحدود rate/position.
- `AoA / q / g-load` مقابل الحدود.

المؤشر الزمني، zoom، pan، selection والـtooltip يجب أن تتزامن بين الرسوم
وبين موضع المركبة في المشهد.

**عقد الرسم:**

- أي زوج مقارنة من mission-reference/diagnostic-baseline/current يستخدم
  المحور والوحدة والإطار نفسيهما.
- error/delta لا يُخلط بالقيمة المطلقة إن كان اختلاف الرتبة يخفيه.
- المقارنة بين قيود مختلفة تعرض `% of authoritative limit` في summary،
  مع raw value + limit + unit في التفاصيل.
- المحوران Y يُستخدمان فقط لوحدتين مختلفتين لهما علاقة قرار واضحة، مع
  labeling صريح؛ لا يُستخدمان لإنقاذ رسم مزدحم.
- stacking معطل افتراضياً لإشارات GNC؛ تفعيله يحتاج مبرراً موثقاً.
- current = cyan، mission reference = gray dashed، diagnostic no-control
  baseline = violet dotted، command/target = gold كافتراض دلالي؛
  green/amber/red محجوزة للـverdict والحدود.
- header كل رسم يعرض أو يفتح: السؤال، الوصف، المصدر، الوحدة، الإطار،
  sample cadence، threshold/limit، والـapproximation/validation level.

### 5.7 شريط الأحداث

يعرض أحداثاً ذات timestamp حقيقي، منها عند توفرها:

- launch/release.
- burnout أو stage transition.
- guidance/control mode switch.
- navigation degradation/recovery.
- actuator saturation.
- envelope warning/violation.
- closest point of approach.
- simulation-horizon stop أو terminal-condition-not-reached.
- end of run أو failure.

اختيار حدث ينقل كل المشاهد إلى العينة نفسها، مع الاحتفاظ بسياق ما قبل الحدث
وما بعده.

### 5.8 سلسلة التفسير السببي

المسار الإلزامي:

```text
Verdict/KPI
  → الحد أو الاختلاف الذي غيّر الحكم
  → event أو interval وزمنه
  → الرسم الذي يحمل الدليل
  → subsystem inspector المسؤول
  → الإعداد/المدخل المرتبط أو "لا يوجد فعل مشغّل"
  → rerun ومقارنة النتيجة السابقة بالجديدة
```

- لا يكفي أن يفتح التنبيه تبويباً عاماً.
- إذا لم يكن السبب معروفاً، تظهر `cause not isolated` مع الأدلة المتاحة؛
  لا تُخترع توصية.
- يفرّق السطح بين **symptom** أعلى السلسلة و**candidate cause** و**confirmed
  cause**.
- فتح أكثر من inspector مسموح في وضع خبير، لكن الافتراضي inspector واحد
  مركز؛ تثبيت inspector ثانٍ فعل صريح كي لا تغطي النوافذ العائمة الأدلة.

### 5.9 سلسلة صحة GNC القابلة للتفسير

تعرض السلسلة التالية في `Diagnose`:

```text
Sensors → Navigation → Guidance → Control → Allocation → Actuation
```

لكل عقدة عقد مغلق:

```text
status              # ok/degraded/warning/failed/unavailable
reason_code
reason_text
source
sample_time
run_id
vehicle_id
causal_role         # symptom/candidate_cause/confirmed_cause/not_isolated
linked_event_id
linked_chart_id
operator_action     # action id أو none
```

- الحالة مشتقة في backend أو view model سلطوي موثّق، لا من لون أو heuristic
  داخل template.
- النقر يفتح الحدث والرسم والـinspector عند الزمن نفسه.
- لا تجعل مخالفة downstream كل العقد السابقة حمراء تلقائياً؛ يظهر اتجاه
  السببية ويفصل symptom عن candidate/confirmed cause.
- `unavailable` ليست `ok` ولا تختفي من السلسلة؛ تعرض سبب غياب الدليل.
- لا يوجد score كلي للصحة ما لم يكن تعريفه وحدوده واختباره منشورة.

### 5.10 تسلسل الجاهزية قبل التشغيل

يستفيد `Readiness` من لغة الفحص القبلي في الصورة من دون عدّ تنازلي زخرفي.
الحالات المرشحة — بعد إثباتها في الجرد — هي:

```text
simulation_settings_confirmed
vehicle_identity_bound
mission_identity_bound
mission_reference_bound_or_not_required
run_source_valid
telemetry_or_replay_source_fresh
blocking_validation_clear
ready
```

كل شرط يعرض `pass/fail/unavailable/pending` وسبباً ومصدرًا وفعل recovery
واحداً عند وجوده. لا يتحول `ready` إلى أخضر بسبب نجاح HTTP أو اكتمال
frontend فقط؛ يجب أن تأتي شروطه من العقود السلطوية المناسبة. أي تغيّر في
الهوية أو request fingerprint يعيد تقييم الجاهزية ذرياً.

### 5.11 مراقبة التنفيذ والخدمة

ليست هذه work mode خامسة؛ هي drill-down داخل `Evidence` يفتحها محور
`Timing` عند stall أو stale أو timeout، ويمكن فتحها يدوياً للتدقيق.

**المجالات المنفصلة:**

| `timing_domain` | ما يقيسه | الهوية الإلزامية |
|---|---|---|
| `flight_target_wcet` | WCET/task timing مقاس على target فعلي | board/target profile، binary/build، evidence artifact |
| `host_simulation_service` | queue/dispatch/run/serialization latency | service build، operation، time window |
| `telemetry_transport` | sample age، jitter، drops/backpressure | stream/source، cadence، time window |
| `browser_render` | decode/render/update latency | web build، browser/device، sample count |

لا تستبدل قيمة من مجال قيمة من مجال آخر عند غيابها؛ تعرض `غير متاح` مع
السبب. لا يظهر `flight_target_wcet` أصلاً ما لم توجد أدلة target قابلة
للتتبع.

**المحتوى عند توفر مصدر حقيقي:**

- time-series لـp50/p95/p99 مع نافذة وsample count، لا رقم percentile
  منفرد بلا سياق.
- run/request rate مع الوحدة والـdenominator.
- error/timeout/cancel/superseded rates كفئات منفصلة.
- جدول `Key Operations` مرتب افتراضياً حسب p99 أو error contribution،
  ويعرض operation، count، p50/p95/p99، error rate وsource.
- `Operator-response SLO` اختياري بعتبة ذات مالك وإصدار، ويُوسم
  `SERVICE SLO`؛ لا يسمى Apdex أو GNC score بلا عقد متفق عليه.
- time range مشترك بين الرسوم والجدول، مع بيان إن كانت البيانات
  run-scoped أو aggregate.

لا يتجاوز الملخص الافتراضي في محور `Timing` حالة freshness/run state
وسبباً واحداً. تبقى percentiles والعمليات والتبعيات في drill-down حتى لا
تزاحم القرار الفيزيائي.

### 5.12 سياق التشغيل والطور والتنبؤ والحدود

يعلن السطح دائماً سياقه قبل عرض telemetry:

```text
execution_context = design_run | replay
time_basis        = simulation_elapsed | mission_elapsed | sample_timestamp
```

لا يعرّف Live Lab سياق `live_hardware`؛ هذا السياق ملك GCS. تحميل MCAP في
Live Lab يعني `replay` بهوية artifact، وليس اتصالاً حياً ولا يمنح command
authority.

**الطور والزمن:**

- flight phase المنشور من runtime يعرض مع source وsample time.
- guidance/control mode يظل حقلاً مستقلاً عن flight phase.
- T+/MET لا يظهر إلا مع epoch سلطوي؛ وإلا يستخدم simulation elapsed أو
  sample timestamp باسمه الصريح.
- كل event marker وMoment Inspector والرسم يستخدم time basis نفسه أو
  تحويلاً موثقاً مختبراً.

**عقد التنبؤ:**

```text
prediction_source
prediction_model_id
prediction_generated_at
prediction_horizon
prediction_valid_until
prediction_uncertainty_kind
prediction_uncertainty_value
```

لا يعرض predicted apogee/impact/trajectory بلا هذه الهوية أو ببيانات أقدم
من current sample. إذا لم توجد uncertainty، يظهر ذلك صراحةً ولا يُرسم
confidence band مختلق.

**عقد الحد/المجال:**

```text
limit_id
limit_kind
limit_value_or_geometry
limit_unit
limit_frame
limit_source
limit_version
limit_severity
limit_valid_from
limit_valid_until
```

يُرسم keep-out/geofence/envelope band فقط إذا كان تمثيله ملائماً لشكل
الحد. النقر يفتح المصدر والقيمة والإطار والإصدار؛ لا تُستخدم منطقة حمراء
ثابتة كبديل عن عقد المجال.

**التسجيل:** حالة `RECORDING/RECORDED` تتطلب artifact/session id وحالة
writer مؤكدة. اختيار MCAP مرجعاً أو replay لا يعني أن التسجيل الحالي نشط.

---

## 6. عقد الدلالة البصرية

يجب ألا يُفهم معنى الخط من اللون وحده:

| الدور | الوسم الإلزامي | التمييز البصري |
|---|---|---|
| `MISSION_REFERENCE` | مرجع المهمة | رمادي + خط متقطع + هوية المرجع |
| `DIAGNOSTIC_NO_CONTROL_BASELINE` | baseline تشخيصي بلا تحكم | بنفسجي + خط منقّط + وسم diagnostic |
| `CURRENT_CLOSED_LOOP` | التشغيل المغلق الحالي | سماوي + خط متصل + run identity |
| `COMMANDED` | مأمور | لون + رمز أمر |
| `MEASURED` | مقاس | خط متصل + source sensor |
| `ESTIMATED` | مقدّر | خط متصل مختلف + estimator source |
| `PREDICTED` | متنبأ به | خط منقّط + horizon |
| `LIMIT` | حد | خط/منطقة حد واضحة + قيمة/هندسة ووحدة وإطار ومصدر |
| `PREDICTION_UNCERTAINTY` | عدم يقين التنبؤ | band/ellipse مناسب + مستوى/تعريف احتمالي |
| `EVENT` | حدث runtime | marker + timestamp + source + severity |

تُختار الألوان النهائية بعد اختبار contrast وعمى الألوان. الأخضر/الأصفر/
الأحمر محجوزة أساساً لدلالة الحالة، ولا تستخدم لتمييز سلاسل عادية إذا أدى
ذلك إلى التباس.

---

## 7. عقد البيانات والمنشأ

قبل عرض أي قيمة تشغيلية يجب أن يكون من الممكن ربطها، مباشرة أو عبر view
model موثّق، بالحقول التالية بحسب طبيعتها:

```text
value
unit
frame
semantic_role       # commanded/measured/estimated/predicted/limit/state
trajectory_role     # mission_reference/diagnostic_no_control/current_closed_loop
source
sample_time
run_id
vehicle_id
execution_context    # design_run/replay (live_hardware is GCS-only)
time_basis           # simulation_elapsed/mission_elapsed/sample_timestamp
time_epoch
flight_phase
phase_source
guidance_mode
control_mode
recording_state
recording_session_id
recording_artifact_id
scope                # run/vehicle/session/aggregate
timing_domain        # flight_target_wcet/host_simulation_service/telemetry_transport/browser_render
aggregation          # raw/p50/p95/p99/rate/error_rate
window_start
window_end
sample_count
target_profile
runtime_build_id
slo_threshold
prediction_source
prediction_model_id
prediction_generated_at
prediction_horizon
prediction_valid_until
prediction_uncertainty_kind
prediction_uncertainty_value
limit_id
limit_kind
limit_value_or_geometry
limit_unit
limit_frame
limit_source
limit_version
limit_severity
limit_valid_from
limit_valid_until
quality_or_validity
subsystem            # sensors/navigation/guidance/control/allocation/actuation
subsystem_status     # ok/degraded/warning/failed/unavailable
status_reason_code
causal_role          # symptom/candidate_cause/confirmed_cause/not_isolated
terminal_validity   # valid/interim/not_reached/not_applicable
termination_reason
threshold_or_limit
refresh_state       # current/pending/stale/superseded
description_ref
```

### قواعد التنفيذ

- إذا كان المصدر غير موجود: تعرض الواجهة `غير متاح` مع السبب.
- إذا كانت القيمة estimate: يظهر الوسم بجوارها.
- إذا كانت stale: يظهر عمر العينة ولا تبقى حالة “Connected” خضراء.
- إذا اختلف `run_id` أو `vehicle_id`: تمسح أو تجمّد كل اللوحات معاً حتى
  اكتمال الانتقال.
- أي تحويل وحدات يتم في helper مشترك مختبر، لا داخل templates متعددة.
- أي حقل UI جديد يمر عبر UI → API → runtime → output أو يبقى disabled
  وموسوماً WIP.

### 7.1 سياسة التحديث وميزانية التشغيل

- `Auto-run` يعمل فقط على المدخلات التي تغيّر request الفعلي وبعد فترة
  استقرار محددة ومقاسة.
- أثناء debounce أو التشغيل تظهر `pending`، ولا تبقى النتيجة القديمة
  متنكرة كـcurrent.
- كل نتيجة تربط ببصمة request؛ النتيجة superseded لا تستبدل الأحدث.
- Monte Carlo وMargins وFault Injection والحملات المكلفة تبقى manual ما لم
  تثبت ميزانية منفصلة.
- إعادة الرسم تتبع cadence البيانات المعروضة، لا cadence وصول أحداث UI.
- تغيير zoom/pan/inspector لا يعيد تشغيل المحاكاة.
- تعرض الواجهة run count/superseded count/elapsed عندما يؤثر ذلك في قرار
  المشغّل أو تشخيص stall، لا كزينة.

### 7.2 متغيرات السياق ومنع التكاثر

السياق القابل للتبديل من السطح الواحد:

```text
vehicle
mission
run/trajectory sources
time range/event interval
work mode
chart preset
```

- تغيير المتغير لا ينشئ نسخة dashboard.
- preset يحدد سؤالاً ومجموعة إشارات وترتيباً؛ لا يملك حقيقة أو store منفصل.
- layout المخصص يُحفظ كتفضيل عرض فقط، ولا يدخل في sign-off hash الفيزيائي.
- أي surface جديد يثبت أن له audience وسؤال قرار ودورة حياة مختلفين، وأن
  context/preset/drill-down لا يغطيه.

---

## 8. خطة التنفيذ المرحلية

### 8.1 ترتيب الأولوية داخل المراحل

| الأولوية | النتيجة | ما يمنع الانتقال |
|---|---|---|
| `P0 — Truth` | هوية run/vehicle/source، أدوار المسارات، terminal validity، freshness، timing domain وعقد صحة السلسلة | أي قيمة أو حالة بلا مصدر أو وحدة/إطار أو هوية/مجال زمني |
| `P1 — Decision flow` | Readiness/Compare/Diagnose/Evidence، verdict→cause، الشريط الثنائي والـinspector الواحد | عدم إمكان الوصول إلى الدليل أو recovery من الحكم |
| `P2 — Representation` | المشهد والـHUD والـLOS/FOV والرسوم المتزامنة والاستجابة وإمكانية الوصول | تمثيل لا يلائم شكل الكمية أو لا يحفظ الأحداث |
| `P3 — Polish` | الحركة الدقيقة واللمعان والتخصيص المرئي | أي تراجع في المقروئية أو الأداء أو دلالة اللون |

تمنع بوابات `P0` بدء نقل تجميلي واسع؛ لا يُستخدم polish لإخفاء نقص العقد
أو غياب المصدر.

### J-GNC-UI-00 — الجرد وخط الأساس

> **الحالة: مكتمل في 2026-07-26.** خريطة الجرد السلطوية في
> `docs/audits/gnc_operator_interface_baseline.v1.json`، والتقرير المقروء في
> `docs/audits/2026-07-26-gnc-operator-interface-baseline.md`، وأدلة التشغيل
> واللقطات في
> `docs/audits/evidence/gnc-operator-interface/2026-07-26/`. بوابة الجرد
> الثابتة `8/8`، حزمة الانحدار `411/411`، وPlaywright `2/2`.

- جرد ما يعرضه `GncFlowView.vue` و`GncLiveComparisonPanel.vue` فعلياً،
  بما فيه شريط الأوامر، السكك، الـinspectors، صفحات الرسوم والأحداث.
- تثبيت اختبارات عدم تراجع للأصول المذكورة في §2.2.1 قبل نقلها.
- جرد عقد upstream من `Page26Trajectory.vue` إلى مرجع المهمة المعتمد.
- جرد التداخل مع `GcsLiveView` و`GcsAnalysisView` و`ReplayPlayer` و
  `PredictiveTrajectoryLayer` وتثبيت owner لكل surface/action/component.
- جرد توفر phase/MET/link/recording/power/actuator-position/prediction/limit
  على wire؛ لا تعتمد قائمة KPI الصورة مرجعاً لتوفر الحقول.
- جرد المكوّنات المشتركة الموجودة قبل إنشاء أي مكوّن جديد.
- تتبع كل قيمة ظاهرة إلى store/API/backend وحسابها.
- تصنيف كل كمية حسب الشكل والدور الدلالي.
- جرد telemetry مراقبة التنفيذ المتاحة فعلياً وتصنيف كل مقياس إلى
  `flight_target_wcet/host_simulation_service/telemetry_transport/browser_render`.
- إثبات window/denominator/sample count ومصدر كل percentile/rate/error؛
  عدم توفرها يسجل كاحتياج backend منفصل.
- إثبات هوية ودور كل مسار ظاهر: mission reference أو no-control diagnostic
  baseline أو current closed-loop، ورصد أي label عام يخلطها.
- جرد شروط صلاحية miss/CPA/terminal metrics وربط كل واحدة بسبب النهاية
  الذي يجعلها valid أو interim أو unavailable.
- تثبيت mapping لعناصر اللقطة الحالية كي لا تضيع أثناء إعادة التنظيم:
  verdict/KPIs، active mission reference، effective guidance program،
  advisories/end state، fault evidence، ZM tracking، Moment Inspector،
  controller-class benchmark.
- تعيين كل surface حالي إلى السؤال الذي يجيب عنه، ورصد التكرار والأسطح
  التي لا تغيّر قراراً.
- تثبيت baseline يمنع عودة `Analysis/Dashboard` المكرر.
- حفظ screenshots حديثة على الدقات والأجهزة المستهدفة وخط أساس للأداء
  وإمكانية الوصول؛ التحقق صراحةً من أي dead space أو clipping أو overflow
  قبل علاجه.
- تسجيل الحقول المفقودة كاحتياج منفصل؛ لا اختراع قيم داخل الواجهة.
- رصد كل كمية معروضة **تُشتق داخل طبقة العرض** من ثابت أو تقريب مضمر،
  وكل حقل غير منشور **يُستبدل بقيمة افتراضية صامتة**؛ كلاهما دين يُسجّل
  ويُغلق في P0 لا يُورَث إلى التمثيل الجديد. الحالتان المثبتتان في §2.7(ب)
  نقطة البدء لا القائمة الكاملة.
- اعتماد §2.7 كجزء منجز من هذا الجرد (`TelemetryFrame`، اشتقاق ماخ،
  أصفار الزعانف/المعدلات، يتم `fuel_remaining_pct`) مع إكمال بقية الأسطح.

**المخرج:** خريطة
`question → surface/owner → field → source → execution context/time basis →
semantic/trajectory role → unit/frame → terminal validity →
prediction/limit contract → timing domain/window → refresh cost`.

**بوابة القبول:** لا يبدأ البناء قبل معرفة مصدر كل عنصر في النسخة الأولى.

### J-GNC-UI-01 — نموذج العرض وعقود المنشأ

> **الحالة: مكتمل في 2026-07-26.** أُغلق كنموذج عرض وعقود منشأ فقط؛
> المكوّنات المركّبة في Live Lab هي استضافة مبكرة للعقود وليست إغلاقاً
> لـ`J-GNC-UI-02`. كانت بوابة P0 في §2.7 حاجبة وقت هذا الإغلاق، ثم أُغلقت
> في `J-GNC-HUD-TRUTH-P0` بتاريخ 2026-07-26.

- تعريف استراتيجية `Outcome · Integrity · Authority · Timing`.
- تعريف أوضاع `Readiness/Compare/Diagnose/Evidence` وعقد الهبوط المعتمد على
  الحالة.
- تعريف view model موحّد للهوية والزمن والمنشأ.
- تعريف trajectory-role taxonomy للأدوار الثلاثة، وعقد terminal validity
  وtermination reason للـOutcome KPIs.
- تعريف عقدي subsystem health وreadiness state machine بقوائم حالات مغلقة.
- تعريف timing-domain taxonomy وعقد percentile/window/SLO، واختبار يمنع
  إعادة تسمية host/browser timing إلى flight-target evidence.
- تعريف execution-context/time-basis وعقدي prediction/limit من §5.12،
  وبوابة تمنع `live_hardware` أو command authority داخل Live Lab.
- توحيد حالات `loading/stale/error/unavailable/degraded`.
- تعريف semantic-role tokens والـlegend.
- تعريف chart-description وaxis/normalization/stacking contracts.
- تعريف سياسة auto/manual وrequest/result fingerprint.
- إضافة wire/backend work أولاً إذا أثبت الجرد أن بيانات ضرورية غير موجودة.

**بوابة القبول:** contract tests بقيم non-default تثبت الهوية والمنشأ
والأدوار والوحدات، واختبار run مبتور يثبت أن terminal KPI لا تتنكر كحكم
نهائي.

### J-GNC-UI-02 — الهيكل وشريط الحالة

> **الحالة: مكتمل في 2026-07-26.** أُغلق shell الصفحة وشريط القرار
> والهوية وأوضاع العمل والاستجابة والمفتش الواحد مع pin صريح. لا يعلن هذا
> إغلاق `J-GNC-UI-03/04`؛ أُغلقت بوابة P0 اللاحقة في
> `J-GNC-HUD-TRUTH-P0` وأصبح `J-GNC-UI-03` غير محجوب.

- بناء shell الصفحة وفق بنية المعلومات المستهدفة.
- إضافة شريط الهوية والحالة ثنائي المستوى من §5.2.
- إظهار execution context وtime basis والطور/المصدر الفعال من §5.12؛
  recording badge مشروط بهوية artifact/session مؤكدة.
- جعل verdict وسببه الأول أعلى من KPIs والأفعال بصرياً؛ لا يبقى `Invalid`
  chip صغيراً بين badges متساوية الوزن.
- جعل work modes هي التنقل الأعلى، وإنزال `Numbers/Charts` إلى مستوى
  التمثيل داخل الوضع.
- تجميع الأفعال:
  - أساسي ظاهر: run، auto/manual، verdict، source، stale/pending.
  - إعداد جلسة قريب: template، reference، sim settings.
  - أدوات قرار co-located لكن ثانوية: Design Envelope، Cinema/export.
- جعل inspector واحداً هو الافتراضي، مع pin صريح للمقارنة الخبيرة.
- إبقاء اسم الوضع النشط والسؤال الحالي ظاهرين؛ سكك الأيقونات تعرض label
  عند focus/التوسيع ولا تعتمد على tooltip وحده.
- إضافة responsive layout يحافظ على أولوية المشهد والتنبيهات.
- إبقاء الرسوم الحالية عاملة أثناء النقل التدريجي.

**بوابة القبول:** تبديل run/vehicle/source لا يترك بيانات مختلطة، وحالات
انقطاع الاتصال وstale ظاهرة.

### J-GNC-UI-03 — مشهد المسار والـHUD

> **الحالة: مكتمل في 2026-07-26.** أُغلق بمشهد Flight ثنائي الأبعاد
> افتراضي موحّد للأدوار الثلاثة، واختيار زوج المقارنة، وHUD مكاني محدود
> بالعقود المتاحة. بقيت المخططات الـ29 وصفحاتها السبع وأوضاع
> `Charts/Numbers` كاملة. يبقى 3D الاختياري داخل صفحة الرسوم ويعرض
> عدم التوفر عند غياب الإحداثيات بدلاً من صنع N/E صفريين؛ ولم يُضف polar
> لأن عقد FOV/terminal-homing لكل عينة غير مكتمل بعد.

- توحيد mission reference وno-control diagnostic baseline وcurrent
  closed-loop في canvas واحد مع إمكان اختيار زوج المقارنة.
- إضافة المحاور والـLOS والأحداث المتاحة.
- إضافة HUD محدود بالكميات المكانية.
- إضافة legend ووحدات وإطارات مرجعية.
- إضافة prediction وuncertainty وlimit overlays فقط بعد اكتمال عقود §5.12.
- توفير trajectory 2D افتراضي، و3D اختياري، وLOS/FOV polar view مشروط
  بوجود seeker/terminal-homing data.

**بوابة القبول:** لقطة زمنية محددة تنتج موضعاً واتجاهاً مطابقين للبيانات
المعروضة في inspector، وتبقى أدوار المسارات غير ملتبسة، ولا يظهر polar/3D
بلا سؤال وبيانات يبررانه.

### J-GNC-UI-04 — الرسوم المتزامنة وشريط الأحداث

> **الحالة: مكتمل في 2026-07-26.** أُغلق فوق مشهد `J-GNC-UI-03` والمؤشر
> الزمني المشترك الموجود دون إعادة بناء أي مخطط محفوظ. صار المؤشر يقود كل
> المستهلكين إلى العينة نفسها: المشهد/الـHUD، والمفتش، وتظليل شريط الأحداث
> (بأقرب لحظة ضمن ٠٫٢٥ ث عند اختيار timestamp)، ولوحة `Guidance program —
> what actually flew` التي صارت تتبع عينة المؤشر وتُبرز المقطع الفعّال. صار
> preset وضع العمل يوجّه صفحة الرسوم ويمنح أولوية بصرية لنطاقات الأحداث دون
> إعادة ترتيب الخط الزمني أو إخفاء لحظة. **حدّ صريح:** لم تُعَد ترتيب بطاقات
> الرسوم فيزيائياً عبر `chartOrder` (يتطلب لمس بنية DOM لكل بطاقة؛ يبقى عقداً
> مُختبَراً)، ولم يُغيَّر `like-with-like`/الوصف/no-stacking المطبّق أصلاً في
> عقود الرسوم.

- إنشاء time cursor مشترك.
- ربط hover/selection/zoom بالمشهد وكل الرسوم.
- إضافة event timeline.
- توفير presets مرتبطة بالأسئلة بدلاً من عرض كل telemetry دفعة واحدة.
- تطبيق chart contract: like-with-like، normalized limits، descriptions،
  no-stacking افتراضياً.
- ربط الحدث بصفحة الرسم والـinspector ذي الصلة.
- تحويل `Guidance program — what actually flew` وmode transitions إلى
  أدلة زمنية مرتبطة بالبرنامج المؤلف والعينة نفسها.
- ربط phase/burnout/limit-crossing markers بالـtime basis نفسه، مع إبقاء
  flight phase منفصلاً عن guidance/control mode.

**بوابة القبول:** اختيار timestamp أو event يحرّك جميع consumers إلى
العينة نفسها، ويثبت ذلك اختبار end-to-end بقيم غير افتراضية.

### J-GNC-UI-05 — الصحة والقيود والتنبيهات

- إضافة ملخص Outcome/Integrity/Authority/Timing بحد أقصى 4 KPIs رئيسية.
- إضافة سلسلة الصحة القابلة للنقر من §5.9 وربط كل عقدة بدليلها وزمنها.
- إضافة تسلسل readiness من §5.10 من دون مؤقّت غير حقيقي.
- جعل `Timing` يفتح §5.11 عند stale/stall/timeout من دون تغيير الـphysical
  verdict أو مزاحمة Outcome.
- تعريف alert hierarchy: info، advisory، warning، violation، failure.
- إظهار سبب verdict والقيمة والحد والمصدر.
- جعل KPIs مشروطة بنوع المهمة؛ لا KPI بارزة لمجرد توفرها.
- حجب terminal KPIs عند horizon/failure السابق لشرط النهاية، وعرض
  سبب عدم الصلاحية مع فعل recovery مثل رفع horizon ثم rerun.
- إكمال مسار `verdict → evidence → subsystem → action`.
- منع النسب المركبة غير المعرّفة.

**بوابة القبول:** كل warning قابل للتفسير من القيمة والحد والمصدر، ولا يوجد
تنبيه يعتمد على اللون وحده، ولا miss/CPA نهائي من run لم يصل إلى شرطه
الطرفي.

### J-GNC-UI-06 — التفاصيل والتفاعل وإمكانية الوصول

> **الحالة: مكتمل في 2026-07-28.** أُغلق بإتمام
> `J-GNC-UI-POST05-03`: tablist حقيقي بأمر تركيز متجول، وتنقل مرئي
> LTR/RTL، ومفاتيح Home/End، واستعادة focus بعد inspector، وtoggle group
> صادق للتمثيلات، وبوابتي keyboard وaxe/contrast في EN/AR.

- drawers/inspectors للتفاصيل.
- keyboard navigation وfocus management.
- labels وARIA للبيانات الحية والتنبيهات.
- اختبار contrast وعمى الألوان وتقليل الحركة.
- اختبار مقروئية verdict/first cause/unit/freshness ومنع microtype للحالة
  الحرجة أو icon-only للوضع النشط.
- دعم أحجام الشاشة المستهدفة دون إخفاء التنبيه الحرج.

**بوابة القبول:** فحص a11y آلي + مراجعة يدوية لمسار المشغّل الأساسي.

### J-GNC-UI-07 — الأداء والتحقق والإطلاق التدريجي

> **الحالة: مكتمل في 2026-07-28.** أُغلق بعقد قياس لكل dispatch،
> ومراقب Runtime صادق، ومصفوفة متصفح للسياق والحدود، وقياس إصدار فعلي.

- قياس render/update cost على target browser/hardware.
- قياس request rate وrun duration وsuperseded count في auto-run، وعرض
  p50/p95/p99 فقط عندما تكتمل نافذة القياس وsample count.
- إضافة Runtime drill-down وجدول العمليات إن أثبت الجرد مصادره؛ وإلا تظهر
  الحالة `غير متاح` ولا تُصنع بيانات تجريبية.
- التحقق من استقلال physical verdict وservice SLO في الاتجاهين.
- اختبار boundary مع GCS: يعاد استخدام العرض والعقود فقط، ولا تظهر في Live
  Lab أفعال arm/launch أو live link semantics.
- اختبار replay/MCAP يثبت أنه يبقى `replay` ولا يتنكر كـlive أو recording.
- downsampling يحفظ الأحداث والقمم والانتقالات.
- visual regression للـlayout والحالات الدلالية.
- تشغيل design-run/replay/error/stale scenarios.
- الإطلاق خلف feature flag إذا كانت الهجرة تحتاج مقارنة ميدانية.
- إزالة الواجهة القديمة بعد إثبات التكافؤ وعدم وجود regressions.

**بوابة القبول:** نجاح مصفوفة الاختبارات أدناه، وتوثيق أي دين متبقٍ مع
موعد إزالة صريح.

**دليل الإغلاق:**

- أصبح مصدر القياس سجل lifecycle حتمياً محدوداً بآخر **50** dispatch
  للتشغيل الحالي، ولكل صف
  `startedAt / settledAt / duration / completed|failed|superseded|cancelled`.
  يُحسب rate من فرق أزمنة dispatch فقط، ولا تظهر p50/p95/p99 قبل
  **20** نتيجة مستقرة. أُغلق سباق Auto/Manual الذي كان يستطيع ترك صف
  `outcome=null`: وصول نتيجة قديمة أثناء debounce يسوّيها
  `superseded` مرة واحدة قبل إسقاطها.
- أضيف Runtime drill-down مضغوط بمالك scroll وحدود ارتفاع، وجدول حقائق
  يجاور القيمة بالمصدر والنافذة والمقام، وصف `Key Operations` للعملية
  الحقيقية الوحيدة `current_design_run_dispatch`. تبقى
  `SERVICE SLO` وflight-target WCET والـtransport/render غير المقيسة
  `Unavailable` مع السبب؛ لا تُستعار قيمة ولا يُصنع threshold.
- ثبت اختبار إنتاجي الحالات الأربع
  `physical pass/fail × service pass/fail` واستقلال المسارين في
  الاتجاهين. وثبتت مصفوفة المتصفح
  `design-run/replay/error/stale`، وهوية MCAP الكاملة غير المقصوصة،
  و`sample_timestamp/read-only`، وغياب سلطة
  `arm/launch/live-link/recording` أو سياق `live_hardware`.
- يحفظ downsampling جانبي كل انتقال discrete، لا العينة اللاحقة فقط،
  إضافة إلى extrema وapogee وmax-Q والأحداث وانتقالات phase/mode.
  لا حاجة إلى feature flag: الواجهة القديمة متقاعدة ومساراتها redirects
  مثبتة، فلا توجد واجهتان ميدانيتان للمقارنة أو الإزالة.
- بوابة Chrome الفعلية عند `1366×768` وبلا retries نجحت **7/7** على
  Chrome **146.0.7680.177** فوق Linux / Core Ultra 7 155U، ببيانات
  **14,201 telemetry + 14,201 trace row**. عبر 3 warm-up و6 دورات:
  p50 **3,229.4 ms** وp95/p99 **3,459.5 ms** ضمن ميزانية
  **12,000 ms**، وأقصى Plotly roots **8**، ونمو retained heap
  **620,892 B** ضمن **2,097,152 B**. القياس browser UI wall-clock
  وليس flight-target WCET.
- اختبارات العقود المركزة بعد إصلاح السباق هي **192/192 PASS**،
  واختبار السجل/المراقب الأقرب للتغيير **123/123 PASS**،
  وESLint المحدد بلا أخطاء، و`git diff --check` ناجح. لا يُدّعى
  typecheck شامل نظيف في worktree المتزامن.
- **الدين غير الحاجب وموعده:** أُغلقت رحلة لوحة المفاتيح RTL فعلياً في
  `J-GNC-UI-POST05-03`. تبقى رحلة picker فعلية كاملة لـMCAP ولقطات RTL
  ثابتة أدلة إضافية غير لازمة للعقد الحالي؛ تضاف الأولى عند أول تعديل
  لمسار MCAP import، والثانية عند تحديث visual baseline التالي. أما
  SLO/WCET فليسا دين عرض: يبقيان غير متاحين حتى ينشر backend/target
  artifact مصدراً ونسخة وthreshold سلطوية.

### تدقيق عميق post-UI05 — أولويات مفتوحة (2026-07-27)

هذه البنود لا تكرر عناوين `J-GNC-UI-06/07` العامة؛ بل تحول الفجوات التي
أثبتها فحص ما بعد `UI05` إلى وحدات تنفيذ ذات مالك وبوابات قابلة للقياس.

#### J-GNC-UI-POST05-02 — مصفوفة الرحلة واستعادة بوابات E2E (`P1`)

- **الحالة:** `closed` في 2026-07-27.
- **الإصلاح الجذري:** بقي `MainLayout` مالك landmark الصفحة الوحيد،
  وأصبح workbench الداخلي `section role="region"` مسماة. استُبدل اختبار
  scroller المحذوف بعقد disclosure الحالي
  `toggle → aria-controls → menu`، وصار عقد استضافة
  `GncLiveComparisonPanel` يفحص وسم المكوّن داخل `<template>` بدلاً من
  نافذة regex مرتبطة بترتيب attributes. حُدّث fixture مرجع Mission إلى
  `reference_package + generation + runtime acceptance` السلطوية كاملة.
  وأُغلق سباق تحميل القالب: يشترك `onMounted` وفعل
  `applyGncTemplate` في حاجز create/rehydrate أولي واحد، فلا يستطيع رد
  GET أقدم محو القالب الذي اختاره المشغّل. يثبت fixture ذلك بـGET مؤجل
  مع `ParametersStore` دافئ، ويصرف wrappers وPinia/timers عند كل حد اختبار
  بدلاً من إبقاء lifecycle قديم يتداخل مع الاختبار اللاحق.
- **مصفوفة المتصفح:** سجل pairwise ثابت داخل
  `gnc_operator_interface_baseline.spec.ts` يسمي
  `pending/failure/unavailable/ready`، والأوضاع الأربعة
  `Readiness/Compare/Diagnose/Evidence`، والتمثيلات
  `Flight/Charts/Numbers`، والدقتين `1920×1200` و`1366×768`.
  حالة failure هي horizon data-bearing لكي يبقى verdict والسبب وrecovery
  حقيقيين، وتُختبر في Flight وCharts معاً عند الدقة الدنيا. الحقن محصور
  في Playwright عبر Pinia الحية ولا يضيف test hook أو مصدر حقيقة إنتاجياً.
- **ميزانية الارتفاع:** خُفضت المسافة الداخلية بين طبقات canvas من
  `gap-2` إلى `gap-1` من دون إخفاء دليل أو تغيير مالك scroll. القياس الحي
  بعد الإصلاح لحالة failure عند `1366×768` هو `224.375px` لكل من Flight
  وCharts، مقابل العقد `>=224px`؛ وبقي verdict والسبب وrecovery ظاهرين.
- **التحقق:** Vitest السلطوي
  `GncFlowView + GncOperatorInterfaceBaseline + gnc_a11y` هو
  `154/154 PASS`. حزمة Playwright الأساسية عادت `3/3 PASS`، واختبار
  المصفوفة الجديد `1/1 PASS`؛ التشغيل الكامل للملف هو `4/4 PASS` على
  system Chrome. يثبت كل صف main واحداً، وانعدام overflow الأفقي،
  وإمكان بلوغ نهايتي decision/chart scroll، وظهور التمثيل والدليل.
  كما مر اختبار سباق القالب المؤجل `11/11`، ثم ملف `GncFlowView`
  كاملاً `126/126` قبل إعادة المقام السلطوي `154/154`.
- **الحد المعلن:** المصفوفة browser-level pairwise وليست حاصل ضرب
  Cartesian كاملاً؛ حالات loading/stale التفصيلية تبقى ضمن عقود
  المكوّنات الحالية، ويمكن إضافتها كصفوف مستقلة إذا غيّرت لاحقاً ميزانية
  layout أو دلالة recovery. لا يمنع هذا إغلاق الحالات الحرجة الأربع
  المطلوبة هنا.

#### J-GNC-UI-POST05-01 — ملكية أوضاع العمل وحماية الدليل (`P1`)

- **الحالة:** `closed` في 2026-07-28.
- **الإصلاح الجذري:** أُغلق العقد
  `work-mode tab → controlled tabpanel → primary evidence owner → dock`.
  تحمل tabs الأربعة معرفات ثابتة و`aria-controls` إلى panels ثابتة، ويعلن
  panel النشط وحده مالكاً واحداً من
  `terminal-decision / trajectory-comparison /
  failure-health-diagnostic / provenance-execution` عبر `aria-owns` لمساحة
  دليل واحدة. بقي `GncLiveComparisonPanel` نسخة حية واحدة؛ لا duplicate
  telemetry أو Plotly consumer.
- **سياسة التفاعل:** تبديل tab يغيّر مالك/preset الدليل فقط ولا يفتح أداة
  ثانوية تلقائياً. فتح axis/first-cause أو عقدة صحة أو حدث هندسي هو
  drill-down الصريح الذي يفتح inspector المناسب. نُقلت inspectors من
  `absolute` مع drag/resize حر إلى sibling dock محدود بتمرير داخلي؛ بقي
  pin للاحتفاظ بعدة أدوات وcollapse متاحاً، من دون إعادة overlay فوق
  verdict أو الحدث أو الرسم.
- **قياس الحماية:** اختُبرت مسارات first-cause وhealth-node وengineering
  event عند `1920×1200` و`1366×768`، أي ست مقارنات bounding-box. في الدقة
  الكبرى ينتهي الدليل عند `x=1443px` ويبدأ dock عند `x=1468px`؛ وفي الدقة
  الدنيا ينتهي عند `x=889px` ويبدأ dock عند `x=914px`: فاصل `25px` وصفر
  تقاطع في الحالتين. بقي verdict وfirst cause وrecovery والسؤال النشط
  ظاهرين.
- **التحقق:** اختبارات DOM المركزة
  `GncFlowView + GncWorkModeNav + GncOperatorInterfaceBaseline + gnc_a11y`
  هي `156/156 PASS`. ملف Playwright الكامل هو `5/5 PASS` على system
  Chrome، بما فيه رحلة `POST05-01` وحماية مصفوفة `POST05-02`. نجحت بوابات
  Rule #114 و#47 و#84، وESLint المحدد بلا أخطاء. التقييم البصري المستقل
  وفق `frontend-design` هو `PASS`.
- **الحد المعلن:** لا يتضمن هذا الإغلاق roving keyboard/RTL/contrast
  الخاص بـ`POST05-03`، ولا draw-on-demand/cache لـPlotly الخاص بـ
  `POST05-04`. السلوك compact يبقى dock بصف محدود؛ بوابة عدم التقاطع
  السلطوية لهذا البند هي دقتا المشغّل أعلاه.

#### J-GNC-UI-POST05-03 — tablist ولوحة المفاتيح وEN/AR (`P2`)

- **الحالة:** `closed` في 2026-07-28.
- **الإغلاق الجذري:** أصبح `Readiness/Compare/Diagnose/Evidence` وحده
  tablist سلطوياً مع roving `tabindex` و`ArrowLeft/ArrowRight/Home/End`.
  تتبع الأسهم الترتيب المرئي، لذلك ينعكس delta المنطقي في RTL، ويتبع
  التركيز التحديد. بقيت `Flight/Charts/Numbers` toggle group بأزرار
  `aria-pressed` وتعمل بـEnter/Space. يهبط focus داخل أداة الرسم عند
  فتحها، ويعيده Escape إلى الزر الذي فتحها؛ ولا ينشأ focus trap أو
  landmark `main` ثانٍ.
- **الدليل الآلي:** حزمة GNC المجمعة `56/56` ملفاً و`1222/1222`
  اختباراً ناجحة، و`vue-tsc --noEmit` بلا أخطاء عالمية أو أخطاء GNC.
  ملف Playwright الكامل ناجح `8/8` بلا retry بعد توحيد تنقل صفحة الدخول
  على `DOMContentLoaded`. داخل الرحلة نفسها نجح keyboard في EN وAR/RTL،
  ونجح axe مع color-contrast بلا مخالفة `serious/critical` في اللغتين.
  بوابة Rule #114 أعادت `0 issue`، واختبارات عقود التمثيل/التعرض/dispatch
  المركزة نجحت `52/52`. أُنشئ وفُحص baseline مرئي صريح لبوابة إعدادات
  GNC، ثم نجحت المقارنة المستقلة `1/1`. ESLint المحدد بلا أخطاء؛ بقيت
  تحذيرات تنسيق قديمة في `GncFlowView.vue` لا تغيّر الحكم.
- **قبول المشغّل:** تثبت رحلة المتصفح
  `work mode → representation → focused chart → Escape/return` بلوحة
  المفاتيح فقط في اللغتين، مع اسم وحالة وتركيز مرئيين طوال الرحلة.

#### J-GNC-UI-POST05-04 — دورة حياة Plotly حسب الطلب (`P2`)

- **الحالة:** `closed` في 2026-07-28.
- **الإغلاق الجذري:** استُبدل `drawAll` بسجل drawers يختار الصفحة/التمثيل
  المرئي فقط، ويطهر كل root يغادر الملكية المرئية. توحّدت مسارات no-data
  مع محاسبة الجذور، وحُميت نتائج `Plotly.react` المتأخرة بـrevision وفحص
  visibility/identity/DOM بعد `await`، بما في ذلك focus المنفصل. جُمّع
  resize والمؤشر في animation frame واحد، وأصبحت تحديثات
  margins/guidance تمر عبر lifecycle نفسه.
- **الميزانيات:** ميزانية الإنتاج الصريحة هي **30** root حياً
  (`29` مخططاً مسجلاً + focus واحد)، وميزانية كل trace هي **10,000**
  نقطة. sampling حتمي ويختار الصفوف الأصلية مع حفظ extrema وapogee وmax-Q
  وأزمنة الأحداث وانتقالات phase/mode، ويشمل telemetry وGNC trace وMission
  path/attitude.
- **الدليل الآلي:** `Vitest 127/127 PASS`، وPlaywright baseline +
  benchmark هو `6/6 PASS`. شغّل benchmark system Chrome عند
  `1366×768` على **14,201 telemetry + 14,201 GNC rows**، بعد 3 warm-up
  وعبر 6 دورات مقاسة مع CDP GC؛ كان نمو retained heap
  **1,091,512 B** ضمن tolerance **3,646,632 B**، وأقصى عدد roots
  مشاهَد **8**. ونجح تقييم مستقل ثانٍ بنمو **1,074,800 B** ضمن
  **4,092,960 B** وبالحد الأقصى نفسه.
- **قبول المشغّل:** بقيت رحلة Flight/Charts/Numbers وصفحات الرسوم وfocus
  واستعادة الحدث/القمة عاملة ضمن رحلة baseline المحمية، مع اختبارات
  صريحة للـlate page draw والـlate focus draw واختفاء البيانات. حكم
  `frontend-design` المستقل النهائي: `PASS`.

---

## 9. مصفوفة الاختبارات

| المستوى | ما يجب إثباته |
|---|---|
| Unit | تحويل الوحدات، semantic/trajectory-role mapping، terminal-validity gating، stale thresholds، alert mapping، timing-domain/percentile/window، execution-context/time-basis وprediction/limit mapping |
| Component | حالات loading/error/unavailable/interim، legend للأدوار الثلاثة، subsystem-health chain، readiness sequence، Runtime drill-down، prediction/limit overlays، cards، keyboard وARIA |
| Store/API contract | حقول non-default تعبر الحدود بأسمائها ووحداتها وهوية المسار وسبب النهاية ومجال الزمن والنافذة وسياق التشغيل الصحيحة |
| Backend wire | القيمة المعروضة ترجع إلى output حقيقي بهوية run/vehicle |
| View-layer purity | لا كمية فيزيائية مشتقة من ثابت أو تقريب داخل computed/template؛ frame ناقص الحقل ينتج `unavailable` لا صفراً؛ عتبات النطاقات اللونية مبنية على قيمة منشورة |
| End-to-end | verdict/حدث/عقدة subsystem تفتح الزمن والرسم والـinspector الصحيح، وتتحرك كل consumers للعينة نفسها؛ horizon-stop يحجب terminal KPI؛ MCAP يبقى replay؛ ولا تتسرب أوامر GCS إلى Live Lab |
| Visual regression | layout، contrast، truncation، responsive breakpoints، وغياب dead space/clipping غير المقصود على الدقات المستهدفة |
| Accessibility | لا لون منفرد، focus واضح، نص بديل وحالة live مفهومة |
| Performance | زمن update وmemory وsample count وauto-run request rate وp50/p95/p99 مقاسة وموسومة بمجالها على الجهاز/الخدمة المستهدفة |
| Determinism | replay نفسه يعطي نفس ترتيب الأحداث والعرض العددي |
| Failure injection | disconnect، stale samples، schema rejection، missing series |
| Cognitive walkthrough | مشغّل جديد يجيب `جاهز؟ أين؟ لماذا؟` بلا بحث عشوائي |
| Governance | لا surface مكرر، ولا preset/store منفصل للحقيقة، ولا stacking غير مبرر |

---

## 10. معايير القبول النهائية

1. يستطيع المشغّل تحديد vehicle/mission/run/source/phase/time دون فتح نافذة
   إضافية.
2. يرى خلال 5 ثوانٍ مستهدفة verdict وسببه الأول ومصدره وحالة freshness.
3. يصل من verdict فاشل إلى event/interval والرسم والـinspector المرتبط في
   نقرَتين مستهدفتين، أو يرى `cause not isolated`.
4. لا يزيد ملخص الطية الأولى على 4 KPIs مرتبطة بنوع المهمة.
5. لا تختلط بيانات تشغيلين أو مركبتين في الشاشة.
6. كل قيمة تحمل وحدة، وكل كمية frame-dependent تحمل إطاراً.
7. كل سلسلة مميزة بالدور الدلالي نصاً ونمطاً، لا باللون فقط.
8. لا توجد KPI ثابتة أو ملفقة تتنكر كقياس.
9. لا يختلط Mission reference مع no-control diagnostic baseline أو current
   closed-loop؛ لكل منها label وهوية ونمط مستقل.
10. لا تظهر miss/CPA/terminal KPI كحكم نهائي إذا لم يصل run إلى شرط النهاية
    المطلوب؛ يظهر السبب وفعل recovery.
11. المشهد والرسوم والـtimeline متزامنة على timestamp واحد.
12. التنبيه يذكر القيمة والحد والمصدر والوقت.
13. البيانات غير المتاحة أو القديمة أو interim ظاهرة كحالات مستقلة.
14. الشكل المستخدم يلائم الكمية: لا اختزال لسلسلة أو توزيع أو مصفوفة إلى
   رقم بلا مبرر ودين معلن.
15. `Readiness/Compare/Diagnose/Evidence` هي أوضاع القرار العليا؛
    `Numbers/Charts` و2D/3D خيارات تمثيل داخلها.
16. polar/LOS/FOV لا يظهر إلا لمهمة تملك بيانات اتجاهية وسؤال قرار مناسباً.
17. المسار الأساسي قابل للاستخدام بلوحة المفاتيح ويجتاز فحوص contrast.
18. الأداء مقاس على الجهاز والمتصفح المستهدفين، وأي downsampling يحفظ
    الأحداث والقمم.
19. لا dashboard منفصل لكل vehicle/backend، ولا عودة لمسار التحليل المكرر.
20. اختبارات unit/component/wire/e2e/visual/failure/cognitive/governance
    الخاضعة للنطاق خضراء.
21. سلسلة Sensors→Actuation تعرض حالة وسبباً ومصدراً وزمناً لكل عقدة، ولا
    توحي بنسبة صحة مركبة غير معرّفة.
22. Readiness يعرض شروطاً حقيقية وفعل recovery ولا يستخدم countdown ما لم
    توجد عملية زمنية سلطوية.
23. verdict وسببه وfreshness والوحدات مقروءة على الجهاز المستهدف، والوضع
    النشط لا يعتمد على icon أو tooltip فقط.
24. لا يظهر host simulation أو browser latency باسم WCET أو flight timing؛
    كل مقياس يحمل timing domain وwindow وsample count وهوية build/target.
25. service SLO وphysical verdict مستقلان؛ نجاح أو فشل أحدهما لا يغيّر
    الآخر، ويثبت الاختبار الحالات الأربع الممكنة.
26. جدول Key Operations والرسوم يستخدمان النافذة والـdenominator نفسيهما،
    وتظهر `غير متاح` بدلاً من percentile أو rate ناقص المصدر.
27. Live Lab لا يعرض arm/launch ولا يعلن `live_hardware`؛ هذه السلطة
    تبقى في GCS حتى لو تشابه layout أو المكوّنات.
28. phase وT+/MET وevent markers تشترك في time basis معلن، ولا يختلط flight
    phase مع guidance/control mode.
29. كل prediction يحمل model/source/generated-at/horizon/validity وعدم
    يقين صريحاً؛ stale أو ناقص المصدر يظهر unavailable ولا يرسم منحنى.
30. كل limit/keep-out band يحمل id/value-or-geometry/unit/frame/source/
    version/severity/validity، ولا يوجد red band hardcoded.
31. Battery/Link/FDIR/recording/actuator actual لا يظهر إلا إذا كان الحقل
    الحقيقي متاحاً؛ MCAP replay لا يعلن أن التسجيل الحالي نشط.
32. لا تُشتق كمية فيزيائية معروضة داخل طبقة العرض من ثابت أو تقريب
    مضمر؛ إذا لم ينشرها المصدر السلطوي تُعرض `غير متاح`، ولا تُبنى
    عليها عتبة دلالية أو نطاق لوني.
33. لا يُستبدل حقل غير منشور بصفر أو قيمة افتراضية لتثبيت الـlayout؛
    المكوّن يعرض حالة `غير متاح` محجوزة المساحة مع السبب.

---

## 11. المخاطر والتخفيف

| الخطر | التخفيف |
|---|---|
| تقليد الصورة بصرياً على حساب الوضوح | استخدام الصورة لبنية المعلومات فقط؛ مراجعة كل عنصر مقابل سؤال مشغّل |
| تقليد Grafana حرفياً أو إدخالها كمنتج داخل الواجهة | نقل مبادئ القصة والهرمية والحوكمة فقط؛ Vue/Plotly وعقود المشروع تبقى التنفيذ |
| ازدحام الشاشة | progressive disclosure وpresets ورسوم أساسية محدودة |
| ازدحام شريط الأوامر والـinspectors | فصل الفعل الأساسي عن إعداد الجلسة وأدوات القرار؛ inspector واحد افتراضياً + pin خبير |
| تكاثر dashboards لكل مركبة/خوارزمية | context variables + presets + بوابة تثبت اختلاف سؤال القرار قبل أي surface جديد |
| خلط Mission reference مع no-control baseline | trajectory-role taxonomy مغلقة + legend وهوية واختبار زوج المقارنة |
| خلط measured مع estimated | semantic-role contract + labels وخطوط مختلفة |
| إظهار miss نهائي من run مبتور | terminal-validity contract؛ `unavailable/interim` عند horizon/failure قبل terminal event |
| قيم بلا مصدر أو وحدات | جرد J-GNC-UI-00 وبوابة provenance قبل البناء |
| 3D جميل لكنه غير دقيق | إبقاء الرسوم العددية والـinspector مصدراً موازياً للقرار |
| polar/radar زخرفي بلا معنى | عرضه مشروط ببيانات LOS/FOV أو authority وسؤال تشخيص صريح |
| بطء مع telemetry كثيفة | قياس مبكر، windowing/downsampling يحفظ الأحداث، وعدم الرسم خارج viewport |
| auto-run يستهلك backend أو يعرض نتيجة superseded | debounce + fingerprint + cancellation + pending/stale + manual للأدوات المكلفة |
| محاور/stacking تخفي violation | like-with-like + normalization موثق + no-stacking افتراضياً |
| كسر سلوك الصفحة الحالية | هجرة مرحلية، visual/e2e baseline، وfeature flag عند الحاجة |
| تنبيهات كثيرة تفقد معناها | hierarchy ودلالات ثابتة، مع منع النسب المركبة غير المعرّفة |
| سلسلة الصحة تحول symptoms إلى أسباب زائفة | causal_role صريح؛ لا upstream/downstream propagation لوني بلا دليل |
| تقليد العدّ التنازلي يوحي بعملية غير موجودة | readiness state machine بشروط سلطوية؛ المؤقت مشروط بحدث زمني حقيقي |
| إصلاح فراغ مأخوذ من لقطة قديمة فقط | baseline حديث متعدد الدقات وإعادة إنتاج قبل تعديل العرض |
| microtype وicon-only يبدوان أنيقين لكن يبطئان القرار | حد مقروئية واختبار focus/labels على الجهاز المستهدف |
| host p99 يُفهم كـflight WCET | timing-domain taxonomy + target/build evidence؛ منع اللفظ والموضع الملتبس |
| Apdex أو service green يوحي بصلاحية GNC | وسم `SERVICE SLO` مستقل واختبار لا يؤثر في physical verdict |
| percentile بلا نافذة أو عينات كافية | window + sample count + unavailable state وبوابة حد أدنى موثقة |
| لوحة الأداء تزاحم القرار الفيزيائي | drill-down داخل Evidence؛ Timing summary يبقى freshness/run state فقط |
| صورة GCS تدفع إلى dashboard مكرر في Stage 3 | surface ownership map؛ إعادة استخدام العقود/tokens لا routes أو stores |
| تشابه الشكل ينقل command authority إلى Live Lab | execution-context gate واختبار يمنع arm/launch وlive_hardware |
| predicted apogee/trajectory يبدو حقيقة حالية | prediction contract + generated-at/horizon/uncertainty + stale rejection |
| keep-out أحمر بلا مصدر أو إطار | limit contract كامل؛ لا overlay قبل اكتماله |
| Battery/FDIR/fin actual أو REC ملفقة من الصورة | wire inventory + unavailable؛ command لا يسمى measured وreplay لا يسمى recording |
| موك HTML مفبرك يُقرأ كمواصفة حقول لا كتخطيط | §2.6 يفصل المستخرَج عن المرفوض؛ لا يُنقل كود ولا توكنز، وكل عنصر يمر ببوابة المصدر |
| ثابت جوّي أو تقريب مضمر داخل Vue يزيح عتبة دلالية | نشر الكمية من المصدر السلطوي أو `غير متاح`؛ اختبار يرفض النطاق اللوني المبني على قيمة مشتقة في العرض |
| صفر افتراضي لحقل غير منشور يبدو قياساً ساكناً | حالة `غير متاح` محجوزة المساحة بدل القيمة الافتراضية؛ component test بـframe بلا الحقل |

---

## 12. قرارات يجب حسمها في J-GNC-UI-00

- أي إسقاط trajectory 2D هو الافتراضي لكل mission archetype، ومتى يضيف 3D
  أو LOS/FOV polar معلومة لا يحفظها الافتراضي؟
- ما الجهاز والدقة المستهدفان للمشغّل؟
- هل يظهر dead space أو clipping فعلياً في baseline حديثة، وعلى أي
  viewport، أم كان خاصاً بلقطة/إصدار سابق؟
- ما الحد الأعلى الفعلي لمعدل telemetry وعدد العينات؟
- ما مصادر مراقبة execution المتاحة فعلياً، وما retention/time window
  والـdenominator لكل run rate/error rate/percentile؟
- ما العمليات التي تستحق الظهور في Key Operations، وهل جمهورها المشغّل
  أم مهندس المنصة؟
- ما SLO الاستجابة — إن وجد — ومالكه وإصداره، وما الحد الأدنى للعينات قبل
  نشر percentile؟
- ما target/build evidence الذي يسمح بعرض `flight_target_wcet`، وكيف يمنع
  الخلط مع host simulation وbrowser render؟
- ما owner الصريح لكل عنصر مشترك بين Live Lab وGCS، وما presentation
  helpers التي يمكن مشاركتها بلا store أو route مكرر؟
- ما execution contexts المسموحة فعلياً في Live Lab، وما الحارس الذي يمنع
  `live_hardware` وcommand actions؟
- ما epoch/time basis السلطوي للـphase وT+/MET والأحداث في design run
  وMCAP replay؟
- ما prediction source/model/horizon/uncertainty المتاح فعلياً، وما سياسة
  stale/valid-until؟
- ما limits/geofences/envelopes المتاحة بهوية وإطار وإصدار وشدة، وأيها
  هندسة مكانية مقابل scalar threshold؟
- هل Battery Bus وlink budget وFDIR status وfin measured position وrecording
  state موجودة على wire؟ إن لم تكن، تبقى غائبة لا placeholders.
- ما الحقول المتاحة فعلياً لكل من measured/estimated/commanded ومسارات
  المقارنة الثلاثة؟
- ما الحقول والهويات التي تفصل Mission reference عن no-control diagnostic
  baseline وعن current closed-loop على الـwire؟
- لكل miss/CPA/terminal KPI: ما terminal condition السلطوي الذي يجعلها
  valid، وما سياسة interim/unavailable عند horizon/failure؟
- ما الـevent source السلطوي؟
- ما عقد handoff السلطوي من `Page26Trajectory.vue` إلى Mission reference
  المعتمد في Live Lab؟
- ما مكوّنات الرسم الحالية القابلة لإعادة الاستخدام؟
- ما حالات GNC التي يجب أن تكون دائماً ظاهرة مقابل التفاصيل الاختيارية؟
- ما source/reason/status المغلق لكل عقدة في سلسلة Sensors→Actuation، وما
  الذي يثبت candidate cause أو confirmed cause؟
- ما شروط readiness السلطوية، وأيها blocking أو advisory، وما recovery
  المرتبط بكل شرط؟
- ما السؤال الذي يجيب عنه كل واحد من صفحات الرسوم والـinspectors الحالية؟
- أي عناصر اللقطة الحالية تبقى دائماً ظاهرة، وأيها ينتقل إلى
  Readiness/Compare/Diagnose/Evidence من دون حذف دليل؟
- ما الأربعة KPIs المناسبة لكل نوع مهمة، وما شروط ظهورها؟
- ما حدود auto-run المقبولة: debounce، requests/min، زمن التشغيل، وسياسة
  الأدوات المكلفة؟
- هل يكفي context/preset/drill-down لأي surface مقترح قبل إنشاء واحد جديد؟
- **حُسم في `J-GNC-HUD-TRUTH-P0`:** تُنشر
  `mach/fin_deflections/omega_body` على `TelemetryFrame` من المصدر
  السلطوي، وتعرض المكوّنات `غير متاح` مع السبب والمصدر عند غيابها؛ لا
  تستخدم أصفاراً افتراضية.
- هل يُربط `fuel_remaining_pct` بمستهلك في Live Lab أم في GCS أم في كليهما،
  وما الوحدة والمرجع (نسبة من الكتلة أم من الحجم أم من ΔV المتاح)؟
- هل يوجد حقل TVC gimbal (Y/Z) وحدّه السلطوي على الـwire، أم يبقى المؤشر
  ثنائي المحور خارج النطاق حتى يوجد؟

لا تُحسم القرارات المتبقية بقيم افتراضية داخل التنفيذ؛ تُوثق نتيجة الجرد
وتُحدّث هذه الخطة عند إغلاق كل بند.

---

## 13. تعريف الإغلاق

تُغلق الخطة فقط عندما:

- تنتهي المراحل J-GNC-UI-00..07 أو تُوسم صراحةً بما تم تأجيله وسببه.
- تمر مصفوفة الاختبارات ومعايير القبول المناسبة للنطاق المنفذ.
- تُحدّث سجلات reach/provenance/representation المطلوبة لأي حقول جديدة.
- لا يبقى placeholder غير موسوم أو رقم بلا مصدر.
- تُسجل نتيجة التنفيذ والاختبارات والديون المتبقية في `PENDING_PLAN.md`.

إنشاء هذه الوثيقة وحده لا يعني أن واجهة GNC طُوّرت أو أن أي مرحلة تنفيذية
أُغلقت.
