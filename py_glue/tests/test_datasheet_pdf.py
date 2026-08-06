"""J-R12.1.4 — Rocket Product Datasheet PDF backend tests.

Covers ``py_glue/m13_py/server/datasheet_pdf.py``:

1. ``GET /api/rockets/{id}/datasheet.pdf`` returns 200 with
   ``application/pdf`` body bytes that start with ``%PDF-`` for a
   known rocket.
2. The endpoint 404s for an unknown rocket id (inherits from
   ``rocket_product.build_product_card``).
3. ``X-Datasheet-SHA256`` response header is a 64-character lowercase
   hex string.
4. ``Content-Disposition`` carries the rocket id in the filename.
5. :func:`render_datasheet_pdf` returns a deterministic canonical SHA
   when called twice with the same payload — even though the PDF
   bytes themselves drift on each call (ReportLab embeds /CreationDate).
6. The display name appears verbatim inside the raw PDF bytes for a
   short-name rocket (Helvetica is a standard font so ReportLab
   embeds text literally — a downstream rename would trip this test).
7. **Rule #9 wiring proof** — every rocket in ``GET /api/rockets``
   has a working ``/datasheet.pdf`` endpoint (no regression vs the
   product-card surface).
8. The canonical SHA stamped into the footer matches the
   ``X-Datasheet-SHA256`` header.

@req SR-PRODPAGE-007
@req SR-PRODPAGE-008
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "py_glue"))
if str(REPO_ROOT / "py_glue" / "m13_py") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "py_glue" / "m13_py"))

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("reportlab")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import datasheet_pdf  # noqa: E402
from m13_py.server import rocket_product as rp  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    """Flush catalog + product_card caches around the suite.

    Mirrors the fixture in ``test_rocket_product.py`` — other test
    modules may have warmed both LRU caches against a different
    filesystem snapshot.
    """
    rockets_mod._invalidate_cache()
    rp._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()
    rp._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Endpoint contract tests
# ---------------------------------------------------------------------------

def test_datasheet_pdf_known_rocket_returns_200_and_pdf_bytes(
    client: TestClient,
) -> None:
    """``GET /api/rockets/Qabthah1/datasheet.pdf`` → 200 + ``%PDF-`` body."""
    r = client.get("/api/rockets/Qabthah1/datasheet.pdf")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/pdf"), (
        r.headers["content-type"]
    )
    assert r.content[:5] == b"%PDF-", r.content[:32]
    # A non-trivial body — the PDF should weigh in at >= 1 KB even for
    # the smallest rocket (header + summary + at least one spec group
    # easily exceeds that). Sanity guard against an "empty PDF" regression.
    assert len(r.content) >= 1024, f"PDF too small: {len(r.content)} bytes"


def test_datasheet_pdf_unknown_rocket_returns_404(client: TestClient) -> None:
    """Unknown rocket ids return 404 with the offending id in ``detail``."""
    r = client.get(
        "/api/rockets/zzzzz_definitely_not_real_rocket/datasheet.pdf"
    )
    assert r.status_code == 404
    detail = r.json().get("detail", "")
    assert "zzzzz_definitely_not_real_rocket" in detail


def test_datasheet_pdf_sha_in_response_header(client: TestClient) -> None:
    """``X-Datasheet-SHA256`` is exactly a 64-char lowercase hex string."""
    r = client.get("/api/rockets/Qabthah1/datasheet.pdf")
    assert r.status_code == 200, r.text
    sha = r.headers.get("x-datasheet-sha256")
    assert sha is not None, "X-Datasheet-SHA256 header missing"
    assert _SHA256_RE.match(sha), f"not a SHA-256 hex digest: {sha!r}"


def test_datasheet_pdf_filename_header_present(client: TestClient) -> None:
    """``Content-Disposition`` carries the rocket id in the filename slot."""
    r = client.get("/api/rockets/Qabthah1/datasheet.pdf")
    assert r.status_code == 200, r.text
    cd = r.headers.get("content-disposition", "")
    assert "Qabthah1_datasheet.pdf" in cd, cd
    # Inline disposition keeps the PDF in-browser-viewable, matching
    # the user-facing "Download Datasheet (PDF)" link behaviour.
    assert cd.startswith("inline"), cd


def test_datasheet_pdf_canonical_hash_deterministic() -> None:
    """``render_datasheet_pdf`` returns the same SHA across re-renders.

    The PDF bytes drift because ReportLab embeds ``/CreationDate`` and a
    per-call document ID. The canonical SHA is computed from the input
    payload itself (sorted-key JSON), so it MUST stay constant. This is
    the determinism contract a reviewer relies on when re-deriving the
    hash from the upstream ``/product_card`` JSON.
    """
    card = {
        "id": "Qabthah1",
        "display_name": "Qabthah1",
        "classification": "test",
        "summary": "Sample summary",
        "mission_capabilities": ["cap A", "cap B"],
        "potential_targets": ["target X"],
        "technical_specs": [
            {"label": "Length", "value": "1.094 m", "group": "geometry"},
            {"label": "Mass (dry)", "value": "11.11 kg", "group": "mass"},
        ],
        "envelope": None,
        "validation_spec": None,
        "family": "tactical",
        "nation": None,
        "operator_class": None,
    }
    bytes1, sha1 = datasheet_pdf.render_datasheet_pdf(card)
    bytes2, sha2 = datasheet_pdf.render_datasheet_pdf(card)
    assert sha1 == sha2, "canonical SHA must be deterministic"
    assert _SHA256_RE.match(sha1), f"not a SHA-256 hex digest: {sha1!r}"
    # ReportLab's per-call ID + CreationDate guarantee the bytes drift.
    # If this assertion ever flips we should celebrate (and revisit the
    # SHA story), but for now it's our reminder of why we ship a
    # payload-level hash instead of a bytes hash.
    assert bytes1 != bytes2, (
        "ReportLab usually drifts bytes per call; "
        "if this no longer holds, revisit the determinism comment in "
        "datasheet_pdf.render_datasheet_pdf"
    )


def test_datasheet_pdf_contains_display_name_text(client: TestClient) -> None:
    """The display name appears verbatim in the raw PDF stream.

    ReportLab uses the standard ``Helvetica`` font with WinAnsiEncoding,
    so short ASCII identifiers carried in the document metadata + the
    title block render as literal ``(text)`` objects inside the PDF
    body (no compression on the small default cross-reference layout).
    A silent rename of the rocket's display name would trip this test
    before any UI session.

    NOTE: longer body strings (the section headings ``System
    Capabilities`` etc.) are emitted as character-positioned ``Tj``
    sequences by ReportLab's Paragraph layout engine, so they don't
    always survive a raw bytes-grep. The display name in the title
    DOES survive because ReportLab puts it through the PDF DocInfo
    metadata block as a literal string.
    """
    r = client.get("/api/rockets/Qabthah1/datasheet.pdf")
    assert r.status_code == 200, r.text
    body = r.content
    assert b"Qabthah1" in body, "display_name 'Qabthah1' missing from PDF"
    # The title metadata also contains "Datasheet".
    assert b"Datasheet" in body, "title metadata 'Datasheet' missing from PDF"


def test_all_rockets_have_datasheet_pdf_endpoint(client: TestClient) -> None:
    """Rule #9 wiring proof — every catalog rocket reaches /datasheet.pdf.

    Iterates the full ``/api/rockets`` listing and queries the
    datasheet PDF for each id. Mirrors
    ``test_all_rockets_have_product_card_endpoint`` from the product
    card suite — if ``build_product_card`` works, the PDF builder
    works too because they share the same DTO.
    """
    listing = client.get("/api/rockets")
    assert listing.status_code == 200, listing.text
    rockets = listing.json()
    assert len(rockets) >= 14, f"catalog regressed below 14 rockets: {len(rockets)}"

    failures: list[tuple[str, int, str]] = []
    for entry in rockets:
        rid = entry["id"]
        r = client.get(f"/api/rockets/{rid}/datasheet.pdf")
        if r.status_code != 200:
            failures.append((rid, r.status_code, r.text[:200]))
            continue
        if r.content[:5] != b"%PDF-":
            failures.append((rid, r.status_code, "missing %PDF- magic"))
            continue
        sha = r.headers.get("x-datasheet-sha256")
        if not sha or not _SHA256_RE.match(sha):
            failures.append((rid, r.status_code, f"bad sha header: {sha!r}"))

    assert not failures, f"datasheet PDF failed for: {failures}"


def test_datasheet_pdf_sha_header_matches_render_helper(
    client: TestClient,
) -> None:
    """``X-Datasheet-SHA256`` header equals the canonical SHA from
    :func:`render_datasheet_pdf` invoked on the same product card.

    Proves the endpoint hashes the same payload it renders (no
    canonicalisation drift between the wire helper and the
    HTTP route).
    """
    rid = "Qabthah1"
    r = client.get(f"/api/rockets/{rid}/datasheet.pdf")
    assert r.status_code == 200, r.text
    header_sha = r.headers.get("x-datasheet-sha256")

    card = rp.build_product_card(rid)
    _, helper_sha = datasheet_pdf.render_datasheet_pdf(card.model_dump())
    assert header_sha == helper_sha, (
        f"header SHA {header_sha!r} != helper SHA {helper_sha!r}"
    )


def test_render_datasheet_pdf_handles_empty_lists() -> None:
    """Empty capability + target lists degrade to a '—' placeholder row
    rather than raising — defends the SR-PRODPAGE-002 fallback for
    rockets whose datasheet.yaml has no marketing copy.
    """
    card = {
        "id": "empty_test",
        "display_name": "Empty Test",
        "classification": "test",
        "summary": "",
        "mission_capabilities": [],
        "potential_targets": [],
        "technical_specs": [],
        "envelope": None,
        "validation_spec": None,
        "family": None,
        "nation": None,
        "operator_class": None,
    }
    body, sha = datasheet_pdf.render_datasheet_pdf(card)
    assert body[:5] == b"%PDF-"
    assert _SHA256_RE.match(sha)
    # Display name still ends up in the PDF even with everything else empty.
    assert b"Empty Test" in body
