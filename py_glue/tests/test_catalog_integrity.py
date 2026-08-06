"""J-R7.RULE68.1 — Catalog Source-of-Truth Integrity tests (Rule #68).

Rule #68 (Source-of-Truth Integrity Discipline) — the catalog files
that every re-clone reads from (`web/public/data/rocket_models/`)
MUST be hash-verified between CI and runtime, so a post-CI tampering
of a safety-critical CSV (e.g. `aero_coeffs.csv`) is caught BEFORE it
gets folded into a new `signed_manifest` as the new "truth".

These tests complement:

  * `test_vehicles_provenance.py` (Rule #67 — proves the signed_hash
    covers the catalog snapshot at sign time)
  * `test_vehicles.py` (legacy CRUD + completeness checks)

by exercising the catalog-side integrity contract:

  1. The manifest builder is deterministic — same catalog content
     produces a byte-identical `catalog_manifest.json`.
  2. Modifying / adding / removing a single file moves the
     `catalog_root_sha256`.
  3. The CI gate (`check_catalog_integrity.py`) detects every kind
     of drift and exits non-zero.
  4. The runtime hook (`verify_rocket_integrity`) raises
     `CatalogTamperedError` on drift — and that error surfaces as
     HTTP 422 from the `/sign` endpoint.
  5. Missing manifest behaves correctly in strict (`JIHAD_CATALOG_STRICT=1`)
     vs lax modes — fail loud vs no-op respectively.
  6. Dotfiles + the auto-generated JSON sidecar are ignored (otherwise
     the manifest would drift on every YAML edit, defeating the point).

Test isolation: every test points `JIHAD_CATALOG_PATH` +
`JIHAD_CATALOG_MANIFEST_PATH` at per-test temp directories so the
production catalog is never touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterator

import pytest

# Pin the audit signing key + audit DB path BEFORE importing the server
# modules — `vehicles.py` transitively imports `audit.py` which loads the
# key at module import time.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, catalog_integrity, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_BUILD = REPO_ROOT / "tools" / "build_catalog_manifest.py"
TOOL_CHECK = REPO_ROOT / "tools" / "check_catalog_integrity.py"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def _seed_catalog(catalog: Path) -> None:
    """Plant two synthetic rockets (alpha single-stage + beta multi-stage)
    matching the shape of the production catalog so the manifest tests
    exercise both the flat + nested-stage paths."""
    alpha = catalog / "alpha"
    alpha.mkdir()
    (alpha / "rocket_properties.yaml").write_text(
        "meta:\n  id: alpha\n  display_name: Alpha\n", encoding="utf-8"
    )
    (alpha / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.42\n1.0,0.39\n", encoding="utf-8"
    )
    (alpha / "thrust_curve.csv").write_text(
        "t_s,thrust_n\n0,5000\n1,5000\n", encoding="utf-8"
    )
    # The auto-generated JSON sidecar — MUST be ignored by the manifest
    # walker (otherwise every YAML edit + regenerate would also move the
    # manifest, defeating Rule #68's "only intentional change" contract).
    (alpha / "rocket_properties.json").write_text("{}\n", encoding="utf-8")
    # Derived gain-schedule caches — MUST also be ignored so a forked /
    # sandbox model can regenerate its schedule without tampering the locked
    # source catalog (J-R-CTRL-1-WIRE-pid-cascade fork-decouple). The schedule
    # is `derived: true` from the sealed aero + guarded by check_gain_table_parity.
    (alpha / "gain_table.json").write_text('{"derived": true}\n', encoding="utf-8")
    (alpha / "gain_table.bin").write_bytes(b"JPID\x00\x00\x00\x00")
    # Dotfile noise — also MUST be ignored.
    (alpha / ".DS_Store").write_text("os noise\n", encoding="utf-8")

    beta = catalog / "beta"
    beta.mkdir()
    (beta / "rocket_properties.yaml").write_text(
        "meta:\n  id: beta\n  display_name: Beta\n", encoding="utf-8"
    )
    booster = beta / "stages" / "booster"
    booster.mkdir(parents=True)
    (booster / "thrust_curve.csv").write_text(
        "t_s,thrust_n\n0,8000\n1,8000\n", encoding="utf-8"
    )
    warhead = beta / "stages" / "warhead"
    warhead.mkdir(parents=True)
    (warhead / "thrust_curve.csv").write_text(
        "t_s,thrust_n\n0,2000\n1,2000\n", encoding="utf-8"
    )


@pytest.fixture()
def catalog_env(tmp_path, monkeypatch) -> Iterator[tuple[Path, Path]]:
    """Per-test catalog + manifest path + JIHAD_* env overrides."""
    catalog = tmp_path / "rocket_models"
    catalog.mkdir()
    _seed_catalog(catalog)
    manifest = tmp_path / "catalog_manifest.json"

    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog))
    monkeypatch.setenv("JIHAD_CATALOG_MANIFEST_PATH", str(manifest))
    # Default off — tests that need strict mode opt in.
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)

    # Reset vehicle + audit stores so sign-tests have a clean slate.
    vehicles._reset_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()

    yield catalog, manifest

    vehicles._reset_for_tests()
    audit._reset_for_tests()


@pytest.fixture()
def http_client(catalog_env) -> TestClient:  # noqa: ARG001
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login", json={"username": "operator", "password": "operator"}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _run_tool(tool: Path, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(tool), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )


# ---------------------------------------------------------------------------
# Pure helper tests (no HTTP)
# ---------------------------------------------------------------------------
def test_manifest_walk_skips_dotfiles_and_json_sidecar(catalog_env):
    """The manifest walker MUST ignore `.DS_Store` (OS noise),
    `rocket_properties.json` (auto-generated sidecar), and the derived
    gain-schedule caches `gain_table.{json,bin}`. Otherwise the manifest
    drifts for cosmetic reasons + every YAML edit / schedule regenerate
    triggers spurious drift (defeating Rule #68's "only intentional change"
    contract + binding a forked model to the locked source catalog)."""
    m = catalog_integrity.compute_catalog_manifest()
    alpha = m.rockets["alpha"]
    paths = set(alpha.files)
    assert ".DS_Store" not in paths
    assert "rocket_properties.json" not in paths
    # Derived gain-schedule caches are excluded (fork-decouple).
    assert "gain_table.json" not in paths
    assert "gain_table.bin" not in paths
    # 3 real source files only: yaml + 2 csv.
    assert paths == {"rocket_properties.yaml", "aero_coeffs.csv", "thrust_curve.csv"}


def test_gain_table_regeneration_does_not_tamper_catalog(catalog_env):
    """Regenerating a gain schedule into a SEALED rocket folder (what the
    regenerate endpoint / a forked model does) must NOT trip the tamper gate
    — the derived cache is excluded from the seal (J-R-CTRL-1-WIRE-pid-cascade
    fork-decouple). Mirrors the operator workflow: seal manifest, then author
    a schedule, then verify the catalog still matches."""
    manifest = catalog_integrity.compute_catalog_manifest()
    # Author a fresh schedule into alpha AFTER sealing (overwrite the fixture's
    # placeholder with new bytes — a real regenerate produces different bytes).
    root = catalog_integrity.catalog_root()
    (root / "alpha" / "gain_table.json").write_text(
        '{"derived": true, "controller_kind": "pid-cascade", "anchor_count": 9}\n',
        encoding="utf-8",
    )
    (root / "alpha" / "gain_table.bin").write_bytes(b"JPID" + b"\x01" * 64)
    # The catalog must STILL match the manifest — no drift from the cache.
    recomputed = catalog_integrity.compute_catalog_manifest()
    assert (
        recomputed.rockets["alpha"].root_sha256
        == manifest.rockets["alpha"].root_sha256
    )
    assert recomputed.catalog_root_sha256 == manifest.catalog_root_sha256


def test_manifest_is_deterministic(catalog_env):
    """Two runs on an unchanged catalog MUST produce identical
    `catalog_root_sha256` + identical per-rocket fingerprints."""
    m1 = catalog_integrity.compute_catalog_manifest()
    m2 = catalog_integrity.compute_catalog_manifest()
    assert m1.catalog_root_sha256 == m2.catalog_root_sha256
    assert set(m1.rockets) == set(m2.rockets)
    for rid in m1.rockets:
        assert m1.rockets[rid].root_sha256 == m2.rockets[rid].root_sha256
        assert m1.rockets[rid].files == m2.rockets[rid].files


def test_manifest_walks_multi_stage_subdirectories(catalog_env):
    """The `beta` rocket has `stages/booster/thrust_curve.csv` +
    `stages/warhead/thrust_curve.csv`. The manifest MUST include
    them with POSIX paths (no backslashes regardless of OS)."""
    m = catalog_integrity.compute_catalog_manifest()
    beta = m.rockets["beta"]
    assert "stages/booster/thrust_curve.csv" in beta.files
    assert "stages/warhead/thrust_curve.csv" in beta.files
    for p in beta.files:
        assert "\\" not in p


def test_global_root_hash_changes_on_modification(catalog_env):
    catalog, _ = catalog_env
    before = catalog_integrity.compute_catalog_manifest()
    (catalog / "alpha" / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.99\n1.0,0.99\n", encoding="utf-8"
    )
    after = catalog_integrity.compute_catalog_manifest()
    assert before.catalog_root_sha256 != after.catalog_root_sha256
    assert before.rockets["alpha"].root_sha256 != after.rockets["alpha"].root_sha256
    # Only alpha moved.
    assert before.rockets["beta"].root_sha256 == after.rockets["beta"].root_sha256


def test_global_root_hash_changes_on_added_rocket(catalog_env):
    catalog, _ = catalog_env
    before = catalog_integrity.compute_catalog_manifest()
    new = catalog / "gamma"
    new.mkdir()
    (new / "rocket_properties.yaml").write_text("meta:\n  id: gamma\n", encoding="utf-8")
    after = catalog_integrity.compute_catalog_manifest()
    assert before.catalog_root_sha256 != after.catalog_root_sha256
    assert "gamma" in after.rockets
    assert "gamma" not in before.rockets


def test_global_root_hash_changes_on_removed_rocket(catalog_env):
    catalog, _ = catalog_env
    before = catalog_integrity.compute_catalog_manifest()
    import shutil
    shutil.rmtree(catalog / "beta")
    after = catalog_integrity.compute_catalog_manifest()
    assert before.catalog_root_sha256 != after.catalog_root_sha256
    assert "beta" not in after.rockets


def test_load_round_trip(catalog_env):
    """Build → write → load MUST yield an equal CatalogManifest."""
    _, manifest_path = catalog_env
    fresh = catalog_integrity.compute_catalog_manifest()
    catalog_integrity.write_manifest(fresh)
    loaded = catalog_integrity.load_manifest()
    assert loaded.catalog_root_sha256 == fresh.catalog_root_sha256
    assert set(loaded.rockets) == set(fresh.rockets)
    for rid in fresh.rockets:
        assert loaded.rockets[rid].root_sha256 == fresh.rockets[rid].root_sha256
        assert loaded.rockets[rid].files == fresh.rockets[rid].files


def test_load_raises_missing_when_file_absent(catalog_env):
    _, manifest_path = catalog_env
    assert not manifest_path.exists()
    with pytest.raises(catalog_integrity.CatalogManifestMissingError) as exc_info:
        catalog_integrity.load_manifest()
    assert str(manifest_path) in str(exc_info.value)


def test_load_raises_integrity_on_malformed_json(catalog_env):
    _, manifest_path = catalog_env
    manifest_path.write_text("not-json{", encoding="utf-8")
    with pytest.raises(catalog_integrity.CatalogIntegrityError):
        catalog_integrity.load_manifest()


# ---------------------------------------------------------------------------
# Diff + verify_catalog_against_manifest tests
# ---------------------------------------------------------------------------
def test_verify_no_drift_returns_empty(catalog_env):
    fresh = catalog_integrity.compute_catalog_manifest()
    catalog_integrity.write_manifest(fresh)
    drift = catalog_integrity.verify_catalog_against_manifest(fresh)
    assert drift == []


def test_verify_detects_modified_file(catalog_env):
    catalog, _ = catalog_env
    sealed = catalog_integrity.compute_catalog_manifest()
    catalog_integrity.write_manifest(sealed)
    (catalog / "alpha" / "thrust_curve.csv").write_text(
        "t_s,thrust_n\n0,9999\n1,9999\n", encoding="utf-8"
    )
    drift = catalog_integrity.verify_catalog_against_manifest(sealed)
    assert len(drift) == 1
    assert drift[0].rocket_id == "alpha"
    assert drift[0].path == "thrust_curve.csv"
    assert drift[0].change_kind == "modified"
    assert drift[0].expected_sha256 != drift[0].actual_sha256


def test_verify_detects_added_file(catalog_env):
    catalog, _ = catalog_env
    sealed = catalog_integrity.compute_catalog_manifest()
    (catalog / "alpha" / "damping.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    drift = catalog_integrity.verify_catalog_against_manifest(sealed)
    paths = [(d.rocket_id, d.path, d.change_kind) for d in drift]
    assert ("alpha", "damping.csv", "added") in paths


def test_verify_detects_removed_file(catalog_env):
    catalog, _ = catalog_env
    sealed = catalog_integrity.compute_catalog_manifest()
    (catalog / "alpha" / "aero_coeffs.csv").unlink()
    drift = catalog_integrity.verify_catalog_against_manifest(sealed)
    paths = [(d.rocket_id, d.path, d.change_kind) for d in drift]
    assert ("alpha", "aero_coeffs.csv", "removed") in paths


def test_verify_detects_added_rocket(catalog_env):
    catalog, _ = catalog_env
    sealed = catalog_integrity.compute_catalog_manifest()
    new = catalog / "gamma"
    new.mkdir()
    (new / "rocket_properties.yaml").write_text("meta:\n  id: gamma\n", encoding="utf-8")
    drift = catalog_integrity.verify_catalog_against_manifest(sealed)
    rocket_ids = {d.rocket_id for d in drift}
    assert "gamma" in rocket_ids
    assert all(d.change_kind == "added" for d in drift if d.rocket_id == "gamma")


def test_verify_detects_removed_rocket(catalog_env):
    catalog, _ = catalog_env
    sealed = catalog_integrity.compute_catalog_manifest()
    import shutil
    shutil.rmtree(catalog / "beta")
    drift = catalog_integrity.verify_catalog_against_manifest(sealed)
    rocket_ids = {d.rocket_id for d in drift}
    assert "beta" in rocket_ids
    assert all(d.change_kind == "removed" for d in drift if d.rocket_id == "beta")


# ---------------------------------------------------------------------------
# verify_rocket_integrity runtime hook tests
# ---------------------------------------------------------------------------
def test_runtime_verify_passes_on_clean_catalog(catalog_env):
    catalog_integrity.write_manifest(catalog_integrity.compute_catalog_manifest())
    # Must not raise — happy path.
    catalog_integrity.verify_rocket_integrity("alpha")


def test_runtime_verify_raises_on_tampered_file(catalog_env):
    catalog, _ = catalog_env
    catalog_integrity.write_manifest(catalog_integrity.compute_catalog_manifest())
    (catalog / "alpha" / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.04\n", encoding="utf-8"
    )
    with pytest.raises(catalog_integrity.CatalogTamperedError) as exc_info:
        catalog_integrity.verify_rocket_integrity("alpha")
    assert "alpha" in str(exc_info.value)
    assert "modified:aero_coeffs.csv" in str(exc_info.value)


def test_runtime_verify_raises_on_unsealed_rocket(catalog_env):
    """A rocket on disk but NOT in the manifest is also drift —
    the operator added a rocket folder bypassing the manifest
    regeneration. The runtime MUST refuse to sign against it."""
    catalog, _ = catalog_env
    catalog_integrity.write_manifest(catalog_integrity.compute_catalog_manifest())
    new = catalog / "rogue"
    new.mkdir()
    (new / "rocket_properties.yaml").write_text("meta:\n  id: rogue\n", encoding="utf-8")
    with pytest.raises(catalog_integrity.CatalogTamperedError) as exc_info:
        catalog_integrity.verify_rocket_integrity("rogue")
    assert "rogue" in str(exc_info.value)
    assert "missing from the catalog manifest" in str(exc_info.value)


def test_runtime_verify_silent_when_manifest_missing_and_not_strict(catalog_env):
    """Dev shells (no manifest, no JIHAD_CATALOG_STRICT) must NOT
    gate sign — Rule #68 is opt-in for production. Verified by the
    call returning without raising."""
    # No manifest written; JIHAD_CATALOG_STRICT not set.
    catalog_integrity.verify_rocket_integrity("alpha")  # must not raise


def test_runtime_verify_raises_when_manifest_missing_and_strict(catalog_env, monkeypatch):
    """Production deploys set JIHAD_CATALOG_STRICT=1 — missing manifest
    becomes a loud failure (Rule #13)."""
    monkeypatch.setenv("JIHAD_CATALOG_STRICT", "1")
    with pytest.raises(catalog_integrity.CatalogManifestMissingError):
        catalog_integrity.verify_rocket_integrity("alpha")


# ---------------------------------------------------------------------------
# Sign endpoint integration — Rule #67 + Rule #68 interplay
# ---------------------------------------------------------------------------
def _make_valid_clone_draft(catalog_id: str, name: str = "MyClone") -> dict:
    """Minimal valid VehicleDraft (mirrors `test_vehicles_provenance.py`)."""
    return {
        "name": name,
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": catalog_id,
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5,
            "diameterM": 0.155,
            "finenessRatio": 9.677,
            "wallThicknessMm": 3.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "propulsion": {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 30.0,
                    },
                },
            }
        ],
    }


