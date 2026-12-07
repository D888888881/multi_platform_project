<script setup lang="ts">
import { computed, nextTick, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import type { EChartsCoreOption } from 'echarts/core'
import EChart from '../../components/EChart.vue'
import MexicoClock from '../../components/MexicoClock.vue'
import Pagination from '../../components/Pagination.vue'
import ProfitDetailDrawer from '../../components/ProfitDetailDrawer.vue'
import {
  api,
  type LeaderboardHourlyOrders,
  type LeaderboardOperatorOption,
  type LeaderboardRow,
} from '../../api/client'
import { mexicoToday } from '../../time'
import { shopChartAxisLabel } from '../../utils/shopLabel'

const POLL_MS = 8 * 60_000

type RankMetric = 'today_sales' | 'today_profit' | 'today_orders'

const shopItems = ref<LeaderboardRow[]>([])
const operatorItems = ref<LeaderboardRow[]>([])
const operators = ref<LeaderboardOperatorOption[]>([])
const date = ref(mexicoToday())
const mexicoTodayStr = ref(mexicoToday())
const rankMetric = ref<RankMetric>('today_sales')
const detailDim = ref<'operator' | 'shop'>('shop')
const operatorFilter = ref('')
const shopQuery = ref('')
const loading = ref(false)
const error = ref<string | null>(null)
const detailPage = ref(1)
const detailPageSize = ref(20)
/** 首次入场动画播完后置 true，避免 KeepAlive 返回时 fade-up 从透明重播 */
const pageSettled = ref(false)
let settleTimer: ReturnType<typeof setTimeout> | null = null

let pollTimer: ReturnType<typeof setInterval> | null = null
let visHandler: (() => void) | null = null

const profitDetailOpen = ref(false)
const profitDetailShopId = ref('')

const hourlyOrders = ref<LeaderboardHourlyOrders | null>(null)
const hourlyLoading = ref(false)

const metricLabel = computed(() => {
  if (rankMetric.value === 'today_sales') return '销售额'
  if (rankMetric.value === 'today_profit') return '毛利'
  return '订单'
})

/** 榜图可视窗口：一屏约 10 条，其余滚轮/滑块查看 */
const CHART_WINDOW = 10

const operatorChartRef = ref<InstanceType<typeof EChart> | null>(null)
const shopChartRef = ref<InstanceType<typeof EChart> | null>(null)
/** 0–1 连续相位，用于丝滑水波纹 */
const wavePhase = ref(0)
let waveRaf: number | null = null
let waveLastPatch = 0
let wavePausedUntil = 0

function crownClass(rank: number): string {
  if (rank === 1) return 'crown c1'
  if (rank === 2) return 'crown c2'
  if (rank === 3) return 'crown c3'
  return ''
}

function crownMark(rank: number): string {
  if (rank === 1) return '{c1|♛} '
  if (rank === 2) return '{c2|♛} '
  if (rank === 3) return '{c3|♛} '
  return ''
}

async function load(silent = false) {
  const soft =
    silent || shopItems.value.length > 0 || operatorItems.value.length > 0
  if (!soft) loading.value = true
  error.value = null
  try {
    const mxToday = mexicoToday()
    mexicoTodayStr.value = mxToday
    if (silent && (!date.value || date.value >= mxToday)) {
      date.value = mxToday
    }
    const data = await api.leaderboardToday({
      date: date.value,
      sort: '-today_sales',
      operator_user_id: operatorFilter.value || undefined,
    })
    shopItems.value = data.items || []
    operatorItems.value = data.operator_items || []
    operators.value = data.operators || []
    date.value = data.date
    mexicoTodayStr.value = data.mexico_today || mexicoToday()
  } catch (e) {
    if (!soft) error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    if (!soft) loading.value = false
  }
  void loadHourlyOrders()
}

async function loadHourlyOrders() {
  hourlyLoading.value = true
  try {
    hourlyOrders.value = await api.leaderboardHourlyOrders({
      date: date.value,
      operator_user_id: operatorFilter.value || undefined,
    })
  } catch {
    hourlyOrders.value = null
  } finally {
    hourlyLoading.value = false
  }
}

const hourlyPeakLabel = computed(() => {
  const h = hourlyOrders.value
  if (h?.peak_hour == null) return '—'
  return `${String(h.peak_hour).padStart(2, '0')}:00`
})

const hourlyMinLabel = computed(() => {
  const h = hourlyOrders.value
  if (h?.min_hour == null) return '—'
  return `${String(h.min_hour).padStart(2, '0')}:00`
})

const hourlyChartOption = computed((): EChartsCoreOption => {
  const data = hourlyOrders.value
  if (!data?.hours?.length) return {}

  const peakHour = data.peak_hour
  const minHour = data.min_hour
  const showMinMark = minHour != null && minHour !== peakHour

  return {
    animationDuration: 420,
    animationEasing: 'cubicOut',
    grid: { left: 52, right: 20, top: 52, bottom: 40 },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: 'rgba(255,255,255,0.98)',
      borderColor: 'rgba(0,0,0,0.08)',
      borderWidth: 1,
      padding: [10, 14],
      textStyle: { color: '#1d1d1f', fontSize: 12 },
      formatter: (params: unknown) => {
        const rows = Array.isArray(params) ? params : [params]
        const row = rows[0] as { axisValue?: string; data?: { value?: number; meta?: string } }
        const val = Number(row?.data?.value ?? 0)
        const pct = data.tracked_orders
          ? ((val / data.tracked_orders) * 100).toFixed(1)
          : '0.0'
        return [
          `<strong>${row?.axisValue ?? ''}</strong>`,
          `订单 <b>${val.toLocaleString()}</b> 单`,
          `占已解析时段 <b>${pct}%</b>`,
        ].join('<br/>')
      },
    },
    xAxis: {
      type: 'category',
      data: data.hours.map((h) => h.label),
      axisLabel: {
        color: '#86868b',
        fontSize: 10,
        interval: 1,
        rotate: 0,
      },
      axisLine: { lineStyle: { color: 'rgba(0,0,0,0.08)' } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      name: '订单数',
      nameTextStyle: { color: '#86868b', fontSize: 11, padding: [0, 0, 0, 4] },
      axisLabel: { color: '#86868b', fontSize: 10 },
      splitLine: { lineStyle: { color: 'rgba(0,0,0,0.06)', type: 'dashed' } },
    },
    series: [
      {
        name: '订单',
        type: 'bar',
        barMaxWidth: 22,
        data: data.hours.map((h) => {
          const isPeak = h.hour === peakHour
          const isMin = showMinMark && h.hour === minHour
          let color: string | object = {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: '#7eb8e8' },
              { offset: 1, color: '#4a90c4' },
            ],
          }
          if (isPeak) {
            color = {
              type: 'linear',
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: '#ff6b5a' },
                { offset: 1, color: '#ff3b30' },
              ],
            }
          } else if (isMin) {
            color = {
              type: 'linear',
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: '#7eb0ff' },
                { offset: 1, color: '#007aff' },
              ],
            }
          }
          return {
            value: h.orders,
            itemStyle: {
              color,
              borderRadius: [4, 4, 0, 0],
              shadowBlur: isPeak || isMin ? 10 : 0,
              shadowColor: isPeak
                ? 'rgba(255,59,48,0.35)'
                : isMin
                  ? 'rgba(0,122,255,0.35)'
                  : 'transparent',
            },
            label: {
              show: isPeak || isMin,
              position: 'top',
              distance: 4,
              fontSize: 10,
              fontWeight: 700,
              color: isPeak ? '#ff3b30' : '#007aff',
              formatter: isPeak ? '峰值' : '低谷',
            },
          }
        }),
        markPoint: {
          symbol: 'pin',
          symbolSize: 42,
          label: {
            formatter: (p: { name?: string; value?: number }) =>
              `${p.name}\n${Number(p.value ?? 0).toLocaleString()}单`,
            fontSize: 10,
            fontWeight: 650,
            color: '#fff',
            lineHeight: 14,
          },
          data: [
            ...(peakHour != null
              ? [
                  {
                    name: '峰值',
                    coord: [peakHour, data.peak_orders],
                    value: data.peak_orders,
                    itemStyle: { color: '#ff3b30' },
                  },
                ]
              : []),
            ...(showMinMark && minHour != null
              ? [
                  {
                    name: '低谷',
                    coord: [minHour, data.min_orders],
                    value: data.min_orders,
                    itemStyle: { color: '#007aff' },
                  },
                ]
              : []),
          ],
        },
        emphasis: {
          focus: 'series',
          itemStyle: { opacity: 0.92 },
        },
      },
    ],
  }
})

