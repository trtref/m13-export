> Rule #12 — Adversarial Input Hardening (DAL ≥ B)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #12 — Adversarial Input Hardening (DAL ≥ B)

> أُسِّسَت **2026-05-19** بَعد اكتِشاف NaN-poisoning bug في الـ EKF15/22 + UKF15 + CKF15. القَواعِد السابِقَة كُلُّها **بُنيوية** (هل الكود مَوجود؟ مُتَّصِل؟ مُختَبَر؟). هذه القاعِدَة **عَدَدية**: هل الخوارزمية تَنجو مِن input عَدائيّ؟

> **«كُلّ كود DAL ≥ B في hot path يَجِب أن يَتَعامَل مع المُدخَلات السَيِّئة (zero، NaN، Inf، subnormal، negative، near-singular) كَما يَتَعامَل مع المُدخَلات الجَيِّدة — يَرفُض بِأَمان، لا يَنهار صامِتاً.»**

| الحالة | السلوك |
|---|---|
| sigma / variance / weight من external source | **R-floor إلزاميّ**: `max(σ², ε²)` حَيث ε = 1e-12 على الأَقَلّ |
| matrix `.inverse()` على hot path | **مَمنوع** — استَخدِم `ldlt()` / `llt()` / `householderQr()` + فَحص `info()` |
| فَحص النَجاح | يَجِب أن يَكون **قَبل** استِخدام النَتيجَة (لا بَعد) — قَبل أَيّ `if (chi2 > ...)` أو `if (cost < ...)` |
| Scalar comparisons على قِيَم مُحسوبَة | يَجِب فَحص `isfinite(x)` صَراحَةً (لأنّ `NaN > X == false` في IEEE 754) |
| Kalman update | **Joseph form** إلزاميّ لِلـ DAL ≥ B: `(I-KH)P(I-KH)^T + KRK^T` (يَحفَظ PSD)، لا `(I-KH)P` |
| symmetrization | بَعد كُلّ predict **و** كُلّ update: `P = 0.5*(P + P^T)` |
| Copy-paste pattern عَبر مَلَفّات | لو الـ pattern مَعيب، يَنتَشِر — CI grep يَكشِف `.inverse()` في `core_cpp/src/nav/` و `core_cpp/src/gnc/` |
| Test fixture | كُلّ algorithm DAL ≥ B لَه `test_<algo>_adversarial.cpp` يَحقُن zero/NaN/Inf/subnormal/negative + يَتَحَقَّق أنّ state سَليم |
| ادّعاء «X complete» لـ DAL ≥ B | adversarial test + IEEE 754 audit comment + R-floor + LDLT-before-gate كُلُّها مَوجودَة |

**الـ 4 فَحوصات قَبل قَبول كود DAL ≥ B**:

