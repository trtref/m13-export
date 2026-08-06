# SPDX-License-Identifier: Apache-2.0
# tools/parts/part_specs.py
#
# J-PARTS.S2 — shared parametric part definitions + a dependency-free glTF 2.0
# (.glb) writer. Imported by BOTH generators so the geometry is authored once:
#   * build_parts_direct.py — numpy-only, runs in CI/headless (no Blender).
#   * build_parts.py        — Blender bpy (authoritative artist source).
#
# Conventions (match web/src/composers/buildRocket.ts):
#   * Units = metres. Reference sizes; the runtime scales per RocketSpec.
#   * +Y is the axial "up"/nose direction; the rocket is centred on Y at runtime.
#   * CCW winding = front face. Smooth vertex normals.
#
# Geometry here is "clean professional hard-surface" (Level 2): correct normals,
# tangent-ogive / bell lathes, beveled fin. High-detail greebles (boolean panel
# insets, array-modifier bolt rings) live in the Blender script.

import json
import struct
import hashlib
import numpy as np


# ---------------------------------------------------------------------------
# Geometry builders — each returns (positions Nx3, normals Nx3, indices Mx3)
# ---------------------------------------------------------------------------

def _vertex_normals(positions: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Smooth per-vertex normals by accumulating triangle face normals."""
    normals = np.zeros_like(positions)
    tris = positions[faces]                 # (F, 3, 3)
    fn = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    # Accumulate onto each vertex of each face.
    for k in range(3):
        np.add.at(normals, faces[:, k], fn)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    lengths[lengths == 0] = 1.0
    return (normals / lengths).astype(np.float32)


def _combine(*meshes) -> tuple:
    """Concatenate (pos, nrm, faces) meshes, offsetting face indices. Normals
    are kept per-mesh (already computed) so seams stay crisp between greebles
    and the host surface."""
    all_pos, all_nrm, all_faces = [], [], []
    base = 0
    for pos, nrm, faces in meshes:
        all_pos.append(pos)
        all_nrm.append(nrm)
        all_faces.append(faces + base)
        base += pos.shape[0]
    return (np.vstack(all_pos).astype(np.float32),
            np.vstack(all_nrm).astype(np.float32),
            np.vstack(all_faces).astype(np.uint32))


def _normalised_axis(values: np.ndarray) -> np.ndarray:
    """Map one position axis to [0, 1] without introducing NaN/Inf."""
    minimum = float(np.min(values))
    span = float(np.max(values)) - minimum
    if span <= 1.0e-12:
        return np.zeros(values.shape, dtype=np.float32)
    return ((values - minimum) / span).astype(np.float32)


def topology_uv_mesh(positions: np.ndarray, normals: np.ndarray,
                     faces: np.ndarray, strategy: str) -> tuple:
    """Return an indexed mesh with deterministic, topology-appropriate UVs.

    Vertices are split per triangle because a single source vertex can sit on
    both sides of a cylindrical seam or on differently projected faces of a
    hard-surface box. Keeping one UV per shared source vertex would smear the
    procedural panel maps across those boundaries.

    ``cylindrical`` maps radial walls around +Y and projects axial caps in XZ.
    ``box`` chooses the dominant face plane per triangle. Both strategies
    preserve the authored smooth normals while making every emitted UV finite.
    """
    if strategy not in ("cylindrical", "box"):
        raise ValueError(f"unsupported UV strategy: {strategy}")

    source_pos = np.asarray(positions, dtype=np.float32)
    source_nrm = np.asarray(normals, dtype=np.float32)
    source_faces = np.asarray(faces, dtype=np.uint32).reshape(-1, 3)
    axis_uv = {
        "x": _normalised_axis(source_pos[:, 0]),
        "y": _normalised_axis(source_pos[:, 1]),
        "z": _normalised_axis(source_pos[:, 2]),
    }

    out_pos = []
    out_nrm = []
    out_uv = []
    for face in source_faces:
        tri = source_pos[face]
        face_normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        length = float(np.linalg.norm(face_normal))
        degenerate = length <= 1.0e-12
        if not degenerate:
            face_normal = face_normal / length
        else:
            # Existing lathe tips can contain zero-area companion triangles.
            # Their authored vertex normals still provide a stable projection.
            face_normal = np.mean(source_nrm[face], axis=0)

        axial_span = float(np.max(tri[:, 1]) - np.min(tri[:, 1]))
        if strategy == "cylindrical" and axial_span > 1.0e-12:
            angles = (
                np.arctan2(tri[:, 2], tri[:, 0]) / (2.0 * np.pi) + 0.5
            ).astype(np.float32)
            # Unwrap only this triangle at the 0/1 seam. Values above 1 are
            # valid with the shared RepeatWrapping textures and avoid a smear.
            if float(np.max(angles) - np.min(angles)) > 0.5:
                angles = np.where(angles < 0.5, angles + 1.0, angles)
            triangle_uv = np.column_stack(
                [angles, axis_uv["y"][face]],
            ).astype(np.float32)
        else:
            dominant = int(np.argmax(np.abs(face_normal)))
            if dominant == 0:       # X-normal face -> Z/Y plane
                triangle_uv = np.column_stack(
                    [axis_uv["z"][face], axis_uv["y"][face]],
                )
            elif dominant == 1:     # Y-normal face -> X/Z plane
                triangle_uv = np.column_stack(
                    [axis_uv["x"][face], axis_uv["z"][face]],
                )
            else:                   # Z-normal face -> X/Y plane
                triangle_uv = np.column_stack(
                    [axis_uv["x"][face], axis_uv["y"][face]],
                )

        out_pos.append(tri)
        out_nrm.append(source_nrm[face])
        out_uv.append(triangle_uv)

    expanded_pos = np.vstack(out_pos).astype(np.float32)
    expanded_nrm = np.vstack(out_nrm).astype(np.float32)
    expanded_uv = np.vstack(out_uv).astype(np.float32)
    expanded_faces = np.arange(expanded_pos.shape[0], dtype=np.uint32).reshape(-1, 3)
    if not np.isfinite(expanded_uv).all():
        raise ValueError("generated part UVs contain NaN or Inf")
    return expanded_pos, expanded_nrm, expanded_uv, expanded_faces


def _box(center, half) -> tuple:
    """An axis-aligned box at `center` with half-extents `half` (both len-3)."""
    cx, cy, cz = center
    hx, hy, hz = half
    corners = np.array([
        [cx - hx, cy - hy, cz - hz], [cx + hx, cy - hy, cz - hz],
        [cx + hx, cy + hy, cz - hz], [cx - hx, cy + hy, cz - hz],
        [cx - hx, cy - hy, cz + hz], [cx + hx, cy - hy, cz + hz],
        [cx + hx, cy + hy, cz + hz], [cx - hx, cy + hy, cz + hz],
    ], dtype=np.float32)
    faces = np.array([
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [3, 7, 6], [3, 6, 2],
        [1, 2, 6], [1, 6, 5], [0, 4, 7], [0, 7, 3],
    ], dtype=np.uint32)
    return corners, _vertex_normals(corners, faces), faces


def build_acs_band(radius=0.10, height=0.025, nubs=8, segments=48) -> tuple:
    """An attitude-control-system thruster band: a raised ring around the body
    with `nubs` small thruster ports spaced around it (AR-4/AR-5 missiles —
    aim120/meteor/patriot/sm2/sm6). Physics-neutral OVERLAY detail (Rule #85),
    centred on y=0, spanning y∈[−height/2, height/2]. Scales by body diameter.
    """
    parts = [_ring_band(radius * 1.03, -height / 2, height / 2, segments)]
    nub_h = height * 0.35
    for k in range(nubs):
        a = 2.0 * np.pi * k / nubs
        cx, cz = radius * 1.06 * np.cos(a), radius * 1.06 * np.sin(a)
        parts.append(_box([cx, 0.0, cz], [nub_h, nub_h, nub_h]))
    return _combine(*parts)


def _ring_band(radius, y0, y1, segments=48) -> tuple:
    """A short raised cylindrical band [y0,y1] at `radius` — a bolt-ring /
    stiffener greeble. Caps are omitted (it sits flush on the host tube)."""
    prof = np.array([[radius, y0], [radius, y1]], dtype=np.float32)
    return _lathe(prof, segments)


def _lathe(profile: np.ndarray, segments: int) -> tuple:
    """Revolve a 2-D profile (radius, y) around the Y axis.

    profile: (P, 2) array of (radius_x, y). Returns (positions, normals, faces).
    Builds a quad grid (P-1) rings x `segments`, two triangles per quad.
    """
    p = profile.shape[0]
    ang = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
    cos, sin = np.cos(ang), np.sin(ang)
    # positions[i, j] for profile point i, angle j
    rs = profile[:, 0][:, None]
    ys = profile[:, 1][:, None]
    xs = rs * cos[None, :]
    zs = rs * sin[None, :]
    ys = np.broadcast_to(ys, xs.shape)
    pos = np.stack([xs, ys, zs], axis=-1).reshape(-1, 3).astype(np.float32)

    faces = []
    for i in range(p - 1):
        for j in range(segments):
            j2 = (j + 1) % segments
            a = i * segments + j
            b = i * segments + j2
            c = (i + 1) * segments + j
            d = (i + 1) * segments + j2
            faces.append([a, c, d])
            faces.append([a, d, b])
    faces = np.array(faces, dtype=np.uint32)
    return pos, _vertex_normals(pos, faces), faces


def build_body_plain(radius=0.10, length=1.0, segments=48, rings=3) -> tuple:
    """Detailed body section: a clean nominal-radius tube + raised bolt-ring
    bands at the section breaks — the hard-surface detail the procedural
    cylinder lacks. The tube stays at exactly `radius` (the declared
    nativeRadius) so the runtime scales the diameter correctly; the rings ride
    slightly proud and read as panel/stiffener joints. Spans y∈[0,length].
    """
    prof = np.array([[radius, 0.0], [radius, length]], dtype=np.float32)
    parts = [_lathe(prof, segments)]
    # Bolt-ring bands at the interior section breaks (proud by ~6 % of radius).
    ring_r = radius * 1.06
    half = 0.010 * length
    for k in range(1, rings + 1):
        yc = length * k / (rings + 1)
        parts.append(_ring_band(ring_r, yc - half, yc + half, segments))
    return _combine(*parts)


def build_nose_ogive(base_radius=0.10, length=0.30, segments=48, steps=28) -> tuple:
    """Tangent-ogive nose: smooth pointed profile, base at y=0, tip at y=length."""
    R, L = base_radius, length
    rho = (R * R + L * L) / (2.0 * R)        # ogive radius
    ys = np.linspace(0.0, L, steps)
    prof = []
    for y in ys:
        # tangent ogive radius as a function of axial position
        x = np.sqrt(max(rho * rho - (L - y) ** 2, 0.0)) - (rho - R)
        prof.append([max(x, 0.0), y])
    prof = np.array(prof, dtype=np.float32)
    return _lathe(prof, segments)


def build_nose_conical(base_radius=0.10, length=0.30, segments=48, steps=20) -> tuple:
    """Straight-taper conical nose: base at y=0, sharp tip at y=length.

    Silhouette = r = R·(1 − t), matching buildRocket's 'conical' shaper so a
    family-matched swap reproduces the spec silhouette exactly (Rule #85).
    """
    R, L = base_radius, length
    ys = np.linspace(0.0, L, steps)
    prof = np.array([[max(R * (1.0 - y / L), 0.0005), y] for y in ys], dtype=np.float32)
    return _lathe(prof, segments)


def build_nose_seeker_dome(base_radius=0.10, length=0.30, segments=48, steps=24) -> tuple:
    """Blunt IR-seeker dome (FGM-148 Javelin reference): a short cylindrical
    lead-in then a true hemispherical cap — matches buildRocket's
    'hemispherical' shaper. The near-flat dome reads as a sensor window.
    """
    R, L = base_radius, length
    ys = np.linspace(0.0, L, steps)
    prof = []
    for y in ys:
        t = y / L
        if t < 0.5:
            r = R                                   # cylindrical lead-in
        else:
            tHemi = (t - 0.5) / 0.5
            r = R * np.sqrt(max(1.0 - tHemi * tHemi, 0.0))   # hemisphere cap
        prof.append([max(r, 0.0005), y])
    prof = np.array(prof, dtype=np.float32)
    return _lathe(prof, segments)


def build_nose_parabolic(base_radius=0.10, length=0.30, segments=48, steps=24) -> tuple:
    """Parabolic cruise nose: base at y=0, smooth tip at y=length."""
    R, L = base_radius, length
    ys = np.linspace(0.0, L, steps)
    prof = np.array([[max(R * (1.0 - (y / L) ** 2), 0.0005), y] for y in ys], dtype=np.float32)
    return _lathe(prof, segments)


def build_nose_haack(base_radius=0.10, length=0.30, segments=48, steps=28) -> tuple:
    """LD-Haack/von Karman-like nose approximation matching buildRocket's shaper."""
    R, L = base_radius, length
    ys = np.linspace(0.0, L, steps)
    prof = []
    for y in ys:
        t = y / L
        r = R * np.sqrt(max(0.0, 1.0 - t * t)) * (1.0 - 0.25 * t)
        prof.append([max(r, 0.0005), y])
    return _lathe(np.array(prof, dtype=np.float32), segments)


def build_nozzle_bell(throat_r=0.04, exit_r=0.09, length=0.15, segments=48, steps=24) -> tuple:
    """Convergent-divergent bell (throat at y=0, exit flare at y=length) with two
    raised stiffener rings — the cooling-jacket detail a bare lathe lacks. The
    bell profile reaches exactly `exit_r` (declared nativeRadius)."""
    ys = np.linspace(0.0, length, steps)
    prof = []
    for y in ys:
        t = y / length
        # Bell flare: quick divergence easing toward the exit (parabolic-ish).
        r = throat_r + (exit_r - throat_r) * (t ** 0.6)
        prof.append([r, y])
    prof = np.array(prof, dtype=np.float32)
    parts = [_lathe(prof, segments)]
    # Two stiffener rings around the diverging section (proud of the local wall).
    for t in (0.45, 0.75):
        yc = t * length
        rad = (throat_r + (exit_r - throat_r) * (t ** 0.6)) * 1.05
        parts.append(_ring_band(rad, yc - 0.006 * length, yc + 0.006 * length, segments))
    return _combine(*parts)


def build_fin_delta(root_chord=0.25, tip_chord=0.08, span=0.15,
                    thickness=0.012, sweep=0.10) -> tuple:
    """A single delta fin extruded with thickness + a chamfered leading edge.

    Lies in the Y(chord)-X(span) plane, thickness along Z. Root at x=0.
    Runtime reshapes the silhouette from spec (shape-parametric); this is the
    reference detail carrier.
    """
    h = thickness * 0.5
    # 2-D outline (chord = Y, span = X), root edge at x=0.
    outline = np.array([
        [0.0, 0.0],                 # root trailing
        [0.0, root_chord],          # root leading
        [span, sweep + tip_chord],  # tip leading
        [span, sweep],              # tip trailing
    ], dtype=np.float32)
    n = outline.shape[0]
    front = np.column_stack([outline[:, 0], outline[:, 1], np.full(n, h)])
    back = np.column_stack([outline[:, 0], outline[:, 1], np.full(n, -h)])
    pos = np.vstack([front, back]).astype(np.float32)
    faces = []
    # Front + back caps (fan).
    for i in range(1, n - 1):
        faces.append([0, i, i + 1])
        faces.append([n, n + i + 1, n + i])
    # Side walls.
    for i in range(n):
        j = (i + 1) % n
        a, b, c, d = i, j, n + i, n + j
        faces.append([a, c, b])
        faces.append([b, c, d])
    faces = np.array(faces, dtype=np.uint32)
    return pos, _vertex_normals(pos, faces), faces


def build_fin_conduit(length=0.25, radius=0.006, segments=16) -> tuple:
    """A thin cable-conduit rod running along the fin root (axial Y, y∈[0,length]).

    Physics-neutral DETAIL applied as an OVERLAY onto the procedural fin — it
    never participates in the aerodynamic silhouette (Rule #85), it just adds the
    hard-surface read the bare extruded fin lacks. A capped cylinder.
    """
    prof = np.array([[0.0, 0.0], [radius, 0.0],
                     [radius, length], [0.0, length]], dtype=np.float32)
    return _lathe(prof, segments)


def build_wing_spar(length=0.25, width=0.02, height=0.004) -> tuple:
    """A flat raised stiffener strip running chordwise along a cruise wing
    (axial Y∈[0,length], width along X, proud by `height` in ±Z). The cruise-wing
    analogue of `fin_conduit` — a wider, flatter read suited to a wing surface,
    not a round tail-fin rod. Physics-neutral OVERLAY (Rule #85). A thin box.
    """
    hw, hz = width * 0.5, height
    # 8-vertex box: y∈[0,length], x∈[-hw,hw], z∈[0,hz] (sits proud on the wing).
    corners = np.array([
        [-hw, 0.0, 0.0], [hw, 0.0, 0.0], [hw, length, 0.0], [-hw, length, 0.0],
        [-hw, 0.0, hz], [hw, 0.0, hz], [hw, length, hz], [-hw, length, hz],
    ], dtype=np.float32)
    faces = np.array([
        [0, 2, 1], [0, 3, 2],          # bottom
        [4, 5, 6], [4, 6, 7],          # top
        [0, 1, 5], [0, 5, 4],          # front
        [3, 7, 6], [3, 6, 2],          # back
        [1, 2, 6], [1, 6, 5],          # right
        [0, 4, 7], [0, 7, 3],          # left
    ], dtype=np.uint32)
    return corners, _vertex_normals(corners, faces), faces


def build_band_clamp(radius=0.10, height=0.025, segments=48, bolts=12) -> tuple:
    """A raised clamp band with small bolt blocks. Pure-scale greeble used for
    family signature rings (Javelin/couplers) without baking a whole body."""
    parts = [_ring_band(radius * 1.055, -height / 2, height / 2, segments)]
    bolt = height * 0.28
    for k in range(bolts):
        a = 2.0 * np.pi * k / bolts
        cx, cz = radius * 1.085 * np.cos(a), radius * 1.085 * np.sin(a)
        parts.append(_box([cx, 0.0, cz], [bolt, bolt, bolt]))
    return _combine(*parts)


def build_intake_scoop(length=0.35, width=0.11, depth=0.07) -> tuple:
    """A compact cruise-missile belly intake: tapered fairing + dark mouth.

    Local Y is the rocket axis. The scoop protrudes in local -Z when mounted
    under the body. Pure-scale detail; it never changes aero dimensions.
    """
    body = _box([0.0, length * 0.5, -depth * 0.45], [width * 0.5, length * 0.5, depth * 0.45])
    mouth = _box([0.0, length * 0.98, -depth * 0.45], [width * 0.48, length * 0.035, depth * 0.48])
    ramp = _box([0.0, length * 0.16, -depth * 0.25], [width * 0.35, length * 0.16, depth * 0.22])
    return _combine(body, mouth, ramp)


def build_wing_root_fairing(length=0.30, width=0.045, height=0.025) -> tuple:
    """A streamlined wing-root pad. Mounted on each side of a cruise missile
    body so wings read integrated instead of simply extruded from the tube."""
    main = _box([0.0, length * 0.5, 0.0], [width * 0.5, length * 0.5, height * 0.5])
    nose = _box([0.0, length * 0.92, 0.0], [width * 0.35, length * 0.08, height * 0.4])
    tail = _box([0.0, length * 0.08, 0.0], [width * 0.35, length * 0.08, height * 0.4])
    return _combine(main, nose, tail)


def build_boattail_skirt(body_radius=0.10, exit_radius=0.075, length=0.12, segments=48) -> tuple:
    """A short tapered aft skirt / boat-tail. Pure-scale tail detail for AR-5
    interceptors and SAM-like rockets."""
    prof = np.array([[body_radius, 0.0], [exit_radius, length]], dtype=np.float32)
    return _lathe(prof, segments)


def build_ramjet_duct(length=0.36, radius=0.10) -> tuple:
    """Twin side intake ducts for ramjet/ducted-rocket bodies. The two pods are
    authored as one neutral overlay that scales with body diameter."""
    duct_len = length
    pod_w = radius * 0.24
    pod_h = radius * 0.38
    x = radius * 1.08
    left = _box([-x, duct_len * 0.5, 0.0], [pod_w, duct_len * 0.5, pod_h])
    right = _box([x, duct_len * 0.5, 0.0], [pod_w, duct_len * 0.5, pod_h])
    return _combine(left, right)


# ---------------------------------------------------------------------------
# Materials (glTF PBR metallic-roughness)
# ---------------------------------------------------------------------------

MATERIALS = {
    "painted_metal": dict(baseColorFactor=[0.62, 0.64, 0.60, 1.0],
                          metallicFactor=0.85, roughnessFactor=0.42),
    "bare_aluminum": dict(baseColorFactor=[0.80, 0.82, 0.85, 1.0],
                          metallicFactor=1.0, roughnessFactor=0.30),
    "nozzle_steel": dict(baseColorFactor=[0.20, 0.19, 0.18, 1.0],
                         metallicFactor=1.0, roughnessFactor=0.55),
}


# ---------------------------------------------------------------------------
# Minimal glTF 2.0 / GLB writer (single mesh, single material, embedded buffer)
# ---------------------------------------------------------------------------

def write_glb(path, positions: np.ndarray, normals: np.ndarray,
              uvs: np.ndarray, indices: np.ndarray, material: dict):
    positions = np.ascontiguousarray(positions, dtype=np.float32)
    normals = np.ascontiguousarray(normals, dtype=np.float32)
    uvs = np.ascontiguousarray(uvs, dtype=np.float32)
    indices = np.ascontiguousarray(indices.reshape(-1), dtype=np.uint32)

    pos_bytes = positions.tobytes()
    nrm_bytes = normals.tobytes()
    uv_bytes = uvs.tobytes()
    idx_bytes = indices.tobytes()

    def pad4(b):
        return b + b"\x00" * ((4 - len(b) % 4) % 4)

    pos_off = 0
    nrm_off = len(pad4(pos_bytes))
    uv_off = nrm_off + len(pad4(nrm_bytes))
    idx_off = uv_off + len(pad4(uv_bytes))
    bin_blob = (pad4(pos_bytes) + pad4(nrm_bytes) +
                pad4(uv_bytes) + pad4(idx_bytes))

    pmin = positions.min(axis=0).tolist()
    pmax = positions.max(axis=0).tolist()

    gltf = {
        "asset": {"version": "2.0", "generator": "build_parts_direct.py (J-PARTS.S2)"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
            "indices": 3, "material": 0,
        }]}],
        "materials": [{
            "pbrMetallicRoughness": {
                "baseColorFactor": material["baseColorFactor"],
                "metallicFactor": material["metallicFactor"],
                "roughnessFactor": material["roughnessFactor"],
            },
            "name": material.get("name", "part_material"),
        }],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": pos_off, "byteLength": len(pos_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": nrm_off, "byteLength": len(nrm_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": uv_off, "byteLength": len(uv_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": idx_off, "byteLength": len(idx_bytes), "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": int(positions.shape[0]),
             "type": "VEC3", "min": pmin, "max": pmax},
            {"bufferView": 1, "componentType": 5126, "count": int(normals.shape[0]),
             "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": int(uvs.shape[0]),
             "type": "VEC2", "min": uvs.min(axis=0).tolist(),
             "max": uvs.max(axis=0).tolist()},
            {"bufferView": 3, "componentType": 5125, "count": int(indices.shape[0]),
             "type": "SCALAR"},
        ],
    }

    json_blob = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = json_blob + b" " * ((4 - len(json_blob) % 4) % 4)

    def chunk(data, ctype):
        return struct.pack("<II", len(data), ctype) + data

    json_chunk = chunk(json_blob, 0x4E4F534A)   # 'JSON'
    bin_chunk = chunk(bin_blob, 0x004E4942)      # 'BIN\0'
    total = 12 + len(json_chunk) + len(bin_chunk)
    header = struct.pack("<III", 0x46546C67, 2, total)  # 'glTF', version 2

    with open(path, "wb") as f:
        f.write(header + json_chunk + bin_chunk)
    return total


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Part registry — the S2 four (plan §7 S1/S2). Each entry: category, builder,
# material, and the runtime CONTRACT (mountPoints / scaleAxes / partClass).
# ---------------------------------------------------------------------------

