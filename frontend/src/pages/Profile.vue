<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  api,
  type HomeOperatorPerformanceRow,
  type ShopItem,
} from '../api/client'
import { useAuth } from '../stores/auth'
import { formatLeaderboardShopLabel } from '../utils/shopLabel'

const router = useRouter()
const { currentUser, updateProfile, logout, refreshMe, isSuperAdmin, isTeamAdmin, isFinance } =
  useAuth()

const form = reactive({
  display_name: '',
  email: '',
  feishu_notify_name: '',
})

const saving = ref(false)
const error = ref<string | null>(null)
const savedOk = ref(false)
const shopCatalog = ref<ShopItem[]>([])
const perfLoading = ref(false)
const perfRow = ref<HomeOperatorPerformanceRow | null>(null)
const perfPeriod = ref('')
const perfRange = ref({ start: '', end: '' })

const roleBadge = computed(() => {
  if (isSuperAdmin.value) return { label: '超级管理员', tone: 'admin' }
  if (isTeamAdmin.value) return { label: '团队管理员', tone: 'team-admin' }
  if (isFinance.value) return { label: '财务', tone: 'finance' }
  return { label: '运营账号', tone: 'operator' }
})

const boundShops = computed(() => {
  const ids = new Set(currentUser.value?.shop_ids || [])
  if (!ids.size) return []
  const byId = new Map(shopCatalog.value.map((s) => [s.shop_id, s]))
  return [...ids].map((shopId) => {
    const meta = byId.get(shopId)
    return {
      shop_id: shopId,
      name: meta?.name ? formatLeaderboardShopLabel(meta.name) : shopId,
      team_label: meta?.team_label || '',
    }
  })
})

function syncFormFromUser() {
  const u = currentUser.value
  form.display_name = u?.display_name || ''
  form.email = u?.email || ''
  form.feishu_notify_name =
    (u?.feishu_notify_name || '').trim() ||
    (u?.display_name || '').trim() ||
    u?.username ||
    ''
}

async function loadShops() {
  try {
    const data = await api.shops('tiktok')
    shopCatalog.value = data.items
  } catch {
    shopCatalog.value = []
  }
}

async function loadMyPerformance() {
  if (isSuperAdmin.value || isFinance.value) return
  perfLoading.value = true
  try {
    const data = await api.homeOperatorPerformance({ mine: true })
    perfPeriod.value = data.period
    perfRange.value = { start: data.range_start, end: data.range_end }
    perfRow.value = data.items[0] || null
  } catch {
    perfRow.value = null
  } finally {
    perfLoading.value = false
  }
}

onMounted(async () => {
  try {
    await refreshMe()
  } catch {
    /* ignore */
  }
  syncFormFromUser()
  await Promise.all([loadShops(), loadMyPerformance()])
})

async function save() {
  if (saving.value) return
  saving.value = true
  error.value = null
  savedOk.value = false
  try {
    await updateProfile({
      display_name:
        form.display_name.trim() ||
        currentUser.value?.username ||
        '',
      email: form.email.trim(),
      feishu_notify_name:
        form.feishu_notify_name.trim() ||
        form.display_name.trim() ||
        currentUser.value?.username ||
        '',
    })
    syncFormFromUser()
    savedOk.value = true
    setTimeout(() => {
      savedOk.value = false
    }, 2000)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    saving.value = false
  }
}

async function onLogout() {
  await logout()
  void router.push('/login')
}

