# JIHAD — Architecture Decision Records (ADR Index)

> **Purpose**: This directory carries the canonical record of every
> architectural decision the JIHAD project commits to. Each ADR is a
> standalone, self-contained file using the Michael Nygard format
> (Context → Options → Decision → Consequences → Implementation).
>
> **Authority**: An ADR becomes binding when its `## Status` line
> reads `ACCEPTED` AND the §Signature block carries the two named
> roles. Until then it is `PROPOSED` and can be revised. Once
> ACCEPTED, an ADR is immutable; superseding it requires a NEW ADR
> that explicitly references it via `Supersedes: R7-NNN`.
>
> **CI gate**: `py_glue/tests/test_adr_consistency.py` enforces the
> file naming (`R7-NNN-<slug>.md`), the section structure (Status /
> Context / Options / Decision / Rationale / Consequences /
> Implementation / Cross-references / Signature), and supersession
> integrity (every R7-NNN identifier in a status block resolves on disk).
>
> **Format reference**: <https://github.com/joelparkerhenderson/architecture-decision-record>
> (Michael Nygard's 2011 template, lightly adapted).
>
> **Updated**: 2026-05-18 (J-R7.0.2 initial — 4 ADRs).

---

## 1. ADR inventory

| ID | Title | Status | DAL | Owning session | Closes fissures |
|---|---|---|---|---|---|
| **R7-001** | Mission Bundle Format | SUPERSEDED by R7-005 | B | J-R7.2.5 | historical |
| **R7-002** | Target Profiles (mcu / linux / accelerated) | ACCEPTED | B | J-R7.4.1 | E, G |
| **R7-003** | Per-Mission Build Generation | SUPERSEDED by R7-005 | B | J-R7.2.1..3 | historical; resolver retained |
| **R7-004** | Stage 5 Lock-in Workflow | SUPERSEDED by R7-005 | B | J-R7.1.2 | design evidence only |
| **R7-005** | Authority-Separated Flight Packages | ACCEPTED | A/B | J-MISSION-AUTHORITY-SEPARATION | current authority |

---

## 2. Authoring conventions

### File naming

`R7-NNN-<short-slug>.md` where:

- `NNN` is a zero-padded three-digit sequence number (`001`, `002`, …)
- `<short-slug>` is kebab-case, ≤ 4 words, all lowercase

Examples (valid): `R7-001-mission-bundle.md`,
`R7-002-target-profiles.md`.

Examples (invalid): `r7-1-mission_bundle.md` (lowercase prefix +
underscore), `R7-005.md` (no slug).

### Section structure (enforced)

Every ADR file must contain — in order — these top-level headings:

1. `# ADR R7-NNN — <Title>`
2. `## Status` — one of `PROPOSED | ACCEPTED | SUPERSEDED | DEPRECATED`
3. `## Context` — what motivated the decision (3-5 sentences max)
4. `## Options Considered` — table of options with pros/cons
5. `## Decision` — the chosen option, one sentence + bold
6. `## Rationale` — bullet list of *why*
7. `## Consequences` — bullet list, split into Positive / Negative
8. `## Implementation` — file/module references + owning session
9. `## Cross-references` — links to fissures, SRs, plan rows
10. `## Signature` — table of sign-offs

A missing or reordered section will trip
`test_adr_consistency.py::test_section_structure`.

### Status discipline

| Status | Meaning | Can be edited? |
|---|---|---|
| `PROPOSED` | under review | yes |
| `ACCEPTED` | binding | NO — fix typos only |
| `SUPERSEDED` | replaced by a newer ADR | append-only; add `Supersedes:` line |
| `DEPRECATED` | no longer relevant | append-only; add `Deprecated by:` note |

### Versioning

ADRs are immutable once ACCEPTED. To change a decision, write a new
ADR that supersedes the old one:

```markdown
## Status
ACCEPTED (2027-03-12) — supersedes R7-003 (per-mission build, 2026-05-18)
```

And in the old ADR's status:

```markdown
## Status
SUPERSEDED (2027-03-12) by R7-014
```

---

## 3. How to read this directory

If you are…

| Reader | Start here |
|---|---|
| **DAL-B reviewer signing R7.0** | the 4 ADRs in inventory order — they cover every cross-cutting concern |
| **GNC tech lead starting a new R7 session** | the ADR referenced in the session's `Cross-references` |
| **PR reviewer** | run `pytest py_glue/tests/test_adr_consistency.py` — if green, the ADR set is structurally sound; then read the diffed ADR |
| **Range Safety Officer** | R7-005 — defines qualified packages, FlightRelease, and the independent GCS mission hand-off |

---

## 4. Cross-references

- **Authority boundary**: `../AUTHORITY_SEPARATION.md` — current design,
  flight-package, and ground-station ownership.
- **Plan rows**: `PENDING_PLAN.md` §P1a..P1f — the session graph
  the ADRs unblock.
- **SR coverage**: `../SRS.yaml` — every ADR cites the SR(s) that
  verify its decision in code/tests.
- **CI gate config**: `../CI_GATES.md` §4.4d — the consistency
  enforcement for this directory.
