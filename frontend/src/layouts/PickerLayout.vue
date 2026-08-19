<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import PickerNav from '../components/PickerNav.vue'
import { useNotifications } from '../stores/notifications'

const { startPolling, stopPolling } = useNotifications()

onMounted(() => {
  startPolling(15_000)
})

onUnmounted(() => {
  stopPolling()
})
</script>

<template>
  <div class="picker-shell">
    <PickerNav />
    <div class="picker-body">
      <RouterView />
    </div>
  </div>
</template>

<style scoped>
.picker-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--bg);
}

.picker-body {
  flex: 1;
  padding: 20px 24px 32px;
  width: 100%;
}
</style>
