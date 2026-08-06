> Rule #118 — Static Resource Budget Discipline (Flash / RAM / CPU Per-Board + WCET Measured, Not Claimed)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #118 — Static Resource Budget Discipline (Flash / RAM / CPU Per-Board + WCET Measured, Not Claimed)

> أُسِّسَت **2026-07-25** بعد تدقيق نظام القواعد (Rule #58): يوجد `docs/system/FLASH_PARTITION_LAYOUT.md` + `docs/system/LINUX_RT_BUDGET.md` + `docs/system/wcet_baselines/` كوثائق، لكن **لا قاعدة ولا بوابة CI** تفرض ميزانية موارد ثابتة لكل بوردة. Rule #26 يحرس **temporal determinism** (لا heap بعد init، recursion ممنوعة، loops محدودة) — أي أن زمن التنفيذ محدود *منطقياً* — لكنه **لا يقيس الحجم المطلق**: الـ firmware قد يتضخّم حتى يتجاوز flash البوردة، أو الـ `.data`/`.bss`/stack يتجاوز RAM، أو مجموع (WCET × rate) يتخطّى 100% من ميزانية المعالج — وكلّها تمرّ صامتة حتى الـ flash/boot الفعليّ على العتاد (نفس صنف Fissure «يبدو ناجحاً على host، يفشل على board»). الـ WCET له baselines مكتوبة يدوياً في `wcet_baselines/` لكن **لا harness يقيسها آلياً ويفشل عند الانحدار** — رقم كتبه أحدهم ولم يقِسه أحد (نظير F109 مطبَّقة على الموارد).
>

#### القاعِدَة في سَطر واحِد

> **«كُلّ بوردة (`embedded/boards/<id>/board.yaml`) تُعلِن ميزانية موارد صريحة: `flash_budget_bytes` + `ram_budget_bytes` (+ `stack_budget_bytes` لكل task) + `cpu_budget_pct` (نسبة زمن الـ core المسموح بها عبر كل معدّلات الجدولة) + `wcet_budget_us` لكل hot path. البناء يقيس الاستهلاك الفعليّ (linker `.map` + `-fstack-usage` + call-graph + WCET harness على cycle counter) ويفشل fail-loud إن تجاوز أياً منها سعة العتاد الحقيقية. الميزانية المُعلَنة القابلة للقياس والمتروكة بلا قياس = مخالفة (نظير Rule #109 على الموارد). لا حجم مُقدَّر أو margin مكتوب باليد يُقبل بلا قياس؛ والتجاوز المقصود يُحدِّث الميزانية صراحةً في نفس الـ PR — لا زحف صامت.»**
>

#### جوهر القاعدة

Rule #26 يضمن أن زمن التنفيذ محدود **منطقياً** (لا heap/recursion/loop غير محدود)؛ Rule #118 يفرض أن تكون **الأرقام المطلقة مقيسة** ضد سعة العتاد الحقيقية: Flash bytes، RAM bytes، Stack bytes، CPU %، WCET µs. الميزانية ادّعاء، والادّعاءات تحتاج قياساً (Rule #59/#109 مطبَّقة على الموارد).

- **الميزانية per-board لأن السعة تختلف:** `badr3-h753` (H753 ≈ 2 MB flash / 1 MB RAM) ≠ `micoair-h743` ≠ أيّ MCU أصغر. ميزانية عالمية واحدة = كذبة على البوردة الأصغر.
- **القياس على العتاد أعلى درجة من التقدير** (يتكامل مع سلّم Rule #95): WCET مقيس على cycle counter > WCET مُقدَّر على الورق.
- **التجاوز = فشل بناء، لا تحذير:** flash overflow / RAM overflow / stack overflow / WCET regression كلها blockers.

#### الشروط الإلزامية الخمسة

| الحقل | القياس | الفشل عند |
| --- | --- | --- |
| **Flash budget** | `arm-none-eabi-size`  • linker `.map` → `text + rodata + data` للـ flight binary فقط (Rule #6) | `> flash_budget_bytes` |
| **RAM budget** | `data + bss + heap-reserve` من الـ `.map` | `> ram_budget_bytes` |
| **Stack budget** | `-fstack-usage`  • worst-case call-graph لكل task (ممكن لأن Rule #26 يمنع recursion → الـ stack محسوب statically) | `> stack_budget_bytes` per task |
| **CPU utilization** | `Σ(wcet_us(task) × rate_hz(task))` عبر كل معدّلات الـ multi-rate scheduler ÷ سعة الـ core | `> cpu_budget_pct` |
| **WCET measured** | harness يقيس أسوأ حالة عبر cycle counter (DWT CYCCNT على Cortex-M) بمدخلات adversarial (Rule #12) → cycles → µs | `> wcet_budget_us`، ويُثبَّت في `wcet_baselines/<board>.yaml` |

#### الممنوع

- بوردة DAL ≥ B بلا `flash_budget_bytes`/`ram_budget_bytes` في `board.yaml`.
- رقم في `wcet_baselines/` مكتوب يدوياً بلا harness قابل للاستدعاء يقيسه (F118 = F109 على الموارد).
- إخفاء linker overflow صامتاً بإزالة رموز/features بدل تحديث الميزانية أو رفض البناء.
- حساب ميزانية CPU بمعدّل واحد مع تجاهل باقي معدّلات الـ scheduler (كل rate يُحسب).
- `margin`/`headroom` مكتوب باليد بلا قياس فعليّ ضد السعة.
- قبول WCET regression بلا مصالحة (تليين العتبة صامتاً = threshold-creep، ممنوع).

#### النمط الصحيح

- `board.yaml` → قسم `resource_budgets:` (`flash_budget_bytes` + `ram_budget_bytes` + `stack_budget_bytes` + `cpu_budget_pct` + `wcet_budget_us` per hot path) → البناء يقارن الفعليّ بالمُعلَن → بوابة `tools/check_resource_budget.py` تفشل عند التجاوز.
- WCET harness يقيس على cycle counter عبر مدخلات أسوأ-حالة (Rule #12) → `max_cycles` → µs → يقارن بـ `wcet_budget_us` → يُجمِّد الـ baseline في `wcet_baselines/<board>.yaml` (Rule #67 hash).
- تجاوز مقصود (feature كبيرة) = تحديث `resource_budgets` صراحةً في نفس الـ PR مع مبرّر مكتوب — لا زيادة صامتة.

```yaml
# board.yaml — ميزانية صريحة مقيسة
resource_budgets:
  flash_budget_bytes: 2097152     # H753 bank total
  ram_budget_bytes: 1048576
  stack_budget_bytes:
    control_task: 32768
    telemetry_task: 8192
  cpu_budget_pct: 70              # headroom 30% للـ ISR + margin
  wcet_budget_us:
    closed_loop_runner_tick: 800  # tick deadline 1000us @ 1kHz
    ekf_update: 250
```

#### Anti-patterns التي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
| --- | --- | --- |
| `board.yaml` بلا `resource_budgets` | قسم `resource_budgets` كامل | الحجم غير محدود → يتجاوز flash العتاد صامتاً حتى الـ burn |
| WCET رقم في وثيقة بلا harness | harness يقيس على cycle counter ويفشل عند التجاوز | الرقم ينجرف للخيال (نظير 5%-مُدّعى-مقابل-31%-حقيقيّ في F109) |
| linker overflow يُحلّ بحذف رموز صامتاً | رفض البناء + تحديث الميزانية صراحةً | إخفاء التجاوز = كذبة اكتمال (Rule #38) |
| CPU util محسوب @ 1kHz فقط | `Σ` عبر كل rate في multi-rate scheduler | معدّل مهمَل يتجاوز الـ core بلا اكتشاف |
| `stack: 64KB` تخمين | `-fstack-usage`  • call-graph worst-case | stack overflow على Cortex-M = crash صامت |
| ميزانية عالمية واحدة لكل البُرَد | per-board (H753 ≠ H743 ≠ MCU أصغر) | كذبة على البوردة الأصغر سعةً |

#### Enforcement (مُجَدوَل J-R8.RULE118.1 .. J-R8.RULE118.4 — **4 sessions جَديدَة**)

- **J-R8.RULE118.1** schema (~3h): أضِف `resource_budgets` إلى board manifest schema + `tools/board_manifest_validator.py` (إلزاميّ لِـ DAL ≥ B، اختياريّ لِـ `status: draft`).
- **J-R8.RULE118.2** `tools/check_resource_budget.py` flash/ram/stack (~5h): يقرأ linker `.map` + `arm-none-eabi-size` + `-fstack-usage`، يقارن بالميزانية، blocker عند التجاوز. `MOCK_DEBT.yaml::resource_budget_waiver` للـ legacy.
- **J-R8.RULE118.3** WCET harness + `tools/check_wcet.py` (~6h): DWT CYCCNT على العتاد / instrumented-host، مدخلات adversarial (Rule #12)، يقيس max، يجمّد `wcet_baselines/<board>.yaml`، يفشل عند regression.
- **J-R8.RULE118.4** CPU utilization aggregation (~4h): `Σ(wcet × rate)` عبر الـ multi-rate scheduler، مقارنة بـ `cpu_budget_pct`، wire البوابات في `.github/workflows/test.yml` كـ blocking.

**ملاحظة**: الـ WCET baselines الحالية في `wcet_baselines/` تُوسَم `measured: false` حتى يمرّ عليها الـ harness في J-R8.RULE118.3 (نظير `budget_unvalidated` في Rule #109) فلا تُقرأ كأنها مقيسة.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العلاقة |
| --- | --- |
| **#26** Real-Time Bounded | زمن التنفيذ محدود **منطقياً** (no heap/recursion/unbounded loop) ↔ **#118**: الحجم المطلق مقيس **كمّياً** (bytes/µs/%). #26 يجعل الـ stack محسوباً statically، #118 يقيسه ضد السعة |
| **#109** Budget-Must-Be-Measured | **#118** هي #109 مطبَّقة على موارد العتاد: الميزانية القابلة للقياس تُقاس لا تُدّعى |
| **#59** Test-the-Tester | ميزانية = بوابة/ادّعاء، والبوابات تحتاج اختباراتها |
| **#8** Target Profile | الميزانية per-profile/per-board (mcu/linux/accelerated لها سعات مختلفة) |
| **#2** Hardware-First | لا board بلا سعة معرّفة → لا ميزانية بلا قياس ضدها |
| **#6** Source-Set | flight binary فقط (`flight_essential`+`flight_optional`) يُحسب في flash/ram budget؛ `design_only` مُستثنى |
| **#95** Validation Ladder | WCET المقيس على العتاد درجة أعلى من المُقدَّر على الورق |
| **#38** Honesty | flash/WCET overrun مُخفى = «أخضر فوق باطل»؛ #118 يغلقه |

#### F118 fault class

| F# | الفِئَة | الحارِس |
| --- | --- | --- |
| F118 | Silent resource-budget overrun: الـ firmware يتجاوز flash/RAM/stack البوردة، أو مجموع (WCET × rate) يتخطّى ميزانية المعالج، أو WCET regression يمرّ — كلّه صامت لأن host build/unit tests تنجح بينما العتاد الحقيقيّ يفشل عند الـ flash/boot أو يكسر الـ tick deadline في الميدان. الميزانية مكتوبة في وثيقة بلا بوابة تقيسها. | Rule #118 + `resource_budgets` في `board.yaml`  • `tools/check_resource_budget.py` (linker map + `-fstack-usage`) + `tools/check_wcet.py` (cycle counter + baseline freeze) + CPU-util aggregation + `MOCK_DEBT.yaml::resource_budget_waiver` |

#### السُؤال 118 في الـ checklist

**Static Resource Budget (Rule #118)** — لكل بوردة DAL ≥ B: هل `board.yaml` يُعلِن `flash/ram/stack/cpu/wcet` budgets؟ هل البناء يقيس الفعليّ ويفشل عند التجاوز؟ هل الـ WCET مقيس على cycle counter لا مكتوب باليد؟ هل CPU util محسوب عبر كل معدّلات الـ scheduler؟ السؤال الحاسم: «لو الـ firmware نما 20% غداً، هل النظام يرفض البناء لأنه تجاوز flash/RAM/WCET البوردة، أم يكتشف المُشغّل ذلك فقط عند الـ burn على العتاد؟»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-118` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
>

---
