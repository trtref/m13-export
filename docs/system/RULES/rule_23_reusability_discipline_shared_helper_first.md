> Rule #23 — Reusability Discipline (Shared-Helper-First)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #23 — Reusability Discipline (Shared-Helper-First)

> أُسِّسَت **2026-05-22** بَعد سُؤال المُستَخدِم الرابِع في يَوم واحِد: «مُكَوَّنات يُمكِن استِخدامُها في أَماكِن مُتَعَدِّدَة بِدون كِتابَتها مِن جَديد. التَشبيه: LEGO. قِطعَة LEGO واحِدَة تُستَخدَم في بَيت، طائِرَة، سَفينَة، رُوبوت. هَل القاعِدَة مَوجودَة؟». الـ audit كَشَفَ أنّ المَفهوم مَوجود ضِمنياً عَبر **6 مَواضِع** (Rule #22 anti-pattern table «copy-paste `quat_error` في 7 controllers → shared helper» + سُؤال 17 «copy-paste pattern في 3+ ملَفّات» + Rule #15 grep-the-codebase + Section 6.1 HAL pattern «كُلّ driver يَرِث `I<Type>`» + Section 6.1b `sensor_model_common.hpp` + `jihad::gnc::registry.hpp` internal «Rule #3 Pluginization» comment) + ~20 ذِكر لِـ "reuse" في PROGRESS كَ نَتيجَة إيجابيَّة («Pattern reuse = exponential speedup»). الالتِزام الحاليّ **~55-65%** — بَين Rules #20 (~60-70%) وَ #21 (~80%): infrastructure إيجابيَّة سَليمَة (193 .hpp في `core_cpp/include/jihad/`، 26 HAL interfaces، 17 composables، 20 composers، plugin registry، `quat_error_axis` يُشارَك بَين 6 controllers مُؤَكَّداً بِالـ grep)، لَكِنّ **4 مَناطِق duplication مُؤَكَّدَة بِالـ diff** + **6 ثَغَرات إنفاذ صَريحَة**.
>
> Rule #20 يَحرُس **temporal portability** (نَفس inputs → نَفس outputs). Rule #21 يَحرُس **spatial portability** (نَفس code → عَبر compilers). Rule #22 يَحرُس **human-temporal portability** (الكود قابِل لِلفَهم بَعد 6 أَشهُر). **Rule #23 يَحرُس scale portability**: pattern واحِد يَخدُم N صاروخ / N controller / N driver / N wizard، لا N نُسخَة copy-paste. الـ 4 rules مَعاً تُكَمِّل ISO 25010 quality pillars.
>
> **حالة الإنفاذ 2026-07-26:** الجزء القابل للفحص آلياً صار blocking:
> كتلة exact بعد التطبيع من ≥6 أسطر غير فارغة و≥30 lexical token في ≥3
> ملفات. الدين السابق مثبت كاملاً ببصمات في
> `docs/system/REUSABILITY_BASELINE.json`؛ أي إضافة أو توسعة أو تغيير غير
> مسجل يفشل CI. التشابه الدلالي (>80%)، جودة اختيار abstraction، وتوقع أن
> pattern مستقبلي سيتكرر هي **إرشادات هندسية** لأنها لا تُحسم ميكانيكياً
> بلا false positives؛ لا تُعرض كإنفاذ إلزامي.

#### القاعِدَة في سَطر واحِد

> **«إلزامياً: لا تُضِف كتلة exact من ≥6 أسطر و≥30 token إلى ثلاثة
> ملفات؛ استخرجها إلى shared helper أو سجّلها ببصمة ودين صريح قبل قبول
> baseline جديد. إرشادياً: افحص التشابه غير الحرفي والـpatterns المتوقع
> تكرارها واختر abstraction مناسباً.»**

#### العقود الآلية والإرشادات

| الحالَة | التصنيف | السُلوك |
|---|---|---|
| كتلة exact في 3+ ملفات | **enforced** | `check_shared_helper_reuse.py` يرفض أي fingerprint غير موجود في baseline، ويرفض أيضاً baseline stale بعد إزالة/نقل الدين حتى يُراجع السجل. |
| تغيير baseline | **enforced** | يجب أن يتزامن `REUSABILITY_BASELINE.json` مع إدخالات `MOCK_DEBT.yaml::reusability_debt` ذات `remove_by_session`؛ الجذر والعدد يربطان كامل المجموعة. |
| Algorithm selection | **enforced عبر Rule #24** | registry dispatch وفحصه الآلي هما السلطة؛ Rule #23 لا يكرر بوابة Rule #24. |
| Hardware / cross-implementation family | **guidance في Rule #23** | ابدأ من interface/shared base حين يثبت أن العقد مشترك. وراثة النوع وصحة العقد تُفحصان ببوابات HAL/interface المنفصلة حيث تكونان مسجلتين. |
| تشابه >80% أو pattern متوقع مستقبلاً | **guidance** | ابحث عن abstraction قابل لإعادة الاستخدام، لكن لا تدّعِ أن حكم التشابه أو جودة التجريد قابل للحسم بهذه البوابة. |
| موضع shared helper واسمه | **guidance** | الوجهات المفضلة: C++ header domain، Python private/public helper، TS composable/lib، أو Vue base component؛ الاختيار النهائي حكم هندسي. |

#### الـ 4 أَنماط مَحظورَة

```typescript
// ❌ النَمَط 1: component-by-copy (الـ 8 wizard footers الحاليّ — F19 founding instance)
// web/src/components/wizard/BurnWizardFooter.vue (42 سَطر)
import { BURN_PAGES } from '@/types/burn'
// + 40 سَطر template + logic مُطابِق لِـ 7 wizards أُخرى
// web/src/components/wizard/GncWizardFooter.vue (47 سَطر)
import { GNC_PAGES } from '@/types/gnc'
// + 45 سَطر template + logic ~95% مُطابِق
// نَفس الـ pattern في 8 wizards = 383 LOC حَيث يَكفي 70 LOC

// ❌ النَمَط 2: function-by-copy (الـ `_camel` الحاليّ في vehicles.py + missions.py)
// py_glue/m13_py/server/vehicles.py:112
def _camel(snake: str) -> str:
    head, *tail = snake.split("_")
    return head + "".join(part.title() for part in tail)
// py_glue/m13_py/server/missions.py:65
def _camel(snake: str) -> str:  # ← copy-paste مَع docstring يَعتَرِف بِالـ duplication!
    head, *tail = snake.split("_")
    return head + "".join(part.title() for part in tail)

// ❌ النَمَط 3: boilerplate-by-copy (30+ Pydantic instances في 8 ملَفّات)
class FooSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")  # ← مُكَرَّر 30+ مَرَّة
    # 16+ instance في gnc_config.py وَحده

// ❌ النَمَط 4: if-else cascade لِلـ algorithm selection (مَمنوع — registry exists)
// gnc_factories.py — السَيِّئ:
if controller_id == "pid":
    return PidController(...)
elif controller_id == "lqr":
    return LqrController(...)
elif controller_id == "hinf":
    return HInfController(...)
// ... 8 elif blocks ...
// الصَحيح: return jihad.gnc.registry.create_controller(controller_id, config)
```

#### الـ 4 أَنماط مَسموحَة

```typescript
// ✅ النَمَط 1: base component + per-stage prop
// web/src/components/wizard/BaseWizardFooter.vue (~60 سَطر، 1 ملَفّ)
defineProps<{
  pages: WizardPage[]  // ← الـ data يُمَرَّر مِن الـ caller
  canContinue: boolean
  continueLabel?: string
}>()
// usage في كُلّ wizard view:
<BaseWizardFooter :pages="BURN_PAGES" :can-continue="hasTarget" />
// 8 wizards × سَطر واحِد = 8 سُطور بَدَل 383

// ✅ النَمَط 2: shared helper module
// py_glue/m13_py/server/_aliasing.py
def to_camel(snake: str) -> str:
    """Single source of truth — used by vehicles, missions, gnc_config."""
    head, *tail = snake.split("_")
    return head + "".join(part.title() for part in tail)

class CamelAliasModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )
// usage:
from ._aliasing import CamelAliasModel
class FrameSpec(CamelAliasModel): ...  // ← 1 سَطر بَدَل 5

// ✅ النَمَط 3: HAL abstract interface (مَوجود حالياً في embedded/hal/i_*.hpp)
// embedded/hal/i_imu.hpp
class IIMU {
  virtual ImuSample read() = 0;
};
// كُلّ driver يَرِث:
// embedded/drivers/imu/bmi088/bmi088_driver.hpp
class Bmi088Driver : public jihad::hal::IIMU { ... };
// embedded/drivers/imu/icm45686/icm45686_driver.hpp
class Icm45686Driver : public jihad::hal::IIMU { ... };

// ✅ النَمَط 4: plugin registry (مَوجود في jihad::gnc::registry)
// core_cpp/src/gnc/algorithm_registrations.cpp
JIHAD_REGISTER_CONTROLLER(PidController, "pid", DalLevel::B);
JIHAD_REGISTER_CONTROLLER(LqrController, "lqr", DalLevel::B);
// caller:
auto ctrl = jihad::gnc::registry().create_controller(id, config);  // ← 0 if-else
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| 8 wizard footer/nav بِ pattern مُتَطابِق 95% | `BaseWizardFooter.vue` + `BaseWizardNav.vue` بِـ `:pages` prop | bug في الـ keyboard navigation = 8 إصلاحات بَدَل 1، new wizard stage = 80 سَطر copy بَدَل 5 |
| `_camel()` مُعَرَّفَة في 2 ملَفّ | `_aliasing.py::to_camel` shared module | تَعديل الـ alias rule (مَثَلاً `ID` → `id`) = إصلاح في 2 مَكان أَو silent drift |
| 30+ `populate_by_name=True, extra="forbid"` boilerplate | `CamelAliasModel` base class | تَغيير policy (مَثَلاً `extra="ignore"` لِـ debugging) = 30 سَطر بَدَل 1 |
| if-else cascade في `gnc_factories.py` لِاختيار controller | `jihad.gnc.registry.create_controller(id)` | إضافَة controller جَديد = تَعديل factory + registry بَدَل registry فَقَط |
| `yaml.dump(payload, {indent:2, lineWidth:100, noRefs:true, sortKeys:false})` مُكَرَّر في 8 `*-yaml.ts` | `web/src/lib/yaml.ts::dumpWizardYaml(payload)` | تَغيير الـ style (مَثَلاً `lineWidth: 120`) = 8 إصلاحات أَو inconsistency |
| Driver جَديد لا يَرِث `I<Type>` | يَجِب أن يَرِث (Section 6.1 يَفرِض) | الـ HAL factory + الـ tests تَعتَمِد عَلى الـ interface — driver بِلا interface = isolated، unhashable |
| Algorithm جَديد بِدون `JIHAD_REGISTER_*` macro | يَجِب أن يُسَجَّل في الـ registry | wizard لا يَجِده، الـ Python binding يَفشَل، الـ UI لا يَعرِفه (orphan backend — Rule #10) |
| Composable جَديد بِـ `useFooComponent()` بَدَل `useFoo()` | الـ composable معَ scope generic (mountable في N component) | الـ composable الـ component-specific = single-use = لا reuse |
| Pattern مَوجود في 5+ ملَفّات بَعد session closure | يَجِب refactor قَبل الـ closure أَو entry في `MOCK_DEBT.yaml::reusability_debt` | الـ session تُغلَق بِـ silent debt — Rule #11 + Rule #15 violation |
| Copy-paste من stack overflow / sibling project بِدون namespace | يَحتاج wrapper / adapter في `core_cpp/include/jihad/external/` | الـ raw external code = unbounded blast radius |

#### Pattern Reference (لِلتَقليد)

- **Shared helper بَدَل copy-paste (الـ flagship instance)**: `@/home/yoga/FULL/m13/core_cpp/src/gnc/control.cpp:23` — `quat_error_axis(q_cmd, q_meas)` يُستَهلَك بِالـ grep في 6 controllers (PID `control.cpp:98` + LQR `lqr_controller.cpp:286` + LMPC `linear_mpc_controller.cpp:195` + NMPC `nonlinear_mpc_controller.cpp:172` + H∞ `h_infinity_controller.cpp:166` + SMC `sliding_mode_controller.cpp:120`). الـ `nonlinear_mpc_controller.cpp:8` يُوَثِّق صَراحَةً «shared with PID/LQR/LMPC/H∞/SMC». نَفس الـ pattern يَنطَبِق عَلى كُلّ Rule #23 extraction.
- **HAL abstract interface**: `@/home/yoga/FULL/m13/embedded/hal/i_imu.hpp` + 25 sibling interfaces. كُلّ driver في `embedded/drivers/<type>/<chip>/<chip>_driver.cpp` يَرِث (Section 6.1 يَفرِض convention).
- **Plugin registry**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/registry.hpp:1-11` — comment صَريح «NO hardcoded if-else for algorithm selection». الـ `JIHAD_REGISTER_*` macros + الـ `algorithm_registrations.cpp` central wiring.
- **Sensor model shared utilities**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/sim/sensor_models/sensor_model_common.hpp` — `gauss / gauss_vec3` helpers يَستَهلِكها IMU/GPS/Mag/Baro/Pitot (Section 6.1b يَفرِض).
- **`_AliasModel` partial application (الـ pattern الَّذي يَجِب تَعميمه)**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py:118-130` — Pydantic base class تُجَمِّع 3 settings. مَوجود في 2 ملَفّ فَقَط، يَجِب extract إلى `_aliasing.py` + استِخدامه في الـ 6 ملَفّات الباقيَة (J-R7.12.3).
- **Composable reuse**: `@/home/yoga/FULL/m13/web/src/composables/useAlgorithmRegistry.ts` + `useHomeSlideshow.ts` + `useGraphicsSettings.ts` — scope generic، mountable في N component.
- **Composer reuse**: `@/home/yoga/FULL/m13/web/src/composers/draftToSpec.ts` + `specToDraft.ts` + `buildRocket.ts` — pure functions، testable مُسَتَقِلَّة، tested في `__tests__/`.

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,math,control,fdir,calibration,fleet}/` + headers في `core_cpp/include/jihad/` — DAL ≥ B + design-only
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/`، `embedded/protocols/`، `embedded/bootloader/`، `core_cpp/src/bridge/`، `embedded/fc_stub/`، `embedded/hal/` — الـ HAL pattern إلزاميّ لِأَيّ implementation عائِلَة
- `py_glue/m13_py/server/*.py` (DAL A-D) — الـ Pydantic models + endpoint utilities + Python bindings
- `py_glue/m13_py/mdb/*.py`، `tools/*.py` — CI + tooling
- `web/src/{components,views,stores,composers,composables,lib,types,api}/**/*.{ts,vue}` — UI + state + utilities

