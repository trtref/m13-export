# خطة تحصين نظام القواعد ضد الخلط الدلالي والاقتران السببي الدائري

> **المعرّف:** `J-RULE-CAUSAL-HARDENING`  
> **الحالة:** خطة تنفيذ معتمدة الصياغة — لم يبدأ تنفيذ مراحلها بعد  
> **تاريخ التأسيس:** 2026-07-14  
> **الحادثة المؤسسة:** إسقاط `acceptance.success_radius_m` إلى `target.radius_m` في مسار Qabthah1، ثم استخدام القيمة نفسها كشرط إنهاء وكحد قبول، فنتج حكم دائري عند سطح 100 م.  
> **النطاق:** نظام القواعد + السجلات + أدوات CI + اختبارات البوابات + اختبارات المسار الكامل.  
> **Rule #5 ladder:** التخطيط هنا rung 0؛ التنفيذ حتى rung 1 (host/UI/REST). أي ادعاء وصول إلى board/HIL يحتاج خطة/دليل مستقلين.

---

## 0. النتيجة المطلوبة

بعد إكمال هذه الخطة لا يكفي أن يكون الحقل:

- موجودًا في schema؛
- موصولًا إلى runtime؛
- مؤثرًا في مخرج ما؛
- صادرًا من backend حقيقي؛
- ومغطى باختبار محلي.

بل يجب إثبات أن له **الدور الدلالي الصحيح**، وأنه يؤثر في **المخارج المسموحة فقط**، ولا يؤثر في القياس أو شرط الإنهاء أو القرار الذي يجب أن يكون مستقلًا عنه.

المعيار الحاسم:

> تغيير حد التقييم وحده لا يجوز أن يغيّر الظاهرة المقاسة، أو مسار المحاكاة، أو زمن/سبب انتهائها، إلا إذا كان العقد يصرّح أنه شرط تشغيل فيزيائي؛ وعندئذ يجب فصل verdict الحدث الفيزيائي عن verdict الدقة وعدم استخدام قيمة سطح الحدث كقياس مستقل يثبت نجاح الحد نفسه.

---

## 1. وصف الخلل الجذري

### 1.1 العرض

مسار الكاتالوج أسقط قيمة واحدة مقدارها 100 م إلى مفهومين:

1. `success_radius_m`: حد قبول دقة المهمة.
2. `target_radius_m`: بصمة فيزيائية/سطح دخول يمكن أن ينهي المحاكاة.

عند دخول سطح 100 م انتهى التشغيل، ثم قُيّمت النتيجة بالشرط `100 <= 100`. الرقم حقيقي، والـbackend حقيقي، والحقول موصولة، والاختبارات المحلية خضراء، لكن الحكم غير مستقل عن سبب توقف القياس.

### 1.2 لماذا لم تمنعه القواعد القائمة

| القاعدة | ما كانت تثبته | لماذا مرّ الخلل |
|---|---|---|
| #14 Schema parity | الشكل والنوع عبر اللغات | الحقلان `float` وبالوحدة `m`؛ الشكل لا يحمل الدور |
| #16/#98 Reach | الحقل يصل إلى consumer | وصل إلى consumer فعلي، لكنه consumer دلاليًا خاطئ |
| #99 Input influence | تغيير المدخل يغيّر مخرجًا | التأثير المحظور عُدّ نجاحًا لأنه ما زال تأثيرًا |
| #36 Output provenance | الرقم مصدره حساب backend | المصدر حقيقي، لكن سلسلة القياس ملوثة سببيًا |
| #41 Quantity handoff | استمرارية كمية يحددها المشغل بين ميزتين | الإسقاط هنا catalog-derived وليس handoff عاملًا مسجلًا |
| #54 KPI formula | الاسم يطابق الصيغة القياسية | لا يسجل نافذة الرصد أو تبعيات الإنهاء أو استقلال threshold |
| #74 Cross-field invariant | اتساق حقول مترابطة داخل Pydantic model | الخلل cross-layer role mapping، لا علاقة bounds داخل model واحد |
| #102 Meaning contract | الاسم/الادعاء يطابق الدور | لا سجل شامل ولا gate converse يكتشف التحويلات غير المسجلة |
| #17 Acceptance completeness | metrics موجودة ومقارنة بحدودها | لا يشترط أن تكون metrics قابلة للتقييم ومستقلة عن حدودها |

### 1.3 السبب الجذري في نظام القواعد

نظام القواعد يملك حراسًا لـ **وجود البيانات ووصولها وتأثيرها**، لكنه لا يملك حارسًا عامًا لـ:

- **حفظ الدور الدلالي عبر التحويلات**؛
- **توقيع التأثير**: ما يجب أن يتغير وما يجب ألا يتغير؛
- **استقلال القياس عن معيار تقييمه**؛
- **منع feedback السببي من acceptance إلى plant/termination/measurement**؛
- **تغطية الـcomposers/adapters/fallbacks كحدود دلالية حرجة**.

---

## 2. قرارات التصميم الملزمة

### D1 — تأسيس Rule #110 عامة، لا قاعدة خاصة بنصف القطر

