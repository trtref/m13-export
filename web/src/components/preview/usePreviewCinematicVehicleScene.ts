// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5F -- reusable rocket/launcher host for PreviewCinematic.

import * as THREE from "three";
import { GLTFExporter } from "three/examples/jsm/exporters/GLTFExporter.js";

import { fetchRocketSpec } from "@/api/rockets";
import { enhanceRocketWithParts } from "@/composers/applyParts";
import {
  buildRocket,
  defaultRocketMaterials,
  disposeRocket,
  partMaterialMap,
  type BuiltRocket,
} from "@/composers/buildRocket";
import {
  buildLauncher,
  disposeLauncher,
  launcherPartMaterialMap,
  type BuiltLauncher,
} from "@/composers/buildLauncher";
import { enhanceLauncherWithParts } from "@/composers/applyLauncherParts";
import { vehicleDraftToSpec } from "@/composers/draftToSpec";
import { deriveLauncherConfigForRocket } from "@/composers/launcherScale";
import type { LaunchModeSpec } from "@/types/simulationScenario";
import type { LaunchModeRequest } from "@/api/sim";
import {
  LAUNCHER_ARCHETYPES,
  type LauncherArchetype,
  type StageGeometrySpec,
} from "@/types/rocket";
import type { VehicleDraft } from "@/types/vehicle";
import type { VehicleGroundContactEnvelope } from "@/lib/cesium/vehicleGroundContact";

type VisibleCinematicLauncherArchetype = Exclude<
  LauncherArchetype,
  "free_body"
>;

// A valid vehicle draft cannot collapse below five centimetres on every axis.
// This catches NaN-poisoned/degenerate composer output before Cesium accepts a
// technically valid GLB that contains only a tiny surviving child mesh.
const MIN_CINEMATIC_ROCKET_EXTENT_M = 0.05;

export interface BuildPreviewCinematicVehicleSceneOptions {
  scene: THREE.Scene;
  signal: AbortSignal;
  vehicleDraft: VehicleDraft;
  launcherSelection: PreviewCinematicLauncherSelection;
  ensureRocketStoreLoaded: () => Promise<unknown>;
  getDefaultRocketId: () => string | null | undefined;
  getDefaultRocketName: () => string | null | undefined;
  /**
   * Legacy convenience fallback for ordinary previews. External recordings
   * without a vehicle identity disable this so the current mutable/default
   * catalog rocket cannot silently impersonate the recorded vehicle.
   */
  allowDefaultRocketFallback?: boolean;
}

export interface PreviewCinematicLauncherSelection {
  /** Exact physical archetype to render; null/free_body intentionally has no mesh. */
  archetype: LauncherArchetype | null;
  /** Operator-authored dimensions/configuration forwarded to the shared builder. */
  explicitConfig?: Record<string, unknown>;
  /** Provenance is retained so callers/tests cannot silently swap run and live state. */
  source: "run_snapshot" | "live_draft_legacy";
}

export interface ResolvePreviewCinematicLauncherSelectionOptions {
  /** Presence of this object means an exact run identity exists, even if its mode is null. */
  runSnapshot: { launchModeAtRun?: LaunchModeRequest | null } | null;
  /** Used only for legacy/no-snapshot replay. */
  liveLaunchMode: LaunchModeSpec | null;
}

/**
 * Bind the visible launcher to the replay result, not to mutable wizard state.
 *
 * A run snapshot with a null launch mode deliberately resolves to no launcher;
 * falling back to the live draft in that case would display a platform that did
 * not participate in the replay. Only genuinely legacy runs lacking a snapshot
 * may use the live draft as a compatibility fallback.
 */
