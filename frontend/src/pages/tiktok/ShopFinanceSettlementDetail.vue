<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type FinanceSettlementExportJob,
  type FinanceSettlementOrderRow,
} from '../../api/client'

const route = useRoute()
const router = useRouter()

const jobId = ref(0)
const job = ref<FinanceSettlementExportJob | null>(null)
const rows = ref<FinanceSettlementOrderRow[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const hasMore = ref(false)
const loading = ref(false)
const exporting = ref(false)
const forceRefreshing = ref(false)
const cancelling = ref(false)
const error = ref<string | null>(null)

const jobActive = computed(() => {
  const s = job.value?.status
  return s === 'queued' || s === 'running'
})

const statusLabel = computed(() => {
  const s = job.value?.status || ''
  if (s === 'queued') return '排队中'
  if (s === 'running') return '导出中'
  if (s === 'succeeded') return '成功'
  if (s === 'failed') return '失败'
  if (s === 'cancelled') return '已取消'
  return s || '—'
})

function fmtMoney(v: number | null | undefined, cur?: string) {
  const n = Number(v ?? 0)
  const c = cur || job.value?.currency || 'MXN'
  const prefix = c === 'MXN' ? 'MX$' : c === 'USD' ? '$' : `${c} `
  return `${prefix}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function formatTime(iso: string | null | undefined) {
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

async function loadJob() {
  if (!jobId.value) return
  loading.value = true
  error.value = null
  try {
    const data = await api.tiktokFinanceSettlementJobPreview({
      job_id: jobId.value,
      page: page.value,
      page_size: pageSize.value,
    })
    job.value = data.job
    rows.value = data.items
    total.value = data.total
    hasMore.value = !!data.has_more
  } catch (e) {
    if (job.value == null) {
      try {
        const detail = await api.tiktokFinanceSettlementJobDetail(jobId.value)
        job.value = detail.job
      } catch {
        // ignore
      }
    }
    error.value = e instanceof Error ? e.message : '加载详情失败'
    rows.value = []
  } finally {
    loading.value = false
  }
}

async function downloadExcel() {
  if (!jobId.value) return
  exporting.value = true
  error.value = null
  try {
    const { blob, filename } = await api.tiktokFinanceSettlementJobDownload(jobId.value)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '下载失败'
  } finally {
    exporting.value = false
  }
}

function goBack() {
  router.push({ name: 'tiktok-finance' })
}

async function cancelJob() {
  if (!jobId.value || !jobActive.value) return
  cancelling.value = true
  error.value = null
  try {
    const data = await api.tiktokFinanceSettlementJobCancel(jobId.value)
    job.value = data.job
  } catch (e) {
    error.value = e instanceof Error ? e.message : '取消失败'
  } finally {
    cancelling.value = false
  }
}

async function forceReExport() {
  if (!job.value) return
  forceRefreshing.value = true
  error.value = null
  try {
    await api.tiktokFinanceSettlementJobsCreate({
      settle_start: job.value.settle_start,
      settle_end: job.value.settle_end,
      all_shops: job.value.is_all_shops,
      shop_id: job.value.is_all_shops ? undefined : job.value.shop_id,
      force_refresh: true,
    })
    router.push({ name: 'tiktok-finance' })
  } catch (e) {
    error.value = e instanceof Error ? e.message : '强制重拉失败'
  } finally {
    forceRefreshing.value = false
  }
}

watch(page, () => {
  void loadJob()
})

onMounted(() => {
  jobId.value = Number(route.params.jobId)
  if (!jobId.value) {
    error.value = '无效的任务 ID'
    return
  }
  void loadJob()
})
</script>

<template>
  <div class="page">
    <header class="head">
      <div>
        <button type="button" class="btn btn-secondary btn-sm" @click="goBack">← 返回</button>
        <h1>结算单导出详情</h1>
        <p v-if="job" class="muted small">
          {{ job.settle_start }} ~ {{ job.settle_end }}
          · {{ job.is_all_shops ? `全店 (${job.total_shops} 店)` : job.shop_id }}
          <template v-if="job.reused"> · 复用 #{{ job.reused_from_job_id }}</template>
        </p>
      </div>
      <div class="head-tools">
        <button
          v-if="jobActive"
          type="button"
          class="btn btn-secondary"
          :disabled="cancelling || job?.cancel_requested"
          @click="cancelJob"
        >
          {{ cancelling || job?.cancel_requested ? '取消中…' : '取消拉取' }}
        </button>
        <button
          type="button"
          class="btn btn-secondary"
          :disabled="forceRefreshing || jobActive"
          @click="forceReExport"
        >
          {{ forceRefreshing ? '提交中…' : '强制重新拉取' }}
        </button>
        <button
          type="button"
          class="btn btn-secondary"
          :disabled="exporting || job?.status !== 'succeeded'"
          @click="downloadExcel"
        >
          {{ exporting ? '下载中…' : '下载 Excel' }}
        </button>
      </div>
    </header>

    <p v-if="error" class="banner-err">{{ error }}</p>

    <section v-if="job" class="meta-grid">
      <div class="meta-card">
        <p class="meta-label">状态</p>
        <p class="meta-value">{{ statusLabel }}</p>
      </div>
      <div class="meta-card">
        <p class="meta-label">行数</p>
        <p class="meta-value">{{ job.row_count }}</p>
      </div>
      <div class="meta-card">
        <p class="meta-label">金额合计</p>
        <p class="meta-value">{{ fmtMoney(job.total_amount, job.currency) }}</p>
      </div>
      <div class="meta-card">
        <p class="meta-label">创建时间</p>
        <p class="meta-value small">{{ formatTime(job.created_at) }}</p>
      </div>
    </section>
    <p v-if="job?.message" class="muted small msg-line">{{ job.message }}</p>
    <p v-if="job?.error" class="banner-err">{{ job.error }}</p>

    <section class="panel">
      <div class="panel-head">
        <h2>明细预览</h2>
        <p class="muted small">完整数据请下载 Excel</p>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>店铺</th>
              <th>结算单 ID</th>
              <th>结算日期</th>
              <th>订单/调整单</th>
              <th>SKU</th>
              <th>商品</th>
              <th>创建时间</th>
              <th>类型</th>
              <th class="num">结算金额</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && !rows.length">
              <td colspan="9" class="empty">加载中…</td>
            </tr>
            <tr v-else-if="job?.status !== 'succeeded'">
              <td colspan="9" class="empty">任务未完成，暂无明细预览</td>
            </tr>
            <tr v-else-if="!rows.length">
              <td colspan="9" class="empty">暂无数据</td>
            </tr>
            <tr v-for="(row, i) in rows" :key="`${row.order_id}-${row.sku_id || ''}-${i}`">
              <td>{{ row.shop_label || '—' }}</td>
              <td class="mono">{{ row.statement_id || '—' }}</td>
              <td>{{ row.statement_time || '—' }}</td>
              <td class="mono">{{ row.order_id || '—' }}</td>
              <td class="mono">{{ row.sku_id || '—' }}</td>
              <td class="product-cell">{{ row.product_name || row.sku_name || '—' }}</td>
              <td>{{ row.order_create_time || '—' }}</td>
              <td>{{ row.type || '—' }}</td>
              <td class="num strong">
                {{ fmtMoney(Number(row.settlement_amount), row.currency) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pagination
        v-model:page="page"
        v-model:page-size="pageSize"
        :total="total"
        :disabled="loading || job?.status !== 'succeeded'"
      />
      <p v-if="hasMore" class="muted small more-hint">可能还有更多记录，请翻页查看</p>
    </section>
  </div>
</template>

<style scoped>
.page {
  padding: 20px 24px 40px;
  max-width: 1480px;
}
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.head h1 {
  margin: 8px 0 4px;
  font-size: 22px;
}
.head-tools {
  display: flex;
  gap: 10px;
}
.meta-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}
@media (max-width: 900px) {
  .meta-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.meta-card {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  padding: 12px 14px;
}
.meta-label {
  margin: 0 0 4px;
  font-size: 12px;
  color: #86868b;
}
.meta-value {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.msg-line {
  margin: 0 0 12px;
}
.panel {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  padding: 16px;
}
.panel-head {
  margin-bottom: 12px;
}
.panel-head h2 {
  margin: 0;
  font-size: 16px;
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
.data-table th.num,
.data-table td.num {
  text-align: right;
}
.data-table th {
  background: #fafafa;
  color: #86868b;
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
.product-cell {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
}
.muted {
  color: #86868b;
}
.small {
  font-size: 11px;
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
.btn-secondary {
  background: #f5f5f7;
  color: #1d1d1f;
  border: 1px solid rgba(0, 0, 0, 0.12);
}
.btn-secondary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.btn-sm {
  padding: 5px 10px;
  font-size: 12px;
}
.more-hint {
  margin: 8px 0 0;
}
</style>
