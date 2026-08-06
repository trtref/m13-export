import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

import {
  decorateRocketMaterialSet,
  defaultRocketMaterialSet,
  javelinMaterialSet,
  tacticalODGreenMaterialSet,
  type RocketMaterialSet,
} from "@/lib/three/materials/rocketMaterials";
import type { FinSet, NoseSpec, RocketSpec } from "@/types/rocket";
import { probeAssetExists } from "@/lib/probeAsset";
import { tagOccludedByPartSlot, tagPartSlot } from "./applyParts";

/**
 * J-PARTS.S3 — nose `type` → parts-library id. Every mapped part's silhouette
 * is the same family the spec shaper draws, so a family-matched swap can't lie
 * about the Rule #85 visual-physics contract.
 */
export const NOSE_PART_BY_TYPE: Partial<Record<NoseSpec["type"], string>> = {
  ogive: "ogive",
  conical: "conical",
  parabolic: "parabolic",
  haack: "haack",
  hemispherical: "seeker_dome",
};

/**
 * Pure builder: takes a validated `RocketSpec` and returns a Three.js `Group`
 * positioned so that **the centre of the body sits at the origin** with the
 * nose pointing along **+Y** (matches RocketScene's existing camera framing).
 *
 * Scaling: 1 unit = 1 metre. Use the returned `metadata.total_length_m` to
 * compute appropriate camera distance per rocket.
 *
 * The returned group disposes its own geometries/materials when removed via
 * `disposeRocket(group)`.
 */
export interface BuiltRocket {
  group: THREE.Group;
  /**
   * Movable aerodynamic control surfaces in the exact telemetry channel order.
   * Each node is a hinge-local group whose +X axis is the physical radial/span
   * axis, so `rotation.x = fin_deflections[i]` applies the logged radians
   * without disturbing the station's authored roll placement.
   *
   * The names are deliberately stable and unique because GLTFExporter keeps
   * them; Cesium's `ModelGraphics.nodeTransformations` then drives the same
   * hinges as the visible geographic Cinema model.
   */
  controlSurfaces: readonly THREE.Object3D[];
  metadata: {
    total_length_m: number;
    body_length_m: number;
    nose_length_m: number;
    radius_m: number;
    /** Authored motor exit radius; drives true-scale Cinema exhaust effects. */
    nozzle_exit_radius_m?: number;
    /** Distance from the builder origin to the physical aft nozzle exit. */
    nozzle_exit_offset_from_center_m?: number;
  };
}

export const CONTROL_SURFACE_NODE_PREFIX = "control-surface-";

export function controlSurfaceNodeName(index: number): string {
  return `${CONTROL_SURFACE_NODE_PREFIX}${index}`;
}

export interface RocketMaterials {
  body: THREE.Material;
  accent: THREE.Material;
  dark: THREE.Material;
  noseTip: THREE.Material;
}

/**
 * Default rocket finish — brushed-metal chrome with cyan emissive accent rings.
 * Used by every rocket unless `materialsForSpec` selects a more specific look.
 *
 * Delegates to the canonical archetype library so future tuning lands
 * in one place. Slot semantics:
 *
 *  body    → light grey, near-chrome (high metalness)
 *  accent  → cyan ring with gentle bloom-friendly emissive
 *  dark    → deep slate for nozzle / motor case fittings
 *  noseTip → polished off-white sphere (premium specular highlight at apex)
 */
export function defaultRocketMaterials(): RocketMaterials {
  return defaultRocketMaterialSet();
}

/**
 * J-PARTS.S4 — expose a rocket's materials as a key→material map for the parts
 * enhancer, so a loaded flat-GLB part adopts the tuned `MeshPhysicalMaterial`
 * for its slot (matching the procedural look + IBL). Keys mirror `materialKey`
 * on the slot tags emitted by `buildRocket`.
 */
type RocketMaterialKey = "body" | "accent" | "dark" | "noseTip";

export function partMaterialMap(
  mats: RocketMaterials,
): Record<RocketMaterialKey, THREE.Material> {
  return {
    body: mats.body,
    accent: mats.accent,
    dark: mats.dark,
    noseTip: mats.noseTip,
  };
}

/**
 * Qabthah1-specific finish — FGM-148 Javelin reference colours.
 *
 * Delegates to the canonical `tacticalODGreenMaterialSet()` archetype:
 *
 *   body    → olive drab green painted casing (matte tactical paint),
 *             FS 34088-equivalent (≈ #4a5240).
 *   accent  → same olive as body so the legacy ring is invisible.
 *   dark    → near-black olive for nozzle / motor case fittings.
 *   noseTip → darker olive sensor housing (Javelin seeker, not brass).
 */
export function qabthahMaterials(): RocketMaterials {
  return tacticalODGreenMaterialSet();
}

/**
 * FGM-148 Javelin finish — dark gunmetal body with brass-gold accent
 * bands. Kept distinct from `qabthahMaterials` so changes to the Javelin
 * appearance never bleed back into Qabthah1's olive-drab look.
 */
export function javelinMaterials(): RocketMaterials {
  return javelinMaterialSet();
}

/**
 * Per-spec material dispatcher. Picks the right finish for the given rocket;
 * falls back to `defaultRocketMaterials` for everything we haven't styled.
 */
/** Normalise a rocket id for family matching (strip hyphens/spaces, lowercase). */
export function isQabthahFamily(id: string): boolean {
  return id.replace(/[-_ ]/g, "").toLowerCase().startsWith("qabthah");
}

/** Match FGM-148 Javelin specifically (kept separate from Qabthah1). */
export function isJavelinFamily(spec: RocketSpec): boolean {
  const id = spec.id.replace(/[-_ ]/g, "").toLowerCase();
  if (id.startsWith("javelin") || id.startsWith("fgm148")) return true;
  const name = (spec._v2?.meta?.display_name ?? spec.name ?? "").toLowerCase();
  return name.includes("javelin") || name.includes("fgm-148");
}

/** Convenience: returns true for any rocket that uses the Qabthah / Javelin
 * silhouette family (hemispherical seeker, mid-body wings, small tail fins). */
function isQabthahLike(spec: RocketSpec): boolean {
  return isQabthahFamily(spec.id) || isJavelinFamily(spec);
}

/**
 * J-PARTS.S5 — match AR-4 (air-to-air) + AR-5 (SAM) families that carry an
 * attitude-control thruster band: AMRAAM, Meteor, Patriot, Standard Missile
 * (SM-2/3/6), HARM. Used only to gate the additive `acs_band` detail overlay
 * (purely cosmetic — not in the FinSpec the C++ physics reads, so no #85 risk).
 */
export function isAcsBandFamily(spec: RocketSpec): boolean {
  const id = spec.id.replace(/[-_ ]/g, "").toLowerCase();
  const fam = (spec._v2?.meta?.family ?? "").toLowerCase();
  return (
    id.includes("aim120") ||
    id.includes("amraam") ||
    id.includes("meteor") ||
    id.includes("patriot") ||
    id.includes("sm2") ||
    id.includes("sm3") ||
    id.includes("sm6") ||
    id.includes("standardmissile") ||
    id.includes("agm88") ||
    id.includes("harm") ||
    fam.includes("surface_to_air") ||
    fam.includes("anti_radiation")
  );
}