export function resolvePreviewCinematicLauncherSelection(
  options: ResolvePreviewCinematicLauncherSelectionOptions,
): PreviewCinematicLauncherSelection {
  const source =
    options.runSnapshot === null ? "live_draft_legacy" : "run_snapshot";
  const launchMode =
    options.runSnapshot === null
      ? options.liveLaunchMode
      : options.runSnapshot.launchModeAtRun;
  const rawArchetype = launchMode?.["launcher_type"];
  const archetype =
    typeof rawArchetype === "string" &&
    LAUNCHER_ARCHETYPES.includes(rawArchetype as LauncherArchetype)
      ? (rawArchetype as LauncherArchetype)
      : null;
  if (rawArchetype != null && archetype === null) {
    console.warn(
      `[PreviewCinematicVehicleScene] ignored unknown ${source} launcher_type:`,
      rawArchetype,
    );
  }
  const rawConfig = launchMode?.["launcher_config"];
  const explicitConfig =
    rawConfig !== null &&
    typeof rawConfig === "object" &&
    !Array.isArray(rawConfig)
      ? (rawConfig as Record<string, unknown>)
      : undefined;
  return { archetype, explicitConfig, source };
}

export interface BuiltPreviewCinematicVehicleScene {
  readonly built: BuiltRocket | null;
  readonly launcher: BuiltLauncher | null;
  dispose: () => void;
}

export interface PreviewCinematicRocketReferenceGeometry extends VehicleGroundContactEnvelope {
  /** Source-group +Y coordinate used as the exported model origin. */
  sourceReferenceYM: number;
  /** Which authored reference selected the exported origin. */
  referenceKind: "wet_cg" | "geometric_origin";
}

export interface PreviewCinematicControlSurfaceGeometry {
  /** Active hinge station relative to the exported telemetry/CG reference. */
  stationFromReferenceM: number;
  /** Fin-set envelope used to optically frame the inspection camera. */
  inspectionSpanM: number;
}

export interface PreviewCinematicStageModelVariant {
  /** Zero-based native configuration index represented by this GLB. */
  stageIndex: number;
  modelUrl: string;
  referenceGeometry: PreviewCinematicRocketReferenceGeometry;
  controlSurfaceGeometry: PreviewCinematicControlSurfaceGeometry | null;
  lengthM: number;
  diameterM: number;
}

export interface PreviewCinematicLauncherMountTransform {
  /** Launcher-local origin expressed in the rocket telemetry-reference frame. */
  positionFromRocketReferenceM: THREE.Vector3;
  /** Rotation from launcher-local axes into the rocket's authored body axes. */
  launcherToRocketQuaternion: THREE.Quaternion;
  /** Rocket telemetry/CG reference expressed in launcher-local coordinates. */
  rocketReferenceInLauncherM: THREE.Vector3;
}

const _cesiumGltfBasis = new THREE.Matrix4().makeBasis(
  new THREE.Vector3(0, -1, 0), // buildRocket +X (body down) -> glTF -Y
  new THREE.Vector3(0, 0, 1), // buildRocket +Y (nose)      -> glTF +Z
  new THREE.Vector3(-1, 0, 0), // buildRocket +Z (right)     -> glTF -X
);

/**
 * Map buildRocket's +Y nose axis into glTF's +Z forward convention.
 *
 * Cesium Model.fromGltfAsync defaults to upAxis=Y and forwardAxis=Z, then
 * applies its own Z-forward -> X-forward correction before the entity
 * orientation. Pre-rotating the rocket to +X therefore applies the conversion
 * twice and makes the body crosswise to its velocity/trail.
 */
export function orientPreviewRocketForCesiumGltf(
  exportRoot: THREE.Object3D,
): void {
  exportRoot.quaternion.setFromRotationMatrix(_cesiumGltfBasis);
}

interface MeasuredRocketGeometry {
  bounds: THREE.Box3;
  radialExtentM: number;
}

