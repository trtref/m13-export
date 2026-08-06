/**
 * R3.8.4 + R3.8.5 + R3.8.6 — Source-shape tests for `Page22LaunchSite.vue`.
 *
 * Locks four consumer-side contracts:
 *
 *   1. The page imports the canonical mission types — `LaunchModeSpec`,
 *      `freshLaunchModeSpec` — no parallel/local definitions.
 *   2. The picker renders one button per launch mode (`ground`, `air`,
 *      `ship`) with the canonical `data-testid` Playwright keys off.
 *   3. The Air-launch form surfaces the carrier_* + release_* fields.
 *   4. The Ship-launch form surfaces the deck_* + vessel_* + launcher_*
 *      + canister_* fields.
 *
 * Same source-text pattern as `compliance_dashboard.spec.ts` because
 * `@vue/test-utils` is not installed in this repo.
 *
 * @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { MESSAGES } from "@/i18n/messages";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const VIEW = resolve(__dirname, "..", "stage2", "Page22LaunchSite.vue");

function readView(): string {
  return readFileSync(VIEW, "utf-8");
}

describe("Page22LaunchSite — type imports", () => {
  it("uses the canonical mission-types factory (no local fork)", () => {
    const src = readView();
    expect(src).toMatch(/from ["']@\/types\/simulationScenario["']/);
    expect(src).toContain("freshLaunchModeSpec");
    expect(src).toContain("LaunchModeSpec");
    expect(src).toContain("LaunchSiteSpec");
  });

  it("reads + writes launchMode through the mission store", () => {
    const src = readView();
    // Read path
    expect(src).toContain("mission.draft.launchMode");
    // Write path: every patch goes through `mission.update({ launchMode: ... })`
    expect(src).toContain("mission.update({ launchMode:");
  });
});

describe("Page22LaunchSite — mode picker", () => {
  it("renders all three launch modes with canonical testids", () => {
    const src = readView();
    expect(src).toContain('data-testid="launch-mode-section"');
    // Three radio buttons keyed by mode value
    expect(src).toContain("`launch-mode-${m.value}`");
    // The LAUNCH_MODES tuple covers the full union
    expect(src).toMatch(/value: ["']ground["']/);
    expect(src).toMatch(/value: ["']air["']/);
    expect(src).toMatch(/value: ["']ship["']/);
  });

  it("uses ARIA radiogroup semantics for accessibility", () => {
    const src = readView();
    expect(src).toContain('role="radiogroup"');
    expect(src).toContain('role="radio"');
    expect(src).toContain(':aria-checked="currentMode === m.value"');
  });

  it("uses the emphasized glow-card styling shared with the other wizard pickers", () => {
    const src = readView();
    expect(src).toContain("ring-2 ring-accent/50");
    expect(src).toContain(
      "shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.42),0_0_30px_rgba(79,184,214,0.22)]",
    );
    expect(src).toContain("isPresetActive(p)");
    expect(src).toContain(
      "focus-within:shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_28px_rgba(79,184,214,0.18)]",
    );
  });
});

describe("Page22LaunchSite — Air-launch form (R3.8.4)", () => {
  it("surfaces the canonical carrier inputs with stable testids", () => {
    const src = readView();
    expect(src).toContain('data-testid="air-launch-form"');
    // J-R7.59.2 — all 9 AirLaunchParamsSpec fields now surface. The 8
    // functional ones (consumed by compute_air_launch_initial_state) plus
    // the now-live drop-delay (J-AIR.4.1 closure) = the full air-launch
    // contract — 9 fields, all LIVE end-to-end.
    for (const tid of [
      "air-carrier-altitude",
      "air-carrier-speed",
      "air-carrier-heading",
      "air-carrier-pitch",
      "air-carrier-bank",
      "air-release-separation",
      "air-release-pitch-offset", // J-R7.59.2 — release attitude offset
      "air-release-heading-offset", // J-R7.59.2 — release attitude offset
      "air-drop-delay", // J-AIR.4.1 — LIVE (Simulator::set_drop_delay_s)
    ]) {
      expect(src).toContain(`data-testid="${tid}"`);
    }
  });

  it('only renders when currentMode === "air"', () => {
    const src = readView();
    expect(src).toMatch(/v-if="currentMode === 'air'"/);
  });

  it("writes carrier_altitude_m + carrier_speed_mps via patchLaunchMode", () => {
    const src = readView();
    // Two specific writes used by Playwright + server-side parity. J-R7.59.7:
    // now clamped to the input's min/max via clampEventToBounds (was the
    // unclamped parseFloat||0 that let an out-of-range typed value reach 422).
    expect(src).toContain("carrier_altitude_m: clampEventToBounds($event)");
    expect(src).toContain("carrier_speed_mps: clampEventToBounds($event)");
  });

  it("writes the release attitude offsets via patchLaunchMode (real IC consumers)", () => {
    const src = readView();
    // J-R7.59.2 — these reach compute_air_launch_initial_state: the rocket's
    // initial pitch/yaw = carrier attitude + release offset. Both must round-
    // trip into RunRequest.launch_mode (the whole object is forwarded).
    expect(src).toContain(
      "release_pitch_offset_deg: clampEventToBounds($event)",
    );
    expect(src).toContain(
      "release_heading_offset_deg: clampEventToBounds($event)",
    );
  });

  it("wires drop_delay_s LIVE end-to-end (J-AIR.4.1 closure)", () => {
    const src = readView();
    // J-AIR.4.1 (G5) closed `MOCK_DEBT::air-launch-drop-delay-ignition` —
    // `drop_delay_s` is now CONSUMED by the run pipeline:
    // `Simulator::set_drop_delay_s` holds motor off for the delay window,
    // then ignites with the thrust curve shifted by `delta_t = drop_delay_s`.
    // The wizard input MUST emit a live `@input` handler that clamps via
    // `clampEventToBounds` (Rule #32 envelope discipline) AND writes through
    // `patchLaunchMode` — same shape as every other air-launch field.
    expect(src).toContain('data-testid="air-drop-delay"');
    expect(src).toContain("drop_delay_s: clampEventToBounds($event)");
    // The pre-J-AIR.4.1 staged shape used `disabled` + `WIP` + a parseFloat
    // bypass; the wired shape MUST not regress to any of those.
    expect(src).not.toContain("drop_delay_s: parseFloat");
  });
});

describe("Page22LaunchSite — Ship-launch form (R3.8.5)", () => {
  it("surfaces the canonical vessel + launcher + canister inputs", () => {
    const src = readView();
    expect(src).toContain('data-testid="ship-launch-form"');
    for (const tid of [
      "ship-deck-altitude",
      "ship-canister-eject",
      "ship-vessel-heading",
      "ship-vessel-speed",
      "ship-vessel-pitch",
      "ship-vessel-roll",
      "ship-launcher-elevation",
      "ship-launcher-azimuth",
    ]) {
      expect(src).toContain(`data-testid="${tid}"`);
    }
  });

  it('only renders when currentMode === "ship"', () => {
    const src = readView();
    expect(src).toMatch(/v-if="currentMode === 'ship'"/);
  });

  it("writes deck_altitude_m + canister_eject_velocity_mps via patchLaunchMode", () => {
    const src = readView();
    expect(src).toContain("deck_altitude_m: clampEventToBounds($event)");
    expect(src).toContain(
      "canister_eject_velocity_mps: clampEventToBounds($event)",
    );
  });
});

describe("Page22LaunchSite — coordinate envelope clamps (Rule #32, J-R7.59.3)", () => {
  it("defines clampLat/clampLon/clampAlt with bounds matching LaunchSiteSpec", () => {
    const src = readView();
    // Bounds MUST mirror the Pydantic LaunchSiteSpec Field constraints so a
    // clamped value is always server-valid (no silent 422 → offline).
    expect(src).toContain("function clampLat");
    expect(src).toMatch(/Math\.min\(90, Math\.max\(-90/);
    expect(src).toContain("function clampLon");
    expect(src).toMatch(/Math\.min\(180, Math\.max\(-180/);
    expect(src).toContain("function clampAlt");
    expect(src).toMatch(/Math\.min\(10000, Math\.max\(-500/);
  });

  it("wires the clamps into the lat/lon/alt @input handlers (not bare parseFloat)", () => {
    const src = readView();
    expect(src).toMatch(/lat_deg:\s*clampLat\(\s*parseFloat/);
    expect(src).toMatch(/lon_deg:\s*clampLon\(\s*parseFloat/);
    expect(src).toMatch(/alt_m:\s*clampAlt\(\s*parseFloat/);
    // The advisory-only `parseFloat(...) || 0` path must be gone for coords —
    // it let out-of-range values through to a silent 422.
    expect(src).not.toContain("lat_deg: parseFloat");
    expect(src).not.toContain("lon_deg: parseFloat");
    expect(src).not.toContain("alt_m: parseFloat");
  });

  it("gives the altitude input explicit min/max bounds (was unbounded)", () => {
    const src = readView();
    const at = src.indexOf('id="site-alt"');
    expect(at).toBeGreaterThan(-1);
    const altBlock = src.slice(at, at + 300);
    expect(altBlock).toContain('min="-500"');
    expect(altBlock).toContain('max="10000"');
  });
});

describe("Page22LaunchSite — a11y label association (J-R7.59.4)", () => {
  // The air/ship sub-form inputs previously had bare <label> + <input> (only
  // data-testid), so screen readers could not associate label↔control. Each
  // input now carries `id="<testid>"` + the label carries `for="<testid>"`
  // (the coordinate + site-name inputs already had this).
  const AIR_SHIP_IDS = [
    // air-launch (9)
    "air-carrier-altitude",
    "air-carrier-speed",
    "air-carrier-heading",
    "air-carrier-pitch",
    "air-carrier-bank",
    "air-release-separation",
    "air-release-pitch-offset",
    "air-release-heading-offset",
    "air-drop-delay",
    // ship-launch (8)
    "ship-deck-altitude",
    "ship-canister-eject",
    "ship-vessel-heading",
    "ship-vessel-speed",
    "ship-vessel-pitch",
    "ship-vessel-roll",
    "ship-launcher-elevation",
    "ship-launcher-azimuth",
  ];

  it("every air/ship input has an id + a matching label for=", () => {
    const src = readView();
    for (const id of AIR_SHIP_IDS) {
      expect(src, `input missing id="${id}"`).toContain(`id="${id}"`);
      expect(src, `label missing for="${id}"`).toContain(`for="${id}"`);
    }
  });

  it("keeps the coordinate + site-name inputs associated (regression)", () => {
    const src = readView();
    for (const id of ["site-name", "site-lat", "site-lon", "site-alt"]) {
      expect(src).toContain(`id="${id}"`);
      expect(src).toContain(`for="${id}"`);
    }
  });
});

describe("Page22LaunchSite — signed/frozen read-only (J-R7.59.5)", () => {
  it("derives isSigned from the mission store signedAt", () => {
    const src = readView();
    expect(src).toContain(
      "const isSigned = computed(() => mission.signedAt !== null)",
    );
  });

  it("shows a signed banner gated on isSigned", () => {
    const src = readView();
    expect(src).toContain('data-testid="mission-signed-banner"');
    expect(src).toMatch(/v-if="isSigned"/);
  });

  it("freezes the whole editable surface via a disabled fieldset when locked", () => {
    const src = readView();
    // A single <fieldset :disabled="isWizardLocked"> wraps the inputs + buttons
    // so the page is natively + accessibly read-only whenever the wizard is
    // locked — a signed mission OR a catalog-reference scenario
    // (isWizardLocked = isSigned || isCatalogReferenceLocked). Broadened from
    // the signed-only `isSigned` binding so catalog-reference "default" mode
    // also freezes the launch-site surface (J-CAT-SCEN lock parity).
    expect(src).toMatch(/<fieldset\b[\s\S]*?:disabled="isWizardLocked"/);
    expect(src).toContain("</fieldset>");
  });
});

describe("Page22LaunchSite — air/ship numeric clamps (Rule #15 / J-R7.59.7)", () => {
  it("imports the shared clampEventToBounds helper (no per-field fork)", () => {
    const src = readView();
    expect(src).toMatch(/from ["']@\/lib\/clampInput["']/);
    expect(src).toContain("clampEventToBounds");
  });

  it("all 17 air/ship inputs clamp via clampEventToBounds — the bare parseFloat||0 is gone", () => {
    const src = readView();
    // The legacy falsy-bypass pattern that let an out-of-range TYPED value reach
    // the wire (e.g. carrier_speed 9999 → silent 422) must be fully gone for the
    // launch-mode sub-forms (HTML min/max are advisory only — Rule #15 root).
    expect(src).not.toContain(
      "parseFloat(($event.target as HTMLInputElement).value) || 0",
    );
    // J-AIR.4.1 (G5) wired `drop_delay_s` end-to-end, so the count is now
    // 9 air + 8 ship = 17 (was 16 when drop-delay was a disabled WIP).
    const count = src.split("clampEventToBounds($event)").length - 1;
    expect(count).toBe(17);
  });

  it("writes the clamped carrier_speed_mps + deck_altitude_m through the helper", () => {
    const src = readView();
    // Spot-check one air + one ship field carry the clamp (their HTML max=1500 /
    // max=200 mirror MissionLaunchModeSpec, so the clamp == the wire envelope).
    expect(src).toContain("carrier_speed_mps: clampEventToBounds($event)");
    expect(src).toContain("deck_altitude_m: clampEventToBounds($event)");
  });

  it("drop-delay carries the canonical clamp handler (J-AIR.4.1 closure)", () => {
    const src = readView();
    // J-AIR.4.1 (G5) closed `MOCK_DEBT::air-launch-drop-delay-ignition` —
    // `drop_delay_s` is now LIVE end-to-end: the wizard input writes
    // through `clampEventToBounds` (same as every other air-launch field)
    // and `Simulator::set_drop_delay_s` honours the value. The disabled
    // WIP shape from J-R7.59.2 was deliberately replaced.
    expect(src).toContain('data-testid="air-drop-delay"');
    expect(src).toContain("drop_delay_s: clampEventToBounds($event)");
  });
});

describe("Page22LaunchSite — air/ship release attitude director", () => {
  it("integrates the reusable visual beside each non-ground form from the exact launchMode", () => {
    const src = readView();
    expect(src).toContain(
      'import LaunchPlatformPoseVisualizer from "@/components/mission/LaunchPlatformPoseVisualizer.vue"',
    );
    expect(src.match(/<LaunchPlatformPoseVisualizer/g)).toHaveLength(2);
    expect(src.match(/:launch-mode="launchMode"/g)).toHaveLength(2);
    expect(src).toMatch(
      /<LaunchPlatformPoseVisualizer[\s\S]*?v-if="currentMode === 'air'"/,
    );
    expect(src).toMatch(
      /<LaunchPlatformPoseVisualizer[\s\S]*?v-if="currentMode === 'ship'"/,
    );
  });

  it("does not mount an active director for the ground default", () => {
    const src = readView();
    expect(src).not.toContain(
      'v-if="currentMode === \'ground\'"\n            :launch-mode="launchMode"',
    );
    expect(src).not.toMatch(
      /<LaunchPlatformPoseVisualizer[\s\S]{0,100}currentMode === ['"]ground['"]/,
    );
  });

  it("declares matching EN/AR truth and flight-board boundary copy", () => {
    const en = MESSAGES.en.launchSiteBody as Record<string, unknown>;
    const ar = MESSAGES.ar.launchSiteBody as Record<string, unknown>;
    const enPose = en.pose as Record<string, string>;
    const arPose = ar.pose as Record<string, string>;

    expect(enPose.title).toBe("Release attitude director");
    expect(arPose.title).toBe("موجّه وضعية التحرير");
    expect(enPose.truthDisclosure).toMatch(/C\+\+ run remains authoritative/i);
    expect(arPose.truthDisclosure).toContain("تشغيل C++ هو المرجع");
    expect(enPose.boardDisclosure).toMatch(/refuse to arm/i);
    expect(arPose.boardDisclosure).toContain("ترفض التسليح");
  });
});
