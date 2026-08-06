#!/usr/bin/env node
"use strict";

/**
 * Persistent, visible Playwright driver for agent-assisted local browsing.
 *
 * The driver intentionally never calls browser.close(): it attaches to a
 * user-visible Chrome over CDP and accepts newline-delimited JSON commands on
 * stdin.  Keeping one connection alive preserves dialogs, network evidence,
 * and page state across a complete wizard journey.
 */

const readline = require("node:readline");
const { chromium } = require("playwright");

const CDP_URL = process.env.LIVE_BROWSER_CDP_URL ?? "http://127.0.0.1:29229";
const APP_ORIGIN =
  process.env.LIVE_BROWSER_APP_ORIGIN ?? "http://127.0.0.1:5173";
const DEFAULT_TIMEOUT_MS = Number(
  process.env.LIVE_BROWSER_TIMEOUT_MS ?? 15_000,
);

const cursorScript = () => {
  const install = () => {
    window.onbeforeunload = null;
    if (!document.body || document.getElementById("__ai_cursor__")) return;
    const dot = document.createElement("div");
    dot.id = "__ai_cursor__";
    dot.setAttribute("aria-hidden", "true");
    dot.style.cssText =
      "position:fixed;z-index:2147483647;width:24px;height:24px;" +
      "border-radius:50%;background:rgba(255,60,60,.5);" +
      "border:3px solid #ff2d2d;box-shadow:0 0 16px 6px rgba(255,45,45,.7);" +
      "pointer-events:none;transform:translate(-50%,-50%);left:0;top:0;" +
      "transition:left .04s linear,top .04s linear;";
    document.body.appendChild(dot);
    window.addEventListener(
      "mousemove",
      (event) => {
        dot.style.left = `${event.clientX}px`;
        dot.style.top = `${event.clientY}px`;
      },
      true,
    );
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install, { once: true });
  } else {
    install();
  }
};

let browser;
let context;
let page;
let events = [];
const instrumentedPages = new WeakSet();
const pageIds = new WeakMap();
const pagesById = new Map();
let nextPageId = 1;

const sensitiveKey = /password|pass|token|secret|auth|cookie|session|api.?key/i;

function redactString(value) {
  return value
    .replace(/(Bearer\s+)[^\s"']+/gi, "$1<redacted>")
    .replace(
      /([?&](?:token|secret|auth|password|api_?key)=)[^&#\s]*/gi,
      "$1<redacted>",
    );
}

function sanitize(value, key = "") {
  if (sensitiveKey.test(key)) return "<redacted>";
  if (typeof value === "string") return redactString(value);
  if (Array.isArray(value)) return value.map((entry) => sanitize(entry));
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([entryKey, entryValue]) => [
        entryKey,
        sanitize(entryValue, entryKey),
      ]),
    );
  }
  return value;
}

function emit(value) {
  process.stdout.write(`${JSON.stringify(sanitize(value))}\n`);
}

function registerPage(candidate) {
  if (pageIds.has(candidate)) return pageIds.get(candidate);
  const id = `page-${nextPageId++}`;
  pageIds.set(candidate, id);
  pagesById.set(id, candidate);
  instrument(candidate);
  candidate.on("close", () => {
    pagesById.delete(id);
    if (page === candidate) page = undefined;
    record({ kind: "page-closed", pageId: id });
  });
  return id;
}

function listPages() {
  return [...pagesById.entries()].map(([id, candidate]) => ({
    pageId: id,
    url: redactString(candidate.url()),
    closed: candidate.isClosed(),
  }));
}

function record(event) {
  events.push({ at: new Date().toISOString(), ...event });
  if (events.length > 200) events = events.slice(-200);
}

