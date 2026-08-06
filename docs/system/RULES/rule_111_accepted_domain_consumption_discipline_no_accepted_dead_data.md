> Rule #111 — Accepted-Domain Consumption Discipline (No Accepted Dead Data)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #111 — Accepted-Domain Consumption Discipline (No Accepted Dead Data)

> أُسِّسَت **2026-07-15** (J-RULE111.ACCEPTED-DOMAIN) بعد اكتشاف أن جداول الإيروديناميك تقبل محور `alpha_deg` موقّعاً وتحفظ صفوفه السالبة، ثم يستعلم runtime بـ `abs(alpha)` ويعيد الإشارة خارج الجدول. كان الجدول ككل مؤثراً، لذلك Rule #99 field-level تمر، لكن partition السالب نفسه ميت. المثال الدامغ: `CM(-20°)=CM(+20°)=-19.69147`، بينما المسار القديم أعاد بناء `CM(-20°)=+19.69147`؛ نتيجة finite وحتمية لكنها خاطئة دلالياً.
>

> **«كل input مركّب يقبله DAL ≥ B — grid/table/array/schedule/phase map/axis — يجب أن يعلن عقد المجال والتحويل. كل partition أو درجة حرية مستقلة يقبلها العقد يجب أن تكون قابلة للاستعلام والتأثير محلياً: تغييرها وحدها يغيّر target query المقصود ولا يغيّر partition منفصلة. ما لا يستطيع المستهلك استهلاكه يجب رفضه عند boundary برسالة fail-loud؛ لا يجوز قبول بيانات ثم إسقاط تمييزاتها بصمت.»**
>

#### جوهر القاعدة

Rule #98 تثبت وصول الحقل، وRule #99 تثبت أن الحقل ككل يؤثر، لكن كليهما قد يمر إذا كان نصف جدول فقط حياً. Rule #111 تنقل الإثبات إلى **داخل الحقل**: الصفوف، الخلايا، فروع enum، القنوات، المراحل، ومناطق المجال. التحويل من authored domain إلى consumer domain يجب أن يكون injective على التمييزات المقبولة؛ أي collapse مثل `abs/clamp/round/first-only/projection` يحتاج quotient/symmetry contract صريحاً ومتحققاً، وإلا فهو accepted dead data.

#### Taxonomy العقد الدلالية (قائمة مغلقة — Rule #62)

- `direct_signed`: الإحداثي الموقّع يُستعلم كما أُلّف؛ لا sign restoration خارجي.
- `magnitude_even`: المستهلك يعمل على المقدار ودالة المعامل even؛ الصفوف السالبة إما ممنوعة أو يجب إثبات تكافؤها `f(-x)=f(+x)` عند boundary.
- `magnitude_odd`: المستهلك يعمل على المقدار مع استعادة إشارة مصرّح بها؛ يجب إثبات `f(-x)=-f(+x)` أو منع الصفوف السالبة.
- `direct_indexed`: كل index/channel/phase مستقل ويُستهلك مباشرة.

عقد المجال منفصل عن تحويل convention/frame الفيزيائي. مثال: الاستعلام signed لـ `CN` ثم تحويل catalog-normal إلى body-Z مسموح؛ تحويل frame لا يبرر طيّ `alpha` بـ `abs`.

#### الشروط الإلزامية

1. كل input مركب يعلن `granularity: partition` و`semantic_contract` في `INPUT_INFLUENCE_REGISTRY.yaml` أو في schema أحادية المصدر مرتبطة به.
2. لكل partition مستقلة: `partition_selector` + perturbation + `target_query` (`must_change`) + `isolation_query` (`must_not_change`) + tolerance محلية؛ ويجب أن يكون target وisolation غير متطابقين.
3. الاختبار يغيّر partition واحدة فقط، يثبت تغير الاستعلام المستهدف، ويثبت bit-exact/tolerance عدم تسرب التأثير إلى partition المنفصلة.
4. العقود coupled (مثل CN/CM على محور alpha واحد) يجب أن تتطابق؛ الخلط يُرفض عند construction.
5. baseline عند الصفر أو cancellation يمنع الاعتماد على KPI نسبي عام؛ الاختبار يكون عند knot/query محلي أو absolute tolerance معلنة.
6. أي quotient mapping (`abs`, folding, bucketing) يتحقق من equivalence relation عند boundary عبر `equivalence_assertion_tokens` إلزامية؛ violation = reject، لا warning.

