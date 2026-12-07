<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Pagination from './Pagination.vue'
import DateRangePicker from './DateRangePicker.vue'
import { api, type HomeProfitDetailRow } from '../api/client'
import { clampMexicoDateRange, mexicoToday } from '../time'
import { isInactiveProfitOrderStatus } from '../utils/tkOrderStatus'

export type ProfitShopOption = { shop_id: string; shop_name: string }

const props = withDefaults(
  defineProps<{
    open: boolean
    /** 默认业务日（如榜单当前 date） */
    bizDate?: string
    /** 打开时预选店铺 */
    shopId?: string
    /** 店铺下拉选项 */
    shopOptions?: ProfitShopOption[]
  }>(),
  {
    bizDate: '',
    shopId: '',
    shopOptions: () => [],
  },
)

const emit = defineEmits<{
  close: []
  'update:open': [value: boolean]
}>()

const PROFIT_SKIP_OPTIONS = [
  { value: '', label: '全部核算状态' },
  { value: 'ready', label: '已核算' },
  { value: 'no_profit_row', label: '未跑毛利' },
  { value: 'no_outbound', label: '出库未匹配' },
  { value: 'unmapped', label: 'SKU未映射' },
  { value: 'pack_excluded', label: '出库不可计' },
] as const

const profitSkipLabels: Record<string, string> = {
  no_profit_row: '未跑毛利',
  unmapped: 'SKU未映射',
  no_outbound: '出库未匹配',
  pack_excluded: '出库不可计',
}

const mexicoTodayStr = ref(mexicoToday())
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

let detailReqSeq = 0
let detailSyncing = false
let detailRangeTimer: ReturnType<typeof setTimeout> | null = null
let detailSkuTimer: ReturnType<typeof setTimeout> | null = null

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

const mergedShopOptions = computed(() => {
  const base = [...(props.shopOptions || [])]
  const sid = detailShopId.value.trim()
  if (sid && !base.some((s) => s.shop_id === sid)) {
    const hit = (props.shopOptions || []).find((s) => s.shop_id === props.shopId)
    base.push({ shop_id: sid, shop_name: hit?.shop_name || sid })
  }
  return base.sort((a, b) => a.shop_name.localeCompare(b.shop_name, 'zh'))
})