يُؤسَّس رقم القاعدة التالي:

> **Rule #110 — Evaluation–Execution Causal Separation**  
> «كل threshold أو criterion أو score يُستخدم لتقييم مخرج يجب أن يكون causally downstream من الظاهرة المقاسة: لا يدخل dynamics أو control أو state initialization أو sampling أو termination أو metric construction الذي سيقيّمه. الاستثناء هو شرط تشغيل فيزيائي مصرح به؛ عندها يحمل role منفصلًا وverdict منفصلًا، ولا يُعاد تفسير قيمة سطح الحدث كقياس دقة مستقل.»

Rule #110 هي القاعدة المعيارية للحظر. القواعد #99/#102/#17/#54/#36 توفر طبقات الإنفاذ والتفسير.

### D2 — ترقية Rule #99 من «أي تأثير» إلى «توقيع تأثير»

لا يكفي `abs(delta) > threshold`. كل entry يحدد:

- `must_change`؛
- `may_change`؛
- `must_not_change`؛
- tolerance لكل observable؛
- fingerprint للمخرجات المحظورة؛
- اختبار A→B→A حتمي.

### D3 — الدور الدلالي جزء من العقد، لا comment

كل field حساس يملك `causal_role` من taxonomy مغلقة. الـrole يسافر مع mapping contract، وليس مطلوبًا تغيير wire format فورًا. تُستخدم branded/NewType wrappers لاحقًا عند الحدود الأعلى خطورة.

### D4 — لا allow-list دائم للخلط السببي

الاستثناءات المؤقتة فقط تحمل:

- rationale؛
- risk؛
- owner/session؛
- `remove_by_session`؛
- operator disclosure إن كانت النتيجة مرئية.

لا يسمح باستثناء دائم من Rule #110 لمجرد backward compatibility.

### D5 — rollout مرحلي بلا CI كاذب

الترتيب:

1. inventory + baseline معلن؛
2. منع أي violation جديد فورًا؛
3. إغلاق الموجود؛
4. قلب البوابة كلها إلى blocking؛
5. حذف baseline الانتقالي.

لا يبقى `--report` بلا sunset وفق Rule #60.

### D6 — fixtures غير متماثلة إلزامية

أي اختبار لحقول متشابهة النوع/الوحدة يستخدم sentinels مختلفة بوضوح، مثل:

- acceptance = 17 م؛
- footprint = 83 م؛
- measured miss = 41 م.

يُمنع استخدام القيمة نفسها في الدورين في اختبار mapping/parity، لأن fixture المتماثل لا يكشف swap أو fan-out.

---

## 3. Taxonomy الأدوار السببية

القائمة مغلقة وتُدار وفق Rule #62:

| `causal_role` | المعنى | أمثلة |
|---|---|---|
| `plant_input` | يدخل نموذج الفيزياء/الديناميكا | mass، aero، wind |
| `initial_condition` | يحدد الحالة الابتدائية | launch pose/velocity |
| `control_command` | يدخل guidance/control/allocator | gain، commanded attitude |
| `physical_geometry` | هندسة مادية لا معيار جودة | target footprint، body radius |
| `termination_condition` | يمكنه إيقاف التنفيذ | ground impact، physical contact |
| `evaluation_threshold` | يقيم نتيجة بعد قياسها | success radius، max allowed ToF |
| `measurement` | قيمة محققة/مرصودة | CPA، apogee، peak q |
| `derived_metric` | دالة من measurements | CEP، RMS، margin |
| `verdict` | قرار مشتق من metric + threshold | hit/pass/fail |
| `display_only` | لا يدخل قرارًا أو runtime | formatting/annotation |
| `provenance` | هوية/مصدر/ختم | source tag، artifact hash |

### 3.1 مصفوفة التدفق الافتراضية

| المصدر | sink مسموح افتراضيًا | sink ممنوع افتراضيًا |
|---|---|---|
| `evaluation_threshold` | evaluator/verdict | plant/control/initial condition/termination/measurement construction |
| `physical_geometry` | physics/contact/physical verdict | acceptance threshold إلا بتحويل مصرح ومعنى جديد |
| `measurement` | derived metric/verdict/display | plant input لنفس التشغيل |
| `verdict` | display/workflow gate | إعادة تشكيل measurement الذي أنتجه |
| `provenance` | identity checks/display/gates | physics إلا إذا كان selector مصرحًا ومختبرًا |

كل edge خارج المصفوفة يحتاج `semantic_conversion` صريحًا واختبارًا سلبيًا.

---

## 4. تعديلات القواعد القائمة

### 4.1 Rule #99 — Input Influence Signature

يُعدل نص القاعدة وعقد سجلها ليصبح:

> «كل input يدعي تأثيرًا يملك expected influence signature يثبت المخرجات التي يجب أن تتغير، ويثبت bit-identical/tolerance-bounded invariance لكل المخرجات الممنوع أن تتغير.»

حقول schema v2:

