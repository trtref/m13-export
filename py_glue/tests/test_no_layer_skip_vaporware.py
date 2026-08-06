"""Rule #7 enforcement — Type-2 Vaporware (Layer-Skip) regression guard.

For every algorithm in MDB.yaml with ``availability='available'``, this
test asserts that there is a corresponding GNC backend wrapper class in
the pybind module (i.e., ``L3`` of the 5-layer checklist exists).

Why this exists
---------------
Type-2 Vaporware = an algorithm whose low-level filter / impl exists
(L1+L2) and is declared in MDB+enum (L4) — but the GNC integration
wrapper (L3) does not exist. The wizard would offer the option, the
user would select it, and the Simulator's GNCManager would either
crash or silently fall back to a different backend.

This test was added 2026-05-10 after a user-detected Type-2 gap in
``ckf15`` (filter shipped, ``CKF15Navigation`` wrapper missing). See
``.windsurfrules`` §القاعدة السابعة + memory entry
``Rule #7 — Layer-Skip Vaporware Prohibition``.

How to add a new algorithm
--------------------------
1. Implement the 5 layers (L1 + L2 + L3 + L4 + L5) per the checklist.
2. Register the wrapper class in ``EXPECTED_WRAPPERS`` below.
3. Set ``availability='available'`` in ``docs/system/MDB.yaml``.

If you finished only L1+L2 (filter only), set
``availability='experimental'`` instead. Do NOT add the wrapper to
``EXPECTED_WRAPPERS`` until L3 is complete.

How to document a known gap
---------------------------
If an algorithm is currently `available` in MDB but the wrapper isn't
implemented yet, mark its entry in ``EXPECTED_WRAPPERS`` as ``None``
with an explanatory comment. The test will accept the gap as a
**documented** Type-2 violation (visible to every reviewer). This is
NOT permission to leave it forever — it's a TODO marker that surfaces
in CI output every run.

@req SR-MDB-007 (algorithm catalog single source of truth)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, Optional, Set

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

# Set up minimal env for module import (audit signing key).
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",
)
os.environ.setdefault("JIHAD_USERS", "engineer:engineer:engineer|approver|viewer")

import m13_py as jp                # noqa: E402
from m13_py import mdb             # noqa: E402

# ---------------------------------------------------------------------------
# Living Registry: explicit MDB-id → pybind class-name mapping.
#
# For every `available` algorithm in MDB.yaml, list the expected wrapper
# class name (or ``None`` if the wrapper is a known TODO).
#
# Rules:
#   * If you add a new MDB algorithm with availability='available', you
#     MUST add an entry here.
#   * If the wrapper class actually exists in jihad_py.gnc, set the value
#     to the class name string. The test will assert it's importable.
#   * If the wrapper does NOT exist yet, set the value to ``None`` and add
#     a one-line comment explaining the gap (issue tracker reference).
#   * Both options are visible in CI — None entries print as "DOCUMENTED
#     GAP" warnings so they can't be forgotten.
# ---------------------------------------------------------------------------

EXPECTED_WRAPPERS: Dict[str, Dict[str, Optional[str]]] = {
    "navigation": {
        "truth":  "TruthNavigation",
        "noisy":  "NoisyTruthNavigation",
        "ekf15":  "EKF15Navigation",
        "ukf15":  "UKF15Navigation",   # added 2026-05-10 (R3.5.1 retroactive)
        "ckf15":  "CKF15Navigation",   # added 2026-05-10 (R3.5.2)
        "ekf22":  "EKF22Navigation",   # added 2026-05-10 (R3.15 Type-2 follow-up)
        # 'chain' is intentionally absent — its top-level class is
        # `jihad::nav::EstimatorChain`, NOT a NavigationBackend subclass.
        # The wizard surfaces it via Phase 12 J-12.5 (separate router).
    },
    "guidance": {
        "passthrough":            "PassthroughGuidance",
        "pitch-program":          "PitchProgramGuidance",
        "waypoint-3d":            "Waypoint3DGuidance",
        "pn":                     "ProportionalNavigationGuidance",
        "optimal-pn":             "OptimalPnGuidance",
        "bang-bang":              "BangBangGuidance",       # added 2026-05-10
        "clos":                   "ClosGuidance",            # added 2026-05-10
        "igc":                    "IgcGuidance",             # added 2026-05-10
        "impact-angle":           "ImpactAngleGuidance",     # added 2026-05-10
        "pure-pursuit":           "PurePursuitGuidance",     # added 2026-05-10
        "lead-collision":         "PurePursuitGuidance",     # via cfg.lead_collision=True
        "sliding-mode-guidance":  "SlidingModeGuidance",     # added 2026-05-10
        "apn":                    "AugmentedPnGuidance",     # added 2026-05-10 (R3.15 Type-2 follow-up)
    },
    "control": {
        "lqr":                  "LqrController",
        "linear-mpc":           "LinearMpcController",
        "h-infinity":           "HInfController",
        "adaptive":             "L1AdaptiveController",
        "sliding-mode-control": "SlidingModeController",
        "pid-cascade":          "PIDCascadeAutopilot",   # corrected 2026-05-10 (naming: *Autopilot, not *Controller)
        "three-loop":           "ThreeLoopAutopilot",    # corrected 2026-05-10
        "dynamic-inversion":    "IndiAutopilot",         # added 2026-05-10 (R3.15 Type-2 follow-up)
    },
    "allocation": {
        "blended": "BlendedAllocator",
        "fins":    "FinAllocator",
        "rcs":     "RCSAllocator",
        "tvc":     "TVCAllocator",
    },
}

# Algorithm kinds that should be checked. Other kinds (e.g. "sensor")
# are excluded because they don't produce a NavigationBackend / GuidanceLaw
# / etc. subclass — they live under different APIs.
CHECKED_KINDS: Set[str] = set(EXPECTED_WRAPPERS.keys())

# Algorithms that are 'available' in MDB but legitimately have no wrapper
# in jihad_py.gnc. Each entry MUST have a justification.
LEGITIMATE_EXEMPTIONS: Dict[str, str] = {
    "chain": (
        "EstimatorChain top-level class lives in jihad::nav (Phase 12 "
        "J-12.5 server-side aggregator). It is not a NavigationBackend "
        "subclass and does not need a wrapper of the standard form."
    ),
    "factor-graph": (
        "R3.5.3 — FactorGraphSmoother is a post-flight batch tool, not a "
        "real-time NavigationBackend. It consumes a recorded trajectory "
        "(not a per-tick SimSnapshot) and produces a globally-smoothed "
        "estimate for VV analysis. Exposed directly as "
        "jihad_py.gnc.FactorGraphSmoother (standalone class, not subclassing "
        "NavigationBackend). DAL C — offline only."
    ),
    "mht": (
        "R3.5.4 — MultipleHypothesisTracker is a multi-target tracker that "
        "consumes ambiguous seeker-style measurements (Cartesian point "
        "detections + covariance) and produces confirmed track lists. It "
        "is not a state estimator over the rocket's own 15-state vector, "
        "so it doesn't fit the NavigationBackend per-tick contract. "
        "Exposed directly as jihad_py.gnc.MultipleHypothesisTracker. DAL C."
    ),
}


# ===========================================================================
# Tests
# ===========================================================================


def _all_available_algos_by_kind() -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = {}
    for aid, algo in mdb.ALGORITHMS.items():
        if algo.availability != "available":
            continue
        if algo.kind not in CHECKED_KINDS:
            continue
        out.setdefault(algo.kind, set()).add(aid)
    return out


class TestRuleSeven:
    """Rule #7 — Layer-Skip Vaporware Prohibition."""

    def test_every_available_mdb_algo_is_registered_or_exempt(self) -> None:
        """Every `available` algorithm of a checked kind must either be
        in ``EXPECTED_WRAPPERS`` or in ``LEGITIMATE_EXEMPTIONS``.

        Adding a new MDB algorithm without registering it triggers
        this test, forcing the developer to think about Layer 3 (the
        wrapper class) before flipping `availability` to `available`.
        """
        unregistered: list[str] = []
        for kind, ids in _all_available_algos_by_kind().items():
            for aid in ids:
                if aid in EXPECTED_WRAPPERS[kind]:
                    continue
                if aid in LEGITIMATE_EXEMPTIONS:
                    continue
                unregistered.append(f"{kind}/{aid}")

        assert not unregistered, (
            f"New MDB algorithms with availability='available' are not "
            f"registered in EXPECTED_WRAPPERS or LEGITIMATE_EXEMPTIONS:\n"
            + "\n".join(f"  - {x}" for x in sorted(unregistered))
            + "\n\nPer Rule #7 (.windsurfrules §القاعدة السابعة), every "
            "'available' algorithm must have a GNC backend wrapper class, "
            "OR be downgraded to 'experimental'. Add the wrapper + "
            "register it in py_glue/tests/test_no_layer_skip_vaporware.py "
            "EXPECTED_WRAPPERS, OR mark the MDB entry as 'experimental'."
        )

    def test_every_registered_wrapper_class_actually_exists(self) -> None:
        """For every non-None wrapper name, the class must exist in
        ``jihad_py.gnc``. Catches drift where a developer registers a
        class name that was renamed / removed."""
        missing: list[str] = []
        for kind, mapping in EXPECTED_WRAPPERS.items():
            for aid, class_name in mapping.items():
                if class_name is None:
                    continue
                if not hasattr(jp.gnc, class_name):
                    missing.append(f"{kind}/{aid} → jp.gnc.{class_name}")

        assert not missing, (
            "EXPECTED_WRAPPERS references classes that do not exist in "
            "jihad_py.gnc:\n"
            + "\n".join(f"  - {x}" for x in sorted(missing))
            + "\n\nEither restore the class binding in "
            "py_glue/bindings/jihad_py_module.cpp, or update "
            "EXPECTED_WRAPPERS to use the correct class name."
        )

    def test_documented_gaps_are_visible(self) -> None:
        """Print a warning for every documented Type-2 gap so it
        cannot be silently forgotten. This test always passes — its
        only job is to surface the TODO list in CI output."""
        gaps: list[str] = []
        for kind, mapping in EXPECTED_WRAPPERS.items():
            for aid, class_name in mapping.items():
                if class_name is None:
                    gaps.append(f"  - {kind}/{aid}")
        if gaps:
            print(
                f"\n[Rule #7 — Type-2 Documented Gaps] "
                f"{len(gaps)} `available` MDB algorithms have no L3 wrapper "
                f"yet. Either add the wrapper or downgrade to 'experimental':"
            )
            for g in gaps:
                print(g)


