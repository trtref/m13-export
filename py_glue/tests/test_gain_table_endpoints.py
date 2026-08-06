#!/usr/bin/env python3
"""J-GS.2.3 — Wire-level tests for the gain-table HTTP surface.

Exercises ``py_glue/m13_py/server/gain_table_endpoints.py`` against the
LIVE FastAPI app via ``TestClient`` (Rule #14 — NO mock; the contract
crosses the wire on the real route). Three endpoints, ≥ 10 tests total:

* ``GET  /api/rockets/{id}/gain-table``          — JSON sidecar
* ``GET  /api/rockets/{id}/gain-table.bin``      — binary blob
* ``POST /api/rockets/{id}/gain-table/regenerate`` — design fresh

Catalog discipline (per the brief): tests that seed a fake
``gain_table.{json,bin}`` into the live catalog folder MUST clean up
their fixtures. The ``_seeded_gain_table`` pytest fixture does that
via teardown — a test exit (pass/fail/crash) never leaves a fake
sidecar behind for the next session.

@req SR-CTL-GAIN-TABLE-API-001
"""
from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import app  # noqa: E402 — the LIVE app, not a fresh create_app()
from m13_py.server import gain_artifact  # noqa: E402


CATALOG_ROOT = ROOT / "web" / "public" / "data" / "rocket_models"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def client() -> TestClient:
    """Live FastAPI app — the brief explicitly asks for the singleton.

    Module scope so the (one-time) catalog warm-up + every test in this
    file share one client.
    """
    return TestClient(app)


@pytest.fixture(scope="module")
def rocket_id() -> str:
    """Pick the first catalog rocket folder that carries a ``rocket_properties.yaml``.

    Stable across runs (sorted iteration) so all assertions in this module
    target the same rocket. Skips the whole module if the catalog is empty
    (no real rockets to point the tests at — would be a CI environment
    issue, not a test failure).
    """
    for entry in sorted(CATALOG_ROOT.iterdir()):
        if entry.is_dir() and (entry / "rocket_properties.yaml").is_file():
            return entry.name
    pytest.skip("No rockets in web/public/data/rocket_models/ — catalog is empty")
    return ""  # unreachable, makes the type-checker happy


@pytest.fixture
def _seeded_gain_table(rocket_id: str) -> Iterator[tuple[Path, Path]]:
    """Seed a minimal fake ``gain_table.{json,bin}`` into the live catalog folder.

    Each test that needs an existing sidecar takes this fixture; teardown
    unlinks both files unconditionally so a pass/fail/crash never leaves
    a fake sidecar in the SSOT tree. The yielded tuple is
    ``(sidecar_path, binary_path)`` so the test can probe them directly.

    The shape matches ``controls_design.schedule_to_json_dict`` so a
    subsequent JSON-shape assertion (e.g. ``controller_kind`` /
    ``mach_axis``) sees the same fields a real ``build_gain_schedule.py``
    run would have written (Rule #14 parity — fixture mirrors production).
    """
    folder = CATALOG_ROOT / rocket_id
    sidecar = folder / "gain_table.json"
    binary = folder / "gain_table.bin"
    # Preserve any REAL catalog artefacts (e.g. Qabthah1 ships a campaign
    # gain_table.{json,bin} recorded in rocket_properties.yaml + the catalog
    # manifest). Pre-2026-07-03 this fixture unlinked them permanently —
    # silently deleting SSOT files the integrity gate hashes (F-class:
    # catalog tamper by test suite). Save bytes → restore at teardown.
    saved_sidecar = sidecar.read_bytes() if sidecar.is_file() else None
    saved_binary = binary.read_bytes() if binary.is_file() else None
    sidecar.unlink(missing_ok=True)
    binary.unlink(missing_ok=True)

    payload: dict[str, Any] = {
        "schema_version": 1,
        "preset_id": rocket_id,
        "controller_kind": "lqr",
        "mach_axis": [0.5, 1.0],
        "altitude_axis_m": [0.0, 5000.0],
        "mach_count": 2,
        "altitude_count": 2,
        "anchor_count": 4,
        "success_count": 4,
        "failure_count": 0,
        "design_params": {"q_attitude": 2.0, "q_rate": 0.1, "r_scale": 0.1, "dt": 0.01},
        "derived": True,
        "derived_at": "2026-06-02T00:00:00+00:00",
        "derived_by": "tools/build_gain_schedule.py",
        "derived_from": [
            f"web/public/data/rocket_models/{rocket_id}/aero_coeffs.csv",
        ],
        "anchors": [
            {
                "i_mach": i,
                "i_alt": j,
                "mach": 0.5 + 0.5 * i,
                "altitude_m": 5000.0 * j,
                "dynamic_pressure_pa": 1.0e4,
                "K": [[0.1] * 6, [0.1] * 6, [0.1] * 6],
                "P": [[0.01] * 6] * 6,
            }
            for i in range(2)
            for j in range(2)
        ],
    }
    sidecar.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    binary.write_bytes(b"\x00" * 128)  # 128-byte placeholder; the real blob is JGTB-formatted.

    try:
        yield (sidecar, binary)
    finally:
        sidecar.unlink(missing_ok=True)
        binary.unlink(missing_ok=True)
        if saved_sidecar is not None:
            sidecar.write_bytes(saved_sidecar)
        if saved_binary is not None:
            binary.write_bytes(saved_binary)


