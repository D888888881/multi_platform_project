<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api, type OperatorPerformanceConfigRow } from '../../api/client'
import { useAuth } from '../../stores/auth'
import { mexicoToday } from '../../time'

const { isSuperAdmin, isTeamAdmin, currentUser } = useAuth()
const allowed = computed(() => isSuperAdmin.value || isTeamAdmin.value)
const scopeHint = computed(() => {
  if (isTeamAdmin.value && currentUser.value?.team_label) {
    return `当前为「${currentUser.value.team_label}」团队运营，仅可配置本团队成员目标。`
  }
  if (isSuperAdmin.value) {
    return '可配置全部已绑定店铺运营的目标。'
  }
  return ''
})

const loading = ref(false)
const saving = ref(false)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)
const period = ref(mexicoToday().slice(0, 7))
const items = ref<OperatorPerformanceConfigRow[]>([])

async function load() {
  if (!allowed.value) return
  loading.value = true
  error.value = null
  msg.value = null
  try {
    const data = await api.operatorPerformanceConfigGet(period.value)
    period.value = data.period
    items.value = data.items.map((r) => ({ ...r }))
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!allowed.value) return
  saving.value = true
  error.value = null
  msg.value = null
  try {
    const data = await api.operatorPerformanceConfigSave({
      period: period.value,
      items: items.value.map((r) => ({
        user_id: r.user_id,
        target_sales: Number(r.target_sales) || 0,
        target_profit: Number(r.target_profit) || 0,
        target_orders: Number(r.target_orders) || 0,
        note: r.note || '',
      })),
    })
    msg.value = `已保存 ${data.saved} 条目标（${data.period}）`
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    saving.value = false
  }
}

watch(period, () => { void load() })
onMounted(() => { void load() })
</script>

<template>
  <div class="page">
    <header class="head hero-dark accent-blue">
      <div>
        <p class="eyebrow">TikTok · Targets</p>
        <h1>运营业绩配置</h1>
        <p class="hero-desc muted">
          按自然月设置各运营的销售 / 毛利 / 订单目标，总览大盘展示完成进度。
          <span v-if="scopeHint">{{ scopeHint }}</span>
        </p>
      </div>
      <div class="head-tools" v-if="allowed">
        <label>
          目标月份
          <input v-model="period" type="month" :disabled="loading || saving" />
        </label>
        <button type="button" class="btn btn-primary" :disabled="loading || saving" @click="save">
          {{ saving ? '保存中…' : '保存配置' }}
        </button>
      </div>
    </header>

    <p v-if="!allowed" class="banner-warn">
      仅超级管理员、财务或团队管理员可编辑运营业绩目标。若权限已变更，请重新登录后再试。
    </p>
    <p v-if="error" class="banner-err">{{ error }}</p>
    <p v-if="msg" class="banner-ok">{{ msg }}</p>

    <div v-if="allowed" class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>运营</th>
            <th class="num">目标销售额 CNY</th>
            <th class="num">目标毛利 CNY</th>
            <th class="num">目标订单数</th>
            <th>备注</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading && !items.length">
            <td colspan="5" class="empty">加载中…</td>
          </tr>
          <tr v-else-if="!items.length">
            <td colspan="5" class="empty">暂无已绑定店铺的运营</td>
          </tr>
          <tr v-for="r in items" :key="r.user_id">
            <td>
              <strong>{{ r.display_name || r.username }}</strong>
              <div class="muted mono">{{ r.username }}</div>
            </td>
            <td class="num">
              <input v-model.number="r.target_sales" type="number" min="0" step="100" />
            </td>
            <td class="num">
              <input v-model.number="r.target_profit" type="number" min="0" step="50" />
            </td>
            <td class="num">
              <input v-model.number="r.target_orders" type="number" min="0" step="1" />
            </td>
            <td>
              <input v-model="r.note" type="text" placeholder="可选" />
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.page { padding: 20px 24px 40px; max-width: 1100px; }
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.head h1 { margin: 0 0 6px; font-size: 22px; }
.muted { color: #86868b; font-size: 13px; margin: 0; }
.head-tools { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
.head-tools label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #86868b;
}
.head-tools input[type='month'] {
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid rgba(0, 0, 0, 0.12);
}
.banner-warn, .banner-err, .banner-ok {
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  margin-bottom: 12px;
}
.banner-warn { background: #fff8eb; border: 1px solid rgba(255, 159, 10, 0.35); color: #7a5a00; }
.banner-err { background: #fff2f2; border: 1px solid rgba(255, 59, 48, 0.35); color: #a01000; }
.banner-ok { background: #edfbf3; border: 1px solid rgba(52, 199, 89, 0.35); color: #0a5c28; }
.table-wrap {
  background: #fff;
  border-radius: 14px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  overflow: auto;
}
.data-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.data-table th, .data-table td { padding: 10px 12px; border-bottom: 1px solid rgba(0, 0, 0, 0.06); }
.data-table th { text-align: left; font-weight: 600; color: #86868b; background: #fafafa; }
.data-table th.num, .data-table td.num { text-align: right; }
.data-table td input {
  width: 100%;
  max-width: 140px;
  padding: 5px 8px;
  border-radius: 6px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  text-align: right;
}
.data-table td:last-child input { max-width: 200px; text-align: left; }
.empty { text-align: center; color: #86868b; padding: 24px !important; }
.mono { font-family: ui-monospace, monospace; font-size: 11px; }
.btn {
  padding: 8px 16px;
  border-radius: 10px;
  border: none;
  cursor: pointer;
  font-size: 13px;
}
.btn-primary { background: #0071e3; color: #fff; }
.btn-primary:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
