// @vitest-environment jsdom

import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";

import GncNavigationDiagnostics from "@/components/gnc/GncNavigationDiagnostics.vue";
import type { GncTraceSample } from "@/lib/mock-telemetry";

// The confidence band is a persisted operator preference (useStorage), so a
// test that clicks "95%" would otherwise leak that choice into every test after
// it. Reset the store, not the component.
beforeEach(() => {
  localStorage.clear();
});

function traceSample(
  t: number,
  covariance: number[] | null,
  counters: {
    gpsAccepted: number;
    gpsRejected: number;
    baroAccepted: number;
    magRejected: number;
    imu: number;
  },
): GncTraceSample {
  return {
    t,
    nav: {
      has_position_covariance: covariance !== null,
      position_covariance_ned_m2: covariance ?? undefined,
      gps: {
        accepted: counters.gpsAccepted,
        rejected: counters.gpsRejected,
      },
      baro: { accepted: counters.baroAccepted, rejected: 0 },
      mag: { accepted: 0, rejected: counters.magRejected },
      imu: { propagated: counters.imu },
    },
  } as unknown as GncTraceSample;
}

describe("GncNavigationDiagnostics", () => {
  it("renders real tri-plane covariance comparison and 1σ/95% scaling", async () => {
    const currentTrace = [
      traceSample(4, [9, 0, 0, 4, 0, 1], {
        gpsAccepted: 0,
        gpsRejected: 0,
        baroAccepted: 0,
        magRejected: 0,
        imu: 0,
      }),
      traceSample(5, [9, 0, 0, 4, 0, 1], {
        gpsAccepted: 3,
        gpsRejected: 2,
        baroAccepted: 3,
        magRejected: 2,
        imu: 20,
      }),
    ];
    const referenceTrace = [
      traceSample(4, [16, 0, 0, 4, 0, 1], {
        gpsAccepted: 0,
        gpsRejected: 0,
        baroAccepted: 0,
        magRejected: 0,
        imu: 0,
      }),
      traceSample(5, [16, 0, 0, 4, 0, 1], {
        gpsAccepted: 1,
        gpsRejected: 0,
        baroAccepted: 0,
        magRejected: 0,
        imu: 10,
      }),
    ];
    const wrapper = mount(GncNavigationDiagnostics, {
      props: {
        currentTrace,
        referenceTrace,
        referenceLabel: "Baseline",
        selectedTimeS: 5,
      },
    });

    expect(wrapper.findAll("[data-nav-projection]")).toHaveLength(3);
    expect(wrapper.findAll('[data-covariance-source="current"]')).toHaveLength(
      3,
    );
    expect(
      wrapper.findAll('[data-covariance-source="reference"]'),
    ).toHaveLength(3);
    expect(wrapper.get('[data-nav-projection="NE"]').text()).toContain(
      "3.00 × 2.00 m",
    );
    expect(
      wrapper
        .get('[data-testid="gnc-nav-confidence-1sigma"]')
        .attributes("aria-pressed"),
    ).toBe("true");

    await wrapper.get('[data-testid="gnc-nav-confidence-95"]').trigger("click");
    expect(
      wrapper
        .get('[data-testid="gnc-nav-confidence-95"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(wrapper.get('[data-nav-projection="NE"]').text()).toContain(
      "7.34 × 4.90 m",
    );
  });

  // Every plane used to normalise to its OWN largest semi-axis, so a 3 m and a
  // 2 m ellipse were drawn identically. Comparing the three panels — the only
  // reason to show them together — was impossible.
  describe("representation fidelity", () => {
    function scaledWrapper() {
      // NE: major 3 / minor 2 · ND: major 3 / minor 1 · ED: major 2 / minor 1
      const current = traceSample(5, [9, 0, 0, 4, 0, 1], {
        gpsAccepted: 0,
        gpsRejected: 0,
        baroAccepted: 0,
        magRejected: 0,
        imu: 0,
      });
      return mount(GncNavigationDiagnostics, {
        props: {
          currentTrace: [current],
          referenceTrace: [],
          referenceLabel: "Baseline",
          selectedTimeS: 5,
        },
      });
    }

    function currentRx(
      wrapper: ReturnType<typeof scaledWrapper>,
      plane: string,
    ) {
      return Number(
        wrapper
          .get(
            `[data-nav-projection="${plane}"] [data-covariance-source="current"]`,
          )
          .attributes("rx"),
      );
    }

    it("draws all three planes on ONE metres-per-pixel scale", () => {
      const wrapper = scaledWrapper();
      const ne = currentRx(wrapper, "NE");
      const nd = currentRx(wrapper, "ND");
      const ed = currentRx(wrapper, "ED");

      // Equal majors render equal; a smaller major renders smaller, in ratio.
      expect(nd).toBeCloseTo(ne, 6);
      expect(ed / ne).toBeCloseTo(2 / 3, 6);
      // Pre-fix every one of these filled the box at the same radius.
      expect(ed).toBeLessThan(ne);
    });

    it("keeps the minor axis to the same scale as the major", () => {
      const wrapper = scaledWrapper();
      const ne = wrapper.get(
        '[data-nav-projection="NE"] [data-covariance-source="current"]',
      );
      // NE is 3 × 2 m, so ry/rx must be 2/3 — not stretched to fill the box.
      expect(
        Number(ne.attributes("ry")) / Number(ne.attributes("rx")),
      ).toBeCloseTo(2 / 3, 6);
    });

    it("states the scale as a metric ring instead of a decorative lattice", () => {
      const wrapper = scaledWrapper();
      const rings = wrapper.findAll('[data-testid="gnc-nav-scale-ring"]');
      expect(rings).toHaveLength(3);
      // max major = 3 m -> next 1-2-5 step is 5 m.
      for (const label of wrapper.findAll(
        '[data-testid="gnc-nav-scale-label"]',
      )) {
        expect(label.text()).toBe("5 m");
      }
      // Every ellipse fits inside the stated ring.
      expect(currentRx(wrapper, "NE")).toBeLessThanOrEqual(28);
    });

    it("draws no scale ring when there is nothing to scale", () => {
      const wrapper = mount(GncNavigationDiagnostics, {
        props: {
          currentTrace: [
            traceSample(5, null, {
              gpsAccepted: 0,
              gpsRejected: 0,
              baroAccepted: 0,
              magRejected: 0,
              imu: 0,
            }),
          ],
          referenceTrace: [],
          referenceLabel: "Baseline",
          selectedTimeS: 5,
        },
      });
      expect(wrapper.find('[data-testid="gnc-nav-scale-ring"]').exists()).toBe(
        false,
      );
    });

    it("scales against the reference too, so both runs share the picture", () => {
      const current = traceSample(5, [1, 0, 0, 1, 0, 1], {
        gpsAccepted: 0,
        gpsRejected: 0,
        baroAccepted: 0,
        magRejected: 0,
        imu: 0,
      });
      // Reference is 4× larger in N/E; it must not be clipped to the current's
      // extent, and the current must shrink relative to it.
      const reference = traceSample(5, [16, 0, 0, 16, 0, 16], {
        gpsAccepted: 0,
        gpsRejected: 0,
        baroAccepted: 0,
        magRejected: 0,
        imu: 0,
      });
      const wrapper = mount(GncNavigationDiagnostics, {
        props: {
          currentTrace: [current],
          referenceTrace: [reference],
          referenceLabel: "Baseline",
          selectedTimeS: 5,
        },
      });
      const ne = wrapper.get('[data-nav-projection="NE"]');
      const currentR = Number(
        ne.get('[data-covariance-source="current"]').attributes("rx"),
      );
      const referenceR = Number(
        ne.get('[data-covariance-source="reference"]').attributes("rx"),
      );
      expect(referenceR / currentR).toBeCloseTo(4, 6);
      expect(referenceR).toBeLessThanOrEqual(28);
    });

    it("keeps the confidence band attached to the number it qualifies", () => {
      const wrapper = scaledWrapper();
      // "3.00 × 2.00 m" alone does not say whether it is a 1σ or a 95% extent.
      expect(
        wrapper
          .get('[data-nav-projection="NE"] [data-projection-readout="current"]')
          .text(),
      ).toBe("1σ 3.00 × 2.00 m");
    });
  });

  it("shows aggregate FUSED/REJECT/IMU deltas and emits the retained boundary", async () => {
    const trace = [
      traceSample(4, [1, 0, 0, 1, 0, 1], {
        gpsAccepted: 0,
        gpsRejected: 0,
        baroAccepted: 0,
        magRejected: 0,
        imu: 0,
      }),
      traceSample(5, [1, 0, 0, 1, 0, 1], {
        gpsAccepted: 3,
        gpsRejected: 2,
        baroAccepted: 3,
        magRejected: 2,
        imu: 20,
      }),
    ];
    const wrapper = mount(GncNavigationDiagnostics, {
      props: {
        currentTrace: trace,
        referenceTrace: [],
        referenceLabel: "Reference",
        selectedTimeS: 5,
      },
    });

    expect(
      wrapper
        .get('[data-event-source="current"][data-event-kind="accepted"]')
        .attributes("data-event-count"),
    ).toBe("6");
    expect(
      wrapper
        .get('[data-event-source="current"][data-event-kind="rejected"]')
        .attributes("data-event-count"),
    ).toBe("4");
    expect(
      wrapper
        .get('[data-event-source="current"][data-event-kind="imu"]')
        .attributes("data-event-count"),
    ).toBe("20");

    const accepted = wrapper.get(
      '[data-event-source="current"][data-event-kind="accepted"]',
    );
    expect(accepted.attributes("title")).toContain(
      "observed between T+4.000 and T+5.000 s",
    );
    await accepted.trigger("mouseenter");
    await accepted.trigger("click");
    expect(wrapper.emitted("preview")?.[0]).toEqual([5]);
    expect(wrapper.emitted("pin")?.[0]).toEqual([5]);

    const timeline = wrapper.get('[data-testid="gnc-nav-event-timeline"]');
    expect(timeline.attributes("tabindex")).toBe("0");
    expect(
      wrapper
        .findAll("[data-event-source]")
        .every((marker) => marker.attributes("tabindex") === "-1"),
    ).toBe(true);
    await timeline.trigger("focus");
    await timeline.trigger("keydown", { key: "ArrowLeft" });
    await timeline.trigger("keydown", { key: "Enter" });
    expect(wrapper.emitted("pin")?.at(-1)).toEqual([5]);
  });

  it("distinguishes missing covariance from invalid covariance", () => {
    const invalid = traceSample(3, [1, 2, 0, 1, 0, 1], {
      gpsAccepted: 0,
      gpsRejected: 0,
      baroAccepted: 0,
      magRejected: 0,
      imu: 0,
    });
    const unavailable = traceSample(3, null, {
      gpsAccepted: 0,
      gpsRejected: 0,
      baroAccepted: 0,
      magRejected: 0,
      imu: 0,
    });
    const wrapper = mount(GncNavigationDiagnostics, {
      props: {
        currentTrace: [invalid],
        referenceTrace: [unavailable],
        referenceLabel: "Reference",
        selectedTimeS: 3,
      },
    });

    const projection = wrapper.get('[data-nav-projection="NE"]');
    expect(projection.get('[data-projection-readout="current"]').text()).toBe(
      "invalid covariance",
    );
    // J-GNC-REF-LABEL — a reference EXISTS here, so the only thing that can be
    // missing is the covariance itself. The old copy said "unavailable", the
    // same word used when there was no baseline at all — two opposite remedies
    // behind one label.
    expect(projection.get('[data-projection-readout="reference"]').text()).toBe(
      "no covariance published",
    );
    expect(wrapper.find('[data-testid="gnc-nav-no-reference"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="gnc-nav-reference-time"]').exists(),
    ).toBe(true);
  });

  // J-GNC-REF-LABEL — with NO reference trace the absence is a property of the
  // whole card, so it is stated once with its remedy instead of being repeated
  // as a bare "unavailable" under each of the three planes plus the header.
  it("states a missing baseline once instead of once per plane", () => {
    const current = traceSample(3, [1, 0, 0, 0, 1, 0], {
      gpsAccepted: 0,
      gpsRejected: 0,
      baroAccepted: 0,
      magRejected: 0,
      imu: 0,
    });
    const wrapper = mount(GncNavigationDiagnostics, {
      props: {
        currentTrace: [current],
        referenceTrace: [],
        referenceLabel: "No baseline yet",
        selectedTimeS: 3,
      },
    });

    const banner = wrapper.get('[data-testid="gnc-nav-no-reference"]');
    expect(banner.text()).toBe("No baseline — generate one to compare");
    expect(
      wrapper.find('[data-testid="gnc-nav-reference-time"]').exists(),
    ).toBe(false);
    // Three planes, zero reference readouts — the fact is stated exactly once.
    expect(wrapper.findAll("[data-nav-projection]")).toHaveLength(3);
    expect(
      wrapper.findAll('[data-projection-readout="reference"]'),
    ).toHaveLength(0);
    expect(wrapper.text()).not.toContain("unavailable");
  });

  // The toolbar names a baseline and the trajectory chart draws it, while this
  // card said "generate one" — a false instruction, because the baseline is
  // already there. What is missing is the navigation trace ON it.
  it("distinguishes a baseline with no nav trace from no baseline at all", () => {
    const current = traceSample(3, [1, 0, 0, 0, 1, 0], {
      gpsAccepted: 0,
      gpsRejected: 0,
      baroAccepted: 0,
      magRejected: 0,
      imu: 0,
    });
    const wrapper = mount(GncNavigationDiagnostics, {
      props: {
        currentTrace: [current],
        referenceTrace: [],
        referenceLabel: "No-control simulation",
        selectedTimeS: 3,
        hasReferenceRun: true,
      },
    });

    expect(wrapper.find('[data-testid="gnc-nav-no-reference"]').exists()).toBe(
      false,
    );
    const banner = wrapper.get(
      '[data-testid="gnc-nav-reference-no-nav-trace"]',
    );
    expect(banner.text()).toBe(
      "Baseline has no navigation trace — re-run it with navigation diagnostics enabled",
    );
    // Still no reference series to describe — the remedy changed, not the data.
    expect(
      wrapper.findAll('[data-projection-readout="reference"]'),
    ).toHaveLength(0);
  });

  it("keeps the generate-a-baseline remedy when no baseline run exists", () => {
    const current = traceSample(3, [1, 0, 0, 0, 1, 0], {
      gpsAccepted: 0,
      gpsRejected: 0,
      baroAccepted: 0,
      magRejected: 0,
      imu: 0,
    });
    const wrapper = mount(GncNavigationDiagnostics, {
      props: {
        currentTrace: [current],
        referenceTrace: [],
        referenceLabel: "No baseline yet",
        selectedTimeS: 3,
        hasReferenceRun: false,
      },
    });

    expect(
      wrapper.find('[data-testid="gnc-nav-reference-no-nav-trace"]').exists(),
    ).toBe(false);
    expect(wrapper.get('[data-testid="gnc-nav-no-reference"]').text()).toBe(
      "No baseline — generate one to compare",
    );
  });

  it("shows neither absence banner once the baseline publishes a nav trace", () => {
    const sample = traceSample(3, [1, 0, 0, 0, 1, 0], {
      gpsAccepted: 0,
      gpsRejected: 0,
      baroAccepted: 0,
      magRejected: 0,
      imu: 0,
    });
    const wrapper = mount(GncNavigationDiagnostics, {
      props: {
        currentTrace: [sample],
        referenceTrace: [sample],
        referenceLabel: "No-control simulation",
        selectedTimeS: 3,
        hasReferenceRun: true,
      },
    });

    expect(wrapper.find('[data-testid="gnc-nav-no-reference"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="gnc-nav-reference-no-nav-trace"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="gnc-nav-reference-time"]').exists(),
    ).toBe(true);
  });
});
