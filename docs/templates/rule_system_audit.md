# Rule #58 Schema-v3 Audit Template

Use this as a scaffold for a new entry at the **front** of
`docs/system/RULE_SYSTEM_AUDIT.yaml`. Do not copy an old prose-only entry.
Run both gates before closure:

```bash
python3 tools/check_rule_system_audit_freshness.py --check
python3 tools/check_rule_system_audit_outcomes.py --check
```

The reviewer block records attribution; it does not authenticate identity.
Every resolved finding needs a session explicitly indexed as
`CLOSED/COMPLETE` plus independent `gate` and `test` evidence. Merely naming
an in-progress session is rejected. Every open finding receives the exact
deadline computed from the audit date:
critical +7 days, high +30, medium +60, low +90. Critical/high open findings
block releases and signed cert packs.

```yaml
- audit_schema_version: 3
  audit_id: AUD-YYYY-MM-DD-SHORT-SCOPE
  audit_date: YYYY-MM-DD
  trigger: monthly  # monthly | user_deep_inspection | release_gate
  scope: |
    Concrete question, surfaces, and limits of this audit.
  sessions_analyzed: 1
  scope_evidence:
    - path/to/surface-a
    - path/to/surface-b
    - path/to/test-or-runtime-evidence
  reviewer:
    attribution: user_directive  # user_directive | named_reviewer
    actor_id: replace-me
    reviewed_at: YYYY-MM-DDTHH:MM:SSZ
    evidence_path: PENDING_PLAN.md
  findings_count: 1
  findings_by_bucket:
    structural: 0
    semantic: 0
    workflow: 1
    other: 0
  findings:
    - id: F58-UNIQUE-ID
      bucket: workflow
      severity: high
      summary: Concrete defect and why prior gates missed it.
      status: open
      owner: accountable-owner
      tracking: J-TRACKING-SESSION
      due_date: YYYY-MM-DD  # audit_date + fixed severity SLA
  clusters: []
  rules_proposed: []
  rules_implemented: 0
  completion_session: J-CURRENT-SESSION
  next_audit_due: YYYY-MM-DD
  release_questions:
    answered_by: attributed-reviewer
    answered_at: YYYY-MM-DDTHH:MM:SSZ
    q1_what_might_lie: |
      At least 100 characters naming a specific path::symbol or surface.
    q2_what_adversary_exploits: |
      At least 100 characters naming a concrete bypass and affected surface.
    q3_what_inspector_assumes: |
      At least 100 characters naming a standard and a missing practice.
```

For a resolved finding replace `status: open` with:

```yaml
status: resolved
resolution:
  session: J-CURRENT-OR-ARCHIVED-SESSION
  resolved_at: YYYY-MM-DD
  evidence:
    - {kind: gate, path: tools/check_example.py}
    - {kind: test, path: tools/tests/test_check_example.py}
```

If the finding was opened by an older immutable audit, repeat the same
finding `id`, bucket, severity, owner, tracking, and original due date in the
new audit with `status: resolved` plus the resolution block. The gate permits
only `open → resolved/accepted_risk` and `accepted_risk → resolved`; reopening
or changing identity fields is blocked.

When any bucket contains three or more findings, `clusters` must cover them
with `new_rule`, `strengthen_existing_rule`, or a well-supported
`no_common_pattern` disposition. The gate rejects a missing disposition.
