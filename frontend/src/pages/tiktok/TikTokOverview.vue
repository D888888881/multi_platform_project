<script setup lang="ts">
import { computed, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import type { EChartsCoreOption } from 'echarts/core'
import EChart from '../../components/EChart.vue'
import FireBadge from '../../components/FireBadge.vue'
import OrderGeoMap from '../../components/OrderGeoMap.vue'
import Pagination from '../../components/Pagination.vue'
import MexicoClock from '../../components/MexicoClock.vue'
import DateRangePicker from '../../components/DateRangePicker.vue'
import { useAuth } from '../../stores/auth'
import {
  api,
  type HomeDailyTrendPoint,
  type HomeOperatorPerformanceRow,
  type HomePerformanceTrendTotals,
  type HomePerformanceTrendDailyAvg,
  type HomeProductDimProjectGroupRow,
  type HomeProductDimSkuRow,
  type HomeProductDimSpuRow,
  type HomeProfitDetailRow,
  type HomeProductStructureCharts,
  type HomeOrderGeoDistribution,
  type HomeOrderProfitBreakdown,
  type HomeRiskStats,
  type HomeShopStatRow,
  type HomeStockAgeDetail,
  type HomeStockAgeDetailItem,
  type StockAgeBatchRow,
} from '../../api/client'
import { clampMexicoDateRange, mexicoDateAddDays, mexicoToday } from '../../time'
import { isInactiveProfitOrderStatus } from '../../utils/tkOrderStatus'
import { toast } from '../../composables/toast'

const POLL_MS = 8 * 60_000

type TrendPreset = 'today' | 'd7' | 'd30' | 'last_month' | 'year' | 'custom'
type TrendGranularity = 'day' | 'week' | 'month'
type ChartSortKey = 'today_sales' | 'today_profit' | 'today_orders'
type ProductDimTab = 'sku' | 'spu' | 'project_group'
type ProductDimPreset = 'today' | 'yesterday' | 'd7' | 'd30' | 'month' | 'last_month' | 'custom'

const { isSuperAdmin, isTeamAdmin, isFinance, currentUser } = useAuth()

const loading = ref(true)
const selectedDate = ref(mexicoToday())
/** 用户手动选了非今日业务日后为 true，避免被自动拉回今天 */
const bizDateManual = ref(false)
const date = ref('')
const items = ref<HomeShopStatRow[]>([])
const trendPreset = ref<TrendPreset>('today')
const trendCustomStart = ref('')
const trendCustomEnd = ref('')
const trendLoading = ref(false)
const trendPoints = ref<HomeDailyTrendPoint[]>([])
const trendRange = ref({ start: '', end: '' })
const trendTotals = ref<HomePerformanceTrendTotals>({
  sales: 0,
  profit: 0,
  orders: 0,
  profit_rate: null,
  refund_rate: null,
  avg_order_sales: 0,
  roi: null,
  refund: 0,
})
const trendDailyAvg = ref<HomePerformanceTrendDailyAvg>({
  sales: 0,
  profit: 0,
  orders: 0,
  refund: 0,
  profit_rate: null,
  refund_rate: null,
  roi: null,
  avg_order_sales: 0,
  day_count: 1,
})
const trendDailyAvgBasis = ref<'range' | 'month_mtd'>('range')
const trendCompare = ref({
  sales_change_pct: null as number | null,
  profit_change_pct: null as number | null,
  orders_change_pct: null as number | null,
  profit_rate_change_pp: null as number | null,
  roi_change_pct: null as number | null,
  avg_order_sales_change_pct: null as number | null,
  refund_change_pct: null as number | null,
  refund_rate_change_pp: null as number | null,
})
const trendCompareWow = ref({
  sales_change_pct: null as number | null,
  profit_change_pct: null as number | null,
  orders_change_pct: null as number | null,
  profit_rate_change_pp: null as number | null,
  roi_change_pct: null as number | null,
  avg_order_sales_change_pct: null as number | null,
  refund_change_pct: null as number | null,
  refund_rate_change_pp: null as number | null,
})
const operatorPerf = ref<HomeOperatorPerformanceRow[]>([])
const operatorPeriod = ref('')
const invViewMode = ref<'qty' | 'sku' | 'value'>('qty')
const invTagMode = ref<'sales' | 'product'>('sales')
const todoOpen = ref(false)
const shopSortKey = ref<ChartSortKey>('today_sales')
const shopSortDir = ref<'asc' | 'desc'>('desc')
const totals = ref({
  today_sales: 0,
  today_profit: 0,
  today_orders: 0,
  yesterday_sales: 0,
  yesterday_profit: 0,
  yesterday_orders: 0,
  lw_same_day_sales: 0,
  lw_same_day_profit: 0,
  lw_same_day_orders: 0,
  yesterday_profit_rate: null as number | null,
  lw_same_day_profit_rate: null as number | null,
  profit_coverage_pct: 0,
  avg_order_sales: 0,
  sales_change_pct: null as number | null,
  profit_change_pct: null as number | null,
  orders_change_pct: null as number | null,
})
const riskStats = ref<HomeRiskStats | null>(null)
const inventoryKpis = ref<HomeRiskStats['inventory'] | null>(null)
const inventoryLoading = ref(false)
const outbound = ref<Awaited<ReturnType<typeof api.outboundSummary>> | null>(null)
const mexicoTodayStr = ref(mexicoToday())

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
const detailProfitSkip = ref('')
const detailShowInactive = ref(false)

const route = useRoute()
const router = useRouter()

const PROFIT_SKIP_OPTIONS = [
  { value: '', label: '全部核算状态' },
  { value: 'ready', label: '已核算' },
  { value: 'no_profit_row', label: '未跑毛利' },
  { value: 'no_outbound', label: '出库未匹配' },
  { value: 'unmapped', label: 'SKU未映射' },
  { value: 'pack_excluded', label: '出库不可计' },
] as const

const productDimTab = ref<ProductDimTab>('sku')
const productDimPreset = ref<ProductDimPreset>('today')
const productDimCustomStart = ref('')
const productDimCustomEnd = ref('')
const productDimPage = ref(1)
const productDimPageSize = ref(50)
const productDimRange = ref({ start: '', end: '' })
const productDimLoading = ref(false)
const productDimData = ref<Awaited<ReturnType<typeof api.homeProductDimensions>> | null>(null)

/** 产品结构 & 库龄（业绩趋势/库存概览下方） */
const structureDim = ref<ProductDimTab>('project_group')
const structureMetric = ref<'sales' | 'profit'>('sales')
const structureAgeMode = ref<'qty' | 'value'>('value')
const structureLoading = ref(false)
const structureData = ref<HomeProductStructureCharts | null>(null)

/** 订单分布 & 订单利润（产品结构下方） */
const geoMetric = ref<'orders' | 'sales'>('orders')
const geoLoading = ref(false)
const geoData = ref<HomeOrderGeoDistribution | null>(null)
const orderProfitLoading = ref(false)
const orderProfitData = ref<HomeOrderProfitBreakdown | null>(null)

/** 库龄结构明细弹窗 */
const ageDetailOpen = ref(false)
const ageDetailLoading = ref(false)
const ageDetailError = ref<string | null>(null)
const ageDetailData = ref<HomeStockAgeDetail | null>(null)
const ageDetailBucket = ref('')
const ageDetailQ = ref('')
const ageDetailQDraft = ref('')
const ageDetailPage = ref(1)
const ageDetailPageSize = ref(50)
/** 多批次 SKU 展开状态（local_sku） */
const ageDetailExpanded = ref<Set<string>>(new Set())
let ageDetailReqSeq = 0
let ageDetailQTimer: ReturnType<typeof setTimeout> | null = null

let pollTimer: ReturnType<typeof setInterval> | null = null
let visHandler: (() => void) | null = null
/** 避免 KeepAlive 返回时立刻重打整页接口 */
let lastSoftLoadAt = 0
let detailRangeTimer: ReturnType<typeof setTimeout> | null = null
let detailSkuTimer: ReturnType<typeof setTimeout> | null = null
let detailSyncing = false
let detailReqSeq = 0

const effectiveTrendGranularity = computed<TrendGranularity>(() =>
  trendPreset.value === 'year' ? 'month' : 'day',
)

async function loadTrend() {
  const range = resolveTrendRange()
  trendLoading.value = true
  try {
    const data = await api.homePerformanceTrend({
      start: range.start,
      end: range.end,
      granularity: effectiveTrendGranularity.value,
    })
    trendRange.value = { start: data.start, end: data.end }
    trendPoints.value = data.points
    trendTotals.value = data.totals
    if (data.daily_avg) {
      trendDailyAvg.value = data.daily_avg
      trendDailyAvgBasis.value = data.daily_avg_basis ?? 'range'
    } else if (data.start !== data.end) {
      const dayCount = Math.max(1, data.totals.day_count ?? data.points.length ?? 1)
      trendDailyAvg.value = {
        sales: Number((data.totals.sales / dayCount).toFixed(2)),
        profit: Number((data.totals.profit / dayCount).toFixed(2)),
        orders: Number((data.totals.orders / dayCount).toFixed(1)),
        refund: Number(((data.totals.refund ?? 0) / dayCount).toFixed(2)),
        profit_rate: data.totals.profit_rate,
        refund_rate: data.totals.refund_rate ?? null,
        roi: data.totals.roi ?? null,
        avg_order_sales: data.totals.avg_order_sales,
        day_count: dayCount,
      }
      trendDailyAvgBasis.value = 'range'
    }
    trendCompare.value = data.compare
    trendCompareWow.value = data.compare_wow ?? {
      sales_change_pct: null,
      profit_change_pct: null,
      orders_change_pct: null,
      profit_rate_change_pp: null,
      roi_change_pct: null,
      avg_order_sales_change_pct: null,
      refund_change_pct: null,
      refund_rate_change_pp: null,
    }
  } catch {
    trendPoints.value = []
  } finally {
    trendLoading.value = false
  }
}

async function loadOperatorPerf() {
  const end = selectedDate.value || date.value || mexicoTodayStr.value || mexicoToday()
  try {
    const data = await api.homeOperatorPerformance({ end })
    operatorPerf.value = data.items
    operatorPeriod.value = data.period
  } catch {
    operatorPerf.value = []
  }
}

async function loadProductDimensions() {
  const range = resolveProductDimRange()
  productDimLoading.value = true
  try {
    const data = await api.homeProductDimensions({
      start: range.start,
      end: range.end,
      dimension: productDimTab.value,
      page: productDimPage.value,
      page_size: productDimPageSize.value,
    })
    productDimData.value = data
    productDimRange.value = { start: data.start, end: data.end }
  } catch {
    productDimData.value = null
  } finally {
    productDimLoading.value = false
  }
}

async function loadProductStructureCharts() {
  const range = resolveTrendRange()
  structureLoading.value = true
  try {
    structureData.value = await api.homeProductStructureCharts({
      start: range.start,
      end: range.end,
      dimension: structureDim.value,
      top_n: 10,
    })
  } catch {
    structureData.value = null
  } finally {
    structureLoading.value = false
  }
}

async function loadOrderGeoDistribution(silent = false) {
  const range = resolveTrendRange()
  if (!silent || !geoData.value) geoLoading.value = true
  try {
    geoData.value = await api.homeOrderGeoDistribution({
      start: range.start,
      end: range.end,
      metric: geoMetric.value,
    })
  } catch {
    if (!geoData.value) geoData.value = null
  } finally {
    geoLoading.value = false
  }
}

async function loadOrderProfitBreakdown(silent = false) {
  const range = resolveTrendRange()
  if (!silent || !orderProfitData.value) orderProfitLoading.value = true
  try {
    orderProfitData.value = await api.homeOrderProfitBreakdown({
      start: range.start,
      end: range.end,
    })
  } catch {
    if (!orderProfitData.value) orderProfitData.value = null
  } finally {
    orderProfitLoading.value = false
  }
}

function loadOrderInsightCharts() {
  void Promise.all([loadOrderGeoDistribution(), loadOrderProfitBreakdown()])
}

function setGeoMetric(metric: 'orders' | 'sales') {
  if (geoMetric.value === metric) return
  geoMetric.value = metric
  void loadOrderGeoDistribution()
}

function onStructureDim(tab: ProductDimTab) {
  if (structureDim.value === tab) return
  structureDim.value = tab
  void loadProductStructureCharts()
}

async function loadAgeDetail() {
  if (!ageDetailOpen.value) return
  const seq = ++ageDetailReqSeq
  ageDetailLoading.value = true
  ageDetailError.value = null
  try {
    const data = await api.homeStockAgeDetail({
      bucket: ageDetailBucket.value || undefined,
      q: ageDetailQ.value.trim() || undefined,
      page: ageDetailPage.value,
      page_size: ageDetailPageSize.value,
    })
    if (seq !== ageDetailReqSeq || !ageDetailOpen.value) return
    ageDetailData.value = data
  } catch (e) {
    if (seq !== ageDetailReqSeq) return
    ageDetailError.value = e instanceof Error ? e.message : '加载库龄明细失败'
  } finally {
    if (seq === ageDetailReqSeq) ageDetailLoading.value = false
  }
}

function openAgeDetail() {
  ageDetailBucket.value = ''
  ageDetailQ.value = ''
  ageDetailQDraft.value = ''
  ageDetailPage.value = 1
  ageDetailExpanded.value = new Set()
  ageDetailOpen.value = true
  void loadAgeDetail()
}

function closeAgeDetail() {
  ageDetailOpen.value = false
  ageDetailExpanded.value = new Set()
  ageDetailReqSeq += 1
  if (ageDetailQTimer) clearTimeout(ageDetailQTimer)
  ageDetailQTimer = null
}

function resetAgeDetailExpanded() {
  ageDetailExpanded.value = new Set()
}

function setAgeDetailBucket(key: string) {
  if (ageDetailBucket.value === key) return
  ageDetailBucket.value = key
  ageDetailPage.value = 1
  resetAgeDetailExpanded()
  void loadAgeDetail()
}

function searchAgeDetailSku() {
  ageDetailQ.value = ageDetailQDraft.value.trim()
  ageDetailPage.value = 1
  resetAgeDetailExpanded()
  void loadAgeDetail()
}

function onAgeDetailPageChange(page: number) {
  ageDetailPage.value = page
  resetAgeDetailExpanded()
  void loadAgeDetail()
}

function onAgeDetailPageSizeChange(size: number) {
  ageDetailPageSize.value = size
  ageDetailPage.value = 1
  resetAgeDetailExpanded()
  void loadAgeDetail()
}

function ageDetailBatchRows(item: HomeStockAgeDetailItem): StockAgeBatchRow[] {
  return item.batches?.length ? item.batches : []
}

function ageDetailIsMultiBatch(item: HomeStockAgeDetailItem) {
  return ageDetailBatchRows(item).length > 1
}

function ageDetailSkuExpanded(sku: string) {
  return ageDetailExpanded.value.has(sku)
}

function toggleAgeDetailSku(sku: string) {
  const next = new Set(ageDetailExpanded.value)
  if (next.has(sku)) next.delete(sku)
  else next.add(sku)
  ageDetailExpanded.value = next
}

function ageDetailBatchRangeLabel(item: HomeStockAgeDetailItem) {
  const batches = ageDetailBatchRows(item)
  if (!batches.length) return '—'
  const days = batches.map((b) => b.days)
  const min = Math.min(...days)
  const max = Math.max(...days)
  return min === max ? `${min}天` : `${min}～${max}天`
}

const ageDetailMultiBatchSkus = computed(() => {
  const items = ageDetailData.value?.items || []
  return items.filter((it) => ageDetailIsMultiBatch(it)).map((it) => it.local_sku)
})

function expandAllAgeDetailSkus() {
  ageDetailExpanded.value = new Set(ageDetailMultiBatchSkus.value)
}

function collapseAllAgeDetailSkus() {
  ageDetailExpanded.value = new Set()
}

const ageDetailBucketOptions = computed(() => ageDetailData.value?.bucket_options || [])

const ageDetailSummaryLabel = computed(() => {
  const s = ageDetailData.value?.summary
  if (!s) return '—'
  const parts = [`${s.sku_count} SKU`, `${s.batch_count} 批次`, `${s.batch_qty.toLocaleString()} 件`]
  if (ageDetailBucket.value) {
    const opt = ageDetailBucketOptions.value.find((b) => b.key === ageDetailBucket.value)
    parts.unshift(`区间 ${opt?.label || ageDetailBucket.value}`)
  }
  return parts.join(' · ')
})

function resolveProductDimRange(): { start: string; end: string } {
  const anchor = selectedDate.value || date.value || mexicoTodayStr.value || mexicoToday()
  switch (productDimPreset.value) {
    case 'today':
      return { start: anchor, end: anchor }
    case 'yesterday': {
      const y = mexicoDateAddDays(-1, anchor)
      return { start: y, end: y }
    }
    case 'd7':
      return { start: mexicoDateAddDays(-6, anchor), end: anchor }
    case 'd30':
      return { start: mexicoDateAddDays(-29, anchor), end: anchor }
    case 'month':
      return { start: `${anchor.slice(0, 7)}-01`, end: anchor }
    case 'last_month': {
      const [y, m] = anchor.split('-').map(Number)
      const py = m === 1 ? y - 1 : y
      const pm = m === 1 ? 12 : m - 1
      const ms = `${py}-${String(pm).padStart(2, '0')}-01`
      const lastDay = new Date(Date.UTC(py, pm, 0)).getUTCDate()
      const me = `${py}-${String(pm).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`
      return { start: ms, end: me }
    }
    case 'custom':
    default:
      return clampMexicoDateRange(
        productDimCustomStart.value || anchor,
        productDimCustomEnd.value || anchor,
      )
  }
}

function setProductDimPreset(p: ProductDimPreset) {
  productDimPreset.value = p
  productDimPage.value = 1
  void loadProductDimensions()
}

function onProductDimTab(tab: ProductDimTab) {
  if (productDimTab.value === tab) return
  productDimTab.value = tab
  productDimPage.value = 1
  void loadProductDimensions()
}

function onProductDimPageChange(page: number) {
  productDimPage.value = page
  void loadProductDimensions()
}

function onProductDimPageSizeChange(size: number) {
  productDimPageSize.value = size
  productDimPage.value = 1
  void loadProductDimensions()
}

function applyProductDimCustomRange() {
  productDimPage.value = 1
  void loadProductDimensions()
}

async function loadInventoryKpis() {
  inventoryLoading.value = true
  try {
    inventoryKpis.value = await api.homeInventoryKpis()
  } catch (e) {
    if (!inventoryKpis.value) inventoryKpis.value = null
    console.error('loadInventoryKpis failed', e)
  } finally {
    inventoryLoading.value = false
  }
}

async function load(silent = false) {
  const soft = silent || items.value.length > 0
  if (!soft) loading.value = true
  const bizDate = selectedDate.value || mexicoTodayStr.value || mexicoToday()
  void loadInventoryKpis()
  try {
    const data = await api.homeShopStats({ date: bizDate, include_trend: false })
    date.value = data.date
    if (data.mexico_today) mexicoTodayStr.value = data.mexico_today
    if (!bizDateManual.value && data.mexico_today) {
      selectedDate.value = data.mexico_today
    } else if (selectedDate.value > mexicoTodayStr.value) {
      selectedDate.value = mexicoTodayStr.value
    }
    items.value = data.items
    totals.value = { ...totals.value, ...data.totals }
    lastSoftLoadAt = Date.now()
    // 趋势/运营业绩依赖业务日，须在 date 同步后再拉，避免用到过期 date
    void Promise.all([
      loadTrend(),
      loadOperatorPerf(),
      loadProductDimensions(),
      loadProductStructureCharts(),
      loadOrderGeoDistribution(silent),
      loadOrderProfitBreakdown(silent),
    ])
  } catch (e) {
    if (!soft) toast.err(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (!soft) loading.value = false
  }
  // 库存 KPI / 出库后台加载，首屏只等店铺经营表
  void Promise.allSettled([api.homeRiskStats(), api.outboundSummary()]).then(([riskRes, outRes]) => {
    riskStats.value = riskRes.status === 'fulfilled' ? riskRes.value : null
    outbound.value = outRes.status === 'fulfilled' ? outRes.value : null
  })
}

function resolveTrendRange(): { start: string; end: string } {
  const end = selectedDate.value || date.value || mexicoTodayStr.value || mexicoToday()
  switch (trendPreset.value) {
    case 'today':
      return { start: end, end }
    case 'd7':
      return { start: mexicoDateAddDays(-6, end), end }
    case 'd30':
      return { start: mexicoDateAddDays(-29, end), end }
    case 'last_month': {
      const [y, m] = end.split('-').map(Number)
      const py = m === 1 ? y - 1 : y
      const pm = m === 1 ? 12 : m - 1
      const ms = `${py}-${String(pm).padStart(2, '0')}-01`
      const lastDay = new Date(Date.UTC(py, pm, 0)).getUTCDate()
      const me = `${py}-${String(pm).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`
      return { start: ms, end: me }
    }
    case 'year':
      return { start: `${end.slice(0, 4)}-01-01`, end }
    case 'custom':
    default:
      return clampMexicoDateRange(trendCustomStart.value || end, trendCustomEnd.value || end)
  }
}

function setTrendPreset(p: TrendPreset) {
  trendPreset.value = p
  if (p !== 'custom') {
    void loadTrend()
    void loadProductStructureCharts()
    void loadOrderInsightCharts()
  }
}

const trendKpiPrefix = computed(() => {
  switch (trendPreset.value) {
    case 'today':
      return isTodayView.value ? '今日' : '当日'
    case 'd7':
      return '7天'
    case 'd30':
      return '30天'
    case 'last_month':
      return '上月'
    case 'year':
      return '今年'
    case 'custom':
      return trendRange.value.start === trendRange.value.end ? '当日' : '区间'
    default:
      return '区间'
  }
})

/** 业绩趋势：第一组环比文案（单日=较昨，区间=较上周期） */
const trendComparePrevLabel = computed(() =>
  trendPreset.value === 'today' ? '较昨' : '较上周期',
)

const trendDailyLabel = computed(() => {
  if (trendDailyAvgBasis.value === 'month_mtd') return '本月日均'
  return effectiveTrendGranularity.value === 'month' ? '月均' : '日均'
})

function fmtTrendDailyRate(v: number | null | undefined) {
  return v == null ? '—' : `${v}%`
}

/** 今日店铺柱图默认可见窗口 */
const CHART_SHOP_WINDOW = 30

function fmtTrendOrders(n: number) {
  return Number.isInteger(n) ? String(n) : n.toFixed(1)
}

const trendTooltipBase = {
  trigger: 'axis' as const,
  confine: false,
  appendTo: () => document.body,
  backgroundColor: 'rgba(255,255,255,0.98)',
  borderColor: 'rgba(0,0,0,0.08)',
  borderWidth: 1,
  padding: [8, 12] as [number, number],
  textStyle: { color: '#1d1d1f', fontSize: 12 },
  extraCssText: 'z-index: 10050; box-shadow: 0 4px 16px rgba(0,0,0,0.12); pointer-events: none;',
  position: (
    point: number[],
    _params: unknown,
    _dom: HTMLElement,
    _rect: unknown,
    size: { contentSize: number[]; viewSize: number[] },
  ) => {
    const [x, y] = point
    const [cw, ch] = size.contentSize
    const [, vh] = size.viewSize
    let top = y + 18
    if (top + ch > vh - 8) top = Math.max(8, y - ch - 14)
    let left = x - cw / 2
    if (left < 8) left = 8
    if (left + cw > size.viewSize[0] - 8) left = size.viewSize[0] - cw - 8
    return [left, top]
  },
}

const trendSalesAvgLabel = computed(() => {
  if (isSingleDayTrend.value) return '店铺销售均值'
  return effectiveTrendGranularity.value === 'month' ? '销售月均' : '销售日均'
})

/** 业绩趋势：销售日均参考线 */
const TREND_SALES_AVG_COLOR = '#ff9f0a'
/** 销量曲线（青绿，与 ROI 暖橙、销售额蓝、毛利绿区分） */
const TREND_ORDERS_COLOR = '#14b8a6'
/** ROI 曲线（琥珀橙，与销量青绿形成冷暖对比） */
const TREND_ROI_COLOR = '#ea580c'

const sortedShopItems = computed(() => {
  const rows = [...items.value]
  const key = shopSortKey.value
  const dir = shopSortDir.value === 'asc' ? 1 : -1
  rows.sort((a, b) => {
    const av = Number(a[key] ?? 0)
    const bv = Number(b[key] ?? 0)
    if (av === bv) return String(a.shop_id).localeCompare(String(b.shop_id))
    return av > bv ? dir : -dir
  })
  return rows
})

const detailRangeLabel = computed(() => {
  if (detailStart.value === detailEnd.value) return detailStart.value
  return `${detailStart.value} ~ ${detailEnd.value}`
})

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

function assignDetailField<T>(target: { value: T }, next: T) {
  if (target.value !== next) target.value = next
}

function clampDetailRangeSilent() {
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

function detailSortParam() {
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
  try {
    const data = await api.homeProfitDetail({
      start: range.start,
      end: range.end,
      group_by: detailGroupBy.value,
      shop_id: detailShopId.value.trim() || undefined,
      seller_sku: detailSellerSku.value.trim() || undefined,
      local_sku: detailLocalSku.value.trim() || undefined,
      profit_skip: detailGroupBy.value === 'order' ? detailProfitSkip.value || undefined : undefined,
      include_inactive: detailShowInactive.value || undefined,
      page: detailPage.value,
      page_size: detailPageSize.value,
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
      profit_orders: Number(data.summary?.profit_orders ?? data.summary?.orders ?? 0),
    }
  } catch (e) {
    if (seq !== detailReqSeq) return
    detailError.value = e instanceof Error ? e.message : '加载明细失败'
  } finally {
    if (seq === detailReqSeq) detailLoading.value = false
  }
}

function openDetail(opts?: { shopId?: string; date?: string; profitSkip?: string }) {
  const day = opts?.date || date.value || selectedDate.value || mexicoToday()
  detailSyncing = true
  try {
    detailStart.value = day
    detailEnd.value = day
    detailGroupBy.value = 'order'
    detailSortKey.value = ''
    detailSortDir.value = 'desc'
    detailSellerSku.value = ''
    detailLocalSku.value = ''
    detailShopId.value = opts?.shopId || ''
    detailProfitSkip.value = opts?.profitSkip || ''
    detailShowInactive.value = false
    detailPage.value = 1
  } finally {
    detailSyncing = false
  }
  detailOpen.value = true
  void loadDetail()
}

function openDetailFromRoute() {
  if (route.query.profit_detail !== '1') return
  const day = String(route.query.date || date.value || selectedDate.value || mexicoToday())
  openDetail({
    shopId: String(route.query.shop_id || ''),
    date: day,
    profitSkip: String(route.query.profit_skip || ''),
  })
  const nextQuery = { ...route.query }
  delete nextQuery.profit_detail
  delete nextQuery.shop_id
  delete nextQuery.date
  delete nextQuery.profit_skip
  router.replace({ query: nextQuery })
}

function closeDetail() {
  detailOpen.value = false
  detailReqSeq += 1
  if (detailRangeTimer) clearTimeout(detailRangeTimer)
  if (detailSkuTimer) clearTimeout(detailSkuTimer)
  detailRangeTimer = null
  detailSkuTimer = null
  if (ageDetailQTimer) clearTimeout(ageDetailQTimer)
  ageDetailQTimer = null
}

function setDetailToday() {
  const day = date.value || selectedDate.value || mexicoTodayStr.value || mexicoToday()
  detailSyncing = true
  try {
    detailStart.value = day
    detailEnd.value = day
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

const detailShopOptions = computed(() => {
  const base = [...items.value]
    .sort((a, b) => String(a.shop_name || a.shop_id).localeCompare(String(b.shop_name || b.shop_id), 'zh'))
    .map((r) => ({ shop_id: String(r.shop_id), shop_name: String(r.shop_name || r.shop_id) }))
  const sid = detailShopId.value.trim()
  if (sid && !base.some((s) => s.shop_id === sid)) {
    base.push({ shop_id: sid, shop_name: sid })
  }
  return base
})

watch([detailPage, detailPageSize], () => {
  if (!detailOpen.value || detailSyncing) return
  void loadDetail()
})

watch([detailStart, detailEnd], () => {
  if (!detailOpen.value || detailSyncing) return
  if (detailRangeTimer) clearTimeout(detailRangeTimer)
  detailRangeTimer = setTimeout(() => {
    if (!detailOpen.value || detailSyncing) return
    detailSyncing = true
    try { detailPage.value = 1 } finally { detailSyncing = false }
    void loadDetail()
  }, 250)
})

watch([detailSellerSku, detailLocalSku, detailShopId, detailProfitSkip, detailShowInactive], () => {
  if (!detailOpen.value || detailSyncing) return
  if (detailSkuTimer) clearTimeout(detailSkuTimer)
  detailSkuTimer = setTimeout(() => {
    if (!detailOpen.value || detailSyncing) return
    detailSyncing = true
    try { detailPage.value = 1 } finally { detailSyncing = false }
    void loadDetail()
  }, 350)
})

const roleLabel = computed(() => {
  if (isSuperAdmin.value) return '超级管理员 · 全店可见'
  if (isTeamAdmin.value) {
    const team = currentUser.value?.team_label || '本团队'
    return `团队管理员 · 全店可见 · 业绩仅${team}`
  }
  if (isFinance.value) return '财务 · 全店可见'
  return `运营 · ${currentUser.value?.display_name || ''}`
})

const isTodayView = computed(
  () =>
    !!selectedDate.value &&
    !!mexicoTodayStr.value &&
    selectedDate.value === mexicoTodayStr.value,
)

const isHistoryView = computed(
  () =>
    !!selectedDate.value &&
    !!mexicoTodayStr.value &&
    selectedDate.value !== mexicoTodayStr.value,
)

function goToday() {
  bizDateManual.value = false
  selectedDate.value = mexicoTodayStr.value || mexicoToday()
}

watch(selectedDate, (next, prev) => {
  if (!next || next === prev) return
  if (prev && next !== mexicoTodayStr.value) bizDateManual.value = true
  if (next === mexicoTodayStr.value) bizDateManual.value = false
  void load()
})

watch([trendCustomStart, trendCustomEnd], () => {
  if (trendPreset.value !== 'custom') return
  void loadTrend()
  void loadProductStructureCharts()
  void loadOrderInsightCharts()
})

const isSingleDayTrend = computed(() => {
  if (trendPreset.value === 'today') return true
  if (trendPreset.value !== 'custom') return false
  const range = resolveTrendRange()
  return range.start === range.end
})

const trendRangeLabel = computed(() => {
  const { start, end } = trendRange.value
  if (!start) return '—'
  if (start === end) return start
  return `${start} ~ ${end}`
})

const topRankShops = computed(() =>
  [...items.value].sort((a, b) => b.today_sales - a.today_sales).slice(0, 10),
)

const operatorPerfSorted = computed(() =>
  [...operatorPerf.value].sort((a, b) => {
    const pa = a.sales_progress_pct ?? -1
    const pb = b.sales_progress_pct ?? -1
    if (pb !== pa) return pb - pa
    return b.actual_sales - a.actual_sales
  }),
)

const operatorPerfSummary = computed(() => {
  const rows = operatorPerf.value
  if (!rows.length) return null
  return {
    count: rows.length,
    actual_sales: rows.reduce((s, r) => s + (r.actual_sales || 0), 0),
    actual_profit: rows.reduce((s, r) => s + (r.actual_profit || 0), 0),
    target_sales: rows.reduce((s, r) => s + (r.target_sales || 0), 0),
    target_profit: rows.reduce((s, r) => s + (r.target_profit || 0), 0),
  }
})

const operatorPerfSubtitle = computed(() => {
  const period = operatorPeriod.value || '—'
  if (isTeamAdmin.value && currentUser.value?.team_label) {
    return `${period} · ${currentUser.value.team_label} · 月度目标完成度`
  }
  return `${period} · 月度目标完成度`
})

const mapRate = computed(() => {
  if (!outbound.value?.lines_with_tracking) return null
  return Math.round((outbound.value.mapped_lines / outbound.value.lines_with_tracking) * 100)
})

const productDimRows = computed(() => productDimData.value?.items ?? [])

const productDimTotals = computed(() => productDimData.value?.totals ?? null)

const productDimTotalCount = computed(() => productDimData.value?.total ?? 0)

const productDimRangeLabel = computed(() => {
  const { start, end } = productDimRange.value
  if (!start) return '—'
  if (start === end) return start
  return `${start} ~ ${end}`
})

const productDimPresetLabel: Record<ProductDimPreset, string> = {
  today: '今天',
  yesterday: '昨天',
  d7: '近7天',
  d30: '近30天',
  month: '本月',
  last_month: '上月',
  custom: '自定义',
}

function fmt(n: number, digits = 2) {
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtMoney(n: number | null | undefined) {
  const v = Number(n) || 0
  if (v >= 10000) return `${(v / 10000).toFixed(2)} 万`
  return v.toLocaleString(undefined, { maximumFractionDigits: 0 })
}

function fmtPct(n: number | null | undefined) {
  if (n == null || Number.isNaN(Number(n))) return '—'
  return `${Number(n).toFixed(2)}%`
}

function fmtDays(n: number | null | undefined) {
  if (n == null || Number.isNaN(Number(n))) return '—'
  return Number(n).toFixed(1)
}

const profitSkipLabels: Record<string, string> = {
  no_profit_row: '未跑毛利',
  unmapped: 'SKU未映射',
  no_outbound: '出库未匹配',
  pack_excluded: '出库不可计',
}

function profitSkipLabel(reason: string | undefined | null) {
  const key = (reason || '').trim()
  return profitSkipLabels[key] || '未核算'
}

const todoItems = computed(() => riskStats.value?.todos || [])
const todoWarnCount = computed(
  () => todoItems.value.filter((t) => (t.level || 'info') !== 'info').length,
)
const todoLevelLabel: Record<string, string> = {
  error: '紧急',
  warn: '预警',
  info: '提醒',
}

function fmtDelta(pct: number | null | undefined) {
  if (pct == null || Number.isNaN(pct)) return '—'
  return `${pct > 0 ? '+' : ''}${pct}%`
}

/** 毛利率环比：百分点差（如 12.5% vs 10% → +2.5%） */
function fmtDeltaPp(pp: number | null | undefined) {
  if (pp == null || Number.isNaN(pp)) return '—'
  return `${pp > 0 ? '+' : ''}${pp}pt`
}

function deltaClass(pct: number | null | undefined) {
  if (pct == null) return ''
  if (pct > 0) return 'up'
  if (pct < 0) return 'down'
  return ''
}

function progressPct(pct: number | null | undefined) {
  if (pct == null || Number.isNaN(pct)) return '—'
  return `${pct}%`
}

function progressClass(pct: number | null | undefined) {
  if (pct == null) return ''
  if (pct >= 100) return 'done'
  if (pct >= 80) return 'good'
  if (pct >= 50) return 'mid'
  return 'low'
}

function operatorInitial(op: HomeOperatorPerformanceRow) {
  const name = (op.display_name || op.username || '?').trim()
  return name.slice(0, 1).toUpperCase()
}

function operatorAvatarStyle(userId: number) {
  const hues = [212, 145, 265, 32, 340, 180, 24, 200, 98, 290]
  const h = hues[Math.abs(userId) % hues.length]
  return {
    background: `linear-gradient(135deg, hsl(${h} 68% 54%), hsl(${(h + 22) % 360} 62% 44%))`,
  }
}

function operatorOverallPct(op: HomeOperatorPerformanceRow): number | null {
  const parts: number[] = []
  if (op.target_sales > 0 && op.sales_progress_pct != null) {
    parts.push(op.sales_progress_pct)
  }
  if (op.target_profit > 0 && op.profit_progress_pct != null) {
    parts.push(op.profit_progress_pct)
  }
  if (!parts.length) return null
  return Math.round((parts.reduce((a, b) => a + b, 0) / parts.length) * 10) / 10
}

function operatorRingStyle(pct: number | null | undefined) {
  const p = Math.min(Math.max(Number(pct) || 0, 0), 100)
  const color =
    p >= 100 ? '#248a3d' : p >= 80 ? '#34c759' : p >= 50 ? '#ff9f0a' : '#ff6482'
  return {
    background: `conic-gradient(${color} ${p}%, #e8ecf2 ${p}%)`,
  }
}

const chartAxis = {
  axisLabel: { color: '#86868b', fontSize: 11 },
  axisLine: { lineStyle: { color: 'rgba(0,0,0,0.08)' } },
  splitLine: { lineStyle: { color: 'rgba(0,0,0,0.05)' } },
}

function shopChartAxisLabel(r: HomeShopStatRow) {
  const id = String(r.shop_id || '').trim()
  if (id) return id
  const n = String(r.shop_name || '').trim()
  if (n.length <= 12) return n
  return `…${n.slice(-11)}`
}

/** 图表与明细表共用排序后的全部店铺（非 Top20） */
const chartShopRows = computed(() => sortedShopItems.value)

const todayChartShopCount = computed(() => chartShopRows.value.length)

const todayChartHeight = computed(() => {
  const n = todayChartShopCount.value
  if (n > 25) return '480px'
  if (n > 20) return '440px'
  if (n > 14) return '400px'
  if (n > 10) return '380px'
  return '340px'
})

function setChartSort(key: ChartSortKey) {
  if (shopSortKey.value === key) {
    shopSortDir.value = shopSortDir.value === 'desc' ? 'asc' : 'desc'
  } else {
    shopSortKey.value = key
    shopSortDir.value = 'desc'
  }
}

const todayChartOption = computed<EChartsCoreOption>(() => {
  const rows = chartShopRows.value
  const n = rows.length
  const labels = rows.map(shopChartAxisLabel)
  const windowSize = CHART_SHOP_WINDOW
  const needZoom = n > windowSize
  const zoomEnd = needZoom ? Math.max(5, Math.round((windowSize / n) * 100)) : 100
  const avgShopSales = n > 0 ? rows.reduce((s, r) => s + r.today_sales, 0) / n : 0
  const avgLineName = trendSalesAvgLabel.value

  return {
    color: ['#0071e3', '#34c759', TREND_SALES_AVG_COLOR],
    tooltip: {
      ...trendTooltipBase,
      formatter: (params: unknown) => {
        const list = Array.isArray(params) ? params : []
        if (!list.length) return ''
        const idx = Number((list[0] as { dataIndex?: number }).dataIndex ?? 0)
        const row = rows[idx]
        if (!row) return ''
        const fullName = String(row.shop_name || row.shop_id || '')
        const sid = String(row.shop_id || '').trim()
        const title = sid && fullName && fullName !== sid ? `${fullName}（${sid}）` : fullName || sid
        const lines = [`<div style="font-weight:650;margin-bottom:6px;max-width:280px;white-space:normal;word-break:break-all">${title}</div>`]
        for (const p of list as Array<{ marker?: string; seriesName?: string; value?: number }>) {
          lines.push(`${p.marker || ''}${p.seriesName || ''}：${fmt(Number(p.value) || 0)}`)
        }
        lines.push(`订单：${Number(row.today_orders || 0).toLocaleString()}`)
        return lines.join('<br/>')
      },
    },
    legend: { data: ['销售额', '毛利', avgLineName], top: 0, right: 0, textStyle: { fontSize: 11, color: '#86868b' } },
    grid: { left: 52, right: 12, top: 36, bottom: needZoom ? 72 : n > 4 ? 52 : 40 },
    dataZoom: needZoom
      ? [
          { type: 'slider', height: 18, bottom: 6, start: 0, end: zoomEnd, brushSelect: false },
          { type: 'inside', start: 0, end: zoomEnd, zoomOnMouseWheel: false, moveOnMouseWheel: true },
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
    yAxis: { type: 'value', axisLabel: chartAxis.axisLabel, splitLine: chartAxis.splitLine },
    series: [
      {
        name: '销售额',
        type: 'bar',
        data: rows.map((r) => r.today_sales),
        barMaxWidth: 28,
        barGap: '28%',
        itemStyle: {
          color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: '#3d9cf0' }, { offset: 1, color: '#0071e3' }] },
          borderRadius: [6, 6, 0, 0],
        },
      },
      {
        name: '毛利',
        type: 'bar',
        data: rows.map((r) => r.today_profit),
        barMaxWidth: 28,
        itemStyle: {
          color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: '#5dd879' }, { offset: 1, color: '#248a3d' }] },
          borderRadius: [6, 6, 0, 0],
        },
      },
      {
        name: avgLineName,
        type: 'line',
        data: rows.map(() => Math.round(avgShopSales * 100) / 100),
        symbol: 'none',
        lineStyle: { type: 'dashed', color: TREND_SALES_AVG_COLOR, width: 2 },
        itemStyle: { color: TREND_SALES_AVG_COLOR },
        z: 10,
      },
    ],
  }
})

function trendAxisLabel(d: string) {
  const raw = String(d).slice(0, 10)
  if (effectiveTrendGranularity.value === 'month') return raw.slice(0, 7)
  return raw.slice(5, 10)
}

const performanceChartOption = computed<EChartsCoreOption>(() => {
  if (isSingleDayTrend.value) return todayChartOption.value
  const points = trendPoints.value
  const avgDailySales =
    points.length > 0 ? points.reduce((s, p) => s + (Number(p.sales) || 0), 0) / points.length : 0
  const avgLineName = trendSalesAvgLabel.value
  const avgRounded = Math.round(avgDailySales * 100) / 100
  const maxOrders = Math.max(...points.map((p) => Number(p.orders) || 0), 1)
  const roiValues = points.map((p) => (p.roi == null ? 0 : Number(p.roi))).filter((v) => v > 0)
  const maxRoi = roiValues.length ? Math.max(...roiValues) : 100

  const series: EChartsCoreOption['series'] = [
    {
      name: '销售额',
      type: 'line',
      smooth: true,
      symbol: points.length > 20 ? 'none' : 'circle',
      data: points.map((p) => p.sales),
      areaStyle: { color: 'rgba(0,113,227,0.1)' },
    },
    {
      name: '毛利',
      type: 'line',
      smooth: true,
      symbol: points.length > 20 ? 'none' : 'circle',
      data: points.map((p) => p.profit),
      areaStyle: { color: 'rgba(52,199,89,0.08)' },
    },
    {
      name: '销量',
      type: 'line',
      smooth: true,
      yAxisIndex: 1,
      symbol: points.length > 20 ? 'none' : 'circle',
      data: points.map((p) => p.orders),
      itemStyle: { color: TREND_ORDERS_COLOR },
      lineStyle: { width: 2, color: TREND_ORDERS_COLOR },
      areaStyle: { color: 'rgba(20,184,166,0.14)' },
    },
    {
      name: 'ROI',
      type: 'line',
      smooth: true,
      yAxisIndex: 2,
      symbol: points.length > 20 ? 'none' : 'circle',
      data: points.map((p) => (p.roi == null ? null : p.roi)),
      itemStyle: { color: TREND_ROI_COLOR },
      lineStyle: { width: 2, color: TREND_ROI_COLOR },
      areaStyle: { color: 'rgba(234,88,12,0.12)' },
    },
    {
      name: avgLineName,
      type: 'line',
      data: points.map(() => avgRounded),
      symbol: 'none',
      lineStyle: { type: 'dashed', color: TREND_SALES_AVG_COLOR, width: 2 },
      itemStyle: { color: TREND_SALES_AVG_COLOR },
      z: 10,
    },
  ]

  return {
    color: ['#0071e3', '#34c759', TREND_ORDERS_COLOR, TREND_ROI_COLOR, TREND_SALES_AVG_COLOR],
    tooltip: {
      ...trendTooltipBase,
      formatter: (params: unknown) => {
        const list = Array.isArray(params) ? params : [params]
        if (!list.length) return ''
        const axisLabel = String((list[0] as { axisValue?: string }).axisValue || '')
        const lines = [`<div style="font-weight:650;margin-bottom:4px">${axisLabel}</div>`]
        for (const p of list as Array<{ marker?: string; seriesName?: string; value?: number | null }>) {
          const name = p.seriesName || ''
          const raw = p.value
          if (raw == null || raw === '') continue
          if (name === 'ROI' || name.includes('ROI')) {
            lines.push(`${p.marker || ''}${name}：${Number(raw).toFixed(2)}%`)
          } else if (name === '销量' || name.includes('销量')) {
            lines.push(`${p.marker || ''}${name}：${fmtTrendOrders(Number(raw))}`)
          } else {
            lines.push(`${p.marker || ''}${name}：${fmt(Number(raw))}`)
          }
        }
        return lines.join('<br/>')
      },
    },
    legend: {
      data: ['销售额', '毛利', '销量', 'ROI', avgLineName],
      top: 0,
      right: 0,
      textStyle: { fontSize: 11, color: '#86868b' },
    },
    grid: { left: 52, right: 108, top: 40, bottom: points.length > 14 ? 44 : 32 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: points.map((p) => trendAxisLabel(p.date)),
      axisLabel: chartAxis.axisLabel,
      axisLine: chartAxis.axisLine,
    },
    yAxis: [
      {
        type: 'value',
        position: 'left',
        alignTicks: false,
        axisLabel: chartAxis.axisLabel,
        splitLine: chartAxis.splitLine,
      },
      {
        type: 'value',
        position: 'right',
        alignTicks: false,
        min: 0,
        max: Math.ceil(maxOrders * 1.12) || 1,
        axisLabel: {
          ...chartAxis.axisLabel,
          formatter: (v: number) => String(Math.round(v)),
        },
        splitLine: { show: false },
      },
      {
        type: 'value',
        position: 'right',
        alignTicks: false,
        offset: 52,
        min: 0,
        max: Math.ceil(maxRoi * 1.12) || 100,
        axisLabel: {
          ...chartAxis.axisLabel,
          formatter: (v: number) => `${Math.round(v)}%`,
        },
        splitLine: { show: false },
      },
    ],
    series,
  }
})

const performanceChartHeight = computed(() => {
  if (isSingleDayTrend.value) return todayChartHeight.value
  const n = trendPoints.value.length
  if (trendPreset.value === 'year' || n > 60) return '440px'
  if (trendPreset.value === 'd30' || trendPreset.value === 'last_month' || n > 14) return '400px'
  if (trendPreset.value === 'd7' || n > 7) return '360px'
  return '340px'
})

const SALES_TAG_ORDER = ['畅销', '正常', '暂无库存', '滞销', '停售', '未分类'] as const

function tagMetricValue(
  row: { sku_count?: number; units?: number; value?: number },
  mode: 'units' | 'sku' | 'value',
) {
  if (mode === 'value') return Number(row.value || 0)
  if (mode === 'sku') return Number(row.sku_count || 0)
  return Number(row.units || 0)
}

function tagMetricLabel(mode: 'units' | 'sku' | 'value', val: number) {
  if (mode === 'value') return `¥${fmtMoney(val)}`
  if (mode === 'sku') return `${val.toLocaleString()} SKU`
  return `${val.toLocaleString()} 件`
}

function orderedTagEntries(
  detail: Record<string, { sku_count?: number; units?: number; value?: number }>,
  mode: 'sales' | 'product',
  metricMode: 'units' | 'sku' | 'value',
) {
  const hasMetric = (row: { sku_count?: number; units?: number; value?: number }) =>
    tagMetricValue(row, metricMode) > 0 || (metricMode === 'sku' && (row.sku_count ?? 0) > 0)
  if (mode === 'sales') {
    const out: Array<[string, (typeof detail)[string]]> = []
    const seen = new Set<string>()
    for (const name of SALES_TAG_ORDER) {
      const row = detail[name]
      if (row && hasMetric(row)) {
        out.push([name, row])
        seen.add(name)
      }
    }
    for (const [name, row] of Object.entries(detail)) {
      if (seen.has(name) || !row || !hasMetric(row)) continue
      out.push([name, row])
    }
    return out
  }
  return Object.entries(detail).filter(([, row]) => row && hasMetric(row))
}

const SALES_TAG_HINT: Record<string, string> = {
  畅销: '高销·库存健康',
  正常: '动销库存均衡',
  滞销: '动销偏低或积压',
  暂无库存: '真库存为 0',
  停售: '不参与系统预警',
  未分类: '暂无系统标签',
}
const PRODUCT_TAG_HINT: Record<string, string> = {
  清货: '运营标记·清货',
  新品: '运营标记·新品',
  停售: '运营标记·停售（不参与预警）',
  主推: '运营标记·主推',
  未匹配: '产品信息未填标签',
}

function tagHint(name: string, mode: 'sales' | 'product') {
  const map = mode === 'sales' ? SALES_TAG_HINT : PRODUCT_TAG_HINT
  return map[name] || (mode === 'product' ? '自定义标签' : '系统销量标签')
}

const invData = computed(() => inventoryKpis.value ?? riskStats.value?.inventory ?? null)

function invTagMetricMode(): 'units' | 'sku' | 'value' {
  if (invViewMode.value === 'value') return 'value'
  if (invViewMode.value === 'sku') return 'sku'
  return 'units'
}

const invWarehouseSkuTotal = computed(() => {
  const inv = invData.value
  if (!inv) return 0
  if (inv.in_stock_sku_count != null) return inv.in_stock_sku_count
  const whSum = Object.values(inv.warehouse_sku || {}).reduce((s, n) => s + Number(n || 0), 0)
  return whSum + Number(inv.warehouse_unassigned_sku || 0)
})

const invTotalSkuCount = computed(() => {
  const inv = invData.value
  if (!inv) return 0
  const detail = inv.by_sales_tag_detail || {}
  const fromDetail = Object.values(detail).reduce((sum, row) => sum + Number(row?.sku_count || 0), 0)
  if (fromDetail > 0) return fromDetail
  return Object.values(inv.by_sales_tag || {}).reduce((sum, n) => sum + Number(n || 0), 0)
})

const tagPieOption = computed<EChartsCoreOption>(() => {
  const inv = invData.value
  if (!inv) {
    return { title: { text: '暂无', left: 'center', top: 'center', textStyle: { fontSize: 11, color: '#86868b' } } }
  }
  const mode = invTagMode.value
  const metricMode = invTagMetricMode()
  const detail =
    mode === 'sales'
      ? inv.by_sales_tag_detail || {}
      : inv.by_product_tag || {}
  const entries = orderedTagEntries(detail, mode, metricMode)
  if (!entries.length) {
    return { title: { text: '暂无标签', left: 'center', top: 'center', textStyle: { fontSize: 11, color: '#86868b' } } }
  }
  return {
    color: ['#0071e3', '#34c759', '#ff9f0a', '#ff6482', '#5856d6', '#8e8e93'],
    tooltip: {
      trigger: 'item',
      formatter: (p: { name?: string; data?: { sku?: number; hint?: string; metric?: number } }) => {
        const d = p.data || {}
        const metricText = tagMetricLabel(metricMode, Number(d.metric || 0))
        return `${p.name}<br/>${d.hint || ''}<br/>${d.sku ?? 0} SKU · ${metricText}`
      },
    },
    legend: {
      type: 'scroll',
      bottom: 0,
      textStyle: { fontSize: 10, color: '#86868b' },
      itemWidth: 10,
      itemHeight: 10,
      formatter: (name: string) => {
        const row = detail[name as keyof typeof detail]
        if (!row) return name
        return `${name} (${row.sku_count})`
      },
    },
    series: [{
      type: 'pie',
      radius: ['40%', '58%'],
      center: ['50%', '40%'],
      label: {
        formatter: (p: { name?: string; data?: { sku?: number; hint?: string; metric?: number } }) => {
          const hint = p.data?.hint || ''
          const metricText = tagMetricLabel(metricMode, Number(p.data?.metric || 0))
          return `{t|${p.name}}\n{h|${hint}}\n{n|${metricText}}`
        },
        rich: {
          t: { fontSize: 11, fontWeight: 600, color: '#1d1d1f', lineHeight: 16 },
          h: { fontSize: 9, color: '#86868b', lineHeight: 14 },
          n: { fontSize: 10, color: '#0071e3', lineHeight: 14 },
        },
      },
      labelLine: { length: 8, length2: 6 },
      data: entries.map(([name, row]) => ({
        name,
        value: tagMetricValue(row, metricMode),
        sku: row.sku_count,
        metric: tagMetricValue(row, metricMode),
        hint: tagHint(name, mode),
      })),
    }],
  }
})

const tagLegendNotes = computed(() => {
  const mode = invTagMode.value
  const hints = mode === 'sales' ? SALES_TAG_HINT : PRODUCT_TAG_HINT
  return Object.entries(hints).map(([k, v]) => `${k}：${v}`)
})

const INV_PIE_COLORS = ['#34c759', '#0071e3', '#5856d6', '#ff6482', '#ff9f0a', '#8e8e93']

function invWhSlotMetric(slot: { avail?: number; value?: number; sku_count?: number }) {
  if (invViewMode.value === 'value') return Number(slot.value) || 0
  if (invViewMode.value === 'sku') return Number(slot.sku_count) || 0
  return Number(slot.avail) || 0
}

function invWhMetricText(v: number) {
  if (invViewMode.value === 'value') return `¥${fmtMoney(v)}`
  if (invViewMode.value === 'sku') return `${v.toLocaleString()} SKU`
  return `${v.toLocaleString()} 件`
}

const invWarehouseSlots = computed(() => {
  const inv = invData.value
  if (!inv) return []
  const labels: Record<string, string> = {
    langex: '蓝舸',
    liulin: '刘林货盘',
    liulin2: '刘林2号货盘',
    sun: '孙总货盘',
    mz2: '美妆2号货盘',
    mz3: '美妆3号货盘',
  }
  let slots: Array<{ key: string; label: string; avail: number; value: number; sku_count?: number }>
  if (inv.warehouse_slots?.length) {
    slots = inv.warehouse_slots.map((s) => ({ ...s }))
  } else {
    slots = Object.entries(inv.warehouse_avail || {}).map(([key, avail]) => ({
      key,
      label: labels[key] || key,
      avail: Number(avail) || 0,
      value: Number(inv.warehouse_value?.[key]) || 0,
      sku_count: Number(inv.warehouse_sku?.[key]) || 0,
    }))
  }
  const unassigned = Number(inv.warehouse_unassigned_sku || 0)
  if (unassigned > 0) {
    slots.push({
      key: '_unassigned',
      label: '未分仓',
      avail: 0,
      value: 0,
      sku_count: unassigned,
    })
  }
  return slots
})

const invWhSeries = computed(() =>
  invWarehouseSlots.value
    .map((d) => ({ name: d.label, value: invWhSlotMetric(d) }))
    .filter((d) => d.value > 0),
)

const invPieOption = computed<EChartsCoreOption>(() => {
  const data = invWhSeries.value
  if (!data.length) {
    return { title: { text: '暂无', left: 'center', top: 'center', textStyle: { color: '#86868b', fontSize: 12 } } }
  }
  return {
    color: INV_PIE_COLORS,
    tooltip: {
      trigger: 'item',
      formatter: (p: { name?: string; value?: number; percent?: number }) =>
        `${p.name}<br/>${invWhMetricText(Number(p.value) || 0)} (${p.percent}%)`,
    },
    series: [{
      type: 'pie',
      left: 'center',
      top: 'middle',
      width: 200,
      height: 200,
      // 固定环径（px），外径 80 > 标签饼图（≈45）
      radius: [56, 80],
      center: ['50%', '50%'],
      minShowLabelAngle: 6,
      avoidLabelOverlap: false,
      label: {
        show: true,
        position: 'outside',
        alignTo: 'labelLine',
        formatter: (p: { name?: string; percent?: number }) =>
          `{n|${p.name}}\n{p|${p.percent}%}`,
        rich: {
          n: { fontSize: 10, fontWeight: 650, color: '#1d1d1f', lineHeight: 15 },
          p: { fontSize: 9, fontWeight: 600, color: '#0071e3', lineHeight: 13 },
        },
      },
      labelLine: {
        show: true,
        length: 8,
        length2: 6,
        smooth: 0.2,
        lineStyle: { color: '#c7c7cc', width: 1 },
      },
      labelLayout: { hideOverlap: true, moveOverlap: 'shiftY' },
      emphasis: {
        scale: true,
        scaleSize: 4,
      },
      data,
    }],
  }
})

const turnoverChartOption = computed<EChartsCoreOption>(() => {
  const b = invData.value?.days_left_buckets || {}
  const labels = ['≤3天', '4-7天', '8-30天', '>30天']
  const vals = [b.le3 ?? 0, b['4_7'] ?? 0, b['8_30'] ?? 0, b.gt30 ?? 0]
  return {
    color: ['#ff3b30', '#ff9f0a', '#0071e3', '#34c759'],
    tooltip: { trigger: 'axis' },
    grid: { left: 36, right: 8, top: 8, bottom: 22 },
    xAxis: {
      type: 'category',
      data: labels,
      axisLabel: { fontSize: 10, color: '#86868b' },
      axisLine: { lineStyle: { color: 'rgba(0,0,0,0.08)' } },
    },
    yAxis: {
      type: 'value',
      axisLabel: { fontSize: 10, color: '#86868b' },
      splitLine: { lineStyle: { color: 'rgba(0,0,0,0.05)' } },
    },
    series: [{ type: 'bar', barWidth: '52%', data: vals, itemStyle: { borderRadius: [3, 3, 0, 0] } }],
  }
})

const structureTopChartOption = computed<EChartsCoreOption>(() => {
  const rows = [...(structureData.value?.top || [])].reverse()
  if (!rows.length) {
    return { title: { text: '暂无业绩数据', left: 'center', top: 'center', textStyle: { color: '#86868b', fontSize: 12 } } }
  }
  const useSellCycle = structureDim.value === 'project_group'
  const names = rows.map((r) => r.name)
  const values = rows.map((r) => (structureMetric.value === 'profit' ? r.profit : r.sales))
  const cycleLabel = (row: (typeof rows)[0]) => {
    if (useSellCycle) {
      return row.days_left == null ? null : `${Math.round(row.days_left)}天`
    }
    return row.stock_age_days == null ? null : `${Math.round(row.stock_age_days)}天`
  }
  return {
    color: ['#0071e3'],
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: Array<{ name?: string; value?: number; dataIndex?: number }>) => {
        const p = Array.isArray(params) ? params[0] : params
        const row = rows[p?.dataIndex ?? 0]
        if (!row) return ''
        const cycleLine = useSellCycle
          ? `可卖周期 ${row.days_left ?? '—'} 天`
          : `库龄 ${row.stock_age_days ?? '—'} 天`
        return `${row.name}<br/>销售 ${fmt(row.sales)}<br/>毛利 ${fmt(row.profit)}<br/>${cycleLine}`
      },
    },
    grid: { left: 88, right: 48, top: 8, bottom: 8 },
    xAxis: {
      type: 'value',
      axisLabel: { fontSize: 10, color: '#86868b', formatter: (v: number) => fmt(v) },
      splitLine: { lineStyle: { color: 'rgba(0,0,0,0.05)' } },
    },
    yAxis: {
      type: 'category',
      data: names,
      axisLabel: {
        fontSize: 10,
        color: '#1d1d1f',
        width: 78,
        overflow: 'truncate',
      },
    },
    series: [{
      type: 'bar',
      barWidth: 12,
      data: values,
      itemStyle: { borderRadius: [0, 4, 4, 0] },
      label: {
        show: true,
        position: 'right',
        fontSize: 10,
        color: '#86868b',
        formatter: (p: { dataIndex?: number }) => {
          const text = cycleLabel(rows[p.dataIndex ?? 0])
          return text ?? ''
        },
      },
    }],
  }
})

