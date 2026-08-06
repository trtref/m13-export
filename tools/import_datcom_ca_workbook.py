#!/usr/bin/env python3
"""Import a Missile DATCOM CA workbook without inventing Reynolds trends.

The JEH workbooks store seven Reynolds blocks.  Each block contains a
positive-alpha x Mach matrix.  This importer commits that authored grain as a
provenance CSV and emits the runtime rectangular grid by applying only the
documented axial-force symmetry CA(-alpha) = CA(+alpha).
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import re
from pathlib import Path

from openpyxl import load_workbook


class DatcomCaError(ValueError):
    """The workbook does not satisfy the declared DATCOM CA layout."""


_REYNOLDS = re.compile(
    r"^\s*10\s*\*\s*([0-9]+(?:\.[0-9]+)?)\s*[Ee]\s*([+-]?[0-9]+)\s*$"
)


def _finite_number(value: object, *, cell: str, path: Path) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DatcomCaError(f"{path}:{cell}: expected numeric value, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise DatcomCaError(f"{path}:{cell}: non-finite value {value!r}")
    return result


def _reynolds(value: object, *, cell: str, path: Path) -> float:
    if not isinstance(value, str):
        raise DatcomCaError(f"{path}:{cell}: invalid Reynolds label {value!r}")
    match = _REYNOLDS.fullmatch(value)
    if match is None:
        raise DatcomCaError(f"{path}:{cell}: invalid Reynolds label {value!r}")
    result = 10.0 * float(match.group(1)) * 10.0 ** int(match.group(2))
    if not math.isfinite(result) or result <= 0.0:
        raise DatcomCaError(f"{path}:{cell}: invalid Reynolds value {result!r}")
    return result


def read_workbook(path: Path) -> list[tuple[float, float, float, float]]:
    """Return source-authored ``(Mach, alpha, Reynolds, CA)`` rows."""
    workbook = load_workbook(path, data_only=True, read_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if len(rows) < 5:
        raise DatcomCaError(f"{path}: workbook is too short")

    mach = [
        _finite_number(value, cell=f"{chr(67 + index)}1", path=path)
        for index, value in enumerate(rows[0][2:])
        if value is not None
    ]
    alpha = [
        _finite_number(value, cell=f"{chr(67 + index)}2", path=path)
        for index, value in enumerate(rows[1][2:])
        if value is not None
    ]
    if len(mach) < 2 or len(alpha) < 2 or alpha[0] != 0.0:
        raise DatcomCaError(f"{path}: invalid Mach/alpha axes")
    if mach != sorted(set(mach)) or alpha != sorted(set(alpha)):
        raise DatcomCaError(f"{path}: axes must be strictly increasing and unique")

    result: list[tuple[float, float, float, float]] = []
    reynolds_seen: list[float] = []
    for row_index, row in enumerate(rows):
        if len(row) < 3 or str(row[1]).strip().upper() != "CA":
            continue
        reynolds = _reynolds(
            row[2], cell=f"C{row_index + 1}", path=path
        )
        reynolds_seen.append(reynolds)
        start = row_index + 1
        block = rows[start : start + len(alpha)]
        if len(block) != len(alpha):
            raise DatcomCaError(f"{path}: truncated Reynolds block {reynolds:g}")
        for alpha_index, alpha_value in enumerate(alpha):
            values = block[alpha_index][2 : 2 + len(mach)]
            if len(values) != len(mach):
                raise DatcomCaError(f"{path}: incomplete Reynolds block {reynolds:g}")
            for mach_index, mach_value in enumerate(mach):
                ca = _finite_number(
                    values[mach_index],
                    cell=f"{chr(67 + mach_index)}{start + alpha_index + 1}",
                    path=path,
                )
                result.append((mach_value, alpha_value, reynolds, ca))

    if len(reynolds_seen) < 2 or reynolds_seen != sorted(set(reynolds_seen)):
        raise DatcomCaError(f"{path}: Reynolds blocks must be increasing and unique")
    expected = len(mach) * len(alpha) * len(reynolds_seen)
    if len(result) != expected:
        raise DatcomCaError(
            f"{path}: incomplete 3-D grid ({len(result)} rows, expected {expected})"
        )
    return result


def _text(rows: list[tuple[float, float, float, float]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["Mach", "alpha_deg", "Reynolds", "CA"])
    for row in rows:
        writer.writerow([format(value, ".17g") for value in row])
    return output.getvalue()


def source_text(path: Path) -> str:
    """Return canonical positive-alpha provenance CSV text."""
    return _text(read_workbook(path))


def runtime_text_from_rows(
    source_rows: list[tuple[float, float, float, float]],
) -> str:
    """Return a runtime grid with axial-force even symmetry in alpha."""
    values = {(mach, alpha, reynolds): ca for mach, alpha, reynolds, ca in source_rows}
    mach_axis = sorted({row[0] for row in source_rows})
    positive_alpha = sorted({row[1] for row in source_rows})
    reynolds_axis = sorted({row[2] for row in source_rows})
    expected = len(mach_axis) * len(positive_alpha) * len(reynolds_axis)
    if len(values) != expected:
        raise DatcomCaError("source CSV is not a complete rectangular grid")
    alpha_axis = sorted({-alpha for alpha in positive_alpha} | set(positive_alpha))
    runtime = [
        (mach, alpha, reynolds, values[(mach, abs(alpha), reynolds)])
        for mach in mach_axis
        for alpha in alpha_axis
        for reynolds in reynolds_axis
    ]
    return _text(runtime)


def read_source_csv(path: Path) -> list[tuple[float, float, float, float]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != ["Mach", "alpha_deg", "Reynolds", "CA"]:
            raise DatcomCaError(f"{path}: unexpected header {reader.fieldnames!r}")
        rows = [
            tuple(float(row[key]) for key in reader.fieldnames)
            for row in reader
        ]
    if not rows or any(not all(math.isfinite(value) for value in row) for row in rows):
        raise DatcomCaError(f"{path}: empty or non-finite source grid")
    return rows


def runtime_text(source_csv: Path) -> str:
    return runtime_text_from_rows(read_source_csv(source_csv))


def _write_or_check(path: Path, text: str, *, check: bool) -> bool:
    if check:
        return path.is_file() and path.read_text(encoding="utf-8") == text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("source_csv", type=Path)
    parser.add_argument("runtime_csv", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    source = source_text(args.workbook)
    runtime = runtime_text_from_rows(read_workbook(args.workbook))
    source_ok = _write_or_check(args.source_csv, source, check=args.check)
    runtime_ok = _write_or_check(args.runtime_csv, runtime, check=args.check)
    if not source_ok or not runtime_ok:
        if not source_ok:
            print(f"DRIFT: {args.source_csv}")
        if not runtime_ok:
            print(f"DRIFT: {args.runtime_csv}")
        return 1
    verb = "OK" if args.check else "wrote"
    print(f"{verb}: {args.source_csv}")
    print(f"{verb}: {args.runtime_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
