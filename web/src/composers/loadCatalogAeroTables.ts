import {
  fetchCatalogCsv,
  type CatalogCsvKind,
  type CatalogCsvPayload,
} from "@/api/rockets";
import type { DampingCoefficientRateUnits } from "@/types/vehicle";

// The catalog-csv endpoint defaults to 256 rows and hard-caps at 4096
// (`_CATALOG_CSV_MAX_ROWS_{DEFAULT,CEILING}` in server/rockets.py). The
// authoring editor needs the COMPLETE grid — a partial fetch yields a
// non-rectangular table the validator rejects — so request the ceiling.
const CATALOG_AERO_CSV_MAX_ROWS = 4096;

export type AeroAuthorTableKind =
  | "aero_coeffs"
  | "damping_coeffs"
  | "roll_aero"
  | "ca_3d_motor_on"
  | "ca_3d_motor_off"
  | "fin_deflection";

export type DampingCoefficientRateUnitsSource =
  | "catalog"
  | "default"
  | "custom";

export interface AeroAuthorTableDraft {
  header: string[];
  rows: number[][];
  sourceFilename: string | null;
  coefficientRateUnits: DampingCoefficientRateUnits | null;
  coefficientRateUnitsSource: DampingCoefficientRateUnitsSource | null;
  stageId: string | null;
  stageIndex: number | null;
}

export interface AeroAuthorTableDef {
  kind: AeroAuthorTableKind;
  label: string;
  filename: string;
  seed: AeroAuthorTableDraft;
}

function cloneAuthorTable(table: AeroAuthorTableDraft): AeroAuthorTableDraft {
  return {
    header: [...table.header],
    rows: table.rows.map((row) => [...row]),
    sourceFilename: table.sourceFilename,
    coefficientRateUnits: table.coefficientRateUnits,
    coefficientRateUnitsSource: table.coefficientRateUnitsSource,
    stageId: table.stageId,
    stageIndex: table.stageIndex,
  };
}

export const AERO_AUTHOR_TABLE_DEFS: readonly AeroAuthorTableDef[] = [
  {
    kind: "aero_coeffs",
    label: "aero_coeffs",
    filename: "aero_coeffs.authored.csv",
    seed: {
      header: ["Mach", "alpha_deg", "CA", "CN", "CM"],
      rows: [
        [0.5, 0, 0.32, 0.0, 0.0],
        [0.5, 10, 0.34, 0.7, -0.18],
        [1.5, 0, 0.42, 0.0, 0.0],
        [1.5, 10, 0.47, 0.62, -0.16],
      ],
      sourceFilename: null,
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: null,
      stageIndex: null,
    },
  },
  {
    kind: "damping_coeffs",
    label: "damping_coeffs",
    filename: "damping_coeffs.authored.csv",
    seed: {
      header: ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
      rows: [
        [0.5, 0, -8.0, 0.08, -0.25],
        [0.5, 10, -7.4, 0.09, -0.24],
        [1.5, 0, -10.0, 0.1, -0.3],
        [1.5, 10, -9.2, 0.11, -0.28],
      ],
      sourceFilename: null,
      coefficientRateUnits: "per_radian",
      coefficientRateUnitsSource: "default",
      stageId: null,
      stageIndex: null,
    },
  },
  {
    kind: "roll_aero",
    label: "roll_aero",
    filename: "roll_aero.authored.csv",
    seed: {
      header: ["Mach", "alpha_deg", "def_roll", "Cll"],
      rows: [
        [0.5, 0, -5, -0.02],
        [0.5, 0, 5, 0.02],
        [0.5, 10, -5, -0.018],
        [0.5, 10, 5, 0.018],
        [1.5, 0, -5, -0.03],
        [1.5, 0, 5, 0.03],
        [1.5, 10, -5, -0.027],
        [1.5, 10, 5, 0.027],
      ],
      sourceFilename: null,
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: null,
      stageIndex: null,
    },
  },
  {
    kind: "ca_3d_motor_on",
    label: "ca_3d_motor_on",
    filename: "ca_3d_motor_on.authored.csv",
    seed: {
      header: ["Mach", "alpha_deg", "Reynolds", "CA"],
      rows: [
        [0.5, 0, 1_000_000, 0.3],
        [0.5, 0, 2_000_000, 0.29],
        [0.5, 10, 1_000_000, 0.33],
        [0.5, 10, 2_000_000, 0.32],
        [1.5, 0, 1_000_000, 0.42],
        [1.5, 0, 2_000_000, 0.4],
        [1.5, 10, 1_000_000, 0.47],
        [1.5, 10, 2_000_000, 0.45],
      ],
      sourceFilename: null,
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: null,
      stageIndex: null,
    },
  },
  {
    kind: "ca_3d_motor_off",
    label: "ca_3d_motor_off",
    filename: "ca_3d_motor_off.authored.csv",
    seed: {
      header: ["Mach", "alpha_deg", "Reynolds", "CA"],
      rows: [
        [0.5, 0, 1_000_000, 0.26],
        [0.5, 0, 2_000_000, 0.25],
        [0.5, 10, 1_000_000, 0.29],
        [0.5, 10, 2_000_000, 0.28],
        [1.5, 0, 1_000_000, 0.38],
        [1.5, 0, 2_000_000, 0.36],
        [1.5, 10, 1_000_000, 0.43],
        [1.5, 10, 2_000_000, 0.41],
      ],
      sourceFilename: null,
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: null,
      stageIndex: null,
    },
  },
  {
    kind: "fin_deflection",
    label: "fin_deflection",
    filename: "fin_deflection.authored.csv",
    seed: {
      header: ["Mach", "delta_deg", "Cnd", "Cmd"],
      rows: [
        [0.5, 0, 0.0, 0.0],
        [0.5, 5, 0.12, -0.36],
        [1.5, 0, 0.0, 0.0],
        [1.5, 5, 0.1, -0.31],
      ],
      sourceFilename: null,
      coefficientRateUnits: null,
      coefficientRateUnitsSource: null,
      stageId: null,
      stageIndex: null,
    },
  },
];

