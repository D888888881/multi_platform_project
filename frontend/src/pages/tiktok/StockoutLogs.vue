<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Pagination from '../../components/Pagination.vue'
import { api, type StockoutEpisodeRow } from '../../api/client'
import { useAuth } from '../../stores/auth'
import { formatBeijingTime } from '../../time'
import { toast } from '../../composables/toast'

const { isSuperAdmin } = useAuth()
const route = useRoute()
const router = useRouter()

const focusEpisodeId = ref('')

const items = ref<StockoutEpisodeRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(true)
const userFilter = ref('')
const statusFilter = ref('')
const operators = ref<
  Array<{ user_id: number; username: string; display_name: string }>
>([])
const q = ref('')
const qDraft = ref('')

const bulkOpen = ref(false)
const bulkText = ref('')
const bulkSubmitting = ref(false)
const bulkResult = ref<{
  total: number
  success_count: number
  skipped_count: number
  failed_count: number
  items: Array<{
    local_sku: string
    ok: boolean
    skipped?: string
    error?: string
  }>
} | null>(null)

const bulkPreviewSkus = computed(() => {
  const text = bulkText.value.replace(/[,;\t，；]/g, '\n')
  const seen = new Set<string>()
  const out: string[] = []
  for (const line of text.split(/\r?\n/)) {
    for (const token of line.split(/\s+/)) {
      const sku = token.trim()
      if (!sku || seen.has(sku)) continue
      seen.add(sku)
      out.push(sku)
    }
  }
  return out
})

function openBulk() {
  bulkOpen.value = true
  bulkResult.value = null
}

function closeBulk() {
  if (bulkSubmitting.value) return
  bulkOpen.value = false
}

async function submitBulk() {
  const skus = bulkPreviewSkus.value
  if (!skus.length) {
    toast.warn('请粘贴至少一个本地 SKU')
    return
  }
  if (skus.length > 500) {
    toast.warn('一次最多 500 个 SKU')
    return
  }
  bulkSubmitting.value = true
  try {
    const data = await api.bulkSetStockout({
      local_skus: skus,
      is_stockout: true,
    })
    bulkResult.value = {
      total: data.total,
      success_count: data.success_count,
      skipped_count: data.skipped_count,
      failed_count: data.failed_count,
      items: data.items || [],
    }
    await load()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '批量设置失败')
  } finally {
    bulkSubmitting.value = false
  }
}

function skipLabel(code?: string) {
  if (code === 'already_stockout') return '已是断货中'
  if (code === 'not_stockout') return '本非断货'
  return code || '跳过'
}

