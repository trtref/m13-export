// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-CAT-BROWSE (2026-06-21) — Mount tests for the catalog CSV row viewer.
//
// Closes the wizard gap where CatalogDataStatusPanel only said "LOADED":
// the new `CatalogCsvViewer.vue` fetches the structured payload from
// `GET /api/rockets/{id}/catalog-csv/{kind}` and renders header + parsed
// rows + Rule #68 SHA-256 + Rule #92 manifest pin so the operator can
// browse what the simulator will actually consume.
//
// 4 scenarios cover the operator-visible behaviours:
//   1. Loaded data renders a table with the catalog header + rows.
//   2. `truncated` flips an amber advisory below the table.
//   3. `catalog_root_sha256: null` (dev shell — no manifest) hides the
//      catalog pin but still shows the per-file pin.
//   4. `null` payload (404 → null) renders an honest "no data" message
//      rather than a generic error.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";

import CatalogCsvViewer from "@/views/stage1/CatalogCsvViewer.vue";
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

function aeroPayload(
  extra: Partial<CatalogCsvPayload> = {},
): CatalogCsvPayload {
  return {
    rocket_id: "Qabthah1",
    kind: "aero_coeffs",
    filename: "aero_coeffs.csv",
    header: ["Mach", "alpha_deg", "Cd", "Cn", "Cm"],
    rows: [
      [0.1, 0, 0.228, 0, 0],
      [0.1, 2, 0.244, 0.469, -0.342],
      [0.2, 4, 0.294, 0.955, -0.695],
    ],
    total_rows: 3,
    truncated: false,
    sha256: "a".repeat(64),
    catalog_root_sha256: "b".repeat(64),
    ...extra,
    stage_id: extra.stage_id ?? "main",
    stage_index: extra.stage_index ?? 0,
    coefficient_rate_units: extra.coefficient_rate_units ?? null,
    coefficient_rate_units_source:
      extra.coefficient_rate_units_source ?? null,
  };
}

async function mountWith(
  payload: CatalogCsvPayload | null,
  props: Partial<{
    rocketId: string;
    kind: CatalogCsvKind;
    label: string;
    editable: boolean;
  }> = {},
): Promise<VueWrapper> {
  fetchCatalogCsvMock.mockResolvedValueOnce(payload);
  // Default editable=false so the read-only scenarios at the top of this
  // file continue to exercise the static-cell render path; the
  // J-CAT-EDIT scenarios below opt in with `editable: true`.
  const wrapper = mount(CatalogCsvViewer, {
    props: {
      rocketId: props.rocketId ?? "Qabthah1",
      kind: props.kind ?? "aero_coeffs",
      label: props.label ?? "Aero coefficients",
      editable: props.editable ?? false,
    },
  });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  fetchCatalogCsvMock.mockReset();
});

afterEach(() => {
  fetchCatalogCsvMock.mockReset();
});

