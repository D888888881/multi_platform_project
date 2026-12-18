<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Pagination from '../../components/Pagination.vue'
import DateRangePicker from '../../components/DateRangePicker.vue'
import { api, ApiRequestError, type PortalMessageItem } from '../../api/client'
import { useAuth } from '../../stores/auth'
import { useMessages } from '../../stores/messages'
import { useShop } from '../../stores/shop'
import { beijingToday, formatBeijingTime } from '../../time'
import { toast } from '../../composables/toast'

type ListingRow = {
  shop_id?: string
  product_id?: string
  sku_id?: string
  seller_sku?: string
  sold_qty?: number
  v?: number
  share_pct?: number
  target_qty?: number
  link_source?: string
}

const ZERO_PREVIEW_N = 5
/** 待执行消息：≥48h 过期，24–48h 即将过期 */
const MSG_EXPIRE_HOURS = 48
const MSG_WARN_HOURS = 24

const { isSuperAdmin } = useAuth()
const { loadShops } = useShop()
const { refreshUnread } = useMessages()
const route = useRoute()
const router = useRouter()

const focusMessageId = ref('')

const items = ref<PortalMessageItem[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const counts = ref({
  pending: 0,
  unread: 0,
  executed: 0,
  dismissed: 0,
  total: 0,
})

/** 状态：'' | pending | fresh | soon | expired | executed | unread | read | dismissed */
const statusFilter = ref('pending')
/** 类型：'' | notify | command */
const typeFilter = ref('')
/** 业务：'' | pricing | oversell */
const categoryFilter = ref('')
const start = ref('')
const end = ref('')
const bjToday = ref(beijingToday())
const localSku = ref('')
const localSkuDraft = ref('')

const loading = ref(true)
const actingId = ref<number | null>(null)
const refreshingId = ref<number | null>(null)
const clearAllBusy = ref(false)
const adjustProgress = ref<{
  messageId: number
  jobId: number
  pct: number
  text: string
} | null>(null)

async function copySku(text: string, ev?: Event) {
  ev?.stopPropagation()
  const v = String(text || '').trim()
  if (!v) return
  try {
    await navigator.clipboard.writeText(v)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = v
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
  }
  toast.ok(`已复制 ${v}`)
}
/** 消息卡展开：默认折叠，避免链接清单刷屏 */
const expanded = ref<Record<number, boolean>>({})
/** 调零表「显示全部」 */
const zeroExpanded = ref<Record<number, boolean>>({})
let listTimer: ReturnType<typeof setInterval> | null = null

const needsActionCount = computed(
  () => counts.value.pending + counts.value.unread,
)

async function onClearAllMessages() {
  if (!isSuperAdmin.value) return
  const n = needsActionCount.value
  if (n <= 0) {
    toast.ok('当前没有待处理消息')
    return
  }
  const okConfirm = window.confirm(
    `确定将可见范围内 ${n} 条待处理消息（待执行 / 未读 / 失败可重试）全部标为已忽略？\n` +
      '已执行记录不会改动。此操作不可撤销。',
  )
  if (!okConfirm) return
  clearAllBusy.value = true
  try {
    const data = await api.messagesClearAll({ scope: 'actionable' })
    toast.ok(`已清空 ${data.dismissed ?? 0} 条待处理消息`)
    page.value = 1
    await Promise.all([loadList(true), refreshUnread()])
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '清空失败')
  } finally {
    clearAllBusy.value = false
  }
}

