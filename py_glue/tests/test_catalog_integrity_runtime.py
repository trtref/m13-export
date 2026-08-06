"""J-EXPERT-D10.RULE92 — Runtime Catalog Integrity tests (Rule #92).

F-EXPERT-D10 closure. Rule #68 (Source-of-Truth Integrity) gates the
SIGN path; the sandbox-iteration RUN path (`POST /api/runs`) read
`aero_coeffs.csv` / `thrust_curve.csv` directly from
`web/public/data/rocket_models/<preset>/` with NO integrity check, so
a tampered catalog (attacker / mis-edit / supply-chain compromise
between CI and runtime) silently fed wrong physics to every sandbox
run until the operator finally pressed Sign hours/days later.

These tests lock the runtime contract:

  1. `ensure_verified_for_run` is silent on a clean catalog.
  2. `ensure_verified_for_run` raises `CatalogTamperedError` when a
     file changes after the manifest was sealed (the F-EXPERT-D10
     reproduction).
  3. `ensure_verified_for_run` raises `CatalogTamperedError` when the
     rocket folder is missing or unknown to the manifest.
  4. The mtime cache short-circuits the slow path on the hot path
     (Rule #20 determinism + performance).
  5. The cache invalidates when the folder mtime moves (so a
     tampering between two `/api/runs` IS caught).
  6. `JIHAD_CATALOG_RUNTIME_STRICT=1` → missing manifest raises;
     unset → fresh-checkout silent.
  7. `JIHAD_CATALOG_RUNTIME_BYPASS=1` → silently skips (with a
     stderr WARN — Rule #13 fail-loud even on the bypass).
  8. `POST /api/runs` returns HTTP 503 with the `Rule #92` envelope
     when the catalog is tampered (end-to-end integration through
     `presets.build_simulator_with_aero_report`).

Test isolation: every test points `JIHAD_CATALOG_PATH` +
`JIHAD_CATALOG_MANIFEST_PATH` at per-test temp directories so the
production catalog is never touched, and calls
`reset_runtime_verifier_for_tests()` to drop the mtime cache between
tests.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Iterator

import pytest

# Pin the audit signing key BEFORE importing server modules —
# `audit.py` loads the key at module import time.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import catalog_integrity  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


def _seed_synthetic_catalog(catalog_dir: Path, rocket_id: str = "test_rocket") -> Path:
    """Build a minimal synthetic catalog with one rocket folder.

    Mirrors the production catalog shape just enough that
    `compute_rocket_integrity` walks it deterministically. Returns the
    rocket folder path.
    """
    rocket_dir = catalog_dir / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        "meta:\n  id: test_rocket\n  family: tactical\n",
        encoding="utf-8",
    )
    (rocket_dir / "aero_coeffs.csv").write_text(
        "Mach,alpha_deg,Cd,Cn,Cm\n0.1,0,0.228,0,0\n",
        encoding="utf-8",
    )
    return rocket_dir


@pytest.fixture
def tmp_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Build a per-test synthetic catalog + manifest + reset the
    runtime verifier cache. Yields the catalog root path."""
    catalog_dir = tmp_path / "rocket_models"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = tmp_path / "catalog_manifest.json"

    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog_dir))
    monkeypatch.setenv("JIHAD_CATALOG_MANIFEST_PATH", str(manifest_path))
    # Make sure neither strict nor bypass envs leak in from the host
    # shell — each test sets its own where needed.
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
    monkeypatch.delenv("JIHAD_CATALOG_RUNTIME_STRICT", raising=False)
    monkeypatch.delenv("JIHAD_CATALOG_RUNTIME_BYPASS", raising=False)

    _seed_synthetic_catalog(catalog_dir, "test_rocket")
    # Seal the initial manifest using the canonical helper so the
    # schema is byte-identical to what CI produces (Rule #23 single
    # source of truth — no test-only serialiser drift).
    manifest = catalog_integrity.compute_catalog_manifest(root=catalog_dir)
    catalog_integrity.write_manifest(manifest, path=manifest_path)

    catalog_integrity.reset_runtime_verifier_for_tests()
    yield catalog_dir
    catalog_integrity.reset_runtime_verifier_for_tests()


