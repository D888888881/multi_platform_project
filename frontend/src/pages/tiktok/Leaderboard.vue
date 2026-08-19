<script setup lang="ts">
import { computed, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import type { EChartsCoreOption } from 'echarts/core'
import EChart from '../../components/EChart.vue'
import MexicoClock from '../../components/MexicoClock.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type LeaderboardOperatorOption,
  type LeaderboardRow,
} from '../../api/client'
import { mexicoToday } from '../../time'

const POLL_MS = 8 * 60_000

const shopItems = ref<LeaderboardRow[]>([])
const operatorItems = ref<LeaderboardRow[]>([])
const operators = ref<LeaderboardOperatorOption[]>([])
const date = ref(mexicoToday())
const mexicoTodayStr = ref(mexicoToday())
const chartMetric = ref<'today_sales' | 'today_profit'>('today_sales')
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

const metricLabel = computed(() =>
  chartMetric.value === 'today_sales' ? '销售额' : '毛利',
)

const accentSales = '#0071e3'
const accentProfit = '#1b7a3d'
const podiumColors = ['#c9a227', '#8e8e93', '#b08d57'] as const
/** 榜图可视窗口：一屏约 10 条，其余滚轮/滑块查看 */
const CHART_WINDOW = 10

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
}

const podium = computed(() => {
  const field = chartMetric.value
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

function buildTopChart(
  rows: LeaderboardRow[],
  title: string,
  labelOf: (r: LeaderboardRow) => string,
): EChartsCoreOption {
  const field = chartMetric.value
  const barColor =
    chartMetric.value === 'today_sales' ? accentSales : accentProfit
  // 全量排序；图表类目从下到上，末尾为第 1 名（顶部）
  const ranked = [...rows]
    .sort((a, b) => Number(b[field] ?? 0) - Number(a[field] ?? 0))
    .map((r, i) => ({ ...r, chartRank: i + 1 }))
  const n = ranked.length
  const top = ranked.slice().reverse()
  const labels = top.map((r) => `${crownMark(r.chartRank)}${labelOf(r)}`)
  const values = top.map((r) => Number(r[field] ?? 0))
  const colors = top.map((r) => {
    if (r.chartRank <= 3) return podiumColors[r.chartRank - 1]
    return barColor
  })

  const window = Math.min(CHART_WINDOW, Math.max(n, 1))
  const startValue = Math.max(0, n - window)
  const endValue = Math.max(0, n - 1)
  const needZoom = n > CHART_WINDOW

  return {
    animationDuration: 650,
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
        const p = (params as Array<{ dataIndex: number; value: number }>)[0]
        if (!p) return ''
        const row = top[p.dataIndex]
        const crown =
          row.chartRank === 1 ? '♛ ' : row.chartRank === 2 ? '♛ ' : row.chartRank === 3 ? '♛ ' : ''
        const lines = [`${crown}#${row.chartRank}  ${row.display_name}`]
        if (row.shop_name) lines.push(row.shop_name)
        if (row.shop_count) lines.push(`绑定 ${row.shop_count} 店`)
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
            filterMode: 'empty',
            fillerColor: 'rgba(0, 113, 227, 0.12)',
            borderColor: 'rgba(0,0,0,0.08)',
            handleSize: 0,
            moveHandleSize: 8,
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
        width: 120,
        overflow: 'truncate',
        ellipsis: '…',
        formatter: (value: string) => value,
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
        data: values.map((v, i) => ({
          value: v,
          itemStyle: {
            color: colors[i],
            borderRadius: [0, 6, 6, 0],
          },
        })),
        barMaxWidth: 20,
        barCategoryGap: '28%',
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
  buildTopChart(shopItems.value, '店铺榜', (r) => {
    const name = r.shop_name || r.shop_id || ''
    // 过长店名截断，避免撑破图表框
    return name.length > 14 ? `${name.slice(0, 14)}…` : name
  }),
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

/** 按当前指标本地排序重排名，切换销售额/毛利不重请求 */
const sortedDetailRows = computed(() => {
  const field = chartMetric.value
  let rows = [...detailRows.value]
  const q = shopQuery.value.trim().toLowerCase()
  if (q && detailDim.value === 'shop') {
    rows = rows.filter((r) => {
      const name = String(r.shop_name || '').toLowerCase()
      const sid = String(r.shop_id || '').toLowerCase()
      return name.includes(q) || sid.includes(q)
    })
  }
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

watch([chartMetric, detailDim, detailPageSize, shopQuery], () => {
  detailPage.value = 1
})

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
  <div class="board" :class="{ 'is-page-settled': pageSettled }">
    <header class="hero fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · Mexico</p>
        <h1>今日榜单</h1>
        <p class="hero-desc">
          按运营合计与店铺表现排行 · 墨西哥业务日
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
          <div class="seg-wrap" role="group" aria-label="指标">
            <button
              type="button"
              class="seg"
              :class="{ on: chartMetric === 'today_sales' }"
              @click="chartMetric = 'today_sales'"
            >
              销售额
            </button>
            <button
              type="button"
              class="seg"
              :class="{ on: chartMetric === 'today_profit' }"
              @click="chartMetric = 'today_profit'"
            >
              毛利
            </button>
          </div>
          <button type="button" class="btn btn-sm refresh" :disabled="loading" @click="load()">
            {{ loading ? '刷新中…' : '刷新' }}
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
            <strong>{{ fmt(p.value) }}</strong>
          </p>
          <div class="podium-base" aria-hidden="true" />
        </article>
      </div>
    </section>

    <section class="charts fade-up fade-up-d3">
      <div class="chart-panel">
        <EChart
          v-if="operatorItems.length > 0"
          :key="`op-${chartMetric}-${date}-${operatorFilter}`"
          :option="operatorChartOption"
          :height="operatorChartHeight"
        />
        <p v-else class="empty muted">暂无运营榜数据</p>
      </div>
      <div class="chart-panel">
        <EChart
          v-if="shopItems.length > 0"
          :key="`shop-${chartMetric}-${date}-${operatorFilter}`"
          :option="shopChartOption"
          :height="shopChartHeight"
        />
        <p v-else class="empty muted">暂无店铺榜数据</p>
      </div>
    </section>

    <section class="panel fade-up fade-up-d4">
      <div class="panel-head">
        <div>
          <h2>榜单明细</h2>
          <p class="muted tiny">
            {{ detailDim === 'operator' ? '运营合计' : '单店明细' }} · 共
            {{ sortedDetailRows.length }} 条
          </p>
        </div>
        <div class="panel-tools">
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
              <th>订单</th>
              <th>客单价</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && sortedDetailRows.length === 0">
              <td colspan="9" class="muted">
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
                <div>{{ r.shop_name }}</div>
                <div class="muted mono tiny">{{ r.shop_id }}</div>
              </td>
              <td v-else class="num">{{ r.shop_count ?? 0 }}</td>
              <td class="num">{{ fmt(r.today_sales) }}</td>
              <td class="num">{{ fmt(r.today_profit) }}</td>
              <td class="num">{{ fmt(r.profit_rate) }}%</td>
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
  overflow: hidden;
  border-radius: 20px;
  padding: 22px 22px 18px;
  margin-bottom: 14px;
  background:
    radial-gradient(ellipse 80% 120% at 100% -20%, rgba(0, 113, 227, 0.16), transparent 55%),
    radial-gradient(ellipse 60% 80% at 0% 100%, rgba(52, 199, 89, 0.08), transparent 50%),
    linear-gradient(165deg, #fbfbfd 0%, #f0f3f8 100%);
  border: 1px solid var(--board-line);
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
  .confetti .bit {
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

.podium-row.r1 {
  background: rgba(201, 162, 39, 0.08);
}
.podium-row.r2 {
  background: rgba(142, 142, 147, 0.08);
}
.podium-row.r3 {
  background: rgba(176, 141, 87, 0.08);
}

.rank-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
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
</style>
