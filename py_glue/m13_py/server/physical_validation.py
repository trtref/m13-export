"""Rule #95 physical-validation registry and authority gate.

This module is the single runtime/tooling implementation of the seven-level
validation ladder.  The API surfaces call :func:`enforce_artifacts`; the CI
gate and promotion helper consume the same parser and ordering, so a level
cannot mean one thing in CI and another thing at sign time.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import logging
from pathlib import Path
import re
from typing import Any, Iterable, Literal, Mapping, Sequence

import yaml


logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY_PATH = REPO_ROOT / "docs/system/PHYSICAL_VALIDATION_LEVELS.yaml"

LEVELS: tuple[str, ...] = (
    "catalog_only",
    "cfd_validated",
    "wind_tunnel_validated",
    "pcb_fabricated",
    "hil_bench_tested",
    "sub_scale_flown",
    "full_scale_flown",
)
LEVEL_RANK = {level: rank for rank, level in enumerate(LEVELS, start=1)}
SOURCE_EVIDENCE_BASES: tuple[str, ...] = (
    "manufacturer_documented",
    "operator_attested_real_article",
    "measurement_backed",
    "mixed_real_sources",
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ACTION = Literal["sign", "release", "field_deployment"]
FAILURE_MODE = Literal["block", "advisory"]

# The simulator models are active inputs to every burn/certification chain.
# Keep this list beside the registry parser so API surfaces cannot silently
# diverge on which non-vehicle artifacts Rule #95 assesses.
ACTIVE_MODEL_ARTIFACT_IDS: tuple[str, ...] = (
    "sensor-imu-model",
    "sensor-gps-model",
    "sensor-mag-model",
    "sensor-baro-model",
    "sensor-pitot-model",
    "actuator-2nd-order",
)


class PhysicalValidationRegistryError(RuntimeError):
    """The Rule #95 source of truth is missing or malformed."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that refuses silently overwritten authority keys."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


@dataclass(frozen=True)
class ValidationEvidence:
    report_path: str
    performed_at: str
    performed_by: str
    environment: Any


@dataclass(frozen=True)
class SourceEvidenceFile:
    path: str
    sha256: str
    claim_scope: str


@dataclass(frozen=True)
class SourceEvidence:
    report_path: str
    recorded_at: str
    recorded_by: str
    basis: str
    source_files: tuple[SourceEvidenceFile, ...]


@dataclass(frozen=True)
class ValidationEntry:
    artifact_id: str
    kind: str
    artifact_path: str
    level: str
    dal: str
    evidence: ValidationEvidence | None
    source_evidence: SourceEvidence | None
    history: tuple[Mapping[str, Any], ...]
    aero_source: str | None = None


@dataclass(frozen=True)
class ValidationAssessment:
    artifact_id: str
    kind: str
    current_level: str
    required_level: str
    dal: str
    action: str
    meets_minimum: bool
    evidence_report_path: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "kind": self.kind,
            "current_level": self.current_level,
            "required_level": self.required_level,
            "dal": self.dal,
            "action": self.action,
            "meets_minimum": self.meets_minimum,
            "evidence_report_path": self.evidence_report_path,
        }


@dataclass(frozen=True)
class PhysicalValidationRegistry:
    path: Path
    root: Path
    entries: Mapping[str, ValidationEntry]
    minimum_levels: Mapping[str, str]
    max_catalog_only_pct: float
    required_release_tag_level: str
    blocking_from: date


class PhysicalValidationRefused(RuntimeError):
    """Raised when an authority action exceeds the available evidence."""

    def __init__(self, assessment: ValidationAssessment, *, context: str) -> None:
        self.assessment = assessment
        self.context = context
        super().__init__(
            f"{assessment.artifact_id}: {assessment.current_level} is below "
            f"{assessment.required_level} for {context}"
        )

    @property
    def detail(self) -> dict[str, Any]:
        a = self.assessment
        return {
            "rule": "Rule #95",
            "message": f"{self.context} blocked: physical validation is insufficient",
            "artifact_id": a.artifact_id,
            "current_level": a.current_level,
            "required_level": a.required_level,
            "dal": a.dal,
            "action": a.action,
            "remediation": (
                f"Promote '{a.artifact_id}' with tools/promote_validation_level.py "
                f"to at least {a.required_level} using a real evidence report, "
                "then retry. Do not relabel simulation output as physical evidence."
            ),
        }


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise PhysicalValidationRegistryError(f"{label} must be a mapping")
    return value


def _non_empty_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PhysicalValidationRegistryError(f"{label} must be a non-empty string")
    return value.strip()