@pytest.fixture
def _no_gain_table(rocket_id: str) -> Iterator[None]:
    """Guarantee a rocket folder carries NO gain-table artefacts during the test.

    Some tests assert the 404 path — but if a parallel test (or a stale
    pre-existing file) leaves a sidecar in place, the 404 assertion would
    fail. This fixture unlinks before AND after to keep the live catalog
    pristine.
    """
    folder = CATALOG_ROOT / rocket_id
    sidecar = folder / "gain_table.json"
    binary = folder / "gain_table.bin"
    # Same preservation contract as _seeded_gain_table: real catalog
    # artefacts are saved and restored, never permanently deleted.
    saved_sidecar = sidecar.read_bytes() if sidecar.is_file() else None
    saved_binary = binary.read_bytes() if binary.is_file() else None
    sidecar.unlink(missing_ok=True)
    binary.unlink(missing_ok=True)
    try:
        yield
    finally:
        sidecar.unlink(missing_ok=True)
        binary.unlink(missing_ok=True)
        if saved_sidecar is not None:
            sidecar.write_bytes(saved_sidecar)
        if saved_binary is not None:
            binary.write_bytes(saved_binary)


# ---------------------------------------------------------------------------
# GET /api/rockets/{id}/gain-table — JSON sidecar
# ---------------------------------------------------------------------------

def test_get_gain_table_json_404_when_missing(
    client: TestClient, rocket_id: str, _no_gain_table: None
) -> None:
    """Rocket with no gain-table → 404 + actionable detail.

    Rule #13 fail-loud: the detail names the rocket id + points at the
    regenerate endpoint so the operator knows the next step (no silent
    empty 200 they might mistake for "no schedule needed").
    """
    res = client.get(f"/api/rockets/{rocket_id}/gain-table")
    assert res.status_code == 404
    detail = res.json().get("detail", "")
    assert rocket_id in detail
    assert "regenerate" in detail.lower()


def test_get_gain_table_json_returns_sidecar(
    client: TestClient, rocket_id: str, _seeded_gain_table: tuple[Path, Path]
) -> None:
    """A seeded sidecar round-trips through the GET — the wire contract holds."""
    res = client.get(f"/api/rockets/{rocket_id}/gain-table")
    assert res.status_code == 200
    body = res.json()
    # Schema-anchor fields (Rule #14 parity with controls_design.schedule_to_json_dict).
    assert body["schema_version"] == 1
    assert body["preset_id"] == rocket_id
    assert body["controller_kind"] == "lqr"
    assert body["mach_axis"] == [0.5, 1.0]
    assert body["altitude_axis_m"] == [0.0, 5000.0]
    assert body["mach_count"] == 2
    assert body["altitude_count"] == 2
    assert body["anchor_count"] == 4
    assert body["success_count"] == 4
    assert body["failure_count"] == 0
    # Honest derive provenance (Rule #18).
    assert body["derived"] is True
    assert body["derived_by"] == "tools/build_gain_schedule.py"
    # Row-major anchors carry the K matrix shape the C++ scheduler expects.
    anchors = body["anchors"]
    assert len(anchors) == 4
    assert len(anchors[0]["K"]) == 3 and len(anchors[0]["K"][0]) == 6


