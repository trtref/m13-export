# J-R5.8-SJ — خطة أداة قياس اضطراب جدولة Pixhawk 6X

> **الحالة:** OPEN — خطة تنفيذ مهمة، لم يبدأ تنفيذها بعد  
> **الهدف التشغيلي:** أداة bench حقيقية تعمل على Pixhawk 6X/STM32H7 مع
> FreeRTOS، تنتج دليلاً موقّعاً، ويستطيع المستخدم تشغيلها ومراقبتها وقراءة
> نتائجها من الواجهة.  
> **السلطة العتادية:** `embedded/boards/pixhawk-6x/board.yaml`  
> **المسار المرئي المقصود:** `/bench/scheduler-jitter`  
> **بوابة الطيران المستهلكة:** `scheduler_jitter` في preflight ابتداءً من
> مرحلة `tethered`.  
> **حد الادعاء الحالي:** هذه وثيقة خطة فقط. لا توجد اليوم أداة
> `scheduler_jitter` قابلة للتشغيل ولا دليل HIL يغلق `SR-TIM-002`.

---

## 1. القرار المؤسس

أزيلت الأداة القديمة `apps/rt_jitter_bench` لأنها كانت تقيس مجدول POSIX على
Linux وتذكر Jetson Orin Nano، بينما المتحكم الفعلي في النظام هو Pixhawk 6X
بـSTM32H7 وFreeRTOS. لم تكن الأداة القديمة:

- مبنية افتراضياً أو مشغلة في CI؛
- مسجلة في `tools/bench_dispatcher.py`;
- قابلة للتشغيل من API أو الواجهة؛
- منتجة لحزمة bench موقعة؛
- مستخدمة في مسار preflight؛
- ممثلة لمهام الطيران أو حمل المقاطعات على اللوحة.

**العَرَض** كان وجود executable مع وسم `@req SR-TIM-002` من دون سلطة عتادية
أو مستهلك تشغيلي.

**السبب الجذري** هو فصل القياس عن منصة التنفيذ وعن سلسلة
`board → artifact → API → UI → preflight`.

**الإصلاح الجذري في هذه الخطة** هو بناء vertical slice واحد يبدأ من لحظة
إطلاق tick داخل FreeRTOS على Pixhawk وينتهي بقرار واضح للمستخدم وبحزمة دليل
موقعة تستهلكها بوابة preflight.

---

## 2. الحقيقة الحالية التي ستبني عليها الخطة

### 2.1 الموجود ويمكن إعادة استخدامه

| القدرة | الموضع الحالي | كيفية استخدامها |
|---|---|---|
| عداد دورات STM32 DWT | `embedded/platform/stm32/{include/.../dwt.hpp,dwt.cpp}` | قراءة زمن دخول tick بدقة دورات المعالج |
| مجدول FreeRTOS الحقيقي | `embedded/rt/freertos/freertos_scheduler.cpp` | نقطة القياس داخل `run_freertos_task`، لا polling خارجي |
| hooks تبديل المهام/WCET | `embedded/rt/freertos/wcet_trace.cpp` | دليل زمن التنفيذ المكمل، وليس بديلاً عن release jitter |
| بنية bench المشتركة | `embedded/bench/common/` | دورة الحالة والتحليل والـthresholds في الجانب الأرضي |
| تخزين/ختم artifacts | `py_glue/m13_py/server/bench/bench_common.py` | `data.csv + metrics.json + metadata + SHA-256 + Ed25519` |
| كتالوج Bench | `py_glue/m13_py/server/bench/router.py` | تحويل `scheduler_jitter` من `planned` إلى حالة تشغيلية بعد اكتمال الأدلة |
| preflight aggregator | `py_glue/m13_py/server/bench/preflight_gate.py` | استهلاك أحدث bundle سليم وحديث |
| واجهة Bench الحالية | `web/src/stores/benchStore.ts` و`/bench/twin` | نقطة دخول عامة؛ تضاف صفحة عميقة مخصصة |

### 2.2 الفجوات المثبتة

