import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const ROOT = resolve(dirname(__filename), '..', '..', '..')

function read(path: string): string {
  return readFileSync(resolve(ROOT, path), 'utf-8')
}

describe('Arabic UI font contract', () => {
  it('loads IBM Plex Sans Arabic locally before global styles', () => {
    const src = read('src/main.ts')
    const fontIdx = src.indexOf(
      "import '@fontsource/ibm-plex-sans-arabic/arabic-400.css'",
    )
    const cssIdx = src.indexOf("import './styles/main.css'")

    expect(src).toContain(
      "import '@fontsource/ibm-plex-sans-arabic/arabic-300.css'",
    )
    expect(src).toContain(
      "import '@fontsource/ibm-plex-sans-arabic/arabic-700.css'",
    )
    expect(fontIdx).toBeGreaterThan(0)
    expect(fontIdx).toBeLessThan(cssIdx)
  })

  it('switches the UI stack to Arabic under rtl/ar without tight tracking', () => {
    const css = read('src/styles/main.css')

    expect(css).toMatch(
      /--font-arabic-sans:[\s\S]*['"]IBM Plex Sans Arabic['"]/,
    )
    expect(css).toMatch(/html\[lang=['"]ar['"]\]/)
    expect(css).toMatch(/html\[dir=['"]rtl['"]\]/)
    expect(css).toContain('--font-ui-sans: var(--font-arabic-sans)')
    expect(css).toContain('--font-display-sans: var(--font-arabic-sans)')
    expect(css).toMatch(
      /html\[dir=['"]rtl['"]\] body \{[\s\S]*letter-spacing: 0/,
    )
    expect(css).toMatch(/html\[dir=['"]rtl['"]\] h1,[\s\S]*letter-spacing: 0/)
  })

  it('routes Tailwind sans/display utilities through the runtime font variables', () => {
    const config = read('tailwind.config.ts')

    expect(config).toMatch(/display:\s*\[['"]var\(--font-display-sans\)['"]\]/)
    expect(config).toMatch(/sans:\s*\[['"]var\(--font-ui-sans\)['"]\]/)
  })
})
