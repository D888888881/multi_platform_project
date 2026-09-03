/**
 * 店铺榜 Y 轴专用：TK 编号已在开头则不动；在末尾则提到前面。
 * 仅处理 shop_name，不解析 shop_id。
 *
 * @example formatLeaderboardShopLabel('TK-27UTOGRU.MX')  → 'TK-27UTOGRU.MX'
 * @example formatLeaderboardShopLabel('QZO-CONSUL-TK11') → 'TK11·QZO-CONSUL'
 */
export function formatLeaderboardShopLabel(name: string): string {
  const raw = String(name || '').trim()
  if (!raw) return raw

  const domainMatch = raw.match(/^(.+?)(\.MX)$/i)
  const base = (domainMatch ? domainMatch[1] : raw).trim()
  const domainSuffix = domainMatch ? '.MX' : ''

  if (/^TK-?\d/i.test(base)) return raw

  const suffixMatch = base.match(/(?:^|[-_\s])(TK-?\d+)\s*$/i)
  if (!suffixMatch) return raw

  const tkTag = suffixMatch[1].toUpperCase()
  const rest = base
    .slice(0, base.length - suffixMatch[0].length)
    .replace(/[-_\s]+$/, '')
    .trim()
  const formatted = rest ? `${tkTag}·${rest}` : tkTag
  return `${formatted}${domainSuffix}`
}

/** 店铺榜 Y 轴：只格式化 shop_name，无店名时不捏造 TK */
export function shopChartAxisLabel(row: {
  shop_name?: string | null
  shop_id?: string | null
}): string {
  const name = String(row.shop_name || '').trim()
  if (name) return formatLeaderboardShopLabel(name)
  return String(row.shop_id || '').trim()
}
