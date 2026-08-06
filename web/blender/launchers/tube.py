# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — `tube` archetype Blender authoring script.

Role: rigid launch tube (LAW / RPG-style) — single-shot disposable
canister with a cylindrical bore, body-borne by the operator on a
shoulder rest with foam pad + canvas strap. Iron sights (front / rear
peep) fold flat to the body; a textured rubber grip panel runs along
the underside for control during firing.

This script authors EXACTLY 5 parts per the Phase 2 acceptance bar
(see PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md
§Phase 2 — ≥5 named parts: host + primary structure + 2 hardware
rings + 1 accent band):

  1. hosts/shoulder_rest          — foam pad + canvas strap (light,
                                    body-borne; pure-scale).
  2. tubes/launch_tube_body       — rigid composite tube, ~1.1 m long,
                                    127 mm bore, end caps (shape-
                                    parametric — silhouette tracks
                                    `tube_length_m` × `bore_diameter_m`
                                    from `buildLauncher.ts::buildTube`).
  3. hardware/tube_front_sight    — flip-up iron sight (front blade).
  4. hardware/tube_rear_sight     — flip-up iron sight (rear peep
                                    aperture).
  5. detail/tube_grip_panel       — textured rubber grip panel along
                                    the underside (accent band).

Each part also emits a sibling `part.json` `LauncherPartContract`
contract — same folder as `model.glb` — consumed at runtime by the
loader (`web/src/composers/launcherPartsLibrary.ts`).

Convention (matches `_common/README.md` and `_blender_helpers.py`):
  * 1 unit = 1 metre.
  * +Y axis along the launcher's launch axis (rocket-side parity).
  * ≥ 1 mm bevels so edges read at 1080p.
  * Panel lines authored as edge-loop creases, NOT textures.
  * Material via named slots — palette key = "tactical" (field-
    deployed) for every part on this archetype.
  * Byte budget: 50 KB target / 200 KB cap per GLB.

Rule #38 honest scope: this script does NOT run Blender — GLB
rendering is deferred per [[blender-glb-pipeline-state]]. The file is
authored so a future agent / CI Blender step can invoke
``blender --background --python web/blender/launchers/tube.py``.

Plan: ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md``
§Phase 2 — archetype `tube`.
"""

from __future__ import annotations

import json
import os
import sys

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
# Path resolution — repo root is four levels up from this file:
#   <repo>/web/blender/launchers/tube.py  →  <repo>
# Both the GLB and the sibling part.json land under
#   <repo>/web/public/data/launchers/<category>/<id>/.
# ---------------------------------------------------------------------------

_THIS_FILE = os.path.abspath(__file__)
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(_THIS_FILE), "..", "..", ".."))
ASSET_ROOT = os.path.join(REPO_ROOT, "web", "public", "data", "launchers")
PALETTE_KEY = "tactical"


def _asset_dir(category: str, part_id: str) -> str:
    """Resolve <repo>/web/public/data/launchers/<category>/<id>/."""
    return os.path.join(ASSET_ROOT, category, part_id)


def _glb_path(category: str, part_id: str) -> str:
    return os.path.join(_asset_dir(category, part_id), "model.glb")


def _contract_path(category: str, part_id: str) -> str:
    return os.path.join(_asset_dir(category, part_id), "part.json")


def write_part_json(category: str, part_id: str, contract: dict) -> str:
    """Emit the `LauncherPartContract` JSON next to the part's GLB."""
    out = _contract_path(category, part_id)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return out


def _bpy():
    """Lazy import so the file is review-importable without Blender."""
    import bpy  # type: ignore[import-not-found]
    return bpy


def _reset_scene() -> None:
    """Clear the default Blender scene before authoring a fresh part."""
    bpy = _bpy()
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block in list(bpy.data.meshes):
        bpy.data.meshes.remove(block)


# ---------------------------------------------------------------------------
# Part 1 — HOST: hosts/shoulder_rest
#   Foam shoulder pad + canvas strap. The operator's shoulder is the
#   real platform; this part renders the foam wedge + strap so the
#   archetype reads as body-borne. Pure-scale (host_size on xz).
# ---------------------------------------------------------------------------

def build_shoulder_rest() -> str:
    bpy = _bpy()
    _reset_scene()

    # Foam pad — a flattened cube, ~0.18 m × 0.05 m × 0.12 m (wide,
    # short, shallow). Sits BELOW the tube body (rocket-side +Y up).
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    pad = bpy.context.active_object
    pad.name = "shoulder_rest_pad"
    pad.scale = (0.18, 0.05, 0.12)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Panel lines along the foam ridges — stitch every ~30 mm so the
    # foam reads as compressible.
    make_panel_lines(pad, lines=[(0, 1), (2, 3), (4, 5), (6, 7)])
    bevel_all_edges(pad, width_m=0.003)
    assign_material_slot(pad, "host")

    # Canvas strap — a thin elongated cube (~0.40 m × 0.02 m × 0.03 m)
    # arcing across the pad. Modeled as a flat band; the strap's
    # natural drape is faked via a 1° twist (cheap and reads fine).
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.035, 0.0))
    strap = bpy.context.active_object
    strap.name = "shoulder_rest_strap"
    strap.scale = (0.40, 0.005, 0.020)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bevel_all_edges(strap, width_m=0.001)
    assign_material_slot(strap, "accent")

    strap.parent = pad

    out = _glb_path("hosts", "shoulder_rest")
    export_glb(pad, out)

    write_part_json(
        "hosts",
        "shoulder_rest",
        {
            "partClass": "pure-scale",
            "nativeAxial": 0.10,     # short along +Y (pad height)
            "nativeRadius": 0.18,    # half-width across the shoulder
            "scaleAxes": {"xz": "host_size", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                # Top centre of the pad — primary structure docks here.
                {"name": "attach_point", "position": [0.0, 0.05, 0.0]},
            ],
            "detailScale": 1.0,
            "palette": PALETTE_KEY,
        },
    )
    return out


