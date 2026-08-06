#!/usr/bin/env python3
"""Rule #46 (Scheduled Gains Discipline) — controller ↔ MDB declaration integrity.

Founded J-R-CTRL-1 (2026-06-02) as the CI surface for Rule #46. The rule
states that every DAL ≥ B controller in `core_cpp/src/gnc/` must either
(a) expose a `set_schedule(IGainScheduler const&)` (or per-family
`set_schedule(<concrete>)`) method in its header AND declare
`supports_scheduling != false` in `MDB.yaml`, OR (b) declare
`supports_scheduling: false` in `MDB.yaml` with explicit rationale.

A controller that violates this contract leaves a user-authored
`gain_table.bin` silently orphaned (Rule #16 F12) AND lets the wizard's
"Gain Schedule" tab disable silently (Rule #36 fabricated UI state).

Checks (advisory by default — exit 0; `--check` makes it blocking):

  1. Every controller header in CONTROLLER_HEADERS has either:
       * a `set_schedule(...)` method declaration (any signature), OR
       * a `supports_scheduling: false` MDB entry under
         `components.controllers.<id>` (covered by SCHEDULING_FALSE_OK).
     A header without `set_schedule` AND without an MDB false-declaration
     is a Rule #46 violation.

  2. Every controller in MDB.yaml under `kind: control` carries the
     `supports_scheduling` field with a recognised value
     (`true` | `declared_but_scalar` | `false` | `classical_and_q_normalised`).

  3. Every MDB controller declared `supports_scheduling: declared_but_scalar`
     has a matching `MOCK_DEBT.yaml` entry
     `controller-scheduling-<id>-wire-pending` with a
     `remove_by_session: J-R-CTRL-1-WIRE-*` (so the partial wiring stays
     tracked instead of becoming silent debt — Rule #11).

  4. (J-GS.INDI-LMPC-WIRE) Every controller MDB-declared schedulable to the
     tick (`supports_scheduling: true | classical_and_q_normalised`) is wired
     through the FULL Python install path: (a) registered in
     `gain_schedule_loader._BUILDERS`, AND (b) wrapped in
     `_install_gain_schedule_if_available(...)` in its `gnc_factories`
     `_CONTROL_TABLE` lambda. This closes the founding F-CPP-1/2/3 gap where
     INDI + linear-MPC had a scheduler-aware C++ `compute()` + `MDB true` but
     NO loader builder + NO factory install call — so the committed
     `gain_table.json` was silently dropped while Checks 1-3 stayed green.
     ALWAYS blocking under `--check` (the install asymmetry is a real defect,
     not a pending stub).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt

REPO_ROOT = Path(__file__).resolve().parents[1]
MDB_PATH = REPO_ROOT / "docs/system/MDB.yaml"
MOCK_DEBT_PATH = REPO_ROOT / "docs/system/MOCK_DEBT.yaml"
# J-GS.INDI-LMPC-WIRE — Check 4 (Python install path) reads these textually
# (no import: gain_schedule_loader pulls in the compiled m13_py extension,
# which a pure-Python CI gate job must not require).
GNC_FACTORIES_PATH = REPO_ROOT / "py_glue/m13_py/server/gnc_factories.py"
GAIN_SCHEDULE_LOADER_PATH = REPO_ROOT / "py_glue/m13_py/server/gain_schedule_loader.py"

# Controllers with a canonical header in core_cpp/include/jihad/gnc/.
# Map header → MDB id (the MDB id is what populates
# `components.controllers.<id>`). Maintained by hand because the MDB
# uses kebab-case while several headers use snake_case; the mapping
# rarely changes (a new controller is a new row, not a rename).
CONTROLLER_HEADERS: dict[str, str] = {
    # Headers with a per-family concrete scheduler (J-GS.1.6 closure).
    "core_cpp/include/jihad/gnc/lqr_controller.hpp": "lqr",
    "core_cpp/include/jihad/gnc/three_loop_autopilot.hpp": "three-loop",
    "core_cpp/include/jihad/gnc/h_infinity_controller.hpp": "h-infinity",
    # Headers wired in J-R-CTRL-1 with the uniform IGainScheduler
    # interface (5 declared_but_scalar + 2 supports_scheduling=false).
    "core_cpp/include/jihad/gnc/control.hpp": "pid-cascade",  # PIDCascadeAutopilot
    "core_cpp/include/jihad/gnc/indi_autopilot.hpp": "dynamic-inversion",
    "core_cpp/include/jihad/gnc/sliding_mode_controller.hpp": "sliding-mode-control",
    "core_cpp/include/jihad/gnc/linear_mpc_controller.hpp": "linear-mpc",
    "core_cpp/include/jihad/gnc/l1_adaptive_controller.hpp": "adaptive",
    "core_cpp/include/jihad/gnc/nonlinear_mpc_controller.hpp": "nonlinear-mpc",
    "core_cpp/include/jihad/gnc/autothrottle.hpp": "autothrottle",
}

# MDB ids that are EXPECTED to lack a canonical `components.controllers`
# row in MDB.yaml (the MDB section lists 8 entries; the 2 below live
# outside `kind: control` for legitimate reasons — see MDB.yaml comment
# at the bottom of the control block). Their `supports_scheduling` is
# verified by reading the controller header's set_schedule + the live
# C++ reject-on-non-empty contract.
MDB_OUTLIERS = {"nonlinear-mpc", "autothrottle"}

VALID_SCHEDULING_VALUES = {
    "true",
    "false",
    "declared_but_scalar",
    "classical_and_q_normalised",
}

# Pattern that matches a `set_schedule(...)` declaration in a header.
# Tolerant of leading qualifiers (`[[nodiscard]]`, `void`, `bool`, ...)
# + reasonable spacing. Multi-line declarations rolled to one line via
# the read_text().splitlines join().
SET_SCHEDULE_RE = re.compile(r"\bset_schedule\s*\(")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"failed to read {path}: {type(exc).__name__}: {exc}") from exc


def _load_yaml(path: Path) -> dict:
    if yaml is None:
        raise RuntimeError("PyYAML unavailable — install with `pip install pyyaml`")
    return yaml.safe_load(_read(path)) or {}


def _mdb_controllers(mdb: dict) -> dict[str, dict]:
    """Return the {id: entry} map for `kind: control` entries in MDB.yaml::algorithms.

    The MDB lays controllers out under the top-level `algorithms:` block
    (alongside guidance/navigation/allocation) — NOT under
    `components.controllers` (that path holds hardware components like
    IMUs, GPS, FC, …). The Rule #46 proposal text in AGENTS.md says
    `components::controllers::<id>::supports_scheduling` but the
    canonical location is `algorithms::<id>` with `kind: control`.
    """
    algorithms = mdb.get("algorithms") or {}
    if not isinstance(algorithms, dict):
        raise RuntimeError(
            f"MDB.yaml::algorithms expected dict, got {type(algorithms).__name__}"
        )
    return {
        cid: entry
        for cid, entry in algorithms.items()
        if isinstance(entry, dict) and entry.get("kind") == "control"
    }


def _mock_debt_ids(mock_debt: dict) -> set[str]:
    entries = mock_debt.get("entries") or []
    return {e.get("id", "") for e in entries if isinstance(e, dict)}


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def _normalise_supports_scheduling(raw_value: object) -> str:
    """Normalise the YAML-loaded value to a canonical lowercase string.

    YAML's `true`/`false` parses to Python bool; quoted strings come
    through as `str`. We render both to a single set of comparison
    strings so the MDB author doesn't have to remember to quote.
    """
    if raw_value is True:
        return "true"
    if raw_value is False:
        return "false"
    return str(raw_value or "").strip().lower()


def check_headers(errors: list[str], warnings: list[str], controllers: dict[str, dict]) -> None:
    """Check 1 + 2 cross-correlation: every header has set_schedule OR an MDB false."""
    for rel_path, mdb_id in CONTROLLER_HEADERS.items():
        header = REPO_ROOT / rel_path
        if not header.exists():
            errors.append(f"missing header: {rel_path} (MDB id={mdb_id})")
            continue
        text = _read(header)
        has_set_schedule = bool(SET_SCHEDULE_RE.search(text))
        mdb_entry = controllers.get(mdb_id, {})
        mdb_value = _normalise_supports_scheduling(mdb_entry.get("supports_scheduling"))
        is_false = mdb_value == "false"

        if not has_set_schedule and not is_false:
            errors.append(
                f"Rule #46 violation: {rel_path} has NO set_schedule() declaration "
                f"AND MDB.yaml::algorithms.{mdb_id}.supports_scheduling is not false "
                f"(got: {mdb_value!r}). Either implement "
                f"set_schedule(IGainScheduler const&) or declare "
                f"supports_scheduling: false with rationale."
            )
        elif has_set_schedule and not mdb_value and mdb_id not in MDB_OUTLIERS:
            warnings.append(
                f"Rule #46 advisory: {rel_path} has set_schedule() but "
                f"MDB.yaml::algorithms.{mdb_id} lacks `supports_scheduling` field. "
                f"Add it (true / declared_but_scalar / false / "
                f"classical_and_q_normalised) with rationale."
            )


def check_mdb_values(errors: list[str], controllers: dict[str, dict]) -> None:
    """Check 2: every MDB controller has a valid `supports_scheduling` value."""
    for cid, entry in controllers.items():
        if "supports_scheduling" not in entry:
            # Allowed only on rows that are not yet annotated; surface as
            # a warning by the cross-correlation check above.
            continue
        value = _normalise_supports_scheduling(entry["supports_scheduling"])
        if value not in VALID_SCHEDULING_VALUES:
            errors.append(
                f"MDB.yaml::algorithms.{cid}.supports_scheduling has "
                f"invalid value {value!r}. Expected one of "
                f"{sorted(VALID_SCHEDULING_VALUES)}."
            )


def check_mock_debt(
    warnings: list[str],
    controllers: dict[str, dict],
    debt_ids: set[str],
) -> None:
    """Check 3: every declared_but_scalar has a matching MOCK_DEBT entry."""
    for cid, entry in controllers.items():
        if _normalise_supports_scheduling(entry.get("supports_scheduling")) != "declared_but_scalar":
            continue
        # Map MDB id → MOCK_DEBT entry suffix. dynamic-inversion → indi
        # for the debt id (matches the controller's `name()` "dynamic-inversion"
        # but the MOCK_DEBT id pattern uses the short "indi" tag).
        suffix = {
            "dynamic-inversion": "indi",
            "sliding-mode-control": "smc",
            "adaptive": "adaptive-l1",
        }.get(cid, cid)
        expected_debt_id = f"controller-scheduling-{suffix}-wire-pending"
        if expected_debt_id not in debt_ids:
            warnings.append(
                f"Rule #46 advisory: MDB.yaml::algorithms.{cid} declares "
                f"`supports_scheduling: declared_but_scalar` but "
                f"MOCK_DEBT.yaml lacks entry {expected_debt_id!r}. Add it so "
                f"the partial wiring stays tracked (Rule #11)."
            )


# ---------------------------------------------------------------------------
# Check 4 — Python install path (J-GS.INDI-LMPC-WIRE)
# ---------------------------------------------------------------------------
# The founding gap (F-CPP-1/2/3): INDI + linear-MPC had a scheduler-aware C++
# `compute()` AND `MDB.yaml::supports_scheduling: true`, but the Python
# `gain_schedule_loader` had no builder for their kinds and
# `gnc_factories.build_autopilot_backend` never wrapped their `_CONTROL_TABLE`
# lambda in `_install_gain_schedule_if_available` — so a committed
# `gain_table.json` was silently dropped and the operator's heatmap was inert.
# Checks 1-3 verify the C++ header + MDB declaration + MOCK_DEBT tracking but
# NEVER read the Python install path, so the asymmetry passed the gate green.
# Check 4 closes that: a controller MDB-declared schedulable-to-the-tick
# (`true` / `classical_and_q_normalised`) MUST be (a) registered in the
# loader's `_BUILDERS` map AND (b) wrapped in `_install_gain_schedule_if_available`
# in its `_CONTROL_TABLE` lambda.

# `supports_scheduling` values that promise the schedule reaches a FLIGHT tick
# (so the full Python install path must exist). `declared_but_scalar` is the
# pending/stash state (Check 3 tracks its MOCK_DEBT); `false` is not schedulable.
INSTALL_REQUIRED_VALUES = {"true", "classical_and_q_normalised"}
INSTALL_CALL = "_install_gain_schedule_if_available"

_CONTROL_TABLE_KEY_RE = re.compile(r'^        "([a-z0-9-]+)":', re.MULTILINE)
_KIND_CONST_RE = re.compile(
    r'^([A-Z_]+_KIND)\s*:\s*Final\[str\]\s*=\s*"([^"]+)"', re.MULTILINE
)


def _control_table_slices(factories_src: str) -> dict[str, str]:
    """Split ``_CONTROL_TABLE`` into ``{controller_kind: lambda-body-text}``.

    Returns an empty dict if the table cannot be located (Check 4 then
    reports a structural error rather than silently passing).
    """
    start = factories_src.find("_CONTROL_TABLE: dict[str, Any] = {")
    if start == -1:
        return {}
    # The table closes at the first dedented `    }` after the opening brace.
    end = factories_src.find("\n    }", start)
    region = factories_src[start : end if end != -1 else len(factories_src)]
    keys = list(_CONTROL_TABLE_KEY_RE.finditer(region))
    slices: dict[str, str] = {}
    for i, m in enumerate(keys):
        body_end = keys[i + 1].start() if i + 1 < len(keys) else len(region)
        slices[m.group(1)] = region[m.start():body_end]
    return slices


def _loader_supported_kinds(loader_src: str) -> set[str]:
    """Return the controller-kind strings registered in the loader's
    ``_BUILDERS`` map (resolving the ``*_KIND`` constant indirection)."""
    const_value = {name: val for name, val in _KIND_CONST_RE.findall(loader_src)}
    b_start = loader_src.find("_BUILDERS: Final[dict[str, Any]] = {")
    if b_start == -1:
        return set()
    b_end = loader_src.find("\n}", b_start)
    builders_region = loader_src[b_start : b_end if b_end != -1 else len(loader_src)]
    return {
        val for name, val in const_value.items()
        if re.search(rf"^\s*{re.escape(name)}\s*:", builders_region, re.MULTILINE)
    }


def check_python_install_path(
    errors: list[str],
    controllers: dict[str, dict],
    factories_src: str,
    loader_src: str,
) -> None:
    """Check 4: every schedulable-to-the-tick controller is wired through the
    full Python install path (loader builder + factory install call)."""
    table = _control_table_slices(factories_src)
    if not table:
        errors.append(
            "Rule #46 Check 4: could not locate `_CONTROL_TABLE` in "
            f"{GNC_FACTORIES_PATH.name} — the factory dispatch structure "
            "changed; update check_scheduling_support.py."
        )
        return
    loader_kinds = _loader_supported_kinds(loader_src)
    for cid, entry in controllers.items():
        value = _normalise_supports_scheduling(entry.get("supports_scheduling"))
        if value not in INSTALL_REQUIRED_VALUES:
            continue
        if cid in MDB_OUTLIERS:
            # nonlinear-mpc / autothrottle dispatch outside `_CONTROL_TABLE`.
            continue
        # (a) loader builder registered for the kind.
        if cid not in loader_kinds:
            errors.append(
                f"Rule #46 Check 4: MDB.yaml::algorithms.{cid}."
                f"supports_scheduling={value!r} but {cid!r} is NOT registered "
                f"in gain_schedule_loader._BUILDERS — the loader cannot build "
                f"its scheduler, so the committed gain_table.json is silently "
                f"dropped (F-CPP regression). Add a builder + register it."
            )
        # (b) factory install call present in the controller's lambda.
        slice_text = table.get(cid)
        if slice_text is None:
            errors.append(
                f"Rule #46 Check 4: MDB.yaml::algorithms.{cid}."
                f"supports_scheduling={value!r} but no `_CONTROL_TABLE[{cid!r}]` "
                f"entry exists in {GNC_FACTORIES_PATH.name}."
            )
        elif INSTALL_CALL not in slice_text:
            errors.append(
                f"Rule #46 Check 4: _CONTROL_TABLE[{cid!r}] does NOT call "
                f"{INSTALL_CALL}() — a schedulable controller "
                f"(supports_scheduling={value!r}) whose factory lambda drops "
                f"the gain schedule (F-CPP-1/2/3 regression). Wrap the "
                f"controller construction in {INSTALL_CALL}(...)."
            )


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def main() -> int:
    blocking = "--check" in sys.argv
    report_only = "--report" in sys.argv

    errors: list[str] = []
    warnings: list[str] = []

    try:
        mdb = _load_yaml(MDB_PATH)
        mock_debt = (
            load_mock_debt(MOCK_DEBT_PATH, include_archive=True)
            if MOCK_DEBT_PATH.exists()
            else {}
        )
        factories_src = _read(GNC_FACTORIES_PATH)
        loader_src = _read(GAIN_SCHEDULE_LOADER_PATH)
    except RuntimeError as exc:
        print(f"[scheduling-support] FATAL: {exc}", file=sys.stderr)
        return 2

    controllers = _mdb_controllers(mdb)
    debt_ids = _mock_debt_ids(mock_debt)

    check_headers(errors, warnings, controllers)
    check_mdb_values(errors, controllers)
    check_mock_debt(warnings, controllers, debt_ids)
    check_python_install_path(errors, controllers, factories_src, loader_src)

    if errors:
        print("[scheduling-support] ERRORS:", file=sys.stderr)
        for e in errors:
            print(f"  ✗ {e}", file=sys.stderr)
    if warnings:
        print("[scheduling-support] ADVISORY:", file=sys.stderr)
        for w in warnings:
            print(f"  ⚠ {w}", file=sys.stderr)

    if not errors and not warnings:
        print(
            f"[scheduling-support] OK: {len(CONTROLLER_HEADERS)} controllers "
            f"checked, all consistent with Rule #46.",
            file=sys.stderr,
        )

    if report_only:
        return 0
    if blocking and errors:
        return 1
    # J-R-CTRL-1 closure: warnings are advisory only. The 5
    # declared_but_scalar controllers are tracked in MOCK_DEBT and the
    # gate flips to blocking once their wire-through sessions land.
    return 0 if not errors else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