1. لا يوجد recorder lossless لكل tick على اللوحة.
2. `SchedulerStats` يحفظ آخر jitter والذروة فقط؛ لا يحتفظ بالتوزيع ولا يثبت
   اكتمال `10^5` عينة متتالية.
3. `WcetTraceTable` يقيس زمن تشغيل المهمة بين switch-in/out، لا الفرق بين
   موعد release ووقت بدء التنفيذ.
4. DWT هو 32-bit ويلتف كل نحو 8.95 ثانية عند 480 MHz؛ القسمة المباشرة
   الطويلة لا تصلح كساعة مطلقة لحملة طويلة.
5. قناة UART telemetry الإنتاجية في Pixhawk ما زالت غير مكتملة؛ لا يجوز
   للخطة افتراض وجود transport غير موجود.
6. dispatcher يسجل `noop` فقط.
7. router يعرض `scheduler_jitter` كـ`planned` ولا يوفر start/status/abort.
8. الواجهة تعرض الاسم في selector فقط، ولا تعرض readiness أو progress أو
   metrics أو provenance.
9. تعريف `SR-TIM-002` نفسه منجرف بين «كل `10^5` tick أقل من 100 µs»
   و«p99 خلال ساعة»، كما أن cadence الإنتاجية الحالية هي nav=1000 Hz
   وcontrol=250 Hz.

---

## 3. عقد المتطلب قبل كتابة الكود

لا يبدأ تنفيذ recorder قبل إغلاق جلسة السلطة `J-R5.8-SJ.0`.

### 3.1 العقد المقترح

يفصل النظام بين ثلاثة مقاييس بدلاً من تسميتها كلها «jitter»:

1. **Base-tick release jitter**  
   `actual_hard_rt_entry_cycle - scheduled_hard_rt_release_cycle` عند
   1000 Hz. هذا يختبر مجدول HARD_RT نفسه.
2. **Per-task dispatch jitter**  
   الفرق بين موعد مهمة nav/control/guidance وبين لحظة استدعائها داخل
   HARD_RT cooperative loop، بمعدلاتها الفعلية من
   `FlightTasksConfig/Params::scheduler_rates`.
3. **Task execution time / WCET**  
   من switch-in/step-start إلى switch-out/step-end، ويظل مصدره
   `WcetTraceTable` وقياس step المباشر.

### 3.2 بوابات القبول المقترحة

> هذه القيم تصبح سلطوية فقط بعد مراجعة SRS في `J-R5.8-SJ.0`.

| البوابة | الحكم |
|---|---|
| الاكتمال | `observed_ticks == scheduled_ticks == expected_ticks` |
| الفقد | `dropped_ticks == 0` و`sequence_gaps == 0` |
| SR-TIM-002 المطابق للنص الحالي | `over_100us_count == 0` عبر ما لا يقل عن `100000` tick متتالية |
| التشخيص | p50/p95/p99/p99.9/max تُعرض ولا تستبدل gate «كل tick» |
| deadline | `deadline_misses == 0` لكل مهمة خاضعة للعقد |
| الحمل | `heavy_p99 <= idle_p99 * 1.50` وفق عقد R5.8 الحالي |
| الساعة | DWT frequency المقيسة/المعلنة تطابق clock tree، ولا wrap غير محسوب |
| الدليل | board identity + firmware hash + params hash + profile + toolchain موجودة ومختومة |

### 3.3 قرار cadence

- لا يسمى nav@1000 Hz «control».
- تقرأ الأداة المعدلات من payload الفعلي المختوم، لا من literals خاصة
  بالـbench.
- تعرض الواجهة القيم الفعلية read-only قبل التشغيل.
- أي تعارض بين `SRS.yaml` و`SCHEDULER_RATES.yaml` وpayload اللوحة يمنع
  التشغيل بصوت واضح.

---

## 4. رحلة المستخدم النهائية

