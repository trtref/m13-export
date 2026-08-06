# خطة كبرى — ضمان تصميم GNC وتخليصه عبر الغلاف
# GNC Design Assurance & Clearance — Master Plan

> **الحالة**: 📐 مُقترَحة (proposed) — لم تُنفَّذ بعد. هذه الوثيقة **فهرس ومرجع** لسلسلة خطط الأطوار (`01`–`06`).
> **المُعرِّف المقترح للسلسلة**: `J-GNC-DESIGN-CLEARANCE`
> **التصنيف**: مزيج — أدوات التوصيف/التخليص `design_only`؛ النموذج الخطّي المشترك (control-oriented model) `flight_essential`. DAL B.
> **الفلسفة الحاكمة**: **انقلاب الاتجاه** — من «اختر متحكماً ثم تحقّق» (pick-and-verify) إلى «صِف الهيكل ← اشتقّ عقد متطلبات ← بوّب القابلية ← ركّب لتحقيق العقد ← خلّص عبر الغلاف ← ثم اعتمد» (requirements-driven & cleared).
> **لا مرجع وحيد**: لا النظام القديم (`simulator_rajeh_v4`) ولا النظام الحالي هو المرجع. المرجع هو **منهج تصميم أنظمة التحكم الطيراني العالمي**: Garnell, Zarchan, Blakelock, Stevens & Lewis؛ ومواصفات **MIL-F-9490D** (هوامش الاستقرار) و**MIL-HDBK-1797** (جودة القيادة)؛ ومنهج التخليص الحديث **COFCLUO / Optimization-Based Clearance of Flight Control Laws** (Springer LNCIS 416).

---

## 0. الملخّص التنفيذي | Executive Summary

النظام يملك **قِطَع** التوصيف والتحليل (trim, achievable-g, linearization, GM/PM, gain synthesis, 6-DOF campaign) لكنها **مبعثرة، غير مرتّبة، وغير بوّابة**. الناقص ليس أداة جديدة، بل **العمود الفقري الإلزامي المرتّب** الذي يربطها في انضباط واحد اسمه عالمياً **Flight Control Law Design & Clearance**.

هذه الخطة تُدخِل ثلاث حلقات مفقودة كـ **مواطن من الدرجة الأولى (first-class artifacts)**:

1. **توصيف الهيكل** (`AirframeCharacterization`) — نتيجة حتمية تُشتق من المركبة الموقّعة عبر شبكة ظروف طيران.
2. **عقد متطلبات التحكم** (`ControlRequirementsContract`) — العقد الكمّي الذي يُقاس ضده كل من التركيب والتخليص (المفتاح المفقود كلياً اليوم).
3. **تقرير التخليص** (`ClearanceReport`) — إثبات أن الحلقة المغلقة تحقّق العقد في **أسوأ حالة عبر الغلاف** + **Monte-Carlo CEP**، لا في نقطة اسمية واحدة.

وتُدخِل **بوابة القابلية للطيران** (Flyability Gate) التي تسبق ضبط المتحكم وتمنع اعتماد توليفة هيكل/متحكم عاجزة قبل إهدار أي ضبط.

---

## 0.1 الثابت العازل — البناء الكامل بلا مساس بالـ GNC الحاليّ | The Isolation (Non-Intrusion) Invariant

> **قيد حاكم على كل الأطوار (0–5)**: تُبنى المنظومة **كاملةً** لكنها تبقى **معزولة تماماً عن الـ GNC الحاليّ** حتى تفعيل صريح لاحق. لا سطر في مسار التشغيل الحاليّ يتغيّر سلوكه.

### الاسم العالميّ لهذا النمط
- **Strangler Fig** (Fowler) — يُبنى البديل حول القائم ويُقتَطع التحويل تدريجياً، لا استبدال دفعة واحدة.
- **Shadow Mode / Parallel Run** — المنظومة الجديدة **تحسب بالتوازي وتراقب، ولا تتصرّف**؛ مخرجاتها للتحقّق قبل منحها السلطة.
- **Dark Launch / Feature Flag** (Fowler «Feature Toggles») — يُبنى خلف مفتاح، مُطفَأ افتراضاً.
- النظير في أنظمة التحكم الطيرانيّة: **قناة مراقِبة (monitor/observer channel)** تراقب قبل أن تُمنَح authority — passive-then-active.

