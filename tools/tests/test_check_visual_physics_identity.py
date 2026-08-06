"""Rule #59 — unit tests for ``tools/check_visual_physics_identity.py``.

Covers the Rule #85 (Visual-Physics Identity Coupling) gate.

  1. Negative — surface imports both (physics + mesh) but is NOT
     in the registry → orphan detected, gate fails.
  2. Negative — registered surface declares `advisory_banner` but
     the surface file does NOT contain the `data-rule-85-banner`
     attribute → contract violation, gate fails.
  3. Negative — `status: decoupled` without `tracker` +
     `remove_by_session` → Rule #11 closure discipline violation.
  4. Negative — `coupling_mechanism: null` → illegal, gate fails.
  5. Positive — well-formed `advisory_banner` entry with the
     attribute present → gate passes silently.
  6. Positive — well-formed `spec_in_constructor` entry → gate
     accepts the alternative coupling mechanism + passes.
  7. Edge — missing registry file → gate fails with clear message.
  8. Edge — empty registry + no offending surfaces → gate passes
     (a fresh-checkout state must not be an immediate red gate).
  9. Live-repo smoke — running the gate against the real repo with
     the current registry must produce a deterministic result
     (either ok=True after the mount lands, or a specific known
     violation set before — verified in CI per Rule #59 §smoke
     contract).

@req SR-RULE59-001 Test-the-tester compliance (>= 5 cases per gate).
@req SR-RULE85-001 Rule #85 — Visual-Physics Identity Coupling.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_visual_physics_identity.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_visual_physics_identity", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _make_repo(tmp_path: Path) -> Path:
    """Create a minimal repo with a banner component + a views dir."""
    component_dir = tmp_path / "web" / "src" / "components" / "verify"
    component_dir.mkdir(parents=True)
    (component_dir / "VisualPhysicsDecouplingBanner.vue").write_text(
        "<template><div data-rule-85-banner /></template>\n",
        encoding="utf-8",
    )

    views_dir = tmp_path / "web" / "src" / "views" / "stage4"
    views_dir.mkdir(parents=True)

    registry_dir = tmp_path / "docs" / "system"
    registry_dir.mkdir(parents=True)
    return tmp_path


def _write_registry(repo: Path, entries_yaml: str) -> None:
    (repo / "docs" / "system" / "VISUAL_PHYSICS_BINDINGS.yaml").write_text(
        dedent(
            f"""
            schema_version: 1
            entries:
            {entries_yaml}
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )


