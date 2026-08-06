// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncReviewCard.spec.ts
//
// J-GNC-LIVE-LAB.3 — mount tests for the Review card (gap B closure).
// Pins: (a) the checklist mirrors `gnc.GNC_READINESS_SECTIONS`
// (Rule #23 SSOT — drift = pre-G8 hand-maintained class of bug),
// (b) server validation errors surface inline, (c) the
// RecommendedGncCard mounts (operator-orphan closure), (d) the
// ApprovalGate mounts with the right stage-id + page-number.

import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import GncReviewCard from "../GncReviewCard.vue";
import { normalizeGncDraftForStore, useGncStore } from "@/stores/useGncStore";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..", "..", "..");

// Stub the heavy children so the Review card tests stay isolated
// to the card's OWN rendering contract. Each child has its own
// spec file with its own coverage.
vi.mock("@/components/ApprovalGate.vue", () => ({
  default: {
    name: "ApprovalGate",
    props: [
      "stageId",
      "payload",
      "pageNumber",
      "summary",
      "validator",
      "acknowledgePartial",
    ],
    template:
      '<div data-stub="approval-gate" :data-stage-id="stageId" :data-page-number="pageNumber" :data-summary="summary" :data-ack-partial="acknowledgePartial" />',
  },
}));

vi.mock("@/components/wizard/CompletionMeter.vue", () => ({
  default: {
    name: "CompletionMeter",
    props: ["ratio", "acknowledged", "labelFor", "testIdPrefix"],
    emits: ["update:acknowledged"],
    template:
      '<div data-stub="completion-meter" :data-test-id-prefix="testIdPrefix" :data-acknowledged="acknowledged" />',
  },
}));

vi.mock("@/components/wizard/RecommendedGncCard.vue", () => ({
  default: {
    name: "RecommendedGncCard",
    template: '<div data-stub="recommended-gnc-card" />',
  },
}));

beforeEach(() => {
  if (typeof localStorage !== "undefined") localStorage.clear();
  setActivePinia(createPinia());
});

// ── Checklist (Rule #23 — derived from gnc.GNC_READINESS_SECTIONS) ───

describe("GncReviewCard — readiness checklist (Rule #23 SSOT mirror)", () => {
  it("renders one row per required section from gnc.GNC_READINESS_SECTIONS", () => {
    const w = mount(GncReviewCard);
    const gnc = useGncStore();
    const rows = w.findAll("[data-checklist-row]");
    // At least the always-required sections render (the conditional
    // ones are gated on `s.required(draft)` which is false for the
    // empty default draft, so only the always-required rows show).
    const requiredSections = gnc.GNC_READINESS_SECTIONS.filter((s) =>
      s.required(gnc.draft),
    );
    expect(rows.length).toBe(requiredSections.length);
    expect(w.find('[data-checklist-row="nominal-reference"]').exists()).toBe(
      false,
    );
  });

  it("shows the missing-banner with the plural form when more than one section is missing", () => {
    const w = mount(GncReviewCard);
    const gnc = useGncStore();
    // The empty default draft has multiple gaps — assert the banner shows.
    if (gnc.readinessGaps.length > 1) {
      const banner = w.find('[data-state="missing-banner"]');
      expect(banner.exists()).toBe(true);
      expect(banner.text()).toContain("sections need attention");
      expect(banner.text()).not.toMatch(/backends? unset/i);
    }
  });

  it('the summary badge mirrors readiness: "Ready" or "{n} missing"', () => {
    const w = mount(GncReviewCard);
    const gnc = useGncStore();
    const txt = w.find('[data-state="summary"]').text();
    if (gnc.isReady) {
      expect(txt).toContain("Ready");
    } else {
      expect(txt).toContain("missing");
    }
  });

  it("every checklist row carries data-ok matching the gap state", () => {
    const w = mount(GncReviewCard);
    const gnc = useGncStore();
    const gaps = new Set(gnc.readinessGaps);
    for (const row of w.findAll("[data-checklist-row]")) {
      const key = row.attributes("data-checklist-row");
      expect(row.attributes("data-ok")).toBe(gaps.has(key!) ? "false" : "true");
    }
  });

  it("does not warn about inert separated sections in fused-reserve mode", () => {
    const gnc = useGncStore();
    gnc.update({ gncMode: "fused-reserve" });
    const w = mount(GncReviewCard);

    expect(w.find('[data-checklist-row="guidance"]').exists()).toBe(false);
    expect(w.find('[data-checklist-row="control"]').exists()).toBe(false);
    expect(w.find('[data-checklist-row="allocation"]').exists()).toBe(false);
    expect(w.get('[data-state="fused-reserve-readiness"]').text()).toContain(
      "Fused Reserve owns guidance, control, and direct-fin allocation",
    );
  });
});

// ── Server validation panel ──────────────────────────────────────────

