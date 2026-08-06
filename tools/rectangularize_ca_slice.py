#!/usr/bin/env python3
"""Expand a Mach-linked CA/Reynolds slice into a rectangular 3-D grid.

Some external CFD exports carry one Reynolds value per Mach and therefore
contain ``Mach x alpha`` rows even though their header declares Reynolds.
The runtime correctly rejects those files as incomplete ``Mach x alpha x Re``
grids.  This tool performs the only lossless completion available without
inventing a Reynolds trend: it repeats each authored ``CA(Mach, alpha)`` value
at every authored Reynolds anchor.

When ``--values-from-2d`` is supplied, the output axes still come from the
slice file, while CA values come from the 2-D ``aero_coeffs.csv`` Cd/CA column.
This supports sources that provide a motor-off slice but use the base aero
table as their powered (motor-on) truth.

The transformation is deterministic and fail-loud: both inputs must be full
Mach x alpha grids on identical axes, the slice must have exactly one Reynolds
anchor per Mach, and duplicate/non-finite cells are rejected.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
from pathlib import Path
from typing import Iterable

import sys

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.csv_table import read_csv_path  # noqa: E402


class SliceGridError(ValueError):
    """The source cannot be completed without guessing missing physics."""


def _rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    table = read_csv_path(path)
    headers = list(table.header.cells)
    rows = [
        {
            str(key): str(value)
            for key, value in row.items()
            if key is not None and value is not None
        }
        for row in table.dict_rows()
    ]
    return headers, rows


def _column(headers: Iterable[str], aliases: set[str], path: Path) -> str:
    for header in headers:
        if header.strip().casefold() in aliases:
            return header
    raise SliceGridError(f"{path}: missing one of columns {sorted(aliases)}")


def _number(raw: str, *, path: Path, row: int, field: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise SliceGridError(f"{path}:{row}: non-numeric {field}={raw!r}") from exc
    if not math.isfinite(value):
        raise SliceGridError(f"{path}:{row}: non-finite {field}={raw!r}")
    return value


def _slice_axes_and_values(
    path: Path,
) -> tuple[list[float], list[float], list[float], dict[tuple[float, float], float]]:
    headers, rows = _rows(path)
    mach_key = _column(headers, {"mach"}, path)
    alpha_key = _column(headers, {"alpha", "alpha_deg"}, path)
    reynolds_key = _column(headers, {"re", "reynolds", "reynolds_number"}, path)
    ca_key = _column(headers, {"ca"}, path)

    values: dict[tuple[float, float], float] = {}
    reynolds_by_mach: dict[float, float] = {}
    for row_index, row in enumerate(rows, start=2):
        mach = _number(row[mach_key], path=path, row=row_index, field="Mach")
        alpha = _number(row[alpha_key], path=path, row=row_index, field="alpha_deg")
        reynolds = _number(
            row[reynolds_key], path=path, row=row_index, field="Reynolds"
        )
        ca = _number(row[ca_key], path=path, row=row_index, field="CA")
        key = (mach, alpha)
        if key in values:
            raise SliceGridError(f"{path}:{row_index}: duplicate Mach/alpha cell {key}")
        previous_re = reynolds_by_mach.setdefault(mach, reynolds)
        if previous_re != reynolds:
            raise SliceGridError(
                f"{path}:{row_index}: Mach {mach:g} has multiple Reynolds anchors; "
                "this is not a linked slice"
            )
        values[key] = ca

    mach_axis = sorted(reynolds_by_mach)
    alpha_axis = sorted({alpha for _, alpha in values})
    reynolds_axis = sorted(set(reynolds_by_mach.values()))
    expected = len(mach_axis) * len(alpha_axis)
    if len(values) != expected:
        raise SliceGridError(
            f"{path}: incomplete Mach x alpha slice ({len(values)} rows, expected {expected})"
        )
    if len(mach_axis) < 2 or len(alpha_axis) < 2 or len(reynolds_axis) < 2:
        raise SliceGridError(f"{path}: each axis must contain at least two anchors")
    return mach_axis, alpha_axis, reynolds_axis, values


def _two_dimensional_values(
    path: Path, expected_mach: list[float], expected_alpha: list[float]
) -> dict[tuple[float, float], float]:
    headers, rows = _rows(path)
    mach_key = _column(headers, {"mach"}, path)
    alpha_key = _column(headers, {"alpha", "alpha_deg"}, path)
    ca_key = _column(headers, {"ca", "cd"}, path)
    values: dict[tuple[float, float], float] = {}
    for row_index, row in enumerate(rows, start=2):
        key = (
            _number(row[mach_key], path=path, row=row_index, field="Mach"),
            _number(row[alpha_key], path=path, row=row_index, field="alpha_deg"),
        )
        if key in values:
            raise SliceGridError(f"{path}:{row_index}: duplicate Mach/alpha cell {key}")
        values[key] = _number(row[ca_key], path=path, row=row_index, field=ca_key)

    mach_axis = sorted({mach for mach, _ in values})
    alpha_axis = sorted({alpha for _, alpha in values})
    if mach_axis != expected_mach or alpha_axis != expected_alpha:
        raise SliceGridError(
            f"{path}: 2-D axes do not match the Reynolds slice axes"
        )
    if len(values) != len(mach_axis) * len(alpha_axis):
        raise SliceGridError(f"{path}: incomplete Mach x alpha grid")
    return values


def generate_text(slice_path: Path, values_from_2d: Path | None = None) -> str:
    """Return canonical rectangular CSV text for the supplied source(s)."""
    mach_axis, alpha_axis, reynolds_axis, values = _slice_axes_and_values(slice_path)
    if values_from_2d is not None:
        values = _two_dimensional_values(values_from_2d, mach_axis, alpha_axis)

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["Mach", "alpha_deg", "Reynolds", "CA"])
    for mach in mach_axis:
        for alpha in alpha_axis:
            for reynolds in reynolds_axis:
                writer.writerow(
                    [
                        format(mach, ".17g"),
                        format(alpha, ".17g"),
                        format(reynolds, ".17g"),
                        format(values[(mach, alpha)], ".17g"),
                    ]
                )
    return output.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slice_csv", type=Path)
    parser.add_argument("output_csv", type=Path)
    parser.add_argument("--values-from-2d", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    generated = generate_text(args.slice_csv, args.values_from_2d)
    if args.check:
        if not args.output_csv.is_file() or args.output_csv.read_text(encoding="utf-8") != generated:
            print(f"DRIFT: {args.output_csv}")
            return 1
        print(f"OK: {args.output_csv}")
        return 0

    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    args.output_csv.write_text(generated, encoding="utf-8", newline="")
    print(f"wrote {args.output_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
