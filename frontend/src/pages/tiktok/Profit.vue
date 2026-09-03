<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import Pagination from '../../components/Pagination.vue'
import MexicoClock from '../../components/MexicoClock.vue'
import {
  api,
  ApiRequestError,
  defaultDateRange,
  type ProfitComputeRun,
  type ProfitFormulaConfig,
  type ProfitFormulaField,
  type ProfitJob,
  type ProfitOrderRow,
  type ProfitSummary,
} from '../../api/client'
import { useShop } from '../../stores/shop'
import { useAuth } from '../../stores/auth'
import {
  beijingToday,
  clampMexicoDateRange,
  formatBeijingTime,
  mexicoDateAddDays,
  mexicoToday,
} from '../../time'
import { formatTkOrderStatus, TK_STATUS_FILTER_OPTIONS } from '../../utils/tkOrderStatus'

const { currentShopId, shops, loadShops } = useShop()
const { canViewAllShops, isSuperAdmin, isFinance } = useAuth()
const canEditFormula = computed(() => isSuperAdmin.value || isFinance.value)

const range = defaultDateRange(14)
const start = ref(range.start)
const end = ref(range.end)
/** 墨西哥本地「今日」，结束日期不可超过此日 */
const mxToday = ref(mexicoToday())
/** 北京今日：计算时间筛选上界 */
const bjToday = ref(beijingToday())
/** 计算目标：'' 跟随顶栏 / '__all__' 全店 / 具体 shop_id */
const computeShopId = ref('')

const filterShopId = ref('')
const filterTeam = ref('')
const filterStart = ref('')
const filterEnd = ref('')
/** 按计算时间（computed_at）筛选 */
const filterComputedStart = ref('')
const filterComputedEnd = ref('')

const canComputeAll = computed(() => canViewAllShops.value)

const TEAM_OPTIONS = [
  { value: 'liping', label: '李平团队' },
  { value: 'hongge', label: '红哥团队' },
] as const

const filterShops = computed(() => {
  if (!filterTeam.value) return shops.value
  return shops.value.filter((s) => s.team === filterTeam.value)
})

function refreshMxToday() {
  mxToday.value = mexicoToday()
  bjToday.value = beijingToday()
}

function clampComputeRange() {
  refreshMxToday()
  const next = clampMexicoDateRange(start.value, end.value)
  start.value = next.start
  end.value = next.end
}

const runs = ref<ProfitComputeRun[]>([])
const runPage = ref(1)
const runPageSize = ref(20)
const runTotal = ref(0)

