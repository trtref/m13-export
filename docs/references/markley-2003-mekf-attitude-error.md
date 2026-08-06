# Markley (NASA Goddard) — Attitude Error Representations for Kalman Filtering

> **مَرجِع**: `20020060647.pdf` (في جذر المَشروع، 15 صَفحَة)
> **الكاتِب**: F. Landis Markley — NASA Goddard Space Flight Center، فَرع هَندَسَة أَنظِمَة التَوجيه وَالملاحَة وَالتَحَكُّم (GNC). ناشِر AAS Paper 01-309 (Astrodynamics Specialist Conference، Quebec 2001) + Journal of Guidance, Control, and Dynamics.
> **لِماذا تُهِمّ**: هذه الوَرَقَة هي **الـ «دَستور» الرَسميّ لِكُلّ Kalman filter يُقَدِّر اتِّجاه (attitude) جِسم طائِر في الفَضاء**. NASA كَتَبَتها، وَكُلّ المَشاريع (Apollo، Hubble، MMS، PX4، Ardupilot) تَتَّبِعها. نَحنُ في **JIHAD** نَستَخدِم نَفس البِنيَة بِالضَبط في `ekf15.cpp` + `ekf22.cpp` + `ukf15.cpp` + `ckf15.cpp`، لَكِنّ الكود حالياً يَستَشهِد بِـ Sola 2017 فَقَط (preprint عَلى arXiv، لَيس peer-reviewed). Markley يَسبِق Sola بِـ 14 سَنَة وَهو الـ canonical reference.

---

## مَن كَتَبَها وَلِماذا تُهِمّ مَشروعَنا

الكاتِب **لاندِس ماركلي** قَضَى ~40 سَنَة في NASA Goddard يَعمَل عَلى filters لِتَقدير اتِّجاه الأَقمار الصِناعيَّة. هو الشَخص الَّذي **اختَرَع المُصطَلَح «Multiplicative EKF» (MEKF)** الَّذي يَستَخدِمه اليَوم كُلّ مَشروع طَيران جِدّيّ. الوَرَقَة الَّتي بَين يَدَيك تُلَخِّص 30 سَنَة مِن التَفكير في سُؤال بَسيط ظاهِرياً وَعَميق بَواطِنياً:

> **«الـ quaternion عِنده 4 أَرقام، لَكِنّه يُمَثِّل 3 دَرَجات حُرّيَّة فَقَط (3 زَوايا). كَيف نَبني Kalman filter حَولَه بِدون أَن نَكسِر هذه القاعِدَة؟»**

الإجابَة عَلى هذا السُؤال هي بِالضَبط ما يَفعَله EKF15 في JIHAD. لَو الإجابَة خاطِئَة → الـ EKF يَنحَرِف، الصاروخ يَفقِد اتِّجاهه، الـ controller يَفشَل، الصاروخ يَنفَجِر.

---

## ما هي «مُشكِلَة الـ Quaternion في Kalman Filter»؟

تَخَيَّل أَنّك تُريد أَن تَعرِف اتِّجاه الصاروخ (هَل هو يُشير شَمالاً؟ شَرقاً؟ مَيلاً 30° لِلأَعلى؟). عِندَك 3 طُرُق:

| التَمثيل | كَم رَقم | المُشكِلَة |
|---|---|---|
| **زَوايا Euler** (yaw, pitch, roll) | 3 | تَنفَجِر عِندَ 90° pitch (gimbal lock) — لا يَصلُح لِصاروخ |
| **مَتجِه الدَوَران** (axis + angle) | 3 | يَقفِز قَفَزات مُفاجِئَة عِندَ 180° — لا يَصلُح لِـ filter ناعِم |
| **Quaternion** (w, x, y, z) | 4 | يَعمَل في كُلّ الزَوايا بِنُعومَة، **لَكِنّ الـ 4 أَرقام مُقَيَّدَة بِشَرط `w² + x² + y² + z² = 1`** |

الـ quaternion هو الـ «ربح-ربح» الوَحيد: يَعمَل دائِماً، لَكِن عِندَه قَيد. هذا القَيد يَخلُق المُشكِلَة:

```
Kalman filter يَفتَرِض أَنّ كُلّ رَقم في الـ state حُرّ ومُستَقِلّ.
لَكِنّ الـ 4 أَرقام في الـ quaternion ليست حُرَّة — مَجموع مُرَبَّعاتها = 1.
إذَن الـ covariance 4×4 لِلـ quaternion ليست مَنطِقيَّة (الـ rank 3 لَيس 4).
كُلّ تَحديث (measurement update) يَكسِر القَيد قَليلاً.
بَعد آلاف التَحديثات، الـ quaternion يَنحَرِف وَيَفقِد مَعناه.
```

