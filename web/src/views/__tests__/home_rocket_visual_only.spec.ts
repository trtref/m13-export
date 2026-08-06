/**
 * The home rocket is a visual landmark, not a navigation surface.
 *
 * This source contract stays deliberately lightweight because mounting the
 * Three.js hero would require a browser WebGL context. It protects the whole
 * removed entry chain: projected hit target, emitted activation, HomeView
 * handler/binding, and the retired presentation route.
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const __dirname = dirname(fileURLToPath(import.meta.url))
const SRC_ROOT = resolve(__dirname, '..', '..')

function readSource(...segments: string[]): string {
  return readFileSync(resolve(SRC_ROOT, ...segments), 'utf-8')
}

describe('Home rocket — visual-only contract', () => {
  it('keeps MultiDomainHero free of rocket interaction and navigation events', () => {
    const hero = readSource('components', 'strategic', 'MultiDomainHero.vue')

    expect(hero).toContain('buildJihadRocket')
    expect(hero).not.toMatch(/defineEmits|<button|@click|cursor:\s*pointer/u)
    expect(hero).not.toContain('pointer-events: auto')
  })

  it('renders the hero without an activation binding or presentation route', () => {
    const home = readSource('views', 'HomeView.vue')
    const router = readSource('router', 'index.ts')
    const layout = readSource('layouts', 'MainLayout.vue')

    expect(home).toContain('<MultiDomainHero v-if="rDomainsV" />')
    expect(home).not.toMatch(/<MultiDomainHero[^>]*@/u)
    expect(router).not.toContain('path: "/intro/')
    expect(layout).not.toContain('route.name === "intro.')
  })
})
