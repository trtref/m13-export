# خطة Hardware Preflight الكامل وAssemble الحي

> **المعرّف:** `J-HW-PREFLIGHT-LIVE-ASSEMBLE`  
> **التاريخ:** 2026-08-04  
> **الحالة:** `PLAN-READY · NOT-IMPLEMENTED`  
> **التنفيذ الفيزيائي الأول:** mPilot H753 / FMUv6X RC06  
> **النطاق المعماري:** عام لكل لوحة، مع provider صريح لكل BSP  
> **المرجع النقاشي:**
> [`00_HARDWARE_PREFLIGHT_CONFIGURED_DEVICES_DISCUSSION.md`](00_HARDWARE_PREFLIGHT_CONFIGURED_DEVICES_DISCUSSION.md)  
> **القواعد الحاكمة:** #2، #8، #11، #13، #15، #20، #95

---

## 0. النتيجة التنفيذية المقصودة

تغلق هذه الخطة الخلط الحالي بين ثلاثة أشياء مختلفة:

1. **التكوين الكامل** الذي اختاره المستخدم، ويشمل اللوحة وكل الأجهزة
   الخارجية المختارة.
2. **خطة الفحص المرحلية** التي تحدد ما يجب نجاحه الآن وما يؤجل وما يجوز
   رصده بأمان.
3. **التقرير المادي** الذي تستطيع اللوحة نشره فعلياً ضمن ذاكرة وزمن
   محدودين.

بعد التنفيذ يصبح المسار:

```text
Configure full HardwareConfigurationV2
        │
        ▼
Validate electrical/protocol/runtime facts
        │
        ▼
Derive + hash one canonical ProbePlan
        │
        ▼
Materialize ProbePlan + full configuration into hardware_preflight
        │
        ▼
Flash/read-back exact artifact over SWD
        │
        ├── Board Preflight: core + fixed onboard required
        │                    selected external devices deferred
        │
        └── Assemble: same artifact, live read-only monitoring
                      onboard samples + external recognition/faults
```

لا يُحذف GPS أو الراديو أو seeker أو servo أو أي جهاز خارجي مختار كي ينجح
Board Preflight. وفي المقابل لا يصبح وجود درايفره داخل الصورة دليلاً على أنه
موصول أو يعمل.

النجاح النهائي لهذه الخطة يعني:

- بناء artifact واحد من التكوين الكامل.
- تطابق `configuration_hash + probe_plan_hash + artifact_sha256` من الخادم
  إلى target ثم إلى الدليل المقروء.
- نجاح فحص اللوحة العارية مع إبقاء الخارجيات غير الموصولة مؤجلة.
- تحوّل Assemble إلى شاشة عتاد حي تعرض قراءات الداخل وحالة الخارجيات
  القابلة للإثبات.

لا يعني ذلك HIL أو flight readiness أو نجاح اختبارات المشغلات الوظيفية.

---

## 1. خط الأساس الذي لا يجوز إعادة تفسيره

### 1.1 الدليل المادي الموجود

الدليل التالي مثبت فعلياً ويظل صالحاً بدلالته الأصلية فقط:

- [`docs/validation/mpilot-h753/m13_hardware_preflight_2026-08-03.md`](../../docs/validation/mpilot-h753/m13_hardware_preflight_2026-08-03.md)

وهو يثبت على اللوحة ذات UID
`360039000751333034383239`:

- boot فعلي على STM32H753.
- تطابق flash/read-back مع artifact المبني.
- نجاح startup وD2 SRAM3 mailbox.
- نجاح ثمانية probes داخلية: ثلاثة IMU، magnetometer، barometer، مراقبا
  INA228، وFM25V05.

هذا الدليل **لا** يثبت LAN8742 أو PX4IO أو أي جهاز خارجي أو Assemble حي أو
HIL. تقرير schema v2 القديم يبقى `legacy_board_preflight` ولا يُرقّى صامتاً
إلى دليل الخطة الجديدة.

### 1.2 الحقيقة البرمجية الحالية

| الجزء | الموجود الآن | الفجوة |
|---|---|---|
| `HardwareConfigurationV2` | يحتفظ بالتكوين الكامل | دلالة الفحص غير موجودة داخله ولا ينبغي حشرها فيه |
| `project_probe_plan()` | ينسخ كل topology edge كـchannel | يخلط data/power/control/pyro ولا يصف requirement أو safety أو observability |
| mPilot validator | يطلب مساواة assignments مع 8 endpoints | يرفض التكوين الكامل الصحيح |
| materializer | يولد كل components/assignments | لا يولد ProbePlan ولا بصمته |
| target report v2 | 8 صفوف ثابتة، one-shot | لا يمثل الخارجيات ولا stream حي ولا `probe_plan_hash` |
| SWD collector | flash/read-back ولقطتان متطابقتان | decoder ثابت على 8 صفوف ولا يملك live session |
| Assemble UI | إسقاط topology ثابت | لا يعرض board heartbeat أو samples أو discovery/identity/freshness |
| mPilot BSP | يملك مسارات ودرايفرات الداخل ومعظم الخارجيات | لا توجد طبقة monitoring موحدة وآمنة لكل مسار |

### 1.3 سياسة استعمال المرجع

المجلد `goz/‏‏GNC_STM - نسخة` مرجع donor للوحة نفسها وللسلوك المقاس، وليس
runtime authority داخل m13. يُستفاد خصوصاً من:

- `DOCS/HARDWARE/HW_LIVE_STATUS.md`
- `DOCS/HARDWARE/CUBE_PINOUT_RC06.md`
- `DOCS/HARDWARE/mPilot_BOARD.{md,json}`
- globals التشخيصية المقروءة عبر SWD في `firmware/hal/` و`firmware/app/`
- عقود اللوحة في `firmware/board/board_mpilot_h753.h`

كل حقيقة من المرجع تدخل board manifest مع source، ثم تحتاج implementation
m13 واختبارات host/ARM، وأي ادعاء مادي جديد يحتاج قراءة من لوحة m13 نفسها.
لا يُنسخ success flag من donor ولا يُستخدم وجود كود المرجع بديلاً عن handler
منتج في m13.

---

## 2. السبب الجذري

الخطأ ليس في شرط مساواة واحد فقط. السبب الجذري أن قائمة
`HardwareConfigurationV2.assignments` استُعملت في الوقت نفسه كأنها:

