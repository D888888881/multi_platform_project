<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import Pagination from '../components/Pagination.vue'
import ApprovalSubNav from '../components/ApprovalSubNav.vue'
import { api } from '../api/client'
import { useAuth } from '../stores/auth'
import { formatBeijingTime } from '../time'

type HistoryRow = {
  user_id: number
  username: string
  email: string
  display_name: string
  operator_type_label: string
  status: string
  status_label: string
  reject_reason: string
  reviewed_by: string
  reviewed_at: string | null
  created_at: string | null
}

const { isSuperAdmin } = useAuth()
const router = useRouter()

const items = ref<HistoryRow[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const error = ref<string | null>(null)
const loading = ref(false)

async function load() {
  loading.value = true
  error.value = null
  try {
    const data = await api.authRegistrationHistory({
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

watch([page, pageSize], () => {
  void load()
})

onMounted(() => {
  if (!isSuperAdmin.value) {
    void router.replace('/app/tiktok/home')
    return
  }
  void load()
})
</script>

<template>
  <div class="page-shell approvals">
    <h1>注册审批 · 审批记录</h1>
    <p class="muted">已通过 / 已拒绝的注册申请历史</p>
    <ApprovalSubNav />

    <p v-if="error" class="err">{{ error }}</p>

    <section class="panel">
      <div class="panel-head">
        <h2>审批记录</h2>
        <button type="button" class="btn btn-sm" :disabled="loading" @click="load()">
          刷新
        </button>
      </div>
      <table class="data-table">
        <thead>
          <tr>
            <th>用户</th>
            <th>邮箱</th>
            <th>运营类型</th>
            <th>结果</th>
            <th>审批人</th>
            <th>申请时间</th>
            <th>审批时间</th>
            <th>备注</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!loading && items.length === 0">
            <td colspan="8" class="muted">暂无审批记录</td>
          </tr>
          <tr v-for="r in items" :key="`${r.user_id}-${r.reviewed_at}`">
            <td>
              <div class="strong">{{ r.display_name }}</div>
              <div class="muted">{{ r.username }}</div>
            </td>
            <td>{{ r.email || '—' }}</td>
            <td>{{ r.operator_type_label || '—' }}</td>
            <td>
              <span :class="r.status === 'approved' ? 'pill on' : 'pill off'">
                {{ r.status_label || r.status }}
              </span>
            </td>
            <td>{{ r.reviewed_by || '—' }}</td>
            <td class="muted">{{ formatBeijingTime(r.created_at) }}</td>
            <td>{{ formatBeijingTime(r.reviewed_at) }}</td>
            <td class="muted">
              {{ r.status === 'rejected' ? r.reject_reason || '—' : '—' }}
            </td>
          </tr>
        </tbody>
      </table>
      <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </section>
  </div>
</template>

<style scoped>
.approvals {
  width: 100%;
}
h1 {
  margin: 0 0 4px;
  font-size: 22px;
}
.panel {
  margin-top: 14px;
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: auto;
  background: var(--bg-elevated);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px 0;
}
.panel-head h2 {
  margin: 0;
  font-size: 16px;
}
.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.data-table th,
.data-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
  text-align: left;
}
.strong {
  font-weight: 600;
}
.pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 980px;
  font-size: 12px;
}
.pill.on {
  background: rgba(52, 199, 89, 0.12);
  color: #0a7a32;
}
.pill.off {
  background: rgba(255, 59, 48, 0.1);
  color: #d70015;
}
.err {
  color: #d70015;
}
</style>