/** Match AR-3 cruise/anti-ship/stand-off missiles that carry intake/fairing detail. */
export function isCruiseSignatureFamily(spec: RocketSpec): boolean {
  if (isTomahawkFamily(spec)) return true;
  const id = spec.id.replace(/[-_ ]/g, "").toLowerCase();
  const fam = (spec._v2?.meta?.family ?? "").toLowerCase();
  return (
    id.includes("stormshadow") ||
    id.includes("exocet") ||
    id.includes("lrasm") ||
    id.includes("asmp") ||
    id.includes("spice") ||
    fam.includes("cruise") ||
    fam.includes("anti_ship")
  );
}

/** Match ramjet / ducted-body families that get neutral side-duct detail. */
export function isRamjetDuctFamily(spec: RocketSpec): boolean {
  const id = spec.id.replace(/[-_ ]/g, "").toLowerCase();
  return id.includes("meteor") || id.includes("asmp") || id.includes("ramjet");
}

/**
 * J-PARTS.S6 — match families that fly LATTICE GRID FINS instead of flat
 * trapezoid control surfaces (9M723 Iskander). Gates the procedural grid-fin
 * geometry so only these rockets get the lattice (others keep trapezoids).
 */
export function isGridFinFamily(spec: RocketSpec): boolean {
  const id = spec.id.replace(/[-_ ]/g, "").toLowerCase();
  return id.includes("iskander") || id.includes("9m723");
}

/**
 * J-PARTS.S6 — match AR-7 loitering munitions that fly an ELECTRIC PUSHER PROP
 * at the tail instead of a rocket exhaust (Switchblade, Lancet). Their catalog
 * entries note "Real airframe uses an electric pusher prop" and carry only a
 * vestigial nozzle (exit area ~1e-4 m²); the prop is the visible propulsion.
 * Gates the additive tail-prop geometry. Purely cosmetic (a propeller is not in
 * the FinSpec the C++ physics reads), so no Rule #85 risk.
 */
export function isLoiteringMunitionFamily(spec: RocketSpec): boolean {
  const id = spec.id.replace(/[-_ ]/g, "").toLowerCase();
  return id.includes("switchblade") || id.includes("lancet");
}

/**
 * J-PARTS.S7 — match AR-8 hypersonic lifting bodies (NASA X-43 Hyper-X). These
 * are NON-CYLINDRICAL waverider/scramjet airframes (flat wedge planform, sharp
 * leading edges, integral scramjet underside, twin canted tails, `fin_count: 0`)
 * — a tube-of-revolution render is a visual lie about the airframe. Gates a
 * BESPOKE flat lifting-body build that replaces the cylinder+nose entirely
 * (§2.6 flags AR-8 as an explicit special case outside the kit). The hull still
 * honours the spec's overall length + reference width (Rule #85).
 */
export function isLiftingBodyFamily(spec: RocketSpec): boolean {
  const id = spec.id.replace(/[-_ ]/g, "").toLowerCase();
  if (id.includes("x43") || id.includes("hyperx")) return true;
  const fam = (spec._v2?.meta?.family ?? "").toLowerCase();
  return fam.includes("hypersonic_glide");
}

/** Match BGM-109 Tomahawk regardless of id punctuation / lite suffix. */
export function isTomahawkFamily(spec: RocketSpec): boolean {
  const id = spec.id.toLowerCase();
  if (
    id.includes("tomahawk") ||
    id.includes("bgm109") ||
    id.includes("bgm-109")
  ) {
    return true;
  }
  const name = (spec._v2?.meta?.display_name ?? spec.name ?? "").toLowerCase();
  return name.includes("tomahawk") || name.includes("bgm-109");
}

export function materialsForSpec(spec: RocketSpec): RocketMaterials {
  if (isJavelinFamily(spec)) return javelinMaterials();
  if (isQabthahFamily(spec.id)) return qabthahMaterials();
  const fam = (spec._v2?.meta?.family ?? "").toLowerCase();
  if (fam.includes("cruise")) return qabthahMaterials();
  if (fam.includes("anti_tank")) return qabthahMaterials();
  return defaultRocketMaterials();
}

/** Whether the rocket should use noseTip material for the entire nose cone
 *  (vs body color for the cone + premium specular sphere at the apex). */
function useFullConeNose(spec: RocketSpec): boolean {
  return isQabthahLike(spec);
}

export interface BuildRocketOptions {
  /**
   * J-PARTS.S8 — apply procedural panel-line + edge-wear detail maps to the
   * materials (default true). Set false for the flat-material fallback (e.g.
   * low-end GPUs / VRAM budget) — the silhouette is unchanged either way.
   */
  detail?: boolean;
}

function stageMaterialKeyForIndex(index: number): RocketMaterialKey {
  return index % 2 === 0 ? "body" : "dark";
}

function stageMaterialForIndex(
  index: number,
  mats: RocketMaterials,
): THREE.Material {
  return mats[stageMaterialKeyForIndex(index)];
}

