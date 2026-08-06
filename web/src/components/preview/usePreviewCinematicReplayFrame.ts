// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5I -- reusable rocket pose + replay trail frame driver.

import * as THREE from "three";

import {
  nedToScenePoint,
  type FlightTrail,
  type NedToScene,
} from "@/components/playground/flightTrail";
import { phaseStringToInt } from "@/components/playground/useSimHud";
import { closestSampleIndex } from "@/lib/telemetry-index";
import { sceneScalarFromNedScale } from "@/lib/scene-scaling";
import {
  setModelQuaternionFromBodyToLaunchNed,
  setModelQuaternionFromNedEuler,
} from "@/lib/three/modelAttitude";
import { finiteBodyGroundContactOffsetFromSupportM } from "@/lib/cesium/vehicleGroundContact";
import type { TelemetrySample } from "@/lib/mock-telemetry";
import {
  replayAxisCorrectionQuaternion,
  type ReplayAxisConvention,
} from "@/lib/replayAxisConvention";

const GROUND_CLEARANCE_M = 0.02;

export type PreviewCinematicPointSample = Pick<
  TelemetrySample,
  "alt" | "ground_clearance_m" | "north_m" | "east_m"
>;

export type PreviewCinematicPoseSample = PreviewCinematicPointSample &
  Pick<TelemetrySample, "pitch" | "roll" | "yaw" | "quat_body_to_launch_ned">;

export type PreviewCinematicTrailSample = Pick<
  TelemetrySample,
  "t" | "alt" | "phase" | "north_m" | "east_m" | "pitch" | "roll" | "yaw"
>;

export type PreviewCinematicTrail = Pick<
  FlightTrail,
  "capacity" | "clear" | "push"
>;

export interface ApplyPreviewCinematicReplayFrameOptions {
  rocketGroup: THREE.Object3D | null;
  poseSample: PreviewCinematicPoseSample | null;
  trail: PreviewCinematicTrail | null;
  telemetrySamples: readonly PreviewCinematicTrailSample[] | null | undefined;
  scrubberT: number;
  adaptiveScale: NedToScene;
  axisConvention?: ReplayAxisConvention;
}

export interface PreviewCinematicReplayFrameDriver {
  readonly lastTrailSampleIdx: number;
  resetTrail: (trail?: PreviewCinematicTrail | null) => void;
  applyFrame: (options: ApplyPreviewCinematicReplayFrameOptions) => void;
}

function sampleToScenePoint(
  sample: PreviewCinematicPointSample,
  adaptiveScale: NedToScene,
): { x: number; y: number; z: number } {
  return nedToScenePoint(
    [sample.north_m ?? 0, sample.east_m ?? 0, -sample.alt],
    adaptiveScale,
  );
}