const podium = computed(() => {
  const field = rankMetric.value
  return [...operatorItems.value]
    .sort((a, b) => Number(b[field] ?? 0) - Number(a[field] ?? 0))
    .slice(0, 3)
    .map((r, i) => ({
      ...r,
      place: i + 1,
      value: Number(r[field] ?? 0),
    }))
})

/** 领奖台视觉顺序：2 · 1 · 3 */
const podiumVisual = computed(() => {
  const [a, b, c] = podium.value
  return [b, a, c].filter(Boolean) as Array<(typeof podium.value)[number]>
})

const summary = computed(() => {
  const rows = shopItems.value
  const sales = rows.reduce((s, r) => s + (Number(r.today_sales) || 0), 0)
  const profit = rows.reduce((s, r) => s + (Number(r.today_profit) || 0), 0)
  const orders = rows.reduce((s, r) => s + (Number(r.today_orders) || 0), 0)
  return {
    sales: Math.round(sales * 100) / 100,
    profit: Math.round(profit * 100) / 100,
    orders,
    shops: rows.length,
    operators: operatorItems.value.length,
  }
})

function openProfitDetail(shopId?: string) {
  profitDetailShopId.value = shopId || ''
  profitDetailOpen.value = true
}

const profitShopOptions = computed(() =>
  [...shopItems.value]
    .sort((a, b) =>
      String(a.shop_name || a.shop_id).localeCompare(String(b.shop_name || b.shop_id), 'zh'),
    )
    .map((r) => ({
      shop_id: String(r.shop_id),
      shop_name: String(r.shop_name || r.shop_id),
    })),
)

/** 水波纹柱渐变：低饱和、双层正弦，Top3 略亮 */
function waterBarStyle(rank: number, metric: RankMetric, phase: number) {
  const t = phase
  const drift =
    Math.sin(t * Math.PI * 2) * 0.045 + Math.sin(t * Math.PI * 2 * 1.35 + 0.6) * 0.022
  const radius = rank <= 3 ? (rank === 1 ? 7 : 6) : 6

  const waveStops = (stops: Array<[number, string]>) => ({
    type: 'linear' as const,
    x: 0,
    y: 0,
    x2: 1,
    y2: 0,
    colorStops: stops.map(([offset, color], i) => ({
      offset: Math.max(0, Math.min(1, offset + drift * (i % 2 === 0 ? -1 : 1))),
      color,
    })),
  })

  if (rank === 1) {
    return {
      color: waveStops([
        [0, '#9a8548'],
        [0.28, '#d4c48a'],
        [0.52, '#c4ad62'],
        [0.76, '#ddd0a0'],
        [1, '#8f7840'],
      ]),
      borderRadius: [0, radius, radius, 0],
    }
  }
  if (rank === 2) {
    return {
      color: waveStops([
        [0, '#7a7a80'],
        [0.3, '#c8c8cc'],
        [0.55, '#a8a8ad'],
        [0.78, '#d4d4d8'],
        [1, '#6e6e73'],
      ]),
      borderRadius: [0, radius, radius, 0],
    }
  }
  if (rank === 3) {
    return {
      color: waveStops([
        [0, '#8a7358'],
        [0.28, '#c9b498'],
        [0.54, '#b39878'],
        [0.78, '#d8c4aa'],
        [1, '#7a6348'],
      ]),
      borderRadius: [0, radius, radius, 0],
    }
  }

  const palette =
    metric === 'today_sales'
      ? ([
          [0, '#5a8ab8'],
          [0.32, '#6e9ec8'],
          [0.58, '#88b0d4'],
          [0.82, '#6a96c0'],
          [1, '#4a78a8'],
        ] as Array<[number, string]>)
      : metric === 'today_profit'
        ? ([
            [0, '#4a8560'],
            [0.32, '#5f9970'],
            [0.58, '#78ad88'],
            [0.82, '#5d9270'],
            [1, '#3f7550'],
          ] as Array<[number, string]>)
        : ([
            [0, '#b89058'],
            [0.32, '#c8a068'],
            [0.58, '#d8b888'],
            [0.82, '#c09868'],
            [1, '#a88048'],
          ] as Array<[number, string]>)

  return {
    color: waveStops(palette),
    borderRadius: [0, radius, radius, 0],
  }
}

type RankedChartRow = LeaderboardRow & { chartRank: number }

function rankChartRows(rows: LeaderboardRow[]): RankedChartRow[] {
  const field = rankMetric.value
  return [...rows]
    .sort((a, b) => Number(b[field] ?? 0) - Number(a[field] ?? 0))
    .map((r, i) => ({ ...r, chartRank: i + 1 }))
}

