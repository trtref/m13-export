#!/usr/bin/env python3
"""Import JEH ANSYS fin-deflection drag as the runtime per-fin increment.

The runtime sums ``Cd_delta`` once for each of the four commanded fins.  The
ANSYS workbooks instead report whole-vehicle axial drag, so the deterministic
conversion is::

    Cd_delta_per_fin = (CAD(delta) - CAD(0)) / 4

Stage 2 contains an explicit motor-off ``Cad_of`` matrix, including its
zero-deflection row.  Stage 1 contains the deflected CFD runs in the detailed
sheet but omits a zero-deflection row there; its already-promoted static
``aero_coeffs.csv`` alpha=0 row is therefore the declared baseline.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
from pathlib import Path

from openpyxl import load_workbook


class AnsysFinDragError(ValueError):
    """The source does not satisfy the declared ANSYS fin-drag layout."""


_DELTA_AXIS = (0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0)
_DEFLECTED_DELTA_AXIS = set(_DELTA_AXIS[1:])


def _number(value: object, *, location: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AnsysFinDragError(f"{location}: expected numeric value, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise AnsysFinDragError(f"{location}: non-finite value {value!r}")
    return result


def _read_static_baseline(path: Path) -> dict[float, float]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"Mach", "alpha_deg", "Cd"}
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise AnsysFinDragError(
                f"{path}: expected columns {sorted(required)}, got {reader.fieldnames!r}"
            )
        baseline: dict[float, float] = {}
        for line, row in enumerate(reader, start=2):
            mach = _number(float(row["Mach"]), location=f"{path}:{line}:Mach")
            alpha = _number(
                float(row["alpha_deg"]), location=f"{path}:{line}:alpha_deg"
            )
            if alpha != 0.0:
                continue
            if mach in baseline:
                raise AnsysFinDragError(f"{path}:{line}: duplicate Mach {mach:g}")
            baseline[mach] = _number(
                float(row["Cd"]), location=f"{path}:{line}:Cd"
            )
    if len(baseline) < 2:
        raise AnsysFinDragError(f"{path}: missing alpha=0 static drag baseline")
    return baseline


def _explicit_cad_off(
    workbook_path: Path,
) -> list[tuple[float, float, float]] | None:
    workbook = load_workbook(workbook_path, data_only=True, read_only=False)
    sheet = workbook.worksheets[0]
    label_cell = None
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.strip() == "Cad_of":
                label_cell = cell
                break
        if label_cell is not None:
            break
    if label_cell is None:
        return None

    mach_axis: list[float] = []
    column = label_cell.column + 1
    while sheet.cell(label_cell.row, column).value is not None:
        mach_axis.append(
            _number(
                sheet.cell(label_cell.row, column).value,
                location=f"{workbook_path}:{sheet.title}!{sheet.cell(label_cell.row, column).coordinate}",
            )
        )
        column += 1
    if len(mach_axis) < 2 or mach_axis != sorted(set(mach_axis)):
        raise AnsysFinDragError(f"{workbook_path}: invalid Cad_of Mach axis")

    result: list[tuple[float, float, float]] = []
    deltas: list[float] = []
    for offset in range(1, len(_DELTA_AXIS) + 1):
        row = label_cell.row + offset
        delta = _number(
            sheet.cell(row, label_cell.column).value,
            location=f"{workbook_path}:{sheet.title}!{sheet.cell(row, label_cell.column).coordinate}",
        )
        deltas.append(delta)
        for mach_index, mach in enumerate(mach_axis):
            cell = sheet.cell(row, label_cell.column + 1 + mach_index)
            result.append(
                (
                    mach,
                    delta,
                    _number(
                        cell.value,
                        location=f"{workbook_path}:{sheet.title}!{cell.coordinate}",
                    ),
                )
            )
    if tuple(deltas) != _DELTA_AXIS:
        raise AnsysFinDragError(
            f"{workbook_path}: Cad_of delta axis {deltas!r} != {_DELTA_AXIS!r}"
        )
    return result


def _detailed_with_static_baseline(
    workbook_path: Path, baseline_path: Path
) -> list[tuple[float, float, float]]:
    workbook = load_workbook(workbook_path, data_only=True, read_only=False)
    if len(workbook.worksheets) < 2:
        raise AnsysFinDragError(f"{workbook_path}: missing detailed CFD sheet")
    sheet = workbook.worksheets[1]
    values: dict[tuple[float, float], float] = {}
    for row in range(1, sheet.max_row + 1):
        mach_raw = sheet.cell(row, 10).value
        alpha_raw = sheet.cell(row, 11).value
        delta_raw = sheet.cell(row, 15).value
        if not isinstance(mach_raw, (int, float)):
            continue
        if alpha_raw != 0 or not isinstance(delta_raw, (int, float)):
            continue
        delta = float(delta_raw)
        if delta not in _DEFLECTED_DELTA_AXIS:
            continue
        mach = _number(
            mach_raw, location=f"{workbook_path}:{sheet.title}!J{row}"
        )
        key = (mach, delta)
        if key in values:
            raise AnsysFinDragError(
                f"{workbook_path}:{sheet.title}!O{row}: duplicate Mach/delta {key}"
            )
        values[key] = _number(
            sheet.cell(row, 5).value,
            location=f"{workbook_path}:{sheet.title}!E{row}",
        )

    baseline = _read_static_baseline(baseline_path)
    mach_axis = sorted(baseline)
    expected = {
        (mach, delta) for mach in mach_axis for delta in _DEFLECTED_DELTA_AXIS
    }
    if set(values) != expected:
        missing = sorted(expected - set(values))
        extra = sorted(set(values) - expected)
        raise AnsysFinDragError(
            f"{workbook_path}: incomplete detailed deflection grid; "
            f"missing={missing!r}, extra={extra!r}"
        )
    return [
        (mach, delta, baseline[mach] if delta == 0.0 else values[(mach, delta)])
        for mach in mach_axis
        for delta in _DELTA_AXIS
    ]


def read_total_drag(
    workbook_path: Path, baseline_path: Path
) -> list[tuple[float, float, float]]:
    """Return whole-vehicle ``(Mach, delta_deg, Cd_total)`` source rows."""
    explicit = _explicit_cad_off(workbook_path)
    if explicit is not None:
        return explicit
    return _detailed_with_static_baseline(workbook_path, baseline_path)


def _csv_text(
    header: tuple[str, str, str], rows: list[tuple[float, float, float]]
) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(format(value, ".15g") for value in row)
    return output.getvalue()


def source_text(workbook_path: Path, baseline_path: Path) -> str:
    return _csv_text(
        ("Mach", "delta_deg", "Cd_total"),
        read_total_drag(workbook_path, baseline_path),
    )


def read_source_csv(path: Path) -> list[tuple[float, float, float]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != ["Mach", "delta_deg", "Cd_total"]:
            raise AnsysFinDragError(f"{path}: unexpected header {reader.fieldnames!r}")
        rows = [
            tuple(
                _number(float(row[key]), location=f"{path}:{line}:{key}")
                for key in reader.fieldnames
            )
            for line, row in enumerate(reader, start=2)
        ]
    return rows


def runtime_text_from_rows(rows: list[tuple[float, float, float]]) -> str:
    values = {(mach, delta): total for mach, delta, total in rows}
    mach_axis = sorted({mach for mach, _, _ in rows})
    delta_axis = sorted({delta for _, delta, _ in rows})
    if tuple(delta_axis) != _DELTA_AXIS:
        raise AnsysFinDragError(
            f"source delta axis {delta_axis!r} != {_DELTA_AXIS!r}"
        )
    expected = {(mach, delta) for mach in mach_axis for delta in delta_axis}
    if len(mach_axis) < 2 or set(values) != expected:
        raise AnsysFinDragError("source CSV is not a complete rectangular grid")
    runtime = [
        (mach, delta, (values[(mach, delta)] - values[(mach, 0.0)]) / 4.0)
        for mach in mach_axis
        for delta in delta_axis
    ]
    return _csv_text(("Mach", "delta_deg", "Cd_delta"), runtime)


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
    parser.add_argument("baseline_aero_csv", type=Path)
    parser.add_argument("source_csv", type=Path)
    parser.add_argument("runtime_csv", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    source = source_text(args.workbook, args.baseline_aero_csv)
    runtime = runtime_text_from_rows(read_total_drag(args.workbook, args.baseline_aero_csv))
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
