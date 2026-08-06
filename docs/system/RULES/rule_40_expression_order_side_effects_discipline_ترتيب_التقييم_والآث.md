> Rule #40 — Expression Order & Side-Effects Discipline (ترتيب التقييم والآثار الجانبيّة — JSF-AV §4.28)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #40 — Expression Order & Side-Effects Discipline (ترتيب التقييم والآثار الجانبيّة — JSF-AV §4.28)

> أُسِّسَت **2026-05-31** بَعد مُراجَعَة المرجع البرمجيّ الأساسيّ **JSF-AV** §4.28 Expressions + §4.28.4 Order of Execution (https://www.stroustrup.com/JSF-AV-rules.pdf). النِظام أَخَذَ مِن نَفس المرجع §4.24 (flow control) في #27، لَكِنّ **§4.28 (AV 204.1/157/213/204) — ترتيب التقييم والآثار الجانبيّة داخِل التعبير — بَقِيَ غَير مُؤَسَّس**.
>
> #27 حَرَسَ تَدفّق التحكّم (switch/if/FP equality/FP loop counter)، لَكِنّ **لا قاعِدَة تَحرُس الآثار الجانبيّة داخِل التعبير نَفسه**. الترتيب غَير المُحَدَّد (unspecified evaluation order) + أثر جانبيّ = نَتيجَة تَختَلِف بَين المترجمات → يَكسِر R2 4-axis parity صامِتاً (الـ host ≠ ARM ≠ WASM) وَيَظهَر كَأنّه «خطأ عَدَديّ» بَينَما هو سُلوك غَير مُحَدَّد.

#### القاعِدَة في سَطر واحِد

> **«ممنوع وَضع أثر جانبيّ (تعديل مُتَغَيِّر، أَو استدعاء دالّة تُعَدِّل state) داخِل تعبير ترتيب تقييمه غَير مُحَدَّد في DAL ≥ B: لا `f(i++, i++)`، لا `a[i] = i++`، لا تعديل نَفس المُتَغَيِّر مَرَّتَيْن في تعبير واحِد، لا أثر جانبيّ في الطرف الأيمن لِـ `&&`/`||`/`sizeof`/comma operator. قيمَة التعبير يَجِب أن تَكون ثابِتَة تَحت أيّ ترتيب تقييم يَسمَح بِه المعيار (AV 204.1)؛ استَخدِم أقواس صَريحَة وَلا تَعتَمِد عَلى أسبقيّة العوامل (AV 213). الأثر الجانبيّ الواحِد في سَطر مُستَقِلّ.»**

#### الـ 4 شُروط الإلزاميَّة (مُطابِقَة لِـ AV 204.1/157/213/204)

| الحالَة | السُلوك | البَند |
|---|---|---|
| تعبير يَحوي أكثر مِن أثر جانبيّ | يُفَكَّك إلى عِبارات مُستَقِلَّة (`i++` في سَطر، ثُمّ الاستِخدام) — قيمَته ثابِتَة تَحت أيّ ترتيب | AV 204.1 |
| `&&` / `\|\|` / `sizeof` / comma | الطرف الأيمن (وَالمعامِل) خالٍ مِن أثر جانبيّ | AV 157 + AV 204 |
| أسبقيّة العوامل | أقواس صَريحَة — لا اعتِماد عَلى ترتيب الأسبقيّة الضِمنيّ | AV 213 |
| comma operator | **مَمنوع** خارِج تَهيئة for التَقليديّة (المُستَبدَلَة أصلاً بِـ while في #27/AV 200) | AV 213 |

#### أَنماط مَحظورَة ✗ / مَسموحَة ✓

```cpp
// ✗ أثران جانبيّان في تعبير ترتيبه غَير مُحَدَّد
f(i++, i++);          // ← أيّ i++ أوّلاً؟ غَير مُحَدَّد → host ≠ ARM
a[i] = i++;           // ← a[i] القديمة أم الجديدة؟ غَير مُحَدَّد
x = ++n + n++;        // ← n تُعَدَّل مَرَّتَيْن في تعبير واحِد → UB

// ✗ أثر جانبيّ في الطرف الأيمن لِـ &&
if (ready && start_motor())   // ← متى يَعمَل start_motor()؟ غامِض (AV 157)

// ✓ كُلّ أثر جانبيّ في سَطر مُستَقِلّ، ترتيب صَريح
const int a0 = i; ++i;
const int a1 = i; ++i;
f(a0, a1);            // ← ترتيب مُحَدَّد، نَفس النَتيجَة عَبر كُلّ المترجمات

// ✓ الأثر الجانبيّ قَبل الشرط، لا داخِله
const bool motor_ok = start_motor();
if (ready && motor_ok) { /* ... */ }
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `f(i++, i++)` / `a[i] = i++` | فَكِّك إلى عِبارات مُستَقِلَّة | ترتيب التقييم غَير مُحَدَّد → host ≠ ARM ≠ WASM → R2 parity يَفشَل |
| `x = ++n + n++` | تعديل واحِد لِكُلّ مُتَغَيِّر لِكُلّ عِبارَة | تعديل مُتَغَيِّر مَرَّتَيْن في تعبير = UB |
| أثر جانبيّ في `a && side_effect()` | احسُب الأثر قَبل الشرط | AV 157 — short-circuit يُخفي متى يَعمَل |
| `if (a & b == c)` (اعتِماد أسبقيّة) | `if ((a & b) == c)` أقواس صَريحَة | AV 213 — الأسبقيّة الضِمنيّة تُخطِئ القارِئ + المُترجِم |

#### Pattern Reference (لِلتَقليد)

- **أثر جانبيّ واحِد لِكُلّ عِبارَة**: `@/home/yoga/FULL/m13/core_cpp/src/sim/closed_loop_runner.cpp` — الـ tick loop يَفصِل كُلّ خَطوَة (snapshot ثُمّ nav ثُمّ guidance...) بِأثر جانبيّ واحِد لِكُلّ سَطر، لا تعابير مُركَّبَة.
- **integer loop counter صَريح**: نَفس المَلَفّ — `for (int i = ...; ++i)` مَع `sim_t = i * dt` (لا أثر جانبيّ داخِل تعبير).
- **Anti-pattern reference (المرجع)**: JSF-AV AV 204.1 + AV 157 (§4.28) — order-of-evaluation/side-effects؛ التأسيس مِن المرجع + coverage gap، لَيس مِن bug حَيّ.

#### Scope

تَنطَبِق عَلى `core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math}/` flight_essential + flight_optional (DAL ≥ B) + `embedded/{drivers,runtime,rt}/`. لا تَنطَبِق عَلى DAL D (UI)، tests، generated code.

#### Enforcement (مُجَدوَل J-R7.42.1 .. J-R7.42.2)

- **J-R7.42.1** (~3h): تَفعيل `-Wsequence-point` (GCC) + `-Wunsequenced` (Clang) + `-Wparentheses` في كُلّ targets + sweep لِلـ violations.
- **J-R7.42.2** (~2h): `tools/check_expression_side_effects.py` (AST grep لِـ multiple side-effects في تعبير + comma operator + أثر جانبيّ في الطرف الأيمن لِـ `&&`/`||`) + populate `MOCK_DEBT.yaml::expression_order_debt` لِلـ legacy.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | العَلاقَة بِـ #40 |
|---|---|
| **#27** Defensive Branching | #27 يَحرُس تَدفّق التحكّم (switch/if/FP)؛ #40 يَحرُس التعبير نَفسه (order + side-effects) |
| **R2** 4-axis parity | #40 يَسُدّ سَبَباً بَنيَوِياً لِفَشَل الـ parity (يَظهَر كَخطأ عَدَديّ وهميّ) |
| **#20** Determinism | الترتيب غَير المُحَدَّد = مَصدَر non-determinism عَبر المترجمات؛ #40 يُغلِقه مِن الجَذر |

#### F35 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F35 | Order-dependent expression (أثر جانبيّ — تعديل مُتَغَيِّر أَو استدعاء يُعَدِّل state — داخِل تعبير ترتيب تقييمه غَير مُحَدَّد: `f(i++, i++)`، `a[i] = i++`، تعديل مُتَغَيِّر مَرَّتَيْن، أثر في الطرف الأيمن لِـ `&&`/`||` → النَتيجَة تَختَلِف بَين المترجمات → host ≠ ARM ≠ WASM → يَكسِر R2 4-axis parity صامِتاً ويَظهَر كَأنّه «خطأ عَدَديّ» بَينَما هو unspecified/undefined behavior — JSF-AV AV 204.1/157/213 violation) | Rule #40 compiler flags (`-Wsequence-point` GCC + `-Wunsequenced` Clang + `-Wparentheses`) + `tools/check_expression_side_effects.py` (AST grep: multiple side-effects/comma operator/side-effect في الطرف الأيمن لِـ `&&`/`||`) + `MOCK_DEBT.yaml::expression_order_debt` |
