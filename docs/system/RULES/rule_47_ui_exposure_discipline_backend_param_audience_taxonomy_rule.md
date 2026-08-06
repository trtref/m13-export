> Rule #47 — UI Exposure Discipline (Backend Param Audience Taxonomy + Rule #16 Backward)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #47 — UI Exposure Discipline (Backend Param Audience Taxonomy + Rule #16 Backward)

> **تَقوية جَذريّة 2026-07-22** بَعد اكتشاف أنّ إضافة مُكامل عددي جديد أُغلِقت أولاً داخل القلب/الربط فقط، مع أنّ المطلوب ميزة يختارها المشغّل بجوار باقي المكاملات. القواعد #1/#10/#16/#49 كانت تمنع واجهة بلا backend أو backend بلا consumer، لكنّها لم تُجبر الإضافة نفسها على إعلان هل هي للمشغّل أم داخلية، ولم تُغلق الطبقات كلها كوحدة ذرّية واحدة.

> **«كل capability أو algorithm أو enum value جديد يعلن `audience` صراحة في `docs/system/CAPABILITY_EXPOSURE_CONTRACTS.yaml`. إذا كان `operator` فلا يكتمل إلا في التغيير نفسه عبر C++ → binding → server → schema → UI → E2E، مع اختبار UI واختبار طرفي حقيقي. وإذا كان `internal_only` فيجب تبرير ذلك وحارس fail-closed يمسح طبقات الربط والخادم والمخطط والواجهة ويمنع تسرب أي token عام. لا إغلاق جزئي ولا وعد بواجهة لاحقة.»**

#### عقد الحقول القائم (محفوظ، لا تستبدله التقوية)

كل حقل Pydantic جديد في مسار DAL ≥ B التشغيلي يظل ملزماً بوسم
`json_schema_extra.audience` من المجموعة المغلقة:
`operator | expert | design_time | deprecated`.

| audience للحقل | الالتزام |
|---|---|
| `operator` | Vue input في الصفحة المناسبة + `ModifiedBadge` + `UI_RUNTIME_REACH.yaml::status:wired` + mount/wire test في التغيير نفسه |
| `expert` | الوصف يسمي `Consumer:` الحقيقي + entry في `EXPERT_PARAMS.yaml` ويبرر عدم إظهار knob للمشغّل |
| `design_time` | ممنوع في `RunRequest` والمسار التشغيلي إلا باستثناء دلالي مسجل ومحروس وفق Rule #83 |
| `deprecated` | entry في `MOCK_DEBT.yaml` مع `remove_by_session` |

البوابة القائمة `tools/check_param_audience.py` تحرس هذا العقد على
`schemas.py` و`gnc_config.py` و`vehicles.py` و`missions.py` وطبقات verify/cert/hardware
وكل `*_overrides.py`. التقوية أدناه تضيف مستوى feature/capability فوقه؛ فلا يجوز
لعقد capability أن يستخدم اكتماله ذريعة لترك field بلا audience، ولا العكس.

#### التصنيف الإلزامي

| `audience` | المعنى | شرط الإغلاق |
|---|---|---|
| `operator` | خيار/خوارزمية/قدرة يختارها أو يراها المشغّل | الطبقات الست `core_cpp/binding/server/schema/ui/e2e` + UI test + E2E test في العقد نفسه، و`atomic_change: true` |
| `expert` | قدرة API/CLI متقدمة لمهندس مهمة أو باحث | consumer صريح + rationale يمنع تحويلها تلقائياً إلى UI clutter |
| `design_time` | أداة توليد/تحليل خارج مسار التشغيل | تبقى في design/tooling ولا تُعرض كخيار runtime |
| `internal_only` | تفصيل تنفيذ لا يمثل قدرة عامة | rationale + implementation evidence + `public_leak_guard` يمسح public roots بحثاً عن forbidden tokens |
| `deprecated` | قدرة مجدولة للإزالة | عقد deprecated + دين إزالة بتاريخ/جلسة واضحة |

#### الإغلاق الذري الإلزامي

أي إضافة operator-facing لا تُعد «مكتملة» إذا غابت طبقة واحدة من:

1. `core_cpp`: الرمز العلمي والتنفيذ الفعلي في الـ hot path.
2. `binding`: الربط الذي ينقل الاختيار إلى الطبقة التالية.
3. `server`: dispatch/translation يرفض المجهول بصوت واضح.
4. `schema`: closed enum/Literal موحّد على الـ wire.
5. `ui`: خيار ظاهر وقابل للوصول إلى جوار الخيارات النظيرة.
6. `e2e`: اختيار non-default يصل إلى التنفيذ الحقيقي ويغير المسار المتوقع.

تأجيل الواجهة أو الاختبار إلى جلسة لاحقة يعني أن الـ capability **جزئية ومفتوحة**، حتى لو نجحت اختبارات القلب. الاسم العلمي العام هو الذي يعبر الطبقات؛ أسماء مصدر تاريخي أو profile داخلي لا تصبح اسماً عاماً للقدرة (Rule #35).

#### حارس internal-only

`internal_only` ليس اختصاراً لتجنب بناء الطبقات. العقد يجب أن يسمي:

- `rationale` يشرح لماذا لا تمثل القدرة قراراً للمشغّل.
- `implementation` كمرجع `path:fragment` حقيقي.
- `public_leak_guard.forbidden_tokens`.
- `public_leak_guard.roots` التي تشمل كل موضع عام محتمل (binding/server/schema/UI).

إذا ظهر token محظور في أي public root تفشل البوابة. لا allow-by-silence، ولا `internal_only` مع `layers.ui` أو `layers.server`.

#### Enforcement

- السجل السلطوي: `docs/system/CAPABILITY_EXPOSURE_CONTRACTS.yaml`.
- البوابة الحاجبة: `python3 tools/check_capability_exposure_contracts.py --check`.
- اختبارات البوابة: `tools/tests/test_check_capability_exposure_contracts.py` (Rule #59): missing layer، missing UI/E2E proof، non-atomic operator، stale fragment، invalid taxonomy، duplicate id، internal leak، missing guard، live registry.
- field-level Pydantic audience يبقى محروساً بواسطة `tools/check_param_audience.py`; سجل capability لا يستبدله، بل يرفع Rule #47 من field-level إلى feature-level.
- منذ **2026-07-31** يعمل field-level gate في CI بوضع
  `--ratchet` الحاجب: خط الأساس السلطوي هو **2338** هوية error ببصمة
  SHA-256 في `RULE_ADVISORY_DEADLINES.yaml`. أي مخالفة جديدة، أو استبدال
  مخالفة قديمة بأخرى مع بقاء العدد، يفشل CI. وعند إصلاح مخالفة يجب خفض
  الخط الأساس وإضافة حدث history مُراجَع في التغيير نفسه؛ `--report` لم
  يعد مسار CI. بعد بلوغ الصفر يتحول إلى `--check` الصارم.
- العلاقة:
  - #1: backend أولاً، و#47 تفرض اكتمال بقية الطبقات في التغيير نفسه.
  - #4: تصريح full-stack يصبح evidence قابل للتنفيذ لا claim.
  - #10/#49: consumer موجود وقابل للوصول.
  - #16: UI option يصل إلى hot path؛ #47 تضيف الاتجاه العكسي للقدرة كلها.
  - #61: كل فئة capability مسجلة في coverage، ولا founding-instance-only.

#### F47-CAP fault class

| F# | الفئة | الحارس |
|---|---|---|
| F47-CAP | Partial capability exposure: algorithm/enum lands in core أو binding فقط؛ أو operator choice بلا UI/E2E؛ أو internal-only label بلا guard فيتسرب لاحقاً إلى wire/UI | `CAPABILITY_EXPOSURE_CONTRACTS.yaml` + `check_capability_exposure_contracts.py --check` + Rule #59 tests + Rule #61 coverage |

### تعديل سلطوي 2026-08-04 — الجمهور يحمل domain authority

`operator` القديمة لا تكفي وحدها. كل surface/field يعلن أحد
`design_engineer | release_engineer | flight_operator | board_runtime | internal_only`.
Design inputs تؤثر simulation/evidence ولا تعد board effect؛ release inputs
تدخل compiler/approval؛ flight-operator inputs تنشئ OperationalMission في GCS
قبل T-0؛ board-runtime fields تعيش في package typed مع loader وconsumer.
لا يوجد Promote/Copy من SimulationScenario إلى OperationalMission، ويعرض UI
authority disclosure قرب موضع القرار.
