#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate the reviewed semantic-scope layer for the Vue control inventory.

This is deliberately separate from reach and correctness evidence.  A
classification says what a control is *intended* to affect and therefore what
Part 3+ must prove; it never upgrades an effect to ``verified``.

Classification is fail-closed and deterministic:

* every current source must match exactly one ordered source-domain policy;
* intrinsic presentation controls and explicit workflow actions use narrow,
  named override rules;
* every definition records the rule, source policy, intended consumer, and
  evidence tier used for the decision;
* every inventory instance inherits its definition classification unless a
  future, explicit instance override is introduced.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML is required (`pip install pyyaml`).", file=sys.stderr)
    raise SystemExit(2)


REPO_ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = REPO_ROOT / "docs" / "system" / "UI_CONTROL_INVENTORY.generated.yaml"
OUTPUT_PATH = REPO_ROOT / "docs" / "system" / "UI_CONTROL_CLASSIFICATION.generated.yaml"


@dataclass(frozen=True)
class SourcePolicy:
    policy_id: str
    pattern: re.Pattern[str]
    effect_scope: str
    consumer_domain: str


def _policy(policy_id: str, pattern: str, scope: str, consumer: str) -> SourcePolicy:
    return SourcePolicy(policy_id, re.compile(pattern), scope, consumer)


