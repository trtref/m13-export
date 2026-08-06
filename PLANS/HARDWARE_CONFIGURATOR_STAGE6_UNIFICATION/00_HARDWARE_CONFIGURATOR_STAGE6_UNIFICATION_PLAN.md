# خطة توحيد Hardware Configurator ومرحلة Hardware 6

> **المعرّف**: `J-HW-CONFIG-UNIFY`  
> **التاريخ**: 2026-07-21  
> **الحالة**: IMPLEMENTED (software/host + ARM hardware-preflight) — الاعتماد الفيزيائي محجوب صراحةً
> **الهدف الحاكم**: إلغاء ازدواجية `/hardware-configurator` و`/stage/hardware/*` وبناء **Hardware Configurator Workspace واحد داخل Stage 6** يكون سطح التأليف، والتمثيل البصري، والتحقق، ومصدر الـfirmware artifact.  
> **سقف الدليل الحالي**: host/SIL + بناء ARM حقيقي لصورة `hardware_preflight`؛ لا HIL ولا قراءة silicon حقيقية.
> **القواعد الحاكمة**: #1، #2، #5، #9، #13، #14، #15، #16، #20، #23، #31، #36، #47، #55، #73، #75، #80، #87، #88، #89، #94، #96، #99، #101، #103، #106، #113.

---

## 0. سجل التنفيذ الفعلي — 2026-07-21

نُفّذت الشريحة البرمجية كاملةً بقطع صلب للمسارات المتقاعدة، لكن لا يجوز
تحويل غياب العتاد إلى نجاح ورقي. لذلك الحالة النهائية مقسومة صراحةً:

| المرحلة | الحالة المثبتة | سقف الدليل / المتبقي |
|---|---|---|
| P0 Baseline | مكتملة | جرد IDs والأسطح والمستهلكين ومستويات الدليل محفوظ في `docs/audits/2026-07-21-hardware-configurator-stage6-unification-baseline.md` مع migration fixture آلي. |
| P1 Catalog SSOT | مكتملة برمجياً | `HardwareCatalogV2` واحد، IDs canonical، integrity/semantic gates. اللوحات الثلاث ظاهرة لكن `disabled` لأن حقائق flight-feasibility المصدرية غير كاملة؛ لم تُرفع جاهزية وهمية. |
| P2 Configuration service | مكتملة | خدمة durable V2، ETag/If-Match، revisions/archive، rebind، upstream drift، invalidation، cross-tab، schema/codegen parity. |
| P3 Unified workspace | مكتملة | `/stage/hardware/configurator` هو سطح التأليف الوحيد؛ لا auto-create عند deep link. |
| P4 Component completeness | مكتملة ضمن صدق الكتالوج | كل الفئات والصفوف لها حالة UI؛ غير القابل للاستخدام يظهر `unavailable` مع السبب. Actuator sizing يستهلك حقائق V2 الصريحة فقط أو يعرض unavailable بلا defaults. |
| P5 Bus/protocol authoring | مكتملة كعقد وبرمجيات | tuple endpoint/transport/bus/address/protocol/driver ذري، مع collision/profile/runtime validation. إثبات اختيار تشغيلي على لوحة حقيقية ينتظر إكمال حقائق الكتالوج. |
| P6 Topology projection | مكتملة على host | canvas/netlist/assembly/probe plan إسقاط واحد deterministic وبـfingerprint/channel set واحدة. |
| P7 Validation/authority | مكتملة برمجياً | server هو صاحب verdict؛ errors غير قابلة للـwaiver، approval exact-identity، OCC/role/two-person checks. |
| P8 Firmware influence | مكتملة حتى ARM preflight؛ flight proof جزئي | materializer يولّد manifest/header/source/CMake، وBSP runtime يستهلك driver+endpoint tuple. Stage 6 يبني ويوقّع **`hardware_preflight` فقط**؛ Burn يبني لاحقاً `mission_firmware` من mission source slate. لا يوجد board/config صالح لإثبات non-default flight hot-path على العتاد. |
| P9 Real HAL evidence | حارس المصدر مكتمل؛ القياس الفيزيائي محجوب | bridge liveness لا يرقّي RNG/static إلى hardware؛ كل live capability حالياً fail-closed/synthetic. يلزم HAL target + board + bench فعلي. |
| P10 Sign/artifact chain | مكتملة برمجياً | config/catalog/evidence/materialization/build identities وتوقيع Ed25519 وStage-8 exact pin، ويتضمن العقد `build_artifact_role=hardware_preflight`. التوقيع التشغيلي يبقى مغلقاً بلا evidence حقيقية. |
| P11 Hard cutover | مكتملة | أزيلت routes/pages/store/localStorage/clients المتقاعدة من الإنتاج، وبوابة ذات fixtures تمنع إعادتها. |
| P12 HIL vertical slice | **محجوبة مادياً** | لا board/bench/read-back في هذه الجلسة؛ لا يُقبل host أو ملف ARM بديلاً عن Rung 3. |

نُفّذت P11 قبل الإغلاق الفيزيائي لـP9/P12 عمداً كقطع fail-closed: إبقاء الأسطح
القديمة كان سيحافظ على authority/evidence كاذبة، بينما النظام الموحد يعرض عدم
التوفر ويمنع sign/flash. هذا انحراف آمن ومعلن عن ترتيب الاعتماد الأصلي، لا
ادعاء بأن HIL نجحت.

