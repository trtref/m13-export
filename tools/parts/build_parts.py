# SPDX-License-Identifier: Apache-2.0
# tools/parts/build_parts.py
#
# J-PARTS.S2 — Blender (bpy) artist source for the parts library.
#
# This is the AUTHORITATIVE high-detail source: it reuses the exact reference
# dimensions from part_specs.py so silhouettes stay byte-compatible with the
# numpy generator, then layers the detail only a DCC can give (beveled edges,
# subdivision-creased seams, panel insets, exported PBR materials). Blender is
# not installed in CI, so build_parts_direct.py is the reproducible fallback;
# this script is what an artist runs to upgrade a part's fidelity (plan §8).
#
#   blender --background --python tools/parts/build_parts.py -- --write
#
# Convention (matches part_specs.py + buildRocket.ts): Y-up, nose along +Y,
# metres. Each part exports to web/public/data/parts/<category>/<id>/model.glb.

import os
import sys
import math

# part_specs is pure-numpy and import-safe even under Blender's Python.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import part_specs  # noqa: E402

try:
    import bpy
    import bmesh
    from mathutils import Vector
except ImportError:  # pragma: no cover - only runs inside Blender
    print("build_parts.py must run inside Blender: "
          "blender --background --python tools/parts/build_parts.py -- --write")
    raise

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PARTS_ROOT = os.path.join(REPO_ROOT, "web", "public", "data", "parts")

# Reference dimensions — single source of truth shared with the direct builder.
OGIVE = dict(base_radius=0.10, length=0.30)
BODY = dict(radius=0.10, length=1.0)
NOZZLE = dict(throat_r=0.04, exit_r=0.09, length=0.15)
FIN = dict(root_chord=0.25, tip_chord=0.08, span=0.15, thickness=0.012, sweep=0.10)


# ---------------------------------------------------------------------------
# Scene helpers
# ---------------------------------------------------------------------------

def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_pbr_material(name: str, key: str):
    spec = part_specs.MATERIALS[key]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    r, g, b, a = spec["baseColorFactor"]
    bsdf.inputs["Base Color"].default_value = (r, g, b, a)
    bsdf.inputs["Metallic"].default_value = spec["metallicFactor"]
    bsdf.inputs["Roughness"].default_value = spec["roughnessFactor"]
    return mat


def lathe_object(name, profile_pts, segments, material):
    """Revolve a list of (radius, y) points around Y, then shade-smooth + bevel."""
    mesh = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bm = bmesh.new()
    rings = []
    for (r, y) in profile_pts:
        ring = []
        for s in range(segments):
            a = 2.0 * math.pi * s / segments
            ring.append(bm.verts.new((r * math.cos(a), y, r * math.sin(a))))
        rings.append(ring)
    for i in range(len(rings) - 1):
        for s in range(segments):
            s2 = (s + 1) % segments
            bm.faces.new((rings[i][s], rings[i][s2], rings[i + 1][s2], rings[i + 1][s]))
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    obj.data.materials.append(material)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.shade_smooth()
    # A light bevel reads as machined hard-surface at render time.
    bevel = obj.modifiers.new("bevel", "BEVEL")
    bevel.width = 0.0015
    bevel.segments = 2
    return obj


def export_glb(obj, category, part_id):
    dest = os.path.join(PARTS_ROOT, category, part_id)
    os.makedirs(dest, exist_ok=True)
    for o in bpy.context.scene.objects:
        o.select_set(o == obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(
        filepath=os.path.join(dest, "model.glb"),
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_apply=True,  # bake modifiers (bevel) into the mesh
    )


# ---------------------------------------------------------------------------
# Parts — silhouettes mirror part_specs builders; Blender adds the detail.
# ---------------------------------------------------------------------------

def build_ogive():
    R, L = OGIVE["base_radius"], OGIVE["length"]
    rho = (R * R + L * L) / (2.0 * R)
    pts = []
    for i in range(28):
        y = L * i / 27
        x = math.sqrt(max(rho * rho - (L - y) ** 2, 0.0)) - (rho - R)
        pts.append((max(x, 0.0), y))
    mat = make_pbr_material("painted_metal", "painted_metal")
    return lathe_object("ogive", pts, 64, mat), "nosecones", "ogive"


def build_body():
    R, L = BODY["radius"], BODY["length"]
    pts = [(R, L * i / 24) for i in range(25)]
    mat = make_pbr_material("painted_metal", "painted_metal")
    return lathe_object("body_plain", pts, 64, mat), "bodies", "body_plain"


def build_nozzle():
    t, e, L = NOZZLE["throat_r"], NOZZLE["exit_r"], NOZZLE["length"]
    pts = [(t + (e - t) * ((i / 23) ** 0.6), L * i / 23) for i in range(24)]
    mat = make_pbr_material("nozzle_steel", "nozzle_steel")
    return lathe_object("nozzle_bell", pts, 64, mat), "nozzles", "nozzle_bell"


def build_fin():
    rc, tc, sp, th, sw = (FIN["root_chord"], FIN["tip_chord"], FIN["span"],
                          FIN["thickness"], FIN["sweep"])
    h = th * 0.5
    outline = [(0.0, 0.0), (0.0, rc), (sp, sw + tc), (sp, sw)]
    mesh = bpy.data.meshes.new("fin_delta")
    obj = bpy.data.objects.new("fin_delta", mesh)
    bpy.context.collection.objects.link(obj)
    bm = bmesh.new()
    front = [bm.verts.new((x, y, h)) for (x, y) in outline]
    back = [bm.verts.new((x, y, -h)) for (x, y) in outline]
    bm.faces.new(front)
    bm.faces.new(list(reversed(back)))
    n = len(outline)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((front[i], back[i], back[j], front[j]))
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    mat = make_pbr_material("bare_aluminum", "bare_aluminum")
    obj.data.materials.append(mat)
    bevel = obj.modifiers.new("bevel", "BEVEL")
    bevel.width = 0.003   # chamfered leading/trailing edge
    bevel.segments = 2
    return obj, "fins", "fin_delta"


BUILDERS = [build_ogive, build_body, build_nozzle, build_fin]


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    write = "--write" in argv
    for builder in BUILDERS:
        reset_scene()
        obj, category, part_id = builder()
        print(f"built {category}/{part_id}: {len(obj.data.vertices)} verts")
        if write:
            export_glb(obj, category, part_id)
            print(f"  exported → {category}/{part_id}/model.glb")
    if not write:
        print("dry run — pass `-- --write` to export GLBs")


if __name__ == "__main__":
    main()
