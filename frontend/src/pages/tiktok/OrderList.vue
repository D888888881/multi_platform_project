<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DateRangePicker from '../../components/DateRangePicker.vue'
import PageHero from '../../components/PageHero.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  defaultDateRange,
  type OrderListRow,
  type OrderListSummary,
} from '../../api/client'
import { useShop } from '../../stores/shop'
import { clampMexicoDateRange, mexicoToday } from '../../time'
import { formatTkOrderStatus, TK_STATUS_FILTER_OPTIONS } from '../../utils/tkOrderStatus'
import { toast } from '../../composables/toast'

const route = useRoute()
const router = useRouter()
const { shops, loadShops, setShop } = useShop()

const range = defaultDateRange(2)
const start = ref(range.start)
const end = ref(range.end)
const mxToday = ref(mexicoToday())
const q = ref('')
const status = ref('')
const packState = ref('')
const priceLimitStatus = ref('')
/** 空 = 后端默认仅正常订单 */
const orderType = ref('')
const shopFilter = ref('')
const operatorFilter = ref('')
const operators = ref<
  Array<{
    user_id: number
    username: string
    display_name: string
  }>
>([])

const rows = ref<OrderListRow[]>([])
const summary = ref<OrderListSummary | null>(null)
const page = ref(1)
const pageSize = ref(25)
const total = ref(0)
const loading = ref(false)
const exporting = ref(false)
const jobLastEnd = ref('')
const jobLastStatus = ref('')
const hoverKey = ref('')
const tipKey = ref('')
const tipText = ref('')
const floatTip = ref<{ text: string; left: number; top: number } | null>(null)
const truncated = ref(false)
const multiDiscount = ref(20)
const gallery = ref<string[] | null>(null)

const packOptions = [
  { value: '', label: '已匹配（默认）' },
  { value: '__all__', label: '全部' },
  { value: '已出库', label: '已出库' },
  { value: '出库中', label: '出库中' },
  { value: '待下单', label: '待下单' },
  { value: '已下单', label: '已下单' },
  { value: '未提交', label: '未提交' },
  { value: '待标发', label: '待标发' },
  { value: '已作废', label: '已作废' },
  { value: '未匹配', label: '未匹配' },
]

const priceLimitOptions = [
  { value: '', label: '全部限价状态' },
  { value: '低于限价', label: '低于限价' },
  { value: '符合限价', label: '符合限价' },
  { value: '高于限价', label: '高于限价' },
  { value: '无法计算', label: '无法计算' },
]

const orderTypeOptions = [
  { value: '', label: '正常订单（默认）' },
  { value: '寄样品', label: '寄样品' },
  { value: '__all__', label: '全部类型' },
]

function clampRange() {
  mxToday.value = mexicoToday()
  const next = clampMexicoDateRange(start.value, end.value)
  start.value = next.start
  end.value = next.end
}

function fmtMoney(v: number | null | undefined, unit = 'MXN') {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return `${Number(v).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ${unit}`
}

function fmtNum(v: number | null | undefined, digits = 1) {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return Number(v).toLocaleString('en-US', { maximumFractionDigits: digits })
}

function fmtPct(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return `${Number(v).toFixed(2)}%`
}

function limitDiffText(row: OrderListRow) {
  if (row.price_limit_status === '低于限价') return `−${fmtMoney(row.below_price_amount)}`
  if (row.price_limit_status === '高于限价') return `+${fmtMoney(row.above_price_amount)}`
  if (row.price_limit_status === '符合限价') return '0'
  return '—'
}

function limitDiffClass(row: OrderListRow) {
  if (row.price_limit_status === '低于限价') return 'diff below'
  if (row.price_limit_status === '高于限价') return 'diff above'
  if (row.price_limit_status === '符合限价') return 'diff match'
  return 'muted'
}

/** 订单信息固定展示长度，悬停看全文 */
const ORDER_INFO_MAX_CHARS = 28

function clipText(text: string | null | undefined, max = ORDER_INFO_MAX_CHARS) {
  const s = String(text || '').trim()
  if (!s) return '—'
  if (s.length <= max) return s
  return `${s.slice(0, max)}…`
}

function orderTypeClass(raw?: string | null) {
  const s = String(raw || '正常订单').trim()
  if (s.includes('样品') || s.includes('sample')) return 'oval oval-type-sample'
  if (s.includes('换货') || s.includes('补发')) return 'oval oval-type-exchange'
  if (s.includes('赠品')) return 'oval oval-type-gift'
  if (s.includes('取消') || s.includes('作废')) return 'oval oval-type-void'
  return 'oval oval-type-normal'
}

function orderStatusClass(raw?: string | null) {
  const label = formatTkOrderStatus(raw) || String(raw || '').trim()
  if (!label) return 'oval oval-muted'
  if (label === '已完成' || label === '已送达') return 'oval oval-ok'
  if (label === '运输中' || label === '待揽收' || label === '部分发货') return 'oval oval-info'
  if (label === '待发货') return 'oval oval-pending'
  if (label === '待付款' || label === '挂起') return 'oval oval-warn'
  if (label === '已取消') return 'oval oval-bad'
  return 'oval oval-neutral'
}