```yaml
id: success-radius-causal-signature
field: RunRequest.success_radius_m
causal_role: evaluation_threshold
baseline_scenario: qabthah1_catalog_run
baseline_value: 17.0
perturbed_value: 83.0
must_change:
  - path: miss.hit
    predicate: may_flip_when_threshold_crosses_miss
may_change:
  - path: verdict.summary
must_not_change:
  - path: trajectory_fingerprint
    tolerance: bit_exact
  - path: termination.reason
    tolerance: exact
  - path: termination.t_s
    tolerance: 0.0
  - path: miss.metric_kind
    tolerance: exact
  - path: miss.miss_distance_m
    tolerance: 0.0
test_path: py_glue/tests/test_evaluation_non_interference.py
status: wired
```

الإبقاء على `observable_kpi` القديم يكون migration-only، ثم يزال بعد تحويل كل wired entries.

### 4.2 Rule #102 — Meaning Contract عبر التحويلات

يُوسع scope ليشمل:

- API fields؛
- Pydantic/TS fields؛
- catalog projectors؛
- composers/adapters؛
- defaults/fallbacks؛
- migrations؛
- store selectors؛
- request builders؛
- result mappers.

حقول Meaning Contract الإضافية:

```yaml
semantic_role: evaluation_threshold
means: accuracy requirement evaluated against an independently measured miss
does_not_mean: physical target footprint or termination surface
allowed_source_roles: [evaluation_threshold]
allowed_sinks: [evaluator, verdict, display]
forbidden_sinks: [plant, controller, termination, measurement_constructor]
mapping_sites:
  - web/src/composers/missionSpecToDraft.ts::missionSpecToDraft
negative_test: py_glue/tests/test_semantic_role_flow.py
```

### 4.3 Rule #17 — Acceptance Evaluability

تضاف حالة إلزامية لكل metric:

- `evaluated_independently: true|false`؛
- `evaluation_status: evaluated|not_evaluable|not_applicable`؛
- `observation_completed: true|false`؛
- سبب صريح عند عدم التقييم.

ممنوع إصدار pass/fail عندما تكون `evaluation_status != evaluated`.

### 4.4 Rule #54 — Formula + Observation Protocol

يتوسع `KPI_FORMULA_REGISTRY.yaml` لكل KPI يدخل قرارًا ليشمل:

```yaml
observation_basis: analytic_cpa
observation_window: natural_termination_or_complete_cpa_resolution
termination_dependencies: []
grading_thresholds: [RunRequest.success_radius_m]
independence_test: py_glue/tests/test_evaluation_non_interference.py
circularity_test: tools/tests/test_check_evaluation_causality.py
```

اسم KPI لا يطابق تعريفه إذا كانت صيغة الحساب صحيحة لكن نافذة الرصد قطعتها عتبة التقييم نفسها.

### 4.5 Rule #36 — Causal Provenance

يضاف إلى provenance:

- producer؛
- measurement source؛
- observation window؛
- termination reason؛
- thresholds التي شاركت في construction؛
- استقلال القياس عن grading threshold.

`backend-derived` وحدها لم تعد ختم صدق كافيًا.

### 4.6 Rule #61 — Universal Semantic-Boundary Scope

تضاف فئة scope جديدة: `semantic_boundary` وتشمل تلقائيًا الملفات/الدوال المسماة:

- `*ToDraft*` / `*ToSpec*`؛
- `*RecordTo*`؛
- `project*` / `derive*`؛
- `build*Request*`؛
- `map*Response*`؛
- `fallback*` / `resolve*`؛
- catalog/scenario composers.

كل boundary جديد يجب أن يدخل coverage ratchet حتى لو كان DAL D، ما دام ينتج input يصل إلى DAL ≥ B.

### 4.7 Rules #29 و#59 — Essential + Test-the-Tester

يضاف `semantic_causality` إلى essential tests عند لمس:

- acceptance؛
- termination؛
- KPI؛
- mapper/composer؛
- catalog recommendation؛
- run request/response.

كل gate جديد يملك malicious fixtures تثبت أنه يفشل عند:

- role swap؛
- fan-out من source واحد إلى دورين متعارضين؛
- missing forbidden sink؛
- same-value fixture؛
- missing negative test؛
- stale test path؛
- allow-list بلا sunset؛
- threshold يغير trajectory fingerprint.

### 4.8 Rules #41 و#74 — توضيح الحدود لا توسيع عشوائي

- Rule #41 تبقى لتسليم الكمية العاملية/المرحلية، وتضيف cross-reference إلى #102/#110 عندما يكون establisher catalog-derived.
- Rule #74 تبقى للاتساق الفيزيائي بين القيم، وتضيف cross-reference إلى #110 للعلاقات السببية/الدلالية العابرة للنماذج.
- لا تتحول أي منهما إلى catch-all يصعب إنفاذه.

---

## 5. المعمارية المستهدفة للإنفاذ

