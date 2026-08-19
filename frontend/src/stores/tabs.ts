import { computed, ref } from 'vue'
import type { PlatformId } from './platform'

export type TabItem = {
  key: string
  title: string
  path: string
  platform?: PlatformId | 'global'
}

const tabs = ref<TabItem[]>([])
const activeKey = ref('')
/** 关闭页签时递增，使 KeepAlive 丢弃该 path 的旧实例 */
const cacheSalt = ref<Record<string, number>>({})

export function useTabs() {
  const openTabs = computed(() => tabs.value)
  const active = computed(() => activeKey.value)

  function viewKey(path: string) {
    return `${path}::${cacheSalt.value[path] ?? 0}`
  }

  function invalidateCache(path: string) {
    const p = String(path || '')
    if (!p) return
    cacheSalt.value = {
      ...cacheSalt.value,
      [p]: (cacheSalt.value[p] ?? 0) + 1,
    }
  }

  function invalidateCaches(paths: string[]) {
    if (!paths.length) return
    const next = { ...cacheSalt.value }
    for (const path of paths) {
      const p = String(path || '')
      if (!p) continue
      next[p] = (next[p] ?? 0) + 1
    }
    cacheSalt.value = next
  }

  function openTab(tab: TabItem) {
    const exists = tabs.value.find((t) => t.path === tab.path)
    if (!exists) {
      tabs.value.push({ ...tab })
    }
    activeKey.value = tab.path
  }

  function activate(path: string) {
    if (tabs.value.some((t) => t.path === path)) {
      activeKey.value = path
    }
  }

  function closeTab(path: string): string | null {
    const idx = tabs.value.findIndex((t) => t.path === path)
    if (idx < 0) return null
    tabs.value.splice(idx, 1)
    invalidateCache(path)
    if (activeKey.value !== path) return activeKey.value || null
    const next = tabs.value[idx] || tabs.value[idx - 1] || null
    activeKey.value = next?.path || ''
    return next?.path || null
  }

  /** 切换平台时清空其它平台页签，只保留当前平台 */
  function resetToPlatform(platform: PlatformId, homeTab: TabItem) {
    const paths = new Set(tabs.value.map((t) => t.path))
    paths.add(homeTab.path)
    invalidateCaches([...paths])
    tabs.value = [{ ...homeTab, platform }]
    activeKey.value = homeTab.path
  }

  function clearTabs() {
    invalidateCaches(tabs.value.map((t) => t.path))
    tabs.value = []
    activeKey.value = ''
  }

  function visibleTabs(platform: PlatformId) {
    return computed(() =>
      tabs.value.filter(
        (t) => t.platform === platform || t.path.startsWith(`/app/${platform}/`),
      ),
    )
  }

  return {
    openTabs,
    active,
    viewKey,
    openTab,
    activate,
    closeTab,
    clearTabs,
    resetToPlatform,
    visibleTabs,
    invalidateCache,
  }
}
