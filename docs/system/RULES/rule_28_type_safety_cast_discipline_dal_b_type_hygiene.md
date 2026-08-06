> Rule #28 — Type Safety & Cast Discipline (DAL ≥ B Type Hygiene)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #28 — Type Safety & Cast Discipline (DAL ≥ B Type Hygiene)

> أُسِّسَت **2026-05-22** بَعد فَحص JSF-AV §4.22 (Pointers) + §4.23 (Type Conversions). الـ JSF-AV يُعطي 12+ rule لِلـ type safety (AV 169-185، 215). JIHAD يَستَخدِم Eigen + Python bindings + WASM = الكود مُلِيء بِالـ casts، لَكِنّ **0 rule** يَفرِض النَمَط الصَحيح. C-style cast واحِد خاطِئ يَكسِر الـ type system كامِلاً.

#### القاعِدَة في سَطر واحِد

> **«كُلّ type conversion في DAL ≥ B يَكون صَريحاً + آمِناً: (1) لا C-style cast (`(int)x`) — اِستَخدِم `static_cast`/`const_cast`/`reinterpret_cast`، (2) لا implicit narrowing (`int32 → int16`، `double → float`) بِدون `static_cast` صَريح + bounds check، (3) لا pointer arithmetic — اِستَخدِم `std::span`/iterators، (4) لا dereference بِلا null check قَبله، (5) لا virtual function call في ctor/dtor (AV 71.1)، (6) كُلّ class بِـ virtual function تَحوي virtual dtor (AV 78)، (7) كُلّ function تُرجِع error/result تَحمِل `[[nodiscard]]` + الـ caller يَفحَص القيمَة صَراحَةً (Holzmann Rule 7).»**

#### الـ 7 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| C-style cast | **مَمنوع** `(T)x` في `core_cpp/`. اِستَخدِم `static_cast<T>(x)` لِـ value conversion، `const_cast<T>` لِـ const stripping (rare)، `reinterpret_cast<T>` لِـ pointer reinterpretation (very rare، typically في hardware register access). compiler flag `-Wold-style-cast` مَفروض |
| Narrowing conversion | **مَمنوع** ضِمنيّ. `int64 → int32` يَتَطَلَّب `static_cast<int32>(...)` + bounds check. `double → float` يَتَطَلَّب توثيق سَبَب (typically WASM/embedded). compiler flag `-Wnarrowing -Wconversion` مَفروض |
| Pointer arithmetic | **مَمنوع** `ptr + n` أَو `ptr++` خارِج container internals. في C++17 الحالي اِستَخدِم container محدد السعة وrange iteration أو `std::array<T,N>::iterator` أو `Eigen::Map` بعقد أبعاد صريح (`std::span` فقط بعد انتقال target إلى C++20). الاستِثناء: low-level driver code يُلامِس memory-mapped IO (`embedded/drivers/`) — مَع comment + bound check |
| Null deref | **مَمنوع** `*ptr` أَو `ptr->member` بِدون `if (ptr != nullptr)` قَبله. اِستَخدِم `std::optional<T>` أَو reference بَدَلاً. compiler flag `-Wnull-dereference` مَفروض + clang static analyzer |
| Virtual في ctor/dtor | **مَمنوع** استِدعاء virtual function مِن داخِل constructor أَو destructor. الـ virtual dispatch لا يَعمَل بِالشَكل المُتَوَقَّع (يَستَدعي base class version، لَيس derived). اِستَخدِم template method pattern أَو explicit init step بَعد ctor |
| Virtual dtor | **مَفروض** لِكُلّ class تَحوي ≥ 1 virtual function. clang-tidy `cppcoreguidelines-virtual-class-destructor` مَفروض. الـ exception: class مَع `final` + no derivation |
| **`[[nodiscard]]` + return value check (Holzmann Rule 7)** | كُلّ function في `core_cpp/include/jihad/` تُرجِع error code أَو result type (`std::expected`، `std::optional`، `bool` success، enum status) تَحمِل `[[nodiscard]]`. الـ caller يَجِب أن يَفحَص القيمَة صَراحَةً — **مَمنوع** تَجاهُل return value. لَو الـ caller يُريد التَجاهُل عَمداً: `(void)foo();` مَع comment يَشرَح السَبَب. compiler flag `-Wunused-result` مَفروض. الـ rationale (Holzmann 2006): «The return value of non-void functions must be checked by each calling function, and the validity of parameters must be checked inside each function.» الـ exception: `void` functions + logging/diagnostic functions الَّتي لا تَفشَل. clang-tidy `bugprone-unused-return-value` مَفروض |

