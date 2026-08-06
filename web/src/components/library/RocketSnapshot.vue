<script setup lang="ts">
/**
 * RocketSnapshot — renders a single frame of the rocket to a static <img>.
 *
 * Solves the WebGL context limit (~16 per page) by creating a renderer,
 * rendering one frame, capturing the canvas to a data URL, then immediately
 * disposing the WebGL context.
 *
 * Sizing model
 * ────────────
 *   • `size`            → legacy square render (width = height = size).
 *   • `width` + `height`→ non-square render; the projection's aspect
 *                         tracks the canvas so wide showcases (the
 *                         library grid uses ~1.6 : 1 panels) don't
 *                         force `object-contain` to letterbox the
 *                         image on either side.
 *   • `fillFactor`      → how much of the canvas the rocket fills
 *                         vertically. 1.0 ≈ rocket touches the top/
 *                         bottom edge; 0.39 (the historical default)
 *                         leaves ~60 % headroom — fine for the legacy
 *                         hero/spotlight cinematic but way too small
 *                         for the compact 6-per-page library cards
 *                         the operator asked for (J-LIBRARY-
 *                         PAGINATED-GRID, 2026-06-08, follow-up
 *                         "اللوحة كبيرة لكن شكل الصاروخ صغير جدا").
 *                         Library grid passes `fillFactor ≈ 0.8` for
 *                         a tight, attractive crop.
 */
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import type { RocketSpec } from "@/types/rocket";
import {
  buildRocket,
  disposeRocket,
  loadRocketModel,
} from "@/composers/buildRocket";
import { enqueueRender } from "@/lib/renderQueue";

const props = defineProps<{
  spec: RocketSpec;
  /** Legacy square size — applies to both width and height when set. */
  size?: number;
  /** Explicit width in CSS pixels (takes precedence over `size`). */
  width?: number;
  /** Explicit height in CSS pixels (takes precedence over `size`). */
  height?: number;
  /**
   * Fraction of the canvas the rocket fills vertically (0 .. 1+).
   * Defaults to 0.39 to keep the legacy hero / carousel framing
   * bit-identical. Pass a larger value (e.g. 0.8) for compact cards.
   */
  fillFactor?: number;
  /**
   * Orient the rocket horizontally (nose-right) instead of the
   * default upright (nose-up) pose. Pairs naturally with a wide
   * (> 1 : 1) canvas so the missile silhouette spans the panel
   * width instead of looking like a narrow stripe in the middle.
   * Default `false` preserves the legacy upright pose used by every
   * pre-J-LIBRARY-PAGINATED-GRID consumer.
   */
  horizontal?: boolean;
  /**
   * Live 3D mode — keeps the WebGL renderer alive, runs a continuous
   * animation loop with slow auto-rotation around the rocket's
   * vertical axis, and pauses the loop when the canvas leaves the
   * viewport (IntersectionObserver). Costs one WebGL context per
   * instance (browsers allow ~16), so reserve for surfaces that
   * benefit from real 3D presence — e.g. the rocket library cards.
   * Founding instance: J-LIBRARY-LIVE-3D (2026-06-08), operator
   * feedback «الصواريخ ممتدة افقيا على البطاقة وجامدة، اريد عروض
   * 3d احترافي لكل صاروخ» — the snapshot mode produced a static
   * PNG that read as a flat sticker; live mode gives the cards the
   * rotating-silhouette look real rocket product pages use.
   * Default `false` preserves the snapshot behaviour every existing
   * consumer relies on.
   */
  live?: boolean;
  /** Enables pointer-drag inspection in live mode. */
  interactive?: boolean;
}>();

const imgSrc = ref<string | null>(null);
const canvasHost = ref<HTMLDivElement | null>(null);

const renderWidth = computed(() => props.width ?? props.size ?? 256);
const renderHeight = computed(() => props.height ?? props.size ?? 256);

