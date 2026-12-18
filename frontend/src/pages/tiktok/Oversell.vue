<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { RouterLink } from 'vue-router'
import Pagination from '../../components/Pagination.vue'
import DateRangePicker from '../../components/DateRangePicker.vue'
import MexicoClock from '../../components/MexicoClock.vue'
import {
  api,
  ApiRequestError,
  type ActionItem,
  type OversellRuleConfig,
  type OversellRuleField,
  type OversellStatus,
  type OversellSummary,
  type PendingReplenishAttemptHistoryItem,
  type PendingReplenishDetail,
  type PendingReplenishExecuteFilter,
  type PendingReplenishItem,
  type SkuMetric,
  type StockSyncJob,
} from '../../api/client'
import { toast } from '../../composables/toast'
import { useAuth } from '../../stores/auth'
import { beijingToday, formatBeijingTime } from '../../time'

const { isSuperAdmin } = useAuth()

function flashErr(msg: string) {
  const m = String(msg || '').trim()
  if (!m) return
  if (m.includes('未登录') || m.includes('401')) return
  toast.err(m)
}

const summary = ref<OversellSummary | null>(null)
const metrics = ref<SkuMetric[]>([])
const actions = ref<ActionItem[]>([])
const status = ref<OversellStatus | null>(null)
const salesTag = ref('')
const productTag = ref('')
const productTagOptions = ref<string[]>([])
const clearanceOnly = ref(false)
const stockoutOnly = ref(false)
const q = ref('')
const qDraft = ref('')
const loading = ref(true)
const tableLoading = ref(false)
const clearanceBusy = ref<string | null>(null)
const stockoutBusy = ref<string | null>(null)

const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const sortKey = ref('-avail')
const jobBusy = ref(false)
const jobMsg = ref<string | null>(null)
const stockSyncBusy = ref(false)
const stockSyncMsg = ref<string | null>(null)
const pendingModalOpen = ref(false)
const pendingItems = ref<PendingReplenishItem[]>([])
const pendingTotal = ref(0)
const pendingTotalAll = ref(0)
const pendingEligibleAll = ref(0)
const pendingEligibleTotal = ref(0)
const pendingEligibleNotExecutedAll = ref(0)
const pendingEligibleExecutedAll = ref(0)

const pendingAttemptStart = ref('')
const pendingAttemptEnd = ref('')
const pendingHistoryStart = ref('')
const pendingHistoryEnd = ref('')
const bjToday = ref(beijingToday())

const pendingAttemptFilterActive = computed(
  () =>
    pendingExecuteFilter.value === 'executed' &&
    !!(pendingAttemptStart.value && pendingAttemptEnd.value),
)

const pendingExecuteEligibleCount = computed(() => {
  if (pendingView.value === 'history') return 0
  if (pendingAttemptFilterActive.value) return pendingEligibleTotal.value
  if (pendingExecuteFilter.value === 'executed') return pendingEligibleExecutedAll.value
  if (pendingExecuteFilter.value === 'all') return pendingEligibleAll.value
  return pendingEligibleNotExecutedAll.value
})

const pendingAttemptRangeLabel = computed(() => {
  const s = pendingAttemptStart.value
  const e = pendingAttemptEnd.value
  if (!s || !e) return ''
  return s === e ? s : `${s} ~ ${e}`
})

const pendingHistoryFilterActive = computed(
  () => !!(pendingHistoryStart.value && pendingHistoryEnd.value),
)

const pendingHistoryRangeLabel = computed(() => {
  const s = pendingHistoryStart.value
  const e = pendingHistoryEnd.value
  if (!s || !e) return ''
  return s === e ? s : `${s} ~ ${e}`
})

const pendingExecuteFilterLabel = computed(() => {
  if (pendingExecuteFilter.value === 'executed') return '已执行仍待补'
  if (pendingExecuteFilter.value === 'all') return '全部待补'
  return '未执行'
})
const pendingFilterDraft = ref('')
const pendingFilterQ = ref('')
const pendingExecuteFilter = ref<PendingReplenishExecuteFilter>('not_executed')
const pendingView = ref<'list' | 'history'>('list')
const pendingNotExecutedAll = ref(0)
const pendingExecutedAll = ref(0)
const pendingHistoryItems = ref<PendingReplenishAttemptHistoryItem[]>([])
const pendingHistoryTotal = ref(0)
const pendingHistoryPage = ref(1)
const pendingHistoryPageSize = ref(20)
const pendingLoading = ref(false)
const pendingExecuteBusy = ref(false)
const pendingDismissBusy = ref(false)
const pendingDetailOpen = ref(false)
const pendingDetail = ref<PendingReplenishDetail | null>(null)
const pendingDetailLoading = ref(false)
const stockJob = ref<StockSyncJob | null>(null)
const stockCancelBusy = ref(false)
let statusTimer: ReturnType<typeof setInterval> | null = null
let stockJobTimer: ReturnType<typeof setInterval> | null = null

const stockJobActive = computed(
  () =>
    !!stockJob.value &&
    (stockJob.value.status === 'queued' || stockJob.value.status === 'running'),
)
const stockProgressPct = computed(() => {
  const j = stockJob.value
  if (!j) return 0
  if (typeof j.progress_pct === 'number') return Math.min(100, Math.max(0, j.progress_pct))
  return 0
})
const stockPhaseLabel = computed(() => {
  const p = stockJob.value?.phase || ''
  const src = stockJob.value?.stock_source || 'langex'
  const srcTag =
    src === 'lingxing'
      ? '领星'
      : src === 'xinhong'
        ? '芯宏'
        : src === 'replenish'
          ? '待补货'
          : '蓝舸'
  const map: Record<string, string> = {
    queued: '排队中',
    fetch: '拉取蓝舸',
    write: '写入本地',
    fetch_lingxing: '拉取领星（四账号）',
    write_lingxing: '写入本地',
    fetch_xinhong: '拉取芯宏（3号仓）',
    write_xinhong: '写入本地',
    replenish: '补货推送',
    metrics: '重算指标',
    done: '完成',
  }
  const phase = map[p] || p || '—'
  if (p === 'fetch' || p === 'write' || p === 'replenish') {
    return `${srcTag} · ${phase}`
  }
  return phase
})

const ruleOpen = ref(false)
const ruleLoading = ref(false)
const ruleSaving = ref(false)
const ruleError = ref<string | null>(null)
const ruleFields = ref<OversellRuleField[]>([])
const ruleGroups = ref<Array<{ id: string; label: string }>>([])
const ruleSummary = ref('')
const ruleNote = ref('')
const ruleUpdatedBy = ref('')
const ruleUpdatedAt = ref<string | null>(null)
const ruleDraft = ref<Record<string, number | boolean | string>>({})
const feishuDir = ref<{
  user_count: number
  synced_at: string | null
  fresh: boolean
  last_error: string
  sync_hours?: number
  scope_dept_count?: number
} | null>(null)
const feishuDirRefreshing = ref(false)
const productCatalog = ref<NonNullable<OversellRuleConfig['product_catalog']> | null>(null)

const SALES_TAG_ORDER = ['畅销', '正常', '暂无库存', '滞销'] as const

const tagFilters = computed(() => {
  const by = summary.value?.by_sales_tag || {}
  const tags: string[] = SALES_TAG_ORDER.filter((t) => t in by)
  for (const t of Object.keys(by)) {
    if (t === '清尾' || tags.includes(t)) continue
    tags.push(t)
  }
  return ['', ...tags]
})
const salesTagCounts = computed(() => {
  const by = summary.value?.by_sales_tag || {}
  const ordered: Array<{ tag: string; count: number }> = SALES_TAG_ORDER.filter(
    (t) => t in by,
  ).map((t) => ({
    tag: t,
    count: by[t] ?? 0,
  }))
  for (const t of Object.keys(by)) {
    if (t === '清尾' || SALES_TAG_ORDER.includes(t as (typeof SALES_TAG_ORDER)[number])) {
      continue
    }
    ordered.push({ tag: t, count: by[t] ?? 0 })
  }
  return ordered
})
const job = computed(() => status.value?.job || null)
// 仅认 Beat 周期任务 enabled；勿用 loop_alive（游标启发式会误锁「开始」）
const pollingOn = computed(() => !!job.value?.controller_running)

async function onStartPoll() {
  jobBusy.value = true
  jobMsg.value = null
  try {
    const r = await api.jobStart(job.value?.poll_interval_minutes || 8)
    jobMsg.value = [r.message, r.hint].filter(Boolean).join('；')
    await refreshJobStatus()
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '启动失败')
  } finally {
    jobBusy.value = false
  }
}

async function onStopPoll() {
  jobBusy.value = true
  jobMsg.value = null
  try {
    const r = await api.jobStop()
    jobMsg.value = r.message
    await refreshJobStatus()
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '停止失败')
  } finally {
    jobBusy.value = false
  }
}

function stopStockJobPoll() {
  if (stockJobTimer) {
    clearInterval(stockJobTimer)
    stockJobTimer = null
  }
}

function applyStockJob(job: StockSyncJob | null) {
  stockJob.value = job
  stockSyncBusy.value = !!(
    job &&
    (job.status === 'queued' || job.status === 'running')
  )
}

