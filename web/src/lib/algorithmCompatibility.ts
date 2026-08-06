/**
 * R7.4.3 — Algorithm-board compatibility filter.
 * @req SR-UI-CAPABILITY-FILTER-001
 */

export type BoardProfile = 'mcu' | 'linux' | 'accelerated'

const BOARD_PROFILES: Record<string, BoardProfile> = {
  'pixhawk-6x': 'mcu',
  'micoair-h743': 'mcu',
}

const PROFILE_EXCLUSIONS: Record<string, BoardProfile[]> = {
  'ukf15': ['mcu'],
  'nmpc': ['mcu'],
  'lmpc': ['mcu'],
  'factor-graph': ['mcu'],
}

export function getBoardProfile(boardId: string): BoardProfile {
  return BOARD_PROFILES[boardId] ?? 'mcu'
}

export function isAlgorithmCompatible(
  algorithmId: string,
  boardId: string,
): boolean {
  const profile = getBoardProfile(boardId)
  const exclusions = PROFILE_EXCLUSIONS[algorithmId]
  if (!exclusions) return true
  return !exclusions.includes(profile)
}

export function getIncompatibilityReason(
  algorithmId: string,
  boardId: string,
): string | null {
  const profile = getBoardProfile(boardId)
  const exclusions = PROFILE_EXCLUSIONS[algorithmId]
  if (!exclusions || !exclusions.includes(profile)) return null
  const needed = exclusions.includes('mcu')
    ? 'linux or accelerated'
    : 'different'
  return `${algorithmId} requires a ${needed} profile; ${boardId} is ${profile}`
}

export function filterCompatibleAlgorithms<
  T extends { value: string },
>(algorithms: T[], boardId: string): T[] {
  return algorithms.filter((a) => isAlgorithmCompatible(a.value, boardId))
}

export function annotateAlgorithms<
  T extends { value: string },
>(
  algorithms: T[],
  boardId: string,
): (T & { compatible: boolean; reason: string | null })[] {
  return algorithms.map((a) => ({
    ...a,
    compatible: isAlgorithmCompatible(a.value, boardId),
    reason: getIncompatibilityReason(a.value, boardId),
  }))
}
