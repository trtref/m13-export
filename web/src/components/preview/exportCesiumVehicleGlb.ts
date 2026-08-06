import * as THREE from "three";
import { GLTFExporter } from "three/examples/jsm/exporters/GLTFExporter.js";

import type { BuiltRocket } from "@/composers/buildRocket";
import {
  clonePreviewCinematicRocketForCesiumGltf,
  measurePreviewCinematicRocketReferenceGeometry,
} from "./usePreviewCinematicVehicleScene";

interface PixelTextureImage {
  data: ArrayLike<number>;
  width: number;
  height: number;
}

type CanvasFactory = (image: PixelTextureImage) => HTMLCanvasElement;

const UV_TEXTURE_SLOTS = new Set([
  "map",
  "normalMap",
  "bumpMap",
  "displacementMap",
  "roughnessMap",
  "metalnessMap",
  "aoMap",
  "lightMap",
  "emissiveMap",
  "alphaMap",
  "clearcoatMap",
  "clearcoatNormalMap",
  "clearcoatRoughnessMap",
  "sheenColorMap",
  "sheenRoughnessMap",
  "specularColorMap",
  "specularIntensityMap",
  "transmissionMap",
  "thicknessMap",
  "anisotropyMap",
]);

function isPixelTextureImage(image: unknown): image is PixelTextureImage {
  if (!image || typeof image !== "object") return false;
  const candidate = image as Partial<PixelTextureImage>;
  return (
    candidate.data != null &&
    Number.isInteger(candidate.width) &&
    Number.isInteger(candidate.height) &&
    (candidate.width ?? 0) > 0 &&
    (candidate.height ?? 0) > 0
  );
}

function browserCanvasFactory(image: PixelTextureImage): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = image.width;
  canvas.height = image.height;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Cesium vehicle texture canvas is unavailable");
  const rgba =
    image.data instanceof Uint8ClampedArray
      ? image.data
      : new Uint8ClampedArray(Array.from(image.data));
  context.putImageData(new ImageData(rgba, image.width, image.height), 0, 0);
  return canvas;
}

/** Convert GLTFExporter-incompatible DataTexture pixels without losing maps. */
export function exportableCesiumVehicleTexture(
  texture: THREE.Texture,
  createCanvas: CanvasFactory = browserCanvasFactory,
): THREE.Texture {
  if (!isPixelTextureImage(texture.image)) return texture;
  const canvas = createCanvas(texture.image);
  const exported = new THREE.CanvasTexture(canvas);
  exported.name = texture.name;
  exported.mapping = texture.mapping;
  exported.channel = texture.channel;
  exported.wrapS = texture.wrapS;
  exported.wrapT = texture.wrapT;
  exported.magFilter = texture.magFilter;
  exported.minFilter = texture.minFilter;
  exported.anisotropy = texture.anisotropy;
  exported.offset.copy(texture.offset);
  exported.repeat.copy(texture.repeat);
  exported.center.copy(texture.center);
  exported.rotation = texture.rotation;
  exported.matrixAutoUpdate = texture.matrixAutoUpdate;
  exported.matrix.copy(texture.matrix);
  exported.generateMipmaps = texture.generateMipmaps;
  exported.premultiplyAlpha = texture.premultiplyAlpha;
  exported.flipY = texture.flipY;
  exported.unpackAlignment = texture.unpackAlignment;
  exported.colorSpace = texture.colorSpace;
  exported.needsUpdate = true;
  return exported;
}

export function hasValidCesiumVehicleUv(
  geometry: THREE.BufferGeometry,
): boolean {
  const uv = geometry.getAttribute("uv");
  const position = geometry.getAttribute("position");
  if (
    !uv ||
    !position ||
    uv.itemSize < 2 ||
    uv.count <= 0 ||
    uv.count !== position.count
  ) {
    return false;
  }
  let minU = Number.POSITIVE_INFINITY;
  let maxU = Number.NEGATIVE_INFINITY;
  let minV = Number.POSITIVE_INFINITY;
  let maxV = Number.NEGATIVE_INFINITY;
  for (let index = 0; index < uv.count; index += 1) {
    const u = uv.getX(index);
    const v = uv.getY(index);
    if (!Number.isFinite(u) || !Number.isFinite(v)) {
      return false;
    }
    minU = Math.min(minU, u);
    maxU = Math.max(maxU, u);
    minV = Math.min(minV, v);
    maxV = Math.max(maxV, v);
  }
  return maxU - minU > 1e-8 && maxV - minV > 1e-8;
}

/** Per-mesh clone: a shared material may keep maps only on UV-capable meshes. */
export function cloneCesiumVehicleExportMaterial(
  source: THREE.Material,
  geometry: THREE.BufferGeometry,
): { material: THREE.Material; ownedTextures: THREE.Texture[] } {
  const material = source.clone();
  const ownedTextures: THREE.Texture[] = [];
  const hasUv = hasValidCesiumVehicleUv(geometry);
  for (const [key, value] of Object.entries(material)) {
    if (!(value instanceof THREE.Texture)) continue;
    if (!hasUv && UV_TEXTURE_SLOTS.has(key)) {
      (material as unknown as Record<string, unknown>)[key] = null;
      continue;
    }
    const exported = exportableCesiumVehicleTexture(value);
    if (exported !== value) {
      (material as unknown as Record<string, unknown>)[key] = exported;
      ownedTextures.push(exported);
    }
  }
  material.needsUpdate = true;
  return { material, ownedTextures };
}

/**
 * Stage-1-specific GLB export that preserves procedural albedo/roughness/normal
 * maps. The shared Cinema helper intentionally strips these maps; changing it
 * would alter Stage 4, so the authoring rail owns this narrow export path.
 */
export async function exportCesiumVehicleGlb(
  built: Pick<BuiltRocket, "group">,
): Promise<ArrayBuffer> {
  const reference = measurePreviewCinematicRocketReferenceGeometry(built);
  const exportRoot = clonePreviewCinematicRocketForCesiumGltf(built, reference);
  const ownedMaterials: THREE.Material[] = [];
  const ownedTextures: THREE.Texture[] = [];

  exportRoot.traverse((object) => {
    const mesh = object as THREE.Mesh;
    if (!mesh.isMesh) return;
    const sourceMaterials = Array.isArray(mesh.material)
      ? mesh.material
      : [mesh.material];
    const exportMaterials = sourceMaterials.map((source) => {
      const cloned = cloneCesiumVehicleExportMaterial(source, mesh.geometry);
      const material = cloned.material;
      ownedMaterials.push(material);
      ownedTextures.push(...cloned.ownedTextures);
      return material;
    });
    mesh.material = Array.isArray(mesh.material)
      ? exportMaterials
      : exportMaterials[0];
  });
  exportRoot.updateMatrixWorld(true);

  try {
    const payload = await new GLTFExporter().parseAsync(exportRoot, {
      binary: true,
      onlyVisible: false,
    });
    if (!(payload instanceof ArrayBuffer)) {
      throw new Error("Cesium vehicle GLB export returned non-binary data");
    }
    return payload;
  } finally {
    for (const material of ownedMaterials) material.dispose();
    for (const texture of ownedTextures) texture.dispose();
  }
}

export async function exportCesiumVehicleGlbUrl(
  built: Pick<BuiltRocket, "group">,
): Promise<string> {
  const payload = await exportCesiumVehicleGlb(built);
  return URL.createObjectURL(
    new Blob([payload], { type: "model/gltf-binary" }),
  );
}