// Live-mode runtime state — kept across the component lifetime so the
// rAF loop can step the rotation without tearing the scene down.
let liveRenderer: THREE.WebGLRenderer | null = null;
let liveScene: THREE.Scene | null = null;
let liveCamera: THREE.PerspectiveCamera | null = null;
let liveGroup: THREE.Group | null = null;
let liveRoomTarget: THREE.WebGLRenderTarget | null = null;
let liveCanvas: HTMLCanvasElement | null = null;
let rafId: number | null = null;
let lastFrameMs = 0;
let isOnScreen = true;
let visibilityObserver: IntersectionObserver | null = null;
let sizeObserver: ResizeObserver | null = null;
// Cinematic state — fifth pass on J-LIBRARY-LIVE-3D, 2026-06-08.
// Operator rejection trail to date:
//   1. Model self-rotation around vertical Y → fashion show turntable
//   2. Camera full 360° orbit → fashion show turntable (visually same)
//   3. Museum sway (camera ±20° in azimuth) → still felt rotational
//   4. Multi-shot choreography + rocket breathing → "dancing"
//   5. One-axis dolly breath → "person breathing"
// Every CAMERA motion or VERTICAL-axis spin lands on a rejected
// metaphor (turntable / breathing / dance). The remaining motion
// channel: roll around the rocket's OWN long axis WHILE the rocket
// is tilted in flight pose. This is what missiles physically do in
// flight (slow roll for course correction) — visually it sweeps the
// fins through a CONE in world space (not a flat circle like
// vertical-axis spin), so it doesn't trigger the turntable
// association, and the camera stays dead-still so no breathing.
//
// Structure: tiltGroup (static rotation.x = pitch, rotation.y = yaw)
//            └── rollGroup (animated rotation.y → roll around local Y)
//                └── rocketModel (the actual GLB / built mesh)
// rollGroup's local Y axis IS the rocket's long axis after the tilt,
// so animating rollGroup.rotation.y rolls the missile around its
// length — exactly the in-flight pose Lockheed promotional clips
// show with hold-still wide shots.
let liveHalfH = 0;
let liveBaseDistance = 0;
let liveTimeline = 0; // accumulated seconds (resume-safe across pauses)
let liveRollGroup: THREE.Group | null = null; // inner group rolling around long axis
let liveYawOffset = 0;
let livePitchOffset = 0;
let activePointerId: number | null = null;
let lastPointerX = 0;
let lastPointerY = 0;
// Rocket pose — fixed at startup, never changes for the lifetime.
const ROCKET_PITCH = -Math.PI / 7.2; // -25° forward (missile in climb)
const ROCKET_YAW = Math.PI / 9; // 20° yaw so fins aren't camera-symmetric
const ROCKET_INITIAL_ROLL = Math.PI / 10; // fixed first frame for uniform card framing
const ROCKET_ROLL_SPEED = 0.18; // rad/s ≈ 10 °/s — full roll every ~35 s, slow
// enough to feel like missile course correction
// (not a turntable spin) but visible enough
// that the card doesn't look static.
// Camera — fixed 3/4 hero, NEVER moves.
const CAMERA_AZIMUTH = Math.PI / 3; // 60° from +Z (classic 3/4 hero)
const CAMERA_ELEV_FRAC = 0.22; // 22 % of halfH above origin
const CAMERA_LOOKAT_Y_FRAC = 0.05; // aim slightly above origin (nozzle weight)