export function cloneAeroAuthorTable(
  table: AeroAuthorTableDraft,
): AeroAuthorTableDraft {
  return cloneAuthorTable(table);
}

export function defaultAeroAuthorTables(): Record<
  AeroAuthorTableKind,
  AeroAuthorTableDraft
> {
  return Object.fromEntries(
    AERO_AUTHOR_TABLE_DEFS.map((def) => [def.kind, cloneAeroAuthorTable(def.seed)]),
  ) as Record<AeroAuthorTableKind, AeroAuthorTableDraft>;
}

function toAeroAuthorTableDraft(
  payload: CatalogCsvPayload,
): AeroAuthorTableDraft {
  return {
    header: [...payload.header],
    rows: payload.rows.map((row, rowIdx) =>
      row.map((value, colIdx) => {
        if (typeof value !== "number" || !Number.isFinite(value)) {
          throw new Error(
            `Catalog aero CSV ${payload.filename} contains non-finite value at row ${rowIdx + 1}, col ${colIdx + 1}.`,
          );
        }
        return value;
      }),
    ),
    sourceFilename: payload.filename,
    coefficientRateUnits:
      payload.kind === "damping_coeffs"
        ? payload.coefficient_rate_units
        : null,
    coefficientRateUnitsSource:
      payload.kind === "damping_coeffs"
        ? payload.coefficient_rate_units_source
        : null,
    stageId: payload.stage_id,
    stageIndex: payload.stage_index,
  };
}

function isAeroAuthorTableKind(kind: CatalogCsvKind): kind is AeroAuthorTableKind {
  return kind !== "thrust_curve";
}

export async function loadCatalogAeroAuthorTables(
  rocketId: string,
  stageIndex = 0,
): Promise<Record<AeroAuthorTableKind, AeroAuthorTableDraft> | null> {
  const payloads = await Promise.all(
    AERO_AUTHOR_TABLE_DEFS.map((def) =>
      fetchCatalogCsv(
        rocketId,
        def.kind,
        CATALOG_AERO_CSV_MAX_ROWS,
        stageIndex,
      ),
    ),
  );
  if (payloads.some((payload) => payload == null)) return null;
  const tables = defaultAeroAuthorTables();
  payloads.forEach((payload, idx) => {
    const def = AERO_AUTHOR_TABLE_DEFS[idx]!;
    if (payload == null) return;
    if (!isAeroAuthorTableKind(def.kind)) return;
    if (payload.truncated) {
      // Fail loud (Rule #13): a clipped grid would seed a non-rectangular
      // editor. Better an honest error than a silently broken table.
      throw new Error(
        `Catalog aero CSV ${payload.filename} has ${payload.total_rows} rows, exceeding the ${CATALOG_AERO_CSV_MAX_ROWS}-row editor limit.`,
      );
    }
    tables[def.kind] = toAeroAuthorTableDraft(payload);
  });
  return tables;
}
