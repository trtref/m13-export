# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — Blender authoring script for the ``aircraft_pylon`` archetype.

ROLE: aircraft underwing pylon launcher (precedent: AGM-84 Harpoon carried on
an F/A-18 wing pylon — fixed pylon with ejector hooks). The archetype models
a wing-stub host (a slice of NACA airfoil) onto which a fixed aerodynamic
pylon body docks, with a pair of ejector hooks (MAU-12 pattern), four sway
braces that grip the missile lugs, and NO-STEP / MAINT stencil accent
bands. The hooks articulate as a slider 0 → 1 at release; the wing-stub +
sway braces are pure-scale; the pylon body's silhouette carries physical
meaning (length scales with operator-authored ``pylon_drop_m``) so it is
``shape-parametric``.

Plan reference:
    ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md`` §Phase 2.

NOTE (Rule #38 honest scope): this file is AUTHORED only. GLB rendering is
deferred per the ``blender-glb-pipeline-state`` memory — running this script
requires Blender ≥ 3.6 and is not invoked by CI today. The ``__main__``
guard at the bottom is the documented run entry point:

    blender --background --python web/blender/launchers/aircraft_pylon.py
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Any

# Relative import — the shared foundation helpers live in ``_common/``.
# When invoked via ``blender --background --python <file>``, the parent
# directory of the script is NOT automatically on ``sys.path``; we add it
# so the relative ``from _common._blender_helpers import …`` resolves.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _common._blender_helpers import (  # noqa: E402  (path tweaked above)
    LauncherPalettes,
    add_bolt_ring,
    assign_material_slot,
    bevel_all_edges,
    export_glb,
    make_panel_lines,
)


# ---------------------------------------------------------------------------
# Repo root + output path resolution
#
# This file lives at ``web/blender/launchers/aircraft_pylon.py``; the GLBs +
# part.json contracts must land under ``web/public/data/launchers/<cat>/<id>/``.
# Resolve the repo root by walking three parents up from this file so the
# script is location-independent (worktree-safe).
# ---------------------------------------------------------------------------

_REPO_ROOT = os.path.abspath(os.path.join(_HERE, os.pardir, os.pardir, os.pardir))
_PUBLIC_LAUNCHERS = os.path.join(_REPO_ROOT, "web", "public", "data", "launchers")
_PALETTE_KEY = "aircraft"  # this archetype is airborne — light-grey gloss


def _out_dir(category: str, part_id: str) -> str:
    """Resolve ``web/public/data/launchers/<category>/<id>/`` under repo root."""
    return os.path.join(_PUBLIC_LAUNCHERS, category, part_id)


def _model_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "model.glb")


def _palette_seed(slot: str) -> dict[str, Any]:
    """Look up the authoring-time PBR factors for an ``aircraft`` slot."""
    return LauncherPalettes[_PALETTE_KEY][slot]


# ---------------------------------------------------------------------------
# Inline helper — write the per-part contract JSON next to the GLB.
#
# Mirrors the ``part.json`` precedent at
# ``web/public/data/parts/nosecones/haack/part.json`` and the
# ``LauncherPartContract`` shape consumed by the runtime loader (see
# ``web/src/composers/launcherPartsLibrary.ts``).
# ---------------------------------------------------------------------------

def write_part_json(category: str, part_id: str, contract: dict[str, Any]) -> str:
    """Serialise ``contract`` as ``part.json`` next to ``<id>/model.glb``."""
    folder = _out_dir(category, part_id)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "part.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return path


def _reset_scene() -> None:
    """Wipe the default Blender scene so each ``build_*`` is hermetic."""
    import bpy  # type: ignore[import-not-found]
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    # Also purge orphan meshes/materials so byte budget stays tight.
    for block in list(bpy.data.meshes):
        if block.users == 0:
            bpy.data.meshes.remove(block)
    for block in list(bpy.data.materials):
        if block.users == 0:
            bpy.data.materials.remove(block)


