<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, RouterLink } from 'vue-router'
import { api, ApiRequestError, type Sku360Data } from '../../api/client'

const route = useRoute()
const q = ref(String(route.query.q || route.query.local_sku || ''))
const qDraft = ref(q.value)
const loading = ref(false)
const error = ref<string | null>(null)
const data = ref<Sku360Data | null>(null)

const metrics = computed(() => data.value?.metrics)
const stock = computed(() => data.value?.stock)

async function load() {
  const sku = q.value.trim()
  if (!sku) {
    data.value = null
    return
  }
  loading.value = true
  error.value = null
  try {
    data.value = await api.sku360(sku)
  } catch (e) {
    error.value =
      e instanceof ApiRequestError
        ? e.message
        : e instanceof Error
          ? e.message
          : '加载失败'
    data.value = null
  } finally {
    loading.value = false
  }
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
  void load()
}

function fmtNum(v: number | null | undefined, digits = 1) {
  if (v == null || Number.isNaN(v)) return '—'
  return Number(v).toFixed(digits)
}

watch(
  () => route.query.q,
  (v) => {
    if (typeof v === 'string' && v && v !== q.value) {
      q.value = v
      qDraft.value = v
      void load()
    }
  },
)

onMounted(() => {
  if (q.value) void load()
})
</script>

