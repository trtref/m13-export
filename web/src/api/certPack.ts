/**
 * R3.12 — Historical certification-pack archive API client.
 *
 * Phase 0B containment keeps only read/download access to already-existing
 * bundles. New release evidence must be produced by the replacement release
 * workflow; this client intentionally exposes no generation mutation.
 *
 * @req SR-UX-CERT-EXPORT-001
 */
import { api } from './client'

// ─────────────────────────────────────────────────────────────────────
// Types
// ─────────────────────────────────────────────────────────────────────

export interface SectionInfo {
  name: string
  filename: string
  included: boolean
  required: boolean
  dal: string
  description: string
  sha256?: string | null
  size_bytes: number
  signature?: string | null
}

export interface CertPackListEntry {
  artifact_id: string
  project: string
  generated_at: string
  size_bytes: number
  sections_included: number
  sections_signed: number
  standards: string[]
  has_pdfa: boolean
}

export interface CertPackListResponse {
  bundles: CertPackListEntry[]
}

export interface CertPackManifest {
  artifact_id: string
  project: string
  generated_at: string
  generator_version?: string
  git?: Record<string, unknown>
  standards?: string[]
  sections?: SectionInfo[]
  [key: string]: unknown
}

// ─────────────────────────────────────────────────────────────────────
// Historical read endpoints
// ─────────────────────────────────────────────────────────────────────

export async function listCertPacks(): Promise<CertPackListResponse> {
  const r = await api.get<CertPackListResponse>('/cert_pack/list')
  return r.data
}

export async function fetchCertPackManifest(
  artifactId: string,
): Promise<CertPackManifest> {
  const r = await api.get<CertPackManifest>(
    `/cert_pack/manifest/${encodeURIComponent(artifactId)}`,
  )
  return r.data
}

/** Fetch an archived ZIP through the authenticated API client. */
export async function fetchCertPackArchive(artifactId: string): Promise<Blob> {
  const response = await api.get<Blob>(
    `/cert_pack/download/${encodeURIComponent(artifactId)}`,
    { responseType: 'blob' },
  )
  return response.data
}

/**
 * Fetch the PDF/A report through the authenticated API client. Use only when
 * `has_pdfa` is true on the bundle entry; otherwise the server returns 404.
 *
 * R3.12.5 / SR-CERT-PDFA-001
 */
export async function fetchCertPackPdf(artifactId: string): Promise<Blob> {
  const response = await api.get<Blob>(
    `/cert_pack/pdf/${encodeURIComponent(artifactId)}`,
    { responseType: 'blob' },
  )
  return response.data
}
