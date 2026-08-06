import type { StageId } from './stages'

/**
 * Per-stage artifact status — see DESIGN_VISION §15.4.
 */
export type ArtifactStatus =
  | 'locked' // upstream not approved yet
  | 'pending' // accessible, untouched
  | 'active' // currently being edited (route active)
  | 'approved' // ✓ signed
  | 'invalidated' // ⚠ was approved, an upstream changed

/**
 * Snapshot of an artifact's persisted state.
 * Mirrors `${stage}.yaml` plus a hash chain (DESIGN_VISION §15.4 sec. "Hash chain").
 */
export interface ArtifactState {
  /** Current display status. */
  status: ArtifactStatus
  /** SHA-256 of the most recent edit (null if never committed). */
  contentHash: string | null
  /**
   * Client-side `hashArtifact` (stableStringify SHA-256) of the payload at
   * the moment it was last signed — the baseline for stale detection.
   *
   * Distinct from `contentHash` on purpose: when a stage seals via the
   * server (`serverSign`), `contentHash` holds the SERVER's canonical hash
   * (`_draft_hash` over the Pydantic record) which is computed by a
   * DIFFERENT function over a DIFFERENT object than the in-browser draft.
   * Comparing the live client hash against the server hash therefore
   * NEVER matches and falsely flags "payload changed" right after every
   * sign. Stale detection must compare client-hash-now against
   * client-hash-at-sign — both stored here. Null until first signed.
   */
  signedPayloadHash: string | null
  /**
   * Pinned hashes of every upstream artifact at the time *this* one was last
   * approved. Used by the cascade algorithm to detect drift.
   */
  upstreamHashes: Partial<Record<StageId, string>>
  /** ISO-8601 timestamp of approval, null otherwise. */
  approvedAt: string | null
  /** Display name / role of approver, null until signed. */
  approvedBy: string | null
  /** Cryptographic signature placeholder (real Ed25519 in §15.6). */
  signature: string | null
  /** Plain-text reason set when status flipped to `invalidated`. */
  invalidationReason: string | null
}

export function freshArtifactState(): ArtifactState {
  return {
    status: 'locked',
    contentHash: null,
    signedPayloadHash: null,
    upstreamHashes: {},
    approvedAt: null,
    approvedBy: null,
    signature: null,
    invalidationReason: null,
  }
}