# ──────────────────────────────────────────────────────────────────
# 1. Happy path + cache discipline
# ──────────────────────────────────────────────────────────────────
class TestRule92RuntimeVerifierHappyPath:
    def test_clean_catalog_passes_silently(self, tmp_catalog: Path) -> None:
        # The sealed manifest matches the on-disk files → silent OK.
        catalog_integrity.ensure_verified_for_run("test_rocket")

    def test_second_call_uses_cache(
        self, tmp_catalog: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # After the first verify caches the success, the second call
        # MUST short-circuit without recomputing the rocket hash. We
        # spy on `verify_rocket_integrity` to count invocations.
        catalog_integrity.ensure_verified_for_run("test_rocket")
        call_count = [0]
        real_verify = catalog_integrity.verify_rocket_integrity

        def spy(*args, **kwargs):
            call_count[0] += 1
            return real_verify(*args, **kwargs)

        monkeypatch.setattr(catalog_integrity, "verify_rocket_integrity", spy)
        # Three more calls — all should be cache hits.
        for _ in range(3):
            catalog_integrity.ensure_verified_for_run("test_rocket")
        assert call_count[0] == 0, (
            "expected 0 verify_rocket_integrity calls on cache hits; "
            f"got {call_count[0]}"
        )

    def test_cache_invalidates_when_mtime_moves(self, tmp_catalog: Path) -> None:
        # The mtime cache MUST detect ANY filesystem change under the
        # rocket folder. Touching a file with `os.utime` bumps the
        # mtime → next call triggers a re-verify. We rely on the
        # re-verify raising (we'll change the content as well) to
        # confirm the cache invalidated.
        catalog_integrity.ensure_verified_for_run("test_rocket")
        aero = tmp_catalog / "test_rocket" / "aero_coeffs.csv"
        # Sleep briefly so mtime resolution catches the change (most
        # filesystems have 1 s mtime granularity on macOS, ns on Linux).
        time.sleep(1.1)
        aero.write_text(
            "Mach,alpha_deg,Cd,Cn,Cm\n0.1,0,0.999,0,0\n",  # tampered Cd
            encoding="utf-8",
        )
        with pytest.raises(catalog_integrity.CatalogTamperedError) as excinfo:
            catalog_integrity.ensure_verified_for_run("test_rocket")
        assert "test_rocket" in str(excinfo.value)


# ──────────────────────────────────────────────────────────────────
# 2. Tampering detection (the F-EXPERT-D10 reproduction)
# ──────────────────────────────────────────────────────────────────
class TestRule92TamperingDetection:
    def test_modified_csv_raises_tampered(self, tmp_catalog: Path) -> None:
        # The canonical F-EXPERT-D10 scenario: someone edits the aero
        # CSV after the manifest was sealed. The runtime verifier MUST
        # catch this on the very first call (no cache to obscure it).
        aero = tmp_catalog / "test_rocket" / "aero_coeffs.csv"
        aero.write_text(
            "Mach,alpha_deg,Cd,Cn,Cm\n0.1,0,0.42,0,0\n",  # different Cd
            encoding="utf-8",
        )
        with pytest.raises(catalog_integrity.CatalogTamperedError):
            catalog_integrity.ensure_verified_for_run("test_rocket")

    def test_added_file_raises_tampered(self, tmp_catalog: Path) -> None:
        # A new file appearing under the rocket folder = drift.
        # (Tools that legitimately add files must regen the manifest.)
        (tmp_catalog / "test_rocket" / "extra.csv").write_text(
            "foo,bar\n1,2\n", encoding="utf-8"
        )
        with pytest.raises(catalog_integrity.CatalogTamperedError):
            catalog_integrity.ensure_verified_for_run("test_rocket")

    def test_removed_file_raises_tampered(self, tmp_catalog: Path) -> None:
        # A removed file = drift. (Same as added — manifest must regen.)
        (tmp_catalog / "test_rocket" / "aero_coeffs.csv").unlink()
        with pytest.raises(catalog_integrity.CatalogTamperedError):
            catalog_integrity.ensure_verified_for_run("test_rocket")

    def test_unknown_rocket_id_raises_tampered(self, tmp_catalog: Path) -> None:
        # The manifest only knows about `test_rocket`. Asking the
        # runtime verifier about a rocket id the manifest doesn't list
        # is exactly as suspicious as a tampered file — the rocket
        # appeared on disk WITHOUT going through CI's manifest
        # regeneration.
        (tmp_catalog / "rogue_rocket").mkdir()
        (tmp_catalog / "rogue_rocket" / "aero_coeffs.csv").write_text(
            "foo\n1\n", encoding="utf-8"
        )
        with pytest.raises(catalog_integrity.CatalogTamperedError):
            catalog_integrity.ensure_verified_for_run("rogue_rocket")


# ──────────────────────────────────────────────────────────────────
# 3. Strict / lax / bypass modes
# ──────────────────────────────────────────────────────────────────
class TestRule92EnvModes:
    def test_missing_manifest_silent_in_lax_mode(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Fresh checkout (no `catalog_manifest.json` yet). Default
        # behaviour: silent, so dev shells don't break on first run.
        catalog_dir = tmp_path / "rocket_models"
        catalog_dir.mkdir()
        monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog_dir))
        monkeypatch.setenv(
            "JIHAD_CATALOG_MANIFEST_PATH", str(tmp_path / "nonexistent.json")
        )
        monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
        monkeypatch.delenv("JIHAD_CATALOG_RUNTIME_STRICT", raising=False)
        catalog_integrity.reset_runtime_verifier_for_tests()
        _seed_synthetic_catalog(catalog_dir, "test_rocket")
        # No exception — fresh dev shell.
        catalog_integrity.ensure_verified_for_run("test_rocket")

    def test_missing_manifest_raises_in_runtime_strict_mode(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Production deploy with `JIHAD_CATALOG_RUNTIME_STRICT=1` —
        # missing manifest is a Rule #92 violation.
        catalog_dir = tmp_path / "rocket_models"
        catalog_dir.mkdir()
        monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog_dir))
        monkeypatch.setenv(
            "JIHAD_CATALOG_MANIFEST_PATH", str(tmp_path / "nonexistent.json")
        )
        monkeypatch.setenv("JIHAD_CATALOG_RUNTIME_STRICT", "1")
        catalog_integrity.reset_runtime_verifier_for_tests()
        _seed_synthetic_catalog(catalog_dir, "test_rocket")
        with pytest.raises(catalog_integrity.CatalogManifestMissingError):
            catalog_integrity.ensure_verified_for_run("test_rocket")

    def test_missing_manifest_raises_when_legacy_catalog_strict_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Rule #92 ALSO honours `JIHAD_CATALOG_STRICT` (Rule #68's
        # existing env) so a single production knob enforces both
        # the sign-time AND runtime check.
        catalog_dir = tmp_path / "rocket_models"
        catalog_dir.mkdir()
        monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog_dir))
        monkeypatch.setenv(
            "JIHAD_CATALOG_MANIFEST_PATH", str(tmp_path / "nonexistent.json")
        )
        monkeypatch.setenv("JIHAD_CATALOG_STRICT", "1")
        monkeypatch.delenv("JIHAD_CATALOG_RUNTIME_STRICT", raising=False)
        catalog_integrity.reset_runtime_verifier_for_tests()
        _seed_synthetic_catalog(catalog_dir, "test_rocket")
        with pytest.raises(catalog_integrity.CatalogManifestMissingError):
            catalog_integrity.ensure_verified_for_run("test_rocket")

    def test_bypass_env_skips_check(
        self,
        tmp_catalog: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # Emergency bypass: even on a tampered catalog, the verify
        # is skipped. Rule #13: the bypass is logged loud (stderr
        # WARN) every time it fires so a production runbook can grep
        # for it.
        aero = tmp_catalog / "test_rocket" / "aero_coeffs.csv"
        aero.write_text("tampered\n", encoding="utf-8")
        monkeypatch.setenv("JIHAD_CATALOG_RUNTIME_BYPASS", "1")
        # Must NOT raise.
        catalog_integrity.ensure_verified_for_run("test_rocket")
        captured = capsys.readouterr()
        assert "Rule #92" in captured.err
        assert "BYPASS" in captured.err
        assert "test_rocket" in captured.err


# ──────────────────────────────────────────────────────────────────
# 4. End-to-end: POST /api/runs returns HTTP 503 on tampering
# ──────────────────────────────────────────────────────────────────
class TestRule92EndToEndRunPath:
    """Integration through `presets.build_simulator_with_aero_report`.

    The test seeds a real catalog (copied from `web/public/data/
    rocket_models/Qabthah1`), seals a manifest, tampers with a CSV,
    then issues `POST /api/runs preset=Qabthah1` and asserts the
    server returns HTTP 503 with the Rule #92 envelope.

    Skipped if the production catalog folder isn't accessible (the
    test isn't strictly necessary for the unit-level contract; the
    other tests in this file already cover the helper behaviour).
    """

    def test_tampered_catalog_returns_http_503(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        prod_catalog = REPO_ROOT / "web" / "public" / "data" / "rocket_models"
        if not prod_catalog.is_dir():
            pytest.skip(f"production catalog not available at {prod_catalog}")
        # Copy the production Qabthah1 + the schema folder into the
        # temp catalog so `_registry()` can build the preset.
        src_rocket = prod_catalog / "Qabthah1"
        if not src_rocket.is_dir():
            pytest.skip(f"Qabthah1 not in catalog at {src_rocket}")

        catalog_dir = tmp_path / "rocket_models"
        catalog_dir.mkdir()
        shutil.copytree(src_rocket, catalog_dir / "Qabthah1")
        # Also copy the _schema folder if present (Rule #68 manifest
        # walker treats every folder uniformly).
        schema_dir = prod_catalog / "_schema"
        if schema_dir.is_dir():
            shutil.copytree(schema_dir, catalog_dir / "_schema")
        # And the index.json so the registry loader can find Qabthah1.
        if (prod_catalog / "index.json").is_file():
            shutil.copy2(
                prod_catalog / "index.json",
                catalog_dir / "index.json",
            )

        manifest_path = tmp_path / "catalog_manifest.json"
        monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog_dir))
        monkeypatch.setenv("JIHAD_CATALOG_MANIFEST_PATH", str(manifest_path))
        monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
        monkeypatch.delenv("JIHAD_CATALOG_RUNTIME_STRICT", raising=False)
        monkeypatch.delenv("JIHAD_CATALOG_RUNTIME_BYPASS", raising=False)
        catalog_integrity.reset_runtime_verifier_for_tests()

        # Seal the manifest using the canonical helper (Rule #23
        # single source of truth — no test-only serialiser drift).
        manifest = catalog_integrity.compute_catalog_manifest(root=catalog_dir)
        catalog_integrity.write_manifest(manifest, path=manifest_path)

        # Tamper with the aero CSV — change ONE byte so the SHA-256
        # moves but the file remains structurally valid.
        aero = catalog_dir / "Qabthah1" / "aero_coeffs.csv"
        if not aero.is_file():
            pytest.skip(f"aero_coeffs.csv not in Qabthah1 at {aero}")
        original = aero.read_text(encoding="utf-8")
        # Append a comment line — keeps the CSV parseable, moves the
        # hash. Sleep first so mtime resolution catches the change.
        time.sleep(1.1)
        aero.write_text(
            original + "# J-EXPERT-D10 tampering sentinel\n",
            encoding="utf-8",
        )

        # Bring up the FastAPI app + POST /api/runs.
        from m13_py.server.app import create_app  # noqa: E402

        client = TestClient(create_app())
        # Minimal RunRequest body — we only need the catalog read to
        # fire. The shape mirrors the wizard's mock-preview baseline
        # plus `preset: Qabthah1` so the runtime verify hits the
        # tampered rocket folder.
        response = client.post(
            "/api/runs",
            json={
                "preset": "Qabthah1",
                "dt": 0.05,
                "duration": 1.0,
                "history_min_dt": 0.05,
            },
        )
        # Rule #92: HTTP 503 with the Rule #92 envelope.
        assert response.status_code == 503, (
            f"expected 503; got {response.status_code} — "
            f"{response.text[:500]}"
        )
        body = response.json()
        detail = body.get("detail", {})
        assert detail.get("rule", "").startswith("Rule #92"), detail
        assert detail.get("preset") == "Qabthah1", detail
        assert "tampered" in detail.get("message", "").lower(), detail
        assert "catalog_integrity" in detail.get("remediation", ""), detail


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
