<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import Pagination from '../../components/Pagination.vue'
import { api, type ShopManageRow } from '../../api/client'
import { useAuth } from '../../stores/auth'
import { useNotifications } from '../../stores/notifications'
import { TEAM_OPTIONS } from '../../utils/teamOptions'

const POLL_MS = 8_000

const { isSuperAdmin, isFinance } = useAuth()
const { pendingShopBinds, refreshPending } = useNotifications()

const items = ref<ShopManageRow[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const status = ref('')
const team = ref('')
const enabledFilter = ref<'active' | 'disabled' | 'all'>('active')
const q = ref('')
const loading = ref(false)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)
const canEditFinance = ref(false)
const teamOptions = ref<Array<{ value: string; label: string }>>([...TEAM_OPTIONS])
const operators = ref<
  Array<{
    user_id: number
    username: string
    display_name: string
    shop_ids: string[]
    shop_id: string | null
  }>
>([])
const assignUserId = ref<Record<string, number | ''>>({})

const editOpen = ref(false)
const editSaving = ref(false)
const editShopId = ref('')
const editForm = reactive({
  team: '',
  shop_commission_pct: 6,
  need_account_fee: false,
  account_fee_cny: 0,
  registered_at: '',
})

let pollTimer: ReturnType<typeof setInterval> | null = null
let visHandler: (() => void) | null = null

const statusOptions = [
  { value: '', label: '全部状态' },
  { value: 'unbound', label: '未绑定' },
  { value: 'bound', label: '已绑定' },
  { value: 'pending_bind', label: '待审绑定' },
  { value: 'pending_unbind', label: '待审解绑' },
]

const enabledOptions = [
  { value: 'active', label: '启用中' },
  { value: 'disabled', label: '已停用' },
  { value: 'all', label: '全部店铺' },
] as const

const showFinanceHint = computed(() => canEditFinance.value || isFinance.value)

function statusLabel(s: string) {
  return statusOptions.find((x) => x.value === s)?.label || s
}

function formatPct(rate: number | undefined) {
  if (rate == null || Number.isNaN(rate)) return '—'
  return `${(rate * 100).toFixed(rate * 100 % 1 === 0 ? 0 : 2)}%`
}

function formatFee(row: ShopManageRow) {
  if (!row.need_account_fee) return '无'
  const amt = Number(row.account_fee_cny || 0)
  return amt > 0 ? `¥${amt.toFixed(2)}` : '有（未设金额）'
}

function rowSignature(rows: ShopManageRow[]) {
  return rows
    .map(
      (r) =>
        `${r.shop_id}:${r.bind_status}:${r.enabled ? 1 : 0}:${r.pending?.id ?? 0}:${r.operator?.user_id ?? 0}` +
        `:${r.team}:${r.shop_commission_rate}:${r.need_account_fee}:${r.account_fee_cny}:${r.registered_at}`,
    )
    .join('|')
}

