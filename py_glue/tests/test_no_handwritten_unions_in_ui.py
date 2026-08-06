"""SR-DSN-ENUMS-002 — No hand-written string-literal unions in UI types (DAL B).

Pydantic Literals on the server side are caught by
``test_no_handwritten_literals.py``. This test catches the *symmetric*
drift point on the UI side: hand-written union types like

    export type GuidanceBackend = 'pn' | 'apn' | 'lambert'

that mirror a Pydantic Literal manually. Such pairs drift the moment
either side adds a value.

The test scans ``web/src/types/`` (excluding ``*.generated.ts``) and flags
any top-level ``export type X = '...' | '...' | ...`` declaration that
isn't allowlisted.

Caveats:
  * This is a regex scanner, not a TypeScript AST parser. It catches the
    common pattern that motivated SR-DSN-TAXONOMY/ENUMS, not every clever
    type expression. The tradeoff is dependency-light (no Node tooling).
  * The allowlist captures legitimate unions that don't represent
    cross-language enums (e.g. union of ``'error' | 'warning' | 'info'``
    used only in a single UI component).

@req SR-DSN-ENUMS-002
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TYPES_DIR = REPO_ROOT / "web/src/types"

# Match either:
#   single-line:   `export type Foo = 'a' | 'b' | 'c'`
#   multi-line:    `export type Foo =\n  | 'a'\n  | 'b'\n  | 'c'`
#
# The body capture continues until the next ``^export ``, ``^import ``,
# ``^interface ``, ``^type ``, ``^const `` or ``^function `` declaration —
# whichever comes first.
UNION_RE = re.compile(
    r"^export\s+type\s+(?P<name>[A-Z][A-Za-z0-9_]*)\s*=\s*"
    r"(?P<body>.*?)"
    r"(?=^export\s|^import\s|^interface\s|^type\s|^const\s|^function\s|\Z)",
    re.MULTILINE | re.DOTALL,
)
STRING_LITERAL_RE = re.compile(r"'[^']+'")
PIPE_RE = re.compile(r"\|")

# ---------------------------------------------------------------------------
# Files exempt by construction.
# ---------------------------------------------------------------------------
GENERATED_FILE_SUFFIXES = (".generated.ts",)

# ---------------------------------------------------------------------------
# Explicit allowlist — same contract as the Pydantic counterpart.
# Format: { "<filename>::<TypeName>": "justification" }
# ---------------------------------------------------------------------------
ALLOWLISTED_UNIONS: dict[str, str] = {
    # ── Backend response shapes (the backend defines them, UI mirrors) ──
    "burn.ts::McuTarget": (
        "MCU target list — small, stable. Migration target J-R3.1.6.3 "
        "(would live in shared/schemas/enums/embedded.yaml)."
    ),
    "validate.ts::ProbeId": (
        "4-value probe identifier. Owned by the validate router; will "
        "consolidate when validate.py is migrated."
    ),
    "verify.ts::SuiteId": (
        "4-value verify suite tag. Owned by the verify router; will "
        "consolidate when verify.py is migrated."
    ),
    "rocket.ts::FinLocation": (
        "2-value layout enum tied to the legacy rocket spec. Migration "
        "target for J-R3.1.6.3 (consolidate with vehicle.ts FinConfig)."
    ),
    "rocket.ts::NoseType": (
        "5-value nose geometry. Migration target J-R3.1.6.3 "
        "(would live in shared/schemas/enums/geometry.yaml)."
    ),
    "sim.ts::Integrator": (
        "4-value integrator picker. UI-only — sim runner hard-codes the "
        "names. Migration target J-R3.1.6.3."
    ),
    "sim.ts::Preset": (
        "4-value sim preset. UI-only. Migration target J-R3.1.6.3."
    ),
    # ── Workflow / lifecycle status (same enum, different names) ────────
    "components.ts::ComponentCategory": (
        "15-value hardware-component taxonomy. Pydantic counterpart in "
        "components.py is also allowlisted. Joint migration target for "
        "J-R3.1.6.3 (would drive the 3D library + Stage 1.4 picker)."
    ),
    "dependencies.ts::ArtifactStatus": (
        "5-value per-stage artifact lifecycle (locked/pending/active/ready/"
        "approved). Mirrors flight_state.FlightStatus pattern. Migration "
        "target J-R3.1.6.3 (workflow.yaml)."
    ),
    "stages.ts::StageStatus": (
        "Per-stage UI accessibility tag. Mirrors ArtifactStatus closely — "
        "joint migration in J-R3.1.6.3 (workflow.yaml)."
    ),
    # ── Stage 1 dynamics toggles (R3.8.x — pre-existing) ──────────────
    "vehicle.ts::StabilizationMode": (
        "Stabilization mode picker for Stage 1 (R3.8.9). Mirror of "
        "RunRequest field. Migration target: shared/schemas/enums/"
        "dynamics.yaml + codegen."
    ),
    "vehicle.ts::AblationMaterial": (
        "4-value TPS material picker (carbon-carbon/pica/silica-phenolic/"
        "cork) per R3.8.8. Mirror of _ABLATION_MATERIALS keys in "
        "presets.py. Joint migration target."
    ),
}


@dataclass(frozen=True)
class UnionFinding:
    file: str
    name: str
    body: str
    lineno: int

    @property
    def key(self) -> str:
        return f"{self.file}::{self.name}"

    @property
    def is_string_literal_union(self) -> bool:
        """True if the body looks like ``'a' | 'b' | 'c'`` (the drift pattern)."""
        # At least 2 string literals AND at least 1 pipe.
        s_count = len(STRING_LITERAL_RE.findall(self.body))
        p_count = len(PIPE_RE.findall(self.body))
        return s_count >= 2 and p_count >= 1


def _scan_file(path: Path) -> list[UnionFinding]:
    text = path.read_text(encoding="utf-8")
    out: list[UnionFinding] = []
    for m in UNION_RE.finditer(text):
        name = m.group("name")
        body = m.group("body").strip()
        lineno = text[: m.start()].count("\n") + 1
        out.append(UnionFinding(path.name, name, body, lineno))
    return out


def _all_findings() -> list[UnionFinding]:
    findings: list[UnionFinding] = []
    if not TYPES_DIR.is_dir():
        return findings
    for path in sorted(TYPES_DIR.glob("**/*.ts")):
        if path.name.endswith(GENERATED_FILE_SUFFIXES):
            continue
        findings.extend(_scan_file(path))
    return findings


def test_no_unallowlisted_string_literal_unions() -> None:
    """Every hand-written string-literal union must be generated or allowlisted."""
    findings = [f for f in _all_findings() if f.is_string_literal_union]
    offenders = [f for f in findings if f.key not in ALLOWLISTED_UNIONS]
    if offenders:
        msg_lines = [
            "Hand-written string-literal unions found in web/src/types/.",
            "",
            "Each of the following must EITHER:",
            "  (A) be moved to shared/schemas/enums/<domain>.yaml and",
            "      regenerated via `python3 tools/enum_codegen.py`, OR",
            "  (B) be added to ALLOWLISTED_UNIONS in this test file with",
            "      a written justification.",
            "",
            "Offenders:",
        ]
        for f in offenders:
            msg_lines.append(f"  • {f.key}  (line {f.lineno})")
        msg_lines.append("")
        msg_lines.append(
            "See SR-DSN-ENUMS-002 and the J-R3.1.6 audit for context."
        )
        raise AssertionError("\n".join(msg_lines))


def test_allowlist_entries_still_exist() -> None:
    """Stale allowlist entries must not silently rot."""
    keys = {f.key for f in _all_findings()}
    stale = [k for k in ALLOWLISTED_UNIONS if k not in keys]
    assert stale == [], (
        "Stale allowlist entries — these unions no longer exist in the "
        f"UI: {stale}. Remove them from ALLOWLISTED_UNIONS."
    )


def test_generated_ts_files_exist() -> None:
    """Sanity: the generated TS modules under web/src/types/enums/ exist."""
    enums_dir = TYPES_DIR / "enums"
    assert enums_dir.is_dir(), (
        f"{enums_dir} missing — run `python3 tools/enum_codegen.py`."
    )
    artifacts = sorted(p.name for p in enums_dir.glob("*.generated.ts"))
    assert len(artifacts) >= 5, (
        f"Expected at least 5 generated TS modules; found {artifacts}."
    )


def test_allowlist_has_justifications() -> None:
    empty = [k for k, v in ALLOWLISTED_UNIONS.items() if not v.strip()]
    assert empty == [], (
        f"Allowlist entries without justification: {empty}. "
        "Add a sentence explaining why this union is not migrated yet."
    )