# Ordered from narrowest to broadest.  These policies encode the reviewed
# architecture of the current UI: presentation/analysis surfaces, vehicle and
# mission authoring, simulation-only experiments, and board/GCS workflows.
SOURCE_POLICIES = (
    _policy(
        "presentation-shell",
        r"^web/src/(?:layouts/MainLayout\.vue|components/(?:LanguageToggle|TabBar|ToastContainer|TopNav)\.vue)$",
        "ui_only",
        "operator_presentation",
    ),
    _policy(
        "presentation-components",
        r"^web/src/components/(?:awareness/.+\.vue|graphics/.+\.vue|library/.+\.vue|preview/.+\.vue|"
        r"replay/.+\.vue|validate/.+\.vue|vehicle/.+\.vue|perf/.+\.vue|"
        r"atmosphere/AtmosphereKpiProvenanceChip\.vue|"
        r"compliance/.+\.vue|"
        r"mission/(?:LaunchPlatformPoseVisualizer|MissionGuidanceReferenceViewer|TargetTypeVisualizer)\.vue|"
        r"wizard/(?:BaseWizardNav|CinemaProgressionDock|CompletionMeter|ModifiedBadge|PageDiffPanel|SaveStatusBanner|"
        r"ScenarioModeBanner|StageTabPicker|ThrustCurveChart|ValidateWizardNav|VerifyWizardNav|WizardFooter|"
        r"WizardScopeFooter)\.vue|playground/(?:CameraModeToggle|CrashSummaryPanel|SimHud)\.vue|"
        r"gcs/(?:GcsAnomalyBanner|GcsLocationMap|GcsMapPane|RecordedLaunchPose|ReplayPlayer)\.vue|"
        r"landmarks/(?:LandmarkDetailsPanel|LandmarkProvenanceBadge|PublicLandmarksMap)\.vue|"
        r"calibration/CalibrationCoefficientVisual\.vue|"
        r"burn/(?:FlashMemoryMap|FlightExecutionContainedStep)\.vue|composer/CouplingDrawer\.vue|"
        r"environment/WindProfileChart\.vue|gain-schedule/GainScheduleHeatmap\.vue|"
        r"hwConfigurator/HardwareTopologyCanvas\.vue)$",
        "ui_only",
        "operator_presentation",
    ),
    _policy(
        "gnc-presentation",
        r"^web/src/components/gnc/(?:GncAlertHierarchy|GncChartCardHeader|GncChartContractDisclosure|"
        r"GncClosedLoopPreview|GncEngineeringEventStrip|GncGuidanceAnalysisPanel|GncMomentInspector|"
        r"GncNavigationDiagnostics|GncOperatorStatusBar|GncReviewCard|GncStabilityMarginsCard|GncStepCard|"
        r"GncSubsystemHealthChain|GncSignalExplorer|GncWorkModeNav|SeekerFovEnvelopeVisualizer|"
        r"guidance-analysis/.+)\.vue$",
        "ui_only",
        "operator_presentation",
    ),
    _policy(
        "navigation-evidence-presentation",
        r"^web/src/components/gnc/GncNavigationValidityEvidence\.vue$",
        "ui_only",
        "operator_presentation",
    ),
    _policy(
        "flight-release-evidence",
        r"^web/src/components/burn/PostBurnHilFuturePanel\.vue$",
        "flight",
        "flight_release_evidence",
    ),
    _policy(
        "verification-presentation",
        r"^web/src/components/verify/.+\.vue$",
        "ui_only",
        "verification_presentation",
    ),
    _policy(
        "read-only-views",
        r"^web/src/views/(?:AuditView|CompareRocketsView|ComplianceDashboardView|DesignReviewerStudioView|"
        r"GcsAnalysisView|GcsCompareView|GcsDiagnosticView|GcsPostFlightView|HomeView|NotFoundView|ReplayView|"
        r"RiskAggregatorView|RocketLibraryView|RocketProductPageView|MdbBrowserView)\.vue$|"
        r"^web/src/views/manufacturing/TravelerView\.vue$",
        "ui_only",
        "operator_presentation",
    ),
    _policy(
        "external-workflow-components",
        r"^web/src/components/ApprovalGate\.vue$|^web/src/components/(?:"
        r"wizard/SaveScenarioDialog\.vue|"
        r"wizard/SaveVehicleVariantDialog\.vue|workspace/WorkspaceLeaveDialog\.vue)$",
        "authoring_only",
        "workflow_state",
    ),
    _policy(
        "mission-map-authoring",
        r"^web/src/components/(?:cesium/.+\.vue|landmarks/LandmarkEditorDrawer\.vue)$",
        "simulation_and_flight",
        "mission_definition",
    ),
    _policy(
        "vehicle-environment-authoring",
        r"^web/src/components/(?:atmosphere/AtmosphereProfileRow\.vue|gain-schedule/GainCellEditor\.vue|"
        r"guidance/ImpactAnglePredictor\.vue|strategic/|wizard/(?:CardPicker|EnumPickerCard|PropulsionComposerPane|"
        r"PropulsionSystemSchematic|RecommendedGncCard|RocketSpecForm|SeekerDesignerPane|TemplatePicker)\.vue|"
        r"wizard/controller_panes/|wizard/launchers/)" ,
        "simulation_and_flight",
        "vehicle_or_gnc_configuration",
    ),
    _policy(
        "gnc-runtime-configuration",
        r"^web/src/components/gnc/(?:FrgGainScheduleCard|GncAccelSaturationCard|GncAllocationCard|GncControlCard|"
        r"GncFlightParamsCard|GncGainSchedulePanel|GncGuidanceCard|GncModeCard|GncNavigationCard|GncSeekerCard|"
        r"GncSensorsCard|GuidanceProgramEffectivePanel)\.vue$",
        "simulation_and_flight",
        "gnc_runtime_configuration",
    ),
    _policy(
        "simulation-experiment",
        r"^web/src/components/(?:golden/.+\.vue|playground/ExternalFlightImporter\.vue|"
        r"gnc/(?:GncDesignEnvelopePanel|GncFaultInjectionPanel|GncLiveComparisonPanel|"
        r"GncMonteCarloPanel|GncSensitivityCard|GncSimSettingsGate|McapReferencePicker)\.vue)$",
        "simulation",
        "simulation_request_or_campaign",
    ),
    _policy(
        "flight-operations-components",
        r"^web/src/components/(?:gcs/GcsRecoveryPane\.vue|commands/.+\.vue|preflight/.+\.vue)$",
        "flight",
        "flight_operations",
    ),
    _policy(
        "vehicle-stage",
        r"^web/src/views/stage1/(?!VehicleWizardLayout\.vue).+\.vue$",
        "simulation_and_flight",
        "vehicle_definition",
    ),
    _policy(
        "mission-stage",
        r"^web/src/views/stage2/(?!MissionWizardLayout\.vue).+\.vue$",
        "simulation_and_flight",
        "mission_definition",
    ),
    _policy(
        "gnc-stage",
        r"^web/src/views/stage3/.+\.vue$",
        "simulation_and_flight",
        "gnc_runtime_configuration",
    ),
    _policy(
        "wizard-layout",
        r"^web/src/views/(?:RocketWizardView\.vue|stage1/VehicleWizardLayout\.vue|stage2/MissionWizardLayout\.vue)$",
        "ui_only",
        "operator_presentation",
    ),
    _policy(
        "simulation-stage",
        r"^web/src/views/(?:stage4/|stage5/|design-studio/|GcsCockpitView\.vue|RehearsalControlView\.vue|TunerStudioView\.vue)",
        "simulation",
        "simulation_request_or_campaign",
    ),
    _policy(
        "flight-hardware-stage",
        r"^web/src/views/(?:stage6/|stage7/|stage8/|bench/|calibration/)",
        "flight",
        "board_configuration_or_hil",
    ),
    _policy(
        "flight-package-authoring",
        r"^web/src/views/execution/(?:FlightGncCompiler|FlightExecutionView)\.vue$",
        "flight",
        "flight_package_authority",
    ),
    _policy(
        "flight-authority-presentation",
        r"^web/src/views/execution/FlightAuthorityMap\.vue$",
        "ui_only",
        "operator_presentation",
    ),
    _policy(
        "operational-mission-authoring",
        r"^web/src/views/gcs/OperationalMissionsView\.vue$",
        "flight",
        "flight_operations",
    ),
    _policy(
        "flight-operations-views",
        r"^web/src/views/Gcs(?:Command|Live|Preflight|Range)View\.vue$",
        "flight",
        "flight_operations",
    ),
    _policy(
        "external-catalog-workflows",
        r"^web/src/views/(?:CertPackView|GcsListView|LoginView)\.vue$|^web/src/views/(?:landmarks/|scenarios/)",
        "authoring_only",
        "persisted_catalog_or_workflow",
    ),
)


