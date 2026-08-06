import { describe, expect, it } from "vitest"

import { CsvTableFormatError, parseCsvTable } from "../csvTable"

describe("parseCsvTable", () => {
  it("finds the real header after BOM, comments, and blank lines", () => {
    const table = parseCsvTable(
      "\uFEFF# provenance\n\n  # note\ntime_s,thrust_n\n# data note\n0,100\n\n1,0",
      "fixture.csv",
    )

    expect(table.header).toEqual({
      lineNumber: 4,
      cells: ["time_s", "thrust_n"],
    })
    expect(table.rows).toEqual([
      { lineNumber: 6, cells: ["0", "100"] },
      { lineNumber: 8, cells: ["1", "0"] },
    ])
  })

  it("does not treat a quoted hash cell as a comment", () => {
    const table = parseCsvTable('name,note\nrow,"# value, not a comment"')

    expect(table.rows[0]?.cells).toEqual(["row", "# value, not a comment"])
  })

  it("fails clearly when no header survives", () => {
    expect(() => parseCsvTable("\n# comment\n  # another", "empty.csv")).toThrow(
      new CsvTableFormatError(
        "empty.csv: CSV has no header row after comments and blank lines",
      ),
    )
  })
})