1. **R-floor**: كُلّ matrix ضَوضاء مَبنيّة مِن user/sensor sigmas تَستَخدِم `max(σ², 1e-12)`
2. **Solve-before-gate**: كُلّ `chi² > threshold` أَو `cost < threshold` يُسبَق بِـ `ldlt.info() == Success && ldlt.isPositive()` rejection
3. **NaN-safe compare**: كُلّ `x > threshold` على scalar مُحسوب → `if (!isfinite(x) || x > threshold) reject`
4. **Adversarial fixture**: ≥ 1 test يَحقُن `sigma=0`، `NaN measurement`، `P-collapse + tight-R`، وَيَتَحَقَّق أنّ الـ state remains finite + rejections_total زادَت
5. **Inline assertion density (Holzmann Rule 5)**: كُلّ function DAL ≥ B في hot path تَحوي **≥ 1 assertion** (pre-condition أَو post-condition أَو loop-invariant) تَفحَص anomalous state في runtime. الـ assertions تَكون `JIHAD_ASSERT(expr)` (side-effect free، Boolean test). المَقصود: الكود يَحمي **نَفسه** في runtime — لَيس فَقَط في الـ tests الخارِجيَّة. أَمثِلَة: `JIHAD_ASSERT(dt_s > 0.0)` في بِدايَة `predict()`، `JIHAD_ASSERT(P.isFinite())` بَعد update، `JIHAD_ASSERT(iter < kMaxIter)` في loop body. الـ assertions **لا تُعَطَّل** في flight build، وَهي **fail-stop** لا error-return: التَطبيق (`core_cpp/include/jihad/common/assert.hpp::JIHAD_ASSERT` عَبر `no_exceptions.hpp::JIHAD_ASSERT_FAIL`) يَرمي `std::invalid_argument` على الـ host (يَلتَقِطها الـ factory/test boundary فَتُصبِح rejection — هذا الـ catch هو الـ recovery path)، وَيَعمَل `__builtin_trap()` (تَعليمَة `udf` على Cortex-M7) في ARM/freestanding STRICT (`-fno-exceptions`) فَيَقود الـ hardware watchdog المَركَبَة إلى safe state. لَيس `abort()` غامِض وَلا تَعطيل صامِت — الفَشَل مَرئيّ دائماً (Rule #13). Holzmann 2006: «Statistics for industrial coding efforts indicate that unit tests often find at least one defect per 10 to 100 lines of code written. The odds of intercepting defects increase with assertion density.»

**الـ IEEE 754 audit comment** (مَطلوب في كُلّ مَلَفّ DAL ≥ B في hot path):

```cpp
// IEEE 754 audit (Rule #12):
//  - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//  - All divisions check denominator (or use floor / safe_divide).
//  - All matrix solves check info() before using result.
//  - All sigma inputs floored to max(σ², 1e-12).
//  - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
```

**Pattern reference (الصحيح)**: `@/home/yoga/FULL/m13/core_cpp/src/nav/imm.cpp:317-321` يَستَخدِم LDLT-with-fallback. الـ EKF15/22 + UKF15 + CKF15 يَستَخدِمون النَمط المَعيب وَيَجِب إصلاحُهم في J-R7.6.1.

**Anti-patterns الَّتي تَكشِفُها**:

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `S_inv = S.inverse(); if (chi2 > 25) return;` | `ldlt = S.ldlt(); if (!ldlt.isPositive()) return; chi2 = y.dot(ldlt.solve(y));` | `S.inverse()` يُنتِج NaN صامِتاً → `NaN > 25 == false` → بَوّابَة تَفشَل بالضبط حين تُحتاج |
| `R.diagonal() = sigma * sigma;` | `R.diagonal() = max(sigma*sigma, 1e-12);` | `sigma=0` (config error / GPS dropout) → S شاذة → فَلتَر يَنفَجِر |
| `P = (I - K*H) * P;` | `T = I - K*H; P = T*P*T.transpose() + K*R*K.transpose();` | الـ naive form يَفقُد PSD بَعد آلاف tics، Joseph يَحفَظُها |
| `if (chi2 > threshold)` بدون `isfinite` | `if (!isfinite(chi2) \|\| chi2 > threshold)` | NaN يَمُرّ مِن البَوّابَة لِأنّ كُلّ مُقارَنَة معَه = false |
| تَناظر فَقَط بَعد update | تَناظر بَعد كُلّ predict + update | اللاتَناظر يَتَراكَم بَين تنبؤات مُتَتالِيَة بِدون GPS |

**Scope**: تَنطَبِق على EKF (الأَربعَة)، UKF، CKF، LQR (DARE solve)، MPC (QP solve)، allocation (pseudo-inverse)، guidance (PN division-by-cosine)، estimator innovations. لا تَنطَبِق على DAL D (UI، theming، sidebar).

**Enforcement**: J-R7.6.1 (إصلاح EKF15/22 + UKF15 + CKF15)، J-R7.6.2 (CI grep `\.inverse\(\)` في `core_cpp/src/{nav,gnc}/`)، J-R7.6.3 (adversarial fixtures لِكُلّ DAL ≥ B algorithm).
