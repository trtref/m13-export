// SPDX-License-Identifier: Apache-2.0
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  AERO_AUTHOR_TABLE_DEFS,
  loadCatalogAeroAuthorTables,
} from "../loadCatalogAeroTables";
import type { CatalogCsvKind, CatalogCsvPayload } from "@/api/rockets";

const fetchCatalogCsvMock =
  vi.fn<
    (
      rocketId: string,
      kind: CatalogCsvKind,
      maxRows?: number,
      stageIndex?: number,
    ) => Promise<CatalogCsvPayload | null>
  >();

vi.mock("@/api/rockets", async () => {
  const actual =
    await vi.importActual<typeof import("@/api/rockets")>("@/api/rockets");
  return {
    ...actual,
    fetchCatalogCsv: (
      rocketId: string,
      kind: CatalogCsvKind,
      maxRows?: number,
      stageIndex?: number,
    ) => fetchCatalogCsvMock(rocketId, kind, maxRows, stageIndex),
  };
});

function payloadFor(
  kind: CatalogCsvKind,
  rows: number[][],
  extra: Partial<CatalogCsvPayload> = {},
): CatalogCsvPayload {
  return {
    rocket_id: "Qabthah1",
    kind,
    filename: `${kind}.csv`,
    header: ["Mach", "alpha_deg", "value"],
    rows,
    total_rows: rows.length,
    truncated: false,
    sha256: "a".repeat(64),
    catalog_root_sha256: "b".repeat(64),
    coefficient_rate_units: null,
    coefficient_rate_units_source: null,
    ...extra,
    stage_id: extra.stage_id ?? "main",
    stage_index: extra.stage_index ?? 0,
  };
}

beforeEach(() => {
  fetchCatalogCsvMock.mockReset();
});

afterEach(() => {
  fetchCatalogCsvMock.mockReset();
});

describe("loadCatalogAeroAuthorTables", () => {
  it("requests the full catalog aero grids with the 4096-row ceiling", async () => {
    fetchCatalogCsvMock.mockImplementation(async (_rocketId, kind) => {
      const baseRows = [[0, 0, 1]];
      return payloadFor(kind, baseRows);
    });

    await loadCatalogAeroAuthorTables("Qabthah1", 1);

    expect(fetchCatalogCsvMock).toHaveBeenCalledTimes(
      AERO_AUTHOR_TABLE_DEFS.length,
    );
    AERO_AUTHOR_TABLE_DEFS.forEach((def, idx) => {
      expect(fetchCatalogCsvMock).toHaveBeenNthCalledWith(
        idx + 1,
        "Qabthah1",
        def.kind,
        4096,
        1,
      );
    });
  });

  it("throws loudly when any catalog aero payload is truncated", async () => {
    fetchCatalogCsvMock.mockImplementation(async (_rocketId, kind) => {
      const payload = payloadFor(kind, [[0, 0, 1]]);
      if (kind === "roll_aero") {
        return {
          ...payload,
          truncated: true,
          total_rows: 1210,
        };
      }
      return payload;
    });

    await expect(loadCatalogAeroAuthorTables("Qabthah1")).rejects.toThrow(
      /roll_aero/i,
    );
  });

  it("seeds tables and provenance from the catalog rows", async () => {
    fetchCatalogCsvMock.mockImplementation(async (_rocketId, kind) => {
      const payload = payloadFor(kind, [[1.5, 10, 0.42]]);
      return {
        ...payload,
        filename: `${kind}.csv`,
      };
    });

    const tables = await loadCatalogAeroAuthorTables("Qabthah1");

    expect(tables).not.toBeNull();
    if (!tables) throw new Error("catalog aero tables should load");
    AERO_AUTHOR_TABLE_DEFS.forEach((def) => {
      expect(tables[def.kind].rows).toEqual([[1.5, 10, 0.42]]);
      expect(tables[def.kind].sourceFilename).toBe(`${def.kind}.csv`);
    });
  });

  it("retains per-degree damping semantics and selected-stage identity", async () => {
    fetchCatalogCsvMock.mockImplementation(
      async (_rocketId, kind, _maxRows, stageIndex) =>
        payloadFor(kind, [[1.5, 10, 0.42]], {
          stage_id: "warhead",
          stage_index: stageIndex ?? 0,
          coefficient_rate_units:
            kind === "damping_coeffs" ? "per_degree" : null,
          coefficient_rate_units_source:
            kind === "damping_coeffs" ? "catalog" : null,
        }),
    );

    const tables = await loadCatalogAeroAuthorTables(
      "rocket_canard_warhead_raj",
      1,
    );

    expect(tables?.damping_coeffs).toMatchObject({
      coefficientRateUnits: "per_degree",
      coefficientRateUnitsSource: "catalog",
      stageId: "warhead",
      stageIndex: 1,
    });
    expect(fetchCatalogCsvMock).toHaveBeenCalledWith(
      "rocket_canard_warhead_raj",
      "damping_coeffs",
      4096,
      1,
    );
  });
});