- حقيقة ما اختاره المستخدم.
- مجموعة فحص Board Preflight.
- جدول التقرير الذي ينشره target.

وهذه المجموعات ليست متساوية:

```text
Configured set
  = fixed board identity + selected external installations

Board Preflight required set
  = MCU/memory/clock/internal buses + fixed onboard probes

Assemble observable set
  = required onboard + selected external entries whose safe monitor exists
```

الإصلاح الجذري هو إنشاء إسقاط canonical مستقل اسمه `HardwareProbePlan`، لا
إضعاف validation ولا إضافة استثناء UI.

---

## 3. قرارات معمارية ملزمة

### D1 — التكوين يبقى كاملاً

`configuration_hash` يغطي التكوين الكامل، بما فيه كل جهاز خارجي اختاره
المستخدم. لا تنشأ نسخة board-only ولا تُحذف assignments عند تغيير
`configuration_purpose` إلى `hardware_preflight`.

### D2 — ProbePlan سلطة server واحدة

يشتق الخادم ProbePlan من:

- `HardwareConfigurationV2` المختوم.
- snapshot كتالوج واحد.
- حقائق board manifest/BSP probe provider.
- إصدار سياسة الفحص.

لا تعيد الواجهة ولا SWD collector ولا target اشتقاق الخطة من تلقاء نفسها.
المادة المولدة تحمل الجدول نفسه إلى C++.

### D3 — ثلاث هويات غير قابلة للاستبدال

| الهوية | ما تغطيه |
|---|---|
| `configuration_hash` | كل حقيقة مؤلفة في التكوين |
| `probe_plan_hash` | التصنيف المرحلي، handlers، sample schemas وسياسات الأمان |
| `artifact_sha256` | البايتات المحروقة فعلياً |

أي تغير في واحدة منها يجعل build/evidence السابقة stale. لا يُقبل
topology fingerprint بديلاً عن ProbePlan hash.

### D4 — نتيجة اللوحة منفصلة عن جاهزية التجميع

لا يوجد `overall_status` واحد يطمس المعنى. التقرير والخادم يعرضان:

- `board_preflight_verdict`: يخص core وrequired onboard فقط.
- `assembly_observation_summary`: يخص الخارجيات المختارة وحالتها الحالية.

يمكن أن تكون النتيجة:

```text
Board PASS · 3 external pending · 1 connection not observable
```

دون تناقض.

### D5 — نفس artifact، انتقال تشخيصي محدود

بعد نجاح boot لا يتجمد target في one-shot loop. يبقى artifact نفسه عاملاً
في monitor loop محدود. ينتقل من `board_preflight` إلى `assemble_monitor`
بأمر SWD mailbox مغلق ومبصوم، وليس بإعادة حرق صورة أخرى.

الأوامر الوحيدة في هذه الخطة:

```text
ENTER_ASSEMBLE_MONITOR
STOP_ASSEMBLE_MONITOR
```

لا توجد أوامر servo أو PWM أو CAN actuation أو pyro أو ignition.

### D6 — Assemble ليست سلطة تأليف

Assemble تقرأ وتفسر فقط. تغيير device/driver/endpoint/protocol يعيد المستخدم
إلى Configure، وينشئ version جديداً، ثم validate/build/flash جديداً.

### D7 — لا Ethernet مطلوب

التنفيذ الأول يستخدم ST-Link/SWD الموصول أصلاً. LAN8742 fixed onboard PHY
يُفحص عبر MDIO بهوية آمنة؛ link cable ليس شرطاً لنجاح board identity.
Ethernet transport يمكن إضافته لاحقاً كـprovider آخر، لكنه ليس اعتماداً لهذه
الخطة ولا fallback صامتاً.

### D8 — mPilot أول provider، لا hardcode عام

العقود والـAPI والواجهة عامة لكل اللوحات. mPilot H753 هو أول provider مادي.
Pixhawk 6X وMicoAir H743 يبقيان `live_assemble_unavailable` حتى يملكا report
ABI وcollector ودليل عتاد خاصاً بهما؛ لا تعرض الواجهة بيانات synthetic مكان
ذلك.

### D9 — Bench مؤجل عمداً

لا تنفذ هذه الخطة حركة servo أو قياس bandwidth أو continuity أو ignition أو
اختبارات حمل وطاقة. بعد نجاح Assemble حياً على اللوحة تُنشأ وثيقة نقاش
مستقلة، ثم خطة Bench مستقلة.

---

## 4. نموذج ProbePlan canonical

### 4.1 العقد

ينشأ ملف جديد:

- `py_glue/m13_py/server/hardware_probe_plan.py`

ويملك schema v1 ودالة pure واحدة للاشتقاق والتجزئة. الشكل المنطقي:

```yaml
schema_version: 1
policy_version: 1
configuration_id: <id>
configuration_version: <n>
configuration_hash: <sha256>
catalog_snapshot_sha256: <sha256>
topology_fingerprint: <sha256>
board_id: board/mpilot-h753
provider_id: mpilot-h753-swd-mailbox-v3
provider_contract_version: 1
probe_plan_hash: <sha256>
entries:
  - plan_index: 0
    probe_key: board/mpilot-h753/core/processor
    source_kind: board_core
    component_instance_id: null
    endpoint_id: null
    requirement: required_onboard
    board_preflight_policy: required
    assemble_policy: continuous
    observability: identity_and_sample
    sample_schema_id: processor_health_v1
    safety_class: read_only_passive
    handler_id: mpilot.processor_identity
```

كل entry يحمل، حيث ينطبق:

- component/catalog/endpoint/driver/protocol identity.
- transport، bus instance، address/node، connector وpins.
- power rail والجهد والحد ومصدر الحقيقة.
- requirement والمرحلة.
- نوع observability والحد الأدنى للدليل.
- sample schema والوحدات/scales.
- timeout/cadence/freshness bounds.
- safety class وhandler مسجلين، لا نصوصاً حرة.

### 4.2 وصف الحالات دون خلط

يفصل العقد بين ثلاثة محاور:

| المحور | القيم الأساسية |
|---|---|
| Requirement | `required_onboard`, `configured_external`, `board_infrastructure` |
| Stage policy | `required`, `deferred`, `continuous`, `prohibited` |
| Observation | `not_attempted`, `ready`, `configured_not_observed`, `observed_unrecognized`, `connected_recognized`, `connected_streaming`, `recognized_faulted`, `connection_not_observable`, `active_test_prohibited` |

