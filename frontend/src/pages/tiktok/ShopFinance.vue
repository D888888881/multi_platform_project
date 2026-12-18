<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import DateRangePicker from '../../components/DateRangePicker.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  defaultDateRange,
  type FinanceOverviewExportRecord,
  type FinanceSettlementExportJob,
  type TikTokFinanceOverview,
  type TikTokFinancePaymentRow,
  type TikTokFinanceRefreshMode,
  type ShopItem,
} from '../../api/client'
import { toast } from '../../composables/toast'
import { useShop } from '../../stores/shop'
import { useAuth } from '../../stores/auth'
import {
  clampMexicoDateRange,
  formatMexicoDateFromUnix,
  mexicoMonthFirst,
  mexicoToday,
  validateSameMonthRange,
} from '../../time'

const router = useRouter()
const { shops, currentShopId, loadShops } = useShop()
const { canViewAllShops } = useAuth()

const range = defaultDateRange(7)
const start = ref(range.start)
const end = ref(range.end)
const shopId = ref('')
const shopSearch = ref('')
const shopPickerOpen = ref(false)
const mxToday = ref(mexicoToday())

const overview = ref<TikTokFinanceOverview | null>(null)
const payments = ref<TikTokFinancePaymentRow[]>([])
const payPage = ref(1)
const payPageSize = ref(20)
const payTotal = ref(0)
const payHasMore = ref(false)
const statusFilter = ref('')

const loadingOverview = ref(false)
const loadingPayments = ref(false)
const exporting = ref(false)
const exportingUnsettledShop = ref(false)
const refreshMode = ref<TikTokFinanceRefreshMode>('full')

const exportHistoryOpen = ref(false)
const exportHistoryLoading = ref(false)
const exportHistoryItems = ref<FinanceOverviewExportRecord[]>([])
const exportHistoryTotal = ref(0)
const exportHistoryPage = ref(1)
const exportHistoryPageSize = ref(20)
const exportHistoryRetainDays = ref(30)
const exportHistoryDownloading = ref<number | null>(null)

const settlementStart = ref(mexicoMonthFirst())
const settlementEnd = ref(mexicoToday())
const settlementJobs = ref<FinanceSettlementExportJob[]>([])
const loadingSettlementJobs = ref(false)
const exportingSettlement = ref(false)
const cancellingSettlement = ref(false)
const activeSettlementJob = ref<FinanceSettlementExportJob | null>(null)
let settlementPollTimer: ReturnType<typeof setInterval> | null = null

/** 完整刷新缓存，供快速刷新合并周期指标 */
const fullOverviewCache = ref<{
  key: string
  data: TikTokFinanceOverview
} | null>(null)

function overviewCacheKey() {
  return `${shopId.value}|${start.value}|${end.value}`
}

const PAYMENT_STATUS_OPTIONS = [
  { value: '', label: '全部' },
  { value: 'PAID', label: '已付款' },
  { value: 'PROCESSING', label: '处理中' },
  { value: 'FAILED', label: '失败' },
] as const

const currency = computed(() => overview.value?.currency || 'MXN')

function shopOptionLabel(s: ShopItem) {
  const name = s.name?.trim()
  if (!name || name.toLowerCase() === s.shop_id.toLowerCase()) return s.shop_id
  return `${s.shop_id} / ${name}`
}

const currentShopLabel = computed(() => {
  const s = shops.value.find((x) => x.shop_id === shopId.value)
  if (!s) return shopId.value || '—'
  return shopOptionLabel(s)
})

const filteredShops = computed(() => {
  const q = shopSearch.value.trim().toLowerCase()
  if (!q) return shops.value
  const selected = shops.value.find((x) => x.shop_id === shopId.value)
  const selectedLabel = selected ? shopOptionLabel(selected).toLowerCase() : ''
  if (shopPickerOpen.value && q === selectedLabel) {
    return shops.value
  }
  return shops.value.filter((s) => {
    const id = s.shop_id.toLowerCase()
    const name = (s.name || '').toLowerCase()
    return id.includes(q) || name.includes(q)
  })
})

function syncShopSearchFromId() {
  const s = shops.value.find((x) => x.shop_id === shopId.value)
  shopSearch.value = s ? shopOptionLabel(s) : shopId.value
}

function pickShop(id: string) {
  shopId.value = id
  syncShopSearchFromId()
  shopPickerOpen.value = false
}

function onShopSearchFocus() {
  shopPickerOpen.value = true
}

function onShopSearchBlur() {
  window.setTimeout(() => {
    shopPickerOpen.value = false
    syncShopSearchFromId()
  }, 160)
}

function onShopSearchKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter') {
    e.preventDefault()
    const first = filteredShops.value[0]
    if (first) pickShop(first.shop_id)
  } else if (e.key === 'Escape') {
    shopPickerOpen.value = false
    syncShopSearchFromId()
  }
}

const unsettledCountText = computed(() => {
  if (loadingOverview.value) return '…'
  const count = overview.value?.unsettled_transaction_count ?? 0
  return `${count} 笔`
})

function refreshMxToday() {
  mxToday.value = mexicoToday()
}

