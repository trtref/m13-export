#!/usr/bin/env python3
"""Convert a Raj v4 ``cllda`` grid to canonical catalog ``Cll_body``.

The source files store the intermediate coefficient used by the recovered
equation ``cll = -cllda + cllp*p*ddv``.  The modern roll-table contract accepts
only the final physical body-axis coefficient, so this importer applies that
single leading negation while producing the catalog CSV.  Runtime code never
selects or guesses source-table semantics.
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
class LegacyRollGrid:
    alpha_deg: tuple[float, ...]
    mach: tuple[float, ...]
    def_roll_deg: tuple[float, ...]
    # Indexed [deflection][alpha][mach], matching the legacy ROLL blocks.
    cllda: tuple[tuple[tuple[float, ...], ...], ...]
    normalized_arabic_decimal_tokens: int = 0


def normalize_arabic_decimal_tokens(raw: str) -> tuple[str, int]:
    """Return an ASCII-decimal copy and the number of repaired lexemes.

    The legacy C ``fscanf(\"%f\")`` reader does not accept U+066B in the
    active C locale.  Normalization therefore changes what the archived
    executable can consume and must be an explicit, provenance-bearing
    operation rather than a silent parser convenience.
    """

    count = raw.count(_ARABIC_DECIMAL_SEPARATOR)
    return raw.replace(_ARABIC_DECIMAL_SEPARATOR, "."), count


def _numbers(raw: str, *, path: Path, line_no: int) -> list[float]:
    fields = raw.split()
    try:
        values = [float(field) for field in fields]
    except ValueError as exc:
        raise ValueError(f"{path}:{line_no}: non-numeric roll-grid row") from exc
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{path}:{line_no}: non-finite roll-grid row")
    return values


def load_legacy_roll_grid(
    path: Path,
    *,
    normalize_arabic_decimal: bool = False,
) -> LegacyRollGrid:
    source_text = path.read_text(encoding="utf-8")
    normalized_text, normalization_count = normalize_arabic_decimal_tokens(
        source_text
    )
    if normalization_count and not normalize_arabic_decimal:
        raise ValueError(
            f"{path}: contains {normalization_count} U+066B Arabic decimal "
            "separators; pass normalize_arabic_decimal=True (CLI: "
            "--normalize-arabic-decimal) and retain that transformation in "
            "the comparison provenance"
        )
    parsed_text = normalized_text if normalize_arabic_decimal else source_text
    numbered = [
        (line_no, line.strip())
        for line_no, line in enumerate(
            parsed_text.splitlines(), 1
        )
        if line.strip()
    ]
    if len(numbered) < 5:
        raise ValueError(f"{path}: incomplete roll grid")

    dim_line_no, dim_line = numbered[0]
    dims_raw = _numbers(dim_line, path=path, line_no=dim_line_no)
    if len(dims_raw) != 3 or any(value != int(value) for value in dims_raw):
        raise ValueError(f"{path}:{dim_line_no}: expected three integer dimensions")
    n_alpha, n_mach, n_def = (int(value) for value in dims_raw)
    if min(n_alpha, n_mach, n_def) < 2:
        raise ValueError(f"{path}:{dim_line_no}: every grid dimension must be >= 2")

    axes: list[tuple[float, ...]] = []
    for (line_no, raw), expected, name in zip(
        numbered[1:4],
        (n_alpha, n_mach, n_def),
        ("alpha", "Mach", "def_roll"),
    ):
        values = _numbers(raw, path=path, line_no=line_no)
        if len(values) != expected:
            raise ValueError(
                f"{path}:{line_no}: {name} axis has {len(values)} values; "
                f"expected {expected}"
            )
        if any(b <= a for a, b in zip(values, values[1:])):
            raise ValueError(f"{path}:{line_no}: {name} axis must be increasing")
        axes.append(tuple(values))

    blocks: list[tuple[tuple[float, ...], ...]] = []
    cursor = 4
    for block_index in range(n_def):
        if cursor >= len(numbered):
            raise ValueError(f"{path}: missing ROLL block {block_index}")
        label_line_no, label = numbered[cursor]
        if not label.upper().startswith("ROLL"):
            raise ValueError(
                f"{path}:{label_line_no}: expected ROLL label, got {label!r}"
            )
        cursor += 1
        rows: list[tuple[float, ...]] = []
        for _ in range(n_alpha):
            if cursor >= len(numbered):
                raise ValueError(f"{path}: truncated ROLL block {label}")
            line_no, raw = numbered[cursor]
            values = _numbers(raw, path=path, line_no=line_no)
            if len(values) != n_mach:
                raise ValueError(
                    f"{path}:{line_no}: cllda row has {len(values)} values; "
                    f"expected {n_mach}"
                )
            rows.append(tuple(values))
            cursor += 1
        blocks.append(tuple(rows))

    if cursor != len(numbered):
        line_no, _ = numbered[cursor]
        raise ValueError(f"{path}:{line_no}: trailing data after roll grid")

    return LegacyRollGrid(
        alpha_deg=axes[0],
        mach=axes[1],
        def_roll_deg=axes[2],
        cllda=tuple(blocks),
        normalized_arabic_decimal_tokens=(
            normalization_count if normalize_arabic_decimal else 0
        ),
    )


def render_catalog_csv(
    grid: LegacyRollGrid,
    *,
    minimum_mach: float | None = None,
) -> bytes:
    """Render the canonical physical table, applying ``Cll_body=-cllda``."""

    if minimum_mach is not None:
        if not math.isfinite(minimum_mach):
            raise ValueError("minimum_mach must be finite")
        if not any(math.isclose(value, minimum_mach) for value in grid.mach):
            raise ValueError(
                f"minimum_mach={minimum_mach:g} is not an authored Mach axis"
            )
    mach_indices = [
        index
        for index, value in enumerate(grid.mach)
        if minimum_mach is None or value >= minimum_mach
    ]
    if len(mach_indices) < 2:
        raise ValueError("minimum_mach leaves fewer than two Mach stations")

    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("Mach", "alpha_deg", "def_roll", "Cll_body"))
    for mach_index in mach_indices:
        mach = grid.mach[mach_index]
        for alpha_index, alpha in enumerate(grid.alpha_deg):
            for def_index, deflection in enumerate(grid.def_roll_deg):
                source_cllda = grid.cllda[def_index][alpha_index][mach_index]
                cll_body = -source_cllda if source_cllda != 0.0 else 0.0
                writer.writerow(
                    format(value, ".15g")
                    for value in (mach, alpha, deflection, cll_body)
                )
    return stream.getvalue().encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--normalize-arabic-decimal",
        action="store_true",
        help=(
            "explicitly repair U+066B numeric tokens in a temporary/design "
            "conversion and record the count in stdout"
        ),
    )
    parser.add_argument(
        "--minimum-mach",
        type=float,
        default=None,
        help=(
            "omit authored but runtime-unreachable lower Mach stations; the "
            "value must be one of the source axes"
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()

    grid = load_legacy_roll_grid(
        args.source,
        normalize_arabic_decimal=args.normalize_arabic_decimal,
    )
    payload = render_catalog_csv(grid, minimum_mach=args.minimum_mach)
    digest = hashlib.sha256(payload).hexdigest()
    normalization = (
        f" normalized_u066b={grid.normalized_arabic_decimal_tokens}"
    )
    if args.write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(payload)
        print(f"wrote {args.output} sha256={digest}{normalization}")
        return 0
    if not args.output.exists() or args.output.read_bytes() != payload:
        print(f"stale or missing {args.output}; expected sha256={digest}")
        return 1
    print(f"ok {args.output} sha256={digest}{normalization}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