لا تُستعمل `required_onboard` كأنها نتيجة قياس، ولا `ready` بلا مرحلة
ومصدر دليل.

### 4.3 وصف observability

القيم المغلقة:

- `identity_and_sample`
- `identity_only`
- `passive_stream`
- `transport_activity_only`
- `connection_not_observable`
- `active_test_prohibited`

أما `safety_class` فهو عقد مستقل مغلق:

- `read_only_passive`
- `non_actuating_identity_query`
- `connection_not_observable`
- `active_test_prohibited`

لا يسمح الصنف الثاني إلا برسالة هوية موثقة لا تغيّر configuration ولا arming
ولا output؛ وكل opcode مسموح يكون جزءاً من provider contract واختباراته، لا
قراراً عاماً يتخذه driver وقت التشغيل.

PWM أحادي الاتجاه لا يصبح connected لأن PX4IO يعمل. نجاح PX4IO يثبت المسار
الداخلي إلى coprocesor فقط، أما وجود servo الخارجي فيبقى
`connection_not_observable` ما لم توجد feedback أو قياسات أخرى صريحة.

### 4.4 وصف sample schemas

ينشأ registry مغلق للعينات، ولا تحمل الواجهة offsets يدوية:

- `imu_v1`: gyro، accel، temperature.
- `mag_v1`: magnetic field، temperature إن وفره driver.
- `baro_v1`: pressure، temperature، altitude.
- `power_v1`: voltage، current، power، shunt voltage.
- `gnss_fix_v1`: fix status، lat/lon، altitude، velocity، freshness.
- `serial_frame_health_v1`: valid frames، CRC failures، last frame age.
- `can_node_health_v1`: node، heartbeat، protocol identity، last frame age.
- `actuator_feedback_v1`: reported position/status فقط، بلا command.
- `storage_health_v1`, `phy_identity_v1`, `processor_health_v1`.

الـwire يستخدم integers ثابتة العرض وscale مسجلاً؛ لا floats في mailbox.
أي إضافة schema تحتاج bump واختبارات Python/C++/TS parity.

### 4.5 hash recipe

`probe_plan_hash` هو SHA-256 لـcanonical JSON على كل الحقول التنفيذية، مع:

- UTF-8.
- keys مرتبة.
- separators ثابتة.
- entries مرتبة حسب `probe_key` ثم يمنحها generator `plan_index` متتابعاً.
- منع NaN/Infinity والقيم الحرة.
- عدم إدخال timestamps أو absolute paths.

تُختبر الحتمية بإنتاج الخطة والبناء مرتين في مسارين مختلفين ومقارنة البايتات.

---

## 5. حقيقة اللوحة والقدرات

### 5.1 امتداد board manifest

يُمدد schema الإضافي إلى `$id: v1.4.0` مع بقاء `schema_version: 1`، وتضاف
كتلة مغلقة مثل:

```yaml
hardware_probe_provider:
  id: mpilot-h753-swd-mailbox-v3
  transport: swd_mailbox
  max_probe_entries: 32
  max_report_bytes: 8192
  command_policy: observation_only
  capabilities: [...]
```

وتصبح كل capability source-backed وتحدد handler/sample/safety، بدلاً من
if-statements متناثرة في backend.

الملفات:

- `embedded/boards/_schema/board_v1.yaml`
- `embedded/boards/mpilot-h753/board.yaml`
- `embedded/boards/mpilot-h753/default.bsp`
- `tools/extract_board_protocols.py`
- `py_glue/m13_py/server/hardware_catalog_v2.py`

### 5.2 جرد mPilot الملزم

| الفئة | Board Preflight | Assemble |
|---|---|---|
| MCU/clock/memory/startup/RCC/GPIO | required | health/heartbeat مستمر |
| LINS688BF/IIM42652/ICM45686 | identity + finite sample required | samples + rates/freshness |
| BMM150/BMP388 | identity + finite sample required | samples + rates/freshness |
| INA228 PM1/PM2 | identity + finite sample required | voltage/current/power live |
| FM25V05 | non-destructive functional probe required | health/counters، لا chart زائف |
| LAN8742 fixed PHY | MDIO identity/reset status required | link state اختياري؛ لا cable مطلوب للهوية |
| IWDG | board-core status، ليس external component | heartbeat/reset diagnostics فقط |
| STM32F103/PX4IO | read-only protocol identity بعد فصل probe عن actuator init | يثبت internal IO path فقط؛ external PWM servo غير قابل لإثبات الاتصال |
| NavData/UBX GPS | deferred | configured protocol frames/identity/freshness |
| DroneCAN GPS | deferred | configured node + heartbeat/Fix2، بلا auto-bind |
| RFD900x | deferred | activity/frames إن توفر RX؛ TX-only = connection not observable |
| UART8 seeker | deferred | framed receive/CRC/freshness؛ لا scan عشوائي |
| AC160 | deferred | feedback/identity فقط؛ command والحركة محظوران |
| XQPower CAN | deferred | heartbeat/identity query آمنة فقط؛ motion محظور |
| PWM servo | deferred | PX4IO identity منفصلة؛ servo نفسه connection not observable |
| L431 presence | deferred | safe presence فقط |
| L431 ignition | active test prohibited | لا إرسال أمر ignition مطلقاً |

ملاحظة مهمة: الدليل القديم نجح لثمانية أجهزة. إدخال LAN8742 وPX4IO في
المجموعة الجديدة يحتاج اختباراً مادياً جديداً؛ لا يُكتب أنهما passed قبل
ذلك. وإذا تعذر probe read-only للـPX4IO فلا يُعاد استعمال
`Px4IoPwmOut::init()` لأنه يكتب failsafe/direct/arming registers؛ يبقى
`board_infrastructure_unproven` حتى إنشاء probe غير مشغّل.

### 5.3 الطاقة

تُفصل power topology عن data probe:

- البطارية العادية قد تكون rail source بلا endpoint بيانات، ولا يطلب لها
  assignment زائف.
- BMS/Smart battery يحتاج endpoint فقط إذا كان له SMBus/CAN telemetry.
- Board Preflight يتحقق من تغذية اللوحة المحدودة التيار، ولا يشترط تشغيل
  rails الخارجية.
