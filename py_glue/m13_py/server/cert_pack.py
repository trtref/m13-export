"""Read-only archive for certification bundles created before Phase 0B.

Certification generation depended on the retired FlightExecution v2 release
chain.  The producer and all of its signing/toolchain branches have been
removed.  ``POST /generate`` remains only as a body-free, stable containment
tombstone; existing bundles may still be listed and inspected.
"""
from __future__ import annotations

import json
import os
import re
import zipfile
from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import auth
from ._audience import audience
from ._flight_execution_containment import reject_flight_execution_v2
from ._record_durability import RecordCorruptError


router = APIRouter(prefix="/api/cert_pack", tags=["cert_pack"])
_REPO_ROOT = Path(__file__).resolve().parents[3]
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
_MAX_ARCHIVED_PDF_BYTES = 32 * 1024 * 1024
_MAX_ARCHIVED_PDF_COMPRESSION_RATIO = 200


class CertPackBundleCorruptError(RecordCorruptError):
    """Historical certification evidence is missing or cannot be parsed."""


class ListEntry(BaseModel):
    artifact_id: str = Field(..., **audience("operator"))
    project: str = Field(..., **audience("operator"))
    generated_at: str = Field(..., **audience("operator"))
    size_bytes: int = Field(..., **audience("operator"))
    sections_included: int = Field(..., **audience("operator"))
    sections_signed: int = Field(..., **audience("operator"))
    has_pdfa: bool = Field(False, **audience("operator"))
    standards: List[str] = Field(default_factory=list, **audience("operator"))


class ListResponse(BaseModel):
    bundles: List[ListEntry] = Field(..., **audience("operator"))


def _bundle_dir() -> Path:
    directory = Path(
        os.environ.get(
            "JIHAD_CERT_PACK_DIR",
            str(_REPO_ROOT / "artifacts" / "cert_packs"),
        )
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _check_artifact_id(artifact_id: str) -> None:
    if not _SAFE_ID.fullmatch(artifact_id):
        raise HTTPException(400, f"invalid artifact id: {artifact_id!r}")


def _read_manifest(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CertPackBundleCorruptError(
            f"manifest {path.name}: {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise CertPackBundleCorruptError(
            f"manifest {path.name}: top-level JSON value must be an object"
        )
    return payload


@router.post("/generate")
def generate(
    actor: str = Depends(auth.current_user),  # noqa: ARG001
) -> None:
    """Stable tombstone with no request body and no artifact side effect."""

    reject_flight_execution_v2("cert_pack_generate")


@router.get("/list", response_model=ListResponse)
def list_bundles(
    actor: str = Depends(auth.current_user),  # noqa: ARG001
) -> ListResponse:
    out: List[ListEntry] = []
    directory = _bundle_dir()
    for manifest_path in sorted(directory.glob("*.manifest.json")):
        manifest = _read_manifest(manifest_path)
        try:
            artifact_id = manifest["artifact_id"]
            if not isinstance(artifact_id, str) or not _SAFE_ID.fullmatch(artifact_id):
                raise ValueError("artifact_id is not a safe archive identifier")
            filename_id = manifest_path.name.removesuffix(".manifest.json")
            if artifact_id != filename_id:
                raise ValueError(
                    f"artifact_id {artifact_id!r} does not match filename "
                    f"identity {filename_id!r}"
                )
            project = str(manifest["project"])
            generated_at = str(manifest["generated_at"])
            counts = manifest["counts"]
            sections = manifest.get("sections", [])
        except (KeyError, TypeError, ValueError) as exc:
            raise CertPackBundleCorruptError(
                f"manifest {manifest_path.name}: required metadata missing: {exc}"
            ) from exc
        zip_path = directory / f"{artifact_id}.zip"
        if not zip_path.exists():
            raise CertPackBundleCorruptError(
                f"manifest {manifest_path.name} references missing zip: "
                f"{artifact_id}.zip"
            )
        has_pdfa = any(
            isinstance(section, dict)
            and section.get("filename") == "11_certification_report.pdf"
            and section.get("included")
            for section in sections
        )
        try:
            out.append(
                ListEntry(
                    artifact_id=artifact_id,
                    project=project,
                    generated_at=generated_at,
                    size_bytes=zip_path.stat().st_size,
                    sections_included=int(counts["sections_included"]),
                    sections_signed=int(counts["sections_signed"]),
                    has_pdfa=has_pdfa,
                    standards=list(manifest.get("standards", []) or []),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CertPackBundleCorruptError(
                f"manifest {manifest_path.name}: invalid metadata: {exc}"
            ) from exc
    return ListResponse(bundles=out)


def _simulate_restart_for_tests() -> None:
    """Re-scan all archive artifacts; this module has no mutable cache."""

    list_bundles(actor="durability-replay")


@router.get("/manifest/{artifact_id}")
def get_manifest(
    artifact_id: str,
    actor: str = Depends(auth.current_user),  # noqa: ARG001
) -> dict:
    _check_artifact_id(artifact_id)
    manifest_path = _bundle_dir() / f"{artifact_id}.manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, f"manifest not found: {artifact_id}")
    return _read_manifest(manifest_path)


@router.get("/download/{artifact_id}")
def download(
    artifact_id: str,
    actor: str = Depends(auth.current_user),  # noqa: ARG001
) -> FileResponse:
    _check_artifact_id(artifact_id)
    zip_path = _bundle_dir() / f"{artifact_id}.zip"
    if not zip_path.exists():
        raise HTTPException(404, f"bundle not found: {artifact_id}")
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=f"{artifact_id}.zip",
    )


@router.get("/pdf/{artifact_id}")
def download_pdf(
    artifact_id: str,
    actor: str = Depends(auth.current_user),  # noqa: ARG001
) -> Response:
    _check_artifact_id(artifact_id)
    zip_path = _bundle_dir() / f"{artifact_id}.zip"
    if not zip_path.exists():
        raise HTTPException(404, f"bundle not found: {artifact_id}")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            try:
                pdf_info = archive.getinfo("11_certification_report.pdf")
            except KeyError as exc:
                raise HTTPException(
                    404,
                    f"bundle {artifact_id} does not include a PDF/A report",
                ) from exc
            if pdf_info.file_size > _MAX_ARCHIVED_PDF_BYTES:
                raise CertPackBundleCorruptError(
                    f"bundle {artifact_id}.zip PDF is {pdf_info.file_size} bytes; "
                    f"archive limit is {_MAX_ARCHIVED_PDF_BYTES}"
                )
            if pdf_info.file_size > 0 and pdf_info.compress_size <= 0:
                raise CertPackBundleCorruptError(
                    f"bundle {artifact_id}.zip PDF has invalid compressed size"
                )
            if (
                pdf_info.file_size > 0
                and pdf_info.file_size
                > pdf_info.compress_size * _MAX_ARCHIVED_PDF_COMPRESSION_RATIO
            ):
                raise CertPackBundleCorruptError(
                    f"bundle {artifact_id}.zip PDF exceeds the allowed "
                    "compression ratio"
                )
            pdf_bytes = archive.read(pdf_info)
    except zipfile.BadZipFile as exc:
        raise CertPackBundleCorruptError(
            f"bundle {artifact_id}.zip is corrupt: {exc}"
        ) from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{artifact_id}-report.pdf"'
            ),
            "Content-Length": str(len(pdf_bytes)),
        },
    )
