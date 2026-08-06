export class CsvTableFormatError extends Error {
  constructor(
    message: string,
    public readonly lineNumber?: number,
  ) {
    super(message)
    this.name = "CsvTableFormatError"
  }
}

export interface CsvRecord {
  readonly lineNumber: number
  readonly cells: readonly string[]
}

export interface CsvTable {
  readonly source: string
  readonly header: CsvRecord
  readonly rows: readonly CsvRecord[]
}

function parseRecord(line: string, source: string, lineNumber: number): string[] {
  const cells: string[] = []
  let cell = ""
  let quoted = false

  for (let index = 0; index < line.length; index++) {
    const char = line[index]!
    if (char === '"') {
      if (quoted && line[index + 1] === '"') {
        cell += '"'
        index++
      } else {
        quoted = !quoted
      }
    } else if (char === "," && !quoted) {
      cells.push(cell)
      cell = ""
    } else {
      cell += char
    }
  }
  if (quoted) {
    throw new CsvTableFormatError(
      `${source}:${lineNumber}: invalid CSV record: unterminated quoted field`,
      lineNumber,
    )
  }
  cells.push(cell)
  return cells
}

/**
 * Resolve the shared system CSV envelope.
 *
 * Blank lines and full-line `#` comments are ignored anywhere. The first
 * surviving record is the real header. A UTF-8 BOM on the first physical line
 * is accepted; a file containing only comments/blanks fails loudly.
 */
export function parseCsvTable(text: string, source = "<csv>"): CsvTable {
  const physicalLines = text.split(/\r?\n/)
  const records: CsvRecord[] = []

  for (let index = 0; index < physicalLines.length; index++) {
    let line = physicalLines[index]!
    if (index === 0 && line.startsWith("\uFEFF")) line = line.slice(1)
    const trimmed = line.trim()
    if (!trimmed || trimmed.startsWith("#")) continue
    const lineNumber = index + 1
    const cells = parseRecord(line, source, lineNumber)
    if (cells.every((cell) => cell.trim().length === 0)) continue
    records.push({ lineNumber, cells })
  }

  const header = records.shift()
  if (!header) {
    throw new CsvTableFormatError(
      `${source}: CSV has no header row after comments and blank lines`,
    )
  }
  return { source, header, rows: records }
}
