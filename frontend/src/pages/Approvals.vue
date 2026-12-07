<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import Pagination from '../components/Pagination.vue'
import ApprovalSubNav from '../components/ApprovalSubNav.vue'
import { api } from '../api/client'
import { useAuth } from '../stores/auth'
import { useNotifications } from '../stores/notifications'
import { formatBeijingTime } from '../time'

type PendingRow = {
  user_id: number
  username: string
  email: string
  display_name: string
  operator_type_label: string
  team_label?: string
  created_at: string | null
}

const { isSuperAdmin } = useAuth()
const router = useRouter()
const { pendingRegistrations, refreshPending } = useNotifications()

const items = ref<PendingRow[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)
const loading = ref(false)

async function load() {
  loading.value = true
  error.value = null
  try {
    const pending = await api.authPendingRegistrations({
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = pending.items
    total.value = pending.total
    page.value = pending.page
    pageSize.value = pending.page_size
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function review(userId: number, approve: boolean) {
  const reason = approve ? '' : prompt('拒绝理由') || '未通过'
  try {
    await api.authReviewRegistration(userId, approve, reason)
    msg.value = approve ? '已通过' : '已拒绝'
    if (items.value.length <= 1 && page.value > 1) {
      page.value -= 1
    } else {
      await load()
    }
    await refreshPending()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '操作失败'
  }
}

watch(pendingRegistrations, () => {
  void load()
})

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
    <h1>注册审批 · 待审批</h1>
    <p class="muted">系统级审批 · 通过后运营方可登录 · 历史记录见「审批记录」</p>
    <ApprovalSubNav />

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="msg" class="ok">{{ msg }}</p>

    <section class="panel">
      <div class="panel-head">
        <h2>待审批</h2>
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
            <th>所属团队</th>
            <th>申请时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!loading && items.length === 0">
            <td colspan="6" class="muted">暂无待审批注册</td>
          </tr>
          <tr v-for="r in items" :key="r.user_id">
            <td>
              <div class="strong">{{ r.display_name }}</div>
              <div class="muted">{{ r.username }}</div>
            </td>
            <td>{{ r.email }}</td>
            <td>{{ r.operator_type_label }}</td>
            <td>{{ r.team_label || '—' }}</td>
            <td>{{ formatBeijingTime(r.created_at) }}</td>
            <td class="actions">
              <button type="button" class="btn btn-primary btn-sm" @click="review(r.user_id, true)">
                通过
              </button>
              <button type="button" class="btn btn-sm" @click="review(r.user_id, false)">
                拒绝
              </button>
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
.actions {
  display: flex;
  gap: 8px;
}
.strong {
  font-weight: 600;
}
.err {
  color: #d70015;
}
.ok {
  color: #0a7a32;
}
</style>
