> Rule #110 — Evaluation–Execution Causal Separation
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #110 — Evaluation–Execution Causal Separation

> أُسِّسَت **2026-07-14** (J-RULE-CAUSAL-HARDENING) بعد حادثة إسقاط `acceptance.success_radius_m` إلى `target.radius_m` في مسار Qabthah1: نفس القيمة (100 م) استُخدمت شرطَ إنهاء (سطح دخول ينهي المحاكاة) وحدَّ قبول (`100 <= 100`)، فنتج حكم دائري. الرقم حقيقي، والـ backend حقيقي، والحقول موصولة، والاختبارات المحلية خضراء — لكن القياس لم يكن مستقلاً عن سبب توقفه. سؤال المستخدم «ما القاعدة الناقصة؟» كشف أن النظام يحرس **وجود البيانات ووصولها وتأثيرها** لكن لا حارس عام لـ **حفظ الدور الدلالي عبر التحويلات** ولا لـ **استقلال القياس عن معيار تقييمه**.
>

> **«كل threshold أو criterion أو score يُستخدم لتقييم مخرج يجب أن يكون causally downstream من الظاهرة المقاسة: لا يدخل dynamics أو control أو state initialization أو sampling أو termination أو بناء الـ metric الذي سيقيّمه. الاستثناء الوحيد هو شرط تشغيل فيزيائي مصرَّح به (termination/safety-abort)؛ عندها يحمل `causal_role` منفصلاً وverdict منفصلاً، ولا يُعاد تفسير قيمة سطح الحدث كقياس دقة مستقل يثبت نجاح الحد نفسه.»**
>

#### جوهر القاعدة

القواعد السابقة تحرس محاور مختلفة: #14 الشكل/النوع، #16/#98 الوصول، #99 التأثير (أي تأثير)، #36 مصدر الرقم، #102 مطابقة الاسم للدور، #17 وجود المقاييس، #54 صيغة الـ KPI، #74 اتساق الحقول داخل model. لا واحدة منها تحرس **اتجاه التدفق السببي** بين قياسٍ ومعيارِ تقييمه. Rule #110 هي القاعدة المعيارية للحظر؛ القواعد #99/#102/#17/#54/#36 توفّر طبقات الإنفاذ والتفسير.

المعيار الحاسم: **تغيير حدّ التقييم وحده لا يجوز أن يغيّر الظاهرة المقاسة، أو مسار المحاكاة، أو زمن/سبب انتهائها**، إلا إذا كان العقد يصرّح أنه شرط تشغيل فيزيائي — وعندها يُفصَل verdict الحدث الفيزيائي عن verdict الدقة.

#### Taxonomy الأدوار السببية (`causal_role` — قائمة مغلقة، تُدار وفق Rule #62)

`plant_input` · `initial_condition` · `control_command` · `physical_geometry` · `termination_condition` · `safety_abort_threshold` · `evaluation_threshold` · `measurement` · `derived_metric` · `verdict` · `display_only` · `provenance`.

مصفوفة التدفق الافتراضية (كل edge خارجها يحتاج `semantic_conversion` صريحاً + اختباراً سلبياً):

| المصدر | sink مسموح | sink ممنوع |
| --- | --- | --- |
| `evaluation_threshold` | evaluator/verdict/display | plant · control · initial_condition · termination · بناء measurement |
| `physical_geometry` | physics/contact/physical verdict | acceptance threshold إلا بتحويل مصرَّح ومعنى جديد |
| `measurement` | derived_metric/verdict/display | plant_input لنفس التشغيل |
| `verdict` | display/workflow gate | إعادة تشكيل measurement الذي أنتجه |
| `provenance` | identity checks/display/gates | physics إلا selector مصرَّح ومختبَر |

#### الممنوع

- source واحد يتفرّع (fan-out) إلى `evaluation_threshold` و`termination_condition`/`physical_geometry` معاً بلا عقد فصل.
- `evaluation_threshold` يدخل dynamics/control/initial-condition/termination/بناء الـ metric.
- استخدام قيمة سطح حدث فيزيائي (`physical_geometry`/`termination_condition`) كقياس دقة (CPA) مستقل.
- إصدار pass/fail بينما `evaluation_status != evaluated` (القياس غير قابل للتقييم أو نافذته قطعتها العتبة نفسها).
- allow-list دائم للخلط السببي بحجّة backward-compat (كل استثناء يحمل `remove_by_session`).