- كل جهاز خارجي Powered يحتاج rail/voltage/current facts متوافقة قبل السماح
  بمراقبته في Assemble.
- غياب rail لا يشغل probe؛ يظهر `configured_not_observed` مع remediation.
- لا يتحكم هذا artifact بمفاتيح طاقة المشغلات أو pyro.

---

## 6. التوليد والبناء وسلسلة الهوية

### 6.1 materializer

يُعدل:

- `py_glue/m13_py/server/hardware_materializer.py`
- `embedded/firmware/hardware_configuration_runtime.hpp`
- `embedded/firmware/hardware_configuration_runtime.cpp`

ليستقبل ProbePlan المحسوب كمدخل صريح، ويولد:

- `hardware_probe_plan.manifest.json`
- `hardware_probe_plan.generated.hpp`
- `hardware_probe_plan.generated.cpp`
- CMake binding.

يتضمن C++ جدولاً ثابتاً ذا `plan_index`، handler enum، stage policy، safety
class، sample schema، والtuple الفيزيائي. target لا يحمل JSON parser ولا
يعيد قراءة الكتالوج.

### 6.2 حدود الموارد

- mPilot provider يرفض أكثر من 32 entry قبل البناء بصوت واضح.
- report buffers + control mailbox تبقى ضمن 8 KiB محجوزة ومثبتة في linker.
- `static_assert` يربط الحجم بالمنطقة المحجوزة.
- map gate يفحص FLASH/RAM/D2 mailbox budgets في كل ARM build.
- لا allocation ديناميكي ولا recursion ولا unbounded scanning.
- أي لوحة أخرى تعلن حدودها في provider، لا ترث حدود mPilot ضمنياً.

### 6.3 build binding

ينشأ `HardwareBuildBindingV2` يحمل:

- `binding_schema_version: 2`
- `probe_plan_schema_version`
- `probe_plan_hash`
- digests ملفات الخطة المولدة.

يُضاف ذلك إلى signed build sidecar و`HardwareArtifactManifest`. البناء يفشل
إذا كانت الخطة أعيد اشتقاقها بعد materialization أو تغير catalog/config.

### 6.4 backward compatibility

- `LegacyHardwareBuildBindingV1` يقرأ الصفوف القديمة التي بلا discriminator.
- `HardwareBuildBindingV2` مطلوب لكل build جديد.
- legacy build يُعرض، لكن لا يبدأ Assemble حي ويطلب rebuild.
- evidence v1/report v2 يبقيان قابلين للقراءة كـlegacy.
- evidence v2/report v3 فقط يثبتان ProbePlan الجديد.
- لا backfill hash متخيل من بيانات قديمة ولا mutation صامتة للسجلات.

قاعدة SQLite الحالية تحفظ payload JSON؛ لذلك الهجرة parser/model migration
وليست ALTER يطمس التاريخ. تضاف fixture لقاعدة قديمة واختبار restart كامل.

---

## 7. target runtime وmailbox v3

### 7.1 الملفات الرئيسية

- `embedded/boards/mpilot-h753/hardware_preflight_report.h`
- `embedded/boards/mpilot-h753/hardware_preflight.cpp`
- `embedded/boards/mpilot-h753/hardware_preflight.hpp`
- `embedded/boards/mpilot-h753/sensor_buses_init.cpp`
- `embedded/boards/mpilot-h753/sensor_buses_init.hpp`
- `embedded/boards/mpilot-h753/stm32_sensor_bus_factory.cpp`
- `embedded/boards/mpilot-h753/linker.ld`
- `embedded/boards/mpilot-h753/startup.S`
- `embedded/firmware/main.cpp`
- `embedded/boards/mpilot-h753/CMakeLists.txt`

### 7.2 report v3

التقرير bounded وثابت الحجم، لكن صفوفه indexed من ProbePlan بدلاً من 8
device IDs hardcoded. رأس التقرير يحمل:

- magic/schema/size.
- configuration id/version/hash.
- catalog/topology/probe-plan hashes.
- materialization/build audit identity غير الدائرية اللازمة للمطابقة.
- boot nonce، publication sequence، target monotonic timestamp.
- board verdict، required/pass/fail/deferred counts.
- buffer generation وCRC وcompletion marker.

كل صف يحمل:

- `plan_index` وstate/fault.
- evidence kind/source.
- identity expected/observed ضمن حقول bounded.
- sample schema id.
- sample sequence/count/timestamp.
- fixed-point payload union.
- frame/CRC/timeout counters عند الحاجة.

لا تنسخ component strings إلى كل publication؛ الخادم يحل `plan_index` من
الخطة الموقعة.

لا يُضمّن `artifact_sha256` داخل artifact نفسه لأن ذلك ينشئ hashاً دائرياً.
سلطته تبقى في BuildBinding الموقّع، ويثبت الخادم البايتات الجارية بقراءة
FLASH مستقلة ومقارنتها به قبل قبول التقرير أو بدء live session.

### 7.3 الاتساق أثناء القراءة

يستخدم target double-buffer أو seqlock واضحاً:

1. generation odd أثناء الكتابة.
2. كتابة header/rows.
3. CRC.
4. completion marker.
5. generation even أخيراً.

الجامع يقبل snapshot فقط إذا كانت generation نفسها قبل/بعد النسخ، even،
والـCRC صحيح. لا يشترط تطابق تقريرين كاملين إذا كان target يحدثه باستمرار؛
يشترط snapshot واحداً متسقاً ثم sequence أحدث لقياس الحياة.

### 7.4 control mailbox

ينشأ mailbox مستقل، fixed ABI، ويحتوي:

- magic/schema/size.
- command sequence.
- boot nonce المتوقع.
- configuration/probe-plan hash prefixes أو index لجدول الهوية.
- command enum المغلق.
- CRC + commit marker.

target يرفض replay، wrong boot/hash، unknown command، malformed CRC. عند
انتهاء lease أو فقد command heartbeat يعود إلى board monitor الآمن ويغلق
external transports. لا ينتقل مطلقاً إلى actuator mode.

عنوان control mailbox وحجمه يُستخرجان من ELF/build binding السلطويين؛ لا
يقبل endpoint عنوان ذاكرة أو path أو command value من المستخدم.

### 7.5 دورة target

