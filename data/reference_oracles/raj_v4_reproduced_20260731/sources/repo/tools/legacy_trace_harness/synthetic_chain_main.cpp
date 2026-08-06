#include <cerrno>
#include <climits>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iterator>
#include <string>
#include <unordered_set>

namespace {
std::unordered_set<FILE*> legacy_open_files;
std::unordered_set<std::string> legacy_open_paths;

FILE* legacy_fopen(const char* path, const char* mode) {
    if (path == nullptr || mode == nullptr) {
        std::fprintf(stderr, "FRG_SYNTHETIC_IO_REJECT null_path_or_mode\n");
        return nullptr;
    }
    const std::filesystem::path candidate(path);
    if (candidate.is_absolute()) {
        std::fprintf(stderr, "FRG_SYNTHETIC_IO_REJECT absolute_path=%s\n", path);
        return nullptr;
    }
    for (const auto& component : candidate) {
        if (component == "..") {
            std::fprintf(stderr, "FRG_SYNTHETIC_IO_REJECT parent_escape=%s\n", path);
            return nullptr;
        }
    }
    FILE* stream = std::fopen(path, mode);
    if (stream != nullptr) {
        legacy_open_files.insert(stream);
        if (legacy_open_paths.insert(std::string(path) + "|" + mode).second) {
            std::fprintf(stderr, "FRG_SYNTHETIC_IO_OPEN path=%s mode=%s\n", path, mode);
        }
    } else {
        std::fprintf(stderr, "FRG_SYNTHETIC_IO_FAIL path=%s mode=%s\n", path, mode);
    }
    return stream;
}

int legacy_fclose(FILE* stream) {
    if (stream == nullptr) {
        return EOF;
    }
    const auto found = legacy_open_files.find(stream);
    if (found == legacy_open_files.end()) {
        return 0;
    }
    legacy_open_files.erase(found);
    return std::fclose(stream);
}
}  // namespace

#define fopen legacy_fopen
#define fclose legacy_fclose

extern double legacy_yaw_guidance_raw_rad;
extern double legacy_yaw_guidance_accel_reference_g;
extern double legacy_yaw_guidance_feedback_g;
#include "mex_sim.h"

int pid_ts = 0;
int pid_tf = 1000;
int tune_stg = 1;
int pid_tune = 0;
int print = 0;
int chnl = 2;
int noise_typ = 0;
int flg_c = 1;
int ColNo = 1;
int RowNo = 1;
int Nvar2 = 0;
int ng = 3;
int nR = 0;
int tnR = 0;
int tnR2 = 0;
int err_frq = 20;
int pls_frq = 50;
int R_cnt = 0;
int nchoice2 = 3;
int sim_mod = 0;
int act_mod = 0;
int stop = 0;
double legacy_tuning_gains[3] = {1.0, 1.0, 1.0};
double* gains = legacy_tuning_gains;
double legacy_aiming_offset_deg = 0.0;
double legacy_launch_elevation_offset_deg = 0.0;
double legacy_yaw_guidance_raw_rad = 0.0;
double legacy_yaw_guidance_accel_reference_g = 0.0;
double legacy_yaw_guidance_feedback_g = 0.0;
double legacy_aimpoint_bias_m[3] = {0.0, 0.0, 0.0};
double legacy_true_target_m[3] = {0.0, 0.0, 0.0};
bool legacy_true_target_valid = false;
double legacy_interpolated_impact_m[3] = {0.0, 0.0, 0.0};
double legacy_interpolated_impact_time_s = 0.0;
bool legacy_interpolated_impact_valid = false;
float* errMatrix = nullptr;
float* tele = nullptr;
float* tele2 = nullptr;
char synthetic_folder[] = ".";
char* FoP = synthetic_folder;