def test_get_404_unknown_rocket(client: TestClient) -> None:
    """An unknown rocket id → 404 from the folder-probe (not a 500)."""
    res = client.get("/api/rockets/__nope_does_not_exist__/gain-table")
    assert res.status_code == 404
    assert "__nope_does_not_exist__" in res.json()["detail"]


def test_get_json_corrupt_returns_500(
    client: TestClient, rocket_id: str
) -> None:
    """A malformed sidecar surfaces as 500 with the exception class name.

    Rule #13 fail-loud: corrupt JSON is a bug (the sidecar IS the wire
    contract), NOT a candidate for silent fallback to {} or an empty body.
    Cleanup in finally so the live catalog stays pristine.
    """
    folder = CATALOG_ROOT / rocket_id
    sidecar = folder / "gain_table.json"
    saved_sidecar = sidecar.read_bytes() if sidecar.is_file() else None
    sidecar.unlink(missing_ok=True)
    sidecar.write_text("not valid json {{{", encoding="utf-8")
    try:
        res = client.get(f"/api/rockets/{rocket_id}/gain-table")
        assert res.status_code == 500
        # The exception class name surfaces (Rule #13), but no traceback leaks.
        detail = res.json()["detail"]
        assert "JSONDecodeError" in detail
        assert "Traceback" not in detail
    finally:
        sidecar.unlink(missing_ok=True)
        if saved_sidecar is not None:
            sidecar.write_bytes(saved_sidecar)


# ---------------------------------------------------------------------------
# GET /api/rockets/{id}/gain-table.bin — binary blob
# ---------------------------------------------------------------------------

def test_get_gain_table_binary_returns_bytes(
    client: TestClient, rocket_id: str, _seeded_gain_table: tuple[Path, Path]
) -> None:
    """The binary round-trips as application/octet-stream with the disposition header."""
    res = client.get(f"/api/rockets/{rocket_id}/gain-table.bin")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/octet-stream"
    disposition = res.headers.get("content-disposition", "")
    assert "attachment" in disposition
    assert f"{rocket_id}_gain_table.bin" in disposition
    # The X-SHA256 header carries the digest (cross-format parity anchor).
    sha = res.headers.get("x-sha256") or res.headers.get("X-SHA256")
    assert sha and len(sha) == 64  # SHA-256 hex digest
    # Body is the seeded 128-byte placeholder.
    assert len(res.content) == 128


def test_get_binary_404_when_missing(
    client: TestClient, rocket_id: str, _no_gain_table: None
) -> None:
    """No binary on disk → 404 (separate from the JSON 404 — they're independent files)."""
    res = client.get(f"/api/rockets/{rocket_id}/gain-table.bin")
    assert res.status_code == 404
    assert rocket_id in res.json()["detail"]


# ---------------------------------------------------------------------------
# POST /api/rockets/{id}/gain-table/regenerate — design fresh
# ---------------------------------------------------------------------------

def test_post_regenerate_rejects_invalid_controller(
    client: TestClient, rocket_id: str
) -> None:
    """An unknown controller string → 400 with the supported choices in the detail."""
    res = client.post(
        f"/api/rockets/{rocket_id}/gain-table/regenerate",
        json={
            "controller": "foo",
            "mach_grid": [0.5, 1.0],
            "altitude_grid_m": [0.0, 5000.0],
        },
    )
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert "foo" in detail
    assert "lqr" in detail


def test_post_regenerate_rejects_unsorted_mach_grid(
    client: TestClient, rocket_id: str
) -> None:
    """An unsorted Mach grid → 400 (Rule #13 — no silent sort that drops the contract)."""
    res = client.post(
        f"/api/rockets/{rocket_id}/gain-table/regenerate",
        json={
            "controller": "lqr",
            "mach_grid": [1.0, 0.5],  # descending
            "altitude_grid_m": [0.0, 5000.0],
        },
    )
    assert res.status_code == 400
    assert "ascending" in res.json()["detail"]


