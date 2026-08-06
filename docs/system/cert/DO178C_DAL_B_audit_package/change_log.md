# Audit package change log

> **Document ID**: `docs/system/cert/DO178C_DAL_B_audit_package/change_log.md`
> **Audience**: anyone editing the scaffolds in this directory.
> **Rule**: every PR that touches **anything** under this directory adds a row below.

The cert generator copies the under-git scaffolds (`README.md`, `psac_scaffold.md`, `reviewer_checklist.md`) into the generated bundle verbatim. The reviewer reads the bundle's copy; this change log lets the reviewer see what changed between two bundles built from different commits.

---

## Entries (newest first)

| Date | Commit | Author | Change |
|---|---|---|---|
| 2026-05-17 | (post-Wave C) | J-R2.10.7 | Initial scaffold authored as part of R2.8 Wave C documentation. Three files in this directory: `README.md` (reviewer map), `psac_scaffold.md` (DO-178C §11.1 Plan), `reviewer_checklist.md` (per-section sign-off list). Cross-references at least one component for every DO-178C §6 + §11 objective covered by the JIHAD DAL-B claim. |

---

## How to add a row

1. Make the edit in a PR.
2. Run `git rev-parse --short HEAD` after merging; that's the commit hash.
3. Add a row above the existing rows with the date, commit, author session id (`J-R2.X.Y`), and a one-line summary.
4. The PR-check CI re-runs `python3 tools/build_traceability_matrix.py --strict` to ensure no DAL-B SR has dropped from `traced` status.
