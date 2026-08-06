import type { InjectionKey, Ref } from 'vue'

export const WIND_LAYER_SELECTION_KEY: InjectionKey<Ref<number>> = Symbol(
  'mission-wind-layer-selection',
)