const structureAgeChartOption = computed<EChartsCoreOption>(() => {
  const buckets = structureAgeMode.value === 'value'
    ? structureData.value?.age_buckets?.value || []
    : structureData.value?.age_buckets?.qty || []
  const data = buckets.filter((b) => Number(b.value) > 0)
  if (!data.length) {
    return { title: { text: '暂无库龄数据', left: 'center', top: 'center', textStyle: { color: '#86868b', fontSize: 12 } } }
  }
  return {
    color: ['#34c759', '#30b0c7', '#0071e3', '#5856d6', '#ff9f0a', '#ff6482', '#ff3b30', '#c93400', '#6e6e73'],
    tooltip: {
      trigger: 'item',
      formatter: (p: { name?: string; value?: number; percent?: number }) =>
        structureAgeMode.value === 'value'
          ? `${p.name}<br/>¥${fmtMoney(p.value)} (${p.percent}%)`
          : `${p.name}<br/>${Number(p.value || 0).toLocaleString()} 件 (${p.percent}%)`,
    },
    legend: { bottom: 0, type: 'scroll', textStyle: { fontSize: 9 } },
    series: [{
      type: 'pie',
      radius: ['38%', '62%'],
      center: ['50%', '42%'],
      itemStyle: { borderRadius: 4, borderColor: '#fff', borderWidth: 2 },
      label: {
        formatter: (p: { name?: string; percent?: number }) => `${p.name}\n${p.percent}%`,
        fontSize: 10,
      },
      data,
    }],
  }
})

