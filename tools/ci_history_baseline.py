#!/usr/bin/env python3
"""Shared trusted-history boundary for GitHub Actions ratchet gates."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

WORKFLOW_DISPATCH_BASE_INPUT = "rule_enforcement_base_sha"
_GIT_OBJECT_ID_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")


def expected_ci_history_base(
    *,
    environ: dict[str, str] | None = None,
    event_payload: dict[str, Any] | None = None,
) -> tuple[str | None, str | None, list[str]]:
    """Resolve the immutable history boundary supplied by the GitHub event."""
    env = os.environ if environ is None else environ
    if env.get("GITHUB_ACTIONS", "").lower() != "true":
        return None, None, []

    event_name = env.get("GITHUB_EVENT_NAME", "").strip()
    issues: list[str] = []
    payload = event_payload
    if payload is None:
        event_path = env.get("GITHUB_EVENT_PATH", "").strip()
        if not event_path:
            return None, event_name or None, [
                "GitHub Actions history check requires GITHUB_EVENT_PATH"
            ]
        try:
            loaded = json.loads(Path(event_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return None, event_name or None, [
                f"cannot read GitHub event payload: {exc}"
            ]
        if not isinstance(loaded, dict):
            return None, event_name or None, [
                "GitHub event payload must be a JSON object"
            ]
        payload = loaded

    expected: Any = None
    if event_name == "pull_request":
        pull_request = payload.get("pull_request")
        base = pull_request.get("base") if isinstance(pull_request, dict) else None
        expected = base.get("sha") if isinstance(base, dict) else None
    elif event_name == "push":
        expected = payload.get("before")
    elif event_name == "workflow_dispatch":
        inputs = payload.get("inputs")
        expected = (
            inputs.get(WORKFLOW_DISPATCH_BASE_INPUT)
            if isinstance(inputs, dict)
            else None
        )
    else:
        issues.append(
            f"unsupported GitHub event {event_name!r} for immutable history check"
        )

    if not isinstance(expected, str) or not expected.strip():
        issues.append(
            f"GitHub event {event_name!r} has no authoritative history baseline"
        )
        return None, event_name or None, issues
    expected = expected.strip()
    if not _GIT_OBJECT_ID_RE.fullmatch(expected) or set(expected) == {"0"}:
        issues.append(
            f"GitHub event {event_name!r} baseline must be a non-zero Git object ID"
        )
        return None, event_name or None, issues
    return expected.lower(), event_name, issues


def _resolve_commit(root: Path, ref: str) -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", f"{ref}^{{commit}}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip().lower()


def validate_ci_history_contract(
    root: Path,
    base_ref: str | None,
    *,
    environ: dict[str, str] | None = None,
    event_payload: dict[str, Any] | None = None,
) -> list[str]:
    """Fail closed when CI is not comparing against its trusted event base."""
    env = os.environ if environ is None else environ
    if env.get("GITHUB_ACTIONS", "").lower() != "true":
        return []

    expected, event_name, issues = expected_ci_history_base(
        environ=env,
        event_payload=event_payload,
    )
    if issues:
        return issues
    if not base_ref:
        return [
            "GitHub Actions must pass --base-ref from the immutable event baseline"
        ]
    if expected is None or base_ref.strip().lower() != expected:
        return [
            "--base-ref does not match the authoritative GitHub event baseline"
        ]

    base_commit = _resolve_commit(root, base_ref)
    head_commit = _resolve_commit(root, "HEAD")
    if base_commit is None:
        return [f"GitHub event baseline commit is unavailable: {base_ref}"]
    if head_commit is None:
        return ["cannot resolve the checked-out HEAD commit"]
    if base_commit == head_commit:
        return [
            "GitHub event baseline resolves to HEAD; history comparison would "
            "be current-state-only"
        ]

    if event_name in {"pull_request", "workflow_dispatch"}:
        ancestry = subprocess.run(
            ["git", "merge-base", "--is-ancestor", base_commit, head_commit],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if ancestry.returncode == 1:
            return [
                f"{event_name} rule-history baseline must be an ancestor of HEAD"
            ]
        if ancestry.returncode != 0:
            return [
                f"cannot validate {event_name} rule-history baseline ancestry"
            ]
    return []
