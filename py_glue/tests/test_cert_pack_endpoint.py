"""Archive and containment contracts for ``/api/cert_pack/*``."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from m13_py.server import cert_pack


@pytest.fixture()
def archive(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("JIHAD_CERT_PACK_DIR", str(tmp_path))
    return tmp_path


def _seed_bundle(directory: Path, artifact_id: str = "historical-cert") -> None:
    manifest = {
        "artifact_id": artifact_id,
        "project": "legacy-project",
        "generated_at": "2026-08-01T00:00:00Z",
        "counts": {"sections_included": 2, "sections_signed": 1},
        "standards": ["DO-178C"],
        "sections": [
            {"filename": "11_certification_report.pdf", "included": True}
        ],
    }
    (directory / f"{artifact_id}.manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    with zipfile.ZipFile(directory / f"{artifact_id}.zip", "w") as bundle:
        bundle.writestr("00_manifest.json", json.dumps(manifest))
        bundle.writestr("11_certification_report.pdf", b"%PDF-1.4\nlegacy\n")


def test_authenticated_generate_is_body_free_stable_tombstone() -> None:
    with pytest.raises(HTTPException) as refusal:
        cert_pack.generate(actor="viewer")
    assert refusal.value.status_code == 409
    assert refusal.value.detail["reason"] == "flight_execution_v2_contained"
    assert refusal.value.detail["operation"] == "cert_pack_generate"


def test_historical_bundle_list_manifest_download_and_pdf_remain(
    archive: Path,
) -> None:
    _seed_bundle(archive)

    listing = cert_pack.list_bundles(actor="engineer")
    item = listing.bundles[0]
    assert item.artifact_id == "historical-cert"
    assert item.has_pdfa is True
    assert not hasattr(item, "download_url")
    assert not hasattr(item, "manifest_url")
    assert not hasattr(item, "pdf_url")

    manifest = cert_pack.get_manifest("historical-cert", actor="engineer")
    assert manifest["project"] == "legacy-project"

    bundle = cert_pack.download("historical-cert", actor="engineer")
    assert bundle.media_type == "application/zip"

    pdf = cert_pack.download_pdf("historical-cert", actor="engineer")
    assert pdf.body.startswith(b"%PDF-1.4")


def test_unknown_archive_item_is_404(archive: Path) -> None:
    for call in (
        lambda: cert_pack.get_manifest("missing", actor="engineer"),
        lambda: cert_pack.download("missing", actor="engineer"),
    ):
        with pytest.raises(HTTPException) as missing:
            call()
        assert missing.value.status_code == 404


def test_corrupt_historical_manifest_fails_loud(archive: Path) -> None:
    path = archive / "broken.manifest.json"
    path.write_text("not-json", encoding="utf-8")
    with pytest.raises(cert_pack.CertPackBundleCorruptError, match="broken"):
        cert_pack._simulate_restart_for_tests()


def test_missing_archive_zip_fails_loud(archive: Path) -> None:
    manifest = {
        "artifact_id": "missing-zip",
        "project": "legacy-project",
        "generated_at": "2026-08-01T00:00:00Z",
        "counts": {"sections_included": 1, "sections_signed": 0},
    }
    (archive / "missing-zip.manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    with pytest.raises(cert_pack.CertPackBundleCorruptError, match="missing zip"):
        cert_pack._simulate_restart_for_tests()


@pytest.mark.parametrize("artifact_id", ["../escape", "nested/name"])
def test_manifest_artifact_id_cannot_escape_archive_root(
    archive: Path,
    artifact_id: str,
) -> None:
    manifest = {
        "artifact_id": artifact_id,
        "project": "legacy-project",
        "generated_at": "2026-08-01T00:00:00Z",
        "counts": {"sections_included": 1, "sections_signed": 0},
    }
    (archive / "unsafe.manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    with pytest.raises(cert_pack.CertPackBundleCorruptError, match="safe archive"):
        cert_pack._simulate_restart_for_tests()


def test_manifest_identity_must_match_its_filename(archive: Path) -> None:
    _seed_bundle(archive, artifact_id="actual")
    path = archive / "actual.manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["artifact_id"] = "other"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(cert_pack.CertPackBundleCorruptError, match="filename identity"):
        cert_pack._simulate_restart_for_tests()


def test_pdf_archive_read_is_bounded_before_decompression(
    archive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_bundle(archive)
    monkeypatch.setattr(cert_pack, "_MAX_ARCHIVED_PDF_BYTES", 8)
    with pytest.raises(cert_pack.CertPackBundleCorruptError, match="archive limit"):
        cert_pack.download_pdf("historical-cert", actor="engineer")