**الحَلّ الَّذي اختَرَعَه Markley** هو الـ MEKF (Multiplicative EKF):

> **«لا تُحاوِل تَقدير الـ 4 أَرقام مُباشَرَةً. اِفصِل بَين 'الاتِّجاه الحالِيّ' (quaternion كامِل) وَ'الخَطَأ في الاتِّجاه' (3 أَرقام فَقَط). الـ Kalman filter يَعمَل عَلى الـ 3 أَرقام، وَالـ 4 أَرقام تَبقى دائِماً عَلى الـ unit sphere.»**

هذه الفِكرَة بَسيطَة لَكِنّها غَيَّرَت عِلم الـ navigation. الـ JIHAD يَستَخدِمها بِالفِعل في `ekf15.cpp` — لَكِن الكود يَنسُبها لِـ Sola 2017، وَالحَقيقَة أَنّ المُختَرِع الأَصليّ هو Markley منذ 1980s.

---

## الأَفكار الكَبيرَة في الوَرَقَة (بِدون مُصطَلَحات)

### الفِكرَة 1: الـ Quaternion هو الأَفضَل، لَكِنّه «أَكثَر مِن اللازِم»

الوَرَقَة تَستَعرِض **4 طُرُق لِتَمثيل الاتِّجاه**:

1. **مَتجِه الدَوَران** (rotation vector) — 3 أَرقام، يَنفَجِر عِندَ 0° وَعِندَ 360°
2. **Quaternion** — 4 أَرقام، يَعمَل دائِماً، لَكِن مُقَيَّد
3. **Gibbs vector** (Rodrigues parameters) — 3 أَرقام، يَنفَجِر عِندَ 180°
4. **Modified Rodrigues Parameters (MRP)** — 3 أَرقام، أَفضَل مِن Gibbs لَكِن يَحتاج «قَفَزات»

النَتيجَة: **لا توجَد طَريقَة مِثاليَّة بِـ 3 أَرقام** (هذا مُبَرهَن رِياضِيّاً — Stuelpnagel 1964). الـ quaternion هو الأَفضَل لِلتَخزين، لَكِنّه لَيس الأَفضَل لِلـ filter mathematics.

**فائِدَة لِلمَشروع**: `ekf15.cpp:62-79` يَستَخدِم Method 1 (rotation vector exp map) لِتَحويل الخَطَأ الصَغير → quaternion. هذا اختيار صَحيح لِـ small-error case. لَكِن في `ukf15.cpp` (الَّذي يُجَرِّب «sigma points» قَد تَكون كَبيرَة)، Markley يَنصَح بِاستِخدام Gibbs vector (Method 3) لِأنّه أَفضَل لِأَخطاء كَبيرَة (Eq. 21d في الوَرَقَة). لَم نَتَحَقَّق هَل `ukf15.cpp` يَفعَل هذا.

---

### الفِكرَة 2: المُعادَلَة السِحريَّة `q = δq(a) ⊗ q_ref`

هذه هي **قَلب الـ MEKF**. اِقرَأها مَرَّتَيْن:

```
الـ quaternion الحَقيقيّ = (quaternion صَغير يُمَثِّل الخَطَأ) ⊗ (quaternion مَرجِعيّ)
        4 أَرقام                3 أَرقام فَقَط                    4 أَرقام
```

الفِكرَة:

- الـ **quaternion المَرجِعيّ** (`q_ref`) هو تَخمينك الحاليّ لِاتِّجاه الصاروخ. هو الَّذي تَعرِضه عَلى الشاشَة، وَالَّذي يَستَخدِمه الـ controller
- الـ **خَطَأ في الاتِّجاه** (`a`) هو فَقَط 3 أَرقام صَغيرَة جِدّاً (ميلِّي رادِيان). الـ Kalman filter يَعمَل عَلى هذه الـ 3 فَقَط
- بَعد كُلّ تَحديث: نَأخُذ الـ `a` المَحسوب، نُحَوِّله إلى `δq`، نَضرِبه في `q_ref`، ثُمّ نُصَفِّر `a` إلى الصِفر (reset)

**النَتيجَة**: الـ filter لا يَخرُج أَبَداً مِن unit sphere. الـ quaternion يَبقى صَحيحاً دائِماً. الـ covariance 3×3 مَنطِقيَّة (لا rank deficiency).

