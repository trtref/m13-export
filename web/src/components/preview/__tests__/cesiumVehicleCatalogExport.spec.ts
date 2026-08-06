// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { Blob as NodeBlob } from "node:buffer";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as THREE from "three";

import { parseRocketYaml } from "@/api/rockets";
import {
  buildRocket,
  disposeRocket,
  materialsForSpec,
} from "@/composers/buildRocket";
import { exportCesiumVehicleGlb } from "@/components/preview/exportCesiumVehicleGlb";

const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC_ROOT = resolve(HERE, "../../../../public");
const INDEX_PATH = resolve(PUBLIC_ROOT, "data/rocket_models/index.json");

interface CatalogIndex {
  rockets: { id: string; name?: string }[];
}

interface GltfAccessor {
  min?: number[];
  max?: number[];
}

interface GltfMaterial {
  pbrMetallicRoughness?: {
    baseColorTexture?: unknown;
    metallicFactor?: number;
    roughnessFactor?: number;
    metallicRoughnessTexture?: unknown;
  };
  normalTexture?: unknown;
  occlusionTexture?: unknown;
  emissiveTexture?: unknown;
}

interface GltfPrimitive {
  attributes: Record<string, number>;
  material?: number;
}

interface GltfDocument {
  accessors: GltfAccessor[];
  materials?: GltfMaterial[];
  meshes: { primitives: GltfPrimitive[] }[];
  textures?: unknown[];
}

interface MaterialSnapshot {
  material: THREE.MeshStandardMaterial;
  metalness: number;
  roughness: number;
  emissiveIntensity: number;
  map: THREE.Texture | null;
  normalMap: THREE.Texture | null;
  roughnessMap: THREE.Texture | null;
}

function catalogRockets(): { id: string; name?: string }[] {
  const raw = JSON.parse(readFileSync(INDEX_PATH, "utf-8")) as CatalogIndex;
  return raw.rockets;
}

function installCanvasExportShim(): void {
  class TestImageData {
    readonly data: Uint8ClampedArray;
    readonly width: number;
    readonly height: number;

    constructor(data: Uint8ClampedArray, width: number, height: number) {
      this.data = data;
      this.width = width;
      this.height = height;
    }
  }

  class TestFileReader {
    result: ArrayBuffer | string | null = null;
    onloadend: ((event: ProgressEvent<FileReader>) => void) | null = null;

    readAsArrayBuffer(blob: NodeBlob): void {
      void blob.arrayBuffer().then((result) => {
        const realmBuffer = new ArrayBuffer(result.byteLength);
        new Uint8Array(realmBuffer).set(new Uint8Array(result));
        this.result = realmBuffer;
        queueMicrotask(() =>
          this.onloadend?.(
            new ProgressEvent("loadend") as ProgressEvent<FileReader>,
          ),
        );
      });
    }

    readAsDataURL(blob: NodeBlob): void {
      void blob.arrayBuffer().then((result) => {
        const base64 = Buffer.from(result).toString("base64");
        this.result = `data:${blob.type};base64,${base64}`;
        queueMicrotask(() =>
          this.onloadend?.(
            new ProgressEvent("loadend") as ProgressEvent<FileReader>,
          ),
        );
      });
    }
  }

  vi.stubGlobal("ImageData", TestImageData);
  vi.stubGlobal("Blob", NodeBlob);
  vi.stubGlobal("FileReader", TestFileReader);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
    () =>
      ({
        drawImage: vi.fn(),
        fillRect: vi.fn(),
        fillStyle: "#000000",
        getImageData: vi.fn(
          (_x: number, _y: number, width: number, height: number) =>
            new TestImageData(
              new Uint8ClampedArray(width * height * 4),
              width,
              height,
            ),
        ),
        putImageData: vi.fn(),
        scale: vi.fn(),
        translate: vi.fn(),
      }) as unknown as CanvasRenderingContext2D,
  );
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
    (callback, type) => {
      callback(new Blob([new Uint8Array([137, 80, 78, 71])], { type }));
    },
  );
}

function parseGlb(payload: ArrayBuffer): GltfDocument {
  const view = new DataView(payload);
  expect(view.getUint32(0, true)).toBe(0x46546c67);
  expect(view.getUint32(4, true)).toBe(2);
  expect(view.getUint32(8, true)).toBe(payload.byteLength);
  const jsonLength = view.getUint32(12, true);
  expect(view.getUint32(16, true)).toBe(0x4e4f534a);
  const json = new TextDecoder().decode(
    new Uint8Array(payload, 20, jsonLength),
  );
  return JSON.parse(json.trim()) as GltfDocument;
}

function snapshotMaterials(group: THREE.Group): MaterialSnapshot[] {
  const unique = new Set<THREE.Material>();
  const snapshots: MaterialSnapshot[] = [];
  group.traverse((object) => {
    const mesh = object as THREE.Mesh;
    if (!mesh.isMesh) return;
    const materials = Array.isArray(mesh.material)
      ? mesh.material
      : [mesh.material];
    for (const source of materials) {
      if (!(source instanceof THREE.MeshStandardMaterial) || unique.has(source))
        continue;
      unique.add(source);
      snapshots.push({
        material: source,
        metalness: source.metalness,
        roughness: source.roughness,
        emissiveIntensity: source.emissiveIntensity,
        map: source.map,
        normalMap: source.normalMap,
        roughnessMap: source.roughnessMap,
      });
    }
  });
  return snapshots;
}

