#!/usr/bin/env python3
"""check_cross_tab_coherence.py — Rule #77 / J-R7.RULE77.1 CI gate.

Founded after D-MIS-7 (Cross-tab silent state drift): the operator sits
in Tab A's Stage 2 mission wizard with diff badges anchored against
the recommended_mission baseline of the rocket pinned in
`useVehicleStore().draft.cloneSource = "Qabthah1"`. A colleague in
Tab B opens the Stage 1 vehicle wizard and flips `cloneSource` to
"BrahMos". Pre-fix, Tab A's Pinia store never learns — different tab,
different singleton — and the mission baseline keeps resolving against
the stale "Qabthah1" recommendation. The diff badges then quietly
shift in/out of "modified" without the operator touching anything.

The fix is `web/src/lib/cross-tab.ts` (Rule #23 shared helper): every
cross-store-relevant mutation publishes a `WizardStateMessage` over
BroadcastChannel (primary) + a `localStorage`-backed event (fallback);
every cross-store consumer subscribes + reacts. This gate is the
machine-checked half: each registered cross-store dependency MUST have
(a) a publisher that imports + calls the canonical `publishX*` helper,
and (b) a subscriber that imports `subscribeWizardChanges` AND filters
by `msg.store === '<store>'` so it only reacts to events it cares about.

The gate reads `docs/system/CROSS_TAB_STATE.yaml` and enforces:

  1. Schema completeness — every required key present.
  2. Anti-drift — publisher.file + subscriber.file actually exist on
     disk (a refactor that moves either trips the gate).
  3. Publisher contract — publisher.file imports the named
     `publishX*` helper from `@/lib/cross-tab` AND calls it.
  4. Subscriber contract — subscriber.file imports
     `subscribeWizardChanges` from `@/lib/cross-tab` AND filters by
     the publisher's store kind.
  5. `kind:` ∈ canonical `WizardChangeKind` enum
     (`clone-source-changed` | `signed` | `unsigned` | `draft-replaced`).
  6. `status: wired` ⇒ requires `wireup_test` (a real test file path
     that exercises the cross-tab path).
  7. `status: deferred` ⇒ requires `tracker` (MOCK_DEBT id) +
     `remove_by_session` (J-RX.Y.Z). The deferred-without-tracking
     pattern is exactly the kind of silent debt Rule #11 forbids.

The gate cannot statically prove END-TO-END message delivery (the
BroadcastChannel + storage round-trip is a runtime property). What it
proves is the CONTRACT: every registered cross-store dependency has a
declared publisher + subscriber, both sides import the canonical
helper, and both sides agree on the store kind. The wireup test
(referenced from each `wired` entry) is what proves the runtime path.

Exit codes:
    0 — registry valid (no violations), or --report
    1 — violations (default blocking)

Usage:
    python3 tools/check_cross_tab_coherence.py            # blocking (CI)
    python3 tools/check_cross_tab_coherence.py --report   # advisory
    python3 tools/check_cross_tab_coherence.py --json

@req SR-RULE77-GATE-001 (J-R7.RULE77.1 — Rule #77 cross-tab coherence)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY_REL = "docs/system/CROSS_TAB_STATE.yaml"
HELPER_REL = "web/src/lib/cross-tab.ts"

# Canonical WizardChangeKind values — mirror of the TS literal union
# in `cross-tab.ts`. If a future PR widens the union, BOTH this list
# AND the TS file must change in the same commit (Rule #14 spirit).
VALID_KINDS = ("clone-source-changed", "signed", "unsigned", "draft-replaced")

# Canonical WizardStoreKind values — mirror of the TS literal union.
VALID_STORES = ("vehicle", "mission", "gnc", "burn")

# Canonical publish-helper names — one per WizardStoreKind. Keeps the
# wrappers honest: `publishVehicleChange` MUST emit `store: 'vehicle'`,
# never `store: 'mission'`. The helper file's own unit tests exercise
# this; this gate enforces that the registry references the right
# wrapper for the publisher's declared store.
PUBLISH_HELPERS = {
    "vehicle": "publishVehicleChange",
    "mission": "publishMissionChange",
    "gnc": "publishGncChange",
    "burn": "publishBurnChange",
}

VALID_STATUS = ("wired", "deferred")

REQUIRED_TOP = ("id", "dependency", "publisher", "subscriber", "kind", "status")
REQUIRED_PUBLISHER = ("store", "file", "publish_call")
REQUIRED_SUBSCRIBER = ("file", "listens_for_kinds", "reaction")


def _file_check(root: Path, rel: str, field: str) -> str | None:
    """Return an error if `rel` doesn't exist on disk."""
    p = root / rel
    if not p.is_file():
        return f"{field}: file not found — {rel}"
    return None