function clampRange() {
  refreshMxToday()
  const next = clampMexicoDateRange(start.value, end.value)
  start.value = next.start
  end.value = next.end
}

function fmtMoney(v: number | null | undefined, cur?: string) {
  const n = Number(v ?? 0)
  const c = cur || currency.value || 'MXN'
  const prefix = c === 'MXN' ? 'MX$' : c === 'USD' ? '$' : `${c} `
  return `${prefix}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function formatFetchedAt(iso: string) {
  try {
    return new Date(iso).toLocaleString('zh-CN', {
      timeZone: 'America/Mexico_City',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

function statusLabel(st: string) {
  const s = (st || '').toUpperCase()
  if (s === 'PAID') return '已付款'
  if (s === 'PROCESSING') return '处理中'
  if (s === 'FAILED') return '失败'
  return st || '—'
}

function statusClass(st: string) {
  const s = (st || '').toUpperCase()
  if (s === 'PAID') return 'pill pill-ok'
  if (s === 'PROCESSING') return 'pill pill-pending'
  if (s === 'FAILED') return 'pill pill-bad'
  return 'pill'
}

function maskBank(acct: string) {
  const s = (acct || '').trim()
  if (!s) return '—'
  if (s.includes('*')) return s
  if (s.length <= 4) return s
  return '*'.repeat(Math.max(4, s.length - 4)) + s.slice(-4)
}

function mergeQuickOverview(
  quick: TikTokFinanceOverview,
  cached: TikTokFinanceOverview,
): TikTokFinanceOverview {
  return {
    ...cached,
    currency: quick.currency || cached.currency,
    fetched_at: quick.fetched_at,
    period_fetched_at: cached.fetched_at,
    refresh_mode: 'quick',
    partial: true,
    processing: quick.processing,
    unsettled: quick.unsettled,
    unsettled_revenue: quick.unsettled_revenue,
    processing_payment_count: quick.processing_payment_count,
    unsettled_transaction_count: quick.unsettled_transaction_count,
    warnings: [...(cached.warnings || []), ...(quick.warnings || [])],
    notes: quick.notes || cached.notes,
  }
}

async function loadOverview(mode: TikTokFinanceRefreshMode = 'full') {
  if (!shopId.value) return
  clampRange()
  loadingOverview.value = true
  refreshMode.value = mode
  try {
    const data = await api.tiktokFinanceOverview({
      shop_id: shopId.value,
      start: start.value,
      end: end.value,
      mode,
    })
    const key = overviewCacheKey()
    if (mode === 'full' || !data.partial) {
      overview.value = { ...data, period_fetched_at: data.fetched_at }
      fullOverviewCache.value = { key, data: overview.value }
      return
    }
    const cached =
      fullOverviewCache.value?.key === key ? fullOverviewCache.value.data : null
    if (!cached) {
      await loadOverview('full')
      return
    }
    overview.value = mergeQuickOverview(data, cached)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载财务概览失败')
    if (mode === 'full') overview.value = null
  } finally {
    loadingOverview.value = false
  }
}

async function loadPayments() {
  if (!shopId.value) return
  clampRange()
  loadingPayments.value = true
  try {
    const data = await api.tiktokFinancePayments({
      shop_id: shopId.value,
      start: start.value,
      end: end.value,
      payment_status: statusFilter.value || undefined,
      page: payPage.value,
      page_size: payPageSize.value,
    })
    payments.value = data.items
    payTotal.value = data.total
    payHasMore.value = !!data.has_more
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载付款历史失败')
    payments.value = []
  } finally {
    loadingPayments.value = false
  }
}

async function reloadQuick() {
  await loadOverview('quick')
  if (payPage.value === 1) await loadPayments()
}

async function reloadFull() {
  await Promise.all([loadOverview('full'), loadPayments()])
}

function goUnsettledDetail() {
  if (!shopId.value) return
  router.push({
    name: 'tiktok-finance-unsettled-detail',
    params: { shopId: shopId.value },
  })
}

async function exportShopUnsettled() {
  if (!shopId.value) return
  exportingUnsettledShop.value = true
  try {
    const { blob } = await api.tiktokFinanceUnsettledExport({ shop_id: shopId.value })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `unsettled_${shopId.value}.xlsx`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    toast.ok('未结算明细已导出，可在导出历史二次下载')
    if (exportHistoryOpen.value) void loadExportHistory()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导出未结算失败')
  } finally {
    exportingUnsettledShop.value = false
  }
}

function settlementJobStatusLabel(st: string) {
  const s = (st || '').toLowerCase()
  if (s === 'queued') return '排队中'
  if (s === 'running') return '导出中'
  if (s === 'succeeded') return '成功'
  if (s === 'failed') return '失败'
  if (s === 'cancelled') return '已取消'
  return st || '—'
}

function settlementJobStatusClass(st: string) {
  const s = (st || '').toLowerCase()
  if (s === 'succeeded') return 'pill pill-ok'
  if (s === 'running' || s === 'queued') return 'pill pill-pending'
  if (s === 'failed') return 'pill pill-bad'
  return 'pill'
}

function settlementScopeLabel(job: FinanceSettlementExportJob) {
  if (job.is_all_shops) return `全店 (${job.total_shops})`
  return job.shop_id || '—'
}

function formatJobTime(iso: string | null | undefined) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString('zh-CN', {
      timeZone: 'America/Mexico_City',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

function clampSettlementRange() {
  refreshMxToday()
  const next = clampMexicoDateRange(settlementStart.value, settlementEnd.value)
  settlementStart.value = next.start
  settlementEnd.value = next.end
  if (settlementStart.value.slice(0, 7) !== settlementEnd.value.slice(0, 7)) {
    settlementEnd.value = settlementStart.value
  }
}

async function loadSettlementJobs() {
  loadingSettlementJobs.value = true
  try {
    const data = await api.tiktokFinanceSettlementJobs({
      shop_id: shopId.value || undefined,
      page: 1,
      page_size: 30,
    })
    settlementJobs.value = data.items
  } catch {
    // 列表失败不阻断主页面
  } finally {
    loadingSettlementJobs.value = false
  }
}

function applySettlementJobFinishedNotice(job: FinanceSettlementExportJob | null) {
  if (!job) return
  if (job.status === 'cancelled') {
    toast.warn('结算单导出已取消')
  } else if (job.status === 'failed') {
    toast.err(job.error || '结算单导出失败')
  }
}

async function pollSettlementActiveJob() {
  try {
    const tracked = activeSettlementJob.value
    const { job } = await api.tiktokFinanceSettlementJobActive()
    if (job?.is_active) {
      activeSettlementJob.value = job
      return
    }

    stopSettlementPoll()

    let finalJob: FinanceSettlementExportJob | null = job
    if (!finalJob?.status && tracked?.id) {
      try {
        const detail = await api.tiktokFinanceSettlementJobDetail(tracked.id)
        finalJob = detail.job
      } catch {
        finalJob = job
      }
    }

    activeSettlementJob.value = finalJob
    applySettlementJobFinishedNotice(finalJob)
    await loadSettlementJobs()
  } catch {
    // ignore
  }
}

async function cancelSettlementJob(job: FinanceSettlementExportJob) {
  if (job.status !== 'queued' && job.status !== 'running') return
  cancellingSettlement.value = true
  try {
    const data = await api.tiktokFinanceSettlementJobCancel(job.id)
    if (activeSettlementJob.value?.id === job.id) {
      activeSettlementJob.value = data.job
    }
    if (!data.job.is_active) {
      stopSettlementPoll()
      toast.warn('结算单导出已取消')
    } else {
      toast.warn('已请求取消，等待当前步骤结束…')
    }
    await loadSettlementJobs()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '取消失败')
  } finally {
    cancellingSettlement.value = false
  }
}

async function cancelActiveSettlementJob() {
  const job = activeSettlementJob.value
  if (!job?.is_active) return
  await cancelSettlementJob(job)
}

function startSettlementPoll() {
  stopSettlementPoll()
  void pollSettlementActiveJob()
  settlementPollTimer = setInterval(() => {
    void pollSettlementActiveJob()
  }, 3000)
}

function stopSettlementPoll() {
  if (settlementPollTimer) {
    clearInterval(settlementPollTimer)
    settlementPollTimer = null
  }
}

async function exportSettlement(forceRefresh = false) {
  clampSettlementRange()
  const rangeErr = validateSameMonthRange(settlementStart.value, settlementEnd.value)
  if (rangeErr) {
    toast.err(rangeErr)
    return
  }
  exportingSettlement.value = true
  try {
    const data = await api.tiktokFinanceSettlementJobsCreate({
      settle_start: settlementStart.value,
      settle_end: settlementEnd.value,
      all_shops: canViewAllShops.value,
      shop_id: canViewAllShops.value ? undefined : shopId.value,
      force_refresh: forceRefresh,
    })
    if (data.reused) {
      toast.ok(`已复用已有导出（任务 #${data.job_id}）`)
    } else if (data.async) {
      toast.ok('导出任务已提交，请稍候…')
      activeSettlementJob.value = data.job
      startSettlementPoll()
    }
    await loadSettlementJobs()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '结算单导出失败')
  } finally {
    exportingSettlement.value = false
  }
}

