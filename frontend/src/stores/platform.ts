import { computed, ref } from 'vue'

export type PlatformId = 'tiktok' | 'shein' | 'temu'

export type MenuItem = {
  key: string
  title: string
  path?: string
  ready: boolean
  /** 可折叠子菜单（如「配置」） */
  children?: MenuItem[]
}

const STORAGE_KEY = 'alfonso_platform'
const CONFIG_OPEN_KEY = 'alfonso_menu_config_open'

const current = ref<PlatformId>(
  (localStorage.getItem(STORAGE_KEY) as PlatformId) || 'tiktok',
)

export const configMenuOpen = ref(localStorage.getItem(CONFIG_OPEN_KEY) !== '0')

export function setConfigMenuOpen(open: boolean) {
  configMenuOpen.value = open
  localStorage.setItem(CONFIG_OPEN_KEY, open ? '1' : '0')
}

const menus: Record<PlatformId, MenuItem[]> = {
  tiktok: [
    { key: 'home', title: '首页', path: '/app/tiktok/home', ready: true },
    { key: 'leaderboard', title: '今日榜单', path: '/app/tiktok/leaderboard', ready: true },
    { key: 'shops', title: '店铺管理', path: '/app/tiktok/shops', ready: true },
    { key: 'oversell', title: '防超卖', path: '/app/tiktok/oversell', ready: true },
    {
      key: 'oversell-skus',
      title: 'SKU链接',
      path: '/app/tiktok/oversell/skus',
      ready: true,
    },
    { key: 'messages', title: '消息', path: '/app/tiktok/messages', ready: true },
    {
      key: 'stockout-logs',
      title: '断货记录',
      path: '/app/tiktok/stockout-logs',
      ready: true,
    },
    {
      key: 'adjustment-logs',
      title: '库存调整日志',
      path: '/app/tiktok/adjustment-logs',
      ready: true,
    },
    {
      key: 'config',
      title: '配置',
      ready: true,
      children: [
        {
          key: 'profit-config',
          title: '毛利配置',
          path: '/app/tiktok/profit/config',
          ready: true,
        },
        {
          key: 'mapping-rules',
          title: '映射和规则',
          path: '/app/tiktok/config/mapping',
          ready: true,
        },
      ],
    },
    { key: 'profit', title: '毛利核算', path: '/app/tiktok/profit', ready: true },
    { key: 'outbound', title: '出库匹配', path: '/app/tiktok/outbound', ready: false },
  ],
  shein: [
    { key: 'home', title: '首页', path: '/app/shein/home', ready: true },
    { key: 'orders', title: '订单管理', path: '/app/shein/orders', ready: false },
    { key: 'inventory', title: '库存', path: '/app/shein/inventory', ready: false },
  ],
  temu: [
    { key: 'home', title: '首页', path: '/app/temu/home', ready: true },
    { key: 'orders', title: '订单管理', path: '/app/temu/orders', ready: false },
    { key: 'inventory', title: '库存', path: '/app/temu/inventory', ready: false },
  ],
}

const labels: Record<PlatformId, string> = {
  tiktok: 'TikTok',
  shein: 'Shein',
  temu: 'Temu',
}

export function usePlatform() {
  const platform = computed(() => current.value)
  const platformLabel = computed(() => labels[current.value])
  const menuItems = computed(() => menus[current.value])
  const homePath = computed(() => menus[current.value][0].path || '/app/tiktok/home')

  function setPlatform(id: PlatformId) {
    current.value = id
    localStorage.setItem(STORAGE_KEY, id)
  }

  function platformFromPath(path: string): PlatformId | null {
    if (path.startsWith('/app/tiktok')) return 'tiktok'
    if (path.startsWith('/app/shein')) return 'shein'
    if (path.startsWith('/app/temu')) return 'temu'
    return null
  }

  return {
    platform,
    platformLabel,
    menuItems,
    homePath,
    setPlatform,
    platformFromPath,
    labels,
  }
}
