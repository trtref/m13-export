#!/usr/bin/env python3
"""Recover the canonical failure matrix from an immutable 44-row snapshot.

This is a one-way recovery utility for the 2026-07-31 source-loss incident.
It preserves every authored fault/injection/recovery/reference field and records
the SHA-256 of the artifact used for recovery.  It does not claim that symbolic
``test_id`` values resolve to live tests; the MIL-STD-882E builder owns that
validation.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
RECOVERY_SNAPSHOT = (
    ROOT
    / "docs"
    / "system"
    / "standards"
    / "source_snapshots"
    / "milstd882e_hazard_log_2026-05-18.yaml"
)
RECOVERY_SNAPSHOT_SHA256 = (
    "3783c810f09c60ebc6db5bb8c91ac7c794ce05878d115f3394d5969d7a28ff10"
)
FAILURE_MATRIX = ROOT / "docs" / "system" / "FAILURE_MATRIX.yaml"


def build_recovered_matrix(
    hazard_log: Path = RECOVERY_SNAPSHOT,
) -> dict[str, Any]:
    raw_bytes = hazard_log.read_bytes()
    source_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    if hazard_log.resolve() == RECOVERY_SNAPSHOT.resolve():
        if source_sha256 != RECOVERY_SNAPSHOT_SHA256:
            raise ValueError(
                "immutable recovery snapshot hash mismatch: "
                f"expected {RECOVERY_SNAPSHOT_SHA256}, got {source_sha256}"
            )
    doc = yaml.safe_load(raw_bytes) or {}
    records = doc.get("hazard_records")
    if not isinstance(records, list) or not records:
        raise ValueError("hazard log has no recoverable hazard_records")

    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("hazard record is not a mapping")
        fm_id = record.get("fm_id")
        if not isinstance(fm_id, str) or not fm_id.startswith("FM-"):
            raise ValueError(f"invalid fm_id: {fm_id!r}")
        if fm_id in seen:
            raise ValueError(f"duplicate fm_id: {fm_id}")
        seen.add(fm_id)
        entries.append(
            {
                "id": fm_id,
                "fault": record.get("fault", ""),
                "injection": record.get("injection", ""),
                "detection_target_ms": record.get("detection_target_ms", 0),
                "recovery_target_ms": record.get("recovery_target_ms", 0),
                "recovery_action": record.get("recovery_action", ""),
                "test_id": record.get("test_id", ""),
                "req_ids": list(record.get("req_ids") or []),
                "level": record.get("verification_level", ""),
            }
        )

    entries.sort(key=lambda row: row["id"])
    expected_ids = [f"FM-{index:03d}" for index in range(1, 45)]
    actual_ids = [row["id"] for row in entries]
    if actual_ids != expected_ids:
        raise ValueError(
            "recovery source must contain exactly FM-001..FM-044; "
            f"got {actual_ids}"
        )
    return {
        "schema": "jihad-failure-matrix-v2",
        "provenance": {
            "recovery_source": hazard_log.relative_to(ROOT).as_posix(),
            "recovery_source_sha256": source_sha256,
            "recovery_reason": (
                "Recovered the preserved 44-row authored catalog after the "
                "canonical source was replaced by two bootstrap placeholders."
            ),
            "verification_claims_revalidated": False,
        },
        "entries": entries,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=FAILURE_MATRIX)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = yaml.safe_dump(
        build_recovered_matrix(), sort_keys=False, allow_unicode=True, width=200
    )
    if args.check:
        if not args.out.is_file() or args.out.read_text(encoding="utf-8") != body:
            return 1
        return 0
    args.out.write_text(body, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
