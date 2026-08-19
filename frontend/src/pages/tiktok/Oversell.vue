<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import Pagination from '../../components/Pagination.vue'
import MexicoClock from '../../components/MexicoClock.vue'
import {
  api,
  ApiRequestError,
  type ActionItem,
  type OversellRuleConfig,
  type OversellRuleField,
  type OversellStatus,
  type OversellSummary,
  type SkuMetric,
  type StockSyncJob,
} from '../../api/client'
import { useAuth } from '../../stores/auth'
import { formatBeijingTime } from '../../time'

const { isSuperAdmin } = useAuth()

const summary = ref<OversellSummary | null>(null)
const metrics = ref<SkuMetric[]>([])
const actions = ref<ActionItem[]>([])
const status = ref<OversellStatus | null>(null)
const salesTag = ref('')
const clearanceOnly = ref(false)
const stockoutOnly = ref(false)
const q = ref('')
const qDraft = ref('')
const loading = ref(true)
const tableLoading = ref(false)
const error = ref<string | null>(null)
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
/** 刷新蓝舸时是否同时对「增量 SKU」推 TikTok 补货（默认否） */
const stockSyncWithReplenish = ref(false)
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
  const map: Record<string, string> = {
    queued: '排队中',
    fetch: '拉取蓝舸',
    write: '写入本地',
    replenish: '补货推送',
    metrics: '重算指标',
    done: '完成',
  }
  return map[p] || p || '—'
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

const SALES_TAG_ORDER = ['畅销', '正常', '滞销'] as const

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
  error.value = null
  try {
    const r = await api.jobStart(job.value?.poll_interval_minutes || 8)
    jobMsg.value = [r.message, r.hint].filter(Boolean).join('；')
    await refreshJobStatus()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '启动失败'
  } finally {
    jobBusy.value = false
  }
}

async function onStopPoll() {
  jobBusy.value = true
  jobMsg.value = null
  error.value = null
  try {
    const r = await api.jobStop()
    jobMsg.value = r.message
    await refreshJobStatus()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '停止失败'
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

async function onStockJobTerminal(job: StockSyncJob) {
  stopStockJobPoll()
  applyStockJob(job)
  stockSyncBusy.value = false
  if (job.status === 'succeeded') {
    stockSyncMsg.value = job.message || '蓝舸库存同步完成'
    await loadAll()
  } else if (job.status === 'cancelled') {
    stockSyncMsg.value = job.message || '同步已取消'
  } else if (job.status === 'failed') {
    error.value = job.error || job.message || '蓝舸库存同步失败'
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
    error.value = e instanceof Error ? e.message : '取消失败'
  } finally {
    stockCancelBusy.value = false
  }
}

async function onSyncLangexStock() {
  if (stockSyncBusy.value || stockJobActive.value) return
  const withReplenish = stockSyncWithReplenish.value
  const okConfirm = window.confirm(
    withReplenish
      ? '将从蓝舸拉取全量库存并写入本地；对「相对补货水位」的到货量（含中间卖出还原）按店并发补到 TikTok。自动同步不会吃掉待补信号。仍受 DRY_RUN 约束。是否继续？'
      : '将从蓝舸拉取全量库存并写入本地看板（默认不推补货；待补水位保留，之后勾选补货仍可推）。任务在后台执行。是否继续？',
  )
  if (!okConfirm) return
  stockSyncBusy.value = true
  stockSyncMsg.value = null
  error.value = null
  try {
    const r = await api.oversellStockSync({
      recompute: true,
      replenish: withReplenish,
    })
    applyStockJob(r.job)
    stockSyncMsg.value = withReplenish
      ? `已提交同步+增量补货 #${r.job_id}`
      : `已提交蓝舸库存同步 #${r.job_id}（未勾选补货）`
    startStockJobPoll()
  } catch (e) {
    if (e instanceof ApiRequestError && e.status === 409) {
      const data = e.data as { job?: StockSyncJob | null } | undefined
      if (data?.job) {
        applyStockJob(data.job)
        startStockJobPoll()
        error.value = e.message || '已有同步任务进行中'
        return
      }
    }
    stockSyncBusy.value = false
    error.value = e instanceof Error ? e.message : '蓝舸库存同步失败'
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
    error.value = '仅超管可查看防超卖配置'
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
  if (tag.includes('滞销')) return 'pill pill-slow'
  if (tag.includes('clearance') || tag.includes('清尾')) return 'pill pill-clear'
  return 'pill'
}

function tagChipTone(tag: string) {
  if (tag.includes('畅销')) return 'tone-hot'
  if (tag.includes('正常')) return 'tone-normal'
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
}

async function toggleClearance(m: SkuMetric) {
  const next = !m.is_clearance
  clearanceBusy.value = m.local_sku
  error.value = null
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
    error.value = e instanceof Error ? e.message : '设置清尾失败'
  } finally {
    clearanceBusy.value = null
  }
}

async function toggleStockout(m: SkuMetric) {
  const next = !m.is_stockout
  stockoutBusy.value = m.local_sku
  error.value = null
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
    error.value = e instanceof Error ? e.message : '设置断货中失败'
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
      is_clearance: clearanceOnly.value ? true : undefined,
      is_stockout: stockoutOnly.value ? true : undefined,
      q: q.value || undefined,
      page: page.value,
      page_size: pageSize.value,
      sort: sortKey.value,
    })
    metrics.value = m.items
    total.value = m.total
    page.value = m.page
    pageSize.value = m.page_size
  } finally {
    tableLoading.value = false
  }
}