```text
boot
  → clear both mailboxes
  → core + required onboard checks
  → publish board verdict
  → keep internal sampling/heartbeat alive
  → wait for a valid ENTER_ASSEMBLE_MONITOR command
  → open only configured, source-backed, passive/safe monitors
  → publish observation updates
  → STOP/lease timeout → close external monitors
```

فشل onboard لا يدخل BKPT صامتاً بعد نشر تقرير واحد. يبقى monitor loop حياً
للتشخيص، مع verdict failed. HardFault وحده يمر عبر fault handler المعلن.

### 7.6 الأمان التنفيذي

- compile-time forbidden calls تمنع ربط fire/write-pulse/servo-command ضمن
  target monitor dispatcher.
- drivers التي تجعل `init()` يرسل أوامر تشغيل تحتاج method منفصلة
  `probe_observation()` أو adapter ذا safety class محددة؛ لا يُستعمل init
  العام بلا تدقيق.
- UART/I2C/CAN لا تُمسح عشوائياً؛ تُفتح tuples المختارة فقط.
- CAN discovery غير المختار يسمح به فقط إذا كان passive ومصرحاً في provider.
- ignition وpyro يظلان `active_test_prohibited` حتى لو ظهر node.
- actuator وpyro power يبقيان مفصولين في Board Preflight وAssemble ضمن هذه
  الخطة.

---

## 8. خدمة SWD وAssemble live

### 8.1 فصل المسؤوليات

يبقى `mpilot_preflight_swd.py` مسؤولاً عن flash، exact read-back، processor
identity وقراءة evidence ثابتة. ينشأ:

- `py_glue/m13_py/server/mpilot_assemble_swd.py`
- `py_glue/m13_py/server/hardware_live_sessions.py`

الأول provider مادي لـmPilot، والثاني lifecycle/API عام.

### 8.2 تأهيل SWD قبل الاعتماد

لا يُفترض أن تشغيل `st-flash` المتكرر real-time أو non-intrusive. أول gate
في هذا المسار يقيس على اللوحة:

- هل memory read يوقف core؟
- مدة الوقف p50/p95/p99.
- أثره على sample sequence والheartbeat وIWDG.
- أقصى معدل عرض لا يغير سلوك target.

ينفذ backend transport persistent أو bounded read/resume صريحاً. الهدف:

- target publication لا يقل عن 20 Hz للملخصات الداخلية.
- UI refresh هدفه 5 Hz وحده الأدنى المقبول 2 Hz.
- لا يتجاوز debug-induced pause الميزانية المقاسة والمعلنة.

إذا لم يحقق SWD ذلك، تفشل مرحلة live بصراحة. لا يُستبدل بمصادر mock، ولا
يُطلب Ethernet اعتباطياً. يُفتح transport board-specific آخر فقط بدليل pin
ومنفذ فعليين.

### 8.3 API

تضاف endpoints تحت router الحالي:

```text
POST   /api/hardware/configurations/{id}/assemble/live-sessions
GET    /api/hardware/configurations/{id}/assemble/live-sessions/{session_id}
GET    /api/hardware/configurations/{id}/assemble/live-sessions/{session_id}/events
DELETE /api/hardware/configurations/{id}/assemble/live-sessions/{session_id}
```

`events` هو SSE stream bounded. Start/stop يحتاج engineer ودليل build/flash
مطابقاً وIf-Match. العرض يحترم owner/role الحاليين.

يملك Start عقد `HardwareAssembleSafetyAcknowledgements` مستقلاً عن
`board_only_connected` الخاص بمرحلة Board Preflight، ويثبت لكل جلسة أن:

- تغيير الأسلاك تم والطاقة مفصولة.
- تغذية اللوحة والجهاز الخارجي الحالي صحيحة القطبية ومحدودة التيار.
- rail/voltage/current limit تطابق التكوين المؤلف.
- actuator mechanical energy وactuator power معزولان.
- pyro/ignition power وsafe-and-arm path معزولان.
- اللوحة مثبتة على bench ولا يوجد مسار حركة أو إطلاق.

هذه attestations لا تُعد قياسات. target lease وغياب أوامر التشغيل هما حاجزا
الأمان التنفيذيان، وتُعاد التأكيدات عند كل Start لا مرة واحدة لكل تكوين.

start يعيد:

- session id/state.
- board UID/processor identity.
- config/version/hashes/build/artifact.
- boot nonce وأول target sequence.
- transport/provider/rate/last-seen.

يسمح بجلسة تشخيصية حتى لو board verdict failed، لكن `eligible_to_assemble`
يبقى false. لا يسمح بأكثر من lease واحدة لنفس UID، والتعارض HTTP 409 واضح.

### 8.4 freshness والفشل

- sequence يجب أن يتزايد ضمن boot nonce واحد.
- reboot يغير boot nonce ويغلق session؛ لا تلصق السلسلتان.
- stale بعد ثلاثة publication intervals أو حد provider، أيهما أكبر.
- config/build/probe hash mismatch يغلق الجلسة fail-loud.
- SSE disconnect يوقف lease بعد grace bounded.
- إغلاق tab أو config change ينفذ stop best-effort؛ target lease timeout هو
  حارس الأمان الحقيقي.
- لا توجد retries غير محدودة ولا fallback إلى generic bridge mock.

live observations ephemeral وليست approval evidence. زر capture منفصل يمكنه
حفظ snapshot immutable من نفس الهوية، لكن لا يرقّي physical validation level
ولا يصبح Bench evidence.

---

## 9. تجربة المستخدم المستهدفة

### 9.1 Board Preflight

تعرض الصفحة:

- build identity وProbePlan hash.
- `Required onboard checks` مع النتيجة.
- `Configured external devices — deferred to Assemble` مع السبب.
- safety acknowledgements بصياغة تؤكد الحالة الفيزيائية، لا حذفها من
  التكوين:
  - اللوحة وحدها مُغذاة الآن.
  - actuator power مفصول.
  - pyro/ignition power مفصول.
  - supply صحيحة القطبية ومحدودة التيار.
  - ST-Link/SWD مثبت.
- flash/read-back وboard verdict.

لا يظهر `hardware preflight unavailable` لمجرد وجود external assignment.

### 9.2 Assemble

ينشأ مكوّن مستقل لتجنب تضخم view الحالي:

- `web/src/components/hardware/HardwareAssembleLivePanel.vue`

وتعدل:

