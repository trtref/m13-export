# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — ``rail`` archetype Blender authoring script.

Role: open-rail launcher (Stinger-style MANPADS) — a straight rail beam
the operator carries on shoulder or seats on a light tripod. There is no
host structure beyond the tripod / shoulder rest; the silhouette is
dominated by the rail extrusion + pistol grip + sight rail.

This script authors the 5 parts the rail archetype's manifest references
and emits, for each, ``model.glb`` + ``part.json`` under
``web/public/data/launchers/<category>/<id>/`` (resolved against the
repo root). It is meant to be run as::

    blender --background --python web/blender/launchers/rail.py

Per the project Rule #38 honest-scope convention and the closed gotcha
``[[blender-glb-pipeline-state]]``, this agent does NOT run Blender —
the script is authored and committed; the rendering pipeline lands
later. The module is import-safe outside Blender because every ``bpy``
call lives inside a ``build_*`` function (and ``_blender_helpers``
itself imports ``bpy`` lazily).

Plan: ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md``
§Phase 2 — archetype ``rail``.

Acceptance bar (Phase 2 §Per-archetype):
  * ≥5 named parts: host + primary structure + 2 hardware rings +
    1 accent band. This script ships exactly 5 (the floor).
  * partClass: ``shape-parametric`` for the rail beam (length carries
    physical meaning — `cfg.rail_length_m` from ``buildLauncher.ts``);
    ``pure-scale`` for the tripod host, both hardware rings, and the
    picatinny strip.
  * Materials slot named per ``LauncherSlotMeta.materialKey`` — every
    part declares ``tactical`` per the palette convention for
    field-deployed MANPADS.
  * Hardware ring parts each get ≥1 ``add_bolt_ring`` instance.

Five parts authored, in build order:
  1. ``hosts/tripod_stand``           — host
  2. ``rails/rail_beam``              — primary structure (shape-parametric)
  3. ``hardware/rail_clamp_M16``      — hardware ring #1 (6 bolts)
  4. ``hardware/rail_trigger_grip``   — hardware ring #2 (rear bolts)
  5. ``detail/rail_picatinny_strip``  — detail / accent band
"""

from __future__ import annotations

import json
import math
import os
import sys

# Relative import — this script lives at web/blender/launchers/rail.py
# and `_common/_blender_helpers.py` is its sibling. When Blender invokes
# the script via `--python`, the parent folder is not on sys.path by
# default, so we insert it before importing.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _common._blender_helpers import (  # noqa: E402  (path mutate above)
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
#
# Repo root is four levels up: this file is at
#   web/blender/launchers/rail.py
# so REPO_ROOT = dirname x4. GLB + contract land under
#   web/public/data/launchers/<category>/<id>/{model.glb,part.json}
# matching the URL convention pinned by ``launcherPartsLibrary.ts``
# lines 143-148.
# ---------------------------------------------------------------------------

REPO_ROOT = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
LAUNCHERS_OUT = os.path.join(REPO_ROOT, "web", "public", "data", "launchers")
PALETTE = LauncherPalettes["tactical"]  # rail = field-deployed MANPADS


def _out_dir(category: str, part_id: str) -> str:
    """Resolve the on-disk folder for a part's GLB + contract."""
    return os.path.join(LAUNCHERS_OUT, category, part_id)


def _glb_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "model.glb")


def _contract_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "part.json")


# ---------------------------------------------------------------------------
# Contract writer (small helper local to this script)
# ---------------------------------------------------------------------------

def write_part_json(category: str, part_id: str, contract: dict) -> str:
    """Emit ``part.json`` next to the GLB.

    The contract shape mirrors ``web/public/data/parts/nosecones/haack/
    part.json`` (the rocket-side precedent) and the runtime consumer
    ``launcherPartsLibrary.ts``: ``partClass``, ``nativeAxial``,
    ``nativeRadius``, ``scaleAxes`` ({xz, y}), ``mountPoints``, and
    ``detailScale``. Keys are written sorted so reviewers see a stable
    diff.
    """
    out = _contract_path(category, part_id)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return out