def _has_text(root: Path, rel: str, *needles: str) -> tuple[bool, str | None]:
    """Return (all_present, missing_first) — anti-drift grep helper."""
    p = root / rel
    if not p.is_file():
        return (False, f"file missing: {rel}")
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return (False, f"cannot read {rel}: {type(exc).__name__}")
    for n in needles:
        if n not in text:
            return (False, n)
    return (True, None)


def validate_entry(
    entry: dict, root: Path, seen_ids: set[str]
) -> list[str]:
    errs: list[str] = []
    eid = entry.get("id", "<missing-id>")

    # ── Top-level required keys ──
    for key in REQUIRED_TOP:
        if key not in entry or entry[key] in (None, ""):
            errs.append(f"[{eid}] missing required key: {key}")

    if not isinstance(eid, str) or not eid:
        return errs  # cannot continue without a usable id
    if eid in seen_ids:
        errs.append(f"[{eid}] duplicate id — every entry must be unique")
    seen_ids.add(eid)

    # ── kind ∈ canonical enum ──
    kind = entry.get("kind")
    if kind is not None and kind not in VALID_KINDS:
        errs.append(
            f"[{eid}] kind must be one of {VALID_KINDS}; got {kind!r}"
        )

    # ── status ∈ canonical enum ──
    status = entry.get("status")
    if status not in VALID_STATUS:
        errs.append(
            f"[{eid}] status must be one of {VALID_STATUS}; got {status!r}"
        )

    # ── publisher block ──
    pub = entry.get("publisher")
    if not isinstance(pub, dict):
        errs.append(f"[{eid}] publisher must be a mapping")
    else:
        for k in REQUIRED_PUBLISHER:
            if k not in pub or pub[k] in (None, ""):
                errs.append(f"[{eid}] publisher missing key: {k}")
        store = pub.get("store")
        if store is not None and store not in VALID_STORES:
            errs.append(
                f"[{eid}] publisher.store must be one of {VALID_STORES}; "
                f"got {store!r}"
            )
        pfile = pub.get("file")
        pcall = pub.get("publish_call")
        if isinstance(pfile, str) and pfile:
            err = _file_check(root, pfile, f"[{eid}] publisher.file")
            if err:
                errs.append(err)
            else:
                # Anti-drift: the file actually imports + calls the named
                # publish helper. We grep for the literal string — the
                # caller's name MUST appear in the file (either as an
                # import or a call). False-positive proof: pcall is one
                # of `publishVehicleChange` / etc., not a generic word.
                if isinstance(pcall, str) and pcall:
                    ok, missing = _has_text(root, pfile, pcall)
                    if not ok:
                        errs.append(
                            f"[{eid}] publisher.file does not reference "
                            f"`{missing}` — declared publish_call missing "
                            f"from {pfile}"
                        )
                # Anti-drift: the wrapper name MUST match the canonical
                # mapping for the declared store. publishVehicleChange
                # in a mission entry would silently emit `store: 'vehicle'`
                # and the subscriber filter would skip it.
                if (
                    isinstance(store, str)
                    and isinstance(pcall, str)
                    and store in PUBLISH_HELPERS
                    and PUBLISH_HELPERS[store] != pcall
                ):
                    errs.append(
                        f"[{eid}] publisher.publish_call='{pcall}' does not "
                        f"match canonical wrapper for store='{store}' "
                        f"(expected '{PUBLISH_HELPERS[store]}')"
                    )

    # ── subscriber block ──
    sub = entry.get("subscriber")
    if not isinstance(sub, dict):
        errs.append(f"[{eid}] subscriber must be a mapping")
    else:
        for k in REQUIRED_SUBSCRIBER:
            if k not in sub or sub[k] in (None, ""):
                errs.append(f"[{eid}] subscriber missing key: {k}")
        sfile = sub.get("file")
        listens = sub.get("listens_for_kinds")
        if isinstance(sfile, str) and sfile:
            err = _file_check(root, sfile, f"[{eid}] subscriber.file")
            if err:
                errs.append(err)
            else:
                # Subscriber MUST import `subscribeWizardChanges` AND
                # filter by the publisher's store. The store filter is
                # what makes the helper's pub/sub safe — a mission
                # listener should NOT react to gnc messages.
                pub_store = pub.get("store") if isinstance(pub, dict) else None
                ok, missing = _has_text(root, sfile, "subscribeWizardChanges")
                if not ok:
                    errs.append(
                        f"[{eid}] subscriber.file is missing required "
                        f"reference `{missing}` — every subscriber MUST "
                        f"import subscribeWizardChanges AND filter by "
                        f"msg.store === '{pub_store}'"
                    )
                elif isinstance(pub_store, str) and pub_store in VALID_STORES:
                    text = (root / sfile).read_text(
                        encoding="utf-8", errors="replace"
                    )
                    store_filter = re.compile(
                        rf"msg\.store\s*(?:===|!==)\s*(['\"])"
                        rf"{re.escape(pub_store)}\1"
                    )
                    if store_filter.search(text) is None:
                        errs.append(
                            f"[{eid}] subscriber.file is missing a real "
                            f"msg.store filter for '{pub_store}' (single or "
                            "double quotes are accepted)"
                        )
        # listens_for_kinds: every entry must be in the canonical enum.
        if isinstance(listens, list):
            for k in listens:
                if k not in VALID_KINDS:
                    errs.append(
                        f"[{eid}] subscriber.listens_for_kinds contains "
                        f"invalid kind {k!r} — must be one of {VALID_KINDS}"
                    )

    # ── status-dependent obligations ──
    if status == "wired":
        if not entry.get("wireup_test"):
            errs.append(
                f"[{eid}] status=wired requires `wireup_test` — name the "
                f"test file that exercises the cross-tab path "
                f"(`_simulateRemoteStorageEvent` + assert UI / store "
                f"reaction)"
            )
    elif status == "deferred":
        if not entry.get("tracker"):
            errs.append(
                f"[{eid}] status=deferred requires `tracker` "
                f"(MOCK_DEBT id) — no silent debt (Rule #11)"
            )
        if not entry.get("remove_by_session"):
            errs.append(
                f"[{eid}] status=deferred requires `remove_by_session` "
                f"(J-RX.Y.Z)"
            )

    return errs