# ---------------------------------------------------------------------------
# Part 2 — PRIMARY STRUCTURE: tubes/launch_tube_body
#   Rigid composite tube, ~1.1 m long, 127 mm bore, end caps. Native
#   silhouette is shape-parametric: the spec shaper owns length &
#   bore (xz=bore_diameter, y=tube_length). End caps + raised band
#   midline read as a launch canister.
# ---------------------------------------------------------------------------

def build_launch_tube_body() -> str:
    bpy = _bpy()
    _reset_scene()

    length_m = 1.10
    bore_m = 0.127
    wall_m = 0.006
    outer_r = bore_m / 2.0 + wall_m  # ≈ 0.0695 m

    # Tube body — open-ended cylinder along +Y. ``size=1`` then scale so
    # the operator-driven shaper at runtime owns silhouette length.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=outer_r,
        depth=length_m,
        vertices=24,
        location=(0.0, length_m / 2.0, 0.0),
        rotation=(1.5708, 0.0, 0.0),  # +Y axis (default cylinder is +Z)
    )
    body = bpy.context.active_object
    body.name = "launch_tube_body"
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    # Panel lines as edge-loop creases — three rings along the body
    # (forward / mid / aft) read as composite winding seams.
    make_panel_lines(
        body,
        lines=[
            (0, 1, 2, 3),    # forward ring
            (4, 5, 6, 7),    # mid ring
            (8, 9, 10, 11),  # aft ring
        ],
    )
    bevel_all_edges(body, width_m=0.0015)
    assign_material_slot(body, "primary")

    # End caps — thin disks at y=0 (breech) and y=length (muzzle).
    for cap_name, y_pos in (("launch_tube_breech_cap", 0.0), ("launch_tube_muzzle_cap", length_m)):
        bpy.ops.mesh.primitive_cylinder_add(
            radius=outer_r,
            depth=0.010,
            vertices=24,
            location=(0.0, y_pos, 0.0),
            rotation=(1.5708, 0.0, 0.0),
        )
        cap = bpy.context.active_object
        cap.name = cap_name
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        bevel_all_edges(cap, width_m=0.0012)
        assign_material_slot(cap, "secondary")
        cap.parent = body

    out = _glb_path("tubes", "launch_tube_body")
    export_glb(body, out)

    write_part_json(
        "tubes",
        "launch_tube_body",
        {
            "partClass": "shape-parametric",
            "nativeAxial": length_m,    # native +Y length in metres
            "nativeRadius": outer_r,    # outer tube radius in metres
            "scaleAxes": {"xz": "diameter", "y": "tube_length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                {"name": "tip", "position": [0.0, length_m, 0.0]},
                # Sight rails — front / rear flip-up sight dock here.
                {"name": "front_sight_dock", "position": [0.0, length_m * 0.85, outer_r]},
                {"name": "rear_sight_dock", "position": [0.0, length_m * 0.18, outer_r]},
                # Underside grip panel docks along -Z midspan.
                {"name": "grip_dock", "position": [0.0, length_m * 0.45, -outer_r]},
            ],
            "detailScale": 1.0,
            "palette": PALETTE_KEY,
        },
    )
    return out


# ---------------------------------------------------------------------------
# Part 3 — HARDWARE RING #1: hardware/tube_front_sight
#   Flip-up iron sight, front blade. A short base + a single vertical
#   blade. A small bolt-ring (4 bolts) anchors the base to the tube;
#   detailScale=0.5 so the ring counter-scales when the host bore
#   diameter scales up.
# ---------------------------------------------------------------------------

def build_tube_front_sight() -> str:
    bpy = _bpy()
    _reset_scene()

    # Base block — sits on the tube's dorsal mid-line.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    base = bpy.context.active_object
    base.name = "tube_front_sight_base"
    base.scale = (0.024, 0.010, 0.024)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bevel_all_edges(base, width_m=0.001)
    assign_material_slot(base, "hardware")

    # Blade — thin vertical post, ~24 mm tall.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.022, 0.0))
    blade = bpy.context.active_object
    blade.name = "tube_front_sight_blade"
    blade.scale = (0.003, 0.024, 0.003)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bevel_all_edges(blade, width_m=0.001)
    assign_material_slot(blade, "hardware")
    blade.parent = base

    # Bolt ring — 4 small bolts around the base footprint. Required by
    # Phase 2 spec (hardware ring parts MUST have ≥1 bolt ring).
    add_bolt_ring(parent=base, ring_radius_m=0.011, count=4, bolt_diameter_m=0.004, axis="Y")

    out = _glb_path("hardware", "tube_front_sight")
    export_glb(base, out)

    write_part_json(
        "hardware",
        "tube_front_sight",
        {
            "partClass": "pure-scale",
            "nativeAxial": 0.034,    # base + blade height in metres
            "nativeRadius": 0.012,   # base half-footprint in metres
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
            "palette": PALETTE_KEY,
        },
    )
    return out


