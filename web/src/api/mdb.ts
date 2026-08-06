/**
 * MDB (Mission Database) API client — J-R3.15.9.
 *
 * Mirrors `py_glue/m13_py/server/mdb.py` and is the **first UI consumer**
 * of the MDB single-source-of-truth (SR-MDB-001). All catalog data
 * (parameters, commands, algorithms) flows from /api/mdb/* — no local
 * mocks, no hardcoded copies, no client-side schemas.
 *
 * Per `.windsurfrules` Rule #1 (Backend-First) the UI must consume only
 * what the backend exposes; per Rule #3 (Backend = SoT for DAL ≥ B) the
 * `/validate` endpoints are **synchronous-confirm** — UI never trusts
 * an out-of-range value until the backend has accepted it.
 *
 * @req SR-MDB-001 single source of truth — UI consumes MDB through the router
 * @req SR-MDB-007 algorithm catalog browse + filter
 */
import { api } from './client'

// ---- Shared primitives ----------------------------------------------------

export type Dal = 'A' | 'B' | 'C' | 'D'

export type AlgorithmKind = 'guidance' | 'control' | 'navigation' | 'allocation'

export type AlgorithmAvailability =
  | 'available'
  | 'beta'
  | 'experimental'
  | 'deprecated'

/**
 * Board hardware slot kinds (R3.15.7 — SR-MDB-008).
 * Mirrors the enum frozen by `mdb_codegen.py` `VALID_COMPONENT_KINDS`.
 */
export type ComponentKind =
  | 'fc'
  | 'imu'
  | 'gps'
  | 'baro'
  | 'mag'
  | 'pitot'
  | 'seeker'
  | 'servo'
  | 'pyro'
  | 'power'
  | 'battery'
  | 'comms'
  | 'storage'

/**
 * SemVer triplet — backend ships it as a tuple, FastAPI serialises it
 * as a JSON array of three integers.
 */
export type SchemaVersion = readonly [number, number, number]

// ---- Health ---------------------------------------------------------------

export interface MdbHealth {
  schema_sha256: string
  schema_version: SchemaVersion
  parameter_count: number
  command_count: number
  algorithm_count: number
  component_count: number
}

// ---- Parameters -----------------------------------------------------------

export interface ParameterMeta {
  name: string
  type: string
  unit: string
  /** Optional [min, max] range. Backend may emit null if unbounded. */
  range: readonly [number, number] | null
  dal: Dal
  category: string
  rate_hz: number
  srs_refs: string[]
  description_en: string
  description_ar: string
}

// ---- Commands -------------------------------------------------------------

export interface CommandArg {
  name: string
  type: string
  range?: readonly [number, number] | null
  values?: string[]
  max_length?: number | null
}

export interface CommandMeta {
  name: string
  args: CommandArg[]
  verification_required: boolean
  dal: Dal
  srs_refs: string[]
  description_en: string
  description_ar: string
}

// ---- Algorithms -----------------------------------------------------------

export interface AlgorithmMeta {
  id: string
  kind: AlgorithmKind
  label: string
  availability: AlgorithmAvailability
  dal: Dal
  /** Empty for non-guidance algorithms (validated by backend). */
  phases: string[]
  srs_refs: string[]
  description_en: string
  description_ar: string
}

// ---- Components (R3.15.7) -------------------------------------------------

export interface ComponentMeta {
  id: string
  kind: ComponentKind
  label: string
  dal: Dal
  srs_refs: string[]
  description_en: string
  description_ar: string
}

// ---- Validation -----------------------------------------------------------

export interface ValidateResponse {
  ok: boolean
  detail: string | null
  parameter: ParameterMeta | null
}

export interface ValidateCommandResponse {
  ok: boolean
  detail: string | null
  command: CommandMeta | null
}

// ---- Endpoints ------------------------------------------------------------

export async function getHealth(): Promise<MdbHealth> {
  const { data } = await api.get<MdbHealth>('/mdb/health')
  return data
}

export interface ParametersFilter {
  category?: string
  dal?: Dal
}

export async function listParameters(
  filter: ParametersFilter = {},
): Promise<ParameterMeta[]> {
  const params: Record<string, string> = {}
  if (filter.category) params.category = filter.category
  if (filter.dal) params.dal = filter.dal
  const { data } = await api.get<ParameterMeta[]>('/mdb/parameters', { params })
  return data
}

export async function getParameter(name: string): Promise<ParameterMeta> {
  const { data } = await api.get<ParameterMeta>(
    `/mdb/parameter/${encodeURIComponent(name)}`,
  )
  return data
}

export async function listCategories(): Promise<string[]> {
  const { data } = await api.get<string[]>('/mdb/categories')
  return data
}

export interface CommandsFilter {
  dal?: Dal
}

export async function listCommands(
  filter: CommandsFilter = {},
): Promise<CommandMeta[]> {
  const params: Record<string, string> = {}
  if (filter.dal) params.dal = filter.dal
  const { data } = await api.get<CommandMeta[]>('/mdb/commands', { params })
  return data
}

export async function getCommand(name: string): Promise<CommandMeta> {
  const { data } = await api.get<CommandMeta>(
    `/mdb/command/${encodeURIComponent(name)}`,
  )
  return data
}