def _create(client: TestClient, token: str, draft: dict) -> dict:
    r = client.post("/api/vehicles", json=draft, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


def test_sign_succeeds_when_catalog_matches_manifest(http_client, catalog_env):  # noqa: ARG001
    """The happy path: seal the manifest, sign, expect 200 + a
    populated `signedManifest.catalogSnapshot`. Proves Rule #68
    doesn't break Rule #67 on the clean case."""
    catalog_integrity.write_manifest(catalog_integrity.compute_catalog_manifest())
    token = _login(http_client)
    rec = _create(http_client, token, _make_valid_clone_draft("alpha"))
    r = http_client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    assert r.status_code == 200, r.text
    assert r.json()["signedManifest"]["catalogSnapshot"]["catalogId"] == "alpha"


def test_sign_rejects_tampered_catalog_with_422(http_client, catalog_env):
    """The headline Rule #68 contract: an attacker / mis-edit modifies
    `aero_coeffs.csv` between CI (manifest sealed) and runtime (sign);
    the sign endpoint MUST 422 and name Rule #68 as the violated rule,
    not silently capture the tampered CSV into a new signed snapshot."""
    catalog, _ = catalog_env
    catalog_integrity.write_manifest(catalog_integrity.compute_catalog_manifest())
    # Tamper after manifest is sealed.
    (catalog / "alpha" / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.04\n1.0,0.04\n", encoding="utf-8"
    )
    token = _login(http_client)
    rec = _create(http_client, token, _make_valid_clone_draft("alpha"))
    r = http_client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "catalog tampered" in detail["message"]
    assert "Rule #68" in detail["rule"]
    assert "alpha" in detail["reason"]
    assert "modified:aero_coeffs.csv" in detail["reason"]


def test_sign_no_op_without_manifest_in_lax_mode(http_client, catalog_env):  # noqa: ARG001
    """Dev shells (no manifest, no strict env) MUST still sign cleanly —
    Rule #68 is layered on top of Rule #67 without breaking the
    legacy code path. Captured snapshot still equals the live disk."""
    # No manifest written.
    token = _login(http_client)
    rec = _create(http_client, token, _make_valid_clone_draft("alpha"))
    r = http_client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    assert r.status_code == 200, r.text


def test_sign_returns_503_in_strict_mode_without_manifest(http_client, catalog_env, monkeypatch):  # noqa: ARG001
    """Production deploys with `JIHAD_CATALOG_STRICT=1` MUST refuse to
    sign without a sealed manifest (HTTP 503 — service unavailable,
    not a client-side data problem)."""
    monkeypatch.setenv("JIHAD_CATALOG_STRICT", "1")
    token = _login(http_client)
    rec = _create(http_client, token, _make_valid_clone_draft("alpha"))
    r = http_client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    assert r.status_code == 503, r.text
    detail = r.json()["detail"]
    assert "Rule #68" in detail["rule"]
    assert "strict mode" in detail["message"]


def test_re_seal_after_intentional_change_reenables_sign(http_client, catalog_env):
    """The remediation path the gate documents: after an intentional
    edit, re-build the manifest, sign succeeds again. Proves the gate
    is recoverable + the contract isn't accidentally permanent."""
    catalog, _ = catalog_env
    catalog_integrity.write_manifest(catalog_integrity.compute_catalog_manifest())
    (catalog / "alpha" / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.50\n", encoding="utf-8"
    )
    # First attempt fails per the previous test.
    token = _login(http_client)
    rec = _create(http_client, token, _make_valid_clone_draft("alpha", name="A1"))
    r1 = http_client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    assert r1.status_code == 422
    # Operator re-seals (mirrors `python3 tools/build_catalog_manifest.py --write`).
    catalog_integrity.write_manifest(catalog_integrity.compute_catalog_manifest())
    rec2 = _create(http_client, token, _make_valid_clone_draft("alpha", name="A2"))
    r2 = http_client.post(f"/api/vehicles/{rec2['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    assert r2.status_code == 200, r2.text


# ---------------------------------------------------------------------------
# CLI tool integration — exercise the actual `tools/` scripts
# ---------------------------------------------------------------------------
def test_build_tool_write_then_check_passes(catalog_env):
    """End-to-end CLI: `build --write` then `check --check` MUST
    succeed back-to-back on an unmodified catalog."""
    catalog, manifest_path = catalog_env
    env = {
        "JIHAD_CATALOG_PATH": str(catalog),
        "JIHAD_CATALOG_MANIFEST_PATH": str(manifest_path),
    }
    w = _run_tool(TOOL_BUILD, "--write", env_extra=env)
    assert w.returncode == 0, w.stderr
    assert manifest_path.exists()
    c = _run_tool(TOOL_CHECK, "--check", env_extra=env)
    assert c.returncode == 0, f"stdout={c.stdout!r} stderr={c.stderr!r}"
    assert "OK" in c.stdout


def test_check_tool_exits_nonzero_on_drift(catalog_env):
    """`check --check` MUST exit 1 when the catalog drifts from the
    sealed manifest, naming the specific files that moved."""
    catalog, manifest_path = catalog_env
    env = {
        "JIHAD_CATALOG_PATH": str(catalog),
        "JIHAD_CATALOG_MANIFEST_PATH": str(manifest_path),
    }
    _run_tool(TOOL_BUILD, "--write", env_extra=env)
    (catalog / "alpha" / "aero_coeffs.csv").write_text("tampered\n", encoding="utf-8")
    c = _run_tool(TOOL_CHECK, "--check", env_extra=env)
    assert c.returncode == 1, c.stdout
    assert "drifted" in c.stderr
    assert "alpha/aero_coeffs.csv" in c.stderr
    assert "modified" in c.stderr


def test_check_tool_exits_2_when_manifest_missing(catalog_env):
    """Missing manifest is distinct (exit code 2) from drift (exit 1)
    so CI logs distinguish "fresh checkout needs seeding" from
    "someone tampered"."""
    catalog, manifest_path = catalog_env
    # No `--write` first ⇒ manifest absent.
    env = {
        "JIHAD_CATALOG_PATH": str(catalog),
        "JIHAD_CATALOG_MANIFEST_PATH": str(manifest_path),
    }
    c = _run_tool(TOOL_CHECK, "--check", env_extra=env)
    assert c.returncode == 2, c.stdout
    assert "manifest not found" in c.stderr
    assert "Rule #68" in c.stderr


def test_build_tool_report_mode_prints_per_rocket_fingerprints(catalog_env):
    """`build --report` MUST print the per-rocket SHA-256 prefixes so
    a human reviewer can eyeball-check the manifest before sealing."""
    catalog, manifest_path = catalog_env
    env = {
        "JIHAD_CATALOG_PATH": str(catalog),
        "JIHAD_CATALOG_MANIFEST_PATH": str(manifest_path),
    }
    r = _run_tool(TOOL_BUILD, "--report", env_extra=env)
    assert r.returncode == 0, r.stderr
    assert "alpha" in r.stdout
    assert "beta" in r.stdout
    assert "rockets: 2" in r.stdout
    assert "catalog_root_sha256:" in r.stdout
    # No manifest file written.
    assert not manifest_path.exists()


def test_manifest_disk_format_is_canonical_json(catalog_env):
    """The on-disk manifest MUST be `sort_keys=True` + `indent=2` so
    git diffs are reviewable + re-builds are byte-identical."""
    _, manifest_path = catalog_env
    fresh = catalog_integrity.compute_catalog_manifest()
    catalog_integrity.write_manifest(fresh)
    blob = manifest_path.read_text(encoding="utf-8")
    parsed = json.loads(blob)
    # Top-level keys sorted alphabetically.
    expected_top_level = sorted(parsed.keys())
    actual_top_level = list(parsed.keys())
    assert actual_top_level == expected_top_level
    # Rockets sorted alphabetically.
    rocket_ids = list(parsed["rockets"].keys())
    assert rocket_ids == sorted(rocket_ids)
    # Re-build produces the same bytes (modulo timestamp).
    again = catalog_integrity.compute_catalog_manifest()
    catalog_integrity.write_manifest(again)
    assert manifest_path.read_text(encoding="utf-8") == blob