<template>
  <div class="sku360">
    <header class="hero hero-dark accent-purple">
      <div class="hero-copy">
        <p class="eyebrow">SKU 360</p>
        <h1>{{ data?.local_sku || '单 SKU 全景' }}</h1>
        <p v-if="data?.product_info?.product_name" class="hero-sub">
          {{ data.product_info.product_name }}
        </p>
        <p class="hero-desc">
          <template v-if="data?.product_info?.product_tag">
            <span
              class="product-tag"
              :class="{ muted: data.product_info.product_tag === '未匹配' }"
            >
              {{ data.product_info.product_tag }}
            </span>
            ·
          </template>
          <template v-if="data?.product_info?.warehouse_source">
            <span class="muted">{{ data.product_info.warehouse_source }}</span>
            ·
          </template>
          销量指标 · 三仓库存 · 映射 · 链接 · 毛利
        </p>
      </div>
      <div v-if="data?.stockout_open" class="badge-warn">断货中</div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <form class="search-bar" @submit="onSearch">
      <input v-model="qDraft" type="search" placeholder="输入本地 SKU" />
      <button type="submit" class="btn btn-sm btn-primary" :disabled="loading">查询</button>
    </form>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-else-if="!loading && q && !data" class="hint">未找到该 SKU，或不在产品信息/产品管理白名单内</p>
    <div v-if="loading" class="skeleton">
      <div v-for="n in 4" :key="n" class="sk-card" />
    </div>

    <template v-else-if="data">
      <section class="kpi-strip">
        <article class="kpi accent-blue">
          <span class="kpi-label">加权日销 V</span>
          <strong class="kpi-value">{{ fmtNum(metrics?.v) }}</strong>
          <span class="kpi-foot">{{ metrics?.sales_tag || '—' }} · {{ metrics?.life_tag || '—' }}</span>
        </article>
        <article class="kpi accent-amber">
          <span class="kpi-label">可卖天数</span>
          <strong class="kpi-value">{{ fmtNum(metrics?.days_left) }}</strong>
          <span class="kpi-foot">真库存 {{ metrics?.avail ?? '—' }}</span>
        </article>
        <article class="kpi accent-green">
          <span class="kpi-label">近 7 日毛利</span>
          <strong class="kpi-value">{{ fmtNum(data.profit_7d.profit, 0) }}</strong>
          <span class="kpi-foot">销 {{ fmtNum(data.profit_7d.sales, 0) }} · {{ data.profit_7d.orders }} 单</span>
        </article>
        <article class="kpi">
          <span class="kpi-label">今日订单</span>
          <strong class="kpi-value">{{ data.orders_today.lines }}</strong>
          <span class="kpi-foot">件数 {{ data.orders_today.qty }}</span>
        </article>
      </section>

      <section v-if="stock" class="wh-bar">
        <span>蓝舸 <strong>{{ stock.langex_avail ?? 0 }}</strong></span>
        <span>领星 <strong>{{ stock.lingxing_avail ?? 0 }}</strong></span>
        <span>芯宏 <strong>{{ stock.xinhong_avail ?? 0 }}</strong></span>
        <span class="muted">合计 {{ stock.avail ?? 0 }}</span>
      </section>

      <section class="metrics-row" v-if="metrics">
        <div class="metric-pill">近3天 {{ metrics.sold_3d ?? 0 }}</div>
        <div class="metric-pill">近7天 {{ metrics.sold_7d ?? 0 }}</div>
        <div class="metric-pill" :class="{ on: metrics.is_stockout }">断货标记</div>
        <div class="metric-pill" :class="{ on: metrics.is_clearance }">清仓标记</div>
      </section>

      <section class="tables">
        <div class="panel">
          <div class="panel-head"><h2>卖家 SKU 映射</h2></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>店铺</th><th>卖家 SKU</th><th>命中</th></tr></thead>
              <tbody>
                <tr v-if="!data.seller_maps.length"><td colspan="3" class="empty-cell">无映射</td></tr>
                <tr v-for="(m, i) in data.seller_maps" :key="i">
                  <td>{{ m.shop_id }}</td>
                  <td class="mono">{{ m.seller_sku }}</td>
                  <td class="num">{{ m.hits }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><h2>TikTok 链接</h2></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>店铺</th><th>卖家 SKU</th><th>标题</th><th>匹配</th></tr></thead>
              <tbody>
                <tr v-if="!data.listings.length"><td colspan="4" class="empty-cell">无活跃链接</td></tr>
                <tr v-for="(m, i) in data.listings" :key="i">
                  <td>{{ m.shop_id }}</td>
                  <td class="mono">{{ m.seller_sku }}</td>
                  <td class="title-cell">{{ m.product_title || '—' }}</td>
                  <td><span class="tag">{{ m.match_source || '—' }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <nav class="footer-links">
        <RouterLink :to="`/app/tiktok/oversell/skus?local_sku=${encodeURIComponent(data.local_sku)}`">
          SKU 链接详情
        </RouterLink>
        <RouterLink to="/app/tiktok/config/seller-sku-maps">卖家 SKU 映射</RouterLink>
        <RouterLink to="/app/tiktok/supply">供应链仪表盘</RouterLink>
      </nav>
    </template>

    <p v-else-if="!q" class="hint">输入本地 SKU 后查询</p>
  </div>
</template>

<style scoped>
.sku360 {
  --board-line: rgba(0, 0, 0, 0.08);
  --board-soft: #86868b;
  padding: 20px 24px 40px;
}
.hero {
  position: relative;
  overflow: hidden;
  border-radius: 20px;
  padding: 22px;
  margin-bottom: 14px;
  background:
    radial-gradient(ellipse 80% 120% at 100% -20%, rgba(88, 86, 214, 0.12), transparent 55%),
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
  background: radial-gradient(circle, rgba(88, 86, 214, 0.1), transparent 70%);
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
.hero h1 {
  margin: 0 0 6px;
  font-size: 22px;
  font-weight: 650;
  letter-spacing: -0.02em;
  font-family: ui-monospace, monospace;
}
.hero-desc { margin: 0; font-size: 13px; color: var(--board-soft); }
.hero-sub {
  margin: 0 0 4px;
  font-size: 15px;
  color: #1d1d1f;
}
.product-tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 12px;
  background: rgba(88, 86, 214, 0.12);
  color: #5856d6;
  vertical-align: middle;
}
.product-tag.muted {
  background: #f5f5f7;
  color: #86868b;
}
.badge-warn {
  position: relative;
  z-index: 1;
  padding: 6px 12px;
  border-radius: 999px;
  background: #fff0f0;
  color: #b42318;
  font-size: 12px;
  font-weight: 600;
}
.search-bar {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
  max-width: 480px;
}
.search-bar input {
  flex: 1;
  padding: 10px 14px;
  border: 1px solid var(--board-line);
  border-radius: 12px;
  font-size: 14px;
  background: #fff;
}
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
  background: #8e8e93;
}
.kpi.accent-blue::before { background: #0071e3; }
.kpi.accent-amber::before { background: #ff9f0a; }
.kpi.accent-green::before { background: #34c759; }
.kpi-label { display: block; font-size: 12px; color: var(--board-soft); margin-bottom: 8px; }
.kpi-value { display: block; font-size: 24px; font-weight: 650; }
.kpi-foot { display: block; margin-top: 6px; font-size: 11px; color: var(--board-soft); }
.wh-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 12px 16px;
  margin-bottom: 12px;
  background: #fff;
  border: 1px solid var(--board-line);
  border-radius: 12px;
  font-size: 13px;
  color: var(--board-soft);
}
.wh-bar strong { color: #1d1d1f; margin-left: 4px; }
.wh-bar .muted { margin-left: auto; }
.metrics-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.metric-pill {
  padding: 6px 12px;
  border-radius: 999px;
  background: #f5f5f7;
  font-size: 12px;
  color: var(--board-soft);
}
.metric-pill.on {
  background: #fff4e5;
  color: #9a6700;
}
.tables {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  margin-bottom: 16px;
}
.panel {
  background: #fff;
  border: 1px solid var(--board-line);
  border-radius: 16px;
  overflow: hidden;
}
.panel-head { padding: 14px 16px 0; }
.panel-head h2 { margin: 0; font-size: 15px; font-weight: 600; }
.table-wrap { overflow-x: auto; padding: 8px 12px 12px; }
.data-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.data-table th {
  text-align: left;
  padding: 8px 10px;
  font-size: 11px;
  color: var(--board-soft);
  border-bottom: 1px solid var(--board-line);
}
.data-table td { padding: 10px; border-bottom: 1px solid rgba(0, 0, 0, 0.04); }
.data-table tr:last-child td { border-bottom: none; }
.mono { font-family: ui-monospace, monospace; font-size: 12px; }
.num { font-variant-numeric: tabular-nums; }
.title-cell { max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  background: #f5f5f7;
  font-size: 11px;
}
.empty-cell { text-align: center; color: var(--board-soft); padding: 20px !important; }
.footer-links {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 13px;
}
.footer-links a { color: #0071e3; text-decoration: none; }
.skeleton { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px; }
.sk-card {
  height: 88px;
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
.hint { color: var(--board-soft); text-align: center; padding: 40px; }
.btn {
  display: inline-flex;
  align-items: center;
  padding: 8px 14px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 500;
  border: 1px solid var(--board-line);
  background: #fff;
  cursor: pointer;
}
.btn-primary { background: #0071e3; border-color: #0071e3; color: #fff; }
.btn-sm { padding: 8px 16px; font-size: 13px; }
.btn:disabled { opacity: 0.6; cursor: not-allowed; }
@media (max-width: 1024px) {
  .kpi-strip, .tables, .skeleton { grid-template-columns: 1fr 1fr; }
}
@media (max-width: 640px) {
  .kpi-strip, .tables, .skeleton { grid-template-columns: 1fr; }
}
</style>
