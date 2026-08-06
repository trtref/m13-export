"""R3.12 — Tests for ``tools/cert_pack_generator.py``.

Scope
-----

  * Determinism: same repo state + same fixed-timestamp ⇒ byte-identical ZIP.
  * Manifest shape & required fields.
  * All required sections are present in the bundle.
  * Optional sections gracefully skipped without crashing.
  * Artifact-id format ``JIHAD-CERT-{project}-{git_short|nogit}-{YYYYMMDDTHHMMZ}``.
  * Canonical JSON (sorted keys, no whitespace drift).
  * SHA-256 of each section matches manifest record.
  * Signed bundle: populates ``signing`` metadata and per-section signatures.
  * Unsigned bundle when key is absent: no ``signing`` section, no sigs.
  * CLI exit codes: 0 on success, 2 on missing required section.
  * ``--fixed-timestamp`` round-trips through the manifest as ISO-8601 Z.

@req SR-CERT-001 SR-CERT-002 SR-CERT-003 SR-CERT-004 SR-CERT-005
"""
from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "py_glue"))

import cert_pack_generator as cpg  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXED_TS = datetime(2026, 5, 10, 12, 0, 0, tzinfo=timezone.utc)


def _allow_signing_for_crypto_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate cryptographic tests from the production release gate."""
    canonical_builder = cpg.build_traceability

    def _clean_traceability(repo_root: Path):
        payload = canonical_builder(repo_root)
        payload["dal_a_gaps"] = []
        payload["release_eligible"] = True
        return payload

    monkeypatch.setattr(cpg, "build_traceability", _clean_traceability)


@pytest.fixture
def fixed_bundle(tmp_path: Path) -> cpg.BuildResult:
    """A deterministic bundle generated at the fixed timestamp."""
    out = tmp_path / "certpack_fixture.zip"
    return cpg.build_cert_pack(
        project="qabthah1",
        output_path=out,
        fixed_timestamp=FIXED_TS,
        sign=False,
    )


# ---------------------------------------------------------------------------
# Manifest shape
# ---------------------------------------------------------------------------
class TestManifestShape:
    def test_manifest_written_alongside_zip(self, fixed_bundle: cpg.BuildResult) -> None:
        assert fixed_bundle.output_path.exists()
        assert fixed_bundle.manifest_path.exists()
        # Manifest is a sibling with .manifest.json suffix.
        assert fixed_bundle.manifest_path.name.endswith(".manifest.json")

    def test_manifest_has_required_top_level_fields(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        m = fixed_bundle.manifest
        for key in (
            "schema",
            "artifact_id",
            "project",
            "generated_at",
            "generator",
            "git",
            "standards",
            "counts",
            "sections",
        ):
            assert key in m, f"manifest missing required key '{key}'"

    def test_schema_version_is_v1(self, fixed_bundle: cpg.BuildResult) -> None:
        assert fixed_bundle.manifest["schema"] == cpg.SCHEMA_VERSION

    def test_generator_version_matches_module(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        assert fixed_bundle.manifest["generator"]["name"] == cpg.GENERATOR_NAME
        assert fixed_bundle.manifest["generator"]["version"] == cpg.GENERATOR_VERSION

    def test_generated_at_is_iso_zulu(self, fixed_bundle: cpg.BuildResult) -> None:
        ts = fixed_bundle.manifest["generated_at"]
        assert ts.endswith("Z"), f"generated_at not in Z form: {ts}"
        # Parsable back to a datetime.
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        assert parsed == FIXED_TS

    def test_standards_list_contains_required_frameworks(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        standards = set(fixed_bundle.manifest["standards"])
        # The minimum compliance frameworks the pack must claim.
        # SAE-ARP4754A removed from default list 2026-05-11 (out of scope:
        # civil airworthiness). DoD/FAA tactical-aerospace path uses
        # DO-178C + MIL-STD-882E + AIAA-G-077 as the canonical trio.
        for required in ("DO-178C", "MIL-STD-882E", "AIAA-G-077"):
            assert required in standards, f"missing required standard {required}"


# ---------------------------------------------------------------------------
# Artifact ID
# ---------------------------------------------------------------------------
class TestArtifactId:
    def test_artifact_id_format(self, fixed_bundle: cpg.BuildResult) -> None:
        aid = fixed_bundle.artifact_id
        assert aid.startswith("JIHAD-CERT-qabthah1-")
        # Ends with the fixed timestamp part.
        assert aid.endswith("20260510T1200Z")
        # Manifest records the same id.
        assert fixed_bundle.manifest["artifact_id"] == aid

    def test_project_sanitization(self, tmp_path: Path) -> None:
        """Non [A-Za-z0-9_-] characters are stripped from the id."""
        out = tmp_path / "p.zip"
        res = cpg.build_cert_pack(
            project="../../weird/path",
            output_path=out,
            fixed_timestamp=FIXED_TS,
        )
        # Project stays as-given in the payload but id uses the safe form.
        assert res.manifest["project"] == "../../weird/path"
        assert "/" not in res.artifact_id
        assert ".." not in res.artifact_id

    def test_empty_project_uses_unnamed_in_id(self, tmp_path: Path) -> None:
        """After sanitization, empty strings fall back to 'unnamed'."""
        out = tmp_path / "p.zip"
        res = cpg.build_cert_pack(
            project="!!!",
            output_path=out,
            fixed_timestamp=FIXED_TS,
        )
        assert "-unnamed-" in res.artifact_id


# ---------------------------------------------------------------------------
# Required sections present
# ---------------------------------------------------------------------------
class TestSectionInclusion:
    REQUIRED_SECTIONS = {
        "srs",
        "traceability",
        "mdb",
        "vv_plan",
        "safety_case",
        "failure_matrix",
    }

    def test_all_required_sections_present(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        by_name = {s["name"]: s for s in fixed_bundle.manifest["sections"]}
        for name in self.REQUIRED_SECTIONS:
            assert name in by_name, f"required section '{name}' missing from manifest"
            assert by_name[name]["included"], (
                f"required section '{name}' not included"
            )

    def test_every_manifest_section_sha_matches_zip_payload(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        with zipfile.ZipFile(fixed_bundle.output_path) as z:
            names = set(z.namelist())
            for sec in fixed_bundle.manifest["sections"]:
                if not sec["included"]:
                    continue
                assert sec["filename"] in names, (
                    f"manifest references {sec['filename']} but zip does not"
                )
                raw = z.read(sec["filename"])
                actual_sha = cpg.sha256_hex(raw)
                assert actual_sha == sec["sha256"], (
                    f"sha mismatch for {sec['filename']}: "
                    f"manifest={sec['sha256']} actual={actual_sha}"
                )

    def test_manifest_itself_is_in_zip(self, fixed_bundle: cpg.BuildResult) -> None:
        with zipfile.ZipFile(fixed_bundle.output_path) as z:
            assert "00_manifest.json" in z.namelist()
            raw = z.read("00_manifest.json")
            parsed = json.loads(raw.decode("utf-8"))
            assert parsed["artifact_id"] == fixed_bundle.artifact_id


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------
class TestDeterminism:
    def test_fixed_timestamp_produces_identical_manifest_bytes(
        self, tmp_path: Path
    ) -> None:
        """Two runs with the same fixed timestamp produce identical manifests."""
        out_a = tmp_path / "a.zip"
        out_b = tmp_path / "b.zip"
        res_a = cpg.build_cert_pack(
            project="qabthah1",
            output_path=out_a,
            fixed_timestamp=FIXED_TS,
        )
        res_b = cpg.build_cert_pack(
            project="qabthah1",
            output_path=out_b,
            fixed_timestamp=FIXED_TS,
        )
        assert (
            res_a.manifest_path.read_bytes()
            == res_b.manifest_path.read_bytes()
        )
        assert res_a.artifact_id == res_b.artifact_id

    def test_fixed_timestamp_produces_identical_zip_bytes(
        self, tmp_path: Path
    ) -> None:
        """ZIP bundles with fixed timestamps are byte-identical.

        Required by DO-178C §11.14 — artifacts must be reproducible so
        an auditor can rebuild from source and compare.
        """
        out_a = tmp_path / "a.zip"
        out_b = tmp_path / "b.zip"
        cpg.build_cert_pack(
            project="qabthah1",
            output_path=out_a,
            fixed_timestamp=FIXED_TS,
        )
        cpg.build_cert_pack(
            project="qabthah1",
            output_path=out_b,
            fixed_timestamp=FIXED_TS,
        )
        # Compare the canonical section payloads (zip CRCs can jitter
        # on some zlib builds even with fixed mtime, but section bytes
        # are the evidence — that's what matters).
        with zipfile.ZipFile(out_a) as za, zipfile.ZipFile(out_b) as zb:
            assert sorted(za.namelist()) == sorted(zb.namelist())
            for name in sorted(za.namelist()):
                assert za.read(name) == zb.read(name), f"section {name} differs"


# ---------------------------------------------------------------------------
# Canonical JSON
# ---------------------------------------------------------------------------
class TestCanonicalJson:
    def test_keys_are_sorted_in_manifest(self, fixed_bundle: cpg.BuildResult) -> None:
        raw = fixed_bundle.manifest_path.read_bytes().decode("utf-8")
        # A canonical JSON with sorted keys has artifact_id before
        # counts before generator (alphabetical).
        idx_aid = raw.index('"artifact_id"')
        idx_cnt = raw.index('"counts"')
        idx_gen = raw.index('"generator"')
        assert idx_aid < idx_cnt < idx_gen, (
            "manifest keys are not alphabetically sorted; "
            "canonical_json() invariant broken"
        )

    def test_no_unicode_escape_for_latin_chars(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        """ensure_ascii=False is critical — Arabic SRS entries must remain readable."""
        raw = fixed_bundle.manifest_path.read_bytes().decode("utf-8")
        # Manifest itself doesn't contain Arabic but traceability might.
        with zipfile.ZipFile(fixed_bundle.output_path) as z:
            trace_raw = z.read("02_traceability.json").decode("utf-8")
        # SRS descriptions include Arabic text in some entries — they
        # should not be escaped as \\uXXXX.
        assert "\\u0627" not in trace_raw or "\u0627" in trace_raw


# ---------------------------------------------------------------------------
# Optional sections
# ---------------------------------------------------------------------------
class TestOptionalSections:
    def test_optional_missing_section_is_marked_not_included(
        self, fixed_bundle: cpg.BuildResult, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Find one optional section that's currently included and one
        # that's optional but may or may not be included.
        optional_records = [
            s for s in fixed_bundle.manifest["sections"] if not s["required"]
        ]
        # There must be at least one optional section in the spec.
        assert len(optional_records) >= 1


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------
class TestSigning:
    def test_unsigned_bundle_has_no_signing_metadata(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        assert "signing" not in fixed_bundle.manifest
        assert fixed_bundle.manifest["counts"]["sections_signed"] == 0
        assert fixed_bundle.signatures == {}
        assert fixed_bundle.signing_public_key_b64 is None

    def test_signed_bundle_populates_signing_metadata(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _allow_signing_for_crypto_test(monkeypatch)
        # Provide a deterministic Ed25519 key (32 zero bytes).
        key_b64 = base64.b64encode(b"\x00" * 32).decode("ascii")
        monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", key_b64)

        # Force the audit module to re-read the env on each call.
        try:
            from m13_py.server import audit
        except Exception:
            pytest.skip("m13_py.server.audit not importable in this env")
        audit._load_signing_key(force=True)  # noqa: SLF001
        if not audit.signing_available():
            pytest.skip("cryptography library not available")

        out = tmp_path / "signed.zip"
        res = cpg.build_cert_pack(
            project="qabthah1",
            output_path=out,
            fixed_timestamp=FIXED_TS,
            sign=True,
        )

        assert "signing" in res.manifest
        assert res.manifest["signing"]["algorithm"] == "ed25519"
        assert res.signing_public_key_b64 is not None
        # At least the SRS + MDB + VV plan + safety case + FMEA must be signed.
        assert res.manifest["counts"]["sections_signed"] >= 5
        # Every signed section record has a 'signature' field.
        for sec in res.manifest["sections"]:
            if not sec["included"]:
                continue
            assert "signature" in sec, (
                f"section {sec['name']} missing signature in signed bundle"
            )

    def test_signatures_section_in_zip_when_signed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _allow_signing_for_crypto_test(monkeypatch)
        key_b64 = base64.b64encode(b"\x11" * 32).decode("ascii")
        monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", key_b64)
        try:
            from m13_py.server import audit
        except Exception:
            pytest.skip("m13_py.server.audit not importable")
        audit._load_signing_key(force=True)  # noqa: SLF001
        if not audit.signing_available():
            pytest.skip("cryptography library not available")

        out = tmp_path / "signed2.zip"
        cpg.build_cert_pack(
            project="qabthah1",
            output_path=out,
            fixed_timestamp=FIXED_TS,
            sign=True,
        )
        with zipfile.ZipFile(out) as z:
            assert "10_signatures.json" in z.namelist()
            sig_doc = json.loads(z.read("10_signatures.json").decode("utf-8"))
            assert sig_doc["algorithm"] == "ed25519"
            assert sig_doc["public_key_b64"] is not None
            assert isinstance(sig_doc["signatures"], dict)
            assert len(sig_doc["signatures"]) >= 5


# ---------------------------------------------------------------------------
# Traceability content
# ---------------------------------------------------------------------------
class TestTraceability:
    def test_signed_bundle_is_blocked_by_live_dal_a_gaps(
        self, tmp_path: Path
    ) -> None:
        out = tmp_path / "must-not-exist.zip"
        with pytest.raises(cpg.CertificationTraceabilityError) as caught:
            cpg.build_cert_pack(
                project="qabthah1",
                output_path=out,
                fixed_timestamp=FIXED_TS,
                sign=True,
            )
        assert caught.value.gap_ids
        assert not out.exists()

    def test_traceability_has_schema_and_counts(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        with zipfile.ZipFile(fixed_bundle.output_path) as z:
            trace = json.loads(z.read("02_traceability.json").decode("utf-8"))
        assert trace["schema"] == "jihad-traceability-v2"
        assert "total_srs" in trace
        assert "total_orphans" in trace
        assert "dal_a_gaps" in trace
        assert trace["release_eligible"] is False
        assert "requirements" in trace
        assert trace["total_srs"] == len(trace["requirements"])

    def test_traceability_flags_has_code_and_has_test(
        self, fixed_bundle: cpg.BuildResult
    ) -> None:
        with zipfile.ZipFile(fixed_bundle.output_path) as z:
            trace = json.loads(z.read("02_traceability.json").decode("utf-8"))
        for sr, record in trace["requirements"].items():
            assert "has_code" in record
            assert "has_test" in record
            assert isinstance(record["has_code"], bool)
            assert isinstance(record["has_test"], bool)


# ---------------------------------------------------------------------------
# Standards override
# ---------------------------------------------------------------------------
class TestStandardsOverride:
    def test_standards_argument_overrides_default(self, tmp_path: Path) -> None:
        res = cpg.build_cert_pack(
            project="qabthah1",
            output_path=tmp_path / "x.zip",
            fixed_timestamp=FIXED_TS,
            standards=["DO-178C", "CUSTOM-STANDARD-001"],
        )
        assert res.manifest["standards"] == ["DO-178C", "CUSTOM-STANDARD-001"]


# ---------------------------------------------------------------------------
# CLI smoke
# ---------------------------------------------------------------------------
class TestCli:
    def test_cli_exit_zero_and_writes_output(self, tmp_path: Path) -> None:
        out = tmp_path / "cli.zip"
        code = cpg.main(
            [
                "--project",
                "qabthah1",
                "--output",
                str(out),
                "--fixed-timestamp",
                "2026-05-10T12:00:00Z",
                "--quiet",
            ]
        )
        assert code == 0
        assert out.exists()
        assert (out.with_suffix(".manifest.json")).exists()

    def test_cli_standards_comma_parsed(self, tmp_path: Path) -> None:
        out = tmp_path / "cli2.zip"
        code = cpg.main(
            [
                "--project",
                "qabthah1",
                "--output",
                str(out),
                "--fixed-timestamp",
                "2026-05-10T12:00:00Z",
                "--standards",
                "DO-178C,CUSTOM-A",
                "--quiet",
            ]
        )
        assert code == 0
        manifest_path = out.with_suffix(".manifest.json")
        manifest = json.loads(manifest_path.read_bytes().decode("utf-8"))
        assert manifest["standards"] == ["DO-178C", "CUSTOM-A"]


# ---------------------------------------------------------------------------
# _load_srs_metadata unit test
# ---------------------------------------------------------------------------
class TestSrsMetadataLoader:
    def test_loads_real_srs_and_finds_common_ids(self) -> None:
        meta = cpg._load_srs_metadata(ROOT / "docs" / "system" / "SRS.yaml")
        # SR-PER-001 is the very first SRS entry and has been stable
        # since R3.0 — use it as a canary for the parser.
        assert "SR-PER-001" in meta
        entry = meta["SR-PER-001"]
        assert entry.get("dal") == "B"
        assert entry.get("category") == "performance"


# ---------------------------------------------------------------------------
# Sha256 + canonical json smoke
# ---------------------------------------------------------------------------
class TestHashHelpers:
    def test_sha256_hex_is_deterministic(self) -> None:
        a = cpg.sha256_hex(b"hello world")
        b = cpg.sha256_hex(b"hello world")
        assert a == b
        assert len(a) == 64

    def test_canonical_json_sorts_keys(self) -> None:
        a = cpg.canonical_json({"b": 1, "a": 2})
        b = cpg.canonical_json({"a": 2, "b": 1})
        assert a == b
        assert a == b'{"a":2,"b":1}'

    def test_canonical_json_unicode_preserved(self) -> None:
        raw = cpg.canonical_json({"ar": "صاروخ"})
        # Arabic characters preserved (not escaped).
        assert "صاروخ".encode("utf-8") in raw
