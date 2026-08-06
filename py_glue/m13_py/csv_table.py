"""Shared CSV envelope for system-owned numeric and telemetry tables.

Every system CSV has the same outer grammar:

* UTF-8, with an optional BOM on the first physical line.
* Blank physical lines are ignored.
* A physical line whose first non-whitespace character is ``#`` is a comment
  and is ignored anywhere in the file.
* The first remaining record is the real header.

The helper deliberately fails when no header survives filtering.  Callers may
apply their own column and numeric validation after this envelope has resolved
the records and their original source line numbers.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Mapping, Optional, Union


class CsvTableFormatError(ValueError):
    """Raised when a CSV does not satisfy the shared outer grammar."""


@dataclass(frozen=True)
class CsvRecord:
    """One non-comment CSV record and its physical source line number."""

    line_number: int
    cells: tuple[str, ...]


@dataclass(frozen=True)
class CsvTable:
    """Resolved header plus all non-comment data records."""

    source: str
    header: CsvRecord
    rows: tuple[CsvRecord, ...]

    def dict_rows(self) -> Iterator[Mapping[Optional[str], Optional[str]]]:
        """Yield rows with ``csv.DictReader``-compatible ragged semantics."""

        fields = self.header.cells
        for record in self.rows:
            row: dict[Optional[str], Optional[str]] = {
                field: record.cells[index] if index < len(record.cells) else None
                for index, field in enumerate(fields)
            }
            if len(record.cells) > len(fields):
                row[None] = list(record.cells[len(fields) :])  # type: ignore[assignment]
            yield row


def iter_csv_records(
    lines: Iterable[str],
    *,
    source: str = "<csv>",
) -> Iterator[CsvRecord]:
    """Yield parsed records after removing comments and blank lines.

    System tables are line-oriented and do not permit quoted fields spanning
    physical lines.  Quoted commas and doubled quotes within one line remain
    supported by :mod:`csv`.
    """

    for line_number, original in enumerate(lines, start=1):
        line = original
        if line_number == 1:
            line = line.removeprefix("\ufeff")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            parsed = next(csv.reader([line], strict=True))
        except csv.Error as exc:
            raise CsvTableFormatError(
                f"{source}:{line_number}: invalid CSV record: {exc}"
            ) from exc
        if not parsed or all(not cell.strip() for cell in parsed):
            continue
        yield CsvRecord(line_number=line_number, cells=tuple(parsed))


def read_csv_table(
    lines: Iterable[str],
    *,
    source: str = "<csv>",
) -> CsvTable:
    """Resolve a CSV table or fail clearly when no real header exists."""

    records = iter_csv_records(lines, source=source)
    try:
        header = next(records)
    except StopIteration as exc:
        raise CsvTableFormatError(
            f"{source}: CSV has no header row after comments and blank lines"
        ) from exc
    if not header.cells or all(not cell.strip() for cell in header.cells):
        raise CsvTableFormatError(
            f"{source}:{header.line_number}: CSV header row is empty"
        )
    return CsvTable(source=source, header=header, rows=tuple(records))


def read_csv_path(
    path: Union[str, Path],
    *,
    encoding: str = "utf-8",
) -> CsvTable:
    """Open and resolve a CSV path through the shared envelope."""

    resolved = Path(path)
    with resolved.open("r", encoding=encoding, newline="") as stream:
        return read_csv_table(stream, source=str(resolved))


def read_csv_text(text: str, *, source: str = "<csv>") -> CsvTable:
    """Resolve an in-memory CSV string through the shared envelope."""

    return read_csv_table(text.splitlines(keepends=True), source=source)
