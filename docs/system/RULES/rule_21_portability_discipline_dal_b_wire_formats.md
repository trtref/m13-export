> Rule #21 — Portability Discipline (DAL ≥ B + Wire Formats)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #21 — Portability Discipline (DAL ≥ B + Wire Formats)

> أُسِّسَت **2026-05-22** بَعد سُؤال المُستَخدِم: «الكود يَعمَل عَلى compilers / linkers / منصَّات مُختَلِفَة بِدون تَغيير. هَل القاعِدَة مَوجودَة وَهَل النِظام مُلتَزِم بِها؟». الجَواب: المَفهوم مُوَزَّع عَلى 6 مَواضِع، النِظام مُلتَزِم بِـ **~80%** (أَعلى مِن Rule #20 عِندَ founding) لِأنّ R2 4-axis parity gate يَفرِض portability ضِمنياً (لَو الكود غَير portable → WASM/ARM tests تَفشَل صَراحَةً). لَكِنّ **6 فَجَوات إنفاذ** ظاهِرَة: لا CI gate يَمنَع raw `int sensor_value` في hot path، لا gate يَمنَع `__builtin_*` بِدون fallback، لا gate يَمنَع `__attribute__((packed))`، لا gate يَفحَص أنّ كُلّ wire format لَه `static_assert(sizeof + alignof + endianness)`، لا gate يَفحَص `CMAKE_CXX_EXTENSIONS OFF` في كُلّ target، لا rule صَريحَة باسم Portability.
>
> Rule #20 يَحرُس **temporal portability** (نَفس inputs → نَفس outputs عَبر runs). Rule #21 يَحرُس **spatial portability** (نَفس code → يَعمَل عَبر compilers/منصَّات). الـ rule مُتَناظِرَة وَ مُكَمِّلَة.

#### القاعِدَة في سَطر واحِد

> **«كُلّ كود DAL ≥ B (+ كُلّ wire/persistence/IPC format بِغَضّ النَظَر عَن DAL) يَجِب أن يُترجَم بِنَجاح عَلى GCC + Clang + arm-none-eabi + Emscripten بِـ `-Wpedantic -Wall -Wextra -Werror` بِدون تَغيير الكود. كُلّ raw `int`/`long`/`short`/`char` في DAL ≥ B = blocker. كُلّ compiler extension (`__builtin_*`، `__attribute__((packed))`، `#pragma pack`) بِدون portable fallback = blocker. كُلّ wire format بِلا `static_assert(sizeof + alignof + endianness)` = blocker.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Integer types في DAL ≥ B | يَجِب `std::int8_t/16_t/32_t/64_t` أَو `std::uint*_t` أَو `std::size_t` صَراحَةً. **مَمنوع** raw `int`، `unsigned int`، `long`، `unsigned long`، `short`، `char` كَ numeric storage. الـ `char` مَسموح فَقَط لِـ string/text |
| Compiler extensions | **مَمنوع** `__builtin_*` (e.g. `__builtin_bswap32`، `__builtin_clz`، `__builtin_expect`)، `__attribute__((packed))`، `__attribute__((aligned))`، `#pragma pack`، `__forceinline`، `__declspec`. الـ portable alternatives: `<bit>` C++20 (`std::byteswap`، `std::countl_zero`)، `[[likely]]`/`[[unlikely]]` C++20، `static_assert(sizeof + alignof)`، `alignas`، `[[gnu::always_inline]]` فَقَط لَو justified |
| Wire / persistence / IPC format | يَجِب أن يَحمِل في الـ header (a) `static_assert(sizeof(<type>) == N)`، (b) `static_assert(alignof(<type>) <= M)` لِلـ tightest target alignment، (c) endianness lock صَريح عَبر `static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__)` أَو portable byte-swap. **مَمنوع** الاعتِماد عَلى الـ native struct layout (الـ compiler حُرّ في إضافَة padding) |
| CMake build flags | `CMAKE_CXX_EXTENSIONS OFF` + `-Wpedantic -Wall -Wextra -Werror` (لِـ DAL ≥ B targets) إلزاميّ في كُلّ target (host + ARM + WASM + Linux cross). الـ `-Wpedantic` يَلتَقِط نُحوياً GCC/Clang extensions. **مَمنوع** `-fpermissive` |
| Platform-specific code | لَو حَتمياً مَطلوب (e.g. `__BYTE_ORDER__` check، `_WIN32` guard، intrinsics)، يَجِب أن يَكون في **ملَفّ مُنفَصِل** تَحت `platform/<name>/` أَو خَلف `#if defined(...)` صَريح + `#else` portable fallback. **مَمنوع** الـ silent assumption (`#ifdef __GNUC__` بِلا `#else` = portable bug صامِت) |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: raw int (حَجم غَير مَضمون)
int sensor_value;                          // ← مَمنوع: 4 على ARM، 4 على Linux x86-64
                                            // (لَكِن قَد يَكون 2 عَلى MSP430!)
write_to_file(&sensor_value, 4);            // ← يَفتَرِض sizeof(int)==4 ضِمنياً
long delta_us;                              // ← أَسوَأ: 4 عَلى Linux x86-32، 8 عَلى Linux x86-64
                                            // → الـ binary format يَنكَسِر بَين الـ host وَ الـ ARM

// ❌ النَمَط 2: compiler builtin بِلا fallback
uint32_t swap32(uint32_t x) {
    return __builtin_bswap32(x);            // ← يَعمَل عَلى GCC/Clang، يَفشَل عَلى MSVC
}                                            // (وَ في WASM bytecode الَّذي يُتَرجَم لاحِقاً)

// ❌ النَمَط 3: packed struct بِلا static_assert
struct __attribute__((packed)) WireFrame {  // ← GCC extension، لَيست ISO C++
    uint16_t magic;
    uint32_t timestamp;
    float    data;
};                                           // ← لا يَعمَل عَلى MSVC (يَستَخدِم #pragma pack)
                                            // ← يُسَبِّب unaligned access fault عَلى Cortex-M
                                            //   لَو الـ frame في buffer غَير مُحاذٍ

// ❌ النَمَط 4: hidden endianness assumption
void write_u32(uint8_t* buf, uint32_t v) {
    memcpy(buf, &v, 4);                     // ← يَفتَرِض الـ host endianness يُطابِق الـ wire
}                                            // الـ host LE + wire LE = ok
                                            // الـ host BE + wire LE = bug صامِت
```

#### الـ 4 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: fixed-width types صَراحَةً
std::int32_t sensor_value;                  // ← 4 bytes مَضمونَة عَلى كُلّ منصَّة
write_to_file(&sensor_value, sizeof(sensor_value));  // ← لا افتِراض ضِمنيّ
std::int64_t delta_us;                      // ← 8 bytes مَضمونَة، لا يَخلِط مَع long

// ✅ النَمَط 2: portable byte swap (shift-and-or، لَيس builtin)
constexpr uint32_t swap32(uint32_t x) {
    return ((x & 0xFF000000u) >> 24) |
           ((x & 0x00FF0000u) >>  8) |
           ((x & 0x0000FF00u) <<  8) |
           ((x & 0x000000FFu) << 24);
    // أَو لَو C++20 available:
    // return std::byteswap(x);
}

// ✅ النَمَط 3: static_assert على الـ wire layout
struct WireFrame {
    std::uint16_t magic;
    std::uint16_t _pad;                     // ← explicit padding، لَيس implicit
    std::uint32_t timestamp;
    float         data;
};
static_assert(sizeof(WireFrame) == 12, "WireFrame layout drift");
static_assert(alignof(WireFrame) <= 4, "WireFrame alignment too strict for Cortex-M");
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
              "WireFrame is endian-locked little-endian");

// ✅ النَمَط 4: explicit byte-by-byte serialisation (endian-explicit)
inline uint16_t be16_to_host(uint8_t hi, uint8_t lo) noexcept {
    return static_cast<uint16_t>((static_cast<uint16_t>(hi) << 8) | lo);
}
// pattern مَوجود فِعلاً في @/home/yoga/FULL/m13/embedded/drivers/power/ina226/ina226_driver.cpp:18-20
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `int sensor_value;` في `core_cpp/src/{nav,gnc,dynamics}/` | `std::int32_t sensor_value;` | `int` size غَير مَضمون (16 عَلى some MCUs، 32 عَلى ARM/x86)، الـ wire/struct يَنكَسِر |
| `long delta_us;` | `std::int64_t delta_us;` أَو `std::int32_t` | `long` = 4 عَلى Linux x86-32، 8 عَلى Linux x86-64، 4 عَلى Windows 64-bit → binary mismatch |
| `__builtin_bswap32(x)` | shift-and-or pattern أَو `std::byteswap` (C++20) | الـ builtin يَكسِر MSVC + قَد يَكسِر بَعض targets cross-compile |
| `__attribute__((packed))` | `static_assert(sizeof + alignof)` + explicit padding | الـ packed يُسَبِّب unaligned access fault عَلى Cortex-M + غَير ISO |
| `#pragma pack(1)` | نَفس البَديل أَعلاه | MSVC-specific، يَكسِر GCC silently |
| `memcpy(buf, &u32, 4)` بِدون endianness check | `static_assert(__BYTE_ORDER__ == ...)` + memcpy، أَو byte-by-byte explicit | hidden endianness assumption، يَكسِر BE targets صامِتاً |
| `#ifdef __GNUC__` ... `#endif` بِلا `#else` portable | `#if defined(__GNUC__) ... #else portable_impl(...); #endif` | لَو compiler ثاني، الكود يَفشَل في الـ link silently |
| `unsigned char buffer[100];` كَ byte storage | `std::uint8_t buffer[100];` | `char` signedness مُعتَمَد عَلى الـ platform (signed عَلى x86، unsigned عَلى ARM افتِراضياً) |
| `size_t` بِدون `std::` prefix | `std::size_t` | `size_t` في الـ global namespace يَعتَمِد عَلى include order |
| `-fpermissive` في الـ CMake | إصلاح الـ warnings الفِعليَّة | `-fpermissive` يَقبَل non-ISO code → portability bug صامِت |

#### Pattern Reference (لِلتَقليد)

- **Endianness lock + static_assert**: `@/home/yoga/FULL/m13/embedded/protocols/bridge_v1.hpp:42-49` — `static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__)` يَرفُض big-endian compile بِخَطَأ صَريح. **النَمَط المَرجِعيّ في JIHAD**
- **Fixed-width wire format**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/control/gain_table.hpp:74-89` — كُلّ حَقل `std::uint32_t`/`std::uint16_t`، + `static_assert(sizeof(GainTableHeader) == 32)` + `static_assert(alignof(...) <= 8)` لِـ Cortex-M7
- **Explicit byte-by-byte serialisation**: `@/home/yoga/FULL/m13/embedded/drivers/power/ina226/ina226_driver.cpp:18-25` — `be16_to_host(hi, lo)` shift-and-or، لَيس `memcpy` + builtin
- **CMake portability flags**: `@/home/yoga/FULL/m13/core_cpp/CMakeLists.txt:13` — `set(CMAKE_CXX_EXTENSIONS OFF)` + `@/home/yoga/FULL/m13/core_cpp/CMakeLists.txt:21` — `-Wpedantic`
- **Cross-compile toolchain explicit**: `@/home/yoga/FULL/m13/embedded/cmake/arm-none-eabi.cmake:29-31` — `CMAKE_SYSTEM_NAME=Generic` + `CMAKE_CROSSCOMPILING=TRUE` + `@/home/yoga/FULL/m13/embedded/cmake/aarch64-linux.cmake` لِـ RPi/Jetson
- **Emscripten branch**: `@/home/yoga/FULL/m13/core_cpp/CMakeLists.txt:54-59` — `if(CMAKE_SYSTEM_NAME STREQUAL "Emscripten")` يُنَظِّم الـ WASM target

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,math,control}/` flight_essential + flight_optional (DAL ≥ B)
- `embedded/drivers/`، `embedded/runtime/`، `embedded/rt/`، `embedded/boards/`، `embedded/bootloader/` (كُلّ ما يَطير عَلى ARM)
- **كُلّ wire/persistence/IPC format بِغَضّ النَظَر عَن DAL**: `embedded/protocols/`، `core_cpp/include/jihad/control/gain_table.hpp`، MCAP serialisation، `shared/protocol/`، `core_cpp/src/io/`، الـ pybind structs الَّتي تَعبُر إلى Python
- CMake build flags في كُلّ target

لا تَنطَبِق على:
- DAL D modules (UI، theming، Vue components) — `int` في TypeScript مَسموح
- Design-only modules (`covariance_homing.cpp`، `eigenstructure_assignment.cpp`) — لا تَطير
- Vendor 3rd-party deps في `_deps/` (nlohmann json، googletest، FreeRTOS) — خارِج JIHAD code
- `py_glue/m13_py/server/*.py` (Python tying)، `tools/*.py` (CI helpers) — لَيست C++

#### Enforcement (مُجَدوَل J-R7.11.4 + J-R7.11.5)

- **CI gate جَديد** `tools/check_portability.py`:
  1. grep `^\s*(int|unsigned\s+int|long|unsigned\s+long|short|unsigned\s+short)\s+\w+` في `core_cpp/src/{nav,gnc,dynamics,estimator,sim,math,control}/` + `embedded/drivers/` + `embedded/runtime/` + `embedded/rt/` + `embedded/boards/` → fail (مَع allow-list لِـ `enum`، `for (int i = ...)` loop counters لاحِقاً لَو وَفَّر noise)
  2. grep `__builtin_(bswap|clz|ctz|popcount|expect|prefetch|unreachable)` في الـ scope أَعلاه → fail
  3. grep `__attribute__\s*\(\s*\(packed\)\s*\)` + `#pragma\s+pack` في كُلّ JIHAD code → fail
  4. grep `-fpermissive` في الـ CMakeLists → fail
- **CI gate جَديد** `tools/check_wire_format_static_assert.py`:
  1. لِكُلّ `struct` في ملَفّات `embedded/protocols/*.hpp`، `core_cpp/include/jihad/{control,io,mdb}/*.hpp`، `shared/protocol/*.hpp` يَحوي fixed-width fields → fail لَو ناقِص `static_assert(sizeof(...))` خَلال 20 سَطر بَعد الـ struct
  2. لِكُلّ wire/persistence header → fail لَو ناقِص endianness lock (`static_assert(__BYTE_ORDER__ == ...)`) أَو explicit byte-by-byte serialisation
- **`tools/check_cmake_portability.py`**:
  1. `CMAKE_CXX_EXTENSIONS OFF` مَوجود في كُلّ `CMakeLists.txt` يُنشِئ targets
  2. `-Wpedantic` + `-Wall` + `-Wextra` مَوجودَة في كُلّ flight target
  3. `-fpermissive` غَير مَوجود
- **MOCK_DEBT entry** `portability_waiver` kind لِأَيّ استِثناء مُبَرَّر (e.g. legacy `int` في design-only، lookup table الَّتي تَحتاج migration) مَع `remove_by_session`
- **MSVC nightly probe** (اختياريّ، J-R7.12+): build الـ host portion على MSVC في CI nightly كَ second-compiler validation — يَكشِف GCC extensions تَسَلَّلَت

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | المَرحَلَة |
|---|---|---|
| **#20** Determinism | نَفس input → نَفس output عَبر runs | temporal (زَمَن) |
| **#21** Portability | نَفس code → يَعمَل عَبر compilers/منصَّات | spatial (مَكان) |
| **R2** 4-axis parity | C++/Py/WASM/firmware يُعطون نَفس النَتيجَة | spatial + numerical (تَحقُّق نَهائيّ) |
| **#6** Source-Set | flight vs design separation | scope |
| **#8** Target Profile | mcu/linux/accelerated explicit | hardware target |

Rule #21 + Rule #20 + R2 parity = **«الكود يَعمَل في كُلّ مَكان، يُنتِج نَفس النَتائِج، عَبر كُلّ الأَزمِنَة»**. الـ 4 معاً = portability ضامِنَة بِالكامِل.

#### F17 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F17 | Hidden portability assumption (raw `int`/`long` يَفتَرِض حَجم مُعَيَّن، `__builtin_*` يَفتَرِض GCC/Clang، `__attribute__((packed))` يَكسِر MSVC + يُسَبِّب unaligned access عَلى ARM، missing `static_assert` عَلى wire layout يَكسِر الـ binary format بَين الـ host وَ الـ target صامِتاً، `#ifdef __GNUC__` بِلا fallback يَكسِر الـ link عَلى compiler ثاني، `-fpermissive` يَقبَل non-ISO code → الكود يَعمَل عَلى host وَ يَفشَل عَلى ARM/WASM دون رسالة واضِحَة) | Rule #21 `tools/check_portability.py` (raw int + builtins + packed + pragma pack + -fpermissive في hot paths) + `tools/check_wire_format_static_assert.py` (كُلّ wire struct لَه sizeof + alignof + endianness assert) + `tools/check_cmake_portability.py` (CMAKE_CXX_EXTENSIONS OFF + -Wpedantic) + R2 4-axis parity gate (implicit catch — لَو portable bug تَسَرَّبَ، WASM/ARM يَفشَل) + `MOCK_DEBT.yaml::portability_waiver` لِلـ legacy debt + MSVC nightly probe |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-21` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
