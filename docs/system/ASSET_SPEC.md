# Parametric Parts Asset Spec

Authority: `PARAMETRIC_PARTS_LIBRARY_PLAN.md`, Rule #85 visual-physics coupling.

This document defines the contract for reusable 3D rocket parts under
`web/public/data/parts/`. These assets may improve visual fidelity, but they
must not change the physics-owned silhouette described by `RocketSpec`.

## Coordinate Contract

- Units are metres.
- Up axis is `+Y`.
- Nose/tip direction is `+Y`.
- Body centerline is the local Y axis.
- Radial scale applies equally to X and Z.
- The nominal mount/base of a part is at local `y = 0` unless its `part.json`
  import transform says otherwise.
- Native authored size must be represented by `nativeAxial` and `nativeRadius`
  when proud detail such as bolts, rings, or fairings extends beyond the
  aerodynamic envelope.

## Part Classes

`pure-scale`

Use this when a part remains truthful under two-axis scaling:

- body tubes
- clamps and bands
- nozzles
- boattail skirts
- intake ducts
- wing-root fairings
- other non-aerodynamic greebles

These parts may be swapped into the scene because scaling by `axialLength` and
`radius` preserves the spec-owned envelope.

`shape-parametric`

Use this when the outline carries aerodynamic meaning:

- nose profiles
- fins
- canards
- wings
- lifting bodies

These parts may only replace a procedural shape when the baked family matches
the spec family exactly. Otherwise they must be used as detail overlays or left
as procedural geometry. The runtime gate is in `applyParts.ts`.

## Runtime Slot Contract

`buildRocket.ts` tags replaceable or overlayable objects with `SlotMeta`:

- `slot`: logical slot such as `nose`, `body`, `nozzle`, `tailFins`.
- `mode`: `swap` for silhouette-safe replacement, `overlay` for detail-only.
- `category` and `partId`: must resolve to a manifest entry.
- `axialBase`: group-space Y mount position.
- `axialLength`: target length in metres; must be positive.
- `radius`: target radial scale driver in metres; must be finite.
- `shapeFamily`: required for shape-parametric swaps.
- `materialKey`: selects the rocket material so loaded GLBs inherit the same
  finish as the procedural fallback.

When a body or nose is swapped, procedural detail tagged with
`tagOccludedByPartSlot` is hidden to avoid the double-skin failure mode where a
GLB part appears underneath old seam rings or tip geometry.

## Asset Files

Each part directory contains:

- `model.glb`
- `part.json`

The root manifest is:

- `web/public/data/parts/parts_manifest.json`

The manifest records the category, id, material label, geometry counts, byte
size, and SHA-256 of each GLB. A changed GLB must be regenerated through the
parts tool so the manifest stays in sync.

## Generation

The headless direct generator is the CI-safe baseline:

```bash
python3 tools/parts/build_parts_direct.py --write
python3 tools/parts/build_parts_direct.py --check
```

The Blender generator described in the plan can supersede these GLBs later, but
the output must keep the same contract and manifest integrity rules.

## Validation

The S10 catalog smoke test exercises every catalog rocket:

```bash
cd web
npm run test -- --run src/composers/__tests__/buildRocket_catalog_rule85.spec.ts
```

That test asserts:

- metadata length/radius matches the parsed `RocketSpec`.
- multi-stage rockets emit the expected `stage:` and `interstage:` nodes.
- every emitted `SlotMeta` has finite geometry.
- every `category/partId` is present in the manifest.
- mesh and triangle counts remain under broad sanity budgets.

Focused runtime swap behavior is covered by:

```bash
cd web
npm run test -- --run src/composers/__tests__/applyParts.spec.ts
```

This includes UV restoration for mapped body/nose GLBs, upside-down nose
correction, and hiding/restoring occluded procedural detail.

The remaining S10 hardening checks are:

```bash
cd web
npm run test -- --run \
  src/components/__tests__/rocket_composer_parts_contract.spec.ts \
  src/composers/__tests__/buildRocket_determinism.spec.ts
```

These assert that `RocketComposer` deep-watches `spec`, whole-rocket GLBs stay
out of live editable views, and every catalog rocket builds deterministically
from the same `RocketSpec`.

## Static Full-Rocket GLBs

Full-rocket catalog GLBs may be used as library thumbnails or archival
references only. They must not become the editable live vehicle path, because a
fixed whole-rocket mesh cannot reflect live edits to length, diameter, fins,
stages, or nose family.
