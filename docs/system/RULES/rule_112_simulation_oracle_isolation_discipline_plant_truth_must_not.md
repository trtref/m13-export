> Rule #112 — Simulation-Oracle Isolation Discipline (Plant Truth Must Not Cross Into Flight)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #112 — Simulation-Oracle Isolation Discipline (Plant Truth Must Not Cross Into Flight)

> أُسِّسَت **2026-07-15** (J-RULE112.ORACLE-ISOLATION) بعد اكتشاف نمط يستطيع فيه EKF المشترك بين المحاكاة والطيران أن يُهيّئ أو يعيد بناء حالته من `SimSnapshot` الذي يحمل position/velocity/quaternion الحقيقية للـ plant. النتيجة estimator يبدو سليماً لأن المحاكاة أعطته الإجابة التي يفترض أن يستنتجها من الحساسات؛ الخلل الملاحي يُخفى بدلاً من أن يظهر.
>

> **«حقيقة الـ plant هي simulation oracle، وليست measurement. لا يجوز لأي type أو source أو reset path قابل للوصول من flight target أن يقبلها. كود الطيران لا يرى إلا قياسات حساسات فيزيائية ذات validity/timestamp/provenance، أو initialisation مصرحاً بها من alignment/GNSS authority. تغيير الحقيقة المخفية مع تثبيت sensor sequence يجب ألا يغيّر خرج estimator، وفشل الملاحة يُقفل ويمنع guidance/control من الاستمرار على state غير صالحة.»**
>

#### تصنيف مصادر المعلومة (قائمة مغلقة)

- `plant_truth`: الحالة الحقيقية التي يملكها simulator/dynamics؛ design/simulation فقط.
- `physical_measurement`: sample من IMU/GNSS/baro/mag/seeker مع timestamp + validity + source.
- `authorized_initialization`: حل alignment/GNSS صريح، لمرة/حدث مصرح، مع authority + reason.
- `estimated_state`: خرج estimator؛ لا يجوز إرجاعه كقياس لنفس estimator.
- `commanded_state`: أوامر guidance/control/actuation؛ downstream وليست navigation observation.

#### الشروط الإلزامية

1. `FlightNavInput` أو نظيره يختلف نوعياً عن `SimSnapshot` ولا يحتوي plant position/velocity/quaternion/mass/thrust/actuator state أو حقولاً باسم truth/plant.
2. `jihad_core_flight` وكل firmware/board dispatch يمنع `TruthNavigation` و`NoisyTruthNavigation` ومصادر snapshot الحقيقية؛ هذه تبقى `design_only` وخارج archive الطيران.
3. initialization/reset في estimator حدث صريح من `authorized_initialization`; لا bootstrap/reseed/recovery من truth أو default صامت، ولا reset داخلي يخفي fault latch.
4. production scheduler يستدعي sensor-only entry point، ويرفض backend لا يعلن `supports_flight_input()` أو يفتقد driver/phase authority قبل بدء الجدولة.
5. كل فشل input/numerics/covariance يُسجّل `health + reason + state_valid=false` بصورة latched؛ guidance/control/physics لا تُستدعى على state غير صالحة.
6. برهان non-interference إلزامي: sensor trace A مع oracle X، ثم oracle Y مع نفس trace، ثم X؛ estimator fingerprint يجب أن يكون A→A→A. إذا كان flight API لا يملك oracle channel أصلاً، يُثبت ذلك compile-time بعدم construct/assign بين نوع الحقيقة ونوع الطيران، مع فحص حقول آلي. وأي تغيير sensor حقيقي مقصود يجب أن يؤثر.
7. متطلبات SRS، التعليقات، registries، والاختبارات لا يجوز أن تأمر بـ «bootstrap from truth» حتى لو كان الكود الحالي قد صُحح؛ المواصفة القديمة مسار regression.

#### الممنوع

- overload لـ `update(SimSnapshot)` باعتباره flight entry point، أو adapter يملأ غياب sensor بقيم truth/zero تُفهم كقياس صالح.
- `reset()` أو divergence recovery ينسخ plant state أو يستبدل state المقدّرة بـ ground truth.
- نجاح sim يُستخدم دليلاً على navigation accuracy بينما estimator رأى oracle.
- allow-list على directory كامل أو إعفاء دائم؛ الاستثناء المؤقت exact path + exact token + reason + owner + `remove_by_session`.
- خلط «نفس الخوارزمية» مع «نفس مصدر المعلومات»: parity تعني algorithm/config equivalence، لا السماح للحقيقة بدخول flight interface.