def _parse_evidence(raw: Any, *, label: str) -> ValidationEvidence | None:
    if raw is None:
        return None
    data = _mapping(raw, label)
    return ValidationEvidence(
        report_path=_non_empty_string(data.get("report_path"), f"{label}.report_path"),
        performed_at=_non_empty_string(data.get("performed_at"), f"{label}.performed_at"),
        performed_by=_non_empty_string(data.get("performed_by"), f"{label}.performed_by"),
        environment=data.get("environment"),
    )


def _parse_source_evidence(
    raw: Any,
    *,
    label: str,
    allowed_bases: set[str],
) -> SourceEvidence | None:
    if raw is None:
        return None
    data = _mapping(raw, label)
    expected_keys = {
        "report_path",
        "recorded_at",
        "recorded_by",
        "basis",
        "source_files",
    }
    if set(data) != expected_keys:
        raise PhysicalValidationRegistryError(
            f"{label} must contain exactly {sorted(expected_keys)}"
        )
    basis = _non_empty_string(data.get("basis"), f"{label}.basis")
    if basis not in allowed_bases:
        raise PhysicalValidationRegistryError(
            f"{label}.basis {basis!r} is outside taxonomy"
        )
    raw_files = data.get("source_files")
    if not isinstance(raw_files, list) or not raw_files:
        raise PhysicalValidationRegistryError(
            f"{label}.source_files must be a non-empty list"
        )
    source_files: list[SourceEvidenceFile] = []
    seen_paths: set[str] = set()
    for index, raw_file in enumerate(raw_files):
        file_label = f"{label}.source_files[{index}]"
        file_data = _mapping(raw_file, file_label)
        if set(file_data) != {"path", "sha256", "claim_scope"}:
            raise PhysicalValidationRegistryError(
                f"{file_label} must contain exactly path, sha256, claim_scope"
            )
        path = _non_empty_string(file_data.get("path"), f"{file_label}.path")
        if path in seen_paths:
            raise PhysicalValidationRegistryError(
                f"{label}.source_files contains duplicate path {path!r}"
            )
        seen_paths.add(path)
        sha256 = _non_empty_string(
            file_data.get("sha256"), f"{file_label}.sha256"
        )
        if _SHA256_RE.fullmatch(sha256) is None:
            raise PhysicalValidationRegistryError(
                f"{file_label}.sha256 must be 64 lowercase hex characters"
            )
        source_files.append(
            SourceEvidenceFile(
                path=path,
                sha256=sha256,
                claim_scope=_non_empty_string(
                    file_data.get("claim_scope"), f"{file_label}.claim_scope"
                ),
            )
        )
    return SourceEvidence(
        report_path=_non_empty_string(
            data.get("report_path"), f"{label}.report_path"
        ),
        recorded_at=_non_empty_string(
            data.get("recorded_at"), f"{label}.recorded_at"
        ),
        recorded_by=_non_empty_string(
            data.get("recorded_by"), f"{label}.recorded_by"
        ),
        basis=basis,
        source_files=tuple(source_files),
    )


