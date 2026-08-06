# Level-2 Launcher Parts Visual Checklist

Referenced from [PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md](../../PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md)
§Phase 2 Acceptance. Every per-archetype Blender script (×10) is reviewed
against the binary checklist below before its row in the per-archetype
table is flipped from `PENDING` to `RENDERED` to `VERIFIED`.

## What "Level-2" means

The launcher parts library targets **Level-2 hard-surface kitbash**
fidelity — the same bar the closed rocket parts library
([PARAMETRIC_PARTS_LIBRARY_PLAN.md](../../PLANS/COMPLETED_PLANS/PARAMETRIC_PARTS_LIBRARY_PLAN.md))
hit for nosecones / tanks / fins. To put it on a spectrum:

- **Level-1 — procedural primitives.** What `buildLauncher.ts` currently
  ships: boxes, cylinders, hex bolts placed by code. Reads as an
  infographic, not a vehicle. Fast to author, low fidelity, no
  silhouette character.
- **Level-2 — hard-surface kitbash (THIS BAR).** Author each part in
  Blender with edge-loop panel lines, ≥1 mm bevels that survive at
  1080p, instanced bolt-ring hardware, and named PBR material slots
  wired to one of three palettes (tactical / gantry / aircraft) the
  runtime enhancer adopts. Targets ≤200 KB per GLB. Reads as a real
  launcher in cinema replays without an artist pass.
- **Level-3 — photoreal artist asset.** Out of scope for J-LPL. Would
  require dedicated normal/roughness maps, weathering, decals, and an
  artist budget the plan does not promise.

The Level-2 ceiling is explicit in the plan's Closure §6 (Rule #38
honesty): we are NOT promising Level-3.

## Binary checklist (per part)

Every authored part must pass ALL seven before its archetype row can
move to `VERIFIED`. Each is a yes / no question — no in-between:

- [ ] **Visible bevels at 1080p.** Every silhouette edge has a ≥1 mm
  bevel modifier (or baked equivalent); the reviewer can resolve the
  highlight roll at 1080p without zooming. Enforced in code by
  `_blender_helpers.bevel_all_edges(width_m=0.001)`.
- [ ] **Panel lines etched, NOT textured.** Surface seams are edge-loop
  creases (added via `make_panel_lines`) so they survive arbitrary
  runtime scaling. Zero diffuse / normal-map panel paint.
- [ ] **Bolt rings as instanced hardware.** Fastener rings are real
  geometry placed by `add_bolt_ring(...)`, parented to the part, and
  counter-scaled via `LauncherPartContract.detailScale` so bolts stay
  bolt-sized when the part scales.
- [ ] **PBR material slots wired.** Every mesh has at least one NAMED
  material slot whose key matches `LauncherSlotMeta.materialKey`
  (`primary` / `secondary` / `hardware` / `accent` / `host`), so the
  runtime enhancer can adopt the archetype's palette unless the
  contract sets `keepMaterial: true`.
- [ ] **Byte budget ≤200 KB per GLB.** Target 50 KB, cap 200 KB
  (matches rocket plan ceilings). Enforced in code by `export_glb`'s
  post-export size assertion and the CI byte-budget gate (Plan §CI 3).
- [ ] **No triangles outside the silhouette envelope.** No stray
  geometry / hidden interior / orphan verts outside the part's authored
  bounding silhouette. Manifold mesh, normals consistent outward.
- [ ] **Mount points authored.** At least one named mount point in
  `part.json` (`mountPoints[].name`) the assembler can snap to; the
  name matches a chassis anchor on the archetype kit-base
  (e.g. `pad_origin`, `rail_tail`, `bore_mouth`, `swing_pivot`).

## Per-archetype review status

Ten rows for the ten `LauncherArchetype` SSOT enumeration values
(`web/src/types/rocket.ts:230`). `expected_parts` is the
≥5-named-parts-per-archetype floor from the plan's Phase 2 Acceptance;
`free_body` is the only exception (it renders as the rocket alone with
no platform geometry).

| archetype          | expected_parts | host_part_id     | primary_structure_part_id  | review_status |
|--------------------|----------------|------------------|----------------------------|---------------|
| free_body          | N/A — no parts; procedural primitives only | N/A | N/A | N/A |
| rail               | ≥5             | tripod_mount     | rail_beam_i_section        | PENDING       |
| tube               | ≥5             | portable_stand   | launch_tube_smooth         | PENDING       |
| soft_tube          | ≥5             | portable_stand   | soft_tube_disposable       | PENDING       |
| canister_vls       | ≥5             | ship_deck        | vls_canister_square        | PENDING       |
| silo               | ≥5             | silo_pad         | silo_bore_concrete         | PENDING       |
| tel                | ≥5             | truck_chassis    | tel_erector_arm            | PENDING       |
| tower              | ≥5             | tower_base       | gantry_tower_truss         | PENDING       |
| aircraft_pylon     | ≥5             | wing_stub        | pylon_body_aero            | PENDING       |
| aircraft_rail      | ≥5             | wing_stub        | aircraft_rail_lau          | PENDING       |

`review_status` transitions: `PENDING` → `RENDERED` (Blender script
authored + helper functions exercised, but GLB not yet produced)
→ `VERIFIED` (rendered GLB + `part.json` shipped under
`web/public/data/launchers/<category>/<id>/` AND independent reviewer
signed off on all seven binary checks above).

## Reviewer footer

The Phase 2 split is asymmetric on purpose — see
[[blender-glb-pipeline-state]]: the `.py` archetype scripts can be
**authored** in any session that has the Python tooling, even without a
working Blender CLI, because they are static Python that imports
`bpy` lazily (see `_blender_helpers._bpy()`). What they **cannot
produce** in a no-Blender session is the rendered GLB binaries
themselves nor the per-archetype `parts_manifest.json` entries that
reference them — those steps require a session with Blender available
to actually execute the script, write the GLB, and capture the
contract metadata. Reviewers verifying a `RENDERED` row that should be
`VERIFIED` must confirm that GLBs exist on disk under
`web/public/data/launchers/<category>/<id>/model.glb` (not just the
authoring script), and that
`web/src/composers/launcherPartsManifest.ts` references them. A
row sitting at `RENDERED` indefinitely is a session-debt signal that a
Blender-capable run is still owed.
