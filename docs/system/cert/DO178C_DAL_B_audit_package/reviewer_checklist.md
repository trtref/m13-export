# Reviewer checklist — DO-178C DAL-B audit package

> **Document ID**: `docs/system/cert/DO178C_DAL_B_audit_package/reviewer_checklist.md`
> **Version**: 0.1.0 (2026-05-17)
> **Audience**: External DO-178C DAL-B reviewer
> **Output**: A PGP-signed acknowledgement file dropped at `data/audit/reviewer_acks/<reviewer-id>_<artifact_id>.asc`

For every cert pack the reviewer receives, the following items are checked. The reviewer signs **only after every required row is "✅"**; any "❌" or "⚠" item requires written explanation in the reviewer's ack file.

The numbering matches the section prefixes in the bundle's `00_manifest.json`.

---

## §00 — Manifest sanity

- [ ] `00_manifest.json` declares `project`, `generated_at`, `commit_hash`, `standards`, and `counts`.
- [ ] Every entry in `sections[]` has a matching file in the bundle.
- [ ] Every section's `sha256` matches the actual file hash (re-compute as cross-check).
- [ ] If `signed_sections > 0`, every signed section appears in `99_signatures.json` with a valid Ed25519 signature over the section hash.

## §01 — PSAC

- [ ] `01_psac.md` declares the DAL claim, scope, out-of-scope, and verification approach.
- [ ] §3.2 scope covers every directory under `core_cpp/src/` that has SRs at DAL ≥ C.
- [ ] §3.4 Lifecycle Data refers to a session in `PENDING_PLAN.md` for every code area.
- [ ] §3.5 maps each DO-178C objective to a JIHAD artifact.
- [ ] §3.6 re-build recipe is followable; a fresh clone + this recipe produces identical hashes.

## §02 — SRS

- [ ] Every SR has a `dal`, `phase`, `verification`, and either `component` or `test_file` (or both).
- [ ] Every DAL-A and DAL-B SR has a non-empty `text`.
- [ ] No SR's `status` field is `deferred-*` for a DAL ≥ B SR without a documented re-open trigger.

## §03 — Traceability

- [ ] Every SR appears in `03_srs_traceability.yaml` with one of: `traced`, `test_missing`, `component_missing`, `orphan`.
- [ ] For every DAL ≥ B SR with status ≠ `traced`, there is a documented reason in `psac_scaffold.md` §3.5 OR `change_log.md`.
- [ ] `orphan_refs` (typo'd `@req` tags) is empty OR every entry is documented.

## §04 — V&V evidence (AIAA G-077)

- [ ] Every rocket scenario has all four evidence blocks present: `code_verification`, `solution_verification`, `validation`, `uncertainty_quantification`.
- [ ] No block has `status: deferred` for the project's primary scenarios without a documented reason.

## §05 — DO-178C mapping

- [ ] The DAL-A and DAL-B counts in the summary match the SRS by manual recount.
- [ ] Every DO-178C §6 objective has at least one SR mapped to it (or `n/a` with reason).

## §06 — Pyro chain MCDC

- [ ] `06_mcdc_pyro.yaml` declares 100 % line + 100 % branch on:
   - `core_cpp/src/safety/pyro_controller.cpp`
   - `core_cpp/src/safety/pyro_arming.cpp`
- [ ] The `last_verified` block matches the last `coverage_pyro_mcdc` CI run.
- [ ] §design_choices justifies any departures from a literal MCDC tool (e.g. switch → if-else flattening).
- [ ] The HTML drilldown at `16_coverage_pyro_html/` shows zero uncovered branches.

## §07 — Safety case

- [ ] The FMEA table covers the project's failure modes per `web/public/data/rocket_models/<id>/failure_matrix.yaml` (if present — the canonical SSOT after the 2026-05-19 cleanup; previously `data/rockets/<id>/failure_matrix.yaml`).
- [ ] The Fault Tree Analysis covers the top hazards declared in `08_hazard_log.yaml` (severity ≥ III).
- [ ] The Pc estimate is consistent with SR-SAF-001's quantitative bound.

## §08 — Hazard log (MIL-STD-882E)

- [ ] Every hazard has severity (I-IV), probability, RPN, mitigation, and a `verification` field.
- [ ] No hazard at severity ≥ II is in `verification: deferred` without a documented escalation path.

## §09 — Ground test plan

- [ ] Every phase gate in `09_ground_test_plan.md` §3-5 has acceptance bands tied to a numeric metric.
- [ ] The signature block §13 carries signatures for every gate the campaign has crossed.

## §10 — Anomaly playbook

- [ ] The RCA workflow's §4 contains all four required sections (5-Why, FTA, repro, mitigation).
- [ ] The keyword taxonomy in §7 is non-empty.

## §11 — Flight authority

- [ ] `11_flight_authority.md` declares the 5-of-5 chain (SR-OPS-001).
- [ ] Each role has a non-empty list of certifiable individuals (or `TBD` with date when known).

## §12 — Hardware builds audit

- [ ] Genesis row has `prev_hash` of 64 zero hex.
- [ ] Every row's `entry_hash` matches `sha256(canonical_json(content || prev_hash))`.
- [ ] No two rows have the same `entry_hash`.

## §13 — Manufacturing traveler audit

- Same checks as §12, applied to `data/audit/manufacturing_travelers.jsonl`.
- [ ] Every unit's chain starts with `action: receive` and ends with `atp_ship`, `quarantine`, or `scrap`.
- [ ] No row appears after a `scrap` event on the same unit (terminal-state immutability).

## §14 — Tests inventory

- [ ] Every DAL-B SR with `verification: test` has at least one test file listed.
- [ ] The total test count matches the README's reported number.

## §15 — Provenance

- [ ] Every vendored PX4 path declares the upstream commit it was forked from.
- [ ] Every adaptation has a one-paragraph rationale.

## §16 — Coverage HTML drilldown

- [ ] Page loads in a browser; every source file in the pinned list is reachable.
- [ ] Every reported branch is hit by at least one test (verifiable by clicking the line numbers in the HTML).

## §99 — Signatures

- [ ] Every signed section's signature is valid against the public key declared in §99.
- [ ] The Ed25519 public key matches the one published by the project at `data/keys/build_signing.pub` (manual cross-check).

---

## Reviewer ack template

After all rows are ✅, the reviewer commits an ack file:

```
data/audit/reviewer_acks/<reviewer-id>_<artifact_id>.asc
```

Format:

```
-----BEGIN PGP SIGNED MESSAGE-----
Hash: SHA256

Reviewer: <name> (<institution>)
Reviewer id: <opaque id from data/operators/roster.yaml>
Artifact id: <from 00_manifest.json>
Project: <from 00_manifest.json>
Generated at: <from 00_manifest.json>
DAL claim: B
Standards: DO-178C, MIL-STD-882E, AIAA-G-077-1998

I have reviewed this audit package per
docs/system/cert/DO178C_DAL_B_audit_package/reviewer_checklist.md
and find every required check ✅ unless noted below.

Notes (if any):
  - <free-form caveats>

-----BEGIN PGP SIGNATURE-----
...
-----END PGP SIGNATURE-----
```

The ack is the binding artifact. A pack without a reviewer ack is "draft".

---

## Change log

| Version | Date | Author | Change |
|---|---|---|---|
| 0.1.0 | 2026-05-17 | J-R2.10.7 (Wave C) | initial scaffold — 17 section checklists + PGP ack template |