function setupScene(
  opts: {
    preserveDrawingBuffer?: boolean;
    width?: number;
    height?: number;
  } = {},
) {
  const w = opts.width ?? renderWidth.value;
  const h = opts.height ?? renderHeight.value;
  // Honour the display's pixel ratio so live cards stay crisp on
  // retina screens (the original 320 × 240 backing store was sampled
  // up to ~620 × 460 device pixels on 2× displays, which the operator
  // saw as «جودة الصواريخ ضعيفة جدا في البطايق» — J-LIBRARY-LIVE-3D
  // follow-up, 2026-06-08). Cap at 2× so 3× phones don't push the
  // GPU into double-the-work-for-no-visible-gain territory.
  const dpr = Math.min(
    typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1,
    2,
  );
  // `preserveDrawingBuffer: true` is required for snapshot mode
  // (`renderer.domElement.toDataURL(...)` reads back the framebuffer
  // after rendering). Live mode never reads back, so disabling the
  // flag lets the browser composite frames without an extra copy —
  // ~10-15 % cheaper per frame on Chromium-class browsers.
  const preserveDrawingBuffer = opts.preserveDrawingBuffer ?? true;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(28, w / h, 0.05, 100);

  let renderer: THREE.WebGLRenderer | null = null;
  try {
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      preserveDrawingBuffer,
    });
  } catch {
    return null;
  }

  renderer.setClearColor(0x000000, 0);
  renderer.setPixelRatio(dpr);
  renderer.setSize(w, h, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;

  const pmrem = new THREE.PMREMGenerator(renderer);
  const roomTarget = pmrem.fromScene(new RoomEnvironment(), 0.04);
  scene.environment = roomTarget.texture;
  pmrem.dispose();

  scene.add(new THREE.AmbientLight(0xffffff, 0.6));
  const key = new THREE.DirectionalLight(0xffffff, 1.8);
  key.position.set(3, 4, 5);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0xb0c4de, 0.8);
  fill.position.set(-3, 2, 3);
  scene.add(fill);
  const rim = new THREE.DirectionalLight(0x4fb8d6, 0.6);
  rim.position.set(-2, -1, -3);
  scene.add(rim);

  return { scene, camera, renderer, roomTarget };
}

function captureAndDispose(
  ctx: NonNullable<ReturnType<typeof setupScene>>,
  group: THREE.Group,
) {
  const { scene, camera, renderer, roomTarget } = ctx;
  const vfovRad = (camera.fov * Math.PI) / 180;
  const box = new THREE.Box3().setFromObject(group);
  const size = new THREE.Vector3();
  box.getSize(size);
  const halfH = Math.max(size.x, size.y, size.z) / 2;
  // `fillFactor` is the canvas-fraction the rocket's long axis
  // should occupy. Larger value ⇒ closer camera ⇒ bigger rocket
  // in the captured PNG. The legacy default (0.39) keeps the
  // cinematic hero / spotlight framing identical.
  //
  // Aspect-aware framing (J-LIBRARY-PAGINATED-GRID follow-up,
  // 2026-06-08): for the `horizontal` pose, the rocket's long axis
  // lies along the canvas's WIDTH instead of its height. The naive
  // formula `halfH / tan(fov/2) / fillFactor` keeps fitting the
  // rocket into the canvas's vertical extent, which means on a 2.4 : 1
  // wide canvas the missile silhouette only fills ~37 % of the panel
  // width (the regression the operator caught with: «اللوحة كبيرة
  // لكن شكل الصاروخ صغير جدا فيها»). The aspect correction divides
  // the distance by the canvas aspect when horizontal, so
  // `fillFactor = 0.9` on a 2.4 : 1 canvas places the camera close
  // enough that the rocket fills ~90 % of the canvas WIDTH instead
  // of 90 % of the canvas HEIGHT.
  const fillFactor = props.fillFactor ?? 0.39;
  const canvasAspect = renderWidth.value / renderHeight.value;
  const orientationAspect = props.horizontal ? canvasAspect : 1;
  const distance =
    halfH / Math.tan(vfovRad / 2) / fillFactor / orientationAspect;
  camera.position.set(0, 0.05, Math.max(2.0, distance));
  camera.lookAt(0, 0, 0);

  if (props.horizontal) {
    // Lay the rocket on its side with the nose pointing physical
    // RIGHT (positive X). The shading still benefits from a slight
    // yaw + pitch so the silhouette doesn't render as a flat
    // profile cut-out — the operator gets a 3D missile, just laid
    // horizontally to match the wide showcase panel.
    group.rotation.set(0.05, 0.08, -Math.PI / 2);
  } else {
    group.rotation.y = Math.PI * 0.15;
    group.rotation.x = 0.05;
  }
  scene.add(group);

  renderer.render(scene, camera);
  imgSrc.value = renderer.domElement.toDataURL("image/png");

  disposeRocket(group);
  roomTarget.texture.dispose();
  renderer.dispose();
  renderer.forceContextLoss();
}

