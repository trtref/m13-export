import { fileURLToPath, URL } from "node:url";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
import { createNoSpaFallbackAssetMiddleware } from "./src/lib/cesium/noSpaFallbackAssets";

const cesiumBaseUrl = "/cesium";
const devPort = Number(process.env.VITE_DEV_PORT ?? 5173);
const apiProxyTarget =
  process.env.VITE_API_PROXY_TARGET ?? "http://127.0.0.1:8000";
const wsProxyTarget = process.env.VITE_WS_PROXY_TARGET ?? "ws://127.0.0.1:8000";

/**
 * Large, generated static-asset trees are read directly by Vite's public-file
 * middleware. Watching them cannot produce a useful HMR update, but it does
 * allocate one inotify watch per directory/file. The local imagery + terrain
 * cache currently contains hundreds of thousands of tiles, which can exhaust
 * Linux's watcher limit and terminate the dev server with ENOSPC.
 */
export const DEV_STATIC_WATCH_IGNORES = [
  "**/public/tiles/**",
  "**/public/cesium/**",
] as const;

/**
 * J-GAP13 — early middleware that 404s missing `/tiles|/cesium|/wasm|/data`
 * paths before the SPA HTML fallback can claim them. Existing files call
 * next() so Vite's static server still serves them.
 */
function noSpaFallbackForStaticAssets(): Plugin {
  const install = (server: {
    config: { publicDir: string };
    middlewares: {
      use: (fn: ReturnType<typeof createNoSpaFallbackAssetMiddleware>) => void;
    };
  }) => {
    server.middlewares.use(
      createNoSpaFallbackAssetMiddleware(server.config.publicDir),
    );
  };
  return {
    name: "jihad-no-spa-fallback-static-assets",
    configureServer: install,
    configurePreviewServer: install,
  };
}

// https://vitejs.dev/config/
//
// Cesium runtime assets are exposed via a symlink at
//   web/public/cesium  →  web/node_modules/cesium/Build/Cesium
// so Vite serves them directly in both dev and build (no plugin needed).
// See `web/public/cesium` and `J-R7.8.1` (BUG-01 fix) — the previous
// asset-copy setup did not serve assets reliably in dev mode,
// causing the dev server's SPA fallback to return `index.html` for
// `/cesium/*` URLs. Cesium then tried to decode HTML as JPEG and threw
// `InvalidStateError`, tearing down the mission wizard pages.
// J-GAP13 extends the same defense to `/tiles/*` (and wasm/data).
export default defineConfig({
  define: {
    // Tell Cesium where its static assets live (workers / shaders / images).
    CESIUM_BASE_URL: JSON.stringify(cesiumBaseUrl),
  },
  plugins: [vue(), noSpaFallbackForStaticAssets()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    port: devPort,
    host: "127.0.0.1",
    strictPort: true,
    watch: {
      ignored: [...DEV_STATIC_WATCH_IGNORES],
    },
    proxy: {
      // FastAPI server (Phase 4) on :8000.
      // GCS WebSocket lives at /api/gcs/ws/{id} so /api needs ws: true too.
      "/api": {
        target: apiProxyTarget,
        changeOrigin: true,
        ws: true,
      },
      "/ws": {
        target: wsProxyTarget,
        ws: true,
        changeOrigin: true,
      },
    },
  },
  build: {
    target: "es2022",
    sourcemap: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          // Heavy modules split into their own chunks (per §15.3 perf budget).
          if (id.includes("/node_modules/plotly.js-dist-min/")) return "plotly";
          if (id.includes("/node_modules/cesium/")) return "cesium";
          if (id.includes("/node_modules/three/")) return "three-vendor";
          if (
            id.includes("/node_modules/vue/") ||
            id.includes("/node_modules/vue-router/") ||
            id.includes("/node_modules/pinia/")
          ) {
            return "vue-vendor";
          }
        },
      },
    },
  },
  // WASM support: jihad_core.wasm is served from public/wasm/ as a static
  // asset (not bundled). The Emscripten-generated jihad_core.js handles its
  // own loading via fetch(). No Vite WASM plugin needed.
  optimizeDeps: {
    exclude: ["jihad_core"],
  },
  // Vitest: ignore the Playwright e2e suites (same file extension but a
  // different runner — loading them under vitest trips the dual-version
  // test.describe() guard inside Playwright).
  //
  // J-EXPERT-D1 — forks pool over threads for stronger isolation between
  // test files. Vue 3 reactivity + jsdom + heavy mounts (e.g. 64-item
  // v-for trees, 30-element matrices) under thread parallelism produced
  // flaky "Maximum recursive updates exceeded" failures that surfaced in
  // DIFFERENT files each sweep depending on which workers shared CPU
  // pressure. The forks pool gives each test file its own OS process,
  // eliminating shared microtask queue contention. Slightly slower
  // startup, fully deterministic results.
  test: {
    exclude: ["e2e/**", "node_modules/**", "dist/**"],
    pool: "forks",
    // Cap concurrent processes so heavy mounts do not starve each other.
    // Vitest 4 moved the old poolOptions.forks.maxForks setting here.
    maxWorkers: 4,
  },
});