async function loadList(silent = false) {
  if (!silent) loading.value = true
  try {
    const data = await api.messages({
      id: focusMessageId.value || undefined,
      status: focusMessageId.value ? '' : statusFilter.value || undefined,
      msg_type: typeFilter.value || undefined,
      category: categoryFilter.value || undefined,
      local_sku: localSku.value || undefined,
      start: start.value || undefined,
      end: end.value || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    if (data.counts) counts.value = data.counts
  } catch (e) {
    if (!silent) toast.err(e instanceof Error ? e.message : '加载失败')
  } finally {
    if (!silent) loading.value = false
  }
}

function asListingList(raw: unknown): ListingRow[] {
  if (!Array.isArray(raw)) return []
  return raw.map((x) => {
    const o = (x || {}) as Record<string, unknown>
    const num = (k: string) => {
      const v = o[k]
      const n = typeof v === 'number' ? v : Number(v)
      return Number.isFinite(n) ? n : 0
    }
    return {
      shop_id: String(o.shop_id || ''),
      product_id: String(o.product_id || ''),
      sku_id: String(o.sku_id || ''),
      seller_sku: String(o.seller_sku || ''),
      sold_qty: num('sold_qty'),
      v: num('v'),
      share_pct: num('share_pct'),
      target_qty: num('target_qty'),
      link_source: String(o.link_source || ''),
    }
  })
}

function payloadOf(m: PortalMessageItem) {
  return (m.payload || {}) as Record<string, unknown>
}

function execResultOf(m: PortalMessageItem) {
  const p = payloadOf(m)
  const er = p.exec_result
  return er && typeof er === 'object' ? (er as Record<string, unknown>) : null
}

function pricingTarget(m: PortalMessageItem) {
  const p = payloadOf(m)
  if (m.category !== 'pricing') return null
  const promo = (p.promotions && typeof p.promotions === 'object'
    ? (p.promotions as Record<string, unknown>)
    : null)
  const promoItems = Array.isArray(promo?.items) ? (promo!.items as Array<Record<string, unknown>>) : []
  return {
    product_id: String(p.product_id || ''),
    sku_id: String(p.sku_id || ''),
    seller_sku: String(p.seller_sku || ''),
    current_price: p.current_price_mxn,
    new_price: p.new_price_mxn,
    floor_price: p.floor_price_mxn,
    step_pct: p.step_pct,
    promo_warning: String(p.promo_warning || promo?.warning || ''),
    effective_promo: promo?.effective_promo_price_mxn,
    promo_items: promoItems.map((it) => ({
      title: String(it.title || ''),
      activity_type: String(it.activity_type || ''),
      activity_price: it.activity_price_mxn,
      discount_pct: it.discount_pct,
      syncable: !!it.syncable,
    })),
  }
}


function zeroPlan(m: PortalMessageItem) {
  if (m.category === 'pricing') return null
  const p = payloadOf(m)
  const er = execResultOf(m)
  const kept = asListingList(er?.kept ?? p.kept)
  const zeroed = asListingList(er?.zeroed ?? p.to_zero ?? p.zeroed)
  const keepTop = Number(er?.keep_top_n ?? p.keep_top_n ?? 0)
  const wantsZeroUi =
    m.action_code === 'WAIT_HUMAN' ||
    m.action_code === 'KEEP_TOP_N_ZERO_OTHERS' ||
    kept.length > 0 ||
    zeroed.length > 0
  if (!wantsZeroUi) return null
  if (!kept.length && !zeroed.length && !(keepTop > 0)) return null
  const avail = Number(er?.avail ?? p.avail ?? 0)
  const reserve = Number(er?.reserve ?? p.reserve ?? 0)
  const allocatable = Number(er?.allocatable ?? p.allocatable ?? NaN)
  const daysLeftRaw = er?.days_left ?? p.days_left
  const daysLeft = Number(daysLeftRaw)
  const skuV = Number(er?.v ?? p.v ?? 0)
  const skippedRaw = er?.skipped
  const skipped = Array.isArray(skippedRaw)
    ? skippedRaw.map((x) => {
        const o = (x || {}) as Record<string, unknown>
        return {
          shop_id: String(o.shop_id || ''),
          product_id: String(o.product_id || ''),
          error: String(o.error || ''),
        }
      })
    : []
  return {
    keep_top_n: keepTop,
    avail: Number.isFinite(avail) ? avail : 0,
    reserve: Number.isFinite(reserve) ? reserve : 0,
    allocatable: Number.isFinite(allocatable) ? allocatable : null,
    all_zero: Boolean(er?.all_zero ?? p.all_zero),
    days_left: Number.isFinite(daysLeft) ? daysLeft : null,
    v: Number.isFinite(skuV) ? skuV : 0,
    kept,
    zeroed,
    catalog_zero_count: Number(er?.catalog_zero_count ?? p.catalog_zero_count ?? 0) || 0,
    rejected_cross_community_count:
      Number(
        er?.rejected_cross_community_count ?? p.rejected_cross_community_count ?? 0,
      ) || 0,
    stale_message: Boolean(p.stale_message),
    message_age_hours: Number(p.message_age_hours ?? 0) || 0,
    listingError: String(p.listing_preview_error || ''),
    warning: String(er?.warning || ''),
    skipped,
  }
}

function isExpanded(m: PortalMessageItem) {
  return !!expanded.value[m.id]
}

function toggleExpand(m: PortalMessageItem) {
  expanded.value = { ...expanded.value, [m.id]: !expanded.value[m.id] }
}

function isZeroListExpanded(m: PortalMessageItem) {
  return !!zeroExpanded.value[m.id]
}

function toggleZeroList(m: PortalMessageItem) {
  zeroExpanded.value = {
    ...zeroExpanded.value,
    [m.id]: !zeroExpanded.value[m.id],
  }
}

function visibleZeroed(m: PortalMessageItem) {
  const zp = zeroPlan(m)
  if (!zp) return []
  if (isZeroListExpanded(m) || zp.zeroed.length <= ZERO_PREVIEW_N) {
    return zp.zeroed
  }
  return zp.zeroed.slice(0, ZERO_PREVIEW_N)
}

function msgSummary(m: PortalMessageItem) {
  const zp = zeroPlan(m)
  if (zp) {
    const cat =
      zp.catalog_zero_count > 0 ? `（含未出单 ${zp.catalog_zero_count}）` : ''
    const rej =
      zp.rejected_cross_community_count > 0
        ? ` · 剔除 ${zp.rejected_cross_community_count}`
        : ''
    const budget =
      zp.reserve > 0 || zp.allocatable != null
        ? ` · 真库存 ${zp.avail} / 预留 ${zp.reserve} / 可分配 ${
            zp.allocatable != null ? zp.allocatable : '—'
          }${zp.all_zero ? '（全调零）' : ''}`
        : ` · 真库存 ${zp.avail}`
    return `保留 ${zp.kept.length} · 调零 ${zp.zeroed.length}${cat}${rej}${budget}${
      zp.days_left != null ? ` · 可卖 ${zp.days_left} 天` : ''
    }${zp.v ? ` · 日销 ${zp.v.toFixed(2)}` : ''}`
  }
  const pt = pricingTarget(m)
  if (pt) {
    return `改价 ${pt.seller_sku || pt.product_id || ''} → ${fmtMoney(pt.new_price)}`
  }
  const body = String(m.body || '').trim()
  if (body.length <= 80) return body
  return `${body.slice(0, 80)}…`
}

function fmtMoney(n: unknown) {
  const v = Number(n)
  if (!Number.isFinite(v)) return '—'
  return `MX$${v.toFixed(2)}`
}

function isCommand(m: PortalMessageItem) {
  return m.msg_type === 'command'
}

function isNotify(m: PortalMessageItem) {
  return m.msg_type !== 'command'
}

function canExecute(m: PortalMessageItem) {
  return (
    isSuperAdmin.value &&
    isCommand(m) &&
    (m.status === 'pending' || m.status === 'failed')
  )
}

function canRefresh(m: PortalMessageItem) {
  const u = messageUrgency(m)
  if (u !== 'expired' && u !== 'soon') return false
  if (m.category === 'pricing') return false
  return isCommand(m) && (m.status === 'pending' || m.status === 'failed')
}

async function onRefresh(m: PortalMessageItem) {
  refreshingId.value = m.id
  try {
    const data = await api.messageRefresh(m.id)
    if (data.message) {
      items.value = items.value.map((x) => (x.id === m.id ? data.message : x))
      expanded.value = { ...expanded.value, [m.id]: true }
    }
    const keepN = data.keep_count ?? 0
    const zeroN = data.zero_count ?? 0
    const avail = data.avail ?? '—'
    const days =
      data.days_left != null && Number.isFinite(Number(data.days_left))
        ? ` · 可卖 ${data.days_left} 天`
        : ''
    const vTxt =
      data.v != null && Number.isFinite(Number(data.v))
        ? ` · 日销 ${Number(data.v).toFixed(2)}`
        : ''
    toast.ok(
      data.refreshed
        ? `已按当前真库存更新 ${m.local_sku || ''}：保留 ${keepN} · 调零 ${zeroN} · 真库存 ${avail}${days}${vTxt}（仅在售链接）`
        : '该消息没有可更新的链接清单',
    )
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '更新消息失败')
  } finally {
    refreshingId.value = null
  }
}

function canDismiss(m: PortalMessageItem) {
  if (m.status === 'executed' || m.status === 'dismissed') return false
  if (isCommand(m)) return m.status === 'pending' || m.status === 'failed'
  // 提醒：未读/已读可忽略；历史错误标成 failed 的提醒也可忽略
  return (
    m.status === 'unread' ||
    m.status === 'read' ||
    m.status === 'failed'
  )
}

function canMarkRead(m: PortalMessageItem) {
  return isNotify(m) && (m.status === 'unread' || m.status === 'failed')
}

function typeLabel(t: string) {
  return t === 'command' ? '执行' : '提醒'
}

function isPartialExecSuccess(m: PortalMessageItem) {
  if (m.exec_partial_success) return true
  const er = execResultOf(m)
  return er?.partial_success === true
}

function statusLabel(s: string) {
  const map: Record<string, string> = {
    unread: '未读',
    read: '已读',
    pending: '待执行',
    executed: '已执行',
    dismissed: '已忽略',
    failed: '执行失败',
  }
  return map[s] || s
}

function messageStatusLabel(m: PortalMessageItem) {
  if (isPartialExecSuccess(m) && m.status === 'executed') return '部分成功'
  return statusLabel(m.status)
}

function categoryLabel(c: string) {
  if (c === 'pricing') return '调价'
  if (c === 'oversell') return '库存调零'
  return c || '—'
}

type MsgUrgency = 'expired' | 'soon' | 'fresh' | ''

function messageAgeHours(m: PortalMessageItem): number {
  const raw = m.created_at
  if (!raw) return 0
  const t = new Date(raw).getTime()
  if (!Number.isFinite(t)) return 0
  return Math.max(0, (Date.now() - t) / (3600 * 1000))
}

/** 仅待执行/失败的可执行类消息展示时效 */
function messageUrgency(m: PortalMessageItem): MsgUrgency {
  if (!isCommand(m)) return ''
  if (m.status !== 'pending' && m.status !== 'failed') return ''
  const h = messageAgeHours(m)
  if (h >= MSG_EXPIRE_HOURS) return 'expired'
  if (h >= MSG_WARN_HOURS) return 'soon'
  return 'fresh'
}

function urgencyLabel(u: MsgUrgency): string {
  if (u === 'expired') return '已过期'
  if (u === 'soon') return '即将过期'
  return ''
}

function urgencyAgeText(m: PortalMessageItem): string {
  const u = messageUrgency(m)
  if (!u) return ''
  const h = Math.floor(messageAgeHours(m))
  const day = Math.floor(h / 24)
  const hr = h % 24
  if (u === 'expired') {
    return day > 0 ? `未执行 ${day} 天 ${hr} 小时` : `未执行 ${h} 小时`
  }
  if (u === 'soon') {
    return day > 0 ? `已悬挂 ${day} 天 ${hr} 小时` : `已悬挂 ${h} 小时`
  }
  if (h >= 1) return `已创建 ${h} 小时`
  return '24 小时内'
}

function confirmText(m: PortalMessageItem) {
  const lines = [
    m.category === 'pricing' ? '确认执行改价？' : '确认执行库存调零？',
    `店铺: ${m.shop_id || '—'}`,
    `本地SKU: ${m.local_sku || '—'}`,
    m.title,
    '',
  ]
  const pt = pricingTarget(m)
  if (pt) {
    lines.push(
      '【将改价的链接】',
      `卖家SKU: ${pt.seller_sku || '—'}`,
      `商品ID: ${pt.product_id || '—'}`,
      `规格ID: ${pt.sku_id || '—'}`,
      `零售价: ${fmtMoney(pt.current_price)} → ${fmtMoney(pt.new_price)}`,
    )
    if (pt.promo_items.length) {
      lines.push('【进行中促销（将同步）】')
      for (const it of pt.promo_items) {
        const priceBit =
          it.activity_price != null
            ? `活动价 ${fmtMoney(it.activity_price)}`
            : it.discount_pct != null
              ? `折扣 ${it.discount_pct}%`
              : '—'
        lines.push(
          `- ${it.activity_type || '活动'} ${it.title || ''} · ${priceBit}` +
            (it.syncable ? ' · 可同步' : ' · 仅提示'),
        )
      }
    }
  }
  const zp = zeroPlan(m)
  if (zp) {
    lines.push('【保留链接】')
    for (const r of zp.kept) {
      lines.push(
        `- [${r.shop_id || '?'}] ${r.seller_sku || '(无卖家SKU)'} | product=${r.product_id} | sku=${r.sku_id}` +
          ` | 链接日销=${(r.v ?? 0).toFixed(2)} | 占比=${r.share_pct ?? 0}% | 分配=${r.target_qty ?? 0}`,
      )
    }
    lines.push('【将调零链接】')
    if (!zp.zeroed.length) lines.push('- （无）')
    for (const r of zp.zeroed) {
      lines.push(
        `- [${r.shop_id || '?'}] ${r.seller_sku || '(无卖家SKU)'} | product=${r.product_id} | sku=${r.sku_id}` +
          ` | 链接日销=${(r.v ?? 0).toFixed(2)}`,
      )
    }
    if (zp.rejected_cross_community_count > 0) {
      lines.push(
        '',
        `【共同体校验剔除 ${zp.rejected_cross_community_count} 条】（不会执行调零/改库存）`,
      )
    }
    if (zp.stale_message && zp.message_age_hours > 0) {
      lines.push(
        '',
        `⚠ 消息已悬挂 ${zp.message_age_hours} 小时，方案已按当前真库存重算。`,
        '若仍要执行，下一步需二次确认。',
      )
    }
  }
  lines.push(
    '',
    '确认后将真实调用 TikTok 接口修改线上数据。',
    '请到卖家中心核对卖家SKU / 商品ID 后再确认。',
  )
  return lines.join('\n')
}

async function onRead(m: PortalMessageItem) {
  try {
    await api.messageRead(m.id)
    await Promise.all([loadList(true), refreshUnread()])
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '标记已读失败')
  }
}