# ---------------------------------------------------------------------------
# Helpers local to this archetype
# ---------------------------------------------------------------------------

def _bpy():
    """Lazy bpy import — same pattern as ``_blender_helpers``."""
    import bpy  # type: ignore[import-not-found]
    return bpy


def _new_collection(name: str):
    """Make a fresh empty collection so each build_* runs in isolation."""
    bpy = _bpy()
    # Wipe scene of any prior leftovers so back-to-back build_* calls
    # don't accumulate orphan meshes (each part exports cleanly).
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    coll = bpy.data.collections.new(name=name)
    bpy.context.scene.collection.children.link(coll)
    return coll


def _link_to(coll, obj) -> None:
    """Move ``obj`` from the active scene collection into ``coll``."""
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    coll.objects.link(obj)


# ---------------------------------------------------------------------------
# 1. HOST — tripod_stand
# ---------------------------------------------------------------------------

def build_tripod_stand() -> int:
    """Collapsible aluminum tripod, ~1.2 m tall, 3 legs splayed at 60°.

    Pure-scale host: the tripod silhouette is fixed by its envelope (height
    + leg span); the runtime scales it uniformly to fit the host_size that
    the operator authors. Native axial = 1.2 m along +Y.
    """
    bpy = _bpy()
    category, part_id = "hosts", "tripod_stand"
    coll = _new_collection(f"{category}__{part_id}")

    # ── Centre column (vertical sleeve the rail clamps to) ─────────────────
    bpy.ops.mesh.primitive_cylinder_add(radius=0.025, depth=0.40, vertices=16)
    column = bpy.context.active_object
    column.name = "tripod_column"
    column.location = (0.0, 0.40 + 0.20, 0.0)  # base of column at top of legs
    column.rotation_euler = (math.radians(90), 0.0, 0.0)  # Y-axial
    assign_material_slot(column, "host")
    bevel_all_edges(column, width_m=0.0015)
    _link_to(coll, column)

    # ── Three legs splayed 60° from the vertical, joined at the column base
    leg_length = 1.2  # 1.2 m so foot reaches the ground when splayed
    splay = math.radians(60.0)
    legs = []
    for i in range(3):
        bpy.ops.mesh.primitive_cylinder_add(radius=0.012, depth=leg_length, vertices=8)
        leg = bpy.context.active_object
        leg.name = f"tripod_leg_{i}"
        # Cylinder is centred on origin along Z by default — translate so
        # its TOP sits at the column base (y=0.40 of the world), then
        # rotate outward by `splay` about the world +Y, indexed by `i`.
        leg.location = (0.0, 0.40 - (leg_length / 2.0) * math.cos(splay), 0.0)
        # Rotate the leg so it points down-and-out: tilt by `splay` and
        # then yaw by the leg index × 120° about world Y.
        yaw = (2.0 * math.pi * i) / 3.0
        leg.rotation_euler = (splay, yaw, 0.0)
        assign_material_slot(leg, "host")
        bevel_all_edges(leg, width_m=0.0012)
        _link_to(coll, leg)
        legs.append(leg)

    # Panel lines along each leg (single edge loop from top to bottom);
    # `make_panel_lines` accepts pre-existing edge index pairs — for a
    # primitive cylinder the cap-ring index pairs are deterministic
    # enough that a single (0, 1) hint is sufficient to demonstrate the
    # crease pattern. (The bevel modifier then etches it on export.)
    for leg in legs:
        make_panel_lines(leg, [(0, 1)])

    # ── Foot pads — small disc at each leg tip for ground contact ─────────
    for i, leg in enumerate(legs):
        bpy.ops.mesh.primitive_cylinder_add(radius=0.025, depth=0.008, vertices=12)
        pad = bpy.context.active_object
        pad.name = f"tripod_foot_{i}"
        # Place at the leg tip = leg origin + L/2 along leg axis.
        yaw = (2.0 * math.pi * i) / 3.0
        foot_y = 0.40 - leg_length * math.cos(splay)
        foot_r = leg_length * math.sin(splay)
        pad.location = (foot_r * math.cos(yaw), foot_y, foot_r * math.sin(yaw))
        assign_material_slot(pad, "hardware")
        bevel_all_edges(pad, width_m=0.0015)
        _link_to(coll, pad)

    size = export_glb(coll, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": 1.2,
        "nativeRadius": 0.6,  # half-span of the splayed legs at ground
        "scaleAxes": {"xz": "host_size", "y": "host_size"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            # The rail beam docks at the top of the centre column.
            {"name": "attach_point", "position": [0.0, 0.6, 0.0]},
        ],
        "detailScale": 1.0,
    })
    return size


