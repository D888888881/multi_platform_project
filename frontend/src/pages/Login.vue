<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { api } from '../api/client'
import { useAuth } from '../stores/auth'

const router = useRouter()
const route = useRoute()
const { login, isLoggedIn, refreshMe } = useAuth()

const username = ref('')
const password = ref('')
const captchaKey = ref('')
const captchaCode = ref('')
const captchaImg = ref('')
const error = ref('')
const loading = ref(false)

async function refreshCaptcha() {
  const data = await api.authCaptcha()
  captchaKey.value = data.captcha_key
  captchaImg.value = data.image_base64
  captchaCode.value = ''
}

onMounted(async () => {
  await api.authCsrf()
  await refreshCaptcha()
  await refreshMe()
  if (isLoggedIn.value) {
    await router.replace('/app/select')
  }
})

async function onSubmit() {
  error.value = ''
  if (!username.value.trim()) {
    error.value = '请输入用户名'
    return
  }
  if (!password.value) {
    error.value = '请输入密码'
    return
  }
  if (!captchaCode.value.trim()) {
    error.value = '请输入图片验证码'
    return
  }
  loading.value = true
  try {
    await login(username.value, password.value, {
      captcha_key: captchaKey.value,
      captcha_code: captchaCode.value,
    })
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : ''
    await router.replace(
      redirect && redirect.startsWith('/app') ? redirect : '/app/select',
    )
  } catch (e) {
    error.value = e instanceof Error ? e.message : '登录失败'
    await refreshCaptcha()
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <form class="login-card" @submit.prevent="onSubmit">
      <div class="logo">
        <span class="mark">A</span>
        <h1>Alfonso</h1>
      </div>
      <p class="sub muted">多平台运营中心</p>

      <label>
        <span>用户名</span>
        <input v-model="username" autocomplete="username" placeholder="用户名" />
      </label>
      <label>
        <span>密码</span>
        <input
          v-model="password"
          type="password"
          autocomplete="current-password"
          placeholder="密码"
        />
      </label>

      <div class="captcha-row">
        <label class="grow">
          <span>图片验证码</span>
          <input v-model="captchaCode" required placeholder="输入图中字符" />
        </label>
        <button type="button" class="captcha-btn" title="换一张" @click="refreshCaptcha">
          <img v-if="captchaImg" :src="captchaImg" alt="captcha" />
          <span v-else>刷新</span>
        </button>
      </div>

      <p v-if="error" class="err">{{ error }}</p>

      <button type="submit" class="btn btn-primary submit" :disabled="loading">
        {{ loading ? '登录中…' : '登录' }}
      </button>
      <p class="foot muted">
        还没有账号？
        <router-link to="/register">注册运营账号</router-link>
      </p>
    </form>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  background:
    radial-gradient(ellipse at top, #e8f1ff 0%, transparent 55%),
    var(--bg);
  padding: 24px;
}

.login-card {
  width: min(380px, 100%);
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 36px 32px 28px;
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.06);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.logo {
  display: flex;
  align-items: center;
  gap: 12px;
}

.mark {
  width: 40px;
  height: 40px;
  border-radius: 12px;
  background: var(--accent);
  color: #fff;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 18px;
}

.logo h1 {
  margin: 0;
  font-size: 28px;
  letter-spacing: -0.03em;
}

.sub {
  margin: -4px 0 8px;
  font-size: 14px;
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
  padding: 11px 12px;
  font-size: 14px;
  color: var(--text);
  outline: none;
  background: #fafafa;
}

input:focus {
  border-color: rgba(22, 119, 255, 0.5);
  background: #fff;
}

.captcha-row {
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
  margin: 0;
  color: #d70015;
  font-size: 13px;
}

.submit {
  width: 100%;
  margin-top: 6px;
  padding: 12px;
  border-radius: 10px;
}

.submit:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.foot {
  margin: 4px 0 0;
  font-size: 13px;
  text-align: center;
}

.foot a {
  color: var(--accent);
}
</style>
