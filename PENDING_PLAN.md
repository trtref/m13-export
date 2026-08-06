# JIHAD — الحالة النشطة والخطوة التالية

<!-- SESSION_LOG_AUTHORITY: PENDING_PLAN.md -->

> هذا الملف هو **مصدر الحالة النشطة فقط**، وليس أرشيفاً زمنياً.
> التفاصيل المنجزة وسجلات الإغلاق السابقة في
> [`docs/system/SESSION_ARCHIVE/INDEX.md`](docs/system/SESSION_ARCHIVE/INDEX.md).
> الحد الأقصى لهذا الملف **10 KiB**. عند إغلاق جلسة تُحدّث الحالة أدناه
> ويُكتب سجل مختصر واحد في كتلة «سجل الجلسة الحالية»؛ وقبل إغلاق الجلسة
> التالية يُرحّل السجل السابق إلى الأرشيف بأداة
> `python3 tools/archive_pending_session.py --archive`.

## لقطة الحالة — 2026-08-06

| المسار النشط | الحقيقة الحالية | الخطوة التالية | مصدر التفاصيل |
|---|---|---|---|
| **FRG Milestone A** | software/SIL هندسي فقط؛ لا سجل حملة فيزيائية قابل لإعادة الإنتاج. المنجز الفيزيائي `0`، أما مقام `3454` فغير مشتق من أي matrix/tool/artifact في المستودع ولذلك لا يُستخدم كمقياس | تعريف مصفوفة الحملة من target/envelope/rig سلطوية أولاً، ثم تنفيذها؛ لا ترقية من نتائج SIL | [`PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md`](PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md) §6.7 |
| **M397 / HL2T16 fused reserve** | مسار أوامر الفصل مغلق برمجياً: مولد المرجع وcurrent run و`compile-to-run` يستهلكون عقد GNC typed نفسه، ووجوده يمنع burnout fallback. يبقى multi-range المؤقت PASS عند `250/390/450 km` والـnominal catalog FAIL؛ التغطية `30.03–64.99 s` فقط، والـindependent generator ما زال محجوباً بعقد ideal-guidance | إصلاح ideal-guidance في generator ثم إعادة full-flight parity؛ بعدها re-sign/rebind وHIL | `reference_trajectory.py` + `gncDiscreteCommands.ts` |
| **FRG Milestone B / board** | `shared_executive_ARM_green · actuator_fail_closed · FRG_stage_order_pending · no_HIL`: التنفيذ مشترك وتسليم السيرفو وfeedback/FDIR مغلقان برمجياً؛ ترتيب FRG غير مثبت | إثبات `FRG-STAGE-ORDER-001` ثم handoff/air-data وHIL للمشغلات | نفس خطة FRG، §0.5b وMilestone B |
| **HardwareConfigurationV2** | Pixhawk 6X وmPilot H753 وMicoAir H743 تبني ARM وتملك preflight برمجي/host؛ لا HIL ولا توقيع فيزيائي | bench/HIL للحساسات والمشغلات والمنافذ وحدود التيار | خطط `docs/validation/*` وملفات `embedded/boards/*` |
| **حدود المهمة وأحداث الطيران** | **سلطة التصميم مصححة:** Stage 3 GNC يملك شروط الفصل وتسلسل stop→belt→push→separate وتأخير الإشعال، بقيم MEX397 افتراضية قابلة للتعديل. Vehicle/الكتالوج يملكان topology/physics بلا توقيت؛ قواعد Vehicle القديمة تُقرأ للتوافق ثم تُمحى من النموذج الحي. المرجع والمحاكاة والسيناريو و`compile-to-run` تستهلك العقد typed وتفشل عند mismatch. `JBEB` يبقى جسر الربط العتادي، وواجهة ما بعد GNC تضيف فقط الصواعق/المتفجرات وأجهزة الحمولة غير المملوكة لـGNC. inventory `partial`: لا HIL ولا قياس continuity/pulse | إزالة `SeparateStage`/`IgniteStage` المكررة من FlightEventPlan وربط أوامر GNC الموقعة مباشرةً بـJBEB، ثم Phase 6C HIL/bench للـFDCAN2 L431 | [`خطة الفصل`](PLANS/MISSION_EVENT_SYSTEM/00_MISSION_EVENT_SYSTEM_DISCUSSION.md) + `BOARD_EVENT_BINDING_CONTRACTS.yaml` |
| **FlightGnc qualification authority** | `FlightGncPackage` نشط وقيم GNC المستهلكة وصلت runtime/host، لكن `qualified_envelope` ما زال client-authored وليس دليل حملة 6-DOF سلطوي؛ `derived_runtime_models` لا مستهلك typed له وغير مسموح حالياً | إنشاء `GncQualificationEvidence` server-owned من حملة 6-DOF كاملة، وحذف الحقول الدلالية الخاطئة (`max_waypoints/max_target_range`) قبل أي ادعاء flight-ready | `flight_packages.py` + `INPUT_INFLUENCE_REGISTRY.yaml` |
| **HIL والإصدار الفيزيائي** | `BLOCKED-PHYSICAL · UI-ENFORCED`: لا HIL/receipt authority مستقل؛ لا FlightRelease صالح للطيران | توصيل receipt authority دائم وتشغيل rig لمسار sensor→GNC→servo→measured feedback؛ لا client override | `PHYSICAL_VALIDATION_LEVELS.yaml` |
| **FlightPhase/board** | `software-closed · no_HIL`: `FlightPhaseFrame` موحّد داخل الـExecutive ويحمل epoch/سبب/دليل burnout؛ عينة واحدة متزامنة للملاحة والتوجيه والتحكم؛ فشل الملاحة/عدم تطابق المرحلة يحيّد الخرج | bench/HIL لتوقيت المرحلة وUART/RFD900x | `flight_executive.cpp` + `flight_tasks.cpp` + `DYNAMICS_EVENT_SEMANTICS.yaml` |
| **صدق مراجع المتحكّمات** | DARE design-only وfail-closed؛ JGTB v2 يوحّد bytes وA/B/K/P/limits والهوية وdt بين التوقيع والمحاكاة واللوحة. جداول LQR الخمسة متطابقة لكن Jackson يرفضها عند 63 نقطة/مركبة | redesign حتى تمر GM/PM ثم 6-DOF/HIL؛ لا قرار طيران قبل ذلك | `docs/system/GAIN_TABLE_SCHEMA.md` + `docs/system/SRS.yaml` |
| **التتبعية والمعايير** | `841` SR: `650` traced؛ `111` orphan و`51` بلا test و`29` بلا component؛ مصفوفة التتبّع حديثة وcert-pack محجوب | إغلاق baseline بدليل فعلي وتنفيذ حملات العتاد/السلامة | `traceability_matrix.yaml` + `TRACEABILITY_GAP_BASELINE.yaml` + `milstd882e_hazard_log.yaml` |
| **ديون إنفاذ القواعد** | كل `33/33 gap` لها ساعة صلبة وحالة target صادقة: `24 planned / 2 partial / 7 exists`؛ Rule #95 صار `exists`: `vehicles.sign` تحذيري ومسجل في audit، بينما mission/burn/cert/release تبقى حاجبة | إنشاء الـ24 المخططة وإكمال الـ2 الجزئية؛ Rule #95 يبقى gap حتى validation snapshot ومصفوفة Rule #87، بلا إعادة جعل نقص النفق حاجزًا لتوقيع مسودة المركبة | `docs/system/RULES/_ENFORCEMENT.yaml` |
| **فحص تأثير عناصر الواجهة** | `2738` عنصر/`1530` هدفاً: محدد ملاحة GNC `verified_correct`؛ الإجمالي `4` verified و`320` influence-only و`1199` unverified و`4` contract-incomplete و`3` evidence-failed؛ evidence `1055/1069` | إصلاح 14 فشلاً خارج GNC و4 عقود ناقصة؛ لا إعادة كتابة baseline لإخفائها | `UI_CONTROL_BEHAVIORAL_CORRECTNESS.generated.yaml` + `UI_CONTROL_STRUCTURAL_REACH.generated.yaml` |
| **MOCK_DEBT** | v2: `221` active و`405` archive؛ `626` ID فريدة | إغلاق legacy queues دون رفع السقوف | `MOCK_DEBT.yaml` + `mock_debt/SUMMARY.md` |
| **سلطة الهوية/الشهادة** | التنفيذ المحلي مقوّى وتشغيله الحي أخضر؛ ثلاثة artefacts ما زالت `queued` بلا توقيع مراجع مستقل | PGP ack مستقل ثم تفعيل branch protection/GHAS كحواجز مطلوبة؛ لا ادعاء flight-ready قبلها | `docs/security/REVIEWER_QUEUE.md` + `.github/workflows/review-governance.yml` |
| **Verify / Fleet** | Runtime `384/384 PASS` وبصمة WASM حديثة؛ `Qabthah1` حديث (`schema=1`) والـ16 الأخرى legacy `schema=0` تفشل مغلقة | تشغيل قبول `Qabthah1`؛ قياس غيره انتقائياً قبل اختياره | `fleet_launch_envelopes_v2.json` + `verify.py` |
| **بوابات الفرع** | إصلاح أوامر الفصل أخضر: TS typecheck، `72` backend، `125` frontend wire، `139` GNC view، catalog manifest، Rule #14/#16/#64/#120. full-suite لم يُشغّل. بوابة Rule #55 ما زالت تسجل 6 فجوات سابقة خارج الحقل الجديد، وسجل Rule #58 يشير إلى اختبار محذوف | إغلاق فجوات Rule #55/58 السابقة ثم full-suite قبل الدمج، بلا رفع caps | `MODULE_ARCHITECTURE_BASELINE.yaml` + web test/typecheck |

