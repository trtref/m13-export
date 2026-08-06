import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import type { ArtifactState, ArtifactStatus } from '@/types/dependencies'
import { freshArtifactState } from '@/types/dependencies'
import type { StageId } from '@/types/stages'
import { STAGES } from '@/types/stages'

/**
 * Dependency DAG — encodes which stage's artifact must be approved before
 * the next becomes accessible (DESIGN_VISION §15.4).
 *
 *      vehicle ──┬──► mission ──► gnc ──┬──► execution (contained history)
 *                │                      └──► simulate ──► verify ─────────────┐
 *                ├──► hardware ──────────────────────────┐      │
 *                                                        └──► validate ──► burn ──► calibration
 *
 * Edges are stored as `dependsOn` (upstream → required for) so cascade
 * invalidation can walk **downstream**.
 */
const DEPENDS_ON: Readonly<Record<StageId, readonly StageId[]>> = Object.freeze({
  vehicle: [],
  mission: ['vehicle'],
  gnc: ['vehicle', 'mission'],
  execution: ['gnc'],
  // Simulation consumes the signed scenario + GNC design.  The contained
  // FlightExecutionPackage v2 authoring lifecycle is not an authority edge.
  simulate: ['mission', 'gnc'],
  verify: ['simulate'],
  hardware: ['vehicle'],
  validate: ['verify', 'hardware'],
  burn: ['validate'],
  calibration: ['burn'],
})

const STORAGE_KEY = 'jihad.deps.v2'
const CONTAINED_STAGES: ReadonlySet<StageId> = new Set(['execution', 'burn'])