```text
TopNav → Bench → Scheduler Jitter
    ↓
اختيار وحدة Pixhawk المسجلة
    ↓
فحص الجاهزية: board identity + اتصال + firmware/profile + DWT + أمان المشغلات
    ↓
اختيار idle / light / heavy / mission_workload
    ↓
تأكيد تشغيل bench firmware المخصص
    ↓
POST start → flash/configure → board boot → capture
    ↓
progress حي: المرحلة + العينات + الزمن + sequence health
    ↓
analyze → artifact finalize → SHA-256/Ed25519
    ↓
صفحة النتيجة: PASS/FAIL + histogram + percentiles + dropped/over-limit
    ↓
latest signed PASS يصبح مدخل scheduler_jitter في preflight
```

المستخدم لا يحتاج terminal أو CMake أو نسخ CSV يدوياً. ويبقى CLI مساراً
موازياً قابلاً للتكرار للمطور، لا المسار الوحيد.

---

## 5. المعمارية المستهدفة

### 5.1 طبقة القياس على اللوحة

ملفات جديدة مقترحة:

```text
embedded/bench/scheduler_jitter/
├── scheduler_jitter_recorder.hpp
├── scheduler_jitter_recorder.cpp
├── scheduler_jitter_profile.hpp
├── scheduler_jitter_protocol.hpp
├── scheduler_jitter_firmware_entry.cpp
└── CMakeLists.txt
```

`SchedulerJitterRecorder`:

- fixed-capacity، بلا heap أو lock أو I/O في hot path؛
- يسجل داخل tick مباشرة بعد عودة `vTaskDelayUntil` وقبل تشغيل أي user task؛
- يستخدم DWT cycles ويقارن بالموعد المتوقع في cycles؛
- يستخدم طرحاً wrap-safe لكل interval، ولا يحول CYCCNT إلى timestamp طويل
  بطريقة تفقد التفاف 32-bit؛
- يحتفظ بعدادات exact:
  `scheduled/observed/over_limit/dropped/sequence/max_cycles`;
- يحتفظ بهيستوغرام 1 µs ضمن نطاق تشخيصي ثابت، مع overflow bins معلنة؛
- يحتفظ بحلقة ثابتة لأكبر K anomalies فقط مع sequence id وtask/profile؛
- يملك writer واحداً في HARD_RT؛ snapshot النقل يأخذ نسخة coherent خارج
  hot path عبر double-buffer أو seqlock حقيقي؛
- لا يعتمد على polling لـ`last_jitter`.

### 5.2 hook عام محدود

لا يوضع منطق bench داخل خوارزميات GNC. يضاف إلى مجدول FreeRTOS hook اختياري
منخفض الكلفة:

```cpp
struct SchedulerTimingSink {
    virtual void on_release(const ReleaseTimingSample&) noexcept = 0;
};
```

أو function-pointer POD مكافئ إذا أثبت قياس overhead أن virtual dispatch لا
يلائم الميزانية. يكون `nullptr` في صورة الطيران العادية، ومثبتاً فقط في
bench firmware.

بوابة instrumentation overhead:

- صورة A بلا recorder وصورة B بالrecorder؛
- قياس p99/WCET لكليهما؛
- overhead معلن ومقيس، لا «مهمل»؛
- إذا تجاوز budget المراجع، يستخدم GPIO/DMA trace أو buffer أخف.

### 5.3 ملفات التشغيل

| profile | الغرض | الحمل |
|---|---|---|
| `idle` | أرضية FreeRTOS/DWT | HARD_RT synthetic step أدنى |
| `light_load` | هامش متوسط | CPU load مولد ثابت + telemetry |
| `heavy_load` | أسوأ حالة مخططة | حمل CPU محدد + ISR storm مضبوط |
| `mission_workload` | تمثيل التشغيل | nav/guidance/control/allocation بمعدلات payload الفعلية ومحفز HIL آمن |

مولد الحمل:

- deterministic ومثبت seed/config؛
- يقيس النسبة فعلياً عبر DWT، لا يدعي «50%» من loop count ثابت؛
- لا يستخدم dynamic allocation؛
- يعلن ISR source/frequency/duty cycle؛
- يرفض profile إذا لم يستطع تحقيق الحمل المطلوب ضمن tolerance.

### 5.4 السلامة

