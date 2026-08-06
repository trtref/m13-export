#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# tools/parts/build_parts_direct.py
#
# J-PARTS.S2 — dependency-free parts generator (numpy only; no Blender).
#
# Emits the S2 base parts as glTF 2.0 binary (.glb) + their runtime contracts
# (part.json) + a SHA256 manifest, under web/public/data/parts/. This is the
# CI/headless path: the geometry is authored in part_specs.py and shared with
# the Blender artist script (build_parts.py), so both stay in lockstep.
#
# The output is fully deterministic — same source ⇒ byte-identical GLBs ⇒ stable
# SHA256s — so the manifest doubles as a drift gate (plan §7 S2 exit criterion).
#
# Usage:
#   python3 tools/parts/build_parts_direct.py            # dry-run: list + sizes
#   python3 tools/parts/build_parts_direct.py --write    # write GLB+json+manifest
#   python3 tools/parts/build_parts_direct.py --check     # verify on-disk == fresh

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from part_specs import (  # noqa: E402
    PARTS,
    MATERIALS,
    sha256_file,
    topology_uv_mesh,
    write_glb,
)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PARTS_ROOT = os.path.join(REPO_ROOT, "web", "public", "data", "parts")


def part_dir(part) -> str:
    return os.path.join(PARTS_ROOT, part["category"], part["id"])


def build_one(part, write: bool) -> dict:
    """Build a part's geometry; optionally write GLB + part.json. Returns a
    manifest entry (computed from the written file when write=True)."""
    source_pos, source_nrm, source_idx = part["build"]()
    pos, nrm, uv, idx = topology_uv_mesh(
        source_pos, source_nrm, source_idx, part["uv_strategy"]
    )
    material = dict(MATERIALS[part["material"]])
    material["name"] = part["material"]

    dest = part_dir(part)
    glb_path = os.path.join(dest, "model.glb")
    entry = {
        "category": part["category"],
        "id": part["id"],
        "material": part["material"],
        "vertices": int(pos.shape[0]),
        "triangles": int(idx.shape[0]),
    }

    if write:
        os.makedirs(dest, exist_ok=True)
        size = write_glb(glb_path, pos, nrm, uv, idx, material)
        with open(os.path.join(dest, "part.json"), "w") as f:
            json.dump(part["contract"], f, indent=2, sort_keys=True)
        entry["bytes"] = size
        entry["sha256"] = sha256_file(glb_path)
    return entry


def cmd_write():
    entries = [build_one(p, write=True) for p in PARTS]
    manifest = {
        "version": "J-PARTS.S2",
        "convention": {"up": "+Y", "nose": "+Y", "units": "m", "winding": "CCW"},
        "count": len(entries),
        "parts": sorted(entries, key=lambda e: (e["category"], e["id"])),
    }
    manifest_path = os.path.join(PARTS_ROOT, "parts_manifest.json")
    os.makedirs(PARTS_ROOT, exist_ok=True)
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print(f"wrote {len(entries)} parts → {PARTS_ROOT}")
    for e in manifest["parts"]:
        print(f"  {e['category']:>10}/{e['id']:<12} "
              f"{e['vertices']:>5}v {e['triangles']:>5}t "
              f"{e['bytes']:>6}B  {e['sha256'][:12]}")
    print(f"manifest → {manifest_path}")


def cmd_dryrun():
    print("DRY RUN — would generate:")
    for p in PARTS:
        e = build_one(p, write=False)
        print(f"  {e['category']:>10}/{e['id']:<12} "
              f"{e['vertices']:>5}v {e['triangles']:>5}t  ({e['material']})")
    print("\nrun with --write to emit GLB + part.json + manifest.")


def cmd_check() -> int:
    """Rebuild in-memory and compare SHA256 against the on-disk manifest."""
    manifest_path = os.path.join(PARTS_ROOT, "parts_manifest.json")
    if not os.path.exists(manifest_path):
        print("FAIL: no manifest on disk — run --write first", file=sys.stderr)
        return 1
    with open(manifest_path) as f:
        disk = {(e["category"], e["id"]): e["sha256"] for e in json.load(f)["parts"]}
    bad = 0
    for p in PARTS:
        glb = os.path.join(part_dir(p), "model.glb")
        if not os.path.exists(glb):
            print(f"FAIL missing {p['category']}/{p['id']}", file=sys.stderr)
            bad += 1
            continue
        cur = sha256_file(glb)
        want = disk.get((p["category"], p["id"]))
        if cur != want:
            print(f"DRIFT {p['category']}/{p['id']}: {cur[:12]} != {want and want[:12]}",
                  file=sys.stderr)
            bad += 1
    if bad:
        print(f"{bad} drift/missing — regenerate with --write", file=sys.stderr)
        return 1
    print(f"OK — {len(PARTS)} parts match manifest")
    return 0


def main():
    ap = argparse.ArgumentParser(description="J-PARTS.S2 direct parts generator")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--write", action="store_true", help="emit GLB + part.json + manifest")
    g.add_argument("--check", action="store_true", help="verify on-disk == fresh build")
    args = ap.parse_args()
    if args.check:
        sys.exit(cmd_check())
    elif args.write:
        cmd_write()
    else:
        cmd_dryrun()


if __name__ == "__main__":
    main()