- `web/src/views/stage6/HardwareConfiguratorView.vue`
- `web/src/stores/useHardwareStore.ts`
- `web/src/api/hardwareConfigurations.ts`
- `web/src/types/hardwareConfiguration.ts`
- `web/src/i18n/messages.ts`

الشاشة تعرض:

1. board heartbeat وUID وartifact/hash/freshness.
2. بطاقات الحساسات الداخلية مع value/unit/target timestamp/server receive
   timestamp/rate/health.
3. charts ذات ring buffers bounded، لا DOM history غير محدود.
4. كل external selected مع requirement/endpoint/power وobservation.
5. سبب قريب من الجهاز مع remediation عند mismatch/fault.
6. topology overlay يلون data/power/control دون تحويل الرسم إلى مصدر حقيقة.

### 9.3 دلالة الحالات في الواجهة

- `configured_not_observed`: لا دليل حتى الآن؛ لا تعني disconnected قطعاً.
- `observed_unrecognized`: نشاط حقيقي لكن الهوية/frames لا تطابق.
- `connected_recognized`: identity مطابقة، بلا ادعاء streaming.
- `connected_streaming`: بيانات صحيحة ومتجددة ضمن freshness.
- `recognized_faulted`: هوية صحيحة وبيانات/توقيت/CRC فاشلة.
- `connection_not_observable`: البروتوكول لا يثبت الطرف الخارجي.
- `active_test_prohibited`: وجود مسار لا يمنح سلطة تشغيله.
- `discovered_unassigned`: اكتشاف آمن فقط، بلا auto-add أو auto-bind.

كل الرسائل موجودة بالعربية والإنجليزية وتبقى IDs والوحدات canonical عند
RTL. لا يستعمل اللون وحده للدلالة.

---

## 10. تعديل validation دون إضعافه

يُحذف الشرط الحالي الذي يطلب:

```text
actual assignment endpoints == eight fixed preflight endpoints
```

ويستبدل بالآتي:

1. كل fixed onboard capability المطلوبة موجودة في ProbePlan مرة واحدة.
2. كل external assignment مختارة تطابق endpoint/driver/protocol/electrical
   facts وتملك runtime authority حقيقية.
3. كل entry لها provider handler أو تصنيف صريح
   `connection_not_observable/active_test_prohibited`.
4. pending BSP driver لا يتحول إلى active handler.
5. bus ownership/peer/address/node/bandwidth/voltage conflicts تظل errors.
6. تجاوز board provider resource limits error قبل materialization.
7. power facts تُفحص دائماً من أجل سلامة التكوين؛ Board Preflight لا يطلب
   تغذية rails الخارجية.

تُزال التعليقات والرسائل التي تقول إن الخارجيات «تنتمي إلى flight config»؛
الصحيح أنها تنتمي إلى full config وتؤجل حسب المرحلة.

---

## 11. التتبع والمتطلبات

لا يعاد تعريف `SR-HW-MPILOT-PREFLIGHT-001` التاريخي وكأنه أثبت أكثر مما
أثبت. تضاف متطلبات جديدة في `docs/system/SRS.yaml`:

### SR-HW-PROBE-PLAN-001 — DAL B

يشتق النظام ProbePlan deterministic من التكوين والكتالوج وprovider، ويربط
hash بالبناء والتقرير والدليل، ويفشل عند drift أو handler غير موجود.

### SR-HW-PREFLIGHT-STAGED-001 — DAL B

يبني Board Preflight من full config، يطلب core/onboard فقط، ويحافظ على
external selected كـdeferred دون حذفها أو ادعاء نجاحها.

### SR-HW-ASSEMBLE-LIVE-001 — DAL B

يعرض Assemble observations مادية fresh ومطابقة للartifact/board/plan، مع
تحديد source/unit/timestamp/fault وعدم استعمال mock كدليل.

### SR-HW-ASSEMBLE-SAFETY-001 — DAL B

لا يستطيع preflight/assemble dispatcher إصدار actuator/pyro/ignition
commands، ويعود إلى الحالة الآمنة عند timeout/replay/mismatch.

ثم تعاد توليد traceability/DO-178C mappings بالآليات الموجودة وتفشل البوابة
إذا كان أي SR بلا component أو اختبار.

---

## 12. خطة التنفيذ المرحلية

### P0 — تثبيت baseline والعقود

**التغييرات**

- تجميد fixtures لـreport v2/evidence v1/build binding القديم.
- إضافة SRs الأربعة ومصفوفة traceability.
- جرد كل mPilot probe وقدرته ومصدره وسلامته، بما فيه LAN8742/PX4IO/IWDG.
- تثبيت ميزانيات SRAM/report/rates من linker/map ودليل target.

**بوابة الخروج**

- legacy evidence يعاد تحميله byte-for-byte ولا يبدأ live.
- لا capability بلا source path وhandler/safety classification.
- لا ادعاء نجاح جديد في تقرير validation.

### P1 — board provider وProbePlan SSOT

**التغييرات**

- تمديد board schema/catalog.
- إنشاء `hardware_probe_plan.py` والعقود/enums/hash.
- تحويل GET `/probe-plan` إلى العقد الجديد.
- استبدال exact-set validation بالتحقق المرحلي.

**بوابة الخروج**

- internal-only وfull external configs ينتجان خطتين صحيحتين وحتميتين.
- تغيير driver/protocol/endpoint/policy يغير hash.
- إعادة ترتيب JSON لا يغير hash.
- pending/unsafe/conflicting devices تفشل أو تصنف بصراحة.

### P2 — materialization وبناء ARM

**التغييرات**

- توليد C++ ProbePlan وجميع digests.
- BuildBindingV2/signed sidecar/migration.
- CMake يربط فقط handlers المطلوبة بالإضافة إلى core probes.
- map/resource gates.

**بوابة الخروج**

- ARM build حقيقي لتكوين داخلي وآخر يحوي GPS+radio+servo.
- artifactين متكررين من نفس المدخلات متطابقان.
- symbol/call-graph أو disassembly gate يثبت وجود handlers المختارة وعدم
  وجود مسار استدعاء من monitor dispatcher إلى prohibited actuation entry
  points، حتى لو بقي رمز driver غير مستهلك داخل مكتبة مرتبطة.

### P3 — mPilot report/control ABI v3

**التغييرات**

