<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { api } from '../../api/client'

const loading = ref(true)
const error = ref<string | null>(null)
const data = ref<Awaited<ReturnType<typeof api.outboundSummary>> | null>(null)

async function load() {
  loading.value = true
  error.value = null
  try {
    data.value = await api.outboundSummary()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

const mapRate = computed(() => {
  if (!data.value?.lines_with_tracking) return null
  return Math.round((data.value.mapped_lines / data.value.lines_with_tracking) * 100)
})

onMounted(() => void load())
</script>

<template>
  <div class="outbound-page">
    <header class="hero hero-dark accent-cyan">
      <div class="hero-copy">
        <p class="eyebrow">Outbound</p>
        <h1>出库匹配</h1>
        <p class="hero-desc">Tracking → 本地 SKU 映射与待匹配队列</p>
      </div>
      <div class="hero-actions">
        <RouterLink class="btn btn-sm" to="/app/tiktok/config/seller-sku-maps">卖家 SKU 映射</RouterLink>
        <button type="button" class="btn btn-sm btn-primary" :disabled="loading" @click="load">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <p v-if="error" class="err">{{ error }}</p>

    <div v-if="loading && !data" class="skeleton">
      <div v-for="n in 5" :key="n" class="sk-card" />
    </div>

    <template v-else-if="data">
      <section class="kpi-strip">
        <article class="kpi accent-blue">
          <span class="kpi-label">Tracking 字典</span>
          <strong class="kpi-value">{{ data.tracking_maps.toLocaleString() }}</strong>
          <span class="kpi-foot">已入库映射条数</span>
        </article>
        <article class="kpi accent-green">
          <span class="kpi-label">有 Tracking 订单行</span>
          <strong class="kpi-value">{{ data.lines_with_tracking.toLocaleString() }}</strong>
          <span class="kpi-foot">映射率 {{ mapRate ?? '—' }}%</span>
        </article>
        <article class="kpi accent-green">
          <span class="kpi-label">已映射</span>
          <strong class="kpi-value">{{ data.mapped_lines.toLocaleString() }}</strong>
        </article>
        <article class="kpi accent-amber">
          <span class="kpi-label">待映射</span>
          <strong class="kpi-value">{{ data.pending_lines.toLocaleString() }}</strong>
        </article>
        <article class="kpi accent-red">
          <span class="kpi-label">pack_state 缺失</span>
          <strong class="kpi-value">{{ data.pack_state_pending.toLocaleString() }}</strong>
        </article>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2>最近待映射</h2>
          <span class="muted">Top 30</span>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>店铺</th>
                <th>订单</th>
                <th>卖家 SKU</th>
                <th>Tracking</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!data.sample_pending.length">
                <td colspan="5" class="empty-cell">暂无待映射记录</td>
              </tr>
              <tr v-for="(r, i) in data.sample_pending" :key="i">
                <td>{{ r.shop_id }}</td>
                <td class="mono">{{ r.order_id }}</td>
                <td>{{ r.seller_sku }}</td>
                <td class="mono">{{ r.tracking_id }}</td>
                <td><span class="tag">{{ r.map_status || '—' }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.outbound-page {
  --board-line: rgba(0, 0, 0, 0.08);
  --board-soft: #86868b;
  padding: 20px 24px 40px;
}
.hero {
  position: relative;
  overflow: hidden;
  border-radius: 20px;
  padding: 22px;
  margin-bottom: 16px;
  background:
    radial-gradient(ellipse 80% 120% at 100% -20%, rgba(0, 113, 227, 0.12), transparent 55%),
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
  background: radial-gradient(circle, rgba(0, 113, 227, 0.1), transparent 70%);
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
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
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
.kpi.accent-green::before { background: #34c759; }
.kpi.accent-amber::before { background: #ff9f0a; }
.kpi.accent-red::before { background: #ff3b30; }
.kpi-label { display: block; font-size: 12px; color: var(--board-soft); margin-bottom: 8px; }
.kpi-value { display: block; font-size: 24px; font-weight: 650; letter-spacing: -0.02em; }
.kpi-foot { display: block; margin-top: 6px; font-size: 11px; color: var(--board-soft); }
.panel {
  background: #fff;
  border: 1px solid var(--board-line);
  border-radius: 16px;
  overflow: hidden;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  padding: 14px 16px 0;
}
.panel-head h2 { margin: 0; font-size: 15px; font-weight: 600; }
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
.mono { font-family: ui-monospace, monospace; font-size: 12px; }
.tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  background: #f5f5f7;
  font-size: 11px;
}
.empty-cell { text-align: center; color: var(--board-soft); padding: 24px !important; }
.skeleton { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; }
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
@media (max-width: 1024px) {
  .kpi-strip, .skeleton { grid-template-columns: repeat(2, 1fr); }
}
@media (max-width: 640px) {
  .kpi-strip, .skeleton { grid-template-columns: 1fr; }
}
</style>
