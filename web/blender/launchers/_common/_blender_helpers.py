# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — shared Blender helpers for the 10-archetype launcher
parts library.

Every per-archetype script under ``web/blender/launchers/<archetype>.py``
imports from this module so the Level-2 fidelity bar — visible bevels at
1080p, edge-loop panel lines (NOT textures), instanced bolt-ring
hardware, named PBR material slots wired to the launcher palettes
(tactical / gantry / aircraft) — is consistent across every archetype.

The convention is identical to ``web/blender/parts/_common/`` (rocket
side): +Y axial, 1 unit = 1 metre, ≥1 mm bevels, 50 KB target / 200 KB
cap per GLB. See ``web/blender/launchers/_common/README.md``.

Plan: ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md``
§Phase 2.

NOTE: this module imports ``bpy`` at function-call time, NOT at import
time, so the file can be statically reviewed / unit-imported in a
non-Blender environment (CI lint) without bpy installed. Calls fail
cleanly when invoked outside Blender.
"""

from __future__ import annotations

import os
from typing import Iterable

# ---------------------------------------------------------------------------
# Palettes — material-slot key → glTF PBR factors
#
# Slot keys MUST match ``LauncherSlotMeta.materialKey`` consumed by the
# runtime enhancer (``web/src/composers/applyLauncherParts.ts``). When
# ``LauncherPartContract.keepMaterial`` is false (default), the enhancer
# rewires the slot to the archetype palette at load; the values below are
# the authoring-time defaults that ship inside each GLB so the part
# inspects sensibly in Blender / a viewer before runtime palette swap.
# ---------------------------------------------------------------------------

LauncherPalettes: dict[str, dict[str, dict[str, float | tuple[float, float, float, float]]]] = {
    # Field-deployed tactical platforms (rail, tube, soft_tube, tel).
    # Desaturated olive / steel with matte hardware.
    "tactical": {
        "primary":   {"baseColorFactor": (0.32, 0.34, 0.28, 1.0), "metallicFactor": 0.15, "roughnessFactor": 0.78},
        "secondary": {"baseColorFactor": (0.22, 0.24, 0.20, 1.0), "metallicFactor": 0.20, "roughnessFactor": 0.72},
        "hardware":  {"baseColorFactor": (0.18, 0.18, 0.18, 1.0), "metallicFactor": 0.85, "roughnessFactor": 0.40},
        "accent":    {"baseColorFactor": (0.55, 0.45, 0.18, 1.0), "metallicFactor": 0.10, "roughnessFactor": 0.65},
        "host":      {"baseColorFactor": (0.28, 0.28, 0.26, 1.0), "metallicFactor": 0.05, "roughnessFactor": 0.88},
    },
    # Fixed gantry / silo / tower platforms (silo, tower, canister_vls).
    # Industrial grey-steel with bright safety accents.
    "gantry": {
        "primary":   {"baseColorFactor": (0.62, 0.64, 0.66, 1.0), "metallicFactor": 0.55, "roughnessFactor": 0.45},
        "secondary": {"baseColorFactor": (0.45, 0.47, 0.50, 1.0), "metallicFactor": 0.60, "roughnessFactor": 0.50},
        "hardware":  {"baseColorFactor": (0.20, 0.20, 0.22, 1.0), "metallicFactor": 0.90, "roughnessFactor": 0.30},
        "accent":    {"baseColorFactor": (0.92, 0.62, 0.10, 1.0), "metallicFactor": 0.05, "roughnessFactor": 0.55},
        "host":      {"baseColorFactor": (0.55, 0.55, 0.55, 1.0), "metallicFactor": 0.10, "roughnessFactor": 0.85},
    },
    # Airborne pylon / rail (aircraft_pylon, aircraft_rail).
    # Light-grey gloss with low-vis hardware.
    "aircraft": {
        "primary":   {"baseColorFactor": (0.78, 0.79, 0.80, 1.0), "metallicFactor": 0.30, "roughnessFactor": 0.38},
        "secondary": {"baseColorFactor": (0.60, 0.62, 0.64, 1.0), "metallicFactor": 0.40, "roughnessFactor": 0.42},
        "hardware":  {"baseColorFactor": (0.30, 0.30, 0.32, 1.0), "metallicFactor": 0.92, "roughnessFactor": 0.28},
        "accent":    {"baseColorFactor": (0.85, 0.20, 0.20, 1.0), "metallicFactor": 0.10, "roughnessFactor": 0.45},
        "host":      {"baseColorFactor": (0.70, 0.71, 0.72, 1.0), "metallicFactor": 0.25, "roughnessFactor": 0.50},
    },
}


def _bpy():
    """Import ``bpy`` lazily so this module is review-importable without Blender."""
    import bpy  # type: ignore[import-not-found]
    return bpy


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def make_panel_lines(obj, lines: list[tuple]) -> None:
    """Add edge-loop creases as panel lines (NOT textures) on ``obj``."""
    bpy = _bpy()
    if obj is None or obj.type != "MESH":
        raise ValueError("make_panel_lines: expected a MESH object")
    mesh = obj.data
    # Ensure crease layer exists.
    if not mesh.edge_creases:
        mesh.edge_creases_ensure() if hasattr(mesh, "edge_creases_ensure") else None
    # Enter edit mode to add edge loops then crease them.
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    # Each `line` is a tuple of vertex-index pairs forming an edge loop;
    # we mark the corresponding edges with crease=1.0 so the bevel
    # modifier (limit-method='WEIGHT' / 'ANGLE') etches the panel line.
    edge_keys = {tuple(sorted(e.vertices)): e for e in mesh.edges}
    for line in lines:
        for a, b in zip(line[:-1], line[1:]):
            key = tuple(sorted((int(a), int(b))))
            edge = edge_keys.get(key)
            if edge is not None:
                edge.crease = 1.0
                edge.use_edge_sharp = True


def bevel_all_edges(obj, width_m: float = 0.001) -> None:
    """Add a modifier-based ≥1 mm bevel so edges read at 1080p."""
    if obj is None or obj.type != "MESH":
        raise ValueError("bevel_all_edges: expected a MESH object")
    if width_m < 0.001:
        raise ValueError(f"bevel_all_edges: width_m={width_m} below 1 mm floor")
    mod = obj.modifiers.new(name="Bevel", type="BEVEL")
    mod.width = float(width_m)
    mod.segments = 2
    mod.limit_method = "ANGLE"
    mod.angle_limit = 0.523599  # 30°
    mod.profile = 0.7
    mod.use_clamp_overlap = True


def add_bolt_ring(
    parent,
    ring_radius_m: float,
    count: int,
    bolt_diameter_m: float = 0.012,
    axis: str = "Y",
) -> list:
    """Instance counter-scaled cylinder bolts evenly around a ring."""
    import math
    bpy = _bpy()
    if parent is None:
        raise ValueError("add_bolt_ring: parent must be provided")
    if count < 2:
        raise ValueError("add_bolt_ring: count must be ≥ 2")
    if ring_radius_m <= 0 or bolt_diameter_m <= 0:
        raise ValueError("add_bolt_ring: radii must be positive")
    axis = axis.upper()
    if axis not in ("X", "Y", "Z"):
        raise ValueError("add_bolt_ring: axis must be 'X' | 'Y' | 'Z'")

    bolts: list = []
    bolt_h = bolt_diameter_m * 0.6  # head height ~0.6 of head diameter
    for i in range(count):
        theta = (2.0 * math.pi * i) / count
        bpy.ops.mesh.primitive_cylinder_add(
            radius=bolt_diameter_m * 0.5,
            depth=bolt_h,
            vertices=8,
        )
        bolt = bpy.context.active_object
        bolt.name = f"{parent.name}_bolt_{i:02d}"
        if axis == "Y":
            bolt.rotation_euler = (math.radians(90), 0.0, 0.0)
            bolt.location = (ring_radius_m * math.cos(theta), 0.0, ring_radius_m * math.sin(theta))
        elif axis == "X":
            bolt.rotation_euler = (0.0, math.radians(90), 0.0)
            bolt.location = (0.0, ring_radius_m * math.cos(theta), ring_radius_m * math.sin(theta))
        else:  # Z
            bolt.location = (ring_radius_m * math.cos(theta), ring_radius_m * math.sin(theta), 0.0)
        bolt.parent = parent
        assign_material_slot(bolt, "hardware")
        bolts.append(bolt)
    return bolts


# ---------------------------------------------------------------------------
# Material helpers
# ---------------------------------------------------------------------------

def assign_material_slot(obj, slot_name: str) -> None:
    """Assign a NAMED material slot whose key the runtime enhancer adopts."""
    bpy = _bpy()
    if obj is None or obj.type != "MESH":
        raise ValueError("assign_material_slot: expected a MESH object")
    if not slot_name or not isinstance(slot_name, str):
        raise ValueError("assign_material_slot: slot_name must be a non-empty string")
    # Reuse an existing material with this exact name, else create a flat one.
    mat = bpy.data.materials.get(slot_name)
    if mat is None:
        mat = bpy.data.materials.new(name=slot_name)
        mat.use_nodes = True
        # Pre-seed with a neutral grey so the GLB inspects sensibly before
        # the runtime palette swap; the slot NAME is what carries semantics.
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (0.5, 0.5, 0.5, 1.0)
            bsdf.inputs["Metallic"].default_value = 0.2
            bsdf.inputs["Roughness"].default_value = 0.6
    if slot_name not in [s.name for s in obj.material_slots]:
        obj.data.materials.append(mat)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def export_glb(obj_or_collection, out_path: str, byte_budget_bytes: int = 200_000) -> int:
    """Wrap ``bpy.ops.export_scene.gltf`` with launcher convention + byte-budget assert."""
    bpy = _bpy()
    if not out_path or not isinstance(out_path, str):
        raise ValueError("export_glb: out_path must be a non-empty string")
    if not out_path.endswith(".glb"):
        raise ValueError("export_glb: out_path must end with .glb")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    # Select the target (object or collection) for the export.
    bpy.ops.object.select_all(action="DESELECT")
    targets: Iterable = ()
    if hasattr(obj_or_collection, "objects"):  # Collection
        targets = tuple(obj_or_collection.objects)
    else:
        targets = (obj_or_collection,)
    for o in targets:
        if hasattr(o, "select_set"):
            o.select_set(True)

    bpy.ops.export_scene.gltf(
        filepath=out_path,
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_apply=True,           # bake modifiers (bevel/array) into the mesh
        export_materials="EXPORT",
        export_colors=False,
        export_cameras=False,
        export_lights=False,
        export_animations=False,
    )

    size = os.path.getsize(out_path)
    if size > byte_budget_bytes:
        raise AssertionError(
            f"export_glb: {out_path} = {size} B exceeds budget {byte_budget_bytes} B "
            f"(target 50 KB / cap {byte_budget_bytes // 1024} KB per launcher GLB)"
        )
    return size
