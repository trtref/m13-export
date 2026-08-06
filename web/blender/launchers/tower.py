# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — Blender authoring script for the ``tower`` archetype.

Archetype : ``tower``
Role      : Gantry launch tower (Saturn V umbilical / Soyuz pad) —
            a fixed open-lattice steel tower with an umbilical swing-arm,
            a side-mounted personnel elevator cab, and a lightning rod
            mast crowning the top, anchored on a reinforced concrete pad.

Per Plan ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md``
§Phase 2 the tower ships the Phase-2 acceptance minimum of FIVE named
parts (host + primary structure + 2 hardware rings + 1 accent band):

    hosts     / tower_pad_base       — square reinforced pad (~25 m).
    masts     / tower_lattice        — open lattice steel tower (~70 m).
    hardware  / tower_umbilical_arm  — horizontal umbilical swing-arm.
    hardware  / tower_elevator_cab   — side-mounted personnel elevator.
    detail    / tower_lightning_mast — top lightning rod + aircraft lights.

Each part writes BOTH ``model.glb`` and ``part.json`` (the
``LauncherPartContract`` consumed by ``web/src/composers/
launcherPartsLibrary.ts``) into
``web/public/data/launchers/<category>/<id>/``.

Hard scope (Rule #38 honesty):
  * This script is AUTHORED only — no Blender is run here. GLB rendering
    is deferred per ``[[blender-glb-pipeline-state]]``.
  * Imports ``bpy`` lazily through the shared helpers so this file is
    review-importable in a non-Blender CI environment.
  * Does NOT modify the shared ``_common/_blender_helpers.py`` SSOT or
    any sibling archetype script or any composer.

Run as::

    blender --background --python web/blender/launchers/tower.py
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

try:
    from ._common._blender_helpers import (  # noqa: F401 — runtime helpers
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
    from _common._blender_helpers import (  # type: ignore[import-not-found, no-redef]  # noqa: F401
        LauncherPalettes,
        add_bolt_ring,
        assign_material_slot,
        bevel_all_edges,
        export_glb,
        make_panel_lines,
    )


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------

# This file lives at ``web/blender/launchers/tower.py``; the repo root is
# three directories up. All GLB + part.json outputs land under
# ``web/public/data/launchers/<category>/<id>/`` per the URL convention
# in ``launcherPartsLibrary.ts`` lines 143-148.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_THIS_DIR, "..", "..", ".."))


def _out_dir(category: str, part_id: str) -> str:
    return os.path.join(
        _REPO_ROOT, "web", "public", "data", "launchers", category, part_id
    )


def _glb_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "model.glb")


def write_part_json(category: str, part_id: str, contract: dict[str, Any]) -> str:
    """Persist the ``LauncherPartContract`` next to the part's GLB.

    Mirrors the rocket-side precedent
    (``web/public/data/parts/nosecones/haack/part.json``): sorted keys,
    2-space indent, trailing newline so the file is diff-stable.
    """
    out_dir = _out_dir(category, part_id)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "part.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return path


# ---------------------------------------------------------------------------
# Palette key for this archetype
# ---------------------------------------------------------------------------

# Fixed gantry / silo / tower platforms use the "gantry" palette
# (industrial grey-steel with bright safety accents) per the launcher
# palettes in ``_blender_helpers.py``.
_PALETTE_KEY = "gantry"


# ---------------------------------------------------------------------------
# Part 1/5 — HOST: tower_pad_base (square reinforced concrete pad)
# ---------------------------------------------------------------------------

def build_tower_pad_base() -> None:
    """Square ~25 m reinforced concrete pad with central flame trench."""
    import bpy  # type: ignore[import-not-found]

    category = "hosts"
    part_id = "tower_pad_base"

    half_w = 12.5   # 25 m square
    height = 1.0    # 1 m thick slab

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, height * 0.5, 0.0))
    pad = bpy.context.active_object
    pad.name = part_id
    pad.scale = (half_w * 2.0, height, half_w * 2.0)

    # Etched panel lines: cross-cut grooves across the slab top so the
    # bevel modifier (limit-method='WEIGHT') carves the joints.
    # Cube has 8 verts (indices 0..7); we crease the top-face quad ring
    # so the bevel reads at 1080p without textures.
    make_panel_lines(pad, [(0, 1, 2, 3, 0), (4, 5, 6, 7, 4)])

    # Visible chamfer on all edges.
    bevel_all_edges(pad, width_m=0.02)

    # Central flame trench — a sunken slot through the pad centre.
    bpy.ops.mesh.primitive_cube_add(
        size=1.0, location=(0.0, height * 0.5 + 0.001, 0.0)
    )
    trench = bpy.context.active_object
    trench.name = f"{part_id}_flame_trench"
    trench.scale = (6.0, height * 0.9, 1.5)
    bevel_all_edges(trench, width_m=0.01)
    assign_material_slot(trench, "secondary")
    trench.parent = pad

    assign_material_slot(pad, "host")
    export_glb(pad, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": height,
        "nativeRadius": half_w,
        "scaleAxes": {"xz": "host_size", "y": "tower_height"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            {"name": "attach_point", "position": [0.0, height, 0.0]},
        ],
        "detailScale": 1.0,
    })