#### الإنفاذ

- `docs/system/ORACLE_ISOLATION_CONTRACTS.yaml`: السطوح المحمية وعقود input/source-set/SRS/runtime/proofs.
- `docs/system/ORACLE_ISOLATION_ALLOW_LIST.yaml`: ديون انتقالية دقيقة ومؤقتة فقط.
- `tools/check_simulation_oracle_isolation.py --check`: يفحص type boundary، archive source set، dispatch، SRS، runtime guards، وكل occurrence غير معفى داخل embedded production surfaces.
- `tools/tests/test_check_simulation_oracle_isolation.py`: test-the-tester (negative/positive/allow-list/malformed/live، Rule #59).
- براهين boundary/runtime: `FlightInputRejectsSimulationSnapshotConversion`, `RequiresPhysicalInitialization`, `InvalidSensorFailsClosedAndLatches`, و`NavigationFailureStopsBeforeGuidanceAndPhysics`.

#### العلاقة مع القواعد الأخرى

- **#108** توحّد مصدر النموذج الفيزيائي؛ **#112** تمنع مصدر الحقيقة نفسه من أن يصبح observation للملاحة.
- **#101** تثبت sim↔︎flight config equivalence؛ **#112** تثبت information-boundary non-equivalence المقصودة.
- **#13** fail-loud و**#33/#36** observability/provenance يحددان كيف يظهر الفشل؛ **#112** تحدد أن oracle لا يجوز أن يخفيه.
- **#6** source-set classification يمنع design-only symbols؛ **#112** تضيف حظر النوع/المعلومة حتى لو عاش الكود في ملف flight_essential مشروع.
- **#99/#110** تستخدمان A→B→A وcausal separation؛ **#112** تطبقهما على sensor evidence مقابل plant truth.

#### F112

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F112 | Simulation-oracle leakage: estimator أو flight runtime يقرأ plant truth للتهيئة/التحديث/الاستعادة، فتبدو الملاحة دقيقة وتختفي faults لأن الإجابة دخلت من قناة غير فيزيائية. | typed sensor-only boundary + flight archive/dispatch gate + SRS scan + exact temporary allow-list + oracle-invariance + latched fail-closed proof |

#### السُؤال 112 في الـ checklist

**Simulation-Oracle Isolation (Rule #112)** — لكل estimator ومسار init/reset/recovery: من أين جاءت كل قيمة؟ هل يستطيع flight target تمثيل plant truth أصلاً؟ هل توجد `SimSnapshot`/truth backend في archive أو dispatch أو scheduler الإنتاجي؟ هل تثبيت sensor trace مع تغيير oracle يترك الخرج bit-identical؟ هل sensor invalidity تُقفل health وتوقف downstream؟ وهل SRS نفسها خالية من أمر قديم بالـ truth bootstrap؟ السؤال الحاسم: «لو فصلتُ كابل الحساس في الواقع، هل ستفشل الملاحة هنا أيضاً، أم أن المحاكاة ما زالت تسرب لها الإجابة؟»

---

### تعديل سلطوي 2026-08-04 — artifact oracle isolation

يمتد الحظر إلى design artifacts: هندسة المركبة الخام، fault/environment
scenario، launch/target الافتراضي وtimeline Stage 2 هي simulator oracle وليست
runtime authority. لا loader/board adapter يقبل VehicleDesignDraft أو
SimulationScenarioDraft. العبور الوحيد quantities مشتقة منفردة داخل
FlightGncPackage، ثم — بعد تنفيذ العقود pending — FlightEventPlan وربط عتادي
مستقل مع units/frame/provenance/envelope؛ FlightExecution v2 محتواة وليست
قناة عبور. OperationalMission مستقلة من GCS. non-interference يثبت ثبات
board hashes عند تغيير scenario، وثبات firmware/GNC/active-board-event hashes
عند تغيير OperationalMission؛ حالياً غياب active board-event authority يحجب
الإصدار ولا يُعوَّض بقيمة افتراضية.