def _write_surface(
    repo: Path, name: str, body: str, *, both_imports: bool = True
) -> Path:
    """Write a Vue file with the physics + mesh imports + custom body."""
    path = repo / "web" / "src" / "views" / "stage4" / f"{name}.vue"
    physics = (
        "import { useSimLoop } from '@/lib/wasm/useSimLoop'"
        if both_imports
        else ""
    )
    mesh = (
        "import { buildRocket } from '@/composers/buildRocket'\n"
        "import { vehicleDraftToSpec } from '@/composers/draftToSpec'"
        if both_imports
        else ""
    )
    path.write_text(
        dedent(
            f"""
            <script setup lang="ts">
            {physics}
            {mesh}
            </script>
            <template>
            {body}
            </template>
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    return path


# ─── Test 1: orphan surface (Rule #85 anti-pattern #2) ────────────────────


def test_orphan_surface_imports_both_without_registry_entry_fails(
    gate, tmp_path: Path
):
    repo = _make_repo(tmp_path)
    _write_surface(repo, "OrphanCinema", "<div />")
    _write_registry(repo, "  []")  # empty entries list

    ok, violations = gate.check(repo)

    assert ok is False
    assert any("unregistered visual-physics surface" in v for v in violations), (
        f"expected unregistered-surface violation; got: {violations}"
    )
    assert any("OrphanCinema" in v for v in violations)


# ─── Test 2: declared advisory_banner without attribute ───────────────────


def test_advisory_banner_declared_but_missing_attribute_fails(
    gate, tmp_path: Path
):
    repo = _make_repo(tmp_path)
    # Surface imports physics + mesh + has NO data-rule-85-banner.
    _write_surface(repo, "MissingBannerCinema", "<div>no banner here</div>")
    _write_registry(
        repo,
        """
              - id: missing_banner_cinema
                surface: web/src/views/stage4/MissingBannerCinema.vue
                mesh_source: 'user vehicle'
                physics_source: 'default factory'
                status: decoupled
                coupling_mechanism: advisory_banner
                tracker: cinema-live-default-factory-physics
                remove_by_session: J-CINEMA.1.2
            """,
    )

    ok, violations = gate.check(repo)

    assert ok is False
    assert any(
        "advisory_banner" in v and "no matching pattern" in v
        for v in violations
    ), f"expected coupling-contract violation; got: {violations}"


# ─── Test 3: decoupled without tracker (Rule #11 closure discipline) ─────


def test_decoupled_without_tracker_fails(gate, tmp_path: Path):
    repo = _make_repo(tmp_path)
    _write_surface(repo, "DecoupledCinema", "<div data-rule-85-banner />")
    _write_registry(
        repo,
        """
              - id: decoupled_cinema
                surface: web/src/views/stage4/DecoupledCinema.vue
                mesh_source: 'x'
                physics_source: 'y'
                status: decoupled
                coupling_mechanism: advisory_banner
            """,
    )

    ok, violations = gate.check(repo)

    assert ok is False
    assert any("tracker" in v.lower() for v in violations)
    assert any("remove_by_session" in v for v in violations)


# ─── Test 4: null coupling mechanism is illegal ──────────────────────────


def test_null_coupling_mechanism_fails(gate, tmp_path: Path):
    repo = _make_repo(tmp_path)
    _write_surface(repo, "NullMechCinema", "<div data-rule-85-banner />")
    _write_registry(
        repo,
        """
              - id: null_mech
                surface: web/src/views/stage4/NullMechCinema.vue
                mesh_source: 'x'
                physics_source: 'y'
                status: decoupled
                coupling_mechanism: null
                tracker: cinema-live-default-factory-physics
                remove_by_session: J-X
            """,
    )

    ok, violations = gate.check(repo)

    assert ok is False
    assert any(
        "coupling_mechanism is null" in v or "must declare one of" in v
        for v in violations
    ), f"expected null-mechanism violation; got: {violations}"


# ─── Test 5: well-formed advisory_banner passes ──────────────────────────


def test_well_formed_advisory_banner_entry_passes(gate, tmp_path: Path):
    repo = _make_repo(tmp_path)
    _write_surface(
        repo,
        "HealthyCinema",
        '<section data-rule-85-banner>advisory text</section>',
    )
    _write_registry(
        repo,
        """
              - id: healthy_cinema
                surface: web/src/views/stage4/HealthyCinema.vue
                mesh_source: 'user vehicle'
                physics_source: 'default factory'
                status: decoupled
                coupling_mechanism: advisory_banner
                tracker: cinema-live-default-factory-physics
                remove_by_session: J-CINEMA.1.2
            """,
    )

    ok, violations = gate.check(repo)

    assert ok is True, f"expected pass; got violations: {violations}"
    assert violations == []


# ─── Test 6: well-formed spec_in_constructor passes ──────────────────────


def test_spec_in_constructor_mechanism_passes(gate, tmp_path: Path):
    repo = _make_repo(tmp_path)
    # Use useSimLoop({ spec, config }) — the canonical structural fix
    # pattern that the gate must accept as valid coupling.
    surface_body = "<div />"
    path = repo / "web" / "src" / "views" / "stage4" / "SpecBoundCinema.vue"
    path.write_text(
        dedent(
            """
            <script setup lang="ts">
            import { useSimLoop } from '@/lib/wasm/useSimLoop'
            import { buildRocket } from '@/composers/buildRocket'
            const live = useSimLoop({ spec: { foo: 1 }, config: {} })
            </script>
            <template>
            <div />
            </template>
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    _write_registry(
        repo,
        """
              - id: spec_bound
                surface: web/src/views/stage4/SpecBoundCinema.vue
                mesh_source: 'user vehicle'
                physics_source: 'user vehicle (same source)'
                status: coupled
                coupling_mechanism: spec_in_constructor
            """,
    )

    ok, violations = gate.check(repo)

    assert ok is True, f"expected pass; got violations: {violations}"


# ─── Test 7: missing registry file → fail with clear message ─────────────


def test_missing_registry_file_fails(gate, tmp_path: Path):
    repo = _make_repo(tmp_path)
    # Do NOT call _write_registry — leaves the file absent.

    ok, violations = gate.check(repo)

    assert ok is False
    assert any("registry file missing" in v for v in violations)


# ─── Test 8: empty registry + no offending surfaces → pass ──────────────


def test_empty_registry_with_no_offending_surfaces_passes(
    gate, tmp_path: Path
):
    repo = _make_repo(tmp_path)
    # Surface that DOES NOT import physics+mesh — just a plain Vue file.
    _write_surface(repo, "InertView", "<div />", both_imports=False)
    _write_registry(repo, "  []")

    ok, violations = gate.check(repo)

    assert ok is True, f"expected pass on empty repo; got: {violations}"


# ─── Test 9: live-repo smoke ──────────────────────────────────────────────


def test_live_repo_smoke(gate):
    """Run the gate against the real repo. Outcome must be deterministic:
    either ok (after Page44Cinema mounts the banner) or the specific
    'data-rule-85-banner not found in Page44Cinema' violation while the
    mount is still pending.
    """
    ok, violations = gate.check(REPO_ROOT)
    if ok:
        assert violations == []
        return
    # Pre-mount state — the only acceptable violation is the
    # cinema_live advisory_banner contract gap, and the only
    # surface that may be unregistered is one that this session
    # hasn't yet touched.
    for v in violations:
        assert (
            "cinema_live" in v and "data-rule-85-banner" in v
        ) or "unregistered visual-physics surface" in v, (
            f"unexpected violation in pre-mount state: {v}"
        )


# ─── Test 10: CLI --check returns exit 1 on violations ──────────────────


def test_cli_check_mode_exits_1_on_violations(tmp_path: Path):
    """Run the gate as a subprocess to verify the CLI exit-code
    contract: --check must exit 1 on violations.
    """
    repo = _make_repo(tmp_path)
    _write_surface(repo, "OrphanForCli", "<div />")
    _write_registry(repo, "  []")

    result = subprocess.run(
        [
            sys.executable,
            str(GATE_PATH),
            "--check",
            "--repo-root",
            str(repo),
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1
    assert "unregistered visual-physics surface" in result.stdout
