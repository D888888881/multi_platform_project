<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import Pagination from '../../components/Pagination.vue'
import { api, type InventoryAdjustLogRow } from '../../api/client'
import { formatBeijingTime } from '../../time'

const items = ref<InventoryAdjustLogRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(true)
const error = ref<string | null>(null)
const shops = ref<Array<{ shop_id: string; shop_name: string }>>([])

const shopFilter = ref('')
const actionCodeFilter = ref('')
const localSkuDraft = ref('')
const sellerSkuDraft = ref('')
const productIdDraft = ref('')
const localSku = ref('')
const sellerSku = ref('')
const productId = ref('')

async function load() {
  loading.value = true
  error.value = null
  try {
    const data = await api.adjustmentLogs({
      page: page.value,
      page_size: pageSize.value,
      shop_id: shopFilter.value || undefined,
      local_sku: localSku.value || undefined,
      seller_sku: sellerSku.value || undefined,
      product_id: productId.value || undefined,
      action_code: actionCodeFilter.value || undefined,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    if (data.shops?.length) {
      shops.value = data.shops
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

function onSearch(e: Event) {
  e.preventDefault()
  localSku.value = localSkuDraft.value.trim()
  sellerSku.value = sellerSkuDraft.value.trim()
  productId.value = productIdDraft.value.trim()
  page.value = 1
  void load()
}

function resultLabel(row: InventoryAdjustLogRow) {
  if (row.dry_run) return '演练'
  if (row.skipped) return '跳过'
  if (row.ok) return '成功'
  return '失败'
}

function resultClass(row: InventoryAdjustLogRow) {
  if (row.dry_run) return 'st-dry'
  if (row.skipped) return 'st-skip'
  if (row.ok) return 'st-ok'
  return 'st-fail'
}

const ACTION_LABELS: Record<string, string> = {
  replenish: '补货',
  zero_one: '单SKU调零',
  zero_empty: '批量调零',
  allocate: 'TopN分配+调零',
  manual_one: '手动改库存',
  bulk_set: '批量设库存',
}

const ACTION_OPTIONS = Object.entries(ACTION_LABELS).map(([code, label]) => ({
  code,
  label,
}))

function actionLabel(row: InventoryAdjustLogRow) {
  return ACTION_LABELS[row.action_code] || row.action_code || '—'
}

function actionClass(row: InventoryAdjustLogRow) {
  if (row.action_code === 'replenish') return 'act-replenish'
  if (['zero_one', 'zero_empty', 'allocate'].includes(row.action_code)) return 'act-zero'
  if (['manual_one', 'bulk_set'].includes(row.action_code)) return 'act-manual'
  return 'act-other'
}

watch(actionCodeFilter, () => {
  page.value = 1
  void load()
})

watch(shopFilter, () => {
  page.value = 1
  void load()
})

watch([page, pageSize], () => {
  void load()
})

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="adjustment-logs">
    <header class="hero hero-dark accent-purple fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · 防超卖</p>
        <h1>库存调整日志</h1>
        <p class="hero-desc">
          记录每一次被调整的 TikTok 商品链接
          <span class="dot">·</span>
          可按操作类型、店铺与 SKU 筛选查看
        </p>
      </div>
      <button type="button" class="btn btn-sm btn-primary" :disabled="loading" @click="load()">
        {{ loading ? '刷新中…' : '刷新' }}
      </button>
    </header>

    <p v-if="error" class="err banner fade-up">{{ error }}</p>

    <section class="panel fade-up fade-up-d1">
      <div class="panel-toolbar">
        <div class="section-label tight">
          <h2>调整流水</h2>
          <span class="muted">共 {{ total }} 条</span>
        </div>
        <div class="filters">
          <label class="field compact">
            <select v-model="actionCodeFilter" aria-label="按操作类型筛选">
              <option value="">全部操作</option>
              <option v-for="opt in ACTION_OPTIONS" :key="opt.code" :value="opt.code">
                {{ opt.label }}
              </option>
            </select>
          </label>
          <label class="field compact">
            <select v-model="shopFilter" aria-label="按店铺筛选">
              <option value="">全部店铺</option>
              <option v-for="s in shops" :key="s.shop_id" :value="s.shop_id">
                {{ s.shop_name || s.shop_id }}
              </option>
            </select>
          </label>
          <form class="search" @submit="onSearch">
            <input
              v-model="localSkuDraft"
              placeholder="本地 SKU"
              aria-label="本地 SKU"
            />
            <input
              v-model="sellerSkuDraft"
              placeholder="卖家 SKU"
              aria-label="卖家 SKU"
            />
            <input
              v-model="productIdDraft"
              placeholder="商品 ID"
              aria-label="商品 ID"
            />
            <button type="submit" class="btn btn-primary btn-sm">筛选</button>
          </form>
        </div>
      </div>

      <div class="table-wrap" :class="{ 'is-loading': loading }">
        <table>
          <thead>
            <tr>
              <th>计算时间</th>
              <th>店铺</th>
              <th>本地 SKU</th>
              <th>卖家 SKU</th>
              <th>商品 ID</th>
              <th>规格 ID</th>
              <th>操作类型</th>
              <th>目标库存</th>
              <th>结果</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && items.length === 0">
              <td colspan="9" class="empty muted">暂无调整记录</td>
            </tr>
            <tr v-for="row in items" :key="row.id">
              <td class="muted">{{ formatBeijingTime(row.computed_at) || '—' }}</td>
              <td>
                <div class="shop">{{ row.shop_name || row.shop_id }}</div>
                <div class="muted mono tiny">{{ row.shop_id }}</div>
              </td>
              <td class="mono sku">{{ row.local_sku || '—' }}</td>
              <td class="mono">{{ row.seller_sku || '—' }}</td>
              <td class="mono">{{ row.product_id || '—' }}</td>
              <td class="mono">{{ row.sku_id || '—' }}</td>
              <td>
                <span class="action-tag" :class="actionClass(row)">{{ actionLabel(row) }}</span>
              </td>
              <td class="mono">
                <span v-if="row.qty_before != null">{{ row.qty_before }} → </span>
                {{ row.qty_after }}
              </td>
              <td>
                <span class="result-tag" :class="resultClass(row)">
                  {{ resultLabel(row) }}
                </span>
                <span v-if="row.error" class="err-note" :title="row.error">
                  {{ row.error }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <Pagination
        v-model:page="page"
        v-model:page-size="pageSize"
        :total="total"
      />
    </section>
  </div>
</template>

<style scoped>
.adjustment-logs {
  --board-ink: #1d1d1f;
  --board-soft: #6e6e73;
  --board-line: rgba(0, 0, 0, 0.08);
}

.hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  border-radius: 20px;
  padding: 22px 22px 18px;
  margin-bottom: 14px;
  background:
    radial-gradient(ellipse 80% 120% at 100% -20%, rgba(0, 113, 227, 0.1), transparent 55%),
    linear-gradient(165deg, #fbfbfd 0%, #f0f3f8 100%);
  border: 1px solid var(--board-line);
}

.eyebrow {
  margin: 0 0 4px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--board-soft);
}

.hero h1 {
  margin: 0 0 6px;
  font-size: 26px;
  font-weight: 650;
  letter-spacing: -0.03em;
}

.hero-desc {
  margin: 0;
  font-size: 13px;
  color: var(--board-soft);
  line-height: 1.5;
}

.dot {
  margin: 0 4px;
  opacity: 0.5;
}

.banner {
  margin-bottom: 12px;
}

.panel {
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.94);
  border: 1px solid var(--board-line);
  box-shadow: var(--shadow-soft);
  padding: 14px 16px 10px;
}

.panel-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.section-label {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.section-label h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}

.filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.field {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--board-soft);
}

.field select {
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 6px 10px;
  min-height: 32px;
  background: #fff;
  max-width: 180px;
}

.search {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.search input {
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 6px 10px;
  min-width: 120px;
  min-height: 32px;
}

.table-wrap {
  overflow-x: auto;
  border-radius: 12px;
  border: 1px solid var(--board-line);
}

.table-wrap.is-loading {
  opacity: 0.65;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

th,
td {
  padding: 10px 12px;
  text-align: left;
  border-bottom: 1px solid var(--board-line);
  vertical-align: top;
}

th {
  font-size: 11px;
  font-weight: 650;
  color: var(--board-soft);
  background: #fafafa;
  white-space: nowrap;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.tiny {
  font-size: 11px;
}

.sku {
  font-weight: 600;
}

.shop {
  font-weight: 600;
}

.empty {
  text-align: center;
  padding: 28px 12px;
}

.result-tag {
  display: inline-block;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 8px;
  border-radius: 8px;
  white-space: nowrap;
}

.result-tag.st-ok {
  background: rgba(52, 168, 83, 0.12);
  color: #1e8e3e;
}

.result-tag.st-fail {
  background: rgba(176, 0, 32, 0.1);
  color: #b00020;
}

.result-tag.st-skip {
  background: rgba(110, 110, 115, 0.12);
  color: #6e6e73;
}

.result-tag.st-dry {
  background: rgba(0, 113, 227, 0.1);
  color: #0071e3;
}

.action-tag {
  display: inline-block;
  font-size: 11px;
  font-weight: 650;
  padding: 3px 8px;
  border-radius: 999px;
  white-space: nowrap;
}

.action-tag.act-replenish {
  background: rgba(14, 165, 233, 0.14);
  color: #0369a1;
}

.action-tag.act-zero {
  background: rgba(239, 68, 68, 0.12);
  color: #b91c1c;
}

.action-tag.act-manual {
  background: rgba(99, 102, 241, 0.12);
  color: #4338ca;
}

.action-tag.act-other {
  background: rgba(110, 110, 115, 0.1);
  color: #6e6e73;
}

.err-note {
  display: block;
  margin-top: 4px;
  font-size: 11px;
  color: #b00020;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.muted {
  color: var(--board-soft);
}

.err {
  color: #d70015;
  font-size: 13px;
}

.fade-up {
  animation: fadeUp 0.45s ease both;
}

.fade-up-d1 {
  animation-delay: 0.06s;
}

@keyframes fadeUp {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>