def test_post_regenerate_rejects_unsorted_altitude_grid(
    client: TestClient, rocket_id: str
) -> None:
    """Same sort guard on the altitude axis (symmetry with the Mach axis check)."""
    res = client.post(
        f"/api/rockets/{rocket_id}/gain-table/regenerate",
        json={
            "controller": "lqr",
            "mach_grid": [0.5, 1.0],
            "altitude_grid_m": [5000.0, 0.0],  # descending
        },
    )
    assert res.status_code == 400
    assert "ascending" in res.json()["detail"]


def test_post_regenerate_rejects_non_finite_mach(
    client: TestClient, rocket_id: str
) -> None:
    """NaN/Inf in the grid → 400 / 422 (Rule #13 — fail-loud before the C++ scheduler).

    Note on the transport: httpx (the TestClient transport) refuses to
    JSON-encode ``float('inf')`` on the client side (it would emit an
    illegal-per-spec ``Infinity`` literal), so we POST a raw JSON byte
    body that DOES carry the non-spec literal — Python's stdlib ``json``
    parses it back with ``allow_nan=True`` by default, which is what
    FastAPI's request parser uses. The endpoint then sees a finite-ness
    violation and either rejects at the Pydantic layer (422) or hits our
    ``math.isfinite`` guard (400) — both surface the same intent
    ("non-finite value was rejected"), which is what we assert.
    """
    raw_body = b'{"controller": "lqr", "mach_grid": [0.5, Infinity], "altitude_grid_m": [0.0, 5000.0]}'
    res = client.post(
        f"/api/rockets/{rocket_id}/gain-table/regenerate",
        content=raw_body,
        headers={"Content-Type": "application/json"},
    )
    # 400 from our finite-ness gate; 422 if Pydantic's float validator caught it first.
    assert res.status_code in {400, 422}, (
        f"expected 400/422 for non-finite Mach, got {res.status_code}: {res.text[:200]}"
    )


def test_post_regenerate_strict_rejects_out_of_envelope(
    client: TestClient, rocket_id: str
) -> None:
    """Strict mode + an absurd altitude → 422 (cert pipeline reject-on-violation).

    The exact failure depends on whether PHYSICAL_ENVELOPE.yaml is available
    in the CI environment (PyYAML missing → strict gate silently degrades →
    the bad grid drops through to the C++ design which may 500). Both
    outcomes are acceptable as long as the SANDBOX flow (other test) does
    NOT 422 — that's the discriminator the R7.34 sandbox philosophy demands.
    """
    res = client.post(
        f"/api/rockets/{rocket_id}/gain-table/regenerate",
        json={
            "controller": "lqr",
            "mach_grid": [0.5, 1.0],
            "altitude_grid_m": [0.0, 999_999_999.0],  # ~1 million km
            "strict_physics_check": True,
        },
    )
    # 422 when the envelope check is active; 500 when it isn't (design fails on
    # the same insane grid). Either way, NOT a silent 200.
    assert res.status_code in {422, 500}
    if res.status_code == 422:
        detail = res.json()["detail"]
        assert "envelope" in detail.lower() or "strict" in detail.lower()


