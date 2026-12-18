<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import type { EChartsCoreOption } from 'echarts/core'
import DateRangePicker from '../../components/DateRangePicker.vue'
import PageHero from '../../components/PageHero.vue'
import Pagination from '../../components/Pagination.vue'
import EChart from '../../components/EChart.vue'
import {
  api,
  type SellingPriceAlertsData,
  type SellingPriceLinkRow,
  type SellingPriceRow,
  type SellingPriceShopRow,
  type SellingPriceSyncPayload,
} from '../../api/client'
import { toast } from '../../composables/toast'
import { useAuth } from '../../stores/auth'
import { shopChartAxisLabel } from '../../utils/shopLabel'
import { useShop } from '../../stores/shop'
import { clampMexicoDateRange, mexicoToday } from '../../time'

const { isSuperAdmin, isFinance } = useAuth()
const { shops, loadShops } = useShop()
const canEdit = computed(() => isSuperAdmin.value || isFinance.value)

const loading = ref(false)
const syncing = ref(false)
const exporting = ref(false)
const saving = ref(false)

const q = ref('')
const skusText = ref('')
const projectGroup = ref('')
const productTag = ref('')
const status = ref('')
const hasPrice = ref('1')
const hasLow = ref('')
const hasHigh = ref('')
const arrivalSoon = ref('')
const page = ref(1)
const pageSize = ref(30)
const total = ref(0)
const pricedTotal = ref(0)
const rows = ref<SellingPriceRow[]>([])
const dayKeys = ref<string[]>([])
const projectGroups = ref<string[]>([])
const productTags = ref<string[]>([])
const statuses = ref<string[]>([])
const syncInfo = ref<SellingPriceSyncPayload | null>(null)
const alerts = ref<SellingPriceAlertsData | null>(null)
const priceAlertOpen = ref(true)
const arrivalAlertOpen = ref(true)

const linkOpen = ref(false)
const linkSide = ref<'low' | 'high'>('low')
const linkSku = ref('')
const linkTitle = ref('')
const linkLoading = ref(false)
const linkRows = ref<SellingPriceLinkRow[]>([])
const linkNote = ref('')
const linkLimit = ref<number | null>(null)
const linkStart = ref(mexicoToday())
const linkEnd = ref(mexicoToday())
const linkMxToday = ref(mexicoToday())
const linkTotal = ref(0)
const linkGallery = ref<string[] | null>(null)

const shopsOpen = ref(false)
const shopsSku = ref('')
const shopsLoading = ref(false)
const shopsListed = ref<SellingPriceShopRow[]>([])
const shopsMissing = ref<SellingPriceShopRow[]>([])
const shopsTab = ref<'listed' | 'missing'>('listed')
const shopsMeta = ref({ listed: 0, missing: 0, reason: '' as string | undefined })

const editOpen = ref(false)
const editForm = reactive({
  local_sku: '',
  product_name: '',
  project_group: '',
  product_tag: '',
  spu: '',
  spu_name: '',
  selling_price_mxn: '' as string,
  image_url: '',
  cost_id: null as number | null,
})
const uploadingImage = ref(false)
const editImageInput = ref<HTMLInputElement | null>(null)

const previewOpen = ref(false)
const previewUrl = ref('')
const previewTitle = ref('')

const trendZoomOpen = ref(false)
const trendZoomSku = ref('')
const trendZoomDays = ref<Array<{ date: string; qty: number }>>([])
const trendZoomVals = ref<number[]>([])

const trendHoverOpen = ref(false)
const trendHoverSku = ref('')
const trendHoverDays = ref<Array<{ date: string; qty: number }>>([])
const trendHoverStyle = ref<Record<string, string>>({})
let trendHoverHideTimer: ReturnType<typeof setTimeout> | null = null

/** 浮窗/放大图共用：滑动选择最近 N 天（1～7，在已有 7 日数据上切片） */
const TREND_RANGE_MIN = 1
const TREND_RANGE_MAX = 7
const trendRangeDays = ref<number>(7)

const shopName = computed(() => {
  const map: Record<string, string> = {}
  for (const s of shops.value) {
    map[s.shop_id] = shopChartAxisLabel({
      shop_id: s.shop_id,
      shop_name: s.name,
    })
  }
  return map
})

const shopsView = computed(() =>
  shopsTab.value === 'listed' ? shopsListed.value : shopsMissing.value,
)

const priceSyncOk = computed(() => Boolean(syncInfo.value?.price?.last_ok))
const logisticsSyncOk = computed(() => Boolean(syncInfo.value?.logistics?.last_ok))

function fmtNum(n: number | null | undefined, digits = 2) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return '—'
  return Number(n).toLocaleString(undefined, { maximumFractionDigits: digits })
}

function fmtMoney(v: number | null | undefined, unit = 'MXN') {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return `${Number(v).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ${unit}`
}

function linkDiffText(row: SellingPriceLinkRow) {
  if (row.price_limit_status === '低于限价') return `−${fmtMoney(row.below_price_amount)}`
  if (row.price_limit_status === '高于限价') return `+${fmtMoney(row.above_price_amount)}`
  if (row.price_limit_status === '符合限价') return '0'
  return '—'
}

function linkDiffClass(row: SellingPriceLinkRow) {
  if (row.price_limit_status === '低于限价') return 'neg'
  if (row.price_limit_status === '高于限价') return 'pos'
  return 'muted'
}

function clampLinkRange() {
  linkMxToday.value = mexicoToday()
  const next = clampMexicoDateRange(linkStart.value, linkEnd.value)
  linkStart.value = next.start
  linkEnd.value = next.end
}

function syncHint(side: 'price' | 'logistics') {
  const s = syncInfo.value?.[side]
  if (!s) return '尚未同步'
  if (s.last_ok) {
    const stats = (s.last_stats || {}) as Record<string, unknown>
    if (side === 'logistics' && stats.unique_skus != null) {
      return `成功 · ${stats.unique_skus} 个SKU / ${stats.batch_rows ?? s.last_upserted} 批次行`
    }
    return `成功 · 写入 ${s.last_upserted}`
  }
  return s.last_error ? `失败：${s.last_error.slice(0, 80)}` : '尚未成功'
}

function fmtTime(iso: string | null | undefined) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 19).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function priceChangedAt(row: SellingPriceRow) {
  return row.price_changed_at || row.price_synced_at || null
}

function fmtDayHeader(iso: string) {
  const s = String(iso || '').slice(0, 10)
  if (s.length < 10) return s || '—'
  return `${s.slice(5, 7)}-${s.slice(8, 10)}`
}

function dailyQty(row: SellingPriceRow, day: string) {
  const hit = row.daily_sales_7d?.find((d) => d.date === day)
  if (hit) return Number(hit.qty) || 0
  return null
}

function trendSeries(row: SellingPriceRow): number[] {
  if (row.trend_7d?.length) return row.trend_7d.map((n) => Number(n) || 0)
  const keys = dayKeys.value.length
    ? [...dayKeys.value].reverse()
    : (row.daily_sales_7d || []).map((d) => d.date).reverse()
  if (!keys.length) return [0, 0, 0, 0, 0, 0, 0]
  return keys.map((k) => {
    const hit = row.daily_sales_7d?.find((d) => d.date === k)
    return Number(hit?.qty) || 0
  })
}

type SparkGeom = {
  line: string
  area: string
  dots: Array<{ x: number; y: number }>
  avgY: number | null
  w: number
  h: number
}

