import { createRouter, createWebHistory } from 'vue-router'
import AppLayout from '../layouts/AppLayout.vue'
import PickerLayout from '../layouts/PickerLayout.vue'
import Login from '../pages/Login.vue'
import Register from '../pages/Register.vue'
import Profile from '../pages/Profile.vue'
import Dashboard from '../pages/platform/Dashboard.vue'
import Oversell from '../pages/tiktok/Oversell.vue'
import SkuLinks from '../pages/tiktok/SkuLinks.vue'
import Profit from '../pages/tiktok/Profit.vue'
import ProfitConfig from '../pages/tiktok/ProfitConfig.vue'
import MappingRules from '../pages/tiktok/MappingRules.vue'
import Messages from '../pages/tiktok/Messages.vue'
import StockoutLogs from '../pages/tiktok/StockoutLogs.vue'
import AdjustmentLogs from '../pages/tiktok/AdjustmentLogs.vue'
import ShopManage from '../pages/tiktok/ShopManage.vue'
import Leaderboard from '../pages/tiktok/Leaderboard.vue'
import Approvals from '../pages/Approvals.vue'
import Users from '../pages/Users.vue'
import PlatformSelect from '../pages/PlatformSelect.vue'
import ModuleSoon from '../pages/ModuleSoon.vue'
import { useAuth } from '../stores/auth'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { public: true } },
    { path: '/register', name: 'register', component: Register, meta: { public: true } },
    {
      path: '/app',
      component: PickerLayout,
      children: [
        {
          path: 'select',
          name: 'select',
          component: PlatformSelect,
          meta: { title: '平台选择' },
        },
        {
          path: 'profile',
          name: 'profile',
          component: Profile,
          meta: { title: '个人中心' },
        },
        {
          path: 'approvals',
          name: 'approvals',
          component: Approvals,
          meta: { title: '注册审批', superAdmin: true },
        },
        {
          path: 'users',
          name: 'users',
          component: Users,
          meta: { title: '用户管理', superAdmin: true },
        },
      ],
    },
    {
      path: '/app/tiktok',
      component: AppLayout,
      meta: { platform: 'tiktok' },
      children: [
        {
          path: 'home',
          name: 'tiktok-home',
          component: Dashboard,
          props: { platformId: 'tiktok' },
          meta: { title: '首页', platform: 'tiktok' },
        },
        {
          path: 'shops',
          name: 'tiktok-shops',
          component: ShopManage,
          meta: { title: '店铺管理', platform: 'tiktok' },
        },
        {
          path: 'leaderboard',
          name: 'tiktok-leaderboard',
          component: Leaderboard,
          meta: { title: '今日榜单', platform: 'tiktok' },
        },
        {
          path: 'oversell',
          name: 'tiktok-oversell',
          component: Oversell,
          meta: { title: '防超卖', platform: 'tiktok' },
        },
        {
          path: 'oversell/skus',
          name: 'tiktok-oversell-skus',
          component: SkuLinks,
          meta: { title: 'SKU链接详情', platform: 'tiktok' },
        },
        {
          path: 'messages',
          name: 'tiktok-messages',
          component: Messages,
          meta: { title: '消息', platform: 'tiktok' },
        },
        {
          path: 'stockout-logs',
          name: 'tiktok-stockout-logs',
          component: StockoutLogs,
          meta: { title: '断货记录', platform: 'tiktok' },
        },
        {
          path: 'adjustment-logs',
          name: 'tiktok-adjustment-logs',
          component: AdjustmentLogs,
          meta: { title: '库存调整日志', platform: 'tiktok' },
        },
        {
          path: 'profit',
          name: 'tiktok-profit',
          component: Profit,
          meta: { title: '毛利核算', platform: 'tiktok' },
        },
        {
          path: 'profit/config',
          name: 'tiktok-profit-config',
          component: ProfitConfig,
          meta: {
            title: '毛利配置',
            platform: 'tiktok',
            financeOrSuper: true,
          },
        },
        {
          path: 'config/mapping',
          name: 'tiktok-mapping-rules',
          component: MappingRules,
          meta: {
            title: '映射和规则',
            platform: 'tiktok',
          },
        },
        {
          path: 'orders',
          redirect: '/app/tiktok/profit',
        },
        {
          path: 'outbound',
          name: 'tiktok-outbound',
          component: ModuleSoon,
          props: { title: '出库匹配', platform: 'TikTok' },
          meta: { title: '出库匹配', platform: 'tiktok' },
        },
      ],
    },
    {
      path: '/app/shein',
      component: AppLayout,
      meta: { platform: 'shein' },
      children: [
        {
          path: 'home',
          name: 'shein-home',
          component: Dashboard,
          props: { platformId: 'shein' },
          meta: { title: '首页', platform: 'shein' },
        },
        {
          path: 'orders',
          name: 'shein-orders',
          component: ModuleSoon,
          props: { title: '订单管理', platform: 'Shein' },
          meta: { title: '订单管理', platform: 'shein' },
        },
        {
          path: 'inventory',
          name: 'shein-inventory',
          component: ModuleSoon,
          props: { title: '库存', platform: 'Shein' },
          meta: { title: '库存', platform: 'shein' },
        },
      ],
    },
    {
      path: '/app/temu',
      component: AppLayout,
      meta: { platform: 'temu' },
      children: [
        {
          path: 'home',
          name: 'temu-home',
          component: Dashboard,
          props: { platformId: 'temu' },
          meta: { title: '首页', platform: 'temu' },
        },
        {
          path: 'orders',
          name: 'temu-orders',
          component: ModuleSoon,
          props: { title: '订单管理', platform: 'Temu' },
          meta: { title: '订单管理', platform: 'temu' },
        },
        {
          path: 'inventory',
          name: 'temu-inventory',
          component: ModuleSoon,
          props: { title: '库存', platform: 'Temu' },
          meta: { title: '库存', platform: 'temu' },
        },
      ],
    },
    { path: '/', redirect: '/app/select' },
    { path: '/:pathMatch(.*)*', redirect: '/app/select' },
  ],
  scrollBehavior() {
    return { top: 0 }
  },
})

router.beforeEach(async (to) => {
  const { isLoggedIn, isSuperAdmin, isFinance, refreshMe } = useAuth()
  if (!to.meta.public) {
    if (!isLoggedIn.value) {
      await refreshMe()
    }
    if (!isLoggedIn.value) {
      return { path: '/login', query: { redirect: to.fullPath } }
    }
    if (to.meta.superAdmin && !isSuperAdmin.value) {
      return '/app/tiktok/home'
    }
    if (
      to.meta.financeOrSuper &&
      !isSuperAdmin.value &&
      !isFinance.value
    ) {
      return '/app/tiktok/profit'
    }
    // 财务不可进消息 / 出库等运营页（店铺管理可进，用于佣金与账号费配置）
    if (isFinance.value && !isSuperAdmin.value) {
      const blocked = [
        '/app/tiktok/messages',
        '/app/tiktok/stockout-logs',
        '/app/tiktok/outbound',
      ]
      if (blocked.some((p) => to.path.startsWith(p))) {
        return '/app/tiktok/leaderboard'
      }
    }
  }
  if ((to.path === '/login' || to.path === '/register') && isLoggedIn.value) {
    return '/app/select'
  }
  return true
})
