> Rule #19 — Industry-Benchmark Anchoring (DAL ≥ B Algorithms)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #19 — Industry-Benchmark Anchoring (DAL ≥ B Algorithms)

> أُسِّسَت **2026-05-21** بَعد قِراءَة Jackson (APL) كامِلاً + مُراجَعَة 4 سَنَوات مِن CTL/NAV releases. الـ rules السابِقَة كُلُّها تُقارِن الكود بِنَفسه:
>
> - #5 Vertical Slice — هَل الـ e2e journey يَعمَل؟
> - #6 Source-Set — هَل الكود في المَكان الصَحيح؟
> - #9 Cross-Store Wiring — هَل الـ stores تَتَكَلَّم بَعضها؟
> - #12 Adversarial — هَل الكود يَنجو مِن inputs سَيِّئَة؟
> - R2 Parity — هَل الـ 4 محاوِر (C++/Py/WASM/firmware) تُعطي نَفس النَتيجَة؟
>
> **كُلُّها internal validation**. الـ EKF يَتَأَكَّد أَنّه يُطابِق نَفسه عَبر اللُغات. الـ LQR يُقارَن بِالـ tests الَّتي كَتَبناها نَحن. **لا أَحَد يَسأَل: هَل النَتيجَة تُطابِق ما تَنشُره APL، Stevens، Stengel، AIAA؟»** Rule #19 تَفرُض هذه المُقارَنَة الخارِجيَّة.

#### القاعِدَة في سَطر واحِد

> **«كُلّ flight algorithm DAL ≥ B (controller، estimator، guidance، dynamics model) يَجِب أن يَكون مَربوطاً بِـ ≥ 1 published industry benchmark (peer-reviewed paper، military/DO spec، textbook plotted figure) كَ frozen regression fixture. الـ acceptance gate: simulator output يُطابِق الرَسم/الجَدوَل المَنشور ضِمنَ tolerance مُعلَنَة. الـ algorithm بِلا baseline anchor = release غَير مُكتَمِل.»**

#### مَصادِر مَقبولَة لِلـ benchmark

| المَصدَر | المِثال | الـ tolerance المُعتادَة |
|---|---|---|
| Peer-reviewed paper (JGCD، JSR، AIAA proceedings) | Jackson Page 20 (Mach 3 / α=10° three-loop response) | ±5% on Ka/Ki/Kr، ±10% on time-domain metrics |
| Military spec / DOD reference | MIL-STD-1797A flying qualities envelopes | hard pass/fail boundaries |
| Textbook plotted figure | Stevens & Lewis Figure 4.12 (EKF INS/GPS performance) | ±10% on convergence time + ±15% on RMS error |
| Industry standard | RTCA DO-178C، DO-254، DO-160 environmental | conformance tables |
| Open-source reference implementation | PX4 ECL، Ardupilot NavEKF | parity tests ULP ≤ 16 |
| AGARD/AIAA validation cases | AGARD-AR-303 aerodynamic predictions | ±5% on CN/CA/Cm coefficients |

**غَير مَقبول كَ baseline**:
- Internal JIHAD test fixtures (دَوريَّة، تُؤَكِّد الـ algorithm بِنَفسه)
- «Sanity check» runs بِلا citation
- Mock/stub data
- Random walk fixtures بِلا physical interpretation

#### بِنيَة الـ baseline fixture

```
core_cpp/tests/baselines/
├── lqr_controller/
│   ├── three_loop_mach3_alpha10.csv         # ← الـ frozen reference
│   ├── three_loop_mach3_alpha10.meta.yaml   # ← الـ citation + tolerance (source = Jackson APL)
│   └── test_baseline_jackson.cpp              # ← الـ regression runner
├── ekf15/
│   ├── stevens_lewis_fig4_12_ins_gps.csv
│   ├── stevens_lewis_fig4_12_ins_gps.meta.yaml
│   └── test_baseline_stevens.cpp
├── three_loop_autopilot/...
├── proportional_navigation/...
└── ekf22/...
```

