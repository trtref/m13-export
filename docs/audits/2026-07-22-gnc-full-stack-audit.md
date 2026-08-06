# تدقيق شامل لأنظمة الـ GNC (الملاحة · التوجيه · التحكم)

> **المعرّف:** `J-GNC-FULL-STACK-AUDIT`
> **التاريخ:** 2026-07-22
> **الحالة:** AUDIT COMPLETE — تقرير فحص فقط؛ لا تنفيذ إصلاحات في هذه الجلسة
> **نطاق الدليل:** قراءة ساكنة عميقة عبر كل الطبقات البرمجية والتنفيذية (محاكاة + طيران حقيقي). لا HIL ولا طيران فعلي.
> **القواعد الحاكمة:** #6، #7، #10، #11، #13، #15، #16، #20، #36، #37، #46، #55، #72، #96، #100، #101، #104، #108، #109، #112.

---

## 1. الخلاصة التنفيذية

السؤال الحاسم (AGENTS.md): «لو الكود يعمل مثالياً، هل الصاروخ يطير؟»

**الجواب المختصر:** نعم لِـ `pid-cascade` + `fins` على البوردة — مع فجوات محدَّدة تُقفَل **fail-CLOSED** (لا تطير كذباً)، وطبقة كاملة (FRG / `fused_reserve`) خضراء في المحاكاة وغائبة عن الطيران.

