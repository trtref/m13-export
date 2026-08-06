// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
//
// J-CINEMA-CESIUM -- source-level contract for the real-world Cinema camera.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/composables/useGraphicsSettings", () => ({
  useGraphicsSettings: () => ({
    quality: { value: "medium" },
    features: { value: { maxDpr: 1 } },
  }),
}));

import {
  cameraTargetDirection,
  cameraTargetLockNeedsRefresh,
  CLOSE_CAMERA_OFF_AXIS_ANGLE_RAD,
  closeCameraCompositionM,
  PROJECTED_CAMERA_COMPOSITION,
  projectedVehicleAxisFillFraction,
  projectedVehicleFillFraction,
  projectedVehicleStandoffM,
} from "@/components/preview/cinematicCameraProjection";
import PreviewCinematicCesium from "@/components/preview/PreviewCinematicCesium.vue";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/PreviewCinematicCesium.vue"),
  "utf-8",
);

describe("PreviewCinematicCesium.vue", () => {
  it("uses the shared geodesic contract and presents run-bound target verdicts", () => {
    expect(SRC).toContain("sampleTargetRingDegrees(target.centre");
    expect(SRC).toContain("TARGET_ACCURACY_RING_STYLE.physical.entityName");
    expect(SRC).toContain("TARGET_ACCURACY_RING_STYLE.accuracy.entityName");
    expect(SRC).toContain('source: "run-snapshot"');
    expect(SRC).toContain('name: "Run snapshot target point"');
  });

  it("keeps physical-hit and required-accuracy verdicts separate in Cinema", () => {
    const wrapper = mount(PreviewCinematicCesium, {
      props: {
        samples: [],
        launchSite: { latDeg: 15.5, lonDeg: 44.2, altM: 2250 },
        currentTimeS: 0,
        targetAccuracy: {
          centre: {
            latDeg: 15.6,
            lonDeg: 44.3,
            altM: 2200,
            altitudeMode: "absolute",
          },
          physicalRadiusM: 80,
          requiredAccuracyRadiusM: 25,
          physicalHit: true,
          accuracyGatePassed: false,
          source: "run-snapshot",
        },
      },
      global: {
        stubs: {
          CesiumViewer: {
            template: '<div data-testid="cesium-viewer-stub" />',
          },
        },
      },
    });

    expect(
      wrapper.get('[data-testid="simulation-target-radius-value"]').text(),
    ).toBe("80 m");
    expect(
      wrapper.get('[data-testid="simulation-target-accuracy-value"]').text(),
    ).toBe("25 m");
    expect(
      wrapper.get('[data-testid="simulation-target-physical-verdict"]').text(),
    ).toContain("Physical hit");
    expect(
      wrapper.get('[data-testid="simulation-target-accuracy-verdict"]').text(),
    ).toContain("Accuracy fail");
    const readout = wrapper.get(
      '[data-testid="simulation-target-rings-readout"]',
    );
    expect(readout.attributes("data-layout-contract")).toBe(
      "component-local-overlay",
    );
    expect(readout.classes()).toContain("top-16");
    expect(readout.classes()).toContain("end-3");
  });

  it("leaves basemap ownership to the shared CesiumViewer", () => {
    expect(SRC).not.toContain("addSanaaLocalImagery");
  });

  it("delegates terrain ownership to CesiumViewer and forwards its status", () => {
    expect(SRC).not.toContain("CesiumTerrainProvider");
    expect(SRC).not.toContain("LOCAL_TERRAIN_ROOT");
    expect(SRC).not.toContain("enableTerrain");
    expect(SRC).toContain("cesiumTerrainStatusLabel(status)");
    expect(SRC).toContain('@terrain-status="onTerrainStatus"');
    expect(SRC).toContain("depth-test-against-terrain");
  });

  it("uses a conservative one-world Cesium profile on medium and low GPUs", () => {
    expect(SRC).toContain("const cinemaMaximumScreenSpaceError = computed");
    expect(SRC).toContain("medium: 3");
    expect(SRC).toContain("low: 4");
    expect(SRC).toContain(
      ':maximum-screen-space-error="cinemaMaximumScreenSpaceError"',
    );
    expect(SRC).toContain(
      ':max-resolution-scale="graphicsSettings.features.value.maxDpr"',
    );
    expect(SRC).toContain("scene3-d-only");
    expect(SRC).toContain(':order-independent-translucency="false"');
    expect(SRC).toContain("request-render-mode");
  });

  it("keeps the Cesium canvas visible while local tiles settle", () => {
    expect(SRC).toContain("globe.tileLoadProgressEvent.addEventListener");
    expect(SRC).toContain("scene.postRender.addEventListener");
    expect(SRC).not.toContain("globe.tilesLoaded");
    expect(SRC).not.toContain("INITIAL_TILE_READY_TIMEOUT_MS");
    expect(SRC).toContain(
      'data-testid="preview-cinematic-cesium-initial-tiles"',
    );
    expect(SRC).toContain("Preparing local terrain and imagery");
    expect(SRC).not.toContain("absolute inset-0 z-20");
    expect(SRC).not.toContain("bg-[#05080b]");
    expect(SRC).toContain("bg-graphite/80");
  });

  it("consolidates technical notes behind one accessible disclosure", async () => {
    const wrapper = mount(PreviewCinematicCesium, {
      props: {
        samples: [],
        launchSite: { latDeg: 15.5, lonDeg: 44.2, altM: 2250 },
        currentTimeS: 0,
      },
      global: {
        stubs: {
          CesiumViewer: {
            template: '<div data-testid="cesium-viewer-stub" />',
          },
        },
      },
    });

    const toggle = wrapper.get(
      '[data-testid="preview-cinematic-cesium-scene-info-toggle"]',
    );
    expect(toggle.attributes("aria-expanded")).toBe("false");
    expect(toggle.attributes("aria-controls")).toBe(
      "preview-cinematic-cesium-scene-info",
    );
    expect(
      wrapper
        .find('[data-testid="preview-cinematic-cesium-scene-info"]')
        .exists(),
    ).toBe(false);
    await toggle.trigger("click");
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(
      wrapper
        .find('[data-testid="preview-cinematic-cesium-scene-info"]')
        .exists(),
    ).toBe(true);
  });

  it("resolves pad-relative telemetry into absolute world height", () => {
    expect(SRC).toContain("resolveTelemetryWorldAltitudeM(");
    expect(SRC).toContain("props.sampleAltitudeReference");
    expect(SRC).not.toContain("Math.max(0, o.alt ?? 0)");
  });

  it("mounts the fixed launcher at the vehicle t=0 reference while keeping the launch pin on the pad", () => {
    expect(SRC).toContain("vehiclePositions.getValue(");
    expect(SRC).toContain("vehicleOrientations.getValue(");
    expect(SRC).toMatch(
      /C\.Quaternion\.multiply\(\s*sourceBodyOrientation,\s*axisCorrection,[\s\S]*?vehicleOrientations\.addSample\(when, bodyOrientation\)[\s\S]*?vehicleOrientations\.getValue\(/u,
    );
    expect(SRC).toContain('name: "Launcher"');
    expect(SRC).toContain("position: launcherPosition");
    expect(SRC).toContain("orientation: launcherOrientation");
    expect(SRC).toMatch(
      /name: "Launch",[\s\S]*?position: C\.Cartesian3\.fromDegrees\([\s\S]*?renderedLaunchSurfaceAltitudeM,[\s\S]*?point:/u,
    );
  });

  it("keeps Cinema at deterministic local solar noon instead of wall-clock night", () => {
    expect(SRC).toContain("CINEMA_DAYLIGHT_EQUINOX_NOON_UTC_ISO");
    expect(SRC).toContain("cinemaLocalSolarNoonOffsetS(daylightLongitudeDeg)");
    expect(SRC).toContain("C.JulianDate.fromIso8601(");
    expect(SRC).not.toContain("C.JulianDate.now()");
  });

  it("renders Cesium's real sun disc with a visible restrained glow", () => {
    expect(SRC).toContain("if (!scene.sun) scene.sun = new C.Sun()");
    expect(SRC).toContain("scene.sun.show = true");
    expect(SRC).toContain("scene.sun.glowFactor = CINEMA_SUN_GLOW_FACTOR");
    expect(SRC).toContain("scene.sunBloom = true");
  });

  it("keeps Follow orbiting slowly around the vehicle", () => {
    const rateMatch = SRC.match(
      /const FOLLOW_ORBIT_RATE_RAD_PER_S = ([0-9.]+);/,
    );
    expect(rateMatch).not.toBeNull();

    const rate = Number(rateMatch?.[1]);
    expect(rate).toBeGreaterThan(0);
    expect(rate).toBeLessThanOrEqual(0.1);
    expect(SRC).toContain(
      "(Number.isFinite(rel) ? rel : 0) * FOLLOW_ORBIT_RATE_RAD_PER_S",
    );
    expect(SRC).not.toContain("* 0.35; // rad/s orbit");
  });

  it("supports professional cameras as named Cesium modes", () => {
    expect(SRC).toContain('| "close"');
    expect(SRC).toContain('| "fins"');
    expect(SRC).toContain('| "director"');
    expect(SRC).toContain('| "flyby"');
    expect(SRC).toContain('} else if (mode === "close") {');
    expect(SRC).toContain('} else if (mode === "fins") {');
    expect(SRC).toContain('} else if (mode === "director") {');
    expect(SRC).toContain('} else if (mode === "flyby") {');
    expect(SRC).toContain('"close"');
    expect(SRC).toContain("closeCameraCompositionM(");
    expect(SRC).toContain(
      "const closeForward = hasFinBodyFrame ? finBodyForward : heading",
    );
    expect(SRC).toContain(
      "const closeUp = hasFinBodyFrame ? finBodyUp : enuUp",
    );
    expect(SRC).toContain("props.contactEnvelope.forwardExtentM +");
    expect(SRC).toContain("const closeReferenceOffsetM =");
    expect(SRC).toContain("FINS_SIDE_RATIO");
    expect(SRC).toContain("DIRECTOR_SIDE_BASE_RATIO");
    expect(SRC).toContain("DIRECTOR_LOOK_AHEAD_RATIO");
    expect(SRC).toContain("FLYBY_SIDE_RATIO");
    expect(SRC).toContain("FLYBY_LOOK_AHEAD_RATIO");
    expect(SRC).toContain("projectedVehicleStandoffM(");
    expect(SRC).toContain("lookTarget");
  });

  it("supports Target as a run-snapshot Cesium camera mode", () => {
    expect(SRC).toContain('| "target"');
    expect(SRC).toContain('mode === "target"');
    expect(SRC).toContain("targetCameraPointFromRunSnapshot(camPos)");
    expect(SRC).toContain('target?.source !== "run-snapshot"');
    expect(SRC).toContain("props.targetAccuracy");
    expect(SRC).toContain('centre.altitudeMode === "ground"');
    expect(SRC).toContain("viewer?.scene.globe.getHeight(targetCartographic)");
    expect(SRC).toContain("TARGET_CAMERA_EYE_HEIGHT_M");
    expect(SRC).toContain("altitudeM + TARGET_CAMERA_EYE_HEIGHT_M");
    expect(SRC).toContain("targetCameraLaunchLookAt.v");
    expect(SRC).toContain("const hasTargetCameraPose =");
    expect(SRC).toContain(
      "Target camera unavailable: run-snapshot target or launch metadata missing; using Chase.",
    );
  });

  it("keeps Target camera fixed at the run target site and aimed at launch", () => {
    const targetBranch =
      SRC.match(
        /if \(\s*hasTargetCameraPose\s*\) \{([\s\S]*?)\} else if \(mode === "target"\)/,
      )?.[1] ?? "";
    expect(targetBranch).toContain(
      "camera is fixed at the immutable run-snapshot target site",
    );
    expect(targetBranch).toContain(
      "target-site observer looking back toward the launch site",
    );
    expect(targetBranch).toContain(
      "Cn.Cartesian3.clone(targetCameraLaunchPoint, lookTarget)",
    );
    expect(targetBranch).not.toContain("props.currentTimeS");
    expect(targetBranch).not.toContain("heading");
    expect(targetBranch).not.toContain("chaseStandoffM");
    expect(targetBranch).toContain("geodeticSurfaceNormal(camPos");
    expect(SRC).toContain(
      "Cn.Cartesian3.subtract(lookTarget, camPos, directionDelta)",
    );
    expect(SRC).toContain(
      "const activeCameraUpHint = hasTargetCameraPose ? cameraUpHint : enuUp",
    );
  });

  it("fails Target visibly and falls back to Chase when run target metadata is absent", () => {
    const fallbackBranch =
      SRC.match(
        /else if \(mode === "target"\) \{([\s\S]*?)\} else if \(mode === "ground"/,
      )?.[1] ?? "";
    expect(fallbackBranch).toContain("console.warn(");
    expect(fallbackBranch).toContain("using Chase");
    expect(SRC).toContain("!origin.value");
    expect(fallbackBranch).toContain(
      "Cn.Cartesian3.multiplyByScalar(heading, -chaseStandoffM, camPos)",
    );
    expect(fallbackBranch).not.toContain("mission.draft");
    expect(SRC).toContain(
      'data-testid="preview-cinematic-cesium-target-camera-unavailable"',
    );
  });

  it("shows the Target camera fallback status for non-run target data", () => {
    const wrapper = mount(PreviewCinematicCesium, {
      props: {
        samples: [],
        launchSite: { latDeg: 15.5, lonDeg: 44.2, altM: 2250 },
        currentTimeS: 0,
        cameraMode: "target",
        targetAccuracy: {
          centre: {
            latDeg: 15.6,
            lonDeg: 44.3,
            altM: 2200,
            altitudeMode: "absolute",
          },
          physicalRadiusM: 80,
          requiredAccuracyRadiusM: 25,
          physicalHit: null,
          accuracyGatePassed: null,
          source: "mission-draft",
        },
      },
      global: {
        stubs: {
          CesiumViewer: {
            template: '<div data-testid="cesium-viewer-stub" />',
          },
        },
      },
    });

    expect(
      wrapper
        .get(
          '[data-testid="preview-cinematic-cesium-target-camera-unavailable"]',
        )
        .text(),
    ).toContain("using Chase");
    wrapper.unmount();
  });

  it("targets the authored hinge station in Fins mode at true scale", () => {
    expect(SRC).toContain("finStationFromReferenceM?: number | null");
    expect(SRC).toContain("finInspectionSpanM?: number | null");
    expect(SRC).toContain("rocketEntity.orientation?.getValue(");
    expect(SRC).toContain(
      "projectedVehicleStandoffM(\n        inspectionSpanM",
    );
    expect(SRC).toContain('"fins"');
    expect(SRC).not.toContain("minimumPixelSize");
  });

  it("places Fins aft of the station and keeps the complete set in frame", () => {
    const back = Number(SRC.match(/const FINS_BACK_RATIO = ([0-9.]+);/)?.[1]);
    const side = Number(SRC.match(/const FINS_SIDE_RATIO = ([0-9.]+);/)?.[1]);
    expect(back).toBeGreaterThan(side);
    expect(PROJECTED_CAMERA_COMPOSITION.fins.targetFillFraction).toBeLessThan(
      PROJECTED_CAMERA_COMPOSITION.close.targetFillFraction,
    );
    expect(
      PROJECTED_CAMERA_COMPOSITION.fins.minimumStandoffM,
    ).toBeGreaterThanOrEqual(0.9);
  });

  it("gives Flyby a contextual stand-off independent of tight Chase", () => {
    const flybyBranch = SRC.match(
      /} else if \(mode === "flyby"\) \{([\s\S]*?)} else \{/,
    )?.[1];
    expect(flybyBranch).toContain('"flyby"');
    expect(flybyBranch).toContain("flybyStandoffM");
    expect(flybyBranch).not.toContain("chaseStandoffM");
    expect(flybyBranch).not.toContain("altitudeAboveLaunchM");
  });

  it("makes Flyby environmental while Close remains inspection framing", () => {
    const representativeLengthsM = [1.094, 1.856, 4, 12];
    const representativeFovsRad = [30, 45, 60].map(
      (degrees) => (degrees * Math.PI) / 180,
    );

    for (const lengthM of representativeLengthsM) {
      for (const fovYRad of representativeFovsRad) {
        const closeM = closeCameraCompositionM(lengthM, fovYRad).standoffM;
        const chaseM = projectedVehicleStandoffM(lengthM, fovYRad, "chase");
        const flybyM = projectedVehicleStandoffM(lengthM, fovYRad, "flyby");
        const closeFill = projectedVehicleAxisFillFraction(
          lengthM,
          closeM,
          fovYRad,
          CLOSE_CAMERA_OFF_AXIS_ANGLE_RAD,
        );
        const flybyFill = projectedVehicleFillFraction(
          lengthM,
          flybyM,
          fovYRad,
        );

        expect(flybyM).toBeGreaterThan(chaseM * 1.7);
        expect(flybyM).toBeGreaterThan(closeM * 3);
        expect(flybyFill).toBeLessThan(closeFill * 0.3);
        expect(flybyFill).toBeLessThanOrEqual(
          PROJECTED_CAMERA_COMPOSITION.flyby.targetFillFraction + 1e-12,
        );
      }
    }
  });

  it("projects Close nose/tail endpoints to 40–50% at a legible off-axis angle across attitudes", () => {
    type Vec3 = { x: number; y: number; z: number };
    const dot = (a: Vec3, b: Vec3) => a.x * b.x + a.y * b.y + a.z * b.z;
    const scale = (v: Vec3, s: number): Vec3 => ({
      x: v.x * s,
      y: v.y * s,
      z: v.z * s,
    });
    const add = (a: Vec3, b: Vec3): Vec3 => ({
      x: a.x + b.x,
      y: a.y + b.y,
      z: a.z + b.z,
    });
    const cross = (a: Vec3, b: Vec3): Vec3 => ({
      x: a.y * b.z - a.z * b.y,
      y: a.z * b.x - a.x * b.z,
      z: a.x * b.y - a.y * b.x,
    });
    const unit = (v: Vec3): Vec3 => {
      const magnitude = Math.hypot(v.x, v.y, v.z);
      return scale(v, 1 / magnitude);
    };
    const attitudes = [
      { pitchDeg: 0, yawDeg: 0 },
      { pitchDeg: 25, yawDeg: 70 },
      { pitchDeg: 65, yawDeg: -120 },
      { pitchDeg: 88, yawDeg: 150 },
    ];
    const lengthM = 4.219;
    const fovYRad = (45 * Math.PI) / 180;
    const frame = closeCameraCompositionM(lengthM, fovYRad);

    for (const { pitchDeg, yawDeg } of attitudes) {
      const pitch = (pitchDeg * Math.PI) / 180;
      const yaw = (yawDeg * Math.PI) / 180;
      const axis = unit({
        x: Math.cos(pitch) * Math.cos(yaw),
        y: Math.cos(pitch) * Math.sin(yaw),
        z: Math.sin(pitch),
      });
      const worldUp = { x: 0, y: 0, z: 1 };
      const sideSeed =
        Math.abs(dot(axis, worldUp)) > 0.98 ? { x: 0, y: 1, z: 0 } : worldUp;
      const side = unit(cross(sideSeed, axis));
      const up = unit(cross(axis, side));
      const camera = add(
        add(scale(axis, -frame.backM), scale(side, frame.sideM)),
        scale(up, frame.liftM),
      );
      const view = unit(scale(camera, -1));
      const axisDotView = dot(axis, view);
      const offAxisAngle = Math.acos(Math.min(1, Math.max(-1, axisDotView)));
      const screenAxis = unit(add(axis, scale(view, -axisDotView)));
      const tanHalfFov = Math.tan(fovYRad / 2);
      const endpointCoordinate = (sign: -1 | 1): number => {
        const endpoint = scale(axis, (sign * lengthM) / 2);
        const relative = add(endpoint, scale(camera, -1));
        const depth = dot(relative, view);
        return dot(relative, screenAxis) / (depth * tanHalfFov);
      };
      const viewportFill =
        Math.abs(endpointCoordinate(1) - endpointCoordinate(-1)) / 2;

      expect((offAxisAngle * 180) / Math.PI).toBeGreaterThanOrEqual(60);
      expect(viewportFill).toBeGreaterThanOrEqual(0.4);
      expect(viewportFill).toBeLessThanOrEqual(0.5);
      expect(viewportFill).toBeCloseTo(
        PROJECTED_CAMERA_COMPOSITION.close.targetFillFraction,
        10,
      );
    }
  });

  it("does not let absolute launch elevation inflate camera distance", () => {
    expect(SRC).toContain("carto.height - launchAltitudeM");
    expect(SRC).toContain("altitudeAboveLaunchM");
    expect(SRC).not.toContain("Math.max(0, carto.height)");
  });

  it("derives chase heading from simulation time rather than paused render frames", () => {
    expect(SRC).toContain(
      "new C.VelocityVectorProperty(trackPositions, false)",
    );
    expect(SRC).toContain("chaseVelocity?.getValue(t, heading)");
    expect(SRC).not.toContain("chasePrevPos");
  });

  it("does not reset an unchanged paused camera on every render frame", () => {
    expect(SRC).toContain("viewer.camera.cancelFlight()");
    expect(SRC).toContain("const desiredCameraPoseChanged =");
    expect(SRC).toContain("CAMERA_POSITION_STABILITY_EPSILON_M");
    expect(SRC).toContain("CAMERA_BASIS_STABILITY_EPSILON");
    expect(SRC).toMatch(
      /if \(desiredCameraPoseChanged\) \{[\s\S]*?viewer\.camera\.setView/,
    );
  });

  it("re-targets the vehicle after Cesium raises a paused camera above terrain", () => {
    const target = {
      x: 4_412_716.2868,
      y: 4_288_371.4646,
      z: 1_681_827.4179,
    };
    const desiredCamera = {
      x: 4_412_725.4764,
      y: 4_288_366.762,
      z: 1_681_825.9722,
    };
    const desiredDirection = cameraTargetDirection(desiredCamera, target);
    expect(
      cameraTargetLockNeedsRefresh(
        desiredCamera,
        desiredDirection,
        target,
        1e-10,
      ),
    ).toBe(false);

    // Live regression: Cesium's collision controller moved the camera
    // radially by ~29 m while retaining the pre-adjustment direction.
    const terrainSafeCamera = {
      x: 4_412_745.7011,
      y: 4_288_386.4166,
      z: 1_681_833.7324,
    };
    expect(
      cameraTargetLockNeedsRefresh(
        terrainSafeCamera,
        desiredDirection,
        target,
        1e-10,
      ),
    ).toBe(true);
    const refreshed = cameraTargetDirection(terrainSafeCamera, target);
    expect(
      cameraTargetLockNeedsRefresh(terrainSafeCamera, refreshed, target, 1e-10),
    ).toBe(false);
  });

  it("disables manual Cesium inputs as soon as an automatic camera is ready", () => {
    expect(SRC).toMatch(
      /async function onReady[\s\S]*?screenSpaceCameraController\.enableInputs\s*=\s*\n?\s*props\.cameraMode === "free" \|\| !props\.follow/,
    );
  });

  it("keeps the Cesium vehicle body true-size instead of screen-scaling it", () => {
    expect(SRC).toContain("scale: 1");
    expect(SRC).not.toContain("minimumPixelSize");
    expect(SRC).not.toContain("maximumScale");
    expect(SRC).not.toContain("topRadius: 0");
    expect(SRC).not.toMatch(/\bcylinder:/u);
  });

  it("keeps every visible vehicle cue in the terrain depth buffer", () => {
    expect(SRC).toContain("const VEHICLE_DEPTH_TEST_DISABLE_DISTANCE_M = 0");
    expect(SRC).toMatch(
      /point:\s*props\.worldOnly[\s\S]*?disableDepthTestDistance:\s*VEHICLE_DEPTH_TEST_DISABLE_DISTANCE_M/,
    );
    expect(SRC).toMatch(
      /label:\s*props\.worldOnly[\s\S]*?disableDepthTestDistance:\s*VEHICLE_DEPTH_TEST_DISABLE_DISTANCE_M/,
    );
  });

  it("renders the authored launcher as a fixed georeferenced Cesium model", () => {
    expect(SRC).toContain("launcherModelUrl?: string | null");
    expect(SRC).toContain("probeAssetExists(props.launcherModelUrl)");
    expect(SRC).toMatch(
      /launcherEntity = viewer\.entities\.add\(\{[\s\S]*?position: launcherPosition,[\s\S]*?orientation: launcherOrientation,[\s\S]*?uri: props\.launcherModelUrl as string[\s\S]*?scale: 1/,
    );
    expect(SRC).toContain("props.launcherModelUrl,");
    expect(SRC).toContain(
      ':data-launcher-representation="launcherRepresentation"',
    );
  });

  it("keeps the raw physics trail separate from the finite-body vehicle pose", () => {
    expect(SRC).toContain(
      "const trackPositions = new C.SampledPositionProperty()",
    );
    expect(SRC).toContain(
      "const vehiclePositions = new C.SampledPositionProperty()",
    );
    expect(SRC).not.toContain("new C.VelocityOrientationProperty(");
    expect(SRC).toContain("cesiumVehicleQuaternionFromLaunchNedAttitude(");
    expect(SRC).toContain("new C.SampledProperty(C.Quaternion)");
    expect(SRC).toMatch(
      /rocketEntity = viewer\.entities\.add\(\{[\s\S]*?position: vehiclePositions/,
    );
    expect(SRC).toMatch(
      /trailEntity = viewer\.entities\.add\(\{[\s\S]*?position: trackPositions/,
    );
    expect(SRC).toContain("wp.alt + visualOffsetM");
    expect(SRC).toContain("C.sampleTerrainMostDetailed(");
    expect(SRC).toContain("finiteBodyRenderedTerrainOffsetFromFootprintM(");
    expect(SRC).toContain("visualContactOffsets.value");
  });

  it("reconciles the finite body with refined rendered terrain without moving the raw track", () => {
    expect(SRC).toContain('latestTerrainStatus.value.state === "terrain3d"');
    expect(SRC).toContain("viewer.terrainProvider");
    expect(SRC).toContain("vehicleGroundEnvelopeSurfaceOffsetsM(");
    expect(SRC).toContain("footprintTerrain[queryIndex]?.height");
    expect(SRC).toContain("bodyAltitudeM: cartographic.height");
    expect(SRC).toContain("using backend ground clearance");
    expect(SRC).toMatch(
      /trackPositions\.addSample\(when, rawPosition\)[\s\S]*?vehiclePositions\.addSample\([\s\S]*?wp\.alt \+ visualOffsetM/,
    );
  });

  it("uses telemetry attitude for the rocket while velocity remains camera-only", () => {
    expect(SRC).toMatch(
      /const sourceBodyOrientation\s*=\s*cesiumVehicleQuaternionFromLaunchNedAttitude\([\s\S]*?const bodyOrientation = C\.Quaternion\.multiply\([\s\S]*?sourceBodyOrientation,[\s\S]*?axisCorrection,[\s\S]*?vehicleOrientations\.addSample\(when, bodyOrientation\)/,
    );
    expect(SRC).toMatch(
      /rocketEntity = viewer\.entities\.add\(\{[\s\S]*?orientation,/,
    );
    expect(SRC).toContain(
      "chaseVelocity = new C.VelocityVectorProperty(trackPositions, false)",
    );
  });

  it("drives authored glTF fin hinges from the current post-actuator log vector", () => {
    expect(SRC).toContain("finDeflections?: readonly number[]");
    expect(SRC).toContain("createCesiumFinNodeTransformations(");
    expect(SRC).toContain("() => props.finDeflections");
    expect(SRC).toMatch(
      /model\.nodeTransformations\s*=\s*createCesiumFinNodeTransformations/,
    );
    expect(SRC).toMatch(
      /watch\([\s\S]*?\(\) => props\.finDeflections[\s\S]*?requestRender/,
    );
  });

  it("samples terrain beneath the finite body rather than only beneath its CG", () => {
    expect(SRC).toContain("TERRAIN_CONTACT_RADIAL_SEGMENTS");
    expect(SRC).toContain("TERRAIN_CONTACT_AXIAL_SEGMENTS");
    expect(SRC).toContain("footprintByPoint");
    expect(SRC).toContain("sourceSupportM");
  });

  it("discloses a source-backed finite-body contact correction only near terrain", async () => {
    const commonProps = {
      launchSite: { latDeg: 15.5, lonDeg: 44.2, altM: 2250.3 },
      currentTimeS: 1,
      contactEnvelope: {
        forwardExtentM: 0.45,
        aftExtentM: 0.75,
        radialExtentM: 0.13,
      },
    };
    const terminal = {
      t: 1,
      alt: 0,
      alt_world_m: 2250.3,
      ground_clearance_m: 0,
      ground_surface_kind: "route_dem_wgs84_hae" as const,
      speed: 30,
      vz: -30,
      g: 1,
      q: 0,
      thrust: 0,
      pitch: -90,
      roll: 0,
      yaw: 0,
      vel_ned: [0, 0, 30] as [number, number, number],
      lat: 15.5,
      lon: 44.2,
      phase: "terminal" as const,
    };
    const wrapper = mount(PreviewCinematicCesium, {
      props: { ...commonProps, samples: [terminal] },
      global: {
        stubs: {
          CesiumViewer: {
            template: '<div data-testid="cesium-viewer-stub" />',
          },
        },
      },
    });
    await wrapper
      .get('[data-testid="preview-cinematic-cesium-scene-info-toggle"]')
      .trigger("click");

    const disclosure = wrapper.get(
      '[data-testid="preview-cinematic-cesium-ground-contact-reference"]',
    );
    expect(disclosure.text()).toContain("CG track");
    expect(disclosure.text()).toContain("+0.455 m");

    await wrapper.setProps({
      samples: [{ ...terminal, ground_clearance_m: 5 }],
    });
    expect(
      wrapper
        .find(
          '[data-testid="preview-cinematic-cesium-ground-contact-reference"]',
        )
        .exists(),
    ).toBe(false);
    wrapper.unmount();
  });

  it("renders no substitute body when the selected vehicle geometry is unavailable", async () => {
    const wrapper = mount(PreviewCinematicCesium, {
      props: {
        samples: [
          {
            t: 0,
            alt: 0,
            alt_world_m: 2250.3,
            alt_msl_m: 2255,
            speed: 0,
            vz: 0,
            g: 1,
            q: 0,
            thrust: 0,
            pitch: 0,
            roll: 0,
            yaw: 0,
            lat: 15.5,
            lon: 44.2,
            phase: "preflight",
          },
        ],
        launchSite: { latDeg: 15.5, lonDeg: 44.2, altM: 2250.3 },
        currentTimeS: 0,
        modelUrl: null,
      },
      global: {
        stubs: {
          CesiumViewer: {
            template: '<div data-testid="cesium-viewer-stub" />',
          },
        },
      },
    });
    await wrapper
      .get('[data-testid="preview-cinematic-cesium-scene-info-toggle"]')
      .trigger("click");

    const disclosure = wrapper.get(
      '[data-testid="preview-cinematic-cesium-vehicle-representation"]',
    );
    expect(disclosure.attributes("data-representation")).toBe(
      "geometry-unavailable",
    );
    expect(disclosure.text()).toContain("geometry unavailable");
    expect(disclosure.text()).toContain("no substitute rendered");
    expect(
      wrapper
        .get(
          '[data-testid="preview-cinematic-cesium-vehicle-geometry-unavailable"]',
        )
        .text(),
    ).toContain("no substitute rendered");
    expect(SRC).not.toContain("topRadius: 0");
    expect(SRC).not.toMatch(/\bcylinder:/u);
    wrapper.unmount();
  });

  it("distinguishes generated design geometry from the generic fallback without claiming an authored asset", () => {
    expect(SRC).toContain('| "generated-design-model"');
    expect(SRC).toMatch(
      /props\.modelUrl\?\.startsWith\("blob:"\)[\s\S]*?"generated-design-model"[\s\S]*?: "selected-model"/,
    );
    expect(SRC).toContain(
      'return "Vehicle · generated design geometry · true scale"',
    );
    expect(SRC).not.toContain("authored vehicle mesh");
  });

  it("keeps HUD ALT explicitly pad-relative beside source-backed HAE/MSL", async () => {
    const wrapper = mount(PreviewCinematicCesium, {
      props: {
        samples: [
          {
            t: 21.68,
            alt: 0,
            alt_world_m: 2250.3,
            alt_msl_m: 2255,
            speed: 151.5,
            vz: -40,
            g: 0.42,
            q: 10_900,
            thrust: 0,
            pitch: -23,
            roll: -1,
            yaw: 6,
            lat: 15.5,
            lon: 44.24,
            phase: "terminal",
          },
        ],
        launchSite: { latDeg: 15.5, lonDeg: 44.2, altM: 2250.3 },
        currentTimeS: 21.68,
      },
      global: {
        stubs: {
          CesiumViewer: {
            template: '<div data-testid="cesium-viewer-stub" />',
          },
        },
      },
    });
    await wrapper
      .get('[data-testid="preview-cinematic-cesium-scene-info-toggle"]')
      .trigger("click");

    const vertical = wrapper.get(
      '[data-testid="preview-cinematic-cesium-vertical-reference"]',
    );
    expect(vertical.text()).toContain("PAD REL 0.0 m");
    expect(vertical.text()).toContain("HAE 2250.3 m");
    expect(vertical.text()).toContain("MSL 2255.0 m");
    expect(vertical.attributes("title")).toContain("HUD ALT");
    wrapper.unmount();
  });
});