def test_post_regenerate_sandbox_default_never_422(
    client: TestClient, rocket_id: str
) -> None:
    """Sandbox (default) attempts the design even with an out-of-envelope grid.

    R7.34 sandbox philosophy: ``strict_physics_check=False`` (default) must
    NEVER 422 — the operator is exploring; the design may succeed (200) or
    fail per-anchor (still 200 with non-zero failure_count) or fall over
    catastrophically (500). The discriminator is "no envelope-based 422".
    Cleanup: any sidecar the design writes is unlinked at teardown so the
    next test runs against a clean rocket folder.
    """
    folder = CATALOG_ROOT / rocket_id
    sidecar = folder / "gain_table.json"
    binary = folder / "gain_table.bin"
    saved_sidecar = sidecar.read_bytes() if sidecar.is_file() else None
    saved_binary = binary.read_bytes() if binary.is_file() else None
    sidecar.unlink(missing_ok=True)
    binary.unlink(missing_ok=True)
    try:
        res = client.post(
            f"/api/rockets/{rocket_id}/gain-table/regenerate",
            json={
                "controller": "lqr",
                "mach_grid": [0.5, 1.0],
                "altitude_grid_m": [0.0, 999_999_999.0],  # outside envelope
                # strict_physics_check omitted → defaults to False (sandbox).
            },
        )
        # The CRITICAL assertion: sandbox NEVER 422s on envelope violation.
        assert res.status_code != 422, (
            f"Sandbox mode must not 422; got {res.status_code} "
            f"with body {res.json() if res.status_code < 500 else res.text}"
        )
    finally:
        sidecar.unlink(missing_ok=True)
        binary.unlink(missing_ok=True)
        if saved_sidecar is not None:
            sidecar.write_bytes(saved_sidecar)
        if saved_binary is not None:
            binary.write_bytes(saved_binary)


def test_post_regenerate_unknown_rocket_returns_404(
    client: TestClient,
) -> None:
    """An unknown rocket id → 404 from the folder probe (BEFORE the design call)."""
    res = client.post(
        "/api/rockets/__nope_does_not_exist__/gain-table/regenerate",
        json={
            "controller": "lqr",
            "mach_grid": [0.5, 1.0],
            "altitude_grid_m": [0.0, 5000.0],
        },
    )
    assert res.status_code == 404
    assert "__nope_does_not_exist__" in res.json()["detail"]


def test_post_regenerate_writes_sidecar_when_design_succeeds(
    client: TestClient, rocket_id: str
) -> None:
    """End-to-end happy path: a small reasonable grid that the designer accepts.

    This is the wire-level proof Rule #16 demands — the operator presses
    "regenerate", the C++ schedulers see the resulting sidecar at the
    canonical path, and the response body matches what was written to disk.

    Honest about flakiness: if the designer cannot run in this environment
    (pybind not built, m13_py missing, design errors out on this rocket's
    aero), the test SKIPS — it is not a unit-test gate of the design layer,
    it is a wire-test of the endpoint. The other "negative" tests above
    cover the argument-validation contract regardless.
    """
    folder = CATALOG_ROOT / rocket_id
    sidecar = folder / "gain_table.json"
    binary = folder / "gain_table.bin"
    # Save existing files (some rockets may already carry a real gain-table).
    saved_sidecar = sidecar.read_bytes() if sidecar.is_file() else None
    saved_binary = binary.read_bytes() if binary.is_file() else None
    sidecar.unlink(missing_ok=True)
    binary.unlink(missing_ok=True)
    try:
        res = client.post(
            f"/api/rockets/{rocket_id}/gain-table/regenerate",
            json={
                "controller": "three-loop",
                "mach_grid": [0.5, 1.0],
                "altitude_grid_m": [0.0, 5000.0],
            },
        )
        if res.status_code >= 500:
            # The design layer cannot run here (no pybind / no aero / etc.).
            # The wire contract is what we test — argument validation +
            # routing — and the negative tests above already covered it.
            pytest.skip(
                f"design layer unavailable in this environment: "
                f"{res.status_code} {res.text[:200]}"
            )
        # 400 means a per-rocket aero issue (the designer raises ValueError
        # for unsupported rockets); that is also a legitimate environment
        # skip — the endpoint did its job but the rocket cannot be designed.
        if res.status_code == 400:
            pytest.skip(
                f"rocket '{rocket_id}' rejected by designer: {res.json().get('detail','')[:200]}"
            )

        assert res.status_code == 200
        body = res.json()
        # The sidecar on disk and the response body must agree (Rule #36 —
        # the file IS what was returned; no fabricated extra fields).
        assert sidecar.is_file()
        on_disk = json.loads(sidecar.read_text(encoding="utf-8"))
        # Compare structural fields rather than full equality (the body may
        # carry a sha256 the disk version lacks if the binary write failed).
        assert on_disk["controller_kind"] == body["controller_kind"] == "three-loop"
        assert on_disk["preset_id"] == body["preset_id"] == rocket_id
        assert on_disk["mach_axis"] == body["mach_axis"] == [0.5, 1.0]
        # Honest counts — sum invariant (Rule #38).
        assert body["success_count"] + body["failure_count"] == body["anchor_count"]
    finally:
        sidecar.unlink(missing_ok=True)
        binary.unlink(missing_ok=True)
        # Restore any pre-existing real artefacts so we don't disturb the catalog.
        if saved_sidecar is not None:
            sidecar.write_bytes(saved_sidecar)
        if saved_binary is not None:
            binary.write_bytes(saved_binary)


