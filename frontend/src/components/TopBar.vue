<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth } from '../stores/auth'
import { useNotifications } from '../stores/notifications'
import { usePlatform, type PlatformId } from '../stores/platform'
import { useShop } from '../stores/shop'
import { useMessages } from '../stores/messages'
import { useTabs } from '../stores/tabs'

const route = useRoute()
const router = useRouter()
const { currentUser, logout, isSuperAdmin } = useAuth()
const { platform, setPlatform, labels, menuItems } = usePlatform()
const { shops, currentShopId, setShop, loadShops } = useShop()
const { hasUnread, badgeText } = useMessages()
const { hasPendingRegistrations, regBadgeText } = useNotifications()
const { openTabs, active, activate, closeTab, resetToPlatform, clearTabs } = useTabs()

const platforms = (Object.keys(labels) as PlatformId[]).map((id) => ({
  id,
  label: labels[id],
}))

const showShopSwitcher = computed(() => platform.value === 'tiktok')

const platformTabs = computed(() =>
  openTabs.value.filter(
    (t) =>
      t.platform === platform.value ||
      t.path.startsWith(`/app/${platform.value}/`),
  ),
)

function goTab(path: string) {
  activate(path)
  void router.push(path)
}

function onClose(e: Event, path: string) {
  e.stopPropagation()
  const next = closeTab(path)
  if (route.path === path) {
    void router.push(next || menuItems.value[0]?.path || `/app/${platform.value}/home`)
  }
}

function switchPlatform(id: PlatformId) {
  if (id === platform.value && route.path.startsWith(`/app/${id}/`)) return
  setPlatform(id)
  const home = `/app/${id}/home`
  resetToPlatform(id, { key: home, title: '首页', path: home, platform: id })
  void router.push(home)
}

function onShopChange(e: Event) {
  const value = (e.target as HTMLSelectElement).value
  if (!value || value === currentShopId.value) return
  setShop(value)
  // 切换店铺：清空页签，回到该平台首页（毛利页会随 store 刷新）
  const home = `/app/tiktok/home`
  resetToPlatform('tiktok', { key: home, title: '首页', path: home, platform: 'tiktok' })
  if (route.path.startsWith('/app/tiktok/profit')) {
    void router.push('/app/tiktok/profit')
  } else {
    void router.push(home)
  }
}

function goMessages() {
  void router.push('/app/tiktok/messages')
}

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

onMounted(() => {
  if (platform.value === 'tiktok') {
    void loadShops().catch(() => undefined)
  }
})

watch(platform, (id) => {
  if (id === 'tiktok') {
    void loadShops().catch(() => undefined)
  }
})
</script>

<template>
  <header class="topbar">
    <div class="tabs" role="tablist">
      <button
        v-for="tab in platformTabs"
        :key="tab.path"
        type="button"
        class="tab"
        :class="{ active: active === tab.path || route.path === tab.path }"
        role="tab"
        @click="goTab(tab.path)"
      >
        <span class="tab-title">{{ tab.title }}</span>
        <span class="tab-close" title="关闭" @click="onClose($event, tab.path)">×</span>
      </button>
      <span v-if="platformTabs.length === 0" class="tabs-empty">打开左侧功能模块</span>
    </div>

    <div class="top-right">
      <button type="button" class="back" @click="goSelect">平台选择</button>

      <div class="platforms" role="group" aria-label="平台">
        <button
          v-for="p in platforms"
          :key="p.id"
          type="button"
          class="plat"
          :class="{ active: platform === p.id }"
          @click="switchPlatform(p.id)"
        >
          {{ p.label }}
        </button>
      </div>

      <label v-if="showShopSwitcher" class="shop-switch" title="切换店铺">
        <span class="shop-label">店铺</span>
        <select
          :value="currentShopId"
          aria-label="TikTok 店铺"
          @change="onShopChange"
        >
          <option v-if="shops.length === 0" value="default">default</option>
          <option
            v-for="s in shops"
            :key="s.shop_id"
            :value="s.shop_id"
          >
            {{ s.name || s.shop_id }}
          </option>
        </select>
      </label>

      <button
        v-if="showShopSwitcher"
        type="button"
        class="msg-btn"
        title="消息"
        @click="goMessages"
      >
        消息
        <span v-if="hasUnread" class="badge">{{ badgeText }}</span>
      </button>

      <button
        v-if="isSuperAdmin"
        type="button"
        class="msg-btn"
        title="注册审批"
        @click="goApprovals"
      >
        审批
        <span v-if="hasPendingRegistrations" class="badge">{{ regBadgeText }}</span>
      </button>

      <button
        v-if="isSuperAdmin"
        type="button"
        class="msg-btn"
        title="用户管理"
        @click="goUsers"
      >
        用户
      </button>

      <button type="button" class="user" @click="goProfile" title="个人中心">
        <span class="avatar-wrap">
          <span class="avatar">{{ (currentUser?.display_name || 'A').slice(0, 1).toUpperCase() }}</span>
          <span v-if="hasPendingRegistrations" class="avatar-dot" />
        </span>
        <span class="uname">{{ currentUser?.display_name || '用户' }}</span>
      </button>

      <button type="button" class="logout" @click="onLogout">退出</button>
    </div>
  </header>