function packStateClass(raw?: string | null) {
  const s = String(raw || '').trim()
  if (!s) return 'oval oval-muted'
  if (s === '已出库') return 'oval oval-ok'
  if (s === '出库中' || s === '待标发' || s === '已下单' || s === '待下单') return 'oval oval-info'
  if (s === '未提交' || s === '未匹配' || s === '未知') return 'oval oval-warn'
  if (s === '已作废' || s === '异常') return 'oval oval-bad'
  return 'oval oval-pending'
}

function hashHue(text: string) {
  let h = 0
  for (let i = 0; i < text.length; i++) h = (h * 31 + text.charCodeAt(i)) % 360
  return h
}

/** 出库 SKU：按文案哈希配色，不同 SKU 不同色 */
function outboundSkuStyle(text?: string | null) {
  const s = String(text || '').trim()
  if (!s || s === '—') return undefined
  const hue = hashHue(s)
  return {
    background: `hsl(${hue} 55% 92%)`,
    color: `hsl(${hue} 45% 28%)`,
    borderColor: `hsl(${hue} 40% 78%)`,
  }
}

/** 运营所属人：按姓名哈希配色 */
function operatorStyle(name?: string | null) {
  const s = String(name || '').trim()
  if (!s || s === '—') return undefined
  const hue = (hashHue(s) + 48) % 360
  return {
    background: `hsl(${hue} 52% 91%)`,
    color: `hsl(${hue} 42% 30%)`,
    borderColor: `hsl(${hue} 38% 76%)`,
  }
}

function queryParams() {
  return {
    shop_id: shopFilter.value || undefined,
    start: start.value,
    end: end.value,
    q: q.value.trim() || undefined,
    status: status.value || undefined,
    // 空 = 后端默认排除「未匹配」；__all__ = 含未匹配
    langex_pack_state: packState.value || undefined,
    price_limit_status: priceLimitStatus.value || undefined,
    // 空 = 仅正常订单；寄样品 / __all__
    order_type: orderType.value || undefined,
    operator_user_id: operatorFilter.value || undefined,
  }
}

