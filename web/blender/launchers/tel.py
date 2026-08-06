# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — Blender authoring script for the ``tel`` archetype.

Archetype
---------
``tel`` — **Transporter-Erector-Launcher** (Scud / Iskander family).

A truck chassis (MAZ-543-style 8x8) hosts a hydraulic erector arm that
lifts a single round from the stowed (horizontal) to the launch
(near-vertical) attitude on twin hydraulic rams; four outrigger jacks
plant the vehicle before erection. This script authors the 5 Level-2
kitbash parts (host + primary structure + 2 hardware rings + 1 accent
band) the runtime composer instances into the procedural skeleton at
the matching mount points.

The script is structured so a non-Blender static review can confirm
every callable matches the helper signatures in
``_common/_blender_helpers.py``; ``bpy`` is only touched inside the
``build_*`` functions, which the ``__main__`` guard invokes when
Blender drives this file via ``blender --background --python``.

Plan
----
``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md`` §Phase 2,
archetype #4 of 10.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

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
# Path resolution — repo-root anchored, mirroring the runtime URL convention
# ``/data/launchers/{category}/{id}/<file>`` documented in
# ``web/src/composers/launcherPartsLibrary.ts`` (partUrl / contractUrl).
# ---------------------------------------------------------------------------

# This file lives at: <repo>/web/blender/launchers/tel.py
# Repo root is therefore three parents up from __file__.
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir, os.pardir))
_LAUNCHERS_PUBLIC_ROOT = os.path.join(_REPO_ROOT, "web", "public", "data", "launchers")

# Palette key shared by every TEL part — the tactical field-deployed
# olive/steel set from ``LauncherPalettes`` (see helpers).
_PALETTE_KEY = "tactical"
_PALETTE = LauncherPalettes[_PALETTE_KEY]


def _out_dir(category: str, part_id: str) -> str:
    """Resolve the on-disk output folder for ``(category, id)``."""
    return os.path.join(_LAUNCHERS_PUBLIC_ROOT, category, part_id)


def _glb_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "model.glb")


def _contract_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "part.json")


# ---------------------------------------------------------------------------
# part.json contract writer (small inline helper, per spec §5)
# ---------------------------------------------------------------------------

def write_part_json(category: str, part_id: str, contract: dict[str, Any]) -> str:
    """Persist a ``part.json`` contract next to the part's ``model.glb``.

    The contract shape mirrors the precedent at
    ``web/public/data/parts/nosecones/haack/part.json`` and the runtime
    consumer in ``web/src/composers/launcherPartsLibrary.ts``: sorted
    keys, 2-space indent, trailing newline. Sorted keys keep diffs
    minimal when an archetype is re-authored.
    """
    if not category or not part_id:
        raise ValueError("write_part_json: category and id must be non-empty")
    out_path = _contract_path(category, part_id)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, sort_keys=True, indent=2)
        fh.write("\n")
    return out_path


def _bpy():
    """Import bpy lazily; mirrors the helper module's pattern."""
    import bpy  # type: ignore[import-not-found]
    return bpy


# ---------------------------------------------------------------------------
# HOST — tel_truck_chassis
# MAZ-543-style 8x8 chassis: ~8.5 m long, 2.5 m wide. The runtime
# composer scales this host by the operator-authored ``truck_length_m``
# / ``truck_width_m`` (see buildLauncher.ts buildTel).
# ---------------------------------------------------------------------------