function buildWaveSeriesData(top: RankedChartRow[], phase: number) {
  const field = rankMetric.value
  const metric = rankMetric.value
  return top.map((r) => ({
    value: Number(r[field] ?? 0),
    shopKey: String(r.shop_id || r.user_id),
    itemStyle: waterBarStyle(r.chartRank, metric, phase),
  }))
}

function patchChartWave(refEl: typeof operatorChartRef, rows: LeaderboardRow[]) {
  const ranked = rankChartRows(rows)
  const top = ranked.slice().reverse()
  if (!top.length) return
  refEl.value?.patchOption({
    animation: false,
    series: [
      {
        animation: false,
        animationDurationUpdate: 0,
        data: buildWaveSeriesData(top, wavePhase.value),
      },
    ],
  })
}

function pauseChartWave(ms = 480) {
  wavePausedUntil = performance.now() + ms
}

function tickChartWave(now: number) {
  if (document.visibilityState !== 'visible') return
  if (now < wavePausedUntil) return
  if (now - waveLastPatch < 110) return
  waveLastPatch = now
  wavePhase.value = (now / 9000) % 1
  patchChartWave(operatorChartRef, operatorItems.value)
  patchChartWave(shopChartRef, shopItems.value)
}

function startChartWave() {
  stopChartWave()
  waveLastPatch = 0
  const loop = (now: number) => {
    tickChartWave(now)
    waveRaf = requestAnimationFrame(loop)
  }
  waveRaf = requestAnimationFrame(loop)
}

function stopChartWave() {
  if (waveRaf != null) {
    cancelAnimationFrame(waveRaf)
    waveRaf = null
  }
}

let unbindOpZoom: (() => void) | null = null
let unbindShopZoom: (() => void) | null = null

function setupChartInteractions() {
  nextTick(() => {
    unbindOpZoom?.()
    unbindShopZoom?.()
    unbindOpZoom =
      operatorItems.value.length > 0 ? bindChartInteraction(operatorChartRef) ?? null : null
    unbindShopZoom =
      shopItems.value.length > 0 ? bindChartInteraction(shopChartRef) ?? null : null
  })
}

function bindChartInteraction(refEl: typeof operatorChartRef) {
  const onZoom = () => pauseChartWave()
  refEl.value?.onChartEvent('datazoom', onZoom)
  return () => refEl.value?.offChartEvent('datazoom', onZoom)
}

function buildTopChart(
  rows: LeaderboardRow[],
  title: string,
  labelOf: (r: LeaderboardRow) => string,
  opts?: { shopAxis?: boolean },
): EChartsCoreOption {
  const ranked = rankChartRows(rows)
  const n = ranked.length
  const top = ranked.slice().reverse()
  const shopRowByKey = new Map(
    top.map((r, i) => [String(r.shop_id || r.user_id || i), r]),
  )
  const axisKeys = top.map((r, i) => String(r.shop_id || r.user_id || i))
  const labels = opts?.shopAxis
    ? axisKeys
    : top.map((r) => `${crownMark(r.chartRank)}${labelOf(r)}`)

  const window = Math.min(CHART_WINDOW, Math.max(n, 1))
  const startValue = Math.max(0, n - window)
  const endValue = Math.max(0, n - 1)
  const needZoom = n > CHART_WINDOW

  return {
    animationDuration: 240,
    animationDurationUpdate: 0,
    animationEasing: 'cubicOut',
    title: {
      text: title,
      subtext: needZoom
        ? `共 ${n} 条 · 一屏 ${CHART_WINDOW} 条 · 滚轮查看 · ${metricLabel.value}`
        : `共 ${n} 条 · ${metricLabel.value}`,
      left: 0,
      top: 0,
      textStyle: {
        fontSize: 15,
        fontWeight: 600,
        color: '#1d1d1f',
        fontFamily: 'inherit',
      },
      subtextStyle: {
        fontSize: 12,
        color: '#86868b',
        fontFamily: 'inherit',
      },
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: 'rgba(29,29,31,0.92)',
      borderWidth: 0,
      textStyle: { color: '#fff', fontSize: 12 },
      formatter: (params: unknown) => {
        const p = (params as Array<{ dataIndex: number; value: number; data?: { shopKey?: string } }>)[0]
        if (!p) return ''
        const row =
          (opts?.shopAxis && p.data?.shopKey
            ? shopRowByKey.get(p.data.shopKey)
            : undefined) ?? top[p.dataIndex]
        if (!row) return ''
        const crown =
          row.chartRank === 1 ? '♛ ' : row.chartRank === 2 ? '♛ ' : row.chartRank === 3 ? '♛ ' : ''
        const lines = opts?.shopAxis
          ? [
              `${crown}#${row.chartRank}  ${row.shop_name || row.shop_id}`,
              row.shop_id ? String(row.shop_id) : '',
              `${row.display_name}`,
            ].filter(Boolean)
          : [
              `${crown}#${row.chartRank}  ${row.display_name}`,
              row.shop_name ? String(row.shop_name) : '',
              row.shop_count ? `绑定 ${row.shop_count} 店` : '',
            ].filter(Boolean)
        lines.push(`${metricLabel.value}  ${Number(p.value).toLocaleString()}`)
        lines.push(`订单  ${row.today_orders}`)
        return lines.join('<br/>')
      },
    },
    grid: {
      left: 8,
      right: needZoom ? 64 : 72,
      top: 58,
      bottom: 8,
      containLabel: true,
    },
    dataZoom: needZoom
      ? [
          {
            type: 'slider',
            yAxisIndex: 0,
            width: 10,
            right: 2,
            startValue,
            endValue,
            zoomLock: true,
            brushSelect: false,
            showDetail: false,
            filterMode: 'filter',
            fillerColor: 'rgba(0, 113, 227, 0.12)',
            borderColor: 'rgba(0,0,0,0.08)',
            handleSize: 0,
            moveHandleSize: 8,
            throttle: 80,
          },
          {
            type: 'inside',
            yAxisIndex: 0,
            startValue,
            endValue,
            zoomOnMouseWheel: false,
            moveOnMouseWheel: true,
            moveOnMouseMove: true,
            zoomLock: true,
            throttle: 80,
          },
        ]
      : [],
    xAxis: {
      type: 'value',
      scale: false,
      splitLine: { lineStyle: { color: 'rgba(0,0,0,0.06)' } },
      axisLabel: {
        color: '#86868b',
        fontSize: 11,
        hideOverlap: true,
        // 给右侧数值标签留空，避免贴边溢出
        margin: 4,
      },
    },
    yAxis: {
      type: 'category',
      data: labels,
      axisTick: { show: false },
      axisLine: { show: false },
      axisLabel: {
        color: '#1d1d1f',
        fontSize: 12,
        width: opts?.shopAxis ? 152 : 128,
        overflow: 'truncate',
        ellipsis: '…',
        formatter: opts?.shopAxis
          ? (value: string) => {
              const r = shopRowByKey.get(value)
              if (!r) return value
              const text = shopChartAxisLabel(r)
              return r.chartRank <= 3 ? `${crownMark(r.chartRank)}${text}` : text
            }
          : (value: string) => value,
        rich: {
          c1: { color: '#c9a227', fontSize: 13, fontWeight: 700, padding: [0, 2, 0, 0] },
          c2: { color: '#8e8e93', fontSize: 12, fontWeight: 700, padding: [0, 2, 0, 0] },
          c3: { color: '#b08d57', fontSize: 12, fontWeight: 700, padding: [0, 2, 0, 0] },
        },
      },
    },
    series: [
      {
        type: 'bar',
        data: buildWaveSeriesData(top, 0),
        barMaxWidth: 20,
        barCategoryGap: '28%',
        animationDuration: 240,
        animationDurationUpdate: 0,
        animationEasing: 'cubicOut',
        label: {
          show: true,
          position: 'insideRight',
          distance: 6,
          color: '#fff',
          fontSize: 11,
          textBorderColor: 'rgba(0,0,0,0.25)',
          textBorderWidth: 2,
          formatter: ({ value }: { value: number }) =>
            Number(value).toLocaleString(undefined, { maximumFractionDigits: 0 }),
        },
      },
    ],
  }
}

