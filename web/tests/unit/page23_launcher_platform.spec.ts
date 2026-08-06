/**
 * `Page23LaunchSetup.vue` — launcher-platform integration coverage
 * (J-R7.21.15).
 *
 * Source-text contract checks confirming the page hosts the new
 * `LauncherTypePicker` + `BaseLauncherForm` and wires the picker
 * selection through to `mission.draft.launchMode.launcher_type` (the
 * Pydantic field added in J-R7.21.14).
 *
 * Coverage map (≥ 10 required):
 *
 *   1. Imports `LauncherTypePicker` + `BaseLauncherForm` from
 *      `@/components/wizard/launchers/`.
 *   2. Imports `LauncherArchetype` from `@/types/rocket`.
 *   3. Imports `freshLaunchModeSpec` + `LaunchModeSpec` from
 *      `@/types/simulationScenario` (the J-R7.21.14 wiring).
 *   4. Page title presents the focused "Launch setup." task.
 *   5. Renders the `LauncherTypePicker` element bound to
 *      `:selected="launcherType"` with `@select="selectLauncherType"`.
 *   6. Renders the `BaseLauncherForm` element bound to
 *      `:archetype="launcherType"`.
 *   7. `launcherType` computed reads `launchMode.value.launcher_type`.
 *   8. `selectLauncherType` patches `mission.update({ launchMode: ... })`.
 *   9. `data-testid="launcher-section"` exists on the new section.
 *  10. The legacy tower attitude / azimuth section still ships (no
 *      regression — the page is a SUPERSET of its v2.0 self).
 *  11. The wizard slug stays `launch-setup` (URL stability — no router
 *      breakage; verified by reading the router config separately).
 *  12. `BaseLauncherForm` carries the J-R7.21.16 placeholder note so
 *      operators see what's coming next without a stale "TODO" string.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..");

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), "utf-8");
}

function stripComments(src: string): string {
  return src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
}

const PAGE_SRC = readSrc("src/views/stage2/Page23LaunchSetup.vue");
const PAGE_CODE = stripComments(PAGE_SRC);
const FORM_SRC = readSrc(
  "src/components/wizard/launchers/BaseLauncherForm.vue",
);
const ROUTER_SRC = readSrc("src/router/index.ts");
const MESSAGES_SRC = readSrc("src/i18n/messages.ts");
const LAYOUT_SRC = readSrc("src/views/stage2/MissionWizardLayout.vue");

// ───────────────────────────────────────────────────────────────────
// 1-3. Imports (cross-language SSOT — J-R7.21.14)
// ───────────────────────────────────────────────────────────────────

describe("Page23LaunchSetup — imports", () => {
  it("imports LauncherTypePicker", () => {
    expect(PAGE_SRC).toMatch(
      /import\s+LauncherTypePicker\s+from\s+['"]@\/components\/wizard\/launchers\/LauncherTypePicker\.vue['"]/,
    );
  });

  it("imports BaseLauncherForm", () => {
    expect(PAGE_SRC).toMatch(
      /import\s+BaseLauncherForm\s+from\s+['"]@\/components\/wizard\/launchers\/BaseLauncherForm\.vue['"]/,
    );
  });

  it("imports the launcher preview rail for the mobile inline surface", () => {
    expect(PAGE_SRC).toMatch(
      /import\s+LaunchPlatformPreviewRail\s+from\s+['"]@\/components\/wizard\/launchers\/LaunchPlatformPreviewRail\.vue['"]/,
    );
  });

  it("imports LauncherArchetype from @/types/rocket", () => {
    // Either plain `import type { LauncherArchetype }` or a mixed
    // value/type import like `import { LAUNCHER_ARCHETYPES, type LauncherArchetype }`
    // (J-R7.21.19 — needed once we also import LAUNCHER_ARCHETYPES for
    // the disabled-Set computation).
    expect(PAGE_SRC).toMatch(
      /import\s*(type\s*)?\{[^}]*\bLauncherArchetype\b[^}]*\}\s*from\s*['"]@\/types\/rocket['"]/,
    );
  });

  it("imports freshLaunchModeSpec + LaunchModeSpec from @/types/simulationScenario", () => {
    expect(PAGE_SRC).toMatch(
      /import\s*\{[^}]*\bfreshLaunchModeSpec\b[^}]*\}\s*from\s*['"]@\/types\/simulationScenario['"]/,
    );
    expect(PAGE_SRC).toMatch(/\bLaunchModeSpec\b/);
  });
});

// ───────────────────────────────────────────────────────────────────
// 4-6. Template content
// ───────────────────────────────────────────────────────────────────

describe("Page23LaunchSetup — template", () => {
  it('uses the focused page title "Launch setup." (i18n: stage2.page23.title)', () => {
    // The title is i18n-bound now; the literal lives in the catalogue.
    expect(PAGE_SRC).toMatch(/t\(["']stage2\.page23\.title["']\)/);
    expect(MESSAGES_SRC).toMatch(
      /page23:\s*\{[\s\S]*?title:\s*["']Launch setup\./,
    );
  });

  it("renders the LauncherTypePicker element bound to launcherType", () => {
    expect(PAGE_SRC).toMatch(
      /<LauncherTypePicker[\s\S]*?:selected="launcherType"[\s\S]*?@select="selectLauncherType"/,
    );
  });

  it("renders the BaseLauncherForm element bound to archetype", () => {
    expect(PAGE_SRC).toMatch(
      /<BaseLauncherForm[\s\S]*?:archetype="launcherType"/,
    );
  });

  it('declares data-testid="launcher-section" on the new section', () => {
    expect(PAGE_SRC).toContain('data-testid="launcher-section"');
  });

  it("keeps the legacy tower-geometry section (no regression)", () => {
    // The Attitude + Azimuth inputs still exist below the launcher block.
    expect(PAGE_SRC).toContain('id="setup-attitude"');
    expect(PAGE_SRC).toContain('id="setup-azimuth"');
  });

  it("keeps the footer in normal flow so it cannot cover launcher cards", () => {
    expect(PAGE_SRC).toContain("<WizardFooter");
    expect(PAGE_SRC).toContain(':can-continue="canContinue"');
    expect(PAGE_SRC).not.toMatch(
      /<WizardFooter[^>]*:can-continue="canContinue"[^>]*\bsticky\b/,
    );
  });

  it("renders an explicit launcher action path next to backend validation", () => {
    expect(PAGE_SRC).toContain('data-testid="launcher-action-path"');
    expect(PAGE_SRC).toMatch(/launcherActionStatus/);
    expect(MESSAGES_SRC).toMatch(/actionStatusPick:/);
    expect(MESSAGES_SRC).toMatch(/continueToTarget:/);
  });

  it("renders a compact mobile launcher preview before the remaining setup fields", () => {
    expect(PAGE_SRC).toContain('data-testid="launcher-mobile-preview"');
    expect(PAGE_SRC).toMatch(
      /<section[\s\S]*?data-testid="launcher-mobile-preview"[\s\S]*?<LaunchPlatformPreviewRail\s+compact\s*\/>[\s\S]*?<BaseLauncherForm/,
    );
    expect(PAGE_SRC).toMatch(/class="[^"]*\blg:hidden\b/);
  });

  it("keeps the launcher right rail desktop-only so mobile context stays inline", () => {
    expect(LAYOUT_SRC).toMatch(/const\s+rightRailClass\s*=\s*computed/);
    expect(LAYOUT_SRC).toMatch(
      /rightRailMode\.value\s*===\s*["']launcher3d["'][\s\S]*?["']hidden lg:block lg:col-span-5["']/,
    );
    expect(LAYOUT_SRC).toMatch(/<aside[\s\S]*?:class="rightRailClass"/);
  });
});

// ───────────────────────────────────────────────────────────────────
// 7-8. Store wiring (the bit that ships data to the FastAPI Pydantic
// LaunchModeSpec)
// ───────────────────────────────────────────────────────────────────

describe("Page23LaunchSetup — store wiring", () => {
  it("launcherType computed reads launcher_type from launchMode", () => {
    expect(PAGE_SRC).toMatch(
      /const\s+launcherType\s*=\s*computed[\s\S]*?launchMode\.value\.launcher_type/,
    );
  });

  it("selectLauncherType patches mission.update with the new archetype", () => {
    expect(PAGE_SRC).toMatch(
      /function\s+selectLauncherType[\s\S]*?mission\.update\(\s*\{[\s\S]*?launchMode:\s*switchLauncherArchetype\(launchMode\.value,\s*value\)/,
    );
  });

  it("materialises launchMode lazily via freshLaunchModeSpec when null", () => {
    expect(PAGE_SRC).toMatch(
      /mission\.draft\.launchMode\s*\?\?\s*freshLaunchModeSpec\(\)/,
    );
  });

  it("requires a selected mode-compatible launcher before continuing", () => {
    expect(PAGE_SRC).toMatch(
      /const\s+canContinue\s*=\s*computed\([\s\S]*?launcherType\.value\s*!==\s*null[\s\S]*?selectedModeCompatible\.value/,
    );
  });
});

// ───────────────────────────────────────────────────────────────────
// 9. Router stability — slug stays `launch-setup`
// ───────────────────────────────────────────────────────────────────

describe("Page23LaunchSetup — router slug stability", () => {
  it("router maps the launch-setup slug to Page23LaunchSetup", () => {
    expect(ROUTER_SRC).toMatch(
      /case\s+['"]launch-setup['"]\s*:\s*[\s\S]{0,80}return\s+['"]Page23LaunchSetup['"]/,
    );
  });
});

// ───────────────────────────────────────────────────────────────────
// 10. BaseLauncherForm placeholder note
// ───────────────────────────────────────────────────────────────────

describe("Page23LaunchSetup — launch-mode disabled-set + catalog hint wiring", () => {
  it("imports the vehicle-binding authority + rocket catalog store", () => {
    expect(PAGE_SRC).toMatch(
      /import\s+\{\s*useMissionVehicleBindingStore\s*\}\s*from\s*['"]@\/stores\/useMissionVehicleBindingStore['"]/,
    );
    expect(PAGE_SRC).toMatch(
      /import\s+\{\s*useRocketStore\s*\}\s*from\s*['"]@\/stores\/useRocketStore['"]/,
    );
  });

  it("imports LAUNCHER_ARCHETYPES (used to compute the disabled set)", () => {
    expect(PAGE_SRC).toMatch(
      /import\s*\{[^}]*\bLAUNCHER_ARCHETYPES\b[^}]*\}\s*from\s*['"]@\/types\/rocket['"]/,
    );
  });

  it("does not reintroduce the deleted page-local launch-mode map", () => {
    // Behavioural coverage for mode gating lives in
    // `page23_signed_frozen.spec.ts`; this source guard only prevents the
    // stale duplicate constant from coming back in executable code.
    expect(PAGE_CODE).not.toMatch(/\bLAUNCH_MODE_ALLOWED_ARCHETYPES\b/);
    expect(PAGE_CODE).toMatch(/fetchLauncherList/);
    expect(PAGE_CODE).toMatch(/applicableLaunchModes/);
  });

  it("computes disabledArchetypes from launch mode, not rocket applicable_launcher_types", () => {
    expect(PAGE_SRC).toMatch(
      /modeApplicableArchetypes[\s\S]*?launchMode\.value\.mode/,
    );
    expect(PAGE_SRC).toMatch(
      /disabledArchetypes[\s\S]*?LAUNCHER_ARCHETYPES\.filter\([\s\S]*?modeApplicableArchetypes\.value\.includes/,
    );
  });

  it("resolves rocket id from the signed vehicle↔scenario binding", () => {
    // The scenario must not infer identity from a mutable cloneSource or a
    // fleet default. Rule #75's binding is authoritative.
    expect(PAGE_SRC).toMatch(
      /resolvedRocketId[\s\S]*?physics\.binding\.rocketModelId/,
    );
  });

  it("triggers rocketStore.propertiesFor when the resolved id changes", () => {
    expect(PAGE_SRC).toMatch(/rocketStore\.propertiesFor\(/);
    expect(PAGE_SRC).toMatch(/immediate:\s*true/);
  });

  it("computes applicableArchetypes from rocketStore.propertiesById[id]", () => {
    expect(PAGE_SRC).toMatch(
      /applicableArchetypes[\s\S]*?rocketStore\.propertiesById\[id\][\s\S]*?applicable_launcher_types/,
    );
  });

  it("passes the launcher disabled-set to LauncherTypePicker via :disabled", () => {
    // J-R7.21.21-F4 — the binding is now `pickerDisabled`, which wraps the
    // launch-mode `disabledArchetypes` set when unsigned and disables every
    // archetype when the mission is signed/frozen.
    expect(PAGE_SRC).toMatch(
      /<LauncherTypePicker[\s\S]*?:disabled="pickerDisabled"/,
    );
    expect(PAGE_SRC).toMatch(/pickerDisabled[\s\S]*?disabledArchetypes\.value/);
  });

  it("shows the Rule #18 applicability hint when applicable is non-empty", () => {
    expect(PAGE_SRC).toContain('data-testid="applicable-launcher-hint"');
    expect(PAGE_SRC).toMatch(/Rule\s*#18/);
  });

  it("shows the launch-mode hint beside the picker", () => {
    expect(PAGE_SRC).toContain('data-testid="launch-mode-archetype-hint"');
    expect(PAGE_SRC).toMatch(/modeApplicableArchetypes\.join/);
  });
});

describe("BaseLauncherForm — J-R7.21.16 schema-driven editor", () => {
  it("wires the schema-driven config editor (J-R7.21.16 G4 closure)", () => {
    // J-R7.21.16 superseded the J-R7.21.15 display-only placeholder with the
    // real per-field `LauncherConfigForm`. The section testid is now
    // `launcher-base-form`; the editor component is mounted below it.
    expect(FORM_SRC).toContain('data-testid="launcher-base-form"');
    expect(FORM_SRC).toContain("LauncherConfigForm");
    expect(FORM_SRC).toMatch(/J-R7\.21\.16/);
  });

  it("exposes the per-archetype info table covering all 10 ids", () => {
    const ids = [
      "free_body",
      "rail",
      "tube",
      "soft_tube",
      "canister_vls",
      "silo",
      "tel",
      "tower",
      "aircraft_pylon",
      "aircraft_rail",
    ] as const;
    for (const id of ids) {
      // Each id is a key in ARCHETYPE_INFO.
      expect(FORM_SRC).toMatch(new RegExp(`${id}:\\s*\\{`));
    }
  });

  it("renders an aria-live region so screen readers announce the change", () => {
    expect(FORM_SRC).toContain('aria-live="polite"');
  });
});
