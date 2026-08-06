# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — Blender authoring script for the ``silo`` launcher
archetype (underground missile silo: R-36 / Minuteman III).

Role
----
Vertical cold-launch, lidded apron, deep bore. The silo archetype
models a hardened underground launch installation: a reinforced
concrete blast-resistant apron at grade level, a deep cylindrical bore
lining the missile rests in, a sliding/articulated blast lid that
opens prior to ignition, a canister support collar at the top of the
bore, and yellow/black hazard stripes around the apron perimeter.

This script authors EXACTLY 5 parts (Phase 2 acceptance bar: ≥5
named parts per archetype = host + primary + 2 hardware + 1 detail):

    1. host:     ``silo_apron``           — reinforced concrete pad
    2. primary:  ``silo_bore_lining``     — cylindrical bore wall
    3. hardware: ``silo_blast_lid``       — articulated blast lid
    4. hardware: ``silo_canister_collar`` — top-of-bore canister collar
    5. detail:   ``silo_warning_stripes`` — yellow/black hazard band

Convention (mirrors ``web/blender/parts/_common/``)
---------------------------------------------------
* 1 unit = 1 metre.
* +Y axis = launcher vertical / launch axis (rocket-side convention,
  identical to ``buildLauncher.ts``).
* Per-part bevels ≥ 1 mm so they read at 1080p.
* Panel lines authored as edge-loop creases (NOT textures).
* Bolt rings as instanced cylinder hardware (counter-scaled via
  ``LauncherPartContract.detailScale``).
* Materials assigned via NAMED material slots; runtime palette swap is
  driven by ``LauncherSlotMeta.materialKey``. The silo uses the
  ``gantry`` palette (fixed industrial steel + safety accents).

Operator-authored scaling (matches ``buildLauncher.ts``)
--------------------------------------------------------
* ``silo_depth_m``     → ``y`` axis of ``silo_bore_lining``
* ``silo_diameter_m``  → ``xz`` axes of ``silo_bore_lining`` /
                         ``silo_canister_collar`` / ``silo_blast_lid``
* host_size           → ``xz`` axes of ``silo_apron`` /
                         ``silo_warning_stripes``

Hard scope
----------
* This script is AUTHORED in this commit; GLB rendering is deferred
  (see memory ``blender-glb-pipeline-state``). Run via
  ``blender --background --python web/blender/launchers/silo.py``
  to actually produce the GLBs + part.json contracts.