const selectedRunId = ref<number | null>(null)
const selectedRun = ref<ProfitComputeRun | null>(null)
const summary = ref<ProfitSummary | null>(null)
const rows = ref<ProfitOrderRow[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const q = ref('')
const qDraft = ref('')
const statusFilter = ref('')
const langexPackStateFilter = ref('')
const showInactiveOrders = ref(false)

const LANGEX_PACK_STATE_OPTIONS = [
  '未提交',
  '待处理',
  '待出库',
  '出库中',
  '已出库',
  '已作废',
  '异常',
  '未匹配',
  '未知',
] as const

function langexPackStateClass(state: string | undefined | null): string {
  const s = (state || '').trim()
  if (!s) return 'pack-state pack-state-empty'
  if (s === '已出库') return 'pack-state pack-state-ok'
  if (s === '未提交' || s === '未匹配' || s === '未知') return 'pack-state pack-state-warn'
  if (s === '已作废') return 'pack-state pack-state-bad'
  if (s === '异常') return 'pack-state pack-state-bad'
  if (s === '待出库' || s === '出库中' || s === '待处理') return 'pack-state pack-state-pending'
  return 'pack-state pack-state-pending'
}

const loading = ref(true)
const tableLoading = ref(false)
const recomputing = ref(false)
const cancellingJob = ref(false)
const exporting = ref(false)
const merging = ref(false)
const error = ref<string | null>(null)
const recomputeMsg = ref<string | null>(null)
let recomputeMsgTimer: ReturnType<typeof setTimeout> | null = null
const activeJob = ref<ProfitJob | null>(null)
let jobPollTimer: ReturnType<typeof setInterval> | null = null

const jobProgressPct = computed(() => {
  const j = activeJob.value
  if (!j) return 0
  if (typeof j.progress_pct === 'number') return Math.min(100, Math.max(0, j.progress_pct))
  const total = Number(j.total_shops || 0)
  if (total <= 0) return 0
  return Math.min(100, Math.round((100 * Number(j.done_shops || 0)) / total))
})

const jobActive = computed(() => {
  const s = activeJob.value?.status
  return s === 'queued' || s === 'running'
})

/** 公式调整弹窗 */
const formulaOpen = ref(false)
const formulaLoading = ref(false)
const formulaSaving = ref(false)
const formulaRefreshingFx = ref(false)
const formulaError = ref<string | null>(null)
const formulaMeta = ref<ProfitFormulaField[]>([])
const formulaText = ref('')
const formulaVersion = ref('v1')
const formulaNote = ref('')
const formulaUpdatedBy = ref('')
const formulaUpdatedAt = ref<string | null>(null)
const exchangeRateUpdatedAt = ref<string | null>(null)
const exchangeRateSource = ref('')
const currentExchangeRate = ref<number | null>(null)
/** 表单展示值：百分比字段用「百分数」如 8 表示 8% */
const formulaDraft = ref<Record<string, number>>({})

function rateToDisplay(value: number, percent: boolean) {
  if (!percent) return Number(value)
  return Math.round(Number(value) * 1000000) / 10000 // 0.08 → 8
}

function displayToRate(value: number, percent: boolean) {
  if (!percent) return Number(value)
  return Number(value) / 100
}

function applyFormulaPayload(data: ProfitFormulaConfig) {
  formulaMeta.value = data.fields || []
  formulaText.value = data.formula_text || ''
  formulaVersion.value = data.version_label || 'v1'
  formulaNote.value = data.note || ''
  formulaUpdatedBy.value = data.updated_by || ''
  formulaUpdatedAt.value = data.updated_at
  exchangeRateUpdatedAt.value = data.exchange_rate_updated_at || null
  exchangeRateSource.value = data.exchange_rate_source || ''
  const fx = Number(data.rates?.exchange_rate)
  currentExchangeRate.value = Number.isFinite(fx) ? fx : null
  const draft: Record<string, number> = {}
  for (const f of data.fields || []) {
    const raw = Number(data.rates?.[f.key] ?? 0)
    draft[f.key] = rateToDisplay(raw, f.percent)
  }
  formulaDraft.value = draft
}

async function loadFormulaSummary() {
  try {
    const data = await api.profitFormula()
    currentExchangeRate.value = Number(data.rates?.exchange_rate) || null
    exchangeRateUpdatedAt.value = data.exchange_rate_updated_at || null
    exchangeRateSource.value = data.exchange_rate_source || ''
  } catch {
    /* 列表页汇率展示失败不阻断 */
  }
}

async function openFormulaModal() {
  formulaOpen.value = true
  formulaError.value = null
  formulaLoading.value = true
  try {
    const data = await api.profitFormula()
    applyFormulaPayload(data)
  } catch (e) {
    formulaError.value = e instanceof Error ? e.message : '加载公式失败'
  } finally {
    formulaLoading.value = false
  }
}

function closeFormulaModal() {
  if (formulaSaving.value || formulaRefreshingFx.value) return
  formulaOpen.value = false
  formulaError.value = null
}

async function refreshExchangeRate() {
  if (!canEditFormula.value) {
    formulaError.value = '仅超管或财务可更新汇率'
    showOkMsg('仅超管或财务可更新汇率')
    return
  }
  formulaRefreshingFx.value = true
  formulaError.value = null
  try {
    const data = await api.profitFormulaRefreshExchangeRate()
    applyFormulaPayload(data)
    const r = data.refresh
    const msg = r
      ? `汇率已更新：${Number(r.previous_rate).toFixed(6)} → ${Number(r.exchange_rate).toFixed(6)}（${r.source || 'api'}）。请重新「计算毛利」后历史区间才会按新汇率更新。`
      : `汇率已更新为 ${Number(data.rates?.exchange_rate || 0).toFixed(6)}。请重新「计算毛利」后生效。`
    showOkMsg(msg)
  } catch (e) {
    const msg = e instanceof Error ? e.message : '更新汇率失败'
    formulaError.value = msg
    showOkMsg(msg)
  } finally {
    formulaRefreshingFx.value = false
  }
}

async function saveFormula() {
  if (!canEditFormula.value) {
    formulaError.value = '仅超管或财务可修改公式'
    return
  }
  formulaSaving.value = true
  formulaError.value = null
  try {
    const rates: Record<string, number> = {}
    for (const f of formulaMeta.value) {
      const display = Number(formulaDraft.value[f.key])
      if (Number.isNaN(display)) {
        throw new Error(`${f.label} 请输入有效数字`)
      }
      rates[f.key] = displayToRate(display, f.percent)
    }
    const data = await api.profitFormulaUpdate({
      rates,
      version_label: formulaVersion.value.trim() || 'v1',
      note: formulaNote.value.trim(),
    })
    applyFormulaPayload(data)
    showOkMsg(
      `公式已保存（${data.version_label}）。请重新「计算毛利」后历史区间才会按新公式更新。`,
    )
    formulaOpen.value = false
  } catch (e) {
    formulaError.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    formulaSaving.value = false
  }
}

function showOkMsg(text: string, ms = 8000) {
  recomputeMsg.value = text
  if (recomputeMsgTimer) clearTimeout(recomputeMsgTimer)
  recomputeMsgTimer = setTimeout(() => {
    recomputeMsg.value = null
    recomputeMsgTimer = null
  }, ms)
}

const selectedIds = ref<number[]>([])

const inDetail = computed(() => selectedRunId.value != null)
const allPageSelected = computed(
  () =>
    runs.value.length > 0 &&
    runs.value.every((r) => selectedIds.value.includes(r.id)),
)
const selectedCount = computed(() => selectedIds.value.length)

function fmtMoney(n: number | null | undefined) {
  if (n == null || Number.isNaN(n)) return '—'
  return Number(n).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
}

async function loadRuns() {
  tableLoading.value = true
  try {
    const data = await api.profitRuns({
      shop_id: filterShopId.value || undefined,
      team: filterTeam.value || undefined,
      start: filterStart.value || undefined,
      end: filterEnd.value || undefined,
      computed_start: filterComputedStart.value || undefined,
      computed_end: filterComputedEnd.value || undefined,
      page: runPage.value,
      page_size: runPageSize.value,
    })
    runs.value = data.items
    runTotal.value = data.total
    runPage.value = data.page
    runPageSize.value = data.page_size
  } finally {
    tableLoading.value = false
  }
}

async function loadDetail() {
  if (selectedRunId.value == null) return
  tableLoading.value = true
  try {
    const data = await api.profitRunDetail(selectedRunId.value, {
      q: q.value || undefined,
      status: statusFilter.value || undefined,
      langex_pack_state: langexPackStateFilter.value || undefined,
      include_inactive: showInactiveOrders.value || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    selectedRun.value = data.run
    summary.value = data.summary
    rows.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
  } finally {
    tableLoading.value = false
  }
}

async function loadAll() {
  loading.value = true
  error.value = null
  recomputeMsg.value = null
  try {
    await loadShops()
    if (!computeShopId.value) {
      if (canComputeAll.value) {
        computeShopId.value = currentShopId.value || '__all__'
      } else {
        computeShopId.value =
          currentShopId.value || shops.value[0]?.shop_id || ''
      }
    } else if (
      !canComputeAll.value &&
      computeShopId.value === '__all__'
    ) {
      computeShopId.value =
        currentShopId.value || shops.value[0]?.shop_id || ''
    }
    if (inDetail.value) await loadDetail()
    else await loadRuns()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function openDetail(run: ProfitComputeRun) {
  selectedRunId.value = run.id
  selectedRun.value = run
  page.value = 1
  q.value = ''
  qDraft.value = ''
  statusFilter.value = ''
  langexPackStateFilter.value = ''
  showInactiveOrders.value = false
  error.value = null
  try {
    await loadDetail()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载详情失败'
  }
}

function backToList() {
  selectedRunId.value = null
  selectedRun.value = null
  summary.value = null
  rows.value = []
  void loadRuns()
}

function stopJobPoll() {
  if (jobPollTimer) {
    clearInterval(jobPollTimer)
    jobPollTimer = null
  }
}

function applyJobState(job: ProfitJob | null) {
  activeJob.value = job
  recomputing.value = !!(job && (job.status === 'queued' || job.status === 'running'))
}

async function refreshActiveJob() {
  try {
    const data = await api.profitJobActive()
    const job = data.job
    if (!job) {
      const prev = activeJob.value
      if (prev && (prev.status === 'queued' || prev.status === 'running')) {
        try {
          const detail = await api.profitJobDetail(prev.id)
          await onJobTerminal(detail.job)
          return
        } catch {
          /* ignore */
        }
      }
      applyJobState(null)
      stopJobPoll()
      return
    }
    applyJobState(job)
    if (job.status === 'queued' || job.status === 'running') {
      startJobPoll()
    } else {
      await onJobTerminal(job)
    }
  } catch {
    /* ignore */
  }
}

function startJobPoll() {
  if (jobPollTimer) return
  jobPollTimer = setInterval(() => {
    void refreshActiveJob()
  }, 2000)
}

async function onJobTerminal(job: ProfitJob) {
  stopJobPoll()
  activeJob.value = job
  recomputing.value = false
  if (job.status === 'succeeded') {
    showOkMsg(
      job.message ||
        `计算完成：${job.done_shops}/${job.total_shops} 店（${job.start_date} ~ ${job.end_date}）`,
    )
    selectedRunId.value = null
    await loadRuns()
  } else if (job.status === 'cancelled') {
    showOkMsg(job.message || '计算已取消（已完成店铺结果已保留）')
    selectedRunId.value = null
    await loadRuns()
  } else if (job.status === 'failed') {
    error.value = job.error || job.message || '计算失败'
    if (job.done_shops > 0) {
      selectedRunId.value = null
      await loadRuns()
    }
  }
}

async function onCancelJob() {
  const job = activeJob.value
  if (!job || !jobActive.value) return
  cancellingJob.value = true
  try {
    const data = await api.profitJobCancel(job.id)
    applyJobState(data.job)
    showOkMsg('已请求取消，等待当前店铺算完…')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '取消失败'
  } finally {
    cancellingJob.value = false
  }
}

function applyQuickComputeRange(preset: 'today' | 'week' | 'month') {
  refreshMxToday()
  const endDate = mxToday.value
  let startDate = endDate
  if (preset === 'week') {
    startDate = mexicoDateAddDays(-6, endDate)
  } else if (preset === 'month') {
    startDate = mexicoDateAddDays(-29, endDate)
  }
  start.value = startDate
  end.value = endDate
}

async function onQuickCompute(preset: 'today' | 'week' | 'month') {
  applyQuickComputeRange(preset)
  await onRecompute()
}

async function onRecompute() {
  clampComputeRange()
  if (!start.value || !end.value) {
    error.value = '请选择开始与结束日期'
    return
  }
  if (end.value > mxToday.value) {
    error.value = `结束日期不能超过墨西哥今日（${mxToday.value}）`
    return
  }
  if (start.value > end.value) {
    error.value = '开始日期不能晚于结束日期'
    return
  }
  const target = computeShopId.value || currentShopId.value
  if (!target) {
    error.value = '请选择店铺'
    return
  }
  if (target === '__all__' && !canComputeAll.value) {
    error.value = '运营不可计算全部店铺'
    return
  }
  if (jobActive.value) {
    error.value = '已有计算任务进行中'
    return
  }
  error.value = null
  recomputeMsg.value = null
  recomputing.value = true
  try {
    const body =
      target === '__all__'
        ? {
            all_shops: true,
            start_date: start.value,
            end_date: end.value,
          }
        : {
            shop_id: target,
            start_date: start.value,
            end_date: end.value,
          }
    const result = await api.profitRecompute(body)
    applyJobState(result.job)
    showOkMsg(
      `已提交异步计算：共 ${result.job.total_shops} 店 ${result.job.start_date} ~ ${result.job.end_date}`,
    )
    startJobPoll()
  } catch (e) {
    if (e instanceof ApiRequestError && e.status === 409) {
      const data = e.data as { job?: ProfitJob | null } | undefined
      if (data?.job) {
        applyJobState(data.job)
        startJobPoll()
        error.value = e.message || '已有任务进行中'
      } else {
        recomputing.value = false
        error.value = e.message || '后台毛利任务占用中，请稍后再试'
      }
      return
    }
    recomputing.value = false
    error.value = e instanceof Error ? e.message : '计算失败'
  }
}

function onExport() {
  if (selectedRunId.value == null) return
  window.open(api.profitRunExportUrl(selectedRunId.value), '_blank')
}

function toggleSelect(id: number) {
  const i = selectedIds.value.indexOf(id)
  if (i >= 0) selectedIds.value = selectedIds.value.filter((x) => x !== id)
  else selectedIds.value = [...selectedIds.value, id]
}

function toggleSelectAllPage() {
  if (allPageSelected.value) {
    const pageIds = new Set(runs.value.map((r) => r.id))
    selectedIds.value = selectedIds.value.filter((id) => !pageIds.has(id))
  } else {
    const merged = new Set(selectedIds.value)
    for (const r of runs.value) merged.add(r.id)
    selectedIds.value = [...merged]
  }
}

async function onBatchExport() {
  exporting.value = true
  error.value = null
  try {
    const blob =
      selectedIds.value.length > 0
        ? await api.profitRunsExportBatch({ run_ids: selectedIds.value })
        : await api.profitRunsExportBatch({
            shop_id: filterShopId.value || undefined,
            team: filterTeam.value || undefined,
            start: filterStart.value || undefined,
            end: filterEnd.value || undefined,
            computed_start: filterComputedStart.value || undefined,
            computed_end: filterComputedEnd.value || undefined,
          })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download =
      selectedIds.value.length > 0
        ? `profit_selected_${selectedIds.value.length}.zip`
        : 'profit_filtered_batch.zip'
    a.click()
    URL.revokeObjectURL(url)
    showOkMsg(
      selectedIds.value.length > 0
        ? `已导出选中 ${selectedIds.value.length} 条计算记录（ZIP）`
        : '已按当前筛选导出计算记录（最多 50 条 ZIP）',
    )
  } catch (e) {
    error.value = e instanceof Error ? e.message : '批量导出失败'
  } finally {
    exporting.value = false
  }
}

async function onMergeExport() {
  if (selectedIds.value.length < 2) {
    error.value = '请至少勾选 2 条计算记录再合并导出'
    return
  }
  merging.value = true
  error.value = null
  try {
    const blob = await api.profitRunsExportMerge({ run_ids: selectedIds.value })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `profit_merged_${selectedIds.value.length}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
    showOkMsg(
      `已合并导出 ${selectedIds.value.length} 条计算记录为一张 Excel`,
    )
  } catch (e) {
    error.value = e instanceof Error ? e.message : '合并导出失败'
  } finally {
    merging.value = false
  }
}

function onRowExport(run: ProfitComputeRun) {
  window.open(api.profitRunExportUrl(run.id), '_blank')
}

watch(currentShopId, (id) => {
  if (!computeShopId.value) computeShopId.value = id
})

watch([start, end], () => {
  refreshMxToday()
  const next = clampMexicoDateRange(start.value, end.value)
  if (start.value !== next.start) start.value = next.start
  if (end.value !== next.end) end.value = next.end
})

watch([filterStart, filterEnd], () => {
  refreshMxToday()
  if (!filterStart.value && !filterEnd.value) return
  const s = filterStart.value || mxToday.value
  const e = filterEnd.value || mxToday.value
  const next = clampMexicoDateRange(s, e)
  if (filterStart.value && filterStart.value !== next.start) {
    filterStart.value = next.start
  }
  if (filterEnd.value && filterEnd.value !== next.end) {
    filterEnd.value = next.end
  }
})

watch([filterComputedStart, filterComputedEnd], () => {
  if (!filterComputedStart.value && !filterComputedEnd.value) return
  const s = filterComputedStart.value || bjToday.value
  const e = filterComputedEnd.value || bjToday.value
  const next = clampMexicoDateRange(s, e)
  if (filterComputedStart.value && filterComputedStart.value !== next.start) {
    filterComputedStart.value = next.start
  }
  if (filterComputedEnd.value && filterComputedEnd.value !== next.end) {
    filterComputedEnd.value = next.end
  }
})

watch(filterTeam, () => {
  if (
    filterShopId.value &&
    !filterShops.value.some((s) => s.shop_id === filterShopId.value)
  ) {
    filterShopId.value = ''
  }
})

watch([filterShopId, filterTeam, filterStart, filterEnd, filterComputedStart, filterComputedEnd], () => {
  if (inDetail.value) return
  selectedIds.value = []
  if (runPage.value !== 1) {
    runPage.value = 1
    return
  }
  void loadRuns().catch((e) => {
    error.value = e instanceof Error ? e.message : '加载失败'
  })
})

watch([runPage, runPageSize], () => {
  if (loading.value || inDetail.value) return
  void loadRuns().catch((e) => {
    error.value = e instanceof Error ? e.message : '加载失败'
  })
})

watch([page, pageSize, q, statusFilter, langexPackStateFilter, showInactiveOrders], () => {
  if (loading.value || !inDetail.value) return
  void loadDetail().catch((e) => {
    error.value = e instanceof Error ? e.message : '加载失败'
  })
})

onMounted(() => {
  void loadAll()
  void refreshActiveJob()
  void loadFormulaSummary()
})

onUnmounted(() => {
  if (recomputeMsgTimer) clearTimeout(recomputeMsgTimer)
  stopJobPoll()
})
</script>

<template>
  <div class="profit">
    <header class="profit-header hero-dark accent-green fade-up">
      <div>
        <p class="eyebrow">TikTok · Mexico</p>
        <h1 class="section-title">毛利核算</h1>
        <p class="section-desc">
          仅展示通过「计算毛利」按钮产生的记录（按店铺 + 日期区间归档）。
          {{
            canComputeAll
              ? '超管/财务可计算并查看全部店铺。'
              : '运营仅可计算并查看自己绑定店铺。'
          }}
          今日实时毛利由防超卖同频写入；近 7 日趋势按天补缺，均不在此列表显示。
        </p>
      </div>
      <div class="header-actions">
        <MexicoClock size="compact" />
        <div v-if="currentExchangeRate != null" class="fx-chip" title="当前毛利核算汇率（MXN→CNY）">
          <span class="muted small">汇率</span>
          <strong class="mono">{{ currentExchangeRate.toFixed(6) }}</strong>
          <span v-if="exchangeRateUpdatedAt" class="muted small">
            {{ formatBeijingTime(exchangeRateUpdatedAt) }}
          </span>
        </div>
        <button
          v-if="canEditFormula"
          type="button"
          class="btn btn-sm"
          :disabled="formulaRefreshingFx"
          title="从公开汇率源拉取最新 MXN→CNY"
          @click="refreshExchangeRate"
        >
          {{ formulaRefreshingFx ? '更新中…' : '更新汇率' }}
        </button>
        <button type="button" class="btn btn-sm" @click="openFormulaModal">
          公式调整
        </button>
        <button
          v-if="inDetail"
          type="button"
          class="btn btn-sm"
          @click="backToList"
        >
          ← 返回列表
        </button>
      </div>
    </header>

    <div v-if="error" class="banner-error fade-up" role="alert">{{ error }}</div>
    <div v-if="recomputeMsg" class="banner-ok fade-up" role="status">{{ recomputeMsg }}</div>

    <!-- 列表：新建计算 + 历史区间 -->
    <template v-if="!inDetail">
      <section class="panel filters-panel fade-up">
        <div class="filters">
          <label>
            计算店铺
            <select v-model="computeShopId">
              <option v-if="canComputeAll" value="__all__">全部店铺（并发）</option>
              <option v-for="s in shops" :key="s.shop_id" :value="s.shop_id">
                {{ s.name || s.shop_id }}
              </option>
            </select>
          </label>
          <label>
            开始
            <input v-model="start" type="date" :max="end || mxToday" />
          </label>
          <label>
            结束
            <input v-model="end" type="date" :min="start || undefined" :max="mxToday" />
          </label>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="recomputing || loading || jobActive"
            @click="onRecompute"
          >
            {{ jobActive || recomputing ? '计算中…' : '计算毛利' }}
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="recomputing || loading || jobActive"
            @click="onQuickCompute('today')"
          >
            计算今天
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="recomputing || loading || jobActive"
            @click="onQuickCompute('week')"
          >
            计算本周
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="recomputing || loading || jobActive"
            @click="onQuickCompute('month')"
          >
            计算本月
          </button>
          <button
            v-if="jobActive"
            type="button"
            class="btn"
            :disabled="cancellingJob || !!activeJob?.cancel_requested"
            @click="onCancelJob"
          >
            {{ activeJob?.cancel_requested ? '取消中…' : '取消计算' }}
          </button>
        </div>
        <div v-if="activeJob && (jobActive || activeJob.status === 'failed' || activeJob.status === 'succeeded' || activeJob.status === 'cancelled')" class="job-progress">
          <div class="job-progress-meta">
            <span>{{ activeJob.message || activeJob.status }}</span>
            <span>{{ activeJob.done_shops }}/{{ activeJob.total_shops }}（{{ jobProgressPct }}%）</span>
          </div>
          <div class="job-progress-bar" aria-hidden="true">
            <i :style="{ width: jobProgressPct + '%' }"></i>
          </div>
          <p v-if="activeJob.current_shop_id && jobActive" class="muted hint">当前店铺：{{ activeJob.current_shop_id }}</p>
        </div>
        <p class="muted hint">
          日期按墨西哥本地时间（America/Mexico_City）；结束日最晚为今日 {{ mxToday }}。
          {{
            canComputeAll
              ? '可选单店或全部店铺异步；'
              : '仅可计算自己绑定的店铺；'
          }}
          蓝舸出库按区间拉一次共享。同一店同一区间再算会覆盖该记录。
        </p>
      </section>

      <section class="panel filters-panel fade-up">
        <div class="filters">
          <label>
            团队
            <select v-model="filterTeam">
              <option value="">全部团队</option>
              <option v-for="o in TEAM_OPTIONS" :key="o.value" :value="o.value">
                {{ o.label }}
              </option>
            </select>
          </label>
          <label>
            筛选店铺
            <select v-model="filterShopId">
              <option value="">{{ canComputeAll ? '全部店铺' : '我的店铺' }}</option>
              <option v-for="s in filterShops" :key="`f-${s.shop_id}`" :value="s.shop_id">
                {{ s.name || s.shop_id }}
              </option>
            </select>
          </label>
          <label>
            核算起始
            <input
              v-model="filterStart"
              type="date"
              :max="filterEnd || mxToday"
              title="只显示核算区间起始日落在此范围内的记录"
            />
          </label>
          <label>
            核算止
            <input
              v-model="filterEnd"
              type="date"
              :min="filterStart || undefined"
              :max="mxToday"
              title="只显示核算区间起始日落在此范围内的记录"
            />
          </label>
          <label>
            计算日起
            <input
              v-model="filterComputedStart"
              type="date"
              :max="filterComputedEnd || bjToday"
              title="按实际点「计算毛利」的日期筛选"
            />
          </label>
          <label>
            计算日止
            <input
              v-model="filterComputedEnd"
              type="date"
              :min="filterComputedStart || undefined"
              :max="bjToday"
              title="按实际点「计算毛利」的日期筛选"
            />
          </label>
          <button
            type="button"
            class="btn btn-sm"
            @click="
              () => {
                filterTeam = ''
                filterShopId = ''
                filterStart = ''
                filterEnd = ''
                filterComputedStart = ''
                filterComputedEnd = ''
              }
            "
          >
            清空筛选
          </button>
        </div>
        <p class="muted hint">
          筛选计算记录（按团队 / 店铺 / 与所选日期有交集的计算区间）。团队与店铺可在店铺管理中配置；区间止不可晚于墨西哥今日 {{ mxToday }}。
        </p>
      </section>

      <p v-if="loading" class="muted fade-up">加载中…</p>
      <section v-else class="panel fade-up">
        <div class="panel-toolbar">
          <h2>计算记录</h2>
          <div class="toolbar-actions">
            <span v-if="selectedCount" class="muted small">已选 {{ selectedCount }}</span>
            <button
              type="button"
              class="btn btn-sm btn-primary"
              :disabled="merging || selectedCount < 2"
              :title="
                selectedCount < 2
                  ? '请先勾选至少 2 条计算记录（如不同店铺）'
                  : '将勾选记录合并为一张 Excel'
              "
              @click="onMergeExport"
            >
              {{
                merging
                  ? '合并中…'
                  : selectedCount >= 2
                    ? `合并导出 (${selectedCount})`
                    : '合并导出'
              }}
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="exporting || merging || (runs.length === 0 && selectedCount === 0)"
              @click="onBatchExport"
            >
              {{
                exporting
                  ? '导出中…'
                  : selectedCount
                    ? `批量 ZIP (${selectedCount})`
                    : '批量 ZIP（当前筛选）'
              }}
            </button>
          </div>
        </div>
        <div class="table-wrap" :class="{ 'is-loading': tableLoading }">
          <table>
            <thead>
              <tr>
                <th class="col-check">
                  <input
                    type="checkbox"
                    :checked="allPageSelected"
                    :disabled="runs.length === 0"
                    aria-label="全选本页"
                    @change="toggleSelectAllPage"
                  />
                </th>
                <th>店铺</th>
                <th>计算区间</th>
                <th>订单</th>
                <th>净销售</th>
                <th>毛利合计</th>
                <th>计算时间</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="runs.length === 0">
                <td colspan="8" class="muted">暂无手动计算记录，请选择日期后点「计算毛利」</td>
              </tr>
              <tr v-for="r in runs" :key="r.id">
                <td class="col-check">
                  <input
                    type="checkbox"
                    :checked="selectedIds.includes(r.id)"
                    :aria-label="`选择 ${r.shop_id}`"
                    @change="toggleSelect(r.id)"
                  />
                </td>
                <td>
                  <span class="mono">{{ r.shop_id }}</span>
                  <span class="muted shop-name">{{ r.shop_name }}</span>
                </td>
                <td class="mono">{{ r.start_date }} ~ {{ r.end_date }}</td>
                <td>{{ r.order_count }}</td>
                <td>{{ fmtMoney(r.sales_sum) }}</td>
                <td
                  :class="{
                    'gp-pos': r.profit_sum > 0,
                    'gp-neg': r.profit_sum < 0,
                  }"
                >
                  {{ fmtMoney(r.profit_sum) }}
                </td>
                <td class="mono small">{{ formatBeijingTime(r.computed_at) }}</td>
                <td class="row-actions">
                  <button type="button" class="btn btn-sm" @click="onRowExport(r)">
                    导出
                  </button>
                  <button type="button" class="btn btn-sm btn-primary" @click="openDetail(r)">
                    查看详情
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <Pagination
          v-model:page="runPage"
          v-model:page-size="runPageSize"
          :total="runTotal"
        />
      </section>
    </template>

    <!-- 详情 -->
    <template v-else>
      <section class="panel filters-panel fade-up">
        <div class="filters">
          <label>
            状态
            <select v-model="statusFilter">
              <option value="">全部状态</option>
              <option
                v-for="st in TK_STATUS_FILTER_OPTIONS.filter(Boolean)"
                :key="st"
                :value="st"
              >
                {{ st }}
              </option>
            </select>
          </label>
          <label>
            出库状态
            <select v-model="langexPackStateFilter">
              <option value="">全部出库状态</option>
              <option
                v-for="st in LANGEX_PACK_STATE_OPTIONS"
                :key="st"
                :value="st"
              >
                {{ st }}
              </option>
            </select>
          </label>
          <label class="checkbox-inline">
            <input v-model="showInactiveOrders" type="checkbox" />
            显示无效订单（取消/未付）
          </label>
          <form class="search" @submit="onSearch">
            <input
              v-model="qDraft"
              placeholder="订单号 / SKU / Tracking"
              aria-label="搜索"
            />
            <button type="submit" class="btn btn-primary btn-sm">搜索</button>
          </form>
          <button type="button" class="btn btn-sm" @click="onExport">下载 Excel</button>
        </div>
        <p v-if="selectedRun" class="muted hint">
          {{ selectedRun.shop_id }} · {{ selectedRun.start_date }} ~ {{ selectedRun.end_date }}
          · 计算于 {{ formatBeijingTime(selectedRun.computed_at) }}
        </p>
      </section>

      <section v-if="summary" class="stat-strip fade-up" aria-label="汇总">
        <div>
          <span class="stat-label">订单数</span>
          <strong>{{ summary.order_count }}</strong>
        </div>
        <div>
          <span class="stat-label">计入单数</span>
          <strong>{{ summary.counted_order_count ?? '—' }}</strong>
        </div>
        <div>
          <span class="stat-label">有效单</span>
          <strong>{{ summary.active_order_count }}</strong>
        </div>
        <div>
          <span class="stat-label">取消单</span>
          <strong>{{ summary.cancelled_count }}</strong>
        </div>
        <div>
          <span class="stat-label">毛利合计 (CNY)</span>
          <strong>{{ fmtMoney(summary.profit_sum) }}</strong>
        </div>
        <div>
          <span class="stat-label">均单毛利 (CNY)</span>
          <strong>{{ fmtMoney(summary.avg_profit) }}</strong>
        </div>
        <div>
          <span class="stat-label">净销售合计 (MXN)</span>
          <strong>{{ fmtMoney(summary.sales_sum) }}</strong>
        </div>
      </section>

      <section class="panel fade-up">
        <div class="panel-toolbar">
          <h2>明细（全字段）</h2>
          <p class="muted unit-legend">
            金额单位：<b>MXN</b> 墨西哥比索（原价/折扣/净销售）；
            <b>CNY</b> 人民币（佣金/税费/仓费/采购/头程/毛利等，已按汇率换算）。
            汇总净销售/毛利按出库 tracking 匹配，排除「已作废」「未提交」「未匹配」（无出库单）。
            表底<b>合计</b>为当前筛选条件下全部订单汇总，非仅本页。
          </p>
        </div>
        <div class="table-wrap wide detail-scroll" :class="{ 'is-loading': tableLoading }">
          <table class="detail-table">
            <thead>
              <tr>
                <th>日期</th>
                <th>订单号</th>
                <th>Seller SKU</th>
                <th>Local SKU</th>
                <th>Qty</th>
                <th>TK状态</th>
                <th>出库状态</th>
                <th>Tracking</th>
                <th>原价 (MXN)</th>
                <th>折扣 (MXN)</th>
                <th>净销售 (MXN)</th>
                <th>退款 (CNY)</th>
                <th>平台佣金 (CNY)</th>
                <th>达人佣金 (CNY)</th>
                <th>达人广告佣金 (CNY)</th>
                <th>尾程 (CNY)</th>
                <th>尾程额外 (CNY)</th>
                <th>IVA (CNY)</th>
                <th>ISR (CNY)</th>
                <th>平台净入账 (CNY)</th>
                <th>广告费 (CNY)</th>
                <th>仓操作费 (CNY)</th>
                <th>仓储费 (CNY)</th>
                <th>采购 (CNY)</th>
                <th>头程 (CNY)</th>
                <th>毛利 (CNY)</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="rows.length === 0">
                <td colspan="26" class="muted">该区间暂无订单明细</td>
              </tr>
              <tr v-for="r in rows" :key="r.order_id">
                <td class="mono">{{ r.create_date || '—' }}</td>
                <td class="mono">{{ r.order_id }}</td>
                <td class="mono">{{ r.seller_sku || '—' }}</td>
                <td class="mono">{{ r.local_sku || '—' }}</td>
                <td>{{ r.qty }}</td>
                <td class="muted">{{ formatTkOrderStatus(r.status) || '—' }}</td>
                <td>
                  <span :class="langexPackStateClass(r.langex_pack_state)">
                    {{ r.langex_pack_state || '—' }}
                  </span>
                </td>
                <td class="mono">{{ r.tracking_id || '—' }}</td>
                <td>{{ fmtMoney(r.origin_sale_price_mxn) }}</td>
                <td>{{ fmtMoney(r.seller_discount_mxn) }}</td>
                <td>{{ fmtMoney(r.net_sales_mxn) }}</td>
                <td>{{ fmtMoney(r.refund) }}</td>
                <td>{{ fmtMoney(r.platform_commission) }}</td>
                <td>{{ fmtMoney(r.influencer_commission) }}</td>
                <td>{{ fmtMoney(r.influencer_ad_commission) }}</td>
                <td>{{ fmtMoney(r.last_mile_fee) }}</td>
                <td>{{ fmtMoney(r.last_mile_extra_fee) }}</td>
                <td>{{ fmtMoney(r.iva_tax) }}</td>
                <td>{{ fmtMoney(r.isr_tax) }}</td>
                <td>{{ fmtMoney(r.platform_net_receipt) }}</td>
                <td>{{ fmtMoney(r.ad_fee) }}</td>
                <td>{{ fmtMoney(r.warehouse_op_fee) }}</td>
                <td>{{ fmtMoney(r.warehouse_storage_fee) }}</td>
                <td>{{ fmtMoney(r.purchase_cost_total) }}</td>
                <td>{{ fmtMoney(r.headway_cost_total) }}</td>
                <td
                  :class="{
                    'gp-pos': r.gross_profit > 0,
                    'gp-neg': r.gross_profit < 0,
                  }"
                >
                  {{ fmtMoney(r.gross_profit) }}
                </td>
              </tr>
            </tbody>
            <tfoot v-if="summary.column_totals">
              <tr class="detail-total-row">
                <td colspan="8"><strong>合计</strong></td>
                <td class="muted">—</td>
                <td class="muted">—</td>
                <td>{{ fmtMoney(summary.sales_sum) }}</td>
                <td>{{ fmtMoney(summary.column_totals.refund) }}</td>
                <td>{{ fmtMoney(summary.column_totals.platform_commission) }}</td>
                <td>{{ fmtMoney(summary.column_totals.influencer_commission) }}</td>
                <td>{{ fmtMoney(summary.column_totals.influencer_ad_commission) }}</td>
                <td>{{ fmtMoney(summary.column_totals.last_mile_fee) }}</td>
                <td>{{ fmtMoney(summary.column_totals.last_mile_extra_fee) }}</td>
                <td>{{ fmtMoney(summary.column_totals.iva_tax) }}</td>
                <td>{{ fmtMoney(summary.column_totals.isr_tax) }}</td>
                <td>{{ fmtMoney(summary.column_totals.platform_net_receipt) }}</td>
                <td>{{ fmtMoney(summary.column_totals.ad_fee) }}</td>
                <td>{{ fmtMoney(summary.column_totals.warehouse_op_fee) }}</td>
                <td>{{ fmtMoney(summary.column_totals.warehouse_storage_fee) }}</td>
                <td>{{ fmtMoney(summary.column_totals.purchase_cost_total) }}</td>
                <td>{{ fmtMoney(summary.column_totals.headway_cost_total) }}</td>
                <td
                  :class="{
                    'gp-pos': summary.column_totals.gross_profit > 0,
                    'gp-neg': summary.column_totals.gross_profit < 0,
                  }"
                >
                  {{ fmtMoney(summary.column_totals.gross_profit) }}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
        <Pagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="total"
        />
      </section>
    </template>

    <!-- 公式调整弹窗 -->
    <div
      v-if="formulaOpen"
      class="formula-mask"
      role="dialog"
      aria-modal="true"
      aria-label="毛利公式调整"
      @click.self="closeFormulaModal"
    >
      <div class="formula-modal">
        <header class="formula-head">
          <div>
            <h2>毛利公式调整</h2>
            <p class="muted formula-sub">
              达人佣金 / 达人广告佣金仍取 Finance 实数，不在此调整。
              保存后下次「计算毛利」立即生效。
            </p>
          </div>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="formulaSaving"
            @click="closeFormulaModal"
          >
            关闭
          </button>
        </header>

        <div v-if="formulaError" class="banner-error formula-banner" role="alert">
          {{ formulaError }}
        </div>

        <p v-if="formulaLoading" class="muted formula-body">加载中…</p>
        <div v-else class="formula-body">
          <div class="formula-text-box">
            <strong>当前公式</strong>
            <p>{{ formulaText || '—' }}</p>
          </div>

          <div class="fx-row">
            <div>
              <strong>汇率（MXN→CNY）</strong>
              <p class="muted">
                当前
                <span class="mono">{{
                  currentExchangeRate != null ? currentExchangeRate.toFixed(6) : '—'
                }}</span>
                <template v-if="exchangeRateSource"> · 来源 {{ exchangeRateSource }}</template>
                <template v-if="exchangeRateUpdatedAt">
                  · 更新于 {{ formatBeijingTime(exchangeRateUpdatedAt) }}
                </template>
              </p>
              <p class="muted field-hint">每天自动更新；也可在此手动拉取最新汇率。</p>
            </div>
            <button
              v-if="canEditFormula"
              type="button"
              class="btn btn-sm"
              :disabled="formulaRefreshingFx || formulaSaving"
              @click="refreshExchangeRate"
            >
              {{ formulaRefreshingFx ? '更新中…' : '手动更新汇率' }}
            </button>
          </div>

          <div class="formula-meta-row">
            <label>
              版本号
              <input
                v-model="formulaVersion"
                type="text"
                maxlength="32"
                :disabled="!canEditFormula || formulaSaving"
                placeholder="如 v2"
              />
            </label>
            <label class="formula-note">
              备注
              <input
                v-model="formulaNote"
                type="text"
                maxlength="255"
                :disabled="!canEditFormula || formulaSaving"
                placeholder="本次调整说明（可选）"
              />
            </label>
          </div>

          <div class="formula-grid">
            <label v-for="f in formulaMeta" :key="f.key">
              <span class="field-label">
                {{ f.label }}
                <span v-if="f.percent" class="unit">%</span>
              </span>
              <input
                v-model.number="formulaDraft[f.key]"
                type="number"
                step="any"
                :disabled="!canEditFormula || formulaSaving"
              />
              <span class="field-hint">{{ f.hint }}</span>
            </label>
          </div>

          <p v-if="formulaUpdatedAt || formulaUpdatedBy" class="muted formula-audit">
            上次更新：
            {{ formulaUpdatedBy || '—' }}
            ·
            {{ formulaUpdatedAt ? formatBeijingTime(formulaUpdatedAt) : '—' }}
          </p>
          <p v-if="!canEditFormula" class="muted formula-audit">
            当前账号仅可查看；修改需超管或财务权限。
          </p>
        </div>

        <footer class="formula-foot">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="formulaSaving"
            @click="closeFormulaModal"
          >
            取消
          </button>
          <button
            v-if="canEditFormula"
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="formulaLoading || formulaSaving"
            @click="saveFormula"
          >
            {{ formulaSaving ? '保存中…' : '保存公式' }}
          </button>
        </footer>
      </div>
    </div>
  </div>
</template>

<style src="./Profit.css">
.job-progress {
  margin-top: 0.75rem;
  display: grid;
  gap: 0.35rem;
}
.job-progress-meta {
  display: flex;
  justify-content: space-between;
  gap: 1rem;
  font-size: 0.85rem;
}
.job-progress-bar {
  height: 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--border, #ddd) 80%, transparent);
  overflow: hidden;
}
.job-progress-bar > i {
  display: block;
  height: 100%;
  background: var(--accent, #2563eb);
  border-radius: inherit;
  transition: width 0.3s ease;
}
.fx-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 0.4rem;
  padding: 0.25rem 0.55rem;
  border: 1px solid color-mix(in srgb, var(--border, #ddd) 90%, transparent);
  border-radius: 8px;
  font-size: 0.85rem;
}
.fx-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  margin: 0.75rem 0 1rem;
  padding: 0.75rem 0.9rem;
  border: 1px solid color-mix(in srgb, var(--border, #ddd) 90%, transparent);
  border-radius: 10px;
}
.fx-row .field-hint {
  margin: 0.25rem 0 0;
  font-size: 0.8rem;
}
.pack-state {
  display: inline-block;
  padding: 0.1rem 0.45rem;
  border-radius: 999px;
  font-size: 0.78rem;
  white-space: nowrap;
}
.pack-state-ok {
  color: #166534;
  background: color-mix(in srgb, #22c55e 18%, transparent);
}
.pack-state-pending {
  color: #1e40af;
  background: color-mix(in srgb, #3b82f6 16%, transparent);
}
.pack-state-warn {
  color: #92400e;
  background: color-mix(in srgb, #f59e0b 18%, transparent);
}
.pack-state-bad {
  color: #991b1b;
  background: color-mix(in srgb, #ef4444 16%, transparent);
}
.pack-state-empty {
  color: var(--muted, #888);
}
</style>
