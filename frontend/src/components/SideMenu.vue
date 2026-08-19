<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth } from '../stores/auth'
import { useMessages } from '../stores/messages'
import { useNotifications } from '../stores/notifications'
import {
  configMenuOpen,
  setConfigMenuOpen,
  usePlatform,
  type MenuItem,
} from '../stores/platform'
import { useTabs } from '../stores/tabs'

const router = useRouter()
const route = useRoute()
const { menuItems, homePath, platformLabel, platform } = usePlatform()
const { clearTabs } = useTabs()
const { hasUnread, badgeText } = useMessages()
const { hasPendingShopBinds, shopBadgeText } = useNotifications()
const { isSuperAdmin, isFinance } = useAuth()

/** 财务：首页 / 榜单 / 店铺 / 防超卖 / 毛利核算 / 配置组 */
const FINANCE_MENU_KEYS = new Set([
  'home',
  'leaderboard',
  'shops',
  'oversell',
  'oversell-skus',
  'profit',
  'config',
  'profit-config',
  'mapping-rules',
])

function filterMenu(items: MenuItem[]): MenuItem[] {
  if (isSuperAdmin.value) return items
  if (isFinance.value && platform.value === 'tiktok') {
    return items
      .filter((i) => FINANCE_MENU_KEYS.has(i.key))
      .map((i) => {
        if (!i.children) return i
        return {
          ...i,
          children: i.children.filter((c) => FINANCE_MENU_KEYS.has(c.key)),
        }
      })
  }
  // 运营：可见映射和规则，不可见毛利配置
  return items
    .map((i) => {
      if (!i.children) {
        if (i.key === 'profit-config') return null
        return i
      }
      const children = i.children.filter((c) => c.key !== 'profit-config')
      if (!children.length) return null
      return { ...i, children }
    })
    .filter((x): x is MenuItem => !!x)
}

const visibleMenu = computed(() => filterMenu(menuItems.value))

function isActive(item: MenuItem): boolean {
  if (!item.path) return false
  return route.path === item.path || route.path.startsWith(item.path + '/')
}

function isGroupActive(item: MenuItem): boolean {
  return !!item.children?.some((c) => isActive(c))
}

function toggleConfig() {
  setConfigMenuOpen(!configMenuOpen.value)
}

function goSelect() {
  clearTabs()
  void router.push('/app/select')
}

function goHome() {
  void router.push(homePath.value)
}
</script>

<template>
  <aside class="sidebar">
    <div class="brand" @click="goSelect" title="平台选择">
      <span class="brand-mark">A</span>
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
            :class="{ active: isGroupActive(item), open: configMenuOpen }"
            @click="toggleConfig"
          >
            <span class="menu-dot" />
            <span class="menu-title">{{ item.title }}</span>
            <span class="chev" :class="{ open: configMenuOpen }">▾</span>
          </button>
          <div v-show="configMenuOpen" class="submenu">
            <RouterLink
              v-for="child in item.children"
              :key="child.key"
              :to="child.path || '#'"
              class="menu-item sub"
              active-class="active"
            >
              <span class="menu-dot" />
              <span class="menu-title">{{ child.title }}</span>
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
          <span
            v-if="platform === 'tiktok' && item.key === 'messages' && hasUnread"
            class="menu-badge"
          >{{ badgeText }}</span>
          <span
            v-if="platform === 'tiktok' && item.key === 'shops' && hasPendingShopBinds"
            class="menu-badge"
          >{{ shopBadgeText }}</span>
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
  height: var(--header-h);
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 16px;
  cursor: pointer;
  border-bottom: 1px solid var(--border);
  background: transparent;
  color: var(--text);
}

.brand:hover {
  background: rgba(0, 0, 0, 0.02);
}

.brand-mark {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: #1d1d1f;
  color: #f5f5f7;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 13px;
  flex-shrink: 0;
}

.brand-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.2;
}

.brand-text {
  font-size: 15px;
  font-weight: 600;
  letter-spacing: -0.02em;
}

.brand-plat {
  font-size: 11px;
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

.menu-item.sub {
  padding-left: 28px;
  font-size: 13px;
}

.submenu {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-bottom: 4px;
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

  .menu-item {
    justify-content: center;
  }

  .menu-item.sub {
    padding-left: 12px;
  }
}
</style>
