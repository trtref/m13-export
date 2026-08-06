/**
 * R-PBR.A.6 — PBR material library for hardware twin scenes.
 *
 * Sister module to `rocketMaterials.ts` (R-PBR.A.1). Where rockets share
 * a small palette of aerospace finishes (aluminum, carbon, paint, …),
 * the hardware twin needs board-level + electromechanical archetypes:
 *
 *   Archetype       | metalness | roughness | clearcoat | use
 *   ------------------------------------------------------------------
 *   pcb_green       | 0.05      | 0.45      | 0.4       | FC + breakouts
 *   metal_anodized  | 0.85      | 0.55      | 0.0       | servo housings
 *   plastic_matte   | 0.02      | 0.90      | 0.05      | sensor cases
 *   metal_polished  | 0.95      | 0.25      | 0.0       | brackets, rails
 *   led_indicator   | 0.00      | 0.20      | 0.8       | status LEDs
 *
 * The archetype values are referenced against Substance Designer's
 * stock materials + a survey of real-board photos (Pixhawk 6X, Cube
 * Orange, custom FCs) so that under HDR studio environment lighting
 * the PCB reads as PCB and the servo reads as servo, not as "blob".
 *
 * Status mapping
 * --------------
 * In R5.0 the hardware twin uses the per-component `status` field
 * (`pending | running | pass | fail | unknown`) as the **dominant
 * visual cue**. Earlier revisions used the status as the *base* color
 * which fought the HDR environment reflections. From R-PBR.A.6 we set
 * the archetype's natural color and route the status through
 * `material.emissive` instead — that way the PASS/FAIL/RUN state is
 * still glanceable (and bloom-friendly) without erasing the PBR
 * reading of "this is a green PCB" or "this is an anodized servo".
 *
 * @see web/src/lib/three/materials/rocketMaterials.ts — sibling library
 * @see web/src/components/RocketScene.vue — reference wiring
 * @req SR-UX-052
 * @req SR-UX-055
 */
import * as THREE from "three";

// ---------------------------------------------------------------------------
// Archetypes
// ---------------------------------------------------------------------------

export type HardwareArchetype =
  | "pcb_green"
  | "metal_anodized"
  | "plastic_matte"
  | "metal_polished"
  | "led_indicator";

/** Optional per-call overrides — the caller can tweak any single property. */
export interface HardwareMaterialOptions {
  /** Override the archetype's natural base color. */
  color?: THREE.ColorRepresentation;
  /** Set the emissive color (used to surface bench status state). */
  emissive?: THREE.ColorRepresentation;
  /** Multiplier on emissive output (0..3). Defaults to 1.0. */
  emissiveIntensity?: number;
  /** When true (default), tag `material.userData.archetype` for inspection. */
  tag?: boolean;
}

// ---------------------------------------------------------------------------
// Core factory
// ---------------------------------------------------------------------------

/**
 * Build a fresh `MeshPhysicalMaterial` for the given hardware archetype.
 * Caller owns disposal.
 */
export function createHardwarePBR(
  archetype: HardwareArchetype,
  opts: HardwareMaterialOptions = {},
): THREE.MeshPhysicalMaterial {
  const factory = ARCHETYPE_FACTORY[archetype];
  if (!factory) {
    throw new Error(`unknown hardware archetype: ${archetype}`);
  }
  const mat = factory();
  if (opts.color !== undefined) mat.color.set(opts.color);
  if (opts.emissive !== undefined) mat.emissive.set(opts.emissive);
  if (opts.emissiveIntensity !== undefined) {
    mat.emissiveIntensity = opts.emissiveIntensity;
  }
  if (opts.tag !== false) {
    (mat.userData as Record<string, unknown>).archetype = archetype;
  }
  return mat;
}

// ---------------------------------------------------------------------------
// Per-archetype factories
// ---------------------------------------------------------------------------

const ARCHETYPE_FACTORY: Record<
  HardwareArchetype,
  () => THREE.MeshPhysicalMaterial
