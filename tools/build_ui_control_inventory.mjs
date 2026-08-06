#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
/**
 * Build the authoritative Vue UI-control inventory from the compiler AST.
 *
 * The inventory has two deliberately separate layers:
 *   1. native DOM control/event definitions;
 *   2. custom-component bindings (v-model / emitted events / control-like
 *      component use sites), because the parent binding owns the semantic
 *      effect even when the child owns the final DOM button or input.
 *
 * Every definition is expanded through the static Vue component graph from
 * router-referenced view roots.  A v-for on any ancestor or component use
 * site is carried into the resulting instance, so one source family cannot
 * masquerade as a scalar control.  Unreachable definitions remain visible as
 * fail-loud inventory entries instead of disappearing from the count.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const SCRIPT_PATH = fileURLToPath(import.meta.url);
const DEFAULT_REPO_ROOT = path.resolve(path.dirname(SCRIPT_PATH), "..");

function parseArgs(argv) {
  const args = {
    mode: "report",
    repoRoot: DEFAULT_REPO_ROOT,
    sourceRoot: null,
    output: null,
    json: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--write" || arg === "--check" || arg === "--report") {
      args.mode = arg.slice(2);
    } else if (arg === "--json") {
      args.json = true;
    } else if (arg === "--repo-root") {
      args.repoRoot = path.resolve(argv[++index]);
    } else if (arg === "--source-root") {
      args.sourceRoot = path.resolve(argv[++index]);
    } else if (arg === "--output") {
      args.output = path.resolve(argv[++index]);
    } else if (arg === "--help" || arg === "-h") {
      process.stdout.write(
        "usage: build_ui_control_inventory.mjs [--report|--write|--check] " +
          "[--json] [--repo-root PATH] [--source-root PATH] [--output PATH]\n",
      );
      process.exit(0);
    } else {
      throw new Error(`unknown argument: ${arg}`);
    }
  }
  args.sourceRoot ??= path.join(args.repoRoot, "web", "src");
  args.output ??= path.join(
    args.repoRoot,
    "docs",
    "system",
    "UI_CONTROL_INVENTORY.generated.yaml",
  );
  return args;
}

function loadDependencies(repoRoot) {
  const requireFromWeb = createRequire(
    path.join(repoRoot, "web", "package.json"),
  );
  try {
    return {
      parseSfc: requireFromWeb("@vue/compiler-sfc").parse,
      ts: requireFromWeb("typescript"),
      yaml: requireFromWeb("js-yaml"),
    };
  } catch (error) {
    throw new Error(
      `Vue inventory dependencies are unavailable. Run npm ci in web/. (${error.message})`,
    );
  }
}

function sha256(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

function stableValue(value) {
  if (Array.isArray(value)) return value.map(stableValue);
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.keys(value)
        .sort()
        .map((key) => [key, stableValue(value[key])]),
    );
  }
  return value;
}

function stableJson(value) {
  return JSON.stringify(stableValue(value));
}

function slug(value, fallback = "control") {
  const normalized = String(value)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return (normalized || fallback).slice(0, 96);
}

function normalizeComponentName(value) {
  return String(value)
    .replace(/[^A-Za-z0-9]/g, "")
    .toLowerCase();
}

function walkFiles(root) {
  const files = [];
  function visit(directory) {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      if (
        entry.isDirectory() &&
        ["__tests__", "test", "tests", "node_modules"].includes(entry.name)
      ) {
        continue;
      }
      const absolute = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        visit(absolute);
      } else if (
        entry.name.endsWith(".vue") &&
        !entry.name.endsWith(".spec.vue") &&
        !entry.name.endsWith(".test.vue")
      ) {
        files.push(absolute);
      }
    }
  }
  if (!fs.existsSync(root) || !fs.statSync(root).isDirectory()) {
    throw new Error(`Vue source root does not exist: ${root}`);
  }
  visit(root);
  return files.sort();
}

function sourceLabel(sourceRoot, absolute) {
  return `web/src/${path.relative(sourceRoot, absolute).split(path.sep).join("/")}`;
}

function resolveVueModule(sourceRoot, importer, moduleName) {
  let candidate;
  if (moduleName.startsWith("@/")) {
    candidate = path.join(sourceRoot, moduleName.slice(2));
  } else if (moduleName.startsWith(".")) {
    candidate = path.resolve(path.dirname(importer), moduleName);
  } else {
    return null;
  }
  const candidates = [candidate];
  if (!path.extname(candidate)) {
    candidates.push(`${candidate}.vue`, path.join(candidate, "index.vue"));
  }
  for (const value of candidates) {
    if (
      value.endsWith(".vue") &&
      fs.existsSync(value) &&
      fs.statSync(value).isFile()
    ) {
      return path.resolve(value);
    }
  }
  return null;
}

function parseVueImports(ts, sourceRoot, importer, scriptText) {
  const imports = new Map();
  const allVueTargets = new Map();
  if (!scriptText.trim()) return { imports, allVueTargets };
  const ast = ts.createSourceFile(
    importer,
    scriptText,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  );

  function register(localName, moduleName) {
    const resolved = resolveVueModule(sourceRoot, importer, moduleName);
    if (!resolved || !localName) return;
    imports.set(normalizeComponentName(localName), resolved);
    allVueTargets.set(localName, resolved);
  }

  for (const statement of ast.statements) {
    if (
      !ts.isImportDeclaration(statement) ||
      !ts.isStringLiteral(statement.moduleSpecifier)
    ) {
      continue;
    }
    const moduleName = statement.moduleSpecifier.text;
    const clause = statement.importClause;
    if (!clause) continue;
    if (clause.name) register(clause.name.text, moduleName);
    const bindings = clause.namedBindings;
    if (bindings && ts.isNamedImports(bindings)) {
      for (const element of bindings.elements)
        register(element.name.text, moduleName);
    }
  }

  function visit(node) {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.initializer
    ) {
      let moduleName = null;
      function findDynamicImport(inner) {
        if (
          ts.isCallExpression(inner) &&
          inner.expression.kind === ts.SyntaxKind.ImportKeyword &&
          inner.arguments.length === 1 &&
          ts.isStringLiteral(inner.arguments[0])
        ) {
          moduleName = inner.arguments[0].text;
          return;
        }
        ts.forEachChild(inner, findDynamicImport);
      }
      findDynamicImport(node.initializer);
      if (moduleName) register(node.name.text, moduleName);
    }
    ts.forEachChild(node, visit);
  }
  visit(ast);
  return { imports, allVueTargets };
}

function directiveArgument(prop) {
  return prop.arg && typeof prop.arg.content === "string"
    ? prop.arg.content
    : "";
}

function templateProps(node) {
  const attrs = new Map();
  const events = [];
  const models = [];
  const loops = [];
  for (const prop of node.props ?? []) {
    if (prop.type === 6) {
      attrs.set(prop.name.toLowerCase(), prop.value?.content ?? "");
      continue;
    }
    if (prop.type !== 7) continue;
    const arg = directiveArgument(prop);
    const expression = prop.exp?.content ?? "";
    const modifiers = [...(prop.modifiers ?? [])].map(String).sort();
    if (prop.name === "on") {
      events.push({ name: arg || "dynamic", expression, modifiers });
    } else if (prop.name === "model") {
      models.push({ argument: arg || "modelValue", expression, modifiers });
    } else if (prop.name === "for") {
      loops.push({ expression });
    } else if (prop.name === "bind") {
      attrs.set(`:${arg || "dynamic"}`, expression);
    } else {
      attrs.set(`v-${prop.name}${arg ? `:${arg}` : ""}`, expression);
    }
  }
  events.sort((a, b) => stableJson(a).localeCompare(stableJson(b)));
  models.sort((a, b) => stableJson(a).localeCompare(stableJson(b)));
  return { attrs, events, models, loops };
}

const ROLE_KINDS = new Map([
  ["button", "button"],
  ["checkbox", "checkbox"],
  ["radio", "radio"],
  ["switch", "switch"],
  ["slider", "slider"],
  ["spinbutton", "numeric_field"],
  ["combobox", "select"],
  ["textbox", "text_field"],
  ["menuitem", "menu_item"],
  ["tab", "tab"],
]);

const CUSTOM_CONTROL_SUFFIXES = [
  "button",
  "input",
  "select",
  "slider",
  "switch",
  "toggle",
  "checkbox",
  "radio",
  "picker",
  "control",
  "field",
  "gate",
  "scrubber",
];

function isCustomElement(node) {
  return (
    node.tagType === 1 && !["component", "slot", "template"].includes(node.tag)
  );
}

function classifyNode(node, parsed) {
  const tag = node.tag.toLowerCase();
  const role = (parsed.attrs.get("role") ?? "").toLowerCase();
  if (ROLE_KINDS.has(role))
    return { kind: ROLE_KINDS.get(role), layer: "native_control" };
  if (tag === "summary")
    return { kind: "disclosure_toggle", layer: "native_control" };
  if (tag === "button") return { kind: "button", layer: "native_control" };
  if (tag === "input") {
    const type = (parsed.attrs.get("type") ?? "text").toLowerCase();
    if (type === "hidden") return null;
    const kind =
      {
        range: "slider",
        checkbox: "checkbox",
        radio: "radio",
        number: "numeric_field",
        file: "file_input",
        submit: "button",
        reset: "button",
        button: "button",
        color: "color_input",
        date: "date_input",
        "datetime-local": "date_input",
      }[type] ?? "text_field";
    return { kind, layer: "native_control" };
  }
  if (tag === "select") return { kind: "select", layer: "native_control" };
  if (tag === "textarea")
    return { kind: "text_field", layer: "native_control" };
  if (tag === "a" && (parsed.attrs.has("href") || parsed.attrs.has(":href"))) {
    return { kind: "link", layer: "native_control" };
  }
  if (["routerlink", "router-link", "nuxtlink", "nuxt-link"].includes(tag)) {
    return { kind: "link", layer: "component_binding" };
  }
  if (
    tag === "form" &&
    parsed.events.some((event) => event.name === "submit")
  ) {
    return { kind: "form_action", layer: "native_event_binding" };
  }
  if (isCustomElement(node)) {
    const looksLikeControl = CUSTOM_CONTROL_SUFFIXES.some((suffix) =>
      tag.endsWith(suffix),
    );
    if (parsed.models.length || parsed.events.length || looksLikeControl) {
      return { kind: "component_binding", layer: "component_binding" };
    }
    return null;
  }
  const tabindex = parsed.attrs.get("tabindex");
  const keyboardReachable = tabindex !== undefined && Number(tabindex) >= 0;
  const contentEditable = parsed.attrs.has("contenteditable");
  const draggable = parsed.attrs.get("draggable") === "true";
  if (
    parsed.events.length ||
    parsed.models.length ||
    keyboardReachable ||
    contentEditable ||
    draggable
  ) {
    const eventNames = new Set(parsed.events.map((event) => event.name));
    let kind = "event_surface";
    if (
      [...eventNames].some(
        (name) =>
          name.startsWith("pointer") ||
          name.startsWith("mouse") ||
          name === "wheel",
      )
    ) {
      kind = "pointer_surface";
    } else if ([...eventNames].some((name) => name.startsWith("key"))) {
      kind = "keyboard_surface";
    }
    return { kind, layer: "native_event_binding" };
  }
  return null;
}

function selectorFor(node, parsed) {
  for (const name of [
    "data-control-id",
    "data-field",
    "data-action",
    "data-testid",
    "id",
    "name",
  ]) {
    const value = parsed.attrs.get(name);
    if (value) return { name, value };
  }
  for (const model of parsed.models) {
    if (model.expression)
      return { name: `v-model:${model.argument}`, value: model.expression };
  }
  for (const event of parsed.events) {
    if (event.expression)
      return { name: `@${event.name}`, value: event.expression };
  }
  for (const name of ["href", ":href", "to", ":to", "role", "type"]) {
    const value = parsed.attrs.get(name);
    if (value) return { name, value };
  }
  return { name: "tag", value: node.tag };
}

function identityAttrs(parsed) {
  const attrs = [];
  for (const [name, value] of [...parsed.attrs.entries()].sort()) {
    if (
      [
        "data-control-id",
        "data-field",
        "data-action",
        "data-testid",
        "id",
        "name",
        "type",
        "role",
        "href",
        ":href",
        "to",
        ":to",
        "tabindex",
        "contenteditable",
        "draggable",
      ].includes(name)
    ) {
      attrs.push([name, String(value).replace(/\s+/g, " ").trim()]);
    }
  }
  return attrs;
}

function contextForLoop(loop, node, source) {
  return {
    expression: loop.expression || "<dynamic>",
    source,
    line: node.loc.start.line,
  };
}

function makeStableIds(items, source, prefix, globalExplicitIds, issues) {
  const seen = new Map();
  for (const item of items) {
    const explicit = item.explicit_id;
    const material = stableJson(item.identity_material);
    const digest = sha256(material).slice(0, 16);
    const base = explicit
      ? `control:${slug(explicit, "unnamed")}`
      : `${source.replace(/\.vue$/, "")}::${prefix}::${slug(item.selector.value, item.tag)}::${digest}`;
    const ordinal = (seen.get(base) ?? 0) + 1;
    seen.set(base, ordinal);
    item.id = ordinal === 1 ? base : `${base}::${ordinal}`;
    if (explicit) {
      const previous = globalExplicitIds.get(item.id);
      if (previous) {
        issues.push({
          kind: "duplicate_explicit_id",
          subject: item.id,
          detail: `used at both ${previous} and ${source}:${item.line}`,
        });
      } else {
        globalExplicitIds.set(item.id, `${source}:${item.line}`);
      }
    }
    delete item.identity_material;
    delete item.explicit_id;
  }
}

function parseSfcFile({
  absolute,
  source,
  sourceRoot,
  parseSfc,
  ts,
  vueByStem,
  globalExplicitIds,
  issues,
}) {
  const raw = fs.readFileSync(absolute, "utf8");
  const parsedSfc = parseSfc(raw, { filename: absolute, sourceMap: false });
  for (const error of parsedSfc.errors ?? []) {
    issues.push({
      kind: "vue_parse_error",
      subject: source,
      detail: String(error),
    });
  }
  const descriptor = parsedSfc.descriptor;
  const scriptText = [
    descriptor.script?.content ?? "",
    descriptor.scriptSetup?.content ?? "",
  ].join("\n");
  const importInfo = parseVueImports(ts, sourceRoot, absolute, scriptText);
  const definitions = [];
  const useSites = [];
  if (!descriptor.template?.ast) {
    return {
      absolute,
      source,
      raw,
      definitions,
      useSites,
      importedVueTargets: importInfo.allVueTargets,
    };
  }

  function resolveTargets(node, parsed) {
    const targets = new Set();
    const normalizedTag = normalizeComponentName(node.tag);
    const direct = importInfo.imports.get(normalizedTag);
    if (direct) targets.add(direct);
    const fallback = vueByStem.get(normalizedTag);
    if (fallback?.length === 1) targets.add(fallback[0]);
    if (node.tag === "component") {
      const expression =
        parsed.attrs.get(":is") ?? parsed.attrs.get("is") ?? "";
      for (const identifier of expression.match(/[A-Za-z_$][\w$]*/g) ?? []) {
        const target = importInfo.imports.get(
          normalizeComponentName(identifier),
        );
        if (target) targets.add(target);
      }
    }
    return [...targets].sort();
  }

  function visit(node, ancestorLoops, address) {
    if (node.type !== 1) {
      for (let index = 0; index < (node.children ?? []).length; index += 1) {
        visit(node.children[index], ancestorLoops, [...address, index]);
      }
      return;
    }
    const parsed = templateProps(node);
    const ownLoops = parsed.loops.map((loop) =>
      contextForLoop(loop, node, source),
    );
    const dynamicContexts = [...ancestorLoops, ...ownLoops];
    const selector = selectorFor(node, parsed);
    const classification = classifyNode(node, parsed);
    if (classification) {
      const readonly =
        parsed.attrs.has("readonly") ||
        parsed.attrs.get("aria-readonly") === "true";
      definitions.push({
        id: "",
        source,
        line: node.loc.start.line,
        column: node.loc.start.column,
        tag: node.tag,
        kind: classification.kind,
        layer: classification.layer,
        selector,
        ...(readonly ? { readonly: true } : {}),
        events: parsed.events,
        models: parsed.models,
        dynamic_contexts: dynamicContexts,
        dynamic_family: dynamicContexts.length > 0,
        explicit_id: parsed.attrs.get("data-control-id") ?? "",
        identity_material: {
          tag: node.tag.toLowerCase(),
          kind: classification.kind,
          layer: classification.layer,
          attrs: identityAttrs(parsed),
          events: parsed.events,
          models: parsed.models,
        },
      });
    }

    const targets = resolveTargets(node, parsed);
    if (targets.length || isCustomElement(node) || node.tag === "component") {
      useSites.push({
        id: "",
        source,
        line: node.loc.start.line,
        column: node.loc.start.column,
        tag: node.tag,
        selector,
        targets,
        dynamic_contexts: dynamicContexts,
        dynamic: node.tag === "component",
        identity_material: {
          tag: node.tag,
          selector,
          targets: targets.map((target) => sourceLabel(sourceRoot, target)),
        },
      });
    }

    for (let index = 0; index < (node.children ?? []).length; index += 1) {
      visit(node.children[index], dynamicContexts, [...address, index]);
    }
  }
  visit(descriptor.template.ast, [], []);

  makeStableIds(definitions, source, "surface", globalExplicitIds, issues);
  makeStableIds(useSites, source, "use", new Map(), issues);

  const targeted = new Set(useSites.flatMap((site) => site.targets));
  for (const [localName, target] of importInfo.allVueTargets.entries()) {
    if (targeted.has(target)) continue;
    const selector = { name: "dynamic-import", value: localName };
    useSites.push({
      id: `${source.replace(/\.vue$/, "")}::use::dynamic-import-${slug(localName)}::${sha256(`${source}:${localName}:${target}`).slice(0, 16)}`,
      source,
      line: 1,
      column: 1,
      tag: "component",
      selector,
      targets: [target],
      dynamic_contexts: [
        { expression: `dynamic-component:${localName}`, source, line: 1 },
      ],
      dynamic: true,
    });
  }

  return {
    absolute,
    source,
    raw,
    definitions,
    useSites,
    importedVueTargets: importInfo.allVueTargets,
  };
}