EFFECT_SCOPES = {
    "ui_only",
    "authoring_only",
    "simulation",
    "flight",
    "simulation_and_flight",
    "external_side_effect",
}

INTRINSIC_UI_KINDS = {
    "disclosure_toggle",
    "event_surface",
    "keyboard_surface",
    "menu_item",
    "pointer_surface",
    "tab",
}

UI_ACTION_PHRASES = (
    "active tab",
    "cancel",
    "change mode",
    "clear workspace error",
    "close",
    "collapse",
    "dismiss",
    "display mode",
    "drawer",
    "expand",
    "focus",
    "go live",
    "go post",
    "go audit",
    "go cert",
    "go compliance",
    "hide",
    "hover",
    "inspect",
    "inspection",
    "open drilldown",
    "open abort",
    "popover trigger",
    "pause",
    "picker open",
    "pick archive",
    "play",
    "preview",
    "recenter",
    "router push",
    "scrub",
    "select axis",
    "select engineering event",
    "select edge",
    "select event",
    "select layer",
    "select node",
    "select phase",
    "show",
    "sound",
    "summary toggle",
    "tab",
    "toggle menu",
    "toggle play",
    "run mode menu",
    "tooltip",
    "view",
    "zoom",
)

EXTERNAL_ACTION_WORDS = {
    "abort",
    "approve",
    "archive",
    "build",
    "burn",
    "capture",
    "connect",
    "copy",
    "create",
    "delete",
    "disconnect",
    "download",
    "export",
    "fetch",
    "flash",
    "fork",
    "generate",
    "import",
    "login",
    "lock",
    "logout",
    "publish",
    "rebind",
    "refresh",
    "reject",
    "retry",
    "save",
    "saved",
    "sign",
    "submit",
    "upload",
}

UI_STATE_WORDS = {"query", "search"}
AUTHORING_METADATA_WORDS = {
    "comment",
    "description",
    "label",
    "name",
    "notes",
    "reason",
    "title",
    "waiver",
}

RUNTIME_ACTION_WORDS = {"run", "simulate"}

CONSUMERS = {
    "ui_only": "Vue render/local interaction state; no simulation or board consumer is intended.",
    "authoring_only": "Persisted draft/workflow metadata; no direct runtime effect is intended.",
    "simulation": "Simulation request, design runner, or campaign consumer; exact reach is Part 3 evidence.",
    "flight": "Board payload, HIL, or live-flight workflow consumer; exact reach is Part 3 evidence.",
    "simulation_and_flight": "Shared authored configuration intended for simulation and board/flight consumers.",
    "external_side_effect": "API, durable store, file, clipboard, or device workflow endpoint.",
}

EVIDENCE_TIERS = {
    "ui_only": "ui_transition_plus_non_interference",
    "authoring_only": "persistence_semantics_plus_non_interference",
    "simulation": "runtime_reach_plus_differential_correctness",
    "flight": "board_payload_plus_hil_or_flight_measurement",
    "simulation_and_flight": "simulation_correctness_plus_board_payload_plus_hil_or_flight_measurement",
    "external_side_effect": "endpoint_consumer_durability_success_and_failure",
}


