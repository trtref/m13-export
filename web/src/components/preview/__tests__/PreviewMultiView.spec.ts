// @vitest-environment jsdom
/* eslint-disable vue/one-component-per-file */
// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 8 -- PreviewMultiView orchestrator contract.

import { mount } from "@vue/test-utils";
import { defineComponent, h } from "vue";
import { describe, expect, it, vi } from "vitest";

import PreviewMultiView from "@/components/preview/PreviewMultiView.vue";
import type { TrajectorySource } from "@/lib/preview/trajectoryTypes";

vi.mock("@/components/preview/PreviewCharts.vue", () => ({
  default: defineComponent({
    name: "PreviewCharts",
    props: {
      source: { type: Object, default: null },
      currentTimeS: { type: Number, required: true },
      height: { type: Number, default: 168 },
      compact: { type: Boolean, default: false },
      variant: { type: String, default: "full" },
      chartSet: { type: String, default: "trajectory" },
    },
    template: `
      <section
        data-testid="stub-preview-charts"
        :data-source="source?.label ?? ''"
        :data-time="currentTimeS"
        :data-height="height"
        :data-compact="compact ? 'true' : 'false'"
        :data-variant="variant"
        :data-chart-set="chartSet"
      />
    `,
  }),
}));

vi.mock("@/components/preview/PreviewMap.vue", () => ({
  default: defineComponent({
    name: "PreviewMap",
    props: {
      source: { type: Object, default: null },
      currentTimeS: { type: Number, required: true },
      height: { type: String, default: "420px" },
      compact: { type: Boolean, default: false },
      showTargetAccuracyReadout: { type: Boolean, default: true },
    },
    template: `
      <section
        data-testid="stub-preview-map"
        :data-source="source?.label ?? ''"
        :data-time="currentTimeS"
        :data-height="height"
        :data-compact="compact ? 'true' : 'false'"
        :data-show-target-readout="showTargetAccuracyReadout ? 'true' : 'false'"
      />
    `,
  }),
}));

vi.mock("@/components/preview/PreviewPlayControls.vue", () => ({
  default: defineComponent({
    name: "PreviewPlayControls",
    props: {
      currentTimeS: { type: Number, required: true },
      startS: { type: Number, required: true },
      endS: { type: Number, required: true },
      isPlaying: { type: Boolean, required: true },
      playSpeed: { type: Number, required: true },
      canPlay: { type: Boolean, default: true },
      waitingForRange: { type: Boolean, default: false },
      stepS: { type: Number, default: 0.01 },
    },
    emits: ["toggle-play", "reset", "seek", "seek-fraction", "speed-change"],
    template: `
      <section
        data-testid="stub-preview-controls"
        :data-time="currentTimeS"
        :data-start="startS"
        :data-end="endS"
        :data-can-play="canPlay ? 'true' : 'false'"
        :data-step="stepS"
      >
        <button data-testid="stub-toggle-play" @click="$emit('toggle-play')" />
        <button data-testid="stub-reset" @click="$emit('reset')" />
        <button data-testid="stub-seek" @click="$emit('seek', 1.25); $emit('seek-fraction', 0.5)" />
        <button data-testid="stub-speed" @click="$emit('speed-change', 2)" />
      </section>
    `,
  }),
}));

function sourceFixture(): TrajectorySource {
  return {
    kind: "cached",
    label: "fixture trajectory",
    samples: [],
    metadata: {
      durationSec: 4,
      apogee_m: 0,
      apogeeIndex: 0,
      max_q_pa: 0,
      maxQIndex: 0,
      maxG: 0,
      reliable: true,
      unreliableReason: null,
      flight_time_s: 4,
      dtHistorySec: 0.25,
      impactEvent: null,
      minAltitudeM: 0,
      missDistanceM: null,
      missVerticalM: null,
      missMetricKind: null,
      missIntercepted: null,
      missHit: null,
      missPhysicalHit: null,
      missTofMet: null,
      terminalVelocityMps: null,
      terminalVelocityMet: null,
      launchSite: { lat: 0, lon: 0, alt: 0 },
      impactSite: { lat: 0, lon: 0, alt: 0 },
      stageEventIndices: [],
    },
    timeRange: { start_s: 0, end_s: 4 },
    sampleCount: 0,
    tickAt: () => null,
  };
}

