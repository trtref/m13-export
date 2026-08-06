#!/usr/bin/env python3
"""Convert a legacy Raj CA(alpha, Mach, Reynolds) table to catalog CSV.

The v4 files store three axes followed by one ``RE...`` block per Reynolds
station.  Catalog runtime expects the equivalent long-form four-column table.
Negative angles are emitted by even symmetry because the legacy runtime used
``fabs(alpha)`` for axial force.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
from dataclasses import dataclass
from pathlib import Path


_ARABIC_DECIMAL_SEPARATOR = "\u066b"


@dataclass(frozen=True)
class LegacyCaGrid:
    alpha_deg: tuple[float, ...]
    mach: tuple[float, ...]
    reynolds: tuple[float, ...]
    # Indexed [reynolds][alpha][mach], matching the legacy file blocks.
    ca: tuple[tuple[tuple[float, ...], ...], ...]


def _numbers(raw: str, *, path: Path, line_no: int) -> list[float]:
    fields = raw.replace(_ARABIC_DECIMAL_SEPARATOR, ".").split()
    try:
        values = [float(field) for field in fields]
    except ValueError as exc:
        raise ValueError(f"{path}:{line_no}: non-numeric grid row") from exc
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{path}:{line_no}: non-finite grid row")
    return values


def load_legacy_ca_grid(
    path: Path, *, active_re_count: int | None = None
) -> LegacyCaGrid:
    numbered = [
        (line_no, line.strip())
        for line_no, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        )
        if line.strip()
    ]
    if len(numbered) < 5:
        raise ValueError(f"{path}: incomplete CA grid")

    dim_line_no, dim_line = numbered[0]
    dims_float = _numbers(dim_line, path=path, line_no=dim_line_no)
    if len(dims_float) != 3 or any(value != int(value) for value in dims_float):
        raise ValueError(f"{path}:{dim_line_no}: expected three integer dimensions")
    n_alpha, n_mach, n_re = (int(value) for value in dims_float)
    if min(n_alpha, n_mach, n_re) < 2:
        raise ValueError(f"{path}:{dim_line_no}: every grid dimension must be >= 2")

    axes: list[tuple[float, ...]] = []
    for (line_no, raw), expected, name in zip(
        numbered[1:4], (n_alpha, n_mach, n_re), ("alpha", "Mach", "Reynolds")
    ):
        values = _numbers(raw, path=path, line_no=line_no)
        if len(values) != expected:
            raise ValueError(
                f"{path}:{line_no}: {name} axis has {len(values)} values; "
                f"expected {expected}"
            )
        if any(b <= a for a, b in zip(values, values[1:])):
            raise ValueError(f"{path}:{line_no}: {name} axis must be strictly increasing")
        axes.append(tuple(values))

    blocks: list[tuple[tuple[float, ...], ...]] = []
    cursor = 4
    while cursor < len(numbered):
        re_index = len(blocks)
        if re_index >= n_re:
            line_no, _ = numbered[cursor]
            raise ValueError(f"{path}:{line_no}: more Reynolds blocks than declared")
        label_line_no, label = numbered[cursor]
        # Decks label each Reynolds page either by station ("RE1e5", Raj) or by
        # coefficient and station ("CA1.0E+05", mex397).  Both are labels, not
        # data; anything else means the block structure drifted.
        if not label.upper().startswith(("RE", "CA")):
            raise ValueError(
                f"{path}:{label_line_no}: expected Reynolds block label, got {label!r}"
            )
        cursor += 1
        rows: list[tuple[float, ...]] = []
        for _ in range(n_alpha):
            if cursor >= len(numbered):
                raise ValueError(f"{path}: truncated Reynolds block {label}")
            line_no, raw = numbered[cursor]
            values = _numbers(raw, path=path, line_no=line_no)
            if len(values) != n_mach:
                raise ValueError(
                    f"{path}:{line_no}: CA row has {len(values)} values; "
                    f"expected {n_mach}"
                )
            if any(value < 0.0 for value in values):
                raise ValueError(f"{path}:{line_no}: CA must be non-negative")
            rows.append(tuple(values))
            cursor += 1
        blocks.append(tuple(rows))

    available_re_count = len(blocks)
    if available_re_count != n_re:
        if active_re_count is None or active_re_count != available_re_count:
            raise ValueError(
                f"{path}: declares {n_re} Reynolds stations but contains "
                f"{available_re_count} blocks"
            )
    if active_re_count is not None:
        if active_re_count < 2 or active_re_count > available_re_count:
            raise ValueError(
                f"active_re_count must be in [2, {available_re_count}], "
                f"got {active_re_count}"
            )
        available_re_count = active_re_count

    return LegacyCaGrid(
        axes[0], axes[1], axes[2][:available_re_count],
        tuple(blocks[:available_re_count]),
    )


def render_catalog_csv(grid: LegacyCaGrid, *, active_re_count: int | None = None) -> bytes:
    count = len(grid.reynolds) if active_re_count is None else active_re_count
    if count < 2 or count > len(grid.reynolds):
        raise ValueError(
            f"active_re_count must be in [2, {len(grid.reynolds)}], got {count}"
        )

    signed_alpha = tuple(-value for value in reversed(grid.alpha_deg[1:])) + grid.alpha_deg
    alpha_index = {value: index for index, value in enumerate(grid.alpha_deg)}
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("Mach", "alpha_deg", "Reynolds", "CA"))
    for mach_index, mach in enumerate(grid.mach):
        for alpha in signed_alpha:
            source_alpha_index = alpha_index[abs(alpha)]
            for re_index, reynolds in enumerate(grid.reynolds[:count]):
                writer.writerow(
                    (
                        format(mach, ".15g"),
                        format(alpha, ".15g"),
                        format(reynolds, ".15g"),
                        format(grid.ca[re_index][source_alpha_index][mach_index], ".15g"),
                    )
                )
    return stream.getvalue().encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--active-re-count",
        type=int,
        default=None,
        help="Use only the active leading Reynolds stations (legacy S2 uses 7 of 9).",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()

    payload = render_catalog_csv(
        load_legacy_ca_grid(args.source, active_re_count=args.active_re_count),
        active_re_count=args.active_re_count,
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