function fmt(n: number, digits = 0) {
  if (!Number.isFinite(n)) return '—'
  return n.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function progressPct(pct: number | null | undefined) {
  if (pct == null || Number.isNaN(pct)) return '—'
  return `${pct}%`
}

function progressClass(pct: number | null | undefined) {
  if (pct == null) return ''
  if (pct >= 100) return 'done'
  if (pct >= 80) return 'good'
  if (pct >= 50) return 'mid'
  return 'low'
}

function overallPct(op: HomeOperatorPerformanceRow): number | null {
  const parts: number[] = []
  if (op.target_sales > 0 && op.sales_progress_pct != null) {
    parts.push(op.sales_progress_pct)
  }
  if (op.target_profit > 0 && op.profit_progress_pct != null) {
    parts.push(op.profit_progress_pct)
  }
  if (!parts.length) return null
  return Math.round((parts.reduce((a, b) => a + b, 0) / parts.length) * 10) / 10
}

function ringStyle(pct: number | null | undefined) {
  const p = Math.min(Math.max(pct ?? 0, 0), 100)
  return {
    background: `conic-gradient(var(--accent) ${p * 3.6}deg, rgba(0,0,0,0.06) 0)`,
  }
}
</script>

<template>
  <div class="page-shell profile">
    <header class="profile-head">
      <div class="identity">
        <span class="avatar">{{ (form.display_name || 'A').slice(0, 1).toUpperCase() }}</span>
        <div>
          <h1>{{ form.display_name || currentUser?.username }}</h1>
          <p class="muted sub">@{{ currentUser?.username }}</p>
        </div>
      </div>
      <div class="badges">
        <span class="badge" :class="roleBadge.tone">{{ roleBadge.label }}</span>
        <span v-if="currentUser?.operator_type_label" class="badge muted-badge">
          {{ currentUser.operator_type_label }}
        </span>
        <span v-if="currentUser?.team_label" class="badge team-badge">
          {{ currentUser.team_label }}
        </span>
      </div>
    </header>

    <section v-if="boundShops.length" class="card shops-card">
      <div class="card-head">
        <h2>绑定店铺</h2>
        <span class="muted count">{{ boundShops.length }} 家</span>
      </div>
      <div class="shop-grid">
        <article v-for="s in boundShops" :key="s.shop_id" class="shop-tile">
          <strong>{{ s.name }}</strong>
          <span class="mono muted">{{ s.shop_id }}</span>
          <span v-if="s.team_label" class="shop-team">{{ s.team_label }}</span>
        </article>
      </div>
    </section>
    <section v-else-if="!isSuperAdmin && !isFinance" class="card shops-card empty-shops">
      <h2>绑定店铺</h2>
      <p class="muted">暂未绑定店铺，请联系管理员在店铺管理中分配。</p>
    </section>

    <section
      v-if="!isSuperAdmin && !isFinance"
      class="card perf-card"
    >
      <div class="card-head">
        <div>
          <h2>运营业绩进度</h2>
          <p v-if="perfPeriod" class="muted sub">
            {{ perfPeriod }} · {{ perfRange.start }} ~ {{ perfRange.end }}
          </p>
        </div>
        <div
          v-if="perfRow && overallPct(perfRow) != null"
          class="perf-ring"
          :class="progressClass(overallPct(perfRow))"
          :style="ringStyle(overallPct(perfRow))"
        >
          <span>{{ progressPct(overallPct(perfRow)) }}</span>
        </div>
      </div>

      <p v-if="perfLoading" class="muted">加载业绩中…</p>
      <template v-else-if="perfRow">
        <div class="perf-kpis">
          <div class="perf-kpi">
            <em>销售额</em>
            <strong>{{ fmt(perfRow.actual_sales) }}</strong>
            <span v-if="perfRow.target_sales > 0" class="muted">
              目标 {{ fmt(perfRow.target_sales) }}
            </span>
          </div>
          <div class="perf-kpi">
            <em>毛利</em>
            <strong>{{ fmt(perfRow.actual_profit) }}</strong>
            <span v-if="perfRow.target_profit > 0" class="muted">
              目标 {{ fmt(perfRow.target_profit) }}
            </span>
          </div>
          <div class="perf-kpi">
            <em>订单数</em>
            <strong>{{ fmt(perfRow.actual_orders) }}</strong>
            <span v-if="perfRow.target_orders > 0" class="muted">
              目标 {{ fmt(perfRow.target_orders) }}
            </span>
          </div>
        </div>

        <div class="perf-bars">
          <div v-if="perfRow.target_sales > 0" class="prog-row">
            <span>销售</span>
            <div class="prog-track">
              <i
                :class="progressClass(perfRow.sales_progress_pct)"
                :style="{ width: `${Math.min(perfRow.sales_progress_pct || 0, 100)}%` }"
              />
            </div>
            <b>{{ progressPct(perfRow.sales_progress_pct) }}</b>
          </div>
          <div v-if="perfRow.target_profit > 0" class="prog-row">
            <span>毛利</span>
            <div class="prog-track">
              <i
                :class="progressClass(perfRow.profit_progress_pct)"
                :style="{ width: `${Math.min(perfRow.profit_progress_pct || 0, 100)}%` }"
              />
            </div>
            <b>{{ progressPct(perfRow.profit_progress_pct) }}</b>
          </div>
          <div v-if="perfRow.target_orders > 0" class="prog-row">
            <span>订单</span>
            <div class="prog-track">
              <i
                :class="progressClass(perfRow.orders_progress_pct)"
                :style="{ width: `${Math.min(perfRow.orders_progress_pct || 0, 100)}%` }"
              />
            </div>
            <b>{{ progressPct(perfRow.orders_progress_pct) }}</b>
          </div>
        </div>
      </template>
      <p v-else class="muted">暂无业绩目标或数据，请联系管理员配置月度目标。</p>
    </section>

    <section class="card">
      <h2>账号资料</h2>
      <label>
        <span>显示名</span>
        <input v-model="form.display_name" :disabled="saving" />
      </label>
      <label>
        <span>邮箱</span>
        <input v-model="form.email" type="email" :disabled="saving" />
      </label>

      <div class="section-title">飞书消息推送</div>
      <p class="muted hint">
        自动调库存时，系统用下方「飞书匹配名」去匹配飞书员工姓名并推送。
        默认等于显示名，若不一致请改成飞书里的真实姓名。
      </p>
      <label>
        <span>飞书匹配名</span>
        <input
          v-model="form.feishu_notify_name"
          :disabled="saving"
          placeholder="默认用显示名，须与飞书员工姓名一致"
        />
      </label>

      <div v-if="error" class="err" role="alert">{{ error }}</div>

      <div class="actions">
        <button
          type="button"
          class="btn btn-primary"
          :disabled="saving"
          @click="save"
        >
          {{ saving ? '保存中…' : '保存' }}
        </button>
        <button type="button" class="btn" :disabled="saving" @click="onLogout">
          退出登录
        </button>
        <span v-if="savedOk" class="ok">已保存</span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.profile {
  width: 100%;
  max-width: 880px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.profile-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.identity {
  display: flex;
  gap: 14px;
  align-items: center;
}
h1 {
  margin: 0;
  font-size: 22px;
}
h2 {
  margin: 0;
  font-size: 16px;
}
.sub {
  margin: 4px 0 0;
  font-size: 13px;
}
.avatar {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  background: var(--accent);
  color: #fff;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 20px;
}
.badges {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.badge {
  display: inline-block;
  padding: 4px 10px;
  border-radius: 980px;
  font-size: 12px;
  font-weight: 600;
}
.badge.admin {
  background: rgba(0, 122, 255, 0.12);
  color: #005ecb;
}
.badge.team-admin {
  background: rgba(88, 86, 214, 0.12);
  color: #4b48a8;
}
.badge.finance {
  background: rgba(255, 149, 0, 0.12);
  color: #b25000;
}
.badge.operator {
  background: rgba(52, 199, 89, 0.12);
  color: #0a7a32;
}
.muted-badge {
  background: rgba(0, 0, 0, 0.05);
  color: var(--text-secondary);
  font-weight: 500;
}
.team-badge {
  background: rgba(175, 82, 222, 0.1);
  color: #7b3fa0;
}
.card {
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg-elevated);
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.count {
  font-size: 13px;
}
.shop-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 10px;
}
.shop-tile {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  background: var(--bg);
}
.shop-tile strong {
  font-size: 13px;
  line-height: 1.35;
}
.mono {
  font-family: ui-monospace, monospace;
  font-size: 11px;
}
.shop-team {
  font-size: 11px;
  color: #7b3fa0;
}
.empty-shops p {
  margin: 0;
}
.perf-ring {
  width: 56px;
  height: 56px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 700;
  flex-shrink: 0;
}
.perf-ring span {
  width: 42px;
  height: 42px;
  border-radius: 50%;
  background: var(--bg-elevated);
  display: grid;
  place-items: center;
}
.perf-kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.perf-kpi {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.perf-kpi em {
  font-style: normal;
  font-size: 12px;
  color: var(--text-secondary);
}
.perf-kpi strong {
  font-size: 18px;
}
.perf-bars {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.prog-row {
  display: grid;
  grid-template-columns: 36px 1fr 44px;
  gap: 8px;
  align-items: center;
  font-size: 12px;
}
.prog-track {
  height: 8px;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.06);
  overflow: hidden;
}
.prog-track i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--accent);
}
.prog-track i.done {
  background: #34c759;
}
.prog-track i.good {
  background: #30b0c7;
}
.prog-track i.mid {
  background: #ff9500;
}
.prog-track i.low {
  background: #ff3b30;
}
.section-title {
  margin-top: 4px;
  font-size: 14px;
  font-weight: 600;
}
.hint {
  margin: -6px 0 0;
  font-size: 12px;
  line-height: 1.5;
}
label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  color: var(--text-secondary);
}
input {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  font: inherit;
  color: var(--text);
  background: var(--bg);
}
.actions {
  display: flex;
  gap: 10px;
  align-items: center;
}
.ok {
  color: #0a7a32;
  font-size: 13px;
}
.err {
  color: #b42318;
  font-size: 13px;
}
@media (max-width: 640px) {
  .perf-kpis {
    grid-template-columns: 1fr;
  }
}
</style>
