> Rule #60 — Advisory Sunset Discipline (No Rule Stays Advisory Forever)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #60 — Advisory Sunset Discipline (No Rule Stays Advisory Forever)

> أُسِّسَت **2026-06-04** بَعد rule-system audit كَشَفَ أنّ **12+ rules في `--report` mode** (advisory، continue-on-error) في `.github/workflows/test.yml`. كُلّ rule جَديدَة تُولَد advisory (لأنّ الـ legacy debt كَبير)، ثُمّ تَبقى advisory **بِلا deadline** لِفَترَة غَير مُحَدَّدَة. النَتيجَة: الـ legacy debt يَتَراكَم، الـ rule تَفقُد قُوَّتها، الـ CI أَخضَر لَكِنّ الـ violations الجَديدَة تَمُرّ.

#### القاعِدَة في سَطر واحِد

> **«كُلّ rule في `--report` mode (advisory، continue-on-error) يَجِب أن يَكون لَه `flip_to_blocking_by` deadline صَريح في `docs/system/RULE_ADVISORY_DEADLINES.yaml`. أول 30 يوماً بعد الموعد warning؛ الأيام 31..90 تتطلب تمديداً واحداً موثقاً أو flip؛ وما بعد 90 يوماً release-gate blocker. لا يجوز أكثر من تمديد واحد. الـ rule الجَديد المُضاف كَ advisory يَكتُب deadline = today + 30 يَوم تِلقائياً.»**

> **تقوية جذرية 2026-07-31 — السلامة الزمنية:** الموعد الأصلي
> `flip_to_blocking_by` غير قابل للتعديل، و`current_deadline` يجب أن يساوي
> آخر قيمة في `extension_history` المتسلسل append-only. يقارن CI السجل مع
> قاعدة الحدث الموثوقة (`pull_request.base.sha` أو `push.before`) ويرفض حذف
> entry أو إعادة كتابة الموعد/التاريخ أو الرجوع من `flipped` إلى `advisory`.
> لا تُستخدم مقارنة `HEAD^1` لأنها قابلة للتجاوز بالتزام ثانٍ. عند وجود دين
> قديم كبير يجوز الإغلاق إلى
> `blocking_mode: ratchet` بدل تمديد advisory: تُبصم **كل هويات findings**
> الحالية، وتفشل البوابة عند الإضافة أو تبديل الهوية مع ثبات العدد أو انخفاض
> غير موثّق. التحذير الأخضر يُنشر كـGitHub annotation وفي job summary.

> **توسيع 2026-07-31 — لا gap بلا ساعة:** نطاق Rule #60 لا يقتصر على
> بوابات `--report`. كل entry في `_ENFORCEMENT.yaml::gaps` يحمل
> `priority` و`clock_started_at` و`original_deadline/current_deadline`
> وتاريخ تمديد append-only. الـSLA محسوبة لا حرة:
> `critical=30d`، `high=60d`، `medium=90d`. الموعد صلب: أول يوم بعده
> يحجب CI، ويُسمح بتمديد واحد فقط، مسجل قبل الانتهاء وأقصاه 30 يوماً.
> إنذار الاقتراب خلال 14 يوماً يظهر كـGitHub annotation وفي job summary.

> **تقوية 2026-07-31 — صدق وجود بوابة الـgap:** كل gap تعلن
> `gate_status: planned | partial | exists`. `planned` تعني أن
> `target_gate` غير موجود فعلاً على القرص؛ ظهوره مع بقاء الحالة planned
> يفشل. `partial` و`exists` تتطلبان ملفاً موجوداً ويستدعي المدقق لهما فحص
> المسار نفسه المستخدم في قسم enforced. الدلالة مغلقة: partial يعني أن
> detector أو scope نفسه غير مكتمل، وexists يعني أن أداة النطاق المقصود
> موجودة لكن rollout/الدين/الاختبارات أو الربط الحاجب لم تُغلق بعد.
> الانتقال monotonic فقط: `planned → partial → exists → enforced`؛ الرجوع
> في أي commit مقابل قاعدة PR/push الموثوقة محجوب.

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Rule تُضاف في `--report` mode | entry في `RULE_ADVISORY_DEADLINES.yaml` مَع `flip_to_blocking_by: <today+30d>` + `legacy_violation_count` + `tracking_session` |
| تَجاوُز deadline بِـ ≤ 30 يَوم | warning في CI، لا blocker (grace period) |
| تَجاوُز deadline بِـ > 30 يَوم وَ < 90 يَوم | الـ extension إلزاميّ في الـ YAML مَع `extension_rationale` + `new_deadline` (تأجيل واحِد فَقَط مَسموح) |
| تَجاوُز > 90 يَوم أَو extension ثانٍ | **release-gate blocker** — لا release جَديد حَتّى الـ rule تُفَعَّل blocking أَو الـ legacy debt يُغلَق |
| الدين القديم لا يمكن إغلاقه دفعة واحدة | flip إلى exact-debt ratchet حاجب؛ لا يبقى `--report`، ولا يسمح بدين جديد أو identity churn |
| تعديل موعد أو history | مقارنة قاعدة PR/push الكاملة تحجب إعادة كتابة الأصل أو التاريخ، حتى لو وقع التعديل قبل آخر commit وظل YAML الحالي متسقاً ذاتياً |
| Rule مصنفة `gap` | ساعة صلبة مشتقة من priority + `gate_status` صادق؛ لا tracking بلا موعد، ولا حذف إلا بالنقل إلى `enforced` |
| gap تتجاوز `current_deadline` | blocker من اليوم الأول؛ لا grace أخضر، وتمديد واحد pre-expiry ≤30d |

#### Anti-pattern (founding instance)