def _load_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML in {path}: {exc}") from exc


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _action_blob(definition: Mapping[str, Any]) -> str:
    """Return action semantics without component/type names.

    Component names such as ``BurnApprovalCountdown`` and physical fields
    such as ``capture_area_m2`` must not masquerade as workflow verbs.
    """

    values = [
        str((definition.get("selector") or {}).get("name", "")),
        str((definition.get("selector") or {}).get("value", "")),
    ]
    for event in definition.get("events", []):
        if isinstance(event, Mapping):
            values.extend((str(event.get("name", "")), str(event.get("expression", ""))))
    raw = " ".join(values)
    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    return re.sub(r"[^a-zA-Z0-9]+", " ", raw).lower().strip()


def _handler_blob(definition: Mapping[str, Any]) -> str:
    values: list[str] = []
    for event in definition.get("events", []):
        if isinstance(event, Mapping):
            values.append(str(event.get("expression", "")))
    raw = " ".join(values)
    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    return re.sub(r"[^a-zA-Z0-9]+", " ", raw).lower().strip()


def _field_identity_blob(definition: Mapping[str, Any]) -> str:
    selector = definition.get("selector") or {}
    selector_name = str(selector.get("name", ""))
    values: list[str] = []
    if selector_name.startswith("v-model") or selector_name in {
        "data-action",
        "data-control-id",
        "data-field",
        "data-testid",
        "id",
        "name",
    }:
        values.append(str(selector.get("value", "")))
    for model in definition.get("models", []):
        if isinstance(model, Mapping):
            values.append(str(model.get("expression", "")))
    raw = " ".join(values)
    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    return re.sub(r"[^a-zA-Z0-9]+", " ", raw).lower().strip()


def _semantic_key(definition: Mapping[str, Any]) -> str:
    selector = definition.get("selector") or {}
    value = re.sub(r"\s+", " ", str(selector.get("value", "")).strip())
    return value[:180] or str(definition.get("tag", "control"))


def _is_frg_profile_lead_filter_sim_only(definition: Mapping[str, Any]) -> bool:
    """Return true for the editable terminal lead-filter coefficients.

    The FrgGainScheduleCard source file is broadly classified as shared
    simulation+flight configuration, but these three `control_profile` fields
    currently reach the FusedReserveConfig pybind/SIL path only. They are not
    represented by a typed FlightGncPackage field, and no board adapter consumes
    them. Keep the exception as narrow as the dynamic Vue family that
    writes the lead-second-order coefficients so future board payload work can
    promote it deliberately.
    """

    if definition.get("source") != "web/src/components/gnc/FrgGainScheduleCard.vue":
        return False
    blob = _handler_blob(definition)
    return (
        "update profile rate filter" in blob
        and "field" in blob.split()
        and "number" in blob.split()
    )


def source_policy(source: str) -> SourcePolicy | None:
    matches = [policy for policy in SOURCE_POLICIES if policy.pattern.search(source)]
    if len(matches) != 1:
        return None
    return matches[0]


def _contains_phrase(blob: str, phrases: Sequence[str]) -> bool:
    padded = f" {blob} "
    return any(f" {phrase} " in padded for phrase in phrases)


def _contains_word(blob: str, words: set[str]) -> bool:
    tokens = set(blob.split())
    return bool(tokens & words)


def _all_component_events_are_presentation(definition: Mapping[str, Any]) -> bool:
    if str(definition.get("kind", "")) != "component_binding":
        return True
    if definition.get("models"):
        return False
    events = definition.get("events", [])
    if not isinstance(events, list) or not events:
        return True
    allowed_prefixes = (
        "cancel",
        "close",
        "error",
        "focus",
        "hover",
        "open",
        "preview",
        "ready",
        "release",
        "seek",
        "select",
        "status",
        "terrain",
        "toggle",
    )
    return all(
        isinstance(event, Mapping)
        and str(event.get("name", "")).lower().startswith(allowed_prefixes)
        for event in events
    )