async function load(silent = false) {
  if (!silent) loading.value = true
  error.value = null
  try {
    const data = await api.shopsManage({
      status: status.value || undefined,
      team: team.value || undefined,
      enabled: isSuperAdmin.value || isFinance.value ? enabledFilter.value : undefined,
      q: q.value || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    const sig = rowSignature(data.items)
    const prev = rowSignature(items.value)
    if (sig !== prev) {
      items.value = data.items
      total.value = data.total
      page.value = data.page
      pageSize.value = data.page_size
    } else {
      total.value = data.total
    }
    canEditFinance.value = !!data.can_edit_finance_fields
    if (data.team_options?.length) teamOptions.value = data.team_options
  } catch (e) {
    if (!silent) {
      error.value = e instanceof Error ? e.message : '加载失败'
    }
  } finally {
    if (!silent) loading.value = false
  }
}

async function loadOperators(silent = false) {
  if (!isSuperAdmin.value) return
  try {
    const data = await api.shopOperators()
    operators.value = data.items
  } catch {
    if (!silent) operators.value = []
  }
}

function openEdit(row: ShopManageRow) {
  if (!canEditFinance.value && !row.can_edit_finance_fields) return
  editShopId.value = row.shop_id
  editForm.team = row.team || ''
  editForm.shop_commission_pct = Number(
    ((row.shop_commission_rate ?? 0.06) * 100).toFixed(4),
  )
  editForm.need_account_fee = !!row.need_account_fee
  editForm.account_fee_cny = Number(row.account_fee_cny || 0)
  editForm.registered_at = row.registered_at ? String(row.registered_at).slice(0, 10) : ''
  editOpen.value = true
  error.value = null
}

function closeEdit() {
  editOpen.value = false
  editShopId.value = ''
}

async function saveFinance() {
  if (!editShopId.value) return
  editSaving.value = true
  error.value = null
  try {
    const rate = Number(editForm.shop_commission_pct) / 100
    if (!(rate >= 0 && rate <= 1)) {
      error.value = '店铺佣金须在 0%～100%'
      return
    }
    const r = await api.shopUpdateFinance({
      shop_id: editShopId.value,
      team: editForm.team,
      shop_commission_rate: rate,
      need_account_fee: editForm.need_account_fee,
      account_fee_cny: Number(editForm.account_fee_cny) || 0,
      registered_at: editForm.registered_at || null,
    })
    msg.value = r.message || '已保存'
    closeEdit()
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    editSaving.value = false
  }
}

async function requestBind(row: ShopManageRow, action: 'bind' | 'unbind') {
  msg.value = null
  try {
    const r = await api.shopBindRequest(row.shop_id, action)
    msg.value = r.message
    await load()
    await refreshPending()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '操作失败'
  }
}

async function review(row: ShopManageRow, approve: boolean) {
  if (!row.pending) return
  try {
    await api.shopBindReview(row.pending.id, approve)
    msg.value = approve ? '已通过' : '已拒绝'
    await load()
    await refreshPending()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '审批失败'
  }
}

async function adminAssign(row: ShopManageRow) {
  const uid = assignUserId.value[row.shop_id]
  if (!uid) {
    error.value = '请选择运营或团队管理员'
    return
  }
  try {
    await api.shopAdminAssign(row.shop_id, Number(uid))
    msg.value = `已分配 ${row.shop_id}`
    await load()
    await loadOperators()
    await refreshPending()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '分配失败'
  }
}

async function adminUnbind(row: ShopManageRow) {
  if (!confirm(`确认解绑店铺 ${row.shop_id}？`)) return
  try {
    await api.shopAdminUnbind(row.shop_id)
    msg.value = '已解绑'
    await load()
    await loadOperators()
    await refreshPending()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '解绑失败'
  }
}

async function toggleShopEnabled(row: ShopManageRow) {
  const next = !row.enabled
  const label = next ? '启用' : '停用'
  if (
    !confirm(
      next
        ? `确认重新启用店铺 ${row.shop_id}？启用后将恢复 Open API 拉单与库存操作。`
        : `确认停用店铺 ${row.shop_id}？停用后系统将忽略该店（不再拉单/补货/调库存）。`,
    )
  ) {
    return
  }
  msg.value = null
  try {
    const r = await api.shopSetEnabled(row.shop_id, next)
    msg.value = r.message || `已${label}`
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : `${label}失败`
  }
}

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(() => {
    void load(true)
    void loadOperators(true)
    if (isSuperAdmin.value) void refreshPending()
  }, POLL_MS)
  visHandler = () => {
    if (document.visibilityState === 'visible') {
      void load(true)
      void loadOperators(true)
    }
  }
  document.addEventListener('visibilitychange', visHandler)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  if (visHandler) {
    document.removeEventListener('visibilitychange', visHandler)
    visHandler = null
  }
}

watch([status, team, enabledFilter, page, pageSize], () => {
  void load()
})

watch(pendingShopBinds, () => {
  void load(true)
})

onMounted(async () => {
  await Promise.all([load(), loadOperators()])
  startPolling()
})

onUnmounted(() => {
  stopPolling()
})
</script>

<template>
  <div class="shops">
    <header class="head hero-dark accent-blue">
      <div>
        <p class="eyebrow">TikTok · Shops</p>
        <h1>店铺管理</h1>
        <p class="hero-desc">
          <template v-if="isSuperAdmin">可查看全部店铺并分配/解绑 · </template>
          <template v-else-if="isFinance">可配置团队 / 佣金 / 账号费 / 注册时间 · </template>
          <template v-else>可查看未绑定店铺与自己的店铺，申请绑定/解绑 · </template>
          每 {{ POLL_MS / 1000 }} 秒自动同步
        </p>
        <p v-if="showFinanceHint" class="hint">
          店铺佣金默认 6%；注册未满 3 个月自动免佣。毛利核算按店读取有效佣金与账号费。
        </p>
      </div>
    </header>

    <div class="filters">
      <select v-model="status">
        <option v-for="o in statusOptions" :key="o.value" :value="o.value">
          {{ o.label }}
        </option>
      </select>
      <select v-if="isSuperAdmin || isFinance" v-model="enabledFilter">
        <option v-for="o in enabledOptions" :key="o.value" :value="o.value">
          {{ o.label }}
        </option>
      </select>
      <select v-model="team">
        <option value="">全部团队</option>
        <option v-for="o in teamOptions" :key="o.value" :value="o.value">
          {{ o.label }}
        </option>
      </select>
      <input v-model="q" placeholder="搜索店铺 ID / 名称" @keyup.enter="load()" />
      <button type="button" class="btn btn-sm" @click="load()">查询</button>
    </div>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="msg" class="ok">{{ msg }}</p>

    <section class="panel">
      <table class="data-table">
        <thead>
          <tr>
            <th>店铺</th>
            <th>团队</th>
            <th>店铺佣金</th>
            <th>账号费用</th>
            <th>注册时间</th>
            <th>店铺状态</th>
            <th>绑定状态</th>
            <th>当前运营</th>
            <th v-if="isSuperAdmin">待审申请</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!loading && items.length === 0">
            <td :colspan="isSuperAdmin ? 10 : 9" class="muted">暂无店铺</td>
          </tr>
          <tr v-for="row in items" :key="row.shop_id" :class="{ 'row-disabled': !row.enabled }">
            <td>
              <div class="strong">{{ row.name }}</div>
              <div class="muted mono">{{ row.shop_id }}</div>
            </td>
            <td>{{ row.team_label || '—' }}</td>
            <td>
              <div>
                {{ formatPct(row.effective_shop_commission_rate) }}
                <span v-if="row.commission_exempt" class="tag-exempt">免佣</span>
              </div>
              <div v-if="row.commission_exempt" class="muted tiny">
                配置 {{ formatPct(row.shop_commission_rate) }}
              </div>
            </td>
            <td>{{ formatFee(row) }}</td>
            <td class="mono">{{ row.registered_at || '—' }}</td>
            <td>
              <span class="pill" :class="row.enabled ? 'pill-on' : 'pill-off'">
                {{ row.enabled ? '启用' : '已停用' }}
              </span>
            </td>
            <td>
              <span class="pill">{{ statusLabel(row.bind_status) }}</span>
            </td>
            <td>
              <span v-if="row.operator">{{ row.operator.display_name }}</span>
              <span v-else class="muted">—</span>
            </td>
            <td v-if="isSuperAdmin">
              <span v-if="row.pending" class="muted">
                {{ row.pending.action }} · {{ row.pending.username }}
              </span>
              <span v-else class="muted">—</span>
            </td>
            <td class="actions">
              <button
                v-if="isSuperAdmin"
                type="button"
                class="btn btn-sm"
                :class="row.enabled ? 'btn-danger-soft' : 'btn-primary'"
                @click="toggleShopEnabled(row)"
              >
                {{ row.enabled ? '停用' : '启用' }}
              </button>
              <button
                v-if="row.can_edit_finance_fields || canEditFinance"
                type="button"
                class="btn btn-sm"
                @click="openEdit(row)"
              >
                经营配置
              </button>
              <template v-if="!isSuperAdmin && !isFinance">
                <button
                  v-if="row.bind_status === 'unbound'"
                  type="button"
                  class="btn btn-primary btn-sm"
                  @click="requestBind(row, 'bind')"
                >
                  申请绑定
                </button>
                <button
                  v-if="row.bind_status === 'bound'"
                  type="button"
                  class="btn btn-sm"
                  @click="requestBind(row, 'unbind')"
                >
                  申请解绑
                </button>
              </template>
              <template v-if="isSuperAdmin">
                <button
                  v-if="row.pending"
                  type="button"
                  class="btn btn-primary btn-sm"
                  @click="review(row, true)"
                >
                  通过申请
                </button>
                <button
                  v-if="row.pending"
                  type="button"
                  class="btn btn-sm"
                  @click="review(row, false)"
                >
                  拒绝
                </button>
                <div class="assign">
                  <select v-model="assignUserId[row.shop_id]">
                    <option value="">选择运营 / 团队管理员</option>
                    <option
                      v-for="op in operators"
                      :key="op.user_id"
                      :value="op.user_id"
                    >
                      {{ op.display_name }} ({{ op.username }}){{
                        op.role === 'team_admin'
                          ? op.team_label
                            ? ` · ${op.team_label}`
                            : ' · 团队管理员'
                          : ''
                      }}{{
                        op.shop_ids?.length ? ` · ${op.shop_ids.length}店` : ''
                      }}
                    </option>
                  </select>
                  <button type="button" class="btn btn-sm" @click="adminAssign(row)">
                    分配
                  </button>
                </div>
                <button
                  v-if="row.bind_status === 'bound' || row.bind_status === 'pending_unbind'"
                  type="button"
                  class="btn btn-sm"
                  @click="adminUnbind(row)"
                >
                  强制解绑
                </button>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
      <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </section>

    <div v-if="editOpen" class="modal-mask" @click.self="closeEdit">
      <div class="modal" role="dialog" aria-modal="true">
        <header class="modal-head">
          <h2>经营配置 · {{ editShopId }}</h2>
          <button type="button" class="btn btn-sm" @click="closeEdit">关闭</button>
        </header>
        <div class="modal-body">
          <label>
            <span>团队</span>
            <select v-model="editForm.team">
              <option value="">未设置</option>
              <option v-for="o in teamOptions" :key="o.value" :value="o.value">
                {{ o.label }}
              </option>
            </select>
          </label>
          <label>
            <span>店铺佣金（%）</span>
            <input v-model.number="editForm.shop_commission_pct" type="number" min="0" max="100" step="0.01" />
            <span class="muted tiny">默认 6；注册未满 3 个月核算时自动按 0%</span>
          </label>
          <label class="check">
            <input v-model="editForm.need_account_fee" type="checkbox" />
            <span>需要账号费用</span>
          </label>
          <label v-if="editForm.need_account_fee">
            <span>账号费用（CNY / 核算区间）</span>
            <input v-model.number="editForm.account_fee_cny" type="number" min="0" step="0.01" />
            <span class="muted tiny">开启后按区间内有效订单均摊扣减毛利</span>
          </label>
          <label>
            <span>店铺注册时间</span>
            <input v-model="editForm.registered_at" type="date" />
            <span class="muted tiny">用于判断是否免佣（满 3 个月后按配置佣金）</span>
          </label>
        </div>
        <footer class="modal-foot">
          <button type="button" class="btn btn-sm" :disabled="editSaving" @click="closeEdit">
            取消
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="editSaving"
            @click="saveFinance"
          >
            {{ editSaving ? '保存中…' : '保存' }}
          </button>
        </footer>
      </div>
    </div>
  </div>
</template>

<style scoped>
.head {
  margin-bottom: 14px;
}
.head h1 {
  margin: 0 0 4px;
  font-size: 22px;
}
.hint {
  margin: 6px 0 0;
  font-size: 12px;
  color: #5a6a7a;
}
.filters {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.filters input,
.filters select,
.assign select,
.modal-body select,
.modal-body input[type='number'],
.modal-body input[type='date'] {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
}
.panel {
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg-elevated);
  overflow: auto;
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
  white-space: nowrap;
}
.actions {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-start;
}
.assign {
  display: flex;
  gap: 6px;
}
.pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  background: #eef3ff;
  font-size: 12px;
}
.pill-on {
  background: #e8f7ee;
  color: #0a7a32;
}
.pill-off {
  background: #f3f4f6;
  color: #6b7280;
}
.row-disabled {
  opacity: 0.72;
}
.btn-danger-soft {
  color: #b42318;
  border: 1px solid rgba(180, 35, 24, 0.25);
  background: #fff5f5;
}
.tag-exempt {
  margin-left: 4px;
  font-size: 11px;
  color: #0a7a32;
  background: #e8f7ee;
  padding: 1px 6px;
  border-radius: 999px;
}
.mono {
  font-family: ui-monospace, monospace;
  font-size: 12px;
}
.tiny {
  font-size: 11px;
  display: block;
  margin-top: 2px;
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
.modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(20, 28, 40, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 80;
  padding: 16px;
}
.modal {
  width: min(440px, 100%);
  background: var(--bg-elevated, #fff);
  border-radius: 14px;
  border: 1px solid var(--border);
  box-shadow: 0 16px 48px rgba(0, 0, 0, 0.18);
}
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid var(--border);
}
.modal-head h2 {
  margin: 0;
  font-size: 16px;
}
.modal-body {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.modal-body label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
}
.modal-body label.check {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}
.modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 16px 16px;
  border-top: 1px solid var(--border);
}
</style>