#### النمط الصحيح

- كل حقل حساس يحمل `causal_role` في `SEMANTIC_ROLE_REGISTRY.yaml`؛ كل mapping site (composer/adapter/fallback/request-builder/response-mapper) مسجَّل بأدواره المصدر والمقصد.
- كل decision KPI له عقد في `EVALUATION_CAUSAL_CONTRACTS.yaml` يسمّي: metric + threshold + evaluator + observation_basis + termination_dependencies + forbidden_threshold_influences + independence test.
- Rule #99 v2: كل input يحمل expected influence signature (`must_change` / `may_change` / `must_not_change` + tolerance) + اختبار A→B→A حتمي.
- عند لزوم شرط تشغيل فيزيائي: `causal_role: termination_condition|safety_abort_threshold` + verdict منفصل + fixtures غير متماثلة (القيمة نفسها في دورين ممنوعة).

#### العلاقة مع القواعد الأخرى

- **#99**: تُرقّى من «أي تأثير» إلى «توقيع تأثير» (must/may/must-not-change) — طبقة الإنفاذ السلوكية لـ #110.
- **#102**: تُوسَّع لتغطية composers/adapters/fallbacks/mappers؛ تحرس حفظ الدور عبر التحويل الذي يمنعه #110 من الانحراف.
- **#17**: يضيف `evaluation_status` (evaluated/not_evaluable/not_applicable) — يمنع verdict دائري.
- **#54**: يسجّل observation window + termination_dependencies — الاسم لا يطابق التعريف إذا قطعت العتبة نافذة الرصد.
- **#36**: يرتقي من source-provenance إلى causal-provenance (independence عن grading threshold).
- **#61**: يضيف scope `semantic_boundary` (composers/mappers/resolvers) للـ coverage ratchet.
- **#41/#74**: تبقيان في نطاقيهما وتضيفان cross-reference إلى #110 للعلاقات السببية العابرة للنماذج.

#### Pattern Reference

- **founding anti-pattern**: مسار كاتالوج Qabthah1 — `RecommendedMission.acceptance.success_radius_m` (`evaluation_threshold`) يصل إلى `StationaryTargetSpec.radius_m` (`physical_geometry`/`termination_condition`) عبر الإسقاط، فيُنهي سطح 100 م المحاكاة ثم يُقيَّم بـ `100 <= 100`.
- **corrected model**: دوران منفصلان (`area_geometry_radius_m` + `area_acceptance_radius_m`) أو تعريف صريح `area_entry` verdict؛ CPA يُقاس مستقلاً عن سطح الإنهاء. الخطة: `PLANS/SEMANTIC_CAUSAL_RULE_HARDENING/00_SEMANTIC_CAUSAL_RULE_HARDENING_PLAN.md`.

#### F110

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F110 | Evaluation–execution causal coupling: عتبة تقييم (أو نتيجة/score) تدخل الـ plant/control/termination/بناء الـ metric الذي ستقيّمه، أو تُستخدم قيمة سطح حدث فيزيائي كقياس دقة مستقل — فيصير الحكم دائرياً بينما كل بوابات الشكل/الوصول/التأثير خضراء. | Rule #110 + `SEMANTIC_ROLE_REGISTRY` + `EVALUATION_CAUSAL_CONTRACTS` + `check_semantic_role_flow.py` + `check_evaluation_causality.py` + Rule #99 v2 signature + A→B→A non-interference test |

#### السُؤال 110 في الـ checklist

**Evaluation–Execution Causal Separation (Rule #110)** — لكل threshold/criterion/score يقيّم مخرجاً: هل هو causally downstream من الظاهرة المقاسة فقط؟ هل يدخل أياً من plant/control/init/sampling/termination/بناء الـ metric؟ هل أي source يتفرّع إلى دورين متعارضين (evaluation + termination) بلا عقد فصل؟ هل قيمة سطح حدث فيزيائي تُنتحَل كـ CPA؟ هل A→B→A يعيد نفس fingerprint عند تغيير العتبة وحدها؟ السؤال الحاسم: «لو غيّرتُ حدّ التقييم وحده، هل يتغيّر ما يُقاس أو متى/لماذا توقّف، أم يبقى القياس مستقلاً ولا يتغيّر إلا الـ verdict؟»

---
