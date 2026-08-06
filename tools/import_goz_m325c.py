#!/usr/bin/env python3
"""Import the GOZ M325C runtime plant into rocket_canard_single_Sa_r.

The committed provenance snapshot is the durable, deterministic input.  Use
``--refresh-source`` only when the local GOZ reference.js is intentionally
updated; ordinary ``--write`` and ``--check`` do not require the external GOZ
tree to exist.

Source-to-catalog convention conversions:

* GOZ ``dragCal`` is baked into CAon/CAoff.  Fin drag remains unscaled because
  GOZ adds it after applying ``dragCal``.
* GOZ damping has moment channels Cmq, Clnr and Clp only.  M13's additional
  force-damping channels Cnq and Cyr are therefore authored as zero.
* GOZ fin tables are odd in signed deflection while M13's canonical 2-D table
  stores positive-deflection magnitudes and applies the command sign at runtime.
* GOZ roll Cll is already the positive body-axis magnitude expected by M13's
  ``Cll_body`` contract; M13 applies the roll-command sign at runtime.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml


ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = (
    ROOT
    / "web"
    / "public"
    / "data"
    / "rocket_models"
    / "rocket_canard_single_Sa_r"
)
SNAPSHOT = MODEL_DIR / "provenance" / "goz_m325c_reference.json"
GOZ_ROOT = ROOT / "goz" / "‏‏GNC_STM - نسخة" / "GCS"
GOZ_REFERENCE = GOZ_ROOT / "vehicles" / "reference.js"
RAW_SOURCES = (
    GOZ_ROOT / "vehicles" / "SA-data" / "AERO" / "m325_aero_coaf" / "M325cP3.dat",
    GOZ_ROOT / "vehicles" / "SA-data" / "AERO" / "m325_aero_coaf" / "M325cR.dat",
    GOZ_ROOT / "vehicles" / "SA-data" / "AERO" / "m325_aero_coaf" / "M325cf2.DAT",
    GOZ_ROOT / "vehicles" / "SA-data" / "AERO" / "m325_aero_coaf" / "M325cn2.DAT",
    GOZ_ROOT
    / "vehicles"
    / "SA-data"
    / "THRST"
    / "thrust-(SA-444)-(22-11-2025)-(mass=472.38-kg).csv",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _repo_path(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _extract_json_assignment(text: str, name: str) -> dict[str, Any]:
    match = re.search(rf"^  var {re.escape(name)} = (\{{.*\}});$", text, re.MULTILINE)
    if match is None:
        raise ValueError(f"GOZ reference.js is missing one-line JSON assignment var {name}")
    value = json.loads(match.group(1))
    if not isinstance(value, dict):
        raise ValueError(f"GOZ var {name} must be a JSON object")
    return value


def _shape(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ()
    if not value:
        return (0,)
    first = _shape(value[0])
    if any(_shape(item) != first for item in value):
        raise ValueError("ragged GOZ array")
    return (len(value), *first)


def _require_shape(aero: dict[str, Any], key: str, shape: Sequence[int]) -> None:
    actual = _shape(aero.get(key))
    expected = tuple(shape)
    if actual != expected:
        raise ValueError(f"GOZ aero.{key} shape {actual}, expected {expected}")


def _validate_snapshot(snapshot: dict[str, Any]) -> None:
    if snapshot.get("schema_version") != 1:
        raise ValueError("unsupported GOZ M325C snapshot schema_version")
    if snapshot.get("vehicle_id") != "M325C":
        raise ValueError("GOZ snapshot vehicle_id must be M325C")
    plant = snapshot.get("plant")
    aero = snapshot.get("aero")
    if not isinstance(plant, dict) or not isinstance(aero, dict):
        raise ValueError("GOZ snapshot must contain plant and aero objects")
    if plant.get("name") != "M325C Vehicle":
        raise ValueError("GOZ plant name is not M325C Vehicle")

    required_scalars = {
        "massDry": 358.02,
        "propMass": 472.4,
        "cgDry": 2.808,
        "cgFull": 3.337,
        "diameter": 0.3245,
        "length": 6.385,
        "momentRef": 3.087,
        "dragCal": 1.2,
        "finArea": 0.02273726,
        "finChord": 0.15,
        "finStation": 1.106,
    }
    for key, expected in required_scalars.items():
        if plant.get(key) != expected:
            raise ValueError(f"GOZ plant.{key}={plant.get(key)!r}, expected {expected!r}")
    if plant.get("finLoc") != "canard" or plant.get("finConfig") != "X":
        raise ValueError(
            "GOZ plant fin topology must remain canard-only in X configuration"
        )

    thrust_lengths = {len(plant.get(key, [])) for key in ("TH_t", "TH_T", "TH_md", "TH_b")}
    if len(thrust_lengths) != 1 or next(iter(thrust_lengths), 0) < 2:
        raise ValueError("GOZ thrust arrays must be equal-length and non-trivial")
    times = plant["TH_t"]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("GOZ thrust time axis must be strictly increasing")
    if abs(plant["TH_b"][-1] - plant["propMass"]) > 0.01:
        raise ValueError("GOZ cumulative burned mass does not close to propMass")

    m_cm, a_cm = len(aero["machCM"]), len(aero["alfaCM"])
    for key in ("CN", "Cm", "Cmq", "Clnr", "Clp"):
        _require_shape(aero, key, (m_cm, a_cm))
    m_ca, a_ca, r_ca = len(aero["machCA"]), len(aero["alfaCA"]), len(aero["reCA"])
    for key in ("CAon", "CAoff"):
        _require_shape(aero, key, (m_ca, a_ca, r_ca))
    m_fin, a_fin, d_fin = (
        len(aero["machFin"]),
        len(aero["alfaFin"]),
        len(aero["defFin"]),
    )
    for key in ("CNd", "CMd"):
        _require_shape(aero, key, (m_fin, a_fin, d_fin))
    _require_shape(
        aero,
        "Cll",
        (len(aero["machRoll"]), len(aero["alfaRoll"]), len(aero["defRoll"])),
    )
    _require_shape(aero, "Cdd", (len(aero["machFd"]), len(aero["deltaFd"])))

    # GOZ's fin-effectiveness deck is alpha-independent.  The M13 adapter may
    # therefore collapse alpha without discarding authored behavior.
    for key in ("CNd", "CMd"):
        for mach_slice in aero[key]:
            if any(alpha_row != mach_slice[0] for alpha_row in mach_slice[1:]):
                raise ValueError(f"GOZ aero.{key} is alpha-dependent; 2-D collapse is unsafe")


def _refresh_snapshot() -> dict[str, Any]:
    if not GOZ_REFERENCE.is_file():
        raise FileNotFoundError(f"GOZ runtime source not found: {GOZ_REFERENCE}")
    missing = [path for path in RAW_SOURCES if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"GOZ raw source not found: {missing[0]}")

    text = GOZ_REFERENCE.read_text(encoding="utf-8")
    snapshot = {
        "schema_version": 1,
        "vehicle_id": "M325C",
        "runtime_source": {
            "path": _repo_path(GOZ_REFERENCE),
            "sha256": _sha256(GOZ_REFERENCE),
        },
        "raw_sources": [
            {"path": _repo_path(path), "sha256": _sha256(path)} for path in RAW_SOURCES
        ],
        "conversion_contract": {
            "ca": "CA_catalog = GOZ_CA * plant.dragCal; fin Cdd is not scaled",
            "damping": "Cmq=GOZ.Cmq, Clnr=GOZ.Clnr, Clp=GOZ.Clp, Cnq=Cyr=0",
            "fin": "positive-deflection magnitude; GOZ signed odd symmetry",
            "roll": "GOZ Cll positive magnitude is canonical M13 Cll_body",
        },
        "plant": _extract_json_assignment(text, "D"),
        "aero": _extract_json_assignment(text, "AE"),
    }
    _validate_snapshot(snapshot)
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return snapshot


def _load_snapshot() -> dict[str, Any]:
    if not SNAPSHOT.is_file():
        raise FileNotFoundError(
            f"committed GOZ provenance snapshot not found: {SNAPSHOT}; "
            "run with --refresh-source"
        )
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    _validate_snapshot(snapshot)
    return snapshot


def _number(value: float | int) -> str:
    if value == 0:
        return "0"
    return format(value, ".12g")


def _csv_text(header: Sequence[str], rows: Iterable[Sequence[float | int]]) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_number(value) for value in row])
    return stream.getvalue()


def _expected_outputs(snapshot: dict[str, Any]) -> dict[Path, str]:
    plant = snapshot["plant"]
    aero = snapshot["aero"]
    outputs: dict[Path, str] = {}

    ca_mach_index = {value: index for index, value in enumerate(aero["machCA"])}
    ca_alpha_index = {value: index for index, value in enumerate(aero["alfaCA"])}
    signed_static_rows: list[tuple[float, float, float, float, float]] = []
    for i_mach, mach in enumerate(aero["machCM"]):
        i_ca_mach = ca_mach_index[mach]
        for i_alpha in range(len(aero["alfaCM"]) - 1, 0, -1):
            alpha = aero["alfaCM"][i_alpha]
            cd = (
                aero["CAon"][i_ca_mach][ca_alpha_index[alpha]][-1]
                * plant["dragCal"]
            )
            signed_static_rows.append(
                (
                    mach,
                    -alpha,
                    cd,
                    -aero["CN"][i_mach][i_alpha],
                    -aero["Cm"][i_mach][i_alpha],
                )
            )
        cd_zero = (
            aero["CAon"][i_ca_mach][ca_alpha_index[0]][-1] * plant["dragCal"]
        )
        signed_static_rows.append(
            (mach, 0, cd_zero, aero["CN"][i_mach][0], aero["Cm"][i_mach][0])
        )
        for i_alpha, alpha in enumerate(aero["alfaCM"][1:], start=1):
            cd = (
                aero["CAon"][i_ca_mach][ca_alpha_index[alpha]][-1]
                * plant["dragCal"]
            )
            signed_static_rows.append(
                (
                    mach,
                    alpha,
                    cd,
                    aero["CN"][i_mach][i_alpha],
                    aero["Cm"][i_mach][i_alpha],
                )
            )
    outputs[MODEL_DIR / "aero_coeffs.csv"] = _csv_text(
        ("Mach", "alpha_deg", "Cd", "Cn", "Cm"), signed_static_rows
    )

    outputs[MODEL_DIR / "thrust_curve.csv"] = _csv_text(
        ("time_s", "thrust_N", "mass_flow_kg_s"),
        zip(plant["TH_t"], plant["TH_T"], plant["TH_md"]),
    )

    outputs[MODEL_DIR / "damping_coeffs.csv"] = _csv_text(
        ("Mach", "alpha_deg", "Cmq", "Cnq", "Clp", "Clnr", "Cyr"),
        (
            (
                mach,
                alpha,
                aero["Cmq"][i_mach][i_alpha],
                0,
                aero["Clp"][i_mach][i_alpha],
                aero["Clnr"][i_mach][i_alpha],
                0,
            )
            for i_mach, mach in enumerate(aero["machCM"])
            for i_alpha, alpha in enumerate(aero["alfaCM"])
        ),
    )

    positive_delta_indices = [
        index for index, delta in enumerate(aero["defFin"]) if delta >= 0
    ]
    fin_rows = [
        (
            mach,
            aero["defFin"][i_delta],
            aero["CNd"][i_mach][0][i_delta],
            aero["CMd"][i_mach][0][i_delta],
        )
        for i_mach, mach in enumerate(aero["machFin"])
        for i_delta in positive_delta_indices
    ]
    fin_text = _csv_text(("Mach", "delta_deg", "Cnd", "Cmd"), fin_rows)
    outputs[MODEL_DIR / "fin_deflection_coeffs.csv"] = fin_text
    outputs[MODEL_DIR / "fin_deflection_coeffs_2d.csv"] = fin_text

    outputs[MODEL_DIR / "roll_aero_coeffs.csv"] = _csv_text(
        ("Mach", "alpha_deg", "def_roll", "Cll_body"),
        (
            (mach, alpha, delta, aero["Cll"][i_mach][i_alpha][i_delta])
            for i_mach, mach in enumerate(aero["machRoll"])
            for i_alpha, alpha in enumerate(aero["alfaRoll"])
            for i_delta, delta in enumerate(aero["defRoll"])
        ),
    )

    outputs[MODEL_DIR / "fin_deflection_drag.csv"] = _csv_text(
        ("Mach", "delta_deg", "Cd_delta"),
        (
            (mach, delta, aero["Cdd"][i_mach][i_delta])
            for i_mach, mach in enumerate(aero["machFd"])
            for i_delta, delta in enumerate(aero["deltaFd"])
        ),
    )

    drag_cal = plant["dragCal"]
    for key, filename in (
        ("CAon", "ca_3d_coeffs_motor_on.csv"),
        ("CAoff", "ca_3d_coeffs_motor_off.csv"),
    ):
        outputs[MODEL_DIR / filename] = _csv_text(
            ("Mach", "alpha_deg", "Reynolds", "CA"),
            (
                (mach, alpha, reynolds, aero[key][i_mach][i_alpha][i_re] * drag_cal)
                for i_mach, mach in enumerate(aero["machCA"])
                for i_alpha, alpha in enumerate(aero["alfaCA"])
                for i_re, reynolds in enumerate(aero["reCA"])
            ),
        )
    return outputs


def _write_or_check(outputs: dict[Path, str], check: bool) -> list[Path]:
    drift: list[Path] = []
    for path, expected in outputs.items():
        actual = path.read_text(encoding="utf-8") if path.is_file() else None
        if actual == expected:
            continue
        drift.append(path)
        if not check:
            path.write_text(expected, encoding="utf-8")
    return drift


def _validate_catalog_metadata(snapshot: dict[str, Any]) -> None:
    plant = snapshot["plant"]
    properties = yaml.safe_load(
        (MODEL_DIR / "rocket_properties.yaml").read_text(encoding="utf-8")
    )
    hardware = yaml.safe_load((MODEL_DIR / "hardware.yaml").read_text(encoding="utf-8"))
    if not isinstance(properties, dict) or not isinstance(hardware, dict):
        raise ValueError("M325C catalog YAML documents must be mappings")

    expected_paths = {
        ("meta", "display_name"): "SAIER",
        ("geometry", "length_m"): plant["length"],
        ("geometry", "diameter_m"): plant["diameter"],
        ("geometry", "ref_area_m2"): plant["refArea"],
        ("geometry", "fin_count"): 4,
        ("geometry", "fin_location_m"): plant["finStation"],
        ("geometry", "fin_config_type"): plant["finConfig"],
        ("geometry", "fin_location_kind"): plant["finLoc"],
        ("mass", "mass_dry_kg"): plant["massDry"],
        ("mass", "mass_propellant_kg"): plant["propMass"],
        ("mass", "cg_dry_body_m"): [plant["cgDry"], 0.0, 0.0],
        ("mass", "cg_full_body_m"): [plant["cgFull"], 0.0, 0.0],
        ("mass", "inertia_dry", "Ixx"): plant["IxxDry"],
        ("mass", "inertia_dry", "Iyy"): plant["IyyDry"],
        ("mass", "inertia_dry", "Izz"): plant["IzzDry"],
        ("mass", "inertia_full", "Ixx"): plant["IxxFull"],
        ("mass", "inertia_full", "Iyy"): plant["IyyFull"],
        ("mass", "inertia_full", "Izz"): plant["IzzFull"],
        ("aero", "reference_diameter_m"): plant["diameter"],
        ("aero", "moment_reference_point_m"): plant["momentRef"],
        ("aero", "damping_units"): "per_radian",
        ("aero", "enable_high_mach_corrections"): False,
    }
    for path, expected in expected_paths.items():
        value: Any = properties
        for key in path:
            if not isinstance(value, dict) or key not in value:
                raise ValueError(f"rocket_properties.yaml missing {'.'.join(path)}")
            value = value[key]
        if value != expected:
            raise ValueError(
                f"rocket_properties.yaml {'.'.join(path)}={value!r}, "
                f"expected GOZ value {expected!r}"
            )

    stage = properties.get("stages", [{}])[0]
    stage_expected = {
        ("mass", "mass_dry_kg"): plant["massDry"],
        ("mass", "mass_propellant_kg"): plant["propMass"],
        ("solid", "nozzle_exit_area_m2"): plant["nozzleAe"],
        ("solid", "thrust_curve_csv"): "thrust_curve.csv",
    }
    for path, expected in stage_expected.items():
        value: Any = stage
        for key in path:
            if not isinstance(value, dict) or key not in value:
                raise ValueError(f"rocket_properties.yaml stage missing {'.'.join(path)}")
            value = value[key]
        if value != expected:
            raise ValueError(
                f"rocket_properties.yaml stage {'.'.join(path)}={value!r}, "
                f"expected {expected!r}"
            )

    actuator = hardware.get("actuator", {})
    expected_actuator = {
        "wn": 44.7,
        "zeta_wn": 27.267,
        "delta_max": plant["finMax"],
        "delta_min": -plant["finMax"],
        "rate_max": plant["finRateMax"],
        "n_actuators": 4,
    }
    for key, expected in expected_actuator.items():
        if actuator.get(key) != expected:
            raise ValueError(
                f"hardware.yaml actuator.{key}={actuator.get(key)!r}, "
                f"expected {expected!r}"
            )

    snapshot_hash = _sha256(SNAPSHOT)
    provenance_notes = str(properties.get("provenance", {}).get("notes", ""))
    if snapshot_hash not in provenance_notes:
        raise ValueError(
            "rocket_properties.yaml provenance.notes does not pin the current "
            f"snapshot sha256 {snapshot_hash}"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh-source",
        action="store_true",
        help="refresh the committed snapshot from the local GOZ reference.js",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="report drift without writing")
    mode.add_argument("--write", action="store_true", help="write generated catalog CSVs")
    args = parser.parse_args(argv)

    snapshot = _refresh_snapshot() if args.refresh_source else _load_snapshot()
    _validate_catalog_metadata(snapshot)
    drift = _write_or_check(_expected_outputs(snapshot), check=args.check)
    if args.check and drift:
        for path in drift:
            print(f"DRIFT: {_repo_path(path)}", file=sys.stderr)
        return 1
    action = "updated" if drift else "current"
    print(
        f"GOZ M325C catalog data {action}: {len(drift)} file(s); "
        f"snapshot_sha256={_sha256(SNAPSHOT)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
