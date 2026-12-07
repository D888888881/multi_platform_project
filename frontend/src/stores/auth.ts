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
  const isTeamAdmin = computed(
    () => !!user.value?.is_team_admin || user.value?.role === 'team_admin',
  )
  /** 超管或团队管理员：可见全部业务页面（系统审批/用户管理仍仅超管） */
  const isPlatformAdmin = computed(
    () => isSuperAdmin.value || isTeamAdmin.value,
  )
  const isFinance = computed(
    () =>
      !!user.value?.is_finance ||
      user.value?.role === 'finance' ||
      user.value?.operator_type === 'finance',
  )
  const canEditInventory = computed(
    () => !!user.value?.can_edit_inventory || isSuperAdmin.value || isTeamAdmin.value,
  )
  const userTeam = computed(() => user.value?.team || '')
  const teamFilterLocked = computed(
    () => !!user.value?.team_filter_locked || isTeamAdmin.value,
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
    isTeamAdmin,
    isPlatformAdmin,
    isFinance,
    canEditInventory,
    userTeam,
    teamFilterLocked,
    canViewAllShops,
    login,
    logout,
    refreshMe,
    updateProfile,
  }
}
