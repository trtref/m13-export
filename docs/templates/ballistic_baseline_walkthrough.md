# Ballistic Baseline Mission Journey — Operator Walkthrough

> **Audience**: a new operator who wants to validate the JIHAD wizard
> end-to-end without authoring every page by hand.
>
> **Session closure**: J-NCS.B4 (2026-06-05)
>
> **Test coverage**:
> - API e2e: `py_glue/tests/test_ballistic_baseline_journey_e2e.py`
> - UI e2e: `web/e2e/ballistic_baseline_journey.spec.ts`

---

## What this walkthrough proves

The **no-control passive flight (fin-stabilized)** archetype works
end-to-end through the wizard, from a one-click template down to a
zero-deflection 6-DOF run with a fully signed certification chain. The
journey validates eight rules simultaneously (Rule #5 + #18 + #67 + #75
+ #80 + #82 + #89 + #92).

If you are new to the wizard, this is the **shortest path to a
provable signed run**. It exercises every certification gate without
asking you to author the ~30 wizard pages a custom vehicle requires.

---

## Pre-flight: who you are + what you need

- **You**: operator with sign authority (e.g. `alice:passa` in the
  default dev seeds — both the `engineer` AND `approver` roles).
- **Backend**: FastAPI on `:8000` (`m13_py.server:app`).
- **Frontend**: Vite dev server on `:5173`.

Both run externally — they are long-running services with their own
state and don't get spawned by the test runner.

---

## The journey (≈3 minutes start-to-sign)

### 1 — Sign in

Open `http://localhost:5173`. Username `alice`, password `passa`.

### 2 — Stage 1.0 Identity → "Try ballistic baseline"

Scroll to the templates row at the bottom of the Identity source
picker. Click **"Try ballistic baseline"**.

What happens behind the scenes:

- `POST /api/scenarios/templates/ballistic-baseline` instantiates a
  new scenario (UUID-stamped, `kind: "template"`).
- The store rehydrates three drafts:
  - **Vehicle**: Qabthah1 clone (`stability.classification = "stable"`
    per Rule #18 — so the passthrough chain is allowed by the picker
    filter).
  - **Mission**: minimal ballistic mission (mission_type=ballistic,
    visited_pages=[], **auto_visited_via=ballistic-baseline** —
    Rule #82 spirit preservation per J-NCS.B3).
  - **GNC**: `navigation=truth + guidance=passthrough +
    control=passthrough + allocation=ballistic-passthrough` — the
    no-control chain per J-NCS.A1.
- The wizard navigates you directly to **Stage 1.9 Review**.

### 3 — Stage 1.9 — Sign the vehicle

The ApprovalGate at the top of the page is enabled (no validation
errors — Qabthah1 is a real catalog rocket with a sealed manifest).
Check **"I have read it"**, click **Sign**.

You should see a green check + the version bump from 1 → signed.
Behind the scenes:

- Rule #67 captures a catalog snapshot of every Qabthah1 file into the
  `MissionSignManifest.catalog_snapshot`.
- Rule #66 persists the signed record to SQLite — surviving a server
  restart.
- Rule #92 verifies the catalog integrity at sign time.

### 4 — Stage 2.10 — Sign the mission

Skip ahead to **Stage 2.10 Review**. The template filled enough for
the completeness gate (Rule #82 founding pre-check) but NOT the nine
wizard pages — so you'll see:

> **Completion: 0 / 9** — every authoring page skipped
>
> The mission was loaded from the **ballistic-baseline template**.
> Acknowledge to sign anyway.

Check the **"I acknowledge skipping pages"** checkbox, sign.

Behind the scenes:

- Rule #82 admits the partial sign because `acknowledgePartial=true`.
- The audit row notes the provenance verbatim:
  ```
  completion=0/9 skipped=[...] acknowledged=True auto_visited_via=ballistic-baseline
  ```
- Rule #75 binds the mission's `vehicle_pin` to the Qabthah1 signed
  hash so any future re-sign of the vehicle breaks the chain.

### 5 — Stage 4.1 — Run the simulation

Open **Stage 4 Simulate**, click **"Run simulation"**. The 6-DOF
solver returns in ~5 seconds for the default `dt=0.01 + duration=5s`
configuration.

What the run does:

- Rule #92 re-checks the catalog integrity at runtime — different
  guarantee from sign time.
- The C++ Simulator uses **passthrough** for guidance + control + the
  **ballistic-passthrough** allocator. Every `fin_deflections` sample
  in the history is exactly zero.
- The KPI panel populates: apogee ≈ a few hundred metres, flight time
  ≈ 8–12 s, max-Q proportional to the launch attitude.

### 6 — Stage 4.4 — Cinema

Confirm the KPIs render. The inline **HUD source badge** shows
`signed: Qabthah1`. The **`<RunVehicleMismatchBanner>`**
is hidden — Rule #89 invariant holds because you did not switch
vehicles between the run and the review.

---

## What this walkthrough doesn't cover (yet)

- **Stage 3 GNC config sign**: the template ships
  `passthrough + ballistic-passthrough` so there's nothing for the
  operator to edit. The sign is wired but not strictly needed for the
  baseline run (the Lock path picks up the algorithm ids from the
  mission's wizard state at Stage 5).
- **Burn binary**: J-NCS doesn't cover building firmware. The
  Stage-8 burn pipeline takes a signed lock and produces the
  artifact — that flow is exercised by `test_burn.py` separately.

---

## When to use this walkthrough

- **Onboarding**: train a new operator without overwhelming them with
  the wizard's full surface area.
- **Smoke test**: confirm the dev stack (backend + Vite + WASM build)
  is healthy after a major refactor.
- **CI regression**: the API test (`test_ballistic_baseline_journey_e2e.py`)
  runs in pr-fast (≈15s). The Playwright test (`ballistic_baseline_journey.spec.ts`)
  runs nightly against the deployed dev stack.

---

## When NOT to use this walkthrough

- **Releasing a real mission**: the baseline template is a vetted
  no-control reference, not an operational mission profile. Real
  missions need the full wizard pass + real target binding + the
  Rule #82 completion ratio at 9/9.
- **DAL A certification evidence**: the `auto_visited_via` provenance
  marker is honest about the template path — the certification
  reviewer sees `completion=0/9 auto_visited_via=ballistic-baseline`
  in the audit row. This is correct for a **baseline reference**
  scenario but disqualifying for an operational release.
