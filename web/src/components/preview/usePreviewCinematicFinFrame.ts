// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5M -- reusable fin visualizer frame driver for PreviewCinematic.

import type * as THREE from "three";

import type { SnapshotJs } from "@/lib/wasm/types";
import { loggedFinDeflectionRad } from "./finDeflectionVisual";

export interface PreviewCinematicFinFrameRocket {
  readonly group: THREE.Object3D;
  readonly controlSurfaces: readonly THREE.Object3D[];
}

export interface ApplyPreviewCinematicFinFrameOptions {
  rocket: PreviewCinematicFinFrameRocket | null;
  activeSnapshot: Pick<SnapshotJs, "finDeflections"> | null;
}

export interface PreviewCinematicFinFrameState {
  updatedFins: number;
}

export interface PreviewCinematicFinFrameDriver {
  applyFrame: (
    options: ApplyPreviewCinematicFinFrameOptions,
  ) => PreviewCinematicFinFrameState;
}

export function createPreviewCinematicFinFrameDriver(): PreviewCinematicFinFrameDriver {
  function applyFrame(
    options: ApplyPreviewCinematicFinFrameOptions,
  ): PreviewCinematicFinFrameState {
    const { rocket, activeSnapshot } = options;
    const fins = rocket?.controlSurfaces;
    if (!activeSnapshot || !fins) {
      return { updatedFins: 0 };
    }

    const count = fins.length;
    const commands = activeSnapshot.finDeflections;
    for (let i = 0; i < count; ++i) {
      const fin = fins[i];
      // Exact, history-independent replay. Frame-rate smoothing made the same
      // scrubber time render at different angles depending on how it was
      // reached; the post-actuator log is already the physical servo response.
      fin.rotation.x = loggedFinDeflectionRad(commands, i);
    }

    return { updatedFins: count };
  }

  return {
    applyFrame,
  };
}