void PrintOutput() {}
void PrintOutput2() {
    const char* trace_path = std::getenv("FRG_LEGACY_STATE_TRACE");
    const char* actuator_trace_path =
        std::getenv("FRG_LEGACY_ACTUATOR_TRACE");
    const bool state_trace_enabled =
        trace_path != nullptr && trace_path[0] != '\0';
    const bool actuator_trace_enabled =
        actuator_trace_path != nullptr && actuator_trace_path[0] != '\0';
    if (!state_trace_enabled && !actuator_trace_enabled) {
        return;
    }

    if (state_trace_enabled) {
        static FILE* trace_stream = nullptr;
        static bool header_written = false;
        if (trace_stream == nullptr) {
            trace_stream = fopen(trace_path, "wt");
            if (trace_stream == nullptr) {
                std::fprintf(
                    stderr,
                    "FRG_LEGACY_STATE_TRACE_FAIL path=%s reason=open\n",
                    trace_path);
                std::exit(74);
            }
        }
        if (!header_written) {
            for (int index = 0; index < N_to_save; ++index) {
                if (std::fprintf(
                        trace_stream,
                        "%sO_vec_%d",
                        index == 0 ? "" : ",",
                        index) < 0) {
                    std::fprintf(
                        stderr,
                        "FRG_LEGACY_STATE_TRACE_FAIL path=%s reason=header_write\n",
                        trace_path);
                    std::exit(74);
                }
            }
            if (std::fputc('\n', trace_stream) == EOF) {
                std::fprintf(
                    stderr,
                    "FRG_LEGACY_STATE_TRACE_FAIL path=%s reason=header_termination\n",
                    trace_path);
                std::exit(74);
            }
            header_written = true;
        }
        for (int index = 0; index < N_to_save; ++index) {
            if (std::fprintf(
                    trace_stream,
                    "%s%.17g",
                    index == 0 ? "" : ",",
                    O_vec[index]) < 0) {
                std::fprintf(
                    stderr,
                    "FRG_LEGACY_STATE_TRACE_FAIL path=%s reason=row_write\n",
                    trace_path);
                std::exit(74);
            }
        }
        if (
            std::fputc('\n', trace_stream) == EOF
            || std::fflush(trace_stream) != 0
        ) {
            std::fprintf(
                stderr,
                "FRG_LEGACY_STATE_TRACE_FAIL path=%s reason=flush\n",
                trace_path);
            std::exit(74);
        }
    }

    if (actuator_trace_enabled) {
        static FILE* actuator_stream = nullptr;
        static bool actuator_header_written = false;
        // Expose the exact terms of the ACTIVE Raj pitch equation without
        // changing the archived source.  PILOT.CPP computes the phase-1/2
        // law as:
        //   delec0 = out_integ_pitch + K_p*du_pitch
        //            - K_w*wzr - out_integ_wz
        // and phases 3/5/6 use the homologous acceleration-loop gains.  The
        // globals below are the values left by that source call.  Keeping the
        // terms separate prevents a final-fin comparison from hiding whether
        // the first divergence came from guidance, filtering, gains, or
        // integrator order.
        const bool legacy_pitch_attitude_loop = s_s == 1 || s_s == 2;
        const bool legacy_pitch_accel_loop =
            s_s == 3 || s_s == 5 || s_s == 6;
        const double pitch_gain_att =
            legacy_pitch_attitude_loop
                ? K_p_integ_teta1
                : (legacy_pitch_accel_loop ? K_p_integ_acc : 0.0);
        const double pitch_gain_rate =
            legacy_pitch_attitude_loop
                ? K_w_pitch1
                : (legacy_pitch_accel_loop ? K_w_pitch : 0.0);
        const double pitch_gain_int =
            legacy_pitch_attitude_loop
                ? K_i_integ_teta
                : (legacy_pitch_accel_loop ? K_i_integ_acc : 0.0);
        const double pitch_rate_term =
            legacy_pitch_attitude_loop
                ? wz_compensate1
                : (legacy_pitch_accel_loop ? wz_compensate : 0.0);
        const double pitch_rate_feedback =
            std::fabs(pitch_gain_rate) > 1.0e-15
                ? pitch_rate_term / pitch_gain_rate
                : 0.0;
        const double pitch_inner_term =
            legacy_pitch_attitude_loop
                ? out_integ_wz
                : ((legacy_pitch_accel_loop && guid_flg == 1)
                       ? out_integ_wz
                       : 0.0);
        const double pitch_attitude_term =
            du_compensate1 - out_integ_pitch;
        // GUIDANCE.cpp:881-883 owns the raw boost pitch command.  AutoPilot
        // mutates du_pitch in place, so reconstruct this source expression
        // explicitly for the early phase instead of mislabelling the clamped
        // value as raw guidance.
        const double pitch_guidance_raw =
            s_s == 1
                ? (t < 1.0
                       ? 0.0
                       : (t < 10.0
                              ? ((tetac - tetam) * (t - 1.0)) / 9.0
                              : tetac - tetam))
                : du_pitch;
        const double pitch_integrand =
            legacy_pitch_attitude_loop
                ? std::fmax(-5.0 * d2r, std::fmin(5.0 * d2r, du_pitch))
                : du_pitch;
        const double pitch_equation_sum =
            out_integ_pitch + pitch_attitude_term - pitch_rate_term -
            pitch_inner_term;
        // Exact Raj yaw equation from PILOT.CPP:907-961.  The source has two
        // executed branches: acceleration feedback (out_integ_yaw/K_p_acc/
        // K_w_yaw) and heading attitude (out_integ_psi/K_p_psi/K_w_psi).
        // `legacy_yaw_guidance_raw_rad` is captured in the temporary SUBSYS
        // clone immediately after Guidance(), before AutoPilot clamps du_yaw.
        const bool legacy_yaw_accel_loop =
            psic_flg == 0 || (psic_flg == 2 && s_s == 1) || s_s > 2;
        const double yaw_gain_att =
            legacy_yaw_accel_loop ? K_p_integ_acc : K_p_integ_psi;
        const double yaw_gain_rate =
            legacy_yaw_accel_loop ? K_w_yaw : K_w_psi;
        const double yaw_gain_int =
            legacy_yaw_accel_loop ? K_i_integ_acc : K_i_integ_psi;
        const double yaw_outer_integrator =
            legacy_yaw_accel_loop ? out_integ_yaw : out_integ_psi;
        const double yaw_attitude_term = yaw_gain_att * du_yaw;
        const double yaw_rate_term =
            legacy_yaw_accel_loop ? wy_compensate : wy_compensate1;
        const double yaw_rate_feedback =
            std::fabs(yaw_gain_rate) > 1.0e-15
                ? yaw_rate_term / yaw_gain_rate
                : 0.0;
        const double yaw_integrand =
            legacy_yaw_accel_loop
                ? du_yaw
                : std::fmax(
                      -in_integ_psi_limit,
                      std::fmin(in_integ_psi_limit, du_yaw));
        const double yaw_equation_sum =
            yaw_outer_integrator + yaw_attitude_term - yaw_rate_term -
            out_integ_wy;
        const double yaw_command_limit = legacy_yaw_accel_loop
            ? (s_s == 3 || s_s == 5
                   ? 5.0 * d2r
                   : (s_s == 6 ? 2.0 * q : 0.0))
            : ((q < 10.0 && pik_q == 0)
                   ? std::fmin(Psi_sat * 0.01, du_psi_limit)
                   : du_psi_limit);
        const double yaw_lateral_gain =
            q < 5.0
                ? 0.0008
                : (q < 55.0 ? 0.0008 + 1.9208e-5 * (q - 5.0)
                            : 0.0017604);
        const double yaw_lateral_limit_g = std::fmin(q / 0.68, 2.3);
        // f6dm273na owns the final force-to-CG transfer, not M_aero:
        //   old body-y moment = mab[1] + xbc*fngb[2].
        // The modern canonical yaw axis is the reflection of old body-y, so
        // the aerodynamic-only decomposition is:
        //   M_yaw = -mab[1] - xbc*fab[2].
        // Emit both terms from the executed source state.  Comparing modern
        // post-transfer M_yaw with -mab[1] alone falsely reports the transfer
        // itself as a plant defect.
        static constexpr const char* kColumns[] = {
            "time_s", "phase", "altitude_m", "position_x_m", "position_y_m",
            "position_z_m", "velocity_x_mps", "velocity_y_mps",
            "velocity_z_mps", "roll_deg", "yaw_deg", "pitch_deg",
            "roll_rate_rad_s", "yaw_rate_rad_s", "pitch_rate_rad_s",
            "accel_body_x_mps2", "accel_body_y_mps2",
            "accel_body_z_mps2", "dynamic_pressure_native",
            "control_q_native_n_cm2", "vertical_velocity_up_mps", "mach",
            "density_kg_m3", "pressure_pa", "sound_speed_m_s",
            "dynamic_viscosity_pa_s", "air_velocity_old_x_mps",
            "air_velocity_old_y_mps", "air_velocity_old_z_mps", "motor_on",
            "mass_kg", "thrust_n", "pitch_inertia_kg_m2", "cg_x_m",
            "roll_command_deg", "yaw_command_deg",
            "pitch_command_deg", "fin_command_1_deg",
            "fin_command_2_deg", "fin_command_3_deg",
            "fin_command_4_deg", "fin_delayed_1_deg",
            "fin_delayed_2_deg", "fin_delayed_3_deg",
            "fin_delayed_4_deg", "fin_actual_1_deg",
            "fin_actual_2_deg", "fin_actual_3_deg",
            "fin_actual_4_deg", "fin_velocity_1_dps",
            "fin_velocity_2_dps", "fin_velocity_3_dps",
            "fin_velocity_4_dps", "aero_force_x_n", "aero_force_y_n",
            "aero_force_z_n", "aero_moment_x_nm", "aero_moment_y_nm",
            "aero_moment_z_nm", "pitch_reference_deg",
            "yaw_accel_reference_g", "pitch_accel_reference_g",
            "yaw_accel_feedback_g", "pitch_accel_feedback_g",
            "roll_law_output", "pitch_law_output", "yaw_law_output",
            "fifo_tap", "separation_flag", "stop_control_flag",
            "alpha_deg", "virtual_pitch_deflection_deg",
            "cm_static", "cm_control", "cm_pitch_damping",
            "cm_total", "pitch_coefficient_moment_nm",
            "cn_static", "cn_control", "cn_pitch_damping", "cn_total",
            "pitch_axial_lever_moment_nm", "torqc_nm_per_coefficient",
            "pitch_axial_lever_arm_m", "pitch_aero_reference_arm_m",
            "pitch_aero_reference_transfer_cm",
            "pitch_aero_reference_transfer_moment_nm",
            "pitch_effective_aero_moment_nm",
            "pitch_total_reference_transfer_moment_nm",
            "pitch_effective_total_moment_nm",
            "yaw_coefficient_moment_nm",
            "yaw_aero_reference_arm_m",
            "yaw_aero_reference_transfer_moment_nm",
            "yaw_effective_aero_moment_nm",
            "pitch_guidance_raw_rad", "pitch_command_applied_rad",
            "pitch_integrand_applied_rad", "pitch_rate_filter_body_z_rad_s",
            "pitch_rate_feedback_rad_s", "pitch_gain_att",
            "pitch_gain_rate", "pitch_gain_int",
            "pitch_outer_integrator_rad", "pitch_attitude_term_rad",
            "pitch_rate_term_rad", "pitch_inner_integrator_term_rad",
            "pitch_output_pre_rotation_rad", "pitch_equation_sum_rad",
            "pitch_equation_residual_rad", "pitch_command_limit_rad",
            "yaw_guidance_raw_rad", "yaw_command_applied_rad",
            "yaw_integrand_applied_rad", "yaw_rate_filter_body_y_rad_s",
            "yaw_rate_feedback_rad_s", "yaw_gain_att", "yaw_gain_rate",
            "yaw_gain_int", "yaw_outer_integrator_rad",
            "yaw_attitude_term_rad", "yaw_rate_term_rad",
            "yaw_inner_integrator_term_rad",
            "yaw_output_pre_rotation_rad", "yaw_equation_sum_rad",
            "yaw_equation_residual_rad", "yaw_command_limit_rad",
            "yaw_acceleration_loop_active",
            "yaw_lateral_pos_cmd_m", "yaw_lateral_vel_cmd_mps",
            "yaw_lateral_pos_measured_m", "yaw_lateral_vel_measured_mps",
            "yaw_lateral_pos_error_m", "yaw_lateral_vel_error_mps",
            "yaw_lateral_vel_error_weighted_m", "yaw_lateral_gain",
            "yaw_lateral_limit_g", "yaw_lateral_accel_reference_g",
            "yaw_lateral_feedback_at_guidance_g",
            "pressure_peak_latched",
        };
        const double row[] = {
            t, static_cast<double>(s_s), Hme, rmf[0], rmf[1], rmf[2],
            vmf[0], vmf[1], vmf[2], phim * r2d, psim * r2d,
            tetam * r2d, y[6], y[7], y[8], accb[0], accb[1],
            accb[2], dynpres, q, Vym, mach, dens, press, sound_speed, rmu,
            vbwb[0], vbwb[1], vbwb[2], motor1_state == 1 ? 1.0 : 0.0,
            mass, thr, iyy, xbc, delac * r2d,
            delrc * r2d, delec * r2d, delc1 * r2d, delc2 * r2d,
            delc3 * r2d,
            delc4 * r2d, stk1[dley_servo] * r2d,
            stk2[dley_servo] * r2d, stk3[dley_servo] * r2d,
            stk4[dley_servo] * r2d, y[30] * r2d, y[31] * r2d,
            y[32] * r2d, y[33] * r2d, y[24] * r2d, y[25] * r2d,
            y[26] * r2d, y[27] * r2d, fab[0], fab[1], fab[2],
            mab[0], mab[1], mab[2], tetac * r2d, ayc, ac_pitch,
            Azb_filter, Ayb_filter, du_roll, du_pitch, du_yaw,
            static_cast<double>(dley_servo), static_cast<double>(sepflg),
            static_cast<double>(StopCtrlCmd), alfa, dele, cma, cmde,
            cm - cma - cmde, cm, torqc * cm,
            cna, cnde, cy - cna - cnde, cy,
            -fab[0] * xcg_y,
            torqc, xcg_y, xbc,
            torqc != 0.0 ? (-xbc * fab[1]) / torqc : 0.0,
            -xbc * fab[1], mab[2] - xbc * fab[1],
            -xbc * fngb[1], mab[2] + mtb[2] - xbc * fngb[1],
            -mab[1], xbc, -xbc * fab[2], -mab[1] - xbc * fab[2],
            pitch_guidance_raw, du_pitch, pitch_integrand, Wz_filter,
            pitch_rate_feedback, pitch_gain_att, pitch_gain_rate,
            pitch_gain_int, out_integ_pitch, pitch_attitude_term,
            pitch_rate_term, pitch_inner_term, delec0, pitch_equation_sum,
            delec0 - pitch_equation_sum,
            legacy_pitch_attitude_loop
                ? ((q < 10.0 && pik_q == 0) ? 0.1 * Teta_sat : Teta_sat)
                : (legacy_pitch_accel_loop && s_s != 6
                       ? 5.0 * d2r
                       : du_pitch_limit),
            legacy_yaw_guidance_raw_rad, du_yaw, yaw_integrand, Wy_filter,
            yaw_rate_feedback, yaw_gain_att, yaw_gain_rate, yaw_gain_int,
            yaw_outer_integrator, yaw_attitude_term, yaw_rate_term,
            out_integ_wy, delrc0, yaw_equation_sum,
            delrc0 - yaw_equation_sum,
            yaw_command_limit,
            legacy_yaw_accel_loop ? 1.0 : 0.0,
            zm_c, vzm_c, Zm, Vzm, z_err, vz_err / 20.0, vz_err,
            yaw_lateral_gain, yaw_lateral_limit_g,
            legacy_yaw_guidance_accel_reference_g,
            legacy_yaw_guidance_feedback_g,
            static_cast<double>(pik_q),
        };
        static_assert(
            std::size(kColumns) == std::size(row),
            "legacy actuator trace columns must match values");

        if (actuator_stream == nullptr) {
            actuator_stream = fopen(actuator_trace_path, "wt");
            if (actuator_stream == nullptr) {
                std::fprintf(
                    stderr,
                    "FRG_LEGACY_ACTUATOR_TRACE_FAIL path=%s reason=open\n",
                    actuator_trace_path);
                std::exit(74);
            }
        }
        if (!actuator_header_written) {
            for (std::size_t index = 0; index < std::size(kColumns); ++index) {
                if (std::fprintf(
                        actuator_stream,
                        "%s%s",
                        index == 0 ? "" : ",",
                        kColumns[index]) < 0) {
                    std::fprintf(
                        stderr,
                        "FRG_LEGACY_ACTUATOR_TRACE_FAIL path=%s "
                        "reason=header_write\n",
                        actuator_trace_path);
                    std::exit(74);
                }
            }
            if (std::fputc('\n', actuator_stream) == EOF) {
                std::fprintf(
                    stderr,
                    "FRG_LEGACY_ACTUATOR_TRACE_FAIL path=%s "
                    "reason=header_termination\n",
                    actuator_trace_path);
                std::exit(74);
            }
            actuator_header_written = true;
        }
        for (std::size_t index = 0; index < std::size(row); ++index) {
            if (std::fprintf(
                    actuator_stream,
                    "%s%.17g",
                    index == 0 ? "" : ",",
                    row[index]) < 0) {
                std::fprintf(
                    stderr,
                    "FRG_LEGACY_ACTUATOR_TRACE_FAIL path=%s reason=row_write\n",
                    actuator_trace_path);
                std::exit(74);
            }
        }
        if (
            std::fputc('\n', actuator_stream) == EOF
            || std::fflush(actuator_stream) != 0
        ) {
            std::fprintf(
                stderr,
                "FRG_LEGACY_ACTUATOR_TRACE_FAIL path=%s reason=flush\n",
                actuator_trace_path);
            std::exit(74);
        }
    }
}
void PrintData() {}
void getActions(int) {}
void MakeZero2() {}

