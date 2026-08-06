# خطة استبدال رسم المسار في تخطيط المهمة بمسار اسمي واقعي

> الحالة: خطة مستقلة للتنفيذ لاحقا.
> التاريخ: 2026-06-09.
> القرار الحاكم: رسم المسار في تخطيط المهمة يجب أن يُزال منه القوس البالستي البصري المبسط بالكامل. البديل الأساسي هو مسار اسمي واقعي مبني على `gravity-turn / zero-angle-of-attack nominal trajectory`، والبديل المتقدم هو `MPC / trajectory optimization` كأداة تصميمية على الحاسوب. لا يوجد fallback بصري غير واقعي، ولا يستخدم MPC هنا كمتحكم طيران مباشر على البورد.
> قرار 2026-06-10 لمحرك التحسين: `mpc_optimized` في v1 يستخدم `CasADi + IPOPT` كـ Python/server optimal-control backend حقيقي، عبر job API مع polling/cancel. `scipy.optimize` ممنوع كـ backend أساسي لـ `mpc_optimized`، و`acados` / C++ SCP مؤجلان لتقييم real-time/embedded أو design-core لاحق.

---

## 1. سبب الخطة

واجهة تخطيط المهمة ترسم حاليا مسارا من الصاروخ إلى الهدف. هذا الرسم لا يمثل مسار طيران واقعي ولا مرجع توجيه حقيقي.

الموجود حاليا هو:

```text
launch → target
+ apogee من حل Lambert / ballistic estimate
+ قوس بارابولي للعرض
= ballisticPlanningPreview
```

هذا كان مفيدا كمعاينة أولية، لكن القرار الآن أنه لا يبقى في الواجهة أصلا لأنه غير واقعي. لا يجوز أن يفهم أو يعرض كمفهوم من هذه المفاهيم:

- `guidanceReferenceTrajectory`
- `gravityTurnNominalTrajectory`
- `mpcOptimizedNominalTrajectory`
- `optimizedNominalTrajectory`
- `actualClosedLoopTrajectory`
- `recordedTelemetryTrajectory`

الفجوة ليست في أن الرسم غير جميل، بل في أن معناه الهندسي أضعف من الاسم الذي قد يقرأه المستخدم. لذلك هذه الخطة تخضع مباشرة لـ Rule #102 — Meaning Contract Discipline.

---

## 2. الحقيقة الحالية في الكود

### 2.1 صفحة التخطيط

الصفحة:

```text
web/src/views/stage2/Page26Trajectory.vue
```

تستدعي:

```text
POST /api/mission/solve
```

وتستقبل fan من الحلول:

```text
lofted
min_energy
depressed
```

مع KPIs مثل:

```text
range_m
apogee_m
tof_s
max_q_pa
max_g
max_heating_w_m2
dv_margin_mps
```

### 2.2 حل التخطيط الحالي

في الكور:

```text
core_cpp/src/mission/targeting_solver.cpp
core_cpp/src/mission/trajectory_designer.cpp
core_cpp/include/jihad/mission/trajectory_designer.hpp
```

المسار البالستي الحالي يعتمد على:

```text
Lambert / ballistic closed-form estimate
```

ثم يفحص تقريبا:

```text
ΔV reachability
max-Q
max-G
heating
mission constraints
```

### 2.3 الرسم الحالي على الخريطة

في:

```text
web/src/components/cesium/MissionMap.vue
web/src/lib/cesium-projection.ts
```

الدالة:

```text
trajectoryArcForSolution(...)
```

تستدعي:

```text
sampleBallisticArc(launch, target, apogee, 64)
```

أي أن الخط المرسوم:

```text
great-circle ground track
+ parabolic altitude profile
+ apogee من solver
```

هذا هو التنفيذ القديم الذي يجب حذفه من السطح المرئي:

```text
ballisticPlanningPreview
```

ولا يجوز أن يعاد تسميته فقط إلى:

```text
nominal trajectory
reference trajectory
real trajectory
```

قاعدة القرار:

```text
لا نعيد تسمية القوس القديم. نزيله.
إذا لم يتوفر gravityTurnNominalTrajectory، تعرض الواجهة "لا يوجد مسار اسمي متاح" بدلا من رسم قوس تقريبي.
```

---

## 3. الهدف الجديد

الهدف هو أن يصبح الرسم الرئيسي في تخطيط المهمة:

```text
gravityTurnNominalTrajectory
```

كخيار أول سريع وواقعي، أي مسار اسمي مبني على افتراض عالمي بسيط ومستخدم في هندسة الصعود:

```text
بعد pitch-over:
alpha_ref ≈ 0
beta_ref ≈ 0
body/thrust axis ≈ velocity vector
الجاذبية تدير flight path
```

هذا ليس محاكاة بلا تحكم، وليس قوسا مرسوما باليد. هو مسار ناتج من نموذج الصاروخ والقيود.

ويضاف خيار ثان متقدم لاحقا:

```text
mpcOptimizedNominalTrajectory
```

هذا الخيار لا يعني MPC كـ flight controller. معناه:

```text
MPC / NMPC trajectory optimizer يعمل على الحاسوب كأداة تصميم
ينتج مسارا اسميا محسنا
ينتج اقتراحات للتوجيه والمراحل والتحكم
لا يغير اختيار التوجيه أو التحكم تلقائيا
لا يرفع MPC كمتحكم إلى البورد
```

الواجهة يجب أن تعرض الخيارين بوضوح:

| planner method | المعنى |
|---|---|
| `gravity_turn` | مسار اسمي سريع، فيزيائي، ومناسب كمرجع أول |
| `mpc_optimized` | تحسين مسار offline/design-only على الحاسوب، أثقل حسابيا، يعطي مسارا واقتراحات |

---

## 4. Meaning Contract للأسماء

| الاسم | المعنى | لا يعني |
|---|---|---|
| `ballisticPlanningPreview` | اسم legacy للتنفيذ القديم المطلوب حذفه من الواجهة | ليس طبقة مستقبلية ولا fallback مقبول |
| `lambertBallisticScreen` | اسم legacy لفحص/رسم غير واقعي لا يواجه المستخدم | لا يظهر كمسار على الخريطة |
| `gravityTurnNominalTrajectory` | مسار اسمي واقعي أولي مبني على gravity-turn و `alpha ≈ 0` | ليس نتيجة تحكم مغلق ولا telemetry |
| `mpcTrajectoryPlanner` | مخطط مسار design-only يعمل على الحاسوب ويحل مسألة تحسين مسار | ليس flight controller ولا يرسل أوامر actuator ولا يرفع إلى البورد |
| `mpcOptimizedNominalTrajectory` | مسار اسمي محسّن ناتج من MPC / trajectory optimization offline | ليس نتيجة closed-loop ولا telemetry ولا `guidanceReferenceTrajectory` حتى يتم تصديره صراحة للتوجيه |
| `optimizedNominalTrajectory` | اسم عام لأي نسخة محسنة لاحقا بتحسين عددي / optimal control | لا يكفي وحده؛ يجب تحديد هل هي MPC أم غيره ومعنى المخرج |
| `guidanceAndControlSuggestion` | اقتراح read-only من المخطط حول برنامج التوجيه/المراحل/نوع التحكم المناسب | لا يغير `MissionDraft` ولا algorithm selection ولا firmware payload تلقائيا |
| `guidanceReferenceTrajectory` | ما يستهلكه التوجيه فعلا كمرجع أو profile | لا يساوي كل معاينة تخطيطية |
| `actualClosedLoopTrajectory` | نتيجة 6DOF / closed-loop run | ليست تخطيطا قبل GNC |
| `recordedTelemetryTrajectory` | مسار مقاس من HIL/board/flight log | ليس simulation |

قاعدة الإغلاق:

```text
لا يظهر أي label في الواجهة باسم reference / nominal / actual / real
إلا إذا كان يطابق هذا الجدول أو يملك Meaning Contract محدثا.
```

---

## 5. النموذج الهندسي المقترح

### 5.1 مدخلات المولد

```text
rocket_model_id
launch_site
target / aim_point
launch_mode / launcher attitude
mission_type
environment
constraints
```

ويضاف لها، عند الحاجة:

```text
vertical_rise_s أو tower_clearance_m
pitch_over_start_condition
pitch_over_rate_deg_s
pitch_over_duration_s
initial_pitch_kick_deg
azimuth_rad
burnout / cutoff assumptions
```

### 5.2 حالة التكامل الاسمية

المرحلة الأولى تستخدم نموذج 3DOF point-mass، لا 6DOF:

```text
t
lat/lon/alt أو NED
v
flight_path_angle gamma
azimuth chi
mass
q_dyn
alpha_ref
```

### 5.3 شرط gravity-turn

بعد طور pitch-over:

```text
alpha_ref ≈ 0
thrust/body axis aligned with velocity
```