const operatorChartOption = computed(() =>
  buildTopChart(
    operatorItems.value,
    '运营榜',
    (r) => `${r.display_name} · ${r.shop_count || 0}店`,
  ),
)

const shopChartOption = computed(() =>
  buildTopChart(shopItems.value, '店铺榜', () => '', { shopAxis: true }),
)

/** 不足 10 条时收矮，避免柱子被拉得过疏；满窗固定高度便于滚轮 */
function chartHeightPx(count: number): string {
  const n = Math.max(count, 0)
  if (n === 0) return '280px'
  if (n <= CHART_WINDOW) {
    return `${Math.max(260, 72 + n * 38)}px`
  }
  return '440px'
}

const operatorChartHeight = computed(() =>
  chartHeightPx(operatorItems.value.length),
)
const shopChartHeight = computed(() => chartHeightPx(shopItems.value.length))

const detailRows = computed(() =>
  detailDim.value === 'operator' ? operatorItems.value : shopItems.value,
)

/** 按榜单模式本地排序重排名 */
const sortedDetailRows = computed(() => {
  let rows = [...detailRows.value]
  const q = shopQuery.value.trim().toLowerCase()
  if (q && detailDim.value === 'shop') {
    rows = rows.filter((r) => {
      const name = String(r.shop_name || '').toLowerCase()
      const sid = String(r.shop_id || '').toLowerCase()
      return name.includes(q) || sid.includes(q)
    })
  }
  const field = rankMetric.value
  rows.sort((a, b) => Number(b[field] ?? 0) - Number(a[field] ?? 0))
  return rows.map((r, i) => ({ ...r, rank: i + 1 }))
})

const pagedDetailRows = computed(() => {
  const start = (detailPage.value - 1) * detailPageSize.value
  return sortedDetailRows.value.slice(start, start + detailPageSize.value)
})

function fmt(n: number, digits = 2) {
  return n.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtPct(n: number | null | undefined) {
  if (n == null || Number.isNaN(Number(n))) return '—'
  return `${Number(n).toFixed(2)}%`
}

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
}

watch([date, operatorFilter], () => {
  detailPage.value = 1
  void load()
})

watch([rankMetric, detailDim, detailPageSize, shopQuery], () => {
  detailPage.value = 1
})

onMounted(() => {
  void load()
  startPolling()
  setupChartInteractions()
  setTimeout(() => startChartWave(), 280)
  if (settleTimer) clearTimeout(settleTimer)
  settleTimer = setTimeout(() => {
    pageSettled.value = true
    settleTimer = null
  }, 1100)
})

onActivated(() => {
  if (pageSettled.value) {
    void load(true)
  }
  setupChartInteractions()
  startChartWave()
})

onDeactivated(() => {
  stopChartWave()
})

onUnmounted(() => {
  stopPolling()
  stopChartWave()
  unbindOpZoom?.()
  unbindShopZoom?.()
  if (settleTimer) {
    clearTimeout(settleTimer)
    settleTimer = null
  }
})

watch([operatorItems, shopItems, date, rankMetric, operatorFilter], setupChartInteractions)
</script>