# ---------------------------------------------------------------------------
# Part 2/5 — PRIMARY STRUCTURE: tower_lattice (open steel lattice)
# ---------------------------------------------------------------------------

def build_tower_lattice() -> None:
    """Open lattice steel tower, ~70 m tall, 12 m wide square cross-section."""
    import bpy  # type: ignore[import-not-found]

    category = "masts"
    part_id = "tower_lattice"

    height = 70.0
    half_w = 6.0   # 12 m square cross-section
    col_size = 0.55

    # Empty parent — collect the lattice members under one root.
    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 0.0))
    root = bpy.context.active_object
    root.name = part_id

    # Four corner columns (chamfered I-beam stand-ins).
    for sx in (-1, 1):
        for sz in (-1, 1):
            bpy.ops.mesh.primitive_cube_add(
                size=1.0, location=(sx * half_w, height * 0.5, sz * half_w)
            )
            col = bpy.context.active_object
            col.name = f"{part_id}_col_{'p' if sx > 0 else 'n'}{'p' if sz > 0 else 'n'}"
            col.scale = (col_size, height, col_size)
            bevel_all_edges(col, width_m=0.005)
            assign_material_slot(col, "primary")
            col.parent = root

    # Horizontal cross-bracing (5 levels).
    num_levels = 5
    for lvl in range(1, num_levels + 1):
        t = lvl / (num_levels + 1)
        y = height * t
        for sign in (-1, 1):
            # X-running braces at +Z and -Z walls.
            bpy.ops.mesh.primitive_cube_add(
                size=1.0, location=(0.0, y, sign * half_w)
            )
            bx = bpy.context.active_object
            bx.name = f"{part_id}_brace_x_{lvl}_{'p' if sign > 0 else 'n'}"
            bx.scale = (half_w * 2.0, 0.30, 0.30)
            bevel_all_edges(bx, width_m=0.003)
            assign_material_slot(bx, "secondary")
            bx.parent = root

            # Z-running braces at +X and -X walls.
            bpy.ops.mesh.primitive_cube_add(
                size=1.0, location=(sign * half_w, y, 0.0)
            )
            bz = bpy.context.active_object
            bz.name = f"{part_id}_brace_z_{lvl}_{'p' if sign > 0 else 'n'}"
            bz.scale = (0.30, 0.30, half_w * 2.0)
            bevel_all_edges(bz, width_m=0.003)
            assign_material_slot(bz, "secondary")
            bz.parent = root

    # Export the whole collection.
    export_glb(root, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "shape-parametric",
        "nativeAxial": height,
        "nativeRadius": half_w,
        "scaleAxes": {"xz": "host_size", "y": "tower_height"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            {"name": "tip", "position": [0.0, height, 0.0]},
        ],
        "detailScale": 1.0,
    })


# ---------------------------------------------------------------------------
# Part 3/5 — HARDWARE #1: tower_umbilical_arm (horizontal swing-arm)
# ---------------------------------------------------------------------------