# ---------------------------------------------------------------------------
# Part 4 — HARDWARE RING #2: hardware/tube_rear_sight
#   Flip-up iron sight, rear with peep aperture. Base + raised ring
#   with a central hole (peep). Bolt-ring anchors the base.
# ---------------------------------------------------------------------------

def build_tube_rear_sight() -> str:
    bpy = _bpy()
    _reset_scene()

    # Base block.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    base = bpy.context.active_object
    base.name = "tube_rear_sight_base"
    base.scale = (0.030, 0.010, 0.030)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bevel_all_edges(base, width_m=0.001)
    assign_material_slot(base, "hardware")

    # Peep ring — a small torus floats above the base, central hole
    # reads as the aperture.
    bpy.ops.mesh.primitive_torus_add(
        major_radius=0.010,
        minor_radius=0.003,
        major_segments=16,
        minor_segments=8,
        location=(0.0, 0.022, 0.0),
        rotation=(1.5708, 0.0, 0.0),
    )
    ring = bpy.context.active_object
    ring.name = "tube_rear_sight_peep"
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    assign_material_slot(ring, "hardware")
    ring.parent = base

    # Bolt ring — 4 small bolts around the base. Required by spec.
    add_bolt_ring(parent=base, ring_radius_m=0.013, count=4, bolt_diameter_m=0.004, axis="Y")

    out = _glb_path("hardware", "tube_rear_sight")
    export_glb(base, out)

    write_part_json(
        "hardware",
        "tube_rear_sight",
        {
            "partClass": "pure-scale",
            "nativeAxial": 0.030,    # base + peep stack height in metres
            "nativeRadius": 0.015,   # base half-footprint in metres
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
            "palette": PALETTE_KEY,
        },
    )
    return out


# ---------------------------------------------------------------------------
# Part 5 — DETAIL / ACCENT BAND: detail/tube_grip_panel
#   Textured rubber grip panel along the underside. A long flat slab
#   with raised ridges (panel lines) for grip texture.
# ---------------------------------------------------------------------------

def build_tube_grip_panel() -> str:
    bpy = _bpy()
    _reset_scene()

    # Slab — long along +Y, thin in Z, narrow in X. ~0.30 m × 0.008 m
    # × 0.060 m. Scales axially with tube_length at runtime.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.150, 0.0))
    slab = bpy.context.active_object
    slab.name = "tube_grip_panel_slab"
    slab.scale = (0.030, 0.150, 0.004)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Panel lines — eight transverse ridges read as grip texture under
    # bevel. (Edge keys are best-effort; helper no-ops on missing.)
    make_panel_lines(
        slab,
        lines=[
            (0, 1), (2, 3), (4, 5), (6, 7),
            (8, 9), (10, 11), (12, 13), (14, 15),
        ],
    )
    bevel_all_edges(slab, width_m=0.0012)
    assign_material_slot(slab, "accent")

    out = _glb_path("detail", "tube_grip_panel")
    export_glb(slab, out)

    write_part_json(
        "detail",
        "tube_grip_panel",
        {
            "partClass": "pure-scale",
            "nativeAxial": 0.300,    # native +Y length in metres
            "nativeRadius": 0.030,   # native half-width in metres
            "scaleAxes": {"xz": "diameter", "y": "tube_length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 1.0,
            "palette": PALETTE_KEY,
        },
    )
    return out


# ---------------------------------------------------------------------------
# Entry point — invoked as:
#   blender --background --python web/blender/launchers/tube.py
# Authors all 5 parts in order; prints a one-line completion summary.
# ---------------------------------------------------------------------------

def _author_all() -> list[str]:
    """Run every build_* function in the order required by the spec."""
    outputs: list[str] = []
    outputs.append(build_shoulder_rest())       # 1 — HOST
    outputs.append(build_launch_tube_body())    # 2 — PRIMARY STRUCTURE
    outputs.append(build_tube_front_sight())    # 3 — HARDWARE RING #1
    outputs.append(build_tube_rear_sight())     # 4 — HARDWARE RING #2
    outputs.append(build_tube_grip_panel())     # 5 — DETAIL / ACCENT BAND
    return outputs


if __name__ == "__main__":
    try:
        _author_all()
    except Exception as exc:  # pragma: no cover — surfaced via Blender stderr
        print(f"tube authoring FAILED: {exc!r}", file=sys.stderr)
        raise
    print("tube authored: 5 parts (host + primary + 2 hardware + detail)")