const geoRankRegions = computed(() => geoData.value?.regions?.slice(0, 10) ?? [])

const geoTotalLabel = computed(() => {
  if (!geoData.value) return '—'
  if (geoMetric.value === 'sales') {
    return `¥${fmtMoney(geoData.value.total_value)}`
  }
  return `${Number(geoData.value.total_orders || 0).toLocaleString()} 单`
})

const geoCoverageHint = computed(() => {
  const pct = geoData.value?.geo_coverage_pct
  if (pct == null) return ''
  if (pct >= 99) return ''
  return `地址覆盖率 ${pct}%（新同步订单将自动补全）`
})

const ORDER_PROFIT_COLORS = [
  '#5b8ff9',
  '#f08bb4',
  '#5ad8a6',
  '#9270ff',
  '#ff9d4d',
  '#269a99',
  '#ff99c3',
  '#6dc8ec',
  '#cbb0e3',
  '#ffc069',
  '#95de64',
  '#69c0ff',
]

const ORDER_PROFIT_SLICE_COLORS: Record<string, string> = {
  platform_commission: '#0071e3',
  influencer_commission: '#5856d6',
  influencer_ad_commission: '#af52de',
  last_mile: '#34c759',
  iva_tax: '#ff9f0a',
  isr_tax: '#ff6482',
  ad_fee: '#ff3b30',
  warehouse_op_fee: '#64d2ff',
  refund: '#8e8e93',
  warehouse_storage_fee: '#ac8e68',
  purchase_cost_total: '#30b0c7',
  headway_cost_total: '#5ac8fa',
}