def build_tower_umbilical_arm() -> None:
    """Horizontal umbilical swing-arm in its authored pose."""
    import bpy  # type: ignore[import-not-found]

    category = "hardware"
    part_id = "tower_umbilical_arm"

    arm_length = 8.0
    arm_width = 0.8
    arm_thick = 0.6
    hinge_radius = 0.35

    # Empty parent rooted at the hinge keeps the whole authored arm grouped.
    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 0.0))
    root = bpy.context.active_object
    root.name = part_id

    # Horizontal arm extending along +X from the hinge.
    bpy.ops.mesh.primitive_cube_add(
        size=1.0, location=(arm_length * 0.5, 0.0, 0.0)
    )
    arm = bpy.context.active_object
    arm.name = f"{part_id}_beam"
    arm.scale = (arm_length, arm_thick, arm_width)
    bevel_all_edges(arm, width_m=0.004)
    assign_material_slot(arm, "primary")
    arm.parent = root

    # Hinge boss — a short cylinder along +Y at the root.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=hinge_radius, depth=arm_thick * 1.2, vertices=20,
        location=(0.0, 0.0, 0.0),
    )
    hinge = bpy.context.active_object
    hinge.name = f"{part_id}_hinge"
    bevel_all_edges(hinge, width_m=0.003)
    assign_material_slot(hinge, "hardware")
    hinge.parent = root

    # Bolt ring around the hinge boss — Rule: hardware ring parts MUST
    # have at least one bolt ring.
    add_bolt_ring(
        hinge,
        ring_radius_m=hinge_radius * 0.75,
        count=8,
        bolt_diameter_m=0.04,
        axis="Y",
    )

    # Umbilical tip plate at the far end (where it docks the rocket).
    bpy.ops.mesh.primitive_cube_add(
        size=1.0, location=(arm_length, 0.0, 0.0)
    )
    tip = bpy.context.active_object
    tip.name = f"{part_id}_dock_plate"
    tip.scale = (0.3, arm_thick * 1.4, arm_width * 1.4)
    bevel_all_edges(tip, width_m=0.003)
    assign_material_slot(tip, "accent")
    tip.parent = root

    export_glb(root, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": arm_length,
        "nativeRadius": max(arm_width, arm_thick) * 0.5,
        "scaleAxes": {"xz": "host_size", "y": "tower_height"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            {"name": "dock", "position": [arm_length, 0.0, 0.0]},
        ],
        "detailScale": 0.5,
    })


# ---------------------------------------------------------------------------
# Part 4/5 — HARDWARE #2: tower_elevator_cab (side-mounted cab)
# ---------------------------------------------------------------------------

def build_tower_elevator_cab() -> None:
    """Side-mounted personnel elevator cab with bolt-ring mount flange."""
    import bpy  # type: ignore[import-not-found]

    category = "hardware"
    part_id = "tower_elevator_cab"

    cab_w = 2.0
    cab_h = 2.4
    cab_d = 1.6
    flange_radius = 0.6

    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 0.0))
    root = bpy.context.active_object
    root.name = part_id

    # Cab body — a chamfered box.
    bpy.ops.mesh.primitive_cube_add(
        size=1.0, location=(0.0, cab_h * 0.5, 0.0)
    )
    cab = bpy.context.active_object
    cab.name = f"{part_id}_body"
    cab.scale = (cab_w, cab_h, cab_d)
    # Etched panel lines along the four vertical edges so the doors read.
    make_panel_lines(cab, [(0, 4), (1, 5), (2, 6), (3, 7)])
    bevel_all_edges(cab, width_m=0.005)
    assign_material_slot(cab, "primary")
    cab.parent = root

    # Mount flange — a short cylinder bolting the cab onto the tower
    # column on the -Z side of the cab body.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=flange_radius, depth=0.10, vertices=24,
        location=(0.0, cab_h * 0.5, -cab_d * 0.5 - 0.05),
    )
    flange = bpy.context.active_object
    flange.name = f"{part_id}_flange"
    # Rotate so the cylinder axis runs along Z (into the tower wall).
    flange.rotation_euler = (1.5707963, 0.0, 0.0)
    bevel_all_edges(flange, width_m=0.002)
    assign_material_slot(flange, "hardware")
    flange.parent = root

    # Bolt ring on the mount flange (hardware ring → MUST have bolts).
    add_bolt_ring(
        flange,
        ring_radius_m=flange_radius * 0.75,
        count=12,
        bolt_diameter_m=0.025,
        axis="Z",
    )

    # Top warning beacon (small accent dome).
    bpy.ops.mesh.primitive_uv_sphere_add(
        radius=0.15, segments=12, ring_count=8,
        location=(0.0, cab_h + 0.10, 0.0),
    )
    beacon = bpy.context.active_object
    beacon.name = f"{part_id}_beacon"
    bevel_all_edges(beacon, width_m=0.002)
    assign_material_slot(beacon, "accent")
    beacon.parent = root

    export_glb(root, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": cab_h,
        "nativeRadius": max(cab_w, cab_d) * 0.5,
        "scaleAxes": {"xz": "host_size", "y": "tower_height"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            {"name": "flange", "position": [0.0, cab_h * 0.5, -cab_d * 0.5]},
        ],
        "detailScale": 0.5,
    })


