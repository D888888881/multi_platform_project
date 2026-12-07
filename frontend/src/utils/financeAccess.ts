/** 财务账号不可见的菜单 key */

export const FINANCE_BLOCKED_MENU_KEYS = new Set([

  'oversell-skus',

  'messages',

  'operator-performance-config',

])



/** 财务不可访问的 TikTok 路由前缀 */

export const FINANCE_BLOCKED_TIKTOK_PATH_PREFIXES = [

  '/app/tiktok/oversell/skus',

  '/app/tiktok/messages',

  '/app/tiktok/config/operator-performance',

] as const



export const TIKTOK_OVERVIEW_HOME = '/app/tiktok/home'

export const TIKTOK_OPERATOR_HOME = '/app/tiktok/leaderboard'



export function isFinanceBlockedTiktokPath(path: string): boolean {

  return FINANCE_BLOCKED_TIKTOK_PATH_PREFIXES.some(

    (p) => path === p || path.startsWith(`${p}/`),

  )

}



export function tiktokEntryPath(isPlatformAdmin: boolean, isFinance: boolean): string {

  if (isPlatformAdmin || isFinance) return TIKTOK_OVERVIEW_HOME

  return TIKTOK_OPERATOR_HOME

}



/** 店铺财务（仅超管 / 财务账号） */

export const SHOP_FINANCE_PATH_PREFIX = '/app/tiktok/finance'



export function isShopFinancePath(path: string): boolean {

  return path === SHOP_FINANCE_PATH_PREFIX || path.startsWith(`${SHOP_FINANCE_PATH_PREFIX}/`)

}



export function canAccessShopFinance(isSuperAdmin: boolean, isFinance: boolean): boolean {

  return isSuperAdmin || isFinance

}


