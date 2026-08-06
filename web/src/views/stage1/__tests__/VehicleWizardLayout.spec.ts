/**
 * Vehicle workspace shell source contracts.
 *
 * The catalog is the only entry point for a reference vehicle. A reference is
 * read-only until the operator creates a fork; the fork is then edited directly.
 * The retired baseline-diff modal, counter, title suffix, and page roll-ups must
 * never be reintroduced into the vehicle workspace.
 */
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const VIEW = resolve(__dirname, "..", "VehicleWizardLayout.vue");
const STAGE1_DIR = resolve(__dirname, "..");

function readView(): string {
  return readFileSync(VIEW, "utf-8");
}

function stage1VueSources(dir = STAGE1_DIR): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = resolve(dir, entry.name);
    if (entry.isDirectory()) {
      return entry.name === "__tests__" ? [] : stage1VueSources(path);
    }
    return entry.isFile() && entry.name.endsWith(".vue") ? [path] : [];
  });
}

describe("Vehicle workspace — retired baseline-diff UI", () => {
  it("contains no modal, counter button, modified suffix, or diff computation", () => {
    const src = readView();
    expect(src).not.toContain("WizardDiffModal");
    expect(src).not.toContain("useDraftDiff");
    expect(src).not.toContain('data-testid="wizard-diff-button"');
    expect(src).not.toContain('data-testid="wizard-modified-suffix"');
    expect(src).not.toMatch(
      /\bmodifiedCount\b|\bdiffModalOpen\b|\bdraftDiff\b/,
    );
  });

  it("does not provide any retired vehicle diff context", () => {
    const src = readView();
    expect(src).not.toContain("wizardDiffSuppressed");
    expect(src).not.toContain('provide("draftDiff"');
  });

  it("does not mount diff panels or modified badges on any vehicle page", () => {
    for (const path of stage1VueSources()) {
      const src = readFileSync(path, "utf-8");
      expect(src, path).not.toMatch(
        /(?:import\s+)?(?:ModifiedBadge|PageDiffPanel|WizardDiffModal)/,
      );
    }
  });
});

describe("Vehicle workspace — catalog and fork contract", () => {
  it("locks catalog references and keeps explicit fork/variant actions", () => {
    const src = readView();
    expect(src).toMatch(/const isCatalogReferenceLocked = computed/);
    expect(src).toMatch(/provide\("wizardLocked", isWizardLocked\)/);
    expect(src).toMatch(/provide\("wizardSigned", isWizardLocked\)/);
    expect(src).toMatch(/import SaveVehicleVariantDialog/);
    expect(src).toMatch(/const canSaveVehicleVariant = computed/);
    expect(src).toContain('data-testid="wizard-save-vehicle-variant-button"');
    expect(src).toMatch(/<SaveVehicleVariantDialog/);
  });

  it("does not restore the removed intermediate customize workflow", () => {
    const src = readView();
    expect(src).not.toMatch(/async function customizeReferenceScenario/);
    expect(src).not.toMatch(
      /scenarioStore\.createFromCatalog\(rocketId, "customize"/,
    );
    expect(src).not.toContain('data-testid="wizard-customize-scenario-button"');
  });

  it("uses the signed vehicle record as variant source before catalog provenance", () => {
    const src = readView();
    expect(src).toMatch(/const vehicleVariantSourceRocketId = computed/);
    expect(src).toMatch(/const vehicleVariantSourceVehicleId = computed/);
    expect(src).toMatch(
      /vehicle\.signedAt !== null && vehicle\.serverId !== null[\s\S]*\? vehicle\.serverId/,
    );
    expect(src).toMatch(/t\("wizardChrome\.cloneToEdit"\)/);
  });

  it("does not auto-create a record while a catalog reference is locked", () => {
    const src = readView();
    expect(src).toMatch(/watch\(\s*isCatalogReferenceLocked/);
    expect(src).toMatch(/if \(!locked\) void vehicle\.ensureCreated\(\)/);
  });

  it("detaches a catalog pointer only after an authoritative fork exists", () => {
    const src = readView();
    expect(src).toMatch(/const isForkRecord = vehicle\.isForkWorkspace/);
    expect(src).toMatch(/vehicle\.parentVehicleId !== null/);
    expect(src).toMatch(/vehicle\.variantOfRocketId !== null/);
    expect(src).toMatch(/vehicle\.rehydrateServerRecord\(\)/);
    expect(src).toMatch(
      /scenarioStore\.detachCatalogPointerForVehicleRecord\(\)/,
    );
    expect(src).not.toMatch(/vehicle\.signedAt !== null \|\| isForkRecord/);
  });
});

describe("Vehicle workspace — stable shell", () => {
  it("labels the page position without claiming a fixed approval count", () => {
    const src = readView();
    expect(src).toContain('data-testid="wizard-page-position">1 / 8');
    expect(src).not.toMatch(/pipelineCounter", \{ done: 1, total: 8 \}/);
  });

  it("records the initially opened authoring route for Rule #82 coverage", () => {
    const src = readView();
    expect(src).toMatch(
      /watch\(\s*\(\) =>[\s\S]*?route\.meta\?\.wizardSlug[\s\S]*?vehicle\.serverId[\s\S]*?recordCurrentVehiclePageVisit\(slug\);[\s\S]*?\{ immediate: true \},\s*\);/,
    );
  });

  it("does not manufacture page-visit records for a locked catalog reference", () => {
    const src = readView();
    expect(src).toMatch(
      /async function recordCurrentVehiclePageVisit[\s\S]*?isCatalogReferenceLocked\.value && !vehicle\.serverId[\s\S]*?return;[\s\S]*?vehicle\.recordVisit/,
    );
    expect(src).toMatch(
      /route\.meta\?\.wizardSlug[\s\S]*?vehicle\.serverId[\s\S]*?isCatalogReferenceLocked\.value/,
    );
  });

  it("keeps the vehicle name truncation and narrow-screen containment", () => {
    const src = readView();
    expect(src).toContain(
      '<div class="min-w-0 max-w-full space-y-4 overflow-x-hidden">',
    );
    expect(src).toContain('data-testid="wizard-title-name"');
    expect(src).toMatch(/<span\s+class="min-w-0 truncate"/);
    expect(src).toMatch(/:title="titleText"/);
  });

  it("recovers incomplete catalog clones reactively", () => {
    const src = readView();
    expect(src).toMatch(/function requestCatalogCloneRecovery\(\)/);
    expect(src).toMatch(/catalogRecoveryInFlight/);
    expect(src).toMatch(/vehicle\.draft\.aerodynamics !== null/);
    expect(src).toMatch(/vehicle\.draft\.thermal !== null/);
  });
});