<template>
  <div class="board" :class="{ 'is-page-settled': pageSettled }">
    <header class="hero hero-dark accent-blue fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · Mexico</p>
        <h1>今日榜单</h1>
        <p class="hero-desc">
          销售 · 毛利 · 订单排行 · 墨西哥业务日
          <span class="dot">·</span>
          {{ date || '—' }}
          <span class="dot">·</span>
          约每 {{ POLL_MS / 60000 }} 分钟刷新
        </p>
      </div>
      <div class="hero-right">
        <MexicoClock />
        <div class="hero-controls">
          <label class="field">
            <span>业务日</span>
            <input v-model="date" type="date" :max="mexicoTodayStr" />
          </label>
          <div class="seg-wrap" role="group" aria-label="排行维度">
            <button
              type="button"
              class="seg"
              :class="{ on: rankMetric === 'today_sales' }"
              @click="rankMetric = 'today_sales'"
            >
              销售额
            </button>
            <button
              type="button"
              class="seg"
              :class="{ on: rankMetric === 'today_profit' }"
              @click="rankMetric = 'today_profit'"
            >
              毛利
            </button>
            <button
              type="button"
              class="seg"
              :class="{ on: rankMetric === 'today_orders' }"
              @click="rankMetric = 'today_orders'"
            >
              订单
            </button>
          </div>
          <button type="button" class="btn btn-sm refresh" :disabled="loading" @click="load()">
            {{ loading ? '刷新中…' : '刷新' }}
          </button>
          <button type="button" class="btn btn-sm btn-primary" @click="openProfitDetail()">
            毛利明细
          </button>
        </div>
      </div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <p v-if="error" class="err fade-up">{{ error }}</p>

    <section v-if="summary.shops > 0" class="kpi-strip fade-up fade-up-d1">
      <div class="kpi">
        <span class="kpi-label">上榜店铺</span>
        <strong>{{ summary.shops }}</strong>
      </div>
      <div class="kpi">
        <span class="kpi-label">上榜运营</span>
        <strong>{{ summary.operators }}</strong>
      </div>
      <div class="kpi">
        <span class="kpi-label">合计销售额</span>
        <strong class="num">{{ fmt(summary.sales) }}</strong>
      </div>
      <div class="kpi">
        <span class="kpi-label">合计毛利</span>
        <strong class="num">{{ fmt(summary.profit) }}</strong>
      </div>
      <div class="kpi">
        <span class="kpi-label">合计订单</span>
        <strong>{{ summary.orders }}</strong>
      </div>
    </section>

    <section v-if="podium.length > 0" class="podium-section fade-up fade-up-d2">
      <div class="section-label">
        <h2>运营领奖台</h2>
        <span class="muted">按今日{{ metricLabel }} · 前三名</span>
      </div>
      <div class="podium">
        <article
          v-for="p in podiumVisual"
          :key="p.user_id"
          class="podium-card"
          :class="`place-${p.place}`"
        >
          <div class="confetti" aria-hidden="true">
            <span v-for="n in 18" :key="n" class="bit" :class="`p${n}`" />
          </div>
          <div class="podium-crown" :class="crownClass(p.place)" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="28" height="28" fill="currentColor">
              <path
                d="M3 18h18l-1.2-8.4a1 1 0 0 0-1.5-.7L14 12l-2-7a1 1 0 0 0-1.9 0l-2 7-4.3-3.1a1 1 0 0 0-1.5.7L3 18zm2.2-2h13.6l.6-4.2-3.4 2.4a1 1 0 0 1-1.4-.3L12 7.8l-2.6 6.1a1 1 0 0 1-1.4.3L4.6 11.8 5.2 16z"
              />
            </svg>
          </div>
          <div class="podium-place">NO.{{ p.place }}</div>
          <h3>{{ p.display_name }}</h3>
          <p class="muted">{{ p.shop_count || 0 }} 店绑定 · {{ p.today_orders }} 单</p>
          <p class="podium-value">
            <span class="muted">{{ metricLabel }}</span>
            <strong>{{ rankMetric === 'today_orders' ? Math.round(p.value).toLocaleString() : fmt(p.value) }}</strong>
          </p>
          <div class="podium-base" aria-hidden="true" />
        </article>
      </div>
    </section>

    <section class="charts fade-up fade-up-d3">
      <div class="chart-panel" @wheel.passive="pauseChartWave">
        <EChart
          v-if="operatorItems.length > 0"
          ref="operatorChartRef"
          :key="`op-${rankMetric}-${date}-${operatorFilter}`"
          :option="operatorChartOption"
          :height="operatorChartHeight"
        />
        <p v-else class="empty muted">暂无运营榜数据</p>
      </div>
      <div class="chart-panel" @wheel.passive="pauseChartWave">
        <EChart
          v-if="shopItems.length > 0"
          ref="shopChartRef"
          :key="`shop-${rankMetric}-${date}-${operatorFilter}`"
          :option="shopChartOption"
          :height="shopChartHeight"
        />
        <p v-else class="empty muted">暂无店铺榜数据</p>
      </div>
    </section>

    <section class="panel hourly-panel fade-up fade-up-d4" :class="{ 'is-loading': hourlyLoading }">
      <div class="panel-head">
        <div>
          <h2>时段订单分布</h2>
          <p class="muted tiny">
            业务日 {{ hourlyOrders?.date || date }} · {{ hourlyOrders?.timezone_label || '墨西哥城 (MX)' }} · 24 小时
          </p>
        </div>
        <div v-if="hourlyOrders" class="hourly-badges">
          <span class="hourly-badge peak">
            <em>峰值</em>
            {{ hourlyPeakLabel }}
            <strong>{{ hourlyOrders.peak_orders.toLocaleString() }}</strong> 单
          </span>
          <span
            v-if="hourlyOrders.min_hour != null && hourlyOrders.min_hour !== hourlyOrders.peak_hour"
            class="hourly-badge min"
          >
            <em>低谷</em>
            {{ hourlyMinLabel }}
            <strong>{{ hourlyOrders.min_orders.toLocaleString() }}</strong> 单
          </span>
          <span class="hourly-badge total">
            <em>合计</em>
            <strong>{{ hourlyOrders.total_orders.toLocaleString() }}</strong> 单
          </span>
        </div>
      </div>
      <div class="hourly-body">
        <div class="hourly-chart-wrap">
          <EChart
            v-if="hourlyOrders && hourlyOrders.tracked_orders > 0"
            :key="`hourly-${date}-${operatorFilter}-${hourlyOrders.date}`"
            :option="hourlyChartOption"
            height="300px"
          />
          <p v-else-if="!hourlyLoading" class="empty muted hourly-empty">
            暂无时段分布数据（需当日有效订单且含支付时间）
          </p>
        </div>
        <p v-if="hourlyOrders && hourlyOrders.untracked_orders > 0" class="hourly-foot muted tiny">
          {{ hourlyOrders.untracked_orders.toLocaleString() }} 单缺少可解析支付时间，未计入柱状图
        </p>
      </div>
    </section>

    <section class="panel fade-up fade-up-d5">
      <div class="panel-head">
        <div>
          <h2>榜单明细</h2>
          <p class="muted tiny">
            {{ detailDim === 'operator' ? '运营合计' : '单店明细' }} · 共
            {{ sortedDetailRows.length }} 条
          </p>
        </div>
        <div class="panel-tools">
          <button type="button" class="btn btn-sm btn-primary" @click="openProfitDetail()">
            毛利明细
          </button>
          <div class="seg-wrap" role="group" aria-label="榜单排序">
            <button type="button" class="seg" :class="{ on: rankMetric === 'today_sales' }" @click="rankMetric = 'today_sales'">销售榜</button>
            <button type="button" class="seg" :class="{ on: rankMetric === 'today_profit' }" @click="rankMetric = 'today_profit'">毛利榜</button>
            <button type="button" class="seg" :class="{ on: rankMetric === 'today_orders' }" @click="rankMetric = 'today_orders'">订单榜</button>
          </div>
          <div class="seg-wrap" role="group" aria-label="明细维度">
            <button
              type="button"
              class="seg"
              :class="{ on: detailDim === 'operator' }"
              @click="detailDim = 'operator'"
            >
              运营
            </button>
            <button
              type="button"
              class="seg"
              :class="{ on: detailDim === 'shop' }"
              @click="detailDim = 'shop'"
            >
              店铺
            </button>
          </div>
          <label v-if="detailDim === 'shop'" class="field compact">
            <span>店铺</span>
            <input
              v-model="shopQuery"
              type="search"
              placeholder="名称 / ID，如 tk-17"
              aria-label="按店铺名称或 ID 筛选"
            />
          </label>
          <label class="field compact">
            <span>运营</span>
            <select v-model="operatorFilter">
              <option value="">全部</option>
              <option
                v-for="op in operators"
                :key="op.user_id"
                :value="String(op.user_id)"
              >
                {{ op.display_name || op.username }}
              </option>
            </select>
          </label>
        </div>
      </div>

      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>排名</th>
              <th>运营</th>
              <th>类型</th>
              <th v-if="detailDim === 'shop'">店铺</th>
              <th v-else>绑定店</th>
              <th>销售额</th>
              <th>毛利</th>
              <th>毛利率</th>
              <th>退货率</th>
              <th>ROI</th>
              <th>订单</th>
              <th>客单价</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && sortedDetailRows.length === 0">
              <td colspan="11" class="muted">
                {{
                  shopQuery.trim() && detailDim === 'shop'
                    ? '没有匹配的店铺，请调整关键词'
                    : '暂无榜单数据（需有当日毛利）'
                }}
              </td>
            </tr>
            <tr
              v-for="r in pagedDetailRows"
              :key="
                detailDim === 'shop'
                  ? `${r.user_id}-${r.shop_id}`
                  : `op-${r.user_id}`
              "
              :class="{ 'podium-row': r.rank <= 3, [`r${r.rank}`]: r.rank <= 3 }"
            >
              <td>
                <span class="rank-cell">
                  <span
                    v-if="r.rank <= 3"
                    class="crown-mini"
                    :class="crownClass(r.rank)"
                    aria-hidden="true"
                  >
                    <svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor">
                      <path
                        d="M3 18h18l-1.2-8.4a1 1 0 0 0-1.5-.7L14 12l-2-7a1 1 0 0 0-1.9 0l-2 7-4.3-3.1a1 1 0 0 0-1.5.7L3 18zm2.2-2h13.6l.6-4.2-3.4 2.4a1 1 0 0 1-1.4-.3L12 7.8l-2.6 6.1a1 1 0 0 1-1.4.3L4.6 11.8 5.2 16z"
                      />
                    </svg>
                  </span>
                  <span class="rank" :class="{ top: r.rank <= 3 }">{{ r.rank }}</span>
                </span>
              </td>
              <td>
                <div class="strong">{{ r.display_name }}</div>
                <div class="muted tiny">{{ r.username }}</div>
              </td>
              <td>
                <span class="type-chip">{{ r.operator_type_label || '—' }}</span>
              </td>
              <td v-if="detailDim === 'shop'">
                <button
                  type="button"
                  class="shop-link"
                  @click="openProfitDetail(String(r.shop_id || ''))"
                >
                  <div>{{ r.shop_name }}</div>
                  <div class="muted mono tiny">{{ r.shop_id }}</div>
                </button>
              </td>
              <td v-else class="num">{{ r.shop_count ?? 0 }}</td>
              <td class="num">{{ fmt(r.today_sales) }}</td>
              <td class="num">{{ fmt(r.today_profit) }}</td>
              <td class="num">{{ fmt(r.profit_rate) }}%</td>
              <td class="num">{{ fmtPct(r.refund_rate) }}</td>
              <td class="num">{{ fmtPct(r.roi) }}</td>
              <td class="num">{{ r.today_orders }}</td>
              <td class="num">{{ fmt(r.avg_order_sales) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pagination
        v-model:page="detailPage"
        v-model:page-size="detailPageSize"
        :total="sortedDetailRows.length"
      />
    </section>

    <ProfitDetailDrawer
      v-model:open="profitDetailOpen"
      :biz-date="date"
      :shop-id="profitDetailShopId"
      :shop-options="profitShopOptions"
    />
  </div>
</template>

<style scoped>
.board {
  --board-ink: #1d1d1f;
  --board-soft: #86868b;
  --board-line: rgba(0, 0, 0, 0.08);
  --gold: #c9a227;
  --silver: #8e8e93;
  --bronze: #b08d57;
  padding-bottom: 8px;
}

.hero {
  position: relative;
  overflow: visible;
  border-radius: 14px;
  padding: 14px 18px;
  margin-bottom: 12px;
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  align-items: flex-end;
}

.hero-glow {
  position: absolute;
  inset: auto -20% -40% auto;
  width: 280px;
  height: 280px;
  background: radial-gradient(circle, rgba(0, 113, 227, 0.12), transparent 70%);
  pointer-events: none;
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
  max-width: 42em;
}

.dot {
  margin: 0 4px;
  opacity: 0.55;
}

.hero-right {
  position: relative;
  z-index: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
}

.hero-controls {
  position: relative;
  z-index: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--board-soft);
}

.field.compact span {
  display: none;
}

.field input,
.field select {
  min-height: 34px;
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 6px 10px;
  background: rgba(255, 255, 255, 0.88);
  color: var(--board-ink);
  text-transform: none;
  letter-spacing: 0;
  font-weight: 500;
  font-size: 13px;
}

.seg-wrap {
  display: inline-flex;
  padding: 3px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.7);
  border: 1px solid var(--board-line);
}

