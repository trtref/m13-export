#!/usr/bin/env python3
"""R3.12 — Certification Artifact Bundler (cert pack generator).

Aggregates DO-178C + MIL-STD-882E + AIAA G-077 evidence artifacts from
the JIHAD repository into a single reproducible, optionally-signed
ZIP + JSON bundle for regulatory submission.

Sections in the pack
--------------------
00_manifest.json          — artifact ID, git metadata, section SHAs
01_srs.yaml               — SRS (verbatim copy of docs/system/SRS.yaml)
02_traceability.json      — SR → {code_locations, test_locations}
03_mdb.yaml               — parameters + commands + algorithms catalog
04_vv_plan.md             — verification & validation plan
05_safety_case.md         — DAL justifications + safety argument
06_failure_matrix.yaml    — FMEA / FMECA matrix
07_coverage_r3.md         — coverage report for current release
08_traceability_matrix.md — system requirement traceability
09_mcdc_matrix.md         — MC/DC coverage matrix for DAL-A paths
10_signatures.json        — Ed25519 signatures per section (optional)

Reproducibility
---------------
The manifest is deterministic: same repository state + same generator
version → byte-identical output. This is a hard requirement for audit
trails (DO-178C §11.14). We achieve it by:

  * Canonical JSON encoding (sorted keys, no whitespace drift).
  * SHA-256 hashes over raw section bytes.
  * Explicit git metadata (commit, dirty state, tag).
  * Explicit generator version embedded in the manifest.
  * No timestamps in section bodies — only in the top-level manifest,
    which the caller can fix via ``--fixed-timestamp``.

Usage
-----
    # Default: generate bundle for current repo state
    python3 tools/cert_pack_generator.py \\
        --output /tmp/certpack_qabthah1.zip \\
        --project qabthah1

    # With deterministic timestamp (for reproducible builds)
    python3 tools/cert_pack_generator.py \\
        --output /tmp/certpack.zip \\
        --project qabthah1 \\
        --fixed-timestamp 2026-05-10T00:00:00Z

    # Signed bundle (requires JIHAD_AUDIT_SIGNING_KEY env var)
    JIHAD_AUDIT_SIGNING_KEY=$(cat ~/.jihad/signing.key.b64) \\
      python3 tools/cert_pack_generator.py \\
        --output /tmp/certpack.zip \\
        --project qabthah1 \\
        --sign

@req SR-CERT-001 SR-CERT-002 SR-CERT-003 SR-CERT-004 SR-CERT-005
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Generator version (bump on wire-format changes)
# ---------------------------------------------------------------------------
GENERATOR_NAME = "jihad.cert_pack_generator"
GENERATOR_VERSION = "1.0.0"
SCHEMA_VERSION = "cert-pack-v1"


class CertificationTraceabilityError(ValueError):
    """A signed certification artifact was requested with open DAL-A gaps."""

    def __init__(self, gap_ids: List[str]) -> None:
        self.gap_ids = tuple(gap_ids)
        super().__init__(
            "signed cert pack blocked by unresolved DAL-A traceability gaps: "
            + ", ".join(gap_ids)
        )

# Standards claimed by this bundle. Present in the manifest for the
# auditor to see which compliance frameworks the pack addresses.
SUPPORTED_STANDARDS: List[str] = [
    "DO-178C",         # Software Considerations in Airborne Systems
    "MIL-STD-882E",    # System Safety
    "AIAA-G-077",      # Guide for Verification and Validation of Computational Sim
    "STANAG-4404",     # Ada/C++ safety-critical language subsets
    # Removed from the default list 2026-05-11 — JIHAD targets tactical-
    # aerospace (DoD/FAA path), not civil airworthiness or ESA space-launch:
    #   * SAE-ARP4754A (civil aircraft system-level development)
    #   * ECSS-E-ST-40C (European space software engineering)
    # Callers that need either for EU export / FAA civil certification
    # should pass them explicitly via `--standards DO-178C,SAE-ARP4754A,...`.
]


# ---------------------------------------------------------------------------
# Section manifest (internal bookkeeping)
# ---------------------------------------------------------------------------
@dataclass
class Section:
    """One section of the cert pack.

    Attributes
    ----------
    name : str
        Internal section key (e.g., "srs").
    filename : str
        Path inside the ZIP archive (e.g., "01_srs.yaml").
    source_path : Optional[Path]
        Absolute path to the source file in the repo. None for sections
        generated at runtime (manifest, traceability, signatures).
    content : Optional[bytes]
        In-memory content for generated sections. None for sections
        that are plain file copies.
    required : bool
        If True, missing source_path raises. If False, the section is
        silently skipped (for optional docs like the MC/DC matrix).
    dal : str
        DAL level justification (for the manifest audit trail).
    description : str
        Human-readable purpose (for the manifest).
    """

    name: str
    filename: str
    source_path: Optional[Path] = None
    content: Optional[bytes] = None
    required: bool = True
    dal: str = "C"
    description: str = ""


# ---------------------------------------------------------------------------
# Repo + git helpers
# ---------------------------------------------------------------------------
def find_repo_root() -> Path:
    """Walk up from this script to find the repo root.

    The repo root is identified by containing ``PROGRESS.md`` (the
    single marker used by tools/req_scanner.py and other tooling)."""
    p = Path(__file__).resolve().parent
    while p != p.parent:
        if (p / "PROGRESS.md").exists():
            return p
        p = p.parent
    return Path(__file__).resolve().parent.parent


def _git(args: List[str], cwd: Path) -> str:
    """Run a git command, returning stripped stdout. Empty string on failure.

    Never raises — we want the cert pack to be generable even on a
    repo without git (e.g., inside a tarball). The manifest will
    simply record ``git_commit: null`` in that case.
    """
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            return ""
        return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


def collect_git_metadata(repo_root: Path) -> Dict[str, Any]:
    """Gather reproducibility metadata from the git state."""
    commit = _git(["rev-parse", "HEAD"], repo_root)
    short = _git(["rev-parse", "--short=12", "HEAD"], repo_root)
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root)
    tag = _git(["describe", "--tags", "--exact-match", "HEAD"], repo_root)
    dirty = bool(_git(["status", "--porcelain"], repo_root))
    commit_date = _git(
        ["show", "-s", "--format=%cI", "HEAD"], repo_root
    )
    return {
        "commit": commit or None,
        "commit_short": short or None,
        "branch": branch or None,
        "tag": tag or None,
        "dirty": dirty,
        "commit_date": commit_date or None,
    }


# ---------------------------------------------------------------------------
# Hash / canonical JSON helpers
# ---------------------------------------------------------------------------
def sha256_hex(data: bytes) -> str:
    """SHA-256 of bytes, hex-encoded."""
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> bytes:
    """Canonical UTF-8 JSON encoding (sorted keys, no trailing whitespace).

    Used for deterministic hashing of structured sections. This is the
    same encoding the audit chain uses for entry hashes — keeping them
    consistent means an external verifier only needs one serializer."""
    return json.dumps(
        obj,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Traceability builder
# ---------------------------------------------------------------------------
def build_traceability(repo_root: Path) -> Dict[str, Any]:
    """Build the cert-pack view from the canonical traceability generator."""
    tool = repo_root / "tools" / "build_traceability_matrix.py"
    proc = subprocess.run(
        [sys.executable, str(tool), "--format", "json"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "canonical traceability generator failed: "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    try:
        canonical = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("canonical traceability generator emitted invalid JSON") from exc

    by_sr: Dict[str, Dict[str, Any]] = {}
    dal_a_gaps: List[str] = []
    for row in canonical.get("rows", []):
        sr_id = row["id"]
        status = row["status"]
        by_sr[sr_id] = {
            "code": row["component_actual"],
            "test": row["test_file_actual"],
            "has_code": bool(row["component_actual"]),
            "has_test": bool(row["test_file_actual"]),
            "dal": row["dal"],
            "category": row["category"],
            "phase": row["phase"],
            "verification": row["verification"],
            "status": status,
        }
        if row["dal"] == "A" and status != "traced":
            dal_a_gaps.append(sr_id)

    summary = canonical.get("summary", {})
    return {
        "schema": "jihad-traceability-v2",
        "source_schema": canonical.get("schema_version"),
        "total_srs": len(by_sr),
        "total_orphans": summary.get("by_status", {}).get("orphan", 0),
        "dal_a_gaps": sorted(dal_a_gaps),
        "release_eligible": not dal_a_gaps,
        "summary": summary,
        "requirements": dict(sorted(by_sr.items())),
    }


def _load_srs_metadata(srs_path: Path) -> Dict[str, Dict[str, Any]]:
    """Parse SRS.yaml into {id: metadata}.

    We do the parse ourselves with a tiny regex rather than depending on
    PyYAML — the file is machine-written and we only need a handful of
    fields. Keeping the scanner lightweight means it runs anywhere the
    stdlib runs.
    """
    if not srs_path.exists():
        return {}
    text = srs_path.read_text(encoding="utf-8")
    # Block-scanning: one entry = "- id: SR-..." + indented fields.
    result: Dict[str, Dict[str, Any]] = {}
    current: Optional[Dict[str, Any]] = None
    cur_id: Optional[str] = None
    for line in text.splitlines():
        m = re.match(r"^\s*-\s+id:\s*(SR-\S+)\s*$", line)
        if m:
            if cur_id is not None and current is not None:
                result[cur_id] = current
            cur_id = m.group(1)
            current = {}
            continue
        if current is None:
            continue
        m = re.match(r"^\s+(\w+):\s*(.*)$", line)
        if m:
            k, v = m.group(1), m.group(2).strip()
            # Strip trailing comments and quotes.
            v = re.sub(r"\s*#.*$", "", v).strip()
            if v.startswith('"') and v.endswith('"'):
                v = v[1:-1]
            if v.startswith("'") and v.endswith("'"):
                v = v[1:-1]
            current[k] = v
    if cur_id is not None and current is not None:
        result[cur_id] = current
    return result


# ---------------------------------------------------------------------------
# Section discovery (declarative)
# ---------------------------------------------------------------------------
def discover_sections(repo_root: Path) -> List[Section]:
    """Return the canonical list of sections, in numbered order.

    Sections with ``required=False`` may be missing without aborting
    the build — the manifest records ``included: false`` for them.
    """
    docs = repo_root / "docs" / "system"
    return [
        Section(
            name="srs",
            filename="01_srs.yaml",
            source_path=docs / "SRS.yaml",
            required=True,
            dal="A",
            description="System Requirements Specification (machine-readable).",
        ),
        Section(
            name="mdb",
            filename="03_mdb.yaml",
            source_path=docs / "MDB.yaml",
            required=True,
            dal="B",
            description="Mission Database — parameters, commands, algorithms.",
        ),
        Section(
            name="vv_plan",
            filename="04_vv_plan.md",
            source_path=docs / "VV_PLAN.md",
            required=True,
            dal="B",
            description="Verification & validation plan.",
        ),
        Section(
            name="safety_case",
            filename="05_safety_case.md",
            source_path=docs / "SAFETY_CASE.md",
            required=True,
            dal="A",
            description="Safety case — DAL justifications + argument.",
        ),
        Section(
            name="failure_matrix",
            filename="06_failure_matrix.yaml",
            source_path=docs / "FAILURE_MATRIX.yaml",
            required=True,
            dal="A",
            description="FMEA / FMECA matrix.",
        ),
        Section(
            name="coverage",
            filename="07_coverage_r3.md",
            source_path=docs / "COVERAGE_R3.md",
            required=False,
            dal="C",
            description="Release coverage declaration.",
        ),
        Section(
            name="traceability_matrix",
            filename="08_traceability_matrix.md",
            source_path=docs / "TRACEABILITY.md",
            required=False,
            dal="B",
            description="Mission-to-SR traceability matrix.",
        ),
        Section(
            name="mcdc_matrix",
            filename="09_mcdc_matrix.md",
            source_path=docs / "MCDC_MATRIX.md",
            required=False,
            dal="A",
            description="Modified Condition / Decision Coverage matrix (DAL-A paths).",
        ),
        # ── Standards-evidence catalogs (R3.10 dashboard sources) ─────
        # Optional because the populators emit these on demand; a
        # bundle generated on a fresh clone before any populator runs
        # gracefully omits them.
        Section(
            name="standards_stanag4404",
            filename="12_stanag4404_munitions_safety.yaml",
            source_path=docs / "standards" / "stanag_4404_munitions_safety.yaml",
            required=False,
            dal="C",
            description=(
                "STANAG 4404 munitions-safety rule mapping (J-R3.10.4). "
                "Rule IDs + JIHAD evidence linkage; full rule text is "
                "NATO-restricted distribution (placeholder)."
            ),
        ),
    ]


# ---------------------------------------------------------------------------
# Artifact ID (DOI-like)
# ---------------------------------------------------------------------------
def build_artifact_id(
    project: str,
    git: Dict[str, Any],
    timestamp: datetime,
) -> str:
    """Generate a DOI-like identifier for this bundle.

    Format: ``JIHAD-CERT-{project}-{git_short}-{YYYYMMDDTHHMMZ}``

    Example: ``JIHAD-CERT-qabthah1-a1b2c3d45678-20260510T1430Z``

    If git metadata is absent, use ``nogit`` as the commit tag.
    """
    git_tag = git.get("commit_short") or "nogit"
    ts = timestamp.strftime("%Y%m%dT%H%MZ")
    # Sanitize project (letters, digits, -, _ only).
    proj_safe = re.sub(r"[^A-Za-z0-9_-]", "", project) or "unnamed"
    return f"JIHAD-CERT-{proj_safe}-{git_tag}-{ts}"


# ---------------------------------------------------------------------------
# Build core
# ---------------------------------------------------------------------------
@dataclass
class BuildResult:
    """Outcome of :func:`build_cert_pack`."""

    artifact_id: str
    output_path: Path
    manifest_path: Path
    manifest: Dict[str, Any]
    signatures: Dict[str, str] = field(default_factory=dict)
    signing_public_key_b64: Optional[str] = None


def _gather_content(sec: Section) -> Optional[bytes]:
    """Return the raw bytes of a section, or None if it's optional + missing."""
    if sec.content is not None:
        return sec.content
    if sec.source_path is None:
        return None
    if not sec.source_path.exists():
        if sec.required:
            raise FileNotFoundError(
                f"Required cert-pack section '{sec.name}' missing: "
                f"{sec.source_path}"
            )
        return None
    return sec.source_path.read_bytes()