function goSettlementDetail(job: FinanceSettlementExportJob) {
  router.push({
    name: 'tiktok-finance-settlement-detail',
    params: { jobId: String(job.id) },
  })
}

async function downloadSettlementJob(job: FinanceSettlementExportJob) {
  if (job.status !== 'succeeded') return
  try {
    const { blob, filename } = await api.tiktokFinanceSettlementJobDownload(job.id)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '下载失败')
  }
}

const settlementJobActive = computed(() => {
  const s = activeSettlementJob.value?.status
  return s === 'queued' || s === 'running'
})

function fmtExportAt(iso: string | null | undefined) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function fmtFileSize(n: number) {
  if (!n || n < 0) return '—'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

async function loadExportHistory() {
  exportHistoryLoading.value = true
  try {
    const data = await api.tiktokFinanceExportHistory({
      page: exportHistoryPage.value,
      page_size: exportHistoryPageSize.value,
    })
    exportHistoryItems.value = data.items || []
    exportHistoryTotal.value = data.total || 0
    exportHistoryRetainDays.value = data.retain_days || 30
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载导出历史失败')
    exportHistoryItems.value = []
    exportHistoryTotal.value = 0
  } finally {
    exportHistoryLoading.value = false
  }
}

async function openExportHistory() {
  exportHistoryOpen.value = true
  exportHistoryPage.value = 1
  await loadExportHistory()
}

async function downloadExportHistory(row: FinanceOverviewExportRecord) {
  exportHistoryDownloading.value = row.id
  try {
    const { blob, filename } = await api.tiktokFinanceExportHistoryDownload(row.id)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename || row.filename || `finance_export_${row.id}.xlsx`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    toast.ok('已开始下载')
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '下载失败')
  } finally {
    exportHistoryDownloading.value = null
  }
}