namespace {
bool parse_index(const char* text, int* value) {
    char* end = nullptr;
    errno = 0;
    const long parsed = std::strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || parsed < 0 || parsed > INT_MAX) {
        return false;
    }
    *value = static_cast<int>(parsed);
    return true;
}

bool parse_gain(const char* text, double* value) {
    char* end = nullptr;
    errno = 0;
    const double parsed = std::strtod(text, &end);
    constexpr double kOldActionMinimum = 1.0e-5;
    constexpr double kOldActionMaximum = 10.0;
    if (
        errno != 0 || end == text || *end != '\0' || !std::isfinite(parsed)
        || parsed < kOldActionMinimum || parsed > kOldActionMaximum
    ) {
        return false;
    }
    *value = parsed;
    return true;
}

bool parse_angle_offset(const char* text, double* value) {
    char* end = nullptr;
    errno = 0;
    const double parsed = std::strtod(text, &end);
    constexpr double kMaximumAbsoluteOffsetDeg = 1.0;
    if (
        errno != 0 || end == text || *end != '\0' || !std::isfinite(parsed)
        || std::fabs(parsed) > kMaximumAbsoluteOffsetDeg
    ) {
        return false;
    }
    *value = parsed;
    return true;
}

bool parse_aimpoint_bias(const char* text, double* value) {
    char* end = nullptr;
    errno = 0;
    const double parsed = std::strtod(text, &end);
    constexpr double kMaximumAbsoluteBiasM = 100.0;
    if (
        errno != 0 || end == text || *end != '\0' || !std::isfinite(parsed)
        || std::fabs(parsed) > kMaximumAbsoluteBiasM
    ) {
        return false;
    }
    *value = parsed;
    return true;
}