- firmware خاص بالـbench، منفصل عن mission flight image؛
- actuator/pyro outputs ممنوعة linker/configuration-time؛
- arming مرفوض؛
- واجهة المستخدم تعرض `BENCH FIRMWARE — ACTUATORS INHIBITED`;
- بدء الفلاش والتشغيل يحتاج مستخدماً مخولاً وتأكيداً واضحاً؛
- انقطاع الاتصال لا يحول run إلى PASS: الحالة `ABORT`؛
- run له حد زمني ثابت وينتهي محلياً حتى لو اختفى الخادم.

### 5.5 قناة النقل

جلسة النقل لا تفترض أن UART الحالي جاهز. تقارن وتختار واحداً صريحاً:

1. USB CDC خاص بالbench firmware؛ أو
2. TELEM1 UART DMA عبر bridge daemon.

العقد المغلق للإطارات:

```text
HELLO(board_id, unit_serial, firmware_hash, clock_hz, schema)
RUN_STARTED(run_id, profile, expected_ticks, rates, config_hash)
PROGRESS(sequence, observed_ticks, over_limit, dropped, elapsed_cycles)
HISTOGRAM_CHUNK(sequence, bin_start, counts[], crc32)
ANOMALY_CHUNK(sequence, samples[], crc32)
RUN_FINISHED(sequence, counters, metrics_digest, status)
```

كل frame تحمل schema version وsequence وCRC. gap أو duplicate متناقض أو
firmware/config mismatch يمنع finalize.

### 5.6 التحقق الخارجي

DWT هو المصدر الداخلي الأساسي، لكن أول اعتماد لكل board/config يحتاج
Saleae:

- GPIO pulse عند scheduled-release marker وactual-entry marker، أو قناة واحدة
  ذات ترميز متفق عليه؛
- capture لا يقل عن 60 ثانية لكل profile في حملة bring-up؛
- مقارنة DWT مقابل Saleae ضمن tolerance معلنة؛
- حفظ ملف التحليل الخارجي أو digest منه داخل bundle provenance؛
- لا يصبح Saleae مطلوباً لكل تشغيل دوري بعد إثبات correlation، إلا بعد
  تغيير clock/RTOS/priority/interrupt configuration.

---

## 6. الطبقة الأرضية والـartifacts

### 6.1 dispatcher

يضاف runner حقيقي في:

```text
tools/bench_dispatcher.py
py_glue/m13_py/server/bench/scheduler_jitter_service.py
```

المسؤوليات:

1. حل board المحددة والتحقق من identity.
2. بناء/اختيار bench firmware الموقعة.
3. تثبيت profile/config digest.
4. الفلاش عبر مسار firmware الموجود.
5. فتح transport والتحقق من `HELLO`.
6. جمع الإطارات مع sequence/CRC.
7. إظهار progress قابل للاستعادة.
8. رفض run ناقص أو متعارض.
9. كتابة `data.csv` و`metrics.json`.
10. استدعاء `bench_common.finalize_bundle`.

### 6.2 بنية metrics

```json
{
  "schema_version": 1,
  "bench": "scheduler_jitter",
  "target": {
    "board_id": "pixhawk-6x",
    "mcu": "stm32h7",
    "unit_serial": "...",
    "clock_hz": 480000000,
    "rtos": "freertos"
  },
  "profile": "heavy_load",
  "rates_hz": {
    "base_tick": 1000,
    "nav": 1000,
    "guidance": 100,
    "control": 250,
    "telemetry": 50,
    "health": 10
  },
  "completeness": {
    "expected_ticks": 100000,
    "scheduled_ticks": 100000,
    "observed_ticks": 100000,
    "sequence_gaps": 0,
    "dropped_ticks": 0
  },
  "release_jitter_us": {
    "min": 0,
    "p50": 0,
    "p95": 0,
    "p99": 0,
    "p999": 0,
    "max": 0,
    "over_100us_count": 0
  },
  "wcet_us": {},
  "thresholds": [],
  "verdict": "PASS"
}
```

القيم المثال أعلاه schema فقط، وليست نتائج متوقعة أو أدلة.

### 6.3 provenance الإلزامية

الحزمة الموقعة تغطي:

- raw histogram/anomaly data؛
- board id + silicon/board revision + unit serial؛
- bench firmware SHA-256؛
- mission/params/profile config hashes؛
- compiler/toolchain/FreeRTOS version؛
- CPU clock وDWT calibration؛
- task rates/priorities/deadlines؛
- load generator configuration؛
- expected/observed/sequence counters؛
- Saleae correlation digest عند الحاجة؛
- server collector version؛
- verdict وthreshold definition version.

لا يقبل preflight bundle غير موقعة، ناقصة، أو من board/config مختلفين عن
المركبة المختارة.

---

## 7. API الحقيقي

تضاف endpoints تحت router القائم:

| Method | Endpoint | الوظيفة |
|---|---|---|
| `GET` | `/api/bench/scheduler-jitter/readiness?unit_serial=` | فحص board/transport/firmware/safety |
| `POST` | `/api/bench/scheduler-jitter/runs` | بدء run بعد validation/audit |
| `GET` | `/api/bench/scheduler-jitter/runs/{run_id}/status` | progress durable |
| `POST` | `/api/bench/scheduler-jitter/runs/{run_id}/abort` | abort واضح ومدقق |
| `GET` | `/api/bench/scheduler-jitter/runs/{run_id}/metrics` | metrics typed |
| `GET` | `/api/bench/scheduler-jitter/runs/{run_id}/histogram` | بيانات الرسم |
| `GET` | `/api/bench/runs/{unit_serial}` | التاريخ المشترك الموجود |

آلة الحالات:

```text
QUEUED → PREFLIGHTING → FLASHING → WAITING_FOR_BOARD
→ CAPTURING → ANALYZING → SIGNING → COMPLETE
                         ↘ FAILED
أي حالة قابلة للإيقاف → ABORTED
```

- state وprogress وسبب الفشل durable عبر restart؛
- لا background exception يختفي؛
- محاولة بدء run ثانية على الوحدة نفسها تعطي conflict صريح؛
- permissions تفصل القراءة عن start/abort/flash؛
- response schemas لها parity TypeScript/Python واختبارات wire حقيقية.

---

## 8. الواجهة التي يصل إليها المستخدم

ملفات مقترحة:

```text
web/src/views/bench/SchedulerJitterView.vue
web/src/components/bench/SchedulerJitterReadiness.vue
web/src/components/bench/SchedulerJitterRunControls.vue
web/src/components/bench/SchedulerJitterProgress.vue
web/src/components/bench/SchedulerJitterResult.vue
web/src/stores/useSchedulerJitterBenchStore.ts
web/src/api/schedulerJitterBench.ts
```

### 8.1 قبل التشغيل

- board selector يعرض الوحدات الحقيقية فقط؛
- badge واضح: Pixhawk 6X / STM32H7 / FreeRTOS؛
- profile selector مع شرح الحمل والمدة؛
- المعدلات والأولوية والthresholds read-only من readiness response؛
- قائمة preconditions: connected، identity match، DWT ready، safe outputs،
  signed firmware، storage available؛
- Start مع تأكيد أن firmware ستُفلش وأن المخرجات inhibited.

### 8.2 أثناء التشغيل

- state الحالي لا spinner عام فقط؛
- expected/observed ticks؛
- elapsed/remaining؛
- transport sequence health؛
- current over-limit/dropped counters؛
- زر Abort؛
- انقطاع الاتصال يظهر failure reason ولا يحافظ على progress أخضر قديم.

### 8.3 بعد التشغيل

- verdict أعلى الصفحة مع سبب دقيق؛
- histogram وخط 100 µs؛
- p50/p95/p99/p99.9/max؛
- `over_100us_count`, dropped ticks, deadline misses؛
- مقارنة idle مقابل heavy؛
- per-task table لـnav/control/guidance/telemetry/health؛
- provenance panel ملاصقة للنتيجة؛
- signature verification وحالة freshness؛
- تنزيل artifact bundle؛
- رابط إلى run history؛
- رابط من بطاقة preflight `MISSING/STALE/FAIL` مباشرة لهذه الصفحة.

### 8.4 صدق العرض