async function exportExcel() {
  if (!shopId.value) return
  clampRange()
  exporting.value = true
  try {
    const { blob, warnings, workers, shopCount } = await api.tiktokFinanceExport({
      start: start.value,
      end: end.value,
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `finance_all_shops_${start.value}_${end.value}.xlsx`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    const parts: string[] = []
    if (workers && shopCount) {
      parts.push(`并发 ${workers} / ${shopCount} 店（50%）`)
    }
    if (warnings) parts.push(warnings)
    if (parts.length) toast.warn(parts.join(' · '))
    else toast.ok('已导出 Excel，可在导出历史二次下载')
    if (exportHistoryOpen.value) void loadExportHistory()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导出失败')
  } finally {
    exporting.value = false
  }
}

const periodMetricsCached = computed(
  () => overview.value?.partial === true && !!overview.value?.period_fetched_at,
)

watch(currentShopId, (id) => {
  if (id && !canViewAllShops.value) shopId.value = id
})

watch(shopId, (id, prev) => {
  if (id !== prev && !shopPickerOpen.value) syncShopSearchFromId()
})

watch([shopId, start, end], () => {
  payPage.value = 1
  fullOverviewCache.value = null
  void reloadFull()
})

watch(statusFilter, () => {
  payPage.value = 1
  void loadPayments()
})

watch(payPage, () => {
  void loadPayments()
})

watch(shopId, () => {
  void loadSettlementJobs()
})

watch([exportHistoryPage, exportHistoryPageSize], () => {
  if (exportHistoryOpen.value) void loadExportHistory()
})

onMounted(async () => {
  await loadShops()
  shopId.value = currentShopId.value || shops.value[0]?.shop_id || ''
  syncShopSearchFromId()
  clampSettlementRange()
  await Promise.all([reloadFull(), loadSettlementJobs(), pollSettlementActiveJob()])
  if (activeSettlementJob.value?.is_active) startSettlementPoll()
})

onUnmounted(() => {
  stopSettlementPoll()
})
</script>

<template>
  <div class="finance-page">
    <header
      class="finance-hero hero-dark accent-green fade-up"
      :class="{ 'shop-picker-open': shopPickerOpen }"
    >
      <div class="finance-hero-main">
        <p class="eyebrow">TikTok · Finance</p>
        <h1 class="section-title">店铺财务</h1>
        <p class="section-desc">
          数据来自 TikTok Shop Open API（结算单 / 付款 / 未结算交易），均为可复现口径。
          快速刷新仅更新未结算与处理中（约 2～3 次 API）；完整刷新会翻页拉取周期内全部结算单与付款。
          卖家中心「净收益 / 未结算」含未公开调整或不同快照时间，通常无法 100% 一致。
        </p>
        <div class="finance-toolbar">
          <label v-if="canViewAllShops" class="shop-picker-label">
            店铺
            <div class="shop-combo">
              <input
                v-model="shopSearch"
                type="search"
                class="shop-combo-input"
                placeholder="输入店铺 ID 或名称"
                autocomplete="off"
                aria-autocomplete="list"
                :aria-expanded="shopPickerOpen"
                :disabled="loadingOverview || loadingPayments"
                @focus="onShopSearchFocus"
                @blur="onShopSearchBlur"
                @keydown="onShopSearchKeydown"
              />
              <ul
                v-if="shopPickerOpen && !(loadingOverview || loadingPayments)"
                class="shop-combo-list"
                role="listbox"
              >
                <li
                  v-if="filteredShops.length === 0"
                  class="shop-combo-empty muted"
                  role="option"
                >
                  无匹配店铺
                </li>
                <li
                  v-for="s in filteredShops"
                  :key="s.shop_id"
                  role="option"
                  :class="{ active: s.shop_id === shopId }"
                  :aria-selected="s.shop_id === shopId"
                  @mousedown.prevent="pickShop(s.shop_id)"
                >
                  {{ shopOptionLabel(s) }}
                </li>
              </ul>
            </div>
          </label>
          <p v-else-if="shopId" class="shop-fixed-label muted">
            当前店铺 {{ currentShopLabel }}
          </p>
          <DateRangePicker
            v-model:start="start"
            v-model:end="end"
            :max-date="mxToday"
            :disabled="loadingOverview || loadingPayments"
          />
          <button
            type="button"
            class="btn btn-primary"
            :disabled="loadingOverview || loadingPayments || !shopId"
            @click="reloadQuick"
          >
            {{ loadingOverview && refreshMode === 'quick' ? '快速刷新中…' : '快速刷新' }}
          </button>
          <button
            type="button"
            class="btn btn-secondary"
            :disabled="loadingOverview || loadingPayments || !shopId"
            @click="reloadFull"
          >
            {{
              loadingOverview && refreshMode === 'full'
                ? '完整刷新中…'
                : loadingPayments && refreshMode === 'full'
                  ? '完整刷新中…'
                  : '完整刷新'
            }}
          </button>
          <button
            type="button"
            class="btn btn-secondary"
            :disabled="exporting || loadingOverview || loadingPayments"
            @click="exportExcel"
          >
            {{ exporting ? '导出中…' : '导出 Excel' }}
          </button>
          <button
            type="button"
            class="btn btn-ghost"
            title="近一个月内的汇总/未结算导出，可二次下载"
            @click="openExportHistory"
          >
            导出历史
          </button>
        </div>
      </div>
    </header>

    <div v-if="settlementJobActive && activeSettlementJob" class="banner-warn settlement-active-banner">
      <span>
        结算单导出进行中：{{
          activeSettlementJob.message || settlementJobStatusLabel(activeSettlementJob.status)
        }}
        <template v-if="activeSettlementJob.progress_pct">
          （{{ activeSettlementJob.progress_pct }}%）
        </template>
        <template v-if="activeSettlementJob.current_shop_id">
          · 当前 {{ activeSettlementJob.current_shop_id }}
        </template>
      </span>
      <button
        type="button"
        class="btn btn-secondary btn-sm"
        :disabled="cancellingSettlement || activeSettlementJob.cancel_requested"
        @click="cancelActiveSettlementJob"
      >
        {{
          cancellingSettlement || activeSettlementJob.cancel_requested
            ? '取消中…'
            : '取消拉取'
        }}
      </button>
    </div>
    <p v-for="(w, i) in overview?.warnings || []" :key="i" class="banner-warn">{{ w }}</p>

    <section class="kpi-grid kpi-grid-top">
      <div class="kpi-card">
        <p class="kpi-label">已回款</p>
        <p class="kpi-value paid">
          {{ loadingOverview ? '…' : fmtMoney(overview?.paid_out) }}
        </p>
        <p class="kpi-hint muted">周期内实际打款全额（与付款历史一致）</p>
        <p v-if="periodMetricsCached && overview?.period_fetched_at" class="kpi-sub muted">
          完整刷新于 {{ formatFetchedAt(overview.period_fetched_at) }}
        </p>
      </div>
      <div class="kpi-card">
        <p class="kpi-label">正在处理</p>
        <p class="kpi-value pending">
          {{ loadingOverview ? '…' : fmtMoney(overview?.processing) }}
        </p>
        <p class="kpi-hint muted">处理中付款合计</p>
      </div>
      <div class="kpi-card">
        <p class="kpi-label">未结算</p>
        <p class="kpi-value unsettled">
          {{ loadingOverview ? '…' : fmtMoney(overview?.unsettled) }}
        </p>
        <p class="kpi-hint muted">
          Open API 实时快照
          <template v-if="overview?.unsettled_transaction_count != null">
            · {{ overview.unsettled_transaction_count }} 笔
          </template>
        </p>
        <p v-if="overview?.fetched_at && !loadingOverview" class="kpi-sub muted">
          {{ overview.partial ? '快速' : '完整' }}刷新
          {{ formatFetchedAt(overview.fetched_at) }}
        </p>
      </div>
      <div class="kpi-card">
        <p class="kpi-label">待打款结算单</p>
        <p class="kpi-value pending-pay">
          {{ loadingOverview ? '…' : fmtMoney(overview?.net_earnings) }}
        </p>
        <p class="kpi-hint muted">周期内待打款结算单（settlement 口径）</p>
        <p v-if="periodMetricsCached && overview?.period_fetched_at" class="kpi-sub muted">
          完整刷新于 {{ formatFetchedAt(overview.period_fetched_at) }}
        </p>
        <p
          v-if="overview?.net_earnings_revenue != null && !loadingOverview"
          class="kpi-sub muted"
        >
          收入口径参考 {{ fmtMoney(overview.net_earnings_revenue) }}
        </p>
      </div>
    </section>

    <div class="finance-body">
      <div class="finance-left">
        <section class="panel payment-panel">
      <div class="panel-head">
        <div>
          <h2>付款历史</h2>
          <p class="muted small panel-sub">
            导出 Excel：全店未结算金额汇总 + 上方日期范围内全店付款历史
          </p>
        </div>
        <div class="status-tabs">
          <button
            v-for="opt in PAYMENT_STATUS_OPTIONS"
            :key="opt.value || 'all'"
            type="button"
            class="tab-btn"
            :class="{ active: statusFilter === opt.value }"
            @click="statusFilter = opt.value"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>付款 ID</th>
              <th class="num">金额</th>
              <th>收款账户</th>
              <th>状态</th>
              <th>已发起发款</th>
              <th>处理中</th>
              <th>银行已确认</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loadingPayments && !payments.length">
              <td colspan="7" class="empty">加载中…</td>
            </tr>
            <tr v-else-if="!payments.length">
              <td colspan="7" class="empty">暂无付款记录</td>
            </tr>
            <tr v-for="row in payments" :key="row.payment_id">
              <td class="mono">{{ row.payment_id || '—' }}</td>
              <td class="num strong">{{ fmtMoney(row.amount, row.currency) }}</td>
              <td class="mono">{{ maskBank(row.bank_account) }}</td>
              <td>
                <span :class="statusClass(row.status)">{{ statusLabel(row.status) }}</span>
              </td>
              <td>{{ formatMexicoDateFromUnix(row.create_time) }}</td>
              <td>
                {{
                  row.status === 'PROCESSING' || row.status === 'PAID'
                    ? formatMexicoDateFromUnix(row.create_time)
                    : '—'
                }}
              </td>
              <td>
                {{
                  row.status === 'PAID'
                    ? formatMexicoDateFromUnix(row.paid_time || row.create_time)
                    : '—'
                }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <Pagination
        v-model:page="payPage"
        v-model:page-size="payPageSize"
        :total="payTotal"
        :disabled="loadingPayments"
      />
      <p v-if="payHasMore" class="muted small more-hint">可能还有更多记录，请翻页查看</p>
        </section>

        <section class="panel unsettled-panel">
      <div class="panel-head">
        <div>
          <h2>未结算详情</h2>
          <p class="muted small panel-sub">
            跟随上方所选店铺，与快速/完整刷新同步更新
          </p>
        </div>
      </div>

      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>店铺</th>
              <th>未结算订单</th>
              <th class="actions-col">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loadingOverview && !overview">
              <td colspan="3" class="empty">加载中…</td>
            </tr>
            <tr v-else-if="!shopId">
              <td colspan="3" class="empty">请选择店铺</td>
            </tr>
            <tr v-else>
              <td>{{ currentShopLabel }}</td>
              <td>{{ unsettledCountText }}</td>
              <td class="actions-col">
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  :disabled="exportingUnsettledShop || loadingOverview"
                  @click="exportShopUnsettled"
                >
                  {{ exportingUnsettledShop ? '导出中…' : '导出 Excel' }}
                </button>
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  :disabled="loadingOverview"
                  @click="goUnsettledDetail"
                >
                  查看详情
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
        </section>
      </div>

      <section class="panel settlement-panel">
        <div class="panel-head settlement-head">
          <div>
            <h2>结算单</h2>
            <p class="muted small panel-sub">按订单导出 · 同月区间</p>
          </div>
        </div>
        <div class="settlement-tools">
          <DateRangePicker
            v-model:start="settlementStart"
            v-model:end="settlementEnd"
            :max-date="mxToday"
            :disabled="exportingSettlement || settlementJobActive"
            same-month-only
            compact
            label="结算时间"
          />
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="exportingSettlement || settlementJobActive || !shopId"
            @click="exportSettlement(false)"
          >
            {{ exportingSettlement ? '提交中…' : settlementJobActive ? '导出中…' : '批量导出' }}
          </button>
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            title="忽略已有缓存，重新从 TikTok 拉取"
            :disabled="exportingSettlement || settlementJobActive || !shopId"
            @click="exportSettlement(true)"
          >
            强制重拉
          </button>
          <button
            v-if="settlementJobActive"
            type="button"
            class="btn btn-secondary btn-sm"
            :disabled="cancellingSettlement || activeSettlementJob?.cancel_requested"
            @click="cancelActiveSettlementJob"
          >
            {{
              cancellingSettlement || activeSettlementJob?.cancel_requested
                ? '取消中…'
                : '取消拉取'
            }}
          </button>
        </div>
        <div class="settlement-records">
          <table class="data-table compact-table">
            <thead>
              <tr>
                <th>区间</th>
                <th>状态</th>
                <th class="actions-col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="loadingSettlementJobs && !settlementJobs.length">
                <td colspan="3" class="empty">加载中…</td>
              </tr>
              <tr v-else-if="!settlementJobs.length">
                <td colspan="3" class="empty">近一个月暂无结算单导出记录</td>
              </tr>
              <tr v-for="job in settlementJobs" :key="job.id">
                <td class="cell-range">
                  <span class="range-line">{{ job.settle_start }}~{{ job.settle_end }}</span>
                  <span class="muted tiny">{{ settlementScopeLabel(job) }}</span>
                </td>
                <td>
                  <span :class="settlementJobStatusClass(job.status)">
                    {{ settlementJobStatusLabel(job.status) }}
                  </span>
                  <span v-if="job.reused" class="muted tiny reuse-tag">复用</span>
                </td>
                <td class="actions-col">
                  <button
                    v-if="job.status === 'queued' || job.status === 'running'"
                    type="button"
                    class="btn btn-secondary btn-xs"
                    :disabled="cancellingSettlement || job.cancel_requested"
                    @click="cancelSettlementJob(job)"
                  >
                    {{ job.cancel_requested ? '取消中…' : '取消' }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-primary btn-xs"
                    @click="goSettlementDetail(job)"
                  >
                    详情
                  </button>
                  <button
                    v-if="job.status === 'succeeded'"
                    type="button"
                    class="btn btn-secondary btn-xs"
                    @click="downloadSettlementJob(job)"
                  >
                    下载
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <div
      v-if="exportHistoryOpen"
      class="modal-mask"
      @click.self="exportHistoryOpen = false"
    >
      <div class="modal export-history-modal" role="dialog" aria-modal="true">
        <header class="modal-head">
          <div>
            <h3>导出历史</h3>
            <p class="muted small">
              保留近 {{ exportHistoryRetainDays }} 天 · 含全店汇总与未结算明细
            </p>
          </div>
          <button
            type="button"
            class="btn btn-sm btn-ghost"
            @click="exportHistoryOpen = false"
          >
            关闭
          </button>
        </header>
        <div class="modal-body">
          <p v-if="exportHistoryLoading" class="muted">加载中…</p>
          <table v-else class="data-table compact-table">
            <thead>
              <tr>
                <th>时间</th>
                <th>类型</th>
                <th>区间 / 店铺</th>
                <th>文件</th>
                <th>操作人</th>
                <th class="actions-col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!exportHistoryItems.length">
                <td colspan="6" class="empty">近一个月暂无导出记录</td>
              </tr>
              <tr v-for="row in exportHistoryItems" :key="row.id">
                <td class="mono tiny">{{ fmtExportAt(row.created_at) }}</td>
                <td>{{ row.kind_label || row.kind }}</td>
                <td>
                  <div v-if="row.start && row.end" class="range-line">
                    {{ row.start }} ~ {{ row.end }}
                  </div>
                  <div v-if="row.shop_id" class="muted tiny">{{ row.shop_id }}</div>
                  <div v-else-if="row.shop_count" class="muted tiny">
                    {{ row.shop_count }} 店
                  </div>
                </td>
                <td>
                  <div class="file-name" :title="row.filename">{{ row.filename || '—' }}</div>
                  <div class="muted tiny">{{ fmtFileSize(row.file_size) }}</div>
                </td>
                <td class="muted tiny">{{ row.created_by || '—' }}</td>
                <td class="actions-col">
                  <button
                    type="button"
                    class="btn btn-primary btn-xs"
                    :disabled="exportHistoryDownloading === row.id"
                    @click="downloadExportHistory(row)"
                  >
                    {{
                      exportHistoryDownloading === row.id ? '下载中…' : '下载'
                    }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <Pagination
            v-if="exportHistoryTotal > exportHistoryPageSize"
            v-model:page="exportHistoryPage"
            v-model:page-size="exportHistoryPageSize"
            :total="exportHistoryTotal"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.finance-page {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
}

.finance-hero {
  display: block;
  align-items: stretch;
  margin-bottom: 16px;
  overflow: visible !important;
}

.finance-hero.shop-picker-open {
  z-index: 120;
}

.finance-hero-main {
  position: relative;
  z-index: 1;
  width: 100%;
}

.section-title {
  margin: 0 0 6px;
  font-size: 22px;
  font-weight: 600;
}

.section-desc {
  margin: 0;
  font-size: 14px;
  line-height: 1.55;
  max-width: 56em;
}

.finance-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
  position: relative;
  z-index: 2;
}

.finance-toolbar label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.88);
  font-weight: 500;
}

.shop-picker-label {
  min-width: 220px;
}

.shop-combo {
  position: relative;
  z-index: 5;
}

.shop-combo-input {
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.28);
  background: #fff;
  color: #1d1d1f;
  min-width: 220px;
  max-width: 280px;
  font-size: 13px;
  font-weight: 500;
}

.shop-combo-input:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.shop-combo-list {
  position: absolute;
  z-index: 300;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  margin: 0;
  padding: 4px 0;
  list-style: none;
  max-height: 240px;
  overflow: auto;
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 10px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.18);
}