- bounded indexed report، double-buffer/seqlock وcontrol mailbox.
- continuous board monitor.
- dispatch لكل core/onboard وsafe external monitor.
- فصل PX4IO read-only identity عن actuator init.

**بوابة الخروج**

- host C++ tests تغطي كل state/fault/schema/CRC/torn write/replay.
- missing external لا يفشل board verdict.
- failed onboard يفشل verdict لكن heartbeat/report يستمران.
- actuator/pyro outputs تبقى disabled في كل test path.

### P4 — SWD decoder وlive session service

**التغييرات**

- decoder v3 مع legacy v2.
- تأهيل debug polling على اللوحة.
- session lease/API/SSE/freshness/OCC/auth.
- exact flash/UID/boot/hash checks عند start، وإعادة فحص bounded عند reboot.

**بوابة الخروج**

- unit/integration tests لكل mismatch/reboot/stale/transport failure.
- session واحدة لكل UID وتحرير lease حتمي.
- قياس فعلي يثبت refresh الأدنى وأثر halt ضمن budget؛ وإلا تبقى المرحلة
  blocked بلا fallback وهمي.

### P5 — UI Board Preflight وAssemble الحي

**التغييرات**

- مجموعتا required/deferred في Preflight.
- live panel/store/API/types/i18n.
- charts bounded وحالات دقيقة وRTL/accessibility.
- stale/build/config changes توقف العرض وتطلب الإجراء الصحيح.

**بوابة الخروج**

- اختبارات lifecycle، كل الحالات، disconnect/reconnect، no-auto-bind.
- visual/keyboard/390px/RTL checks.
- Assemble لا يحتوي controls لتغيير assignment ولا أوامر حركة.

### P6 — القبول المادي على mPilot

**الترتيب**

1. تكوين full يحوي الداخل + GPS + RFD900x + actuator مختار.
2. بناء مرتين وتثبيت hashes/map.
3. توصيل اللوحة وحدها وST-Link وتغذية محدودة، مع actuator/pyro power مفصولين.
4. flash + read-back.
5. إثبات Board PASS للـrequired onboard وظهور الخارجيات `pending_external`.
6. دخول Assemble وإثبات heartbeat وقراءات الداخل الحية.
7. توصيل جهاز خارجي آمن واحد في المرة — GPS أولاً، ثم radio أو seeker —
   مع تسجيل transition من not observed إلى recognized/streaming.
8. اختبار جهاز خاطئ/frames فاسدة fixture أو جهاز bench آمن لإثبات
   `observed_unrecognized` من دون auto-bind.
9. إبقاء servo power وpyro/ignition مفصولين؛ فحص feedback/identity فقط إذا
   كان متاحاً بلا حركة.
10. حفظ تقرير جديد به UID/hashes/toolchain/map/rates/fault injection.

**بوابة الخروج**

- كل acceptance scenarios في وثيقة النقاش §12، عدا Bench الوظيفي، لها دليل.
- لا ترقية تلقائية إلى `hil_bench_tested`؛ يحدد Rule #95 المستوى وفق طبيعة
  الدليل الفعلية.
- يعاد تحديث `REFERENCE_FEATURE_AUDIT.md` بصيغة measured/pending الدقيقة.

### P7 — تعميم provider contract

بعد نجاح mPilot فقط:

- استخراج board-neutral interfaces والfixtures.
- إضافة capability declaration فارغة وصادقة لـPixhawk/MicoAir.
- فتح خطة/تنفيذ provider لكل لوحة مع عتادها الفعلي.

لا يحجب P7 إغلاق mPilot، ولا تُعرض اللوحتان live قبل دليلهما.

---

## 13. مصفوفة الاختبارات

| الطبقة | اختبارات النجاح | الاختبارات السلبية الإلزامية |
|---|---|---|
| ProbePlan Python | hash/order/full config/provider mapping | unknown handler، duplicate key، >limit، pending driver، policy drift |
| Catalog/schema | additive manifest valid، exact source extraction | free-form capability، external mislabeled onboard، unsourced safety |
| Materializer | exact generated table/hash، reproducible bytes | modified generated source، stale plan، unsupported schema |
| C++ runtime | all required ready، external deferred/live | onboard missing، external missing، wrong identity، timeout، bus conflict |
| Report ABI | CRC/generation/index/sample scales | torn read، odd generation، overflow، invalid enum، stale sequence |
| Control ABI | enter/stop valid، lease expiry | replay، wrong boot/hash، unknown command، corrupt CRC |
| SWD | UID/flash/report exact، sequence advances | wrong board، wrong flash، reset، tool timeout، halt budget failure |
| Backend API | auth/OCC/session/SSE/freshness | multi-session UID، config mutation، disconnect، stale build، mock producer |
| UI | live cards/charts/status/RTL | stale data displayed as live، connected without evidence، auto-bind |
| Physical | board-only pass + external pending + safe device recognition | selected wrong device، device removed mid-stream، target reboot |

اختبارات mPilot الحالية التي تُوسّع ولا تُستبدل:

- `embedded/boards/mpilot-h753/tests/test_mpilot_hardware_preflight.cpp`
- `embedded/boards/mpilot-h753/tests/test_mpilot_sensor_buses_wire.cpp`
- `embedded/boards/mpilot-h753/tests/test_peripheral_bringup.cpp`
- `embedded/boards/mpilot-h753/tests/test_px4io_pwm_out.cpp`
- `py_glue/tests/test_mpilot_preflight_swd.py`
- `py_glue/tests/test_hardware_materializer.py`
- `py_glue/tests/test_hw_build_real.py`
- `py_glue/tests/test_mpilot_hardware_catalog_integration.py`
- `web/src/api/__tests__/hardwareConfigurations.spec.ts`
- `web/src/stores/__tests__/useHardwareStore.configurationV2.spec.ts`
- `web/src/views/stage6/__tests__/HardwareConfiguratorView.mpilotBoard.spec.ts`

ملفات اختبار جديدة متوقعة:

- `py_glue/tests/test_hardware_probe_plan.py`
- `py_glue/tests/test_hardware_live_sessions.py`
- `py_glue/tests/test_mpilot_assemble_swd.py`
- `embedded/boards/mpilot-h753/tests/test_mpilot_preflight_mailbox_v3.cpp`
- `web/src/components/hardware/__tests__/HardwareAssembleLivePanel.spec.ts`

