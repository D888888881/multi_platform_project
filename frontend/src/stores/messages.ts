import { computed, ref, watch } from 'vue'
import { api } from '../api/client'
import { usePlatform } from './platform'

const unreadCount = ref(0)
let timer: ReturnType<typeof setInterval> | null = null
let visHandler: (() => void) | null = null
let started = false

export function useMessages() {
  const { platform } = usePlatform()

  const hasUnread = computed(() => unreadCount.value > 0)
  const badgeText = computed(() =>
    unreadCount.value > 99 ? '99+' : String(unreadCount.value),
  )

  async function refreshUnread() {
    if (platform.value !== 'tiktok') {
      unreadCount.value = 0
      return
    }
    try {
      // 未读数按当前用户可见店铺过滤（运营=绑定店，超管=全部）
      const data = await api.messagesUnreadCount()
      unreadCount.value = data.unread_count
    } catch {
      // 轮询失败不打断 UI
    }
  }

  function startPolling(intervalMs = 15_000) {
    if (started) return
    started = true
    void refreshUnread()
    timer = setInterval(() => {
      void refreshUnread()
    }, intervalMs)
    visHandler = () => {
      if (document.visibilityState === 'visible') void refreshUnread()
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

  watch(platform, () => {
    void refreshUnread()
  })

  return {
    unreadCount,
    hasUnread,
    badgeText,
    refreshUnread,
    startPolling,
    stopPolling,
  }
}
