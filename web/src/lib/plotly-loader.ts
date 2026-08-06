// SPDX-License-Identifier: Apache-2.0
// web/src/lib/plotly-loader.ts
/**
 * Lazy Plotly boundary.
 *
 * Components import this local helper instead of importing the heavy
 * browser bundle directly. Tests mock this file, while production still
 * code-splits `plotly.js-dist-min` through the dynamic import below.
 */
export async function loadPlotly(): Promise<typeof import('plotly.js-dist-min')> {
  return await import('plotly.js-dist-min')
}
