<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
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
  created_at: string | null
}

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
const { pendingRegistrations, refreshPending } = useNotifications()

const items = ref<PendingRow[]>([])
const history = ref<HistoryRow[]>([])
const error = ref<string | null>(null)
const msg = ref<string | null>(null)

async function load() {
  error.value = null
  try {
    const [pending, hist] = await Promise.all([
      api.authPendingRegistrations(),
      api.authRegistrationHistory({ limit: 80 }),
    ])
    items.value = pending.items
    history.value = hist.items
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  }
}

async function review(userId: number, approve: boolean) {
  const reason = approve ? '' : prompt('拒绝理由') || '未通过'
  try {
    await api.authReviewRegistration(userId, approve, reason)
    msg.value = approve ? '已通过' : '已拒绝'
    await load()
    await refreshPending()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '操作失败'
  }
}

watch(pendingRegistrations, () => {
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
    <h1>注册审批</h1>
    <p class="muted">系统级审批 · 通过后运营方可登录 · 下方可查看历史审批记录</p>
    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="msg" class="ok">{{ msg }}</p>

    <section class="panel">
      <div class="panel-head">
        <h2>待审批</h2>
        <button type="button" class="btn btn-sm" @click="load()">刷新</button>
      </div>
      <table class="data-table">
        <thead>
          <tr>
            <th>用户</th>
            <th>邮箱</th>
            <th>运营类型</th>
            <th>申请时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="items.length === 0">
            <td colspan="5" class="muted">暂无待审批注册</td>
          </tr>
          <tr v-for="r in items" :key="r.user_id">
            <td>
              <div class="strong">{{ r.display_name }}</div>
              <div class="muted">{{ r.username }}</div>
            </td>
            <td>{{ r.email }}</td>
            <td>{{ r.operator_type_label }}</td>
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
    </section>

    <section class="panel">
      <div class="panel-head">
        <h2>审批记录</h2>
      </div>
      <table class="data-table">
        <thead>
          <tr>
            <th>用户</th>
            <th>运营类型</th>
            <th>结果</th>
            <th>审批人</th>
            <th>审批时间</th>
            <th>备注</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="history.length === 0">
            <td colspan="6" class="muted">暂无审批记录</td>
          </tr>
          <tr v-for="r in history" :key="`${r.user_id}-${r.reviewed_at}`">
            <td>
              <div class="strong">{{ r.display_name }}</div>
              <div class="muted">{{ r.username }}</div>
            </td>
            <td>{{ r.operator_type_label || '—' }}</td>
            <td>
              <span :class="r.status === 'approved' ? 'pill on' : 'pill off'">
                {{ r.status_label || r.status }}
              </span>
            </td>
            <td>{{ r.reviewed_by || '—' }}</td>
            <td>{{ formatBeijingTime(r.reviewed_at) }}</td>
            <td class="muted">
              {{ r.status === 'rejected' ? r.reject_reason || '—' : '—' }}
            </td>
          </tr>
        </tbody>
      </table>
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
.ok {
  color: #0a7a32;
}
</style>
