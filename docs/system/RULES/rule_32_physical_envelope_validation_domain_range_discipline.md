> Rule #32 — Physical Envelope Validation (Domain Range Discipline)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #32 — Physical Envelope Validation (Domain Range Discipline)

> أُسِّسَت **2026-05-24** بَعد قِراءَة تَقرير Ariane 5 Flight 501 (Lions Report، ESA/IB-X-1819، 1996). السَبَب الجَذريّ لِتَدمير الصاروخ: مُتَغَيِّر داخِليّ (الانحِراف الأُفقيّ `BH`) تَجاوَزَ نِطاق `int16` لِأنّ مَسار Ariane 5 يُنتِج سُرعَة أُفقيَّة 5× أَعلى مِن Ariane 4 — **لَم يُوَثَّق** هذا الافتِراض في أَيّ مَكان. القيمَة كانَت **رَقَماً صَحيحاً** (Rule #12 لا تَكشِفه — لَيس NaN)، **بِوِحدَة صَحيحَة** (Rule #25 لا تَكشِفه)، لَكِنَّها **مُستَحيلَة فيزيائياً** لِلمَنظومَة الحاليَّة.
>
> Rule #12 يَسأَل: **«هَل الرَقَم رَقَم؟»** (لَيس NaN/Inf). Rule #25 يَسأَل: **«ما وِحدَته؟»** (متر/ثانيَة/كيلوغرام). **Rule #32 يَسأَل: «هَل الرَقَم مُنطَقيّ فيزيائياً لِهذه المَنظومَة؟»** — هَل السُرعَة ضِمنَ مَدى الصاروخ؟ هَل زاوية الهُجوم ضِمنَ جَداوِل الإيروديناميك؟ هَل الارتِفاع ضِمنَ نَموذَج الغِلاف الجَوّيّ؟

#### القاعِدَة في سَطر واحِد

> **«كُلّ مُتَغَيِّر في DAL ≥ B يُمَثِّل كَمّيَّة فيزيائيَّة يَجِب أن يَحمِل: (1) `constexpr` لِلحَدّ الأَدنى وَالأَعلى مَع تَعليق يَشرَح السَبَب الفيزيائيّ، (2) `JIHAD_ASSERT(val >= kMin && val <= kMax)` في كُلّ نُقطَة دُخول. القيمَة خارِج النِطاق = رَفض فَوريّ (Rule #13 fail-loud)، لَيس `clamp` صامِت. النِطاق مُستَنبَط مِن الفيزياء (جَداوِل إيرو، مُواصَفات المُحَرِّك، نَموذَج الجَوّ) — لَيس اختياريّاً.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| مُتَغَيِّر يُمَثِّل كَمّيَّة فيزيائيَّة في DAL ≥ B | يَحمِل `constexpr Scalar kFooMin = ...; constexpr Scalar kFooMax = ...;` مَع تَعليق يَشرَح: (أ) المَصدَر الفيزيائيّ (جَدوَل إيرو، مُواصَفات حَسّاس، نَموذَج جَوّ)، (ب) لِماذا هذه الحُدود (لَيس اعتِباطيّ). الـ comment يَحوي citation إن أَمكَن |
| كُلّ نُقطَة دُخول (دالَّة `predict`، `update`، `compute`، `step`) | `JIHAD_ASSERT(val >= kMin && val <= kMax)` لِكُلّ input فيزيائيّ. القيمَة خارِج النِطاق = error return / rejection فَوريّ — **لا `clamp` صامِت** (يَكسِر Rule #13) |
| ادّعاء «session complete» على algorithm DAL ≥ B | يَتَطَلَّب: كُلّ input/state الفيزيائيّ لَه envelope bounds مُوَثَّقَة + assertions مَوجودَة. لا «`dt > 0`» بِدون «`dt < kMaxDt`» |
| إضافَة صاروخ جَديد لِلمَكتَبَة | الـ envelope bounds في الكود يَجِب أن تَستوعِبه — لَو الصاروخ الجَديد يَتَجاوَز `kMaxMach` (مَثَلاً Mach 10 بَينَما الحَدّ 8)، يَجِب تَوسيع الحَدّ **مَع تَوسيع الجَداوِل** (لا حَدّ بِلا جَدوَل) |

#### النِطاقات المَرجِعيَّة (أَوَّل تَطبيق)

| الكَمّيَّة | الحَدّ الأَدنى | الحَدّ الأَعلى | السَبَب |
|---|---|---|---|
| `dt_s` | `1e-6` | `0.1` | أَقَلّ = لا مَعنى عَدَدِيّ، أَكثَر = فِقدان دِقَّة الـ integrator |
| `mach` | `0.0` | `10.0` | جَداوِل الإيرو الحاليَّة تُغَطّي حَتّى Mach 8، هامِش 25% |
| `alpha_rad` | `-π/2` | `+π/2` | زاوية هُجوم 90° = حَدّ فيزيائيّ مُطلَق |
| `altitude_m` | `-500` | `200_000` | تَحت سَطح البَحر (بَحر مَيّت) إلى حَدّ نَموذَج ISA المُوَسَّع |
| `dynamic_pressure_Pa` | `0.0` | `5e6` | 5 MPa = حَدّ بِنيَوِيّ واقِعيّ لِلصَواريخ التَكتيكيَّة |
| `mass_kg` | `0.01` | `1e6` | أَصغَر مِن 10g = لَيس صاروخ، أَكبَر مِن 1000 طُنّ = خارِج النِطاق |
| `thrust_N` | `0.0` | `2e7` | 20 MN = F-1 مُحَرِّك Saturn V (أَقصى تاريخيّاً) |
| `angular_rate_rad_s` | `-50` | `+50` | 50 rad/s ≈ 480°/s — تَجاوُز = فِقدان السَيطَرَة |
| `fin_deflection_rad` | `-0.5` | `+0.5` | ±28.6° — الحَدّ الميكانيكيّ النَموذَجيّ لِلزَعانِف |

#### الـ 3 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: assertion بِدون حَدّ أَعلى (نِصف فَحص)
JIHAD_ASSERT(dt_s > 0.0);
// ← dt_s = 1000.0 يَمُرّ — لَكِنّه لا مَعنى لَه فيزيائياً

// ❌ النَمَط 2: clamp صامِت بَدَل رَفض
alpha_rad = std::clamp(alpha_rad, -kMaxAlpha, kMaxAlpha);
// ← الكود يَقبَل قيمَة مُستَحيلَة وَيُعَدِّلها بِصَمت — يَكسِر Rule #13

// ❌ النَمَط 3: حَدّ بِلا تَبرير
constexpr double kMaxSpeed = 5000.0; // ← لِماذا 5000؟ مِن أَين؟
```

#### الـ 3 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: نِطاق كامِل مَع تَبرير
// Physical envelope: aero tables cover Mach [0, 8]; 25% margin → 10.
// Source: fleet max = Mach 7.8 (BrahMos-class), tables in aero_coeffs.csv.
constexpr Scalar kMachMin = 0.0;
constexpr Scalar kMachMax = 10.0;

void AerodynamicsModel::compute(Scalar mach, ...) {
    JIHAD_ASSERT(mach >= kMachMin && mach <= kMachMax);
    // ...
}

// ✅ النَمَط 2: dt كامِل (لا نِصف فَحص)
// Integration step: below 1μs = numerically meaningless for 4th-order RK.
// Above 100ms = integration error exceeds 1% on stiff trajectories.
constexpr Scalar kDtMin_s = 1e-6;
constexpr Scalar kDtMax_s = 0.1;

void Simulator::step(Scalar dt_s) {
    JIHAD_ASSERT(dt_s >= kDtMin_s && dt_s <= kDtMax_s);
    // ...
}

// ✅ النَمَط 3: تَوسيع حَدّ مَع تَوسيع جَدوَل (لَيس حَدّ بِلا data)
// BEFORE: kMachMax = 8.0 (tables cover [0, 8])
// AFTER:  kMachMax = 12.0 (tables extended to Mach 12 for HGV-class)
// COMMIT: "extend aero tables to Mach 12 + update kMachMax" — الاثنان مَعاً
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `JIHAD_ASSERT(dt > 0)` بِدون حَدّ أَعلى | `JIHAD_ASSERT(dt >= kDtMin && dt <= kDtMax)` | نِصف فَحص = نِصف حِمايَة (Ariane 501: حَدّ سُفليّ مَوجود، حَدّ عُلويّ مَفقود) |
| `std::clamp(mach, 0, kMax)` | `JIHAD_ASSERT(mach >= 0 && mach <= kMax)` + rejection | الـ clamp يُغَيِّر القيمَة صامِتاً — الفيزياء لا تَتَغَيَّر بِالـ clamp |
| `constexpr kMax = 9999;` بِلا comment | `constexpr kMax = 10.0; // fleet max Mach 7.8 + 25% margin` | الحَدّ بِلا تَبرير = الحَدّ التالي يُغَيِّره بِلا فَهم |
| توسيع `kMachMax` مِن 8 إلى 12 **بِدون** توسيع الجَداوِل | توسيع الحَدّ + توسيع `aero_coeffs.csv` في **نَفس الـ commit** | حَدّ بِلا data = Ariane 501 بِالضَبط: الكود يَقبَل قِيَم لا يَملِك لَها نَموذَج |

#### Pattern Reference (لِلتَقليد)

- **`valid_range.cpp`** (design_only): `@/home/yoga/FULL/m13/core_cpp/src/design/valid_range.cpp:12-23` — `FINENESS_MIN/MAX`، `NOSE_FRAC_MIN/MAX`، `TW_MIN/MAX` — كُلُّها مَع تَعليق يَشرَح السَبَب. **هذا النَمَط بِالضَبط يَنتَقِل مِن design_only إلى flight_essential**
- **`aerodynamics.cpp`** (flight_essential): `@/home/yoga/FULL/m13/core_cpp/src/dynamics/aerodynamics.cpp:21-22` — `MIN_AIRSPEED_FOR_AERO = 5.0`، `HIGH_ALPHA_THRESHOLD = 30°` — مَوجودَة لَكِنّ بِلا assertion عِندَ الدُخول
- **Anti-pattern reference**: Ariane 5 Flight 501 — `BH` (Horizontal Bias) تَجاوَزَ `int16` لِأنّ السُرعَة الأُفقيَّة لـ Ariane 5 كانَت 5× أَعلى مِن Ariane 4. لا assertion، لا حَدّ مُوَثَّق، لا حِمايَة. Citation: `@/home/yoga/FULL/m13/esa-x-1819eng.pdf` (Lions Report، صَفحَة 4-5)

#### Scope

تَنطَبِق على:
- `core_cpp/src/{nav,gnc,dynamics,estimator,sim,control,fdir}/` flight_essential + flight_optional (DAL ≥ B)
- `embedded/drivers/` — حُدود الحَسّاسات الفيزيائيَّة (مَدى القِياس datasheet)
- `embedded/runtime/` + `embedded/rt/` — حُدود الزَمَن وَالتَردُّد

لا تَنطَبِق على:
- DAL D modules (UI، theming) — لا كَمّيّات فيزيائيَّة
- `design_only` modules — **`valid_range.cpp` يُطَبِّقها بِالفِعل** (Pattern Reference)
- اختبارات وَ fixtures — القِيَم المُتَطَرِّفَة مَقصودَة لِلـ adversarial testing (Rule #12)

#### Enforcement

- ✅ **J-R31-Page12-physical-envelope مُغلَق 2026-05-24** (founding scope):
  - `docs/system/PHYSICAL_ENVELOPE.yaml` registry مَوجود مَع schema كامِل
  - 4 entries مُسَجَّلَة لِـ Page 1.2: `vehicle-frame-length`، `vehicle-frame-diameter`، `vehicle-frame-wall-thickness`، `vehicle-stage-axial-length`
  - `tools/check_physical_envelope.py` CI gate يَتَحَقَّق: (أ) schema completeness، (ب) bound monotonicity + finiteness، (ج) live bound parity (Vue clamp ↔ Pydantic Field ↔ registry)، (د) `enforced_in` file + pattern grep ضِمنَ ±5 lines، (ه) `consumer_in` file existence، (و) cross-doc integrity (`cpp_assertion: null` يَتَطَلَّب `tracker_id` في MOCK_DEBT)
  - 4/4 entries لَها `cpp_assertion` حَيّ (wall thickness في `StructuralModel`؛ length/diameter/stage-length في `physical_envelope.hpp` + `AerodynamicsModel` constructor/setter + pybind stage wire)
- ⏳ **J-R7.19.1 مُجَدوَل** (تَوسيع الـ sweep الكامِل، ~5h):
  - ✅ `JIHAD_ASSERT` macro في `core_cpp/include/jihad/common/assert.hpp` (Page 1.2 founding scope — J-R7.31.8)
  - sweep لِكُلّ DAL ≥ B physical inputs في `core_cpp/src/{nav,gnc,dynamics,estimator}/` + إضافَة JIHAD_ASSERT في كُلّ entry point
  - تَوسيع `tools/check_physical_envelope.py` لِيَفحَص كُلّ `constexpr.*k.*Min/Max` في الـ C++ + يَفرِض comment تَبرير + يَتَحَقَّق مِن وجود `JIHAD_ASSERT` خِلال 20 سَطر
  - إضافَة entries لِكُلّ الـ physical quantities المَذكورَة في الـ Reference Bounds table أَعلاه (dt/mach/alpha/altitude/q_dyn/mass/thrust/omega/fin_defl) — أي تَوسيع الـ scope مِن 4 entries إلى ~50+
  - inputs بِدون حُدود = entry جَديد في `MOCK_DEBT.yaml::physical_envelope_debt` مَع `remove_by_session` صَريح
- **الجَداوِل المَرجِعيَّة الحاليَّة**: `docs/system/PHYSICAL_ENVELOPE.yaml` (4 entries founding scope) — تُوَسَّع بِشَكل تَدريجيّ مَع كُلّ session تُضيف Rule #32 surface جَديد

#### F26 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F26 | Hidden envelope violation (قيمَة فيزيائيَّة تَتَجاوَز نِطاق النَموذَج الَّذي يُعالِجها — الرَقَم «صَحيح» عَدَدياً (لَيس NaN — Rule #12 لا تَكشِفه) وَ«بِوِحدَة صَحيحَة» (Rule #25 لا تَكشِفه) لَكِنَّه مُستَحيل فيزيائياً لِلمَنظومَة: Mach 15 يَدخُل جَدوَل يُغَطّي حَتّى Mach 8 → استِكمال خَطّيّ خارِج النِطاق → مُعامِلات إيرو خاطِئَة → أَوامِر تَحَكُّم خاطِئَة → فِقدان المَركَبَة. نَفس النَمَط الَّذي دَمَّرَ Ariane 5 Flight 501: `BH` كانَ رَقَماً صَحيحاً بِوِحدَة صَحيحَة لَكِنَّه تَجاوَزَ `int16` لِأنّ لا أَحَد وَثَّقَ أنّ السُرعَة الأُفقيَّة لـ Ariane 5 تُنتِج قِيَماً 5× أَعلى مِن Ariane 4) | Rule #32 `docs/system/PHYSICAL_ENVELOPE.yaml` (registry كَمّيَّة → min/max + citation) + `tools/check_physical_envelope.py` (CI gate: كُلّ constexpr bound لَه comment تَبرير + JIHAD_ASSERT خِلال 20 سَطر) + `MOCK_DEBT.yaml::physical_envelope_debt` (inputs بِلا bounds) + reference bounds table (dt/mach/alpha/altitude/q_dyn/mass/thrust/omega/fin_defl) + anti-pattern: `clamp` صامِت بَدَل rejection (Rule #13) + `JIHAD_ASSERT(x > 0)` بِدون حَدّ أَعلى (نِصف فَحص) |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-32` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