.seg {
  border: 0;
  background: transparent;
  padding: 7px 14px;
  font-size: 13px;
  font-weight: 500;
  color: var(--board-soft);
  border-radius: 9px;
  cursor: pointer;
  transition: background 0.2s var(--ease), color 0.2s var(--ease), transform 0.2s var(--ease);
}

.seg.on {
  background: var(--accent);
  color: #fff;
}

.seg:hover:not(.on) {
  color: var(--board-ink);
}

.refresh {
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid var(--board-line);
  color: var(--board-ink);
}

.kpi-strip {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}

.kpi {
  border-radius: 14px;
  border: 1px solid var(--board-line);
  background: var(--bg-elevated);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: transform 0.25s var(--ease);
}

.kpi:hover {
  transform: translateY(-2px);
}

.kpi-label {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--board-soft);
}

.kpi strong {
  font-size: 20px;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
}

.kpi .num {
  font-size: 17px;
}

.section-label {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.section-label h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.podium-section {
  margin-bottom: 14px;
}

.podium {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  align-items: end;
}

.podium-card {
  position: relative;
  border-radius: 16px;
  border: 1px solid var(--board-line);
  background: var(--bg-elevated);
  padding: 18px 16px 14px;
  text-align: center;
  overflow: hidden;
  will-change: transform;
}

.podium-card.place-1 {
  animation: podiumFloat 3.2s ease-in-out infinite;
  padding-top: 26px;
  background:
    linear-gradient(180deg, rgba(201, 162, 39, 0.14), transparent 48%),
    var(--bg-elevated);
  border-color: rgba(201, 162, 39, 0.35);
}
.podium-card.place-2 {
  animation: podiumFloat 3.6s ease-in-out infinite 0.35s;
  border-color: rgba(142, 142, 147, 0.35);
  background:
    linear-gradient(180deg, rgba(142, 142, 147, 0.12), transparent 48%),
    var(--bg-elevated);
}
.podium-card.place-3 {
  animation: podiumFloat 3.4s ease-in-out infinite 0.7s;
  border-color: rgba(176, 141, 87, 0.35);
  background:
    linear-gradient(180deg, rgba(176, 141, 87, 0.12), transparent 48%),
    var(--bg-elevated);
}

.podium-card:hover {
  animation-play-state: paused;
  transform: translateY(-6px);
}

.podium-crown {
  display: inline-flex;
  margin-bottom: 6px;
  transform-origin: 50% 70%;
}

.podium-crown.c1 {
  color: var(--gold);
  animation: crownPulse 2.4s ease-in-out infinite;
}
.podium-crown.c2 {
  color: var(--silver);
  animation: crownPulse 2.8s ease-in-out infinite 0.2s;
}
.podium-crown.c3 {
  color: var(--bronze);
  animation: crownPulse 2.6s ease-in-out infinite 0.4s;
}

@keyframes podiumFloat {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-7px);
  }
}

