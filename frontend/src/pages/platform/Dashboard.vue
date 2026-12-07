<script setup lang="ts">
import { computed, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import type { EChartsCoreOption } from 'echarts/core'
import EChart from '../../components/EChart.vue'
import Pagination from '../../components/Pagination.vue'
import MexicoClock from '../../components/MexicoClock.vue'
import DateRangePicker from '../../components/DateRangePicker.vue'
import { usePlatform, type PlatformId } from '../../stores/platform'
import { useAuth } from '../../stores/auth'
import {
  api,
  type HomeDailyTrendPoint,
  type HomeOperatorOption,
  type HomeProfitDetailRow,
  type HomeRiskStats,
  type HomeShopStatRow,
} from '../../api/client'
import { clampMexicoDateRange, mexicoToday } from '../../time'
import { isInactiveProfitOrderStatus } from '../../utils/tkOrderStatus'

const POLL_MS = 8 * 60_000 // 今日 KPI 与防超卖同频；近7日趋势数据一日一更，页面仅复读

/** 月趋势视图：半月=近15日，月=近30日 */
type MonthTrendRange = 'half' | 'month'

const props = defineProps<{
  platformId: PlatformId
}>()

const { setPlatform } = usePlatform()
const { isSuperAdmin, isFinance, canViewAllShops, currentUser } = useAuth()
setPlatform(props.platformId)

const loading = ref(true)
const error = ref<string | null>(null)
const date = ref('')
const items = ref<HomeShopStatRow[]>([])
const operators = ref<HomeOperatorOption[]>([])
const operatorFilter = ref<string>('')
const shopQuery = ref('')
const dailyTrend = ref<HomeDailyTrendPoint[]>([])
const monthlyTrend = ref<HomeDailyTrendPoint[]>([])
const monthTrendRange = ref<MonthTrendRange>('month')
const totals = ref({
  today_sales: 0,
  today_profit: 0,
  today_orders: 0,
  yesterday_sales: 0,
  yesterday_profit: 0,
  yesterday_orders: 0,
  profit_coverage_pct: 0,
  avg_order_sales: 0,
  sales_change_pct: null as number | null,
  profit_change_pct: null as number | null,
  orders_change_pct: null as number | null,
})
const riskStats = ref<HomeRiskStats | null>(null)
/** 首次入场动画播完后置 true，避免 KeepAlive 返回时 fade-up 从透明重播 */
const pageSettled = ref(false)
let settleTimer: ReturnType<typeof setTimeout> | null = null

const detailOpen = ref(false)
const detailLoading = ref(false)
const detailError = ref<string | null>(null)
const detailRows = ref<HomeProfitDetailRow[]>([])
const detailPage = ref(1)
const detailPageSize = ref(50)
const detailTotal = ref(0)
const detailSummary = ref({ orders: 0, sales: 0, profit: 0, profit_orders: 0 })
const detailStart = ref(mexicoToday())
const detailEnd = ref(mexicoToday())
const detailGroupBy = ref<'order' | 'shop'>('order')
const detailSortKey = ref('')
const detailSortDir = ref<'asc' | 'desc'>('desc')
const detailSellerSku = ref('')
const detailLocalSku = ref('')
const detailShopId = ref('')
const detailShowInactive = ref(false)
const mexicoTodayStr = ref(mexicoToday())

let pollTimer: ReturnType<typeof setInterval> | null = null
let visHandler: (() => void) | null = null
let detailRangeTimer: ReturnType<typeof setTimeout> | null = null
let detailSkuTimer: ReturnType<typeof setTimeout> | null = null
/** 程序回写日期/页码时跳过 watch，避免 loadDetail ↔ watch 死循环 */
let detailSyncing = false
let detailReqSeq = 0

const detailRangeLabel = computed(() => {
  if (detailStart.value === detailEnd.value) return detailStart.value
  return `${detailStart.value} ~ ${detailEnd.value}`
})

/** 店铺维度按 shop_id 去重，避免异常重复行；订单维度原样 */
const displayDetailRows = computed(() => {
  const rows = detailRows.value
  if (detailGroupBy.value !== 'shop') return rows
  const seen = new Set<string>()
  const out: HomeProfitDetailRow[] = []
  for (const r of rows) {
    const sid = String(r.shop_id || '').trim()
    const key = sid.toLowerCase() || `row-${out.length}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push(r)
  }
  return out
})

/** 店名若已是「ID / 名称」，展示时去掉 ID 前缀，避免和下一行 ID 重复观感 */
function shopDisplayName(shopName: string, shopId: string) {
  const name = String(shopName || '').trim()
  const sid = String(shopId || '').trim()
  if (!name) return sid || '—'
  if (!sid) return name
  const prefix = `${sid} / `
  if (name.toLowerCase().startsWith(prefix.toLowerCase())) {
    return name.slice(prefix.length).trim() || name
  }
  return name
}

async function load(silent = false) {
  // 已有数据时后台刷新，不闪「加载中」、不清空列表
  const soft =
    silent ||
    items.value.length > 0 ||
    dailyTrend.value.length > 0 ||
    monthlyTrend.value.length > 0
  if (!soft) loading.value = true
  error.value = null
  try {
    const [statsRes, riskRes] = await Promise.allSettled([
      api.homeShopStats(),
      api.homeRiskStats(),
    ])
    if (statsRes.status === 'rejected') throw statsRes.reason
    const data = statsRes.value
    date.value = data.date
    items.value = data.items
    operators.value = data.operators || []
    totals.value = { ...totals.value, ...data.totals }
    dailyTrend.value = data.daily_trend || []
    monthlyTrend.value = data.monthly_trend || []
    mexicoTodayStr.value = data.date || mexicoToday()
    riskStats.value = riskRes.status === 'fulfilled' ? riskRes.value : null
  } catch (e) {
    if (!soft) error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    if (!soft) loading.value = false
  }
}

function assignDetailField<T>(target: { value: T }, next: T) {
  if (target.value !== next) target.value = next
}

function clampDetailRangeSilent(): { start: string; end: string } {
  const clamped = clampMexicoDateRange(detailStart.value, detailEnd.value)
  detailSyncing = true
  try {
    assignDetailField(detailStart, clamped.start)
    assignDetailField(detailEnd, clamped.end)
  } finally {
    detailSyncing = false
  }
  return clamped
}

function detailSortParam(): string {
  const fallback = detailGroupBy.value === 'shop' ? 'sales' : 'order_id'
  const key = detailSortKey.value || fallback
  return detailSortDir.value === 'desc' ? `-${key}` : key
}

function toggleDetailSort(key: string) {
  if (detailSortKey.value === key) {
    detailSortDir.value = detailSortDir.value === 'desc' ? 'asc' : 'desc'
  } else {
    detailSortKey.value = key
    detailSortDir.value = 'desc'
  }
  detailPage.value = 1
  void loadDetail()
}

function detailSortMark(key: string) {
  const active = detailSortKey.value || (detailGroupBy.value === 'shop' ? 'sales' : 'order_id')
  if (active !== key) return ''
  return detailSortDir.value === 'asc' ? ' ↑' : ' ↓'
}

async function loadDetail() {
  if (!detailOpen.value) return
  const seq = ++detailReqSeq
  detailLoading.value = true
  detailError.value = null
  const range = clampDetailRangeSilent()
  const reqPage = detailPage.value
  const reqSize = detailPageSize.value
  const reqGroup = detailGroupBy.value
  const reqSellerSku = detailSellerSku.value.trim()
  const reqLocalSku = detailLocalSku.value.trim()
  const reqShopId = detailShopId.value.trim()
  try {
    const data = await api.homeProfitDetail({
      start: range.start,
      end: range.end,
      group_by: reqGroup,
      shop_id: reqShopId || undefined,
      seller_sku: reqSellerSku || undefined,
      local_sku: reqLocalSku || undefined,
      include_inactive: detailShowInactive.value || undefined,
      page: reqPage,
      page_size: reqSize,
      sort: detailSortParam(),
    })
    if (seq !== detailReqSeq || !detailOpen.value) return

    detailSyncing = true
    try {
      assignDetailField(mexicoTodayStr, data.mexico_today || mexicoTodayStr.value)
      assignDetailField(detailStart, data.start_date)
      assignDetailField(detailEnd, data.end_date)
      assignDetailField(detailPage, data.page)
      assignDetailField(detailPageSize, data.page_size)
      assignDetailField(detailGroupBy, data.group_by)
    } finally {
      detailSyncing = false
    }
    detailRows.value = data.items
    detailTotal.value = data.total
    detailSummary.value = {
      orders: Number(data.summary?.orders || 0),
      sales: Number(data.summary?.sales || 0),
      profit: Number(data.summary?.profit || 0),
      profit_orders: Number(
        data.summary?.profit_orders ?? data.summary?.orders ?? 0,
      ),
    }
  } catch (e) {
    if (seq !== detailReqSeq) return
    detailError.value = e instanceof Error ? e.message : '加载明细失败'
  } finally {
    if (seq === detailReqSeq) detailLoading.value = false
  }
}

function openDetail() {
  const today = date.value || mexicoToday()
  detailSyncing = true
  try {
    detailStart.value = today
    detailEnd.value = today
    detailGroupBy.value = 'order'
    detailSortKey.value = ''
    detailSortDir.value = 'desc'
    detailSellerSku.value = ''
    detailLocalSku.value = ''
    detailShopId.value = ''
    detailShowInactive.value = false
    detailPage.value = 1
  } finally {
    detailSyncing = false
  }
  detailOpen.value = true
  void loadDetail()
}

function closeDetail() {
  detailOpen.value = false
  detailReqSeq += 1
  if (detailRangeTimer) {
    clearTimeout(detailRangeTimer)
    detailRangeTimer = null
  }
  if (detailSkuTimer) {
    clearTimeout(detailSkuTimer)
    detailSkuTimer = null
  }
}

function resetDetailPageAndLoad() {
  detailSyncing = true
  try {
    assignDetailField(detailPage, 1)
  } finally {
    detailSyncing = false
  }
  void loadDetail()
}

function setDetailToday() {
  const today = mexicoTodayStr.value || mexicoToday()
  detailSyncing = true
  try {
    detailStart.value = today
    detailEnd.value = today
    detailPage.value = 1
  } finally {
    detailSyncing = false
  }
  void loadDetail()
}

function toggleGroupBy() {
  detailSyncing = true
  try {
    detailGroupBy.value = detailGroupBy.value === 'order' ? 'shop' : 'order'
    detailSortKey.value = ''
    detailSortDir.value = 'desc'
    detailPage.value = 1
  } finally {
    detailSyncing = false
  }
  void loadDetail()
}

watch([detailPage, detailPageSize], () => {
  if (!detailOpen.value || detailSyncing) return
  void loadDetail()
})

watch([detailStart, detailEnd], () => {
  if (!detailOpen.value || detailSyncing) return
  if (detailRangeTimer) clearTimeout(detailRangeTimer)
  detailRangeTimer = setTimeout(() => {
    if (!detailOpen.value || detailSyncing) return
    resetDetailPageAndLoad()
  }, 250)
})

watch([detailSellerSku, detailLocalSku, detailShopId, detailShowInactive], () => {
  if (!detailOpen.value || detailSyncing) return
  if (detailSkuTimer) clearTimeout(detailSkuTimer)
  detailSkuTimer = setTimeout(() => {
    if (!detailOpen.value || detailSyncing) return
    resetDetailPageAndLoad()
  }, 350)
})

/** 毛利明细店铺下拉：用首页已加载的可见店铺 */
const detailShopOptions = computed(() => {
  const rows = [...items.value]
  rows.sort((a, b) =>
    String(a.shop_name || a.shop_id).localeCompare(
      String(b.shop_name || b.shop_id),
      'zh',
    ),
  )
  return rows.map((r) => ({
    shop_id: String(r.shop_id),
    shop_name: String(r.shop_name || r.shop_id),
  }))
})

const filteredItems = computed(() => {
  let rows = items.value
  if (operatorFilter.value) {
    const uid = Number(operatorFilter.value)
    rows = rows.filter((r) => Number(r.operator_user_id) === uid)
  }
  const q = shopQuery.value.trim().toLowerCase()
  if (q) {
    rows = rows.filter((r) => {
      const name = String(r.shop_name || '').toLowerCase()
      const sid = String(r.shop_id || '').toLowerCase()
      return name.includes(q) || sid.includes(q)
    })
  }
  return rows
})

type ShopSortKey =
  | 'today_orders'
  | 'today_sales'
  | 'today_profit'
  | 'd7_orders'
  | 'd7_sales'
  | 'd7_profit'

const shopSortKey = ref<ShopSortKey | ''>('')
const shopSortDir = ref<'asc' | 'desc'>('desc')

const sortedShopItems = computed(() => {
  const rows = [...filteredItems.value]
  const key = shopSortKey.value
  if (!key) return rows
  const dir = shopSortDir.value === 'asc' ? 1 : -1
  rows.sort((a, b) => {
    const av = Number(a[key] ?? 0)
    const bv = Number(b[key] ?? 0)
    if (av === bv) return String(a.shop_id).localeCompare(String(b.shop_id))
    return av > bv ? dir : -dir
  })
  return rows
})

const shopPage = ref(1)
const shopPageSize = ref(20)
const pagedShopItems = computed(() => {
  const start = (shopPage.value - 1) * shopPageSize.value
  return sortedShopItems.value.slice(start, start + shopPageSize.value)
})

function toggleShopSort(key: ShopSortKey) {
  if (shopSortKey.value === key) {
    shopSortDir.value = shopSortDir.value === 'desc' ? 'asc' : 'desc'
  } else {
    shopSortKey.value = key
    shopSortDir.value = 'desc'
  }
  shopPage.value = 1
}

function shopSortMark(key: ShopSortKey) {
  if (shopSortKey.value !== key) return ''
  return shopSortDir.value === 'asc' ? ' ↑' : ' ↓'
}

watch(operatorFilter, () => {
  shopPage.value = 1
})

watch(shopQuery, () => {
  shopPage.value = 1
})

watch([shopPageSize], () => {
  shopPage.value = 1
})

const roleLabel = computed(() => {
  if (isSuperAdmin.value) return '超级管理员 · 全部店铺'
  if (isFinance.value) return '财务 · 全部店铺'
  return `运营 · ${currentUser.value?.display_name || ''}`
})

const profitRate = computed(() => {
  const sales = Number(totals.value.today_sales) || 0
  const profit = Number(totals.value.today_profit) || 0
  if (sales <= 0) return null
  return Math.round((profit / sales) * 1000) / 10
})

const shopCount = computed(() => filteredItems.value.length)

function fmtDelta(pct: number | null | undefined) {
  if (pct == null || Number.isNaN(pct)) return '—'
  const sign = pct > 0 ? '+' : ''
  return `${sign}${pct}%`
}

function fmt(n: number, digits = 2) {
  return n.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

const chartAxis = {
  axisLabel: { color: '#86868b', fontSize: 11 },
  axisLine: { lineStyle: { color: 'rgba(0,0,0,0.08)' } },
  splitLine: { lineStyle: { color: 'rgba(0,0,0,0.05)' } },
}

/** 柱状图轴标签：优先短 shop_id，避免长店名挤在一起并被截断丢后缀 */
function shopChartAxisLabel(r: HomeShopStatRow): string {
  const id = String(r.shop_id || '').trim()
  if (id) return id
  const n = String(r.shop_name || '').trim()
  if (n.length <= 12) return n
  // 无 id 时保留后缀，避免 QZO-CONSUL-TK11 变成 QZO-CONSUL-T…
  return `…${n.slice(-11)}`
}

const todayChartShopCount = computed(() => filteredItems.value.length)

const todayChartHeight = computed(() => {
  const n = todayChartShopCount.value
  if (n > 14) return '380px'
  if (n > 10) return '360px'
  return '320px'
})

const todayChartOption = computed<EChartsCoreOption>(() => {
  const rows = filteredItems.value
  const n = rows.length
  const labels = rows.map((r) => shopChartAxisLabel(r))
  // 超过约 10 店：滑动窗口，避免轴标签挤成一坨
  const windowSize = 10
  const needZoom = n > windowSize
  const zoomEnd = needZoom ? Math.max(8, Math.round((windowSize / n) * 100)) : 100

  return {
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(255,255,255,0.96)',
      borderColor: 'rgba(0,0,0,0.08)',
      textStyle: { color: '#1d1d1f', fontSize: 12 },
      // 悬停始终展示完整店名，不依赖已被缩短的轴标签
      formatter: (params: unknown) => {
        const list = Array.isArray(params) ? params : []
        if (!list.length) return ''
        const idx = Number((list[0] as { dataIndex?: number }).dataIndex ?? 0)
        const row = rows[idx]
        if (!row) return ''
        const fullName = String(row.shop_name || row.shop_id || '')
        const sid = String(row.shop_id || '').trim()
        const title =
          sid && fullName && fullName !== sid ? `${fullName}（${sid}）` : fullName || sid
        const lines = [
          `<div style="font-weight:650;margin-bottom:6px;max-width:280px;white-space:normal;word-break:break-all">${title}</div>`,
        ]
        for (const p of list as Array<{
          marker?: string
          seriesName?: string
          value?: number
        }>) {
          lines.push(
            `${p.marker || ''}${p.seriesName || ''}：${fmt(Number(p.value) || 0)}`,
          )
        }
        lines.push(`订单：${Number(row.today_orders || 0).toLocaleString()}`)
        return lines.join('<br/>')
      },
    },
    legend: {
      data: ['销售额', '毛利'],
      top: 0,
      right: 0,
      icon: 'roundRect',
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { color: '#86868b', fontSize: 12 },
    },
    grid: {
      left: 52,
      right: 12,
      top: 36,
      bottom: needZoom ? 72 : n > 4 ? 52 : 40,
    },
    dataZoom: needZoom
      ? [
          {
            type: 'slider',
            height: 18,
            bottom: 6,
            start: 0,
            end: zoomEnd,
            brushSelect: false,
            borderColor: 'rgba(0,0,0,0.08)',
            fillerColor: 'rgba(0,113,227,0.12)',
            handleSize: '80%',
            textStyle: { color: '#86868b', fontSize: 10 },
          },
          {
            type: 'inside',
            start: 0,
            end: zoomEnd,
            zoomOnMouseWheel: false,
            moveOnMouseWheel: true,
            moveOnMouseMove: true,
          },
        ]
      : undefined,
    xAxis: {
      type: 'category',
      data: labels,
      axisTick: { show: false },
      axisLabel: {
        ...chartAxis.axisLabel,
        rotate: n > 6 ? 36 : n > 4 ? 28 : 0,
        interval: 0,
        hideOverlap: true,
      },
      axisLine: chartAxis.axisLine,
    },
    yAxis: {
      type: 'value',
      axisLabel: chartAxis.axisLabel,
      splitLine: chartAxis.splitLine,
    },
    series: [
      {
        name: '销售额',
        type: 'bar',
        data: rows.map((r) => r.today_sales),
        itemStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: '#3d9cf0' },
              { offset: 1, color: '#0071e3' },
            ],
          },
          borderRadius: [6, 6, 0, 0],
        },
        barMaxWidth: 28,
        barGap: '28%',
      },
      {
        name: '毛利',
        type: 'bar',
        data: rows.map((r) => r.today_profit),
        itemStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: '#5dd879' },
              { offset: 1, color: '#248a3d' },
            ],
          },
          borderRadius: [6, 6, 0, 0],
        },
        barMaxWidth: 28,
      },
    ],
  }
})

/** 与「今日店铺销售与毛利」柱状图同一数据源：直接汇总 items */
const liveTodayPoint = computed(() => {
  const today = date.value || mexicoToday()
  let sales = 0
  let profit = 0
  let orders = 0
  for (const r of items.value) {
    sales += Number(r.today_sales) || 0
    profit += Number(r.today_profit) || 0
    orders += Number(r.today_orders) || 0
  }
  return {
    date: today,
    sales: Math.round(sales * 100) / 100,
    profit: Math.round(profit * 100) / 100,
    orders,
  }
})

function buildTrendLineOption(
  points: Array<{ date: string; sales: number; profit: number; orders: number }>,
  opts: { dense?: boolean } = {},
): EChartsCoreOption {
  const dense = Boolean(opts.dense)
  const n = points.length
  const labelInterval =
    dense && n > 20 ? Math.max(1, Math.ceil(n / 12) - 1) : dense && n > 12 ? 1 : 0
  return {
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(255,255,255,0.96)',
      borderColor: 'rgba(0,0,0,0.08)',
      textStyle: { color: '#1d1d1f', fontSize: 12 },
      formatter: (params: unknown) => {
        const rows = Array.isArray(params) ? params : []
        if (!rows.length) return ''
        const idx = Number((rows[0] as { dataIndex?: number }).dataIndex ?? 0)
        const pt = points[idx]
        const title = pt?.date || String((rows[0] as { axisValue?: string }).axisValue || '')
        const lines = [`<div style="font-weight:600;margin-bottom:4px">${title}</div>`]
        for (const r of rows as Array<{
          marker?: string
          seriesName?: string
          value?: number
        }>) {
          lines.push(
            `${r.marker || ''}${r.seriesName || ''}：${fmt(Number(r.value) || 0)}`,
          )
        }
        if (pt) lines.push(`订单：${pt.orders.toLocaleString()}`)
        return lines.join('<br/>')
      },
    },
    legend: {
      data: ['销售额', '毛利'],
      top: 0,
      right: 0,
      icon: 'circle',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: '#86868b', fontSize: 12 },
    },
    grid: { left: 56, right: 20, top: 36, bottom: dense ? 40 : 36 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: points.map((p) => String(p.date).slice(5, 10)),
      axisTick: { show: false },
      axisLabel: {
        ...chartAxis.axisLabel,
        interval: labelInterval,
        hideOverlap: true,
      },
      axisLine: chartAxis.axisLine,
    },
    yAxis: {
      type: 'value',
      axisLabel: chartAxis.axisLabel,
      splitLine: chartAxis.splitLine,
    },
    series: [
      {
        name: '销售额',
        type: 'line',
        smooth: true,
        symbol: dense ? 'none' : 'circle',
        symbolSize: dense ? 4 : 7,
        showSymbol: !dense,
        data: points.map((p) => Number(p.sales) || 0),
        itemStyle: { color: '#0071e3' },
        lineStyle: { width: 2.5, color: '#0071e3' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(0, 113, 227, 0.22)' },
              { offset: 1, color: 'rgba(0, 113, 227, 0.01)' },
            ],
          },
        },
      },
      {
        name: '毛利',
        type: 'line',
        smooth: true,
        symbol: dense ? 'none' : 'circle',
        symbolSize: dense ? 4 : 7,
        showSymbol: !dense,
        data: points.map((p) => Number(p.profit) || 0),
        itemStyle: { color: '#c47a00' },
        lineStyle: { width: 2.5, color: '#c47a00' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(196, 122, 0, 0.16)' },
              { offset: 1, color: 'rgba(196, 122, 0, 0.01)' },
            ],
          },
        },
      },
    ],
  }
}

const d7ChartOption = computed<EChartsCoreOption>(() => {
  // 历史日用 daily_trend；「今天」一律用 liveTodayPoint（与柱状图同口径），
  // 不依赖 totals / 日期字符串匹配，避免今日点卡在 0。
  const today = liveTodayPoint.value.date
  const hist = dailyTrend.value
    .map((p) => ({
      date: String(p.date).slice(0, 10),
      sales: Number(p.sales) || 0,
      profit: Number(p.profit) || 0,
      orders: Number(p.orders) || 0,
    }))
    .filter((p) => p.date && p.date !== today)
    .slice(-6)
  const points = [...hist, { ...liveTodayPoint.value }]
  return buildTrendLineOption(points)
})

const monthTrendPoints = computed(() => {
  const today = liveTodayPoint.value.date
  const take = monthTrendRange.value === 'half' ? 15 : 30
  const hist = monthlyTrend.value
    .map((p) => ({
      date: String(p.date).slice(0, 10),
      sales: Number(p.sales) || 0,
      profit: Number(p.profit) || 0,
      orders: Number(p.orders) || 0,
    }))
    .filter((p) => p.date && p.date !== today)
  const need = Math.max(0, take - 1)
  return [...hist.slice(-need), { ...liveTodayPoint.value }]
})

const monthTrendLabel = computed(() =>
  monthTrendRange.value === 'half' ? '近 15 日' : '近 30 日',
)

const monthChartOption = computed<EChartsCoreOption>(() =>
  buildTrendLineOption(monthTrendPoints.value, { dense: true }),
)

function startPolling() {
  pollTimer = setInterval(() => void load(true), POLL_MS)
  visHandler = () => {
    if (document.visibilityState === 'visible') void load(true)
  }
  document.addEventListener('visibilitychange', visHandler)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  if (visHandler) {
    document.removeEventListener('visibilitychange', visHandler)
    visHandler = null
  }
  if (detailRangeTimer) {
    clearTimeout(detailRangeTimer)
    detailRangeTimer = null
  }
}

onMounted(() => {
  void load()
  startPolling()
  if (settleTimer) clearTimeout(settleTimer)
  settleTimer = setTimeout(() => {
    pageSettled.value = true
    settleTimer = null
  }, 1100)
})

onActivated(() => {
  // KeepAlive 返回：保留旧数据，静默刷新；图表由 EChart.onActivated resize
  if (pageSettled.value) {
    void load(true)
  }
})

onUnmounted(() => {
  stopPolling()
  if (settleTimer) {
    clearTimeout(settleTimer)
    settleTimer = null
  }
})
</script>

<template>
  <div class="home-stats" :class="{ 'is-page-settled': pageSettled }">
    <header class="hero fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · Mexico</p>
        <h1>经营看板</h1>
        <p class="hero-desc">
          {{ roleLabel }}
          <span class="dot">·</span>
          墨西哥业务日 {{ date || '—' }}
          <span class="dot">·</span>
          今日约每 {{ POLL_MS / 60000 }} 分钟刷新
          <span class="dot">·</span>
          仅展示已核算毛利
        </p>
      </div>
      <div class="hero-right">
        <MexicoClock />
        <div class="hero-actions">
          <button type="button" class="btn btn-sm btn-ghost-solid" :disabled="loading" @click="openDetail">
            毛利明细
          </button>
          <button type="button" class="btn btn-sm btn-primary" :disabled="loading" @click="load()">
            {{ loading ? '刷新中…' : '刷新' }}
          </button>
        </div>
      </div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <section class="kpi-strip fade-up fade-up-d1" aria-label="今日汇总">
      <article class="kpi accent-blue">
        <span class="kpi-label">今日订单</span>
        <strong class="kpi-value">{{ totals.today_orders.toLocaleString() }}</strong>
        <span class="kpi-foot">{{ shopCount }} 店 · 较昨日 {{ fmtDelta(totals.orders_change_pct) }}</span>
      </article>
      <article class="kpi accent-blue">
        <span class="kpi-label">今日销售额</span>
        <strong class="kpi-value num">{{ fmt(totals.today_sales) }}</strong>
        <span class="kpi-foot">CNY · 较昨日 {{ fmtDelta(totals.sales_change_pct) }}</span>
      </article>
      <article class="kpi accent-green">
        <span class="kpi-label">今日毛利</span>
        <strong
          class="kpi-value num"
          :class="{ 'is-pos': totals.today_profit > 0, 'is-neg': totals.today_profit < 0 }"
        >
          {{ fmt(totals.today_profit) }}
        </strong>
        <span class="kpi-foot">较昨日 {{ fmtDelta(totals.profit_change_pct) }}</span>
      </article>
      <article class="kpi accent-amber">
        <span class="kpi-label">毛利率 / 客单价</span>
        <strong class="kpi-value">
          {{ profitRate == null ? '—' : `${profitRate}%` }}
          <span class="kpi-sub">· {{ fmt(totals.avg_order_sales || 0) }}</span>
        </strong>
        <span class="kpi-foot">核算覆盖 {{ totals.profit_coverage_pct ?? 0 }}%</span>
      </article>
    </section>

    <section v-if="riskStats" class="panel insight-panel fade-up fade-up-d2">
      <div class="insight-head">
        <div>
          <h2 class="insight-title">供应链与待办</h2>
          <p class="muted insight-desc">库存风险与需处理事项</p>
        </div>
        <RouterLink class="btn btn-sm" to="/app/tiktok/supply">供应链仪表盘</RouterLink>
      </div>
      <div class="insight-metrics">
        <div class="insight-metric">
          <span>真库存</span>
          <strong>{{ riskStats.inventory.total_avail.toLocaleString() }}</strong>
        </div>
        <div class="insight-metric warn">
          <span>低库存</span>
          <strong>{{ riskStats.inventory.low_stock_sku }}</strong>
        </div>
        <div class="insight-metric warn">
          <span>断货中</span>
          <strong>{{ riskStats.inventory.stockout_open }}</strong>
        </div>
        <div class="insight-metric">
          <span>映射待处理</span>
          <strong>{{ riskStats.link_health.pending_map_lines }}</strong>
        </div>
      </div>
      <div v-if="riskStats.todos.length" class="todo-chips">
        <RouterLink
          v-for="(t, i) in riskStats.todos.slice(0, 5)"
          :key="`${t.kind}-${i}`"
          :to="t.href"
          class="todo-chip"
          :class="t.level || 'info'"
        >
          {{ t.title }}
        </RouterLink>
      </div>
    </section>

    <p v-if="error" class="err banner fade-up">{{ error }}</p>
    <p v-if="loading && items.length === 0" class="muted loading-hint fade-up">加载中…</p>

    <section
      v-if="items.length > 0 || dailyTrend.length > 0"
      class="charts fade-up fade-up-d2"
    >
      <div class="chart-panel">
        <div class="section-label">
          <h2>今日店铺对比</h2>
          <span class="muted">
            {{
              todayChartShopCount > 10
                ? '轴为店铺 ID · 可拖底栏翻页 · 悬停看全名'
                : '轴为店铺 ID · 悬停看全名'
            }}
          </span>
        </div>
        <EChart :option="todayChartOption" :height="todayChartHeight" />
      </div>
      <div class="chart-panel">
        <div class="section-label">
          <h2>近 7 日趋势</h2>
          <span class="muted">今日与柱状图同口径</span>
        </div>
        <EChart
          :key="`d7-${liveTodayPoint.date}-${liveTodayPoint.sales}-${liveTodayPoint.profit}`"
          :option="d7ChartOption"
          height="320px"
        />
      </div>
    </section>

    <section
      v-if="items.length > 0 || monthlyTrend.length > 0"
      class="month-trend fade-up fade-up-d2"
    >
      <div class="chart-panel chart-panel-wide">
        <div class="section-label">
          <div class="section-label-left">
            <h2>月趋势</h2>
            <span class="muted">{{ monthTrendLabel }} · 与近 7 日同口径</span>
          </div>
          <div class="range-switch" role="group" aria-label="月趋势范围">
            <button
              type="button"
              class="range-btn"
              :class="{ active: monthTrendRange === 'half' }"
              @click="monthTrendRange = 'half'"
            >
              半月
            </button>
            <button
              type="button"
              class="range-btn"
              :class="{ active: monthTrendRange === 'month' }"
              @click="monthTrendRange = 'month'"
            >
              月
            </button>
          </div>
        </div>
        <EChart
          :key="`m-${monthTrendRange}-${liveTodayPoint.date}-${liveTodayPoint.sales}-${liveTodayPoint.profit}`"
          :option="monthChartOption"
          height="320px"
        />
      </div>
    </section>

    <section class="panel fade-up fade-up-d3">
      <div class="panel-head">
        <div class="section-label tight">
          <h2>店铺明细</h2>
          <span class="muted">今日 + 近 7 日</span>
        </div>
        <div class="panel-tools">
          <label class="op-filter shop-filter">
            <span>店铺</span>
            <input
              v-model="shopQuery"
              type="search"
              placeholder="名称 / ID，如 tk-17"
              aria-label="按店铺名称或 ID 筛选"
            />
          </label>
          <label
            v-if="canViewAllShops && operators.length > 0"
            class="op-filter"
          >
            <span>运营</span>
            <select v-model="operatorFilter">
              <option value="">全部运营</option>
              <option
                v-for="op in operators"
                :key="op.user_id"
                :value="String(op.user_id)"
              >
                {{ op.display_name || op.username }}
              </option>
            </select>
          </label>
          <span class="count-pill">{{ filteredItems.length }} 店</span>
        </div>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>店铺</th>
              <th>运营</th>
              <th class="num-col sortable" @click="toggleShopSort('today_orders')">
                今日订单{{ shopSortMark('today_orders') }}
              </th>
              <th class="num-col sortable" @click="toggleShopSort('today_sales')">
                今日销售{{ shopSortMark('today_sales') }}
              </th>
              <th class="num-col sortable" @click="toggleShopSort('today_profit')">
                今日毛利{{ shopSortMark('today_profit') }}
              </th>
              <th class="num-col sortable" @click="toggleShopSort('d7_orders')">
                近7日订单{{ shopSortMark('d7_orders') }}
              </th>
              <th class="num-col sortable" @click="toggleShopSort('d7_sales')">
                近7日销售{{ shopSortMark('d7_sales') }}
              </th>
              <th class="num-col sortable" @click="toggleShopSort('d7_profit')">
                近7日毛利{{ shopSortMark('d7_profit') }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && filteredItems.length === 0">
              <td colspan="8" class="empty muted">
                {{
                  shopQuery.trim()
                    ? '没有匹配的店铺，请调整关键词'
                    : isSuperAdmin || isFinance
                      ? operatorFilter
                        ? '该运营暂无店铺数据'
                        : '暂无店铺数据'
                      : '尚未绑定店铺，请到「店铺管理」申请绑定'
                }}
              </td>
            </tr>
            <tr v-for="r in pagedShopItems" :key="r.shop_id">
              <td>
                <div class="shop">{{ r.shop_name }}</div>
                <div class="muted mono">{{ r.shop_id }}</div>
              </td>
              <td>
                <span class="op-chip">{{ r.operator || '—' }}</span>
              </td>
              <td class="num-col">{{ r.today_orders }}</td>
              <td class="num-col">{{ fmt(r.today_sales) }}</td>
              <td
                class="num-col"
                :class="{
                  'gp-pos': r.today_profit > 0,
                  'gp-neg': r.today_profit < 0,
                }"
              >
                {{ fmt(r.today_profit) }}
              </td>
              <td class="num-col muted">{{ r.d7_orders }}</td>
              <td class="num-col muted">{{ fmt(r.d7_sales) }}</td>
              <td
                class="num-col"
                :class="{
                  'gp-pos': r.d7_profit > 0,
                  'gp-neg': r.d7_profit < 0,
                }"
              >
                {{ fmt(r.d7_profit) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pagination
        v-model:page="shopPage"
        v-model:page-size="shopPageSize"
        :total="filteredItems.length"
      />
    </section>

    <div
      v-if="detailOpen"
      class="drawer-mask"
      role="presentation"
      @click.self="closeDetail"
    >
      <aside class="drawer" role="dialog" aria-label="毛利明细">
        <header class="drawer-head">
          <div>
            <h2>毛利明细</h2>
            <p class="muted">
              墨西哥 {{ detailRangeLabel }} · 共 {{ detailSummary.orders }} 单
              <template
                v-if="
                  detailSummary.profit_orders > 0 &&
                  detailSummary.profit_orders < detailSummary.orders
                "
              >
                （已核算毛利 {{ detailSummary.profit_orders }} 单）
              </template>
              · 销售 {{ fmt(detailSummary.sales) }} · 毛利
              {{ fmt(detailSummary.profit) }}
            </p>
          </div>
          <button type="button" class="btn btn-sm" @click="closeDetail">关闭</button>
        </header>

        <div class="drawer-filters">
          <DateRangePicker
            v-model:start="detailStart"
            v-model:end="detailEnd"
            label="区间"
            :max="mexicoTodayStr"
          />
          <label>
            店铺
            <select v-model="detailShopId" aria-label="按店铺筛选">
              <option value="">全部店铺</option>
              <option
                v-for="s in detailShopOptions"
                :key="s.shop_id"
                :value="s.shop_id"
              >
                {{ s.shop_name }}
              </option>
            </select>
          </label>
          <label>
            卖家SKU
            <input
              v-model="detailSellerSku"
              type="search"
              placeholder="模糊匹配"
              aria-label="卖家SKU筛选"
            />
          </label>
          <label>
            本地SKU
            <input
              v-model="detailLocalSku"
              type="search"
              placeholder="模糊匹配"
              aria-label="本地SKU筛选"
            />
          </label>
          <label v-if="detailGroupBy === 'order'" class="checkbox-inline">
            <input v-model="detailShowInactive" type="checkbox" />
            显示无效订单（取消/未付）
          </label>
          <button type="button" class="btn btn-sm" @click="setDetailToday">今天</button>
          <button type="button" class="btn btn-sm btn-primary" @click="toggleGroupBy">
            {{ detailGroupBy === 'order' ? '切换店铺维度' : '切换订单维度' }}
          </button>
        </div>

        <p v-if="detailError" class="err pad">{{ detailError }}</p>
        <p v-if="detailLoading && displayDetailRows.length === 0" class="muted pad">加载中…</p>

        <div class="drawer-body">
          <table v-if="detailGroupBy === 'order'" class="data-table">
            <thead>
              <tr>
                <th>店铺</th>
                <th>订单号</th>
                <th>卖家SKU</th>
                <th>本地SKU</th>
                <th>物流追踪</th>
                <th>日期</th>
                <th>状态</th>
                <th class="num-col sortable" @click="toggleDetailSort('sales')">
                  销售{{ detailSortMark('sales') }}
                </th>
                <th class="num-col sortable" @click="toggleDetailSort('gross_profit')">
                  毛利{{ detailSortMark('gross_profit') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!detailLoading && displayDetailRows.length === 0">
                <td colspan="9" class="empty muted">所选区间暂无毛利明细</td>
              </tr>
              <tr
                v-for="(r, i) in displayDetailRows"
                :key="`ord-${r.shop_id}-${r.order_id}-${i}`"
                :class="{ 'row-inactive': r.is_inactive || isInactiveProfitOrderStatus(r.status) }"
              >
                <td>
                  <div class="shop">{{ shopDisplayName(r.shop_name || '', r.shop_id || '') }}</div>
                  <div class="muted mono">{{ r.shop_id }}</div>
                </td>
                <td class="mono">{{ r.order_id || '—' }}</td>
                <td class="mono">{{ r.seller_sku || '—' }}</td>
                <td class="mono">{{ r.local_sku || '—' }}</td>
                <td class="mono">{{ r.tracking_id || '—' }}</td>
                <td class="mono">{{ r.create_date || '—' }}</td>
                <td>
                  {{ r.status || '—' }}
                  <span v-if="r.profit_ready === false" class="muted tiny"> · 未核算</span>
                </td>
                <td class="num-col">{{ fmt(r.sales) }}</td>
                <td
                  class="num-col"
                  :class="{
                    'gp-pos': r.gross_profit > 0,
                    'gp-neg': r.gross_profit < 0,
                  }"
                >
                  {{ fmt(r.gross_profit) }}
                </td>
              </tr>
            </tbody>
          </table>

          <table v-else class="data-table">
            <thead>
              <tr>
                <th>店铺</th>
                <th class="num-col sortable" @click="toggleDetailSort('orders')">
                  订单数{{ detailSortMark('orders') }}
                </th>
                <th class="num-col sortable" @click="toggleDetailSort('profit_orders')">
                  已核算{{ detailSortMark('profit_orders') }}
                </th>
                <th class="num-col sortable" @click="toggleDetailSort('sales')">
                  销售额{{ detailSortMark('sales') }}
                </th>
                <th class="num-col sortable" @click="toggleDetailSort('gross_profit')">
                  毛利{{ detailSortMark('gross_profit') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!detailLoading && displayDetailRows.length === 0">
                <td colspan="5" class="empty muted">所选区间暂无店铺汇总</td>
              </tr>
              <tr v-for="(r, i) in displayDetailRows" :key="`shop-${r.shop_id}-${i}`">
                <td>
                  <div class="shop">{{ shopDisplayName(r.shop_name || '', r.shop_id || '') }}</div>
                  <div class="muted mono">{{ r.shop_id }}</div>
                </td>
                <td class="num-col">{{ r.orders ?? 0 }}</td>
                <td class="num-col">{{ r.profit_orders ?? 0 }}</td>
                <td class="num-col">{{ fmt(r.sales) }}</td>
                <td
                  class="num-col"
                  :class="{
                    'gp-pos': r.gross_profit > 0,
                    'gp-neg': r.gross_profit < 0,
                  }"
                >
                  {{ fmt(r.gross_profit) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <footer class="drawer-foot">
          <Pagination
            v-model:page="detailPage"
            v-model:page-size="detailPageSize"
            :total="detailTotal"
          />
        </footer>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.home-stats {
  --board-ink: #1d1d1f;
  --board-soft: #6e6e73;
  --board-line: rgba(0, 0, 0, 0.08);
  position: relative;
}

.home-stats::before {
  content: '';
  position: fixed;
  inset: 0 0 auto auto;
  width: min(520px, 55vw);
  height: min(420px, 50vh);
  pointer-events: none;
  z-index: 0;
  background:
    radial-gradient(ellipse at 80% 0%, rgba(0, 113, 227, 0.09), transparent 60%),
    radial-gradient(ellipse at 100% 30%, rgba(36, 138, 61, 0.05), transparent 55%);
}

.hero,
.kpi.accent-red::before {
  background: #dc2626;
}

.insight-panel {
  margin-bottom: 14px;
  padding: 16px 18px;
  border-radius: 16px;
  background: #fff;
  border: 1px solid var(--board-line);
}
.insight-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 14px;
}
.insight-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.insight-desc {
  margin: 4px 0 0;
  font-size: 12px;
}
.insight-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}
@media (max-width: 768px) {
  .insight-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 420px) {
  .insight-metrics { grid-template-columns: 1fr; }
}
.insight-metric {
  padding: 10px 12px;
  border-radius: 10px;
  background: #f5f5f7;
}
.insight-metric span {
  display: block;
  font-size: 11px;
  color: var(--board-soft);
  margin-bottom: 4px;
}
.insight-metric strong {
  font-size: 18px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}
.insight-metric.warn strong {
  color: #ff3b30;
}
.todo-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.todo-chip {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 12px;
  text-decoration: none;
  color: #1d1d1f;
  background: #f5f5f7;
  border: 1px solid rgba(0, 0, 0, 0.06);
  max-width: 100%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.todo-chip.warn {
  background: #fff8eb;
  border-color: rgba(255, 159, 10, 0.35);
  color: #9a6700;
}
.todo-chip.error {
  background: #fff0f0;
  border-color: rgba(255, 59, 48, 0.35);
  color: #b42318;
}
.kpi-sub {
  font-size: 16px;
  font-weight: 500;
  color: var(--board-soft);
}

.todo-panel {
  margin: 0 0 20px;
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: #fff;
}
.section-subtitle {
  margin: 0 0 10px;
  font-size: 15px;
  font-weight: 600;
}
.todo-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.todo-item {
  display: block;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  text-decoration: none;
  color: inherit;
}
.todo-item.warn {
  border-color: #f59e0b;
  background: #fffbeb;
}
.todo-item.error {
  border-color: #ef4444;
  background: #fef2f2;
}
.todo-item .muted {
  display: block;
  font-size: 12px;
  margin-top: 4px;
}

.kpi-strip,
.charts,
.month-trend,
.panel,
.banner,
.loading-hint {
  position: relative;
  z-index: 1;
}

.hero {
  position: relative;
  overflow: hidden;
  border-radius: 20px;
  padding: 22px 22px 18px;
  margin-bottom: 14px;
  background:
    radial-gradient(ellipse 80% 120% at 100% -20%, rgba(0, 113, 227, 0.16), transparent 55%),
    radial-gradient(ellipse 60% 80% at 0% 100%, rgba(52, 199, 89, 0.08), transparent 50%),
    linear-gradient(165deg, #fbfbfd 0%, #eef2f7 100%);
  border: 1px solid var(--board-line);
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  align-items: flex-end;
}

.hero-glow {
  position: absolute;
  inset: auto -18% -45% auto;
  width: 260px;
  height: 260px;
  background: radial-gradient(circle, rgba(0, 113, 227, 0.14), transparent 70%);
  pointer-events: none;
  animation: glowDrift 8s ease-in-out infinite alternate;
}

@keyframes glowDrift {
  from {
    transform: translate(0, 0) scale(1);
  }
  to {
    transform: translate(-18px, -12px) scale(1.08);
  }
}

.hero-copy {
  position: relative;
  z-index: 1;
  min-width: 220px;
}

.hero h1 {
  margin: 0 0 6px;
  font-size: 28px;
  font-weight: 650;
  letter-spacing: -0.03em;
  line-height: 1.15;
}

.hero-desc {
  margin: 0;
  font-size: 13px;
  color: var(--board-soft);
  max-width: 46em;
  line-height: 1.5;
}

.dot {
  margin: 0 4px;
  opacity: 0.5;
}

.hero-right {
  position: relative;
  z-index: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
}

.hero-actions {
  position: relative;
  z-index: 1;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.btn-ghost-solid {
  background: rgba(255, 255, 255, 0.78);
  border: 1px solid var(--board-line);
  color: var(--board-ink);
}

.btn-ghost-solid:hover {
  background: #fff;
}

.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.kpi {
  position: relative;
  overflow: hidden;
  border-radius: 16px;
  padding: 16px 16px 14px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid var(--board-line);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.8) inset, var(--shadow-soft);
  display: flex;
  flex-direction: column;
  gap: 6px;
  transition: transform 0.25s var(--ease), box-shadow 0.25s var(--ease);
}

.kpi:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.06);
}

.kpi::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  border-radius: 16px 0 0 16px;
}

.kpi.accent-blue::before {
  background: linear-gradient(180deg, #3d9cf0, #0071e3);
}

.kpi.accent-green::before {
  background: linear-gradient(180deg, #5dd879, #248a3d);
}

.kpi.accent-amber::before {
  background: linear-gradient(180deg, #f0c14d, #c47a00);
}

.kpi-label {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--board-soft);
}

.kpi-value {
  font-size: 26px;
  font-weight: 650;
  letter-spacing: -0.03em;
  line-height: 1.15;
  color: var(--board-ink);
}

.kpi-value.num {
  font-variant-numeric: tabular-nums;
}

.kpi-value.is-pos {
  color: #0a7a32;
}

.kpi-value.is-neg {
  color: #d70015;
}

.kpi-foot {
  font-size: 11px;
  color: var(--text-secondary);
}

.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.month-trend {
  margin-bottom: 14px;
}

.month-trend .section-label {
  align-items: center;
}

.chart-panel,
.panel {
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.94);
  border: 1px solid var(--board-line);
  box-shadow: var(--shadow-soft);
}

.chart-panel {
  padding: 14px 14px 8px;
}

.chart-panel-wide {
  width: 100%;
}

.section-label {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 4px;
  padding: 0 2px;
}

.section-label-left {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}

.range-switch {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: 10px;
  background: rgba(0, 0, 0, 0.04);
  border: 1px solid var(--board-line);
  flex-shrink: 0;
}

.range-btn {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--board-soft);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  padding: 7px 12px;
  border-radius: 8px;
  cursor: pointer;
  transition:
    background 0.15s ease,
    color 0.15s ease,
    box-shadow 0.15s ease;
}

.range-btn:hover {
  color: var(--board-ink);
}

.range-btn.active {
  background: #fff;
  color: var(--board-ink);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}

.section-label.tight {
  margin-bottom: 0;
}

.section-label h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  letter-spacing: -0.02em;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 16px 10px;
}

.panel-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.op-filter {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--board-soft);
}

.op-filter select {
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 6px 10px;
  min-height: 32px;
  background: #fff;
  color: var(--board-ink);
  font-weight: 500;
}

.shop-filter input {
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 6px 10px;
  min-height: 32px;
  min-width: 160px;
  max-width: 220px;
  background: #fff;
  color: var(--board-ink);
  font-weight: 500;
  font-size: 13px;
}

.count-pill {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 980px;
  font-size: 12px;
  font-weight: 600;
  background: rgba(0, 113, 227, 0.08);
  color: #0071e3;
}

.table-scroll {
  overflow: auto;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.data-table th,
.data-table td {
  padding: 11px 14px;
  border-bottom: 1px solid var(--board-line);
  text-align: left;
  white-space: nowrap;
}

.data-table th {
  background: linear-gradient(180deg, #f7f8fa, #f3f4f6);
  font-weight: 600;
  font-size: 12px;
  color: var(--board-soft);
  letter-spacing: 0.02em;
}

.table-scroll .data-table th {
  position: sticky;
  top: 0;
  z-index: 1;
}

.data-table th.sortable {
  cursor: pointer;
  user-select: none;
  color: var(--board-ink);
}

.data-table th.sortable:hover {
  color: #0071e3;
}

.data-table tbody tr {
  transition: background 0.15s var(--ease);
}

.data-table tbody tr:hover {
  background: rgba(0, 113, 227, 0.03);
}

.data-table .num-col {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.data-table .empty {
  text-align: center;
  padding: 28px 14px;
}

.shop {
  font-weight: 600;
}

.tiny {
  font-size: 12px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.op-chip {
  display: inline-flex;
  padding: 3px 9px;
  border-radius: 980px;
  background: rgba(0, 0, 0, 0.04);
  font-size: 12px;
  font-weight: 500;
}

.err {
  color: #d70015;
}

.banner {
  background: rgba(255, 59, 48, 0.08);
  padding: 12px 14px;
  border-radius: 12px;
  margin-bottom: 12px;
  font-size: 14px;
}

.loading-hint {
  margin: 0 0 12px;
}

.pad {
  padding: 0 18px;
}

.gp-pos {
  color: #0a7a32;
  font-weight: 600;
}

.gp-neg {
  color: #d70015;
  font-weight: 600;
}

.drawer-mask {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.38);
  backdrop-filter: blur(2px);
  z-index: 40;
  display: flex;
  justify-content: flex-end;
  animation: maskIn 0.2s var(--ease);
}

@keyframes maskIn {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}

.drawer {
  width: min(960px, 100%);
  height: 100%;
  background: var(--bg-elevated, #fff);
  box-shadow: -12px 0 40px rgba(0, 0, 0, 0.14);
  display: flex;
  flex-direction: column;
  animation: drawerIn 0.28s var(--ease);
}

@keyframes drawerIn {
  from {
    opacity: 0.6;
  }
  to {
    opacity: 1;
  }
}

.drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--border);
  background: linear-gradient(180deg, #fbfbfd, #fff);
}

.drawer-head h2 {
  margin: 0 0 4px;
  font-size: 18px;
  letter-spacing: -0.02em;
}

.drawer-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: end;
  padding: 12px 18px;
  border-bottom: 1px solid var(--border);
  background: #fafafa;
}

.drawer-filters label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--text-secondary, #666);
}

.drawer-filters input[type='date'],
.drawer-filters input[type='search'],
.drawer-filters select {
  min-width: 150px;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #fff;
}

.drawer-filters input[type='search'] {
  min-width: 140px;
}

.drawer-filters select {
  min-width: 160px;
  max-width: 220px;
}

.drawer-filters .checkbox-inline {
  flex-direction: row;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text);
  white-space: nowrap;
}

.drawer-filters .checkbox-inline input {
  margin: 0;
}

.data-table tr.row-inactive td {
  color: #a1a1a6;
}

.data-table tr.row-inactive td.num-col {
  opacity: 0.75;
}

.drawer-body {
  flex: 1;
  overflow: auto;
  padding: 0 0 8px;
}

.drawer-foot {
  border-top: 1px solid var(--border);
  padding: 10px 16px;
}

.fade-up-d1 {
  animation-delay: 0.06s;
}

.fade-up-d2 {
  animation-delay: 0.12s;
}

.fade-up-d3 {
  animation-delay: 0.18s;
}

@media (max-width: 1100px) {
  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 960px) {
  .charts {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 720px) {
  .hero h1 {
    font-size: 24px;
  }

  .kpi-strip {
    grid-template-columns: 1fr;
  }

  .kpi-value {
    font-size: 22px;
  }
}
</style>
