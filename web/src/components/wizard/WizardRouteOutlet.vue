<template>
  <router-view v-slot="{ Component, route }">
    <!--
      Shared wizard child-route outlet.

      `mode="out-in"` can strand lazy child pages when the outgoing leave
      transition never emits its handoff event; the next page then stays blank
      until a full browser refresh remounts the wizard. Mount the incoming page
      immediately and key by fullPath so every child route gets a fresh instance.
    -->
    <transition
      enter-active-class="transition-all duration-300 ease-aerospace"
      enter-from-class="translate-y-2 opacity-0"
      enter-to-class="translate-y-0 opacity-100"
      leave-active-class="transition-all duration-200 ease-aerospace"
      leave-from-class="opacity-100"
      leave-to-class="opacity-0"
    >
      <component
        :is="Component"
        :key="route.fullPath"
      />
    </transition>
  </router-view>
</template>