async function loadAll() {
  loading.value = true
  error.value = null
  try {
    await Promise.all([loadMeta(), loadMetrics()])
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function reloadTable() {
  error.value = null
  try {
    await loadMetrics()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  }
}

watch([salesTag, clearanceOnly, stockoutOnly, q, sortKey], () => {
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

onMounted(() => {
  void loadAll()
  void refreshStockJob()
  statusTimer = setInterval(() => {
    void refreshJobStatus()
  }, 15_000)
})

onUnmounted(() => {
  if (statusTimer) clearInterval(statusTimer)
  stopStockJobPoll()
})
</script>

<template>
  <div class="oversell">
    <header class="hero fade-up">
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

    <div v-if="error" class="banner-error fade-up" role="alert">
      {{ error }}
      <span
        v-if="!error.includes('超时')"
        class="muted"
      >
        — 请确认 Django 已在 :8000 运行，且 Vite 代理指向 /api
      </span>
    </div>

    <p v-if="loading && !summary" class="muted loading-hint fade-up">加载中…</p>

    <template v-else-if="summary">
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
              <label class="stock-replenish-opt" title="相对补货水位推送；自动同步只更新本地数量、不抬水位">
                <input
                  v-model="stockSyncWithReplenish"
                  type="checkbox"
                  :disabled="stockSyncBusy || stockJobActive"
                />
                <span>同时推送补货</span>
              </label>
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="stockSyncBusy || stockJobActive || jobBusy"
                @click="onSyncLangexStock"
              >
                {{ stockJobActive || stockSyncBusy ? '同步中…' : '刷新蓝舸库存' }}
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
            <strong class="mono small">{{ fmtTime(summary.stock_synced_at) }}</strong>
          </div>
          <div class="job-cell">
            <span class="stat-label">本地库存快照</span>
            <strong>{{ (summary.stock_sku_total ?? 0).toLocaleString() }}</strong>
          </div>
        </div>
        <p v-if="job?.last_error" class="job-error">{{ job.last_error }}</p>
        <p class="job-cmd muted">
          多店订单入库并发按店铺数动态估算（约一半，受本机 CPU 上限约束）；手动清尾与软告警不刷消息，仅紧急 / 强告警 / 升级等待确认。
          「SKU 总数」为指标表行数；点「刷新蓝舸库存」异步全量对账（默认同步数量；勾选「同时推送补货」才对增量 SKU 推 TikTok）。需 Celery Worker。
        </p>
      </section>

      <section class="kpi-strip fade-up fade-up-d1" aria-label="摘要">
        <article class="kpi accent-blue">
          <span class="kpi-label">SKU 总数</span>
          <strong class="kpi-value">{{ summary.sku_total.toLocaleString() }}</strong>
          <span class="kpi-foot">指标表 · 库存快照 {{ (summary.stock_sku_total ?? 0).toLocaleString() }}</span>
        </article>
        <article class="kpi accent-amber">
          <span class="kpi-label">低库存 ≤{{ summary.low_stock_threshold }}</span>
          <strong class="kpi-value">{{ summary.low_stock_count.toLocaleString() }}</strong>
          <span class="kpi-foot">需关注补货 / 关链</span>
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
              <span>标签</span>
              <select
                v-model="salesTag"
                aria-label="销量标签"
                @change="clearanceOnly = false; stockoutOnly = false"
              >
                <option v-for="t in tagFilters" :key="t || 'all'" :value="t">
                  {{ t || '全部标签' }}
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
                <th>清尾</th>
                <th>断货</th>
                <th>生命周期</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="metrics.length === 0">
                <td colspan="8" class="empty muted">暂无数据</td>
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
