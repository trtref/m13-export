> Rule #119 — Dimensional & Frame Safety Gate (Units/Frames Verified Across Wires, Not Just Documented)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #119 — Dimensional & Frame Safety Gate (Units/Frames Verified Across Wires, Not Just Documented)

> أُسِّسَت **2026-07-25** بعد تدقيق نظام القواعد (Rule #58): §6.5 توثّق اصطلاحات الأطر المرجعية operator-facing، وRule #25 يفرض لواحق الوحدات في أسماء المتغيرات (`_m`/`_s`/`_rad`)، لكن **لا قاعدة ولا بوابة CI** تتحقق آلياً من تطابق الوحدة/الإطار عبر الأسلاك (wire boundaries): C++ struct ↔ Python spec ↔ YAML catalog ↔ JSON API ↔ TS/Vue display. الاصطلاح موثَّق والتسمية مفروضة، لكن لا حارس يمنع أن يُرسِل منتِجٌ `_ft` ويقرأ مستهلِكٌ `_m`، أو أن تُرسَل زاوية `from vertical` وتُقرأ `from horizontal` بلا helper. هذا هو صنف **Mars Climate Orbiter** بالضبط (1999: `lbf·s` مقابل `N·s` عبر الحدّ → فقدان المركبة) — كل طرف «صحيح» محلياً، والكارثة في الوصلة. §6.5 نفسها وثّقت الـ anti-pattern (`90 − attitudeDeg` inline) لكن كدرس تاريخيّ لا كبوابة تمنع تكراره.
>

#### القاعِدَة في سَطر واحِد

> **«كُلّ wire field يحمل بُعداً/وحدةً مُعلَنة (Rule #25 suffix) وإطاراً مرجعياً مُعلَناً حيث ينطبق (`_ned`/`_body`/`_ecef`/`_enu`)، مُسجَّلاً في registry آليّ القراءة. كُلّ وصلة producer→consumer عبر حدّ (struct/Python/YAML/API/TS) تُتحقَّق آلياً: الوحدة والإطار يجب أن يتطابقا طرفَي السلك، وإلّا يوجد helper تحويل مُسجَّل واحد (Rule #23، §6.5) يعيش على الحدّ. بوابة CI تبني رسم producer-consumer وتفشل fail-loud عند أيّ mismatch بلا helper مُسجَّل. لا تحويل inline (`90 − x`، ضرب scale مبعثر) — التحويل فقط عبر helper canonical. الاصطلاح الموثَّق بلا بوابة تحرسه = مخالفة (نظير Rule #118: القابل للفحص يُفحَص لا يُفترَض).»**
>

#### جوهر القاعدة

الكارثة في الوصلة لا في الطرف: كل مكوّن سليم محلياً، والخطأ في unit/frame mismatch عبر السلك. §6.5 يوثّق «ماذا»؛ Rule #119 يفرض «تحقّقاً آلياً» — الوثيقة اصطلاح، والقاعدة حارس (نظير علاقة Rule #109/#118: الادّعاء القابل للفحص يُفحَص لا يُفترَض).

- **الإطار جزء من البُعد:** `pos_m` في `ned` ≠ `pos_m` في `body`. الوحدة وحدها لا تكفي — لا بدّ من الإطار.
- **الخطأ عبر الحدود صامت على الـ host:** كل طرف يُجمَّع ويمرّ محلياً؛ الـ mismatch يظهر فقط في الطيران (نفس صنف Fissure «سليم على host، يفشل في الميدان»).
- **التحويل الوحيد المسموح عبر helper مُسجَّل** (Rule #23) — لا `90 −` ولا scale مبعثر (§6.5 anti-pattern الحيّ).

#### الشروط الإلزامية الخمسة

| الحقل | الفحص | الفشل عند |
| --- | --- | --- |
| **Unit annotation** | كل scalar/vector في wire schema (C++ struct / YAML / API / TS) له `unit` في الـ registry | حقل DAL ≥ B بلا وحدة مُعلَنة |
| **Frame annotation** | كل vector/angle مكانيّ له `frame` مُعلَن (`ned`/`body`/`ecef`/`enu`/`compass`/`horizontal`) | vector مكانيّ بلا frame |
| **Cross-wire unit match** | `producer.unit == consumer.unit` عبر كل edge في الرسم | mismatch بلا registered conversion helper |
| **Cross-wire frame match** | `producer.frame == consumer.frame` أو transform مُسجَّل | frame mismatch بلا transform |
| **Conversion via helper only** | لا `90 −`/scale inline؛ التحويل في `@/lib/` أو boundary layer مُسجَّل | تحويل inline مكتشَف (AST/grep) |

#### الممنوع

- wire field DAL ≥ B بلا `unit` (أو vector مكانيّ بلا `frame`) في الـ registry.
- إرسال `_ft`/`° from vertical` وقراءته كـ `_m`/`° from horizontal` بلا helper مُسجَّل (صنف Mars Climate Orbiter).
- تحويل inline (`90 − x`، `* 0.3048`، `deg2rad` يدويّ مبعثر) بدل helper canonical (§6.5، Rule #23).
- إضافة field جديد لكتالوج/API/struct بلا تسجيله في الـ dimensional registry.
- «اختراع مرجع جديد» لكل صفحة (§6.5 subagent rule) بلا صفّ في جدول §6.5 + helper.
- تليين البوابة صامتاً عند mismatch (threshold/whitelist creep — ممنوع).

#### النمط الصحيح

- registry `docs/system/DIMENSIONAL_REGISTRY.yaml` يربط كل wire field باسمه الـ canonical → `{unit, frame, helper?}`. البناء يستخرج الحقول من C++ structs + Python specs + YAML catalog schema + OpenAPI + TS types → يبني producer-consumer graph → `tools/check_dimensional_consistency.py` يفشل عند أيّ edge mismatch بلا helper.
- الأطر operator-facing يبقى مصدرها §6.5 (canonical convention table)؛ Rule #119 = البوابة التي تحرسها. أيّ frame جديد يُضاف لجدول §6.5 أولاً ثم للـ registry.

```yaml
# ✅ DIMENSIONAL_REGISTRY.yaml — كل wire field مُعلَن
fields:
  launch_elevation_deg:
    unit: deg
    frame: horizontal        # ° from horizontal (§6.5 canonical)
    helper: "@/lib/launchElevation.ts"   # passthrough + clamp
  vehicle_pos:
    suffix: _m
    unit: m
    frame: ned
  alpha_deg:
    unit: deg
    frame: body              # body-axis to relative wind
edges:                        # producer → consumer عبر الحدّ
  - from: "cpp:LaunchSetup.launch_elevation_deg"
    to:   "py:LaunchSetupSpec.launch_elevation_deg"
    # unit=deg frame=horizontal طرفَيه → PASS (passthrough)
```

```python
# ❌ Mars Climate Orbiter class — mismatch صامت عبر السلك
thrust_ns = spec.thrust_lbf_s          # lbf·s يُقرأ كأنه N·s → خطأ 4.448×
elev = 90 - attitude_deg               # frame flip inline (§6.5 anti-pattern)

# ✅ عبر helper مُسجَّل + وحدة/إطار مُعلَنان
thrust_ns = to_newton_seconds(spec.thrust_lbf_s)          # helper مُسجَّل في registry
elev = launch_elevation.clamp(spec.launch_elevation_deg)  # passthrough، لا 90−
```

#### Anti-patterns التي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
| --- | --- | --- |
| field بلا `unit`/`frame` في schema | مُعلَن في `DIMENSIONAL_REGISTRY.yaml` | mismatch عبر السلك يمرّ صامتاً |
| `thrust_lbf_s` يُقرأ `thrust_ns` مباشرة | helper `to_newton_seconds` مُسجَّل | Mars Climate Orbiter بالضبط |
| `90 - attitude_deg` inline | `@/lib/launchElevation` helper | drift + duplication (§6.5) |
| اسم `mass`/`t` بلا suffix | `mass_kg`/`t_s` (Rule #25) | البُعد غير محدّد → لا يُفحَص |
| `pos_m` بلا frame tag | `pos_m`  • `frame: ned` | نفس الوحدة بإطارين مختلفين = كارثة |
| فحص طرف واحد فقط | producer-consumer graph كامل | الخطأ في الوصلة لا في الطرف |

#### Enforcement (مُجَدوَل J-R8.RULE119.1 .. J-R8.RULE119.4 — **4 sessions جَديدَة**)

- **J-R8.RULE119.1** registry schema (~3h): أنشئ `docs/system/DIMENSIONAL_REGISTRY.yaml` + validator (`unit` من قائمة SI مغلقة، `frame` من enum مصدره §6.5). seed من §6.5 conventions + Rule #25 suffixes الموجودة.
- **J-R8.RULE119.2** extractors (~6h): parsers تستخرج wire fields من C++ structs (libclang/regex) + Python dataclasses + YAML catalog schema + OpenAPI/TS types → موحّدة إلى `(field, unit, frame)`.
- **J-R8.RULE119.3** `tools/check_dimensional_consistency.py` (~5h): يبني producer-consumer graph من الـ edges، يفشل عند unit/frame mismatch بلا helper مُسجَّل. `MOCK_DEBT.yaml::dimensional_waiver` للـ legacy.
- **J-R8.RULE119.4** inline-conversion linter (~3h): AST/grep يمنع `90 −`، scale factors مبعثرة، `deg2rad` يدويّ خارج `@/lib/` — يوجّه لـ helper مُسجَّل. wire البوابات في `.github/workflows/test.yml` كـ blocking.

**ملاحظة**: جدول §6.5 conventions يصبح مصدر seed للـ frame enum؛ أيّ frame جديد يُضاف للجدول أولاً (§6.5 subagent rule) ثم للـ registry.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العلاقة |
| --- | --- |
| **§6.5** Frame Conventions | يوثّق الاصطلاح canonical ↔ **#119** البوابة التي تفرضه آلياً عبر الأسلاك |
| **#25** Self-Documenting (unit suffix) | يفرض `_m`/`_s` في الأسماء ↔ **#119** يرفعه لبوابة cross-wire تتحقق من التطابق الفعليّ |
| **#23** Shared Helper | التحويلات تعيش في `@/lib/` مكاناً واحداً ↔ **#119** يفرض أن كل تحويل عبر helper مُسجَّل لا inline |
| **#118** Budget-Measured | القابل للقياس يُقاس ↔ **#119**: القابل للفحص (unit/frame) يُفحَص لا يُفترَض |
| **#59** Test-the-Tester | البوابة نفسها + helpers التحويل تحتاج اختباراتها |
| **#12** Adversarial Inputs | اختبار الـ helpers عند حدود الإطار/الوحدة (round-trip + sentinel + NaN) |
| **#8** Target Profile | نفس الحقل قد يختلف إطاره per-profile → الـ registry per-wire |
| **#38** Honesty | mismatch مُخفى = «يبدو متطابقاً وليس» — **#119** يغلقه |

#### F119 fault class

| F# | الفِئَة | الحارِس |
| --- | --- | --- |
| F119 | Silent dimensional/frame mismatch across a wire: منتِجٌ يرسل بوحدة/إطار (`lbf·s`، `° from vertical`، `body`) ويقرؤه مستهلِكٌ بآخر (`N·s`، `° from horizontal`، `ned`) بلا helper تحويل — كل طرف يُبنى/يمرّ محلياً بينما الوصلة خاطئة (صنف Mars Climate Orbiter 1999). الاصطلاح موثَّق في §6.5/Rule #25 لكن لا بوابة تقارن طرفَي السلك. | Rule #119 + `DIMENSIONAL_REGISTRY.yaml`  • `tools/check_dimensional_consistency.py` (producer-consumer graph) + inline-conversion linter + `MOCK_DEBT.yaml::dimensional_waiver` |

#### السُؤال 119 في الـ checklist

**Dimensional & Frame Safety (Rule #119)** — لكل wire field DAL ≥ B: هل الوحدة والإطار مُعلَنان في الـ registry؟ هل كل وصلة producer→consumer مُتحقَّق منها آلياً (تطابق أو helper مُسجَّل)؟ هل التحويلات كلها في helpers لا inline؟ السؤال الحاسم: «لو غيّر أحدهم غداً وحدة/إطار طرفٍ واحد من سلك (مثلاً `_m`→`_ft` أو `ned`→`body`)، هل تفشل CI فوراً، أم يكتشفها المشغّل فقط عند انحراف الصاروخ في الميدان (Mars Climate Orbiter)؟»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-119` لِسياق التَأسيس + درس Mars Climate Orbiter + الـ timeline التاريخيّ.
>

---