### الثابت (بجملة)
> **«كل مخرجات ضمان التصميم على endpoints/أسطح/artifacts جديدة. المنظومة مراقِب read-only للمركبة/المهمة/GNC drafts. لا تعدّل مسار التشغيل، ولا مخرج `gain_synthesis`، ولا `RunRequest`، ولا سلوك `GncControlCard`. golden CSVs تبقى bit-exact (Rule #20). الإنفاذ (block/lock/422) خلف مفتاح تفعيل مُطفَأ افتراضاً.»**

### مفتاح التفعيل | The Activation Flag
`design_assurance_enforcement: "advisory" | "strict"` — **الافتراضيّ `advisory`**.

| الوضع | السلوك | الأثر على GNC الحاليّ |
|---|---|---|
| `advisory` (افتراضيّ) | يحسب التوصيف/العقد/القابلية/التخليص، **يعرضها + warnings اختيارية**، لا يمنع/يقفل/يرفض | **صفر** — الـ GNC يعمل كما هو bit-exact |
| `strict` (تفعيل لاحق مُتعمَّد) | البوابات تعضّ: flyability يمنع الضبط، synthesis يرفض، UI يقفل control | مقصود — release-gate فقط |

يُسجَّل `strict` كـ **دَين مؤجَّل** في `docs/system/MOCK_DEBT.yaml` (Rule #7) بـ `activation_session` صريح، فلا يُفعَّل صامتاً.

### تقنيتان تحقّقان العزل
1. **جديد-بجانب لا تعديل-في-المكان (new-alongside)**: بدل تعديل `synthesize_anchor`، نضيف wrapper `synthesize_to_contract` يستدعيه **كما هو** ويقيّم النتيجة استشارياً. الكاتلوج/الـ live GNC يبقى يستدعي الدالّة الأصليّة. `gnc_design_campaign` يُنتِج `ClearanceReport` **بالإضافة** لا **بدلاً**.
2. **verdict استشاريّ (shadow)**: flyability/clearance يُصدِران verdict يُعرَض (ويُسجَّل warning اختيارياً)، لا 422 ولا قفل — حتى قلب المفتاح.

### الضمانات (مربوطة بقواعدك)
- **حتميّة محفوظة (Rule #20)**: لا فرع في hot-path يقرأ المنظومة الجديدة ⇒ golden CSVs bit-identical؛ CI يثبت.
- **صفر انحدار (Rule #15)**: مخرج `gain_synthesis` + `RunRequest` + run path غير متغيّرة.
- **قابلة للإثبات معزولةً (Rule #5)**: لكل طور شريحة رأسيّة خضراء على أسطحه الخاصّة دون لمس القديم.
- **قابلة للعكس**: قلب المفتاح `advisory↔strict` بلا تغيير كود؛ الافتراضيّ = السلوك الحاليّ.
- **حقول wire إضافيّة فقط**: أي إضافة لـ `RunRequest`/الـ responses **اختياريّة (Optional)** بقيَم افتراضيّة، فالعملاء القدامى لا ينكسرون (نمط R7.34).

### الربط لاحقاً مشروط بالتحقّق | Validation-Gated Cutover

**الربط بالـ GNC ليس جزءاً من البناء — بل خطوة لاحقة مشروطة بإثبات صحّة المنظومة** (الطور 6 — `07_VALIDATION_AND_CUTOVER.md`). توقّعات المنظومة (flyability PASS/FAIL، clearance CLEARED/NOT) هي **PREDICTIONS**؛ في الفترة الاستشاريّة (shadow) تُجمَع **أدلّة مطابقة**: هل تطابق التوقّعات النتيجة الفعليّة في 6-DOF؟ فقط بعد **تقرير تحقّق مُوقَّع (صفر false-PASS)** يُقلَب `strict` ويُربَط العمود بمسار الـ GNC. الربط قابل للعكس (rollback = قلب المفتاح).

---

## 1. المشكلة (موثّقة على محورين) | The Gap

### 1.1 محور مسار العمل (البيانات → التحكم)

المسار الحالي يقفز من البيانات إلى التحكم، والتوصيف يظهر **نتيجةً** داخل مختبر التحكم لا **سبباً** يسبقه:

```
Vehicle → Mission → GNC Live-Lab (اختر متحكم + بطاقات تحليل بجانبه) → Simulate → Verify(نقطة اسمية)
                         ↑ لا Characterize / Require / Flyability-Gate بينها
```

| المرحلة العالمية | موضعها في الكود اليوم | الحالة | النقص |
|---|---|---|---|
| 1 · Trim + Linearize | `core_cpp/.../design/control_authority.*`, `py_glue/m13_py/server/local_plant_factory.py` | 🟡 كود لا مرحلة | يُحسب داخل بطاقات Live-Lab، لا يسبق التحكم |
| 2 · Flyability envelope | `n_max_achievable_g`, `ω_AF` | 🟡 عرض لا بوابة | `GncDesignEnvelopePanel` يعرض، لا يمنع |
| 3 · **Requirements contract** | ❌ لا شيء | ❌ غائب | لا عقد كمّي يُقاس ضده |
| 4 · Synthesis | `py_glue/m13_py/server/gain_synthesis.py` | 🟡 بلا عقد | يُحسّن إلى `_BW_FACTOR_CANDIDATES` داخلية |
| 5 · Scheduling | `gain_schedule_envelope.py`, `Page34bGainSchedule.vue` | ✅ | — |
| 6 · G&C tradeoff | `_warnings.collect_guidance_time_constant_warnings` | 🟡 stub | لا demanded-g مقابل achievable-g |
| 7 · Clearance | `tools/gnc_design_campaign.py`, Verify | 🟡 نقطة اسمية | لا worst-case غلافي + CEP احتمالي |

### 1.2 محور الواجهة

`web/src/views/stage3/GncFlowView.vue` لوحة **مسطّحة**: سكة أيقونات تختار قسماً واحداً؛ بطاقات التحليل (`GncStabilityMarginsCard`, `GncDesignEnvelopePanel`, `GncSensitivityCard`, `GncMonteCarloPanel`) **أقران** لأقسام الضبط (`GncControlCard`, `GncGuidanceCard`)، تُختار بأي ترتيب ولا تبوّب شيئاً. الفجوات: لا سطح توصيف/عقد بين المهمة والـ GNC، لا verdict قابلية واحد، أدوات `design-studio/` معزولة (Rule #106)، والتخليص اسمي لا غلافي.

---

## 2. البنية الهدف | Target Architecture (V-Model)

```mermaid
flowchart TD
    S0["Stage 0 · Aero/Mass/Propulsion DB<br/>(Vehicle موقّع)"] --> S1
    S1["Stage 1 · Trim + Linearization<br/>⟶ AirframeCharacterization: transfer functions + S&C derivatives"] --> S2
    S2["Stage 2 · Controllability / Flyability<br/>⟶ achievable-g, ω_AF, static margin, NMP zero"] --> S3
    S3["Stage 3 · ControlRequirementsContract<br/>⟶ BW·τ·GM≥6dB·PM≥45°·damping·demanded-g"] --> GATE
    GATE{"Flyability Gate<br/>يطير؟ PASS/MARGINAL/FAIL"} -->|PASS| S4
    GATE -->|FAIL| STOP["يُوقَف · fail-loud · لا ضبط"]
    S4["Stage 4 · Synthesis إلى العقد"] --> S5
    S5["Stage 5 · Gain Scheduling"] --> S6
    S6["Stage 6 · Guidance–Autopilot tradeoff<br/>τ_g ≥ k·τ_ap · demanded ≤ achievable"] --> S7
    S7["Stage 7 · Clearance<br/>⟶ ClearanceReport: worst-case + Monte-Carlo عبر الغلاف"] --> COMMIT["Control مُعتمَد → Lock → Burn"]
```

**السياق الأكبر (2-DOF)**: هذه الخطة تخصّ نصف **التغذية الراجعة (feedback / autopilot clearance)**. النصف الآخر — **التغذية الأمامية (feedforward / reference trajectory)** — يعيش في مسار `reference_trajectory.py` و`PLANS/GNC_TABULATED_PITCH_PROGRAM`. §6 يوضّح نقطة الدمج: **التخليص يتعقّب المسار المرجعي كهدف**.

---

## 3. النموذج الدلاليّ | Domain Model (SSOT — 3 artifacts)

التفصيل الكامل في `01_FOUNDATION_SSOT_ARTIFACTS.md`. الملخّص:

### 3.1 `AirframeCharacterization` (per signed vehicle)
مصدر الحقيقة الوحيد لخصائص التحكم الخطّية عبر الغلاف. يُشتق حتمياً (Rule #20) من المركبة الموقّعة، على شبكة `Mach × altitude × trim-g` **مُشتقّة** من عُقَد جداول الإيرو (لا literals — Rule #108/#111):
- `trim_alpha_rad[grid]`, `trim_delta_rad[grid]`
- linear model لكل نقطة: `omega_af`, `zeta_af`, `tau_af = 1/omega_af`, static margin, NMP zero (RHP)
- S&C derivatives: `cm_alpha, cm_delta, cm_q, cn_beta, clp, cll_delta`
- `n_max_achievable_g = min(aero, actuator, structural)` لكل نقطة
- `content_sha256` + provenance (vehicle hash + aero-table SHAs + build SHA — Rule #67)

### 3.2 `ControlRequirementsContract` (per vehicle/archetype) — **المفتاح**
العقد الكمّي الذي يُصمَّم إليه ويُخلَّص ضده. **كل حقل مُوسَّم بمصدره** (`mil_baseline | airframe_derived | operator_override`):
- `min_gain_margin_db` (≥ 6.0, MIL-F-9490D)
- `min_phase_margin_deg` (≥ 45.0, MIL-F-9490D)
- `required_closed_loop_bw_rad_s` (مُشتق: كسر من `omega_af`)
- `max_time_constant_s`, `target_damping`, `max_overshoot_pct`
- `mission_demanded_g` (من المهمة: منعطف/اعتراض/انزلاق)
- `guidance_to_control_ratio_min` (Zarchan: τ_g/τ_ap ≥ 5–10)
- `applies_to_flight_conditions` (نطاق الغلاف)

### 3.3 `ClearanceReport` (per vehicle × mission × controller)
- `envelope_margin_map`: GM/PM/BW لكل خلية غلاف → **أسوأ حالة**
- `monte_carlo`: N رحلة مشتّتة → miss distribution → CEP
- `per_requirement`: pass/fail لكل بند من العقد
- `verdict`: `CLEARED | CLEARED_WITH_LIMITS | NOT_CLEARED`
- provenance + `content_sha256`

> **Rule #110 (فصل التقييم عن التنفيذ)**: عتبات العقد (`min_gm_db`, `demanded_g`) هي `evaluation_threshold` — **يُمنَع** أن تدخل الـ plant أو الـ synthesis التي تُقيّمها لاحقاً بطريقة تجعل الحكم دائرياً. العقد يُقيِّم، لا يُنفِّذ. اختبار A→B→A إلزاميّ (§ الطور 5).

---

## 4. المبادئ والقواعد الحاكمة | Governing Rules

### قائمة موجودة (تُطبَّق):
- **#1/#3** Backend-first + SSOT — كل رقم من backend قبل UI.
- **#5** Vertical slice — كل طور يُغلَق بـ e2e من المركبة إلى verdict.
- **#13** Fail-loud — بوابة القابلية تُوقِف بصوت، لا تمرّ صامتة.
- **#14/#64** Schema parity — الـ 3 artifacts عبر C++/Py/TS متطابقة.
- **#17/#38** Acceptance completeness + honest verdict — أخضر عند التخليص لا عند وجود البيانات.
- **#18** Physics-architecture coupling — بوابة القابلية هي إنفاذها الصلب.
- **#20** Determinism — التوصيف والتخليص حتميان bit-exact.
- **#23** Reusability — **لا نعيد كتابة** trim/linearize/margins؛ نلفّها.
- **#46** Scheduled gains — التركيب يبقى مجدولاً.
- **#67** Provenance — كل artifact hash يغطّي كل مدخلاته.
- **#95** Reality-gap — التخليص sim-rung؛ لا يُدّعى flight-cleared.
- **#104/#105** PID catalog + physics-first diagnostic.
- **#106** Decision-support co-location — دمج أدوات التصميم في سطح القرار.
- **#108/#109** Single physical source + validated budgets.
- **#110** Evaluation–execution causal separation — العقد لا يُنفِّذ.

### قواعد جديدة مُقترَحة (تُؤسَّس في `06`):
- **Rule #114 — Design-Assurance Ordering Discipline**: لا اعتماد متحكم لمركبة قبل تسلسل «صِف ← اشترِط ← بوّب القابلية ← خلّص». الترتيب بوابة لا اختيار.
- **Rule #115 — Requirements-Contract-Driven Synthesis**: كل تركيب متحكم يُحسّن ضد `ControlRequirementsContract` صريح مُوسَّم المصدر، لا ضد ثوابت داخلية.
- **Rule #116 — Envelope Clearance Discipline**: لا verdict «cleared» من نقطة اسمية؛ يجب worst-case غلافي + Monte-Carlo CEP.

---

## 5. فهرس الأطوار والتسلسل | Phase Index

| الطور | الملف | المُخرَج | يعتمد على | Vertical slice (Rule #5) |
|---|---|---|---|---|
| **0 · Foundation** | `01_FOUNDATION_SSOT_ARTIFACTS.md` | 3 artifacts (C++ POD + Pydantic + TS) + parity gate | — | round-trip serialize/parse للـ 3 عبر اللغات |
| **1 · Characterization** | `02_AIRFRAME_CHARACTERIZATION_SERVICE.md` | خدمة حتمية تُنتِج `AirframeCharacterization` من مركبة موقّعة | 0 | مركبة → grid → artifact + hash مستقر |
| **2 · Contract + Gate** | `03_REQUIREMENTS_CONTRACT_AND_FLYABILITY_GATE.md` | `ControlRequirementsContract` + Flyability Gate evaluator | 0,1 | مركبة+مهمة → عقد → verdict PASS/FAIL |
| **3 · Synthesis** | `04_REQUIREMENTS_DRIVEN_SYNTHESIS_AND_GC_TRADEOFF.md` | `gain_synthesis` يستهدف العقد + G&C tradeoff | 0,1,2 | عقد → مكاسب تحقّقه أو تفشل fail-loud |
| **4 · Clearance** | `05_ENVELOPE_MONTECARLO_CLEARANCE.md` | `ClearanceReport` غلافي + MC | 0–3 | مركبة×مهمة×متحكم → CLEARED/NOT |
| **5 · UI + Rules** | `06_UI_DESIGN_ASSURANCE_SPINE_AND_RULES.md` | العمود الفقري في الواجهة + Rules #114–#116 + gates (كلّها advisory) | 0–4 | من المهمة إلى الاعتماد عبر السطح المرتّب (عرض فقط) |
| **6 · Validation + Cutover** | `07_VALIDATION_AND_CUTOVER.md` | `DesignAssuranceValidationReport` (agreement matrix) + ربط `strict` بعد التوقيع | 0–5 | shadow عبر الكاتلوج → إثبات صفر false-PASS → ربط |

**التسلسل الصارم**: 0 → 1 → 2 → (3 ∥ 4 يعتمدان على 2) → 5 → **6 (الربط مشروط بتقرير تحقّق مُوقَّع)**. الأطوار 0–5 كلّها advisory (لا تمسّ GNC)؛ الطور 6 وحده يربط. الطور 0 (SSOT) يسبق كل شيء (Rule #3).

---

## 6. الدمج مع المسار المرجعي (النصف الأمامي) | Reference-Trajectory Integration

المعمارية 2-DOF نصفان:

| النصف | المسار | ما يُنتِج | الخطة |
|---|---|---|---|
| **Feedforward** (نومينال) | `reference_trajectory.py` + `PLANS/GNC_TABULATED_PITCH_PROGRAM` | المسار/برنامج الميل الذي يتعقّبه التوجيه | قائمة/جزئية |
| **Feedback** (تخليص المتحكم) | **هذه الخطة** | إثبات أن الطيّار الآلي يحقّق العقد ويتعقّب المرجع | جديدة |

**نقطة الدمج**: الطور 4 (Clearance) يستخدم **المسار المرجعي كهدف تعقّب**؛ خطأ التعقّب (commanded vs actual pitch/bearing/position) جزء من `ClearanceReport`. لا تكرار — التخليص يستهلك المرجع، لا يعيد توليده (Rule #23).

---

## 7. بوابات القبول الكلّية | Global Acceptance Gates (Definition of Done)

السلسلة مُغلَقة فقط إذا:

1. ✅ الـ 3 artifacts تعبر parity gate (Rule #14) — payload حقيقي عبر C++/Py/TS.
2. ✅ `AirframeCharacterization` حتميّ: `content_sha256` ثابت عبر runs/builds (Rule #20/#67).
3. ✅ **الثابت العازل (§0.1)**: golden CSVs الحاليّة **bit-exact**، والـ run path + مخرج `gain_synthesis` + `RunRequest` غير متغيّرين (Rule #20/#15) — يُثبَت بـ CI. هذا **شرط أوّليّ** لكل ما بعده.
4. ✅ **الوضع الافتراضيّ `advisory`**: Flyability Gate يُصدِر verdict ويعرضه، **ولا يمنع** الدخول إلى الضبط؛ الفشل fail-loud (HTTP 422) يعمل **فقط تحت flag `strict`** (Rule #13/#18).
5. ✅ `synthesize_to_contract` (wrapper جديد) يقيّم المكاسب ضد العقد؛ الرفض fail-loud تحت `strict` فقط، ودالّة `synthesize_anchor` الحاليّة **bit-exact** (Rule #115/#23).
6. ✅ `ClearanceReport` أخضر فقط عند worst-case غلافي + MC CEP ضمن العقد (Rule #116/#38).
7. ✅ اختبار A→B→A: تغيير عتبة العقد وحدها لا يغيّر الـ plant/synthesis/الظاهرة المقاسة (Rule #110).
8. ✅ العمود الفقري **view جديد منفصل**؛ في `advisory` badge استشاريّ لا يقفل `GncControlCard`؛ القفل + دمج `design-studio` كبوابة تحت `strict` (Rule #106/#114).
9. ✅ Rules #114–#116 مُؤسَّسة في `AGENTS.md` + مُولَّدة عبر `tools/build_rules_index.py`.
10. ✅ test-the-tester لكل CI gate جديد (Rule #59).
11. ✅ `strict` مُسجَّل دَيناً مؤجَّلاً في `MOCK_DEBT.yaml` بـ `activation_session` (Rule #7)؛ `PENDING_PLAN.md` مُحدَّث (Rule #11).

---

## 8. المخاطر والتخفيف | Risks

| المخاطرة | الأثر | التخفيف |
|---|---|---|
| العقد يصير أرقاماً مخترَعة باسم صاروخ | عودة نمط «راجح» | كل حقل مُوسَّم المصدر (`mil_baseline`/`airframe_derived`)؛ لا literal بلا اشتقاق (Rule #37/#108) |
| الحكم الدائري (العقد يغذّي ما يقيّمه) | تخليص كاذب أخضر | Rule #110: فصل `evaluation_threshold` عن الـ plant + اختبار A→B→A |
| إعادة كتابة trim/linearize | ازدواج + drift | Rule #23: لفّ `control_authority`/`local_plant_factory`/`stability_analyzer` القائمة |
| MC غلافي بطيء (آلاف الرحلات) | CI timeout | profiles (quick/ci/thorough) كـ property tests R5.10؛ حتمية seed |
| ادّعاء flight-cleared من sim | reality-gap خفيّ | Rule #95: `physical_validation_level` صريح؛ الحكم «sim-cleared (rung 1)» |
| الواجهة تصير بوابة مزعجة | مقاومة المشغّل | sandbox mode (R7.34): strict vs advisory؛ التخليص strict فقط في release-gate |

---

## 9. سُلَّم الواقع | Reality-Gap Ladder (Rule #95)

التخليص في هذه الخطة **rung 1 (sim)**. الصعود لاحقاً:
- rung 1 — 6-DOF sim clearance (نطاق هذه الخطة)
- rung 2 — instrumented-host / HIL bench margins
- rung 3 — sub-scale flown
- rung 4 — full-scale flown

`ClearanceReport.physical_validation_level` يحمل الدرجة صراحةً؛ لا يُدّعى أعلى منها.

---

## 10. بروتوكول الإغلاق | Closure (Rule #11)

كل طور يُغلَق بتحديث `PENDING_PLAN.md` + تحديث هذا الفهرس (حالة الطور من 📐 إلى ✅) + إضافة سطر إغلاق في رأس ملف الطور. السلسلة كاملةً تُغلَق بتحديث `AGENTS.md` (Rules #114–#116) + `PROGRESS.md`.

---

## 11. الملفات المرجعية | Reference Files (اقرأها قبل التنفيذ)

- Backend القائم: `py_glue/m13_py/server/local_plant_factory.py`, `gain_synthesis.py`, `gain_schedule_envelope.py`, `controls_design.py`, `_warnings.py`
- C++ القائم: `core_cpp/src/design/control_authority.cpp`, `core_cpp/src/design/stability_analyzer.cpp`
- أدوات: `tools/gnc_design_campaign.py`, `GAIN_SCHEDULING_MASTER_PLAN.md`
- UI القائم: `web/src/views/stage3/GncFlowView.vue`, `web/src/components/gnc/Gnc{StabilityMargins,DesignEnvelope,Sensitivity,MonteCarlo,GainSchedule}*.vue`, `web/src/views/design-studio/*`
- Archetypes: `docs/system/GNC_ARCHETYPES.yaml`