function readRouterCorpus(repoRoot, sourceRoot) {
  const routerRoot = path.join(sourceRoot, "router");
  if (!fs.existsSync(routerRoot)) return "";
  const chunks = [];
  function visit(directory) {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      if (entry.isDirectory() && entry.name === "__tests__") continue;
      const absolute = path.join(directory, entry.name);
      if (entry.isDirectory()) visit(absolute);
      else if (entry.name.endsWith(".ts"))
        chunks.push(fs.readFileSync(absolute, "utf8"));
    }
  }
  visit(routerRoot);
  return chunks.join("\n");
}

function buildInventory({ repoRoot, sourceRoot, parseSfc, ts }) {
  const absoluteFiles = walkFiles(sourceRoot);
  const sources = absoluteFiles.map((absolute) =>
    sourceLabel(sourceRoot, absolute),
  );
  const vueByStem = new Map();
  for (const absolute of absoluteFiles) {
    const key = normalizeComponentName(path.basename(absolute, ".vue"));
    const values = vueByStem.get(key) ?? [];
    values.push(absolute);
    vueByStem.set(key, values.sort());
  }
  const issues = [];
  const globalExplicitIds = new Map();
  const records = new Map();
  for (let index = 0; index < absoluteFiles.length; index += 1) {
    const absolute = absoluteFiles[index];
    const source = sources[index];
    records.set(
      absolute,
      parseSfcFile({
        absolute,
        source,
        sourceRoot,
        parseSfc,
        ts,
        vueByStem,
        globalExplicitIds,
        issues,
      }),
    );
  }

  const routerCorpus = readRouterCorpus(repoRoot, sourceRoot);
  const routeRoots = [];
  for (const record of records.values()) {
    const isApp = record.source === "web/src/App.vue";
    const isView = record.source.startsWith("web/src/views/");
    const stem = path.basename(record.absolute, ".vue");
    const routerReferenced =
      isApp ||
      (isView &&
        (routerCorpus.includes(stem) ||
          routerCorpus.includes(record.source.replace(/^web\/src\//, "@/"))));
    if (isApp || routerReferenced) {
      routeRoots.push({
        id: isApp ? "global:App" : `route-view:${record.source}`,
        source: record.source,
        absolute: record.absolute,
        route_context: isApp ? "global" : record.source,
        reachable: true,
      });
    }
  }
  // A scoped fixture or standalone component package can legitimately have
  // no router. Treat every SFC as a root so the same AST logic remains usable
  // in adversarial tests and package-local audits.
  if (routeRoots.length === 0) {
    for (const record of records.values()) {
      routeRoots.push({
        id: `standalone:${record.source}`,
        source: record.source,
        absolute: record.absolute,
        route_context: record.source,
        reachable: true,
      });
    }
  }

  const instances = [];
  const reachedDefinitions = new Set();
  const instanceIds = new Set();

  function emitInstance(definition, root, chain, inheritedContexts) {
    const chainIds = chain.map((site) => site.id);
    const material = stableJson({
      root: root.id,
      chain: chainIds,
      definition: definition.id,
    });
    const id = `${definition.id}::instance::${sha256(material).slice(0, 16)}`;
    if (instanceIds.has(id)) return;
    instanceIds.add(id);
    reachedDefinitions.add(definition.id);
    const dynamicContexts = [
      ...inheritedContexts,
      ...definition.dynamic_contexts,
    ];
    const uniqueContexts = [];
    const seen = new Set();
    for (const context of dynamicContexts) {
      const key = stableJson(context);
      if (!seen.has(key)) {
        seen.add(key);
        uniqueContexts.push(context);
      }
    }
    instances.push({
      id,
      definition_id: definition.id,
      source: definition.source,
      line: definition.line,
      column: definition.column,
      tag: definition.tag,
      kind: definition.kind,
      layer: definition.layer,
      selector: definition.selector,
      ...(definition.readonly ? { readonly: true } : {}),
      route_context: root.route_context,
      route_root: root.source,
      component_chain: chain.map(
        (site) => `${site.source}:${site.line}:${site.tag}`,
      ),
      dynamic_contexts: uniqueContexts,
      dynamic_family: uniqueContexts.length > 0,
      reachable: root.reachable,
    });
  }

  function expand(absolute, root, chain, inheritedContexts, stack) {
    const record = records.get(absolute);
    if (!record) return;
    for (const definition of record.definitions) {
      emitInstance(definition, root, chain, inheritedContexts);
    }
    for (const site of record.useSites) {
      const contexts = [...inheritedContexts, ...site.dynamic_contexts];
      for (const target of site.targets) {
        if (!records.has(target)) continue;
        if (stack.includes(target)) {
          issues.push({
            kind: "component_cycle",
            subject: site.id,
            detail: [...stack, target]
              .map((value) => sourceLabel(sourceRoot, value))
              .join(" -> "),
          });
          continue;
        }
        expand(target, root, [...chain, site], contexts, [...stack, target]);
      }
    }
  }

  for (const root of routeRoots.sort((a, b) => a.id.localeCompare(b.id))) {
    expand(root.absolute, root, [], [], [root.absolute]);
  }

  for (const record of [...records.values()].sort((a, b) =>
    a.source.localeCompare(b.source),
  )) {
    const missing = record.definitions.filter(
      (definition) => !reachedDefinitions.has(definition.id),
    );
    if (!missing.length) continue;
    const root = {
      id: `unreachable:${record.source}`,
      source: record.source,
      route_context: "unreachable",
      reachable: false,
    };
    for (const definition of missing) emitInstance(definition, root, [], []);
    issues.push({
      kind: "unreachable_control_source",
      subject: record.source,
      detail: `${missing.length} control definition(s) have no router-reachable component chain`,
    });
  }

  const definitions = [...records.values()]
    .flatMap((record) => record.definitions)
    .sort((a, b) => a.id.localeCompare(b.id));
  instances.sort((a, b) => a.id.localeCompare(b.id));
  issues.sort((a, b) => stableJson(a).localeCompare(stableJson(b)));

  const byKind = {};
  const byLayer = {};
  for (const instance of instances) {
    byKind[instance.kind] = (byKind[instance.kind] ?? 0) + 1;
    byLayer[instance.layer] = (byLayer[instance.layer] ?? 0) + 1;
  }
  const sourceDigestMaterial = [...records.values()]
    .sort((a, b) => a.source.localeCompare(b.source))
    .map((record) => `${record.source}\0${sha256(record.raw)}`)
    .join("\n");
  const inventoryDigest = sha256(
    stableJson({ definitions, instances, issues }),
  );
  return {
    schema_version: 1,
    registry_type: "generated_ui_control_inventory",
    generator: "tools/build_ui_control_inventory.mjs",
    source_root: "web/src/**/*.vue",
    source_sha256: sha256(sourceDigestMaterial),
    inventory_sha256: inventoryDigest,
    taxonomy: {
      layer: ["native_control", "native_event_binding", "component_binding"],
    },
    summary: {
      vue_files: records.size,
      route_roots: routeRoots.length,
      definitions: definitions.length,
      instances: instances.length,
      reachable_instances: instances.filter((item) => item.reachable).length,
      unreachable_instances: instances.filter((item) => !item.reachable).length,
      dynamic_families: instances.filter((item) => item.dynamic_family).length,
      component_bindings: instances.filter(
        (item) => item.layer === "component_binding",
      ).length,
      by_kind: stableValue(byKind),
      by_layer: stableValue(byLayer),
      issues: issues.length,
    },
    issues,
    definitions,
    instances,
  };
}

function renderYaml(yaml, document) {
  return yaml.dump(document, {
    noRefs: true,
    lineWidth: 120,
    sortKeys: false,
    noCompatMode: true,
    quotingType: '"',
  }).replace(/[ \t]+$/gm, "");
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  const dependencies = loadDependencies(args.repoRoot);
  const document = buildInventory({
    repoRoot: args.repoRoot,
    sourceRoot: args.sourceRoot,
    parseSfc: dependencies.parseSfc,
    ts: dependencies.ts,
  });
  const text = renderYaml(dependencies.yaml, document);

  if (args.json) {
    process.stdout.write(`${JSON.stringify(document, null, 2)}\n`);
    return 0;
  }
  if (args.mode === "write") {
    fs.mkdirSync(path.dirname(args.output), { recursive: true });
    fs.writeFileSync(args.output, text, "utf8");
    process.stdout.write(
      `Wrote ${document.summary.instances} UI control instances ` +
        `(${document.summary.definitions} definitions) to ${args.output}\n`,
    );
    return document.issues.some(
      (issue) => issue.kind !== "unreachable_control_source",
    )
      ? 1
      : 0;
  }
  if (args.mode === "check") {
    if (!fs.existsSync(args.output)) {
      process.stderr.write(
        `ERROR: generated inventory is missing: ${args.output}\n`,
      );
      return 1;
    }
    const current = fs.readFileSync(args.output, "utf8");
    if (current !== text) {
      process.stderr.write(
        `ERROR: generated UI inventory is stale. Run: node tools/build_ui_control_inventory.mjs --write\n`,
      );
      return 1;
    }
    if (
      document.issues.some(
        (issue) => issue.kind !== "unreachable_control_source",
      )
    ) {
      process.stderr.write(
        `ERROR: ${document.summary.issues} inventory issue(s) found.\n`,
      );
      return 1;
    }
    process.stdout.write(
      `UI inventory OK: ${document.summary.instances} instances, ` +
        `${document.summary.definitions} definitions, ` +
        `${document.summary.dynamic_families} dynamic families.\n`,
    );
    return 0;
  }
  process.stdout.write(
    `UI inventory: ${document.summary.instances} instances, ` +
      `${document.summary.definitions} definitions, ` +
      `${document.summary.dynamic_families} dynamic families, ` +
      `${document.summary.unreachable_instances} unreachable, ` +
      `${document.summary.issues} issue(s).\n`,
  );
  return 0;
}

try {
  process.exitCode = main();
} catch (error) {
  process.stderr.write(
    `ERROR: ${error.stack ?? error.message ?? String(error)}\n`,
  );
  process.exitCode = 2;
}