## بوابات الحالة النشطة

- لا إغلاق بلا بوابة، ولا إعادة فتح من لقطة أرشيفية؛ التفاصيل التاريخية في
  [`SESSION_ARCHIVE`](docs/system/SESSION_ARCHIVE/INDEX.md).

## سجل الجلسة الحالية

<!-- CURRENT_SESSION_RECORD_BEGIN -->
### J-DESIGN-MC-RETIRE — 2026-08-06 — CLOSED

- **النتيجة:** حُذف `MonteCarloStudio` كاملاً: المصدر والرأس وmanifest
  والاختبار وتسجيلَا CMake ومتطلبات R3.9 وسجلات reach/traceability. البديل
  المسمّى هو خدمة GNC الحية `/api/runs/montecarlo` التي تعيد استعمال `run_sim`.
- **الدليل:** بناء `jihad_core_design` و`jihad_py` نجح؛ بحث المصدر و`ar/nm`
  بلا رموز قديمة؛ Rule #120 وtraceability وDO-178C خضراء؛ اختبارات بوابة
  الإغلاق `8/8` وبصمة ABI حديثة.
- **الحدود:** اختبار endpoint المختار اصطدم بـSIGSEGV سابق في
  `controls_design::_sample_flight_condition` قبل دخول MC. بوابتا reach
  وsource-category بقيتا حمراوين بفجوات مستقلة (`gnc/flight_pipeline`
  وثلاثة headers). تدقيق `valid_range` أثبت أنه مربوط فقط في wrappers بلا
  مستهلك UI/server حي، ولم يُعدّل في هذه الجلسة.
<!-- CURRENT_SESSION_RECORD_END -->