#### حقيقة الإنفاذ الآلي

حالة الإنفاذ الحالية **حاجبة في CI**. الجزء الملزم آلياً هو ما تستطيع
البوابة إثباته فقط:

- كل translation unit داخل النطاق يجب أن يظهر في compile database حقيقية
  وأن يحمل عقد التحذيرات المشترك.
- `-Werror=old-style-cast` يجعل C-style casts صفراً بلا baseline.
- يشغّل `tools/check_type_safety.py` فحوص clang-tidy المحددة للـcasts،
  narrowing، pointer arithmetic، null paths، virtual lifetime/calls والقيم
  المرجعة المتجاهلة.
- الدين السابق مختوم ببصمة مرتبطة بالمسار والفحص والرسالة وسطر المصدر.
  أي finding جديد، أو تغير، أو اختفاء بلا تصغير مقصود للـbaseline يفشل.
  يجب أن يطابق السجل `MOCK_DEBT.yaml::type-safety-debt`.
- `py_glue/bindings/jihad_py_module.cpp` يخضع للـcompiler contract وبناء
  target الحقيقي `jihad_py` في وظيفة Python الحاجبة الموجودة في CI. لا
  يُمرر منفرداً إلى clang-tidy لأنه يعيد تحليل كل headers ويستغرق زمناً
  غير مناسب للبوابة؛ headers نفسها محللة عبر حواملها الفعلية وheader
  probe.

الأحكام التي لا تستطيع AST إثباتها تُعامل **إرشاداً للمراجعة**، لا ادعاء
إنفاذ: اختيار bounds الفيزيائية الصحيحة قبل narrowing، تقرير أن custom
return type بعينه يمثل error/result، وتقرير أن reinterpretation عتادي معين
ضروري وآمن. وجود `static_cast` وحده لا يثبت صحة القيمة هندسياً.

#### الـ 7 أَنماط مَحظورَة + مَسموحَة

```cpp
// ❌ النَمَط 1: C-style cast                        ✅ static_cast صَريح
double angle = (double)int_value;                    double angle = static_cast<double>(int_value);
Vec3* p = (Vec3*)void_ptr;                           auto* p = static_cast<Vec3*>(void_ptr);

// ❌ النَمَط 2: implicit narrowing                   ✅ صَريح + bounds check
int16_t small = large_int64;  // silent truncate     assert(large_int64 <= INT16_MAX);
                                                     int16_t small = static_cast<int16_t>(large_int64);

// ❌ النَمَط 3: pointer arithmetic                   ✅ bounded container/range
for (int i = 0; i < n; ++i) {                       std::array<double, N> samples{};
    process(*(ptr + i));                            for (auto& s : samples) process(s);
}

// ❌ النَمَط 4: null deref                          ✅ check قَبله
state->update();  // ← لَو state == nullptr → UB    if (state != nullptr) state->update();
                                                     // أَو: state_ref.update();  // reference، لا null

// ❌ النَمَط 5: virtual في ctor                     ✅ template method
class Controller {                                   class Controller {
public:                                              public:
    Controller() { init(); }  // ← virtual call!         Controller() = default;
    virtual void init() {}                               virtual void init() = 0;  // explicit step
};                                                   };
                                                     // usage: auto c = derived(); c.init();

// ❌ النَمَط 6: missing virtual dtor                ✅ virtual dtor
class Base {                                         class Base {
    virtual void foo() = 0;                              virtual ~Base() = default;
    // ← لا ~Base() virtual → delete derived = UB        virtual void foo() = 0;
};                                                   };

// ❌ النَمَط 7: تَجاهُل return value (Holzmann 7)   ✅ [[nodiscard]] + فَحص صَريح
ldlt.solve(b);  // نَسيت أَخذ النَتيجَة               [[nodiscard]] Vector solve(const Vector& b);
// الكود يُكمِل بِلا x — صَمت قاتِل                   auto x = ldlt.solve(b);
                                                     // أَو لَو التَجاهُل مَقصود:
                                                     // (void)close(fd);  // close لا يُمكِن recovery
```