function mountOrchestrator() {
  return mount(PreviewMultiView, {
    props: {
      source: sourceFixture(),
      currentTimeS: 1,
      isPlaying: false,
      playSpeed: 1,
      stepS: 0.25,
    },
    slots: {
      cinematic: (slotProps) =>
        h("div", {
          "data-testid": "cinematic-slot",
          "data-active": String(slotProps.active),
          "data-compact": String(slotProps.compact),
        }),
    },
  });
}

describe("PreviewMultiView", () => {
  it("defaults to the cinematic slot and exposes synchronized tabs", () => {
    const wrapper = mountOrchestrator();

    expect(
      wrapper
        .find('[data-testid="preview-multiview"]')
        .attributes("data-active-view"),
    ).toBe("cinematic");
    expect(
      wrapper.find('[data-testid="cinematic-slot"]').attributes("data-active"),
    ).toBe("true");
    expect(
      wrapper
        .find('[data-testid="preview-view-tab-cinematic"]')
        .attributes("aria-selected"),
    ).toBe("true");
    expect(
      wrapper.find('[data-testid="preview-view-tab-charts"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="preview-view-tab-map"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="preview-source-label"]').text(),
    ).toContain("fixture trajectory");
  });

  it("keeps view chrome inside the foreground display surface", () => {
    const wrapper = mountOrchestrator();
    const foreground = wrapper.find('[data-testid="preview-foreground"]');

    expect(
      foreground.find('[data-testid="preview-overlay-toolbar"]').exists(),
    ).toBe(true);
    expect(
      foreground.find('[data-testid="preview-view-switcher"]').exists(),
    ).toBe(true);
    expect(wrapper.find("section.preview-multiview > header").exists()).toBe(
      false,
    );
  });

  it("switches foreground renderers without losing the shared time/source props", async () => {
    const wrapper = mountOrchestrator();

    await wrapper
      .find('[data-testid="preview-view-tab-charts"]')
      .trigger("click");

    expect(
      wrapper
        .find('[data-testid="preview-foreground"]')
        .attributes("data-view"),
    ).toBe("charts");
    const chart = wrapper.find('[data-testid="stub-preview-charts"]');
    expect(chart.attributes("data-source")).toBe("fixture trajectory");
    expect(chart.attributes("data-time")).toBe("1");
    expect(wrapper.emitted("view-change")?.[0]).toEqual(["charts"]);

    await wrapper.setProps({ currentTimeS: 2.5 });
    expect(
      wrapper
        .find('[data-testid="stub-preview-charts"]')
        .attributes("data-time"),
    ).toBe("2.5");

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");

    expect(
      wrapper
        .find('[data-testid="preview-foreground"]')
        .attributes("data-view"),
    ).toBe("map");
    const map = wrapper.find('[data-testid="stub-preview-map"]');
    expect(map.attributes("data-source")).toBe("fixture trajectory");
    expect(map.attributes("data-time")).toBe("2.5");
    expect(map.attributes("data-height")).toBe("420px");
  });

  it("passes compact sizing through charts, map, and the cinematic slot", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 1,
        isPlaying: false,
        playSpeed: 1,
        compact: true,
        foregroundMinHeight: "220px",
        chartHeight: 116,
        mapHeight: "260px",
      },
      slots: {
        cinematic: (slotProps) =>
          h("div", {
            "data-testid": "cinematic-slot",
            "data-compact": String(slotProps.compact),
          }),
      },
    });

    expect(
      wrapper
        .find('[data-testid="preview-multiview"]')
        .attributes("data-compact"),
    ).toBe("true");
    expect(
      wrapper.find('[data-testid="cinematic-slot"]').attributes("data-compact"),
    ).toBe("true");
    expect(
      wrapper.find('[data-testid="preview-foreground"]').attributes("style"),
    ).toContain("min-height: 220px");

    await wrapper
      .find('[data-testid="preview-view-tab-charts"]')
      .trigger("click");
    const chart = wrapper.find('[data-testid="stub-preview-charts"]');
    expect(chart.attributes("data-height")).toBe("116");
    expect(chart.attributes("data-compact")).toBe("true");
    expect(
      wrapper.find('[data-testid="preview-foreground"]').attributes("style"),
    ).toContain("max-height: 520px");

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");
    const map = wrapper.find('[data-testid="stub-preview-map"]');
    expect(map.attributes("data-height")).toBe("260px");
    expect(map.attributes("data-compact")).toBe("true");
  });

  it("keeps cinema, charts, and map mutually exclusive", async () => {
    const wrapper = mountOrchestrator();

    expect(wrapper.find('[data-testid="cinematic-slot"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="stub-preview-charts"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="stub-preview-map"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="preview-thumbnails"]').exists()).toBe(
      false,
    );

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");

    expect(
      wrapper
        .find('[data-testid="preview-foreground"]')
        .attributes("data-view"),
    ).toBe("map");
    expect(wrapper.find('[data-testid="cinematic-slot"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="stub-preview-charts"]').exists()).toBe(
      false,
    );
    expect(wrapper.findAll('[data-testid="stub-preview-map"]')).toHaveLength(1);

    await wrapper
      .find('[data-testid="preview-view-tab-charts"]')
      .trigger("click");

    expect(
      wrapper
        .find('[data-testid="preview-foreground"]')
        .attributes("data-view"),
    ).toBe("charts");
    expect(wrapper.find('[data-testid="cinematic-slot"]').exists()).toBe(false);
    expect(wrapper.findAll('[data-testid="stub-preview-charts"]')).toHaveLength(
      1,
    );
    expect(wrapper.find('[data-testid="stub-preview-map"]').exists()).toBe(
      false,
    );
  });

  it("can opt out of the standalone Charts pane without removing embedded mini charts", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 1,
        isPlaying: false,
        playSpeed: 1,
        showChartsPane: false,
        showMiniCharts: true,
        miniChartsCollapsible: true,
        chartSet: "flight",
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    expect(
      wrapper.find('[data-testid="preview-view-tab-cinematic"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="preview-view-tab-charts"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="preview-view-tab-map"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="preview-mini-charts-shell"]').exists(),
    ).toBe(true);

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");
    expect(
      wrapper
        .find('[data-testid="preview-foreground"]')
        .attributes("data-view"),
    ).toBe("map");
    expect(
      wrapper.find('[data-testid="preview-mini-charts-shell"]').exists(),
    ).toBe(true);
  });

  it("exposes a synchronized shared overlay slot across cinematic and map views", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 1,
        isPlaying: false,
        playSpeed: 1,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
        sharedOverlay: (slotProps) =>
          h("div", {
            "data-testid": "shared-overlay-slot",
            "data-active-view": String(slotProps.activeView),
            "data-immersive": String(slotProps.immersive),
            "data-compact": String(slotProps.compact),
          }),
      },
    });

    const shell = wrapper.find('[data-testid="preview-shared-overlay-shell"]');
    expect(shell.exists()).toBe(true);
    expect(
      wrapper
        .find('[data-testid="shared-overlay-slot"]')
        .attributes("data-active-view"),
    ).toBe("cinematic");

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");
    expect(
      wrapper
        .find('[data-testid="shared-overlay-slot"]')
        .attributes("data-active-view"),
    ).toBe("map");

    await wrapper
      .find('[data-testid="preview-view-tab-charts"]')
      .trigger("click");
    expect(
      wrapper
        .find('[data-testid="shared-overlay-slot"]')
        .attributes("data-active-view"),
    ).toBe("charts");
  });

  it("reserves a real grid row for a decision dock instead of overlaying preview chrome", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 1,
        isPlaying: false,
        playSpeed: 1,
        immersive: true,
        immersiveHeight: "780px",
        decisionDockActive: true,
        showMapTargetAccuracyReadout: false,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
        decisionDock: () =>
          h("div", { "data-testid": "decision-dock-slot" }),
      },
    });

    const root = wrapper.get('[data-testid="preview-multiview"]');
    expect(root.attributes("data-has-decision-dock")).toBe("true");
    expect(root.attributes("style")).toContain("height: 780px");
    expect(
      wrapper.get('[data-testid="preview-decision-dock"]').find(
        '[data-testid="decision-dock-slot"]',
      ).exists(),
    ).toBe(true);
    const canvasSurface = wrapper.get(
      '[data-testid="preview-canvas-surface"]',
    );
    expect(canvasSurface.attributes("style")).toContain("min-height: 0");
    expect(canvasSurface.attributes("style")).toContain("height: 100%");

    await wrapper.get('[data-testid="preview-view-tab-map"]').trigger("click");
    expect(
      wrapper.get('[data-testid="stub-preview-map"]').attributes(
        "data-show-target-readout",
      ),
    ).toBe("false");
  });

  it("can pin mini charts over cinematic and map while keeping Charts full-size", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 1,
        isPlaying: false,
        playSpeed: 1,
        showMiniCharts: true,
        miniChartsHeight: 72,
        chartSet: "flight",
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    let miniShell = wrapper.find('[data-testid="preview-mini-charts-shell"]');
    expect(miniShell.exists()).toBe(true);
    expect(miniShell.attributes("data-view")).toBe("cinematic");
    expect(
      miniShell
        .find('[data-testid="stub-preview-charts"]')
        .attributes("data-variant"),
    ).toBe("mini");
    expect(
      miniShell
        .find('[data-testid="stub-preview-charts"]')
        .attributes("data-chart-set"),
    ).toBe("flight");
    expect(
      miniShell
        .find('[data-testid="stub-preview-charts"]')
        .attributes("data-height"),
    ).toBe("72");
    expect(
      miniShell
        .find('[data-testid="stub-preview-charts"]')
        .attributes("data-compact"),
    ).toBe("true");
    expect(
      wrapper.find('[data-testid="preview-mini-charts-collapse"]').exists(),
    ).toBe(false);

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");
    miniShell = wrapper.find('[data-testid="preview-mini-charts-shell"]');
    expect(miniShell.exists()).toBe(true);
    expect(miniShell.attributes("data-view")).toBe("map");
    expect(wrapper.findAll('[data-testid="stub-preview-charts"]')).toHaveLength(
      1,
    );

    await wrapper
      .find('[data-testid="preview-view-tab-charts"]')
      .trigger("click");

    expect(
      wrapper.find('[data-testid="preview-mini-charts-shell"]').exists(),
    ).toBe(false);
    const fullChart = wrapper.find('[data-testid="stub-preview-charts"]');
    expect(fullChart.attributes("data-variant")).toBe("full");
    expect(fullChart.attributes("data-chart-set")).toBe("flight");
    expect(fullChart.attributes("data-height")).toBe("168");
    expect(fullChart.attributes("data-compact")).toBe("false");
  });

  it("keeps opt-in mini charts expanded by default with an accessible collapse control", () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 1,
        isPlaying: false,
        playSpeed: 1,
        showMiniCharts: true,
        miniChartsCollapsible: true,
        chartSet: "flight",
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    const shell = wrapper.find('[data-testid="preview-mini-charts-shell"]');
    const collapse = wrapper.find(
      '[data-testid="preview-mini-charts-collapse"]',
    );

    expect(shell.attributes("id")).toBe("preview-mini-charts-panel");
    expect(shell.attributes("data-collapsed")).toBe("false");
    expect(shell.classes()).toContain("visible");
    expect(collapse.attributes("aria-expanded")).toBe("true");
    expect(collapse.attributes("aria-controls")).toBe(
      "preview-mini-charts-panel",
    );
    expect(collapse.attributes("aria-label")).toBe(
      "Hide flight telemetry charts",
    );
    expect(collapse.attributes("title")).toBe("Hide flight telemetry charts");
    expect(
      wrapper.find('[data-testid="preview-mini-charts-restore"]').exists(),
    ).toBe(false);
  });

  it("collapses to a right-edge restore tab and preserves state across time and view updates", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 1,
        isPlaying: false,
        playSpeed: 1,
        showMiniCharts: true,
        miniChartsCollapsible: true,
        chartSet: "flight",
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    await wrapper
      .find('[data-testid="preview-mini-charts-collapse"]')
      .trigger("click");

    let shell = wrapper.find('[data-testid="preview-mini-charts-shell"]');
    let restore = wrapper.find('[data-testid="preview-mini-charts-restore"]');
    expect(shell.exists()).toBe(true);
    expect(shell.attributes("data-collapsed")).toBe("true");
    expect(shell.attributes("aria-hidden")).toBe("true");
    expect(shell.classes()).toContain("invisible");
    expect(shell.classes()).toContain("opacity-0");
    expect(restore.attributes("aria-expanded")).toBe("false");
    expect(restore.attributes("aria-controls")).toBe(
      "preview-mini-charts-panel",
    );
    expect(restore.attributes("aria-label")).toBe(
      "Show flight telemetry charts",
    );
    expect(restore.attributes("title")).toBe("Show flight telemetry charts");

    await wrapper.setProps({ currentTimeS: 2.5, isPlaying: true });
    expect(
      shell.find('[data-testid="stub-preview-charts"]').attributes("data-time"),
    ).toBe("2.5");
    expect(
      wrapper
        .find('[data-testid="preview-mini-charts-restore"]')
        .attributes("aria-expanded"),
    ).toBe("false");

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");
    shell = wrapper.find('[data-testid="preview-mini-charts-shell"]');
    restore = wrapper.find('[data-testid="preview-mini-charts-restore"]');
    expect(shell.attributes("data-view")).toBe("map");
    expect(shell.attributes("data-collapsed")).toBe("true");
    expect(restore.exists()).toBe(true);

    await wrapper
      .find('[data-testid="preview-view-tab-charts"]')
      .trigger("click");
    expect(
      wrapper.find('[data-testid="preview-mini-charts-restore"]').exists(),
    ).toBe(false);

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");
    shell = wrapper.find('[data-testid="preview-mini-charts-shell"]');
    restore = wrapper.find('[data-testid="preview-mini-charts-restore"]');
    expect(shell.attributes("data-collapsed")).toBe("true");
    expect(restore.exists()).toBe(true);

    await restore.trigger("click");
    shell = wrapper.find('[data-testid="preview-mini-charts-shell"]');
    expect(shell.attributes("data-collapsed")).toBe("false");
    expect(shell.classes()).toContain("visible");
    expect(
      wrapper.find('[data-testid="preview-mini-charts-restore"]').exists(),
    ).toBe(false);
    expect(
      wrapper
        .find('[data-testid="preview-mini-charts-collapse"]')
        .attributes("aria-expanded"),
    ).toBe("true");
  });

  it("forwards playback events from the shared transport", async () => {
    const wrapper = mountOrchestrator();

    expect(
      wrapper.find('[data-testid="preview-transport-shell"]').exists(),
    ).toBe(true);
    const controls = wrapper.find('[data-testid="stub-preview-controls"]');
    expect(controls.attributes("data-start")).toBe("0");
    expect(controls.attributes("data-end")).toBe("4");
    expect(controls.attributes("data-can-play")).toBe("true");
    expect(controls.attributes("data-step")).toBe("0.25");

    await wrapper.find('[data-testid="stub-toggle-play"]').trigger("click");
    await wrapper.find('[data-testid="stub-reset"]').trigger("click");
    await wrapper.find('[data-testid="stub-seek"]').trigger("click");
    await wrapper.find('[data-testid="stub-speed"]').trigger("click");
    await wrapper.find('[data-testid="preview-popout"]').trigger("click");

    expect(wrapper.emitted("toggle-play")).toHaveLength(1);
    expect(wrapper.emitted("reset")).toHaveLength(1);
    expect(wrapper.emitted("seek")?.[0]).toEqual([1.25]);
    expect(wrapper.emitted("seek-fraction")?.[0]).toEqual([0.5]);
    expect(wrapper.emitted("speed-change")?.[0]).toEqual([2]);
    expect(wrapper.emitted("pop-out")?.[0]).toEqual(["cinematic"]);
  });

  it("can hide the outer transport when a view supplies in-frame controls", () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 0,
        isPlaying: false,
        playSpeed: 1,
        showTransport: false,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    expect(
      wrapper.find('[data-testid="preview-transport-shell"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="stub-preview-controls"]').exists()).toBe(
      false,
    );
  });

  it("expands the foreground display in immersive mode without changing view ownership", () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 0,
        isPlaying: false,
        playSpeed: 1,
        immersive: true,
        showTransport: false,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    const foreground = wrapper.find('[data-testid="preview-foreground"]');
    expect(foreground.attributes("data-immersive")).toBe("true");
    expect(foreground.attributes("data-view")).toBe("cinematic");
    expect(foreground.attributes("style")).toContain(
      "min-height: calc(100vh - 96px)",
    );
    expect(foreground.attributes("style")).toContain(
      "height: calc(100vh - 96px)",
    );
    expect(wrapper.find("section.preview-multiview").classes()).toContain(
      "border-0",
    );
    expect(wrapper.find("section.preview-multiview").classes()).toContain(
      "bg-transparent",
    );
    expect(
      wrapper.find("section.preview-multiview > div.grid").classes(),
    ).toContain("p-0");
    expect(foreground.classes()).toContain("border-0");
    expect(foreground.classes()).toContain("bg-transparent");
    const toolbar = wrapper.find('[data-testid="preview-overlay-toolbar"]');
    expect(toolbar.exists()).toBe(true);
    expect(toolbar.classes()).toContain("w-auto");
    expect(toolbar.classes()).not.toContain("right-14");
    expect(toolbar.classes()).not.toContain("justify-between");
    expect(
      wrapper.find('[data-testid="preview-view-switcher"]').classes(),
    ).toContain("bg-graphite/75");
    expect(
      wrapper.find('[data-testid="preview-analysis-toggle"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="preview-popout"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="preview-source-label"]').exists()).toBe(
      false,
    );
  });

  it("lets the map fill the immersive foreground instead of keeping the fixed strip height", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 0,
        isPlaying: false,
        playSpeed: 1,
        immersive: true,
        showTransport: false,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");

    const foreground = wrapper.find('[data-testid="preview-foreground"]');
    expect(foreground.attributes("data-view")).toBe("map");
    expect(foreground.attributes("style")).toContain(
      "height: calc(100vh - 96px)",
    );
    expect(
      foreground
        .find('[data-testid="stub-preview-map"]')
        .attributes("data-height"),
    ).toBe("100%");
    expect(
      foreground
        .find('[data-testid="preview-inframe-transport-shell"]')
        .exists(),
    ).toBe(true);
    expect(
      foreground.find('[data-testid="stub-preview-controls"]').exists(),
    ).toBe(true);
  });

  it("keeps shared in-frame playback controls available across immersive views", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 0,
        isPlaying: false,
        playSpeed: 1,
        immersive: true,
        showTransport: false,
        stepS: 0.25,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    expect(
      wrapper.find('[data-testid="preview-transport-shell"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="preview-inframe-transport-shell"]').exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="stub-preview-controls"]')
        .attributes("data-step"),
    ).toBe("0.25");

    await wrapper.find('[data-testid="preview-view-tab-map"]').trigger("click");
    expect(
      wrapper.find('[data-testid="preview-inframe-transport-shell"]').exists(),
    ).toBe(true);
    await wrapper.find('[data-testid="stub-toggle-play"]').trigger("click");
    await wrapper.find('[data-testid="stub-seek"]').trigger("click");

    await wrapper
      .find('[data-testid="preview-view-tab-charts"]')
      .trigger("click");
    expect(
      wrapper.find('[data-testid="preview-inframe-transport-shell"]').exists(),
    ).toBe(true);
    await wrapper.find('[data-testid="stub-speed"]').trigger("click");

    expect(wrapper.emitted("toggle-play")).toHaveLength(1);
    expect(wrapper.emitted("seek")?.[0]).toEqual([1.25]);
    expect(wrapper.emitted("seek-fraction")?.[0]).toEqual([0.5]);
    expect(wrapper.emitted("speed-change")?.[0]).toEqual([2]);
  });

  it("keeps the analysis entry reachable when immersive mode starts focused", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 0,
        isPlaying: false,
        playSpeed: 1,
        immersive: true,
        showTransport: false,
        analysisOpen: false,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    expect(wrapper.find('[data-testid="preview-focus-label"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="preview-analysis-toggle"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="preview-popout"]').exists()).toBe(false);

    await wrapper
      .find('[data-testid="preview-analysis-toggle"]')
      .trigger("click");

    expect(wrapper.emitted("analysis-toggle")).toHaveLength(1);
    expect(wrapper.emitted("view-change")?.[0]).toEqual(["charts"]);
  });

  it("disables transport when no source is attached", () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: null,
        currentTimeS: 0,
        isPlaying: false,
        playSpeed: 1,
      },
    });

    expect(
      wrapper.find('[data-testid="preview-source-label"]').text(),
    ).toContain("No trajectory source");
    expect(
      wrapper
        .find('[data-testid="stub-preview-controls"]')
        .attributes("data-can-play"),
    ).toBe("false");
  });

  it("can start in focused cinematic mode and reveal analysis on demand", async () => {
    const wrapper = mount(PreviewMultiView, {
      props: {
        source: sourceFixture(),
        currentTimeS: 0,
        isPlaying: false,
        playSpeed: 1,
        analysisOpen: false,
      },
      slots: {
        cinematic: () => h("div", { "data-testid": "cinematic-slot" }),
      },
    });

    expect(wrapper.find('[data-testid="preview-focus-label"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="preview-view-switcher"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="preview-thumbnails"]').exists()).toBe(
      false,
    );
    expect(
      wrapper
        .find('[data-testid="preview-foreground"]')
        .attributes("data-view"),
    ).toBe("cinematic");

    await wrapper
      .find('[data-testid="preview-analysis-toggle"]')
      .trigger("click");

    expect(wrapper.emitted("analysis-toggle")).toHaveLength(1);
    expect(wrapper.emitted("view-change")?.[0]).toEqual(["charts"]);
  });
});
