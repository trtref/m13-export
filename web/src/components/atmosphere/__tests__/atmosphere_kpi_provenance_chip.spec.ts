// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-ENV-MSIS Phase 5C — AtmosphereKpiProvenanceChip contract.
//
// The Stage 4.5 KPI bar must name WHICH atmosphere produced the numbers so the
// operator never mistakes MSIS output for ISA (Rule #36/#88), and must explain —
// in plain physics — how the atmosphere shaped apogee + max-Q (Rule #94). This
// spec pins:
//   (1) legacy run (provenance == null) ⇒ the chip states "US Standard 1976
//       (ISA)" and shows NO space-weather/seal row;
//   (2) an MSIS run ⇒ the chip states band + F10.7 + Ap, and the sealed
//       provenance row renders with the seal prefix;
//   (3) the Why? apogee / max-Q expanders toggle their explanation panels
//       (one at a time), and the body splices the model phrase;
//   (4) hideWhy suppresses the Why? affordances (chip-only placements).
//
// @req SR-ENV-ATM-MSIS-001 Rule #36 Rule #88 Rule #94
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import AtmosphereKpiProvenanceChip from "@/components/atmosphere/AtmosphereKpiProvenanceChip.vue";
import type { AtmosphereProvenanceReport } from "@/api/sim";

const MSIS_PROV: AtmosphereProvenanceReport = {
  profile_id: "midlat_avg_solaravg",
  model: "nrlmsise00",
  msis_version: "2.1",
  wind_model: "simple",
  wind_is_estimate: true,
  f107: 140,
  f107a: 140,
  ap: 15,
  alt_max_m: 400000,
  physical_validation_level: "climatology_msis",
  sha256: "abcdef1234567890",
};

const ISA_PROV: AtmosphereProvenanceReport = {
  profile_id: "isa_standard",
  model: "us_std_1976",
  msis_version: "n/a",
  physical_validation_level: "standard_isa",
};

const RAJ_PROV: AtmosphereProvenanceReport = {
  profile_id: "raj_v4_bl5t1_legacy",
  model: "legacy_raj_atmosp",
  evaluator: "legacy_layered_raj_v4",
  physical_validation_level: "legacy_software_reference",
  bundle_sha256: "12345678abcdef00",
  surface_anchor_mode: "mission_launch",
  surface_anchor_altitude_m: 2274.004798560012,
  surface_anchor_temperature_K: 298.15,
};

describe("AtmosphereKpiProvenanceChip — Phase 5C", () => {
  it("legacy run (null provenance) states ISA and hides the seal row", () => {
    const w = mount(AtmosphereKpiProvenanceChip, {
      props: { provenance: null },
    });
    const chip = w.find('[data-testid="atmosphere-kpi-chip"]');
    expect(chip.exists()).toBe(true);
    expect(chip.attributes("data-is-isa")).toBe("true");
    expect(
      w.find('[data-testid="atmosphere-kpi-chip-text"]').text(),
    ).toContain("US Standard 1976");
    // ISA has no space weather / seal — the shared provenance row is hidden.
    expect(w.find('[data-testid="atmosphere-provenance-row"]').exists()).toBe(
      false,
    );
  });

  it("ISA-tagged provenance (model us_std_1976) also reads as ISA", () => {
    const w = mount(AtmosphereKpiProvenanceChip, {
      props: { provenance: ISA_PROV },
    });
    expect(
      w.find('[data-testid="atmosphere-kpi-chip"]').attributes("data-is-isa"),
    ).toBe("true");
  });

  it("MSIS run states band + F10.7 + Ap and renders the sealed row", () => {
    const w = mount(AtmosphereKpiProvenanceChip, {
      props: { provenance: MSIS_PROV },
    });
    const chip = w.find('[data-testid="atmosphere-kpi-chip"]');
    expect(chip.attributes("data-is-isa")).toBe("false");
    const text = w.find('[data-testid="atmosphere-kpi-chip-text"]').text();
    expect(text).toContain("Mid-latitude");
    expect(text).toContain("F10.7=140");
    expect(text).toContain("Ap=15");
    // The sealed provenance row shows the 8-hex seal prefix.
    const provRow = w.find('[data-testid="atmosphere-provenance-row"]');
    expect(provRow.exists()).toBe(true);
    expect(w.find('[data-testid="atm-prov-seal"]').text()).toBe("abcdef12");
  });

  it("Raj run exposes the actual mission launch anchor beside its KPI", () => {
    const w = mount(AtmosphereKpiProvenanceChip, {
      props: { provenance: RAJ_PROV },
    });
    expect(w.find('[data-testid="atm-prov-seal"]').text()).toBe("12345678");
    const anchor = w.find('[data-testid="atm-prov-anchor"]');
    expect(anchor.exists()).toBe(true);
    expect(anchor.text()).toContain("launch 2274.005 m MSL");
    expect(anchor.text()).toContain("298.15 K");
  });

  it("Why? apogee toggles its panel (and closes max-Q)", async () => {
    const w = mount(AtmosphereKpiProvenanceChip, {
      props: { provenance: MSIS_PROV },
    });
    // Panels closed initially.
    expect(w.find('[data-testid="atmosphere-why-apogee-panel"]').exists()).toBe(
      false,
    );
    await w.find('[data-testid="atmosphere-why-apogee"]').trigger("click");
    const panel = w.find('[data-testid="atmosphere-why-apogee-panel"]');
    expect(panel.exists()).toBe(true);
    // The body splices the MSIS model phrase (Rule #94 decision-support).
    expect(panel.text()).toContain("NRLMSISE-00 climatology column");

    // Opening max-Q closes apogee (one at a time).
    await w.find('[data-testid="atmosphere-why-maxq"]').trigger("click");
    expect(w.find('[data-testid="atmosphere-why-maxq-panel"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-testid="atmosphere-why-apogee-panel"]').exists()).toBe(
      false,
    );

    // Clicking max-Q again closes it.
    await w.find('[data-testid="atmosphere-why-maxq"]').trigger("click");
    expect(w.find('[data-testid="atmosphere-why-maxq-panel"]').exists()).toBe(
      false,
    );
  });

  it("Why? apogee body on an ISA run splices the ISA model phrase", async () => {
    const w = mount(AtmosphereKpiProvenanceChip, {
      props: { provenance: null },
    });
    await w.find('[data-testid="atmosphere-why-apogee"]').trigger("click");
    expect(
      w.find('[data-testid="atmosphere-why-apogee-panel"]').text(),
    ).toContain("US Standard 1976 (ISA) reference");
  });

  it("hideWhy suppresses the Why? affordances", () => {
    const w = mount(AtmosphereKpiProvenanceChip, {
      props: { provenance: MSIS_PROV, hideWhy: true },
    });
    expect(w.find('[data-testid="atmosphere-why-apogee"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-testid="atmosphere-why-maxq"]').exists()).toBe(false);
    // The chip itself still shows.
    expect(w.find('[data-testid="atmosphere-kpi-chip"]').exists()).toBe(true);
  });
});
