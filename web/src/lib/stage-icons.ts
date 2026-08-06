import type { Component } from 'vue'
import {
  Box,
  Crosshair,
  Cpu,
  Workflow,
  Activity,
  Microscope,
  Wrench,
  ShieldCheck,
  Rocket,
  SlidersHorizontal,
} from 'lucide-vue-next'
import type { StageId } from '@/types/stages'

/**
 * Single source of truth for the icon component used per stage.
 * Lucide stroke icons replace the placeholder emoji glyphs (DESIGN_VISION
 * Stage 1 §1) — same identity, far more refined.
 */
export const STAGE_ICONS: Readonly<Record<StageId, Component>> = Object.freeze({
  vehicle: Box,
  mission: Crosshair,
  gnc: Cpu,
  execution: Workflow,
  simulate: Activity,
  verify: Microscope,
  hardware: Wrench,
  validate: ShieldCheck,
  burn: Rocket,
  calibration: SlidersHorizontal,
})
