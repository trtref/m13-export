#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-CLONESOURCE-SEMANTIC-SPLIT Workstream D — legacy signature
re-verification gate.

The plan bumped the manifest hash to v2 to make room for the new
``CatalogSnapshot.lineage_kind`` field. Rule #20 demands: every
signature emitted BEFORE this plan must continue to verify under the
post-plan verifier code without modification. The v1 recipe was
augmented to STRIP the new field at hash time so the bytes hash
bit-identically to the pre-plan canonical bytes — but that contract
is dead unless we exercise it against a real corpus of legacy
records.

This tool walks every signed Vehicle + SimulationScenario record on disk and
re-verifies its ``signed_hash`` under
the post-plan dispatcher, using the captured algorithm version on
each record. Green output is the Rule #20 gate.

Exit code 0 = every signature re-verifies. Exit code 1 = at least one
re-verification failed; the offending record id is printed to stderr.

Usage:

    python3 tools/verify_legacy_signatures.py
        # walk the default vehicle + mission stores

    python3 tools/verify_legacy_signatures.py --vehicles-only
    python3 tools/verify_legacy_signatures.py --missions-only

The default stores live at the paths
``JIHAD_VEHICLE_STORE_PATH`` / ``JIHAD_MISSION_STORE_PATH`` if set,
otherwise at the in-repo conventional location captured by the
respective module.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO_ROOT / "py_glue"))

from m13_py.server import _hash_stability  # noqa: E402


def _print(msg: str, *, stream=sys.stdout) -> None:
    print(msg, file=stream)


def _verify_vehicle_records() -> tuple[int, int]:
    """Re-verify every signed vehicle's signed_hash.

    Returns (checked, failed). A vehicle with no signed_hash counts as
    "skipped" (NOT signed) and is not included in either counter.
    """
    from m13_py.server import vehicles

    checked = 0
    failed = 0
    for rec in vehicles._STORE.values():  # noqa: SLF001 — gate, internal access acceptable
        if rec.signed_hash is None or rec.signed_manifest is None:
            continue
        expected = rec.signed_hash
        version = rec.signed_hash_algorithm_version
        try:
            recomputed = _hash_stability.dispatch_manifest_hash(
                rec.signed_manifest, version=version
            )
        except _hash_stability.HashStabilityError as exc:
            _print(
                f"[fail] vehicle {rec.id} declares unsupported hash "
                f"version {version}: {exc}",
                stream=sys.stderr,
            )
            failed += 1
            continue
        checked += 1
        if recomputed != expected:
            _print(
                f"[fail] vehicle {rec.id} signed_hash drift under v{version}: "
                f"expected={expected}, recomputed={recomputed}",
                stream=sys.stderr,
            )
            failed += 1
    return checked, failed


def _verify_mission_records() -> tuple[int, int]:
    """Re-verify every signed simulation scenario's signed_hash."""
    from m13_py.server import missions

    checked = 0
    failed = 0
    for rec in missions._STORE.values():  # noqa: SLF001
        if rec.signed_hash is not None and rec.signed_manifest is not None:
            version = rec.signed_hash_algorithm_version
            try:
                recomputed = _hash_stability.dispatch_manifest_hash(
                    rec.signed_manifest, version=version
                )
            except _hash_stability.HashStabilityError as exc:
                _print(
                    f"[fail] mission {rec.id} declares unsupported "
                    f"signed-hash version {version}: {exc}",
                    stream=sys.stderr,
                )
                failed += 1
            else:
                checked += 1
                if recomputed != rec.signed_hash:
                    _print(
                        f"[fail] mission {rec.id} signed_hash drift under "
                        f"v{version}: expected={rec.signed_hash}, "
                        f"recomputed={recomputed}",
                        stream=sys.stderr,
                    )
                    failed += 1
    return checked, failed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--vehicles-only",
        action="store_true",
        help="skip mission store; check vehicles only",
    )
    ap.add_argument(
        "--missions-only",
        action="store_true",
        help="skip vehicle store; check missions only",
    )
    args = ap.parse_args(argv)

    if args.vehicles_only and args.missions_only:
        _print(
            "--vehicles-only and --missions-only are mutually exclusive",
            stream=sys.stderr,
        )
        return 2

    total_checked = 0
    total_failed = 0
    if not args.missions_only:
        v_checked, v_failed = _verify_vehicle_records()
        _print(
            f"vehicles: {v_checked} signature(s) re-verified, "
            f"{v_failed} failure(s)"
        )
        total_checked += v_checked
        total_failed += v_failed
    if not args.vehicles_only:
        m_checked, m_failed = _verify_mission_records()
        _print(
            f"missions: {m_checked} signature(s) re-verified, "
            f"{m_failed} failure(s)"
        )
        total_checked += m_checked
        total_failed += m_failed

    if total_failed > 0:
        _print(
            f"[FAIL] {total_failed} signature(s) failed re-verification "
            f"out of {total_checked + total_failed} checked. "
            f"Rule #20 (bit-exact reproducibility) violated.",
            stream=sys.stderr,
        )
        return 1
    _print(
        f"[OK] every signed record ({total_checked}) re-verifies under "
        f"the post-plan dispatcher. Rule #20 holds."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
