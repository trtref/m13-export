// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE50.1 — D5 founding closure. Source-text contracts that
// pin the new `:validator` prop wiring on `ApprovalGate.vue` so the
// content-blind regression cannot reappear silently.
//
// The pre-fix `canSign` formula was:
//     !signing && accessible && acknowledged && payloadHash != null
//     && (!isApproved || isStale)
// — semantically BLIND to the payload. An operator could sign an
// failed Stage 4 run + `gain_margin_db = 4.2 dB` and the gate
// would seal it. Rule #17 + Rule #36 cross-violation: the
// acceptance metrics were rendered in the page but the workflow
// gate ignored them.
//
// The fix added a `validator?: (payload) => { ok, reason }` prop +
// docked `canSign` on its `ok` flag + surfaced the `reason` in a
// banner. These tests pin every piece.
//
// @req SR-DSN-WORKFLOW-GATE-VALIDATOR-001 Rule #50
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

import { describe, expect, it } from "vitest";

const __dirname = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(resolve(__dirname, "..", "ApprovalGate.vue"), "utf-8");

describe("ApprovalGate Rule #50 validator wiring (J-R7.RULE50.1)", () => {
  it("declares an optional `validator` prop on the `defineProps` block", () => {
    expect(SRC).toMatch(
      /validator\??:\s*\(payload:\s*unknown\)\s*=>\s*\{\s*ok:\s*boolean;\s*reason\?:\s*string\s*\}/,
    );
  });

  it("computes validatorResult by invoking the prop with `props.payload`", () => {
    expect(SRC).toMatch(/const\s+validatorResult\s*=\s*computed\(/);
    expect(SRC).toMatch(
      /props\.validator\s*\?\s*props\.validator\(props\.payload\)\s*:\s*\{\s*ok:\s*true\s*\}/,
    );
  });

  it("docks canSign on validatorResult.value.ok", () => {
    // The full canSign block now ends with `&& validatorResult.value.ok`.
    expect(SRC).toMatch(/validatorResult\.value\.ok/);
    // And the new conjunction must live INSIDE the `const canSign = computed(` block.
    const canSignMatch = SRC.match(
      /const\s+canSign\s*=\s*computed\(\s*\(\)\s*=>\s*([\s\S]*?)\)\s*$/m,
    );
    expect(canSignMatch).not.toBeNull();
    expect(canSignMatch![1]).toContain("validatorResult.value.ok");
  });

  it("renders a validator-blocked banner with the validator reason", () => {
    expect(SRC).toMatch(/data-testid="approval-gate-validator-block"/);
    expect(SRC).toMatch(/data-testid="approval-gate-validator-reason"/);
    expect(SRC).toMatch(/v-if="validatorBlocked"/);
    expect(SRC).toMatch(/validatorReason/);
  });

  it("the banner uses the danger styling (red border + red bg) so the operator cannot miss it", () => {
    // Cross-check with the banner block specifically — not just any
    // danger usage elsewhere in the component.
    const bannerMatch = SRC.match(
      /v-if="validatorBlocked"[\s\S]*?data-testid="approval-gate-validator-reason"/,
    );
    expect(bannerMatch).not.toBeNull();
    const banner = bannerMatch![0];
    expect(banner).toMatch(/border-danger/);
    expect(banner).toMatch(/bg-danger/);
  });

  it("ships the payload as verdictSnapshot in the approval request body (backend mirror)", () => {
    // The frontend gate is the primary defence; the server-side
    // `_check_simulate_signable` is the second wall. Pin the wire
    // so a future refactor cannot silently drop the snapshot.
    expect(SRC).toMatch(/verdictSnapshot:\s*props\.payload/);
  });
});

describe("ApprovalGate backward compat (J-R7.RULE50.1)", () => {
  it("canSign still requires acknowledged + accessible + payloadHash + not-already-approved", () => {
    // Validator is ADDITIVE — it does not replace any pre-fix check.
    // The CTA must still demand the 4 original predicates so callers
    // that never supply a validator behave bit-exactly as pre-fix.
    const canSignMatch = SRC.match(
      /const\s+canSign\s*=\s*computed\(\s*\(\)\s*=>\s*([\s\S]*?)\)\s*$/m,
    );
    expect(canSignMatch).not.toBeNull();
    const body = canSignMatch![1];
    expect(body).toMatch(/!signing\.value/);
    expect(body).toMatch(/accessible\.value/);
    expect(body).toMatch(/acknowledged\.value/);
    expect(body).toMatch(/payloadHash\.value !==\s*null/);
    expect(body).toMatch(/!isApproved\.value\s*\|\|\s*isStale\.value/);
  });

  it("validatorResult defaults to { ok: true } when no validator prop is supplied", () => {
    expect(SRC).toMatch(
      /props\.validator\s*\?\s*props\.validator\(props\.payload\)\s*:\s*\{\s*ok:\s*true\s*\}/,
    );
  });
});