```mermaid
flowchart LR
    SRC[Catalog / UI / API field] --> MAP[Composer / Mapper / Resolver]
    ROLE[SEMANTIC_ROLE_REGISTRY] --> MAP
    MAP --> REQ[RunRequest / Runtime config]
    REQ --> EXEC[Plant + Control + Termination]
    EXEC --> MEAS[Measurements / KPI]
    THR[Evaluation threshold] --> EVAL[Evaluator]
    MEAS --> EVAL
    EVAL --> VERDICT[Verdict]

    CONTRACT[EVALUATION_CAUSAL_CONTRACTS] --> EXEC
    CONTRACT --> EVAL
    INFL[INPUT_INFLUENCE_REGISTRY v2] --> EXEC

    G1[check_semantic_role_flow.py] -. validates .-> MAP
    G2[check_evaluation_causality.py] -. validates .-> CONTRACT
    G3[check_input_influence.py v2] -. validates .-> INFL
    META[metamorphic A-B-A tests] -. proves non-interference .-> EXEC
```

---

## 6. الملفات الجديدة والمعدلة

### 6.1 ملفات جديدة

| الملف | الغرض |
|---|---|
| `docs/system/SEMANTIC_ROLE_REGISTRY.yaml` | field/role/mapping/sink registry |
| `docs/system/SEMANTIC_ROLE_ALLOW_LIST.yaml` | استثناءات انتقالية بموعد إزالة |
| `docs/system/EVALUATION_CAUSAL_CONTRACTS.yaml` | metric ↔ threshold ↔ termination contracts |
| `tools/check_semantic_role_flow.py` | gate حفظ الدور عبر الحدود |
| `tools/check_evaluation_causality.py` | gate استقلال القياس والتقييم |
| `tools/tests/test_check_semantic_role_flow.py` | Rule #59 malicious fixtures |
| `tools/tests/test_check_evaluation_causality.py` | Rule #59 malicious fixtures |
| `py_glue/tests/_causal_influence_helpers.py` | A→B→A fingerprints/assertions مشتركة |
| `py_glue/tests/test_evaluation_non_interference.py` | runtime metamorphic proof |
| `py_glue/tests/test_catalog_semantic_role_e2e.py` | Catalog→Draft→Request→Run proof |
| `web/src/composers/__tests__/semanticRoleMappings.spec.ts` | TS mapping-negative tests |

### 6.2 ملفات تُعدل

| الملف | التعديل |
|---|---|
| `AGENTS.md` | تعديل #17/#29/#36/#54/#59/#61/#99/#102 وتأسيس #110 |
| `docs/system/RULES/_CONTEXT_MAP.yaml` | ربط القواعد بالـsemantic boundaries |
| `docs/system/INPUT_INFLUENCE_REGISTRY.yaml` | schema v1→v2 + signatures |
| `docs/system/INPUT_INFLUENCE_ALLOW_LIST.yaml` | إضافة sunset/risk/forbidden scope |
| `docs/system/KPI_FORMULA_REGISTRY.yaml` | observation/termination/independence fields |
| `tools/check_input_influence.py` | must/may/must-not-change validation |
| `tools/check_kpi_formula_registry.py` | قرار KPI يحتاج observation contract |
| `.github/workflows/test.yml` | report→ratchet→blocking gates + gate tests |
| `docs/system/RULES/_CHECKLIST.md` | أسئلة causal separation الجديدة |
| `docs/system/RULES_HISTORY.md` | الحادثة المؤسسة وسبب القاعدة |
| `PENDING_PLAN.md` | إغلاق كل session وفق Rule #11 |

---

## 7. مراحل التنفيذ

### Phase 0 — `J-RULE-CAUSAL.0` — Baseline وإحصاء السطح

### العمل

1. تجميد reproducer للحادثة القديمة في fixture للبوابة، لا بإعادة إدخال الخطأ إلى production.
2. مسح جميع الحقول التي تحمل ألفاظ:
   - `success`, `accept`, `threshold`, `limit`, `max`, `min`, `radius`, `cep`؛
   - `terminate`, `stop`, `failure`, `entry`, `impact`, `reached`؛
   - `hit`, `pass`, `fail`, `verdict`, `metric`.
3. بناء graph أولي: source → mapping → wire → consumer → observable.
4. تصنيف كل حالة إلى taxonomy §3.
5. تحديد fan-out: source واحد يصل إلى roleين أو أكثر.
6. تدقيق خاص للمواضع المعروفة:
   - stationary target؛
   - area circle؛
   - polygon/route/corridor؛
   - success ToF مقابل simulation horizon؛
   - g-load/thermal/geofence violation مقابل peak/limit verdict؛
   - fuel/burnout termination مقابل range/efficiency metrics؛
   - optimizer convergence tolerance مقابل quality score؛
   - Monte Carlo acceptance مقابل trial stopping.

### المخرجات

- baseline section أولي في `SEMANTIC_ROLE_REGISTRY.yaml`؛
- قائمة violations مصنفة: `critical`, `major`, `declared_equivalence`, `safe`؛
- لا إصلاحات production في هذه المرحلة إلا إذا ظهر خطر يمنع استمرار التدقيق.

### بوابة الخروج

- 100% من RunRequest thresholds مصنفة؛
- 100% من termination conditions مصنفة؛
- كل fan-out له finding id؛
- A→B→A reproducer يثبت أن البوابة المستقبلية ستفشل على mapping القديم.

