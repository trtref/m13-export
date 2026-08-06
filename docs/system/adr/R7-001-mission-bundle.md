# ADR R7-001 — Mission Bundle Format

## Status

SUPERSEDED (2026-08-05) by R7-005. This file is historical rationale only;
none of its paths or formats are live.

## Context

A complete JIHAD mission spans eight wizard stages: rocket spec,
mission profile, environment, GNC backend selection, lock-in,
verify/validate, ground checklist, and burn. The Stage 8 burn
produces a flight-binary that the Range Safety Officer (RSO) must
audit before launch. **Today there is no single artifact that
captures "the rocket × the mission × the algorithms × the binary"
as one signed, immutable record.**

Without that artifact:

- The RSO cannot answer "what is this binary?" from a single file.
- A post-flight investigation cannot reproduce the exact mission
  state (algorithm versions, parameter values, hardware target).
- Fissures C (no Lock-in), D (mock burn), F (duplicate endpoints)
  all hinge on a missing record format.

## Options Considered

| ID | Option | Pros | Cons |
|---|---|---|---|
| A | Single fat JSON (everything inline) | trivially loadable; offline-friendly | breaks at multi-MB binaries; no chunked verification |
| **B** | tarball (`.tar.zst`) + top-level `manifest.yaml` | standard tooling (`tar`, `zstd`); chunked SHA-256 per file; small manifest = quick audit; embedded binaries fine | requires extraction to use |
| C | OCI / Docker image | reusable container ecosystem | RSO bench has no container runtime; massive overhead for a 2-MB firmware |
| D | Database row (Postgres) | queryable; transactional | requires DB at RSO bench; not offline; foreign key explosion |
| E | Mercurial / Git bundle | full provenance | git unfamiliar to RSOs; binary bloat |

## Decision

**(B) — tarball `.tar.zst` archive with a top-level `manifest.yaml`,
signed end-to-end with Ed25519.**

```
mission_bundle_<rocket_id>_<mission_id>_<utc_ts>.tar.zst
├── manifest.yaml             # canonical metadata (declared schema)
├── manifest.yaml.sig         # detached Ed25519 signature
├── rocket/
│   ├── rocket_properties.yaml
│   ├── aero_coeffs.csv
│   └── thrust_curve.csv
├── mission/
│   └── mission_file.yaml     # the Stage 5 Lock-in artifact (R7-004)
├── algorithms/
│   ├── control.deps.yaml
│   ├── nav.deps.yaml
│   └── ...                   # one .deps.yaml per selected backend (R7-003)
├── firmware/
│   ├── jihad_flight.bin      # the burn artifact
│   ├── jihad_flight.elf      # symbols (RSO archives, not flashed)
│   └── build_manifest.yaml   # which .cpp went in, which were excluded
└── audit/
    └── chain.jsonl           # the audit rows from Stage 5 + Stage 8
```

## Rationale

- **Single-file hand-off**: the RSO receives one file. The bundle
  hash is the only thing they need to record.
- **Offline-friendly**: `tar xf bundle.tar.zst && less manifest.yaml`
  works on any UNIX bench. No Docker, no DB, no Git.
- **Tamper-evident**: `manifest.yaml.sig` covers the canonical hash
  of the manifest, which in turn pins SHA-256s of every file in the
  archive (`files: [{path, sha256, bytes}]`). Any byte flip is
  detected.
- **Replay-friendly**: a post-flight investigator extracts the
  bundle, points `tools/simulator.py` at `rocket/` + `mission/`, and
  replays the mission deterministically.
- **Standard tooling**: `tar` + `zstd` ship with every Linux
  distribution and macOS Big Sur+. No custom unpacker needed.
- **Compression**: zstd at level 19 gives ~3× compression on
  textual YAML + ~1.05× on binary firmware (close to incompressible),
  averaging ~2× total. Acceptable RSO download size.

## Consequences

**Positive**:

- One artifact replaces the current "ten files, three audit rows,
  no record" state.
- Range coordinators learn one format (mirrored by the burn-cert
  ICAO line in R7-004).
- Per-mission build (R7-003) consumes the bundle's `algorithms/`
  directory directly — no shared mutable state.
- DAL-A audit chain (`audit/chain.jsonl`) ships *with* the binary,
  not alongside it.

**Negative**:

- Bundles can grow to ~10 MB with full aero coefficient grids
  embedded. We pay this once per launch.
- Modifying any field in the bundle invalidates the signature —
  intentional, but irritating for "I just want to add a tag" cases.
  Mitigation: amend by repackaging, never in-place.
- `tar` ordering must be deterministic for byte-exact reproducibility.
  The `pack_mission_bundle.py` tool will sort entries explicitly
  and use `mtime=0` to defeat timestamp drift.

## Implementation

| Artifact | Location | Owning session |
|---|---|---|
| `pack_mission_bundle.py` | `tools/pack_mission_bundle.py` | **J-R7.2.5** |
| `manifest.yaml` Pydantic schema | `shared/schemas/mission_bundle.json` | J-R7.2.5 |
| Server endpoint to issue bundle | `POST /api/simulationScenarios/{id}/bundle` | J-R7.2.4 |
| Bundle replay tool | `tools/replay_mission_bundle.py` | post-R7 |
| Format reference doc | `docs/system/MISSION_BUNDLE_FORMAT.md` | J-R7.2.5 |

## Cross-references

- **Fissures closed**: provides the format that downstream sessions
  use to close Fissures **C** (Lock-in produces a MissionFile that
  lands in `mission/`), **D** (de-mock burn produces a firmware
  binary that lands in `firmware/`), and **F** (unified build
  endpoint emits the bundle as its response payload).
- **Related ADRs**: R7-003 (per-mission build manifests live in
  `algorithms/`), R7-004 (Lock-in emits the `mission/` payload).
- **SRs**: SR-MB-001 (manifest schema), SR-MB-002 (Ed25519 signing),
  SR-MB-003 (replay round-trip).
- **Plan rows**: `PENDING_PLAN.md` §P1e (J-R7.2.5 row).

## Signature

| Role | Name | Ed25519 fingerprint | Date | Audit row ID |
|---|---|---|---|---|
| **GNC technical lead** | _pending_ | _pending_ | — | — |
| **DAL-B reviewer** | _pending_ | _pending_ | — | — |