# ===========================================================================
# PART 1 — HOST: aircraft wing stub
#
# A ~3 m chord slice of NACA-style airfoil with a gray underside detail
# panel. Operator-authored ``carrier_wingspan_m`` scales the XZ extent
# (it's the wing slice, so XZ is the host-size axis); native +Y is the
# slice's vertical thickness (small, ~0.3 m).
# ===========================================================================

def build_aircraft_wing_stub() -> None:
    """Wing-stub host — a NACA-airfoil slice the pylon docks under."""
    import bpy  # type: ignore[import-not-found]
    _reset_scene()

    chord_m = 3.0          # along Z (wing chord, leading → trailing edge)
    span_m = 2.5           # along X (wing-span chunk modelled)
    thickness_m = 0.3      # along Y (airfoil thickness, peak)

    # Airfoil-ish: start from a cube, then shrink-wrap by editing the top
    # surface — Blender bevel-modifier carries the leading-edge rounding.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    wing = bpy.context.active_object
    wing.name = "aircraft_wing_stub"
    wing.scale = (span_m * 0.5, thickness_m * 0.5, chord_m * 0.5)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Panel-line creases along the bottom for the underside detail strip
    # (vertex indices 0-3 of a cube are the bottom face; we crease the
    # full bottom rectangle so the bevel modifier etches the seam).
    make_panel_lines(wing, [(0, 1, 3, 2, 0)])
    bevel_all_edges(wing, width_m=0.004)
    assign_material_slot(wing, "host")
    # Seed the slot with the aircraft palette host colour.
    seed = _palette_seed("host")
    mat = wing.material_slots["host"].material
    if mat and mat.node_tree:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = seed["baseColorFactor"]
            bsdf.inputs["Metallic"].default_value = seed["metallicFactor"]
            bsdf.inputs["Roughness"].default_value = seed["roughnessFactor"]

    export_glb(wing, _model_path("hosts", "aircraft_wing_stub"))

    write_part_json("hosts", "aircraft_wing_stub", {
        "partClass": "pure-scale",
        "nativeAxial": thickness_m,        # native +Y length (slice thickness)
        "nativeRadius": span_m * 0.5,      # half-span (XZ half-width)
        "scaleAxes": {"xz": "host_size", "y": "length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            # The pylon body docks under the wing — directly below the
            # mid-chord, at -Y by the slice's half-thickness.
            {"name": "attach_point", "position": [0.0, -thickness_m * 0.5, 0.0]},
        ],
        "detailScale": 1.0,
    })


# ===========================================================================
# PART 2 — PRIMARY STRUCTURE: pylon body
#
# Aerodynamic pylon body, ~1.6 m long along +Y (the launch / pylon-drop
# axis), with fairings fore and aft. Silhouette carries physical meaning
# (length encodes ``pylon_drop_m`` and the missile's CG offset), so this
# part is ``shape-parametric``.
# ===========================================================================

