// SPDX-License-Identifier: Apache-2.0
// S10 hardening — RocketComposer stays live-reactive and never revives the
// static full-rocket GLB path for editable vehicles.

import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __dirname = dirname(fileURLToPath(import.meta.url))
const SRC_ROOT = resolve(__dirname, '../..')

function read(rel: string): string {
  return readFileSync(resolve(SRC_ROOT, rel), 'utf-8')
}

function sourceFiles(root: string): string[] {
  const out: string[] = []
  for (const name of readdirSync(root)) {
    const path = resolve(root, name)
    const stat = statSync(path)
    if (stat.isDirectory()) {
      if (name === '__tests__') continue
      out.push(...sourceFiles(path))
      continue
    }
    if (/\.(vue|ts)$/.test(name)) out.push(path)
  }
  return out
}

describe('RocketComposer — S10 parts/reactivity contract', () => {
  const rocketComposer = read('components/RocketComposer.vue')

  it('deep-watches spec so in-place geometry edits rebuild the live vehicle', () => {
    expect(rocketComposer).toMatch(
      /watch\(\s*\(\)\s*=>\s*props\.spec[\s\S]*?\{\s*deep:\s*true\s*\}/,
    )
  })

  it('uses the single live geometry path: buildRocket + parts enhancement', () => {
    expect(rocketComposer).toMatch(/buildRocket\(props\.spec,\s*rocketMats\)/)
    expect(rocketComposer).toMatch(/enhanceRocketWithParts\(b\.group,\s*matMap\)/)
    expect(rocketComposer).not.toMatch(/loadRocketModel\s*\(/)
  })
})

describe('Static GLB retirement audit — live views never load whole-rocket GLBs', () => {
  it('allows loadRocketModel only in static library thumbnails', () => {
    const allowed = new Set([
      resolve(SRC_ROOT, 'components/library/RocketSnapshot.vue'),
    ])
    const roots = [
      resolve(SRC_ROOT, 'components'),
      resolve(SRC_ROOT, 'views'),
    ]
    const offenders = roots
      .flatMap(sourceFiles)
      .filter((file) => !allowed.has(file))
      .filter((file) => /loadRocketModel\s*\(/.test(readFileSync(file, 'utf-8')))
      .map((file) => file.slice(SRC_ROOT.length + 1))

    expect(offenders).toEqual([])
  })

  it('keeps RocketSnapshot as the only explicit thumbnail exception', () => {
    const snapshot = read('components/library/RocketSnapshot.vue')
    expect(snapshot).toMatch(/loadRocketModel\(spec\.id,\s*spec\)/)
    expect(snapshot).toMatch(/glb\s*\?\s*glb\.group\s*:\s*buildRocket\(spec\)\.group/)
  })
})