| المحور | الحكم |
|---|---|
| تقارب sim↔flight (Rule #100) | ✅ سليم للمسار القانوني `gnc/` — نفس فئات C++ عبر factory مزدوج |
| عزل الأوراكل (Rule #112) | ✅ بنيوياً سليم؛ تسريب `nav.thrust` مُحتوى fail-CLOSED |
| كتالوج المتحكم (Rule #104) | ✅ SSOT على `pid-cascade`؛ ⚠ جداول three-loop قديمة تُبطل الجدولة صامتاً |
| تخصيص المكاسب على العتاد (Rule #46/#96) | 🔴 البوردة تركّب جدولاً لِـ LQR فقط — pid-cascade يطير static |
| FRG / `gnc_fused` (Rule #101) | 🔴 محاكاة فقط — لا dispatch طيران |
| Track B (جسم الـ tick C++) | ✅ سليم |
| HIL / field | ❌ غير مُشغَّل — host/SIL فقط |

**أخطر ثلاث نقاط تستحق قراراً:**

1. **تخصيص المكاسب على العتاد مقصور على LQR** — الكتالوج الافتراضي `pid-cascade` يطير بمكاسب ثابتة على الهاردوير، وبلا دَين يسمّي هذا اللاتماثل.
2. **FRG طبقة كاملة خضراء في المحاكاة وغائبة عن الطيران** (فجوة SS→F صريحة).
3. **جداول `three-loop-q-normalised` القديمة** على كتالوجات `pid-cascade` تُبطل جدولة q-normalised صامتاً على أوسع المظاريف.

---

## 2. منهج الفحص

فحص متوازٍ عبر 5 مسارات غطّت المسار الكامل:

```
math → algorithms → registry/factory → sim runner → flight runtime → board dispatch
```

في طبقتَي **المحاكاة** و**الطيران الحقيقي**.

| المسار | النطاق |
|---|---|
| الملاحة | EKF15/22، UKF15، CKF15، MHE، IMM، alignment، calibration، عزل الأوراكل، parity الحساسات |
| التوجيه | 18 قانوناً في `gnc/`، FRG في `gnc_fused/`، برامج الأطوار، handoff، ثوابت design-time |
| التحكم + التخصيص | pid-cascade، three-loop، LQR، H∞، INDI، SDRE، L1، MPC، allocation، gain scheduling، الغلاف الجوي |
| طبقات التنفيذ | `ClosedLoopRunner` مقابل `flight_tasks`/`flight_bindings`/`main.cpp`، Track B، e2e/HIL |
| الربط عبر اللغات | Python factory، runnable-set guards، UI/Live Lab، MOCK_DEBT، APPROXIMATION_REGISTRY |

**مصادر الدليل الأساسية:**

- `core_cpp/src/{gnc,gnc_fused,nav,sim,control}/`
- `embedded/{firmware,runtime}/`
- `py_glue/m13_py/server/gnc_factories.py`
- `docs/system/{MOCK_DEBT.yaml,ORACLE_ISOLATION_CONTRACTS.yaml,APPROXIMATION_REGISTRY.yaml,GNC_ARCHETYPES.yaml}`
- `web/public/data/rocket_models/*/rocket_properties.yaml` (عيّنات sidecars)

---

## 3. خريطة حلقة الـ GNC عبر الطبقتين

| الطبقة | المحاكاة | الطيران الحقيقي |
|---|---|---|
| **جسم الحلقة** | `ClosedLoopRunner::step()` C++ بالكامل — `nav→guidance→control→allocation` | `flight_tasks` — نفس التسلسل |
| **المعدلات** | multi-rate عبر `rate_scheduler` | nav (config) · guidance **100 Hz HARD_RT** · control **250 Hz HARD_RT** |
| **البناء** | Python factory (مرة/run) → pybind → فئات C++ | `build_flight_bindings` → نفس فئات C++ |
| **الحقيقة الأساسية** | نفس الخوارزميات (EKF/UKF/CKF/PN/PID…) | نفسها — تقارب Rule #100 مُثبَت بـ drift-guards |

**Track B سليم:** جسم الـ tick في المحاكاة C++ حصري؛ Python فقط في بناء المصنع.

**الاستشهادات:**

- `core_cpp/src/sim/closed_loop_runner.cpp:966,1181,1380`
- `embedded/runtime/flight_tasks.cpp:769,841`
- `py_glue/m13_py/server/gnc_factories.py:1274,2166,3945`

---

## 4. الملاحة (Navigation)

### 4.1 المخزون والوصول

| الخوارزمية | المحاكاة | الطيران | الملاحظات |
|---|---|---|---|
| `ekf15` / `ekf22` / `ukf15` / `ckf15` | ✅ | ✅ | المقدِّرات الإنتاجية الأربعة؛ `FLIGHT_RUNNABLE ⊂ RUNNABLE` مُثبَت بـ assert |
| `chain` | ✅ | ❌ | لا `update_flight` |
| `truth` / `noisy` | ✅ (oracle) | ❌ مرفوضة | `design_only` |
| IMM / MHE | pybind/CLI فقط | ❌ | `flight_optional` — ليست backends تشغيلية |

**الاستشهادات:** `gnc_factories.py:746` · `flight_bindings.cpp:568-577`

### 4.2 عزل الأوراكل (Rule #112)

| الفحص | النتيجة |
|---|---|
| `FlightNavInput` بلا حقيقة plant | ✅ لا position/velocity/quat/mass/thrust من الـ plant |
| مصدر الإدخال | GPS + alignment — لا truth |
| reset من truth | ممنوع — latch fail-loud |
| رفض truth/noisy على البوردة | ✅ |

**الاستشهادات:** `navigation.hpp:170-189` · `navigation.cpp:340-363,498-506`

### 4.3 التسريب الحيّ F2 — truth-scalar (`nav.thrust` / `nav.mass`)

كل wrapper ما زال ينسخ:

```text
ns.mass / ns.thrust = s.mass / s.thrust
```

فعلى البوردة يقرآن **0.0 صامتاً** (`navigation.cpp:862-863`).

**الاحتواء fail-CLOSED:**

1. `TVCAllocator` / `BlendedAllocator` يقسمان العزم على `nav.thrust`
2. `build_flight_bindings` يضبط `thrust_source_unavailable`
3. `main.cpp:250-255` **يرفض التسليح** (heartbeat فقط)

دَين مفتوح: `MOCK_DEBT::flight-thrust-source-feedforward`
حارس جذري: `ORACLE_ISOLATION_CONTRACTS.yaml::truth_scalar_guards`

### 4.4 parity الحساسات وfail-loud

| البند | الحالة |
|---|---|
| IMU عبر HAL في الطبقتين | ✅ |
| GPS/baro/mag في المحاكاة | تُصطنع من الحقيقة داخل `navigation.cpp:47-71` — parity مُثبَت لِـ IMU فقط |
| دَين | `sim-hal-non-imu-sensors-bypass-runner` (DAL B) |
| q̄ أعمى عن الرياح (لا pitot) | `wind-blind-qbar-no-pitot` (دائم / عتاد) |
| فشل الملاحة | `state_valid=false` latched → توجيه يتخطّى + تحكم يُحيّد المُشغّلات |
| مهمة health على البوردة | ⚠ placeholder — لا استجابة health مستقلة (`flight_tasks.cpp:945-958`) |

---

## 5. التوجيه (Guidance)

### 5.1 المسار القانوني `gnc/`

- **18 قانوناً** في `core_cpp/src/gnc/` هي المسار القانوني.
- تقارب sim↔flight دقيق: Python `_GUIDANCE_TABLE` == C++ `kGuidanceTable`.
- fail-loud على أي id مجهول (`flight_bindings.cpp:1786-1807`).
- الـ registry (`algorithm_registrations.cpp`) = `design_only` لاكتشاف الواجهة فقط — **ليس** مسار البناء المُطار.

أمثلة القوانين: `passthrough`، `ballistic`، `pitch-program`، `pn`، `apn`، `pn-biased`، `optimal-pn`، `glide`، `cruise`، `boost-alt-hold`، `pure-pursuit`، `clos`، `igc`، `bang-bang`، `sliding-mode-guidance`، `impact-angle`، …

### 5.2 FRG — أكبر فجوة معمارية (Rule #101)

| البند | الحالة |
|---|---|
| الموقع | `core_cpp/src/gnc_fused/` (نسخة مدمجة من `rajeh_v4`) |
| الاختيار | `gnc_mode='fused_reserve'` |
| المحاكاة | ✅ تعمل |
| الطيران | ❌ لا dispatch — `embedded/` خالٍ من `FusedGnc` / `gnc_mode` |
| المعنى | «Reserve» = خيار معماري، **لا** failover تلقائي معتمد |

دَين مفتوح (~13): `frg-flight-dispatch`، `frg-flight-rt-eligibility` (DAL A)، وغيرها — `MOCK_DEBT.yaml` حوالي الأسطر 471–533.

### 5.3 الأطوار والـ handoff

- `GuidanceProgramGuidance`: متسلسل مقاطع، حد 16، بلا heap.
- مبني end-to-end في الطبقتين مع handoff بحارس.
- تسليم glide/cruise → PN عبر الحارس + ترقية النطاق في الـ runner (`closed_loop_runner.cpp:1470-1481`).

### 5.4 ثوابت design-time ومخاطر

| الثابت / الخطر | القيمة / الملاحظة |
|---|---|
| PN N | 4 |
| optimal-PN N′ | 3 |
| glide L/D | 3.0 |
| جاذبية التوجيه | 9.80665 ثابتة — انحراف Rule #108 مُعلَن |
| مُرشِّح LOS-rate الافتراضي | 0 (مُعطّل) — فخّ optimistic-miss؛ الإنتاج يحقن ~5 Hz (`guidance.hpp:917-940`) |
| APN / optimal-PN | يقرآن `target_accel` الذي يكون **truth** في المحاكاة ما لم يُوصَل مقدِّر Zarchan — لا مقدِّر تسارع-هدف بمستوى طيران في الشجرة |

---

## 6. التحكم + التخصيص (Control + Allocation)

### 6.1 المخزون

| الطبقة | العدد / الملاحظات |
|---|---|
| البوردة (`kAutopilotTable`) | 8 متحكمات |
| المحاكاة | 9 |
| `sdre` | محاكاة فقط |
| `adaptive` (L1) | design-only — المصنع يرمي |
| `nonlinear-mpc` | 🟡 **يتيم** (موجود، غير مسجّل، غير قابل للوصول — Rule #10) |

### 6.2 Rule #104 — pid-cascade كافتراضي

- ✅ مطبَّق في SSOT: لا archetype يوصي `three-loop` (`GNC_ARCHETYPES.yaml`).
- ⚠ **~10 كتالوجات واسعة المظروف** (tomahawk / lrasm / patriot / iskander / sm6 …) ما زالت تحمل جداول `three-loop-q-normalised` بجانب متحكم `pid-cascade`.
- النتيجة: عدم تطابق النوع → الجدول **لا يُثبَّت صامتاً** → تطير بمكاسب ثابتة (`iskander_lite/rocket_properties.yaml:335` · `gnc_factories.py:3388`).
- ⚠ كتل `recommended_gnc:` مكرّرة (three-loop قديمة + pid-cascade مُعاد قياسها) في ~12 كتالوجاً.

### 6.3 تخصيص المكاسب على البوردة — أعلى أثر

`build_flight_bindings` يركّب جدولاً لِـ **LQR وحده** (`flight_bindings.cpp:1838`).

| المتحكم | جدولة على العتاد |
|---|---|
| LQR | ✅ |
| pid-cascade (الافتراضي!) | ❌ static-gain |
| three-loop / H∞ / INDI / SMC / LMPC | ❌ static-gain |

لا يوجد دَين في `MOCK_DEBT` يسمّي هذا اللاتماثل صراحةً.

### 6.4 تسريب التخصيص F2 وRule #108

| البند | الحالة |
|---|---|
| `TVCAllocator` يقسم على `nav.thrust` | قائم (`allocation.cpp:188-197`) لكن مُقفَل fail-CLOSED |
| `nav.mass` في allocation | غير مُستهلَك |
| `fins` / `rcs` / `ballistic-passthrough` | نظيفة من التسريب |
| الغلاف الجوي | موحَّد عبر `derive_scheduler_air_data → nav.air_data` من جدول الفيزياء |
| استثناءات `exp(-h/8500)` | 3 مُعلَنة فقط (fallback + advisory + design) |
| doc-drift | الترويسة/الـ registry ما زالا يدّعيان parity مع `_isa_density` الذي هُوجِر إلى الجدول المختوم |

---

## 7. طبقات التنفيذ (parity sim↔flight)

| البند | الحالة |
|---|---|
| e2e host | `test_e2e_flight.cpp` يركّب `mission→BitRunner→flight_tasks→EKF15+Passthrough` على pad ثابت — يُثبت **السباكة** فقط |
| HIL / field | ❌ غير مُشغَّل — host/SIL فقط |
| التسليح fail-closed | `main.cpp` يرفض على `thrust_source_unavailable` و`launch_mode_unsupported` وأي مقطع غير قابل للبناء → heartbeat |
| launch modes air/sea | لا يُستهلَك على البوردة (fail-CLOSED) — `launcher-flight-bindings-wire-pending` |

**الاستشهادات:** `embedded/runtime/tests/test_e2e_flight.cpp:9-40` · `main.cpp:231-255`

---

## 8. سجل ديون الـ GNC (ملخّص)

| # | الدَين / الفجوة | الحالة / DAL | الأثر |
|---|---|---|---|
| 1 | تخصيص المكاسب على البوردة = LQR فقط (pid-cascade static) | مفتوح (بلا دَين مُسمّى) | 🔴 عالٍ |
| 2 | FRG محاكاة فقط، لا dispatch طيران | ~13 مفتوح، DAL A/B | 🔴 عالٍ (SS→F) |
| 3 | جداول three-loop قديمة على كتالوجات pid-cascade | مفتوح — Rules #46/#36/#104 | 🟠 |
| 4 | `flight-thrust-source-feedforward` (tvc/blended sim-only) | مفتوح fail-CLOSED | 🟠 |
| 5 | `sim-hal-non-imu-sensors-bypass-runner` (parity IMU فقط) | مفتوح، DAL B | 🟠 |
| 6 | `cruise-aero-fidelity` + `air-launch-glide-cruise-autopilot-realization` | مفتوح / جزئي | 🟠 |
| 7 | مقدِّر تسارع-هدف لِـ APN/optimal-PN (truth في المحاكاة) | فجوة | 🟠 |
| 8 | `nonlinear-mpc` يتيم · `sdre` sim-only · health placeholder | متنوّع | 🟡 |
| 9 | كتل `recommended_gnc` مكرّرة · doc-drift Rule #108 | تكامل بيانات | 🟡 |
| 10 | `wind-blind-qbar-no-pitot` | دائم (عتاد) | 🟡 |

---

## 9. الحكم النهائي

### ما يعمل بصدق

- البنية سليمة: تقارب sim↔flight حقيقي (Rule #100).
- حدود عزل truth مفروضة بالنوع + الأرشيف + التسليح.
- كل فشل يظهر fail-CLOSED — لا تطير كذباً بـ TVC ميت أو launch mode غير مدعوم.
- المسار القانوني `gnc/` (18 توجيه + 4 ملاحة + 8 تحكم) موصول في الطبقتين.

### ما يمنع ادّعاء «جاهز للطيران الكامل»

1. الـ gain schedule على العتاد مقصور على LQR بينما الكتالوج يوصي pid-cascade.
2. FRG خضراء في المحاكاة وغائبة عن الطيران (SS→F).
3. جداول three-loop القديمة تُبطل الجدولة صامتاً على أوسع المظاريف.
4. لا HIL ولا field بعد — أعلى برهان تشغيل = host e2e plumbing.

### توصيات المتابعة (قرار لا تنفيذ في هذه الجلسة)

1. إغلاق فجوة تركيب gain schedule لِـ `pid-cascade` على البوردة + تسجيل دَين صريح إن بقي مؤجَّلاً.
2. إما مسار طيران لِـ FRG (dispatch + POD + HAL) أو وسم صريح «sim-only architecture» في الواجهة + gates.
3. إعادة توليد sidecars: إسقاط جداول `three-loop-q-normalised` من كتالوجات `pid-cascade` أو توليد جداول pid متطابقة.
4. تغذية thrust على البوردة (`flight-thrust-source-feedforward`) قبل فتح TVC/blended.
5. مسار HAL لِـ GPS/baro/mag في المحاكاة لإغلاق parity غير-IMU.

---

## 10. ملحق — مفاتيح الملفات

| المنطقة | المسار |
|---|---|
| حلقة المحاكاة | `core_cpp/src/sim/closed_loop_runner.cpp` |
| مصنع Python | `py_glue/m13_py/server/gnc_factories.py` |
| ربط الطيران | `embedded/firmware/flight_bindings.cpp` |
| مهام الطيران | `embedded/runtime/flight_tasks.cpp` |
| التسليح | `embedded/firmware/main.cpp` |
| الملاحة | `core_cpp/src/gnc/navigation.cpp` + `core_cpp/src/nav/` |
| التوجيه | `core_cpp/src/gnc/guidance.cpp` + قوانين مرافقة |
| FRG | `core_cpp/src/gnc_fused/` |
| التخصيص | `core_cpp/src/gnc/allocation.cpp` |
| هواء الجدولة | `core_cpp/include/jihad/gnc/scheduler_air_data.hpp` |
| عقود الأوراكل | `docs/system/ORACLE_ISOLATION_CONTRACTS.yaml` |
| سجل الدَين | `docs/system/MOCK_DEBT.yaml` |
| archetypes | `docs/system/GNC_ARCHETYPES.yaml` |

---

*نهاية التقرير — `J-GNC-FULL-STACK-AUDIT` · 2026-07-22 · AUDIT ONLY*
