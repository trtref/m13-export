"""Pre-Launch Checklist canonical schema (J-17.1).

Server-authoritative 22-item checklist that the GCS Pre-Flight view
consumes via :func:`GET /api/gcs/checklist/items`. Centralising the
list in the backend gives us four invariants we rely on later:

  1. **Auditability** — every "go" decision is pinned against a
     numbered schema version. A flight signed against ``v1`` cannot be
     silently retro-graded to ``v2`` after a schema change.
  2. **Validation** — the FastAPI ``update_checklist`` endpoint can
     reject unknown ``item`` ids before they pollute the registry.
  3. **Auto-promote correctness** — the registry can only flip a
     flight from ``created → ready`` when *every* required item is
     green, not just whatever subset the operator happened to touch
     (the legacy behaviour, which let a single green item promote a
     flight as long as nothing else had been added).
  4. **UI/backend agreement** — the Vue view fetches the list rather
     than hard-coding it, so adding/renaming items doesn't require a
     frontend rebuild + an out-of-band schema doc.

The four categories (vehicle / mission / avionics / range) match the
DESIGN_VISION §10.1.4 grouping. ``criticality`` is the lever for any
future "advisory" items that should appear in the UI but not block
ARM — today every item is ``"go"`` (DAL-B equivalent), but the field
is in place so DAL-D advisories can plug in without a schema bump.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, FrozenSet, List, Optional, Tuple

# Bumping this string is the *only* way to alter the canonical list
# downstream — every audit row carries it so post-flight verification
# can pin which version the operator was checking against.
CHECKLIST_VERSION = "preflight.checklist.v1"

VALID_CATEGORIES = ("vehicle", "mission", "avionics", "range")
VALID_CRITICALITIES = ("go", "advisory")


@dataclass(frozen=True)
class ChecklistItemSpec:
    """One row of the canonical preflight schema.

    ``id`` is a short ASCII slug stable across sessions. ``label`` +
    ``detail`` are English-only today; the UI runs them through ``t()``
    only as fallbacks so missing translations degrade to readable text
    rather than the raw key.

    J-CAR Phase 4 (2026-06-27): ``auto_promote`` marks items that the
    operator CANNOT flip to ``green`` manually — only a verified
    automated probe (e.g. ``cal_load_result`` frame) can promote them.
    The operator CAN still override to ``red`` / ``yellow`` (worse
    state is always allowed); only the promotion to ``green`` is
    gated.
    """

    id: str
    label: str
    detail: str
    category: str
    criticality: str = "go"
    auto_promote: Optional[str] = None  # J-CAR Phase 4 — receipt topic name (e.g. "cal_load_result")

    def __post_init__(self) -> None:
        # Defensive — these get caught at module load (see below) so
        # any drift fails the import, not silently at runtime.
        if self.category not in VALID_CATEGORIES:
            raise ValueError(
                f"checklist item {self.id!r}: category {self.category!r} not in "
                f"{VALID_CATEGORIES!r}"
            )
        if self.criticality not in VALID_CRITICALITIES:
            raise ValueError(
                f"checklist item {self.id!r}: criticality {self.criticality!r} not in "
                f"{VALID_CRITICALITIES!r}"
            )


# ─── The canonical 22-item list ──────────────────────────────────────────────
# Order is *the* presentation order in the UI — operators read top-down,
# stage-by-stage. Don't reorder casually; flights signed against an old
# version reference these positions.

_ITEMS_VEHICLE: Tuple[ChecklistItemSpec, ...] = (
    ChecklistItemSpec(
        id="V01",
        label="Visual airframe inspection",
        detail="Hull, fins, nozzle, centring lugs — no cracks, scoring, or "
               "loose fasteners.",
        category="vehicle",
    ),
    ChecklistItemSpec(
        id="V02",
        label="Mass properties confirmed",
        detail="Wet + dry mass weighed within ±0.5 % of vehicle.massProperties.",
        category="vehicle",
    ),
    ChecklistItemSpec(
        id="V03",
        label="Centre-of-gravity check",
        detail="Measured CG within ±5 mm of design CG (string-balance).",
        category="vehicle",
    ),
    ChecklistItemSpec(
        id="V04",
        label="Fasteners + safety wire",
        detail="All structural fasteners torqued to spec; safety-wired where "
               "the design calls for it.",
        category="vehicle",
    ),
    ChecklistItemSpec(
        id="V05",
        label="Propellant + motor seal",
        detail="Motor case seal verified, no propellant leaks, igniter "
               "wired but disconnected at this stage.",
        category="vehicle",
    ),
)

_ITEMS_MISSION: Tuple[ChecklistItemSpec, ...] = (
    ChecklistItemSpec(
        id="M01",
        label="Mission profile uploaded",
        detail="Trajectory, waypoints, preflight limits, and monitoring geofence written to FC and "
               "cross-checked against the signed mission file.",
        category="mission",
    ),
    ChecklistItemSpec(
        id="M02",
        label="Flight certificate signed",
        detail="Two-person Ed25519 flight certificate present + verified "
               "against the burn manifest.",
        category="mission",
    ),
    ChecklistItemSpec(
        id="M03",
        label="Firmware burn verified",
        detail="Firmware flashed, manifest hash matches the signed cert, "
               "FC reports the expected build id at boot.",
        category="mission",
    ),
    ChecklistItemSpec(
        id="M04",
        label="Geofence loaded",
        detail="Soft + hard geofence written to FC; envelope visualised on "
               "the range map and acknowledged by the range officer.",
        category="mission",
    ),
    ChecklistItemSpec(
        id="M05",
        label="Violation criteria reviewed",
        detail="Geofence + fault thresholds reviewed as diagnostic and "
               "qualification criteria; no post-launch stop authority is "
               "implied.",
        category="mission",
    ),
)

_ITEMS_AVIONICS: Tuple[ChecklistItemSpec, ...] = (
    ChecklistItemSpec(
        id="A01",
        label="Avionics power-on",
        detail="Avionics powered on within the last 10 min; boot log clean.",
        category="avionics",
    ),
    ChecklistItemSpec(
        id="A02",
        label="POST + BIT clean",
        detail="Power-on self-test + built-in test report all subsystems "
               "nominal; no degraded sensors.",
        category="avionics",
    ),
    ChecklistItemSpec(
        id="A03",
        label="IMU calibration current",
        detail="IMU bias-calibration timestamp < 24 h old; gyro bias "
               "reported within operational limits.",
        category="avionics",
        # J-CAR Phase 4 (2026-06-27) — auto-promote on cal_load_result.
        # The operator CANNOT flip this to green manually; only a
        # verified CAL receipt with status=Ok promotes it.
        auto_promote="cal_load_result",
    ),
    ChecklistItemSpec(
        id="A04",
        label="Magnetometer calibration",
        detail="Magnetometer hard/soft-iron calibration valid for the "
               "current launch site (declination + inclination).",
        category="avionics",
    ),
    ChecklistItemSpec(
        id="A05",
        label="GPS lock + almanac",
        detail="≥ 8 satellites, HDOP < 2.0, almanac fresh (< 2 weeks); "
               "cold-start fallback path verified.",
        category="avionics",
    ),
    ChecklistItemSpec(
        id="A06",
        label="Battery state",
        detail="Cells > 4.05 V, balanced within 30 mV; current draw within "
               "the published BIT spec.",
        category="avionics",
    ),
)

_ITEMS_RANGE: Tuple[ChecklistItemSpec, ...] = (
    ChecklistItemSpec(
        id="R01",
        label="Range officer briefed",
        detail="Range officer has the flight card, knows the pre-launch hold/cancel plan, "
               "and has confirmed clear ground.",
        category="range",
    ),
    ChecklistItemSpec(
        id="R02",
        label="Airspace deconflicted",
        detail="NOTAM active for the planned envelope; no civilian air "
               "traffic within 10 nm.",
        category="range",
    ),
    ChecklistItemSpec(
        id="R03",
        label="Weather window",
        detail="Wind < 8 m/s at pad and aloft, visibility > 5 km, no "
               "active wind-shear advisory.",
        category="range",
    ),
    ChecklistItemSpec(
        id="R04",
        label="Telemetry link",
        detail="Bidirectional radio link verified; RSSI > −85 dBm, "
               "round-trip latency < 200 ms.",
        category="range",
    ),
    ChecklistItemSpec(
        id="R05",
        label="Backup link verified",
        detail="Secondary (or RDF beacon) link tested independently of "
               "the primary.",
        category="range",
    ),
    ChecklistItemSpec(
        id="R06",
        label="Recording started",
        detail="Onboard black-box + ground telemetry recording armed; "
               "video/audio capture rolling.",
        category="range",
    ),
)


# Public canonical list — flatten in category order so the UI doesn't
# need to re-sort. ``CHECKLIST_ITEMS`` is intentionally a tuple to
# discourage mutation; copy out via ``list(CHECKLIST_ITEMS)`` if you
# really need to.
CHECKLIST_ITEMS: Tuple[ChecklistItemSpec, ...] = (
    *_ITEMS_VEHICLE,
    *_ITEMS_MISSION,
    *_ITEMS_AVIONICS,
    *_ITEMS_RANGE,
)

# Sanity guard — fails the import if the schema drifts away from the
# documented "22 items". Catching this at import time means a single
# integration test (or even a `python -c "from m13_py.server import
# preflight_checklist"`) will refuse to load a broken schema.
assert len(CHECKLIST_ITEMS) == 22, (
    f"preflight schema must have exactly 22 items, got {len(CHECKLIST_ITEMS)}"
)
assert len({i.id for i in CHECKLIST_ITEMS}) == 22, "duplicate ids in schema"


# Convenience accessors --------------------------------------------------
CHECKLIST_IDS: FrozenSet[str] = frozenset(item.id for item in CHECKLIST_ITEMS)


def is_canonical_item(item_id: str) -> bool:
    """``True`` iff ``item_id`` is part of the current canonical schema."""
    return item_id in CHECKLIST_IDS


# J-CAR Phase 4 (2026-06-27) — lookup for auto_promote enforcement.
_ITEM_MAP: Dict[str, ChecklistItemSpec] = {item.id: item for item in CHECKLIST_ITEMS}


def get_spec(item_id: str) -> Optional[ChecklistItemSpec]:
    """Return the spec for ``item_id``, or ``None`` if not canonical."""
    return _ITEM_MAP.get(item_id)


def required_for_arm() -> FrozenSet[str]:
    """Item ids that must be ``green`` before a flight may auto-promote
    to ``ready``. Today every ``criticality="go"`` item; advisory items
    (none yet) would be excluded so they never block the gate."""
    return frozenset(i.id for i in CHECKLIST_ITEMS if i.criticality == "go")


def categories() -> Dict[str, List[Dict[str, str]]]:
    """Items grouped by category for UI rendering. Returns plain dicts
    so the result is JSON-serialisable straight off the wire."""
    out: Dict[str, List[Dict[str, str]]] = {c: [] for c in VALID_CATEGORIES}
    for item in CHECKLIST_ITEMS:
        out[item.category].append(asdict(item))
    return out


def schema_payload() -> Dict[str, object]:
    """The exact body served by ``GET /api/gcs/checklist/items``.

    Surfaced from a single function so tests can assert the shape
    without spinning up the FastAPI app — and so future versions can
    add metadata fields (e.g. ``effective_from``, ``hash``) without
    touching the router.
    """
    return {
        "version": CHECKLIST_VERSION,
        "totalItems": len(CHECKLIST_ITEMS),
        "categories": list(VALID_CATEGORIES),
        "items": [asdict(item) for item in CHECKLIST_ITEMS],
    }
