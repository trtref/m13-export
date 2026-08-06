# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — `soft_tube` archetype Blender authoring script.

Archetype: ``soft_tube`` (shoulder-fired / disposable canister + CLU
family — e.g. FGM-148 Javelin's ``Command Launch Unit`` + disposable
launch tube). Shorter than ``tube``, fabric-wrapped composite,
mounted to a tactical command yoke rather than a tripod / pad.

Role: soft / flexible launch tube — disposable canister with a
command launch unit (CLU) hosting optics, fire-control, and the
operator interface.

This script authors EXACTLY 5 named parts (the Phase-2 acceptance
floor) into ``web/public/data/launchers/<category>/<id>/`` as
``model.glb`` + ``part.json`` pairs:

    1. host:     ``hosts/clu_yoke``           — CLU + tripod yoke
    2. primary:  ``tubes/soft_tube_body``     — fabric-wrapped tube
    3. hardware: ``hardware/clu_optical_box`` — thermal/optical box
    4. hardware: ``hardware/clu_battery_pack``— clip-on battery pack
    5. detail:   ``detail/clu_strap_harness`` — olive-drab carry strap

Plan: ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md``
§Phase 2, archetype ``soft_tube``.

Convention (see ``_common/_blender_helpers.py`` + ``_common/README.md``):
- 1 unit = 1 metre; +Y is the launcher's axial / vertical axis.
- ≥1 mm bevels via :func:`bevel_all_edges`; panel lines via
  :func:`make_panel_lines` (edge-loop creases, NOT textures).
- Hardware ring parts MUST get at least one :func:`add_bolt_ring`.
- Palette ``tactical`` (CLU is a field-deployed tactical platform).

