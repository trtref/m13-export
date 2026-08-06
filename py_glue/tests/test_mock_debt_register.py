"""Fissure H — Mock Debt Register drift gate is functional + comprehensive.

Five properties this test suite enforces on
`tools/scan_mock_debt.py` + `docs/system/MOCK_DEBT.yaml`:

  1. **Drift gate** — `--check` exits 0 against the committed
     register. Failing means either a new mock landed without an
     entry, or an entry's line/pattern moved.

  2. **Rule #7 schema contract** — every active server-side mock entry
     carries the 9 required fields (id, location, pattern, owner,
     remove_by_session, blocker, rationale, added_in, dal) with valid types.

  3. **DAL enum** — each active server-side mock entry's `dal` must be
     one of A/B/C/D.

  4. **Unique ids** — active server-side mock ids must be unique
     kebab-case strings.

  5. **Round-trip drift detection** — inject a fresh mock into a
     scanned file → `--check` flags it → restore → `--check` clean.

Mock-debt evidence is owned by this suite; authority boundaries are checked
independently by `test_authority_separation_evidence.py`.

@req SR-DOC-MOCKDEBT-001
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from tools.mock_debt_registry import load_mock_debt

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "scan_mock_debt.py"
REGISTER = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

REQUIRED_FIELDS = (
    "id",
    "location",
    "pattern",
    "owner",
    "remove_by_session",
    "blocker",
    "rationale",
    "added_in",
    "dal",
)
VALID_DALS = {"A", "B", "C", "D"}
KEBAB_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
SCAN_PREFIX = "py_glue/m13_py/"
RULE7_PATTERN_RE = re.compile(
    r"_MOCK_MODE|def\s+_mock_|def\s+_stub_|def\s+_fake_|"
    r"def\s+_produce_firmware_stub|make_daemon_with_mock_hal|"
    r'"stub":\s*True|JIHAD_FIRMWARE_BUILD_MODE|every probe is mock-driven'
)
LINE_LOCATION_RE = re.compile(r"^(?P<file>[^:]+):(?P<line>\d+)\s*$")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )


def _load_register() -> dict:
    assert REGISTER.is_file(), (
        f"MOCK_DEBT.yaml missing at {REGISTER} — Fissure H has regressed"
    )
    return load_mock_debt(REGISTER)


def _rule7_entries(payload: dict) -> list[dict]:
    """Active Rule #7 entries governed by scan_mock_debt.py.

    MOCK_DEBT.yaml is now a project-wide debt register. The mock scanner only
    owns active code-line mock/stub/fake symbols under py_glue/m13_py.
    """
    out: list[dict] = []
    for raw in payload.get("entries", []):
        if not isinstance(raw, dict):
            continue
        if str(raw.get("status", "open")).lower() == "closed":
            continue
        loc = raw.get("location", "")
        pat = raw.get("pattern", "")
        m = LINE_LOCATION_RE.match(str(loc).strip())
        if not m:
            continue
        if not m.group("file").startswith(SCAN_PREFIX):
            continue
        if not RULE7_PATTERN_RE.search(str(pat)):
            continue
        out.append(raw)
    return out


# ---------------------------------------------------------------------------
# Tool-level gates
# ---------------------------------------------------------------------------
def test_check_passes_on_committed_register() -> None:
    """`scan_mock_debt.py --check` exits 0 against the committed register.

    CI gate. Failing means MOCK_DEBT.yaml is out of sync with the
    live code — either a new mock was added without registration,
    or a registered symbol moved/disappeared.
    """
    result = _run("--check")
    assert result.returncode == 0, (
        f"scan_mock_debt.py --check failed (exit {result.returncode})\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}\n"
        "→ either add a register entry in docs/system/MOCK_DEBT.yaml "
        "for the new mock OR remove/relocate the stale entry."
    )


def test_report_mode_always_exits_zero() -> None:
    """`--report` is read-only and must not fail the build."""
    result = _run("--report")
    assert result.returncode == 0, (
        f"report mode crashed (exit {result.returncode})\n"
        f"stderr:\n{result.stderr}"
    )


def test_write_mode_is_placeholder() -> None:
    """`--write` currently surfaces drift without auto-fix."""
    result = _run("--write")
    # Write mode is intentionally a no-op (the register is hand-
    # authored). It exits 0 after printing the diff so an operator
    # can read what to change.
    assert result.returncode == 0


# ---------------------------------------------------------------------------
# Register schema contract
# ---------------------------------------------------------------------------
def test_register_loads_as_yaml() -> None:
    """The register file must parse as YAML mapping."""
    payload = _load_register()
    assert isinstance(payload, dict), (
        "MOCK_DEBT.yaml top level must be a mapping"
    )
    assert payload.get("schema_version") == 2, (
        "schema_version must be 2 — bumping requires migration plan"
    )


def test_register_has_entries() -> None:
    """The register must list at least one active Rule #7 entry."""
    payload = _load_register()
    entries = _rule7_entries(payload)
    assert isinstance(entries, list) and entries, (
        "MOCK_DEBT.yaml must contain active Rule #7 entries for the "
        "server-side mocks that scan_mock_debt.py reports."
    )