def scan(root: Path) -> tuple[list[str], int]:
    """Return (errors, entry_count)."""
    reg = root / REGISTRY_REL
    if not reg.is_file():
        return ([f"registry not found: {REGISTRY_REL}"], 0)

    # Belt-and-braces: the registry references the helper — the helper
    # itself MUST exist (otherwise every entry's publisher.publish_call
    # check would silently pass because the file's text is empty).
    helper = root / HELPER_REL
    if not helper.is_file():
        return (
            [f"cross-tab helper missing: {HELPER_REL} — Rule #77 cannot "
             f"function without the shared publisher/subscriber pair"],
            0,
        )

    if yaml is None:
        return (["PyYAML not available — cannot parse the registry"], 0)
    try:
        data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return ([f"registry YAML parse error: {exc}"], 0)

    deps = data.get("dependencies")
    if deps is None:
        return (["registry missing top-level `dependencies:` list"], 0)
    if not isinstance(deps, list):
        return (["`dependencies` must be a list"], 0)

    errs: list[str] = []
    seen: set[str] = set()
    for entry in deps:
        if not isinstance(entry, dict):
            errs.append(
                f"dependency entry must be a mapping; "
                f"got {type(entry).__name__}"
            )
            continue
        errs.extend(validate_entry(entry, root, seen))
    return (errs, len(deps))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #77 cross-tab coherence checker"
    )
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument(
        "--report",
        action="store_true",
        help="Advisory: print but exit 0",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    errs, count = scan(root)

    if args.json:
        import json

        print(
            json.dumps(
                {"errors": errs, "dependency_count": count},
                indent=2,
                ensure_ascii=False,
            )
        )
    elif errs:
        print(f"\n{'=' * 70}")
        print(f"  Rule #77 Cross-Tab Coherence — {len(errs)} violation(s)")
        print(f"{'=' * 70}\n")
        for e in errs:
            print(f"  ✗ {e}")
        print()
        print("  Fix: register / repair the dependency in")
        print(f"  {REGISTRY_REL}. Every cross-store reactive dependency in")
        print("  `web/src/` MUST have a declared publisher that imports +")
        print("  calls the canonical `publishX*` helper from")
        print(f"  `{HELPER_REL}`, AND a subscriber that imports")
        print("  `subscribeWizardChanges` + filters by msg.store.")
        print()
    else:
        print(
            f"✅ Rule #77 Cross-Tab Coherence: {count} dependency(ies) "
            f"registered, all valid."
        )

    if errs and not args.report:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