export function buildRocket(
  spec: RocketSpec,
  mats: RocketMaterials = materialsForSpec(spec),
  opts: BuildRocketOptions = {},
): BuiltRocket {
  const group = new THREE.Group();
  group.name = `rocket:${spec.id}`;
  const controlSurfaces: THREE.Object3D[] = [];

  // J-PARTS.S8 — PBR + procedural detail is the default look; the flat (mapless)
  // materials survive as the fallback. The detail maps are shared singletons, so
  // decorating every build is a no-cost map reference (no new GPU upload), and
  // it only touches surface response — never geometry (Rule #85).
  if (opts.detail !== false) {
    decorateRocketMaterialSet(mats as unknown as RocketMaterialSet);
  }

  // J-R7.11.3 Phase D — Multi-stage visualisation.
  //
  // When `spec.stage_geometries` carries 2+ entries, the body length
  // becomes the sum of per-stage lengths (so the camera auto-fits
  // the full stack and decorative seams + accent ring are replaced
  // by per-stage interstage rings rendered in `addStackedStageSegments`
  // below). Pre-J-R7.11.3 the renderer was hard-coded to a single
  // `spec.body.length_m` cylinder and the multi-stage data layer
  // could not reach the mesh. F12 fault class at the visualisation
  // layer (Page A audit step 35: "footer says '2 stages' but mesh
  // looks identical to single-stage").
  //
  // Stacked-mode hierarchy:
  //   * `stage_geometries` (length-N, N >= 2): bottom-up render of N
  //     cylinders separated by accent rings, with the booster nozzle
  //     at the tail and the nose cone at the top. Sum of stage
  //     lengths = full body length; nose adds on top.
  //   * single-stage or undefined: legacy single-body path (bit-exact).
  //
  // @req SR-DSN-MULTISTAGE-3D-001
  const stacked =
    spec.stage_geometries && spec.stage_geometries.length >= 2
      ? spec.stage_geometries
      : null;
  const sharedTopLevelFinSetId = stacked
    ? (stacked.find(
        (stage, index) =>
          typeof stage.fin_set_id === "string" &&
          stage.fin_set_id.length > 0 &&
          stacked.some(
            (other, otherIndex) =>
              otherIndex !== index && other.fin_set_id === stage.fin_set_id,
          ),
      )?.fin_set_id ?? null)
    : (spec._v2?.geometry?.fin_set_id ?? null);
  const stackedBodyLength = stacked
    ? stacked.reduce((sum, s) => sum + s.length_m, 0)
    : spec.body.length_m;

  const total = spec.nose.length_m + stackedBodyLength;
  // Y-axis convention: y = 0 is the centre of the assembly; tail at -total/2, nose tip at +total/2.
  const yTail = -total / 2;
  const yBodyTop = yTail + stackedBodyLength; // bottom of nose
  const yNoseTip = yBodyTop + spec.nose.length_m;

  // J-PARTS.S7 — AR-8 hypersonic lifting body (X-43). Non-cylindrical airframe:
  // take a fully bespoke build path (flat waverider wedge + twin tails + scramjet
  // underside) and return early. No tube-of-revolution body/nose for these.
  if (isLiftingBodyFamily(spec)) {
    addLiftingBody(group, spec, mats, total);
    return {
      group,
      controlSurfaces,
      metadata: {
        total_length_m: total,
        body_length_m: stackedBodyLength,
        nose_length_m: spec.nose.length_m,
        radius_m: spec.body.radius_m,
        nozzle_exit_radius_m: spec.motor.exit_radius_m,
        nozzle_exit_offset_from_center_m: total / 2 + spec.motor.length_m,
      },
    };
  }

  // ── Nose (lathe profile) ──────────────────────────────────────
  // Most rockets render the cone in body material with a premium specular tip;
  // Karaok-class missiles (Qabthah1) make the whole cone the warhead material.
  const fullCone = useFullConeNose(spec);
  // In a stacked vehicle the top physical stage owns the nose/payload section.
  // Match the nose shell to the final stage material so a two-stage preview
  // reads as "booster below, sustainer + nose above" instead of a detached cap
  // coloured like the booster.
  const noseConeMat = stacked
    ? stageMaterialForIndex(stacked.length - 1, mats)
    : fullCone
      ? mats.noseTip
      : mats.body;
  const noseMaterialKey = stacked
    ? stageMaterialKeyForIndex(stacked.length - 1)
    : fullCone
      ? "noseTip"
      : "body";
  const noseMesh = makeNose(spec.nose, noseConeMat, yBodyTop);
  noseMesh.name = stacked
    ? `stage-nose:${stacked[stacked.length - 1].name}`
    : "nose";
  // J-PARTS.S3 — replaceable nose slot. shape-parametric: the enhancer only
  // swaps a baked nose whose profile family matches `spec.nose.type` so the
  // spec-scaled silhouette is reproduced exactly (Rule #85).
  const nosePartId = NOSE_PART_BY_TYPE[spec.nose.type] ?? spec.nose.type;
  tagPartSlot(noseMesh, {
    slot: "nose",
    category: "nosecones",
    partId: nosePartId,
    axialBase: yBodyTop,
    axialLength: spec.nose.length_m,
    radius: spec.nose.base_radius_m,
    shapeFamily: nosePartId, // swap only when the baked family matches
    materialKey: noseMaterialKey,
  });
  group.add(noseMesh);
  const tip = new THREE.Mesh(
    new THREE.SphereGeometry(0.012, 16, 12),
    stacked ? noseConeMat : mats.noseTip,
  );
  tip.position.y = yNoseTip + 0.005;
  tagOccludedByPartSlot(tip, "nose");
  group.add(tip);

  // ── Body cylinder ────────────────────────────────────────────────────────
  // Javelin replaces the single cylinder with stacked segments below
  // (upper dark / inner sleeve / lower dark / white booster cap) so we
  // skip the generic body when that signature is active.
  const skipDefaultBody = false;

  if (!skipDefaultBody) {
    if (stacked) {
      // J-R7.11.3 Phase D — Render the stack: N cylinders bottom-up
      // separated by interstage accent rings. The booster sits at the
      // tail (yTail .. yTail + stage[0].length_m); the topmost stage
      // ends at yBodyTop (where the nose begins).
      addStackedStageSegments(group, spec, stacked, mats, yTail);
    } else {
      const bodyGeom = new THREE.CylinderGeometry(
        spec.body.radius_m,
        spec.body.radius_m,
        spec.body.length_m,
        96,
        1,
        false,
      );
      const body = new THREE.Mesh(bodyGeom, mats.body);
      body.position.y = (yTail + yBodyTop) / 2;
      // J-PARTS.S3 — replaceable body slot. pure-scale: a baked tube scaled by
      // (length, diameter) reproduces the cylinder exactly, so the swap is
      // always safe. Base part `bodies/body_plain`; its origin is at the tail
      // end (y=0) growing +Y, so axialBase = yTail.
      tagPartSlot(body, {
        slot: "body",
        category: "bodies",
        partId: "body_plain",
        axialBase: yTail,
        axialLength: spec.body.length_m,
        radius: spec.body.radius_m,
        materialKey: "body",
      });
      group.add(body);

      // ── Section seam rings (visual detail) ───────────────────────────────
      const seamCount = 2;
      for (let i = 1; i <= seamCount; i++) {
        const t = i / (seamCount + 1);
        const seam = new THREE.Mesh(
          new THREE.CylinderGeometry(
            spec.body.radius_m + 0.0008,
            spec.body.radius_m + 0.0008,
            0.004,
            96,
          ),
          mats.dark,
        );
        seam.position.y = yTail + spec.body.length_m * t;
        tagOccludedByPartSlot(seam, "body");
        group.add(seam);
      }

      // ── Accent ring (mid-body) ───────────────────────────────────────────
      const accentRing = new THREE.Mesh(
        new THREE.CylinderGeometry(
          spec.body.radius_m + 0.0014,
          spec.body.radius_m + 0.0014,
          0.012,
          96,
        ),
        mats.accent,
      );
      accentRing.position.y = yTail + spec.body.length_m * 0.62;
      tagOccludedByPartSlot(accentRing, "body");
      group.add(accentRing);
    }

    // ── Motor case (visual sub-section near tail) ──────────────────────────
    const motorCase = new THREE.Mesh(
      new THREE.CylinderGeometry(
        spec.motor.case_radius_m,
        spec.motor.case_radius_m,
        spec.motor.case_length_m,
        96,
      ),
      mats.dark,
    );
    motorCase.position.y = yTail + spec.motor.case_length_m / 2 + 0.003;
    tagOccludedByPartSlot(motorCase, "body");
    group.add(motorCase);

    // ── Nozzle (cone flaring outward from throat to exit) ─────────────────
    const nozzle = makeNozzle(
      spec.motor.exit_radius_m,
      spec.motor.throat_radius_m,
      spec.motor.length_m,
      mats.dark,
    );
    nozzle.position.y = yTail - spec.motor.length_m / 2;
    // J-PARTS.S3 — replaceable nozzle slot. pure-scale: the baked bell
    // (`nozzles/nozzle_bell`) has its throat at native y=0 and exit at
    // y=length, matching the procedural orientation (throat toward the body at
    // yTail, exit aft). It spans [yTail − length, yTail]; radius driven by the
    // widest section (the exit). Safe to swap unconditionally.
    tagPartSlot(nozzle, {
      slot: "nozzle",
      category: "nozzles",
      partId: "nozzle_bell",
      axialBase: yTail - spec.motor.length_m,
      axialLength: spec.motor.length_m,
      radius: spec.motor.exit_radius_m,
      materialKey: "dark",
    });
    group.add(nozzle);
  }

  // ── Tail fins ──────────────────────────────────────────────
  if (spec.tailFins) {
    const yFinBase = yTail + spec.tailFins.position_from_tail_m;
    // J-PARTS.S6 — Iskander-class tail control surfaces are lattice grid fins.
    const tailNodes = addFinSet(
      group,
      spec.tailFins,
      spec.body.radius_m,
      yFinBase,
      mats.body,
      "tailFins",
      isGridFinFamily(spec),
      // The canonical C++ `Both` contract is tail-dominant: the four logged
      // actuator channels use tail sign/lever semantics. Animate that same set
      // instead of borrowing the log for a second, unauthored canard actuator.
      spec.fin_location === "tail" || spec.fin_location === "both",
      sharedTopLevelFinSetId,
    );
    controlSurfaces.push(...tailNodes);
  }

  // ── Canard fins (if any) ────────────────────────────────────────
  if (spec.canardFins) {
    const yCanardBase = yTail + spec.canardFins.position_from_tail_m;
    // Canard-only airframes map the four logged channels to this set. `Both`
    // stays tail-dominant, matching aerodynamics.cpp and presets.py; the wire
    // carries four channels, so moving eight surfaces would invent telemetry.
    const canardNodes = addFinSet(
      group,
      spec.canardFins,
      spec.body.radius_m,
      yCanardBase,
      mats.body,
      "canardFins",
      false,
      spec.fin_location === "canard",
      sharedTopLevelFinSetId,
    );
    controlSurfaces.push(...canardNodes);
  }

  // ── Mid-body fins (Javelin-style wings, if any) ───────────────────────
  if (spec.midBodyFins) {
    const yMidBase = yTail + spec.midBodyFins.position_from_tail_m;
    addFinSet(
      group,
      spec.midBodyFins,
      spec.body.radius_m,
      yMidBase,
      mats.body,
      "midBodyFins",
    );
  }

  // ── Family-specific signature parts ───────────────────────────────────
  // Each family gets a small post-hook that adds distinguishing surfaces
  // the generic builder cannot infer from spec alone (intakes, scoops,
  // turbofan exhaust nozzles, blunt seeker housings, etc.).
  if (isCruiseSignatureFamily(spec)) {
    addTomahawkSignatureParts(group, spec, mats, yTail);
  }
  if (isJavelinFamily(spec)) {
    addJavelinSignatureParts(group, spec, mats, yTail, yBodyTop);
  }
  if (isRamjetDuctFamily(spec)) {
    addRamjetDuctSignatureParts(group, spec, yTail, stackedBodyLength);
  }

  // J-PARTS.S5 — AR-4/AR-5 (air-to-air + SAM) attitude-control thruster band.
  // An additive DETAIL overlay (no procedural fallback geometry — absent part ⇒
  // nothing, byte-identical): an invisible ANCHOR carries the overlay so the
  // `greebles/acs_band` part mounts around the forward body for these families.
  if (isAcsBandFamily(spec)) {
    const anchor = new THREE.Object3D();
    const yBand = yTail + stackedBodyLength * 0.72;
    tagPartSlot(anchor, {
      slot: "body",
      mode: "overlay",
      category: "greebles",
      partId: "acs_band",
      axialBase: yBand,
      axialLength: 0.025, // constant band height (matches part nativeAxial)
      radius: spec.body.radius_m, // wraps to the body diameter
      localOffset: [0, yBand, 0],
      materialKey: "dark",
    });
    group.add(anchor);

    const skirtLen = Math.min(
      stackedBodyLength * 0.045,
      spec.body.radius_m * 1.1,
    );
    const skirtAnchor = new THREE.Object3D();
    tagPartSlot(skirtAnchor, {
      slot: "nozzle",
      mode: "overlay",
      category: "nozzles",
      partId: "boattail_skirt",
      axialBase: yTail - skirtLen,
      axialLength: skirtLen,
      radius: spec.body.radius_m,
      localOffset: [0, yTail - skirtLen, 0],
      materialKey: "dark",
    });
    group.add(skirtAnchor);
  }

  // J-PARTS.S6 — AR-7 loitering munitions (Switchblade, Lancet) fly an electric
  // PUSHER PROP at the tail, not a rocket exhaust. Add the procedural prop disc
  // aft of the body, scaled to the body radius so it tracks diameter edits. It
  // sits behind (−Y of) the vestigial nozzle; purely cosmetic (not in FinSpec).
  if (isLoiteringMunitionFamily(spec)) {
    const prop = makePusherProp(spec.body.radius_m, mats.dark);
    prop.position.y = yTail - spec.motor.length_m;
    group.add(prop);
  }

  return {
    group,
    controlSurfaces,
    metadata: {
      // J-R7.11.3 Phase D — `total_length_m` now reflects the stacked
      // body when present (sum of per-stage cylinders + nose). For
      // single-stage rockets the value is bit-exact with pre-Phase D.
      total_length_m: total,
      body_length_m: stackedBodyLength,
      nose_length_m: spec.nose.length_m,
      radius_m: spec.body.radius_m,
      nozzle_exit_radius_m: spec.motor.exit_radius_m,
      nozzle_exit_offset_from_center_m: total / 2 + spec.motor.length_m,
    },
  };
}