---

### Phase 1 — `J-RULE-CAUSAL.1` — تأسيس النص المعياري

### العمل

1. تعديل الملفات السلطوية للقواعد الثماني داخل `docs/system/RULES/`.
2. إضافة ملف Rule #110 السلطوي كاملاً: statement، scope، forbidden patterns، allowed patterns، enforcement، fault class، checklist question.
3. إضافة F110:
   - `Evaluation–execution causal coupling`.
4. تشغيل:

```bash
python3 tools/build_rules_index.py --write
python3 tools/check_agents_index_boundary.py --check
python3 tools/check_rule_principle_coverage.py --check
```

5. تحديث `_CONTEXT_MAP.yaml` لتظهر #99/#102/#110 عند لمس composers، request builders، evaluators، termination، KPI registries.

### بوابة الخروج

- AGENTS index والملفات المستخرجة متطابقة؛
- `rules_for_paths.py` يعيد #99/#102/#110 للملفات المؤسسة؛
- لا rule جديدة بلا enforcement plan أو Rule #59 plan.

---

### Phase 2 — `J-RULE-CAUSAL.2` — السجلات وschema v2

### العمل

1. إنشاء `SEMANTIC_ROLE_REGISTRY.yaml` وallow-list.
2. إنشاء `EVALUATION_CAUSAL_CONTRACTS.yaml`.
3. ترقية `INPUT_INFLUENCE_REGISTRY.yaml` إلى schema v2.
4. ترقية decision KPIs في `KPI_FORMULA_REGISTRY.yaml`.
5. كتابة validators مستقلة pure للـYAML schemas قبل كتابة scanners.
6. منع unknown keys والقيم الحرة في enums.
7. عدم تحويل legacy entries آليًا إلى عقود كاذبة؛ كل entry إما migrated بأدلة أو `pending` بموعد إزالة.

### الحد الأدنى لـEvaluation Contract

```yaml
- id: intercept-accuracy
  metric: MissReport.miss_distance_m
  metric_role: measurement
  threshold: RunRequest.success_radius_m
  threshold_role: evaluation_threshold
  evaluator: app.py::MissEvaluator
  observation_basis: analytic_cpa
  termination_conditions:
    - ground_impact
    - physical_target_entry
  forbidden_threshold_influences:
    - simulator_state
    - controller_state
    - target_entry_radius
    - observation_window
    - metric_kind
  independent_measurement_required: true
  non_interference_test: py_glue/tests/test_evaluation_non_interference.py
  status: enforced
```

### بوابة الخروج

- كل registry parseable ومحدد schema version؛
- duplicate ids/fields/edges تفشل؛
- كل pending entry له `remove_by_session`؛
- لا allow-list entry بلا risk وsunset.

---

### Phase 3 — `J-RULE-CAUSAL.3` — بوابات CI

### 3.1 `check_semantic_role_flow.py`

يفحص:

1. schema؛
2. path/symbol existence؛
3. source role ↔ destination role compatibility؛
4. كل semantic boundary في coverage scope مسجل أو مستثنى؛
5. fan-out إلى أدوار متعارضة؛
6. test path + negative assertion marker؛
7. stale baseline/allow-list؛
8. `--report`, `--check`, `--json`, `--coverage`.

### 3.2 `check_evaluation_causality.py`

يفحص:

1. metric/threshold/evaluator/observation contract completeness؛
2. threshold role = `evaluation_threshold` أو استثناء تشغيلي مصرح؛
3. termination dependency معلنة؛
4. independence test موجود؛
5. metric غير مستخدم كـthreshold لنفسه؛
6. threshold لا يظهر في forbidden sink mapping؛
7. event-based verdict لا ينتحل اسم accuracy KPI.

### 3.3 ترقية `check_input_influence.py`

- دعم schema v1 للقراءة في migration window فقط؛
- v2 إلزامية لكل entry جديد؛
- `must_not_change` غير فارغة لكل evaluation/termination input؛
- التحقق من test references لكل observable لا field token فقط؛
- coverage ratchet على causal roles، لا Pydantic operator fields فقط.

### 3.4 ترقية `check_kpi_formula_registry.py`

- KPI decision-class يحتاج observation contract؛
- `parity_test` يجب أن يكون موجودًا فعليًا لا declared best-effort؛
- vocabulary uncovered يتحول من info إلى ratcheted failure؛
- missing independence test = failure.

### بوابة الخروج

- الأدوات حتمية: نفس tree → نفس JSON byte-for-byte؛
- parse/import failure يخرج code 2 بصوت واضح، لا skip soft؛
- لا gate تعتمد على grep وحده لإثبات behavior؛ grep يثبت coverage فقط.

---

### Phase 4 — `J-RULE-CAUSAL.4` — Test-the-Tester

### malicious fixtures الإلزامية