describe("CatalogCsvViewer", () => {
  it("renders header + rows from the payload", async () => {
    const wrapper = await mountWith(aeroPayload());
    const table = wrapper.find(
      "[data-testid='catalog-csv-viewer-table-aero_coeffs']",
    );
    expect(table.exists()).toBe(true);
    // Header cells contain the catalog columns verbatim.
    const headerText = table.find("thead").text();
    expect(headerText).toContain("Mach");
    expect(headerText).toContain("alpha_deg");
    expect(headerText).toContain("Cd");
    expect(headerText).toContain("Cn");
    expect(headerText).toContain("Cm");
    // Three body rows.
    expect(table.findAll("tbody tr").length).toBe(3);
  });

  it("calls fetchCatalogCsv with the rocketId + kind props", async () => {
    await mountWith(aeroPayload(), {
      rocketId: "agm88_lite",
      kind: "damping_coeffs",
      label: "Damping coefficients",
    });
    expect(fetchCatalogCsvMock).toHaveBeenCalledWith(
      "agm88_lite",
      "damping_coeffs",
      undefined,
      0,
    );
  });

  it("refetches View Data for the selected stage and replaces stale identity", async () => {
    fetchCatalogCsvMock
      .mockResolvedValueOnce(
        aeroPayload({
          rocket_id: "rocket_canard_warhead_raj",
          stage_id: "booster",
          stage_index: 0,
        }),
      )
      .mockResolvedValueOnce(
        aeroPayload({
          rocket_id: "rocket_canard_warhead_raj",
          stage_id: "warhead",
          stage_index: 1,
        }),
      );
    const wrapper = mount(CatalogCsvViewer, {
      props: {
        rocketId: "rocket_canard_warhead_raj",
        kind: "fin_deflection_drag",
        label: "Deflection drag (CAD)",
        stageIndex: 0,
      },
    });
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="catalog-csv-viewer-stage-fin_deflection_drag"]')
        .text(),
    ).toContain("booster");

    await wrapper.setProps({ stageIndex: 1 });
    await flushPromises();
    expect(fetchCatalogCsvMock).toHaveBeenLastCalledWith(
      "rocket_canard_warhead_raj",
      "fin_deflection_drag",
      undefined,
      1,
    );
    expect(
      wrapper
        .get('[data-testid="catalog-csv-viewer-stage-fin_deflection_drag"]')
        .text(),
    ).toContain("warhead");
  });

  it("flips truncated advisory when the payload was clipped", async () => {
    const wrapper = await mountWith(
      aeroPayload({ truncated: true, total_rows: 100 }),
    );
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-truncated-aero_coeffs']")
        .exists(),
    ).toBe(true);
  });

  it("hides the catalog manifest pin in dev mode (catalog_root_sha256=null)", async () => {
    const wrapper = await mountWith(aeroPayload({ catalog_root_sha256: null }));
    // Per-file SHA-256 line stays visible — the operator must still see
    // WHICH bytes are in view (Rule #36: honest absence ≠ silent omission).
    expect(wrapper.html()).toContain("file");
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-manifest-pin-aero_coeffs']")
        .exists(),
    ).toBe(false);
  });

  it("renders an honest empty state when the API returns null (404)", async () => {
    const wrapper = await mountWith(null);
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-empty-aero_coeffs']")
        .exists(),
    ).toBe(true);
  });

  it("renders null cells as em-dashes (honest gap, not zero)", async () => {
    const wrapper = await mountWith(
      aeroPayload({
        rows: [[0.1, null, 0.228, 0, 0]],
      }),
    );
    const rowText = wrapper.find("tbody tr").text();
    expect(rowText).toContain("—");
  });

  // ── J-CAT-EDIT (2026-06-21) — cell edit + apply-override flow ────────
  //
  // The viewer becomes a live editor when `editable=true` AND
  // `kind === 'aero_coeffs'` (the ONE kind with a wired runtime
  // override path: ParsedAeroGrid → RunRequest.aero_override). For every
  // other kind the prop is honoured by staying read-only AND surfacing
  // an honest "no override path yet" hint — never a fake input.
  //
  // The payload below carries a 2×2 Mach×α grid so the pivot succeeds.

  function gridPayload(
    extra: Partial<CatalogCsvPayload> = {},
  ): CatalogCsvPayload {
    return aeroPayload({
      rows: [
        [0.5, 0, 0.3, 0.1, -0.05],
        [0.5, 4, 0.32, 0.45, -0.3],
        [0.8, 0, 0.28, 0.12, -0.06],
        [0.8, 4, 0.31, 0.47, -0.32],
      ],
      total_rows: 4,
      ...extra,
    });
  }

  it("arms editable inputs for aero_coeffs but keeps axes read-only", async () => {
    const wrapper = await mountWith(gridPayload(), {
      kind: "aero_coeffs",
      editable: true,
    });
    // Mach (col 0) and alpha (col 1) are axes — no input.
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-0']")
        .exists(),
    ).toBe(false);
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-1']")
        .exists(),
    ).toBe(false);
    // CA / CN / CM (cols 2/3/4) are editable — inputs render.
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-2']")
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-3']")
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-4']")
        .exists(),
    ).toBe(true);
  });

  it("keeps damping_coeffs read-only even when editable=true (no runtime override path)", async () => {
    const wrapper = await mountWith(gridPayload({ kind: "damping_coeffs" }), {
      kind: "damping_coeffs",
      editable: true,
      label: "Damping coefficients",
    });
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-input-damping_coeffs-0-2']")
        .exists(),
    ).toBe(false);
    // The "no override path" hint should explain why edits are disabled.
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-noedit-hint-damping_coeffs']")
        .exists(),
    ).toBe(true);
  });

  it("flips the OVERRIDDEN badge and edit counter when a value cell changes", async () => {
    const wrapper = await mountWith(gridPayload(), {
      kind: "aero_coeffs",
      editable: true,
    });
    const input = wrapper.find(
      "[data-testid='catalog-csv-viewer-input-aero_coeffs-0-3']",
    );
    await input.setValue("0.99");
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-overridden-aero_coeffs-0-3']")
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-edit-count-aero_coeffs']")
        .text(),
    ).toBe("1");
  });

  it("clears the override when an edit matches the catalog value (round-trip)", async () => {
    const wrapper = await mountWith(gridPayload(), {
      kind: "aero_coeffs",
      editable: true,
    });
    const input = wrapper.find(
      "[data-testid='catalog-csv-viewer-input-aero_coeffs-0-3']",
    );
    await input.setValue("0.99");
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-overridden-aero_coeffs-0-3']")
        .exists(),
    ).toBe(true);
    await input.setValue("0.1"); // catalog value
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-overridden-aero_coeffs-0-3']")
        .exists(),
    ).toBe(false);
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-edit-count-aero_coeffs']")
        .text(),
    ).toBe("0");
  });

  it("revert-all clears every edit at once", async () => {
    const wrapper = await mountWith(gridPayload(), {
      kind: "aero_coeffs",
      editable: true,
    });
    await wrapper
      .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-3']")
      .setValue("0.99");
    await wrapper
      .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-1-4']")
      .setValue("-0.42");
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-edit-count-aero_coeffs']")
        .text(),
    ).toBe("2");
    await wrapper
      .find("[data-testid='catalog-csv-viewer-revert-all-aero_coeffs']")
      .trigger("click");
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-edit-count-aero_coeffs']")
        .text(),
    ).toBe("0");
  });

  it("emits apply-override with the pivoted ParsedAeroGrid + .edited filename", async () => {
    const wrapper = await mountWith(gridPayload(), {
      kind: "aero_coeffs",
      editable: true,
    });
    await wrapper
      .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-3']")
      .setValue("0.99");
    await wrapper
      .find("[data-testid='catalog-csv-viewer-apply-override-aero_coeffs']")
      .trigger("click");
    const events = wrapper.emitted("apply-override");
    expect(events).toBeTruthy();
    expect(events!).toHaveLength(1);
    const payload = events![0][0] as {
      csvGrid: { machAxis: number[]; alphaAxisDeg: number[]; cn: number[][] };
      filename: string;
    };
    expect(payload.filename).toBe("aero_coeffs.csv.edited");
    expect(payload.csvGrid.machAxis).toEqual([0.5, 0.8]);
    expect(payload.csvGrid.alphaAxisDeg).toEqual([0, 4]);
    // The edited cell (CN at Mach=0.5 alpha=0) should reach the grid as 0.99,
    // not the catalog 0.10.
    expect(payload.csvGrid.cn[0][0]).toBeCloseTo(0.99, 6);
    // Untouched cells stay at the catalog values.
    expect(payload.csvGrid.cn[1][1]).toBeCloseTo(0.47, 6);
  });

  it("fails loud (no emit) when the catalog table is truncated — partial overrides are dangerous", async () => {
    const wrapper = await mountWith(
      gridPayload({ truncated: true, total_rows: 99 }),
      { kind: "aero_coeffs", editable: true },
    );
    await wrapper
      .find("[data-testid='catalog-csv-viewer-input-aero_coeffs-0-3']")
      .setValue("0.99");
    await wrapper
      .find("[data-testid='catalog-csv-viewer-apply-override-aero_coeffs']")
      .trigger("click");
    expect(wrapper.emitted("apply-override")).toBeUndefined();
    expect(
      wrapper
        .find("[data-testid='catalog-csv-viewer-apply-error-aero_coeffs']")
        .exists(),
    ).toBe(true);
  });
});