كُلّ `.meta.yaml`:

```yaml
algorithm: core_cpp/src/design/acceptance_metrics.cpp::compute_jackson_published_benchmark
source:
  type: peer_reviewed_paper
  citation: "Jackson, P. B. (2010). Overview of Missile Flight Control Systems."
  locator: "Eq. 19 (p. 16), Fig. 6 gains, Fig. 15 margins"
  url: "https://secwww.jhuapl.edu/techdigest/Content/techdigest/pdf/V29-N01/29-01-Jackson.pdf"
scenario:
  vehicle: published_pitch_acceleration_example
  flight_condition:
    mach: 3.0
    alpha_deg: 10
  command: "unit step"
expected:
  Kdc: 1.1
  Ka: 4.5
  Ki: 14.3
  Kr: -0.37
  actuator_wn_rad_s: 150.0
  actuator_zeta: 0.7
  time_constant_s: 0.18
  gain_margin_db: 12.3
  phase_margin_deg: 44.0
tolerance:
  time_constant_s: ±0.05 s
  gain_margin_db: ±0.5 dB
  phase_margin_deg: ±2 deg
notes: |
  تُجمَّد فقط القيم المطبوعة صراحةً في Jackson 2010. وصف «تجاوز ببضع
  نسب مئوية» والاستجابة السالبة الابتدائية يُختبران كحدود نوعية؛ لا يُحوَّلان
  إلى أرقام مختلقة. هذا benchmark منفصل عن النموذج الاصطناعي الداخلي.
```

#### Anti-patterns (مَحظورَة)

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `lqr_controller.cpp` بِـ 0 entries في `BASELINE_REGISTRY.yaml` | ≥ 1 entry مَع citation + frozen CSV + tolerance | لا قِياس خارِجيّ = لا ضَمان |
| `test_lqr.cpp` يَستَخدِم «expected = run_lqr(...)» (الـ test يَكتُب expected في الـ teardown) | `test_baseline_jackson.cpp` يَقرَأ مِن CSV مُجَمَّد، لا يَكتُب فيه | self-referential test = لا shadow test |
| Citation = «Wikipedia» | peer-reviewed paper / spec / textbook | Wikipedia يَتَغَيَّر، لا يَصلُح كَ frozen baseline |
| `tolerance: ±50%` بِلا تَبرير | tolerance ضَيِّقَة + تَبرير صَريح لَو واسِعَة | tolerance كَبيرَة بِلا تَبرير = الـ test لا يَكشِف bugs |
| Header `// no baseline available` | إِمّا baseline مَوجود، أَو entry في `MOCK_DEBT.yaml::baseline_missing` مَع `remove_by_session` | الـ gap يَجِب أن يَكون مُسَجَّلاً |
| Baseline لِـ «happy path» فَقَط | Baseline يَغطّي ≥ 1 edge case (Mach تَحت/فَوق design، α عَند الحَدّ، disturbance injection) | الـ failure modes هي المُهِمَّة |

#### Pattern Reference (لِلتَقليد)

- **Stevens 11-deliverable tracker** (`PROGRESS.md`) — 10/11 algorithms مُغلَقَة بِـ G6 (word_length) فَقَط مُتَبَقٍّ. هذا الـ pattern يَتَوَسَّع لِيَشمَل الـ baseline citation
- **`core_cpp/tests/test_property_*.cpp`** — Rule #5 R5.10 property tests (56 invocations) — البِنيَة، تَتَوَسَّع لِـ baseline fixtures
- **`docs/system/SR_TRACEABILITY.yaml`** — يَربُط كُلّ SR بِـ paper. الـ baseline registry يَستَخدِم نَفس الـ schema

#### Scope

