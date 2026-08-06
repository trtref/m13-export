> Rule #58 — Rule-System Self-Audit (Meta-Rule)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #58 — Rule-System Self-Audit (Meta-Rule)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم سَأَل «ما الفجوة في القواعد حتى لم يتم الفحص بهذا المستوى؟» — كَشَفَ أنّ الـ 49 rule كُلُّها structural، الـ Stage 4 audit وَجَدَ 28 findings (semantic + workflow + physics) لا تَكشِفها أَيّ rule قائِمَة. الـ root cause: rule founding methodology = reactive (rule بَعد defect حَيّ). الـ structural defects تُكتَشَف بِسُهولَة (CI fails)، الـ semantic لا (CI passes).

#### القاعِدَة في سَطر واحِد

> **«كُلّ audit دَوريّ (شَهريّ على الأَقَلّ، أَو بَعد كُلّ deep inspection مَن المُستَخدِم) يَجِب أن يُحَلِّل الـ defects المُكتَشَفَة + يُصَنِّفها إلى: (أ) structural (CI تَفشَل)، (ب) semantic (CI تَنجَح، output خاطئ مَفهومياً)، (ج) workflow (data صَحيحَة، gate أَعمى). كُلّ فِئَة بِـ ≥ 3 defects مُتَشابِهَة تَتَطَلَّب rule جَديدَة. الـ audit نَفسه entry في `docs/system/RULE_SYSTEM_AUDIT.yaml`. **بِالإضافَة (J-R7.RULE58.RELEASE-QUESTIONS، 2026-06-05)**: قَبل كُلّ إصدار release (J-RX.Y.0 tag) + قَبل كُلّ توقيع شَهادَة (cert_pack release)، الـ entry الأَحدَث يَجِب أن يَحوي block `release_questions:` بِـ 3 أَجوبَة منسوبة إلى reviewer (لا «n/a»، كُلّ جَواب ≥ 100 حَرف، يَستَشهِد بِـ surface مُحَدَّد). الجواب الفارِغ أَو القَصير = blocker.»**

> **تقوية جذرية 2026-07-31 — النتيجة لا الطقس:** حداثة النص وطوله لا
> تكفيان. كل تدقيق جديد في schema v3 يسجل findings بهويات فريدة، وشدة
> وحالة ومالك وtracker وموعد SLA محسوب. `resolved` يحتاج جلسة مفهرسة
> حالتها `CLOSED/COMPLETE` ودليلين مستقلين من نوع gate+test؛ `open` يبقى محمولاً ولا يستطيع تدقيق
> أحدث إسقاطه؛ وcritical/high المفتوحة تحجب الإصدار والتوقيع. السجل
> التاريخي v2 مبصوم، وكل entries الجديدة append-only مقارنة بقاعدة Git
> الموثوقة. إذا بلغت فئة ثلاثة findings وجب disposition صريح: قاعدة جديدة
> أو تقوية قاعدة موجودة أو إثبات أنها ليست نمطاً واحداً. حقل reviewer
> attribution معلن لا مصادقة هوية؛ لا تدّعي الأداة أنها أثبتت إنساناً من
> قيمة YAML. إغلاق finding مفتوح لا يعيد كتابة entry القديمة: يضيف audit
> جديد event بنفس ID والهوية والموعد الأصلي وينقل الحالة monotonic من
> `open → resolved/accepted_risk`؛ الرجوع أو تبديل الهوية محجوب.

#### الأَسئِلَة الإلزاميَّة الثَلاث (J-R7.RULE58.RELEASE-QUESTIONS، 2026-06-05)