function startStockJobPoll() {
  if (stockJobTimer) return
  stockJobTimer = setInterval(() => {
    void refreshStockJob()
  }, 2000)
}

function stockSourceLabel(src: string | null | undefined) {
  const key = String(src || '').trim().toLowerCase()
  if (key === 'lingxing') return '领星'
  if (key === 'xinhong') return '芯宏'
  if (key === 'replenish') return '待补货'
  if (key === 'langex') return '蓝舸'
  return key || '库存'
}

function shouldClearSyncTodoHint(job: StockSyncJob) {
  if (route.query.sync_failed !== '1') return false
  const qJob = String(route.query.job_id || '').trim()
  const qSrc = String(route.query.source || '').trim().toLowerCase()
  const jobSrc = String(job.stock_source || '').trim().toLowerCase()
  if (qJob && String(job.id) === qJob) return true
  if (qSrc && jobSrc === qSrc) return true
  return !qJob && !qSrc
}

async function onReplenishJobFinished(_job: StockSyncJob) {
  if (pendingModalOpen.value) {
    await refreshPendingModalData()
  } else {
    await loadPendingReplenish()
  }
}

function pendingAttemptLabel(status: string | null | undefined) {
  const s = String(status || '').trim()
  if (s === 'success') return '推送成功'
  if (s === 'dry_ok') return '演练成功'
  if (s === 'partial') return '部分成功'
  if (s === 'failed') return '失败'
  if (s === 'skipped') return '已跳过'
  if (s === 'dismissed') return '人工已补'
  return s || ''
}

function pendingAttemptClass(status: string | null | undefined) {
  const s = String(status || '').trim()
  if (s === 'success') return 'pending-tag success'
  if (s === 'dry_ok') return 'pending-tag dry-ok'
  if (s === 'partial') return 'pending-tag partial'
  if (s === 'failed') return 'pending-tag failed'
  if (s === 'skipped') return 'pending-tag skipped'
  if (s === 'dismissed') return 'pending-tag dismissed'
  return 'pending-tag'
}

async function onStockJobTerminal(job: StockSyncJob) {
  stopStockJobPoll()
  applyStockJob(job)
  stockSyncBusy.value = false
  const src = String(job.stock_source || '').trim().toLowerCase()
  if (job.status === 'succeeded') {
    stockSyncMsg.value = job.message || `${stockSourceLabel(job.stock_source)}库存同步完成`
    if (shouldClearSyncTodoHint(job)) clearTodoHint()
    await loadAll()
    if (src === 'replenish') {
      await onReplenishJobFinished(job)
    }
  } else if (job.status === 'cancelled') {
    stockSyncMsg.value = job.message || '同步已取消'
  } else if (job.status === 'failed') {
    flashErr(job.error || job.message || `${stockSourceLabel(job.stock_source)}库存同步失败`)
    if (src === 'replenish') {
      await onReplenishJobFinished(job)
    }
  }
}

async function refreshStockJob() {
  try {
    const data = await api.oversellStockJobActive()
    const job = data.job
    if (!job) {
      const prev = stockJob.value
      if (prev && (prev.status === 'queued' || prev.status === 'running')) {
        try {
          const detail = await api.oversellStockJobDetail(prev.id)
          await onStockJobTerminal(detail.job)
          return
        } catch {
          /* ignore */
        }
      }
      applyStockJob(null)
      stopStockJobPoll()
      return
    }
    applyStockJob(job)
    if (job.status === 'queued' || job.status === 'running') {
      startStockJobPoll()
    } else {
      await onStockJobTerminal(job)
    }
  } catch {
    /* ignore poll errors */
  }
}

async function onCancelStockJob() {
  const job = stockJob.value
  if (!job || !stockJobActive.value) return
  stockCancelBusy.value = true
  try {
    const data = await api.oversellStockJobCancel(job.id)
    applyStockJob(data.job)
    if (data.forced || data.job.status === 'cancelled') {
      stockSyncMsg.value = data.job.message || '同步已强制结束'
      stockSyncBusy.value = false
      stopStockJobPoll()
      await loadAll()
    } else {
      stockSyncMsg.value =
        '已请求取消；若长时间仍显示取消中，请再点「再点强制结束」'
    }
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '取消失败')
  } finally {
    stockCancelBusy.value = false
  }
}

async function onSyncLangexStock() {
  if (stockSyncBusy.value || stockJobActive.value) return
  const okConfirm = window.confirm(
    '将从蓝舸拉取全量库存并写入本地；若发现相对上次基线的真增量，会加入「待补货清单」（不自动推 TikTok）。是否继续？',
  )
  if (!okConfirm) return
  stockSyncBusy.value = true
  stockSyncMsg.value = null
  try {
    const r = await api.oversellStockSync({ recompute: true })
    applyStockJob(r.job)
    stockSyncMsg.value = `已提交蓝舸库存同步 #${r.job_id}`
    startStockJobPoll()
  } catch (e) {
    if (e instanceof ApiRequestError && e.status === 409) {
      const data = e.data as { job?: StockSyncJob | null } | undefined
      if (data?.job) {
        applyStockJob(data.job)
        startStockJobPoll()
        flashErr(e.message || '已有同步任务进行中')
        return
      }
    }
    stockSyncBusy.value = false
    flashErr(e instanceof Error ? e.message : '蓝舸库存同步失败')
  }
}

async function onSyncLingxingStock() {
  if (stockSyncBusy.value || stockJobActive.value) return
  const okConfirm = window.confirm(
    '将从领星 OMS 拉取刘林 / 刘林二号仓 / 孙总 / 美妆2号仓四账号库存并写入本地（与蓝舸分量合并为 avail）。任务在后台执行。是否继续？',
  )
  if (!okConfirm) return
  stockSyncBusy.value = true
  stockSyncMsg.value = null
  try {
    const r = await api.oversellStockSyncLingxing({ recompute: true })
    applyStockJob(r.job)
    stockSyncMsg.value = `已提交领星库存同步 #${r.job_id}（四账号）`
    startStockJobPoll()
  } catch (e) {
    if (e instanceof ApiRequestError && e.status === 409) {
      const data = e.data as { job?: StockSyncJob | null } | undefined
      if (data?.job) {
        applyStockJob(data.job)
        startStockJobPoll()
        flashErr(e.message || '已有同步任务进行中')
        return
      }
    }
    stockSyncBusy.value = false
    flashErr(e instanceof Error ? e.message : '领星库存同步失败')
  }
}

async function onSyncXinhongStock() {
  if (stockSyncBusy.value || stockJobActive.value) return
  const okConfirm = window.confirm(
    '将从芯宏 WMS 拉取美妆3号仓库存并写入本地（avail = 蓝舸 + 领星 + 芯宏）。任务在后台执行。是否继续？',
  )
  if (!okConfirm) return
  stockSyncBusy.value = true
  stockSyncMsg.value = null
  clearTodoHint()
  try {
    const r = await api.oversellStockSyncXinhong({ recompute: true })
    applyStockJob(r.job)
    stockSyncMsg.value = `已提交芯宏库存同步 #${r.job_id}（3号仓）`
    startStockJobPoll()
  } catch (e) {
    if (e instanceof ApiRequestError && e.status === 409) {
      const data = e.data as { job?: StockSyncJob | null } | undefined
      if (data?.job) {
        applyStockJob(data.job)
        startStockJobPoll()
        flashErr(e.message || '已有同步任务进行中')
        return
      }
    }
    stockSyncBusy.value = false
    flashErr(e instanceof Error ? e.message : '芯宏库存同步失败')
  }
}

function jobTone(label: string | undefined) {
  if (!label) return ''
  if (label.includes('轮询中') || label.includes('执行中')) return 'job-ok'
  if (label.includes('失败') || label.includes('停止')) return 'job-bad'
  if (label.includes('从未')) return 'job-warn'
  return 'job-idle'
}

function applyRulePayload(data: OversellRuleConfig) {
  ruleFields.value = data.fields || []
  ruleGroups.value = data.groups || []
  ruleSummary.value = data.logic_summary || ''
  ruleNote.value = data.note || ''
  ruleUpdatedBy.value = data.updated_by || ''
  ruleUpdatedAt.value = data.updated_at
  ruleDraft.value = { ...(data.values || {}) }
  feishuDir.value = data.feishu_directory || null
  productCatalog.value = data.product_catalog || null
}

function fieldsOfGroup(groupId: string) {
  return ruleFields.value.filter((f) => f.group === groupId)
}

async function openRules() {
  if (!isSuperAdmin.value) {
    flashErr('仅超管可查看防超卖配置')
    return
  }
  ruleOpen.value = true
  ruleError.value = null
  ruleLoading.value = true
  try {
    applyRulePayload(await api.oversellRules())
  } catch (e) {
    ruleError.value = e instanceof Error ? e.message : '加载配置失败'
  } finally {
    ruleLoading.value = false
  }
}

async function onRefreshFeishuDirectory() {
  if (!isSuperAdmin.value || feishuDirRefreshing.value) return
  feishuDirRefreshing.value = true
  ruleError.value = null
  try {
    const r = await api.oversellFeishuDirectoryRefresh()
    if (r.feishu_directory) feishuDir.value = r.feishu_directory
    jobMsg.value = `飞书通讯录已刷新：${r.feishu_directory?.user_count ?? 0} 人`
  } catch (e) {
    ruleError.value = e instanceof Error ? e.message : '刷新通讯录失败'
  } finally {
    feishuDirRefreshing.value = false
  }
}

