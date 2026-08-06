import * as THREE from 'three'

/**
 * J-R7.21.16 — Material palette for the 10 launcher archetype meshes.
 *
 * Mirrors the `rocketMaterials.ts` archetype-factory pattern: every
 * material is a `MeshPhysicalMaterial` so the same PMREM environment +
 * the existing three-point + cyan rim lighting in `RocketComposer.vue`
 * (J-R7.21.16b) read sensibly across the launcher subsystem.
 *
 * Three thematic palettes cover the 10 archetypes:
 *
 *   1. **Gantry** (silo / tower / tel) — heavy industrial steel grey
 *      with weathered concrete. Reads as "infrastructure" at a
 *      blueprint distance.
 *   2. **Tactical** (rail / tube / soft_tube / canister_vls) — olive
 *      drab + gunmetal. Reads as "field-deployable launcher".
 *   3. **Aircraft** (aircraft_pylon / aircraft_rail / free_body) — pale
 *      flight-line grey + cyan accent. Reads as "carrier silhouette".
 *
 * The palette names match the `archetype` userData tag set by
 * `createPBR()`-style factories so an inspector can read the source
 * archetype off any picked mesh at runtime.
 *
 * @req SR-LAUNCH-3D-001
 */

// ---------------------------------------------------------------------------
// Per-archetype material families
// ---------------------------------------------------------------------------

/**
 * Gantry palette — silo, tower, TEL. Heavy industrial steel +
 * weathered concrete. Slot semantics:
 *
 *   structure: load-bearing frame (lattice, swing arms, erector beam)
 *   accent:    hold-down clamps + electrical / fluid umbilicals
 *   dark:      weathered concrete / blast-deflector / asphalt apron
 *   detail:    polished accent rings (visual punctuation)
 */
export interface LauncherGantryPalette {
  structure: THREE.MeshPhysicalMaterial
  accent: THREE.MeshPhysicalMaterial
  dark: THREE.MeshPhysicalMaterial
  detail: THREE.MeshPhysicalMaterial
}

export function gantryPalette(): LauncherGantryPalette {
  return {
    structure: new THREE.MeshPhysicalMaterial({
      color: 0x7c8590,
      metalness: 0.85,
      roughness: 0.55,
      clearcoat: 0.0,
    }),
    accent: new THREE.MeshPhysicalMaterial({
      color: 0xc97a3a,
      metalness: 0.6,
      roughness: 0.45,
      clearcoat: 0.2,
    }),
    dark: new THREE.MeshPhysicalMaterial({
      color: 0x404448,
      metalness: 0.05,
      roughness: 0.85,
    }),
    detail: new THREE.MeshPhysicalMaterial({
      color: 0xb6c0cc,
      metalness: 0.92,
      roughness: 0.32,
      clearcoat: 0.15,
    }),
  }
}

/**
 * Tactical palette — rail, tube, soft_tube, canister_vls. Olive drab
 * + gunmetal. Field-deployable launcher reading.
 */
export interface LauncherTacticalPalette {
  body: THREE.MeshPhysicalMaterial
  accent: THREE.MeshPhysicalMaterial
  dark: THREE.MeshPhysicalMaterial
  ground: THREE.MeshPhysicalMaterial
}

export function tacticalPalette(): LauncherTacticalPalette {
  return {
    body: new THREE.MeshPhysicalMaterial({
      color: 0x4a5240,
      metalness: 0.18,
      roughness: 0.82,
      clearcoat: 0.15,
      clearcoatRoughness: 0.7,
    }),
    accent: new THREE.MeshPhysicalMaterial({
      color: 0x6e7a5d,
      metalness: 0.3,
      roughness: 0.7,
    }),
    dark: new THREE.MeshPhysicalMaterial({
      color: 0x222628,
      metalness: 0.55,
      roughness: 0.62,
    }),
    ground: new THREE.MeshPhysicalMaterial({
      color: 0x5a5048,
      metalness: 0.04,
      roughness: 0.95,
    }),
  }
}

/**
 * Aircraft palette — aircraft_pylon, aircraft_rail, free_body. Pale
 * flight-line grey + anodized gunmetal; the accent remains available for the
 * abstract free-body datum but physical station hardware uses neutral metal.
 */
export interface LauncherAircraftPalette {
  fuselage: THREE.MeshPhysicalMaterial
  accent: THREE.MeshPhysicalMaterial
  dark: THREE.MeshPhysicalMaterial
  glass: THREE.MeshPhysicalMaterial
}

export function aircraftPalette(): LauncherAircraftPalette {
  return {
    fuselage: new THREE.MeshPhysicalMaterial({
      color: 0x7f8b96,
      metalness: 0.58,
      roughness: 0.48,
      clearcoat: 0.25,
      clearcoatRoughness: 0.3,
    }),
    accent: new THREE.MeshPhysicalMaterial({
      color: 0x4fb8d6,
      metalness: 0.6,
      roughness: 0.35,
      emissive: 0x4fb8d6,
      emissiveIntensity: 0.4,
    }),
    dark: new THREE.MeshPhysicalMaterial({
      color: 0x39414a,
      metalness: 0.78,
      roughness: 0.46,
    }),
    glass: new THREE.MeshPhysicalMaterial({
      color: 0x2a3038,
      metalness: 0.1,
      roughness: 0.15,
      transmission: 0.0,
      clearcoat: 1.0,
      clearcoatRoughness: 0.05,
    }),
  }
}

// ---------------------------------------------------------------------------
// Disposal helpers — Three.js leaks PBR materials silently if not freed.
// ---------------------------------------------------------------------------

export function disposeGantryPalette(p: LauncherGantryPalette): void {
  p.structure.dispose()
  p.accent.dispose()
  p.dark.dispose()
  p.detail.dispose()
}

export function disposeTacticalPalette(p: LauncherTacticalPalette): void {
  p.body.dispose()
  p.accent.dispose()
  p.dark.dispose()
  p.ground.dispose()
}

export function disposeAircraftPalette(p: LauncherAircraftPalette): void {
  p.fuselage.dispose()
  p.accent.dispose()
  p.dark.dispose()
  p.glass.dispose()
}
