<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type SkuLinkGroup,
  type SkuLinkItem,
  type SkuLinkUnmapped,
} from '../../api/client'
import { useAuth } from '../../stores/auth'

const { isSuperAdmin } = useAuth()

const items = ref<SkuLinkGroup[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const qDraft = ref('')
const q = ref('')
const productIdDraft = ref('')
const productId = ref('')
const unmappedLinks = ref<SkuLinkUnmapped[]>([])
const availZeroOnly = ref(false)
/** local_sku | -listing_count | listing_count */
const sortBy = ref('local_sku')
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

function linkKey(g: SkuLinkGroup, lk: SkuLinkItem) {
  return `${g.local_sku}|${lk.shop_id}|${lk.product_id}|${lk.sku_id}`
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
      const data = await api.oversellSkuLinksByProduct(productId.value)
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
      avail_zero: availZeroOnly.value || undefined,
      page: page.value,
      page_size: pageSize.value,
      sort: sortBy.value || undefined,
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
  q.value = qDraft.value.trim()
  page.value = 1
  void loadList()
}

function searchProductId() {
  const pid = productIdDraft.value.trim()
  if (!pid) {
    clearProductSearch()
    return
  }
  q.value = ''
  qDraft.value = ''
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
    const detail = await api.oversellSkuLinksDetail(g.local_sku)
    g.links = detail.links || []
    g.listing_count = detail.listing_count
    g.avail = detail.avail
    g.self_avail = detail.self_avail
    g.community_members = detail.community_members
    g.inventory_cached = detail.inventory_cached
    g.inventory_fetched_at = detail.inventory_fetched_at
    g.links_loaded = true
    syncEditQty([g])
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载链接失败'
  } finally {
    linksLoading.value = { ...linksLoading.value, [g.local_sku]: false }
  }
}