/**
 * J-R7.11.3 Phase D — Render N stacked stage cylinders bottom-up with
 * interstage accent rings between consecutive stages.
 *
 * Geometry layout (Y axis convention from `buildRocket`):
 *   stage[0] (booster) → yTail .. yTail + stage[0].length_m
 *   stage[i]           → yTail + sum(stage[0..i-1].length_m) .. yTail + sum(stage[0..i].length_m)
 *   stage[N-1] (top)   → ends at yTail + sum(all stage lengths) = yBodyTop
 *
 * Each interstage joint gets an accent-material ring at the boundary
 * (radius = body_radius + 0.0014 m for the slight outer overhang) so
 * the operator sees where separation events fire. Total ring count =
 * N - 1 (no ring at the tail or at the nose joint).
 *
 * @req SR-DSN-MULTISTAGE-3D-001
 */
function addStackedStageSegments(
  group: THREE.Group,
  _spec: RocketSpec,
  stages: NonNullable<RocketSpec["stage_geometries"]>,
  mats: RocketMaterials,
  yTail: number,
): void {
  let yCursor = yTail;
  for (let i = 0; i < stages.length; i++) {
    const stage = stages[i];
    const r = stage.radius_m;
    const stageBottom = yCursor;
    const stageLen = stage.length_m;
    const geom = new THREE.CylinderGeometry(
      r,
      r,
      stageLen,
      96,
      1,
      false,
    );
    const stageMat = stageMaterialForIndex(i, mats);
    const mesh = new THREE.Mesh(geom, stageMat);
    mesh.position.y = yCursor + stageLen / 2;
    mesh.name = `stage:${stage.name}`;
    group.add(mesh);
    yCursor += stageLen;

    // Per-stage tail fins: rendered at this stage's tail end.
    if (stage.fins) {
      const yFinBase = stageBottom + (stage.fins.position_from_tail_m ?? 0);
      addFinSet(
        group,
        stage.fins,
        r,
        yFinBase,
        stageMat,
        "tailFins",
        false,
        false,
        stage.fin_set_id,
      );
    }
    // Per-stage canard fins: rendered near the nose end of this stage.
    if (stage.canardFins) {
      const yCanardBase =
        stageBottom +
        (stage.canardFins.position_from_tail_m ?? stageLen * 0.65);
      addFinSet(
        group,
        stage.canardFins,
        r,
        yCanardBase,
        stageMat,
        "canardFins",
        false,
        false,
        stage.fin_set_id,
      );
    }

    // Interstage adapter: tapered frustum bridging the lower stage
    // (wider) to the upper stage (narrower). Centred at the stage
    // boundary so it doesn't add extra height to the overall stack.
    if (i < stages.length - 1) {
      const rUpper = stages[i + 1].radius_m;
      const adapterH = 0.018;
      const bottomR = r + 0.002;
      const topR = rUpper + 0.002;
      const ringMat = i % 2 === 0 ? mats.dark : mats.body;
      const adapter = new THREE.Mesh(
        new THREE.CylinderGeometry(
          topR,
          bottomR,
          adapterH,
          96,
        ),
        ringMat,
      );
      adapter.position.y = yCursor;
      adapter.name = `interstage:${stage.name}->${stages[i + 1].name}`;
      group.add(adapter);
    }
  }
}

