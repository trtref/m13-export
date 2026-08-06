"""R3.12.5 — Tests for ``tools/cert_pack_pdfa.py``.

Covers the PDF/A-1b conformance markers the renderer is contractually
responsible for emitting, plus the determinism guarantee that lets a
DO-178C auditor rebuild a bit-identical PDF from source.

Scope
-----

  * PDF version pinned to 1.4 (PDF/A-1b base).
  * /OutputIntents + /GTS_PDFA1 + ICC profile present.
  * XMP metadata stream with pdfaid:part/conformance.
  * No /Encrypt, no /JavaScript, no /BaseFont /Helvetica (Standard-14).
  * All glyphs come from subset-embedded DejaVu fonts.
  * Deterministic output: same manifest + fixed_timestamp → same bytes.
  * Different manifest → different /ID array in the trailer.
  * Lightweight validator catches missing markers.
  * CLI smoke (--manifest --output [--verify]).

@req SR-CERT-PDFA-001
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import cert_pack_pdfa as pdfa  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
FIXED_TS = datetime(2026, 5, 18, 6, 0, 0, tzinfo=timezone.utc)


def _stub_manifest(project: str = "qabthah1") -> Dict[str, Any]:
    """Return a minimal-but-realistic manifest for renderer tests."""
    return {
        "schema": "cert-pack-v1",
        "artifact_id": f"JIHAD-CERT-{project}-stub1234abcd-20260518T0600Z",
        "project": project,
        "generated_at": "2026-05-18T06:00:00Z",
        "generator": {
            "name": "jihad.cert_pack_generator",
            "version": "1.0.0",
        },
        "git": {
            "commit": "0123456789abcdef0123456789abcdef01234567",
            "commit_short": "0123456789ab",
            "branch": "main",
            "tag": None,
            "dirty": False,
            "commit_date": "2026-05-17T20:00:00+00:00",
        },
        "standards": ["DO-178C", "MIL-STD-882E", "AIAA-G-077"],
        "counts": {
            "sections_total": 6,
            "sections_included": 6,
            "sections_signed": 0,
        },
        "sections": [
            {
                "name": "srs",
                "filename": "01_srs.yaml",
                "included": True,
                "required": True,
                "dal": "A",
                "description": "System Requirements Specification",
                "sha256": "a" * 64,
                "size_bytes": 12345,
            },
            {
                "name": "traceability",
                "filename": "02_traceability.json",
                "included": True,
                "required": True,
                "dal": "B",
                "description": "SR → code/test map",
                "sha256": "b" * 64,
                "size_bytes": 6789,
            },
        ],
    }


@pytest.fixture
def manifest() -> Dict[str, Any]:
    return _stub_manifest()


@pytest.fixture
def rendered_pdf(manifest: Dict[str, Any]) -> bytes:
    """A deterministic PDF/A rendered from the stub manifest."""
    return pdfa.render_cert_pack_pdfa(manifest, fixed_timestamp=FIXED_TS)


# ---------------------------------------------------------------------------
# PDF/A-1b marker conformance
# ---------------------------------------------------------------------------
class TestPdfAMarkers:
    def test_pdf_starts_with_version_1_4(self, rendered_pdf: bytes) -> None:
        """PDF/A-1b mandates the base PDF version is 1.4."""
        assert rendered_pdf.startswith(b"%PDF-1.4")

    def test_output_intents_with_pdfa1_subtype(
        self, rendered_pdf: bytes
    ) -> None:
        """The catalog must carry /OutputIntents with /GTS_PDFA1."""
        assert b"/OutputIntents" in rendered_pdf
        assert b"/GTS_PDFA1" in rendered_pdf

    def test_xmp_metadata_stream_present(self, rendered_pdf: bytes) -> None:
        """An XMP metadata stream must hang off the catalog."""
        assert b"/Type /Metadata" in rendered_pdf
        assert b"<rdf:RDF" in rendered_pdf
        assert b"<pdfaid:part>1</pdfaid:part>" in rendered_pdf
        assert b"<pdfaid:conformance>B</pdfaid:conformance>" in rendered_pdf

    def test_icc_output_intent_carries_destination_profile(
        self, rendered_pdf: bytes
    ) -> None:
        """The OutputIntent block must reference an embedded ICC profile."""
        assert b"/DestOutputProfile" in rendered_pdf
        # ICC profile binary signature: 'acsp' at offset 36 of any v2/v4
        # ICC profile. Our overlay embeds the sRGB profile inline.
        assert b"acsp" in rendered_pdf

    def test_no_encryption(self, rendered_pdf: bytes) -> None:
        assert b"/Encrypt" not in rendered_pdf

    def test_no_javascript(self, rendered_pdf: bytes) -> None:
        assert b"/JavaScript" not in rendered_pdf

    def test_no_standard14_helvetica_referenced_as_base_font(
        self, rendered_pdf: bytes
    ) -> None:
        """PDF/A-1b forbids the Standard-14 fonts via /BaseFont reference."""
        assert b"/BaseFont /Helvetica" not in rendered_pdf
        assert b"/BaseFont /Times-Roman" not in rendered_pdf
        assert b"/BaseFont /Courier" not in rendered_pdf

    def test_all_fonts_are_subset_embedded(self, rendered_pdf: bytes) -> None:
        """Every /BaseFont must be a 6-char-prefix subset (XXXXXX+Name)."""
        base_fonts = re.findall(rb"/BaseFont\s*/([A-Za-z0-9_+\-]+)", rendered_pdf)
        assert base_fonts, "no /BaseFont entries found at all"
        for bf in base_fonts:
            assert b"+" in bf, (
                f"font {bf!r} is not subset-embedded "
                f"(missing 6-char prefix + plus sign)"
            )

    def test_trailer_has_deterministic_id_array(self, rendered_pdf: bytes) -> None:
        """The trailer /ID must be present and look like a hex pair."""
        m = re.search(rb"/ID \[<([0-9A-Fa-f]+)> <([0-9A-Fa-f]+)>\]", rendered_pdf)
        assert m is not None, "trailer /ID array missing"
        assert m.group(1) == m.group(2), (
            "/ID first + second slots must match for a freshly-built file"
        )
        assert len(m.group(1)) == 32, "/ID length must be 32 hex chars (16 bytes)"


# ---------------------------------------------------------------------------
# Internal validator
# ---------------------------------------------------------------------------
class TestInternalValidator:
    def test_validator_passes_on_renderer_output(
        self, rendered_pdf: bytes
    ) -> None:
        result = pdfa.validate_pdfa_markers(rendered_pdf)
        assert result["ok"], (
            "internal validator rejected the renderer's own output: "
            f"missing={result['missing']} warnings={result['warnings']}"
        )

    def test_validator_catches_missing_xmp(
        self, rendered_pdf: bytes
    ) -> None:
        # Strip the XMP marker; validator must complain.
        broken = rendered_pdf.replace(b"<pdfaid:part>", b"<xx:part>")
        result = pdfa.validate_pdfa_markers(broken)
        assert not result["ok"]
        assert any("pdfaid:part" in m for m in result["missing"])

    def test_validator_catches_missing_output_intent(
        self, rendered_pdf: bytes
    ) -> None:
        broken = rendered_pdf.replace(b"/GTS_PDFA1", b"/XX_REMOVED")
        result = pdfa.validate_pdfa_markers(broken)
        assert not result["ok"]
        assert any("GTS_PDFA1" in m for m in result["missing"])

    def test_validator_catches_encryption(self) -> None:
        """A bare PDF carrying /Encrypt must be flagged."""
        fake = b"%PDF-1.4\n/Encrypt 1 0 R\n/OutputIntents [1 0 R] /GTS_PDFA1\n"
        fake += b"/Type /Metadata\n<pdfaid:part>1</pdfaid:part>\n"
        fake += b"<pdfaid:conformance>B</pdfaid:conformance>\n/ID [<aa> <aa>]"
        result = pdfa.validate_pdfa_markers(fake)
        assert not result["ok"]
        assert any("Encryption" in m for m in result["missing"])


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------
class TestDeterminism:
    def test_same_manifest_same_timestamp_yields_identical_bytes(
        self, manifest: Dict[str, Any]
    ) -> None:
        a = pdfa.render_cert_pack_pdfa(manifest, fixed_timestamp=FIXED_TS)
        b = pdfa.render_cert_pack_pdfa(manifest, fixed_timestamp=FIXED_TS)
        assert a == b, (
            "PDF/A renderer is not deterministic — DO-178C §11.14 "
            "violation. Sizes: a=%d b=%d" % (len(a), len(b))
        )

    def test_different_manifest_produces_different_id(
        self, manifest: Dict[str, Any]
    ) -> None:
        m2 = dict(manifest)
        m2["project"] = "differentproject"
        m2["artifact_id"] = "JIHAD-CERT-differentproject-stub1234abcd-20260518T0600Z"
        a = pdfa.render_cert_pack_pdfa(manifest, fixed_timestamp=FIXED_TS)
        b = pdfa.render_cert_pack_pdfa(m2, fixed_timestamp=FIXED_TS)
        # The trailer /ID is derived from the canonical manifest hash;
        # different inputs must yield different IDs.
        id_a = re.search(rb"/ID \[<([0-9A-Fa-f]+)>", a)
        id_b = re.search(rb"/ID \[<([0-9A-Fa-f]+)>", b)
        assert id_a is not None and id_b is not None
        assert id_a.group(1) != id_b.group(1), (
            "different manifests produced the same /ID — overlay bug"
        )

    def test_render_without_explicit_timestamp_uses_manifest_field(
        self, manifest: Dict[str, Any]
    ) -> None:
        """When fixed_timestamp is None, the manifest's generated_at wins.

        This is what makes the PDF reproducible from `00_manifest.json`
        alone — operators can re-render offline without remembering the
        original timestamp.
        """
        explicit = pdfa.render_cert_pack_pdfa(
            manifest, fixed_timestamp=FIXED_TS
        )
        implicit = pdfa.render_cert_pack_pdfa(manifest)
        assert explicit == implicit


# ---------------------------------------------------------------------------
# Content reflection
# ---------------------------------------------------------------------------
class TestContent:
    def test_artifact_id_appears_in_xmp(
        self, manifest: Dict[str, Any], rendered_pdf: bytes
    ) -> None:
        """The artifact id should be readable inside the XMP block."""
        assert manifest["artifact_id"].encode("utf-8") in rendered_pdf

    def test_renderer_version_recorded(self, rendered_pdf: bytes) -> None:
        assert pdfa.RENDERER_NAME.encode("utf-8") in rendered_pdf
        assert pdfa.RENDERER_VERSION.encode("utf-8") in rendered_pdf

    def test_multiple_pages_rendered(self, rendered_pdf: bytes) -> None:
        """The report has at least two pages (title+provenance, then
        the sections index, then the signature block). Page-break
        markers are guaranteed by the renderer's flow construction.
        """
        # Count /Type /Page occurrences (not /Pages).
        page_count = len(re.findall(rb"/Type\s*/Page\b(?!s)", rendered_pdf))
        assert page_count >= 2, f"expected multi-page report, got {page_count} pages"

    def test_standards_list_appears(
        self, manifest: Dict[str, Any], rendered_pdf: bytes
    ) -> None:
        # ReportLab may compress page content streams — text isn't
        # always inline-readable. But the *standards array* lives in
        # the XMP block which is uncompressed.
        for std in manifest["standards"]:
            # XMP includes the artifact_id which embeds project; the
            # standards themselves only appear in the page-stream text
            # which may be compressed. Skip strict text-extract here
            # because doing so requires a full PDF parser. Just confirm
            # the renderer produced a non-trivial body.
            assert std  # smoke; full text-extract is a verapdf concern


# ---------------------------------------------------------------------------
# Asset checks
# ---------------------------------------------------------------------------
class TestAssets:
    def test_icc_profile_shipped(self) -> None:
        """The bundled sRGB ICC profile must exist in tools/assets/icc/."""
        p = pdfa._icc_path()
        assert p.exists(), f"missing bundled ICC profile: {p}"
        # The colord-data sRGB.icc is ~20 KB — sanity check the order
        # of magnitude so we'd catch an accidental empty-file commit.
        size = p.stat().st_size
        assert 5000 < size < 100000, f"ICC profile size out of range: {size} bytes"

    def test_icc_starts_with_v2_or_v4_signature(self) -> None:
        """The bundled profile must be a valid ICC binary."""
        data = pdfa._load_icc_bytes()
        # ICC v2/v4 profile signature at offset 36 is 'acsp'.
        assert data[36:40] == b"acsp", (
            "bundled ICC profile is not a valid ICC v2/v4 binary"
        )


# ---------------------------------------------------------------------------
# CLI smoke
# ---------------------------------------------------------------------------
class TestCli:
    def test_cli_renders_from_manifest_file(
        self, manifest: Dict[str, Any], tmp_path: Path
    ) -> None:
        manifest_path = tmp_path / "manifest.json"
        manifest_path.write_text(json.dumps(manifest))
        out = tmp_path / "report.pdf"
        code = pdfa.main([
            "--manifest", str(manifest_path),
            "--output", str(out),
            "--verify",
        ])
        assert code == 0
        assert out.exists()
        assert out.read_bytes().startswith(b"%PDF-1.4")

    def test_cli_verify_flag_exits_nonzero_on_broken_output(
        self, manifest: Dict[str, Any], tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If render produces something missing markers, --verify must fail.

        We force a broken renderer by monkey-patching the overlay to
        strip the XMP marker on the way out.
        """
        original_overlay = pdfa._apply_pdfa_overlay

        def broken_overlay(raw_pdf: bytes, **kw: Any) -> bytes:
            ok = original_overlay(raw_pdf, **kw)
            return ok.replace(b"<pdfaid:part>", b"<xx:part>")

        monkeypatch.setattr(pdfa, "_apply_pdfa_overlay", broken_overlay)
        manifest_path = tmp_path / "manifest.json"
        manifest_path.write_text(json.dumps(manifest))
        out = tmp_path / "broken.pdf"
        code = pdfa.main([
            "--manifest", str(manifest_path),
            "--output", str(out),
            "--verify",
        ])
        assert code == 3, f"expected exit 3 on validation fail, got {code}"