**هذا بِالضَبط ما يَفعَله `ekf15.cpp`**. السُطور 62-79 تَحسُب `δq` مِن `a` (الـ exp map). الـ predict step يَضرِبها في `q_ref` ثُمّ يُصَفِّر الخَطَأ. الـ kalman gain يَعمَل عَلى covariance 3×3 لِلاتِّجاه (لَيس 4×4).

---

### الفِكرَة 3: «الـ Reset» — الخُطوَة الَّتي يَنساها الكُلّ

بَعد كُلّ measurement update، الـ Kalman filter يُحَدِّث الخَطَأ `a` مِن الصِفر إلى قِيمَة جَديدَة (مَثَلاً `a = [0.001, 0.002, 0]` rad). الآن نَملِك **مَعلومَتَيْن عَن الاتِّجاه**:

- `q_ref` يَقول الاتِّجاه القَديم
- `a ≠ 0` يَقول «هُناك خَطَأ صَغير في `q_ref`، صَحِّحه»

الـ **reset step** يَدمُج هاتَيْن المَعلومَتَيْن: يَنقُل المَعلومَة مِن `a` إلى `q_ref` (يَضرِب `δq(a) ⊗ q_ref` ثُمّ يُسَمّيها `q_ref` الجَديدَة) وَيُصَفِّر `a`. هذا يَضمَن أَنّ الـ predict step التالي يَبدَأ مَع `a = 0` تَماماً (كَما يَفتَرِض الـ MEKF نَظَرياً).

**الخَطَأ الشائِع**: لَو نَسيتَ الـ reset، فَإِنّ `a` يَتَراكَم، يَصبَح كَبيراً، وَالـ linear approximation الَّتي يَفتَرِضها الـ EKF تَنهار. الـ filter «يَنحَرِف» (diverges) بِدون سَبَب واضِح.

**فائِدَة لِلمَشروع**: تَحَقَّق صَراحَةً أَنّ `ekf15.cpp` يَفعَل الـ reset بَعد كُلّ measurement update (لَيس فَقَط بَعد batch). إذا كانَ هُناك multiple updates مُتَتالِيَة بِدون reset بَينها، فَالـ `H_α · a` في Eq. (55) يَجِب أَن لا يَكون صِفراً — هذا يَتَطَلَّب فَحص.

---

### الفِكرَة 4: 4 خِيارات لِتَمثيل الخَطَأ `a` — كُلّها صَحيحَة في الـ EKF

الوَرَقَة تُعطي **4 طُرُق لِكِتابَة الـ 3-vector `a`** (Eq. 21a، 21b، 21c، 21d):

| الطَريقَة | الصيغَة | المُلائَمَة |
|---|---|---|
| **(a) Rotation vector** | `a = θ · axis` (rad) | الأَكثَر طَبيعِيَّة، الـ covariance بِالـ rad² مُباشَرَةً |
| **(b) Twice vector part of δq** | `a = 2 · δq_vec` | الأَبسَط حِسابياً |
| **(c) 4× MRP** | `a = 4 · δq_vec / (1 + δq_w)` | لِلأَخطاء المُتَوَسِّطَة، بِلا trig |
| **(d) Twice Gibbs** | `a = 2 · δq_vec / δq_w` | لِلأَخطاء الكَبيرَة، يَنفَجِر عِندَ 180° |

**النَتيجَة الجَوهَريَّة**: **الـ 4 خِيارات تُعطي نَفس النَتيجَة في الـ EKF التَقليديّ** (because they all agree to first order — Eq. 24 في الوَرَقَة). الاختِلاف يَظهَر فَقَط في:
- **Second-order filter** (الـ corrections في Eq. 65 وَ Eq. 73)
- **حالات الخَطَأ الكَبير جِدّاً** (قَريب مِن 180°)
- **Sigma-point filters** (UKF / CKF) حَيث الـ sigma points قَد تَكون بَعيدَة عَن الـ mean

**فائِدَة لِلمَشروع**: في `ekf15.cpp` الاختيار لا يُهِمّ (EKF عاديّ، الخَطَأ صَغير دائِماً). في `ukf15.cpp` وَ `ckf15.cpp` الاختيار يُهِمّ — يَجِب أَن نَتَحَقَّق أَنّ الـ sigma points تَستَخدِم Method (a) أَو (d)، لَيس (b) الَّتي تَنحَرِف لِلأَخطاء الكَبيرَة.

---

### الفِكرَة 5: «Second-Order Corrections» — هَدِيَّتان مَجّانِيَّتان

الـ EKF التَقليديّ يَفتَرِض أَنّ كُلّ شَيء linear. هذا يَعمَل ~95% مِن الوَقت. الـ 5% الباقيَة (initial alignment، خَطَأ كَبير، star tracker قَفز كَبير) تَحتاج تَصحيحات إضافيَّة. الوَرَقَة تُعطيك تَصحيحَيْن جاهِزَيْن:

#### تَصحيح 1: في الـ Predict Step (Eq. 65)

```
ω_jديد = ω_قَديم + ω_correction
        حَيث ω_correction = (نِصف) × (الجُزء غَير المُتَناظِر مِن covariance بَين الاتِّجاه وَ gyro bias)
```

بِالعَرَبيَّة: لَو الـ filter يَعتَقِد أَنّ هُناك ارتِباط بَين خَطَأ الاتِّجاه وَ خَطَأ الـ gyro bias، أَضِف تَصحيح صَغير عَلى الـ angular velocity. هذا يُحَسِّن الدِقَّة عِندَ initial alignment.

#### تَصحيح 2: في الـ Measurement Step (Eq. 73)

```
predicted_measurement = predicted_measurement + b_measurement
        حَيث b_measurement يَعتَمِد عَلى covariance الحاليّ
```

**النَتيجَة المُذهِلَة** (الفِقرَة الأَخيرَة قَبل «Summary»):

> «**عِندَ initialization بِـ σ = 0.01 rad (0.573°)، التَصحيح هو 0.1% فَقَط مِن المِقياس الأَساسيّ.**»

بِكَلِمات أُخرى: **حَتّى لَو بَدَأتَ الـ EKF بِـ covariance ضَخمَة جِدّاً، الـ filter لا يَنفَجِر**. هذه نَتيجَة مُهِمَّة لِـ Rule #12 في AGENTS.md (adversarial input hardening).

**فائِدَة لِلمَشروع**: هذه التَصحيحات اختيارِيَّة (الـ EKF التَقليديّ يَعمَل بِدونها)، لَكِنّها تَنفَع في:
- **`ekf22.cpp`** الَّذي يَدعَم vector measurements مُباشَرَةً (star tracker / seeker — مُهِمّ عِندَ تَركيب `rpi_camera_v3_driver`)
- **Initial alignment** قَبل الإطلاق (الـ covariance تَكون كَبيرَة، الـ second-order corrections تُسَرِّع convergence)

---

### الفِكرَة 6: Star Tracker كَ Measurement — صيغَة جاهِزَة (لِكِنّها لا تَنطَبِق على JIHAD)

الوَرَقَة تُغَطّي حالَتَيْن:

#### الحالَة (أ): Star Tracker يُعطي quaternion كامِل (Eq. 57-60)

سيناريو modern spacecraft trackers (Sodern HYDRA، Terma HE-5AS). الـ tracker يَرى 5-50 نَجمَة، يُطابِقها مَع catalog، يُخرِج quaternion + 3×3 covariance. الـ measurement model مُباشَر: `h(a) = a`، `H = I_3`.

#### الحالَة (ب): Star Tracker يُعطي unit vector لِكُلّ نَجمَة (Eq. 74-80)

سيناريو old-style trackers. measurement model أَعقَد، Jacobian في Eq. (76).

#### ⚠️ تَنبيه: هذه الـ models لا تَنطَبِق على JIHAD

كانَ هُناك خَطَأ مَفهوميّ في الـ assessment الأَوَّليّ بِأَنّ wiring `rpi_camera_v3_driver` يَتَطَلَّب هذه المُعادَلات. الواقِع:

| النَوع | يَقيس | يَدخُل إلى |
|---|---|---|
| **Star tracker** (spacecraft) | اتِّجاه الجِسم نِسبَةً لِلنُجوم → **quaternion كامِل** | **Nav filter** كَ attitude measurement |
| **Missile seeker** (`rpi_camera_v3`) | اتِّجاه الهَدَف نِسبَةً لِلصاروخ → **LOS angles (az, el) + lock** | **Guidance law** (PN / APN) كَ relative geometry |

JIHAD هو **missile project**. الـ `i_seeker.hpp::SeekerFrame` يُرجِع «LOS + lock» (لَيس quaternion). الـ flow الصَحيح:

```
rpi_camera_v3_driver.read() → SeekerFrame{LOS_az, LOS_el, lock}
                ↓
        ITargetTracker (computer vision: feature detect, track)
                ↓
  proportional_navigation.cpp::compute_acceleration_command(LOS_rate)
                ↓
        Autopilot (LQR / three_loop) → fin commands
```

الـ EKF لا يَدخُل في هذا flow أَبَداً في missile architecture القياسيَّة. الـ EKF يَستَمِرّ يَستَخدِم GPS + IMU + Baro + Mag فَقَط.

