// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.D1-NOISE-MULT — `useNoiseMultiplierInert` composable unit tests
// (Rule #41 RULE41-EXT ux_state_handoff + Rule #23 single source).
//
// Founded by the user's D1 "Schrödinger backend" audit (2026-06-05). The
// composable returns the inert-slider report read by BOTH Page 3.1 (per-
// slider tag + warning summary) and Page 3.2 (mirror warning) — drift
// between the two pages would re-introduce the F36-on-UX-state class.
//
// The matrix mirrors the server-side `collect_multiplier_inert_warnings`
// (`py_glue/m13_py/server/_warnings.py`); the wire-level parity is pinned
// by `py_glue/tests/test_run_endpoint_multiplier_inert.py`. THIS spec
// covers the composable in isolation — the 4 quadrants of (slider × backend
// → inert) + the defensive guards (sensors==null, mode=='ideal', identity,
// no backend) + reactive backend flip + identity short-circuit.

import { beforeEach, describe, expect, it } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import {
  useNoiseMultiplierInert,
  useNoiseMultiplierInertForSlider,
  NOISE_MULTIPLIER_STRESS_SWEEP_SLIDERS,
  NOISE_MULTIPLIER_BACKEND_CONSUMED,
} from "@/composables/useNoiseMultiplierInert";
import { useGncStore } from "@/stores/useGncStore";
import type { NavigationBackend, SensorKind } from "@/types/gnc";

function freshSensorsLibrary() {
  return {
    mode: "library" as const,
    perPhase: {
      boost: { imu: true, gps: true, baro: true, mag: true },
      coast: { imu: true, gps: true, baro: true, mag: true },
      terminal: { imu: true, gps: true, baro: true, mag: true },
    },
    noiseMultipliers: { imu: 1.0, gps: 1.0, baro: 1.0, mag: 1.0 },
    imu: null,
    baro: null,
    mag: null,
    gps: null,
    faults: null,
  };
}

function freshNav(backend: NavigationBackend = "ekf15") {
  return {
    backend,
    q: new Array(15).fill(1e-4),
    r: new Array(6).fill(1e-2),
    ekfQDiag: null,
    ekfRDiag: null,
  };
}

function setupDraft(
  backend: NavigationBackend,
  multipliers: Partial<Record<SensorKind, number>>,
  opts?: { mode?: "ideal" | "library" | "custom" },
) {
  const gnc = useGncStore();
  const sensors = freshSensorsLibrary();
  if (opts?.mode) sensors.mode = opts.mode as typeof sensors.mode;
  sensors.noiseMultipliers = {
    ...sensors.noiseMultipliers,
    ...multipliers,
  } as typeof sensors.noiseMultipliers;
  gnc.$patch({
    draft: {
      ...gnc.draft,
      sensors: sensors as unknown as typeof gnc.draft.sensors,
      navigation: freshNav(backend) as unknown as typeof gnc.draft.navigation,
    },
  } as never);
}

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
});

// =============================================================================
// Defensive guards — the "do nothing" cases
// =============================================================================
describe("useNoiseMultiplierInert — defensive guards", () => {
  it("returns empty when sensors is null (wizard fresh start)", () => {
    const gnc = useGncStore();
    gnc.$patch({
      draft: {
        ...gnc.draft,
        sensors: null as unknown as typeof gnc.draft.sensors,
        navigation: freshNav("ekf15") as unknown as typeof gnc.draft.navigation,
      },
    } as never);
    const report = useNoiseMultiplierInert();
    expect(report.value.hasInertSliders).toBe(false);
    expect(report.value.inertSliderIds).toEqual([]);
    expect(report.value.reason).toBeNull();
  });

  it('short-circuits when sensors.mode === "ideal"', () => {
    // Ideal mode disables every slider in the UI — no inert warning to surface.
    setupDraft("ekf15", { mag: 5.0 }, { mode: "ideal" });
    const report = useNoiseMultiplierInert();
    expect(report.value.hasInertSliders).toBe(false);
  });

  it("returns empty when no nav backend picked yet", () => {
    const gnc = useGncStore();
    const sensors = freshSensorsLibrary();
    sensors.noiseMultipliers.mag = 5.0;
    gnc.$patch({
      draft: {
        ...gnc.draft,
        sensors: sensors as unknown as typeof gnc.draft.sensors,
        navigation: null,
      },
    } as never);
    const report = useNoiseMultiplierInert();
    expect(report.value.hasInertSliders).toBe(false);
  });

  it("returns empty for unrunnable backends (factor-graph / mht / chain)", () => {
    setupDraft("factor-graph" as NavigationBackend, { mag: 5.0 });
    const report = useNoiseMultiplierInert();
    // We don't double-warn on backends the server already rejects with 422.
    expect(report.value.hasInertSliders).toBe(false);
  });

  it("returns empty when every multiplier is identity (1.0)", () => {
    setupDraft("ekf15", { imu: 1.0, gps: 1.0, baro: 1.0, mag: 1.0 });
    const report = useNoiseMultiplierInert();
    expect(report.value.hasInertSliders).toBe(false);
  });

  it("treats values within 1e-9 of 1.0 as identity (no warning)", () => {
    setupDraft("ekf15", { mag: 1.0 + 1e-10 });
    const report = useNoiseMultiplierInert();
    expect(report.value.hasInertSliders).toBe(false);
  });
});