# ---------------------------------------------------------------------------
# 2. PRIMARY STRUCTURE — rail_beam
# ---------------------------------------------------------------------------

def build_rail_beam() -> int:
    """Extruded aluminum I-beam ~1.6 m long, T-slot top for the rocket fin shoes.

    Shape-parametric: the silhouette of the rail beam encodes the physical
    `cfg.rail_length_m` (1.6 m default per ``buildLauncher.ts`` clamp).
    The runtime shaper owns the length; this GLB provides the cross-section
    profile + bevels + material slot, then the runtime stretches +Y to
    match the operator-authored length.
    """
    bpy = _bpy()
    category, part_id = "rails", "rail_beam"
    coll = _new_collection(f"{category}__{part_id}")

    length = 1.6  # native axial length, matches buildRail default clamp

    # ── Beam body — box stretched along +Y, 40 mm × 60 mm cross-section ───
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    beam = bpy.context.active_object
    beam.name = "rail_beam_body"
    beam.scale = (0.040 / 2.0, length / 2.0, 0.060 / 2.0)
    beam.location = (0.0, length / 2.0, 0.0)
    assign_material_slot(beam, "primary")
    bevel_all_edges(beam, width_m=0.0015)
    # Panel lines: 4 etched seams along the length (top + bottom + 2 sides).
    # Cube primitive has vertices 0-7; opposite top edges along +Y are
    # (4,5) ↔ (6,7) on Blender's default layout. The bevel modifier
    # consumes the crease set here.
    make_panel_lines(beam, [(0, 1), (2, 3), (4, 5), (6, 7)])
    _link_to(coll, beam)

    # ── T-slot top rail — a smaller raised box on top of the beam ─────────
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    tslot = bpy.context.active_object
    tslot.name = "rail_beam_tslot"
    tslot.scale = (0.022 / 2.0, length / 2.0, 0.012 / 2.0)
    tslot.location = (0.0, length / 2.0, 0.030 + 0.006)  # sits on top of beam
    assign_material_slot(tslot, "secondary")
    bevel_all_edges(tslot, width_m=0.0010)
    make_panel_lines(tslot, [(0, 1), (2, 3)])
    _link_to(coll, tslot)

    size = export_glb(coll, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "shape-parametric",
        "nativeAxial": length,
        "nativeRadius": 0.030,  # half of the 60-mm beam width
        # The runtime scales the beam along Y to `cfg.rail_length_m` and
        # uses the cross-section as the rail_width.
        "scaleAxes": {"xz": "rail_width", "y": "rail_length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
            {"name": "tip", "position": [0.0, length, 0.0]},
        ],
        "detailScale": 1.0,
    })
    return size


# ---------------------------------------------------------------------------
# 3. HARDWARE RING #1 — rail_clamp_M16
# ---------------------------------------------------------------------------

