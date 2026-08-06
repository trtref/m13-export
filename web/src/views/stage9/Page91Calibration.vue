<script setup lang="ts">
import { watchEffect } from 'vue'
import CalibrationView from '@/views/calibration/CalibrationView.vue'
import { useDependenciesStore } from '@/stores/useDependenciesStore'

const deps = useDependenciesStore()
watchEffect(() => deps.setActive('calibration'))
</script>

<template>
  <CalibrationView />
</template>
