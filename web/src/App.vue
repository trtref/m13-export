<script setup lang="ts">
import { onMounted, onUnmounted } from "vue";
import { RouterView } from "vue-router";
import MainLayout from "@/layouts/MainLayout.vue";
import ToastContainer from "@/components/ToastContainer.vue";
import WorkspaceLeaveDialog from "@/components/workspace/WorkspaceLeaveDialog.vue";
import { useWorkspaceStore } from "@/stores/useWorkspaceStore";
import { routeViewKey } from "@/router/routeViewKey";

// J-WORKSPACE-LIFECYCLE — native tab-close / refresh warning. The browser can
// only show a generic confirm (the custom Save/Discard dialog is for in-app
// navigation), but it stops an accidental tab close from silently dropping
// unsaved work. Registered once at the app root so it covers every route.
const workspace = useWorkspaceStore();
function onBeforeUnload(e: BeforeUnloadEvent): void {
  if (!workspace.isDirty) return;
  e.preventDefault();
  // Legacy Chrome requires a returnValue to trigger the prompt.
  e.returnValue = "";
}
onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
onUnmounted(() => window.removeEventListener("beforeunload", onBeforeUnload));
</script>

<template>
  <MainLayout>
    <RouterView v-slot="{ Component, route }">
      <!--
        J-LIBRARY-BLANK-NAV (2026-06-11) — was `mode="out-in"`. With a keyed
        lazy route component, out-in DEFERS mounting the incoming view until the
        outgoing view's leave `transitionend` fires; when that handoff strands
        (observed on SPA nav to "/" and "/library"), the incoming component
        never mounts → `#main-content` renders EMPTY (black), no console error,
        only a full refresh recovers it. Dropping out-in mounts the incoming
        view immediately (concurrent cross-fade) so the slot is never empty.
        The brief overlap during the ~320 ms fade is acceptable; correctness
        (content always mounts) takes priority over the out-in polish.
      -->
      <Transition name="fade">
        <component :is="Component" :key="routeViewKey(route)" />
      </Transition>
    </RouterView>
  </MainLayout>
  <ToastContainer />
  <WorkspaceLeaveDialog />
</template>

<style>
/* Apple-style soft cross-fade with slight upward drift on enter. */
.fade-enter-active {
  transition:
    opacity 320ms var(--ease-aerospace),
    transform 480ms var(--ease-aerospace);
}
.fade-leave-active {
  transition: opacity 200ms var(--ease-aerospace);
}
.fade-enter-from {
  opacity: 0;
  transform: translateY(8px);
}
.fade-leave-to {
  opacity: 0;
}
</style>