async function refreshInventoryForSku(g: SkuLinkGroup) {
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
  try {
    const res = await api.oversellSkuLinksFetchInventory(
      links.map((lk) => ({
        shop_id: lk.shop_id,
        product_id: lk.product_id,
        sku_id: lk.sku_id,
      })),
    )
    const map = new Map(
      res.items.map((it) => [
        `${it.shop_id}|${it.product_id}|${it.sku_id}`,
        it,
      ]),
    )
    const nowIso = new Date().toISOString()
    g.links = g.links.map((lk) => {
      const hit = map.get(`${lk.shop_id}|${lk.product_id}|${lk.sku_id}`)
      if (!hit) return lk
      const next = {
        ...lk,
        inventory: hit.inventory,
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
    actionMsg.value = `已刷新 ${g.local_sku} 线上库存（${res.count} 条）`
  } catch (e) {
    error.value = e instanceof Error ? e.message : '刷新线上库存失败'
  } finally {
    invLoading.value = { ...invLoading.value, [g.local_sku]: false }
  }
}

async function onBulkSetInventory(g: SkuLinkGroup, ev?: Event) {
  ev?.stopPropagation()
  if (!canEdit.value || !isSuperAdmin.value) return
  const qty = Number(bulkQtyDraft.value[g.local_sku])
  if (!Number.isFinite(qty) || qty < 0) {
    error.value = '请输入 ≥0 的整数库存'
    return
  }
  let preview: Awaited<ReturnType<typeof api.oversellSkuLinksPlanPreview>> | null = null
  try {
    preview = await api.oversellSkuLinksPlanPreview({
      local_sku: g.local_sku,
      mode: 'bulk_set',
      quantity: Math.round(qty),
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
    `确认将本地 SKU「${g.local_sku}」下在售可解析链接\n虚拟库存统一设为 ${Math.round(qty)}？\n${countHint}\n（将真实调用 TikTok API）`,
  )
  if (!okConfirm) return
  bulkSetBusy.value = g.local_sku
  error.value = null
  actionMsg.value = null
  try {
    const res = await api.oversellSkuLinksBulkSetInventory({
      local_sku: g.local_sku,
      quantity: Math.round(qty),
    })
    actionMsg.value =
      res.note ||
      `已更新 ${g.local_sku}：${res.success_count}/${res.link_update_count} 条 → ${Math.round(qty)}`
    expanded.value = { ...expanded.value, [g.local_sku]: true }
    await loadLinksForSku(g)
    await refreshInventoryForSku(g)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '一键加库存失败'
  } finally {
    bulkSetBusy.value = null
  }
}

async function onUpdateOne(g: SkuLinkGroup, lk: SkuLinkItem) {
  if (!canEdit.value || !isSuperAdmin.value) return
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
  if (!canEdit.value || !isSuperAdmin.value) return
  if ((g.avail ?? 0) > 0) {
    error.value = '该共同体库存合计 > 0，已禁止调零（避免误伤同组仍有货的 SKU）'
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
  const operable = preview?.operable_count
  const rejected = preview?.rejected_cross_community_count ?? 0
  const incomplete = preview?.incomplete_count ?? 0
  const countHint =
    operable != null
      ? `可操作调零 ${operable} 条` +
        (rejected > 0 ? `，共同体剔除 ${rejected} 条` : '') +
        (incomplete > 0 ? `，缺 ID 跳过 ${incomplete} 条` : '')
      : ''
  const okConfirm = window.confirm(
    `确认将本地 SKU「${g.local_sku}」共同体下全部可解析链接的虚拟库存调为 0？\n` +
      (countHint ? `${countHint}\n` : '') +
      `仅当共同体合计 avail≤0 时才会执行。任务在后台异步跑。`,
  )
  if (!okConfirm) return
  zeroOneBusy.value = g.local_sku
  zeroBusy.value = true
  error.value = null
  actionMsg.value = null
  zeroProgress.value = { pct: 0, text: '已提交…' }
  try {
    const r = await api.oversellSkuLinksZeroOne(g.local_sku)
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

watch([page, pageSize, availZeroOnly, sortBy], (curr, prev) => {
  if (productId.value) return
  // 排序/筛选项变化时回到第 1 页（避免双请求：先改 page 再由 page watch 触发）
  if (prev) {
    const [, , prevZero, prevSort] = prev
    const [, , currZero, currSort] = curr
    if (prevZero !== currZero || prevSort !== currSort) {
      if (page.value !== 1) {
        page.value = 1
        return
      }
    }
  }
  void loadList()
})

onMounted(() => {
  void loadList()
  void resumeActiveZeroJob()
})
</script>

<template>
  <div class="sku-links">
    <header class="hero fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · SKU Links</p>
        <h1>SKU 链接详情</h1>
        <p class="hero-desc">
          按蓝舸本地 SKU 查看全店<strong>在售</strong>关联链接（来源：订单 / 映射 / 商品同步；仅 ACTIVATE）。
          调库存同样只处理在售链接。线上库存会缓存；展开只看已保存数据，需要时点「刷新库存」。
        </p>
      </div>
      <div class="hero-actions">
        <RouterLink class="btn btn-sm btn-ghost-solid" to="/app/tiktok/oversell">
          返回防超卖
        </RouterLink>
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
          :disabled="!!productId"
        />
        <button type="submit" class="btn btn-sm btn-primary" :disabled="!!productId">
          搜索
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
      <span v-if="productId" class="muted small product-hint">
        商品 <span class="mono">{{ productId }}</span> → {{ total }} 条结果
        <template v-if="items.length">（{{ items.length }} 个本地 SKU）</template>
      </span>
      <span v-else class="muted small">共 {{ total }} 个 SKU</span>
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
      <article v-for="g in items" :key="g.local_sku" class="sku-card panel">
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
                · 日销 V {{ fmtNum(g.v) }} · 可卖天 {{ fmtNum(g.days_left, 1) }}</span
              >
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
              {{ invLoading[g.local_sku] ? '刷新中…' : '刷新库存' }}
            </button>
            <div v-if="isSuperAdmin" class="bulk-set-row">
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
              v-if="isSuperAdmin"
              type="button"
              class="btn btn-sm btn-primary"
              :disabled="zeroOneBusy === g.local_sku || zeroBusy || g.avail > 0"
              :title="g.avail > 0 ? '共同体库存>0，禁止调零' : '将本共同体可解析链接调零'"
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
          <p v-else-if="invLoading[g.local_sku]" class="muted small">正在刷新线上库存…</p>
          <p v-else-if="g.inventory_fetched_at" class="muted small">
            库存缓存时间：{{ fmtFetchedAt(g.inventory_fetched_at) }}（点「刷新库存」更新）
          </p>
          <p v-else-if="g.links_loaded" class="muted small">
            暂无线上库存缓存，请点「刷新库存」拉取并保存。
          </p>
          <div v-if="g.links_loaded" class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>店铺</th>
                  <th>卖家 SKU</th>
                  <th>来源</th>
                  <th>商品 ID</th>
                  <th>规格 ID</th>
                  <th class="num">链接日销</th>
                  <th class="num">近7天</th>
                  <th class="num">线上库存</th>
                  <th v-if="isSuperAdmin">改库存</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!g.links.length">
                  <td :colspan="isSuperAdmin ? 9 : 8" class="muted">无关联链接</td>
                </tr>
                <tr v-for="lk in g.links" :key="linkKey(g, lk)">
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
                  <td v-if="isSuperAdmin" class="edit-cell">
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
  </div>
</template>

<style src="./SkuLinks.css"></style>
