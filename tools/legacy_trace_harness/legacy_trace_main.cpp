#include <cstdio>
#include <cstdlib>
#include <cerrno>
#include <climits>
#include <filesystem>
#include <unordered_set>

namespace {
std::unordered_set<FILE*> legacy_open_files;

FILE* legacy_fopen(const char* path, const char* mode) {
    FILE* stream = std::fopen(path, mode);
    if (stream != nullptr) {
        legacy_open_files.insert(stream);
    }
    return stream;
}

int legacy_fclose(FILE* stream) {
    if (stream == nullptr) {
        return EOF;
    }
    const auto found = legacy_open_files.find(stream);
    if (found == legacy_open_files.end()) {
        // Several legacy readers and repeated simulate() phases close the same
        // FILE* twice.  MSVCRT tolerated that undefined behavior; glibc aborts.
        return 0;
    }
    legacy_open_files.erase(found);
    return std::fclose(stream);
}
}  // namespace

#define fopen legacy_fopen
#define fclose legacy_fclose

#include "mex_sim.h"

// Globals normally owned by mex_sim.CPP.  The trajectory-generation sources
// reference only this small subset when main1() executes nchoice=3.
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
int ng = 1;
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
double zero_gain = 0.0;
double* gains = &zero_gain;
float* errMatrix = nullptr;
float* tele = nullptr;
float* tele2 = nullptr;
char* FoP = nullptr;

void PrintOutput() {}
void PrintOutput2() {}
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

bool runtime_inputs_present() {
    // Initilize_sim() reads both streams without checking fopen().  Refuse the
    // unsafe call here so a missing historical input is loud, not SIGSEGV.
    constexpr const char* kRequiredInputs[] = {"target3.dat", "launchp.dat"};
    bool present = true;
    for (const char* path : kRequiredInputs) {
        if (!std::filesystem::is_regular_file(path)) {
            std::fprintf(stderr, "FRG_DIAGNOSTIC_BLOCKED missing_runtime_input=%s\n", path);
            present = false;
        }
    }
    return present;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc != 3) {
        std::fprintf(stderr, "usage: %s LAUNCH_INDEX TARGET_INDEX\n", argv[0]);
        return 64;
    }

    if (!parse_index(argv[1], &launp0) || !parse_index(argv[2], &TrgtCnt0)) {
        std::fprintf(stderr, "launch and target indices must be non-negative integers\n");
        return 64;
    }
    if (!runtime_inputs_present()) {
        return 66;
    }
    launp = launp0;
    nchoice = 3;
    nchoice2 = 3;
    noise = 0;
    multi_trgts = 0;
    MakeZero();
    main1();

    std::printf(
        "LEGACY_FINAL launch=%d target=%d Range=%.9f At_deg=%.9f "
        "Teta_launch_deg=%.9f Aim_deg=%.9f Teta0_deg=%.9f "
        "rmf=(%.9f,%.9f,%.9f) rtf=(%.9f,%.9f,%.9f)\n",
        launp0,
        TrgtCnt0,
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
    return 0;
}