/**
 * Tomahawk (BGM-109) signature parts:
 *  - Belly air intake scoop (turbofan inlet, mid-body underside).
 *  - Replacement tail "exhaust" — turbofan nozzle, not a rocket bell.
 *  - Two flush-mounted dorsal wing roots (suggested under the cruise
 *    wings already produced by makeCruiseWings).
 *
 * The intake hangs off the underside of the body in the -Z direction
 * (since the rocket Y axis is "up" in our world). Wings sit at the
 * mid-body and we add filler "root fairings" so they don't look bolted
 * to a bare cylinder.
 */
function addTomahawkSignatureParts(
  group: THREE.Group,
  spec: RocketSpec,
  _mats: RocketMaterials,
  yTail: number,
): void {
  const r = spec.body.radius_m;
  const bodyLen = spec.body.length_m;
  const intakeLen = bodyLen * 0.18;
  const intakeR = r * 0.46;
  const intakeOffset = r + intakeR * 0.85; // dropped just clear of body skin
  const intakeY = yTail + bodyLen * 0.62;
  const intakeAnchor = new THREE.Object3D();
  tagPartSlot(intakeAnchor, {
    slot: "body",
    mode: "overlay",
    category: "greebles",
    partId: "intake_scoop",
    axialBase: intakeY,
    axialLength: intakeLen,
    radius: intakeR,
    localOffset: [0, intakeY, -intakeOffset],
    materialKey: "dark",
  });
  group.add(intakeAnchor);

  // ── Wing root fairings ──────────────────────────────────────────
  if (spec.midBodyFins && spec.midBodyFins.count >= 2) {
    const yWingRoot = yTail + spec.midBodyFins.position_from_tail_m;
    const wingFairingLen = spec.midBodyFins.root_chord_m * 1.2;
    for (let i = 0; i < 2; i++) {
      const angle = i * Math.PI;
      const fairingAnchor = new THREE.Object3D();
      fairingAnchor.rotation.y = angle;
      tagPartSlot(fairingAnchor, {
        slot: "body",
        mode: "overlay",
        category: "greebles",
        partId: "wing_root_fairing",
        axialBase: yWingRoot,
        axialLength: wingFairingLen,
        radius: r * 0.18,
        localOffset: [r, yWingRoot, 0],
        materialKey: "body",
      });
      group.add(fairingAnchor);
    }
  }
}

/**
 * FGM-148 Javelin signature — builds the body from stacked segments so
 * the silhouette matches the reference GLB (segmented launch tube + brass
 * bands + bright middle sleeve + white booster cap + visible nozzle).
 *
 * Called after the generic builder when `isJavelinFamily(spec)` is true.
 * The generic body cylinder is suppressed via `skipDefaultBody` so it
 * doesn't bleed through these segments.
 *
 * Body layout (fractions of body_length from the tail):
 *
 *   1.00 — body top (nose dome above)
 *   0.78 — brass ring (top stage joint)
 *   0.70 — upper dark segment
 *   0.55 — brass ring (control-surface ring, slightly fatter)
 *   0.40 — bright middle sleeve (control surfaces)
 *   0.32 — brass ring (lower stage joint, fatter)
 *   0.20 — lower dark segment (motor)
 *   0.10 — brass ring (booster cap joint)
 *   0.00 — white booster cap + nozzle
 */
function addJavelinSignatureParts(
  group: THREE.Group,
  spec: RocketSpec,
  _mats: RocketMaterials,
  yTail: number,
  yBodyTop: number,
): void {
  const r = spec.body.radius_m;
  const bodyLen = spec.body.length_m;
  const yOf = (frac: number) => yTail + bodyLen * frac;
  const band = (frac: number, height: number, radius: number) => {
    const y = yOf(frac);
    const anchor = new THREE.Object3D();
    tagPartSlot(anchor, {
      slot: "body",
      mode: "overlay",
      category: "greebles",
      partId: "band_clamp",
      axialBase: y,
      axialLength: bodyLen * height,
      radius,
      localOffset: [0, y, 0],
      materialKey: "accent",
    });
    group.add(anchor);
  };

  band(0.92, 0.025, r * 1.04);
  band(0.78, 0.03, r * 1.06);
  band(0.58, 0.045, r * 1.1);
  band(0.38, 0.045, r * 1.1);
  band(0.12, 0.03, r * 1.06);

  const collar = new THREE.Object3D();
  tagPartSlot(collar, {
    slot: "body",
    mode: "overlay",
    category: "greebles",
    partId: "band_clamp",
    axialBase: yBodyTop - r * 0.22,
    axialLength: r * 0.45,
    radius: r * 1.05,
    localOffset: [0, yBodyTop - r * 0.22, 0],
    materialKey: "body",
  });
  group.add(collar);
}

function addRamjetDuctSignatureParts(
  group: THREE.Group,
  spec: RocketSpec,
  yTail: number,
  bodyLen: number,
): void {
  const ductLen = Math.min(bodyLen * 0.22, spec.body.radius_m * 5.0);
  const y = yTail + bodyLen * 0.48;
  const anchor = new THREE.Object3D();
  tagPartSlot(anchor, {
    slot: "body",
    mode: "overlay",
    category: "greebles",
    partId: "ramjet_duct",
    axialBase: y,
    axialLength: ductLen,
    radius: spec.body.radius_m,
    localOffset: [0, y, 0],
    materialKey: "dark",
  });
  group.add(anchor);
}

function makeNose(
  nose: NoseSpec,
  mat: THREE.Material,
  yBase: number,
): THREE.Mesh {
  const segments = 28;
  const profile: THREE.Vector2[] = [];
  for (let i = 0; i <= segments; i++) {
    const t = i / segments;
    const y = yBase + t * nose.length_m;
    let r: number;
    switch (nose.type) {
      case "conical":
        r = nose.base_radius_m * (1 - t);
        break;
      case "parabolic":
        r = nose.base_radius_m * (1 - t * t);
        break;
      case "haack":
        // Haack series LD-Haack (von Kármán) approximation
        r =
          nose.base_radius_m *
          Math.sqrt(Math.max(0, 1 - t * t)) *
          (1 - 0.25 * t);
        break;
      case "hemispherical": {
        // Blunt seeker-dome profile: short cylindrical lead-in, then a true
        // hemispherical cap. Reference: FGM-148 Javelin nose (the IR seeker
        // dome is *almost flat*, not pointed).
        // First 50 % of length: cylinder (r = R, no taper).
        // Last 50 %: hemisphere (r = R · √(1 − tHemi²), where tHemi ∈ [0..1]).
        if (t < 0.5) {
          r = nose.base_radius_m;
        } else {
          const tHemi = (t - 0.5) / 0.5;
          r = nose.base_radius_m * Math.sqrt(Math.max(0, 1 - tHemi * tHemi));
        }
        break;
      }
      case "ogive":
      default: {
        // Tangent ogive: r = R * sqrt(1 - t^2) gives a clean ogive curve
        r = nose.base_radius_m * Math.sqrt(Math.max(0, 1 - t * t));
        break;
      }
    }
    profile.push(new THREE.Vector2(Math.max(r, 0.0006), y));
  }
  const geom = new THREE.LatheGeometry(profile, 96);
  return new THREE.Mesh(geom, mat);
}

