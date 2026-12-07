<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DateRangePicker from '../../components/DateRangePicker.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type BulkZeroLinksJob,
  type SkuLinkItem,
  type StockZeroEventRow,
} from '../../api/client'
import { useAuth } from '../../stores/auth'
import { formatBeijingTime, mexicoDateAddDays, mexicoToday } from '../../time'

const { canEditInventory, isSuperAdmin } = useAuth()
const route = useRoute()
const router = useRouter()

const items = ref<StockZeroEventRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const unseenOpen = ref(0)
const loading = ref(true)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)

const q = ref('')
const qDraft = ref('')
const statusFilter = ref('')
const dateFrom = ref('')
const dateTo = ref('')

const detailOpen = ref(false)
const detailLoading = ref(false)
const detailSku = ref('')
const detailLinks = ref<SkuLinkItem[]>([])
const detailEvent = ref<StockZeroEventRow | null>(null)

const zeroBusy = ref(false)
const zeroProgress = ref<{ pct: number; text: string } | null>(null)
const detectBusy = ref(false)

const canZero = computed(() => canEditInventory.value)
const maxDate = computed(() => mexicoToday())

function defaultDateRange() {
  const today = mexicoToday()
  dateTo.value = today
  dateFrom.value = mexicoDateAddDays(-6, today)
}

