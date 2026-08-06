<script setup lang="ts">
import { useRouter } from 'vue-router'
const router = useRouter()
</script>

<template>
  <div class="grid min-h-[60vh] place-items-center text-center">
    <div class="space-y-4">
      <p class="font-mono text-2xs text-accent">404</p>
      <h1 class="font-display text-xl font-semibold text-text-primary">Lost in space.</h1>
      <p class="text-sm text-text-secondary">No route mapped to this path.</p>
      <button
        class="mt-4 inline-flex items-center gap-2 rounded-md bg-accent/15 px-4 py-2 text-sm font-medium text-accent ring-1 ring-accent/40 transition-colors hover:bg-accent/25"
        @click="router.push({ name: 'home' })"
      >
        ← Back to Mission Control
      </button>
    </div>
  </div>
</template>