async function load() {
  loading.value = true
  try {
    const data = await api.stockoutLogs({
      page: page.value,
      page_size: pageSize.value,
      opened_by: isSuperAdmin.value ? userFilter.value || undefined : undefined,
      status: statusFilter.value || undefined,
      q: q.value || undefined,
      id: focusEpisodeId.value || undefined,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    if (data.operators?.length) {
      operators.value = data.operators
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
  page.value = 1
  void load()
}

function statusClass(row: StockoutEpisodeRow) {
  if (row.is_open) return 'st-open'
  if (row.cancel_source === 'system') return 'st-sys'
  return 'st-user'
}

watch([userFilter, statusFilter], () => {
  page.value = 1
  void load()
})

watch([page, pageSize], () => {
  void load()
})

function clearFocusEpisode() {
  focusEpisodeId.value = ''
  statusFilter.value = ''
  router.replace({ path: route.path })
  void load()
}

function applyRouteQuery() {
  focusEpisodeId.value = String(route.query.id || '').trim()
  const st = String(route.query.status || '').trim()
  if (st) statusFilter.value = st
}

onMounted(() => {
  applyRouteQuery()
  void load()
})

watch(
  () => [route.query.id, route.query.status],
  () => {
    applyRouteQuery()
    void load()
  },
)
</script>

<template>
  <div class="stockout-logs">
    <header class="hero hero-dark accent-red fade-up">
      <div class="hero-copy">
        <p class="eyebrow">TikTok · 断货中</p>
        <h1>断货记录</h1>
        <p class="hero-desc">
          {{ isSuperAdmin ? '全部开闭流水，可按状态 / 开启人筛选' : '仅本人开启的记录，可按状态筛选' }}
          <span class="dot">·</span>
          系统取消会注明「因 SKU 补货取消断货状态」
        </p>
      </div>
      <div class="hero-actions">
        <button type="button" class="btn btn-sm btn-primary" @click="openBulk">
          批量断货
        </button>
        <button type="button" class="btn btn-sm" :disabled="loading" @click="load()">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </header>

    <p v-if="focusEpisodeId" class="hero-focus-banner fade-up">
      当前仅显示断货记录 #{{ focusEpisodeId }}
      <button type="button" @click="clearFocusEpisode">查看全部</button>
    </p>

    <section class="panel fade-up fade-up-d1">
      <div class="panel-toolbar">
        <div class="section-label tight">
          <h2>开闭流水</h2>
          <span class="muted">共 {{ total }} 条</span>
        </div>
        <div class="filters">
          <label class="field compact">
            <span>状态</span>
            <select v-model="statusFilter" aria-label="按状态筛选">
              <option value="">全部状态</option>
              <option value="open">断货中</option>
              <option value="canceled_user">用户取消</option>
              <option value="canceled_system">系统取消</option>
              <option value="canceled">全部已取消</option>
            </select>
          </label>
          <label v-if="isSuperAdmin" class="field compact">
            <span>开启人</span>
            <select v-model="userFilter" aria-label="按开启人筛选">
              <option value="">全部用户</option>
              <option
                v-for="op in operators"
                :key="op.user_id"
                :value="String(op.user_id)"
              >
                {{ op.display_name || op.username }}
              </option>
            </select>
          </label>
          <form class="search" @submit="onSearch">
            <input
              v-model="qDraft"
              placeholder="搜索 SKU"
              aria-label="搜索断货记录 SKU"
            />
            <button type="submit" class="btn btn-primary btn-sm">搜索</button>
          </form>
        </div>
      </div>

      <div class="table-wrap" :class="{ 'is-loading': loading }">
        <table>
          <thead>
            <tr>
              <th>SKU</th>
              <th>开启人</th>
              <th>开启时间</th>
              <th>状态</th>
              <th>取消时间</th>
              <th>取消说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && items.length === 0">
              <td colspan="6" class="empty muted">暂无断货记录</td>
            </tr>
            <tr v-for="row in items" :key="row.id">
              <td class="mono sku">{{ row.local_sku }}</td>
              <td>{{ row.opened_by_display_name || row.opened_by_username || '—' }}</td>
              <td class="muted">{{ formatBeijingTime(row.opened_at) || '—' }}</td>
              <td>
                <span class="stockout-status" :class="statusClass(row)">
                  {{ row.status_label }}
                </span>
              </td>
              <td class="muted">{{ formatBeijingTime(row.canceled_at) || '—' }}</td>
              <td>
                <span v-if="row.cancel_note" class="cancel-note">{{ row.cancel_note }}</span>
                <span v-else class="muted">—</span>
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

    <div v-if="bulkOpen" class="modal-mask" @click.self="closeBulk">
      <div class="modal" @click.stop>
        <header>
          <div>
            <h2>批量设置断货</h2>
            <p class="muted">
              粘贴本地 SKU（换行 / 逗号 / 空格均可）。将同步防超卖「断货」字段，并写入断货记录。
            </p>
          </div>
          <button type="button" class="btn btn-sm" :disabled="bulkSubmitting" @click="closeBulk">
            关闭
          </button>
        </header>

        <label class="bulk-field">
          <span>SKU 列表</span>
          <textarea
            v-model="bulkText"
            rows="12"
            placeholder="每行一个 SKU，例如：&#10;AFS-ZS1311-2&#10;AFS-SO159A-1"
            :disabled="bulkSubmitting"
          />
        </label>
        <p class="muted bulk-hint">
          已识别 <strong>{{ bulkPreviewSkus.length }}</strong> 个 SKU（去重后）
        </p>

        <div v-if="bulkResult" class="bulk-result">
          <p>
            完成：成功
            <strong class="ok">{{ bulkResult.success_count }}</strong>
            · 跳过
            <strong>{{ bulkResult.skipped_count }}</strong>
            · 失败
            <strong class="bad">{{ bulkResult.failed_count }}</strong>
            / 共 {{ bulkResult.total }}
          </p>
          <div v-if="bulkResult.items.some((x) => !x.ok || x.skipped)" class="bulk-result-list">
            <div
              v-for="it in bulkResult.items.filter((x) => !x.ok || x.skipped)"
              :key="it.local_sku"
              class="bulk-result-row"
            >
              <span class="mono">{{ it.local_sku }}</span>
              <span v-if="!it.ok" class="bad">{{ it.error || '失败' }}</span>
              <span v-else class="muted">{{ skipLabel(it.skipped) }}</span>
            </div>
          </div>
        </div>

        <div class="modal-actions">
          <button
            type="button"
            class="btn btn-primary"
            :disabled="bulkSubmitting || !bulkPreviewSkus.length"
            @click="submitBulk"
          >
            {{ bulkSubmitting ? '提交中…' : `确认断货（${bulkPreviewSkus.length}）` }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.stockout-logs {
  --board-ink: #1d1d1f;
  --board-soft: #6e6e73;
  --board-line: rgba(0, 0, 0, 0.08);
}

.hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  border-radius: 20px;
  padding: 22px 22px 18px;
  margin-bottom: 14px;
  background:
    radial-gradient(ellipse 80% 120% at 100% -20%, rgba(176, 0, 32, 0.1), transparent 55%),
    linear-gradient(165deg, #fbfbfd 0%, #f3f0f1 100%);
  border: 1px solid var(--board-line);
}

.eyebrow {
  margin: 0 0 4px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--board-soft);
}

.hero h1 {
  margin: 0 0 6px;
  font-size: 26px;
  font-weight: 650;
  letter-spacing: -0.03em;
}

.hero-desc {
  margin: 0;
  font-size: 13px;
  color: var(--board-soft);
  line-height: 1.5;
}

.dot {
  margin: 0 4px;
  opacity: 0.5;
}

.hero-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}

.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 80;
  background: rgba(28, 25, 23, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}

.modal {
  width: min(640px, 100%);
  max-height: 88vh;
  overflow: auto;
  background: #fff;
  border-radius: 16px;
  padding: 16px 18px;
  box-shadow: 0 24px 60px -24px rgba(28, 25, 23, 0.45);
}

.modal header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
  margin-bottom: 12px;
}

.modal h2 {
  margin: 0 0 4px;
  font-size: 16px;
}

.bulk-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--board-soft);
}

