// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import GncReadinessSequence from "@/components/gnc/GncReadinessSequence.vue";
import { MESSAGES } from "@/i18n/messages";
import type { GncReadinessFact } from "@/types/gncOperatorInterface";

const allPass: GncReadinessFact[] = [
  { id: "vehicle_identity_bound", state: "pass", reason: "Synced", source: "vehicleStore", recoveryAction: null },
  { id: "mission_identity_bound", state: "pass", reason: "Synced", source: "missionStore", recoveryAction: null },
  { id: "simulation_settings_confirmed", state: "pass", reason: "Valid", source: "gate", recoveryAction: null },
  { id: "mission_reference_bound_or_not_required", state: "pass", reason: "Available", source: "lab", recoveryAction: null },
  { id: "run_source_valid", state: "pass", reason: "Connected", source: "gnc", recoveryAction: null },
  { id: "telemetry_or_replay_source_fresh", state: "pass", reason: "Fresh", source: "lab", recoveryAction: null },
  { id: "blocking_validation_clear", state: "pass", reason: "No gaps", source: "gnc", recoveryAction: null },
  { id: "ready", state: "pass", reason: "All OK", source: "derived", recoveryAction: null },
];

const mixed: GncReadinessFact[] = [
  ...allPass.slice(0, 2),
  { id: "simulation_settings_confirmed", state: "fail", reason: "dt out of range", source: "gate", recoveryAction: "Fix dt." },
  ...allPass.slice(3, 7),
  { id: "ready", state: "fail", reason: "1 condition(s) not met.", source: "derived", recoveryAction: "Resolve above." },
];

describe("GncReadinessSequence", () => {
  it("renders all 8 gates in order", () => {
    const wrapper = mount(GncReadinessSequence, { props: { gates: allPass } });
    expect(wrapper.findAll("[data-gate]")).toHaveLength(8);
    expect(wrapper.findAll("[data-gate]").map((n) => n.attributes("data-gate")))
      .toEqual(allPass.map((g) => g.id));
  });

  it("shows state as TEXT label (never colour alone)", () => {
    const wrapper = mount(GncReadinessSequence, { props: { gates: mixed } });
    const labels = wrapper.findAll('[data-testid="gnc-readiness-state-label"]')
      .map((n) => n.text());
    expect(labels[0]).toBe("Pass");
    expect(labels[2]).toBe("Fail");
  });

  it("shows the recovery action only when the gate fails", () => {
    const wrapper = mount(GncReadinessSequence, { props: { gates: mixed } });
    const sim = wrapper.get('[data-gate="simulation_settings_confirmed"]');
    expect(sim.find('[data-testid="gnc-readiness-recovery"]').text()).toContain("Fix dt.");
    const vehicle = wrapper.get('[data-gate="vehicle_identity_bound"]');
    expect(vehicle.find('[data-testid="gnc-readiness-recovery"]').exists()).toBe(false);
  });

  it("shows the reason for every gate", () => {
    const wrapper = mount(GncReadinessSequence, { props: { gates: mixed } });
    expect(
      wrapper.get('[data-gate="simulation_settings_confirmed"]')
        .get('[data-testid="gnc-readiness-reason"]').text(),
    ).toContain("dt out of range");
  });

  it("shows the aggregate status (all pass / not ready)", () => {
    const good = mount(GncReadinessSequence, { props: { gates: allPass } });
    expect(good.get('[data-testid="gnc-readiness-aggregate"]').text())
      .toContain("All conditions met");
    const bad = mount(GncReadinessSequence, { props: { gates: mixed } });
    expect(bad.get('[data-testid="gnc-readiness-aggregate"]').text())
      .toContain("Not ready");
  });

  it("keeps EN/AR readinessSequence i18n subtree in exact parity", () => {
    const leaf = (value: unknown, prefix = ""): string[] =>
      typeof value !== "object" || value === null
        ? [prefix]
        : Object.entries(value as Record<string, unknown>).flatMap(([k, v]) =>
            leaf(v, prefix ? `${prefix}.${k}` : k),
          );
    const en = (MESSAGES.en.gncLiveLab as Record<string, unknown>).readinessSequence;
    const ar = (MESSAGES.ar.gncLiveLab as Record<string, unknown>).readinessSequence;
    expect(leaf(ar).sort()).toEqual(leaf(en).sort());
  });
});
