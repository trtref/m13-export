import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const HERE = dirname(fileURLToPath(import.meta.url));
const PARTS_ROOT = resolve(HERE, "../../../../public/data/parts");
const MANIFEST_PATH = resolve(PARTS_ROOT, "parts_manifest.json");

interface PartEntry {
  category: string;
  id: string;
  vertices: number;
  triangles: number;
}

interface GltfAccessor {
  bufferView: number;
  byteOffset?: number;
  componentType: number;
  count: number;
  type: string;
}

interface GltfDocument {
  accessors: GltfAccessor[];
  bufferViews: {
    byteOffset?: number;
    byteLength: number;
    byteStride?: number;
  }[];
  materials: unknown[];
  meshes: {
    primitives: {
      attributes: Record<string, number>;
      indices: number;
      material: number;
    }[];
  }[];
}

interface ParsedGlb {
  document: GltfDocument;
  binary: Buffer;
}

function parts(): PartEntry[] {
  const manifest = JSON.parse(readFileSync(MANIFEST_PATH, "utf-8")) as {
    count: number;
    parts: PartEntry[];
  };
  expect(manifest.count).toBe(16);
  expect(manifest.parts).toHaveLength(16);
  return manifest.parts;
}

function parseGlb(path: string): ParsedGlb {
  const raw = readFileSync(path);
  expect(raw.readUInt32LE(0)).toBe(0x46546c67);
  expect(raw.readUInt32LE(4)).toBe(2);
  expect(raw.readUInt32LE(8)).toBe(raw.byteLength);

  const jsonLength = raw.readUInt32LE(12);
  expect(raw.readUInt32LE(16)).toBe(0x4e4f534a);
  const document = JSON.parse(
    raw
      .subarray(20, 20 + jsonLength)
      .toString("utf-8")
      .trim(),
  ) as GltfDocument;
  const binaryHeader = 20 + jsonLength;
  const binaryLength = raw.readUInt32LE(binaryHeader);
  expect(raw.readUInt32LE(binaryHeader + 4)).toBe(0x004e4942);
  const binary = raw.subarray(
    binaryHeader + 8,
    binaryHeader + 8 + binaryLength,
  );
  return { document, binary };
}

function floatAccessor(
  parsed: ParsedGlb,
  accessorIndex: number,
  itemSize: number,
): number[][] {
  const accessor = parsed.document.accessors[accessorIndex];
  expect(accessor.componentType).toBe(5126);
  expect(accessor.type).toBe(itemSize === 2 ? "VEC2" : "VEC3");
  const view = parsed.document.bufferViews[accessor.bufferView];
  const stride = view.byteStride ?? itemSize * Float32Array.BYTES_PER_ELEMENT;
  const offset = (view.byteOffset ?? 0) + (accessor.byteOffset ?? 0);
  const rows: number[][] = [];
  for (let index = 0; index < accessor.count; index += 1) {
    const row: number[] = [];
    for (let component = 0; component < itemSize; component += 1) {
      row.push(
        parsed.binary.readFloatLE(
          offset + index * stride + component * Float32Array.BYTES_PER_ELEMENT,
        ),
      );
    }
    rows.push(row);
  }
  return rows;
}

function finiteNondegenerate(values: number[][], itemSize: number): void {
  expect(values.length).toBeGreaterThan(0);
  expect(values.flat().every(Number.isFinite)).toBe(true);
  for (let axis = 0; axis < itemSize; axis += 1) {
    const coordinates = values.map((value) => value[axis]);
    expect(Math.max(...coordinates) - Math.min(...coordinates)).toBeGreaterThan(
      1e-8,
    );
  }
}

describe("generated reusable part GLB UV contract", () => {
  for (const part of parts()) {
    it(`${part.category}/${part.id}: has finite topology UVs and valid material references`, () => {
      const parsed = parseGlb(
        resolve(PARTS_ROOT, part.category, part.id, "model.glb"),
      );
      expect(parsed.document.meshes).toHaveLength(1);
      const primitive = parsed.document.meshes[0].primitives[0];
      expect(primitive.attributes).toHaveProperty("POSITION");
      expect(primitive.attributes).toHaveProperty("NORMAL");
      expect(primitive.attributes).toHaveProperty("TEXCOORD_0");
      expect(primitive.material).toBeGreaterThanOrEqual(0);
      expect(primitive.material).toBeLessThan(parsed.document.materials.length);

      const positions = floatAccessor(parsed, primitive.attributes.POSITION, 3);
      const uvs = floatAccessor(parsed, primitive.attributes.TEXCOORD_0, 2);
      expect(positions).toHaveLength(part.vertices);
      expect(uvs).toHaveLength(part.vertices);
      finiteNondegenerate(positions, 3);
      finiteNondegenerate(uvs, 2);
      expect(parsed.document.accessors[primitive.indices].count).toBe(
        part.triangles * 3,
      );
    });
  }
});