def build_tel_truck_chassis() -> str:
    """Author the host truck chassis and emit GLB + part.json."""
    bpy = _bpy()
    category, part_id = "hosts", "tel_truck_chassis"

    # Native dimensions (metres) — match buildTel defaults.
    native_length = 8.5
    native_width = 2.5
    native_height = 1.2  # frame + axles, cab box stacked on top

    # Main chassis box: frame + load deck.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, native_height * 0.5))
    chassis = bpy.context.active_object
    chassis.name = "tel_truck_chassis"
    chassis.scale = (native_width, native_length, native_height)

    # Articulated cab box at the +Y nose end (driver compartment).
    cab_len = 1.8
    cab_h = 1.4
    bpy.ops.mesh.primitive_cube_add(
        size=1.0,
        location=(0.0, native_length * 0.5 - cab_len * 0.5, native_height + cab_h * 0.5),
    )
    cab = bpy.context.active_object
    cab.name = "tel_truck_chassis_cab"
    cab.scale = (native_width * 0.95, cab_len, cab_h)
    cab.parent = chassis

    # Eight wheels (4 axles x 2 sides) — pure visual cylinders.
    wheel_r = 0.55
    wheel_w = 0.35
    axle_count = 4
    axle_pitch = (native_length - 1.6) / (axle_count - 1)
    for axle_i in range(axle_count):
        y = -native_length * 0.5 + 0.8 + axle_i * axle_pitch
        for side in (-1, 1):
            bpy.ops.mesh.primitive_cylinder_add(
                radius=wheel_r,
                depth=wheel_w,
                vertices=16,
                location=(side * (native_width * 0.5 + wheel_w * 0.4), y, wheel_r),
                rotation=(0.0, 1.5708, 0.0),  # 90° about Y → wheel axis along X
            )
            w = bpy.context.active_object
            w.name = f"tel_truck_chassis_wheel_{axle_i}_{side}"
            w.parent = chassis
            assign_material_slot(w, "hardware")

    # Etched panel lines along the chassis sides — frame ribs at every
    # axle station. We mark the verts that form the side-rail edges.
    # Chassis is a unit cube scaled (W, L, H); its 8 corner verts are at
    # +/-0.5 of each axis. We crease the two long-edge pairs along +/-X.
    make_panel_lines(chassis, [(0, 1, 5, 4), (2, 3, 7, 6)])

    # Bevels first (apply via export_apply=True at export time).
    bevel_all_edges(chassis, width_m=0.003)
    bevel_all_edges(cab, width_m=0.002)

    # Named material slots — palette key swap happens at runtime.
    assign_material_slot(chassis, "host")
    assign_material_slot(cab, "secondary")

    # Export.
    glb_path = _glb_path(category, part_id)
    export_glb(chassis, glb_path)

    # Contract.
    write_part_json(
        category,
        part_id,
        {
            "partClass": "pure-scale",
            "nativeAxial": native_length,
            "nativeRadius": native_width * 0.5,
            "scaleAxes": {"xz": "host_size", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                # Erector arm docks just behind the cab on the deck.
                {"name": "attach_point", "position": [0.0, -1.0, native_height]},
            ],
            "detailScale": 1.0,
        },
    )
    return glb_path


# ---------------------------------------------------------------------------
# PRIMARY STRUCTURE — tel_erector_arm
# Hydraulic erector arm, ~7.5 m long. Cradle for one round, authored in
# its static stowed pose.
# ---------------------------------------------------------------------------

def build_tel_erector_arm() -> str:
    """Author the hydraulic erector arm (shape-parametric)."""
    bpy = _bpy()
    category, part_id = "erectors", "tel_erector_arm"

    native_length = 7.5
    native_radius = 0.35  # half-width of the I-beam cradle envelope

    # Cradle beam — a long box that hugs the round.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    arm = bpy.context.active_object
    arm.name = "tel_erector_arm"
    arm.scale = (native_radius * 2.0, native_length, native_radius * 1.2)

    # Trunnion housing at base (-Y end).
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius * 1.4,
        depth=native_radius * 2.6,
        vertices=20,
        location=(0.0, -native_length * 0.5, 0.0),
        rotation=(0.0, 1.5708, 0.0),  # cylinder along X (hinge pin axis)
    )
    trunnion = bpy.context.active_object
    trunnion.name = "tel_erector_arm_trunnion"
    trunnion.parent = arm

    # Tip clamp ring at +Y (forward saddle).
    bpy.ops.mesh.primitive_torus_add(
        major_radius=native_radius * 1.05,
        minor_radius=0.04,
        location=(0.0, native_length * 0.5, 0.0),
        rotation=(1.5708, 0.0, 0.0),  # torus in XZ plane facing +Y
    )
    tip_ring = bpy.context.active_object
    tip_ring.name = "tel_erector_arm_tip_ring"
    tip_ring.parent = arm

    # Etched panel lines down the cradle's flat top — single long crease
    # along the +Z top face.
    make_panel_lines(arm, [(4, 5, 7, 6)])

    bevel_all_edges(arm, width_m=0.002)
    bevel_all_edges(trunnion, width_m=0.0015)

    # Hardware-ring bolt detail around the trunnion (cradle pin).
    add_bolt_ring(trunnion, ring_radius_m=native_radius * 1.2, count=8, bolt_diameter_m=0.018, axis="X")

    # Materials.
    assign_material_slot(arm, "primary")
    assign_material_slot(trunnion, "secondary")
    assign_material_slot(tip_ring, "hardware")

    glb_path = _glb_path(category, part_id)
    export_glb(arm, glb_path)

    write_part_json(
        category,
        part_id,
        {
            # Silhouette length carries physical meaning (erector reach /
            # round length window) — Rule #85 shape-parametric.
            "partClass": "shape-parametric",
            "nativeAxial": native_length,
            "nativeRadius": native_radius,
            "scaleAxes": {"xz": "diameter", "y": "erector_length"},
            "mountPoints": [
                # Base = trunnion hinge pin (docks onto chassis attach_point).
                {"name": "base", "position": [0.0, -native_length * 0.5, 0.0]},
                # Tip = forward saddle (the round's nose end ride point).
                {"name": "tip", "position": [0.0, native_length * 0.5, 0.0]},
            ],
            "detailScale": 1.0,
        },
    )
    return glb_path


