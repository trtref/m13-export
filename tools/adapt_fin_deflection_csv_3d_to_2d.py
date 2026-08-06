#!/usr/bin/env python3
"""H3 fin-deflection CSV adapter — 3-D/heterogeneous → canonical 2-D.

J-GS.5.4 (H3 CSV-schema followup) adapter used to migrate legacy
``fin_deflection_coeffs.csv`` tables into the canonical 4-column
"Mach,delta_deg,Cnd,Cmd" shape consumed by the design tool. It mirrors
the schema-tolerant parser in ``m13_py.server.presets._load_fin_deflection_coeffs_csv``
without fabricating new data:

* 3-D tables ``(Mach,alpha_deg,delta_deg,Cn,Cm,...)`` are collapsed to
  2-D by **averaging across alpha** for each ``(Mach,delta)`` pair.
* 2-D tables ``(Mach,delta_deg,Cn,Cm)`` with symmetric ±|delta| rows are
  folded to +|delta| only by averaging the ± rows.
* Already-canonical 2-D tables with only +delta rows pass through.

The adapter is intentionally small and side-effect free so it can be
unit-tested in isolation. The CLI wrapper simply wires ``convert_csv``
into a one-shot "read → adapt → write" flow.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import fmean
from typing import Any, Dict, Iterable, List, Sequence, Tuple

import sys

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.csv_table import read_csv_path  # noqa: E402

# ---------------------------------------------------------------------------
# Header classification
# ---------------------------------------------------------------------------


# Column aliases kept in sync with `presets._load_fin_deflection_coeffs_csv`.
_DELTA_COLUMN_ALIASES = ("delta_deg", "def_deg", "def_pitch")
_CND_COLUMN_ALIASES = ("cnd", "cn_d", "cn_delta")
_CMD_COLUMN_ALIASES = ("cmd", "cm_d", "cm_delta")


def _classify_source(header: Sequence[str]) -> Tuple[str, Dict[str, int]]:
    """Classify a fin-deflection CSV header.

    Returns (schema, idx) where:
      * schema ∈ {"3d", "2d_canonical"}
      * idx maps semantic names (mach/alpha/delta/cn/cm) → column indices.

    Raises ValueError("unrecognised header ...") on unknown shapes
    (Rule #13: fail loud so callers cannot silently mis-read columns).
    """

    if len(header) < 4:
        raise ValueError(f"unrecognised header (too few columns): {header}")

    lower = [h.lower() for h in header]

    try:
        mach_idx = lower.index("mach")
    except ValueError as exc:
        raise ValueError(f"unrecognised header (missing Mach): {header}") from exc

    alpha_idx = lower.index("alpha_deg") if "alpha_deg" in lower else None

    delta_idx = None
    for alias in _DELTA_COLUMN_ALIASES:
        if alias in lower:
            delta_idx = lower.index(alias)
            break

    cnd_idx = next((lower.index(a) for a in _CND_COLUMN_ALIASES if a in lower), None)
    cmd_idx = next((lower.index(a) for a in _CMD_COLUMN_ALIASES if a in lower), None)

    # 3-D: Mach, alpha_deg, delta, Cn, Cm (+ optional extras).
    if (
        alpha_idx is not None
        and delta_idx is not None
        and cnd_idx is not None
        and cmd_idx is not None
        and len(header) >= 5
    ):
        return "3d", {
            "mach": mach_idx,
            "alpha": alpha_idx,
            "delta": delta_idx,
            "cn": cnd_idx,
            "cm": cmd_idx,
        }

    # 2-D canonical: Mach, delta_deg, Cnd, Cmd (no alpha column).
    if (
        alpha_idx is None
        and delta_idx is not None
        and cnd_idx is not None
        and cmd_idx is not None
        and len(header) == 4
        and header[0] == "Mach"
        and header[1] == "delta_deg"
    ):
        return "2d_canonical", {
            "mach": mach_idx,
            "delta": delta_idx,
            "cn": cnd_idx,
            "cm": cmd_idx,
        }

    raise ValueError(f"unrecognised header {header!r}")


# ---------------------------------------------------------------------------
# Symmetry + collapse helpers
# ---------------------------------------------------------------------------


def _detect_symmetric_2d(rows: Sequence[Tuple[float, float, float, float]]) -> bool:
    """Return True when rows contain ±delta pairs for every |delta| > 0.

    Used to decide whether a 2-D table should be folded to +|delta| only.
    """

    sign_map: Dict[Tuple[float, float], set[int]] = {}
    for mach, delta, _cn, _cm in rows:
        key = (mach, abs(delta))
        s = sign_map.setdefault(key, set())
        if delta > 0:
            s.add(+1)
        elif delta < 0:
            s.add(-1)

    # Consider only non-zero deltas; require both signs for symmetry.
    non_zero = [v for (m, d), v in sign_map.items() if d > 0]
    if not non_zero:
        return False
    return all({-1, +1}.issubset(v) for v in non_zero)


def _collapse_3d_to_2d(
    rows_3d: Sequence[Tuple[float, float, float, float, float]]
) -> List[Tuple[float, float, float, float]]:
    """Mean CN/CM over alpha for each (Mach,delta) pair.

    Raises ValueError("non-rectangular Mach×delta grid") when the Mach×delta
    grid is incomplete (Rule #13).
    """

    buckets: Dict[Tuple[float, float], List[Tuple[float, float]]] = defaultdict(list)
    mach_axis: set[float] = set()
    delta_axis: set[float] = set()

    for mach, _alpha, delta, cn, cm in rows_3d:
        key = (mach, delta)
        buckets[key].append((cn, cm))
        mach_axis.add(mach)
        delta_axis.add(delta)

    if mach_axis and delta_axis:
        expected = len(mach_axis) * len(delta_axis)
        if len(buckets) != expected:
            raise ValueError("non-rectangular Mach×delta grid")

    out: List[Tuple[float, float, float, float]] = []
    for mach in sorted(mach_axis):
        for delta in sorted(delta_axis):
            vals = buckets[(mach, delta)]
            cns = [cn for (cn, _cm) in vals]
            cms = [cm for (_cn, cm) in vals]
            out.append((mach, delta, fmean(cns), fmean(cms)))
    return out


def _fold_2d_symmetric_to_positive(
    rows_2d: Sequence[Tuple[float, float, float, float]]
) -> List[Tuple[float, float, float, float]]:
    """Fold ±delta rows into +|delta| by averaging Cn/Cm."""

    buckets: Dict[Tuple[float, float], List[Tuple[float, float]]] = defaultdict(list)
    for mach, delta, cn, cm in rows_2d:
        key = (mach, abs(delta))
        buckets[key].append((cn, cm))

    out: List[Tuple[float, float, float, float]] = []
    for (mach, delta_abs), vals in sorted(buckets.items()):
        cns = [cn for (cn, _cm) in vals]
        cms = [cm for (_cn, cm) in vals]
        out.append((mach, delta_abs, fmean(cns), fmean(cms)))
    return out


# ---------------------------------------------------------------------------
# CSV adapter
# ---------------------------------------------------------------------------


def _read_non_comment_lines(csv_path: Path) -> List[str]:
    table = read_csv_path(csv_path)
    return [
        ",".join(table.header.cells),
        *[",".join(record.cells) for record in table.rows],
    ]


def convert_csv(csv_path: Path) -> Tuple[List[Tuple[float, float, float, float]], str]:
    """Adapt a fin-deflection CSV into canonical 2-D rows.

    Returns ``(rows, method_tag)`` where ``rows`` is a list of
    ``(Mach,delta_deg,Cnd,Cmd)`` tuples and ``method_tag`` documents the
    chosen adaptation path ("passthrough_2d", "alpha_mean_over_3d",
    or "symmetric_fold_2d").
    """

    if not csv_path.exists():
        raise FileNotFoundError(csv_path)

    lines = _read_non_comment_lines(csv_path)
    header = [h.strip() for h in lines[0].split(",")]
    schema, idx = _classify_source(header)

    data_lines = lines[1:]
    rows: List[Tuple[float, float, float, float]] = []

    if schema == "3d":
        rows_3d: List[Tuple[float, float, float, float, float]] = []
        max_idx = max(idx.values())
        for i, ln in enumerate(data_lines, start=2):
            parts = [p.strip() for p in ln.split(",")]
            if len(parts) <= max_idx:
                raise ValueError(f"{csv_path}:{i}: short row {ln!r}")
            try:
                mach = float(parts[idx["mach"]])
                alpha = float(parts[idx["alpha"]])
                delta = float(parts[idx["delta"]])
                cn = float(parts[idx["cn"]])
                cm = float(parts[idx["cm"]])
            except ValueError as exc:
                raise ValueError(
                    f"{csv_path}:{i}: non-numeric row {ln!r}: {exc}"
                ) from exc
            rows_3d.append((mach, alpha, delta, cn, cm))
        rows = _collapse_3d_to_2d(rows_3d)
        return rows, "alpha_mean_over_3d"

    # 2-D canonical path.
    assert schema == "2d_canonical"
    max_idx = max(idx.values())
    for i, ln in enumerate(data_lines, start=2):
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) <= max_idx:
            raise ValueError(f"{csv_path}:{i}: short row {ln!r}")
        try:
            mach = float(parts[idx["mach"]])
            delta = float(parts[idx["delta"]])
            cn = float(parts[idx["cn"]])
            cm = float(parts[idx["cm"]])
        except ValueError as exc:
            raise ValueError(
                f"{csv_path}:{i}: non-numeric row {ln!r}: {exc}"
            ) from exc
        rows.append((mach, delta, cn, cm))

    method = "passthrough_2d"
    if _detect_symmetric_2d(rows):
        rows = _fold_2d_symmetric_to_positive(rows)
        method = "symmetric_fold_2d"
    return rows, method


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------


def _format_canonical_csv(
    rocket_id: str,
    source_basename: str,
    method_tag: str,
    rows: Sequence[Tuple[float, float, float, float]],
) -> str:
    """Render a canonical 2-D CSV with provenance comments.

    Header is always exactly ``Mach,delta_deg,Cnd,Cmd`` so the strict
    parser path in ``_load_fin_deflection_coeffs_csv`` accepts it.
    """

    lines: List[str] = []
    ts = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines.append(f"# fin_deflection_coeffs for {rocket_id}")
    lines.append(f"# source: {source_basename}")
    lines.append(f"# method: {method_tag}")
    lines.append(f"# generated: {ts}")
    lines.append("")
    lines.append("Mach,delta_deg,Cnd,Cmd")
    for mach, delta, cn, cm in rows:
        lines.append(f"{mach},{delta},{cn},{cm}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("rocket_id", help="rocket identifier for provenance comments")
    p.add_argument("input", help="path to source fin_deflection CSV")
    p.add_argument("output", help="path to write canonical 2-D CSV")
    return p


def main(argv: List[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    in_path = Path(args.input)
    out_path = Path(args.output)

    rows, method = convert_csv(in_path)
    text = _format_canonical_csv(
        rocket_id=args.rocket_id,
        source_basename=in_path.name,
        method_tag=method,
        rows=rows,
    )
    out_path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