أي أن التحكم لا يرسم مسارا قسريا بزوايا عشوائية، بل يحافظ على حمل هوائي منخفض ويترك الجاذبية تغير زاوية مسار الطيران.

### 5.4 القيود

المولد يجب أن يراقب على الأقل (القيد الحاكم الرئيسي هو `q·α` — قرار C):

```text
q_alpha_pa_rad        ← القيد الحاكم (bending load المعياري)؛ حدّ q_alpha_max
abs(alpha_ref)        ≤ 5° عام، ≤ 2° داخل max-Q
max_q_pa
max_g
max_heating_w_m2
ground_range / target miss estimate
burnout feasibility
ΔV margin
```

### 5.5 المخرجات

المخرج لا يكون مجرد KPIs، بل عينات مسار:

```text
NominalTrajectoryResponse {
  semantic_role: "gravityTurnNominalTrajectory"
  solver_hash
  samples: [
    {
      t_s,
      lat_rad,
      lon_rad,
      alt_m,
      speed_mps,
      gamma_rad,
      azimuth_rad,
      alpha_ref_rad,
      q_dyn_pa,
      mass_kg,
      phase_hint
    }
  ],
  kpis,
  constraints_report,
  meaning_contract
}
```

### 5.6 خيار MPC كمخطط مسار design-only

بعد توفر `gravityTurnNominalTrajectory` الأساسي، يمكن إضافة مخطط متقدم:

```text
planner_method = "mpc_optimized"
semantic_role = "mpcOptimizedNominalTrajectory"
runtime_role = "design_only_ground_optimizer"
```

هذا المخطط يستخدم الحاسوب لا البورد، لذلك يسمح له أن يكون أثقل من متحكم الزمن الحقيقي. يبدأ عادة من المسار البسيط كـ initial guess:

```text
initial_guess = gravityTurnNominalTrajectory
```

ثم يحسن المسار حسب أهداف معلنة، مثل:

```text
reduce target miss
reduce max-Q exposure
respect dynamic/thermal/load constraints
improve feasibility margin
```

مخرجه المقترح:

```text
OptimizedNominalTrajectoryResponse {
  semantic_role: "mpcOptimizedNominalTrajectory"
  planner_method: "mpc_optimized"
  runtime_role: "design_only_ground_optimizer"
  source_initial_guess: "gravityTurnNominalTrajectory"
  solver_hash
  samples: [
    {
      t_s,
      lat_rad,
      lon_rad,
      alt_m,
      speed_mps,
      gamma_rad,
      azimuth_rad,
      alpha_ref_rad,
      q_dyn_pa,
      mass_kg,
      phase_hint
    }
  ],
  kpis,
  constraints_report,
  suggestions: {
    guidance_program_candidate,
    flight_phase_schedule_candidate,
    controller_family_candidate,
    rationale,
    apply_mode: "suggestion_only"
  },
  meaning_contract
}
```

قاعدة مهمة:

```text
اقتراحات MPC لا تطبق نفسها.
أي تحويل من suggestion إلى اختيار فعلي للتوجيه أو التحكم يحتاج موافقة مستخدم + backend validation + audit.
```

#### 5.6.1 الاقتراحات ملزمة بعقد `guidance_program` القائم (قرار 2026-06-19)

`guidance_program_candidate` و`flight_phase_schedule_candidate` و`phase_hint` ليست
بنى حرة. النظام يملك بالفعل عقد برنامج توجيه قانونيا (آلة حالة Segments يعرضها
`GncGuidanceCard.vue` — "GUIDANCE PROGRAM (STATE MACHINE)")، واقتراح MPC يجب أن
يطابقه حرفيا حتى يكون قابلا للتطبيق أصلا، لا أن يُعرض صالحا ثم يُرفض عند apply لاحقا.

العقد الملزِم:

```text
guidance_program_candidate = خطوات (Segments) مرتبة، كل خطوة:
  { guidance_law_id, guard, guard_value }

القيود (مطابقة للكور وملف المهمة):
  - عدد الخطوات ≤ MAX_GUIDANCE_SEGMENTS = 16 (kMaxGuidanceSegments)
  - آخر خطوة guard = immediate أو manual (run to end of flight, no exit)
  - guard شرط انتهاء فقط؛ start_guard مرفوض (مؤجل)
  - guard_value لمرحلة طيران من القائمة المغلقة FlightPhase 0–14 (لا رقم حر)
  - phase_hint في samples من نفس القائمة المغلقة (FlightPhaseName)، لا تسمية مخترعة
  - guidance_law_id من كتالوج قوانين التوجيه المعروف، لا قانون مفترض

سلوك الفشل:
  - إذا أنتج المخطط برنامجا يخالف العقد (> 16 خطوة، آخر خطوة بشرط خروج،
    guard_value خارج القائمة، law id مجهول) يُعلَّم الاقتراح
    schedule_contract_invalid في optimizer_report ولا يُعرض كاقتراح قابل للقبول.
  - apply_mode يبقى "suggestion_only"؛ القبول الفعلي عبر مسار validate→audit→mutation
    (الجلسة 11) الذي يعيد فحص نفس العقد قبل الكتابة في MissionDraft.
```

أي أن اقتراح MPC، عند قبوله لاحقا، يملأ **نفس** محرّر `GncGuidanceCard.vue` segments،
ولا يفتح بنية توجيه موازية.

### 5.7 فصل MPC التخطيط عن MPC التحكم

وجود ملفات أو خوارزميات MPC في طبقة التحكم لا يعني أنها مصدر المسار المرجعي. في هذه الخطة:

```text
MPC في التخطيط = design-only trajectory planner
MPC في التحكم = ليس جزءا من القرار الجديد، ولا يفعّل كبورد controller بواسطة هذه الخطة
```

إذا بقيت خوارزميات LMPC/NMPC في كتالوج التحكم، يجب أن تظهر بمعنى صريح:

```text
control_candidate / research / profile-gated
```

ولا يجوز أن تظهر كأنها:

```text
the mission trajectory planner
```

ولا يجوز أن تنتقل من نتيجة التخطيط إلى firmware payload تلقائيا.

### 5.8 ما الموجود فعليا من MPC اليوم وما لا يكفي

تدقيق النظام الحالي يثبت أن كلمة MPC موجودة فعلا، لكن معناها الحالي مختلف:

| الموجود | المكان | المعنى الحالي | لماذا لا يكفي لتخطيط المسار |
|---|---|---|---|
| `LinearMpcController` | `core_cpp/src/gnc/linear_mpc_controller.cpp` | متحكم attitude/rate: `x=[δθ;ω]`, `u=M_body`، يخرج أول moment كل tick | لا يخطط LLA/altitude/range إلى الهدف، ولا يملك terminal target constraints |
| `NonlinearMpcController` | `core_cpp/src/gnc/nonlinear_mpc_controller.cpp` | SCP/NMPC لمتحكم attitude per-tick، accelerated فقط | هو AutopilotBackend يخرج `ControlCmd`، وليس mission trajectory planner |
| `solve_box_qp` | `core_cpp/src/math/box_qp.cpp` | QP بقيود box فقط | مفيد كلبنة داخلية، لكنه لا يحل وحده optimal-control trajectory بقيود حالة/نهاية ومسار |
| `design_linear_mpc` | `py_glue/m13_py/server/controls_design.py` | تصميم معاملات لمتحكم LMPC من نموذج airframe | أداة ضبط تحكم، ليست مولد مسار عينات للخريطة |
| `FLIGHT_PACKAGE_CONTROL_IDS` | `py_glue/m13_py/server/flight_source_registry.py` | allow-list صريح لمتحكمات `FlightGncPackage` المؤهلة للبوردة | لا يجب أن يرى `mpc_optimized` إطلاقاً لأنه planner تصميمي |

النتيجة: لا نعيد استخدام متحكم MPC الموجود كـ planner. نستفيد فقط من الدروس أو اللبنات الرياضية إن لزم، مع module جديد واضح الدور.

### 5.9 صياغة MPC التخطيطي المطلوبة

لكي يكون `mpc_optimized` في النظام بشكل صحيح، يجب تعريف مسألة تخطيط مستقلة عن control tick:

```text
plannerMethod = "mpc_optimized"
problem_class = "offline_trajectory_optimization"
input_role = mission + vehicle + environment + constraints + initial_guess
output_role = nominal trajectory samples + solver report + read-only suggestions
forbidden_role = flight controller / actuator command source / firmware payload selector
```

الحد الأدنى للعقد الرياضي في الخطة:

```text
state samples:
  position / altitude / velocity / mass / flight_path_angle / heading / phase

design controls:
  alpha_ref_rad or pitch_program_ref
  optional throttle/staging/cutoff hints when the vehicle model supports them

constraints:
  terminal target or terminal miss bound
  max_q / max_g / max_heating
  alpha / attitude / load limits
  geofence / altitude / time bounds
  monotonic time grid and finite mass/speed states

objective weights:
  target_miss
  max_q_exposure
  heating_exposure
  control_smoothness
  terminal_energy_margin
  phase_transition_smoothness
```

