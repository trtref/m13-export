import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { MESSAGES, type Locale, type Messages } from "@/i18n/messages";

const currentDirectory = dirname(fileURLToPath(import.meta.url));
const viewSource = readFileSync(
  resolve(currentDirectory, "../HardwareConfiguratorView.vue"),
  "utf-8",
);

function message(locale: Locale, path: string): string {
  let cursor: string | Messages = MESSAGES[locale];
  for (const part of path.split(".")) {
    if (typeof cursor === "string") throw new Error(`Non-leaf path: ${path}`);
    cursor = cursor[part];
    if (cursor === undefined) {
      throw new Error(`Missing ${locale} i18n path: ${path}`);
    }
  }
  if (typeof cursor !== "string") throw new Error(`Non-string path: ${path}`);
  return cursor;
}

describe("HardwareConfiguratorView configuration purpose", () => {
  it("exposes both generated purpose values and keeps flight as store default", () => {
    expect(viewSource).toContain("CONFIGURATION_PURPOSES");
    expect(viewSource).toContain('"flight"');
    expect(viewSource).toContain('"hardware_preflight"');
    expect(viewSource).toContain(
      "activeConfiguration?.configuration.configuration_purpose",
    );
    expect(viewSource).toContain(
      '@change="changeConfigurationPurpose(purpose)"',
    );
  });

  it("locks the purpose control for signed records", () => {
    expect(viewSource).toContain(
      'data-testid="configuration-purpose-control"',
    );
    expect(viewSource).toMatch(
      /class="purpose-control"[\s\S]*?:disabled="isSigned \|\| operation !== null"/,
    );
    expect(viewSource).toContain("hardwareWorkspace.purpose.signedLock");
  });

  it("shows the bench-only no-flight-core safety boundary in English and Arabic", () => {
    expect(viewSource).toContain(
      'data-testid="configuration-purpose-safety-disclosure"',
    );
    const english = message(
      "en",
      "hardwareWorkspace.purpose.safetyDisclosure",
    );
    const arabic = message(
      "ar",
      "hardwareWorkspace.purpose.safetyDisclosure",
    );
    expect(english).toContain("bench-only");
    expect(english).toContain("no-flight-core");
    expect(english).toContain("does not waive unavailable endpoint errors");
    expect(arabic).toContain("لِلمِنَصَّة فَقَط");
    expect(arabic).toContain("بِلا نَواة طَيران");
    expect(arabic).toContain("لا يُلغِي");
  });
});
