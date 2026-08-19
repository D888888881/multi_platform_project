<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuth } from '../stores/auth'

const router = useRouter()
const { currentUser, updateProfile, logout, refreshMe } = useAuth()

const form = reactive({
  display_name: '',
  email: '',
  feishu_notify_name: '',
})

const saving = ref(false)
const error = ref<string | null>(null)
const savedOk = ref(false)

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

onMounted(async () => {
  try {
    await refreshMe()
  } catch {
    /* ignore */
  }
  syncFormFromUser()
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
</script>

<template>
  <div class="page-shell page-shell-narrow profile">
    <h1>个人中心</h1>
    <p class="muted lead">
      {{ currentUser?.operator_type_label || '运营' }}
      ·
      {{
        currentUser?.is_super_admin
          ? '超级管理员'
          : currentUser?.is_finance
            ? '财务'
            : '运营账号'
      }}
      <span v-if="currentUser?.shop_ids?.length">
        · 绑定店铺 {{ currentUser.shop_ids.join('、') }}
      </span>
    </p>

    <div class="card">
      <div class="row">
        <span class="avatar">{{ (form.display_name || 'A').slice(0, 1).toUpperCase() }}</span>
        <div>
          <div class="uname">{{ currentUser?.username }}</div>
          <div class="muted">用户名不可修改</div>
        </div>
      </div>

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
    </div>
  </div>
</template>

<style scoped>
.profile {
  width: 100%;
}
h1 {
  margin: 0 0 6px;
  font-size: 22px;
}
.lead {
  margin: 0 0 18px;
  font-size: 14px;
}
.card {
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg-elevated);
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.row {
  display: flex;
  gap: 12px;
  align-items: center;
}
.avatar {
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: var(--accent);
  color: #fff;
  display: grid;
  place-items: center;
  font-weight: 700;
}
.uname {
  font-weight: 600;
}
.section-title {
  margin-top: 4px;
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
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
</style>