> = {
  /** FR-4 PCB with solder mask — slight clearcoat for the gloss finish. */
  pcb_green: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x0d4f3a,
      metalness: 0.05,
      roughness: 0.45,
      clearcoat: 0.4,
      clearcoatRoughness: 0.3,
    }),

  /** Anodized aluminum (servo bodies, motor mounts). */
  metal_anodized: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x2c3038,
      metalness: 0.85,
      roughness: 0.55,
      clearcoat: 0.0,
    }),

  /** Matte plastic enclosures (breakouts, sensor housings). */
  plastic_matte: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x1a1d23,
      metalness: 0.02,
      roughness: 0.9,
      clearcoat: 0.05,
      clearcoatRoughness: 0.6,
    }),

  /** Polished steel — brackets, rails, exposed bolt heads. */
  metal_polished: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0xb8bcc4,
      metalness: 0.95,
      roughness: 0.25,
      clearcoat: 0.0,
    }),

  /** LED dome — black plastic body, emissive driven externally. */
  led_indicator: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x0a0a0a,
      metalness: 0.0,
      roughness: 0.2,
      clearcoat: 0.8,
      clearcoatRoughness: 0.1,
    }),
};

// ---------------------------------------------------------------------------
// ComponentKind → archetype mapping
// ---------------------------------------------------------------------------

/**
 * Map a `TwinComponent.kind` (from `web/src/lib/twin/twin_state.ts`)
 * to the hardware archetype that best represents it visually.
 *
 * Unknown kinds resolve to `plastic_matte` so the scene never crashes
 * when the backend introduces a new component type.
 */
const KIND_TO_ARCHETYPE: Record<string, HardwareArchetype> = {
  fc: "pcb_green",
  storage: "pcb_green",
  servo: "metal_anodized",
  pyro: "metal_anodized",
  imu: "plastic_matte",
  gps: "plastic_matte",
  baro: "plastic_matte",
  mag: "plastic_matte",
  pitot: "plastic_matte",
  power: "metal_polished",
  battery: "metal_polished",
  bus: "metal_polished",
  unknown: "plastic_matte",
};

export function archetypeForKind(kind: string): HardwareArchetype {
  return KIND_TO_ARCHETYPE[kind] ?? "plastic_matte";
}

// ---------------------------------------------------------------------------
// High-level helper — build a status-aware component material
// ---------------------------------------------------------------------------

export interface ComponentMaterialArgs {
  /** Component kind from the twin payload (e.g. 'fc', 'servo'). */
  kind: string;
  /**
   * Status-derived color (typically from `statusColor()` in
   * `web/src/lib/twin/twin_state.ts`). When provided, it is routed
   * through the material's `emissive` channel so reflections still
   * read the PBR archetype underneath.
   */
  statusColor?: number;
  /**
   * Multiplier on emissive intensity. Higher values make the status
   * indicator bloom more aggressively in `ultra` / `high` quality.
   * Defaults to 0.45 (calm — visible but not garish).
   */
  statusEmissiveIntensity?: number;
}

/**
 * Build a hardware material whose archetype tracks the component kind
 * and whose emissive surface tracks the current bench status. The
 * caller still owns disposal (call `.dispose()` when the mesh is
 * removed from the scene).
 */
export function createComponentMaterial(
  args: ComponentMaterialArgs,
): THREE.MeshPhysicalMaterial {
  const archetype = archetypeForKind(args.kind);
  const opts: HardwareMaterialOptions = {};
  if (args.statusColor !== undefined) {
    opts.emissive = args.statusColor;
    opts.emissiveIntensity = args.statusEmissiveIntensity ?? 0.45;
  }
  return createHardwarePBR(archetype, opts);
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Read the archetype tag set by `createHardwarePBR({tag: true})`. */
export function archetypeOf(mat: THREE.Material): HardwareArchetype | null {
  const tag = (mat.userData as Record<string, unknown>)?.archetype;
  return typeof tag === "string" ? (tag as HardwareArchetype) : null;
}

/** Enumerate every archetype — used by tests + diagnostic UIs. */
export function listHardwareArchetypes(): HardwareArchetype[] {
  return Object.keys(ARCHETYPE_FACTORY) as HardwareArchetype[];
}
