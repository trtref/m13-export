> Rule #39 — Initialization Discipline (تَهيئة المُتَغَيِّرات قَبل الاستِعمال — JSF-AV §4.16)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #39 — Initialization Discipline (تَهيئة المُتَغَيِّرات قَبل الاستِعمال — JSF-AV §4.16)

> أُسِّسَت **2026-05-31** بَعد مُراجَعَة المرجع البرمجيّ الأساسيّ للنِظام **JSF-AV** (Joint Strike Fighter Air Vehicle C++ Coding Standards، Lockheed Martin، 2005، https://www.stroustrup.com/JSF-AV-rules.pdf) §4.16 Initialization. النِظام أَسَّسَ مِن نَفس المرجع Rules #26 (AV 119/206/208) + #27 (AV 189-201) + #28 (AV 169-185)، لَكِنّ **§4.16 (AV 142/143/144/136) بَقِيَ غَير مُؤَسَّس كَقاعِدَة مُستَقِلَّة**.
>
> **سياق التأسيس (2026-05-31):** كان المَفهوم مُلامَساً لا مَفروضاً؛
> #22 يَذكُر clang-tidy `cppcoreguidelines-init-variables`، وَ#20 يَذكُر
> uninitialized memory كَمَصدَر non-determinism في F16، من دون CI gate
> صريح. أُغلقت فجوة الإنفاذ لاحقاً بالبوابات المبينة أدناه.
>
> المُتَغَيِّر غَير المُهَيَّأ في C++ يَحمِل قيمَة غَير مُحَدَّدَة (indeterminate) — تَختَلِف عَبر runs/builds/أَجهِزَة → الكود يَنجَح في الاختبار (الذاكِرَة صادَفَت صِفراً) وَيَفشَل في الميدان. هذا **أَخطَر صِنف bug**: يَعبُر كُلّ الفُحوصات لِأنّه non-deterministic + لا يُعاد إنتاجه. وَهو أَيضاً ثَغرَة أمنيّة (information disclosure مِن بَقايا الذاكِرَة).

#### القاعِدَة في سَطر واحِد

> **«كُلّ مُتَغَيِّر / عُضو class / مصفوفة في DAL ≥ B يُهَيَّأ بِقيمَة ذات مَعنى **عِندَ تَعريفه** (أَو في member-initializer list)، قَبل أَيّ قِراءَة. ممنوع التَعريف المُنفَصِل عَن التهيئة في hot path. القِيَم غَير المُحَدَّدَة (indeterminate) مَمنوعَة — لا مُتَغَيِّر "نِصف مُهَيَّأ" (partly-initialized أَو initialized-but-not-valid).»**

#### الـ 4 شُروط الإلزاميَّة (مُطابِقَة لِـ AV 142/143/144/136)

| الحالَة | السُلوك | البَند |
|---|---|---|
| تَعريف مُتَغَيِّر مَحَلِّيّ في DAL ≥ B | يُهَيَّأ في نَفس السَطر بِقيمَة ذات مَعنى (`double q_dyn_Pa = 0.5 * rho * v * v;`)، لا `double q_dyn_Pa;` ثُمّ إسناد لاحِق | AV 142 + AV 143 |
| عُضو class | يُهَيَّأ في **member-initializer list** أَو in-class default (`double y_prev_ = 0.0;`) لِكُلّ عُضو — لا عُضو مَتروك | AV 71 + AV 75 + cppcoreguidelines-pro-type-member-init |
| مصفوفة / struct بِتهيئة جُزئيَّة | أقواس `{}` صَريحَة تُطابِق البِنيَة (`int32 a[2][2] = {{0,1},{2,3}};`) — لا تهيئة مُبهَمَة | AV 144 |
| التَعريف المُبَكِّر | يُؤَجَّل حَتّى تَتَوَفَّر القيمَة ذات المَعنى (أَصغَر scope — يَتَكامَل مَع Holzmann Rule 6 في #22) | AV 136 + AV 143 |

#### أَنماط مَحظورَة ✗ / مَسموحَة ✓

```cpp
// ✗ تَعريف مُنفَصِل عَن التهيئة → indeterminate حَتّى الإسناد
double altitude_m;            // ← قيمَة عَشوائيَّة مِن الذاكِرَة
if (have_baro) altitude_m = read_baro();
use(altitude_m);             // ← لَو !have_baro → UB صامِت

// ✗ عُضو غَير مُهَيَّأ في الـ ctor
class Filter { double tau_; double y_prev_; public: Filter(double t):tau_(t){} };
//                                ^^^^^^^^ y_prev_ غَير مُهَيَّأ → أوّل update يَقرَأ خردة

// ✓ تهيئة عِندَ التَعريف بِقيمَة ذات مَعنى
const double altitude_m = have_baro ? read_baro() : kDefaultAltitude_m;

// ✓ كُلّ عُضو في member-initializer list / in-class default
class Filter {
  double tau_;
  double y_prev_ = 0.0;       // ← in-class default
 public:
  explicit Filter(double tau_s) : tau_(tau_s) {}
};
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `double x; ... x = compute();` في hot path | `const double x = compute();` | القِراءَة قَبل الإسناد = indeterminate value (non-deterministic) |
| عُضو class مَتروك في الـ ctor | كُلّ عُضو في member-init list أَو in-class default | أوّل قِراءَة تَأخُذ خردة الذاكِرَة |
| `int buf[8];` ثُمّ كِتابَة جُزئيَّة | `int buf[8] = {};` (zero-init) أَو `{...}` كامِل | البَقيَّة indeterminate |
| الاعتِماد عَلى «الذاكِرَة عادَةً صِفر» | تهيئة صَريحَة دائماً | يَنجَح في الاختبار، يَفشَل في الميدان |

#### Pattern Reference (لِلتَقليد)

- **in-class default + member-init**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/sim/sensor_models/imu_model.hpp` (`y_prev_`/state pre-initialised) — النَمَط المَرجِعيّ المُستَخدَم في #20.
- **EKF state init**: `@/home/yoga/FULL/m13/core_cpp/src/nav/ekf15.cpp` — كُلّ covariance/state يُهَيَّأ صَراحَةً في الـ ctor قَبل أوّل `predict()`.
- **Anti-pattern reference (المرجع)**: JSF-AV AV Rule 142 + AV 136 (§4.16) — uninitialized-before-use؛ التأسيس مِن المرجع + coverage gap، لَيس مِن bug حَيّ مُكتَشَف.

#### Scope

تَنطَبِق عَلى
`core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math}/`
وملفات الترويسات المقابلة تحت `core_cpp/include/jihad/` عندما يكون
تصنيف المصدر `flight_essential` أو `flight_optional` (DAL ≥ B)، وعلى
`embedded/{drivers,runtime,rt}/`. لا تَنطَبِق عَلى DAL D (UI)، test
fixtures، generated code، أَو الحالات الَّتي يَسمَح بِها المرجع صَراحَةً
(قيمَة مِن input stream تُعَرَّف قَبل أن تُهَيَّأ — AV 142 exception،
مَع تهيئة دِفاعيَّة).

#### Enforcement (حاجب آلياً)

- `cmake/InitializationDiscipline.cmake` هو عقد المترجم المشترك
  لـHost وARM وWASM: يفرض `-Werror=uninitialized`، ويضيف
  `-Werror=maybe-uninitialized` مع GNU أو
  `-Werror=sometimes-uninitialized` مع Clang. يُستدعى من
  `core_cpp/CMakeLists.txt` و`embedded/CMakeLists.txt` و
  `embedded/firmware/CMakeLists.txt`.
- `.clang-tidy` يفرض `cppcoreguidelines-init-variables` و
  `cppcoreguidelines-pro-type-member-init` كأخطاء في نطاق الطيران.
- `tools/check_initialization.py --check` يفشل بصوت عالٍ إذا غاب عقد
  CMake أو `.clang-tidy` أو compile database أو الأداة، ويرفض تعطيل
  التحذيرات، ويتحقق من flags الفعلية لكل translation unit مصنفة flight،
  ثم يشغل clang-tidy على النطاق نفسه.
- وظيفة CI الحاجبة `initialization-discipline` تبني compile databases
  للـcore والـembedded، وتشغل اختبارات البوابة ثم البوابة الحية. اختبارات
  Rule #59 موجودة في `tools/tests/test_check_initialization.py`.
- `-ftrivial-auto-var-init=zero` دفاع إضافي فقط: يفعّله عقد CMake عندما
  يثبُت أن المترجم يقبله، ولا يحل محل التحذيرات والتحليل. المترجمات
  المثبتة التي لا تدعمه تبقى محمية بالبوابات الإلزامية أعلاه، ولا تُنسب
  إليها حماية غير موجودة.

**حدّ الإنفاذ:** البوابة تثبت وجود تهيئة محددة قبل الاستعمال. الحكم بأن
القيمة المختارة هي القيمة الفيزيائية الأنسب لكل حالة هو **إرشاد هندسي**
يُراجع بالاختبارات والمراجعة البشرية، وليس قاعدة آلية مزعومة.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العَلاقَة بِـ #39 |
|---|---|
| **#20** Determinism | #39 يَسُدّ أَحَد أَكبَر مَصادِر الـ non-determinism (indeterminate value) مِن الجَذر |
| **#12** Adversarial | #12 يَحرُس الـ input الخارِجيّ السَيِّئ؛ #39 يَحرُس الـ internal state غَير المُهَيَّأ |
| **#28** Type Safety | overlap في `cppcoreguidelines-pro-type-member-init` (عُضو الـ class)؛ #39 يُوَسِّعه لِكُلّ مُتَغَيِّر مَحَلِّيّ |
| **#22** Maintainability | Holzmann Rule 6 (smallest scope) يَتَكامَل مَع AV 143 (تَأجيل التَعريف حَتّى التهيئة) |

#### F34 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F34 | Uninitialized-before-use (مُتَغَيِّر/عُضو/مصفوفة يُقرَأ قَبل تهيئته → قيمَة غَير مُحَدَّدَة تَختَلِف عَبر runs/builds/أَجهِزَة → يَنجَح في الاختبار صُدفَةً وَيَفشَل في الميدان non-deterministically + ثَغرَة information-disclosure؛ يَعبُر كُلّ الفُحوصات لِأنّه لا يُعاد إنتاجه — JSF-AV AV 142 violation) | Rule #39 compiler flags (`-Werror=uninitialized` + compiler-specific definite/maybe diagnostics) + clang-tidy (`cppcoreguidelines-init-variables` + `pro-type-member-init`) + `tools/check_initialization.py`؛ ويُضاف `-ftrivial-auto-var-init=zero` فقط عندما يدعمه المترجم كدفاع عميق غير بديل |
| F35 | Order-dependent expression (أثر جانبيّ — تعديل مُتَغَيِّر أَو استدعاء يُعَدِّل state — داخِل تعبير ترتيب تقييمه غَير مُحَدَّد: `f(i++, i++)`، `a[i] = i++`، تعديل مُتَغَيِّر مَرَّتَيْن، أثر في الطرف الأيمن لِـ `&&`/`\|\|` → النَتيجَة تَختَلِف بَين المترجمات → host ≠ ARM ≠ WASM → يَكسِر R2 4-axis parity صامِتاً ويَظهَر كَأنّه «خطأ عَدَديّ» بَينَما هو unspecified/undefined behavior — JSF-AV AV 204.1/157/213 violation) | Rule #40 compiler flags (`-Wsequence-point` GCC + `-Wunsequenced` Clang + `-Wparentheses`) + `tools/check_expression_side_effects.py` (AST grep: multiple side-effects/comma operator/side-effect في الطرف الأيمن لِـ `&&`/`\|\|`) + `MOCK_DEBT.yaml::expression_order_debt` |