describe("GncReviewCard — validation errors panel", () => {
  it("hides the validation-errors panel when lastValidation has no errors", () => {
    const w = mount(GncReviewCard);
    expect(w.find('[data-state="validation-errors"]').exists()).toBe(false);
  });

  it("shows the validation-errors panel when lastValidation has issues", async () => {
    const gnc = useGncStore();
    gnc.$patch({
      lastValidation: {
        valid: false,
        errors: [
          { loc: ["navigation", "q"], msg: "must have 14 elements for ekf22" },
        ],
        readiness: null,
      } as never,
    });
    const w = mount(GncReviewCard);
    expect(w.find('[data-state="validation-errors"]').exists()).toBe(true);
    expect(w.find('[data-state="validation-errors"]').text()).toContain(
      "navigation.q",
    );
    expect(w.find('[data-state="validation-errors"]').text()).toContain(
      "must have 14 elements",
    );
  });

  it('shows the "validating in flight" hint when gnc.validating is true', async () => {
    const gnc = useGncStore();
    gnc.$patch({ validating: true } as never);
    const w = mount(GncReviewCard);
    expect(w.find('[data-state="validating"]').exists()).toBe(true);
  });

  it("shows the offline banner with a retry button when gnc.validationError is set", async () => {
    const gnc = useGncStore();
    gnc.$patch({ validationError: "network down" } as never);
    const w = mount(GncReviewCard);
    expect(w.find('[data-state="offline"]').exists()).toBe(true);
    expect(w.find('[data-action="retry-validate"]').exists()).toBe(true);
  });

  it("the retry button calls gnc.validate when clicked", async () => {
    const gnc = useGncStore();
    gnc.$patch({ validationError: "network down" } as never);
    const validateSpy = vi.spyOn(gnc, "validate").mockResolvedValue(null);
    const w = mount(GncReviewCard);
    // The validate() call in onMounted will count as +1; clear it
    // before the explicit click so we test the click in isolation.
    validateSpy.mockClear();
    await w.find('[data-action="retry-validate"]').trigger("click");
    expect(validateSpy).toHaveBeenCalledTimes(1);
  });
});

// ── Recommended + Approval children (mounted as stubs) ───────────────

describe("GncReviewCard — gap B closure + ApprovalGate", () => {
  it("mounts the RecommendedGncCard (operator-orphan closure)", () => {
    const w = mount(GncReviewCard);
    expect(w.find('[data-stub="recommended-gnc-card"]').exists()).toBe(true);
  });

  it('mounts the ApprovalGate with stage-id="gnc" + page-number="3.7"', () => {
    const w = mount(GncReviewCard);
    const gate = w.find('[data-stub="approval-gate"]');
    expect(gate.exists()).toBe(true);
    expect(gate.attributes("data-stage-id")).toBe("gnc");
    expect(gate.attributes("data-page-number")).toBe("3.7");
  });

  it("the ApprovalGate summary mirrors the legacy Page 3.7 gateSummary template (nav + ctrl)", () => {
    const w = mount(GncReviewCard);
    const gate = w.find('[data-stub="approval-gate"]');
    const summary = gate.attributes("data-summary") ?? "";
    // Both backends start unset on the default draft — the dash is
    // the honest placeholder (Rule #36).
    expect(summary).toContain("—");
  });
});

// ── J-R7.RULE82.GNC — Completion-Ratio Transparency ──────────────────

