// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5F -- source-level contract for the cinematic vehicle host.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import * as THREE from "three";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  applyPreviewCinematicLauncherMountToRocketPose,
  clonePreviewCinematicActiveStageBody,
  clonePreviewCinematicLauncherForCesiumGltf,
  clonePreviewCinematicRocketForCesiumGltf,
  exportPreviewCinematicLauncherGlbUrl,
  exportPreviewCinematicRocketGlbUrl,
  measurePreviewCinematicLauncherMountTransform,
  measurePreviewCinematicRocketReferenceGeometry,
  orientPreviewRocketForCesiumGltf,
  resolvePreviewCinematicLauncherSelection,
  setPreviewCinematicVehicleLayerVisible,
  shouldBuildCinematicLauncher,
} from "@/components/preview/usePreviewCinematicVehicleScene";
import type { BuiltPreviewCinematicVehicleScene } from "@/components/preview/usePreviewCinematicVehicleScene";
import {
  buildRocket,
  disposeRocket,
  type BuiltRocket,
} from "@/composers/buildRocket";
import { buildLauncher, disposeLauncher } from "@/composers/buildLauncher";
import type { FinSet, RocketSpec } from "@/types/rocket";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/usePreviewCinematicVehicleScene.ts"),
  "utf-8",
);

afterEach(() => {
  vi.restoreAllMocks();
});

