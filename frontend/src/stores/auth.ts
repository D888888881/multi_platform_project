import { computed, ref } from 'vue'
import { api, type AuthUser } from '../api/client'

const STORAGE_KEY = 'alfonso_auth'

function loadUser(): AuthUser | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    return JSON.parse(raw) as AuthUser
  } catch {
    return null
  }
}

const user = ref<AuthUser | null>(loadUser())

export function useAuth() {
  const isLoggedIn = computed(() => !!user.value)
  const currentUser = computed(() => user.value)
  const isSuperAdmin = computed(() => !!user.value?.is_super_admin)
  const isFinance = computed(
    () =>
      !!user.value?.is_finance ||
      user.value?.role === 'finance' ||
      user.value?.operator_type === 'finance',
  )
  const canViewAllShops = computed(
    () =>
      !!user.value?.can_view_all_shops ||
      isSuperAdmin.value ||
      isFinance.value,
  )

  function persist(info: AuthUser | null) {
    user.value = info
    if (info) localStorage.setItem(STORAGE_KEY, JSON.stringify(info))
    else localStorage.removeItem(STORAGE_KEY)
  }

  async function login(
    username: string,
    password: string,
    captcha: { captcha_key: string; captcha_code: string },
  ) {
    await api.authCsrf()
    const data = await api.authLogin(username, password, captcha)
    persist(data.user)
  }

  async function logout() {
    try {
      await api.authLogout()
    } catch {
      /* ignore */
    }
    persist(null)
  }

  async function refreshMe() {
    try {
      await api.authCsrf()
      const data = await api.authMe()
      persist(data.user)
      return data.user
    } catch {
      persist(null)
      return null
    }
  }

  async function updateProfile(patch: {
    display_name?: string
    email?: string
    feishu_notify_name?: string
  }) {
    const data = await api.authProfileUpdate(patch)
    persist(data.user)
    return data.user
  }

  return {
    isLoggedIn,
    currentUser,
    isSuperAdmin,
    isFinance,
    canViewAllShops,
    login,
    logout,
    refreshMe,
    updateProfile,
  }
}