function makeNozzle(
  exitR: number,
  throatR: number,
  length: number,
  mat: THREE.Material,
): THREE.Group {
  const g = new THREE.Group();
  // Convergent → divergent profile via lathe (mini bell nozzle). The WIDE exit
  // flare sits at the aft tip (local −length/2) and converges to the narrow
  // throat at the body end (local +length/2), so the bell opens REARWARD like a
  // real nozzle instead of tapering to a downward spike — the latter read as an
  // "inverted nose" at the tail (operator-reported 2026-06-19).
  const profile: THREE.Vector2[] = [];
  const seg = 18;
  for (let i = 0; i <= seg; i++) {
    const t = i / seg;
    // t=0 (aft) → exitR (wide flare); t=1 (body) → throatR (narrow throat).
    const r = throatR + (exitR - throatR) * Math.pow(1 - t, 1.4);
    profile.push(
      new THREE.Vector2(Math.max(r, 0.0006), -length / 2 + t * length),
    );
  }
  const geom = new THREE.LatheGeometry(
    profile,
    64,
    0,
    Math.PI * 2,
  );
  const mesh = new THREE.Mesh(geom, mat);
  g.add(mesh);
  return g;
}

/**
 * J-PARTS.S6 — an open lattice grid fin (9M723 Iskander control surfaces).
 * Thin chordwise and spanwise rails form visible cells in the fin plane; no
 * member fills both axes like a solid plate. Built in the SAME local frame as
 * the trapezoid extrude (x∈[0,root] chord, y∈[0,span], z tangential), so
 * `addFinSet`'s existing placement (tilt + radial pivot) works unchanged.
 */
function makeGridFin(fins: FinSet, mat: THREE.Material): THREE.Group {
  const lattice = new THREE.Group();
  lattice.userData.gridFinLattice = true;

  const root = fins.root_chord_m;
  const span = fins.span_m;
  const minDimension = Math.min(root, span);
  const railThickness = minDimension * 0.055;
  const railDepth = Math.min(
    Math.max(fins.thickness_m, minDimension * 0.04),
    minDimension * 0.08,
  );

  const addRail = (
    axis: "chord" | "span",
    x: number,
    y: number,
    width: number,
    height: number,
  ): void => {
    const rail = new THREE.Mesh(
      new THREE.BoxGeometry(width, height, railDepth),
      mat,
    );
    rail.position.set(x, y, 0);
    rail.userData.gridFinBar = true;
    rail.userData.gridFinBarAxis = axis;
    lattice.add(rail);
  };

  // Frame rails plus two internal rails on each axis create a 3×3 field of
  // genuinely open cells. Every member is narrow in-plane and shallow in z.
  const chordRailY = [
    railThickness / 2,
    span / 3,
    (span * 2) / 3,
    span - railThickness / 2,
  ];
  for (const y of chordRailY) {
    addRail("chord", root / 2, y, root, railThickness);
  }

  const spanRailX = [
    railThickness / 2,
    root / 3,
    (root * 2) / 3,
    root - railThickness / 2,
  ];
  for (const x of spanRailX) {
    addRail("span", x, span / 2, railThickness, span);
  }

  return lattice;
}

/**
 * J-PARTS.S7 — bespoke AR-8 hypersonic lifting body (NASA X-43 Hyper-X). A flat
 * waverider: a sharp-nosed wedge hull (flat top deck, ramped scramjet underside),
 * a scramjet cowl box on the belly, and twin canted vertical tails at the rear.
 *
 * Axis convention matches the rest of `buildRocket`: longitudinal = world Y
 * (nose at +Y, tail at −Y), the assembly centred at the origin. Width (span)
 * runs along X, height along Z. The hull's overall LENGTH equals the spec's
 * total length and its WIDTH is derived from the reference diameter, so the
 * silhouette honours the spec dimensions (Rule #85) — only the cross-section
 * SHAPE (flat vs round) differs, which the cylinder render got wrong.
 */
function addLiftingBody(
  group: THREE.Group,
  spec: RocketSpec,
  mats: RocketMaterials,
  total: number,
): void {
  const L = total;
  const width = spec.body.radius_m * 2 * 1.55; // flat: wider than tall
  const hTop = spec.body.radius_m * 0.55; // deck above the chord line
  const hBot = spec.body.radius_m * 0.75; // belly below it (scramjet depth)

  // ── Hull: side profile in the longitudinal(X)–height(Y) plane, extruded by
  // the span (Z), then rotated so longitudinal→worldY, height→worldZ, span→worldX.
  const s = new THREE.Shape();
  s.moveTo(0, 0); // sharp nose tip
  s.lineTo(L * 0.16, hTop); // shoulder rise to the flat top deck
  s.lineTo(L, hTop); // top rear
  s.lineTo(L, -hBot); // bottom rear (full belly depth)
  s.lineTo(L * 0.22, -hBot * 0.45); // forebody compression ramp underneath
  s.closePath(); // back to the nose tip

  const hull = new THREE.ExtrudeGeometry(s, {
    depth: width,
    bevelEnabled: true,
    bevelThickness: spec.body.radius_m * 0.04,
    bevelSize: spec.body.radius_m * 0.04,
    bevelSegments: 1,
  });
  // Local frame after extrude: X = longitudinal[0..L], Y = height, Z = span[0..width].
  hull.translate(0, 0, -width / 2); // centre the span (local Z)
  // Map local (longitudinal X, height Y, span Z) → world (span X, longitudinal Y,
  // height Z) with nose at +Y and the scramjet belly at −Z:
  //   rotateZ(−90°): (x,y,z) → (y, −x, z)
  //   rotateY(−90°): (x,y,z) → (−z, y, x)  ⇒ final (−span, −longitudinal, height)
  hull.rotateZ(-Math.PI / 2);
  hull.rotateY(-Math.PI / 2);
  hull.translate(0, L / 2, 0); // nose (local x=0) → +Y, tail (x=L) → −Y
  const hullMesh = new THREE.Mesh(hull, mats.body);
  group.add(hullMesh);

  const yTail = -L / 2;

  // ── Scramjet cowl box on the belly (the engine module) ──────────────────────
  const cowl = new THREE.Mesh(
    new THREE.BoxGeometry(width * 0.5, L * 0.42, hBot * 0.5),
    mats.dark,
  );
  cowl.position.set(0, yTail + L * 0.28, -hBot * 0.9);
  group.add(cowl);

  // ── Twin canted vertical tails at the rear ─────────────────────────────────
  // Build the fin in shape space (X = chord, Y = span), then bake the same
  // axis map as the hull so its chord runs along +Y (forward from the tail),
  // span up (+Z), thickness across (X). Placed at the rear so it stays within
  // the hull's longitudinal span (no overhang past nose/tail).
  const tailRoot = L * 0.2;
  const tailSpan = spec.body.radius_m * 1.1;
  const tailThick = spec.body.radius_m * 0.06;
  const tailShape = new THREE.Shape();
  tailShape.moveTo(0, 0);
  tailShape.lineTo(tailRoot, 0);
  tailShape.lineTo(tailRoot * 0.4, tailSpan);
  tailShape.lineTo(0, tailSpan * 0.6);
  tailShape.closePath();
  const tailGeom = new THREE.ExtrudeGeometry(tailShape, {
    depth: tailThick,
    bevelEnabled: false,
  });
  tailGeom.translate(0, 0, -tailThick / 2);
  tailGeom.rotateZ(Math.PI / 2); // chord → +Y
  tailGeom.rotateY(Math.PI / 2); // span → +Z (up), thickness → X
  for (const sign of [-1, 1]) {
    const tail = new THREE.Mesh(tailGeom, mats.body);
    tail.position.set(sign * width * 0.32, yTail + L * 0.04, hTop * 0.6);
    tail.rotation.y = (sign * 18 * Math.PI) / 180; // cant outward about the long axis
    group.add(tail);
  }
}