def test_every_entry_carries_required_fields() -> None:
    """Each active Rule #7 entry must carry the full 9-field schema."""
    payload = _load_register()
    entries = _rule7_entries(payload)
    for idx, raw in enumerate(entries):
        assert isinstance(raw, dict), (
            f"entry #{idx} must be a mapping, got {type(raw).__name__}"
        )
        missing = [f for f in REQUIRED_FIELDS if not raw.get(f)]
        assert not missing, (
            f"entry #{idx} ({raw.get('id', '?')!r}) missing required "
            f"fields: {sorted(missing)}"
        )


def test_every_entry_dal_in_enum() -> None:
    """Every active Rule #7 `dal` field must be A/B/C/D."""
    payload = _load_register()
    for entry in _rule7_entries(payload):
        dal = entry.get("dal")
        assert dal in VALID_DALS, (
            f"entry {entry.get('id', '?')!r} has invalid dal={dal!r}; "
            f"must be one of {sorted(VALID_DALS)}"
        )


def test_every_entry_id_is_unique_kebab_case() -> None:
    """Active Rule #7 entry ids must be unique kebab-case identifiers."""
    payload = _load_register()
    seen: set[str] = set()
    for entry in _rule7_entries(payload):
        ident = entry.get("id", "")
        assert KEBAB_RE.match(ident), (
            f"entry id {ident!r} violates kebab-case convention"
        )
        assert ident not in seen, f"duplicate entry id: {ident!r}"
        seen.add(ident)


def test_every_location_points_at_existing_file() -> None:
    """Every active Rule #7 `location` must reference an existing file."""
    payload = _load_register()
    for entry in _rule7_entries(payload):
        loc = entry.get("location", "")
        file_path = REPO_ROOT / loc.split(":", 1)[0]
        assert file_path.is_file(), (
            f"entry {entry.get('id', '?')!r} location {loc!r} points at "
            f"a missing file. Either restore the file or remove the entry."
        )


def test_every_remove_session_is_named() -> None:
    """Every active Rule #7 `remove_by_session` must be named.

    Catches "TBD" / "later" / "?" placeholders that defeat the
    purpose of tracking the debt.
    """
    payload = _load_register()
    # Accepts `J-R7.1.3`, `J-GOV.1`, `J-R4.9.x` (the `x` suffix is
    # the canonical placeholder for "this fissure spans several
    # sub-sessions" — see `bridge-mock-hal-attach` in MOCK_DEBT.yaml).
    pattern = re.compile(r"^J-[A-Z0-9]+(\.[A-Za-z0-9]+){0,3}$")
    for entry in _rule7_entries(payload):
        sess = entry.get("remove_by_session", "")
        assert pattern.match(sess), (
            f"entry {entry.get('id', '?')!r} remove_by_session={sess!r} does "
            "not match the J-XYZ session naming convention. "
            'Use a real session id (e.g. "J-R7.1.3") — TBD/later/? '
            "is not an answer."
        )


# ---------------------------------------------------------------------------
# Round-trip drift detection
# ---------------------------------------------------------------------------
def test_drift_detection_triggers_on_new_mock() -> None:
    """Inject a fresh mock symbol → --check flags it → restore → clean.

    Pinches a temporary `def _mock_test_drift_detection():` onto the
    end of `burn.py`, runs `--check`, asserts it fails with the new
    location in the unregistered list, then restores the file and
    re-checks clean. Never commits the tampered file.
    """
    burn = REPO_ROOT / "py_glue" / "m13_py" / "server" / "burn.py"
    if not burn.is_file():
        pytest.skip("burn.py missing — repo layout changed")

    original = burn.read_bytes()
    try:
        burn.write_text(
            burn.read_text(encoding="utf-8")
            + "\n\ndef _mock_test_drift_detection():\n    pass\n",
            encoding="utf-8",
        )
        result = _run("--check")
        assert result.returncode != 0, (
            "expected --check to flag the injected mock, "
            f"got exit {result.returncode}\nstdout:\n{result.stdout}"
        )
        assert "_mock_test_drift_detection" in result.stderr + result.stdout, (
            "drift report did not name the injected mock — "
            "scanner may be looking in the wrong place"
        )
    finally:
        burn.write_bytes(original)

    # Restored — must be clean again.
    assert _run("--check").returncode == 0
