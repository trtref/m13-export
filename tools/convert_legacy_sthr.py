#!/usr/bin/env python3
"""Convert a legacy STHR table into the catalog thrust CSV contract.

The legacy Raj format stores ordinary ``time thrust`` samples followed by a
burn-time row and a final ``0 total_impulse_kgf_s`` metadata row.  Its runtime
integrated ``thrust_N / 9.81`` and used the metadata impulse to interpolate
mass, so the generated ``mass_flow_kg_s`` preserves that same law.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
from dataclasses import dataclass
from pathlib import Path


LEGACY_GRAVITY_M_S2 = 9.81


@dataclass(frozen=True)
class LegacySthr:
    samples: tuple[tuple[float, float], ...]
    burn_time_s: float
    total_impulse_kgf_s: float


def load_legacy_sthr(path: Path) -> LegacySthr:
    rows: list[tuple[float, float]] = []
    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = raw_line.split()
        if not fields:
            continue
        if len(fields) != 2:
            raise ValueError(f"{path}:{line_no}: expected 2 columns, got {len(fields)}")
        try:
            time_s, value = (float(field) for field in fields)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_no}: non-numeric STHR row") from exc
        if not math.isfinite(time_s) or not math.isfinite(value):
            raise ValueError(f"{path}:{line_no}: non-finite STHR row")
        rows.append((time_s, value))

    if len(rows) < 4:
        raise ValueError(f"{path}: expected curve rows plus metadata")
    burn_time_s, endpoint_thrust_n = rows[-2]
    impulse_tag, total_impulse_kgf_s = rows[-1]
    samples = rows[:-1]
    if impulse_tag != 0.0:
        raise ValueError(f"{path}: final metadata row must start with 0")
    if burn_time_s <= 0.0 or total_impulse_kgf_s <= 0.0:
        raise ValueError(f"{path}: burn time and total impulse must be positive")
    if samples[-1] != (burn_time_s, endpoint_thrust_n):
        raise AssertionError("legacy endpoint parsing drift")
    if samples[0][0] != 0.0:
        raise ValueError(f"{path}: first curve time must be zero")
    if any(b[0] <= a[0] for a, b in zip(samples, samples[1:])):
        raise ValueError(f"{path}: curve times must be strictly increasing")
    if any(thrust_n < 0.0 for _, thrust_n in samples):
        raise ValueError(f"{path}: thrust must be non-negative")
    return LegacySthr(tuple(samples), burn_time_s, total_impulse_kgf_s)


def render_catalog_csv(table: LegacySthr, consumed_mass_kg: float) -> bytes:
    if not math.isfinite(consumed_mass_kg) or consumed_mass_kg <= 0.0:
        raise ValueError("consumed_mass_kg must be finite and positive")
    impulse_n_s = table.total_impulse_kgf_s * LEGACY_GRAVITY_M_S2
    mass_per_impulse = consumed_mass_kg / impulse_n_s
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("time_s", "thrust_N", "mass_flow_kg_s"))
    for time_s, thrust_n in table.samples:
        writer.writerow(
            (
                format(time_s, ".15g"),
                format(thrust_n, ".15g"),
                format(thrust_n * mass_per_impulse, ".17g"),
            )
        )
    return stream.getvalue().encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--consumed-mass-kg", required=True, type=float)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()

    payload = render_catalog_csv(load_legacy_sthr(args.source), args.consumed_mass_kg)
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