def build_rail_clamp_M16() -> int:
    """6-bolt mounting ring at the rail mid-point.

    Pure-scale hardware: the clamp is a baked ring whose runtime detail
    counter-scales (detailScale = 0.5) so the bolts stay readable even
    when the assembly is rendered at a long viewing distance.
    """
    bpy = _bpy()
    category, part_id = "hardware", "rail_clamp_M16"
    coll = _new_collection(f"{category}__{part_id}")

    ring_radius = 0.045  # 45 mm clamp around the rail beam
    ring_thickness = 0.018  # 18 mm wide ring

    # ── Ring body — torus is the simplest readable clamp silhouette ───────
    bpy.ops.mesh.primitive_torus_add(
        major_radius=ring_radius,
        minor_radius=ring_thickness / 2.0,
        major_segments=24,
        minor_segments=8,
    )
    ring = bpy.context.active_object
    ring.name = "rail_clamp_ring"
    ring.rotation_euler = (math.radians(90), 0.0, 0.0)  # +Y-axial
    assign_material_slot(ring, "hardware")
    bevel_all_edges(ring, width_m=0.0010)
    _link_to(coll, ring)

    # ── 6 M16 bolts evenly around the ring (axial = +Y) ───────────────────
    bolts = add_bolt_ring(
        parent=ring,
        ring_radius_m=ring_radius,
        count=6,
        bolt_diameter_m=0.016,
        axis="Y",
    )
    for b in bolts:
        _link_to(coll, b)

    size = export_glb(coll, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": ring_thickness,
        "nativeRadius": ring_radius,
        "scaleAxes": {"xz": "rail_width", "y": "rail_length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
        ],
        # Counter-scale: when the host scales up, the bolt detail stays
        # readable rather than ballooning out of proportion.
        "detailScale": 0.5,
    })
    return size


# ---------------------------------------------------------------------------
# 4. HARDWARE RING #2 — rail_trigger_grip
# ---------------------------------------------------------------------------

def build_rail_trigger_grip() -> int:
    """Pistol-grip + trigger assembly bolted near the rear of the rail.

    Pure-scale hardware: the grip's bolt-ring mount is a 4-bolt M10
    pattern at the rear collar where the grip attaches to the rail beam.
    The grip body itself is a stylised pistol grip swept down-and-back.
    """
    bpy = _bpy()
    category, part_id = "hardware", "rail_trigger_grip"
    coll = _new_collection(f"{category}__{part_id}")

    # ── Mounting collar that wraps the rear of the beam ───────────────────
    collar_radius = 0.040
    collar_thickness = 0.022
    bpy.ops.mesh.primitive_torus_add(
        major_radius=collar_radius,
        minor_radius=collar_thickness / 2.0,
        major_segments=20,
        minor_segments=8,
    )
    collar = bpy.context.active_object
    collar.name = "trigger_collar"
    collar.rotation_euler = (math.radians(90), 0.0, 0.0)
    assign_material_slot(collar, "hardware")
    bevel_all_edges(collar, width_m=0.0010)
    _link_to(coll, collar)

    # ── Pistol grip body — angled cylinder hanging below the collar ───────
    grip_len = 0.130  # 130 mm grip length
    bpy.ops.mesh.primitive_cylinder_add(radius=0.018, depth=grip_len, vertices=12)
    grip = bpy.context.active_object
    grip.name = "trigger_grip_body"
    # Cylinder defaults along +Z; rotate so the grip swings 70° back-and-down.
    grip.rotation_euler = (math.radians(70), 0.0, 0.0)
    grip.location = (0.0, -0.040, -grip_len / 2.0)
    assign_material_slot(grip, "secondary")
    bevel_all_edges(grip, width_m=0.0012)
    make_panel_lines(grip, [(0, 1)])
    _link_to(coll, grip)

    # ── Trigger tab — small cube protruding forward of the grip ────────────
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    trigger = bpy.context.active_object
    trigger.name = "trigger_tab"
    trigger.scale = (0.012 / 2.0, 0.030 / 2.0, 0.024 / 2.0)
    trigger.location = (0.0, 0.020, -0.060)
    assign_material_slot(trigger, "accent")
    bevel_all_edges(trigger, width_m=0.0010)
    _link_to(coll, trigger)

    # ── 4 M10 bolts holding the collar to the beam ────────────────────────
    bolts = add_bolt_ring(
        parent=collar,
        ring_radius_m=collar_radius,
        count=4,
        bolt_diameter_m=0.010,
        axis="Y",
    )
    for b in bolts:
        _link_to(coll, b)

    size = export_glb(coll, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": collar_thickness,
        "nativeRadius": collar_radius,
        "scaleAxes": {"xz": "rail_width", "y": "rail_length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
        ],
        "detailScale": 0.5,
    })
    return size