Rule #38 honest scope: this script is AUTHORED — the GLBs are emitted
at runtime when Blender executes the ``__main__`` guard.  No Blender
process is launched here; the launcher loader keeps its
load-or-fallback contract until a maintainer renders the catalogue
(see ``[[blender-glb-pipeline-state]]``).
"""

from __future__ import annotations

import json
import os
import sys

# Relative import — every per-archetype script is sibling to ``_common``.
# In Blender stand-alone mode (``blender --background --python …``) the
# launcher dir is not on sys.path; insert it so the bare ``_common`` import
# resolves identically to the package-relative path the unit tests use.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from _common._blender_helpers import (  # noqa: E402
    LauncherPalettes,
    add_bolt_ring,
    assign_material_slot,
    bevel_all_edges,
    export_glb,
    make_panel_lines,
)

# ---------------------------------------------------------------------------
# Path helpers — resolve every GLB / part.json against the repo root so the
# script is invariant to Blender's CWD when launched headless.
# ---------------------------------------------------------------------------

_THIS_FILE = os.path.abspath(__file__)
# web/blender/launchers/soft_tube.py  ->  repo root is 3 levels up.
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(_THIS_FILE), "..", "..", ".."))
PUBLIC_DATA_ROOT = os.path.join(REPO_ROOT, "web", "public", "data", "launchers")

# Palette used by every part this archetype emits.
PALETTE_KEY = "tactical"
PALETTE = LauncherPalettes[PALETTE_KEY]


def _out_folder(category: str, part_id: str) -> str:
    """Folder under ``web/public/data/launchers/{category}/{part_id}/``."""
    return os.path.join(PUBLIC_DATA_ROOT, category, part_id)


def _model_path(category: str, part_id: str) -> str:
    return os.path.join(_out_folder(category, part_id), "model.glb")


def write_part_json(category: str, part_id: str, contract: dict) -> str:
    """Emit the part.json contract alongside the part's ``model.glb``.

    Mirrors the rocket-side precedent at
    ``web/public/data/parts/nosecones/haack/part.json``: sorted keys,
    2-space indent. The loader (``launcherPartsLibrary.ts``) reads this
    contract URL to decide ``partClass`` / ``scaleAxes`` / ``mountPoints``
    / ``detailScale``.
    """
    folder = _out_folder(category, part_id)
    os.makedirs(folder, exist_ok=True)
    out_path = os.path.join(folder, "part.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, indent=2, sort_keys=True)
    return out_path


# ---------------------------------------------------------------------------
# Lazy bpy accessor — keeps this module review-importable without Blender.
# ---------------------------------------------------------------------------

def _bpy():
    import bpy  # type: ignore[import-not-found]
    return bpy


def _new_collection(name: str):
    """Fresh collection so each build_* exports a clean sub-scene."""
    bpy = _bpy()
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
    return col


def _link(obj, collection) -> None:
    """Move ``obj`` from the default scene collection into ``collection``."""
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    collection.objects.link(obj)


# ===========================================================================
# Part 1/5 — HOST: ``hosts/clu_yoke``
# Command Launch Unit yoke + tripod stub. Pure-scale (the silhouette is
# fixed; the operator scales it via the ``host_size`` cfg field group
# rather than authoring the yoke's bone geometry).
# ===========================================================================

def build_clu_yoke() -> int:
    """Author the CLU yoke + tripod-stub host."""
    bpy = _bpy()
    col = _new_collection("clu_yoke")

    # Yoke saddle — a low cuboid the operator's shoulders / cheek
    # registers against; this is the visual anchor of the CLU.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.18, 0.0))
    saddle = bpy.context.active_object
    saddle.name = "clu_yoke_saddle"
    saddle.scale = (0.28, 0.06, 0.18)  # 0.56 m wide, 60 mm tall, 36 cm deep
    _link(saddle, col)
    assign_material_slot(saddle, "host")
    bevel_all_edges(saddle, width_m=0.004)
    # Two longitudinal panel lines across the saddle top — etched, not painted.
    make_panel_lines(saddle, [(0, 1, 2, 3), (4, 5, 6, 7)])

    # Front grip pylon — rectangular column dropping below the saddle.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.12))
    grip = bpy.context.active_object
    grip.name = "clu_yoke_grip"
    grip.scale = (0.04, 0.18, 0.04)
    _link(grip, col)
    assign_material_slot(grip, "secondary")
    bevel_all_edges(grip, width_m=0.002)

    # Rear stock pylon — mirrors the grip for shoulder stability.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, -0.12))
    stock = bpy.context.active_object
    stock.name = "clu_yoke_stock"
    stock.scale = (0.04, 0.16, 0.04)
    _link(stock, col)
    assign_material_slot(stock, "secondary")
    bevel_all_edges(stock, width_m=0.002)

    # Tripod stub — short pin underneath that the field tripod docks to.
    bpy.ops.mesh.primitive_cylinder_add(radius=0.02, depth=0.08, vertices=16,
                                        location=(0.0, -0.08, 0.0))
    stub = bpy.context.active_object
    stub.name = "clu_yoke_tripod_stub"
    _link(stub, col)
    assign_material_slot(stub, "hardware")
    bevel_all_edges(stub, width_m=0.001)

    # Export.
    out_path = _model_path("hosts", "clu_yoke")
    export_glb(col, out_path)

    write_part_json(
        "hosts", "clu_yoke",
        {
            "partClass": "pure-scale",
            # Saddle 0.36 m deep total.
            "nativeAxial": 0.36,
            # Saddle 0.56 m wide ⇒ half-width 0.28 m (largest lateral extent).
            "nativeRadius": 0.28,
            "scaleAxes": {"xz": "host_size", "y": "host_size"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                # Where the soft_tube_body primary structure docks atop the yoke.
                {"name": "attach_point", "position": [0.0, 0.24, 0.0]},
            ],
            "detailScale": 1.0,
        },
    )
    return os.path.getsize(out_path)


# ===========================================================================
# Part 2/5 — PRIMARY STRUCTURE: ``tubes/soft_tube_body``
# Shape-parametric: the silhouette (length × bore) carries physical
# meaning — operator-authored ``tube_length_m`` and ``bore_diameter_m``
# stretch the silhouette directly, NOT via pure scaling of a fixed mesh.
# Native dimensions match the soft_tube fallback in ``buildSoftTube``
# (length 1.1 m, bore 127 mm — line 882 of ``buildLauncher.ts``).
# ===========================================================================

def build_soft_tube_body() -> int:
    """Author the fabric-wrapped composite launch tube body."""
    bpy = _bpy()
    col = _new_collection("soft_tube_body")

    native_length = 1.1            # metres, axial along +Y
    native_radius = 0.127 * 0.5    # 127 mm bore ⇒ 63.5 mm radius

    # Tube body — cylinder along +Y.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius,
        depth=native_length,
        vertices=24,
        location=(0.0, native_length * 0.5, 0.0),
    )
    body = bpy.context.active_object
    body.name = "soft_tube_body"
    # Re-orient: primitive_cylinder_add defaults to +Z axial, rotate to +Y.
    import math as _math
    body.rotation_euler = (_math.radians(90.0), 0.0, 0.0)
    _link(body, col)
    assign_material_slot(body, "primary")
    bevel_all_edges(body, width_m=0.0015)

    # Forward end-cap fabric wrap — slightly larger disc at the muzzle.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius * 1.06,
        depth=0.020,
        vertices=24,
        location=(0.0, native_length - 0.010, 0.0),
    )
    muzzle = bpy.context.active_object
    muzzle.name = "soft_tube_body_muzzle_wrap"
    muzzle.rotation_euler = (_math.radians(90.0), 0.0, 0.0)
    _link(muzzle, col)
    assign_material_slot(muzzle, "secondary")
    bevel_all_edges(muzzle, width_m=0.001)

    # Rear end-cap fabric wrap — same idea at the breech.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=native_radius * 1.06,
        depth=0.020,
        vertices=24,
        location=(0.0, 0.010, 0.0),
    )
    breech = bpy.context.active_object
    breech.name = "soft_tube_body_breech_wrap"
    breech.rotation_euler = (_math.radians(90.0), 0.0, 0.0)
    _link(breech, col)
    assign_material_slot(breech, "secondary")
    bevel_all_edges(breech, width_m=0.001)

    # Export.
    out_path = _model_path("tubes", "soft_tube_body")
    export_glb(col, out_path)

    write_part_json(
        "tubes", "soft_tube_body",
        {
            "partClass": "shape-parametric",
            "nativeAxial": native_length,
            "nativeRadius": native_radius,
            # Operator-authored fields per ``buildLauncher.ts`` line 882:
            #   tube_length_m  → axial stretch (y)
            #   bore_diameter_m → diametral stretch (xz)
            "scaleAxes": {"xz": "diameter", "y": "tube_length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                {"name": "tip", "position": [0.0, native_length, 0.0]},
            ],
            "detailScale": 1.0,
        },
    )
    return os.path.getsize(out_path)


# ===========================================================================
# Part 3/5 — HARDWARE RING #1: ``hardware/clu_optical_box``
# Thermal / day-optic sight box clipped atop the CLU yoke. Pure-scale.
# Hardware-class ⇒ at least one bolt ring per the task contract.
# ===========================================================================

def build_clu_optical_box() -> int:
    """Author the thermal/optical sight box atop the CLU yoke."""
    bpy = _bpy()
    col = _new_collection("clu_optical_box")

    # Sight box body — a low rectangular block.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    box = bpy.context.active_object
    box.name = "clu_optical_box_body"
    box.scale = (0.10, 0.06, 0.16)   # 200 × 120 × 320 mm
    _link(box, col)
    assign_material_slot(box, "secondary")
    bevel_all_edges(box, width_m=0.0025)
    # Two horizontal panel etches — top and side seam.
    make_panel_lines(box, [(0, 1, 2, 3), (4, 5, 6, 7)])

    # Front objective lens — small cylinder facing -Z (toward the target).
    bpy.ops.mesh.primitive_cylinder_add(radius=0.035, depth=0.04, vertices=20,
                                        location=(0.0, 0.0, -0.18))
    lens = bpy.context.active_object
    lens.name = "clu_optical_box_objective"
    import math as _math
    lens.rotation_euler = (_math.radians(90.0), 0.0, 0.0)
    _link(lens, col)
    assign_material_slot(lens, "hardware")
    bevel_all_edges(lens, width_m=0.001)

    # Bolt ring — 4 fasteners around the objective lens collar.
    add_bolt_ring(
        parent=lens,
        ring_radius_m=0.040,
        count=4,
        bolt_diameter_m=0.005,
        axis="Z",
    )

    # Export.
    out_path = _model_path("hardware", "clu_optical_box")
    export_glb(col, out_path)

    write_part_json(
        "hardware", "clu_optical_box",
        {
            "partClass": "pure-scale",
            # Largest extent along the box's Z axis (320 mm box depth).
            "nativeAxial": 0.32,
            # Half-width of the box's widest lateral axis (X = 200 mm wide).
            "nativeRadius": 0.10,
            "scaleAxes": {"xz": "host_size", "y": "host_size"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            # Hardware part — counter-scale so the box stays a sensible size
            # even when the CLU yoke is enlarged for a custom variant.
            "detailScale": 0.5,
        },
    )
    return os.path.getsize(out_path)


# ===========================================================================
# Part 4/5 — HARDWARE RING #2: ``hardware/clu_battery_pack``
# Externally clipped battery pack hanging off the CLU's side.
# Pure-scale, hardware-class ⇒ at least one bolt ring.
# ===========================================================================

def build_clu_battery_pack() -> int:
    """Author the clip-on battery pack for the CLU."""
    bpy = _bpy()
    col = _new_collection("clu_battery_pack")

    # Battery body — a portrait-format brick clipped to the yoke side.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    body = bpy.context.active_object
    body.name = "clu_battery_pack_body"
    body.scale = (0.05, 0.10, 0.07)  # 100 × 200 × 140 mm
    _link(body, col)
    assign_material_slot(body, "secondary")
    bevel_all_edges(body, width_m=0.0025)
    # Single longitudinal etch down the spine.
    make_panel_lines(body, [(0, 1, 2, 3)])

    # Clip ring — short collar where the battery latches onto the yoke.
    bpy.ops.mesh.primitive_cylinder_add(radius=0.025, depth=0.015, vertices=16,
                                        location=(0.045, 0.0, 0.0))
    clip = bpy.context.active_object
    clip.name = "clu_battery_pack_clip"
    import math as _math
    clip.rotation_euler = (0.0, _math.radians(90.0), 0.0)
    _link(clip, col)
    assign_material_slot(clip, "hardware")
    bevel_all_edges(clip, width_m=0.001)

    # Bolt ring — 6 small bolts around the clip collar.
    add_bolt_ring(
        parent=clip,
        ring_radius_m=0.030,
        count=6,
        bolt_diameter_m=0.005,
        axis="X",
    )

    # Export.
    out_path = _model_path("hardware", "clu_battery_pack")
    export_glb(col, out_path)

    write_part_json(
        "hardware", "clu_battery_pack",
        {
            "partClass": "pure-scale",
            "nativeAxial": 0.20,
            "nativeRadius": 0.07,
            "scaleAxes": {"xz": "host_size", "y": "host_size"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return os.path.getsize(out_path)


# ===========================================================================
# Part 5/5 — DETAIL / ACCENT BAND: ``detail/clu_strap_harness``
# Olive-drab carry-strap loops that wrap the soft tube body. Pure-scale,
# detail-class — accent palette material.
# ===========================================================================

def build_clu_strap_harness() -> int:
    """Author the carry-strap loops (olive-drab accent band)."""
    bpy = _bpy()
    col = _new_collection("clu_strap_harness")

    import math as _math
    band_radius = 0.066   # just outside the soft-tube body radius (63.5 mm)
    band_thickness = 0.010

    # Forward strap loop.
    bpy.ops.mesh.primitive_torus_add(
        major_radius=band_radius,
        minor_radius=band_thickness,
        major_segments=24,
        minor_segments=8,
        location=(0.0, 0.30, 0.0),
    )
    front = bpy.context.active_object
    front.name = "clu_strap_harness_front"
    front.rotation_euler = (_math.radians(90.0), 0.0, 0.0)
    _link(front, col)
    assign_material_slot(front, "accent")
    bevel_all_edges(front, width_m=0.001)

    # Rear strap loop.
    bpy.ops.mesh.primitive_torus_add(
        major_radius=band_radius,
        minor_radius=band_thickness,
        major_segments=24,
        minor_segments=8,
        location=(0.0, 0.80, 0.0),
    )
    rear = bpy.context.active_object
    rear.name = "clu_strap_harness_rear"
    rear.rotation_euler = (_math.radians(90.0), 0.0, 0.0)
    _link(rear, col)
    assign_material_slot(rear, "accent")
    bevel_all_edges(rear, width_m=0.001)

    # Linking strap — flat strip joining the two loops along +Y.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.066, 0.55, 0.0))
    strap = bpy.context.active_object
    strap.name = "clu_strap_harness_strap"
    strap.scale = (0.005, 0.25, 0.020)
    _link(strap, col)
    assign_material_slot(strap, "accent")
    bevel_all_edges(strap, width_m=0.001)

    # Export.
    out_path = _model_path("detail", "clu_strap_harness")
    export_glb(col, out_path)

    write_part_json(
        "detail", "clu_strap_harness",
        {
            "partClass": "pure-scale",
            "nativeAxial": 0.50,    # forward loop @ 0.30 m → rear loop @ 0.80 m
            "nativeRadius": band_radius + band_thickness,
            "scaleAxes": {"xz": "diameter", "y": "tube_length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return os.path.getsize(out_path)


# ---------------------------------------------------------------------------
# __main__ guard — run as ``blender --background --python soft_tube.py``.
# ---------------------------------------------------------------------------

# Public registry the orchestration script + future CI byte-budget gate
# can introspect without executing Blender.
PART_BUILDERS = (
    ("hosts",    "clu_yoke",          build_clu_yoke),
    ("tubes",    "soft_tube_body",    build_soft_tube_body),
    ("hardware", "clu_optical_box",   build_clu_optical_box),
    ("hardware", "clu_battery_pack",  build_clu_battery_pack),
    ("detail",   "clu_strap_harness", build_clu_strap_harness),
)


def _run_all() -> None:
    """Invoke every ``build_*`` in order, used by the __main__ guard."""
    for _category, _id, fn in PART_BUILDERS:
        fn()
    # One-line completion summary — the orchestration script greps for this.
    sys.stdout.write(
        "soft_tube authored: 5 parts (host + primary + 2 hardware + detail)\n"
    )
    sys.stdout.flush()


if __name__ == "__main__":
    _run_all()
