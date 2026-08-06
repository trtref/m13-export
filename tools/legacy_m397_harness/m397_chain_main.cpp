// Headless Linux driver for the archived M397 legacy simulator
// ("simulator_2 - mex 397_v3.1").  It compiles the legacy single-translation-
// unit `mex_sim.h` closure without MATLAB/MEX and without the Windows Forms
// front end, then runs the legacy guidance/ballistic/closed-loop chain.
//
// The archived tree is NEVER edited or executed in place: callers stage a copy
// and run from that copy so generated .dat files cannot overwrite the archived
// evidence.  This mirrors tools/legacy_trace_harness/ for the raj vehicle.
//
// Chain semantics recovered from M273N.CPP::main1 and mex_sim.CPP:
//   nchoice=3  guidance parameter calculation -> writes tetac.dat, psic.dat,
//              zm.dat, position.dat, sl1.dat,
//              BurnOutVelocity.dat and rewrites laun.dat with the solved Teta0
//   nchoice=4  ballistic parameter calculation (consumes tetac.dat, writes
//              guidance.dat)
//   nchoice=5  closed-loop simulation (consumes the nchoice=3 products)

#include <cerrno>
#include <climits>
#include <algorithm>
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
std::unordered_set<FILE*> legacy_retired_files;

// The legacy readers close the same FILE* more than once and reopen streams
// across repeated simulate() phases.  MSVCRT tolerated that; glibc aborts.
FILE* legacy_fopen(const char* path, const char* mode) {
    if (path == nullptr || mode == nullptr) {
        std::fprintf(stderr, "M397_IO_REJECT null_path_or_mode\n");
        return nullptr;
    }
    std::string normalized(path);
    std::replace(normalized.begin(), normalized.end(), '\\', '/');
    const std::filesystem::path candidate(normalized);
    if (candidate.is_absolute()) {
        std::fprintf(stderr, "M397_IO_REJECT absolute_path=%s\n", path);
        return nullptr;
    }
    for (const auto& component : candidate) {
        if (component == "..") {
            std::fprintf(stderr, "M397_IO_REJECT parent_escape=%s\n", path);
            return nullptr;
        }
    }
    FILE* stream = std::fopen(normalized.c_str(), mode);
    if (stream == nullptr) {
        // Loud, not silent: the legacy code never checks fopen() and would
        // otherwise fault inside fscanf() with a null stream.
        std::fprintf(
            stderr, "M397_IO_FAIL path=%s normalized=%s mode=%s\n", path, normalized.c_str(), mode);
        return nullptr;
    }
    legacy_open_files.insert(stream);
    return stream;
}

// The archived sources close a stream and then keep writing to it.  Concretely
// M273N.CPP:1345-1352 opens tetac/psic/zm, runs simulate(), closes all three,
// and then calls Guidance_parameter() with `f_flag` still 1 -- so SUBSYS.CPP
// om273na():783 keeps calling fprintf(m_z, ...) on the closed stream for every
// convergence iteration.  MSVCRT clears the FILE flags on close, so those
// writes were silently discarded and the file kept the content flushed by the
// first simulate().  glibc frees the FILE object, so the same code faults.
//
// `freopen` to /dev/null reproduces the MSVCRT-observed behaviour exactly: the
// real file is flushed and its descriptor released, the FILE* stays valid, and
// every later write is discarded instead of faulting.  No legacy source is
// edited and no simulation value changes -- only the fate of writes that
// Windows already threw away.
int legacy_fclose(FILE* stream) {
    if (stream == nullptr) {
        return EOF;
    }
    const auto found = legacy_open_files.find(stream);
    if (found == legacy_open_files.end()) {
        // Repeated close of an already-retired stream: MSVCRT tolerated it.
        return 0;
    }
    legacy_open_files.erase(found);
    std::fflush(stream);
    if (std::freopen("/dev/null", "w", stream) == nullptr) {
        std::fprintf(stderr, "M397_IO_RETIRE_FAIL\n");
        return EOF;
    }
    legacy_retired_files.insert(stream);
    return 0;
}
}  // namespace

#define fopen legacy_fopen
#define fclose legacy_fclose

#include "mex_sim.h"

// Globals and stubs normally owned by mex_sim.CPP (the MATLAB MEX entry point,
// which is excluded here because it pulls in <direct.h> and the MEX ABI).
FILE* err_file = nullptr;
FILE* sourceFile = nullptr;
int pid_ts = 0;
int pid_tf = 1000;
int tune_stg = 1;
int pid_tune = 0;
int print = 0;
int chnl = 2;
int noise_typ = 0;
int flg_c = 1;
int n_inp = 0;
int ng = 3;
int fp = 0;
double zero_gain[3] = {1.0, 1.0, 1.0};
double* gains = zero_gain;
double* inp = nullptr;
int ColNo = 1;
int RowNo = 1;
char* ChnlName = nullptr;
char synthetic_folder[] = ".";
char* FoP = synthetic_folder;
char* FiP = synthetic_folder;
int nR = 0;
int tnR = 0;
int tnR2 = 0;
float* errMatrix = nullptr;
float* tele = nullptr;
float* tele2 = nullptr;
int err_frq = 20;
int pls_frq = 100;
int Nvar2 = 0;
int t2_ct = 0;
int R_cnt = 0;
int nchoice2 = 3;
int sim_mod = 0;
int act_mod = 0;
int stop = 0;