.shop-combo-list li {
  padding: 8px 12px;
  font-size: 13px;
  color: #1d1d1f;
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.shop-combo-list li:hover,
.shop-combo-list li.active {
  background: rgba(0, 113, 227, 0.1);
}

.shop-combo-empty {
  cursor: default;
  font-size: 12px;
}

.shop-combo-empty:hover {
  background: transparent;
}

.shop-fixed-label {
  margin: 0;
  align-self: flex-end;
  font-size: 13px;
  padding-bottom: 6px;
}

.finance-toolbar :deep(.btn-secondary) {
  background: rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  border: 1px solid rgba(255, 255, 255, 0.2);
}

.finance-toolbar :deep(.btn-secondary:disabled) {
  opacity: 0.45;
}

.finance-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
  align-items: stretch;
  min-height: 680px;
}

.finance-left {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  min-height: 0;
  height: 100%;
}

.payment-panel {
  flex: 1 1 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.payment-panel .table-wrap {
  flex: 1 1 auto;
  min-height: 400px;
  overflow: auto;
}

.payment-panel .pager {
  flex-shrink: 0;
  margin-top: 10px;
}

.unsettled-panel {
  flex: 0 0 auto;
}

.settlement-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  overflow: hidden;
}

.settlement-head {
  margin-bottom: 8px;
}