function instrument(target) {
  if (instrumentedPages.has(target)) return;
  instrumentedPages.add(target);
  target.on("dialog", async (dialog) => {
    record({
      kind: "dialog",
      pageId: pageIds.get(target),
      type: dialog.type(),
      message: redactString(dialog.message()),
    });
    try {
      await dialog.accept();
    } catch (error) {
      record({ kind: "dialog-accept-failed", message: String(error) });
    }
  });
  target.on("console", (message) => {
    if (message.type() === "error" || message.type() === "warning") {
      record({
        kind: "console",
        type: message.type(),
        message: message.text(),
      });
    }
  });
  target.on("pageerror", (error) => {
    record({ kind: "pageerror", message: error.message });
  });
  target.on("requestfailed", (request) => {
    record({
      kind: "requestfailed",
      method: request.method(),
      url: request.url(),
      message: request.failure()?.errorText ?? "request failed",
    });
  });
  target.on("response", (response) => {
    if (response.status() >= 400) {
      record({
        kind: response.url().includes("/api/")
          ? "api-response"
          : "resource-response",
        pageId: pageIds.get(target),
        method: response.request().method(),
        status: response.status(),
        url: redactString(response.url()),
      });
    }
  });
  target.on("domcontentloaded", () => {
    target.evaluate(cursorScript).catch(() => {});
  });
}

async function connect() {
  browser = await chromium.connectOverCDP(CDP_URL);
  context = browser.contexts()[0];
  if (!context) throw new Error(`No browser context is exposed by ${CDP_URL}`);
  await context.addInitScript(cursorScript);
  for (const candidate of context.pages()) registerPage(candidate);
  context.on("page", (candidate) => {
    const pageId = registerPage(candidate);
    record({ kind: "page-opened", pageId, url: redactString(candidate.url()) });
  });
}

function pattern(value, flags = "i") {
  return value === undefined ? undefined : new RegExp(value, flags);
}

function resolveLocator(spec = {}) {
  let locator;
  if (spec.testid) locator = page.getByTestId(spec.testid);
  else if (spec.css) locator = page.locator(spec.css);
  else if (spec.role) {
    const name = spec.namePattern
      ? pattern(spec.namePattern, spec.flags)
      : spec.name;
    locator = page.getByRole(spec.role, { name, exact: spec.exact ?? false });
  } else if (spec.labelPattern) {
    locator = page.getByLabel(pattern(spec.labelPattern, spec.flags));
  } else if (spec.label)
    locator = page.getByLabel(spec.label, { exact: spec.exact ?? false });
  else if (spec.placeholder)
    locator = page.getByPlaceholder(spec.placeholder, {
      exact: spec.exact ?? true,
    });
  else if (spec.textPattern)
    locator = page.getByText(pattern(spec.textPattern, spec.flags));
  else if (spec.text)
    locator = page.getByText(spec.text, { exact: spec.exact ?? false });
  else
    throw new Error(
      "A locator requires testid, css, role, label, placeholder, or text",
    );
  return spec.nth === undefined ? locator : locator.nth(spec.nth);
}

function absoluteUrl(pathOrUrl) {
  return new URL(pathOrUrl, APP_ORIGIN).toString();
}

function validateExpectedPath(expectedPath) {
  if (
    typeof expectedPath !== "string" ||
    !expectedPath.startsWith("/") ||
    expectedPath.includes("?") ||
    expectedPath.includes("#")
  ) {
    throw new Error(
      `Expected pathname must be an exact /path without query or hash: ${expectedPath}`,
    );
  }
}

async function waitForPath(
  expectedPath,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  expectedOrigin = APP_ORIGIN,
) {
  validateExpectedPath(expectedPath);
  try {
    await page.waitForURL(
      (url) => url.origin === expectedOrigin && url.pathname === expectedPath,
      {
        timeout: timeoutMs,
        waitUntil: "domcontentloaded",
      },
    );
  } catch (error) {
    const current = new URL(page.url());
    throw new Error(
      `Expected ${expectedOrigin}${expectedPath}, reached ${current.origin}${current.pathname}${current.search}: ${error.message}`,
    );
  }
}

async function waitForResponse(spec, action) {
  if (!spec) {
    await action();
    return null;
  }
  const responsePromise = page.waitForResponse(
    (response) => {
      const request = response.request();
      return (
        response.url().includes(spec.urlIncludes) &&
        (!spec.method || request.method() === spec.method)
      );
    },
    { timeout: spec.timeoutMs ?? DEFAULT_TIMEOUT_MS },
  );
  await action();
  const response = await responsePromise;
  let body = "";
  try {
    body = (await response.text()).slice(0, spec.bodyLimit ?? 2_000);
  } catch {
    body = "";
  }
  return {
    method: response.request().method(),
    status: response.status(),
    url: response.url(),
    body,
  };
}

