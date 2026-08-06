# Raj Mission → GNC Handoff Plan

**Status:** active — physical parity and complete runtime handoff are not yet accepted  
**Owner surface:** Mission Page 2.6 → existing GNC Guidance / Control / Verification surfaces  
**Vehicle:** `rocket_canard_warhead_raj`  
**Legacy oracle:** `/home/yoga/FULL/sim/‏‏‏‏‏‏simulator_rajeh_v4`

## 1. القرارات الثابتة

هذه البنود هي عقد التنفيذ، وليست اقتراحات واجهة:

1. مولّد المهمة ينتج **مرشح مسار** من بيانات المهمة والمركبة والبيئة؛ ملفات النظام القديم oracle للمقارنة وليست run-wire.
2. لا تُضاف بطاقة GNC جديدة للمسار المرجعي، ولا تُنشأ مرحلة wizard جديدة باسمه.
3. صفحة Mission 2.6 تملك فعلًا صريحاً واحداً: **«اعتماد للتوجيه ومرجع لضبط التحكم»**. معنى الفعل أن الجداول تدخل Guidance، بينما تصبح الحزمة نفسها مرجعاً لتصميم/ضبط/تحقق Control؛ لا يعني أن المتحكم يقرأ جدول المسار مباشرة.
4. انتهاء التوليد لا يعني الاعتماد. يجب فصل `candidate_generation_hash` عن `active_gnc_reference_hash`.
5. الضغط على فعل الاعتماد يثبّت hash واحداً غير قابل للالتباس ويربطه بهويات vehicle + mission + environment. كل مستهلك لاحق يقرأ artifact نفسه؛ لا نسخ يدوي للجداول بين stores.
6. بطاقة Guidance الحالية تبقى كما هي من حيث اختيار أنظمة التوجيه. المرجع المعتمد يزوّدها بالجداول والمعاملات عبر provider عام، بلا شرط باسم Raj. Guidance وحده يحوّل هذه الجداول إلى أوامر attitude/acceleration صالحة للـControl.
7. بطاقات Control ونظام تصميم/ضبط المتحكم الحاليان يبقيان كما هما، بما فيها PID واختيار gain scheduling. الـPID لا يقرأ `tetac/psic/zm` ولا artifact المسار مباشرة؛ يدخل إليه أمر Guidance والحالة المقاسة، فيحسب خطأ التتبع ويصدر أوامر المشغلات. تُستخدم الحزمة المرجعية في Control كمرجع للضبط والتحقق ورسم command/reference/actual فقط.
8. المسار المرجعي يظهر كطبقة داخل المخططات الحالية، وتظهر مخططاته التفصيلية كأقسام قابلة للطي داخل السطوح الموجودة، لا كبطاقة workflow جديدة.
9. لا لون أخضر لمجرد وجود artifact أو binding. الأخضر يتطلب هوية صحيحة + artifact سليم + حدود المطابقة الخاصة بالمرحلة.
10. لا دفع ثانٍ: رأس Raj مرحلة `coast` بعد الفصل، ولا يجوز لأي generator أو runner اختلاق thrust لها.
11. نظام `nominalReference` / `GncReferenceContractManifest` السابق يبقى محذوفاً بطلب المستخدم؛ مسار Mission الجديد لا يعيده ولا يعتمد على API أو store دورة حياته القديمة. تنظيف أي import يتيم جزء من التسليم.

## 2. سير المشغّل الوحيد

```text
Mission 2.6: Generate
        ↓
Generated candidate + comparison + explicit provenance
        ↓
Adopt for Guidance + Control tuning reference
        ↓
active_gnc_reference_hash (durable, identity-bound)
        ↓
Existing Guidance card consumes schedule/corrections automatically
        ↓
Existing PID/Control tracks Guidance commands (never reads path tables directly)
        ↓
Existing Verification plots overlay reference / command / actual
```

لا يوجد `Apply package` ثانٍ داخل GNC. إعادة توليد مرشح جديد لا تغيّر المرجع النشط حتى يضغط المشغّل الاعتماد. اعتماد hash جديد يبطل نتائج الضبط والتحقق التابعة للـhash السابق بصوت واضح.