- `planned` لا يظهر كخيار قابل للتشغيل بلا تفسير؛
- بعد backend-only يصبح `beta` مع disclosure؛
- لا يتحول إلى `available` إلا بعد نجاح vertical E2E على Pixhawk؛
- أرقام host-stub لا يجوز وسمها `flight_target_wcet`;
- لا تعرض UI PASS إذا لم يكتمل count أو فشل التوقيع/الهوية.

---

## 9. مراحل التنفيذ

| Session | النطاق | المخرج الحاجب |
|---|---|---|
| `J-R5.8-SJ.0` | توحيد SRS/cadence/metric/DAL | نص واحد لـSR-TIM-002 + thresholds versioned |
| `J-R5.8-SJ.1` | recorder pure C++ + histogram + wrap math | unit/adversarial/property tests |
| `J-R5.8-SJ.2` | FreeRTOS timing hook + host-stub integration | كل tick مسجل داخل scheduler بلا polling |
| `J-R5.8-SJ.3` | Pixhawk DWT + bench firmware + safe-output image | تشغيل محلي على اللوحة وهوية صحيحة |
| `J-R5.8-SJ.4` | idle/light/heavy/mission profiles | حمل مقيس وحتمي وbounded |
| `J-R5.8-SJ.5` | USB CDC أو TELEM1 protocol | loss/CRC/reconnect fault tests |
| `J-R5.8-SJ.6` | dispatcher + artifacts + signing | CLI run ينتج bundle قابلة للتحقق |
| `J-R5.8-SJ.7` | durable service + REST API | start/status/abort/restart recovery |
| `J-R5.8-SJ.8` | Vue route/store/charts/history | رحلة مستخدم كاملة من TopNav |
| `J-R5.8-SJ.9` | preflight identity binding | bundle الصحيحة فقط تغلق gate |
| `J-R5.8-SJ.10` | Saleae correlation + 3-unit campaign | دليل HIL واعتماد `available` |

لا تغلق Session منفردة الميزة كلها. حالة feature تبقى:

```text
planned → beta (board+API callable) → available (UI+signed HIL+preflight)
```

---

## 10. الاختبارات الإلزامية

### 10.1 recorder والرياضيات

- exact threshold: 99/100/101 µs؛
- percentile ranks عند N صغير وكبير؛
- empty/one-sample/full histogram؛
- DWT wrap قبل/عند/بعد `UINT32_MAX`؛
- early/late signed delta؛
- counter saturation؛
- sequence gap/duplicate/out-of-order؛
- no allocation في capture؛
- instrumentation overhead budget.

### 10.2 FreeRTOS

- host stub: كل scheduled release ينتج sample واحدة؛
- overrun لا يعيد anchor بصمت من دون dropped-cycle accounting؛
- task rates غير الافتراضية من payload تؤثر في expected sequences؛
- priority inversion وISR storm fault injection؛
- stop/abort أثناء capture؛
- recorder disabled في flight image الطبيعية؛
- static resource budget وstack high-water.

### 10.3 transport والـbackend

- CRC corrupt، chunk missing، reconnect، board reset؛
- firmware/config/board mismatch؛
- server restart في كل state؛
- concurrent start conflict؛
- abort audit؛
- unsigned/incomplete artifact rejected؛
- tamper hash rejected؛
- FastAPI↔TypeScript schema parity.

### 10.4 UI

- readiness failures مفهومة؛
- start payload يحمل unit/profile الفعليين؛
- progress لا يتقدم بعينات مكررة؛
- disconnect يتحول إلى failure ظاهر؛
- threshold chart والجدول يستهلكان backend metrics دون إعادة حساب؛
- provenance بجانب verdict؛
- preflight deep-link؛
- Playwright: المستخدم يبدأ run test-double، يراقبه، يفتح النتيجة والتاريخ؛
- RTL/accessibility/keyboard/abort confirmation.

### 10.5 Test-the-tester

أي gate جديد مثل `check_scheduler_jitter_evidence.py` يحتاج خمسة اختبارات على
الأقل: negative، positive، exemption إن وجدت، malformed/edge، live-repo
smoke.

---

## 11. بوابات القبول النهائية

### Board

