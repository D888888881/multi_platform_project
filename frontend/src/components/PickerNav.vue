<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { useAuth } from '../stores/auth'
import { useNotifications } from '../stores/notifications'
import { usePlatform } from '../stores/platform'
import { useTabs } from '../stores/tabs'
import { tiktokEntryPath } from '../utils/financeAccess'

const router = useRouter()
const { currentUser, logout, isSuperAdmin, isPlatformAdmin, isFinance } = useAuth()
const { homePath, platform } = usePlatform()
const { clearTabs } = useTabs()
const { hasPendingRegistrations, regBadgeText } = useNotifications()

const workspacePath = computed(() => {
  if (platform.value === 'tiktok') {
    return tiktokEntryPath(isPlatformAdmin.value, isFinance.value)
  }
  return homePath.value
})

function goSelect() {
  clearTabs()
  void router.push('/app/select')
}

function goProfile() {
  void router.push('/app/profile')
}

function goApprovals() {
  void router.push('/app/approvals')
}

function goUsers() {
  void router.push('/app/users')
}

async function onLogout() {
  await logout()
  clearTabs()
  void router.push('/login')
}
</script>

<template>
  <header class="picker-nav">
    <button type="button" class="brand" @click="goSelect">
      <img class="brand-logo" src="/brand-logo.png" alt="" />
      <span class="brand-name">Alfonso</span>
    </button>
    <div class="right">
      <RouterLink
        v-if="workspacePath"
        class="link"
        :to="workspacePath"
      >
        进入工作台
      </RouterLink>
      <button
        v-if="isSuperAdmin"
        type="button"
        class="approval-btn"
        title="注册待审批"
        @click="goApprovals"
      >
        审批
        <span v-if="hasPendingRegistrations" class="badge">{{ regBadgeText }}</span>
      </button>
      <button
        v-if="isSuperAdmin"
        type="button"
        class="approval-btn"
        title="用户管理"
        @click="goUsers"
      >
        用户
      </button>
      <button type="button" class="user" @click="goProfile">
        <span class="avatar-wrap">
          <span class="avatar">{{ (currentUser?.display_name || 'A').slice(0, 1).toUpperCase() }}</span>
          <span v-if="hasPendingRegistrations" class="avatar-dot" />
        </span>
        <span>{{ currentUser?.display_name || '用户' }}</span>
      </button>
      <button type="button" class="logout" @click="onLogout">退出</button>
    </div>
  </header>
</template>

<style scoped>
.picker-nav {
  height: var(--header-h);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 28px;
  position: sticky;
  top: 0;
  z-index: 40;
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  background: var(--nav-bg);
  border-bottom: 1px solid var(--border);
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--text);
}

.brand-logo {
  height: 52px;
  width: auto;
  object-fit: contain;
  display: block;
}

.brand-name {
  font-size: 21px;
  font-weight: 600;
  letter-spacing: -0.03em;
}

.right {
  display: flex;
  align-items: center;
  gap: 14px;
}

.link {
  font-size: 13px;
  color: var(--accent);
}

.user {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--text);
  font-size: 13px;
  padding: 4px 6px;
  border-radius: 980px;
}

.user:hover {
  background: rgba(0, 0, 0, 0.04);
}

.approval-btn {
  position: relative;
  border: none;
  background: transparent;
  color: var(--text);
  font-size: 13px;
  cursor: pointer;
  padding: 4px 10px;
  border-radius: 8px;
}

.approval-btn:hover {
  background: rgba(0, 0, 0, 0.04);
}

.badge {
  position: absolute;
  top: -2px;
  right: -2px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: 980px;
  background: #ff3b30;
  color: #fff;
  font-size: 10px;
  font-weight: 600;
  line-height: 16px;
  text-align: center;
}

.avatar-wrap {
  position: relative;
  display: inline-flex;
}

.avatar-dot {
  position: absolute;
  top: -1px;
  right: -1px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #ff3b30;
  border: 1.5px solid var(--nav-bg, #fff);
}

.avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: #1d1d1f;
  color: #f5f5f7;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 600;
}

.logout {
  border: none;
  background: transparent;
  color: var(--text-secondary);
  font-size: 13px;
  cursor: pointer;
}

.logout:hover {
  color: var(--text);
}
</style>
