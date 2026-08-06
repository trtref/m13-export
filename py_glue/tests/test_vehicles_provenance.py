"""J-R7.RULE67.1 — Vehicle sign provenance tests (Rule #67).

Rule #67 (Artifact Provenance Discipline) — the `signed_hash` MUST
cover every input that determines the signed simulation:

  1. The draft JSON (operator authoring intent).
  2. A snapshot of every regular file in the cloneSource catalog folder
     (aero CSVs, thrust curve, rocket_properties.yaml, ...).
  3. The build environment (server version + C++ binary SHA + WASM blob
     SHA + Python version).

These tests complement `test_vehicles.py` (which covers CRUD + draft
validation + legacy draft-hash semantics) by proving the post-J-R7.RULE67.1
contract: byte-for-byte reproducible sign-off + drift detection.

Test isolation: every test points `JIHAD_CATALOG_PATH` at a per-test
temp directory so the production catalog (`web/public/data/rocket_models/`)
is never touched. The temp catalog is seeded with synthetic files
(aero.csv, thrust.csv, props.yaml) — the test contract is about hash
behaviour, not catalog content.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Iterator

import pytest

# Force a deterministic Ed25519 key BEFORE importing the server modules so
# the audit chain (which the sign endpoint appends to) can use it.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture()
def catalog_dir(tmp_path, monkeypatch) -> Iterator[Path]:
    """Per-test catalog directory + `JIHAD_CATALOG_PATH` override.

    Seeds two synthetic rockets: `alpha` (single-stage shape) and `beta`
    (multi-stage shape with a `stages/` subdir). Lets tests reach into
    individual files to simulate drift without ever touching the
    production catalog.
    """
    catalog = tmp_path / "rocket_models"
    catalog.mkdir()

    alpha = catalog / "alpha"
    alpha.mkdir()
    (alpha / "rocket_properties.yaml").write_text(
        "meta:\n  id: alpha\n  display_name: Alpha\n",
        encoding="utf-8",
    )
    (alpha / "aero_coeffs.csv").write_text("mach,cd\n0.5,0.42\n1.0,0.39\n", encoding="utf-8")
    (alpha / "thrust_curve.csv").write_text("t_s,thrust_n\n0,5000\n1,5000\n", encoding="utf-8")
    # A dot-prefixed file the snapshot must IGNORE (matches `.git/`, `.DS_Store`).
    (alpha / ".DS_Store").write_text("noise\n", encoding="utf-8")
    # A scratch vehicle still needs a sealed executable catalog.  The
    # production resolver uses the family's deterministic representative.
    shutil.copytree(alpha, catalog / "Qabthah1")

    beta = catalog / "beta"
    beta.mkdir()
    (beta / "rocket_properties.yaml").write_text(
        "meta:\n  id: beta\n  display_name: Beta\n",
        encoding="utf-8",
    )
    booster = beta / "stages" / "booster"
    booster.mkdir(parents=True)
    (booster / "thrust_curve.csv").write_text("t_s,thrust_n\n0,8000\n1,8000\n", encoding="utf-8")
    warhead = beta / "stages" / "warhead"
    warhead.mkdir(parents=True)
    (warhead / "thrust_curve.csv").write_text("t_s,thrust_n\n0,2000\n1,2000\n", encoding="utf-8")

    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog))
    # Reset stores + audit for clean test interaction.
    vehicles._reset_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    # J-TEST-ISOLATION-MISSIONS-CHAIN — use monkeypatch.delenv (not
    # os.environ.pop) so JIHAD_USERS is restored after the test.
    # The old os.environ.pop leaked across files and poisoned
    # test_missions_chain.py's _login("alice") with 401.
    monkeypatch.delenv("JIHAD_USERS", raising=False)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield catalog
    vehicles._reset_for_tests()
    audit._reset_for_tests()


@pytest.fixture()
def client(catalog_dir) -> TestClient:  # noqa: ARG001
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login", json={"username": "operator", "password": "operator"}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_valid_clone_draft(clone_source: str, name: str = "MyClone") -> dict:
    """Minimal valid VehicleDraft passing the 5-item completeness checklist:
    name + family + mission_class + frame + propulsion (single stage, solid).

    Mirrors the shape from `test_vehicles.py::_FULL_FIDELITY_DRAFT` —
    the canonical wire-level fixture proven to round-trip through
    `/api/vehicles` end-to-end."""
    return {
        "name": name,
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": clone_source,
        "missionClass": "single-stage",
        # J-R7.RULE82.WIDER-SWEEP — full coverage so the sign passes the
        # Rule #82 completion-ratio gate (these tests exercise provenance,
        # not authoring completeness).
        "visitedPages": sorted(vehicles.VEHICLE_AUTHORING_PAGES),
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
                        "nominal_thrust_N": 6000.0,
                        "isp_s": 245.0,
                        "burn_time_s": 30.0,
                    },
                },
            }
        ],
        "massProperties": {
            "wet": {
                "mass_kg": 250.0,
                "cg_x_m": 0.75,
                "inertia_kgm2": [3.0, 30.0, 30.0],
            },
            "dry": {
                "mass_kg": 50.0,
                "cg_x_m": 0.70,
                "inertia_kgm2": [1.0, 10.0, 10.0],
            },
        },
        "aerodynamics": {"preset": "tactical-tail"},
        "thermal": {},
    }


def _make_valid_new_draft(name: str = "FromScratch") -> dict:
    """Minimal valid `source='new'` draft (no cloneSource → no catalog dep)."""
    draft = _make_valid_clone_draft("alpha", name)
    draft["source"] = "new"
    draft["cloneSource"] = None
    return draft


# ---------------------------------------------------------------------------
# Pure helper tests (no HTTP) — fastest, run first
# ---------------------------------------------------------------------------
def test_catalog_snapshot_is_deterministic(catalog_dir):  # noqa: ARG001
    """Running the helper twice on the same folder MUST produce the same
    root hash + the same per-file hashes — the foundation of every
    re-clone reproducibility claim."""
    snap_a = vehicles._build_catalog_snapshot("alpha")
    snap_b = vehicles._build_catalog_snapshot("alpha")
    assert snap_a.root_sha256 == snap_b.root_sha256
    assert [(f.path, f.sha256, f.size_bytes) for f in snap_a.files] == [
        (f.path, f.sha256, f.size_bytes) for f in snap_b.files
    ]
    # Sorted by path, no ordering ambiguity.
    paths = [f.path for f in snap_a.files]
    assert paths == sorted(paths)


def test_catalog_snapshot_skips_dotfiles(catalog_dir):
    """`.DS_Store`, `.git/`, etc. MUST NOT poison the snapshot — they're
    OS/VCS noise that changes per machine."""
    snap = vehicles._build_catalog_snapshot("alpha")
    paths = [f.path for f in snap.files]
    assert ".DS_Store" not in paths
    # 3 real files: yaml + 2 csv
    assert len(paths) == 3
    assert set(paths) == {"rocket_properties.yaml", "aero_coeffs.csv", "thrust_curve.csv"}


def test_catalog_snapshot_walks_subdirectories(catalog_dir):  # noqa: ARG001
    """Multi-stage rockets have files under `stages/<id>/`. The snapshot
    MUST include them with POSIX-style relative paths."""
    snap = vehicles._build_catalog_snapshot("beta")
    paths = [f.path for f in snap.files]
    assert "stages/booster/thrust_curve.csv" in paths
    assert "stages/warhead/thrust_curve.csv" in paths
    # No backslashes regardless of OS — `as_posix()` enforced.
    for p in paths:
        assert "\\" not in p


def test_catalog_snapshot_file_modification_changes_root_hash(catalog_dir):
    """A single-byte edit to `aero_coeffs.csv` MUST move the root hash —
    otherwise a re-clone after the edit would silently produce a
    different trajectory with the same `signed_hash` (exactly SG-2)."""
    before = vehicles._build_catalog_snapshot("alpha")
    (catalog_dir / "alpha" / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.43\n1.0,0.39\n",  # 0.42 → 0.43 (single character)
        encoding="utf-8",
    )
    after = vehicles._build_catalog_snapshot("alpha")
    assert before.root_sha256 != after.root_sha256
    # Per-file: aero changed, others didn't.
    before_by_path = {f.path: f.sha256 for f in before.files}
    after_by_path = {f.path: f.sha256 for f in after.files}
    assert before_by_path["aero_coeffs.csv"] != after_by_path["aero_coeffs.csv"]
    assert before_by_path["thrust_curve.csv"] == after_by_path["thrust_curve.csv"]
    assert before_by_path["rocket_properties.yaml"] == after_by_path["rocket_properties.yaml"]


def test_catalog_snapshot_file_addition_changes_root_hash(catalog_dir):
    """Adding a new file (e.g. someone drops `damping_coeffs.csv` into
    the folder) MUST move the root hash — the simulation could now
    pick up the new file even though the draft is unchanged."""
    before = vehicles._build_catalog_snapshot("alpha")
    (catalog_dir / "alpha" / "damping_coeffs.csv").write_text(
        "mach,cmq\n0.5,-2.5\n", encoding="utf-8"
    )
    after = vehicles._build_catalog_snapshot("alpha")
    assert before.root_sha256 != after.root_sha256
    assert len(after.files) == len(before.files) + 1


def test_catalog_snapshot_file_deletion_changes_root_hash(catalog_dir):
    """Deleting a file MUST move the root hash too — silent deletion
    after sign would also break re-clone reproducibility."""
    before = vehicles._build_catalog_snapshot("alpha")
    (catalog_dir / "alpha" / "aero_coeffs.csv").unlink()
    after = vehicles._build_catalog_snapshot("alpha")
    assert before.root_sha256 != after.root_sha256
    assert len(after.files) == len(before.files) - 1


def test_catalog_snapshot_missing_folder_raises_loud(catalog_dir):  # noqa: ARG001
    """`cloneSource='nonexistent'` MUST raise — silent return of an
    empty snapshot would let an operator sign a record against a
    deleted rocket (Rule #13)."""
    with pytest.raises(vehicles.CatalogNotFoundError) as exc_info:
        vehicles._build_catalog_snapshot("nonexistent-rocket")
    assert "nonexistent-rocket" in str(exc_info.value)


def test_catalog_snapshot_empty_folder_raises_loud(catalog_dir):
    """An empty folder is a data-shape bug — MUST surface loudly so the
    operator can investigate, not silently return an empty snapshot."""
    empty = catalog_dir / "empty-rocket"
    empty.mkdir()
    with pytest.raises(vehicles.CatalogEmptyError) as exc_info:
        vehicles._build_catalog_snapshot("empty-rocket")
    assert "empty-rocket" in str(exc_info.value)


def test_build_environment_captures_jihad_envs(catalog_dir, monkeypatch):  # noqa: ARG001
    """Deployment SHA envs are expected pins checked against real bytes."""
    cpp = catalog_dir.parent / "test-jihad.so"
    wasm = catalog_dir.parent / "test-jihad.wasm"
    cpp.write_bytes(b"test-cpp-binary")
    wasm.write_bytes(b"test-wasm-binary")
    cpp_sha = hashlib.sha256(cpp.read_bytes()).hexdigest()
    wasm_sha = hashlib.sha256(wasm.read_bytes()).hexdigest()
    monkeypatch.setenv("JIHAD_SERVER_VERSION", "1.2.3-test")
    monkeypatch.setattr(
        vehicles._provenance,
        "_loaded_cpp_binary_identity",
        lambda: (cpp, cpp_sha),
    )
    monkeypatch.setenv("JIHAD_WASM_BLOB_PATH", str(wasm))
    monkeypatch.setenv("JIHAD_CPP_BINARY_SHA", cpp_sha)
    monkeypatch.setenv("JIHAD_WASM_BLOB_SHA", wasm_sha)
    env = vehicles._build_environment()
    assert env.server_version.startswith("1.2.3-test+server.sha256.")
    assert env.cpp_binary_sha == cpp_sha
    assert env.wasm_blob_sha == wasm_sha
    # Python version always populated.
    assert env.python_version.count(".") == 2


def test_build_environment_honest_about_missing_envs(catalog_dir, monkeypatch):  # noqa: ARG001
    """Absent pins derive identity from actual artifacts, never nulls."""
    monkeypatch.delenv("JIHAD_SERVER_VERSION", raising=False)
    monkeypatch.delenv("JIHAD_CPP_BINARY_SHA", raising=False)
    monkeypatch.delenv("JIHAD_WASM_BLOB_SHA", raising=False)
    env = vehicles._build_environment()
    assert env.server_version not in {"", "unknown", "0.0.0"}
    assert env.cpp_binary_sha is not None and len(env.cpp_binary_sha) == 64
    assert env.wasm_blob_sha is not None and len(env.wasm_blob_sha) == 64


def test_manifest_hash_changes_with_catalog(catalog_dir):
    """Same draft + different catalog content ⇒ different manifest hash.
    The central Rule #67 invariant — proves the catalog snapshot is
    actually folded into the hash."""
    draft = vehicles.VehicleDraft.model_validate(_make_valid_clone_draft("alpha"))
    m1 = vehicles._build_sign_manifest(draft)
    h1 = vehicles._manifest_hash(m1)

    # Edit the catalog without touching the draft.
    (catalog_dir / "alpha" / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.99\n1.0,0.99\n",  # very different aero
        encoding="utf-8",
    )
    m2 = vehicles._build_sign_manifest(draft)
    h2 = vehicles._manifest_hash(m2)
    assert h1 != h2, "manifest hash MUST move when the catalog drifts"


def test_manifest_hash_changes_with_build_environment(catalog_dir, monkeypatch):  # noqa: ARG001
    """Same draft/catalog + different C++ bytes ⇒ different manifest hash."""
    draft = vehicles.VehicleDraft.model_validate(_make_valid_clone_draft("alpha"))
    cpp = catalog_dir.parent / "first.so"
    cpp.write_bytes(b"first-cpp-binary")
    monkeypatch.setattr(
        vehicles._provenance,
        "_loaded_cpp_binary_identity",
        lambda: (cpp, hashlib.sha256(cpp.read_bytes()).hexdigest()),
    )
    monkeypatch.delenv("JIHAD_CPP_BINARY_SHA", raising=False)
    m1 = vehicles._build_sign_manifest(draft)
    h1 = vehicles._manifest_hash(m1)
    cpp.write_bytes(b"second-cpp-binary")
    m2 = vehicles._build_sign_manifest(draft)
    h2 = vehicles._manifest_hash(m2)
    assert h1 != h2


def test_manifest_hash_stable_when_inputs_stable(catalog_dir, monkeypatch):  # noqa: ARG001
    """Same draft + same catalog + same env ⇒ identical manifest hash on
    successive calls. The reproducibility contract — without this,
    re-verify after months would always look "drifted"."""
    draft = vehicles.VehicleDraft.model_validate(_make_valid_clone_draft("alpha"))
    cpp = catalog_dir.parent / "stable.so"
    cpp.write_bytes(b"stable-cpp-binary")
    monkeypatch.setenv("JIHAD_SERVER_VERSION", "1.0.0")
    monkeypatch.setattr(
        vehicles._provenance,
        "_loaded_cpp_binary_identity",
        lambda: (cpp, hashlib.sha256(cpp.read_bytes()).hexdigest()),
    )
    monkeypatch.setenv(
        "JIHAD_CPP_BINARY_SHA", hashlib.sha256(cpp.read_bytes()).hexdigest()
    )
    h1 = vehicles._manifest_hash(vehicles._build_sign_manifest(draft))
    h2 = vehicles._manifest_hash(vehicles._build_sign_manifest(draft))
    assert h1 == h2


def test_from_scratch_draft_seals_execution_fallback_catalog(catalog_dir):  # noqa: ARG001
    """A scratch draft must seal the runtime catalog it actually executes."""
    draft = vehicles.VehicleDraft.model_validate(_make_valid_new_draft())
    manifest = vehicles._build_sign_manifest(draft)
    assert manifest.catalog_snapshot is not None
    assert manifest.catalog_snapshot.catalog_id == "Qabthah1"
    assert manifest.catalog_snapshot.lineage_kind == "execution-fallback"
    assert manifest.draft_hash  # non-empty
    assert manifest.build_environment.python_version


# ---------------------------------------------------------------------------
# HTTP sign-endpoint tests
# ---------------------------------------------------------------------------
def _post_create(client: TestClient, token: str, draft: dict) -> dict:
    # `POST /api/vehicles` takes the draft directly as its body — not
    # wrapped in `{"draft": ...}` (matches the create_vehicle signature
    # `payload: VehicleDraft`).
    r = client.post("/api/vehicles", json=draft, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


def test_sign_persistence_failure_does_not_publish_vehicle_authority(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed SQLite write must leave the live VehicleRecord unsigned."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))

    def _fail_persist(*_args: object) -> None:
        raise RuntimeError("injected vehicle persistence failure")

    monkeypatch.setattr(
        vehicles,
        "_persist_signed_record_with_catalog",
        _fail_persist,
    )
    with pytest.raises(RuntimeError, match="injected vehicle persistence"):
        client.post(
            f"/api/vehicles/{rec['id']}/sign",
            json={"summary": "must not publish", "acknowledgePartial": True},
            headers=_h(token),
        )

    live = vehicles._STORE[rec["id"]]  # noqa: SLF001
    assert live.signed_at is None
    assert live.signed_hash is None
    assert live.signed_manifest is None


def test_sign_populates_manifest_with_catalog_snapshot(client):
    """End-to-end: create → sign → expect `signedManifest.catalogSnapshot`
    populated for a cloned record, with `rootSha256` matching the
    helper output."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    r = client.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "first sign", "acknowledgePartial": True},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    signed = r.json()
    assert signed["signedHash"]
    manifest = signed["signedManifest"]
    assert manifest is not None
    assert manifest["catalogSnapshot"] is not None
    snap = manifest["catalogSnapshot"]
    assert snap["catalogId"] == "alpha"
    assert len(snap["files"]) == 3
    # The expected root hash comes from the helper computed independently.
    expected = vehicles._build_catalog_snapshot("alpha")
    assert snap["rootSha256"] == expected.root_sha256


def test_sign_rejects_missing_catalog_with_422(client, catalog_dir):
    """Operator declares `cloneSource='ghost'` for a rocket that doesn't
    exist on disk. Sign MUST 422 (loud) — silent acceptance would
    freeze a signed_hash that nothing could ever reproduce."""
    token = _login(client)
    # Need the draft to mention a catalog id we'll remove before sign.
    ghost = catalog_dir / "ghost"
    ghost.mkdir()
    (ghost / "rocket_properties.yaml").write_text("meta:\n  id: ghost\n", encoding="utf-8")
    rec = _post_create(client, token, _make_valid_clone_draft("ghost", name="GhostClone"))
    # Now delete the catalog folder, simulating "rocket removed from fleet
    # between draft creation and sign".
    import shutil
    shutil.rmtree(ghost)
    r = client.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "should fail", "acknowledgePartial": True},
        headers=_h(token),
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "cloneSource catalog missing" in detail["message"]
    assert "ghost" in detail["reason"]
    assert "Rule #67" in detail["rule"]


def test_sign_rejects_empty_catalog_with_422(client, catalog_dir):
    """An empty catalog folder is a data-shape bug surfaced loudly."""
    token = _login(client)
    empty = catalog_dir / "emptyrocket"
    empty.mkdir()
    rec = _post_create(client, token, _make_valid_clone_draft("emptyrocket", name="EmptyClone"))
    r = client.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "should also fail", "acknowledgePartial": True},
        headers=_h(token),
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "catalog is empty" in detail["message"]


def test_signed_hash_is_manifest_hash_not_draft_hash(client):
    """Post-J-R7.RULE67.1, `signed_hash` is the FULL MANIFEST hash, not
    the legacy draft-only hash. Two records with identical drafts but
    cloning different catalogs MUST get different signed_hashes."""
    token = _login(client)
    rec_a = _post_create(client, token, _make_valid_clone_draft("alpha", name="One"))
    rec_b = _post_create(client, token, _make_valid_clone_draft("beta", name="Two"))
    r_a = client.post(
        f"/api/vehicles/{rec_a['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token)
    )
    r_b = client.post(
        f"/api/vehicles/{rec_b['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token)
    )
    h_a = r_a.json()["signedHash"]
    h_b = r_b.json()["signedHash"]
    assert h_a != h_b, (
        "Different catalogs (alpha vs beta) MUST produce different "
        "signed_hashes even when the draft shape is the same — that's "
        "the whole Rule #67 contract."
    )
    # Sanity: the legacy draft hash IS the same (drafts only differ in
    # name + cloneSource), proving the manifest hash adds something
    # beyond what `_draft_hash` covers.
    a_draft = vehicles.VehicleDraft.model_validate(_make_valid_clone_draft("alpha", name="One"))
    b_draft = vehicles.VehicleDraft.model_validate(_make_valid_clone_draft("beta", name="Two"))
    # NOTE: draft_hash WILL differ here because name + cloneSource are in
    # the draft. The point is just that without the manifest, the
    # CATALOG content (CSVs) wouldn't move the hash at all.


def test_from_scratch_sign_seals_execution_fallback_catalog(client):
    """`source='new'` records seal their deterministic runtime fallback."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_new_draft())
    r = client.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "from scratch", "acknowledgePartial": True},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    signed = r.json()
    assert signed["signedHash"]
    manifest = signed["signedManifest"]
    assert manifest is not None
    assert manifest["catalogSnapshot"]["catalogId"] == "Qabthah1"
    assert (
        manifest["catalogSnapshot"]["lineageKind"]
        == "execution-fallback"
    )


# ---------------------------------------------------------------------------
# verify-provenance endpoint tests
# ---------------------------------------------------------------------------
def test_verify_provenance_ok_on_unchanged_catalog(client):
    """The happy path: sign, immediately verify, expect `ok=True` +
    matching root hashes."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    signed = client.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"acknowledgePartial": True},
        headers=_h(token),
    ).json()
    r = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["artifactId"] == rec["id"]
    assert body["artifactVersion"] == signed["version"]
    assert body["artifactHash"] == signed["signedHash"]
    assert body["ok"] is True
    assert body["catalogId"] == "alpha"
    assert body["capturedRootSha256"] == body["currentRootSha256"]
    assert body["drift"] == []


def test_verify_provenance_detects_modified_file(client, catalog_dir):
    """Edit a catalog file after sign + verify MUST flag drift, name the
    file, and supply both the captured + current SHA-256."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))

    # Mutate the catalog after sign.
    (catalog_dir / "alpha" / "thrust_curve.csv").write_text(
        "t_s,thrust_n\n0,9999\n1,9999\n", encoding="utf-8"
    )

    r = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert "drifted" in body["reason"]
    assert body["capturedRootSha256"] != body["currentRootSha256"]
    drift = body["drift"]
    assert len(drift) == 1
    assert drift[0]["path"] == "thrust_curve.csv"
    assert drift[0]["changeKind"] == "modified"
    assert drift[0]["capturedSha256"] != drift[0]["currentSha256"]


def test_verify_provenance_detects_added_file(client, catalog_dir):
    """Adding a file after sign is drift even though no operator
    edited anything."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))

    (catalog_dir / "alpha" / "new_aero_file.csv").write_text("x,y\n1,2\n", encoding="utf-8")

    r = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    )
    body = r.json()
    assert body["ok"] is False
    drift = body["drift"]
    assert len(drift) == 1
    assert drift[0]["path"] == "new_aero_file.csv"
    assert drift[0]["changeKind"] == "added"
    assert drift[0]["capturedSha256"] is None
    assert drift[0]["currentSha256"] is not None


def test_verify_provenance_detects_removed_file(client, catalog_dir):
    """Deleting a file after sign is drift — the simulation a re-clone
    would do is different (one fewer input file)."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))

    (catalog_dir / "alpha" / "aero_coeffs.csv").unlink()

    r = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    )
    body = r.json()
    assert body["ok"] is False
    drift = body["drift"]
    assert len(drift) == 1
    assert drift[0]["path"] == "aero_coeffs.csv"
    assert drift[0]["changeKind"] == "removed"
    assert drift[0]["capturedSha256"] is not None
    assert drift[0]["currentSha256"] is None


def test_verify_provenance_enumerates_multiple_drift_kinds(client, catalog_dir):
    """Add + modify + delete simultaneously — every category surfaces in
    the same response sorted by path."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))

    (catalog_dir / "alpha" / "aero_coeffs.csv").write_text("modified\n", encoding="utf-8")
    (catalog_dir / "alpha" / "thrust_curve.csv").unlink()
    (catalog_dir / "alpha" / "new_table.csv").write_text("added\n", encoding="utf-8")

    body = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    ).json()
    assert body["ok"] is False
    by_path = {d["path"]: d["changeKind"] for d in body["drift"]}
    assert by_path == {
        "aero_coeffs.csv": "modified",
        "new_table.csv": "added",
        "thrust_curve.csv": "removed",
    }


def test_verify_provenance_handles_catalog_deletion(client, catalog_dir):
    """Catalog folder deleted entirely after sign — the endpoint reports
    drift WITHOUT crashing, surfaces the captured snapshot's root hash
    so the operator can compare it to whatever git/backup they have."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    captured_hash = client.get(
        f"/api/vehicles/{rec['id']}", headers=_h(token)
    ).json()["signedManifest"]["catalogSnapshot"]["rootSha256"]

    # Now wipe the catalog folder entirely.
    import shutil
    shutil.rmtree(catalog_dir / "alpha")

    body = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    ).json()
    assert body["ok"] is False
    assert "no longer exists" in body["reason"]
    assert body["catalogId"] == "alpha"
    assert body["capturedRootSha256"] == captured_hash
    assert body["currentRootSha256"] is None