> أُسِّسَت بَعد Stage 5 deep audit (2026-06-05) كَشَفَ أنّ الـ rules كُلَّها reactive — لا تَكشِف **الكَذِب في الأَسماء** + **التَناقُض بَين الادّعاء وَالسُلوك** + **تَفكير الخَصم** + **فَجوَة المَعايير الصِناعيَّة**. الـ cadence الشَهريَّة (Rule #65) لا تَكفي — هذه الفِئات تَتَطَلَّب وَقفَة بَشَريَّة بَعينٍ نَقديَّة قَبل كُلّ release/sign، لَيس بَعد كُلّ deep inspection فَقَط.

الـ 3 أَسئِلَة الإلزاميَّة في كُلّ `RULE_SYSTEM_AUDIT.yaml::entries[].release_questions`:

| # | السُؤال | المَطلوب في الجَواب |
|---|---|---|
| **Q1** | **ما الَّذي قَد يَكذِب هُنا؟** (اسم، عُنوان، عَدّاد، شارَة) | يَستَشهِد بِـ surface مُحَدَّد (file path + selector). يُسَمّي الادّعاء الَّذي قَد يَنحَرِف عَن السُلوك (مَثَلاً: «اسم suite `property-based` يُوحي بِـ Hypothesis-style coverage — الـ implementation يُشَغِّل trajectory واحِدَة فَقَط»). ≥ 100 حَرف. الـ «لا شَيء يَكذِب» = blocker (الـ audit نَفسه فاشِل) |
| **Q2** | **ما الَّذي قَد يَستَغِلُّه شَخص بِنِيَّة سَيِّئَة؟** | يَصِف attack pattern مُحَدَّد (HTTP call، curl bypass، localStorage edit، env override). يَستَشهِد بِـ endpoint أَو UI control. ≥ 100 حَرف. الـ «لا شَيء قابِل لِلاستِغلال» = blocker (Rule #15 root-cause — كُلّ نِظام لَه surface هُجوم) |
| **Q3** | **ما الَّذي يَفتَرِضه المُفَتِّش الصِناعيّ ضِمنياً وَلا نَفعَله؟** | يُقارِن النِظام بِمَعيار صِناعيّ مَسَمّى (DO-178C، MIL-STD-882E، DO-254، ARP4754A). يُسَمّي الـ practice المَفقودَة (MC/DC coverage، mutation testing، model checking، differential testing). ≥ 100 حَرف. «لا شَيء» = blocker (Rule #19 — الـ industry baseline دائماً يَكشِف فَجَوات) |

**العَقد الثُلاثيّ**: كُلّ سُؤال يَتَوَلَّد جَواب منسوب إلى reviewer
(Rule #38 inspection verdict — اتِّساق ≠ اكتِمال). البوابة تفحص الحضور
والطول والاستشهاد، لكنها لا تصادق هوية الكاتب ولا تحكم على جودة التفكير.
الـoutcome gate المستقلة تمنع أن تبقى الإجابات بلا finding قابل للتتبع.

#### Enforcement + F-class

- **CI gate الأَساسيّ (BLOCKING)** `tools/check_rule_system_audit_freshness.py --check` — Rule #65 + J-R7.RULE58.BLOCKING (2026-06-05) — `--check` mode exit 1 لَو `last_audit_date > 30 يَوم` أَو الـ registry بِلا entries؛ `--report` mode يَبقى advisory لِلـ local nudges (exit 0 دائماً)
- **Outcome gate الحاجبة** `tools/check_rule_system_audit_outcomes.py
  --check --base-ref "$RULE_ENFORCEMENT_BASE_REF"` — تفرض schema v3
  والتصنيفات والعدادات وSLA ودليل الإغلاق والجلسة، وتحفظ legacy suffix
  ببصمة وتمنع حذف/إعادة كتابة أي strict audit مقابل قاعدة الحدث الموثوقة.
  `--release-mode` يحجب كذلك critical/high المفتوحة.
- **CI gate الثاني (BLOCKING — release/sign فَقَط)** `tools/check_rule_system_audit_freshness.py --release-mode` (J-R7.RULE58.RELEASE-QUESTIONS، 2026-06-05) — يَفحَص أنّ الـ entry الأَحدَث يَحوي `release_questions:` block بِـ 3 أَجوبَة كامِلَة (Q1/Q2/Q3 ≥ 100 حَرف كُلّ مِنها + يَستَشهِد بِـ surface مَوجود). مُفَعَّل في release-tag workflow؛ cert-pack الحالي archive/tombstone ولا يملك release producer.
- **Registry** `docs/system/RULE_SYSTEM_AUDIT.yaml` — schema_version 3؛
  entries v2 محفوظة كـlegacy suffix مبصومة، وكل تدقيق جديد v3 outcome-bound.
- **Migration** `tools/migrate_rule_system_audit_v2_to_v3.py` تحفظ كل
  legacy entry وتبصمها ولا تختلق finding أو reviewer أو closure evidence.
- **Release wiring** `.github/workflows/release-gate.yml` يشغّل بوابتي
  freshness questions وoutcomes بوضع release. أي producer بديل مستقبلي يجب
  أن يستدعي القرار نفسه قبل كتابة artifact؛ لا يوجد helper ميت داخل
  `cert_pack.py` في Phase 0B.
- **Template** `docs/templates/release_audit_questions.md` يُقَدِّم scaffold لِلـ 3 أَسئِلَة + أَمثِلَة canonical
- **F58** Rule-system drift (reactive-only expansion) **+ doctrinal blind spot** (الـ rules تَحرُس البِنيَة، تَترُك الـ semantic/threat/industry-gap عَمياء) — الـ release_questions block هو الـ structural-meta answer لِلـ doctrinal blind spot
- **السُؤال 51 في الـ checklist** يَتَوَسَّع ضِمنياً: «هَل الـ entry الأَحدَث في `RULE_SYSTEM_AUDIT.yaml` ≤ 30 يَوم + يَحوي `release_questions:` block بِـ 3 أَجوبَة كامِلَة قَبل كُلّ release؟»

#### العَلاقَة بِالـ rules السابِقَة

| Rule | العَلاقَة بِـ #58 |
|---|---|
| **#11** Session Closure | #58 audit ≠ session closure؛ هي meta-level review عَبر sessions |
| **#15** Root-Cause | #58 يُطَبِّق Rule #15 على الـ rule system نَفسها (5-Whys على لِماذا لا rule كَشَفَت). الـ Q1 (ماذا يَكذِب) + Q2 (مَن يُهاجِم) + Q3 (ما المَعيار) هي صِيَغ هَيكَلِيَّة لِـ 5-Whys على الـ rules |
| **#19** Industry-Benchmark Anchoring | الـ Q3 يُجبِر مُقارَنَة الـ pipeline بِمَعيار صِناعيّ مَسَمّى — Rule #19 لِلـ algorithms، الـ Q3 لِلـ pipelines |
| **#38** Inspection Verdict | #58 يَستَخدِم Rule #38 (بَيان نَطاق + عَدّ defects، لا «سَليم بالكامِل») عَلى الـ rule system. الـ release_questions تَفرِض الـ verdict ladder قَبل كُلّ release |
| **#56** Label Semantic Conditional | الـ Q1 (ماذا يَكذِب) امتِداد لِـ Rule #56 — Rule #56 يَفحَص الـ visual labels، الـ Q1 يَفحَص الـ certification names + counters + headers |
| **#65** Proactive Audit Cadence | #65 يَفرِض الـ 30-day cadence (entry-presence). #58 release-mode يَفرِض الـ quality-content لِلـ entries الأَحدَث |
| **#87** Pipeline E2E Chain Integrity | الـ Q2 (ما يَستَغِلّ) يُجبِر فَحص الـ pipeline ضِدّ adversarial scenarios — مُكَمِّل لِـ Rule #87's structural chain check |

---