async function snapshot(options = {}) {
  const textLimit = options.textLimit ?? 5_000;
  const bodyText = await page
    .locator("body")
    .innerText({ timeout: 5_000 })
    .catch(() => "");
  const title = await page.title().catch(() => "");
  const testids =
    options.testids === false
      ? undefined
      : await page
          .locator("[data-testid]")
          .evaluateAll((elements) =>
            elements.map((element) => element.getAttribute("data-testid")),
          )
          .catch(() => []);
  const inputs =
    options.inputs === false
      ? undefined
      : await page
          .locator("input,select,textarea")
          .evaluateAll(
            (elements, includeInputValues) =>
              elements.map((element) => ({
                tag: element.tagName,
                id: element.id || null,
                name: element.getAttribute("name"),
                type: element.getAttribute("type"),
                value:
                  element.getAttribute("type") === "password"
                    ? "<redacted>"
                    : includeInputValues
                      ? element.value
                      : "<omitted>",
                checked: "checked" in element ? element.checked : undefined,
                disabled: element.disabled,
                ariaLabel: element.getAttribute("aria-label"),
              })),
            options.includeInputValues === true,
          )
          .catch(() => []);
  const drainedEvents = events;
  events = [];
  const url = page.url();
  return {
    pageId: pageIds.get(page),
    url,
    pathname: new URL(url).pathname,
    title,
    text: bodyText.slice(0, textLimit),
    testids,
    inputs,
    events: drainedEvents,
  };
}

async function moveCursorTo(locator) {
  await locator.scrollIntoViewIfNeeded();
  const box = await locator.boundingBox();
  if (box) {
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, {
      steps: 20,
    });
  } else {
    await locator.hover();
  }
}

async function click(command) {
  if (command.expectPath && command.requireTransition !== false) {
    const current = new URL(page.url());
    const expectedOrigin = command.expectedOrigin ?? APP_ORIGIN;
    if (
      current.origin === expectedOrigin &&
      current.pathname === command.expectPath
    ) {
      throw new Error(
        `Navigation precondition failed: already at ${expectedOrigin}${command.expectPath}`,
      );
    }
  }
  const locator = resolveLocator(command.locator);
  await moveCursorTo(locator);
  const pathPromise = command.expectPath
    ? waitForPath(
        command.expectPath,
        command.timeoutMs,
        command.expectedOrigin ?? APP_ORIGIN,
      )
    : null;
  const response = await waitForResponse(command.expectResponse, () =>
    locator.click(),
  );
  if (pathPromise) await pathPromise;
  if (command.readyLocator) {
    await resolveLocator(command.readyLocator).waitFor({
      state: command.readyState ?? "visible",
      timeout: command.timeoutMs ?? DEFAULT_TIMEOUT_MS,
    });
  }
  return response ? { response } : {};
}

function selectCommandPage(command) {
  if (!command.pageId)
    throw new Error(`Command ${command.cmd} requires an explicit pageId`);
  const selected = pagesById.get(command.pageId);
  if (!selected || selected.isClosed()) {
    throw new Error(
      `PAGE_CLOSED_OR_UNKNOWN ${command.pageId}; pages=${JSON.stringify(listPages())}`,
    );
  }
  page = selected;
  if (command.cmd !== "goto") {
    const actualOrigin = new URL(page.url()).origin;
    const expectedOrigin = command.expectedOrigin ?? APP_ORIGIN;
    if (actualOrigin !== expectedOrigin) {
      throw new Error(
        `Origin mismatch: expected ${expectedOrigin}, reached ${actualOrigin}`,
      );
    }
  }
}