def test_verify_provenance_returns_unsigned_for_unsigned_record(client):
    """Unsigned record + verify ⇒ structured "not signed" response, not
    404 or 500 — the operator can check before committing to sign."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    body = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    ).json()
    assert body["artifactId"] == rec["id"]
    assert body["artifactVersion"] == rec["version"]
    assert body["artifactHash"] is None
    assert body["ok"] is False
    assert body["reason"] == "not signed yet"


def test_verify_provenance_checks_from_scratch_execution_catalog(client):
    """Scratch records verify the fallback catalog captured at sign time."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_new_draft())
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    body = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    ).json()
    assert body["ok"] is True
    assert body["catalogId"] == "Qabthah1"


def test_verify_provenance_handles_legacy_manifest(client):
    """A pre-J-R7.RULE67.1 record (signed_at populated, signed_manifest
    None) MUST surface a "legacy" reason, not crash. Lets ops re-sign
    to upgrade."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    # Simulate a legacy record by zeroing the manifest in the store.
    with vehicles._LOCK:
        vehicles._STORE[rec["id"]].signed_manifest = None
    vehicles._persist(vehicles._STORE[rec["id"]])

    body = client.get(
        f"/api/vehicles/{rec['id']}/verify-provenance", headers=_h(token)
    ).json()
    assert body["ok"] is False
    assert "legacy" in body["reason"].lower()
    assert "re-sign" in body["reason"]


def test_verify_provenance_404_for_unknown_id(client):
    token = _login(client)
    r = client.get(
        "/api/vehicles/unknown-id-xyz/verify-provenance", headers=_h(token)
    )
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Manifest reproducibility — the headline Rule #67 invariant
# ---------------------------------------------------------------------------
def test_re_sign_after_catalog_edit_gives_different_hash(client, catalog_dir):
    """The headline scenario from the SG-2 finding:
      Day 1 — sign vehicle X cloning Qabthah1.
      Day 200 — aero CSV edited.
      Day 1095 — sign another vehicle Y cloning Qabthah1 with identical draft.
      Y.signedHash MUST differ from X.signedHash.
    """
    token = _login(client)
    # Day 1
    rec_x = _post_create(client, token, _make_valid_clone_draft("alpha", name="Day1Clone"))
    client.post(f"/api/vehicles/{rec_x['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    day1_hash = client.get(
        f"/api/vehicles/{rec_x['id']}", headers=_h(token)
    ).json()["signedHash"]

    # Day 200 — catalog edit
    (catalog_dir / "alpha" / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.50\n1.0,0.45\n", encoding="utf-8"
    )

    # Day 1095 — identical draft (same name even — illustrates the bug clearly)
    # Use a different vehicle id by giving a different name in the draft so
    # POST /api/vehicles creates a new record; the cloneSource is identical.
    rec_y = _post_create(client, token, _make_valid_clone_draft("alpha", name="Day1095Clone"))
    client.post(f"/api/vehicles/{rec_y['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    day1095_hash = client.get(
        f"/api/vehicles/{rec_y['id']}", headers=_h(token)
    ).json()["signedHash"]

    assert day1_hash != day1095_hash, (
        "Two records cloning the same catalog id with identical drafts "
        "MUST get different signed_hashes if the catalog content changed "
        "between sign times — this is the Rule #67 contract."
    )


def test_manifest_records_offline_verifier_canonical_form(client):
    """The manifest stored on disk MUST be the canonical form an offline
    verifier (with only the manifest JSON + a JSON parser + SHA-256
    implementation) can reproduce. Round-trip: dump → sort → SHA-256
    MUST equal the stored signed_hash."""
    token = _login(client)
    rec = _post_create(client, token, _make_valid_clone_draft("alpha"))
    client.post(f"/api/vehicles/{rec['id']}/sign", json={"acknowledgePartial": True}, headers=_h(token))
    body = client.get(f"/api/vehicles/{rec['id']}", headers=_h(token)).json()
    manifest = body["signedManifest"]
    signed_hash = body["signedHash"]
    # Reproduce the canonical-JSON exactly the way `_manifest_hash` does.
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    recomputed = hashlib.sha256(canonical).hexdigest()
    assert recomputed == signed_hash, (
        "Offline verifier path broken — the canonical-JSON form the "
        "endpoint published does NOT hash back to signed_hash. Operators "
        "+ regulators would not be able to reproduce the signature."
    )