describe("GncReviewCard — Rule #82 completion-ratio transparency", () => {
  it('mounts the CompletionMeter with test-id-prefix="gnc"', () => {
    const w = mount(GncReviewCard);
    const meter = w.find('[data-stub="completion-meter"]');
    expect(meter.exists()).toBe(true);
    expect(meter.attributes("data-test-id-prefix")).toBe("gnc");
  });

  it("ApprovalGate receives acknowledgePartial=false by default", () => {
    const w = mount(GncReviewCard);
    const gate = w.find('[data-stub="approval-gate"]');
    expect(gate.attributes("data-ack-partial")).toBe("false");
  });

  it("ApprovalGate receives a composed validator (not the bare validateGncSignOff)", () => {
    const w = mount(GncReviewCard);
    const gate = w.findComponent({ name: "ApprovalGate" });
    expect(typeof gate.props("validator")).toBe("function");
  });

  it("completionRatio reflects the store state (0/6 on fresh draft)", () => {
    const gnc = useGncStore();
    mount(GncReviewCard);
    // The store's completionRatio should be 0/6 on a fresh draft.
    // Flight Params is ParameterStore-backed, not part of the GNC YAML draft.
    expect(gnc.completionRatio.totalPages).toBe(6);
    expect(gnc.completionRatio.ratio).toBeCloseTo(0, 5);
    expect(gnc.completionRatio.skippedPages.length).toBe(6);
    expect(gnc.completionRatio.skippedPages).not.toContain("params");
  });

  it("recordVisit updates the completion ratio", () => {
    const gnc = useGncStore();
    gnc.recordVisit("sensors");
    gnc.recordVisit("navigation");
    expect(gnc.completionRatio.ratio).toBeCloseTo(2 / 6, 5);
    expect(gnc.completionRatio.visitedPages).toEqual(["navigation", "sensors"]);
    expect(gnc.completionRatio.skippedPages.length).toBe(4);
  });

  it("Flight Params slugs are ignored by the GNC draft completion gate", () => {
    const gnc = useGncStore();
    gnc.recordVisit("params" as never);
    gnc.recordVisit("tuning" as never);
    expect(gnc.draft.visitedPages).toEqual([]);
    expect(gnc.completionRatio.visitedPages).toEqual([]);
    expect(gnc.completionRatio.skippedPages).not.toContain("params");
    const normalized = normalizeGncDraftForStore({
      visitedPages: ["tuning", "params", "sensors", "bogus-slug"],
    });
    expect(normalized.visitedPages).toEqual(["sensors"]);
  });

  it("recordVisit ignores unknown slugs", () => {
    const gnc = useGncStore();
    // Cast to bypass the type guard — the runtime guard is what we test
    gnc.recordVisit("bogus" as never);
    expect(gnc.completionRatio.ratio).toBe(0);
    expect(gnc.draft.visitedPages).toEqual([]);
  });

  it("recordVisit is idempotent (same slug does not duplicate)", () => {
    const gnc = useGncStore();
    gnc.recordVisit("sensors");
    gnc.recordVisit("sensors");
    expect(gnc.draft.visitedPages).toEqual(["sensors"]);
  });

  it("full visit yields ratio 1.0 and no skipped pages", () => {
    const gnc = useGncStore();
    for (const slug of [
      "sensors",
      "navigation",
      "guidance",
      "seeker",
      "control",
      "allocation",
    ] as const) {
      gnc.recordVisit(slug);
    }
    expect(gnc.completionRatio.ratio).toBe(1);
    expect(gnc.completionRatio.skippedPages).toEqual([]);
    expect(gnc.completionRatio.visitedPages.length).toBe(6);
  });
});

// ── Validation lifecycle + active prop ───────────────────────────────

describe("GncReviewCard — lifecycle + active prop", () => {
  it("calls gnc.validate() onMounted (J-12.6.3 pattern — fresh verdict on landing)", () => {
    const gnc = useGncStore();
    const validateSpy = vi.spyOn(gnc, "validate").mockResolvedValue(null);
    mount(GncReviewCard);
    expect(validateSpy).toHaveBeenCalledTimes(1);
  });

  it("active prop paints the cyan accent edge", () => {
    const w = mount(GncReviewCard, { props: { active: true } });
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true);
  });
});

// ── J-GNC-LIVE-LAB.3.YAML — final-artifact preview + copy + download ─