async function handle(command) {
  if (command.cmd === "list-pages") return { pages: listPages() };
  if (command.cmd === "new-page") {
    const candidate = await context.newPage();
    const pageId = registerPage(candidate);
    page = candidate;
    if (command.path || command.url) {
      await page.goto(absoluteUrl(command.url ?? command.path), {
        waitUntil: "domcontentloaded",
        timeout: command.timeoutMs ?? DEFAULT_TIMEOUT_MS,
      });
    }
    if (command.expectPath) {
      await waitForPath(
        command.expectPath,
        command.timeoutMs,
        command.expectedOrigin ?? APP_ORIGIN,
      );
    }
    if (command.readyLocator) {
      await resolveLocator(command.readyLocator).waitFor({
        state: command.readyState ?? "visible",
        timeout: command.timeoutMs ?? DEFAULT_TIMEOUT_MS,
      });
    }
    await page.evaluate(cursorScript).catch(() => {});
    return { newPageId: pageId };
  }
  if (command.cmd === "stop") process.exit(0);
  selectCommandPage(command);
  switch (command.cmd) {
    case "state":
      return {};
    case "focus":
      await page.bringToFront();
      return {};
    case "goto": {
      await page.goto(absoluteUrl(command.url ?? command.path), {
        waitUntil: "domcontentloaded",
        timeout: command.timeoutMs ?? DEFAULT_TIMEOUT_MS,
      });
      if (command.expectPath) {
        await waitForPath(
          command.expectPath,
          command.timeoutMs,
          command.expectedOrigin ?? APP_ORIGIN,
        );
      }
      if (command.readyLocator) {
        await resolveLocator(command.readyLocator).waitFor({
          state: command.readyState ?? "visible",
          timeout: command.timeoutMs ?? DEFAULT_TIMEOUT_MS,
        });
      }
      await page.evaluate(cursorScript).catch(() => {});
      return {};
    }
    case "reload":
      await page.reload({
        waitUntil: "domcontentloaded",
        timeout: command.timeoutMs ?? DEFAULT_TIMEOUT_MS,
      });
      return {};
    case "click":
      return click(command);
    case "hover": {
      const locator = resolveLocator(command.locator);
      await moveCursorTo(locator);
      return {};
    }
    case "fill":
      await resolveLocator(command.locator).fill(command.value);
      return {};
    case "check":
      await resolveLocator(command.locator).check();
      return {};
    case "uncheck":
      await resolveLocator(command.locator).uncheck();
      return {};
    case "select":
      await resolveLocator(command.locator).selectOption(command.value);
      return {};
    case "press":
      await resolveLocator(command.locator).press(command.key);
      return {};
    case "wait-path":
      await waitForPath(
        command.path,
        command.timeoutMs,
        command.expectedOrigin ?? APP_ORIGIN,
      );
      return {};
    case "wait":
      await resolveLocator(command.locator).waitFor({
        state: command.state ?? "visible",
        timeout: command.timeoutMs ?? DEFAULT_TIMEOUT_MS,
      });
      return {};
    case "screenshot":
      await page.screenshot({
        path: command.path,
        fullPage: command.fullPage ?? true,
      });
      return { screenshot: command.path };
    case "storage-keys":
      return {
        storageKeys: await page.evaluate(() => ({
          localStorage: Object.keys(localStorage).sort(),
          sessionStorage: Object.keys(sessionStorage).sort(),
        })),
      };
    default:
      throw new Error(`Unknown command: ${command.cmd}`);
  }
}

async function main() {
  await connect();
  emit({
    ready: true,
    cdpUrl: CDP_URL,
    appOrigin: APP_ORIGIN,
    pages: listPages(),
  });
  const lines = readline.createInterface({
    input: process.stdin,
    crlfDelay: Infinity,
  });
  let queue = Promise.resolve();
  lines.on("line", (line) => {
    if (!line.trim()) return;
    queue = queue.then(async () => {
      let command;
      try {
        command = JSON.parse(line);
        const result = await handle(command);
        const state =
          command.snapshot === false || !page || command.cmd === "list-pages"
            ? undefined
            : await snapshot(command.snapshotOptions);
        emit({ id: command.id ?? null, ok: true, ...result, state });
      } catch (error) {
        const state = page
          ? await snapshot({ textLimit: 2_000 }).catch(() => undefined)
          : undefined;
        emit({
          id: command?.id ?? null,
          ok: false,
          error: String(error),
          state,
        });
      }
    });
  });
}

process.on("SIGINT", () => process.exit(0));
process.on("SIGTERM", () => process.exit(0));

main().catch((error) => {
  process.stderr.write(`${error.stack ?? error}\n`);
  process.exit(1);
});
