import type { Page } from "@playwright/test";

const ABORTED_DOCUMENT_NAVIGATION = "net::ERR_ABORTED";

/**
 * Navigate through a Vite-served SPA without treating Chromium's superseded
 * document request as a product failure. During dev-server module churn the
 * browser can replace the initiating request after the target route has
 * already committed; Playwright then rejects `goto` with ERR_ABORTED even
 * though the requested document is current.
 *
 * Only that exact transport condition is reconciled. The helper does not
 * retry navigation: it requires the requested pathname and DOMContentLoaded
 * state to become authoritative, so wrong routes and broken UI still fail.
 */
export async function gotoStablePath(
  page: Page,
  pathname: string,
  timeoutMs = 10_000,
): Promise<void> {
  try {
    await page.goto(pathname, {
      waitUntil: "domcontentloaded",
      timeout: timeoutMs,
    });
  } catch (error) {
    const isKnownAbortedNavigation =
      error instanceof Error &&
      error.message.includes(ABORTED_DOCUMENT_NAVIGATION);
    if (!isKnownAbortedNavigation) throw error;

    await page.waitForURL((url) => url.pathname === pathname, {
      waitUntil: "domcontentloaded",
      timeout: timeoutMs,
    });
  }

  const committedPathname = new URL(page.url()).pathname;
  if (committedPathname !== pathname) {
    throw new Error(
      `Expected navigation to commit ${pathname}, got ${committedPathname}`,
    );
  }
  await page.waitForLoadState("domcontentloaded", { timeout: timeoutMs });
}