.settlement-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: flex-end;
  margin-bottom: 10px;
}

.settlement-records {
  flex: 1 1 auto;
  min-height: 400px;
  overflow: auto;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 10px;
}

.compact-table th,
.compact-table td {
  padding: 6px 8px;
  font-size: 12px;
}

.cell-range {
  line-height: 1.35;
}

.range-line {
  display: block;
  white-space: nowrap;
}

.tiny {
  font-size: 10px;
}

.reuse-tag {
  margin-left: 4px;
}

.btn-xs {
  padding: 3px 8px;
  font-size: 11px;
}

.btn-xs + .btn-xs {
  margin-left: 6px;
}

.pending-pay {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: #9a6200;
}

@media (max-width: 1100px) {
  .finance-body {
    grid-template-columns: 1fr;
    min-height: 0;
  }

  .finance-left {
    min-height: 580px;
  }

  .settlement-panel {
    min-height: 540px;
  }

  .payment-panel .table-wrap {
    min-height: 320px;
  }

  .settlement-records {
    min-height: 320px;
  }
}

.muted {
  color: #86868b;
  font-size: 13px;
}
.banner-err {
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  margin-bottom: 12px;
  background: #fff2f2;
  border: 1px solid rgba(255, 59, 48, 0.35);
  color: #a01000;
}
.banner-warn {
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  margin-bottom: 12px;
  background: #fff8eb;
  border: 1px solid rgba(255, 159, 10, 0.35);
  color: #7a5a00;
}