لا تَنطَبِق على:
- Generated code (`*_generated.{py,hpp,ts,cpp}`، `tools/*_codegen.py` output) — الـ duplication بِالقَصد مِن الـ codegen template
- Vendor 3rd-party deps في `_deps/` (nlohmann json، googletest، FreeRTOS، Eigen)
- Frozen reference (`6DOF_v4_pure/`) — مُجَمَّد، لا يُحَدَّث
- Test fixtures (`*_fixture.cpp`، `*_anchor.json`) — تَكرار schema بِالقَصد لِـ regression
- One-shot scripts في `tools/` بِـ usage مَرَّة واحِدَة (migration tools)

#### Enforcement (blocking منذ J-RULE23.SHARED-HELPER-REUSE، 2026-07-26)

- `tools/_duplication_gate.py`: محرك خطي مشترك بدلاً من ثلاث نسخ
  quadratic. يطبّع Python بصورة token-aware، وTS/Vue/C++ مع إزالة comments
  مع حفظ strings، ويستبعد generated/vendor/migration artifacts المعلنة.
- `tools/check_shared_helper_reuse.py --check`: البوابة الحاجبة. تمسح
  `web/src` و`py_glue/m13_py/{server,mdb}` و`tools` و`core_cpp/{src,include}`
  و`embedded`، ثم تقارن مجموعة fingerprints كاملة بالـbaseline.
