// @vitest-environment jsdom
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useI18n } from '@/i18n/useI18n'
import { useVerifyStore } from '@/stores/useVerifyStore'
import Page55Review from '@/views/stage5/Page55Review.vue'

const here = dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = resolve(here, '..', '..', '..', '..')
const readSrc = (rel: string) => readFileSync(resolve(WEB_ROOT, rel), 'utf-8')

let wrapper: VueWrapper | null = null

beforeEach(() => {
  const pinia = createPinia()
  setActivePinia(pinia)
  useI18n().setLocale('en')
  localStorage.clear()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.restoreAllMocks()
})

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolveText, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(reader.error ?? new Error('Failed to read Blob'))
    reader.onload = () => resolveText(String(reader.result))
    reader.readAsText(blob, 'utf-8')
  })
}

describe('Page 5.5 — exact artifact + eight-metric authority contract', () => {
  const page = readSrc('src/views/stage5/Page55Review.vue')
  const api = readSrc('src/api/verify.ts')
  const store = readSrc('src/stores/useVerifyStore.ts')
  const acceptance = readSrc('src/lib/acceptance.ts')

  it('binds all four suites to one passing aggregate job', () => {
    for (const id of ['property', 'differential', 'sentinel', 'sanitizer']) {
      expect(page).toContain(`id: '${id}'`)
    }
    expect(page).toMatch(/coherentSuitePass = computed/)
    expect(page).toContain('verify.aggregateReportCoherent')
    expect(store).toMatch(/report\.job_id !== jobId/)
    expect(store).toMatch(/draft\.value\.suites\[id\]\.jobId === jobId/)
    expect(page).toMatch(/suite\.status === 'pass'[\s\S]{0,100}suite\.jobId !== verify\.draft\.lastAggregateJobId/)
  })

  it('requires positive targets and signed GNC before aggregate Verify', () => {
    expect(page).toContain('data-testid="rise-time-target"')
    expect(page).toContain('data-testid="settling-time-target"')
    expect(page).toContain('data-testid="command-lag-target"')
    expect(page).toMatch(/runDisabled = computed[\s\S]*!gncReady\.value[\s\S]*!verify\.acceptanceTargetsValid/)
    expect(store).toMatch(/gnc\.signedAt != null && gnc\.signedHash != null && gnc\.serverId != null/)
    expect(store).toContain('extra.gnc_id = gnc.serverId!')
    expect(store).toMatch(/extra\.acceptance_targets = \{[\s\S]*rise_time_max_s[\s\S]*settling_time_max_s[\s\S]*command_to_motion_lag_max_ms/)
  })

  it('renders all eight measured metrics, limits, headroom and status', () => {
    for (const metric of [
      'rise_time_s', 'settling_time_s', 'overshoot_pct',
      'steady_state_error_pct', 'cross_coupling_pct', 'gain_margin_db',
      'phase_margin_deg', 'command_to_motion_lag_ms',
    ]) expect(acceptance).toContain(`key: '${metric}'`)
    expect(page).toContain('v-for="row in ACCEPTANCE_METRIC_ROWS"')
    expect(page).toContain('data-testid="acceptance-metrics-table"')
    expect(page).toContain("t('verifyReviewBody.measured')")
    expect(page).toContain("t('verifyReviewBody.limit')")
    expect(page).toContain("t('verifyReviewBody.headroom')")
    expect(page).toContain("t('verifyReviewBody.commandKind')")
    expect(page).toContain("t('verifyReviewBody.metricSource')")
  })

  it('blocks acceptance when evidence is absent, unevaluated, incomplete, or failing', () => {
    expect(page).toMatch(/evidence\.evaluation_status !== 'evaluated'/)
    expect(page).toMatch(/evidence\.metrics == null/)
    expect(page).toMatch(/evidence\.thresholds == null/)
    expect(page).toMatch(/!evidence\.overall_pass/)
    expect(page).toMatch(/evidence\.checks\.length !== ACCEPTANCE_METRIC_ROWS\.length/)
    expect(page).toMatch(/acceptanceCheckMap\.value\.get[\s\S]*\?\.passed === true/)
    expect(page).toMatch(/canPrepare = computed[\s\S]*acceptanceComplete\.value/)
  })

  it('uses two-step preparation and signs its id plus expected digest', () => {
    expect(api).toContain('/signing-payload')
    expect(api).toContain('preparation_id: preparationId')
    expect(api).toContain('expected_payload_sha256: expectedPayloadSha256')
    expect(page).toContain('data-testid="prepare-signing-payload-button"')
    expect(page).toContain('data-testid="signing-payload-acknowledgement"')
    expect(page).toContain('data-testid="verify-sign-button"')
    expect(page).toMatch(/canSign = computed[\s\S]*verify\.signingPayload !== null[\s\S]*artifactOpened\.value[\s\S]*verify\.signingAcknowledged/)
  })

  it('displays, copies, and downloads canonical_json without browser serialization', () => {
    expect((page.match(/verify\.signingPayload\??\.canonical_json/g) ?? []).length).toBeGreaterThanOrEqual(3)
    expect(page).toMatch(/navigator\.clipboard\.writeText\(canonical\)/)
    expect(page).toMatch(/new Blob\(\[canonical\], \{ type: 'application\/json;charset=utf-8' \}\)/)
    expect(page).toContain("anchor.download = 'verify.canonical.json'")
    expect(page).toContain('<code>{{ verify.signingPayload.canonical_json }}</code>')
    expect(page).not.toContain('JSON.stringify')
    expect(page).not.toContain('verifyDraftToYaml')
    expect(page).not.toContain('ApprovalGate')
    expect(page).toContain('data-testid="canonical-artifact-disclosure"')
    expect(page).toContain('@toggle="markArtifactOpened"')
  })

  it('puts the decision summary first and includes durable Fleet authority', () => {
    expect(page.indexOf('data-testid="verify-readiness-summary"')).toBeLessThan(page.indexOf('data-testid="verify-run-setup"'))
    expect(page).toMatch(/fleetPass = computed[\s\S]*fleetAcceptance\.jobId !== null[\s\S]*fleetAcceptance\.status === 'pass'/)
    expect(page).toMatch(/canPrepare = computed[\s\S]*fleetPass\.value[\s\S]*coherentSuitePass\.value/)
    expect(page).toContain("t('verifyReviewBody.fleetGate')")
  })

  it('shows digest, byte count, actor, time, algorithm, and preparation id beside bytes', () => {
    for (const field of ['payload_sha256', 'byte_length', 'prepared_by', 'prepared_at', 'signed_hash_algorithm_version', 'preparation_id']) {
      expect(page).toContain(`verify.signingPayload.${field}`)
    }
    expect(page).toContain('data-testid="canonical-payload-metadata"')
    expect(page).toContain('data-testid="canonical-json-bytes"')
  })

  it('invalidates stale preparation and restores durable report authority from server', () => {
    expect(store).toMatch(/function clearSigningPreparation[\s\S]*signingPayload\.value = null[\s\S]*signingAcknowledged\.value = false/)
    expect(store).toMatch(/case 'done': \{[\s\S]*clearSigningPreparation\(\)/)
    expect(store).toMatch(/catch \(e\) \{[\s\S]*clearSigningPreparation\(\)/)
    expect(page).toContain('verify.hydrateFromServer()')
  })

  it('keeps metric evidence bounded without a wide table or horizontal-scroll workaround', () => {
    expect(page).toContain('min-w-0')
    expect(page).toContain('max-w-full overflow-auto')
    expect(page).toContain('lg:grid-cols-2')
    expect(page).not.toContain('min-w-[42rem]')
    expect(page).not.toContain('<table')
    expect(page).not.toContain('overflow-x-auto')
    expect(page).toContain('dir="ltr"')
    expect(page).toContain('v-if="verify.signError"')
    expect(page).toContain('aria-live="assertive"')
  })

  it('mounts the page and preserves Arabic plus emoji across render, clipboard, and download bytes', async () => {
    const canonicalJson = '{"operator":"مُشغّل","note":"إطلاق 🚀"}'
    const utf8ByteLength = new TextEncoder().encode(canonicalJson).byteLength
    const verify = useVerifyStore()
    vi.spyOn(verify, 'hydrateFromServer').mockResolvedValue(undefined)
    verify.signingPayload = {
      preparation_id: 'prep-exact-1',
      job_id: 'job-exact-1',
      canonical_json: canonicalJson,
      payload_sha256: 'a'.repeat(64),
      byte_length: utf8ByteLength,
      prepared_at: 1_750_000_000,
      prepared_by: 'operator',
      signed_hash_algorithm_version: 3,
    }

    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })
    const createObjectURL = vi.fn((_blob: Blob) => 'blob:verify-canonical')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: createObjectURL,
    })
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true,
      value: revokeObjectURL,
    })

    wrapper = mount(Page55Review)
    await flushPromises()

    expect(wrapper.get('[data-testid="canonical-json-bytes"]').element.textContent).toBe(canonicalJson)
    expect(wrapper.get('[data-testid="canonical-payload-metadata"]').text()).toContain(String(utf8ByteLength))

    await wrapper.get('[data-testid="copy-canonical-json"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledOnce()
    expect(writeText).toHaveBeenCalledWith(canonicalJson)

    const nativeCreateElement = document.createElement.bind(document)
    const anchorClick = vi.fn()
    let downloadAnchor: HTMLAnchorElement | null = null
    vi.spyOn(document, 'createElement').mockImplementation((tagName: string) => {
      const element = nativeCreateElement(tagName)
      if (tagName === 'a') {
        downloadAnchor = element as HTMLAnchorElement
        downloadAnchor.click = anchorClick
      }
      return element
    })

    await wrapper.get('[data-testid="download-canonical-json"]').trigger('click')
    expect(createObjectURL).toHaveBeenCalledOnce()
    expect(anchorClick).toHaveBeenCalledOnce()
    expect(downloadAnchor).not.toBeNull()
    expect((downloadAnchor as unknown as HTMLAnchorElement).download).toBe('verify.canonical.json')

    const downloadedBlob = createObjectURL.mock.calls[0]?.[0] as Blob
    expect(downloadedBlob.type).toBe('application/json;charset=utf-8')
    const downloadedText = await readBlob(downloadedBlob)
    expect(downloadedText).toBe(canonicalJson)
    expect(new TextEncoder().encode(downloadedText).byteLength).toBe(utf8ByteLength)
  })
})