### 2.1 الفصل السببي بين Guidance وControl

```text
active Mission reference tables
        ↓
Guidance interpolation + correction law
        ↓
commanded pitch/bearing/quaternion/acceleration
        ↓
PID or selected controller: command − measured state
        ↓
allocator / actuators / fins
```

- الجداول المرجعية هي **مدخل Guidance**.
- مخرجات Guidance هي **مدخل Control**.
- الـPID/gain schedule ملك لبطاقة Control ولا يُستبدل عند اعتماد المرجع.
- عبارة «مرجع ضبط التحكم» تعني أن نتائج الـPID تُقاس مقابل الأمر والمسار المرجعيين، لا أن الـPID ينفذ lookup على جداول المهمة.
- القبول end-to-end يقارن ثلاثة أشياء منفصلة دائماً: `reference state`، ثم `guidance command`، ثم `actual controlled response`.

## 3. معنى البيانات عند كل مستهلك

| المصدر | المستهلك | المعنى |
|---|---|---|
| generated path/state history | المخططات الحالية + Verification | الحالة المطلوبة ومقارنة actual/reference |
| `tetac` / pitch schedule | Guidance provider | أمر pitch المرجعي مقابل الزمن |
| `psic` / bearing schedule | Guidance provider | أمر الاتجاه المرجعي مقابل الزمن |
| `zm` | Guidance provider | يُنقل فقط بعد تثبيت تعريفه ووحدته من المرجع؛ ممنوع التخمين |
| `Lx/Ly/Lv/Lgamma` | terminal correction law | حساسيات التصحيح المولدة من perturb-and-continue القديم |
| `M_teta_command`, `M_psi_command` وحالات القانون | Guidance runtime | التصحيح فوق الجدول المرجعي |
| burnout / separation events | Guidance transitions + Control gain/phase scheduling + plots | حدود التحول الفيزيائي؛ Control يستهلك حدث/phase scheduling لا جدول المسار، مع coast بلا دفع ثانٍ |
| vehicle/environment/generation hashes | كل السطوح | provenance ومنع خلط النتائج |

## 4. حالة التنفيذ الحالية — لا ادعاء بالمطابقة

### موجود

- Endpoint يولّد artifact حديثاً ويحفظه بهوية `generation_artifact_sha256`.
- Page 2.6 تفصل المرشح عن المرجع النشط، وتملك فعل اعتماد يتحقق من الهوية والـhash وجاهزية الحزمة قبل تثبيت `active_gnc_reference_hash`.
- Page 2.6 تعرض القديم والمولّد وتعرض checks تمنع green عند فشل الحدود.
- الحزمة تحمل path + pitch/bearing + burnout + guidance payload في JSON حديث.
- Guidance card تقرأ المرجع النشط تلقائياً وتثبت هويته في GNC، ثم تُسقط جدول pitch/bearing الكامل (132 نقطة) إلى حقول الـtabulated pitch program الحالية من دون `Apply package` ثانٍ.
- مجموعة `Mission reference tracking` الرسمية موجودة دائماً في GNC، وتعرض no-data قبل الاعتماد ثم ترسم القنوات الحقيقية المتاحة بعده، مع overlays في المخططات المتوافقة.

### خلل معماري مفتوح

- إسقاط جدول pitch/bearing لا يضمن بعد وجود مقطع `pitch-program` فعّال داخل `Guidance Program`؛ يمكن أن يُحفظ الجدول من دون مستهلك runtime إذا كان البرنامج المختار لا يحتوي ذلك المقطع.
- قنوات `zm/vzm` وتصحيحات `M_teta_command` / `M_psi_command` وحالاتها لم تصل بعد إلى Guidance runtime الحديث.
- المسار النشط مثبت في GNC، لكن سلسلة الاستهلاك الكاملة `active hash → guidance command → PID response → run report` لم تُغلق بعد باختبار تأثير end-to-end غير افتراضي.
- full closed-loop tuning/verification لم يُربط بعد بهوية generation واحدة.

### فجوة فيزيائية مقاسة

آخر قياس حديث مقابل Raj v4 ما زال فاشلاً تقريباً عند:

- pitch RMSE: `1.03 deg`
- bearing RMSE: `7.16 deg`
- altitude RMSE: `13.9 km`
- speed RMSE: `181.6 m/s`
- burnout speed delta: `-88.2 m/s`

هذه أرقام تشخيص وليست baseline مقبولاً؛ يعاد قياسها بعد كل إصلاح فيزيائي، ولا تُستبدل بقيم hardcoded.

## 5. خطة التنفيذ الملزمة

### Slice A — Candidate ≠ Active

- إضافة عقد durable عام للمسار النشط، مفصول عن آخر نتيجة توليد.
- فعل backend ذري `adopt` يتحقق من hash/rocket/mission/environment والـartifact integrity.
- GET يعيد الـbinding النشط مع حالة freshness وأسباب invalidation.
- اختبارات A→B→A، wrong rocket، tampered hash، restart durability، وإعادة الاعتماد idempotent.

**Gate:** لا تغيير في GNC عند Generate وحده؛ يتغير فقط عند Adopt.

### Slice B — Mission 2.6 owns the decision

- زر **اعتماد للتوجيه ومرجع لضبط التحكم** بجانب نتيجة التوليد.
- عرض واضح: `Generated candidate` أو `Active in GNC` مع hash/source ملاصق.
- إزالة/إبطال `Apply package` من Guidance؛ GNC يقرأ binding تلقائياً.
- عند فشل شروط الاعتماد تظهر الأسباب؛ لا green ولا fallback صامت.

**Gate:** اختبار UI→API→persist بقيمة hash غير افتراضية، ثم reload يثبت بقاء الـbinding.

### Slice C — Existing Guidance card consumes the artifact

- provider عام يعيد sample/interpolation لجداول pitch/bearing/lateral والـcorrection payload.
- إبقاء registry واختيار guidance law الحاليين؛ لا law مخفي ولا Raj branch.
- نقل `tetac/psic/zm` ووحداتها ومصدرها إلى المحرر/run-wire من artifact المعتمد نفسه.
- تنفيذ حالات وتصحيحات النظام القديم (`M_teta_command`, `M_psi_command`, `s_s`, `flg_vc`, `t_vc`, `theta_p`, `Vm_t`) ضمن قانون عام موثق.
- ضمان وجود مقطع Guidance متوافق يستهلك الجداول فعلياً؛ حفظ الجدول مع برنامج لا يحتوي مستهلكاً له يُعد فشلاً صريحاً، لا نجاحاً.

**Gate:** تغيير جدول غير افتراضي يغيّر command trace، والـrun report يسمي generation hash نفسه.

### Slice D — Plots without a new workflow card

- هذه هي **الأولوية التنفيذية الأولى قبل استكمال المطابقة الفيزيائية** بطلب المستخدم.
- مجموعة رسم رسمية ودائمة داخل لوحة GNC الحالية باسم دلالي مثل `Mission reference tracking`؛ ليست بطاقة workflow أو route جديداً. قبل الاعتماد تعرض حالة `no active reference`، وبعده تعرض الهوية والبيانات/الخطأ بصوت واضح.
- المجموعة الجديدة تحل محل عقد الرسم المرجعي السابق المحذوف، مع إبقاء مخططات sim/telemetry وAnalysis Workspace وكل وظائف GNC غير المتعلقة به.
- مخططات المطابقة المثبتة من `MexSimPlot6_v01.m` في المرجع القديم:
  - `tetac ↔ tetam` (pitch command/reference مقابل الفعلي).
  - `psic ↔ psim` (heading/yaw command مقابل الفعلي).
  - `gamac ↔ gamam` (flight-path-angle command مقابل الفعلي).
  - `Xm ↔ Xt`, `Ym ↔ Yt`, `Zm ↔ zm_c` (مركبات الموضع/المسار).
  - `Vm` و`Vzm ↔ vzm_c` والارتفاع.
  - طبقة ضبط التحكم: acceleration command/actual، body rates، fin command/actual.