# ---------------------------------------------------------------------------
# 5. DETAIL — rail_picatinny_strip
# ---------------------------------------------------------------------------

def build_rail_picatinny_strip() -> int:
    """20-mm Picatinny accessory rail along the side of the beam.

    Pure-scale detail / accent band: an array of square teeth in the
    NATO STANAG 4694 / MIL-STD-1913 cross-section so optics + sights
    can clamp anywhere along the length. detailScale = 0.5 keeps the
    teeth crisp under host-scale.
    """
    bpy = _bpy()
    category, part_id = "detail", "rail_picatinny_strip"
    coll = _new_collection(f"{category}__{part_id}")

    strip_length = 0.200  # 200 mm reference strip (runtime tiles to length)
    strip_width = 0.0211  # 21.1 mm — STANAG 4694 picatinny base width
    strip_height = 0.010  # 10 mm overall height

    # ── Base of the strip ─────────────────────────────────────────────────
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    base = bpy.context.active_object
    base.name = "picatinny_base"
    base.scale = (strip_width / 2.0, strip_length / 2.0, strip_height / 2.0)
    base.location = (0.0, strip_length / 2.0, 0.0)
    assign_material_slot(base, "secondary")
    bevel_all_edges(base, width_m=0.0012)
    # 2 etched side seams running the length of the strip — the picatinny
    # spec's characteristic shoulder lines.
    make_panel_lines(base, [(0, 1), (2, 3)])
    _link_to(coll, base)

    # ── Repeating teeth — small raised cubes spaced at the picatinny pitch
    # (10.4 mm slot pitch per MIL-STD-1913).
    tooth_pitch = 0.0104
    tooth_count = max(2, int(strip_length / tooth_pitch))
    for i in range(tooth_count):
        bpy.ops.mesh.primitive_cube_add(size=1.0)
        tooth = bpy.context.active_object
        tooth.name = f"picatinny_tooth_{i:02d}"
        tooth.scale = (strip_width / 2.0, 0.0040 / 2.0, 0.0030 / 2.0)
        tooth.location = (0.0, (i + 0.5) * tooth_pitch, strip_height / 2.0 + 0.0015)
        assign_material_slot(tooth, "secondary")
        bevel_all_edges(tooth, width_m=0.0010)
        _link_to(coll, tooth)

    size = export_glb(coll, _glb_path(category, part_id))

    write_part_json(category, part_id, {
        "partClass": "pure-scale",
        "nativeAxial": strip_length,
        "nativeRadius": strip_width / 2.0,
        # Runs along the rail beam, so XZ tracks the beam cross-section
        # and Y tracks the operator-authored rail_length.
        "scaleAxes": {"xz": "rail_width", "y": "rail_length"},
        "mountPoints": [
            {"name": "base", "position": [0.0, 0.0, 0.0]},
        ],
        "detailScale": 0.5,
    })
    return size


# ---------------------------------------------------------------------------
# Main — invoke all 5 build_* in the canonical order
# ---------------------------------------------------------------------------

_BUILD_ORDER = (
    ("hosts/tripod_stand",          build_tripod_stand),
    ("rails/rail_beam",             build_rail_beam),
    ("hardware/rail_clamp_M16",     build_rail_clamp_M16),
    ("hardware/rail_trigger_grip",  build_rail_trigger_grip),
    ("detail/rail_picatinny_strip", build_rail_picatinny_strip),
)


def main() -> None:
    for label, fn in _BUILD_ORDER:
        size = fn()
        print(f"  rail :: {label:<36s} -> {size} B")
    print("rail authored: 5 parts (host + primary + 2 hardware + detail)")


if __name__ == "__main__":
    # Confirm the palette key the contracts assume is present — fail fast
    # if `_blender_helpers.LauncherPalettes` ever drifts.
    assert "tactical" in LauncherPalettes, "rail.py expects the 'tactical' palette"
    _ = PALETTE  # silence the unused-import linter in pure-static review
    main()
