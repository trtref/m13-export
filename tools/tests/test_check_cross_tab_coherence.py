"""Unit tests for :file:`tools/check_cross_tab_coherence.py` (Rule #59).

The gate enforces Rule #77 (Cross-Tab Coherence Discipline). These
tests prove the gate actually catches what it claims to catch by
synthesising a stand-alone registry + helper directory tree per case
(no shared fixtures, no test ordering coupling).

Coverage matrix:

  * Live-repo smoke — the real registry + real helper PASS.
  * Schema completeness — missing required top-level key fails.
  * Anti-drift (publisher.file) — declared file missing fails.
  * Anti-drift (publish_call grep) — publisher.file exists but does
    not reference the named helper ⇒ fails.
  * Anti-drift (subscriber filter) — subscriber.file exists but does
    not reference `subscribeWizardChanges` ⇒ fails.
  * Anti-drift (subscriber store filter) — subscriber.file does not
    filter by `msg.store === '<store>'` ⇒ fails (without this, a
    subscriber would react to events from EVERY store).
  * Canonical taxonomy — `kind` outside the 4-value enum fails.
  * Canonical taxonomy — `store` outside the 4-value enum fails.
  * Canonical wrapper mapping — publishMissionChange used in a
    `store: 'vehicle'` entry fails (would silently emit the wrong
    store kind, the subscriber filter would skip it).
  * `status: wired` requires `wireup_test`.
  * `status: deferred` requires both `tracker` AND `remove_by_session`.
  * Duplicate `id` fails.
  * Helper file existence — even with a valid registry, a missing
    `web/src/lib/cross-tab.ts` fails (Rule #77 cannot function
    without the shared publisher/subscriber pair).

@req Rule #59 (Test-the-Tester) + Rule #77 (Cross-Tab Coherence).
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_cross_tab_coherence.py"


def _run_gate(
    cwd: Path, *args: str
) -> subprocess.CompletedProcess:
    """Invoke the gate inside `cwd` so the relative registry / helper
    paths resolve to the synthetic fixture tree."""
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
        cwd=cwd,
    )


def _write(p: Path, body: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip("\n"), encoding="utf-8")


def _scaffold_fixture(root: Path) -> None:
    """Create a minimal `web/src/lib/cross-tab.ts` so the gate's
    helper-existence guard passes. Synthetic stores + layouts are
    added per-test on top of this."""
    _write(
        root / "web" / "src" / "lib" / "cross-tab.ts",
        """
        // synthetic fixture for tools/tests/test_check_cross_tab_coherence.py
        export type WizardChangeKind = 'clone-source-changed' | 'signed' | 'unsigned' | 'draft-replaced'
        export function publishVehicleChange() {}
        export function publishMissionChange() {}
        export function publishGncChange() {}
        export function publishBurnChange() {}
        export function subscribeWizardChanges(_fn: unknown) { return () => {} }
        """,
    )


def _valid_publisher_module(root: Path, rel: str, helper: str) -> None:
    """A synthetic store file that satisfies the publisher grep — it
    imports + calls the named helper."""
    _write(
        root / rel,
        f"""
        import {{ {helper} }} from '@/lib/cross-tab'
        export function fakeUpdate() {{
          {helper}('clone-source-changed', {{ fromValue: 'A', toValue: 'B' }})
        }}
        """,
    )


def _valid_subscriber_module(root: Path, rel: str, store: str) -> None:
    """A synthetic layout file that satisfies the subscriber grep —
    it imports `subscribeWizardChanges` AND filters by the store
    literal."""
    _write(
        root / rel,
        f"""
        import {{ subscribeWizardChanges }} from '@/lib/cross-tab'
        subscribeWizardChanges((msg) => {{
          if (msg.store !== '{store}') return
          // ... reaction here
        }})
        """,
    )


def _valid_double_quoted_subscriber_module(
    root: Path, rel: str, store: str
) -> None:
    _write(
        root / rel,
        f'''
        import {{ subscribeWizardChanges }} from "@/lib/cross-tab"
        subscribeWizardChanges((msg) => {{
          if (msg.store !== "{store}") return
        }})
        ''',
    )


# ---------------------------------------------------------------------------
# Live-repo smoke
# ---------------------------------------------------------------------------
def test_live_repo_passes():
    """The real registry + real helper + real stores must pass.

    The most catastrophic regression this catches: someone reverting
    the cross-tab publisher hooks in `useVehicleStore` would fail this
    test because the `publishVehicleChange` grep would no longer hit.
    """
    r = _run_gate(ROOT)
    assert r.returncode == 0, (
        f"Live repo failed Rule #77 gate.\n"
        f"stdout:\n{r.stdout}\n\nstderr:\n{r.stderr}"
    )
    assert "Cross-Tab Coherence" in r.stdout


# ---------------------------------------------------------------------------
# Schema completeness
# ---------------------------------------------------------------------------
def test_missing_required_top_level_key_fails(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: incomplete-entry
            # missing dependency, publisher, subscriber, kind, status
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    # The gate reports each missing key separately so the author sees
    # the full list, not just the first.
    assert "missing required key: dependency" in r.stdout
    assert "missing required key: publisher" in r.stdout
    assert "missing required key: status" in r.stdout


def test_missing_registry_file_fails(tmp_path: Path):
    # Helper exists but registry does not.
    _scaffold_fixture(tmp_path)
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "registry not found" in r.stdout


def test_missing_helper_file_fails(tmp_path: Path):
    # Registry exists but helper does not — Rule #77 cannot function.
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies: []
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "cross-tab helper missing" in r.stdout


# ---------------------------------------------------------------------------
# Anti-drift — publisher.file existence + grep + canonical wrapper
# ---------------------------------------------------------------------------
def test_publisher_file_missing_fails(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: missing-publisher-file
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/ghost.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "publisher.file: file not found" in r.stdout


def test_publisher_file_does_not_reference_helper_fails(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    # Publisher file exists but doesn't call publishVehicleChange.
    _write(
        tmp_path / "web" / "src" / "stores" / "store.ts",
        "// no publish call here\nexport const x = 1\n",
    )
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: missing-call
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "publishVehicleChange" in r.stdout
    assert "declared publish_call missing" in r.stdout


def test_publish_call_wrong_wrapper_for_store_fails(tmp_path: Path):
    """publishMissionChange in a store: 'vehicle' entry would silently
    emit the wrong store kind, the subscriber filter would skip it."""
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path,
        "web/src/stores/store.ts",
        "publishMissionChange",  # this matches the file's content
    )
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: wrong-wrapper
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishMissionChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "does not match canonical wrapper" in r.stdout
    assert "publishVehicleChange" in r.stdout


# ---------------------------------------------------------------------------
# Anti-drift — subscriber.file existence + filter
# ---------------------------------------------------------------------------
def test_subscriber_without_store_filter_fails(tmp_path: Path):
    """A subscriber that imports subscribeWizardChanges but does NOT
    filter by the publisher's store would react to EVERY event ⇒
    spurious toasts on unrelated changes."""
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    # Subscriber imports the helper but skips the store filter.
    _write(
        tmp_path / "web" / "src" / "views" / "sub.vue",
        """
        import { subscribeWizardChanges } from '@/lib/cross-tab'
        subscribeWizardChanges(() => { /* reacts to everything */ })
        """,
    )
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: no-filter
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "missing a real msg.store filter" in r.stdout


def test_double_quoted_store_filter_passes(tmp_path: Path):
    """Prettier uses double quotes in Vue files; quote style is not wire semantics."""
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    _valid_double_quoted_subscriber_module(
        tmp_path, "web/src/views/sub.vue", "vehicle"
    )
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: double-quoted-filter
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [signed]
              reaction: refetch exact identity
            kind: signed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    assert _run_gate(tmp_path).returncode == 0


# ---------------------------------------------------------------------------
# Canonical taxonomy
# ---------------------------------------------------------------------------
def test_invalid_kind_fails(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: bad-kind
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-FOOBAR
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "kind must be one of" in r.stdout


def test_invalid_store_fails(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: bad-store
            dependency: x reads y
            publisher:
              store: not-a-real-store
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "publisher.store must be one of" in r.stdout


# ---------------------------------------------------------------------------
# Status-dependent obligations
# ---------------------------------------------------------------------------
def test_wired_status_requires_wireup_test(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: wired-no-test
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            # missing wireup_test
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "status=wired requires `wireup_test`" in r.stdout


def test_deferred_status_requires_tracker_and_remove_session(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: deferred-naked
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: deferred
            # missing tracker AND remove_by_session
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "status=deferred requires `tracker`" in r.stdout
    assert "status=deferred requires `remove_by_session`" in r.stdout


# ---------------------------------------------------------------------------
# Duplicate-id detection
# ---------------------------------------------------------------------------
def test_duplicate_id_fails(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: same-id
            dependency: first
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
          - id: same-id
            dependency: second
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [signed]
              reaction: do nothing
            kind: signed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 1
    assert "duplicate id" in r.stdout


# ---------------------------------------------------------------------------
# Positive / happy path on synthetic fixture (no live-repo bias)
# ---------------------------------------------------------------------------
def test_minimal_valid_registry_passes(tmp_path: Path):
    _scaffold_fixture(tmp_path)
    _valid_publisher_module(
        tmp_path, "web/src/stores/store.ts", "publishVehicleChange"
    )
    _valid_subscriber_module(tmp_path, "web/src/views/sub.vue", "vehicle")
    _write(
        tmp_path / "docs" / "system" / "CROSS_TAB_STATE.yaml",
        """
        schema_version: 1
        dependencies:
          - id: minimal-valid
            dependency: x reads y
            publisher:
              store: vehicle
              file: web/src/stores/store.ts
              publish_call: publishVehicleChange
            subscriber:
              file: web/src/views/sub.vue
              listens_for_kinds: [clone-source-changed]
              reaction: do nothing
            kind: clone-source-changed
            status: wired
            wireup_test: web/src/stores/__tests__/x.spec.ts
        """,
    )
    r = _run_gate(tmp_path)
    assert r.returncode == 0, (
        f"Synthetic minimal valid registry failed.\n"
        f"stdout:\n{r.stdout}\n\nstderr:\n{r.stderr}"
    )
    assert "1 dependency" in r.stdout