export const useDependenciesStore = defineStore('dependencies', () => {
  // ── State ────────────────────────────────────────────────────────────────
  const artifacts = ref<Record<StageId, ArtifactState>>(loadFromStorage())
  const activeStageId = ref<StageId | null>(null)

  // ── Helpers ──────────────────────────────────────────────────────────────
  function persist() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(artifacts.value))
    } catch {
      /* ignore — localStorage may be disabled */
    }
  }

  function get(id: StageId): ArtifactState {
    return artifacts.value[id]
  }

  /** Direct upstream stages (those `id` depends on). */
  function upstreamOf(id: StageId): readonly StageId[] {
    return DEPENDS_ON[id]
  }

  /** Direct downstream stages (those that depend on `id`). */
  function downstreamOf(id: StageId): StageId[] {
    return STAGES.filter((s) => DEPENDS_ON[s.id].includes(id)).map((s) => s.id)
  }

  /**
   * Transitive downstream — every stage reachable through `dependsOn` edges.
   * Returned in topological order (closest first).
   */
  function transitiveDownstream(id: StageId): StageId[] {
    const out: StageId[] = []
    const seen = new Set<StageId>()
    const queue: StageId[] = [...downstreamOf(id)]
    while (queue.length > 0) {
      const next = queue.shift()!
      if (seen.has(next)) continue
      seen.add(next)
      out.push(next)
      for (const d of downstreamOf(next)) queue.push(d)
    }
    return out
  }

  // ── Status derivation ────────────────────────────────────────────────────

  /** True when every upstream is `approved`. */
  function isAccessible(id: StageId): boolean {
    return upstreamOf(id).every((u) => artifacts.value[u].status === 'approved')
  }

  /**
   * Read-time status: `active` overrides whatever is stored (we don't mutate
   * stored state for transient route activation).
   */
  function statusOf(id: StageId): ArtifactStatus {
    if (id === activeStageId.value) {
      // Active stage: keep the badge "active" only if it's at least pending.
      const stored = artifacts.value[id].status
      if (stored === 'locked') return 'locked' // can't become active if locked
      return 'active'
    }
    const stored = artifacts.value[id].status
    if (stored === 'locked' && isAccessible(id)) return 'pending'
    return stored
  }

  // ── Mutations ────────────────────────────────────────────────────────────

  function setActive(id: StageId | null) {
    activeStageId.value = id
    // When entering a stage, promote any "locked-but-accessible" artifact to "pending".
    if (id && artifacts.value[id].status === 'locked' && isAccessible(id)) {
      artifacts.value[id].status = 'pending'
      persist()
    }
  }

  /**
   * Records that the user has edited (committed but not yet signed) the artifact
   * for this stage. Triggers cascade invalidation of every transitive downstream
   * artifact whose pinned upstream hash no longer matches.
   */
  function commitArtifact(id: StageId, contentHash: string) {
    if (CONTAINED_STAGES.has(id)) {
      throw new Error(
        `Cannot commit ${id}: flight_execution_v2_contained.`,
      )
    }
    const state = artifacts.value[id]
    // No-op: the operator hit "save" but didn't actually change
    // anything. Bailing out keeps the cascade idempotent and avoids
    // gratuitously invalidating downstream approvals.
    if (state.contentHash === contentHash) return
    state.contentHash = contentHash
    // If this stage was approved, edits revoke the signature.
    if (state.status === 'approved') {
      state.status = 'pending'
      state.approvedAt = null
      state.approvedBy = null
      state.signature = null
      // The stale-detection baseline belongs to the revoked signature —
      // drop it so a fresh sign re-establishes it (avoids a dangling
      // baseline that no longer maps to any approval).
      state.signedPayloadHash = null
    }
    cascadeInvalidate(id, `${id} content changed`)
    persist()
  }

  /**
   * Walks the DAG and marks every stage that depended on `changedStage`
   * as invalidated. Implemented as a recursive DFS (per DESIGN_VISION
   * §15.4 algorithm) so the invalidation propagates *through*
   * intermediate stages — e.g. editing `vehicle` invalidates `simulate`
   * (direct), and because `simulate` is now invalidated we also
   * invalidate `verify` (which only pinned `simulate`), and so on.
   *
   * The recursion short-circuits when a downstream artifact has no
   * pin for the upstream we're checking (it was never approved with
   * that upstream pinned), so the walk terminates cleanly at every
   * fresh leaf.
   */
  function cascadeInvalidate(changedStage: StageId, reason: string) {
    // We seed the BFS frontier with the changed stage. For each stage
    // popped, we walk its direct downstreams and invalidate any that
    // pinned an upstream which is now invalidated (or whose own
    // pinned hash mismatches the upstream's current hash). Newly
    // invalidated stages are pushed onto the frontier so the cascade
    // ripples through every transitive downstream.
    const frontier: StageId[] = [changedStage]
    const enqueued = new Set<StageId>([changedStage])

    while (frontier.length > 0) {
      const upstream = frontier.shift() as StageId
      const upHash = artifacts.value[upstream].contentHash
      const upStatus = artifacts.value[upstream].status

      for (const dn of downstreamOf(upstream)) {
        const pinned = artifacts.value[dn].upstreamHashes[upstream]
        if (pinned === undefined) continue

        // A downstream is broken when either:
        //   • the pinned hash no longer matches (`upstream` was
        //     edited), OR
        //   • `upstream` itself is now invalidated (so even if the
        //     hash technically matches, the chain of trust is cut).
        const driftedHash = pinned !== upHash
        const upstreamBroken = upStatus === 'invalidated' || upStatus === 'pending'
        if (!driftedHash && !upstreamBroken) continue

        const dnState = artifacts.value[dn]
        const wasApproved = dnState.status === 'approved'
        if (wasApproved) {
          dnState.status = 'invalidated'
          dnState.approvedAt = null
          dnState.signature = null
        }
        dnState.invalidationReason = reason

        if (!enqueued.has(dn)) {
          enqueued.add(dn)
          frontier.push(dn)
        }
      }
    }
  }

  /**
   * Marks an artifact as approved (signed). Captures the hash of every upstream
   * at the moment of approval — these are the pins that future cascade checks
   * compare against.
   *
   * `signedPayloadHash` is the CLIENT-side `hashArtifact` of the payload at
   * sign time. It is the baseline the ApprovalGate compares the live client
   * hash against to decide "payload changed since sign" — it must NOT be the
   * server's canonical hash (see `ArtifactState.signedPayloadHash`). When the
   * caller omits it the gate falls back to "not stale" (an approved artifact
   * with no client baseline, e.g. one loaded from an older persisted state).
   */
  function signArtifact(
    id: StageId,
    signedBy: string,
    signature: string,
    signedPayloadHash: string | null = null,
  ) {
    if (CONTAINED_STAGES.has(id)) {
      throw new Error(
        `Cannot sign ${id}: flight_execution_v2_contained.`,
      )
    }
    const state = artifacts.value[id]
    if (state.contentHash === null) {
      throw new Error(`Cannot sign ${id}: artifact has no committed content yet.`)
    }
    if (!isAccessible(id)) {
      throw new Error(`Cannot sign ${id}: upstream artifacts not all approved.`)
    }
    // Pin upstream hashes
    const pins: Partial<Record<StageId, string>> = {}
    for (const u of upstreamOf(id)) {
      const upHash = artifacts.value[u].contentHash
      if (upHash) pins[u] = upHash
    }
    state.upstreamHashes = pins
    state.status = 'approved'
    state.approvedAt = new Date().toISOString()
    state.approvedBy = signedBy
    state.signature = signature
    state.signedPayloadHash = signedPayloadHash
    state.invalidationReason = null
    persist()
  }

  /**
   * Revoke a locally-approved dependency entry when an authoritative
   * backend seal no longer exists. This is intentionally narrower than
   * `commitArtifact`: the payload did not change; the trust anchor did.
   */
  function invalidateArtifact(id: StageId, reason: string) {
    const state = artifacts.value[id]
    const wasApproved = state.status === 'approved'
    if (wasApproved) {
      state.status = 'invalidated'
      state.approvedAt = null
      state.signature = null
      state.signedPayloadHash = null
    } else if (state.status === 'locked') {
      state.status = isAccessible(id) ? 'pending' : 'locked'
    }
    state.invalidationReason = reason
    cascadeInvalidate(id, reason)
    persist()
  }

  /** Reset everything — useful for tests / dev panel. */
  function resetAll() {
    artifacts.value = makeFreshArtifacts()
    activeStageId.value = null
    persist()
  }

  // ── Derived ──────────────────────────────────────────────────────────────
  const allApproved = computed(() =>
    STAGES.every((s) => artifacts.value[s.id].status === 'approved'),
  )
  const approvedCount = computed(
    () => STAGES.filter((s) => artifacts.value[s.id].status === 'approved').length,
  )
  const invalidatedCount = computed(
    () => STAGES.filter((s) => artifacts.value[s.id].status === 'invalidated').length,
  )

  return {
    // state
    artifacts,
    activeStageId,
    // derived
    allApproved,
    approvedCount,
    invalidatedCount,
    // queries
    get,
    statusOf,
    isAccessible,
    upstreamOf,
    downstreamOf,
    transitiveDownstream,
    // mutations
    setActive,
    commitArtifact,
    signArtifact,
    invalidateArtifact,
    resetAll,
  }
})

// ──────────────────────────────────────────────────────────────────────────────
// Storage helpers
// ──────────────────────────────────────────────────────────────────────────────

function makeFreshArtifacts(): Record<StageId, ArtifactState> {
  const out: Partial<Record<StageId, ArtifactState>> = {}
  for (const s of STAGES) out[s.id] = freshArtifactState()
  return out as Record<StageId, ArtifactState>
}

function loadFromStorage(): Record<StageId, ArtifactState> {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return makeFreshArtifacts()
    const parsed = JSON.parse(raw) as Partial<Record<StageId, ArtifactState>>
    const out = makeFreshArtifacts()
    for (const s of STAGES) {
      const stored = parsed[s.id]
      if (stored) out[s.id] = { ...freshArtifactState(), ...stored }
    }
    // Contained lifecycle stages can never regain authority from browser
    // persistence.  History remains server-backed and read-only.
    for (const id of CONTAINED_STAGES) out[id] = freshArtifactState()
    return out
  } catch {
    return makeFreshArtifacts()
  }
}
