"""Rule #59 tests for Rule #115's transition-closure gate."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_discriminator_transition_closure as gate  # noqa: E402
import migrate_discriminator_transition_contracts_v1_to_v2 as migration  # noqa: E402
import migrate_discriminator_transition_contracts_v2_to_v3 as migration_v3  # noqa: E402
import migrate_discriminator_transition_contracts_v3_to_v4 as migration_v4  # noqa: E402


def _live_registry() -> dict[str, object]:
    return copy.deepcopy(gate._load(gate.REGISTRY_PATH))


def _write_registry(path: Path, data: dict[str, object]) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_positive_path_fragment_reference() -> None:
    issues = gate._validate_path_ref(
        "launcher",
        "transition_helper_ref",
        "web/src/composers/launcherTypeTransition.ts:switchLauncherArchetype",
    )
    assert issues == []


def test_negative_missing_path_or_fragment() -> None:
    missing = gate._validate_path_ref("x", "ref", "no/such/file.ts:symbol")
    absent = gate._validate_path_ref(
        "x", "ref", "web/src/types/simulationScenario.ts:not_a_real_rule_115_symbol"
    )
    assert any("does not exist" in issue for issue in missing)
    assert any("fragment" in issue and "absent" in issue for issue in absent)


def test_negative_entrypoint_requires_registered_helper_occurrence() -> None:
    issues = gate._validate_entrypoint(
        "launcher",
        "transition_entrypoints",
        {
            "path": "web/src/views/stage2/Page23LaunchSetup.vue",
            "helper_token": "notARealTransitionHelper(",
            "minimum_occurrences": 1,
        },
    )
    assert any("expected >= 1" in issue for issue in issues)


def test_negative_raw_spread_transition_is_detected(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "unsafe.ts").write_text(
        "const next = { ...launchMode.value, launcher_type: value }\n",
        encoding="utf-8",
    )
    (tmp_path / "helper.ts").write_text("export function switchType() {}\n", encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    issues = gate._scan_raw_spread_transitions(
        {"scan_roots": ["src"]},
        [
            {
                "id": "launcher",
                "discriminator_field": "launcher_type",
                "transition_helper_ref": "helper.ts:switchType",
            }
        ],
    )
    assert any("raw discriminator spread transition" in issue for issue in issues)


def test_negative_nested_spread_and_direct_assignment_are_detected(
    tmp_path: Path, monkeypatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "unsafe.ts").write_text(
        "const next = { ...workspace.mission.draft, targetType: value }\n"
        "workspace.mission.draft.targetType = value\n",
        encoding="utf-8",
    )
    (tmp_path / "helper.ts").write_text("export function switchType() {}\n", encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    issues = gate._scan_raw_spread_transitions(
        {"scan_roots": ["src"]},
        [{
            "id": "target",
            "discriminator_field": "targetType",
            "transition_helper_ref": "helper.ts:switchType",
        }],
    )
    assert any("raw discriminator spread transition" in issue for issue in issues)
    assert any("direct discriminator assignment" in issue for issue in issues)


def test_positive_exact_spread_exemption_is_honored(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "legacy.ts").write_text(
        "const next = { ...legacyDraft, launcher_type: value }\n",
        encoding="utf-8",
    )
    (tmp_path / "helper.ts").write_text("export function switchType() {}\n", encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    data = {
        "scan_roots": ["src"],
        "spread_exemptions": [
            {
                "path": "src/legacy.ts",
                "fragment": "...legacyDraft",
                "rationale": "temporary migration",
                "remove_by_session": "J-RULE115-LEGACY",
            }
        ],
    }
    issues = gate._scan_raw_spread_transitions(
        data,
        [
            {
                "id": "launcher",
                "discriminator_field": "launcher_type",
                "transition_helper_ref": "helper.ts:switchType",
            }
        ],
    )
    assert issues == []
    assert gate._validate_exemptions(data) == []


def test_negative_malformed_exemption_is_rejected() -> None:
    issues = gate._validate_exemptions(
        {
            "spread_exemptions": [
                {
                    "path": "legacy.ts",
                    "fragment": "...state",
                    "rationale": "",
                    "remove_by_session": "later",
                }
            ]
        }
    )
    assert any("rationale" in issue for issue in issues)
    assert any("remove_by_session" in issue for issue in issues)


def _hydration_guard() -> dict[str, object]:
    return {
        "id": "mission-draft",
        "contracts": ["launcher"],
        "store_factory": "useSimulationScenarioStore",
        "state_member": "draft",
        "owner_path": "src/useSimulationScenarioStore.ts",
        "owner_hydration_method_token": "function hydrateDraft(",
        "owner_reconciler_token": "reconcileMissionDraftSnapshot(",
        "safe_hydration_call": "hydrateDraft(",
        "protected_state_fields": ["launchMode", "targetType", "target"],
    }


def test_negative_raw_whole_draft_hydration_is_source_discovered(
    tmp_path: Path, monkeypatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "useSimulationScenarioStore.ts").write_text(
        "function hydrateDraft() { reconcileMissionDraftSnapshot() }\n",
        encoding="utf-8",
    )
    (src / "scenario.ts").write_text(
        "const workspaceMission = useSimulationScenarioStore()\n"
        "Object.assign(workspaceMission.draft, scenarioMissionDraft)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    issues = gate._validate_hydration_guards(
        {"scan_roots": ["src"], "hydration_guards": [_hydration_guard()]},
        {"launcher"},
    )
    assert any("whole-state Object.assign" in issue for issue in issues)


def test_negative_direct_protected_field_and_store_ref_writes_are_discovered(
    tmp_path: Path, monkeypatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "useSimulationScenarioStore.ts").write_text(
        "function hydrateDraft() { reconcileMissionDraftSnapshot() }\n",
        encoding="utf-8",
    )
    (src / "unsafe.ts").write_text(
        "const m = useSimulationScenarioStore()\n"
        "m.draft.launchMode = stale\n"
        "const { draft: missionDraft } = storeToRefs(m)\n"
        "missionDraft.value.target = staleTarget\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    issues = gate._validate_hydration_guards(
        {"scan_roots": ["src"], "hydration_guards": [_hydration_guard()]},
        {"launcher"},
    )
    assert any("protected field 'launchMode'" in issue for issue in issues)
    assert any("protected ref field 'target'" in issue for issue in issues)


def test_negative_factory_alias_and_destructured_writes_are_discovered(
    tmp_path: Path, monkeypatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "useSimulationScenarioStore.ts").write_text(
        "function hydrateDraft() { reconcileMissionDraftSnapshot() }\n",
        encoding="utf-8",
    )
    (src / "unsafe.ts").write_text(
        "useSimulationScenarioStore().draft.targetType = 'moving'\n"
        "const mission = useSimulationScenarioStore()\n"
        "const alias = mission\n"
        "Object.assign(alias.draft, staleDraft)\n"
        "const { draft: detachedDraft } = useSimulationScenarioStore()\n"
        "detachedDraft.launchMode = staleLaunch\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    issues = gate._validate_hydration_guards(
        {"scan_roots": ["src"], "hydration_guards": [_hydration_guard()]},
        {"launcher"},
    )
    assert any("direct-factory field 'targetType'" in issue for issue in issues)
    assert any("whole-state Object.assign" in issue for issue in issues)
    assert any("destructured field 'launchMode'" in issue for issue in issues)


def test_positive_central_hydration_method_is_accepted(
    tmp_path: Path, monkeypatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "useSimulationScenarioStore.ts").write_text(
        "function hydrateDraft() { reconcileMissionDraftSnapshot() }\n",
        encoding="utf-8",
    )
    (src / "scenario.ts").write_text(
        "const mission = useSimulationScenarioStore()\n"
        "mission.hydrateDraft(scenarioMissionDraft)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    assert gate._validate_hydration_guards(
        {"scan_roots": ["src"], "hydration_guards": [_hydration_guard()]},
        {"launcher"},
    ) == []


def test_negative_hydration_owner_must_contain_reconciler(
    tmp_path: Path, monkeypatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "useSimulationScenarioStore.ts").write_text(
        "function hydrateDraft() {}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    issues = gate._validate_hydration_guards(
        {"scan_roots": ["src"], "hydration_guards": [_hydration_guard()]},
        {"launcher"},
    )
    assert any("owner_reconciler_token" in issue for issue in issues)


def test_negative_registry_cannot_narrow_canonical_frontend_scan_root(
    tmp_path: Path,
) -> None:
    data = _live_registry()
    data["scan_roots"] = ["web/src/stores"]
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, data)

    result = gate.run_audit(registry)

    assert any(
        "subdirectory-only scans are incomplete" in issue
        for issue in result["issues"]
    )


def test_negative_missing_transition_matrix_case(tmp_path: Path) -> None:
    data = _live_registry()
    del data["entries"][0]["tests"]["b_to_a"]  # type: ignore[index]
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, data)
    result = gate.run_audit(registry)
    assert any("missing transition proof cases" in issue for issue in result["issues"])


def test_negative_missing_backend_transition_guard(tmp_path: Path) -> None:
    data = _live_registry()
    del data["entries"][0]["backend_transition_guard_ref"]  # type: ignore[index]
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, data)
    result = gate.run_audit(registry)
    assert any(
        "backend_transition_guard_ref" in issue for issue in result["issues"]
    )


def test_negative_stale_generated_union(monkeypatch, tmp_path: Path) -> None:
    stale = tmp_path / "launcherConfig.generated.ts"
    stale.write_text("// stale\n", encoding="utf-8")
    monkeypatch.setattr(gate.generate_launcher_config_types, "OUTPUT_PATH", stale)
    issues = gate._validate_codegen()
    assert any("generated launcher TypeScript union is stale" in issue for issue in issues)


def test_cli_check_and_report_modes(tmp_path: Path, capsys) -> None:
    data = _live_registry()
    data["entries"][0]["status"] = "almost_enforced"  # type: ignore[index]
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, data)
    assert gate.main(["--check", "--registry", str(registry)]) == 1
    assert "F115" in capsys.readouterr().out
    assert gate.main(["--report", "--registry", str(registry)]) == 0


def test_live_repo_smoke() -> None:
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"] == {
        "contracts": 2,
        "enforced": 2,
        "transition_debt": 0,
        "issues": 0,
        "audited_candidates": 27,
    }


def test_discovery_inventory_covers_pairs_and_embedded_unions() -> None:
    discovered = gate._discover_python_candidates()
    assert "py_glue/m13_py/server/missions.py::SimulationScenarioDraft::pair" in discovered
    assert (
        "py_glue/m13_py/server/propulsion_preview.py::"
        "LiquidThrottlePolicy::embedded_union"
    ) in discovered


def test_negative_unclassified_discovered_candidate(tmp_path: Path) -> None:
    data = _live_registry()
    data["audit_inventory"] = data["audit_inventory"][1:]  # type: ignore[index]
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, data)
    result = gate.run_audit(registry)
    assert any("unclassified discovered candidate" in issue for issue in result["issues"])


def test_negative_inventory_source_must_match_ast_reference(tmp_path: Path) -> None:
    data = _live_registry()
    data["audit_inventory"][0]["source_ref"] = (  # type: ignore[index]
        "AGENTS.md:### Rule #115"
    )
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, data)
    result = gate.run_audit(registry)
    assert any("AST-derived reference" in issue for issue in result["issues"])


def test_v1_to_v2_migration_exposes_every_candidate_as_debt() -> None:
    v1 = _live_registry()
    v1["schema_version"] = 1
    v1.pop("audit_inventory")
    v1["taxonomy"].pop("audit_disposition")  # type: ignore[union-attr]

    migrated = migration.migrate(v1)

    assert migrated["schema_version"] == 2
    inventory = migrated["audit_inventory"]
    assert len(inventory) == len(gate._discover_python_candidates())
    assert all(item["disposition"] == "audit_debt" for item in inventory)


def test_v2_to_v3_migration_fails_closed_on_hydration_classification() -> None:
    v2 = _live_registry()
    v2["schema_version"] = 2
    v2.pop("hydration_guards")
    for entry in v2["entries"]:  # type: ignore[index]
        entry.pop("store_update_guard_ref")

    migrated = migration_v3.migrate(v2)

    assert migrated["schema_version"] == 3
    assert migrated["hydration_guards"] == []
    assert migrated["migration_debt"]["tracker"] == (  # type: ignore[index]
        "RULE115-V3-HYDRATION-CLASSIFICATION"
    )


def test_v3_to_v4_migration_fails_closed_on_patch_transition_semantics() -> None:
    v3 = _live_registry()
    v3["schema_version"] = 3
    for entry in v3["entries"]:  # type: ignore[index]
        entry.pop("backend_transition_guard_ref")
        entry["tests"].pop("patch_transition")

    migrated = migration_v4.migrate(v3)

    assert migrated["schema_version"] == 4
    assert all(
        "backend_transition_guard_ref" not in entry
        for entry in migrated["entries"]
    )
    assert migrated["migration_debt"]["tracker"] == (  # type: ignore[index]
        "RULE115-V4-PATCH-TRANSITION-CLASSIFICATION"
    )