export interface AlgorithmsFilter {
  kind?: AlgorithmKind
  dal?: Dal
  availability?: AlgorithmAvailability
}

export async function listAlgorithms(
  filter: AlgorithmsFilter = {},
): Promise<AlgorithmMeta[]> {
  const params: Record<string, string> = {}
  if (filter.kind) params.kind = filter.kind
  if (filter.dal) params.dal = filter.dal
  if (filter.availability) params.availability = filter.availability
  const { data } = await api.get<AlgorithmMeta[]>('/mdb/algorithms', { params })
  return data
}

export async function getAlgorithm(id: string): Promise<AlgorithmMeta> {
  const { data } = await api.get<AlgorithmMeta>(
    `/mdb/algorithm/${encodeURIComponent(id)}`,
  )
  return data
}

export interface ComponentsFilter {
  kind?: ComponentKind
  dal?: Dal
}

export async function listComponents(
  filter: ComponentsFilter = {},
): Promise<ComponentMeta[]> {
  const params: Record<string, string> = {}
  if (filter.kind) params.kind = filter.kind
  if (filter.dal) params.dal = filter.dal
  const { data } = await api.get<ComponentMeta[]>('/mdb/components', { params })
  return data
}

export async function getComponent(id: string): Promise<ComponentMeta> {
  const { data } = await api.get<ComponentMeta>(
    `/mdb/component/${encodeURIComponent(id)}`,
  )
  return data
}

export async function validateValue(
  name: string,
  value: unknown,
): Promise<ValidateResponse> {
  const { data } = await api.post<ValidateResponse>('/mdb/validate', { name, value })
  return data
}

export async function validateCommand(
  name: string,
  args: Record<string, unknown> = {},
): Promise<ValidateCommandResponse> {
  const { data } = await api.post<ValidateCommandResponse>('/mdb/validate_command', {
    name,
    args,
  })
  return data
}

// ---- Pure UI helpers (no I/O) --------------------------------------------

export const DAL_TONE: Record<Dal, string> = {
  A: 'bg-rose-900/40 text-rose-300 border-rose-700',
  B: 'bg-amber-900/40 text-amber-200 border-amber-700',
  C: 'bg-sky-900/40 text-sky-200 border-sky-700',
  D: 'bg-slate-800 text-slate-300 border-slate-600',
}

export const AVAILABILITY_TONE: Record<AlgorithmAvailability, string> = {
  available: 'bg-emerald-900/40 text-emerald-300 border-emerald-700',
  beta: 'bg-cyan-900/40 text-cyan-300 border-cyan-700',
  experimental: 'bg-violet-900/40 text-violet-300 border-violet-700',
  deprecated: 'bg-zinc-800 text-zinc-400 border-zinc-600',
}

/**
 * Visual tone per component kind — used in the MDB Browser components
 * tab. Sensors share a cool palette; actuators / safety-critical share
 * warm/red; storage + comms stay neutral.
 */
export const COMPONENT_KIND_TONE: Record<ComponentKind, string> = {
  fc: 'bg-indigo-900/50 text-indigo-200 border-indigo-700',
  imu: 'bg-sky-900/40 text-sky-200 border-sky-700',
  gps: 'bg-cyan-900/40 text-cyan-200 border-cyan-700',
  baro: 'bg-teal-900/40 text-teal-200 border-teal-700',
  mag: 'bg-emerald-900/40 text-emerald-200 border-emerald-700',
  pitot: 'bg-blue-900/40 text-blue-200 border-blue-700',
  seeker: 'bg-fuchsia-900/40 text-fuchsia-200 border-fuchsia-700',
  servo: 'bg-amber-900/40 text-amber-200 border-amber-700',
  pyro: 'bg-rose-900/50 text-rose-200 border-rose-700',
  power: 'bg-yellow-900/40 text-yellow-200 border-yellow-700',
  battery: 'bg-lime-900/40 text-lime-200 border-lime-700',
  comms: 'bg-violet-900/40 text-violet-200 border-violet-700',
  storage: 'bg-zinc-800 text-zinc-300 border-zinc-600',
}

/** Format a parameter rate in Hz — emit `—` for static/event-driven values. */
export function formatRate(rateHz: number): string {
  if (rateHz <= 0) return '—'
  return `${rateHz} Hz`
}

/**
 * Format a SemVer tuple as `1.2.3`.
 */
export function formatSchemaVersion(v: SchemaVersion): string {
  return `${v[0]}.${v[1]}.${v[2]}`
}

/**
 * Compact a SHA-256 hex digest for headline display: `a1b2c3d4…7890`.
 * Returns the input unchanged if shorter than 12 chars.
 */
export function shortSha(sha: string): string {
  if (sha.length < 16) return sha
  return `${sha.slice(0, 8)}…${sha.slice(-4)}`
}

/**
 * Format a numeric range tuple — used by both parameter and command-arg
 * detail panels. Returns `—` for null / undefined ranges so the UI never
 * shows a literal `null`.
 */
export function formatRange(
  range: readonly [number, number] | null | undefined,
  unit: string = '',
): string {
  if (!range) return '—'
  const [lo, hi] = range
  const suffix = unit ? ` ${unit}` : ''
  return `[${lo}, ${hi}]${suffix}`
}