function closeRules() {
  if (ruleSaving.value) return
  ruleOpen.value = false
  ruleError.value = null
}

async function saveRules() {
  if (!isSuperAdmin.value) {
    ruleError.value = '仅超管可修改防超卖配置'
    return
  }
  ruleSaving.value = true
  ruleError.value = null
  try {
    const values: Record<string, number | boolean | string> = {}
    for (const f of ruleFields.value) {
      const raw = ruleDraft.value[f.key]
      if (f.type === 'bool') {
        values[f.key] = !!raw
      } else if (f.type === 'string') {
        values[f.key] = raw == null ? '' : String(raw)
      } else {
        const n = Number(raw)
        if (!Number.isFinite(n)) {
          throw new Error(`${f.label} 须为有效数字`)
        }
        values[f.key] = f.type === 'int' ? Math.round(n) : n
      }
    }
    applyRulePayload(
      await api.oversellRulesUpdate({
        values,
        note: ruleNote.value.trim(),
      }),
    )
    await refreshJobStatus()
    ruleOpen.value = false
    jobMsg.value = '防超卖配置已保存（含商品目录 Beat）；下一轮按新规则生效'
  } catch (e) {
    ruleError.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    ruleSaving.value = false
  }
}

function fmtTime(iso: string | null | undefined) {
  return formatBeijingTime(iso)
}

function tagClass(tag: string) {
  if (tag.includes('畅销')) return 'pill pill-hot'
  if (tag.includes('正常')) return 'pill pill-normal'
  if (tag.includes('暂无库存')) return 'pill pill-out'
  if (tag.includes('滞销')) return 'pill pill-slow'
  if (tag.includes('clearance') || tag.includes('清尾')) return 'pill pill-clear'
  return 'pill'
}

function tagChipTone(tag: string) {
  if (tag.includes('畅销')) return 'tone-hot'
  if (tag.includes('正常')) return 'tone-normal'
  if (tag.includes('暂无库存')) return 'tone-out'
  if (tag.includes('滞销')) return 'tone-slow'
  return ''
}


function daysTone(days: number | null | undefined) {
  if (days == null || Number.isNaN(days)) return ''
  if (days <= 3) return 'days-crit'
  if (days <= 7) return 'days-warn'
  if (days <= 98) return 'days-ok'
  return 'days-long'
}

function fmtNum(n: number | null | undefined, digits = 1) {
  if (n == null || Number.isNaN(n)) return '—'
  return Number(n).toFixed(digits)
}

function toggleTag(tag: string) {
  clearanceOnly.value = false
  stockoutOnly.value = false
  salesTag.value = salesTag.value === tag ? '' : tag
}

function toggleClearanceFilter() {
  salesTag.value = ''
  stockoutOnly.value = false
  clearanceOnly.value = !clearanceOnly.value
}

function toggleStockoutFilter() {
  salesTag.value = ''
  clearanceOnly.value = false
  stockoutOnly.value = !stockoutOnly.value
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
  if (page.value !== 1) {
    page.value = 1
  } else {
    void reloadTable()
  }
}

async function toggleClearance(m: SkuMetric) {
  const next = !m.is_clearance
  clearanceBusy.value = m.local_sku
  try {
    const r = await api.setClearance(m.local_sku, next)
    m.is_clearance = r.is_clearance
    m.clearance_set_at = r.clearance_set_at
    if (summary.value) {
      const delta = next ? 1 : -1
      summary.value.clearance_count = Math.max(
        0,
        (summary.value.clearance_count || 0) + delta,
      )
    }
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '设置清尾失败')
  } finally {
    clearanceBusy.value = null
  }
}

async function toggleStockout(m: SkuMetric) {
  const next = !m.is_stockout
  stockoutBusy.value = m.local_sku
  try {
    const r = await api.setStockout(m.local_sku, next)
    m.is_stockout = r.is_stockout
    m.stockout_set_at = r.stockout_set_at
    m.stockout_adjusted = r.stockout_adjusted
    m.stockout_adjusted_at = r.stockout_adjusted_at
    if (summary.value) {
      const delta = next ? 1 : -1
      summary.value.stockout_count = Math.max(
        0,
        (summary.value.stockout_count || 0) + delta,
      )
    }
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '设置断货中失败')
  } finally {
    stockoutBusy.value = null
  }
}

async function loadMeta() {
  const [s, a, st] = await Promise.all([api.summary(), api.actions(20), api.status()])
  summary.value = s
  actions.value = a.items
  status.value = st
}

async function refreshJobStatus() {
  try {
    status.value = await api.status()
  } catch {
    // ignore poll errors
  }
}

async function loadMetrics() {
  tableLoading.value = true
  try {
    const m = await api.metrics({
      sales_tag: salesTag.value || undefined,
      product_tag: productTag.value || undefined,
      is_clearance: clearanceOnly.value ? true : undefined,
      is_stockout: stockoutOnly.value ? true : undefined,
      q: q.value || undefined,
      page: page.value,
      page_size: pageSize.value,
      sort: sortKey.value,
    })
    metrics.value = m.items
    if (m.product_tag_options?.length) {
      productTagOptions.value = m.product_tag_options
    }
    total.value = m.total
    page.value = m.page
    pageSize.value = m.page_size
  } finally {
    tableLoading.value = false
  }
}

async function loadAll() {
  loading.value = true
  // 表格先出：摘要含大表 count，不再挡住指标列表
  const metaP = loadMeta().catch((e) => {
    flashErr(e instanceof Error ? e.message : '加载摘要失败')
  })
  try {
    await loadMetrics()
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
  await metaP
}

async function reloadTable() {
  try {
    await loadMetrics()
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '加载失败')
  }
}

watch([salesTag, productTag, clearanceOnly, stockoutOnly, q, sortKey], () => {
  if (page.value !== 1) {
    page.value = 1
    return
  }
  void reloadTable()
})

watch([page, pageSize], () => {
  if (loading.value) return
  void reloadTable()
})

function toggleMetricSort(key: 'avail' | 'v' | 'days_left') {
  const asc = key
  const desc = `-${key}`
  if (sortKey.value === desc) {
    sortKey.value = asc
  } else {
    sortKey.value = desc
  }
  if (page.value !== 1) page.value = 1
}

function metricSortLabel(key: 'avail' | 'v' | 'days_left', label: string) {
  if (sortKey.value === key) return `${label} ↑`
  if (sortKey.value === `-${key}`) return `${label} ↓`
  return label
}

const route = useRoute()
const router = useRouter()
const todoHint = ref('')

function applyTodoRouteHint() {
  if (route.query.pending_replenish === '1') {
    todoHint.value = '待办：以下 SKU 蓝舸库存已上涨，请打开「待补货清单」确认后手动执行补货。'
    void openPendingModal()
    return
  }
  if (route.query.sync_failed !== '1') {
    todoHint.value = ''
    return
  }
  const jobId = String(route.query.job_id || '').trim()
  const srcKey = String(route.query.source || '').trim().toLowerCase()
  const srcLabel =
    srcKey === 'xinhong' ? '芯宏' : srcKey === 'lingxing' ? '领星' : srcKey === 'langex' ? '蓝舸' : ''
  const who = srcLabel ? `${srcLabel}` : ''
  todoHint.value = jobId
    ? srcLabel
      ? `待办：${who}库存同步任务 #${jobId} 失败，请在下方点击「刷新${who}库存」重试。`
      : `待办：库存同步任务 #${jobId} 失败，请在下方库存同步区重试。`
    : srcLabel
      ? `待办：${who}库存同步失败，请在下方点击「刷新${who}库存」重试。`
      : '待办：库存同步失败，请在下方库存同步区重试。'
}

function clearTodoHint() {
  todoHint.value = ''
  const q = { ...route.query }
  delete q.sync_failed
  delete q.job_id
  delete q.source
  delete q.pending_replenish
  router.replace({ path: route.path, query: q })
}

function pendingAttemptListParams() {
  if (pendingExecuteFilter.value !== 'executed') return {}
  if (!pendingAttemptStart.value || !pendingAttemptEnd.value) return {}
  return {
    attempt_start: pendingAttemptStart.value,
    attempt_end: pendingAttemptEnd.value,
  }
}

function pendingHistoryListParams() {
  if (!pendingHistoryStart.value || !pendingHistoryEnd.value) return {}
  return {
    executed_start: pendingHistoryStart.value,
    executed_end: pendingHistoryEnd.value,
  }
}

async function fetchPendingReplenish() {
  bjToday.value = beijingToday()
  const r = await api.oversellPendingReplenishList({
    limit: 500,
    q: pendingFilterQ.value || undefined,
    execute_filter: pendingExecuteFilter.value,
    ...pendingAttemptListParams(),
  })
  pendingItems.value = r.items
  pendingTotal.value = r.total
  pendingTotalAll.value = r.total_all ?? r.total
  pendingNotExecutedAll.value = r.not_executed_all ?? pendingTotalAll.value
  pendingExecutedAll.value = r.executed_all ?? 0
  pendingEligibleAll.value = r.eligible_all ?? 0
  pendingEligibleTotal.value = r.eligible_total ?? 0
  pendingEligibleNotExecutedAll.value = r.eligible_not_executed_all ?? 0
  pendingEligibleExecutedAll.value = r.eligible_executed_all ?? 0
  if (summary.value) {
    summary.value = { ...summary.value, pending_replenish_count: pendingTotalAll.value }
  }
}

