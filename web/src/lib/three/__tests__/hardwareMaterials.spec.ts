/**
 * Vitest unit tests for the hardware PBR material library (R-PBR.A.6).
 *
 * Three.js material constructors don't need a WebGL context, so we
 * verify every archetype's PBR parameter envelope + the kind→archetype
 * mapping + the status-emissive routing in plain Node.
 */
import { describe, expect, it } from "vitest";
import * as THREE from "three";

import {
  archetypeForKind,
  archetypeOf,
  createComponentMaterial,
  createHardwarePBR,
  listHardwareArchetypes,
  type HardwareArchetype,
} from "../materials/hardwareMaterials";

describe("hardwareMaterials — createHardwarePBR", () => {
  const ARCHETYPES: HardwareArchetype[] = [
    "pcb_green",
    "metal_anodized",
    "plastic_matte",
    "metal_polished",
    "led_indicator",
  ];

  it.each(ARCHETYPES)(
    "archetype %s yields a fresh MeshPhysicalMaterial",
    (a) => {
      const m = createHardwarePBR(a);
      expect(m).toBeInstanceOf(THREE.MeshPhysicalMaterial);
      expect(archetypeOf(m)).toBe(a);
      // Two calls return distinct instances (no singleton sharing).
      expect(createHardwarePBR(a)).not.toBe(m);
    },
  );

  it("respects a color override", () => {
    const m = createHardwarePBR("pcb_green", { color: 0xff0000 });
    expect(m.color.getHex()).toBe(0xff0000);
  });

  it("respects emissive overrides", () => {
    const m = createHardwarePBR("led_indicator", {
      emissive: 0x10b981,
      emissiveIntensity: 1.5,
    });
    expect(m.emissive.getHex()).toBe(0x10b981);
    expect(m.emissiveIntensity).toBeCloseTo(1.5);
  });

  it("skips the archetype tag when tag=false", () => {
    const m = createHardwarePBR("plastic_matte", { tag: false });
    expect(archetypeOf(m)).toBeNull();
  });

  it("throws on an unknown archetype", () => {
    // Cast lets us exercise the runtime guard without TS friction.
    expect(() => createHardwarePBR("bogus" as HardwareArchetype)).toThrow(
      /unknown hardware archetype/,
    );
  });

  it("pcb_green has plausibly dielectric + glossy params", () => {
    const m = createHardwarePBR("pcb_green");
    expect(m.metalness).toBeLessThan(0.1);
    expect(m.roughness).toBeLessThan(0.6);
    expect(m.clearcoat).toBeGreaterThan(0.2);
  });

  it("metal_polished has plausibly metallic params", () => {
    const m = createHardwarePBR("metal_polished");
    expect(m.metalness).toBeGreaterThanOrEqual(0.9);
    expect(m.roughness).toBeLessThan(0.35);
  });

  it("plastic_matte has plausibly rough dielectric params", () => {
    const m = createHardwarePBR("plastic_matte");
    expect(m.metalness).toBeLessThan(0.1);
    expect(m.roughness).toBeGreaterThan(0.7);
  });
});

describe("hardwareMaterials — archetypeForKind", () => {
  it("maps fc + storage to PCB green", () => {
    expect(archetypeForKind("fc")).toBe("pcb_green");
    expect(archetypeForKind("storage")).toBe("pcb_green");
  });

  it("maps servo + pyro to anodized metal", () => {
    expect(archetypeForKind("servo")).toBe("metal_anodized");
    expect(archetypeForKind("pyro")).toBe("metal_anodized");
  });

  it("maps imu / gps / baro / mag / pitot to matte plastic", () => {
    for (const k of ["imu", "gps", "baro", "mag", "pitot"]) {
      expect(archetypeForKind(k)).toBe("plastic_matte");
    }
  });

  it("maps power + battery + bus to polished metal", () => {
    expect(archetypeForKind("power")).toBe("metal_polished");
    expect(archetypeForKind("battery")).toBe("metal_polished");
    expect(archetypeForKind("bus")).toBe("metal_polished");
  });

  it("falls back to plastic_matte for unknown kinds", () => {
    expect(archetypeForKind("martian_widget")).toBe("plastic_matte");
    expect(archetypeForKind("")).toBe("plastic_matte");
    expect(archetypeForKind("unknown")).toBe("plastic_matte");
  });
});

describe("hardwareMaterials — createComponentMaterial", () => {
  it("routes status color through emissive (not base)", () => {
    const m = createComponentMaterial({
      kind: "fc",
      statusColor: 0x10b981, // emerald (PASS)
    });
    expect(archetypeOf(m)).toBe("pcb_green");
    expect(m.emissive.getHex()).toBe(0x10b981);
    // The PBR base color must remain the archetype's natural green —
    // the whole point is to keep the archetype reading under HDR.
    expect(m.color.getHex()).toBe(0x0d4f3a);
  });

  it("honours a custom emissive intensity", () => {
    const m = createComponentMaterial({
      kind: "servo",
      statusColor: 0xfbbf24,
      statusEmissiveIntensity: 1.2,
    });
    expect(m.emissive.getHex()).toBe(0xfbbf24);
    expect(m.emissiveIntensity).toBeCloseTo(1.2);
  });

  it("uses the default emissive intensity (0.45) when not specified", () => {
    const m = createComponentMaterial({
      kind: "imu",
      statusColor: 0xef4444,
    });
    expect(m.emissiveIntensity).toBeCloseTo(0.45);
  });

  it("leaves emissive untouched when no status color provided", () => {
    const m = createComponentMaterial({ kind: "gps" });
    expect(archetypeOf(m)).toBe("plastic_matte");
    // Three.js initialises emissive to black — verify we didn't override.
    expect(m.emissive.getHex()).toBe(0x000000);
  });

  it("falls back to plastic_matte for unknown kinds", () => {
    const m = createComponentMaterial({
      kind: "martian_widget",
      statusColor: 0x475569,
    });
    expect(archetypeOf(m)).toBe("plastic_matte");
  });
});

describe("hardwareMaterials — listHardwareArchetypes", () => {
  it("returns every archetype exactly once", () => {
    const list = listHardwareArchetypes();
    expect(list).toHaveLength(5);
    expect(new Set(list).size).toBe(5);
  });

  it("every listed archetype builds a real material", () => {
    for (const a of listHardwareArchetypes()) {
      const m = createHardwarePBR(a);
      expect(m).toBeInstanceOf(THREE.MeshPhysicalMaterial);
      m.dispose();
    }
  });
});

describe("hardwareMaterials — archetypeOf", () => {
  it("returns null for unmarked materials", () => {
    const plain = new THREE.MeshPhysicalMaterial({ color: 0x123456 });
    expect(archetypeOf(plain)).toBeNull();
  });

  it("reads the tag set by createHardwarePBR", () => {
    const m = createHardwarePBR("led_indicator");
    expect(archetypeOf(m)).toBe("led_indicator");
  });
});
