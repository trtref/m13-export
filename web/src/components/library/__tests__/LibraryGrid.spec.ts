// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";

import LibraryGrid from "@/components/library/LibraryGrid.vue";
import type { RocketManifestEntry } from "@/api/rockets";
import type { RocketSpec } from "@/types/rocket";

vi.mock("@/components/library/RocketSnapshot.vue", () => ({
  default: {
    name: "RocketSnapshot",
    props: ["spec", "width", "height", "fillFactor", "live", "interactive"],
    template: '<div data-testid="rocket-snapshot">{{ spec.name }}</div>',
  },
}));

vi.mock("@/i18n/useI18n", () => ({
  t: (key: string, vars?: Record<string, number>) => {
    if (key === "libraryGrid.pagination.page" && vars) {
      return `page ${vars.current} of ${vars.total}`;
    }
    return key;
  },
}));

function makeSpec(
  id: string,
  name: string,
  opts: {
    dry_kg: number;
    propellant_kg: number;
    range_km?: number;
    mach?: number;
  },
): RocketSpec {
  return {
    id,
    name,
    mass_dry_kg: opts.dry_kg,
    propellant_mass_kg: opts.propellant_kg,
    cg_dry_body_m: [0, 0, 0],
    cg_propellant_body_m: [0, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: 0.12,
    ref_length_m: 2,
    ref_area_m2: 0.011,
    nozzle_exit_area_m2: 0.001,
    wall_thickness_m: 0.002,
    config_type: "X",
    fin_location: "tail",
    num_stages: 1,
    nose: { type: "ogive", length_m: 0.4, base_radius_m: 0.06 },
    body: { length_m: 1.6, radius_m: 0.06 },
    tailFins: null,
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.8,
      case_radius_m: 0.05,
      exit_radius_m: 0.02,
      throat_radius_m: 0.01,
      length_m: 0.12,
    },
    _v2: {
      schema_version: { major: 2 },
      envelope: {
        range_max_km: opts.range_km,
        speed_max_mach: opts.mach,
      },
    },
  } as RocketSpec;
}

const manifest: RocketManifestEntry[] = [
  {
    id: "verified_tactical",
    name: "Verified Tactical",
    family: "anti_tank_atgm",
    display_family: "tactical",
    config: "tail",
    stages: 1,
    status: "verified",
  },
  {
    id: "draft_glide",
    name: "Draft Glide",
    family: "hypersonic_glide_vehicle",
    display_family: "glide",
    config: "canard",
    stages: 2,
    status: "draft",
  },
];

describe("LibraryGrid telemetry strip", () => {
  it("renders mass, range, speed, and status per card", () => {
    const wrapper = mount(LibraryGrid, {
      props: {
        manifest,
        specs: {
          verified_tactical: makeSpec(
            "verified_tactical",
            "Verified Tactical",
            {
              dry_kg: 10,
              propellant_kg: 5,
              range_km: 42.4,
              mach: 2.35,
            },
          ),
          draft_glide: makeSpec("draft_glide", "Draft Glide", {
            dry_kg: 120,
            propellant_kg: 30,
          }),
        },
      },
    });

    expect(
      wrapper
        .find('[data-testid="library-grid-telemetry-verified_tactical-mass"]')
        .text(),
    ).toContain("15 kg");
    expect(
      wrapper
        .find('[data-testid="library-grid-telemetry-verified_tactical-range"]')
        .text(),
    ).toContain("42 km");
    expect(
      wrapper
        .find('[data-testid="library-grid-telemetry-verified_tactical-speed"]')
        .text(),
    ).toContain("M2.4");
    expect(
      wrapper
        .find('[data-testid="library-grid-telemetry-draft_glide-status"]')
        .text(),
    ).toContain("draft");
  });

  it("sets card theme variables from family and verification state", () => {
    const wrapper = mount(LibraryGrid, {
      props: {
        manifest,
        specs: {
          verified_tactical: makeSpec(
            "verified_tactical",
            "Verified Tactical",
            {
              dry_kg: 10,
              propellant_kg: 5,
              range_km: 42,
              mach: 2.4,
            },
          ),
          draft_glide: makeSpec("draft_glide", "Draft Glide", {
            dry_kg: 120,
            propellant_kg: 30,
          }),
        },
      },
    });

    expect(
      wrapper
        .find('[data-testid="library-grid-card-verified_tactical"]')
        .attributes("style"),
    ).toContain("--library-family-rgb: 79 184 214");
    expect(
      wrapper
        .find('[data-testid="library-grid-card-draft_glide"]')
        .attributes("style"),
    ).toContain("--library-family-rgb: 107 210 179");
    expect(
      wrapper
        .find('[data-testid="library-grid-card-draft_glide"]')
        .attributes("style"),
    ).toContain("--library-status-rgb: 234 179 8");
    expect(
      wrapper
        .find('[data-testid="library-grid-card-draft_glide"]')
        .attributes("data-family"),
    ).toBe("glide");
  });

  it("emits compare toggles and disables new selections when the tray is full", async () => {
    const wrapper = mount(LibraryGrid, {
      props: {
        manifest,
        specs: {
          verified_tactical: makeSpec(
            "verified_tactical",
            "Verified Tactical",
            {
              dry_kg: 10,
              propellant_kg: 5,
              range_km: 42,
              mach: 2.4,
            },
          ),
          draft_glide: makeSpec("draft_glide", "Draft Glide", {
            dry_kg: 120,
            propellant_kg: 30,
          }),
        },
        compareMode: true,
        compareSelectedIds: ["verified_tactical"],
      },
    });

    await wrapper
      .find('[data-testid="library-grid-compare-toggle-draft_glide"]')
      .trigger("click");

    expect(wrapper.emitted("compareToggle")?.[0]).toEqual(["draft_glide"]);

    await wrapper.setProps({
      compareSelectedIds: ["a", "b", "c", "d"],
      compareMax: 4,
    });

    expect(
      wrapper
        .find('[data-testid="library-grid-compare-toggle-draft_glide"]')
        .attributes("disabled"),
    ).toBeDefined();
  });
});