export function createPreviewCinematicReplayFrameDriver(): PreviewCinematicReplayFrameDriver {
  const groundClearanceBox = new THREE.Box3();
  const savedPosition = new THREE.Vector3();
  const axisCorrection = new THREE.Quaternion();
  let lastTrailSampleIdx = -1;

  function groundClearanceOffsetForCurrentAttitude(
    group: THREE.Object3D,
    sourceClearanceSceneUnits: number | null,
    contactMarginSceneUnits: number,
  ): number {
    savedPosition.copy(group.position);
    group.position.set(0, 0, 0);
    group.updateMatrixWorld(true);
    groundClearanceBox.setFromObject(group);
    group.position.copy(savedPosition);
    group.updateMatrixWorld(true);

    const minY = groundClearanceBox.min.y;
    const supportSceneUnits = Number.isFinite(minY) ? Math.max(0, -minY) : 0;
    return finiteBodyGroundContactOffsetFromSupportM(
      sourceClearanceSceneUnits,
      supportSceneUnits,
      contactMarginSceneUnits,
    );
  }

  function sourceGroundClearanceM(
    sample: PreviewCinematicPointSample,
  ): number | null {
    if (Number.isFinite(sample.ground_clearance_m)) {
      return sample.ground_clearance_m as number;
    }
    // Legacy/flat-NED fixtures predate the explicit clearance wire. Their
    // `alt` is the only source-backed distance to the flat launch-pad plane.
    return Number.isFinite(sample.alt) ? sample.alt : null;
  }

  function resetTrail(trail?: PreviewCinematicTrail | null): void {
    trail?.clear();
    lastTrailSampleIdx = -1;
  }

  function applyRocketPose(
    rocketGroup: THREE.Object3D,
    sample: PreviewCinematicPoseSample,
    adaptiveScale: NedToScene,
    axisConvention: ReplayAxisConvention,
  ): void {
    if (sample.quat_body_to_launch_ned) {
      setModelQuaternionFromBodyToLaunchNed(
        rocketGroup.quaternion,
        sample.quat_body_to_launch_ned,
      );
    } else {
      setModelQuaternionFromNedEuler(
        rocketGroup.quaternion,
        sample.pitch,
        sample.roll,
        sample.yaw,
      );
    }
    axisCorrection.set(
      ...replayAxisCorrectionQuaternion(axisConvention, "three-y-forward"),
    );
    rocketGroup.quaternion.multiply(axisCorrection).normalize();

    const p = sampleToScenePoint(sample, adaptiveScale);
    const sceneUnitsPerMeter = sceneScalarFromNedScale(adaptiveScale);
    const sourceClearanceM = sourceGroundClearanceM(sample);
    const clearanceOffset = groundClearanceOffsetForCurrentAttitude(
      rocketGroup,
      sourceClearanceM == null ? null : sourceClearanceM * sceneUnitsPerMeter,
      GROUND_CLEARANCE_M * sceneUnitsPerMeter,
    );
    rocketGroup.position.set(p.x, p.y + clearanceOffset, p.z);
  }

  function pushTrailSample(
    trail: PreviewCinematicTrail,
    sample: PreviewCinematicTrailSample,
    adaptiveScale: NedToScene,
  ): void {
    const p = sampleToScenePoint(sample, adaptiveScale);
    trail.push({
      x: p.x,
      y: p.y,
      z: p.z,
      phase: phaseStringToInt(sample.phase),
    });
  }

  function updateTrail(
    trail: PreviewCinematicTrail,
    samples: readonly PreviewCinematicTrailSample[],
    scrubberT: number,
    adaptiveScale: NedToScene,
  ): void {
    if (samples.length === 0) return;

    const idx = closestSampleIndex(samples, scrubberT);
    const maxTrailCatchUp = trail.capacity;

    if (idx > lastTrailSampleIdx) {
      const startInclusive = Math.max(
        lastTrailSampleIdx + 1,
        idx + 1 - maxTrailCatchUp,
      );
      for (let i = startInclusive; i <= idx; ++i) {
        pushTrailSample(trail, samples[i], adaptiveScale);
      }
      lastTrailSampleIdx = idx;
      return;
    }

    if (idx < lastTrailSampleIdx) {
      trail.clear();
      const startInclusive = Math.max(0, idx + 1 - maxTrailCatchUp);
      for (let i = startInclusive; i <= idx; ++i) {
        pushTrailSample(trail, samples[i], adaptiveScale);
      }
      lastTrailSampleIdx = idx;
    }
  }

  function applyFrame(options: ApplyPreviewCinematicReplayFrameOptions): void {
    const {
      rocketGroup,
      poseSample,
      trail,
      telemetrySamples,
      scrubberT,
      adaptiveScale,
      axisConvention = "ned-frd",
    } = options;

    if (!rocketGroup) return;

    if (poseSample) {
      applyRocketPose(rocketGroup, poseSample, adaptiveScale, axisConvention);
    }

    if (trail && telemetrySamples) {
      updateTrail(trail, telemetrySamples, scrubberT, adaptiveScale);
    }
  }

  return {
    get lastTrailSampleIdx() {
      return lastTrailSampleIdx;
    },
    resetTrail,
    applyFrame,
  };
}