/** Measure authored vertices in the buildRocket group's own metre frame. */
function measureRocketGeometry(
  builtRocket: Pick<BuiltRocket, "group">,
): MeasuredRocketGeometry {
  const root = builtRocket.group;
  root.updateMatrixWorld(true);
  const rootInverse = new THREE.Matrix4().copy(root.matrixWorld).invert();
  const localFromMesh = new THREE.Matrix4();
  const vertex = new THREE.Vector3();
  const bounds = new THREE.Box3();
  bounds.makeEmpty();
  let radialExtentM = 0;
  let vertexCount = 0;

  root.traverse((object) => {
    const mesh = object as THREE.Mesh;
    if (!mesh.isMesh) return;
    const position = mesh.geometry?.getAttribute("position");
    if (!position) return;
    localFromMesh.multiplyMatrices(rootInverse, mesh.matrixWorld);
    for (let index = 0; index < position.count; index += 1) {
      vertex.fromBufferAttribute(position, index).applyMatrix4(localFromMesh);
      if (![vertex.x, vertex.y, vertex.z].every(Number.isFinite)) {
        throw new Error("Cinema rocket geometry has non-finite vertices");
      }
      bounds.expandByPoint(vertex);
      radialExtentM = Math.max(radialExtentM, Math.hypot(vertex.x, vertex.z));
      vertexCount += 1;
    }
  });

  const boundsSizeM = bounds.getSize(new THREE.Vector3()).toArray();
  const longestAxisM = Math.max(...boundsSizeM);
  if (
    vertexCount === 0 ||
    bounds.isEmpty() ||
    !Number.isFinite(radialExtentM) ||
    boundsSizeM.some((extentM) => !Number.isFinite(extentM)) ||
    longestAxisM < MIN_CINEMATIC_ROCKET_EXTENT_M
  ) {
    throw new Error(
      `Cinema rocket geometry is degenerate: bounds=[${boundsSizeM.join(", ")}] m`,
    );
  }
  return { bounds, radialExtentM };
}

/**
 * Resolve the exact authored finite-body envelope around the telemetry origin.
 * A supplied CG is measured from the actual nose-most vertex, matching the
 * vehicle schema's `cg_x_m from nose` convention. Missing CG keeps the builder's
 * documented geometric origin without inventing a mass property.
 */
export function measurePreviewCinematicRocketReferenceGeometry(
  builtRocket: Pick<BuiltRocket, "group">,
  cgFromNoseM?: number | null,
): PreviewCinematicRocketReferenceGeometry {
  const { bounds, radialExtentM } = measureRocketGeometry(builtRocket);
  const axialSpanM = bounds.max.y - bounds.min.y;
  let sourceReferenceYM = 0;
  let referenceKind: PreviewCinematicRocketReferenceGeometry["referenceKind"] =
    "geometric_origin";
  if (cgFromNoseM != null) {
    if (
      !Number.isFinite(cgFromNoseM) ||
      cgFromNoseM < 0 ||
      cgFromNoseM > axialSpanM
    ) {
      throw new RangeError(
        `Cinema rocket cg_x_m=${cgFromNoseM} is outside authored axial span ${axialSpanM} m`,
      );
    }
    sourceReferenceYM = bounds.max.y - cgFromNoseM;
    referenceKind = "wet_cg";
  }

  const forwardExtentM = bounds.max.y - sourceReferenceYM;
  const aftExtentM = sourceReferenceYM - bounds.min.y;
  if (forwardExtentM < 0 || aftExtentM < 0) {
    throw new RangeError(
      "Cinema rocket reference point lies outside authored geometry",
    );
  }
  return {
    forwardExtentM,
    aftExtentM,
    radialExtentM,
    sourceReferenceYM,
    referenceKind,
  };
}

/** Measure the active buildRocket hinge set in the authored vehicle frame. */
export function measurePreviewCinematicControlSurfaceGeometry(
  builtRocket: Pick<BuiltRocket, "group" | "controlSurfaces">,
  referenceGeometry: PreviewCinematicRocketReferenceGeometry,
): PreviewCinematicControlSurfaceGeometry | null {
  if (builtRocket.controlSurfaces.length === 0) return null;

  const root = builtRocket.group;
  root.updateMatrixWorld(true);
  const rootInverse = new THREE.Matrix4().copy(root.matrixWorld).invert();
  const localFromMesh = new THREE.Matrix4();
  const point = new THREE.Vector3();
  const bounds = new THREE.Box3().makeEmpty();
  let stationYM = 0;

  for (const surface of builtRocket.controlSurfaces) {
    surface.getWorldPosition(point).applyMatrix4(rootInverse);
    stationYM += point.y;
    surface.traverse((object) => {
      const mesh = object as THREE.Mesh;
      if (!mesh.isMesh) return;
      const position = mesh.geometry?.getAttribute("position");
      if (!position) return;
      localFromMesh.multiplyMatrices(rootInverse, mesh.matrixWorld);
      for (let index = 0; index < position.count; index += 1) {
        point.fromBufferAttribute(position, index).applyMatrix4(localFromMesh);
        if (![point.x, point.y, point.z].every(Number.isFinite)) return;
        bounds.expandByPoint(point);
      }
    });
  }

  const stationFromReferenceM =
    stationYM / builtRocket.controlSurfaces.length -
    referenceGeometry.sourceReferenceYM;
  const size = bounds.getSize(new THREE.Vector3());
  const inspectionSpanM = Math.max(size.x, size.y, size.z);
  if (
    bounds.isEmpty() ||
    !Number.isFinite(stationFromReferenceM) ||
    !Number.isFinite(inspectionSpanM) ||
    inspectionSpanM <= 0
  ) {
    return null;
  }
  return { stationFromReferenceM, inspectionSpanM };
}

