// SPDX-License-Identifier: Apache-2.0
// Source-level guard for full-bleed route ownership in MainLayout.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const SRC = readFileSync(resolve(__dirname, '../MainLayout.vue'), 'utf-8')

describe('MainLayout full-bleed routes', () => {
  it('lets Stage 4 Cinema own the viewport without default side gutters', () => {
    expect(SRC).toMatch(/route\.name === "stage\.simulate\.cinema"/)
    expect(SRC).toMatch(/<main v-if="isFullBleed" id="main-content" class="pt-12">/)
  })
})