class TestNoOrphanWrappers:
    """Inverse direction: every wrapper class in jihad_py.gnc that ends
    in Navigation/Guidance/Controller/Autopilot/Allocator should have an
    MDB algorithm entry — OR be on a known-orphan list (helpers, etc.).

    Extended 2026-05-10 (Rule #7 follow-up) to cover all 4 GNC kinds
    bidirectionally. Previously navigation-only.
    """

    # Helper / composer / base classes whose name happens to match the
    # wrapper-suffix pattern but that are not single MDB algorithms.
    KNOWN_ORPHAN_WRAPPERS: Set[str] = {
        # Allocation:
        "ActuatorAllocator",                # base class, not an algorithm
        "BallisticPassthroughAllocator",    # internal helper for ballistic flights
        "PhaseDrivenAllocator",             # composer that schedules other allocators
        # Guidance:
        "PhaseDrivenGuidance",              # composer that schedules other GuidanceLaws
        "BallisticGuidance",                # historical default — not currently in MDB
        # Control:
        "NonlinearMpcController",           # exists in pybind but no MDB id yet
        "IndiAutopilot",                    # bound for `dynamic-inversion` (currently experimental in MDB)
        "PassthroughAutopilot",             # internal: identity passthrough for tests
        "PhaseDrivenAutopilot",             # composer that schedules per-phase controllers
    }

    # Suffixes that identify a wrapper class for each MDB kind.
    # control accepts both "Controller" and "Autopilot" because the legacy
    # codebase uses heterogeneous naming (LqrController vs ThreeLoopAutopilot).
    SUFFIX_MAP: Dict[str, list[str]] = {
        "navigation": ["Navigation"],
        "guidance":   ["Guidance"],
        "control":    ["Controller", "Autopilot"],
        "allocation": ["Allocator"],
    }

    # Base interface classes (never algorithms themselves). These are
    # auto-excluded from the orphan check.
    BASE_INTERFACES: Set[str] = {
        "NavigationBackend",
        "GuidanceLaw",
        "AutopilotBackend",
    }

    def _classes_with_suffix(self, suffixes: list[str]) -> Set[str]:
        """Return all classes in jp.gnc whose name ends in any of the
        given suffixes, excluding base interfaces."""
        out: Set[str] = set()
        for n in dir(jp.gnc):
            if n.startswith("_"):
                continue
            if n in self.BASE_INTERFACES:
                continue
            if any(n.endswith(s) for s in suffixes):
                out.add(n)
        return out

    def _registered_for_kind(self, kind: str) -> Set[str]:
        return {v for v in EXPECTED_WRAPPERS[kind].values() if v is not None}

    @pytest.mark.parametrize("kind", sorted(SUFFIX_MAP.keys()))
    def test_no_orphan_wrappers_per_kind(self, kind: str) -> None:
        """For each GNC kind, every wrapper class in jp.gnc must either
        be referenced by an MDB algorithm or listed in KNOWN_ORPHAN_WRAPPERS.

        Catches the inverse-direction gap: a developer adds a wrapper
        binding but forgets to add the MDB entry. Without this check,
        the wrapper exists in Python but is invisible to the wizard."""
        registered = self._registered_for_kind(kind)
        all_classes = self._classes_with_suffix(self.SUFFIX_MAP[kind])
        orphans = all_classes - registered - self.KNOWN_ORPHAN_WRAPPERS
        assert not orphans, (
            f"Pybind exposes {kind} wrapper classes that no MDB algorithm "
            f"references. Either add an MDB entry (and register in "
            f"EXPECTED_WRAPPERS[{kind!r}]), or move to "
            f"KNOWN_ORPHAN_WRAPPERS with a justification:\n"
            + "\n".join(f"  - jp.gnc.{c}" for c in sorted(orphans))
        )

    def test_orphan_check_covers_all_mdb_kinds(self) -> None:
        """Defensive: SUFFIX_MAP must cover every kind in EXPECTED_WRAPPERS.
        Stops new MDB kinds from sneaking past the orphan check."""
        missing = set(EXPECTED_WRAPPERS.keys()) - set(self.SUFFIX_MAP.keys())
        assert not missing, (
            f"SUFFIX_MAP missing entries for MDB kinds: {sorted(missing)}. "
            f"Update test_no_layer_skip_vaporware.py::TestNoOrphanWrappers."
        )
