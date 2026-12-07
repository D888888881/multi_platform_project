<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import { TEAM_OPTIONS } from '../utils/teamOptions'

const router = useRouter()

const username = ref('')
const password = ref('')
const email = ref('')
const displayName = ref('')
const operatorType = ref('general')
const team = ref('')
const teamOptions = TEAM_OPTIONS
const needsTeam = computed(
  () => operatorType.value === 'shop_ops' || operatorType.value === 'general',
)
const emailCode = ref('')
const captchaKey = ref('')
const captchaCode = ref('')
const captchaImg = ref('')
const error = ref('')
const okMsg = ref('')
const loading = ref(false)
const sending = ref(false)

const typeOptions = [
  { value: 'shop_ops', label: '店铺运营' },
  { value: 'affiliate_ops', label: '达人运营' },
  { value: 'ads_ops', label: '投放运营' },
  { value: 'general', label: '综合运营' },
  { value: 'finance', label: '财务' },
]

async function refreshCaptcha() {
  const data = await api.authCaptcha()
  captchaKey.value = data.captcha_key
  captchaImg.value = data.image_base64
  captchaCode.value = ''
}

onMounted(async () => {
  await api.authCsrf()
  await refreshCaptcha()
})

async function sendCode() {
  error.value = ''
  okMsg.value = ''
  if (!email.value.trim()) {
    error.value = '请先填写邮箱'
    return
  }
  if (!captchaCode.value.trim()) {
    error.value = '请先填写图片验证码'
    return
  }
  sending.value = true
  try {
    const r = await api.authSendEmailCode({
      email: email.value.trim(),
      captcha_key: captchaKey.value,
      captcha_code: captchaCode.value,
    })
    okMsg.value = r.message
    await refreshCaptcha()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '发送失败'
    await refreshCaptcha()
  } finally {
    sending.value = false
  }
}

async function onSubmit() {
  error.value = ''
  okMsg.value = ''
  if (needsTeam.value && !team.value) {
    error.value = '请选择所属团队'
    return
  }
  loading.value = true
  try {
    const r = await api.authRegister({
      username: username.value.trim(),
      password: password.value,
      email: email.value.trim(),
      display_name: displayName.value.trim() || username.value.trim(),
      operator_type: operatorType.value,
      team: needsTeam.value ? team.value : '',
      email_code: emailCode.value.trim(),
      captcha_key: captchaKey.value,
      captcha_code: captchaCode.value,
    })
    okMsg.value = r.message
    setTimeout(() => {
      void router.push('/login')
    }, 1500)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '注册失败'
    await refreshCaptcha()
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="reg-page">
    <form class="reg-card" @submit.prevent="onSubmit">
      <h1>注册账号</h1>
      <p class="muted tip">提交后需超级管理员审批通过方可登录</p>

      <label>
        <span>用户名</span>
        <input v-model="username" required minlength="3" />
      </label>
      <label>
        <span>显示名</span>
        <input v-model="displayName" placeholder="可选" />
      </label>
      <label>
        <span>密码</span>
        <input v-model="password" type="password" required minlength="6" />
      </label>
      <label>
        <span>账号类型</span>
        <select v-model="operatorType">
          <option v-for="t in typeOptions" :key="t.value" :value="t.value">
            {{ t.label }}
          </option>
        </select>
      </label>
      <label v-if="needsTeam">
        <span>所属团队</span>
        <select v-model="team" required>
          <option value="" disabled>请选择团队</option>
          <option v-for="t in teamOptions" :key="t.value" :value="t.value">
            {{ t.label }}
          </option>
        </select>
      </label>
      <label>
        <span>邮箱</span>
        <input v-model="email" type="email" required />
      </label>

      <div class="captcha-row">
        <label class="grow">
          <span>图片验证码</span>
          <input v-model="captchaCode" required placeholder="输入图中字符" />
        </label>
        <button type="button" class="captcha-btn" @click="refreshCaptcha">
          <img v-if="captchaImg" :src="captchaImg" alt="captcha" />
          <span v-else>刷新</span>
        </button>
      </div>

      <div class="code-row">
        <label class="grow">
          <span>邮箱验证码</span>
          <input v-model="emailCode" required placeholder="6 位验证码" />
        </label>
        <button type="button" class="btn btn-sm" :disabled="sending" @click="sendCode">
          {{ sending ? '发送中…' : '发送验证码' }}
        </button>
      </div>

      <p v-if="error" class="err">{{ error }}</p>
      <p v-if="okMsg" class="ok">{{ okMsg }}</p>

      <button type="submit" class="btn btn-primary submit" :disabled="loading">
        {{ loading ? '提交中…' : '提交注册' }}
      </button>
      <p class="foot muted">
        已有账号？
        <router-link to="/login">去登录</router-link>
      </p>
    </form>
  </div>
</template>

<style scoped>
.reg-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px;
  background:
    radial-gradient(ellipse at top, #e8f1ff 0%, transparent 55%),
    var(--bg);
}
.reg-card {
  width: min(440px, 100%);
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 28px 26px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
h1 {
  margin: 0;
  font-size: 22px;
}
.tip {
  margin: 0 0 4px;
  font-size: 13px;
}
label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  color: var(--text-secondary);
}
input,
select {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 14px;
  background: #fafafa;
}
.captcha-row,
.code-row {
  display: flex;
  gap: 10px;
  align-items: end;
}
.grow {
  flex: 1;
}
.captcha-btn {
  width: 120px;
  height: 40px;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 0;
  overflow: hidden;
  background: #fff;
  cursor: pointer;
}
.captcha-btn img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.err {
  color: #d70015;
  margin: 0;
  font-size: 13px;
}
.ok {
  color: #0a7a32;
  margin: 0;
  font-size: 13px;
}
.submit {
  width: 100%;
  padding: 12px;
  border-radius: 10px;
}
.foot {
  text-align: center;
  font-size: 13px;
}
</style>