ولا يجوز أن يبدأ solver من فراغ في أول نسخة. البداية الصحيحة:

```text
initial_guess = gravityTurnNominalTrajectory
```

إذا فشل initial guess أو خالف القيود الأساسية، يرجع planner فشل صريحا مع `optimizer_report.status = "initial_guess_invalid"` ولا يرسم قوسا بديلا.

---

## 6. المعمارية المطلوبة

### 6.1 Backend أولا

حسب Rule #1، لا نغير الواجهة أولا.

المطلوب أولا:

```text
core_cpp/src/mission/gravity_turn_nominal.cpp
core_cpp/include/jihad/mission/gravity_turn_nominal.hpp
py_glue/m13_py/server/mission.py endpoint أو endpoint مستقل
```

الendpoint المعتمد (قرار A — محسوم 2026-06-19):

```text
POST /api/mission/nominal-trajectory   ← endpoint مستقل، وليس دمجا في /api/mission/solve
```

يجب أن يرجع samples حقيقية للمسار الاسمي، لا KPIs فقط. `/api/mission/solve` يبقى متوافقا مؤقتا حتى اكتمال الهجرة، ولا يُوسَّع response الـ solve بـ samples.

### 6.2 حذف الرسم البالستي القديم

الرسم القديم لا يبقى كطبقة ولا كـ fallback.

الرسم الرئيسي يجب أن ينتقل إلى:

```text
trajectory.samples
```

وليس:

```text
sampleBallisticArc(...)
```

إذا فشل endpoint أو لم توجد samples:

```text
لا ترسم مسارا.
اعرض حالة: "لا يوجد مسار اسمي متاح — أعد توليد المسار".
```

### 6.3 الواجهة

في:

```text
web/src/components/cesium/MissionMap.vue
```

المطلوب:

- إضافة layer جديد لـ `gravityTurnNominalTrajectory`.
- حذف بناء القوس البارابولي من السطح المرئي.
- عدم استخدام `sampleBallisticArc` كـ fallback.
- إضافة legend يفرق بين:

```text
Nominal gravity-turn path
Closed-loop result
Telemetry
```

### 6.4 التخزين في MissionDraft

لا نخزن كل samples الكبيرة في `MissionDraft` إلا إذا احتجنا.

المقبول:

```text
trajectory.selectedShape
trajectory.nominalTrajectoryHash
trajectory.nominalMethod = "gravity_turn"
trajectory.meaningContractVersion
```

أما samples فتأتي من cache أو من endpoint عند العرض.

### 6.5 عرض المسار الاسمي داخل GNC Live Lab

في GNC Live Lab يوجد حاليا مسار مهم يجب أن يبقى:

```text
sim_naked / no-control passive flight
```

في الكود الحالي هذا يظهر باسم:

```text
referenceTrajectory
```

ويُبنى من:

```text
navigation=truth
guidance=passthrough
control=passthrough
allocation=ballistic-passthrough
```

هذا المسار ليس خطأ في ذاته. هو مهم لأنه يجيب:

```text
ماذا يحدث للصاروخ الحالي والمهمة الحالية إذا أطفأنا GNC؟
```

لكن اسمه في الواجهة والخطة يجب أن يكون أوضح:

```text
noControlBaselineTrajectory
```

وليس:

```text
referenceTrajectory
```

المطلوب الجديد في GNC Live Lab ليس حذف هذا الخط، بل إضافة خط آخر مستقل:

```text
missionNominalTrajectory
```

مصدره نفس المسار الذي سيُرسم في تخطيط المهمة:

```text
gravityTurnNominalTrajectory
```

وبذلك تصبح طبقات GNC Live Lab:

| الطبقة | المصدر | المعنى |
|---|---|---|
| `noControlBaselineTrajectory` | `/api/runs` مع passthrough GNC | ماذا يحدث بلا تحكم |
| `missionNominalTrajectory` | `/api/mission/nominal-trajectory` أو cache من تخطيط المهمة | ما كان مخططا/اسميا حسب gravity-turn |
| `currentClosedLoopTrajectory` | `/api/runs` مع GNC draft الحالي | ماذا يفعل ضبط GNC الحالي |
| `recordedTelemetryTrajectory` | MCAP/HIL/flight log | ماذا حدث فعلا |

قاعدة الرسم في GNC:

```text
لا نقارن current GNC فقط ضد no-control baseline.
نقارنه أيضا ضد mission nominal trajectory عندما يكون موجودا وغير stale.
```

هذا يجيب على سؤالين مختلفين:

```text
هل التحكم أفضل من ترك الصاروخ بلا تحكم؟
هل التحكم يتبع المسار الاسمي المخطط للمهمة؟
```

#### 6.5.1 نموذج التفاعل — اختيار المستخدم + عرض متعدد (قرار 2026-06-19)

النظام الحالي يرسم مسارا مرجعيا واحدا **تلقائيا** (المحاكاة بلا تحكم
`sim_naked/passthrough`) بلا أي اختيار للمستخدم. هذا يتغير: المستخدم يتحكم صراحة.

**المطلوب (نموذج هجين):**

```text
1. عرض متعدد متزامن: يستطيع المستخدم إظهار أكثر من طبقة في نفس الوقت
   (toggle لكل طبقة في legend) — لا يُفرض مسار واحد.
2. اختيار مرجع المقارنة النشط: المستخدم يختار صراحة أي طبقة هي "المرجع"
   الذي يُقاس ضده currentClosedLoopTrajectory (selector صريح)، بدل أن
   يقرر النظام تلقائيا أن no-control baseline هو المرجع.
```

القواعد:

```text
- لا default مفروض صامت: إذا اختار النظام مرجعا مبدئيا فيجب أن يكون ظاهرا
  ومسمّى بوضوح، والمستخدم يستطيع تغييره (Rule #102 — لا "reference" خفي).
- طبقة stale لا تُختار كمرجع نشط: missionNominalTrajectory المتقادم يُعطَّل
  في الـ selector أو يُعرض موسوما stale، لا يُقاس ضده.
- طبقة غير متوفرة لا تظهر في الـ selector: مثلا recordedTelemetryTrajectory
  يظهر فقط عند وجود MCAP/HIL/flight log.
- كل طبقة تحمل اسمها الصريح من جدول 6.5 ولونا/مفتاحا مميزا في legend، دون
  خلط لفظي بين reference/baseline/nominal/actual.
- اختيار المرجع وحالة الإظهار حالة عرض فقط: لا تؤثر على تشغيل المحاكاة ولا
  firmware ولا اختيار الخوارزميات (يتسق مع قرار F والعزل design-only).
```

أي أن `referenceTrajectory` التلقائي القديم يصبح: **مجموعة طبقات مسمّاة، يختار
المستخدم منها مرجع المقارنة ويستعرض ما يشاء منها معا**.

### 6.6 تعديل أسماء GNC الحالية

التغيير اللاحق في الكود يجب أن يفصل الأسماء:

```text
referenceTrajectory        → noControlBaselineTrajectory
referenceLabel             → noControlBaselineLabel
REFERENCE_LABEL_SIM_NAKED  → NO_CONTROL_BASELINE_LABEL
```

ثم يضاف:

```text
missionNominalTrajectory
missionNominalLabel
missionNominalStale
```

إذا كان تغيير الأسماء دفعة واحدة كبيرا، يمكن أن تبقى المتغيرات القديمة داخليا مؤقتا، لكن الواجهة والـ Meaning Contract يجب أن يعرضا المعنى الصحيح.

### 6.7 اختيار طريقة التخطيط

واجهة تخطيط المهمة يجب أن تملك اختيارا واضحا لطريقة التخطيط، لا أسماء مبهمة:

```text
trajectory.plannerMethod = "gravity_turn" | "mpc_optimized"
```

المسارات المقبولة:

| plannerMethod | endpoint / backend | semantic_role |
|---|---|---|
| `gravity_turn` | `POST /api/mission/nominal-trajectory` | `gravityTurnNominalTrajectory` |
| `mpc_optimized` | `POST /api/mission/optimized-trajectory` أو نفس endpoint مع method صريح | `mpcOptimizedNominalTrajectory` |

لا يجوز أن يقرر frontend وحده أن مسار MPC موجود. يجب أن يأتي من backend response يحمل:

```text
planner_method
runtime_role
semantic_role
solver_hash
meaning_contract
```

### 6.8 MPC planner لا يغير التحكم تلقائيا

عندما يرجع MPC planner اقتراحات:

```text
guidance_program_candidate
flight_phase_schedule_candidate
controller_family_candidate
```

تبقى هذه الاقتراحات read-only داخل تخطيط المهمة. لا يكتب المخطط مباشرة في:

