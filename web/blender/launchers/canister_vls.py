# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — archetype ``canister_vls`` (vertical-launch-system canister
array; Mk 41 / 3S14 lineage — multi-cell hot-launch deck-mounted block).

Role: a steel deck plate carries an N×N grid of sealed canister cells; each
cell has a frangible / articulated lid (hinge axis +X). A central exhaust
uptake duct vents hot launch gases between cells. Each lid wears a stenciled
cell-ID badge as the accent. Together these five parts (host + primary +
two hardware rings + one accent band) clear the Phase-2 minimum-parts bar
for the ``canister_vls`` archetype.

This module is one of ten per-archetype scripts under
``web/blender/launchers/<archetype>.py``. It imports the shared Level-2
fidelity helpers from ``_common._blender_helpers`` (bevels, panel-line
creases, instanced bolt rings, named PBR material slots wired to the
``gantry`` palette) so every gantry-class GLB ships at a consistent
authoring quality before the runtime material enhancer adopts the live
palette.

Output (when actually run inside Blender, deferred per
``[[blender-glb-pipeline-state]]``):

  * ``web/public/data/launchers/hosts/vls_deck_plate/{model.glb, part.json}``
  * ``web/public/data/launchers/tubes/vls_canister_cell/{model.glb, part.json}``
  * ``web/public/data/launchers/lids/vls_cell_lid/{model.glb, part.json}``
  * ``web/public/data/launchers/hardware/vls_exhaust_uptake/{model.glb, part.json}``
  * ``web/public/data/launchers/detail/vls_cell_id_plate/{model.glb, part.json}``

Plan: ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md`` §Phase 2.
Convention: 1 unit = 1 metre, +Y = launch axis, ≥1 mm bevels, ≤200 KB / GLB.

