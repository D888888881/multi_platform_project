import { computed, ref } from 'vue'
import { api } from '../api/client'
import { useAuth } from './auth'

const pendingRegistrations = ref(0)
const pendingShopBinds = ref(0)
let timer: ReturnType<typeof setInterval> | null = null
let visHandler: (() => void) | null = null
let started = false

export function useNotifications() {
  const { isLoggedIn, isSuperAdmin } = useAuth()

  const hasPendingRegistrations = computed(
    () => isSuperAdmin.value && pendingRegistrations.value > 0,
  )
  const hasPendingShopBinds = computed(
    () => isSuperAdmin.value && pendingShopBinds.value > 0,
  )

  const regBadgeText = computed(() =>
    pendingRegistrations.value > 99 ? '99+' : String(pendingRegistrations.value),
  )
  const shopBadgeText = computed(() =>
    pendingShopBinds.value > 99 ? '99+' : String(pendingShopBinds.value),
  )

  async function refreshPending() {
    if (!isLoggedIn.value || !isSuperAdmin.value) {
      pendingRegistrations.value = 0
      pendingShopBinds.value = 0
      return
    }
    try {
      const data = await api.authPendingCounts()
      pendingRegistrations.value = data.pending_registrations
      pendingShopBinds.value = data.pending_shop_binds
    } catch {
      // 轮询失败不打断 UI
    }
  }

  function startPolling(intervalMs = 15_000) {
    if (started) return
    started = true
    void refreshPending()
    timer = setInterval(() => {
      void refreshPending()
    }, intervalMs)
    visHandler = () => {
      if (document.visibilityState === 'visible') void refreshPending()
    }
    document.addEventListener('visibilitychange', visHandler)
  }

  function stopPolling() {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
    if (visHandler) {
      document.removeEventListener('visibilitychange', visHandler)
      visHandler = null
    }
    started = false
  }

  return {
    pendingRegistrations,
    pendingShopBinds,
    hasPendingRegistrations,
    hasPendingShopBinds,
    regBadgeText,
    shopBadgeText,
    refreshPending,
    startPolling,
    stopPolling,
  }
}