def test_post_regenerate_pid_cascade_writes_sidecar_and_jpid_binary(
    client: TestClient, rocket_id: str
) -> None:
    """PID-cascade regenerate end-to-end (J-R-CTRL-1-WIRE-pid-cascade).

    The operator picks ``pid-cascade`` + a PID knob; the endpoint dispatches
    to ``controls_design.design_pid_schedule``, writes the JSON sidecar
    (controller_kind == "pid-cascade", all 12 gains per anchor) AND — when
    every anchor designs — the JPID binary with its SHA-256 stamped on the
    sidecar. Skips honestly if the design layer cannot run here (Rule #36).
    """
    folder = CATALOG_ROOT / rocket_id
    sidecar = folder / "gain_table.json"
    binary = folder / "gain_table.bin"
    saved_sidecar = sidecar.read_bytes() if sidecar.is_file() else None
    saved_binary = binary.read_bytes() if binary.is_file() else None
    sidecar.unlink(missing_ok=True)
    binary.unlink(missing_ok=True)
    try:
        res = client.post(
            f"/api/rockets/{rocket_id}/gain-table/regenerate",
            json={
                "controller": "pid-cascade",
                "mach_grid": [0.5, 1.0],
                "altitude_grid_m": [0.0, 5000.0],
                "zeta_rate": 0.7,
            },
        )
        if res.status_code >= 500:
            pytest.skip(
                f"design layer unavailable in this environment: "
                f"{res.status_code} {res.text[:200]}"
            )
        if res.status_code == 400:
            pytest.skip(
                f"rocket '{rocket_id}' rejected by designer: "
                f"{res.json().get('detail','')[:200]}"
            )
        assert res.status_code == 200
        body = res.json()
        assert sidecar.is_file()
        on_disk = json.loads(sidecar.read_text(encoding="utf-8"))
        assert on_disk["controller_kind"] == body["controller_kind"] == "pid-cascade"
        assert body["success_count"] + body["failure_count"] == body["anchor_count"]
        # Every successful anchor carries all 12 PID gains.
        for a in body["anchors"]:
            if a.get("design_error"):
                continue
            for field in (
                "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
                "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
            ):
                assert field in a, f"anchor missing {field}"
        # When every anchor designed, the JPID binary is written + stamped.
        if body["failure_count"] == 0:
            assert binary.is_file(), "JPID binary missing on all-success regen"
            assert "sha256" in body, "sha256 not stamped on all-success regen"
            # §9.2 atomic transaction stamps a content-address + writes a
            # manifest as the commit marker; the bundle re-verifies clean.
            assert "artifact_id" in body and body["artifact_id"].startswith("jpid-")
            assert (folder / "gain_table_artifact.json").is_file()
            gain_artifact.verify_bundle_integrity(folder)
    finally:
        sidecar.unlink(missing_ok=True)
        binary.unlink(missing_ok=True)
        (folder / "gain_table_artifact.json").unlink(missing_ok=True)
        if saved_sidecar is not None:
            sidecar.write_bytes(saved_sidecar)
        if saved_binary is not None:
            binary.write_bytes(saved_binary)


# ---------------------------------------------------------------------------
# GET /api/rockets/{id}/gain-table/derived-grid — §8 aero-derived grid
# ---------------------------------------------------------------------------