function execError(m: PortalMessageItem): string | null {
  const er = (m.payload as Record<string, unknown> | undefined)?.exec_result
  if (!er || typeof er !== 'object') return null
  const err = (er as Record<string, unknown>).error
  return typeof err === 'string' && err.trim() ? err : null
}

function isAutoExecuted(m: PortalMessageItem): boolean {
  const p = payloadOf(m)
  if (p.auto_executed === true) return true
  const er = p.exec_result
  if (er && typeof er === 'object' && (er as Record<string, unknown>).auto_executed) {
    return true
  }
  return false
}

async function onExecute(m: PortalMessageItem) {
  if (!isSuperAdmin.value) {
    toast.warn('仅超级管理员可确认执行')
    return
  }
  if (!confirm(confirmText(m))) return
  actingId.value = m.id
  adjustProgress.value = null

  async function afterEnqueue(
    r: Awaited<ReturnType<typeof api.messageExecute>>,
  ) {
    if (r.async && r.job_id) {
      adjustProgress.value = {
        messageId: m.id,
        jobId: r.job_id,
        pct: Number(r.job?.progress_pct || 0),
        text: r.job?.message || '已排队…',
      }
      await pollAdjustJob(r.job_id, m.id)
    }
    await Promise.all([loadList(true), refreshUnread()])
  }

  try {
    const r = await api.messageExecute(m.id)
    await afterEnqueue(r)
  } catch (e) {
    if (e instanceof ApiRequestError && e.status === 409) {
      const staleData = (e.data || {}) as Record<string, unknown>
      if (staleData.stale_message) {
        const age = staleData.message_age_hours ?? '?'
        const rej = Number(staleData.rejected_cross_community_count ?? 0)
        const keepN = Number(staleData.operable_keep_count ?? 0)
        const zeroN = Number(staleData.operable_zero_count ?? 0)
        const okStale = window.confirm(
          `消息已悬挂 ${age} 小时，已按当前真库存重算。\n` +
            `保留 ${keepN} 条 · 调零 ${zeroN} 条` +
            (rej > 0 ? ` · 剔除 ${rej} 条` : '') +
            `\n\n确认仍要执行？`,
        )
        if (!okStale) return
        try {
          const r2 = await api.messageExecute(m.id, { acknowledge_stale: true })
          await afterEnqueue(r2)
          return
        } catch (e2) {
          toast.err(e2 instanceof Error ? e2.message : '执行失败')
          await loadList(true)
          return
        }
      }
    }
    toast.err(e instanceof Error ? e.message : '执行失败')
    await loadList(true)
  } finally {
    actingId.value = null
    adjustProgress.value = null
  }
}