bool require_files(const char* phase, const char* const* files, std::size_t count) {
    bool present = true;
    for (std::size_t index = 0; index < count; ++index) {
        if (!std::filesystem::is_regular_file(files[index])) {
            std::fprintf(
                stderr,
                "FRG_SYNTHETIC_PHASE_BLOCKED phase=%s missing=%s\n",
                phase,
                files[index]);
            present = false;
        }
    }
    return present;
}

void print_result(int choice, int launch, int target, int tuning) {
    const double* reported_target = legacy_true_target_valid ? legacy_true_target_m : rtf;
    const double* reported_impact =
        legacy_interpolated_impact_valid ? legacy_interpolated_impact_m : rmf;
    const double reported_time =
        legacy_interpolated_impact_valid ? legacy_interpolated_impact_time_s : t;
    std::printf(
        "LEGACY_PHASE_RESULT choice=%d launch=%d target=%d tuning=%d "
        "time_s=%.9f range_m=%.9f target_azimuth_deg=%.9f "
        "launch_elevation_deg=%.9f aiming_deg=%.9f teta0_deg=%.9f "
        "rmf=(%.9f,%.9f,%.9f) rtf=(%.9f,%.9f,%.9f)\n",
        choice,
        launch,
        target,
        tuning,
        reported_time,
        Range,
        At * r2d,
        Teta_launch * r2d,
        Aiming_Angle * r2d,
        Teta0,
        reported_impact[0],
        reported_impact[1],
        reported_impact[2],
        reported_target[0],
        reported_target[1],
        reported_target[2]);
    if (legacy_true_target_valid) {
        std::printf(
            "LEGACY_AIMPOINT_COMMAND bias_m=(%.9f,%.9f,%.9f) "
            "commanded_rtf=(%.9f,%.9f,%.9f)\n",
            legacy_aimpoint_bias_m[0],
            legacy_aimpoint_bias_m[1],
            legacy_aimpoint_bias_m[2],
            rtf[0],
            rtf[1],
            rtf[2]);
    }
}
}  // namespace