/** Clone without mutating the Three.js effects body, re-origining at CG. */
export function clonePreviewCinematicRocketForCesiumGltf(
  builtRocket: Pick<BuiltRocket, "group">,
  referenceGeometry: PreviewCinematicRocketReferenceGeometry,
): THREE.Group {
  const body = builtRocket.group.clone(true);
  body.position.y -= referenceGeometry.sourceReferenceYM;
  const exportRoot = new THREE.Group();
  exportRoot.add(body);
  orientPreviewRocketForCesiumGltf(exportRoot);
  return exportRoot;
}

/**
 * Clone only the configuration that physically survives a serial separation.
 *
 * `buildRocket` authors a multi-stage body as direct children ordered along
 * local +Y (booster at the tail).  Runtime telemetry, however, advances
 * `current_stage` while the old Cinema kept replaying the one full-stack GLB.
 * This projection removes every direct child whose authored bounds end at or
 * below the active separation plane.  Shared physical fins remain because
 * their geometry lies on the surviving upper body; the spent booster motor,
 * nozzle, fins, cylinder, and lower interstage do not.
 *
 * No detached-body trajectory is invented here.  The backend currently emits
 * the surviving vehicle state only, so the truthful visual is the surviving
 * configuration at that state, not a fabricated ballistic booster path.
 */
export function clonePreviewCinematicActiveStageBody(
  builtRocket: Pick<BuiltRocket, "group" | "metadata">,
  stages: readonly StageGeometrySpec[],
  activeStageIndex: number,
): THREE.Group {
  if (
    !Number.isInteger(activeStageIndex) ||
    activeStageIndex <= 0 ||
    activeStageIndex >= stages.length
  ) {
    throw new RangeError(
      `Cinema active stage index ${activeStageIndex} is outside [1, ${Math.max(0, stages.length - 1)}]`,
    );
  }
  if (
    stages.length < 2 ||
    stages.some(
      (stage) => !Number.isFinite(stage.length_m) || stage.length_m <= 0,
    )
  ) {
    throw new RangeError("Cinema stage geometry requires 2+ positive lengths");
  }

  const authoredBodyLengthM = stages.reduce(
    (sum, stage) => sum + stage.length_m,
    0,
  );
  const bodyLengthToleranceM = Math.max(
    1e-6,
    builtRocket.metadata.body_length_m * 1e-6,
  );
  if (
    !Number.isFinite(builtRocket.metadata.total_length_m) ||
    !Number.isFinite(builtRocket.metadata.body_length_m) ||
    Math.abs(authoredBodyLengthM - builtRocket.metadata.body_length_m) >
      bodyLengthToleranceM
  ) {
    throw new RangeError(
      `Cinema stage geometry sum ${authoredBodyLengthM} m does not match built body ${builtRocket.metadata.body_length_m} m`,
    );
  }

  const tailYM = -builtRocket.metadata.total_length_m / 2;
  const separationPlaneYM =
    tailYM +
    stages
      .slice(0, activeStageIndex)
      .reduce((sum, stage) => sum + stage.length_m, 0);
  const separationEpsilonM = 1e-7;
  const survivingPhysicalFinSetIds = new Set(
    stages
      .slice(activeStageIndex)
      .map((stage) => stage.fin_set_id)
      .filter((id): id is string => typeof id === "string" && id.length > 0),
  );
  const body = builtRocket.group.clone(true);
  // Crop in the builder's authored local-metre frame even if a caller already
  // moved the live effects anchor for a replay frame.
  body.position.set(0, 0, 0);
  body.quaternion.identity();
  body.scale.set(1, 1, 1);
  body.updateMatrixWorld(true);

  for (const child of [...body.children]) {
    const physicalFinSetId = child.userData.physicalFinSetId;
    if (
      typeof physicalFinSetId === "string" &&
      survivingPhysicalFinSetIds.has(physicalFinSetId)
    ) {
      continue;
    }
    const bounds = new THREE.Box3().setFromObject(child);
    const highestYM = bounds.isEmpty() ? child.position.y : bounds.max.y;
    const spentBoundaryAdapter =
      child.name.startsWith("interstage:") &&
      child.position.y <= separationPlaneYM + separationEpsilonM;
    if (
      spentBoundaryAdapter ||
      highestYM <= separationPlaneYM + separationEpsilonM
    ) {
      body.remove(child);
    }
  }
  body.updateMatrixWorld(true);
  return body;
}

