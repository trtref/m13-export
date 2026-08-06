"""R9.3.1 — Failure feature extraction for re-tune loop.
@req SR-FAILURE-ANALYZER-001
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Optional

import yaml

if TYPE_CHECKING:
    from .diagnostic import Failure

_SEVERITY_SCORES: Dict[str, float] = {
    "info": 0.0,
    "advice": 0.5,
    "warn": 1.0,
}

_DELTA_RE = re.compile(r"Δ\s*([+-]?\d+(?:\.\d+)?)\s*%?")
_REAL_EXPECTED_RE = re.compile(
    r"real\s*=\s*([+-]?\d+(?:\.\d+)?)\s+expected\s*=\s*([+-]?\d+(?:\.\d+)?)"
)

_PITCH_KEYS = ("pitch", "pitchDev", "rmsPitchDev", "maxPitchDev")
_SPEED_KEYS = ("speed", "maxSpeed", "maxSpeedMps")
_DURATION_KEYS = ("duration", "boostDuration", "coastDuration")

_MUTATIONS_PATH = Path(__file__).resolve().parents[3] / "data" / "failure_mutations.yaml"


@dataclass
class FailureFeatures:
    root_cause: str
    confidence: float
    severity_score: float
    action_count: int
    primary_param: Optional[str]
    primary_direction: float
    evidence_count: int
    pitch_delta_deg: Optional[float]
    speed_delta_pct: Optional[float]
    duration_delta_pct: Optional[float]


@dataclass
class MutationSuggestion:
    param_key: str
    suggested_delta: float
    confidence: float
    rationale: str


def _parse_evidence_delta(line: str) -> Optional[float]:
    m = _DELTA_RE.search(line)
    if m:
        return float(m.group(1))
    m = _REAL_EXPECTED_RE.search(line)
    if m:
        real, expected = float(m.group(1)), float(m.group(2))
        if expected != 0.0:
            return ((real - expected) / abs(expected)) * 100.0
        return real - expected
    return None


def _matches_any(line: str, keys: tuple) -> bool:
    low = line.lower()
    return any(k.lower() in low for k in keys)


def extract_features(failure: "Failure") -> FailureFeatures:
    severity_score = _SEVERITY_SCORES.get(failure.severity, 0.0)

    primary_param: Optional[str] = None
    primary_direction = 0.0
    if failure.suggested_actions:
        first = failure.suggested_actions[0]
        primary_param = first.param_key
        primary_direction = first.direction

    pitch_delta: Optional[float] = None
    speed_delta: Optional[float] = None
    duration_delta: Optional[float] = None

    for line in failure.evidence:
        val = _parse_evidence_delta(line)
        if val is None:
            continue
        if pitch_delta is None and _matches_any(line, _PITCH_KEYS):
            pitch_delta = val
        elif speed_delta is None and _matches_any(line, _SPEED_KEYS):
            speed_delta = val
        elif duration_delta is None and _matches_any(line, _DURATION_KEYS):
            duration_delta = val

    return FailureFeatures(
        root_cause=failure.root_cause,
        confidence=failure.confidence,
        severity_score=severity_score,
        action_count=len(failure.suggested_actions),
        primary_param=primary_param,
        primary_direction=primary_direction,
        evidence_count=len(failure.evidence),
        pitch_delta_deg=pitch_delta,
        speed_delta_pct=speed_delta,
        duration_delta_pct=duration_delta,
    )


def rank_failures(failures: List["Failure"]) -> List[FailureFeatures]:
    features = [extract_features(f) for f in failures]
    features.sort(key=lambda ff: ff.confidence, reverse=True)
    return features


def _load_mutation_rules() -> List[Dict]:
    with open(_MUTATIONS_PATH, "r") as fh:
        data = yaml.safe_load(fh)
    return data.get("mutations", [])


def suggest_mutations(features: FailureFeatures) -> List[MutationSuggestion]:
    rules = _load_mutation_rules()
    results: List[MutationSuggestion] = []
    for rule in rules:
        if rule["root_cause"] != features.root_cause:
            continue
        delta = rule["delta_scale"] * features.severity_score if features.severity_score > 0 else rule["delta_scale"] * 0.25
        results.append(
            MutationSuggestion(
                param_key=rule["param"],
                suggested_delta=delta,
                confidence=features.confidence,
                rationale=rule["rationale"],
            )
        )
    return results