| fixture | النتيجة المطلوبة |
|---|---|
| `success_radius → target_radius` | fail role mismatch |
| source واحد → evaluation + termination | fail conflicting fan-out |
| threshold يغير end time | fail non-interference |
| threshold يغير metric_kind | fail non-interference |
| fixture بقيمتين متساويتين | fail test adequacy |
| test path موجود لكنه لا يختبر forbidden output | fail evidence alignment |
| allow-list بلا `remove_by_session` | fail |
| pending تجاوز موعده | fail |
| physical event مسمى accuracy hit | fail meaning contract |
| A→B يمر لكن A→B→A لا يعود | fail determinism/state leakage |

### متطلبات الجودة

- ≥12 unit tests لكل gate جديد؛
- mutation test واحد على الأقل لكل forbidden branch؛
- اختبار CLI exit codes؛
- اختبار JSON stable ordering؛
- اختبار missing registry/malformed YAML fail-loud.

### بوابة الخروج

- كل gate يثبت أنه يصطاد الحادثة المؤسسة بصورتها العامة؛
- Rule #59 يغطي البوابة نفسها، لا happy path فقط.

---

### Phase 5 — `J-RULE-CAUSAL.5` — Metamorphic Runtime Harness

### helper مشترك

`py_glue/tests/_causal_influence_helpers.py` يوفر:

- `run_a_b_a()`؛
- canonical response projection؛
- trajectory fingerprint؛
- termination fingerprint؛
- metric fingerprint؛
- allowed-delta assertion؛
- forbidden-delta assertion؛
- finite/null-aware comparisons؛
- deterministic diagnostics عند الفشل.

### fingerprint المقترح

يدخل فيه:

- samples/state history؛
- terminal time/reason؛
- stage events؛
- CPA/min-range/metric kind؛
- physical event flags.

لا يدخل فيه عند فحص evaluation threshold:

- `hit/pass/fail`؛
- الرسالة النصية المشتقة من verdict؛
- echoed threshold نفسه.

### اختبارات الاستقلال الأساسية

1. `success_radius_m`: only verdict may change.
2. `success_tof_s`: only ToF verdict may change؛ لا يختصر duration.
3. `target_radius_m`: physical entry/termination may change؛ success definition ثابتة.
4. `g_load_max` حد تقييم فقط: لا يغيّر المسار أو زمن انتهائه، وتبقى peak semantics صريحة.
5. `strict_physics_check`: preflight gate قد يرفض قبل التشغيل، لكن لا يغير run صامتًا.
6. A→B→A يعيد fingerprint الأصلي.

### بوابة الخروج

- جميع evaluation thresholds المسجلة تملك runtime non-interference test أو سبب `not_runtime_applicable` مضبوطًا؛
- tolerances صفر في المسارات الحتمية، وأي tolerance غير صفر مبرر في registry.

---

### Phase 6 — `J-RULE-CAUSAL.6` — الشريحة الرأسية المؤسسة

### المسار

`Qabthah1 catalog → RecommendedMission → MissionDraft → stores → RunRequest → runner → MissReport → GNC Live Lab UI`

### حالات الاختبار

| الحالة | acceptance | footprint | المتوقع |
|---|---:|---:|---|
| point/unknown footprint | 17 | null | CPA مستقل؛ accuracy verdict فقط |
| physical footprint أكبر | 17 | 83 | physical event منفصل؛ لا خلط threshold |
| accuracy أكبر | 83 | 17 | physical contact وaccuracy verdict مستقلان |
| القيمتان متساويتان عمدًا | 41 | 41 | لا يسمح للـboundary entry أن ينتحل CPA؛ نوع الحدث صريح |
| no acceptance | null | 83 | physical verdict فقط؛ accuracy `not_applicable` |
| no footprint | 83 | null | لا physical verdict ملفق |

### واجهة المستخدم

تعرض مفاهيم منفصلة:

- `Accuracy gate: Pass/Fail/Not evaluated`؛
- `Physical contact: Yes/No/Not defined`؛
- `Metric source: CPA / impact / area-entry / unresolved`؛
- `Termination: ground impact / physical target entry / horizon / numerical failure`.

لا تستخدم كلمة `Hit` منفردة إذا كان معناها acceptance-only. إن بقيت للتوافق، تحمل label ملاصقًا `Accuracy hit` أو `Physical hit`.

### area circle قرار إلزامي

الموضع الحالي الذي يستخدم radius للدقة والبصمة معًا لا يُقبل بصمت. يجب اختيار واحد:

1. **دوران منفصلان:** `area_geometry_radius_m` + `area_acceptance_radius_m`؛ أو
2. **دخول المنطقة هو تعريف النجاح:** verdict يسمى `area_entry`, metric/event contract صريح، ولا يُعرض كـCPA accuracy.

### بوابة الخروج

- E2E request inspection يثبت القيم والأدوار؛
- backend + frontend + UI journey بقيم غير متماثلة؛
- لقطة/DOM assertions تثبت labels المنفصلة؛
- الحادثة القديمة تفشل قبل الإصلاح وتنجح بعده.

---

### Phase 7 — `J-RULE-CAUSAL.7` — تدقيق النظام الكامل وإغلاق النتائج

### عائلات التدقيق

