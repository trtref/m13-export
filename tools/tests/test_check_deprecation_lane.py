# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_deprecation_lane.py`` (Rule #24).

The gate validates the SHAPE of ``docs/system/DEPRECATIONS.yaml`` —
every entry must declare a kind, a target/field, the deprecation +
removal sessions, the migration text, the rationale, and the tracker.
Scheduler-usage entries additionally require a documented install-time
warning sink (``warning_emitted_at``).

The 8 tests below pin every branch the gate enforces. The fixture
materialises a fake ``docs/system/DEPRECATIONS.yaml`` inside
``tmp_path`` and invokes ``scan(tmp_path)`` directly — no cwd dance,
matches the ``check_approximation_contract.py`` calling convention.

The 4 tests the J-GS.QNORM.F brief explicitly named are
``test_vacuous_pass_when_yaml_absent``,
``test_pass_on_valid_entries``,
``test_fail_on_missing_required_field``,
``test_fail_on_invalid_kind``. The additional 4 pin the
``scheduler_usage`` contract (the founding instance), the dual-spelling
acceptance (the gate's backward-compat surface), the
``deprecations:`` alias for the top-level key (per the brief's
example), and the duplicate-id catch.

@req J-GS.QNORM.F (Rule #24 deprecation-lane infrastructure)
@req Rule #24 (Extensibility — Open-Closed + deprecation lane)
@req Rule #11 (Session Closure Discipline — gates that already exist
              cannot silently regress)
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    """Import a ``tools/<name>.py`` module by file path — same loader as
    ``test_check_approximation_contract.py``."""
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_deprecation_lane")


# ───────────────────────────────────────────────────────────────────────
# Fixture helpers
# ───────────────────────────────────────────────────────────────────────
def _make_short_entry(**overrides: Any) -> dict[str, Any]:
    """Schema-complete entry using the SHORT-FORM field names (the
    pre-J-GS.QNORM.F legacy spelling — matches the live seeker entry)."""
    base: dict[str, Any] = {
        "id": "test_entry_short",
        "kind": "api_field",
        "field": "TestSchema.legacy_field",
        "deprecated_in": "J-R7.TEST.1",
        "removed_in": "J-R8.0.0",
        "migration": "Use TestSchema.new_field instead.",
        "reason": "Renamed for clarity.",
        "owner": "test maintainer",
    }
    base.update(overrides)
    return base


def _make_long_entry(**overrides: Any) -> dict[str, Any]:
    """Schema-complete entry using the LONG-FORM field names (the
    J-GS.QNORM.F-introduced spelling — matches the new three-loop
    scheduler entry)."""
    base: dict[str, Any] = {
        "id": "test_entry_long",
        "kind": "scheduler_usage",
        "target": "jihad::test::FakeScheduler::params_at on wide envelopes",
        "deprecated_in_release": "J-GS.QNORM.F",
        "removed_in_release": "never — tests use this entry for the long form",
        "migration": "Switch to QNormalisedFakeScheduler for wide envelopes.",
        "warning_emitted_at": "jihad::test::FakeAutopilot::set_schedule, q ratio > 5",
        "rationale": "Wide envelopes trip the lipschitz gate; q-normalisation flattens them.",
        "tracker": "fake-tracker-mock-debt-id + GAIN_SCHEDULING_PLAN.md",
    }
    base.update(overrides)
    return base


def _write_registry(
    tmp_path: Path,
    entries: list[dict[str, Any]],
    *,
    top_level_key: str = "entries",
) -> None:
    """Author ``docs/system/DEPRECATIONS.yaml`` under ``tmp_path``."""
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True, exist_ok=True)
    (reg_dir / "DEPRECATIONS.yaml").write_text(
        yaml.safe_dump(
            {"schema_version": 1, top_level_key: entries},
            sort_keys=False,
        ),
        encoding="utf-8",
    )


# ───────────────────────────────────────────────────────────────────────
# 1. Vacuous pass when YAML is absent (Rule #38)
# ───────────────────────────────────────────────────────────────────────
def test_vacuous_pass_when_yaml_absent(tmp_path: Path) -> None:
    """A clean tree with no DEPRECATIONS.yaml exits 0 — the registry is
    bootstrap-empty until the first breaking change ships (Rule #38
    honest emptiness, not silent failure)."""
    # tmp_path has no docs/system/DEPRECATIONS.yaml — vacuous pass.
    errs, n = gate.scan(tmp_path)
    assert errs == [], f"vacuous pass must yield zero violations; got {errs}"
    assert n == 0


# ───────────────────────────────────────────────────────────────────────
# 2. Valid entries (both short + long form) pass
# ───────────────────────────────────────────────────────────────────────
def test_pass_on_valid_entries(tmp_path: Path) -> None:
    """A registry with one short-form + one long-form entry passes the
    gate — the dual-spelling surface MUST be backward compatible (the
    live seeker entry uses short form; the J-GS.QNORM.F entry uses
    long form)."""
    _write_registry(tmp_path, [
        _make_short_entry(),
        _make_long_entry(),
    ])
    errs, n = gate.scan(tmp_path)
    assert errs == [], f"valid registry must yield zero violations; got {errs}"
    assert n == 2