```text
selected_guidance_algorithm
selected_control_algorithm
firmware_payload
board profile
```

التحويل من اقتراح إلى اختيار فعلي يحتاج مسارا آخر:

```text
user accepts suggestion
backend validates compatibility
audit row is written
MissionDraft mutates
UI reloads confirmed state
```

وهذا يخضع لـ Rule #3 لأن اختيار خوارزمية التوجيه/التحكم DAL ≥ B.

### 6.9 تدقيق جاهزية التنفيذ عبر الطبقات

فحص الطبقات الحالية كشف أن تنفيذ الخطة لا يجب أن يكون "استبدال دالة رسم" فقط. توجد عقود حية تستهلك ناتج Page 2.6 اليوم، وإذا كُسرت فستظهر أخطاء في Stage 4 أو firmware build.

| الطبقة | الموجود الآن | خطر الكسر | المطلوب قبل التنفيذ |
|---|---|---|---|
| UI Page 2.6 | `Page26Trajectory.vue` يكتب `trajectory.selectedShape / solverHash / selectedSolution / inputsFingerprint` | حذف `selectedSolution` يكسر handoff إلى Stage 4 | إبقاء الحقول القديمة أو توفير حقل بديل مكافئ قبل الحذف |
| MissionMap | `MissionMap.vue` يرسم من `solver.lastSolveResponse.solutions` عبر `sampleBallisticArc` | إزالة الرسم بلا source جديد تجعل الخريطة بلا مسار وقد تكسر اختبارات الرسم | إضافة source مستقل لـ `missionNominalTrajectory` ثم تعطيل القوس القديم |
| Stage 4 run | `useSimStore` يقرأ `trajectory.selectedSolution.launch.{pitch,azimuth,initial_speed}` | المسار الاسمي الجديد قد لا يوجه run launch state | تعريف `nominalLaunch` أو adapter يحافظ على نفس launch handoff |
| MissionDraft server | `missions_inner_types.TrajectoryDict` يرفض أي key غير معروف | frontend لا يستطيع حفظ `plannerMethod` أو hashes الجديدة | تحديث `TrajectoryDict` واختباراته قبل كتابة UI لهذه الحقول |
| Backend mission API | `MissionSolveResponse` يرجع KPIs وlaunch فقط، بلا samples | الخريطة لا تملك data contract للمسار الجديد | إضافة `NominalTrajectoryRequest/Response` أو توسعة محافظة لا تكسر `/mission/solve` |
| Launch modes | `/api/mission/solve` الحالي لا يحمل `launchMode / launcher_config` بينما Stage 4 يحملها | التخطيط الاسمي قد يختلف عن التشغيل في air/ship/canister launch | دعم launch modes صراحة في request أو رفض غير المدعوم بـ 422 واضح |
| Core C++ mission | `targeting_solver/trajectory_designer` design-only ويعتمدان Lambert/KPIs | لا توجد sample trajectory struct أو generator | إضافة module design-only منفصل، لا خلطه مع flight-essential types إلا بعقد واضح |
| Core build split | `jihad_core_flight` يحمل LMPC/NMPC controllers، و`jihad_core_design` يحمل mission solvers الحالية | إضافة planner في flight library تجعل أداة تصميم ثقيلة تدخل مسار البورد | `mpc_trajectory_planner` يدخل `jihad_core_design` فقط أو server-only، مع gate يثبت عدم وجوده في `jihad_core_flight` |
| Math solvers | `solve_box_qp` ADMM box-QP، و`scipy` موجود كاعتماد عام، و`CasADi/IPOPT` سيضاف لمحرك التخطيط | استخدام `box_qp` أو `scipy.optimize` كمحرك أساسي يوهم أن لدينا optimal-control MPC كامل | `mpc_optimized` v1 يستخدم `CasADi + IPOPT` فقط كمحرك optimal-control؛ لا ادعاء NMPC كامل قبل constraints report |
| Pybind | mission bindings تعرض solvers الحالية فقط | endpoint جديد لن يصل إلى C++ generator | إضافة bindings للـ nominal planner أو تنفيذ planner في server مع tests |
| MPC solver backend | `scipy` موجود حاليا في Python requirements، و`CasADi/IPOPT` غير مضاف بعد | استخدام `scipy.optimize` وحده يحول MPC إلى optimizer عام/prototype، لا optimal-control MPC حقيقي | إضافة `CasADi + IPOPT` كاعتماد صريح لـ `mpc_optimized` v1، ومنع SciPy كـ backend أساسي. SciPy يبقى مسموحا فقط كمساعد عددي/اختبارات |
| MPC control | `linear_mpc_controller` و`nonlinear_mpc_controller` موجودان كـ `flight_optional` controllers | اسم MPC في التخطيط قد يفعّل control IDs أو manifests خطأ | استخدام IDs منفصلة: `mpc_optimized` planner method لا `linear-mpc/nonlinear-mpc` |
| Control preview | `/api/controls/preview/mpc` و`MpcTuningPane` يخصان ضبط التحكم | الواجهة قد تخلط tuning لمتحكم LMPC مع weights لمسار mission | صفحة التخطيط تملك `MpcTrajectoryPlannerConfig` مستقل، ولا تعيد استخدام control tuning pane |
| Board/profile | compatibility الحالية تخص خوارزميات التحكم، لا التخطيط | board gate قد يمنع planner أو يسمح بتطبيق اقتراح تحكم خطأ | فصل board gate: التخطيط design-only مسموح؛ apply suggestion يخضع لـ profile |
| SRS | يوجد SR-CTL-MPC للـ controllers ولا يوجد SR لمسار اسمي sampled أو MPC planner | تنفيذ بلا SR جديد يجعل التحقق يختلط مع متطلبات التحكم | إضافة SR-MIS-NOMINAL-TRAJ وSR-MIS-MPC-PLAN قبل الكود |
| Long-running solve | endpoints الحالية غالبا stateless/sync | MPC قد يتجاوز زمن HTTP المريح أو يحتاج cancel/progress | إما sync bounded timeout لأول نسخة، أو job API: start/status/cancel مع audit وفشل صريح |
| Flight packages | `FlightGncPackage` يحمل اختيار GNC المؤهل، و`OperationalMissionPackage` يحمل المهمة التشغيلية من GCS | رسم المسار الاسمي لا يملك سلطة تعديل أي منهما | Solve/Draw trajectory ممنوع أن يغير signed GNC أو execution أو operational-mission payloads |

### 6.10 المتطلبات الأولية قبل التنفيذ

هذه المتطلبات يجب أن تسبق التنفيذ الفعلي حتى لا ينكسر النظام:

1. **DTO parity أولا**: إضافة `NominalTrajectorySampleDTO`, `NominalTrajectoryRequest`, `NominalTrajectoryResponse`, `PlanningSuggestionDTO` في Python وTypeScript، مع اختبارات parity.
2. **TrajectoryDict migration**: تحديث `py_glue/m13_py/server/missions_inner_types.py::TrajectoryDict` ليسمح بالحقول الجديدة:

```text
plannerMethod
nominalTrajectoryHash
nominalSemanticRole
nominalRuntimeRole
nominalInputsFingerprint
nominalLaunch
suggestions
```

3. **Handoff preservation**: لا يحذف `selectedSolution.launch` حتى ينتقل `useSimStore` إلى قراءة `nominalLaunch` أو adapter مكافئ مثبت باختبار.
4. **Launch-mode contract**: `NominalTrajectoryRequest` يجب أن يحمل `launchMode` و`launchSetup`، أو يرفض modes غير المدعومة صراحة:

```text
ground supported
air / ship / canister unsupported -> HTTP 422 with explicit reason
```

5. **Separate planner store**: لا نعيد استخدام `lastSolveResponse.solutions` كمصدر الرسم الجديد. المطلوب state منفصل:

```text
lastNominalTrajectoryResponse
selectedPlannerMethod
nominalTrajectoryStale
nominalTrajectoryError
```

6. **No frontend approximation**: لا يركب frontend samples من KPIs أو apogee. كل samples تأتي من backend response.
7. **Design-only core files**: أي C++ جديد للتخطيط يكون مصنفا `CATEGORY: design_only` وله `.deps.yaml` مناسب، ولا يدخل dependency resolver الخاص ببناء firmware.
8. **MPC planner ID separation**: ممنوع استخدام `linear-mpc`, `nonlinear-mpc`, `lmpc`, أو `nmpc` كـ `plannerMethod`. هذه IDs تخص التحكم أو التوافق، لا التخطيط.
9. **Suggestion apply path مؤجل**: لا يوجد زر apply للتوجيه/التحكم ضمن أول تنفيذ. إن أضيف لاحقا، فهو endpoint مستقل مع validate → audit → mutation.
10. **Cache أو recompute deterministic**: GNC Live Lab إما يعيد طلب نفس endpoint بنفس fingerprint، أو يقرأ cache موقعة/hashable. لا يعتمد على state عابر في صفحة التخطيط فقط.
11. **SRS قبل الكود**: إضافة متطلبات جديدة قبل التنفيذ:

```text
SR-MIS-NOMINAL-TRAJ-001: backend returns sampled nominal trajectory with meaning contract.
SR-MIS-MPC-PLAN-001: mpc_optimized solves offline trajectory optimization and returns optimizer report.
SR-MIS-MPC-PLAN-002: planner suggestions are read-only and cannot mutate guidance/control state.
SR-MIS-MPC-PLAN-003: plannerMethod ids are disjoint from control backend ids.
```

12. **MPC solver backend decision — محسوم 2026-06-10**: قرار v1 هو CasADi/IPOPT، وليس SciPy عام ولا C++ أولي:

```text
backend = Python/server optimal-control optimizer
solver_stack = CasADi + IPOPT
formulation = direct multiple-shooting أو direct collocation OCP
runtime_role = design_only_ground_optimizer
execution_model = async job API with polling/cancel/timeout

forbidden_primary_backend = scipy.optimize
deferred_backend_options = acados real-time/embedded evaluation, C++ design_only SCP
```

`scipy.optimize` لا يكفي كـ `mpc_optimized` backend لأنه optimizer عام وليس صياغة optimal-control/MPC كاملة. يسمح لـ SciPy فقط كأداة مساعدة عددية أو baseline اختباري، لا كمحرك الحل الأساسي.

`CasADi/IPOPT` يجب أن يبقى server/design-only: لا يدخل `jihad_core_flight` ولا `embedded/runtime/CMakeLists.txt` ولا dependency resolver الخاص بالـ firmware. `acados` مؤجل إذا قررنا لاحقا MPC real-time/embedded أو accelerated، وليس جزءا من هذه الخطة v1.

13. **Optimizer report إلزامي**: response لا يكفي أن يحمل samples. يجب أن يحمل:

```text
status
iterations
runtime_ms
initial_cost
final_cost
max_constraint_violation
active_constraints
initial_guess_hash
solver_version
failure_reason
```

14. **UI config مستقل عن control MPC**: إضافة `MpcTrajectoryPlannerConfig` في Page 2.6 أو مكون جديد، وليس إعادة استخدام `MpcTuningPane` الخاص بالتحكم. الحقول الأولية تكون weights/limits عالية المستوى، لا matrices `Q/R` الخاصة بـ attitude controller.
15. **Async/cancel policy**: `mpc_optimized` يستخدم job API من البداية: start/status/cancel مع timeout و`optimizer_report`. لا يوجد مسار sync ثقيل لـ CasADi/IPOPT ولا زر Solve معلق بلا cancel أو progress. `gravity_turn` فقط يبقى synchronous لأنه سريع ومحدد.
16. **Payload invariance evidence**: إضافة اختبار snapshot يؤكد أن `serialize_params(...)` وmission payload لا يتغيران بعد تشغيل `mpc_optimized` ما لم يضغط المستخدم لاحقا apply عبر مسار مستقل.
17. **Suggestion schema conformance (قرار 2026-06-19)**: `guidance_program_candidate` و`flight_phase_schedule_candidate` يجب أن يطابقا عقد `guidance_program` القائم (القسم 5.6.1): خطوات ≤ `MAX_GUIDANCE_SEGMENTS = 16`، كل خطوة `{guidance_law_id, guard, guard_value}`، آخر خطوة `immediate`/`manual`، `guard_value` للمراحل من القائمة المغلقة `FlightPhase` (0–14)، و`guidance_law_id` من كتالوج القوانين المعروف. `phase_hint` في samples من نفس القائمة المغلقة. اقتراح يخالف العقد يُعلَّم `schedule_contract_invalid` في `optimizer_report` ولا يُعرض كاقتراح قابل للقبول. القبول الفعلي (الجلسة 11) يعيد فحص نفس العقد قبل الكتابة في `MissionDraft`.

---

## 7. الجلسات التنفيذية المتتالية

### الجلسة 1 — حواجز الجاهزية قبل أي تطوير

- تحديث `TrajectoryDict` server-side قبل أي كتابة UI للحقول الجديدة.
- إضافة DTOs وTS types واختبارات parity.
- إضافة SRs الجديدة الخاصة بـ nominal trajectory وMPC planner قبل implementation.
- إضافة negative tests لرفض `plannerMethod="linear-mpc"` و`"nonlinear-mpc"` و`"lmpc"` و`"nmpc"` كطرق تخطيط.
- إضافة tests تثبت أن Solve/Draw trajectory لا يغير `selected_control_algorithm` ولا payload.
- إضافة dependency-resolver guard وCMake/source-set guard لمنع تسرب planner إلى `jihad_core_flight`.
- إضافة launch-mode test يعيد 422 للـ mode غير المدعوم.
- إضافة UI test يثبت أن إعدادات MPC التخطيطي مستقلة عن `MpcTuningPane`.

### الجلسة 2 — تصحيح المعنى في الواجهة الحالية

- إزالة/تعطيل القوس البارابولي كمسار مرئي رئيسي.
- منع `sampleBallisticArc` كرسم رئيسي أو fallback.
- منع استخدام تسمية `reference` للقوس غير الواقعي.
- تثبيت اختبار Rule #102 لمنع أي تسمية توحي بمعنى غير صحيح.

### الجلسة 3 — عقد backend للمسار الاسمي

- تعريف `NominalTrajectoryRequest/Response`.
- إضافة Meaning Contract داخل schema/response.
- إضافة endpoint حقيقي غير صوري.
- تمرير `plannerMethod` و`launchMode/launchSetup` بعقد واضح أو 422 صريح.
- إبقاء `/api/mission/solve` القديم متوافقا مؤقتا حتى اكتمال الهجرة.

### الجلسة 4 — مولد المسار الاسمي (gravity-turn)

- إضافة مولد 3DOF point-mass.
- تطبيق pitch-over ثم zero-angle-of-attack gravity turn.
- إرجاع samples + KPIs + constraints report.
- تغطية اختبار تثبت تغيّر المسار عند تغيّر `rocket_model_id` أو pitch-over.

### الجلسة 5 — الرسم في الخريطة وتخزين خفيف

- `MissionMap` يرسم من `trajectory.samples` القادمة من backend.
- لا fallback تقريبي عند غياب samples؛ تظهر حالة فارغة صريحة.
- حفظ hash/summary/launch handoff فقط داخل `MissionDraft.trajectory` بدون عينات كبيرة.
- الحفاظ على توافق `TrajectoryShapeSelector` و`MissionKpiStrip` أثناء الهجرة.

### الجلسة 6 — طبقات المقارنة في GNC Live Lab

- الإبقاء على `noControlBaselineTrajectory`.
- إضافة `missionNominalTrajectory` كطبقة مستقلة.
- عرض الخطوط الثلاثة عند توفرها: no-control baseline / mission nominal / current closed-loop.
- منع الخلط اللفظي بين `reference` و`actual` و`nominal`.

### الجلسة 7 — البصمة ووسم التقادم

- تعريف fingerprint كامل للمسار الاسمي.
- وسم المسار `stale` عند تغير مدخلات التخطيط.
- فرض إعادة التوليد في واجهة التخطيط.
- إخفاء/وسم `missionNominalTrajectory` في GNC Live Lab عند التقادم.

### الجلسة 8 — مخطط المسار المحسن (MPC) كأداة تصميم

- إضافة `plannerMethod = "mpc_optimized"` كطريقة تخطيط فقط.
- استخدام `gravityTurnNominalTrajectory` كبداية حساب.
- تنفيذ backend التخطيط المحسن بـ `CasADi + IPOPT` كـ Python/server optimal-control OCP، وليس `scipy.optimize`.
- إنتاج `mpcOptimizedNominalTrajectory` + `optimizer_report` + `suggestions` بنمط read-only.
- منع أي تغيير تلقائي على `selected_control_algorithm` أو `selected_guidance_algorithm`.
- منع أي fallback مرسوم عند الفشل، مع فشل صريح واضح.
- تشغيل solver عبر job API مع polling/cancel/timeout من أول نسخة.

### الجلسة 9 — واجهة إعدادات وتحليلات MPC التخطيطي

- إضافة واجهة مستقلة لإعدادات التخطيط المحسن (weights/limits) دون إعادة استخدام واجهة ضبط متحكم الطيران.
- عرض حالة الحل، سبب الفشل، القيود النشطة، زمن التنفيذ، وحالة التقادم.
- عدم إظهار زر `Apply` في النسخة الأولى.

### الجلسة 10 — إغلاق التنفيذ والتحقق النهائي

- تشغيل حزمة الاختبارات المطلوبة عبر backend/UI/integration.
- إثبات عدم تغيّر `params payload` و`mission payload` نتيجة Solve/Draw.
- تثبيت معايير القبول الخاصة بالمعنى، التوافق، وعدم خلط التخطيط بالتحكم.