- overlays داخل المخططات الحالية حيث يوجد محور مطابق، ومخططات رسمية إضافية داخل المجموعة نفسها للقنوات التي لا يملك النظام الحديث لها مخططاً حالياً.
- المرحلة الأولى ترسم فقط القنوات الحقيقية المتاحة الآن: path/range، altitude، speed، pitch، bearing. `gamma` ومركبات الموضع والقنوات control command/actual تعرض `unavailable from current artifact` حتى يوسّع Slice E خرج التشغيل؛ ممنوع ملؤها بأصفار أو اشتقاق غير موثق.
- الفصل بين `reference`, `guidance command`, و`actual` بالألوان والـlegend/provenance.
- أقسام تفصيلية مطوية للمسار وجدول التوجيه وburnout/correction، لا بطاقة wizard جديدة.
- أي mismatch في هوية run/live draft يظهر stale/amber ولا يخلط السلاسل.

**Gate:** المجموعة الرسمية موجودة في GNC حتى في حالة no-data؛ اختبارات الرسم تقرأ artifact النشط، تثبت أن candidate غير المعتمد لا يظهر كـactive reference، وتثبت أن القناة غير المتاحة لا تتحول إلى zero-series.

### Slice E — Legacy-equivalent generation

- إعادة المراحل الثلاث القديمة داخل بنية النظام الحديثة:
  1. بحث launcher pitch/aim بقانون التكرار القديم وحد `100 m`.
  2. تشغيل المرجع وإنتاج `tetac/psic/zm` فعلياً.
  3. perturb-and-continue حول حالة `58.55 s` لإنتاج `Lx/Ly/Lv/Lgamma`.
- توليد position/burnout/guidance من التشغيل نفسه.
- الحفاظ على burn end / confirmation / separation timing وعدم اختلاق دفع للرأس.

**Gate:** checks العددية تفشل آلياً عند تجاوز الحدود، ولا يكفي وجود المقارنة.

### Slice F — Control tuning and end-to-end verification

- تشغيل Guidance المعتمد عبر Navigation → Control → allocator → actuators → 6-DoF.
- ضبط نظام Control الحالي، بما فيه PID، على command tracking؛ لا controller خاص باسم Raj ولا قراءة مباشرة لجداول المسار داخل المتحكم.
- مقارنة reference/command/actual، saturation، stability، burnout transition، ومخطئ الإصابة.
- القبول النهائي يتطلب `miss <= 100 m` وحدود RMSE المتفق عليها وحتمية تكرار التشغيل.

**Gate:** نفس signed vehicle + mission + active reference + GNC hashes تصل إلى run report؛ green فقط بعد اجتياز closed-loop acceptance.

## 6. اختبارات عدم الانحراف

1. Generate لا يغيّر `active_gnc_reference_hash`.
2. Adopt يغيّره ويستمر بعد restart.
3. توليد B بعد اعتماد A يبقي A نشطاً حتى اعتماد B.
4. vehicle/mission/environment drift يجعل الربط stale ولا يستبدله تلقائياً.
5. Guidance يستهلك 132 نقطة كاملة ولا يقص إلى 16.
6. قانون توجيه آخر يبقى قابلاً للاختيار؛ المرجع provider وليس law مفروضاً.
7. Control configuration لا يُستبدل عند الاعتماد؛ نتائج tuning القديمة فقط تُعلّم stale.
8. PID/Control run-wire لا يحمل `tetac/psic/zm` كمدخلات متحكم؛ الاختبار يثبت أن الجداول تغيّر Guidance command أولاً، ثم تتغير استجابة PID بسبب تغير الأمر.
9. charts لا تسمي legacy oracle أو generated candidate كـactive reference.
10. run result يعيد hash الفعلي المستخدم، وتمنع الواجهة عرض نتيجة تخص hash آخر.
11. لا يستطيع أي مسار إنتاج thrust بعد فصل Raj warhead.

## 7. ترتيب العمل الحالي

الترتيب البنيوي يبقى **A → B → C → D → E → F**، لكن بطلب المستخدم صارت **D (مجموعة المخططات الرسمية) بوابة العمل الحالية والأولى قبل أي استكمال لفيزياء E/F** بعد تثبيت أساس handoff في A–C. لا يجوز القفز إلى ضبط Control قبل أن تكون هوية المرجع المستهلكة واحدة وقابلة للإعادة. كل slice تحدث `PENDING_PLAN.md` بأدلة الاختبار والحالة الصادقة.
