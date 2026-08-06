import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import viteConfig, { DEV_STATIC_WATCH_IGNORES } from "../../../../vite.config";

describe("Vite generated-static-asset watcher policy", () => {
  it("keeps bulk tile and Cesium trees out of the dev-server watcher", () => {
    expect(DEV_STATIC_WATCH_IGNORES).toEqual([
      "**/public/tiles/**",
      "**/public/cesium/**",
    ]);

    const config = viteConfig as {
      server?: { watch?: { ignored?: string[] } };
    };
    expect(config.server?.watch?.ignored).toEqual([
      ...DEV_STATIC_WATCH_IGNORES,
    ]);
  });

  it("keeps the same bulk trees out of the workspace editor watcher", () => {
    const settings = JSON.parse(
      readFileSync(resolve(process.cwd(), "../.vscode/settings.json"), "utf-8"),
    ) as { "files.watcherExclude"?: Record<string, boolean> };

    expect(settings["files.watcherExclude"]).toMatchObject({
      "**/web/public/tiles/**": true,
      "**/web/public/cesium/**": true,
    });
  });
});