/**
 * J-PARTS.S6 — a tail PUSHER PROPELLER for AR-7 loitering munitions
 * (Switchblade, Lancet). A central spinner hub + N swept blades, built around a
 * local origin so the caller positions it at the tail (aft of the body). The
 * blade disc diameter tracks the body radius so it stays in proportion under
 * length/diameter edits (pure-scale, physics-neutral — a propeller is not in the
 * FinSpec the C++ physics reads, so no Rule #85 risk). Returns a Group.
 */
function makePusherProp(bodyRadius: number, mat: THREE.Material): THREE.Group {
  const g = new THREE.Group();
  const hubR = bodyRadius * 0.32;
  const hubLen = bodyRadius * 0.9;
  // Spinner hub — a short cone tapering aft (the prop spins on this). The hub
  // axis is the rocket axis (Y); aft is −Y, so the taper points aft.
  const hub = new THREE.Mesh(
    new THREE.CylinderGeometry(hubR * 0.5, hubR, hubLen, 24),
    mat,
  );
  hub.position.y = -hubLen / 2;
  g.add(hub);

  // Blades — a 2-blade pusher disc (folding props read as a thin spanning disc).
  const bladeLen = bodyRadius * 1.7;
  const bladeChord = bodyRadius * 0.42;
  const bladeThick = bodyRadius * 0.05;
  const bladeCount = 2;
  for (let i = 0; i < bladeCount; i++) {
    const blade = new THREE.Mesh(
      new THREE.BoxGeometry(bladeChord, bladeLen, bladeThick),
      mat,
    );
    // Stand the blade up radially from the hub, with a slight pitch (twist about
    // the rocket axis) so it reads as an aerofoil, not a flat plate.
    blade.position.y = bladeLen / 2 + hubR * 0.4;
    blade.rotation.y = (15 * Math.PI) / 180; // blade pitch
    const pivot = new THREE.Group();
    pivot.add(blade);
    pivot.rotation.z = (i * Math.PI * 2) / bladeCount; // distribute around the disc
    pivot.position.y = -hubLen; // sit the disc just aft of the hub base
    g.add(pivot);
  }
  return g;
}

function addFinSet(
  group: THREE.Group,
  fins: FinSet,
  bodyRadius: number,
  yBase: number,
  mat: THREE.Material,
  finSlot: "tailFins" | "canardFins" | "midBodyFins" = "tailFins",
  gridFin = false,
  isControlSet = false,
  physicalFinSetId?: string | null,
): THREE.Object3D[] {
  const controlNodes: THREE.Object3D[] = [];
  // Build one fin shape — trapezoid with leading-edge sweep.
  const sweep = (fins.sweep_deg * Math.PI) / 180;
  const root = fins.root_chord_m;
  const tip = fins.tip_chord_m;
  const span = fins.span_m;
  const sweepX = Math.tan(sweep) * span; // leading-edge offset

  // Trapezoid extrude — only needed for the normal (non-grid) fin path.
  let finGeom: THREE.ExtrudeGeometry | null = null;
  if (!gridFin) {
    const shape = new THREE.Shape();
    // Coordinate plane: x = chord direction (downstream → +x), y = span (outward)
    // Start at root leading edge:
    shape.moveTo(0, 0);
    shape.lineTo(root, 0);
    shape.lineTo(sweepX + tip, span);
    shape.lineTo(sweepX, span);
    shape.lineTo(0, 0);

    finGeom = new THREE.ExtrudeGeometry(shape, {
      depth: fins.thickness_m,
      bevelEnabled: true,
      bevelThickness: fins.thickness_m * 0.25,
      bevelSize: fins.thickness_m * 0.2,
      bevelSegments: 1,
    });
    // Centre the extrusion so that its symmetry plane sits on the radial axis.
    finGeom.translate(0, 0, -fins.thickness_m / 2);
  }

  for (let i = 0; i < fins.count; i++) {
    const angle = fins.roll_phase_rad + (i * Math.PI * 2) / fins.count;
    const fin = gridFin
      ? makeGridFin(fins, mat)
      : new THREE.Mesh(finGeom!, mat);

    if (!gridFin) {
      // A four-fin station is frequently viewed with two opposing surfaces
      // projected on top of one another. With the same bright PBR material on
      // body and fins, their silhouettes merged into one white hexagonal plate
      // in the library cards. A restrained structural edge treatment keeps the
      // authored planform unchanged while making each physical fin readable.
      const outline = new THREE.LineSegments(
        new THREE.EdgesGeometry(finGeom!, 32),
        new THREE.LineBasicMaterial({
          color: 0x35434b,
          transparent: true,
          opacity: 0.72,
          toneMapped: false,
        }),
      );
      outline.userData.finOutline = true;
      fin.add(outline);
    }

    // Place the fin: extruded shape lives in XY plane → tilt so chord aligns
    // with rocket axis (Y), span sticks outward radially.
    //  - rotate -90° about Z so x→y (chord aligns with rocket axis)
    //  - translate so fin root is just outside body radius at yBase
    fin.rotation.z = -Math.PI / 2;

    // Two nested pivots keep the two physical rotations independent:
    //   stationPivot.y — fixed roll placement around the rocket axis;
    //   hinge.x        — logged control-surface deflection about radial span.
    // Moving the translation onto the hinge keeps the fin's geometry origin at
    // its root, so it rotates around the attachment line rather than orbiting
    // around the vehicle centre.
    const stationPivot = new THREE.Group();
    stationPivot.rotation.y = angle;
    if (physicalFinSetId) {
      stationPivot.userData.physicalFinSetId = physicalFinSetId;
    }
    const hinge = new THREE.Group();
    hinge.position.set(bodyRadius, yBase, 0);
    hinge.add(fin);
    stationPivot.add(hinge);
    if (isControlSet) {
      hinge.name = controlSurfaceNodeName(i);
      hinge.userData.controlSurfaceIndex = i;
      hinge.userData.controlSurfaceUnit = "rad";
      controlNodes.push(hinge);
    }

    // J-PARTS.S3/S4 — fin/wing detail OVERLAY (not a swap). The aerodynamic
    // silhouette stays procedural (spec-owned, Rule #85); the enhancer mounts a
    // physics-neutral greeble as a CHILD of this pivot, running up the root edge
    // (x=bodyRadius, y∈[yBase−root, yBase]) so it inherits the radial rotation.
    // Tail/canard fins get a round cable conduit; mid-body CRUISE WINGS (AR-3)
    // get the flatter `wing_spar` strip suited to a wing surface. Absent part ⇒
    // no-op (byte-identical).
    // Grid fins already read as dense lattice — a root conduit would just clutter
    // them — so only the solid trapezoid fins/wings get the detail overlay.
    if (!gridFin) {
      const isWing = finSlot === "midBodyFins";
      const overlayPart = isWing ? "wing_spar" : "fin_conduit";
      tagPartSlot(hinge, {
        slot: finSlot,
        mode: "overlay",
        category: "greebles",
        partId: overlayPart,
        axialBase: yBase - root,
        axialLength: root,
        radius: 0, // keep the greeble's native cross-section (constant detail)
        localOffset: [0, -root, 0],
        materialKey: isWing ? "body" : "dark",
      });
    }
    group.add(stationPivot);
  }
  return controlNodes;
}

