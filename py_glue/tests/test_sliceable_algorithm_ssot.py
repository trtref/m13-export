# SPDX-License-Identifier: Apache-2.0
"""Rule #84 / J-PIPELINE.E2E.24.0 — sliced-binary SSOT alias bridge.

The binary-scope decision slices algorithms not selected by FlightGncPackage
out of the flight binary by excluding their translation units from
``JIHAD_FLIGHT_PACKAGE_SOURCES`` and ``#if``-guarding their references in
``flight_bindings.cpp`` / ``navigation.{hpp,cpp}``. The guard-flag set
(``-DJIHAD_INCLUDE_*``) MUST be DERIVED from the qualified package selection —
never a parallel hand-maintained list — or it drifts from the dispatch tables
and ships a mis-sliced flight binary (Rule #84).

The adversarial design audit (docs/audits/2026-06-18-sliced-binary-design.md)
found two blockers this module locks down:

  1. Three-way id-namespace divergence: the SSOT/dispatch ids are kebab
     (``h-infinity``), the resolver/``deps.yaml`` ids are snake
     (``h_infinity_controller``), and no bridge existed.
     ``SLICEABLE_ALGORITHM_TU`` is that bridge.
  2. ``pid-cascade`` is an orphan (no manifest; its class lives in the
     always-shipped ``control.cpp``). It is classified NEVER-SLICE here so a
     derivation can never try to guard it out (which would brick the binary).

These tests assert the bridge is COMPLETE, CONSISTENT, and ANCHORED to real
manifests, so the future ``burn.py`` derivation cannot silently drift.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

from m13_py.server.gnc_factories import (
    NEVER_SLICE_BACKENDS,
    SLICEABLE_ALGORITHM_TU,
    include_flag_macro,
    sliced_include_defines,
)
from m13_py.server.flight_source_registry import (
    FLIGHT_PACKAGE_ALLOCATION_IDS,
    FLIGHT_PACKAGE_CONTROL_IDS,
    FLIGHT_PACKAGE_GUIDANCE_IDS,
    FLIGHT_PACKAGE_NAVIGATION_IDS,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_ROOT = _REPO_ROOT / "core_cpp" / "src"

# Closed set that a signed FlightGncPackage may ask the board to dispatch.
_FLIGHT_PACKAGE_UNION: frozenset[str] = (
    FLIGHT_PACKAGE_NAVIGATION_IDS
    | FLIGHT_PACKAGE_CONTROL_IDS
    | FLIGHT_PACKAGE_GUIDANCE_IDS
    | FLIGHT_PACKAGE_ALLOCATION_IDS
)


def _manifest_algorithm_ids() -> set[str]:
    """Every ``algorithm:`` id declared by a ``*.deps.yaml`` under core_cpp/src.

    Mirrors ``tools/dependency_resolver.discover_manifests`` without importing
    the tool (keeps the test free of a tools/ sys.path dependency).
    """
    ids: set[str] = set()
    for path in _SRC_ROOT.rglob("*.deps.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "algorithm" in data:
            ids.add(data["algorithm"])
    return ids


def test_qualified_partition_is_exhaustive_and_disjoint() -> None:
    """Every qualified package backend is EITHER sliceable XOR never-slice.

    No id may fall through the cracks (→ a guard that does not exist → silent
    mis-slice) and none may be in both (→ ambiguous: guard-or-not?).
    """
    sliceable = set(SLICEABLE_ALGORITHM_TU)
    never = set(NEVER_SLICE_BACKENDS)

    overlap = sliceable & never
    assert not overlap, f"ids classified BOTH sliceable and never-slice: {sorted(overlap)}"

    uncovered = _FLIGHT_PACKAGE_UNION - (sliceable | never)
    assert not uncovered, (
        f"runnable backend ids with NO slice classification: {sorted(uncovered)} "
        "— add to SLICEABLE_ALGORITHM_TU or NEVER_SLICE_BACKENDS"
    )

    spurious = (sliceable | never) - _FLIGHT_PACKAGE_UNION
    assert not spurious, (
        "unqualified backends must not leave dormant board dispatch branches: "
        f"{sorted(spurious)}"
    )


def test_every_sliceable_id_maps_to_a_real_manifest() -> None:
    """Each sliceable backend's TU id resolves to an existing deps.yaml.

    A sliceable id whose manifest is missing is the ``pid-cascade``-style
    orphan trap: the resolver can't see the TU, so the derivation would
    mis-slice it. This is the gate that caught blocker #2.
    """
    manifest_ids = _manifest_algorithm_ids()
    missing = {
        backend: tu
        for backend, tu in SLICEABLE_ALGORITHM_TU.items()
        if tu not in manifest_ids
    }
    assert not missing, (
        f"sliceable backends whose manifest id is not a real deps.yaml: {missing} "
        "(known manifests: present; orphaned TU would silently mis-slice)"
    )


def test_pid_cascade_and_passthrough_are_never_slice() -> None:
    """The fallbacks must never be sliceable (slicing them bricks the binary).

    PIDCascadeAutopilot + PassthroughAutopilot live in the always-shipped
    control.cpp; pid-cascade additionally has no manifest (audit blocker #2).
    """
    for fallback in ("pid-cascade", "passthrough"):
        assert fallback in NEVER_SLICE_BACKENDS
        assert fallback not in SLICEABLE_ALGORITHM_TU


def test_pure_pursuit_and_lead_collision_share_a_tu() -> None:
    """The documented many-to-one: both map to pure_pursuit_guidance.

    lead-collision = PurePursuit with lead_collision=true, one TU. The guard
    macro must be ON if EITHER backend is selected — encoded by both keys
    pointing at the same manifest id.
    """
    assert SLICEABLE_ALGORITHM_TU["pure-pursuit"] == "pure_pursuit_guidance"
    assert SLICEABLE_ALGORITHM_TU["lead-collision"] == "pure_pursuit_guidance"


def test_include_flag_macro_derivation() -> None:
    """The guard macro is derived mechanically, never hand-listed (Rule #84)."""
    assert include_flag_macro("h_infinity_controller") == "JIHAD_INCLUDE_H_INFINITY_CONTROLLER"
    assert include_flag_macro("ekf15") == "JIHAD_INCLUDE_EKF15"
    assert include_flag_macro("optimal_pn_guidance") == "JIHAD_INCLUDE_OPTIMAL_PN_GUIDANCE"
    # every sliceable TU yields a well-formed, unique-per-TU macro
    macros = {include_flag_macro(tu) for tu in set(SLICEABLE_ALGORITHM_TU.values())}
    assert all(m.startswith("JIHAD_INCLUDE_") and m == m.upper() for m in macros)
    # distinct TUs → distinct macros (pure-pursuit/lead-collision collapse to one TU)
    assert len(macros) == len(set(SLICEABLE_ALGORITHM_TU.values()))


def test_nav_ids_are_identity_mapped() -> None:
    """SLICEABLE nav manifest ids == backend ids (no kebab/snake divergence).

    ``chain`` is flight-runnable but NEVER_SLICE (ChainNavigation lives in the
    always-shipped navigation.cpp TU), so it has no manifest id to map.
    """
    for nav in FLIGHT_PACKAGE_NAVIGATION_IDS:
        if nav in NEVER_SLICE_BACKENDS:
            continue
        assert SLICEABLE_ALGORITHM_TU[nav] == nav


def test_all_qualified_backends_need_no_extra_disable_flags() -> None:
    """The full qualified set has no dormant unqualified board branch."""
    assert sliced_include_defines(_FLIGHT_PACKAGE_UNION, seeker_kind="IR") == []


def test_sliced_include_defines_emits_only_omitted_tus() -> None:
    """A small qualified slice excludes exactly the other guarded TUs.

    fins is never-slice (not in the map → never emitted). The three sliceable
    selections keep their TUs; every other sliceable TU is guarded =0.
    seeker_kind=IR pins the seeker so this asserts the GNC-algorithm count only.
    """
    defs = sliced_include_defines(
        ["ekf15", "optimal-pn", "h-infinity", "fins"], seeker_kind="IR"
    )
    n_tus = len(set(SLICEABLE_ALGORITHM_TU.values()))
    assert len(defs) == n_tus - 3
    # every emitted token is MACRO=0 and the kept selections are NOT present
    assert all(d.endswith("=0") and d.startswith("JIHAD_INCLUDE_") for d in defs)
    for kept in ("JIHAD_INCLUDE_EKF15=0",
                 "JIHAD_INCLUDE_OPTIMAL_PN_GUIDANCE=0",
                 "JIHAD_INCLUDE_H_INFINITY_CONTROLLER=0"):
        assert kept not in defs


def test_sliced_include_defines_honours_many_to_one() -> None:
    """Selecting EITHER pure-pursuit or lead-collision keeps the shared TU."""
    for sel in (["pure-pursuit"], ["lead-collision"]):
        assert "JIHAD_INCLUDE_PURE_PURSUIT_GUIDANCE=0" not in sliced_include_defines(sel)


def test_sliced_include_defines_never_slice_never_emitted() -> None:
    """No never-slice backend can ever produce a =0 token (would brick binary)."""
    # An empty selection excludes every sliceable TU but NOTHING never-slice.
    everything_off = sliced_include_defines([])
    macros = {d.split("=")[0] for d in everything_off}
    for never in NEVER_SLICE_BACKENDS:
        assert include_flag_macro(never) not in macros


def test_seeker_slice_emits_only_unselected_seeker_drivers() -> None:
    """FlightGncPackage.seeker.kind keeps its driver; every other one is =0.

    IR is the only flight-linked seeker today. A non-IR / no-seeker mission
    drops it; an IR mission keeps it.
    """
    from m13_py.server.gnc_factories import SLICEABLE_SEEKER_DRIVER

    base = ["ekf15", "h-infinity", "optimal-pn"]
    ir_macro = include_flag_macro(SLICEABLE_SEEKER_DRIVER["IR"])  # JIHAD_INCLUDE_SEEKER_IR

    # IR selected → driver kept (macro NOT in the =0 set)
    assert f"{ir_macro}=0" not in sliced_include_defines(base, seeker_kind="IR")
    # no seeker / non-sliceable kind → driver dropped
    assert f"{ir_macro}=0" in sliced_include_defines(base, seeker_kind=None)
    assert f"{ir_macro}=0" in sliced_include_defines(base, seeker_kind="RF_active")
    # seeker slicing is orthogonal to the GNC algorithm slice count
    assert f"{ir_macro}=0" in sliced_include_defines(base, seeker_kind="Optical")


def test_check_binary_slim_signatures_cover_every_sliceable_macro() -> None:
    """The DCE gate's signature map matches the SSOT macro set exactly.

    ``tools/check_binary_slim.py::SLICE_SYMBOL_SIGNATURES`` is the nm-level
    blocklist asserting a sliced-out algorithm leaves no symbol. If a new
    sliceable algorithm is added to SLICEABLE_ALGORITHM_TU but not to the gate,
    the gate would silently pass a binary that still links it. This test fails
    loud on either direction of drift (Rule #84).
    """
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from tools.check_binary_slim import SLICE_SYMBOL_SIGNATURES
    from m13_py.server.gnc_factories import SLICEABLE_SEEKER_DRIVER

    expected = {
        include_flag_macro(tu)
        for tu in (set(SLICEABLE_ALGORITHM_TU.values()) | set(SLICEABLE_SEEKER_DRIVER.values()))
    }
    have = set(SLICE_SYMBOL_SIGNATURES)
    missing = expected - have
    spurious = have - expected
    assert not missing, f"sliceable macros with no DCE-gate signature: {sorted(missing)}"
    assert not spurious, f"DCE-gate signatures with no sliceable macro: {sorted(spurious)}"
    # every signature is a non-empty list of non-empty substrings
    assert all(sigs and all(isinstance(s, str) and s for s in sigs)
               for sigs in SLICE_SYMBOL_SIGNATURES.values())


if __name__ == "__main__":  # pragma: no cover
    sys.exit(__import__("pytest").main([__file__, "-v"]))