/** Build and export one post-separation vehicle configuration for Cesium. */
export async function exportPreviewCinematicActiveStageGlbVariant(
  builtRocket: Pick<BuiltRocket, "group" | "metadata"> | null,
  stages: readonly StageGeometrySpec[],
  activeStageIndex: number,
  cgFromNoseM?: number | null,
): Promise<PreviewCinematicStageModelVariant | null> {
  if (!builtRocket || typeof URL.createObjectURL !== "function") return null;

  const body = clonePreviewCinematicActiveStageBody(
    builtRocket,
    stages,
    activeStageIndex,
  );
  const referenceGeometry = measurePreviewCinematicRocketReferenceGeometry(
    { group: body },
    cgFromNoseM,
  );
  const controlSurfaces: THREE.Object3D[] = [];
  body.traverse((object) => {
    if (Number.isInteger(object.userData.controlSurfaceIndex)) {
      controlSurfaces.push(object);
    }
  });
  const controlSurfaceGeometry = measurePreviewCinematicControlSurfaceGeometry(
    { group: body, controlSurfaces },
    referenceGeometry,
  );

  body.position.y -= referenceGeometry.sourceReferenceYM;
  const exportRoot = new THREE.Group();
  exportRoot.add(body);
  orientPreviewRocketForCesiumGltf(exportRoot);
  const modelUrl = await exportCinematicObjectGlbUrl(exportRoot, "rocket");
  return {
    stageIndex: activeStageIndex,
    modelUrl,
    referenceGeometry,
    controlSurfaceGeometry,
    lengthM: referenceGeometry.forwardExtentM + referenceGeometry.aftExtentM,
    diameterM: referenceGeometry.radialExtentM * 2,
  };
}

/**
 * Export every surviving serial-stage configuration from the exact replay
 * vehicle snapshot.  Keeping the VehicleDraft -> RocketSpec projection in this
 * shared host prevents Page44 from growing a second geometry interpretation.
 */
export async function exportPreviewCinematicStageGlbVariants(
  builtRocket: Pick<BuiltRocket, "group" | "metadata"> | null,
  vehicleDraft: VehicleDraft,
): Promise<readonly PreviewCinematicStageModelVariant[]> {
  if (!builtRocket) return [];
  const spec = vehicleDraftToSpec(vehicleDraft);
  const stages = spec?.stage_geometries;
  if (!stages || stages.length < 2) return [];

  const variants: PreviewCinematicStageModelVariant[] = [];
  for (
    let activeStageIndex = 1;
    activeStageIndex < stages.length;
    activeStageIndex += 1
  ) {
    const wetCgFromNoseM =
      vehicleDraft.stages[activeStageIndex]?.massProperties?.wet.cg_x_m ?? null;
    const variant = await exportPreviewCinematicActiveStageGlbVariant(
      builtRocket,
      stages,
      activeStageIndex,
      wetCgFromNoseM,
    );
    if (variant) variants.push(variant);
  }
  return variants;
}

/**
 * Resolve the same launcher↔rocket attachment contract used by
 * LauncherComposer, but invert it because Cinema owns the moving rocket and
 * needs the launcher expressed relative to the run's telemetry/CG reference.
 */
