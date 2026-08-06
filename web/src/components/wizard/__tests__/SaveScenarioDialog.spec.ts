// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.34.8 — Vitest mount suite for `SaveScenarioDialog.vue`.
//
// Five contracts pinned (see SANDBOX_MODE_PLAN.md §9 J-R7.34.8):
//
//   1. `open=false` → dialog not rendered at all.
//   2. `open=true`  → form renders with name + notes inputs + buttons.
//   3. Empty name on submit → inline validation error appears, no
//      `saved` event emitted, and `store.save` is NOT called.
//   4. Valid submit → `store.save` invoked with trimmed args; `saved`
//      event emitted with the new scenario id.
//   5. Cancel button + close icon both emit `close` (no save call).
//
// The `useScenarioStore` is exercised real but its `save()` is replaced
// with a stub via `pinia` setup so each test controls the round-trip.
//
// @req SR-DSN-SCENARIO-UI-007 Rule #29 (essential 9 / journey via DOM)
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import SaveScenarioDialog from "@/components/wizard/SaveScenarioDialog.vue";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { freshVehicleDraft } from "@/types/vehicle";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";
import { freshGncDraft } from "@/types/gnc";
import type { Scenario } from "@/types/scenario";

// Mock the API client so the store's underlying `apiCreate` returns a
// known scenario when validation passes.
vi.mock("@/api/scenarios", () => ({
  createScenario: vi.fn(),
  createScenarioFromCatalog: vi.fn(),
  listScenarios: vi.fn(),
  getScenario: vi.fn(),
  updateScenario: vi.fn(),
  deleteScenario: vi.fn(),
  runScenario: vi.fn(),
  loadTemplate: vi.fn(),
}));
vi.mock("@/api/vehicles", () => ({
  forkVehicle: vi.fn(),
}));
import { createScenario as apiCreate } from "@/api/scenarios";
const mockedCreate = apiCreate as ReturnType<typeof vi.fn>;

function makeScenario(overrides: Partial<Scenario> = {}): Scenario {
  return {
    id: "sc-001",
    name: "baseline",
    notes: "",
    createdAt: "2026-05-24T12:00:00Z",
    updatedAt: "2026-05-24T12:00:00Z",
    lastRunId: null,
    vehicleDraft: freshVehicleDraft(),
    missionDraft: freshSimulationScenarioDraft(),
    gncDraft: freshGncDraft(),
    ...overrides,
  };
}

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  mockedCreate.mockReset();
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.restoreAllMocks();
});

function mountDialog(open: boolean): VueWrapper {
  return mount(SaveScenarioDialog, { props: { open } });
}

function mountDialogWith(props: {
  open: boolean;
  defaultName?: string;
}): VueWrapper {
  return mount(SaveScenarioDialog, { props });
}

describe("SaveScenarioDialog — open=false", () => {
  it("test #1: does not render the dialog when open=false", () => {
    wrapper = mountDialog(false);
    expect(wrapper.find('[data-testid="save-scenario-dialog"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="save-scenario-form"]').exists()).toBe(
      false,
    );
  });
});

describe("SaveScenarioDialog — open=true", () => {
  it("test #2: renders form with name + notes inputs and submit button", () => {
    wrapper = mountDialog(true);
    expect(wrapper.find('[data-testid="save-scenario-dialog"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="save-scenario-form"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="save-scenario-name"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="save-scenario-notes"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="save-scenario-submit"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="save-scenario-cancel"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="save-scenario-close"]').exists()).toBe(
      true,
    );
  });
});

describe("SaveScenarioDialog — submit validation", () => {
  it("test #3: blank name shows validation error and does not call save", async () => {
    wrapper = mountDialog(true);
    const form = wrapper.find('[data-testid="save-scenario-form"]');
    await form.trigger("submit");
    await wrapper.vm.$nextTick();
    const err = wrapper.find('[data-testid="save-scenario-error"]');
    expect(err.exists()).toBe(true);
    expect(err.text()).toContain("Name is required");
    expect(mockedCreate).not.toHaveBeenCalled();
    // No `saved` emit either.
    expect(wrapper.emitted("saved")).toBeUndefined();
  });

  it("whitespace-only name is treated as blank", async () => {
    wrapper = mountDialog(true);
    const nameInput = wrapper.find<HTMLInputElement>(
      '[data-testid="save-scenario-name"]',
    );
    await nameInput.setValue("   ");
    await wrapper.find('[data-testid="save-scenario-form"]').trigger("submit");
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-testid="save-scenario-error"]').exists()).toBe(
      true,
    );
    expect(mockedCreate).not.toHaveBeenCalled();
  });
});

