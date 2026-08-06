// SPDX-License-Identifier: Apache-2.0
// @req SR-MDB-CODEGEN-001
// CATEGORY: flight_essential
// ============================================================================
// GENERATED FILE — DO NOT EDIT BY HAND
// ----------------------------------------------------------------------------
// Source       : docs/system/MDB.yaml
// Source SHA256: a4b89f4046fa18bf7997235fdc601580ed1d0f09923a9bb94c0895f35683e7d3
// Generator    : tools/mdb_codegen.py
// Re-generate  : python tools/mdb_codegen.py
// CI gate      : python tools/mdb_codegen.py --check
// ============================================================================

#pragma once

#include <array>
#include <cstdint>
#include <string_view>

namespace jihad::mdb::generated {

// MDB schema version + source hash for runtime cross-checks.
inline constexpr std::string_view kSchemaSha256 = "a4b89f4046fa18bf7997235fdc601580ed1d0f09923a9bb94c0895f35683e7d3";
inline constexpr int kSchemaMajor = 1;
inline constexpr int kSchemaMinor = 0;
inline constexpr int kSchemaPatch = 0;

// Parameter metadata (one struct entry per MDB parameter).
struct ParameterMeta {
    std::string_view name;
    std::string_view type;          // 'double', 'int32', ...
    std::string_view unit;          // SI base unit
    double           range_min;     // ignored when has_range == false
    double           range_max;     // ignored when has_range == false
    bool             has_range;     // false for bool/string/enum-string
    char             dal;           // 'A' | 'B' | 'C' | 'D'
    std::string_view category;      // grouping for UI
    double           rate_hz;       // 0.0 = static config
    double           default_value; // numeric tuning default
    bool             has_default;   // false when YAML omits default
    std::string_view description_en;
    std::string_view description_ar;
};

inline constexpr std::size_t kParameterCount = 61;

inline constexpr std::array<ParameterMeta, kParameterCount> kParameters = {{
    ParameterMeta{
        "altitude_msl_m",
        "double",
        "m",
        -500.0, 1000000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Altitude above mean sea level.",
        "الارتفاع فوق مستوى سطح البحر."
    },
    ParameterMeta{
        "angle_of_attack_rad",
        "double",
        "rad",
        -1.5708, 1.5708, true,
        'B',
        "aerodynamics",
        100.0,
        0.0, false,
        "Aerodynamic angle of attack.",
        "زاوية الهجوم الديناميكية."
    },
    ParameterMeta{
        "angular_rate_p_rps",
        "double",
        "rad/s",
        -50.0, 50.0, true,
        'B',
        "state",
        200.0,
        0.0, false,
        "Body roll rate.",
        "معدل الدوران حول محور اللف."
    },
    ParameterMeta{
        "angular_rate_q_rps",
        "double",
        "rad/s",
        -50.0, 50.0, true,
        'B',
        "state",
        200.0,
        0.0, false,
        "Body pitch rate.",
        "معدل الدوران حول محور الانحدار."
    },
    ParameterMeta{
        "angular_rate_r_rps",
        "double",
        "rad/s",
        -50.0, 50.0, true,
        'B',
        "state",
        200.0,
        0.0, false,
        "Body yaw rate.",
        "معدل الدوران حول محور الانعراج."
    },
    ParameterMeta{
        "apn_gain_n",
        "double",
        "dimensionless",
        2.1, 10.0, true,
        'B',
        "tuning",
        0.0,
        4.0, true,
        "Augmented PN gain N (with target-acceleration compensation). Lower bound 2.1: N > 2 strictly required (same convergence condition as PN — APN shares the homing-loop characteristic polynomial).",
        "كَسب التَوجيه التَناسُبيّ المُعَزَّز (مَع تَعويض تَسارُع الهَدَف). الحَدّ الأَدنى 2.1: N > 2 صَريحاً (نَفس شَرط التَقارُب لِـ PN)."
    },
    ParameterMeta{
        "baro_altitude_noise_m",
        "double",
        "m",
        0.1, 50.0, true,
        'B',
        "sensors",
        0.0,
        0.0, false,
        "Barometric altitude 1-σ noise.",
        "ضوضاء الارتفاع البارومتري (انحراف معياري واحد)."
    },
    ParameterMeta{
        "burn_time_s",
        "double",
        "s",
        0.1, 1000.0, true,
        'B',
        "propulsion",
        0.0,
        0.0, false,
        "Total powered-flight burn time.",
        "زمن الاحتراق الكلي للطيران المدفوع."
    },
    ParameterMeta{
        "chamber_pressure_pa",
        "double",
        "Pa",
        0.0, 50000000.0, true,
        'A',
        "propulsion",
        100.0,
        0.0, false,
        "Combustion chamber pressure.",
        "ضغط غرفة الاحتراق."
    },
    ParameterMeta{
        "dynamic_pressure_pa",
        "double",
        "Pa",
        0.0, 5000000.0, true,
        'B',
        "aerodynamics",
        100.0,
        0.0, false,
        "Dynamic pressure (½ρv²).",
        "الضغط الديناميكي (½ρv²)."
    },
    ParameterMeta{
        "ekf_measurement_noise_scalar",
        "double",
        "dimensionless",
        0.01, 100.0, true,
        'B',
        "tuning",
        0.0,
        1.0, true,
        "EKF measurement-noise covariance (R) multiplier.",
        "مُضاعِف تَباين ضَوضاء القِياس لِـ EKF."
    },
    ParameterMeta{
        "ekf_process_noise_scalar",
        "double",
        "dimensionless",
        0.01, 100.0, true,
        'B',
        "tuning",
        0.0,
        1.0, true,
        "EKF process-noise covariance (Q) multiplier.",
        "مُضاعِف تَباين ضَوضاء العَمَليّة لِـ EKF."
    },
    ParameterMeta{
        "fin_angle_cmd_rad",
        "double",
        "rad",
        -0.5236, 0.5236, true,
        'A',
        "control",
        200.0,
        0.0, false,
        "Commanded fin deflection (±30°).",
        "أمر انحراف الزعنفة (±30°)."
    },
    ParameterMeta{
        "flight_phase",
        "int32",
        "enum",
        0.0, 255.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Flight phase enum (0=SAFE_ON_PAD, 1=PREFLIGHT, 2=ARMED, 3=LAUNCH, 4=POWERED_ASCENT, 5=BURNOUT, 6=COAST_ASCENT, 7=NEAR_SPACE_ASCENT, 8=EXOATM_COAST, 9=APOGEE, 10=MIDCOURSE, 11=TERMINAL, 12=IMPACT_PREP, 13=IMPACT, 14=MISSION_COMPLETE, 255=SAFE_MODE).",
        "تعداد طور الطيران (0=آمن على المنصة، 1=ما قبل الطيران، 2=مسلّح، 3=الإطلاق، 4=الصعود المدفوع، 5=نفاد الدفع، 6=الصعود الحر، 7=صعود قريب من الفضاء، 8=انزلاق خارج الغلاف، 9=الذروة، 10=منتصف المسار، 11=الطور الطرفي، 12=الاستعداد للاصطدام، 13=الاصطدام، 14=اكتمال المهمة، 255=الوضع الآمن)."
    },
    ParameterMeta{
        "gimbal_pitch_cmd_rad",
        "double",
        "rad",
        -0.1745, 0.1745, true,
        'A',
        "control",
        200.0,
        0.0, false,
        "Commanded TVC pitch gimbal angle (±10°).",
        "أمر زاوية الجيمبال الانحدارية لـ TVC (±10°)."
    },
    ParameterMeta{
        "gimbal_yaw_cmd_rad",
        "double",
        "rad",
        -0.1745, 0.1745, true,
        'A',
        "control",
        200.0,
        0.0, false,
        "Commanded TVC yaw gimbal angle (±10°).",
        "أمر زاوية الجيمبال الانعراجية لـ TVC (±10°)."
    },
    ParameterMeta{
        "gps_position_noise_m",
        "double",
        "m",
        0.1, 100.0, true,
        'B',
        "sensors",
        0.0,
        0.0, false,
        "GPS 1-σ horizontal position noise.",
        "ضوضاء موضع GPS الأفقي (انحراف معياري واحد)."
    },
    ParameterMeta{
        "imu_accel_noise_density_mps2_sqrthz",
        "double",
        "m/s^2/sqrt(Hz)",
        1e-06, 1.0, true,
        'B',
        "sensors",
        0.0,
        0.0, false,
        "Accelerometer noise density.",
        "كثافة ضوضاء مقياس التسارع."
    },
    ParameterMeta{
        "imu_gyro_noise_density_rps_sqrthz",
        "double",
        "rad/s/sqrt(Hz)",
        1e-07, 0.01, true,
        'B',
        "sensors",
        0.0,
        0.0, false,
        "Gyroscope noise density.",
        "كثافة ضوضاء الجيروسكوب."
    },
    ParameterMeta{
        "isp_sea_level_s",
        "double",
        "s",
        50.0, 450.0, true,
        'B',
        "propulsion",
        0.0,
        0.0, false,
        "Sea-level specific impulse.",
        "الدفع النوعي عند مستوى سطح البحر."
    },
    ParameterMeta{
        "isp_vacuum_s",
        "double",
        "s",
        50.0, 500.0, true,
        'B',
        "propulsion",
        0.0,
        0.0, false,
        "Vacuum specific impulse.",
        "الدفع النوعي في الفراغ."
    },
    ParameterMeta{
        "launch_latitude_deg",
        "double",
        "deg",
        -90.0, 90.0, true,
        'B',
        "mission",
        0.0,
        0.0, false,
        "Launch site geodetic latitude.",
        "خط العرض الجيوديسي لموقع الإطلاق."
    },
    ParameterMeta{
        "launch_longitude_deg",
        "double",
        "deg",
        -180.0, 180.0, true,
        'B',
        "mission",
        0.0,
        0.0, false,
        "Launch site geodetic longitude.",
        "خط الطول الجيوديسي لموقع الإطلاق."
    },
    ParameterMeta{
        "lqr_q_scalar",
        "double",
        "dimensionless",
        0.1, 10.0, true,
        'B',
        "tuning",
        0.0,
        1.0, true,
        "LQR state-cost matrix multiplier (Q := q_scalar · Q_baseline).",
        "مُضاعِف مَصفوفَة كُلفَة الحالَة لِـ LQR."
    },
    ParameterMeta{
        "lqr_r_scalar",
        "double",
        "dimensionless",
        0.1, 10.0, true,
        'B',
        "tuning",
        0.0,
        1.0, true,
        "LQR control-cost matrix multiplier (R := r_scalar · R_baseline).",
        "مُضاعِف مَصفوفَة كُلفَة التَحَكُّم لِـ LQR."
    },
    ParameterMeta{
        "mach_number",
        "double",
        "dimensionless",
        0.0, 30.0, true,
        'B',
        "aerodynamics",
        100.0,
        0.0, false,
        "Instantaneous Mach number.",
        "رقم ماخ اللحظي."
    },
    ParameterMeta{
        "mass_dry_kg",
        "double",
        "kg",
        0.1, 1000000.0, true,
        'B',
        "vehicle",
        0.0,
        0.0, false,
        "Dry mass (no propellant, no payload).",
        "الكتلة الجافة بدون وقود أو حمولة."
    },
    ParameterMeta{
        "mass_propellant_kg",
        "double",
        "kg",
        0.0, 1000000.0, true,
        'B',
        "vehicle",
        0.0,
        0.0, false,
        "Total propellant mass at launch.",
        "الكتلة الإجمالية للوقود عند الإطلاق."
    },
    ParameterMeta{
        "mass_total_kg",
        "double",
        "kg",
        0.1, 2000000.0, true,
        'B',
        "vehicle",
        100.0,
        0.0, false,
        "Instantaneous total mass (dry + propellant_remaining).",
        "الكتلة الإجمالية اللحظية (جافة + وقود متبقٍ)."
    },
    ParameterMeta{
        "pid_inner_kp",
        "double",
        "dimensionless",
        0.0, 30.0, true,
        'B',
        "tuning",
        0.0,
        4.5, true,
        "PID cascade inner-loop rate proportional gain (rad/(rad/s)).",
        "كَسب الحَلقَة الداخِليّة لِـ PID المُتَعاقِب (تَناسُبيّ لِلمُعَدَّل)."
    },
    ParameterMeta{
        "pid_kd",
        "double",
        "dimensionless",
        0.0, 5.0, true,
        'B',
        "tuning",
        0.0,
        0.4, true,
        "PID derivative damping gain.",
        "كَسب التَخميد التَفاضُليّ لِـ PID."
    },
    ParameterMeta{
        "pid_ki",
        "double",
        "dimensionless",
        0.0, 5.0, true,
        'B',
        "tuning",
        0.0,
        0.05, true,
        "PID integrator gain (anti-windup clamped externally).",
        "كَسب التَكامُل لِـ PID (anti-windup مَحدود خارِجيّاً)."
    },
    ParameterMeta{
        "pid_outer_kp",
        "double",
        "dimensionless",
        0.0, 10.0, true,
        'B',
        "tuning",
        0.0,
        1.5, true,
        "PID cascade outer-loop attitude proportional gain (rad/rad).",
        "كَسب الحَلقَة الخارِجيّة لِـ PID المُتَعاقِب (تَناسُبيّ لِلوَضعيّة)."
    },
    ParameterMeta{
        "pn_gain_n",
        "double",
        "dimensionless",
        2.1, 10.0, true,
        'B',
        "tuning",
        0.0,
        4.0, true,
        "Proportional Navigation gain N (3-5 typical for tactical missiles, Zarchan §8). Lower bound 2.1: N > 2 strictly required for loop convergence (Zarchan Ch.6).",
        "كَسب التَوجيه التَناسُبيّ N (3-5 نَموذجيّة لِلصَواريخ التَكتيكيّة، Zarchan §8). الحَدّ الأَدنى 2.1: N > 2 صَريحاً لِتَقارُب الحَلقَة (Zarchan الفَصل 6)."
    },
    ParameterMeta{
        "position_down_m",
        "double",
        "m",
        -200000.0, 200000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Position in NED frame, down component (negative = altitude).",
        "الموضع في إطار NED، المركبة السفلية (سالب = ارتفاع)."
    },
    ParameterMeta{
        "position_east_m",
        "double",
        "m",
        -10000000.0, 10000000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Position in NED frame, east component.",
        "الموضع في إطار NED، المركبة الشرقية."
    },
    ParameterMeta{
        "position_north_m",
        "double",
        "m",
        -10000000.0, 10000000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Position in NED frame, north component.",
        "الموضع في إطار NED، المركبة الشمالية."
    },
    ParameterMeta{
        "propellant_remaining_kg",
        "double",
        "kg",
        0.0, 1000000.0, true,
        'B',
        "propulsion",
        100.0,
        0.0, false,
        "Remaining propellant mass.",
        "الكتلة المتبقية من الوقود."
    },
    ParameterMeta{
        "quaternion_w",
        "double",
        "dimensionless",
        -1.0, 1.0, true,
        'B',
        "state",
        200.0,
        0.0, false,
        "Body→NED Hamilton quaternion, scalar component.",
        "الكواترنيون من الجسم إلى NED، المركبة العددية."
    },
    ParameterMeta{
        "quaternion_x",
        "double",
        "dimensionless",
        -1.0, 1.0, true,
        'B',
        "state",
        200.0,
        0.0, false,
        "Body→NED Hamilton quaternion, x component.",
        "الكواترنيون من الجسم إلى NED، المركبة x."
    },
    ParameterMeta{
        "quaternion_y",
        "double",
        "dimensionless",
        -1.0, 1.0, true,
        'B',
        "state",
        200.0,
        0.0, false,
        "Body→NED Hamilton quaternion, y component.",
        "الكواترنيون من الجسم إلى NED، المركبة y."
    },
    ParameterMeta{
        "quaternion_z",
        "double",
        "dimensionless",
        -1.0, 1.0, true,
        'B',
        "state",
        200.0,
        0.0, false,
        "Body→NED Hamilton quaternion, z component.",
        "الكواترنيون من الجسم إلى NED، المركبة z."
    },
    ParameterMeta{
        "scheduler.control_rate_hz",
        "uint32",
        "Hz",
        250.0, 250.0, true,
        'B',
        "tuning",
        0.0,
        250.0, true,
        "Control task cadence. Engineering-fixed to the production deadline and nav handoff contract.",
        "مُعدَّل مَهمَّة التَحَكُّم؛ ثابِت هَندَسيّاً وَفق عَقد المَهلَة وتَسليم المَلاحَة."
    },
    ParameterMeta{
        "scheduler.guidance_rate_hz",
        "uint32",
        "Hz",
        10.0, 200.0, true,
        'B',
        "tuning",
        0.0,
        100.0, true,
        "Expert guidance-task cadence consumed by the simulator rate scheduler and the board task registrar.",
        "مُعدَّل خَبير لِمَهمَّة التَوجيه يَستَهلِكُه مُجَدوِل المُحاكاة ومُسَجِّل مَهام اللَوحَة."
    },
    ParameterMeta{
        "scheduler.health_rate_hz",
        "uint32",
        "Hz",
        1.0, 100.0, true,
        'B',
        "tuning",
        0.0,
        10.0, true,
        "Expert health-monitoring cadence delivered in the signed FlightGncPackage to the board registrar.",
        "مُعدَّل خَبير لِمُراقبة الصِحَّة يُسَلَّم ضِمن FlightGncPackage المُوَقَّعة إلى مُسَجِّل اللَوحَة."
    },
    ParameterMeta{
        "scheduler.nav_rate_hz",
        "uint32",
        "Hz",
        1000.0, 1000.0, true,
        'B',
        "tuning",
        0.0,
        1000.0, true,
        "Navigation task cadence. Engineering-fixed to the production IMU/seqlock contract.",
        "مُعدَّل مَهمَّة المَلاحَة؛ ثابِت هَندَسيّاً وَفق عَقد IMU وseqlock الإِنتاجيّ."
    },
    ParameterMeta{
        "scheduler.telemetry_rate_hz",
        "uint32",
        "Hz",
        1.0, 200.0, true,
        'B',
        "tuning",
        0.0,
        50.0, true,
        "Expert flight-telemetry cadence delivered in the signed FlightGncPackage to the board registrar.",
        "مُعدَّل خَبير لِتِليمتري الطَيَران يُسَلَّم ضِمن FlightGncPackage المُوَقَّعة إلى مُسَجِّل اللَوحَة."
    },
    ParameterMeta{
        "sideslip_angle_rad",
        "double",
        "rad",
        -1.5708, 1.5708, true,
        'B',
        "aerodynamics",
        100.0,
        0.0, false,
        "Sideslip angle (β).",
        "زاوية الانزلاق الجانبي (β)."
    },
    ParameterMeta{
        "speed_mps",
        "double",
        "m/s",
        0.0, 15000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Speed magnitude (||v||).",
        "مقدار السرعة (||v||)."
    },
    ParameterMeta{
        "target_altitude_m",
        "double",
        "m",
        -500.0, 100000.0, true,
        'B',
        "mission",
        0.0,
        0.0, false,
        "Target altitude above mean sea level.",
        "ارتفاع الهدف فوق مستوى سطح البحر."
    },
    ParameterMeta{
        "target_latitude_deg",
        "double",
        "deg",
        -90.0, 90.0, true,
        'B',
        "mission",
        0.0,
        0.0, false,
        "Target geodetic latitude.",
        "خط العرض الجيوديسي للهدف."
    },
    ParameterMeta{
        "target_longitude_deg",
        "double",
        "deg",
        -180.0, 180.0, true,
        'B',
        "mission",
        0.0,
        0.0, false,
        "Target geodetic longitude.",
        "خط الطول الجيوديسي للهدف."
    },
    ParameterMeta{
        "throttle_cmd_pct",
        "double",
        "percent",
        0.0, 100.0, true,
        'A',
        "control",
        200.0,
        0.0, false,
        "Commanded engine throttle.",
        "أمر دسر المحرك."
    },
    ParameterMeta{
        "thrust_nominal_n",
        "double",
        "N",
        0.0, 100000000.0, true,
        'A',
        "propulsion",
        200.0,
        0.0, false,
        "Instantaneous engine thrust magnitude.",
        "مقدار الدفع اللحظي للمحرك."
    },
    ParameterMeta{
        "thrust_vacuum_n",
        "double",
        "N",
        0.0, 100000000.0, true,
        'B',
        "propulsion",
        0.0,
        0.0, false,
        "Vacuum thrust rating (motor design value).",
        "الدفع التصميمي في الفراغ."
    },
    ParameterMeta{
        "vehicle_diameter_m",
        "double",
        "m",
        0.01, 10.0, true,
        'B',
        "vehicle",
        0.0,
        0.0, false,
        "Vehicle reference body diameter.",
        "القطر المرجعي لجسم الصاروخ."
    },
    ParameterMeta{
        "vehicle_length_m",
        "double",
        "m",
        0.05, 100.0, true,
        'B',
        "vehicle",
        0.0,
        0.0, false,
        "Vehicle total length (nose tip to base).",
        "الطول الكلي للصاروخ من قمة المخروط إلى القاعدة."
    },
    ParameterMeta{
        "vehicle_reference_area_m2",
        "double",
        "m^2",
        0.0, 100.0, true,
        'B',
        "vehicle",
        0.0,
        0.0, false,
        "Aerodynamic reference area (defaults to π·(D/2)²).",
        "المساحة المرجعية الديناميكية (افتراضيًا π·(D/2)²)."
    },
    ParameterMeta{
        "velocity_down_mps",
        "double",
        "m/s",
        -10000.0, 10000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Velocity in NED frame, down component.",
        "السرعة في إطار NED، المركبة السفلية."
    },
    ParameterMeta{
        "velocity_east_mps",
        "double",
        "m/s",
        -10000.0, 10000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Velocity in NED frame, east component.",
        "السرعة في إطار NED، المركبة الشرقية."
    },
    ParameterMeta{
        "velocity_north_mps",
        "double",
        "m/s",
        -10000.0, 10000.0, true,
        'B',
        "state",
        100.0,
        0.0, false,
        "Velocity in NED frame, north component.",
        "السرعة في إطار NED، المركبة الشمالية."
    },
}};

// Linear lookup is fine — the parameter set is small (<200) and the C++
// runtime caches the result; switch to perfect-hash if profiling shows hot.
constexpr ParameterMeta const* find_parameter(std::string_view name) {
    for (auto const& p : kParameters) {
        if (p.name == name) return &p;
    }
    return nullptr;
}

// Algorithm metadata (R3.15.6 — wizard-facing catalog).
struct AlgorithmMeta {
    std::string_view id;
    std::string_view kind;          // 'guidance' | 'control' | ...
    std::string_view label;
    std::string_view availability;  // 'available' | 'beta' | ...
    char             dal;
    std::string_view description_en;
};

inline constexpr std::size_t kAlgorithmCount = 43;

inline constexpr std::array<AlgorithmMeta, kAlgorithmCount> kAlgorithms = {{
    AlgorithmMeta{
        "adaptive",
        "control",
        "Adaptive (L1, design-time)",
        "experimental",
        'D',
        "Model-Reference Adaptive Control (MRAC)."
    },
    AlgorithmMeta{
        "apn",
        "guidance",
        "APN",
        "available",
        'B',
        "Augmented PN with target-acceleration compensation."
    },
    AlgorithmMeta{
        "ballistic",
        "guidance",
        "Ballistic",
        "available",
        'B',
        "Unguided ballistic flight with optional minimum airspeed clamp."
    },
    AlgorithmMeta{
        "ballistic-passthrough",
        "allocation",
        "Locked fins (ballistic)",
        "experimental",
        'D',
        "Fins frozen at zero deflection — passive flight, no actuation."
    },
    AlgorithmMeta{
        "bang-bang",
        "guidance",
        "Bang-Bang RCS",
        "available",
        'B',
        "Saturated 2-state guidance for high-g engagement."
    },
    AlgorithmMeta{
        "blended",
        "allocation",
        "Blended",
        "available",
        'B',
        "Blended fins + TVC (low-speed handover)."
    },
    AlgorithmMeta{
        "boost-alt-hold",
        "guidance",
        "Boost altitude-hold",
        "available",
        'B',
        "Boost-phase climb / altitude-hold autopilot law (M130 _altitude_autopilot mirror). A q-bar-scaled PID on normalized altitude error lofts the nose during motor burn to reach and hold the set altitude; pair with a burnout exit guard and a PN terminal segment (M130-class boost climb)."
    },
    AlgorithmMeta{
        "chain",
        "navigation",
        "Estimator chain",
        "beta",
        'B',
        "EstimatorChain — IMM-style switching between candidates."
    },
    AlgorithmMeta{
        "ckf15",
        "navigation",
        "CKF-15",
        "available",
        'B',
        "15-state Cubature KF (3rd-order spherical-radial rule, no tuning parameters)."
    },
    AlgorithmMeta{
        "clos",
        "guidance",
        "CLOS / Beam Rider",
        "available",
        'B',
        "Command Line-Of-Sight (beam riding)."
    },
    AlgorithmMeta{
        "cruise",
        "guidance",
        "Cruise",
        "available",
        'B',
        "Air-breathing cruise guidance with altitude / sea-skim hold and target-range-aware terminal handoff. Pairs with the autothrottle for speed hold (J-ATH 2026-06-02)."
    },
    AlgorithmMeta{
        "dynamic-inversion",
        "control",
        "Dynamic inversion",
        "available",
        'B',
        "Incremental Nonlinear Dynamic Inversion (INDI, Sieberling 2010)."
    },
    AlgorithmMeta{
        "ekf15",
        "navigation",
        "EKF-15",
        "available",
        'B',
        "15-state EKF (pos, vel, att, accel_bias, gyro_bias)."
    },
    AlgorithmMeta{
        "ekf22",
        "navigation",
        "EKF-22",
        "available",
        'B',
        "22-state EKF — ekf15 + earth-field perturbation, baro bias, mag bias."
    },
    AlgorithmMeta{
        "factor-graph",
        "navigation",
        "Factor-Graph Smoother",
        "available",
        'C',
        "Post-flight batch smoother (Dellaert-Kaess 2017 + Forster 2017 preintegration). Not a real-time backend — runs offline on recorded flight logs to produce globally optimal trajectory + marginal covariances for VV analysis."
    },
    AlgorithmMeta{
        "fins",
        "allocation",
        "Fins",
        "available",
        'B',
        "4-fin tail allocator (X or + config)."
    },
    AlgorithmMeta{
        "glide",
        "guidance",
        "Glide",
        "available",
        'B',
        "Air-launch glide guidance (Sänger γ + DIVES on a reachable target, with PN terminal handoff). Used for dart, spice, lancet, and switchblade-class glide vehicles."
    },
    AlgorithmMeta{
        "h-infinity",
        "control",
        "H-infinity",
        "available",
        'B',
        "H-infinity mixed-sensitivity controller (LQG/LTR baseline realisation)."
    },
    AlgorithmMeta{
        "igc",
        "guidance",
        "IGC (Integrated Guidance & Control)",
        "available",
        'B',
        "Integrated Guidance & Control — terminal coupled loop."
    },
    AlgorithmMeta{
        "impact-angle",
        "guidance",
        "Impact-Angle Control",
        "available",
        'B',
        "Terminal guidance with impact-angle constraint."
    },
    AlgorithmMeta{
        "lambert",
        "guidance",
        "Lambert",
        "available",
        'B',
        "Ballistic coast — no active steering at runtime; the two-impulse Lambert transfer is solved design-time (Stage 2.6 mission planning)."
    },
    AlgorithmMeta{
        "lead-collision",
        "guidance",
        "Lead Collision",
        "available",
        'B',
        "Constant-bearing collision course (head-on intercept)."
    },
    AlgorithmMeta{
        "linear-mpc",
        "control",
        "Linear MPC",
        "available",
        'B',
        "Receding-horizon Linear MPC with input/state constraints."
    },
    AlgorithmMeta{
        "lqr",
        "control",
        "LQR",
        "available",
        'B',
        "Linear Quadratic Regulator (gain-scheduled per phase)."
    },
    AlgorithmMeta{
        "mht",
        "navigation",
        "MHT (Multi-Hypothesis Tracker)",
        "available",
        'C',
        "Multi-target tracker resolving ambiguous seeker measurements via hypothesis enumeration (Blackman 2004 LLR-form). Not a primary nav backend — feeds target state into guidance alongside the primary estimator."
    },
    AlgorithmMeta{
        "noisy",
        "navigation",
        "Noisy truth",
        "available",
        'D',
        "Truth + Gaussian noise — parity sentinel."
    },
    AlgorithmMeta{
        "optimal-pn",
        "guidance",
        "Optimal PN",
        "available",
        'B',
        "Optimal-control PN derived from Riccati equation."
    },
    AlgorithmMeta{
        "passthrough",
        "guidance",
        "Passthrough",
        "available",
        'C',
        "Passes outer command through unchanged — debug only."
    },
    AlgorithmMeta{
        "passthrough",
        "control",
        "Passthrough (no control)",
        "experimental",
        'D',
        "Zero moment output — passive aerodynamic stability only. Debug / baseline only."
    },
    AlgorithmMeta{
        "pid-cascade",
        "control",
        "PID cascade",
        "available",
        'B',
        "Cascaded PID (attitude → rate)."
    },
    AlgorithmMeta{
        "pitch-program",
        "guidance",
        "Pitch program",
        "available",
        'B',
        "Boost ascent pitch program (Zarchan Ch.12 gravity turn / Ch.24 θ(t) schedule), seeded from the launch angle."
    },
    AlgorithmMeta{
        "pn",
        "guidance",
        "PN",
        "available",
        'B',
        "Proportional Navigation (terminal homing)."
    },
    AlgorithmMeta{
        "pn-biased",
        "guidance",
        "Biased PN (impact-angle)",
        "available",
        'B',
        "Biased Proportional Navigation with impact-angle constraint (M130 pn2 mirror). A decaying bias integrator (Bref) starts when the segment receives command authority, lofts the round, then converges to pure PN at the desired terminal flight-path angle; applicable in all phases, needs a target."
    },
    AlgorithmMeta{
        "pure-pursuit",
        "guidance",
        "Pure Pursuit",
        "available",
        'B',
        "Direct line-of-sight pursuit — coast/terminal."
    },
    AlgorithmMeta{
        "rcs",
        "allocation",
        "RCS",
        "available",
        'B',
        "Reaction-control system (cold-gas thrusters)."
    },
    AlgorithmMeta{
        "sdre",
        "control",
        "SDRE",
        "experimental",
        'B',
        "State-Dependent Riccati Equation autopilot (nonlinear, per-tick SDC)."
    },
    AlgorithmMeta{
        "sliding-mode-control",
        "control",
        "Sliding-mode (SMC)",
        "available",
        'B',
        "Slotine-Li sliding-mode controller with boundary layer."
    },
    AlgorithmMeta{
        "sliding-mode-guidance",
        "guidance",
        "Sliding-Mode Terminal",
        "available",
        'B',
        "Sliding-mode guidance law (Slotine-Li terminal homing)."
    },
    AlgorithmMeta{
        "three-loop",
        "control",
        "Three-loop",
        "available",
        'B',
        "Garnell three-loop missile autopilot (acc + rate + damping)."
    },
    AlgorithmMeta{
        "truth",
        "navigation",
        "Truth",
        "available",
        'D',
        "Perfect-state oracle (sim only — never on flight hardware)."
    },
    AlgorithmMeta{
        "tvc",
        "allocation",
        "TVC",
        "available",
        'B',
        "Thrust-vector control via gimbal angles."
    },
    AlgorithmMeta{
        "ukf15",
        "navigation",
        "UKF-15",
        "available",
        'B',
        "15-state Unscented KF (USQUE-style error-state, Wan-van der Merwe scaling)."
    },
    AlgorithmMeta{
        "waypoint-3d",
        "guidance",
        "Waypoint-3D",
        "available",
        'B',
        "3D waypoint follower with cross-track / along-track gains."
    },
}};

// Component metadata (R3.15.7 — board hardware slot catalog).
struct ComponentMeta {
    std::string_view id;
    std::string_view kind;          // 'fc' | 'imu' | 'gps' | ...
    std::string_view label;
    char             dal;
    std::string_view description_en;
    std::string_view description_ar;
    // R3.15.7-ext-3 — indices into kSrsRefs: srs_refs_offset
    // is the first valid element, srs_refs_count is how many.
    std::uint16_t    srs_refs_offset;
    std::uint16_t    srs_refs_count;
};

inline constexpr std::size_t kSrsRefsTotal = 26;

inline constexpr std::array<std::string_view, kSrsRefsTotal> kSrsRefs = {{
    "SR-MDB-008",
    "SR-NAV-010",
    "SR-MDB-008",
    "SR-MDB-008",
    "SR-MDB-008",
    "SR-DRV-001",
    "SR-MDB-008",
    "SR-MDB-008",
    "SR-NAV-010",
    "SR-MDB-008",
    "SR-NAV-003",
    "SR-DRV-001",
    "SR-MDB-008",
    "SR-NAV-003",
    "SR-MDB-008",
    "SR-NAV-003",
    "SR-MDB-008",
    "SR-MDB-008",
    "SR-MDB-008",
    "SR-MDB-008",
    "SR-DRV-003",
    "SR-MDB-008",
    "SR-SEE-001",
    "SR-MDB-008",
    "SR-DRV-002",
    "SR-MDB-008",
}};

inline constexpr std::size_t kComponentCount = 16;

inline constexpr std::array<ComponentMeta, kComponentCount> kComponents = {{
    ComponentMeta{
        "baro",
        "baro",
        "Barometer",
        'B',
        "Barometric pressure sensor for altitude estimation.",
        "حسّاس ضغط جوّي لتقدير الارتفاع.",
        static_cast<std::uint16_t>(0),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "battery_bms",
        "battery",
        "Battery + BMS",
        'B',
        "Battery pack with built-in management system (SoC, cell balance).",
        "بطّارية مع نظام إدارة (شحن، توازن خلايا).",
        static_cast<std::uint16_t>(2),
        static_cast<std::uint16_t>(1)
    },
    ComponentMeta{
        "config_fram",
        "storage",
        "Configuration FRAM",
        'B',
        "Non-volatile FRAM for configuration + calibration constants.",
        "ذاكرة FRAM غير متطايرة للإعدادات وثوابت المعايرة.",
        static_cast<std::uint16_t>(3),
        static_cast<std::uint16_t>(1)
    },
    ComponentMeta{
        "fc",
        "fc",
        "Flight Computer",
        'A',
        "Main flight computer (MCU + RTOS host) — runs the GNC stack and HAL.",
        "حاسوب الطيران الرئيسي — يشغّل حزمة GNC و HAL.",
        static_cast<std::uint16_t>(4),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "flight_log_sd",
        "storage",
        "Flight log SD card",
        'D',
        "Removable SD storage for high-rate flight log (post-mortem).",
        "بطاقة SD لتسجيل الطيران بمعدّل عالٍ.",
        static_cast<std::uint16_t>(6),
        static_cast<std::uint16_t>(1)
    },
    ComponentMeta{
        "gps",
        "gps",
        "GNSS Receiver",
        'B',
        "GNSS receiver (multi-constellation L1/L2).",
        "مستقبل GNSS متعدّد الأقمار L1/L2.",
        static_cast<std::uint16_t>(7),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "imu_primary",
        "imu",
        "Primary IMU",
        'A',
        "Primary 6-DOF IMU (accel + gyro) feeding attitude estimator.",
        "وحدة قياس بالقصور الذاتي رئيسية — تغذّي مقدّر الموقف.",
        static_cast<std::uint16_t>(9),
        static_cast<std::uint16_t>(3)
    },
    ComponentMeta{
        "imu_redundant_0",
        "imu",
        "Redundant IMU 0",
        'A',
        "Redundant IMU #0 — same vendor as primary, separate die.",
        "وحدة قصور ذاتي زائدة 0 — نفس الموزّع، رقاقة منفصلة.",
        static_cast<std::uint16_t>(12),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "imu_redundant_1",
        "imu",
        "Redundant IMU 1 (vendor-diverse)",
        'A',
        "Redundant IMU #1 — different vendor for common-mode failure isolation.",
        "وحدة قصور ذاتي زائدة 1 — موزّع مختلف لعزل الأعطال المشتركة.",
        static_cast<std::uint16_t>(14),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "mag",
        "mag",
        "Magnetometer",
        'C',
        "3-axis magnetometer for heading reference.",
        "مغناطيسي ثلاثي المحاور للاتجاه.",
        static_cast<std::uint16_t>(16),
        static_cast<std::uint16_t>(1)
    },
    ComponentMeta{
        "pitot",
        "pitot",
        "Pitot-static probe",
        'B',
        "Differential pressure sensor for airspeed.",
        "حسّاس ضغط فرقي لقياس سرعة الهواء.",
        static_cast<std::uint16_t>(17),
        static_cast<std::uint16_t>(1)
    },
    ComponentMeta{
        "power_monitor",
        "power",
        "Power monitor",
        'B',
        "Voltage + current monitor across the rail set (INA226 family).",
        "مراقب جهد وتيار عبر القضبان.",
        static_cast<std::uint16_t>(18),
        static_cast<std::uint16_t>(1)
    },
    ComponentMeta{
        "pyro",
        "pyro",
        "Pyrotechnic firing block",
        'A',
        "Multi-channel pyrotechnic driver with current-sense readback (DAL A).",
        "مشغّل بيروتقني متعدّد القنوات مع قراءة تيار للتحقّق (DAL A).",
        static_cast<std::uint16_t>(19),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "seeker",
        "seeker",
        "Terminal seeker",
        'B',
        "Terminal-guidance target tracker (IR / active-RF / semi-active) reporting body-frame line-of-sight angles.",
        "باحث توجيه طرفي يتعقّب الهدف (حراري / راداري نشط / شبه نشط) ويبلّغ زوايا خطّ النظر في إطار الجسم.",
        static_cast<std::uint16_t>(21),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "servo",
        "servo",
        "Control surface servo",
        'A',
        "Servo on a control fin or TVC gimbal — control loop rate 100 Hz.",
        "محرّك خادم على زعنفة أو جمبال TVC — معدّل حلقة التحكم 100 هرتز.",
        static_cast<std::uint16_t>(23),
        static_cast<std::uint16_t>(2)
    },
    ComponentMeta{
        "telemetry",
        "comms",
        "Telemetry radio",
        'C',
        "Downlink + uplink radio for ground station comms.",
        "راديو وصلة هابطة وصاعدة للاتصال بمحطة الأرض.",
        static_cast<std::uint16_t>(25),
        static_cast<std::uint16_t>(1)
    },
}};

constexpr ComponentMeta const* find_component(std::string_view id) {
    for (auto const& c : kComponents) {
        if (c.id == id) return &c;
    }
    return nullptr;
}

// Command metadata.
struct CommandMeta {
    std::string_view name;
    bool             verification_required;
    char             dal;
    std::string_view description_en;
    std::string_view description_ar;
};

inline constexpr std::size_t kCommandCount = 4;

inline constexpr std::array<CommandMeta, kCommandCount> kCommands = {{
    CommandMeta{
        "cmd_arm",
        true,
        'A',
        "Arm the vehicle (PRE_LAUNCH → ARMED). Reversible.",
        "تسليح المركبة (قبل الإطلاق → مُسلَّح). قابل للعكس."
    },
    CommandMeta{
        "cmd_disarm",
        true,
        'A',
        "Disarm the vehicle (ARMED → PRE_LAUNCH). Reversible.",
        "إلغاء تسليح المركبة (مُسلَّح → قبل الإطلاق). قابل للعكس."
    },
    CommandMeta{
        "cmd_fin_set",
        true,
        'A',
        "Set fin deflection on a given axis.",
        "ضبط انحراف الزعنفة على محور معين."
    },
    CommandMeta{
        "cmd_launch",
        true,
        'A',
        "Initiate launch sequence (ARMED → BOOST). Irreversible.",
        "بدء تسلسل الإطلاق (مُسلَّح → دفع). غير قابل للعكس."
    },
}};

}  // namespace jihad::mdb::generated