def build_pylon_body() -> None:
    """Pylon body — aerodynamic faired strut, ~1.6 m along +Y."""
    import bpy  # type: ignore[import-not-found]
    _reset_scene()

    length_m = 1.6         # native +Y length
    half_width_m = 0.06    # narrow side (X)
    half_depth_m = 0.22    # aerodynamic chord (Z, fore-aft)

    # Central faired body.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    body = bpy.context.active_object
    body.name = "pylon_body"
    body.scale = (half_width_m, length_m * 0.5, half_depth_m)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Fore + aft fairing taper — two small caps that read as the leading
    # and trailing fairings against the wing underside.
    for sign, tag in ((+1.0, "fore"), (-1.0, "aft")):
        bpy.ops.mesh.primitive_cone_add(
            vertices=16,
            radius1=half_depth_m * 0.95,
            radius2=0.005,
            depth=0.22,
            location=(0.0, length_m * 0.5 * 0.0, sign * (half_depth_m + 0.10)),
        )
        cap = bpy.context.active_object
        cap.name = f"pylon_body_fairing_{tag}"
        cap.rotation_euler = (math.radians(90), 0.0, 0.0)
        cap.parent = body
        assign_material_slot(cap, "secondary")

    # Panel-line creases along the side seams (cube edge loops top↔bottom).
    make_panel_lines(body, [(0, 4), (1, 5), (2, 6), (3, 7)])
    bevel_all_edges(body, width_m=0.003)
    assign_material_slot(body, "primary")

    seed = _palette_seed("primary")
    mat = body.material_slots["primary"].material
    if mat and mat.node_tree:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = seed["baseColorFactor"]
            bsdf.inputs["Metallic"].default_value = seed["metallicFactor"]
            bsdf.inputs["Roughness"].default_value = seed["roughnessFactor"]

    export_glb(body, _model_path("rails", "pylon_body"))

    write_part_json("rails", "pylon_body", {
        "partClass": "shape-parametric",
        "nativeAxial": length_m,
        "nativeRadius": half_depth_m,
        # Pylon body length tracks operator's ``pylon_drop_m``; XZ tracks
        # the missile diameter the pylon clamps onto.
        "scaleAxes": {"xz": "diameter", "y": "length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            # Tip = bottom of the pylon, where the missile lugs engage.
            {"name": "tip", "position": [0.0, -length_m, 0.0]},
        ],
        "detailScale": 1.0,
    })


# ===========================================================================
# PART 3 — HARDWARE RING #1: pylon ejector hooks
#
# A pair of static MAU-12-pattern ejector hooks. This part is hardware,
# so it MUST mount a bolt ring.
# ===========================================================================

def build_pylon_ejector_hooks() -> None:
    """Pair of MAU-12-pattern ejector hooks with a hardware bolt ring."""
    import bpy  # type: ignore[import-not-found]
    _reset_scene()

    ring_radius_m = 0.05   # cluster radius for the two hooks
    hook_length_m = 0.12
    hook_width_m = 0.02

    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 0.0))
    parent = bpy.context.active_object
    parent.name = "pylon_ejector_hooks"

    # Two hooks fore + aft (along Z, fore=+Z, aft=-Z).
    for sign, tag in ((+1.0, "fore"), (-1.0, "aft")):
        bpy.ops.mesh.primitive_cube_add(
            size=1.0,
            location=(0.0, -hook_length_m * 0.5, sign * 0.04),
        )
        hook = bpy.context.active_object
        hook.name = f"pylon_ejector_hook_{tag}"
        hook.scale = (hook_width_m, hook_length_m * 0.5, hook_width_m * 1.2)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        # Crease the inner clamping face for a sharp grip silhouette.
        make_panel_lines(hook, [(0, 1, 3, 2, 0)])
        bevel_all_edges(hook, width_m=0.0015)
        assign_material_slot(hook, "hardware")
        hook.parent = parent

    # Hardware bolt ring — anchors the hook carrier to the pylon body.
    add_bolt_ring(parent, ring_radius_m=ring_radius_m, count=6, axis="Y")

    export_glb(parent, _model_path("hardware", "pylon_ejector_hooks"))

    write_part_json("hardware", "pylon_ejector_hooks", {
        "partClass": "pure-scale",
        "nativeAxial": hook_length_m,
        "nativeRadius": ring_radius_m,
        "scaleAxes": {"xz": "diameter", "y": "length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
        ],
        # Counter-scale instanced detail (bolt ring stays visually fine
        # when the parent pylon scales up).
        "detailScale": 0.5,
    })


# ===========================================================================
# PART 4 — HARDWARE RING #2: pylon sway braces
#
# Four sway braces gripping the missile lugs (two fore, two aft, port +
# starboard). Pure-scale; instanced detail counter-scales.
# ===========================================================================

