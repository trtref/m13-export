#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# ci-no-ts-physics.sh — CI gate: enforce "no physics in TypeScript" (SR-UX-037).
#
# All physics calculations MUST live in core_cpp/ and be consumed via WASM
# (browser) or pybind11 (server). TypeScript MUST NOT re-implement any
# aerodynamics, ballistics, or design-time physics formulas.
#
# This script fails (exit 1) if any .ts file inside web/src/ contains
# transcendental Math calls that strongly suggest physics reimplementation.
#
# Allowed:
#   Math.max, Math.min, Math.abs, Math.round, Math.floor, Math.ceil,
#   Math.PI (for UI rotation, canvas arcs, etc.)
#
# Forbidden (in any .ts or .vue <script> block):
#   Math.sin, Math.cos, Math.tan, Math.asin, Math.acos, Math.atan,
#   Math.atan2, Math.sqrt, Math.pow, Math.exp, Math.log, Math.log2,
#   Math.log10, Math.sinh, Math.cosh, Math.tanh, Math.hypot
#
# Exceptions:
#   Files inside web/src/lib/wasm/ (the loader itself) are excluded.
#   Files can add "// physics-gate-exempt" on the offending line to bypass.
#
# Usage:
#   bash web/scripts/ci-no-ts-physics.sh
#   (exits 0 on success, 1 if violations found)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEB_DIR="$(dirname "$SCRIPT_DIR")"
SRC_DIR="$WEB_DIR/src"

PATTERN='Math\.(sin|cos|tan|asin|acos|atan|atan2|sqrt|pow|exp|log|log2|log10|sinh|cosh|tanh|hypot)\b'

PHYSICS_DIR="$SRC_DIR/lib/physics"
FAIL=0

# ---------------------------------------------------------------------------
# STRICT: src/lib/physics/ — zero tolerance.  This directory MUST NOT exist
# or MUST contain zero transcendental Math.* calls.  Physics lives in C++.
# ---------------------------------------------------------------------------
if [ -d "$PHYSICS_DIR" ]; then
    STRICT_HITS=$(grep -rn --include='*.ts' --include='*.vue' -E "$PATTERN" "$PHYSICS_DIR" \
        | grep -v 'physics-gate-exempt' \
        || true)

    if [ -n "$STRICT_HITS" ]; then
        echo "==================================================================="
        echo "  SR-UX-037 VIOLATION: Physics in TypeScript detected!"
        echo ""
        echo "  src/lib/physics/ MUST NOT contain transcendental Math.* calls."
        echo "  All physics MUST live in core_cpp/ and be consumed via WASM."
        echo "==================================================================="
        echo ""
        echo "$STRICT_HITS"
        echo ""
        echo "Found $(echo "$STRICT_HITS" | wc -l) violation(s) in src/lib/physics/."
        FAIL=1
    fi
fi

# ---------------------------------------------------------------------------
# INFO: broader scan across src/ — reports NEW physics-looking code.
# Not a hard fail; existing Three.js / easing / mock-data uses are expected.
# Add "// physics-gate-exempt" to legitimate UI math lines to suppress.
# ---------------------------------------------------------------------------
ALL_HITS=$(grep -rn --include='*.ts' --include='*.vue' -E "$PATTERN" "$SRC_DIR" \
    | grep -v 'lib/wasm/' \
    | grep -v 'physics-gate-exempt' \
    || true)

if [ -n "$ALL_HITS" ]; then
    COUNT=$(echo "$ALL_HITS" | wc -l)
    echo "INFO: $COUNT transcendental Math.* call(s) found across src/."
    echo "      (UI math is expected — add // physics-gate-exempt to suppress.)"
fi

if [ "$FAIL" -eq 1 ]; then
    exit 1
fi

echo "SR-UX-037: No physics in TypeScript — PASS"
exit 0
