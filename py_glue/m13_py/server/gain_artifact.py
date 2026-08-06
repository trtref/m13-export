#   Copyright (c) 2026
#   All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# CATEGORY: design_only
"""J-GNC-GAIN-SCHEDULING-MASTER Session 5 — JPID artifact codec, atomicity, pin.

The gain-schedule write path used to be two independent best-effort file
writes: ``gain_table.json`` first, then the ``JPID`` binary "best-effort" —
so a cell edit could leave the JSON newer than the binary (the live §0.7
divergence: Qabthah1's on-disk ``.bin`` did not carry the manual cell that
lived in the JSON). This module makes the write a single §9.2 transaction:

    build canonical model
      → validate every anchor (§9.3 physical envelope, Rule #32)
      → pack JPID
      → DECODE the packed bytes + semantic-compare (parity, Rule #14)
      → hash dependencies (aero CSVs + rocket_properties)
      → content-address the artifact
      → write json + bin + manifest to temp files → fsync → atomic rename
      → the MANIFEST is written LAST and is the commit marker

A torn write (json/bin replaced but the process died before the manifest)
is *detectable*: the manifest pins ``json_sha256`` + ``jpid_sha256``, so a
loader that finds a manifest whose hashes disagree with the files knows the
bundle is not committed (Rule #13 fail-loud) instead of silently flying a
half-written schedule.

The decode step uses a byte-faithful Python mirror of the C++
``load_pid_cascade_gain_table`` (``pid_cascade_gain_table.hpp``) — the exact
inverse of ``tools/build_gain_schedule.py::pack_pid_cascade_schedule_to_bytes``
(single source of truth for the format, Rule #23). The in-process C++ decoder
(pybind) is wired in Session 6 when the single runtime consumer lands; a
``decoder`` hook lets a caller inject it without touching this transaction.

@req SR-CTL-GAIN-ARTIFACT-001 Rule #12 Rule #13 Rule #14 Rule #20 Rule #23 Rule #32
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import struct
import sys
import zlib
from pathlib import Path
from typing import Any, Callable, Optional

# tools/ sits at the repo root; the format constants + packer are the single
# source of truth for the JPID wire layout (Rule #23). parents[3]: server →
# m13_py → py_glue → repo root.
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import tools.build_gain_schedule as _bgs  # noqa: E402


class GainArtifactError(ValueError):
    """Any failure in the codec / parity / atomic-commit pipeline (Rule #13)."""


# ---------------------------------------------------------------------------
# Format mirror — imported from the single-source packer module so a wire
# change in one place fails the layout-parity test rather than drifting.
# ---------------------------------------------------------------------------
_MAGIC = _bgs.PID_CASCADE_GAIN_TABLE_MAGIC          # 0x4449504A 'JPID'
_VER_MAJOR = _bgs.PID_CASCADE_GAIN_TABLE_VERSION_MAJOR
_HEADER_FMT = _bgs.PID_CASCADE_HEADER_FMT           # "<I HH HH I I I I I"  (32 B)
_ANCHOR_FMT = _bgs.PID_CASCADE_ANCHOR_FMT           # "<14d"                (112 B)
_FOOTER_FMT = _bgs.PID_CASCADE_FOOTER_FMT           # "<I"                  (4 B)
_HEADER_SIZE = struct.calcsize(_HEADER_FMT)
_ANCHOR_SIZE = struct.calcsize(_ANCHOR_FMT)
_FOOTER_SIZE = struct.calcsize(_FOOTER_FMT)

# The 12 PID-cascade gains in ``PidCascadeGainSet`` column order (matches the
# C++ ``PidCascadeGainAnchor`` field order the packer writes — Rule #14).
GAIN_FIELDS: tuple[str, ...] = (
    "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
    "pid_kp_rate_yaw", "pid_ki_rate_yaw", "pid_kd_rate_yaw",
    "pid_kp_rate_roll", "pid_ki_rate_roll", "pid_kd_rate_roll",
    "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
)

# §9.3 physical envelope (Rule #32). Every scheduled PID-cascade gain is a
# stabilising loop gain: a NEGATIVE value is positive feedback (the founding
# §0.2 defect was a hand-edited ``k_att_roll = -2.9``), and an absurd
# magnitude is an adversarial/overflow injection. Roll-off (all zeros) is the
# valid lower boundary, so the floor is inclusive 0.0.
_GAIN_MIN = 0.0
_GAIN_MAX = 1.0e6

_HASH_ROUND_DECIMALS = 9  # content-address rounding (matches gain_synthesis)


# ---------------------------------------------------------------------------
# §9.3 — physical-envelope validation (shared by the cell-edit endpoint and
# the commit path so one rule guards every write, Rule #23).
# ---------------------------------------------------------------------------
def validate_pid_gain_value(value: Any, field_name: str) -> None:
    """Reject a NaN/Inf, negative, or absurd-magnitude PID-cascade gain.

    A single scheduled gain must be finite, non-negative (stabilising), and
    within the ``[0, 1e6]`` physical envelope. Raises ``GainArtifactError``
    (surfaced as HTTP 422 by the endpoint) on the first violation. ``bool`` is
    rejected explicitly (it is an ``int`` subclass, never a valid gain).
    """
    if isinstance(value, bool):
        raise GainArtifactError(f"{field_name}: boolean is not a valid gain")
    if not isinstance(value, (int, float)):
        raise GainArtifactError(
            f"{field_name}: unexpected gain type {type(value).__name__}")
    v = float(value)
    if not math.isfinite(v):
        raise GainArtifactError(f"{field_name}: non-finite gain ({value!r})")
    if v < _GAIN_MIN:
        raise GainArtifactError(
            f"{field_name}: negative gain {v} — a scheduled PID gain must be "
            f">= 0 (a negative loop gain is destabilising positive feedback; "
            f"Rule #32 §0.2)")
    if v > _GAIN_MAX:
        raise GainArtifactError(
            f"{field_name}: gain magnitude {v} exceeds physical ceiling "
            f"{_GAIN_MAX} (Rule #32 envelope)")


def validate_pid_gain_fields(fields: dict[str, Any]) -> None:
    """Validate every present PID-cascade gain field in a partial/full dict.

    Used by the cell-edit request validator (only the touched fields) and by
    the commit path (every anchor's full gain set). Only keys in
    ``GAIN_FIELDS`` are checked; non-gain keys are ignored.
    """
    for name in GAIN_FIELDS:
        if name in fields and fields[name] is not None:
            validate_pid_gain_value(fields[name], name)


# ---------------------------------------------------------------------------
# Decoder — byte-faithful mirror of C++ ``load_pid_cascade_gain_table``.
# ---------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class DecodedAnchor:
    mach: float
    altitude_m: float
    gains: tuple[float, ...]  # 12 gains in GAIN_FIELDS order


@dataclasses.dataclass(frozen=True)
class DecodedSchedule:
    mach_count: int
    altitude_count: int
    anchors: tuple[DecodedAnchor, ...]


def unpack_pid_cascade_schedule_from_bytes(blob: bytes) -> DecodedSchedule:
    """Decode a ``JPID`` blob — the exact inverse of the packer (Rule #23).

    Validates (fail-loud, Rule #13) in the same order the C++ loader does:
    length, magic, major version, anchor-size, header/anchor-count agreement,
    total-length, then the CRC32 (IEEE 802.3) over header+anchors. A single
    flipped byte trips the CRC → ``GainArtifactError`` (the G5 "byte-flip
    fails" guarantee). Returns the decoded grid + anchors.
    """
    if not isinstance(blob, (bytes, bytearray)):
        raise GainArtifactError(f"blob must be bytes, got {type(blob).__name__}")
    n = len(blob)
    if n < _HEADER_SIZE + _FOOTER_SIZE:
        raise GainArtifactError(
            f"blob too short: {n} < header {_HEADER_SIZE} + footer {_FOOTER_SIZE}")
    (magic, ver_major, ver_minor, _r0, _r1,
     mach_count, alt_count, anchor_count, anchor_size, _r2) = struct.unpack(
        _HEADER_FMT, blob[:_HEADER_SIZE])
    if magic != _MAGIC:
        raise GainArtifactError(
            f"bad magic 0x{magic:08X} (expected 0x{_MAGIC:08X} 'JPID')")
    if ver_major != _VER_MAJOR:
        raise GainArtifactError(
            f"unsupported major version {ver_major} (loader is v{_VER_MAJOR})")
    if anchor_size != _ANCHOR_SIZE:
        raise GainArtifactError(
            f"anchor_size {anchor_size} != v1 record size {_ANCHOR_SIZE}")
    if anchor_count != mach_count * alt_count:
        raise GainArtifactError(
            f"anchor_count {anchor_count} != mach_count*alt_count "
            f"{mach_count}*{alt_count}={mach_count * alt_count}")
    expected = _HEADER_SIZE + anchor_count * _ANCHOR_SIZE + _FOOTER_SIZE
    if n != expected:
        raise GainArtifactError(
            f"blob length {n} != expected {expected} for {anchor_count} anchors")
    body = blob[_HEADER_SIZE:_HEADER_SIZE + anchor_count * _ANCHOR_SIZE]
    (stored_crc,) = struct.unpack(_FOOTER_FMT, blob[_HEADER_SIZE + len(body):])
    actual_crc = zlib.crc32(blob[:_HEADER_SIZE] + body) & 0xFFFFFFFF
    if stored_crc != actual_crc:
        raise GainArtifactError(
            f"CRC32 mismatch: stored 0x{stored_crc:08X} != computed "
            f"0x{actual_crc:08X} (corrupt or tampered blob)")
    anchors: list[DecodedAnchor] = []
    for i in range(anchor_count):
        off = _HEADER_SIZE + i * _ANCHOR_SIZE
        vals = struct.unpack(_ANCHOR_FMT, body[i * _ANCHOR_SIZE:(i + 1) * _ANCHOR_SIZE])
        anchors.append(DecodedAnchor(
            mach=vals[0], altitude_m=vals[1], gains=tuple(vals[2:])))
    return DecodedSchedule(
        mach_count=mach_count, altitude_count=alt_count, anchors=tuple(anchors))


# ---------------------------------------------------------------------------
# Duck-typed schedule view — lets the single-source packer consume a
# ``gain_table.json`` dict directly (the missing ``json_dict_to_schedule``
# for pid-cascade, §0.7).
# ---------------------------------------------------------------------------
class _AnchorView:
    __slots__ = ("mach", "altitude_m") + GAIN_FIELDS + ("design_error",)

    def __init__(self, a: dict[str, Any]) -> None:
        self.mach = float(a["mach"])
        self.altitude_m = float(a["altitude_m"])
        for name in GAIN_FIELDS:
            setattr(self, name, a.get(name))
        self.design_error = a.get("design_error")


class _PidCascadeScheduleView:
    """Adapter so ``pack_pid_cascade_schedule_to_bytes`` packs from JSON.

    Sorts the anchors into row-major (``i_mach`` outer, ``i_alt`` inner)
    order — the layout the header contract requires — so a JSON dict whose
    anchors are stored out of order still packs correctly.
    """

    def __init__(self, data: dict[str, Any]) -> None:
        self.controller_kind = data.get("controller_kind", "")
        self.mach_count = int(data["mach_count"])
        self.altitude_count = int(data["altitude_count"])
        raw = list(data.get("anchors", []))

        def _key(a: dict[str, Any]) -> tuple[int, int]:
            return (int(a.get("i_mach", 0)), int(a.get("i_alt", 0)))

        self.anchors = [_AnchorView(a) for a in sorted(raw, key=_key)]
        self.failure_count = sum(1 for a in raw if a.get("design_error"))


# ---------------------------------------------------------------------------
# Parity — pack model, decode it back, semantic-compare bit-exactly.
# ---------------------------------------------------------------------------
def verify_decode_parity(
    blob: bytes,
    view: _PidCascadeScheduleView,
    *,
    decoder: Optional[Callable[[bytes], DecodedSchedule]] = None,
) -> str:
    """Decode ``blob`` and assert it reproduces ``view`` bit-exactly.

    Returns the ``decoded_semantic_sha256`` (a canonical hash of the decoded
    model) on success; raises ``GainArtifactError`` on any grid/anchor/gain
    mismatch (Rule #14 cross-language semantic parity). ``decoder`` defaults
    to the Python mirror; Session 6 injects the in-process C++ loader.
    """
    dec = (decoder or unpack_pid_cascade_schedule_from_bytes)(blob)
    if dec.mach_count != view.mach_count or dec.altitude_count != view.altitude_count:
        raise GainArtifactError(
            f"parity grid mismatch: decoded {dec.mach_count}×{dec.altitude_count}"
            f" != source {view.mach_count}×{view.altitude_count}")
    if len(dec.anchors) != len(view.anchors):
        raise GainArtifactError(
            f"parity anchor-count mismatch: decoded {len(dec.anchors)} != "
            f"source {len(view.anchors)}")
    for i, (d, s) in enumerate(zip(dec.anchors, view.anchors)):
        # float64 survives struct round-trip exactly ⇒ compare exact.
        if d.mach != s.mach or d.altitude_m != s.altitude_m:
            raise GainArtifactError(
                f"parity anchor[{i}] (mach,alt) mismatch: decoded "
                f"({d.mach},{d.altitude_m}) != source ({s.mach},{s.altitude_m})")
        for j, name in enumerate(GAIN_FIELDS):
            src = getattr(s, name)
            if src is None or float(src) != d.gains[j]:
                raise GainArtifactError(
                    f"parity anchor[{i}].{name} mismatch: decoded {d.gains[j]} "
                    f"!= source {src}")
    return _decoded_semantic_sha256(dec)


def _round(x: float) -> float:
    return round(float(x), _HASH_ROUND_DECIMALS)


def _decoded_semantic_sha256(dec: DecodedSchedule) -> str:
    model = {
        "mach_count": dec.mach_count,
        "altitude_count": dec.altitude_count,
        "anchors": [
            {"mach": _round(a.mach), "altitude_m": _round(a.altitude_m),
             "gains": [_round(g) for g in a.gains]}
            for a in dec.anchors
        ],
    }
    return _canonical_sha256(model)


def _canonical_sha256(model: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(model, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


# ---------------------------------------------------------------------------
# Content addressing + dependency pinning (§9.1 "pin", §5.5).
# ---------------------------------------------------------------------------
def content_address(view: _PidCascadeScheduleView) -> str:
    """Deterministic content-address for a schedule (Rule #20).

    Hashes the semantic content (controller + grid + every anchor's gains),
    NOT the wire bytes — two schedules with identical gains get the same
    ``artifact_id`` regardless of JSON key order or provenance metadata.
    """
    model = {
        "controller_kind": view.controller_kind,
        "mach_count": view.mach_count,
        "altitude_count": view.altitude_count,
        "anchors": [
            {"mach": _round(a.mach), "altitude_m": _round(a.altitude_m),
             "gains": [_round(getattr(a, n)) for n in GAIN_FIELDS]}
            for a in view.anchors
        ],
    }
    return "jpid-" + _canonical_sha256(model)[:32]


def dependency_hashes(rocket_dir: Path, files: tuple[str, ...]) -> dict[str, str]:
    """SHA-256 of each named dependency file under ``rocket_dir``.

    A missing dependency is fail-loud (``GainArtifactError``): the artifact
    cannot pin a hash it did not read (Rule #13). ``files`` are the aero /
    properties inputs whose change must invalidate the artifact (Rule #67).
    """
    out: dict[str, str] = {}
    for name in files:
        p = rocket_dir / name
        if not p.is_file():
            raise GainArtifactError(
                f"dependency '{name}' not found under {rocket_dir} — cannot pin")
        out[name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


# ---------------------------------------------------------------------------
# Atomic bundle write (§9.2 — temp → fsync → rename, manifest last).
# ---------------------------------------------------------------------------
def _atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically (temp in same dir → fsync → rename)."""
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)  # atomic on POSIX
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


@dataclasses.dataclass(frozen=True)
class ArtifactManifest:
    artifact_id: str
    controller_kind: str
    jpid_sha256: str
    json_sha256: str
    decoded_semantic_sha256: str
    dependency_hashes: dict[str, str]

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "artifact_id": self.artifact_id,
            "controller_kind": self.controller_kind,
            "generator": "gain_artifact.commit_pid_cascade_bundle v1",
            "jpid_sha256": self.jpid_sha256,
            "json_sha256": self.json_sha256,
            "decoded_semantic_sha256": self.decoded_semantic_sha256,
            "dependency_hashes": dict(sorted(self.dependency_hashes.items())),
        }


# Files whose change MUST invalidate a Qabthah1-class pid-cascade artifact
# (the aero snapshot + the vehicle record — Rule #67 provenance). Absent
# files are simply not pinned (a rocket without roll aero pins the three it
# has); the caller passes the concrete list.
DEFAULT_DEPENDENCY_FILES: tuple[str, ...] = (
    "rocket_properties.yaml",
    "aero_coeffs.csv",
    "fin_deflection_coeffs.csv",
    "damping_coeffs.csv",
)

# The vehicle record MUST be pinned — an artifact that cannot name the vehicle
# it was designed for has no provenance (Rule #67).
_MANDATORY_DEPENDENCY = "rocket_properties.yaml"

# Run-policy provenance (Static⟷Schedule runtime default) is NOT designer gain
# output and NOT part of the content address (gains-only, Rule #67 excludes
# provenance). It is authored into the catalog sidecar; a regenerate rebuilds
# the schedule dict fresh from the designer and would otherwise silently drop
# it. These fields are carried forward across the transaction so the
# J-GNC-GAIN-SCHEDULING-MASTER Session 1 migration survives regen (Rule #36/#88).
_RUNTIME_POLICY_FIELDS: tuple[str, ...] = (
    "runtime_default",
    "runtime_default_reason",
)


def _preserve_runtime_policy(json_path: Path, data: dict[str, Any]) -> None:
    """Carry forward operator-authored run-policy from the prior sidecar.

    ``runtime_default`` / ``runtime_default_reason`` describe the catalog's
    Static⟷Schedule runtime default (read by ``gain_schedule_loader`` and the
    mode/telemetry surface), not the designed gains. When the incoming ``data``
    does not already carry a policy field but the on-disk sidecar does, the
    on-disk value is preserved so a regenerate does not reset the migration
    (Session 1 durability). A value the caller set explicitly is never
    overridden. Missing/corrupt prior sidecar ⇒ no-op (the field simply stays
    absent, which the loader reads as the static default).
    """
    if all(field in data for field in _RUNTIME_POLICY_FIELDS):
        return
    try:
        prior = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(prior, dict):
        return
    for field in _RUNTIME_POLICY_FIELDS:
        if field not in data and isinstance(prior.get(field), str):
            data[field] = prior[field]


def resolve_dependency_files(
    rocket_dir: Path, candidates: tuple[str, ...] = DEFAULT_DEPENDENCY_FILES
) -> tuple[str, ...]:
    """Return the subset of ``candidates`` that exist under ``rocket_dir``.

    Lets a rocket that lacks (say) ``fin_deflection_coeffs.csv`` still pin the
    inputs it does have, while remaining fail-loud (``GainArtifactError``) if
    the mandatory vehicle record is absent — the artifact must be traceable to
    a vehicle (Rule #67). The order of ``candidates`` is preserved so the
    pinned set is deterministic (Rule #20).
    """
    present = tuple(name for name in candidates if (rocket_dir / name).is_file())
    if _MANDATORY_DEPENDENCY not in present:
        raise GainArtifactError(
            f"mandatory dependency '{_MANDATORY_DEPENDENCY}' not found under "
            f"{rocket_dir} — cannot pin an artifact without its vehicle record")
    return present


def commit_pid_cascade_bundle(
    rocket_dir: Path,
    data: dict[str, Any],
    *,
    dependency_files: tuple[str, ...] = DEFAULT_DEPENDENCY_FILES,
    decoder: Optional[Callable[[bytes], DecodedSchedule]] = None,
) -> ArtifactManifest:
    """Run the full §9.2 transaction for a pid-cascade ``gain_table.json`` dict.

    Steps (any failure ⇒ ``GainArtifactError``, no file mutated up to that
    point beyond the atomically-renamed json/bin — the manifest is the commit
    marker so a torn write is detectable, Rule #13):

      1. validate controller + every anchor's 12 gains (§9.3 envelope).
      2. pack ``JPID`` via the single-source packer (Rule #23).
      3. decode + semantic-parity (Rule #14).
      4. pin dependency hashes (Rule #67).
      5. content-address the schedule (Rule #20).
      6. atomic-write ``gain_table.json`` + ``gain_table.bin`` + the
         ``gain_table_artifact.json`` manifest (LAST = commit marker).

    ``data`` is stamped in place with the binary ``sha256`` + ``artifact_id``
    so the returned JSON view matches what was written. Returns the manifest.
    """
    view = _PidCascadeScheduleView(data)
    if view.controller_kind != "pid-cascade":
        raise GainArtifactError(
            f"commit_pid_cascade_bundle requires controller_kind 'pid-cascade', "
            f"got {view.controller_kind!r}")
    if view.failure_count > 0:
        raise GainArtifactError(
            f"cannot commit a schedule with {view.failure_count} failed anchor(s) "
            "— a runnable artifact requires every anchor designed (Rule #38)")
    # 1. §9.3 envelope — every anchor, every gain.
    for idx, a in enumerate(view.anchors):
        gains = {name: getattr(a, name) for name in GAIN_FIELDS}
        missing = [n for n, v in gains.items() if v is None]
        if missing:
            raise GainArtifactError(
                f"anchor[{idx}] missing gain field(s) {missing} — incomplete "
                "schedule cannot be committed")
        validate_pid_gain_fields(gains)
    # 2. pack.
    blob = _bgs.pack_pid_cascade_schedule_to_bytes(view)
    jpid_sha = hashlib.sha256(blob).hexdigest()
    # 3. decode-parity.
    decoded_sha = verify_decode_parity(blob, view, decoder=decoder)
    # 4. dependency pin.
    deps = dependency_hashes(rocket_dir, dependency_files)
    # 5. content-address.
    artifact_id = content_address(view)
    # Carry forward operator-authored run-policy (runtime_default) so a
    # regenerate — which rebuilds `data` fresh from the designer — does not
    # silently drop the catalog's Static⟷Schedule default (Session 1).
    _preserve_runtime_policy(rocket_dir / "gain_table.json", data)
    # Stamp the JSON so the written sidecar matches the binary + manifest.
    data["sha256"] = jpid_sha
    data["artifact_id"] = artifact_id
    json_bytes = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    json_sha = hashlib.sha256(json_bytes).hexdigest()
    manifest = ArtifactManifest(
        artifact_id=artifact_id,
        controller_kind=view.controller_kind,
        jpid_sha256=jpid_sha,
        json_sha256=json_sha,
        decoded_semantic_sha256=decoded_sha,
        dependency_hashes=deps,
    )
    manifest_bytes = (
        json.dumps(manifest.to_json_dict(), indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    # 6. atomic write — json + bin first, manifest LAST (commit marker).
    _atomic_write(rocket_dir / "gain_table.json", json_bytes)
    _atomic_write(rocket_dir / "gain_table.bin", blob)
    _atomic_write(rocket_dir / "gain_table_artifact.json", manifest_bytes)
    return manifest


def verify_bundle_integrity(rocket_dir: Path) -> ArtifactManifest:
    """Re-load a committed bundle and assert the manifest hashes still hold.

    Fail-loud (``GainArtifactError``) if the manifest is missing, or if the
    on-disk ``gain_table.json`` / ``gain_table.bin`` no longer hash to the
    pinned values (a torn write, a tamper, or an out-of-band JSON edit that
    skipped the transaction — the §0.7 divergence this whole module closes).
    Returns the manifest on success.
    """
    mpath = rocket_dir / "gain_table_artifact.json"
    if not mpath.is_file():
        raise GainArtifactError(
            f"no gain_table_artifact.json under {rocket_dir} — bundle not committed")
    m = json.loads(mpath.read_text(encoding="utf-8"))
    jpath = rocket_dir / "gain_table.json"
    bpath = rocket_dir / "gain_table.bin"
    if not jpath.is_file() or not bpath.is_file():
        raise GainArtifactError("committed manifest but missing json/bin file(s)")
    json_sha = hashlib.sha256(jpath.read_bytes()).hexdigest()
    bin_sha = hashlib.sha256(bpath.read_bytes()).hexdigest()
    if json_sha != m.get("json_sha256"):
        raise GainArtifactError(
            f"gain_table.json hash drift: {json_sha} != pinned {m.get('json_sha256')}")
    if bin_sha != m.get("jpid_sha256"):
        raise GainArtifactError(
            f"gain_table.bin hash drift: {bin_sha} != pinned {m.get('jpid_sha256')}")
    # Re-decode + re-parity the binary against itself (CRC + structure).
    unpack_pid_cascade_schedule_from_bytes(bpath.read_bytes())
    return ArtifactManifest(
        artifact_id=m["artifact_id"],
        controller_kind=m["controller_kind"],
        jpid_sha256=m["jpid_sha256"],
        json_sha256=m["json_sha256"],
        decoded_semantic_sha256=m["decoded_semantic_sha256"],
        dependency_hashes=dict(m.get("dependency_hashes", {})),
    )