const orderProfitPieOption = computed<EChartsCoreOption>(() => {
  const data = orderProfitData.value
  const slices = (data?.slices ?? []).filter((s) => s.amount > 0)
  if (!slices.length) {
    return {
      title: {
        text: '暂无费用数据',
        left: 'center',
        top: 'center',
        textStyle: { fontSize: 12, color: '#86868b' },
      },
    }
  }
  return {
    color: ORDER_PROFIT_COLORS,
    tooltip: {
      trigger: 'item',
      formatter: (p: { name?: string; value?: number; percent?: number }) =>
        `${p.name}<br/>¥${fmtMoney(p.value)} (${p.percent}%)`,
    },
    legend: { show: false },
    series: [
      {
        type: 'pie',
        radius: ['42%', '62%'],
        center: ['50%', '48%'],
        avoidLabelOverlap: true,
        itemStyle: { borderRadius: 4, borderColor: '#fff', borderWidth: 2 },
        label: {
          formatter: (p: { name?: string; value?: number; percent?: number }) =>
            `{n|${p.name}}\n{v|¥${fmtMoney(p.value)}}\n{p|${p.percent}%}`,
          rich: {
            n: { fontSize: 10, color: '#1d1d1f', lineHeight: 14 },
            v: { fontSize: 10, color: '#0071e3', lineHeight: 14 },
            p: { fontSize: 9, color: '#86868b', lineHeight: 13 },
          },
        },
        labelLine: { length: 8, length2: 6 },
        data: slices.map((s) => ({ name: s.label, value: s.amount })),
      },
    ],
  }
})

function invWhCell(key: string) {
  const inv = invData.value
  if (!inv) return '—'
  if (key === '_unassigned') {
    if (invViewMode.value === 'sku') {
      return `${Number(inv.warehouse_unassigned_sku || 0).toLocaleString()} SKU`
    }
    return '—'
  }
  const slot = inv.warehouse_slots?.find((s) => s.key === key)
  if (invViewMode.value === 'value') {
    if (slot) return `¥${fmtMoney(slot.value)}`
    return `¥${fmtMoney(inv.warehouse_value?.[key])}`
  }
  if (invViewMode.value === 'sku') {
    const n = slot?.sku_count ?? inv.warehouse_sku?.[key] ?? 0
    return `${Number(n).toLocaleString()} SKU`
  }
  if (slot) return (slot.avail ?? 0).toLocaleString()
  return (inv.warehouse_avail?.[key] ?? 0).toLocaleString()
}

function toggleTodoPanel() {
  todoOpen.value = !todoOpen.value
}