### 0.1 سجل التحقق عند الإغلاق البرمجي

- بناء ARM مستقل عبر `tools/firmware_build.py --target stm32-h743vi` نجح
  باستخدام `arm-none-eabi-gcc 10.3.1`: الدور `hardware_preflight`، حجم الـbin
  `300 bytes`، ووسم ELF هو `JIHAD-HW-PREFLIGHT-NO-FLIGHT-CORE`. لا يحمل هذا
  البناء mission source slate ولا يُقدَّم كـflight firmware.
- اختبارات backend/materialization/build/pin/calibration الموسعة: **171/171
  PASS**. اختبارات واجهة التوحيد المركزة: **103/103 PASS**. اختبارات أدوات
  التمثيل/codegen/migration/catalog/protocol: **40/40 PASS**، واختبارات بوابة
  منع رجوع legacy: **28/28 PASS**.
- البوابات الآلية: unification `0 violations`، codegen current، mock debt
  clean، catalog truth `26 components / 3 boards / 18 drivers`، protocol truth
  PASS، approximation contract `51 entries` PASS، representation fidelity
  `6 entries / 0 issues`.
- الفحص البصري الحي النهائي PASS بالإنجليزية والعربية وعند عرض `390px` ومن
  لوحة المفاتيح. اختُبر مسار `autopilot_bandwidth_hz` من CatalogV2 إلى حقل
  WASM `control_bandwidth_hz` الحقيقي، مع verdict/headroom صحيحين وإفصاح
  `hardware_preflight` ملاصق.
- `HardwareConfigurationV2` ورفاق TypeScript متزامنون، وملفا traceability
  وDO-178C أُعيدا توليدهما؛ فحص freshness لـDO-178C PASS.

### 0.2 حدود الإغلاق غير المخفية

- بوابة Algorithm Reach العامة ما تزال حمراء بسبب **9** ملفات `gnc_fused`
  متزامنة خارج هذه الخطة؛ سجل actuator sizing نفسه مسجّل ومغطى.
- فحص `vue-tsc` العام ما يزال محجوباً بأخطاء متزامنة خارج ملفات Stage 6
  (GNC/Cesium/اختبارات Design Studio وغيرها). بعد إصلاح خطأي narrowing داخل
  `actuatorSizing.ts` لا يبقى diagnostic من ملفات هذه الخطة، والاختبارات
  المركزة والفحص الحي خضراء.
- P9/P12 لا تُغلقان إلا بوجود board/bench/HAL فعلي وقراءة رجعية من silicon؛
  الملف الثنائي ARM أو المحاكاة لا يحققان ذلك.

---

## 1. القرار التنفيذي غير القابل للتفاوض

لا يُنفّذ الدمج كأحد الحلول التالية:

- زر ينقل إلى صفحة مستقلة.
- `iframe` داخل Stage 6.
- نسخ مكوّنات Hardware Configurator إلى Page 6.0 مع بقاء store وcatalog منفصلين.
- الاحتفاظ بتكوين protocols داخل Configurator وتكوين wiring آخر داخل Page 6.2.
- رسم مخطط جميل لا يغيّر payload أو firmware.

الحل المقبول هو:

1. **Route رسمي واحد** داخل Stage 6.
2. **Workspace بصري واحد اسمه Hardware Configurator**.
3. **HardwareConfiguration artifact واحد** مربوط بهوية Vehicle/Mission/GNC.
4. **Catalog runtime واحد** بمعرّفات canonical.
5. **Store وخدمة Backend واحدان** مع persistence وOCC.
6. نفس التكوين يولّد المخطط، والتحقق، والـfirmware manifest.
7. نتائج الـbench تُعرض كطبقة evidence فوق المخطط نفسه، ولا تنشئ حقيقة موازية.

يمكن للـWorkspace أن يحتوي تبويبات أو modes لتقليل الازدحام، لكنه يبقى الصفحة والمكوّن والحالة والـartifact نفسها.

---

## 2. الفجوة المثبتة التي تغلقها الخطة

> **تحقق مُجرى (2026-07-21)**: قُورنت صفوف الجدول بالكود الفعلي. الصفوف الأولى مؤكَّدة؛ صفوف Build/evidence/sign أُعيدت صياغتها لتطابق الحقيقة (mission GNC/DAL يصلان البناء فعلاً؛ خطر الـevidence محصور في probe‑ين؛ يوجد server validator فلا bypass — بل خطر drift).

