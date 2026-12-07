/** TikTok Open API 订单状态 → 中文（与 tk_open_api_orders.OPEN_API_STATUS_MAP 对齐） */
const TK_STATUS_MAP: Record<string, string> = {
  UNPAID: '待付款',
  ON_HOLD: '挂起',
  AWAITING_SHIPMENT: '待发货',
  PARTIALLY_SHIPPING: '部分发货',
  AWAITING_COLLECTION: '待揽收',
  IN_TRANSIT: '运输中',
  DELIVERED: '已送达',
  COMPLETED: '已完成',
  CANCELLED: '已取消',
}

const KNOWN_CN = new Set(Object.values(TK_STATUS_MAP))

/** 毛利明细 TK 状态展示：英文枚举转中文，已是中文则原样。 */
export function formatTkOrderStatus(raw?: string | null): string {
  const s = String(raw ?? '').trim()
  if (!s) return ''
  if (KNOWN_CN.has(s)) return s
  const mapped = TK_STATUS_MAP[s.toUpperCase()]
  if (mapped) return mapped
  const upper = s.toUpperCase()
  for (const [key, label] of Object.entries(TK_STATUS_MAP)) {
    if (upper.includes(key)) return label
  }
  return s
}

export const TK_STATUS_FILTER_OPTIONS = [
  '',
  ...Array.from(KNOWN_CN),
] as const

const INACTIVE_PROFIT_STATUSES = new Set([
  'CANCELLED',
  '已取消',
  'UNPAID',
  'ON_HOLD',
  '待付款',
  '挂起',
])

/** 毛利明细：取消 / 未付等无效订单 */
export function isInactiveProfitOrderStatus(raw?: string | null): boolean {
  const s = String(raw ?? '').trim()
  if (!s) return false
  if (INACTIVE_PROFIT_STATUSES.has(s)) return true
  const upper = s.toUpperCase()
  return upper === 'CANCELLED' || upper === 'UNPAID' || upper === 'ON_HOLD'
}
