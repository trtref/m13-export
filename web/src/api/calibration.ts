// SPDX-License-Identifier: Apache-2.0
// web/src/api/calibration.ts
//
// J-PIPELINE.E2E.CAL-K5-PUSH-UI — REST client for the calibration push UI.
//
// The CalibrationView Vue page invokes the Stage 9 CAL endpoints:
//
//   1. POST /api/calibration/start   — begin the operator workflow
//   2. POST /api/calibration/finish  — verify the 6 steps and push CAL
//   3. POST /api/calibration/flash   — K3/K4 direct CAL writer backend

import { api } from './client'

export type CalibrationStepId =
  | 'connect'
  | 'gyro'
  | 'accel'
  | 'mag'
  | 'baro_pitot'
  | 'review'

export interface CalibrationStartRequest {
  flightId: string
  boardId: string
  method?: 'dfu' | 'swd' | 'px4' | 'can'
  port?: string
  operatorId?: string
}

export interface CalibrationStep {
  id: CalibrationStepId
  label: string
  detail: string
  required: boolean
}

export interface CalibrationStartResponse {
  sessionId: string
  flightId: string
  boardId: string
  method: string
  port: string
  startedAt: string
  steps: CalibrationStep[]
  flashAddress: string
  auditId: string
}

export interface CalibrationFlashRequest {
  boardId: string
  method?: 'dfu' | 'swd' | 'px4' | 'can'
  port?: string
  operatorId?: string
  gyroBiasRadS?: [number, number, number]
  accelBiasMS2?: [number, number, number]
  accelScale?: [number, number, number]
  imuTempC?: number
  magHardIronUt?: [number, number, number]
  magSoftIron?:
    | [number, number, number, number, number, number, number, number, number]
    | [[number, number, number], [number, number, number], [number, number, number]]
  baroOffsetPa?: number
  pitotZeroPa?: number
  calibratedAtUnixS?: number
  // J-AUH Phase 4 (2026-06-21): `signatureHex` removed — the server is the
  // sole Ed25519 signer (Axiom 3b / Rule #87). The backend now 422s on any
  // request carrying `signatureHex` (model `extra="forbid"`).
  allowStructuralSignature?: boolean
  verifyAfterWrite?: boolean
}

export interface CalibrationFinishRequest extends CalibrationFlashRequest {
  sessionId: string
  flightId: string
  completedSteps: CalibrationStepId[]
  notes?: string
}

export interface CalibrationFlashResponse {
  status: 'ok'
  boardId: string
  method: string
  address: string
  bytesWritten: number
  crc32: string
  verifyOk: boolean
  verifySkipped: boolean
  dryRun: boolean
  auditId: string
  signatureMode: string
  keyFingerprint: string
  detail: string
}

export interface CalibrationFinishResponse {
  status: 'ok'
  sessionId: string
  flightId: string
  completedSteps: CalibrationStepId[]
  flash: CalibrationFlashResponse
}

export function stepFallbackLabel(step: CalibrationStepId): string {
  switch (step) {
    case 'connect':
      return 'Connect board'
    case 'gyro':
      return 'Gyro bias'
    case 'accel':
      return 'Accel six-position'
    case 'mag':
      return 'Mag ellipsoid'
    case 'baro_pitot':
      return 'Baro and pitot zero'
    case 'review':
      return 'Review and push'
  }
}

export const calibrationApi = {
  async start(req: CalibrationStartRequest): Promise<CalibrationStartResponse> {
    const r = await api.post<CalibrationStartResponse>(
      '/calibration/start',
      req,
    )
    return r.data
  },

  async finish(req: CalibrationFinishRequest): Promise<CalibrationFinishResponse> {
    const r = await api.post<CalibrationFinishResponse>(
      '/calibration/finish',
      req,
    )
    return r.data
  },

  /** Persist a complete CalibrationRecord to the board CAL partition. */
  async flash(req: CalibrationFlashRequest): Promise<CalibrationFlashResponse> {
    const r = await api.post<CalibrationFlashResponse>(
      '/calibration/flash',
      req,
    )
    return r.data
  },
}

export default calibrationApi
