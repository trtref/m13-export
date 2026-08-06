import { describe, expect, it, vi } from "vitest";
import {
  BufferGeometry,
  Float32BufferAttribute,
  DataTexture,
  MeshStandardMaterial,
  RGBAFormat,
  RepeatWrapping,
  SRGBColorSpace,
  Texture,
} from "three";

import { exportableCesiumVehicleTexture } from "@/components/preview/exportCesiumVehicleGlb";
import { cloneCesiumVehicleExportMaterial } from "@/components/preview/exportCesiumVehicleGlb";
import { hasValidCesiumVehicleUv } from "@/components/preview/exportCesiumVehicleGlb";

describe("Stage-1 Cesium texture export", () => {
  it("converts DataTexture pixels to an exportable canvas without dropping the map", () => {
    const source = new DataTexture(
      new Uint8Array([74, 82, 64, 255]),
      1,
      1,
      RGBAFormat,
    );
    source.name = "olive-panel-albedo";
    source.wrapS = RepeatWrapping;
    source.wrapT = RepeatWrapping;
    source.repeat.set(3, 5);
    source.colorSpace = SRGBColorSpace;
    const canvas = { width: 1, height: 1 } as HTMLCanvasElement;
    const createCanvas = vi.fn(() => canvas);

    const exported = exportableCesiumVehicleTexture(source, createCanvas);

    expect(createCanvas).toHaveBeenCalledOnce();
    expect(exported).not.toBe(source);
    expect(exported.image).toBe(canvas);
    expect(exported.name).toBe("olive-panel-albedo");
    expect(exported.wrapS).toBe(RepeatWrapping);
    expect(exported.wrapT).toBe(RepeatWrapping);
    expect(exported.repeat.toArray()).toEqual([3, 5]);
    expect(exported.colorSpace).toBe(SRGBColorSpace);
  });

  it("leaves already-exportable image textures unchanged", () => {
    const source = new Texture({ width: 1, height: 1 } as HTMLImageElement);
    expect(exportableCesiumVehicleTexture(source)).toBe(source);
  });

  it("keeps maps on a UV mesh and strips them only from a no-UV mesh sharing the material", () => {
    const albedo = new Texture({ width: 1, height: 1 } as HTMLImageElement);
    const normal = new Texture({ width: 1, height: 1 } as HTMLImageElement);
    const shared = new MeshStandardMaterial({ color: "#4a5240" });
    shared.map = albedo;
    shared.normalMap = normal;

    const uvGeometry = new BufferGeometry();
    uvGeometry.setAttribute(
      "position",
      new Float32BufferAttribute([0, 0, 0, 1, 0, 0, 0, 1, 0], 3),
    );
    uvGeometry.setAttribute(
      "uv",
      new Float32BufferAttribute([0, 0, 1, 0, 0, 1], 2),
    );
    const noUvGeometry = new BufferGeometry();
    noUvGeometry.setAttribute(
      "position",
      new Float32BufferAttribute([0, 0, 0, 1, 0, 0, 0, 1, 0], 3),
    );

    const uvClone = cloneCesiumVehicleExportMaterial(shared, uvGeometry);
    const noUvClone = cloneCesiumVehicleExportMaterial(shared, noUvGeometry);
    const uvMaterial = uvClone.material as MeshStandardMaterial;
    const noUvMaterial = noUvClone.material as MeshStandardMaterial;

    expect(uvMaterial.map).toBe(albedo);
    expect(uvMaterial.normalMap).toBe(normal);
    expect(noUvMaterial.map).toBeNull();
    expect(noUvMaterial.normalMap).toBeNull();
    expect(noUvMaterial.color.getHexString()).toBe("4a5240");
    expect(shared.map).toBe(albedo);
    expect(shared.normalMap).toBe(normal);
  });

  it("preserves the shared library PBR response terms on every export clone", () => {
    const geometry = new BufferGeometry();
    geometry.setAttribute(
      "position",
      new Float32BufferAttribute([0, 0, 0, 1, 0, 0, 0, 1, 0], 3),
    );
    geometry.setAttribute(
      "uv",
      new Float32BufferAttribute([0, 0, 1, 0, 0, 1], 2),
    );
    const shared = new MeshStandardMaterial({
      color: "#c9a14a",
      emissive: "#4fb8d6",
      emissiveIntensity: 0.85,
      metalness: 0.85,
      roughness: 0.35,
    });

    const cloned = cloneCesiumVehicleExportMaterial(shared, geometry)
      .material as MeshStandardMaterial;

    expect(cloned).not.toBe(shared);
    expect(cloned.color.getHex()).toBe(shared.color.getHex());
    expect(cloned.emissive.getHex()).toBe(shared.emissive.getHex());
    expect(cloned.emissiveIntensity).toBe(shared.emissiveIntensity);
    expect(cloned.metalness).toBe(shared.metalness);
    expect(cloned.roughness).toBe(shared.roughness);
    expect(shared.metalness).toBe(0.85);
    expect(shared.roughness).toBe(0.35);
  });

  it("rejects incomplete, non-finite, and degenerate UV attributes", () => {
    const geometry = new BufferGeometry();
    geometry.setAttribute(
      "position",
      new Float32BufferAttribute([0, 0, 0, 1, 0, 0, 0, 1, 0], 3),
    );
    geometry.setAttribute("uv", new Float32BufferAttribute([0, 0, 1, 0], 2));
    expect(hasValidCesiumVehicleUv(geometry)).toBe(false);

    geometry.setAttribute(
      "uv",
      new Float32BufferAttribute([0, 0, 1, 0, Number.NaN, 1], 2),
    );
    expect(hasValidCesiumVehicleUv(geometry)).toBe(false);

    geometry.setAttribute(
      "uv",
      new Float32BufferAttribute([0, 0, 0, 0.5, 0, 1], 2),
    );
    expect(hasValidCesiumVehicleUv(geometry)).toBe(false);

    geometry.setAttribute(
      "uv",
      new Float32BufferAttribute([0, 0, 1, 0, 0, 1], 2),
    );
    expect(hasValidCesiumVehicleUv(geometry)).toBe(true);
  });
});
