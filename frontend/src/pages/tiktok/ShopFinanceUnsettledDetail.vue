<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DateRangePicker from '../../components/DateRangePicker.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  defaultDateRange,
  type TikTokFinanceUnsettledOrderRow,
} from '../../api/client'
import { clampMexicoDateRange, mexicoToday } from '../../time'

const route = useRoute()
const router = useRouter()

const range = defaultDateRange(90)
const start = ref(range.start)
const end = ref(range.end)
const mxToday = ref(mexicoToday())
const reason = ref('')
const orderIdQ = ref('')

const shopId = ref('')
const shopName = ref('')
const rows = ref<TikTokFinanceUnsettledOrderRow[]>([])
const reasonOptions = ref<{ value: string; label: string }[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const hasMore = ref(false)
const loading = ref(false)
const exporting = ref(false)
const error = ref<string | null>(null)
const warnings = ref<string[]>([])

function fmtMoney(v: number | null | undefined, cur = 'MXN') {
  const n = Number(v ?? 0)
  const prefix = cur === 'MXN' ? 'MX$' : cur === 'USD' ? '$' : `${cur} `
  return `${prefix}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function clampRange() {
  mxToday.value = mexicoToday()
  const next = clampMexicoDateRange(start.value, end.value)
  start.value = next.start
  end.value = next.end
}

async function loadDetail() {
  if (!shopId.value) return
  clampRange()
  loading.value = true
  error.value = null
  try {
    const data = await api.tiktokFinanceUnsettledDetail({
      shop_id: shopId.value,
      start: start.value,
      end: end.value,
      reason: reason.value || undefined,
      order_id: orderIdQ.value.trim() || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    shopName.value = data.shop_name || shopId.value
    rows.value = data.items
    total.value = data.total
    hasMore.value = !!data.has_more
    warnings.value = data.warnings || []
    if (data.reason_options?.length) reasonOptions.value = data.reason_options
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载未结算详情失败'
    rows.value = []
  } finally {
    loading.value = false
  }
}

async function exportExcel() {
  if (!shopId.value) return
  clampRange()
  exporting.value = true
  error.value = null
  try {
    const { blob } = await api.tiktokFinanceUnsettledExport({
      shop_id: shopId.value,
      start: start.value,
      end: end.value,
      reason: reason.value || undefined,
      order_id: orderIdQ.value.trim() || undefined,
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `unsettled_${shopId.value}_${start.value}_${end.value}.xlsx`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '导出失败'
  } finally {
    exporting.value = false
  }
}

function goBack() {
  router.push({ name: 'tiktok-finance' })
}

watch([start, end, reason], () => {
  page.value = 1
  void loadDetail()
})

watch(page, () => {
  void loadDetail()
})

onMounted(() => {
  try {
    shopId.value = decodeURIComponent(String(route.params.shopId || '')).trim()
  } catch {
    shopId.value = String(route.params.shopId || '').trim()
  }
  if (!shopId.value) {
    error.value = '缺少店铺参数'
    return
  }
  void loadDetail()
})
</script>

<template>
  <div class="page">
    <header class="head">
      <div>
        <button type="button" class="btn btn-link" @click="goBack">← 返回店铺财务</button>
        <h1>未结算订单详情</h1>
        <p class="muted">{{ shopName || shopId }}</p>
      </div>
      <div class="head-tools">
        <DateRangePicker
          v-model:start="start"
          v-model:end="end"
          :max-date="mxToday"
          :disabled="loading || exporting"
        />
        <label>
          未结算原因
          <select v-model="reason" :disabled="loading || exporting">
            <option
              v-for="opt in reasonOptions"
              :key="opt.value || 'all'"
              :value="opt.value"
            >
              {{ opt.label }}
            </option>
          </select>
        </label>
        <label>
          订单 ID
          <input
            v-model="orderIdQ"
            type="text"
            placeholder="搜索订单号"
            :disabled="loading || exporting"
            @keyup.enter="page = 1; loadDetail()"
          />
        </label>
        <button type="button" class="btn btn-secondary" :disabled="loading" @click="page = 1; loadDetail()">
          查询
        </button>
        <button type="button" class="btn btn-secondary" :disabled="exporting || loading" @click="exportExcel">
          {{ exporting ? '导出中…' : '导出 Excel' }}
        </button>
      </div>
    </header>

    <p v-if="error" class="banner-err">{{ error }}</p>
    <p v-for="(w, i) in warnings" :key="i" class="banner-warn">{{ w }}</p>

    <section class="panel">
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>订单 ID</th>
              <th>订单创建日期</th>
              <th>预计结算时间</th>
              <th>未结算原因</th>
              <th class="num">预计结算金额</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && !rows.length">
              <td colspan="5" class="empty">加载中…</td>
            </tr>
            <tr v-else-if="!rows.length">
              <td colspan="5" class="empty">暂无未结算订单</td>
            </tr>
            <tr v-for="row in rows" :key="row.order_id">
              <td class="mono">{{ row.order_id || '—' }}</td>
              <td>{{ row.order_create_time || '—' }}</td>
              <td>{{ row.estimated_settlement || '—' }}</td>
              <td>{{ row.unsettled_reason || '—' }}</td>
              <td class="num strong">
                {{ fmtMoney(row.est_settlement_amount, row.currency) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <Pagination
        v-model:page="page"
        v-model:page-size="pageSize"
        :total="total"
        :disabled="loading"
      />
      <p v-if="hasMore" class="muted small more-hint">可能还有更多记录，请翻页查看</p>
    </section>
  </div>
</template>

<style scoped>
.page {
  padding: 20px 24px 40px;
  max-width: 1200px;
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
.muted {
  color: #86868b;
  font-size: 13px;
}
.head-tools {
  display: flex;
  gap: 10px;
  align-items: flex-end;
  flex-wrap: wrap;
}
.head-tools label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #86868b;
}
.head-tools select,
.head-tools input {
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  min-width: 140px;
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
.panel {
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  padding: 16px;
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
.btn {
  padding: 8px 16px;
  border-radius: 10px;
  border: none;
  cursor: pointer;
  font-size: 13px;
}
.btn-link {
  background: none;
  color: #0071e3;
  padding: 0;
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
</style>