describe("SaveScenarioDialog — happy path", () => {
  it("test #4: valid submit calls store.save with trimmed args + emits saved", async () => {
    mockedCreate.mockResolvedValue(makeScenario({ id: "sc-saved" }));
    wrapper = mountDialog(true);
    await wrapper
      .find<HTMLInputElement>('[data-testid="save-scenario-name"]')
      .setValue("  My Scenario  ");
    await wrapper
      .find<HTMLTextAreaElement>('[data-testid="save-scenario-notes"]')
      .setValue(" notes here ");
    await wrapper.find('[data-testid="save-scenario-form"]').trigger("submit");
    await flushPromises();
    expect(mockedCreate).toHaveBeenCalledTimes(1);
    const body = mockedCreate.mock.calls[0][0] as {
      name: string;
      notes: string;
    };
    expect(body.name).toBe("My Scenario");
    expect(body.notes).toBe("notes here");
    // Saved event emitted with the new id.
    const events = wrapper.emitted("saved");
    expect(events).toBeDefined();
    expect(events![0]).toEqual(["sc-saved"]);
  });

  it("store-side error surfaces inline and aborts the save (no saved emit)", async () => {
    mockedCreate.mockRejectedValue(new Error("server kaboom"));
    wrapper = mountDialog(true);
    await wrapper
      .find<HTMLInputElement>('[data-testid="save-scenario-name"]')
      .setValue("x");
    await wrapper.find('[data-testid="save-scenario-form"]').trigger("submit");
    await flushPromises();
    const err = wrapper.find('[data-testid="save-scenario-error"]');
    expect(err.exists()).toBe(true);
    expect(err.text()).toContain("server kaboom");
    expect(wrapper.emitted("saved")).toBeUndefined();
  });
});

describe("SaveScenarioDialog — cancel + close paths", () => {
  it("test #5: cancel button emits close (no save called)", async () => {
    wrapper = mountDialog(true);
    await wrapper.find('[data-testid="save-scenario-cancel"]').trigger("click");
    expect(wrapper.emitted("close")).toBeDefined();
    expect(wrapper.emitted("close")!.length).toBe(1);
    expect(mockedCreate).not.toHaveBeenCalled();
  });

  it("close (X) button also emits close", async () => {
    wrapper = mountDialog(true);
    await wrapper.find('[data-testid="save-scenario-close"]').trigger("click");
    expect(wrapper.emitted("close")).toBeDefined();
  });

  it("store registration is exercised (no instantiation error)", () => {
    // Defensive: mounting the dialog must not throw because of a
    // Pinia setup mismatch. Confirms the store is reachable inside
    // the component's setup function.
    wrapper = mountDialog(true);
    const store = useScenarioStore();
    expect(store).toBeDefined();
    expect(typeof store.save).toBe("function");
  });
});

// ───────────────────────────────────────────────────────────────────────
// J-R7.31.16 — invisible-char sanitization (Rule #15 converse fix)
//
// SaveScenarioDialog used to call `name.value.trim()` on submit, which
// strips edge whitespace but lets invisible Unicode (U+200E LRM, U+2028
// LINE SEPARATOR, U+2060 WORD JOINER, etc.) through to the audit hash.
// Two scenarios named "My Test" — one typed, one pasted from a PDF —
// would land in the library as distinct records with different SHA-256
// hashes. Page 1.0 closed the same bug class in 2026-05-23 (Bug #1);
// the J-R7.31.16 audit extracted the helper into `@/lib/sanitizeName`
// and applied it here too. These tests pin the wiring contract.
// ───────────────────────────────────────────────────────────────────────