async function pollAdjustJob(jobId: number, messageId: number) {
  const terminal = new Set(['succeeded', 'failed', 'cancelled'])
  for (let i = 0; i < 240; i++) {
    await new Promise((r) => setTimeout(r, 1500))
    try {
      const { job } = await api.inventoryAdjustJob(jobId)
      adjustProgress.value = {
        messageId,
        jobId,
        pct: Number(job.progress_pct || 0),
        text: job.message || job.status,
      }
      if (terminal.has(job.status)) {
        if (job.status !== 'succeeded') {
          toast.err(job.error || job.message || '调库存失败')
        }
        return
      }
    } catch (e) {
      toast.err(e instanceof Error ? e.message : '查询执行进度失败')
      return
    }
  }
  toast.warn('调库存超时，请稍后刷新消息列表查看结果')
}

async function onDismiss(m: PortalMessageItem) {
  const tip = isCommand(m)
    ? '忽略后将不再提示执行，确定忽略？'
    : '忽略此提醒？'
  if (!confirm(tip)) return
  actingId.value = m.id
  try {
    await api.messageDismiss(m.id)
    await Promise.all([loadList(true), refreshUnread()])
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '忽略失败')
  } finally {
    actingId.value = null
  }
}

function clearDateRange() {
  start.value = ''
  end.value = ''
}