def build_pylon_sway_braces() -> None:
    """Four sway braces (fore/aft × port/stbd) gripping the missile lugs."""
    import bpy  # type: ignore[import-not-found]
    _reset_scene()

    ring_radius_m = 0.07
    brace_length_m = 0.08
    brace_width_m = 0.015

    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 0.0))
    parent = bpy.context.active_object
    parent.name = "pylon_sway_braces"

    # Four braces at ±X (port/stbd) × ±Z (fore/aft) offsets.
    for x_sign, x_tag in ((+1.0, "stbd"), (-1.0, "port")):
        for z_sign, z_tag in ((+1.0, "fore"), (-1.0, "aft")):
            bpy.ops.mesh.primitive_cube_add(
                size=1.0,
                location=(x_sign * 0.045, -brace_length_m * 0.5, z_sign * 0.10),
            )
            brace = bpy.context.active_object
            brace.name = f"pylon_sway_brace_{z_tag}_{x_tag}"
            brace.scale = (brace_width_m, brace_length_m * 0.5, brace_width_m * 0.9)
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            make_panel_lines(brace, [(0, 1), (2, 3)])
            bevel_all_edges(brace, width_m=0.0012)
            assign_material_slot(brace, "hardware")
            brace.parent = parent

    # Hardware bolt ring — mirrors the ejector-hook ring on the pylon's
    # lug-bearing face.
    add_bolt_ring(parent, ring_radius_m=ring_radius_m, count=8, axis="Y")

    export_glb(parent, _model_path("hardware", "pylon_sway_braces"))

    write_part_json("hardware", "pylon_sway_braces", {
        "partClass": "pure-scale",
        "nativeAxial": brace_length_m,
        "nativeRadius": ring_radius_m,
        "scaleAxes": {"xz": "diameter", "y": "length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
        ],
        "detailScale": 0.5,
    })


# ===========================================================================
# PART 5 — DETAIL / ACCENT BAND: pylon stencils
#
# NO-STEP / MAINT panel stencils as a flat band wrapping the pylon body
# upper-fore section. Pure-scale; no bolt ring (stencils aren't hardware).
# ===========================================================================

def build_pylon_stencils() -> None:
    """NO-STEP / MAINT stencil accent band around the pylon body."""
    import bpy  # type: ignore[import-not-found]
    _reset_scene()

    band_length_m = 0.08
    band_radius_m = 0.07

    bpy.ops.mesh.primitive_cylinder_add(
        radius=band_radius_m,
        depth=band_length_m,
        vertices=24,
        location=(0.0, -0.1, 0.0),
    )
    band = bpy.context.active_object
    band.name = "pylon_stencils"
    band.rotation_euler = (math.radians(90), 0.0, 0.0)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

    # Crease the two end-circles so the panel-line bevel reads as the
    # stencil top + bottom edges.
    n_verts = len(band.data.vertices)
    top_ring = tuple(range(0, n_verts // 2))
    bottom_ring = tuple(range(n_verts // 2, n_verts))
    make_panel_lines(band, [top_ring + (top_ring[0],), bottom_ring + (bottom_ring[0],)])
    bevel_all_edges(band, width_m=0.0012)
    assign_material_slot(band, "accent")

    seed = _palette_seed("accent")
    mat = band.material_slots["accent"].material
    if mat and mat.node_tree:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = seed["baseColorFactor"]
            bsdf.inputs["Metallic"].default_value = seed["metallicFactor"]
            bsdf.inputs["Roughness"].default_value = seed["roughnessFactor"]

    export_glb(band, _model_path("detail", "pylon_stencils"))

    write_part_json("detail", "pylon_stencils", {
        "partClass": "pure-scale",
        "nativeAxial": band_length_m,
        "nativeRadius": band_radius_m,
        "scaleAxes": {"xz": "diameter", "y": "length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
        ],
        # Stencils are decals — keep them readable when the parent scales.
        "detailScale": 0.5,
    })


# ===========================================================================
# __main__ — invoked via ``blender --background --python <this file>``
# ===========================================================================

def _build_all() -> None:
    build_aircraft_wing_stub()
    build_pylon_body()
    build_pylon_ejector_hooks()
    build_pylon_sway_braces()
    build_pylon_stencils()


if __name__ == "__main__":
    _build_all()
    print("aircraft_pylon authored: 5 parts (host + primary + 2 hardware + detail)")
