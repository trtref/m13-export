# E2E & Visual Regression Tests

## Prerequisites

Both services must be running:

```bash
# Terminal 1 — backend
cd py_glue && python -m m13_py.server

# Terminal 2 — frontend
cd web && npm run dev
```

## Running tests

### Functional E2E (smoke suite)

```bash
npm run e2e               # headless
npm run e2e:ui            # interactive UI
npm run e2e:debug         # step-through debugger
```

### J-PMV browser ballistic-motion gate (`preview_multiview_ballistic.spec.ts`)

The deferred J-PMV Phase 8 visual gate. Instead of flaky headless-GL pixel
diffs, it asserts the **genuine** rocket-mesh world transform via the
`data-rocket-world` / `data-rocket-detached` probe on `<LauncherComposer>`:
seeds a vehicle draft + auth token in `localStorage`, selects a compatible
launcher, scrubs the shared time cursor, and checks the mesh moved >50 m and
detached post-release, plus that the shared cursor survives view switches.

If Playwright's bundled Chromium is not cached, run against **system Chrome**:

```bash
# requires the backend + `npm run dev` already running (see Prerequisites)
PWDEBUG_CHANNEL=system npx playwright test \
  e2e/preview_multiview_ballistic.spec.ts --project=chromium --reporter=list
```

> Note: no GitHub Actions job runs Playwright today — `web-typecheck` runs
> vitest **unit** tests only. This gate (like the journey + visual specs) is a
> manual run against the live stack. The WASM at `web/public/wasm/` must be
> current — `attachLauncher` (J-WEP Phase 2) must be in the binary, else the
> ballistic source throws and the scrubber stays disabled. Rebuild via
> `emcmake cmake -B core_cpp/build-wasm -DJIHAD_BUILD_WASM=ON` +
> `cmake --build core_cpp/build-wasm --target jihad_core_wasm` and copy
> `jihad_core.{js,wasm}` into `web/public/wasm/`.

### Visual regression

```bash
npm run test:visual            # compare against baselines
npm run test:visual:update     # regenerate baselines
```

Or directly via Playwright CLI:

```bash
npx playwright test --project=visual-regression
npx playwright test --project=visual-regression --update-snapshots
```

## Baseline management

- Baselines live in `e2e/__screenshots__/` and **are tracked in git**.
- `playwright-report/` and `test-results/` are gitignored.
- On first run, pass `--update-snapshots` to generate all `.png` baselines.
- Review diffs in the HTML report: `npx playwright show-report`

## Pages covered

### Public (no backend auth required)

| Screenshot | Route |
|---|---|
| `login-page.png` | `/login` |
| `not-found.png` | `/this-route-does-not-exist` |

### Authenticated

| Screenshot | Route |
|---|---|
| `home-mission-control.png` | `/` |
| `rocket-library.png` | `/library` |
| `rocket-designer.png` | `/designer` |

### Wizard stages

| Screenshot | Route |
|---|---|
| `stage1-vehicle-entry.png` | `/stage/vehicle/entry` |
| `stage1-vehicle-review.png` | `/stage/vehicle/review` |
| `stage2-mission-type.png` | `/stage/mission/mission-type` |
| `stage3-gnc-live-lab-gate.png` | `/stage/gnc/live-lab` (settings gate) |
| `stage4-simulate-cinema.png` | `/stage/simulate/cinema` |
| `stage6-hardware-configurator.png` | `/stage/hardware/configurator` (unified workspace) |
| `stage8-burn-target.png` | `/stage/burn/target` |

### Dashboards & tools

| Screenshot | Route |
|---|---|
| `compliance-dashboard.png` | `/compliance` |
| `gcs-flight-list.png` | `/gcs` |
| `hardware-configurator.png` | `/stage/hardware/configurator` |
| `mdb-browser.png` | `/mdb` |
| `cert-pack.png` | `/cert-pack` |
| `audit-log.png` | `/audit` |

### Theme variants

Each theme (day / night / combat) is captured on the login page and the home page:

- `login-day-theme.png`, `login-night-theme.png`, `login-combat-theme.png`
- `home-day-theme.png`, `home-night-theme.png`, `home-combat-theme.png`

## Adding a new visual test

```typescript
import { test, expect } from '@playwright/test'
import { setupVisualTest, loginAsOperator } from './helpers/visual-test-utils'

test('My new page', async ({ page }) => {
  await loginAsOperator(page)  // skip for public routes
  await page.goto('/my-route')
  await setupVisualTest(page)
  await expect(page).toHaveScreenshot('my-new-page.png', {
    maxDiffPixelRatio: 0.01,
  })
})
```

Then generate the baseline:

```bash
npx playwright test --project=visual-regression -g "My new page" --update-snapshots
```
