<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import Pagination from '../../components/Pagination.vue'
import { api, type SellerSkuMapItem, type SellerSkuMapSummary } from '../../api/client'

const loading = ref(false)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)
const canEdit = ref(false)

const items = ref<SellerSkuMapItem[]>([])
const summary = ref<SellerSkuMapSummary | null>(null)
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)

const q = ref('')
const qDraft = ref('')
const shopId = ref('')
const conflictOnly = ref(false)
const suspiciousOnly = ref(false)

const shopOptions = ref<{ shop_id: string; shop_name: string }[]>([])

const editOpen = ref(false)
const editRow = ref<SellerSkuMapItem | null>(null)
const formLocalSku = ref('')
const saving = ref(false)

const fixOpen = ref(false)
const fixSellerSku = ref('')
const fixLocalSku = ref('')
const fixing = ref(false)
const route = useRoute()

function showMsg(t: string) {
  msg.value = t
  error.value = null
}

async function loadShops() {
  try {
    const data = await api.shopsManage({ page_size: 200, status: 'active' })
    shopOptions.value = (data.items || []).map((s) => ({
      shop_id: s.shop_id,
      shop_name: s.shop_name || s.shop_id,
    }))
  } catch {
    shopOptions.value = []
  }
}

async function load() {
  loading.value = true
  error.value = null
  try {
    const data = await api.sellerSkuMaps({
      q: q.value || undefined,
      shop_id: shopId.value || undefined,
      conflict_only: conflictOnly.value,
      suspicious_only: suspiciousOnly.value,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    summary.value = data.summary
    canEdit.value = data.can_edit
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
  page.value = 1
  void load()
}

function onClearSearch() {
  qDraft.value = ''
  q.value = ''
  page.value = 1
  void load()
}

function onFilterChange() {
  page.value = 1
  void load()
}

function openEdit(row: SellerSkuMapItem) {
  editRow.value = row
  formLocalSku.value = row.local_sku
  editOpen.value = true
}

function openFixAll(row: SellerSkuMapItem) {
  fixSellerSku.value = row.seller_sku
  fixLocalSku.value =
    row.tracking_local_sku || row.naming_local_sku || row.local_sku
  fixOpen.value = true
}

async function saveEdit() {
  if (!canEdit.value || !editRow.value) return
  const local = formLocalSku.value.trim()
  if (!local) {
    error.value = '本地 SKU 不能为空'
    return
  }
  saving.value = true
  error.value = null
  try {
    const r = await api.sellerSkuMapUpsert({
      shop_id: editRow.value.shop_id,
      seller_sku: editRow.value.seller_sku,
      local_sku: local,
      reapply_orders: true,
    })
    editOpen.value = false
    showMsg(`已更新，回填 ${r.orders_updated} 条订单行`)
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    saving.value = false
  }
}

async function saveFixAll() {
  if (!canEdit.value) return
  const seller = fixSellerSku.value.trim()
  const local = fixLocalSku.value.trim()
  if (!seller || !local) {
    error.value = '卖家 SKU 与本地 SKU 均不能为空'
    return
  }
  if (!confirm(`确认将全店「${seller}」统一映射为「${local}」？`)) return
  fixing.value = true
  error.value = null
  try {
    const r = await api.sellerSkuMapFixAllShops({
      seller_sku: seller,
      local_sku: local,
    })
    fixOpen.value = false
    showMsg(`已更新 ${r.maps_updated} 条映射，回填 ${r.orders_updated} 条订单行`)
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '更新失败'
  } finally {
    fixing.value = false
  }
}

const summaryText = computed(() => {
  if (!summary.value) return ''
  const s = summary.value
  return `共 ${s.total_rows} 条映射 · ${s.distinct_seller_sku} 个卖家 SKU · ${s.cross_shop_conflict_sku} 个跨店冲突`
})

watch([page, pageSize], () => {
  void load()
})

onMounted(() => {
  if (String(route.query.conflict || '') === '1') {
    conflictOnly.value = true
  }
  if (String(route.query.suspicious || route.query.suspicious_only || '') === '1') {
    suspiciousOnly.value = true
  }
  void loadShops()
  void load()
})
</script>

<template>
  <div class="seller-maps">
    <header class="head hero-dark accent-blue">
      <div>
        <p class="eyebrow">TikTok · Mapping</p>
        <h1 class="section-title">卖家 SKU 映射</h1>
        <p class="hero-desc muted">
          查看各店铺「卖家 SKU → 本地 SKU」字典；对比命名解析与出库 Tracking 推断，发现跨店冲突或可疑映射。
          「仅可疑」首次约 1～2 秒，之后 3 分钟内再次打开会更快。
        </p>
        <p v-if="summaryText" class="muted summary-line">{{ summaryText }}</p>
      </div>
    </header>

    <p v-if="msg" class="ok">{{ msg }}</p>
    <p v-if="error" class="err">{{ error }}</p>

    <form class="toolbar" @submit="onSearch">
      <input v-model="qDraft" type="search" placeholder="搜索卖家 SKU / 本地 SKU" />
      <select v-model="shopId" @change="onFilterChange">
        <option value="">全部店铺</option>
        <option v-for="s in shopOptions" :key="s.shop_id" :value="s.shop_id">
          {{ s.shop_name }}
        </option>
      </select>
      <label class="chk">
        <input v-model="conflictOnly" type="checkbox" @change="onFilterChange" />
        仅跨店冲突
      </label>
      <label class="chk">
        <input v-model="suspiciousOnly" type="checkbox" @change="onFilterChange" />
        仅可疑
      </label>
      <button type="submit" class="btn btn-sm btn-primary">搜索</button>
      <button v-if="q" type="button" class="btn btn-sm" @click="onClearSearch">清除</button>
    </form>

    <p v-if="loading" class="muted">加载中…</p>

    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>店铺</th>
            <th>卖家 SKU</th>
            <th>当前本地 SKU</th>
            <th>命名解析</th>
            <th>Tracking 推断</th>
            <th>命中</th>
            <th>标记</th>
            <th v-if="canEdit">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!loading && items.length === 0">
            <td :colspan="canEdit ? 8 : 7" class="muted">暂无数据</td>
          </tr>
          <tr
            v-for="r in items"
            :key="r.id"
            :class="{ suspicious: r.suspicious, conflict: r.cross_shop_conflict }"
          >
            <td class="mono">{{ r.shop_id }}</td>
            <td class="mono">{{ r.seller_sku }}</td>
            <td class="mono">{{ r.local_sku }}</td>
            <td>
              <span v-if="r.naming_local_sku" class="mono">{{ r.naming_local_sku }}</span>
              <span v-else class="muted">—</span>
              <span v-if="r.naming_status" class="tag muted">{{ r.naming_status }}</span>
            </td>
            <td>
              <template v-if="r.tracking_local_sku">
                <span class="mono">{{ r.tracking_local_sku }}</span>
                <span class="muted small">
                  ({{ r.tracking_samples }} 样本, {{ (r.tracking_confidence * 100).toFixed(0) }}%)
                </span>
              </template>
              <span v-else class="muted">—</span>
            </td>
            <td>{{ r.hits }}</td>
            <td>
              <span v-if="r.suspicious" class="badge warn">可疑</span>
              <span v-if="r.cross_shop_conflict" class="badge conflict" title="跨店 local_sku 不一致">
                跨店冲突
              </span>
              <span
                v-if="r.cross_shop_conflict && r.cross_shop_locals.length"
                class="muted small block"
              >
                {{ r.cross_shop_locals.join(' / ') }}
              </span>
            </td>
            <td v-if="canEdit">
              <button type="button" class="btn btn-sm" @click="openEdit(r)">编辑</button>
              <button
                v-if="r.cross_shop_conflict"
                type="button"
                class="btn btn-sm"
                @click="openFixAll(r)"
              >
                全店统一
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />

    <div v-if="editOpen && editRow" class="modal-mask" @click.self="editOpen = false">
      <div class="modal" role="dialog">
        <h2>编辑映射</h2>
        <p class="muted">
          {{ editRow.shop_id }} · {{ editRow.seller_sku }}
        </p>
        <label>
          本地 SKU
          <input v-model="formLocalSku" type="text" />
        </label>
        <p v-if="editRow.tracking_local_sku" class="hint muted">
          Tracking 建议：{{ editRow.tracking_local_sku }}
        </p>
        <p v-if="editRow.naming_local_sku" class="hint muted">
          命名解析：{{ editRow.naming_local_sku }}
        </p>
        <div class="modal-actions">
          <button type="button" class="btn btn-sm" @click="editOpen = false">取消</button>
          <button type="button" class="btn btn-sm btn-primary" :disabled="saving" @click="saveEdit">
            {{ saving ? '保存中…' : '保存并回填订单' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="fixOpen" class="modal-mask" @click.self="fixOpen = false">
      <div class="modal" role="dialog">
        <h2>全店统一映射</h2>
        <p class="muted">同一卖家 SKU 在所有店铺使用相同本地 SKU。</p>
        <label>
          卖家 SKU
          <input v-model="fixSellerSku" type="text" readonly />
        </label>
        <label>
          本地 SKU
          <input v-model="fixLocalSku" type="text" />
        </label>
        <div class="modal-actions">
          <button type="button" class="btn btn-sm" @click="fixOpen = false">取消</button>
          <button
            type="button"
            class="btn btn-sm btn-primary"
            :disabled="fixing"
            @click="saveFixAll"
          >
            {{ fixing ? '更新中…' : '确认全店统一' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.seller-maps {
  width: 100%;
  box-sizing: border-box;
  padding: 20px 24px 40px;
}
.head {
  margin-bottom: 16px;
}
.head .muted {
  max-width: 56em;
}
.summary-line {
  margin-top: 8px;
  font-size: 13px;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
  align-items: center;
}
.toolbar input[type='search'] {
  flex: 1;
  min-width: 180px;
  max-width: 320px;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.toolbar select {
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  max-width: 200px;
}
.chk {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  white-space: nowrap;
}
.table-wrap {
  width: 100%;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: #fff;
}
.seller-maps :deep(.data-table) {
  width: 100%;
  margin: 0;
}
.seller-maps :deep(.data-table th),
.seller-maps :deep(.data-table td) {
  padding: 8px 10px;
  text-align: left;
  vertical-align: top;
  font-size: 13px;
}
.mono {
  font-family: ui-monospace, monospace;
  word-break: break-all;
}
.muted {
  color: var(--text-muted, #666);
}
.small {
  font-size: 12px;
}
.block {
  display: block;
  margin-top: 4px;
}
.tag {
  display: inline-block;
  margin-left: 6px;
  font-size: 11px;
}
tr.suspicious {
  background: #fff8e6;
}
tr.conflict td {
  border-left: 3px solid #f59e0b;
}
.badge {
  display: inline-block;
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 11px;
  margin-right: 4px;
}
.badge.warn {
  background: #fef3c7;
  color: #92400e;
}
.badge.conflict {
  background: #fee2e2;
  color: #991b1b;
}
.ok {
  color: #059669;
  margin-bottom: 8px;
}
.err {
  color: #dc2626;
  margin-bottom: 8px;
}
.modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.35);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}
.modal {
  background: #fff;
  border-radius: 12px;
  padding: 20px 24px;
  width: min(440px, 92vw);
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.12);
}
.modal h2 {
  margin: 0 0 8px;
  font-size: 18px;
}
.modal label {
  display: block;
  margin: 12px 0;
  font-size: 13px;
}
.modal label input {
  display: block;
  width: 100%;
  margin-top: 4px;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  box-sizing: border-box;
}
.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 16px;
}
.hint {
  font-size: 12px;
  margin: 4px 0;
}
</style>
