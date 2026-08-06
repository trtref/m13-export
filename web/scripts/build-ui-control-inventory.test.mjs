import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const WEB_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);
const REPO_ROOT = path.resolve(WEB_ROOT, "..");
const BUILDER = path.join(REPO_ROOT, "tools", "build_ui_control_inventory.mjs");

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ui-control-inventory-"));
  const sourceRoot = path.join(root, "web", "src");
  fs.mkdirSync(sourceRoot, { recursive: true });
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return { root, sourceRoot };
}

function write(root, relative, content) {
  const target = path.join(root, relative);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, content, "utf8");
  return target;
}

function build(sourceRoot) {
  const output = execFileSync(
    process.execPath,
    [BUILDER, "--json", "--repo-root", REPO_ROOT, "--source-root", sourceRoot],
    { cwd: REPO_ROOT, encoding: "utf8" },
  );
  return JSON.parse(output);
}

test("discovers disclosure, named v-model, pointer events, and ancestor v-for", (t) => {
  const { sourceRoot } = fixture(t);
  write(
    sourceRoot,
    "Panel.vue",
    `<template>
  <details>
    <summary data-action="advanced">Advanced</summary>
    <input type="number" v-model:collapsed="settings.limit" />
    <div @wheel="zoom">Zoom</div>
    <GainField v-for="axis in axes" v-model="axis.gain" />
  </details>
</template>
<script setup>const ignored = '<button />'</script>
`,
  );
  const document = build(sourceRoot);
  assert.equal(document.issues.length, 0);
  assert.deepEqual(
    new Set(document.definitions.map((item) => item.kind)),
    new Set([
      "disclosure_toggle",
      "numeric_field",
      "pointer_surface",
      "component_binding",
    ]),
  );
  const namedModel = document.definitions.find(
    (item) => item.kind === "numeric_field",
  );
  assert.deepEqual(namedModel.models, [
    { argument: "collapsed", expression: "settings.limit", modifiers: [] },
  ]);
  assert.equal(namedModel.line, 4);
  const family = document.instances.find(
    (item) => item.kind === "component_binding",
  );
  assert.equal(family.dynamic_family, true);
  assert.match(family.dynamic_contexts[0].expression, /axis in axes/);
});

test("expands a reused component into distinct routed instances", (t) => {
  const { sourceRoot } = fixture(t);
  write(
    sourceRoot,
    "components/SharedControl.vue",
    `<template><button data-action="commit">Commit</button></template>\n`,
  );
  for (const name of ["OneView", "TwoView"]) {
    write(
      sourceRoot,
      `views/${name}.vue`,
      `<template><SharedControl /></template>\n<script setup>\nimport SharedControl from '../components/SharedControl.vue'\n</script>\n`,
    );
  }
  write(
    sourceRoot,
    "router/index.ts",
    `const views = [() => import('../views/OneView.vue'), () => import('../views/TwoView.vue')]\n`,
  );
  const document = build(sourceRoot);
  const sharedButtons = document.instances.filter(
    (item) =>
      item.source === "web/src/components/SharedControl.vue" &&
      item.kind === "button",
  );
  assert.equal(sharedButtons.length, 2);
  assert.equal(new Set(sharedButtons.map((item) => item.id)).size, 2);
  assert.deepEqual(
    new Set(sharedButtons.map((item) => item.route_context)),
    new Set(["web/src/views/OneView.vue", "web/src/views/TwoView.vue"]),
  );
});

test("keeps definition and instance identities stable when lines move", (t) => {
  const { sourceRoot } = fixture(t);
  const target = write(
    sourceRoot,
    "Panel.vue",
    `<template>\n<input type="number" v-model="massKg" />\n</template>\n`,
  );
  const before = build(sourceRoot);
  fs.writeFileSync(
    target,
    `<script setup>\n\nconst note = 'line movement'\n</script>\n\n<template>\n<input type="number" v-model="massKg" />\n</template>\n`,
    "utf8",
  );
  const after = build(sourceRoot);
  assert.equal(before.definitions[0].id, after.definitions[0].id);
  assert.equal(before.instances[0].id, after.instances[0].id);
  assert.notEqual(before.instances[0].line, after.instances[0].line);
});

test("propagates a component-use v-for to the child native control", (t) => {
  const { sourceRoot } = fixture(t);
  write(
    sourceRoot,
    "components/SharedControl.vue",
    `<template><button @click="commit">Commit</button></template>\n`,
  );
  write(
    sourceRoot,
    "views/ParentView.vue",
    `<template><SharedControl v-for="item in items" :key="item.id" /></template>\n<script setup>\nimport SharedControl from '../components/SharedControl.vue'\n</script>\n`,
  );
  write(
    sourceRoot,
    "router/index.ts",
    `import ParentView from '../views/ParentView.vue'\n`,
  );
  const document = build(sourceRoot);
  const child = document.instances.find(
    (item) =>
      item.source === "web/src/components/SharedControl.vue" &&
      item.kind === "button",
  );
  assert.ok(child);
  assert.equal(child.dynamic_family, true);
  assert.ok(
    child.dynamic_contexts.some((context) =>
      /item in items/.test(context.expression),
    ),
  );
});

test("check mode rejects a stale generated inventory", (t) => {
  const { root, sourceRoot } = fixture(t);
  const target = write(
    sourceRoot,
    "Panel.vue",
    `<template><button>Run</button></template>\n`,
  );
  const output = path.join(root, "inventory.yaml");
  execFileSync(
    process.execPath,
    [
      BUILDER,
      "--write",
      "--repo-root",
      REPO_ROOT,
      "--source-root",
      sourceRoot,
      "--output",
      output,
    ],
    { cwd: REPO_ROOT, encoding: "utf8" },
  );
  const fresh = spawnSync(
    process.execPath,
    [
      BUILDER,
      "--check",
      "--repo-root",
      REPO_ROOT,
      "--source-root",
      sourceRoot,
      "--output",
      output,
    ],
    { cwd: REPO_ROOT, encoding: "utf8" },
  );
  assert.equal(fresh.status, 0, fresh.stderr);

  fs.writeFileSync(
    target,
    `<template><button>Run</button><button>Stop</button></template>\n`,
    "utf8",
  );
  const stale = spawnSync(
    process.execPath,
    [
      BUILDER,
      "--check",
      "--repo-root",
      REPO_ROOT,
      "--source-root",
      sourceRoot,
      "--output",
      output,
    ],
    { cwd: REPO_ROOT, encoding: "utf8" },
  );
  assert.equal(stale.status, 1);
  assert.match(stale.stderr, /inventory is stale/);
});
