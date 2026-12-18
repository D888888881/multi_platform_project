<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth } from '../stores/auth'
import { useMessages } from '../stores/messages'
import { useNotifications } from '../stores/notifications'
import { useSkuAliasChanges } from '../stores/skuAlias'
import {
  isMenuGroupOpen,
  toggleMenuGroup,
  usePlatform,
  type MenuItem,
} from '../stores/platform'
import { useTabs } from '../stores/tabs'
import MenuGroupIcon from './MenuGroupIcon.vue'
import { FINANCE_BLOCKED_MENU_KEYS, tiktokEntryPath } from '../utils/financeAccess'

const router = useRouter()
const route = useRoute()
const { menuItems, homePath, platformLabel, platform } = usePlatform()
const { clearTabs } = useTabs()
const { hasUnread, badgeText } = useMessages()
const { hasPendingShopBinds, shopBadgeText } = useNotifications()
const { hasUnread: hasAliasUnread, badgeText: aliasBadgeText } = useSkuAliasChanges()
const { isSuperAdmin, isPlatformAdmin, isFinance } = useAuth()

const isFinanceOnly = computed(
  () => isFinance.value && !isSuperAdmin.value && platform.value === 'tiktok',
)

function filterLeaf(item: MenuItem): MenuItem | null {
  if (
    item.key === 'shop-finance' &&
    !isSuperAdmin.value &&
    !isFinance.value
  ) {
    return null
  }
  if (isFinanceOnly.value && FINANCE_BLOCKED_MENU_KEYS.has(item.key)) {
    return null
  }
  if (item.key === 'home' && !isPlatformAdmin.value && !isFinance.value) return null
  if (isPlatformAdmin.value || isFinanceOnly.value) return item
  if (item.key === 'supply') return null
  if (item.key === 'operator-performance-config') return null
  if (item.key === 'profit-config') return null
  if (item.key === 'zero-whitelist-config') return null
  return item
}

function filterMenu(items: MenuItem[]): MenuItem[] {
  const out: MenuItem[] = []
  for (const item of items) {
    if (item.children?.length) {
      const children = item.children
        .map(filterLeaf)
        .filter((x): x is MenuItem => !!x)
      if (!children.length) continue
      out.push({ ...item, children })
      continue
    }
    const leaf = filterLeaf(item)
    if (leaf) out.push(leaf)
  }
  return out
}

const visibleMenu = computed(() => filterMenu(menuItems.value))

const effectiveHomePath = computed(() => {
  if (platform.value === 'tiktok') {
    return tiktokEntryPath(isPlatformAdmin.value, isFinance.value)
  }
  return homePath.value
})

function isActive(item: MenuItem): boolean {
  if (!item.path) return false
  return route.path === item.path || route.path.startsWith(item.path + '/')
}

function isGroupActive(item: MenuItem): boolean {
  return !!item.children?.some((c) => isActive(c))
}

function groupExpanded(item: MenuItem): boolean {
  return isMenuGroupOpen(item.key) || isGroupActive(item)
}

function onToggleGroup(item: MenuItem) {
  toggleMenuGroup(item.key)
}

function menuBadge(item: MenuItem): string | null {
  if (platform.value !== 'tiktok') return null
  if (item.key === 'messages' && hasUnread.value) return badgeText.value
  if (item.key === 'shops' && hasPendingShopBinds.value) return shopBadgeText.value
  if (item.key === 'mapping-rules' && hasAliasUnread.value) return aliasBadgeText.value
  return null
}

function goSelect() {
  clearTabs()
  void router.push('/app/select')
}

function goHome() {
  void router.push(effectiveHomePath.value)
}
</script>

