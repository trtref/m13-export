#!/usr/bin/env python3
"""Recover the historical BL5T1 bundle and verify the active Raj-v4 authority.

The catalog JSON retains every numeric value written by six legacy output
files and retains the SHA-256 of all eight source files.  The legacy C sources
retain the exact ``fprintf`` formats.  ``laun.dat`` additionally uses a sealed
35-row template; three higher-precision values were recovered by a bounded
search whose unique result matches the catalog's recorded SHA-256.  The last
file, ``target3.dat``, is copied only when its bytes already match the recorded
digest.

The historical bytes remain recoverable in their frozen archive.  The default
``--check`` target is the active authority, which may instead be an explicitly
adopted reconstructed run.  This tool does not execute or rebuild the
historical MEX.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
ACTIVE_OUTPUT = Path("data/reference_oracles/raj_v4_bl5t1")
HISTORICAL_OUTPUT = Path("data/reference_oracles/raj_v4_bl5t1_historical_frozen_v1")
REFERENCE = HISTORICAL_OUTPUT / "raj_v4_bl5t1.json"
MANIFEST_NAME = "RAW_BUNDLE_MANIFEST.yaml"
LEGACY_SUFFIX = "simulator_rajeh_v4"
LEGACY_LAUN_SHA256 = "a2ea627080934019e85c441c5d9adf2e0bb3c7ce025bb6c02dd8e5247141c83b"
REFERENCE_SHA256 = "236b7d975ff342579ac4d82742518def9d4f8abaadfb30b96c0daa8c424aad91"
RECOVERED_LAUN_VALUES = {
    9: 0.212743199,
    10: 66.7895584,
    11: 64.5506622,
}
REQUIRED_FILES = (
    "BurnOutVelocity.dat",
    "guidance.dat",
    "laun.dat",
    "position.dat",
    "psic.dat",
    "target3.dat",
    "tetac.dat",
    "zm.dat",
)


class RecoveryError(RuntimeError):
    """Fail-closed recovery or verification error."""


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_path(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _row_count(value: bytes) -> int:
    """Match the importer: whitespace-only legacy trailer lines are not rows."""
    return sum(1 for line in value.splitlines() if line.split())


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"cannot load reference JSON: {type(exc).__name__}: {exc}") from exc
    if not isinstance(value, dict):
        raise RecoveryError("reference JSON must contain an object")
    return value


def _discover_legacy_root(root: Path) -> Path:
    matches = sorted(path for path in root.iterdir() if path.is_dir() and path.name.endswith(LEGACY_SUFFIX))
    if len(matches) != 1:
        raise RecoveryError(f"expected one top-level legacy root; found {len(matches)}")
    return matches[0]


def _expected_files(reference: dict[str, Any]) -> dict[str, dict[str, Any]]:
    source = reference.get("source")
    files = source.get("source_files") if isinstance(source, dict) else None
    if not isinstance(files, dict) or set(files) != set(REQUIRED_FILES):
        raise RecoveryError("reference source_files does not name the exact eight-file bundle")
    for name, metadata in files.items():
        if not isinstance(metadata, dict):
            raise RecoveryError(f"source_files.{name} must be an object")
        digest = metadata.get("sha256")
        rows = metadata.get("rows")
        if not isinstance(digest, str) or len(digest) != 64 or not isinstance(rows, int) or rows <= 0:
            raise RecoveryError(f"source_files.{name} has malformed hash/row metadata")
    return files


def _render_generated_outputs(reference: dict[str, Any]) -> dict[str, bytes]:
    try:
        legacy = reference["legacy_reference"]
        inputs = reference["reference_inputs"]
        attitude = legacy["attitude_schedule"]
        firing_azimuth_deg = inputs["engagement"]["firing_azimuth_deg"]
    except (KeyError, TypeError) as exc:
        raise RecoveryError(f"reference JSON is missing recovery data: {exc}") from exc

    rendered: dict[str, str] = {}
    rendered["tetac.dat"] = "".join(
        f"{row['time_s']:3.3f}    {row['legacy_y19_deg']:4.3f} \r\n " for row in attitude
    )
    rendered["psic.dat"] = "".join(
        f"{row['time_s']:3.3f}    {firing_azimuth_deg - row['bearing_deg']:4.3f} \r\n "
        for row in attitude
    )
    rendered["zm.dat"] = "".join(
        f"{row['time_s']:3.3f}    {row['zm_col2']:4.3f}   {row['zm_col3']:2.3f}\r\n "
        for row in legacy["zm_samples"]
    )
    rendered["position.dat"] = "".join(
        f"{row['time_s']:3.2f}    {row['legacy_x_m']:8.3f}    "
        f"{row['legacy_y_m']:8.3f}   {row['speed_m_s']:8.3f}\r\n"
        for row in legacy["position_samples"]
    )
    rendered["BurnOutVelocity.dat"] = "".join(
        f"{row['time_s']:2.2f}    {row['speed_m_s']:8.6f}    "
        f"{row['body_pitch_rad']:8.6f}   \r\n "
        for row in legacy["burnout"]
    )
    rendered["guidance.dat"] = "".join(
        f"{row['time_s']:2.2f}    {row['col2']:8.6f}    {row['col3']:8.6f}   "
        f"{row['col4']:8.6f}    {row['col5']:8.6f}\r\n "
        for row in legacy["guidance_event"]
    )
    try:
        return {name: text.encode("ascii") for name, text in rendered.items()}
    except (KeyError, TypeError, ValueError, UnicodeEncodeError) as exc:
        raise RecoveryError(f"reference recovery values are malformed: {type(exc).__name__}: {exc}") from exc


def _render_laun(reference: dict[str, Any], legacy_root: Path) -> bytes:
    template = legacy_root / "LAUN.DAT"
    if not template.is_file() or _sha256_path(template) != LEGACY_LAUN_SHA256:
        raise RecoveryError("sealed legacy LAUN.DAT template is missing or has drifted")
    try:
        values = {
            int(float(parts[0])): float(parts[1])
            for line in template.read_text(encoding="ascii").splitlines()
            if (parts := line.split())
        }
        inputs = reference["reference_inputs"]
        authored = inputs["authored_laun_dat"]
        expected_rounded = {
            1: authored["launch"]["altitude_m"],
            2: authored["launch"]["latitude_deg"],
            3: authored["launch"]["longitude_deg"],
            4: authored["target"]["altitude_m"],
            5: authored["target"]["latitude_deg"],
            6: authored["target"]["longitude_deg"],
            9: inputs["engagement"]["aiming_azimuth_deg"],
            10: inputs["engagement"]["launcher_elevation_deg"],
            11: inputs["engagement"]["teta0_deg"],
            17: inputs["generation_policy"]["stage1_max_range_m"] / 1000.0,
        }
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise RecoveryError(f"cannot reconstruct laun.dat: {type(exc).__name__}: {exc}") from exc
    if set(values) != set(range(1, 36)):
        raise RecoveryError("sealed LAUN.DAT template must contain rows 1..35 exactly")
    for index, expected in expected_rounded.items():
        candidate = RECOVERED_LAUN_VALUES.get(index, values[index])
        if round(candidate, 6) != expected:
            raise RecoveryError(f"laun.dat row {index} disagrees with reference JSON")
    values.update(RECOVERED_LAUN_VALUES)
    text = "".join(f"{index:3d}  {values[index]:14.8e}\r\n" for index in range(1, 36)) + "\n"
    return text.encode("ascii")


def recover_bytes(root: Path, target3_source: Path) -> tuple[dict[str, bytes], dict[str, dict[str, Any]]]:
    reference_path = root / REFERENCE
    if _sha256_path(reference_path) != REFERENCE_SHA256:
        raise RecoveryError("catalog reference JSON has drifted from the recovery anchor")
    reference = _load_json(reference_path)
    expected = _expected_files(reference)
    files = _render_generated_outputs(reference)
    files["laun.dat"] = _render_laun(reference, _discover_legacy_root(root))
    if not target3_source.is_file():
        raise RecoveryError(f"target3 source is missing: {target3_source}")
    files["target3.dat"] = target3_source.read_bytes()
    for name in REQUIRED_FILES:
        actual = _sha256_bytes(files[name])
        if actual != expected[name]["sha256"]:
            raise RecoveryError(f"recovered {name} does not match recorded SHA-256")
        rows = _row_count(files[name])
        if rows != expected[name]["rows"]:
            raise RecoveryError(f"recovered {name} row count {rows} != {expected[name]['rows']}")
    return files, expected


def _bundle_digest(files: list[dict[str, Any]]) -> str:
    canonical = "".join(
        f"{entry['name']}\0{entry['sha256']}\0{entry['size_bytes']}\0{entry['rows']}\n"
        for entry in sorted(files, key=lambda item: item["name"])
    )
    return _sha256_bytes(canonical.encode("utf-8"))


def write_bundle(root: Path, output: Path, target3_source: Path) -> Path:
    files, expected = recover_bytes(root, target3_source)
    output_dir = root / output
    raw_dir = output_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    methods = {
        "BurnOutVelocity.dat": "json_lossless_projection",
        "guidance.dat": "json_lossless_projection",
        "laun.dat": "sha256_constrained_decimal_recovery",
        "position.dat": "json_lossless_projection",
        "psic.dat": "json_lossless_projection",
        "target3.dat": "exact_sha256_copy",
        "tetac.dat": "json_lossless_projection",
        "zm.dat": "json_lossless_projection",
    }
    roles = {name: "generated_output" for name in REQUIRED_FILES}
    roles["laun.dat"] = "initialization_input"
    roles["target3.dat"] = "shared_input"
    for name in REQUIRED_FILES:
        path = raw_dir / name
        path.write_bytes(files[name])
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        entries.append(
            {
                "name": name,
                "path": f"raw/{name}",
                "sha256": expected[name]["sha256"],
                "size_bytes": len(files[name]),
                "rows": expected[name]["rows"],
                "role": roles[name],
                "recovery_method": methods[name],
            }
        )
    manifest = {
        "schema_version": 1,
        "bundle_id": "raj_v4_bl5t1-exact-raw-v1",
        "case_id": "BL5T1",
        "recovery_status": "exact_bytes_recovered",
        "ready_as_raw_content": True,
        "does_not_prove": [
            "historical_invocation_order",
            "effective_SimStrct_configuration",
            "MATLAB_release_or_build_flags",
        ],
        "taxonomy": {
            "role": ["generated_output", "initialization_input", "shared_input"],
            "recovery_method": [
                "json_lossless_projection",
                "sha256_constrained_decimal_recovery",
                "exact_sha256_copy",
            ],
        },
        "anchors": {
            "reference_json": str(REFERENCE),
            "reference_json_sha256": REFERENCE_SHA256,
            "legacy_laun_template_sha256": LEGACY_LAUN_SHA256,
            "legacy_output_formats": {
                "source": "legacy:SUBSYS.CPP + legacy:M273N.CPP",
                "note": "Windows text-mode fprintf formats reproduce CRLF and trailing spaces exactly.",
            },
            "laun_unique_sha256_solution": {
                "row_9": RECOVERED_LAUN_VALUES[9],
                "row_10": RECOVERED_LAUN_VALUES[10],
                "row_11": RECOVERED_LAUN_VALUES[11],
            },
            "target3_discovery_sha256": expected["target3.dat"]["sha256"],
        },
        "files": entries,
        "bundle_sha256": _bundle_digest(entries),
    }
    manifest_path = output_dir / MANIFEST_NAME
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return manifest_path


def _verify_adopted_bundle(
    root: Path,
    manifest_path: Path,
    manifest: dict[str, Any],
) -> list[str]:
    findings: list[str] = []
    if manifest.get("authority_status") != "active_engineering_comparison_authority":
        findings.append("bundle: active authority status is not asserted")
    if manifest.get("ready_as_raw_content") is not True:
        findings.append("bundle: raw-content readiness is not asserted")
    if manifest.get("ready_as_comparison_authority") is not True:
        findings.append("bundle: comparison-authority readiness is not asserted")
    if manifest.get("historical_equivalence_claimed") is not False:
        findings.append("bundle: historical-equivalence limitation is missing")

    taxonomy = manifest.get("taxonomy")
    if not isinstance(taxonomy, dict):
        taxonomy = {}
        findings.append("bundle: taxonomy mapping is missing")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        return findings + ["bundle: files must be a list"]
    by_name = {entry.get("name"): entry for entry in entries if isinstance(entry, dict)}
    if set(by_name) != set(REQUIRED_FILES) or len(entries) != len(REQUIRED_FILES):
        findings.append("bundle: files must contain the exact eight-file set")

    for name in REQUIRED_FILES:
        entry = by_name.get(name)
        if not isinstance(entry, dict):
            continue
        relative = entry.get("path")
        if relative != f"raw/{name}":
            findings.append(f"bundle:{name}: non-canonical path")
            continue
        path = manifest_path.parent / relative
        if not path.is_file():
            findings.append(f"bundle:{name}: file is missing")
            continue
        digest = _sha256_path(path)
        size = path.stat().st_size
        rows = _row_count(path.read_bytes())
        if entry.get("sha256") != digest:
            findings.append(f"bundle:{name}: SHA-256 drift")
        if entry.get("size_bytes") != size:
            findings.append(f"bundle:{name}: size drift")
        if entry.get("rows") != rows:
            findings.append(f"bundle:{name}: row-count drift")
        if entry.get("role") not in taxonomy.get("role", []):
            findings.append(f"bundle:{name}: invalid role")
        if entry.get("acquisition_method") not in taxonomy.get(
            "acquisition_method", []
        ):
            findings.append(f"bundle:{name}: invalid acquisition method")

    anchors = manifest.get("anchors")
    if not isinstance(anchors, dict):
        anchors = {}
        findings.append("bundle: anchors mapping is missing")
    for path_key, digest_key in (
        ("source_bundle_manifest", "source_bundle_manifest_sha256"),
        ("source_run_report", "source_run_report_sha256"),
        ("active_reference_json", "active_reference_json_sha256"),
    ):
        relative = anchors.get(path_key)
        expected_digest = anchors.get(digest_key)
        path = root / relative if isinstance(relative, str) else None
        if path is None or not path.is_file():
            findings.append(f"bundle: {path_key} anchor is missing")
        elif _sha256_path(path) != expected_digest:
            findings.append(f"bundle: {path_key} SHA-256 drift")

    reference_path_value = anchors.get("active_reference_json")
    if isinstance(reference_path_value, str):
        reference_path = root / reference_path_value
        if reference_path.is_file():
            try:
                reference = _load_json(reference_path)
                source_files = reference["source"]["source_files"]
                authority = reference["source"]["authority"]
                recorded_artifact_digest = reference.pop("artifact_sha256")
                canonical = json.dumps(
                    reference,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                )
                calculated_artifact_digest = _sha256_bytes(canonical.encode("utf-8"))
                if recorded_artifact_digest != calculated_artifact_digest:
                    findings.append("bundle: active reference artifact SHA-256 drift")
                if anchors.get("active_reference_artifact_sha256") != recorded_artifact_digest:
                    findings.append("bundle: active reference artifact anchor drift")
                if authority.get("id") != manifest.get("authority_decision"):
                    findings.append("bundle: authority decision is inconsistent")
                for name in REQUIRED_FILES:
                    entry = by_name.get(name)
                    metadata = source_files.get(name)
                    if (
                        not isinstance(entry, dict)
                        or not isinstance(metadata, dict)
                        or metadata.get("sha256") != entry.get("sha256")
                        or metadata.get("rows") != entry.get("rows")
                    ):
                        findings.append(
                            f"bundle:{name}: active reference source metadata drift"
                        )
            except (KeyError, TypeError, RecoveryError) as exc:
                findings.append(
                    f"bundle: active reference metadata is malformed: "
                    f"{type(exc).__name__}: {exc}"
                )

    if manifest.get("bundle_sha256") != _bundle_digest(entries):
        findings.append("bundle: aggregate SHA-256 drift")
    return findings


def verify_bundle(root: Path, manifest_path: Path) -> list[str]:
    findings: list[str] = []
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        return [f"bundle: cannot load recovery evidence: {type(exc).__name__}: {exc}"]
    if not isinstance(manifest, dict):
        return ["bundle: manifest must contain a mapping"]
    if manifest.get("schema_version") == 2:
        return _verify_adopted_bundle(root, manifest_path, manifest)
    try:
        reference = _load_json(root / REFERENCE)
        expected = _expected_files(reference)
    except RecoveryError as exc:
        return [f"bundle: cannot load recovery evidence: {type(exc).__name__}: {exc}"]
    if manifest.get("recovery_status") != "exact_bytes_recovered" or manifest.get("ready_as_raw_content") is not True:
        findings.append("bundle: exact-byte recovery status is not asserted")
    taxonomy = manifest.get("taxonomy")
    if not isinstance(taxonomy, dict):
        findings.append("bundle: taxonomy mapping is missing")
        taxonomy = {}
    for field in ("role", "recovery_method"):
        values = taxonomy.get(field)
        if not isinstance(values, list) or not values or len(values) != len(set(values)):
            findings.append(f"bundle: taxonomy.{field} must be a non-empty unique list")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        return findings + ["bundle: files must be a list"]
    by_name = {entry.get("name"): entry for entry in entries if isinstance(entry, dict)}
    if set(by_name) != set(REQUIRED_FILES) or len(entries) != len(REQUIRED_FILES):
        findings.append("bundle: files must contain the exact eight-file set")
    for name in REQUIRED_FILES:
        entry = by_name.get(name)
        if not isinstance(entry, dict):
            continue
        relative = entry.get("path")
        if relative != f"raw/{name}":
            findings.append(f"bundle:{name}: non-canonical path")
            continue
        path = manifest_path.parent / relative
        if not path.is_file():
            findings.append(f"bundle:{name}: file is missing")
            continue
        digest = _sha256_path(path)
        size = path.stat().st_size
        rows = _row_count(path.read_bytes())
        if digest != expected[name]["sha256"] or entry.get("sha256") != digest:
            findings.append(f"bundle:{name}: SHA-256 drift")
        if entry.get("size_bytes") != size:
            findings.append(f"bundle:{name}: size drift")
        if entry.get("rows") != rows or rows != expected[name]["rows"]:
            findings.append(f"bundle:{name}: row-count drift")
        if entry.get("role") not in taxonomy.get("role", []):
            findings.append(f"bundle:{name}: invalid role")
        if entry.get("recovery_method") not in taxonomy.get("recovery_method", []):
            findings.append(f"bundle:{name}: invalid recovery method")
    if isinstance(entries, list) and manifest.get("bundle_sha256") != _bundle_digest(entries):
        findings.append("bundle: aggregate SHA-256 drift")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=None)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--target3-source", type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output = args.output
    if output is None:
        output = HISTORICAL_OUTPUT if args.write else ACTIVE_OUTPUT
    manifest_path = root / output / MANIFEST_NAME
    try:
        if args.write:
            if args.target3_source is None:
                raise RecoveryError("--target3-source is required with --write")
            manifest_path = write_bundle(root, output, args.target3_source.resolve())
        findings = verify_bundle(root, manifest_path)
    except RecoveryError as exc:
        print(f"FRG snapshot recovery: FAIL: {exc}", file=sys.stderr)
        return 1
    if findings:
        print(f"FRG snapshot recovery: FAIL ({len(findings)} issue(s))", file=sys.stderr)
        for finding in findings:
            print(f"- {finding}", file=sys.stderr)
        return 1
    print(f"FRG snapshot recovery: PASS ({manifest_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
