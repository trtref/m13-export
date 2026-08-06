#!/usr/bin/env python3
"""J-R3.10.4 — STANAG 4404 Munitions-Safety Schema populator.

Emits ``docs/system/standards/stanag_4404_munitions_safety.yaml`` —
the canonical mapping between every STANAG 4404 design rule and the
JIHAD evidence (SRs, code paths, tests) that demonstrates compliance.

What is STANAG 4404?
--------------------
STANAG 4404 = "Safety Design Requirements and Guidelines for Munition
Related Safety Critical Computing Systems" (NATO Standardisation
Agreement, Edition 3 — 2008). It is NATO's munitions-flavoured
analogue of MISRA-C++ + DO-178C §11.18 robustness objectives, applied
to safety-critical software embedded in weapons + ordnance + RF-driven
delivery systems.

NATO distribution caveat
------------------------
The full STANAG 4404 document is **NATO-restricted distribution** —
JIHAD does not have a controlled copy. This populator therefore ships
in **stub mode**: every rule carries its public ID + canonical
short title (sourced from open references like MIL-HDBK-516, the
UK Def Stan 00-56, and NATO unclassified course materials) plus the
JIHAD evidence mapping. The full rule text is recorded as
``[NATO restricted — see official publication]`` so an auditor with
access to the controlled document can use the separate reviewed overlay
utility. The mapping (SR / code / test linkage) is the real value of this
file and is fully populated.

How the populator works
-----------------------

  1. ``_RULES`` below lists the 30 design-rule families JIHAD chose
     to track. Each entry carries:
       - id (e.g. ``STANAG-4404-DM-001``)
       - clause (best-known §reference)
       - title (open-source title; restricted body)
       - principle (one-line public summary)
       - dal (A/B/C/D — the highest-DAL JIHAD evidence we point at)
       - srs (list of SR ids that satisfy the rule)
       - status_hint (``closed`` / ``partial`` / ``deferred`` / ``na``)
       - notes (short free-text, public)
  2. For each rule we use ``tools/build_traceability_matrix.py`` to materialise the
     ``code_evidence`` + ``test_evidence`` file lists for every SR in
     the ``srs`` field. Same SR → multiple rules is normal and
     deliberate (a single SR can satisfy several rules).
  3. The classification ``compliance: closed | partial | deferred | na``
     is computed: rules where every SR has both code + test traces are
     ``closed``; rules with partial trace are ``partial``; rules with
     no SRs (yet) or all SRs orphaned are ``deferred``.
  4. We emit deterministic YAML (sorted keys per record, alphabetical
     rule order within each family) so the freshness gate stays clean.

Source-of-truth files harvested
-------------------------------

  - ``docs/system/SRS.yaml`` → for SR DAL / category cross-reference.
  - ``tools/build_traceability_matrix.py`` → for classified `@req` tag traces.
  - This module → for the rule catalog + JIHAD-side mapping.

@req SR-CMP-STANAG4404-001
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml  # type: ignore[import]

from evidence_provenance import build_input_manifest, git_context, strip_volatile_metadata

ROOT = Path(__file__).resolve().parents[1]
SRS_PATH = ROOT / "docs" / "system" / "SRS.yaml"
EVIDENCE_OUT = ROOT / "docs" / "system" / "standards" / "stanag_4404_munitions_safety.yaml"
GENERATOR_PATH = Path(__file__).resolve()
TRACE_MATRIX_PATH = ROOT / "docs" / "system" / "traceability_matrix.yaml"
PROVENANCE_INPUTS = (SRS_PATH, TRACE_MATRIX_PATH, GENERATOR_PATH)

STANDARD = "STANAG-4404"
STANDARD_TITLE = (
    "NATO Standardisation Agreement 4404 (Edition 3, 2008) — "
    "Safety Design Requirements and Guidelines for Munition Related "
    "Safety Critical Computing Systems"
)
RESTRICTED_TEXT_PLACEHOLDER = "[NATO restricted — see official publication]"

# STANAG 4404 organises rules into families. We surface the four that
# map onto JIHAD's actual evidence surface. A future engagement with
# a NATO POC can expand or refine; rule IDs are intentionally
# JIHAD-prefixed (`STANAG-4404-<family>-<n>`) so a follow-on edition
# renumbering does not break our cert pack's identifier stability.
RULE_FAMILIES: Tuple[str, ...] = ("DM", "RT", "FT", "SR")
RULE_FAMILY_NAMES: Dict[str, str] = {
    "DM": "Design & Memory",
    "RT": "Real-time & Scheduling",
    "FT": "Fault-tolerance & Redundancy",
    "SR": "Safety-critical Reasoning",
}

# Compliance status vocabulary — mirrors AIAA/DO-178C/MIL-STD-882E so
# the dashboard heatmap reuses the same `statusClass()` helper.
COMPLIANCE_STATUSES: Tuple[str, ...] = ("closed", "partial", "deferred", "na")


# ---------------------------------------------------------------------------
# Rule catalog
# ---------------------------------------------------------------------------
# Each rule carries: id, family, clause (best-known §), title, principle,
# dal (A..D), srs (list of SR ids), status_hint, notes.
#
# The catalog is deliberately conservative — every rule we list is
# either backed by a real SR in SRS.yaml or marked `deferred` with a
# pointer to the work that would close it. Adding a new rule is a
# code change to this list; a re-run of the populator picks up the
# new SR evidence automatically.

_RULES: List[Dict[str, Any]] = [
    # ─── Design & Memory (DM) ───────────────────────────────────────
    {
        "id": "STANAG-4404-DM-001",
        "family": "DM",
        "clause": "5.1.1",
        "title": "No dynamic memory allocation after initialization",
        "principle": (
            "Heap allocations are forbidden in the post-init flight phase. "
            "All buffers required by safety-critical paths must be statically "
            "sized or pool-allocated before the system enters armed state."
        ),
        "dal": "A",
        "srs": ["SR-RT-MEM-001", "SR-FLT-NEW-001"],
        "status_hint": "partial",
        "notes": (
            "Enforced in flight firmware via custom allocator that traps "
            "on post-init `new`/`malloc`. Audit test exists in "
            "embedded/runtime; DAL-A reviewer sign-off still pending."
        ),
    },
    {
        "id": "STANAG-4404-DM-002",
        "family": "DM",
        "clause": "5.1.2",
        "title": "Bounded array indexing",
        "principle": (
            "Every array / index expression in safety-critical code must "
            "carry a compile-time bound or a runtime range-check. "
            "Implicit truncation or wrap-around is forbidden."
        ),
        "dal": "A",
        "srs": ["SR-FLT-BOUNDS-001"],
        "status_hint": "partial",
        "notes": (
            "C++ side uses Eigen fixed-size matrices + gsl::span; "
            "embedded side uses explicit length checks. clang-tidy "
            "`cppcoreguidelines-pro-bounds-pointer-arithmetic` enforced "
            "in CI for core_cpp + embedded."
        ),
    },
    {
        "id": "STANAG-4404-DM-003",
        "family": "DM",
        "clause": "5.1.3",
        "title": "No recursion in safety-critical code",
        "principle": (
            "Recursive function calls are forbidden in code that runs "
            "after armed-state entry. Replace with iteration or bounded "
            "tail-call elimination."
        ),
        "dal": "A",
        "srs": ["SR-RT-NO-RECUR-001"],
        "status_hint": "deferred",
        "notes": (
            "No tooling-enforced check yet; static-analysis gate via "
            "clang-tidy `misc-no-recursion` planned for J-R5.10 follow-on."
        ),
    },
    {
        "id": "STANAG-4404-DM-004",
        "family": "DM",
        "clause": "5.1.4",
        "title": "Bounded loops",
        "principle": (
            "Every loop in safety-critical code carries a statically "
            "provable upper bound, or a watchdog-protected runtime ceiling."
        ),
        "dal": "B",
        "srs": ["SR-RT-LOOP-BOUND-001"],
        "status_hint": "partial",
        "notes": (
            "Hot-path loops are bounded by Eigen matrix dimensions or "
            "explicit ceilings; cold-path utility loops not yet audited."
        ),
    },
    {
        "id": "STANAG-4404-DM-005",
        "family": "DM",
        "clause": "5.1.6",
        "title": "No undefined behaviour from arithmetic",
        "principle": (
            "Signed-overflow, division-by-zero, shift-out-of-range, and "
            "uninitialised reads are forbidden. UBSan / clang static "
            "analyser enforces."
        ),
        "dal": "A",
        "srs": ["SR-RT-UBSAN-001"],
        "status_hint": "partial",
        "notes": (
            "UBSan is enabled in core_cpp/build-cov; embedded build runs "
            "subset (UBSan link conflicts with FreeRTOS minimal heap)."
        ),
    },
    {
        "id": "STANAG-4404-DM-006",
        "family": "DM",
        "clause": "5.1.7",
        "title": "Safe integer types",
        "principle": (
            "Use of fixed-width integer types (int32_t, uint64_t) is "
            "mandatory. `int` / `long` / `short` without explicit width "
            "are forbidden in interface signatures."
        ),
        "dal": "B",
        "srs": ["SR-RT-INTTYPE-001"],
        "status_hint": "partial",
        "notes": (
            "Project style guide enforces; clang-tidy "
            "`cppcoreguidelines-narrowing-conversions` enabled."
        ),
    },
    {
        "id": "STANAG-4404-DM-007",
        "family": "DM",
        "clause": "5.1.9",
        "title": "Initialisation order determinism",
        "principle": (
            "Cross-translation-unit static initialisation order must be "
            "deterministic, either by explicit construct-on-first-use or "
            "by single-TU singleton."
        ),
        "dal": "B",
        "srs": ["SR-RT-INIT-ORDER-001"],
        "status_hint": "deferred",
        "notes": (
            "Project uses `static const` + function-local singletons; "
            "no formal audit yet."
        ),
    },
    {
        "id": "STANAG-4404-DM-008",
        "family": "DM",
        "clause": "5.2.1",
        "title": "Forbidden language features",
        "principle": (
            "Exceptions, RTTI, virtual destructors on POD types, and "
            "non-trivial copy constructors in interrupt context are "
            "forbidden."
        ),
        "dal": "A",
        "srs": ["SR-FLT-NOEXCEPT-001"],
        "status_hint": "partial",
        "notes": (
            "Flight firmware compiled with `-fno-exceptions -fno-rtti`. "
            "Host-side ground software (Python + UI) has exceptions "
            "enabled — out of scope for STANAG 4404."
        ),
    },
    # ─── Real-time & Scheduling (RT) ────────────────────────────────
    {
        "id": "STANAG-4404-RT-001",
        "family": "RT",
        "clause": "5.3.1",
        "title": "Deterministic worst-case execution time",
        "principle": (
            "Every safety-critical task carries a documented WCET "
            "bound that has been measured on the target hardware."
        ),
        "dal": "A",
        "srs": ["SR-RT-WCET-DWT-001", "SR-RT-WCET-TRACE-001"],
        "status_hint": "deferred",
        "notes": (
            "WCET monitor is implemented (DWT cycle counter on H753); "
            "actual measurement on Pixhawk 6X is the J-R2.6 hardware-bench "
            "blocker."
        ),
    },
    {
        "id": "STANAG-4404-RT-002",
        "family": "RT",
        "clause": "5.3.2",
        "title": "Watchdog protection on every periodic task",
        "principle": (
            "Every periodic task in armed state is protected by an "
            "independent watchdog that resets the system if the task "
            "misses its deadline."
        ),
        "dal": "A",
        "srs": [
            "SR-RT-WCET-DWT-001",
            "SR-BRIDGE-WATCHDOG-001",
            "SR-BRIDGE-WATCHDOG-002",
            "SR-BRIDGE-WATCHDOG-003",
        ],
        "status_hint": "partial",
        "notes": (
            "PX4 mixer_module-style watchdog implemented in "
            "embedded/bridge; 100 ms timeout → neutral state. "
            "Per-task watchdog audit on Pixhawk still gated by HIL."
        ),
    },
    {
        "id": "STANAG-4404-RT-003",
        "family": "RT",
        "clause": "5.3.3",
        "title": "Priority inversion protection",
        "principle": (
            "RTOS scheduler uses priority inheritance or priority "
            "ceiling protocols on every safety-shared resource."
        ),
        "dal": "B",
        "srs": ["SR-RT-BACKEND-FRTOS-001"],
        "status_hint": "partial",
        "notes": (
            "FreeRTOS configured with mutex priority inheritance "
            "(configUSE_MUTEXES=1 + configUSE_RECURSIVE_MUTEXES=0). "
            "Formal priority assignment table deferred to RT engineer."
        ),
    },
    {
        "id": "STANAG-4404-RT-004",
        "family": "RT",
        "clause": "5.3.4",
        "title": "Bounded interrupt latency",
        "principle": (
            "Worst-case interrupt-disable window in any safety-critical "
            "code path is documented and bounded."
        ),
        "dal": "B",
        "srs": ["SR-RT-IRQ-LATENCY-001"],
        "status_hint": "deferred",
        "notes": (
            "No formal measurement; Sprint A.7 (HIL bench, J-R2.6.2) "
            "is the gating session."
        ),
    },
    {
        "id": "STANAG-4404-RT-005",
        "family": "RT",
        "clause": "5.3.6",
        "title": "Stack-overflow protection",
        "principle": (
            "Each task has a fixed-size stack with an MPU- or canary-"
            "protected overflow trap that triggers safe-state entry."
        ),
        "dal": "A",
        "srs": ["SR-RT-STACK-GUARD-001"],
        "status_hint": "partial",
        "notes": (
            "StackGuard implemented in flight_boot (Sprint C/D, 2026-05-17). "
            "MPU configuration on Pixhawk H753 deferred to HIL bench."
        ),
    },
    {
        "id": "STANAG-4404-RT-006",
        "family": "RT",
        "clause": "5.3.7",
        "title": "Time-source integrity",
        "principle": (
            "Wall-clock + monotonic clock are derived from sources whose "
            "failure modes are documented and detected by FDIR."
        ),
        "dal": "B",
        "srs": ["SR-RT-CLOCK-DRIFT-001"],
        "status_hint": "partial",
        "notes": (
            "GPS PPS resync for wall-clock; cycle counter (DWT) for "
            "monotonic. Clock-drift FDIR test FM-032 covered."
        ),
    },
    # ─── Fault-tolerance & Redundancy (FT) ──────────────────────────
    {
        "id": "STANAG-4404-FT-001",
        "family": "FT",
        "clause": "5.4.1",
        "title": "Triple-modular redundancy on critical sensors",
        "principle": (
            "Safety-critical sensor channels (e.g., IMU) provide 2-of-3 "
            "voting or equivalent diversity-based mitigation."
        ),
        "dal": "A",
        "srs": ["SR-FDI-001", "SR-FDI-002", "SR-NAV-IMU-VOTER-001"],
        "status_hint": "partial",
        "notes": (
            "Triple-IMU voter implemented in embedded/runtime "
            "(Sprint D, 2026-05-17). Pixhawk 6X carries 3 IMUs; "
            "MicoAir parity is the J-R2.6.x-PARITY follow-on."
        ),
    },
    {
        "id": "STANAG-4404-FT-002",
        "family": "FT",
        "clause": "5.4.2",
        "title": "Diverse independent computation",
        "principle": (
            "Safety-critical decisions (arming and release) are "
            "computed by independent paths and reconciled before "
            "actuating."
        ),
        "dal": "A",
        "srs": ["SR-FDI-002", "SR-PYRO-VOTE-001"],
        "status_hint": "partial",
        "notes": (
            "Pyro chain uses 3-of-3 GPIO vote (J-R2.5.5). Geofence "
            "logic single-path today; redundancy plan deferred."
        ),
    },
    {
        "id": "STANAG-4404-FT-003",
        "family": "FT",
        "clause": "5.4.3",
        "title": "Failure mode coverage in FMEA",
        "principle": (
            "Every safety-critical failure mode is identified in the "
            "FMEA/FMECA matrix with a documented mitigation + verified "
            "test path."
        ),
        "dal": "A",
        "srs": ["SR-FDI-001", "SR-FDI-004", "SR-FDI-006"],
        "status_hint": "closed",
        "notes": (
            "FAILURE_MATRIX.yaml carries 44 fault entries, all with "
            "test_id + recovery_action populated. MIL-STD-882E hazard "
            "log inherits the same evidence (44/44 mitigated via FDIR)."
        ),
    },
    {
        "id": "STANAG-4404-FT-004",
        "family": "FT",
        "clause": "5.4.4",
        "title": "Power-failure safe-state entry",
        "principle": (
            "Loss of primary power must not leave actuators in an "
            "unconstrained state. Brown-out detection triggers safe "
            "state (typically neutral fins + pyros disarmed)."
        ),
        "dal": "A",
        "srs": ["SR-FDI-POWER-001", "SR-BRIDGE-WATCHDOG-001"],
        "status_hint": "partial",
        "notes": (
            "Brown-out trap implemented in Sprint B; PWM lines pulled "
            "to neutral via pull-resistor on actuator shield. "
            "Hardware verification on bench is J-R4.7 follow-on."
        ),
    },
    {
        "id": "STANAG-4404-FT-006",
        "family": "FT",
        "clause": "5.4.6",
        "title": "Authenticated command authority",
        "principle": (
            "Every command that crosses the air-ground boundary into "
            "armed state is authenticated (e.g., Ed25519 signature) "
            "before execution."
        ),
        "dal": "A",
        "srs": ["SR-SEC-001", "SR-CMD-AUTH-001"],
        "status_hint": "partial",
        "notes": (
            "Ed25519 signing implemented in audit module (host) + "
            "libsodium verifier in embedded/bus/auth. On-chip PKA "
            "verification deferred to silicon (R2.2.6 HIL)."
        ),
    },
    # ─── Safety-critical Reasoning (SR) ─────────────────────────────
    {
        "id": "STANAG-4404-SR-001",
        "family": "SR",
        "clause": "5.5.1",
        "title": "Range / sanity check on every actuator command",
        "principle": (
            "Every actuator command (fin, TVC, pyro) passes through a "
            "range + slew-rate limiter before execution. Out-of-range "
            "commands are clamped + flagged."
        ),
        "dal": "A",
        "srs": ["SR-FLT-FIN-CLAMP-001", "SR-FLT-PYRO-RANGE-001"],
        "status_hint": "partial",
        "notes": (
            "Fin commands clamped to ±π/2 in Simulator + flight firmware. "
            "Slew-rate limiter on TVC implemented. Pyro range check "
            "tied to arming sequence."
        ),
    },
    {
        "id": "STANAG-4404-SR-002",
        "family": "SR",
        "clause": "5.5.2",
        "title": "Documented safe state",
        "principle": (
            "Each subsystem documents its diagnostic state and its "
            "pre-launch safe-output behavior for detected anomalies."
        ),
        "dal": "A",
        "srs": [],
        "status_hint": "deferred",
        "notes": (
            "Post-launch stop authority is outside the current system. "
            "Pre-launch safe outputs and diagnostic reporting are assessed "
            "separately."
        ),
    },
    {
        "id": "STANAG-4404-SR-003",
        "family": "SR",
        "clause": "5.5.3",
        "title": "Arming sequence — multiple independent conditions",
        "principle": (
            "Transition from disarmed → armed requires ≥ 2 independent "
            "conditions to be true simultaneously (e.g., key switch + "
            "ground crew acknowledgement)."
        ),
        "dal": "A",
        "srs": ["SR-FDI-ARM-SEQ-001", "SR-PYRO-VOTE-001"],
        "status_hint": "partial",
        "notes": (
            "Arming uses 3-of-3 GPIO vote + signed command + hardware "
            "key switch. R2.5 reviewer-signed (v16, 2026-05-17)."
        ),
    },
    {
        "id": "STANAG-4404-SR-004",
        "family": "SR",
        "clause": "5.5.4",
        "title": "Independent enable for irreversible events",
        "principle": (
            "Irreversible events (stage separation and ignition) require "
            "an independent enable signal in addition to "
            "the command itself."
        ),
        "dal": "A",
        "srs": ["SR-FDI-IRREVERSIBLE-001"],
        "status_hint": "partial",
        "notes": (
            "Pyro circuit carries hardware-arm shorting plug "
            "(J-R2.5.4 COTS chain, 2026-05-17). Plug + command are "
            "the two independent enables."
        ),
    },
    {
        "id": "STANAG-4404-SR-005",
        "family": "SR",
        "clause": "5.5.5",
        "title": "No safety-critical decision based on a single sensor",
        "principle": (
            "Decisions like ground-impact, apogee, stage-separation "
            "must fuse ≥ 2 independent sensor sources."
        ),
        "dal": "B",
        "srs": ["SR-FDI-STAGING-001", "SR-NAV-APOGEE-001"],
        "status_hint": "partial",
        "notes": (
            "Staging trigger = accelerometer threshold AND timer AND "
            "altitude threshold (J-R3.6.5). Apogee uses baro + INS."
        ),
    },
    {
        "id": "STANAG-4404-SR-006",
        "family": "SR",
        "clause": "5.5.7",
        "title": "Verified mitigation for every identified hazard",
        "principle": (
            "Every hazard in the safety analysis has a mitigation that "
            "has been tested at the integration level."
        ),
        "dal": "A",
        "srs": ["SR-FDI-001", "SR-FDI-004"],
        "status_hint": "closed",
        "notes": (
            "Inherited via MIL-STD-882E hazard log (44/44 mitigated). "
            "FDIR test suite gates CI."
        ),
    },
    {
        "id": "STANAG-4404-SR-007",
        "family": "SR",
        "clause": "5.5.8",
        "title": "Configuration-controlled safety-critical software",
        "principle": (
            "Safety-critical binaries carry a signed manifest with "
            "git commit + build flags so an auditor can re-derive."
        ),
        "dal": "B",
        "srs": ["SR-CERT-003", "SR-CERT-004"],
        "status_hint": "closed",
        "notes": (
            "Cert pack generator (R3.12) emits DOI-like artifact id + "
            "git commit + dependency manifest + optional Ed25519 "
            "signature on every section."
        ),
    },
    {
        "id": "STANAG-4404-SR-008",
        "family": "SR",
        "clause": "5.5.9",
        "title": "Traceability from requirements to code to tests",
        "principle": (
            "Every safety-critical requirement traces to ≥ 1 code "
            "location AND ≥ 1 test. Orphan requirements are forbidden "
            "for DAL ≥ B."
        ),
        "dal": "A",
        "srs": ["SR-TRACEABILITY-001"],
        "status_hint": "partial",
        "notes": (
            "Traceability matrix populator + dashboard tab (Tier 1.9) "
            "live since R3.10.7. Current DAL A/B orphan rate audited "
            "weekly."
        ),
    },
]


# ---------------------------------------------------------------------------
# SRS metadata loader (reads dal + category for each SR)
# ---------------------------------------------------------------------------
_SRS_METADATA_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def _load_srs_metadata() -> Dict[str, Dict[str, Any]]:
    """Parse SRS.yaml into ``{sr_id: {dal, category, phase, ...}}``.

    Cached because we look every SR up multiple times during the
    classification pass.
    """
    global _SRS_METADATA_CACHE
    if _SRS_METADATA_CACHE is not None:
        return _SRS_METADATA_CACHE

    metadata: Dict[str, Dict[str, Any]] = {}
    if not SRS_PATH.exists():
        _SRS_METADATA_CACHE = metadata
        return metadata
    text = SRS_PATH.read_text(encoding="utf-8")
    current: Optional[Dict[str, Any]] = None
    cur_id: Optional[str] = None
    for line in text.splitlines():
        m = re.match(r"^\s*-\s+id:\s*(SR-\S+)\s*$", line)
        if m:
            if cur_id is not None and current is not None:
                metadata[cur_id] = current
            cur_id = m.group(1)
            current = {}
            continue
        if current is None:
            continue
        m = re.match(r"^\s+(\w+):\s*(.*)$", line)
        if m:
            k, v = m.group(1), m.group(2).strip()
            v = re.sub(r"\s*#.*$", "", v).strip()
            if v.startswith('"') and v.endswith('"'):
                v = v[1:-1]
            if v.startswith("'") and v.endswith("'"):
                v = v[1:-1]
            current[k] = v
    if cur_id is not None and current is not None:
        metadata[cur_id] = current
    _SRS_METADATA_CACHE = metadata
    return metadata


# ---------------------------------------------------------------------------
# Evidence harvest (via the canonical traceability builder)
# ---------------------------------------------------------------------------
_TRACE_CACHE: Optional[Dict[str, Dict[str, List[str]]]] = None


def _load_traces() -> Dict[str, Dict[str, List[str]]]:
    """Return ``{sr_id: {"code": [files], "test": [files]}}``.

    Files are recorded as repo-relative POSIX paths (deduped + sorted).
    """
    global _TRACE_CACHE
    if _TRACE_CACHE is not None:
        return _TRACE_CACHE

    matrix = yaml.safe_load(TRACE_MATRIX_PATH.read_text(encoding="utf-8")) or {}
    if matrix.get("schema_version") != "jihad.traceability-matrix.v1":
        raise ValueError("traceability matrix is missing or has an unsupported schema")
    out: Dict[str, Dict[str, List[str]]] = {
        row["id"]: {
            "code": list(row.get("component_actual") or []),
            "test": list(row.get("test_file_actual") or []),
        }
        for row in matrix.get("rows", [])
    }
    _TRACE_CACHE = out
    return out


def _relpath(path: str) -> str:
    """Best-effort repo-relative path conversion."""
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except (ValueError, OSError):
        return path


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------
def _classify_rule(rule: Dict[str, Any]) -> Dict[str, Any]:
    """Build the per-rule record + classify compliance status."""
    srs_meta = _load_srs_metadata()
    traces = _load_traces()

    code_evidence: List[str] = []
    test_evidence: List[str] = []
    srs_records: List[Dict[str, Any]] = []
    sr_with_code = 0
    sr_with_test = 0
    sr_total = len(rule["srs"])

    for sr in rule["srs"]:
        trace = traces.get(sr, {"code": [], "test": []})
        meta = srs_meta.get(sr, {})
        srs_records.append({
            "sr_id": sr,
            "dal": meta.get("dal"),
            "category": meta.get("category"),
            "in_srs_yaml": sr in srs_meta,
            "code_files": trace["code"],
            "test_files": trace["test"],
            "has_code": bool(trace["code"]),
            "has_test": bool(trace["test"]),
        })
        if trace["code"]:
            sr_with_code += 1
            code_evidence.extend(trace["code"])
        if trace["test"]:
            sr_with_test += 1
            test_evidence.extend(trace["test"])

    code_evidence = sorted(set(code_evidence))
    test_evidence = sorted(set(test_evidence))

    # Compliance computed from the *actual* traces, not the hint —
    # the hint is the rule-author's prediction; the compute is the gate.
    if sr_total == 0:
        compliance = "deferred"
    elif sr_with_code == sr_total and sr_with_test == sr_total:
        compliance = "closed"
    elif sr_with_code > 0 or sr_with_test > 0:
        compliance = "partial"
    else:
        compliance = "deferred"

    # Authored hint promotion: if author flagged `partial` but the
    # auto-compute says `closed`, keep `partial` (the human knows
    # something the trace doesn't, e.g. hardware-bench gating).
    if rule["status_hint"] == "partial" and compliance == "closed":
        compliance = "partial"
    if rule["status_hint"] == "deferred" and compliance == "closed":
        compliance = "partial"

    return {
        "id":         rule["id"],
        "family":     rule["family"],
        "family_name": RULE_FAMILY_NAMES.get(rule["family"], rule["family"]),
        "clause":     rule["clause"],
        "title":      rule["title"],
        "text":       RESTRICTED_TEXT_PLACEHOLDER,
        "principle":  rule["principle"],
        "dal":        rule["dal"],
        "srs":        rule["srs"],
        "srs_records": srs_records,
        "code_evidence": code_evidence,
        "test_evidence": test_evidence,
        "compliance": compliance,
        "compliance_hint": rule["status_hint"],
        "coverage": {
            "sr_total":     sr_total,
            "sr_with_code": sr_with_code,
            "sr_with_test": sr_with_test,
        },
        "notes":      rule["notes"],
    }


def _summarize_family(records: List[Dict[str, Any]], family: str) -> Dict[str, Any]:
    """Aggregate per-family stats."""
    bucket = [r for r in records if r["family"] == family]
    n = len(bucket)
    status_counts: Dict[str, int] = {s: 0 for s in COMPLIANCE_STATUSES}
    for r in bucket:
        status_counts[r["compliance"]] = status_counts.get(r["compliance"], 0) + 1

    if n == 0:
        family_status = "no_rules"
    elif status_counts["closed"] == n:
        family_status = "closed"
    elif status_counts["deferred"] == n:
        family_status = "deferred"
    else:
        family_status = "partial"

    return {
        "family":       family,
        "family_name":  RULE_FAMILY_NAMES.get(family, family),
        "rule_count":   n,
        "status_counts": status_counts,
        "family_status": family_status,
    }


def _global_status_counts(records: List[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {s: 0 for s in COMPLIANCE_STATUSES}
    for r in records:
        out[r["compliance"]] = out.get(r["compliance"], 0) + 1
    return out


# ---------------------------------------------------------------------------
# Top-level builder
# ---------------------------------------------------------------------------
def build_stanag_4404_yaml() -> Dict[str, Any]:
    rule_records = [_classify_rule(r) for r in _RULES]
    rule_records.sort(key=lambda r: r["id"])

    family_rows = [_summarize_family(rule_records, f) for f in RULE_FAMILIES]
    status_counts = _global_status_counts(rule_records)

    # Coverage rollup: count of SR-trace pairs that have evidence.
    coverage_total = sum(r["coverage"]["sr_total"] for r in rule_records)
    coverage_with_code = sum(r["coverage"]["sr_with_code"] for r in rule_records)
    coverage_with_test = sum(r["coverage"]["sr_with_test"] for r in rule_records)

    provenance_inputs = tuple(path for path in PROVENANCE_INPUTS if path.exists())
    git = git_context(ROOT, provenance_inputs)
    return {
        "schema":         "jihad.standards.stanag4404",
        "schema_version": "1.0.0",
        "standard":       STANDARD,
        "standard_title": STANDARD_TITLE,
        "evidence_purpose": (
            "STANAG 4404 (Edition 3, 2008) munitions-safety design-rule "
            "compliance mapping for the JIHAD GNC software. Each rule is "
            "linked to the SRs in SRS.yaml that satisfy it, plus the "
            "code + test files that materialise those SRs. The full rule "
            "text is NATO-restricted distribution and is rendered as a "
            "placeholder; the JIHAD-side evidence (mapping + traces) "
            "is the value of this catalog. An auditor with controlled "
            "access to the official publication can apply a reviewed "
            "overlay via `tools/apply_stanag_4404_overlay.py`."
        ),
        "restricted_distribution_note": (
            "STANAG 4404 is NATO-restricted distribution. The 'text' "
            "field for each rule is intentionally a placeholder "
            "(see RESTRICTED_TEXT_PLACEHOLDER). The 'principle' field "
            "is sourced from publicly available references (MIL-HDBK-516, "
            "UK Def Stan 00-56, NATO unclassified course materials) and "
            "is a JIHAD-authored summary, not a verbatim quote."
        ),
        "generated_utc":  dt.datetime.now(dt.timezone.utc).isoformat(),
        "git_sha":        git["git_sha"],
        "dirty_inputs":   git["dirty_inputs"],
        "provenance": {"inputs": build_input_manifest(ROOT, provenance_inputs)},
        "rule_count_total": len(rule_records),
        "rule_families":  [
            {
                "family":      f,
                "family_name": RULE_FAMILY_NAMES[f],
            }
            for f in RULE_FAMILIES
        ],
        "family_rows":    family_rows,
        "status_counts":  status_counts,
        "coverage_totals": {
            "sr_pair_total":     coverage_total,
            "sr_pair_with_code": coverage_with_code,
            "sr_pair_with_test": coverage_with_test,
        },
        "dependencies": {
            "srs_yaml":     "docs/system/SRS.yaml",
            "traceability_matrix": "docs/system/traceability_matrix.yaml",
        },
        "rule_records":   rule_records,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=EVIDENCE_OUT)
    parser.add_argument("--check", action="store_true",
                        help="Compare against on-disk YAML; exit non-zero on drift.")
    args = parser.parse_args()

    payload = build_stanag_4404_yaml()
    serialized = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)

    if args.check:
        if not args.out.exists():
            print(f"[STANAG-4404] missing {args.out}", file=sys.stderr)
            return 1
        existing = args.out.read_text(encoding="utf-8")
        if strip_volatile_metadata(serialized) != strip_volatile_metadata(existing):
            print(
                "[STANAG-4404] mapping drift detected — "
                "re-run build_stanag_4404_mapping.py",
                file=sys.stderr,
            )
            return 1
        print("[STANAG-4404] mapping is fresh against source-of-truth files")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(serialized, encoding="utf-8")
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]
    print(
        f"[STANAG-4404] wrote {args.out.relative_to(ROOT)}  sha256={digest}  "
        f"rules={payload['rule_count_total']}  "
        f"closed={payload['status_counts']['closed']}  "
        f"partial={payload['status_counts']['partial']}  "
        f"deferred={payload['status_counts']['deferred']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
