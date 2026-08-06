// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 4 -- source-level contract for the shared preview controls.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/PreviewPlayControls.vue"),
  "utf-8",
);
const MESSAGES = readFileSync(resolve(WEB_ROOT, "i18n/messages.ts"), "utf-8");

describe("PreviewPlayControls.vue", () => {
  it("is a stateless preview toolbar with stable test hooks", () => {
    expect(SRC).toContain('data-testid="preview-play-controls"');
    expect(SRC).toContain('data-testid="preview-play-toggle"');
    expect(SRC).toContain('data-testid="preview-reset"');
    expect(SRC).toContain('data-testid="preview-time-readout"');
    expect(SRC).toContain('data-testid="preview-time-scrubber"');
    expect(SRC).toContain('data-testid="preview-speed-controls"');
  });

  it("uses lucide icon buttons for playback and reset", () => {
    expect(SRC).toMatch(
      /import \{ Pause, Play, RotateCcw \} from 'lucide-vue-next'/,
    );
    expect(SRC).toMatch(/<Pause[\s\S]*?v-if="props\.isPlaying"/);
    expect(SRC).toMatch(/<Play[\s\S]*?v-else/);
    expect(SRC).toMatch(/<RotateCcw/);
  });

  it("declares the Phase 4 playback event surface", () => {
    expect(SRC).toMatch(/\(e: 'toggle-play'\): void/);
    expect(SRC).toMatch(/\(e: 'reset'\): void/);
    expect(SRC).toMatch(/\(e: 'seek', t_s: number\): void/);
    expect(SRC).toMatch(/\(e: 'seek-fraction', fraction: number\): void/);
    expect(SRC).toMatch(/\(e: 'speed-change', speed: number\): void/);
  });

  it("keeps buttons accessible and non-submitting", () => {
    expect(SRC).toMatch(
      /data-testid="preview-play-toggle"[\s\S]*?type="button"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-play-toggle"[\s\S]*?:aria-pressed="props\.isPlaying"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-play-toggle"[\s\S]*?@click="emit\('toggle-play'\)"/,
    );
    expect(SRC).toMatch(/data-testid="preview-reset"[\s\S]*?type="button"/);
    expect(SRC).toMatch(
      /data-testid="preview-reset"[\s\S]*?:disabled="!canReset"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-reset"[\s\S]*?@click="emit\('reset'\)"/,
    );
  });

  it("binds the slider to the exact source range and emits both seek forms", () => {
    expect(SRC).toMatch(
      /data-testid="preview-time-scrubber"[\s\S]*?:min="minTime"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-time-scrubber"[\s\S]*?:max="maxTime"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-time-scrubber"[\s\S]*?step="any"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-time-scrubber"[\s\S]*?:value="clampedTime"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-time-scrubber"[\s\S]*?@input="onScrubInput"/,
    );
    expect(SRC).toMatch(
      /data-testid="preview-time-scrubber"[\s\S]*?@keydown="onScrubKeydown"/,
    );
    expect(SRC).toContain("emit('seek', clamped)");
    expect(SRC).toMatch(/emit\(\s*'seek-fraction'/);
  });

  it("keeps the off-grid terminal sample reachable while keyboard arrows retain source cadence", () => {
    expect(SRC).toMatch(/case 'End':[\s\S]*?next = maxTime\.value/);
    expect(SRC).toMatch(/case 'Home':[\s\S]*?next = minTime\.value/);
    expect(SRC).toMatch(
      /case 'ArrowRight':[\s\S]*?clampedTime\.value \+ stepS/,
    );
    expect(SRC).toContain("props.stepS > 0 ? props.stepS : 0.01");
    expect(SRC).toContain("event.preventDefault()");
  });

  it("renders segmented speed buttons from the shared presets", () => {
    expect(SRC).toContain("PREVIEW_PLAY_SPEEDS");
    expect(SRC).toMatch(/v-for="speed in speedOptions"/);
    expect(SRC).toMatch(/:aria-pressed="props\.playSpeed === speed"/);
    expect(SRC).toMatch(/@click="onSpeedClick\(speed\)"/);
    expect(SRC).toContain("emit('speed-change', speed)");
  });

  it("defines EN and AR i18n keys for every label", () => {
    expect(MESSAGES).toContain("previewPlayControls: {");
    expect(MESSAGES).toContain("Preview playback controls");
    expect(MESSAGES).toContain("Play preview");
    expect(MESSAGES).toContain("Pause preview");
    expect(MESSAGES).toContain("Restart preview");
    expect(MESSAGES).toContain("Waiting for trajectory buffer");
    expect(MESSAGES).toContain("عَناصِر تَحَكُّم مُعايَنَة المَسار");
    expect(MESSAGES).toContain("تَشغيل المُعايَنَة");
    expect(MESSAGES).toContain("بانتِظار مَخزَن المَسار");
  });
});
