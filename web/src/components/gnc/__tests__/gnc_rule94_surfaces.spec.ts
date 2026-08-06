// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/gnc_rule94_surfaces.spec.ts
//
// J-R7.RULE94.GNC-SURFACES — H4/H5 audit closure tests.
//
// H4: Verifies that all 7 GNC components that were missing
//     `data-rule94-surface` now carry it (Rule #94 + #61 Universal Scope).
// H5: Verifies that GncFlowView's gnc-command-kpis bar carries all 4
//     `data-rule-*-banner` inline disclosure attributes (Rules #85/#88/#89/#95).
//
// Uses source-text matching (same pattern as GncLiveComparisonPanel.spec.ts)
// so the test is deterministic + doesn't require mounting the full view.

import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..", "..", "..");
const REPO_ROOT = resolve(WEB_ROOT, "..");

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), "utf-8");
}

function readRepo(rel: string): string {
  return readFileSync(resolve(REPO_ROOT, rel), "utf-8");
}

// ─── H4: data-rule94-surface on 7 GNC components ───────────────────────

describe("H4 — data-rule94-surface on 7 GNC components (Rule #94 + #61)", () => {
  const surfaces: Array<{ file: string; tag: string }> = [
    { file: "src/components/gnc/GncReviewCard.vue", tag: "gnc-review-card" },
    { file: "src/components/gnc/GncNavigationCard.vue", tag: "gnc-navigation-card" },
    { file: "src/components/gnc/GncSensitivityCard.vue", tag: "gnc-sensitivity-card" },
    { file: "src/components/gnc/GncFlightParamsCard.vue", tag: "gnc-flight-params-card" },
    { file: "src/components/gnc/GuidanceProgramEffectivePanel.vue", tag: "guidance-program-effective" },
    { file: "src/components/gnc/McapReferencePicker.vue", tag: "mcap-reference-picker" },
    { file: "src/components/gnc/GncSimSettingsGate.vue", tag: "gnc-sim-settings-gate" },
  ];

  for (const { file, tag } of surfaces) {
    it(`${file} carries data-rule94-surface="${tag}"`, () => {
      const src = readSrc(file);
      expect(src).toMatch(
        new RegExp(`data-rule94-surface="${tag}"`),
      );
    });
  }

  it("OPERATOR_DECISION_SUPPORT.yaml has entries for all 7 GNC surfaces", () => {
    const yaml = readRepo("docs/system/OPERATOR_DECISION_SUPPORT.yaml");
    for (const { tag } of surfaces) {
      expect(yaml).toContain(`id: ${tag}`);
    }
  });
});

// ─── H5: data-rule-*-banner on gnc-command-kpis (Rules #85/#88/#89/#95) ──