@keyframes crownPulse {
  0%,
  100% {
    transform: scale(1) rotate(-3deg);
    filter: drop-shadow(0 2px 2px rgba(0, 0, 0, 0.08));
  }
  50% {
    transform: scale(1.1) rotate(3deg);
    filter: drop-shadow(0 6px 10px rgba(201, 162, 39, 0.28));
  }
}

@keyframes podiumShine {
  0% {
    transform: translateX(-120%) skewX(-18deg);
    opacity: 0;
  }
  30% {
    opacity: 0.35;
  }
  100% {
    transform: translateX(160%) skewX(-18deg);
    opacity: 0;
  }
}

.podium-card::after {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  width: 40%;
  height: 100%;
  background: linear-gradient(
    90deg,
    transparent,
    rgba(255, 255, 255, 0.45),
    transparent
  );
  pointer-events: none;
  animation: podiumShine 4.5s ease-in-out infinite;
}

.podium-card.place-2::after {
  animation-delay: 0.8s;
}
.podium-card.place-3::after {
  animation-delay: 1.5s;
}

/* 持续撒花：必须用 top/大像素位移，% 位移相对自身高度几乎看不出 */
.confetti {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: none;
  z-index: 2;
}

.confetti .bit {
  position: absolute;
  top: -14px;
  display: block;
  width: 8px;
  height: 11px;
  border-radius: 2px;
  opacity: 0;
  will-change: transform, opacity;
  animation: confettiFall linear infinite;
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.25);
}

.place-1 .confetti .bit {
  background: #e4b93a;
}
.place-2 .confetti .bit {
  background: #b0b0b5;
}
.place-3 .confetti .bit {
  background: #c49a5c;
}

