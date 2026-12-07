<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import DateRangePicker from '../../components/DateRangePicker.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type PendingAddInvDetail,
  type PendingAddInvScanJob,
  type PendingAddInvSkuItem,
  type PendingAddInvSummary,
  type SkuLinkGroup,
  type SkuLinkItem,
  type SkuLinkUnmapped,
  type SkuMissingShopsResult,
  type ZeroSimulateResult,
  type ZeroSimulateSkuItem,
} from '../../api/client'
import { useAuth } from '../../stores/auth'
import { mexicoToday } from '../../time'
import { SKU_LINKS_TEAM_OPTIONS } from '../../utils/teamOptions'

const { isSuperAdmin, canViewAllShops, teamFilterLocked, userTeam } = useAuth()
const showTeamFilter = computed(
  () => canViewAllShops.value || teamFilterLocked.value,
)

const items = ref<SkuLinkGroup[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const qDraft = ref('')
const q = ref('')
const skuBatchDraft = ref('')
const skuBatch = ref<string[]>([])
const batchSearchOpen = ref(false)
const productIdDraft = ref('')
const productId = ref('')
/** 库存缓存筛选：'' | never | cached | stale_24h | stale_7d | custom */
const invCacheFilter = ref('')
const invFetchedStart = ref('')
const invFetchedEnd = ref('')
const invCacheMaxDate = computed(() => mexicoToday())
const unmappedLinks = ref<SkuLinkUnmapped[]>([])
const availZeroOnly = ref(false)
/** local_sku | -listing_count | listing_count */
const sortBy = ref('local_sku')
const teamFilter = ref('')
const loading = ref(true)
const error = ref<string | null>(null)
const actionMsg = ref<string | null>(null)
const canEdit = ref(false)

const expanded = ref<Record<string, boolean>>({})
const invLoading = ref<Record<string, boolean>>({})
const linksLoading = ref<Record<string, boolean>>({})
const zeroBusy = ref(false)
const zeroOneBusy = ref<string | null>(null)
const zeroProgress = ref<{ pct: number; text: string } | null>(null)
const editBusy = ref<string | null>(null)
const editQty = ref<Record<string, number>>({})
const bulkQtyDraft = ref<Record<string, number>>({})
const bulkSetBusy = ref<string | null>(null)
const invProgress = ref<Record<string, string>>({})
const showBackTop = ref(false)

/** 单次请求链接数，避免 POST 过大；后端已无 200 条上限 */
const REFRESH_CHUNK = 350
/** 共同体库存 ≤ 此值时可点单 SKU 一键调零 */
const ZERO_ONE_AVAIL_MAX = 10

const TEAM_OPTIONS = SKU_LINKS_TEAM_OPTIONS

function teamFilterLabel() {
  return TEAM_OPTIONS.find((o) => o.value === teamFilter.value)?.label || '全部店铺'
}

const zeroSimOpen = ref(false)
const zeroSimInput = ref('')
const zeroSimLoading = ref(false)
const zeroSimResult = ref<ZeroSimulateResult | null>(null)
const zeroSimExpanded = ref<Record<string, boolean>>({})

const missingShopsOpen = ref(false)
const missingShopsSku = ref('')
const missingShopsSkuDraft = ref('')
const missingShopsTeam = ref('')
const missingShopsLoading = ref(false)
const missingShopsError = ref<string | null>(null)
const missingShopsResult = ref<SkuMissingShopsResult | null>(null)
let missingShopsReqSeq = 0

/** 单 SKU 调零：链接勾选（linkKey → 是否选中） */
const zeroLinkSelected = ref<Record<string, boolean>>({})

const pendingAddInvOpen = ref(false)
const pendingAddInvItems = ref<PendingAddInvSkuItem[]>([])
const pendingAddInvSummary = ref<PendingAddInvSummary | null>(null)
const pendingAddInvLastJob = ref<PendingAddInvScanJob | null>(null)
const pendingAddInvScanBusy = ref(false)
const pendingAddInvProgress = ref<{
  pct: number
  text: string
  done?: number
  total?: number
} | null>(null)
const pendingAddInvDetailSku = ref<string | null>(null)
const pendingAddInvDetail = ref<PendingAddInvDetail | null>(null)
const pendingAddInvDetailLoading = ref(false)
const pendingAddInvBulkBusy = ref<string | null>(null)
const pendingAddInvBatchApplyBusy = ref(false)
const pendingAddInvBatchProgress = ref<{
  done: number
  total: number
  sku: string
  ok: number
  fail: number
} | null>(null)
const pendingAddInvSelected = ref<Record<string, boolean>>({})
const pendingAddInvQtyDraft = ref<Record<string, number>>({})
const pendingAddInvLoadError = ref<string | null>(null)
const pendingAddInvPhase = ref<string | null>(null)
const pendingAddInvActiveJobId = ref<number | null>(null)
const pendingAddInvCancelling = ref(false)
const pendingAddInvCancelRequested = ref(false)
const pendingAddInvSkuFilter = ref('')

function pendingAddInvCancelBtnLabel() {
  if (pendingAddInvCancelling.value) return '取消中…'
  if (pendingAddInvCancelRequested.value) return '强制结束'
  if (pendingAddInvPhase.value === 'scan') return '取消分析'
  return '取消刷新'
}

function pendingAddInvPhaseLabel(phase: string | null | undefined) {
  const map: Record<string, string> = {
    queued: '排队中',
    refresh: '刷新线上库存',
    scan: '分析待加库存链接',
    done: '完成',
  }
  return map[String(phase || '')] || String(phase || '')
}

function scrollToTop() {
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function scrollToSkuCard(localSku: string) {
  document.getElementById(`sku-card-${encodeURIComponent(localSku)}`)?.scrollIntoView({
    behavior: 'smooth',
    block: 'start',
  })
}

function collapseSku(g: SkuLinkGroup, ev?: Event) {
  ev?.stopPropagation()
  expanded.value = { ...expanded.value, [g.local_sku]: false }
  scrollToSkuCard(g.local_sku)
}

function onPageScroll() {
  showBackTop.value = window.scrollY > 360
}

function refreshBtnLabel(localSku: string) {
  const prog = invProgress.value[localSku]
  if (prog) return `刷新中 ${prog}`
  if (invLoading.value[localSku]) return '刷新中…'
  return '刷新库存'
}

function zeroSimStatusLabel(status: string) {
  const map: Record<string, string> = {
    would_zero: '将调零',
    skipped_already_zero: '已是0跳过',
    incomplete: '缺ID跳过',
    rejected_cross_community: '共同体剔除',
  }
  return map[status] || status
}

function zeroSimStatusClass(status: string) {
  if (status === 'would_zero') return 'sim-would'
  if (status === 'skipped_already_zero') return 'sim-skip'
  if (status === 'incomplete') return 'sim-warn'
  if (status === 'rejected_cross_community') return 'sim-warn'
  return ''
}

function openZeroSimModal() {
  zeroSimOpen.value = true
  zeroSimResult.value = null
  zeroSimExpanded.value = {}
}

function closeZeroSimModal() {
  zeroSimOpen.value = false
}

function missingShopsButtonDisabled(g: SkuLinkGroup) {
  const avail = g.community_avail ?? g.avail
  return avail <= 0
}

async function loadMissingShops(localSku?: string) {
  const sku = String(localSku || missingShopsSkuDraft.value || missingShopsSku.value || '').trim()
  if (!sku) {
    missingShopsError.value = '请输入本地 SKU'
    return
  }
  const seq = ++missingShopsReqSeq
  missingShopsLoading.value = true
  missingShopsError.value = null
  try {
    const data = await api.oversellSkuLinksMissingShops(sku, {
      team: missingShopsTeam.value || undefined,
    })
    if (seq !== missingShopsReqSeq) return
    missingShopsResult.value = data
    missingShopsSku.value = data.local_sku || sku
    missingShopsSkuDraft.value = missingShopsSku.value
    if (data.team_filter_locked && data.team) {
      missingShopsTeam.value = data.team
    }
  } catch (e) {
    if (seq !== missingShopsReqSeq) return
    missingShopsResult.value = null
    missingShopsError.value = e instanceof Error ? e.message : '查询未上架店铺失败'
  } finally {
    if (seq === missingShopsReqSeq) missingShopsLoading.value = false
  }
}

function openMissingShopsModal(g: SkuLinkGroup) {
  if (missingShopsButtonDisabled(g)) return
  missingShopsOpen.value = true
  missingShopsSku.value = g.local_sku
  missingShopsSkuDraft.value = g.local_sku
  missingShopsTeam.value = teamFilter.value
  missingShopsResult.value = null
  missingShopsError.value = null
  void loadMissingShops(g.local_sku)
}

function closeMissingShopsModal() {
  missingShopsOpen.value = false
  missingShopsReqSeq += 1
  missingShopsLoading.value = false
}

function onMissingShopsTeamChange() {
  if (!missingShopsSku.value && !missingShopsSkuDraft.value.trim()) return
  void loadMissingShops(missingShopsSkuDraft.value.trim() || missingShopsSku.value)
}

function submitMissingShopsSkuSearch() {
  void loadMissingShops(missingShopsSkuDraft.value.trim())
}

function clearPendingAddInvListForRescan() {
  pendingAddInvItems.value = []
  pendingAddInvSummary.value = null
  pendingAddInvSelected.value = {}
  pendingAddInvQtyDraft.value = {}
  pendingAddInvDetailSku.value = null
  pendingAddInvDetail.value = null
}

function syncPendingAddInvListFromApi(data: {
  items?: PendingAddInvSkuItem[]
  summary?: PendingAddInvSummary | null
  last_job?: PendingAddInvScanJob | null
}) {
  const items = data.items || []
  pendingAddInvItems.value = items
  pendingAddInvSummary.value = data.summary ?? null
  pendingAddInvLastJob.value = data.last_job ?? null

  const nextSelected: Record<string, boolean> = {}
  const nextDraft: Record<string, number> = {}
  for (const item of items) {
    nextSelected[item.local_sku] = true
    nextDraft[item.local_sku] =
      item.suggested_qty_per_link > 0 ? item.suggested_qty_per_link : 100
  }
  pendingAddInvSelected.value = nextSelected
  pendingAddInvQtyDraft.value = nextDraft

  if (
    pendingAddInvDetailSku.value &&
    !items.some((x) => x.local_sku === pendingAddInvDetailSku.value)
  ) {
    pendingAddInvDetailSku.value = null
    pendingAddInvDetail.value = null
  }
}

function removePendingAddInvSkuFromList(localSku: string) {
  const removed = pendingAddInvItems.value.find((x) => x.local_sku === localSku)
  if (!removed) return
  pendingAddInvItems.value = pendingAddInvItems.value.filter(
    (x) => x.local_sku !== localSku,
  )
  const nextSelected = { ...pendingAddInvSelected.value }
  delete nextSelected[localSku]
  pendingAddInvSelected.value = nextSelected
  const nextDraft = { ...pendingAddInvQtyDraft.value }
  delete nextDraft[localSku]
  pendingAddInvQtyDraft.value = nextDraft
  if (pendingAddInvSummary.value) {
    const s = { ...pendingAddInvSummary.value }
    s.visible_zero_link_skus = pendingAddInvItems.value.length
    s.visible_zero_links = pendingAddInvItems.value.reduce(
      (n, x) => n + (x.zero_link_count || 0),
      0,
    )
    pendingAddInvSummary.value = s
  }
  if (pendingAddInvDetailSku.value === localSku) {
    pendingAddInvDetailSku.value = null
    pendingAddInvDetail.value = null
  }
}

async function loadPendingAddInvList() {
  const data = await api.oversellPendingAddInvList()
  syncPendingAddInvListFromApi(data)
}

async function openPendingAddInvModal() {
  pendingAddInvOpen.value = true
  pendingAddInvDetailSku.value = null
  pendingAddInvDetail.value = null
  pendingAddInvLoadError.value = null
  try {
    await loadPendingAddInvList()
    const { job } = await api.oversellPendingAddInvJobActive()
    if (job && (job.status === 'queued' || job.status === 'running')) {
      pendingAddInvScanBusy.value = true
      pendingAddInvActiveJobId.value = job.id
      pendingAddInvCancelRequested.value = !!job.cancel_requested
      pendingAddInvPhase.value = job.phase || 'refresh'
      pendingAddInvProgress.value = {
        pct: Number(job.progress_pct || 0),
        text: job.message || '任务进行中…',
      }
      try {
        await pollPendingAddInvJob(job.id)
      } finally {
        pendingAddInvScanBusy.value = false
        if (!pendingAddInvScanBusy.value) {
          pendingAddInvPhase.value = null
        }
      }
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : '加载待加库存清单失败'
    pendingAddInvLoadError.value =
      msg.includes('404') || msg.includes('HTTP 404')
        ? '接口未找到（HTTP 404）：请重启 Django 后端并执行 migrate oversell_app 0048'
        : msg
  }
}

function closePendingAddInvModal() {
  pendingAddInvOpen.value = false
  pendingAddInvDetailSku.value = null
  pendingAddInvDetail.value = null
  pendingAddInvLoadError.value = null
  pendingAddInvProgress.value = null
  pendingAddInvPhase.value = null
  pendingAddInvActiveJobId.value = null
  pendingAddInvCancelRequested.value = false
  pendingAddInvBatchApplyBusy.value = false
  pendingAddInvBatchProgress.value = null
  pendingAddInvSkuFilter.value = ''
}

async function pollPendingAddInvJob(jobId: number) {
  const terminal = new Set(['succeeded', 'failed', 'cancelled'])
  const maxRounds = 2700
  for (let i = 0; i < maxRounds; i++) {
    if (i > 0) await new Promise((r) => setTimeout(r, 2000))
    try {
      const { job } = await api.oversellPendingAddInvJob(jobId)
      pendingAddInvActiveJobId.value = job.id
      pendingAddInvCancelRequested.value = !!job.cancel_requested
      pendingAddInvPhase.value = job.phase || null
      pendingAddInvProgress.value = {
        pct: Number(job.progress_pct || 0),
        text: job.message || job.status,
        done: job.done_units,
        total: job.total_units,
      }
      if (terminal.has(job.status)) {
        pendingAddInvLastJob.value = job
        if (job.status === 'succeeded') {
          await loadPendingAddInvList()
          actionMsg.value = job.message || '待加库存清单已完成'
          pendingAddInvLoadError.value = null
        } else if (job.status === 'failed') {
          pendingAddInvLoadError.value = job.error || job.message || '任务失败'
        } else if (job.status === 'cancelled') {
          actionMsg.value = job.message || '已取消刷新/分析'
        }
        pendingAddInvProgress.value = null
        pendingAddInvPhase.value = null
        pendingAddInvActiveJobId.value = null
        pendingAddInvCancelRequested.value = false
        return job.status === 'succeeded'
      }
    } catch {
      // retry
    }
  }
  pendingAddInvLoadError.value = '任务仍在后台执行，请稍后重新打开本弹窗查看进度'
  return false
}

async function onScanPendingAddInv() {
  if (!isSuperAdmin.value) return
  clearPendingAddInvListForRescan()
  pendingAddInvScanBusy.value = true
  pendingAddInvPhase.value = 'refresh'
  pendingAddInvProgress.value = { pct: 0, text: '提交任务…' }
  pendingAddInvLoadError.value = null
  try {
    const r = await api.oversellPendingAddInvScan()
    if (!r.enqueued) {
      if (r.job?.id) {
        pendingAddInvActiveJobId.value = r.job.id
        await pollPendingAddInvJob(r.job.id)
      } else {
        pendingAddInvProgress.value = {
          pct: Number(r.job?.progress_pct || 0),
          text:
            r.reason === 'already_running'
              ? '已有任务在执行，请稍候…'
              : '未能提交任务',
        }
      }
      return
    }
    const jobId = r.job?.id
    if (jobId) {
      pendingAddInvActiveJobId.value = jobId
      await pollPendingAddInvJob(jobId)
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : '提交任务失败'
    pendingAddInvLoadError.value =
      msg.includes('404') || msg.includes('HTTP 404')
        ? '接口未找到（HTTP 404）：请重启 Django 后端并执行 migrate'
        : msg
  } finally {
    pendingAddInvScanBusy.value = false
  }
}

async function onCancelPendingAddInv() {
  if (!isSuperAdmin.value || !pendingAddInvActiveJobId.value) return
  pendingAddInvCancelling.value = true
  pendingAddInvLoadError.value = null
  try {
    const { job, forced } = await api.oversellPendingAddInvJobCancel(
      pendingAddInvActiveJobId.value,
    )
    pendingAddInvCancelRequested.value = !!job.cancel_requested
    pendingAddInvPhase.value = job.phase || pendingAddInvPhase.value
    pendingAddInvProgress.value = {
      pct: Number(job.progress_pct || pendingAddInvProgress.value?.pct || 0),
      text: job.message || '取消中…',
    }
    if (forced || job.status === 'cancelled') {
      pendingAddInvScanBusy.value = false
      pendingAddInvProgress.value = null
      pendingAddInvPhase.value = null
      pendingAddInvActiveJobId.value = null
      pendingAddInvCancelRequested.value = false
      actionMsg.value = job.message || '已取消'
    }
  } catch (e) {
    pendingAddInvLoadError.value = e instanceof Error ? e.message : '取消失败'
  } finally {
    pendingAddInvCancelling.value = false
  }
}

async function openPendingAddInvDetail(item: PendingAddInvSkuItem) {
  pendingAddInvDetailSku.value = item.local_sku
  pendingAddInvDetail.value = null
  pendingAddInvDetailLoading.value = true
  try {
    pendingAddInvDetail.value = await api.oversellPendingAddInvDetail(item.local_sku)
    if (pendingAddInvQtyDraft.value[item.local_sku] == null) {
      pendingAddInvQtyDraft.value[item.local_sku] =
        item.suggested_qty_per_link > 0 ? item.suggested_qty_per_link : 100
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载链接详情失败'
  } finally {
    pendingAddInvDetailLoading.value = false
  }
}

function closePendingAddInvDetail() {
  pendingAddInvDetailSku.value = null
  pendingAddInvDetail.value = null
}

async function dismissPendingAddInvSku(item: PendingAddInvSkuItem) {
  const ok = window.confirm(`从清单中移除 SKU「${item.local_sku}」？\n（可重新扫描后恢复，除非再次手动移除）`)
  if (!ok) return
  try {
    await api.oversellPendingAddInvDismiss(item.local_sku)
    pendingAddInvItems.value = pendingAddInvItems.value.filter(
      (x) => x.local_sku !== item.local_sku,
    )
    if (pendingAddInvDetailSku.value === item.local_sku) closePendingAddInvDetail()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '移除失败'
  }
}

function pendingAddInvQtyFor(item: PendingAddInvSkuItem) {
  const draft = pendingAddInvQtyDraft.value[item.local_sku]
  if (draft != null && Number.isFinite(Number(draft))) return Math.max(0, Math.round(Number(draft)))
  return Math.max(1, item.suggested_qty_per_link || item.langex_avail || 1)
}

const pendingAddInvFilterTokens = computed(() => {
  const raw = pendingAddInvSkuFilter.value.trim()
  if (!raw) return [] as string[]
  return raw
    .split(/[,;\s\n]+/)
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean)
})

const pendingAddInvFilteredItems = computed(() => {
  const tokens = pendingAddInvFilterTokens.value
  if (!tokens.length) return pendingAddInvItems.value
  return pendingAddInvItems.value.filter((item) => {
    const sku = String(item.local_sku || '').toLowerCase()
    return tokens.some((t) => sku.includes(t))
  })
})

const pendingAddInvSelectedCount = computed(() =>
  pendingAddInvFilteredItems.value.filter((x) => pendingAddInvSelected.value[x.local_sku]).length,
)

const pendingAddInvAllSelected = computed({
  get() {
    if (!pendingAddInvFilteredItems.value.length) return false
    return pendingAddInvFilteredItems.value.every(
      (x) => pendingAddInvSelected.value[x.local_sku],
    )
  },
  set(v: boolean) {
    togglePendingAddInvSelectAll(v)
  },
})

function clearPendingAddInvSkuFilter() {
  pendingAddInvSkuFilter.value = ''
}

function togglePendingAddInvSelectAll(checked?: boolean) {
  const on = checked ?? !pendingAddInvAllSelected.value
  const next = { ...pendingAddInvSelected.value }
  for (const item of pendingAddInvFilteredItems.value) {
    next[item.local_sku] = on
  }
  pendingAddInvSelected.value = next
}

function togglePendingAddInvRow(sku: string) {
  pendingAddInvSelected.value = {
    ...pendingAddInvSelected.value,
    [sku]: !pendingAddInvSelected.value[sku],
  }
}

async function applyPendingAddInvBulkSet(
  item: PendingAddInvSkuItem,
  opts?: { reloadAfter?: boolean },
) {
  if (pendingAddInvBulkBusy.value || bulkSetBusy.value) {
    return { ok: false as const, error: '该 SKU 加库存任务进行中，请勿重复提交' }
  }
  const qty = pendingAddInvQtyFor(item)
  pendingAddInvBulkBusy.value = item.local_sku
  bulkSetBusy.value = item.local_sku
  try {
    const res = await api.oversellSkuLinksBulkSetInventory({
      local_sku: item.local_sku,
      quantity: qty,
      source: 'pending_add_inv',
    })
    actionMsg.value =
      res.note ||
      `已更新 ${item.local_sku}：${res.success_count}/${res.link_update_count} 条 → ${qty}`
    if (opts?.reloadAfter !== false) {
      removePendingAddInvSkuFromList(item.local_sku)
    }
    return { ok: true as const, res }
  } catch (e) {
    return {
      ok: false as const,
      error: e instanceof Error ? e.message : '加库存失败',
    }
  } finally {
    if (pendingAddInvBulkBusy.value === item.local_sku) {
      pendingAddInvBulkBusy.value = null
    }
    if (bulkSetBusy.value === item.local_sku) {
      bulkSetBusy.value = null
    }
  }
}

async function onPendingAddInvBatchApply(useAll = false) {
  if (!isSuperAdmin.value || pendingAddInvBatchApplyBusy.value) return
  const targets = useAll
    ? [...pendingAddInvItems.value]
    : pendingAddInvItems.value.filter((x) => pendingAddInvSelected.value[x.local_sku])
  if (!targets.length) {
    error.value = useAll ? '清单为空' : '请先勾选要执行的 SKU'
    return
  }
  const totalLinks = targets.reduce((n, x) => n + (x.zero_link_count || 0), 0)
  const ok = window.confirm(
    `确认批量加库存？\n` +
      `SKU 数：${targets.length}\n` +
      `零库存链接约：${totalLinks} 条\n` +
      `各 SKU 按右侧数量（默认建议值）写入 TikTok 虚拟库存。\n` +
      `（真实调用 API，请确保 Worker 在线）`,
  )
  if (!ok) return

  pendingAddInvBatchApplyBusy.value = true
  pendingAddInvBatchProgress.value = { done: 0, total: targets.length, sku: '', ok: 0, fail: 0 }
  pendingAddInvLoadError.value = null
  let okCount = 0
  let failCount = 0
  const errors: string[] = []

  for (let i = 0; i < targets.length; i++) {
    const item = targets[i]
    pendingAddInvBatchProgress.value = {
      done: i,
      total: targets.length,
      sku: item.local_sku,
      ok: okCount,
      fail: failCount,
    }
    const result = await applyPendingAddInvBulkSet(item, { reloadAfter: false })
    if (result.ok) {
      okCount += 1
      removePendingAddInvSkuFromList(item.local_sku)
    } else {
      failCount += 1
      errors.push(`${item.local_sku}: ${result.error}`)
    }
    pendingAddInvBatchProgress.value = {
      done: i + 1,
      total: targets.length,
      sku: item.local_sku,
      ok: okCount,
      fail: failCount,
    }
  }

  pendingAddInvBatchApplyBusy.value = false
  pendingAddInvBatchProgress.value = null
  actionMsg.value = `批量加库存完成：成功 ${okCount}，失败 ${failCount} / ${targets.length} 个 SKU`
  if (errors.length) {
    pendingAddInvLoadError.value = errors.slice(0, 5).join('\n') + (errors.length > 5 ? '\n…' : '')
  }
}

async function onPendingAddInvDetailApply() {
  const sku = pendingAddInvDetailSku.value
  if (!sku) return
  const item = pendingAddInvItems.value.find((x) => x.local_sku === sku)
  if (item) await onPendingAddInvBulkSet(item)
}

async function onPendingAddInvBulkSet(item: PendingAddInvSkuItem) {
  if (!isSuperAdmin.value) return
  const qty = pendingAddInvQtyFor(item)
  if (!Number.isFinite(qty) || qty < 0) {
    error.value = '请输入 ≥0 的整数库存'
    return
  }
  const ok = window.confirm(
    `确认将「${item.local_sku}」下可操作链接虚拟库存设为 ${qty}？\n（真实调用 TikTok API）`,
  )
  if (!ok) return
  const result = await applyPendingAddInvBulkSet(item)
  if (!result.ok) {
    error.value = result.error
  }
}

function toggleZeroSimSku(sku: string) {
  zeroSimExpanded.value = { ...zeroSimExpanded.value, [sku]: !zeroSimExpanded.value[sku] }
}

async function runZeroSimulate() {
  const text = zeroSimInput.value.trim()
  if (!text) {
    error.value = '请输入至少一个 local SKU'
    return
  }
  zeroSimLoading.value = true
  error.value = null
  zeroSimResult.value = null
  try {
    const data = await api.oversellSkuLinksZeroSimulate({ text })
    zeroSimResult.value = data
    const exp: Record<string, boolean> = {}
    for (const item of data.items || []) {
      if (
        item.would_zero_count > 0 ||
        item.blocked ||
        item.skipped_already_zero_count > 0
      ) {
        exp[item.local_sku] = true
      }
    }
    zeroSimExpanded.value = exp
  } catch (e) {
    error.value = e instanceof Error ? e.message : '调零演练失败'
  } finally {
    zeroSimLoading.value = false
  }
}

function zeroSimFlatLinks(item: ZeroSimulateSkuItem) {
  const rows = [...(item.links || [])]
  for (const r of item.incomplete || []) rows.push(r)
  for (const r of item.rejected_cross_community || []) rows.push(r)
  return rows
}

function linkKey(g: SkuLinkGroup, lk: SkuLinkItem) {
  return `${g.local_sku}|${lk.shop_id}|${lk.product_id}|${lk.sku_id}`
}

function isZeroLinkOperable(lk: SkuLinkItem) {
  return !!(lk.shop_id && lk.product_id && lk.sku_id)
}

function canZeroSku(g: SkuLinkGroup) {
  if (g.manual_zero_whitelisted) return true
  return (g.avail ?? 0) <= ZERO_ONE_AVAIL_MAX
}

function zeroSkuDisabledReason(g: SkuLinkGroup) {
  if (!canZeroSku(g)) {
    return `共同体库存>${ZERO_ONE_AVAIL_MAX}，禁止调零（可在系统配置加入白名单）`
  }
  if (!g.links_loaded) return '请先展开并加载链接'
  const n = selectedZeroLinks(g).length
  if (n <= 0) return '请至少勾选一条可操作的链接'
  return ''
}

function initZeroLinkSelection(g: SkuLinkGroup) {
  const next = { ...zeroLinkSelected.value }
  for (const lk of g.links) {
    if (!isZeroLinkOperable(lk)) continue
    next[linkKey(g, lk)] = true
  }
  zeroLinkSelected.value = next
}

function selectedZeroLinks(g: SkuLinkGroup) {
  return g.links.filter(
    (lk) => isZeroLinkOperable(lk) && zeroLinkSelected.value[linkKey(g, lk)] !== false,
  )
}

function allZeroLinksSelected(g: SkuLinkGroup) {
  const operable = g.links.filter(isZeroLinkOperable)
  return (
    operable.length > 0 &&
    operable.every((lk) => zeroLinkSelected.value[linkKey(g, lk)] !== false)
  )
}

function toggleAllZeroLinks(g: SkuLinkGroup, checked: boolean) {
  const next = { ...zeroLinkSelected.value }
  for (const lk of g.links) {
    if (!isZeroLinkOperable(lk)) continue
    next[linkKey(g, lk)] = checked
  }
  zeroLinkSelected.value = next
}

function toggleZeroLink(g: SkuLinkGroup, lk: SkuLinkItem) {
  const k = linkKey(g, lk)
  zeroLinkSelected.value = {
    ...zeroLinkSelected.value,
    [k]: !zeroLinkSelected.value[k],
  }
}

function fmtNum(n: number | null | undefined, d = 2) {
  if (n == null || Number.isNaN(Number(n))) return '—'
  return Number(n).toFixed(d)
}

function sourceLabel(lk: SkuLinkItem) {
  if (lk.link_source_label) return lk.link_source_label
  const s = (lk.link_source || 'order').toLowerCase()
  if (s === 'map') return '映射'
  if (s === 'catalog') return '商品同步'
  return '订单'
}

function sourceClass(lk: SkuLinkItem) {
  const s = (lk.link_source || 'order').toLowerCase()
  if (s === 'map') return 'src-map'
  if (s === 'catalog') return 'src-catalog'
  return 'src-order'
}

function fmtFetchedAt(iso: string | null | undefined) {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return d.toLocaleString('zh-CN', { hour12: false })
  } catch {
    return iso
  }
}

function parseSkuBatchInput(raw: string): string[] {
  const parts = raw.split(/[,;\n\r\t]+/)
  const out: string[] = []
  const seen = new Set<string>()
  for (const p of parts) {
    const s = p.trim()
    if (!s) continue
    const key = s.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push(s)
    if (out.length >= 200) break
  }
  return out
}

function invCacheFilterLabel(mode = invCacheFilter.value) {
  const map: Record<string, string> = {
    never: '从未缓存',
    cached: '已有缓存',
    stale_24h: '超过 24h 未刷新',
    stale_7d: '超过 7 天未刷新',
  }
  if (mode === 'custom') {
    const start = invFetchedStart.value.trim()
    const end = invFetchedEnd.value.trim()
    if (start && end) {
      return start === end ? `缓存 ${start}` : `缓存 ${start} ~ ${end}`
    }
    return '自定义日期'
  }
  return map[mode] || ''
}

function buildInvCacheApiParams() {
  const mode = invCacheFilter.value
  if (!mode) return {}
  if (mode === 'never') return { inv_cache: 'never' as const }
  if (mode === 'cached') return { inv_cache: 'cached' as const }
  if (mode === 'stale_24h') return { inv_stale_hours: 24 }
  if (mode === 'stale_7d') return { inv_stale_hours: 168 }
  if (mode === 'custom') {
    const start = invFetchedStart.value.trim()
    const end = invFetchedEnd.value.trim()
    if (!start && !end) return {}
    return {
      inv_fetched_start: start || undefined,
      inv_fetched_end: end || undefined,
    }
  }
  return {}
}

const copyHint = ref<string | null>(null)
let copyHintTimer: ReturnType<typeof setTimeout> | null = null

async function copyLocalSku(sku: string, ev?: Event) {
  ev?.stopPropagation()
  const text = String(sku || '').trim()
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
  }
  copyHint.value = `已复制 ${text}`
  if (copyHintTimer) clearTimeout(copyHintTimer)
  copyHintTimer = setTimeout(() => {
    copyHint.value = null
  }, 2000)
}

function syncEditQty(groups: SkuLinkGroup[]) {
  for (const g of groups) {
    if (bulkQtyDraft.value[g.local_sku] == null) {
      const seed =
        g.self_avail != null && g.self_avail > 0
          ? g.self_avail
          : g.avail > 0
            ? g.avail
            : 100
      bulkQtyDraft.value[g.local_sku] = seed
    }
    for (const lk of g.links) {
      const k = linkKey(g, lk)
      if (lk.inventory != null) editQty.value[k] = Number(lk.inventory)
    }
  }
}

async function loadList(silent = false) {
  if (!silent) loading.value = true
  error.value = null
  try {
    if (productId.value) {
      const data = await api.oversellSkuLinksByProduct(productId.value, {
        team: teamFilter.value || undefined,
      })
      items.value = data.items
      unmappedLinks.value = data.unmapped || []
      total.value = data.total
      page.value = 1
      canEdit.value = !!data.can_edit
      syncEditQty(data.items)
      const exp: Record<string, boolean> = {}
      for (const g of data.items) exp[g.local_sku] = true
      expanded.value = exp
      return
    }
    unmappedLinks.value = []
    const data = await api.oversellSkuLinks({
      q: q.value || undefined,
      skus: skuBatch.value.length ? skuBatch.value : undefined,
      avail_zero: availZeroOnly.value || undefined,
      page: page.value,
      page_size: pageSize.value,
      sort: sortBy.value || undefined,
      team: teamFilter.value || undefined,
      ...buildInvCacheApiParams(),
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    canEdit.value = !!data.can_edit
    syncEditQty(data.items)
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    if (!silent) loading.value = false
  }
}

function search() {
  productId.value = ''
  productIdDraft.value = ''
  unmappedLinks.value = []
  skuBatch.value = []
  skuBatchDraft.value = ''
  batchSearchOpen.value = false
  invCacheFilter.value = ''
  invFetchedStart.value = ''
  invFetchedEnd.value = ''
  q.value = qDraft.value.trim()
  page.value = 1
  void loadList()
}

function searchBatch() {
  const parsed = parseSkuBatchInput(skuBatchDraft.value)
  if (!parsed.length) {
    clearBatchSearch()
    return
  }
  productId.value = ''
  productIdDraft.value = ''
  unmappedLinks.value = []
  q.value = ''
  qDraft.value = ''
  skuBatch.value = parsed
  page.value = 1
  void loadList()
}

function clearBatchSearch() {
  skuBatch.value = []
  skuBatchDraft.value = ''
  batchSearchOpen.value = false
  page.value = 1
  void loadList()
}

function applyInvCacheFilter() {
  if (invCacheFilter.value !== 'custom') {
    invFetchedStart.value = ''
    invFetchedEnd.value = ''
  }
  page.value = 1
  void loadList()
}

function onInvCacheRangeChange(range: { start: string; end: string }) {
  invFetchedStart.value = range.start
  invFetchedEnd.value = range.end
  if (!range.start && !range.end) {
    if (invCacheFilter.value === 'custom') {
      invCacheFilter.value = ''
    }
    page.value = 1
    void loadList()
    return
  }
  invCacheFilter.value = 'custom'
  page.value = 1
  void loadList()
}

function clearInvCacheFilter() {
  invCacheFilter.value = ''
  invFetchedStart.value = ''
  invFetchedEnd.value = ''
  page.value = 1
}

function searchProductId() {
  const pid = productIdDraft.value.trim()
  if (!pid) {
    clearProductSearch()
    return
  }
  q.value = ''
  qDraft.value = ''
  skuBatch.value = []
  skuBatchDraft.value = ''
  batchSearchOpen.value = false
  productId.value = pid
  page.value = 1
  void loadList()
}

function clearProductSearch() {
  productId.value = ''
  productIdDraft.value = ''
  unmappedLinks.value = []
  expanded.value = {}
  void loadList()
}

function matchSourceLabel(src: string) {
  if (src === 'catalog') return '商品目录'
  if (src === 'order') return '历史订单'
  return src
}

function toggleExpand(g: SkuLinkGroup) {
  const sku = g.local_sku
  const next = !expanded.value[sku]
  expanded.value = { ...expanded.value, [sku]: next }
  if (next && !g.links_loaded) void loadLinksForSku(g)
}

async function loadLinksForSku(g: SkuLinkGroup) {
  linksLoading.value = { ...linksLoading.value, [g.local_sku]: true }
  error.value = null
  try {
    const detail = await api.oversellSkuLinksDetail(g.local_sku, {
      team: teamFilter.value || undefined,
    })
    g.links = detail.links || []
    g.listing_count = detail.listing_count
    g.avail = detail.avail
    g.self_avail = detail.self_avail
    g.community_members = detail.community_members
    g.inventory_cached = detail.inventory_cached
    g.inventory_fetched_at = detail.inventory_fetched_at
    g.links_loaded = true
    syncEditQty([g])
    initZeroLinkSelection(g)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载链接失败'
  } finally {
    linksLoading.value = { ...linksLoading.value, [g.local_sku]: false }
  }
}

function applyInventoryResultsToGroup(
  g: SkuLinkGroup,
  items: Array<{
    shop_id: string
    product_id: string
    sku_id: string
    inventory?: number | null
    error?: string | null
    product_status?: string | null
    ok?: boolean
  }>,
) {
  const map = new Map(
    items.map((it) => [`${it.shop_id}|${it.product_id}|${it.sku_id}`, it]),
  )
  const nowIso = new Date().toISOString()
  g.links = g.links.map((lk) => {
    const hit = map.get(`${lk.shop_id}|${lk.product_id}|${lk.sku_id}`)
    if (!hit) return lk
    const next = {
      ...lk,
      inventory: hit.inventory ?? null,
      inventory_error: hit.error || null,
      product_status: hit.product_status || null,
      inventory_fetched_at: nowIso,
    }
    const k = linkKey(g, next)
    if (hit.inventory != null) editQty.value[k] = Number(hit.inventory)
    return next
  })
  g.inventory_cached = true
  g.inventory_fetched_at = nowIso
}

async function refreshInventoryForSku(
  g: SkuLinkGroup,
  opts?: { silentMsg?: boolean },
) {
  if (!g.links_loaded) {
    await loadLinksForSku(g)
  }
  const links = g.links.filter((lk) => lk.product_id && lk.sku_id && lk.shop_id)
  if (!links.length) {
    error.value = '该 SKU 没有可刷新的完整链接（缺商品/规格 ID）'
    return
  }
  invLoading.value = { ...invLoading.value, [g.local_sku]: true }
  error.value = null
  const payloads = links.map((lk) => ({
    shop_id: lk.shop_id,
    product_id: lk.product_id,
    sku_id: lk.sku_id,
  }))
  let totalFetched = 0
  try {
    for (let i = 0; i < payloads.length; i += REFRESH_CHUNK) {
      const chunk = payloads.slice(i, i + REFRESH_CHUNK)
      const done = Math.min(i + chunk.length, payloads.length)
      invProgress.value = { ...invProgress.value, [g.local_sku]: `${done}/${payloads.length}` }
      const res = await api.oversellSkuLinksFetchInventory(chunk)
      applyInventoryResultsToGroup(g, res.items)
      totalFetched += res.count
    }
    if (!opts?.silentMsg) {
      actionMsg.value = `已刷新 ${g.local_sku} 线上库存（${totalFetched}/${payloads.length} 条）`
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '刷新线上库存失败'
    throw e
  } finally {
    invLoading.value = { ...invLoading.value, [g.local_sku]: false }
    const next = { ...invProgress.value }
    delete next[g.local_sku]
    invProgress.value = next
  }
}

async function onBulkSetInventory(g: SkuLinkGroup, ev?: Event) {
  ev?.stopPropagation()
  if (!canEdit.value) return
  if (bulkSetBusy.value || pendingAddInvBulkBusy.value) {
    error.value = '加库存任务进行中，请勿重复点击'
    return
  }
  const qty = Number(bulkQtyDraft.value[g.local_sku])
  if (!Number.isFinite(qty) || qty < 0) {
    error.value = '请输入 ≥0 的整数库存'
    return
  }
  bulkSetBusy.value = g.local_sku
  try {
    let preview: Awaited<ReturnType<typeof api.oversellSkuLinksPlanPreview>> | null = null
    try {
      preview = await api.oversellSkuLinksPlanPreview({
        local_sku: g.local_sku,
        mode: 'bulk_set',
        quantity: Math.round(qty),
        team: teamFilter.value || undefined,
      })
    } catch {
      preview = null
    }
    const operable = preview?.operable_count
    const rejected = preview?.rejected_cross_community_count ?? 0
    const incomplete = preview?.incomplete_count ?? 0
    const countHint =
      operable != null
        ? `可操作 ${operable} 条` +
          (rejected > 0 ? `，共同体剔除 ${rejected} 条` : '') +
          (incomplete > 0 ? `，缺 ID ${incomplete} 条` : '')
        : '（预览失败，将按服务端再次校验）'
    const okConfirm = window.confirm(
      `确认将本地 SKU「${g.local_sku}」下【${teamFilterLabel()}】在售可解析链接\n虚拟库存统一设为 ${Math.round(qty)}？\n${countHint}\n（将真实调用 TikTok API）`,
    )
    if (!okConfirm) return
    error.value = null
    actionMsg.value = null
    const res = await api.oversellSkuLinksBulkSetInventory({
      local_sku: g.local_sku,
      quantity: Math.round(qty),
      team: teamFilter.value || undefined,
    })
    actionMsg.value =
      res.note ||
      `已更新 ${g.local_sku}：${res.success_count}/${res.link_update_count} 条 → ${Math.round(qty)}`
    expanded.value = { ...expanded.value, [g.local_sku]: true }
    try {
      await refreshInventoryForSku(g, { silentMsg: true })
      actionMsg.value = `${actionMsg.value} · 已同步最新线上库存`
    } catch {
      actionMsg.value = `${actionMsg.value} · 加库存完成，但自动刷新库存失败，请手动点「刷新库存」`
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '一键加库存失败'
  } finally {
    bulkSetBusy.value = null
  }
}

async function onUpdateOne(g: SkuLinkGroup, lk: SkuLinkItem) {
  if (!canEdit.value) return
  const k = linkKey(g, lk)
  const qty = Number(editQty.value[k])
  if (!Number.isFinite(qty) || qty < 0) {
    error.value = '请输入 ≥0 的整数库存'
    return
  }
  if (!lk.shop_id || !lk.product_id || !lk.sku_id) {
    error.value = '该链接缺少商品/规格 ID，无法改库存'
    return
  }
  const okConfirm = window.confirm(
    `确认将\n店铺 ${lk.shop_id}\n商品 ${lk.product_id}\n规格 ${lk.sku_id}\n虚拟库存改为 ${Math.round(qty)}？\n（将真实调用 TikTok API）`,
  )
  if (!okConfirm) return
  editBusy.value = k
  error.value = null
  actionMsg.value = null
  try {
    await api.oversellSkuLinksUpdateInventory({
      shop_id: lk.shop_id,
      product_id: lk.product_id,
      sku_id: lk.sku_id,
      quantity: Math.round(qty),
    })
    lk.inventory = Math.round(qty)
    lk.inventory_fetched_at = new Date().toISOString()
    lk.inventory_error = null
    actionMsg.value = `已更新 ${lk.seller_sku || lk.sku_id} → ${Math.round(qty)}`
  } catch (e) {
    error.value = e instanceof Error ? e.message : '改库存失败'
  } finally {
    editBusy.value = null
  }
}

async function applyZeroJobResult(job: {
  status: string
  message: string
  error: string
  result?: Record<string, unknown>
}) {
  const res = (job.result || {}) as Record<string, unknown>
  if (job.status === 'succeeded') {
    const already = Number(res.skipped_already_zero_count || 0)
    actionMsg.value =
      job.message ||
      `调零完成：链接 ${res.link_update_count ?? '—'}，成功 ${res.success_count ?? '—'}，已是0跳过 ${already}`
    if (res.truncated) {
      actionMsg.value += `；注意：已达上限 ${res.limit_skus ?? ''}，可能还有未处理共同体`
    }
    if (res.warning) actionMsg.value += `；${res.warning}`
    error.value = null
    return true
  }
  if (job.status === 'failed' || job.status === 'cancelled') {
    error.value = job.error || job.message || '调零失败'
    return false
  }
  return false
}

async function pollZeroJob(jobId: number) {
  const terminal = new Set(['succeeded', 'failed', 'cancelled'])
  // 大批量可能 10～40 分钟；先立刻查一次，再按间隔轮询
  const maxRounds = 900 // ~45min @ 3s
  for (let i = 0; i < maxRounds; i++) {
    if (i > 0) await new Promise((r) => setTimeout(r, 3000))
    try {
      const { job } = await api.oversellBulkZeroJob(jobId)
      zeroProgress.value = {
        pct: Number(job.progress_pct || 0),
        text: job.message || job.status,
      }
      if (terminal.has(job.status)) {
        return await applyZeroJobResult(job)
      }
    } catch (e) {
      // 短暂网络错误继续轮询
      if (i > 5 && i % 10 === 0) {
        zeroProgress.value = {
          pct: zeroProgress.value?.pct || 0,
          text: e instanceof Error ? `查询进度暂失败：${e.message}` : '查询进度暂失败，重试中…',
        }
      }
    }
  }
  // 超时：若任务仍在跑，不当成失败
  try {
    const { job } = await api.oversellBulkZeroJob(jobId)
    if (job.status === 'queued' || job.status === 'running') {
      actionMsg.value = `调零仍在后台执行（#${jobId}，${Math.round(job.progress_pct || 0)}%）。可离开本页，稍后回来会自动显示进度。`
      error.value = null
      return false
    }
    return await applyZeroJobResult(job)
  } catch {
    actionMsg.value = `调零任务 #${jobId} 仍可能在后台执行，请稍后刷新本页查看结果。`
    error.value = null
    return false
  }
}

async function resumeActiveZeroJob() {
  try {
    const { job } = await api.oversellBulkZeroJobActive()
    if (!job) return
    if (job.status !== 'queued' && job.status !== 'running') return
    zeroBusy.value = true
    if (job.mode === 'one' && job.local_sku) zeroOneBusy.value = job.local_sku
    zeroProgress.value = {
      pct: Number(job.progress_pct || 0),
      text: job.message || '恢复进度…',
    }
    const ok = await pollZeroJob(job.id)
    if (ok) await loadList(true)
  } catch {
    // ignore
  } finally {
    zeroBusy.value = false
    zeroOneBusy.value = null
    zeroProgress.value = null
  }
}

async function onZeroOne(g: SkuLinkGroup, ev?: Event) {
  ev?.stopPropagation()
  if (!canEdit.value) return
  if (!canZeroSku(g)) {
    error.value = `该共同体库存合计>${ZERO_ONE_AVAIL_MAX}，已禁止调零（白名单 SKU 除外）`
    return
  }
  if (!g.links_loaded) {
    await loadLinksForSku(g)
  }
  const picked = selectedZeroLinks(g)
  if (!picked.length) {
    error.value = '请至少勾选一条含完整商品/规格 ID 的链接'
    return
  }
  let preview: Awaited<ReturnType<typeof api.oversellSkuLinksPlanPreview>> | null = null
  try {
    preview = await api.oversellSkuLinksPlanPreview({
      local_sku: g.local_sku,
      mode: 'zero',
    })
  } catch {
    preview = null
  }
  const rejected = preview?.rejected_cross_community_count ?? 0
  const incomplete = preview?.incomplete_count ?? 0
  const countHint =
    `已勾选 ${picked.length} 条` +
    (rejected > 0 ? `，共同体剔除 ${rejected} 条（未勾选的不含在内）` : '') +
    (incomplete > 0 ? `，缺 ID 不可选 ${incomplete} 条` : '')
  const whitelistHint = g.manual_zero_whitelisted
    ? '该 SKU 已在调零白名单，不受库存上限约束。'
    : `仅当共同体合计 avail≤${ZERO_ONE_AVAIL_MAX} 时才会执行。`
  const okConfirm = window.confirm(
    `确认将本地 SKU「${g.local_sku}」下已勾选的 ${picked.length} 条链接虚拟库存调为 0？\n` +
      `${countHint}\n` +
      `${whitelistHint}任务在后台异步跑。`,
  )
  if (!okConfirm) return
  zeroOneBusy.value = g.local_sku
  zeroBusy.value = true
  error.value = null
  actionMsg.value = null
  zeroProgress.value = { pct: 0, text: '已提交…' }
  try {
    const r = await api.oversellSkuLinksZeroOne(
      g.local_sku,
      picked.map((lk) => ({
        shop_id: lk.shop_id,
        product_id: lk.product_id,
        sku_id: lk.sku_id,
      })),
    )
    if (r.async && r.job_id) {
      zeroProgress.value = {
        pct: Number(r.job?.progress_pct || 0),
        text: r.job?.message || '排队中…',
      }
      const ok = await pollZeroJob(r.job_id)
      if (ok) {
        await loadList(true)
        expanded.value = { ...expanded.value, [g.local_sku]: true }
        const refreshed = items.value.find((x) => x.local_sku === g.local_sku)
        if (refreshed) await loadLinksForSku(refreshed)
      }
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '单 SKU 调零失败'
  } finally {
    zeroOneBusy.value = null
    zeroBusy.value = false
    zeroProgress.value = null
  }
}

async function onZeroEmpty() {
  if (!canEdit.value || !isSuperAdmin.value) return
  const okConfirm = window.confirm(
    '将把所有「蓝舸共同体合计库存 ≤ 0」的 SKU 下可解析链接虚拟库存调为 0。\n按共同体去重，异步执行，页面显示进度。确认？',
  )
  if (!okConfirm) return
  zeroBusy.value = true
  error.value = null
  actionMsg.value = null
  zeroProgress.value = { pct: 0, text: '已提交…' }
  try {
    const r = await api.oversellSkuLinksZeroEmpty()
    if (r.async && r.job_id) {
      zeroProgress.value = {
        pct: Number(r.job?.progress_pct || 0),
        text: r.job?.message || '排队中…',
      }
      const ok = await pollZeroJob(r.job_id)
      if (ok) await loadList(true)
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '一键调零失败'
  } finally {
    zeroBusy.value = false
    zeroProgress.value = null
  }
}

watch(invCacheFilter, (curr, prev) => {
  if (prev === undefined) return
  if (curr === 'custom') {
    if (prev && prev !== 'custom') {
      invFetchedStart.value = ''
      invFetchedEnd.value = ''
      page.value = 1
      void loadList()
    }
    return
  }
  applyInvCacheFilter()
})

watch([page, pageSize, availZeroOnly, sortBy, teamFilter], (curr, prev) => {
  if (prev) {
    const [, , prevZero, prevSort, prevTeam] = prev
    const [, , currZero, currSort, currTeam] = curr
    if (prevZero !== currZero || prevSort !== currSort || prevTeam !== currTeam) {
      for (const g of items.value) {
        g.links_loaded = false
        g.links = []
      }
      expanded.value = {}
      if (!productId.value && page.value !== 1) {
        page.value = 1
        return
      }
    }
  }
  void loadList()
})

onMounted(() => {
  if (teamFilterLocked.value && userTeam.value) {
    teamFilter.value = userTeam.value
  } else {
    void loadList()
  }
  void resumeActiveZeroJob()
  window.addEventListener('scroll', onPageScroll, { passive: true })
})
onUnmounted(() => {
  window.removeEventListener('scroll', onPageScroll)
})
</script>

<template>
  <div class="sku-links">
    <header class="hero hero-dark accent-blue fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · SKU Links</p>
        <h1>SKU 链接详情</h1>
        <p class="hero-desc">
          按蓝舸本地 SKU 查看全店<strong>在售</strong>关联链接（来源：订单 / 映射 / 商品同步；仅 ACTIVATE）。
          调库存同样只处理在售链接。线上库存会缓存；「刷新库存」会拉取<strong>全部</strong>可解析链接（分批请求）。
        </p>
      </div>
      <div class="hero-actions">
        <RouterLink class="btn btn-sm btn-ghost-solid" to="/app/tiktok/oversell">
          返回防超卖
        </RouterLink>
        <button
          v-if="isSuperAdmin"
          type="button"
          class="btn btn-sm btn-ghost-solid"
          @click="openPendingAddInvModal"
        >
          待加库存清单
        </button>
        <button
          v-if="isSuperAdmin"
          type="button"
          class="btn btn-sm btn-ghost-solid"
          @click="openZeroSimModal"
        >
          调零演练
        </button>
        <button
          v-if="isSuperAdmin"
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="zeroBusy"
          @click="onZeroEmpty"
        >
          {{
            zeroBusy
              ? zeroProgress
                ? `调零中 ${Math.round(zeroProgress.pct)}%`
                : '调零中…'
              : '零库存 SKU 一键调零'
          }}
        </button>
      </div>
    </header>

    <div v-if="error" class="banner-error" role="alert">{{ error }}</div>
    <p v-if="copyHint" class="banner-ok">{{ copyHint }}</p>
    <p v-if="actionMsg" class="banner-ok">{{ actionMsg }}</p>
    <p v-if="zeroProgress" class="banner-ok muted">{{ zeroProgress.text }}</p>

    <section class="toolbar panel fade-up">
      <form class="search-row" @submit.prevent="search">
        <input
          v-model="qDraft"
          type="search"
          placeholder="搜索本地 SKU"
          aria-label="搜索本地 SKU"
          :disabled="!!productId || !!skuBatch.length"
        />
        <button
          type="submit"
          class="btn btn-sm btn-primary"
          :disabled="!!productId || !!skuBatch.length"
        >
          搜索
        </button>
        <button
          type="button"
          class="btn btn-sm btn-ghost-solid"
          :disabled="!!productId"
          @click="batchSearchOpen = !batchSearchOpen"
        >
          {{ batchSearchOpen ? '收起批量' : '批量 SKU' }}
        </button>
      </form>
      <form class="search-row product-search" @submit.prevent="searchProductId">
        <input
          v-model="productIdDraft"
          type="search"
          inputmode="numeric"
          placeholder="商品 ID 反查本地 SKU"
          aria-label="商品 ID 反查"
        />
        <button type="submit" class="btn btn-sm btn-primary">反查</button>
        <button
          v-if="productId"
          type="button"
          class="btn btn-sm btn-ghost-solid"
          @click="clearProductSearch"
        >
          清除
        </button>
      </form>
      <label v-if="showTeamFilter" class="sort-field">
        <span>店铺团队</span>
        <select
          v-model="teamFilter"
          aria-label="店铺团队筛选"
          :disabled="teamFilterLocked"
        >
          <option v-for="o in TEAM_OPTIONS" :key="o.value || 'all'" :value="o.value">
            {{ o.label }}
          </option>
        </select>
      </label>
      <label class="sort-field">
        <span>排序</span>
        <select v-model="sortBy" aria-label="排序方式" :disabled="!!productId">
          <option value="local_sku">SKU 名称 A→Z</option>
          <option value="-local_sku">SKU 名称 Z→A</option>
          <option value="-listing_count">链接数 高→低</option>
          <option value="listing_count">链接数 低→高</option>
        </select>
      </label>
      <label class="check">
        <input v-model="availZeroOnly" type="checkbox" :disabled="!!productId" />
        仅看共同体库存 ≤ 0
      </label>
      <label class="sort-field inv-cache-field">
        <span>库存缓存</span>
        <select
          v-model="invCacheFilter"
          aria-label="库存缓存时间筛选"
          :disabled="!!productId"
        >
          <option value="">全部</option>
          <option value="never">从未缓存</option>
          <option value="cached">已有缓存</option>
          <option value="stale_24h">超过 24h 未刷新</option>
          <option value="stale_7d">超过 7 天未刷新</option>
          <option value="custom">自定义日期…</option>
        </select>
      </label>
      <DateRangePicker
        v-if="invCacheFilter === 'custom'"
        v-model:start="invFetchedStart"
        v-model:end="invFetchedEnd"
        class="inv-cache-range"
        placeholder="点击选择开始与结束日期"
        :max="invCacheMaxDate"
        compact
        clearable
        :disabled="!!productId"
        @change="onInvCacheRangeChange"
      />
      <button
        v-else-if="invCacheFilter"
        type="button"
        class="btn btn-sm btn-ghost-solid inv-cache-clear"
        :disabled="!!productId"
        @click="clearInvCacheFilter"
      >
        清除缓存筛选
      </button>
      <span v-if="productId" class="muted small product-hint">
        商品 <span class="mono">{{ productId }}</span> → {{ total }} 条结果
        <template v-if="items.length">（{{ items.length }} 个本地 SKU）</template>
      </span>
      <span v-else class="muted small">
        共 {{ total }} 个 SKU
        <template v-if="teamFilter">（{{ teamFilterLabel() }}）</template>
        <template v-if="skuBatch.length"> · 批量 {{ skuBatch.length }} 个</template>
        <template v-if="invCacheFilter"> · {{ invCacheFilterLabel() }}</template>
      </span>
    </section>

    <section v-if="batchSearchOpen && !productId" class="panel batch-search-panel fade-up">
      <p class="muted small batch-search-hint">
        每行一个 SKU，也支持逗号/分号分隔；最多 200 个，精确匹配本地 SKU。
      </p>
      <form class="batch-search-form" @submit.prevent="searchBatch">
        <textarea
          v-model="skuBatchDraft"
          rows="5"
          placeholder="粘贴 SKU 列表&#10;例如：&#10;ABC-001&#10;ABC-002"
          aria-label="批量 SKU"
        />
        <div class="batch-search-actions">
          <button type="submit" class="btn btn-sm btn-primary">批量搜索</button>
          <button
            v-if="skuBatch.length"
            type="button"
            class="btn btn-sm btn-ghost-solid"
            @click="clearBatchSearch"
          >
            清除（当前 {{ skuBatch.length }} 个）
          </button>
        </div>
      </form>
    </section>

    <p v-if="loading" class="muted">加载中…</p>

    <section
      v-else-if="productId && !items.length && !unmappedLinks.length"
      class="panel empty muted fade-up"
    >
      未找到商品 ID「{{ productId }}」对应的本地 SKU 或目录记录
    </section>

    <section v-else-if="unmappedLinks.length" class="panel unmapped-block fade-up">
      <h2 class="unmapped-title">未映射本地 SKU（{{ unmappedLinks.length }} 条规格）</h2>
      <p class="muted small">
        商品目录中有该商品，但尚未匹配蓝舸本地 SKU。
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>店铺</th>
              <th>卖家 SKU</th>
              <th>规格 ID</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(um, i) in unmappedLinks" :key="`${um.shop_id}|${um.sku_id}|${i}`">
              <td class="mono">{{ um.shop_id || '—' }}</td>
              <td class="mono">{{ um.seller_sku || '—' }}</td>
              <td class="mono small">{{ um.sku_id || '—' }}</td>
              <td>{{ um.product_status || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="!loading" class="sku-list fade-up">
      <article v-if="!productId && !items.length" class="panel empty muted">暂无 SKU</article>
      <article
        v-for="g in items"
        :id="`sku-card-${encodeURIComponent(g.local_sku)}`"
        :key="g.local_sku"
        class="sku-card panel"
        :class="{ 'is-expanded': expanded[g.local_sku] }"
      >
        <div class="sku-head-row">
          <button
            type="button"
            class="sku-head"
            :aria-expanded="!!expanded[g.local_sku]"
            @click="toggleExpand(g)"
          >
            <span class="chev" aria-hidden="true">{{
              expanded[g.local_sku] ? '▼' : '▶'
            }}</span>
            <div class="sku-main">
              <div class="sku-title-row">
                <strong class="mono">{{ g.local_sku }}</strong>
                <button
                  type="button"
                  class="btn-copy-sku"
                  title="复制本地 SKU"
                  @click="copyLocalSku(g.local_sku, $event)"
                >
                  复制
                </button>
              </div>
              <span v-if="g.manual_zero_whitelisted" class="pill whitelist-pill" title="已加入调零白名单，不受库存上限约束">
                调零白名单
              </span>
              <span v-if="g.sales_tag" class="pill">{{ g.sales_tag }}</span>
              <span
                v-for="src in g.match_sources || []"
                :key="src"
                class="pill match-src-pill"
              >{{ matchSourceLabel(src) }}</span>
              <span class="muted"
                >链接 {{ g.listing_count }} · 共同体 avail
                <b :class="{ danger: g.avail <= 0 }">{{ g.avail }}</b>
                <template
                  v-if="
                    g.self_avail != null &&
                    g.self_avail !== g.avail
                  "
                >
                  （本SKU {{ g.self_avail }}）
                </template>
                · 日销 V {{ fmtNum(g.v) }} · 可卖天 {{ fmtNum(g.days_left, 1) }}
                <template v-if="g.inventory_fetched_at">
                  · 库存缓存时间：{{ fmtFetchedAt(g.inventory_fetched_at) }}
                </template>
                <template v-else>
                  · <span class="inv-cache-missing">暂无库存缓存</span>
                </template>
              </span>
              <span
                v-if="(g.community_members?.length || 0) > 1"
                class="muted small mono community-hint"
              >
                共同体：{{ g.community_members!.join(' / ') }}
              </span>
              <span
                v-for="(cb, cbi) in g.combo_bundles || []"
                :key="`${g.local_sku}-combo-${cbi}`"
                class="combo-hint muted small"
                :title="(cb.seller_examples || []).join('\n')"
              >
                组合SKU（仅约束 ZH 组合链接）：{{ cb.members.join(' + ') }} · 捆绑可售
                <b :class="{ danger: cb.bundle_avail <= 0 }">{{ cb.bundle_avail }}</b>
                <template v-if="cb.bottleneck">
                  （瓶颈 {{ cb.bottleneck }}={{ cb.member_avails[cb.bottleneck] ?? 0 }}）
                </template>
              </span>
            </div>
          </button>
          <div class="sku-head-actions" @click.stop>
            <button
              type="button"
              class="btn btn-sm btn-ghost-solid"
              :disabled="!!invLoading[g.local_sku] || !!linksLoading[g.local_sku]"
              @click="refreshInventoryForSku(g)"
            >
              {{ refreshBtnLabel(g.local_sku) }}
            </button>
            <button
              type="button"
              class="btn btn-sm btn-ghost-solid"
              :disabled="missingShopsButtonDisabled(g)"
              :title="
                (g.community_avail ?? g.avail) <= 0
                  ? '库存为 0，无需检查未上架店铺'
                  : '查看尚未上架该 SKU 的绑定店铺'
              "
              @click="openMissingShopsModal(g)"
            >
              未上架店铺
            </button>
            <button
              v-if="expanded[g.local_sku]"
              type="button"
              class="btn btn-sm btn-ghost-solid"
              title="收起链接列表并滚回本 SKU 顶部"
              @click="collapseSku(g, $event)"
            >
              收起
            </button>
            <div v-if="canEdit" class="bulk-set-row">
              <input
                v-model.number="bulkQtyDraft[g.local_sku]"
                type="number"
                min="0"
                step="1"
                class="qty-input bulk-qty-input"
                aria-label="批量库存数量"
                :disabled="bulkSetBusy === g.local_sku"
                @click.stop
              />
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="
                  bulkSetBusy === g.local_sku ||
                  !!invLoading[g.local_sku] ||
                  !!linksLoading[g.local_sku]
                "
                title="将该 SKU 下全部在售链接虚拟库存设为左侧数量"
                @click="onBulkSetInventory(g, $event)"
              >
                {{ bulkSetBusy === g.local_sku ? '加库存中…' : '一键加库存' }}
              </button>
            </div>
            <button
              v-if="canEdit"
              type="button"
              class="btn btn-sm btn-primary"
              :disabled="
                zeroOneBusy === g.local_sku ||
                zeroBusy ||
                !canZeroSku(g) ||
                (g.links_loaded && selectedZeroLinks(g).length === 0)
              "
              :title="zeroSkuDisabledReason(g) || '将已勾选链接虚拟库存调零'"
              @click="onZeroOne(g, $event)"
            >
              {{
                zeroOneBusy === g.local_sku
                  ? zeroProgress
                    ? `调零 ${Math.round(zeroProgress.pct)}%`
                    : '调零中…'
                  : '一键调零'
              }}
            </button>
          </div>
        </div>

        <div v-if="expanded[g.local_sku]" class="sku-body">
          <p v-if="linksLoading[g.local_sku]" class="muted small">正在加载链接…</p>
          <p v-else-if="invLoading[g.local_sku]" class="muted small">
            正在刷新线上库存{{ invProgress[g.local_sku] ? `（${invProgress[g.local_sku]}）` : '…' }}
          </p>
          <p v-else-if="g.inventory_fetched_at" class="muted small">
            库存缓存时间：{{ fmtFetchedAt(g.inventory_fetched_at) }}（点「刷新库存」更新）
          </p>
          <p v-else-if="g.links_loaded" class="muted small">
            暂无线上库存缓存，请点「刷新库存」拉取并保存。
          </p>
          <div v-if="g.links_loaded" class="table-wrap">
            <p v-if="canEdit && canZeroSku(g)" class="muted small zero-link-hint">
              已选 {{ selectedZeroLinks(g).length }} / {{ g.links.filter(isZeroLinkOperable).length }} 条可调零链接
            </p>
            <table>
              <thead>
                <tr>
                  <th v-if="canEdit && canZeroSku(g)" class="col-check">
                    <input
                      type="checkbox"
                      :checked="allZeroLinksSelected(g)"
                      :disabled="!g.links.filter(isZeroLinkOperable).length"
                      title="全选/取消全选"
                      @change="toggleAllZeroLinks(g, ($event.target as HTMLInputElement).checked)"
                    />
                  </th>
                  <th>店铺</th>
                  <th>卖家 SKU</th>
                  <th>来源</th>
                  <th>商品 ID</th>
                  <th>规格 ID</th>
                  <th class="num">链接日销</th>
                  <th class="num">近7天</th>
                  <th class="num">线上库存</th>
                  <th v-if="canEdit">改库存</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!g.links.length">
                  <td :colspan="canEdit ? (canZeroSku(g) ? 10 : 9) : 8" class="muted">无关联链接</td>
                </tr>
                <tr v-for="lk in g.links" :key="linkKey(g, lk)">
                  <td v-if="canEdit && canZeroSku(g)" class="col-check">
                    <input
                      v-if="isZeroLinkOperable(lk)"
                      type="checkbox"
                      :checked="zeroLinkSelected[linkKey(g, lk)] !== false"
                      @change="toggleZeroLink(g, lk)"
                    />
                    <span v-else class="muted" title="缺商品/规格 ID，无法调零">—</span>
                  </td>
                  <td class="mono">{{ lk.shop_id || '—' }}</td>
                  <td class="mono">
                    {{ lk.seller_sku || '—' }}
                    <span v-if="lk.is_combo_seller" class="pill combo-pill" title="ZH 组合链接">组合</span>
                    <span
                      v-if="lk.combo_blocked"
                      class="pill warn-pill"
                      :title="`成员缺货，瓶颈 ${lk.combo_bottleneck || '?'}`"
                    >组合缺货</span>
                    <span v-if="lk.incomplete" class="pill warn-pill">缺ID</span>
                  </td>
                  <td>
                    <span class="pill source-pill" :class="sourceClass(lk)">{{
                      sourceLabel(lk)
                    }}</span>
                  </td>
                  <td class="mono small">{{ lk.product_id || '—' }}</td>
                  <td class="mono small">{{ lk.sku_id || '—' }}</td>
                  <td class="num">{{ fmtNum(lk.v) }}</td>
                  <td class="num">{{ lk.sold_7d ?? 0 }}</td>
                  <td class="num">
                    <template v-if="lk.inventory != null">{{ lk.inventory }}</template>
                    <span v-else-if="lk.inventory_error" class="warn" :title="lk.inventory_error"
                      >失败</span
                    >
                    <span v-else class="muted">未缓存</span>
                  </td>
                  <td v-if="canEdit" class="edit-cell">
                    <input
                      v-model.number="editQty[linkKey(g, lk)]"
                      type="number"
                      min="0"
                      step="1"
                      class="qty-input"
                      :disabled="
                        !!editBusy || !lk.product_id || !lk.sku_id
                      "
                    />
                    <button
                      type="button"
                      class="btn btn-sm btn-ghost-solid"
                      :disabled="
                        editBusy === linkKey(g, lk) ||
                        !lk.product_id ||
                        !lk.sku_id
                      "
                      @click="onUpdateOne(g, lk)"
                    >
                      {{ editBusy === linkKey(g, lk) ? '…' : '保存' }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </article>
    </section>

    <Pagination
      v-if="!productId"
      v-model:page="page"
      v-model:page-size="pageSize"
      :total="total"
    />

    <div
      v-if="zeroSimOpen"
      class="zero-sim-mask"
      role="dialog"
      aria-modal="true"
      aria-labelledby="zero-sim-title"
      @click.self="closeZeroSimModal"
    >
      <div class="zero-sim-modal">
        <header class="zero-sim-head">
          <div>
            <h2 id="zero-sim-title">库存调零演练</h2>
            <p class="muted">
              完全模拟真实调零选链规则（共同体校验、跨共同体剔除、缺 ID 跳过、缓存已是 0 跳过），<strong>不会修改任何链接库存</strong>。
            </p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost-solid" @click="closeZeroSimModal">
            关闭
          </button>
        </header>

        <div class="zero-sim-body">
          <label class="zero-sim-label">
            <span>本地 SKU（每行一个，或用逗号分隔）</span>
            <textarea
              v-model="zeroSimInput"
              rows="5"
              placeholder="BBA006&#10;X057&#10;TK-NMB"
              spellcheck="false"
            />
          </label>
          <div class="zero-sim-actions">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="zeroSimLoading || !zeroSimInput.trim()"
              @click="runZeroSimulate"
            >
              {{ zeroSimLoading ? '分析中…' : '生成演练清单' }}
            </button>
          </div>

          <div v-if="zeroSimResult" class="zero-sim-result">
            <div class="zero-sim-summary">
              <span>SKU {{ zeroSimResult.sku_count }}</span>
              <span>将调零链接 {{ zeroSimResult.would_zero_link_count }}</span>
              <span>去重后 {{ zeroSimResult.unique_would_zero_link_count }}</span>
              <span v-if="zeroSimResult.blocked_sku_count">
                被阻断 SKU {{ zeroSimResult.blocked_sku_count }}
              </span>
              <span v-if="zeroSimResult.skipped_already_zero_count">
                已是0跳过 {{ zeroSimResult.skipped_already_zero_count }}
              </span>
              <span v-if="zeroSimResult.incomplete_count">
                缺ID {{ zeroSimResult.incomplete_count }}
              </span>
              <span v-if="zeroSimResult.rejected_cross_community_count">
                共同体剔除 {{ zeroSimResult.rejected_cross_community_count }}
              </span>
            </div>

            <div v-if="!zeroSimResult.items.length" class="muted">无匹配 SKU</div>
            <div v-for="item in zeroSimResult.items" :key="item.local_sku" class="zero-sim-sku-block">
              <button
                type="button"
                class="zero-sim-sku-head"
                @click="toggleZeroSimSku(item.local_sku)"
              >
                <span class="mono">{{ item.local_sku }}</span>
                <span class="muted">
                  共同体 avail={{ item.community_avail }}
                  · 将调零 {{ item.would_zero_count }}
                </span>
                <span v-if="item.blocked" class="sim-blocked">真实调零会被拒绝</span>
                <span class="chev">{{ zeroSimExpanded[item.local_sku] ? '▾' : '▸' }}</span>
              </button>
              <p v-if="item.blocked && item.block_reason" class="sim-block-reason muted">
                {{ item.block_reason }}
              </p>
              <div v-if="zeroSimExpanded[item.local_sku]" class="zero-sim-table-wrap">
                <table v-if="zeroSimFlatLinks(item).length" class="zero-sim-table">
                  <thead>
                    <tr>
                      <th>状态</th>
                      <th>店铺</th>
                      <th>卖家 SKU</th>
                      <th>商品 ID</th>
                      <th>SKU ID</th>
                      <th>当前库存</th>
                      <th>目标</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(lk, i) in zeroSimFlatLinks(item)" :key="`${item.local_sku}-${i}`">
                      <td>
                        <span class="sim-tag" :class="zeroSimStatusClass(lk.status)">
                          {{ zeroSimStatusLabel(lk.status) }}
                        </span>
                      </td>
                      <td class="mono small">{{ lk.shop_id || '—' }}</td>
                      <td class="mono small">{{ lk.seller_sku || '—' }}</td>
                      <td class="mono small">{{ lk.product_id || '—' }}</td>
                      <td class="mono small">{{ lk.sku_id || '—' }}</td>
                      <td>
                        {{
                          lk.inventory != null
                            ? lk.inventory
                            : lk.status === 'would_zero'
                              ? '未缓存'
                              : '—'
                        }}
                      </td>
                      <td>{{ lk.target_qty ?? (lk.status === 'would_zero' ? 0 : '—') }}</td>
                    </tr>
                  </tbody>
                </table>
                <p v-else class="muted">无可展示链接</p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div
      v-if="missingShopsOpen"
      class="zero-sim-mask"
      role="dialog"
      aria-modal="true"
      aria-labelledby="missing-shops-title"
      @click.self="closeMissingShopsModal"
    >
      <div class="zero-sim-modal missing-shops-modal">
        <header class="zero-sim-head">
          <div>
            <h2 id="missing-shops-title">未上架店铺</h2>
            <p class="muted">
              对比系统已绑定 TikTok 店与商品目录在售匹配结果；不调用 TikTok 实时接口。库存为 0 的 SKU 无需检查。
            </p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost-solid" @click="closeMissingShopsModal">
            关闭
          </button>
        </header>

        <div class="zero-sim-body">
          <div class="missing-shops-toolbar">
            <label class="missing-shops-field">
              <span>本地 SKU</span>
              <input
                v-model="missingShopsSkuDraft"
                type="search"
                class="missing-shops-input mono"
                placeholder="输入 SKU 后回车或查询"
                spellcheck="false"
                @keydown.enter.prevent="submitMissingShopsSkuSearch"
              />
            </label>
            <label v-if="showTeamFilter" class="missing-shops-field">
              <span>店铺团队</span>
              <select
                v-model="missingShopsTeam"
                :disabled="teamFilterLocked"
                @change="onMissingShopsTeamChange"
              >
                <option
                  v-for="o in TEAM_OPTIONS"
                  :key="o.value || 'all'"
                  :value="o.value"
                >
                  {{ o.label }}
                </option>
              </select>
            </label>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="missingShopsLoading || !missingShopsSkuDraft.trim()"
              @click="submitMissingShopsSkuSearch"
            >
              {{ missingShopsLoading ? '查询中…' : '查询' }}
            </button>
          </div>

          <div v-if="missingShopsError" class="banner-error" role="alert">
            {{ missingShopsError }}
          </div>

          <div v-if="missingShopsResult" class="missing-shops-summary">
            <span class="mono">{{ missingShopsResult.local_sku }}</span>
            <span>绑定 {{ missingShopsResult.bound_shop_count }}</span>
            <span>已上架 {{ missingShopsResult.listed_shop_count }}</span>
            <span :class="{ danger: missingShopsResult.missing_shop_count > 0 }">
              未上架 {{ missingShopsResult.missing_shop_count }}
            </span>
            <span>共同体库存 {{ missingShopsResult.community_avail }}</span>
            <span v-if="missingShopsResult.days_left != null">
              可卖天 {{ Number(missingShopsResult.days_left).toFixed(1) }}
            </span>
            <span v-if="missingShopsResult.reason" class="missing-shops-reason">
              原因口径：{{ missingShopsResult.reason }}
            </span>
            <span v-if="!missingShopsResult.actionable" class="muted">
              库存为 0，列表仅供参考
            </span>
          </div>

          <div v-if="missingShopsResult" class="zero-sim-table-wrap">
            <table
              v-if="missingShopsResult.missing_shops.length"
              class="zero-sim-table missing-shops-table"
            >
              <thead>
                <tr>
                  <th>店铺</th>
                  <th>店名</th>
                  <th>团队</th>
                  <th>未上架原因</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in missingShopsResult.missing_shops"
                  :key="row.shop_id"
                >
                  <td class="mono small">{{ row.shop_id }}</td>
                  <td class="small">{{ row.shop_name || '—' }}</td>
                  <td class="small">{{ row.team_label || '—' }}</td>
                  <td class="small">{{ row.reason }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="muted">该 SKU 在当前筛选范围内已覆盖全部绑定店铺。</p>
          </div>
          <p v-else-if="missingShopsLoading" class="muted">加载中…</p>
        </div>
      </div>
    </div>

    <div
      v-if="pendingAddInvOpen"
      class="zero-sim-mask"
      role="dialog"
      aria-modal="true"
      aria-labelledby="pending-add-inv-title"
      @click.self="closePendingAddInvModal"
    >
      <div class="zero-sim-modal pending-add-inv-modal">
        <header class="zero-sim-head">
          <div>
            <h2 id="pending-add-inv-title">待加库存链接清单</h2>
            <p class="muted">
              仅处理<strong>蓝舸库存 &gt;5</strong> 的 SKU：点击「加载」会<strong>全量刷新</strong> TikTok 线上库存并重新生成清单。组合卖家 SKU（如 A+B）须<strong>全部成员本地 SKU 均有货（蓝舸&gt;5）</strong>才会补货，否则只补该本地 SKU 的单卖链接。
            </p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost-solid" @click="closePendingAddInvModal">
            关闭
          </button>
        </header>

        <div class="zero-sim-body">
          <div v-if="pendingAddInvLoadError" class="banner-error" role="alert">
            {{ pendingAddInvLoadError }}
          </div>

          <div class="zero-sim-actions pending-add-inv-toolbar">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="pendingAddInvScanBusy"
              @click="onScanPendingAddInv"
            >
              {{
                pendingAddInvScanBusy
                  ? pendingAddInvProgress
                    ? `${pendingAddInvPhaseLabel(pendingAddInvPhase)} ${Math.round(pendingAddInvProgress.pct)}%`
                    : '执行中…'
                  : '加载待加库存链接清单'
              }}
            </button>
            <button
              v-if="isSuperAdmin && pendingAddInvScanBusy && pendingAddInvActiveJobId"
              type="button"
              class="btn btn-sm btn-ghost-solid danger-text"
              :disabled="pendingAddInvCancelling"
              @click="onCancelPendingAddInv"
            >
              {{ pendingAddInvCancelBtnLabel() }}
            </button>
          </div>

          <div v-if="pendingAddInvProgress" class="pending-add-inv-progress">
            <div class="pending-add-inv-progress-meta">
              <span>{{ pendingAddInvPhaseLabel(pendingAddInvPhase) }}</span>
              <span>
                <template v-if="pendingAddInvProgress.total">
                  {{ pendingAddInvProgress.done ?? 0 }}/{{ pendingAddInvProgress.total }}
                  ·
                </template>
                {{ Math.round(pendingAddInvProgress.pct) }}%
              </span>
            </div>
            <div class="pending-add-inv-progress-track" aria-hidden="true">
              <div
                class="pending-add-inv-progress-bar"
                :style="{ width: `${Math.min(100, Math.max(0, pendingAddInvProgress.pct))}%` }"
              />
            </div>
            <p class="muted small">{{ pendingAddInvProgress.text }}</p>
          </div>

          <div v-if="pendingAddInvSummary" class="zero-sim-summary">
            <span v-if="pendingAddInvSummary.scanned_at">
              扫描于 {{ pendingAddInvSummary.scanned_at.replace('T', ' ').slice(0, 19) }}
            </span>
            <span>可见 SKU {{ pendingAddInvSummary.visible_zero_link_skus ?? pendingAddInvItems.length }}</span>
            <span>零库存链接 {{ pendingAddInvSummary.visible_zero_links ?? 0 }}</span>
            <span v-if="pendingAddInvSummary.excluded_low_stock_skus != null">
              排除蓝舸≤{{ pendingAddInvSummary.skip_langex_max ?? 5 }}
              {{ pendingAddInvSummary.excluded_low_stock_skus }} 个 SKU
            </span>
            <span v-if="pendingAddInvSummary.refresh?.skipped_low_stock_skus != null">
              低库存跳过刷新 {{ pendingAddInvSummary.refresh.skipped_low_stock_skus }} 个 SKU
            </span>
            <span v-if="pendingAddInvSummary.refresh?.products_refreshed != null">
              已刷新 {{ pendingAddInvSummary.refresh.products_refreshed }} 个商品
            </span>
            <span v-else-if="pendingAddInvSummary.refresh?.links_refreshed != null">
              已刷新 {{ pendingAddInvSummary.refresh.links_refreshed }} 条链接
            </span>
          </div>
          <p v-else-if="!pendingAddInvScanBusy && !pendingAddInvLoadError" class="muted">
            尚未加载。点击上方按钮：先刷新有库存 SKU 的线上库存，再生成清单（后台异步，带进度条）。
          </p>

          <template v-if="!pendingAddInvDetailSku">
            <div v-if="!pendingAddInvItems.length && !pendingAddInvScanBusy" class="muted">
              暂无待加库存 SKU（或均已忽略）。
            </div>

            <div
              v-if="pendingAddInvItems.length"
              class="pending-add-inv-filter-bar"
            >
              <label class="pending-add-inv-filter-label" for="pending-add-inv-sku-filter">
                本地 SKU 筛选
              </label>
              <input
                id="pending-add-inv-sku-filter"
                v-model="pendingAddInvSkuFilter"
                type="search"
                class="pending-add-inv-filter-input"
                placeholder="输入 SKU 关键字，多个可用逗号或空格分隔"
                autocomplete="off"
              />
              <button
                v-if="pendingAddInvSkuFilter.trim()"
                type="button"
                class="btn btn-sm btn-ghost-solid"
                @click="clearPendingAddInvSkuFilter"
              >
                清除
              </button>
              <span class="muted small pending-add-inv-filter-meta">
                显示 {{ pendingAddInvFilteredItems.length }} / {{ pendingAddInvItems.length }}
              </span>
            </div>

            <div
              v-if="pendingAddInvItems.length && !pendingAddInvFilteredItems.length"
              class="muted pending-add-inv-filter-empty"
            >
              无匹配的本地 SKU，请调整筛选条件。
            </div>

            <div
              v-if="isSuperAdmin && pendingAddInvFilteredItems.length"
              class="pending-add-inv-batch-bar"
            >
              <label class="pending-add-inv-check">
                <input v-model="pendingAddInvAllSelected" type="checkbox" />
                全选当前筛选
              </label>
              <span class="muted small">
                已选 {{ pendingAddInvSelectedCount }} / {{ pendingAddInvFilteredItems.length }}
              </span>
              <button
                type="button"
                class="btn btn-sm btn-primary"
                :disabled="
                  pendingAddInvBatchApplyBusy ||
                  pendingAddInvScanBusy ||
                  !pendingAddInvSelectedCount
                "
                @click="onPendingAddInvBatchApply(false)"
              >
                {{
                  pendingAddInvBatchApplyBusy
                    ? '批量执行中…'
                    : `批量加库存（${pendingAddInvSelectedCount}）`
                }}
              </button>
              <button
                type="button"
                class="btn btn-sm btn-ghost-solid"
                :disabled="
                  pendingAddInvBatchApplyBusy || pendingAddInvScanBusy || !pendingAddInvItems.length
                "
                @click="onPendingAddInvBatchApply(true)"
              >
                全部加库存（清单全体）
              </button>
            </div>

            <div v-if="pendingAddInvBatchProgress" class="pending-add-inv-progress">
              <div class="pending-add-inv-progress-meta">
                <span>批量加库存</span>
                <span>
                  {{ pendingAddInvBatchProgress.done }}/{{ pendingAddInvBatchProgress.total }}
                  · 成功 {{ pendingAddInvBatchProgress.ok }} / 失败
                  {{ pendingAddInvBatchProgress.fail }}
                </span>
              </div>
              <div class="pending-add-inv-progress-track" aria-hidden="true">
                <div
                  class="pending-add-inv-progress-bar pending-add-inv-progress-bar--apply"
                  :style="{
                    width: `${Math.min(
                      100,
                      (pendingAddInvBatchProgress.done /
                        Math.max(1, pendingAddInvBatchProgress.total)) *
                        100,
                    )}%`,
                  }"
                />
              </div>
              <p v-if="pendingAddInvBatchProgress.sku" class="muted small mono">
                正在处理 {{ pendingAddInvBatchProgress.sku }}
              </p>
            </div>

            <div v-if="pendingAddInvFilteredItems.length" class="pending-add-inv-table-wrap">
              <table class="pending-add-inv-table">
                <thead>
                  <tr>
                    <th v-if="isSuperAdmin" class="col-check" />
                    <th>本地 SKU</th>
                    <th class="col-num">蓝舸库存</th>
                    <th class="col-num">零库存链接</th>
                    <th v-if="isSuperAdmin" class="col-qty">加库存数量</th>
                    <th class="col-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in pendingAddInvFilteredItems" :key="item.local_sku">
                    <td v-if="isSuperAdmin" class="col-check">
                      <input
                        type="checkbox"
                        :checked="!!pendingAddInvSelected[item.local_sku]"
                        @change="togglePendingAddInvRow(item.local_sku)"
                      />
                    </td>
                    <td class="mono">{{ item.local_sku }}</td>
                    <td class="num">{{ item.langex_avail }}</td>
                    <td class="num">{{ item.zero_link_count }}</td>
                    <td v-if="isSuperAdmin" class="col-qty">
                      <input
                        v-model.number="pendingAddInvQtyDraft[item.local_sku]"
                        type="number"
                        min="0"
                        step="1"
                        class="qty-input bulk-qty-input"
                        aria-label="加库存数量"
                      />
                    </td>
                    <td class="col-actions">
                      <div class="pending-add-inv-action-row">
                        <button
                          type="button"
                          class="btn btn-sm btn-ghost-solid"
                          @click="openPendingAddInvDetail(item)"
                        >
                          查看链接
                        </button>
                        <template v-if="isSuperAdmin">
                          <button
                            type="button"
                            class="btn btn-sm btn-primary"
                            :disabled="
                              pendingAddInvBulkBusy === item.local_sku ||
                              pendingAddInvBatchApplyBusy
                            "
                            @click="onPendingAddInvBulkSet(item)"
                          >
                            {{
                              pendingAddInvBulkBusy === item.local_sku ? '执行中…' : '加库存'
                            }}
                          </button>
                          <button
                            type="button"
                            class="btn btn-sm btn-ghost-solid danger-text"
                            title="从清单移除"
                            @click="dismissPendingAddInvSku(item)"
                          >
                            移除
                          </button>
                        </template>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>

          <template v-else>
            <div class="pending-add-inv-detail-head">
              <button type="button" class="btn btn-sm btn-ghost-solid" @click="closePendingAddInvDetail">
                ← 返回清单
              </button>
              <span class="mono">{{ pendingAddInvDetailSku }}</span>
              <span v-if="pendingAddInvDetail" class="muted">
                蓝舸 {{ pendingAddInvDetail.langex_avail }} · 链接
                {{ pendingAddInvDetail.link_count }}（可操作 {{ pendingAddInvDetail.operable_count }}）
              </span>
              <div
                v-if="isSuperAdmin && pendingAddInvDetailSku"
                class="pending-add-inv-action-row pending-add-inv-detail-actions"
              >
                <input
                  v-model.number="pendingAddInvQtyDraft[pendingAddInvDetailSku]"
                  type="number"
                  min="0"
                  step="1"
                  class="qty-input bulk-qty-input"
                  aria-label="加库存数量"
                />
                <button
                  type="button"
                  class="btn btn-sm btn-primary"
                  :disabled="
                    pendingAddInvBulkBusy === pendingAddInvDetailSku ||
                    pendingAddInvBatchApplyBusy
                  "
                  @click="onPendingAddInvDetailApply"
                >
                  {{
                    pendingAddInvBulkBusy === pendingAddInvDetailSku ? '执行中…' : '本 SKU 加库存'
                  }}
                </button>
              </div>
            </div>
            <p v-if="pendingAddInvDetailLoading" class="muted">加载链接详情…</p>
            <div v-else-if="pendingAddInvDetail" class="zero-sim-table-wrap">
              <table class="zero-sim-table">
                <thead>
                  <tr>
                    <th>店铺</th>
                    <th>卖家 SKU</th>
                    <th>本地 SKU</th>
                    <th>商品链接</th>
                    <th>线上库存</th>
                    <th>建议加库存</th>
                    <th>备注</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(lk, i) in pendingAddInvDetail.links" :key="`${lk.sku_id}-${i}`">
                    <td>{{ lk.shop_name || lk.shop_id || '—' }}</td>
                    <td class="mono small">{{ lk.seller_sku || '—' }}</td>
                    <td class="mono small">{{ lk.local_sku || '—' }}</td>
                    <td class="small">
                      <RouterLink
                        v-if="lk.product_url"
                        :to="lk.product_url"
                        target="_blank"
                      >
                        {{ lk.product_id || '打开' }}
                      </RouterLink>
                      <a
                        v-if="lk.tiktok_edit_url"
                        :href="lk.tiktok_edit_url"
                        target="_blank"
                        rel="noopener"
                        class="muted"
                      >卖家后台</a>
                    </td>
                    <td class="num">{{ lk.online_inventory }}</td>
                    <td class="num">{{ lk.suggested_add_qty }}</td>
                    <td class="small muted">
                      <span v-if="!lk.operable">共同体剔除</span>
                      <span v-else-if="lk.combo_blocked && lk.is_combo_seller">
                        组合成员缺货
                        <template v-if="lk.combo_bottleneck">
                          （瓶颈 {{ lk.combo_bottleneck }}）
                        </template>
                      </span>
                      <span v-else-if="lk.is_combo_seller">组合可补</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </div>
      </div>
    </div>

    <button
      v-show="showBackTop"
      type="button"
      class="back-top-btn"
      title="回到页面顶部"
      aria-label="回到页面顶部"
      @click="scrollToTop"
    >
      ↑ 顶部
    </button>
  </div>
</template>

<style src="./SkuLinks.css"></style>