function fmt(n: number, digits = 2) {
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function profitSkipLabel(reason: string | undefined | null) {
  const key = (reason || '').trim()
  return profitSkipLabels[key] || '未核算'
}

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

function detailSortParam() {
  const fallback = detailGroupBy.value === 'shop' ? 'sales' : 'order_id'
  const key = detailSortKey.value || fallback
  return detailSortDir.value === 'desc' ? `-${key}` : key
}

function detailSortMark(key: string) {
  const active = detailSortKey.value || (detailGroupBy.value === 'shop' ? 'sales' : 'order_id')
  if (active !== key) return ''
  return detailSortDir.value === 'asc' ? ' ↑' : ' ↓'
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

function clampDetailRangeSilent() {
  const clamped = clampMexicoDateRange(detailStart.value, detailEnd.value)
  detailSyncing = true
  try {
    detailStart.value = clamped.start
    detailEnd.value = clamped.end
  } finally {
    detailSyncing = false
  }
  return clamped
}

async function loadDetail() {
  if (!props.open) return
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
    if (seq !== detailReqSeq || !props.open) return
    detailRows.value = data.items
    detailTotal.value = data.total
    detailPage.value = data.page
    detailPageSize.value = data.page_size
    detailGroupBy.value = data.group_by
    detailSummary.value = {
      orders: Number(data.summary?.orders || 0),
      sales: Number(data.summary?.sales || 0),
      profit: Number(data.summary?.profit || 0),
      profit_orders: Number(data.summary?.profit_orders ?? data.summary?.orders ?? 0),
    }
    mexicoTodayStr.value = data.mexico_today || mexicoToday()
  } catch (e) {
    if (seq !== detailReqSeq) return
    detailError.value = e instanceof Error ? e.message : '加载明细失败'
  } finally {
    if (seq === detailReqSeq) detailLoading.value = false
  }
}

function resetAndOpen() {
  const day = props.bizDate || mexicoToday()
  detailSyncing = true
  try {
    detailStart.value = day
    detailEnd.value = day
    detailGroupBy.value = 'order'
    detailSortKey.value = ''
    detailSortDir.value = 'desc'
    detailSellerSku.value = ''
    detailLocalSku.value = ''
    detailShopId.value = props.shopId || ''
    detailProfitSkip.value = ''
    detailShowInactive.value = false
    detailPage.value = 1
  } finally {
    detailSyncing = false
  }
  void loadDetail()
}

function close() {
  detailReqSeq += 1
  emit('update:open', false)
  emit('close')
}

function setDetailToday() {
  const day = props.bizDate || mexicoTodayStr.value || mexicoToday()
  detailStart.value = day
  detailEnd.value = day
  detailPage.value = 1
  void loadDetail()
}

function toggleGroupBy() {
  detailGroupBy.value = detailGroupBy.value === 'order' ? 'shop' : 'order'
  detailSortKey.value = ''
  detailSortDir.value = 'desc'
  detailPage.value = 1
  void loadDetail()
}

watch(
  () => props.open,
  (v) => {
    if (v) resetAndOpen()
    else {
      if (detailRangeTimer) clearTimeout(detailRangeTimer)
      if (detailSkuTimer) clearTimeout(detailSkuTimer)
    }
  },
)

watch([detailPage, detailPageSize], () => {
  if (!props.open || detailSyncing) return
  void loadDetail()
})

watch([detailStart, detailEnd], () => {
  if (!props.open || detailSyncing) return
  if (detailRangeTimer) clearTimeout(detailRangeTimer)
  detailRangeTimer = setTimeout(() => {
    if (!props.open || detailSyncing) return
    detailPage.value = 1
    void loadDetail()
  }, 250)
})

watch([detailSellerSku, detailLocalSku, detailShopId, detailProfitSkip, detailShowInactive], () => {
  if (!props.open || detailSyncing) return
  if (detailSkuTimer) clearTimeout(detailSkuTimer)
  detailSkuTimer = setTimeout(() => {
    if (!props.open || detailSyncing) return
    detailPage.value = 1
    void loadDetail()
  }, 350)
})
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="drawer-mask" role="presentation" @click.self="close">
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
          <button type="button" class="btn btn-sm btn-ghost" @click="close">关闭</button>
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
              <option v-for="s in mergedShopOptions" :key="s.shop_id" :value="s.shop_id">{{ s.shop_name }}</option>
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
  </Teleport>
</template>

<style scoped>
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
  border-bottom: 1px solid rgba(0, 0, 0, 0.08);
  background: linear-gradient(180deg, #fbfbfd, #fff);
}
.drawer-head h2 { margin: 0 0 4px; font-size: 18px; }
.drawer-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: end;
  padding: 12px 18px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.08);
  background: #fafafa;
}
.drawer-filters label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #86868b;
}
.drawer-filters input,
.drawer-filters select {
  min-width: 140px;
  padding: 6px 8px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 8px;
  background: #fff;
  font-size: 13px;
}
.drawer-body { flex: 1; overflow: auto; min-width: 0; }
.drawer-foot { border-top: 1px solid rgba(0, 0, 0, 0.08); padding: 10px 16px; }
.drawer-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.drawer-table th,
.drawer-table td {
  padding: 10px 14px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.08);
  text-align: left;
  white-space: nowrap;
}
.drawer-table th {
  background: #f7f8fa;
  font-size: 12px;
  color: #86868b;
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
.drawer-table .empty { text-align: center; color: #86868b; padding: 24px; }
.drawer-table tr.row-inactive td { color: #a1a1a6; }
.drawer-table tr.row-inactive td.num { opacity: 0.75; }
.checkbox-inline {
  flex-direction: row !important;
  align-items: center;
  gap: 6px !important;
  font-size: 13px !important;
  color: #1d1d1f !important;
  white-space: nowrap;
}
.checkbox-inline input { margin: 0; }
.drawer-err { color: #ff3b30; padding: 0 18px; margin: 8px 0 0; }
.drawer-pad { padding: 12px 18px; }
.muted { color: #86868b; }
.mono { font-family: ui-monospace, monospace; }
.btn-sm { padding: 6px 12px; font-size: 12px; border-radius: 8px; }
.btn-primary { background: #0071e3; color: #fff; border: none; cursor: pointer; font-weight: 600; }
.btn-ghost { background: transparent; border: 1px solid rgba(0, 0, 0, 0.12); cursor: pointer; }
</style>