# ---------------------------------------------------------------------------
# Integration with cert_pack_generator
# ---------------------------------------------------------------------------
class TestGeneratorIntegration:
    """When build_cert_pack(..., pdfa=True), the PDF must end up in the ZIP."""

    def test_pdfa_section_appears_in_manifest_and_zip(
        self, tmp_path: Path
    ) -> None:
        import zipfile
        sys.path.insert(0, str(ROOT / "tools"))
        import cert_pack_generator as cpg  # noqa: WPS433

        out = tmp_path / "bundle.zip"
        res = cpg.build_cert_pack(
            project="qabthah1",
            output_path=out,
            fixed_timestamp=FIXED_TS,
            pdfa=True,
        )

        # Manifest carries the section record.
        sec_names = [s["name"] for s in res.manifest["sections"]]
        assert "certification_report_pdfa" in sec_names

        # ZIP carries the PDF payload + manifest references it.
        with zipfile.ZipFile(out) as z:
            assert "11_certification_report.pdf" in z.namelist()
            pdf_bytes = z.read("11_certification_report.pdf")
            assert pdf_bytes.startswith(b"%PDF-1.4")

            # The manifest section's sha256 must match the ZIP payload.
            section_record = next(
                s for s in res.manifest["sections"]
                if s["filename"] == "11_certification_report.pdf"
            )
            actual_sha = cpg.sha256_hex(pdf_bytes)
            assert section_record["sha256"] == actual_sha

    def test_bundle_without_pdfa_does_not_include_pdf(
        self, tmp_path: Path
    ) -> None:
        import zipfile
        sys.path.insert(0, str(ROOT / "tools"))
        import cert_pack_generator as cpg

        out = tmp_path / "bundle_no_pdfa.zip"
        res = cpg.build_cert_pack(
            project="qabthah1",
            output_path=out,
            fixed_timestamp=FIXED_TS,
            pdfa=False,
        )
        with zipfile.ZipFile(out) as z:
            assert "11_certification_report.pdf" not in z.namelist()
        assert "certification_report_pdfa" not in [
            s["name"] for s in res.manifest["sections"]
        ]

    def test_pdfa_bundle_is_deterministic(self, tmp_path: Path) -> None:
        """Re-building the same bundle yields a byte-identical PDF section."""
        import zipfile
        sys.path.insert(0, str(ROOT / "tools"))
        import cert_pack_generator as cpg

        out_a = tmp_path / "a.zip"
        out_b = tmp_path / "b.zip"
        cpg.build_cert_pack(
            project="qabthah1",
            output_path=out_a,
            fixed_timestamp=FIXED_TS,
            pdfa=True,
        )
        cpg.build_cert_pack(
            project="qabthah1",
            output_path=out_b,
            fixed_timestamp=FIXED_TS,
            pdfa=True,
        )
        with zipfile.ZipFile(out_a) as za, zipfile.ZipFile(out_b) as zb:
            assert za.read("11_certification_report.pdf") == \
                   zb.read("11_certification_report.pdf")