def load_registry(
    path: Path | None = None,
    *,
    repo_root: Path | None = None,
) -> PhysicalValidationRegistry:
    """Load the canonical registry and reject malformed authority data."""

    registry_path = (path or REGISTRY_PATH).resolve()
    root = (repo_root or REPO_ROOT).resolve()
    try:
        raw = yaml.load(
            registry_path.read_text(encoding="utf-8"),
            Loader=_UniqueKeyLoader,
        )
    except OSError as exc:
        raise PhysicalValidationRegistryError(
            f"cannot read physical-validation registry {registry_path}: {exc}"
        ) from exc
    except yaml.YAMLError as exc:
        raise PhysicalValidationRegistryError(
            f"physical-validation registry YAML is invalid: {exc}"
        ) from exc

    doc = _mapping(raw, "registry root")
    if doc.get("schema_version") != 2:
        raise PhysicalValidationRegistryError("schema_version must be 2")

    taxonomy = _mapping(doc.get("taxonomy"), "taxonomy")
    declared_levels = tuple(taxonomy.get("physical_validation_level", ()))
    if declared_levels != LEVELS:
        raise PhysicalValidationRegistryError(
            "taxonomy.physical_validation_level must equal the canonical seven-level ladder"
        )
    kinds = set(taxonomy.get("kind", ()))
    dals = set(taxonomy.get("dal", ()))
    source_evidence_bases = tuple(taxonomy.get("source_evidence_basis", ()))
    if not kinds or dals != {"A", "B", "C", "D"}:
        raise PhysicalValidationRegistryError("taxonomy.kind/dal is incomplete")
    if source_evidence_bases != SOURCE_EVIDENCE_BASES:
        raise PhysicalValidationRegistryError(
            "taxonomy.source_evidence_basis must equal the canonical source-evidence taxonomy"
        )

    minimums_raw = _mapping(doc.get("dal_minimum_levels"), "dal_minimum_levels")
    expected_minimum_keys = {
        "dal_d_sign",
        "dal_c_sign",
        "dal_b_sign",
        "dal_a_sign",
        "dal_a_release",
        "field_deployment",
    }
    if set(minimums_raw) != expected_minimum_keys:
        raise PhysicalValidationRegistryError(
            "dal_minimum_levels must declare exactly the six Rule #95 thresholds"
        )
    minimums = {str(key): str(value) for key, value in minimums_raw.items()}
    for key, level in minimums.items():
        if level not in LEVEL_RANK:
            raise PhysicalValidationRegistryError(f"{key} has unknown level {level!r}")

    release_gate = _mapping(doc.get("release_gate"), "release_gate")
    try:
        max_catalog_only_pct = float(release_gate["max_catalog_only_pct"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PhysicalValidationRegistryError(
            "release_gate.max_catalog_only_pct must be numeric"
        ) from exc
    if not 0.0 <= max_catalog_only_pct <= 100.0:
        raise PhysicalValidationRegistryError(
            "release_gate.max_catalog_only_pct must be within [0, 100]"
        )
    required_release_tag_level = _non_empty_string(
        release_gate.get("required_for_release_tag"),
        "release_gate.required_for_release_tag",
    )
    if required_release_tag_level not in LEVEL_RANK:
        raise PhysicalValidationRegistryError(
            "release_gate.required_for_release_tag has an unknown level"
        )

    enforcement = _mapping(doc.get("enforcement"), "enforcement")
    try:
        blocking_from = date.fromisoformat(
            _non_empty_string(enforcement.get("blocking_from"), "enforcement.blocking_from")
        )
    except ValueError as exc:
        raise PhysicalValidationRegistryError(
            "enforcement.blocking_from must be an ISO date"
        ) from exc

    raw_entries = doc.get("entries")
    if not isinstance(raw_entries, list):
        raise PhysicalValidationRegistryError("entries must be a list")
    entries: dict[str, ValidationEntry] = {}
    paths: set[str] = set()
    for index, item in enumerate(raw_entries):
        data = _mapping(item, f"entries[{index}]")
        artifact_id = _non_empty_string(data.get("id"), f"entries[{index}].id")
        if artifact_id in entries:
            raise PhysicalValidationRegistryError(f"duplicate artifact id {artifact_id!r}")
        kind = _non_empty_string(data.get("kind"), f"entries[{index}].kind")
        if kind not in kinds:
            raise PhysicalValidationRegistryError(
                f"entries[{index}].kind {kind!r} is outside taxonomy"
            )
        artifact_path = _non_empty_string(
            data.get("artifact_path"), f"entries[{index}].artifact_path"
        )
        if artifact_path in paths:
            raise PhysicalValidationRegistryError(
                f"duplicate artifact_path {artifact_path!r}"
            )
        paths.add(artifact_path)
        level = _non_empty_string(
            data.get("physical_validation_level"),
            f"entries[{index}].physical_validation_level",
        )
        if kind != "atmosphere_profile" and level not in LEVEL_RANK:
            raise PhysicalValidationRegistryError(
                f"entries[{index}] has unknown physical_validation_level {level!r}"
            )
        dal = _non_empty_string(data.get("dal"), f"entries[{index}].dal")
        if dal not in dals:
            raise PhysicalValidationRegistryError(
                f"entries[{index}].dal {dal!r} is outside taxonomy"
            )
        history_raw = data.get("validation_history", [])
        if not isinstance(history_raw, list):
            raise PhysicalValidationRegistryError(
                f"entries[{index}].validation_history must be a list"
            )
        entries[artifact_id] = ValidationEntry(
            artifact_id=artifact_id,
            kind=kind,
            artifact_path=artifact_path,
            level=level,
            dal=dal,
            evidence=(
                None
                if kind == "atmosphere_profile"
                else _parse_evidence(
                    data.get("validation_evidence"),
                    label=f"entries[{index}].validation_evidence",
                )
            ),
            source_evidence=_parse_source_evidence(
                data.get("source_evidence"),
                label=f"entries[{index}].source_evidence",
                allowed_bases=set(source_evidence_bases),
            ),
            history=tuple(_mapping(row, f"entries[{index}].validation_history") for row in history_raw),
            aero_source=(str(data["aero_source"]) if data.get("aero_source") else None),
        )

    return PhysicalValidationRegistry(
        path=registry_path,
        root=root,
        entries=entries,
        minimum_levels=minimums,
        max_catalog_only_pct=max_catalog_only_pct,
        required_release_tag_level=required_release_tag_level,
        blocking_from=blocking_from,
    )


def required_level(entry: ValidationEntry, action: ACTION, registry: PhysicalValidationRegistry) -> str:
    if action == "field_deployment":
        return registry.minimum_levels["field_deployment"]
    if action == "release" and entry.dal == "A":
        return registry.minimum_levels["dal_a_release"]
    return registry.minimum_levels[f"dal_{entry.dal.lower()}_sign"]


def assess_artifacts(
    artifact_ids: Iterable[str],
    *,
    action: ACTION,
    registry: PhysicalValidationRegistry | None = None,
) -> list[ValidationAssessment]:
    loaded = registry or load_registry()
    assessments: list[ValidationAssessment] = []
    for artifact_id in dict.fromkeys(str(item) for item in artifact_ids if item):
        entry = loaded.entries.get(artifact_id)
        if entry is None:
            assessments.append(
                ValidationAssessment(
                    artifact_id=artifact_id,
                    kind="unregistered",
                    current_level="unregistered",
                    required_level="catalog_only",
                    dal="unknown",
                    action=action,
                    meets_minimum=False,
                    evidence_report_path=None,
                )
            )
            continue
        if entry.kind == "atmosphere_profile":
            continue
        minimum = required_level(entry, action, loaded)
        assessments.append(
            ValidationAssessment(
                artifact_id=entry.artifact_id,
                kind=entry.kind,
                current_level=entry.level,
                required_level=minimum,
                dal=entry.dal,
                action=action,
                meets_minimum=LEVEL_RANK[entry.level] >= LEVEL_RANK[minimum],
                evidence_report_path=(
                    entry.evidence.report_path if entry.evidence is not None else None
                ),
            )
        )
    return assessments


def _expand_vehicle_dependencies(
    artifact_ids: Iterable[str],
    registry: PhysicalValidationRegistry,
) -> list[str]:
    """Add registered aero/propulsion artifacts owned by selected vehicles."""

    expanded = list(dict.fromkeys(str(item) for item in artifact_ids if item))
    selected_roots = {
        Path(entry.artifact_path).parent
        for artifact_id in expanded
        if (entry := registry.entries.get(artifact_id)) is not None
        and entry.kind == "vehicle"
    }
    if not selected_roots:
        return expanded
    for entry in registry.entries.values():
        if entry.kind not in {"aero_csv", "propulsion_csv"}:
            continue
        artifact_path = Path(entry.artifact_path)
        if any(artifact_path.is_relative_to(root) for root in selected_roots):
            expanded.append(entry.artifact_id)
    return list(dict.fromkeys(expanded))


def enforce_artifacts(
    artifact_ids: Sequence[str],
    *,
    action: ACTION,
    context: str,
    failure_mode: FAILURE_MODE = "block",
    registry: PhysicalValidationRegistry | None = None,
    as_of: date | None = None,
) -> list[ValidationAssessment]:
    """Assess artifacts and apply the caller's explicit authority policy.

    ``failure_mode="advisory"`` keeps the assessment fail-loud in logs while
    allowing the action.  The vehicle authoring sign uses that mode because a
    signature seals reviewed design bytes; it does not claim wind-tunnel
    qualification.  Later certification/release/deployment authorities retain
    the default blocking mode.

    In blocking mode, checks before ``blocking_from`` log an advisory.  On and
    after the immutable Rule #60 deadline the first failure raises
    :class:`PhysicalValidationRefused`; there is no environment bypass.
    """

    if failure_mode not in {"block", "advisory"}:
        raise ValueError(f"unknown physical-validation failure mode {failure_mode!r}")

    loaded = registry or load_registry()
    expanded_ids = _expand_vehicle_dependencies(artifact_ids, loaded)
    assessments = assess_artifacts(expanded_ids, action=action, registry=loaded)
    failures = [item for item in assessments if not item.meets_minimum]
    if not failures:
        return assessments
    if failure_mode == "advisory":
        advisory_failures = [
            failure for failure in failures if failure.kind != "unregistered"
        ]
        for failure in advisory_failures:
            logger.warning(
                "Rule #95 non-blocking advisory: %s %s=%s requires %s",
                context,
                failure.artifact_id,
                failure.current_level,
                failure.required_level,
            )
        failures = [failure for failure in failures if failure.kind == "unregistered"]
        if not failures:
            return assessments
    current_date = as_of or date.today()
    if current_date >= loaded.blocking_from:
        raise PhysicalValidationRefused(failures[0], context=context)
    for failure in failures:
        logger.warning(
            "Rule #95 advisory until %s: %s %s=%s requires %s",
            loaded.blocking_from.isoformat(),
            context,
            failure.artifact_id,
            failure.current_level,
            failure.required_level,
        )
    return assessments


def release_catalog_only_percentage(
    assessments: Sequence[ValidationAssessment],
) -> float:
    relevant = [item for item in assessments if item.kind != "atmosphere_profile"]
    if not relevant:
        return 0.0
    catalog_only = sum(item.current_level == "catalog_only" for item in relevant)
    return 100.0 * catalog_only / len(relevant)
