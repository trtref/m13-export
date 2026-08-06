import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const __dirname = dirname(fileURLToPath(import.meta.url));
const layoutSource = readFileSync(
  resolve(__dirname, "../HardwareWizardLayout.vue"),
  "utf-8",
);

describe("HardwareWizardLayout unified-workspace shell", () => {
  it("does not create or mutate local authoring state on deep-link mount", () => {
    expect(layoutSource).not.toContain("useHardwareStore");
    expect(layoutSource).not.toContain("ensureCreated");
    expect(layoutSource).not.toContain("onMounted");
  });

  it("gives the canonical workspace the full stage width without retired rails", () => {
    expect(layoutSource).toContain('data-testid="hardware-stage-masthead"');
    expect(layoutSource).toContain('data-testid="hardware-workspace-main"');
    expect(layoutSource).toContain("<WizardRouteOutlet />");
    expect(layoutSource).not.toContain("<h1");
    expect(layoutSource).not.toContain("grid-cols-12");
  });
});