async function renderSnapshot(spec: RocketSpec) {
  const ctx = setupScene();
  if (!ctx) return;

  const glb = await loadRocketModel(spec.id, spec);
  if (glb) {
    captureAndDispose(ctx, glb.group);
  } else {
    const built = buildRocket(spec);
    captureAndDispose(ctx, built.group);
  }
}

/**
 * Live mode: build the scene once, mount the live canvas into the
 * `canvasHost` slot, and step a slow auto-rotation in a rAF loop.
 * IntersectionObserver pauses the loop when the canvas leaves the
 * viewport (typical for off-page pagination cards) so the 6 live
 * cards on screen don't keep eating GPU time when the operator
 * navigates away.
 */
async function startLive(spec: RocketSpec) {
  teardownLive();

  // Wait one tick so the host element has a measurable size (the
  // showcase parent only resolves to its `flex-1` width after the
  // first layout pass).
  await nextTick();
  const host = canvasHost.value;
  if (!host) return;

  // Measure the host's CSS size and use IT (not the props) as the
  // render resolution. Combined with `setPixelRatio(dpr)` this makes
  // the renderer draw at exactly `host_css_size × dpr` = the device
  // pixel count, so there is ZERO browser upscale on display — every
  // backing pixel maps 1 : 1 to a physical pixel. Falls back to the
  // legacy `props.width × props.height` if measurement fails (initial
  // layout race) and the ResizeObserver below corrects it as soon as
  // the host gets a real size. This is the fix the operator's «جودة
  // الصواريخ ضعيفة جدا» follow-up needs — previous attempts at fixed
  // 320 × 240 / 480 × 360 backing stores still got browser-scaled on
  // top of the showcase's actual ~310 CSS pixels because the canvas
  // had a hard-coded resolution that didn't match the device.
  const hostW = host.clientWidth || renderWidth.value;
  const hostH = host.clientHeight || renderHeight.value;
  const ctx = setupScene({
    preserveDrawingBuffer: false,
    width: hostW,
    height: hostH,
  });
  if (!ctx) return;

  const glb = await loadRocketModel(spec.id, spec);
  const rocketModel = glb ? glb.group : buildRocket(spec).group;

  // Build the tilt → roll → rocketModel hierarchy:
  //   tiltGroup orients the rocket in world space (static pose).
  //   rollGroup spins around its local Y, which AFTER the tilt is
  //     the rocket's own long axis — animating rollGroup.rotation.y
  //     rolls the missile around its length, NOT around world-Y.
  const rollGroup = new THREE.Group();
  rollGroup.add(rocketModel);
  // Uniform initial roll keeps every library card framed the same way
  // on first paint; the slow live roll below still prevents the panel
  // from reading as a static sticker.
  rollGroup.rotation.y = ROCKET_INITIAL_ROLL;

  const tiltGroup = new THREE.Group();
  tiltGroup.rotation.x = ROCKET_PITCH;
  tiltGroup.rotation.y = ROCKET_YAW;
  tiltGroup.add(rollGroup);
  tiltGroup.updateMatrixWorld(true);

  const { scene, camera, renderer, roomTarget } = ctx;
  const vfovRad = (camera.fov * Math.PI) / 180;
  // Box on the full tilt assembly — the roll inside slightly varies
  // the lateral box dimension as fins sweep, but the dominant axis
  // (rocket length) is roll-invariant so this captures the framing
  // halfH accurately for the whole loop.
  const box = new THREE.Box3().setFromObject(tiltGroup);
  const size = new THREE.Vector3();
  box.getSize(size);
  const halfH = Math.max(size.x, size.y, size.z) / 2;
  const fillFactor = props.fillFactor ?? 0.7;
  const distance = halfH / Math.tan(vfovRad / 2) / fillFactor;
  liveHalfH = halfH;
  liveBaseDistance = Math.max(2.0, distance);
  liveTimeline = 0; // reset per card; the roll uses rollGroup.rotation.y directly
  liveYawOffset = 0;
  livePitchOffset = 0;
  // STATIC camera at the 3/4 hero pose. Set once, never moves. The
  // entire scene motion now lives in rollGroup.rotation.y inside the
  // tilted assembly.
  camera.position.set(
    Math.sin(CAMERA_AZIMUTH) * liveBaseDistance,
    liveHalfH * CAMERA_ELEV_FRAC,
    Math.cos(CAMERA_AZIMUTH) * liveBaseDistance,
  );
  camera.lookAt(0, liveHalfH * CAMERA_LOOKAT_Y_FRAC, 0);
  scene.add(tiltGroup);

  liveRenderer = renderer;
  liveScene = scene;
  liveCamera = camera;
  // `liveGroup` points to the OUTER tilt group so scene.remove()
  // works in teardown, and so disposeRocket() traverses the whole
  // structure (groups have no geometry to dispose; only the rocket
  // meshes inside `rocketModel` do).
  liveGroup = tiltGroup;
  liveRollGroup = rollGroup;
  liveRoomTarget = roomTarget;
  liveCanvas = renderer.domElement;

  // Style the canvas to fill its host. CSS dimensions stay at 100 %
  // so the canvas tracks the host even if our render-resolution
  // measurement was off by a pixel — the backing store stays at the
  // device pixel count via the ResizeObserver below.
  liveCanvas.style.display = "block";
  liveCanvas.style.width = "100%";
  liveCanvas.style.height = "100%";
  liveCanvas.style.pointerEvents = props.interactive ? "auto" : "none";
  host.appendChild(liveCanvas);

  // Render one frame immediately so the card has content even
  // before the rAF loop kicks in (first paint = instant).
  renderer.render(scene, camera);

  installVisibilityObserver();
  installSizeObserver(host);
  startLoop();
}

