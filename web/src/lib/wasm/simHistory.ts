// SPDX-License-Identifier: Apache-2.0
// simHistory.ts — Fixed-size circular buffer for live SimSnapshot streams.
//
// Used by `useSimLoop` to keep the last N snapshots without unbounded
// memory growth. Default capacity = 12000 (≈ 2 minutes @ 100 Hz at 0.05 s
// stream rate, or 4 minutes if the loop streams every other tick).
//
// The buffer is an in-place ring; `push` overwrites the oldest entry once
// full so the loop's hot path stays allocation-free. `latest()`,
// `at(-N)`, and `toArray()` all run in O(N) without re-allocating.
//
// Determinism: the buffer is a pure data structure with no side effects
// outside its own state — which is why R5.10 property tests can check
// invariants on `useSimLoop` without faking timers.
//
// @req SR-UX-064 history depth ≥ 1 minute @ 100 Hz
import type { SnapshotJs } from './types'

const DEFAULT_CAPACITY = 12_000

export class SimHistory {
  private readonly buf: (SnapshotJs | null)[]
  private head = 0      // index where the next push will land
  private size = 0      // number of valid entries currently held
  readonly capacity: number

  constructor(capacity: number = DEFAULT_CAPACITY) {
    if (!Number.isInteger(capacity) || capacity < 1) {
      throw new Error(`SimHistory: capacity must be a positive integer (got ${capacity})`)
    }
    this.capacity = capacity
    this.buf = new Array<SnapshotJs | null>(capacity).fill(null)
  }

  /** Push a snapshot. Overwrites the oldest entry once full. */
  push(s: SnapshotJs): void {
    this.buf[this.head] = s
    this.head = (this.head + 1) % this.capacity
    if (this.size < this.capacity) this.size += 1
  }

  /** Number of stored snapshots (0..capacity). */
  get length(): number { return this.size }

  /** True iff the buffer holds at least one snapshot. */
  get hasData(): boolean { return this.size > 0 }

  /** Return the most recent snapshot, or null if empty. */
  latest(): SnapshotJs | null {
    if (this.size === 0) return null
    const idx = (this.head - 1 + this.capacity) % this.capacity
    return this.buf[idx]
  }

  /** Random access from the *end* of the buffer.
   *  ``at(-1)`` returns the latest, ``at(-N)`` the N-th most recent.
   *  Returns null if the index is out of range. */
  at(offsetFromEnd: number): SnapshotJs | null {
    if (this.size === 0) return null
    if (offsetFromEnd >= 0 || -offsetFromEnd > this.size) return null
    const idx = (this.head + offsetFromEnd + this.capacity) % this.capacity
    return this.buf[idx]
  }

  /** Snapshot the buffer in chronological order (oldest → newest).
   *  Allocates a fresh array; safe to retain. */
  toArray(): SnapshotJs[] {
    const out: SnapshotJs[] = new Array(this.size)
    if (this.size === 0) return out
    const start = (this.head - this.size + this.capacity) % this.capacity
    for (let i = 0; i < this.size; ++i) {
      const item = this.buf[(start + i) % this.capacity]
      if (item != null) out[i] = item
    }
    return out
  }

  /** Reset the buffer to empty. Does not deallocate the underlying array. */
  clear(): void {
    this.head = 0
    this.size = 0
    for (let i = 0; i < this.capacity; ++i) this.buf[i] = null
  }
}
