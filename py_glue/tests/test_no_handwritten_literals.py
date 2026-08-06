"""SR-DSN-ENUMS-001 — No hand-written `Literal[...]` in server modules (DAL B).

This is the *prevention* mechanism that closes the regression cycle the
J-R3.1.6 audit uncovered:

  * Phase 1 (vehicle taxonomy): hand-written `VehicleFamily` Literal in
    `vehicles.py` drifted from `data/fleet_v2_reference.yaml` for months.
  * Phase 2 (GNC backends): hand-written `GuidanceBackend` (6 values) drifted
    from `gnc_config.py` (14 values) for months.
  * Phase 3 (mission types): same enum manually mirrored in three places.

The codegen pattern (taxonomy_codegen.py + enum_codegen.py) eliminates the
drift WHEN USED. This test makes it impossible NOT to use it: any new
``Literal[...]`` declaration that lands in ``py_glue/m13_py/server/`` outside
a generated module fails CI. The author must either:

  1. Add the values to the appropriate YAML under
     ``shared/schemas/enums/`` and re-run ``python3 tools/enum_codegen.py``,
     OR

  2. Add the symbol to ``ALLOWLISTED_LITERALS`` below WITH a written
     justification (small internal enum, no UI/API exposure, etc.).

The PR review process — not this test — is the gate that decides between
those two paths. The test only ensures the decision is conscious.

@req SR-DSN-ENUMS-001
@req SR-DSN-ENUMS-002
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = REPO_ROOT / "py_glue/m13_py/server"

# ---------------------------------------------------------------------------
# Files that ARE the generated source of truth — exempt by construction.
# ---------------------------------------------------------------------------
GENERATED_FILE_SUFFIXES = ("_generated.py",)
GENERATED_DIR_NAMES = {"enums"}  # py_glue/m13_py/server/enums/*

# ---------------------------------------------------------------------------
# Explicit allowlist — every entry MUST carry a justification.
#
# Format: { "module.symbol": "human-readable reason" }
#
# To remove an entry, MIGRATE the enum to shared/schemas/enums/<domain>.yaml
# and re-run `python3 tools/enum_codegen.py`. To add an entry, write a PR
# review note and update this dict in the same commit.
# ---------------------------------------------------------------------------
ALLOWLISTED_LITERALS: dict[str, str] = {
    # ── Internal lifecycle enums — no UI/external API surface ──────────
    "flight_state.FlightStatus": (
        "Internal flight-lifecycle FSM state. Migration target for J-R3.1.6.3 "
        "(would live in shared/schemas/enums/flight.yaml)."
    ),
    "estimator_chain.EstimatorKind": (
        "3-value tag for the EstimatorChain composite. Tiny scope, internal "
        "to the chain class. Low drift risk."
    ),
    # ── Audit + approvals — internal RBAC, narrow surface ──────────────
    "audit.StageId": (
        "5-value workflow stage tag. Duplicated in approvals.py (intentional "
        "drift risk — flagged for migration in J-R3.1.6.3)."
    ),
    "approvals.StageId": (
        "Duplicate of audit.StageId — TO BE CONSOLIDATED in J-R3.1.6.3 via "
        "shared/schemas/enums/workflow.yaml."
    ),
    # ── Public-facing rocket library taxonomy ──────────────────────────
    "rockets.RocketKind": (
        "2-value rocket-library coarse classification. Migration target for "
        "J-R3.1.6.3 (would extend vehicle_taxonomy.yaml as a derived field)."
    ),
    # ── Algorithm catalogue (overlaps with R3.15 MDB plan) ─────────────
    "algorithms_meta.AvailabilityLiteral": (
        "Mirrors AvailabilityStatus in shared/schemas/enums/gnc.yaml — "
        "kept for backward-compat until algorithms_meta.py is rewritten "
        "to consume gnc_generated.AvailabilityStatus directly."
    ),
    "algorithms_meta.BackendKindLiteral": (
        "4-value picker-page tag (guidance/control/navigation/allocation). "
        "Internal to the wizard catalog. Migration to enum_codegen.py "
        "scheduled for J-R3.1.6.3."
    ),
    "components.ComponentCategory": (
        "15-value hardware-component taxonomy. Migration target for "
        "J-R3.1.6.3 (would live in components.yaml + drive the 3D library)."
    ),
    # ── Live tuning (R3.14) — backend reload classification ───────────
    "parameters.ReloadClass": (
        "3-value reload-semantics tag (hot/warm/cold) used exclusively "
        "within parameters.py to route between immediate/re-init/restart "
        "flows. No UI or external API surface — the wire layer carries "
        "the literal value as a plain string in SSE + /list responses. "
        "Migration target for J-R3.1.6.3 if reload_class ever leaks "
        "beyond the parameters router."
    ),
    # NOTE: hw_compatibility.{MissionClass, Severity, ViolationCode} were
    # MIGRATED to shared/schemas/enums/hw_catalog.yaml + auto-generated
    # via tools/enum_codegen.py. hw_compatibility.py now re-exports
    # them from m13_py.server.enums.hw_catalog_generated.
}


# ---------------------------------------------------------------------------
# AST scanner
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LiteralFinding:
    module: str
    symbol: str
    lineno: int

    @property
    def key(self) -> str:
        return f"{self.module}.{self.symbol}"


class _LiteralCollector(ast.NodeVisitor):
    """Find every ``X = Literal[...]`` *assignment* at module top-level."""

    def __init__(self, module: str) -> None:
        self.module = module
        self.findings: list[LiteralFinding] = []

    def visit_Assign(self, node: ast.Assign) -> None:  # noqa: N802 (ast api)
        if not isinstance(node.value, ast.Subscript):
            return
        if not self._is_literal_subscript(node.value):
            return
        for tgt in node.targets:
            if isinstance(tgt, ast.Name):
                self.findings.append(
                    LiteralFinding(self.module, tgt.id, tgt.lineno)
                )

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:  # noqa: N802
        # ``X: TypeAlias = Literal[...]`` — same pattern.
        if not isinstance(node.value, ast.Subscript):
            return
        if not self._is_literal_subscript(node.value):
            return
        if isinstance(node.target, ast.Name):
            self.findings.append(
                LiteralFinding(self.module, node.target.id, node.target.lineno)
            )

    @staticmethod
    def _is_literal_subscript(node: ast.Subscript) -> bool:
        # Match `Literal[...]` and `typing.Literal[...]`.
        v = node.value
        if isinstance(v, ast.Name) and v.id == "Literal":
            return True
        if (
            isinstance(v, ast.Attribute)
            and v.attr == "Literal"
            and isinstance(v.value, ast.Name)
            and v.value.id in {"typing", "t"}
        ):
            return True
        return False


def _scan_file(path: Path) -> list[LiteralFinding]:
    module = path.stem
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(path))
    collector = _LiteralCollector(module)
    collector.visit(tree)
    return collector.findings


def _is_excluded(path: Path) -> bool:
    if path.name.endswith(GENERATED_FILE_SUFFIXES):
        return True
    # Anything under py_glue/m13_py/server/enums/ is generated.
    if any(part in GENERATED_DIR_NAMES for part in path.relative_to(SERVER_DIR).parts):
        return True
    return False


def _all_findings() -> list[LiteralFinding]:
    findings: list[LiteralFinding] = []
    for path in sorted(SERVER_DIR.glob("**/*.py")):
        if _is_excluded(path):
            continue
        findings.extend(_scan_file(path))
    return findings


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_no_unallowlisted_handwritten_literals() -> None:
    """Every hand-written ``Literal`` must come from a generated module or be allowlisted."""
    findings = _all_findings()
    offenders = [f for f in findings if f.key not in ALLOWLISTED_LITERALS]
    if offenders:
        msg_lines = [
            "Hand-written Literal[...] declarations found outside generated modules.",
            "",
            "Each of the following must EITHER:",
            "  (A) be moved to shared/schemas/enums/<domain>.yaml and",
            "      regenerated via `python3 tools/enum_codegen.py`, OR",
            "  (B) be added to ALLOWLISTED_LITERALS in this test file with",
            "      a written justification (PR review must approve).",
            "",
            "Offenders:",
        ]
        for f in offenders:
            msg_lines.append(f"  • {f.key} (line {f.lineno})")
        msg_lines.append("")
        msg_lines.append(
            "See SR-DSN-ENUMS-001 and the J-R3.1.6 audit for context."
        )
        raise AssertionError("\n".join(msg_lines))


def test_allowlist_entries_actually_exist() -> None:
    """Stale allowlist entries must not silently rot.

    If a Literal was migrated to YAML, its allowlist entry MUST be removed
    in the same commit. This test catches forgetting that step.
    """
    findings = {f.key for f in _all_findings()}
    stale = [k for k in ALLOWLISTED_LITERALS if k not in findings]
    assert stale == [], (
        "Stale allowlist entries — these symbols no longer exist in the "
        f"server: {stale}. Remove them from ALLOWLISTED_LITERALS."
    )


def test_generated_modules_are_present() -> None:
    """Sanity: the codegen output directory must exist and contain artifacts."""
    enums_dir = SERVER_DIR / "enums"
    assert enums_dir.is_dir(), (
        f"{enums_dir} missing — run `python3 tools/enum_codegen.py`."
    )
    artifacts = sorted(p.name for p in enums_dir.glob("*_generated.py"))
    assert len(artifacts) >= 5, (
        f"Expected at least 5 generated enum modules; found {artifacts}."
    )


def test_allowlist_has_justifications() -> None:
    """Every allowlist entry must carry a non-empty reason string."""
    empty = [k for k, v in ALLOWLISTED_LITERALS.items() if not v.strip()]
    assert empty == [], (
        f"Allowlist entries without justification: {empty}. "
        "Add a sentence explaining why this Literal is not migrated yet."
    )