# ---------------------------------------------------------------------------
# Part 5/5 — DETAIL / ACCENT BAND: tower_lightning_mast
# ---------------------------------------------------------------------------

def build_tower_lightning_mast() -> None:
    """Topmost lightning rod + aircraft-warning lights accent band."""
    import bpy  # type: ignore[import-not-found]

    category = "detail"
    part_id = "tower_lightning_mast"

    mast_height = 8.0
    mast_base_r = 0.20
    mast_tip_r = 0.04
    band_height = 0.30

    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 0.0))
    root = bpy.context.active_object
    root.name = part_id

    # Tapered lightning rod — a cone, axis along +Y.
    bpy.ops.mesh.primitive_cone_add(
        radius1=mast_base_r,
        radius2=mast_tip_r,
        depth=mast_height,
        vertices=16,
        location=(0.0, mast_height * 0.5, 0.0),
    )
    rod = bpy.context.active_object
    rod.name = f"{part_id}_rod"
    # Cones from primitive_cone_add are oriented along +Z; rotate to +Y.
    rod.rotation_euler = (1.5707963, 0.0, 0.0)
    bevel_all_edges(rod, width_m=0.002)
    assign_material_slot(rod, "primary")
    rod.parent = root

    # Accent band — a short cylinder at the rod's base painted in the
    # aircraft-warning hi-vis accent (palette key "accent").
    bpy.ops.mesh.primitive_cylinder_add(
        radius=mast_base_r * 1.20,
        depth=band_height,
        vertices=20,
        location=(0.0, band_height * 0.5, 0.0),
    )
    band = bpy.context.active_object
    band.name = f"{part_id}_band"
    bevel_all_edges(band, width_m=0.002)
    assign_material_slot(band, "accent")
    band.parent = root

    # Three aircraft-warning beacon lights spaced along the rod.
    for i, frac in enumerate((0.33, 0.66, 0.95)):
        bpy.ops.mesh.primitive_uv_sphere_add(
            radius=0.06, segments=10, ring_count=6,
            location=(0.0, mast_height * frac, 0.0),
        )
        light = bpy.context.active_object
        light.name = f"{part_id}_light_{i}"
        bevel_all_edges(light, width_m=0.001)
        assign_material_slot(light, "accent")
        light.parent = root

    export_glb(root, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": mast_height,
        "nativeRadius": mast_base_r,
        "scaleAxes": {"xz": "host_size", "y": "tower_height"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            {"name": "tip", "position": [0.0, mast_height, 0.0]},
        ],
        "detailScale": 1.0,
    })


# ---------------------------------------------------------------------------
# Main entry — author every part in order.
# ---------------------------------------------------------------------------

_BUILDERS = (
    build_tower_pad_base,
    build_tower_lattice,
    build_tower_umbilical_arm,
    build_tower_elevator_cab,
    build_tower_lightning_mast,
)


def main() -> None:
    for build in _BUILDERS:
        build()
    print("tower authored: 5 parts (host + primary + 2 hardware + detail)")


if __name__ == "__main__":
    main()