| الفجوة الحالية | الأثر | الإغلاق المطلوب |
|---|---|---|
| `/hardware-configurator` route مستقل بلا `stageId` | خارج حارس واعتماد pipeline | نقله إلى Stage 6 وربطه بهوية workspace فعالة |
| `useHwConfiguratorStore` منفصل عن HardwareDraft | فقد protocols/mission/DAL/build عند الانتقال | Store canonical durable واحد |
| `/api/hw/*` و`/api/components/*` يقدمان نموذجين | IDs وحقول وتوافقات متباعدة | Runtime catalog موحّد + codegen/migration |
| aliases يدوية بين الكتالوجين | مكوّنات تُهمل صامتاً | canonical IDs وبوابة تمنع orphan catalog rows |
| protocols في Configurator global toggles | لا endpoint أو driver أو firmware consumer | assignment لكل endpoint مع influence test |
| Stage 6.2 يشتق wiring مستقلاً | authored config ≠ verified topology | topology واحدة مشتقة من HardwareConfiguration |
| Seeker/Battery/Actuator/Pyro وغيرها غير مكتملة | configurator لا يمثل المركبة الفعلية | تغطية كل catalog category مع applicability reason |
| Build لا يستهلك authored hardware config (sensors/bus/endpoint/protocol/driver) — يمرر board target فقط (`-DJIHAD_BOARD` يربط driver set ثابت للّوحة) | mission GNC + DAL **يصلان** البناء فعلاً عبر `JIHAD_MISSION_SOURCES`/`JIHAD_INCLUDE_DEFS`؛ اختيارات الـConfigurator وحدها audit-only | materialization لـauthored hardware config **بإعادة استخدام** آلية mission-sources القائمة (Rule #23) + binary/runtime influence proof |
| bridge alive يحوّل RNG/static → `hardware` في `inventory`+`wiring` فقط (calibrate/actuator/power **مُصلَّحة** — تتجاوز bridge وتُرجع `synthetic`) | مسار استغلال حقيقي: `approvals.py` يشترط `source == "hardware"` للتوقيع | **تعميم** نمط calibrate/actuator/power على inventory+wiring + real HAL contract |
| sign validator مُكرَّر يدوياً (`_check_hardware_signable` = «Server mirror of `validateHardwareSignOff`») | drift محتمل بين نسختين يدويتين (Rule #23)؛ ليس bypass — الخادم يفحص فعلاً | validator SSOT مشترك + parity + adversarial tests |

---

## 3. تجربة المستخدم المستهدفة: Hardware Configurator هو التمثيل البصري

### 3.1 Route وموضع الصفحة

- المسار الرسمي: `/stage/hardware/configurator`.
- `/stage/hardware` يعيد التوجيه إليه.
- `/hardware-configurator` يصبح redirect إلى المسار الرسمي فقط إذا وجدت هوية pipeline صالحة؛ وإلا يفشل برسالة تطلب اختيار workspace بدلاً من إنشاء draft صامتة.
- المسارات القديمة (`components`, `inventory`, `wiring`, `calibration`, `actuator`, `power`, `comms`, `review`) لا تركّب صفحات تأليف مستقلة. أثناء الهجرة يمكنها فتح **mode** محدداً في المكوّن نفسه، ثم تُزال بعد استقرار الروابط.

### 3.2 Wireframe حاكم

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ Stage 6 · Hardware Configurator                                             │
│ Vehicle / Mission / GNC identity · config fingerprint · authored/measured  │
├───────────────┬───────────────────────────────────────┬──────────────────────┤
│ CATALOG       │ HARDWARE CONFIGURATOR CANVAS          │ INSPECTOR            │
│ Flight Ctrl   │  Power rail ─┐                        │ Selected node/edge   │
│ IMU/GNSS      │              ▼                        │ component + part     │
│ Baro/Mag      │  Board ─ Bus instance ─ Endpoint      │ bus + instance       │
│ Pitot/Seeker  │    │          │            │           │ address/CS/node ID   │
│ Battery/BMS   │    │          │            └ Sensor    │ protocol + driver    │
│ Radio/Storage │    │          └ Protocol stack         │ connector/pin source │
│ Actuators     │    └ Actuator/Pyro outputs             │ power/redundancy     │
│ Pyro/Drivers  │                                       │ applicability reason │
├───────────────┴───────────────────────────────────────┴──────────────────────┤
│ Configure │ Assemble │ Bench evidence │ Firmware │ Review                  │
├──────────────────────────────────────────────────────────────────────────────┤
│ Validation: errors/warnings · stale evidence · unassigned endpoints · Build │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 3.3 قواعد التمثيل البصري

1. الـcanvas هو **الإسقاط المباشر للتكوين المؤلَّف**، لا state بصرية ثانية.
2. اختيار node أو edge يفتح المحرر الحقيقي لذلك العنصر.
3. أي تغيير في bus/protocol/address/part ينعكس في الرسم وفي fingerprint في نفس المعاملة.
4. لا تُرسم وصلة أو pin أو connector غير موجود في catalog/BSP؛ تظهر `UNAUTHORED` أو `UNAVAILABLE` بدلاً من التخمين.
5. تبقى طبقات المصدر متجاورة مع القيمة: `AUTHORED`، `CATALOG`، `BSP-DERIVED`، `MEASURED`، `SYNTHETIC`.
6. الـbench mode لا يستبدل الرسم؛ يضيف measured status والوقت والمصدر لكل edge/node.
7. stale evidence يظهر فوق العنصر المتأثر ويغلق readiness فوراً.
8. كل وظيفة تعمل بالماوس ولوحة المفاتيح، وتبقى أرقام/IDs/units canonical في EN/AR.

---

## 4. نموذج الحقيقة المستهدف

### 4.1 فصل الدلالات التي كانت مختلطة

يجب عدم استعمال كلمة `protocol` لتغطية طبقات مختلفة:

| الطبقة | أمثلة | معناها |
|---|---|---|
| Electrical interface | 3.3V, 5V, differential pair, GPIO | حدود كهربائية |
| Transport / bus | SPI, I²C, UART, CAN, FDCAN, Ethernet, PWM, DShot | وسيلة النقل |
| Bus instance | SPI1, I2C2, UART4, CAN1 | peripheral فعلي على اللوحة |
| Endpoint/address | CS pin, I²C address, CAN node ID, UART port | هوية الطرف |
| Application protocol | MAVLink, Cyphal, CANopen | عقد الرسائل فوق النقل |
| Driver | BMI088 driver, UBX driver, servo backend | مستهلك runtime الفعلي |

لا يُسمح بتحديد application protocol من دون transport/endpoint/driver متوافقين.

### 4.2 HardwareConfigurationV2

العقد canonical يجب أن يكون schema-generated إلى Python وTypeScript وC++ manifest، ويحتوي على الأقل:

```yaml
schema_version: 2
configuration_id: uuid
version: integer
identity:
  vehicle_id: uuid
  vehicle_signed_hash: sha256
  mission_id: uuid-or-null
  mission_signed_hash: sha256-or-null
  gnc_config_id: uuid-or-null
  gnc_signed_hash: sha256-or-null
board:
  component_id: canonical-id
  board_profile: mcu|linux|accelerated
components:
  - instance_id: stable-instance-id
    catalog_id: canonical-id
    role: imu|gps|baro|mag|pitot|seeker|battery|bms|radio|actuator|pyro|...
    redundancy_group: string-or-null
assignments:
  - component_instance_id: stable-instance-id
    board_endpoint_id: canonical-endpoint-id
    transport: spi|i2c|uart|can|fdcan|ethernet|pwm|dshot|adc|gpio
    bus_instance: SPI1
    address_or_node: string-or-null
    application_protocol_id: canonical-id-or-null
    driver_id: canonical-id
    power_rail_id: canonical-id-or-null
    connector_id: catalog-value-or-null
    pin_aliases: [catalog-values]
power:
  battery_instance_id: stable-instance-id
  rails: []
  known_loads: []
applicability:
  vehicle_family: canonical-enum
  stabilization_mode: fin|tvc|rcs|spin
  target_profile: mcu|linux|accelerated
validation:
  catalog_snapshot_sha256: sha256
  topology_fingerprint: sha256
```

الـevidence والـbuild result لا يختلطان مع authored config؛ يحمل كل منهما `configuration_id + version + topology_fingerprint` حتى يصبح stale قابلاً للإثبات.

### 4.3 هوية الـpipeline

- يسمح بالتأليف المبكر وفق سياسة Stage 6، لكن لا يسمح بـsign/build/flash authority من دون السلسلة المطلوبة.
- الـmission class لا يعاد إدخاله يدوياً إذا كانت Mission موجودة؛ يُشتق منها مع provenance.
- target DAL لا يكون dropdown حرّاً إذا كان authority artifact يملكه؛ يعرض القيمة الموروثة ومصدرها.
- actuator/seeker requirements تُشتق من Vehicle/GNC applicability، مع السماح باختيار part مطابق لا بتغيير الفيزياء من Stage 6.

---

## 5. تغطية المكونات الإلزامية

كل row في الكتالوج canonical يجب أن يكون واحداً من:

1. ظاهر وقابل للاختيار.
2. ظاهر لكنه disabled مع سبب compatibility/applicability محدد.
3. design-only وموسوم بوضوح وغير قابل للإدخال في flight configuration.

اختفاء row بلا تسجيل ممنوع.

| الفئة | الحد الأدنى في الـConfigurator | المستهلك المطلوب |
|---|---|---|
| Flight computer | board/profile/MCU/flash/buses/endpoints | BSP + build target + boot manifest |
| IMU | part، bus، instance، CS/address، DRDY، redundancy | sensor driver + nav input |
| GNSS/GPS | UART/CAN transport، protocol، port | GNSS driver + navigation |
| Barometer | bus/address/DRDY | baro driver + calibration |
| Magnetometer | bus/address/placement | mag driver + calibration |
| Pitot | applicability، bus/ADC، calibration | air-data consumer أو unavailable صريح |
| Seeker | part/interface/protocol/power/gimbal relation | seeker driver + GNC contract |
| Battery/BMS | voltage/capacity/chemistry/rail/BMS transport | power analysis + BMS HAL |
| Power monitor | rail/address/current range | power evidence producer |
| Radio/telemetry | transport/application protocol | runtime radio driver، لا host bridge فقط |
| Storage | SD/FRAM interface | logger/storage driver |
| Fin actuator | channel/transport/power/feedback | allocator output + actuator HAL |
| TVC actuator | axes/channels/feedback/power | TVC allocator + gimbal HAL |
| RCS driver | valves/channels/power/protocol | RCS allocator + valve HAL |
| Pyro/igniter | channel/redundancy/continuity contract | pyro controller + arming authority |
| Propulsion interfaces | ignition/valve/controller endpoints حيث ينطبق | mission runtime/driver |

بوابة #113: تقرير آلي `catalog rows → UI state → payload field → runtime consumer`. أي row بلا مسار كامل يفشل CI أو يُوسم design-only/unavailable صراحةً.

---

## 6. المعمارية المستهدفة

```mermaid
flowchart LR
    BSP["Board BSP + pin map"] --> GEN["Canonical catalog generator"]
    PARTS["Component/part catalog"] --> GEN
    COMPAT["Compatibility + power + DAL rules"] --> GEN
    GEN --> CAT["HardwareCatalogV2 + sealed snapshot"]
    ID["Signed Vehicle / Mission / GNC identity"] --> CFG
    CAT --> CFG["HardwareConfigurationV2 service"]
    CFG <--> UI["Stage 6 · Hardware Configurator Workspace"]
    CFG --> TOPO["Deterministic topology projection"]
    TOPO --> UI
    CFG --> VALIDATE["Backend validation"]
    VALIDATE --> UI
    CFG --> MAT["Firmware materializer/codegen"]
    MAT --> BUILD["Board build + embedded manifest"]
    BUILD --> ART["Signed hardware/firmware artifact"]
    CFG --> HAL["HAL probe plan"]
    HAL --> EVID["Measured evidence bound to fingerprint"]
    EVID --> UI
    EVID --> SIGN["Hardware readiness/sign gate"]
    ART --> SIGN
```

### 6.1 ملكية البيانات

| الحقيقة | المالك الوحيد |
|---|---|
| component IDs/roles/ratings | HardwareCatalogV2 |
| board endpoints/pins | BSP-derived catalog section |
| operator assignments | HardwareConfigurationV2 |
| compatibility verdict | backend validator |
| graph nodes/edges | pure projection من config + catalog |
| physical measurements | HAL evidence producer |
| build inputs | materialized config snapshot |
| readiness/sign verdict | server validator المشترك |

---

## 7. مراحل التنفيذ

### Phase 0 — تثبيت baseline والعقود

**الهدف:** منع تنفيذ UI قبل حسم الحقيقة.

- جرد كل component IDs في `data/hw_catalog` و`data/components` وBSP.
- إنتاج conflict report للـIDs والحقول واللوحات غير القابلة للبناء.
- جرد كل Hardware Stage field وconsumer فعلي.
- **مسح مستهلكي الأسطح الثلاثة** (`/api/hw/*` و`/api/components/*` و`/api/hardware/*`) **كاملاً هنا** قبل تصميم canonical IDs — لا يجوز تثبيت namespace في P1 دون معرفة كل مستهلك (مثال: `calibration_coefficient_models` يربط `/api/hardware/calibrate` بمدقّق عمر المعايرة في dispatcher الـrun).
- تثبيت snapshots لسلوك المسارين الحاليين قبل cutover.
- تحديد المستوى الفيزيائي لكل capability: catalog/host/SIL/HIL/field.
- تثبيت أنّ `inventory`+`wiring` وحدهما يرثان `source="hardware"` من bridge liveness، وأنّ calibrate/actuator/power تتجاوزها أصلاً — كخط أساس لـPhase 9.

**القبول:** لا component row مجهول المصير؛ لا alias غير مسجل؛ لا مستهلك API غير مجرود؛ كل probe يذكر هل body يقرأ HAL فعلاً؛ baseline tests تكشف العيوب الحالية.

### Phase 1 — Canonical IDs وHardwareCatalogV2

**الهدف:** إنهاء الكتالوجين المتنافسين.

- اعتماد namespace canonical للـboards/components/protocols/drivers/endpoints.
- توليد runtime catalog من part data + BSP/pin map + compatibility/power/DAL.
- منع duplicate/unknown/free-form category IDs.
- إضافة `applicable_profiles` و`runtime_status` لكل driver/protocol.
- migration map من IDs القديمة، للاستخدام مرة واحدة فقط.
- API واحد يعيد catalog snapshot + hash + version.

**القبول:** كل board ظاهر قابل للـmaterialization أو disabled مسبقاً؛ لا aliases داخل Vue/store؛ integrity/semantic-reach gates خضراء.

### Phase 2 — HardwareConfigurationV2 durable service

**الهدف:** artifact تأليف واحد، لا Pinia-only state. (الوضع الحالي: `HardwareDraft` يعيش في localStorage فقط — يخالف Rule #1/#3 لـartifact بمستوى DAL≥B.)

- تصنيف الخدمة **DAL≥B** صراحةً (تغذّي firmware/flash) → تُفعَّل #12/#13/#20/#26.
- **إعادة استخدام** بنية persistence القائمة لـvehicle/mission/gnc drafts (Rule #23) — لا مخزن جديد ما لم يُبرَّر.
- JSON Schema canonical وتوليد TS/Python companions.
- CRUD durable مع owner/identity/version/ETag/If-Match.
- bind إلى Vehicle ومصادر Mission/GNC.
- canonical hash وtopology fingerprint.
- transactional PATCH؛ لا optimistic green state.
- invalidation للـvalidation/evidence/build عند تغير حقل مؤثر.
- **invalidation عند إعادة توقيع upstream** (Vehicle/Mission/GNC): تغيّر `*_signed_hash` يُسقط validation/evidence/build ويطلب rebind صريحاً (Rule #75 cross-stage pin) — لا يبقى config مثبَّتاً على hash قديم صامتاً.
- cross-tab update/conflict contract.

**القبول:** reload يعيد التكوين نفسه؛ لا overwrite صامتاً؛ تغيير endpoint يسقط evidence/build؛ إعادة توقيع المركبة الأعلى تُبطل الـconfig حتى rebind؛ schema parity كاملة.

### Phase 3 — Hardware Configurator Workspace داخل Stage 6

**الهدف:** Hardware Configurator نفسه يصبح التمثيل البصري الرسمي.

- workspace component واحد داخل `HardwareWizardLayout`.
- central canvas + catalog rail + inspector + validation rail.
- نقل board/sensors/protocol capabilities المفيدة من الصفحة المستقلة.
- إدخال Stage 6 selection وplacement/wiring inspectors في الـWorkspace.
- modes: Configure/Assemble/Bench/Firmware/Review.
- active Vehicle/Mission/GNC identity في header قرب fingerprint.
- منع auto-create عند deep-link بلا قرار مستخدم.

**القبول:** لا authoring component ثانٍ؛ legacy URL يصل إلى workspace/configuration ID نفسها؛ visual regression desktop/mobile/EN/AR؛ keyboard path كامل.

### Phase 4 — اكتمال المكونات وApplicability

**الهدف:** عرض كل ما يوجد فعلاً، بما فيه Seeker/Battery/Actuators.

- catalog browser لكل فئات §5.
- إظهار unavailable components مع السبب.
- applicability من family/stabilization mode/board profile.
- instances متعددة مع stable IDs وredundancy groups.
- فصل design model عن procured part.
- component detail يعرض source/version/validation level.

**القبول:** 100% من catalog rows لها UI state؛ seeker vehicle يرى seeker؛ fin/TVC/RCS/spin تعرض hardware surface الصحيحة؛ battery/BMS يصلان power topology.

### Phase 5 — Bus/Endpoint/Protocol authoring الحقيقي

**الهدف:** جعل bus والبروتوكول اختيارات مؤثرة، لا labels.

- اختيار transport + bus instance + endpoint لكل assignment.
- I²C address/CS/CAN node/UART port/PWM channel حسب النوع.
- application protocol وdriver منفصلان عن transport.
- compatibility options من backend.
- تغيير bus يمسح/يعيد تحقق الحقول التابعة atomically.
- كشف collisions، capacity، DRDY/GPIO، electrical level، bandwidth وpower.
- منع protocol بلا runtime driver مع سبب unavailable.

**القبول:** non-default assignment يعاد GET بلا فقد؛ adversarial conflicts تفشل loudly؛ كل protocol selectable له runtime/build consumer؛ protocol IDs لا تدخل inventory كمكونات.

### Phase 6 — Topology/Harness projection واحد

**الهدف:** الرسم هو config، والتحقق يقيس الرسم نفسه.

- pure deterministic projector من config+catalog.
- lanes للpower/data/control/pyro مع filters.
- inspector يعرض authored/expected/measured جنباً إلى جنب.
- connector/pin/terminal لا يظهر إلا من مصدر موجود.
- machine-readable netlist + human assembly sheet من topology نفسها.
- fingerprint يغطي instances/assignments/catalog source.

**القبول:** snapshot نفسها تعطي fingerprint نفسها؛ تغيير address/node يغير edge وfingerprint؛ export والرسم والprobe plan لها exact channel set متطابق؛ لا fabricated terminal.

### Phase 7 — Backend validation وقرار المشغّل

**الهدف:** توحيد كل gates خلف validator واحد. (يوجد اليوم مدقّق خادمي فعلاً — `_check_hardware_signable` «Server mirror of `validateHardwareSignOff`» — فالمشكلة **drift بين نسختين يدويتين** لا غياب فحص خادمي.)

- validator للتوافق، الطاقة، DAL، redundancy، profiles وcross-field invariants.
- **دمج النسختين (frontend + `_check_hardware_signable`) في SSOT واحد** مُولَّد/مشترك (Rule #23) بدل مرآتين تنجرفان.
- كل finding مرتبط بـnode/edge/field قابل للتركيز بصرياً.
- target DAL/mission constraints مشتقة من artifacts.
- server authority validator واحد؛ frontend يعرض النتيجة ولا يملك نسخة أخف.
- waiver يحتاج reason+actor+timestamp؛ errors غير قابلة للتجاوز.

**القبول:** frontend/server verdict parity (مِن مصدر واحد لا مرآتين)؛ null/missing/degraded/synthetic لا تمر؛ كل finding يقود إلى محرره في Hardware Configurator.

### Phase 8 — Firmware materialization وInput Influence

**الهدف:** إثبات أن الاختيارات تغيّر صورة الطيران أو تُرفض قبل Build. (الحقيقة الحالية: mission GNC/DAL **يُمَرَّران** عبر `JIHAD_MISSION_SOURCES`/`JIHAD_INCLUDE_DEFS`؛ الناقص هو **authored hardware config** — sensors/bus/endpoint/protocol/driver — الذي لا يصل CMake اليوم.)

- **إعادة استخدام** آلية mission-sources القائمة كنمط materialization (Rule #23) — لا اختراع مسار ثانٍ؛ توسيعها لتشمل driver/protocol/endpoint set المؤلَّف.
- materializer ينتج generated config/manifest من snapshot مثبتة.
- build يستهلك board profile وdriver/protocol set وendpoint map.
- driver initialization يقرأ manifest؛ لا generic MCU-only image.
- config/catalog/schema hashes داخل artifact metadata وbinary-readable manifest.
- build response يعيد compiler/MCU/ELF/map/config identities.
- atomic audit states: attempted/failed/succeeded.
- Burn/Flash يرفض artifact لا تطابق config الحالية.

**القبول:** A/B influence tests لتغيير protocol/driver/endpoint؛ كل board ظاهر ينجح profile test أو disabled؛ map/nm/manifest يثبت driver set؛ non-default config يصل flight init consumer.

### Phase 9 — Bench/HAL evidence الحقيقي

**الهدف:** اعتمادية Stage 6 بدون ختم بيانات مولدة كعتاد. (النطاق الحقيقي: `inventory`+`wiring` وحدهما يرثان `source="hardware"` من bridge liveness فوق body مولَّد بـRNG؛ calibrate/actuator/power **تطبّق النمط الصحيح أصلاً** بتجاوز الإشارة وإرجاع `synthetic` — فالعمل هنا **تعميم** لا بناء من الصفر.)

- probe plan مشتق من topology fingerprint.
- source من body المنتج، لا bridge liveness — **بتعميم** نمط `calibrate`/`actuator`/`power` القائم على `inventory`+`wiring`.
- inventory يقرأ device identity/health من HAL.
- wiring يقيس continuity/bus activity من readback.
- calibration يقرأ samples من silicon.
- actuator يرسل command ويقرأ feedback من القنوات المؤلفة.
- power يقرأ BMS/power monitor المختار.
- comms يختبر flight radio/transport المختار؛ host bridge diagnostic منفصل.
- synthetic واضح ولا يفتح sign/build/flash.

**القبول:** HIL tests على board محددة؛ bridge alive لا يغير source وحده؛ evidence تحمل config/version/fingerprint/producer؛ config edit يجعلها stale.

### Phase 10 — Review، Sign-off، وسلسلة الـartifact

**الهدف:** Review داخل الـConfigurator تمثل الحقيقة نفسها.

- review matrices من snapshot واحدة.
- لا `PROBED` بلا source.
- server-only sign authority بأسباب structured.
- Hardware artifact يثبت config/catalog/evidence/build hashes.
- Validate/Burn يرفضان missing/stale/mismatched artifact.
- export extension ومحتواه متطابقان.

**القبول:** direct API لا يتجاوز UI؛ synthetic/missing يفشل 4xx باسم البند؛ sign ثم edit يبطل authority؛ cert pack يعرض identity/hash نفسها.

### Phase 11 — Cutover وحذف الازدواجية

**الهدف:** منع عودة النظام إلى صفحتين.

- migration للـdrafts القديمة مع تقرير fields المفقودة؛ لا default صامت.
- legacy route redirect مؤقت ثم إزالة route/component/store القديمين.
- حذف aliases بعد migration.
- تقاعد APIs/كتالوج runtime المزدوج بعد consumer scan.
- gate يمنع hardware authoring store أو catalog endpoint موازياً مستقبلاً.

**القبول:** لا consumer إنتاجي للمتقاعد؛ orphan gates خضراء؛ fixtures لكل ID قديم؛ deep links لا تنشئ records.

### Phase 12 — Vertical slice والاعتماد

**الرحلة الإلزامية غير الافتراضية:**

1. فتح Vehicle/Mission/GNC بهويات موقعة.
2. دخول Stage 6 Hardware Configurator.
3. اختيار board غير افتراضية.
4. إضافة IMU + GNSS + Seeker + Battery/BMS + actuator مناسب.
5. اختيار bus instances وعنوان I²C وCAN node وapplication protocol غير افتراضية.
6. حل التعارضات من graph inspector.
7. HIL inventory/wiring/calibration/actuator/power/comms على topology نفسها.
8. مراجعة fingerprints ثم materialize/build/sign.
9. فحص manifest/map/binary ووصول الاختيارات إلى driver initialization.
10. تمرير artifact إلى Validate ثم Burn/Flash وقراءة config identity من board.

**القبول:** Completion الكامل يتطلب Rung 3 HIL على board مدعومة؛ host/SIL لا يكفيان، وfield/range validation يبقى مستوى منفصلاً.

---

## 8. استراتيجية الاختبار

| الطبقة | الاختبارات الإلزامية |
|---|---|
| Schema | codegen `--check`، TS/Python/C++ manifest parity، extra-forbid |
| Catalog | ID uniqueness، integrity hash، BSP endpoint parity، 100% semantic reach |
| Store/service | persistence، reload، OCC، cross-tab، invalidation |
| UI | كل category، disabled reasons، keyboard، EN/AR، 320–1440 px |
| Topology | deterministic projection، fingerprint، channel-set parity |
| Validation | adversarial inputs، collisions، power، DAL، applicability |
| Firmware | A/B influence، map/nm/manifest، board profile matrix |
| Evidence | source truth، stale binding، missing/degraded/synthetic refusal |
| Approval | frontend/server corpus parity، direct API adversarial cases |
| E2E | non-default click→firmware bytes→board read-back |

كل CI gate جديد يحتاج fixture يثبت أنه يفشل عند إدخال gap المقصودة، لا happy-path فقط.

---

## 9. ترتيب التنفيذ والاعتماديات

```mermaid
flowchart TD
    P0["P0 Baseline"] --> P1["P1 Catalog SSOT"]
    P1 --> P2["P2 Configuration service"]
    P2 --> P3["P3 Unified workspace"]
    P3 --> P4["P4 Component completeness"]
    P4 --> P5["P5 Bus/protocol authoring"]
    P5 --> P6["P6 Topology projection"]
    P6 --> P7["P7 Validation"]
    P7 --> P8["P8 Firmware influence"]
    P6 --> P9["P9 Real HAL evidence"]
    P8 --> P10["P10 Sign/artifact chain"]
    P9 --> P10
    P10 --> P11["P11 Cutover/delete legacy"]
    P11 --> P12["P12 HIL vertical slice"]
```

لا يبدأ P3 كواجهة production قبل P1/P2، ولا يُحذف legacy قبل نجاح P8/P9/P10.

---

## 10. مخاطر التنفيذ وضوابطها

| الخطر | الضابط |
|---|---|
| كسر drafts الحالية | versioned migration + dry-run report + backup قبل cutover |
| UI ضخمة | workspace modes + inspector progressive disclosure، مع canvas ثابت |
| خلط design model وprocured part | relation صريحة ومصدر لكل قيمة |
| protocol بلا driver | runtime_status + disabled selection + consumer registry |
| build لا يتأثر | A/B input-influence gate + embedded manifest |
| evidence قديمة | version/fingerprint binding + central invalidation |
| نافذة التعايش P3→P10 (standalone + workspace فوق store‑ين قد يتباعدان قبل حذف legacy في P11) | عقد اتساق أحادي المصدر أثناء الهجرة: legacy يقرأ/يكتب على نفس HardwareConfigurationV2 (لا store مزدوج حي)، أو تجميد التأليف القديم read-only فور P3 |
| HIL غير متوفر | إبقاء Phase 9/12 مفتوحة وعدم خفض completion إلى host |
| dirty worktree | كل Phase شريحة مع path audit وحفظ التغييرات غير المرتبطة |

---

## 11. مناطق التنفيذ المتوقعة

قائمة توجيهية وليست إذناً بتغييرها قبل تشغيل `rules_for_paths.py` لكل شريحة:

- `shared/schemas/` — HardwareConfigurationV2 والـgenerated companions.
- `data/hw_catalog/` و`data/components/` — migration إلى catalog canonical.
- `embedded/boards/` وBSP/pin maps — endpoint truth.
- `py_glue/m13_py/server/` — catalog/configuration/validation/build/evidence/approval.
- `web/src/views/hardware/` و`web/src/views/stage6/` — workspace cutover.
- `web/src/components/hwConfigurator/` و`web/src/components/hardware/` — canvas/inspector/workbenches.
- `web/src/stores/` — store canonical وإزالة stores المزدوجة.
- `embedded/firmware/` — generated manifest وdriver initialization consumers.
- `docs/system/*REGISTRY*` — reachability/provenance/mock debt/equivalence contracts.

---

## 12. Definition of Done النهائي

- [x] صفحة Hardware authoring واحدة داخل Stage 6.
- [x] التمثيل البصري الرسمي هو Hardware Configurator canvas نفسه.
- [x] لا standalone authoring store أو catalog أو build chain موازية.
- [x] Seeker/Battery/BMS/Radio/Storage/Actuators/Pyro وكل sensor categories ظاهرة (غير المتاح يبقى ظاهراً مع سبب).
- [x] bus/protocol/endpoint/driver عقود واختيارات canonical ومقيدة بالتوافق؛ لا board تشغيلياً متاح حتى تُستكمل حقائق الكتالوج المصدرية.
- [ ] كل اختيار operator-facing له runtime/build influence مثبت على **لوحة فعلية**؛ input-influence البرمجي موجود، والبرهان الفيزيائي محجوب.
- [x] topology/export/probe plan لها channel set وfingerprint واحدة.
- [ ] evidence hardware تأتي من HAL body حقيقي؛ الحارس fail-closed مكتمل لكن لا HAL/bench فعلي في الجلسة.
- [x] frontend/server sign gates متطابقة، وdirect API لا يتجاوزها.
- [x] artifact Stage 6 مرتبطة بالـconfig/catalog/evidence/build identities وموسومة `hardware_preflight`؛ flight firmware النهائية ملك Burn.
- [x] legacy routes/stores/aliases/endpoints أزيلت بعد migration.
- [ ] non-default HIL vertical slice من click إلى board read-back ناجحة.
- [x] `PENDING_PLAN.md` والـregistries وحالة mock debt متزامنة عند إغلاق جلسة البرمجيات.

---

## 13. أول شريحة تنفيذ مقترحة

**`J-HW-CONFIG-UNIFY.P0-P1` — Baseline + Canonical Catalog Contract**

لا تغيّر هذه الشريحة UI ولا build. تنتج فقط:

1. machine-readable inventory لكل IDs والفئات والمستهلكين.
2. conflict/migration table بين الكتالوجين.
3. HardwareCatalogV2 schema أولي.
4. generator/check mode مع tests للـIDs والـBSP endpoints.
5. semantic-reach report يبين Seeker/Battery/Actuator/Protocol coverage.

هذا يمنع إعادة بناء Hardware Configurator فوق أساس بيانات مزدوج مرة ثالثة.
