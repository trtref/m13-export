"""G5 — J-GNC-GAIN-SCHEDULING-MASTER Session 5 acceptance suite.

Covers the §9 gate: JPID codec round-trip parity, byte-flip → CRC failure,
atomic transaction leaves no half-write under fault injection, content-address
stability + dependency invalidation, and the §9.3 physical envelope (a real
negative positional gain from §0.2 is rejected). Pure byte-level tests on
temp dirs — fast, no catalog mutation, no pybind (Rule #14 layout parity is
cross-checked against the C++ header constants via the shared packer module).

@req SR-CTL-GAIN-ARTIFACT-001 Rule #12 Rule #13 Rule #14 Rule #20 Rule #32
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve()
_PY_GLUE = _HERE.parents[1]
_SERVER = _PY_GLUE / "m13_py" / "server"
for _p in (str(_PY_GLUE), str(_SERVER)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gain_artifact as ga  # noqa: E402
import tools.build_gain_schedule as bgs  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_data(
    mach_count: int = 2,
    alt_count: int = 2,
    gain_base: float = 1.0,
    negative_cell: tuple[int, int, str, float] | None = None,
) -> dict:
    """Build a complete pid-cascade ``gain_table.json`` dict with valid gains."""
    anchors = []
    for im in range(mach_count):
        for ia in range(alt_count):
            entry = {
                "i_mach": im,
                "i_alt": ia,
                "mach": 0.3 + 0.2 * im,
                "altitude_m": 1000.0 * ia,
            }
            for k, name in enumerate(ga.GAIN_FIELDS):
                entry[name] = gain_base + 0.1 * k + 0.01 * (im * alt_count + ia)
            if negative_cell is not None:
                nim, nia, field, val = negative_cell
                if im == nim and ia == nia:
                    entry[field] = val
            anchors.append(entry)
    return {
        "controller_kind": "pid-cascade",
        "mach_count": mach_count,
        "altitude_count": alt_count,
        "anchors": anchors,
    }


def _seed_deps(d: Path, *, aero: bytes = b"mach,cn\n0.3,1.0\n") -> None:
    (d / "rocket_properties.yaml").write_text("meta:\n  id: test\n")
    (d / "aero_coeffs.csv").write_bytes(aero)
    (d / "fin_deflection_coeffs.csv").write_text("x\n")
    (d / "damping_coeffs.csv").write_text("y\n")


# ---------------------------------------------------------------------------
# §9.2 — codec round-trip parity (Rule #14)
# ---------------------------------------------------------------------------
def test_pack_unpack_roundtrip_bit_exact() -> None:
    data = _make_data(3, 4)
    view = ga._PidCascadeScheduleView(data)
    blob = bgs.pack_pid_cascade_schedule_to_bytes(view)
    dec = ga.unpack_pid_cascade_schedule_from_bytes(blob)
    assert dec.mach_count == 3 and dec.altitude_count == 4
    assert len(dec.anchors) == 12
    for src, d in zip(view.anchors, dec.anchors):
        assert d.mach == src.mach
        assert d.altitude_m == src.altitude_m
        for j, name in enumerate(ga.GAIN_FIELDS):
            assert d.gains[j] == float(getattr(src, name))


def test_verify_decode_parity_returns_semantic_hash() -> None:
    view = ga._PidCascadeScheduleView(_make_data())
    blob = bgs.pack_pid_cascade_schedule_to_bytes(view)
    sha = ga.verify_decode_parity(blob, view)
    assert isinstance(sha, str) and len(sha) == 64
    # Deterministic (Rule #20).
    assert ga.verify_decode_parity(blob, view) == sha


def test_decode_parity_detects_anchor_count_drift() -> None:
    view = ga._PidCascadeScheduleView(_make_data())
    blob = bgs.pack_pid_cascade_schedule_to_bytes(view)

    def short_decoder(b: bytes) -> ga.DecodedSchedule:
        full = ga.unpack_pid_cascade_schedule_from_bytes(b)
        return ga.DecodedSchedule(full.mach_count, full.altitude_count, full.anchors[:-1])

    with pytest.raises(ga.GainArtifactError, match="anchor-count mismatch"):
        ga.verify_decode_parity(blob, view, decoder=short_decoder)


# ---------------------------------------------------------------------------
# §9.2 — byte-flip → CRC failure (tamper detection, Rule #13)
# ---------------------------------------------------------------------------
def test_byte_flip_trips_crc() -> None:
    view = ga._PidCascadeScheduleView(_make_data())
    blob = bytearray(bgs.pack_pid_cascade_schedule_to_bytes(view))
    blob[ga._HEADER_SIZE + 8] ^= 0xFF  # flip a gain byte
    with pytest.raises(ga.GainArtifactError, match="CRC32 mismatch"):
        ga.unpack_pid_cascade_schedule_from_bytes(bytes(blob))


def test_bad_magic_rejected() -> None:
    blob = bytearray(bgs.pack_pid_cascade_schedule_to_bytes(
        ga._PidCascadeScheduleView(_make_data())))
    struct.pack_into("<I", blob, 0, 0xDEADBEEF)
    with pytest.raises(ga.GainArtifactError, match="bad magic"):
        ga.unpack_pid_cascade_schedule_from_bytes(bytes(blob))


def test_truncated_blob_rejected() -> None:
    with pytest.raises(ga.GainArtifactError, match="too short"):
        ga.unpack_pid_cascade_schedule_from_bytes(b"JPID")


def test_length_mismatch_rejected() -> None:
    blob = bytearray(bgs.pack_pid_cascade_schedule_to_bytes(
        ga._PidCascadeScheduleView(_make_data())))
    blob.extend(b"\x00" * 8)  # trailing garbage
    with pytest.raises(ga.GainArtifactError, match="length"):
        ga.unpack_pid_cascade_schedule_from_bytes(bytes(blob))


# ---------------------------------------------------------------------------
# §9.3 — physical envelope (negative positional gain, Rule #32, §0.2)
# ---------------------------------------------------------------------------
def test_negative_positional_gain_rejected() -> None:
    # The exact founding §0.2 defect: a hand-edited k_att_roll = -2.9.
    with pytest.raises(ga.GainArtifactError, match="negative gain"):
        ga.validate_pid_gain_value(-2.9, "pid_k_att_roll")


def test_zero_gain_allowed_rolloff() -> None:
    # Roll-off (all zeros) is the valid lower boundary (Rule #104 wingless).
    ga.validate_pid_gain_value(0.0, "pid_kp_rate_roll")
    ga.validate_pid_gain_fields({n: 0.0 for n in ga.GAIN_FIELDS})


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 1.0e9, True])
def test_nonfinite_and_oversize_and_bool_rejected(bad: object) -> None:
    with pytest.raises(ga.GainArtifactError):
        ga.validate_pid_gain_value(bad, "pid_kp_rate_pitch")


def test_commit_rejects_negative_anchor() -> None:
    data = _make_data(negative_cell=(0, 1, "pid_k_att_roll", -2.9))
    with pytest.raises(ga.GainArtifactError, match="negative gain"):
        ga.commit_pid_cascade_bundle(Path("/nonexistent"), data)


# ---------------------------------------------------------------------------
# §9.2 — atomic transaction: no half-write under fault injection (Rule #13)
# ---------------------------------------------------------------------------
def test_atomic_commit_writes_all_three(tmp_path: Path) -> None:
    _seed_deps(tmp_path)
    m = ga.commit_pid_cascade_bundle(tmp_path, _make_data())
    assert (tmp_path / "gain_table.json").is_file()
    assert (tmp_path / "gain_table.bin").is_file()
    assert (tmp_path / "gain_table_artifact.json").is_file()
    assert m.artifact_id.startswith("jpid-")
    assert set(m.dependency_hashes) == set(ga.DEFAULT_DEPENDENCY_FILES)


def test_parity_failure_leaves_no_file(tmp_path: Path) -> None:
    _seed_deps(tmp_path)

    def bad_decoder(b: bytes) -> ga.DecodedSchedule:
        full = ga.unpack_pid_cascade_schedule_from_bytes(b)
        return ga.DecodedSchedule(full.mach_count, full.altitude_count, full.anchors[:-1])

    with pytest.raises(ga.GainArtifactError):
        ga.commit_pid_cascade_bundle(tmp_path, _make_data(), decoder=bad_decoder)
    assert list(tmp_path.glob("gain_table*")) == []


def test_missing_dependency_aborts_before_write(tmp_path: Path) -> None:
    # rocket_properties.yaml present but an explicit dep list names a missing file.
    (tmp_path / "rocket_properties.yaml").write_text("meta:\n  id: x\n")
    with pytest.raises(ga.GainArtifactError, match="not found"):
        ga.commit_pid_cascade_bundle(
            tmp_path, _make_data(),
            dependency_files=("rocket_properties.yaml", "aero_coeffs.csv"))
    assert list(tmp_path.glob("gain_table*")) == []


def test_incomplete_anchor_rejected(tmp_path: Path) -> None:
    _seed_deps(tmp_path)
    data = _make_data()
    del data["anchors"][0]["pid_k_att_roll"]  # drop a gain
    with pytest.raises(ga.GainArtifactError, match="missing gain field"):
        ga.commit_pid_cascade_bundle(tmp_path, data)
    assert list(tmp_path.glob("gain_table*")) == []


# ---------------------------------------------------------------------------
# §9.1 / §5.5 — content addressing + dependency invalidation (Rule #20/#67)
# ---------------------------------------------------------------------------
def test_content_address_stable_for_same_schedule() -> None:
    a = ga.content_address(ga._PidCascadeScheduleView(_make_data()))
    b = ga.content_address(ga._PidCascadeScheduleView(_make_data()))
    assert a == b


def test_content_address_changes_with_gain() -> None:
    base = ga.content_address(ga._PidCascadeScheduleView(_make_data(gain_base=1.0)))
    diff = ga.content_address(ga._PidCascadeScheduleView(_make_data(gain_base=2.0)))
    assert base != diff


def test_dependency_change_yields_new_dep_hash(tmp_path: Path) -> None:
    _seed_deps(tmp_path)
    m1 = ga.commit_pid_cascade_bundle(tmp_path, _make_data())
    # Same schedule → same artifact_id (content-addressed on gains only).
    _seed_deps(tmp_path, aero=b"mach,cn\n0.3,9.9\n")  # dependency changed
    m2 = ga.commit_pid_cascade_bundle(tmp_path, _make_data())
    assert m1.artifact_id == m2.artifact_id  # gains identical
    assert m1.dependency_hashes["aero_coeffs.csv"] != m2.dependency_hashes["aero_coeffs.csv"]


# ---------------------------------------------------------------------------
# Integrity re-verification (torn-write / out-of-band edit detection)
# ---------------------------------------------------------------------------
def test_verify_bundle_integrity_roundtrip(tmp_path: Path) -> None:
    _seed_deps(tmp_path)
    m = ga.commit_pid_cascade_bundle(tmp_path, _make_data())
    m2 = ga.verify_bundle_integrity(tmp_path)
    assert m2.artifact_id == m.artifact_id
    assert m2.jpid_sha256 == m.jpid_sha256


def test_verify_integrity_detects_bin_tamper(tmp_path: Path) -> None:
    _seed_deps(tmp_path)
    ga.commit_pid_cascade_bundle(tmp_path, _make_data())
    b = tmp_path / "gain_table.bin"
    raw = bytearray(b.read_bytes())
    raw[ga._HEADER_SIZE + 8] ^= 0xFF
    b.write_bytes(bytes(raw))
    with pytest.raises(ga.GainArtifactError, match="hash drift"):
        ga.verify_bundle_integrity(tmp_path)


def test_verify_integrity_detects_out_of_band_json_edit(tmp_path: Path) -> None:
    # The §0.7 divergence class: a JSON edit that skipped the transaction.
    _seed_deps(tmp_path)
    ga.commit_pid_cascade_bundle(tmp_path, _make_data())
    j = tmp_path / "gain_table.json"
    doc = json.loads(j.read_text())
    doc["anchors"][0]["pid_kp_rate_pitch"] = 999.0
    j.write_text(json.dumps(doc, indent=2) + "\n")
    with pytest.raises(ga.GainArtifactError, match="hash drift"):
        ga.verify_bundle_integrity(tmp_path)


def test_verify_integrity_missing_manifest(tmp_path: Path) -> None:
    _seed_deps(tmp_path)
    with pytest.raises(ga.GainArtifactError, match="not committed"):
        ga.verify_bundle_integrity(tmp_path)


# ---------------------------------------------------------------------------
# Dependency resolver (Rule #67)
# ---------------------------------------------------------------------------
def test_resolve_deps_filters_missing_optional(tmp_path: Path) -> None:
    (tmp_path / "rocket_properties.yaml").write_text("x\n")
    (tmp_path / "aero_coeffs.csv").write_text("y\n")
    got = ga.resolve_dependency_files(tmp_path)
    assert "rocket_properties.yaml" in got
    assert "aero_coeffs.csv" in got
    assert "fin_deflection_coeffs.csv" not in got  # absent → filtered


def test_resolve_deps_requires_vehicle_record(tmp_path: Path) -> None:
    (tmp_path / "aero_coeffs.csv").write_text("y\n")
    with pytest.raises(ga.GainArtifactError, match="mandatory dependency"):
        ga.resolve_dependency_files(tmp_path)


# ---------------------------------------------------------------------------
# Session 1 durability — run-policy (runtime_default) survives regen/commit.
# ---------------------------------------------------------------------------

def test_commit_preserves_runtime_default_across_regen(tmp_path: Path) -> None:
    """A prior sidecar's ``runtime_default`` must survive a fresh commit.

    A regenerate rebuilds the schedule dict from the designer (no policy
    fields). Without carry-forward the catalog's Static⟷Schedule default would
    silently reset on every regen (J-GNC-GAIN-SCHEDULING-MASTER Session 1).
    """
    _seed_deps(tmp_path)
    # Seed a committed bundle carrying an explicit run-policy.
    seeded = _make_data()
    seeded["runtime_default"] = "static"
    seeded["runtime_default_reason"] = "acceptance verified on static baseline"
    ga.commit_pid_cascade_bundle(tmp_path, seeded)
    # A regenerate hands in a FRESH dict with no policy fields.
    fresh = _make_data(gain_base=2.0)
    assert "runtime_default" not in fresh
    ga.commit_pid_cascade_bundle(tmp_path, fresh)
    on_disk = json.loads((tmp_path / "gain_table.json").read_text())
    assert on_disk["runtime_default"] == "static"
    assert on_disk["runtime_default_reason"] == (
        "acceptance verified on static baseline")


def test_commit_does_not_override_explicit_runtime_default(tmp_path: Path) -> None:
    """An explicit policy in the incoming ``data`` is never overridden."""
    _seed_deps(tmp_path)
    seeded = _make_data()
    seeded["runtime_default"] = "static"
    ga.commit_pid_cascade_bundle(tmp_path, seeded)
    # Caller now explicitly promotes to schedule — carry-forward must NOT
    # clobber the caller's value with the on-disk one.
    promoted = _make_data(gain_base=2.0)
    promoted["runtime_default"] = "schedule"
    ga.commit_pid_cascade_bundle(tmp_path, promoted)
    on_disk = json.loads((tmp_path / "gain_table.json").read_text())
    assert on_disk["runtime_default"] == "schedule"


def test_commit_without_policy_stays_absent(tmp_path: Path) -> None:
    """No prior policy + none supplied ⇒ field stays absent (static default)."""
    _seed_deps(tmp_path)
    ga.commit_pid_cascade_bundle(tmp_path, _make_data())
    on_disk = json.loads((tmp_path / "gain_table.json").read_text())
    assert "runtime_default" not in on_disk