# ---------------------------------------------------------------------------
# HARDWARE RING #1 — tel_hydraulic_cylinder
# Twin hydraulic rams between chassis and arm root. Authored as ONE
# kit-piece (a single ram); the composer instances a mirrored pair.
# ---------------------------------------------------------------------------

def build_tel_hydraulic_cylinder() -> str:
    """Author one hydraulic ram with rod-end clevis."""
    bpy = _bpy()
    category, part_id = "hardware", "tel_hydraulic_cylinder"

    native_length = 1.6   # stowed length, cylinder + exposed rod stub
    native_radius = 0.08  # outer barrel radius

    # Outer barrel.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius,
        depth=native_length * 0.65,
        vertices=20,
        location=(0.0, -native_length * 0.175, 0.0),
        rotation=(1.5708, 0.0, 0.0),  # axis along Y (launcher convention)
    )
    barrel = bpy.context.active_object
    barrel.name = "tel_hydraulic_cylinder_barrel"

    # Rod sleeve (slimmer cylinder extending in +Y).
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius * 0.45,
        depth=native_length * 0.35,
        vertices=16,
        location=(0.0, native_length * 0.325, 0.0),
        rotation=(1.5708, 0.0, 0.0),
    )
    rod = bpy.context.active_object
    rod.name = "tel_hydraulic_cylinder_rod"
    rod.parent = barrel

    # Clevis end-eye at +Y rod tip.
    bpy.ops.mesh.primitive_torus_add(
        major_radius=native_radius * 0.55,
        minor_radius=0.012,
        location=(0.0, native_length * 0.5, 0.0),
        rotation=(0.0, 1.5708, 0.0),  # torus around X (pin direction)
    )
    eye = bpy.context.active_object
    eye.name = "tel_hydraulic_cylinder_eye"
    eye.parent = barrel

    bevel_all_edges(barrel, width_m=0.0015)
    bevel_all_edges(rod, width_m=0.0012)

    # Hardware-ring bolt circle on the gland (barrel +Y end-cap).
    # Required: hardware ring parts must carry at least one bolt ring.
    add_bolt_ring(barrel, ring_radius_m=native_radius * 0.85, count=8, bolt_diameter_m=0.010, axis="Y")

    assign_material_slot(barrel, "hardware")
    assign_material_slot(rod, "hardware")
    assign_material_slot(eye, "hardware")

    glb_path = _glb_path(category, part_id)
    export_glb(barrel, glb_path)

    write_part_json(
        category,
        part_id,
        {
            "partClass": "pure-scale",
            "nativeAxial": native_length,
            "nativeRadius": native_radius,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                # Base = barrel-end clevis (pins to chassis).
                {"name": "base", "position": [0.0, -native_length * 0.5, 0.0]},
            ],
            # Counter-scale instanced detail so the ram visually stays
            # the right size when the host scales up.
            "detailScale": 0.5,
        },
    )
    return glb_path