def classify_definition(definition: Mapping[str, Any], policy: SourcePolicy) -> dict[str, str]:
    kind = str(definition.get("kind", ""))
    action_blob = _action_blob(definition)
    handler_blob = _handler_blob(definition)
    field_blob = _field_identity_blob(definition)
    actionable = kind in {"button", "component_binding", "form_action", "link"}

    if definition.get("readonly") is True:
        scope, rule = "ui_only", "readonly-presentation-value"
    elif kind == "file_input":
        scope, rule = "external_side_effect", "explicit-file-selection"
    elif kind in INTRINSIC_UI_KINDS:
        scope, rule = "ui_only", "intrinsic-presentation-surface"
    elif (
        kind in {"button", "component_binding", "form_action"}
        and _all_component_events_are_presentation(definition)
        and _contains_phrase(action_blob, UI_ACTION_PHRASES)
    ):
        scope, rule = "ui_only", "explicit-presentation-action"
    elif "demo" in action_blob.split():
        scope, rule = "simulation", "explicit-demo-or-fixture-action"
    elif "advisory" in action_blob.split():
        scope, rule = "authoring_only", "operator-advisory-authoring"
    elif actionable and _contains_word(handler_blob, RUNTIME_ACTION_WORDS) and not _contains_word(
        handler_blob, {"check", "validation", "warnings"}
    ):
        scope = "flight" if policy.effect_scope == "flight" else "simulation"
        rule = "explicit-runtime-action"
    elif actionable and _contains_word(action_blob, EXTERNAL_ACTION_WORDS):
        scope, rule = "external_side_effect", "explicit-external-workflow-action"
    elif kind == "link":
        scope, rule = "ui_only", "navigation-link"
    elif _contains_word(field_blob, UI_STATE_WORDS):
        scope, rule = "ui_only", "presentation-query-state"
    elif kind == "text_field" and _contains_word(field_blob, AUTHORING_METADATA_WORDS):
        scope, rule = "authoring_only", "non-runtime-authoring-metadata"
    elif _is_frg_profile_lead_filter_sim_only(definition):
        scope, rule = "simulation", "frg-profile-lead-filter-sil-only"
    else:
        scope, rule = policy.effect_scope, "source-domain-default"

    if scope not in EFFECT_SCOPES:
        raise AssertionError(f"unknown effect scope: {scope}")
    semantic_key = _semantic_key(definition)
    intent_verb = {
        "ui_only": "Change local presentation or navigation state",
        "authoring_only": "Edit persisted authoring or workflow metadata",
        "simulation": "Command a simulation-only setting or action",
        "flight": "Command a board/HIL/live-flight setting or action",
        "simulation_and_flight": "Edit configuration intended for simulation and flight",
        "external_side_effect": "Trigger an external or durable workflow action",
    }[scope]
    consumer_domain = (
        "external_workflow"
        if scope == "external_side_effect"
        else "operator_presentation"
        if scope == "ui_only"
        else "authoring_metadata"
        if scope == "authoring_only"
        else policy.consumer_domain
    )
    return {
        "effect_scope": scope,
        "semantic_key": semantic_key,
        "intent": f"{intent_verb}: {semantic_key}.",
        "consumer_domain": consumer_domain,
        "expected_consumer": CONSUMERS[scope],
        "evidence_required": EVIDENCE_TIERS[scope],
        "classification_rule": rule,
        "source_policy": policy.policy_id,
        "verification_status": "not_started",
    }


