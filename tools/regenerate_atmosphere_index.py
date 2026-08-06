#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/regenerate_atmosphere_index.py — atmosphere profile manifest + seal gate.

J-ENV-MSIS · Phase 1. Scans every profile folder under
``web/public/data/atmosphere_profiles/`` and emits a deterministic ``index.json``
manifest that the Vue picker + the FastAPI profile loader both consume. Modelled
on ``tools/regenerate_index_json.py`` (Rule #23 — same skeleton, same --check/
--write contract).

Beyond mirroring the folders, this gate is the **last line of defense** for the
frozen-SSOT contract (plan §D1/§D6, Rule #67/#68):

  1. Schema  — every profile has ``atmosphere_table.csv`` (with the frozen column
               header) + ``provenance.yaml`` (with the required keys).
  2. Seal    — the SHA-256 of the CSV bytes MUST equal the ``sha256`` field in the
               profile's provenance.yaml. A tampered/edited CSV trips this
               (catalog integrity — Rule #68).
  3. Manifest— ``index.json`` mirrors the on-disk folders byte-for-byte.

Exit codes: 0 = fresh, 1 = drift/seal-mismatch, 2 = fatal (missing files).

Usage::

    python3 tools/regenerate_atmosphere_index.py --write
    python3 tools/regenerate_atmosphere_index.py --check   # CI gate

@req SR-ENV-ATM-MSIS-002 — atmosphere profile manifest deterministic + sealed
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import yaml

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.csv_table import read_csv_path  # noqa: E402

PROFILES_DIR = ROOT / "web" / "public" / "data" / "atmosphere_profiles"
INDEX_PATH = PROFILES_DIR / "index.json"
CSV_FILENAME = "atmosphere_table.csv"
PROVENANCE_FILENAME = "provenance.yaml"
LEGACY_LAYERS_FILENAME = "legacy_layers.csv"
LEGACY_CONFIG_FILENAME = "legacy_config.json"
RAJ_V4_LAYERED_EVALUATOR = "legacy_layered_raj_v4"
EXPECTED_LEGACY_LAYER_HEADER = (
    "geopotential_base_altitude_m,base_temperature_K,base_pressure_Pa"
)

# Frozen CSV header — the single source of truth for the table shape (mirrors
# generate.py::CSV_COLUMNS + AtmosphereTable). A profile whose CSV header drifts
# from this is rejected (Rule #14 schema parity on the frozen artefact).
EXPECTED_CSV_HEADER = (
    "altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s,"
    "wind_north_m_s,wind_east_m_s,wind_down_m_s"
)

REQUIRED_PROVENANCE_KEYS = (
    "schema_version",
    "profile_id",
    "model",
    "wind_model",
    "physical_validation_level",
    "sha256",
)


class ProfileError(Exception):
    """A profile folder violates the schema or seal contract (Rule #13)."""


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bundle_sha256(component_seals: Dict[str, str]) -> str:
    payload = json.dumps(
        dict(sorted(component_seals.items())),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def validate_profile(pdir: Path) -> Dict[str, Any]:
    """Validate a single profile folder and return its manifest entry.

    Raises :class:`ProfileError` on any schema violation or seal mismatch.
    """
    csv_path = pdir / CSV_FILENAME
    prov_path = pdir / PROVENANCE_FILENAME
    if not csv_path.is_file():
        raise ProfileError(f"{pdir.name}: missing {CSV_FILENAME}")
    if not prov_path.is_file():
        raise ProfileError(f"{pdir.name}: missing {PROVENANCE_FILENAME}")

    csv_text = csv_path.read_text(encoding="utf-8")
    csv_table = read_csv_path(csv_path)
    header = ",".join(csv_table.header.cells)
    if header != EXPECTED_CSV_HEADER:
        raise ProfileError(
            f"{pdir.name}: CSV header mismatch.\n  expected: {EXPECTED_CSV_HEADER}\n"
            f"  got:      {header}"
        )
    row_count = len(csv_table.rows)
    if row_count < 2:
        raise ProfileError(f"{pdir.name}: CSV needs >= 2 data rows (got {row_count})")

    prov = yaml.safe_load(prov_path.read_text(encoding="utf-8")) or {}
    if not isinstance(prov, dict):
        raise ProfileError(f"{pdir.name}: provenance.yaml is not a mapping")
    for key in REQUIRED_PROVENANCE_KEYS:
        if key not in prov:
            raise ProfileError(f"{pdir.name}: provenance.yaml missing key '{key}'")

    if str(prov.get("profile_id")) != pdir.name:
        raise ProfileError(
            f"{pdir.name}: provenance profile_id '{prov.get('profile_id')}' "
            f"!= folder name"
        )

    # Seal check (Rule #67/#68): the CSV bytes must match the sealed sha256.
    sealed = str(prov.get("sha256", ""))
    actual = _sha256_hex(csv_text)
    if sealed != actual:
        raise ProfileError(
            f"{pdir.name}: CSV bytes do not match sealed sha256 "
            f"(sealed {sealed[:12]}…, actual {actual[:12]}…). "
            f"The CSV was edited by hand — regenerate via the MSIS generator."
        )

    evaluator = str(prov.get("evaluator", "tabulated_linear"))
    bundle_sha = actual
    if evaluator == RAJ_V4_LAYERED_EVALUATOR:
        layers_path = pdir / LEGACY_LAYERS_FILENAME
        config_path = pdir / LEGACY_CONFIG_FILENAME
        if not layers_path.is_file() or not config_path.is_file():
            raise ProfileError(
                f"{pdir.name}: layered evaluator requires "
                f"{LEGACY_LAYERS_FILENAME} + {LEGACY_CONFIG_FILENAME}"
            )
        layers_text = layers_path.read_text(encoding="utf-8")
        layers_table = read_csv_path(layers_path)
        if ",".join(layers_table.header.cells) != EXPECTED_LEGACY_LAYER_HEADER:
            raise ProfileError(f"{pdir.name}: legacy layer header mismatch")
        if len(layers_table.rows) != 158:
            raise ProfileError(
                f"{pdir.name}: legacy layer sidecar needs exactly 158 rows"
            )
        layers_sha = _sha256_hex(layers_text)
        config_text = config_path.read_text(encoding="utf-8")
        config_sha = _sha256_hex(config_text)
        try:
            config = json.loads(config_text)
        except json.JSONDecodeError as exc:
            raise ProfileError(f"{pdir.name}: invalid legacy config JSON") from exc
        if not isinstance(config, dict) or config.get("evaluator") != evaluator:
            raise ProfileError(
                f"{pdir.name}: legacy config evaluator does not match provenance"
            )
        for key, computed in (
            ("legacy_layers_sha256", layers_sha),
            ("legacy_config_sha256", config_sha),
        ):
            if str(prov.get(key, "")) != computed:
                raise ProfileError(
                    f"{pdir.name}: {key} does not match sealed sidecar bytes"
                )
        bundle_sha = _bundle_sha256(
            {
                CSV_FILENAME: actual,
                LEGACY_CONFIG_FILENAME: config_sha,
                LEGACY_LAYERS_FILENAME: layers_sha,
            }
        )
        if str(prov.get("bundle_sha256", "")) != bundle_sha:
            raise ProfileError(
                f"{pdir.name}: bundle_sha256 does not cover every runtime file"
            )
    elif evaluator != "tabulated_linear":
        raise ProfileError(
            f"{pdir.name}: unsupported atmosphere evaluator {evaluator!r}"
        )

    level = str(prov.get("physical_validation_level"))
    if level not in (
        "standard_isa",
        "climatology_msis",
        "legacy_software_reference",
    ):
        raise ProfileError(
            f"{pdir.name}: physical_validation_level '{level}' not in "
            "{standard_isa, climatology_msis, legacy_software_reference}"
        )

    model = str(prov.get("model", ""))
    if model == "nrlmsise00" and any(
        prov.get(key) is None for key in ("f107", "f107a", "ap")
    ):
        raise ProfileError(
            f"{pdir.name}: NRLMSISE-00 provenance requires numeric "
            "f107, f107a, and ap generation inputs"
        )

    return {
        "id": pdir.name,
        "model": model,
        "wind_model": str(prov.get("wind_model", "")),
        "wind_is_estimate": bool(prov.get("wind_is_estimate", False)),
        "physical_validation_level": level,
        "evaluator": evaluator,
        "lat_deg": float(prov.get("lat_deg", 0.0)),
        "f107": (None if prov.get("f107") is None else float(prov["f107"])),
        "f107a": (
            None if prov.get("f107a") is None else float(prov["f107a"])
        ),
        "ap": (None if prov.get("ap") is None else float(prov["ap"])),
        "alt_max_m": float(prov.get("alt_max_m", 0.0)),
        "row_count": row_count,
        "sha256": actual,
        "bundle_sha256": bundle_sha,
    }


def build_index(base: Path) -> Dict[str, Any]:
    if not base.is_dir():
        raise FileNotFoundError(f"Atmosphere profiles root not found: {base}")
    entries: List[Dict[str, Any]] = []
    for child in sorted(base.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name.startswith("_"):
            continue
        entries.append(validate_profile(child))
    return {
        "_comment": (
            "AUTO-GENERATED by tools/regenerate_atmosphere_index.py from "
            "web/public/data/atmosphere_profiles/. DO NOT EDIT BY HAND — run "
            "`python3 tools/regenerate_atmosphere_index.py --write` after "
            "adding/removing a profile (generated by the MSIS generator)."
        ),
        "profiles": entries,
        # v2 adds f107a so the UI can display every sealed generation input
        # without accepting an inert authoring copy (Rule #16/#36/#99).
        "version": 2,
    }


def _serialise(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate web/public/data/atmosphere_profiles/index.json + verify "
            "each profile's SHA-256 seal (deterministic, idempotent)."
        )
    )
    parser.add_argument("--check", action="store_true",
                        help="Exit 1 if index.json is stale or a seal mismatches.")
    parser.add_argument("--write", action="store_true",
                        help="Write index.json when drift is detected.")
    parser.add_argument("--base", type=Path, default=None,
                        help="Override the profiles directory (tests).")
    args = parser.parse_args(argv)

    base = args.base.resolve() if args.base is not None else PROFILES_DIR
    index_path = base / "index.json"
    try:
        payload = build_index(base)
    except ProfileError as exc:
        print(f"SEAL/SCHEMA VIOLATION: {exc}")
        return 1
    except FileNotFoundError as exc:
        print(f"FATAL: {exc}")
        return 2

    new_text = _serialise(payload)
    old_text = index_path.read_text(encoding="utf-8") if index_path.exists() else None

    if old_text == new_text:
        print(f"OK: atmosphere index fresh ({len(payload['profiles'])} profiles, seals verified).")
        return 0

    if args.check:
        print(
            f"DRIFT: atmosphere_profiles/index.json out-of-date "
            f"(expected {len(payload['profiles'])} profiles).\n"
            f"Run `python3 tools/regenerate_atmosphere_index.py --write` to refresh."
        )
        return 1

    index_path.write_text(new_text, encoding="utf-8")
    print(f"OK: wrote atmosphere index ({len(payload['profiles'])} profiles).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
