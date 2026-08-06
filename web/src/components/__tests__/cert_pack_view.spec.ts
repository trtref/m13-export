/**
 * R3.12 — CertPackView source-text contract tests.
 *
 * @req SR-UX-CERT-EXPORT-001
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const __dirname = dirname(fileURLToPath(import.meta.url))

function readVue(relPath: string): string {
  return readFileSync(resolve(__dirname, '..', '..', relPath), 'utf-8')
}

describe('R3.12 — CertPackView source-text contracts', () => {
  const src = readVue('views/CertPackView.vue')

  it('imports only the historical certPack API capabilities', () => {
    expect(src).toContain('listCertPacks')
    expect(src).toContain('fetchCertPackManifest')
    expect(src).toContain('fetchCertPackArchive')
    expect(src).toContain('fetchCertPackPdf')
    expect(src).not.toContain('generateCertPack')
    expect(src).not.toContain('SUPPORTED_STANDARDS')
    expect(src).not.toContain('doGenerate')
  })

  it('does not import zip / hashing / signing libraries (Backend-First)', () => {
    for (const banned of ['jszip', 'crypto-js', 'tweetnacl', 'tweet-nacl', 'libsodium']) {
      expect(src).not.toContain(`from '${banned}'`)
      expect(src).not.toContain(`from "${banned}"`)
    }
  })

  it('does not import PDF rendering libraries (Backend-First)', () => {
    // R3.12.5 — PDF/A rendering lives entirely on the server. The Vue
    // layer must only consume the pre-rendered bytes via the
    // /api/cert_pack/pdf/{id} endpoint.
    for (const banned of ['pdfkit', 'jspdf', 'pdfmake', 'html2pdf']) {
      expect(src).not.toContain(`from '${banned}'`)
      expect(src).not.toContain(`from "${banned}"`)
    }
  })

  it('shows a truthful history-only notice and no producer controls', () => {
    expect(src).toContain('data-testid="cert-pack-view"')
    expect(src).toContain('data-testid="cert-pack-history-only-notice"')
    expect(src).toContain('data-testid="cert-pack-refresh-btn"')
    expect(src).not.toContain('data-testid="cert-pack-generate-form"')
    expect(src).not.toContain('data-testid="cert-pack-project-input"')
    expect(src).not.toContain('data-testid="cert-pack-sign-checkbox"')
    expect(src).not.toContain('data-testid="cert-pack-generate-btn"')
  })

  it('carries list + manifest + download testids', () => {
    expect(src).toContain('data-testid="cert-pack-list"')
    expect(src).toContain('data-testid="cert-pack-list-empty"')
    expect(src).toContain('data-testid="cert-pack-manifest-panel"')
    expect(src).toContain('`cert-pack-row-${b.artifact_id}`')
    expect(src).toContain('`cert-pack-manifest-btn-${b.artifact_id}`')
    expect(src).toContain('`cert-pack-download-btn-${b.artifact_id}`')
  })

  it('carries PDF/A row + cell + button testids (R3.12.5)', () => {
    expect(src).toContain('`cert-pack-pdfa-cell-${b.artifact_id}`')
    expect(src).toContain('`cert-pack-pdf-btn-${b.artifact_id}`')
  })

  it('downloads through authenticated API blobs, not unauthenticated hrefs', () => {
    expect(src).toContain('await fetchCertPackArchive(')
    expect(src).toContain('await fetchCertPackPdf(')
    expect(src).toContain('URL.createObjectURL(blob)')
    expect(src).toContain("document.createElement('a')")
    expect(src).not.toContain(':href="certPackDownloadUrl(')
    expect(src).not.toContain(':href="certPackPdfUrl(')
  })
})

describe('R3.12 — Router wires /cert-pack to CertPackView', () => {
  const src = readFileSync(
    resolve(__dirname, '..', '..', 'router', 'index.ts'),
    'utf-8',
  )
  it('registers the cert.pack route', () => {
    // Quote-agnostic against a prettier single→double reformat of the router.
    expect(src).toMatch(/path:\s*["']\/cert-pack["']/)
    expect(src).toMatch(/name:\s*["']cert\.pack["']/)
    expect(src).toContain('CertPackView.vue')
  })
})

describe('R3.12 — TopNav exposes the Cert Pack entry', () => {
  const src = readVue('components/TopNav.vue')
  it('imports the Package icon + has the nav-cert-pack testid', () => {
    expect(src).toMatch(/import\s*\{[\s\S]*?\bPackage\b[\s\S]*?\}\s*from\s*['"]lucide-vue-next['"]/)
    expect(src).toContain('data-test="nav-cert-pack"')
    expect(src).toMatch(/router\.push\(\{\s*name:\s*["']cert\.pack["']\s*\}\)/)
  })
})