async function load() {
  clampRange()
  loading.value = true
  try {
    const params = {
      ...queryParams(),
      page: page.value,
      page_size: pageSize.value,
    }
    const [list, sum] = await Promise.all([
      api.tiktokOrders(params),
      api.tiktokOrdersSummary(queryParams()),
    ])
    rows.value = list.items
    total.value = list.total
    truncated.value = !!list.truncated || !!sum.truncated
    jobLastEnd.value = list.job_last_end || sum.job_last_end || ''
    jobLastStatus.value = list.job_last_status || sum.job_last_status || ''
    if (list.price_limit_config?.multi_piece_limit_discount_mxn != null) {
      multiDiscount.value = list.price_limit_config.multi_piece_limit_discount_mxn
    }
    summary.value = sum
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载订单失败')
    rows.value = []
    summary.value = null
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  const nextQ = q.value.trim()
  void router.replace({
    query: {
      ...route.query,
      q: nextQ || undefined,
    },
  })
  void load()
}

function resetFilters() {
  const r = defaultDateRange(2)
  start.value = r.start
  end.value = r.end
  q.value = ''
  status.value = ''
  packState.value = ''
  priceLimitStatus.value = ''
  orderType.value = ''
  shopFilter.value = ''
  operatorFilter.value = ''
  page.value = 1
  void router.replace({ query: {} })
  void load()
}

function onShopChange() {
  if (shopFilter.value) setShop(shopFilter.value)
  search()
}

async function exportExcel() {
  clampRange()
  if (!start.value || !end.value) {
    toast.warn('导出必须指定开始与结束日期')
    return
  }
  exporting.value = true
  try {
    const { blob, filename, truncated: cut } = await api.tiktokOrdersExport({
      ...queryParams(),
      start: start.value,
      end: end.value,
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    if (cut) {
      toast.warn('导出已截断：超过上限的订单未写入文件')
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导出失败')
  } finally {
    exporting.value = false
  }
}

async function loadOperators() {
  try {
    const data = await api.shopOperators()
    operators.value = (data.items || [])
      .map((x) => ({
        user_id: x.user_id,
        username: x.username,
        display_name: x.display_name || x.username,
      }))
      .sort((a, b) => a.display_name.localeCompare(b.display_name, 'zh'))
  } catch {
    operators.value = []
  }
}

const copiedKey = ref('')
let copiedTimer: ReturnType<typeof setTimeout> | null = null

function canCopyText(raw?: string | null) {
  const s = String(raw || '').trim()
  if (!s) return false
  return !['—', '-', '暂无订单', '暂无出货记录', '无'].includes(s)
}

async function copyText(raw: string, key: string) {
  const s = String(raw || '').trim()
  if (!canCopyText(s)) return
  try {
    await navigator.clipboard.writeText(s)
    copiedKey.value = key
    if (copiedTimer) clearTimeout(copiedTimer)
    copiedTimer = setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = ''
    }, 1200)
  } catch {
    /* ignore */
  }
}

async function copyOrderId(id: string) {
  await copyText(id, `order-${id}`)
}

function lowPriceSaleClass(raw?: string | null) {
  if (raw === '是') return 'oval oval-sale-yes'
  if (raw === '否') return 'oval oval-sale-no'
  return 'oval oval-muted'
}

function availClass(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return 'oval oval-muted'
  const n = Number(v)
  if (n <= 0) return 'oval oval-stock-out'
  if (n <= 5) return 'oval oval-stock-low'
  if (n <= 20) return 'oval oval-stock-mid'
  return 'oval oval-stock-ok'
}

function daysLeftClass(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return 'oval oval-muted'
  const n = Number(v)
  if (n <= 3) return 'oval oval-days-urgent'
  if (n <= 7) return 'oval oval-days-warn'
  if (n <= 98) return 'oval oval-days-ok'
  if (n <= 182) return 'oval oval-days-long'
  return 'oval oval-days-slow'
}

function openGallery(imgs: string[] | undefined) {
  if (!imgs?.length) return
  gallery.value = imgs
}

function showClipTip(key: string, full: string | null | undefined, max: number) {
  const s = String(full || '').trim()
  if (s.length <= max) {
    tipKey.value = ''
    tipText.value = ''
    return
  }
  tipKey.value = key
  tipText.value = s
}

function hideClipTip() {
  tipKey.value = ''
  tipText.value = ''
}

function outboundSkuParts(row: OrderListRow): string[] {
  const parts = (row.outbound_sku_parts || [])
    .map((x) => String(x || '').trim())
    .filter(Boolean)
  if (parts.length) return parts
  const raw = String(row.outbound_sku_text || '').trim()
  if (!raw || raw === '—') return []
  return raw
    .split(/[；;]/)
    .map((x) => x.trim())
    .filter(Boolean)
}

function showFloatTip(ev: MouseEvent, text: string) {
  const s = String(text || '').trim()
  if (!s) {
    floatTip.value = null
    return
  }
  const el = ev.currentTarget as HTMLElement | null
  if (!el) return
  const rect = el.getBoundingClientRect()
  const left = Math.min(rect.left, window.innerWidth - 280)
  const top = Math.min(rect.bottom + 6, window.innerHeight - 12)
  floatTip.value = { text: s, left: Math.max(8, left), top }
}

function hideFloatTip() {
  floatTip.value = null
}

function showOutboundSkuTip(ev: MouseEvent, row: OrderListRow) {
  const parts = outboundSkuParts(row)
  if (parts.length <= 1) {
    const one = parts[0] || String(row.outbound_sku_text || '').trim()
    if (!one || one.length <= 22) {
      hideFloatTip()
      return
    }
    showFloatTip(ev, one)
    return
  }
  showFloatTip(ev, parts.join('\n'))
}

watch([page, pageSize], () => {
  void load()
})

onMounted(async () => {
  await Promise.all([loadShops(), loadOperators()])
  const qFromRoute = String(route.query.q || '').trim()
  if (qFromRoute) q.value = qFromRoute
  // 店铺默认：全部可见店铺（不自动切到当前店）
  await load()
})

const heroHint = computed(() => {
  const parts = [
    `多件限价减免 ${multiDiscount.value} MXN`,
    jobLastEnd.value ? `轮巡 ${jobLastEnd.value}` : '',
    jobLastStatus.value ? `状态 ${jobLastStatus.value}` : '',
  ].filter(Boolean)
  return parts.join(' · ')
})

const shopColor = (shopId: string) => {
  let h = 0
  for (let i = 0; i < shopId.length; i++) h = (h * 31 + shopId.charCodeAt(i)) % 360
  return `hsl(${h} 55% 42%)`
}
</script>

<template>
  <div class="page">
    <PageHero
      eyebrow="TikTok · 经营概览"
      title="订单信息"
      accent="amber"
      :description="`对齐天眼订单信息宽表；${heroHint}`"
    >
      <template #extra>
        <div v-if="summary" class="hero-stats">
          <div class="stat">
            <span class="stat-k">总条数</span>
            <strong>{{ summary.count.toLocaleString() }}</strong>
          </div>
          <div class="stat">
            <span class="stat-k">总原价</span>
            <strong>{{ fmtMoney(summary.origin_sale_price_sum) }}</strong>
          </div>
          <div class="stat">
            <span class="stat-k">总销售</span>
            <strong>{{ fmtMoney(summary.order_sale_price_sum) }}</strong>
          </div>
          <div class="stat danger">
            <span class="stat-k">低于限价</span>
            <strong>{{ fmtMoney(summary.below_price_sum) }}</strong>
          </div>
          <div class="stat primary">
            <span class="stat-k">高于限价</span>
            <strong>{{ fmtMoney(summary.above_price_sum) }}</strong>
          </div>
          <div class="stat danger">
            <span class="stat-k">广告费</span>
            <strong>{{ fmtMoney(summary.advertising_fee_sum) }}</strong>
          </div>
        </div>
      </template>
    </PageHero>

    <section class="filters panel">
      <label>
        <span>店铺</span>
        <select v-model="shopFilter" @change="onShopChange">
          <option value="">全部可见店铺</option>
          <option v-for="s in shops" :key="s.shop_id" :value="s.shop_id">
            {{ s.name || s.shop_id }}
          </option>
        </select>
      </label>
      <label>
        <span>运营</span>
        <select v-model="operatorFilter" @change="search">
          <option value="">全部运营</option>
          <option
            v-for="op in operators"
            :key="op.user_id"
            :value="String(op.user_id)"
          >
            {{ op.display_name }}
          </option>
        </select>
      </label>
      <label class="grow">
        <span>日期</span>
        <DateRangePicker
          v-model:start="start"
          v-model:end="end"
          :max="mxToday"
          @change="search"
        />
      </label>
      <label>
        <span>订单状态</span>
        <select v-model="status" @change="search">
          <option v-for="opt in TK_STATUS_FILTER_OPTIONS" :key="opt || 'all'" :value="opt">
            {{ opt || '全部' }}
          </option>
        </select>
      </label>
      <label>
        <span>订单类型</span>
        <select v-model="orderType" @change="search">
          <option
            v-for="opt in orderTypeOptions"
            :key="opt.value || 'normal'"
            :value="opt.value"
          >
            {{ opt.label }}
          </option>
        </select>
      </label>
      <label>
        <span>出库状态</span>
        <select v-model="packState" @change="search">
          <option
            v-for="opt in packOptions"
            :key="opt.value || 'matched'"
            :value="opt.value"
          >
            {{ opt.label }}
          </option>
        </select>
      </label>
      <label>
        <span>销售限价</span>
        <select v-model="priceLimitStatus" @change="search">
          <option
            v-for="opt in priceLimitOptions"
            :key="opt.value || 'all'"
            :value="opt.value"
          >
            {{ opt.label }}
          </option>
        </select>
      </label>
      <label class="grow">
        <span>搜索</span>
        <input
          v-model="q"
          type="search"
          placeholder="订单号 / SKU / 物流追踪号 / 出库单号"
          @keydown.enter="search"
        />
      </label>
      <div class="filter-actions">
        <button type="button" class="btn btn-primary" :disabled="loading" @click="search">
          查询
        </button>
        <button type="button" class="btn btn-ghost" :disabled="loading" @click="resetFilters">
          重置
        </button>
        <button
          type="button"
          class="btn btn-ghost"
          :disabled="loading || exporting"
          title="按当前日期与筛选导出 Excel"
          @click="exportExcel"
        >
          {{ exporting ? '导出中…' : '导出 Excel' }}
        </button>
      </div>
    </section>

    <p v-if="truncated" class="warn">
      限价状态扫描已截断，合计与差额可能不完全覆盖全部订单。
    </p>

    <section class="panel table-panel">
      <div class="table-wrap">
        <table class="orders-table">
          <thead>
            <tr>
              <th class="sticky c-order">平台订单号</th>
              <th class="sticky c-img">产品图片</th>
              <th class="sticky c-shop">所属店铺</th>
              <th class="sticky c-ops">运营所属人</th>
              <th>订单类型</th>
              <th>订单状态</th>
              <th>蓝舸仓库出库状态</th>
              <th>订单信息</th>
              <th>用户下单时间</th>
              <th>出库SKU</th>
              <th>物流追踪号 / 出库单号</th>
              <th>可用库存</th>
              <th>锁定库存</th>
              <th>可销售天数</th>
              <th>订单总原价</th>
              <th>订单总销售金额</th>
              <th>限价标准</th>
              <th>限价销售</th>
              <th>限价差额</th>
              <th>订单用户支付金额</th>
              <th>订单广告费</th>
              <th>达人佣金</th>
              <th>平台佣金</th>
              <th>平台尾程</th>
              <th>税款</th>
              <th>订单总回款</th>
              <th>ROI</th>
              <th>订单利润率</th>
              <th>订单利润/MXN</th>
              <th>订单利润/RMB</th>
              <th>订单总成本</th>
              <th>订单总头程</th>
              <th>订单总入库费</th>
              <th>订单总出库费</th>
              <th>订单总仓储费</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading">
              <td colspan="35" class="muted">加载中…</td>
            </tr>
            <tr v-else-if="rows.length === 0">
              <td colspan="35" class="muted">暂无订单</td>
            </tr>
            <tr v-for="r in rows" :key="`${r.shop_id}-${r.order_id}`">
              <td class="sticky c-order">
                <div class="order-cell">
                  <button type="button" class="link" @click="q = r.order_id; search()">
                    {{ r.order_id }}
                  </button>
                  <button
                    type="button"
                    class="copy"
                    title="复制"
                    @click="copyOrderId(r.order_id)"
                  >
                    复制
                  </button>
                </div>
              </td>
              <td class="sticky c-img">
                <div class="thumb-box">
                  <button
                    type="button"
                    class="thumb-wrap"
                    :disabled="!(r.product_images && r.product_images.length)"
                    @click="openGallery(r.product_images)"
                  >
                    <img
                      v-if="r.product_images?.[0]"
                      :src="r.product_images[0]"
                      alt=""
                      class="thumb"
                      referrerpolicy="no-referrer"
                      loading="lazy"
                    />
                    <span v-else class="thumb empty">无图</span>
                    <span
                      v-if="(r.product_images?.length || 0) > 1"
                      class="thumb-badge"
                    >
                      +{{ (r.product_images?.length || 0) - 1 }}
                    </span>
                  </button>
                </div>
              </td>
              <td class="sticky c-shop">
                <div class="shop-cell">
                  <span class="shop-tag" :style="{ background: shopColor(r.shop_id) }">
                    {{ r.shop_name || r.shop_id }}
                  </span>
                  <span class="mono small muted">{{ r.local_sku || '未映射' }}</span>
                </div>
              </td>
              <td class="sticky c-ops">
                <span
                  v-if="r.operator_name"
                  class="oval oval-name"
                  :style="operatorStyle(r.operator_name)"
                  :title="r.operator_name"
                >
                  {{ r.operator_name }}
                </span>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <span :class="orderTypeClass(r.order_type)">
                  {{ r.order_type || '正常订单' }}
                </span>
              </td>
              <td>
                <span :class="orderStatusClass(r.status)">
                  {{ formatTkOrderStatus(r.status) || '—' }}
                </span>
              </td>
              <td>
                <span :class="packStateClass(r.langex_pack_state)">
                  {{ r.langex_pack_state || '—' }}
                </span>
              </td>
              <td
                class="info-cell tip-cell"
                @mouseenter="
                  showClipTip(
                    `info-${r.shop_id}-${r.order_id}`,
                    r.order_info_text,
                    ORDER_INFO_MAX_CHARS,
                  )
                "
                @mouseleave="hideClipTip"
              >
                <span
                  class="info-clip"
                  :class="{
                    truncated:
                      (r.order_info_text || '').trim().length > ORDER_INFO_MAX_CHARS,
                  }"
                >
                  {{ clipText(r.order_info_text) }}
                </span>
                <div
                  v-if="tipKey === `info-${r.shop_id}-${r.order_id}` && tipText"
                  class="clip-tip"
                >
                  {{ tipText }}
                </div>
              </td>
              <td class="mono">{{ r.create_time || r.create_date || '—' }}</td>
              <td class="sku-cell">
                <button
                  v-if="outboundSkuParts(r).length"
                  type="button"
                  class="sku-tip-btn"
                  @mouseenter="showOutboundSkuTip($event, r)"
                  @mouseleave="hideFloatTip"
                  @focus="showOutboundSkuTip($event, r)"
                  @blur="hideFloatTip"
                >
                  <span
                    class="oval oval-sku"
                    :class="{
                      truncated:
                        outboundSkuParts(r).length > 1 ||
                        (outboundSkuParts(r)[0] || '').length > 22,
                    }"
                    :style="outboundSkuStyle(outboundSkuParts(r)[0])"
                  >
                    {{ clipText(outboundSkuParts(r)[0], 22) }}
                  </span>
                  <span
                    v-if="outboundSkuParts(r).length > 1"
                    class="sku-more"
                  >
                    +{{ outboundSkuParts(r).length - 1 }}
                  </span>
                </button>
                <span v-else class="muted">—</span>
              </td>
              <td class="mono small track-cell">
                <button
                  v-if="canCopyText(r.tracking_id)"
                  type="button"
                  class="copy-chip"
                  :class="{ copied: copiedKey === `trk-${r.shop_id}-${r.order_id}` }"
                  :title="
                    copiedKey === `trk-${r.shop_id}-${r.order_id}`
                      ? '已复制'
                      : '点击复制物流追踪号'
                  "
                  @click="copyText(r.tracking_id, `trk-${r.shop_id}-${r.order_id}`)"
                >
                  {{
                    copiedKey === `trk-${r.shop_id}-${r.order_id}`
                      ? '已复制'
                      : r.tracking_id
                  }}
                </button>
                <span v-else class="muted">{{ r.tracking_id || '—' }}</span>
                <button
                  v-if="canCopyText(r.outbound_order_number)"
                  type="button"
                  class="copy-chip outbound"
                  :class="{
                    copied: copiedKey === `out-${r.shop_id}-${r.order_id}`,
                  }"
                  :title="
                    copiedKey === `out-${r.shop_id}-${r.order_id}`
                      ? '已复制'
                      : '点击复制出库单号'
                  "
                  @click="
                    copyText(
                      r.outbound_order_number || '',
                      `out-${r.shop_id}-${r.order_id}`,
                    )
                  "
                >
                  {{
                    copiedKey === `out-${r.shop_id}-${r.order_id}`
                      ? '已复制'
                      : r.outbound_order_number
                  }}
                </button>
                <span v-else class="muted">{{ r.outbound_order_number || '—' }}</span>
              </td>
              <td>
                <span v-if="r.avail != null" :class="availClass(r.avail)">
                  {{ fmtNum(r.avail, 0) }}
                </span>
                <span v-else class="muted">—</span>
              </td>
              <td>{{ fmtNum(r.lock_qty, 0) }}</td>
              <td>
                <span v-if="r.days_left != null" :class="daysLeftClass(r.days_left)">
                  {{ fmtNum(r.days_left, 1) }}
                </span>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <div>{{ fmtMoney(r.origin_sale_price_mxn) }}</div>
                <div
                  v-if="r.seller_discount_mxn"
                  class="discount-text small"
                >
                  折扣：{{ fmtNum(r.seller_discount_mxn, 2) }}
                </div>
              </td>
              <td>{{ fmtMoney(r.order_sale_price_mxn) }}</td>
              <td
                class="limit-cell"
                @mouseenter="hoverKey = `${r.shop_id}-${r.order_id}`"
                @mouseleave="hoverKey = ''"
              >
                <span>{{ fmtMoney(r.min_sale_price_limit) }}</span>
                <div
                  v-if="
                    hoverKey === `${r.shop_id}-${r.order_id}` &&
                    r.price_limit_detail_lines?.length
                  "
                  class="limit-pop"
                >
                  <table>
                    <thead>
                      <tr>
                        <th>映射 SKU</th>
                        <th>限价</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(d, i) in r.price_limit_detail_lines" :key="i">
                        <td>{{ d.sku }}×{{ d.amount }}</td>
                        <td>{{ fmtMoney(d.unitPrice) }}</td>
                      </tr>
                    </tbody>
                  </table>
                  <p v-if="r.price_limit_formula" class="formula">
                    计算结果：{{ r.price_limit_formula }}
                  </p>
                </div>
              </td>
              <td>
                <span
                  v-if="r.low_price_sale === '是' || r.low_price_sale === '否'"
                  :class="lowPriceSaleClass(r.low_price_sale)"
                >
                  {{ r.low_price_sale }}
                </span>
                <span v-else class="muted">—</span>
              </td>
              <td :class="limitDiffClass(r)">{{ limitDiffText(r) }}</td>
              <td>{{ fmtMoney(r.user_payment_amount_mxn) }}</td>
              <td class="danger-text">{{ fmtMoney(r.advertising_fee, 'CNY') }}</td>
              <td>{{ fmtMoney(r.influencer_commission, 'CNY') }}</td>
              <td>{{ fmtMoney(r.platform_commission, 'CNY') }}</td>
              <td>{{ fmtMoney(r.last_mile_fee, 'CNY') }}</td>
              <td>{{ fmtMoney(r.tax_total, 'CNY') }}</td>
              <td>{{ fmtMoney(r.platform_net_receipt, 'CNY') }}</td>
              <td>{{ r.order_roi == null ? '—' : fmtNum(r.order_roi, 2) }}</td>
              <td>{{ fmtPct(r.profit_margin) }}</td>
              <td>{{ fmtMoney(r.gross_profit_mxn) }}</td>
              <td>{{ fmtMoney(r.gross_profit_rmb, 'RMB') }}</td>
              <td>{{ fmtMoney(r.purchase_cost_total, 'CNY') }}</td>
              <td>{{ fmtMoney(r.headway_cost_total, 'CNY') }}</td>
              <td>{{ fmtMoney(r.warehousing_fee, 'CNY') }}</td>
              <td>{{ fmtMoney(r.outbound_fee, 'CNY') }}</td>
              <td>{{ fmtMoney(r.storage_fee, 'CNY') }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="summary" class="footer-bar">
        <span>共 {{ summary.count }} 条</span>
        <span>总原价 {{ fmtMoney(summary.origin_sale_price_sum) }}</span>
        <span>总销售 {{ fmtMoney(summary.order_sale_price_sum) }}</span>
        <span class="danger-text">低于限价 {{ fmtMoney(summary.below_price_sum) }}</span>
        <span class="primary-text">高于限价 {{ fmtMoney(summary.above_price_sum) }}</span>
        <span class="danger-text">广告费 {{ fmtMoney(summary.advertising_fee_sum) }}</span>
      </div>

      <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </section>

    <div v-if="gallery" class="gallery-mask" @click="gallery = null">
      <div class="gallery" @click.stop>
        <img
          v-for="(src, i) in gallery"
          :key="i"
          :src="src"
          alt=""
          referrerpolicy="no-referrer"
        />
        <button type="button" class="btn btn-ghost" @click="gallery = null">关闭</button>
      </div>
    </div>

    <Teleport to="body">
      <div
        v-if="floatTip"
        class="float-tip"
        :style="{ left: `${floatTip.left}px`, top: `${floatTip.top}px` }"
      >
        {{ floatTip.text }}
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.hero-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1.25rem;
}
.stat {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
  min-width: 6.5rem;
}
.stat-k {
  font-size: 0.75rem;
  color: #78716c;
}
.stat.danger strong,
.danger-text {
  color: #b91c1c;
}
.stat.primary strong,
.primary-text {
  color: #1d4ed8;
}
.panel {
  background: #fff;
  border: 1px solid #e7e5e4;
  border-radius: 12px;
  padding: 1rem;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1rem;
  align-items: end;
}
.filters label {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  font-size: 0.8rem;
  color: #78716c;
}
.filters label.grow {
  flex: 1 1 12rem;
  min-width: 10rem;
}
.filters select,
.filters input {
  min-height: 2.25rem;
  border: 1px solid #d6d3d1;
  border-radius: 8px;
  padding: 0.35rem 0.6rem;
  background: #fff;
}
.filter-actions {
  display: flex;
  gap: 0.5rem;
}
.btn {
  border-radius: 8px;
  border: 1px solid transparent;
  padding: 0.45rem 0.9rem;
  cursor: pointer;
}
.btn-primary {
  background: #ea580c;
  color: #fff;
}
.btn-ghost {
  background: #fff;
  border-color: #d6d3d1;
}
.table-panel {
  padding-bottom: 0.5rem;
}
.table-wrap {
  overflow: auto;
  max-height: min(70vh, 820px);
  border: 1px solid #e7e5e4;
  border-radius: 10px;
}
.orders-table {
  --cell-pad-y: 0.72rem;
  --cell-pad-x: 0.95rem;
  width: max-content;
  min-width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 0.84rem;
}
th,
td {
  padding: var(--cell-pad-y) var(--cell-pad-x);
  border-bottom: 1px solid #e7e5e4;
  text-align: left;
  white-space: nowrap;
  vertical-align: middle;
  background: #fff;
  box-sizing: border-box;
}
th {
  color: #78716c;
  font-weight: 650;
  position: sticky;
  top: 0;
  z-index: 3;
  background: #fafaf9;
  letter-spacing: 0.01em;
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
.c-order {
  left: 0;
  min-width: 180px;
  width: 180px;
}
.c-img {
  left: 180px;
  min-width: 84px;
  width: 84px;
  line-height: 0;
}
.c-shop {
  left: 264px;
  min-width: 180px;
  width: 180px;
}
.c-ops {
  left: 444px;
  min-width: 108px;
  width: 108px;
  box-shadow: 6px 0 12px -8px rgba(28, 25, 23, 0.18);
}
.order-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.2rem;
}
.link {
  border: 0;
  background: none;
  color: #c2410c;
  cursor: pointer;
  font: inherit;
  padding: 0;
  text-align: left;
}
.copy {
  border: 0;
  background: none;
  color: #a8a29e;
  cursor: pointer;
  font-size: 0.72rem;
  padding: 0;
}
.thumb-box {
  width: 44px;
  height: 44px;
  min-width: 44px;
  min-height: 44px;
  max-width: 44px;
  max-height: 44px;
  overflow: hidden;
  border-radius: 10px;
  line-height: 0;
}
.thumb-wrap {
  position: relative;
  display: block;
  width: 44px !important;
  height: 44px !important;
  min-width: 44px;
  min-height: 44px;
  max-width: 44px;
  max-height: 44px;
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
  vertical-align: top;
}
.thumb-wrap:disabled {
  cursor: default;
}
.thumb {
  position: absolute;
  inset: 0;
  width: 44px !important;
  height: 44px !important;
  max-width: 44px;
  max-height: 44px;
  object-fit: cover;
  border-radius: 10px;
  border: 1px solid #e7e5e4;
  display: block;
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}
.thumb.empty {
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f5f5f4;
  color: #a8a29e;
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: 0;
  overflow: hidden;
  white-space: nowrap;
}
.thumb-badge {
  position: absolute;
  right: -2px;
  bottom: -2px;
  z-index: 1;
  background: #1c1917;
  color: #fff;
  font-size: 10px;
  line-height: 1;
  border-radius: 999px;
  padding: 2px 4px;
}
.shop-cell {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.shop-tag {
  display: inline-flex;
  align-self: flex-start;
  color: #fff;
  border-radius: 6px;
  padding: 0.15rem 0.45rem;
  font-size: 0.75rem;
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.small {
  font-size: 0.75rem;
}
.muted {
  color: #a8a29e;
}
.wrap-cell {
  white-space: normal;
  max-width: 220px;
  line-height: 1.35;
}
.info-cell {
  max-width: 240px;
}
.tip-cell {
  position: relative;
}
.info-clip {
  display: inline-block;
  max-width: 240px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: middle;
  line-height: 1.35;
}
.info-clip.truncated,
.oval-sku.truncated {
  cursor: help;
  border-bottom: 1px dashed #a8a29e;
}
.clip-tip {
  position: absolute;
  z-index: 25;
  left: 0;
  top: calc(100% - 2px);
  min-width: 200px;
  max-width: min(420px, 48vw);
  padding: 0.55rem 0.7rem;
  border-radius: 8px;
  background: #1c1917;
  color: #fafaf9;
  font-size: 0.78rem;
  font-weight: 500;
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
  box-shadow: 0 12px 28px rgba(28, 25, 23, 0.28);
  pointer-events: none;
}
.sku-cell {
  white-space: nowrap;
}
.sku-tip-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  max-width: 100%;
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: help;
  vertical-align: middle;
}
.sku-more {
  flex: none;
  font-size: 0.72rem;
  font-weight: 700;
  color: #57534e;
  background: #f5f5f4;
  border: 1px solid #e7e5e4;
  border-radius: 999px;
  padding: 0.1rem 0.4rem;
  line-height: 1.3;
}
.float-tip {
  position: fixed;
  z-index: 9999;
  min-width: 160px;
  max-width: min(420px, 70vw);
  padding: 0.55rem 0.75rem;
  border-radius: 8px;
  background: #1c1917;
  color: #fafaf9;
  font-size: 0.78rem;
  font-weight: 500;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  box-shadow: 0 12px 28px rgba(28, 25, 23, 0.28);
  pointer-events: none;
}
.oval {
  display: inline-flex;
  align-items: center;
  max-width: 220px;
  padding: 0.12rem 0.55rem;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: middle;
}
.oval-ok {
  color: #166534;
  background: #dcfce7;
  border-color: #bbf7d0;
}
.oval-info {
  color: #1e40af;
  background: #dbeafe;
  border-color: #bfdbfe;
}
.oval-pending {
  color: #1d4ed8;
  background: #eff6ff;
  border-color: #bfdbfe;
}
.oval-warn {
  color: #92400e;
  background: #fef3c7;
  border-color: #fde68a;
}
.oval-bad {
  color: #991b1b;
  background: #fee2e2;
  border-color: #fecaca;
}
.oval-neutral {
  color: #44403c;
  background: #f5f5f4;
  border-color: #e7e5e4;
}
.oval-muted {
  color: #a8a29e;
  background: #fafaf9;
  border-color: #e7e5e4;
}
.oval-type-normal {
  color: #0f766e;
  background: #ccfbf1;
  border-color: #99f6e4;
}
.oval-type-sample {
  color: #6d28d9;
  background: #ede9fe;
  border-color: #ddd6fe;
}
.oval-type-exchange {
  color: #c2410c;
  background: #ffedd5;
  border-color: #fed7aa;
}
.oval-type-gift {
  color: #be185d;
  background: #fce7f3;
  border-color: #fbcfe8;
}
.oval-type-void {
  color: #57534e;
  background: #e7e5e4;
  border-color: #d6d3d1;
}
.oval-sku {
  position: relative;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-weight: 550;
}
.oval-name {
  max-width: 92px;
}
.oval-sale-yes {
  color: #991b1b;
  background: #fee2e2;
  border-color: #fecaca;
}
.oval-sale-no {
  color: #166534;
  background: #dcfce7;
  border-color: #bbf7d0;
}
.oval-stock-out {
  color: #991b1b;
  background: #fee2e2;
  border-color: #fecaca;
}
.oval-stock-low {
  color: #9a3412;
  background: #ffedd5;
  border-color: #fed7aa;
}
.oval-stock-mid {
  color: #1e40af;
  background: #dbeafe;
  border-color: #bfdbfe;
}
.oval-stock-ok {
  color: #166534;
  background: #dcfce7;
  border-color: #bbf7d0;
}
.oval-days-urgent {
  color: #991b1b;
  background: #fee2e2;
  border-color: #fecaca;
}
.oval-days-warn {
  color: #9a3412;
  background: #ffedd5;
  border-color: #fed7aa;
}
.oval-days-ok {
  color: #166534;
  background: #dcfce7;
  border-color: #bbf7d0;
}
.oval-days-long {
  color: #1e40af;
  background: #dbeafe;
  border-color: #bfdbfe;
}
.oval-days-slow {
  color: #6b21a8;
  background: #f3e8ff;
  border-color: #e9d5ff;
}
.discount-text {
  color: #dc2626;
  font-weight: 700;
}
.track-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.25rem;
}
.copy-chip {
  display: inline-flex;
  align-items: center;
  max-width: 220px;
  margin: 0;
  padding: 0.05rem 0.15rem;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: #c2410c;
  font: inherit;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  cursor: pointer;
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.copy-chip:hover {
  background: #fff7ed;
  text-decoration: underline;
}
.copy-chip.outbound {
  color: #78716c;
}
.copy-chip.outbound:hover {
  color: #c2410c;
  background: #fff7ed;
}
.copy-chip.copied {
  color: #166534;
  background: #dcfce7;
  text-decoration: none;
  font-weight: 650;
}
.tag {
  display: inline-flex;
  padding: 0.1rem 0.45rem;
  border-radius: 999px;
  background: #f5f5f4;
  font-size: 0.75rem;
}
.tag.danger {
  background: #fee2e2;
  color: #b91c1c;
}
.diff.below {
  color: #b91c1c;
  font-weight: 600;
}
.diff.above {
  color: #1d4ed8;
  font-weight: 600;
}
.limit-cell {
  position: relative;
}
.limit-pop {
  position: absolute;
  z-index: 20;
  top: 100%;
  left: 0;
  min-width: 220px;
  background: #111827;
  color: #f9fafb;
  border-radius: 8px;
  padding: 0.6rem 0.75rem;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.25);
}
.limit-pop table {
  width: 100%;
  font-size: 0.75rem;
}
.limit-pop th,
.limit-pop td {
  border: 0;
  padding: 0.2rem 0.25rem;
  color: inherit;
  background: transparent;
  position: static;
}
.formula {
  margin: 0.4rem 0 0;
  font-size: 0.75rem;
  color: #fcd34d;
}
.footer-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1.25rem;
  padding: 0.75rem 0.25rem;
  font-size: 0.85rem;
  color: #57534e;
}
.error {
  color: #b91c1c;
}
.warn {
  color: #b45309;
  font-size: 0.85rem;
}
.gallery-mask {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.55);
  z-index: 50;
  display: grid;
  place-items: center;
  padding: 1rem;
}
.gallery {
  background: #fff;
  border-radius: 12px;
  padding: 1rem;
  max-width: min(90vw, 720px);
  max-height: 80vh;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}
.gallery img {
  width: 100%;
  border-radius: 8px;
}
</style>
