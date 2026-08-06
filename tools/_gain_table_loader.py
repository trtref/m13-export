#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/_gain_table_loader.py — shared discovery + load for the J-GS.2.4/2.5 gates.

The 4 gain-table CI gates (`check_gain_table_{parity,derived,lipschitz,envelope}.py`)
all need the same scan logic: walk the rocket SSOT, find every
`<rocket_id>/gain_table.json` sidecar, parse it. AGENTS.md Rule #23 forbids
copy-pasting that loop across four files, so the shared helper lives here.

The helper is intentionally tiny + stateless + side-effect-free:
  * pure stdlib (json + pathlib) — no PyYAML import on the hot path
  * `--catalog-root` override (tests point at a tmp_path sandbox)
  * skip-when-absent (no gain tables yet → vacuous pass, Rule #38 honest emptiness)

The two J-GS.2.4 gates (parity + envelope) treat the sidecar as the source of
truth; the J-GS.2.5 gates (derived + lipschitz) re-read the underlying YAML or
aero CSVs themselves.

Used by:
  * tools/check_gain_table_parity.py     (J-GS.2.4)
  * tools/check_gain_table_derived.py    (J-GS.2.5 / Rule #18)
  * tools/check_gain_table_lipschitz.py  (J-GS.2.5)
  * tools/check_gain_table_envelope.py   (J-GS.2.5 / Rule #32)
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG_ROOT = REPO_ROOT / "web" / "public" / "data" / "rocket_models"


@dataclass(frozen=True)
class RocketGainTable:
    """A rocket whose folder carries both rocket_properties.yaml and gain_table.json."""

    rocket_id: str
    rocket_dir: Path
    yaml_path: Path  # <rocket_dir>/rocket_properties.yaml
    sidecar_path: Path  # <rocket_dir>/gain_table.json
    binary_path: Path  # <rocket_dir>/<sidecar.path>  (resolved relative to rocket_dir)


def iter_rockets_with_gain_table(catalog_root: Path) -> Iterator[RocketGainTable]:
    """Yield every rocket under ``catalog_root`` that carries a ``gain_table.json``.

    Sorted by ``rocket_id`` for deterministic output (Rule #20). A rocket with
    no gain_table sidecar is silently skipped — the gates currently treat
    "no rockets to check" as a vacuous pass (Rule #38 honest emptiness).
    """
    if not catalog_root.is_dir():
        return
    for yaml_path in sorted(catalog_root.glob("*/rocket_properties.yaml")):
        rocket_dir = yaml_path.parent
        sidecar = rocket_dir / "gain_table.json"
        if not sidecar.is_file():
            continue
        # The binary path is resolved lazily so the gate can fail loudly if it
        # is missing — we still want to report a rocket whose sidecar exists.
        # `path` defaults to gain_table.bin when the sidecar is malformed; the
        # parity gate is the one that verifies the field shape.
        bin_rel = "gain_table.bin"
        try:
            doc = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            doc = None
        if isinstance(doc, dict):
            cand = doc.get("path")
            if isinstance(cand, str) and cand.strip():
                bin_rel = cand.strip()
        binary_path = (rocket_dir / bin_rel).resolve()
        yield RocketGainTable(
            rocket_id=rocket_dir.name,
            rocket_dir=rocket_dir,
            yaml_path=yaml_path,
            sidecar_path=sidecar,
            binary_path=binary_path,
        )


def load_sidecar(sidecar_path: Path) -> dict[str, Any] | None:
    """Parse the JSON sidecar. Returns ``None`` on parse / IO error.

    The gates surface the failure with full context (rocket id + reason), so
    this helper deliberately swallows the exception type and lets the caller
    decide how to phrase the violation. Rule #13 is honoured at the caller
    (the gates always print *something* for every rocket they touch).
    """
    try:
        doc = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(doc, dict):
        return None
    return doc


__all__ = [
    "DEFAULT_CATALOG_ROOT",
    "REPO_ROOT",
    "RocketGainTable",
    "iter_rockets_with_gain_table",
    "load_sidecar",
]


if __name__ == "__main__":  # pragma: no cover
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog-root",
        type=Path,
        default=DEFAULT_CATALOG_ROOT,
        help="Override the rocket catalog root (defaults to web/public/data/rocket_models).",
    )
    args = parser.parse_args()
    for rocket in iter_rockets_with_gain_table(args.catalog_root.resolve()):
        print(rocket.rocket_id, "->", rocket.sidecar_path.relative_to(REPO_ROOT))