PARTS = [
    dict(
        category="nosecones", id="ogive", material="painted_metal", uv_strategy="cylindrical",
        build=lambda: build_nose_ogive(),
        contract=dict(
            partClass="shape-parametric",
            mountPoints=[{"name": "base", "position": [0, 0, 0]},
                         {"name": "tip", "position": [0, 0.30, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=1.0,
            nativeAxial=0.30, nativeRadius=0.10),
    ),
    dict(
        category="nosecones", id="conical", material="painted_metal", uv_strategy="cylindrical",
        build=lambda: build_nose_conical(),
        contract=dict(
            partClass="shape-parametric",
            mountPoints=[{"name": "base", "position": [0, 0, 0]},
                         {"name": "tip", "position": [0, 0.30, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=1.0,
            nativeAxial=0.30, nativeRadius=0.10),
    ),
    dict(
        category="nosecones", id="seeker_dome", material="painted_metal", uv_strategy="cylindrical",
        build=lambda: build_nose_seeker_dome(),
        contract=dict(
            partClass="shape-parametric",
            mountPoints=[{"name": "base", "position": [0, 0, 0]},
                         {"name": "tip", "position": [0, 0.30, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=1.0,
            nativeAxial=0.30, nativeRadius=0.10),
    ),
    dict(
        category="nosecones", id="parabolic", material="painted_metal", uv_strategy="cylindrical",
        build=lambda: build_nose_parabolic(),
        contract=dict(
            partClass="shape-parametric",
            mountPoints=[{"name": "base", "position": [0, 0, 0]},
                         {"name": "tip", "position": [0, 0.30, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=1.0,
            nativeAxial=0.30, nativeRadius=0.10),
    ),
    dict(
        category="nosecones", id="haack", material="painted_metal", uv_strategy="cylindrical",
        build=lambda: build_nose_haack(),
        contract=dict(
            partClass="shape-parametric",
            mountPoints=[{"name": "base", "position": [0, 0, 0]},
                         {"name": "tip", "position": [0, 0.30, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=1.0,
            nativeAxial=0.30, nativeRadius=0.10),
    ),
    dict(
        category="bodies", id="body_plain", material="painted_metal", uv_strategy="cylindrical",
        build=lambda: build_body_plain(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "bottom", "position": [0, 0, 0]},
                         {"name": "top", "position": [0, 1.0, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=0.02,
            nativeAxial=1.0, nativeRadius=0.10),
    ),
    dict(
        category="fins", id="fin_delta", material="bare_aluminum", uv_strategy="box",
        build=lambda: build_fin_delta(),
        contract=dict(
            partClass="shape-parametric",
            mountPoints=[{"name": "root", "position": [0, 0, 0]}],
            scaleAxes={"y": "chord", "xz": "span"}, detailScale=0.012,
            nativeAxial=0.25, nativeRadius=0.15),
    ),
    dict(
        category="greebles", id="fin_conduit", material="nozzle_steel", uv_strategy="cylindrical",
        build=lambda: build_fin_conduit(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "root", "position": [0, 0, 0]}],
            scaleAxes={"y": "chord", "xz": "fixed"}, detailScale=0.006,
            nativeAxial=0.25, nativeRadius=0.006),
    ),
    dict(
        category="greebles", id="acs_band", material="nozzle_steel", uv_strategy="cylindrical",
        build=lambda: build_acs_band(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "ring", "position": [0, 0, 0]}],
            scaleAxes={"y": "fixed", "xz": "diameter"}, detailScale=0.025,
            nativeAxial=0.025, nativeRadius=0.10),
    ),
    dict(
        category="greebles", id="wing_spar", material="painted_metal", uv_strategy="box",
        build=lambda: build_wing_spar(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "root", "position": [0, 0, 0]}],
            scaleAxes={"y": "chord", "xz": "fixed"}, detailScale=0.02,
            nativeAxial=0.25, nativeRadius=0.01),
    ),
    dict(
        category="greebles", id="band_clamp", material="nozzle_steel", uv_strategy="cylindrical",
        build=lambda: build_band_clamp(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "ring", "position": [0, 0, 0]}],
            scaleAxes={"y": "fixed", "xz": "diameter"}, detailScale=0.025,
            nativeAxial=0.025, nativeRadius=0.10),
    ),
    dict(
        category="greebles", id="intake_scoop", material="nozzle_steel", uv_strategy="box",
        build=lambda: build_intake_scoop(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "root", "position": [0, 0, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=0.03,
            nativeAxial=0.35, nativeRadius=0.07),
    ),
    dict(
        category="greebles", id="wing_root_fairing", material="painted_metal", uv_strategy="box",
        build=lambda: build_wing_root_fairing(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "root", "position": [0, 0, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=0.02,
            nativeAxial=0.30, nativeRadius=0.025),
    ),
    dict(
        category="greebles", id="ramjet_duct", material="nozzle_steel", uv_strategy="box",
        build=lambda: build_ramjet_duct(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "midbody", "position": [0, 0, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=0.035,
            nativeAxial=0.36, nativeRadius=0.10),
    ),
    dict(
        category="nozzles", id="nozzle_bell", material="nozzle_steel", uv_strategy="cylindrical",
        build=lambda: build_nozzle_bell(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "throat", "position": [0, 0, 0]},
                         {"name": "exit", "position": [0, 0.15, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=1.0,
            nativeAxial=0.15, nativeRadius=0.09),
    ),
    dict(
        category="nozzles", id="boattail_skirt", material="nozzle_steel", uv_strategy="cylindrical",
        build=lambda: build_boattail_skirt(),
        contract=dict(
            partClass="pure-scale",
            mountPoints=[{"name": "body", "position": [0, 0, 0]},
                         {"name": "exit", "position": [0, 0.12, 0]}],
            scaleAxes={"y": "length", "xz": "diameter"}, detailScale=0.03,
            nativeAxial=0.12, nativeRadius=0.10),
    ),
]