# ───────────────────────────────────────────────────────────────────────
# 3. Missing required field fires
# ───────────────────────────────────────────────────────────────────────
def test_fail_on_missing_required_field(tmp_path: Path) -> None:
    """Dropping a required single-name field (``migration``) MUST fire
    the schema-completeness contract."""
    incomplete = _make_short_entry()
    incomplete.pop("migration")
    _write_registry(tmp_path, [incomplete])
    errs, n = gate.scan(tmp_path)
    assert n == 1
    missing_errs = [e for e in errs if "migration" in e]
    assert len(missing_errs) >= 1, (
        f"expected a violation mentioning the missing 'migration' field; got: {errs}"
    )
    # The diagnostic MUST include the entry id so the operator can locate it.
    assert any("test_entry_short" in e for e in missing_errs)


# ───────────────────────────────────────────────────────────────────────
# 4. Invalid kind fires
# ───────────────────────────────────────────────────────────────────────
def test_fail_on_invalid_kind(tmp_path: Path) -> None:
    """A kind outside the canonical set MUST fire — adding a new kind
    requires an explicit policy change in the gate + AGENTS.md Rule #24
    schema documentation."""
    _write_registry(tmp_path, [
        _make_short_entry(id="bad_kind_entry", kind="not_a_real_kind"),
    ])
    errs, n = gate.scan(tmp_path)
    assert n == 1
    kind_errs = [e for e in errs if "kind" in e and "not_a_real_kind" in e]
    assert len(kind_errs) == 1, (
        f"expected exactly one kind violation for 'not_a_real_kind'; got: {errs}"
    )
    # The diagnostic MUST mention the valid set so the fix is obvious.
    msg = kind_errs[0]
    assert "scheduler_usage" in msg, (
        f"valid-kinds list must be surfaced in the diagnostic; got: {msg}"
    )


# ───────────────────────────────────────────────────────────────────────
# 5. scheduler_usage WITHOUT warning_emitted_at fires (the J-GS.QNORM.F
#    contract — usage-pattern deprecations need an auditable sink).
# ───────────────────────────────────────────────────────────────────────
def test_scheduler_usage_requires_warning_emitted_at(tmp_path: Path) -> None:
    """The Rule #24 contract for scheduler_usage entries: the install-
    time warning sink MUST be named (file::function + trigger condition).
    Otherwise the lane is unverifiable — a deprecation without a sink
    is silent, which is exactly what Rule #24 prohibits."""
    entry = _make_long_entry()
    entry.pop("warning_emitted_at")
    _write_registry(tmp_path, [entry])
    errs, n = gate.scan(tmp_path)
    assert n == 1
    sink_errs = [e for e in errs if "warning_emitted_at" in e]
    assert len(sink_errs) == 1, (
        f"expected exactly one warning_emitted_at violation; got: {errs}"
    )
    # The diagnostic MUST mention scheduler_usage + Rule #24 so the fix
    # is unambiguous (Rule #24 is the policy, scheduler_usage is the
    # kind that triggers the requirement).
    msg = sink_errs[0]
    assert "scheduler_usage" in msg
    assert "Rule #24" in msg


# ───────────────────────────────────────────────────────────────────────
# 6. Both spellings of the same alias pair are present → fires
# ───────────────────────────────────────────────────────────────────────
def test_fail_on_both_canonical_and_alternate_present(tmp_path: Path) -> None:
    """If an entry sets BOTH `field` and `target` (or both
    `deprecated_in` and `deprecated_in_release`, etc.), the gate MUST
    fire — the operator chose two truths and there's no canonical
    answer for downstream tooling (Rule #14)."""
    bad = _make_short_entry()
    bad["target"] = "additionally set the long-form alias"  # already has 'field'
    _write_registry(tmp_path, [bad])
    errs, n = gate.scan(tmp_path)
    assert n == 1
    dup_errs = [e for e in errs if "target" in e and "field" in e]
    assert len(dup_errs) == 1, (
        f"expected one violation flagging both spellings present; got: {errs}"
    )


# ───────────────────────────────────────────────────────────────────────
# 7. `deprecations:` alias for the top-level key (matches the
#    J-GS.QNORM.F brief's example) is accepted
# ───────────────────────────────────────────────────────────────────────
def test_pass_on_deprecations_top_level_key(tmp_path: Path) -> None:
    """The brief's example schema uses ``deprecations:`` as the
    top-level key, while the live YAML uses ``entries:``. Both must be
    accepted for backward compat (the gate is the cross-spelling
    arbiter, not the authoring convention)."""
    _write_registry(
        tmp_path,
        [_make_long_entry()],
        top_level_key="deprecations",
    )
    errs, n = gate.scan(tmp_path)
    assert errs == [], (
        f"deprecations: alias must be accepted; got: {errs}"
    )
    assert n == 1


# ───────────────────────────────────────────────────────────────────────
# 8. Duplicate ids fire (uniqueness contract — every deprecation has a
#    distinct identifier for downstream tooling to reference)
# ───────────────────────────────────────────────────────────────────────
def test_fail_on_duplicate_id(tmp_path: Path) -> None:
    """Two entries with the same `id` MUST fire — duplicates break the
    tracker reference contract (an external tool that quotes
    'MOCK_DEBT::<id>' loses the ability to disambiguate)."""
    a = _make_short_entry(id="shared_id")
    b = _make_long_entry(id="shared_id")
    _write_registry(tmp_path, [a, b])
    errs, _ = gate.scan(tmp_path)
    dup_errs = [e for e in errs if "duplicate id" in e]
    assert len(dup_errs) >= 1, (
        f"expected at least one duplicate-id violation; got: {errs}"
    )
    assert any("shared_id" in e for e in dup_errs)