1. Target/intercept/impact.
2. Time-of-flight/horizon/timeout.
3. G-load/structural/thermal limits.
4. Geofence/recovery/keep-out zones.
5. Fuel/burnout/staging.
6. Navigation validity/readiness gates.
7. Controller saturation/authority margins.
8. Monte Carlo stopping/acceptance statistics.
9. Optimizer convergence/quality scores.
10. Verify/sign/release thresholds.
11. Firmware/board arming/termination policies.
12. UI-derived fallbacks and catalog recommendations.

### طريقة الإغلاق لكل finding

```text
source role
→ mapping edges
→ runtime consumers
→ allowed influence
→ forbidden influence
→ independent measurement
→ verdict semantics
→ UI disclosure
→ differential + non-interference evidence
```

### بوابة الخروج

- صفر `critical`/`major` غير مسجل؛
- كل finding مغلق أو debt مؤقت بموعد؛
- لا source fan-out متعارض بلا عقد؛
- coverage report = 100% للنطاق المعلن؛
- عينات من كل عائلة تجتاز A→B→A.

---

### Phase 8 — `J-RULE-CAUSAL.8` — CI rollout والـratchet

### Stage A — report مع baseline مجمد

- تشغيل الأدوات في CI؛
- new violations تفشل؛
- legacy baseline يظهر بالتفصيل؛
- مدة قصوى: جلسة واحدة بعد Phase 7 inventory.

### Stage B — blocking new + expired

- أي field/boundary/KPI جديد غير مسجل يفشل؛
- أي debt منتهي يفشل؛
- stale baseline يطلب shrink.

### Stage C — full blocking

أوامر CI النهائية:

```bash
python3 tools/check_semantic_role_flow.py --check
python3 tools/check_evaluation_causality.py --check
python3 tools/check_input_influence.py --check
python3 tools/check_kpi_formula_registry.py --check
python3 -m pytest tools/tests/test_check_semantic_role_flow.py -q
python3 -m pytest tools/tests/test_check_evaluation_causality.py -q
python3 -m pytest tools/tests/test_check_input_influence.py -q
python3 -m pytest tools/tests/test_check_kpi_formula_registry.py -q
python3 -m pytest py_glue/tests/test_evaluation_non_interference.py -q
python3 -m pytest py_glue/tests/test_catalog_semantic_role_e2e.py -q
```

### بوابة الخروج

- لا `continue-on-error`؛
- لا `--report` في release path؛
- baseline الانتقالي محذوف؛
- gate runtime ضمن budget CI المعلن؛
- JSON artifacts محفوظة للمراجعة.

---

### Phase 9 — `J-RULE-CAUSAL.9` — توثيق وإغلاق النظام

### العمل

1. تشغيل Rule #58 self-audit على القاعدة الجديدة.
2. تشغيل Rule #61 universal-scope audit.
3. تشغيل Rule #59 gate mutation suite.
4. تحديث:
   - `RULES_HISTORY.md`؛
   - `_CHECKLIST.md`؛
   - context map؛
   - advisory deadlines؛
   - MOCK_DEBT؛
   - `PENDING_PLAN.md`.
5. كتابة closure evidence يربط كل claim باختبار/بوابة.

### بوابة الخروج النهائية

- Rule #110 موجودة في AGENTS + ملفها المستخرج + الفهرس؛
- #99 schema v2 بالكامل؛
- #102 machine-enforced؛
- #17 يرفض verdict غير قابل للتقييم؛
- #54 يسجل observation protocol؛
- #36 يحمل causal provenance؛
- coverage الشامل بلا baseline مخفي؛
- الحادثة المؤسسة وكل malicious variants تفشل آليًا؛
- `PENDING_PLAN.md ✅ updated`.

---

## 8. استراتيجية الاختبارات

### 8.1 طبقات الدليل

| الطبقة | الاختبار | ما تثبته |
|---|---|---|
| Registry schema | tool unit tests | لا عقد ناقص/enum حر |
| Static coverage | gate coverage scan | لا boundary غير مسجلة |
| Mapping semantics | TS/Python unit | role محفوظ عبر التحويل |
| Runtime metamorphic | A→B→A | التأثير المسموح وعدم التأثير المحظور |
| Endpoint | FastAPI TestClient | wire + evaluator + termination |
| Full journey | UI/network inspection | catalog-to-visible-result |
| Gate mutation | malicious fixtures | البوابة نفسها لا تمرر الخلل |
| Determinism | repeated fingerprints | النتيجة مستقرة وقابلة للإعادة |

### 8.2 قواعد fixtures

- قيم متباعدة وغير متماثلة؛
- حالات null/zero/negative/NaN/Inf حسب schema؛
- threshold أصغر/أكبر/يساوي measurement؛
- physical radius أصغر/أكبر/يساوي acceptance؛
- natural termination قبل/بعد event؛
- run repeated A→B→A؛
- لا mocking للمسار الذي يُدعى أنه e2e.

### 8.3 شروط فشل واضحة

رسالة gate يجب أن تسمي:

- source field + role؛
- destination/sink + role؛
- mapping site؛
- forbidden edge؛
- test/debt المطلوب؛
- rule number؛
- remediation.