</template>

<style scoped>
.topbar {
  height: var(--header-h);
  background: var(--nav-bg);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid var(--border);
  color: var(--text);
  display: flex;
  align-items: stretch;
  min-width: 0;
}

.tabs {
  flex: 1;
  display: flex;
  align-items: flex-end;
  gap: 4px;
  padding: 0 10px;
  overflow-x: auto;
  min-width: 0;
}

.tabs-empty {
  font-size: 12px;
  color: var(--text-secondary);
  align-self: center;
  padding-left: 8px;
}

.tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 160px;
  height: 34px;
  padding: 0 10px 0 12px;
  border: 1px solid transparent;
  border-bottom: none;
  border-radius: 10px 10px 0 0;
  background: transparent;
  color: var(--text-secondary);
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.tab:hover {
  color: var(--text);
  background: rgba(0, 0, 0, 0.03);
}

.tab.active {
  background: var(--bg-elevated);
  border-color: var(--border);
  color: var(--text);
  font-weight: 500;
}

.tab-title {
  overflow: hidden;
  text-overflow: ellipsis;
}

.tab-close {
  font-size: 14px;
  line-height: 1;
  opacity: 0.45;
  padding: 0 2px;
}

.tab-close:hover {
  opacity: 1;
}

.top-right {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 16px 0 8px;
  flex-shrink: 0;
}

.back {
  border: none;
  background: transparent;
  color: var(--accent);
  font-size: 13px;
  cursor: pointer;
  padding: 4px 6px;
}

.platforms {
  display: flex;
  gap: 2px;
  background: rgba(0, 0, 0, 0.04);
  border-radius: 980px;
  padding: 3px;
}

.shop-switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary);
}

.shop-label {
  white-space: nowrap;
}

.shop-switch select {
  border: 1px solid var(--border);
  background: var(--bg-elevated);
  border-radius: 980px;
  padding: 5px 10px;
  font-size: 12px;
  color: var(--text);
  max-width: 160px;
  cursor: pointer;
}

.msg-btn {
  position: relative;
  border: none;
  background: transparent;
  color: var(--text);
  font-size: 13px;
  cursor: pointer;
  padding: 4px 10px;
  border-radius: 8px;
}

.msg-btn:hover {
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

.plat {
  border: none;
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  padding: 5px 12px;
  border-radius: 980px;
  cursor: pointer;
}

.plat:hover {
  color: var(--text);
}

.plat.active {
  background: var(--bg-elevated);
  color: var(--text);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
}

.user {
  display: flex;
  align-items: center;
  gap: 8px;
  border: none;
  background: transparent;
  color: var(--text);
  cursor: pointer;
  padding: 4px 6px;
  border-radius: 980px;
}

.user:hover {
  background: rgba(0, 0, 0, 0.04);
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

.uname {
  font-size: 13px;
  max-width: 88px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.logout {
  border: none;
  background: transparent;
  color: var(--text-secondary);
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 12px;
  cursor: pointer;
}

.logout:hover {
  color: var(--text);
}

@media (max-width: 900px) {
  .uname,
  .back {
    display: none;
  }
}
</style>