.bulk-field textarea {
  width: 100%;
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 10px 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.45;
  resize: vertical;
  box-sizing: border-box;
}

.bulk-hint {
  margin: 8px 0 0;
  font-size: 12px;
}

.bulk-result {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #fafafa;
  border: 1px solid var(--board-line);
  font-size: 13px;
}

.bulk-result .ok {
  color: #166534;
}

.bulk-result .bad {
  color: #b00020;
}

.bulk-result-list {
  margin-top: 8px;
  max-height: 180px;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.bulk-result-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
}

.modal-actions {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.banner {
  margin-bottom: 12px;
}

.panel {
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.94);
  border: 1px solid var(--board-line);
  box-shadow: var(--shadow-soft);
  padding: 14px 16px 10px;
}

.panel-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.section-label {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.section-label h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}

.filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.field {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--board-soft);
}

.field select {
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 6px 10px;
  min-height: 32px;
  background: #fff;
}

.search {
  display: inline-flex;
  gap: 8px;
  align-items: center;
}

.search input {
  border: 1px solid var(--board-line);
  border-radius: 10px;
  padding: 6px 10px;
  min-width: 160px;
  min-height: 32px;
}

.table-wrap {
  overflow-x: auto;
  border-radius: 12px;
  border: 1px solid var(--board-line);
}

.table-wrap.is-loading {
  opacity: 0.65;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

th,
td {
  padding: 10px 12px;
  text-align: left;
  border-bottom: 1px solid var(--board-line);
}

th {
  font-size: 11px;
  font-weight: 650;
  color: var(--board-soft);
  background: #fafafa;
}

.sku {
  font-weight: 600;
}

.empty {
  text-align: center;
  padding: 28px 12px;
}

.stockout-status {
  display: inline-block;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 8px;
  border-radius: 8px;
}

.stockout-status.st-open {
  background: rgba(176, 0, 32, 0.1);
  color: #b00020;
}

.stockout-status.st-sys {
  background: rgba(0, 113, 227, 0.1);
  color: #0071e3;
}

.stockout-status.st-user {
  background: rgba(110, 110, 115, 0.12);
  color: #6e6e73;
}

.cancel-note {
  font-size: 12px;
  color: var(--board-ink);
}

.muted {
  color: var(--board-soft);
}

.err {
  color: #d70015;
  font-size: 13px;
}

.fade-up {
  animation: fadeUp 0.45s ease both;
}

.fade-up-d1 {
  animation-delay: 0.06s;
}

@keyframes fadeUp {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>