export function measurePreviewCinematicLauncherMountTransform(
  builtLauncher: Pick<BuiltLauncher, "metadata">,
  rocketLengthM: number,
  referenceGeometry: PreviewCinematicRocketReferenceGeometry,
): PreviewCinematicLauncherMountTransform {
  if (!Number.isFinite(rocketLengthM) || rocketLengthM <= 0) {
    throw new RangeError(
      `Cinema launcher rocket length must be finite and positive; got ${rocketLengthM}`,
    );
  }
  const axis = builtLauncher.metadata.rocket_axis.clone();
  const axisLengthSq = axis.lengthSq();
  const attachment = builtLauncher.metadata.rocket_attachment_point;
  if (
    !Number.isFinite(axisLengthSq) ||
    axisLengthSq <= 1e-12 ||
    !attachment.toArray().every(Number.isFinite)
  ) {
    throw new RangeError("Cinema launcher attachment metadata is non-finite");
  }
  axis.normalize();
  let centerFromAttachmentM = 0;
  switch (builtLauncher.metadata.rocket_anchor) {
    case "tail":
      centerFromAttachmentM = rocketLengthM / 2;
      break;
    case "nose":
      centerFromAttachmentM = -rocketLengthM / 2;
      break;
    case "center":
      break;
  }
  const rocketReferenceInLauncherM = attachment
    .clone()
    .addScaledVector(
      axis,
      centerFromAttachmentM + referenceGeometry.sourceReferenceYM,
    );
  const launcherToRocketQuaternion = new THREE.Quaternion()
    .setFromUnitVectors(new THREE.Vector3(0, 1, 0), axis)
    .invert();
  const positionFromRocketReferenceM = rocketReferenceInLauncherM
    .clone()
    .multiplyScalar(-1)
    .applyQuaternion(launcherToRocketQuaternion);
  return {
    positionFromRocketReferenceM,
    launcherToRocketQuaternion,
    rocketReferenceInLauncherM,
  };
}

/** Place a fixed launcher from its rocket-relative mount into a world pose. */
export function applyPreviewCinematicLauncherMountToRocketPose(
  launcherGroup: THREE.Object3D,
  mount: PreviewCinematicLauncherMountTransform,
  rocketAtLaunch: THREE.Object3D,
): void {
  launcherGroup.scale.copy(rocketAtLaunch.scale);
  launcherGroup.quaternion
    .copy(rocketAtLaunch.quaternion)
    .multiply(mount.launcherToRocketQuaternion);
  launcherGroup.position
    .copy(mount.positionFromRocketReferenceM)
    .multiply(rocketAtLaunch.scale)
    .applyQuaternion(rocketAtLaunch.quaternion)
    .add(rocketAtLaunch.position);
}

/** Clone and align the launcher to the exact rocket telemetry/CG reference. */
export function clonePreviewCinematicLauncherForCesiumGltf(
  builtLauncher: Pick<BuiltLauncher, "group" | "metadata">,
  rocketLengthM: number,
  referenceGeometry: PreviewCinematicRocketReferenceGeometry,
): THREE.Group {
  const mount = measurePreviewCinematicLauncherMountTransform(
    builtLauncher,
    rocketLengthM,
    referenceGeometry,
  );
  const launcher = builtLauncher.group.clone(true);
  const rocketReferenceFrame = new THREE.Group();
  rocketReferenceFrame.position.copy(mount.positionFromRocketReferenceM);
  rocketReferenceFrame.quaternion.copy(mount.launcherToRocketQuaternion);
  rocketReferenceFrame.add(launcher);

  // Use the identical rocket-local → glTF basis as the vehicle export. Cesium
  // can then give both fixed launcher and t=0 vehicle the same entity pose and
  // their attachment points coincide exactly.
  const exportRoot = new THREE.Group();
  exportRoot.add(rocketReferenceFrame);
  orientPreviewRocketForCesiumGltf(exportRoot);
  return exportRoot;
}

