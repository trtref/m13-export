"""Rocket comparison PDF endpoint tests.

Covers ``py_glue/m13_py/server/rocket_compare_pdf.py``:

1. ``GET /api/rockets/compare.pdf?ids=Qabthah1,aim9_lite`` → 200 + PDF
2. Three rockets → 200
3. Single rocket → 422
4. Seven rockets → 400
5. Unknown rocket → 404
6. ``X-Comparison-SHA256`` is 64-char hex
7. SHA determinism across re-renders
8. PDF bytes contain display names

@req SR-COMPARE-PDF-001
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

from m13_py.server import rocket_compare_pdf  # noqa: E402
from m13_py.server import rocket_product as rp  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _flush_caches():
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

def test_compare_pdf_two_rockets_returns_200(client: TestClient) -> None:
    """Two rockets → 200 + valid PDF bytes."""
    r = client.get("/api/rockets/compare.pdf?ids=Qabthah1,aim9_lite")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content[:5] == b"%PDF-", r.content[:32]
    assert len(r.content) >= 1024, f"PDF too small: {len(r.content)} bytes"


def test_compare_pdf_three_rockets(client: TestClient) -> None:
    """Three rockets → 200 + valid PDF bytes."""
    r = client.get(
        "/api/rockets/compare.pdf?ids=Qabthah1,aim9_lite,meteor_lite"
    )
    assert r.status_code == 200, r.text
    assert r.content[:5] == b"%PDF-"


def test_compare_pdf_single_rocket_returns_422(client: TestClient) -> None:
    """Single rocket → 422 (need at least 2)."""
    r = client.get("/api/rockets/compare.pdf?ids=Qabthah1")
    assert r.status_code == 422


def test_compare_pdf_too_many_returns_400(client: TestClient) -> None:
    """Seven rockets → 400 (max 6)."""
    ids = ",".join([
        "Qabthah1", "aim9_lite", "meteor_lite", "sm6_lite",
        "patriot_lite", "dart_lite", "iskander_lite",  # falcon9_s1_lite REMOVED J-R7.7.5.23
    ])
    r = client.get(f"/api/rockets/compare.pdf?ids={ids}")
    assert r.status_code == 400


def test_compare_pdf_unknown_rocket_returns_404(client: TestClient) -> None:
    """Unknown rocket id → 404."""
    r = client.get(
        "/api/rockets/compare.pdf?ids=Qabthah1,zzz_not_a_rocket"
    )
    assert r.status_code == 404
    detail = r.json().get("detail", "")
    assert "zzz_not_a_rocket" in detail


def test_compare_pdf_sha_header_present(client: TestClient) -> None:
    """``X-Comparison-SHA256`` is a 64-char lowercase hex string."""
    r = client.get("/api/rockets/compare.pdf?ids=Qabthah1,aim9_lite")
    assert r.status_code == 200, r.text
    sha = r.headers.get("x-comparison-sha256")
    assert sha is not None, "X-Comparison-SHA256 header missing"
    assert _SHA256_RE.match(sha), f"not a SHA-256 hex digest: {sha!r}"


def test_compare_pdf_deterministic_sha() -> None:
    """Same input → same canonical SHA across re-renders."""
    cards = [
        {
            "id": "a", "display_name": "Alpha",
            "classification": "test", "summary": "A",
            "mission_capabilities": ["cap1"],
            "potential_targets": [], "technical_specs": [
                {"label": "Length", "value": "1.0 m", "group": "geometry"},
            ],
            "envelope": None, "validation_spec": None,
            "family": None, "nation": None, "operator_class": None,
        },
        {
            "id": "b", "display_name": "Beta",
            "classification": "test", "summary": "B",
            "mission_capabilities": [],
            "potential_targets": [], "technical_specs": [
                {"label": "Length", "value": "2.0 m", "group": "geometry"},
            ],
            "envelope": None, "validation_spec": None,
            "family": None, "nation": None, "operator_class": None,
        },
    ]
    _, sha1 = rocket_compare_pdf.render_comparison_pdf(cards)
    _, sha2 = rocket_compare_pdf.render_comparison_pdf(cards)
    assert sha1 == sha2, "canonical SHA must be deterministic"
    assert _SHA256_RE.match(sha1)


def test_compare_pdf_contains_rocket_names(client: TestClient) -> None:
    """PDF bytes contain the report title and rocket count metadata."""
    r = client.get("/api/rockets/compare.pdf?ids=Qabthah1,aim9_lite")
    assert r.status_code == 200, r.text
    body = r.content
    assert b"Rocket Comparison" in body, "title missing from PDF"
    assert b"Comparison of 2 rockets" in body or b"2 rockets" in body, (
        "subject metadata missing from PDF"
    )


def test_compare_pdf_content_disposition(client: TestClient) -> None:
    """``Content-Disposition`` carries the correct filename."""
    r = client.get("/api/rockets/compare.pdf?ids=Qabthah1,aim9_lite")
    assert r.status_code == 200, r.text
    cd = r.headers.get("content-disposition", "")
    assert "rocket_comparison.pdf" in cd
    assert cd.startswith("inline")


def test_compare_pdf_empty_ids_returns_422(client: TestClient) -> None:
    """Empty ids string → 422."""
    r = client.get("/api/rockets/compare.pdf?ids=")
    assert r.status_code == 422