مثال:

```text
Rule #110 violation: RecommendedMission.acceptance.success_radius_m
(evaluation_threshold) reaches StationaryTargetSpec.radius_m
(physical_geometry / termination input) via missionSpecToDraft.
Allowed destination: cep_m or explicit acceptance field.
```

---

## 9. المخاطر وضوابطها

| الخطر | الأثر | الضابط |
|---|---|---|
| تحويل القاعدة إلى registry يدوي غير شامل | false green | coverage ratchet + semantic-boundary discovery |
| grep يعطي ثقة كاذبة | behavior غير مثبت | grep للcoverage فقط + metamorphic runtime tests |
| كثرة false positives | تعطيل التطوير | taxonomy مغلقة + declared conversions + staged baseline |
| allow-list تصبح مقبرة | الخلل دائم | sunset إلزامي + Rule #60 + expired failure |
| اختبار القيم المتساوية يخفي swap | regression صامت | unequal-sentinel gate |
| tolerance واسع يخفي تأثيرًا | false pass | bit-exact default + justification لكل tolerance |
| KPI صحيح الصيغة لكن truncated | verdict مضلل | observation protocol + evaluability status |
| تغيير wire يكسر clients | compatibility drift | additive schema أولًا + deprecation window + parity tests |
| gate بطيئة | CI fatigue | pure registry checks سريعًا، runtime tests في job مركزة |
| إصلاح Qabthah1 فقط | تكرار الخطأ | Phase 7 fleet-wide families + Rule #15 converse |

---

## 10. ترتيب التنفيذ والتبعيات

```text
.0 inventory
  ↓
.1 normative rules
  ↓
.2 registries/schema
  ↓
.3 gates
  ↓
.4 gate tests
  ↓
.5 runtime metamorphic harness
  ↓
.6 Qabthah1 vertical slice + area decision
  ↓
.7 system-wide audit/remediation
  ↓
.8 CI full blocking
  ↓
.9 self-audit/closure
```

لا تُقلب أي بوابة إلى full blocking قبل وجود:

1. schema؛
2. gate tests؛
3. coverage inventory؛
4. migration path؛
5. error messages قابلة للإصلاح.

ولا يُغلق البرنامج بينما أي gate ما زالت advisory أو أي baseline انتقالي باقٍ.

---

## 11. Definition of Done

البرنامج مكتمل فقط إذا تحققت جميع البنود:

- [ ] Rule #110 مؤسسة ومفهرسة ومربوطة بالسياقات.
- [ ] Rule #99 تختبر must/may/must-not-change، لا delta واحدًا فقط.
- [ ] Rule #102 تغطي كل semantic boundary ولها registry + blocking gate.
- [ ] Rule #17 يملك `not_evaluable` ولا يصدر verdict دائريًا.
- [ ] Rule #54 يسجل observation window وtermination dependencies.
- [ ] Rule #36 يثبت causal provenance لا source provenance فقط.
- [ ] Rules #29/#59 تجعل semantic causality اختبارًا أساسيًا وتختبر البوابات عدائيًا.
- [ ] كل RunRequest threshold وكل termination input مصنف.
- [ ] كل decision KPI له evaluation causal contract.
- [ ] كل mapping source→sink مسجل أو مرفوض.
- [ ] Qabthah1 E2E يجتاز الحالات الست في Phase 6.
- [ ] area-circle semantics حُسمت ولم تعد dual-role ضمنية.
- [ ] تدقيق العائلات الاثنتي عشرة مكتمل.
- [ ] CI blocking بلا `continue-on-error` وبلا advisory دائم.
- [ ] صفر baseline/allow-list منتهي.
- [ ] A→B→A حتمي لكل عقد مؤثر.
- [ ] `git diff --check` نظيف.
- [ ] `PENDING_PLAN.md ✅ updated` لكل جلسة.

---

## 12. خارج النطاق الصريح

- إثبات دقة النموذج الفيزيائي مقابل hardware/HIL؛ تحرسه Rule #95.
- إعادة تصميم كل KPI أو كل termination policy؛ الخطة تفرض العقود وتغلق الانتهاكات المكتشفة، لكن التغيير الفيزيائي الكبير يحتاج خطة مستقلة.
- تغيير جميع wire types إلى branded types في جلسة واحدة؛ يبدأ ذلك بالحدود الحرجة ثم يتوسع.
- الادعاء أن المحاكاة تثبت اصطدامًا ماديًا عندما لا توجد بصمة هدف أو نموذج collision موثق.

---

## 13. سؤال القبول النهائي

> لو أُضيف غدًا threshold جديد باسم مختلف وفي وحدة مختلفة، ثم حاول composer أو fallback أو backend mapper تمريره إلى termination أو geometry أو measurement الذي سيُقيّمه: هل يفشل CI قبل الدمج، مع رسالة تسمي source والrole والـsink والاختبار المطلوب؟

إذا كانت الإجابة ليست «نعم» دون معرفة اسم الحقل مسبقًا، فالخطة لم تُغلق السبب الجذري بعد.