---

## 14. بوابات القبول والأوامر

تُشغّل البوابات تدريجياً ثم sweep كامل قبل الإغلاق:

```bash
python3 tools/board_manifest_validator.py --all -v
python3 -m pytest -q \
  py_glue/tests/test_hardware_probe_plan.py \
  py_glue/tests/test_hardware_materializer.py \
  py_glue/tests/test_mpilot_preflight_swd.py \
  py_glue/tests/test_hardware_live_sessions.py \
  py_glue/tests/test_mpilot_assemble_swd.py \
  py_glue/tests/test_hw_build_real.py

npm --prefix web exec vitest run -- \
  src/api/__tests__/hardwareConfigurations.spec.ts \
  src/stores/__tests__/useHardwareStore.configurationV2.spec.ts \
  src/views/stage6/__tests__/HardwareConfiguratorView.mpilotBoard.spec.ts \
  src/components/hardware/__tests__/HardwareAssembleLivePanel.spec.ts

python3 tools/req_scanner.py --check docs/system/SRS.yaml
python3 tools/check_session_record_location.py --check
```

وتشغّل board CTest targets عبر build harness القائم:

- `test_mpilot_h753_clock`
- `test_mpilot_peripheral_bringup`
- `test_mpilot_hardware_preflight`
- `test_mpilot_board_init`
- `test_mpilot_sensor_buses_wire`
- `test_mpilot_px4io_pwm_out`

لا تُعد skip toolchain نجاحاً في P2/P6. ولا يُعد mock bridge أو host fixture
دليلاً مادياً.

---

## 15. failure modes والحراس

| الفشل | الحارس |
|---|---|
| حذف الخارجيات حتى يمر preflight | full `configuration_hash` + plan entries + regression test |
| قبول تقرير artifact آخر | three-hash + UID + boot nonce exact match |
| ادعاء external connected من driver presence | observability/evidence state machine |
| تحريك servo أثناء discovery | passive-only dispatcher + forbidden-call/link tests + power isolation |
| إطلاق ignition/pyro | no command in ABI + active_test_prohibited + compile/link gates |
| target report ممزق أثناء القراءة | generation/CRC/completion contract |
| خلط بيانات قبل/بعد reboot | boot nonce + monotonic sequence + session termination |
| SWD polling يفسد timing | physical halt-budget qualification؛ fail-closed |
| لوحة غير mPilot تعرض بيانات live مزيفة | provider availability، لا generic mock fallback |
| إعادة تفسير evidence قديمة | versioned union + legacy label + rebuild requirement |
| جهاز غير مختار يرتبط آلياً | discovered_unassigned فقط، Configure action منفصل |
| plain battery يطلب endpoint بيانات | فصل power graph عن telemetry probes |
| PX4IO probe يسلح outputs | read-only identity method منفصل عن `init()` |

---

## 16. ترتيب الاعتماد

```text
P0 baseline
  → P1 ProbePlan/provider
  → P2 materialization/build identities
  → P3 target ABI/runtime
  → P4 SWD live service
  → P5 UI
  → P6 physical mPilot acceptance
  → P7 per-board providers
  → نقاش Bench مستقل
```

P3 وP4 يمكن تطوير اختباراتهما بالتوازي بعد تثبيت عقد P1/P2، لكن لا يُدمج
أي منهما نهائياً قبل fixtures parity بين C++ وPython. P5 يبدأ بعقود fixtures
بعد P1، وربطه بمصدر حي ينتظر P4.

---

## 17. تعريف Done

لا تغلق الخطة إلا إذا تحققت جميع النقاط:

- [ ] full external configuration ينجح validate بلا حذف صحيحته.
- [ ] ProbePlan واحد deterministic يصل إلى Python/C++/TS بلا اشتقاق موازٍ.
- [ ] build/report/evidence تحمل الهويات الثلاث وتفشل عند أي mismatch.
- [ ] legacy evidence محفوظة ولا تُرقّى صامتاً.
- [ ] mPilot report/control ABI bounded ومختبر ضد torn/replay/overflow.
- [ ] Board Preflight ينجح والـexternal selected غير موصول يظهر deferred.
- [ ] Assemble يعرض board heartbeat وقراءات الداخل من اللوحة الفعلية.
- [ ] جهاز خارجي آمن يمر observed → recognized → streaming مادياً.
- [ ] observed-unrecognized وstale/reboot تظهر بصوت واضح.
- [ ] لا actuator/pyro/ignition command reachable في artifact.
- [ ] SWD live polling مقاس ولا يخرق budget المعلن.
- [ ] ARM build حقيقي وحتمي وresource maps ضمن الحدود.
- [ ] backend/C++/web/manifest/traceability gates خضراء.
- [ ] تقرير validation مادي جديد محفوظ مع UID/hashes/toolchain والحدود.
- [ ] `PENDING_PLAN.md` و`REFERENCE_FEATURE_AUDIT.md` يعكسان measured truth.

---

## 18. ما يبقى بعد الخطة

بعد نجاح P6 فقط، تُنشأ وثيقة نقاش جديدة لـBench تحدد:

- توصيل وترتيب تغذية الأجهزة الخارجية.
- اختبارات servo neutral/motion/feedback وmechanical limits.
- CAN/UART timing والتحميل.
- اختبارات power/load/current.
- L431 presence/continuity وسياسة ignition المستقلة.
- معايير HIL وphysical validation promotion.

هذه البنود ليست ثغرة منسية؛ هي خارج النطاق قصداً حتى لا يتحول برنامج
المراقبة الآمن إلى منصة تشغيل قبل اعتماد سلامتها.

---

## 19. سجل التقدم

| المرحلة | الحالة | الدليل المطلوب للإغلاق |
|---|---|---|
| P0 | pending | baseline fixtures + SR/traceability + capability audit |
| P1 | pending | deterministic ProbePlan and validation tests |
| P2 | pending | reproducible real ARM builds + identity chain |
| P3 | pending | report/control ABI tests + no-actuation proof |
| P4 | pending | API/session tests + measured SWD polling |
| P5 | pending | focused UI tests + live visual inspection |
| P6 | pending | physical mPilot report with exact provenance |
| P7 | pending | explicit per-board provider status |

الحالة الحالية `PLAN-READY` وليست بدء تنفيذ أو نجاحاً برمجياً أو مادياً.
