import { computed, ref } from 'vue'

export type PlatformId = 'tiktok' | 'shein' | 'temu'

export type MenuGroupIconName = 'overview' | 'inventory' | 'fulfillment' | 'config'

export type MenuItem = {
  key: string
  title: string
  path?: string
  ready: boolean
  /** 一级分组标题前图标（子菜单仍用小圆点） */
  icon?: MenuGroupIconName
  /** 可折叠子菜单（分组） */
  children?: MenuItem[]
}

const STORAGE_KEY = 'alfonso_platform'
const CONFIG_OPEN_KEY = 'alfonso_menu_config_open'
const MENU_GROUP_OPEN_KEY = 'alfonso_menu_groups_open'

const current = ref<PlatformId>(
  (localStorage.getItem(STORAGE_KEY) as PlatformId) || 'tiktok',
)

function loadMenuGroupOpen(): Record<string, boolean> {
  const raw = localStorage.getItem(MENU_GROUP_OPEN_KEY)
  if (raw) {
    try {
      const parsed = JSON.parse(raw) as Record<string, boolean>
      if (parsed && typeof parsed === 'object') return parsed
    } catch {
      /* ignore */
    }
  }
  const legacyConfigOpen = localStorage.getItem(CONFIG_OPEN_KEY) !== '0'
  return {
    'group-overview': true,
    'group-inventory': true,
    'group-fulfillment': false,
    config: legacyConfigOpen,
  }
}

export const menuGroupOpen = ref<Record<string, boolean>>(loadMenuGroupOpen())

/** @deprecated 兼容旧引用，等同 config 分组 */
export const configMenuOpen = computed({
  get: () => isMenuGroupOpen('config'),
  set: (open: boolean) => setMenuGroupOpen('config', open),
})

export function isMenuGroupOpen(key: string): boolean {
  if (key in menuGroupOpen.value) return !!menuGroupOpen.value[key]
  if (key === 'group-fulfillment') return false
  return true
}

export function setMenuGroupOpen(key: string, open: boolean) {
  menuGroupOpen.value = { ...menuGroupOpen.value, [key]: open }
  localStorage.setItem(MENU_GROUP_OPEN_KEY, JSON.stringify(menuGroupOpen.value))
}

export function toggleMenuGroup(key: string) {
  setMenuGroupOpen(key, !isMenuGroupOpen(key))
}

/** @deprecated 使用 toggleMenuGroup */
export function setConfigMenuOpen(open: boolean) {
  setMenuGroupOpen('config', open)
}

const menus: Record<PlatformId, MenuItem[]> = {
  tiktok: [
    {
      key: 'group-overview',
      title: '经营概览',
      icon: 'overview',
      ready: true,
      children: [
        { key: 'home', title: '总览大盘', path: '/app/tiktok/home', ready: true },
        {
          key: 'leaderboard',
          title: '今日榜单',
          path: '/app/tiktok/leaderboard',
          ready: true,
        },
        { key: 'shops', title: '店铺管理', path: '/app/tiktok/shops', ready: true },
        {
          key: 'selling-price',
          title: '限价管理',
          path: '/app/tiktok/selling-price',
          ready: true,
        },
        {
          key: 'price-adjust',
          title: '价格调整',
          path: '/app/tiktok/price-adjust',
          ready: true,
        },
        {
          key: 'orders',
          title: '订单信息',
          path: '/app/tiktok/orders',
          ready: true,
        },
      ],
    },
    {
      key: 'group-inventory',
      title: '库存运营',
      icon: 'inventory',
      ready: true,
      children: [
        { key: 'oversell', title: '防超卖', path: '/app/tiktok/oversell', ready: true },
        {
          key: 'supply',
          title: '供应链仪表盘',
          path: '/app/tiktok/supply',
          ready: true,
        },
        {
          key: 'oversell-skus',
          title: 'SKU 链接',
          path: '/app/tiktok/oversell/skus',
          ready: true,
        },
        { key: 'sku-360', title: 'SKU 360', path: '/app/tiktok/sku-360', ready: true },
        { key: 'messages', title: '消息', path: '/app/tiktok/messages', ready: true },
        {
          key: 'stock-zero',
          title: '断货清单',
          path: '/app/tiktok/stock-zero',
          ready: true,
        },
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
      ],
    },
    {
      key: 'group-fulfillment',
      title: '履约与利润',
      icon: 'fulfillment',
      ready: true,
      children: [
        { key: 'profit', title: '毛利核算', path: '/app/tiktok/profit', ready: true },
        { key: 'shop-finance', title: '店铺财务', path: '/app/tiktok/finance', ready: true },
      ],
    },
    {
      key: 'config',
      title: '系统配置',
      icon: 'config',
      ready: true,
      children: [
        {
          key: 'profit-config',
          title: '毛利配置',
          path: '/app/tiktok/profit/config',
          ready: true,
        },
        {
          key: 'operator-performance-config',
          title: '运营业绩配置',
          path: '/app/tiktok/config/operator-performance',
          ready: true,
        },
        {
          key: 'zero-whitelist-config',
          title: '库存调零白名单',
          path: '/app/tiktok/config/zero-whitelist',
          ready: true,
        },
        {
          key: 'mapping-rules',
          title: '映射和规则',
          path: '/app/tiktok/config/mapping',
          ready: true,
        },
        {
          key: 'outbound',
          title: '出库匹配',
          path: '/app/tiktok/config/outbound',
          ready: true,
        },
        {
          key: 'seller-sku-maps',
          title: '卖家 SKU 映射',
          path: '/app/tiktok/config/seller-sku-maps',
          ready: true,
        },
      ],
    },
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

export function findMenuItem(
  key: string,
  items: MenuItem[] = menus[current.value],
): MenuItem | undefined {
  for (const item of items) {
    if (item.key === key) return item
    if (item.children?.length) {
      const found = findMenuItem(key, item.children)
      if (found) return found
    }
  }
  return undefined
}

export function firstMenuPath(items: MenuItem[] = menus[current.value]): string {
  for (const item of items) {
    if (item.path) return item.path
    if (item.children?.length) {
      const nested = firstMenuPath(item.children)
      if (nested) return nested
    }
  }
  return '/app/tiktok/leaderboard'
}

export function usePlatform() {
  const platform = computed(() => current.value)
  const platformLabel = computed(() => labels[current.value])
  const menuItems = computed(() => menus[current.value])
  const homePath = computed(() => firstMenuPath(menus[current.value]))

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
    findMenuItem,
    firstMenuPath,
  }
}