# ---------------------------------------------------------------------------
# HARDWARE RING #2 — tel_outrigger_jack
# Stabilizer outrigger jack — ONE kit-piece; the composer instances 4
# at the chassis corners in the authored planted pose.
# ---------------------------------------------------------------------------

def build_tel_outrigger_jack() -> str:
    """Author one outrigger jack (foot pad + leg)."""
    bpy = _bpy()
    category, part_id = "hardware", "tel_outrigger_jack"

    native_length = 1.0   # stowed leg length
    native_radius = 0.12  # leg outer radius

    # Vertical leg cylinder (extends along -Z when deployed; native pose
    # stowed = pointing along +Y at horizontal).
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius,
        depth=native_length,
        vertices=16,
        location=(0.0, 0.0, 0.0),
        rotation=(1.5708, 0.0, 0.0),  # axis along Y
    )
    leg = bpy.context.active_object
    leg.name = "tel_outrigger_jack_leg"

    # Foot pad disc at the -Y end (ground contact when erected).
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius * 2.4,
        depth=0.04,
        vertices=20,
        location=(0.0, -native_length * 0.5 - 0.02, 0.0),
        rotation=(1.5708, 0.0, 0.0),
    )
    foot = bpy.context.active_object
    foot.name = "tel_outrigger_jack_foot"
    foot.parent = leg

    bevel_all_edges(leg, width_m=0.0015)
    bevel_all_edges(foot, width_m=0.0015)

    # Hardware bolt ring securing the foot pad to the leg.
    add_bolt_ring(foot, ring_radius_m=native_radius * 1.5, count=6, bolt_diameter_m=0.010, axis="Y")

    assign_material_slot(leg, "secondary")
    assign_material_slot(foot, "hardware")

    glb_path = _glb_path(category, part_id)
    export_glb(leg, glb_path)

    write_part_json(
        category,
        part_id,
        {
            "partClass": "pure-scale",
            "nativeAxial": native_length,
            "nativeRadius": native_radius,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                # Base = top of leg (pins to chassis underside corner).
                {"name": "base", "position": [0.0, native_length * 0.5, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return glb_path


# ---------------------------------------------------------------------------
# DETAIL / ACCENT BAND — tel_camo_band
# Camo / unit-marking accent band along the chassis side. Authored as
# a thin curved strip that the composer pastes around the chassis flank
# at a configured Z height.
# ---------------------------------------------------------------------------

def build_tel_camo_band() -> str:
    """Author a flat accent strip running along the chassis side."""
    bpy = _bpy()
    category, part_id = "detail", "tel_camo_band"

    native_length = 8.5   # matches chassis native length
    native_half_w = 0.06  # band is ~12 cm tall

    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0.0, 0.0, 0.0))
    band = bpy.context.active_object
    band.name = "tel_camo_band"
    # Plane is XY by default; rotate 90° about Y so it stands as a YZ wall.
    band.rotation_euler = (1.5708, 0.0, 0.0)
    band.scale = (0.005, native_length, native_half_w * 2.0)

    # Etch a single panel-crease line running the band's length so the
    # bevel modifier reads the seam at 1080p.
    make_panel_lines(band, [(0, 1)])
    bevel_all_edges(band, width_m=0.0012)

    assign_material_slot(band, "accent")

    glb_path = _glb_path(category, part_id)
    export_glb(band, glb_path, byte_budget_bytes=50_000)

    write_part_json(
        category,
        part_id,
        {
            "partClass": "pure-scale",
            "nativeAxial": native_length,
            "nativeRadius": native_half_w,
            "scaleAxes": {"xz": "host_size", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return glb_path


# ---------------------------------------------------------------------------
# __main__ — invoked by ``blender --background --python web/blender/launchers/tel.py``
# ---------------------------------------------------------------------------

def _build_all() -> None:
    """Author every TEL part in declaration order (host → primary → 2 hardware → detail)."""
    build_tel_truck_chassis()
    build_tel_erector_arm()
    build_tel_hydraulic_cylinder()
    build_tel_outrigger_jack()
    build_tel_camo_band()
    print("tel authored: 5 parts (host + primary + 2 hardware + detail)")


if __name__ == "__main__":
    _build_all()
