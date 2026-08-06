#!/usr/bin/env python3
"""Convert Raj v4 2-D aero sections into catalog secondary-aero CSVs.

The legacy ``RAJEH_AERO_S*.dat`` files have implicit axes and named 7x10
sections.  This converter emits either fin force/moment effectiveness (plus
optional hinge moment) or the per-fin deflection-drag table consumed by the
modern runtime.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
from pathlib import Path


ALPHA_OR_DELTA_DEG = (0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0)
MACH = (0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0)
_ARABIC_DECIMAL_SEPARATOR = "\u066b"


def load_sections(path: Path) -> dict[str, tuple[tuple[float, ...], ...]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    sections: dict[str, tuple[tuple[float, ...], ...]] = {}
    index = 0
    while index < len(lines):
        name = lines[index].strip()
        index += 1
        if not name:
            continue
        expected_rows = 5 if name == "CAA" else len(ALPHA_OR_DELTA_DEG)
        rows: list[tuple[float, ...]] = []
        while index < len(lines) and len(rows) < expected_rows:
            raw = lines[index].strip().replace(_ARABIC_DECIMAL_SEPARATOR, ".")
            index += 1
            if not raw:
                continue
            try:
                values = tuple(float(field) for field in raw.split())
            except ValueError as exc:
                raise ValueError(f"{path}:{index}: non-numeric section {name}") from exc
            if len(values) != len(MACH) or not all(math.isfinite(v) for v in values):
                raise ValueError(
                    f"{path}:{index}: section {name} needs {len(MACH)} finite values"
                )
            rows.append(values)
        if len(rows) != expected_rows:
            raise ValueError(f"{path}: truncated section {name}")
        sections[name] = tuple(rows)
    return sections


def _signed_axis() -> tuple[float, ...]:
    return tuple(-value for value in reversed(ALPHA_OR_DELTA_DEG[1:])) + ALPHA_OR_DELTA_DEG


def render_fin_coeffs(
    sections: dict[str, tuple[tuple[float, ...], ...]]
) -> bytes:
    for required in ("CND", "CMD"):
        if required not in sections:
            raise ValueError(f"legacy aero missing {required} section")
    has_hinge = "CH-DEF" in sections
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    header = ["Mach", "delta_deg", "Cnd", "Cmd"]
    if has_hinge:
        header.append("CH_d")
    writer.writerow(header)
    for mach_index, mach in enumerate(MACH):
        for delta in _signed_axis():
            row_index = ALPHA_OR_DELTA_DEG.index(abs(delta))
            sign = -1.0 if delta < 0.0 else 1.0
            row = [
                mach,
                delta,
                sign * sections["CND"][row_index][mach_index],
                sign * sections["CMD"][row_index][mach_index],
            ]
            if has_hinge:
                row.append(sign * sections["CH-DEF"][row_index][mach_index])
            writer.writerow(format(value, ".15g") for value in row)
    return stream.getvalue().encode("utf-8")


def render_fin_drag(
    sections: dict[str, tuple[tuple[float, ...], ...]]
) -> bytes:
    if "CAD" not in sections:
        raise ValueError("legacy aero missing CAD section")
    cad = sections["CAD"]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("Mach", "delta_deg", "Cd_delta"))
    for mach_index, mach in enumerate(MACH):
        zero = cad[0][mach_index]
        for row_index, delta in enumerate(ALPHA_OR_DELTA_DEG):
            # v4 forms total delta-CA then divides it equally across four fins.
            per_fin = (cad[row_index][mach_index] - zero) / 4.0
            writer.writerow(
                format(value, ".15g") for value in (mach, delta, per_fin)
            )
    return stream.getvalue().encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--kind", choices=("fin-coeffs", "fin-drag"), required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()

    sections = load_sections(args.source)
    payload = (
        render_fin_coeffs(sections)
        if args.kind == "fin-coeffs"
        else render_fin_drag(sections)
    )
    digest = hashlib.sha256(payload).hexdigest()
    if args.write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(payload)
        print(f"wrote {args.output} sha256={digest}")
        return 0
    if not args.output.exists() or args.output.read_bytes() != payload:
        print(f"stale or missing {args.output}; expected sha256={digest}")
        return 1
    print(f"ok {args.output} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