function prepareCinematicGltfExport(exportRoot: THREE.Object3D): void {
  // Some authored PBR materials carry procedural CanvasTextures whose image
  // source is ImageData. GLTFExporter routes those through drawImage(), which
  // rejects ImageData. Preserve the exact geometry/part hierarchy and material
  // colours, but strip texture slots from export-only material clones.
  exportRoot.traverse((object) => {
    const mesh = object as THREE.Mesh;
    if (!mesh.isMesh) return;
    const sourceMaterials = Array.isArray(mesh.material)
      ? mesh.material
      : [mesh.material];
    const exportMaterials = sourceMaterials.map((sourceMaterial) => {
      const material = sourceMaterial.clone();
      for (const [key, value] of Object.entries(material)) {
        if (value instanceof THREE.Texture) {
          (material as unknown as Record<string, unknown>)[key] = null;
        }
      }
      material.needsUpdate = true;
      return material;
    });
    mesh.material = Array.isArray(mesh.material)
      ? exportMaterials
      : exportMaterials[0];
  });
  exportRoot.updateMatrixWorld(true);
}

async function exportCinematicObjectGlbUrl(
  exportRoot: THREE.Object3D,
  objectLabel: "rocket" | "launcher",
): Promise<string> {
  prepareCinematicGltfExport(exportRoot);
  const bounds = new THREE.Box3().setFromObject(exportRoot);
  const boundsM = bounds.getSize(new THREE.Vector3()).toArray();
  const longestAxisM = Math.max(...boundsM);
  if (boundsM.some((extentM) => !Number.isFinite(extentM))) {
    throw new Error(
      `Cinema ${objectLabel} geometry has non-finite bounds: [${boundsM.join(", ")}] m`,
    );
  }
  if (bounds.isEmpty() || longestAxisM < MIN_CINEMATIC_ROCKET_EXTENT_M) {
    throw new Error(
      `Cinema ${objectLabel} geometry is degenerate: bounds=[${boundsM.join(", ")}] m`,
    );
  }

  const payload = await new GLTFExporter().parseAsync(exportRoot, {
    binary: true,
    onlyVisible: false,
  });
  if (!(payload instanceof ArrayBuffer)) {
    throw new Error(
      `Cinema ${objectLabel} GLB export returned non-binary data`,
    );
  }
  return URL.createObjectURL(
    new Blob([payload], { type: "model/gltf-binary" }),
  );
}

/** Export the exact buildRocket(spec) body for Cesium's shared depth buffer. */
export async function exportPreviewCinematicRocketGlbUrl(
  builtRocket: Pick<BuiltRocket, "group"> | null,
  referenceGeometry?: PreviewCinematicRocketReferenceGeometry | null,
): Promise<string | null> {
  if (!builtRocket || typeof URL.createObjectURL !== "function") return null;

  // Re-origin + rotate an export clone only, preserving the Three effects body.
  // Cesium performs the final glTF +Z-forward -> entity +X-forward mapping.
  const resolvedReference =
    referenceGeometry ??
    measurePreviewCinematicRocketReferenceGeometry(builtRocket);
  const exportRoot = clonePreviewCinematicRocketForCesiumGltf(
    builtRocket,
    resolvedReference,
  );
  return exportCinematicObjectGlbUrl(exportRoot, "rocket");
}

/**
 * Export the same physical launcher group used by the legacy Three.js Cinema
 * so Cesium can render it at the georeferenced launch site in its own depth
 * buffer. `null` is the honest free-body/no-launcher representation.
 */
export async function exportPreviewCinematicLauncherGlbUrl(
  builtLauncher: Pick<BuiltLauncher, "group" | "metadata"> | null,
  rocketLengthM: number | null,
  referenceGeometry: PreviewCinematicRocketReferenceGeometry | null,
): Promise<string | null> {
  if (!builtLauncher || typeof URL.createObjectURL !== "function") return null;
  if (rocketLengthM === null || referenceGeometry === null) {
    throw new Error(
      "Cinema launcher export requires rocket length and telemetry-reference geometry",
    );
  }
  return exportCinematicObjectGlbUrl(
    clonePreviewCinematicLauncherForCesiumGltf(
      builtLauncher,
      rocketLengthM,
      referenceGeometry,
    ),
    "launcher",
  );
}

/**
 * Select which renderer owns the visible vehicle body.
 *
 * The Cesium Cinema previously composited the Three.js rocket over the globe.
 * Two independent WebGL canvases cannot share a depth buffer, so terrain could
 * never occlude that rocket at impact.  Keeping the authored Three.js group in
 * the scene is still useful for attitude/effect anchors, but exactly one world
 * renderer may make the body visible at a time.
 */
