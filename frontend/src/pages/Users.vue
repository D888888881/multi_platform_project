<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import Pagination from '../components/Pagination.vue'
import ApprovalSubNav from '../components/ApprovalSubNav.vue'
import { api } from '../api/client'
import { useAuth } from '../stores/auth'
import { TEAM_OPTIONS } from '../utils/teamOptions'
import { formatBeijingTime } from '../time'

type UserRow = {
  user_id: number
  username: string
  email: string
  display_name: string
  role: string
  role_label: string
  operator_type_label: string
  team?: string
  team_label?: string
  is_team_admin?: boolean
  status: string
  status_label: string
  is_active: boolean
  is_super_admin: boolean
  shop_count: number
  created_at: string | null
  last_login: string | null
}

const ROLE_OPTIONS = [
  { value: 'operator', label: '运营' },
  { value: 'team_admin', label: '团队管理员' },
  { value: 'finance', label: '财务' },
] as const

const { isSuperAdmin, currentUser } = useAuth()
const router = useRouter()
const items = ref<UserRow[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const loading = ref(false)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)
const busyId = ref<number | null>(null)
const roleDraft = ref<Record<number, { role: string; team: string }>>({})

async function load() {
  loading.value = true
  error.value = null
  try {
    const data = await api.authUsers({
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    const next: Record<number, { role: string; team: string }> = {}
    for (const r of data.items) {
      next[r.user_id] = {
        role: r.is_team_admin ? 'team_admin' : r.role || 'operator',
        team: r.team || '',
      }
    }
    roleDraft.value = next
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

watch([page, pageSize], () => {
  void load()
})

async function setActive(row: UserRow, is_active: boolean) {
  busyId.value = row.user_id
  error.value = null
  msg.value = null
  try {
    await api.authUserSetActive(row.user_id, is_active)
    msg.value = is_active ? `已启用 ${row.display_name}` : `已禁用 ${row.display_name}`
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '操作失败'
  } finally {
    busyId.value = null
  }
}

async function saveRole(row: UserRow) {
  const draft = roleDraft.value[row.user_id]
  if (!draft) return
  if (draft.role === 'team_admin' && !draft.team) {
    error.value = '团队管理员须选择 TikTok团队 或 多平台团队'
    return
  }
  busyId.value = row.user_id
  error.value = null
  msg.value = null
  try {
    await api.authUserSetRole(row.user_id, {
      role: draft.role,
      team: draft.role === 'finance' ? undefined : draft.team || undefined,
    })
    msg.value = `已更新 ${row.display_name} 的角色`
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '角色更新失败'
  } finally {
    busyId.value = null
  }
}

async function removeUser(row: UserRow) {
  if (
    !confirm(
      `确认删除用户「${row.display_name}」（${row.username}）？\n此操作不可恢复，其店铺绑定也会解除。`,
    )
  ) {
    return
  }
  busyId.value = row.user_id
  error.value = null
  msg.value = null
  try {
    await api.authUserDelete(row.user_id)
    msg.value = `已删除 ${row.username}`
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除失败'
  } finally {
    busyId.value = null
  }
}

function canManage(row: UserRow) {
  if (row.is_super_admin) return false
  if (currentUser.value && row.user_id === currentUser.value.id) return false
  return true
}

function roleNeedsTeam(role: string) {
  return role === 'team_admin' || role === 'operator'
}

onMounted(() => {
  if (!isSuperAdmin.value) {
    void router.replace('/app/tiktok/home')
    return
  }
  void load()
})
</script>

<template>
  <div class="page-shell users">
    <header class="head">
      <div>
        <h1>用户管理</h1>
        <p class="muted">
          仅超级管理员可见 · 不含待审批注册（请至「待审批」）· 可分配角色、启用 / 禁用 / 删除
        </p>
      </div>
      <button type="button" class="btn btn-sm" :disabled="loading" @click="load()">刷新</button>
    </header>
    <ApprovalSubNav />

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="msg" class="ok">{{ msg }}</p>

    <section class="panel">
      <table class="data-table">
        <thead>
          <tr>
            <th>用户</th>
            <th>角色 / 团队</th>
            <th>运营类型</th>
            <th>审批状态</th>
            <th>账号</th>
            <th>绑定店铺</th>
            <th>最近登录</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="items.length === 0">
            <td colspan="8" class="muted">暂无用户</td>
          </tr>
          <tr v-for="r in items" :key="r.user_id">
            <td>
              <div class="strong">{{ r.display_name }}</div>
              <div class="muted mono">{{ r.username }}</div>
              <div class="muted">{{ r.email || '—' }}</div>
            </td>
            <td class="role-cell">
              <template v-if="r.is_super_admin">
                <span class="pill admin">超级管理员</span>
              </template>
              <template v-else-if="canManage(r)">
                <select
                  v-model="roleDraft[r.user_id].role"
                  class="role-select"
                  :disabled="busyId === r.user_id"
                >
                  <option v-for="o in ROLE_OPTIONS" :key="o.value" :value="o.value">
                    {{ o.label }}
                  </option>
                </select>
                <select
                  v-if="roleNeedsTeam(roleDraft[r.user_id]?.role)"
                  v-model="roleDraft[r.user_id].team"
                  class="role-select"
                  :disabled="busyId === r.user_id"
                >
                  <option value="">未指定团队</option>
                  <option v-for="t in TEAM_OPTIONS" :key="t.value" :value="t.value">
                    {{ t.label }}
                  </option>
                </select>
                <button
                  type="button"
                  class="btn btn-sm"
                  :disabled="busyId === r.user_id"
                  @click="saveRole(r)"
                >
                  保存角色
                </button>
              </template>
              <template v-else>
                <div>{{ r.role_label || r.role || '—' }}</div>
                <div v-if="r.team_label" class="muted">{{ r.team_label }}</div>
              </template>
            </td>
            <td>{{ r.operator_type_label || '—' }}</td>
            <td>{{ r.status_label || r.status }}</td>
            <td>
              <span :class="r.is_active ? 'pill on' : 'pill off'">
                {{ r.is_active ? '启用中' : '已禁用' }}
              </span>
            </td>
            <td>{{ r.shop_count }}</td>
            <td class="muted">{{ formatBeijingTime(r.last_login) }}</td>
            <td class="actions">
              <template v-if="canManage(r)">
                <button
                  v-if="!r.is_active && r.status === 'approved'"
                  type="button"
                  class="btn btn-primary btn-sm"
                  :disabled="busyId === r.user_id"
                  @click="setActive(r, true)"
                >
                  启用
                </button>
                <button
                  v-if="r.is_active"
                  type="button"
                  class="btn btn-sm"
                  :disabled="busyId === r.user_id"
                  @click="setActive(r, false)"
                >
                  禁用
                </button>
                <button
                  type="button"
                  class="btn btn-sm danger"
                  :disabled="busyId === r.user_id"
                  @click="removeUser(r)"
                >
                  删除
                </button>
              </template>
              <span v-else class="muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>
      <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </section>
  </div>
</template>

<style scoped>
.users {
  width: 100%;
}
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
}
h1 {
  margin: 0 0 4px;
  font-size: 22px;
}
.panel {
  margin-top: 8px;
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: auto;
  background: var(--bg-elevated);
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
  vertical-align: top;
}
.role-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 160px;
}
.role-select {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 6px 8px;
  font-size: 12px;
  background: var(--bg);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.strong {
  font-weight: 600;
}
.mono {
  font-family: ui-monospace, monospace;
  font-size: 12px;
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
.pill.admin {
  background: rgba(0, 122, 255, 0.12);
  color: #005ecb;
}
.btn.danger {
  color: #d70015;
  border-color: rgba(215, 0, 21, 0.25);
}
.err {
  color: #d70015;
}
.ok {
  color: #0a7a32;
}
</style>