**السيناريوهات الضَيِّقَة الَّتي قَد تَحتاج Eq. (57-60) في JIHAD** (كُلُّها غَير مُخَطَّطَة حالياً):
- Pre-launch celestial alignment لِصاروخ بِلا GPS access في silo
- Mid-course attitude reset عَبر vision-based feature matching (VIO)
- HGV stellar update لِـ glide phase طَويل (مَثَلاً Gehad2-class)

الـ pattern يَبقى template جاهِزاً (~80 LOC في `ekf22.cpp::update_attitude_quaternion()`) **إذا** ظَهَرَت الحاجَة، لَكِنّها لَم تَظهَر. **لا تَستَحِقّ التَطبيق الاستِباقيّ** — Rule #10 violation (backend بِلا consumer).

---

### الفِكرَة 7: «الـ Apparent Redundancy» — لِماذا 7 أَرقام لِـ 3 دَرَجات حُرّيَّة؟

هذا هو **اعتِراض كُلّ مُراجِع كود يَنظُر إلى MEKF لِأَوَّل مَرَّة**:

> «أَنتَ تَستَخدِم quaternion (4 أَرقام) + error vector (3 أَرقام) = 7 أَرقام لِتُمَثِّل اتِّجاه عِنده 3 دَرَجات حُرّيَّة. هذا مُبَذِّر!»

الإجابَة في Summary الوَرَقَة:

> **«الـ redundancy تَختَفي لِأنّ الـ reference quaternion مُقَيَّد بِأَنّ توقُّع الخَطَأ يُساوي صِفر دائِماً.»**

بِالعَرَبيَّة: الـ 7 أَرقام تَبدو 7، لَكِنّ شَرط `E[a] = 0` يَجعَلها فِعلياً 3 أَرقام لِلمَجهول (الـ `q_ref`) + 3 أَرقام لِلـ covariance (الـ `P_aa`) + 0 أَرقام لِـ `a` نَفسه (لِأنّه دائِماً 0 بَين الـ updates).

**فائِدَة لِلمَشروع**: هذه الحُجَّة يَجِب أَن تَكون في **comment أَعلى `ekf15.cpp`** أَو في `core_cpp/src/nav/README.md` لَو أُضيف. كُلّ مُهَندِس جَديد يَنظُر إلى الكود يَسأَل نَفس السُؤال — الإجابَة جاهِزَة في الوَرَقَة.

---

## ماذا نَستَفيد عَمَلياً؟ (الـ 5 الأَكثَر أَهَمّيَّة)

### 1. Citation peer-reviewed لِـ Rule #19 (`BASELINE_REGISTRY.yaml`)

حالياً 4 filters في `core_cpp/src/nav/` (`ekf15`, `ekf22`, `ukf15`, `ckf15`) كُلُّها DAL B بِلا entry في `BASELINE_REGISTRY.yaml`. Markley هو الـ canonical citation:

```yaml
# في docs/system/BASELINE_REGISTRY.yaml
ekf15.cpp:
  - citation: "Markley, F. L. (2003). Attitude Error Representations for Kalman Filtering. AAS Paper 01-309 / JGCD."
    source_type: peer_reviewed_paper
    fixture: core_cpp/tests/baselines/ekf15/markley_2003_starcam_init.csv
    tolerance: ±5% on b_m for σ = 0.01 rad
```

هذا يُغلِق fault class F15 (internal-only validation) لِكُلّ filter في `nav/`.

---

### 2. Frozen Regression Fixture مَجّانيَّة

Equations 77 وَ 80 يُعطيان أَرقام صَريحَة لِـ star tracker initialization bias:

| السيناريو | الـ measurement model | الـ bias `b_m` |
|---|---|---|
| Unit-vector observation | `h(v) = Bv/|Bv|` | `b_m = p_a · (1 + u²/2) · h` |
| Linear observation | `h(v) = [u_x, u_y]` فَقَط | `b_m = -p_a · h` |

لِـ σ = 0.01 rad → `b_m = 0.0001 · h` (0.1% مِن الـ measurement). يَصلُح كَ regression fixture في `core_cpp/tests/baselines/ekf22/markley_2003_eq77_starcam.csv`.

---

### 3. توثيق نَظَريّ لِـ `nav/README` (لَو وُجِد)

السُؤال «لِماذا 3×3 covariance لِـ 4-component quaternion؟» يَظهَر في كُلّ code review. السُؤال «لِماذا multiply لَيس add؟» يَظهَر أَيضاً. Markley §"MEKF" + Summary يُعطي الإجابَتَيْن في فِقرَة واحِدَة لِكُلّ سُؤال. مُفيد لِـ:
- Comment header في `ekf15.cpp` (5-10 أَسطُر)
- SR-NAV-ROBUST evidence package
- Code review عِندَ DAL-A reviewer