export function setPreviewCinematicVehicleLayerVisible(
  host: Pick<BuiltPreviewCinematicVehicleScene, "built" | "launcher"> | null,
  visible: boolean,
): void {
  if (host?.built) host.built.group.visible = visible;
  if (host?.launcher) host.launcher.group.visible = visible;
}

export function shouldBuildCinematicLauncher(
  archetype: LauncherArchetype | null,
): archetype is VisibleCinematicLauncherArchetype {
  return archetype !== null && archetype !== "free_body";
}

function setRocketShadow(group: THREE.Group): void {
  group.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (mesh.isMesh) mesh.castShadow = true;
  });
}

function setLauncherShadow(group: THREE.Group): void {
  group.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (!mesh.isMesh) return;
    mesh.castShadow = true;
    mesh.receiveShadow = true;
  });
}

export async function buildPreviewCinematicVehicleScene(
  options: BuildPreviewCinematicVehicleSceneOptions,
): Promise<BuiltPreviewCinematicVehicleScene | null> {
  const { scene, signal, vehicleDraft, launcherSelection } = options;

  let spec = vehicleDraftToSpec(vehicleDraft);
  if (!spec && options.allowDefaultRocketFallback !== false) {
    try {
      await options.ensureRocketStoreLoaded();
      if (signal.aborted) return null;
      const defaultRocketId = options.getDefaultRocketId();
      if (defaultRocketId) {
        spec = await fetchRocketSpec(
          defaultRocketId,
          options.getDefaultRocketName() ?? undefined,
          signal,
        );
      }
    } catch {
      // Keep spec null. This includes AbortError while the scene unmounts.
    }
  }

  if (signal.aborted) return null;

  let built: BuiltRocket | null = null;
  let launcher: BuiltLauncher | null = null;
  let disposed = false;

  if (spec) {
    const rocketMats = defaultRocketMaterials();
    built = buildRocket(spec, rocketMats);
    setRocketShadow(built.group);
    scene.add(built.group);

    void enhanceRocketWithParts(
      built.group,
      partMaterialMap(rocketMats),
      signal,
    ).then((result) => {
      if (signal.aborted || disposed || built === null) return;
      if (result.enhanced > 0) setRocketShadow(built.group);
    });

    const archetype = launcherSelection.archetype;
    if (shouldBuildCinematicLauncher(archetype)) {
      try {
        const launcherConfig = deriveLauncherConfigForRocket(
          archetype,
          spec,
          launcherSelection.explicitConfig,
        );
        launcher = buildLauncher(archetype, launcherConfig);
        launcher.group.position.set(0, 0, 0);
        setLauncherShadow(launcher.group);
        scene.add(launcher.group);

        // J-LPL Phase 7 — reach: mirror the rocket parts-enhancement so
        // Stage-4 cinema upgrades the launcher to Level-2 GLBs the moment
        // they ship, with NO further consumer change (Rule #16 + #23).
        // Until any launcher GLB ships, `enhanceLauncherWithParts` resolves
        // `enhanced: 0` and the procedural silhouette is byte-identical
        // (Rule #20 load-or-fallback). Never throws.
        const launcherGroup = launcher.group;
        void enhanceLauncherWithParts(
          launcherGroup,
          launcherPartMaterialMap(archetype),
          signal,
        ).then((result) => {
          if (signal.aborted || disposed || launcher === null) return;
          if (result.enhanced > 0) setLauncherShadow(launcherGroup);
        });
      } catch (error) {
        // A bad launcher config must never brick the replay.
        console.warn(
          `[PreviewCinematicVehicleScene] launcher ${archetype} build failed:`,
          error,
        );
        launcher = null;
      }
    }
  }

  function dispose(): void {
    if (disposed) return;
    disposed = true;

    if (built) {
      scene.remove(built.group);
      disposeRocket(built.group);
      built = null;
    }

    if (launcher) {
      scene.remove(launcher.group);
      disposeLauncher(launcher.group);
      launcher = null;
    }
  }

  return {
    get built() {
      return built;
    },
    get launcher() {
      return launcher;
    },
    dispose,
  };
}
