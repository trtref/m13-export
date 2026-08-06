#!/usr/bin/env bash
# Reproducible driver for the archived M397 legacy simulator
# ("simulator_2 - mex 397_v3.1").
#
# The archived tree is treated as read-only evidence: this script stages a
# fresh copy under a scratch root, creates the Linux case-compatibility
# aliases, compiles the headless harness, and runs the legacy chain there.
#
# laun.dat is BOTH an input and an output of the legacy chain (M273N.CPP
# rewrites rows 7..11 with the converged Range/At/Aiming_Angle/Teta_launch/
# Teta0).  A run is therefore only reproducible from a pristine laun.dat, so
# the seed copy is restored on every invocation.
#
# usage: run_m397_legacy.sh CHOICE LAUNCH TARGET [HGV_FLAG] [OUT_DIR]
set -euo pipefail

CHOICE="${1:?choice (3|4|5)}"
LAUNCH="${2:?launch index}"
TARGET="${3:?target index}"
HGV="${4:-0}"
OUT_DIR="${5:-}"

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ARCHIVE="$REPO/simulator_2 - mex 397_v3.1"
SEEDS="$REPO/data/reference_oracles/raj_v4_reproduced_20260731_v2/inputs"
SHIMS="$REPO/tools/legacy_trace_harness/include"
HARNESS="$REPO/tools/legacy_m397_harness/m397_chain_main.cpp"
WORK="${M397_WORK_DIR:-${TMPDIR:-/tmp}/m397_legacy}"

CASE_ALIASES=(
  "m273n.h:M273N.H" "MAT_DEF.H:MAT_DEF.h" "guidance.h:GUIDANCE.H" "ACC_V8.h:ACC_V8.H"
  "MAT_DEF.CPP:MAT_DEF.cpp" "MAT_MUL.CPP:MAT_MUL.cpp" "MAT_SUM.CPP:MAT_SUM.cpp"
  "MAT_TRAN.CPP:MAT_TRAN.cpp" "GUIDANCE.CPP:GUIDANCE.cpp" "aplt.CPP:aplt.cpp"
  "data.CPP:data.cpp" "PMOTOR.dat:PMOTOR.DAT" "CAMOTOR.dat:CAMOTOR.DAT"
  "k_acc8.dat:K_ACC8.DAT" "cep.dat:CEP.DAT" "ercep.dat:ERCEP.DAT"
  "input_tf.dat:INPUT_TF.DAT" "atmo.bin:ATMO.BIN"
)

stage_tree() {
  rm -rf "$WORK"
  mkdir -p "$WORK"
  cp -a "$ARCHIVE"/*.CPP "$ARCHIVE"/*.cpp "$ARCHIVE"/*.H "$ARCHIVE"/*.h "$WORK"/
  cp -a "$ARCHIVE"/*.dat "$ARCHIVE"/*.DAT "$ARCHIVE"/*.txt "$ARCHIVE"/*.TXT "$WORK"/ 2>/dev/null || true
  cp -a "$ARCHIVE"/ATMO.BIN "$WORK"/ 2>/dev/null || true
  cd "$WORK"
  for pair in "${CASE_ALIASES[@]}"; do
    a="${pair%%:*}"; t="${pair##*:}"
    [ -f "$t" ] && [ ! -e "$a" ] && ln -s "$t" "$a"
  done
  # Runtime inputs the archived root does not carry.  target3.dat/char.dat/
  # error.dat come from the archived case folders (identical across cases);
  # launchp.dat and the laun.dat seed only exist in the raj reproduction
  # bundle and carry the same 35-row launch-data table.
  cp -f "$ARCHIVE/HL2T16/target3.dat" "$ARCHIVE/HL2T16/char.dat" "$ARCHIVE/HL2T16/error.dat" .
  cp -f "$SEEDS/launchp.dat" "$SEEDS/laun.dat" .
  chmod u+w laun.dat target3.dat char.dat error.dat launchp.dat
}

if [ ! -x "$WORK/m397_chain" ] || [ "${M397_FORCE_RESTAGE:-0}" = "1" ]; then
  stage_tree
  g++ -std=c++17 -O0 -g0 -fno-fast-math -ffp-contract=off -w -fpermissive \
      -I"$WORK" -I"$SHIMS" -o "$WORK/m397_chain" "$HARNESS"
fi

cd "$WORK"
# Restore the pristine launch-data seed: the previous run rewrote it.
cp -f "$SEEDS/laun.dat" laun.dat
chmod u+w laun.dat

./m397_chain "$CHOICE" "$LAUNCH" "$TARGET" "$HGV" | tail -2

if [ -n "$OUT_DIR" ]; then
  mkdir -p "$OUT_DIR"
  for f in tetac.dat psic.dat zm.dat position.dat guidance.dat sl1.dat \
           BurnOutVelocity.dat laun.dat legacy_trace_probe.csv; do
    [ -f "$f" ] && cp -f "$f" "$OUT_DIR/"
  done
  echo "captured -> $OUT_DIR"
fi