async function load() {
  loading.value = true
  error.value = null
  try {
    const data = await api.stockZeroList({
      page: page.value,
      page_size: pageSize.value,
      q: q.value || undefined,
      date_from: dateFrom.value || undefined,
      date_to: dateTo.value || undefined,
      status: statusFilter.value || undefined,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    unseenOpen.value = data.unseen_open
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function markSeen() {
  try {
    await api.stockZeroMarkSeen()
    unseenOpen.value = 0
    for (const row of items.value) {
      row.todo_seen = true
    }
  } catch {
    /* ignore */
  }
}

async function pollZeroJob(jobId: number): Promise<boolean> {
  for (let i = 0; i < 120; i++) {
    await new Promise((r) => setTimeout(r, 1500))
    const data = await api.oversellBulkZeroJob(jobId)
    const job = data.job as BulkZeroLinksJob
    zeroProgress.value = {
      pct: Number(job.progress_pct || 0),
      text: job.message || '执行中…',
    }
    if (job.status === 'succeeded') {
      msg.value = job.message || '调零完成'
      return true
    }
    if (job.status === 'failed' || job.status === 'cancelled') {
      error.value = job.error || job.message || '调零失败'
      return false
    }
  }
  error.value = '调零超时，请在消息或日志中查看结果'
  return false
}

async function openDetail(row: StockZeroEventRow) {
  detailOpen.value = true
  detailLoading.value = true
  detailSku.value = row.local_sku
  detailEvent.value = row
  detailLinks.value = []
  try {
    const data = await api.stockZeroDetail({ id: row.id, local_sku: row.local_sku })
    detailEvent.value = data.event
    detailLinks.value = data.links || []
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载详情失败'
    detailOpen.value = false
  } finally {
    detailLoading.value = false
  }
}

function closeDetail() {
  detailOpen.value = false
  detailLinks.value = []
  detailEvent.value = null
}

async function zeroSku(row: StockZeroEventRow, links?: SkuLinkItem[]) {
  if (!canZero.value) return
  const picked =
    links ??
    detailLinks.value.filter(
      (lk) => lk.shop_id && lk.product_id && lk.sku_id && !lk.incomplete,
    )
  const okConfirm = window.confirm(
    `确认将「${row.local_sku}」${picked.length ? ` ${picked.length} 条` : '全部'}关联链接虚拟库存调为 0？\n任务在后台异步执行。`,
  )
  if (!okConfirm) return
  zeroBusy.value = true
  error.value = null
  msg.value = null
  zeroProgress.value = { pct: 0, text: '已提交…' }
  try {
    const r = await api.stockZeroZeroOne(
      row.local_sku,
      picked.length
        ? picked.map((lk) => ({
            shop_id: lk.shop_id,
            product_id: lk.product_id,
            sku_id: lk.sku_id,
          }))
        : undefined,
    )
    if (r.async && r.job_id) {
      const ok = await pollZeroJob(r.job_id)
      if (ok) {
        row.adjusted_at = new Date().toISOString()
        await load()
      }
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '调零失败'
  } finally {
    zeroBusy.value = false
    zeroProgress.value = null
  }
}

async function zeroAllOpen() {
  if (!isSuperAdmin.value) return
  const openN = items.value.filter((r) => r.is_open && !r.adjusted_at).length
  const okConfirm = window.confirm(
    `将对所有「共同体库存 ≤ 0」的 SKU 关联链接执行一键调零（与 SKU 链接页口径一致）。\n当前页未调零约 ${openN} 条，确认？`,
  )
  if (!okConfirm) return
  zeroBusy.value = true
  error.value = null
  msg.value = null
  zeroProgress.value = { pct: 0, text: '已提交…' }
  try {
    const r = await api.oversellSkuLinksZeroEmpty()
    if (r.async && r.job_id) {
      const ok = await pollZeroJob(r.job_id)
      if (ok) await load()
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '一键调零失败'
  } finally {
    zeroBusy.value = false
    zeroProgress.value = null
  }
}

async function runDetect() {
  detectBusy.value = true
  msg.value = null
  error.value = null
  try {
    const r = await api.stockZeroDetect()
    if (r.baseline_only) {
      msg.value = '已建立库存基线，下次库存变化时将自动记录归零 SKU'
    } else {
      msg.value = `检测完成：新增 ${r.created}，补货关闭 ${r.closed}`
    }
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '检测失败'
  } finally {
    detectBusy.value = false
  }
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
  page.value = 1
  void load()
}

function applyRouteQuery() {
  const st = String(route.query.status || '').trim()
  if (st) statusFilter.value = st
}

watch([statusFilter, dateFrom, dateTo], () => {
  page.value = 1
  void load()
})

watch([page, pageSize], () => {
  void load()
})

onMounted(async () => {
  defaultDateRange()
  applyRouteQuery()
  await load()
  await markSeen()
  if (route.query.status) {
    void router.replace({ path: route.path })
  }
})
</script>

<template>
  <div class="stock-zero-list">
    <header class="hero hero-dark accent-red fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · 库存归零</p>
        <h1>断货清单</h1>
        <p class="hero-desc">
          记录共同体库存从有货变为 0 的 SKU（库存同步 / 出单扣减后自动检测）
          <span v-if="unseenOpen > 0" class="badge-new">新增 {{ unseenOpen }}</span>
        </p>
      </div>
      <div class="hero-actions">
        <button
          type="button"
          class="btn btn-sm btn-ghost-solid"
          :disabled="detectBusy || loading"
          @click="runDetect"
        >
          {{ detectBusy ? '检测中…' : '立即检测' }}
        </button>
        <button
          v-if="isSuperAdmin"
          type="button"
          class="btn btn-sm btn-ghost-solid"
          :disabled="zeroBusy || loading"
          @click="zeroAllOpen"
        >
          一键调零（零库存 SKU）
        </button>
        <button type="button" class="btn btn-sm btn-primary" :disabled="loading" @click="load()">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </header>

    <p v-if="error" class="err banner fade-up">{{ error }}</p>
    <p v-if="msg" class="ok banner fade-up">{{ msg }}</p>
    <p v-if="zeroProgress" class="progress-hint fade-up">
      调零进度 {{ zeroProgress.pct.toFixed(0) }}% · {{ zeroProgress.text }}
    </p>

    <section class="panel fade-up fade-up-d1">
      <div class="panel-toolbar">
        <div class="section-label tight">
          <h2>归零 SKU</h2>
          <span class="muted">共 {{ total }} 条</span>
        </div>
        <div class="filters">
          <label class="field compact">
            <span>状态</span>
            <select v-model="statusFilter">
              <option value="">全部</option>
              <option value="open">仍为零库存</option>
              <option value="closed">已补货</option>
              <option value="unseen">待处理（新进入）</option>
            </select>
          </label>
          <DateRangePicker
            v-model:start="dateFrom"
            v-model:end="dateTo"
            label="归零日期"
            placeholder="选择开始与结束日期"
            :max="maxDate"
            compact
            clearable
          />
          <form class="search" @submit="onSearch">
            <input v-model="qDraft" placeholder="搜索 SKU" />
            <button type="submit" class="btn btn-primary btn-sm">搜索</button>
          </form>
        </div>
      </div>

      <div class="table-wrap" :class="{ 'is-loading': loading }">
        <table>
          <thead>
            <tr>
              <th>SKU</th>
              <th>归零前库存</th>
              <th>当前库存</th>
              <th>归零时间</th>
              <th>日销 V</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && items.length === 0">
              <td colspan="7" class="empty muted">所选时间范围内暂无归零 SKU</td>
            </tr>
            <tr v-for="row in items" :key="row.id">
              <td class="mono sku">
                {{ row.local_sku }}
                <span v-if="!row.todo_seen && row.is_open" class="tag-new">新</span>
              </td>
              <td class="num">{{ row.prev_avail }}</td>
              <td class="num" :class="{ danger: row.current_avail <= 0 }">
                {{ row.current_avail }}
              </td>
              <td class="muted">{{ formatBeijingTime(row.zeroed_at) || '—' }}</td>
              <td class="num">{{ row.v != null ? row.v.toFixed(2) : '—' }}</td>
              <td>
                <span class="st-pill" :class="row.is_open ? 'open' : 'closed'">
                  {{ row.is_open ? '零库存' : '已补货' }}
                </span>
                <span v-if="row.adjusted_at" class="st-pill adj">已调零</span>
              </td>
              <td class="actions">
                <button type="button" class="btn btn-sm btn-ghost-solid" @click="openDetail(row)">
                  详情
                </button>
                <button
                  v-if="canZero && row.is_open"
                  type="button"
                  class="btn btn-sm btn-primary"
                  :disabled="zeroBusy"
                  @click="zeroSku(row)"
                >
                  调零
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </section>

    <div v-if="detailOpen" class="drawer-backdrop" @click.self="closeDetail">
      <aside class="drawer">
        <header class="drawer-head">
          <div>
            <h3>{{ detailSku }}</h3>
            <p v-if="detailEvent" class="muted small">
              {{ detailEvent.prev_avail }} → {{ detailEvent.current_avail }} ·
              {{ formatBeijingTime(detailEvent.zeroed_at) }}
            </p>
          </div>
          <button type="button" class="close" @click="closeDetail">×</button>
        </header>
        <div v-if="detailLoading" class="drawer-body muted">加载链接…</div>
        <div v-else class="drawer-body">
          <p class="muted small">关联链接 {{ detailLinks.length }} 条</p>
          <div class="link-scroll">
            <table v-if="detailLinks.length">
              <thead>
                <tr>
                  <th>店铺</th>
                  <th>卖家 SKU</th>
                  <th>来源</th>
                  <th>3日销</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(lk, i) in detailLinks" :key="`${lk.shop_id}-${lk.sku_id}-${i}`">
                  <td class="mono">{{ lk.shop_id }}</td>
                  <td class="mono">{{ lk.seller_sku || '—' }}</td>
                  <td>{{ lk.link_source_label || lk.link_source || '—' }}</td>
                  <td class="num">{{ lk.sold_3d ?? '—' }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="muted">暂无可展示链接</p>
          </div>
        </div>
        <footer v-if="detailEvent && canZero && detailEvent.is_open" class="drawer-foot">
          <button
            type="button"
            class="btn btn-primary"
            :disabled="zeroBusy || detailLoading"
            @click="detailEvent && zeroSku(detailEvent, detailLinks)"
          >
            调零全部链接
          </button>
        </footer>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.stock-zero-list {
  --board-ink: #1d1d1f;
  --board-soft: #6e6e73;
  --board-line: rgba(0, 0, 0, 0.08);
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.badge-new {
  display: inline-block;
  margin-left: 8px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #ff3b30;
  color: #fff;
  font-size: 12px;
  font-weight: 600;
}

.panel {
  background: var(--surface);
  border: 1px solid var(--board-line);
  border-radius: 16px;
  padding: 16px;
}

.panel-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  justify-content: space-between;
  margin-bottom: 12px;
}

.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: flex-end;
}

.field.compact {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--board-soft);
}

.field.compact input,
.field.compact select {
  padding: 6px 8px;
  border-radius: 8px;
  border: 1px solid var(--board-line);
  font-size: 13px;
}

.search {
  display: flex;
  gap: 6px;
}

.search input {
  min-width: 140px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--board-line);
}

.table-wrap {
  overflow: auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

th,
td {
  padding: 10px 8px;
  border-bottom: 1px solid var(--board-line);
  text-align: left;
}

.mono {
  font-family: ui-monospace, monospace;
  font-size: 12px;
}

.num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.num.danger {
  color: #ff3b30;
  font-weight: 600;
}

.actions {
  display: flex;
  gap: 6px;
  white-space: nowrap;
}

.st-pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.st-pill.open {
  background: rgba(255, 59, 48, 0.12);
  color: #c9342b;
}

.st-pill.closed {
  background: rgba(0, 0, 0, 0.06);
  color: var(--board-soft);
}

.st-pill.adj {
  margin-left: 4px;
  background: rgba(0, 122, 255, 0.1);
  color: #007aff;
}

.tag-new {
  margin-left: 6px;
  font-size: 10px;
  color: #ff3b30;
  font-weight: 700;
}

.banner.err {
  color: #c9342b;
  background: rgba(255, 59, 48, 0.08);
  padding: 10px 12px;
  border-radius: 10px;
}

.banner.ok {
  color: #1a7f37;
  background: rgba(52, 199, 89, 0.1);
  padding: 10px 12px;
  border-radius: 10px;
}

.progress-hint {
  font-size: 13px;
  color: var(--board-soft);
}

.drawer-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.35);
  z-index: 100;
  display: flex;
  justify-content: flex-end;
}

.drawer {
  width: min(520px, 100vw);
  height: 100%;
  background: var(--surface, #fff);
  display: flex;
  flex-direction: column;
  box-shadow: -8px 0 24px rgba(0, 0, 0, 0.12);
}

.drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  padding: 16px 20px;
  border-bottom: 1px solid var(--board-line);
}

.drawer-head h3 {
  margin: 0;
  font-size: 18px;
}

.drawer-head .close {
  border: none;
  background: transparent;
  font-size: 24px;
  cursor: pointer;
  line-height: 1;
}

.drawer-body {
  flex: 1;
  overflow: auto;
  padding: 16px 20px;
}

.link-scroll {
  overflow: auto;
  max-height: calc(100vh - 200px);
}

.drawer-foot {
  padding: 12px 20px;
  border-top: 1px solid var(--board-line);
}

.small {
  font-size: 12px;
}

.empty {
  text-align: center;
  padding: 24px;
}
</style>
