# NUMERICAL HYGIENE DISCIPLINE PLAN

> **هَدَف هذا المَلَفّ**: مُعالَجَة فِئَة كامِلَة مِن silent failures (الإلغاء الكارثيّ + انجِراف الرُباعيَّة + المَصفوفَة شَديدَة الحَساسيَّة) — كانَت خارِج رَقابَة الـ 74 rule الحاليَّة — مِن خِلال:
>
> 1. تَأسيس **Rule #75 — Numerical Hygiene Discipline** في `AGENTS.md`
> 2. تَنفيذ 3 طَبَقات حِمايَة فِعليَّة في `core_cpp/` (renormalization + condition monitoring + safe dot/cross)
> 3. CI gates (3 جَديدَة) تَمنَع regression
> 4. tests (≥ 5 لِكُلّ gate — Rule #59 + ≥ 4 invariant tests لِكُلّ helper)
> 5. تَكامُل مَع Rules #12/#20/#33/#58 القائِمَة بِدون تَكرار

**التاريخ**: 2026-06-04 (founding) — جَلسات تَنفيذ مُجَدوَلَة `J-R7.RULE75.1` .. `J-R7.RULE75.4`

**الـ founding source**: SG-11 — سُؤال المُستَخدِم 2026-06-04 ظَهراً بَعد إغلاق Rule #74. الـ 5-Whys analysis (Rule #15) كَشَفَ أنّ الـ blind-spot cascade يَمتَدّ مِن **storage/provenance/integrity/atomicity/concurrency/regime/identity/invariants** إلى **numerical fidelity** — تاسِع founding instance لِـ Rule #58 (rule-system self-audit) في 24 ساعَة.

---

## 1. السياق + الـ Codebase Audit

### 1.1 المُشكِلَة في سَطر واحِد

> الحاسوب يَفقُد دِقَّته بِبُطء عِندَ طَرح أَرقام مُتَقارِبَة أَو تَكرار عَمَلِيَّات على الرُباعيَّة أَو حَلّ مَصفوفَة شَديدَة الحَساسيَّة. الفَشَل **صامِت** + **غَير قابِل لِلتَكرار في الاختبار** + يَظهَر فَقَط بَعد دَقائِق مِن الطَيران الحَقيقيّ.

### 1.2 الـ 3 فَجَوات المُكتَشَفَة في الـ codebase (نَتائِج audit 2026-06-04)

| الفَجوَة | حالَة الكود اليَوم | الدَليل |
|---|---|---|
| **لا renormalization دَوريّ لِلرُباعيَّة في الـ EKF** | `ekf15.cpp` يَستَخدِم `quaternion_multiply` + `quaternion_exp` + `quaternion_to_rotation_matrix` لَكِنّ **0 hits** لِـ `normalize_quaternion`/`q.normalize()` بَين predict/update steps | `grep -n "normalize_quaternion\|normalize()" ekf15.cpp` → No matches في الـ 30 سَطر الأَوَّل (الـ EKF يَعتَمِد على خاصِّيَّة `quaternion_exp` يُنتِج unit quaternion، لَكِنّ ضَرب آلاف هذه الـ updates يُراكِم خَطَأ تَمييز عَدَديّ) |
| **لا runtime monitoring لِرَقَم الحالَة (condition number)** | Rule #12 يُغَطّي **input** للـ matrix (R-floor + LDLT-before-gate) لَكِنّ **لا monitoring لِلـ output** (هَل الـ matrix الفِعليَّة الَّتي تَدخُل الـ solver شَديدَة الحَساسيَّة؟) | `grep -r "cond\|condition_number\|ConditionNumber"` في `core_cpp/src/` → 0 hits بِالمَعنى الرياضيّ (الـ hits كُلُّها تَعني "حالَة" بِمَعنى flight phase) |
| **لا safe_dot / safe_cross helpers** | Hot paths تَستَخدِم Eigen `Vector3::dot()` + `Vector3::cross()` مُباشَرَةً — لا Kahan summation، لا parallel-vector rejection، لا small-denominator guard | `Glob core_cpp/include/jihad/math/*.hpp` → 15 helper لَكِنّ لا `safe_math.hpp` أَو `kahan.hpp` |

### 1.3 ما هو مَحروس بِالفِعل (لا نُكَرِّر)

| الحِمايَة القائِمَة | ما تَفعَل | الـ Rule |
|---|---|---|
| `tools/check_no_inverse_in_nav.py` | يَمنَع `.inverse()` في `core_cpp/src/{nav,gnc}/` — يَفرِض LDLT/LLT/QR | Rule #12 |
| R-floor على noise matrices | `sigma² = max(sigma², 1e-12)` يَمنَع singular R | Rule #12 |
| Joseph form لِكُلّ EKF update | `(I-KH)P(I-KH)^T + KRK^T` يَحفَظ symmetry + PSD | Rule #12 |
| LDLT-before-gate | فَحص `info() == Success` قَبل استِخدام النَتيجَة | Rule #12 |
| `-ffp-contract=off -fno-fast-math` | يَمنَع reorder الَّذي يَكسِر الـ parity | Rule #20 + R2 4-axis |
| `quaternion_exp` analytical formula | يُنتِج unit quaternion exactly (Markley 2003 Eq. 21a) | `quaternion.hpp` |

> **Rule #75 لا تُلغي هذه الحِمايات** — تُكَمِّلها. الـ R-floor يَمنَع singular **input**، Rule #75 يَفحَص **output** (هَل المَصفوفَة بَعد التَفكيك شَديدَة الحَساسيَّة؟). الـ `quaternion_exp` يُنتِج unit quaternion في كُلّ خُطوَة، Rule #75 يَفرِض إعادَة تَطبيع دَوريَّة لِأنّ ضَرب آلاف unit quaternions يُراكِم خَطَأ تَمييز عَدَديّ يَخرُجها عَن الوَحدَة بَعد دَقائِق.

---

## 2. Rule #75 — Numerical Hygiene Discipline (Founding Spec)

> هذا الـ section يُضاف إلى `AGENTS.md` بَعد Rule #74 (في الـ founding session J-R7.RULE75.1).

### 2.1 القاعِدَة في سَطر واحِد

> **«كُلّ كود DAL ≥ B يَتَعامَل مَع رُباعيَّات أَو مَصفوفات مُقَلَّبَة أَو dot/cross products يَجِب أن: (1) يُعيد تَطبيع كُلّ رُباعيَّة كُلّ N tick (N ≤ 100) مَع warn-once عِندَ انحِراف ≥ 10⁻⁶، (2) يُسَجِّل رَقَم الحالَة لِكُلّ مَصفوفَة تَدخُل solver عَبر Rule #33 structured_logger مَع رَفض loud عِندَ تَجاوُز 10¹², (3) يَستَخدِم `safe_dot()` / `safe_cross()` مِن `jihad::math::safe_math` بَدَل Eigen raw عِندَما يَكون الـ inputs قَد تَكون مُتَقارِبَة. الاستِثناءات تُسَجَّل في `MOCK_DEBT.yaml::numerical_hygiene_debt` مَع `remove_by_session`. الـ CI gate يَفرِض الـ 3 شُروط machine-checked.»**

### 2.2 الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك | البَند |
|---|---|---|
| EKF / UKF / CKF / IMM في `core_cpp/src/nav/` | يَستَدعي `normalize_quaternion_with_telemetry()` كُلّ N tick (default N=100 = 0.1s عَلى 1 kHz) + يَحفَظ `renormalization_count` كَ counter قابِل لِلـ MCAP logging. الانحِراف ≥ 10⁻⁶ يُصدِر warn-once + يَزيد `renorm_warn_count`؛ ≥ 10⁻³ يُصدِر error + يَرفُض الـ update الحاليّ (Rule #13) | new |
| Solver call (`solve(A, b)`، `ldlt`، `qr`) على hot path في `core_cpp/src/{nav,gnc}/` | يَستَدعي `compute_condition_number_estimate(A)` قَبل الـ solve + يُسَجِّل القيمَة في الـ structured_logger (Rule #33) مَع `event_type=CONDITION_NUMBER` كُلّ 100 ticks (rate-limited). القيمَة > 10¹² تُصدِر warn + تَزيد `condition_number_high_count`؛ القيمَة > 10¹⁴ تَرفُض الـ solve (الـ caller يُعالِجها كَ failure — Rule #13) | new |
| Hot path يَحسُب `dot` بَين مُتَّجِهَيْن قَد يَكونان مُتَقارِبَيْن (نَفس الـ direction) أَو `cross` بَين مُتَّجِهَيْن قَد يَكونان مُتَوازِيَيْن | يَستَخدِم `jihad::math::safe_math::safe_dot(a, b)` (Kahan summation + small-magnitude guard) أَو `safe_cross(a, b, parallel_tol=1e-8)` (يَرفُض لَو الـ cross < `parallel_tol * \|a\| * \|b\|`). الـ raw `a.dot(b)` / `a.cross(b)` مَسموح فَقَط في design-only paths أَو مَع entry في allow-list | new |
| ادّعاء «session complete» يَلمِس EKF/UKF/CKF/IMM أَو math solver في DAL ≥ B | الـ closure note يُؤَكِّد: «Rule #75: renormalization wired (every N=… ticks)، condition monitoring wired (logged via event_type=CONDITION_NUMBER)، dot/cross migrated to safe_math (أَو allow-list entry)» | Rule #11 cross-reference |

### 2.3 الـ 4 أَنماط مَحظورَة

```cpp
// ✗ النَمَط 1: EKF بِلا renormalization دَوريّ
void Ekf15::predict(...) {
 Vector4 q_new = quaternion_multiply(q_, quaternion_exp(omega * dt));
 q_ = q_new;
 // ← لا normalize، الانحِراف يَتَراكَم
}

// ✗ النَمَط 2: solve بِلا condition check
Matrix3 S = H * P * H.transpose() + R;
Vector3 innovation = z - H * x;
Vector3 K_y = S.ldlt().solve(innovation); // ← ldlt قَبل solve لَكِنّ لا condition log
 // الـ S قَد تَكون cond=1e15 وَ نَكتَشِف فَقَط لَمّا الـ output يَنفجِر

// ✗ النَمَط 3: cross product بِدون parallel check
Vector3 los = (target_pos - missile_pos);
Vector3 v = missile_vel;
Vector3 omega_los = los.cross(v) / los.squaredNorm(); // ← لَو los // v، omega_los garbage

// ✗ النَمَط 4: dot product بِلا small-magnitude guard
double cos_angle = a.dot(b) / (a.norm() * b.norm());
double angle = std::acos(cos_angle); // ← لَو cos_angle = 1.00000001 → acos(NaN)
```

### 2.4 الـ 4 أَنماط مَسموحَة

```cpp
// ✓ النَمَط 1: EKF مَع renormalization دَوريّ
void Ekf15::predict(...) {
 Vector4 q_new = quaternion_multiply(q_, quaternion_exp(omega * dt));
 q_ = q_new;
 ++predict_count_;
 if (predict_count_ % kRenormEveryNTicks == 0) {
 const double norm_before = q_.norm();
 q_ = normalize_quaternion_with_telemetry(q_, &renorm_metrics_);
 // telemetry: norm_before logged + warn-once إذا |norm_before - 1| > kRenormWarnTol
 }
}

// ✓ النَمَط 2: solve مَع condition monitoring (rate-limited via Rule #33)
Matrix3 S = H * P * H.transpose() + R;
auto ldlt = S.ldlt();
if (!ldlt.isPositive() || ldlt.info() != Eigen::Success) {
 logger.warn(EventType::INNOVATION_GATE_REJECT, ctx.sim_time_us, ctx.correlation_id,
 {{"reason", "S_not_psd"}});
 return false;
}
const double cond_est = math::compute_condition_number_estimate(S);
if (cond_est > kConditionWarnThreshold) {
 logger.warn(EventType::CONDITION_NUMBER_HIGH, ctx.sim_time_us, ctx.correlation_id,
 {{"matrix", "innovation_S"}, {"cond_estimate", cond_est}, {"threshold", kConditionWarnThreshold}});
 ++condition_high_count_;
 if (cond_est > kConditionRejectThreshold) return false; // Rule #13 fail-loud
}
Vector3 K_y = ldlt.solve(innovation);

// ✓ النَمَط 3: safe_cross مَع parallel check
const auto cross_result = math::safe_math::safe_cross(los, v, /*parallel_tol=*/1e-8);
if (!cross_result.ok) {
 // الـ vectors شِبه مُتَوازِيَة → الـ guidance لا يَستَطيع compute LOS rate
 return GuidanceCmd::zero();
}
Vector3 omega_los = cross_result.value / los.squaredNorm();

// ✓ النَمَط 4: safe_dot مَع clamp + acos guard
const double cos_angle = math::safe_math::safe_dot_normalized(a, b); // returns [-1, +1] clamped
const double angle = std::acos(cos_angle); // مَضمون لا NaN
```

### 2.5 Pattern References (لِلتَقليد)

| المُهِمَّة | الـ File الَّذي يُنشَأ في J-R7.RULE75.1-3 |
|---|---|
| Quaternion renormalize + telemetry | `core_cpp/include/jihad/math/quaternion_telemetry.hpp` + `core_cpp/src/math/quaternion_telemetry.cpp` |
| Condition number estimator | `core_cpp/include/jihad/math/conditioning.hpp` + `core_cpp/src/math/conditioning.cpp` |
| Safe dot/cross + Kahan | `core_cpp/include/jihad/math/safe_math.hpp` + `core_cpp/src/math/safe_math.cpp` |
| Wired EKF15 example | `core_cpp/src/nav/ekf15.cpp` (modified to call renormalize + condition monitor) |
| Adversarial test fixture | `core_cpp/tests/test_ekf15_numerical_hygiene.cpp` (10K tick stress) |

### 2.6 F75 Fault Class

| F# | الفِئَة | الحارِس |
|---|---|---|
| **F75** | Hidden numerical drift (3 sub-categories: (a) quaternion norm يَنحَرِف عَن الوَحدَة بَعد آلاف الـ updates → rotation matrix مُلتَويَة → coordinate transforms خاطِئَة → accelerometer reading يُتَرجَم في الاتِّجاه الخاطِئ → controller thrust خاطِئ → فِقدان مَركَبَة؛ (b) matrix يَدخُل solver بِـ condition number > 10¹² → الـ solver يُنتِج نَتائِج عَشوائيَّة لَكِنّ تَمُرّ كَ valid floats → الـ Kalman gain غَير مُتَّسِق → الـ EKF state يَنحَرِف صامِتاً؛ (c) dot product بَين مُتَّجِهَيْن مُتَقارِبَيْن → cos_angle = 1.0000001 → acos = NaN → الـ guidance command = NaN → الـ controller يَفقُد التَوجيه؛ كُلّ الـ unit tests تَنجَح لِأنّ الـ inputs نَموذَجيَّة، الفَشَل يَظهَر بَعد 30+ ثانيَة مِن الطَيران الفِعليّ، الـ post-mortem يَصِف الفَشَل كَ «numerical issue غامِض»؛ Rule #12 يَحرُس **input** (R-floor + LDLT) + **structural** (Joseph form)، لَكِنّ لا rule يَحرُس **temporal accumulation** (renorm دَوريّ) أَو **output validation** (cond monitoring) أَو **operator-level cancellation** (safe dot/cross)) | Rule #75 `tools/check_quaternion_renormalize.py` (يَفحَص EKF/UKF/CKF/IMM يَستَدعي `normalize_quaternion_with_telemetry` كُلّ N tick) + `tools/check_condition_number_monitoring.py` (يَفحَص solver calls تَستَدعي `compute_condition_number_estimate` + log عَبر Rule #33) + `tools/check_safe_dot_cross.py` (يَفحَص hot paths في `nav/`+`gnc/` تَستَخدِم `safe_dot`/`safe_cross` بَدَل Eigen raw، allow-list في `MOCK_DEBT.yaml::numerical_hygiene_debt`) + `core_cpp/include/jihad/math/{quaternion_telemetry,conditioning,safe_math}.hpp` (3 shared helpers — Rule #23) + adversarial fixture `test_ekf15_numerical_hygiene.cpp` (10K tick stress + parallel-vector edge case + ill-conditioned matrix injection) + essential test #12 شَرطيّ في session closure note (Rule #29 يَتَوَسَّع) + cross-reference Rules #12 (يُكَمِّل لا يُكَرِّر)/#13 (fail-loud على cond > 10¹⁴)/#20 (renorm deterministic — نَفس seed يُنتِج نَفس counter)/#33 (الـ cond logged عَبر structured_logger)/#58 (تاسِع founding instance لِـ self-audit) |

### 2.7 السُؤال 67 في الـ Checklist

**Numerical hygiene discipline (Rule #75)** — هَل كُلّ EKF/UKF/CKF/IMM في `core_cpp/src/nav/` يَستَدعي `normalize_quaternion_with_telemetry()` كُلّ N tick (N ≤ 100)؟ هَل الـ renormalization metrics (`renormalization_count`، `max_drift_seen`، `warn_count`) قابِلَة لِلـ MCAP logging؟ هَل كُلّ solver call (`ldlt`، `llt`، `qr`، `householderQr`) في hot path في DAL ≥ B يُسَجِّل condition number عَبر Rule #33 (`event_type=CONDITION_NUMBER`)؟ هَل أَيّ matrix بِـ cond > 10¹² تُصدِر warn، وَ > 10¹⁴ تُرفَض (Rule #13)؟ هَل أَيّ `Vector3::dot()` أَو `Vector3::cross()` في `core_cpp/src/{nav,gnc}/` بَدَل `jihad::math::safe_math::safe_dot/cross` (بِدون allow-list)؟ هَل `tools/check_quaternion_renormalize.py` + `tools/check_condition_number_monitoring.py` + `tools/check_safe_dot_cross.py` يَجتازون في الـ CI؟ هَل أَيّ legacy استِخدام في `MOCK_DEBT.yaml::numerical_hygiene_debt` تَجاوَزَ `remove_by_session`؟ السُؤال الحاسِم: «لَو شَغَّلتُ الـ EKF لِـ 5 دَقائِق مُتَواصِلَة، هَل أَستَطيع أَن أُؤَكِّد أَنّ \|q\| - 1 < 10⁻⁶ وَ أَنّ كُلّ solver call كانَ cond < 10¹²؟ لَو لا — Rule #75 violation.»

---

## 3. Sessions Plan (J-R7.RULE75.1 .. J-R7.RULE75.4)

### Session 1: J-R7.RULE75.1 — Founding + Quaternion Renormalization Gate

**الـ scope** (~6h):

**(أ) AGENTS.md updates** (~30 min):
- إضافَة Rule #75 (Section 2 أَعلاه) بَعد Rule #74
- إضافَة F75 إلى جَدوَل الـ Hidden Fault Classes
- إضافَة السُؤال 67 إلى الـ checklist في نِهايَة §1
- تَحديث Rule #58 entry في `docs/system/RULE_SYSTEM_AUDIT.yaml` لِيُسَجِّل SG-11 كَ founding instance ثالِث/رابِع لِـ Rule #58 في 24 ساعَة

**(ب) Quaternion telemetry helper** (~2h):
- إنشاء `core_cpp/include/jihad/math/quaternion_telemetry.hpp`:
 ```cpp
 namespace jihad::math {
 
 struct QuaternionRenormMetrics {
 std::uint64_t renormalization_count = 0;
 std::uint64_t warn_count = 0; // |‖q‖ - 1| > kRenormWarnTol
 std::uint64_t error_count = 0; // |‖q‖ - 1| > kRenormErrorTol
 double max_drift_seen = 0.0; // largest |‖q‖ - 1| ever observed
 };
 
 // Tolerances (Rule #25 named constants — see APPROXIMATION_REGISTRY entry)
 constexpr Scalar kRenormWarnTol = 1.0e-6; // > this = warn
 constexpr Scalar kRenormErrorTol = 1.0e-3; // > this = error (Rule #13 reject)
 
 // Renormalize q to unit length. Updates metrics. Throws if drift > kRenormErrorTol
 // (الـ caller يَلتَقِط الـ exception عَلى host build، الـ ARM build يَستَخدِم JIHAD_ASSERT_FAIL).
 Vector4 normalize_quaternion_with_telemetry(
 const Vector4& q,
 QuaternionRenormMetrics* metrics_out);
 
 } // namespace jihad::math
 ```
- إنشاء `core_cpp/src/math/quaternion_telemetry.cpp` بِالـ implementation
- 4 unit tests في `core_cpp/tests/test_quaternion_telemetry.cpp` (renorm-zero-drift + renorm-warn + renorm-error + metrics-accumulation)

**(ج) Wire EKF15 + EKF22 + UKF15 + CKF15** (~2.5h):
- لِكُلّ filter:
 - إضافَة `QuaternionRenormMetrics renorm_metrics_;` كَ instance member
 - إضافَة `kRenormEveryNTicks = 100` constant (configurable عَبر ctor)
 - في نِهايَة كُلّ `predict()`: `++predict_count_; if (predict_count_ % kRenormEveryNTicks == 0) q_ = normalize_quaternion_with_telemetry(q_, &renorm_metrics_);`
 - exposure: `const QuaternionRenormMetrics& renorm_metrics() const noexcept` getter
- modify `closed_loop_runner.cpp` لِكَتب `renorm_metrics()` إلى MCAP كُلّ second

**(د) Adversarial test** (~1h):
- `core_cpp/tests/test_ekf15_numerical_hygiene.cpp`:
 - **test #1** stress-10K-ticks: شَغِّل EKF15 لِـ 10,000 tick مَع random IMU input، assert `metrics.max_drift_seen < kRenormWarnTol` (renorm كَفى)
 - **test #2** rotation-matrix-orthogonality: بَعد 10K tick، حَوِّل q إلى R، assert `(R * R.transpose() - Identity3).norm() < 1e-10`
 - **test #3** warn-trigger: inject drift artificiel (multiply q بِـ 1.0001) → assert `metrics.warn_count == 1`
 - **test #4** error-trigger: inject drift 1.01 → assert exception thrown + state rolled back

**(ه) MOCK_DEBT entry** (~30 min):
- لَو أَيّ filter لا يَستَطيع wiring فَوراً (مَثَلاً IMM يَحتاج refactor أَكبَر)، entry في `MOCK_DEBT.yaml::numerical_hygiene_debt` مَع `remove_by_session: J-R7.RULE75.4`

**الـ acceptance criteria لِـ Session 1**:
- ✅ Rule #75 في `AGENTS.md` + F75 في الـ fault table + السُؤال 67 في الـ checklist
- ✅ `quaternion_telemetry.{hpp,cpp}` + 4 unit tests passing
- ✅ EKF15 + EKF22 + UKF15 + CKF15 يَستَدعون renorm كُلّ 100 tick (وَ 4 unit tests passing على كُلّ منها)
- ✅ Adversarial test 10K tick يَجتاز `metrics.max_drift_seen < 1e-6` على الـ 4 filters
- ✅ MOCK_DEBT updated إن لَزِم
- ✅ Closure note يَقول صَراحَةً: «Rule #75 founded + quaternion renormalization wired في 4 filters + stress 10K tick أَكَّدَ drift < 1e-6»

---

### Session 2: J-R7.RULE75.2 — Condition Number Monitoring Runtime

**الـ scope** (~5h):

**(أ) Condition number helper** (~2h):
- إنشاء `core_cpp/include/jihad/math/conditioning.hpp`:
 ```cpp
 namespace jihad::math {
 
 // Tolerances (Rule #25 named constants)
 constexpr Scalar kConditionWarnThreshold = 1.0e12; // > this = warn
 constexpr Scalar kConditionRejectThreshold = 1.0e14; // > this = reject (Rule #13)
 
 // Estimate κ(A) = σ_max / σ_min via Eigen's JacobiSVD.
 // For symmetric PSD matrices (covariance, innovation S), uses faster SelfAdjointEigenSolver.
 // Returns +∞ if matrix is singular (det = 0).
 // CATEGORY: flight_essential — called per-tick in EKF update path.
 // WCET: < 50 μs on 6x6 matrix (Cortex-M7 @ 400 MHz).
 [[nodiscard]] Scalar compute_condition_number_estimate(
 const Eigen::Ref<const MatrixXd>& A);
 
 // Convenience overload for symmetric PSD (skips SVD, uses eigenvalues).
 [[nodiscard]] Scalar compute_condition_number_spd(
 const Eigen::Ref<const MatrixXd>& A);
 
 } // namespace jihad::math
 ```
- 5 unit tests (identity → 1.0، diagonal → max/min ratio، singular → +∞، ill-conditioned 1e10 → ~1e10، rejection on NaN)

**(ب) Structured logging hook** (~1.5h):
- إضافَة `EventType::CONDITION_NUMBER` إلى `shared/observability/log_schema.py` + mirror في C++ + entry في `docs/system/LOG_EVENT_TAXONOMY.md`
- إضافَة budget entry في `docs/system/LOG_VOLUME_BUDGET.yaml::nav.ekf15`: `CONDITION_NUMBER: 10/sec` (rate-limited)

**(ج) Wire EKF15 + EKF22 + UKF15 + CKF15** (~1h):
- لِكُلّ solver call في الـ update path:
 ```cpp
 const Scalar cond_est = math::compute_condition_number_spd(S);
 // Rate-limited: log only every 10th call (Rule #26 + Rule #33)
 if (++cond_log_counter_ % 10 == 0) {
 logger.info(EventType::CONDITION_NUMBER, ctx.sim_time_us, ctx.correlation_id,
 {{"matrix", "innovation_S"}, {"cond_estimate", cond_est}});
 }
 if (cond_est > kConditionWarnThreshold) {
 ++condition_high_count_;
 logger.warn(EventType::CONDITION_NUMBER, ctx.sim_time_us, ctx.correlation_id,
 {{"matrix", "innovation_S"}, {"cond_estimate", cond_est},
 {"threshold", kConditionWarnThreshold}});
 if (cond_est > kConditionRejectThreshold) {
 ++condition_reject_count_;
 return false; // Rule #13 fail-loud reject
 }
 }
 ```

**(د) Adversarial test** (~30 min):
- `core_cpp/tests/test_ekf15_condition_monitor.cpp`:
 - **test #1** healthy-matrix-no-warn: شَغِّل EKF15 على nominal trajectory، assert `condition_high_count == 0`
 - **test #2** ill-conditioned-injection: حَقن R بِـ near-singular config → assert `warn` log emitted + `condition_high_count > 0`
 - **test #3** ultra-ill-conditioned: cond > 1e14 → assert update rejected + `condition_reject_count > 0`

**الـ acceptance criteria لِـ Session 2**:
- ✅ `conditioning.{hpp,cpp}` + 5 unit tests passing
- ✅ EventType + budget entries
- ✅ EKF15 + EKF22 + UKF15 + CKF15 يُسَجِّلون cond + warn + reject
- ✅ 3 adversarial tests passing
- ✅ Closure note: «Rule #75 condition monitoring wired + 3 thresholds مَنشورَة + rate-limited logging يَحتَرِم Rule #33 budget»

---

### Session 3: J-R7.RULE75.3 — Safe Dot / Cross Product + Kahan Summation

**الـ scope** (~6h):

**(أ) Safe math library** (~3h):
- إنشاء `core_cpp/include/jihad/math/safe_math.hpp`:
 ```cpp
 namespace jihad::math::safe_math {
 
 // Tolerances (Rule #25)
 constexpr Scalar kSmallMagnitudeFloor = 1.0e-12;
 constexpr Scalar kDefaultParallelTol = 1.0e-8;
 
 // Result wrapper (Rule #28 [[nodiscard]] + Rule #13 explicit failure)
 template <typename T>
 struct SafeResult {
 T value;
 bool ok;
 const char* reject_reason; // null if ok
 };
 
 // Kahan-summation dot product. Detects cancellation when |a·b| << |a|*|b|.
 [[nodiscard]] SafeResult<Scalar> safe_dot(
 const Vector3& a, const Vector3& b,
 Scalar floor = kSmallMagnitudeFloor);
 
 // Normalized dot product clamped to [-1, +1] (safe for acos).
 [[nodiscard]] Scalar safe_dot_normalized(
 const Vector3& a, const Vector3& b);
 
 // Cross product that rejects when vectors are near-parallel.
 // Rejection criterion: ‖a × b‖ < parallel_tol * ‖a‖ * ‖b‖
 [[nodiscard]] SafeResult<Vector3> safe_cross(
 const Vector3& a, const Vector3& b,
 Scalar parallel_tol = kDefaultParallelTol);
 
 // Length-safe normalization (returns zero vector + ok=false if ‖v‖ < floor).
 [[nodiscard]] SafeResult<Vector3> safe_normalize(
 const Vector3& v,
 Scalar floor = kSmallMagnitudeFloor);
 
 } // namespace jihad::math::safe_math
 ```
- 6 unit tests:
 - safe_dot orthogonal-vectors → 0
 - safe_dot parallel-vectors → ‖a‖*‖b‖
 - safe_dot small-magnitude rejection (a = 1e-20 vector)
 - safe_dot_normalized clamps to [-1, +1] (no NaN from acos)
 - safe_cross parallel rejection (a ‖ b → ok=false)
 - safe_cross orthogonal-vectors → ‖a‖*‖b‖

**(ب) Hot path migration sweep** (~2h):
- `grep -n "\.dot(\|\.cross(" core_cpp/src/{nav,gnc,dynamics}/*.cpp`
- لِكُلّ hit في hot path:
 - تَحديد: هَل الـ inputs قَد تَكون مُتَقارِبَة/مُتَوازِيَة؟
 - إذا نَعَم → migrate إلى `safe_dot`/`safe_cross` + handle `!ok` branch
 - إذا لا (مَثَلاً: orthogonal-by-design body frame axes) → comment صَريح `// SAFE-RAW: vectors are orthogonal by construction (body frame axes)` + entry في allow-list
- Migration priority list (الـ guidance + nav هي الأَخطَر):
 1. `core_cpp/src/gnc/guidance.cpp::compute_los_rate` — هذا exactly الـ founding case (cross بَين LOS + velocity شِبه مُتَوازي عِندَ تَقارُب)
 2. `core_cpp/src/gnc/proportional_navigation.cpp::compute_command`
 3. `core_cpp/src/nav/alignment.cpp::ground_alignment_solver`
 4. `core_cpp/src/dynamics/aerodynamics.cpp::wind_to_body_transform`

**(ج) Adversarial tests** (~1h):
- `core_cpp/tests/test_safe_math_adversarial.cpp`:
 - PN guidance مَع target on trajectory parallel to missile velocity → assert `safe_cross.ok == false` + graceful zero command
 - los rate مَع target مُتَقَدِّم لِنَفس الـ direction → assert no NaN في الـ output

**الـ acceptance criteria لِـ Session 3**:
- ✅ `safe_math.{hpp,cpp}` + 6 unit tests
- ✅ 4 hot path files migrated (أَو entries في allow-list مَع justification)
- ✅ Adversarial tests passing
- ✅ Closure note: «Rule #75 safe_math wired في 4 hot path files + N raw uses في allow-list + 0 NaN propagation في adversarial scenarios»

---

### Session 4: J-R7.RULE75.4 — CI Gates + Tests + Wider Sweep

**الـ scope** (~4h):

**(أ) CI Gate #1: `tools/check_quaternion_renormalize.py`** (~1h):
- يَفحَص كُلّ `core_cpp/src/nav/{ekf*,ukf*,ckf*,imm}.cpp` لَه:
 - `normalize_quaternion_with_telemetry` call في `predict()` أَو `update()` body
 - `QuaternionRenormMetrics` member في الـ class
 - `kRenormEveryNTicks` (أَو equivalent constant) ≤ 100
- exit 0 = pass، exit 1 = blocker، exit 2 = malformed source
- 5 unit tests في `tools/tests/test_check_quaternion_renormalize.py` (Rule #59):
 - missing-call rejected
 - present-call accepted
 - N > 100 rejected
 - missing-member rejected
 - allow-list honored

**(ب) CI Gate #2: `tools/check_condition_number_monitoring.py`** (~1h):
- يَفحَص كُلّ `core_cpp/src/{nav,gnc}/*.cpp` يَستَخدِم `ldlt()`/`llt()`/`qr()` solve في hot path:
 - `compute_condition_number_estimate` أَو `_spd` call قَبل الـ solve
 - log عَبر Rule #33 `logger.warn(EventType::CONDITION_NUMBER, ...)` إذا `cond > kConditionWarnThreshold`
 - reject branch إذا `cond > kConditionRejectThreshold`
- 5 unit tests (missing-check + present-check + threshold-mismatch + log-missing + reject-missing)

**(ج) CI Gate #3: `tools/check_safe_dot_cross.py`** (~1h):
- يَفحَص `core_cpp/src/{nav,gnc}/*.cpp` لِـ `\.dot\(|\.cross\(` على Eigen Vector3
- لِكُلّ hit: تَحَقَّق مِن وجود `// SAFE-RAW:` comment على نَفس الـ line أَو الَّتي قَبلها، أَو entry في `MOCK_DEBT.yaml::numerical_hygiene_debt::safe_math_migration_pending`
- allow-list في `docs/system/SAFE_MATH_RAW_ALLOW_LIST.yaml` لِلـ orthogonal-by-construction patterns
- 5 unit tests (raw-rejected + safe-call-accepted + safe-raw-comment-accepted + allow-list-entry-accepted + MOCK_DEBT-entry-accepted)

**(د) Wire CI gates** (~30 min):
- إضافَة الـ 3 gates إلى `.github/workflows/test.yml` كَ `--report` advisory في J-R7.RULE75.4
- تَحَوُّل إلى `--check` blocking في J-R7.RULE75.5 (مُجَدوَلَة بَعد wider sweep)
- إضافَة الـ 3 إلى `tools/ci_summary.py` لِيَظهَروا في الـ markdown report

**(ه) Wider sweep + MOCK_DEBT population** (~30 min):
- شَغِّل الـ 3 gates في `--report` mode
- لِكُلّ violation: إِمّا (1) إصلاحها فَوراً، (2) إضافَة allow-list entry مَع `justification`، أَو (3) MOCK_DEBT entry مَع `remove_by_session`
- توثيق الـ counts النِهائيَّة في الـ closure note

**(و) Rule #29 essential test #12 شَرطيّ** (~30 min):
- تَحديث `docs/templates/session_closure.md`:
 - إضافَة checkbox `#12 Numerical hygiene (شَرطيّ — يَنطَبِق فَقَط على sessions تَلمِس EKF/UKF/CKF/IMM أَو math solvers في DAL ≥ B)`
- تَحديث `tools/check_session_test_coverage.py` لِيَفرِض الـ test الجَديد

**الـ acceptance criteria لِـ Session 4**:
- ✅ 3 CI gates مَكتوبَة + 15 unit tests (5 لِكُلّ gate — Rule #59) passing
- ✅ الـ 3 gates wired في `.github/workflows/test.yml` (advisory أَوَّلاً)
- ✅ `SAFE_MATH_RAW_ALLOW_LIST.yaml` populated
- ✅ `MOCK_DEBT::numerical_hygiene_debt` كامِل مَع `remove_by_session` لِكُلّ entry
- ✅ `RULE_ADVISORY_DEADLINES.yaml` entry لِلـ 3 gates مَع `flip_to_blocking_by: today+30d` (Rule #60)
- ✅ Rule #29 essential test #12 شَرطيّ في الـ template
- ✅ Closure note: «Rule #75 enforcement complete — 3 gates + 15 unit tests + N violations classified»

---

## 4. Tests Summary (Rule #59 + Rule #29)

| Test File | Scope | Count |
|---|---|---|
| `core_cpp/tests/test_quaternion_telemetry.cpp` | renorm helper unit tests | 4 |
| `core_cpp/tests/test_conditioning.cpp` | condition number helper | 5 |
| `core_cpp/tests/test_safe_math.cpp` | safe_dot/cross/normalize | 6 |
| `core_cpp/tests/test_ekf15_numerical_hygiene.cpp` | EKF15 stress + adversarial | 4 |
| `core_cpp/tests/test_ekf15_condition_monitor.cpp` | EKF15 cond monitoring | 3 |
| `core_cpp/tests/test_safe_math_adversarial.cpp` | guidance + nav parallel-vec | 2 |
| `tools/tests/test_check_quaternion_renormalize.py` | CI gate #1 unit tests | 5 |
| `tools/tests/test_check_condition_number_monitoring.py` | CI gate #2 unit tests | 5 |
| `tools/tests/test_check_safe_dot_cross.py` | CI gate #3 unit tests | 5 |
| **TOTAL** | — | **39** |

---

## 5. MOCK_DEBT Entries (Founding Set)

```yaml
# docs/system/MOCK_DEBT.yaml — entries to be added in J-R7.RULE75.1-4

- id: numerical-hygiene-quaternion-renorm-imm
 kind: numerical_hygiene_debt
 file: core_cpp/src/nav/imm.cpp
 reason: |
 IMM uses multiple internal quaternions (one per mode). Wiring telemetry
 to all of them requires class restructure. Deferred to dedicated session.
 remove_by_session: J-R7.RULE75.5
 dal: B

- id: numerical-hygiene-safe-math-design-paths
 kind: numerical_hygiene_debt
 files:
 - core_cpp/src/design/control_authority.cpp
 - core_cpp/src/design/static_margin.cpp
 reason: |
 Design-only paths use raw .dot()/.cross() on construction-orthogonal vectors.
 Will be migrated for consistency but is not safety-critical (CATEGORY: design_only).
 remove_by_session: J-R7.RULE75.6
 dal: D

# Pattern for any additional violations discovered during wider sweep:
- id: numerical-hygiene-<area>-<symbol>
 kind: numerical_hygiene_debt
 file: <path>
 reason: <why not migrated in J-R7.RULE75.3>
 remove_by_session: J-R7.RULE75.<N>
 dal: <A|B|C|D>
```

---

## 6. Anti-patterns الَّتي يَكشِفها Rule #75 (Quick Reference)

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| EKF يَستَدعي `quaternion_multiply` آلاف المَرّات بِدون renorm | كُلّ N tick (≤100): `q = normalize_quaternion_with_telemetry(q, &metrics_)` | الانحِراف يَتَراكَم → rotation matrix مُلتَويَة → coordinate transforms خاطِئَة |
| `S.ldlt().solve(y)` بِدون condition log | + `compute_condition_number_spd(S)` + log عَبر Rule #33 + reject إذا > 1e14 | matrix بِـ cond=1e15 تُنتِج garbage تَمُرّ كَ valid floats |
| `los.cross(v) / los.squaredNorm()` بِدون parallel check | `safe_cross(los, v, parallel_tol)` + handle `!ok` | لَو los ‖ v → cross ≈ 0 → division → NaN/Inf → guidance يَفشَل |
| `std::acos(a.dot(b) / (a.norm() * b.norm()))` | `std::acos(safe_dot_normalized(a, b))` | بِدون clamp، الـ dot قَد يَصير 1.0000001 → acos = NaN |
| EKF بِلا `renormalization_count` exposed | + getter `renorm_metrics()` + MCAP logging | بِدون telemetry، الـ post-flight analysis لا يَستَطيع كَشف drift |
| Solver call في hot path بِلا rate-limited logging | log كُلّ 10 calls فَقَط (احتِرام Rule #33 budget) | 1000 Hz × 100 byte/log = 100 KB/s — يَكسِر Rule #26 WCET |
| Raw `.dot()` على Eigen Vector3 بِدون `// SAFE-RAW:` comment | إِمّا migrate أَو comment صَريح + allow-list entry | بِدون توثيق، الـ subagent القادِم لا يَعرِف هَل الـ inputs قَد تَكون مُتَقارِبَة |

---

## 7. التَكامُل مَع الـ Rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #75 |
|---|---|
| **#12** Adversarial Hardening | #12 يَحرُس **input** (R-floor) + **structural** (Joseph form + LDLT). #75 يَحرُس **temporal accumulation** (renorm) + **output validation** (cond monitoring) + **operator-level** (safe dot/cross). الزَوج يَحرُس numerical fidelity end-to-end |
| **#13** Fail-Loud | #75 يَستَخدِم Rule #13 pattern: warn-on-soft-threshold (cond > 1e12) + raise-on-hard-threshold (cond > 1e14). لا silent fallback |
| **#20** Determinism | الـ renormalization deterministic — نَفس seed + نَفس inputs → نَفس `renormalization_count` + نَفس `max_drift_seen` bit-identical |
| **#23** Reusability | الـ 3 helpers (`quaternion_telemetry`، `conditioning`، `safe_math`) shared بَين 4 filters + 4 guidance laws — لا copy-paste |
| **#25** Self-Documenting | كُلّ threshold constant مُسَمّى مَع citation (`kConditionWarnThreshold = 1e12; // Golub-Van Loan §3.5.4 — double precision practical limit before ill-conditioning dominates`) |
| **#26** Real-Time Bounded | `compute_condition_number_estimate` على 6x6 matrix WCET < 50 μs على Cortex-M7. Rate-limited logging يَحتَرِم `LOG_VOLUME_BUDGET` |
| **#29** Test Priority | يُضيف essential test #12 شَرطيّ (لَو الـ session تَلمِس EKF/UKF/CKF/IMM أَو math solver، numerical hygiene test مَطلوب) |
| **#33** Observability | الـ condition number monitoring يَستَخدِم `EventType::CONDITION_NUMBER` structured event + correlation_id + sim_time_us — لا free-text `printf` |
| **#34** Approximation Fidelity | الـ thresholds (`kRenormWarnTol`، `kConditionWarnThreshold`) تُسَجَّل في `APPROXIMATION_REGISTRY.yaml` كَ `numerical_hygiene_tolerances` مَع citation |
| **#42** Forbidden Stdlib | لا `errno` فَحص، لا `printf` — كُلّ الـ failure paths عَبر exception (host) / JIHAD_ASSERT (ARM) / structured_logger |
| **#58** Rule-System Self-Audit | **Rule #75 هو تاسِع founding instance لِـ Rule #58 في 24 ساعَة** — يُكَمِّل الـ blind-spot cascade: storage (66) → provenance (67) → integrity (68) → atomicity (70) → concurrency (71) → regime (72) → identity (73) → invariants (74) → **numerical fidelity (75)** |
| **#59** Test-the-Tester | كُلّ مِن الـ 3 CI gates لَه 5 unit tests (15 إجمالاً) — يَتبَع founding pattern |
| **#60** Advisory Sunset | الـ 3 gates تَبدَأ advisory في J-R7.RULE75.4 + entry في `RULE_ADVISORY_DEADLINES.yaml` مَع `flip_to_blocking_by: today+30d` |
| **#66/67/68** Durable / Provenance / Integrity | متَناظِر — كُلّ rule تُغلِق فِئَة كانَت خارِج النِظام. Rule #75 يُكَمِّل الـ pattern مِن **temporal/storage** إلى **numerical/temporal** |

---

## 8. Closure Checklist (لِلتَأَكُّد مِن اكتِمال الخِطَّة)

قَبل ادّعاء «Rule #75 enforcement complete» يَجِب أن يَكون كُلّ هذا green:

- [ ] **Session 1 (J-R7.RULE75.1)**:
 - [ ] Rule #75 مُضافَة إلى `AGENTS.md` بَعد Rule #74
 - [ ] F75 في الـ Hidden Fault Classes table
 - [ ] السُؤال 67 في الـ checklist
 - [ ] `quaternion_telemetry.{hpp,cpp}` + 4 tests passing
 - [ ] EKF15 + EKF22 + UKF15 + CKF15 modified — كُلّ منهم يَستَدعي renorm كُلّ 100 tick
 - [ ] Adversarial stress test 10K tick passing على 4 filters
 - [ ] `RULE_SYSTEM_AUDIT.yaml` entry جَديد يُسَجِّل SG-11

- [ ] **Session 2 (J-R7.RULE75.2)**:
 - [ ] `conditioning.{hpp,cpp}` + 5 tests passing
 - [ ] `EventType::CONDITION_NUMBER` في `log_schema.py` + C++ mirror + `LOG_EVENT_TAXONOMY.md`
 - [ ] Budget entry في `LOG_VOLUME_BUDGET.yaml`
 - [ ] 4 filters يُسَجِّلون cond + warn + reject
 - [ ] 3 adversarial tests passing

- [ ] **Session 3 (J-R7.RULE75.3)**:
 - [ ] `safe_math.{hpp,cpp}` + 6 tests passing
 - [ ] 4 hot path files migrated أَو في allow-list
 - [ ] `SAFE_MATH_RAW_ALLOW_LIST.yaml` populated
 - [ ] 2 adversarial tests passing

- [ ] **Session 4 (J-R7.RULE75.4)**:
 - [ ] 3 CI gates + 15 unit tests passing
 - [ ] Wired في `.github/workflows/test.yml` (advisory)
 - [ ] `RULE_ADVISORY_DEADLINES.yaml` entry
 - [ ] `tools/ci_summary.py::probe_rule75`
 - [ ] `MOCK_DEBT.yaml::numerical_hygiene_debt` كامِل
 - [ ] Rule #29 essential test #12 شَرطيّ في الـ template
 - [ ] `tools/check_session_test_coverage.py` يَفرِض الـ test

- [ ] **Acceptance gate نِهائيّ**:
 - [ ] شَغِّل EKF15 لِـ 5 دَقائِق مُتَواصِلَة على fixture run — `‖q‖ - 1 < 10⁻⁶` طوال الـ run
 - [ ] كُلّ solver call في الـ 5 دَقائِق log cond < 10¹²
 - [ ] adversarial parallel-vec scenarios في الـ guidance → 0 NaN propagation
 - [ ] Closure note في الـ PR يُؤَكِّد الـ 3 metrics أَعلاه

---

## 9. مَلَفّات سَتُنشَأ / تُعَدَّل (Quick Index)

### مَلَفّات جَديدَة (J-R7.RULE75.1-4)

```
core_cpp/include/jihad/math/
├── quaternion_telemetry.hpp # Session 1
├── conditioning.hpp # Session 2
└── safe_math.hpp # Session 3

core_cpp/src/math/
├── quaternion_telemetry.cpp # Session 1
├── conditioning.cpp # Session 2
└── safe_math.cpp # Session 3

core_cpp/tests/
├── test_quaternion_telemetry.cpp # Session 1 (4 tests)
├── test_ekf15_numerical_hygiene.cpp # Session 1 (4 tests)
├── test_conditioning.cpp # Session 2 (5 tests)
├── test_ekf15_condition_monitor.cpp # Session 2 (3 tests)
├── test_safe_math.cpp # Session 3 (6 tests)
└── test_safe_math_adversarial.cpp # Session 3 (2 tests)

tools/
├── check_quaternion_renormalize.py # Session 4
├── check_condition_number_monitoring.py # Session 4
└── check_safe_dot_cross.py # Session 4

tools/tests/
├── test_check_quaternion_renormalize.py # Session 4 (5 tests)
├── test_check_condition_number_monitoring.py # Session 4 (5 tests)
└── test_check_safe_dot_cross.py # Session 4 (5 tests)

docs/system/
└── SAFE_MATH_RAW_ALLOW_LIST.yaml # Session 4
```

### مَلَفّات تُعَدَّل

```
AGENTS.md # Section 2 أَعلاه (Rule #75 + F75 + Q67) — Session 1
core_cpp/src/nav/ekf15.cpp # renorm + cond monitor — Sessions 1+2
core_cpp/src/nav/ekf22.cpp # renorm + cond monitor — Sessions 1+2
core_cpp/src/nav/ukf15.cpp # renorm + cond monitor — Sessions 1+2
core_cpp/src/nav/ckf15.cpp # renorm + cond monitor — Sessions 1+2
core_cpp/src/gnc/guidance.cpp # safe_cross migration — Session 3
core_cpp/src/gnc/proportional_navigation.cpp # safe_dot/cross — Session 3
core_cpp/src/nav/alignment.cpp # safe_normalize — Session 3
core_cpp/src/dynamics/aerodynamics.cpp # safe_dot — Session 3
core_cpp/src/sim/closed_loop_runner.cpp # MCAP logging لِلـ renorm metrics — Session 1
shared/observability/log_schema.py # EventType::CONDITION_NUMBER — Session 2
docs/system/LOG_EVENT_TAXONOMY.md # +1 entry — Session 2
docs/system/LOG_VOLUME_BUDGET.yaml # +1 entry — Session 2
docs/system/MOCK_DEBT.yaml # +N numerical_hygiene_debt entries — Sessions 1-3
docs/system/APPROXIMATION_REGISTRY.yaml # +1 numerical_hygiene_tolerances — Session 1
docs/system/RULE_SYSTEM_AUDIT.yaml # +1 SG-11 entry — Session 1
docs/system/RULE_ADVISORY_DEADLINES.yaml # +3 entries (one per gate) — Session 4
docs/templates/session_closure.md # essential test #12 — Session 4
.github/workflows/test.yml # +3 gate steps — Session 4
tools/ci_summary.py # +probe_rule75 — Session 4
tools/check_session_test_coverage.py # essential test #12 enforcement — Session 4
PENDING_PLAN.md # +4 row J-R7.RULE75.1-4 — كُلّ session
```

---

## 10. مُلَخَّص الجَدوَلَة

| Session | Scope | Effort | Blocker لِما بَعدَها |
|---|---|---|---|
| J-R7.RULE75.1 | Rule #75 founding + quaternion renorm wired في 4 filters | ~6h | Sessions 2 + 4 |
| J-R7.RULE75.2 | Condition monitoring في 4 filters + structured logging | ~5h | Session 4 |
| J-R7.RULE75.3 | safe_math library + 4 hot path migrations | ~6h | Session 4 |
| J-R7.RULE75.4 | 3 CI gates + 15 tests + wider sweep + essential test #12 | ~4h | — (closure) |
| **TOTAL** | — | **~21h** | — |

**جَلسات follow-up مُحتَمَلَة** (لَو الـ sweep في Session 4 يَكشِف debt كَبير):
- `J-R7.RULE75.5` — closure للـ MOCK_DEBT المُتَبَقّيَة + flip الـ 3 gates إلى blocking (Rule #60 30-day deadline)
- `J-R7.RULE75.6` — design-paths migration (DAL D، أَقَلّ أَولَويَّة)

---

## 11. لِلـ Subagent الَّذي يَلتَقِط هذه الخِطَّة

عِندَ تَنفيذ أَيّ session مِن الـ 4، اقرَأ هذه المَواضِع أَوَّلاً:

1. **`AGENTS.md` §1 Rule #12** — افهَم ما هو مَحروس بِالفِعل (R-floor + LDLT + Joseph)
2. **`AGENTS.md` §1 Rule #20** — افهَم لِماذا الـ renorm يَجِب أن يَكون deterministic
3. **`AGENTS.md` §1 Rule #33** — افهَم كَيف تُسَجِّل عَبر structured_logger
4. **`AGENTS.md` §1 Rule #34** — افهَم لِماذا الـ tolerances تُسَجَّل في `APPROXIMATION_REGISTRY.yaml`
5. **`AGENTS.md` §1 Rule #58** — افهَم لِماذا هذا تاسِع founding instance لِـ self-audit
6. **`AGENTS.md` §1 Rule #59** — افهَم لِماذا كُلّ gate يَحتاج 5 unit tests
7. **`AGENTS.md` §6.1 + §6.1b** — افهَم نَمَط الـ shared helper (Rule #23)
8. **هذا المَلَفّ** — كامِل قَبل البَدء

**النَمَط الـ canonical لِكُلّ session**:

1. اقرَأ كُلّ الـ files المُشار إلَيها في Pattern References (Section 2.5)
2. اتَّبِع الـ session scope حَرفياً (لا تَزِد، لا تَنقُص)
3. اكتُب الـ tests **قَبل** أَو **مَع** الـ implementation (لا بَعدها)
4. شَغِّل الـ 9 essential tests + الـ tests الجَديدَة قَبل ادّعاء «complete»
5. تَحقَّق مِن الـ acceptance criteria في الـ closure note صَراحَةً
6. حَدِّث `PENDING_PLAN.md` (Rule #11)
7. حَدِّث `RULE_SYSTEM_AUDIT.yaml` لَو هذا founding session (J-R7.RULE75.1)

**Subagent prompt template**:

> «اقرَأ `NUMERICAL_HYGIENE_DISCIPLINE_PLAN.md` كامِلاً قَبل البَدء. اقرَأ Pattern References المُحَدَّدَة في Section 2.5. نَفِّذ Session N (المُحَدَّدَة بِالـ scope في Section 3) حَرفياً. كُلّ acceptance criterion في Section 8 يَجِب أن يَكون green قَبل ادّعاء completion. الـ closure note يَجِب أن يَذكُر صَراحَةً الـ 3 metrics في Section 8 (`‖q‖ - 1 < 10⁻⁶`، solver cond < 10¹²، 0 NaN propagation).»

---

**End of NUMERICAL_HYGIENE_DISCIPLINE_PLAN.md**