function applyLocalSkuSearch() {
  const next = localSkuDraft.value.trim()
  if (next === localSku.value) {
    void loadList()
    return
  }
  localSku.value = next
}

function clearLocalSkuSearch() {
  localSkuDraft.value = ''
  if (!localSku.value) return
  localSku.value = ''
}

function setStatusQuick(s: string) {
  statusFilter.value = s
}

watch([statusFilter, typeFilter, categoryFilter, start, end, localSku], () => {
  if (page.value !== 1) {
    page.value = 1
    return
  }
  void loadList()
})

watch([page, pageSize], () => {
  void loadList()
})

function clearFocusMessage() {
  focusMessageId.value = ''
  router.replace({ path: route.path })
  void loadList()
}

function applyRouteQuery() {
  const raw = String(route.query.id || route.query.message_id || '').trim()
  focusMessageId.value = raw
}

onMounted(async () => {
  bjToday.value = beijingToday()
  applyRouteQuery()
  await Promise.all([loadShops().catch(() => undefined), loadList()])
  listTimer = setInterval(() => {
    void loadList(true)
    void refreshUnread()
  }, 15_000)
  document.addEventListener('visibilitychange', onVis)
})

watch(
  () => route.query.id,
  () => {
    applyRouteQuery()
    void loadList()
  },
)

function onVis() {
  if (document.visibilityState === 'visible') {
    void loadList(true)
    void refreshUnread()
  }
}

onUnmounted(() => {
  document.removeEventListener('visibilitychange', onVis)
  if (listTimer) clearInterval(listTimer)
})
</script>

