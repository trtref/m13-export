/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STAGES-REMAINING (2026-06-02) — Rule #29
 *
 * Stage 5 SuiteRunnerPage — generic runner reused by Pages 5.1-5.4
 * (property / differential / sentinel / sanitizer). Each route binds a
 * SuiteId via route.meta.wizardSlug → VERIFY_PAGE_BY_SLUG. Pre-fix any
 * regression that hardcoded the suite id (instead of reading from the
 * route) would break the Rule #23 reuse pattern.
 *
 * Source-text contract test — locks the route-driven suite resolution,
 * the Rule #36 verdict tone binding, the real /api/verify/run dispatch,
 * the Rule #16 metrics filter (no `stub`/`configured` noise), and the
 * Rule #13 lastError surfacing.
 *
 * @req SR-VERIFY-SUITE-RUNNER-001 Rule #23 + Rule #36
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..", "..", "..");

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), "utf-8");
}

describe("Stage 5 SuiteRunnerPage — contract", () => {
  const src = readSrc("src/views/stage5/SuiteRunnerPage.vue");
  const messages = readSrc("src/i18n/messages.ts");
  const verifyTypes = readSrc("src/types/verify.ts");
  const verifyStore = readSrc("src/stores/useVerifyStore.ts");
  const presentation = readSrc("src/lib/verify-presentation.ts");

  it("Rule #23 — single generic runner reads SuiteId from route.meta.wizardSlug", () => {
    // Pre-fix Pages 5.1-5.4 had 4 near-identical components. The
    // generic page reads which suite to run from the route — adding
    // a 5th suite = 1 router entry + 1 VERIFY_PAGE_BY_SLUG row.
    expect(src).toMatch(/route\.meta\?\.wizardSlug/);
    expect(src).toMatch(/VERIFY_PAGE_BY_SLUG\[slug\.value\]/);
    expect(src).toMatch(/meta\.value\.suiteId/);
  });

  it("Rule #16 — run() dispatches to backend verify.runSuite(suiteId)", () => {
    // The real orchestrator hit is POST /api/verify/run with the
    // resolved suiteId — NOT a stub action. A regression that returned
    // a hardcoded PASS would defeat the gate.
    expect(src).toMatch(/async function run\(\)/);
    expect(src).toMatch(/await verify\.runSuite\(meta\.value\.suiteId\)/);
    expect(src).toMatch(/POST.{0,5}\/api\/verify\/run/);
  });

  it("Rule #36 — verdictTone switch covers every backend status (no silent default)", () => {
    // The 6 verdict states (pass / fail / error / skip / running /
    // idle) MUST all map to a distinct tone. A regression that drops
    // 'error' would render fail-loud failures as IDLE.
    for (const status of ["idle", "running", "pass", "fail", "skip", "error"]) {
      expect(presentation).toMatch(new RegExp(`case ["']${status}["']:`));
    }
    expect(src).toContain("suiteStatusPresentation");
    expect(presentation).toMatch(/t\(["']stage5\.status\.idle["']\)/);
  });

  it("Rule #36 — passed/failed/duration trace to backend suite fields", () => {
    expect(src).toMatch(/suite\.passed/);
    expect(src).toMatch(/suite\.failed/);
    expect(src).toMatch(/suite\.durationSec/);
  });

  it("executed-case counters map directly from the backend (no PASS => 1 fabrication)", () => {
    expect(verifyStore).toMatch(/total: report\.cases_total/);
    expect(verifyStore).toMatch(/passed: report\.cases_passed/);
    expect(verifyStore).toMatch(/failed: report\.cases_failed/);
    expect(verifyStore).toMatch(/skipped: report\.cases_skipped/);
    expect(verifyStore).not.toMatch(/status === 'pass' \? 1 : 0/);
  });

  it("Rule #16 — metricEntries filters internal knobs (stub + configured)", () => {
    // Pre-fix the metrics dump showed ALL keys including the diagnostic
    // 'stub' + 'configured' fields that add noise without surfacing
    // physics. The filter is documented in the header.
    expect(src).toMatch(/const hidden = new Set\(\['stub', 'configured'\]\)/);
  });

  it("Rule #13 — verify.lastError surfaces in danger banner (no silent swallow)", () => {
    expect(src).toMatch(/v-if="verify\.lastError"/);
    expect(src).toMatch(/text-danger/);
  });

  it("retained-capacity failure exposes the durable archive recovery action", () => {
    expect(src).toMatch(/v-if="verify\.retainedCapacityReached"/);
    expect(src).toMatch(/@click="verify\.archiveCompletedJobs"/);
    expect(src).toContain('data-testid="archive-completed-verify-jobs"');
    expect(src).toMatch(/verify\.archiveCompletedJobsSucceeded/);
    expect(messages).toContain(
      "Reports, signatures, and direct job IDs remain durable",
    );
    expect(messages).toContain(
      "تبقى التقارير والتواقيع ومعرّفات المهام محفوظة",
    );
  });

  it("Rule #16 — canRun gates the run button against double-fire", () => {
    expect(src).toMatch(/canRun = computed\([\s\S]{0,100}!isRunning\.value/);
    expect(src).toMatch(/:disabled="!canRun"/);
  });

  it("canContinue allows pass / fail / skip (operator can navigate to Review)", () => {
    // FAIL is also a "moved forward" state — the operator goes to
    // Review to see the consolidated verdict. A regression that
    // blocked navigation on FAIL would trap the operator.
    expect(src).toMatch(
      /canContinue = computed\([\s\S]{0,200}hasPass\.value \|\| hasFail\.value \|\| hasSkip\.value/,
    );
  });

  it("formatMetric handles non-finite numbers honestly (Rule #36)", () => {
    // NaN / Infinity surface as their string forms — NOT silently
    // converted to 0 or "—" (which would hide a numerical blow-up).
    expect(src).toMatch(/if \(!Number\.isFinite\(v\)\) return String\(v\)/);
  });

  it("formatMetric uses scientific notation for very large / very small numbers", () => {
    // Pre-fix a 1e-9 sigma rendered as "0.0000" — meaningless. The
    // toExponential(3) preserves the magnitude.
    expect(src).toMatch(
      /Math\.abs\(v\) >= 1e4 \|\| \(v !== 0 && Math\.abs\(v\) < 1e-3\)/,
    );
    expect(src).toMatch(/return v\.toExponential\(3\)/);
  });

  it("issues panel renders backend findings with severity badge", () => {
    expect(src).toMatch(/v-if="suite\.issues && suite\.issues\.length > 0"/);
    expect(src).toMatch(/issue\.severity === 'error'/);
    expect(src).toMatch(/issue\.severity === 'warning'/);
    expect(src).toMatch(/issue\.code/);
    expect(src).toContain("presentVerifyIssue(issue).technicalDetail");
    expect(presentation).toContain(
      "technicalDetail: issue.message.trim() || null",
    );
  });

  it("Rule #36 — Stage 5 copy describes the executed evidence without false parity/fuzz claims", () => {
    expect(messages).not.toMatch(/Hypothesis fuzz \+ adversarial fixtures/);
    expect(messages).not.toMatch(
      /4-axis parity \(C\+\+ \/ Py \/ WASM \/ firmware\)/,
    );
    expect(messages).not.toMatch(/فحص Hypothesis \+ ثَوابِت عَدائيَّة/);
    expect(messages).not.toMatch(
      /تَطابُق 4-محاور \(C\+\+ \/ Py \/ WASM \/ firmware\)/,
    );
    expect(messages).toMatch(/One deterministic C\+\+ trajectory/);
    expect(messages).toMatch(
      /Native↔Python\/pybind↔WASM reference full-state\/control parity/,
    );
    expect(messages).toMatch(/instrumented-host, not ARM\/HIL/);
    expect(verifyTypes).toMatch(/title: ["']Trajectory invariants["']/);
    expect(verifyTypes).toMatch(/title: ["']Executable runtime parity["']/);
    expect(verifyTypes).toMatch(
      /Native↔Python\/pybind↔WASM reference state\/control parity/,
    );
  });

  it("sanitizer route has a matching translation key", () => {
    expect(messages).toMatch(/sanitizer:\s*\{[\s\S]{0,100}title: "Sanitizer"/);
    expect(messages).not.toMatch(
      /tsan:\s*\{[\s\S]{0,100}title: "Thread sanitizer"/,
    );
  });
});