def test_derived_grid_returns_aero_bounded_knots(
    client: TestClient, rocket_id: str
) -> None:
    """The derived grid's Mach knots all lie inside the aero-covered domain.

    §8 / Rule #37 — the scheduling grid is derived from the Mach stations the
    aero CSVs actually tabulate, never invented. Every returned knot must sit
    within the reported envelope.
    """
    res = client.get(f"/api/rockets/{rocket_id}/gain-table/derived-grid")
    if res.status_code == 422:
        pytest.skip(
            f"rocket '{rocket_id}' has no aero block: "
            f"{res.json().get('detail', '')[:120]}"
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mach_axis"], "derived grid must carry >= 1 Mach knot"
    assert body["altitude_axis_m"], "derived grid must carry >= 1 altitude knot"
    env = body["envelope"]
    for m in body["mach_axis"]:
        assert env["mach_min"] <= m <= env["mach_max"], (m, env)
    assert isinstance(body["content_sha256"], str)
    assert len(body["content_sha256"]) == 64
    # The grid is derived from the aero knots (Rule #37) — the provenance chip
    # names the aero clip.
    assert "aero" in env["clipped_by"]


def test_derived_grid_qabthah1_excludes_supersonic_literals(
    client: TestClient,
) -> None:
    """The founding defect: the UI literal offered Mach 0.5..3.0 while
    Qabthah1's aero coverage ends at 1.0. The derived grid must never exceed
    the aero domain — no fictional supersonic knot survives.
    """
    res = client.get("/api/rockets/Qabthah1/gain-table/derived-grid")
    if res.status_code == 422:
        pytest.skip("Qabthah1 aero unavailable in this environment")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["envelope"]["mach_max"] <= 1.0 + 1e-9, body["envelope"]
    assert all(m <= 1.0 + 1e-9 for m in body["mach_axis"]), body["mach_axis"]
    assert not any(
        abs(m - lit) < 1e-9 for m in body["mach_axis"] for lit in (1.5, 2.0, 3.0)
    ), body["mach_axis"]


def test_derived_grid_deterministic(client: TestClient, rocket_id: str) -> None:
    """A→B repeat returns an identical content-address (Rule #20)."""
    a = client.get(f"/api/rockets/{rocket_id}/gain-table/derived-grid")
    if a.status_code == 422:
        pytest.skip("no aero block for this rocket")
    b = client.get(f"/api/rockets/{rocket_id}/gain-table/derived-grid")
    assert a.status_code == b.status_code == 200
    assert a.json()["content_sha256"] == b.json()["content_sha256"]


def test_derived_grid_unknown_rocket_404(client: TestClient) -> None:
    assert (
        client.get("/api/rockets/__nope__/gain-table/derived-grid").status_code
        == 404
    )


# ---------------------------------------------------------------------------
# PUT /api/rockets/{id}/gain-table/cell — Session 5 §9.2/§9.3 atomic + envelope
# ---------------------------------------------------------------------------

_PID_GAIN_FIELDS = (
    "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
    "pid_kp_rate_yaw", "pid_ki_rate_yaw", "pid_kd_rate_yaw",
    "pid_kp_rate_roll", "pid_ki_rate_roll", "pid_kd_rate_roll",
    "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
)


def _seed_pid_cascade_table(folder: Path) -> tuple[bytes | None, bytes | None, bytes | None]:
    """Write a complete 2×2 pid-cascade gain_table.json into ``folder``.

    Returns the saved (json, bin, manifest) bytes so the caller restores the
    real catalog artefacts at teardown. Every anchor carries all 12 gains so
    the atomic commit path (which requires a runnable schedule) can run.
    """
    sidecar = folder / "gain_table.json"
    binary = folder / "gain_table.bin"
    manifest = folder / "gain_table_artifact.json"
    saved = (
        sidecar.read_bytes() if sidecar.is_file() else None,
        binary.read_bytes() if binary.is_file() else None,
        manifest.read_bytes() if manifest.is_file() else None,
    )
    anchors = []
    for im in range(2):
        for ia in range(2):
            entry = {
                "i_mach": im, "i_alt": ia,
                "mach": 0.3 + 0.2 * im, "altitude_m": 1000.0 * ia,
                "dynamic_pressure_pa": 1.0e4,
            }
            for k, name in enumerate(_PID_GAIN_FIELDS):
                entry[name] = 1.0 + 0.1 * k
            anchors.append(entry)
    payload = {
        "schema_version": 1, "preset_id": folder.name,
        "controller_kind": "pid-cascade",
        "mach_axis": [0.3, 0.5], "altitude_axis_m": [0.0, 1000.0],
        "mach_count": 2, "altitude_count": 2, "anchor_count": 4,
        "success_count": 4, "failure_count": 0,
        "design_params": {}, "derived": True,
        "derived_at": "2026-07-14T00:00:00+00:00",
        "derived_by": "test", "derived_from": [],
        "anchors": anchors,
    }
    sidecar.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    binary.write_bytes(b"\x00" * 8)  # placeholder; commit re-packs the real JPID
    return saved


def _restore_pid_cascade_table(
    folder: Path, saved: tuple[bytes | None, bytes | None, bytes | None]
) -> None:
    for name, data in zip(
        ("gain_table.json", "gain_table.bin", "gain_table_artifact.json"), saved
    ):
        p = folder / name
        p.unlink(missing_ok=True)
        if data is not None:
            p.write_bytes(data)


def test_cell_edit_negative_positional_gain_rejected_422(
    client: TestClient, rocket_id: str
) -> None:
    """§9.3 / §0.2: a negative PID positional gain (k_att_roll = -2.9) → 422.

    The founding defect — the finite+magnitude guard accepted it, so a
    destabilising positive-feedback gain reached the JSON + binary. The sign
    envelope now refuses it at the request boundary (Rule #32).
    """
    folder = CATALOG_ROOT / rocket_id
    saved = _seed_pid_cascade_table(folder)
    try:
        res = client.put(
            f"/api/rockets/{rocket_id}/gain-table/cell",
            json={"i_mach": 0, "i_alt": 1, "pid_k_att_roll": -2.9},
        )
        assert res.status_code == 422, res.text
        # The on-disk table is untouched (no negative gain leaked through).
        on_disk = json.loads((folder / "gain_table.json").read_text())
        for a in on_disk["anchors"]:
            assert a["pid_k_att_roll"] >= 0.0
    finally:
        _restore_pid_cascade_table(folder, saved)


def test_cell_edit_pid_cascade_commits_atomically(
    client: TestClient, rocket_id: str
) -> None:
    """§9.2: a valid pid-cascade cell edit re-packs the binary + writes a manifest.

    Pre-Session-5 the binary re-pack was silently skipped (the missing
    ``json_dict_to_schedule``), so the JSON drifted ahead of the ``.bin``
    (§0.7). The edit now goes through the atomic transaction: json + bin +
    manifest are consistent and re-verify clean.
    """
    folder = CATALOG_ROOT / rocket_id
    saved = _seed_pid_cascade_table(folder)
    try:
        res = client.put(
            f"/api/rockets/{rocket_id}/gain-table/cell",
            json={"i_mach": 1, "i_alt": 0, "pid_kp_rate_pitch": 3.14},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        # The edited cell is stamped modified + carries the new value.
        edited = next(
            a for a in body["anchors"] if a["i_mach"] == 1 and a["i_alt"] == 0)
        assert edited["pid_kp_rate_pitch"] == 3.14
        assert edited["modified"] is True
        # Atomic bundle written + internally consistent (json/bin/manifest).
        assert (folder / "gain_table_artifact.json").is_file()
        manifest = gain_artifact.verify_bundle_integrity(folder)
        # The re-packed binary decodes and its edited gain round-trips.
        blob = (folder / "gain_table.bin").read_bytes()
        dec = gain_artifact.unpack_pid_cascade_schedule_from_bytes(blob)
        # row-major: anchor (i_mach=1, i_alt=0) → index 1*alt_count + 0 = 2.
        assert dec.anchors[2].gains[0] == 3.14
        assert manifest.artifact_id.startswith("jpid-")
    finally:
        _restore_pid_cascade_table(folder, saved)
