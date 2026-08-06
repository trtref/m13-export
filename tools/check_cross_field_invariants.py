#!/usr/bin/env python3
"""Rule #74 (Cross-Field Invariant Discipline) — registry contract gate.

Validates ``docs/system/CROSS_FIELD_INVARIANTS.yaml``: every registered
invariant must (a) have a matching predicate in
``py_glue/m13_py/server/_invariants.py::ALL_PREDICATES``, (b) be wired
into a Pydantic ``@model_validator(mode="after")`` (when ``status:
enforced``), and (c) carry a ``remove_by_session`` ticket when
``status: deferred``.

Checks (exit 1 on any violation):

  1. Schema completeness — every entry has the required fields with
     the correct types.
  2. ``status`` ∈ {enforced, deferred}.
  3. CONTRACT: ``status == enforced`` requires ``predicate`` non-null +
     ``enforcement_site`` non-null. ``status == deferred`` requires
     ``remove_by_session`` non-null + ``predicate`` may be null.
  4. ``predicate`` (when set) names a function in
     ``_invariants.py::ALL_PREDICATES``.
  5. ``enforcement_site`` (when set) grep-matches a
     ``@model_validator`` decorator inside the named file/class/method.
  6. ids are unique + kebab-case.

Companion of ``check_approximation_contract.py`` (Rule #34) and
``check_approximation_hardcoded_params.py`` (Rule #72) — same exit-
code contract. Founded J-R7.RULE74.1 (closes the SG-10 catastrophic
blind spot for cross-field invariants).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY = Path("docs/system/CROSS_FIELD_INVARIANTS.yaml")
INVARIANTS_MODULE = Path("py_glue/m13_py/server/_invariants.py")
SERVER_DIR = Path("py_glue/m13_py/server")

REQUIRED_FIELDS = (
    "id",
    "status",
    "predicate",
    "enforcement_site",
    "model",
    "fields",
    "rationale",
    "founding_sg",
)
VALID_STATUSES = {"enforced", "deferred"}
ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# enforcement_site shape: `file.py::ClassName::method_name`
SITE_RE = re.compile(
    r"^(?P<file>[\w./\-]+\.py)::(?P<cls>\w+)::(?P<method>\w+)$"
)


def _load_yaml(path: Path) -> dict:
    if yaml is None:
        print(
            f"[check_cross_field_invariants.py] FAIL: PyYAML not installed.",
            file=sys.stderr,
        )
        sys.exit(2)
    if not path.exists():
        print(
            f"[check_cross_field_invariants.py] FAIL: {path} not found.",
            file=sys.stderr,
        )
        sys.exit(2)
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _load_predicates() -> set[str]:
    """Extract the keys of ``_invariants.py::ALL_PREDICATES`` by AST
    introspection — avoids importing the server module (which has side
    effects + requires the full Python path)."""
    if not INVARIANTS_MODULE.exists():
        print(
            f"[check_cross_field_invariants.py] FAIL: "
            f"{INVARIANTS_MODULE} not found.",
            file=sys.stderr,
        )
        sys.exit(2)
    text = INVARIANTS_MODULE.read_text(encoding="utf-8")
    # Predicates are declared as top-level `def <name>(...)` functions.
    # We extract every name listed in the ALL_PREDICATES dict literal so
    # the registry tracks the same surface the helper exports.
    m = re.search(
        r"ALL_PREDICATES\s*:\s*dict\[str,\s*str\]\s*=\s*\{(.*?)\n\}",
        text,
        re.DOTALL,
    )
    if not m:
        print(
            "[check_cross_field_invariants.py] FAIL: could not parse "
            "ALL_PREDICATES dict in _invariants.py.",
            file=sys.stderr,
        )
        sys.exit(2)
    keys = re.findall(r'"([a-z0-9_]+)"\s*:', m.group(1))
    return set(keys)


def _validator_present_in_file(
    path: Path, class_name: str, method_name: str
) -> bool:
    """Verify the named class contains the named method decorated with
    `@model_validator(mode="after")`. Conservative grep — the CI gate
    doesn't AST-parse Python, just checks structural cues."""
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8")
    # Walk through `class <ClassName>` blocks; within each, look for the
    # decorator + method name.
    pattern = re.compile(
        rf"class\s+{re.escape(class_name)}\s*\([^)]*\)\s*:.*?"
        rf'@model_validator\(\s*mode="after"\s*\)\s*\n\s*def\s+'
        rf"{re.escape(method_name)}\s*\(",
        re.DOTALL,
    )
    return bool(pattern.search(text))