function expectSourceMaterialsUnchanged(snapshots: MaterialSnapshot[]): void {
  for (const snapshot of snapshots) {
    expect(snapshot.material.metalness).toBe(snapshot.metalness);
    expect(snapshot.material.roughness).toBe(snapshot.roughness);
    expect(snapshot.material.emissiveIntensity).toBe(
      snapshot.emissiveIntensity,
    );
    expect(snapshot.material.map).toBe(snapshot.map);
    expect(snapshot.material.normalMap).toBe(snapshot.normalMap);
    expect(snapshot.material.roughnessMap).toBe(snapshot.roughnessMap);
  }
}

function expectValidExport(document: GltfDocument): void {
  const materials = document.materials ?? [];
  let texturedPrimitiveCount = 0;
  for (const mesh of document.meshes) {
    for (const primitive of mesh.primitives) {
      const position = document.accessors[primitive.attributes.POSITION];
      expect(position?.min).toHaveLength(3);
      expect(position?.max).toHaveLength(3);
      expect(
        position!.min!.every(Number.isFinite) &&
          position!.max!.every(Number.isFinite),
      ).toBe(true);
      expect(
        position!.max!.some(
          (maximum, axis) => maximum - position!.min![axis] > 1e-8,
        ),
      ).toBe(true);

      if (primitive.material === undefined) continue;
      expect(primitive.material).toBeLessThan(materials.length);
      const material = materials[primitive.material];
      const pbr = material?.pbrMetallicRoughness;
      const textured = Boolean(
        pbr?.baseColorTexture ||
        pbr?.metallicRoughnessTexture ||
        material?.normalTexture ||
        material?.occlusionTexture ||
        material?.emissiveTexture,
      );
      if (!textured) continue;
      texturedPrimitiveCount += 1;
      const uv = document.accessors[primitive.attributes.TEXCOORD_0];
      expect(uv?.min).toHaveLength(2);
      expect(uv?.max).toHaveLength(2);
      expect(
        uv!.min!.every(Number.isFinite) && uv!.max!.every(Number.isFinite),
      ).toBe(true);
      expect(uv!.max![0] - uv!.min![0]).toBeGreaterThan(1e-8);
      expect(uv!.max![1] - uv!.min![1]).toBeGreaterThan(1e-8);
    }
  }
  expect(document.textures?.length ?? 0).toBeGreaterThan(0);
  expect(texturedPrimitiveCount).toBeGreaterThan(0);
}

function pbrPairs(document: GltfDocument): Set<string> {
  return new Set(
    (document.materials ?? []).map((material) => {
      const pbr = material.pbrMetallicRoughness;
      return `${pbr?.metallicFactor ?? 1}/${pbr?.roughnessFactor ?? 1}`;
    }),
  );
}

function within<T>(promise: Promise<T>, label: string): Promise<T> {
  return Promise.race([
    promise,
    new Promise<never>((_, reject) => {
      setTimeout(() => reject(new Error(`${label} timed out`)), 5_000);
    }),
  ]);
}

describe("Stage-1 Cesium catalog export", () => {
  const rockets = catalogRockets();

  beforeAll(() => {
    expect(rockets).toHaveLength(35);
    installCanvasExportShim();
    const originalWarn = console.warn.bind(console);
    vi.spyOn(console, "warn").mockImplementation((...args: unknown[]) => {
      const message = String(args[0] ?? "");
      if (
        message.includes("THREE.GLTFExporter: Merged metalnessMap") ||
        message.includes("THREE.GLTFExporter: Creating normalized normal")
      ) {
        return;
      }
      originalWarn(...args);
    });
  });

  afterAll(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  for (const rocket of rockets) {
    it(`${rocket.id}: preserves shared materials and exports valid textured GLB`, async () => {
      const yaml = readFileSync(
        resolve(
          PUBLIC_ROOT,
          `data/rocket_models/${rocket.id}/rocket_properties.yaml`,
        ),
        "utf-8",
      );
      const spec = parseRocketYaml(yaml, rocket.id, rocket.name);
      const materials = materialsForSpec(spec);
      const built = buildRocket(spec, materials);
      try {
        const sourceMaterials = snapshotMaterials(built.group);
        const payload = await within(
          exportCesiumVehicleGlb(built),
          `${rocket.id} GLB export`,
        );
        const document = parseGlb(payload);

        expect(payload.byteLength).toBeGreaterThan(0);
        expectValidExport(document);
        expectSourceMaterialsUnchanged(sourceMaterials);

        const pairs = pbrPairs(document);
        for (const material of sourceMaterials) {
          expect(pairs.has(`${material.metalness}/${material.roughness}`)).toBe(
            true,
          );
        }
        expect(pairs.has("0.22/0.68")).toBe(false);
      } finally {
        disposeRocket(built.group);
      }
    }, 30_000);
  }
});