### الجلسة 11 — (مؤجلة) قبول الاقتراحات كمسار مستقل

- هذه الجلسة مؤجلة لما بعد إغلاق النسخة الأساسية.
- التحويل من suggestion إلى اختيار فعلي يتم فقط عبر endpoint مستقل: validate → audit → mutation.
- **تذكير للوكيل:** قبل بدء هذه الجلسة، يجب مناقشة قرار التفعيل مع المستخدم والحصول على موافقته.

---

## 8. الاختبارات المطلوبة

### 8.1 اختبارات المعنى

- القوس الحالي لا يظهر باسم `reference`.
- `gravityTurnNominalTrajectory` يملك Meaning Contract.
- `actualClosedLoopTrajectory` لا يظهر إلا من run مغلق.

### 8.2 اختبارات backend

- endpoint يرفض طلبا بلا rocket/launch/target.
- endpoint يرجع samples غير فارغة.
- samples تبدأ قرب launch site وتنتهي باتجاه target/aim point.
- بعد pitch-over تكون `abs(alpha_ref_rad)` داخل حد صغير معلن.
- constraint violation يظهر في report.

### 8.3 اختبارات الواجهة

- عند وجود samples، الخريطة ترسم `gravityTurnNominalTrajectory`.
- عند غياب backend response، لا يظهر أي قوس بالستي؛ تظهر حالة فارغة/تحذير.
- الخريطة لا تستدعي `sampleBallisticArc` للرسم الرئيسي ولا fallback.
- تغيير الهدف يجعل المسار stale.
- تغيير الصاروخ يجعل المسار stale.
- GNC Live Lab يعرض no-control baseline كطبقة منفصلة عن mission nominal.
- GNC Live Lab لا يستبدل no-control baseline بالمسار الاسمي.
- عند وجود `gravityTurnNominalTrajectory` غير stale، يظهر خط mission nominal بجانب current closed-loop.
- (نموذج التفاعل 6.5.1) المستخدم يستطيع إظهار أكثر من طبقة في وقت واحد عبر toggles.
- (نموذج التفاعل 6.5.1) المستخدم يختار مرجع المقارنة النشط صراحة؛ لا يُفرض no-control baseline تلقائيا كمرجع خفي.
- طبقة `missionNominalTrajectory` المتقادمة (stale) لا يمكن اختيارها كمرجع نشط، أو تُعرض موسومة stale.
- طبقة غير متوفرة (مثلا telemetry بلا log) لا تظهر في selector المرجع.
- تغيير اختيار المرجع أو حالة الإظهار لا يعيد تشغيل المحاكاة ولا يغير firmware/اختيار الخوارزميات.

### 8.4 اختبارات عدم الادعاء الزائد

- لا توجد labels مثل "real trajectory" قبل Stage 4 run.
- لا توجد labels مثل "guidance reference" إلا إذا كان المسار مستخدما فعلا في guidance.
- لا يظهر no-control baseline باسم `reference` إذا كان السياق يوحي بأنه مرجع التوجيه.

### 8.5 اختبارات MPC التخطيطي

- اختيار `plannerMethod = "mpc_optimized"` يستدعي backend planner، لا frontend approximation.
- اختيار `plannerMethod = "linear-mpc"` و`"nonlinear-mpc"` و`"lmpc"` و`"nmpc"` يرفض 422 كطرق تخطيط.
- response يحمل `semantic_role = "mpcOptimizedNominalTrajectory"`.
- response يحمل `runtime_role = "design_only_ground_optimizer"`.
- response يحمل `solver_backend = "casadi_ipopt"` أو قيمة canonical مكافئة موثقة.
- response يحمل `optimizer_report` حتى عند الفشل.
- `optimizer_report.initial_guess_hash` يساوي hash مسار `gravity_turn` المستخدم كبداية.
- لا يوجد path يقبل `scipy.optimize` كمحرك أساسي لـ `mpc_optimized`; إن استخدم SciPy في helper أو baseline يجب أن يظهر كـ auxiliary لا `solver_backend`.
- تغيير optimizer weights يغير `optimizer_weights_hash` وstaleness fingerprint.
- solver failure يعرض failure صريحا ولا يرسم `sampleBallisticArc`.
- CasADi job cancellation/timeout يترك `optimizer_report.status` صريحا مثل `cancelled` أو `timeout` ولا يغير mission state.
- تغيير cost/constraints في request يغير المسار أو يغير constraints report.
- `guidanceAndControlSuggestion.apply_mode = "suggestion_only"`.
- وجود `controller_family_candidate` لا يغير `selected_control_algorithm`.
- وجود `guidance_program_candidate` لا يغير `selected_guidance_algorithm`.
- `guidance_program_candidate` يحترم `MAX_GUIDANCE_SEGMENTS = 16`؛ اقتراح بأكثر من 16 خطوة يُعلَّم `schedule_contract_invalid` ولا يُعرض قابلا للقبول.
- آخر خطوة في `guidance_program_candidate` تكون `immediate`/`manual`؛ اقتراح بآخر خطوة لها شرط خروج يُرفض كـ `schedule_contract_invalid`.
- `guard_value` لمرحلة طيران ضمن القائمة المغلقة `FlightPhase` (0–14)؛ رقم خارجها يُرفض.
- `phase_hint` في كل sample قيمة من `FlightPhaseName` المغلقة، لا تسمية مخترعة.
- `guidance_law_id` في الاقتراح من كتالوج قوانين التوجيه المعروف؛ id مجهول يُرفض.
- UI لا يعرض `MpcTuningPane` في صفحة التخطيط، ولا يكتب `lmpc_*` عند تشغيل planner.
- لا يحدث firmware payload mutation بسبب Solve/Draw trajectory.
- إذا كان board/profile لا يسمح بمتحكم MPC، يبقى اقتراح التحكم موسوما أو مرفوضا عند apply، لكن المسار التصميمي يمكن عرضه كتحليل.
- إذا كان planner C++، يفشل test إذا ظهر `mpc_trajectory_planner.cpp` داخل `jihad_core_flight` أو ARM firmware source set.

### 8.6 اختبارات عدم كسر الطبقات الحالية

- `Page26Trajectory.vue` يستطيع حفظ `plannerMethod` والحقول الجديدة بعد تحديث `TrajectoryDict`.
- server يرفض unknown trajectory inner keys، ويقبل keys الجديدة المتفق عليها فقط.
- `useSimStore` يستمر في استخدام `selectedSolution.launch` إلى أن يتوفر `nominalLaunch`.
- عند توفر `nominalLaunch`، Stage 4 يستخدمه فقط إذا كان fingerprint fresh وsemantic role صحيحا.
- `/api/mission/solve` القديم يبقى متوافقا مع `TrajectoryShapeSelector` و`MissionKpiStrip` إلى أن تتم الهجرة.
- `MissionMap` لا يرسم أي polyline عند غياب `samples`.
- `sampleBallisticArc` يمكن أن يبقى كhelper غير مستخدم، لكن test يثبت أنه لا يستدعى من مسار المهمة الرئيسي.
- `missionDraftToSolveRequest` أو request الجديد يدخل `launchMode/launchSetup` في fingerprint أو يرفض mode غير المدعوم.
- `burn._build_params_payload` و`_mission_file_writer.serialize_mission_payload` لا يتغير خرجهما عند مجرد حل/رسم مسار.
- `tools/dependency_resolver.py` لا يرى `mpc_optimized` كخوارزمية flight أو controller manifest.
- `_GNC_ID_TO_MANIFEST` و`CONTROL_BACKEND_FROM_ID` لا يحتويان `mpc_optimized`.
- `RUNNABLE_CONTROL_BACKENDS` لا يحتوي `mpc_optimized`.
- `algorithmCompatibility.ts` لا يستخدم planner method لتقرير توافق التحكم.

---

## 9. معايير القبول

تعتبر هذه الخطة مغلقة عندما:

1. يوجد endpoint backend يولد `gravityTurnNominalTrajectory` من mission inputs.
2. المخرج يحتوي samples، KPIs، constraints report، وMeaning Contract.
3. الخريطة ترسم samples الحقيقية بدلا من القوس البارابولي.
4. القوس البارابولي القديم محذوف من السطح المرئي بالكامل.
5. لا يوجد `lambertBallisticScreen` أو أي فحص Lambert مرسوم كمسار على الخريطة.
6. الواجهة تفرق بين nominal / no-control baseline / closed-loop / telemetry.
7. يوجد اختبار يثبت أن تغيير الصاروخ أو pitch-over يغير المسار الاسمي.
8. يوجد اختبار يثبت أن المسار يصبح stale عند تغير input upstream.
9. لا يوجد اسم `referenceTrajectory` لمسار لا يستهلكه التوجيه فعلا.
10. GNC Live Lab يحتفظ بخط `noControlBaselineTrajectory` ويضيف خط `missionNominalTrajectory` عندما يتوفر، ولا يخلط بينهما.
11. المقارنة في GNC تعرض بوضوح: baseline بلا تحكم، nominal مخطط، current مغلق الحلقة.
12. واجهة تخطيط المهمة تفرق بين `gravity_turn` و `mpc_optimized` كطريقتي تخطيط، لا كطريقتي تحكم.
13. `mpc_optimized` ينتج `mpcOptimizedNominalTrajectory` كمسار design-only من backend.
14. مخرجات MPC التخطيطي تتضمن suggestions للتوجيه/المراحل/التحكم، لكنها لا تطبق تلقائيا.
15. لا يؤدي رسم أو حل مسار MPC إلى اختيار MPC كمتحكم، ولا إلى تغيير firmware payload.
16. أي قبول لاحق لاقتراح توجيه/تحكم يمر عبر backend validation وaudit وstate mutation مستقل.
17. `TrajectoryDict` وTS types محدثة قبل أن تكتب الواجهة أي key جديد في `MissionDraft.trajectory`.
18. Stage 4 launch handoff لا ينكسر: إما `selectedSolution.launch` باق، أو `nominalLaunch` مثبت باختبار fresh/stale.
19. `launchMode/launchSetup` داخل عقد التخطيط أو يوجد 422 واضح لكل mode غير مدعوم.
20. `mpc_optimized` لا يظهر في `CONTROL_BACKEND_FROM_ID` ولا في locked algorithms ولا في firmware dependency resolver.
21. تشغيل Solve/Draw trajectory لا يغير mission lock ولا params payload ولا mission payload.
22. GNC Live Lab يستطيع إعادة بناء `missionNominalTrajectory` بعد reload عبر endpoint/fingerprint، لا عبر ذاكرة صفحة Page 2.6 فقط.
23. توجد SRs مستقلة لمخطط المسار الاسمي ومخطط MPC، ولا يعتمد التنفيذ على SR-CTL-MPC الخاصة بمتحكمات attitude.
24. `mpc_optimized` يملك solver backend معلنا ومختبرا: `CasADi + IPOPT` كـ Python/server optimal-control backend، وليس controller backend ولا `scipy.optimize`.
25. response يحتوي `optimizer_report` كامل: status/iterations/runtime/costs/constraint violations/failure reason.
26. واجهة MPC التخطيطي تعرض weights/constraints الخاصة بالمسار، ولا تعيد استخدام `MpcTuningPane` أو حقول `lmpc_*`.
27. لا تخزن الواجهة samples الكبيرة في `MissionDraft.trajectory`; التخزين مقتصر على hash/summary/launch/suggestions.
28. `mpc_optimized` يستخدم job API مع timeout/cancel/progress أو polling، ولا يبقى UI في حالة pending صامتة.
29. إذا فشل `gravity_turn` initial guess، لا يبدأ MPC من guess وهمي ولا يرسم مسارا؛ يرجع فشل صريح.
30. لا يدخل `CasADi/IPOPT` ولا أي planner dependency إلى `jihad_core_flight` أو ARM firmware source set.
31. dependency الثقيل المسموح لهذه الخطة هو `CasADi/IPOPT` بقرار 2026-06-10. `SciPy` ليس backend أساسيا لـ `mpc_optimized`، و`acados` / C++ SCP مؤجلان حتى قرار لاحق.
32. `guidance_program_candidate` و`flight_phase_schedule_candidate` يطابقان عقد `guidance_program` القائم (≤ 16 خطوة، خطوة `{guidance_law_id, guard, guard_value}`، آخر خطوة `immediate`/`manual`، `guard_value` و`phase_hint` من القائمة المغلقة `FlightPhase` 0–14، `guidance_law_id` من الكتالوج المعروف). اقتراح مخالف يُعلَّم `schedule_contract_invalid` ولا يُعرض قابلا للقبول، والقبول الفعلي (الجلسة 11) يعيد فحص نفس العقد. الاقتراح المقبول يملأ نفس محرّر `GncGuidanceCard.vue` segments ولا يفتح بنية توجيه موازية.
33. GNC Live Lab يتيح للمستخدم: (أ) عرض عدة طبقات مسار في وقت واحد عبر toggles، و(ب) اختيار مرجع المقارنة النشط صراحة بدل الفرض التلقائي لـ no-control baseline. الطبقة stale أو غير المتوفرة لا تُختار كمرجع، واختيار المرجع/الإظهار حالة عرض فقط لا تمسّ التشغيل (القسم 6.5.1).

---

## 10. الجلسات المؤجلة للقرارات (جلسات نقاش قبل التنفيذ)

هذه الجلسات ليست تنفيذية الآن. كل جلسة منها تبدأ بنقاش مباشر بين الوكيل والمستخدم ثم تثبيت قرار مكتوب قبل أي تطوير.

### جلسة قرار A — شكل خدمات التخطيط — محسومة 2026-06-19

