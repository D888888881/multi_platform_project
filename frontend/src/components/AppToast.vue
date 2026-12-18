<script setup lang="ts">
import { useToastState } from '../composables/toast'

const toast = useToastState()
</script>

<template>
  <Teleport to="body">
    <Transition name="app-toast">
      <div
        v-if="toast"
        :key="toast.id"
        class="app-toast"
        :class="`tone-${toast.tone}`"
        role="status"
      >
        {{ toast.text }}
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.app-toast {
  position: fixed;
  left: 50%;
  bottom: 28px;
  transform: translateX(-50%);
  z-index: 9999;
  max-width: min(92vw, 440px);
  padding: 12px 18px;
  border-radius: 999px;
  font-size: 0.88rem;
  font-weight: 500;
  line-height: 1.35;
  box-shadow: 0 12px 32px rgba(28, 25, 23, 0.18);
  pointer-events: none;
  text-align: center;
  word-break: break-word;
}
.app-toast.tone-ok {
  background: #166534;
  color: #ecfdf5;
}
.app-toast.tone-warn {
  background: #92400e;
  color: #fffbeb;
}
.app-toast.tone-err {
  background: #991b1b;
  color: #fef2f2;
}
.app-toast-enter-active,
.app-toast-leave-active {
  transition: opacity 0.22s ease, transform 0.22s ease;
}
.app-toast-enter-from,
.app-toast-leave-to {
  opacity: 0;
  transform: translateX(-50%) translateY(10px);
}
</style>