<template>
  <div class="messages">
    <header class="hero hero-dark accent-purple fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · Inbox</p>
        <h1>消息中心</h1>
        <p class="hero-desc">
          只有两类：提醒（已读 / 忽略）与执行（确认执行 / 忽略）。待执行优先排列；确认执行仅超管可用。库存调零走后台异步任务（不堵轮询）；改价仍同步。
        </p>
      </div>
      <div class="hero-stats">
        <div class="mini-kpi urgent" @click="setStatusQuick('pending')">
          <span>待执行</span>
          <strong>{{ counts.pending }}</strong>
        </div>
        <div class="mini-kpi" @click="setStatusQuick('unread')">
          <span>未读提醒</span>
          <strong>{{ counts.unread }}</strong>
        </div>
        <div class="mini-kpi soft" @click="setStatusQuick('')">
          <span>全部</span>
          <strong>{{ counts.total }}</strong>
        </div>
      </div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <div v-if="focusMessageId" class="hero-focus-banner fade-up">
      当前仅显示待办消息 #{{ focusMessageId }}
      <button type="button" @click="clearFocusMessage">查看全部</button>
    </div>


    <section class="filters-card fade-up fade-up-d1">
      <div class="filter-row">
        <div class="seg-wrap" role="group" aria-label="消息类型">
          <button
            type="button"
            class="seg"
            :class="{ on: typeFilter === '' }"
            @click="typeFilter = ''"
          >
            全部类型
          </button>
          <button
            type="button"
            class="seg"
            :class="{ on: typeFilter === 'command' }"
            @click="typeFilter = 'command'"
          >
            执行
          </button>
          <button
            type="button"
            class="seg"
            :class="{ on: typeFilter === 'notify' }"
            @click="typeFilter = 'notify'"
          >
            提醒
          </button>
        </div>

        <div class="seg-wrap" role="group" aria-label="业务">
          <button
            type="button"
            class="seg"
            :class="{ on: categoryFilter === '' }"
            @click="categoryFilter = ''"
          >
            全部业务
          </button>
          <button
            type="button"
            class="seg"
            :class="{ on: categoryFilter === 'oversell' }"
            @click="categoryFilter = 'oversell'"
          >
            库存调零
          </button>
          <button
            type="button"
            class="seg"
            :class="{ on: categoryFilter === 'pricing' }"
            @click="categoryFilter = 'pricing'"
          >
            调价
          </button>
        </div>
      </div>

      <div class="filter-row">
        <label class="field field-sku">
          <span>本地 SKU</span>
          <form class="sku-search" @submit.prevent="applyLocalSkuSearch">
            <input
              v-model="localSkuDraft"
              type="search"
              placeholder="模糊搜索本地 SKU"
              aria-label="按本地 SKU 搜索"
            />
            <button type="submit" class="btn btn-primary btn-sm">搜索</button>
            <button
              v-if="localSku || localSkuDraft"
              type="button"
              class="btn btn-sm btn-ghost-solid"
              @click="clearLocalSkuSearch"
            >
              清空
            </button>
          </form>
        </label>
        <label class="field">
          <span>状态</span>
          <select v-model="statusFilter" aria-label="状态筛选">
            <option value="">全部状态</option>
            <option value="pending">待执行</option>
            <option value="fresh">正常</option>
            <option value="soon">即将过期</option>
            <option value="expired">过期</option>
            <option value="executed">已执行</option>
            <option value="unread">未读</option>
            <option value="read">已读</option>
            <option value="dismissed">已忽略</option>
          </select>
        </label>
        <DateRangePicker
          v-model:start="start"
          v-model:end="end"
          label="日期"
          :max="bjToday"
          calendar-tz="beijing"
          clearable
        />
        <button
          v-if="start || end"
          type="button"
          class="btn btn-sm btn-ghost-solid"
          @click="clearDateRange"
        >
          清空日期
        </button>
        <span class="filter-hint muted">
          {{ needsActionCount }} 条待处理 · 列表按优先级排序
          <template v-if="localSku"> · 已筛 SKU「{{ localSku }}」</template>
        </span>
        <button
          v-if="isSuperAdmin"
          type="button"
          class="btn btn-sm btn-ghost-solid btn-clear-all"
          :disabled="clearAllBusy || loading || needsActionCount === 0"
          title="将待执行、未读、失败可重试的消息全部标为已忽略"
          @click="onClearAllMessages"
        >
          {{ clearAllBusy ? '清空中…' : '一键清空待处理' }}
        </button>
      </div>
    </section>

    <p v-if="loading && items.length === 0" class="muted loading-hint fade-up">
      加载中…
    </p>

    <section class="panel fade-up fade-up-d2">
      <div class="msg-scroll">
      <ul class="msg-list">
        <li v-if="!loading && items.length === 0" class="empty muted">
          当前筛选下暂无消息
        </li>
        <li
          v-for="m in items"
          :key="m.id"
          class="msg-card"
          :class="[
            `st-${m.status}`,
            isCommand(m) ? 'kind-cmd' : 'kind-note',
            {
              actionable:
                m.status === 'pending' ||
                m.status === 'failed' ||
                m.status === 'unread',
              'is-expanded': isExpanded(m),
              'urg-expired': messageUrgency(m) === 'expired',
              'urg-soon': messageUrgency(m) === 'soon',
              'urg-fresh': messageUrgency(m) === 'fresh',
            },
          ]"
        >
          <div class="msg-rail" aria-hidden="true" />
          <div
            v-if="messageUrgency(m)"
            class="urg-badge"
            :class="`urg-badge-${messageUrgency(m)}`"
          >
            {{ urgencyLabel(messageUrgency(m)) }}
          </div>
          <div class="msg-main">
            <div
              class="msg-toggle"
              role="button"
              tabindex="0"
              :aria-expanded="isExpanded(m)"
              @click="toggleExpand(m)"
              @keydown.enter.prevent="toggleExpand(m)"
              @keydown.space.prevent="toggleExpand(m)"
            >
              <span class="chev" aria-hidden="true">{{
                isExpanded(m) ? '▼' : '▶'
              }}</span>
              <div class="msg-toggle-body">
                <div class="msg-top">
                  <span
                    class="type-pill"
                    :class="isCommand(m) ? 'type-cmd' : 'type-note'"
                  >
                    {{ typeLabel(m.msg_type) }}
                  </span>
                  <span class="cat-pill">{{ categoryLabel(m.category) }}</span>
                  <span
                    class="st-pill"
                    :class="[
                      `st-${m.status}`,
                      isPartialExecSuccess(m) && m.status === 'executed' ? 'st-partial' : '',
                    ]"
                  >
                    {{ messageStatusLabel(m) }}
                  </span>
                </div>
                <div
                  class="msg-time-block"
                  :class="
                    messageUrgency(m)
                      ? `msg-time-${messageUrgency(m)}`
                      : ''
                  "
                >
                  <time class="mono time-primary">{{
                    formatBeijingTime(m.created_at)
                  }}</time>
                  <span v-if="messageUrgency(m)" class="time-age">{{
                    urgencyAgeText(m)
                  }}</span>
                  <span v-else-if="isCommand(m) && m.status === 'pending'" class="time-age muted">
                    24 小时内
                  </span>
                </div>
                <h3>{{ m.title }}</h3>
                <p class="msg-summary muted">{{ msgSummary(m) }}</p>
                <div class="meta">
                  <span v-if="m.shop_id" class="meta-chip"
                    >店铺 {{ m.shop_id }}</span
                  >
                  <span v-if="m.local_sku" class="meta-chip mono sku-chip">
                    SKU {{ m.local_sku }}
                    <button
                      type="button"
                      class="btn-copy-sku"
                      title="复制本地 SKU"
                      @click="copySku(m.local_sku, $event)"
                    >
                      复制
                    </button>
                  </span>
                  <span
                    v-if="m.status === 'executed' && m.executed_at"
                    class="meta-chip muted"
                  >
                    执行于 {{ formatBeijingTime(m.executed_at) }}
                  </span>
                  <span
                    v-if="isAutoExecuted(m)"
                    class="meta-chip"
                    title="由自动调库存开关触发"
                  >
                    自动执行
                  </span>
                </div>
              </div>
            </div>

            <div v-if="isExpanded(m)" class="msg-detail">
              <p class="body">{{ m.body }}</p>

              <div
                v-if="m.status === 'failed' && execError(m)"
                class="banner-error exec-err"
                role="alert"
              >
                执行失败：{{ execError(m) }}
              </div>
              <div
                v-else-if="isPartialExecSuccess(m) && m.status === 'executed'"
                class="banner-warn exec-err"
                role="status"
              >
                部分成功：绝大多数链接已调整；未成功项请见明细或 Excel。
                <span v-if="execError(m)">失败原因：{{ execError(m) }}</span>
              </div>
              <div
                v-else-if="zeroPlan(m)?.warning"
                class="banner-warn exec-err"
                role="status"
              >
                部分链接已跳过：{{ zeroPlan(m)!.warning }}
              </div>

              <div v-if="pricingTarget(m)" class="verify-box">
                <div class="verify-title">改价目标（请到卖家中心核对）</div>
                <table class="verify-table">
                  <tbody>
                    <tr>
                      <th>卖家 SKU</th>
                      <td class="mono sku-cell">
                        <span>{{ pricingTarget(m)!.seller_sku || '—' }}</span>
                        <button
                          v-if="pricingTarget(m)!.seller_sku"
                          type="button"
                          class="btn-copy-sku"
                          @click="copySku(pricingTarget(m)!.seller_sku, $event)"
                        >
                          复制
                        </button>
                      </td>
                    </tr>
                    <tr>
                      <th>商品 ID</th>
                      <td class="mono">
                        {{ pricingTarget(m)!.product_id || '—' }}
                      </td>
                    </tr>
                    <tr>
                      <th>规格 ID</th>
                      <td class="mono">{{ pricingTarget(m)!.sku_id || '—' }}</td>
                    </tr>
                    <tr>
                      <th>零售价</th>
                      <td>
                        {{ fmtMoney(pricingTarget(m)!.current_price) }}
                        →
                        <strong>{{
                          fmtMoney(pricingTarget(m)!.new_price)
                        }}</strong>
                        <span class="muted">
                          （保本
                          {{ fmtMoney(pricingTarget(m)!.floor_price) }}）
                        </span>
                      </td>
                    </tr>
                    <tr v-if="pricingTarget(m)!.effective_promo != null">
                      <th>当前促销价</th>
                      <td>
                        <strong class="promo-price">
                          {{ fmtMoney(pricingTarget(m)!.effective_promo) }}
                        </strong>
                        <span class="muted"
                          >（前台成交以此为准，确认后将同步调整）</span
                        >
                      </td>
                    </tr>
                  </tbody>
                </table>
                <p
                  v-if="pricingTarget(m)!.promo_warning"
                  class="promo-warn"
                  role="status"
                >
                  {{ pricingTarget(m)!.promo_warning }}
                </p>
                <div
                  v-if="pricingTarget(m)!.promo_items.length"
                  class="promo-list"
                >
                  <div class="col-h keep">进行中促销</div>
                  <table class="verify-table">
                    <thead>
                      <tr>
                        <th>类型</th>
                        <th>活动</th>
                        <th>活动价/折扣</th>
                        <th>同步</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr
                        v-for="(it, i) in pricingTarget(m)!.promo_items"
                        :key="`p-${i}`"
                      >
                        <td>{{ it.activity_type || '—' }}</td>
                        <td>{{ it.title || '—' }}</td>
                        <td>
                          <template v-if="it.activity_price != null">
                            {{ fmtMoney(it.activity_price) }}
                          </template>
                          <template v-else-if="it.discount_pct != null">
                            {{ it.discount_pct }}%
                          </template>
                          <template v-else>—</template>
                        </td>
                        <td>{{ it.syncable ? '是' : '否' }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <div v-if="zeroPlan(m)" class="verify-box">
                <div class="verify-title">
                  跨店链接清单
                  <span class="muted"
                    >· Top{{ zeroPlan(m)!.keep_top_n }}
                    按链接日销(3天70%/7天30%)分配 · 真库存
                    {{ zeroPlan(m)!.avail
                    }}<template v-if="(zeroPlan(m)!.reserve || 0) > 0 || zeroPlan(m)!.allocatable != null"
                      > / 预留 {{ zeroPlan(m)!.reserve }} / 可分配
                      {{
                        zeroPlan(m)!.allocatable != null
                          ? zeroPlan(m)!.allocatable
                          : '—'
                      }}</template
                    ><template v-if="zeroPlan(m)!.all_zero">（预留耗尽·全调零）</template
                    ><template v-if="zeroPlan(m)!.days_left != null"
                      > · 可卖 {{ zeroPlan(m)!.days_left }} 天</template
                    ><template v-if="zeroPlan(m)!.v"
                      > · 日销 {{ zeroPlan(m)!.v.toFixed(2) }}</template
                    ><template v-if="zeroPlan(m)!.catalog_zero_count"
                      > · 含未出单
                      {{ zeroPlan(m)!.catalog_zero_count }} 条一并调零</template
                    ></span
                  >
                </div>
                <p
                  v-if="zeroPlan(m)!.listingError"
                  class="banner-error exec-err"
                  role="alert"
                >
                  清单生成失败：{{ zeroPlan(m)!.listingError }}
                </p>
                <p v-if="zeroPlan(m)!.skipped.length" class="muted small">
                  已跳过不可改库存商品
                  {{ zeroPlan(m)!.skipped.length }} 个（冻结/下架/删除等）：
                  <span
                    v-for="(s, i) in zeroPlan(m)!.skipped"
                    :key="`sk-${i}`"
                    class="mono"
                  >
                    {{ s.shop_id }}/{{ s.product_id
                    }}{{
                      i < zeroPlan(m)!.skipped.length - 1 ? '；' : ''
                    }}
                  </span>
                </p>
                <div class="verify-cols">
                  <div>
                    <div class="col-h keep">保留并分配</div>
                    <table
                      v-if="zeroPlan(m)!.kept.length"
                      class="verify-table"
                    >
                      <thead>
                        <tr>
                          <th>店铺</th>
                          <th>卖家SKU</th>
                          <th>商品ID</th>
                          <th>链接日销</th>
                          <th>占比</th>
                          <th>分配</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr
                          v-for="(r, i) in zeroPlan(m)!.kept"
                          :key="`k-${i}`"
                        >
                          <td class="mono">{{ r.shop_id || '—' }}</td>
                          <td class="mono sku-cell">
                            <span>{{ r.seller_sku || '—' }}</span>
                            <button
                              v-if="r.seller_sku"
                              type="button"
                              class="btn-copy-sku"
                              @click="copySku(r.seller_sku, $event)"
                            >
                              复制
                            </button>
                          </td>
                          <td class="mono">{{ r.product_id || '—' }}</td>
                          <td>{{ (r.v ?? 0).toFixed(2) }}</td>
                          <td>{{ r.share_pct ?? 0 }}%</td>
                          <td>{{ r.target_qty ?? 0 }}</td>
                        </tr>
                      </tbody>
                    </table>
                    <p v-else class="muted small">无</p>
                  </div>
                  <div>
                    <div class="col-h zero">将调零</div>
                    <table
                      v-if="zeroPlan(m)!.zeroed.length"
                      class="verify-table"
                    >
                      <thead>
                        <tr>
                          <th>店铺</th>
                          <th>卖家SKU</th>
                          <th>商品ID</th>
                          <th>链接日销</th>
                          <th>备注</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr
                          v-for="(r, i) in visibleZeroed(m)"
                          :key="`z-${i}`"
                        >
                          <td class="mono">{{ r.shop_id || '—' }}</td>
                          <td class="mono sku-cell">
                            <span>{{ r.seller_sku || '—' }}</span>
                            <button
                              v-if="r.seller_sku"
                              type="button"
                              class="btn-copy-sku"
                              @click="copySku(r.seller_sku, $event)"
                            >
                              复制
                            </button>
                          </td>
                          <td class="mono">{{ r.product_id || '—' }}</td>
                          <td>{{ (r.v ?? 0).toFixed(2) }}</td>
                          <td class="muted small">
                            {{
                              String(r.link_source || '') === 'catalog'
                                ? '未出单'
                                : '弱动销'
                            }}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                    <button
                      v-if="
                        zeroPlan(m)!.zeroed.length > ZERO_PREVIEW_N
                      "
                      type="button"
                      class="btn btn-sm btn-ghost-solid zero-more"
                      @click.stop="toggleZeroList(m)"
                    >
                      {{
                        isZeroListExpanded(m)
                          ? '收起调零列表'
                          : `显示全部调零 ${zeroPlan(m)!.zeroed.length} 条`
                      }}
                    </button>
                    <p v-else-if="!zeroPlan(m)!.zeroed.length" class="muted small">
                      无需调零
                    </p>
                  </div>
                </div>
              </div>
            </div>

            <div class="actions" @click.stop>
              <button
                v-if="m.local_sku"
                type="button"
                class="btn btn-sm btn-ghost-solid"
                @click="copySku(m.local_sku, $event)"
              >
                复制 SKU
              </button>
              <button
                v-if="canRefresh(m)"
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="refreshingId === m.id || actingId === m.id"
                @click="onRefresh(m)"
              >
                {{ refreshingId === m.id ? '更新中…' : '更新消息' }}
              </button>
              <button
                v-if="canMarkRead(m)"
                type="button"
                class="btn btn-sm btn-ghost-solid"
                @click="onRead(m)"
              >
                标为已读
              </button>
              <button
                v-if="canExecute(m)"
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="actingId === m.id || refreshingId === m.id"
                @click="onExecute(m)"
              >
                {{
                  actingId === m.id
                    ? adjustProgress?.messageId === m.id
                      ? `执行中 ${Math.round(adjustProgress.pct)}%`
                      : '执行中…'
                    : m.status === 'failed'
                      ? '重试执行'
                      : '确认执行'
                }}
              </button>
              <button
                v-if="canDismiss(m)"
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="actingId === m.id"
                @click="onDismiss(m)"
              >
                忽略
              </button>
              <span
                v-if="
                  !isSuperAdmin &&
                  isCommand(m) &&
                  (m.status === 'pending' || m.status === 'failed')
                "
                class="wait-hint"
              >
                待管理员确认执行
              </span>
            </div>
          </div>
        </li>
      </ul>
      </div>
      <Pagination
        v-model:page="page"
        v-model:page-size="pageSize"
        :total="total"
      />
    </section>
  </div>
</template>

<style src="./Messages.css"></style>