int main(int argc, char** argv) {
    if (argc != 5 && argc != 8 && argc != 9 && argc != 10 && argc != 13) {
        std::fprintf(
            stderr,
            "usage: %s CHOICE LAUNCH_INDEX TARGET_INDEX TUNING_FLAG "
            "[KW_PITCH KI_ACCEL KP_ACCEL [AIMING_OFFSET_DEG "
            "[LAUNCH_ELEVATION_OFFSET_DEG [AIMPOINT_BIAS_X_M "
            "AIMPOINT_BIAS_Y_M AIMPOINT_BIAS_Z_M]]]]\n",
            argv[0]);
        return 64;
    }
    int choice_value = 0;
    int tuning_value = 0;
    if (
        !parse_index(argv[1], &choice_value)
        || !parse_index(argv[2], &launp0)
        || !parse_index(argv[3], &TrgtCnt0)
        || !parse_index(argv[4], &tuning_value)
        || (choice_value != 3 && choice_value != 4 && choice_value != 5)
        || (tuning_value != 0 && tuning_value != 1)
    ) {
        std::fprintf(stderr, "choice must be 3, 4, or 5; tuning must be 0 or 1\n");
        return 64;
    }
    if (
        (tuning_value == 0 && argc != 5)
        || (tuning_value == 1 && argc != 8 && argc != 9 && argc != 10 && argc != 13)
    ) {
        std::fprintf(stderr, "three old-system gains and optional old angle offsets are allowed only in tuning mode\n");
        return 64;
    }
    if (tuning_value == 1 && argc >= 9 && !parse_angle_offset(argv[8], &legacy_aiming_offset_deg)) {
        std::fprintf(stderr, "old-system aiming offset must be finite and within [-1, 1] degrees\n");
        return 64;
    }
    if (
        tuning_value == 1 && argc >= 10
        && !parse_angle_offset(argv[9], &legacy_launch_elevation_offset_deg)
    ) {
        std::fprintf(stderr, "old-system launch-elevation offset must be finite and within [-1, 1] degrees\n");
        return 64;
    }
    if (
        tuning_value == 1 && argc == 13
        && (!parse_aimpoint_bias(argv[10], &legacy_aimpoint_bias_m[0])
            || !parse_aimpoint_bias(argv[11], &legacy_aimpoint_bias_m[1])
            || !parse_aimpoint_bias(argv[12], &legacy_aimpoint_bias_m[2]))
    ) {
        std::fprintf(stderr, "old-system aimpoint bias must be finite and within [-100, 100] metres\n");
        return 64;
    }
    if (
        tuning_value == 1
        && (!parse_gain(argv[5], &legacy_tuning_gains[0])
            || !parse_gain(argv[6], &legacy_tuning_gains[1])
            || !parse_gain(argv[7], &legacy_tuning_gains[2]))
    ) {
        std::fprintf(stderr, "old-system gains must be finite and within [1e-5, 10]\n");
        return 64;
    }

    constexpr const char* kBaseInputs[] = {
        "target3.dat", "launchp.dat", "char.dat", "laun.dat", "error.dat",
        "tr1300.dat", "tr1300w.dat",
    };
    if (!require_files("base", kBaseInputs, std::size(kBaseInputs))) {
        return 66;
    }
    constexpr const char* kGeneratedInputs[] = {
        "tetac.dat", "psic.dat", "zm.dat", "position.dat",
        "guidance.dat", "sl1.dat", "BurnOutVelocity.dat",
    };
    if (choice_value == 5 && !require_files("closed_loop", kGeneratedInputs, std::size(kGeneratedInputs))) {
        return 66;
    }
    if (choice_value == 4) {
        constexpr const char* kBallisticInputs[] = {"tetac.dat"};
        if (!require_files("ballistic", kBallisticInputs, std::size(kBallisticInputs))) {
            return 66;
        }
    }

    launp = launp0;
    nchoice = choice_value;
    nchoice2 = choice_value;
    noise = 0;
    multi_trgts = 0;
    MakeZero();
    nchoice = choice_value;
    nchoice2 = choice_value;
    launp = launp0;
    rocket = !flg_c;
    pid_tune = tuning_value;
    tune_stg = 6;
    chnl = 2;
    tfinal = static_cast<double>(pid_tf);
    if (choice_value == 5) {
        std::strcpy(def0, "./char.dat");
        std::strcpy(def1, "./laun.dat");
        std::strcpy(def2, "./error.dat");
    }
    main1();
    if (tuning_value == 1) {
        std::printf(
            "LEGACY_TUNING_INPUT stage=6 channel=2 kw_pitch=%.9f "
            "ki_accel=%.9f kp_accel=%.9f aiming_offset_deg=%.9f "
            "launch_elevation_offset_deg=%.9f aimpoint_bias_m=(%.9f,%.9f,%.9f)\n",
            legacy_tuning_gains[0],
            legacy_tuning_gains[1],
            legacy_tuning_gains[2],
            legacy_aiming_offset_deg,
            legacy_launch_elevation_offset_deg,
            legacy_aimpoint_bias_m[0],
            legacy_aimpoint_bias_m[1],
            legacy_aimpoint_bias_m[2]);
    }
    print_result(choice_value, launp0, TrgtCnt0, tuning_value);
    return 0;
}