async function loadPendingReplenish() {
  pendingLoading.value = true
  try {
    await fetchPendingReplenish()
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '加载待补货清单失败')
  } finally {
    pendingLoading.value = false
  }
}

async function fetchPendingHistory(resetPage = true) {
  if (resetPage) pendingHistoryPage.value = 1
  const offset = (pendingHistoryPage.value - 1) * pendingHistoryPageSize.value
  const r = await api.oversellPendingReplenishHistory({
    q: pendingFilterQ.value || undefined,
    limit: pendingHistoryPageSize.value,
    offset,
    ...pendingHistoryListParams(),
  })
  pendingHistoryItems.value = r.items
  pendingHistoryTotal.value = r.total
  const maxPage = Math.max(1, Math.ceil(r.total / pendingHistoryPageSize.value) || 1)
  if (pendingHistoryPage.value > maxPage) {
    pendingHistoryPage.value = maxPage
    if (!resetPage && maxPage >= 1 && r.total > 0) {
      return fetchPendingHistory(false)
    }
  }
}

async function loadPendingHistoryMeta() {
  const r = await api.oversellPendingReplenishHistory({
    q: pendingFilterQ.value || undefined,
    limit: 1,
    offset: 0,
  })
  pendingHistoryTotal.value = r.total
}

async function loadPendingHistory(resetOffset = true) {
  pendingLoading.value = true
  try {
    await fetchPendingHistory(resetOffset)
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '加载执行记录失败')
  } finally {
    pendingLoading.value = false
  }
}

async function refreshPendingModalData(opts: { notify?: boolean } = {}) {
  pendingLoading.value = true
  try {
    if (pendingView.value === 'history') {
      await fetchPendingHistory(true)
    } else {
      await Promise.all([fetchPendingReplenish(), loadPendingHistoryMeta()])
    }
    if (opts.notify) {
      toast.ok(
        pendingView.value === 'history'
          ? `执行记录已刷新（${pendingHistoryTotal.value} 条）`
          : `清单已刷新（待补 ${pendingTotalAll.value} 个）`,
      )
    }
  } catch (e) {
    flashErr(
      e instanceof Error
        ? e.message
        : pendingView.value === 'history'
          ? '加载执行记录失败'
          : '加载待补货清单失败',
    )
  } finally {
    pendingLoading.value = false
  }
}

/** 工具栏筛选 / 切页签共用；显式刷新按钮传 notify=true（勿直接绑 @click，否则会收到 MouseEvent）。 */
async function loadPendingPanel(notify: boolean | Event = false) {
  await refreshPendingModalData({ notify: notify === true })
}

async function onRefreshPendingPanel() {
  await loadPendingPanel(true)
}

function setPendingView(view: 'list' | 'history') {
  if (pendingView.value === view && view === 'history') {
    void refreshPendingModalData()
    return
  }
  pendingView.value = view
  void loadPendingPanel()
}

function setPendingExecuteFilter(filter: PendingReplenishExecuteFilter) {
  const onSameListTab =
    pendingView.value === 'list' && pendingExecuteFilter.value === filter
  if (onSameListTab) return
  pendingExecuteFilter.value = filter
  pendingView.value = 'list'
  if (filter !== 'executed') {
    pendingAttemptStart.value = ''
    pendingAttemptEnd.value = ''
  }
  void refreshPendingModalData()
}

function onPendingAttemptRangeChange() {
  if (pendingExecuteFilter.value !== 'executed' || pendingView.value !== 'list') return
  void loadPendingReplenish()
}

function onPendingHistoryRangeChange() {
  if (pendingView.value !== 'history') return
  void loadPendingHistory(true)
}

function searchPendingFilter() {
  pendingFilterQ.value = pendingFilterDraft.value.trim()
  void loadPendingPanel()
}

function clearPendingFilter() {
  pendingFilterDraft.value = ''
  pendingFilterQ.value = ''
  void loadPendingPanel()
}

async function onPendingHistoryPageChange() {
  if (pendingView.value !== 'history') return
  await loadPendingHistory(false)
}

async function refreshPendingAfterDismiss(cleared: number) {
  if (cleared > 0) {
    stockSyncMsg.value = `已标记 ${cleared} 个 SKU 为人工已补货`
  }
  if (pendingModalOpen.value) {
    await refreshPendingModalData()
  } else {
    await loadPendingReplenish()
  }
  await loadMeta()
  if (pendingTotalAll.value <= 0) {
    clearTodoHint()
  }
}

async function onDismissAllPending() {
  if (!pendingTotalAll.value || pendingDismissBusy.value) return
  const okConfirm = window.confirm(
    `确认将当前全部 ${pendingTotalAll.value} 个待补 SKU 标记为「已补货」？\n系统将清除待补标记并抬升水位，不会调用 TikTok API。`,
  )
  if (!okConfirm) return
  pendingDismissBusy.value = true
  try {
    const r = await api.oversellPendingReplenishDismiss({ all: true })
    await refreshPendingAfterDismiss(r.cleared)
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '标记已补货失败')
  } finally {
    pendingDismissBusy.value = false
  }
}

async function onDismissOnePending(row: PendingReplenishItem | { local_sku: string }) {
  if (pendingDismissBusy.value) return
  const sku = row.local_sku
  const okConfirm = window.confirm(
    `确认将「${sku}」标记为已补货？\n将从待补清单移除，不会调用 TikTok API。`,
  )
  if (!okConfirm) return
  pendingDismissBusy.value = true
  try {
    const r = await api.oversellPendingReplenishDismiss({ local_skus: [sku] })
    if (pendingDetail.value?.local_sku === sku) {
      closePendingDetail()
    }
    await refreshPendingAfterDismiss(r.cleared)
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '标记已补货失败')
  } finally {
    pendingDismissBusy.value = false
  }
}

async function openPendingDetail(row: PendingReplenishItem) {
  pendingDetailOpen.value = true
  pendingDetailLoading.value = true
  pendingDetail.value = null
  try {
    pendingDetail.value = await api.oversellPendingReplenishDetail(row.local_sku)
  } catch (e) {
    flashErr(e instanceof Error ? e.message : '加载链接明细失败')
    pendingDetailOpen.value = false
  } finally {
    pendingDetailLoading.value = false
  }
}

function closePendingDetail() {
  pendingDetailOpen.value = false
  pendingDetail.value = null
}

async function openPendingModal() {
  pendingModalOpen.value = true
  pendingFilterDraft.value = pendingFilterQ.value
  pendingView.value = 'list'
  pendingExecuteFilter.value = 'not_executed'
  pendingAttemptStart.value = ''
  pendingAttemptEnd.value = ''
  pendingHistoryStart.value = ''
  pendingHistoryEnd.value = ''
  pendingHistoryPage.value = 1
  await refreshPendingModalData()
}

function closePendingModal() {
  pendingModalOpen.value = false
  closePendingDetail()
}

async function onExecutePendingReplenish() {
  if (pendingExecuteBusy.value || stockJobActive.value || stockSyncBusy.value) return
  if (pendingView.value === 'history') return
  const n = pendingExecuteEligibleCount.value
  if (!n) {
    flashErr(
      pendingTotal.value
        ? `当前「${pendingExecuteFilterLabel.value}」下没有可补货 SKU（需标记库存≥原蓝舸×倍数）`
        : '当前没有待补货 SKU',
    )
    return
  }
  const scopeTotal = pendingAttemptFilterActive.value
    ? pendingTotal.value
    : pendingExecuteFilter.value === 'executed'
      ? pendingExecutedAll.value
      : pendingExecuteFilter.value === 'all'
        ? pendingTotalAll.value
        : pendingNotExecutedAll.value
  const skipNote =
    scopeTotal > n
      ? `\n当前 Tab 共 ${scopeTotal} 个 SKU，其中 ${scopeTotal - n} 个涨幅未达倍数不参与。`
      : ''
  const searchNote = pendingFilterQ.value
    ? `\nSKU 筛选：「${pendingFilterQ.value}」。`
    : ''
  const attemptNote = pendingAttemptFilterActive.value
    ? `\n执行日：${pendingAttemptRangeLabel.value}（北京）。`
    : ''
  const okConfirm = window.confirm(
    `确认对「${pendingExecuteFilterLabel.value}」范围内 ${n} 个可补货 SKU 推送 TikTok？${searchNote}${attemptNote}${skipNote}\n执行前将拉蓝舸实时库存并重算增量。仍受 DRY_RUN 约束。`,
  )
  if (!okConfirm) return
  pendingExecuteBusy.value = true
  stockSyncMsg.value = null
  try {
    const r = await api.oversellPendingReplenishExecute({
      execute_filter: pendingExecuteFilter.value,
      q: pendingFilterQ.value || undefined,
      ...pendingAttemptListParams(),
    })
    applyStockJob(r.job)
    stockSyncBusy.value = true
    stockSyncMsg.value = `已提交待补货推送 #${r.job_id}（完成后将刷新清单与执行状态）`
    clearTodoHint()
    startStockJobPoll()
  } catch (e) {
    if (e instanceof ApiRequestError && e.status === 409) {
      const data = e.data as { job?: StockSyncJob | null } | undefined
      if (data?.job) {
        applyStockJob(data.job)
        startStockJobPoll()
        flashErr(e.message || '已有任务进行中')
        return
      }
    }
    flashErr(e instanceof Error ? e.message : '待补货推送失败')
  } finally {
    pendingExecuteBusy.value = false
  }
}

