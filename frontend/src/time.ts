/** 后端存 UTC；页面统一按北京时间展示。 */
const BEIJING = 'Asia/Shanghai'
/** TikTok MX 店铺业务日：墨西哥城时间（与 Shop.timezone_offset_hours=-6 一致） */
export const MEXICO_TZ = 'America/Mexico_City'

function formatInTz(
  date: Date,
  timeZone: string,
  withTime: boolean,
): string {
  const parts = new Intl.DateTimeFormat('sv-SE', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    ...(withTime
      ? {
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
          hour12: false,
        }
      : {}),
  }).formatToParts(date)
  const get = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? ''
  const day = `${get('year')}-${get('month')}-${get('day')}`
  if (!withTime) return day
  return `${day} ${get('hour')}:${get('minute')}:${get('second')}`
}

export function formatBeijingTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return formatInTz(d, BEIJING, true)
}

/** 墨西哥本地日历日 YYYY-MM-DD（毛利区间上界） */
export function mexicoToday(): string {
  return formatInTz(new Date(), MEXICO_TZ, false)
}

/** 北京日历日 YYYY-MM-DD（计算时间筛选上界，与 formatBeijingTime 一致） */
export function beijingToday(): string {
  return formatInTz(new Date(), BEIJING, false)
}

/** 墨西哥本地完整时间 YYYY-MM-DD HH:mm:ss */
export function mexicoNow(): string {
  return formatInTz(new Date(), MEXICO_TZ, true)
}

/** Unix 秒 → 墨西哥本地日期 YYYY-MM-DD */
export function formatMexicoDateFromUnix(ts: number | null | undefined): string {
  if (ts == null) return '—'
  const n = Number(ts)
  if (!Number.isFinite(n) || n <= 0) return '—'
  return formatInTz(new Date(n * 1000), MEXICO_TZ, false)
}

export type MexicoClockParts = {
  date: string
  time: string
  hour: string
  minute: string
  second: string
  weekday: string
}

/** 墨西哥城时钟拆分（供实时时钟组件） */
export function mexicoClockParts(now = new Date()): MexicoClockParts {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: MEXICO_TZ,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    weekday: 'short',
    hour12: false,
  }).formatToParts(now)
  const get = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? ''
  const weekdayMap: Record<string, string> = {
    Mon: '周一',
    Tue: '周二',
    Wed: '周三',
    Thu: '周四',
    Fri: '周五',
    Sat: '周六',
    Sun: '周日',
  }
  const wd = get('weekday')
  const date = `${get('year')}-${get('month')}-${get('day')}`
  const hour = get('hour')
  const minute = get('minute')
  const second = get('second')
  return {
    date,
    time: `${hour}:${minute}:${second}`,
    hour,
    minute,
    second,
    weekday: weekdayMap[wd] || wd,
  }
}

/** 墨西哥本地日期加减天数 */
export function mexicoDateAddDays(days: number, from = mexicoToday()): string {
  const [y, m, d] = from.split('-').map(Number)
  const utc = new Date(Date.UTC(y, m - 1, d + days))
  const yyyy = utc.getUTCFullYear()
  const mm = String(utc.getUTCMonth() + 1).padStart(2, '0')
  const dd = String(utc.getUTCDate()).padStart(2, '0')
  return `${yyyy}-${mm}-${dd}`
}

/** 墨西哥本地：某日的当月起始日 YYYY-MM-01 */
export function mexicoMonthFirst(anchor = mexicoToday()): string {
  return `${anchor.slice(0, 7)}-01`
}

/** 默认区间：结束=墨西哥今日，开始=往前 days 天 */
export function mexicoDefaultDateRange(days = 14): { start: string; end: string } {
  const end = mexicoToday()
  const start = mexicoDateAddDays(-Math.max(0, days), end)
  return { start, end }
}

/** 将日期钳到不超过墨西哥今日；若 start>end 则对齐 */
export function clampMexicoDateRange(
  start: string,
  end: string,
): { start: string; end: string } {
  const today = mexicoToday()
  let s = start || today
  let e = end || today
  if (s > today) s = today
  if (e > today) e = today
  if (s > e) s = e
  return { start: s, end: e }
}

/** 将日期钳到不超过北京今日；若 start>end 则对齐 */
export function clampBeijingDateRange(
  start: string,
  end: string,
): { start: string; end: string } {
  const today = beijingToday()
  let s = start || today
  let e = end || today
  if (s > today) s = today
  if (e > today) e = today
  if (s > e) s = e
  return { start: s, end: e }
}

/** 结算单导出：须在同一自然月内（最短 1 天） */
export function validateSameMonthRange(start: string, end: string): string | null {
  if (!start || !end) return '请选择结算时间区间'
  const { start: s, end: e } = clampMexicoDateRange(start, end)
  if (s > e) return '开始日期不能晚于结束日期'
  if (s.slice(0, 7) !== e.slice(0, 7)) {
    return '单次导出最多选择同一自然月内的区间'
  }
  return null
}