function startPolling() {
  if (!isTodayView.value) return
  pollTimer = setInterval(() => {
    if (isTodayView.value) void load(true)
  }, POLL_MS)
  visHandler = () => {
    if (document.visibilityState === 'visible' && isTodayView.value) void load(true)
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
  if (detailRangeTimer) clearTimeout(detailRangeTimer)
  if (detailSkuTimer) clearTimeout(detailSkuTimer)
  if (ageDetailQTimer) clearTimeout(ageDetailQTimer)
  ageDetailQTimer = null
}

onMounted(() => {
  void load()
  startPolling()
  document.addEventListener('click', onDocClick)
  openDetailFromRoute()
})
onUnmounted(() => {
  stopPolling()
  document.removeEventListener('click', onDocClick)
})

function onDocClick(e: MouseEvent) {
  const el = e.target as HTMLElement | null
  if (!el?.closest('.todo-wrap')) todoOpen.value = false
}

onActivated(() => {
  if (!bizDateManual.value && mexicoTodayStr.value) {
    const next = mexicoTodayStr.value
    if (selectedDate.value !== next) {
      selectedDate.value = next
      openDetailFromRoute()
      return
    }
  }
  if (items.value.length === 0) {
    void load()
  } else if (isTodayView.value) {
    const now = Date.now()
    if (now - lastSoftLoadAt > 60_000) {
      lastSoftLoadAt = now
      void load(true)
    }
  }
  openDetailFromRoute()
})
watch(isTodayView, (today) => {
  stopPolling()
  if (today) startPolling()
})
</script>

<template>
  <div class="overview">
    <!-- Hero -->
    <header class="hero hero-dark accent-pink">
      <div class="hero-main">
        <p class="eyebrow">Tianyan · TikTok MX</p>
        <h1 style="font-size: 36px">TikTok 总览大盘</h1>
        <p class="hero-desc">
          {{ roleLabel }}
          <span class="dot">·</span>
          业务日 {{ date || '—' }}
          <span class="dot">·</span>
          {{ items.length }} 店在营
        </p>
        <nav class="quick-nav">
          <RouterLink to="/app/tiktok/leaderboard">今日榜单</RouterLink>
          <RouterLink to="/app/tiktok/supply">供应链</RouterLink>
          <RouterLink to="/app/tiktok/oversell">防超卖</RouterLink>
          <RouterLink to="/app/tiktok/config/outbound">出库匹配</RouterLink>
          <RouterLink to="/app/tiktok/profit">毛利核算</RouterLink>
        </nav>
      </div>
      <div class="hero-side">
        <MexicoClock />
        <div class="date-toolbar">
          <label class="date-field" :class="{ hist: isHistoryView }">
            <span>业务日<span v-if="isHistoryView" class="hist-tag">历史</span></span>
            <input v-model="selectedDate" type="date" :max="mexicoTodayStr" :disabled="loading" />
          </label>
          <button v-if="!isTodayView" type="button" class="btn btn-ghost btn-xs" @click="goToday">
            回到今天
          </button>
        </div>
        <div class="hero-btns">
          <div v-if="todoItems.length" class="todo-wrap">
            <button
              type="button"
              class="btn btn-ghost todo-trigger"
              :class="{ warn: todoWarnCount > 0 }"
              @click.stop="toggleTodoPanel"
            >
              待办
              <FireBadge v-if="todoWarnCount > 0" :count="todoItems.length" label="待办提醒" />
              <span v-else class="todo-badge">{{ todoItems.length }}</span>
            </button>
            <div v-if="todoOpen" class="todo-pop" @click.stop>
              <header>
                <strong>待办 {{ todoItems.length }}</strong>
                <RouterLink v-if="!isFinance" to="/app/tiktok/messages">全部</RouterLink>
              </header>
              <ul>
                <li v-for="(t, i) in todoItems.slice(0, 6)" :key="`${t.kind}-${t.id ?? i}`">
                  <RouterLink :to="t.href" @click="todoOpen = false">
                    <span class="lv" :class="t.level || 'info'">{{ todoLevelLabel[t.level || 'info'] || '提醒' }}</span>
                    <span class="txt">{{ t.title }}</span>
                  </RouterLink>
                </li>
              </ul>
            </div>
          </div>
          <button type="button" class="btn btn-ghost btn-sm" @click="openDetail">毛利明细</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="loading" @click="load()">
            {{ loading ? '…' : '刷新' }}
          </button>
        </div>
      </div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <!-- 第 1 行：业绩趋势 -->
    <section class="trend-full-row">
      <article class="board-card trend-card">
        <header class="board-head">
          <div class="board-title">
            <h2>业绩趋势</h2>
            <span class="sub">{{ trendRangeLabel }}</span>
          </div>
          <div class="board-tools trend-tools">
            <div v-if="trendPreset === 'custom'" class="custom-range mini">
              <DateRangePicker
                v-model:start="trendCustomStart"
                v-model:end="trendCustomEnd"
                compact
                :max="mexicoTodayStr"
              />
            </div>
            <div class="seg mini-seg preset-seg">
              <button type="button" :class="{ on: trendPreset === 'today' }" @click="setTrendPreset('today')">今天</button>
              <button type="button" :class="{ on: trendPreset === 'd7' }" @click="setTrendPreset('d7')">7天</button>
              <button type="button" :class="{ on: trendPreset === 'd30' }" @click="setTrendPreset('d30')">30天</button>
              <button type="button" :class="{ on: trendPreset === 'last_month' }" @click="setTrendPreset('last_month')">上月</button>
              <button type="button" :class="{ on: trendPreset === 'year' }" @click="setTrendPreset('year')">今年</button>
              <button type="button" :class="{ on: trendPreset === 'custom' }" @click="trendPreset = 'custom'">自定义</button>
            </div>
          </div>
        </header>

        <div class="perf-kpi-row trend-kpi">
          <div class="perf-kpi">
            <span class="kpi-title">{{ trendKpiPrefix }}销售</span>
            <strong class="kpi-main">{{ fmt(trendTotals.sales) }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmt(trendDailyAvg.sales) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.sales_change_pct)">{{ fmtDelta(trendCompare.sales_change_pct) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.sales_change_pct)">{{ fmtDelta(trendCompareWow.sales_change_pct) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
          <div class="perf-kpi">
            <span class="kpi-title">{{ trendKpiPrefix }}毛利</span>
            <strong class="kpi-main">{{ fmt(trendTotals.profit) }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmt(trendDailyAvg.profit) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.profit_change_pct)">{{ fmtDelta(trendCompare.profit_change_pct) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.profit_change_pct)">{{ fmtDelta(trendCompareWow.profit_change_pct) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
          <div class="perf-kpi">
            <span class="kpi-title">{{ trendKpiPrefix }}订单</span>
            <strong class="kpi-main">{{ trendTotals.orders }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmtTrendOrders(trendDailyAvg.orders) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.orders_change_pct)">{{ fmtDelta(trendCompare.orders_change_pct) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.orders_change_pct)">{{ fmtDelta(trendCompareWow.orders_change_pct) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
          <div class="perf-kpi">
            <span class="kpi-title">毛利率</span>
            <strong class="kpi-main">{{ trendTotals.profit_rate == null ? '—' : `${trendTotals.profit_rate}%` }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmtTrendDailyRate(trendDailyAvg.profit_rate) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.profit_rate_change_pp)">{{ fmtDeltaPp(trendCompare.profit_rate_change_pp) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.profit_rate_change_pp)">{{ fmtDeltaPp(trendCompareWow.profit_rate_change_pp) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
          <div class="perf-kpi">
            <span class="kpi-title">ROI</span>
            <strong class="kpi-main">{{ fmtPct(trendTotals.roi) }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmtPct(trendDailyAvg.roi) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.roi_change_pct)">{{ fmtDelta(trendCompare.roi_change_pct) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.roi_change_pct)">{{ fmtDelta(trendCompareWow.roi_change_pct) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
          <div class="perf-kpi">
            <span class="kpi-title">客单价</span>
            <strong class="kpi-main">{{ fmt(trendTotals.avg_order_sales || 0) }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmt(trendDailyAvg.avg_order_sales || 0) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.avg_order_sales_change_pct)">{{ fmtDelta(trendCompare.avg_order_sales_change_pct) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.avg_order_sales_change_pct)">{{ fmtDelta(trendCompareWow.avg_order_sales_change_pct) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
          <div class="perf-kpi">
            <span class="kpi-title">{{ trendKpiPrefix }}退款额</span>
            <strong class="kpi-main">{{ fmt(trendTotals.refund ?? 0) }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmt(trendDailyAvg.refund) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.refund_change_pct)">{{ fmtDelta(trendCompare.refund_change_pct) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.refund_change_pct)">{{ fmtDelta(trendCompareWow.refund_change_pct) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
          <div class="perf-kpi">
            <span class="kpi-title">退款率</span>
            <strong class="kpi-main">{{ trendTotals.refund_rate == null ? '—' : `${trendTotals.refund_rate}%` }}</strong>
            <span class="kpi-daily"><em>{{ trendDailyLabel }}</em> {{ fmtTrendDailyRate(trendDailyAvg.refund_rate) }}</span>
            <div class="kpi-compare-pair compact">
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompare.refund_rate_change_pp)">{{ fmtDeltaPp(trendCompare.refund_rate_change_pp) }}</em>
                <span class="kpi-hint muted">{{ trendComparePrevLabel }}</span>
              </span>
              <span class="kpi-compare-item">
                <em :class="deltaClass(trendCompareWow.refund_rate_change_pp)">{{ fmtDeltaPp(trendCompareWow.refund_rate_change_pp) }}</em>
                <span class="kpi-hint muted">较上周</span>
              </span>
            </div>
          </div>
        </div>
        <div class="board-body trend-body">
          <div class="perf-chart slim" :class="{ loading: trendLoading }">
            <EChart :option="performanceChartOption" :height="performanceChartHeight" />
          </div>
        </div>
      </article>
    </section>

    <!-- 第 2 行：运营业绩 + 店铺 Top10 -->
    <section class="overview-board-grid operator-shop-row">
      <article class="board-card operator-card">
        <header class="board-head operator-head">
          <div class="board-title operator-head-main">
            <div>
              <h2>运营业绩</h2>
              <span class="sub">{{ operatorPerfSubtitle }}</span>
            </div>
            <div v-if="operatorPerfSummary" class="operator-summary-chips">
              <span class="op-chip">
                <em>运营</em>
                <strong>{{ operatorPerfSummary.count }}</strong>
              </span>
              <span class="op-chip">
                <em>团队销售</em>
                <strong>{{ fmt(operatorPerfSummary.actual_sales) }}</strong>
                <i v-if="operatorPerfSummary.target_sales > 0">/ {{ fmt(operatorPerfSummary.target_sales) }}</i>
              </span>
              <span class="op-chip">
                <em>团队毛利</em>
                <strong>{{ fmt(operatorPerfSummary.actual_profit) }}</strong>
                <i v-if="operatorPerfSummary.target_profit > 0">/ {{ fmt(operatorPerfSummary.target_profit) }}</i>
              </span>
            </div>
          </div>
          <RouterLink
            v-if="isSuperAdmin || isTeamAdmin"
            class="link-more"
            to="/app/tiktok/config/operator-performance"
          >
            目标配置 →
          </RouterLink>
        </header>

        <div v-if="operatorPerfSorted.length" class="operator-scroll">
          <div class="operator-grid">
            <article
              v-for="(op, idx) in operatorPerfSorted"
              :key="op.user_id"
              class="operator-tile"
              :class="{ 'is-top': idx < 3 }"
            >
              <div class="operator-tile-top">
                <div class="operator-identity">
                  <span class="operator-avatar" :style="operatorAvatarStyle(op.user_id)">
                    {{ operatorInitial(op) }}
                  </span>
                  <div class="operator-meta">
                    <strong>{{ op.display_name || op.username }}</strong>
                    <span class="operator-shop-badge">{{ op.shop_count }} 店</span>
                  </div>
                </div>
                <div
                  v-if="operatorOverallPct(op) != null"
                  class="operator-ring"
                  :class="progressClass(operatorOverallPct(op))"
                  :style="operatorRingStyle(operatorOverallPct(op))"
                  :title="`综合完成 ${progressPct(operatorOverallPct(op))}`"
                >
                  <span class="operator-ring-inner">{{ progressPct(operatorOverallPct(op)) }}</span>
                </div>
                <span v-else class="operator-no-target">未设目标</span>
              </div>

              <div class="operator-kpis">
                <div class="operator-kpi">
                  <em>销售</em>
                  <strong>{{ fmt(op.actual_sales) }}</strong>
                  <span v-if="op.target_sales > 0" class="muted">目标 {{ fmt(op.target_sales) }}</span>
                </div>
                <div class="operator-kpi">
                  <em>毛利</em>
                  <strong>{{ fmt(op.actual_profit) }}</strong>
                  <span v-if="op.target_profit > 0" class="muted">目标 {{ fmt(op.target_profit) }}</span>
                </div>
              </div>

              <div class="operator-progress">
                <div v-if="op.target_sales > 0" class="operator-prog-row">
                  <span>销售</span>
                  <div class="operator-prog-track">
                    <i
                      :class="progressClass(op.sales_progress_pct)"
                      :style="{ width: `${Math.min(op.sales_progress_pct || 0, 100)}%` }"
                    />
                  </div>
                  <b>{{ progressPct(op.sales_progress_pct) }}</b>
                </div>
                <div v-if="op.target_profit > 0" class="operator-prog-row">
                  <span>毛利</span>
                  <div class="operator-prog-track">
                    <i
                      :class="progressClass(op.profit_progress_pct)"
                      :style="{ width: `${Math.min(op.profit_progress_pct || 0, 100)}%` }"
                    />
                  </div>
                  <b>{{ progressPct(op.profit_progress_pct) }}</b>
                </div>
              </div>
            </article>
          </div>
        </div>
        <p v-else class="muted operator-empty">暂无运营数据，请先在店铺管理绑定运营并配置目标</p>
      </article>

      <article class="board-card ranks">
        <header class="board-head">
          <div class="board-title">
            <h2>店铺 Top10</h2>
            <span class="sub">当日经营 · 按销售额排序</span>
          </div>
        </header>
        <div class="rank-list-wrap">
          <ol class="rank-list shop-top-list">
            <li v-for="(r, i) in topRankShops" :key="r.shop_id" class="shop-top-item">
              <span class="rank-no" :class="{ top: i < 3 }">{{ i + 1 }}</span>
              <div class="rank-body">
                <strong>{{ r.shop_name }}</strong>
                <span class="muted mono">{{ r.shop_id }}</span>
              </div>
              <div class="shop-top-metrics">
                <div class="stm">
                  <em>销售</em>
                  <strong>{{ fmt(r.today_sales) }}</strong>
                </div>
                <div class="stm">
                  <em>订单量</em>
                  <strong>{{ Number(r.today_orders || 0).toLocaleString() }}</strong>
                </div>
                <div class="stm">
                  <em>毛利</em>
                  <strong>{{ fmt(r.today_profit) }}</strong>
                </div>
                <div class="stm">
                  <em>近7日</em>
                  <strong>{{ fmt(r.d7_sales) }}</strong>
                </div>
                <div class="stm">
                  <em>退货率</em>
                  <strong>{{ fmtPct(r.refund_rate) }}</strong>
                </div>
                <div class="stm">
                  <em>ROI</em>
                  <strong>{{ fmtPct(r.roi) }}</strong>
                </div>
              </div>
            </li>
          </ol>
        </div>
        <RouterLink class="link-more block-more" to="/app/tiktok/leaderboard">完整榜单 →</RouterLink>
      </article>
    </section>

    <!-- 第 3 行：产品结构 & 库龄 -->
    <section class="structure-card board-card">
      <header class="board-head">
        <div class="board-title">
          <h2>产品结构 & 库龄</h2>
          <span class="sub">{{ trendRangeLabel }} · 加权平均在库天数</span>
        </div>
        <div class="board-tools structure-tools">
          <div class="seg mini-seg">
            <button type="button" :class="{ on: structureDim === 'project_group' }" @click="onStructureDim('project_group')">项目组</button>
            <button type="button" :class="{ on: structureDim === 'spu' }" @click="onStructureDim('spu')">SPU</button>
            <button type="button" :class="{ on: structureDim === 'sku' }" @click="onStructureDim('sku')">SKU</button>
          </div>
        </div>
      </header>

      <div class="structure-kpis" :class="{ loading: structureLoading }">
        <div class="skpi">
          <em>平均库龄</em>
          <strong>{{ structureData?.kpis?.avg_age_days == null ? '—' : `${structureData.kpis.avg_age_days} 天` }}</strong>
        </div>
        <div class="skpi warn">
          <em>60天以下货值占比</em>
          <strong>{{ structureData?.kpis?.fresh_60_value_pct == null ? '—' : `${structureData.kpis.fresh_60_value_pct}%` }}</strong>
        </div>
        <div class="skpi danger">
          <em>高库龄 SKU</em>
          <strong>{{ structureData?.kpis?.aged_90_sku_count ?? 0 }}</strong>
        </div>
        <div class="skpi">
          <em>在库货值</em>
          <strong>¥{{ fmtMoney(structureData?.kpis?.total_value) }}</strong>
        </div>
      </div>

      <div class="structure-charts" :class="{ loading: structureLoading }">
        <div class="structure-pane">
          <header class="pane-head">
            <h3>Top10 {{ structureDim === 'project_group' ? '项目组' : structureDim === 'spu' ? 'SPU' : 'SKU' }}</h3>
            <span v-if="structureDim === 'project_group'" class="pane-hint">柱右侧为可卖周期</span>
            <div class="seg mini-seg">
              <button type="button" :class="{ on: structureMetric === 'sales' }" @click="structureMetric = 'sales'">销售</button>
              <button type="button" :class="{ on: structureMetric === 'profit' }" @click="structureMetric = 'profit'">毛利</button>
            </div>
          </header>
          <EChart :option="structureTopChartOption" height="176px" />
        </div>
        <div class="structure-pane">
          <header class="pane-head">
            <h3>库龄结构</h3>
            <div class="pane-head-actions">
              <button type="button" class="age-detail-btn" @click="openAgeDetail">
                详情
              </button>
              <div class="seg mini-seg">
                <button type="button" :class="{ on: structureAgeMode === 'value' }" @click="structureAgeMode = 'value'">货值</button>
                <button type="button" :class="{ on: structureAgeMode === 'qty' }" @click="structureAgeMode = 'qty'">件数</button>
              </div>
            </div>
          </header>
          <EChart :option="structureAgeChartOption" height="176px" />
        </div>
      </div>
    </section>

    <!-- 第 4 行：产品维度分析 -->
    <section class="product-dim-section">
      <header class="product-dim-head">
        <div>
          <h2>产品维度分析</h2>
          <p class="muted">
            {{ productDimRangeLabel }} · 本地 SKU → SPU → 项目组
            · 销售货值 = 采购+头程 · ROI = 毛利/销售货值
          </p>
        </div>
        <div class="seg product-dim-tabs">
          <button type="button" :class="{ on: productDimTab === 'sku' }" @click="onProductDimTab('sku')">
            SKU
            <em v-if="productDimData?.counts?.sku" class="tab-count">{{ productDimData.counts.sku }}</em>
          </button>
          <button type="button" :class="{ on: productDimTab === 'spu' }" @click="onProductDimTab('spu')">
            SPU
            <em v-if="productDimData?.counts?.spu" class="tab-count">{{ productDimData.counts.spu }}</em>
          </button>
          <button
            type="button"
            :class="{ on: productDimTab === 'project_group' }"
            @click="onProductDimTab('project_group')"
          >
            项目组
            <em v-if="productDimData?.counts?.project_group" class="tab-count">{{
              productDimData.counts.project_group
            }}</em>
          </button>
        </div>
      </header>

      <div class="product-dim-filters">
        <div class="seg preset-seg">
          <button
            v-for="p in (['today', 'yesterday', 'd7', 'd30', 'month', 'last_month', 'custom'] as ProductDimPreset[])"
            :key="p"
            type="button"
            :class="{ on: productDimPreset === p }"
            @click="setProductDimPreset(p)"
          >
            {{ productDimPresetLabel[p] }}
          </button>
        </div>
        <div v-if="productDimPreset === 'custom'" class="custom-range">
          <DateRangePicker
            v-model:start="productDimCustomStart"
            v-model:end="productDimCustomEnd"
            label="区间"
            :max="mexicoTodayStr"
            @change="applyProductDimCustomRange"
          />
        </div>
      </div>

      <div v-if="productDimLoading && !productDimData" class="product-dim-loading muted">加载产品维度…</div>
      <div v-else-if="!productDimData" class="product-dim-loading muted">暂无产品维度数据</div>
      <div v-else class="product-dim-table-wrap" :class="{ loading: productDimLoading }">
        <table class="product-dim-table">
          <thead>
            <tr v-if="productDimTab === 'sku'">
              <th>本地 SKU</th>
              <th>SPU</th>
              <th>项目组</th>
              <th class="num">销售额</th>
              <th class="num">订单量</th>
              <th class="num">毛利</th>
              <th class="num">退货量</th>
              <th class="num">退款额</th>
              <th class="num">毛利率</th>
              <th class="num">退款率</th>
              <th class="num">ROI</th>
              <th class="num">销售货值</th>
              <th class="num">联盟佣金占比</th>
              <th class="num">尾程占比</th>
              <th class="num">税费占比</th>
              <th class="num">货值占比</th>
              <th class="num">周转天</th>
            </tr>
            <tr v-else-if="productDimTab === 'spu'">
              <th>SPU</th>
              <th>货号名称</th>
              <th>项目组</th>
              <th class="num">SKU 数</th>
              <th class="num">销售额</th>
              <th class="num">订单量</th>
              <th class="num">毛利</th>
              <th class="num">退货量</th>
              <th class="num">退款额</th>
              <th class="num">毛利率</th>
              <th class="num">退款率</th>
              <th class="num">ROI</th>
              <th class="num">销售货值</th>
              <th class="num">联盟佣金占比</th>
              <th class="num">尾程占比</th>
              <th class="num">税费占比</th>
              <th class="num">货值占比</th>
              <th class="num">周转天</th>
            </tr>
            <tr v-else>
              <th>项目组</th>
              <th class="num">SPU 数</th>
              <th class="num">SKU 数</th>
              <th class="num">销售额</th>
              <th class="num">订单量</th>
              <th class="num">毛利</th>
              <th class="num">退货量</th>
              <th class="num">退款额</th>
              <th class="num">毛利率</th>
              <th class="num">退款率</th>
              <th class="num">ROI</th>
              <th class="num">销售货值</th>
              <th class="num">联盟佣金占比</th>
              <th class="num">尾程占比</th>
              <th class="num">税费占比</th>
              <th class="num">货值占比</th>
              <th class="num">周转天</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!productDimRows.length">
              <td :colspan="productDimTab === 'spu' ? 18 : 17" class="empty-cell">
                所选时间范围内暂无数据
              </td>
            </tr>
            <template v-if="productDimTab === 'sku'">
              <tr v-for="row in (productDimRows as HomeProductDimSkuRow[])" :key="row.local_sku">
                <td class="mono">
                  <RouterLink
                    v-if="row.local_sku && row.local_sku !== '(未映射)'"
                    class="sku-link"
                    :to="`/app/tiktok/sku-360?local_sku=${encodeURIComponent(row.local_sku)}`"
                  >
                    {{ row.local_sku }}
                  </RouterLink>
                  <span v-else>{{ row.local_sku }}</span>
                </td>
                <td class="mono">{{ row.spu || '—' }}</td>
                <td>{{ row.project_group || '—' }}</td>
                <td class="num">{{ fmt(row.sales) }}</td>
                <td class="num">{{ row.orders }}</td>
                <td class="num" :class="{ pos: row.profit > 0, neg: row.profit < 0 }">{{ fmt(row.profit) }}</td>
                <td class="num">{{ fmt(row.return_qty) }}</td>
                <td class="num">{{ fmt(row.refund) }}</td>
                <td class="num">{{ fmtPct(row.gross_margin_rate) }}</td>
                <td class="num">{{ fmtPct(row.refund_rate) }}</td>
                <td class="num">{{ fmtPct(row.roi) }}</td>
                <td class="num">{{ fmt(row.sales_value) }}</td>
                <td class="num">{{ fmtPct(row.affiliate_commission_rate) }}</td>
                <td class="num">{{ fmtPct(row.last_mile_rate) }}</td>
                <td class="num">{{ fmtPct(row.tax_rate) }}</td>
                <td class="num">{{ fmtPct(row.sales_value_rate) }}</td>
                <td class="num">{{ fmtDays(row.inventory_turnover_days) }}</td>
              </tr>
            </template>
            <template v-else-if="productDimTab === 'spu'">
              <tr v-for="row in (productDimRows as HomeProductDimSpuRow[])" :key="row.spu || row.spu_name">
                <td class="mono">{{ row.spu || '—' }}</td>
                <td>{{ row.spu_name || '—' }}</td>
                <td>{{ row.project_group || '—' }}</td>
                <td class="num">{{ row.sku_count }}</td>
                <td class="num">{{ fmt(row.sales) }}</td>
                <td class="num">{{ row.orders }}</td>
                <td class="num" :class="{ pos: row.profit > 0, neg: row.profit < 0 }">{{ fmt(row.profit) }}</td>
                <td class="num">{{ fmt(row.return_qty) }}</td>
                <td class="num">{{ fmt(row.refund) }}</td>
                <td class="num">{{ fmtPct(row.gross_margin_rate) }}</td>
                <td class="num">{{ fmtPct(row.refund_rate) }}</td>
                <td class="num">{{ fmtPct(row.roi) }}</td>
                <td class="num">{{ fmt(row.sales_value) }}</td>
                <td class="num">{{ fmtPct(row.affiliate_commission_rate) }}</td>
                <td class="num">{{ fmtPct(row.last_mile_rate) }}</td>
                <td class="num">{{ fmtPct(row.tax_rate) }}</td>
                <td class="num">{{ fmtPct(row.sales_value_rate) }}</td>
                <td class="num">{{ fmtDays(row.inventory_turnover_days) }}</td>
              </tr>
            </template>
            <template v-else>
              <tr v-for="row in (productDimRows as HomeProductDimProjectGroupRow[])" :key="row.project_group || 'pg'">
                <td>{{ row.project_group || '—' }}</td>
                <td class="num">{{ row.spu_count }}</td>
                <td class="num">{{ row.sku_count }}</td>
                <td class="num">{{ fmt(row.sales) }}</td>
                <td class="num">{{ row.orders }}</td>
                <td class="num" :class="{ pos: row.profit > 0, neg: row.profit < 0 }">{{ fmt(row.profit) }}</td>
                <td class="num">{{ fmt(row.return_qty) }}</td>
                <td class="num">{{ fmt(row.refund) }}</td>
                <td class="num">{{ fmtPct(row.gross_margin_rate) }}</td>
                <td class="num">{{ fmtPct(row.refund_rate) }}</td>
                <td class="num">{{ fmtPct(row.roi) }}</td>
                <td class="num">{{ fmt(row.sales_value) }}</td>
                <td class="num">{{ fmtPct(row.affiliate_commission_rate) }}</td>
                <td class="num">{{ fmtPct(row.last_mile_rate) }}</td>
                <td class="num">{{ fmtPct(row.tax_rate) }}</td>
                <td class="num">{{ fmtPct(row.sales_value_rate) }}</td>
                <td class="num">{{ fmtDays(row.inventory_turnover_days) }}</td>
              </tr>
            </template>
            <tr v-if="productDimTotals && productDimTotalCount" class="total-row">
              <template v-if="productDimTab === 'sku'">
                <td colspan="3">合计（共 {{ productDimTotalCount }} 个 SKU）</td>
              </template>
              <template v-else-if="productDimTab === 'spu'">
                <td colspan="4">合计（共 {{ productDimTotalCount }} 个 SPU）</td>
              </template>
              <template v-else>
                <td colspan="3">合计（共 {{ productDimTotalCount }} 个项目组）</td>
              </template>
              <td class="num">{{ fmt(productDimTotals.sales) }}</td>
              <td class="num">{{ productDimTotals.orders }}</td>
              <td class="num" :class="{ pos: productDimTotals.profit > 0, neg: productDimTotals.profit < 0 }">
                {{ fmt(productDimTotals.profit) }}
              </td>
              <td class="num">{{ fmt(productDimTotals.return_qty) }}</td>
              <td class="num">{{ fmt(productDimTotals.refund) }}</td>
              <td class="num">{{ fmtPct(productDimTotals.gross_margin_rate) }}</td>
              <td class="num">{{ fmtPct(productDimTotals.refund_rate) }}</td>
              <td class="num">{{ fmtPct(productDimTotals.roi) }}</td>
              <td class="num">{{ fmt(productDimTotals.sales_value) }}</td>
              <td class="num">{{ fmtPct(productDimTotals.affiliate_commission_rate) }}</td>
              <td class="num">{{ fmtPct(productDimTotals.last_mile_rate) }}</td>
              <td class="num">{{ fmtPct(productDimTotals.tax_rate) }}</td>
              <td class="num">{{ fmtPct(productDimTotals.sales_value_rate) }}</td>
              <td class="num">{{ fmtDays(productDimTotals.inventory_turnover_days) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pagination
        v-if="productDimData && productDimTotalCount > 0"
        :page="productDimPage"
        :page-size="productDimPageSize"
        :total="productDimTotalCount"
        :page-size-options="[20, 50, 100, 200]"
        @update:page="onProductDimPageChange"
        @update:page-size="onProductDimPageSizeChange"
      />
    </section>

    <!-- 第 5 行：订单分布 & 订单利润 -->
    <section class="overview-board-grid order-insight-row">
      <article class="board-card order-geo-card" :class="{ loading: geoLoading && !geoData }">
        <header class="board-head">
          <div class="board-title">
            <h2>订单分布</h2>
            <span class="sub">{{ trendRangeLabel }} · 默认聚焦墨西哥</span>
          </div>
          <div class="board-tools">
            <div class="seg mini-seg">
              <button type="button" :class="{ on: geoMetric === 'sales' }" @click="setGeoMetric('sales')">销售</button>
              <button type="button" :class="{ on: geoMetric === 'orders' }" @click="setGeoMetric('orders')">订单</button>
            </div>
          </div>
        </header>
        <div class="order-geo-body">
          <OrderGeoMap
            :map-data="geoData?.map_data ?? geoData?.regions ?? []"
            :metric="geoMetric"
            fill
          />
          <aside v-if="geoData" class="geo-float-panel">
            <div class="geo-map-total">
              <em>{{ geoMetric === 'sales' ? '总销售额' : '总订单量' }}</em>
              <strong>{{ geoTotalLabel }}</strong>
            </div>
            <ul v-if="geoRankRegions.length" class="geo-rank-list">
              <li v-for="(row, idx) in geoRankRegions" :key="row.name">
                <span class="rank-no" :class="{ top: idx < 3 }">{{ idx + 1 }}</span>
                <div class="rank-main">
                  <strong>{{ row.name }}</strong>
                  <span class="muted">
                    {{ geoMetric === 'sales' ? `¥${fmtMoney(row.sales)}` : `${row.orders.toLocaleString()} 单` }}
                    · {{ row.pct }}%
                  </span>
                </div>
              </li>
            </ul>
            <p v-else class="muted tiny geo-rank-empty">
              {{ geoCoverageHint || '暂无州级数据' }}
            </p>
          </aside>
        </div>
      </article>

      <article class="board-card order-profit-card" :class="{ loading: orderProfitLoading && !orderProfitData }">
        <header class="board-head">
          <div class="board-title">
            <h2>订单利润</h2>
            <span class="sub">{{ trendRangeLabel }} · 费用结构</span>
          </div>
        </header>
        <div class="order-profit-kpis" :class="{ loading: orderProfitLoading }">
          <div class="op-kpi">
            <em>收入</em>
            <strong>¥{{ fmtMoney(orderProfitData?.income) }}</strong>
          </div>
          <div class="op-kpi">
            <em>支出</em>
            <strong class="expense">-¥{{ fmtMoney(orderProfitData?.expense) }}</strong>
          </div>
          <div class="op-kpi">
            <em>毛利润</em>
            <strong :class="(orderProfitData?.gross_profit ?? 0) >= 0 ? 'gp-pos' : 'gp-neg'">
              ¥{{ fmtMoney(orderProfitData?.gross_profit) }}
            </strong>
          </div>
          <div class="op-kpi">
            <em>毛利率</em>
            <strong>{{ orderProfitData?.gross_margin_pct == null ? '—' : `${orderProfitData.gross_margin_pct}%` }}</strong>
          </div>
        </div>
        <div class="order-profit-body" :class="{ loading: orderProfitLoading }">
          <div class="order-profit-chart">
            <EChart :option="orderProfitPieOption" height="220px" />
          </div>
          <ul v-if="orderProfitData?.slices?.length" class="profit-slice-list">
            <li
              v-for="s in orderProfitData.slices"
              :key="s.key"
              :class="{ zero: s.amount <= 0 }"
            >
              <i
                class="dot"
                :style="{ background: ORDER_PROFIT_SLICE_COLORS[s.key] ?? '#0071e3' }"
              />
              <span class="label">{{ s.label }}</span>
              <strong>¥{{ fmtMoney(s.amount) }}</strong>
              <em>{{ s.amount > 0 ? `${s.pct}%` : '—' }}</em>
            </li>
          </ul>
        </div>
      </article>
    </section>

    <!-- 第 6 行：库存概览（左栏宽 = 订单分布，右栏宽 = 店铺 Top10） -->
    <section v-if="invData || inventoryLoading" class="inventory-overview-row">
      <header class="inventory-overview-head">
        <h2>库存概览</h2>
        <RouterLink class="sub link" to="/app/tiktok/supply">供应链详情 →</RouterLink>
      </header>
      <div class="overview-board-grid inventory-split-row" :class="{ loading: inventoryLoading && !invData }">
        <article class="board-card inv-analytics-card">
          <div v-if="!invData" class="product-dim-loading muted">加载库存分析…</div>
          <div v-else class="inv-analytics-inner">
            <div class="tag-block">
              <header class="tag-head">
                <h3>库存标签分布</h3>
                <div class="seg mini-seg tag-seg">
                  <button type="button" :class="{ on: invTagMode === 'sales' }" @click="invTagMode = 'sales'">系统标签</button>
                  <button type="button" :class="{ on: invTagMode === 'product' }" @click="invTagMode = 'product'">产品标签</button>
                </div>
              </header>
              <div class="tag-pie-wrap">
                <EChart :option="tagPieOption" height="156px" />
              </div>
              <ul class="tag-notes">
                <li v-for="note in tagLegendNotes" :key="note">{{ note }}</li>
              </ul>
            </div>

            <div class="turn-block">
              <header class="turn-head">
                <h3>库存周转</h3>
                <span class="sub">映射 {{ mapRate ?? '—' }}%</span>
              </header>
              <EChart :option="turnoverChartOption" height="156px" />
              <p class="turn-note">
                积压 {{ invData.backlog_sku }} SKU
                · 断货 {{ invData.stockout_open }}
                · 待映射 {{ riskStats?.link_health.pending_map_lines ?? '—' }}
              </p>
            </div>
          </div>
        </article>

        <article class="board-card inv-warehouse-panel">
          <header class="board-head inv-wh-head">
            <div class="board-title">
              <h3>货盘数据</h3>
            </div>
            <div v-if="invData" class="seg mini-seg">
              <button type="button" :class="{ on: invViewMode === 'qty' }" @click="invViewMode = 'qty'">库存数量</button>
              <button type="button" :class="{ on: invViewMode === 'value' }" @click="invViewMode = 'value'">货值</button>
              <button type="button" :class="{ on: invViewMode === 'sku' }" @click="invViewMode = 'sku'">SKU数量</button>
            </div>
          </header>

          <div v-if="!invData" class="product-dim-loading muted">加载货盘数据…</div>
          <div v-else class="inv-wh-body">
            <div class="inv-wh-pie-zone">
              <EChart :option="invPieOption" height="240px" />
            </div>
            <div class="inv-wh-side">
              <div class="lx-kpi-row">
                <div class="lx-kpi blue">
                  <span class="ico">库</span>
                  <div><em>在库</em><strong>{{
                    invViewMode === 'value'
                      ? `¥${fmtMoney(invData.inventory_value)}`
                      : invViewMode === 'sku'
                        ? `${invWarehouseSkuTotal.toLocaleString()} SKU`
                        : `${(invData.total_avail ?? 0).toLocaleString()} 件`
                  }}</strong></div>
                </div>
                <RouterLink
                  class="lx-kpi amber clickable"
                  :to="{ path: '/app/tiktok/profit/config', query: { tab: 'purchase', stock_attention: 'attention' } }"
                >
                  <span class="ico">!</span>
                  <div>
                    <em>需关注</em>
                    <strong>{{ invData.urgent_stock_sku }} 紧急 · {{ invData.low_stock_sku }} 低库存</strong>
                  </div>
                </RouterLink>
              </div>
              <div class="lx-wh-scroll">
                <table class="lx-wh-table">
                  <thead>
                    <tr>
                      <th></th>
                      <th v-for="s in invWarehouseSlots" :key="s.key">{{ s.label }}</th>
                      <th>合计</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>在库</td>
                      <td v-for="s in invWarehouseSlots" :key="`cell-${s.key}`">{{ invWhCell(s.key) }}</td>
                      <td class="sum">{{
                        invViewMode === 'value'
                          ? `¥${fmtMoney(invData.inventory_value)}`
                          : invViewMode === 'sku'
                            ? `${invWarehouseSkuTotal.toLocaleString()} SKU`
                            : (invData.total_avail ?? 0).toLocaleString()
                      }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </article>
      </div>
    </section>

    <div v-if="loading && !items.length" class="loading-overlay">
      <div class="spinner" />
      <span>正在汇总大盘数据…</span>
    </div>

    <div v-if="ageDetailOpen" class="drawer-mask" role="presentation" @click.self="closeAgeDetail">
      <aside class="drawer age-detail-drawer" role="dialog" aria-label="库龄明细">
        <header class="drawer-head">
          <div>
            <h2>库龄明细</h2>
            <p class="muted">{{ ageDetailSummaryLabel }}</p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost" @click="closeAgeDetail">关闭</button>
        </header>

        <div class="age-detail-filters">
          <div class="age-bucket-chips">
            <button
              type="button"
              class="chip"
              :class="{ on: !ageDetailBucket }"
              @click="setAgeDetailBucket('')"
            >
              全部
            </button>
            <button
              v-for="opt in ageDetailBucketOptions"
              :key="opt.key"
              type="button"
              class="chip"
              :class="{ on: ageDetailBucket === opt.key }"
              @click="setAgeDetailBucket(opt.key)"
            >
              {{ opt.label }}
            </button>
          </div>
          <form class="age-detail-search" @submit.prevent="searchAgeDetailSku">
            <input
              v-model="ageDetailQDraft"
              type="search"
              placeholder="SKU / SPU / 项目组"
              aria-label="筛选库龄 SKU"
            />
            <button type="submit" class="btn btn-sm btn-primary">筛选</button>
          </form>
          <div v-if="ageDetailMultiBatchSkus.length" class="age-detail-bulk">
            <span class="muted tiny">本页 {{ ageDetailMultiBatchSkus.length }} 个多批次 SKU</span>
            <button type="button" class="age-expand-link" @click="expandAllAgeDetailSkus">全部展开</button>
            <button type="button" class="age-expand-link" @click="collapseAllAgeDetailSkus">全部收起</button>
          </div>
        </div>

        <p v-if="ageDetailError" class="drawer-err">{{ ageDetailError }}</p>
        <p v-if="ageDetailLoading && !ageDetailData?.items?.length" class="muted drawer-pad">加载中…</p>

        <div class="drawer-body">
          <table class="drawer-table age-detail-table">
            <thead>
              <tr>
                <th>本地 SKU</th>
                <th>项目组</th>
                <th>SPU</th>
                <th class="num">平均库龄</th>
                <th class="num">SKU库存</th>
                <th class="num">批次库龄</th>
                <th class="num">批次数量</th>
                <th>区间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!ageDetailLoading && !(ageDetailData?.items?.length)">
                <td colspan="8" class="empty">暂无库龄批次数据</td>
              </tr>
              <template v-for="item in ageDetailData?.items || []" :key="item.local_sku">
                <!-- 单批次：一行展示 -->
                <template v-if="!ageDetailIsMultiBatch(item)">
                  <tr
                    v-for="(batch, bi) in ageDetailBatchRows(item)"
                    :key="`${item.local_sku}-single-${bi}`"
                  >
                  <td class="mono">{{ item.local_sku }}</td>
                  <td>{{ item.project_group }}</td>
                  <td>
                    <div>{{ item.spu }}</div>
                    <div v-if="item.spu_name" class="muted tiny">{{ item.spu_name }}</div>
                  </td>
                  <td class="num">{{ item.stock_age_days }}天</td>
                  <td class="num">{{ item.avail.toLocaleString() }}</td>
                  <td class="num">{{ batch.days }}天</td>
                  <td class="num">{{ batch.qty.toLocaleString() }}</td>
                  <td>{{ batch.bucket_label }}</td>
                  </tr>
                </template>

                <!-- 多批次：摘要行 + 可展开批次明细 -->
                <template v-else>
                  <tr
                    class="age-detail-sku-row"
                    :class="{ expanded: ageDetailSkuExpanded(item.local_sku) }"
                  >
                    <td class="mono sku-cell">
                      <button
                        type="button"
                        class="age-expand-btn"
                        :aria-expanded="ageDetailSkuExpanded(item.local_sku)"
                        :aria-label="ageDetailSkuExpanded(item.local_sku) ? '收起批次' : '展开批次'"
                        @click="toggleAgeDetailSku(item.local_sku)"
                      >
                        {{ ageDetailSkuExpanded(item.local_sku) ? '▼' : '▶' }}
                      </button>
                      {{ item.local_sku }}
                    </td>
                    <td>{{ item.project_group }}</td>
                    <td>
                      <div>{{ item.spu }}</div>
                      <div v-if="item.spu_name" class="muted tiny">{{ item.spu_name }}</div>
                    </td>
                    <td class="num">{{ item.stock_age_days }}天</td>
                    <td class="num">{{ item.avail.toLocaleString() }}</td>
                    <td
                      v-if="!ageDetailSkuExpanded(item.local_sku)"
                      colspan="3"
                      class="batch-collapsed-cell"
                    >
                      <span class="batch-collapsed-summary">
                        {{ ageDetailBatchRows(item).length }} 个批次 · 库龄 {{ ageDetailBatchRangeLabel(item) }}
                      </span>
                      <button
                        type="button"
                        class="age-expand-link"
                        @click="toggleAgeDetailSku(item.local_sku)"
                      >
                        展开
                      </button>
                    </td>
                    <template v-else>
                      <td class="num muted batch-fold-hint" colspan="3">
                        {{ ageDetailBatchRows(item).length }} 个批次
                        <button
                          type="button"
                          class="age-expand-link"
                          @click="toggleAgeDetailSku(item.local_sku)"
                        >
                          收起
                        </button>
                      </td>
                    </template>
                  </tr>
                  <tr
                    v-for="(batch, bi) in ageDetailBatchRows(item)"
                    v-show="ageDetailSkuExpanded(item.local_sku)"
                    :key="`${item.local_sku}-batch-${batch.days}-${bi}`"
                    class="age-detail-batch-row"
                  >
                    <td colspan="5" class="batch-indent">
                      <span class="batch-indent-mark">└</span>
                      批次 {{ bi + 1 }}
                    </td>
                    <td class="num">{{ batch.days }}天</td>
                    <td class="num">{{ batch.qty.toLocaleString() }}</td>
                    <td>{{ batch.bucket_label }}</td>
                  </tr>
                </template>
              </template>
            </tbody>
          </table>
        </div>

        <footer v-if="ageDetailData && ageDetailData.total > 0" class="drawer-foot">
          <Pagination
            :page="ageDetailPage"
            :page-size="ageDetailPageSize"
            :total="ageDetailData.total"
            :page-size-options="[20, 50, 100, 200]"
            @update:page="onAgeDetailPageChange"
            @update:page-size="onAgeDetailPageSizeChange"
          />
        </footer>
      </aside>
    </div>

    <div v-if="detailOpen" class="drawer-mask" role="presentation" @click.self="closeDetail">
      <aside class="drawer" role="dialog" aria-label="毛利明细">
        <header class="drawer-head">
          <div>
            <h2>毛利明细</h2>
            <p class="muted">
              墨西哥 {{ detailRangeLabel }} · 共 {{ detailSummary.orders }} 单
              <template v-if="detailSummary.profit_orders > 0 && detailSummary.profit_orders < detailSummary.orders">
                （已核算毛利 {{ detailSummary.profit_orders }} 单）
              </template>
              · 销售 {{ fmt(detailSummary.sales) }} · 毛利 {{ fmt(detailSummary.profit) }}
            </p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost" @click="closeDetail">关闭</button>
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
            <select v-model="detailShopId">
              <option value="">全部店铺</option>
              <option v-for="s in detailShopOptions" :key="s.shop_id" :value="s.shop_id">{{ s.shop_name }}</option>
            </select>
          </label>
          <label>
            卖家SKU
            <input v-model="detailSellerSku" type="search" placeholder="模糊匹配" />
          </label>
          <label>
            本地SKU
            <input v-model="detailLocalSku" type="search" placeholder="模糊匹配" />
          </label>
          <label v-if="detailGroupBy === 'order'">
            核算状态
            <select v-model="detailProfitSkip">
              <option v-for="opt in PROFIT_SKIP_OPTIONS" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </label>
          <label v-if="detailGroupBy === 'order'" class="checkbox-inline">
            <input v-model="detailShowInactive" type="checkbox" />
            显示无效订单（取消/未付）
          </label>
          <button type="button" class="btn btn-sm btn-ghost" @click="setDetailToday">当前业务日</button>
          <button type="button" class="btn btn-sm btn-primary" @click="toggleGroupBy">
            {{ detailGroupBy === 'order' ? '切换店铺维度' : '切换订单维度' }}
          </button>
        </div>
        <p v-if="detailError" class="drawer-err">{{ detailError }}</p>
        <p v-if="detailLoading && displayDetailRows.length === 0" class="muted drawer-pad">加载中…</p>
        <div class="drawer-body">
          <table v-if="detailGroupBy === 'order'" class="drawer-table">
            <thead>
              <tr>
                <th>店铺</th>
                <th>订单号</th>
                <th>卖家SKU</th>
                <th>本地SKU</th>
                <th>物流追踪</th>
                <th>日期</th>
                <th>状态</th>
                <th class="num sortable" @click="toggleDetailSort('sales')">销售{{ detailSortMark('sales') }}</th>
                <th class="num sortable" @click="toggleDetailSort('gross_profit')">毛利{{ detailSortMark('gross_profit') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!detailLoading && displayDetailRows.length === 0">
                <td colspan="9" class="empty">所选区间暂无毛利明细</td>
              </tr>
              <tr
                v-for="(r, i) in displayDetailRows"
                :key="`ord-${r.shop_id}-${r.order_id}-${i}`"
                :class="{ 'row-inactive': r.is_inactive || isInactiveProfitOrderStatus(r.status) }"
              >
                <td>
                  <div>{{ shopDisplayName(r.shop_name || '', r.shop_id || '') }}</div>
                  <div class="muted mono">{{ r.shop_id }}</div>
                </td>
                <td class="mono">{{ r.order_id || '—' }}</td>
                <td class="mono">{{ r.seller_sku || '—' }}</td>
                <td class="mono">{{ r.local_sku || '—' }}</td>
                <td class="mono">{{ r.tracking_id || '—' }}</td>
                <td class="mono">{{ r.create_date || '—' }}</td>
                <td>
                  {{ r.status || '—' }}
                  <span v-if="r.profit_ready === false" class="muted"> · {{ profitSkipLabel(r.profit_skip_reason) }}</span>
                </td>
                <td class="num">{{ fmt(r.sales) }}</td>
                <td class="num" :class="{ pos: r.gross_profit > 0, neg: r.gross_profit < 0 }">{{ fmt(r.gross_profit) }}</td>
              </tr>
            </tbody>
          </table>
          <table v-else class="drawer-table">
            <thead>
              <tr>
                <th>店铺</th>
                <th class="num sortable" @click="toggleDetailSort('orders')">订单数{{ detailSortMark('orders') }}</th>
                <th class="num sortable" @click="toggleDetailSort('profit_orders')">已核算{{ detailSortMark('profit_orders') }}</th>
                <th class="num sortable" @click="toggleDetailSort('sales')">销售额{{ detailSortMark('sales') }}</th>
                <th class="num sortable" @click="toggleDetailSort('gross_profit')">毛利{{ detailSortMark('gross_profit') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!detailLoading && displayDetailRows.length === 0">
                <td colspan="5" class="empty">所选区间暂无店铺汇总</td>
              </tr>
              <tr v-for="(r, i) in displayDetailRows" :key="`shop-${r.shop_id}-${i}`">
                <td>
                  <div>{{ shopDisplayName(r.shop_name || '', r.shop_id || '') }}</div>
                  <div class="muted mono">{{ r.shop_id }}</div>
                </td>
                <td class="num">{{ r.orders ?? 0 }}</td>
                <td class="num">{{ r.profit_orders ?? 0 }}</td>
                <td class="num">{{ fmt(r.sales) }}</td>
                <td class="num" :class="{ pos: r.gross_profit > 0, neg: r.gross_profit < 0 }">{{ fmt(r.gross_profit) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <footer class="drawer-foot">
          <Pagination v-model:page="detailPage" v-model:page-size="detailPageSize" :total="detailTotal" />
        </footer>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.overview {
  --line: rgba(0, 0, 0, 0.08);
  --soft: #86868b;
  --bg: #f5f5f7;
  padding: 0 0 32px;
  position: relative;
  min-height: 100%;
  width: 100%;
  max-width: 100%;
  min-width: 0;
}

/* Hero — 布局微调（渐变见 page-hero.css） */
.hero {
  z-index: 30;
  margin-bottom: 10px;
  gap: 20px;
  overflow: visible;
}
.hero-main, .hero-side { position: relative; z-index: 1; }
.eyebrow {
  margin: 0 0 6px;
  font-size: 11px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: rgba(255, 255, 255, 0.55);
}
.hero h1 {
  margin: 0 0 4px;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.03em;
}
.hero-desc { margin: 0 0 8px; font-size: 12px; color: rgba(255, 255, 255, 0.65); }
.quick-nav { display: flex; flex-wrap: wrap; gap: 6px; }
.quick-nav a {
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11px;
  text-decoration: none;
  color: rgba(255, 255, 255, 0.85);
  background: rgba(255, 255, 255, 0.1);
  border: 1px solid rgba(255, 255, 255, 0.12);
  transition: background 0.15s;
}
.quick-nav a:hover { background: rgba(255, 255, 255, 0.18); }
.hero-side { display: flex; flex-direction: column; align-items: flex-end; gap: 12px; }
.hero-btns { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.date-toolbar {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.date-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.65);
}
.date-field input {
  padding: 6px 10px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.2);
  background: rgba(255, 255, 255, 0.95);
  color: #1d1d1f;
  font-size: 13px;
  min-width: 148px;
}
.date-field.hist input { border-color: rgba(255, 159, 10, 0.55); }
.hist-tag {
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  color: #ff9f0a;
  background: rgba(255, 159, 10, 0.15);
}
.btn-xs { padding: 5px 10px; font-size: 11px; }
.banner-hist {
  padding: 10px 14px;
  margin-bottom: 12px;
  border-radius: 10px;
  background: #fff8eb;
  border: 1px solid rgba(255, 159, 10, 0.35);
  color: #7a5a00;
  font-size: 13px;
  line-height: 1.5;
}
.hero-side { display: flex; flex-direction: column; align-items: flex-end; gap: 8px; }
.hero-btns { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; align-items: center; }
.btn-sm { padding: 5px 11px; font-size: 11px; border-radius: 8px; }

/* 待办下拉 */
.todo-wrap { position: relative; }
.todo-trigger { position: relative; }
.todo-trigger.warn { border-color: rgba(255, 159, 10, 0.5); }
.todo-badge {
  display: inline-flex;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  margin-left: 4px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.2);
  font-size: 10px;
  font-weight: 700;
  align-items: center;
  justify-content: center;
}
.todo-badge.hot { background: #ff3b30; color: #fff; }
.todo-pop {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  width: min(320px, 86vw);
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 10px;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.18);
  z-index: 500;
  color: #1d1d1f;
}
.todo-pop header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 10px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
  font-size: 12px;
}
.todo-pop header a { color: #0071e3; text-decoration: none; font-size: 11px; }
.todo-pop ul { list-style: none; margin: 0; padding: 4px 0; max-height: 240px; overflow: auto; }
.todo-pop li a {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 8px;
  align-items: center;
  padding: 7px 10px;
  text-decoration: none;
  color: inherit;
  font-size: 12px;
}
.todo-pop li a:hover { background: #f5f5f7; }
.todo-pop .lv {
  font-size: 10px;
  padding: 2px 6px;
  border-radius: 999px;
  background: #eef2ff;
  color: #5856d6;
  white-space: nowrap;
}
.todo-pop .lv.warn { background: #fff4e5; color: #ff9f0a; }
.todo-pop .lv.error { background: #ffeceb; color: #ff3b30; }
.todo-pop .txt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.banner-hist.slim {
  padding: 6px 10px;
  margin-bottom: 8px;
  font-size: 12px;
}

/* 业绩趋势独占一行 */
.trend-full-row {
  margin-bottom: 10px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
}

/* 第 6 行：库存概览 — 左栏(标签+周转) 与订单分布同宽，右栏(货盘) 与店铺 Top10 同宽 */
.inventory-overview-row {
  margin-bottom: 10px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
}
.inventory-overview-row .overview-board-grid {
  margin-bottom: 0;
}
.inventory-overview-row .overview-board-grid.loading {
  opacity: 0.55;
  pointer-events: none;
}
.inventory-overview-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
  padding: 0 2px;
}
.inventory-overview-head h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}
.inv-analytics-card {
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.inv-analytics-inner {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 10px;
  align-items: stretch;
  width: 100%;
  min-width: 0;
}
.inv-analytics-inner .tag-block,
.inv-analytics-inner .turn-block {
  min-width: 0;
  padding: 8px 10px;
  border-radius: 10px;
  background: #f8f9fb;
  border: 1px solid rgba(0, 0, 0, 0.04);
}
.inv-warehouse-panel {
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: visible;
}
.inv-warehouse-panel .inv-wh-body {
  overflow: visible;
}
.inv-wh-head {
  padding-bottom: 4px;
  margin-bottom: 2px;
}
.inv-wh-head h3 {
  margin: 0;
  font-size: 12px;
  font-weight: 650;
}

/* 主看板双栏 — 订单分布 / 运营业绩 等 */
.overview-board-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.12fr) minmax(0, 0.88fr);
  gap: 10px;
  margin-bottom: 10px;
  align-items: stretch;
  width: 100%;
  max-width: 100%;
  min-width: 0;
}
.board-col-main,
.overview-board-grid > :nth-child(1) {
  grid-column: 1;
  min-width: 0;
}
.board-col-side,
.overview-board-grid > :nth-child(2) {
  grid-column: 2;
  min-width: 0;
}
@media (max-width: 1680px) {
  .overview-board-grid > :nth-child(2) {
    grid-column: 1;
  }
}
.board-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 10px 12px 8px;
  display: flex;
  flex-direction: column;
  min-width: 0;
  width: 100%;
  max-width: 100%;
  overflow: hidden;
  box-sizing: border-box;
}
.trend-card {
  overflow: visible;
}
.board-card.inv-warehouse-panel {
  overflow: visible;
}
.inv-stack {
  min-width: 0;
  max-width: 100%;
}
.trend-card .board-body.trend-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: visible;
}
.trend-card .perf-chart {
  flex: 0 0 auto;
  min-height: 340px;
  display: flex;
  overflow: visible;
  position: relative;
  z-index: 2;
  margin-top: 4px;
}
.trend-card .perf-chart :deep(.echart) {
  flex: 1;
  min-height: inherit;
  overflow: visible;
}
.board-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.board-title h2 { margin: 0; font-size: 14px; font-weight: 650; display: inline; }
.board-title .sub { margin-left: 8px; font-size: 11px; color: var(--soft); }
.board-title .sub.link { text-decoration: none; color: #0071e3; }

.mini-seg button {
  padding: 2px 8px;
  font-size: 11px;
  border-radius: 6px;
}
.seg {
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  background: #f0f0f2;
  border-radius: 8px;
}
.seg button {
  border: none;
  background: transparent;
  color: var(--soft);
  cursor: pointer;
  font-size: 11px;
  padding: 3px 8px;
  border-radius: 6px;
}
.seg button.on { background: #fff; color: #0071e3; box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06); }

.today-hero-kpi {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 10px;
}
.perf-kpi-row.trend-kpi {
  display: grid;
  grid-template-columns: repeat(8, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.05);
  position: relative;
  z-index: 1;
}
.perf-kpi-row.trend-kpi .perf-kpi {
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8f9fb;
  border: 1px solid rgba(0, 0, 0, 0.04);
  min-width: 0;
}
.perf-kpi-row.trend-kpi .kpi-title {
  display: block;
  font-size: 12px;
  color: var(--soft);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.perf-kpi-row.trend-kpi .kpi-main {
  display: block;
  margin-top: 4px;
  font-size: 18px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  color: #1d1d1f;
}
.perf-kpi-row.trend-kpi .kpi-daily {
  display: flex;
  align-items: baseline;
  gap: 5px;
  margin-top: 5px;
  font-size: 14px;
  font-weight: 650;
  color: #0071e3;
  font-variant-numeric: tabular-nums;
  line-height: 1.25;
  white-space: nowrap;
}
.perf-kpi-row.trend-kpi .kpi-daily em {
  font-style: normal;
  font-size: 10px;
  font-weight: 650;
  color: #fff;
  background: #0071e3;
  padding: 2px 5px;
  border-radius: 4px;
  flex-shrink: 0;
}
.perf-kpi-row.trend-kpi .kpi-compare-pair.compact {
  margin-top: 5px;
  gap: 5px 8px;
}
.perf-kpi-row.trend-kpi .kpi-compare-pair.compact .kpi-hint {
  font-size: 10px;
}
.perf-kpi-row.trend-kpi .kpi-compare-pair.compact em {
  font-size: 11px;
  font-weight: 600;
}
.trend-tools {
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
}
.trend-tools .preset-seg { flex-wrap: wrap; }
.thk-item {
  padding: 10px 12px;
  border-radius: 10px;
  background: linear-gradient(180deg, #f8f9fb 0%, #fff 100%);
  border: 1px solid rgba(0, 0, 0, 0.06);
}
.thk-item.sales { border-top: 3px solid #0071e3; }
.thk-item.profit { border-top: 3px solid #34c759; }
.thk-item.orders { border-top: 3px solid #5856d6; }
.thk-item.rate { border-top: 3px solid #ff9f0a; }
.thk-label {
  display: block;
  font-size: 11px;
  color: var(--soft);
  margin-bottom: 4px;
}
.thk-val {
  display: block;
  font-size: 20px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: #1d1d1f;
  letter-spacing: -0.02em;
  line-height: 1.15;
}
.thk-delta {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  font-style: normal;
  font-weight: 600;
}
.thk-delta.up { color: #248a3d; }
.thk-delta.down { color: #ff3b30; }
.thk-ref {
  display: block;
  margin-top: 5px;
  font-size: 10px;
  color: var(--soft);
  line-height: 1.35;
  font-variant-numeric: tabular-nums;
}

.tag-block {
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.inv-detail-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 10px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
  align-items: stretch;
  width: 100%;
  min-width: 0;
}
.tag-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 6px;
  margin-bottom: 4px;
  flex-wrap: wrap;
}
.tag-head h3 { margin: 0; font-size: 12px; font-weight: 650; white-space: nowrap; }
.tag-seg button { padding: 2px 5px; font-size: 10px; }
.tag-pie-wrap { margin: 0 -2px; flex: 1; min-height: 130px; }
.tag-notes {
  list-style: none;
  margin: 4px 0 0;
  padding: 5px 6px;
  background: #f8f9fb;
  border-radius: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
  font-size: 9px;
  color: var(--soft);
  line-height: 1.35;
}
.tag-notes li::before { content: '· '; color: #0071e3; }

.turn-block {
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.turn-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 6px;
  margin-bottom: 4px;
}
.turn-head h3 { margin: 0; font-size: 12px; font-weight: 650; }
.turn-head .sub { font-size: 10px; color: var(--soft); white-space: nowrap; }
.turn-note { margin: 4px 0 0; font-size: 9px; color: var(--soft); line-height: 1.35; }

.compact-kpi.perf-kpi-row,
.perf-kpi-row.compact-kpi {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  margin-bottom: 6px;
  padding-bottom: 6px;
}
.perf-kpi-row {
  display: grid;
  border-bottom: 1px solid rgba(0, 0, 0, 0.05);
}
.perf-kpi span { display: block; font-size: 10px; color: var(--soft); }
.perf-kpi strong { display: block; margin-top: 2px; font-size: 14px; font-weight: 650; font-variant-numeric: tabular-nums; }
.perf-kpi em { display: block; margin-top: 1px; font-size: 10px; font-style: normal; color: var(--soft); }
.perf-kpi em.up { color: #248a3d; }
.perf-kpi em.down { color: #ff3b30; }
.kpi-compare-pair {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-top: 2px;
}
.kpi-compare-item {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  min-width: 0;
}
.kpi-compare-item em {
  display: inline;
  margin-top: 0;
}
.kpi-compare-item .kpi-hint {
  font-size: 9px;
}

.perf-filters.tight { margin-bottom: 4px; }
.perf-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.custom-range.mini input { padding: 2px 6px; font-size: 11px; border-radius: 6px; border: 1px solid var(--line); }
.perf-chart.slim { min-height: 0; }
.perf-chart.loading { opacity: 0.55; }

/* 产品结构 & 库龄 */
.structure-card {
  margin-bottom: 10px;
  padding: 12px 14px 10px;
}
.structure-tools { flex-wrap: wrap; gap: 6px; }
.structure-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin: 8px 0 10px;
}
.structure-kpis.loading,
.structure-charts.loading { opacity: 0.55; pointer-events: none; }
.skpi {
  background: #f7f8fa;
  border-radius: 10px;
  padding: 8px 10px;
}
.skpi em {
  display: block;
  font-style: normal;
  font-size: 11px;
  color: var(--soft);
}
.skpi strong {
  display: block;
  margin-top: 2px;
  font-size: 15px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}
.skpi.warn strong { color: #c77d00; }
.skpi.danger strong { color: #ff3b30; }
.structure-charts {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  gap: 10px;
}
.structure-pane {
  min-width: 0;
  background: #fafbfc;
  border-radius: 12px;
  padding: 8px 10px 4px;
}
.pane-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 2px;
  flex-wrap: wrap;
}
.pane-head h3 {
  margin: 0;
  font-size: 12px;
  font-weight: 650;
  flex-shrink: 0;
}
.pane-head-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-left: auto;
}
.age-detail-btn {
  padding: 3px 10px;
  font-size: 11px;
  font-weight: 650;
  line-height: 1.3;
  border-radius: 8px;
  border: 1px solid #0071e3;
  background: #fff;
  color: #0071e3;
  cursor: pointer;
  white-space: nowrap;
}
.age-detail-btn:hover {
  background: #eff6ff;
}
.pane-hint {
  font-size: 10px;
  color: #86868b;
  white-space: nowrap;
}


.order-profit-body {
  display: grid;
  gap: 10px;
  align-items: stretch;
}
.order-geo-body {
  position: relative;
  flex: 1;
  height: 352px;
  min-height: 352px;
  overflow: hidden;
  border-radius: 10px;
  background: #f8fafc;
}
.order-geo-card {
  display: flex;
  flex-direction: column;
}
.geo-float-panel {
  position: absolute;
  top: 8px;
  right: 8px;
  bottom: 8px;
  z-index: 3;
  width: min(210px, 46%);
  display: flex;
  flex-direction: column;
  padding: 10px 10px 6px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.94);
  border: 1px solid rgba(0, 0, 0, 0.06);
  box-shadow: 0 4px 20px rgba(15, 23, 42, 0.1);
  backdrop-filter: blur(8px);
  pointer-events: none;
}
.geo-map-total {
  flex-shrink: 0;
  padding-bottom: 8px;
  margin-bottom: 6px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
}
.geo-map-total em {
  display: block;
  font-size: 10px;
  color: #86868b;
  font-style: normal;
  margin-bottom: 2px;
}
.geo-map-total strong {
  font-size: 18px;
  font-weight: 650;
  color: #1d1d1f;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}
.geo-rank-list {
  list-style: none;
  margin: 0;
  padding: 0 2px 0 0;
  overflow-y: auto;
  flex: 1;
  min-height: 0;
  pointer-events: auto;
  scrollbar-width: thin;
  scrollbar-color: #c5cdd8 transparent;
}
.geo-rank-list::-webkit-scrollbar {
  width: 6px;
}
.geo-rank-list::-webkit-scrollbar-thumb {
  background: #c5cdd8;
  border-radius: 999px;
}
.geo-rank-list::-webkit-scrollbar-track {
  background: transparent;
}
.geo-rank-list li {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}
.geo-rank-list li:last-child { border-bottom: none; }
.rank-no {
  width: 18px;
  height: 18px;
  border-radius: 4px;
  background: #e5e7eb;
  color: #6b7280;
  font-size: 10px;
  font-weight: 650;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.rank-no.top { background: #ff3b30; color: #fff; }
.rank-no.top:nth-child(1) { background: #ff3b30; }
.geo-rank-list li:nth-child(1) .rank-no.top { background: #ff3b30; }
.geo-rank-list li:nth-child(2) .rank-no.top { background: #ff9f0a; }
.geo-rank-list li:nth-child(3) .rank-no.top { background: #ffd60a; color: #1d1d1f; }
.rank-main { min-width: 0; }
.rank-main strong {
  display: block;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.3;
}
.rank-main span { font-size: 10px; }
.geo-rank-empty { padding: 12px 4px; }

.order-profit-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  margin-bottom: 8px;
}
.op-kpi {
  background: #f8fafc;
  border: 1px solid rgba(0, 0, 0, 0.05);
  border-radius: 8px;
  padding: 6px 8px;
}
.op-kpi em {
  display: block;
  font-size: 10px;
  color: #86868b;
  font-style: normal;
  margin-bottom: 2px;
}
.op-kpi strong {
  font-size: 13px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}
.op-kpi strong.expense { color: #ff6482; }
.order-profit-body {
  grid-template-columns: minmax(0, 1fr) minmax(140px, 200px);
}
.order-profit-chart {
  min-height: 220px;
  background: #fafbfc;
  border-radius: 10px;
}
.profit-slice-list {
  list-style: none;
  margin: 0;
  padding: 0 2px 0 0;
  overflow-y: auto;
  max-height: 220px;
  scrollbar-width: thin;
  scrollbar-color: #c5cdd8 transparent;
}
.profit-slice-list::-webkit-scrollbar {
  width: 6px;
}
.profit-slice-list::-webkit-scrollbar-thumb {
  background: #c5cdd8;
  border-radius: 999px;
}
.profit-slice-list li {
  display: grid;
  grid-template-columns: 8px 1fr auto auto;
  gap: 6px 8px;
  align-items: center;
  padding: 5px 0;
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
  font-size: 11px;
}
.profit-slice-list li:last-child { border-bottom: none; }
.profit-slice-list li.zero {
  opacity: 0.72;
}
.profit-slice-list li.zero .label,
.profit-slice-list li.zero strong {
  color: #86868b;
}
.profit-slice-list .dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.profit-slice-list .label { color: #1d1d1f; }
.profit-slice-list strong {
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.profit-slice-list em {
  font-style: normal;
  color: #86868b;
  min-width: 36px;
  text-align: right;
}

@media (max-width: 960px) {
  .structure-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .structure-charts { grid-template-columns: 1fr; }
  .order-profit-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .order-profit-body { grid-template-columns: 1fr; }
}

.age-detail-drawer {
  max-width: min(1080px, 96vw);
}
.age-detail-filters {
  padding: 0 16px 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.age-bucket-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.age-bucket-chips .chip {
  border: 1px solid #e2e8f0;
  background: #fff;
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 11px;
  color: #475569;
  cursor: pointer;
}
.age-bucket-chips .chip.on {
  background: #0071e3;
  border-color: #0071e3;
  color: #fff;
}
.age-detail-search {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.age-detail-search input {
  min-width: 14rem;
  flex: 1;
  padding: 6px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  font-size: 13px;
}
.age-detail-bulk {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.age-expand-link {
  border: none;
  background: none;
  padding: 0;
  font-size: 12px;
  color: #0071e3;
  cursor: pointer;
  font-weight: 600;
}
.age-expand-link:hover {
  text-decoration: underline;
}
.age-detail-table .sku-cell {
  white-space: nowrap;
}
.age-expand-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.25rem;
  height: 1.25rem;
  margin-right: 4px;
  padding: 0;
  border: 1px solid #dbe3ec;
  border-radius: 4px;
  background: #f8fafc;
  color: #475569;
  font-size: 10px;
  cursor: pointer;
  vertical-align: middle;
}
.age-expand-btn:hover {
  background: #eff6ff;
  border-color: #93c5fd;
  color: #0071e3;
}
.age-detail-sku-row {
  background: #fafbfc;
}
.age-detail-sku-row.expanded {
  background: #f3f7fb;
}
.batch-collapsed-cell {
  font-size: 12px;
  color: #64748b;
}
.batch-collapsed-summary {
  margin-right: 8px;
}
.batch-fold-hint {
  font-size: 12px;
}
.age-detail-batch-row td {
  background: #fff;
  border-top: 1px dashed #e8ecf0;
}
.batch-indent {
  padding-left: 1.75rem !important;
  font-size: 11px;
  color: #86868b;
}
.batch-indent-mark {
  margin-right: 6px;
  color: #c7cdd4;
}
.age-detail-table tbody tr:first-child td {
  border-top: none;
}
.drawer-foot {
  padding: 8px 16px 12px;
  border-top: 1px solid #eef1f4;
}

/* 领星式库存概览 */
.lx-inv {
  display: grid;
  grid-template-columns: minmax(0, 5.2fr) minmax(0, 6.8fr);
  gap: 12px;
  align-items: center;
  margin-bottom: 4px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  min-height: 240px;
}
.lx-inv-chart,
.lx-inv-side {
  min-width: 0;
  max-width: 100%;
  width: 100%;
}
.lx-inv-chart {
  overflow: visible;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}
.lx-inv-chart :deep(.echart) {
  width: 100% !important;
  min-height: 220px;
  overflow: visible;
}
.lx-inv-side {
  overflow: hidden;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 10px;
  height: 100%;
}

/* 货盘数据：左饼图留适当边距，右侧表格紧凑列距 */
.inv-wh-body {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 37px;
  align-items: center;
  width: 100%;
  min-width: 0;
  overflow: visible;
}
.inv-wh-pie-zone {
  box-sizing: border-box;
  width: 248px;
  min-width: 248px;
  max-width: 248px;
  height: 240px;
  min-height: 240px;
  padding: 0 12px;
  margin: 0;
  justify-self: start;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: visible;
  flex: none;
}
.inv-wh-pie-zone :deep(.echart) {
  width: 220px !important;
  height: 240px !important;
  min-width: 220px !important;
  min-height: 240px !important;
  max-width: 220px !important;
  flex-shrink: 0;
  overflow: visible !important;
}
.inv-wh-side {
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
  overflow: hidden;
}
.inv-wh-side .lx-kpi-row {
  margin-bottom: 0;
}
.inv-wh-side .lx-kpi {
  padding: 8px 10px;
}
.inv-wh-side .lx-kpi strong {
  font-size: 14px;
}
.inv-wh-side .lx-wh-scroll {
  overflow-x: visible;
}
.inv-wh-side .lx-wh-table {
  min-width: 0;
  width: 100%;
  font-size: 11px;
  table-layout: auto;
  border-collapse: collapse;
}
.inv-wh-side .lx-wh-table th,
.inv-wh-side .lx-wh-table td {
  padding: 3px 2px;
  font-size: 11px;
  letter-spacing: -0.02em;
}
.inv-wh-side .lx-wh-table th:first-child,
.inv-wh-side .lx-wh-table td:first-child {
  width: 28px;
  padding-right: 0;
}

.lx-wh-scroll {
  width: 100%;
  min-width: 0;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}
.lx-kpi-row { display: flex; flex-direction: column; gap: 8px; margin-bottom: 0; }
.lx-kpi {
  display: grid;
  grid-template-columns: 32px 1fr;
  gap: 10px;
  align-items: center;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f5f5f7;
}
.lx-kpi.blue { background: #eef6ff; }
.lx-kpi.amber { background: #fff8eb; }
.lx-kpi.clickable {
  text-decoration: none;
  color: inherit;
  cursor: pointer;
  transition: box-shadow 0.15s, transform 0.15s;
}
.lx-kpi.clickable:hover {
  box-shadow: 0 2px 8px rgba(255, 159, 10, 0.25);
  transform: translateY(-1px);
}
.lx-kpi .ico {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 700;
  background: #0071e3;
  color: #fff;
}
.lx-kpi.amber .ico { background: #ff9f0a; }
.lx-kpi em { display: block; font-size: 12px; color: var(--soft); font-style: normal; }
.lx-kpi strong { display: block; margin-top: 3px; font-size: 16px; font-weight: 650; line-height: 1.35; }
.lx-wh-table {
  width: 100%;
  min-width: 0;
  border-collapse: collapse;
  font-size: 12px;
  table-layout: auto;
}
.lx-wh-table th,
.lx-wh-table td {
  padding: 7px 6px;
  text-align: right;
  font-size: 12px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.05);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lx-wh-table th:first-child,
.lx-wh-table td:first-child {
  text-align: left;
  color: var(--soft);
  white-space: normal;
  width: 36px;
}
.lx-wh-table td.sum { font-weight: 650; background: #fafafa; }

.turn-grid {
  display: grid;
  grid-template-columns: 1.1fr 0.9fr;
  gap: 6px;
  align-items: center;
}

.dot { margin: 0 6px; opacity: 0.4; }

.btn-ghost {
  background: rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  border: 1px solid rgba(255, 255, 255, 0.2);
}

/* KPI Matrix */
.kpi-matrix {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.kpi {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 14px 16px;
  position: relative;
}
.kpi.hero-kpi {
  background: linear-gradient(135deg, #fff 0%, #f8faff 100%);
  border-color: rgba(0, 113, 227, 0.15);
}
.kpi-tag {
  position: absolute;
  top: 10px;
  right: 12px;
  font-size: 10px;
  font-weight: 600;
  color: #0071e3;
  letter-spacing: 0.06em;
}
.kpi-label { display: block; font-size: 11px; color: var(--soft); margin-bottom: 6px; }
.kpi-value {
  display: block;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
}
.kpi-value small { font-size: 14px; font-weight: 600; }
.kpi-value.pos { color: #248a3d; }
.kpi-value.neg { color: #ff3b30; }
.kpi-delta, .kpi-foot { display: block; margin-top: 6px; font-size: 11px; color: var(--soft); }
.kpi-delta.up { color: #248a3d; }
.kpi-delta.down { color: #ff3b30; }

.kpi-matrix.compact {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-bottom: 10px;
}
.kpi-matrix.compact .kpi { padding: 10px 12px; }
.kpi-matrix.compact .kpi-value { font-size: 18px; }

/* 业绩趋势 */
.perf-trend {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 12px 14px 8px;
  margin-bottom: 10px;
}
.perf-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 10px;
}
.perf-head h2 { margin: 0; font-size: 15px; font-weight: 650; }
.perf-kpi-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.05);
}
.perf-kpi span { display: block; font-size: 11px; color: var(--soft); }
.perf-kpi strong {
  display: block;
  margin-top: 4px;
  font-size: 18px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.perf-kpi em {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  font-style: normal;
  color: var(--soft);
}
.perf-kpi em.up { color: #248a3d; }
.perf-kpi em.down { color: #ff3b30; }
.perf-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.preset-seg { flex-wrap: wrap; }
.custom-range {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}
.custom-range input {
  padding: 4px 8px;
  border-radius: 8px;
  border: 1px solid var(--line);
  font-size: 12px;
}
.perf-chart.loading { opacity: 0.55; }
.btn-sm { padding: 4px 10px; font-size: 11px; border-radius: 8px; }

/* 运营业绩 + 店铺 Top10 */
.operator-card {
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.operator-head {
  align-items: flex-start;
  flex-wrap: wrap;
}
.operator-head.board-head {
  margin-bottom: 12px;
}
.operator-head-main {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.operator-head-main h2 {
  margin: 0;
}
.operator-summary-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.op-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 999px;
  background: linear-gradient(180deg, #f7f9fc, #f1f4f9);
  border: 1px solid rgba(0, 0, 0, 0.05);
  font-size: 11px;
}
.op-chip em {
  font-style: normal;
  color: var(--soft);
}
.op-chip strong {
  font-size: 12px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  color: #1d1d1f;
}
.op-chip i {
  font-style: normal;
  color: var(--soft);
  font-size: 10px;
}
.operator-scroll {
  flex: 1;
  min-height: 0;
  max-height: min(440px, 54vh);
  overflow-y: auto;
  margin: 0 -2px;
  padding: 2px 2px 4px;
  scrollbar-width: thin;
  scrollbar-color: #c5cdd8 transparent;
}
.operator-scroll::-webkit-scrollbar {
  width: 6px;
}
.operator-scroll::-webkit-scrollbar-thumb {
  background: #c5cdd8;
  border-radius: 999px;
}
.operator-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.operator-tile {
  position: relative;
  padding: 12px 12px 10px;
  border-radius: 14px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.98), #fff),
    linear-gradient(135deg, rgba(0, 113, 227, 0.04), transparent 52%);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.8) inset;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.operator-tile:hover {
  border-color: rgba(0, 113, 227, 0.18);
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
}
.operator-tile.is-top {
  border-color: rgba(0, 113, 227, 0.14);
  background:
    linear-gradient(180deg, #fbfdff, #fff),
    linear-gradient(135deg, rgba(0, 113, 227, 0.07), transparent 55%);
}
.operator-tile-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.operator-identity {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.operator-avatar {
  width: 36px;
  height: 36px;
  border-radius: 11px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  font-size: 14px;
  font-weight: 700;
  flex-shrink: 0;
  box-shadow: 0 4px 12px rgba(15, 23, 42, 0.12);
}
.operator-meta {
  min-width: 0;
}
.operator-meta strong {
  display: block;
  font-size: 13px;
  font-weight: 650;
  line-height: 1.25;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.operator-shop-badge {
  display: inline-block;
  margin-top: 3px;
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(0, 113, 227, 0.08);
  color: #0071e3;
  font-size: 10px;
  font-weight: 600;
}
.operator-ring {
  width: 42px;
  height: 42px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.operator-ring-inner {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 9px;
  font-weight: 700;
  color: #1d1d1f;
  font-variant-numeric: tabular-nums;
  box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.04);
}
.operator-no-target {
  font-size: 10px;
  color: var(--soft);
  padding: 4px 8px;
  border-radius: 999px;
  background: #f5f5f7;
  white-space: nowrap;
}
.operator-kpis {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-bottom: 8px;
}
.operator-kpi {
  padding: 8px 9px;
  border-radius: 10px;
  background: rgba(0, 0, 0, 0.025);
  min-width: 0;
}
.operator-kpi em {
  display: block;
  font-style: normal;
  font-size: 10px;
  color: var(--soft);
  margin-bottom: 2px;
}
.operator-kpi strong {
  display: block;
  font-size: 13px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}
.operator-kpi .muted {
  display: block;
  margin-top: 2px;
  font-size: 10px;
}
.operator-progress {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.operator-prog-row {
  display: grid;
  grid-template-columns: 28px 1fr auto;
  gap: 8px;
  align-items: center;
  font-size: 10px;
  color: var(--soft);
}
.operator-prog-row b {
  font-size: 10px;
  font-weight: 650;
  color: #1d1d1f;
  font-variant-numeric: tabular-nums;
  min-width: 32px;
  text-align: right;
}
.operator-prog-track {
  height: 5px;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.06);
  overflow: hidden;
}
.operator-prog-track i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: #0071e3;
}
.operator-prog-track i.good { background: #34c759; }
.operator-prog-track i.mid { background: #ff9f0a; }
.operator-prog-track i.low { background: #ff6482; }
.operator-prog-track i.done { background: #248a3d; }
.operator-empty {
  padding: 28px 12px;
  text-align: center;
  font-size: 12px;
  border-radius: 12px;
  background: #f8f9fb;
  border: 1px dashed rgba(0, 0, 0, 0.08);
}

.rank-list-wrap {
  max-height: min(420px, 52vh);
  overflow-y: auto;
  margin: 0 -4px;
  padding: 0 4px;
  scrollbar-width: thin;
  scrollbar-color: #c5cdd8 transparent;
}
.rank-list-wrap::-webkit-scrollbar {
  width: 6px;
}
.rank-list-wrap::-webkit-scrollbar-thumb {
  background: #c5cdd8;
  border-radius: 999px;
}
.shop-top-list .rank-no.top { background: #0071e3; color: #fff; }
.shop-top-list li:nth-child(1) .rank-no.top { background: #ff3b30; }
.shop-top-list li:nth-child(2) .rank-no.top { background: #ff9f0a; }
.shop-top-list li:nth-child(3) .rank-no.top { background: #ffd60a; color: #1d1d1f; }
.shop-top-list .shop-top-item {
  align-items: flex-start;
  gap: 8px;
  padding: 10px 0;
}
.shop-top-metrics {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 4px 6px;
  flex-shrink: 0;
  min-width: 0;
}
.shop-top-metrics .stm {
  text-align: right;
  min-width: 0;
}
.shop-top-metrics .stm em {
  display: block;
  font-style: normal;
  font-size: 9px;
  color: var(--soft);
  line-height: 1.2;
  white-space: nowrap;
}
.shop-top-metrics .stm strong {
  display: block;
  font-size: 11px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  line-height: 1.25;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.empty-pad { padding: 16px 0; font-size: 12px; }
.tiny { font-size: 11px; }

/* Pillars */
.pillars {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.pillar {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 14px 16px;
}
.pillar header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}
.pillar h2 { margin: 0; font-size: 14px; font-weight: 600; }
.pillar header a { font-size: 12px; color: #0071e3; text-decoration: none; }
.pillar-stats { list-style: none; margin: 0; padding: 0; }
.pillar-stats li {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 0;
  font-size: 12px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}
.pillar-stats li:last-child { border-bottom: none; }
.pillar-stats span { color: var(--soft); }
.pillar-stats strong { font-variant-numeric: tabular-nums; }
.pillar-stats strong.warn { color: #ff9f0a; }
.pillar-stats strong.tiny { font-size: 11px; font-weight: 500; }
.pillar.supply { border-top: 3px solid #ff9f0a; }
.pillar.link { border-top: 3px solid #5856d6; }

/* Charts bento */
.bento-charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.chart-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 12px 14px 4px;
}
.chart-card.wide { grid-column: 1 / -1; }
.chart-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 4px;
}
.chart-head h3 { margin: 0; font-size: 14px; font-weight: 600; }
.chart-sub { display: block; font-size: 11px; color: var(--soft); margin-top: 2px; font-weight: 400; }
.chart-tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sort-label { font-size: 11px; color: var(--soft); }
.seg { display: flex; gap: 4px; }
.seg button {
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: #f5f5f7;
  font-size: 11px;
  cursor: pointer;
  color: var(--soft);
}
.seg button.on { background: #0071e3; border-color: #0071e3; color: #fff; }

/* Insight row */
.product-dim-section {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 12px 14px 10px;
  margin-bottom: 10px;
}
.product-dim-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.product-dim-head h2 {
  margin: 0 0 4px;
  font-size: 15px;
  font-weight: 650;
}
.product-dim-head p {
  margin: 0;
  font-size: 11px;
  line-height: 1.4;
}
.product-dim-tabs button {
  padding: 4px 12px;
  font-size: 12px;
}
.product-dim-tabs .tab-count {
  margin-left: 4px;
  font-size: 10px;
  font-style: normal;
  opacity: 0.65;
}
.product-dim-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.product-dim-filters .preset-seg {
  flex-wrap: wrap;
}
.product-dim-table-wrap {
  overflow: auto;
  max-height: 420px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 10px;
}
.product-dim-table-wrap.loading {
  opacity: 0.6;
}
.product-dim-table {
  width: 100%;
  min-width: 1280px;
  border-collapse: collapse;
  font-size: 12px;
}
.product-dim-table th,
.product-dim-table td {
  padding: 8px 10px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
  text-align: left;
  white-space: nowrap;
}
.product-dim-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: #f7f8fa;
  font-size: 11px;
  color: var(--soft);
  font-weight: 600;
}
.product-dim-table th.num,
.product-dim-table td.num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.product-dim-table td.pos { color: #248a3d; font-weight: 600; }
.product-dim-table td.neg { color: #ff3b30; font-weight: 600; }
.product-dim-table .empty-cell {
  text-align: center;
  color: var(--soft);
  padding: 24px;
}
.product-dim-table tr.total-row td {
  background: #f8f9fb;
  font-weight: 650;
  border-top: 1px solid rgba(0, 0, 0, 0.08);
}
.product-dim-table .sku-link {
  color: #0071e3;
  text-decoration: none;
}
.product-dim-table .sku-link:hover { text-decoration: underline; }
.product-dim-loading {
  padding: 24px;
  text-align: center;
  font-size: 13px;
}

.insight-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 10px;
  margin-bottom: 14px;
  width: 100%;
  min-width: 0;
}
.insight-row.compact-row {
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr);
  margin-bottom: 10px;
}
.supply-mini h3 { margin: 0 0 10px; font-size: 14px; font-weight: 600; }
.mini-stats { list-style: none; margin: 0 0 10px; padding: 0; }
.mini-stats li {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 0;
  font-size: 11px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}
.mini-stats li:last-child { border-bottom: none; }
.mini-stats span { color: var(--soft); }
.mini-stats strong.warn { color: #ff9f0a; }
.mini-links {
  display: flex;
  gap: 10px;
  margin-bottom: 8px;
}
.mini-links a { font-size: 12px; color: #0071e3; text-decoration: none; }
.compact-todos { margin-top: 4px; }
.compact-todos a { font-size: 11px; }
.block-more { display: block; margin-top: 8px; text-align: right; }

/* 风险雷达 */
.warn-radar {
  margin-bottom: 14px;
}
.warn-radar-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 12px;
  margin-bottom: 10px;
}
.warn-radar-head h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}
.warn-radar-head p { margin: 4px 0 0; font-size: 12px; }
.link-more { font-size: 13px; color: #0071e3; text-decoration: none; }
.warn-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.warn-panel {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 12px 12px 10px;
  display: flex;
  flex-direction: column;
  min-height: 360px;
}
.warn-panel header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}
.warn-panel h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  flex: 1;
}
.warn-count {
  font-size: 11px;
  color: var(--soft);
  padding: 2px 8px;
  border-radius: 999px;
  background: #f5f5f7;
}
.warn-pill {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.04em;
  padding: 3px 8px;
  border-radius: 999px;
}
.warn-pill.stock { background: #fff4e5; color: #9a6700; }
.warn-pill.surge { background: #ffecec; color: #b42318; }
.warn-pill.profit { background: #eef4ff; color: #175cd3; }
.warn-panel.stock { border-top: 3px solid #ff9f0a; }
.warn-panel.surge { border-top: 3px solid #ff6482; }
.warn-panel.profit { border-top: 3px solid #5856d6; }
.warn-links {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid rgba(0, 0, 0, 0.05);
}
.warn-links a {
  font-size: 10px;
  font-family: ui-monospace, monospace;
  color: #0071e3;
  text-decoration: none;
  padding: 2px 6px;
  border-radius: 6px;
  background: #f5f5f7;
}
.warn-hint { margin: 8px 0 0; font-size: 11px; }

.insight-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 14px 16px;
}
.insight-card h3 { margin: 0 0 12px; font-size: 14px; font-weight: 600; }
.alert-groups { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.rank-list { list-style: none; margin: 0; padding: 0; }
.rank-list li {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}
.rank-no {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: #f5f5f7;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
}
.rank-no.top { background: #0071e3; color: #fff; }
.rank-body { flex: 1; min-width: 0; }
.rank-body strong { display: block; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rank-body .mono { font-size: 10px; }
.rank-val { font-style: normal; font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; }
.health-dot {
  font-size: 10px;
  padding: 2px 6px;
  border-radius: 999px;
  background: #eef4ff;
  color: #175cd3;
}
.todo-list { list-style: none; margin: 0; padding: 0; }
.todo-list a {
  display: block;
  padding: 8px 10px;
  margin-bottom: 6px;
  border-radius: 10px;
  text-decoration: none;
  color: inherit;
  background: #f5f5f7;
  border: 1px solid rgba(0, 0, 0, 0.04);
}
.todo-list a.warn { background: #fff8eb; border-color: rgba(255, 159, 10, 0.3); }
.todo-list a.error { background: #fff0f0; border-color: rgba(255, 59, 48, 0.3); }
.todo-list strong { display: block; font-size: 12px; }
.todo-list .muted { display: block; font-size: 11px; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* Shop table */
.shop-panel {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 16px;
  overflow: hidden;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 16px 18px 0;
  flex-wrap: wrap;
}
.panel-head h2 { margin: 0; font-size: 16px; font-weight: 600; }
.panel-head p { margin: 4px 0 0; font-size: 12px; }
.panel-tools { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.field { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--soft); }
.field input, .field select {
  padding: 6px 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  font-size: 12px;
  background: #fff;
}
.count {
  padding: 4px 10px;
  border-radius: 999px;
  background: #f5f5f7;
  font-size: 11px;
  font-weight: 600;
}
.table-wrap { overflow-x: auto; padding: 8px 12px 0; }
.data-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.data-table th {
  text-align: left;
  padding: 10px;
  font-size: 11px;
  color: var(--soft);
  font-weight: 500;
  border-bottom: 1px solid var(--line);
  white-space: nowrap;
}
.data-table th.num { text-align: right; }
.data-table th.sortable { cursor: pointer; user-select: none; }
.data-table th.sortable:hover { color: #0071e3; }
.data-table td { padding: 10px; border-bottom: 1px solid rgba(0, 0, 0, 0.04); }
.data-table td.num { text-align: right; font-variant-numeric: tabular-nums; }
.data-table td.pos { color: #248a3d; }
.data-table td.neg { color: #ff3b30; }
.data-table td.empty { text-align: center; color: var(--soft); padding: 24px; }
.shop-name { font-weight: 500; }
.chip {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  background: #f5f5f7;
  font-size: 11px;
}
.muted { color: var(--soft); }
.mono { font-family: ui-monospace, monospace; }

.btn {
  padding: 8px 16px;
  border-radius: 999px;
  border: none;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.btn-primary { background: #0071e3; color: #fff; }
.btn:disabled { opacity: 0.6; cursor: not-allowed; }
.banner-err {
  padding: 10px 14px;
  margin-bottom: 12px;
  border-radius: 10px;
  background: #fff0f0;
  color: #b42318;
  font-size: 13px;
}
.loading-overlay {
  position: fixed;
  inset: 0;
  background: rgba(245, 245, 247, 0.7);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  z-index: 100;
  font-size: 14px;
  color: var(--soft);
}
.spinner {
  width: 32px;
  height: 32px;
  border: 3px solid rgba(0, 113, 227, 0.2);
  border-top-color: #0071e3;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }

/* 毛利明细抽屉 */
.drawer-mask {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.38);
  backdrop-filter: blur(2px);
  z-index: 200;
  display: flex;
  justify-content: flex-end;
}
.drawer {
  width: min(960px, 100%);
  height: 100%;
  background: #fff;
  box-shadow: -12px 0 40px rgba(0, 0, 0, 0.14);
  display: flex;
  flex-direction: column;
}
.drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--line);
  background: linear-gradient(180deg, #fbfbfd, #fff);
}
.drawer-head h2 { margin: 0 0 4px; font-size: 18px; }
.drawer-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: end;
  padding: 12px 18px;
  border-bottom: 1px solid var(--line);
  background: #fafafa;
}
.drawer-filters label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--soft);
}
.drawer-filters .filter-hint {
  font-size: 11px;
  line-height: 1.35;
  max-width: 220px;
}
.drawer-filters input,
.drawer-filters select {
  min-width: 140px;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fff;
  font-size: 13px;
}
.drawer-body { flex: 1; overflow: auto; }
.drawer-foot { border-top: 1px solid var(--line); padding: 10px 16px; }
.drawer-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.drawer-table th,
.drawer-table td {
  padding: 10px 14px;
  border-bottom: 1px solid var(--line);
  text-align: left;
  white-space: nowrap;
}
.drawer-table th {
  background: #f7f8fa;
  font-size: 12px;
  color: var(--soft);
  position: sticky;
  top: 0;
  z-index: 1;
}
.drawer-table th.num,
.drawer-table td.num { text-align: right; font-variant-numeric: tabular-nums; }
.drawer-table th.sortable { cursor: pointer; color: #1d1d1f; }
.drawer-table th.sortable:hover { color: #0071e3; }
.drawer-table td.pos { color: #248a3d; font-weight: 600; }
.drawer-table td.neg { color: #ff3b30; font-weight: 600; }
.drawer-table .empty { text-align: center; color: var(--soft); padding: 24px; }
.drawer-table tr.row-inactive td { color: #a1a1a6; }
.drawer-table tr.row-inactive td.num { opacity: 0.75; }
.drawer-filters .checkbox-inline {
  flex-direction: row;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #1d1d1f;
  white-space: nowrap;
}
.drawer-filters .checkbox-inline input { margin: 0; }
.drawer-err { color: #ff3b30; padding: 0 18px; margin: 8px 0 0; }
.drawer-pad { padding: 12px 18px; }
.btn-sm { padding: 6px 12px; font-size: 12px; border-radius: 8px; }

@media (max-width: 1680px) {
  .overview-board-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 1400px) {
  .perf-kpi-row.trend-kpi {
    display: flex;
    flex-wrap: nowrap;
    overflow-x: auto;
    scrollbar-width: thin;
    -webkit-overflow-scrolling: touch;
  }
  .perf-kpi-row.trend-kpi .perf-kpi {
    flex: 0 0 156px;
  }
}
@media (max-width: 1200px) {
  .overview-board-grid { grid-template-columns: minmax(0, 1fr); }
  .turn-grid { grid-template-columns: 1fr; }
  .operator-grid { grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); }
}
@media (max-width: 768px) {
  .inv-analytics-inner { grid-template-columns: minmax(0, 1fr); }
  .shop-top-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 640px) {
  .inv-wh-body { grid-template-columns: 1fr; }
  .lx-inv { grid-template-columns: 1fr; }
  .perf-kpi-row.compact-kpi { grid-template-columns: repeat(2, 1fr); }
  .perf-kpi-row.trend-kpi .perf-kpi { flex: 0 0 142px; }
  .today-hero-kpi { grid-template-columns: repeat(2, 1fr); }
  .thk-val { font-size: 17px; }
  .hero h1 { font-size: 20px; }
}
</style>