describe("SaveScenarioDialog — sanitizeName wiring (J-R7.31.16)", () => {
  it("imports the shared sanitizeName helper from @/lib/sanitizeName", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const src = readFileSync(
      resolve(__dirname, "..", "SaveScenarioDialog.vue"),
      "utf-8",
    );
    expect(src).toMatch(
      /import\s+\{\s*sanitizeName\s*\}\s+from\s+'@\/lib\/sanitizeName'/,
    );
  });

  it("submit handler calls sanitizeName before trim", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const src = readFileSync(
      resolve(__dirname, "..", "SaveScenarioDialog.vue"),
      "utf-8",
    );
    // Order matters — sanitize first so a paste like "My\u2028Test"
    // collapses the LINE SEPARATOR to a space BEFORE trim runs.
    // Locking the exact call shape catches a regression that
    // re-orders or drops the sanitize step.
    expect(src).toMatch(/sanitizeName\(name\.value\)\.trim\(\)/);
  });

  it("rejects a name made entirely of invisible chars (paste-only-zwsp guard)", async () => {
    // Behavioural contract — a paste of only invisible chars
    // (e.g. someone copy-pastes from a WhatsApp link preview that
    // is all bidi marks + ZWSP) becomes "" after sanitize+trim and
    // the form correctly shows the "Name is required" error
    // instead of saving a record with an empty visible name.
    wrapper = mountDialog(true);
    const nameInput = wrapper.find<HTMLInputElement>(
      '[data-testid="save-scenario-name"]',
    );
    // ZWSP + LRM + BOM — all invisible. The visible text on
    // screen is "" so the operator's expectation is "blank".
    await nameInput.setValue("\u200B\u200E\uFEFF");
    await wrapper.find('[data-testid="save-scenario-form"]').trigger("submit");
    await wrapper.vm.$nextTick();
    const err = wrapper.find('[data-testid="save-scenario-error"]');
    expect(err.exists()).toBe(true);
    expect(err.text()).toContain("Name is required");
    expect(mockedCreate).not.toHaveBeenCalled();
  });

  it("sanitises a PDF-pasted name before saving (hash-stability live test)", async () => {
    // The Layla story (Rule #31 audit narrative). She pastes a
    // name from a PDF that smuggled U+2028 between two words;
    // pre-fix the server-side audit hash would diverge from the
    // user-typed equivalent. Now both paths produce the same
    // sanitised payload sent to `store.save`.
    mockedCreate.mockResolvedValue(makeScenario({ id: "sc-pdf" }));
    wrapper = mountDialog(true);
    const nameInput = wrapper.find<HTMLInputElement>(
      '[data-testid="save-scenario-name"]',
    );
    // PDF-style paste: "Falcon-9\u2028Block-5" — visually
    // "Falcon-9 Block-5", binary carries U+2028.
    await nameInput.setValue("Falcon-9\u2028Block-5");
    await wrapper.find('[data-testid="save-scenario-form"]').trigger("submit");
    await flushPromises();
    expect(mockedCreate).toHaveBeenCalledTimes(1);
    const body = mockedCreate.mock.calls[0][0] as {
      name: string;
      notes: string;
    };
    // Sanitised + trimmed: U+2028 → space, no edge whitespace.
    // Hash collides with a hand-typed "Falcon-9 Block-5".
    expect(body.name).toBe("Falcon-9 Block-5");
    // No invisible code points smuggled into the persisted name.
    expect(body.name).not.toMatch(
      /[\n\r\t\u00AD\u180E\u200B\u200E\u200F\u202A-\u202E\u2028\u2029\u2060\uFEFF]/,
    );
  });
});

// \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
// J-CAT-SAVE (2026-06-21) \u2014 defaultName prop for contextual triggers
// \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
describe("SaveScenarioDialog \u2014 defaultName prop", () => {
  it("seeds the name input on open when a defaultName is provided", () => {
    wrapper = mountDialogWith({
      open: true,
      defaultName: "Qabthah1 \u2014 aero_coeffs.csv.edited",
    });
    const nameInput = wrapper.find<HTMLInputElement>(
      '[data-testid="save-scenario-name"]',
    );
    expect(nameInput.element.value).toBe(
      "Qabthah1 \u2014 aero_coeffs.csv.edited",
    );
  });

  it("submits the seeded name verbatim when the operator accepts the default", async () => {
    mockedCreate.mockResolvedValue(makeScenario({ id: "sc-default" }));
    wrapper = mountDialogWith({
      open: true,
      defaultName: "Qabthah1 \u2014 aero_coeffs.csv.edited",
    });
    await wrapper.find('[data-testid="save-scenario-form"]').trigger("submit");
    await flushPromises();
    expect(mockedCreate).toHaveBeenCalledTimes(1);
    const body = mockedCreate.mock.calls[0][0] as { name: string };
    expect(body.name).toBe("Qabthah1 \u2014 aero_coeffs.csv.edited");
  });

  it("clamps a too-long defaultName to the 128-char Pydantic ceiling", () => {
    const longName = "X".repeat(200);
    wrapper = mountDialogWith({ open: true, defaultName: longName });
    const nameInput = wrapper.find<HTMLInputElement>(
      '[data-testid="save-scenario-name"]',
    );
    expect(nameInput.element.value.length).toBe(128);
  });

  it("preserves blank-default legacy behaviour when no defaultName is given", () => {
    wrapper = mountDialog(true);
    const nameInput = wrapper.find<HTMLInputElement>(
      '[data-testid="save-scenario-name"]',
    );
    expect(nameInput.element.value).toBe("");
  });
});
