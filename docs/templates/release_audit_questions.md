# Rule #58 Release-Mode Audit — 3-Question Template

> Founded **2026-06-05** by **J-R7.RULE58.RELEASE-QUESTIONS**. This template is the canonical scaffold for the `release_questions:` block every audit entry in `docs/system/RULE_SYSTEM_AUDIT.yaml` must carry before any release tag (`J-RX.Y.0`) or cert-pack release.

## How this template fits Rule #58

Rule #58 founded in 2026-06-04 forces a periodic (≥ monthly) rule-system audit. Rule #65 (2026-06-05) added a CI gate that blocks builds when the registry goes stale. **The 30-day cadence is necessary but NOT sufficient** — it catches structural drift (orphan gates, broken schemas) but not:

- **doctrinal lies** (a `pre-hardware software gate` header on a page whose `canSign` accepts 0/4 suites passing)
- **adversarial workflows** (an actor with a bearer token POSTing `/api/approvals` with `stageId="verify"` and getting an audit row that says "verify approved" without running a single suite)
- **industry-gap blind spots** (claiming `Verify` PASS when the pipeline implements ~5–10 % of DO-178C Level A requirements)

The 3-question block is one **structural prompt** for the doctrinal review.
The gate (`tools/check_rule_system_audit_freshness.py --release-mode`) does
not judge answer quality or authenticate an author; it enforces specificity
(length ≥ 100 chars + surface citation + non-automation attribution). Schema
v3 outcomes are enforced separately by
`tools/check_rule_system_audit_outcomes.py --release-mode`.

---

## Schema

Add this block to the most-recent entry in `docs/system/RULE_SYSTEM_AUDIT.yaml` before tagging a release:

```yaml
- audit_date: <YYYY-MM-DD>
  # ... existing audit fields ...
  release_questions:
    answered_by: <reviewer-handle>          # NOT 'system'/'auto'/'bot'/'ci'
    answered_at: <YYYY-MM-DDTHH:MM:SSZ>     # ISO-8601 with offset
    q1_what_might_lie: |                    # ≥ 100 chars + surface citation
      Free-form answer naming a specific surface (file::symbol or
      page path) where a label / counter / badge / header text might
      not match runtime behaviour. Example:
      "Stage 5 Verify wizard: suite name `property-based` in
      `web/src/types/verify.ts::VERIFY_PAGES[0]` implies Hypothesis-
      style coverage; implementation at
      `py_glue/m13_py/server/verify.py::_suite_property` runs ONE
      hardcoded preset for 6 seconds."
    q2_what_adversary_exploits: |           # ≥ 100 chars + attack pattern
      Free-form answer describing a concrete attack pattern (HTTP
      bypass, curl, env override, localStorage edit, replay).
      Example:
      "`POST /api/approvals` with `stageId='verify'` accepts any
      non-empty assertion string. `submit_approval` in
      `py_glue/m13_py/server/approvals.py:396` only checks
      `if body.stageId == 'simulate'` — verify falls through to
      `append_internal(action='approve')` with zero verify_job
      validation. Attacker fabricates audit row trivially."
    q3_what_inspector_assumes: |            # ≥ 100 chars + standard ref
      Free-form answer comparing the pipeline against a named
      industry standard (DO-178C, MIL-STD-882E, DO-254, ARP4754A).
      Names the missing practice. Example:
      "DO-178C Level A §6.4.4.2 expects MC/DC coverage ≥ 90 %; JIHAD
      measures 0 % at sign time. The property suite is ~0.001 %
      MC/DC. Mutation testing (DO-178C §6.4.5 supplement) and model
      checking (TLA+/NuSMV) are absent. Pipeline implements ~5-10 %
      of Level A verification content."
```

---

## The 3 questions, in detail

### Q1 — «ما الَّذي قَد يَكذِب هُنا؟»

> What might lie here — a name, title, counter, badge, header, label?

**The hunting frame**: walk the operator-facing surfaces this release touches. For each label/counter/badge/header, ask:

1. Does the **name** match what the **code does**? (Rule #56 visual-label cross-check)
2. Does a **counter** come from a real measurement, or is it fabricated from a boolean? (Rule #36 output provenance — extended)
3. Does a **header text** make a promise the runtime gate enforces? (Rule #50 workflow-gate content + this rule's structural enforcement)

**What counts as a valid answer**:

- A specific `file::symbol` or `Page X.Y` citation
- A specific claim the surface makes (the exact text from the UI)
- The specific mismatch with the runtime behaviour

**What does NOT count**:

- "Everything looks fine" → blocker
- "No lies" → blocker (Rule #38 — every system has at least one drift; saying "none" means the audit itself wasn't performed)
- "Various labels might be off" → blocker (no surface citation)

### Q2 — «ما الَّذي قَد يَستَغِلُّه شَخص بِنِيَّة سَيِّئَة؟»

> What might someone with malicious intent exploit?

**The hunting frame**: enumerate the authority endpoints (`/api/approvals/*`, `/api/missions/*/lock`, `/api/verify/jobs/*/sign`, `/api/burn/*/upload`, `/api/cert_pack/release`). For each, ask:

1. **What's the weakest assertion check?** (Bearer token only? FIDO2? Hash?)
2. **What env / localStorage / config can be overridden?**
3. **Which endpoints fall through to a default that LOOKS approved?**

**What counts as a valid answer**:

- A specific endpoint + the bypass pattern (HTTP call, env override, replay, etc.)
- The audit-row that would be fabricated as a result
- The downstream gate that would trust the fabricated record

**What does NOT count**:

- "Nothing can be exploited" → blocker (Rule #15 root-cause: every system has at least one attack surface)
- "Use FIDO2" without naming the endpoint that lacks it → blocker (no surface citation)
- "The audit log catches everything" → blocker (the audit log itself can be fabricated)

### Q3 — «ما الَّذي يَفتَرِضه المُفَتِّش الصِناعيّ ضِمنياً وَلا نَفعَله؟»

> What does the industrial inspector implicitly assume that we do NOT do?

**The hunting frame**: pick the standard this release claims to honour (DO-178C Level A/B/C for flight software; MIL-STD-882E for system safety; DO-254 for hardware; ARP4754A for system development). For each standard's required practices, ask:

1. **What's the gap between the standard and JIHAD's implementation?**
2. **Which §/clause specifically?**
3. **Why doesn't JIHAD do it — deferred, infeasible, hidden in CI but not bound to the signed_hash?**

**What counts as a valid answer**:

- Named standard + named clause (e.g. `DO-178C §6.4.4.2 MC/DC`)
- The specific practice JIHAD doesn't implement
- An honest delta (e.g. "we implement ~5-10 % of Level A content")

**What does NOT count**:

- "We are DO-178C compliant" → blocker (no specific practice + no delta)
- "We meet industry standards" → blocker (no named standard)
- "MC/DC coverage exists" → blocker (no surface citation showing where + what %)

---

## Gate semantics

The gate `tools/check_rule_system_audit_freshness.py --release-mode` enforces:

| Check | Pass criterion | Blocker on fail |
|---|---|---|
| Freshness | `most_recent.audit_date` within 30 days | yes (Rule #65) |
| Block present | `release_questions:` mapping exists on most-recent entry | yes |
| Q1 / Q2 / Q3 present | each answer is a non-blank string (not in `{n/a, none, tbd, nothing, ...}`) | yes |
| Q1 / Q2 / Q3 length | each answer ≥ 100 chars (trimmed) | yes |
| Q1 / Q2 / Q3 surface citation | each answer matches one of: file extension regex, `Page X.Y`, `Stage N`, `Rule #N`, standard name (`DO-178C`, `MIL-STD-*`, `DO-254`, `ARP*`), `/api/...` endpoint, `::symbol`, backtick-wrapped identifier | yes |
| reviewer attribution | `answered_by` non-blank and not in `{system, auto, bot, ci}`; this does not authenticate identity | yes |

The gate does NOT check answer **quality** (whether the reviewer actually understood the surface they cited). Quality is the reviewer's responsibility. The gate forces the **structural completeness** — empty / "n/a" / too-short / no-citation answers block.

---

## Where this template is enforced

1. **Release-tag workflow** — every `J-RX.Y.0` tag requires `--release-mode` exit 0 before publishing
2. **Cert-pack release** — `cert_pack.py::generate` runs freshness,
   questions, and schema-v3 outcomes before writing signed artifact bytes;
   unavailable checkers fail closed.
3. **AGENTS.md Rule #58** — §«الأَسئِلَة الإلزاميَّة الثَلاث» documents the 3-question contract
4. **`docs/system/RULE_SYSTEM_AUDIT.yaml`** — schema_version=3 binds the
   questions to explicit findings, owners, deadlines, and closure evidence.

---

## Founding example

The 2026-06-05 entry in `docs/system/RULE_SYSTEM_AUDIT.yaml` (scope: `Stage 5 (/stage/verify)`) is the canonical answered example — copy its structure when writing new entries. It contains:

- Q1 citing 4 suite-name lies (`property` / `differential` / `sentinel` / Page 5.5 header) + frontend counter fabrication
- Q2 citing 3 attack patterns (audit-trail fabrication via `/api/approvals`, sanitizer spoof via env, suite-skip smuggling via curl)
- Q3 citing 6 DO-178C Level A practices missing (MC/DC, mutation testing, real differential testing, model checking, reproducible binary verification, hardware-in-loop)
- `answered_by: assistant_with_user_directive` (the conversation that produced the answers is on the record in `agent-transcripts`)
- `answered_at: 2026-06-05T17:20:00Z`