function installSizeObserver(host: HTMLDivElement) {
  if (typeof ResizeObserver === "undefined") return;
  sizeObserver?.disconnect();
  sizeObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const cr = entry.contentRect;
      if (cr.width <= 0 || cr.height <= 0) continue;
      if (!liveRenderer || !liveCamera) continue;
      // Re-render at the new device resolution. `setPixelRatio` is
      // already configured inside `setupScene`; `setSize(w, h, false)`
      // multiplies through it so the backing store matches device
      // pixels exactly.
      liveRenderer.setSize(cr.width, cr.height, false);
      liveCamera.aspect = cr.width / cr.height;
      liveCamera.updateProjectionMatrix();
      // Force a fresh frame so the resize is visible immediately
      // even when the rAF loop is paused (off-screen → on-screen).
      if (liveScene) {
        liveRenderer.render(liveScene, liveCamera);
      }
    }
  });
  sizeObserver.observe(host);
}

function startLoop() {
  if (rafId !== null) return;
  lastFrameMs = performance.now();
  const step = (now: number) => {
    rafId = null;
    if (
      !isOnScreen ||
      !liveRenderer ||
      !liveScene ||
      !liveCamera ||
      !liveRollGroup
    ) {
      return;
    }
    const dt = Math.min(0.1, (now - lastFrameMs) / 1000);
    lastFrameMs = now;
    // ONE motion in the entire scene: roll the rocket around its
    // own long axis (= rollGroup's local Y after the static parent
    // tilt). Camera is fixed; no dolly, no orbit, no breathing.
    // The cone the fins sweep through reads as a missile rolling
    // in flight, NOT as a model on a turntable, BECAUSE the rocket
    // is tilted — the world-space rotation axis is oblique, not
    // vertical.
    liveTimeline += dt;
    liveRollGroup.rotation.y += dt * ROCKET_ROLL_SPEED;
    liveRenderer.render(liveScene, liveCamera);
    rafId = requestAnimationFrame(step);
  };
  rafId = requestAnimationFrame(step);
}

function renderLiveFrame(): void {
  if (!liveRenderer || !liveScene || !liveCamera) return;
  liveRenderer.render(liveScene, liveCamera);
}