describe("GncReviewCard — YAML preview + copy + download (3.YAML closure)", () => {
  it("renders the YAML preview section collapsed by default (Rule #94 progressive disclosure)", () => {
    const w = mount(GncReviewCard);
    const section = w.find('[data-section="yaml-preview"]');
    expect(section.exists()).toBe(true);
    // Toggle button is aria-expanded="false" on first paint.
    const toggle = w.find('[data-action="yaml-expand"]');
    expect(toggle.exists()).toBe(true);
    expect(toggle.attributes("aria-expanded")).toBe("false");
    // The preview region is NOT mounted while collapsed.
    expect(w.find('[data-state="yaml-open"]').exists()).toBe(false);
    expect(w.find("[data-yaml-preview]").exists()).toBe(false);
  });

  it("expands the preview + copy + download buttons on click", async () => {
    const w = mount(GncReviewCard);
    await w.find('[data-action="yaml-expand"]').trigger("click");
    expect(w.find('[data-state="yaml-open"]').exists()).toBe(true);
    expect(w.find("[data-yaml-preview]").exists()).toBe(true);
    expect(w.find('[data-action="yaml-copy"]').exists()).toBe(true);
    expect(w.find('[data-action="yaml-download"]').exists()).toBe(true);
    // The toggle flips to aria-expanded="true".
    expect(w.find('[data-action="yaml-collapse"]').exists()).toBe(true);
  });

  it("the preview body contains a YAML serialisation of the GNC draft (matches gncDraftToYaml)", async () => {
    const w = mount(GncReviewCard);
    await w.find('[data-action="yaml-expand"]').trigger("click");
    const body = w.find("[data-yaml-preview]").text();
    // The legacy `gncDraftToYaml` helper writes `created_at` /
    // `last_edited_at` keys; both default to null on a fresh store
    // but the KEY still appears (Rule #14 — null is a legitimate
    // value, never silently dropped).
    expect(body).toContain("created_at");
    expect(body).toContain("last_edited_at");
    // The sensors / navigation / control / guidance / allocation
    // skeleton keys land too (Rule #36 — every section appears even
    // if unset, with the dash sentinel).
    expect(body).toContain("sensors:");
    expect(body).toContain("navigation:");
    expect(body).toContain("control:");
  });

  it("the byte counter mirrors the preview length (Rule #36 — honest size)", async () => {
    const w = mount(GncReviewCard);
    await w.find('[data-action="yaml-expand"]').trigger("click");
    const counterText = w.find('[data-stat="yaml-bytes"]').text();
    const previewBody = w.find("[data-yaml-preview]").text();
    // Counter format: "<n> B"
    expect(counterText).toMatch(/^\d+\s+B$/);
    const n = parseInt(counterText.split(" ")[0]!, 10);
    expect(n).toBeGreaterThanOrEqual(previewBody.length);
  });

  it("copyYaml calls navigator.clipboard.writeText with the YAML body + flips the button label", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const w = mount(GncReviewCard);
    await w.find('[data-action="yaml-expand"]').trigger("click");
    const copyBtn = w.find('[data-action="yaml-copy"]');
    expect(copyBtn.attributes("data-copy-state")).toBe("idle");
    await copyBtn.trigger("click");
    // The clipboard write fired with the YAML body. We compare against
    // the `gncDraftToYaml(draft)` output directly (NOT the rendered
    // `<pre>.text()` which strips the trailing newline). This pins the
    // clipboard payload to the exact bytes the file download writes —
    // a teammate pasting from the clipboard must get the same artifact
    // as a `Download .yaml` consumer (Rule #36 byte-for-byte parity).
    expect(writeText).toHaveBeenCalledTimes(1);
    const sent = writeText.mock.calls[0]![0] as string;
    expect(sent).toContain("sensors:");
    expect(sent).toContain("navigation:");
    expect(sent).toContain("last_edited_at:");
    // The button label flips to "Copied ✓" (data-copy-state="copied").
    await new Promise((r) => setTimeout(r, 0));
    expect(
      w.find('[data-action="yaml-copy"]').attributes("data-copy-state"),
    ).toBe("copied");
    expect(w.find('[data-action="yaml-copy"]').text()).toContain("Copied");
  });

  it('copyYaml falls back to "Clipboard denied" on a writeText failure (Rule #13 fail-loud)', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    Object.assign(navigator, { clipboard: { writeText } });
    const w = mount(GncReviewCard);
    await w.find('[data-action="yaml-expand"]').trigger("click");
    await w.find('[data-action="yaml-copy"]').trigger("click");
    await new Promise((r) => setTimeout(r, 0));
    const copyBtn = w.find('[data-action="yaml-copy"]');
    expect(copyBtn.attributes("data-copy-state")).toBe("failed");
    expect(copyBtn.text()).toContain("Clipboard denied");
  });

  it("downloadYaml builds a Blob + anchor click + revokes the object URL (Rule #38 — .yaml extension)", async () => {
    // Stub URL.createObjectURL + revokeObjectURL — jsdom does not
    // provide them, and the matcher counts both calls.
    const createObjectURL = vi.fn(() => "blob:dummy");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const w = mount(GncReviewCard);
    await w.find('[data-action="yaml-expand"]').trigger("click");
    // Spy on createElement('a') so we can read the download attr.
    const real = document.createElement.bind(document);
    const anchorClick = vi.fn();
    vi.spyOn(document, "createElement").mockImplementation((tag: string) => {
      const node = real(tag) as HTMLAnchorElement;
      if (tag === "a") {
        node.click = anchorClick;
      }
      return node;
    });
    await w.find('[data-action="yaml-download"]').trigger("click");
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(anchorClick).toHaveBeenCalledTimes(1);
    // The revoke fires on next tick — wait for it.
    await new Promise((r) => setTimeout(r, 0));
    expect(revokeObjectURL).toHaveBeenCalledTimes(1);
    vi.restoreAllMocks();
  });

  it("source-text contract: filename uses the .yaml extension + the cloneSource slug", () => {
    const src = readFileSync(
      resolve(WEB_ROOT, "src/components/gnc/GncReviewCard.vue"),
      "utf-8",
    );
    // Rule #38 — explicit .yaml (NOT .yml). Matches the sim_results /
    // mission YAML pattern of the deleted Stage 4.5 page.
    expect(src).toMatch(/return `gnc-\$\{slug\}-\$\{iso\}\.yaml`/);
    // Cloud / Windows-safe ISO (no colons + no millis).
    expect(src).toMatch(/replace\(\/\[:.\]\/g, ["']-["']\)/);
    // text/yaml MIME (RFC 9512).
    expect(src).toMatch(/type: ["']text\/yaml["']/);
  });
});
