# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 2 — archetype script for ``aircraft_rail``.

Role: aircraft wingtip / underwing RAIL launcher (AIM-9 LAU-7 on F-16
pattern) — captive launch rail, missile slides forward off the rail at
release. The launch rail is bolted to a wing-tip stub host; the missile
is retained by a forward + rear lug pair and serviced by an umbilical
data-link plug behind a small access cover.

This script authors ONE GLB + matching ``part.json`` contract per part
into ``web/public/data/launchers/<category>/<id>/`` (resolved against
the repo root above this file). Convention is identical to the rocket-
side parts pipeline at ``web/blender/parts/_common/`` and to the
launcher-side Phase A SSOT at ``web/blender/launchers/_common/`` —
+Y axial, 1 unit = 1 metre, ≥1 mm bevels, edge-loop panel lines,
instanced bolt-ring hardware, named PBR material slots from the
``aircraft`` palette.

Parts authored (≥5 per Phase 2 acceptance bar):

  1. ``hosts/aircraft_wingtip_stub``   — short NACA tip slice host (pure-scale).
  2. ``rails/rail_launcher_LAU7``      — LAU-7-pattern launch rail beam (shape-parametric).
  3. ``hardware/rail_forward_lug``     — forward retention lug + bolt ring (pure-scale).
  4. ``hardware/rail_rear_lug``        — rear retention lug + breech-block contact (pure-scale).
  5. ``detail/rail_data_link``         — umbilical data-link plug + cover panel (pure-scale).

Plan: ``PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md``
§Phase 2 — per-archetype Blender authoring (ultracode, worktree-isolated).

Rule #38: this script is AUTHORED here; GLB rendering is deferred until
the Blender pipeline runs. The script must be runnable as
``blender --background --python web/blender/launchers/aircraft_rail.py``
from the repo root once Blender is available — no other dependencies.
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Any

# Make this file runnable both as a module (``python -m
# web.blender.launchers.aircraft_rail``) and as a script Blender exec's
# directly (``blender --background --python …/aircraft_rail.py``).
# Blender sets __package__ = None when running --python, so the relative
# import below would fail — we fall back to a sys.path bump in that case.
try:
    from ._common._blender_helpers import (  # type: ignore[import-not-found]
        LauncherPalettes,
        add_bolt_ring,
        assign_material_slot,
        bevel_all_edges,
        export_glb,
        make_panel_lines,
    )
except ImportError:  # pragma: no cover — Blender --python fallback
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
# Path resolution — every GLB + part.json lands under
# ``<repo>/web/public/data/launchers/<category>/<id>/``.
# ---------------------------------------------------------------------------

# This file lives at <repo>/web/blender/launchers/aircraft_rail.py, so
# the repo root is three parents up.
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_PARTS_ROOT = os.path.join(_REPO_ROOT, "web", "public", "data", "launchers")
_ARCHETYPE_PALETTE = "aircraft"


def _out_dir(category: str, part_id: str) -> str:
    return os.path.join(_PARTS_ROOT, category, part_id)


def _glb_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "model.glb")


def _contract_path(category: str, part_id: str) -> str:
    return os.path.join(_out_dir(category, part_id), "part.json")


