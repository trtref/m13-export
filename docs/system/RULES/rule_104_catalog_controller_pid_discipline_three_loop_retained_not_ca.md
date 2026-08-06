> Rule #104 — Catalog Controller = PID Discipline (Three-Loop Retained, Not Catalog-Default)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #104 — Catalog Controller = PID Discipline (Three-Loop Retained, Not Catalog-Default)

> أُسِّسَت **2026-07-02** (J-CAT-PID-MIGRATION) بعد تشخيص عميق لعطل «Aborted t≈10.4s» في GNC Live-Lab (Qabthah1): three-loop autopilot يدخل limit-cycle عند تسليم ballistic→PN (لا rate-command limiter → moment يتشبّع فوراً → معدلات جسم تنفجر ~42 rad/s → departure → قمّة 12.8g → g-abort). أي توليفة gains لا تُثبّته (نقص بنيوي). قرار المستخدم الصريح: «يبقى الثري لوب في النظام لكن كاتلوجات الصاروخ تبنى بال PID بشكل كامل».
>

> **«كل كاتالوج صاروخ يُبنى بـ `pid-cascade` كمتحكم. three-loop يبقى في النظام (C++ + enums + اختيار يدوي في الواجهة) لكنه لَيس متحكم كاتالوج ولا خيار قابل للاختيار في حملة التصميم، حتى يُصلَح عدم استقراره عند التسليم. أي محرّك أو خوارزمية لا تُحذَف — تُبقى متاحة، لكن مصدر الحقيقة للمتحكم الموصى به في الكاتالوج هو PID (أو البديل الفيزيائي المطلوب: LQR/H∞/INDI/passthrough حيث تعجز PID).»**
>

#### جوهر القاعدة

- المتحكم الموصى به لكل كاتالوج يأتي من `docs/system/GNC_ARCHETYPES.yaml::archetypes.*.recommended.control` ثم يُقاس بصدق عبر `tools/gnc_design_campaign.py` (محاكاة 6-DOF حقيقية) ويُنقَل بـ `tools/write_recommended_gnc.py`.
- الأنماط التي كانت three-loop (A1 tail-homing، A4 cruise، A9 SRBM) تصبح `pid-cascade`. الأنماط التي تتطلّب فيزياءً متحكماً آخر تبقى كما هي (A2/A3 LQR، A6 H∞، A10 INDI، A7 passthrough).
- PID للأجسام التكتيكية عديمة سلطة اللف (Cll_delta≈0، aero اصطناعي) يجب أن يعمل بـ **roll-off** (`kp_roll=0, ki_roll=0, kd_roll=0, k_att_roll=0`) وإلّا يتباعد (windup على قناة بلا سلطة). الحملة تحقن roll-off لكل تجربة `pid-cascade`.
- الجسم الذي يتباعد عليه PID يسقط تلقائياً إلى INDI عبر fallback في المرحلة 1 (`_physics_ok`) — نتيجة صادقة، لا three-loop.

#### الممنوع

- إعادة إدخال three-loop كمتحكم كاتالوج أو في قائمة اختيار الحملة (`stage-2 alts` أو مسار air-launch). حذفه من الاختيار، لا من الكود.
- الاحتفاظ بأرقام miss/acceptance من عصر three-loop لكاتالوج صار PID (Rule #36) — يجب إعادة القياس عبر الحملة.
- حقن PID بقناة lf مفعّلة على جسم عديم سلطة اللف (departure).
- حذف/إضعاف كود three-loop أو أي محرّك آخر بحجّة الهجرة.

#### النمط الصحيح

- غيّر `recommended.control` في الـ archetype فقط، ثم أعد تشغيل الحملة → status map → `write_recommended_gnc --write` → sidecars + manifest.
- `control_tuning` في `recommended_gnc` يُنقل من `request.control_params` الفائز (controller-agnostic passthrough)؛ الإسقاط (`catalog_scenarios` + `scenario_run_builder`) يمرّره إلى `control_params` لأي متحكم.
- three-loop يبقى قابلاً للاختيار يدوياً في الواجهة (Stage 3) وفي الـ enums؛ اختباراته تبقى خضراء.

#### العلاقة مع القواعد الأخرى

- Rule #15 (root-cause): استبدال المتحكم في مصدر الحقيقة الواحد (archetype + campaign)، لا ترقيع رفع حدّ الـ g.
- Rule #36 + Rule #38 (honest verdicts): إعادة قياس كل كاتالوج بـ PID؛ لا ادّعاء أرقام لا يعيد PID إنتاجها.
- Rule #18 (physics coupling): الإبقاء على LQR/H∞/INDI حيث تعجز PID فيزيائياً.
- Rule #99/#101 (sim-path convergence): مسار الواجهة (`buildCurrentRequest`) ومسار الكاتالوج (`build_run_request`) يجب أن يتفقا على متحكم PID + tuning.
- Rule #46 (scheduled gains): PID gains قابلة للجدولة كما three-loop سابقاً.

#### F104

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F104 | Catalog carries three-loop (or a controller whose sim-verified verdict was never re-measured) as its recommended controller after the PID migration. | Rule #104 + `write_recommended_gnc --check` + campaign re-grade + parity gate |

#### السُؤال 104 في الـ checklist

**Catalog Controller = PID (Rule #104)** — هل كل كاتالوج موصى به بـ `pid-cascade` (أو بديل فيزيائي مبرَّر: LQR/H∞/INDI/passthrough)؟ هل أي كاتالوج ما زال three-loop؟ هل أرقام miss/acceptance مُعاد قياسها بـ PID (لا موروثة من three-loop)؟ هل three-loop ما زال متاحاً للاختيار اليدوي وفي الـ enums (لم يُحذَف)؟ السؤال الحاسم: «لو أطلق المشغّل الكاتالوج كما هو، هل يطير بـ PID فعلاً كما يقول، أم أن الرقم موروث من متحكم آخر؟»

---