* DO NOT modify ``_common/_blender_helpers.py`` (SSOT, Phase A).
* DO NOT modify ``web/src/composers/*``.

Plan: ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md``
§Phase 2, archetype ``silo``.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

# Make the script work both as a relative module (``python -m
# web.blender.launchers.silo``) and as a stand-alone Blender script
# (``blender --background --python web/blender/launchers/silo.py``).
# In stand-alone mode ``__package__`` is unset and a relative import
# would raise; fall back to inserting the launcher root on sys.path.
try:
    from ._common._blender_helpers import (  # type: ignore[import-not-found]
        LauncherPalettes,
        add_bolt_ring,
        assign_material_slot,
        bevel_all_edges,
        export_glb,
        make_panel_lines,
    )
except ImportError:  # pragma: no cover — Blender stand-alone path
    _HERE = os.path.dirname(os.path.abspath(__file__))
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    from _common._blender_helpers import (  # type: ignore[import-not-found, no-redef]
        LauncherPalettes,
        add_bolt_ring,
        assign_material_slot,
        bevel_all_edges,
        export_glb,
        make_panel_lines,
    )


# ---------------------------------------------------------------------------
# Repo-root + URL helpers
# ---------------------------------------------------------------------------

# This file lives at ``<repo>/web/blender/launchers/silo.py``.
# Repo root = three ``dirname`` jumps up.
_REPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

# Runtime convention (see ``launcherPartsLibrary.ts`` lines 143-148):
#   /data/launchers/{category}/{id}/model.glb
#   /data/launchers/{category}/{id}/part.json
# On disk these resolve to ``web/public/data/launchers/...``.
_PUBLIC_DATA_LAUNCHERS = os.path.join(
    _REPO_ROOT, "web", "public", "data", "launchers"
)

# Silo is a fixed gantry / silo platform → ``gantry`` palette (industrial
# grey-steel with bright safety accents). The slot KEY ``"gantry"`` here
# is the palette family per the README convention; per-mesh slot names
# (``primary`` / ``hardware`` / ``accent`` / ``host``) live below.
_PALETTE_KEY = "gantry"
assert _PALETTE_KEY in LauncherPalettes, (
    f"silo: palette {_PALETTE_KEY!r} missing from LauncherPalettes — "
    "_blender_helpers.py drifted from the archetype contract"
)


def _out_paths(category: str, part_id: str) -> tuple[str, str]:
    """Resolve ``model.glb`` and ``part.json`` paths for a part."""
    out_dir = os.path.join(_PUBLIC_DATA_LAUNCHERS, category, part_id)
    return (
        os.path.join(out_dir, "model.glb"),
        os.path.join(out_dir, "part.json"),
    )


def write_part_json(category: str, part_id: str, contract: dict[str, Any]) -> str:
    """Write the ``part.json`` contract next to ``model.glb``.

    Mirrors the precedent at
    ``web/public/data/parts/nosecones/haack/part.json`` (sorted keys,
    2-space indent) so the contract diff is reviewable. Required keys
    are validated to honour the Phase 2 acceptance bar.
    """
    required = {
        "partClass",
        "nativeAxial",
        "nativeRadius",
        "scaleAxes",
        "mountPoints",
        "detailScale",
    }
    missing = required - contract.keys()
    if missing:
        raise ValueError(
            f"write_part_json({category}/{part_id}): missing keys {sorted(missing)}"
        )
    if contract["partClass"] not in ("pure-scale", "shape-parametric"):
        raise ValueError(
            f"write_part_json({category}/{part_id}): invalid partClass "
            f"{contract['partClass']!r}"
        )
    if not any(mp.get("name") == "base" for mp in contract["mountPoints"]):
        raise ValueError(
            f"write_part_json({category}/{part_id}): missing required "
            "'base' mount point at origin"
        )
    _, json_path = _out_paths(category, part_id)
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, indent=2, sort_keys=True)
    return json_path


# ---------------------------------------------------------------------------
# Part 1 / 5 — HOST: silo_apron
# ---------------------------------------------------------------------------

_APRON_CATEGORY = "hosts"
_APRON_ID = "silo_apron"
_APRON_RADIUS_M = 6.0
_APRON_THICKNESS_M = 0.6  # blast-resistant slab thickness


def build_silo_apron() -> int:
    """Build the reinforced concrete apron pad host (6 m radius slab).

    Geometry: a low cylinder at y=0 representing the at-grade blast
    apron. Panel lines etch the slab-pour seams (radial spokes) so it
    reads as poured-in-place reinforced concrete rather than a disc.
    """
    import bpy  # type: ignore[import-not-found]

    bpy.ops.mesh.primitive_cylinder_add(
        radius=_APRON_RADIUS_M,
        depth=_APRON_THICKNESS_M,
        vertices=64,
        location=(0.0, -_APRON_THICKNESS_M * 0.5, 0.0),
    )
    apron = bpy.context.active_object
    apron.name = _APRON_ID
    apron.rotation_euler = (1.5707963, 0.0, 0.0)  # +Y up convention

    # Etch four radial slab seams as crease panel lines. The cylinder
    # default vertex layout (Blender) lays the rim vertices around the
    # circumference; we pick the 0°, 90°, 180°, 270° spokes.
    n_rim = 64
    seam_pairs = [
        (0, n_rim),                  # 0° spoke (rim → centre cap)
        (n_rim // 4, n_rim + 1),     # 90° spoke
        (n_rim // 2, n_rim + 2),     # 180° spoke
        (3 * n_rim // 4, n_rim + 3), # 270° spoke
    ]
    make_panel_lines(apron, seam_pairs)
    bevel_all_edges(apron, width_m=0.005)
    assign_material_slot(apron, "host")

    glb_path, _ = _out_paths(_APRON_CATEGORY, _APRON_ID)
    size = export_glb(apron, glb_path)
    write_part_json(
        _APRON_CATEGORY,
        _APRON_ID,
        {
            "partClass": "pure-scale",
            "nativeAxial": _APRON_THICKNESS_M,
            "nativeRadius": _APRON_RADIUS_M,
            "scaleAxes": {"xz": "host_size", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                # Where the silo bore lining docks into the apron — at
                # grade level, on the apron's vertical axis.
                {"name": "attach_point", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 1.0,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 2 / 5 — PRIMARY STRUCTURE: silo_bore_lining
# ---------------------------------------------------------------------------

_BORE_CATEGORY = "tubes"
_BORE_ID = "silo_bore_lining"
_BORE_DEPTH_M = 25.0     # nativeAxial — silo depth
_BORE_RADIUS_M = 1.75    # nativeRadius — 3.5 m diameter / 2


def build_silo_bore_lining() -> int:
    """Build the cylindrical silo wall lining (25 m deep × 3.5 m Ø).

    This is a ``shape-parametric`` part: the silhouette carries
    physical meaning. Operator-authored ``silo_depth_m`` /
    ``silo_diameter_m`` scale the part along (Y) / (XZ); the runtime
    enhancer must NOT bake a fixed depth into the visual silhouette
    (Rule #85 — see ``launcher-preview-visual-clamp`` memory).
    """
    import bpy  # type: ignore[import-not-found]

    # Bore extends from grade (y=0) downward to -depth. The mesh is
    # authored at native depth; runtime scales it.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=_BORE_RADIUS_M,
        depth=_BORE_DEPTH_M,
        vertices=48,
        location=(0.0, -_BORE_DEPTH_M * 0.5, 0.0),
    )
    bore = bpy.context.active_object
    bore.name = _BORE_ID
    bore.rotation_euler = (1.5707963, 0.0, 0.0)  # +Y axial

    # Etch four horizontal stiffener rings down the bore as panel
    # lines (concrete pour-joints + reinforcement bands).
    # The cylinder's side strip vertices live at indices [0 .. 2*n_rim).
    n_rim = 48
    ring_pairs: list[tuple[int, ...]] = []
    for i in range(n_rim):
        nxt = (i + 1) % n_rim
        ring_pairs.append((i, nxt))                  # top rim
        ring_pairs.append((i + n_rim, nxt + n_rim))  # bottom rim
    make_panel_lines(bore, ring_pairs)
    bevel_all_edges(bore, width_m=0.003)
    assign_material_slot(bore, "primary")

    glb_path, _ = _out_paths(_BORE_CATEGORY, _BORE_ID)
    size = export_glb(bore, glb_path)
    write_part_json(
        _BORE_CATEGORY,
        _BORE_ID,
        {
            "partClass": "shape-parametric",
            "nativeAxial": _BORE_DEPTH_M,
            "nativeRadius": _BORE_RADIUS_M,
            # silo_depth_m drives Y, silo_diameter_m drives XZ — exact
            # field names from buildLauncher.ts §silo.
            "scaleAxes": {"xz": "diameter", "y": "silo_depth"},
            "mountPoints": [
                # Base sits at the silo floor (rocket tail rests here).
                {"name": "base", "position": [0.0, -_BORE_DEPTH_M, 0.0]},
                # Tip = top of bore at grade (where the canister
                # collar + blast lid mount).
                {"name": "tip", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 1.0,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 3 / 5 — HARDWARE RING #1: silo_blast_lid
# ---------------------------------------------------------------------------

_LID_CATEGORY = "lids"
_LID_ID = "silo_blast_lid"
_LID_RADIUS_M = 2.1            # slightly oversize vs bore (overhang)
_LID_THICKNESS_M = 0.35        # blast-rated slab
_LID_BOLT_RING_RADIUS_M = 1.9  # perimeter bolt circle


def build_silo_blast_lid() -> int:
    """Build the static blast lid in its closed authored pose."""
    import bpy  # type: ignore[import-not-found]

    bpy.ops.mesh.primitive_cylinder_add(
        radius=_LID_RADIUS_M,
        depth=_LID_THICKNESS_M,
        vertices=48,
        location=(0.0, _LID_THICKNESS_M * 0.5, 0.0),
    )
    lid = bpy.context.active_object
    lid.name = _LID_ID
    lid.rotation_euler = (1.5707963, 0.0, 0.0)  # +Y axial (slab normal up)

    # A pair of radial seams reading as the lid's reinforcement spine.
    make_panel_lines(lid, [(0, 24), (12, 36)])
    bevel_all_edges(lid, width_m=0.004)
    assign_material_slot(lid, "secondary")

    # Perimeter bolt ring — hardware ring contract: hardware-ring parts
    # MUST carry at least one bolt ring. Axis Y = bolts sit on top face.
    add_bolt_ring(
        lid,
        ring_radius_m=_LID_BOLT_RING_RADIUS_M,
        count=24,
        bolt_diameter_m=0.025,
        axis="Y",
    )

    glb_path, _ = _out_paths(_LID_CATEGORY, _LID_ID)
    size = export_glb(lid, glb_path)
    write_part_json(
        _LID_CATEGORY,
        _LID_ID,
        {
            "partClass": "pure-scale",
            "nativeAxial": _LID_THICKNESS_M,
            "nativeRadius": _LID_RADIUS_M,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                # Base = hinge pivot on the +X side of the bore rim.
                {"name": "base", "position": [_LID_RADIUS_M, 0.0, 0.0]},
            ],
            # Bolt-ring hardware counter-scales so detail does not balloon
            # with the host (memory: parts library mirror, Rule #85).
            "detailScale": 0.5,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 4 / 5 — HARDWARE RING #2: silo_canister_collar
# ---------------------------------------------------------------------------

_COLLAR_CATEGORY = "hardware"
_COLLAR_ID = "silo_canister_collar"
_COLLAR_OUTER_R_M = 2.0
_COLLAR_INNER_R_M = 1.75
_COLLAR_HEIGHT_M = 0.25
_COLLAR_BOLT_RING_R_M = 1.88


def build_silo_canister_collar() -> int:
    """Build the canister support collar that crowns the bore rim.

    A short cylinder at y=0 hugging the bore lining's outer rim. Two
    bolt rings (inner + outer) read as the canister tie-down hardware.
    """
    import bpy  # type: ignore[import-not-found]

    # Outer body of the collar.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=_COLLAR_OUTER_R_M,
        depth=_COLLAR_HEIGHT_M,
        vertices=48,
        location=(0.0, _COLLAR_HEIGHT_M * 0.5, 0.0),
    )
    collar = bpy.context.active_object
    collar.name = _COLLAR_ID
    collar.rotation_euler = (1.5707963, 0.0, 0.0)

    make_panel_lines(collar, [(0, 16, 32, 0)])
    bevel_all_edges(collar, width_m=0.003)
    assign_material_slot(collar, "hardware")

    # Two concentric bolt rings — hardware-ring contract minimum is one;
    # we add a second so the collar reads as a real tie-down assembly.
    add_bolt_ring(
        collar,
        ring_radius_m=_COLLAR_BOLT_RING_R_M,
        count=16,
        bolt_diameter_m=0.018,
        axis="Y",
    )
    add_bolt_ring(
        collar,
        ring_radius_m=(_COLLAR_INNER_R_M + _COLLAR_OUTER_R_M) * 0.5,
        count=16,
        bolt_diameter_m=0.014,
        axis="Y",
    )

    glb_path, _ = _out_paths(_COLLAR_CATEGORY, _COLLAR_ID)
    size = export_glb(collar, glb_path)
    write_part_json(
        _COLLAR_CATEGORY,
        _COLLAR_ID,
        {
            "partClass": "pure-scale",
            "nativeAxial": _COLLAR_HEIGHT_M,
            "nativeRadius": _COLLAR_OUTER_R_M,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 5 / 5 — DETAIL / ACCENT BAND: silo_warning_stripes
# ---------------------------------------------------------------------------

_STRIPES_CATEGORY = "detail"
_STRIPES_ID = "silo_warning_stripes"
_STRIPES_RING_R_M = 5.85          # just inside the apron perimeter
_STRIPES_BAND_WIDTH_M = 0.15      # painted stripe band width on the slab
_STRIPES_BAND_THICKNESS_M = 0.01  # raised paint coat


def build_silo_warning_stripes() -> int:
    """Build the yellow/black hazard band ringing the apron perimeter.

    Modelled as a thin toroidal-ish ring stripe (a flat annular cap on
    the apron's top face). The ``accent`` material slot is what the
    runtime palette swap colours yellow at load time.
    """
    import bpy  # type: ignore[import-not-found]

    bpy.ops.mesh.primitive_cylinder_add(
        radius=_STRIPES_RING_R_M,
        depth=_STRIPES_BAND_THICKNESS_M,
        vertices=72,
        location=(0.0, _STRIPES_BAND_THICKNESS_M * 0.5, 0.0),
    )
    stripes = bpy.context.active_object
    stripes.name = _STRIPES_ID
    stripes.rotation_euler = (1.5707963, 0.0, 0.0)

    # Eight radial chevron break-points etched as panel lines so the
    # band reads as a chevron-striped hazard zone rather than a plain ring.
    n_rim = 72
    chev = [
        (i, (i + 1) % n_rim)
        for i in range(0, n_rim, n_rim // 8)
    ]
    make_panel_lines(stripes, chev)
    bevel_all_edges(stripes, width_m=0.0015)
    assign_material_slot(stripes, "accent")

    glb_path, _ = _out_paths(_STRIPES_CATEGORY, _STRIPES_ID)
    size = export_glb(stripes, glb_path)
    write_part_json(
        _STRIPES_CATEGORY,
        _STRIPES_ID,
        {
            "partClass": "pure-scale",
            "nativeAxial": _STRIPES_BAND_THICKNESS_M,
            "nativeRadius": _STRIPES_RING_R_M,
            "scaleAxes": {"xz": "host_size", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            # Painted detail counter-scales with the apron so the
            # stripe width doesn't grow with operator host scaling.
            "detailScale": 0.5,
        },
    )
    return size


# ---------------------------------------------------------------------------
# __main__ guard
# ---------------------------------------------------------------------------

def _build_all() -> None:
    """Author every part in deterministic order."""
    builders = (
        ("hosts/silo_apron",                 build_silo_apron),
        ("tubes/silo_bore_lining",           build_silo_bore_lining),
        ("lids/silo_blast_lid",              build_silo_blast_lid),
        ("hardware/silo_canister_collar",    build_silo_canister_collar),
        ("detail/silo_warning_stripes",      build_silo_warning_stripes),
    )
    for label, fn in builders:
        size = fn()
        print(f"  · {label:40s} → {size:6d} B")
    print("silo authored: 5 parts (host + primary + 2 hardware + detail)")


if __name__ == "__main__":
    _build_all()