```yaml
# .github/workflows/test.yml — 12 instances
- name: Rule #22 — function length
  run: python3 tools/check_function_length.py --report  # ← advisory forever
- name: Rule #50 — workflow gate content
  continue-on-error: true
  run: python3 tools/check_workflow_gate_content.py --report
# ... 10 more similar entries ...
```

الـ pattern: rule founded → advisory لِأنّ legacy debt كَبير → tracking session تُؤَجَّل → الـ rule تَبقى advisory **2026-05-22 → 2026-06-04 (13 يَوم وَ لا flip)**.

#### Pattern Reference + Enforcement

- **Registry جَديد** `docs/system/RULE_ADVISORY_DEADLINES.yaml`:

```yaml
# Schema:
# - rule_number: int
#   gate: <tools/check_*.py>
#   advisory_since: <ISO date>
#   flip_to_blocking_by: <ISO date>
#   legacy_violation_count: int
#   tracking_session: <J-...>
#   extension_count: int (0 = no extension yet)
#   extension_rationale: |  # required if extension_count > 0
#     ...
#   extension_history:       # append-only; length == extension_count
#     - recorded_at: YYYY-MM-DD
#       recorded_in_session: J-...
#       from_deadline: YYYY-MM-DD
#       to_deadline: YYYY-MM-DD
#   blocking_mode: strict | ratchet  # required after status: flipped
```

- **CI gate جَديد** `tools/check_advisory_deadline.py` (blocking):
 1. Reads `RULE_ADVISORY_DEADLINES.yaml`
 2. لِكُلّ entry: يَفحَص `flip_to_blocking_by` vs today
 3. > 30 يَوم → warning
 4. > 90 يَوم OR `extension_count > 1` → fail (release-gate blocker)
 5. يربط `current_deadline` بسلسلة `extension_history` ويرفض تحريك الساعة بلا event.
 6. مع `--base-ref "$RULE_ENFORCEMENT_BASE_REF"` يقارن Git history بقاعدة
    الحدث الموثوقة: `pull_request.base.sha` للـPR و`push.before` للـpush؛
    ويرفض تعديل الموعد الأصلي، حذف entry، تقصير history، أو
    `flipped → advisory`. التشغيل اليدوي يطلب ancestor SHA صريحاً.
 7. يحوّل warning إلى GitHub annotation + job summary حتى لا يضيع داخل job أخضر.

- **الـlegacy-debt blocking helper** `tools/advisory_debt_ratchet.py`:
  يبصم المجموعة المرتبة الكاملة لـerror finding IDs بـSHA-256. يرفض
  count increase، same-count identity churn، وcount decrease بلا تحديث
  baseline + append-only history في التغيير نفسه.
- **ترقية schema v2→v3**:
  `tools/migrate_rule_advisory_deadlines_v2_to_v3.py` fail-closed؛ لا تختلق
  تاريخ تمديد ولا تدّعي أن flip قديم كان strict.
- **ساعة enforcement gaps**:
  `tools/check_rule_enforcement_registry.py --check
  --base-ref "$RULE_ENFORCEMENT_BASE_REF"`
  يتحقق من ساعة كل gap ومن مطابقة `gate_status` لوجود `target_gate`،
  وينشر إنذار 14 يوماً، ويحجب deadline المنتهي أو
  إعادة كتابة الأصل/history أو حذف gap أو تحويلها إلى guidance أو تراجع
  حالة البوابة أو Rule من `enforced` إلى `gap`. داخل GitHub Actions يرفض المدقق baseline
  مفقوداً، ذاتياً (`base == HEAD`)، أو غير مطابق لحمولة الحدث.
- **ترقية enforcement registry v1→v2**:
  `tools/migrate_rule_enforcement_v1_to_v2.py` fail-closed؛ يضيف taxonomy
  والسياسة لكنه لا يخترع priority أو موعداً، ويترك migration debt حتى
  المراجعة البشرية.
- **ترقية enforcement registry v2→v3**:
  `tools/migrate_rule_enforcement_v2_to_v3.py` تصنف الغائب `planned`
  والموجود `partial` تحفظياً؛ لا تختلق `exists` لأن اكتمال detector حكم
  مراجعة دلالية، وتفشل على target غير آمن أو entry غير بنيوي.

- **Founding entries** (12 advisory rules حالياً): Rule #22 (3 entries: function length + 3 duplication checks)، #23، #46، #47، #49، #50، #51، #52، #55، #58

#### F60 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F60 | Permanent/resettable advisory rule أو enforcement gap بلا ساعة أو بحالة بوابة كاذبة: deadline يمكن تحريكه، warning يضيع في green CI، أو اسم target مفقود يبدو كأداة قائمة، أو tracking session يبقى سنوات بلا موعد | Rule #60 advisory schema v3 + enforcement schema v3 + gate-status presence truth + Git-parent immutability + hard gap SLA + visible annotations + strict/ratchet blocking + fail-closed migrations |

#### السُؤال 53 في الـ checklist

**Advisory sunset** — هَل كُلّ rule في `--report` mode لَه entry مع موعد
أصلي ثابت؟ هل `current_deadline` يساوي terminal extension event؟ هل Git
history append-only؟ هل كل موعد منتهٍ أُغلق إلى `strict` أو exact-debt
`ratchet` حاجب؟ هل التحذيرات ظاهرة في job summary؟ وهل أي baseline تحسن
تضيّق في التغيير نفسه بلا السماح باستبدال دين قديم بجديد؟ وهل كل
`_ENFORCEMENT.yaml::gaps` لها priority وساعة صلبة مشتقة و`gate_status`
يطابق وجود الملف، بلا deletion أو guidance demotion أو status/enforced
regression؟

---
