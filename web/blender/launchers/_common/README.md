# `web/blender/launchers/_common/` — shared Blender helpers (J-LPL Phase 1)

Authoring root for the 10-archetype Level-2 launcher kitbash parts library
(see [PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md][plan]).

This folder is the launcher-side counterpart of the closed rocket
parts pipeline at `web/blender/parts/_common/`. Each per-archetype
script under `web/blender/launchers/<archetype>.py` will import from
here so the Level-2 fidelity bar — visible bevels, etched panel lines,
bolt rings, procedural PBR material slots wired to the launcher
palettes (`tactical` / `gantry` / `aircraft`) — is consistent across
every archetype.

## Status

Phase 1 (this commit): **scaffold only.** The intent is to land the
loader + manifest + enhancement engine + contract test so the
load-or-fallback path is exercised even before any GLB ships. No
Blender scripts authored yet.

Phase 2 (next): per-archetype `bpy` scripts (×10) populate
`web/public/data/launchers/<category>/<id>/model.glb`. Authoring is
ultracode-heavy by design — every archetype gets its own agent with
worktree isolation so material drift does not cascade between scripts
(see plan §Capabilities & execution model).

Phase 4 (after archetypes): host GLBs (×7) under
`web/blender/launchers/_hosts/` for the environmental hosts (concrete
pad / truck chassis / wing stub / ship deck / silo apron / tower base
/ portable stand / tripod).

## Convention (matches `web/blender/parts/_common/`)

- 1 unit = 1 metre.
- +Y axis along the launcher's vertical / launch axis (rocket-side
  convention, identical to `buildLauncher.ts`).
- Per-part bevels ≥ 1 mm so they read at 1080p.
- Panel lines authored as edge-loop creases, not textures.
- Bolt rings as instanced cylinder hardware (counter-scaled via
  `LauncherPartContract.detailScale`).
- Materials assigned via NAMED material slots (palette key matches
  `LauncherSlotMeta.materialKey`); a flat glTF material is OK — the
  enhancer adopts the rocket / launcher palette at runtime unless the
  contract sets `keepMaterial: true`.
- Byte budget: 50 KB target / 200 KB cap per GLB (matches rocket
  plan ceilings; CI byte-budget gate in Phase 5).

## Byte-identical safety net (Rule #20)

Until Phase 2 lands, ZERO GLB files exist under
`web/public/data/launchers/`. The loader's `probeAssetExists` returns
false on the production server (jsdom in tests), the loader returns
`null`, and `applyLauncherParts.ts` keeps the procedural primitives
from `buildLauncher.ts` untouched — every rendered scene is identical
to the pre-J-LPL baseline. The contract test (`web/tests/unit/
launcherPartsLibrary_contract.spec.ts`) pins this.

[plan]: ../../../PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md