def _sign_section(section_hash: str) -> Optional[str]:
    """Sign a section hash with the audit Ed25519 key, if configured.

    Returns base64(signature) or None if signing is unavailable.
    """
    try:
        # Import locally to avoid forcing the server module at import time.
        from m13_py.server import audit as _audit  # noqa: F401
    except Exception:  # allow-silent-except: DAL-D tooling — signing unavailable returns None (J-R7.7.0)
        return None
    try:
        from m13_py.server.audit import sign_bytes  # type: ignore
        return sign_bytes(section_hash.encode("ascii"))
    except Exception:  # allow-silent-except: DAL-D tooling — signing unavailable returns None (J-R7.7.0)
        return None


def _public_key_b64() -> Optional[str]:
    """Return the Ed25519 verification key (base64), or None."""
    try:
        from m13_py.server.audit import public_key_b64  # type: ignore
        return public_key_b64()
    except Exception:  # allow-silent-except: DAL-D tooling — key unavailable returns None (J-R7.7.0)
        return None


def _calibration_public_key_metadata(repo_root: Path) -> Dict[str, Any]:
    path = repo_root / "docs" / "system" / "keys" / "calibration_public_ed25519.hex"
    if not path.exists():
        return {
            "present": False,
            "algorithm": "ed25519",
            "source": str(path.relative_to(repo_root)),
        }
    raw = path.read_bytes()
    text = raw.decode("ascii", errors="ignore").strip()
    if len(text) == 64 and all(c in "0123456789abcdefABCDEF" for c in text):
        key = bytes.fromhex(text)
        public_key_hex = text.lower()
    else:
        key = raw.strip()
        public_key_hex = key.hex()
    return {
        "present": len(key) == 32,
        "algorithm": "ed25519",
        "source": str(path.relative_to(repo_root)),
        "public_key_b64": base64.b64encode(key).decode("ascii") if len(key) == 32 else None,
        "public_key_sha256": sha256_hex(key) if len(key) == 32 else None,
        "fingerprint16": sha256_hex(key)[:16] if len(key) == 32 else None,
        "public_key_hex": public_key_hex if len(key) == 32 else None,
    }