// =============================================================================
// Noisy backend — consumes imu / gps / mag; `baro` slider is inert
// =============================================================================
describe("useNoiseMultiplierInert — noisy backend", () => {
  it("baro=5 with noisy: warns inert with recommended_backends={ekf-family}", () => {
    setupDraft("noisy", { baro: 5.0 });
    const r = useNoiseMultiplierInert().value;
    expect(r.hasInertSliders).toBe(true);
    expect(r.inertSliderIds).toEqual(["baro"]);
    expect(r.reason).toBe("noisy_backend_ignores_baro_multiplier");
    expect(r.backendName).toBe("noisy");
    expect(r.recommendedBackends).toContain("ekf15");
    expect(r.recommendedBackends).toContain("ekf22");
    expect(r.recommendedBackends).toContain("ukf15");
    expect(r.recommendedBackends).toContain("ckf15");
  });

  it("imu / gps / mag consumed by noisy → silent", () => {
    setupDraft("noisy", { imu: 5.0, gps: 5.0, mag: 5.0 });
    const r = useNoiseMultiplierInert().value;
    expect(r.hasInertSliders).toBe(false);
  });

  it("baro + imu → warn lists only baro, consumed shows imu", () => {
    setupDraft("noisy", { baro: 5.0, imu: 3.0 });
    const r = useNoiseMultiplierInert().value;
    expect(r.hasInertSliders).toBe(true);
    expect(r.inertSliderIds).toEqual(["baro"]);
    expect(r.consumedSliderIds).toEqual(["imu"]);
  });
});

// =============================================================================
// EKF family — all consume imu/gps/baro; EKF15/22 also consume mag
// =============================================================================
describe("useNoiseMultiplierInert — EKF / UKF / CKF family", () => {
  const FAMILY: NavigationBackend[] = ["ekf15", "ekf22", "ukf15", "ckf15"];

  it.each(FAMILY)("baro=5 with %s: consumed → silent", (backend) => {
    setupDraft(backend, { baro: 5.0 });
    const r = useNoiseMultiplierInert().value;
    expect(r.hasInertSliders).toBe(false);
  });

  it.each(["ukf15", "ckf15"] as NavigationBackend[])(
    "mag=5 with %s: warns inert and recommends a mag-capable backend",
    (backend) => {
      setupDraft(backend, { mag: 5.0 });
      const r = useNoiseMultiplierInert().value;
      expect(r.hasInertSliders).toBe(true);
      expect(r.inertSliderIds).toEqual(["mag"]);
      expect(r.reason).toBe(
        "ekf_backend_ignores_unavailable_sensor_multipliers",
      );
      expect(r.recommendedBackends).toEqual(["ekf15", "ekf22", "noisy"]);
    },
  );

  it.each(FAMILY)(
    "imu+gps+mag matches the concrete fusion surface on %s",
    (backend) => {
      setupDraft(backend, { imu: 5.0, gps: 5.0, mag: 5.0 });
      const r = useNoiseMultiplierInert().value;
      if (backend === "ekf15" || backend === "ekf22") {
        expect(r.hasInertSliders).toBe(false);
      } else {
        expect(r.inertSliderIds).toEqual(["mag"]);
        expect(r.consumedSliderIds).toEqual(["gps", "imu"]);
      }
    },
  );

  it("UKF reports only mag inert while baro and imu remain live", () => {
    setupDraft("ukf15", { baro: 5.0, imu: 3.0, mag: 5.0 });
    const r = useNoiseMultiplierInert().value;
    expect(r.hasInertSliders).toBe(true);
    expect(r.inertSliderIds).toEqual(["mag"]);
    expect(r.consumedSliderIds).toEqual(["baro", "imu"]);
  });
});

// =============================================================================
// Truth backend — consumes nothing; every moved slider inert
// =============================================================================
describe("useNoiseMultiplierInert — truth backend", () => {
  it("any moved slider with truth warns all inert", () => {
    setupDraft("truth", { mag: 5.0 });
    const r = useNoiseMultiplierInert().value;
    expect(r.hasInertSliders).toBe(true);
    expect(r.inertSliderIds).toEqual(["mag"]);
    expect(r.reason).toBe("truth_backend_has_no_noise_model");
    // Recommends both noisy and the EKF family.
    expect(r.recommendedBackends).toContain("noisy");
    expect(r.recommendedBackends).toContain("ekf15");
  });

  it("all 4 sliders moved with truth → all 4 inert", () => {
    setupDraft("truth", { imu: 5.0, gps: 5.0, baro: 5.0, mag: 5.0 });
    const r = useNoiseMultiplierInert().value;
    expect(r.hasInertSliders).toBe(true);
    expect(r.inertSliderIds).toEqual(["baro", "gps", "imu", "mag"]);
    expect(r.consumedSliderIds).toEqual([]);
  });
});