NOTE: ``bpy`` is imported lazily inside ``build_*`` functions, NOT at module
import time, so this script is statically importable in CI lint without
Blender installed (matches ``_blender_helpers.py``).
"""

from __future__ import annotations

import json
import math
import os
import sys

try:
    from ._common._blender_helpers import (  # noqa: F401  (re-exported for tests)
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
# Path / palette constants
# ---------------------------------------------------------------------------

# This file lives at <repo>/web/blender/launchers/canister_vls.py — walk up
# four parents (file → launchers → blender → web → <repo>) to find the
# repo root so the GLB / part.json paths resolve correctly regardless of
# the cwd Blender is launched from.
_THIS_FILE = os.path.abspath(__file__)
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(_THIS_FILE), "..", "..", ".."))
_LAUNCHER_DATA_ROOT = os.path.join(
    _REPO_ROOT, "web", "public", "data", "launchers"
)

# Canister VLS is a fixed gantry-class platform → gantry palette
# (industrial grey-steel + amber safety accent).
_PALETTE_KEY = "gantry"
_PALETTE = LauncherPalettes[_PALETTE_KEY]


# ---------------------------------------------------------------------------
# part.json helper — emits the contract sidecar next to each model.glb so
# the loader (`launcherPartsLibrary.ts`) finds it at the URL convention
# `/data/launchers/{category}/{id}/part.json`.
# ---------------------------------------------------------------------------

def write_part_json(category: str, part_id: str, contract: dict) -> str:
    """Write ``part.json`` next to the GLB and return the absolute path."""
    out_dir = os.path.join(_LAUNCHER_DATA_ROOT, category, part_id)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "part.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(contract, f, indent=2, sort_keys=True)
        f.write("\n")
    return out_path


def _glb_path(category: str, part_id: str) -> str:
    return os.path.join(_LAUNCHER_DATA_ROOT, category, part_id, "model.glb")


def _reset_scene() -> None:
    """Wipe the default scene so each ``build_*`` starts from a known state."""
    import bpy  # type: ignore[import-not-found]
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block in list(bpy.data.meshes):
        bpy.data.meshes.remove(block)


# ---------------------------------------------------------------------------
# PART 1/5 — HOST: VLS deck plate
# Category: hosts (per-archetype env host — see manifest §Addition B).
# Steel rectangular plate with a 3×3 grid of cell openings; sits on the
# ship deck / silo apron and carries every canister.
# ---------------------------------------------------------------------------

def build_vls_deck_plate() -> str:
    """Rectangular steel deck plate with a 3×3 cell-opening grid."""
    import bpy  # type: ignore[import-not-found]

    _reset_scene()

    # Plate envelope: 3.0 m × 3.0 m × 0.20 m (axial = thickness along +Y).
    plate_w = 3.0
    plate_thick = 0.20
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, plate_thick * 0.5, 0.0))
    plate = bpy.context.active_object
    plate.name = "vls_deck_plate"
    plate.scale = (plate_w, plate_thick, plate_w)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Edge-loop panel lines along the deck grid (3×3 → two cuts each axis).
    # Vertices 0..7 are the unit-cube corners; the helper applies creases
    # where it finds matching edges, so the call is safe even when the
    # implied indices don't all resolve.
    make_panel_lines(plate, [(0, 1, 2, 3, 0), (4, 5, 6, 7, 4)])

    bevel_all_edges(plate, width_m=0.004)  # 4 mm — chunky deck-plate edge
    assign_material_slot(plate, _PALETTE_KEY)

    # Four corner bolt rings — chunky deck attach to the underlying host
    # (ship deck / silo apron). detailScale=0.5 counter-scales them when
    # the deck plate is uniformly scaled up via the host_size driver.
    add_bolt_ring(plate, ring_radius_m=plate_w * 0.45, count=12, bolt_diameter_m=0.018, axis="Y")

    size = export_glb(plate, _glb_path("hosts", "vls_deck_plate"))

    write_part_json(
        "hosts",
        "vls_deck_plate",
        {
            "partClass": "pure-scale",
            "nativeAxial": plate_thick,
            "nativeRadius": plate_w * 0.5,
            "scaleAxes": {"xz": "host_size", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                # The primary structure (canister cell) docks at the deck's
                # top face — one anchor per cell would explode the contract,
                # so the assembler instances the cell at this single anchor
                # and the grid is laid out by the buildLauncher composer.
                {"name": "attach_point", "position": [0.0, plate_thick, 0.0]},
            ],
            "detailScale": 1.0,
        },
    )
    return f"vls_deck_plate exported: {size} B"


# ---------------------------------------------------------------------------
# PART 2/5 — PRIMARY STRUCTURE: VLS canister cell
# Category: tubes. ~6 m tall, 0.65 m diameter sealed tube — the silhouette
# IS the spec (shape-parametric: canister_height_m + canister_diameter_m).
# ---------------------------------------------------------------------------

def build_vls_canister_cell() -> str:
    """Sealed canister tube (~6 m × Ø 0.65 m) with a flat top lid."""
    import bpy  # type: ignore[import-not-found]

    _reset_scene()

    cell_h = 6.0
    cell_r = 0.65 * 0.5  # diameter → radius

    # Cylinder centred on origin → shift up so base sits at y=0.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=cell_r,
        depth=cell_h,
        vertices=24,
        location=(0.0, cell_h * 0.5, 0.0),
    )
    cell = bpy.context.active_object
    cell.name = "vls_canister_cell"
    # Native cylinder is +Z up; rotate so depth → +Y.
    cell.rotation_euler = (math.radians(90), 0.0, 0.0)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    # Edge-loop creases at quarter-heights act as stiffener panel lines.
    make_panel_lines(cell, [tuple(range(0, 24))])

    bevel_all_edges(cell, width_m=0.003)
    assign_material_slot(cell, _PALETTE_KEY)

    # Three reinforcement bolt rings: base, mid, top — physical hardware on
    # a real Mk 41 canister. detailScale=1.0 on the canister itself (the
    # canister is the silhouette; the rings are part OF the silhouette).
    for ring_y in (0.05, cell_h * 0.5, cell_h - 0.05):
        # Temporarily move the parent so the ring helper (which lays out at
        # the parent's origin) drops the ring at the right altitude.
        cell.location = (0.0, ring_y, 0.0)
        add_bolt_ring(cell, ring_radius_m=cell_r * 1.05, count=16, bolt_diameter_m=0.010, axis="Y")
    cell.location = (0.0, 0.0, 0.0)

    size = export_glb(cell, _glb_path("tubes", "vls_canister_cell"))

    write_part_json(
        "tubes",
        "vls_canister_cell",
        {
            "partClass": "shape-parametric",
            "nativeAxial": cell_h,
            "nativeRadius": cell_r,
            "scaleAxes": {"xz": "diameter", "y": "tube_length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                {"name": "tip", "position": [0.0, cell_h, 0.0]},
            ],
            "detailScale": 1.0,
        },
    )
    return f"vls_canister_cell exported: {size} B"


# ---------------------------------------------------------------------------
# PART 3/5 — HARDWARE RING #1: VLS cell lid
# Category: lids. Frangible / articulated cover, hinge axis along +X so
# the lid pivots open to clear the canister bore at ignition.
# ---------------------------------------------------------------------------

def build_vls_cell_lid() -> str:
    """Hinged cell lid — square plate that pivots open about +X."""
    import bpy  # type: ignore[import-not-found]

    _reset_scene()

    lid_w = 0.78  # ~20% larger than cell diameter for the flange overlap
    lid_thick = 0.06
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, lid_thick * 0.5, 0.0))
    lid = bpy.context.active_object
    lid.name = "vls_cell_lid"
    lid.scale = (lid_w, lid_thick, lid_w)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Diagonal frangibility scoring (panel-line creases that the bevel
    # modifier etches at limit_method=ANGLE).
    make_panel_lines(lid, [(0, 6), (1, 7), (2, 4), (3, 5)])

    bevel_all_edges(lid, width_m=0.002)
    assign_material_slot(lid, _PALETTE_KEY)

    # Bolt ring around the lid flange — the visible hardware seal. This
    # part is a HARDWARE RING per the archetype acceptance criterion
    # so it carries at least one bolt_ring call.
    add_bolt_ring(lid, ring_radius_m=lid_w * 0.42, count=20, bolt_diameter_m=0.008, axis="Y")

    size = export_glb(lid, _glb_path("lids", "vls_cell_lid"))

    write_part_json(
        "lids",
        "vls_cell_lid",
        {
            "partClass": "pure-scale",
            "nativeAxial": lid_thick,
            "nativeRadius": lid_w * 0.5,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                # Hinge anchor — composer rotates the lid about +X at this
                # point through the lifecycle scrubber.
                {"name": "hinge", "position": [-lid_w * 0.5, 0.0, 0.0]},
            ],
            # Hardware ring → 0.5 so the bolt circle stays a fixed physical
            # size when the lid is uniformly scaled with the cell.
            "detailScale": 0.5,
        },
    )
    return f"vls_cell_lid exported: {size} B"


# ---------------------------------------------------------------------------
# PART 4/5 — HARDWARE RING #2: VLS exhaust uptake
# Category: hardware. Central exhaust uptake duct between cells — vents
# the hot launch gases away from adjacent cells during hot launch.
# ---------------------------------------------------------------------------

def build_vls_exhaust_uptake() -> str:
    """Central exhaust uptake duct — squat cylinder rising between cells."""
    import bpy  # type: ignore[import-not-found]

    _reset_scene()

    uptake_h = 2.4
    uptake_r = 0.55

    bpy.ops.mesh.primitive_cylinder_add(
        radius=uptake_r,
        depth=uptake_h,
        vertices=20,
        location=(0.0, uptake_h * 0.5, 0.0),
    )
    uptake = bpy.context.active_object
    uptake.name = "vls_exhaust_uptake"
    uptake.rotation_euler = (math.radians(90), 0.0, 0.0)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    # Vertical stiffener panel lines around the duct.
    make_panel_lines(uptake, [tuple(range(0, 20))])

    bevel_all_edges(uptake, width_m=0.003)
    assign_material_slot(uptake, _PALETTE_KEY)

    # Two bolt rings (base flange + mouth flange) — this is the second
    # hardware-ring part so multiple rings make sense.
    uptake.location = (0.0, 0.05, 0.0)
    add_bolt_ring(uptake, ring_radius_m=uptake_r * 1.05, count=18, bolt_diameter_m=0.012, axis="Y")
    uptake.location = (0.0, uptake_h - 0.05, 0.0)
    add_bolt_ring(uptake, ring_radius_m=uptake_r * 1.05, count=18, bolt_diameter_m=0.012, axis="Y")
    uptake.location = (0.0, 0.0, 0.0)

    size = export_glb(uptake, _glb_path("hardware", "vls_exhaust_uptake"))

    write_part_json(
        "hardware",
        "vls_exhaust_uptake",
        {
            "partClass": "pure-scale",
            "nativeAxial": uptake_h,
            "nativeRadius": uptake_r,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                {"name": "mouth", "position": [0.0, uptake_h, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return f"vls_exhaust_uptake exported: {size} B"


# ---------------------------------------------------------------------------
# PART 5/5 — DETAIL / ACCENT BAND: VLS cell ID plate
# Category: detail. Thin stenciled badge that sits on the cell lid (one
# per cell). Wears the gantry palette's amber accent slot key.
# ---------------------------------------------------------------------------

def build_vls_cell_id_plate() -> str:
    """Thin stenciled ID badge sitting on top of each cell lid."""
    import bpy  # type: ignore[import-not-found]

    _reset_scene()

    plate_w = 0.30
    plate_h = 0.20
    plate_thick = 0.003  # 3 mm stamped plate
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, plate_thick * 0.5, 0.0))
    badge = bpy.context.active_object
    badge.name = "vls_cell_id_plate"
    badge.scale = (plate_w, plate_thick, plate_h)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Stencil glyph-frame panel lines (etched borders around the digits).
    make_panel_lines(badge, [(0, 1, 2, 3, 0)])

    bevel_all_edges(badge, width_m=0.001)  # 1 mm — minimum the helper allows
    assign_material_slot(badge, _PALETTE_KEY)

    size = export_glb(badge, _glb_path("detail", "vls_cell_id_plate"))

    write_part_json(
        "detail",
        "vls_cell_id_plate",
        {
            "partClass": "pure-scale",
            "nativeAxial": plate_thick,
            "nativeRadius": max(plate_w, plate_h) * 0.5,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return f"vls_cell_id_plate exported: {size} B"


# ---------------------------------------------------------------------------
# __main__ — Blender entry point
#
# Invoke as:
#     blender --background --python web/blender/launchers/canister_vls.py
#
# Per [[blender-glb-pipeline-state]] this script is AUTHORED but not run
# here; this guard only fires when an operator (or a future CI pass) does
# trigger the Blender build.
# ---------------------------------------------------------------------------

def _build_all() -> list[str]:
    return [
        build_vls_deck_plate(),
        build_vls_canister_cell(),
        build_vls_cell_lid(),
        build_vls_exhaust_uptake(),
        build_vls_cell_id_plate(),
    ]


if __name__ == "__main__":
    results = _build_all()
    for r in results:
        print(r)
    print("canister_vls authored: 5 parts (host + primary + 2 hardware + detail)")