onMounted(() => {
  applyTodoRouteHint()
  void loadAll()
  void refreshStockJob()
  statusTimer = setInterval(() => {
    void refreshJobStatus()
  }, 15_000)
})

watch(
  () => [route.query.sync_failed, route.query.job_id, route.query.source, route.query.pending_replenish],
  () => applyTodoRouteHint(),
)

watch([pendingHistoryPage, pendingHistoryPageSize], () => {
  void onPendingHistoryPageChange()
})

onUnmounted(() => {
  if (statusTimer) clearInterval(statusTimer)
  stopStockJobPoll()
})
</script>

<template>
  <div class="oversell">
    <header class="hero hero-dark accent-amber fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · Inventory Guard</p>
        <h1>防超卖看板</h1>
        <p class="hero-desc">
          真库存 × 加权日销看可卖天数。销量标签自动计算；清尾 / 断货中为运营手动状态。断货中最多自动调一次库存，之后静默，直到补货到货或人工取消。
        </p>
      </div>
      <div class="hero-right">
        <MexicoClock />
        <div class="hero-badges">
          <span
            class="status-badge"
            :class="pollingOn ? 'is-live' : 'is-idle'"
          >
            <i class="pulse" aria-hidden="true" />
            {{ pollingOn ? '轮询运行中' : '轮询未启动' }}
          </span>
          <span v-if="status?.dry_run" class="status-badge is-dry">DRY_RUN</span>
        </div>
      </div>
      <div class="hero-glow" aria-hidden="true" />
    </header>

    <div v-if="todoHint" class="banner-todo-hint fade-up" role="status">
      {{ todoHint }}
      <button type="button" @click="clearTodoHint">知道了</button>
    </div>

    <p v-if="loading && !metrics.length && !summary" class="muted loading-hint fade-up">
      加载中…
    </p>

    <template v-else>
      <section class="job-card fade-up fade-up-d1" aria-label="定时任务">
        <div class="job-top">
          <div class="section-label tight">
            <h2>定时巡检</h2>
            <span class="muted">{{ job?.loop_mode || 'Beat 周期任务' }}</span>
          </div>
          <div class="job-actions">
            <span class="job-pill" :class="jobTone(job?.label)">{{ job?.label || '未知' }}</span>
            <RouterLink class="btn btn-sm btn-ghost-solid" to="/app/tiktok/oversell/skus">
              SKU链接详情
            </RouterLink>
            <button
              v-if="isSuperAdmin"
              type="button"
              class="btn btn-sm btn-ghost-solid"
              @click="openRules"
            >
              超卖配置
            </button>
            <template v-if="isSuperAdmin">
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid pending-replenish-btn"
                :disabled="stockSyncBusy || stockJobActive"
                @click="openPendingModal"
              >
                待补货清单
                <span v-if="(summary?.pending_replenish_count ?? 0) > 0" class="pending-badge">
                  {{ summary?.pending_replenish_count }}
                </span>
              </button>
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="stockSyncBusy || stockJobActive || jobBusy"
                @click="onSyncLangexStock"
              >
                {{ stockJobActive || stockSyncBusy ? '同步中…' : '刷新蓝舸库存' }}
              </button>
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="stockSyncBusy || stockJobActive || jobBusy"
                @click="onSyncLingxingStock"
              >
                {{ stockJobActive || stockSyncBusy ? '同步中…' : '刷新领星库存' }}
              </button>
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="stockSyncBusy || stockJobActive || jobBusy"
                @click="onSyncXinhongStock"
              >
                {{ stockJobActive || stockSyncBusy ? '同步中…' : '刷新芯宏库存' }}
              </button>
              <button
                v-if="stockJobActive"
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="stockCancelBusy"
                @click="onCancelStockJob"
              >
                {{
                  stockCancelBusy
                    ? '处理中…'
                    : stockJob?.cancel_requested
                      ? '再点强制结束'
                      : '取消同步'
                }}
              </button>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="jobBusy || pollingOn"
                @click="onStartPoll"
              >
                {{ jobBusy && !pollingOn ? '启动中…' : '开始轮询' }}
              </button>
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="jobBusy || !pollingOn"
                @click="onStopPoll"
              >
                {{ jobBusy && pollingOn ? '停止中…' : '停止轮询' }}
              </button>
            </template>
          </div>
        </div>
        <p class="job-hint">{{ job?.hint || status?.dry_run_note }}</p>
        <p v-if="jobMsg" class="job-ok-text">{{ jobMsg }}</p>
        <p v-if="stockSyncMsg" class="job-ok-text">{{ stockSyncMsg }}</p>
        <div
          v-if="
            stockJob &&
            (stockJobActive ||
              stockJob.status === 'failed' ||
              stockJob.status === 'succeeded' ||
              stockJob.status === 'cancelled')
          "
          class="stock-progress"
        >
          <div class="stock-progress-meta">
            <span>
              {{ stockPhaseLabel }} · {{ stockJob.message || stockJob.status }}
            </span>
            <span>
              <template v-if="stockJob.total_units > 0">
                {{ stockJob.done_units }}/{{ stockJob.total_units }} ·
              </template>
              {{ stockProgressPct }}%
            </span>
          </div>
          <div class="stock-progress-bar" aria-hidden="true">
            <i :style="{ width: stockProgressPct + '%' }"></i>
          </div>
        </div>
        <div class="job-grid">
          <div class="job-cell">
            <span class="stat-label">间隔</span>
            <strong>{{ job?.poll_interval_minutes ?? '—' }} <em>分钟</em></strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">最近开始</span>
            <strong class="mono small">{{ fmtTime(job?.last_start) }}</strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">最近结束</span>
            <strong class="mono small">{{ fmtTime(job?.last_end) }}</strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">耗时</span>
            <strong>{{ job?.last_duration_sec ? `${job.last_duration_sec}s` : '—' }}</strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">结果</span>
            <strong>{{ job?.last_status || '—' }}</strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">模式</span>
            <strong>{{ status?.dry_run ? '演练' : '实改' }}</strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">蓝舸库存同步</span>
            <strong class="mono small">{{ fmtTime(summary?.stock_synced_at) }}</strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">本地库存快照</span>
            <strong>{{ (summary?.stock_sku_total ?? 0).toLocaleString() }}</strong>
          </div>
        </div>
        <p v-if="job?.last_error" class="job-error">{{ job.last_error }}</p>
        <p class="job-cmd muted">
          多店订单入库并发按店铺数动态估算（约一半，受本机 CPU 上限约束）；手动清尾与软告警不刷消息，仅紧急 / 强告警 / 升级等待确认。
          「SKU 总数」为指标表行数；「刷新蓝舸库存」发现真增量会进入「待补货清单」，确认后再单独执行补货。需 Celery Worker。
        </p>
      </section>

      <section v-if="!summary" class="muted loading-hint fade-up" aria-label="摘要加载">
        摘要加载中…
      </section>
      <section v-else class="kpi-strip fade-up fade-up-d1" aria-label="摘要">
        <article class="kpi accent-blue">
          <span class="kpi-label">SKU 总数</span>
          <strong class="kpi-value">{{ summary.sku_total.toLocaleString() }}</strong>
          <span class="kpi-foot">指标表 · 库存快照 {{ (summary.stock_sku_total ?? 0).toLocaleString() }}</span>
        </article>
        <article class="kpi accent-amber">
          <span class="kpi-label">低库存 ≤{{ summary.low_stock_threshold }}</span>
          <strong class="kpi-value">{{ summary.low_stock_count.toLocaleString() }}</strong>
          <span class="kpi-foot">待补货 {{ summary?.pending_replenish_count ?? 0 }} · 需关链等</span>
        </article>
        <article class="kpi accent-clear">
          <span class="kpi-label">清尾中</span>
          <strong class="kpi-value">{{ (summary.clearance_count ?? 0).toLocaleString() }}</strong>
          <span class="kpi-foot">运营手动标记</span>
        </article>
        <article class="kpi accent-stockout">
          <span class="kpi-label">断货中</span>
          <strong class="kpi-value">{{ (summary.stockout_count ?? 0).toLocaleString() }}</strong>
          <span class="kpi-foot">最多自动调一次库存</span>
        </article>
        <article class="kpi accent-slate">
          <span class="kpi-label">待映射</span>
          <strong class="kpi-value">{{ summary.pending_map_count.toLocaleString() }}</strong>
          <span class="kpi-foot">缺 Tracking 映射</span>
        </article>
        <article class="kpi accent-blue">
          <span class="kpi-label">未支付预占</span>
          <strong class="kpi-value">{{ summary.unpaid_reserved_count.toLocaleString() }}</strong>
          <span class="kpi-foot">已占真库存</span>
        </article>
        <article class="kpi accent-slate">
          <span class="kpi-label">未支付待字典</span>
          <strong class="kpi-value">{{ summary.unpaid_pending_count.toLocaleString() }}</strong>
          <span class="kpi-foot">待 SKU 字典</span>
        </article>
      </section>

      <section class="tag-row fade-up fade-up-d2">
        <button
          v-for="item in salesTagCounts"
          :key="item.tag"
          type="button"
          class="tag-chip"
          :class="[
            { active: salesTag === item.tag && !clearanceOnly && !stockoutOnly },
            tagChipTone(item.tag),
          ]"
          @click="toggleTag(item.tag)"
        >
          {{ item.tag }}
          <span class="tag-count">{{ item.count }}</span>
        </button>
        <button
          type="button"
          class="tag-chip tag-chip-clearance"
          :class="{ active: clearanceOnly }"
          @click="toggleClearanceFilter"
        >
          清尾中
          <span class="tag-count">{{ summary.clearance_count ?? 0 }}</span>
        </button>
        <button
          type="button"
          class="tag-chip tag-chip-stockout"
          :class="{ active: stockoutOnly }"
          @click="toggleStockoutFilter"
        >
          断货中
          <span class="tag-count">{{ summary.stockout_count ?? 0 }}</span>
        </button>
      </section>

      <section class="panel fade-up fade-up-d2">
        <div class="panel-toolbar">
          <div class="section-label tight">
            <h2>SKU 指标</h2>
            <span class="muted">共 {{ total }} 条</span>
          </div>
          <div class="filters">
            <label class="field compact">
              <span>销量标签</span>
              <select
                v-model="salesTag"
                aria-label="销量标签"
                @change="clearanceOnly = false; stockoutOnly = false"
              >
                <option v-for="t in tagFilters" :key="t || 'all'" :value="t">
                  {{ t || '全部' }}
                </option>
              </select>
            </label>
            <label class="field compact">
              <span>产品标签</span>
              <select v-model="productTag" aria-label="产品标签">
                <option value="">全部</option>
                <option v-for="t in productTagOptions" :key="t" :value="t">
                  {{ t }}
                </option>
              </select>
            </label>
            <form class="search" @submit="onSearch">
              <input
                v-model="qDraft"
                placeholder="搜索 local_sku"
                aria-label="搜索 SKU"
              />
              <button type="submit" class="btn btn-primary btn-sm">搜索</button>
            </form>
          </div>
        </div>

        <div class="table-wrap" :class="{ 'is-loading': tableLoading }">
          <table>
            <thead>
              <tr>
                <th>Local SKU</th>
                <th class="num-col">
                  <button
                    type="button"
                    class="th-sort"
                    :class="{ active: sortKey === 'avail' || sortKey === '-avail' }"
                    @click="toggleMetricSort('avail')"
                  >
                    {{ metricSortLabel('avail', 'Avail') }}
                  </button>
                </th>
                <th class="num-col">
                  <button
                    type="button"
                    class="th-sort"
                    :class="{ active: sortKey === 'v' || sortKey === '-v' }"
                    @click="toggleMetricSort('v')"
                  >
                    {{ metricSortLabel('v', '日销 V') }}
                  </button>
                </th>
                <th class="num-col">
                  <button
                    type="button"
                    class="th-sort"
                    :class="{ active: sortKey === 'days_left' || sortKey === '-days_left' }"
                    @click="toggleMetricSort('days_left')"
                  >
                    {{ metricSortLabel('days_left', '可卖天') }}
                  </button>
                </th>
                <th>销量标签</th>
                <th>产品标签</th>
                <th>清尾</th>
                <th>断货</th>
                <th>生命周期</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="metrics.length === 0">
                <td colspan="9" class="empty muted">暂无数据</td>
              </tr>
              <tr v-for="m in metrics" :key="m.canonical_sku || m.local_sku">
                <td class="mono sku">
                  <template v-if="(m.community_members?.length || 0) > 1">
                    <div class="sku-community" :title="m.community_members!.join(' / ')">
                      <span
                        v-for="(sku, idx) in m.community_members"
                        :key="sku"
                        class="sku-community-item"
                      >
                        <span v-if="idx > 0" class="sku-community-sep">/</span>
                        {{ sku }}
                      </span>
                    </div>
                    <div class="sku-community-hint muted">共同体 {{ m.community_members!.length }} 个 SKU</div>
                  </template>
                  <template v-else>{{ m.local_sku }}</template>
                  <template v-if="(m.combo_bundles?.length || 0) > 0">
                    <div
                      v-for="(cb, cbi) in m.combo_bundles"
                      :key="`${m.local_sku}-cb-${cbi}`"
                      class="sku-combo-hint muted"
                      :title="(cb.seller_examples || []).join('\n')"
                    >
                      组合 {{ cb.members.join('+') }} · 捆绑可售 {{ cb.bundle_avail }}（仅组合链）
                      <template v-if="cb.bottleneck">
                        · 瓶颈 {{ cb.bottleneck }}
                      </template>
                    </div>
                  </template>
                </td>
                <td class="num-col">{{ m.avail ?? '—' }}</td>
                <td class="num-col">{{ fmtNum(m.v, 2) }}</td>
                <td
                  class="num-col days"
                  :class="daysTone(m.days_left)"
                >
                  {{ fmtNum(m.days_left, 1) }}
                </td>
                <td>
                  <span :class="tagClass(m.sales_tag)">{{ m.sales_tag || '—' }}</span>
                </td>
                <td>
                  <span
                    class="product-tag"
                    :class="{ muted: !m.product_tag || m.product_tag === '未匹配' }"
                  >
                    {{ m.product_tag || '未匹配' }}
                  </span>
                </td>
                <td>
                  <button
                    type="button"
                    class="clearance-toggle"
                    :class="{ on: m.is_clearance }"
                    :disabled="clearanceBusy === m.local_sku"
                    :title="m.is_clearance ? '取消清尾状态' : '标记为即将清尾'"
                    @click="toggleClearance(m)"
                  >
                    {{ m.is_clearance ? '清尾中' : '标记' }}
                  </button>
                </td>
                <td>
                  <button
                    type="button"
                    class="stockout-toggle"
                    :class="{
                      on: m.is_stockout,
                      adjusted: m.is_stockout && m.stockout_adjusted,
                    }"
                    :disabled="stockoutBusy === m.local_sku"
                    :title="
                      m.is_stockout
                        ? m.stockout_adjusted
                          ? '断货中（已调过库存，点击取消）'
                          : '断货中（待调一次库存，点击取消）'
                        : '标记为断货中：最多自动调一次库存后静默'
                    "
                    @click="toggleStockout(m)"
                  >
                    <template v-if="!m.is_stockout">标记</template>
                    <template v-else-if="m.stockout_adjusted">已调</template>
                    <template v-else>待调</template>
                  </button>
                </td>
                <td>
                  <span class="life-chip">{{ m.life_tag || '—' }}</span>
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

      <div class="two-col fade-up fade-up-d3">
        <section class="panel side-panel">
          <div class="section-label">
            <h2>最近建议动作</h2>
            <span class="muted">最新 {{ actions.length }} 条</span>
          </div>
          <ul class="action-list">
            <li v-if="actions.length === 0" class="muted empty-li">暂无动作日志</li>
            <li v-for="a in actions" :key="a.id">
              <div class="action-top">
                <span class="mono">{{ a.local_sku }}</span>
                <span :class="tagClass(a.sales_tag)">{{ a.level || a.sales_tag }}</span>
              </div>
              <p>
                <strong>{{ a.action }}</strong>
                <template v-if="a.detail"> — {{ a.detail }}</template>
              </p>
            </li>
          </ul>
        </section>

        <section class="panel side-panel">
          <div class="section-label">
            <h2>系统状态</h2>
            <span class="muted">游标 / 说明</span>
          </div>
          <template v-if="status">
            <p class="status-note">{{ status.dry_run_note }}</p>
            <dl class="cursor-list side-scroll">
              <p v-if="Object.keys(status.cursors).length === 0" class="muted">暂无游标</p>
              <div v-for="(v, k) in status.cursors" :key="k" class="cursor-row">
                <dt>{{ k }}</dt>
                <dd class="mono">{{ v || '—' }}</dd>
              </div>
            </dl>
          </template>
        </section>
      </div>
    </template>

    <div
      v-if="pendingModalOpen"
      class="rule-mask"
      role="dialog"
      aria-modal="true"
      aria-labelledby="pending-replenish-title"
      @click.self="closePendingModal"
    >
      <div class="rule-modal pending-modal">
        <header class="rule-head">
          <div>
            <h2 id="pending-replenish-title">待补货清单</h2>
            <p class="muted rule-sub">
              蓝舸库存相对上次同步上涨后打标。仅<strong>标记时库存 ≥ 原蓝舸 × 倍数</strong>（默认 2.1，规则设置可改）的 SKU 可执行补货；未达标仍展示但标注「不参与补货」。推送量仍为 to−from。
            </p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost-solid" @click="closePendingModal">
            关闭
          </button>
        </header>

        <div class="pending-table-wrap" :class="{ 'is-loading': pendingLoading }">
          <div class="pending-toolbar">
            <div class="pending-segments" role="tablist" aria-label="待补货视图">
              <button
                type="button"
                role="tab"
                class="pending-seg-btn"
                :class="{ active: pendingView === 'list' && pendingExecuteFilter === 'not_executed' }"
                @click="setPendingExecuteFilter('not_executed')"
              >
                未执行
                <span class="pending-seg-count">{{ pendingNotExecutedAll }}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="pending-seg-btn"
                :class="{ active: pendingView === 'list' && pendingExecuteFilter === 'executed' }"
                @click="setPendingExecuteFilter('executed')"
              >
                已执行仍待补
                <span class="pending-seg-count">{{ pendingExecutedAll }}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="pending-seg-btn"
                :class="{ active: pendingView === 'history' }"
                @click="setPendingView('history')"
              >
                执行记录
                <span class="pending-seg-count">{{ pendingHistoryTotal }}</span>
              </button>
            </div>
            <form class="pending-search" @submit.prevent="searchPendingFilter">
              <input
                v-model="pendingFilterDraft"
                type="search"
                :placeholder="pendingView === 'history' ? '筛选执行记录 SKU' : '筛选 SKU'"
                :aria-label="pendingView === 'history' ? '筛选执行记录 SKU' : '筛选待补 SKU'"
              />
              <button type="submit" class="btn btn-sm btn-primary">筛选</button>
              <button
                v-if="pendingFilterQ"
                type="button"
                class="btn btn-sm btn-ghost-solid"
                @click="clearPendingFilter"
              >
                清除
              </button>
            </form>
            <DateRangePicker
              v-if="pendingView === 'list' && pendingExecuteFilter === 'executed'"
              v-model:start="pendingAttemptStart"
              v-model:end="pendingAttemptEnd"
              label="执行日"
              placeholder="按标记执行日筛选"
              calendar-tz="beijing"
              compact
              clearable
              :max="bjToday"
              @change="onPendingAttemptRangeChange"
            />
            <DateRangePicker
              v-if="pendingView === 'history'"
              v-model:start="pendingHistoryStart"
              v-model:end="pendingHistoryEnd"
              label="执行时间"
              placeholder="按北京日筛选执行记录"
              calendar-tz="beijing"
              compact
              clearable
              :max="bjToday"
              @change="onPendingHistoryRangeChange"
            />
            <p v-if="pendingView === 'list'" class="muted pending-summary">
              待补 {{ pendingTotalAll }} 个 SKU
              <template v-if="!pendingTotalAll && !pendingLoading">
                · 清单为空时可查看「执行记录」
              </template>
              <template v-if="pendingEligibleAll !== pendingTotalAll">
                · 可补货 {{ pendingEligibleAll }} 个
              </template>
              <template v-if="pendingExecuteFilter === 'not_executed'">
                · 未执行 {{ pendingNotExecutedAll }} 个，可补货 {{ pendingEligibleNotExecutedAll }} 个
              </template>
              <template v-else-if="pendingExecuteFilter === 'executed'">
                <template v-if="pendingAttemptFilterActive">
                  · 执行日 {{ pendingAttemptRangeLabel }} 匹配 {{ pendingTotal }} 个，可补货
                  {{ pendingEligibleTotal }} 个
                </template>
                <template v-else>
                  · 已执行仍待补 {{ pendingExecutedAll }} 个，可补货 {{ pendingEligibleExecutedAll }} 个
                </template>
              </template>
              <template
                v-if="pendingFilterQ && !(pendingExecuteFilter === 'executed' && pendingAttemptFilterActive)"
              >
                · 筛选「{{ pendingFilterQ }}」匹配 {{ pendingTotal }} 个
              </template>
              <template
                v-else-if="
                  pendingFilterQ && pendingExecuteFilter === 'executed' && pendingAttemptFilterActive
                "
              >
                · SKU「{{ pendingFilterQ }}」在上述范围内
              </template>
            </p>
            <p v-else class="muted pending-summary">
              <template v-if="pendingHistoryFilterActive">
                执行时间 {{ pendingHistoryRangeLabel }} 共 {{ pendingHistoryTotal }} 条
              </template>
              <template v-else>
                共 {{ pendingHistoryTotal }} 条执行记录（按时间倒序，同一 SKU 可有多条）
              </template>
              <template v-if="pendingFilterQ">
                · SKU「{{ pendingFilterQ }}」
              </template>
            </p>
          </div>
          <table v-if="pendingView === 'history'" class="pending-table">
            <thead>
              <tr>
                <th>执行时间</th>
                <th>SKU</th>
                <th>结果</th>
                <th>+Δ</th>
                <th>原→标记</th>
                <th>链接</th>
                <th>任务</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!pendingHistoryItems.length">
                <td colspan="8" class="muted">{{ pendingLoading ? '加载中…' : '无匹配记录' }}</td>
              </tr>
              <tr v-for="row in pendingHistoryItems" :key="row.id">
                <td class="muted small">
                  {{ row.executed_at ? formatBeijingTime(row.executed_at) : '—' }}
                </td>
                <td class="mono">{{ row.local_sku }}</td>
                <td>
                  <span :class="pendingAttemptClass(row.status)">{{ pendingAttemptLabel(row.status) }}</span>
                  <span v-if="row.dry_run" class="muted small block">DRY_RUN</span>
                </td>
                <td>{{ row.delta != null ? `+${row.delta}` : '—' }}</td>
                <td class="small">
                  {{ row.from_langex ?? '—' }} → {{ row.to_langex ?? '—' }}
                </td>
                <td>{{ row.success_link_count ?? '—' }}</td>
                <td class="mono small">{{ row.job_id ? `#${row.job_id}` : '—' }}</td>
                <td class="small muted" :title="row.message || undefined">
                  {{ row.message || '—' }}
                </td>
              </tr>
            </tbody>
          </table>
          <Pagination
            v-if="pendingView === 'history'"
            v-model:page="pendingHistoryPage"
            v-model:page-size="pendingHistoryPageSize"
            class="pending-history-pager"
            :total="pendingHistoryTotal"
            :page-size-options="[10, 20, 50, 100]"
          />
          <table v-else-if="pendingView === 'list'" class="pending-table">
            <thead>
              <tr>
                <th>SKU</th>
                <th>原蓝舸</th>
                <th>标记时</th>
                <th>当前蓝舸</th>
                <th>待补 +Δ</th>
                <th>补货</th>
                <th>最近执行</th>
                <th>标记时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!pendingItems.length">
                <td colspan="9" class="muted">
                  {{
                    pendingLoading
                      ? '加载中…'
                      : pendingTotalAll
                        ? '无匹配 SKU'
                        : '当前没有待补货 SKU；可先「刷新蓝舸库存」同步真库存，或查看「执行记录」。'
                  }}
                </td>
              </tr>
              <tr
                v-for="row in pendingItems"
                :key="row.local_sku"
                :class="{ 'pending-ineligible': row.replenish_eligible === false }"
              >
                <td class="mono">{{ row.local_sku }}</td>
                <td>{{ row.from_langex }}</td>
                <td>{{ row.to_langex }}</td>
                <td>{{ row.current_langex }}</td>
                <td><strong>+{{ row.delta }}</strong></td>
                <td>
                  <span
                    v-if="row.replenish_eligible !== false"
                    class="pending-tag eligible"
                  >可补货</span>
                  <span
                    v-else
                    class="pending-tag ineligible"
                    :title="row.replenish_note || '不参与补货'"
                  >不参与补货</span>
                </td>
                <td class="pending-attempt">
                  <template v-if="row.attempt_status">
                    <span
                      :class="pendingAttemptClass(row.attempt_status)"
                      :title="row.attempt_msg || undefined"
                    >{{ pendingAttemptLabel(row.attempt_status) }}</span>
                    <span v-if="row.attempt_at" class="muted small block">
                      {{ formatBeijingTime(row.attempt_at) }}
                    </span>
                  </template>
                  <span v-else class="muted">—</span>
                </td>
                <td class="muted small">
                  {{ row.marked_at ? formatBeijingTime(row.marked_at) : '—' }}
                </td>
                <td class="pending-actions">
                  <button
                    type="button"
                    class="btn btn-sm btn-ghost-solid"
                    @click="openPendingDetail(row)"
                  >
                    详情
                  </button>
                  <button
                    type="button"
                    class="btn btn-sm btn-ghost-solid"
                    :disabled="pendingDismissBusy"
                    @click="onDismissOnePending(row)"
                  >
                    删除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <footer class="rule-foot">
          <button
            type="button"
            class="btn btn-sm btn-ghost-solid"
            :disabled="pendingLoading"
            @click="onRefreshPendingPanel"
          >
            {{
              pendingLoading
                ? '刷新中…'
                : pendingView === 'history'
                  ? '刷新记录'
                  : '刷新清单'
            }}
          </button>
          <button
            type="button"
            class="btn btn-sm btn-ghost-solid"
            :disabled="!pendingTotalAll || pendingDismissBusy || pendingExecuteBusy"
            @click="onDismissAllPending"
          >
            {{ pendingDismissBusy ? '处理中…' : `一键已补货（${pendingTotalAll}）` }}
          </button>
          <button
            v-if="pendingView === 'list'"
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="
              !pendingExecuteEligibleCount ||
              pendingExecuteBusy ||
              stockJobActive ||
              stockSyncBusy
            "
            @click="onExecutePendingReplenish"
          >
            {{
              pendingExecuteBusy
                ? '提交中…'
                : `执行补货·${pendingExecuteFilterLabel}（${pendingExecuteEligibleCount} SKU）`
            }}
          </button>
        </footer>
      </div>
    </div>

    <div
      v-if="pendingDetailOpen"
      class="rule-mask pending-detail-mask"
      role="dialog"
      aria-modal="true"
      aria-labelledby="pending-detail-title"
      @click.self="closePendingDetail"
    >
      <div class="rule-modal pending-detail-modal">
        <header class="rule-head">
          <div>
            <h2 id="pending-detail-title">补货链接明细</h2>
            <p v-if="pendingDetail" class="muted rule-sub">
              {{ pendingDetail.local_sku }} · 每条链接虚拟库存 +{{ pendingDetail.delta }}
              · 共 {{ pendingDetail.link_count }} 条
              <template v-if="pendingDetail.replenish_eligible === false">
                · {{ pendingDetail.replenish_note || '不参与补货' }}
              </template>
            </p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost-solid" @click="closePendingDetail">
            关闭
          </button>
        </header>
        <p v-if="pendingDetailLoading" class="muted pending-body-pad">加载中…</p>
        <div v-else-if="pendingDetail" class="pending-table-wrap">
          <table class="pending-table">
            <thead>
              <tr>
                <th>店铺</th>
                <th>本地 SKU</th>
                <th>卖家 SKU</th>
                <th>商品 ID</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!pendingDetail.links.length">
                <td colspan="4" class="muted">无可推送链接</td>
              </tr>
              <tr v-for="(lk, i) in pendingDetail.links" :key="`${lk.shop_id}-${lk.product_id}-${i}`">
                <td class="mono small">{{ lk.shop_id }}</td>
                <td class="mono small">{{ lk.local_sku }}</td>
                <td class="mono small">{{ lk.seller_sku || '—' }}</td>
                <td class="mono small">{{ lk.product_id || '—' }}</td>
              </tr>
            </tbody>
          </table>
          <p
            v-if="pendingDetail.incomplete_count || pendingDetail.rejected_cross_community_count"
            class="muted pending-detail-foot"
          >
            另：缺 ID 跳过 {{ pendingDetail.incomplete_count }} 条，共同体剔除
            {{ pendingDetail.rejected_cross_community_count }} 条
          </p>
        </div>
        <footer v-if="pendingDetail" class="rule-foot">
          <button
            type="button"
            class="btn btn-sm btn-ghost-solid"
            :disabled="pendingDismissBusy"
            @click="onDismissOnePending(pendingDetail)"
          >
            标记已补货（删除）
          </button>
        </footer>
      </div>
    </div>

    <div
      v-if="ruleOpen"
      class="rule-mask"
      role="dialog"
      aria-modal="true"
      aria-labelledby="rule-title"
      @click.self="closeRules"
    >
      <div class="rule-modal">
        <header class="rule-head">
          <div>
            <h2 id="rule-title">防超卖配置</h2>
            <p class="muted rule-sub">
              {{ ruleSummary || '调整销量标签与防超卖动作阈值；保存后立即写入，下一轮巡检生效。' }}
            </p>
          </div>
          <button
            type="button"
            class="btn btn-sm btn-ghost-solid"
            :disabled="ruleSaving"
            @click="closeRules"
          >
            关闭
          </button>
        </header>

        <div v-if="ruleError" class="banner-error rule-banner" role="alert">
          {{ ruleError }}
        </div>

        <p v-if="ruleLoading" class="muted rule-body">加载中…</p>
        <div v-else class="rule-body">
          <label class="rule-note">
            备注
            <input
              v-model="ruleNote"
              type="text"
              maxlength="255"
              :disabled="!isSuperAdmin || ruleSaving"
              placeholder="可选：本次调整说明"
            />
          </label>

          <section
            v-for="g in ruleGroups"
            :key="g.id"
            class="rule-group"
          >
            <h3>{{ g.label }}</h3>
            <div class="rule-grid">
              <label v-for="f in fieldsOfGroup(g.id)" :key="f.key">
                <span>{{ f.label }}</span>
                <small class="muted">{{ f.hint }}</small>
                <template v-if="f.type === 'bool'">
                  <select
                    :value="ruleDraft[f.key] ? '1' : '0'"
                    :disabled="!isSuperAdmin || ruleSaving"
                    @change="
                      ruleDraft[f.key] =
                        ($event.target as HTMLSelectElement).value === '1'
                    "
                  >
                    <option value="1">是 / 开启</option>
                    <option value="0">否 / 关闭</option>
                  </select>
                </template>
                <textarea
                  v-else-if="f.type === 'string' && f.key === 'FEISHU_NOTIFY_USERNAMES'"
                  :value="String(ruleDraft[f.key] ?? '')"
                  rows="3"
                  :disabled="!isSuperAdmin || ruleSaving"
                  placeholder="多个用户名用逗号或换行，须与飞书员工姓名一致"
                  @input="
                    ruleDraft[f.key] = (
                      $event.target as HTMLTextAreaElement
                    ).value
                  "
                />
                <input
                  v-else-if="f.type === 'string'"
                  :value="String(ruleDraft[f.key] ?? '')"
                  :type="f.secret ? 'password' : 'text'"
                  autocomplete="off"
                  :disabled="!isSuperAdmin || ruleSaving"
                  @input="
                    ruleDraft[f.key] = (
                      $event.target as HTMLInputElement
                    ).value
                  "
                />
                <input
                  v-else
                  v-model.number="ruleDraft[f.key]"
                  type="number"
                  step="any"
                  :min="f.min"
                  :max="f.max"
                  :disabled="!isSuperAdmin || ruleSaving"
                />
              </label>
            </div>
            <div v-if="g.id === 'feishu'" class="feishu-dir-box">
              <p class="muted">
                通讯录缓存：
                {{ feishuDir?.user_count ?? 0 }} 人
                ·
                {{ feishuDir?.fresh ? '有效' : '已过期/未同步' }}
                · 同步于
                {{
                  feishuDir?.synced_at
                    ? formatBeijingTime(feishuDir.synced_at)
                    : '—'
                }}
              </p>
              <p v-if="feishuDir?.last_error" class="muted">
                上次错误：{{ feishuDir.last_error }}
              </p>
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="feishuDirRefreshing || ruleSaving || ruleLoading"
                @click="onRefreshFeishuDirectory"
              >
                {{
                  feishuDirRefreshing ? '刷新中…' : '立即刷新通讯录'
                }}
              </button>
            </div>
            <div v-if="g.id === 'catalog' && productCatalog" class="feishu-dir-box">
              <p class="muted">
                当前 Beat 计划：{{ productCatalog.configured_full_schedule || '—' }}
                <template v-if="productCatalog.full?.live_schedule">
                  · 已注册 {{ productCatalog.full.live_schedule }}
                </template>
              </p>
              <p class="muted">
                全量任务：
                {{ productCatalog.full?.enabled ? '已启用' : '已关闭' }}
                · 上次运行
                {{
                  productCatalog.full?.last_run_at
                    ? formatBeijingTime(productCatalog.full.last_run_at)
                    : '—'
                }}
                · 在售链接 {{ productCatalog.listing_count ?? '—' }} /
                已匹配 {{ productCatalog.matched_count ?? '—' }}
              </p>
              <p class="muted">
                最近同步：
                {{ productCatalog.sync_state?.last_mode || '—' }}
                {{
                  productCatalog.sync_state?.last_ok === true
                    ? '成功'
                    : productCatalog.sync_state?.last_ok === false
                      ? '失败'
                      : ''
                }}
                · 全量
                {{
                  productCatalog.sync_state?.last_full_at
                    ? formatBeijingTime(productCatalog.sync_state.last_full_at)
                    : '—'
                }}
                · 增量
                {{
                  productCatalog.sync_state?.last_incremental_at
                    ? formatBeijingTime(productCatalog.sync_state.last_incremental_at)
                    : '—'
                }}
              </p>
              <p v-if="productCatalog.sync_state?.last_error" class="muted">
                上次错误：{{ productCatalog.sync_state.last_error }}
              </p>
            </div>
          </section>

          <p v-if="ruleUpdatedAt || ruleUpdatedBy" class="muted rule-audit">
            最近修改：{{ ruleUpdatedBy || '—' }} ·
            {{ ruleUpdatedAt ? formatBeijingTime(ruleUpdatedAt) : '—' }}
          </p>
        </div>

        <footer class="rule-foot">
          <button
            type="button"
            class="btn btn-sm btn-ghost-solid"
            :disabled="ruleSaving || feishuDirRefreshing"
            @click="closeRules"
          >
            取消
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="ruleLoading || ruleSaving || feishuDirRefreshing"
            @click="saveRules"
          >
            {{ ruleSaving ? '保存中…' : '保存配置' }}
          </button>
        </footer>
      </div>
    </div>
  </div>
</template>

<style src="./Oversell.css"></style>
