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
    if (typeof cursor === "string")
      throw new Error(`Non-leaf i18n path: ${path}`);
    cursor = cursor[part];
    if (cursor === undefined)
      throw new Error(`Missing ${locale} i18n path: ${path}`);
  }
  if (typeof cursor !== "string")
    throw new Error(`Non-string i18n path: ${path}`);
  return cursor;
}

describe("HardwareConfiguratorView hardware-preflight disclosure", () => {
  it("renders the canonical artifact role beside the Stage-6 build identity", () => {
    expect(viewSource).toContain('data-testid="hardware-preflight-disclosure"');
    expect(viewSource).toContain("artifact_role · hardware_preflight");
    expect(viewSource).toContain(
      "activeConfiguration.build_result.artifact_role",
    );
    expect(viewSource).toContain("hardwareWorkspace.firmware.preflightBody");
  });

  it("states in both locales that Burn owns mission-sliced flight firmware", () => {
    const english = message("en", "hardwareWorkspace.firmware.preflightBody");
    const arabic = message("ar", "hardwareWorkspace.firmware.preflightBody");

    expect(english).toContain(
      "hardware configuration and materialization only",
    );
    expect(english).toContain(
      "Burn later builds the mission-sliced flight firmware",
    );
    expect(english).toContain("no burn or upload authority");
    expect(arabic).toContain("Burn");
    expect(arabic).toContain("flight firmware");
    expect(arabic).toContain("سُلطَة الحَرق أو الرَفع");
  });

  it("labels every Stage-6 build action as hardware preflight, never final firmware", () => {
    expect(message("en", "hardwareWorkspace.firmware.title")).toBe(
      "Hardware preflight artifact",
    );
    expect(message("en", "hardwareWorkspace.firmware.build")).toBe(
      "Build hardware preflight",
    );
    expect(message("en", "hardwareWorkspace.firmware.downloadArtifact")).toBe(
      "Download signed hardware preflight",
    );
    expect(viewSource).not.toMatch(/final firmware/i);
  });

  it("keeps every live-target status and safety label present in English and Arabic", () => {
    const paths = [
      "hardwareWorkspace.evidence.hardware_preflight",
      "hardwareWorkspace.livePreflight.kicker",
      "hardwareWorkspace.livePreflight.title",
      "hardwareWorkspace.livePreflight.states.unavailable",
      "hardwareWorkspace.livePreflight.states.stale",
      "hardwareWorkspace.livePreflight.states.pass",
      "hardwareWorkspace.livePreflight.states.fail",
      "hardwareWorkspace.livePreflight.sourceDisclosure",
      "hardwareWorkspace.livePreflight.notCaptured",
      "hardwareWorkspace.livePreflight.notCapturedBody",
      "hardwareWorkspace.livePreflight.staleBody",
      "hardwareWorkspace.livePreflight.capture",
      "hardwareWorkspace.livePreflight.deviceStatus.ready",
      "hardwareWorkspace.livePreflight.deviceStatus.bus_unavailable",
      "hardwareWorkspace.livePreflight.deviceStatus.probe_failed",
      "hardwareWorkspace.livePreflight.deviceStatus.identity_mismatch",
      "hardwareWorkspace.livePreflight.deviceStatus.sample_invalid",
    ];

    for (const path of paths) {
      const english = message("en", path);
      const arabic = message("ar", path);
      expect(english).not.toBe(path);
      expect(arabic).not.toBe(path);
      expect(english.trim()).not.toBe("");
      expect(arabic.trim()).not.toBe("");
      expect(arabic).not.toBe(english);
    }
  });
});