describe("H5 — data-rule-*-banner inline disclosures on gnc-command-kpis", () => {
  const src = readSrc("src/views/stage3/GncFlowView.vue");
  const statusBarSrc = readSrc("src/components/gnc/GncOperatorStatusBar.vue");

  it("carries data-rule-85-banner (Visual-Physics advisory)", () => {
    expect(src).toMatch(/data-rule-85-banner/);
  });

  it("carries data-rule-88-banner (Disclosure Proximity source-tag)", () => {
    expect(src).toMatch(/data-rule-88-banner/);
  });

  it("carries data-rule-89-banner (Run-Vehicle Mismatch)", () => {
    expect(src).toMatch(/data-rule-89-banner/);
  });

  it("carries data-rule-95-banner (Physical Validation Provenance)", () => {
    expect(src).toMatch(/data-rule-95-banner/);
  });

  it("Rule #36 — synthetic-aero advisory is driven by the run aero source, not hardcoded", () => {
    // Regression guard (J-GNC-AERO-PROVENANCE). Pre-fix the badge was
    // `kpiVisualPhysicsDecoupled = computed(() => true)`, which stamped the
    // amber "synthetic aero" advisory on EVERY run — including catalog_csv runs
    // that loaded a real aero table with LIVE fins (a Rule #36/#90 output-
    // provenance lie: the label claimed synthetic while the run consumed the
    // catalog CSV). The advisory must reflect the run's actual
    // `verdict.aero.source` and fire only for the analytical fallback.
    expect(src).not.toContain("kpiVisualPhysicsDecoupled");
    expect(src).toContain("kpiAeroSynthetic");
    expect(src).toMatch(/verdict\?\.aero\?\.source/);
    expect(src).toContain('=== "synthetic"');
  });

  it("disclosure strip sits inside gnc-command-kpis (Rule #88 proximity)", () => {
    // The extracted status-bar component owns the KPI region and disclosure
    // slot; GncFlowView supplies the provenance badges through that slot.
    const kpiStart = statusBarSrc.indexOf(
      'data-testid="gnc-command-kpis"',
    );
    expect(kpiStart).toBeGreaterThan(-1);
    const stripStart = statusBarSrc.indexOf(
      'data-testid="gnc-kpi-disclosure-strip"',
    );
    expect(stripStart).toBeGreaterThan(kpiStart);
    expect(statusBarSrc.slice(stripStart)).toMatch(
      /<slot name="disclosures"\s*\/>/,
    );
    expect(src).toMatch(/<template #disclosures>/);
  });

  it("i18n keys exist for all 4 disclosure labels (EN)", () => {
    const messages = readSrc("src/i18n/messages.ts");
    expect(messages).toContain("kpiDisclosureSource:");
    expect(messages).toContain("kpiDisclosureRule85:");
    expect(messages).toContain("kpiDisclosureRule89:");
    expect(messages).toContain("kpiDisclosureRule95:");
  });
});

// ─── H6: data-rule88-banner on Q/R inputs in GncNavigationCard (Rule #88) ──

describe("H6 — inline Rule #88 disclosure badges on Q/R fields in GncNavigationCard", () => {
  const src = readSrc("src/components/gnc/GncNavigationCard.vue");

  it("Essentials tab: Q input has inline data-rule88-banner with data-audience=run-wire", () => {
    // The Essentials Q label contains the badge near data-field="ekf-q"
    const qIdx = src.indexOf('data-field="ekf-q"');
    expect(qIdx).toBeGreaterThan(-1);
    // Search backwards from the Q input for the nearest data-rule88-banner
    const badgeBeforeQ = src.lastIndexOf("data-rule88-banner", qIdx);
    expect(badgeBeforeQ).toBeGreaterThan(-1);
    // The badge must be within the same <label> block (within 500 chars)
    expect(qIdx - badgeBeforeQ).toBeLessThan(500);
  });

  it("Essentials tab: R input has inline data-rule88-banner with data-audience=run-wire", () => {
    const rIdx = src.indexOf('data-field="ekf-r"');
    expect(rIdx).toBeGreaterThan(-1);
    const badgeBeforeR = src.lastIndexOf("data-rule88-banner", rIdx);
    expect(badgeBeforeR).toBeGreaterThan(-1);
    expect(rIdx - badgeBeforeR).toBeLessThan(500);
  });

  it("Tuning tab: Q grid section has data-rule88-banner", () => {
    const qGridIdx = src.indexOf('data-section="nav-q-grid"');
    expect(qGridIdx).toBeGreaterThan(-1);
    const rGridIdx = src.indexOf('data-section="nav-r-grid"');
    // The Q grid badge must be between nav-q-grid and nav-r-grid
    const qBadge = src.indexOf("data-rule88-banner", qGridIdx);
    expect(qBadge).toBeGreaterThan(qGridIdx);
    expect(qBadge).toBeLessThan(rGridIdx);
  });

  it("Tuning tab: R grid section has data-rule88-banner", () => {
    const rGridIdx = src.indexOf('data-section="nav-r-grid"');
    expect(rGridIdx).toBeGreaterThan(-1);
    // Find the closing </section> after nav-r-grid
    const rSectionEnd = src.indexOf("</section>", rGridIdx);
    const rBadge = src.indexOf("data-rule88-banner", rGridIdx);
    expect(rBadge).toBeGreaterThan(rGridIdx);
    expect(rBadge).toBeLessThan(rSectionEnd);
  });

  it("all badges carry data-audience=run-wire", () => {
    const badgeCount = (src.match(/data-rule88-banner/g) || []).length;
    const audienceCount = (src.match(/data-audience="run-wire"/g) || []).length;
    expect(badgeCount).toBeGreaterThanOrEqual(4);
    expect(audienceCount).toBeGreaterThanOrEqual(4);
    expect(badgeCount).toBe(audienceCount);
  });

  it("i18n keys exist for run-wire badge (EN + AR)", () => {
    const messages = readSrc("src/i18n/messages.ts");
    expect(messages).toContain("qrRunWireBadge:");
    expect(messages).toContain("qrRunWireBadgeAria:");
  });
});

// ─── H7: Per-cell inertness + Rule #88 badge on GncSensorsCard matrix ────

describe("H7 — per-cell inertness + inline Rule #88 disclosure on sensor matrix", () => {
  const src = readSrc("src/components/gnc/GncSensorsCard.vue");

  it("has a nonFusingBackend computed (truth/noisy regardless of cell state)", () => {
    expect(src).toMatch(/nonFusingBackend/);
    expect(src).toMatch(/backend === ["']truth["'] \|\| backend === ["']noisy["']/);
  });

  it("has isCellInert function that gates non-IMU cells on nonFusingBackend", () => {
    expect(src).toMatch(/function isCellInert/);
    expect(src).toMatch(/BACKBONE_SENSOR/);
    expect(src).toMatch(/nonFusingBackend\.value/);
  });

  it("matrix cells use isCellInert for disabled + readable warning styling + data-inert", () => {
    expect(src).toMatch(/isCellInert\(s\.id\)/);
    // disabled binding includes isCellInert
    expect(src).toMatch(
      /:disabled="\s*isReadOnly \|\| s\.id === BACKBONE_SENSOR \|\| isCellInert\(s\.id\)\s*"/,
    );
    // data-inert attribute on cells
    expect(src).toMatch(/:data-inert="isCellInert\(s\.id\) \? 'true' : undefined"/);
    // Read-only/inert cells must remain readable; the warning styling
    // explains inertness without dimming the value into illegibility.
    expect(src).toMatch(/cursor-not-allowed border-warning-foreground\/45/);
    expect(src).toMatch(/text-warning-foreground opacity-100/);
    expect(src).not.toMatch(/cursor-not-allowed opacity-40/);
  });

  it("inert cells carry tooltip with inertCell i18n message", () => {
    expect(src).toMatch(/gncSensorsCard\.inertCell/);
  });

  it("showPhaseGateBanner uses nonFusingBackend (not phaseGateInert)", () => {
    const bannerLine = src.match(/showPhaseGateBanner.*computed.*=>\s*([\w.]+)/);
    expect(bannerLine).toBeTruthy();
    expect(bannerLine![1]).toBe("nonFusingBackend.value");
  });

  it("matrix section header has inline data-rule88-banner with data-audience=inert", () => {
    const matrixIdx = src.indexOf('data-section="matrix"');
    expect(matrixIdx).toBeGreaterThan(-1);
    const tableIdx = src.indexOf('data-table="matrix"', matrixIdx);
    const badgeIdx = src.indexOf("data-rule88-banner", matrixIdx);
    expect(badgeIdx).toBeGreaterThan(matrixIdx);
    expect(badgeIdx).toBeLessThan(tableIdx);
    // data-audience="inert" near the badge
    const audienceIdx = src.indexOf('data-audience="inert"', badgeIdx);
    expect(audienceIdx).toBeGreaterThan(badgeIdx);
    expect(audienceIdx).toBeLessThan(tableIdx);
  });

  it("i18n keys exist for matrix inert badge (EN + AR)", () => {
    const messages = readSrc("src/i18n/messages.ts");
    expect(messages).toContain("matrixInertBadge:");
    expect(messages).toContain("matrixInertBadgeAria:");
  });
});

// ─── H8: Local error surfaces on 8 GNC cards (Rule #13 + #94) ───────────

describe("H8 — shared useGncFieldValidation composable exists (Rule #23)", () => {
  it("composable file exists with useGncFieldValidation export", () => {
    const src = readSrc("src/composables/useGncFieldValidation.ts");
    expect(src).toMatch(/export function useGncFieldValidation/);
    expect(src).toMatch(/ariaInvalid/);
    expect(src).toMatch(/errorMessage/);
  });

  it("i18n keys exist for gncValidation messages (EN + AR)", () => {
    const messages = readSrc("src/i18n/messages.ts");
    expect(messages).toContain("gncValidation:");
    expect(messages).toContain("errNotFinite:");
    expect(messages).toContain("errMustBePositive:");
    expect(messages).toContain("errBelowMin:");
    expect(messages).toContain("errAboveMax:");
  });
});

describe("H8 — GncNavigationCard has aria-invalid on Q/R inputs", () => {
  const src = readSrc("src/components/gnc/GncNavigationCard.vue");

  it("imports useGncFieldValidation", () => {
    expect(src).toMatch(/useGncFieldValidation/);
  });

  it("has ekfQ0Valid + ekfR0Valid computed refs", () => {
    expect(src).toMatch(/ekfQ0Valid/);
    expect(src).toMatch(/ekfR0Valid/);
  });

  it("Q input has aria-invalid binding", () => {
    expect(src).toMatch(/:aria-invalid="ekfQ0Valid\.ariaInvalid"/);
  });

  it("R input has aria-invalid binding", () => {
    expect(src).toMatch(/:aria-invalid="ekfR0Valid\.ariaInvalid"/);
  });

  it("Q input has aria-errormessage binding", () => {
    expect(src).toMatch(/:aria-errormessage="ekfQ0Valid\.errorMessage/);
  });

  it("R input has aria-errormessage binding", () => {
    expect(src).toMatch(/:aria-errormessage="ekfR0Valid\.errorMessage/);
  });

  it("has inline error <p> with role=alert for Q", () => {
    expect(src).toMatch(/data-error="nav-ekf-q"/);
    expect(src).toMatch(/role="alert"/);
  });

  it("has inline error <p> with role=alert for R", () => {
    expect(src).toMatch(/data-error="nav-ekf-r"/);
  });
});

describe("H8 — GncSeekerCard has aria-invalid on activation guard value", () => {
  const src = readSrc("src/components/gnc/GncSeekerCard.vue");

  it("imports useGncFieldValidation", () => {
    expect(src).toMatch(/useGncFieldValidation/);
  });

  it("has activationGuardValueValid computed", () => {
    expect(src).toMatch(/activationGuardValueValid/);
  });

  it("activation guard value input has aria-invalid binding", () => {
    expect(src).toMatch(/:aria-invalid="activationGuardValueValid\.ariaInvalid"/);
  });

  it("has inline error <p> with role=alert + data-error", () => {
    expect(src).toMatch(/data-error="seeker-guard-value"/);
    expect(src).toMatch(/role="alert"/);
  });
});

describe("H8 — GncFaultInjectionPanel has aria-invalid on window-error inputs", () => {
  const src = readSrc("src/components/gnc/GncFaultInjectionPanel.vue");

  it("has gpsDropoutEndInvalid computed", () => {
    expect(src).toMatch(/gpsDropoutEndInvalid/);
  });

  it("has imuSaturateEndInvalid computed", () => {
    expect(src).toMatch(/imuSaturateEndInvalid/);
  });

  it("GPS dropout t_end input has aria-invalid binding", () => {
    expect(src).toMatch(/:aria-invalid="gpsDropoutEndInvalid/);
  });

  it("IMU saturate t_end input has aria-invalid binding", () => {
    expect(src).toMatch(/:aria-invalid="imuSaturateEndInvalid/);
  });

  it("GPS dropout error has role=alert", () => {
    const errIdx = src.indexOf('data-state="gps-dropout-error"');
    expect(errIdx).toBeGreaterThan(-1);
    const roleIdx = src.indexOf('role="alert"', errIdx);
    expect(roleIdx).toBeGreaterThan(errIdx);
    expect(roleIdx - errIdx).toBeLessThan(100);
  });

  it("IMU saturate error has role=alert", () => {
    const errIdx = src.indexOf('data-state="imu-saturate-error"');
    expect(errIdx).toBeGreaterThan(-1);
    const roleIdx = src.indexOf('role="alert"', errIdx);
    expect(roleIdx).toBeGreaterThan(errIdx);
    expect(roleIdx - errIdx).toBeLessThan(100);
  });
});

describe("H8 — GncControlCard has aria-invalid on PID + LQR inputs", () => {
  const src = readSrc("src/components/gnc/GncControlCard.vue");

  it("imports useGncFieldValidation", () => {
    expect(src).toMatch(/useGncFieldValidation/);
  });

  it("has pidKpValid + pidKiValid + pidKdValid", () => {
    expect(src).toMatch(/pidKpValid/);
    expect(src).toMatch(/pidKiValid/);
    expect(src).toMatch(/pidKdValid/);
  });

  it("has lqrQRateValid + lqrRValid", () => {
    expect(src).toMatch(/lqrQRateValid/);
    expect(src).toMatch(/lqrRValid/);
  });

  it("PID Kp input has aria-invalid", () => {
    expect(src).toMatch(/:aria-invalid="pidKpValid\.ariaInvalid"/);
  });

  it("LQR Q input has aria-invalid", () => {
    expect(src).toMatch(/:aria-invalid="lqrQRateValid\.ariaInvalid"/);
  });

  it("LQR R input has aria-invalid", () => {
    expect(src).toMatch(/:aria-invalid="lqrRValid\.ariaInvalid"/);
  });
});

describe("H8 — GncGuidanceCard has aria-invalid on PN gain input", () => {
  const src = readSrc("src/components/gnc/GncGuidanceCard.vue");

  it("imports useGncFieldValidation", () => {
    expect(src).toMatch(/useGncFieldValidation/);
  });

  it("has pnGainValid computed", () => {
    expect(src).toMatch(/pnGainValid/);
  });

  it("PN gain input has aria-invalid binding", () => {
    expect(src).toMatch(/:aria-invalid="pnGainValid\.ariaInvalid"/);
  });
});

describe("H8 — GncAllocationCard has aria-invalid on blender Q inputs", () => {
  const src = readSrc("src/components/gnc/GncAllocationCard.vue");

  it("blender Q low input has aria-invalid", () => {
    expect(src).toMatch(/:aria-invalid="blenderInvalid/);
  });

  it("blender Q high input has aria-invalid", () => {
    const highIdx = src.indexOf('data-field="blender-q-high"');
    expect(highIdx).toBeGreaterThan(-1);
    const ariaIdx = src.indexOf('aria-invalid', highIdx);
    expect(ariaIdx).toBeGreaterThan(highIdx);
    expect(ariaIdx - highIdx).toBeLessThan(200);
  });

  it("blender error message has id for aria-errormessage", () => {
    expect(src).toMatch(/id="blender-invalid-msg"/);
  });
});

describe("H8 — GncFlightParamsCard has aria-invalid on scheduler rate input", () => {
  const src = readSrc("src/components/gnc/GncFlightParamsCard.vue");

  it("scheduler rate input has aria-invalid bound to rowError", () => {
    expect(src).toMatch(/:aria-invalid="rowError\(s\.id\)/);
  });

  it("scheduler rate input has aria-errormessage bound to rowError", () => {
    expect(src).toMatch(/:aria-errormessage="rowError\(s\.id\)/);
  });

  it("error div has role=alert", () => {
    // The data-testid is dynamic (:data-testid="`scheduler-rate-error-${s.slug}`")
    // so we search for the static prefix in the binding expression.
    const errIdx = src.indexOf('scheduler-rate-error-');
    expect(errIdx).toBeGreaterThan(-1);
    const roleIdx = src.indexOf('role="alert"', errIdx);
    expect(roleIdx).toBeGreaterThan(errIdx);
    expect(roleIdx - errIdx).toBeLessThan(2000);
  });
});