- `docs/system/REUSABILITY_BASELINE.json`: لا يخزن عدداً فقط؛ يخزن كل
  fingerprint مرتبة مع count وMerkle-like SHA-256 root لكل domain. إضافة
  ملف إلى pattern قديم تغير البصمة وتفشل.
- الماسحات `check_{ts,py,cpp}_duplication.py` بقيت wrappers تشخيصية رفيعة
  فوق المحرك نفسه. لكل منها 5 اختبارات Rule #59، وللبوابة الجامعة 12
  اختباراً تشمل الإضافة، الإزالة، malformed/missing baseline، round-trip،
  ربط `MOCK_DEBT`، وlive-repo smoke.
- الدين المؤسس: TS/Vue=221، Python=106، C/C++=304. كل domain له
  `reusability_debt` مفتوح في `docs/system/MOCK_DEBT.yaml` مع count/root
  و`remove_by_session`. هذه baseline للدين القديم فقط؛ ليست waiver لأي
  duplication جديدة.

#### العَلاقَة بِالـ rules الأُخرى — الـ Quality Quartet (ISO 25010 pillars)

| Rule | المُهِمَّة | المَرحَلَة | Founded |
|---|---|---|---|
| **#20** Determinism (Reliability) | نَفس inputs → نَفس outputs عَبر runs | temporal portability (زَمَن) | 2026-05-22 (00:00) |
| **#21** Portability | نَفس code → عَبر compilers/منصَّات | spatial portability (مَكان) | 2026-05-22 (13:25) |
| **#22** Maintainability | نَفس الكود قابِل لِلفَهم بَعد ٦ أَشهُر | human-temporal portability (زَمَن البَشَر) | 2026-05-22 (14:00) |
| **#23** Reusability | pattern واحِد يَخدُم N consumer، لا N نُسخَة | scale portability (تَكرار البِنيَة) | 2026-05-22 (14:30) |
| **#15** Root-Cause | لا band-aid، الإصلاح جَذريّ | يَتَكامَل: copy-paste = band-aid، shared helper = جَذريّ |
| **#10** Consumer-Reach | لا orphan backend | يَتَكامَل: shared helper + registry = الـ consumer wiring تَلقائيّ |
| **#11** Session Closure | docs + plan تَتَزامَن | يَتَكامَل: كُلّ session تُؤَكِّد «بَحَثتُ `grep` لِلـ duplication» |

الـ 4 ISO 25010 pillars (#20 + #21 + #22 + #23) + الـ root-cause discipline (#15) = «الكود يَعمَل في كُلّ زَمَن + كُلّ مَكان + يَفهَمه أَيّ مُهَندِس + pattern واحِد يَخدُم كُلّ consumer + لا band-aid».

#### F19 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F19 | Hidden reusability debt: كتلة مشتركة في 3+ ملفات تتغير في نسخة واحدة وتنجرف النسخ الأخرى، أو يتسع الدين القديم بصمت. | `tools/check_shared_helper_reuse.py --check` + مجموعة fingerprints كاملة في `REUSABILITY_BASELINE.json` + ثلاثة سجلات `reusability_debt` مربوطة بالعدد والجذر. التشابه الدلالي وجودة abstraction يبقيان guidance صريحاً. |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-23` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