describe("usePreviewCinematicVehicleScene", () => {
  it("resolves the rocket spec from the draft, with an abortable fleet-default fallback", () => {
    expect(SRC).toMatch(/let spec = vehicleDraftToSpec\(vehicleDraft\)/);
    expect(SRC).toMatch(/await options\.ensureRocketStoreLoaded\(\)/);
    expect(SRC).toMatch(/if \(signal\.aborted\) return null/);
    expect(SRC).toMatch(
      /const defaultRocketId = options\.getDefaultRocketId\(\)/,
    );
    expect(SRC).toMatch(
      /fetchRocketSpec\(\s*\n\s*defaultRocketId,\s*\n\s*options\.getDefaultRocketName\(\)[\s\S]*?signal,/,
    );
  });

  it("builds the procedural rocket path and progressively enhances parts", () => {
    expect(SRC).toMatch(/const rocketMats = defaultRocketMaterials\(\)/);
    expect(SRC).toMatch(/built = buildRocket\(spec, rocketMats\)/);
    expect(SRC).toMatch(/setRocketShadow\(built\.group\)/);
    expect(SRC).toMatch(/scene\.add\(built\.group\)/);
    expect(SRC).toMatch(
      /enhanceRocketWithParts\(\s*built\.group,\s*partMaterialMap\(rocketMats\),\s*signal,?\s*\)/,
    );
    expect(SRC).toMatch(/result\.enhanced > 0/);
  });

  it("builds only physical launcher archetypes at the launch origin without bricking replay on bad config", () => {
    expect(SRC).toMatch(/const archetype = launcherSelection\.archetype/);
    expect(SRC).toMatch(/shouldBuildCinematicLauncher\(archetype\)/);
    expect(SRC).toMatch(
      /deriveLauncherConfigForRocket\(\s*\n\s*archetype,\s*\n\s*spec,/,
    );
    expect(SRC).toMatch(
      /launcher = buildLauncher\(archetype, launcherConfig\)/,
    );
    expect(SRC).toMatch(/launcherPartMaterialMap\(archetype\)/);
    expect(SRC).toMatch(/launcher\.group\.position\.set\(0, 0, 0\)/);
    expect(SRC).toMatch(/setLauncherShadow\(launcher\.group\)/);
    expect(SRC).toMatch(/scene\.add\(launcher\.group\)/);
    expect(SRC).toMatch(
      /catch \(error\) \{\s*\n\s*\/\/ A bad launcher config must never brick the replay\.[\s\S]*?launcher = null/,
    );
  });

  it("binds the launcher to the exact run snapshot instead of mutable wizard state", () => {
    const selection = resolvePreviewCinematicLauncherSelection({
      runSnapshot: {
        launchModeAtRun: {
          mode: "ground",
          launcher_type: "tube",
          launcher_config: { tube_length_m: 8.25 },
        },
      },
      liveLaunchMode: {
        mode: "ground",
        launcher_type: "free_body",
      } as never,
    });

    expect(selection).toEqual({
      archetype: "tube",
      explicitConfig: { tube_length_m: 8.25 },
      source: "run_snapshot",
    });
  });

  it("does not invent a live-draft launcher for a snapshot that explicitly had none", () => {
    const selection = resolvePreviewCinematicLauncherSelection({
      runSnapshot: { launchModeAtRun: null },
      liveLaunchMode: {
        mode: "ground",
        launcher_type: "rail",
      } as never,
    });

    expect(selection).toEqual({
      archetype: null,
      explicitConfig: undefined,
      source: "run_snapshot",
    });
  });

  it("uses the live mission launcher only for legacy runs with no snapshot", () => {
    const selection = resolvePreviewCinematicLauncherSelection({
      runSnapshot: null,
      liveLaunchMode: {
        mode: "ground",
        launcher_type: "rail",
      } as never,
    });

    expect(selection).toEqual({
      archetype: "rail",
      explicitConfig: undefined,
      source: "live_draft_legacy",
    });
  });

  it("does not render a free_body launcher glyph in Cinema", () => {
    expect(shouldBuildCinematicLauncher(null)).toBe(false);
    expect(shouldBuildCinematicLauncher("free_body")).toBe(false);
    expect(shouldBuildCinematicLauncher("rail")).toBe(true);
    expect(shouldBuildCinematicLauncher("tube")).toBe(true);
  });

  it("clones the physical launcher for Cesium without mutating the Three.js host", () => {
    const launcher = buildLauncher("rail");
    try {
      launcher.group.position.set(3, 4, 5);
      const referenceGeometry = {
        forwardExtentM: 1,
        aftExtentM: 1,
        radialExtentM: 0.1,
        sourceReferenceYM: 0,
        referenceKind: "wet_cg" as const,
      };
      const clone = clonePreviewCinematicLauncherForCesiumGltf(
        launcher,
        2,
        referenceGeometry,
      );

      expect(clone).not.toBe(launcher.group);
      expect(clone.children).toHaveLength(1);

      clone.position.set(0, 0, 0);
      expect(launcher.group.position.toArray()).toEqual([3, 4, 5]);
    } finally {
      disposeLauncher(launcher.group);
    }
  });

  it("maps launcher attachment metadata onto the rocket telemetry reference and nose axis", () => {
    const launcher = buildLauncher("rail", { rail_elevation_deg: 20 });
    try {
      const referenceGeometry = {
        forwardExtentM: 1.2,
        aftExtentM: 0.8,
        radialExtentM: 0.1,
        sourceReferenceYM: 0.2,
        referenceKind: "wet_cg" as const,
      };
      const mount = measurePreviewCinematicLauncherMountTransform(
        launcher,
        2,
        referenceGeometry,
      );
      const mappedReference = mount.rocketReferenceInLauncherM
        .clone()
        .applyQuaternion(mount.launcherToRocketQuaternion)
        .add(mount.positionFromRocketReferenceM);
      const mappedAxis = launcher.metadata.rocket_axis
        .clone()
        .normalize()
        .applyQuaternion(mount.launcherToRocketQuaternion);

      expect(mappedReference.length()).toBeLessThan(1e-9);
      expect(mappedAxis.distanceTo(new THREE.Vector3(0, 1, 0))).toBeLessThan(
        1e-9,
      );
    } finally {
      disposeLauncher(launcher.group);
    }
  });

  it("places the legacy Three.js launcher at the fixed t=0 rocket reference pose", () => {
    const launcher = buildLauncher("tube");
    try {
      const referenceGeometry = {
        forwardExtentM: 1.2,
        aftExtentM: 0.8,
        radialExtentM: 0.1,
        sourceReferenceYM: 0.2,
        referenceKind: "wet_cg" as const,
      };
      const mount = measurePreviewCinematicLauncherMountTransform(
        launcher,
        2,
        referenceGeometry,
      );
      const rocketAtLaunch = new THREE.Object3D();
      rocketAtLaunch.position.set(10, 20, 30);
      rocketAtLaunch.scale.setScalar(0.5);
      rocketAtLaunch.quaternion.setFromAxisAngle(
        new THREE.Vector3(0, 0, 1),
        Math.PI / 3,
      );

      applyPreviewCinematicLauncherMountToRocketPose(
        launcher.group,
        mount,
        rocketAtLaunch,
      );
      launcher.group.updateMatrixWorld(true);
      const mappedReference = mount.rocketReferenceInLauncherM
        .clone()
        .applyMatrix4(launcher.group.matrixWorld);

      expect(mappedReference.distanceTo(rocketAtLaunch.position)).toBeLessThan(
        1e-9,
      );
    } finally {
      disposeLauncher(launcher.group);
    }
  });

  it("keeps free-body honest while exposing a dedicated launcher GLB path", async () => {
    await expect(
      exportPreviewCinematicLauncherGlbUrl(null, null, null),
    ).resolves.toBeNull();
    expect(SRC).toContain("exportPreviewCinematicLauncherGlbUrl");
    expect(SRC).toContain("clonePreviewCinematicLauncherForCesiumGltf(");
    expect(SRC).toContain("exportCinematicObjectGlbUrl(");
    expect(SRC).toContain('"launcher"');
  });

  it("lets Cesium own the only visible body while retaining hidden Three.js effect anchors", () => {
    const rocketGroup = { visible: true };
    const launcherGroup = { visible: true };
    const host = {
      built: { group: rocketGroup },
      launcher: { group: launcherGroup },
    } as unknown as Pick<
      BuiltPreviewCinematicVehicleScene,
      "built" | "launcher"
    >;

    setPreviewCinematicVehicleLayerVisible(host, false);
    expect(rocketGroup.visible).toBe(false);
    expect(launcherGroup.visible).toBe(false);

    setPreviewCinematicVehicleLayerVisible(host, true);
    expect(rocketGroup.visible).toBe(true);
    expect(launcherGroup.visible).toBe(true);
  });

  it("tolerates an absent vehicle host when the scene build was aborted", () => {
    expect(() =>
      setPreviewCinematicVehicleLayerVisible(null, false),
    ).not.toThrow();
  });

  it("exports the authored buildRocket body instead of substituting a cone", () => {
    expect(SRC).toMatch(/exportPreviewCinematicRocketGlbUrl/);
    expect(SRC).toMatch(/clonePreviewCinematicRocketForCesiumGltf/);
    expect(SRC).toMatch(/measurePreviewCinematicRocketReferenceGeometry/);
    expect(SRC).toMatch(/exportRoot\.traverse/);
    expect(SRC).toMatch(/value instanceof THREE\.Texture/);
    expect(SRC).toMatch(/\[key\] = null/);
    expect(SRC).toMatch(/new THREE\.Box3\(\)\.setFromObject\(exportRoot\)/);
    expect(SRC).toMatch(
      /boundsM\.some\(\(extentM\) => !Number\.isFinite\(extentM\)\)/,
    );
    expect(SRC).toMatch(/bounds\.isEmpty\(\)/);
    expect(SRC).toMatch(/longestAxisM < MIN_CINEMATIC_ROCKET_EXTENT_M/);
    expect(SRC).toContain(
      "Cinema ${objectLabel} geometry has non-finite bounds",
    );
    expect(SRC).toContain("Cinema ${objectLabel} geometry is degenerate");
    expect(SRC).toMatch(/new GLTFExporter\(\)\.parseAsync\(exportRoot/);
    expect(SRC).toMatch(/type: ["']model\/gltf-binary["']/);
  });

  it("maps all authored body axes into Cesium glTF convention without mirroring", () => {
    const exportRoot = new THREE.Group();
    orientPreviewRocketForCesiumGltf(exportRoot);

    const exportedDown = new THREE.Vector3(1, 0, 0).applyQuaternion(
      exportRoot.quaternion,
    );
    const exportedNose = new THREE.Vector3(0, 1, 0).applyQuaternion(
      exportRoot.quaternion,
    );
    const exportedRight = new THREE.Vector3(0, 0, 1).applyQuaternion(
      exportRoot.quaternion,
    );

    expect(exportedDown.toArray()).toEqual([0, -1, 0]);
    expect(exportedNose.toArray()).toEqual([0, 0, 1]);
    expect(exportedRight.toArray()).toEqual([-1, 0, 0]);
    expect(
      exportedDown.clone().cross(exportedNose).distanceTo(exportedRight),
    ).toBeCloseTo(0, 12);
    expect(SRC).toContain("forwardAxis=Z");
    expect(SRC).toContain("buildRocket +X (body down) -> glTF -Y");
    expect(SRC).toContain("buildRocket +Z (right)     -> glTF -X");
  });

  it("re-origins the exported body at an authored CG measured from the nose", () => {
    const source = new THREE.Group();
    source.add(
      new THREE.Mesh(
        new THREE.BoxGeometry(0.4, 2, 0.4),
        new THREE.MeshStandardMaterial(),
      ),
    );
    const originalPosition = source.position.clone();
    const reference = measurePreviewCinematicRocketReferenceGeometry(
      { group: source },
      0.75,
    );
    const exported = clonePreviewCinematicRocketForCesiumGltf(
      { group: source },
      reference,
    );
    exported.updateMatrixWorld(true);
    const bounds = new THREE.Box3().setFromObject(exported);

    expect(reference.referenceKind).toBe("wet_cg");
    expect(reference.forwardExtentM).toBeCloseTo(0.75, 12);
    expect(reference.aftExtentM).toBeCloseTo(1.25, 12);
    expect(bounds.min.z).toBeCloseTo(-1.25, 12);
    expect(bounds.max.z).toBeCloseTo(0.75, 12);
    expect(source.position.equals(originalPosition)).toBe(true);
  });

  it("fails loudly when an authored CG lies outside the visible body", () => {
    const group = new THREE.Group();
    group.add(
      new THREE.Mesh(
        new THREE.BoxGeometry(0.4, 2, 0.4),
        new THREE.MeshStandardMaterial(),
      ),
    );
    expect(() =>
      measurePreviewCinematicRocketReferenceGeometry({ group }, 2.1),
    ).toThrow(/outside authored axial span/);
  });

  it("removes the spent booster while retaining the surviving head and its shared fins", () => {
    const group = new THREE.Group();
    const addSegment = (name: string, centerY: number, lengthY: number) => {
      const mesh = new THREE.Mesh(
        new THREE.BoxGeometry(0.4, lengthY, 0.4),
        new THREE.MeshStandardMaterial(),
      );
      mesh.name = name;
      mesh.position.y = centerY;
      group.add(mesh);
    };
    addSegment("stage-body:booster", -1, 2);
    addSegment("stage-body:warhead", 1, 2);
    addSegment("booster-nozzle", -2.1, 0.2);
    addSegment("shared-canards", 1.25, 0.3);
    addSegment("interstage:0", 0, 0.2);

    const activeBody = clonePreviewCinematicActiveStageBody(
      {
        group,
        metadata: {
          total_length_m: 4,
          body_length_m: 4,
          nose_length_m: 0,
          radius_m: 0.2,
        },
      },
      [
        { name: "booster", length_m: 2, radius_m: 0.2 },
        { name: "warhead", length_m: 2, radius_m: 0.2 },
      ],
      1,
    );
    const names = activeBody.children.map((child) => child.name);

    expect(names).toContain("stage-body:warhead");
    expect(names).toContain("shared-canards");
    expect(names).not.toContain("stage-body:booster");
    expect(names).not.toContain("booster-nozzle");
    expect(names).not.toContain("interstage:0");
    expect(group.children).toHaveLength(5);
  });

  it("separates the real buildRocket multi-stage hierarchy at the authored boundary", () => {
    const fins: FinSet = {
      count: 4,
      root_chord_m: 0.28,
      tip_chord_m: 0.12,
      span_m: 0.2,
      sweep_deg: 22,
      thickness_m: 0.008,
      // Root station exactly on the separation plane. Geometry-only cropping
      // would discard it because the chord extends aft; fin_set_id continuity
      // must retain the physical hardware on the surviving warhead.
      position_from_tail_m: 2,
      roll_phase_rad: Math.PI / 4,
    };
    const spec: RocketSpec = {
      id: "cinema-two-stage",
      name: "cinema-two-stage",
      mass_dry_kg: 35,
      propellant_mass_kg: 12,
      cg_dry_body_m: [1.1, 0, 0],
      cg_propellant_body_m: [1.3, 0, 0],
      inertia_dry_kgm2: [1, 8, 8],
      inertia_full_kgm2: [1.2, 10, 10],
      ref_diameter_m: 0.4,
      ref_length_m: 4.4,
      ref_area_m2: Math.PI * 0.2 ** 2,
      nozzle_exit_area_m2: 0.003,
      wall_thickness_m: 0.002,
      config_type: "X",
      fin_location: "canard",
      num_stages: 2,
      nose: { type: "ogive", length_m: 0.4, base_radius_m: 0.2 },
      body: { length_m: 4, radius_m: 0.2 },
      tailFins: null,
      canardFins: fins,
      midBodyFins: null,
      motor: {
        case_length_m: 0.8,
        case_radius_m: 0.19,
        exit_radius_m: 0.1,
        throat_radius_m: 0.05,
        length_m: 0.15,
      },
      stage_geometries: [
        {
          name: "booster",
          length_m: 2,
          radius_m: 0.2,
          fin_set_id: "shared-control-fins",
          fin_location_kind: "canard",
        },
        {
          name: "warhead",
          length_m: 2,
          radius_m: 0.2,
          fin_set_id: "shared-control-fins",
          fin_location_kind: "tail",
        },
      ],
    };
    const built: BuiltRocket = buildRocket(spec);
    try {
      const activeBody = clonePreviewCinematicActiveStageBody(
        built,
        spec.stage_geometries!,
        1,
      );
      const names = activeBody.children.map((child) => child.name);
      const activeBounds = new THREE.Box3().setFromObject(activeBody);

      expect(names).toContain("stage:warhead");
      expect(names).toContain("stage-nose:warhead");
      expect(names).not.toContain("stage:booster");
      expect(names.some((name) => name.startsWith("interstage:"))).toBe(false);
      const survivingFinPivots = activeBody.children.filter(
        (child) => child.userData.physicalFinSetId === "shared-control-fins",
      );
      expect(survivingFinPivots).toHaveLength(4);
      expect(activeBounds.min.y).toBeLessThan(-0.2);
      expect(built.group.getObjectByName("stage:booster")).toBeTruthy();
    } finally {
      disposeRocket(built.group);
    }
  });

  it("fails loudly when Cinema stage geometry cannot represent the built body", () => {
    const group = new THREE.Group();
    group.add(new THREE.Mesh(new THREE.BoxGeometry(0.4, 4, 0.4)));
    expect(() =>
      clonePreviewCinematicActiveStageBody(
        {
          group,
          metadata: {
            total_length_m: 4,
            body_length_m: 4,
            nose_length_m: 0,
            radius_m: 0.2,
          },
        },
        [
          { name: "booster", length_m: 1, radius_m: 0.2 },
          { name: "warhead", length_m: 2, radius_m: 0.2 },
        ],
        1,
      ),
    ).toThrow(/does not match built body/);
  });

  it("rejects an empty authored group before creating a misleading GLB URL", async () => {
    const createObjectUrl = vi.spyOn(URL, "createObjectURL");
    await expect(
      exportPreviewCinematicRocketGlbUrl({ group: new THREE.Group() }),
    ).rejects.toThrow(/degenerate/i);
    expect(createObjectUrl).not.toHaveBeenCalled();
  });

  it("rejects non-finite authored geometry before creating a misleading GLB URL", async () => {
    const createObjectUrl = vi.spyOn(URL, "createObjectURL");
    const group = new THREE.Group();
    const mesh = new THREE.Mesh(
      new THREE.BoxGeometry(1, 0.1, 0.1),
      new THREE.MeshStandardMaterial(),
    );
    mesh.position.x = Number.NaN;
    group.add(mesh);

    await expect(exportPreviewCinematicRocketGlbUrl({ group })).rejects.toThrow(
      /non-finite/i,
    );
    expect(createObjectUrl).not.toHaveBeenCalled();
  });

  it("returns one idempotent dispose hook for rocket and launcher GPU resources", () => {
    expect(SRC).toMatch(/let disposed = false/);
    expect(SRC).toMatch(/if \(disposed\) return/);
    expect(SRC).toMatch(/scene\.remove\(built\.group\)/);
    expect(SRC).toMatch(/disposeRocket\(built\.group\)/);
    expect(SRC).toMatch(/scene\.remove\(launcher\.group\)/);
    expect(SRC).toMatch(/disposeLauncher\(launcher\.group\)/);
    expect(SRC).toMatch(/get built\(\)/);
    expect(SRC).toMatch(/get launcher\(\)/);
  });
});