.settlement-active-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.kpi-grid {
  display: grid;
  gap: 12px;
  margin-bottom: 16px;
  position: relative;
  z-index: 0;
}

.kpi-grid-top {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

@media (max-width: 1200px) {
  .kpi-grid-top {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .kpi-grid-top {
    grid-template-columns: 1fr;
  }
}
.kpi-card {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  padding: 14px 16px;
}
.kpi-label {
  margin: 0 0 6px;
  font-size: 12px;
  color: #86868b;
}
.kpi-value {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
}
.kpi-value.paid {
  color: #0a7a32;
}
.kpi-value.pending {
  color: #9a6200;
}
.kpi-value.unsettled {
  color: #0058b0;
}
.kpi-hint {
  margin: 6px 0 0;
  font-size: 11px;
}
.kpi-sub {
  margin: 4px 0 0;
  font-size: 10px;
  line-height: 1.35;
}
.panel {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  padding: 16px;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.panel-head h2 {
  margin: 0;
  font-size: 16px;
}
.status-tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.tab-btn {
  border: 1px solid rgba(0, 0, 0, 0.1);
  background: #fafafa;
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 12px;
  cursor: pointer;
}
.tab-btn.active {
  background: #0071e3;
  border-color: #0071e3;
  color: #fff;
}
.table-wrap {
  overflow: auto;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 10px;
}
.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.data-table th,
.data-table td {
  padding: 10px 12px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
  text-align: left;
  vertical-align: top;
}
.data-table th {
  background: #fafafa;
  color: #86868b;
  font-weight: 600;
}
.data-table th.num,
.data-table td.num {
  text-align: right;
}
.data-table td.strong {
  font-weight: 600;
}
.empty {
  text-align: center;
  color: #86868b;
  padding: 24px !important;
}
.mono {
  font-family: ui-monospace, monospace;
  font-size: 11px;
  word-break: break-all;
}
.pill {
  display: inline-block;
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.06);
}
.pill-ok {
  background: rgba(52, 199, 89, 0.15);
  color: #0a7a32;
}
.pill-pending {
  background: rgba(255, 159, 10, 0.15);
  color: #9a6200;
}
.pill-bad {
  background: rgba(255, 59, 48, 0.12);
  color: #a01000;
}
.btn {
  padding: 8px 16px;
  border-radius: 10px;
  border: none;
  cursor: pointer;
  font-size: 13px;
}
.btn-primary {
  background: #0071e3;
  color: #fff;
}
.btn-primary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.btn-secondary {
  background: #f5f5f7;
  color: #1d1d1f;
  border: 1px solid rgba(0, 0, 0, 0.12);
}
.btn-secondary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.more-hint {
  margin: 8px 0 0;
}
.small {
  font-size: 11px;
}
.panel-sub {
  margin: 4px 0 0;
}
.actions-col {
  white-space: nowrap;
}
.actions-col .btn-sm + .btn-sm {
  margin-left: 8px;
}
.btn-sm {
  padding: 5px 10px;
  font-size: 12px;
}
.text-err {
  color: #a01000;
  font-size: 12px;
}
.btn-ghost {
  background: transparent;
  color: #1d1d1f;
  border: 1px solid rgba(0, 0, 0, 0.12);
}
.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 200;
  background: rgba(28, 25, 23, 0.42);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}
.modal {
  width: min(920px, 96vw);
  max-height: min(84vh, 720px);
  background: #fff;
  border-radius: 16px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.16);
}
.modal-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 14px 16px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
}
.modal-head h3 {
  margin: 0;
  font-size: 16px;
}
.modal-body {
  padding: 12px 16px 16px;
  overflow: auto;
}
.export-history-modal .file-name {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.tiny {
  font-size: 11px;
}
</style>