function sparkGeom(vals: number[] | undefined, w = 96, h = 36): SparkGeom {
  const arr = vals?.length ? vals : [0, 0, 0, 0, 0, 0, 0]
  const max = Math.max(...arr, 1)
  const padX = 4
  const padY = 4
  const usableW = w - padX * 2
  const usableH = h - padY * 2
  const step = arr.length > 1 ? usableW / (arr.length - 1) : 0
  const pts = arr.map((v, i) => {
    const x = padX + i * step
    const y = padY + usableH - (v / max) * usableH
    return { x, y, v }
  })
  const line = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
  const area = pts.length
    ? `M ${pts[0].x.toFixed(1)},${(h - padY).toFixed(1)} ` +
      pts.map((p) => `L ${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ') +
      ` L ${pts[pts.length - 1].x.toFixed(1)},${(h - padY).toFixed(1)} Z`
    : ''
  const avg = arr.reduce((a, b) => a + b, 0) / Math.max(arr.length, 1)
  const avgY = padY + usableH - (avg / max) * usableH
  return {
    line,
    area,
    dots: pts.map((p) => ({ x: p.x, y: p.y })),
    avgY: Number.isFinite(avgY) ? avgY : null,
    w,
    h,
  }
}

function sparkOf(row: SellingPriceRow, w = 96, h = 36) {
  return sparkGeom(trendSeries(row), w, h)
}

function rowTrendDays(row: SellingPriceRow) {
  const keys = dayKeys.value.length
    ? dayKeys.value
    : (row.daily_sales_7d || []).map((d) => d.date)
  return keys.map((d) => ({
    date: d,
    qty: dailyQty(row, d) ?? 0,
  }))
}

function openTrendZoom(row: SellingPriceRow) {
  trendHoverOpen.value = false
  trendZoomSku.value = row.local_sku
  trendZoomDays.value = rowTrendDays(row)
  trendZoomVals.value = trendSeries(row)
  trendZoomOpen.value = true
}

function buildTrendOption(
  daysIn: Array<{ date: string; qty: number }>,
  compact = false,
): EChartsCoreOption {
  const days = [...daysIn].sort((a, b) => a.date.localeCompare(b.date))
  const vals = days.map((d) => Number(d.qty) || 0)
  const dates = days.map((d) => d.date)
  const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0
  const title =
    dates.length >= 2 ? `${dates[0]} —— ${dates[dates.length - 1]}` : dates[0] || ''
  const yMax = Math.max(...vals, 1)
  const niceMax = Math.ceil(yMax / 10) * 10 || 10
  return {
    animationDuration: compact ? 120 : 280,
    title: {
      text: title,
      left: 'center',
      top: compact ? 2 : 6,
      textStyle: {
        fontSize: compact ? 11 : 13,
        color: '#64748b',
        fontWeight: 500,
      },
    },
    grid: {
      left: compact ? 36 : 44,
      right: compact ? 40 : 52,
      top: compact ? 32 : 44,
      bottom: compact ? 28 : 58,
      containLabel: false,
    },
    tooltip: {
      trigger: 'axis',
      valueFormatter: (v) => String(Math.round(Number(v) || 0)),
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: dates,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#cbd5e1' } },
      axisLabel: {
        color: '#64748b',
        fontSize: compact ? 10 : 11,
        formatter: (v: string) => String(v).slice(5),
      },
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: niceMax,
      splitNumber: compact ? 4 : 6,
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { type: 'dashed', color: '#e2e8f0' } },
      axisLabel: { color: '#94a3b8', fontSize: compact ? 10 : 11 },
    },
    dataZoom: compact
      ? []
      : [
          {
            type: 'slider',
            height: 18,
            bottom: 10,
            start: 0,
            end: 100,
            brushSelect: false,
            borderColor: '#93c5fd',
            fillerColor: 'rgba(59,130,246,0.28)',
            handleStyle: { color: '#3b82f6', borderColor: '#fff' },
            moveHandleStyle: { color: '#60a5fa' },
            dataBackground: {
              lineStyle: { color: '#93c5fd' },
              areaStyle: { color: 'rgba(147,197,253,0.35)' },
            },
            selectedDataBackground: {
              lineStyle: { color: '#2563eb' },
              areaStyle: { color: 'rgba(37,99,235,0.25)' },
            },
          },
        ],
    series: [
      {
        type: 'line',
        name: '销量',
        smooth: 0.35,
        data: vals,
        symbol: 'circle',
        symbolSize: compact ? 7 : 9,
        showSymbol: true,
        itemStyle: { color: '#3b82f6', borderColor: '#fff', borderWidth: 2 },
        lineStyle: { width: compact ? 2.2 : 2.6, color: '#3b82f6' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(59,130,246,0.38)' },
              { offset: 1, color: 'rgba(59,130,246,0.03)' },
            ],
          },
        },
        label: {
          show: true,
          position: 'top',
          distance: compact ? 4 : 6,
          color: '#2563eb',
          fontWeight: 650,
          fontSize: compact ? 11 : 12,
          formatter: (p: { value?: number | string }) =>
            String(Math.round(Number(p.value) || 0)),
        },
        markLine: {
          silent: true,
          symbol: 'none',
          precision: 1,
          label: {
            position: 'end',
            distance: 4,
            color: '#16a34a',
            fontWeight: 650,
            fontSize: compact ? 11 : 12,
            formatter: () => avg.toFixed(1),
          },
          lineStyle: { type: 'dashed', color: '#22c55e', width: 1.6 },
          data: [{ yAxis: Number(avg.toFixed(2)) }],
        },
      },
    ],
  }
}

function sliceRecentTrendDays(
  days: Array<{ date: string; qty: number }>,
  n: number,
) {
  const sorted = [...days].sort((a, b) => a.date.localeCompare(b.date))
  const take = Math.max(1, Math.min(Math.floor(n) || 7, sorted.length || 7))
  return sorted.slice(-take)
}

const trendZoomOption = computed(() =>
  buildTrendOption(sliceRecentTrendDays(trendZoomDays.value, trendRangeDays.value), false),
)

const trendHoverOption = computed(() =>
  buildTrendOption(
    sliceRecentTrendDays(trendHoverDays.value, trendRangeDays.value),
    true,
  ),
)

function setTrendRange(n: number | string) {
  const v = Math.round(Number(n) || TREND_RANGE_MAX)
  trendRangeDays.value = Math.min(
    TREND_RANGE_MAX,
    Math.max(TREND_RANGE_MIN, v),
  )
  cancelHideTrendHover()
}

function showTrendHover(row: SellingPriceRow, ev: MouseEvent) {
  if (trendZoomOpen.value) return
  if (trendHoverHideTimer) {
    clearTimeout(trendHoverHideTimer)
    trendHoverHideTimer = null
  }
  const el = ev.currentTarget as HTMLElement | null
  const rect = el?.getBoundingClientRect()
  if (!rect) return
  const popW = 480
  const popH = 320
  let left = rect.left + rect.width / 2 - popW / 2
  left = Math.max(8, Math.min(left, window.innerWidth - popW - 8))
  let top = rect.top - popH - 10
  if (top < 8) top = rect.bottom + 10
  trendHoverSku.value = row.local_sku
  trendHoverDays.value = rowTrendDays(row)
  trendHoverStyle.value = {
    left: `${left}px`,
    top: `${top}px`,
    width: `${popW}px`,
  }
  trendHoverOpen.value = true
}

function scheduleHideTrendHover() {
  if (trendHoverHideTimer) clearTimeout(trendHoverHideTimer)
  trendHoverHideTimer = setTimeout(() => {
    trendHoverOpen.value = false
    trendHoverHideTimer = null
  }, 180)
}

function cancelHideTrendHover() {
  if (trendHoverHideTimer) {
    clearTimeout(trendHoverHideTimer)
    trendHoverHideTimer = null
  }
}

function onImgError(ev: Event) {
  const el = ev.target as HTMLImageElement
  el.style.display = 'none'
  const fallback = el.nextElementSibling as HTMLElement | null
  if (fallback) fallback.style.display = 'flex'
}

async function loadAlerts() {
  try {
    alerts.value = await api.sellingPriceAlerts()
  } catch {
    alerts.value = null
  }
}

let loadSeq = 0

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const data = await api.sellingPriceList({
      q: q.value.trim() || undefined,
      skus: skusText.value.trim() || undefined,
      project_group: projectGroup.value || undefined,
      product_tag: productTag.value || undefined,
      status: status.value || undefined,
      has_price: hasPrice.value || undefined,
      has_low: hasLow.value || undefined,
      has_high: hasHigh.value || undefined,
      arrival_soon: arrivalSoon.value || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    if (seq !== loadSeq) return
    rows.value = data.items || []
    dayKeys.value = data.day_keys?.length
      ? data.day_keys
      : (data.items?.[0]?.daily_sales_7d || []).map((d) => d.date)
    total.value = data.total || 0
    pricedTotal.value = data.priced_total ?? 0
    projectGroups.value = data.filter_options?.project_groups || []
    productTags.value = data.filter_options?.product_tags || []
    statuses.value = data.filter_options?.statuses || []
    syncInfo.value = data.sync || null
  } catch (e) {
    if (seq !== loadSeq) return
    toast.err(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function search() {
  // page 变化会触发 watch→load；已在第 1 页则直接 load，避免重复请求
  if (page.value !== 1) {
    page.value = 1
  } else {
    void load()
  }
}

function resetFilters() {
  q.value = ''
  skusText.value = ''
  projectGroup.value = ''
  productTag.value = ''
  status.value = ''
  hasPrice.value = '1'
  hasLow.value = ''
  hasHigh.value = ''
  arrivalSoon.value = ''
  if (page.value !== 1) {
    page.value = 1
  } else {
    void load()
  }
}

async function doSync(which: 'all' | 'price' | 'logistics' = 'all') {
  if (!canEdit.value) return
  syncing.value = true
  try {
    const r = await api.sellingPriceSync(which)
    if (r.ok) {
      toast.ok('飞书同步完成')
    } else {
      const pe = (r.price as { error?: string } | null | undefined)?.error
      const le = (r.logistics as { error?: string } | null | undefined)?.error
      toast.err(pe || le || '同步未完全成功（可改用 CSV 上传）')
    }
    await Promise.all([load(), loadAlerts()])
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '同步失败')
  } finally {
    syncing.value = false
  }
}

async function onUpload(ev: Event, kind: 'price' | 'logistics') {
  if (!canEdit.value) return
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  syncing.value = true
  try {
    const r = await api.sellingPriceUpload(file, kind)
    const stats = r as { upserted?: number; unique_skus?: number; batch_rows?: number }
    if (kind === 'logistics' && stats.unique_skus != null) {
      toast.ok(`Excel 已导入（物流）：${stats.unique_skus} 个SKU / ${stats.batch_rows ?? stats.upserted} 批次`)
    } else {
      toast.ok(`Excel 已导入（${kind}），写入 ${stats.upserted ?? '—'}`)
    }
    await Promise.all([load(), loadAlerts()])
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '上传失败')
  } finally {
    syncing.value = false
  }
}

async function doExport() {
  exporting.value = true
  try {
    const data = await api.sellingPriceExport({
      q: q.value.trim() || undefined,
      skus: skusText.value.trim() || undefined,
      project_group: projectGroup.value || undefined,
      product_tag: productTag.value || undefined,
      status: status.value || undefined,
      has_price: hasPrice.value || undefined,
      has_low: hasLow.value || undefined,
      has_high: hasHigh.value || undefined,
      arrival_soon: arrivalSoon.value || undefined,
    })
    const blob = new Blob([data.csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = data.filename || 'selling_price_export.csv'
    a.click()
    URL.revokeObjectURL(url)
    toast.ok('已导出 CSV')
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导出失败')
  } finally {
    exporting.value = false
  }
}

async function loadLinkOrders() {
  if (!linkSku.value) return
  clampLinkRange()
  linkLoading.value = true
  linkNote.value = ''
  try {
    const data = await api.sellingPriceLinks(linkSku.value, linkSide.value, {
      start: linkStart.value,
      end: linkEnd.value,
      page: 1,
      page_size: 100,
    })
    linkRows.value = data.items || data.orders || data.links || []
    linkNote.value = data.note || ''
    linkLimit.value = data.limit_price_mxn
    linkTotal.value = data.total ?? linkRows.value.length
    if (data.start) linkStart.value = data.start
    if (data.end) linkEnd.value = data.end
  } catch (e) {
    linkRows.value = []
    linkTotal.value = 0
    linkNote.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    linkLoading.value = false
  }
}

function openLinks(row: SellingPriceRow, side: 'low' | 'high') {
  linkOpen.value = true
  linkSide.value = side
  linkSku.value = row.local_sku
  linkTitle.value = row.product_name || row.local_sku
  linkLimit.value = row.selling_price_mxn
  const today = mexicoToday()
  linkStart.value = today
  linkEnd.value = today
  linkMxToday.value = today
  linkRows.value = []
  linkTotal.value = side === 'low' ? Number(row.low_count || 0) : Number(row.high_count || 0)
  linkNote.value = ''
  linkLoading.value = true
  // 先打开弹窗再拉数，避免点击卡住
  void loadLinkOrders()
}

function openLinkGallery(imgs: string[] | undefined) {
  if (!imgs?.length) return
  linkGallery.value = imgs
}

async function openShops(row: SellingPriceRow) {
  shopsOpen.value = true
  shopsSku.value = row.local_sku
  shopsLoading.value = true
  shopsListed.value = []
  shopsMissing.value = []
  shopsTab.value = 'listed'
  try {
    const data = await api.sellingPriceShops(row.local_sku)
    shopsListed.value = data.listed_shops || []
    shopsMissing.value = data.missing_shops || []
    shopsMeta.value = {
      listed: data.listed_shop_count ?? shopsListed.value.length,
      missing: data.missing_shop_count ?? shopsMissing.value.length,
      reason: data.reason,
    }
    if (!shopsListed.value.length && shopsMissing.value.length) {
      shopsTab.value = 'missing'
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载失败')
  } finally {
    shopsLoading.value = false
  }
}

function openEdit(row: SellingPriceRow) {
  if (!canEdit.value) return
  editForm.local_sku = row.local_sku
  editForm.product_name = row.product_name || ''
  editForm.project_group = row.project_group || ''
  editForm.product_tag = row.product_tag || ''
  editForm.spu = row.spu || ''
  editForm.spu_name = row.spu_name || ''
  editForm.selling_price_mxn =
    row.selling_price_mxn == null ? '' : String(row.selling_price_mxn)
  editForm.image_url = row.image_url || ''
  editForm.cost_id = row.cost_id ?? null
  editOpen.value = true
}

function openPreview(url: string | undefined | null, title = '') {
  if (!url) return
  previewUrl.value = url
  previewTitle.value = title || ''
  previewOpen.value = true
}

async function onEditImageChange(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || !editForm.local_sku) return
  uploadingImage.value = true
  try {
    const data = await api.sellingPriceUploadImage(editForm.local_sku, file)
    editForm.image_url = `${data.image_url}?t=${Date.now()}`
    editForm.cost_id = data.cost_id
    toast.ok(`图片已上传 · ${editForm.local_sku}`)
    // 同步刷新列表缩略图
    const hit = rows.value.find((r) => r.local_sku === editForm.local_sku)
    if (hit) {
      hit.image_url = editForm.image_url
      hit.cost_id = data.cost_id
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '上传图片失败')
  } finally {
    uploadingImage.value = false
  }
}

async function saveEdit() {
  if (!canEdit.value || !editForm.local_sku) return
  saving.value = true
  try {
    const priceRaw = editForm.selling_price_mxn.trim()
    await api.sellingPriceUpdate({
      local_sku: editForm.local_sku,
      product_name: editForm.product_name,
      project_group: editForm.project_group,
      product_tag: editForm.product_tag,
      spu: editForm.spu,
      spu_name: editForm.spu_name,
      selling_price_mxn: priceRaw === '' ? null : Number(priceRaw),
    })
    toast.ok(`已保存 ${editForm.local_sku}`)
    editOpen.value = false
    await load()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

function applyAlertSkus(skus: string[]) {
  skusText.value = [...new Set(skus.filter(Boolean))].join('\n')
  hasPrice.value = ''
  page.value = 1
  void load()
}

function alertTag(a: {
  product_tag?: string
  project_group?: string
  product_status?: string
  product_name?: string
}) {
  return a.product_tag || a.project_group || a.product_status || a.product_name || ''
}

function alertSideLabel(a: {
  updated_by?: string
  source?: string
  product_status?: string
  project_group?: string
}) {
  if (a.updated_by && a.updated_by !== 'system' && a.updated_by !== 'feishu') {
    return a.updated_by
  }
  if (a.source === 'portal') return '门户改价'
  if (a.source === 'upload') return '上传'
  if (a.source === 'feishu') return '飞书同步'
  return a.product_status || a.project_group || '限价'
}

function arrivalSideTag(a: {
  product_tag?: string
  product_status?: string
  project_group?: string
}) {
  return a.product_tag || a.product_status || a.project_group || '到货'
}

watch([page, pageSize], () => {
  void load()
})

onMounted(async () => {
  await loadShops()
  await Promise.all([load(), loadAlerts()])
})
</script>

<template>
  <div class="page">
    <PageHero
      eyebrow="TikTok · 经营概览"
      title="限价管理"
      accent="amber"
      description="飞书限价为基准，对齐库存、日销与链接高低价。预计到货 = 起飞/开船 + 2 个月。"
    >
      <template #extra>
        <div class="hero-stats">
          <div class="stat">
            <span class="stat-k">有限价 SKU</span>
            <strong>{{ pricedTotal.toLocaleString() }}</strong>
          </div>
          <div class="stat">
            <span class="stat-k">当前筛选</span>
            <strong>{{ total.toLocaleString() }}</strong>
          </div>
          <div class="stat" :class="priceSyncOk ? 'ok' : 'warn'">
            <span class="stat-k">定价表</span>
            <strong>{{ priceSyncOk ? '已同步' : '待同步' }}</strong>
          </div>
          <div class="stat" :class="logisticsSyncOk ? 'ok' : 'warn'">
            <span class="stat-k">物流表</span>
            <strong>{{ logisticsSyncOk ? '已同步' : '待同步' }}</strong>
          </div>
        </div>
      </template>
      <template #actions>
        <button type="button" class="btn btn-ghost" :disabled="loading || exporting" @click="doExport">
          {{ exporting ? '导出中…' : '导出' }}
        </button>
        <button
          v-if="canEdit"
          type="button"
          class="btn btn-primary"
          :disabled="loading || syncing"
          @click="doSync('all')"
        >
          {{ syncing ? '同步中…' : '同步飞书' }}
        </button>
      </template>
    </PageHero>


    <section class="toolbar panel">
      <div class="sync-pair">
        <div class="sync-card">
          <div class="sync-top">
            <span class="dot" :class="priceSyncOk ? 'on' : ''" />
            <strong>定价表</strong>
          </div>
          <p>{{ syncHint('price') }}</p>
        </div>
        <div class="sync-card">
          <div class="sync-top">
            <span class="dot" :class="logisticsSyncOk ? 'on' : ''" />
            <strong>物流表</strong>
          </div>
          <p>{{ syncHint('logistics') }}</p>
        </div>
      </div>
      <div v-if="canEdit" class="upload-row">
        <label class="upload-btn">
          上传定价 Excel
          <input
            type="file"
            accept=".xlsx,.xlsm,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            hidden
            @change="onUpload($event, 'price')"
          />
        </label>
        <label class="upload-btn">
          上传物流 Excel
          <input
            type="file"
            accept=".xlsx,.xlsm,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            hidden
            @change="onUpload($event, 'logistics')"
          />
        </label>
      </div>
    </section>

    <section
      v-if="alerts"
      class="alert-boards"
    >
      <div v-if="alerts.price_update_alerts?.length" class="alert-board price">
        <div class="alert-board-head">
          <div class="alert-board-title">
            <strong>近 {{ alerts.price_update_alert_days }} 天限价更新</strong>
            <span class="sku-fire" aria-label="限价更新 SKU 数量">
              <span class="sku-fire-glow" aria-hidden="true" />
              <svg class="fire" viewBox="0 0 24 24" aria-hidden="true">
                <defs>
                  <linearGradient id="flameGradPrice" x1="0%" y1="100%" x2="100%" y2="0%">
                    <stop offset="0%" stop-color="#fff7ed" />
                    <stop offset="35%" stop-color="#fde68a" />
                    <stop offset="70%" stop-color="#fb923c" />
                    <stop offset="100%" stop-color="#ef4444" />
                  </linearGradient>
                </defs>
                <path
                  fill="url(#flameGradPrice)"
                  d="M12 2c1.4 3.2-.3 5.2-1.8 6.8C8.4 10.5 7 12.2 7 15a5 5 0 0 0 10 0c0-2.3-1-4.1-2.1-5.6-.7-1-1.4-1.9-1.4-3.2C13.5 4.5 12.8 3.1 12 2zm0 18a3 3 0 0 1-3-3c0-1.4.7-2.5 1.6-3.6.4-.5.8-1 1.1-1.6.3.6.7 1.1 1.1 1.6C13.7 14.5 14.4 15.6 14.4 17a3 3 0 0 1-2.4 3z"
                />
              </svg>
              <span class="sku-fire-text">
                <em>{{ alerts.price_update_sku_count ?? alerts.price_update_alerts.length }}</em>
                个 SKU
              </span>
            </span>
          </div>
          <div class="alert-board-actions">
            <button
              type="button"
              class="btn-batch"
              @click="applyAlertSkus(alerts.price_update_alerts.map((x) => x.local_sku))"
            >
              批量查询这些 SKU
            </button>
            <button type="button" class="btn-collapse" @click="priceAlertOpen = !priceAlertOpen">
              {{ priceAlertOpen ? '收起' : '展开' }}
            </button>
          </div>
        </div>
        <div v-show="priceAlertOpen" class="alert-card-grid">
          <button
            v-for="a in alerts.price_update_alerts"
            :key="'p-' + a.local_sku + String(a.changed_at || a.synced_at)"
            type="button"
            class="alert-card"
            @click="applyAlertSkus([a.local_sku])"
          >
            <div class="alert-thumb">
              <img v-if="a.image_url" :src="a.image_url" alt="" loading="lazy" @error="onImgError" />
              <div class="alert-thumb-fallback" :style="a.image_url ? 'display:none' : undefined">SKU</div>
            </div>
            <div class="alert-card-main">
              <div class="alert-card-top">
                <span class="alert-sku">{{ a.local_sku }}</span>
                <span class="alert-price">{{ fmtNum(a.selling_price_mxn) }} MXN</span>
              </div>
              <div class="alert-card-sub">
                <span>{{ fmtTime(a.changed_at || a.price_changed_at || a.synced_at) }}</span>
                <span v-if="alertTag(a)" class="dot-sep">{{ alertTag(a) }}</span>
              </div>
            </div>
            <div class="alert-card-side price-side">{{ alertSideLabel(a) }}</div>
          </button>
        </div>
      </div>

      <div v-else class="alert-board price">
        <div class="alert-board-head">
          <div class="alert-board-title">
            <strong>近 {{ alerts.price_update_alert_days }} 天限价更新</strong>
            <span class="muted">暂无变动（飞书物流表和限价表每天晚上 12 点同步一次，也可点「同步飞书」手动同步）</span>
          </div>
        </div>
      </div>

      <div v-if="alerts.arrival_alerts?.length" class="alert-board arrival">
        <div class="alert-board-head">
          <div class="alert-board-title">
            <strong>近 {{ alerts.arrival_alert_days }} 天到货提醒</strong>
            <span class="sku-fire" aria-label="到货提醒 SKU 数量">
              <span class="sku-fire-glow" aria-hidden="true" />
              <svg class="fire" viewBox="0 0 24 24" aria-hidden="true">
                <defs>
                  <linearGradient id="flameGradArrival" x1="0%" y1="100%" x2="100%" y2="0%">
                    <stop offset="0%" stop-color="#fff7ed" />
                    <stop offset="35%" stop-color="#fde68a" />
                    <stop offset="70%" stop-color="#fb923c" />
                    <stop offset="100%" stop-color="#ef4444" />
                  </linearGradient>
                </defs>
                <path
                  fill="url(#flameGradArrival)"
                  d="M12 2c1.4 3.2-.3 5.2-1.8 6.8C8.4 10.5 7 12.2 7 15a5 5 0 0 0 10 0c0-2.3-1-4.1-2.1-5.6-.7-1-1.4-1.9-1.4-3.2C13.5 4.5 12.8 3.1 12 2zm0 18a3 3 0 0 1-3-3c0-1.4.7-2.5 1.6-3.6.4-.5.8-1 1.1-1.6.3.6.7 1.1 1.1 1.6C13.7 14.5 14.4 15.6 14.4 17a3 3 0 0 1-2.4 3z"
                />
              </svg>
              <span class="sku-fire-text">
                <em>{{ alerts.arrival_sku_count ?? alerts.arrival_alerts.length }}</em>
                个 SKU
              </span>
            </span>
          </div>
          <div class="alert-board-actions">
            <button
              type="button"
              class="btn-batch"
              @click="applyAlertSkus(alerts.arrival_alerts.map((x) => x.local_sku))"
            >
              批量查询这些 SKU
            </button>
            <button type="button" class="btn-collapse" @click="arrivalAlertOpen = !arrivalAlertOpen">
              {{ arrivalAlertOpen ? '收起' : '展开' }}
            </button>
          </div>
        </div>
        <div v-show="arrivalAlertOpen" class="alert-card-grid">
          <button
            v-for="a in alerts.arrival_alerts"
            :key="'a-' + a.local_sku + String(a.eta_at)"
            type="button"
            class="alert-card"
            @click="applyAlertSkus([a.local_sku])"
          >
            <div class="alert-thumb">
              <img v-if="a.image_url" :src="a.image_url" alt="" loading="lazy" @error="onImgError" />
              <div class="alert-thumb-fallback" :style="a.image_url ? 'display:none' : undefined">SKU</div>
            </div>
            <div class="alert-card-main">
              <div class="alert-card-top">
                <span class="alert-sku">{{ a.local_sku }}</span>
                <span class="alert-qty">到货 {{ fmtNum(a.qty, 0) }}</span>
              </div>
              <div class="alert-card-sub">
                <span>{{ a.eta_at || '—' }}</span>
                <span v-if="(a.batch_count || 0) > 1" class="dot-sep">{{ a.batch_count }} 批次</span>
                <span v-if="alertTag(a)" class="dot-sep">{{ alertTag(a) }}</span>
              </div>
            </div>
            <div class="alert-card-side arrival-side" :class="{ newish: arrivalSideTag(a).includes('新') }">
              {{ arrivalSideTag(a) }}
            </div>
          </button>
        </div>
      </div>
    </section>

    <section class="filters panel">
      <label class="field">
        <span>模糊搜索</span>
        <input v-model="q" type="text" placeholder="SKU / 名称" @keyup.enter="search" />
      </label>
      <label class="field grow">
        <span>批量 SKU</span>
        <textarea v-model="skusText" rows="2" placeholder="多行或逗号分隔" />
      </label>
      <label class="field">
        <span>项目组</span>
        <select v-model="projectGroup">
          <option value="">全部</option>
          <option v-for="g in projectGroups" :key="g" :value="g">{{ g }}</option>
        </select>
      </label>
      <label class="field">
        <span>产品标签</span>
        <select v-model="productTag">
          <option value="">全部</option>
          <option v-for="t in productTags" :key="t" :value="t">{{ t }}</option>
        </select>
      </label>
      <label class="field">
        <span>状态</span>
        <select v-model="status">
          <option value="">全部</option>
          <option v-for="s in statuses" :key="s" :value="s">{{ s }}</option>
        </select>
      </label>
      <label class="field">
        <span>有限价</span>
        <select v-model="hasPrice">
          <option value="">全部</option>
          <option value="1">仅有限价</option>
          <option value="0">无限价</option>
        </select>
      </label>
      <label class="field">
        <span>低于限价订单</span>
        <select v-model="hasLow">
          <option value="">全部</option>
          <option value="1">有低价</option>
        </select>
      </label>
      <label class="field">
        <span>高于限价订单</span>
        <select v-model="hasHigh">
          <option value="">全部</option>
          <option value="1">有高价</option>
        </select>
      </label>
      <label class="field">
        <span>近期到货</span>
        <select v-model="arrivalSoon">
          <option value="">全部</option>
          <option value="1">是</option>
        </select>
      </label>
      <div class="filter-actions">
        <button type="button" class="btn btn-primary" :disabled="loading" @click="search">查询</button>
        <button type="button" class="btn" :disabled="loading" @click="resetFilters">重置</button>
      </div>
    </section>

    <section class="table-wrap panel" :class="{ 'is-loading': loading }">
      <div class="table-meta">
        <div>
          共 <strong>{{ total }}</strong> 条
          <span class="muted"> · 默认「仅有限价」；固定列：图 / SKU / 操作</span>
        </div>
        <span v-if="loading" class="pulse">加载中…</span>
      </div>
      <div class="table-scroll" :aria-busy="loading">
        <div v-if="loading" class="table-loading-overlay" role="status">
          <div class="table-loading-card">
            <span class="table-loading-spinner" aria-hidden="true" />
            <span>加载中…</span>
          </div>
        </div>
        <table class="wide-table">
          <thead>
            <tr>
              <th class="sticky c-img">图</th>
              <th class="sticky c-sku">SKU</th>
              <th class="sticky c-ops">操作</th>
              <th>名称</th>
              <th>项目组</th>
              <th>标签</th>
              <th>状态</th>
              <th>可用</th>
              <th>锁定/破损</th>
              <th>超库龄</th>
              <th>昨销</th>
              <th>7日销</th>
              <th>14日销</th>
              <th>预测7日</th>
              <th>可卖天</th>
              <th>销量标签</th>
              <th>批次</th>
              <th>起飞/开船</th>
              <th>预计到货</th>
              <th>14日到货</th>
              <th>在途件数</th>
              <th>销售限价</th>
              <th>限价更新时间</th>
              <th title="按订单信息页限价口径，默认当天">订单限价</th>
              <th>上架</th>
              <th class="th-trend">7日趋势</th>
              <th v-for="d in dayKeys" :key="'dh-' + d" class="th-day">{{ fmtDayHeader(d) }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!rows.length && !loading">
              <td :colspan="26 + Math.max(dayKeys.length, 7)" class="empty">
                暂无数据。请先点「同步飞书」导入定价表，或把「有限价」改为全部。
              </td>
            </tr>
            <tr v-for="r in rows" :key="r.local_sku">
              <td class="sticky c-img">
                <button
                  type="button"
                  class="thumb-wrap"
                  :disabled="!r.image_url"
                  :title="r.image_url ? '点击放大' : ''"
                  @click="openPreview(r.image_url, r.local_sku)"
                >
                  <img
                    v-if="r.image_url"
                    class="thumb"
                    :src="r.image_url"
                    alt=""
                    loading="lazy"
                    @error="onImgError"
                  />
                  <div class="thumb empty-thumb" :style="r.image_url ? 'display:none' : undefined">
                    SKU
                  </div>
                </button>
              </td>
              <td class="sticky c-sku">
                <span class="sku-pill">{{ r.local_sku }}</span>
                <div v-if="r.tk_sku && r.tk_sku !== r.local_sku" class="sub">TK {{ r.tk_sku }}</div>
              </td>
              <td class="sticky c-ops">
                <div class="ops">
                  <button
                    v-if="canEdit"
                    type="button"
                    class="btn-mini edit"
                    @click="openEdit(r)"
                  >
                    编辑
                  </button>
                  <button type="button" class="btn-mini shops" @click="openShops(r)">店铺</button>
                </div>
              </td>
              <td class="name-cell">{{ r.product_name || '—' }}</td>
              <td>{{ r.project_group || '—' }}</td>
              <td>{{ r.product_tag || '—' }}</td>
              <td>
                <span v-if="r.status" class="pill">{{ r.status }}</span>
                <template v-else>—</template>
              </td>
              <td class="num">
                <span v-if="r.avail != null" class="metric-pill avail">{{ fmtNum(r.avail, 0) }}</span>
                <span v-else class="muted">—</span>
              </td>
              <td class="num">{{ fmtNum(r.lock_qty, 0) }} / {{ fmtNum(r.broken, 0) }}</td>
              <td class="num">{{ fmtNum(r.over_age_qty, 0) }}</td>
              <td class="num">{{ fmtNum(r.sold_yesterday, 1) }}</td>
              <td class="num">{{ fmtNum(r.sold_7d, 1) }}</td>
              <td class="num">{{ fmtNum(r.sold_14d, 1) }}</td>
              <td class="num">{{ fmtNum(r.forecast_7d, 1) }}</td>
              <td class="num">
                <span v-if="r.days_left != null" class="metric-pill days">{{
                  fmtNum(r.days_left, 1)
                }}</span>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <span v-if="r.sales_tag" class="pill sales">{{ r.sales_tag }}</span>
                <template v-else>—</template>
              </td>
              <td class="num">
                <template v-if="r.batch_count">
                  {{ r.open_batch_count || 0 }}/{{ r.batch_count }}
                  <div class="sub">在途批</div>
                </template>
                <template v-else>—</template>
              </td>
              <td>
                {{ r.depart_at || '—' }}
                <div v-if="r.next_batch_qty" class="sub">下一批 {{ fmtNum(r.next_batch_qty, 0) }}</div>
              </td>
              <td>
                {{ r.eta_at || '—' }}
                <span v-if="r.eta_is_default && r.eta_at" class="pill soft">+月</span>
              </td>
              <td class="num">{{ fmtNum(r.arrival_14d_qty, 0) }}</td>
              <td class="num">{{ fmtNum(r.logistics_in_transit_qty ?? r.in_transit_qty, 0) }}</td>
              <td class="price-cell">
                <span v-if="r.selling_price_mxn != null" class="price-pill limit">
                  <strong>{{ fmtNum(r.selling_price_mxn) }}</strong>
                  <span class="unit">MXN</span>
                </span>
                <span v-else class="muted">—</span>
              </td>
              <td class="time-cell">{{ fmtTime(priceChangedAt(r)) }}</td>
              <td class="actions">
                <button
                  type="button"
                  class="btn-mini low"
                  :disabled="!r.low_count"
                  @click="openLinks(r, 'low')"
                >
                  低 {{ r.low_count || 0 }}
                </button>
                <button
                  type="button"
                  class="btn-mini high"
                  :disabled="!r.high_count"
                  @click="openLinks(r, 'high')"
                >
                  高 {{ r.high_count || 0 }}
                </button>
              </td>
              <td>
                <button type="button" class="linkish" @click="openShops(r)">
                  {{ r.listing_count || 0 }}
                </button>
              </td>
              <td class="trend-cell">
                <button
                  v-for="g in [sparkOf(r)]"
                  :key="'sp-' + r.local_sku"
                  type="button"
                  class="spark-btn"
                  title="悬停预览 · 点击放大"
                  @mouseenter="showTrendHover(r, $event)"
                  @mouseleave="scheduleHideTrendHover"
                  @click="openTrendZoom(r)"
                >
                  <svg class="spark" :viewBox="`0 0 ${g.w} ${g.h}`" aria-hidden="true">
                    <defs>
                      <linearGradient :id="'sg-' + r.local_sku" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stop-color="#3b82f6" stop-opacity="0.35" />
                        <stop offset="100%" stop-color="#3b82f6" stop-opacity="0.02" />
                      </linearGradient>
                    </defs>
                    <path :d="g.area" :fill="`url(#sg-${r.local_sku})`" />
                    <line
                      v-if="g.avgY != null"
                      :x1="4"
                      :x2="g.w - 4"
                      :y1="g.avgY"
                      :y2="g.avgY"
                      stroke="#22c55e"
                      stroke-width="1"
                      stroke-dasharray="3 2"
                      opacity="0.85"
                    />
                    <polyline
                      fill="none"
                      stroke="#2563eb"
                      stroke-width="1.8"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      :points="g.line"
                    />
                    <circle
                      v-for="(dot, di) in g.dots"
                      :key="di"
                      :cx="dot.x"
                      :cy="dot.y"
                      r="2.2"
                      fill="#fff"
                      stroke="#2563eb"
                      stroke-width="1.4"
                    />
                  </svg>
                </button>
              </td>
              <td v-for="d in dayKeys" :key="r.local_sku + '-' + d" class="day-cell">
                <span
                  v-if="dailyQty(r, d) != null"
                  :class="['day-qty', dailyQty(r, d) === 0 ? 'zero' : '']"
                >
                  {{ Math.round(dailyQty(r, d) || 0) }}
                </span>
                <span v-else class="day-qty miss">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </section>

    <div v-if="linkOpen" class="modal-mask" @click.self="linkOpen = false">
      <div class="modal modal-xl">
        <header>
          <div>
            <h2>
              {{ linkSide === 'low' ? '低于限价订单' : '高于限价订单' }} · {{ linkSku }}
            </h2>
            <p class="muted">
              {{ linkTitle }} · 飞书限价 {{ fmtNum(linkLimit) }} MXN · 共
              {{ linkTotal }} 单 · 数据同订单信息页
            </p>
          </div>
          <button type="button" class="btn" @click="linkOpen = false">关闭</button>
        </header>
        <div class="link-filters">
          <label>
            <span>日期</span>
            <DateRangePicker
              v-model:start="linkStart"
              v-model:end="linkEnd"
              :max="linkMxToday"
              @change="loadLinkOrders"
            />
          </label>
          <button type="button" class="btn" :disabled="linkLoading" @click="loadLinkOrders">
            查询
          </button>
        </div>
        <p v-if="linkNote" class="muted note">{{ linkNote }}</p>
        <p v-if="linkLoading" class="muted">加载中…</p>
        <div v-else class="table-scroll">
          <table>
            <thead>
              <tr>
                <th>平台订单号</th>
                <th>产品图片</th>
                <th>所属店铺</th>
                <th>运营所属人</th>
                <th>出库SKU</th>
                <th>订单总原价</th>
                <th>订单总销售金额</th>
                <th>限价标准</th>
                <th>限价差额</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!linkRows.length">
                <td colspan="9" class="empty">
                  暂无{{ linkSide === 'low' ? '低于' : '高于' }}限价订单
                </td>
              </tr>
              <tr
                v-for="l in linkRows"
                :key="`${l.shop_id}-${l.order_id}`"
              >
                <td class="mono">{{ l.order_id }}</td>
                <td class="link-img-cell">
                  <div class="link-thumb-box">
                    <button
                      type="button"
                      class="thumb-btn"
                      :disabled="!(l.product_images && l.product_images.length)"
                      @click="openLinkGallery(l.product_images)"
                    >
                      <img
                        v-if="l.product_images?.[0]"
                        :src="l.product_images[0]"
                        alt=""
                        class="link-thumb"
                        referrerpolicy="no-referrer"
                        loading="lazy"
                      />
                      <span v-else class="link-thumb empty">无图</span>
                    </button>
                  </div>
                </td>
                <td>{{ l.shop_name || shopName[l.shop_id] || l.shop_id }}</td>
                <td>{{ l.operator_name || '—' }}</td>
                <td class="mono">{{ l.outbound_sku_text || l.local_sku || '—' }}</td>
                <td>{{ fmtMoney(l.origin_sale_price_mxn) }}</td>
                <td>{{ fmtMoney(l.order_sale_price_mxn) }}</td>
                <td>{{ fmtMoney(l.min_sale_price_limit) }}</td>
                <td :class="linkDiffClass(l)">{{ linkDiffText(l) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div v-if="linkGallery" class="modal-mask" @click="linkGallery = null">
      <div class="gallery-box" @click.stop>
        <img
          v-for="(src, i) in linkGallery"
          :key="i"
          :src="src"
          alt=""
          referrerpolicy="no-referrer"
        />
        <button type="button" class="btn" @click="linkGallery = null">关闭</button>
      </div>
    </div>

    <div v-if="shopsOpen" class="modal-mask" @click.self="shopsOpen = false">
      <div class="modal modal-lg">
        <header>
          <div>
            <h2>上架店铺 · {{ shopsSku }}</h2>
            <p class="muted">
              已上架 {{ shopsMeta.listed }} · 未上架 {{ shopsMeta.missing }}
              <template v-if="shopsMeta.reason"> · {{ shopsMeta.reason }}</template>
            </p>
          </div>
          <button type="button" class="btn" @click="shopsOpen = false">关闭</button>
        </header>
        <div class="tabs">
          <button
            type="button"
            :class="['tab', shopsTab === 'listed' && 'active']"
            @click="shopsTab = 'listed'"
          >
            已上架 {{ shopsMeta.listed }}
          </button>
          <button
            type="button"
            :class="['tab', shopsTab === 'missing' && 'active']"
            @click="shopsTab = 'missing'"
          >
            未上架 {{ shopsMeta.missing }}
          </button>
        </div>
        <p v-if="shopsLoading" class="muted">加载中…</p>
        <div v-else class="table-scroll">
          <table>
            <thead>
              <tr>
                <th>店铺</th>
                <th>团队</th>
                <th v-if="shopsTab === 'listed'">卖家 SKU</th>
                <th v-if="shopsTab === 'listed'">标题</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!shopsView.length">
                <td :colspan="shopsTab === 'listed' ? 5 : 3" class="empty">
                  暂无{{ shopsTab === 'listed' ? '已上架' : '未上架' }}店铺
                </td>
              </tr>
              <tr v-for="s in shopsView" :key="`${s.status}:${s.shop_id}`">
                <td>{{ s.shop_name || shopName[s.shop_id] || s.shop_id }}</td>
                <td>{{ s.team_label || s.team || '—' }}</td>
                <td v-if="shopsTab === 'listed'">{{ s.seller_sku || '—' }}</td>
                <td v-if="shopsTab === 'listed'" class="name-cell">{{ s.product_title || '—' }}</td>
                <td>
                  <span :class="['pill', s.status === 'missing' ? 'miss' : 'ok']">
                    {{ s.status === 'missing' ? '未上架' : '已上架' }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div v-if="editOpen" class="modal-mask" @click.self="editOpen = false">
      <div class="modal modal-sm">
        <header>
          <div>
            <h2>编辑 · {{ editForm.local_sku }}</h2>
            <p class="muted">门户改价优先于飞书覆盖（同 SKU）。可上传产品图。</p>
          </div>
          <button type="button" class="btn" @click="editOpen = false">关闭</button>
        </header>
        <div class="edit-grid">
          <div class="field edit-image-field">
            <span>产品图片</span>
            <div class="edit-image-row">
              <button
                type="button"
                class="edit-image-preview"
                :disabled="!editForm.image_url"
                :title="editForm.image_url ? '点击放大' : '暂无图片'"
                @click="openPreview(editForm.image_url, editForm.local_sku)"
              >
                <img
                  v-if="editForm.image_url"
                  :src="editForm.image_url"
                  alt=""
                  @error="onImgError"
                />
                <span v-else class="edit-image-empty">暂无图片</span>
              </button>
              <div class="edit-image-actions">
                <button
                  type="button"
                  class="btn"
                  :disabled="uploadingImage"
                  @click="editImageInput?.click()"
                >
                  {{ uploadingImage ? '上传中…' : editForm.image_url ? '更换图片' : '上传图片' }}
                </button>
                <p class="muted tip">支持 jpg / png / webp / gif，最大 8MB</p>
                <input
                  ref="editImageInput"
                  type="file"
                  accept="image/jpeg,image/png,image/webp,image/gif,.jpg,.jpeg,.png,.webp,.gif"
                  hidden
                  @change="onEditImageChange"
                />
              </div>
            </div>
          </div>
          <label class="field">
            <span>产品名称</span>
            <input v-model="editForm.product_name" type="text" />
          </label>
          <label class="field">
            <span>项目组</span>
            <input v-model="editForm.project_group" type="text" list="sp-pg" />
            <datalist id="sp-pg">
              <option v-for="g in projectGroups" :key="g" :value="g" />
            </datalist>
          </label>
          <label class="field">
            <span>产品标签</span>
            <input v-model="editForm.product_tag" type="text" list="sp-tag" />
            <datalist id="sp-tag">
              <option v-for="t in productTags" :key="t" :value="t" />
            </datalist>
          </label>
          <label class="field">
            <span>SPU</span>
            <input v-model="editForm.spu" type="text" />
          </label>
          <label class="field">
            <span>SPU 名称</span>
            <input v-model="editForm.spu_name" type="text" />
          </label>
          <label class="field">
            <span>销售限价 (MXN)</span>
            <input v-model="editForm.selling_price_mxn" type="number" step="0.01" min="0" />
          </label>
        </div>
        <div class="edit-actions">
          <button type="button" class="btn" :disabled="saving || uploadingImage" @click="editOpen = false">
            取消
          </button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="saving || uploadingImage"
            @click="saveEdit"
          >
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="previewOpen" class="lightbox-mask" @click.self="previewOpen = false">
      <div class="lightbox">
        <header>
          <div>
            <h2>{{ previewTitle || '图片预览' }}</h2>
          </div>
          <button type="button" class="btn" @click="previewOpen = false">关闭</button>
        </header>
        <img :src="previewUrl" alt="" class="lightbox-img" />
      </div>
    </div>

    <div v-if="trendZoomOpen" class="lightbox-mask" @click.self="trendZoomOpen = false">
      <div class="lightbox trend-lightbox">
        <header>
          <div>
            <h2>销量趋势 · {{ trendZoomSku }}</h2>
            <p class="muted">绿虚线为所选区间日均 · 底部滑块可再缩放</p>
          </div>
          <button type="button" class="btn" @click="trendZoomOpen = false">关闭</button>
        </header>
        <div class="trend-range-bar">
          <span class="muted">查看近</span>
          <input
            class="trend-range-slider"
            type="range"
            :min="TREND_RANGE_MIN"
            :max="TREND_RANGE_MAX"
            step="1"
            :value="trendRangeDays"
            @input="setTrendRange(($event.target as HTMLInputElement).value)"
          />
          <strong class="trend-range-val">{{ trendRangeDays }} 天</strong>
        </div>
        <EChart :option="trendZoomOption" height="380px" />
      </div>
    </div>

    <Teleport to="body">
      <div
        v-if="trendHoverOpen && !trendZoomOpen"
        class="trend-hover-pop"
        :style="trendHoverStyle"
        @mouseenter="cancelHideTrendHover"
        @mouseleave="scheduleHideTrendHover"
      >
        <div class="trend-hover-head">
          <strong>{{ trendHoverSku }}</strong>
          <div class="trend-range-bar compact">
            <span class="muted">近</span>
            <input
              class="trend-range-slider"
              type="range"
              :min="TREND_RANGE_MIN"
              :max="TREND_RANGE_MAX"
              step="1"
              :value="trendRangeDays"
              @mousedown.stop
              @click.stop
              @input.stop="setTrendRange(($event.target as HTMLInputElement).value)"
            />
            <strong class="trend-range-val">{{ trendRangeDays }}天</strong>
          </div>
        </div>
        <EChart :option="trendHoverOption" height="260px" />
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 28px;
}
.hero-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
}
.stat {
  min-width: 108px;
  padding: 8px 12px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 255, 255, 0.12);
  backdrop-filter: blur(6px);
}
.stat strong {
  display: block;
  margin-top: 2px;
  font-size: 18px;
  font-weight: 650;
  letter-spacing: -0.02em;
}
.stat-k {
  font-size: 11px;
  opacity: 0.72;
}
.stat.ok strong {
  color: #86efac;
}
.stat.warn strong {
  color: #fcd34d;
}
.panel {
  background: var(--panel, #fff);
  border: 1px solid var(--border, #e7e5e4);
  border-radius: 14px;
  padding: 14px 16px;
  box-shadow: 0 1px 0 rgba(28, 25, 23, 0.03);
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}
.sync-pair {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.sync-card {
  min-width: 200px;
  padding: 10px 12px;
  border-radius: 12px;
  background: linear-gradient(180deg, #fff7ed 0%, #fff 100%);
  border: 1px solid #fed7aa;
}
.sync-card p {
  margin: 4px 0 0;
  font-size: 12px;
  color: #78716c;
  max-width: 280px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sync-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #d6d3d1;
}
.dot.on {
  background: #16a34a;
  box-shadow: 0 0 0 3px rgba(22, 163, 74, 0.18);
}
.upload-row {
  display: flex;
  gap: 8px;
}
.upload-btn {
  font-size: 12px;
  padding: 7px 11px;
  border: 1px dashed #d6d3d1;
  border-radius: 9px;
  cursor: pointer;
  color: #57534e;
  background: #fafaf9;
}
.alert-boards {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.alert-board {
  border-radius: 14px;
  border: 1px solid #fed7aa;
  background: linear-gradient(180deg, #fff7ed 0%, #fffbeb 40%, #fff 100%);
  padding: 12px 14px 14px;
  overflow: hidden;
}
.alert-board.arrival {
  border-color: #bfdbfe;
  background: linear-gradient(180deg, #eff6ff 0%, #f0f9ff 40%, #fff 100%);
}
.alert-board-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.alert-board-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.alert-board-title strong {
  font-size: 15px;
  color: #1c1917;
  letter-spacing: -0.01em;
}
.sku-fire {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 12px 4px 8px;
  border-radius: 999px;
  color: #fffaf5;
  font-size: 12px;
  font-weight: 700;
  isolation: isolate;
  overflow: hidden;
  background:
    linear-gradient(
      115deg,
      #fef08a 0%,
      #fdba74 22%,
      #f97316 48%,
      #ef4444 72%,
      #fbbf24 100%
    );
  background-size: 220% 220%;
  box-shadow:
    0 0 0 1px rgba(255, 247, 237, 0.35) inset,
    0 8px 18px -10px rgba(234, 88, 12, 0.85);
  transform-origin: center center;
  animation:
    sku-fire-beat 1.25s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite,
    sku-fire-gradient 2.4s linear infinite;
}
.sku-fire-glow {
  position: absolute;
  inset: -40%;
  z-index: -1;
  border-radius: inherit;
  background: radial-gradient(
    circle at 35% 40%,
    rgba(254, 243, 199, 0.75) 0%,
    rgba(249, 115, 22, 0.45) 38%,
    rgba(239, 68, 68, 0.2) 62%,
    transparent 72%
  );
  animation: sku-fire-glow 1.25s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite;
  pointer-events: none;
}
.sku-fire-text {
  position: relative;
  z-index: 1;
  letter-spacing: 0.01em;
  text-shadow: 0 1px 0 rgba(124, 45, 18, 0.25);
}
.sku-fire-text em {
  font-style: normal;
  font-variant-numeric: tabular-nums;
  font-weight: 800;
  margin-right: 2px;
}
.fire {
  position: relative;
  z-index: 1;
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  transform-origin: center bottom;
  filter: drop-shadow(0 0 3px rgba(254, 243, 199, 0.65));
  animation: fire-flicker 1.25s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite;
}
@keyframes sku-fire-beat {
  0%,
  100% {
    transform: scale(1);
    box-shadow:
      0 0 0 1px rgba(255, 247, 237, 0.35) inset,
      0 8px 18px -10px rgba(234, 88, 12, 0.75);
  }
  12% {
    transform: scale(1.12);
    box-shadow:
      0 0 0 1px rgba(255, 251, 235, 0.55) inset,
      0 0 14px rgba(251, 146, 60, 0.55),
      0 10px 22px -8px rgba(239, 68, 68, 0.65);
  }
  24% {
    transform: scale(0.97);
    box-shadow:
      0 0 0 1px rgba(255, 247, 237, 0.3) inset,
      0 6px 14px -10px rgba(234, 88, 12, 0.55);
  }
  36% {
    transform: scale(1.08);
    box-shadow:
      0 0 0 1px rgba(254, 243, 199, 0.5) inset,
      0 0 12px rgba(251, 191, 36, 0.45),
      0 10px 20px -8px rgba(249, 115, 22, 0.7);
  }
  50%,
  100% {
    transform: scale(1);
  }
}
@keyframes sku-fire-gradient {
  0% {
    background-position: 0% 50%;
  }
  50% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0% 50%;
  }
}
@keyframes sku-fire-glow {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.92);
  }
  12% {
    opacity: 0.9;
    transform: scale(1.08);
  }
  24% {
    opacity: 0.4;
    transform: scale(0.95);
  }
  36% {
    opacity: 0.75;
    transform: scale(1.04);
  }
  50% {
    opacity: 0.35;
    transform: scale(0.92);
  }
}
@keyframes fire-flicker {
  0%,
  100% {
    transform: scale(1) translateY(0);
  }
  12% {
    transform: scale(1.22) translateY(-0.5px);
  }
  24% {
    transform: scale(0.94) translateY(0);
  }
  36% {
    transform: scale(1.14) translateY(-0.5px);
  }
  50% {
    transform: scale(1) translateY(0);
  }
}
@media (prefers-reduced-motion: reduce) {
  .sku-fire,
  .sku-fire-glow,
  .fire {
    animation: none;
  }
  .sku-fire {
    background: linear-gradient(90deg, #fb923c, #f97316 55%, #ef4444);
  }
}
.alert-board-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.btn-batch {
  border: none;
  background: #2563eb;
  color: #fff;
  border-radius: 8px;
  padding: 7px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  box-shadow: 0 8px 16px -10px rgba(37, 99, 235, 0.9);
}
.btn-batch:hover {
  background: #1d4ed8;
}
.btn-collapse {
  border: none;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  cursor: pointer;
  padding: 4px 2px;
}
.btn-collapse:hover {
  color: #0f172a;
}
.alert-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
  max-height: 280px;
  overflow: auto;
  padding-right: 2px;
}
.alert-card {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  text-align: left;
  border: 1px solid #e7e5e4;
  background: #fff;
  border-radius: 10px;
  padding: 8px;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.alert-card:hover {
  border-color: #fdba74;
  box-shadow: 0 8px 18px -14px rgba(234, 88, 12, 0.55);
}
.alert-board.arrival .alert-card:hover {
  border-color: #93c5fd;
  box-shadow: 0 8px 18px -14px rgba(37, 99, 235, 0.45);
}
.alert-thumb {
  position: relative;
  width: 44px;
  height: 44px;
}
.alert-thumb img,
.alert-thumb-fallback {
  width: 44px;
  height: 44px;
  border-radius: 8px;
  object-fit: cover;
  border: 1px solid #e7e5e4;
  background: #f5f5f4;
}
.alert-thumb-fallback {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 9px;
  color: #a8a29e;
}
.alert-card-main {
  min-width: 0;
}
.alert-card-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
}
.alert-sku {
  font-size: 12.5px;
  font-weight: 700;
  color: #1c1917;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.alert-price {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 700;
  color: #dc2626;
}
.alert-qty {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 700;
  color: #16a34a;
}
.alert-card-sub {
  margin-top: 3px;
  font-size: 11px;
  color: #94a3b8;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  line-height: 1.3;
}
.dot-sep::before {
  content: '·';
  margin-right: 4px;
  color: #cbd5e1;
}
.alert-card-side {
  font-size: 11px;
  font-weight: 650;
  white-space: nowrap;
  max-width: 72px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.price-side {
  color: #2563eb;
}
.arrival-side {
  color: #ea580c;
  background: #fff7ed;
  border-radius: 999px;
  padding: 2px 7px;
}
.arrival-side.newish {
  color: #a16207;
  background: #fef3c7;
}
.filters {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 10px;
  align-items: end;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #57534e;
}
.field.grow {
  grid-column: span 2;
}
.field input,
.field select,
.field textarea {
  border: 1px solid var(--border, #e7e5e4);
  border-radius: 9px;
  padding: 8px 10px;
  font: inherit;
  color: #1c1917;
  background: #fff;
}
.field input:focus,
.field select:focus,
.field textarea:focus {
  outline: none;
  border-color: #fdba74;
  box-shadow: 0 0 0 3px rgba(234, 88, 12, 0.12);
}
.filter-actions {
  display: flex;
  gap: 8px;
}
.btn {
  border: 1px solid var(--border, #d6d3d1);
  background: #fff;
  border-radius: 9px;
  padding: 8px 13px;
  font-size: 13px;
  cursor: pointer;
}
.btn-primary {
  background: linear-gradient(180deg, #f97316, #ea580c);
  border-color: #ea580c;
  color: #fff;
  box-shadow: 0 6px 16px -8px rgba(234, 88, 12, 0.7);
}
.btn:disabled,
.btn-mini:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.banner-err,
.banner-ok {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  font-size: 13px;
}
.banner-err {
  background: #fef2f2;
  color: #b91c1c;
}
.banner-ok {
  background: #ecfdf5;
  color: #047857;
}
.table-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  margin-bottom: 10px;
  color: #57534e;
}
.pulse {
  color: #ea580c;
}
.table-wrap.is-loading .table-scroll {
  pointer-events: none;
}
.table-scroll {
  position: relative;
  overflow: auto;
  /* 固定视口高度，换页/搜索时空数据或条数变化都不会把整块区域压矮 */
  height: min(72vh, 920px);
  min-height: min(72vh, 920px);
  max-height: min(72vh, 920px);
  border: 1px solid #f5f5f4;
  border-radius: 12px;
  background: #fff;
}
.table-loading-overlay {
  position: absolute;
  inset: 0;
  z-index: 6;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(255, 255, 255, 0.62);
  backdrop-filter: blur(1.5px);
}
.table-loading-card {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 12px 18px;
  border-radius: 999px;
  background: #1c1917;
  color: #fafaf9;
  font-size: 13px;
  font-weight: 650;
  box-shadow: 0 16px 36px -18px rgba(28, 25, 23, 0.75);
}
.table-loading-spinner {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: 2px solid rgba(255, 255, 255, 0.25);
  border-top-color: #fb923c;
  animation: table-spin 0.7s linear infinite;
}
@keyframes table-spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .table-loading-spinner {
    animation: none;
    border-top-color: #fb923c;
  }
}
.wide-table {
  min-width: 1980px;
}
.spu-cell {
  min-width: 100px;
  max-width: 140px;
}
.time-cell {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  font-size: 11.5px;
  color: #57534e;
}
table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12.5px;
}
th,
td {
  border-bottom: 1px solid #f5f5f4;
  padding: 9px 10px;
  text-align: left;
  vertical-align: middle;
  background: #fff;
}
th {
  color: #78716c;
  font-weight: 650;
  white-space: nowrap;
  position: sticky;
  top: 0;
  z-index: 3;
  background: #fafaf9;
  border-bottom-color: #e7e5e4;
}
.sticky {
  position: sticky;
  z-index: 2;
  background: #fff;
}
th.sticky {
  z-index: 4;
  background: #fafaf9;
}
.c-img {
  left: 0;
  min-width: 58px;
  width: 58px;
}
.c-sku {
  left: 58px;
  min-width: 148px;
  max-width: 180px;
}
.c-ops {
  left: 206px;
  min-width: 92px;
  box-shadow: 6px 0 12px -8px rgba(28, 25, 23, 0.18);
}
.thumb-wrap {
  position: relative;
  width: 42px;
  height: 42px;
  padding: 0;
  border: none;
  background: transparent;
  cursor: zoom-in;
}
.thumb-wrap:disabled {
  cursor: default;
}
.thumb {
  width: 42px;
  height: 42px;
  object-fit: cover;
  border-radius: 8px;
  border: 1px solid #e7e5e4;
  background: #f5f5f4;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}
.thumb-wrap:not(:disabled):hover .thumb {
  transform: scale(1.06);
  box-shadow: 0 6px 14px -8px rgba(28, 25, 23, 0.45);
}
.empty-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 9px;
  letter-spacing: 0.04em;
  color: #a8a29e;
  background: linear-gradient(145deg, #f5f5f4, #e7e5e4);
}
.sku-pill {
  display: inline-block;
  max-width: 100%;
  padding: 3px 11px;
  border-radius: 999px;
  border: 1px solid #ea580c;
  background: linear-gradient(180deg, #f97316, #ea580c);
  color: #fff;
  font-weight: 700;
  font-size: 12.5px;
  letter-spacing: -0.01em;
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
  box-shadow: 0 4px 12px -8px rgba(234, 88, 12, 0.7);
}
.sub {
  font-size: 11px;
  color: #a8a29e;
  margin-top: 2px;
}
.name-cell {
  max-width: 200px;
  line-height: 1.35;
  color: #44403c;
}
.pack-cell {
  max-width: 140px;
  font-size: 11.5px;
  color: #57534e;
  line-height: 1.35;
  white-space: pre-wrap;
}
.num {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.price-cell {
  white-space: nowrap;
}
.price-pill {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  padding: 3px 10px;
  border-radius: 999px;
  background: linear-gradient(180deg, #fef9c3, #fde68a);
  border: 1px solid #fcd34d;
  box-shadow: 0 4px 10px -8px rgba(202, 138, 4, 0.8);
  color: #92400e;
  font-variant-numeric: tabular-nums;
}
.price-pill.limit strong {
  font-size: 13px;
  color: #9a3412;
  font-weight: 750;
}
.price-pill.pre {
  color: #a16207;
  font-weight: 650;
  background: linear-gradient(180deg, #fffbeb, #fde68a);
}
.unit {
  margin-left: 1px;
  color: #b45309;
  font-size: 10px;
  opacity: 0.85;
}
.pill {
  display: inline-block;
  font-size: 10px;
  color: #9a3412;
  background: #ffedd5;
  border-radius: 999px;
  padding: 2px 7px;
  white-space: nowrap;
}
.pill.sales {
  color: #1d4ed8;
  background: #dbeafe;
}
.pill.soft {
  color: #0369a1;
  background: #e0f2fe;
  margin-left: 4px;
}
.pill.ok {
  color: #15803d;
  background: #dcfce7;
}
.pill.miss {
  color: #b91c1c;
  background: #fee2e2;
}
.th-trend {
  min-width: 108px;
  text-align: center;
}
.th-day {
  min-width: 52px;
  text-align: center;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.trend-cell {
  text-align: center;
  vertical-align: middle;
}
.spark-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px 4px;
  border: 1px solid #dbeafe;
  border-radius: 8px;
  background: linear-gradient(180deg, #f8fbff, #eff6ff);
  cursor: zoom-in;
}
.spark-btn:hover {
  border-color: #93c5fd;
  background: #eff6ff;
}
.spark {
  width: 96px;
  height: 36px;
  display: block;
}
.day-cell {
  text-align: center;
  font-variant-numeric: tabular-nums;
}
.day-qty {
  color: #2563eb;
  font-weight: 650;
  font-size: 12.5px;
}
.day-qty.zero {
  color: #a8a29e;
  font-weight: 500;
}
.day-qty.miss {
  color: #d6d3d1;
}
.trend-lightbox {
  width: min(720px, 96vw);
}
.trend-hover-pop {
  position: fixed;
  z-index: 1200;
  padding: 10px 12px 8px;
  border-radius: 12px;
  background: #fff;
  border: 1px solid #bfdbfe;
  box-shadow: 0 16px 40px -18px rgba(37, 99, 235, 0.45), 0 8px 20px -12px rgba(15, 23, 42, 0.2);
  pointer-events: auto;
}
.trend-hover-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 4px;
  padding: 0 2px;
}
.trend-hover-head strong {
  font-size: 13px;
  color: #1e3a8a;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.trend-range-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 8px;
}
.trend-range-bar.compact {
  margin: 0;
  flex-shrink: 0;
  min-width: 200px;
}
.trend-range-slider {
  flex: 1;
  min-width: 120px;
  height: 6px;
  appearance: none;
  -webkit-appearance: none;
  border-radius: 999px;
  background: linear-gradient(90deg, #bfdbfe, #3b82f6);
  outline: none;
  cursor: pointer;
}
.trend-range-slider::-webkit-slider-thumb {
  appearance: none;
  -webkit-appearance: none;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #fff;
  border: 2px solid #2563eb;
  box-shadow: 0 2px 6px rgba(37, 99, 235, 0.35);
  cursor: grab;
}
.trend-range-slider::-moz-range-thumb {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #fff;
  border: 2px solid #2563eb;
  box-shadow: 0 2px 6px rgba(37, 99, 235, 0.35);
  cursor: grab;
}
.trend-range-val {
  min-width: 42px;
  text-align: right;
  font-size: 12.5px;
  color: #1d4ed8;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.metric-pill {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1.35;
  white-space: nowrap;
}
.metric-pill.avail {
  background: #dcfce7;
  color: #15803d;
  border: 1px solid #86efac;
}
.metric-pill.days {
  background: #fee2e2;
  color: #b91c1c;
  border: 1px solid #fca5a5;
}
.ops {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: stretch;
}
.actions {
  white-space: nowrap;
}
.btn-mini {
  border: none;
  border-radius: 7px;
  padding: 4px 8px;
  font-size: 11px;
  margin: 0 3px 3px 0;
  cursor: pointer;
}
.btn-mini.low {
  background: #fee2e2;
  color: #b91c1c;
}
.btn-mini.high {
  background: #dcfce7;
  color: #15803d;
}
.btn-mini.edit {
  background: #ffedd5;
  color: #c2410c;
}
.btn-mini.shops {
  background: #f5f5f4;
  color: #44403c;
}
.empty {
  text-align: center;
  color: #a8a29e;
  padding: 36px !important;
}
.muted {
  color: #a8a29e;
}
.linkish {
  border: none;
  background: none;
  color: #c2410c;
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
}
.modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(28, 25, 23, 0.48);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 80;
  padding: 20px;
  backdrop-filter: blur(2px);
}
.modal {
  width: min(960px, 100%);
  max-height: 85vh;
  overflow: auto;
  background: #fff;
  border-radius: 16px;
  padding: 16px 18px;
  box-shadow: 0 24px 60px -24px rgba(28, 25, 23, 0.45);
}
.modal-lg {
  width: min(880px, 100%);
}
.modal-xl {
  width: min(1180px, 100%);
}
.modal-sm {
  width: min(520px, 100%);
}
.link-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: end;
  margin-bottom: 10px;
}
.link-filters label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #78716c;
}
.link-img-cell {
  width: 48px;
  line-height: 0;
  vertical-align: middle;
}
.link-thumb-box {
  width: 36px;
  height: 36px;
  min-width: 36px;
  min-height: 36px;
  max-width: 36px;
  max-height: 36px;
  overflow: hidden;
  border-radius: 8px;
  line-height: 0;
}
.thumb-btn {
  position: relative;
  display: block;
  width: 36px !important;
  height: 36px !important;
  max-width: 36px;
  max-height: 36px;
  margin: 0;
  padding: 0 !important;
  border: 0 !important;
  background: transparent;
  cursor: zoom-in;
  overflow: hidden;
  line-height: 0;
  font-size: 0;
  appearance: none;
  -webkit-appearance: none;
  box-sizing: border-box;
}
.thumb-btn:disabled {
  cursor: default;
}
.link-thumb {
  position: absolute;
  inset: 0;
  width: 36px !important;
  height: 36px !important;
  max-width: 36px;
  max-height: 36px;
  object-fit: cover;
  border-radius: 8px;
  border: 1px solid #e7e5e4;
  display: block;
  margin: 0;
  padding: 0;
  box-sizing: border-box;
}
.link-thumb.empty {
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f5f5f4;
  color: #a8a29e;
  font-size: 10px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  overflow: hidden;
}
.gallery-box {
  background: #fff;
  border-radius: 12px;
  padding: 12px;
  max-width: min(90vw, 640px);
  max-height: 80vh;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.gallery-box img {
  width: 100%;
  border-radius: 8px;
}
.modal header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
  margin-bottom: 12px;
}
.modal h2 {
  margin: 0 0 4px;
  font-size: 16px;
}
.modal .note {
  font-size: 12px;
  margin: 0 0 8px;
}
.tabs {
  display: flex;
  gap: 6px;
  margin-bottom: 10px;
}
.tab {
  border: 1px solid #e7e5e4;
  background: #fafaf9;
  border-radius: 9px;
  padding: 6px 12px;
  font-size: 12px;
  cursor: pointer;
}
.tab.active {
  background: #fff7ed;
  border-color: #fdba74;
  color: #c2410c;
  font-weight: 650;
}
.edit-grid {
  display: grid;
  gap: 10px;
}
.edit-image-row {
  display: flex;
  gap: 12px;
  align-items: center;
}
.edit-image-preview {
  width: 72px;
  height: 72px;
  padding: 0;
  border: 1px dashed #d6d3d1;
  border-radius: 10px;
  background: #fafaf9;
  overflow: hidden;
  cursor: zoom-in;
  flex-shrink: 0;
}
.edit-image-preview:disabled {
  cursor: default;
}
.edit-image-preview img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.edit-image-empty {
  display: flex;
  width: 100%;
  height: 100%;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  color: #a8a29e;
}
.edit-image-actions .tip {
  margin: 6px 0 0;
  font-size: 11px;
}
.edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
}
.lightbox-mask {
  position: fixed;
  inset: 0;
  z-index: 90;
  background: rgba(12, 10, 9, 0.72);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  backdrop-filter: blur(3px);
}
.lightbox {
  width: min(920px, 100%);
  max-height: 90vh;
  overflow: auto;
  background: #1c1917;
  color: #fafaf9;
  border-radius: 16px;
  padding: 14px 16px 18px;
  box-shadow: 0 28px 70px -24px rgba(0, 0, 0, 0.7);
}
.lightbox header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.lightbox h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}
.lightbox .btn {
  background: rgba(255, 255, 255, 0.1);
  border-color: rgba(255, 255, 255, 0.2);
  color: #fafaf9;
}
.lightbox-img {
  display: block;
  width: 100%;
  max-height: min(78vh, 860px);
  object-fit: contain;
  border-radius: 10px;
  background: #0c0a09;
}
.neg {
  color: #b91c1c;
}
.pos {
  color: #15803d;
}
@media (max-width: 900px) {
  .field.grow {
    grid-column: span 1;
  }
  .c-ops {
    position: static;
    box-shadow: none;
  }
}
</style>
