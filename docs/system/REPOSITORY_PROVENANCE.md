# Repository provenance and historical limits

> Verified on 2026-07-31 against branch `main`.

## Git evidence available here

- The root reachable from `main` is commit
  `ce2242eb00d679598dba4f53df8bf9a929c74ee9`, authored on
  2026-06-12T12:45:21-04:00 with subject `Initial project upload`.
- At verification time `main` contained 137 reachable commits, of which 125
  were on the first-parent chain. These counts are observations, not frozen
  invariants; later commits will increase them.
- No commit or object reachable from `main` establishes the repository state
  before 2026-06-12. Dates and completion claims from May that survive in
  plans or ledgers are imported historical records, not Git-reconstructible
  evidence in this clone.

Reproduce the boundary with:

```bash
git rev-list --max-parents=0 main
git log --reverse --format='%H %aI %s' main | head -n 1
git rev-list --count main
git rev-list --first-parent --count main
```

## Missing historical artifact

`LAUNCH_PLATFORM_PLAN.md`, described by older documents as a 1,358-line
master plan frozen on 2026-05-24, is absent from the worktree, reachable Git
history, repository siblings under `/home/yoga/FULL`, and the supplied audit
attachments. Its original bytes and hash therefore cannot be recovered or
truthfully recreated from the material available here.

The surviving authorities are:

- `docs/system/LAUNCHER_TAXONOMY.md` for the launcher model contract;
- `docs/system/LAUNCHER_R7_21_CLOSURE.md` for closure evidence;
- `docs/system/LAUNCHER_TEST_MATRIX.yaml` for the coverage inventory;
- `COMPLETED_PLAN.md` for the imported high-level historical ledger.

Any future recovery of the original plan must preserve its original bytes,
record a cryptographic hash and source, and update this disposition. Until
then, the missing plan must not be cited as an inspectable repository
artifact or used as certification evidence.