const _gltfLoader = new GLTFLoader();
const _modelCache = new Map<string, THREE.Group>();

/**
 * Try to load a GLB model from `/data/rocket_models/<id>/model.glb`.
 * Returns a BuiltRocket on success, `null` on 404 or load error
 * (caller falls back to procedural `buildRocket`).
 *
 * The model is auto-scaled + centered so the existing camera framing
 * (nose along +Y, origin at center) works without adjustment.
 */
export async function loadRocketModel(
  id: string,
  spec?: RocketSpec,
): Promise<BuiltRocket | null> {
  const url = `/data/rocket_models/${id}/model.glb`;
  const targetLength = spec?.ref_length_m ?? 1.0;

  const cached = _modelCache.get(id);
  if (cached) {
    const clone = cached.clone();
    return _builtFromGltfGroup(clone, id, targetLength);
  }

  try {
    // Range-GET probe (not HEAD) so a missing GLB resolves to a clean
    // procedural fallback instead of a browser `requestfailed` log or the
    // Vite SPA-fallback serving index.html (200 text/html) that the HEAD
    // path mistook for a real asset. Shared helper (Rule #23) — closes
    // MOCK_DEBT::scenarios-missing-glb-heads.
    if (!(await probeAssetExists(url))) return null;

    const gltf = await new Promise<
      import("three/examples/jsm/loaders/GLTFLoader.js").GLTF
    >((resolve, reject) => {
      _gltfLoader.load(url, resolve, undefined, reject);
    });

    const root = gltf.scene;
    _normalizeGltfScene(root, targetLength);
    _modelCache.set(id, root.clone());
    return _builtFromGltfGroup(root, id, targetLength);
  } catch {
    return null;
  }
}

/**
 * Normalize a GLTF scene so its long axis aligns with +Y and it fits a
 * unit-sized bounding box centered on the origin. The orientation lives on
 * the original `root`; callers wrap this in an outer group so the render
 * tick (which animates rotation.x/y for pitch + yaw) doesn't clobber it.
 */
function _normalizeGltfScene(root: THREE.Group, targetLength_m = 1.0): void {
  // Pass 1: detect dominant axis and rotate so the long axis becomes Y.
  const probe = new THREE.Box3().setFromObject(root);
  const probeSize = new THREE.Vector3();
  probe.getSize(probeSize);

  if (probeSize.x > probeSize.y && probeSize.x >= probeSize.z) {
    root.rotation.z = -Math.PI / 2;
  } else if (probeSize.z > probeSize.y && probeSize.z >= probeSize.x) {
    root.rotation.x = -Math.PI / 2;
  }
  root.updateMatrixWorld(true);

  // Pass 2: detect which end is the nose by sampling cross-section spread.
  if (_noseEndsAtBottom(root)) {
    root.rotation.x += Math.PI;
    root.updateMatrixWorld(true);
  }

  // Pass 3: scale so the model's Y axis matches `targetLength_m` (the real
  // ref_length_m of the rocket), then center on origin.
  const box = new THREE.Box3().setFromObject(root);
  const size = new THREE.Vector3();
  const center = new THREE.Vector3();
  box.getSize(size);
  box.getCenter(center);

  const maxDim = Math.max(size.x, size.y, size.z);
  if (maxDim === 0) return;

  const currentLen = Math.max(size.y, maxDim * 0.001);
  const scale = targetLength_m / currentLen;
  root.scale.multiplyScalar(scale);
  root.updateMatrixWorld(true);

  const box2 = new THREE.Box3().setFromObject(root);
  const center2 = new THREE.Vector3();
  box2.getCenter(center2);
  root.position.sub(center2);
}

/**
 * Sample vertices in the top 15% and bottom 15% of the model's bounding box
 * and compare their cross-section spread (max(|x|,|z|)). The narrower end is
 * the nose. Returns true when the nose currently points down (-Y).
 */
function _noseEndsAtBottom(root: THREE.Object3D): boolean {
  const box = new THREE.Box3().setFromObject(root);
  const yMin = box.min.y;
  const yMax = box.max.y;
  const height = yMax - yMin;
  if (height === 0) return false;
  const topThresh = yMax - height * 0.15;
  const bottomThresh = yMin + height * 0.15;

  let topSpread = 0;
  let bottomSpread = 0;
  let topCount = 0;
  let bottomCount = 0;
  const v = new THREE.Vector3();

  root.traverse((obj) => {
    const m = obj as THREE.Mesh;
    const geom = m.geometry as THREE.BufferGeometry | undefined;
    const pos = geom?.attributes?.position as THREE.BufferAttribute | undefined;
    if (!pos) return;
    const N = pos.count;
    const step = Math.max(1, Math.floor(N / 800));
    for (let i = 0; i < N; i += step) {
      v.fromBufferAttribute(pos, i);
      v.applyMatrix4(m.matrixWorld);
      const lateral = Math.max(Math.abs(v.x), Math.abs(v.z));
      if (v.y >= topThresh) {
        topSpread += lateral;
        topCount++;
      } else if (v.y <= bottomThresh) {
        bottomSpread += lateral;
        bottomCount++;
      }
    }
  });

  if (topCount === 0 || bottomCount === 0) return false;
  const topAvg = topSpread / topCount;
  const bottomAvg = bottomSpread / bottomCount;
  // Nose at bottom when bottom is narrower than top by a clear margin.
  return bottomAvg < topAvg * 0.7;
}

function _builtFromGltfGroup(
  inner: THREE.Group,
  id: string,
  targetLength_m = 1.0,
): BuiltRocket {
  // Wrap so the render tick can animate rotation on the outer group without
  // wiping the orientation fix applied to the inner GLTF root.
  const group = new THREE.Group();
  group.name = `rocket:${id}`;
  group.add(inner);

  const box = new THREE.Box3().setFromObject(group);
  const size = new THREE.Vector3();
  box.getSize(size);

  const totalLen = size.y || targetLength_m;
  return {
    group,
    controlSurfaces: [],
    metadata: {
      total_length_m: totalLen,
      body_length_m: totalLen * 0.7,
      nose_length_m: totalLen * 0.3,
      radius_m: Math.max(size.x, size.z) / 2 || totalLen * 0.05,
    },
  };
}

export function disposeRocket(group: THREE.Group): void {
  group.traverse((obj) => {
    const m = obj as THREE.Mesh;
    if (m.geometry) m.geometry.dispose();
    const mat = m.material;
    if (Array.isArray(mat)) mat.forEach((mm) => mm.dispose());
    else if (mat) (mat as THREE.Material).dispose();
  });
}