#### الممنوع

- قبول signed rows ثم استعلام `abs(x)` لأن الصف الموجب وحده «يكفي».
- نجاح differential test على aggregate output بينما partition كاملة لا تؤثر.
- reconstruct sign خارج الجدول دون `magnitude_odd` contract موثق ومختبر.
- clamp أو projection يجعل قيمتين مقبولتين indistinguishable بلا عقد equivalence.
- exemption دائم بحجة legacy؛ إما contract حقيقي أو رفض أو debt مؤقت بموعد إزالة.

#### الإنفاذ

- `docs/system/INPUT_INFLUENCE_REGISTRY.yaml`: schema extension `granularity: partition` + العقد/الـselectors/target/isolation.
- `tools/check_input_influence.py`: Rule #111 partition validation؛ يرفض عقداً خارج taxonomy، أو target/isolation متطابقين، أو assertions مكررة/ناقصة، أو عقد magnitude بلا equivalence proof.
- `tools/tests/test_check_input_influence.py`: اختبارات البوابة السلبية والإيجابية (Rule #59).
- founding runtime proofs: `NegativeSignedRowHasIndependentRuntimeInfluence` و`SignedCnqConsumesNegativeAlphaRow` في `core_cpp/tests/test_aerodynamics.cpp`.
- Rule #61 scope entry يعلن coverage المؤسس ويُبقي converse scanner لاكتشاف inputs المركبة غير المسجلة كدين critical ظاهر؛ لا يُدّعى repo-wide discovery قبل بنائه.

#### العلاقة مع القواعد الأخرى

- **#44** تمنع dead source code؛ **#111** تمنع dead accepted data.
- **#98** field structural reach؛ **#99** field behavioral effect؛ **#111** partition-local influence + non-interference.
- **#102** يثبت صحة معنى العقد؛ **#111** يثبت أن المستهلك يحترم تمييزاته.
- **#13** يفرض fail-loud عند عدم إمكانية الاستهلاك؛ **#20** يثبت A→B→A والحتمية لكنه لا يبرر deterministic wrong result.
- **#14/#64/#100** تفرض بقاء عقد المجال متطابقاً عبر Python/C++/WASM ومسارات التشغيل والتصميم.
- **#108** يفرض مصدر الحقيقة الفيزيائية؛ **#111** يضمن أن كل درجات حريته المقبولة تصل بلا طيّ صامت.

#### F111

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F111 | Accepted-domain collapse: input مركب صحيح بنيوياً ومؤثر ككل، لكن consumer يطوي أو يهمل partition/row/channel مقبولاً، فتظل البيانات حية في loader وميتة في الاستعلام. | Rule #111 + partition contract registry + local differential `must_change` + isolation `must_not_change` + boundary equivalence validation + Rule #59 gate tests |

#### السُؤال 111 في الـ checklist

**Accepted-Domain Consumption (Rule #111)** — لكل grid/table/array/schedule/axis: ما عقد المجال؟ هل mapping إلى consumer injective، أم quotient مصرح ومتحقق؟ هل لكل partition مقبولة اختبار يغيّرها وحدها ويثبت target change + disjoint non-change؟ هل توجد rows تُحمّل ولا يمكن لأي query الوصول إليها؟ هل `abs/clamp/round/fold/projection` يزيل تمييزاً authorable بلا validation؟ السؤال الحاسم: «لو غيّرتُ هذه الخلية/المرحلة/القناة وحدها، هل يتغير الاستعلام الذي يفترض أن يقرأها فقط، أم أن النظام قبل بيانات ميتة؟»

---