function applyInspectionPose(): void {
  if (!liveGroup) return;
  liveGroup.rotation.x = ROCKET_PITCH + livePitchOffset;
  liveGroup.rotation.y = ROCKET_YAW + liveYawOffset;
  renderLiveFrame();
}

function pointerEventTarget(event: PointerEvent): HTMLElement | null {
  return event.currentTarget instanceof HTMLElement
    ? event.currentTarget
    : null;
}

function onPointerDown(event: PointerEvent): void {
  if (!props.live || !props.interactive) return;
  activePointerId = event.pointerId;
  lastPointerX = event.clientX;
  lastPointerY = event.clientY;
  pointerEventTarget(event)?.setPointerCapture?.(event.pointerId);
}

function onPointerMove(event: PointerEvent): void {
  if (activePointerId !== event.pointerId) return;
  const dx_px = event.clientX - lastPointerX;
  const dy_px = event.clientY - lastPointerY;
  lastPointerX = event.clientX;
  lastPointerY = event.clientY;
  liveYawOffset += dx_px * 0.008;
  livePitchOffset = Math.max(-0.32, Math.min(0.26, livePitchOffset + dy_px * 0.004));
  applyInspectionPose();
}

function onPointerUp(event: PointerEvent): void {
  if (activePointerId !== event.pointerId) return;
  pointerEventTarget(event)?.releasePointerCapture?.(event.pointerId);
  activePointerId = null;
}

function installVisibilityObserver() {
  if (!canvasHost.value || typeof IntersectionObserver === "undefined") return;
  visibilityObserver?.disconnect();
  visibilityObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const wasOnScreen = isOnScreen;
        isOnScreen = entry.isIntersecting;
        if (isOnScreen && !wasOnScreen) {
          // Reset the frame clock so dt doesn't jump after a long
          // pause (would otherwise spin the rocket many radians on
          // resume).
          lastFrameMs = performance.now();
          startLoop();
        }
      }
    },
    { threshold: 0.05 },
  );
  visibilityObserver.observe(canvasHost.value);
}

function teardownLive() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  visibilityObserver?.disconnect();
  visibilityObserver = null;
  sizeObserver?.disconnect();
  sizeObserver = null;
  liveRollGroup = null;
  activePointerId = null;
  if (liveGroup) {
    disposeRocket(liveGroup);
    liveGroup = null;
  }
  if (liveRoomTarget) {
    liveRoomTarget.texture.dispose();
    liveRoomTarget = null;
  }
  if (liveRenderer) {
    liveRenderer.dispose();
    liveRenderer.forceContextLoss();
    liveRenderer = null;
  }
  if (liveCanvas && liveCanvas.parentElement) {
    liveCanvas.parentElement.removeChild(liveCanvas);
  }
  liveCanvas = null;
  liveScene = null;
  liveCamera = null;
}

function mount(spec: RocketSpec) {
  if (props.live) {
    enqueueRender(() => startLive(spec));
  } else {
    enqueueRender(() => renderSnapshot(spec));
  }
}

onMounted(() => mount(props.spec));

watch(
  () => props.spec,
  (next) => {
    if (next) mount(next);
  },
);

onBeforeUnmount(teardownLive);
</script>

<template>
  <!--
    Live mode — canvas is attached imperatively in `startLive` so
    the renderer owns the DOM element directly (avoids a stale
    `<canvas>` from a previous prop change rendering an old scene).
  -->
  <div
    v-if="live"
    ref="canvasHost"
    class="h-full w-full"
    :class="interactive ? 'cursor-grab touch-none active:cursor-grabbing' : ''"
    :aria-label="spec.name"
    @pointerdown="onPointerDown"
    @pointermove="onPointerMove"
    @pointerup="onPointerUp"
    @pointercancel="onPointerUp"
  />
  <img
    v-else-if="imgSrc"
    :src="imgSrc"
    :alt="spec.name"
    class="h-full w-full object-contain"
    loading="lazy"
  >
  <div
    v-else
    class="grid h-full place-items-center text-2xs text-text-muted"
  >
    rendering…
  </div>
</template>