.confetti .bit:nth-child(odd) {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.confetti .bit:nth-child(3n) {
  width: 10px;
  height: 5px;
  border-radius: 1px;
}

.confetti .p1 { left: 6%; animation-duration: 2.8s; animation-delay: 0s; }
.confetti .p2 { left: 14%; animation-duration: 3.2s; animation-delay: 0.25s; background: #0071e3 !important; }
.confetti .p3 { left: 22%; animation-duration: 2.5s; animation-delay: 0.7s; }
.confetti .p4 { left: 30%; animation-duration: 3.4s; animation-delay: 0.15s; background: #34c759 !important; }
.confetti .p5 { left: 38%; animation-duration: 2.9s; animation-delay: 1s; }
.confetti .p6 { left: 46%; animation-duration: 3.1s; animation-delay: 0.45s; background: #ff9f0a !important; }
.confetti .p7 { left: 54%; animation-duration: 2.6s; animation-delay: 0.85s; }
.confetti .p8 { left: 62%; animation-duration: 3.5s; animation-delay: 0.1s; background: #ff375f !important; }
.confetti .p9 { left: 70%; animation-duration: 2.7s; animation-delay: 1.2s; }
.confetti .p10 { left: 78%; animation-duration: 3.3s; animation-delay: 1.5s; }
.confetti .p11 { left: 86%; animation-duration: 2.4s; animation-delay: 0.55s; background: #64d2ff !important; }
.confetti .p12 { left: 10%; animation-duration: 3.6s; animation-delay: 1.8s; }
.confetti .p13 { left: 50%; animation-duration: 2.55s; animation-delay: 2.1s; background: #bf5af2 !important; }
.confetti .p14 { left: 90%; animation-duration: 3s; animation-delay: 0.95s; }
.confetti .p15 { left: 26%; animation-duration: 2.75s; animation-delay: 0.35s; background: #ffd60a !important; }
.confetti .p16 { left: 66%; animation-duration: 3.15s; animation-delay: 1.65s; }
.confetti .p17 { left: 42%; animation-duration: 2.35s; animation-delay: 2.35s; background: #30d158 !important; }
.confetti .p18 { left: 82%; animation-duration: 2.95s; animation-delay: 0.6s; background: #ff6482 !important; }

@keyframes confettiFall {
  0% {
    transform: translate3d(0, 0, 0) rotate(0deg);
    opacity: 0;
  }
  6% {
    opacity: 1;
  }
  90% {
    opacity: 0.95;
  }
  100% {
    transform: translate3d(22px, 240px, 0) rotate(420deg);
    opacity: 0;
  }
}

.podium-card > :not(.confetti):not(.podium-base) {
  position: relative;
  z-index: 1;
}

.podium-card::after {
  z-index: 3;
}

@media (prefers-reduced-motion: reduce) {
  .podium-card,
  .podium-crown,
  .podium-card::after,
  .confetti .bit,
  .podium-row.r1,
  .podium-row.r2,
  .podium-row.r3 {
    animation: none !important;
  }
  .confetti .bit {
    opacity: 0.55;
    top: 18%;
    transform: none;
  }
  .confetti .p1 { top: 12%; }
  .confetti .p3 { top: 28%; }
  .confetti .p5 { top: 44%; }
  .confetti .p7 { top: 22%; }
  .confetti .p9 { top: 58%; }
}

.podium-place {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.12em;
  color: var(--board-soft);
  margin-bottom: 4px;
}

.podium-card h3 {
  margin: 0 0 4px;
  font-size: 17px;
  font-weight: 650;
  letter-spacing: -0.02em;
}

.podium-value {
  margin: 10px 0 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.podium-value strong {
  font-size: 22px;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
}

.podium-base {
  position: absolute;
  left: 12%;
  right: 12%;
  bottom: 0;
  height: 3px;
  border-radius: 3px 3px 0 0;
  opacity: 0.85;
}

.place-1 .podium-base {
  background: var(--gold);
}
.place-2 .podium-base {
  background: var(--silver);
}
.place-3 .podium-base {
  background: var(--bronze);
}

.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
  min-width: 0;
}

.chart-panel {
  border-radius: 16px;
  border: 1px solid var(--board-line);
  background: var(--bg-elevated);
  padding: 14px 10px 8px;
  min-height: 280px;
  min-width: 0;
  overflow: hidden;
}

.empty {
  display: grid;
  place-items: center;
  height: 400px;
  margin: 0;
}

.panel {
  border-radius: 16px;
  border: 1px solid var(--board-line);
  background: var(--bg-elevated);
  overflow: hidden;
}

.panel-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 16px 16px 12px;
  border-bottom: 1px solid var(--board-line);
  background: linear-gradient(180deg, #fbfbfd, #fff);
}

.panel-head h2 {
  margin: 0 0 2px;
  font-size: 16px;
  font-weight: 600;
}

.panel-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.table-wrap {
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
  background: #f7f8fa;
  font-weight: 600;
  font-size: 12px;
  color: var(--board-soft);
  letter-spacing: 0.02em;
}

.data-table tbody tr {
  transition: background 0.15s var(--ease);
}

.data-table tbody tr:hover {
  background: rgba(0, 113, 227, 0.03);
}

.podium-row {
  position: relative;
  overflow: hidden;
  isolation: isolate;
}

.podium-row.r1 {
  background: linear-gradient(
    110deg,
    rgba(201, 162, 39, 0.05) 0%,
    rgba(220, 208, 168, 0.11) 42%,
    rgba(201, 162, 39, 0.06) 68%,
    rgba(201, 162, 39, 0.05) 100%
  );
  background-size: 260% 100%;
  animation: tableWaterFlow 5.5s ease-in-out infinite;
  box-shadow: inset 3px 0 0 rgba(201, 162, 39, 0.75);
}
.podium-row.r2 {
  background: linear-gradient(
    110deg,
    rgba(142, 142, 147, 0.05) 0%,
    rgba(210, 210, 214, 0.12) 42%,
    rgba(142, 142, 147, 0.06) 68%,
    rgba(142, 142, 147, 0.05) 100%
  );
  background-size: 260% 100%;
  animation: tableWaterFlow 6s ease-in-out infinite 0.4s;
  box-shadow: inset 3px 0 0 rgba(174, 174, 178, 0.75);
}
.podium-row.r3 {
  background: linear-gradient(
    110deg,
    rgba(176, 141, 87, 0.05) 0%,
    rgba(216, 196, 170, 0.11) 42%,
    rgba(176, 141, 87, 0.06) 68%,
    rgba(176, 141, 87, 0.05) 100%
  );
  background-size: 260% 100%;
  animation: tableWaterFlow 5.8s ease-in-out infinite 0.8s;
  box-shadow: inset 3px 0 0 rgba(176, 141, 87, 0.75);
}

.podium-row td {
  background: transparent;
}

@keyframes tableWaterFlow {
  0%,
  100% {
    background-position: 0% 50%;
  }
  50% {
    background-position: 100% 50%;
  }
}

.rank-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.shop-link {
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
  font: inherit;
  transition: color 0.15s var(--ease);
}

.shop-link:hover {
  color: var(--accent);
}

.shop-link:hover .mono {
  color: var(--accent);
}

.crown-mini.c1 {
  color: var(--gold);
}
.crown-mini.c2 {
  color: var(--silver);
}
.crown-mini.c3 {
  color: var(--bronze);
}

.rank {
  display: inline-grid;
  place-items: center;
  min-width: 26px;
  height: 26px;
  padding: 0 4px;
  border-radius: 8px;
  background: #eef0f4;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.rank.top {
  background: rgba(0, 0, 0, 0.06);
}

.r1 .rank.top {
  background: rgba(201, 162, 39, 0.22);
  color: #8a6d10;
}
.r2 .rank.top {
  background: rgba(142, 142, 147, 0.22);
}
.r3 .rank.top {
  background: rgba(176, 141, 87, 0.22);
  color: #7a5c30;
}

.strong {
  font-weight: 600;
}

.tiny {
  font-size: 12px;
}

.type-chip {
  display: inline-flex;
  padding: 2px 8px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.04);
  font-size: 12px;
  color: #555;
}

.num {
  font-variant-numeric: tabular-nums;
  font-feature-settings: 'tnum';
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.err {
  color: #d70015;
  margin: 0 0 12px;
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
.fade-up-d4 {
  animation-delay: 0.24s;
}
.fade-up-d5 {
  animation-delay: 0.3s;
}

@media (max-width: 980px) {
  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .charts {
    grid-template-columns: 1fr;
  }
  .podium {
    grid-template-columns: 1fr;
  }
  .podium-card.place-1 {
    order: -1;
  }
}

@media (max-width: 640px) {
  .hero h1 {
    font-size: 24px;
  }
  .kpi-strip {
    grid-template-columns: 1fr 1fr;
  }
}

.hourly-panel.is-loading {
  opacity: 0.72;
}
.hourly-panel .panel-head {
  background: linear-gradient(180deg, rgba(0, 113, 227, 0.05) 0%, #fbfbfd 72%, #fff 100%);
}
.hourly-body {
  padding: 12px 16px 14px;
}
.hourly-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.hourly-badge {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  border: 1px solid transparent;
}
.hourly-badge em {
  font-style: normal;
  font-size: 10px;
  font-weight: 650;
  padding: 2px 6px;
  border-radius: 999px;
  color: #fff;
}
.hourly-badge strong {
  font-weight: 750;
}
.hourly-badge.peak {
  background: rgba(255, 59, 48, 0.08);
  border-color: rgba(255, 59, 48, 0.18);
  color: #c9342a;
}
.hourly-badge.peak em {
  background: #ff3b30;
}
.hourly-badge.min {
  background: rgba(0, 122, 255, 0.08);
  border-color: rgba(0, 122, 255, 0.18);
  color: #0066d6;
}
.hourly-badge.min em {
  background: #007aff;
}
.hourly-badge.total {
  background: rgba(0, 0, 0, 0.04);
  border-color: rgba(0, 0, 0, 0.08);
  color: var(--board-ink);
}
.hourly-badge.total em {
  background: #636366;
}
.hourly-chart-wrap {
  min-height: 300px;
}
.hourly-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 180px;
  margin: 0;
}
.hourly-foot {
  margin: 8px 0 0;
}
</style>