#### Pattern Reference (لِلتَقليد)

- **static_cast discipline**: `@/home/yoga/FULL/m13/core_cpp/src/nav/ekf15.cpp` — كُلّ conversion `static_cast<>`
- **bounded ranges في C++17**: `std::array` + range iteration، أو
  `Eigen::Map` عندما تكون الأبعاد وعمر الذاكرة مثبتين عند الحد.
- **No virtual in ctor**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/registry.hpp` — `JIHAD_REGISTER_*` macros تَتَجَنَّب virtual في init
- **Virtual dtor**: `@/home/yoga/FULL/m13/embedded/hal/i_imu.hpp` + كُلّ `I*` interface

#### Scope + Enforcement

**Scope**: ملفات Rule #6 المصنفة `flight_essential` أو `flight_optional`
داخل `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math}/`،
وكل `core_cpp/include/jihad/`، و`embedded/{drivers,runtime,rt}/`، إضافة
إلى `py_glue/bindings/jihad_py_module.cpp`.

**Enforcement — حاجب في CI**:

- عقد CMake موحد: `cmake/TypeSafetyDiscipline.cmake` مستورد من core،
  embedded host، firmware ARM وpybind.
- compiler flags:
  `-Werror=old-style-cast -Wnarrowing -Wconversion -Wnull-dereference
  -Wnon-virtual-dtor -Wunused-result`.
- بوابة AST:
  `python3 tools/check_type_safety.py --check` مع compile databases للـcore،
  embedded host، pybind وARM firmware.
- baseline الدين:
  `docs/system/TYPE_SAFETY_BASELINE.json`؛ عند الإغلاق يحتوي 262 finding
  مختومة: 232 pointer arithmetic، 22 reinterpret casts، 6 narrowing،
  و2 static downcasts. الإزالة المستهدفة:
  `J-R7.RULE28.DEBT-BURN-DOWN`.
- Rule #59: `tools/tests/test_check_type_safety.py` يحوي 11 اختباراً، والـCI
  يبني `jihad_py` فعلياً في وظيفة Python المطلوبة مع وظيفة Rule #28 في
  بوابة `all-green`. لا يكرر job التحليل هذا البناء الثقيل مرة ثانية.

#### F24 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F24 | Hidden type-system violation (C-style cast يُخفي error-prone conversion → reinterpret_cast بِالخَطَأ بَدَل static_cast → memory corruption صامِت، implicit narrowing `int64 → int32` يَفقُد bits → timestamp wrap، pointer arithmetic خارِج array bounds → silent memory access، null deref → segfault عِندَ first edge case، virtual call في ctor يَستَدعي base version بَدَل derived → wrong init، missing virtual dtor → delete via base pointer = partial destruction → resource leak، **تَجاهُل return value** مِن function تُرجِع error/result → الـ caller يَفتَرِض النَجاح صامِتاً — Holzmann Rule 7 violation) | عقد compiler المشترك + `tools/check_type_safety.py` بفحوصه المحددة + baseline حتمي مطابق لـ`MOCK_DEBT.yaml::type-safety-debt` + بناء `jihad_py` الحقيقي |
