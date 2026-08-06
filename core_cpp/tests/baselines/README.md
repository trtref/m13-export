# `core_cpp/tests/baselines/` — Industry-Benchmark Frozen Fixtures (Rule #19)

> هذا الـ folder هو الـ **frozen ground truth** لِكُلّ algorithm DAL ≥ B في
> `core_cpp/src/{nav,gnc,dynamics,math,control,calibration}/`. كُلّ CSV هُنا
> مَنسوخ مِن مَصدَر صِناعيّ مَنشور (paper / MIL spec / textbook / DOD reference
> / industry standard) وَلا يُحَرَّر بِدون session تَلمِس الـ paper الأَصليّ.

---

## Authority

Rule #19 (`AGENTS.md` §1) — Industry-Benchmark Anchoring. F15 fault class
(internal-only validation) يُغلَق بِأَنّ كُلّ flight algorithm يَكون مَربوطاً
بِـ ≥ 1 baseline citation peer-reviewed + frozen CSV + tolerance مُعلَنَة.

الـ registry: `docs/system/BASELINE_REGISTRY.yaml`.
الـ gate:    `tools/check_baseline_anchor.py --check`.

---

## بِنيَة الـ folder

```
core_cpp/tests/baselines/
├── README.md                                         ← هذا المَلَفّ
├── <algorithm_id>/
│   ├── <scenario_name>.csv                           ← frozen ground-truth
│   ├── <scenario_name>.meta.yaml                     ← citation + tolerance
│   └── README.md                                     ← (اختياريّ) شَرح الـ scenario
├── three_loop_autopilot/
│   ├── three_loop_mach3_alpha10.csv
│   └── three_loop_mach3_alpha10.meta.yaml
├── atmosphere/
│   ├── us_standard_1976_table_iii.csv
│   └── us_standard_1976_table_iii.meta.yaml
└── ... (one folder per flight DAL ≥ B algorithm)
```

---

## كَيف تُضيف baseline جَديد

1. اِفتَح source بَيبَر / textbook / spec
2. اِنسَخ الـ fixture (تَكون عادَةً جَدوَل أَو رَسم بَيانيّ يُمكِن تَحويله إلى CSV)
3. أَنشِئ folder `core_cpp/tests/baselines/<algorithm_id>/`
4. اِكتُب الـ CSV + الـ `.meta.yaml` (citation + locator + tolerance)
5. أَضِف entry في `docs/system/BASELINE_REGISTRY.yaml`
6. أَضِف test في `core_cpp/tests/test_<algorithm>.cpp` يَقرَأ الـ CSV وَيُؤَكِّد parity
7. شَغِّل `tools/check_baseline_anchor.py --check` لِلتَأكُّد من صِحَّة الـ wiring

---

## ما هو مَقبول كَ baseline source

✅ **مَقبول**:
- Peer-reviewed paper في journal مُحَكَّم (JGCD، JSR، AIAA proceedings)
- Military spec / DOD reference (MIL-STD، DOD directive)
- Textbook publsihed بِـ ISBN (Stevens & Lewis، Stengel، Zarchan، Klein، Bryson & Ho)
- Industry standard (RTCA DO-178C، RTCA DO-254، WMM، US Standard Atmosphere، ICAO Doc 7488)
- Open-source reference implementation بِـ test vectors مَنشورَة
  (PX4 ECL، Ardupilot NavEKF — تَستَحِق `open_source_reference` source_type)
- AGARD / AIAA validation cases (AGARD-AR-303 aerodynamic predictions)

❌ **غَير مَقبول** (لا يَدخُل الـ registry كَ `peer_reviewed_paper`):
- Wikipedia (يَتَغَيَّر، لَيس frozen)
- arXiv preprint الَّذي لَم يُنشَر في journal مُحَكَّم
  (مَثَلاً Sola 2017 — يَدخُل كَ `open_source_reference` فَقَط)
- Internal JIHAD test fixtures (دَوريَّة، تُؤَكِّد الـ algorithm بِنَفسه — F15 hazard)
- Blog posts، Stack Overflow، YouTube tutorials
- Mock / stub / random walk fixtures بِلا physical interpretation
- "Sanity check" runs بِلا citation

---

## بِنيَة الـ `.meta.yaml`

كُلّ scenario يَحوي ملَفّ `<scenario>.meta.yaml` مُتَّسِق:

```yaml
algorithm: core_cpp/src/design/acceptance_metrics.cpp::compute_jackson_published_benchmark
scenario: three_loop_mach3_alpha10
source:
  type: peer_reviewed_paper
  citation: |
    Jackson, P. B. (2010). Overview of Missile Flight Control Systems.
    Johns Hopkins APL Technical Digest, Vol. 29, No. 1.
  locator: "Eq. 19 (p. 16), Fig. 6 gains, Fig. 15 margins"
  url: https://secwww.jhuapl.edu/techdigest/Content/techdigest/pdf/V29-N01/29-01-Jackson.pdf
expected:
  airframe_az_gain: 0.2038
  airframe_zero_rad_s: 34.3
  airframe_pole_decay_rad_s: 0.56
  airframe_pole_imag_rad_s: 9.32
  airframe_q_gain: -131.0
  airframe_q_zero_rad_s: 1.0
  actuator_wn_rad_s: 150.0
  actuator_zeta: 0.7
  Kdc: 1.1
  Ka: 4.5
  Ki: 14.3
  Kr: -0.37
  time_constant_s: 0.18
  gain_margin_db: 12.3
  phase_margin_deg: 44.0
tolerance:
  time_constant_s:  { tol: "±0.05 s", justification: "paper says approximately 0.18 s" }
  gain_margin_db:   { tol: "±0.5 dB", justification: "read directly from Fig. 15" }
  phase_margin_deg: { tol: "±2 deg", justification: "read directly from Fig. 15" }
notes: |
  Only quantities printed in the paper are frozen. The qualitative response
  claims (a few percent overshoot and an initial negative transient) are tested
  as bounds, not converted into invented exact CSV values.
```

---

## CSV Format

Tabular أَو scalar-list حَسَب الـ scenario. أَمثِلَة:

```csv
# Tabular (US Standard 1976 atmosphere)
altitude_m,temperature_k,pressure_pa,density_kg_m3,speed_of_sound_m_s
0,       288.15,    101325.0, 1.22500, 340.294
1000,    281.65,     89876.3, 1.11167, 336.435
...
```

```csv
# Scalar list (Jackson published Eq. 19 / Fig. 6 fixture excerpt)
metric,            value,    units
Kdc,               1.10,     dimensionless
Ka,                4.50,     dimensionless
Ki,                14.30,    dimensionless
Kr,               -0.37,     dimensionless
time_constant_s,   0.18,     seconds
gain_margin_db,    12.3,     dB
phase_margin_deg,  44.0,     degrees
```

---

## الـ test pattern

```cpp
#include <gtest/gtest.h>
#include "scalar_baseline_csv.hpp"

TEST(JacksonPublishedBenchmark, MatchesFrozenEq19Fixture) {
    auto baseline = jihad::test::load_scalar_baseline(
        "three_loop_autopilot/three_loop_mach3_alpha10.csv");

    const auto Ka = jihad::test::require_baseline_metric(baseline, "Ka").value;
    EXPECT_DOUBLE_EQ(Ka, 4.5);
    // Populate the published model from every CSV field, then compare its
    // computed response/margins to the tolerances in the sibling meta.yaml.
}
```

الـhelper الفعلي هو `core_cpp/tests/scalar_baseline_csv.hpp`. يرفض header أو
صفاً أو رقماً غير صالح، ويرفض metric مكررة/ناقصة بصوت عالٍ.

---

## Initial population status (2026-05-21، J-R7.10.3 founding)

| algorithm | scenario | CSV مَوجود؟ | test يَقرَأ؟ |
|---|---|---|---|
| Jackson pitch-acceleration benchmark | three_loop_mach3_alpha10 | ✅ published Eq. 19 values | ✅ `JacksonPublishedBenchmark.MatchesFrozenEq19Fixture` |
| atmosphere | us_standard_1976_table_iii | ✅ skeleton | ❌ |
| wmm | noaa_2020_test_points | ✅ skeleton | ❌ |
| quaternion | quaternion_slerp_basis | ✅ skeleton | ❌ |
| gravity | wgs84_nima_tr8350_test_points | ✅ skeleton | ❌ |
| lqr_controller / DARE | lqr_double_integrator | ✅ textbook CARE values | ✅ `Dare.DoubleIntegratorConvergesToFrozenCareBaseline` |
| proportional_navigation | pn_engagement_2d | ✅ wired (test_engagement_2d) | ✅ |
| ekf15/ekf22/ukf15/ckf15 | mekf_theoretical (error-state/USQUE/cubature) | — (theoretical bound) | ✅ adversarial fixture |

الصفوف التي ما زالت موسومة `skeleton` تحتاج اختباراً يقرأ الـfixture؛ إغلاق
Jackson وLQR لا يحوّل بقية الصفوف إلى أدلة منفذة.

---

## مُلاحَظَة: لِماذا frozen؟

الـ CSVs هُنا **لا يُحَرَّرَها** أَيّ session ما لَم تَكُن الـ session تَلمِس
الـ paper الأَصليّ نَفسه (مَثَلاً تَرقيَة Jackson 2010 → Jackson 2025 لَو نُشِرَت).
هذا يَضمَن أَنّ regression test يَكشِف drift عَدَدِيّ بَين الـ algorithm وَالـ
canonical reference، لَيس drift بَين test runs مُتَتالِيَة.