- **القرار:** `gravity_turn` يعيش في **endpoint مستقل** `POST /api/mission/nominal-trajectory`، وليس مدمجا في `/api/mission/solve`.
- **السبب:** الخيار المدمج يخاطر بكسر العقد الحسّاس الحالي في `Page26Trajectory.vue` (`selectedSolution` + `inputsFingerprint`) والذي يقرأه Stage 4 عبر `selectedSolution.launch`. الـ endpoint المستقل يسمح بإضافة state منفصل في الـ store (`lastNominalTrajectoryResponse` / `nominalTrajectoryStale`) دون لمس منطق الحل القائم، ويتماشى مع endpoint الـ MPC المستقبلي `POST /api/mission/optimized-trajectory`.
- **النتيجة على الواجهة:** `runSolve()` الحالي يبقى كما هو؛ يضاف نداء منفصل لجلب المسار الاسمي. لا توسعة لـ response الـ solve.
- `/api/mission/solve` يبقى متوافقا مؤقتا حتى اكتمال الهجرة (متوافق مع معيار القبول #5 في الجلسة 3).
- **ثبات الأثر:** قرار B (التخزين) و G (ربط handoff) لا يزالان مفتوحين ولا يتأثران بهذا القرار.

### جلسة قرار B — التخزين وإعادة البناء — محسومة 2026-06-19

**القرار:** التخزين الخفيف + backend cache by-hash + إعادة الطلب بالـ fingerprint.

```text
MissionDraft.trajectory  →  hash + summary + launch فقط (لا samples كبيرة)
samples الفعلية          →  backend cache مفهرس بالـ trajectory hash/fingerprint
GNC Live Lab             →  يطلب بالـ hash/fingerprint من endpoint، لا يقرأ ذاكرة Page 2.6
```

- **السبب:** نفس المسار يُولَّد في Page 2.6 ويُستهلك في GNC Live Lab كطبقة
  `missionNominalTrajectory`. التخزين الخفيف يبقي `MissionDraft` محمولا (معيار القبول
  #27)، والـ backend cache by-hash يضمن إعادة البناء بعد reload (معيار القبول #22)
  بدل الاعتماد على ذاكرة الصفحة العابرة.
- **يخدم MPC أيضا:** الـ MPC ثقيل الحساب (CasADi/IPOPT)، فإعادة الحساب عند كل عرض
  مكلفة؛ الـ cache by-hash يجعل العرض الثاني فوريا. (لهذا رُفض خيار recompute-only.)
- **خيار recompute-only مرفوض:** مقبول لـ `gravity_turn` السريع وحده لكنه ينهار مع
  MPC الثقيل، فلا يُعتمد كسياسة موحّدة.
- **خيار all-in-MissionDraft مرفوض:** يضخّم الدraft ويخالف #27، ويختفي عند reload
  فيكسر #22.
- **تذكير للوكيل:** السياسة معتمدة؛ تفاصيل مفتاح الـ cache وزمن انتهائه (TTL/eviction)
  تُحسم عند تنفيذ الجلسة 5، لكن جوهر "خفيف + backend by-hash + re-request" نهائي.

### جلسة قرار C — حدود النموذج في النسخة الأولى — محسومة 2026-06-19

محسومة حسب المراجع العالمية في ديناميكا الصعود (zero-lift / zero-angle-of-attack
gravity turn — Tewari *Atmospheric and Space Flight Dynamics*، Vinh *Optimal
Trajectories*، NASA ascent-guidance practice).

**1. الافتراض التعريفي:** `alpha_ref ≡ 0` هو تعريف المسار الاسمي نفسه؛ الجاذبية
وحدها تدير flight-path angle بعد pitch-over. "≈ 0" نطاق سماحية للتحقق، لا قيمة
تصميم حرة.

**2. القيد الحاكم الرئيسي = `q·α`** (الضغط الديناميكي × زاوية الهجوم، بوحدة
`Pa·rad`/`Pa·deg`): هذا هو المعيار الصناعي للحِمل الانحنائي أثناء max-Q، لا الزاوية
المجردة. يُحسب لكل sample ويُسجَّل في `constraints_report` مع حدّ معلن
`q_alpha_max`. تجاوزه = constraint violation صريح في التقرير.

**3. حدود `alpha_ref` (نطاقات صلاحية gravity-turn، بالإضافة إلى `q·α` لا بديلا عنه):**

```text
abs(alpha_ref) ≤ 5°   نطاق التحقق العام (validity band)
abs(alpha_ref) ≤ 2°   داخل منطقة max-Q (atmospheric)
تجاوز ذلك ⇒ المسار لم يعد gravity-turn اسميا ⇒ يُعلَّم/يُرفض، لا يُرسم قوس بديل
```

**4. أوضاع الإطلاق في v1: `ground` فقط.** الإطلاق الجوي/البحري/الحاوية يبدأ بشروط
ابتدائية غير صفرية (سرعة/ارتفاع/مسار) يحتاج نمذجة منفصلة خارج نموذج 3DOF البسيط،
فيُرفض صراحة:

```text
launchMode = ground            → supported
launchMode = air/ship/canister → HTTP 422 + سبب صريح (يتوافق مع معيار القبول #19)
```

**5. أثر على الاختبارات:** اختبار 8.2 ("بعد pitch-over abs(alpha_ref_rad) داخل حد
معلن") يستخدم الحدّين أعلاه؛ يضاف اختبار يثبت ظهور `q·α` و`q_alpha_max` في
`constraints_report` وأن تجاوزه يُعلَّم violation.

- **تذكير للوكيل:** القيم أعلاه معتمدة؛ لا تُعاد مناقشة حدّ `alpha`/`q·α` إلا بطلب
  صريح من المستخدم.

### جلسة قرار D — توقيت إدخال التخطيط المحسن — محسومة 2026-06-19

**القرار: نبدأ بالبسيط.** `gravity_turn` يُبنى ويُغلق أولا (الجلسات 4–7)، و
`mpc_optimized` مؤجَّل إلى الجلسة 8، لا يدخل v1 الأساسي.

- **السبب:** الخطة نفسها تجعل `gravity_turn` هو الـ `initial_guess` للـ MPC، فلا
  معنى لبناء MPC قبل أن يثبت الأساس. التأجيل يثبّت العقد + endpoint + الرسم +
  staleness أولا، ثم يضيف المحرّك الثقيل (CasADi/IPOPT) فوق أساس مختبَر. يطابق ترتيب
  الجلسات (4 لـ gravity-turn، 8 لـ MPC).
- **أول set من weights/constraints عند وصول الجلسة 8:** مجموعة صغيرة مضبوطة فقط،
  متسقة مع حدود قرار C:

```text
weights (v1 المصغّر):
  target_miss            ← الأساسي
  q_alpha_exposure       ← القيد الحاكم من قرار C
  control_smoothness     ← تنعيم alpha_ref

constraints (v1 المصغّر):
  q_alpha ≤ q_alpha_max  (الحاكم)
  max_g
  terminal target / miss bound
```

  بقية الأوزان (heating_exposure, terminal_energy_margin, phase_transition_smoothness
  المذكورة في 5.9) تبقى متاحة في الصياغة لكنها مؤجَّلة/مُعطَّلة افتراضيا في أول إصدار
  MPC حتى تثبت الصياغة المصغّرة.
- **تذكير للوكيل:** البدء بالبسيط نهائي؛ توسيع مجموعة الأوزان يُناقَش عند تنفيذ الجلسة
  8، لا قبلها.

### جلسة قرار E — محرك التحسين والبنية الحسابية — محسومة 2026-06-10

- القرار: `mpc_optimized` v1 يكون Python/server optimal-control backend باستخدام `CasADi + IPOPT`.
- `scipy.optimize` ممنوع كمحرك أساسي لأنه لا يكفي كـ MPC/optimal-control backend حقيقي؛ يسمح به فقط كمساعد عددي أو baseline اختباري.
- التنفيذ يكون job API مع polling/cancel/timeout، لا endpoint synchronous ثقيل.
- `acados` مؤجل لتقييم real-time/embedded MPC لاحق، وC++ design_only/SCP مؤجل حتى يثبت عقد المسألة في server backend.
- قبل بدء الجلسة 8 يجب تنفيذ dependency decision كـ SR/requirements/test contract، لا إعادة فتح سؤال SciPy/CasADi إلا بطلب صريح من المستخدم.

### جلسة قرار F — حدود البيانات وتجربة الاستخدام — محسومة 2026-06-19

**1. `sample_count` = حقل اختياري للمستخدم في Page 2.6** (لا رقم ثابت مدفون):

```text
default  = 256   (عند ترك الحقل فارغا — كافٍ لخط gravity-turn سلس على Cesium)
max      = 2000  (إدخال أكبر يُرفض/يُقصّ برسالة واضحة، حماية أداء Cesium والنقل)
min      = 32    (منع خط متكسّر بلا معنى)
```

- **يدخل في الـ fingerprint:** `sample_count` جزء من بصمة المسار الاسمي. تغييره يُبطل
  الـ cache (قرار B) ويفرض إعادة الجلب، حتى لا يعرض GNC Live Lab عددا قديما من النقاط
  بينما طلبت الصفحة عددا جديدا. (يتسق مع آلية staleness في الجلسة 7.)
- **بيانات عرض فقط:** `sample_count` لا يؤثر على أي مسار تشغيلي — لا تشغيل المحاكاة
  (Stage 4)، ولا firmware payload، ولا اختيار التحكم/التوجيه. يؤثر فقط على نعومة الرسم
  على الخريطة وحجم النقل الشبكي. (مضمون بمعايير القبول #20/#21 وطبيعة المسار
  design-only في قرار C.)

**2. عرض `guidanceAndControlSuggestion`:** للقراءة فقط، **بلا زر Apply** في v1،
موسومة صراحة "Suggested — not applied" مع `rationale`. لا أي إيحاء بصري بأنها مطبَّقة
على التحكم/التوجيه. القبول الفعلي مؤجَّل (الجلسة 11) عبر مسار validate→audit→mutation.

- **تذكير للوكيل:** الصيغة معتمدة؛ تفاصيل تخطيط الحقل/الرسالة تُضبط عند الجلسة 9.

### جلسة قرار G — ربط التخطيط بالتوجيه والهجرة المرحلية — نُقلت إلى خطة مستقبلية مستقلة 2026-06-19

هذا القرار **خرج من نطاق هذه الخطة** وأصبح خطة مستقبلية اختيارية قائمة بذاتها:

➡️ [`GUIDANCE_REFERENCE_TRACKING_FUTURE_PLAN.md`](./GUIDANCE_REFERENCE_TRACKING_FUTURE_PLAN.md)

- متى يربط `gravityTurnNominalTrajectory` فعليا بـ `guidanceReferenceTrajectory`؟
- هل نقل Stage 4 handoff إلى `nominalLaunch` يتم الآن أم في هجرة مستقلة؟

**الموقف المعتمد في v1:** المسار الاسمي يبقى **عرض/مقارنة design-only معزول** عن
التوجيه. الربط الفعلي (قانون `track_nominal` + تصدير صريح إلى `guidanceReferenceTrajectory`
+ هجرة `nominalLaunch`) **لا يبدأ إلا بعد إنجاز واختبار وإغلاق هذه الخطة بالكامل**
وبموافقة مستخدم صريحة، لأنه يكسر العزل عمدا ويدخل مجال DAL ≥ B (Rule #3). التفاصيل
الكاملة (المعمارية، الجلسات، الاختبارات، معايير القبول) في الخطة المستقبلية المرتبطة.

---

## 11. الخلاصة

الاتجاه المعتمد:

```text
الحالي:
Legacy Lambert KPIs + parabolic visual arc — يزال من الواجهة

المطلوب:
gravity-turn nominal trajectory samples from backend
MPC optimized nominal trajectory as CasADi/IPOPT design-only ground planner
```

وبالتالي:

```text
ballisticPlanningPreview  =  legacy removed from UI
gravityTurnNominalTrajectory  =  nominal planning path
mpcTrajectoryPlanner  =  offline/design-only CasADi/IPOPT trajectory optimizer, not board controller
mpcOptimizedNominalTrajectory  =  optimized nominal planning path
guidanceAndControlSuggestion  =  read-only proposal, not applied state
actualClosedLoopTrajectory  =  Stage 4/6DOF result
noControlBaselineTrajectory  =  passive no-control comparison path
```

هذه الخطة مستقلة عن خطة توحيد مراحل الطيران وبرنامج التوجيه. رابطها معها لاحق فقط عندما نقرر كيف يتحول المسار الاسمي إلى مرجع يستهلكه برنامج التوجيه.
