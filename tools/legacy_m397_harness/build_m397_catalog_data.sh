#!/usr/bin/env bash
# Regenerate every M397 catalog data file from the archived legacy decks.
#
# Source of truth: "simulator_2 - mex 397_v3.1" (read-only archive).  Every
# output is produced by a committed converter so the catalog is reproducible
# and no coefficient is hand-typed.
#
#   --write   regenerate the CSVs
#   --check   fail if any CSV drifted from its legacy source
set -euo pipefail

MODE="${1:---check}"
case "$MODE" in
  --write|--check) ;;
  *) echo "usage: $0 [--write|--check]" >&2; exit 64 ;;
esac

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO/simulator_2 - mex 397_v3.1"
DST="$REPO/web/public/data/rocket_models/rocket_canard_warhead_mex397/stages"
cd "$REPO"

# Stage-1 propellant consumed by the legacy burn law: m_fuel + m_liner
# (SUBSYS.CPP mass block: m_fuel 408.02 kg, m_liner 6 kg).  M_char()
# interpolates the full->empty mass on impulse fraction, so the mass the curve
# must account for is the full-minus-empty difference 617.7015 - 203.6815.
BOOSTER_CONSUMED_MASS_KG=414.02

run() { echo "  $*"; "$@"; }

echo "== booster (legacy stage 1, suffix 'm') =="
run python3 tools/convert_legacy_primary_aero.py \
    --source "$SRC/RAJEH_AERO_S1.dat" --output "$DST/booster/aero_coeffs.csv" \
    --kind primary "$MODE"
run python3 tools/convert_legacy_primary_aero.py \
    --source "$SRC/RAJEH_AERO_S1.dat" --output "$DST/booster/damping_coeffs.csv" \
    --kind damping "$MODE"
run python3 tools/convert_legacy_primary_aero.py \
    --source "$SRC/RAJEH_AERO_S1.dat" --output "$DST/booster/launcher_support_caa.csv" \
    --kind launcher-support-caa "$MODE"
run python3 tools/convert_legacy_secondary_aero.py \
    --source "$SRC/RAJEH_AERO_S1.dat" --output "$DST/booster/fin_deflection_coeffs.csv" \
    --kind fin-coeffs "$MODE"
run python3 tools/convert_legacy_secondary_aero.py \
    --source "$SRC/RAJEH_AERO_S1.dat" --output "$DST/booster/fin_deflection_drag.csv" \
    --kind fin-drag "$MODE"
run python3 tools/convert_legacy_ca_grid.py \
    --source "$SRC/RAJEH_CA_ON_S1.dat" --output "$DST/booster/ca_3d_coeffs_motor_on.csv" \
    "$MODE"
run python3 tools/convert_legacy_ca_grid.py \
    --source "$SRC/RAJEH_CA_OFF_S1.dat" --output "$DST/booster/ca_3d_coeffs_motor_off.csv" \
    "$MODE"
run python3 tools/convert_legacy_roll_aero.py \
    --source "$SRC/RAJEH_CO_ROLL_S1.dat" --output "$DST/booster/roll_aero_coeffs.csv" \
    "$MODE"
run python3 tools/convert_legacy_sthr.py \
    --source "$SRC/STHR11_final.dat" --output "$DST/booster/thrust_curve.csv" \
    --consumed-mass-kg "$BOOSTER_CONSUMED_MASS_KG" "$MODE"

echo "== warhead (legacy stage 2, suffix 'w') =="
run python3 tools/convert_legacy_primary_aero.py \
    --source "$SRC/RAJEH_AERO_S2.dat" --output "$DST/warhead/aero_coeffs.csv" \
    --kind primary "$MODE"
run python3 tools/convert_legacy_primary_aero.py \
    --source "$SRC/RAJEH_AERO_S2.dat" --output "$DST/warhead/damping_coeffs.csv" \
    --kind damping "$MODE"
run python3 tools/convert_legacy_secondary_aero.py \
    --source "$SRC/RAJEH_AERO_S2.dat" --output "$DST/warhead/fin_deflection_coeffs.csv" \
    --kind fin-coeffs "$MODE"
run python3 tools/convert_legacy_secondary_aero.py \
    --source "$SRC/RAJEH_AERO_S2.dat" --output "$DST/warhead/fin_deflection_drag.csv" \
    --kind fin-drag "$MODE"
# nv_won600.dat declares 7 Reynolds stations.  The legacy reader sizes
# CxArrayoncw[7][10][5] (M273NH.H:49), so the 6th and 7th stations alias back
# into the table -- a real archived defect recorded as a declared divergence.
# The catalog carries the DECLARED data; the divergence is registered, not
# silently reproduced.
run python3 tools/convert_legacy_ca_grid.py \
    --source "$SRC/nv_won600.dat" --output "$DST/warhead/ca_3d_coeffs_motor_on.csv" \
    "$MODE"
run python3 tools/convert_legacy_ca_grid.py \
    --source "$SRC/RAJEH_CA_OFF_S2.dat" --output "$DST/warhead/ca_3d_coeffs_motor_off.csv" \
    "$MODE"
run python3 tools/convert_legacy_roll_aero.py \
    --source "$SRC/RAJEH_CO_ROLL_S2.dat" --output "$DST/warhead/roll_aero_coeffs.csv" \
    "$MODE"

echo "OK ($MODE)"