تَنطَبِق على:
- **Controllers** (`core_cpp/src/gnc/controllers/`): PID، 3-loop، LQR، H∞، INDI، NMPC، SMC
- **Estimators** (`core_cpp/src/nav/`): EKF15، EKF22، UKF15، CKF15، factor_graph
- **Guidance** (`core_cpp/src/gnc/guidance/`): PN، APN، OptimalPN، APN-with-bias
- **Dynamics models** (`core_cpp/src/dynamics/`): rocket_6dof، aero_coeffs، thrust_curve، actuator
- **Atmosphere** (`core_cpp/src/nav/atmosphere/`): ISA، WMM، gravity
- **Math foundations** (`core_cpp/src/math/`): quaternion، rotation، frame transforms — تُقارَن بِـ AIAA standard

لا تَنطَبِق على:
- DAL D modules (UI، theming، dashboard rendering)
- Design-only modules (`covariance_homing.cpp`، `eigenstructure_assignment.cpp` لِأَنَّها design-time، لا تَطير)
- Operations layer (RSO، NOTAM، range — Rule #4 layer 8)

#### Enforcement (مُجَدوَل J-R7.10.3)

- **`docs/system/BASELINE_REGISTRY.yaml`** — registry يَربُط كُلّ DAL ≥ B `.cpp` بِـ ≥ 1 baseline + citation + tolerance. لا entry = blocker
- **`tools/check_baseline_anchor.py`** — CI gate، لِكُلّ `.cpp` بِـ `CATEGORY: flight_essential` أَو `flight_optional`، يَفحَص:
  1. Entry في `BASELINE_REGISTRY.yaml`
  2. CSV file مَوجود في `core_cpp/tests/baselines/<algo>/`
  3. `.meta.yaml` يَحوي `source.citation` + `source.type ∈ {peer_reviewed_paper, mil_spec, textbook, dod_reference, industry_standard, open_source_reference}`
  4. Tolerance مُعلَنَة + ≤ تَبرير لَو > 20%
  5. Test file `test_baseline_<source>.cpp` يَقرَأ الـ CSV وَيُؤَكِّد parity
- **`core_cpp/tests/baselines/`** — frozen، لا يُحَرَّر بِدون session تَلمِس الـ paper الأَصليّ
- **PR template جَديد** — إضافَة block `## Baseline Anchor` يُسَمّي الـ citation + tolerance + الـ CSV path
- **MOCK_DEBT entry** — `baseline_missing` kind لِكُلّ algorithm DAL ≥ B بِلا baseline بَعد (legacy debt)

#### العَلاقَة بِـ Rule #17 و #18

| Rule | المُهِمَّة | المَرحَلَة |
|---|---|---|
| **#19** Industry-Benchmark Anchoring | هَل الرياضيَّات نَفسها صَحيحَة؟ | قَبل أَيّ design choice (foundation layer) |
| **#18** Physics-Architecture Coupling | هَل الـ user اختار controller مُناسِب لِلصاروخ؟ | قَبل الـ run (wizard time) |
| **#17** Acceptance-Metric Completeness | هَل الـ design المُختار يُؤَدّي جَيِّداً؟ | بَعد الـ run (Verify stage) |

الثَلاثَة مَعاً = «الكود صَحيح + الاختيار صَحيح + النَتيجَة صَحيحَة».

#### F15 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F15 | Internal-only validation (algorithm passes own tests + parity tests، لَكِنَّه يُنتِج رياضيَّات مُختَلِفَة عَن industry standard — لا أَحَد يَكتَشِف لِأَنّ كُلّ الـ tests ground-truth داخِليّ) | Rule #19 `BASELINE_REGISTRY.yaml` + `check_baseline_anchor.py` + `core_cpp/tests/baselines/<algo>/*.csv` frozen + `.meta.yaml` citation + PR template `## Baseline Anchor` block + `MOCK_DEBT.yaml::baseline_missing` kind |

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-19` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