<template>
  <aside class="sidebar">
    <div class="brand" @click="goSelect" title="平台选择">
      <img class="brand-logo" src="/brand-logo.png" alt="Alfonso" />
      <div class="brand-meta">
        <span class="brand-text">Alfonso</span>
        <span class="brand-plat">{{ platformLabel }}</span>
      </div>
    </div>

    <nav class="menu" aria-label="功能模块">
      <template v-for="item in visibleMenu" :key="item.key">
        <template v-if="item.children?.length">
          <button
            type="button"
            class="menu-item menu-group"
            :class="{ active: isGroupActive(item), open: groupExpanded(item) }"
            @click="onToggleGroup(item)"
          >
            <span v-if="item.icon" class="menu-icon">
              <MenuGroupIcon :name="item.icon" />
            </span>
            <span v-else class="menu-dot" />
            <span class="menu-title">{{ item.title }}</span>
            <span class="chev" :class="{ open: groupExpanded(item) }">▾</span>
          </button>
          <div v-show="groupExpanded(item)" class="submenu">
            <RouterLink
              v-for="child in item.children"
              :key="child.key"
              :to="child.path || '#'"
              class="menu-item sub"
              active-class="active"
            >
              <span class="menu-dot" />
              <span class="menu-title">{{ child.title }}</span>
              <span v-if="menuBadge(child)" class="menu-badge">{{ menuBadge(child) }}</span>
              <span v-if="!child.ready" class="soon">未开通</span>
            </RouterLink>
          </div>
        </template>
        <RouterLink
          v-else
          :to="item.path || '#'"
          class="menu-item"
          active-class="active"
        >
          <span class="menu-dot" />
          <span class="menu-title">{{ item.title }}</span>
          <span v-if="menuBadge(item)" class="menu-badge">{{ menuBadge(item) }}</span>
          <span v-if="!item.ready" class="soon">未开通</span>
        </RouterLink>
      </template>
    </nav>

    <button type="button" class="home-link" @click="goHome">当前平台首页</button>
  </aside>
</template>

<style scoped>
.sidebar {
  width: var(--sidebar-w);
  height: 100%;
  background: var(--sidebar-bg);
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  z-index: 20;
}

.brand {
  height: 80px;
  min-height: 80px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 17px;
  cursor: pointer;
  border-bottom: 1px solid var(--border);
  background: transparent;
  color: var(--text);
}

.brand:hover {
  background: rgba(0, 0, 0, 0.02);
}

.brand-logo {
  height: 42px;
  width: auto;
  max-width: 72px;
  object-fit: contain;
  flex-shrink: 0;
  display: block;
}

.brand-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.25;
}

.brand-text {
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.brand-plat {
  font-size: 15px;
  font-weight: 500;
  color: var(--text-secondary);
}

.menu {
  padding: 12px 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  overflow: auto;
}

.menu-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 10px;
  font-size: 14px;
  color: var(--text);
  transition: background 0.15s var(--ease), color 0.15s var(--ease);
  border: none;
  background: transparent;
  width: 100%;
  text-align: left;
  cursor: pointer;
  text-decoration: none;
  box-sizing: border-box;
}

.menu-item:hover {
  background: rgba(0, 0, 0, 0.03);
}

.menu-item.active {
  background: var(--menu-active-bg);
  color: var(--menu-active-text);
  font-weight: 550;
}

.menu-group {
  font-weight: 600;
  font-size: 13px;
  color: var(--text-secondary);
  letter-spacing: 0.02em;
}

.menu-group.active {
  color: var(--menu-active-text);
}

.menu-group.open {
  color: var(--text);
}

.menu-item.sub {
  padding-left: 28px;
  font-size: 13px;
  font-weight: 450;
  color: var(--text);
}

.submenu {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-bottom: 6px;
}

.chev {
  margin-left: auto;
  font-size: 12px;
  opacity: 0.55;
  transition: transform 0.15s var(--ease);
}

.chev.open {
  transform: rotate(180deg);
}

.menu-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.35;
  flex-shrink: 0;
}

.menu-item.active .menu-dot {
  opacity: 1;
}

.menu-group .menu-dot {
  width: 4px;
  height: 4px;
  opacity: 0.5;
}

.menu-icon {
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-secondary);
  opacity: 0.85;
}

.menu-group.active .menu-icon,
.menu-group.open .menu-icon {
  color: var(--menu-active-text);
  opacity: 1;
}

.soon {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-secondary);
}

.menu-badge {
  margin-left: auto;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 980px;
  background: #ff3b30;
  color: #fff;
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
  text-align: center;
}

.home-link {
  margin: 8px 12px 16px;
  border: none;
  background: transparent;
  color: var(--accent);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  padding: 8px;
}

@media (max-width: 900px) {
  .sidebar {
    width: 72px;
  }

  .brand-meta,
  .soon,
  .menu-title,
  .home-link,
  .chev {
    display: none;
  }

  .menu-group .menu-icon {
    opacity: 1;
  }

  .menu-item {
    justify-content: center;
  }

  .menu-item.sub {
    padding-left: 12px;
  }
}
</style>