def build_cert_pack(
    project: str,
    output_path: Path,
    *,
    repo_root: Optional[Path] = None,
    fixed_timestamp: Optional[datetime] = None,
    sign: bool = False,
    standards: Optional[List[str]] = None,
    pdfa: bool = False,
) -> BuildResult:
    """Build a cert pack ZIP at ``output_path``.

    Parameters
    ----------
    project : str
        Project/vehicle identifier (e.g., "qabthah1"). Embedded in the
        artifact ID and manifest.
    output_path : Path
        Target ZIP path. Parent directory is created if needed.
    repo_root : Path | None
        Repository root. Auto-detected if None.
    fixed_timestamp : datetime | None
        If set, used as the manifest's ``generated_at`` timestamp. When
        None, wall-clock UTC is used. Set this for reproducible builds.
    sign : bool
        If True, attempt to sign each section hash with the audit
        Ed25519 key. Silently produces unsigned bundle if the key is
        unavailable (``signed_sections: 0`` in the manifest).
    standards : list[str] | None
        Override the list of standards the bundle claims compliance
        against. Defaults to :data:`SUPPORTED_STANDARDS`.
    pdfa : bool
        If True, render an additional ``11_certification_report.pdf``
        (PDF/A-1b conformant) summarising the manifest, append it to
        the bundle, and add a corresponding entry to the manifest
        ``sections`` array. The PDF is deterministic — two builds
        against the same evidence + fixed timestamp produce
        byte-identical PDFs. Requires the ``reportlab`` dependency
        (already pinned in py_glue/requirements.txt for R3.11.5).
        DAL C — the PDF is human-readable evidence, not the
        authoritative artifact (the underlying JSON/YAML are).
    """
    repo_root = repo_root or find_repo_root()
    ts = fixed_timestamp or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    git = collect_git_metadata(repo_root)
    artifact_id = build_artifact_id(project, git, ts)

    # --- Step 1: gather sections -------------------------------------------
    section_specs = discover_sections(repo_root)

    # Generated-on-the-fly section: traceability.  Failure is fatal: a
    # certification bundle must never replace missing evidence with an error
    # document and continue as if the required section were present.
    trace = build_traceability(repo_root)
    if sign and trace["dal_a_gaps"]:
        raise CertificationTraceabilityError(trace["dal_a_gaps"])
    section_specs.insert(
        1,
        Section(
            name="traceability",
            filename="02_traceability.json",
            content=canonical_json(trace),
            required=True,
            dal="B",
            description=(
                "SR → code/test mapping from the canonical traceability matrix; "
                "signed release is blocked by any DAL-A gap."
            ),
        ),
    )

    section_specs.append(
        Section(
            name="calibration_public_key",
            filename="13_calibration_public_key.hex",
            source_path=repo_root / "docs" / "system" / "keys" / "calibration_public_ed25519.hex",
            required=False,
            dal="B",
            description=(
                "Independent CAL Ed25519 public key used for writable "
                "post-flash calibration records."
            ),
        )
    )
    # --- Step 2: compute hashes per included section -----------------------
    section_records: List[Dict[str, Any]] = []
    section_payloads: Dict[str, bytes] = {}
    signatures: Dict[str, str] = {}
    included_sections = 0
    signed_sections = 0

    for sec in section_specs:
        content = _gather_content(sec)
        if content is None:
            section_records.append({
                "name": sec.name,
                "filename": sec.filename,
                "included": False,
                "required": sec.required,
                "dal": sec.dal,
                "description": sec.description,
                "sha256": None,
                "size_bytes": 0,
            })
            continue

        section_payloads[sec.filename] = content
        sha = sha256_hex(content)
        record: Dict[str, Any] = {
            "name": sec.name,
            "filename": sec.filename,
            "included": True,
            "required": sec.required,
            "dal": sec.dal,
            "description": sec.description,
            "sha256": sha,
            "size_bytes": len(content),
        }
        if sign:
            sig = _sign_section(sha)
            if sig is not None:
                signatures[sec.filename] = sig
                record["signature"] = sig
                signed_sections += 1
        section_records.append(record)
        included_sections += 1

    # --- Step 3: assemble top-level manifest --------------------------------
    effective_standards = standards if standards is not None else SUPPORTED_STANDARDS
    manifest: Dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "artifact_id": artifact_id,
        "release_eligibility": {
            "traceability": {
                "eligible": trace["release_eligible"],
                "dal_a_gap_count": len(trace["dal_a_gaps"]),
                "dal_a_gaps": trace["dal_a_gaps"],
            },
        },
        "project": project,
        "generated_at": ts.isoformat().replace("+00:00", "Z"),
        "generator": {
            "name": GENERATOR_NAME,
            "version": GENERATOR_VERSION,
        },
        "git": git,
        "standards": effective_standards,
        "calibration_signing": _calibration_public_key_metadata(repo_root),
        "counts": {
            "sections_total": len(section_specs),
            "sections_included": included_sections,
            "sections_signed": signed_sections,
        },
        "sections": section_records,
    }
    if sign:
        manifest["signing"] = {
            "algorithm": "ed25519",
            "public_key_b64": _public_key_b64(),
            "sign_over": "section_sha256_hex",
            "encoding": "base64",
        }

    # --- Step 3.5: optional PDF/A archival report --------------------------
    # We render the PDF from the *preliminary* manifest (everything
    # except its own section record). The PDF then gets its own
    # section appended to the manifest, hashed + optionally signed.
    # This gives us:
    #   * a deterministic PDF (input is a stable dict)
    #   * a manifest entry that records the PDF's SHA-256
    #   * the PDF can be re-rendered offline from `00_manifest.json`
    #     alone (tools/cert_pack_pdfa.py --manifest ...)
    if pdfa:
        try:
            from cert_pack_pdfa import render_cert_pack_pdfa  # type: ignore
        except Exception as exc:
            raise RuntimeError(
                "PDF/A rendering requested but cert_pack_pdfa module is "
                f"not importable: {exc}"
            ) from exc
        pdf_bytes = render_cert_pack_pdfa(manifest, fixed_timestamp=ts)
        pdf_filename = "11_certification_report.pdf"
        pdf_sha = sha256_hex(pdf_bytes)
        pdf_record: Dict[str, Any] = {
            "name": "certification_report_pdfa",
            "filename": pdf_filename,
            "included": True,
            "required": False,
            "dal": "C",
            "description": "PDF/A-1b archival summary of the manifest.",
            "sha256": pdf_sha,
            "size_bytes": len(pdf_bytes),
        }
        if sign:
            sig = _sign_section(pdf_sha)
            if sig is not None:
                signatures[pdf_filename] = sig
                pdf_record["signature"] = sig
                signed_sections += 1
        section_records.append(pdf_record)
        section_payloads[pdf_filename] = pdf_bytes
        included_sections += 1
        manifest["counts"]["sections_total"] = len(section_specs) + 1
        manifest["counts"]["sections_included"] = included_sections
        manifest["counts"]["sections_signed"] = signed_sections
        manifest["sections"] = section_records

    manifest_bytes = canonical_json(manifest)
    section_payloads["00_manifest.json"] = manifest_bytes

    # Signatures section (separate so tools can fetch just signatures).
    if sign and signatures:
        sig_payload = canonical_json({
            "schema": "jihad-certpack-signatures-v1",
            "artifact_id": artifact_id,
            "algorithm": "ed25519",
            "public_key_b64": _public_key_b64(),
            "signatures": dict(sorted(signatures.items())),
        })
        section_payloads["10_signatures.json"] = sig_payload

    # --- Step 4: write ZIP --------------------------------------------------
    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Use a temp file + rename for atomicity (no half-written bundles
    # leak into the output dir on CTRL-C).
    tmp_fd, tmp_name = tempfile.mkstemp(
        suffix=".zip.tmp",
        dir=str(output_path.parent),
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        # ZIP_DEFLATED + fixed mtime → reproducible bundles across runs.
        mtime = ts.timetuple()[:6]  # (Y, M, D, h, m, s) for ZipInfo
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as z:
            # Sort so the zip's central directory order is deterministic.
            for fname in sorted(section_payloads.keys()):
                info = zipfile.ZipInfo(filename=fname, date_time=mtime)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16  # regular file, 0644
                z.writestr(info, section_payloads[fname])
        tmp_path.replace(output_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    manifest_path = output_path.with_suffix(".manifest.json")
    manifest_path.write_bytes(manifest_bytes)

    return BuildResult(
        artifact_id=artifact_id,
        output_path=output_path,
        manifest_path=manifest_path,
        manifest=manifest,
        signatures=signatures,
        signing_public_key_b64=_public_key_b64() if sign else None,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_fixed_timestamp(raw: str) -> datetime:
    """Parse ``YYYY-MM-DDTHH:MM:SSZ`` or any fromisoformat-compatible string."""
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    return datetime.fromisoformat(raw)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="JIHAD Certification Artifact Bundler (R3.12).",
    )
    parser.add_argument(
        "--project",
        required=True,
        help="Project/vehicle identifier (e.g., qabthah1).",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Output ZIP path.",
    )
    parser.add_argument(
        "--fixed-timestamp",
        default=None,
        help="Override generation timestamp (ISO-8601, UTC). For reproducible builds.",
    )
    parser.add_argument(
        "--sign",
        action="store_true",
        help="Sign section hashes with the audit Ed25519 key (if configured).",
    )
    parser.add_argument(
        "--standards",
        default=None,
        help="Comma-separated standards list (overrides default). Example: DO-178C,MIL-STD-882E.",
    )
    parser.add_argument(
        "--pdfa",
        action="store_true",
        help=(
            "Also render a PDF/A-1b archival report and append it as "
            "`11_certification_report.pdf` to the bundle. Requires "
            "reportlab (already pinned)."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress the human-readable summary.",
    )
    args = parser.parse_args(argv)

    fixed_ts = _parse_fixed_timestamp(args.fixed_timestamp) if args.fixed_timestamp else None
    standards = [s.strip() for s in args.standards.split(",")] if args.standards else None

    try:
        result = build_cert_pack(
            project=args.project,
            output_path=Path(args.output),
            fixed_timestamp=fixed_ts,
            sign=args.sign,
            standards=standards,
            pdfa=args.pdfa,
        )
    except FileNotFoundError as exc:
        print(f"[cert_pack_generator] FATAL: {exc}", file=sys.stderr)
        return 2

    if not args.quiet:
        print(f"[cert_pack_generator] Wrote {result.output_path}")
        print(f"  Artifact ID: {result.artifact_id}")
        print(f"  Manifest:    {result.manifest_path}")
        print(
            f"  Sections:    {result.manifest['counts']['sections_included']}/"
            f"{result.manifest['counts']['sections_total']} included, "
            f"{result.manifest['counts']['sections_signed']} signed"
        )
        if result.signing_public_key_b64:
            print(f"  Public key:  {result.signing_public_key_b64[:40]}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