- [ ] القياس على Pixhawk 6X الحقيقي، لا host stub.
- [ ] DWT clock مثبتة ومقارنة خارجياً.
- [ ] `100000/100000` tick متتالية بلا gap/drop.
- [ ] idle/light/heavy تعمل بإعدادات حمل مقيسة.
- [ ] safe-output image تمنع actuator/pyro.
- [ ] RAM/flash/CPU/WCET ضمن budgets المقيسة.

### Artifact

- [ ] data + metrics + metadata + verdict مكتملة.
- [ ] كل مدخل reproducibility داخل hash.
- [ ] Ed25519 verify ينجح.
- [ ] board/vehicle/config identity مترابطة.
- [ ] corrupt/incomplete/unsigned لا يصل إلى PASS.

### Backend/API

- [ ] dispatcher يسجل `scheduler_jitter` فعلياً.
- [ ] start/status/abort/metrics endpoints حقيقية.
- [ ] jobs durable عبر restart.
- [ ] exceptions تتحول إلى FAILED/ABORT مع audit.
- [ ] wire parity واختبارات non-default كاملة.

### UI

- [ ] route مخصص ظاهر من TopNav/Bench.
- [ ] يستطيع المستخدم تشغيل الأداة بلا terminal.
- [ ] readiness/progress/result/history كلها متاحة.
- [ ] provenance وthreshold ملاصقان للقيمة.
- [ ] بطاقة preflight تصل إلى الأداة.
- [ ] لا `planned` قابل للنقر بوصفه قدرة جاهزة.

### Campaign

- [ ] ثلاث وحدات Pixhawk مختلفة.
- [ ] ثلاث runs متتالية لكل profile ولكل وحدة.
- [ ] correlation مع Saleae.
- [ ] reviewer sign-off.
- [ ] registry يتحول إلى `available`.
- [ ] preflight يستهلك الدليل ويمنع stale/mismatched evidence.

---

## 12. المخاطر والقرارات المسبقة

| الخطر | المعالجة |
|---|---|
| DWT يلتف كل ~8.95 s | delta wrap-safe + wrap tests؛ لا timestamp naïve |
| recorder يغير jitter | A/B overhead campaign + GPIO fallback |
| histogram يخفي spike | threshold compare exact cycles + max + anomaly ring |
| transport يفقد chunks | sequence+CRC؛ أي gap = ABORT |
| حمل «100%» غير حقيقي | قياس duty cycle/WCET، لا loop-count claim |
| UI تعرض بيانات host كهدف | target/provenance typed ومقيدة |
| bundle من board أخرى | identity binding عند finalize وعند preflight |
| تعريف SR متعارض | Phase 0 blocker قبل التنفيذ |
| قناة UART غير موجودة | transport session مستقلة؛ لا mock في HIL closure |
| run يفلش board دون وعي المستخدم | permission + confirmation + audit |

---

## 13. ما ليس ضمن الخطة

- إعادة إحياء أداة Linux/Jetson القديمة؛
- ربط POSIX host jitter بـpreflight؛
- تغيير خوارزميات GNC لتحسين رقم benchmark؛
- اعتبار host-stub أو simulation دليلاً عتادياً؛
- تشغيل benchmark داخل flight mission؛
- قبول p99 وحده إذا بقي نص SRS يطلب كل tick؛
- ادعاء `available` قبل رحلة UI→board→artifact→preflight كاملة.

---

## 14. تعريف الاكتمال

تكتمل الخطة فقط عندما يستطيع مستخدم مخول فتح
`/bench/scheduler-jitter`، اختيار Pixhawk 6X حقيقية، رؤية readiness، تشغيل
profile، متابعة `100000` tick بلا فقد، الحصول على PASS/FAIL مع histogram
وprovenance وتوقيع صحيح، ثم رؤية نفس run — بهوية الوحدة والـfirmware
نفسهما — تغلق أو تمنع بوابة `scheduler_jitter` في preflight.

أي تنفيذ يتوقف عند recorder أو CLI أو endpoint أو mock UI هو **شريحة جزئية**
ولا يحقق هدف هذه الخطة.