def write_part_json(category: str, part_id: str, contract: dict[str, Any]) -> str:
    """Emit the ``part.json`` contract beside the part's ``model.glb``.

    The schema mirrors the precedent at
    ``web/public/data/parts/nosecones/haack/part.json`` (rocket-side):
    a flat JSON object with ``partClass`` / ``nativeAxial`` /
    ``nativeRadius`` / ``scaleAxes`` / ``mountPoints`` / ``detailScale``.
    """
    out_path = _contract_path(category, part_id)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(contract, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return out_path


# ---------------------------------------------------------------------------
# Blender helpers (lazy-imported so static review of this file does not
# require bpy to be installed — matches _blender_helpers.py convention).
# ---------------------------------------------------------------------------


def _bpy():
    import bpy  # type: ignore[import-not-found]
    return bpy


def _reset_scene() -> None:
    """Wipe the default Blender scene so each part starts from a known state."""
    bpy = _bpy()
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block in list(bpy.data.meshes):
        bpy.data.meshes.remove(block)
    for block in list(bpy.data.materials):
        bpy.data.materials.remove(block)


# ---------------------------------------------------------------------------
# Part 1 — HOST: aircraft wingtip stub (~1 m chord NACA tip slice).
# ---------------------------------------------------------------------------

def build_aircraft_wingtip_stub() -> int:
    """Wingtip-stub host — short NACA tip slice, ~1 m chord, ~0.18 m thick.

    The host is the environmental base the LAU-7 rail bolts onto. We
    model it as a low-extrusion box with a tapered leading edge to
    suggest a NACA section without paying the full airfoil-curve byte
    bill (the runtime enhancer replaces the material at load anyway).
    """
    bpy = _bpy()
    _reset_scene()

    chord = 1.0   # +Y chord length (axial)
    thickness = 0.18
    span_slice = 0.45  # X width — short stub poking out from the wing

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    obj = bpy.context.active_object
    obj.name = "host_aircraft_wingtip_stub"
    obj.scale = (span_slice, chord, thickness)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # Tip taper — pull the leading-edge vertices in toward the chord to
    # suggest the rounded NACA leading edge.
    mesh = obj.data
    for v in mesh.vertices:
        if v.co.y > 0.0:
            v.co.x *= 0.35
            v.co.z *= 0.55

    # Panel lines: a single chord-wise seam along the upper surface.
    upper_loop = [i for i, v in enumerate(mesh.vertices) if v.co.z > 0.0]
    if len(upper_loop) >= 2:
        make_panel_lines(obj, [tuple(upper_loop)])

    bevel_all_edges(obj, width_m=0.002)
    assign_material_slot(obj, "host")

    # Hosts emit a single attach_point where the LAU-7 rail bolts on —
    # the runtime composer snaps the primary structure here.
    out = _glb_path("hosts", "aircraft_wingtip_stub")
    size = export_glb(obj, out)

    write_part_json(
        "hosts",
        "aircraft_wingtip_stub",
        {
            "partClass": "pure-scale",
            "nativeAxial": chord,
            "nativeRadius": span_slice * 0.5,
            "scaleAxes": {"xz": "host_size", "y": "host_size"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
                {"name": "attach_point", "position": [0.0, 0.0, thickness * 0.5]},
            ],
            "detailScale": 1.0,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 2 — PRIMARY STRUCTURE: LAU-7-pattern launch rail beam (~2 m, T-slot).
# ---------------------------------------------------------------------------

def build_rail_launcher_LAU7() -> int:
    """LAU-7-pattern rail launcher — ~2 m long with a T-slot rail along its underside.

    Shape-parametric: the silhouette LENGTH carries physical meaning
    (motor burn time × release velocity must match the rail dwell). The
    runtime composer scales this part along Y by ``rail_length`` so the
    operator-authored ``rail_length_m`` (see ``buildLauncher.ts`` line
    2060) drives the visible geometry, never the texture detail.
    """
    bpy = _bpy()
    _reset_scene()

    rail_len = 2.0           # native +Y length
    rail_width = 0.090       # ~9 cm beam (matches buildLauncher.ts beveledBox)
    rail_height = 0.070

    # Main beam — rectangular extrusion, +Y along the rail axis.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    beam = bpy.context.active_object
    beam.name = "rail_launcher_LAU7_beam"
    beam.scale = (rail_width, rail_len, rail_height)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # T-slot along the underside — sketch a narrow groove as a child cube
    # subtracted via boolean (BEVEL handled separately on the parent so
    # the slot edges still get the ≥1 mm bevel pass).
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, -rail_height * 0.5))
    slot = bpy.context.active_object
    slot.name = "rail_launcher_LAU7_tslot"
    slot.scale = (rail_width * 0.45, rail_len * 0.96, rail_height * 0.40)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bool_mod = beam.modifiers.new(name="TSlot", type="BOOLEAN")
    bool_mod.operation = "DIFFERENCE"
    bool_mod.object = slot

    # Panel lines: longitudinal edge loops along the top of the beam.
    mesh = beam.data
    top_indices = [i for i, v in enumerate(mesh.vertices) if v.co.z > 0.0]
    if len(top_indices) >= 2:
        make_panel_lines(beam, [tuple(top_indices)])

    bevel_all_edges(beam, width_m=0.002)
    assign_material_slot(beam, "primary")
    # The T-slot helper inherits the same material (it is differenced out).
    assign_material_slot(slot, "primary")

    out = _glb_path("rails", "rail_launcher_LAU7")
    size = export_glb(beam, out)

    write_part_json(
        "rails",
        "rail_launcher_LAU7",
        {
            "partClass": "shape-parametric",
            "nativeAxial": rail_len,
            "nativeRadius": max(rail_width, rail_height) * 0.5,
            "scaleAxes": {"xz": "rail_width", "y": "rail_length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, -rail_len * 0.5, 0.0]},
                {"name": "tip", "position": [0.0, rail_len * 0.5, 0.0]},
                # Forward + rear lug attach points — matched by the
                # hardware-ring parts below.
                {"name": "forward_lug", "position": [0.0, rail_len * 0.35, -rail_height * 0.5]},
                {"name": "rear_lug", "position": [0.0, -rail_len * 0.35, -rail_height * 0.5]},
            ],
            "detailScale": 1.0,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 3 — HARDWARE RING #1: forward missile retention lug.
# ---------------------------------------------------------------------------

def build_rail_forward_lug() -> int:
    """Forward missile retention lug — the lug the missile's nose-side hanger drops onto.

    Hardware-class ring part: pure-scale, ``detailScale: 0.5`` so the
    bolt ring counter-scales when the runtime composer scales the host
    up (so the bolts don't bloat into silly cartoon hardware).
    """
    bpy = _bpy()
    _reset_scene()

    lug_radius = 0.045     # ~9 cm outer diameter
    lug_height = 0.060     # ~6 cm tall

    bpy.ops.mesh.primitive_cylinder_add(
        radius=lug_radius,
        depth=lug_height,
        vertices=20,
        location=(0.0, 0.0, 0.0),
    )
    lug = bpy.context.active_object
    lug.name = "rail_forward_lug"
    # Rotate so the cylinder axis aligns with +Y (rail axis convention).
    lug.rotation_euler = (math.radians(90), 0.0, 0.0)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

    bevel_all_edges(lug, width_m=0.0015)
    assign_material_slot(lug, "hardware")

    # Bolt ring around the lug base — six bolts, axis +Y.
    add_bolt_ring(
        lug,
        ring_radius_m=lug_radius * 0.78,
        count=6,
        bolt_diameter_m=0.010,
        axis="Y",
    )

    out = _glb_path("hardware", "rail_forward_lug")
    size = export_glb(lug, out)

    write_part_json(
        "hardware",
        "rail_forward_lug",
        {
            "partClass": "pure-scale",
            "nativeAxial": lug_height,
            "nativeRadius": lug_radius,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 4 — HARDWARE RING #2: rear retention lug + breech-block contact.
# ---------------------------------------------------------------------------

def build_rail_rear_lug() -> int:
    """Rear missile retention lug — also carries the breech-block contact face.

    The rear lug is slightly larger than the forward lug (it bears the
    motor thrust during the captive run) and gets eight bolts instead
    of six.
    """
    bpy = _bpy()
    _reset_scene()

    lug_radius = 0.052     # ~10 cm outer diameter
    lug_height = 0.075     # ~7.5 cm tall

    bpy.ops.mesh.primitive_cylinder_add(
        radius=lug_radius,
        depth=lug_height,
        vertices=20,
        location=(0.0, 0.0, 0.0),
    )
    lug = bpy.context.active_object
    lug.name = "rail_rear_lug"
    lug.rotation_euler = (math.radians(90), 0.0, 0.0)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

    # Breech-block contact pad — a flat square poking out the rear face.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -lug_height * 0.5 - 0.010, 0.0))
    pad = bpy.context.active_object
    pad.name = "rail_rear_lug_breech_pad"
    pad.scale = (lug_radius * 0.9, 0.020, lug_radius * 0.9)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    pad.parent = lug
    assign_material_slot(pad, "secondary")
    bevel_all_edges(pad, width_m=0.0012)

    bevel_all_edges(lug, width_m=0.0015)
    assign_material_slot(lug, "hardware")

    # Bolt ring — eight bolts, axis +Y.
    add_bolt_ring(
        lug,
        ring_radius_m=lug_radius * 0.80,
        count=8,
        bolt_diameter_m=0.012,
        axis="Y",
    )

    out = _glb_path("hardware", "rail_rear_lug")
    size = export_glb(lug, out)

    write_part_json(
        "hardware",
        "rail_rear_lug",
        {
            "partClass": "pure-scale",
            "nativeAxial": lug_height,
            "nativeRadius": lug_radius,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Part 5 — DETAIL / ACCENT: umbilical data-link plug + cover panel.
# ---------------------------------------------------------------------------

def build_rail_data_link() -> int:
    """Umbilical data-link plug + small access cover panel.

    The accent band that breaks up the otherwise uniform rail beam —
    used by ground crew + missile pre-launch BIT chatter. A flat plate
    with a recessed plug body and a small bolt ring around its perimeter.
    """
    bpy = _bpy()
    _reset_scene()

    panel_w = 0.080
    panel_y = 0.120  # axial length of the cover panel
    panel_t = 0.008  # plate thickness

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    panel = bpy.context.active_object
    panel.name = "rail_data_link_panel"
    panel.scale = (panel_w, panel_y, panel_t)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    assign_material_slot(panel, "accent")

    # Plug body — a short cylinder set into the centre of the panel.
    bpy.ops.mesh.primitive_cylinder_add(
        radius=0.014,
        depth=0.016,
        vertices=16,
        location=(0.0, 0.0, panel_t * 0.5 + 0.008),
    )
    plug = bpy.context.active_object
    plug.name = "rail_data_link_plug"
    assign_material_slot(plug, "hardware")
    plug.parent = panel

    # Panel-line seam down the long axis of the cover plate.
    mesh = panel.data
    top_loop = [i for i, v in enumerate(mesh.vertices) if v.co.z > 0.0]
    if len(top_loop) >= 2:
        make_panel_lines(panel, [tuple(top_loop)])

    bevel_all_edges(panel, width_m=0.0010)
    bevel_all_edges(plug, width_m=0.0010)

    # Four bolt heads — one near each corner of the cover panel.
    add_bolt_ring(
        panel,
        ring_radius_m=min(panel_w, panel_y) * 0.40,
        count=4,
        bolt_diameter_m=0.006,
        axis="Z",
    )

    out = _glb_path("detail", "rail_data_link")
    size = export_glb(panel, out)

    write_part_json(
        "detail",
        "rail_data_link",
        {
            "partClass": "pure-scale",
            "nativeAxial": panel_y,
            "nativeRadius": panel_w * 0.5,
            "scaleAxes": {"xz": "diameter", "y": "length"},
            "mountPoints": [
                {"name": "base", "position": [0.0, 0.0, 0.0]},
            ],
            "detailScale": 0.5,
        },
    )
    return size


# ---------------------------------------------------------------------------
# Driver — call every build_* function in order.
# ---------------------------------------------------------------------------

_BUILD_ORDER = (
    ("hosts/aircraft_wingtip_stub",   build_aircraft_wingtip_stub),
    ("rails/rail_launcher_LAU7",      build_rail_launcher_LAU7),
    ("hardware/rail_forward_lug",     build_rail_forward_lug),
    ("hardware/rail_rear_lug",        build_rail_rear_lug),
    ("detail/rail_data_link",         build_rail_data_link),
)


def main() -> None:
    """Drive every build_* function in order; print a one-line summary.

    Reference the palette key once so a static import is recorded — the
    runtime enhancer rewires material slots to ``LauncherPalettes`` at
    load time (see _common/_blender_helpers.py).
    """
    _ = LauncherPalettes[_ARCHETYPE_PALETTE]  # palette key sanity check
    for label, fn in _BUILD_ORDER:
        size = fn()
        print(f"  {label:40s} {size:>6d} B")
    print(
        "aircraft_rail authored: 5 parts (host + primary + 2 hardware + detail)"
    )


if __name__ == "__main__":
    main()