void RecordLegacyTraceProbe() {
    static FILE* trace = nullptr;
    if (trace == nullptr) {
        trace = legacy_fopen("legacy_trace_probe.csv", "w");
        if (trace != nullptr) {
            std::fprintf(
                trace,
                "t_s,s_s,guid_flg,hgv_flg,m_flag,f_flag,vm_mps,rmf_x_m,rmf_y_m,"
                "rmf_z_m,vmf_x_mps,vmf_y_mps,vmf_z_mps,tetam_deg,psim_deg,"
                "du_pitch_rad,du_yaw_rad,alfa_deg,betta_deg,q_legacy,delec_rad,"
                "delrc_rad,azb_filter_g,ayb_filter_g\n");
        }
    }
    if (trace != nullptr) {
        std::fprintf(
            trace,
            "%.9f,%d,%d,%d,%d,%d,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,"
            "%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,"
            "%.12g\n",
            t,
            s_s,
            guid_flg,
            hgv_flg,
            m_flag,
            f_flag,
            vm,
            rmf[0],
            rmf[1],
            rmf[2],
            vmf[0],
            vmf[1],
            vmf[2],
            tetam * r2d,
            psim * r2d,
            du_pitch,
            du_yaw,
            alfa,
            betta,
            q,
            delec,
            delrc,
            Azb_filter,
            Ayb_filter);
        std::fflush(trace);
    }
}
void PrintOutput() { RecordLegacyTraceProbe(); }
void PrintOutput2() { RecordLegacyTraceProbe(); }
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

bool require_files(const char* phase, const char* const* files, std::size_t count) {
    bool present = true;
    for (std::size_t index = 0; index < count; ++index) {
        if (!std::filesystem::is_regular_file(files[index])) {
            std::fprintf(
                stderr, "M397_PHASE_BLOCKED phase=%s missing=%s\n", phase, files[index]);
            present = false;
        }
    }
    return present;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc != 4 && argc != 5) {
        std::fprintf(
            stderr, "usage: %s CHOICE LAUNCH_INDEX TARGET_INDEX [HGV_FLAG]\n", argv[0]);
        return 64;
    }
    int choice_value = 0;
    int hgv_value = hgv_flg;
    if (!parse_index(argv[1], &choice_value)
        || !parse_index(argv[2], &launp0)
        || !parse_index(argv[3], &TrgtCnt0)
        || (choice_value != 3 && choice_value != 4 && choice_value != 5)) {
        std::fprintf(stderr, "choice must be 3, 4 or 5; indices must be non-negative\n");
        return 64;
    }
    // `hgv_flg` selects the archived HL* (glide) lane instead of the BL*
    // (ballistic) lane.  It is a plain global in M273N.CPP, so the lane is
    // selected here rather than by patching the archived source.
    if (argc == 5 && (!parse_index(argv[4], &hgv_value) || hgv_value > 1)) {
        std::fprintf(stderr, "hgv flag must be 0 or 1\n");
        return 64;
    }

    // Initilize_sim() reads these without checking fopen().  Refuse up front so
    // a missing historical input is loud rather than a SIGSEGV inside fscanf().
    constexpr const char* kBaseInputs[] = {
        "target3.dat", "launchp.dat", "char.dat", "laun.dat", "error.dat",
    };
    if (!require_files("base", kBaseInputs, std::size(kBaseInputs))) {
        return 66;
    }
    constexpr const char* kGeneratedInputs[] = {
        "tetac.dat", "psic.dat", "zm.dat", "position.dat",
        "sl1.dat", "BurnOutVelocity.dat",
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
    hgv_flg = hgv_value;
    MakeZero();
    // MakeZero() resets several of the mode flags; restore the requested chain
    // phase afterwards exactly like the archived MEX entry point does.
    nchoice = choice_value;
    nchoice2 = choice_value;
    launp = launp0;
    hgv_flg = hgv_value;
    tfinal = static_cast<double>(pid_tf);

    main1();

    std::printf(
        "M397_PHASE_RESULT choice=%d launch=%d target=%d hgv=%d "
        "time_s=%.9f range_m=%.9f target_azimuth_deg=%.9f "
        "launch_elevation_deg=%.9f aiming_deg=%.9f teta0_deg=%.9f "
        "rmf=(%.9f,%.9f,%.9f) rtf=(%.9f,%.9f,%.9f)\n",
        choice_value,
        launp0,
        TrgtCnt0,
        hgv_value,
        t,
        Range,
        At * r2d,
        Teta_launch * r2d,
        Aiming_Angle * r2d,
        Teta0,
        rmf[0],
        rmf[1],
        rmf[2],
        rtf[0],
        rtf[1],
        rtf[2]);
    // Staging timeline actually executed by GUIDANCE.cpp:1013-1055
    // (StopCtrlCmd -> +0.03 s BeltCmd -> +0.05 s PushCmd -> sepflg=1).
    // Reported so the catalog separation values are measured, not inferred.
    std::printf(
        "M397_STAGING t_stop_ctrl=%.9f t_belt=%.9f t_push=%.9f t_sep=%.9f "
        "t_ign2=%.9f t_burn1=%.9f sepflg=%d\n",
        t_StopCtrlCmd,
        t_BeltCmd,
        t_PushCmd,
        t_sep,
        t_ign2,
        t_burn1,
        sepflg);
    return 0;
}