// =============================================================================
// Reactive backend flip — the founding G7-style symmetric disclosure
// =============================================================================
describe("useNoiseMultiplierInert — reactive backend flip", () => {
  it("flips noisy↔ekf15↔truth reactively, report updates each time", () => {
    // Start with noisy + baro=5 (inert)
    setupDraft("noisy", { baro: 5.0 });
    const report = useNoiseMultiplierInert();
    expect(report.value.reason).toBe("noisy_backend_ignores_baro_multiplier");

    // Flip to ekf15 → baro consumed, mag would be inert (but only baro
    // moved) → silent.
    const gnc = useGncStore();
    gnc.$patch({
      draft: {
        ...gnc.draft,
        navigation: freshNav("ekf15") as unknown as typeof gnc.draft.navigation,
      },
    } as never);
    expect(report.value.hasInertSliders).toBe(false);

    // Add mag=5 and flip to UKF15, which has no mag fusion surface.
    const sensors = freshSensorsLibrary();
    sensors.noiseMultipliers.baro = 5.0;
    sensors.noiseMultipliers.mag = 5.0;
    gnc.$patch({
      draft: {
        ...gnc.draft,
        sensors: sensors as unknown as typeof gnc.draft.sensors,
        navigation: freshNav("ukf15") as unknown as typeof gnc.draft.navigation,
      },
    } as never);
    expect(report.value.reason).toBe(
      "ekf_backend_ignores_unavailable_sensor_multipliers",
    );
    expect(report.value.inertSliderIds).toEqual(["mag"]);

    // Flip to truth → baro + mag both inert.
    gnc.$patch({
      draft: {
        ...gnc.draft,
        navigation: freshNav("truth") as unknown as typeof gnc.draft.navigation,
      },
    } as never);
    expect(report.value.reason).toBe("truth_backend_has_no_noise_model");
    expect(report.value.inertSliderIds).toEqual(["baro", "mag"]);
  });
});

// =============================================================================
// Per-slider predicate — used by Page 3.1 `:disabled` / tag rendering
// =============================================================================
describe("useNoiseMultiplierInertForSlider — per-slider predicate", () => {
  it("returns true for inert sliders only", () => {
    setupDraft("ukf15", { imu: 5.0, baro: 5.0, mag: 5.0 });
    const pred = useNoiseMultiplierInertForSlider();
    expect(pred.value("imu")).toBe(false);
    expect(pred.value("mag")).toBe(true);
    expect(pred.value("baro")).toBe(false); // consumed
    expect(pred.value("gps")).toBe(false); // not moved
  });

  it("returns false for every slider when report is empty", () => {
    setupDraft("ekf15", { baro: 5.0 }); // baro consumed, nothing else moved
    const pred = useNoiseMultiplierInertForSlider();
    for (const k of NOISE_MULTIPLIER_STRESS_SWEEP_SLIDERS) {
      expect(pred.value(k)).toBe(false);
    }
  });
});

// =============================================================================
// Canonical sets — the SOURCE OF TRUTH that drives the matrix
// =============================================================================
describe("exported canonical sets", () => {
  it("STRESS_SWEEP_SLIDERS contains exactly the 4 wizard sliders", () => {
    expect([...NOISE_MULTIPLIER_STRESS_SWEEP_SLIDERS].sort()).toEqual([
      "baro",
      "gps",
      "imu",
      "mag",
    ]);
  });

  it("BACKEND_CONSUMED matrix mirrors the server _warnings.py shape", () => {
    expect(NOISE_MULTIPLIER_BACKEND_CONSUMED.truth).toEqual([]);
    expect([...NOISE_MULTIPLIER_BACKEND_CONSUMED.noisy].sort()).toEqual([
      "gps",
      "imu",
      "mag",
    ]);
    expect(NOISE_MULTIPLIER_BACKEND_CONSUMED.ekf15).toEqual([
      "imu",
      "gps",
      "baro",
      "mag",
    ]);
    expect(NOISE_MULTIPLIER_BACKEND_CONSUMED.ekf22).toEqual([
      "imu",
      "gps",
      "baro",
      "mag",
    ]);
    expect(NOISE_MULTIPLIER_BACKEND_CONSUMED.ukf15).toEqual([
      "imu",
      "gps",
      "baro",
    ]);
    expect(NOISE_MULTIPLIER_BACKEND_CONSUMED.ckf15).toEqual([
      "imu",
      "gps",
      "baro",
    ]);
  });
});