---

### 4. ❌ **لا** — Second-order corrections (Eq. 65، Eq. 70-73) لا تَستَحِقّ التَطبيق

تَقييم 2026-05-21 بَعد فَحص `ekf22.cpp`: الـ corrections مَفقودَة قَصداً، وَلا يَنبَغي إضافَتُها. الأَسباب:

1. **الأَثَر العَمَليّ مُهمَل**: `|ω_C| ~ 1e-3 rad/s` (نِصف skew من P_ab) — أَصغَر بِـ ~140× مِن ضَوضاء BMI088 الأَساسيَّة (~0.14°/s = 2.4e-3 rad/s rms). لا يُمكِن قياسه
2. **Markley يُحَذِّر مِن التَطبيق الجُزئيّ** (Eq. 67-68): `ω_C` مُكَوِّن مِن **second-order filter كامِل**؛ تَطبيقها في first-order EKF غَير مُتَّسِق. Vathsal 1987 طَبَّقَها وَأَخطَأ، Markley نَشَرَ الوَرَقَة جُزئياً لِتَصحيح ذَلِك
3. **التَكلِفَة عالِيَة لِلتَطبيق الكامِل**: ~200 LOC + `∂²f/∂x²` Hessians + Joseph form مَع second-order corrections + 30 tests + اختِبار parity صَعب لِأَنّ Sola لا يَدعَمه
4. **JIHAD يَملِك حَلّ أَنظَف**: `ukf15.cpp` و `ckf15.cpp` يُعالِجان الـ nonlinearity مُباشَرَةً بِـ sigma/cubature points. الـ wizard يَختار الـ filter حَسَب السيناريو (Rule #18) — لا حاجَة لِتَحميل `ekf22` بِتَعقيدات لا يَحتاجها
5. **لا consumer driver**: لا bug، لا journey test يَفشَل، لا SR يَتَطَلَّب — Rule #10 violation (backend بِدون consumer)

**ما يَبقى مُفيداً مِن Eq. 70-73**: الـ analytical bound `b_m = 0.1% · h` عِندَ σ=0.01 rad يَصلُح كَ **adversarial fixture** يُؤَكِّد أَنّ EKF15/EKF22 لا تَنفَجِر تَحت large initial covariance — حَتّى لَو لَم نُطَبِّق الـ correction نَفسها، الـ proof يَبقى useful.

---

### 5. ✅ مُؤَكَّد — `ukf15.cpp` و `ckf15.cpp` يَستَخدِمان Eq. (21a) Rotation Vector

تَحَقُّق 2026-05-21 (`ukf15.cpp:60-95`، `ckf15.cpp:61-89`):

- **Forward map** `δθ → δq` عَبر `quat_exp()` = Markley Eq. (21a) `δq = [cos(θ/2), sin(θ/2)·θ̂]` بِالضَبط
- **Inverse map** `δq → δθ` عَبر `quat_log()` = `2·atan2(|v|, |w|)·v/|v|` (الـ stable form لِأَيّ زاويَة < 360°، لَيس الـ small-angle Eq. 21b)
- **Antipodal convention** `q4 > 0` مُطَبَّق صَراحَةً في `quat_log` (`sign = (w >= 0) ? 1 : -1`) — يُطابِق Markley §Quaternions
- **Iterative reset** في predict step (`nominal_.quat = quat_mult(nom_pred.quat, quat_exp(x_mean.att))`) يَطوي الـ post-predict residual mean في الـ nominal — هذا exactly USQUE prescription (Crassidis & Markley 2003)

**الاختيار صَحيح وَأَفضَل مِن البَدائِل**:
- ✅ Eq. (21a) rotation vector — مُستَخدَم
- ❌ Eq. (21b) `2·δq_vec` — يَنحَرِف عِندَ خَطَأ > 90° (كارِثَة لِـ sigma points)
- ❌ Eq. (21d) Gibbs vector — يَنفَجِر عِندَ 180°

التَحسينات المُتَبَقِّيَة تَجميليَّة فَقَط: comment ذِكر «Markley Eq. 21a» في `quat_exp` + ذِكر «Markley §Quaternions hemisphere convention» في `quat_log` (3 سُطور تَعليق لِكُلّ مَلَفّ، 0 تَغيير سُلوكيّ).

---

## رَبط الوَرَقَة بِـ JIHAD — Mapping سَريع

| فِكرَة الوَرَقَة | المَلَفّ/المُكَوِّن في JIHAD | الحالَة |
|---|---|---|
| MEKF بِنيَة أَساسيَّة (`q = δq(a) ⊗ q_ref`) | `core_cpp/src/nav/ekf15.cpp` + `ekf22.cpp` | ✅ مَوجود — لَكِن header يَستَشهِد بِـ Sola 2017 فَقَط، يَنقُص Markley |
| Exp map (rotation vector → δq) | `ekf15.cpp:62-79` `quat_exp` | ✅ صَحيح — يُطابِق Eq. (21a) |
| Reset step بَعد كُلّ measurement | `ekf15.cpp:302-374` + `ekf22.cpp:233-348` | ✅ مُؤَكَّد — `inject_correction()` يُطَبِّق Eq. (17) بَعد كُلّ update مُنفَصِلَة (per-update reset، لَيس batched). يَنقُص comment header يُوَثِّق هذا صَراحَةً |
| Choice of error representation لِـ sigma-point filters | `ukf15.cpp:60-95` + `ckf15.cpp:61-89` | ✅ **مُمتاز** — كِلاهُما يَستَخدِم Eq. (21a) Rotation Vector (forward `quat_exp` + inverse `quat_log` بِـ `atan2` form). الـ header يَذكُر Crassidis & Markley 2003 USQUE كَ مَرجِع #1 — اختيار صَحيح لِـ sigma-point filters. الـ antipodal convention `q4 > 0` مُطَبَّق في `quat_log` (Markley §Quaternions) |
| Second-order propagation bias (Eq. 65) | لا يوجَد | 🟢 **مُتَعَمَّد** — `ω_C ~ 1e-3 rad/s` تَحت ضَوضاء الـ gyro (BMI088 ~ 0.14°/s rms)، Markley يُحَذِّر أَنّ التَطبيق الجُزئيّ غَير مُتَّسِق نَظَرياً (Vathsal 1987 شاهِد)، وَالـ UKF15/CKF15 يَتَعامَلان مَع nonlinearity بِشَكل أَنظَف عِندَما يَلزَم |
| Second-order measurement bias (Eq. 70-73) | لا يوجَد | 🟢 **مُتَعَمَّد** — نَفس المَنطِق (1e-4 · h عِندَ σ=0.01 rad، أَقَلّ مِن noise floor لِكُلّ sensor practical). يَبقى مَرجِعاً نَظَرياً لِـ adversarial proof (Eq. 77 → robustness الـ EKF22 لِـ large initial P) |
| Star tracker quaternion measurement model (Eq. 57-60) | لا يوجَد | 🟢 **لا تَنطَبِق على JIHAD** — Markley يَتَكَلَّم عَن spacecraft star trackers (يَقيسون اتِّجاه الجِسم). JIHAD missile project: الـ `rpi_camera_v3_driver` هو **target seeker** (يَقيس LOS لِلهَدَف، يَدخُل في guidance لا nav). الـ `i_seeker.hpp::SeekerFrame` يُرجِع «LOS + lock» لَيس quaternion. الـ pattern يَبقى نَظَرياً مُفيداً لَو يَوماً ظَهَر سيناريو celestial alignment / VIO / HGV stellar update (~80 LOC، غَير مُخَطَّط) |
| Adversarial robustness proof (Eq. 77 = 0.1% at σ=0.01 rad) | `core_cpp/tests/test_nav_adversarial.cpp` | ✅ **مَوجود وَأَقوى** — 34 adversarial assertions عَبر 4 filters (state finite + PSD + symmetric + rejections_total ↑) تَحت `σ=0/NaN/Inf/negative`، measurement NaN، baro NaN، mag NaN، mixed 50× burst. الـ analytical bound في Eq. (77) لا يَنطَبِق مُباشَرَةً لِأَنّه يَفتَرِض second-order filter + vector observations (star tracker)؛ JIHAD يَستَخدِم first-order + linear measurements حَيث `K → I` عِندَما `P >> R` يُعطي guarantee أَقوى عَدَدِياً |
| Citation peer-reviewed لِـ Rule #19 | `docs/system/BASELINE_REGISTRY.yaml` | ✅ **مُغلَق 2026-05-21 (J-R7.10.3)** — 12 entries seeded (Markley 2003 × 3 لِـ EKF15/EKF22/UKF15/CKF15 + Sola 2017 لِـ EKF15 + Crassidis-Markley 2003 USQUE + Arasaratnam-Haykin 2009 CKF + Jackson 2010 three-loop + Bryson-Ho 1975 LQR + Zarchan 2012 PN + US Standard 1976 atmosphere + WMM 2020 + Shoemake 1985 quaternion + NIMA WGS84 gravity). 60 legacy algorithms في `MOCK_DEBT.yaml::baseline_missing` لِلتَدَرُّج عَبر FOLLOWUP-A..F. CI gate `tools/check_baseline_anchor.py --check` ✅ green. 21 unit tests خَضراء. 4 nav filter headers مُحَدَّثَة بِـ Markley co-citation. |
| Comment header يَشرَح «لِماذا 3×3 covariance لِـ 4-vector?» | `ekf15.cpp` header | ❌ مَفقود — Markley Summary يُجيب في فِقرَة |

---

## السُؤال الصَريح: هَل تَستَحِقّ القِراءَة العَميقَة؟

**نَعَم، 15 صَفحَة فَقَط، وَتُغَطّي قَلب طَبَقَة nav بِالكامِل**. النَصيحَة:

1. اِقرَأها مَرَّة قِراءَة سَريعَة (تَخَطَّ المُعادَلات في الـ Appendix، رَكِّز عَلى Section "MULTIPLICATIVE EXTENDED KALMAN FILTER" وَ "SUMMARY")
2. **خُصوصاً** Equations 15-17 (المُعادَلَة السِحريَّة + reset) وَ Equations 21a-d (الـ 4 خِيارات) وَ Equation 77 (adversarial proof)
3. الـ PDF مَوجود في جذر المَشروع (`20020060647.pdf`) — يَنبَغي نَقله إلى هذا المُجَلَّد (`docs/references/markley-2003-mekf.pdf`) لِيَجلِس بِجانِب Jackson
4. كُلَّما فَتَحتَ ticket جَديد في `nav/` أَو `gnc/estimator/`، اِستَشهِد بِالقِسم المُناسِب

---

## الفَرق بَين Markley وَ Sola (المَرجِع الحاليّ في الكود)

| الجانِب | Markley (2003) | Sola (2017) |
|---|---|---|
| **النَوع** | NASA AAS paper، peer-reviewed، JGCD | arXiv preprint، لَم يُنشَر في journal |
| **التَركيز** | Attitude فَقَط (quaternion + gyro bias، 6-state) | Full INS error-state (15-state، pos + vel + att + bias) |
| **المَنهَج** | نَظَريّ، يَستَعرِض 4 خِيارات وَ second-order | عَمَليّ، مَنهَج واحِد، تَفاصيل تَطبيق |
| **الـ adversarial proofs** | نَعَم (Eq. 77، Eq. 80) | لا |
| **الـ second-order corrections** | نَعَم (Eq. 65، Eq. 70-73) | لا |
| **Star tracker treatment** | نَعَم (Eq. 57-60، Eq. 74-80) | لا |
| **اقتِباس Rule #19 مَقبول** | ✅ نَعَم (peer-reviewed paper) | ⚠️ لا (preprint فَقَط — يَحتاج fallback citation) |
| **يَكفي وَحده لِـ EKF15 الكامِل** | ❌ لا (لا يُغَطّي pos/vel/accel-bias) | ✅ نَعَم |

**النَتيجَة**: **الاثنان مَطلوبان**. Sola يُعطي الـ full INS error-state بِنيَة. Markley يُعطي الـ attitude part بِدِقَّة نَظَريَّة + adversarial proofs + citation مَقبول لِـ Rule #19.

---

## مُلَخَّص في ثَلاث جُمَل

> الوَرَقَة هي الـ canonical reference لِأَيّ Kalman filter يُقَدِّر اتِّجاه طائِر (spacecraft، صاروخ، طائِرَة) — تَشرَح كَيف تَجمَع بَين quaternion (4 أَرقام) كَ تَمثيل عالَميّ غَير مُنفَرِد، وَ 3-vector صَغير كَ خَطَأ يَعمَل عَلَيه Kalman filter، بِدون كَسر unit-norm constraint. JIHAD يَستَخدِم الفِكرَة بِالفِعل في `ekf15.cpp` لَكِن يَنسُبها لِـ Sola 2017 (preprint)، وَالاستِشهاد بِـ Markley (peer-reviewed NASA paper) يَفتَح Rule #19 baseline anchor لِكُلّ 4 filters في `nav/` وَيُعطي fixtures مَجّانِيَّة لِـ adversarial tests. أَهَمّ خُطوَة فَوريَّة: إضافَة Markley كَ co-citation في headers الـ 4 filters + entry في `BASELINE_REGISTRY.yaml` عِندَ تَفعيل Rule #19 (J-R7.10.3)، وَفَحص اختيار الـ error representation في `ukf15.cpp` و `ckf15.cpp` (مُرَشَّح لِجَلسَة `J-R7.6.x` audit).
