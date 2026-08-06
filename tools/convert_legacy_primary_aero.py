#!/usr/bin/env python3
"""Convert a legacy ``RAJEH_AERO_S*.dat`` deck into the catalog primary CSVs.

The legacy deck is a token stream of named 7x10 sections read by
``M273N.CPP::Initilize_sim`` with plain ``fscanf``, so section rows may wrap
across physical lines.  Sections, in file order:

    CMA  CNA  CMQ  CNQ  CMD  CND  CLLP  CAD  [CAA | CH-DEF CB-DEF CH-A CB-A]

Emitted contracts:

``aero_coeffs.csv``    ``Mach,alpha_deg,Ca,Cn,Cm``
``damping_coeffs.csv`` ``Mach,alpha_deg,Cmq,Cnq,Clp``
``launcher_support_caa.csv`` ``Mach,Reynolds_per_m,CAA``

Symmetry follows the executing legacy code, not convention:

* ``Cn``/``Cm`` are ODD in alpha.  ``AERO.CPP`` looks the tables up with the
  signed angle and the deck only stores the non-negative half.
* ``Cmq``/``Cnq``/``Clp`` are EVEN.  ``AERO.CPP`` looks them up through
  ``fabs(alfa)``, so the mirrored half repeats verbatim.
* ``Ca`` is EVEN, from the ``CAD`` section (legacy ``catotal*``).  Note that
  the legacy axial FORCE is taken from the Reynolds-aware 3-D grids
  (``interpol3cm``/``interpol3cw``, AERO.CPP:649-702); ``catotal*`` is used
  there only to build ``cadelta*`` for per-fin deflection drag.  The column is
  therefore the vehicle axial coefficient at zero deflection and the runtime's
  authoritative axial source stays ``ca_3d_coeffs_motor_{on,off}.csv``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
import re
from pathlib import Path

ALPHA_DEG = (0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0)
MACH = (0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0)
CAA_REYNOLDS_PER_M = (1e5, 5e5, 1e6, 3e6, 5e6)
_ARABIC_DECIMAL_SEPARATOR = "\u066b"
_NUMBER = re.compile(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")
# CAA is a CA(Reynolds, Mach) surface, not an alpha sweep: AERO.CPP:247 names
# its row axis ``angle_t`` but fills it with Reynolds stations.
_SECTION_ROWS = {"CAA": 5}


def load_sections(path: Path) -> dict[str, tuple[tuple[float, ...], ...]]:
    """Parse the deck the way ``fscanf`` does: as a whitespace token stream."""
    text = path.read_text(encoding="utf-8", errors="strict")
    tokens = text.replace(_ARABIC_DECIMAL_SEPARATOR, ".").split()
    sections: dict[str, tuple[tuple[float, ...], ...]] = {}
    index = 0
    while index < len(tokens):
        name = tokens[index]
        index += 1
        if _NUMBER.match(name):
            raise ValueError(f"{path}: expected a section label, got {name!r}")
        rows_wanted = _SECTION_ROWS.get(name, len(ALPHA_DEG))
        rows: list[tuple[float, ...]] = []
        for row in range(rows_wanted):
            if index + len(MACH) > len(tokens):
                raise ValueError(f"{path}: truncated section {name} at row {row}")
            values = tuple(float(token) for token in tokens[index : index + len(MACH)])
            if not all(math.isfinite(value) for value in values):
                raise ValueError(f"{path}: section {name} row {row} is not finite")
            rows.append(values)
            index += len(MACH)
        if name in sections:
            raise ValueError(f"{path}: duplicate section {name}")
        sections[name] = tuple(rows)
    return sections


def _signed_alpha_axis() -> tuple[float, ...]:
    return tuple(-value for value in reversed(ALPHA_DEG[1:])) + ALPHA_DEG


def _require(sections: dict[str, tuple[tuple[float, ...], ...]], *names: str) -> None:
    missing = [name for name in names if name not in sections]
    if missing:
        raise ValueError(f"legacy deck missing section(s): {', '.join(missing)}")


# The shipped catalog writes the Mach/alpha axes with Python float repr
# (``2.0``, ``-20.0``) and the coefficients with the shortest exact form.
def _axis(value: float) -> str:
    return str(float(value))


def _coeff(value: float) -> str:
    return format(value, ".15g")


def render_primary(sections: dict[str, tuple[tuple[float, ...], ...]]) -> bytes:
    _require(sections, "CMA", "CNA", "CAD")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("Mach", "alpha_deg", "Ca", "Cn", "Cm"))
    for mach_index, mach in enumerate(MACH):
        for alpha in _signed_alpha_axis():
            row_index = ALPHA_DEG.index(abs(alpha))
            odd = -1.0 if alpha < 0.0 else 1.0
            writer.writerow(
                (
                    _axis(mach),
                    _axis(alpha),
                    _coeff(sections["CAD"][row_index][mach_index]),
                    _coeff(odd * sections["CNA"][row_index][mach_index]),
                    _coeff(odd * sections["CMA"][row_index][mach_index]),
                )
            )
    return stream.getvalue().encode("utf-8")


def render_damping(sections: dict[str, tuple[tuple[float, ...], ...]]) -> bytes:
    _require(sections, "CMQ", "CNQ", "CLLP")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("Mach", "alpha_deg", "Cmq", "Cnq", "Clp"))
    for mach_index, mach in enumerate(MACH):
        for alpha in _signed_alpha_axis():
            row_index = ALPHA_DEG.index(abs(alpha))
            writer.writerow(
                (
                    _axis(mach),
                    _axis(alpha),
                    _coeff(sections["CMQ"][row_index][mach_index]),
                    _coeff(sections["CNQ"][row_index][mach_index]),
                    _coeff(sections["CLLP"][row_index][mach_index]),
                )
            )
    return stream.getvalue().encode("utf-8")


def render_launcher_support_caa(
    sections: dict[str, tuple[tuple[float, ...], ...]]
) -> bytes:
    _require(sections, "CAA")
    caa = sections["CAA"]
    if len(caa) != len(CAA_REYNOLDS_PER_M):
        raise ValueError(
            "legacy CAA section row count does not match recovered "
            "launcher-support Reynolds axis"
        )
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("Mach", "Reynolds_per_m", "CAA"))
    for reynolds_index, reynolds in enumerate(CAA_REYNOLDS_PER_M):
        for mach_index, mach in enumerate(MACH):
            writer.writerow(
                (
                    _axis(mach),
                    _axis(reynolds),
                    _coeff(caa[reynolds_index][mach_index]),
                )
            )
    return stream.getvalue().encode("utf-8")


RENDERERS = {
    "primary": render_primary,
    "damping": render_damping,
    "launcher-support-caa": render_launcher_support_caa,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--kind", choices=tuple(RENDERERS), required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    payload = RENDERERS[args.kind](load_sections(args.source))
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
