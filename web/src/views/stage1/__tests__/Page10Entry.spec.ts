/**
 * J-R7.31.20 — Source-shape tests for the (refactored) `Page10Entry.vue`
 * HOST component.
 *
 * After the Rule #22 maintainability split, Page 1.0 became a thin
 * composition shell — the per-section logic (name, family)
 * moved to dedicated sub-components under `views/stage1/identity/`,
 * each with its own spec file. This host spec locks the contracts
 * that ARE the host's responsibility:
 *
 *   1. Composition — the host imports + mounts the 2 sub-components
 *      so a future refactor cannot accidentally drop one (which
 *      would silently lose the operator-facing surface).
 *   2. Continue gate — `canContinue` reads ONLY from the store
 *      (name non-empty + broad family selected) so the wizard footer
 *      unlock predicate is independent of sub-component re-renders.
 *   3. WizardFooter wiring — the host passes the continue gate +
 *      page list to the footer for navigation control.
 *   4. Retired comparison UI — no per-page baseline diff or reset surface
 *      may return to the vehicle authoring workspace.
 *
 * Per-section behaviour (sanitizer, broad class picker)
 * lives in the sub-component specs:
 *
 *   * `identity/__tests__/IdentityNameField.spec.ts`     — 9 tests
 *   * `identity/__tests__/IdentityFamilyPicker.spec.ts`  — broad class picker
 *
 * The detailed canonical-family refinement select was removed on
 * 2026-07-03; Page 1.0 keeps only the four broad class cards.
 * The source entry surface was also removed; new/clone entry
 * points live in Rocket Library.
 *
 * @req SR-DSN-TAXONOMY-001 SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #22 + Rule #31
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const VIEW = resolve(__dirname, "..", "Page10Entry.vue");
const MESSAGES = resolve(__dirname, "..", "..", "..", "i18n", "messages.ts");

function readView(): string {
  return readFileSync(VIEW, "utf-8");
}

function readMessages(): string {
  return readFileSync(MESSAGES, "utf-8");
}

// ───────────────────────────────────────────────────────────────────────
// Composition contracts (J-R7.31.20)
// ───────────────────────────────────────────────────────────────────────

describe("Page10Entry — composition contracts (J-R7.31.20)", () => {
  it("imports the 2 identity sub-components from views/stage1/identity/", () => {
    // Lock the import contract — a future refactor that moves a
    // sub-component to a different path would trip this guard.
    const src = readView();
    expect(src).toMatch(
      /import IdentityNameField from ["']@\/views\/stage1\/identity\/IdentityNameField\.vue["']/,
    );
    expect(src).toMatch(
      /import IdentityFamilyPicker from ["']@\/views\/stage1\/identity\/IdentityFamilyPicker\.vue["']/,
    );
    expect(
      (src.match(/from ["']@\/views\/stage1\/identity\//g) ?? []).length,
    ).toBe(2);
  });

  it("mounts each sub-component exactly once in the template (no duplication)", () => {
    const src = readView();
    // Use a regex that matches only real tag syntax (`<Foo ` with
    // trailing space OR `<Foo/>` self-close) to avoid counting
    // `<Foo>`-shaped docblock mentions. Single mount per sub-
    // component keeps the operator-facing surface deterministic.
    expect((src.match(/<IdentityNameField[\s/]/g) ?? []).length).toBe(1);
    expect((src.match(/<IdentityFamilyPicker[\s/]/g) ?? []).length).toBe(1);
    expect((src.match(/<Identity[A-Za-z]+[\s/]/g) ?? []).length).toBe(2);
  });

  it("mounts them in the operator-facing reading order: Name -> Family", () => {
    // The DOM order matters — the operator scans top-to-bottom and
    // each section depends on the previous (name is required to
    // continue). Locking
    // the order via index positions guards against a reorder that
    // would re-train operator muscle memory unintentionally.
    const src = readView();
    const idxName = src.indexOf("<IdentityNameField");
    const idxFamily = src.indexOf("<IdentityFamilyPicker");
    expect(idxName).toBeGreaterThan(-1);
    expect(idxFamily).toBeGreaterThan(idxName);
  });

  it("host body is < 100 LOC (Rule #22 maintainability target)", () => {
    // The maintainability split moved the host from 700 LOC → < 100
    // LOC. Locking the budget here forces a future contributor to
    // SPLIT FURTHER (or update this guard with rationale) rather
    // than accumulate new logic in the host.
    const src = readView();
    const lines = src.split("\n").length;
    expect(lines).toBeLessThan(100);
  });
});

describe("Page10Entry — read-only catalog reference treatment", () => {
  it("surfaces a visible read-only notice without hiding identity data", () => {
    const src = readView();

    expect(src).toMatch(/inject<Ref<boolean>>\(\s*["']wizardSigned["']/);
    expect(src).toMatch(/import \{ Lock \} from ["']lucide-vue-next["']/);
    expect(src).toContain('data-testid="identity-readonly-notice"');
    expect(src).toContain('data-testid="identity-readonly-surface"');
    expect(src).toContain("readOnlyCopyPrefix");
    expect(src).toContain("signedReadOnly");
    expect(src).toContain("readOnly");
    expect(src).toContain("outline-warning/35");
    expect(src).not.toMatch(/opacity-60|opacity-50/);

    const messages = readMessages();
    expect(messages).toMatch(/Identity and lineage are visible/);
    expect(messages).toMatch(
      /Identity and lineage belong to the signed vehicle record/,
    );
    expect(messages).toMatch(/الهويّة والنسب ظاهران/);
    expect(messages).toMatch(/الهويّة والنسب يخصّان سجل المركبة الموقّع/);
  });
});

// ───────────────────────────────────────────────────────────────────────
// Continue gate — drives wizard nav unlocking
// ───────────────────────────────────────────────────────────────────────

describe("Page10Entry — continue gate", () => {
  it("binds canContinue to name non-empty + broad family selected", () => {
    const src = readView();
    expect(src).toMatch(/canContinue\s*=\s*computed/);
    expect(src).toMatch(/vehicle\.draft\.name\.trim\(\)\.length\s*>\s*0/);
    expect(src).toMatch(/vehicle\.draft\.family\s*!==\s*null/);
    const idxCanContinue = src.indexOf("const canContinue");
    const canContinueBody = src.slice(idxCanContinue, idxCanContinue + 220);
    expect(canContinueBody).toMatch(/family/);
  });

  it("passes the continue gate to WizardFooter (drives nav unlocking)", () => {
    const src = readView();
    expect(src).toContain(
      '<WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue"',
    );
  });

  it("reads ONLY store fields (no sub-component prop dependency)", () => {
    // The gate must NOT depend on a prop or ref from any sub-component
    // — that would couple the host re-render to the sub-component's
    // internal state, defeating the maintainability split. The only
    // dependency is `vehicle.draft.name` through the Pinia
    // store singleton.
    const src = readView();
    // Negative: canContinue must not reference any of the
    // sub-component's local refs (lastDowngrade, resetInFlight, etc.)
    const idxCanContinue = src.indexOf("const canContinue");
    expect(idxCanContinue).toBeGreaterThan(-1);
    const canContinueBody = src.slice(idxCanContinue, idxCanContinue + 400);
    expect(canContinueBody).not.toMatch(
      /lastDowngrade|resetInFlight|currentGroup/,
    );
  });
});

// ───────────────────────────────────────────────────────────────────────
// Retired vehicle comparison UI
// ───────────────────────────────────────────────────────────────────────

describe("Page10Entry — retired comparison UI", () => {
  it("does not mount the removed baseline diff panel", () => {
    const src = readView();
    expect(src).not.toContain("PageDiffPanel");
    expect(src).not.toContain("Modified identity fields");
  });
});

// ───────────────────────────────────────────────────────────────────────
// Sub-component spec pointers (Rule #11 / Rule #29 cross-reference)
// ───────────────────────────────────────────────────────────────────────

describe("Page10Entry — sub-component spec pointer comments", () => {
  it("docblock references each sub-component spec for grep auditability", () => {
    // Rule #29 essential #5 — every page owns its tests. After the
    // J-R7.31.20 split, the per-section tests live in dedicated
    // spec files. The host docblock MUST point to them so a future
    // contributor opening Page 1.0 sees where the rest of the
    // coverage is at a glance.
    const src = readView();
    expect(src).toMatch(/J-R7\.31\.20/);
    expect(src).toMatch(/IdentityNameField/);
    expect(src).toMatch(/IdentityFamilyPicker/);
  });
});
