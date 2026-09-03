<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import EChart from '../../components/EChart.vue'
import type { EChartsCoreOption } from 'echarts/core'
import { api, type SupplyDashboardData, type TagDimensionRow } from '../../api/client'

const loading = ref(true)
const error = ref<string | null>(null)
const data = ref<SupplyDashboardData | null>(null)

function fmtMoney(n: number | null | undefined) {
  const v = Number(n) || 0
  if (v >= 10000) return `${(v / 10000).toFixed(2)} 万`
  return v.toLocaleString(undefined, { maximumFractionDigits: 0 })
}

function tagRows(map: Record<string, TagDimensionRow> | undefined, order?: string[]) {
  const entries = Object.entries(map || {})
  if (!order?.length) {
    return entries
      .map(([tag, row]) => ({ tag, ...row }))
      .sort((a, b) => b.value - a.value || b.units - a.units)
  }
  const used = new Set<string>()
  const rows = order
    .filter((tag) => map?.[tag])
    .map((tag) => {
      used.add(tag)
      return { tag, ...(map![tag] as TagDimensionRow) }
    })
  for (const [tag, row] of entries) {
    if (used.has(tag)) continue
    rows.push({ tag, ...row })
  }
  return rows
}

async function load() {
  loading.value = true
  error.value = null
  try {
    data.value = await api.supplyDashboard()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

const inv = computed(() => data.value?.inventory)
const link = computed(() => data.value?.link_health)

const wh = computed(() => inv.value?.warehouse_avail)
const whValue = computed(() => inv.value?.warehouse_value)
const warehouseSlots = computed(() => {
  const slots = inv.value?.warehouse_slots
  if (slots?.length) return slots
  const labels: Record<string, string> = {
    langex: '蓝舸',
    liulin: '刘林货盘',
    liulin2: '刘林2号货盘',
    sun: '孙总货盘',
    mz2: '美妆2号货盘',
    mz3: '美妆3号货盘',
  }
  return Object.entries(wh.value || {}).map(([key, avail]) => ({
    key,
    label: labels[key] || key,
    avail: Number(avail) || 0,
    value: Number(whValue.value?.[key]) || 0,
  }))
})
const salesTagRows = computed(() =>
  tagRows(data.value?.tag_dimensions?.by_sales_tag || inv.value?.by_sales_tag_detail),
)
const productTagRows = computed(() =>
  tagRows(
    data.value?.tag_dimensions?.by_product_tag || inv.value?.by_product_tag,
    data.value?.tag_dimensions?.custom_product_tags || inv.value?.custom_product_tags,
  ),
)

const whUnitsChart = computed<EChartsCoreOption>(() => {
  const slots = warehouseSlots.value
  if (!slots.length) return { title: { text: '暂无', left: 'center', top: 'center', textStyle: { color: '#86868b', fontSize: 13 } } }
  return {
    color: ['#34c759', '#0071e3', '#5856d6', '#ff6482', '#ff9f0a', '#8e8e93'],
    tooltip: { trigger: 'item', formatter: '{b}<br/>{c} 件 ({d}%)' },
    legend: { bottom: 0, textStyle: { fontSize: 10 }, type: 'scroll' },
    series: [{
      type: 'pie',
      radius: ['46%', '72%'],
      center: ['50%', '44%'],
      itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
      label: { formatter: '{b}\n{c}', fontSize: 10 },
      data: slots.filter((d) => d.avail > 0).map((d) => ({ name: d.label, value: d.avail })),
    }],
  }
})

const whValueChart = computed<EChartsCoreOption>(() => {
  const slots = warehouseSlots.value
  if (!slots.length) return { title: { text: '暂无货值', left: 'center', top: 'center', textStyle: { color: '#86868b', fontSize: 13 } } }
  return {
    color: ['#34c759', '#0071e3', '#5856d6', '#ff6482', '#ff9f0a', '#8e8e93'],
    tooltip: { trigger: 'item', formatter: (p: { name?: string; value?: number; percent?: number }) => `${p.name}<br/>¥${fmtMoney(p.value)} (${p.percent}%)` },
    legend: { bottom: 0, textStyle: { fontSize: 10 }, type: 'scroll' },
    series: [{
      type: 'pie',
      radius: ['46%', '72%'],
      center: ['50%', '44%'],
      itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
      label: { formatter: (p: { name?: string; percent?: number }) => `${p.name}\n${p.percent}%`, fontSize: 10 },
      data: slots.filter((d) => d.value > 0).map((d) => ({ name: d.label, value: d.value })),
    }],
  }
})

const tagChart = computed<EChartsCoreOption>(() => {
  const tags = inv.value?.by_sales_tag || {}
  const entries = Object.entries(tags)
  if (!entries.length) {
    return { title: { text: '暂无数据', left: 'center', top: 'center', textStyle: { color: '#86868b', fontSize: 13 } } }
  }
  return {
    color: ['#0071e3', '#34c759', '#ff9f0a', '#ff3b30', '#5856d6', '#8e8e93'],
    tooltip: { trigger: 'item' },
    legend: { bottom: 0, textStyle: { fontSize: 11 } },
    series: [
      {
        type: 'pie',
        radius: ['42%', '68%'],
        center: ['50%', '44%'],
        itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
        label: { show: false },
        data: entries.map(([name, value]) => ({ name, value })),
      },
    ],
  }
})

const daysChart = computed<EChartsCoreOption>(() => {
  const b = inv.value?.days_left_buckets || {}
  return {
    color: ['#0071e3'],
    tooltip: { trigger: 'axis' },
    grid: { left: 48, right: 16, top: 24, bottom: 32 },
    xAxis: {
      type: 'category',
      data: ['≤3天', '4-7天', '8-30天', '>30天'],
      axisLabel: { color: '#86868b', fontSize: 11 },
      axisLine: { lineStyle: { color: 'rgba(0,0,0,0.08)' } },
    },
    yAxis: {
      type: 'value',
      axisLabel: { color: '#86868b', fontSize: 11 },
      splitLine: { lineStyle: { color: 'rgba(0,0,0,0.05)' } },
    },
    series: [
      {
        type: 'bar',
        barWidth: '46%',
        itemStyle: { borderRadius: [6, 6, 0, 0] },
        data: [b.le3 ?? 0, b['4_7'] ?? 0, b['8_30'] ?? 0, b.gt30 ?? 0],
      },
    ],
  }
})

onMounted(() => void load())
</script>

<template>
  <div class="supply">
    <header class="hero hero-dark accent-blue">
      <div class="hero-copy">
        <p class="eyebrow">Supply Chain</p>
        <h1>供应链仪表盘</h1>
        <p class="hero-desc">真库存、可卖天数与补货风险 · 与防超卖指标同源</p>
      </div>
      <div class="hero-actions">
        <RouterLink class="btn btn-sm" to="/app/tiktok/oversell">防超卖</RouterLink>
        <button type="button" class="btn btn-sm btn-primary" :disabled="loading" @click="load">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <p v-if="error" class="err">{{ error }}</p>

    <div v-if="loading && !data" class="skeleton">
      <div v-for="n in 4" :key="n" class="sk-card" />
    </div>

    <p v-else-if="!loading && !inv" class="empty">暂无库存指标，请先运行防超卖同步。</p>

    <template v-else-if="inv">
      <section class="kpi-strip">
        <article class="kpi accent-purple">
          <span class="kpi-label">库存货值</span>
          <strong class="kpi-value">¥{{ fmtMoney(inv.inventory_value) }}</strong>
          <span class="kpi-foot">按采购+头程 × 真库存 · 已维护成本 {{ inv.sku_with_price ?? 0 }} SKU</span>
        </article>
        <article class="kpi accent-blue">
          <span class="kpi-label">真库存</span>
          <strong class="kpi-value">{{ (inv.total_avail ?? 0).toLocaleString() }}</strong>
          <span class="kpi-foot">六货盘合计（件）</span>
        </article>
        <article class="kpi accent-amber">
          <span class="kpi-label">低库存 SKU</span>
          <strong class="kpi-value">{{ inv.low_stock_sku }}</strong>
          <span class="kpi-foot">可卖 ≤7 天 · 紧急 {{ inv.urgent_stock_sku }}</span>
        </article>
        <article class="kpi accent-red">
          <span class="kpi-label">断货 / 积压</span>
          <strong class="kpi-value">{{ inv.stockout_open }} / {{ inv.backlog_sku }}</strong>
          <span class="kpi-foot">断货中 · 滞销/清尾</span>
        </article>
      </section>

      <section class="inventory-overview panel">
        <div class="panel-head">
          <div>
            <h2>库存概览</h2>
            <p class="muted">六货盘件数与货值（采购+头程口径）· 左侧件数 / 右侧货值</p>
          </div>
        </div>
        <div class="inv-grid">
          <div class="inv-chart">
            <h3>件数分布</h3>
            <EChart :option="whUnitsChart" height="240px" />
            <ul class="wh-table">
              <li v-for="s in warehouseSlots" :key="`u-${s.key}`">
                <span>{{ s.label }}</span><strong>{{ s.avail.toLocaleString() }} 件</strong>
              </li>
            </ul>
          </div>
          <div class="inv-chart">
            <h3>货值分布</h3>
            <EChart :option="whValueChart" height="240px" />
            <ul class="wh-table">
              <li v-for="s in warehouseSlots" :key="`v-${s.key}`">
                <span>{{ s.label }}</span><strong>¥{{ fmtMoney(s.value) }}</strong>
              </li>
            </ul>
          </div>
          <div class="inv-summary">
            <div class="sum-card">
              <span>总货值</span>
              <strong>¥{{ fmtMoney(inv.inventory_value) }}</strong>
            </div>
            <div class="sum-card">
              <span>总件数</span>
              <strong>{{ (inv.total_avail ?? 0).toLocaleString() }}</strong>
            </div>
            <div class="sum-card warn" v-if="inv.urgent_stock_sku">
              <span>紧急补货</span>
              <strong>{{ inv.urgent_stock_sku }} SKU</strong>
              <em>可卖 ≤3 天</em>
            </div>
            <div class="sum-card" v-if="inv.last_stock_sync">
              <span>最近同步</span>
              <strong class="tiny">{{ inv.last_stock_sync.source }}</strong>
            </div>
          </div>
        </div>
      </section>

      <section v-if="link" class="link-bar">
        <span>映射待处理 <strong>{{ link.pending_map_lines }}</strong></span>
        <span>跨店冲突 <strong>{{ link.cross_shop_conflict_rows }}</strong></span>
        <RouterLink to="/app/tiktok/config/seller-sku-maps">卖家 SKU 映射 →</RouterLink>
      </section>

      <section class="tag-dimensions">
        <div class="panel">
          <div class="panel-head">
            <div>
              <h2>系统销量标签</h2>
              <p class="muted">防超卖自动计算 · 畅销 / 正常 / 滞销</p>
            </div>
          </div>
          <div class="table-wrap">
            <table class="data-table dim-table">
              <thead>
                <tr>
                  <th>标签</th>
                  <th class="num">SKU</th>
                  <th class="num">库存件</th>
                  <th class="num">货值 ¥</th>
                  <th class="num">近7日销量</th>
                  <th class="num">加权 V 合计</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!salesTagRows.length"><td colspan="6" class="empty-cell">暂无数据</td></tr>
                <tr v-for="r in salesTagRows" :key="`st-${r.tag}`">
                  <td><span class="tag sys">{{ r.tag }}</span></td>
                  <td class="num">{{ r.sku_count }}</td>
                  <td class="num">{{ r.units.toLocaleString() }}</td>
                  <td class="num">{{ fmtMoney(r.value) }}</td>
                  <td class="num">{{ r.sold_7d.toLocaleString() }}</td>
                  <td class="num">{{ r.v_sum.toFixed(1) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head">
            <div>
              <h2>产品自定义标签</h2>
              <p class="muted">来自产品信息 · 空值记为「未匹配」</p>
            </div>
            <RouterLink class="link-more" to="/app/tiktok/profit/config">维护标签 →</RouterLink>
          </div>
          <div class="table-wrap">
            <table class="data-table dim-table">
              <thead>
                <tr>
                  <th>标签</th>
                  <th class="num">SKU</th>
                  <th class="num">库存件</th>
                  <th class="num">货值 ¥</th>
                  <th class="num">近7日销量</th>
                  <th class="num">加权 V 合计</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!productTagRows.length"><td colspan="6" class="empty-cell">暂无数据</td></tr>
                <tr v-for="r in productTagRows" :key="`pt-${r.tag}`">
                  <td>
                    <span class="tag" :class="{ custom: r.tag !== '未匹配', muted: r.tag === '未匹配' }">{{ r.tag }}</span>
                  </td>
                  <td class="num">{{ r.sku_count }}</td>
                  <td class="num">{{ r.units.toLocaleString() }}</td>
                  <td class="num">{{ fmtMoney(r.value) }}</td>
                  <td class="num">{{ r.sold_7d.toLocaleString() }}</td>
                  <td class="num">{{ r.v_sum.toFixed(1) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section class="charts">
        <div class="panel chart-panel">
          <div class="panel-head"><h2>系统标签 SKU 数</h2></div>
          <EChart :option="tagChart" height="260px" />
        </div>
        <div class="panel chart-panel">
          <div class="panel-head"><h2>可卖天数分布</h2></div>
          <EChart :option="daysChart" height="260px" />
        </div>
      </section>

      <section class="tables">
        <div class="panel">
          <div class="panel-head">
            <h2>可卖天数最短</h2>
            <span class="muted">Top 20</span>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr><th>本地 SKU</th><th>天数</th><th>库存</th><th>系统标签</th><th>产品标签</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in data?.top_low_days || []" :key="r.local_sku">
                  <td>
                    <RouterLink class="sku-link" :to="`/app/tiktok/sku-360?q=${encodeURIComponent(r.local_sku)}`">
                      {{ r.local_sku }}
                    </RouterLink>
                  </td>
                  <td class="num warn-cell">{{ Number(r.days_left).toFixed(1) }}</td>
                  <td class="num">{{ r.avail ?? '—' }}</td>
                  <td><span class="tag sys">{{ r.sales_tag || '—' }}</span></td>
                  <td><span class="tag" :class="{ muted: r.product_tag === '未匹配' }">{{ r.product_tag || '未匹配' }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head">
            <h2>加权日销最高</h2>
            <span class="muted">Top 20</span>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr><th>本地 SKU</th><th>V</th><th>天数</th><th>库存</th><th>产品标签</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in data?.top_daily_sales || []" :key="r.local_sku">
                  <td>
                    <RouterLink class="sku-link" :to="`/app/tiktok/sku-360?q=${encodeURIComponent(r.local_sku)}`">
                      {{ r.local_sku }}
                    </RouterLink>
                  </td>
                  <td class="num">{{ r.v != null ? Number(r.v).toFixed(1) : '—' }}</td>
                  <td class="num">{{ r.days_left != null ? Number(r.days_left).toFixed(1) : '—' }}</td>
                  <td class="num">{{ r.avail ?? '—' }}</td>
                  <td><span class="tag" :class="{ muted: r.product_tag === '未匹配' }">{{ r.product_tag || '未匹配' }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.supply {
  --board-line: rgba(0, 0, 0, 0.08);
  --board-soft: #86868b;
  padding: 0 0 40px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
}
.hero {
  position: relative;
  overflow: hidden;
  border-radius: 20px;
  padding: 22px;
  margin-bottom: 16px;
  background:
    radial-gradient(ellipse 80% 120% at 100% -20%, rgba(255, 149, 0, 0.12), transparent 55%),
    linear-gradient(165deg, #fbfbfd 0%, #eef2f7 100%);
  border: 1px solid var(--board-line);
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
}
.hero-glow {
  position: absolute;
  inset: auto -18% -45% auto;
  width: 240px;
  height: 240px;
  background: radial-gradient(circle, rgba(255, 149, 0, 0.12), transparent 70%);
  pointer-events: none;
}
.hero-copy { position: relative; z-index: 1; }
.eyebrow {
  margin: 0 0 4px;
  font-size: 11px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--board-soft);
}
.hero h1 { margin: 0 0 6px; font-size: 26px; font-weight: 650; letter-spacing: -0.03em; }
.hero-desc { margin: 0; font-size: 13px; color: var(--board-soft); }
.hero-actions { position: relative; z-index: 1; display: flex; gap: 8px; }
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}
.kpi {
  background: #fff;
  border: 1px solid var(--board-line);
  border-radius: 16px;
  padding: 16px 18px;
  position: relative;
  overflow: hidden;
}
.kpi::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: #0071e3;
}
.kpi.accent-purple::before { background: #5856d6; }
.kpi.accent-amber::before { background: #ff9f0a; }
.kpi.accent-red::before { background: #ff3b30; }
.kpi.accent-green::before { background: #34c759; }
.inventory-overview {
  margin-bottom: 14px;
  padding-bottom: 12px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  overflow: hidden;
  box-sizing: border-box;
}
.inv-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, min(200px, 100%));
  gap: 12px;
  padding: 0 14px 14px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
}
.inv-chart {
  min-width: 0;
  width: 100%;
}
.inv-chart :deep(.echart) {
  width: 100% !important;
}
.inv-chart h3 { margin: 0 0 4px; font-size: 13px; font-weight: 600; color: var(--board-soft); }
.wh-table { list-style: none; margin: 8px 0 0; padding: 0; }
.wh-table li {
  display: flex;
  justify-content: space-between;
  padding: 6px 0;
  font-size: 12px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}
.wh-table li:last-child { border-bottom: none; }
.wh-table span { color: var(--board-soft); }
.wh-table strong { font-variant-numeric: tabular-nums; }
.inv-summary {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
}
.sum-card {
  background: #f5f5f7;
  border-radius: 12px;
  padding: 12px 14px;
}
.sum-card span { display: block; font-size: 11px; color: var(--board-soft); }
.sum-card strong { display: block; margin-top: 4px; font-size: 20px; font-weight: 650; }
.sum-card em { display: block; margin-top: 2px; font-size: 10px; color: var(--board-soft); font-style: normal; }
.sum-card.warn { background: #fff4e5; }
.sum-card .tiny { font-size: 13px; font-weight: 600; }
.tag-dimensions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  margin-bottom: 14px;
}
.dim-table th.num, .dim-table td.num { text-align: right; }
.tag.sys { background: #e8f2ff; color: #0071e3; }
.tag.custom { background: #edfbf3; color: #248a3d; }
.tag.muted { background: #f5f5f7; color: #86868b; }
.empty-cell { text-align: center; color: var(--board-soft); padding: 20px !important; }
.link-more { font-size: 12px; color: #0071e3; text-decoration: none; }
.panel-head .muted { margin: 4px 0 0; font-size: 11px; }
.kpi-label { display: block; font-size: 12px; color: var(--board-soft); margin-bottom: 8px; }
.kpi-value { display: block; font-size: 24px; font-weight: 650; letter-spacing: -0.02em; }
.kpi-foot { display: block; margin-top: 6px; font-size: 11px; color: var(--board-soft); }
.wh-row { font-size: 20px; font-variant-numeric: tabular-nums; }
.wh-row .sep { margin: 0 4px; color: #c7c7cc; font-weight: 400; }
.link-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  padding: 12px 16px;
  margin-bottom: 16px;
  background: #fff;
  border: 1px solid var(--board-line);
  border-radius: 12px;
  font-size: 13px;
  color: var(--board-soft);
}
.link-bar strong { color: #1d1d1f; margin-left: 4px; }
.link-bar a { margin-left: auto; color: #0071e3; text-decoration: none; font-weight: 500; }
.charts {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  margin-bottom: 14px;
}
.tables {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.panel {
  background: #fff;
  border: 1px solid var(--board-line);
  border-radius: 16px;
  overflow: hidden;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  padding: 14px 16px 0;
}
.panel-head h2 { margin: 0; font-size: 15px; font-weight: 600; }
.chart-panel { padding-bottom: 8px; }
.table-wrap { overflow-x: auto; padding: 8px 12px 12px; }
.data-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.data-table th {
  text-align: left;
  padding: 8px 10px;
  font-size: 11px;
  color: var(--board-soft);
  font-weight: 500;
  border-bottom: 1px solid var(--board-line);
}
.data-table td { padding: 10px; border-bottom: 1px solid rgba(0, 0, 0, 0.04); }
.data-table tr:last-child td { border-bottom: none; }
.num { font-variant-numeric: tabular-nums; }
.warn-cell { color: #ff3b30; font-weight: 600; }
.sku-link { color: #0071e3; text-decoration: none; font-family: ui-monospace, monospace; font-size: 12px; }
.sku-link:hover { text-decoration: underline; }
.tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  background: #f5f5f7;
  font-size: 11px;
}
.skeleton { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
.sk-card {
  height: 96px;
  border-radius: 16px;
  background: linear-gradient(90deg, #f0f0f2 25%, #fafafa 50%, #f0f0f2 75%);
  background-size: 200% 100%;
  animation: shimmer 1.2s infinite;
}
@keyframes shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}
.err { color: #ff3b30; margin-bottom: 12px; }
.empty {
  padding: 32px;
  text-align: center;
  color: var(--board-soft);
  background: #fff;
  border: 1px dashed var(--board-line);
  border-radius: 16px;
}
.muted { color: var(--board-soft); font-size: 12px; }
.btn {
  display: inline-flex;
  align-items: center;
  padding: 8px 14px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  border: 1px solid var(--board-line);
  background: #fff;
  color: #1d1d1f;
  cursor: pointer;
}
.btn-primary { background: #0071e3; border-color: #0071e3; color: #fff; }
.btn-sm { padding: 6px 12px; font-size: 12px; }
.btn:disabled { opacity: 0.6; cursor: not-allowed; }
@media (max-width: 1280px) {
  .inv-grid {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
  .inv-summary {
    grid-column: 1 / -1;
    flex-direction: row;
    flex-wrap: wrap;
  }
  .inv-summary .sum-card {
    flex: 1 1 160px;
  }
}
@media (max-width: 1024px) {
  .kpi-strip, .charts, .tables, .tag-dimensions, .skeleton { grid-template-columns: 1fr 1fr; }
  .inv-grid { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .kpi-strip, .charts, .tables, .tag-dimensions, .skeleton { grid-template-columns: 1fr; }
}
</style>
