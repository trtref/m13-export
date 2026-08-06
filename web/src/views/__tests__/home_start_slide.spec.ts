/**
 * J-HOME.START-DOMAINS (2026-06-09) — homepage entry slide contract.
 *
 * The operator first asked for `/` to open on the second homepage
 * slide, then clarified that the first marketing hero should be removed
 * entirely. This source-shape test pins that removal without mounting
 * the heavy 3-D scenes.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const HOME_VIEW = resolve(__dirname, '..', 'HomeView.vue')

function readHomeView(): string {
  return readFileSync(HOME_VIEW, 'utf-8')
}

describe('HomeView — start slide', () => {
  it('uses domains as slide 0 and removes the old hero slide', () => {
    const src = readHomeView()
    expect(src).toMatch(/const SLIDE_KEYS = \[\s*'domains',/)
    expect(src).not.toContain("slideLabel('hero')")
    expect(src).not.toContain("t('home.hero")
    expect(src).not.toContain('HeroRocket3D')
    expect(src).not.toContain('home-slideshow-begin-tour')
  })

  it('gives the discipline slide a lightweight interactive visual layer', () => {
    const src = readHomeView()
    expect(src).toContain('import DisciplineDecisionField')
    expect(src).toContain('<DisciplineDecisionField :active="index === 1" />')
    expect(src).not.toContain('class="discipline-visual"')
    expect(src).not.toContain('onDisciplinePointerMove')
  })

  it('uses a named navigation deck instead of anonymous dots', () => {
    const src = readHomeView()
    expect(src).toContain('data-testid="home-slideshow-deck"')
    expect(src).toContain('home-slideshow__deck-progress')
    expect(src).toContain('home-slideshow__deck-step-label')
    expect(src).toContain('activeSlideLabel')
    expect(src).not.toContain("i === index ? 'w-8 bg-accent")
  })

  it('renders the stage slide as a 3D command table instead of the old floating rail', () => {
    const src = readHomeView()
    expect(src).toContain('import StageCommandTable')
    expect(src).toContain('<StageCommandTable')
    expect(src).toContain('data-testid="home-stage-ops-board"')
    expect(src).toContain('stages-command-copy__title')
    expect(src).not.toContain(':deep(.stage-command-card')
    expect(src).not.toContain(':deep(.stage-command-table')
    expect(src).not.toContain('import StageOperationsField')
    expect(src).not.toContain('absolute left-[4%] right-[4%] top-[2.5rem]')
  })

  it('represents the live engine link with an operational visual field', () => {
    const src = readHomeView()
    expect(src).toContain('import LiveEngineLinkField')
    expect(src).toContain('<LiveEngineLinkField')
    expect(src).toContain(':online="linkOnline"')
    expect(src).toContain(':preset-count="health?.presets?.length ?? 0"')
    expect(src).not.toContain('rounded-2xl border border-white/10 bg-white/[0.025] p-8')
  })

  it('turns the final begin slide into command channels instead of a plain CTA', () => {
    const src = readHomeView()
    expect(src).toContain('import BeginCommandField')
    expect(src).toContain('<BeginCommandField :active="index === 4" />')
    expect(src).toContain('begin-command-action--primary')
    expect(src).toContain('data-testid="home-cta-start-design"')
    expect(src).not.toContain('rounded-full bg-accent px-7 py-3.5')
  })
})