def main(argv: list[str]) -> int:
    data = _load_yaml(REGISTRY)
    predicates = _load_predicates()
    invariants = data.get("invariants", []) or []
    errors: list[str] = []
    seen_ids: set[str] = set()

    for idx, entry in enumerate(invariants):
        prefix = f"invariants[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: entry must be a mapping")
            continue

        # Check 1 — schema completeness.
        missing = [k for k in REQUIRED_FIELDS if k not in entry]
        if missing:
            errors.append(
                f"{prefix} (id={entry.get('id', '?')}): missing required "
                f"fields: {', '.join(missing)}"
            )
            continue

        entry_id = entry["id"]
        prefix = f"invariants[{idx}] (id={entry_id})"

        # Check 6 — id uniqueness + kebab-case (we allow snake_case too
        # since the predicate names are snake_case).
        if entry_id in seen_ids:
            errors.append(f"{prefix}: duplicate id")
        seen_ids.add(entry_id)
        if not ID_RE.match(entry_id):
            errors.append(
                f"{prefix}: id must match {ID_RE.pattern} "
                "(snake_case ASCII)"
            )

        # Check 2 — valid status.
        status = entry["status"]
        if status not in VALID_STATUSES:
            errors.append(
                f"{prefix}: status='{status}' not in {sorted(VALID_STATUSES)}"
            )
            continue

        predicate = entry.get("predicate")
        enforcement_site = entry.get("enforcement_site")
        remove_by_session = entry.get("remove_by_session")

        # Check 3 — status contract.
        if status == "enforced":
            if not predicate:
                errors.append(
                    f"{prefix}: status='enforced' requires `predicate` "
                    "(name of the function in _invariants.py)"
                )
            if not enforcement_site:
                errors.append(
                    f"{prefix}: status='enforced' requires "
                    "`enforcement_site` (file.py::ClassName::method_name)"
                )
        elif status == "deferred":
            if not remove_by_session:
                errors.append(
                    f"{prefix}: status='deferred' requires "
                    "`remove_by_session` (J-RX.Y.Z ticket)"
                )

        # Check 4 — predicate exists in _invariants.py (only when set).
        if predicate and predicate not in predicates:
            errors.append(
                f"{prefix}: predicate='{predicate}' not found in "
                f"_invariants.py::ALL_PREDICATES (declared: "
                f"{sorted(predicates)})"
            )

        # Check 5 — enforcement_site grep (only when set).
        if enforcement_site:
            m = SITE_RE.match(enforcement_site)
            if not m:
                errors.append(
                    f"{prefix}: enforcement_site='{enforcement_site}' "
                    "must match `file.py::ClassName::method_name`"
                )
            else:
                site_file = SERVER_DIR / m.group("file")
                if not _validator_present_in_file(
                    site_file, m.group("cls"), m.group("method")
                ):
                    errors.append(
                        f"{prefix}: enforcement_site '{enforcement_site}' "
                        f"does not grep-match a "
                        f'@model_validator(mode="after") on class '
                        f"{m.group('cls')}.{m.group('method')} in "
                        f"{site_file}"
                    )

    if errors:
        print(
            "[check_cross_field_invariants.py] FAIL: "
            f"{len(errors)} violation(s)",
            file=sys.stderr,
        )
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    enforced = sum(1 for e in invariants if e.get("status") == "enforced")
    deferred = sum(1 for e in invariants if e.get("status") == "deferred")
    print(
        f"OK: Rule #74 cross-field invariants — {enforced} enforced, "
        f"{deferred} deferred (all schema-valid)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