def build_classification(inventory: Any) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    if not isinstance(inventory, Mapping):
        return {}, ["inventory must be a mapping"]
    if inventory.get("registry_type") != "generated_ui_control_inventory":
        errors.append("inventory registry_type is invalid")
    definitions = inventory.get("definitions")
    instances = inventory.get("instances")
    if not isinstance(definitions, list) or not isinstance(instances, list):
        return {}, [*errors, "inventory definitions and instances must be lists"]

    policies_by_source: dict[str, SourcePolicy] = {}
    for source in sorted({str(item.get("source", "")) for item in definitions if isinstance(item, Mapping)}):
        policy = source_policy(source)
        if policy is None:
            errors.append(f"source policy missing or ambiguous: {source}")
        else:
            policies_by_source[source] = policy

    classified: list[dict[str, Any]] = []
    definition_ids: set[str] = set()
    for definition in definitions:
        if not isinstance(definition, Mapping):
            errors.append("definition entry must be a mapping")
            continue
        definition_id = str(definition.get("id", ""))
        source = str(definition.get("source", ""))
        if not definition_id or definition_id in definition_ids:
            errors.append(f"missing or duplicate definition id: {definition_id!r}")
            continue
        definition_ids.add(definition_id)
        policy = policies_by_source.get(source)
        if policy is None:
            continue
        classified.append(
            {
                "definition_id": definition_id,
                "source": source,
                "line": int(definition.get("line", 0)),
                "kind": str(definition.get("kind", "")),
                **classify_definition(definition, policy),
            }
        )

    instance_counts: Counter[str] = Counter()
    classified_definition_ids = {item["definition_id"] for item in classified}
    scope_by_definition = {item["definition_id"]: item["effect_scope"] for item in classified}
    instance_ids: set[str] = set()
    for instance in instances:
        if not isinstance(instance, Mapping):
            errors.append("instance entry must be a mapping")
            continue
        instance_id = str(instance.get("id", ""))
        definition_id = str(instance.get("definition_id", ""))
        if not instance_id or instance_id in instance_ids:
            errors.append(f"missing or duplicate instance id: {instance_id!r}")
            continue
        instance_ids.add(instance_id)
        if definition_id not in classified_definition_ids:
            errors.append(f"instance references unclassified definition: {instance_id}")
            continue
        instance_counts[scope_by_definition[definition_id]] += 1

    definition_counts = Counter(item["effect_scope"] for item in classified)
    rule_counts = Counter(item["classification_rule"] for item in classified)
    policy_assignments = [
        {
            "source": source,
            "source_policy": policy.policy_id,
            "default_effect_scope": policy.effect_scope,
            "consumer_domain": policy.consumer_domain,
        }
        for source, policy in sorted(policies_by_source.items())
    ]
    core = {
        "inventory_sha256": str(inventory.get("inventory_sha256", "")),
        "source_policy_assignments": policy_assignments,
        "definition_classifications": sorted(classified, key=lambda item: item["definition_id"]),
        "instance_overrides": [],
    }
    document = {
        "schema_version": 1,
        "registry_type": "generated_ui_control_classification",
        "generator": "tools/classify_ui_control_effects.py",
        "source_inventory": "docs/system/UI_CONTROL_INVENTORY.generated.yaml",
        **core,
        "classification_sha256": _sha256(_stable_json(core)),
        "semantics": {
            "classification_is_not_verification": True,
            "instance_inheritance": "Every inventory instance inherits its definition classification unless listed in instance_overrides.",
            "future_work": "Part 3 must resolve the exact consumer; later parts must prove differential correctness and HIL/flight behavior.",
        },
        "summary": {
            "sources": len(policies_by_source),
            "definitions": len(classified),
            "instances": len(instance_ids),
            "unclassified_definitions": len(definitions) - len(classified),
            "unclassified_instances": len(instances) - sum(instance_counts.values()),
            "definitions_by_scope": dict(sorted(definition_counts.items())),
            "instances_by_scope": dict(sorted(instance_counts.items())),
            "definitions_by_rule": dict(sorted(rule_counts.items())),
            "errors": len(errors),
        },
    }
    return document, errors


def _render(document: Mapping[str, Any]) -> str:
    return yaml.safe_dump(
        document,
        sort_keys=False,
        allow_unicode=True,
        width=120,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--inventory", type=Path, default=INVENTORY_PATH)
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        inventory = _load_yaml(args.inventory)
        document, errors = build_classification(inventory)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    text = _render(document) if document else ""

    if args.json:
        print(json.dumps({"document": document, "errors": errors}, ensure_ascii=False, indent=2))
        return 1 if errors else 0
    if errors:
        for error in errors[:100]:
            print(f"ERROR: {error}", file=sys.stderr)
        if len(errors) > 100:
            print(f"ERROR: {len(errors) - 100} additional error(s)", file=sys.stderr)
    if args.write:
        if errors:
            return 1
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"Wrote {document['summary']['instances']} classified UI instances to {args.output}")
        return 0
    if args.check:
        if errors:
            return 1
        if not args.output.is_file():
            print(f"ERROR: classification output is missing: {args.output}", file=sys.stderr)
            return 1
        if args.output.read_text(encoding="utf-8") != text:
            print("ERROR: UI classification is stale; run tools/classify_ui_control_effects.py --write", file=sys.stderr)
            return 1
        print(
            "UI classification OK: "
            f"{document['summary']['instances']} instances, "
            f"{document['summary']['unclassified_instances']} unclassified, "
            f"{document['summary']['errors']} errors."
        )
        return 0
    if document:
        print(json.dumps(document["summary"], ensure_ascii=False, indent=2, sort_keys=True))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
